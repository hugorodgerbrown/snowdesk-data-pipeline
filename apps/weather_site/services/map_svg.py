"""
apps/weather_site/services/map_svg.py — the storm map's SVG geometry (SNOW-1655).

The map is drawn on the server, as an inline SVG: the avalanche regions as
a pale ground, every grid point as a dot coloured by one day's new snow,
and an outline around each region where a storm brings a resort 20 cm.
This module works out the geometry; ``templates/weather_site/_storm_map.html``
draws it, so every name goes through the template's escaping.

The projection is equirectangular over the storm grid's box
(``apps.weather.services.storm_grid``), with longitude scaled by the
cosine of the box's middle latitude so the Alps keep their shape.

The ground — every micro-region's boundary — is the heaviest part and the
same for every request, so it is built once per process and rebuilt only
when the regions change. So are the borders the page can switch on and
off: the EAWS levels L1 (major regions), L2 (sub-regions) and L4
(micro-regions), and the national borders, which are always drawn and are
each country's major regions merged. Rings are thinned to points ``MIN_STEP_PX`` apart
on screen, which keeps the page small and is invisible at this scale.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

from django.db.models import Count, Max
from shapely.geometry import mapping, shape
from shapely.ops import unary_union

from apps.regions.models import MajorRegion, MicroRegion, SubRegion
from apps.weather.services.storm_grid import EAST, NORTH, SOUTH, WEST
from apps.weather_site.services.story import Story, Wind

logger = logging.getLogger(__name__)

WIDTH = 1000.0
_COS = math.cos(math.radians((NORTH + SOUTH) / 2))
_SCALE = WIDTH / ((EAST - WEST) * _COS)
HEIGHT = round((NORTH - SOUTH) * _SCALE, 1)

# Thinning: a ring keeps a vertex only this far, in px, from the last kept.
MIN_STEP_PX = 1.5

# Dot sizes, in px: a point with snow, and one with less than 1 cm.
DOT_R = 3.4
DRY_DOT_R = 1.3

# A dot with less than this much new snow, in cm, is drawn dry.
DRY_BELOW_CM = 1.0

# Labels: rough width of a character and the line height, in px, for
# keeping labels apart; the gap between a region's top and its label.
LABEL_CHAR_PX = 7.2
LABEL_LINE_PX = 16.0
LABEL_GAP_PX = 6.0

# Margin round the drawn points when the map is cropped to them, in px.
CROP_MARGIN_PX = 24.0

# Wind arrows sit in a band this wide outside the map, on its upwind edges,
# one every WIND_ARROW_GAP_PX; an edge faces the wind when the downwind
# direction points into it by more than WIND_EDGE_FACING (a cosine).
WIND_BAND_PX = 22.0
WIND_ARROW_GAP_PX = 220.0
WIND_EDGE_FACING = 0.3


@dataclass(frozen=True)
class Band:
    """One colour band of new snow, in cm: ``low`` inclusive, ``high`` exclusive.

    ``fill`` is the band's CSS class, such as ``fill-snow-1``.
    """

    low: float
    high: float | None
    fill: str
    label: str


# The mockup's five bands. Each fill is a Tailwind class on a --color-snow-*
# token in src/css/main.css, so light and dark mode each get their own shade.
BANDS: tuple[Band, ...] = (
    Band(1, 5, "fill-snow-1", "1–5"),
    Band(5, 10, "fill-snow-2", "5–10"),
    Band(10, 20, "fill-snow-3", "10–20"),
    Band(20, 30, "fill-snow-4", "20–30"),
    Band(30, None, "fill-snow-5", "30+ cm"),
)
DRY_FILL = "fill-snow-dry"


@dataclass(frozen=True)
class Dot:
    """One grid point on the map; ``fill`` is its CSS class."""

    x: float
    y: float
    r: float
    fill: str


@dataclass(frozen=True)
class Outline:
    """One storm region's outline, its label and the leader joining them.

    ``anchor_x``/``anchor_y`` is the region's top; the label sits there or,
    when another label is in the way, higher up with a leader down to it.
    """

    path: str
    label: str
    label_x: float
    label_y: float
    anchor_x: float
    anchor_y: float

    @property
    def has_leader(self) -> bool:
        """Return whether the label was moved off its region."""
        return self.label_y < self.anchor_y - LABEL_GAP_PX - 0.5


def project(latitude: float, longitude: float) -> tuple[float, float]:
    """Return a point's ``(x, y)`` in the map's viewBox.

    Args:
        latitude: Degrees north.
        longitude: Degrees east.

    Returns:
        The point in px, origin top-left, rounded to 0.1.

    """
    x = (longitude - WEST) * _COS * _SCALE
    y = (NORTH - latitude) * _SCALE
    return round(x, 1), round(y, 1)


def fill_for(cm: float | None) -> str:
    """Return the fill for a day's new snow at a point."""
    if cm is None or cm < DRY_BELOW_CM:
        return DRY_FILL
    for band in BANDS:
        if band.high is None or cm < band.high:
            return band.fill
    return BANDS[-1].fill  # pragma: no cover - the last band is open-ended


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


