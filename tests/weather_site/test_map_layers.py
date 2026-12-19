"""
tests/weather_site/test_map_layers.py — the storm map's GeoJSON (SNOW-1655, SNOW-1665).

The snow bands, every day's dots, ring simplification, the cached
borders, the storm outlines and their labels, the bounds of the drawn
points, the screen-space wind arrows, the fronts' lines and each
day's summary of them (SNOW-1676, Beta), and the climate bands' areas and
label points. SNOW-1697: each dot says whether its day rains there.
SNOW-1698: past days' dots, only their own points; a past run's fronts
only on their own day.
"""

from __future__ import annotations

import datetime as dt
import math

import pytest

from apps.weather.models import Front
from apps.weather.services.storm_grid import EAST, NORTH, SOUTH, WEST
from apps.weather_site.services import map_layers
from apps.weather_site.services.story import Point, Story, Wind
from tests.factories import (
    FrontFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    SubRegionFactory,
)

DAY = dt.date(2026, 12, 11)
NEXT = dt.date(2026, 12, 12)

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[8.0, 46.0], [9.0, 46.0], [9.0, 47.0], [8.0, 47.0], [8.0, 46.0]]],
}
RIGHT = {
    "type": "Polygon",
    "coordinates": [
        [[9.0, 46.0], [10.0, 46.0], [10.0, 47.0], [9.0, 47.0], [9.0, 46.0]]
    ],
}


TWO_POINTS = {
    1: Point(46.5, 8.5, 2250.0, "CH"),
    2: Point(46.6, 8.61234, 2250.0, "CH"),
}


def _story(points: dict[int, Point] | None = None) -> Story:
    """Return a two-day story, on two points unless ``points`` are given."""
    return Story(
        run=DAY,
        runs=[DAY],
        days=[DAY, NEXT],
        points=TWO_POINTS if points is None else points,
        snow={DAY: {1: 35.0}, NEXT: {2: 7.0}},
        bands=[],
    )


@pytest.mark.parametrize(
    ("cm", "band"),
    [
        (None, map_layers.DRY_KEY),
        (0.5, map_layers.DRY_KEY),
        (1.0, "snow-1"),
        (7.0, "snow-2"),
        (12.0, "snow-3"),
        (25.0, "snow-4"),
        (80.0, "snow-5"),
    ],
)
def test_bands(cm: float | None, band: str) -> None:
    """Each band's token, and dry under 1 cm."""
    assert map_layers.band_for(cm) == band


def test_band_keys_are_their_fill_tokens() -> None:
    """The key's fill class and the map's token name the same colour."""
    assert [band.key for band in map_layers.BANDS] == [f"snow-{n}" for n in range(1, 6)]
    assert map_layers.DRY_FILL == f"fill-{map_layers.DRY_KEY}"


def test_dots_are_one_point_per_grid_point_and_day() -> None:
    """Each day gets every point, as a GeoJSON Point with its day and band."""
    collection = map_layers.dots(_story())
    assert collection["type"] == "FeatureCollection"
    features = collection["features"]
    assert len(features) == 4
    assert {f["properties"]["day"] for f in features} == {"2026-12-11", "2026-12-12"}
    friday = [f for f in features if f["properties"]["day"] == "2026-12-11"]
    assert [f["properties"]["band"] for f in friday] == [map_layers.DRY_KEY, "snow-5"]
    assert friday[1]["geometry"] == {"type": "Point", "coordinates": [8.5, 46.5]}
    assert friday[1]["properties"]["cm"] == 35.0
    assert friday[0]["properties"]["cm"] == 0.0
    saturday = [f for f in features if f["properties"]["day"] == "2026-12-12"]
    assert [f["properties"]["band"] for f in saturday] == [map_layers.DRY_KEY, "snow-2"]
    assert saturday[1]["geometry"]["coordinates"] == [8.6123, 46.6]


def test_dots_carry_rain() -> None:
    """A dot's ``rain`` is whether its day rains at its point, snow or not."""
    story = _story()
    story.rain = {DAY: {1, 2}}
    features = map_layers.dots(story)["features"]
    rain = {
        (f["properties"]["day"], f["geometry"]["coordinates"][0]): f["properties"][
            "rain"
        ]
        for f in features
    }
    assert rain == {
        ("2026-12-11", 8.5): True,
        ("2026-12-11", 8.6123): True,
        ("2026-12-12", 8.5): False,
        ("2026-12-12", 8.6123): False,
    }


