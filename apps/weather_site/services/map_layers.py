"""
apps/weather_site/services/map_layers.py — the storm map's GeoJSON (SNOW-1665).

The storm page draws a MapLibre map on swisstopo's winter basemap
(SNOW-1665; until then an inline SVG, map_svg.py). This module builds
what goes on it, as GeoJSON the page embeds with ``json_script``:

- ``dots`` — every grid point on every day of the run: each point's
  position once, then per day its snow, band and whether it rains there
  (``rain``, SNOW-1697: the page rings it), compact since SNOW-1711. The
  page rebuilds one feature per point and day and filters the dots layer
  by day, so a day switch fetches nothing. A past day (SNOW-1698) draws
  only its own points, those with a record that day.
- ``borders`` — the EAWS micro-region (L4) borders, always drawn; they
  hold the major and sub-region lines too. They are the same for every
  request, so they are built once and rebuilt only when the regions change.
- ``climate_bands`` — the three climate bands (Northern, Inner and
  Southern Alps, ``apps/weather/services/climate_bands.py``), each the
  union of its micro-regions, with a label point inside it. Like the
  borders they are the same for every request and built once.
- ``bounds`` — the box round every drawn point, the map's opening camera.
- ``GRID_BOX`` — the storm grid's box, the map's limit (``maxBounds``).
- ``band_scale`` — the bands' thresholds, for the timeline's script to
  colour each hour's dots the way ``band_for`` colours a day's (SNOW-1693).
- ``wind_arrows`` — the day's wind arrows, placed along the map's upwind
  edges in screen space, since they point with the wind and not at a place.
Rings are simplified to ``SIMPLIFY_DEG`` and coordinates rounded to
``COORD_DECIMALS`` places (about 10 m), which keeps the page small and is
invisible at the zooms the page is read at.

The borders and the climate bands are kept in the shared cache as well as in
the process: building the bands takes the better part of a second on a fast
machine and about 3 s on a 0.5-CPU web instance, and every new worker after
a deploy paid it, so the page's HTML, and with it the whole page, came 3 s
late (Hugo, 20 Dec 2026: the page drew nothing until the map was ready).
Now only the first build after a regions change pays it.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

from django.core.cache import cache
from django.db.models import Count, Max
from shapely.errors import ShapelyError
from shapely.geometry import LineString, MultiPolygon, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import polylabel, unary_union

from apps.regions.models import MicroRegion
from apps.weather.services import climate_bands as climate
from apps.weather.services.storm_grid import EAST, NORTH, SOUTH, WEST
from apps.weather_site.services.story import Story, Wind

logger = logging.getLogger(__name__)

# Douglas-Peucker tolerance for region rings, in degrees (about 150–220 m).
SIMPLIFY_DEG = 0.002

# Decimal places kept on every coordinate: 4 is about 10 m.
COORD_DECIMALS = 4

# A dot with less than this much new snow, in cm, is drawn dry.
DRY_BELOW_CM = 1.0

# Wind arrows: how many along the top and bottom edges, and along the left
# and right ones; an edge gets arrows when the downwind direction points
# into the map through it by more than WIND_EDGE_FACING (a cosine).
WIND_ARROWS_ACROSS = 4
WIND_ARROWS_DOWN = 2
WIND_EDGE_FACING = 0.3
# Below this steadiness the day's winds mostly cancel (Hugo, 20 Dec 2026:
# on Mon 21 Dec the snow points blew south, east and north, and their mean
# was a weak SE wind nobody had), so the edges draw no arrows at all.
WIND_STEADY_MIN = 0.5
# How far in from its edge an arrow's centre sits, in px.
WIND_INSET_PX = 16.0


@dataclass(frozen=True)
class Band:
    """One colour band of new snow, in cm: ``low`` inclusive, ``high`` exclusive.

    ``fill`` is the band's CSS class, such as ``fill-snow-1``, for the key;
    ``key`` is its token, such as ``snow-1``, which the map's script reads
    as ``--color-snow-1``.
    """

    low: float
    high: float | None
    fill: str
    label: str

    @property
    def key(self) -> str:
        """Return the band's token name, the fill class without ``fill-``."""
        return self.fill.removeprefix("fill-")


