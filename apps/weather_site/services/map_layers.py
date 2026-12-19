"""
apps/weather_site/services/map_layers.py — the storm map's GeoJSON (SNOW-1665).

The storm page draws a MapLibre map on swisstopo's winter basemap
(SNOW-1665; until then an inline SVG, map_svg.py). This module builds
what goes on it, as GeoJSON the page embeds with ``json_script``:

- ``dots`` — every grid point on every day of the run, one feature per
  point and day, carrying the day, its snow band and whether it rains
  there (``rain``, SNOW-1697: the page rings it). The page filters the
  dots layer by day, so a day switch fetches nothing. A past day
  (SNOW-1698) draws only its own points, those with a record that day.
- ``outlines`` — the outline of each region where a storm brings a resort
  20 cm, and a label point at its northern edge, once per day of that
  storm, so the page shows a region only on its storm's days.
- ``borders`` — the EAWS micro-region (L4) borders, always drawn; they
  hold the major and sub-region lines too. They are the same for every
  request, so they are built once per process and rebuilt only when the
  regions change.
- ``climate_bands`` — the three climate bands (Northern, Inner and
  Southern Alps, ``apps/weather/services/climate_bands.py``), each the
  union of its micro-regions, with a label point inside it. Like the
  borders they are the same for every request and cached per process.
- ``bounds`` — the box round every drawn point, the map's opening camera.
- ``band_scale`` — the bands' thresholds, for the timeline's script to
  colour each hour's dots the way ``band_for`` colours a day's (SNOW-1693).
- ``wind_arrows`` — the day's wind arrows, placed along the map's upwind
  edges in screen space, since they point with the wind and not at a place.
- ``fronts`` — each front snapshot ``detect_fronts`` stored for the run
  (SNOW-1676), and for a past day its own run's (SNOW-1698,
  ``own_day_fronts``), as a line along its leading edge, on its ``valid_to`` UTC
  day, the way the grid's days are dated; later snapshots of a day draw
  stronger. Each carries ``at``, its full UTC time, for the timeline
  (SNOW-1693). ``front_days`` sums each day's fronts up for the page's line
  under the heading. Staff only and marked Beta: a line is a sketch of the
  grid points the detector kept, not an analysed front.

Rings are simplified to ``SIMPLIFY_DEG`` and coordinates rounded to
``COORD_DECIMALS`` places (about 10 m), which keeps the page small and is
invisible at the zooms the page is read at.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Count, Max
from shapely.errors import ShapelyError
from shapely.geometry import LineString, MultiPolygon, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import polylabel, unary_union

from apps.regions.models import MicroRegion
from apps.weather.models import Front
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
    """Return every grid point on every shown day as one FeatureCollection.

    Each feature is a Point with ``day`` (ISO date), ``band`` (a token
    from ``band_for``), ``cm`` (the new snow, 0 with no reading) and
    ``rain`` (whether the day rains at the point, ``Story.rain``). Within
    a day the snowier dots come last, so MapLibre draws them on top. A
    forecast day draws the run's points (``Story.points``); a past day
    (SNOW-1698) only its own (``Story.past_points``), so a point with no
    record that day has no dot rather than a dry one.

    Args:
        story: The run.

    Returns:
        The collection; empty with no points.

    """
    features: list[dict[str, Any]] = []
    for day in story.shown_days:
        snow = story.snow.get(day, {})
        raining = story.rain.get(day, set())
        points = (
            story.past_points.get(day, {}) if day in story.past else story.points
        )
        drawn = sorted(
            ((snow.get(pk) or 0.0, pk, point) for pk, point in points.items()),
            key=lambda item: (item[0], item[1]),
        )
        iso = day.isoformat()
        for cm, pk, point in drawn:
            features.append(
                {
                    "type": "Feature",
                    "geometry": {
                        "type": "Point",
                        "coordinates": _round(point.longitude, point.latitude),
                    },
                    "properties": {
                        "day": iso,
                        "band": band_for(snow.get(pk)),
                        "cm": round(cm, 1),
                        "rain": pk in raining,
                    },
                }
            )
    return _collection(features)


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


_BORDERS: dict[str, Any] = {"key": None, "borders": None}


def _regions_key() -> tuple[Any, ...]:
    """Return the drawn regions' count and newest change, the caches' key."""
    micros = MicroRegion.objects.exclude(boundary__isnull=True)
    return tuple(micros.aggregate(n=Count("id"), latest=Max("updated_at")).values())


def borders() -> dict[str, Any]:
    """Return the L4 borders, cached per process until the regions change.

    The cache is keyed on the regions' count and newest change, so a
    region import redraws them.

    Returns:
        One FeatureCollection, empty when no region has a boundary.

    """
    micros = MicroRegion.objects.exclude(boundary__isnull=True)
    key = _regions_key()
    if _BORDERS["key"] != key:
        _BORDERS["borders"] = _line_features(
            micros.order_by("region_id").values_list("boundary", flat=True)
        )
        _BORDERS["key"] = key
    found: dict[str, Any] = _BORDERS["borders"]
    return found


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

_CLIMATE_BANDS: dict[str, Any] = {"key": None, "bands": None}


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
    key = _regions_key()
    if _CLIMATE_BANDS["key"] != key:
        _CLIMATE_BANDS["bands"] = _climate_band_features()
        _CLIMATE_BANDS["key"] = key
    found: dict[str, Any] = _CLIMATE_BANDS["bands"]
    return found


def outlines(region_days: dict[str, set[dt.date]]) -> dict[str, Any]:
    """Return each storm region's outline and its label point, once per storm day.

    Each region gives two features per day a storm names it, both with its
    ``name`` and the ``day`` (``YYYY-MM-DD``), so the map draws a region
    only on its storm's days, with the same day filter as the dots: a
    MultiLineString with ``kind: "outline"``, and a Point with
    ``kind: "label"`` at the region's northernmost vertex, where the page
    hangs the label above it.

    Args:
        region_days: The regions' codes and their storm days, from
            ``Story.region_days``.

    Returns:
        The FeatureCollection; empty with no region or no boundary.

    """
    if not region_days:
        return _collection([])
    features: list[dict[str, Any]] = []
    for region in MicroRegion.objects.filter(
        region_id__in=region_days, boundary__isnull=False
    ).order_by("region_id"):
        geometry = outline_geometry(region.boundary)
        if geometry is None:
            continue
        top = max(
            (position for line in geometry["coordinates"] for position in line),
            key=lambda position: position[1],
        )
        for day in sorted(region_days[region.region_id]):
            properties = {"name": region.name, "day": day.isoformat()}
            features.append(
                {
                    "type": "Feature",
                    "geometry": geometry,
                    "properties": {**properties, "kind": "outline"},
                }
            )
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Point", "coordinates": list(top)},
                    "properties": {**properties, "kind": "label"},
                }
            )
    return _collection(features)


def bounds(story: Story) -> list[list[float]]:
    """Return the box round every drawn point, for the opening camera.

    Args:
        story: The run, whose points are drawn.

    Returns:
        ``[[west, south], [east, north]]``; the storm grid's box when
        there are no points.

    """
    if not story.points:
        return [[WEST, SOUTH], [EAST, NORTH]]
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
        The arrows; none with no wind.

    """
    if wind is None:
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


