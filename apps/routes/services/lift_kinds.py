"""
apps/routes/services/lift_kinds.py — naming a ride's lift from the map (SNOW-994).

A ride is found at upload by its speed and shape alone
(``track.lifts.detect_lifts``), which says nothing about WHAT was ridden.
The map does: swisstopo's ``base.vt`` draws every Swiss lift line in its
``transportation`` layer with the kind as its ``class``, and OpenFreeMap's
OpenMapTiles planet draws the rest of the Alps with ``class`` set to
``aerialway`` and the kind in ``subclass``. So once a route with rides is
stored, ``resolve_lift_kinds`` reads the z14 tiles around each ride's two
stations and names the lift whose line ends at both.

## The match

A station is the ride's stored anchor for that end, the first or last
fix on the lift (SNOW-1546); for a ride stored before anchors, or an end
a trim cut, it is where the stored track was at that end's time
(``track.lifts.position_at``). A lift line matches when one of its ends
lies within ``STATION_MATCH_M`` of each station, in either order (a lift
ridden down is the same lift). A tile draws a long lift past its edge,
so each tile's piece is cut at the edge (``_clipped``) and pieces of one
kind are joined only where their ends meet (``_lines``): both stations
must sit at the two free ends of ONE connected line, never at the ends of
two lifts that share a kind. Of every match, the one whose two ends are nearest the
stations in sum wins. Inside Switzerland swisstopo is asked first and
OpenFreeMap only when it names nothing; beyond it, OpenFreeMap alone.

The tile's kind is mapped to the four the route shows (``KINDS``): a cable
car, a gondola, a chairlift or a drag lift. Anything else on the layer (a
zip line, a goods lift, a magic carpet) names nothing.

## Once, and never blocking

The task runs once per upload, after the commit, and only for a route
that rode something. Whatever it learns — a kind, or nothing because the
tiles did not answer — it writes ``lifts_checked: True``: an unknown kind
draws as a plain "Lift", and the map stops waiting for one. A refused or
failed fetch is logged and leaves that ride unknown; a 429 or a 5xx also
opens the breaker for ``LIFT_TILES`` (``apps.core.command_tasks``).

The write locks the row, re-reads it, and writes ``timing`` and the
render together, so an edit landing during the fetch is never undone.
The route's ``original`` (``apps.routes.services.edits``) holds a copy of
the timing record from before any edit, and its rides are named too, so
a Restore does not bring back a ride still waiting for its kind.

## A lift the owner marked (SNOW-1741)

Edit recording lets the owner mark a stretch the detection missed as a
lift (``original["marks"]["lifts_added"]``, ``apps.routes.services.edits``).
Its kind is unknown when it is saved, so the save sets ``lifts_checked``
False on the live timing and queues this task. A marked lift on a timed
line is a ride anchored at its two ends, named as any ride is; on an
untimed line it is a range in metres (``lift_ranges``), whose stations
are the line's points at its two ends (``track.day_legs.place_m``). The
mark itself is named the same way and the kind written back into it, so
the next save, a later cut and the panel keep it.

## A name, once found, is kept (SNOW-1740)

A record waiting for a kind (``lifts_checked`` False) may hold rides
named already beside one that is not: ``find_missed_lifts`` adds a ride
to a day whose other rides were named at upload. Only a ride with no kind
is looked up, so a fetch that fails, a breaker that is open or a map that
answers differently never overwrites a stored name. A ride added to the
original alone queues the task too.

## A tour's rides (SNOW-1562)

A tour is a ``Trip`` with a Route's recorded fields under the same names,
so its rides are named the same way: ``name_lifts`` and ``run_lift_kinds``
take the model, ``enqueue_lift_kinds`` the task to queue. The Route task,
``resolve_lift_kinds``, keeps its name and its ``route_pk`` argument so a
task already queued still runs; the tour's task lives in
``apps.trips.services.tours``, since this app may not import that one.
"""

from __future__ import annotations

import itertools
import logging
import math
from collections.abc import Callable
from typing import Any

