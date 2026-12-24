"""
apps/routes/services/fit.py — Parse a FIT activity file into a stored track (SNOW-1652).

``parse_fit`` is the entry point: raw ``.fit`` bytes in, the same
``ParsedRoute`` ``apps.routes.services.gpx.parse_gpx`` gives out. A Suunto
workout reaches Snowdesk as FIT, because Suunto's workout API has no GPX
export (``GET /v3/workouts/{key}/fit``), and the tour it becomes must be
the tour a GPX upload of the same day would be: the measuring, timing and
thinning are ``gpx.build_parsed_route``, shared, so only the reading is
here. ``read_fit`` is that reading on its own, every positioned record at
full resolution, for the GPX Explorer, which writes a dropped FIT file out
as GPX (``apps.explorer.services.source``).

What is read, and why:

* **``record`` messages with a position.** A watch writes a record every
  second or so, and the first few before the GPS has a fix carry no
  position; those are skipped rather than refusing the file. Latitude and
  longitude are stored in semicircles and converted to degrees.
* **Altitude** is ``enhanced_altitude`` when the record has it, else
  ``altitude``; a record with neither is a gap in the elevation series,
  as a GPX point without ``<ele>`` is.
* **Every record's ``timestamp``**, through ``gpx.time_span``: all or
  nothing, never running backwards. A FIT activity always carries them, so
  a FIT track is a timed one.
* **The creator** is the ``file_id`` message's manufacturer, title-cased
  ("Suunto"), the provenance a GPX's ``creator`` attribute gives.

Refused, as ``FITParseError``: bytes that are not FIT, a file whose CRC
does not check or that ends early (a truncated download), and one with
fewer than two positioned records (an indoor workout, or a watch that
never found GPS). The bytes are parsed and dropped, as an upload's are
(docs/decisions/gpx-uploads-are-parsed-not-stored.md).

``fitdecode`` is a pure-Python reader (MIT); nothing here touches the
database.
"""

from __future__ import annotations

import io
import logging
import math
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import fitdecode

from apps.core.coordinates import InvalidCoordinatesError, validate_coordinates
from apps.routes.services.gpx import (
    CREATOR_MAX_LENGTH,
    ParsedRoute,
    build_parsed_route,
    time_span,
)

logger = logging.getLogger(__name__)

# Degrees per semicircle: FIT stores a coordinate as a signed 32-bit
# fraction of a half turn.
_DEGREES_PER_SEMICIRCLE = 180.0 / 2**31

# A polyline needs two ends, as in gpx.py.
_MIN_POINTS = 2

# What fitdecode lets out, besides its own FitError, for a field whose
# declared size or type is damaged: it converts the value unchecked.
_DAMAGED_FIELD_ERRORS = (
    ArithmeticError,
    AssertionError,
    AttributeError,
    LookupError,
    TypeError,
    ValueError,
    struct.error,
)


class FITParseError(Exception):
    """Raised when bytes are not a FIT activity Snowdesk can store.

    Covers bytes that are not FIT, a failed CRC, a truncated file, and a
    file with fewer than two records carrying a position.
    """


class FITNoTrackError(FITParseError):
    """Raised when a readable FIT file has too few positioned records.

    An indoor session or a watch with GPS off: the file is fine, it simply
    holds no track. Told apart from an unreadable file so a caller can stop
    asking for it, where a corrupt download is worth fetching again.
    """


