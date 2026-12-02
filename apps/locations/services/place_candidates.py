"""
apps/locations/services/place_candidates.py — the place-candidate rules (SNOW-1609).

The bulk import of Alpine ski villages as listed places runs in two halves:
``build_place_candidates`` reads OpenStreetMap (through Overpass) and the
GeoNames dumps offline and writes ``apps/locations/data/place_candidates.tsv``;
``import_place_candidates`` loads that file into ``PlaceCandidate``, the
queue staff review from chat. Everything either half decides lives here, as
pure functions over plain data, so the rules are tested without a network or
a database:

* **The selection rule** (``qualify``), settled with Hugo on 1 Dec 2026: a
  town or village within ``LIFT_OR_AREA_M`` (2 km) of a lift or a mapped ski
  area, or a hamlet with an aerialway station within ``HAMLET_STATION_M``
  (500 m). Only lifts and stations that serve skiing count
  (``skiing_lifts``, 2 Dec 2026): a cable car or gondola counts only where
  it reaches a ski area or another lift, so a city cable car qualifies
  nothing.
* **The nearest lift** (``nearest_station``): the nearest aerialway station
  within ``NEAREST_LIFT_M`` (10 km), whatever qualified the candidate, or
  none.
* **Alternate names** (``merge_alt_names``): OSM's ``alt_name`` and
  ``name:*`` tags, merged with the names of the GeoNames populated place of
  the same name within ``GEONAMES_MATCH_M`` (about 1 km). Short codes,
  links, names outside the Latin script and names with no capital letter
  (GeoNames romanisations such as pinyin) are dropped.
* **The resort match** (``match_score`` and ``band``): a 0–100 score of how
  sure we are a candidate is already one of our resorts, with its reason in
  words. Name similarity (exact, containment, a shared word) is weighed with
  the distance to the resort's pin and its ``ResortLocation`` points within
  ``MATCH_RADIUS_KM`` (5 km); a resort with no point is compared by name
  alone, capped at ``NO_POINT_CAP`` (80). Bands: 90+ is left out, 60–89
  "Likely", 25–59 "Possible", below 25 new.

The Overpass and GeoNames parsing, the tiling of the query extent and the
TSV format sit here too, beside the rules they feed.

See docs/decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md.
"""

from __future__ import annotations

import csv
import io
import logging
import math
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from apps.locations.models import ResortLocation
from apps.regions.models import Resort
from track.geo import haversine_m

logger = logging.getLogger(__name__)

# The selection rule, in metres.
LIFT_OR_AREA_M: float = 2000.0
HAMLET_STATION_M: float = 500.0
# How far the nearest lift is looked for.
NEAREST_LIFT_M: float = 10_000.0
# How near a GeoNames place must be to lend an OSM settlement its names.
GEONAMES_MATCH_M: float = 1000.0
# The resort match: how far a pin counts, and the ceiling for a resort with
# no point at all.
MATCH_RADIUS_KM: float = 5.0
NO_POINT_CAP: int = 80

# The bands' lower edges.
MATCHED_FROM: int = 90
LIKELY_FROM: int = 60
POSSIBLE_FROM: int = 25

# The OSM ``place`` values that may be candidates, as the model's choices.
SETTLEMENTS: dict[str, str] = {"town": "TOWN", "village": "VILLAGE", "hamlet": "HAMLET"}

# The aerialway kinds that are lifts a skier rides (OSM ``aerialway=*``).
LIFT_KINDS: frozenset[str] = frozenset(
    """
    cable_car gondola mixed_lift chair_lift drag_lift t-bar j-bar platter
    rope_tow magic_carpet
    """.split()
)

# The lifts that only carry people up a hill. A town beside one is a ski
# village only when the lift reaches skiing: it counts when its line comes
# within ``CARRIER_REACH_M`` of a ski area or of a lift of another kind.
# Otherwise it is a city or valley cable car (Bregenz, Locarno, Kriens).
CARRIER_KINDS: frozenset[str] = frozenset({"cable_car", "gondola"})
CARRIER_REACH_M: float = 1000.0
# How near its lift a station must be to share the lift's standing.
STATION_ON_LIFT_M: float = 100.0

# GeoNames feature codes for a populated place (feature class P).
POPULATED_PLACE_CODES: frozenset[str] = frozenset(
    """
    PPL PPLA PPLA2 PPLA3 PPLA4 PPLA5 PPLC PPLF PPLL PPLR PPLS PPLX
    """.split()
)

# The TSV's columns, in order. ``alt_names`` is joined by ``ALT_SEPARATOR``.
TSV_COLUMNS: tuple[str, ...] = (
    "osm_id",
    "name",
    "latitude",
    "longitude",
    "settlement",
    "alt_names",
    "nearest_lift_name",
    "nearest_lift_m",
    "qualified_by",
)
ALT_SEPARATOR = "|"

# The widest box one Overpass request covers, in degrees.
MAX_TILE_DEG: float = 1.0

# Words that carry no identity of their own when two names are compared.
_STOP_WORDS: frozenset[str] = frozenset(
    """
    a am an au aux bei d da das de dei del della der des di die du e en et im
    l la le les sur und
    """.split()
)
# Every spelling of "saint" folds to one token, so "St. Anton" and "Sankt
# Anton" are the same name. It is not a word two names can share.
_SAINT_WORDS: frozenset[str] = frozenset(
    {"s", "saint", "sainte", "sankt", "san", "sant", "santa", "santo", "st", "ste"}
)
_SAINT = "st"
_SEPARATORS = re.compile(r"[^0-9a-z]+")
_ORIGINAL_SEPARATORS = re.compile(r"[\s\-'’./,()]+")
_NAME_TAG = re.compile(r"^name:[a-z]{2,3}(-[A-Za-z]{2,8})?$")