import mapbox_vector_tile
import requests
from django.conf import settings
from django.db import models, transaction
from django.utils import timezone
from django_tasks import task

from apps.core.command_tasks import back_off, backing_off, calls_outside, wait_for_slot
from apps.routes.models import Route
from track.day_legs import place_m
from track.geo import haversine_m
from track.lifts import position_at, station_anchor
from track.stretches import clean_breaks

logger = logging.getLogger(__name__)

# The shared name for the two tile hosts, for wait_for_slot and the breaker.
LIFT_TILES = "lift-tiles"

# The zoom the lift lines are read at: z14 is where both tilesets carry
# every lift, and a tile is about 1.7 km across in the Alps.
LIFT_TILE_ZOOM = 14

# How near a lift line's end a station must be, metres.
STATION_MATCH_M = 50.0

# How near two pieces' ends must lie to be one lift line split by a tile
# edge, metres. Both are cut at the same edge (``_clipped``), so their ends
# meet to the tile's quantisation, well under a metre at z14.
JOIN_M = 5.0

# How many tiles one ride may ask for: a lift is a few km long, so its
# stations' tiles and those between hold at most a few. More is not a lift.
_MAX_TILES = 16

# Seconds between two tile requests, and how long a 429 or a 5xx keeps the
# hosts closed.
_TILE_PACE_S = 0.1
_BACK_OFF_S = 300.0
_REQUEST_TIMEOUT_S = 10

# Switzerland and Liechtenstein's bounding box, (west, south, east, north):
# a ride with a station inside it asks swisstopo first.
_SWISS_BBOX = (5.95, 45.81, 10.5, 47.81)

# The tile's kind to the route's. Swisstopo's ``class`` and OpenMapTiles'
# ``subclass`` share OpenStreetMap's ``aerialway`` values.
KINDS = {
    "cable_car": "cable_car",
    "gondola": "gondola",
    "mixed_lift": "gondola",
    "chair_lift": "chair_lift",
    "drag_lift": "drag_lift",
    "t-bar": "drag_lift",
    "j-bar": "drag_lift",
    "platter": "drag_lift",
    "rope_tow": "drag_lift",
}

# A lift line piece: its kind and its two ends as (lon, lat).
Piece = tuple[str, tuple[float, float], tuple[float, float]]
# Fetch one tile's bytes, or None when the host has nothing there.
Fetch = Callable[[str], bytes | None]


class LiftTileError(Exception):
    """Raised when a tile host fails to answer."""


def _tile_of(lon: float, lat: float, zoom: int = LIFT_TILE_ZOOM) -> tuple[int, int]:
    """Return the slippy-map tile ``(x, y)`` holding a point.

    Args:
        lon: Longitude, degrees.
        lat: Latitude, degrees.
        zoom: The zoom.

    Returns:
        The tile's column and row.

    """
    count = 2**zoom
    x = int((lon + 180.0) / 360.0 * count)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * count)
    return x, y


def _lon_lat(x: int, y: int, extent: int, coordinate: Any) -> tuple[float, float]:
    """Return a tile-local coordinate (y running down) as ``(lon, lat)``.

    Args:
        x: The tile's column.
        y: The tile's row.
        extent: The layer's extent.
        coordinate: ``[cx, cy]`` in the tile's own units.

    Returns:
        Degrees.

    """
    count = 2**LIFT_TILE_ZOOM
    px = (x + coordinate[0] / extent) / count
    py = (y + coordinate[1] / extent) / count
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py))))
    return px * 360.0 - 180.0, lat


def _kind_of(properties: dict[str, Any]) -> str | None:
    """Return a ``transportation`` feature's lift kind, or None.

    Args:
        properties: The feature's properties.

    Returns:
        One of ``KINDS``' values, or None when the feature is no lift.

    """
    value = properties.get("class")
    if value == "aerialway":
        value = properties.get("subclass")
    return KINDS.get(str(value)) if value else None