def test_dots_include_past_days_with_only_their_own_points() -> None:
    """SNOW-1698: a past day draws its own points; a missing one has no dot."""
    before = DAY - dt.timedelta(days=1)
    story = _story()
    story.past = [before]
    story.past_points = {before: {1: TWO_POINTS[1], 3: Point(46.7, 8.7, 2250.0, "CH")}}
    story.snow[before] = {3: 12.0}
    features = map_layers.dots(story)["features"]
    drawn = [
        (f["properties"]["day"], f["geometry"]["coordinates"][0]) for f in features
    ]
    assert drawn[:2] == [("2026-12-10", 8.5), ("2026-12-10", 8.7)]
    assert [f["properties"]["band"] for f in features[:2]] == [
        map_layers.DRY_KEY,
        "snow-3",
    ]
    # Point 2 has no record yesterday: no dot. Point 3 is not the run's.
    assert len(features) == 2 + 4
    assert ("2026-12-11", 8.7) not in drawn


def test_no_points_no_dots() -> None:
    """A run with no points draws nothing."""
    assert map_layers.dots(_story(points={}))["features"] == []


def test_simplify_ring_drops_near_vertices_and_specks() -> None:
    """Vertices within the tolerance go; a ring too small to draw is empty."""
    ring = [[8.0, 46.0], [8.5, 46.00001], [9.0, 46.0], [9.0, 47.0], [8.0, 46.0]]
    assert map_layers.simplify_ring(ring) == [
        [8.0, 46.0],
        [9.0, 46.0],
        [9.0, 47.0],
        [8.0, 46.0],
    ]
    assert map_layers.simplify_ring([[8.0, 46.0], [8.00001, 46.0]]) == []
    speck = [[8.0, 46.0], [8.0001, 46.0], [8.0001, 46.0001], [8.0, 46.0]]
    assert map_layers.simplify_ring(speck) == []


def test_outline_geometry_reads_multipolygons() -> None:
    """Each polygon's outer ring is a line; no geometry draws nothing."""
    multi = {"type": "MultiPolygon", "coordinates": [SQUARE["coordinates"]] * 2}
    geometry = map_layers.outline_geometry(multi)
    assert geometry is not None
    assert geometry["type"] == "MultiLineString"
    assert len(geometry["coordinates"]) == 2
    assert map_layers.outline_geometry(None) is None


def test_bounds_cover_every_drawn_point() -> None:
    """The box runs from the south-west point to the north-east one."""
    story = _story(
        points={
            1: Point(46.0, 8.0, 2250.0, "CH"),
            2: Point(47.0, 10.0, 2250.0, "AT"),
            3: Point(46.5, 9.0, 2250.0, "CH"),
        }
    )
    (west, south), (east, north) = map_layers.bounds(story)
    for point in story.points.values():
        assert west <= point.longitude <= east
        assert south <= point.latitude <= north
    assert (west, south, east, north) == (8.0, 46.0, 10.0, 47.0)


def test_bounds_with_no_points_are_the_grid() -> None:
    """Without points the map frames the storm grid's box."""
    assert map_layers.bounds(_story(points={})) == [[WEST, SOUTH], [EAST, NORTH]]