# The mockup's five bands. Each fill is a Tailwind class on a --color-snow-*
# token in src/css/main.css; the map reads the same tokens off its
# .map-surface-light root, so the dots keep the light palette in dark mode.
BANDS: tuple[Band, ...] = (
    Band(1, 5, "fill-snow-1", "1–5"),
    Band(5, 10, "fill-snow-2", "5–10"),
    Band(10, 20, "fill-snow-3", "10–20"),
    Band(20, 30, "fill-snow-4", "20–30"),
    Band(30, None, "fill-snow-5", "30+ cm"),
)
DRY_FILL = "fill-snow-dry"
DRY_KEY = "snow-dry"


def band_for(cm: float | None) -> str:
    """Return the band token for a day's new snow at a point.

    Args:
        cm: The new snow, or None when the point has no reading.

    Returns:
        ``snow-dry`` under ``DRY_BELOW_CM``, else the band's key.

    """
    if cm is None or cm < DRY_BELOW_CM:
        return DRY_KEY
    for band in BANDS:
        if band.high is None or cm < band.high:
            return band.key
    return BANDS[-1].key  # pragma: no cover - the last band is open-ended


def band_scale() -> dict[str, Any]:
    """Return the bands' thresholds for the timeline's script (SNOW-1693).

    ``static/js/storm_timeline.js`` colours each hour's dots itself, so it
    reads the same thresholds ``band_for`` does, rendered into the page.

    Returns:
        ``{"dry_below": cm, "dry": key, "bands": [{"high": cm | None,
        "key": key}, ...]}``, lowest band first.

    """
    return {
        "dry_below": DRY_BELOW_CM,
        "dry": DRY_KEY,
        "bands": [{"high": band.high, "key": band.key} for band in BANDS],
    }


