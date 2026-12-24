"""
apps/trips/services/line_links.py — a line's one permanent link (SNOW-1733).

Every line, a trip's (planned or recorded) or a route's, has one fixed,
hard-to-guess link, ``/l/<token>/``, that opens it on the map for anyone
holding it: the line alone, with none of a trip's notes, people or meeting
point. See ``docs/decisions/a-line-has-one-permanent-link.md``.

Entry points:

* ``share_trip_line`` / ``share_route_line`` — Share line. Mints the
  line's token the first time and turns a stopped link back on; the token
  never changes, so a plan that later gets its recording keeps its link.
  Anyone on a trip may share its line; a route only its owner. SNOW-1743:
  a line with a recorded time (``line_is_recorded``) is refused,
  ``RecordingNotShared``: only a saved line is shared
  (docs/decisions/only-a-saved-line-is-shared.md). A link sent before
  keeps working until Stop sharing, which then stays stopped.
* ``stop_trip_line`` / ``stop_route_line`` — Stop sharing: stamps
  ``line_off_at``, so the link answers 410 until shared again.
* ``resolve`` — the trip or route behind a token, or None.
* ``line_url`` — a line's link, as a path.
* ``public_payload`` — the GeoJSON the map draws for a link holder. An
  ALLOW-LIST: name, line (with its gaps) and its figures; for a trip its
  day, and once recorded its start, finish, duration and the organiser's
  display name. Nothing else of the trip, and never a uuid.
* ``save_copy`` — Save a copy: an untimed route on the reader's account,
  under ``ROUTES_MAX_PER_USER``.
* ``untimed_line`` and ``shared_by_name`` — moved here from the retired
  ``track_shares.py``.

**One token namespace for trips and routes.** ``resolve`` looks in Trip,
then Route, so a token must be unique across both. Minting checks both
tables inside the transaction and retries on a collision, and on the
IntegrityError either unique index raises.
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode
from uuid import UUID

from django.db import IntegrityError, transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext

from apps.routes.models import Route
from apps.routes.services.edits import line_is_recorded
from apps.routes.services.gpx import ParsedRoute
from apps.routes.services.routes import _assert_under_cap, save_parsed_route
from apps.routes.services.track_render import copied_timing, current_render
from apps.trips.models import Trip
from track.timing import strip_time

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# How many fresh tokens are tried before giving up. ``token_urlsafe(16)``
# is ~128 bits, so one collision is already implausible: a runaway guard.
_TOKEN_MAX_RETRIES = 5

# The rendered-geometry keys a link holder's Feature carries: the line, its
# gaps (``breaks``, so a gap is not drawn), its legs, slope classes, lift
# rides and terrain figures. Never a per-point time.
_DRAWING_KEYS = ("slope", "legs", "breaks", "lift_ranges", "terrain")


class LineLinkCollision(Exception):
    """Raised when no unused token could be minted after every retry."""


class RecordingNotShared(Exception):
    """Raised for Share line on a line with a recorded time (SNOW-1743).

    A recorded day is not shared; Save as line makes a line of it that is.
    Nothing is minted and a stopped link stays stopped.
    """


Line = Trip | Route


# ---------------------------------------------------------------------------
# Minting, sharing and stopping
# ---------------------------------------------------------------------------


def _token_taken(token: str) -> bool:
    """Return whether any trip or route already holds ``token``.

    Args:
        token: A candidate token.

    Returns:
        True when either table holds it.

    """
    return (
        Trip.objects.filter(line_token=token).exists()
        or Route.objects.filter(line_token=token).exists()
    )


def _share(model: type[Trip] | type[Route], pk: int) -> str:
    """Mint ``pk``'s token if it has none, and turn its link on.

    Locks the row, so two Share line presses at once mint one token. A
    token another line holds is skipped before the write; one that lands
    between the check and the write is refused by the unique index, and
    retried. SNOW-1743: a line with a recorded time is refused under the
    same lock, before anything is minted or turned back on.

    Args:
        model: ``Trip`` or ``Route``.
        pk: The line's primary key.

    Returns:
        The line's token.

    Raises:
        LineLinkCollision: When every attempt collided.
        RecordingNotShared: When the line carries a recorded time.

    """
    for attempt in range(_TOKEN_MAX_RETRIES):
        try:
            with transaction.atomic():
                row = (
                    model.objects.select_for_update()
                    .only("line_token", "started_at")
                    .get(pk=pk)
                )
                if line_is_recorded(row):
                    raise RecordingNotShared(f"{model.__name__} {pk} is a recording.")
                token = row.line_token
                if token is None:
                    token = secrets.token_urlsafe(16)
                    if _token_taken(token):
                        logger.warning("line_link: token taken, retrying")
                        continue
                now = timezone.now()
                model.objects.filter(pk=pk).update(
                    line_token=token, line_off_at=None, updated_at=now
                )
                return token
        except IntegrityError:
            logger.warning("line_link: insert refused, retrying")
            if attempt == _TOKEN_MAX_RETRIES - 1:
                logger.error(
                    "line_link: insert refused after %d retries", _TOKEN_MAX_RETRIES
                )
    raise LineLinkCollision(
        f"Could not mint a unique line token in {_TOKEN_MAX_RETRIES} attempts."
    )


def share_trip_line(user: "User", uuid: UUID) -> Trip:
    """Share a trip's line: anyone on the trip, organiser or not.

    Args:
        user: Someone on the trip.
        uuid: The trip's uuid.

    Returns:
        The trip, its ``line_token`` set and its link on.

    Raises:
        Trip.DoesNotExist: When ``user`` is not on a trip with that uuid.
        LineLinkCollision: When no token could be minted.
        RecordingNotShared: When the trip's line has a recorded time.

    """
    trip = Trip.objects.for_user(user).only("pk").get(uuid=uuid)
    token = _share(Trip, trip.pk)
    logger.info("Line shared: user=%s trip=%s", user.pk, uuid)
    return Trip.objects.get(pk=trip.pk, line_token=token)


def share_route_line(user: "User", uuid: UUID) -> Route:
    """Share one of the owner's routes.

    Args:
        user: The route's owner.
        uuid: The route's uuid.

    Returns:
        The route, its ``line_token`` set and its link on.

    Raises:
        Route.DoesNotExist: When ``user`` owns no route with that uuid.
        LineLinkCollision: When no token could be minted.
        RecordingNotShared: When the route has a recorded time.

    """
    route = Route.objects.for_user(user).only("pk").get(uuid=uuid)
    token = _share(Route, route.pk)
    logger.info("Line shared: user=%s route=%s", user.pk, uuid)
    return Route.objects.get(pk=route.pk, line_token=token)


def _stop(model: type[Trip] | type[Route], pk: int) -> None:
    """Turn a line's link off, keeping its token. Idempotent.

    Args:
        model: ``Trip`` or ``Route``.
        pk: The line's primary key.

    """
    now = timezone.now()
    model.objects.filter(
        pk=pk, line_token__isnull=False, line_off_at__isnull=True
    ).update(line_off_at=now, updated_at=now)


def stop_trip_line(user: "User", uuid: UUID) -> None:
    """Stop sharing a trip's line: anyone on the trip.

    Args:
        user: Someone on the trip.
        uuid: The trip's uuid.

    Raises:
        Trip.DoesNotExist: When ``user`` is not on a trip with that uuid.

    """
    trip = Trip.objects.for_user(user).only("pk").get(uuid=uuid)
    _stop(Trip, trip.pk)
    logger.info("Line stopped: user=%s trip=%s", user.pk, uuid)


def stop_route_line(user: "User", uuid: UUID) -> None:
    """Stop sharing a route's line, and with it its old share links.

    Args:
        user: The route's owner.
        uuid: The route's uuid.

    Raises:
        Route.DoesNotExist: When ``user`` owns no route with that uuid.

    """
    route = Route.objects.for_user(user).only("pk").get(uuid=uuid)
    _stop(Route, route.pk)
    logger.info("Line stopped: user=%s route=%s", user.pk, uuid)


# ---------------------------------------------------------------------------
# Reading a link
# ---------------------------------------------------------------------------


def resolve(token: str) -> Line | None:
    """Return the trip or route behind a token, or None.

    Trip first, then Route: the namespace is one, so at most one answers.

    Args:
        token: The token from the URL.

    Returns:
        The line, whether or not its link is on; None when no line holds
        the token (unknown, or the line was deleted).

    """
    if not token:
        return None
    trip = Trip.objects.select_related("created_by__account").filter(line_token=token)
    found = trip.first()
    if found is not None:
        return found
    return Route.objects.filter(line_token=token).first()


def line_url(token: str) -> str:
    """Return a line's link, as a root-relative path.

    Args:
        token: The line's token.

    Returns:
        ``/l/<token>/``.

    """
    return reverse("lines:link", args=[token])


def trip_eyebrow(trip: Trip) -> str:
    """Return a trip's kind line, "Planned trip · Sat 5 Dec" or "Trip · …".

    A trip is a day (docs/decisions/a-trip-is-a-day-a-route-is-a-line.md),
    so the line names the day for every trip (SNOW-1568), "Planned trip"
    until it has happened (SNOW-1584). The trip page, the Saved rows and a
    line link's sheet all read it.

    Args:
        trip: The trip.

    Returns:
        The translated line, the day in the reader's locale.

    """
    day = date_format(trip.date, "D j M")
    if not trip.has_happened:
        return gettext("Planned trip · %(date)s") % {"date": day}
    return gettext("Trip · %(date)s") % {"date": day}


def shared_by_name(user: "User") -> str:
    """Return the name a line link credits its recording to, or "".

    The account's ``display_name`` when it is set, and nothing otherwise
    (Hugo, 28 Nov 2026). Never ``display_label_for``'s fallback, which is
    the part of the email before the @: a link is public, and a stranger
    holding it should not learn how the organiser signs in.

    Args:
        user: The trip's organiser.

    Returns:
        The display name, stripped, or "" when there is none or the user
        has no ``Account``.

    """
    # Imported here rather than at module scope: ``apps.accounts`` reaches
    # into ``apps.trips`` for account erasure, as
    # ``apps.trips.services.participants.display_label_for`` explains.
    from apps.accounts.models import Account  # noqa: PLC0415

    try:
        account = user.account
    except Account.DoesNotExist:
        return ""
    return (account.display_name or "").strip()


def _spell_duration(trip: Trip) -> str:
    """Spell a recording's length as the route panel does, "4h34m".

    Args:
        trip: A recorded trip.

    Returns:
        "4h34m", "34m", or "" with no length.

    """
    parts = trip.duration_hm
    if parts is None:
        return ""
    if parts["hours"]:
        return gettext("%(hours)sh%(minutes)sm") % parts
    return gettext("%(minutes)sm") % parts


def _recorded(trip: Trip) -> dict[str, str]:
    """Return a recorded trip's times and who recorded it, server-formatted.

    Args:
        trip: The trip, ``started_at`` set.

    Returns:
        ``start``, ``finish`` and ``duration`` (each "" when unknown) and
        ``by``, the organiser's display name or "".

    """
    finish = trip.finished_at
    return {
        "start": date_format(timezone.localtime(trip.started_at), "H:i")
        if trip.started_at
        else "",
        "finish": date_format(timezone.localtime(finish), "H:i") if finish else "",
        "duration": _spell_duration(trip),
        "by": shared_by_name(trip.created_by),
    }


def public_payload(line: Line) -> dict[str, Any]:
    """Build the FeatureCollection the map draws for a link holder.

    One route Feature, in the shape ``map.js``'s ``showTripRoute`` reads,
    built from an ALLOW-LIST so nothing private can ride along: the name,
    the line and its figures, the token and the two token-addressed
    endpoints the read-only sheet calls, and Save a copy's sign-in link
    back to ``/map/?line=<token>``. A trip adds its day
    (``trip_date``, ``trip_label``) and, once recorded, ``recorded``: its
    start, finish and duration, formatted here, and the organiser's
    display name. No notes, observations, people, meeting point, uuid,
    ``page_url`` or per-point time.

    Args:
        line: The trip or route behind a live link.

    Returns:
        A JSON-serialisable GeoJSON FeatureCollection.

    """
    token = line.line_token or ""
    render = current_render(line)
    properties: dict[str, Any] = {
        "kind": "route",
        "line_token": token,
        "name": line.display_name if isinstance(line, Trip) else line.name,
        "bounds": line.bounds,
        "distance_m": line.distance_m,
        "ascent_m": render["ascent_m"],
        "descent_m": render["descent_m"],
        **{key: render[key] for key in _DRAWING_KEYS if key in render},
        "urls": {"terrain": reverse("lines:terrain", args=[token])},
        "save_url": reverse("lines:save", args=[token]),
        # Signed out, Save a copy signs in and comes back to the line: the
        # map strips ``?line=`` on arrival, so ``next`` is named here.
        "signin_url": "{}?{}".format(
            reverse("accounts:sign_in"),
            urlencode({"next": f"{reverse('public:map')}?line={token}"}),
        ),
    }
    if isinstance(line, Trip):
        properties["trip_date"] = line.date.isoformat()
        properties["trip_label"] = trip_eyebrow(line)
        if line.started_at is not None:
            properties["recorded"] = _recorded(line)
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": render["geometry"]},
                "properties": properties,
            }
        ],
    }


def terrain_rows(line: Line) -> list[dict[str, Any]]:
    """Return a line's terrain rows, one per segment, with no coordinate.

    Args:
        line: The trip or route behind a live link.

    Returns:
        The stored render's ``rows``.

    """
    return list(current_render(line).get("rows", []))


# ---------------------------------------------------------------------------
# Save a copy
# ---------------------------------------------------------------------------


def untimed_line(line: Line) -> ParsedRoute:
    """Return a line as Save a copy writes it: untimed, named after it.

    The shape ``parse_gpx`` returns, so ``save_parsed_route`` stores it
    like a dropped file. The times are stripped and ``started_at``,
    ``finished_at`` left empty, so the copy is an ordinary route with no
    times and no link back to the line or its owner. SNOW-1736:
    ``timing`` holds the lift rides alone, in metres along the line
    (``copied_timing``). SNOW-1732: a kept line's ``breaks`` travel with
    it, so the copy has the same gaps.

    Args:
        line: The trip or route.

    Returns:
        The untimed parsed track.

    """
    name = line.display_name if isinstance(line, Trip) else line.name
    return ParsedRoute(
        name=name,
        points=strip_time(line.points),
        distance_m=line.distance_m,
        ascent_m=line.ascent_m,
        descent_m=line.descent_m,
        started_at=None,
        finished_at=None,
        point_count=line.point_count,
        bounds=list(line.bounds),
        track_count=1,
        source_point_count=line.source_point_count or line.point_count,
        timing=copied_timing(line.points, line.timing, line.breaks),
        breaks=list(line.breaks or []),
    )


def save_copy(user: "User", line: Line) -> Route:
    """Save a linked line onto the reader's account as an untimed route.

    Cap-checked early, before the copy is built, and again under the lock
    inside ``save_parsed_route``, which also resolves the regions it
    crosses stretch by stretch (SNOW-1732) and queues its terrain.

    Args:
        user: The signed-in reader.
        line: The trip or route behind a live link.

    Returns:
        The new route.

    Raises:
        apps.routes.services.routes.RouteLimitReached: At the cap.

    """
    _assert_under_cap(user)
    route = save_parsed_route(user, untimed_line(line))
    logger.info("Line copy saved: user=%s copy=%s", user.pk, route.uuid)
    return route