@pytest.mark.django_db
class TestRegions:
    """The borders and the storm outlines come from the regions."""

    def test_borders_are_the_micro_regions(self) -> None:
        """Only the L4 regions with a boundary are drawn, as line features."""
        MajorRegionFactory.create(prefix="CH-1", country="CH", boundary=SQUARE)
        SubRegionFactory.create(prefix="CH-11", boundary=RIGHT)
        MicroRegionFactory.create(boundary=SQUARE)
        MicroRegionFactory.create(boundary=None)
        found = map_layers.borders()
        assert found["type"] == "FeatureCollection"
        assert len(found["features"]) == 1
        assert found["features"][0]["geometry"]["type"] == "MultiLineString"

    def test_borders_are_cached_until_regions_change(self) -> None:
        """A second call reuses the collections; a new region redraws them."""
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        first = map_layers.borders()
        assert map_layers.borders() is first
        MicroRegionFactory.create(boundary=SQUARE)
        again = map_layers.borders()
        assert again is not first
        assert len(again["features"]) == 2

    def test_outlines_only_for_the_storms_regions(self) -> None:
        """Only the named regions are outlined, with a label at the top, on each storm day."""
        MicroRegionFactory.create(region_id="CH-4115", name="Obergoms", boundary=SQUARE)
        MicroRegionFactory.create(
            region_id="CH-9999", name="Elsewhere", boundary=SQUARE
        )
        MicroRegionFactory.create(region_id="CH-1111", name="No shape", boundary=None)
        friday, saturday = dt.date(2026, 12, 11), dt.date(2026, 12, 12)
        features = map_layers.outlines(
            {"CH-4115": {saturday, friday}, "CH-1111": {friday}}
        )["features"]
        assert len(features) == 4  # an outline and a label per storm day
        outline, label = features[:2]
        assert outline["properties"] == {
            "name": "Obergoms",
            "day": "2026-12-11",
            "kind": "outline",
        }
        assert outline["geometry"]["type"] == "MultiLineString"
        assert label["properties"] == {
            "name": "Obergoms",
            "day": "2026-12-11",
            "kind": "label",
        }
        assert label["geometry"]["type"] == "Point"
        assert label["geometry"]["coordinates"][1] == 47.0  # its northern edge
        assert features[2]["properties"]["day"] == "2026-12-12"
        assert map_layers.outlines({}) == {
            "type": "FeatureCollection",
            "features": [],
        }


# A strip south of SQUARE, sharing its southern edge.
BELOW = {
    "type": "Polygon",
    "coordinates": [[[8.0, 45.5], [9.0, 45.5], [9.0, 46.0], [8.0, 46.0], [8.0, 45.5]]],
}
# Corsica: outside the storm grid's box.
CORSICA = {
    "type": "Polygon",
    "coordinates": [[[8.8, 42.0], [9.3, 42.0], [9.3, 42.5], [8.8, 42.5], [8.8, 42.0]]],
}


def _kinds(features: list[dict], kind: str) -> list[dict]:
    """Return the features of one ``kind``."""
    return [f for f in features if f["properties"]["kind"] == kind]