def _collection(features: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a GeoJSON FeatureCollection of ``features``."""
    return {"type": "FeatureCollection", "features": features}


def _round(lon: float, lat: float) -> list[float]:
    """Return a position rounded to ``COORD_DECIMALS``."""
    return [round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)]


def dots(story: Story) -> dict[str, Any]:
    """Return every grid point on every shown day, in a compact form (SNOW-1711).

    ``{"points": [[lon, lat], ...], "days": {"YYYY-MM-DD": [row, ...]}}``:
    each drawn point's position once, then per day one row per drawn point,
    ``[i, cm, band, rain]``: its index into ``points``, the new snow (0 with
    no reading), its band (a token from ``band_for``) and whether the day
    rains there (``Story.rain``, as 1 or 0). Within a day the snowier rows
    come last, so MapLibre draws them on top. A forecast day draws the run's
    points (``Story.points``); a past day (SNOW-1698) only its own
    (``Story.past_points``), so a point with no record that day has no dot
    rather than a dry one.

    The page once carried one GeoJSON feature per point and day: 7,400 of
    them, 1.3 MB of page at production size. ``storm_map.js``'s
    ``expandDots`` rebuilds those features from this shape in the browser.

    Args:
        story: The run.

    Returns:
        The compact dots; both parts empty with no points.

    """
    positions: list[list[float]] = []
    index: dict[int, int] = {}
    days: dict[str, list[list[Any]]] = {}
    for day in story.shown_days:
        snow = story.snow.get(day, {})
        raining = story.rain.get(day, set())
        points = story.past_points.get(day, {}) if day in story.past else story.points
        drawn = sorted(
            ((snow.get(pk) or 0.0, pk, point) for pk, point in points.items()),
            key=lambda item: (item[0], item[1]),
        )
        rows: list[list[Any]] = []
        for cm, pk, point in drawn:
            if pk not in index:
                index[pk] = len(positions)
                positions.append(_round(point.longitude, point.latitude))
            rows.append(
                [index[pk], round(cm, 1), band_for(snow.get(pk)), int(pk in raining)]
            )
        days[day.isoformat()] = rows
    return {"points": positions, "days": days}


def _rings(geometry: dict[str, Any] | None) -> Iterable[list[list[float]]]:
    """Yield the outer rings of a GeoJSON Polygon or MultiPolygon."""
    if not geometry:
        return
    kind = geometry.get("type")
    coordinates = geometry.get("coordinates") or []
    if kind == "Polygon" and coordinates:
        yield coordinates[0]
    elif kind == "MultiPolygon":
        for polygon in coordinates:
            if polygon:
                yield polygon[0]


def simplify_ring(ring: list[list[float]]) -> list[list[float]]:
    """Return one ring simplified to ``SIMPLIFY_DEG`` and rounded.

    Args:
        ring: ``[[lon, lat], …]``.

    Returns:
        The ring's kept positions, or ``[]`` for one too small to draw.

    """
    positions = [(float(lon), float(lat)) for lon, lat, *_rest in ring]
    if len(positions) < 3:
        return []
    line = LineString(positions).simplify(SIMPLIFY_DEG, preserve_topology=False)
    kept = [_round(lon, lat) for lon, lat in line.coords]
    if len(kept) < 3:
        return []
    return kept


def outline_geometry(geometry: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return a region's outer rings as one simplified MultiLineString.

    Args:
        geometry: The region's GeoJSON Polygon or MultiPolygon.

    Returns:
        The geometry, or None when no ring is big enough to draw.

    """
    lines = [kept for ring in _rings(geometry) if (kept := simplify_ring(ring))]
    if not lines:
        return None
    return {"type": "MultiLineString", "coordinates": lines}


def _line_features(boundaries: Iterable[dict[str, Any] | None]) -> dict[str, Any]:
    """Return each boundary's outline as one FeatureCollection."""
    features = []
    for boundary in boundaries:
        geometry = outline_geometry(boundary)
        if geometry is not None:
            features.append({"type": "Feature", "geometry": geometry, "properties": {}})
    return _collection(features)


# The regions' layers, by name, as (regions key, collection) in this process;
# the shared cache holds them for every other process (see the header).
_LOCAL: dict[str, tuple[tuple[Any, ...], dict[str, Any]]] = {}
# One at a time: a layer's union of every region takes more memory than the web
# service has to spare for four (SNOW-1790).
_LOCAL_LOCK = threading.Lock()
REGION_LAYERS_CACHE_SECONDS = 60 * 60 * 24 * 30
REGION_LAYERS_CACHE_VERSION = "v1"


def _regions_key() -> tuple[Any, ...]:
    """Return the drawn regions' count and newest change, the caches' key."""
    micros = MicroRegion.objects.exclude(boundary__isnull=True)
    return tuple(micros.aggregate(n=Count("id"), latest=Max("updated_at")).values())


def _region_layer(name: str, build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Return one regions layer, built once per state of the regions.

    The process keeps the last one it read; any other process reads it from
    the shared cache, so only the first build after a regions change pays
    for it.

    Args:
        name: The layer's name, part of its cache key.
        build: Builds the layer from the regions.

    Returns:
        The layer's FeatureCollection.

    """
    key = _regions_key()
    local = _LOCAL.get(name)
    if local is not None and local[0] == key:
        return local[1]
    with _LOCAL_LOCK:
        # The request it waited for may have built this very layer.
        local = _LOCAL.get(name)
        if local is not None and local[0] == key:
            return local[1]
        # isoformat, not str(): a datetime's str() holds a space, which a cache
        # key must not (Django warns: memcached refuses it).
        shared_key = ":".join(
            part.isoformat() if isinstance(part, dt.datetime) else str(part)
            for part in ("weather-map", name, REGION_LAYERS_CACHE_VERSION, *key)
        )
        hit = cache.get(shared_key)
        found: dict[str, Any]
        if isinstance(hit, dict):
            found = hit
        else:
            found = build()
            cache.set(shared_key, found, REGION_LAYERS_CACHE_SECONDS)
            logger.debug("Built the weather map's %s", name)
        _LOCAL[name] = (key, found)
        return found


def borders() -> dict[str, Any]:
    """Return the L4 borders, built once until the regions change.

    The cache is keyed on the regions' count and newest change, so a
    region import redraws them.

    Returns:
        One FeatureCollection, empty when no region has a boundary.

    """

    def build() -> dict[str, Any]:
        """Draw every L4 boundary as lines."""
        micros = MicroRegion.objects.exclude(boundary__isnull=True)
        return _line_features(
            micros.order_by("region_id").values_list("boundary", flat=True)
        )

    return _region_layer("borders", build)


# Climate bands: neighbouring micro-regions from different services do not
# meet exactly, so each band's union is closed by this much, in degrees
# (about 200 m), to seal the seams; a hole or a part smaller than
# BAND_MIN_AREA_DEG2 (about 8 km²) is a seam left over, not a place, and is
# dropped.
BAND_CLOSE_DEG = 0.002
BAND_MIN_AREA_DEG2 = 0.001

# A band label's polylabel precision, in degrees.
BAND_LABEL_TOLERANCE_DEG = 0.01


def _in_grid(geometry: BaseGeometry) -> bool:
    """Return whether a region lies in the storm grid's box.

    Its representative point decides, so a region over the box's edge is
    kept whole; the Pyrenees and Corsica, which ``climate_bands`` gives a
    band for completeness, fall outside.
    """
    point = geometry.representative_point()
    lon, lat = float(point.x), float(point.y)
    return WEST <= lon <= EAST and SOUTH <= lat <= NORTH


def _band_parts(geometries: list[BaseGeometry]) -> list[Polygon]:
    """Return a band's regions merged, sealed and simplified, largest first."""
    merged = unary_union(geometries).buffer(BAND_CLOSE_DEG).buffer(-BAND_CLOSE_DEG)
    parts = merged.geoms if isinstance(merged, MultiPolygon) else [merged]
    kept = []
    for part in parts:
        if not isinstance(part, Polygon) or part.area < BAND_MIN_AREA_DEG2:
            continue
        holes = [
            ring for ring in part.interiors if Polygon(ring).area >= BAND_MIN_AREA_DEG2
        ]
        sealed = Polygon(part.exterior, holes).simplify(
            SIMPLIFY_DEG, preserve_topology=True
        )
        if isinstance(sealed, Polygon) and not sealed.is_empty:
            kept.append(sealed)
    return sorted(kept, key=lambda part: -part.area)


def _polygon_coordinates(polygon: Polygon) -> list[list[list[float]]]:
    """Return a polygon's rings as GeoJSON coordinates, rounded."""
    rings = [polygon.exterior, *polygon.interiors]
    return [[_round(lon, lat) for lon, lat, *_rest in ring.coords] for ring in rings]


def _band_geometries() -> dict[str, list[BaseGeometry]]:
    """Return each band's micro-region shapes in the grid's box."""
    grouped: dict[str, list[BaseGeometry]] = {}
    rows = (
        MicroRegion.objects.exclude(boundary__isnull=True)
        .order_by("region_id")
        .values_list("region_id", "boundary")
    )
    for region_id, boundary in rows:
        band = climate.band_for(region_id)
        if band is None or not boundary:
            continue
        try:
            geometry = shape(boundary)
        except AttributeError, KeyError, TypeError, ValueError, ShapelyError:
            logger.warning("Skipping %s: its boundary is not GeoJSON", region_id)
            continue
        if not geometry.is_valid:
            geometry = geometry.buffer(0)
        if geometry.is_empty or not _in_grid(geometry):
            continue
        grouped.setdefault(band, []).append(geometry)
    return grouped


def _climate_band_features() -> dict[str, Any]:
    """Build the climate bands' collection; see ``climate_bands``."""
    grouped = _band_geometries()
    features: list[dict[str, Any]] = []
    for band in climate.BANDS:
        parts = _band_parts(grouped.get(band, []))
        if not parts:
            continue
        properties = {"band": band, "name": climate.BAND_NAMES[band]}
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "MultiPolygon",
                    "coordinates": [_polygon_coordinates(part) for part in parts],
                },
                "properties": {**properties, "kind": "area"},
            }
        )
        label = polylabel(parts[0], tolerance=BAND_LABEL_TOLERANCE_DEG)
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": _round(label.x, label.y)},
                "properties": {**properties, "kind": "label"},
            }
        )
    return _collection(features)