def _clipped(line: list[Any], extent: int) -> list[list[tuple[float, float]]]:
    """Return the runs of a tile-local line that lie inside the tile.

    A vector tile draws a line some way past its own edge (the buffer),
    so the same lift's pieces in two neighbouring tiles overlap rather
    than meet. Cut at the edge, each ends where the other begins, and the
    two join end to end (``match_kind``).

    Args:
        line: ``[[cx, cy], …]`` in the tile's own units.
        extent: The layer's extent.

    Returns:
        Each inside run, two or more points, in order.

    """
    runs: list[list[tuple[float, float]]] = []
    run: list[tuple[float, float]] = []
    for start, end in itertools.pairwise(line):
        inside = _clip_segment(start, end, extent)
        if inside is None or (run and run[-1] != inside[0]):
            runs.append(run)
            run = []
        if inside is None:
            continue
        first, last, leaves = inside
        run = run or [first]
        run.append(last)
        if leaves:
            runs.append(run)
            run = []
    runs.append(run)
    return [run for run in runs if len(run) >= 2]  # noqa: PLR2004 — a line has two points


def _clip_segment(
    start: Any, end: Any, extent: int
) -> tuple[tuple[float, float], tuple[float, float], bool] | None:
    """Return the part of one segment inside the tile (Liang–Barsky).

    Args:
        start: ``[cx, cy]``, tile units.
        end: The same.
        extent: The layer's extent.

    Returns:
        ``(first, last, leaves)`` — ``leaves`` when it exits the tile
        before ``end`` — or None when no part of it is inside.

    """
    x0, y0 = float(start[0]), float(start[1])
    dx, dy = float(end[0]) - x0, float(end[1]) - y0
    low, high = 0.0, 1.0
    for p, q in ((-dx, x0), (dx, extent - x0), (-dy, y0), (dy, extent - y0)):
        if p == 0:
            if q < 0:
                return None
            continue
        if p < 0:
            low = max(low, q / p)
        else:
            high = min(high, q / p)
    if low > high:
        return None
    return (x0 + dx * low, y0 + dy * low), (x0 + dx * high, y0 + dy * high), high < 1.0


def _pieces(raw: bytes, x: int, y: int) -> list[Piece]:
    """Return every lift line piece in one decoded tile.

    Args:
        raw: The tile's bytes, already un-gzipped.
        x: Its column.
        y: Its row.

    Returns:
        ``(kind, end, end)`` per line.

    """
    layer = mapbox_vector_tile.decode(raw, default_options={"y_coord_down": True}).get(
        "transportation"
    )
    if not layer:
        return []
    extent = int(layer.get("extent", 4096))
    pieces: list[Piece] = []
    for feature in layer.get("features", []):
        kind = _kind_of(feature.get("properties") or {})
        geometry = feature.get("geometry") or {}
        if kind is None:
            continue
        if geometry.get("type") == "LineString":
            lines = [geometry["coordinates"]]
        elif geometry.get("type") == "MultiLineString":
            lines = geometry["coordinates"]
        else:
            continue
        pieces.extend(
            (kind, _lon_lat(x, y, extent, run[0]), _lon_lat(x, y, extent, run[-1]))
            for line in lines
            for run in _clipped(line, extent)
        )
    return pieces


def _tiles_between(
    first: tuple[float, float], second: tuple[float, float]
) -> list[tuple[int, int]] | None:
    """Return the z14 tiles covering two stations and the ground between.

    Args:
        first: One station, ``(lon, lat)``.
        second: The other.

    Returns:
        The tiles, or None when there are more than ``_MAX_TILES``.

    """
    x1, y1 = _tile_of(*first)
    x2, y2 = _tile_of(*second)
    columns = range(min(x1, x2), max(x1, x2) + 1)
    rows = range(min(y1, y2), max(y1, y2) + 1)
    if len(columns) * len(rows) > _MAX_TILES:
        return None
    return [(x, y) for x in columns for y in rows]


def _distance(first: tuple[float, float], second: tuple[float, float]) -> float:
    """Return metres between two ``(lon, lat)`` points."""
    return haversine_m(first[1], first[0], second[1], second[0])