# A point: (latitude, longitude).
Point = tuple[float, float]


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


def fold(text: str) -> str:
    """Return ``text`` accent-folded and lowercased, punctuation as spaces.

    Args:
        text: Any name.

    Returns:
        The folded form, e.g. ``"Le Châble"`` → ``"le chable"``.

    """
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " ".join(_SEPARATORS.split(stripped.casefold())).strip()


def tokens(text: str) -> tuple[str, ...]:
    """Return a name's folded words, every "saint" spelled ``st``.

    Args:
        text: Any name.

    Returns:
        The words, in order: ``"Haute-Nendaz"`` → ``("haute", "nendaz")``.

    """
    return tuple(
        _SAINT if word in _SAINT_WORDS else word for word in fold(text).split()
    )


def _strong(words: Iterable[str]) -> set[str]:
    """Return the words that identify a name: no stop words, saints or numbers."""
    return {
        word
        for word in words
        if word not in _STOP_WORDS
        and word != _SAINT
        and not word.isdigit()
        and len(word) >= 3
    }


def _significant(words: Iterable[str]) -> set[str]:
    """Return the words containment compares: everything but stop words."""
    return {word for word in words if word not in _STOP_WORDS}


def _original_word(name: str, folded_word: str) -> str:
    """Return the word of ``name`` that folds to ``folded_word``, as written."""
    for part in _ORIGINAL_SEPARATORS.split(name):
        if part and tokens(part) == (folded_word,):
            return part
    return folded_word.capitalize()


def is_useful_alt_name(name: str) -> bool:
    """Return whether an alternate name is worth searching by.

    Drops links, short codes (``ZRH``, ``CH-VS``), numbers, names under three
    characters and names outside the Latin script, which a reader of an
    Alpine map does not type. Also drops a name with no capital letter: in
    GeoNames those are romanisations of other scripts, such as the pinyin
    "a er shan lu sheng an dong" for St. Anton.

    Args:
        name: One alternate name.

    Returns:
        True to keep it.

    """
    text = name.strip()
    if len(text) < 3 or "://" in text or text.lower().startswith("www."):
        return False
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return False
    if " " not in text and len(text) <= 5 and text.upper() == text:
        return False
    if not any(c.isupper() for c in letters):
        return False
    return all("LATIN" in unicodedata.name(c, "") for c in letters)


def osm_alt_names(tags: dict[str, str]) -> list[str]:
    """Return an OSM element's alternate names: ``alt_name`` and ``name:*``.

    Args:
        tags: The element's tags.

    Returns:
        The names, in tag order, unfiltered and possibly repeating.

    """
    found = [part.strip() for part in tags.get("alt_name", "").split(";")]
    found += [value.strip() for key, value in tags.items() if _NAME_TAG.match(key)]
    return [name for name in found if name]


@dataclass(frozen=True)
class GeoName:
    """One GeoNames populated place.

    Attributes:
        name: The main name.
        alternates: Every alternate name GeoNames gives, ASCII name first.
        latitude: WGS-84 latitude.
        longitude: WGS-84 longitude.
        country: ISO alpha-2 country code.

    """

    name: str
    alternates: tuple[str, ...]
    latitude: float
    longitude: float
    country: str

    def folded_names(self) -> set[str]:
        """Return every name this place answers to, folded."""
        return {fold(self.name), *(fold(alt) for alt in self.alternates)}


def merge_alt_names(
    name: str,
    osm_names: Iterable[str],
    point: Point,
    geonames: Iterable[GeoName],
) -> list[str]:
    """Return a settlement's alternate names, from OSM and GeoNames.

    The GeoNames place lending its names is the nearest one within
    ``GEONAMES_MATCH_M`` that answers to the settlement's name (or one of its
    OSM alternates). Names are filtered by ``is_useful_alt_name``, de-duplicated
    by their folded form, the settlement's own name left out, and sorted, so
    the file diffs cleanly.

    Args:
        name: The settlement's OSM name.
        osm_names: Its OSM alternates (``osm_alt_names``).
        point: Its point.
        geonames: The GeoNames places near it.

    Returns:
        The alternate names, sorted by their folded form.

    """
    osm_list = list(osm_names)
    keys = {fold(name), *(fold(alt) for alt in osm_list)}
    nearest: GeoName | None = None
    nearest_m = GEONAMES_MATCH_M
    for place in geonames:
        distance = haversine_m(point[0], point[1], place.latitude, place.longitude)
        if distance <= nearest_m and keys & place.folded_names():
            nearest, nearest_m = place, distance
    pool = list(osm_list)
    if nearest is not None:
        pool += [nearest.name, *nearest.alternates]
    merged: dict[str, str] = {}
    own = fold(name)
    for alt in pool:
        text = alt.strip()
        key = fold(text)
        if key and key != own and key not in merged and is_useful_alt_name(text):
            merged[key] = text
    return [merged[key] for key in sorted(merged)]


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------


def _segment_m(point: Point, start: Point, end: Point) -> float:
    """Return the distance in metres from a point to a segment.

    A local equirectangular projection around the point: exact enough over
    the few kilometres the rules ask about.
    """
    scale = math.cos(math.radians(point[0]))
    metres_per_deg = 111_320.0
    ax = (start[1] - point[1]) * scale * metres_per_deg
    ay = (start[0] - point[0]) * metres_per_deg
    bx = (end[1] - point[1]) * scale * metres_per_deg
    by = (end[0] - point[0]) * metres_per_deg
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    t = 0.0 if length_sq == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length_sq))
    return math.hypot(ax + t * dx, ay + t * dy)


