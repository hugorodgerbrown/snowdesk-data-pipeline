"""
apps/routes/services/shares.py — Business logic for sharing a Route (SNOW-764).

Three concerns, in the order a share travels through them:

- ``create_route_share`` — the owner mints a link for one of their routes.
- ``pending_tokens`` / ``add_pending_token`` / ``drop_pending_token`` /
  ``pending_shares`` — the recipient has followed the link but has not
  claimed it yet, so the token rides in ``request.session`` until they do.
- ``claim_route_share`` — the recipient takes a COPY of the route onto
  their own account.

**A claim copies, it never transfers.** The sharer keeps their row
untouched and the claimer gets a new one; see ``RouteShare``'s own
docstring for why handing a friend a track must not take it off the
sharer's map.

**Why the pending list lives in the session.** A recipient who is not
signed in has no account to hang a pending claim off, and the sign-in
round trip is exactly where a claim would otherwise be lost: the link
lands on ``/``, the visitor signs in, comes back, and the token that
brought them is gone from the URL. A session survives that round trip
(Django cycles the session key on login but carries the data across), it
needs no schema, and it expires by itself. The cost is that the pending
list is per-browser rather than per-account, which is the correct scope
anyway — following a link is a thing a browser did, not a thing an account
did. Full argument:
``docs/decisions/route-share-pending-claim-in-session.md``.

The cap on a claimed copy is ``settings.ROUTES_MAX_PER_USER``, enforced
through ``routes.py``'s own ``_assert_under_cap`` / ``_locked_cap_recheck``
rather than re-derived here — a second writer with its own copy of the
arithmetic is a cap that eventually differs between the two paths.

``write_route_copy`` is that pair plus the create, in one named function.
SNOW-824 extracted it for a second path that copied a trip's snapshot onto
a viewer's account (retired by SNOW-1738); it takes a field dict rather
than a source route, which is what lets ``save_ski_tour`` copy a SAC tour
that is not a route at all.
"""

from __future__ import annotations

import logging
import secrets
from datetime import timedelta
from typing import TYPE_CHECKING, cast
from uuid import UUID

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from apps.core.http import client_ip
from apps.regions.services.track_regions import resolve_track_regions
from apps.routes.models import Route, RouteShare
from apps.routes.services.lift_kinds import enqueue_lift_kinds
from apps.routes.services.routes import _assert_under_cap, _locked_cap_recheck
from apps.routes.services.slope_segments import enqueue_route_slope_sampling
from apps.routes.services.track_render import stamped_fields

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.contrib.sessions.backends.base import SessionBase
    from django.http import HttpRequest

logger = logging.getLogger(__name__)

# The session key the pending-token list lives under. Its own constant
# because two apps read it — ``apps.routes.views`` writes and drops, and
# ``apps.public.views``'s map context asks whether the list is non-empty to
# decide ``routes_eligible`` — and a key spelled twice is a key that
# eventually differs. Sits beside ``analytics_utm`` in the session's
# documented contents (docs/accounts.md).
PENDING_SESSION_KEY = "route_shares"

# The share-link follow's rate-limit budget, keyed on (token, IP). Mirrors
# ``apps.public.views.SHARE_CLICK_RATE`` and its reasoning: a real visitor
# re-following their own link never approaches it, while a scanner walking
# the token space cannot grow the session table without bound. ONE budget
# for every way in that seats a pending token — the flat and 3D follows in
# apps/routes/views.py — so the same link reached two ways is one link to a
# scanner. (SNOW-1450: /map/3d/?route_share= no longer seats one; it
# redirects to the 3D follow.)
SHARE_FOLLOW_RATE = "30/h"
SHARE_FOLLOW_GROUP = "routes.share_follow"

# How many times a token collision is retried before giving up. Mirrors
# ``apps.public.api._SHARE_TOKEN_MAX_RETRIES``: with ~66 bits of entropy a
# single collision is already implausible, so this is a runaway guard
# rather than a realistic path.
_TOKEN_MAX_RETRIES = 5


class RouteShareTokenCollision(Exception):
    """Raised when a unique token could not be minted after every retry."""


# ---------------------------------------------------------------------------
# Creating a share
# ---------------------------------------------------------------------------