def _lines(pieces: list[Piece]) -> list[tuple[str, list[tuple[float, float]]]]:
    """Return each connected lift line and its free ends.

    Pieces of one kind join only where an end of one meets an end of the
    other (within ``JOIN_M``): a lift split across tile edges is put back
    together, and two lifts of one kind that merely lie near each other
    stay two. A free end is one no other piece of its line meets.

    Args:
        pieces: Every lift line piece around a ride.

    Returns:
        ``(kind, free ends)`` per connected line.

    """
    parent = list(range(len(pieces)))

    def root(index: int) -> int:
        """Return the representative of a piece's line."""
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    met: set[tuple[int, int]] = set()
    for (a, (kind_a, *ends_a)), (b, (kind_b, *ends_b)) in itertools.combinations(
        enumerate(pieces), 2
    ):
        if kind_a != kind_b:
            continue
        for end_a, end_b in itertools.product(range(2), range(2)):
            if _distance(ends_a[end_a], ends_b[end_b]) <= JOIN_M:
                met.update({(a, end_a), (b, end_b)})
                parent[root(a)] = root(b)
    lines: dict[int, tuple[str, list[tuple[float, float]]]] = {}
    for index, (kind, *ends) in enumerate(pieces):
        line = lines.setdefault(root(index), (kind, []))
        line[1].extend(end for side, end in enumerate(ends) if (index, side) not in met)
    return list(lines.values())


def match_kind(
    pieces: list[Piece], bottom: tuple[float, float], top: tuple[float, float]
) -> str | None:
    """Return the kind of the lift line whose two ends are the two stations.

    Both stations must lie within ``STATION_MATCH_M`` of two different
    free ends of ONE connected line (``_lines``): the ends of two lifts
    that happen to share a kind never name a ride between them.

    Args:
        pieces: Every lift line piece around the ride.
        bottom: One station, ``(lon, lat)``.
        top: The other.

    Returns:
        The nearest match's kind, or None when no line ends at both.

    """
    best: tuple[float, str] | None = None
    for kind, ends in _lines(pieces):
        for first, second in itertools.permutations(ends, 2):
            near_bottom = _distance(first, bottom)
            near_top = _distance(second, top)
            if near_bottom > STATION_MATCH_M or near_top > STATION_MATCH_M:
                continue
            score = near_bottom + near_top
            if best is None or score < best[0]:
                best = (score, kind)
    return best[1] if best else None


def fetch_tile(url: str) -> bytes | None:
    """Fetch one vector tile, paced, and answer its bytes.

    Args:
        url: The tile's URL.

    Returns:
        The tile, or None for a 204 or a 404 (no data there).

    Raises:
        LiftTileError: When the host refuses, fails or times out. A 429
            or a 5xx also opens the ``LIFT_TILES`` breaker.

    """
    wait_for_slot(LIFT_TILES, _TILE_PACE_S)
    try:
        response = requests.get(url, timeout=_REQUEST_TIMEOUT_S)
    except requests.RequestException as exc:
        raise LiftTileError(str(exc)) from exc
    if response.status_code in (204, 404):
        return None
    if response.status_code == 429 or response.status_code >= 500:  # noqa: PLR2004 — HTTP status classes, named by their numbers
        back_off(LIFT_TILES, _BACK_OFF_S)
    if response.status_code != 200:  # noqa: PLR2004 — HTTP OK
        raise LiftTileError(f"HTTP {response.status_code} for {url}")
    return response.content


def _openfreemap_template(fetch_json: Callable[[str], Any]) -> str | None:
    """Return OpenFreeMap's current tile template, from its TileJSON.

    Args:
        fetch_json: Reads a URL as JSON.

    Returns:
        The ``{z}/{x}/{y}`` template, or None when the TileJSON gave none.

    """
    try:
        tilejson = fetch_json(settings.LIFT_TILES_OPENFREEMAP_TILEJSON)
    except (requests.RequestException, ValueError) as exc:
        logger.warning("lift kinds: OpenFreeMap TileJSON unavailable: %s", exc)
        return None
    tiles = tilejson.get("tiles") if isinstance(tilejson, dict) else None
    return str(tiles[0]) if isinstance(tiles, list) and tiles else None


