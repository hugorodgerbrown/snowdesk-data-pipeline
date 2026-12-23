"""
apps/routes/services/gpx.py — Parse an uploaded GPX file into a stored track.

One public entry point, ``parse_gpx``: raw ``.gpx`` bytes in, a
``ParsedRoute`` out. Its second half, ``build_parsed_route`` (with
``time_span``), measures, times and thins a track whatever it was read
from, and is shared with ``apps.routes.services.fit.parse_fit``
(SNOW-1652), so a FIT and a GPX of one day give the same figures.
Nothing here touches the database, and nothing here writes the uploaded
file anywhere — the bytes are parsed and dropped (see
``docs/decisions/gpx-uploads-are-parsed-not-stored.md``).

What the parser accepts, and why:

* **``<trk>`` and ``<rte>`` both count.** A recorded track and a planned
  route are the same thing to us — an ordered list of coordinates — and a
  planning tool that exports one rather than the other should not be a
  failed upload. ``<trk>`` wins when a file carries both.
* **Multiple ``<trkseg>`` are concatenated in document order.** A segment
  break marks a GPS signal gap, not a separate journey; joining them
  yields the one polyline the user recorded.
* **The chosen element and the file's ``creator`` are kept** (SNOW-1537),
  as ``element`` (``"trk"`` or ``"rte"``) and ``creator``, the root's
  ``creator`` attribute stripped and cut to ``CREATOR_MAX_LENGTH``. They
  are the file's provenance: a ``<trk>`` is recorded, a ``<rte>``
  planned. The figures treat the two alike.
* **``<wpt>`` is ignored.** A waypoint is a standalone marker, not part of
  any path — a file holding only waypoints has no route in it and is
  rejected.
* **The first usable track wins** when a file holds several (SNOW-996) —
  the first ``<trk>`` with at least two points, so an empty first track
  no longer sinks a file whose second one is fine; a ``<rte>`` is read
  only when no ``<trk>`` qualifies. The caller is told how many elements
  of the chosen type the file held (``track_count``, every one, usable or
  not) and which it took (``track_position``), so the upload can say so
  rather than silently dropping the rest.
* **Missing ``<ele>`` leaves ``ascent_m`` and ``descent_m`` as ``None``.**
  Reporting zero climb for a file that simply never recorded elevation
  would state a fact we do not have. The two figures are always known or
  unknown together — they are read off the same series.
* **Every point keeps its own ``<time>``, or none does** (SNOW-750,
  SNOW-751). A recorded track carries one on every point: each stored
  point becomes ``[lon, lat, ele, t]``, ``t`` whole seconds since the
  first point, and the span between the ends is the route's elapsed time.
  The pauses and signal gaps are worked out from the full-resolution
  series before it is thinned (``track.timing.detect_pauses``), because
  the file is not kept, and so are the lift rides (SNOW-994,
  ``track.lifts.detect_lifts``): stored in the timing record by time,
  with each ride's two station positions (SNOW-1546), and
  the climb a ride made left out of ``ascent_m``, because the skier sat
  through it. One missing or unparseable ``<time>``, or a series
  that runs backwards anywhere, makes the whole file untimed: three
  ordinates, and no ``started_at``, ``finished_at`` or ``timing`` —
  unknown, on the same rule as elevation. A fully timed ``<rte>`` is timed
  like a ``<trk>``. See ``docs/decisions/a-stored-point-carries-its-time.md``.

Parsing goes through ``defusedxml.ElementTree`` rather than the stdlib
parser — the same choice, for the same reason, as the Météo-France DPBRA
path in ``apps/ingest/normalise/meteofrance/translator.py``: an XXE or
entity-bomb payload is rejected by the parser itself rather than by
validation we would have to remember to write.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import pairwise
from typing import TYPE_CHECKING, Any

from defusedxml.ElementTree import ParseError, fromstring
from django.utils.dateparse import parse_datetime

from apps.core.coordinates import InvalidCoordinatesError, validate_coordinates
from track.geo import haversine_m
from track.lifts import detect_lifts, within_ride
from track.timing import detect_pauses

if TYPE_CHECKING:
    # The ``Element`` type lives in the stdlib; defusedxml.fromstring returns
    # plain xml.etree.ElementTree.Element instances. This import is type-only —
    # no parser code reaches xml.etree at runtime — so the
    # ``use-defused-xml`` rule does not apply.
    # nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
    from xml.etree.ElementTree import Element  # noqa: S405

logger = logging.getLogger(__name__)

# Upper bound on the number of coordinates stored in ``Route.points``. A
# 30,000-point ride is perfectly ordinary for a watch recording at 1 Hz, and
# storing it verbatim would put roughly a megabyte of JSON in one column and
# hand the map a line with far more vertices than a screen has pixels. The
# bound is a hard guarantee, not a target: ``_simplify`` falls back to stride
# sampling if Douglas-Peucker has not got under it.
MAX_POINTS = 2_000

# Starting Douglas-Peucker tolerance, in degrees, and the number of times
# ``_simplify`` may double it. 1e-5 degrees is on the order of a metre, and
# 24 doublings reaches ~170 degrees — far past any real track, so the loop
# always terminates on the point bound rather than on the iteration count.
_INITIAL_TOLERANCE_DEG = 1e-5
_MAX_SIMPLIFY_ITERATIONS = 24

# The longest ``creator`` kept (SNOW-1537): ``Route.gpx_creator``'s
# max_length. A device name runs to a few dozen characters; anything longer
# is cut rather than refused, since the label is all it feeds.
CREATOR_MAX_LENGTH = 64

# A polyline needs two ends. A one-point "track" has no length, no bounds
# worth fitting to and nothing to draw.
_MIN_POINTS = 2


class GPXParseError(Exception):
    """Raised when uploaded bytes are not a GPX file we can import.

    Covers malformed XML, a non-GPX document, a file with no ``<trk>`` or
    ``<rte>`` in it (waypoints only), a track too short to be a polyline,
    and out-of-range coordinates.
    """


@dataclass(frozen=True)
class ParsedRoute:
    """The result of ingesting one GPX file.

    Attributes:
        name: The name carried in the GPX, or "" when it names nothing.
        points: The simplified track, ``[[lon, lat, ele], …]`` in GeoJSON
            axis order, or ``[[lon, lat, ele, t], …]`` for a timed file,
            ``t`` whole seconds since ``started_at``. ``ele`` is ``None``
            where the source had no ``<ele>``.
        distance_m: Great-circle length of the **full-resolution** track.
        ascent_m: Total positive elevation gain over the full-resolution
            track, or ``None`` when the file carried no elevation at all.
        descent_m: Total elevation loss over the full-resolution track, as
            a positive magnitude, or ``None`` on the same condition —
            the two are always known or unknown together.
        started_at: The first track point's ``<time>``, tz-aware, or
            ``None`` when the file carries no usable timing.
        finished_at: The last track point's ``<time>``, tz-aware, or
            ``None``. Always known or unknown together with
            ``started_at`` — the pair is read and validated as one.
        point_count: ``len(points)`` — what is stored, not what was read.
        bounds: GeoJSON bbox over ``points``:
            ``[min_lon, min_lat, max_lon, max_lat]``.
        track_count: How many elements of the chosen type (``<trk>``, or
            ``<rte>`` when the import fell back to one) the file held,
            usable or not. Greater than 1 means the rest were dropped, and
            the caller is expected to say so.
        track_position: The chosen element's 1-based position among those
            ``track_count``, in document order — above 1 when earlier ones
            were skipped as too short to be a polyline.
        source_point_count: How many coordinates were read before
            simplification, so a caller can report what was thinned.
        timing: The timing record (``track.timing.detect_pauses``) of the
            full-resolution series, or ``None`` for an untimed file.
        element: ``"trk"`` or ``"rte"``, the element the points were read
            from (SNOW-1537).
        creator: The root's ``creator`` attribute, stripped and cut to
            ``CREATOR_MAX_LENGTH``, or "" when the file names none.
        breaks: A kept line's gaps (SNOW-1732), for a copy handed over as
            a parsed track; empty for a file.

    """

    name: str
    points: list[list[float | None]]
    distance_m: float
    ascent_m: float | None
    descent_m: float | None
    started_at: datetime | None
    finished_at: datetime | None
    point_count: int
    bounds: list[float]
    track_count: int
    source_point_count: int
    track_position: int = 1
    timing: dict[str, Any] | None = None
    element: str = "trk"
    creator: str = ""
    # SNOW-1732: a kept line's gaps, when a copy of one is handed over as a
    # parsed track (a shared trip's Save to Snowdesk). A file has none.
    breaks: list[int] = field(default_factory=list)


# ---------------------------------------------------------------------------
# XML helpers
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    """Return an element tag's local name, dropping any ``{namespace}``.

    GPX 1.0 and 1.1 use different namespace URIs and some exporters emit
    none at all, so every lookup in this module matches on the local name
    rather than on a fully-qualified tag.

    Args:
        tag: The raw ``element.tag`` string.

    Returns:
        The portion after the closing brace, or the whole tag if unnamespaced.

    """
    return tag.rpartition("}")[2]


def _find_all(parent: "Element", name: str) -> list["Element"]:
    """Return every descendant of ``parent`` with the given local name.

    ``Element.iter()`` yields in document order, which is what makes the
    "concatenate ``<trkseg>`` in document order" and "take the first
    ``<trk>``" rules well-defined.

    Args:
        parent: The element to search beneath (inclusive of itself).
        name: The local tag name to match.

    Returns:
        Matching elements in document order.

    """
    return [element for element in parent.iter() if _local(element.tag) == name]


def _child_text(parent: "Element", name: str) -> str:
    """Return the stripped text of ``parent``'s first direct child ``name``.

    Direct children only — a ``<trk>``'s own ``<name>``, never a
    ``<trkpt>``'s.

    Args:
        parent: The element whose children are searched.
        name: The local tag name to match.

    Returns:
        The child's stripped text, or "" when absent or empty.

    """
    for child in parent:
        if _local(child.tag) == name:
            return (child.text or "").strip()
    return ""


# ---------------------------------------------------------------------------
# Point extraction
# ---------------------------------------------------------------------------


def _point_from_element(element: "Element") -> tuple[float, float, float | None]:
    """Return ``(lon, lat, ele)`` for one ``<trkpt>`` / ``<rtept>``.

    Args:
        element: The point element, carrying ``lat`` and ``lon``
            attributes and an optional ``<ele>`` child.

    Returns:
        A ``(lon, lat, ele)`` triple in GeoJSON axis order. ``ele`` is
        ``None`` when the point has no usable ``<ele>``.

    Raises:
        GPXParseError: When ``lat``/``lon`` are missing, unparseable, or
            outside WGS-84 bounds.

    """
    raw_lat, raw_lon = element.get("lat"), element.get("lon")
    if raw_lat is None or raw_lon is None:
        raise GPXParseError("A track point is missing its lat/lon attributes.")
    try:
        latitude, longitude = float(raw_lat), float(raw_lon)
        # Rejects NaN/±Inf and out-of-range values before anything is
        # persisted or handed to shapely (SNOW-464).
        validate_coordinates(latitude, longitude)
    except InvalidCoordinatesError as exc:
        raise GPXParseError(f"Track point out of range: {exc}") from exc
    except ValueError as exc:
        raise GPXParseError(f"Unparseable track point: {exc}") from exc

    elevation: float | None = None
    raw_ele = _child_text(element, "ele")
    if raw_ele:
        try:
            candidate = float(raw_ele)
        except ValueError:
            # A malformed <ele> on an otherwise valid point is a gap in the
            # elevation series, not a broken file — the point still has a
            # position worth keeping.
            candidate = math.nan
        if math.isfinite(candidate):
            elevation = candidate

    return longitude, latitude, elevation


def _point_time(element: "Element") -> datetime | None:
    """Return one point's ``<time>`` as a tz-aware datetime, or ``None``.

    Reads a DIRECT child, via ``_child_text``. Every point in a real
    device export also carries an ``<extensions>`` subtree (heart rate,
    cadence, power), and a descendant search would walk into it — today
    Garmin's ``TrackPointExtension`` happens to hold nothing time-named,
    which is not a guarantee to build on.

    GPX 1.1 mandates UTC, so a timestamp that parses without an offset is
    stamped UTC rather than rejected. An unparseable one is a gap in the
    data, not a broken file — the same call ``<ele>`` already gets.

    Args:
        element: The point element.

    Returns:
        A tz-aware datetime, or ``None`` when absent or unparseable.

    """
    raw = _child_text(element, "time")
    if not raw:
        return None
    try:
        parsed = parse_datetime(raw)
    except ValueError:
        # Well-formed ISO shape, impossible value ("2026-02-30T…").
        return None
    if parsed is None:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _track_span(
    point_elements: list["Element"],
) -> tuple[datetime | None, datetime | None, list[int] | None]:
    """Return a track's two ends and every point's offset, or all ``None``.

    Reads each point's ``<time>`` and hands the series to ``time_span``.

    Args:
        point_elements: The chosen track's point elements, in document
            order.

    Returns:
        ``time_span``'s triple.

    """
    return time_span([_point_time(element) for element in point_elements])


def time_span(
    times: list[datetime | None],
) -> tuple[datetime | None, datetime | None, list[int] | None]:
    """Return a series' two ends and every point's offset, or all ``None``.

    All or nothing (SNOW-751): every point must carry a time and the
    series must never run backwards. A file timed at one end only cannot
    yield a duration, one timed with holes cannot give every stored point
    its time, and a series that runs backwards is corrupt or hand-edited;
    each answers ``(None, None, None)`` rather than half a fact. Shared by
    the GPX and FIT readers (SNOW-1652).

    Args:
        times: One tz-aware time per point, ``None`` where unknown.

    Returns:
        A ``(started_at, finished_at, offsets)`` triple — both ends
        tz-aware, ``offsets`` one whole number of seconds since
        ``started_at`` per point — or ``(None, None, None)``.

    """
    known = [time for time in times if time is not None]
    if not known or len(known) != len(times):
        return None, None, None
    if any(later < earlier for earlier, later in pairwise(known)):
        return None, None, None
    started_at = known[0]
    offsets = [round((time - started_at).total_seconds()) for time in known]
    return started_at, known[-1], offsets


def _first_usable(candidates: list["Element"], point_tag: str) -> int | None:
    """Return the index of the first candidate with enough points, or ``None``.

    Only point *elements* are counted — whether their coordinates parse is
    checked after selection, so a malformed point in the chosen track still
    fails the upload as it always has.

    Args:
        candidates: The file's ``<trk>`` (or ``<rte>``) elements, in
            document order.
        point_tag: ``"trkpt"`` or ``"rtept"``.

    Returns:
        The 0-based index of the first candidate holding at least
        ``_MIN_POINTS`` point elements, or ``None`` when none does.

    """
    for index, candidate in enumerate(candidates):
        if len(_find_all(candidate, point_tag)) >= _MIN_POINTS:
            return index
    return None


def _select_track(
    root: "Element",
) -> tuple[list["Element"], int, int, str, str]:
    """Choose the element list to read points from, preferring ``<trk>``.

    The first ``<trk>`` with at least two points wins; a ``<rte>`` is read
    only when no ``<trk>`` qualifies, under the same rule. When nothing
    qualifies the first element of the preferred type is returned, so the
    caller's "needs at least 2 points" check rejects it exactly as before.

    Args:
        root: The parsed ``<gpx>`` root element.

    Returns:
        A ``(point_elements, track_count, track_position, name, element)``
        tuple — the chosen track's points in document order, how many
        elements of the chosen type the file held, the chosen one's 1-based
        position among them, its own ``<name>`` (or ""), and which element
        type it is, ``"trk"`` or ``"rte"`` (SNOW-1537).

    Raises:
        GPXParseError: When the file holds neither a ``<trk>`` nor a
            ``<rte>``.

    """
    tracks = _find_all(root, "trk")
    routes = _find_all(root, "rte")
    for candidates, point_tag, element in (
        (tracks, "trkpt", "trk"),
        (routes, "rtept", "rte"),
    ):
        index = _first_usable(candidates, point_tag)
        if index is not None:
            chosen = candidates[index]
            # Every point under the element, across all its <trkseg>
            # children, in document order — concatenating the segments.
            points = _find_all(chosen, point_tag)
            return (
                points,
                len(candidates),
                index + 1,
                _child_text(chosen, "name"),
                element,
            )

    # Nothing usable: hand back the preferred type's first element so the
    # caller's point-count check names what it found, as it always has.
    if tracks:
        return (
            _find_all(tracks[0], "trkpt"),
            len(tracks),
            1,
            _child_text(tracks[0], "name"),
            "trk",
        )
    if routes:
        return (
            _find_all(routes[0], "rtept"),
            len(routes),
            1,
            _child_text(routes[0], "name"),
            "rte",
        )

    raise GPXParseError(
        "No <trk> or <rte> found — a file of waypoints alone has no route in it."
    )


# ---------------------------------------------------------------------------
# Derived figures
# ---------------------------------------------------------------------------


def _total_distance_m(points: list[tuple[float, float, float | None]]) -> float:
    """Return the summed great-circle length of a point list, in metres.

    Args:
        points: ``(lon, lat, ele)`` triples in order.

    Returns:
        Total distance in metres; 0.0 for a list too short to have a leg.

    """
    # Points are ``(lon, lat, ele)`` — GeoJSON order — while ``haversine_m``
    # takes latitude first, per the project convention. Swap here rather than
    # keeping a second argument order in ``track/geo.py``.
    return sum(
        haversine_m(first[1], first[0], second[1], second[0])
        for first, second in zip(points, points[1:], strict=False)
    )


def _total_ascent_descent_m(
    points: list[tuple[Any, ...]],
    lifts: list[list[Any]] | None = None,
) -> tuple[float | None, float | None]:
    """Return total climb and total drop in metres, or ``(None, None)``.

    Only consecutive pairs where **both** points carry an elevation
    contribute, so a gap in the series is skipped rather than counted as a
    cliff. When no point in the track has an elevation at all the answer is
    ``(None, None)``: the file does not say, and zero would claim it does.

    Descent is returned as a **positive magnitude** — "1,100 m descent" is
    how a route is read, and a signed figure would need every display site
    to remember to flip it.

    The two are measured independently and neither is netted against the
    other: a lap that climbs 800 m and drops back down it carries 800 m of
    each, not zero of both. That is the whole point of reporting them as a
    pair — an out-and-back and a one-way traverse of the same length and
    the same climb are very different days on skis, and only the descent
    figure separates them.

    A pair whose two fixes both lie inside a lift ride (SNOW-994) counts
    in neither total: the skier sat on it, going up or, since SNOW-1559,
    down. A pair reaching outside a ride still counts.

    Args:
        points: ``(lon, lat, ele)`` triples in order, or
            ``(lon, lat, ele, t)`` when ``lifts`` is given.
        lifts: The rides, ``[t_from, t_to, …]`` on the points' ``t``, or
            None for no ride.

    Returns:
        An ``(ascent_m, descent_m)`` pair in metres, or ``(None, None)``
        when the track carries no elevation data.

    """
    elevations = [point[2] for point in points]
    if all(elevation is None for elevation in elevations):
        return None, None

    ascent = 0.0
    descent = 0.0
    for index, (previous, current) in enumerate(pairwise(elevations)):
        if previous is None or current is None:
            continue
        delta = current - previous
        if lifts and within_ride(lifts, points[index][3], points[index + 1][3]):
            continue
        if delta > 0:
            ascent += delta
        else:
            descent -= delta
    return ascent, descent


def _bounds(points: list[list[float | None]]) -> list[float]:
    """Return the GeoJSON bbox of a stored point list.

    Args:
        points: ``[lon, lat, ele]`` or ``[lon, lat, ele, t]`` entries —
            the stored, simplified track. Only the first two are read.

    Returns:
        ``[min_lon, min_lat, max_lon, max_lat]``.

    """
    longitudes = [float(point[0]) for point in points]  # type: ignore[arg-type]
    latitudes = [float(point[1]) for point in points]  # type: ignore[arg-type]
    return [min(longitudes), min(latitudes), max(longitudes), max(latitudes)]


# ---------------------------------------------------------------------------
# Simplification
# ---------------------------------------------------------------------------


def _stride_sample[P: tuple[Any, ...]](points: list[P], limit: int) -> list[P]:
    """Thin a point list to at most ``limit`` entries by even sampling.

    The backstop behind ``_simplify``: crude, but it cannot fail to meet
    the bound. Both endpoints are always kept so the line still starts and
    finishes where the track did.

    Args:
        points: ``(lon, lat, ele)`` triples, or ``(lon, lat, ele, t)``
            for a timed track, in order. Every kept entry is returned
            whole, so a point keeps its own ``t``.
        limit: Maximum number of points to return. Must be at least 2.

    Returns:
        A subsequence of ``points`` of length ``limit`` or fewer.

    """
    stride = math.ceil(len(points) / (limit - 1))
    sampled = points[::stride]
    if sampled[-1] != points[-1]:
        sampled.append(points[-1])
    return sampled


def _survivors_by_index[P: tuple[Any, ...]](
    coords: list[tuple[float, ...]], points: list[P]
) -> list[P] | None:
    """Return the originals the simplified vertices were, by their Z index.

    Args:
        coords: The simplified line's coordinates, ``(lon, lat, index)``.
        points: The originals, in order.

    Returns:
        The surviving originals, or ``None`` when any vertex lacks a whole,
        increasing, in-range index whose original has its coordinates.

    """
    survivors: list[P] = []
    previous = -1
    for coord in coords:
        if len(coord) < 3 or not float(coord[2]).is_integer():
            return None
        index = int(coord[2])
        if not previous < index < len(points):
            return None
        point = points[index]
        if point[0] != coord[0] or point[1] != coord[1]:
            return None
        survivors.append(point)
        previous = index
    return survivors


def _simplify[P: tuple[Any, ...]](points: list[P]) -> list[P]:
    """Reduce a track to at most ``MAX_POINTS`` coordinates.

    Uses shapely's Douglas-Peucker ``simplify`` over the (lon, lat) plane,
    doubling the tolerance until the result fits the bound. Elevation and
    time are kept out of the geometry handed to shapely; each vertex's Z is
    its own index instead, which GEOS carries through a 2D simplification,
    so every survivor maps back to exactly the original entry it was,
    recorded height and time and all — even in a run of identical fixes,
    or where the track revisits a position exactly (SNOW-751). Should a
    result ever come back without usable indices, the survivors are
    matched by walking their coordinates against the originals in order
    instead, as before; that walk takes the first equal coordinate.

    The shapely import is function-local, matching the convention documented
    in ``apps/regions/services/basemap_tiles.py``: shapely pulls in GEOS, and
    only the handful of call sites that need it should pay for that at
    import time.

    Args:
        points: ``(lon, lat, ele)`` triples, or ``(lon, lat, ele, t)``
            for a timed track, in order.

    Returns:
        The thinned track, or ``points`` unchanged when already within the
        bound.

    """
    from shapely.geometry import LineString  # noqa: PLC0415

    if len(points) <= MAX_POINTS:
        return points

    line = LineString(
        [(point[0], point[1], index) for index, point in enumerate(points)]
    )
    tolerance = _INITIAL_TOLERANCE_DEG
    coords: list[tuple[float, ...]] = list(line.coords)
    for _ in range(_MAX_SIMPLIFY_ITERATIONS):
        coords = list(line.simplify(tolerance, preserve_topology=False).coords)
        if len(coords) <= MAX_POINTS:
            break
        tolerance *= 2
    else:
        # Douglas-Peucker never got under the bound (a pathological track
        # of near-collinear-but-not-quite points). Guarantee it instead.
        logger.warning(
            "GPX simplification hit the iteration cap at %d points; "
            "falling back to stride sampling.",
            len(coords),
        )
        return _stride_sample(points, MAX_POINTS)

    by_index = _survivors_by_index(coords, points)
    if by_index is not None:
        return by_index

    # Re-attach elevations: walk the surviving coordinates against the
    # originals, both in order. The bound check is a guard on the
    # subsequence assumption above, not an expected path — if GEOS ever
    # returned a vertex we did not give it, degrade to stride sampling
    # rather than fail a user's upload with an IndexError.
    simplified: list[P] = []
    index = 0
    for longitude, latitude, *_ in coords:
        while index < len(points) and (
            points[index][0] != longitude or points[index][1] != latitude
        ):
            index += 1
        if index >= len(points):
            logger.warning(
                "GPX simplification produced a vertex absent from the source "
                "track; falling back to stride sampling."
            )
            return _stride_sample(points, MAX_POINTS)
        simplified.append(points[index])
        index += 1
    return simplified


def _creator(root: "Element") -> str:
    """Return the root's ``creator`` attribute, stripped and capped, or "".

    GPX 1.1 requires the attribute and names the device or app in it
    ("Suunto", "Garmin Connect"); GPX 1.0 makes it optional, and some
    exporters leave it empty. Either way the label then reads "Recorded"
    alone (SNOW-1537).

    Args:
        root: The parsed ``<gpx>`` root element.

    Returns:
        At most ``CREATOR_MAX_LENGTH`` characters, or "".

    """
    return (root.get("creator") or "").strip()[:CREATOR_MAX_LENGTH].strip()


def _child_text_in_metadata(root: "Element") -> str:
    """Return the file-level ``<metadata><name>`` text, or "".

    The fallback when the chosen track names itself but the file does —
    common in exports that title the document rather than the track.

    Args:
        root: The parsed ``<gpx>`` root element.

    Returns:
        The metadata name, stripped, or "".

    """
    for element in _find_all(root, "metadata"):
        name = _child_text(element, "name")
        if name:
            return name
    return ""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def parse_gpx(raw: bytes) -> ParsedRoute:
    """Parse GPX bytes into a stored-shape track with its derived figures.

    Args:
        raw: The raw bytes of the uploaded ``.gpx`` file.

    Returns:
        A ``ParsedRoute``. ``distance_m``, ``ascent_m``, ``descent_m``
        and ``timing`` are measured on the full-resolution track, and
        ``started_at`` / ``finished_at`` are read from its two ends;
        ``points``, ``point_count`` and ``bounds`` describe the simplified
        track that will be stored.

    Raises:
        GPXParseError: When the bytes are not well-formed XML, are not a
            GPX document, hold no ``<trk>``/``<rte>``, or hold fewer than
            two usable points.

    """
    try:
        root = fromstring(raw)
    except ParseError as exc:
        raise GPXParseError(f"Not a well-formed XML document: {exc}") from exc
    except ValueError as exc:
        # defusedxml raises its own EntityDeclared/DTDForbidden family here
        # for XXE and entity-bomb payloads — the whole reason parsing goes
        # through it rather than the stdlib parser.
        raise GPXParseError(f"Rejected XML document: {exc}") from exc

    if _local(root.tag) != "gpx":
        raise GPXParseError(f"Root element is <{_local(root.tag)}>, not <gpx>.")

    point_elements, track_count, track_position, track_name, kind = _select_track(root)
    source_points = [_point_from_element(element) for element in point_elements]
    if len(source_points) < _MIN_POINTS:
        raise GPXParseError(
            f"A route needs at least {_MIN_POINTS} points; found {len(source_points)}."
        )

    started_at, finished_at, offsets = _track_span(point_elements)
    return build_parsed_route(
        source_points,
        (started_at, finished_at, offsets),
        name=track_name or _child_text_in_metadata(root),
        track_count=track_count,
        track_position=track_position,
        element=kind,
        creator=_creator(root),
    )


def build_parsed_route(
    source_points: list[tuple[float, float, float | None]],
    span: tuple[datetime | None, datetime | None, list[int] | None],
    *,
    name: str = "",
    track_count: int = 1,
    track_position: int = 1,
    element: str = "trk",
    creator: str = "",
) -> ParsedRoute:
    """Measure a full-resolution track and thin it into a ``ParsedRoute``.

    The half of ``parse_gpx`` that knows nothing of XML, shared with
    ``apps.routes.services.fit.parse_fit`` (SNOW-1652) so a watch's FIT
    file and its GPX export of the same day give the same figures.

    Args:
        source_points: Every point read, ``(lon, lat, ele)``, at least two.
        span: ``time_span``'s triple for the same points.
        name: The name the file carries, or "".
        track_count: How many tracks of the chosen kind the file held.
        track_position: The chosen track's 1-based position.
        element: ``"trk"`` or ``"rte"``.
        creator: The file's creator, already cut to ``CREATOR_MAX_LENGTH``.

    Returns:
        The ``ParsedRoute``.

    """
    started_at, finished_at, offsets = span
    # Distance, ascent and descent come from the full-resolution track —
    # simplifying first would shorten the line and flatten both the climb
    # and the drop.
    distance_m = _total_distance_m(source_points)

    # SNOW-751: a timed file's points carry their own offset through
    # simplification, and its pauses and gaps are read off the full
    # series here, since nothing after this line can see it. SNOW-994:
    # so are its lift rides, and the climb they made is not the skier's.
    series: list[tuple[Any, ...]] = list(source_points)
    timing: dict[str, Any] | None = None
    lifts: list[list[Any]] = []
    if offsets is not None:
        series = [
            (*point, offset)
            for point, offset in zip(source_points, offsets, strict=True)
        ]
        timing = detect_pauses(series)
        # SNOW-1546: each ride keeps its two stations after the kind, so
        # ``track.lifts.ride_ranges_m`` can place its ends on the thinned
        # line: ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]``.
        lifts = [[ride[0], ride[1], None, *ride[2:]] for ride in detect_lifts(series)]
        # ``lifts_checked`` is False until the map has named each ride's
        # kind (apps.routes.services.lift_kinds); with no ride there is
        # nothing to name.
        timing["lifts"] = lifts
        timing["lifts_checked"] = not lifts
    ascent_m, descent_m = _total_ascent_descent_m(series, lifts)

    points: list[list[float | None]] = [list(point) for point in _simplify(series)]

    return ParsedRoute(
        name=name,
        points=points,
        distance_m=distance_m,
        ascent_m=ascent_m,
        descent_m=descent_m,
        started_at=started_at,
        finished_at=finished_at,
        point_count=len(points),
        bounds=_bounds(points),
        track_count=track_count,
        source_point_count=len(source_points),
        track_position=track_position,
        timing=timing,
        element=element,
        creator=creator,
    )
