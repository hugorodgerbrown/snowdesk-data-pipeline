"""
apps/routes/services/pending_uploads.py — an explorer route awaiting its Save.

A route carried over from the GPX Explorer, waiting in the session (SNOW-1542).

The explorer (gpx.snowdesk.info) analyses a file and keeps nothing. Its
"Open this route in Snowdesk" button posts the same file again, and only
then is the parsed track stashed here, in the session the two hosts share
(SNOW-1541's cookie), before the visitor is sent to Snowdesk's map. The map
draws it, the routes panel lists it with a Save, and a Save writes it to the
visitor's account through ``routes.save_parsed_route`` — the one write an
upload makes.

Four concerns, in the order an entry travels through them:

- ``stash_pending_upload`` — the explorer's hand-off writes the entry,
  replacing any earlier one. One entry per session: a second route opened
  from the explorer replaces the first unsaved one.
- ``pending_upload`` — reads it back, pruning an expired or malformed
  entry as it reads.
- ``draft_pending_route`` — the entry as an UNSAVED Route, so the map layer
  and the panel row are built by the code that builds a saved one.
- ``claim_pending_upload`` — the Save: one Route on the account, then the
  entry is dropped.

**Why the session, and why only the parsed track.** It is the pending-share
precedent (``shares.py``;
``docs/decisions/route-share-pending-claim-in-session.md``): the visitor
may not be signed in, the sign-in round trip is exactly where a URL would
lose the route, and Django carries session data across ``login()``.
Sessions are database rows here, so a track of up to ``MAX_POINTS`` points
is a row of tens of kilobytes for at most
``settings.ROUTE_UPLOAD_PENDING_MAX_AGE_S`` (an hour). The FILE is still
parsed and dropped, as every upload's is; see
``docs/decisions/a-pending-upload-lives-in-the-session.md``.

**The datetime round trip.** The session uses Django's JSON serializer, and
``ParsedRoute.started_at`` / ``finished_at`` are aware datetimes, which JSON
cannot hold. They are stored as ISO-8601 strings and parsed back on read.
Anything that does not parse back to the shape this module writes — a
datetime with no offset among them — reads as no entry, so a stale or
tampered row never raises halfway through rendering the map page.
"""

from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from django.conf import settings
from django.urls import reverse
from django.utils import timezone

from apps.routes.models import Route
from apps.routes.services.gpx import ParsedRoute
from apps.routes.services.routes import _assert_under_cap, save_parsed_route

if TYPE_CHECKING:
    from django.contrib.auth.models import User
    from django.contrib.sessions.backends.base import SessionBase

logger = logging.getLogger(__name__)

# The session key the entry lives under, beside ``shares.PENDING_SESSION_KEY``.
# Its own constant because three modules read it (the explorer writes, the
# routes views read and drop, the map context asks whether it is there).
PENDING_UPLOAD_SESSION_KEY = "route_upload"

# The fixed identity a pending upload is drawn and listed under. A pending
# share is keyed on its token, and the map and the panel key every pending
# route that way; a session holds one upload at most, so one fixed value
# serves, and it can never collide with a share token (``token_urlsafe(8)``
# is eleven characters).
PENDING_UPLOAD_TOKEN = "upload"  # noqa: S105 — an identity, not a secret

# The query parameter the explorer's hand-off lands on /map/ with, which
# static/js/route_upload_core.js consumes and strips.
DEEP_LINK_PARAM = "route_upload"

# The ParsedRoute fields held as ISO-8601 strings in the session.
_DATETIME_FIELDS = ("started_at", "finished_at")


class NoPendingUpload(Exception):
    """Raised when a claim finds no live pending upload in the session."""


@dataclass(frozen=True)
class PendingUpload:
    """One route carried over from the explorer, not yet saved.

    Attributes:
        parsed: The parsed track, exactly as ``parse_gpx`` returned it.
        source_filename: The explorer's file name, kept as the row's label.
        expires_at: When the entry stops being offered.

    """

    parsed: ParsedRoute
    source_filename: str
    expires_at: datetime


def _encode(parsed: ParsedRoute) -> dict[str, Any]:
    """Return a ParsedRoute as JSON-safe fields, datetimes as ISO strings.

    Args:
        parsed: The parsed track.

    Returns:
        A dict the JSON session serializer can hold.

    """
    fields = dataclasses.asdict(parsed)
    for name in _DATETIME_FIELDS:
        value = fields[name]
        fields[name] = value.isoformat() if value is not None else None
    return fields


def _aware(value: object) -> datetime:
    """Parse one stored ISO-8601 string back to an aware datetime.

    Args:
        value: What the session held.

    Returns:
        The aware datetime.

    Raises:
        ValueError: When the value is not an ISO string with an offset.

    """
    if not isinstance(value, str):
        raise ValueError(f"not an ISO string: {value!r}")
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError(f"naive datetime: {value!r}")
    return parsed


def _decode(raw: object) -> PendingUpload:
    """Rebuild a PendingUpload from what the session held.

    Args:
        raw: The session value.

    Returns:
        The entry.

    Raises:
        ValueError, TypeError, KeyError: When ``raw`` is not the shape
            ``stash_pending_upload`` writes.

    """
    if not isinstance(raw, dict):
        raise TypeError("entry is not a dict")
    fields = dict(raw["parsed"])
    for name in _DATETIME_FIELDS:
        value = fields[name]
        fields[name] = None if value is None else _aware(value)
    if not isinstance(fields.get("points"), list):
        raise TypeError("points is not a list")
    bounds = fields.get("bounds")
    if not isinstance(bounds, list) or len(bounds) != 4:
        raise TypeError("bounds is not a bbox")
    filename = raw["source_filename"]
    if not isinstance(filename, str):
        raise TypeError("source_filename is not a string")
    return PendingUpload(
        # An unknown or missing field is a TypeError here, which is the
        # stale-shape case this function exists to refuse.
        parsed=ParsedRoute(**fields),
        source_filename=filename,
        expires_at=_aware(raw["expires_at"]),
    )