def _fetch_json(url: str) -> Any:
    """Read a URL as JSON, paced like a tile."""
    wait_for_slot(LIFT_TILES, _TILE_PACE_S)
    response = requests.get(url, timeout=_REQUEST_TIMEOUT_S)
    response.raise_for_status()
    return response.json()


class _Lookup:
    """One task run's tiles, fetched at most once each.

    A source that fails once is not asked again in the same run: an
    outage costs one refused request, not one per tile. Once ``hold`` is
    called it fetches nothing more and answers only from what it holds, so
    a caller under a row lock never waits on a tile host.
    """

    def __init__(self, fetch: Fetch, fetch_json: Callable[[str], Any]) -> None:
        """Hold the fetchers; nothing is fetched yet.

        Args:
            fetch: Reads one tile's bytes.
            fetch_json: Reads a TileJSON.

        """
        self._fetch = fetch
        self._fetch_json = fetch_json
        self._tiles: dict[tuple[str, int, int], list[Piece]] = {}
        self._templates: dict[str, str | None] = {
            "swisstopo": str(settings.LIFT_TILES_SWISSTOPO_URL)
        }
        self._held = False

    def hold(self) -> None:
        """Fetch nothing from here on: an unheld tile holds no lift."""
        self._held = True

    def _template(self, source: str) -> str | None:
        """Return a source's tile template, reading OpenFreeMap's once."""
        if source not in self._templates:
            if self._held:
                return None
            self._templates[source] = _openfreemap_template(self._fetch_json)
        return self._templates[source]

    def pieces(self, source: str, tiles: list[tuple[int, int]]) -> list[Piece]:
        """Return every lift piece a source holds on some tiles.

        A tile that fails is logged, holds nothing, and closes the source
        for the rest of the run.

        Args:
            source: ``"swisstopo"`` or ``"openfreemap"``.
            tiles: ``(x, y)`` at ``LIFT_TILE_ZOOM``.

        Returns:
            The pieces.

        """
        found: list[Piece] = []
        for x, y in tiles:
            key = (source, x, y)
            if key not in self._tiles:
                if self._held:
                    continue
                template = self._template(source)
                if template is None:
                    return found
                try:
                    raw = self._fetch(template.format(z=LIFT_TILE_ZOOM, x=x, y=y))
                except LiftTileError as exc:
                    logger.warning("lift kinds: %s unavailable: %s", source, exc)
                    self._templates[source] = None
                    return found
                self._tiles[key] = _pieces(raw, x, y) if raw else []
            found.extend(self._tiles[key])
        return found

    def kind(self, bottom: tuple[float, float], top: tuple[float, float]) -> str | None:
        """Return the kind of the lift between two stations, or None.

        Args:
            bottom: One station.
            top: The other.

        Returns:
            The kind.

        """
        tiles = _tiles_between(bottom, top)
        if tiles is None:
            return None
        if any(_in_switzerland(station) for station in (bottom, top)):
            kind = match_kind(self.pieces("swisstopo", tiles), bottom, top)
            if kind is not None:
                return kind
        return match_kind(self.pieces("openfreemap", tiles), bottom, top)


def _in_switzerland(station: tuple[float, float]) -> bool:
    """Return whether a station lies in Switzerland's bounding box."""
    west, south, east, north = _SWISS_BBOX
    return west <= station[0] <= east and south <= station[1] <= north


def _station_at(
    points: list[list[Any]] | None, breaks: list[int] | None, at_m: Any
) -> tuple[float, float] | None:
    """Return where a line is at a distance along it, as ``(lon, lat)``.

    Args:
        points: The stored line.
        breaks: Its gaps, or None.
        at_m: Metres along it, a gap adding none.

    Returns:
        ``(lon, lat)``, or None for no line or no number.

    """
    if not points or not isinstance(at_m, int | float):
        return None
    placed = place_m(points, clean_breaks(breaks, len(points)), float(at_m))
    if placed is None:
        return None
    return float(placed[0]), float(placed[1])