def ring_path(ring: list[list[float]]) -> str:
    """Return one ring as an SVG path, thinned to ``MIN_STEP_PX``.

    Args:
        ring: ``[[lon, lat], …]``.

    Returns:
        ``"M x y L x y … Z"``, or "" for a ring too small to draw.

    """
    kept: list[tuple[float, float]] = []
    for lon, lat, *_rest in ring:
        x, y = project(lat, lon)
        if kept and math.dist(kept[-1], (x, y)) < MIN_STEP_PX:
            continue
        kept.append((x, y))
    if len(kept) < 3:
        return ""
    head, *tail = kept
    return f"M{head[0]:g} {head[1]:g}" + "".join(f"L{x:g} {y:g}" for x, y in tail) + "Z"


def geometry_path(geometry: dict[str, Any] | None) -> str:
    """Return every outer ring of a geometry as one SVG path."""
    return "".join(ring_path(ring) for ring in _rings(geometry))


_GROUND: dict[str, Any] = {"key": None, "path": ""}


def ground_path() -> str:
    """Return every micro-region's boundary as one SVG path, cached per process.

    The cache is keyed on the regions' count and newest change, so a
    region import redraws it.

    Returns:
        The path, or "" when no region has a boundary.

    """
    regions = MicroRegion.objects.exclude(boundary__isnull=True)
    key = tuple(regions.aggregate(n=Count("id"), latest=Max("updated_at")).values())
    if _GROUND["key"] != key:
        _GROUND["path"] = "".join(
            geometry_path(boundary)
            for boundary in regions.order_by("region_id").values_list(
                "boundary", flat=True
            )
        )
        _GROUND["key"] = key
    return str(_GROUND["path"])


@dataclass(frozen=True)
class Borders:
    """The map's border paths: three EAWS levels and the national borders."""

    l1: str
    l2: str
    l4: str
    national: str


_BORDERS: dict[str, Any] = {"key": None, "borders": None}


def _national_path(boundaries: Iterable[tuple[str, dict[str, Any] | None]]) -> str:
    """Return each country's merged major regions as one path.

    Args:
        boundaries: ``(country, GeoJSON geometry)`` per major region.

    Returns:
        The path; a tiny buffer closes the slivers between neighbours.

    """
    by_country: dict[str, list[Any]] = {}
    for country, geometry in boundaries:
        if not geometry:  # the query excludes these; narrows the type
            continue
        by_country.setdefault(country, []).append(shape(geometry).buffer(0.002))
    return "".join(
        geometry_path(mapping(unary_union(shapes).buffer(-0.002)))
        for _country, shapes in sorted(by_country.items())
    )


def borders() -> Borders:
    """Return the border paths, cached per process until the regions change.

    Returns:
        The paths; any level with no boundaries is "".

    """
    majors = MajorRegion.objects.exclude(boundary__isnull=True)
    subs = SubRegion.objects.exclude(boundary__isnull=True)
    key = (
        tuple(majors.aggregate(n=Count("id"), latest=Max("updated_at")).values()),
        tuple(subs.aggregate(n=Count("id"), latest=Max("updated_at")).values()),
        ground_path(),
    )
    if _BORDERS["key"] != key:
        rows = list(majors.order_by("prefix").values_list("country", "boundary"))
        _BORDERS["borders"] = Borders(
            l1="".join(geometry_path(boundary) for _c, boundary in rows),
            l2="".join(
                geometry_path(boundary)
                for boundary in subs.order_by("pk").values_list("boundary", flat=True)
            ),
            l4=key[2],
            national=_national_path(rows),
        )
        _BORDERS["key"] = key
    found: Borders = _BORDERS["borders"]
    return found


def outlines(region_ids: set[str]) -> list[Outline]:
    """Return the outline and label of each storm region.

    Args:
        region_ids: The regions' codes, from the run's storm candidates.

    Returns:
        One outline per region that has a boundary, labelled at its top.

    """
    if not region_ids:
        return []
    found: list[Outline] = []
    for region in MicroRegion.objects.filter(
        region_id__in=region_ids, boundary__isnull=False
    ).order_by("region_id"):
        path = geometry_path(region.boundary)
        if not path:
            continue
        points = [
            project(lat, lon)
            for ring in _rings(region.boundary)
            for lon, lat, *_rest in ring
        ]
        top_y = min(py for _px, py in points)
        top_x = next(px for px, py in points if py == top_y)
        found.append(Outline(path, region.name, top_x, top_y, top_x, top_y))
    return place_labels(found)