def _inside_ring(point: Point, ring: tuple[Point, ...]) -> bool:
    """Return whether a point is inside a closed ring (ray casting)."""
    lat, lon = point
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        yi, xi = ring[i]
        yj, xj = ring[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


@dataclass(frozen=True)
class Feature:
    """A lift or a ski area, as lines (and, for an area, closed rings).

    Attributes:
        name: Its name, or "".
        lines: Each line's points; a single point is a line of one.
        rings: Closed rings a point inside is at distance 0 from.
        kind: A lift's ``aerialway`` value; "" for a ski area.

    """

    name: str
    lines: tuple[tuple[Point, ...], ...]
    rings: tuple[tuple[Point, ...], ...] = ()
    kind: str = ""

    def distance_m(self, point: Point) -> float:
        """Return the distance in metres from a point to this feature."""
        if any(_inside_ring(point, ring) for ring in self.rings):
            return 0.0
        best = math.inf
        for line in self.lines:
            if len(line) == 1:
                best = min(best, haversine_m(*point, *line[0]))
            for start, end in zip(line, line[1:], strict=False):
                best = min(best, _segment_m(point, start, end))
        return best

    def bbox(self) -> tuple[float, float, float, float]:
        """Return ``(min_lat, min_lon, max_lat, max_lon)``."""
        points = [p for line in self.lines for p in line]
        return (
            min(p[0] for p in points),
            min(p[1] for p in points),
            max(p[0] for p in points),
            max(p[1] for p in points),
        )


@dataclass(frozen=True)
class Station:
    """An aerialway station: its point and the name to show for it."""

    name: str
    latitude: float
    longitude: float


class Grid[T]:
    """A coarse spatial index: items bucketed by the cells their box covers.

    The rules ask "what is within a few km of this point" for thousands of
    points against thousands of features; a scan of everything per point is
    quadratic, a grid is not.
    """

    CELL_DEG = 0.05

    def __init__(self) -> None:
        """Start empty."""
        self._cells: dict[tuple[int, int], list[T]] = {}

    def _cell(self, lat: float, lon: float) -> tuple[int, int]:
        """Return the cell holding a coordinate."""
        return (math.floor(lat / self.CELL_DEG), math.floor(lon / self.CELL_DEG))

    def add(self, item: T, box: tuple[float, float, float, float]) -> None:
        """Index an item over every cell its box covers.

        Args:
            item: The item.
            box: ``(min_lat, min_lon, max_lat, max_lon)``.

        """
        low = self._cell(box[0], box[1])
        high = self._cell(box[2], box[3])
        for i in range(low[0], high[0] + 1):
            for j in range(low[1], high[1] + 1):
                self._cells.setdefault((i, j), []).append(item)

    def near(self, point: Point, radius_m: float) -> Iterator[T]:
        """Yield each item whose cells lie within ``radius_m`` of a point, once."""
        dlat = radius_m / 111_320.0
        dlon = dlat / max(math.cos(math.radians(point[0])), 0.01)
        low = self._cell(point[0] - dlat, point[1] - dlon)
        high = self._cell(point[0] + dlat, point[1] + dlon)
        seen: set[int] = set()
        for i in range(low[0], high[0] + 1):
            for j in range(low[1], high[1] + 1):
                for item in self._cells.get((i, j), ()):
                    if id(item) not in seen:
                        seen.add(id(item))
                        yield item


def feature_grid(features: Iterable[Feature]) -> Grid[Feature]:
    """Return a grid over lifts or ski areas."""
    grid: Grid[Feature] = Grid()
    for feature in features:
        if feature.lines:
            grid.add(feature, feature.bbox())
    return grid


def station_grid(stations: Iterable[Station]) -> Grid[Station]:
    """Return a grid over aerialway stations."""
    grid: Grid[Station] = Grid()
    for station in stations:
        box = (station.latitude, station.longitude) * 2
        grid.add(station, box)
    return grid


def geoname_grid(places: Iterable[GeoName]) -> Grid[GeoName]:
    """Return a grid over GeoNames places."""
    grid: Grid[GeoName] = Grid()
    for place in places:
        grid.add(place, (place.latitude, place.longitude) * 2)
    return grid


def _nearest_feature(
    point: Point, grid: Grid[Feature], radius_m: float
) -> float | None:
    """Return the distance to the nearest feature within ``radius_m``, or None."""
    best = min(
        (feature.distance_m(point) for feature in grid.near(point, radius_m)),
        default=math.inf,
    )
    return best if best <= radius_m else None


def nearest_station(
    point: Point, stations: Grid[Station], radius_m: float = NEAREST_LIFT_M
) -> tuple[Station, int] | None:
    """Return the nearest aerialway station within ``radius_m``, and its distance.

    Args:
        point: The settlement's point.
        stations: Every station near enough to matter.
        radius_m: How far to look; 10 km by default.

    Returns:
        ``(station, metres)``, or None when there is none that near.

    """
    best: tuple[Station, float] | None = None
    for station in stations.near(point, radius_m):
        distance = haversine_m(*point, station.latitude, station.longitude)
        if distance <= radius_m and (best is None or distance < best[1]):
            best = (station, distance)
    if best is None:
        return None
    return best[0], round(best[1])


def qualify(
    settlement: str,
    point: Point,
    *,
    lifts: Grid[Feature],
    ski_areas: Grid[Feature],
    stations: Grid[Station],
) -> str | None:
    """Return why a settlement is a candidate, or None when it is not.

    The settled rule: a town or village within 2 km of a lift (an aerialway
    line or station) or a mapped ski area; a hamlet with an aerialway station
    within 500 m. The lifts and stations passed in are those that serve
    skiing (``skiing_lifts``).

    Args:
        settlement: ``TOWN``, ``VILLAGE`` or ``HAMLET``.
        point: Its point.
        lifts: The lifts near it.
        ski_areas: The ski areas near it.
        stations: The aerialway stations near it.

    Returns:
        "lift within 340 m", "ski area within 1200 m", "inside a ski area",
        "station within 120 m", or None.

    """
    if settlement == "HAMLET":
        found = nearest_station(point, stations, HAMLET_STATION_M)
        return f"station within {found[1]} m" if found is not None else None
    lift = _nearest_feature(point, lifts, LIFT_OR_AREA_M)
    station = nearest_station(point, stations, LIFT_OR_AREA_M)
    candidates = [d for d in (lift, station[1] if station else None) if d is not None]
    if candidates:
        return f"lift within {round(min(candidates))} m"
    area = _nearest_feature(point, ski_areas, LIFT_OR_AREA_M)
    if area is None:
        return None
    if area == 0:
        return "inside a ski area"
    return f"ski area within {round(area)} m"


# ---------------------------------------------------------------------------
# Overpass and GeoNames input
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Settlement:
    """An OSM town, village or hamlet.

    Attributes:
        osm_id: ``node/123``.
        name: Its ``name`` tag.
        latitude: WGS-84 latitude.
        longitude: WGS-84 longitude.
        settlement: ``TOWN``, ``VILLAGE`` or ``HAMLET``.
        alt_names: Its OSM alternates (``osm_alt_names``).

    """

    osm_id: str
    name: str
    latitude: float
    longitude: float
    settlement: str
    alt_names: tuple[str, ...] = ()


@dataclass
class OsmData:
    """Everything an Overpass answer holds that the rules read."""

    settlements: dict[str, Settlement] = field(default_factory=dict)
    stations: dict[int, Station] = field(default_factory=dict)
    lifts: dict[str, Feature] = field(default_factory=dict)
    ski_areas: dict[str, Feature] = field(default_factory=dict)

    def merge(self, other: OsmData) -> None:
        """Add another answer's elements, keyed by OSM id so a tile overlap is one."""
        self.settlements.update(other.settlements)
        self.stations.update(other.stations)
        self.lifts.update(other.lifts)
        self.ski_areas.update(other.ski_areas)


def _geometry(points: Iterable[dict[str, Any]] | None) -> tuple[Point, ...]:
    """Return an Overpass ``geometry`` list as points, skipping holes in it."""
    return tuple(
        (float(p["lat"]), float(p["lon"]))
        for p in points or ()
        if isinstance(p, dict) and "lat" in p and "lon" in p
    )


def _is_ring(line: tuple[Point, ...]) -> bool:
    """Return whether a line is closed: four or more points, first equals last."""
    return len(line) > 3 and line[0] == line[-1]


def join_rings(lines: Iterable[tuple[Point, ...]]) -> tuple[tuple[Point, ...], ...]:
    """Return the closed rings that a multipolygon's member ways make.

    A relation's outer boundary is often several open ways that meet end to
    end. Each open way is joined to the next one sharing an end point
    (reversed where it runs the other way) until it closes. A way that is
    already closed is a ring on its own; open ends that never close are left
    out.

    Args:
        lines: The member ways, as point sequences.

    Returns:
        The closed rings.

    """
    rings: list[tuple[Point, ...]] = []
    open_lines: list[list[Point]] = []
    for line in lines:
        if _is_ring(line):
            rings.append(line)
        elif len(line) > 1:
            open_lines.append(list(line))
    while open_lines:
        current = open_lines.pop()
        while current[0] != current[-1] and _extend(current, open_lines):
            pass
        ring = tuple(current)
        if _is_ring(ring):
            rings.append(ring)
    return tuple(rings)


def _extend(current: list[Point], open_lines: list[list[Point]]) -> bool:
    """Join to ``current`` the first open way that starts or ends where it ends.

    The way joined is removed from ``open_lines``, reversed first if it runs
    the other way.

    Returns:
        Whether a way was joined.

    """
    for index, other in enumerate(open_lines):
        if other[0] == current[-1]:
            current += other[1:]
        elif other[-1] == current[-1]:
            current += other[-2::-1]
        else:
            continue
        del open_lines[index]
        return True
    return False


def _area(element: dict[str, Any]) -> Feature | None:
    """Return a ski area (a way, or a relation's members) as a feature."""
    name = element.get("tags", {}).get("name", "")
    lines: list[tuple[Point, ...]] = []
    outers: list[tuple[Point, ...]] = []
    if element["type"] == "way":
        lines.append(_geometry(element.get("geometry")))
        outers = lines[:]
    else:
        for member in element.get("members", []):
            line = _geometry(member.get("geometry"))
            lines.append(line)
            if member.get("role", "outer") in ("outer", ""):
                outers.append(line)
    if "center" in element:
        centre = element["center"]
        lines.append(((float(centre["lat"]), float(centre["lon"])),))
    lines = [line for line in lines if line]
    if not lines:
        return None
    return Feature(name=name, lines=tuple(lines), rings=join_rings(outers))


def parse_overpass(payload: dict[str, Any]) -> OsmData:
    """Return the settlements, stations, lifts and ski areas of an Overpass answer.

    Reads ``out geom`` (and ``out center``) JSON. A station with no name of
    its own is named after a lift whose line it is on.

    Args:
        payload: The decoded Overpass JSON.

    Returns:
        The elements, keyed by OSM id.

    """
    data = OsmData()
    station_nodes: dict[int, dict[str, Any]] = {}
    lift_names: dict[int, str] = {}
    for element in payload.get("elements", []):
        _read_element(element, data, station_nodes, lift_names)
    for node_id, element in station_nodes.items():
        name = element.get("tags", {}).get("name") or lift_names.get(node_id) or ""
        data.stations[node_id] = Station(
            name=name.strip() or "Lift station",
            latitude=float(element["lat"]),
            longitude=float(element["lon"]),
        )
    return data


def _read_lift(
    element: dict[str, Any], key: str, data: OsmData, lift_names: dict[int, str]
) -> None:
    """Add one lift line to ``data``, and its name to each node on it."""
    tags: dict[str, str] = element.get("tags", {})
    line = _geometry(element.get("geometry"))
    if line:
        data.lifts[key] = Feature(
            name=tags.get("name", ""), lines=(line,), kind=tags.get("aerialway", "")
        )
    if tags.get("name"):
        for node in element.get("nodes", []):
            lift_names.setdefault(int(node), tags["name"])


def _read_element(
    element: dict[str, Any],
    data: OsmData,
    station_nodes: dict[int, dict[str, Any]],
    lift_names: dict[int, str],
) -> None:
    """Sort one Overpass element into ``data``, or the station bookkeeping.

    Args:
        element: One element of the answer.
        data: Where settlements, lifts and ski areas go.
        station_nodes: Station nodes, named once every lift is read.
        lift_names: The name of a lift through each node, for a station
            that has none of its own.

    """
    tags: dict[str, str] = element.get("tags", {})
    kind = element.get("type")
    key = f"{kind}/{element.get('id')}"
    if kind == "node" and tags.get("place") in SETTLEMENTS and tags.get("name"):
        data.settlements[key] = Settlement(
            osm_id=key,
            name=tags["name"].strip(),
            latitude=float(element["lat"]),
            longitude=float(element["lon"]),
            settlement=SETTLEMENTS[tags["place"]],
            alt_names=tuple(osm_alt_names(tags)),
        )
    elif kind == "node" and tags.get("aerialway") == "station":
        station_nodes[int(element["id"])] = element
    elif kind == "way" and tags.get("aerialway") in LIFT_KINDS:
        _read_lift(element, key, data, lift_names)
    elif tags.get("landuse") == "winter_sports" or tags.get("site") == "piste":
        area = _area(element)
        if area is not None:
            data.ski_areas[key] = area


def overpass_query(box: tuple[float, float, float, float]) -> str:
    """Return the Overpass QL for one tile.

    Args:
        box: ``(min_lon, min_lat, max_lon, max_lat)``, as a SubRegion's bbox.

    Returns:
        The query: settlements, stations, lifts and ski areas with geometry;
        piste sites by their centre.

    """
    west, south, east, north = box
    kinds = "|".join(sorted(LIFT_KINDS))
    return (
        f"[out:json][timeout:180][bbox:{south},{west},{north},{east}];\n"
        "(\n"
        '  node["place"~"^(town|village|hamlet)$"]["name"];\n'
        '  node["aerialway"="station"];\n'
        f'  way["aerialway"~"^({kinds})$"];\n'
        '  way["landuse"="winter_sports"];\n'
        '  relation["landuse"="winter_sports"];\n'
        ");\n"
        "out geom;\n"
        'relation["site"="piste"];\n'
        "out center;\n"
    )


def tiles(
    box: tuple[float, float, float, float], max_deg: float = MAX_TILE_DEG
) -> list[tuple[float, float, float, float]]:
    """Split a ``(min_lon, min_lat, max_lon, max_lat)`` box into tiles ≤ ``max_deg``.

    Args:
        box: The box.
        max_deg: The widest tile, in degrees of either axis.

    Returns:
        The tiles, covering the box exactly, west to east then south to north.

    """
    west, south, east, north = box
    columns = max(1, math.ceil((east - west) / max_deg - 1e-9))
    rows = max(1, math.ceil((north - south) / max_deg - 1e-9))
    width = (east - west) / columns
    height = (north - south) / rows
    return [
        (
            round(west + i * width, 6),
            round(south + j * height, 6),
            round(west + (i + 1) * width, 6),
            round(south + (j + 1) * height, 6),
        )
        for j in range(rows)
        for i in range(columns)
    ]


def parse_geonames(lines: Iterable[str], countries: set[str]) -> list[GeoName]:
    """Return the populated places of a GeoNames dump, for some countries.

    The dump is GeoNames' tab-separated main table (``CH.txt`` in ``CH.zip``):
    geonameid, name, asciiname, alternatenames, latitude, longitude, feature
    class, feature code, country code, …

    Args:
        lines: The dump's lines.
        countries: ISO alpha-2 codes to keep.

    Returns:
        One ``GeoName`` per populated place in those countries.

    """
    places: list[GeoName] = []
    for line in lines:
        columns = line.rstrip("\n").split("\t")
        if len(columns) < 9:
            continue
        if columns[6] != "P" or columns[7] not in POPULATED_PLACE_CODES:
            continue
        if columns[8].upper() not in countries:
            continue
        try:
            latitude, longitude = float(columns[4]), float(columns[5])
        except ValueError:
            continue
        alternates = [columns[2], *columns[3].split(",")]
        places.append(
            GeoName(
                name=columns[1],
                alternates=tuple(a.strip() for a in alternates if a.strip()),
                latitude=latitude,
                longitude=longitude,
                country=columns[8].upper(),
            )
        )
    return places


def read_geonames_file(path: Path, countries: set[str]) -> list[GeoName]:
    """Read a GeoNames dump from a ``.zip`` (as downloaded) or a ``.txt``.

    Args:
        path: The file.
        countries: ISO alpha-2 codes to keep.

    Returns:
        Its populated places in those countries.

    """
    if path.suffix.lower() != ".zip":
        with path.open(encoding="utf-8") as handle:
            return parse_geonames(handle, countries)
    places: list[GeoName] = []
    with zipfile.ZipFile(path) as archive:
        for member in archive.namelist():
            if not member.endswith(".txt") or member.lower().startswith("readme"):
                continue
            with archive.open(member) as raw:
                text = io.TextIOWrapper(raw, encoding="utf-8")
                places += parse_geonames(text, countries)
    return places


# ---------------------------------------------------------------------------
# Building the file
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CandidateRow:
    """One row of ``place_candidates.tsv``."""

    osm_id: str
    name: str
    latitude: float
    longitude: float
    settlement: str
    alt_names: tuple[str, ...]
    nearest_lift_name: str
    nearest_lift_m: int | None
    qualified_by: str


def _osm_sort_key(osm_id: str) -> tuple[str, int]:
    """Sort ``node/12`` before ``node/100``."""
    kind, _, number = osm_id.partition("/")
    return (kind, int(number) if number.isdigit() else 0)


# How far apart ``_reaches`` samples a lift's line. A sample is at most half
# this from any point of the line, far inside ``CARRIER_REACH_M``.
REACH_STEP_M: float = 200.0


def _along(line: tuple[Point, ...]) -> Iterator[Point]:
    """Yield a line's vertices and points every ``REACH_STEP_M`` between them."""
    yield from line[:1]
    for start, end in zip(line, line[1:], strict=False):
        steps = max(1, math.ceil(haversine_m(*start, *end) / REACH_STEP_M))
        for k in range(1, steps + 1):
            t = k / steps
            yield (
                start[0] + (end[0] - start[0]) * t,
                start[1] + (end[1] - start[1]) * t,
            )


def _reaches(feature: Feature, grid: Grid[Feature], radius_m: float) -> bool:
    """Return whether a feature's lines come within ``radius_m`` of the grid.

    The lines are sampled every ``REACH_STEP_M``, so a long span between two
    far-apart vertices is measured along its length, not only at its ends.
    """
    return any(
        _nearest_feature(point, grid, radius_m) is not None
        for line in feature.lines
        for point in _along(line)
    )


def skiing_lifts(
    lifts: Iterable[Feature],
    ski_areas: Iterable[Feature],
    stations: Iterable[Station],
) -> tuple[list[Feature], list[Station]]:
    """Return the lifts and stations that serve skiing.

    Every lift that is not a carrier (``CARRIER_KINDS``) serves skiing. A cable
    car or gondola serves skiing when its line comes within
    ``CARRIER_REACH_M`` of a ski area or of another skiing lift. A station
    serves skiing when it is within ``STATION_ON_LIFT_M`` of a lift that does.

    Args:
        lifts: Every lift read.
        ski_areas: Every ski area read.
        stations: Every aerialway station read.

    Returns:
        ``(lifts, stations)`` that serve skiing.

    """
    lifts = list(lifts)
    ski = [lift for lift in lifts if lift.kind not in CARRIER_KINDS]
    near_skiing = feature_grid([*ski, *ski_areas])
    kept = ski + [
        lift
        for lift in lifts
        if lift.kind in CARRIER_KINDS and _reaches(lift, near_skiing, CARRIER_REACH_M)
    ]
    kept_grid = feature_grid(kept)
    kept_stations = [
        station
        for station in stations
        if _nearest_feature(
            (station.latitude, station.longitude), kept_grid, STATION_ON_LIFT_M
        )
        is not None
    ]
    return kept, kept_stations


def build_candidates(
    osm: OsmData,
    geonames: Iterable[GeoName],
    in_extent: Callable[[list[Point]], list[bool]],
) -> list[CandidateRow]:
    """Return the candidate rows an Overpass answer and GeoNames give.

    Args:
        osm: The merged Overpass answers.
        geonames: The GeoNames populated places.
        in_extent: Answers, for each point, whether it lies in one of the
            avalanche regions being built (``regions_for_points`` in the
            command; a stub in tests).

    Returns:
        One row per qualifying settlement inside the extent, by OSM id.

    """
    settlements = sorted(
        osm.settlements.values(), key=lambda s: _osm_sort_key(s.osm_id)
    )
    inside = in_extent([(s.latitude, s.longitude) for s in settlements])
    ski_lifts, ski_stations = skiing_lifts(
        osm.lifts.values(), osm.ski_areas.values(), osm.stations.values()
    )
    lifts = feature_grid(ski_lifts)
    areas = feature_grid(osm.ski_areas.values())
    stations = station_grid(ski_stations)
    places = geoname_grid(geonames)
    rows: list[CandidateRow] = []
    for settlement, kept in zip(settlements, inside, strict=True):
        if not kept:
            continue
        point = (settlement.latitude, settlement.longitude)
        reason = qualify(
            settlement.settlement,
            point,
            lifts=lifts,
            ski_areas=areas,
            stations=stations,
        )
        if reason is None:
            continue
        lift = nearest_station(point, stations)
        rows.append(
            CandidateRow(
                osm_id=settlement.osm_id,
                name=settlement.name,
                latitude=settlement.latitude,
                longitude=settlement.longitude,
                settlement=settlement.settlement,
                alt_names=tuple(
                    merge_alt_names(
                        settlement.name,
                        settlement.alt_names,
                        point,
                        places.near(point, GEONAMES_MATCH_M),
                    )
                ),
                nearest_lift_name=lift[0].name if lift else "",
                nearest_lift_m=lift[1] if lift else None,
                qualified_by=reason,
            )
        )
    return rows


def _cell(text: str) -> str:
    """Return a value safe for one TSV cell: no tabs, no newlines."""
    return " ".join(text.split())


def write_tsv(rows: Iterable[CandidateRow], handle: io.TextIOBase | Any) -> int:
    """Write the candidate rows as TSV, header first.

    Args:
        rows: The rows.
        handle: A text stream.

    Returns:
        How many data rows were written.

    """
    handle.write("\t".join(TSV_COLUMNS) + "\n")
    count = 0
    for row in rows:
        values = [
            row.osm_id,
            _cell(row.name),
            f"{row.latitude:.7f}",
            f"{row.longitude:.7f}",
            row.settlement,
            ALT_SEPARATOR.join(
                _cell(a).replace(ALT_SEPARATOR, " ") for a in row.alt_names
            ),
            _cell(row.nearest_lift_name),
            "" if row.nearest_lift_m is None else str(row.nearest_lift_m),
            _cell(row.qualified_by),
        ]
        handle.write("\t".join(values) + "\n")
        count += 1
    return count


def read_tsv(text: str) -> list[CandidateRow]:
    """Parse ``place_candidates.tsv``.

    Args:
        text: The file's contents.

    Returns:
        Its rows, in file order. A row with no ``osm_id`` is skipped.

    Raises:
        ValueError: A required column is missing, a cell does not parse, or
            an ``osm_id`` appears twice.

    """
    reader = csv.DictReader(text.splitlines(), delimiter="\t", quoting=csv.QUOTE_NONE)
    missing = set(TSV_COLUMNS) - set(reader.fieldnames or [])
    if missing:
        raise ValueError(f"missing column(s): {', '.join(sorted(missing))}")
    rows: list[CandidateRow] = []
    seen: dict[str, int] = {}
    for number, raw in enumerate(reader, start=2):
        osm_id = (raw["osm_id"] or "").strip()
        if not osm_id:
            continue
        if osm_id in seen:
            raise ValueError(
                f"line {number}: {osm_id} is already on line {seen[osm_id]}"
            )
        seen[osm_id] = number
        settlement = (raw["settlement"] or "").strip().upper()
        if settlement not in SETTLEMENTS.values():
            raise ValueError(f"line {number}: unknown settlement {settlement!r}")
        try:
            latitude = float(raw["latitude"])
            longitude = float(raw["longitude"])
            lift_m = int(raw["nearest_lift_m"]) if raw["nearest_lift_m"] else None
        except (TypeError, ValueError) as exc:
            raise ValueError(f"line {number}: {exc}") from exc
        rows.append(
            CandidateRow(
                osm_id=osm_id,
                name=(raw["name"] or "").strip(),
                latitude=latitude,
                longitude=longitude,
                settlement=settlement,
                alt_names=tuple(
                    a.strip()
                    for a in (raw["alt_names"] or "").split(ALT_SEPARATOR)
                    if a.strip()
                ),
                nearest_lift_name=(raw["nearest_lift_name"] or "").strip(),
                nearest_lift_m=lift_m,
                qualified_by=(raw["qualified_by"] or "").strip(),
            )
        )
    return rows


# ---------------------------------------------------------------------------
# The resort match
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ResortRef:
    """A resort as the match reads it.

    Attributes:
        pk: The resort's id.
        name: Its name.
        names: Every name it answers to: ``name`` and ``name_alt``.
        pin: Its pin, or None.
        points: Its ``ResortLocation`` points, each ``(label, lat, lon)``.

    """

    pk: int
    name: str
    names: tuple[str, ...]
    pin: Point | None = None
    points: tuple[tuple[str, float, float], ...] = ()

    @property
    def has_point(self) -> bool:
        """Whether there is anything to measure a distance to."""
        return self.pin is not None or bool(self.points)

    def nearest(self, point: Point) -> tuple[float, str]:
        """Return the distance in km to the nearest of its points, and its phrase."""
        found: list[tuple[float, str]] = []
        if self.pin is not None:
            found.append(
                (haversine_m(*point, *self.pin) / 1000, f"the {self.name} pin")
            )
        found += [
            (haversine_m(*point, lat, lon) / 1000, f"{self.name}'s {label} point")
            for label, lat, lon in self.points
        ]
        return min(found)


@dataclass(frozen=True)
class Match:
    """A candidate's best resort match.

    Attributes:
        score: 0–100.
        resort_pk: The resort, or None when the score is 0.
        reason: Why, in words; "" for 0.

    """

    score: int
    resort_pk: int | None
    reason: str


# (base, proximity weight) when the resort is within MATCH_RADIUS_KM.
_NEAR_SCORES: dict[str | None, tuple[int, int]] = {
    "exact": (80, 20),
    "contains": (70, 30),
    "shares": (25, 35),
    None: (0, 50),
}
# A resort with a point, all of them further than MATCH_RADIUS_KM.
_FAR_SCORES: dict[str | None, int] = {
    "exact": 50,
    "contains": 40,
    "shares": 15,
    None: 0,
}
# A resort with no point: by name alone, never above NO_POINT_CAP.
_NO_POINT_SCORES: dict[str | None, int] = {
    "exact": NO_POINT_CAP,
    "contains": 70,
    "shares": 25,
    None: 0,
}
_STRENGTH = {"exact": 3, "contains": 2, "shares": 1, None: 0}


def name_relation(candidate: str, resort: str) -> tuple[str | None, str]:
    """Return how two names relate, and the phrase that says so.

    Args:
        candidate: The candidate's name (or one of its alternates).
        resort: A resort's name (or its ``name_alt``).

    Returns:
        ``("exact", …)``, ``("contains", "'Haute-Nendaz' contains 'Nendaz'")``,
        ``("shares", "Shares 'Saas'")`` or ``(None, "")``.

    """
    left, right = tokens(candidate), tokens(resort)
    if not left or not right:
        return None, ""
    if left == right:
        return "exact", f"Same name as {resort}"
    left_sig, right_sig = _significant(left), _significant(right)
    if left_sig != right_sig:
        if _strong(right_sig) and right_sig <= left_sig:
            return "contains", f"'{candidate}' contains '{resort}'"
        if _strong(left_sig) and left_sig <= right_sig:
            return "contains", f"'{resort}' contains '{candidate}'"
    shared = _strong(left) & _strong(right)
    if shared:
        word = _original_word(candidate, sorted(shared)[0])
        return "shares", f"Shares '{word}'"
    return None, ""


def _best_relation(names: Iterable[str], resort: ResortRef) -> tuple[str | None, str]:
    """Return the strongest relation between any candidate name and the resort's."""
    best: tuple[str | None, str] = (None, "")
    for candidate in names:
        for resort_name in resort.names:
            found = name_relation(candidate, resort_name)
            if _STRENGTH[found[0]] > _STRENGTH[best[0]]:
                best = found
    return best


def score_against(
    names: Iterable[str], point: Point, resort: ResortRef
) -> tuple[int, str]:
    """Return one resort's score for a candidate, and its reason.

    Args:
        names: The candidate's name and alternates.
        point: The candidate's point.
        resort: The resort.

    Returns:
        ``(score, reason)``; ``(0, "")`` when nothing relates them.

    """
    relation, phrase = _best_relation(names, resort)
    if not resort.has_point:
        score = _NO_POINT_SCORES[relation]
        reason = f"{phrase}; {resort.name} has no point to compare" if score else ""
        return score, reason
    distance_km, where = resort.nearest(point)
    if distance_km <= MATCH_RADIUS_KM:
        base, weight = _NEAR_SCORES[relation]
        score = round(base + weight * (1 - distance_km / MATCH_RADIUS_KM))
        if not score:
            return 0, ""
        place = f"{distance_km:.1f} km from {where}"
        return score, f"{phrase}, {place}" if phrase else place[0].upper() + place[1:]
    score = _FAR_SCORES[relation]
    if not score:
        return 0, ""
    with_resort = "" if resort.name in phrase else f" with {resort.name}"
    return score, f"{phrase}{with_resort}, but {distance_km:.1f} km away"


def match_score(
    name: str, alt_names: Iterable[str], point: Point, resorts: Iterable[ResortRef]
) -> Match:
    """Return a candidate's best match against every resort.

    Args:
        name: The candidate's name.
        alt_names: Its alternates.
        point: Its point.
        resorts: Every live resort (``load_resort_refs``).

    Returns:
        The highest-scoring resort, ties to the first by name; a zero match
        when none relates.

    """
    names = [name, *alt_names]
    best = Match(0, None, "")
    best_name = ""
    for resort in resorts:
        score, reason = score_against(names, point, resort)
        if score > best.score or (
            score == best.score and score and resort.name < best_name
        ):
            best, best_name = Match(score, resort.pk, reason), resort.name
    return best


def band(score: int) -> str:
    """Return the band a score falls in.

    Args:
        score: 0–100.

    Returns:
        ``MATCHED`` (90+, left out), ``LIKELY`` (60–89, default drop),
        ``POSSIBLE`` (25–59, default approve) or ``NEW`` (below 25).

    """
    if score >= MATCHED_FROM:
        return "MATCHED"
    if score >= LIKELY_FROM:
        return "LIKELY"
    if score >= POSSIBLE_FROM:
        return "POSSIBLE"
    return "NEW"


def load_resort_refs() -> list[ResortRef]:
    """Return every live resort, its names and its points, for ``match_score``.

    Two queries: the resorts, and their ``ResortLocation`` points.

    Returns:
        One ``ResortRef`` per live resort.

    """
    points: dict[int, list[tuple[str, float, float]]] = {}
    for resort_id, label, lat, lon in ResortLocation.objects.values_list(
        "resort_id", "location__name", "location__latitude", "location__longitude"
    ):
        points.setdefault(resort_id, []).append((label or "linked", lat, lon))
    refs: list[ResortRef] = []
    for pk, name, name_alt, pin_lat, pin_lon in Resort.objects.values_list(
        "pk", "name", "name_alt", "latitude", "longitude"
    ):
        alternates = [part.strip() for part in re.split(r"[/,]", name_alt or "")]
        refs.append(
            ResortRef(
                pk=pk,
                name=name,
                names=(name, *(a for a in alternates if a)),
                pin=(pin_lat, pin_lon)
                if pin_lat is not None and pin_lon is not None
                else None,
                points=tuple(points.get(pk, ())),
            )
        )
    return refs