def _named_ranges(
    points: list[list[Any]] | None,
    breaks: list[int] | None,
    ranges: Any,
    lookup: _Lookup,
) -> Any:
    """Return metre ranges with each unnamed one's kind looked up (SNOW-1741).

    A range already named keeps its kind; the lookup is asked only for
    one whose kind is unknown, at the line's points at its two ends.

    Args:
        points: The stored line the ranges are on.
        breaks: Its gaps, or None.
        ranges: ``[{"from_m", "to_m", "kind", …}, …]`` or
            ``[[from_m, to_m, kind], …]``, as a copy's record or a mark
            list holds them.
        lookup: The run's tiles.

    Returns:
        The ranges, in the shape given, kinds filled where found.

    """
    if not isinstance(ranges, list):
        return ranges
    named: list[Any] = []
    for entry in ranges:
        is_dict = isinstance(entry, dict)
        from_m = entry.get("from_m") if is_dict else entry[0]
        to_m = entry.get("to_m") if is_dict else entry[1]
        kind = entry.get("kind") if is_dict else entry[2]
        if kind is None:
            bottom = _station_at(points, breaks, from_m)
            top = _station_at(points, breaks, to_m)
            kind = lookup.kind(bottom, top) if bottom and top else None
        named.append({**entry, "kind": kind} if is_dict else [entry[0], entry[1], kind])
    return named


def named_timing(
    points: list[list[Any]] | None,
    timing: dict[str, Any] | None,
    lookup: _Lookup,
    breaks: list[int] | None = None,
) -> dict[str, Any] | None:
    """Return a timing record with each ride's kind named, and checked.

    Each station is the ride's stored anchor for that end (SNOW-1546), or
    where the stored track was at that end's time when it has none
    (``track.lifts.position_at``). The ride is kept whole; only its kind
    is written, and only where it is unknown: a ride named already keeps
    its kind (SNOW-1740). An untimed line's rides in metres
    (``lift_ranges``, SNOW-1741) are named where their kind is unknown.

    Args:
        points: The stored track the record's times (or metres) are on.
        timing: The record.
        lookup: The run's tiles.
        breaks: The track's gaps, which a range in metres is placed across.

    Returns:
        A new record with ``lifts_checked: True``, or ``timing`` itself
        when it is not waiting for a kind.

    """
    if not isinstance(timing, dict) or timing.get("lifts_checked", True):
        return timing
    lifts: list[list[Any]] = []
    for ride in timing.get("lifts") or []:
        kind = ride[2] if len(ride) > 2 else None
        if kind is not None:
            # SNOW-1740: a ride already named keeps its kind. Only one with
            # none is looked up, so a failed fetch, an open breaker or a
            # different answer never replaces a name stored before.
            lifts.append(list(ride))
            continue
        bottom = station_anchor(ride, top=False) or position_at(points or [], ride[0])
        top = station_anchor(ride, top=True) or position_at(points or [], ride[1])
        kind = lookup.kind(bottom, top) if bottom and top else None
        # Only the kind is replaced: the station anchors (SNOW-1546) stay,
        # so the stored record, ``original`` and the render keep them.
        lifts.append([ride[0], ride[1], kind, *ride[3:]])
    named: dict[str, Any] = {**timing, "lifts_checked": True}
    if "lifts" in timing:
        named["lifts"] = lifts
    if "lift_ranges" in timing:
        named["lift_ranges"] = _named_ranges(
            points, breaks, timing["lift_ranges"], lookup
        )
    return named


