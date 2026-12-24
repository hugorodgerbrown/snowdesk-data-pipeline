"""
apps/explorer/services/kml.py — the one track in a KML document.

KML is what Google Earth and Google My Maps save. It holds a map rather
than a recording, so there may be many lines in it, or none. ``read_kml``
picks one and returns it; ``apps.explorer.services.source`` writes it out as
GPX.

What is read, and why:

* **``<gx:Track>``** is a recording: a list of ``<when>`` and a list of
  ``<gx:coord>`` in step. Lists of different lengths cannot be paired, so
  their times are dropped. A ``<gx:MultiTrack>``'s tracks are the segments
  of one recording.
* **``<LineString>``** is a drawn line, with no times. The day then has its
  legs and heights but no lifts, stops or speeds. A ``<MultiGeometry>``'s
  lines are the segments of one track.
* **Which line.** A recording before a drawn line, then the longest: a map
  of several lines has no first one that means anything.
* **Heights.** Google writes a height of 0 for a line drawn on the ground,
  and one measured from the ground in some modes. Neither is an altitude, so
  both are dropped, and the terrain model gives the heights.

A map saved "to keep data up to date" holds a ``<NetworkLink>`` and no line.
The link is never followed; ``LinkedMapError`` says what the file is.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from itertools import islice
from typing import TYPE_CHECKING, Any

from defusedxml.ElementTree import ParseError, fromstring

from apps.core.coordinates import InvalidCoordinatesError, validate_coordinates
from apps.routes.services.gpx import GPXParseError
from track.geo import haversine_m

if TYPE_CHECKING:
    # Type-only, as in apps/routes/services/gpx.py: defusedxml returns
    # plain stdlib elements.
    # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
    from xml.etree.ElementTree import Element  # noqa: S405

logger = logging.getLogger(__name__)

#: The most points read from one document. A coordinate can be four bytes
#: long, so the upload's size cap alone would let a million through.
MAX_KML_POINTS = 200_000

#: The ``altitudeMode`` values measured from the ground, not the sea.
_RELATIVE_MODES = frozenset({"relativeToGround", "relativeToSeaFloor"})

_MIN_POINTS = 2

_KML_ROOT = re.compile(rb"<(?:\w+:)?kml[\s>]")

#: One coordinate of a ``<coordinates>`` list, which whitespace separates.
_ENTRY = re.compile(r"\S+")

# How far in the root element may start, past a declaration and comments.
_ROOT_WITHIN = 4096

#: ``(lon, lat, ele, time)``, the time as the file writes it.
type Point = tuple[float, float, float | None, str | None]


class LinkedMapError(GPXParseError):
    """Raised for a KML that only links to a map kept online."""


@dataclass
class KMLTrack:
    """One line of a KML document.

    Attributes:
        name: Its placemark's name, or "".
        segments: Its points, segment by segment.

    """

    name: str
    segments: list[list[Point]] = field(default_factory=list)

    @property
    def timed(self) -> bool:
        """Return whether every point has a time."""
        return all(point[3] for segment in self.segments for point in segment)

    @property
    def length_m(self) -> float:
        """Return the length of its segments, without the gaps between."""
        return sum(
            haversine_m(a[1], a[0], b[1], b[0])
            for segment in self.segments
            for a, b in zip(segment, segment[1:], strict=False)
        )


def is_kml(content: bytes) -> bool:
    """Return whether a file's bytes open a KML document.

    Args:
        content: The file's bytes.

    Returns:
        True when a ``<kml>`` element starts near the top.

    """
    return _KML_ROOT.search(content[:_ROOT_WITHIN]) is not None


def read_kml(raw: bytes) -> KMLTrack:
    """Return the track a KML document holds.

    Args:
        raw: The document's bytes.

    Returns:
        A recording if there is one, else a drawn line; the longest, where
        there are several.

    Raises:
        LinkedMapError: The document only links to a map online.
        GPXParseError: The document cannot be read, holds no line of two
            points, or holds more than ``MAX_KML_POINTS``.

    """
    try:
        root = fromstring(raw)
    except ParseError as exc:
        raise GPXParseError(f"Not a well-formed XML document: {exc}") from exc
    except ValueError as exc:
        # defusedxml's EntitiesForbidden / DTDForbidden family.
        raise GPXParseError(f"Rejected XML document: {exc}") from exc

    tracks = list(_tracks(root))
    if not tracks:
        if next(_named(root, "NetworkLink"), None) is not None:
            raise LinkedMapError("The KML holds a NetworkLink and no line.")
        raise GPXParseError("The KML holds no line.")
    logger.info("Explorer read a KML file: lines=%s", len(tracks))
    return max(tracks, key=lambda track: (track.timed, track.length_m))


def _named(parent: "Element", name: str) -> Iterator["Element"]:
    """Yield ``parent``'s descendants with a local name, in document order.

    KML and its ``gx:`` extension use several namespaces, by version.

    Args:
        parent: The element to search under.
        name: The local tag name.

    Yields:
        Each match.

    """
    for element in parent.iter():
        if element.tag.rpartition("}")[2] == name:
            yield element


def _text(parent: "Element", name: str) -> str:
    """Return the first ``name`` under ``parent``, stripped, or "".

    Args:
        parent: The element to search under.
        name: The local tag name.

    Returns:
        Its text.

    """
    found = next(_named(parent, name), None)
    return "" if found is None else (found.text or "").strip()


def _tracks(root: "Element") -> Iterator[KMLTrack]:
    """Yield each placemark's recording, or its drawn line.

    Args:
        root: The document's root.

    Yields:
        The tracks with a segment of two points or more.

    Raises:
        GPXParseError: A coordinate is not a number, or there are too many.

    """
    total = 0
    for placemark in _named(root, "Placemark"):
        for tag, read in (("Track", _recorded), ("LineString", _drawn)):
            segments = []
            for element in _named(placemark, tag):
                points = read(element, MAX_KML_POINTS - total)
                total += len(points)
                if len(points) >= _MIN_POINTS:
                    segments.append(points)
            if segments:
                yield KMLTrack(_text(placemark, "name"), segments)
                break


def _within(entries: Iterable[Any], budget: int) -> list[Any]:
    """Return a geometry's coordinates, refusing it past the budget.

    Counted before any is turned into a point, so a file over the cap costs
    no more than one at it.

    Args:
        entries: The coordinates, unread.
        budget: How many more points the document may have.

    Returns:
        The coordinates.

    Raises:
        GPXParseError: There are more than ``budget``.

    """
    taken = list(islice(entries, budget + 1))
    if len(taken) > budget:
        raise GPXParseError(f"More than {MAX_KML_POINTS} points.")
    return taken


def _recorded(track: "Element", budget: int) -> list[Point]:
    """Return a ``<gx:Track>``'s points, timed where its lists agree.

    Args:
        track: The element.
        budget: How many more points the document may have.

    Returns:
        The points. An empty ``<gx:coord>``, a moment with no fix, is
        skipped along with its time.

    Raises:
        GPXParseError: A coordinate is not a number, or there are too many.

    """
    found = _within(_named(track, "coord"), budget)
    coords = [(coord.text or "").split(maxsplit=3) for coord in found]
    whens = [(when.text or "").strip() for when in _named(track, "when")]
    times: list[str | None] = list(whens)
    if len(whens) != len(coords):
        times = [None] * len(coords)
    points = [
        _point(parts, time or None)
        for parts, time in zip(coords, times, strict=True)
        if parts
    ]
    return _with_real_heights(points, track)


def _drawn(line: "Element", budget: int) -> list[Point]:
    """Return a ``<LineString>``'s points, untimed.

    Args:
        line: The element.
        budget: How many more points the document may have.

    Returns:
        The points.

    Raises:
        GPXParseError: A coordinate is not a number, or there are too many.

    """
    # Matched one at a time: ``split`` would build every one to count them.
    coordinates = _within(_ENTRY.finditer(_text(line, "coordinates")), budget)
    return _with_real_heights(
        [_point(entry[0].split(",", 3), None) for entry in coordinates], line
    )


def _point(parts: list[str], time: str | None) -> Point:
    """Return one ``lon, lat[, height]`` as a point.

    Args:
        parts: The coordinate's numbers, as text.
        time: Its time, or None.

    Returns:
        The point.

    Raises:
        GPXParseError: There are under two, one is not a number, or the
            place is not on Earth.

    """
    try:
        numbers = [float(part) for part in parts[:3]]
        lon, lat = numbers[:2]
        validate_coordinates(lat, lon)
    except (InvalidCoordinatesError, ValueError) as exc:
        raise GPXParseError(f"Not a KML coordinate: {parts[:3]}") from exc
    height = numbers[2] if len(numbers) > 2 and math.isfinite(numbers[2]) else None
    return lon, lat, height, time


def _with_real_heights(points: list[Point], geometry: "Element") -> list[Point]:
    """Return the points, their heights dropped when they are no altitude.

    Args:
        points: The points of one geometry.
        geometry: The element, for its ``altitudeMode``.

    Returns:
        The same points, or every one with no height.

    """
    if _text(geometry, "altitudeMode") not in _RELATIVE_MODES and any(
        point[2] for point in points
    ):
        return points
    return [(lon, lat, None, time) for lon, lat, _ele, time in points]