@pytest.mark.django_db
class TestClimateBands:
    """The climate bands: one area and one label point per band."""

    def test_each_band_is_the_union_of_its_regions(self) -> None:
        """Two touching northern regions make one polygon; each band has a label."""
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        MicroRegionFactory.create(region_id="CH-2111", boundary=BELOW)
        MicroRegionFactory.create(region_id="CH-4115", boundary=RIGHT)
        features = map_layers.climate_bands()["features"]
        areas = _kinds(features, "area")
        assert [a["properties"] for a in areas] == [
            {"band": "north", "name": "Northern Alps", "kind": "area"},
            {"band": "inner", "name": "Inner Alps", "kind": "area"},
        ]
        north = areas[0]["geometry"]
        assert north["type"] == "MultiPolygon"
        assert len(north["coordinates"]) == 1  # one part, the seam gone
        (exterior,) = north["coordinates"][0]
        lats = [lat for _lon, lat in exterior]
        assert (min(lats), max(lats)) == (45.5, 47.0)
        labels = _kinds(features, "label")
        assert [label["properties"]["name"] for label in labels] == [
            "Northern Alps",
            "Inner Alps",
        ]
        lon, lat = labels[1]["geometry"]["coordinates"]
        assert 9.0 < lon < 10.0 and 46.0 < lat < 47.0  # inside its band

    def test_regions_outside_the_grid_and_unknown_codes_are_left_out(self) -> None:
        """Corsica has a band but is off the grid; an unknown code has none."""
        MicroRegionFactory.create(region_id="FR-40", boundary=CORSICA)
        MicroRegionFactory.create(region_id="XX-01", boundary=SQUARE)
        MicroRegionFactory.create(region_id="CH-6111", boundary=None)
        assert map_layers.climate_bands() == {
            "type": "FeatureCollection",
            "features": [],
        }

    def test_an_invalid_boundary_is_repaired(self) -> None:
        """A self-touching ring is mended rather than dropped."""
        bowtie = {
            "type": "Polygon",
            "coordinates": [
                [[8.0, 46.0], [9.0, 47.0], [9.0, 46.0], [8.0, 47.0], [8.0, 46.0]]
            ],
        }
        MicroRegionFactory.create(region_id="CH-6111", boundary=bowtie)
        areas = _kinds(map_layers.climate_bands()["features"], "area")
        assert [a["properties"]["band"] for a in areas] == ["south"]

    def test_a_boundary_that_is_not_geojson_is_skipped(self) -> None:
        """A boundary shapely cannot read is logged and left out."""
        MicroRegionFactory.create(region_id="CH-6111", boundary={"type": "Nonsense"})
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        areas = _kinds(map_layers.climate_bands()["features"], "area")
        assert [a["properties"]["band"] for a in areas] == ["north"]

    def test_seams_and_specks_are_dropped(self) -> None:
        """A sliver hole and a speck of a part are not drawn."""
        with_hole = {
            "type": "Polygon",
            "coordinates": [
                [[8.0, 46.0], [9.0, 46.0], [9.0, 47.0], [8.0, 47.0], [8.0, 46.0]],
                [[8.5, 46.5], [8.52, 46.5], [8.52, 46.52], [8.5, 46.52], [8.5, 46.5]],
            ],
        }
        speck = {
            "type": "Polygon",
            "coordinates": [
                [
                    [10.0, 46.0],
                    [10.01, 46.0],
                    [10.01, 46.01],
                    [10.0, 46.01],
                    [10.0, 46.0],
                ]
            ],
        }
        MicroRegionFactory.create(region_id="CH-1111", boundary=with_hole)
        MicroRegionFactory.create(region_id="CH-1112", boundary=speck)
        (north,) = _kinds(map_layers.climate_bands()["features"], "area")
        assert len(north["geometry"]["coordinates"]) == 1  # no speck
        assert len(north["geometry"]["coordinates"][0]) == 1  # no hole

    def test_cached_until_regions_change(self) -> None:
        """A second call reuses the collection; a new region rebuilds it."""
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        first = map_layers.climate_bands()
        assert map_layers.climate_bands() is first
        MicroRegionFactory.create(region_id="CH-4115", boundary=RIGHT)
        again = map_layers.climate_bands()
        assert again is not first
        assert len(_kinds(again["features"], "area")) == 2

    def test_the_key_names_each_band_with_its_token(self) -> None:
        """The key lists the bands in order, each fill and stroke on its token."""
        assert [(k.band, k.name, k.fill, k.stroke) for k in map_layers.CLIMATE_KEY] == [
            ("north", "Northern Alps", "fill-climate-north", "stroke-climate-north"),
            ("inner", "Inner Alps", "fill-climate-inner", "stroke-climate-inner"),
            ("south", "Southern Alps", "fill-climate-south", "stroke-climate-south"),
        ]


def test_no_wind_no_arrows() -> None:
    """No wind: no arrows."""
    assert map_layers.wind_arrows(None) == []


def test_wind_arrows_line_the_upwind_edges() -> None:
    """A north-west wind fills the top and left edges, pointing south-east."""
    arrows = map_layers.wind_arrows(Wind(direction_deg=315.0, speed_kmh=60.0))
    inset = map_layers.WIND_INSET_PX
    top = [a for a in arrows if a.y == "0%"]
    left = [a for a in arrows if a.x == "0%"]
    assert [a.x for a in top] == ["12.5%", "37.5%", "62.5%", "87.5%"]
    assert all((a.dx, a.dy) == (0.0, inset) for a in top)
    assert [a.y for a in left] == ["25%", "75%"]
    assert all((a.dx, a.dy) == (inset, 0.0) for a in left)
    assert len(arrows) == 6
    assert {a.rotate for a in arrows} == {135.0}


def test_a_due_east_wind_lines_only_the_right_edge() -> None:
    """Edges the wind runs along get no arrows; the inset points inward."""
    arrows = map_layers.wind_arrows(Wind(90.0, 50.0))
    assert arrows and all(a.x == "100%" for a in arrows)
    assert all(a.dx == -map_layers.WIND_INSET_PX for a in arrows)
    south = map_layers.wind_arrows(Wind(180.0, 50.0))
    assert south and all(a.y == "100%" and a.dy < 0 for a in south)