def named_original(
    original: dict[str, Any] | None, lookup: _Lookup
) -> dict[str, Any] | None:
    """Return an original with its rides and its marked lifts named.

    The timing record it holds, as ``named_timing`` names it, and each
    lift the owner marked with no kind yet (SNOW-1741), the kind written
    back into the mark.

    Args:
        original: A ``Route.original``, or None.
        lookup: The run's tiles.

    Returns:
        A new original, or ``original`` itself when nothing changed.

    """
    if not original:
        return original
    points = original.get("points")
    breaks = original.get("breaks")
    timing = named_timing(points, original.get("timing"), lookup, breaks)
    named = (
        original
        if timing is original.get("timing")
        else {
            **original,
            "timing": timing,
        }
    )
    marks = original.get("marks")
    if not isinstance(marks, dict):
        return named
    added = marks.get("lifts_added")
    if added and any(entry[2] is None for entry in added):
        kinds = _named_ranges(points, breaks, added, lookup)
        if kinds != added:
            named = {**named, "marks": {**marks, "lifts_added": kinds}}
    return named


def _render_for(route: Any) -> dict[str, Any] | None:
    """Return the render to store with a route's newly named rides.

    Built afresh (``render_of``) in the ordinary case. An edited route
    still waiting for its terrain walk draws the INTERIM render
    (``edits._interim``), which ``render_of`` cannot rebuild, so the kinds
    are written into its ``lift_ranges`` instead; the walk's render
    replaces it soon after.

    Args:
        route: The route, its ``timing`` already named.

    Returns:
        The render.

    """
    # Imported here: the render service imports the slope sampler, which
    # imports the route model, as this module does.
    from apps.routes.services.track_render import (  # noqa: PLC0415
        lift_ranges_of,
        render_of,
    )
    from track.terrain_heights import has_terrain_heights  # noqa: PLC0415

    render = route.track_render
    interim = (
        route.original is not None
        and not has_terrain_heights(route.slope_samples)
        and isinstance(render, dict)
        and "lift_ranges" in render
    )
    if not interim:
        return render_of(route)
    ranges = lift_ranges_of(route.points, route.timing)
    wired = [dict(entry) for entry in render["lift_ranges"]]
    # The interim render's rides were cut from the edited line, the named
    # ones from the timed points; the two counts can differ (a ride shorter
    # than a sample on the cut line wires to nothing). Pairing them by
    # position would then name the wrong ride, so on a mismatch the interim
    # keeps its kinds unknown until the terrain walk's render replaces it.
    if len(wired) == len(ranges):
        for entry, ride in zip(wired, ranges, strict=True):
            entry["kind"] = ride["kind"]
    return {**render, "lift_ranges": wired}


def name_lifts(model: type[models.Model], pk: Any, lookup: _Lookup) -> str:
    """Name one recording's rides and store them with its render.

    Args:
        model: ``Route``, or ``Trip`` for a tour (SNOW-1562).
        pk: The row's primary key.
        lookup: The run's tiles.

    Returns:
        ``"named"``, ``"checked"`` when nothing was waiting, or ``"gone"``.

    """
    manager = model._default_manager
    route: Any = manager.filter(pk=pk).first()
    if route is None:
        return "gone"
    # The tiles are read outside the lock, from the row as it is now; the
    # write re-reads it, and names again from the tiles already held. The
    # lookup is HELD first: a row edited in between may need a tile not yet
    # fetched, and that ride is left unknown (and checked) rather than
    # fetched while the lock is held.
    named_timing(route.points, route.timing, lookup, route.breaks)
    named_original(route.original, lookup)
    lookup.hold()
    with transaction.atomic():
        route = manager.select_for_update().filter(pk=pk).first()
        if route is None:
            return "gone"
        timing = named_timing(route.points, route.timing, lookup, route.breaks)
        original = named_original(route.original, lookup)
        if timing is route.timing and original == route.original:
            return "checked"
        route.timing = timing
        route.original = original
        route.track_render = _render_for(route)
        manager.filter(pk=pk).update(
            timing=route.timing,
            original=route.original,
            track_render=route.track_render,
            updated_at=timezone.now(),
        )
    logger.info(
        "lift kinds named: %s pk=%s kinds=%s",
        model.__name__,
        pk,
        [ride[2] for ride in (timing or {}).get("lifts") or []]
        + [ride.get("kind") for ride in (timing or {}).get("lift_ranges") or []],
    )
    return "named"