def create_route_share(user: "User", uuid: UUID) -> RouteShare:
    """Mint a share link for one of the given user's own routes.

    Owner-scoped by the lookup, not by a check afterwards: a uuid that is
    not this user's raises ``Route.DoesNotExist``, which the view turns
    into a 404 rather than a 403, so a probing request cannot tell "not
    yours" from "doesn't exist".

    A route may be shared more than once, and each call mints a new row.
    Reusing an existing live share would be the smaller write, but it
    would also mean one link that can never be narrowed: an owner who has
    sent a link to the wrong person has no way to stop it except to stop
    sharing the route with anyone. Separate rows make a future per-link
    revoke a delete of one row.

    Args:
        user: The authenticated owner of the route.
        uuid: The Route's uuid.

    Returns:
        The newly created RouteShare.

    Raises:
        Route.DoesNotExist: When no route with that uuid belongs to
            ``user``.
        RouteShareTokenCollision: When ``_TOKEN_MAX_RETRIES`` unique-token
            attempts all collided.

    """
    route = Route.objects.for_user(user).get(uuid=uuid)
    expires_at = timezone.now() + timedelta(days=settings.ROUTE_SHARE_MAX_AGE_DAYS)

    for attempt in range(_TOKEN_MAX_RETRIES):
        try:
            share = RouteShare.objects.create(
                # ``token_urlsafe(8)`` — 11 URL-safe characters, the same
                # generator and the same width BulletinShare uses.
                token=secrets.token_urlsafe(8),
                route=route,
                created_by=user,
                expires_at=expires_at,
            )
        except IntegrityError:
            # The only unique constraint on the row is ``token``, so an
            # IntegrityError here is a collision and nothing else. Retry
            # with a fresh one rather than failing the request.
            logger.warning("route_share: token collision, retrying")
            if attempt == _TOKEN_MAX_RETRIES - 1:
                logger.error(
                    "route_share: token collision after %d retries",
                    _TOKEN_MAX_RETRIES,
                )
            continue

        logger.info(
            "Route share created: user=%s route=%s token=%s",
            user.pk,
            route.uuid,
            share.token,
        )
        return share

    raise RouteShareTokenCollision(
        f"Could not mint a unique route-share token in {_TOKEN_MAX_RETRIES} attempts."
    )


# ---------------------------------------------------------------------------
# Claiming a share
# ---------------------------------------------------------------------------

# The Route fields a claimed copy inherits verbatim. Listed rather than
# derived from ``Route._meta`` so adding a field to Route is a deliberate
# decision about whether a copy should carry it, not an automatic yes: the
# three fields NOT here are the reason the list exists at all —
# ``user`` (the copy's whole point is that it belongs to someone else),
# and the BaseModel trio ``id``/``uuid``/``created_at``, which identify a
# row rather than describe a route.
#
# ``skied_on_trip`` (SNOW-1568) is left out on purpose and must stay out:
# it names the SHARER's trip, which the claimer cannot see, and it is a
# one-to-one, so carrying it would also steal the link from the original.
# A claimed copy is an ordinary route. ``write_route_copy`` writes the link
# only when its caller passes it, which Save to my routes alone does.
_COPIED_FIELDS = (
    "name",
    # SNOW-1255: a drawn route stays a drawn route on the claimer's account
    # — what it carries (and leaves null) is the same either side.
    "source",
    # SNOW-1278: and an SAC route stays one, naming the tour it came from,
    # so the claimer's GPX export and route list say where it started.
    "ski_tour_uuid",
    "source_filename",
    # SNOW-1537: the file's provenance, kept on a claimed copy so it
    # says where the line started.
    "gpx_element",
    "gpx_creator",
    "points",
    # SNOW-1732: a kept line's gaps, so the copy is the same line and is
    # drawn and measured stretch by stretch as the sharer's is.
    "breaks",
    # SNOW-945. The copy has the same track, so it crosses the same
    # regions; carried rather than re-resolved.
    "crossed_regions",
    "distance_m",
    "ascent_m",
    "descent_m",
    "started_at",
    "finished_at",
    # SNOW-751 (Hugo, 2026-11-20): a claimed copy carries the pauses, the
    # same as the start time; ``points`` above already carries each ``t``.
    "timing",
    "point_count",
    "bounds",
    # SNOW-910. Carried rather than re-sampled: the copy has the same
    # geometry, so the terrain under it is the same terrain, and asking
    # the tile origin again would spend a request per tile to learn what
    # the sharer's row already says. A copy that started null would also
    # read as "never sampled" on the claimer's map while the identical
    # line on the sharer's map was fully coloured.
    #
    # WHEN THE SOURCE HAS ONE. A claim can beat the sharer's own sampling
    # task — the link works the moment it is minted, and in production the
    # task is queued rather than run — so the value inherited may be null.
    # ``claim_route_share`` samples the copy itself in that case; see the
    # enqueue at the end of it.
    "slope_samples",
)