def place_labels(found: list[Outline]) -> list[Outline]:
    """Return the outlines with labels moved up until none overlap.

    Labels are placed from the highest region down. A label that would
    overlap one already placed moves up a line at a time; the template
    draws a leader from a moved label to its region.

    Args:
        found: The outlines, each labelled at its region's top.

    Returns:
        The outlines, in the same order, with their labels placed.

    """
    placed: list[tuple[float, float, float]] = []  # left, right, baseline
    moved: dict[int, Outline] = {}
    for index in sorted(range(len(found)), key=lambda i: found[i].anchor_y):
        outline = found[index]
        width = len(outline.label) * LABEL_CHAR_PX
        left = outline.anchor_x - width / 2
        y = outline.anchor_y - LABEL_GAP_PX
        while any(
            left < right and other_left < left + width and abs(y - base) < LABEL_LINE_PX
            for other_left, right, base in placed
        ):
            y -= LABEL_LINE_PX
        placed.append((left, left + width, y))
        moved[index] = Outline(
            outline.path,
            outline.label,
            round(outline.anchor_x, 1),
            round(y, 1),
            outline.anchor_x,
            outline.anchor_y,
        )
    return [moved[index] for index in range(len(found))]


def view_box(story: Story, found: list[Outline]) -> str:
    """Return the viewBox cropped to the grid points and labels, with a margin.

    Args:
        story: The run, whose points are drawn.
        found: The placed outlines, whose labels must stay in view.

    Returns:
        ``"x y width height"``; the whole box when there are no points.

    """
    xs: list[float] = []
    ys: list[float] = []
    for point in story.points.values():
        x, y = project(point.latitude, point.longitude)
        xs.append(x)
        ys.append(y)
    for outline in found:
        half = len(outline.label) * LABEL_CHAR_PX / 2
        xs += [outline.label_x - half, outline.label_x + half]
        ys.append(outline.label_y - LABEL_LINE_PX)
    if not xs:
        return f"0 0 {WIDTH:g} {HEIGHT:g}"
    left = max(0.0, min(xs) - CROP_MARGIN_PX)
    top = max(0.0, min(ys) - CROP_MARGIN_PX)
    right = min(WIDTH, max(xs) + CROP_MARGIN_PX)
    bottom = min(HEIGHT, max(ys) + CROP_MARGIN_PX)
    return f"{left:g} {top:g} {right - left:g} {bottom - top:g}"


def dots(story: Story, day: dt.date) -> list[Dot]:
    """Return every grid point's dot for one day, dry ones first.

    Args:
        story: The run.
        day: The day to colour by.

    Returns:
        The dots; snowier dots are drawn last, so on top.

    """
    snow = story.snow.get(day, {})
    drawn: list[tuple[float, Dot]] = []
    for pk, point in story.points.items():
        cm = snow.get(pk)
        x, y = project(point.latitude, point.longitude)
        wet = cm is not None and cm >= DRY_BELOW_CM
        drawn.append((cm or 0.0, Dot(x, y, DOT_R if wet else DRY_DOT_R, fill_for(cm))))
    drawn.sort(key=lambda item: item[0])
    return [dot for _cm, dot in drawn]


@dataclass(frozen=True)
class WindArrow:
    """One wind arrow outside the map: where it sits and which way it points."""

    x: float
    y: float
    rotate: float


def wind_frame(box: str, wind: Wind | None) -> tuple[str, list[WindArrow]]:
    """Return the viewBox widened for wind arrows, and the arrows.

    The arrows run along each edge the wind blows in across, in a band
    outside the map, all pointing downwind.

    Args:
        box: The map's ``"x y width height"`` viewBox.
        wind: The day's prevailing wind, or None.

    Returns:
        ``(view_box, arrows)``; with no wind, the box unchanged and no arrows.

    """
    if wind is None:
        return box, []
    left, top, width, height = (float(n) for n in box.split())
    right, bottom = left + width, top + height
    rad = math.radians(wind.downwind_deg)
    down_x, down_y = math.sin(rad), -math.cos(rad)  # SVG's y runs down
    half = WIND_BAND_PX / 2
    edges = (  # (inward normal, start, end) of each edge's arrow line
        ((0.0, 1.0), (left, top - half), (right, top - half)),
        ((-1.0, 0.0), (right + half, top), (right + half, bottom)),
        ((0.0, -1.0), (left, bottom + half), (right, bottom + half)),
        ((1.0, 0.0), (left - half, top), (left - half, bottom)),
    )
    arrows: list[WindArrow] = []
    for (in_x, in_y), (x0, y0), (x1, y1) in edges:
        if down_x * in_x + down_y * in_y <= WIND_EDGE_FACING:
            continue
        length = math.hypot(x1 - x0, y1 - y0)
        count = max(1, int(length // WIND_ARROW_GAP_PX))
        for k in range(count):
            share = (k + 0.5) / count
            arrows.append(
                WindArrow(
                    round(x0 + (x1 - x0) * share, 1),
                    round(y0 + (y1 - y0) * share, 1),
                    wind.downwind_deg,
                )
            )
    band = WIND_BAND_PX
    widened = (
        f"{left - band:g} {top - band:g} {width + 2 * band:g} {height + 2 * band:g}"
    )
    return widened, arrows