def name_route_lifts(route_pk: int, lookup: _Lookup) -> str:
    """Name one route's rides and store them with its render.

    Args:
        route_pk: The route's primary key.
        lookup: The run's tiles.

    Returns:
        ``name_lifts``' answer.

    """
    return name_lifts(Route, route_pk, lookup)


def run_lift_kinds(model: type[models.Model], pk: Any) -> str | None:
    """Name a stored recording's rides from the map: a task's whole body.

    Args:
        model: ``Route``, or ``Trip`` for a tour (SNOW-1562).
        pk: The row's primary key.

    Returns:
        ``name_lifts``' answer; None when the breaker held the tiles closed
        and every ride stays unknown.

    """
    if backing_off(LIFT_TILES):
        logger.info(
            "%s pk=%s: lift tiles backing off; kinds left unknown",
            model.__name__,
            pk,
        )

        def refuse(url: str) -> bytes | None:
            """Answer every tile as unavailable while the breaker is open."""
            raise LiftTileError(f"backing off {url}")

        def refuse_json(url: str) -> Any:
            """Answer the TileJSON as unavailable while the breaker is open."""
            raise requests.RequestException(f"backing off {url}")

        name_lifts(model, pk, _Lookup(refuse, refuse_json))
        return None
    return name_lifts(model, pk, _Lookup(fetch_tile, _fetch_json))


@task()
def resolve_lift_kinds(route_pk: int) -> str | None:
    """Background worker: name a stored route's lift rides from the map.

    Args:
        route_pk: Primary key of the ``Route``.

    Returns:
        ``run_lift_kinds``' answer, kept on the task result.

    """
    return run_lift_kinds(Route, route_pk)


# The task asks two outside tile hosts.
calls_outside(resolve_lift_kinds)


def needs_lift_kinds(timing: dict[str, Any] | None) -> bool:
    """Return whether a timing record has rides still waiting for a kind.

    Args:
        timing: A route's timing record, or None.

    Returns:
        True when it holds rides (by time, or in metres on an untimed line,
        SNOW-1741) and ``lifts_checked`` is False.

    """
    return (
        isinstance(timing, dict)
        and bool(timing.get("lifts") or timing.get("lift_ranges"))
        and not timing.get("lifts_checked", True)
    )


def enqueue_lift_kinds(route: Any, worker: Any = None) -> None:
    """Enqueue a lift-naming task for a recording once its row has committed.

    Only for a row with rides still to name, in its live timing or its
    original's (SNOW-1740). On commit, never inside the
    transaction, for ``enqueue_route_slope_sampling``'s reason: the inline
    backend would fetch tiles holding the row's lock. A failure to enqueue
    is logged, not raised: the upload has committed, and its rides draw as
    a plain "Lift".

    Args:
        route: The stored Route, or a tour (SNOW-1562).
        worker: The task to queue with the row's pk; ``resolve_lift_kinds``
            by default, the tour's task for a Trip.

    """
    original = getattr(route, "original", None)
    original_timing = original.get("timing") if isinstance(original, dict) else None
    # SNOW-1740: a ride added to the original alone (it lies outside the
    # kept line) still waits for its kind, so a Restore draws it named.
    if not (needs_lift_kinds(route.timing) or needs_lift_kinds(original_timing)):
        return
    pk = route.pk
    task_to_queue = worker if worker is not None else resolve_lift_kinds

    def enqueue() -> None:
        """Enqueue the task; logged rather than raised on failure."""
        try:
            task_to_queue.enqueue(pk)
        except Exception:  # noqa: BLE001 — broad catch intentional: any backend failure must not fail a committed upload
            logger.exception(
                "lift kinds enqueue failed: %s pk=%s", type(route).__name__, pk
            )

    transaction.on_commit(enqueue)