def write_route_copy(user: "User", fields: dict[str, object]) -> Route:
    """Write one Route onto ``user``'s account, cap-checked exactly once.

    The cap dance every route COPY has to perform, in one place: the
    unlocked early exit (so expensive work never happens for a row that
    cannot be stored), then the locked re-check inside the transaction (so
    concurrent creators serialise and the cap actually holds), then the
    create. Extracted from ``claim_route_share`` by SNOW-824 with **no
    behaviour change**, so that every copy path — today a claimed share and
    ``apps.routes.services.ski_tours.save_ski_tour`` — runs one sequence,
    and a later change cannot reach one and not the other.

    It takes a plain field dict rather than a source ``Route`` because not
    every caller has a route to copy from: a SAC tour is reference data,
    so its fields arrive as values rather than as an object.

    Args:
        user: The account the new route belongs to.
        fields: The Route field values to write, excluding ``user``.

    Returns:
        The newly created Route.

    Raises:
        apps.routes.services.routes.RouteLimitReached: When ``user`` is
            already at ``settings.ROUTES_MAX_PER_USER``.

    """
    _assert_under_cap(user)

    fields = with_crossed_regions(fields)

    with transaction.atomic():
        _locked_cap_recheck(user)
        # SNOW-1309: the copy's render is built from what it copies, never
        # taken from the source, so it cannot arrive stale.
        return Route.objects.create(user=user, **stamped_fields(fields))


def with_crossed_regions(fields: dict[str, object]) -> dict[str, object]:
    """
    Return a copy's fields with the regions its track crosses (SNOW-945).

    Carried when the caller has them (a claimed share, a saved trip),
    resolved here when it has not (an SAC tour) or the source predates the
    backfill. A caller that wraps the copy in its own transaction calls
    this first, so no geometry walk runs while a transaction is open.

    Args:
        fields: The Route field values to write.

    Returns:
        ``fields`` itself when it already carries ``crossed_regions``,
        otherwise a copy with them resolved from ``points``.

    """
    if fields.get("crossed_regions") is not None:
        return fields
    return {
        **fields,
        "crossed_regions": resolve_track_regions(
            cast("list[list[float]] | None", fields.get("points")),
            # SNOW-1732: never across a kept line's gaps.
            cast("list[int] | None", fields.get("breaks")),
        ),
    }