# Fronts (SNOW-1676 snapshots): a line's points are binned this far apart,
# in degrees, across the way the front moves; each bin keeps its point
# furthest along it, the leading edge.
FRONT_BIN_DEG = 0.25

# A day's first snapshot draws at this opacity, its last at 1.
FRONT_FIRST_OPACITY = 0.35


def _front_day(front: Front) -> dt.date:
    """Return a front's day: the UTC date of its ``valid_to``.

    The grid's days are UTC days (``Story.days``), and ``storms_for_front``
    dates a front the same way.
    """
    return front.valid_to.astimezone(dt.UTC).date()


def own_day_fronts(rows: Iterable[Front], run: dt.date) -> list[Front]:
    """Return the run's fronts, and each past run's on its own day only (SNOW-1698).

    A past day is told by its own last forecast, so it shows the fronts
    its own run (``forecast_on`` the day) found valid that day: a past
    run's snapshot is kept only when its ``valid_to`` UTC day (as
    ``fronts`` dates it) equals its ``forecast_on``. Its snapshots valid on
    later days are the run's to tell, so they are dropped from the map and
    the heading alike.

    Args:
        rows: The run's fronts and the past runs'.
        run: The run's day.

    Returns:
        The fronts to draw, in the order given.

    """
    return [
        front
        for front in rows
        if front.forecast_on == run or _front_day(front) == front.forecast_on
    ]