def _front(hour: int, *, day: dt.date = DAY, **fields: object) -> Front:
    """Return an unsaved front snapshot ending at ``hour`` UTC on ``day``."""
    valid_to = dt.datetime.combine(day, dt.time(hour), tzinfo=dt.UTC)
    fields.setdefault("forecast_on", DAY)
    return FrontFactory.build(valid_to=valid_to, **fields)


def test_a_front_line_runs_across_its_motion_on_the_leading_edge() -> None:
    """Moving east: binned by latitude, each bin its easternmost point, left to right."""
    points = [[46.0, 8.0], [46.0, 8.4], [46.5, 8.2], [46.5, 7.9], [47.0, 8.1]]
    assert map_layers.front_line(points, 90.0) == [
        [8.1, 47.0],
        [8.2, 46.5],
        [8.4, 46.0],
    ]


def test_a_front_moving_north_keeps_its_northern_edge_west_to_east() -> None:
    """Moving north: bins run west to east, each its northernmost point."""
    points = [[46.0, 8.0], [46.3, 8.05], [46.1, 9.1], [45.8, 9.12]]
    assert map_layers.front_line(points, 0.0) == [[8.05, 46.3], [9.1, 46.1]]


def test_a_front_with_no_direction_runs_west_to_east_through_each_bin() -> None:
    """No direction: bins by longitude, each the mean of its points."""
    points = [[46.0, 9.0], [46.0, 8.0], [46.4, 8.1]]
    assert map_layers.front_line(points, None) == [[8.05, 46.2], [9.0, 46.0]]


def test_a_front_line_needs_points() -> None:
    """No points, no line."""
    assert map_layers.front_line([], 90.0) == []


def test_fronts_are_lines_on_their_utc_day_latest_strongest() -> None:
    """Each shown day's snapshots, opacity rising to 1; other days left out."""
    across = [[46.0, 8.0], [46.5, 8.0], [47.0, 8.0]]
    rows = [
        _front(18, points=across, mean_direction_deg=90.0),
        _front(6, kind=Front.Kind.WARM, points=across, mean_direction_deg=90.0),
        _front(12, points=across, mean_direction_deg=90.0),
        _front(6, day=NEXT, points=across, mean_direction_deg=90.0),
        _front(12, day=NEXT + dt.timedelta(days=1), points=across),
    ]
    collection = map_layers.fronts(rows, [DAY, NEXT])
    found = [
        (f["properties"]["day"], f["properties"]["hour"], f["properties"]["kind"])
        for f in collection["features"]
    ]
    assert found == [
        ("2026-12-11", "06:00", "warm"),
        ("2026-12-11", "12:00", "cold"),
        ("2026-12-11", "18:00", "cold"),
        ("2026-12-12", "06:00", "cold"),
    ]
    props = [f["properties"] for f in collection["features"]]
    assert [p["order"] for p in props] == [0, 1, 2, 0]
    assert [p["opacity"] for p in props] == [0.35, 0.68, 1.0, 1.0]
    first = collection["features"][0]["geometry"]
    assert first == {
        "type": "LineString",
        "coordinates": [[8.0, 47.0], [8.0, 46.5], [8.0, 46.0]],
    }


def test_each_front_carries_its_full_utc_time_across_midnight() -> None:
    """``at`` is valid_to in full UTC, the day and hour staying as they were."""
    across = [[46.0, 8.0], [46.5, 9.0]]
    late = dt.datetime(2026, 12, 11, 23, 30, tzinfo=dt.timezone(dt.timedelta(hours=1)))
    rows = [
        _front(18, points=across),
        FrontFactory.build(forecast_on=DAY, valid_to=late, points=across),
        _front(0, day=NEXT, points=across),
    ]
    props = [f["properties"] for f in map_layers.fronts(rows, [DAY, NEXT])["features"]]
    assert [(p["day"], p["hour"], p["at"]) for p in props] == [
        ("2026-12-11", "18:00", "2026-12-11T18:00:00+00:00"),
        ("2026-12-11", "22:30", "2026-12-11T22:30:00+00:00"),
        ("2026-12-12", "00:00", "2026-12-12T00:00:00+00:00"),
    ]