def claim_route_share(user: "User", token: str) -> Route:
    """Copy the route behind an active share onto the claiming user's account.

    The original is never read for anything but its field values and is
    never written to. What IS written on the share row is the pair of
    counters — ``claim_count`` and ``last_claimed_at`` — which record that
    the link was used without gating whether it can be used again.

    The copy carries the sharer's ``name`` and ``source_filename``
    unchanged. The claimer can rename it afterwards through the ordinary
    row rename; seeding it with something like "Copy of …" would put a
    word of ours inside the user's own data, which every later surface
    would then render as though they had typed it.

    Cap-checked twice, exactly as ``create_route`` is: an unlocked early
    exit before the copy, and a locked re-check inside the transaction.
    Both are ``routes.py``'s, so a claim and an upload compete for the same
    cap under the same lock rather than each holding their own idea of it.

    Terrain sampling is enqueued for the copy ONLY when the source had
    none to give (SNOW-910) — a claim can arrive before the sharer's own
    sampling task has run, and nothing else would ever sample the copy.
    Lift kinds are enqueued the same way when the copied timing still
    has rides to name (SNOW-994).

    Args:
        user: The authenticated user claiming the copy.
        token: The share token, from the URL.

    Returns:
        The newly created Route owned by ``user``.

    Raises:
        RouteShare.DoesNotExist: When the token matches no CLAIMABLE share
            — unknown, expired, its route deleted, or the example (SNOW-1230).
            The four are one
            exception on purpose: distinguishing them for the caller would
            tell a guesser which tokens exist.
        apps.routes.services.routes.RouteLimitReached: When the claimer is
            already at ``settings.ROUTES_MAX_PER_USER``.

    """
    # ``claimable()``, not ``active()``: the example share (SNOW-1230) is
    # live for everyone and copyable by no one.
    share = RouteShare.objects.claimable().select_related("route").get(token=token)
    source = share.route
    if source is None:
        # Unreachable through ``active()``, which filters on
        # ``route__isnull=False`` — but the FK is nullable, so mypy reads
        # the declaration rather than the filter, and this narrows it
        # honestly rather than with an assert. Raising the same exception
        # the filter would have keeps the caller's single 410 branch
        # correct if it ever does happen.
        raise RouteShare.DoesNotExist(f"Share {token} has no route.")

    # ONE outer block around both writes. ``write_route_copy`` opens an
    # atomic of its own, so without this the copy would commit before the
    # counter update ran and a failure there would strand a route with no
    # record that the link was ever used. Nesting makes the inner block a
    # savepoint and restores the all-or-nothing guarantee the two writes had
    # when they shared a single block, before SNOW-824 extracted the copy.
    # The regions are resolved before the block for a source that predates
    # the backfill (SNOW-945), so the geometry walk holds no transaction.
    fields = with_crossed_regions(
        {field: getattr(source, field) for field in _COPIED_FIELDS}
    )
    with transaction.atomic():
        route = write_route_copy(user, fields)

        # An atomic UPDATE rather than a read-modify-write. Two people
        # claiming the same link at the same moment both read the same
        # ``claim_count`` and both write it back plus one, so one of the two
        # claims vanishes from the count — and the counter is the only
        # record that the link was used at all. ``F()`` makes the increment
        # the database's, so both land.
        #
        # Nothing after this point reads ``share.claim_count``, so the
        # in-memory value is deliberately left stale rather than paying a
        # refresh query for a number no caller asks for.
        #
        # ``updated_at`` is auto_now, which Django applies on save() and not
        # on update(), so it is set by hand here — from the same instant as
        # ``last_claimed_at``, which is what a save() would have done.
        claimed_at = timezone.now()
        RouteShare.objects.filter(pk=share.pk).update(
            claim_count=F("claim_count") + 1,
            last_claimed_at=claimed_at,
            updated_at=claimed_at,
        )

    # SNOW-910: the copy inherits the source's slope record, and inherits
    # NOTHING when the source has not been sampled yet. Nothing else would
    # ever sample the copy — the sharer's own task carries the SOURCE's pk
    # — so without this a claim that beat that task left a route uncoloured
    # for good, beside an identical line on the sharer's map that was
    # coloured. The one-shot historical backfill does not save it either:
    # that runs once, and this race is available for as long as the feature
    # is.
    #
    # AFTER the atomic block, never inside it, and for the reason
    # ``create_route`` states: under ImmediateBackend — dev, test AND
    # staging — ``.enqueue()`` runs the sampler inline, and a tile-origin
    # walk inside the transaction would hold the cap's row lock for the
    # length of it.
    if route.slope_samples is None:
        enqueue_route_slope_sampling(route)

    # SNOW-994: the copy inherits ``timing`` with its rides, kinds and
    # ``lifts_checked``. A claim that beats the sharer's lift-kind task
    # copies ``lifts_checked: False``, and that task carries the SOURCE's
    # pk, so the copy names its own. A no-op when the kinds came across.
    enqueue_lift_kinds(route)

    logger.info(
        "Route share claimed: user=%s token=%s source=%s copy=%s",
        user.pk,
        token,
        source.uuid,
        route.uuid,
    )
    return route


# ---------------------------------------------------------------------------
# The pending list — tokens followed but not yet claimed
# ---------------------------------------------------------------------------


