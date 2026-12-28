"""
apps/routes/services/device_tracks.py — a parsed track, held away from the server.

A GPX file is parsed once and not kept, so whoever has no account needs the
parsed track kept somewhere until they have one. Two places hold it:

- the session, for a route carried over from the GPX Explorer (SNOW-1542,
  ``pending_uploads.py``), which holds the fields as they are;
- the reader's own device, for a file a guest saved (SNOW-1762,
  docs/decisions/a-guests-saves-live-on-the-device.md), which holds them
  signed.

A device's track is SIGNED because it goes into an account without being
parsed again: its totals and pauses come from every recorded point, and the
thinned line has lost them. The signature says this server wrote it. It is
not encrypted, and need not be: the device had the file.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Any

from django.core import signing

from apps.routes.models import Route
from apps.routes.services.gpx import ParsedRoute

# What a track is signed for. Nothing else is signed with it, so no other
# signed value of ours can be posted as a track.
_SALT = "apps.routes.device_track"

# The shape of a signed track. A device may hold one for months, so a new
# shape takes a new number here and a reader for the old one.
_VERSION = 1

# The ParsedRoute fields held as ISO-8601 strings, which JSON can hold.
_DATETIME_FIELDS = ("started_at", "finished_at")


class BadTrack(ValueError):
    """A track this server did not sign, or can no longer read."""


def track_fields(parsed: ParsedRoute) -> dict[str, Any]:
    """Return a ParsedRoute as JSON-safe fields, datetimes as ISO strings.

    Args:
        parsed: The parsed track.

    Returns:
        A dict the JSON session serializer and the signer can hold.

    """
    fields = dataclasses.asdict(parsed)
    for name in _DATETIME_FIELDS:
        value = fields[name]
        fields[name] = value.isoformat() if value is not None else None
    return fields


def aware(value: object) -> datetime:
    """Parse one stored ISO-8601 string back to an aware datetime.

    Args:
        value: What was held.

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


def read_track_fields(raw: Any) -> ParsedRoute:
    """Rebuild a ParsedRoute from ``track_fields``' dict.

    Args:
        raw: What was held.

    Returns:
        The parsed track.

    Raises:
        ValueError, TypeError, KeyError: When ``raw`` is not that shape. An
            unknown or missing field is a TypeError; one added since with a
            default reads as its default.

    """
    fields = dict(raw)
    for name in _DATETIME_FIELDS:
        value = fields[name]
        fields[name] = None if value is None else aware(value)
    if not isinstance(fields.get("points"), list):
        raise TypeError("points is not a list")
    bounds = fields.get("bounds")
    if not isinstance(bounds, list) or len(bounds) != 4:
        raise TypeError("bounds is not a bbox")
    return ParsedRoute(**fields)


def encode_track(parsed: ParsedRoute) -> str:
    """Return a parsed track as text only this server can have written.

    The same track always gives the same text, with no time in it, so a
    device can tell that it holds one already.

    Args:
        parsed: The parsed track.

    Returns:
        The signed, compressed track: about 30 KB for a full one.

    """
    return signing.Signer(salt=_SALT).sign_object(
        {"v": _VERSION, "track": track_fields(parsed)}, compress=True
    )


def decode_track(raw: object) -> ParsedRoute:
    """Read back what ``encode_track`` wrote.

    Args:
        raw: What the device posted.

    Returns:
        The parsed track.

    Raises:
        BadTrack: It is not text, not signed here for this use, or not a
            shape this version reads.

    """
    if not isinstance(raw, str):
        raise BadTrack("not text")
    try:
        held = signing.Signer(salt=_SALT).unsign_object(raw)
        if held["v"] != _VERSION:
            raise BadTrack("unknown version")
        return read_track_fields(held["track"])
    except (signing.BadSignature, ValueError, TypeError, KeyError) as exc:
        # The type alone: a bad signature's message quotes what was posted.
        raise BadTrack(type(exc).__name__) from exc


def draft_track_route(parsed: ParsedRoute, source_filename: str = "") -> Route:
    """Return a parsed track as an UNSAVED Route, for display only.

    The same fields ``save_parsed_route`` writes, so a panel row and a map
    feature read it exactly as they will read the saved row. Never saved: it
    has no user, and no terrain has been sampled for it.

    Args:
        parsed: The parsed track.
        source_filename: The file's name, a label.

    Returns:
        A Route instance that has not been written to the database.

    """
    name_max = Route._meta.get_field("name").max_length or 0
    filename_max = Route._meta.get_field("source_filename").max_length or 0
    return Route(
        name=parsed.name[:name_max],
        source_filename=source_filename[:filename_max],
        points=parsed.points,
        breaks=list(parsed.breaks),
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