@dataclass(frozen=True)
class ClimateKey:
    """One climate band in the map's key: its name and its swatch's classes."""

    band: str
    name: str
    fill: str
    stroke: str


# The key's swatches: Tailwind classes on the --color-climate-* tokens in
# src/css/main.css, which the map's script reads for the bands' paint.
CLIMATE_KEY: tuple[ClimateKey, ...] = (
    ClimateKey(
        climate.NORTH,
        climate.BAND_NAMES[climate.NORTH],
        "fill-climate-north",
        "stroke-climate-north",
    ),
    ClimateKey(
        climate.INNER,
        climate.BAND_NAMES[climate.INNER],
        "fill-climate-inner",
        "stroke-climate-inner",
    ),
    ClimateKey(
        climate.SOUTH,
        climate.BAND_NAMES[climate.SOUTH],
        "fill-climate-south",
        "stroke-climate-south",
    ),
)


def climate_bands() -> dict[str, Any]:
    """Return the three climate bands as map areas, cached like the borders.

    Each band in the grid's box gives two features, both with ``band``
    (``north``, ``inner`` or ``south``) and ``name`` (``BAND_NAMES``): a
    MultiPolygon with ``kind: "area"``, the union of its micro-regions,
    sealed at the seams between services and simplified to
    ``SIMPLIFY_DEG``; and a Point with ``kind: "label"`` at the pole of
    inaccessibility of its largest part, where the page hangs its name.
    Not per day: a band is the same on every day.

    Returns:
        One FeatureCollection, in ``BANDS`` order; empty when no region
        has a boundary.

    """
    return _region_layer("climate-bands", _climate_band_features)