def map_url() -> str:
    """Return the map path a pending upload is framed on: ``/map/?route_upload=1``.

    Returns:
        The root-relative path.

    """
    return f"{reverse('public:map')}?{DEEP_LINK_PARAM}=1"


def signin_url() -> str:
    """Return the sign-in URL that comes back to the pending upload.

    The panel row's "Sign in to save this route" and the map rail's both
    send the visitor here, so signing in lands back on the map with the
    route framed and its Save in view, rather than on a bare map.

    Returns:
        ``/accounts/sign-in/?next=/map/%3Froute_upload%3D1``.

    """
    return f"{reverse('accounts:sign_in')}?{urlencode({'next': map_url()})}"


def stash_pending_upload(
    session: "SessionBase", parsed: ParsedRoute, source_filename: str
) -> None:
    """Hold a parsed track in the session until it is saved or expires.

    Replaces any earlier entry: a session holds one pending upload, and the
    route the visitor has just carried over is the one they mean.

    Args:
        session: The request's session.
        parsed: The parsed track.
        source_filename: The file's name, kept as a label.

    """
    expires_at = timezone.now() + timedelta(
        seconds=settings.ROUTE_UPLOAD_PENDING_MAX_AGE_S
    )
    session[PENDING_UPLOAD_SESSION_KEY] = {
        "parsed": _encode(parsed),
        "source_filename": source_filename,
        "expires_at": expires_at.isoformat(),
    }
    session.modified = True
    logger.info(
        "Pending upload stashed: points=%d expires_at=%s",
        parsed.point_count,
        expires_at.isoformat(),
    )


def drop_pending_upload(session: "SessionBase") -> None:
    """Remove the session's pending upload, if it holds one.

    Silent when there is none: a double-submitted Save reaches here twice,
    and dropping nothing must not create a session for a visitor who had
    none.

    Args:
        session: The request's session.

    """
    if PENDING_UPLOAD_SESSION_KEY in session:
        del session[PENDING_UPLOAD_SESSION_KEY]
        session.modified = True


def pending_upload(session: "SessionBase") -> PendingUpload | None:
    """Return the session's live pending upload, pruning a dead one.

    A dictionary lookup and no query, so the map page can ask on every load.
    An entry that has expired, or that does not read back as the shape
    ``stash_pending_upload`` writes, is dropped here and reads as none.

    Args:
        session: The request's session.

    Returns:
        The entry, or None.

    """
    raw = session.get(PENDING_UPLOAD_SESSION_KEY)
    if raw is None:
        return None
    try:
        upload = _decode(raw)
    except (ValueError, TypeError, KeyError) as exc:
        logger.info("Pending upload unreadable, dropped: %s", exc)
        drop_pending_upload(session)
        return None
    if upload.expires_at <= timezone.now():
        drop_pending_upload(session)
        return None
    return upload


def draft_pending_route(upload: PendingUpload) -> Route:
    """Return the pending upload as an UNSAVED Route, for display only.

    The same fields ``save_parsed_route`` writes, so the panel row and the
    map feature read it exactly as they will read the saved row. Never
    saved: it has no user, and no terrain has been sampled for it.

    Args:
        upload: The pending upload.

    Returns:
        A Route instance that has not been written to the database.

    """
    parsed = upload.parsed
    name_max = Route._meta.get_field("name").max_length or 0
    filename_max = Route._meta.get_field("source_filename").max_length or 0
    return Route(
        name=parsed.name[:name_max],
        source_filename=upload.source_filename[:filename_max],
        points=parsed.points,
        distance_m=parsed.distance_m,
        ascent_m=parsed.ascent_m,
        descent_m=parsed.descent_m,
        started_at=parsed.started_at,
        finished_at=parsed.finished_at,
        timing=parsed.timing,
        gpx_element=parsed.element.upper(),
        gpx_creator=parsed.creator,
        point_count=parsed.point_count,
        source_point_count=parsed.source_point_count,
        bounds=parsed.bounds,
    )


def claim_pending_upload(user: "User", session: "SessionBase") -> Route:
    """Save the session's pending upload to the user's account.

    The cheap unlocked cap check first, as every route write makes it, then
    ``save_parsed_route`` — the locked re-check, the regions, the render,
    the create and the terrain sampling after the commit. The entry is
    dropped only once the row exists, so a Save refused at the cap leaves
    the route on the map to try again after a delete.

    Args:
        user: The authenticated user saving it.
        session: The request's session.

    Returns:
        The newly created Route.

    Raises:
        NoPendingUpload: When the session holds no live pending upload.
        apps.routes.services.routes.RouteLimitReached: When ``user`` is
            already at ``settings.ROUTES_MAX_PER_USER``.

    """
    upload = pending_upload(session)
    if upload is None:
        raise NoPendingUpload("No pending upload in this session.")

    _assert_under_cap(user)
    route = save_parsed_route(
        user, upload.parsed, source_filename=upload.source_filename
    )
    drop_pending_upload(session)
    logger.info("Pending upload saved: user=%s uuid=%s", user.pk, route.uuid)
    return route
