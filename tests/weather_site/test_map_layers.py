"""
tests/weather_site/test_map_layers.py — the storm map's GeoJSON (SNOW-1655, SNOW-1665).

The snow bands, every day's dots, ring simplification, the cached
borders, the bounds of the drawn
points, the screen-space wind arrows, and the climate bands' areas and
label points. SNOW-1697: each dot says whether its day rains there.
SNOW-1698: past days' dots, only their own points.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager

import pytest

from apps.weather.services.storm_grid import EAST, NORTH, SOUTH, WEST
from apps.weather_site.services import map_layers
from apps.weather_site.services.story import Point, Story, Wind
from tests.factories import (
    MajorRegionFactory,
    MicroRegionFactory,
    SubRegionFactory,
)
from tests.weather_site.conftest import dot_features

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
    compact = map_layers.dots(_story())
    # Each position once, in the order first drawn; then rows per day.
    assert compact["points"] == [[8.6123, 46.6], [8.5, 46.5]]
    assert compact["days"]["2026-12-11"] == [
        [0, 0.0, map_layers.DRY_KEY, 0],
        [1, 35.0, "snow-5", 0],
    ]
    features = dot_features(compact)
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
    features = dot_features(map_layers.dots(story))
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
    features = dot_features(map_layers.dots(story))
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


def test_a_point_only_a_past_day_draws_gets_a_position() -> None:
    """SNOW-1711: the positions are every point any shown day draws, once."""
    before = DAY - dt.timedelta(days=1)
    story = _story()
    story.past = [before]
    story.past_points = {before: {3: Point(46.7, 8.7, 2250.0, "CH")}}
    story.snow[before] = {3: 12.0}
    compact = map_layers.dots(story)
    assert [8.7, 46.7] in compact["points"]
    assert len(compact["points"]) == 3
    (row,) = compact["days"][before.isoformat()]
    assert compact["points"][row[0]] == [8.7, 46.7]


def test_no_points_no_dots() -> None:
    """A run with no points draws nothing."""
    assert dot_features(map_layers.dots(_story(points={}))) == []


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
    """The borders come from the regions."""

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

    def test_a_new_process_reads_the_shared_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A worker that has not built the layers reads them and builds nothing.

        Building the climate bands took about 3 s on the web instance, paid by
        every new worker after a deploy before the page's HTML went out.
        """
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        borders = map_layers.borders()
        bands = map_layers.climate_bands()
        monkeypatch.setattr(map_layers, "_LOCAL", {})

        def refuse(*args: object) -> None:
            """Fail: the layers should come from the shared cache."""
            raise AssertionError("built again")

        monkeypatch.setattr(map_layers, "_climate_band_features", refuse)
        monkeypatch.setattr(map_layers, "_line_features", refuse)
        assert map_layers.borders() == borders
        assert map_layers.climate_bands() == bands

    def test_the_shared_cache_follows_the_regions(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A regions change builds the layers afresh in every process."""
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        map_layers.borders()
        MicroRegionFactory.create(region_id="CH-1112", boundary=RIGHT)
        monkeypatch.setattr(map_layers, "_LOCAL", {})
        assert len(map_layers.borders()["features"]) == 2

    def test_a_request_that_waited_builds_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """One thread builds a layer while the others wait for it (SNOW-1790)."""
        MicroRegionFactory.create(region_id="CH-1111", boundary=SQUARE)
        monkeypatch.setattr(map_layers, "_LOCAL", {})
        built = {"type": "FeatureCollection", "features": []}

        @contextmanager
        def held_by_another() -> Iterator[None]:
            """Free the lock only once the other request's layer is there."""
            map_layers._LOCAL["borders"] = (map_layers._regions_key(), built)
            yield

        monkeypatch.setattr(map_layers, "_LOCAL_LOCK", held_by_another())
        assert map_layers.borders() is built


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


def test_winds_that_cancel_draw_no_arrows() -> None:
    """A mean the points mostly do not share draws no arrows (Mon 21 Dec 2026)."""
    unsteady = Wind(142.0, 7.0, steadiness=map_layers.WIND_STEADY_MIN - 0.01)
    assert map_layers.wind_arrows(unsteady) == []
    steady = Wind(142.0, 7.0, steadiness=map_layers.WIND_STEADY_MIN)
    assert map_layers.wind_arrows(steady)


def test_the_band_scale_is_band_fors_thresholds() -> None:
    """The timeline's script reads the same thresholds band_for does."""
    scale = map_layers.band_scale()
    assert scale["dry_below"] == map_layers.DRY_BELOW_CM
    assert scale["dry"] == "snow-dry"
    assert [band["key"] for band in scale["bands"]] == [b.key for b in map_layers.BANDS]
    assert [band["high"] for band in scale["bands"]] == [5, 10, 20, 30, None]