def front_line(
    points: Iterable[Iterable[float]], towards_deg: float | None
) -> list[list[float]]:
    """Return a front's leading edge as one line, ``[[lon, lat], …]``.

    Each point is projected onto the way the front moves and the axis
    across it, on a plane with longitude scaled by the cosine of the mean
    latitude. Points are binned ``FRONT_BIN_DEG`` apart across the motion;
    each bin keeps its point furthest along it, and the bins run in order
    across. With no direction the line runs west to east and each bin is
    the mean of its points.

    **The motion lies to the left of the line's direction** (SNOW-1696).
    The bins run in increasing ``across = x·cosθ − y·sinθ``, the vector
    ``(cosθ, −sinθ)``; the motion is ``(sinθ, cosθ)``; their cross product
    is ``cos²θ + sin²θ = 1 > 0``. The page's front symbols, drawn upright
    on the line with ``icon-rotation-alignment: map``, point to the left
    of the line's direction, so they face the way the front moves.

    Args:
        points: ``[lat, lon]`` pairs, as ``Front.points`` stores them.
        towards_deg: The bearing the front moves towards, or None.

    Returns:
        The line's positions, rounded; fewer than two when it has no length.

    """
    pairs = [(float(lat), float(lon)) for lat, lon, *_rest in points]
    if not pairs:
        return []
    scale = math.cos(math.radians(sum(lat for lat, _lon in pairs) / len(pairs)))
    bins: dict[int, list[tuple[float, float, float]]] = {}
    for lat, lon in pairs:
        x, y = lon * scale, lat
        if towards_deg is None:
            across, along = x, 0.0
        else:
            rad = math.radians(towards_deg)
            along = x * math.sin(rad) + y * math.cos(rad)
            across = x * math.cos(rad) - y * math.sin(rad)
        bins.setdefault(math.floor(across / FRONT_BIN_DEG), []).append(
            (along, lat, lon)
        )
    line: list[list[float]] = []
    for key in sorted(bins):
        members = bins[key]
        if towards_deg is None:
            lat = sum(m[1] for m in members) / len(members)
            lon = sum(m[2] for m in members) / len(members)
        else:
            _along, lat, lon = max(members)
        line.append(_round(lon, lat))
    return line


def _snapshot_order(fronts: list[Front]) -> dict[dt.datetime, tuple[int, int]]:
    """Return each ``valid_to``'s place among its day's snapshots, and their count."""
    by_day: dict[dt.date, set[dt.datetime]] = {}
    for front in fronts:
        by_day.setdefault(_front_day(front), set()).add(front.valid_to)
    found: dict[dt.datetime, tuple[int, int]] = {}
    for times in by_day.values():
        for index, at in enumerate(sorted(times)):
            found[at] = (index, len(times))
    return found