# The storm grid's box, ``[[west, south], [east, north]]``: everything the page
# draws, wind included, lies inside it, so the map may not pan or zoom out
# past it (Hugo, 20 Dec 2026), and on a desktop the map takes its shape.
GRID_BOX = [[WEST, SOUTH], [EAST, NORTH]]


def bounds(story: Story) -> list[list[float]]:
    """Return the box round every drawn point, for the opening camera.

    Args:
        story: The run, whose points are drawn.

    Returns:
        ``[[west, south], [east, north]]``; the storm grid's box when
        there are no points.

    """
    if not story.points:
        return [list(corner) for corner in GRID_BOX]
    lons = [point.longitude for point in story.points.values()]
    lats = [point.latitude for point in story.points.values()]
    return [_round(min(lons), min(lats)), _round(max(lons), max(lats))]


@dataclass(frozen=True)
class WindArrow:
    """One wind arrow over the map, in screen space.

    ``x`` and ``y`` place it on an edge, as percentages of the map's width
    and height; ``dx`` and ``dy`` move it in from that edge, in px; it is
    turned ``rotate`` degrees to point downwind.
    """

    x: str
    y: str
    dx: float
    dy: float
    rotate: float


def _place(edge: str, k: int, count: int) -> tuple[str, str, float, float]:
    """Return arrow ``k`` of ``count`` on one edge as ``(x, y, dx, dy)``.

    Args:
        edge: ``top``, ``right``, ``bottom`` or ``left``.
        k: The arrow's place along the edge, from 0.
        count: How many arrows the edge holds, evenly spaced.

    Returns:
        Its place on the edge, in percent, and its step in from it, in px.

    """
    along = f"{(k + 0.5) / count * 100:g}%"
    inset = WIND_INSET_PX
    return {
        "top": (along, "0%", 0.0, inset),
        "right": ("100%", along, -inset, 0.0),
        "bottom": (along, "100%", 0.0, -inset),
        "left": ("0%", along, inset, 0.0),
    }[edge]


# Each edge's inward normal in screen space (y runs down) and arrow count.
_EDGES: tuple[tuple[str, float, float, int], ...] = (
    ("top", 0.0, 1.0, WIND_ARROWS_ACROSS),
    ("right", -1.0, 0.0, WIND_ARROWS_DOWN),
    ("bottom", 0.0, -1.0, WIND_ARROWS_ACROSS),
    ("left", 1.0, 0.0, WIND_ARROWS_DOWN),
)


def wind_arrows(wind: Wind | None) -> list[WindArrow]:
    """Return the arrows along each edge the wind blows in across.

    The arrows sit just inside the map's edges, all pointing downwind.
    Screen y runs down, so a north wind (blowing south) points down and
    enters through the top edge.

    Args:
        wind: The day's prevailing wind, or None.

    Returns:
        The arrows; none with no wind, or with winds that mostly cancel
        (``WIND_STEADY_MIN``).

    """
    if wind is None or wind.steadiness < WIND_STEADY_MIN:
        return []
    rad = math.radians(wind.downwind_deg)
    down_x, down_y = math.sin(rad), -math.cos(rad)
    arrows: list[WindArrow] = []
    for edge, in_x, in_y, count in _EDGES:
        if down_x * in_x + down_y * in_y <= WIND_EDGE_FACING:
            continue
        for k in range(count):
            x, y, dx, dy = _place(edge, k, count)
            arrows.append(WindArrow(x, y, dx, dy, wind.downwind_deg))
    return arrows