def test_a_front_is_oriented_only_with_a_direction() -> None:
    """``oriented`` is false with no direction, true with one, 0° included."""
    across = [[46.0, 8.0], [46.5, 9.0], [47.0, 8.5]]
    rows = [
        _front(6, points=across, mean_direction_deg=None),
        _front(12, points=across, mean_direction_deg=0.0),
        _front(18, points=across, mean_direction_deg=135.0),
    ]
    props = [f["properties"] for f in map_layers.fronts(rows, [DAY])["features"]]
    assert [p["oriented"] for p in props] == [False, True, True]


@pytest.mark.parametrize("towards", [0.0, 90.0, 225.0, 300.0])
def test_a_fronts_motion_lies_left_of_its_line(towards: float) -> None:
    """The line's direction crossed with the motion is positive (SNOW-1696)."""
    points = [
        [46.0 + 0.1 * row, 8.0 + 0.1 * column]
        for row in range(8)
        for column in range(8)
    ]
    line = map_layers.front_line(points, towards)
    assert len(line) >= 3
    scale = math.cos(math.radians(46.35))
    motion = (math.sin(math.radians(towards)), math.cos(math.radians(towards)))
    first, last = line[0], line[-1]
    dx = (last[0] - first[0]) * scale
    dy = last[1] - first[1]
    assert dx * motion[1] - dy * motion[0] > 0


def test_the_band_scale_is_band_fors_thresholds() -> None:
    """The timeline's script reads the same thresholds band_for does."""
    scale = map_layers.band_scale()
    assert scale["dry_below"] == map_layers.DRY_BELOW_CM
    assert scale["dry"] == "snow-dry"
    assert [band["key"] for band in scale["bands"]] == [b.key for b in map_layers.BANDS]
    assert [band["high"] for band in scale["bands"]] == [5, 10, 20, 30, None]


def test_a_front_with_no_length_is_left_out() -> None:
    """Every point in one bin along its motion: one position, no line."""
    rows = [_front(6, points=[[46.0, 8.0], [46.0, 8.1]], mean_direction_deg=90.0)]
    assert map_layers.fronts(rows, [DAY]) == {
        "type": "FeatureCollection",
        "features": [],
    }
    assert map_layers.front_days(rows, [DAY]) == {}


def test_no_fronts_an_empty_collection() -> None:
    """No front, no features and no day summaries."""
    assert map_layers.fronts([], [DAY])["features"] == []
    assert map_layers.front_days([], [DAY]) == {}


def test_front_days_sum_each_kind_up_per_day() -> None:
    """Cold before warm, hours in order, the mean way they move; days with none absent."""
    across = [[46.0, 8.0], [46.5, 9.0]]
    rows = [
        _front(12, mean_direction_deg=100.0, points=across),
        _front(6, mean_direction_deg=120.0, points=across),
        _front(18, kind=Front.Kind.WARM, mean_direction_deg=None, points=across),
        _front(6, day=NEXT + dt.timedelta(days=1), points=across),
    ]
    found = map_layers.front_days(rows, [DAY, NEXT])
    assert list(found) == [DAY]
    cold, warm = found[DAY]
    assert (cold.kind, cold.hours) == ("cold", ("06:00", "12:00"))
    assert cold.towards_deg == pytest.approx(110.0)
    assert warm == map_layers.FrontSummary("warm", None, ("18:00",))


def test_opposite_bearings_have_no_mean() -> None:
    """Snapshots moving opposite ways cancel: no direction."""
    assert map_layers._mean_bearing([90.0, 270.0]) is None


def test_a_past_runs_fronts_only_on_their_own_day() -> None:
    """SNOW-1698: the run keeps every front; a past run only its own day's."""
    before = DAY - dt.timedelta(days=1)
    across = [[46.0, 8.0], [46.5, 8.0], [47.0, 8.0]]
    run_front = _front(6, points=across)
    own = _front(12, day=before, forecast_on=before, points=across)
    later = _front(12, day=DAY, forecast_on=before, points=across)
    kept = map_layers.own_day_fronts([run_front, own, later], DAY)
    assert kept == [run_front, own]
    drawn = map_layers.fronts(kept, [before, DAY, NEXT])["features"]
    assert [(f["properties"]["day"], f["properties"]["hour"]) for f in drawn] == [
        ("2026-12-10", "12:00"),
        ("2026-12-11", "06:00"),
    ]