def share_follow_bucket(token: str, request: "HttpRequest") -> str:
    """Return the follow budget's bucket for a token: ``token|client IP``.

    Args:
        token: The share token being followed.
        request: The current HTTP request.

    Returns:
        An opaque bucket key.

    """
    return f"{token}|{client_ip(request)}"


def pending_tokens(session: "SessionBase") -> list[str]:
    """Return the session's pending share tokens, oldest first.

    Defensive about what it reads back. The session is a database row
    keyed by the session cookie, so its contents cannot be forged — but
    they CAN be stale in a shape this code no longer writes, because a
    session outlives a deploy. Anything that is not a list of strings is treated
    as an empty list rather than raising halfway through rendering the
    map page.

    Args:
        session: The request's session.

    Returns:
        The token list, in the order the links were followed.

    """
    raw = session.get(PENDING_SESSION_KEY)
    if not isinstance(raw, list):
        return []
    return [token for token in raw if isinstance(token, str)]


def add_pending_token(session: "SessionBase", token: str) -> None:
    """Record that this browser has followed a share link, without claiming it.

    Idempotent: following the same link twice leaves one entry, in its
    original position. Re-adding at the end would make a refresh reorder
    the list, and the order is what the routes panel lists pending rows in.

    Bounded by ``settings.ROUTE_SHARE_MAX_PENDING``. When the list is
    full the OLDEST entry is dropped rather than the new one refused —
    the link the visitor has just followed is the one they mean, and a
    silent refusal would show them a map with no sign of the route they
    were sent. A cap of zero means no pending list at all, which is what
    turning the feature off looks like from here.

    Args:
        session: The request's session.
        token: The share token just followed.

    """
    tokens = pending_tokens(session)
    if token not in tokens:
        tokens.append(token)
    # The zero case is spelled out rather than left to the slice. Python
    # reads ``tokens[-0:]`` as ``tokens[0:]`` — the WHOLE list — so a cap of
    # zero would turn the bound off entirely instead of enforcing it, which
    # is the opposite of what the setting says.
    if settings.ROUTE_SHARE_MAX_PENDING > 0:
        session[PENDING_SESSION_KEY] = tokens[-settings.ROUTE_SHARE_MAX_PENDING :]
    else:
        session[PENDING_SESSION_KEY] = []
    # The list is a mutable object inside the session dict; assigning it
    # back marks the session modified, but say so explicitly rather than
    # relying on that — the assignment above is easy to refactor away.
    session.modified = True


def drop_pending_token(session: "SessionBase", token: str) -> None:
    """Remove one token from the session's pending list.

    Called when the claim lands. A claimed share stays claimable — the
    link is reusable — so what is dropped here is this browser's standing
    intention to claim it, not the share itself. Leaving it would re-offer
    a Save button for a route the user already has.

    Silent when the token is not in the list: a double-submitted claim
    reaches here twice and the second is not an error.

    Args:
        session: The request's session.
        token: The share token to drop.

    """
    tokens = [existing for existing in pending_tokens(session) if existing != token]
    session[PENDING_SESSION_KEY] = tokens
    session.modified = True


def pending_shares(session: "SessionBase") -> list[RouteShare]:
    """Resolve the session's pending tokens to active shares, pruning dead ones.

    Returns the shares in session order — the order the links were
    followed — because that is the order the routes panel and the map
    layer list them in, and a list that reordered itself between two
    surfaces would read as two different lists.

    **It prunes as it reads.** A token whose share has expired or whose
    route has been deleted is dropped from the session here, so a dead
    link stops costing a query on every subsequent page load rather than
    sitting in the session until it ends. This is the one place
    that write happens, which is why the function takes the session
    rather than a token list.

    One query however many tokens are pending, and ``select_related`` on
    the route because every caller renders it.

    Args:
        session: The request's session.

    Returns:
        The claimable shares, oldest-followed first.

    """
    tokens = pending_tokens(session)
    if not tokens:
        return []

    by_token = {
        share.token: share
        for share in RouteShare.objects.active()
        .select_related("route")
        .filter(token__in=tokens)
    }

    live = [by_token[token] for token in tokens if token in by_token]
    if len(live) != len(tokens):
        session[PENDING_SESSION_KEY] = [share.token for share in live]
        session.modified = True

    return live