def _number(value: Any) -> float | None:
    """Return ``value`` as a finite float, or ``None``.

    Args:
        value: A field value as fitdecode gives it.

    Returns:
        The float, or None when absent or not a finite number.

    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _field(frame: Any, name: str) -> Any:
    """Return a data frame's field value, or ``None`` when it has none.

    Args:
        frame: A ``fitdecode.FitDataMessage``.
        name: The field's profile name.

    Returns:
        The value, or None.

    """
    if not frame.has_field(name):
        return None
    return frame.get_value(name, fallback=None)


def _record_point(
    frame: Any,
) -> tuple[tuple[float, float, float | None], datetime | None] | None:
    """Return one ``record``'s ``(lon, lat, ele)`` and time, or ``None``.

    Args:
        frame: A ``record`` data message.

    Returns:
        The point and its time, or None when it carries no position.

    Raises:
        FITParseError: When the position is out of range.

    """
    lat_raw = _number(_field(frame, "position_lat"))
    lon_raw = _number(_field(frame, "position_long"))
    if lat_raw is None or lon_raw is None:
        return None
    latitude = lat_raw * _DEGREES_PER_SEMICIRCLE
    longitude = lon_raw * _DEGREES_PER_SEMICIRCLE
    try:
        validate_coordinates(latitude, longitude)
    except InvalidCoordinatesError as exc:
        raise FITParseError(f"Record out of range: {exc}") from exc
    elevation = _number(_field(frame, "enhanced_altitude"))
    if elevation is None:
        elevation = _number(_field(frame, "altitude"))
    stamp = _field(frame, "timestamp")
    when: datetime | None = None
    if isinstance(stamp, datetime):
        when = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    return (longitude, latitude, elevation), when


def _creator(frame: Any) -> str:
    """Return the ``file_id`` message's manufacturer, title-cased, or "".

    Args:
        frame: A ``file_id`` data message.

    Returns:
        "Suunto", say, cut to ``CREATOR_MAX_LENGTH``.

    """
    manufacturer = _field(frame, "manufacturer")
    if not isinstance(manufacturer, str):
        return ""
    return manufacturer.replace("_", " ").strip().title()[:CREATOR_MAX_LENGTH]


@dataclass(frozen=True)
class FITTrack:
    """The track a FIT file holds, as read and before any thinning.

    Attributes:
        points: Every positioned record's ``(lon, lat, ele)``, in order.
        times: Each point's instant, or None where a record has none.
        creator: The manufacturer, title-cased, or "".

    """

    points: list[tuple[float, float, float | None]]
    times: list[datetime | None]
    creator: str


def _data_messages(raw: bytes, max_messages: int | None) -> Iterator[Any]:
    """Yield a FIT file's data messages, in order.

    Args:
        raw: The file's bytes.
        max_messages: As ``read_fit``'s.

    Yields:
        Each ``fitdecode.FitDataMessage``.

    Raises:
        FITParseError: When the bytes cannot be read, or hold more than
            ``max_messages``.

    """
    count = 0
    try:
        with fitdecode.FitReader(
            io.BytesIO(raw), check_crc=fitdecode.CrcCheck.RAISE
        ) as reader:
            for frame in reader:
                if not isinstance(frame, fitdecode.FitDataMessage):
                    continue
                count += 1
                if max_messages is not None and count > max_messages:
                    raise FITParseError(f"More than {max_messages} messages.")
                yield frame
    except (fitdecode.FitError, *_DAMAGED_FIELD_ERRORS) as exc:
        raise FITParseError(f"Not a readable FIT file: {exc}") from exc


def read_fit(raw: bytes, *, max_messages: int | None = None) -> FITTrack:
    """Read every positioned record of a FIT file.

    Args:
        raw: The bytes of one FIT activity file.
        max_messages: The most data messages to read before refusing the
            file, for a caller reading a stranger's file on the request
            path; None for no bound. The bytes alone do not bound the work:
            a message can be as short as a single byte.

    Returns:
        The track, at least two points long.

    Raises:
        FITParseError: When the bytes are not a FIT file, fail their CRC,
            end early, hold more than ``max_messages`` or hold fewer than
            two positioned records.

    """
    points: list[tuple[float, float, float | None]] = []
    times: list[datetime | None] = []
    creator = ""
    for frame in _data_messages(raw, max_messages):
        if frame.name == "file_id" and not creator:
            creator = _creator(frame)
        elif frame.name == "record":
            read = _record_point(frame)
            if read is not None:
                points.append(read[0])
                times.append(read[1])

    if len(points) < _MIN_POINTS:
        raise FITNoTrackError(
            f"A track needs at least {_MIN_POINTS} positioned records; "
            f"found {len(points)}."
        )
    logger.debug("FIT parsed: %d positioned records", len(points))
    return FITTrack(points, times, creator)


def parse_fit(raw: bytes) -> ParsedRoute:
    """Parse FIT bytes into a stored-shape track with its derived figures.

    Args:
        raw: The bytes of one FIT activity file.

    Returns:
        A ``ParsedRoute``, timed, measured on the full-resolution track and
        thinned as ``parse_gpx``'s is.

    Raises:
        FITParseError: When ``read_fit`` refuses the bytes.

    """
    track = read_fit(raw)
    return build_parsed_route(
        track.points, time_span(track.times), element="trk", creator=track.creator
    )
