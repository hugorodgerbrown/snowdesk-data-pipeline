"""
tests/weather_site/test_map_svg.py — the storm map's geometry (SNOW-1655).

The projection, the snow bands, ring thinning, the cached ground and
the storm outlines.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.weather.services.storm_grid import EAST, NORTH, SOUTH, WEST
from apps.weather_site.services import map_svg
from apps.weather_site.services.story import Point, Story
from tests.factories import MicroRegionFactory

DAY = dt.date(2026, 12, 11)

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[8.0, 46.0], [9.0, 46.0], [9.0, 47.0], [8.0, 47.0], [8.0, 46.0]]],
}


def test_the_box_fills_the_view() -> None:
    """The grid's corners land on the viewBox's corners."""
    assert map_svg.project(NORTH, WEST) == (0.0, 0.0)
    x, y = map_svg.project(SOUTH, EAST)
    assert x == pytest.approx(map_svg.WIDTH, abs=0.1)
    assert y == pytest.approx(map_svg.HEIGHT, abs=0.1)


@pytest.mark.parametrize(
    ("cm", "fill"),
    [
        (None, map_svg.DRY_FILL),
        (0.5, map_svg.DRY_FILL),
        (1.0, "#dbeafe"),
        (7.0, "#93c5fd"),
        (12.0, "#3b82f6"),
        (25.0, "#1d4ed8"),
        (80.0, "#7c3aed"),
    ],
)
def test_bands(cm: float | None, fill: str) -> None:
    """Each band's colour, and dry under 1 cm."""
    assert map_svg.fill_for(cm) == fill


def test_ring_path_thins_and_closes() -> None:
    """Near-duplicate vertices are dropped; a speck is not drawn."""
    path = map_svg.ring_path([[8.0, 46.0], [8.00001, 46.0], [9.0, 46.0], [9.0, 47.0]])
    assert path.startswith("M") and path.endswith("Z")
    assert path.count("L") == 2
    assert map_svg.ring_path([[8.0, 46.0], [8.00001, 46.0]]) == ""


def test_geometry_path_reads_multipolygons() -> None:
    """Each polygon's outer ring is drawn; empty geometry draws nothing."""
    multi = {"type": "MultiPolygon", "coordinates": [SQUARE["coordinates"]] * 2}
    assert map_svg.geometry_path(multi).count("M") == 2
    assert map_svg.geometry_path(None) == ""


def test_dots_colour_by_the_day_and_draw_snow_on_top() -> None:
    """Each point gets its day's colour; dry dots are smaller and first."""
    story = Story(
        run=DAY,
        runs=[DAY],
        days=[DAY],
        points={1: Point(46.5, 8.5, 2250.0, "CH"), 2: Point(46.6, 8.6, 2250.0, "CH")},
        snow={DAY: {1: 35.0}},
        countries=[],
    )
    first, second = map_svg.dots(story, DAY)
    assert (first.fill, first.r) == (map_svg.DRY_FILL, map_svg.DRY_DOT_R)
    assert (second.fill, second.r) == ("#7c3aed", map_svg.DOT_R)


@pytest.mark.django_db
class TestRegions:
    """The ground and the storm outlines come from the regions."""

    def test_ground_is_cached_until_regions_change(self) -> None:
        """A second call reuses the path; a new region redraws it."""
        MicroRegionFactory.create(boundary=SQUARE)
        first = map_svg.ground_path()
        assert first.count("M") == 1
        assert map_svg.ground_path() is first
        MicroRegionFactory.create(boundary=SQUARE)
        assert map_svg.ground_path().count("M") == 2

    def test_outlines_only_for_the_storms_regions(self) -> None:
        """Only the named regions are outlined, labelled at their top."""
        MicroRegionFactory.create(region_id="CH-4115", name="Obergoms", boundary=SQUARE)
        MicroRegionFactory.create(
            region_id="CH-9999", name="Elsewhere", boundary=SQUARE
        )
        MicroRegionFactory.create(region_id="CH-1111", name="No shape", boundary=None)
        [outline] = map_svg.outlines({"CH-4115", "CH-1111"})
        assert outline.label == "Obergoms"
        _x, top = map_svg.project(47.0, 8.0)
        assert outline.anchor_y == top
        assert outline.label_y == pytest.approx(top - map_svg.LABEL_GAP_PX)
        assert outline.has_leader is False
        assert map_svg.outlines(set()) == []


def _outline(label: str, x: float, y: float) -> map_svg.Outline:
    """Return an outline labelled at its anchor."""
    return map_svg.Outline("M0 0Z", label, x, y, x, y)


def test_labels_in_each_others_way_move_up_with_a_leader() -> None:
    """Two labels at the same spot: the lower one moves clear above."""
    high, low = map_svg.place_labels(
        [_outline("Engelberg", 300, 200), _outline("Ybrig", 305, 204)]
    )
    assert high.has_leader is False
    assert low.label_y <= high.label_y - map_svg.LABEL_LINE_PX
    assert low.has_leader is True


def test_labels_apart_stay_put() -> None:
    """Labels far apart are not moved."""
    one, two = map_svg.place_labels([_outline("A", 100, 200), _outline("B", 600, 200)])
    assert (one.has_leader, two.has_leader) == (False, False)


def test_view_box_crops_to_the_points() -> None:
    """The map is cropped to its points plus a margin; no points, whole box."""
    empty = Story(run=DAY, runs=[], days=[], points={}, snow={}, countries=[])
    assert map_svg.view_box(empty, []) == (f"0 0 {map_svg.WIDTH:g} {map_svg.HEIGHT:g}")
    story = Story(
        run=DAY,
        runs=[DAY],
        days=[DAY],
        points={1: Point(46.0, 8.0, 2250.0, "CH"), 2: Point(47.0, 10.0, 2250.0, "AT")},
        snow={},
        countries=[],
    )
    left, top, width, height = (float(v) for v in map_svg.view_box(story, []).split())
    x1, y1 = map_svg.project(47.0, 8.0)
    x2, y2 = map_svg.project(46.0, 10.0)
    margin = map_svg.CROP_MARGIN_PX
    assert (left, top) == pytest.approx((x1 - margin, y1 - margin), abs=0.11)
    assert (left + width, top + height) == pytest.approx(
        (x2 + margin, y2 + margin), abs=0.11
    )