def fronts(rows: Iterable[Front], days: Iterable[dt.date]) -> dict[str, Any]:
    """Return each front snapshot on a shown day as a line.

    Each feature is a LineString along the front's leading edge
    (``front_line``) with ``day`` (ISO), ``kind`` (``warm``, ``cold`` or
    ``occluded``), ``hour`` (``valid_to`` in UTC, ``HH:MM``), ``order``
    (its place among the day's snapshot times, from 0), ``opacity``,
    from ``FRONT_FIRST_OPACITY`` for the day's first snapshot to 1 for its
    last, so the latest draws strongest, and ``at``, the full UTC ISO time
    of ``valid_to``, which the timeline (SNOW-1693) matches an hour's
    latest snapshot on, and ``oriented``, whether it has a direction (0°
    is one), so only an oriented front draws its symbols (SNOW-1696). A
    front whose line has fewer than two positions is left out.

    Args:
        rows: The run's fronts.
        days: The days shown.

    Returns:
        The FeatureCollection, in ``valid_to`` then kind order.

    """
    shown = set(days)
    kept = sorted(
        (front for front in rows if _front_day(front) in shown),
        key=lambda front: (front.valid_to, front.kind),
    )
    order = _snapshot_order(kept)
    features: list[dict[str, Any]] = []
    for front in kept:
        line = front_line(front.points or [], front.mean_direction_deg)
        if len(line) < 2:
            continue
        index, count = order[front.valid_to]
        step = index / (count - 1) if count > 1 else 1.0
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": line},
                "properties": {
                    "day": _front_day(front).isoformat(),
                    "kind": front.kind.lower(),
                    "hour": front.valid_to.astimezone(dt.UTC).strftime("%H:%M"),
                    "at": front.valid_to.astimezone(dt.UTC).isoformat(),
                    "order": index,
                    "oriented": front.mean_direction_deg is not None,
                    "opacity": round(
                        FRONT_FIRST_OPACITY + (1 - FRONT_FIRST_OPACITY) * step, 2
                    ),
                },
            }
        )
    return _collection(features)


@dataclass(frozen=True)
class FrontSummary:
    """One kind of front on one day, for the line under the day's heading.

    ``kind`` is ``warm``, ``cold`` or ``occluded``; ``towards_deg`` the
    mean bearing its snapshots move towards (None when none has one);
    ``hours`` its snapshot times, ``HH:MM`` UTC, earliest first.
    """

    kind: str
    towards_deg: float | None
    hours: tuple[str, ...]


# The order the page lists the kinds in.
_KIND_ORDER = (Front.Kind.COLD, Front.Kind.WARM, Front.Kind.OCCLUDED)


def _mean_bearing(bearings: list[float]) -> float | None:
    """Return the vector mean of ``bearings``, or None with none or a tie."""
    east = sum(math.sin(math.radians(b)) for b in bearings)
    north = sum(math.cos(math.radians(b)) for b in bearings)
    if math.hypot(east, north) < 1e-9:
        return None
    return round(math.degrees(math.atan2(east, north)) % 360, 1)


def front_days(
    rows: Iterable[Front], days: Iterable[dt.date]
) -> dict[dt.date, list[FrontSummary]]:
    """Return, per shown day with a front, one summary per kind present.

    Only the fronts ``fronts`` draws count, so the line never names a
    front the map leaves out.

    Args:
        rows: The run's fronts.
        days: The days shown.

    Returns:
        The days that have a front, each with its kinds, cold, warm then
        occluded; a day with none is absent.

    """
    shown = set(days)
    grouped: dict[tuple[dt.date, str], list[Front]] = {}
    for front in rows:
        day = _front_day(front)
        if (
            day not in shown
            or len(front_line(front.points or [], front.mean_direction_deg)) < 2
        ):
            continue
        grouped.setdefault((day, front.kind), []).append(front)
    found: dict[dt.date, list[FrontSummary]] = {}
    for day in sorted(shown):
        for kind in _KIND_ORDER:
            members = grouped.get((day, kind))
            if not members:
                continue
            bearings = [
                f.mean_direction_deg
                for f in members
                if f.mean_direction_deg is not None
            ]
            hours = sorted(
                {f.valid_to.astimezone(dt.UTC).strftime("%H:%M") for f in members}
            )
            found.setdefault(day, []).append(
                FrontSummary(
                    kind=kind.lower(),
                    towards_deg=_mean_bearing(bearings) if bearings else None,
                    hours=tuple(hours),
                )
            )
    return found
