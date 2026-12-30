"""
tests/public/test_scan.py — the sticker's scan page builders (SNOW-1773).

Covers ``apps/public/scan.py``: the day shown (tomorrow once its bulletin is
out), the danger line, the snow card from ``SCAN_SNOW_MIN_CM`` at the top
point and the weather card below it, the map link, and the nearest place
for a phone's position (a resort within ``SCAN_NEAR_KM``, else the region,
else nothing).
"""

from __future__ import annotations

import datetime
from types import SimpleNamespace
from typing import Any

import pytest
from django.utils import timezone

from apps.bulletins.models import RegionDayRating
from apps.public.scan import (
    SCAN_NEAR_KM,
    SCAN_SNOW_MIN_CM,
    ScanBody,
    _danger_line,
    _first_sentence,
    _map_point,
    _stated_snow_cm,
    build_region_scan,
    build_resort_scan,
    nearest_resort,
    nearest_scan_place,
    shown_day,
)
from apps.regions.models import MicroRegion, Resort
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
    following_days,
)

pytestmark = pytest.mark.django_db

# A square round Verbier: 7.0–7.5 E, 46.0–46.5 N.
SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


def _render_model(comment: str) -> dict[str, Any]:
    """Return a render model whose first problem says ``comment``."""
    return {
        "version": 1,
        "traits": [
            {"problems": [{"problem_type": "wind_slab", "comment_html": comment}]}
        ],
        "prose": {},
    }


def _rate(
    region: MicroRegion, day: datetime.date, comment: str = "Wind slabs."
) -> None:
    """Give a region a Moderate bulletin for one day."""
    RegionDayRatingFactory.create(
        region=region,
        date=day,
        max_rating=RegionDayRating.Rating.MODERATE,
        source_bulletin=BulletinFactory.create(render_model=_render_model(comment)),
    )


def _resort(top_snow: list[float], *, day: datetime.date | None = None) -> Resort:
    """Return Verbier with a Base and a Top point and a week from ``day``.

    Args:
        top_snow: The Top point's snow for the six days after ``day``; the
            day itself has none.
        day: The week's first day; today when omitted.

    """
    day = day or timezone.localdate()
    region = MicroRegionFactory.create(name="Martigny-Verbier", boundary=SQUARE)
    resort = ResortFactory.create(
        name="Verbier", region=region, latitude=46.1, longitude=7.23
    )
    for role, height, snow in (("BASE", 1500.0, [0.0] * 6), ("TOP", 3292.0, top_snow)):
        location = LocationFactory.create(elevation_m=height, name=f"{role} point")
        ResortLocationFactory.create(
            resort=resort, location=location, role=role, is_primary=role == "BASE"
        )
        WeatherFactory.create(
            location=location,
            observed_on=day,
            snowfall_sum=0.0,
            temperature_2m_max=3.0,
            temperature_2m_min=-1.0,
            wind_speed_10m_max=19.6,
            wind_direction_10m_dominant=225.0,
            freezing_level_height=2900.0,
        )
        following_days(location, day, [0] * 6, snow=snow)
    return resort


class TestShownDay:
    """Tomorrow once its bulletin is out, today until then."""

    def test_today_before_the_release(self) -> None:
        """No rated bulletin for tomorrow: today."""
        region = MicroRegionFactory.create()
        today = timezone.localdate()
        _rate(region, today)

        assert shown_day(region, today) == today

    def test_tomorrow_after_the_release(self) -> None:
        """A rated bulletin for tomorrow: tomorrow."""
        region = MicroRegionFactory.create()
        today = timezone.localdate()
        _rate(region, today + datetime.timedelta(days=1))

        assert shown_day(region, today) == today + datetime.timedelta(days=1)


class TestBuildResortScan:
    """One resort's body."""

    def test_danger_and_eyebrow(self) -> None:
        """The region's level and the bulletin's first problem, under "Today"."""
        resort = _resort([0.0] * 6)
        _rate(resort.region, timezone.localdate(), "<p>Weak layers above 2,200 m.</p>")

        body = build_resort_scan(resort, timezone.now())

        assert body.title == "Verbier"
        assert body.eyebrow.startswith("Today · ")
        assert body.danger is not None
        assert body.danger["label"] == "Moderate"
        assert body.danger["summary"] == "Wind slabs."
        assert body.danger["region_name"] == "Martigny-Verbier"

    def test_no_bulletin_no_danger(self) -> None:
        """No rating for the day: no danger block."""
        body = build_resort_scan(_resort([0.0] * 6), timezone.now())

        assert body.danger is None

    def test_snow_card_from_the_threshold(self) -> None:
        """Five centimetres at the top in the week: the snow card, top point alone."""
        resort = _resort([2.0, 3.0, 0.0, 0.0, 0.0, 0.0])

        body = build_resort_scan(resort, timezone.now())

        assert SCAN_SNOW_MIN_CM == 5
        assert body.snow is not None
        assert body.weather is not None
        assert body.weather["snow_cm"] is None
        assert body.weather["place"] == "BASE point"
        assert body.weather["elevation_m"] == 1500
        assert body.snow_hide_key is True
        assert [p.role for p in body.snow.points] == ["top"]
        assert body.snow.lead.total == 5

    def test_weather_card_below_the_threshold(self) -> None:
        """Four centimetres: the weather card, read at the Base."""
        resort = _resort([2.0, 2.0, 0.0, 0.0, 0.0, 0.0])

        body = build_resort_scan(resort, timezone.now())

        assert body.snow is None
        assert body.weather is not None
        assert len(body.weather["days"]) == 7
        assert body.weather["days"][0]["temp_max_c"] == 3
        assert body.weather["days"][0]["weekday"]
        assert body.weather["freezing_level_m"] == 2900
        assert body.weather["wind_kmh"] == 20
        assert body.weather["wind_from"] == "SW"
        assert body.weather["snow_cm"] == 4

    def test_dry_week_says_no_snow(self) -> None:
        """A whole week under a centimetre at the top: stated as none."""
        body = build_resort_scan(_resort([0.0] * 6), timezone.now())

        assert body.weather is not None
        assert body.weather["snow_cm"] == 0

    def test_snow_chart_stays_on_the_real_date(self) -> None:
        """After the evening release the chart still marks today as today."""
        today = timezone.localdate()
        resort = _resort([2.0, 3.0, 0.0, 0.0, 0.0, 0.0])
        _rate(resort.region, today + datetime.timedelta(days=1))

        body = build_resort_scan(resort, timezone.now())

        assert body.eyebrow.startswith("Tomorrow · ")
        assert body.snow is not None
        assert body.snow.last_day == today + datetime.timedelta(days=6)
        assert body.snow.lead.total == 5

    def test_tomorrow_moves_everything(self) -> None:
        """After the release the eyebrow and the weather are tomorrow's."""
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)
        resort = _resort([0.0] * 6, day=tomorrow)
        _rate(resort.region, tomorrow)

        body = build_resort_scan(resort, timezone.now())

        assert body.day == tomorrow
        assert body.eyebrow.startswith("Tomorrow · ")
        assert body.weather is not None
        assert body.weather["days"][0]["date"] == tomorrow.isoformat()

    def test_map_link_is_tagged(self) -> None:
        """The map link flies to the resort and carries the sticker's tags."""
        body = build_resort_scan(_resort([0.0] * 6), timezone.now())

        assert body.map_url == (
            "/map/?resort=verbier&utm_source=sticker&utm_medium=print"
            "&utm_campaign=stickers-2026"
        )

    def test_near_eyebrow(self) -> None:
        """A resort found from the phone says "Near you"."""
        body = build_resort_scan(_resort([0.0] * 6), timezone.now(), near=True)

        assert body.eyebrow.startswith("Near you · ")


class TestMapCard:
    """The map card: every place, centred on it, a label at each point."""

    def test_resort_card(self) -> None:
        """A resort centres on its pin and labels each forecast point."""
        resort = _resort([0.0] * 6)

        card = build_resort_scan(resort, timezone.now()).map_card

        assert card is not None
        assert card["zoom"] == 10.6
        assert card["osm_style_url"]
        assert card["style_url"].endswith("ch.swisstopo.basemap-winter.vt/style.json")
        assert [point["temp_max_c"] for point in card["points"]] == [3, 3]
        assert [point["elevation_m"] for point in card["points"]] == [1500, 3292]

    def test_any_resort_has_one(self) -> None:
        """Not just Verbier: Zermatt gets a card too (Hugo, 30 Dec 2026)."""
        resort = _resort([0.0] * 6)
        resort.slug = "zermatt"
        resort.save(update_fields=["slug"])

        assert build_resort_scan(resort, timezone.now()).map_card is not None

    def test_resort_points_cost_one_query(self, django_assert_num_queries: Any) -> None:
        """The points' places are read in one query, however many points."""
        from apps.public.scan import _resort_map_card

        resort = _resort([0.0] * 6)
        rows = [
            SimpleNamespace(
                location_id=LocationFactory.create().pk,
                temperature_2m_max=1.0,
                weather_code=0,
            )
            for _ in range(3)
        ]
        points = [{"weather": row, "elevation_m": 2000} for row in rows]

        with django_assert_num_queries(1):
            card = _resort_map_card(resort, points)

        assert card is not None
        assert len(card["points"]) == 3

    def test_centred_on_the_place_and_its_points(self) -> None:
        """The middle of the pin and every point, so a far top station shows."""
        from apps.public.scan import _map_card

        points = [
            {"latitude": 46.08, "longitude": 7.32},
            {"latitude": 46.10, "longitude": 7.25},
        ]

        card = _map_card((46.10, 7.22), points)

        assert card is not None
        assert card["latitude"] == pytest.approx(46.09)
        assert card["longitude"] == pytest.approx(7.27)
        assert _map_card(None, points) is None

    def test_credit_follows_the_country(self) -> None:
        """Past the border the ground is OpenStreetMap's, and says so."""
        from apps.public.scan import _map_card

        swiss = _map_card((46.1, 7.2), [], "CH-4115")
        french = _map_card((45.9, 6.9), [], "FR-74")

        assert swiss is not None and swiss["credit"] == "© swisstopo"
        assert french is not None
        assert french["credit"] == "© swisstopo © OpenStreetMap"

    def test_point_needs_a_row_a_high_and_a_place(self) -> None:
        """No row, no high or no place: no label."""
        place = LocationFactory.create(latitude=46.1, longitude=7.2)
        row: Any = SimpleNamespace(temperature_2m_max=2.6, weather_code=0)

        label = _map_point(row, place, 2177)

        assert label is not None
        assert label["temp_max_c"] == 3
        assert label["icon"].endswith(".svg")
        assert (label["latitude"], label["longitude"]) == (46.1, 7.2)
        assert _map_point(None, place, 2177) is None
        assert _map_point(row, None, 2177) is None
        no_high: Any = SimpleNamespace(temperature_2m_max=None, weather_code=0)
        assert _map_point(no_high, place, 2177) is None


_ALL = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]


def _problems(*problems: tuple[str, list[str], dict[str, Any] | None]) -> Any:
    """Return a render model holding the problems, in order."""
    return {
        "traits": [
            {
                "problems": [
                    {"problem_type": kind, "aspects": aspects, "elevation": elevation}
                    for kind, aspects, elevation in problems
                ]
            }
        ]
    }


class TestDangerLine:
    """``_danger_line``: each problem and where it is, from fields alone."""

    @pytest.mark.parametrize(
        ("model", "line"),
        [
            (
                _problems(("wind_slab", _ALL, {"lower": 2000, "upper": None})),
                "Wind slabs, all aspects above 2,000\u00a0m.",
            ),
            (
                _problems(
                    ("new_snow", ["N", "NE", "E", "SE", "W", "NW"], {"lower": 2200})
                ),
                "New snow, all but S and SW aspects above 2,200\u00a0m.",
            ),
            (
                _problems(("wind_slab", ["N", "NE", "E", "W", "NW"], None)),
                "Wind slabs, all but SE to SW aspects.",
            ),
            (
                _problems(
                    ("wind_slab", _ALL, {"lower": 2000}),
                    ("wet_snow", _ALL, {"upper": 2400}),
                    ("gliding_snow", _ALL, {"upper": 2400}),
                ),
                "Wind slabs, all aspects above 2,000\u00a0m. "
                "Wet and gliding snow below 2,400\u00a0m.",
            ),
            (
                _problems(
                    (
                        "persistent_weak_layers",
                        ["NW", "N", "NE"],
                        {"treeline": True, "treeline_side": "lower"},
                    )
                ),
                "Weak layers, NW to NE aspects above the tree line.",
            ),
            (
                _problems(
                    ("cornices", ["N", "E", "W"], {"lower": 2000, "upper": 2600})
                ),
                "Cornices, N, E and W aspects 2,000–2,600\u00a0m.",
            ),
        ],
    )
    def test_line(self, model: Any, line: str) -> None:
        """The board's wording, built from type, aspects and height."""
        assert _danger_line(model) == line

    @pytest.mark.parametrize(
        ("elevation", "height"),
        [
            (
                {
                    "lower": None,
                    "upper": 2600,
                    "treeline": True,
                    "treeline_side": "lower",
                },
                "from the tree line to 2,600\u00a0m",
            ),
            (
                {
                    "lower": 1800,
                    "upper": None,
                    "treeline": True,
                    "treeline_side": "upper",
                },
                "from 1,800\u00a0m to the tree line",
            ),
            (
                {
                    "lower": None,
                    "upper": None,
                    "treeline": True,
                    "treeline_side": "upper",
                },
                "below the tree line",
            ),
        ],
    )
    def test_a_tree_line_bound_keeps_the_other(
        self, elevation: dict[str, Any], height: str
    ) -> None:
        """A tree-line bound beside a height keeps both ends."""
        model = _problems(("wet_snow", _ALL, elevation))
        assert _danger_line(model) == f"Wet snow, all aspects {height}."

    def test_a_repeated_type_is_named_once(self) -> None:
        """Two wind-slab problems give one sentence."""
        model = _problems(
            ("wind_slab", _ALL, {"lower": 2000}), ("wind_slab", ["N"], {"lower": 2600})
        )
        assert _danger_line(model) == "Wind slabs, all aspects above 2,000\u00a0m."

    def test_no_problem_falls_back_to_the_prose(self) -> None:
        """No named problem: the first sentence of the snowpack paragraph."""
        model = {
            "traits": [{"problems": [{"problem_type": "favourable_situation"}]}],
            "prose": {
                "snowpack_structure": "<p>Mostly well bonded. Some old layers.</p>"
            },
        }
        assert _danger_line(model) == "Mostly well bonded."


class TestFirstSentence:
    """The danger line is the bulletin's first sentence, whole."""

    @pytest.mark.parametrize(
        ("text", "first"),
        [
            (
                "Wind slabs on north slopes. Mostly medium-sized.",
                "Wind slabs on north slopes.",
            ),
            ("One sentence only.", "One sentence only."),
            ("No stop at all", "No stop at all"),
            ("Above 2,200 m. Then more.", "Above 2,200 m."),
        ],
    )
    def test_first_sentence(self, text: str, first: str) -> None:
        """Cut at the first stop followed by a space; 2,200 is not a stop."""
        assert _first_sentence(text) == first


class TestSnowKey:
    """The colour key shows only when a bar is yesterday's."""

    @pytest.mark.parametrize(("fell", "hidden"), [(True, False), (False, True)])
    def test_key(self, fell: bool, hidden: bool) -> None:
        """A solid bar for yesterday keeps the key; none drops it."""
        days = (
            SimpleNamespace(kind="fallen", has_bar=fell),
            SimpleNamespace(kind="forecast", has_bar=True),
        )
        body = ScanBody(
            title="Verbier",
            eyebrow="",
            day=timezone.localdate(),
            danger=None,
            snow=SimpleNamespace(lead=SimpleNamespace(days=days)),  # type: ignore[arg-type]
            weather=None,
            map_url="",
        )

        assert body.snow_hide_key is hidden


class TestStatedSnow:
    """The weather card states the week's snow only when it sees it whole."""

    @pytest.mark.parametrize(
        ("state", "total", "stated"),
        [("no_snow", 0.4, 0), ("snowy", 3.6, 4), ("partial", 0.0, None)],
    )
    def test_states(self, state: str, total: float, stated: int | None) -> None:
        """No snow is 0, some is its whole cm, a partial week says nothing."""
        week = SimpleNamespace(state=state, lead=SimpleNamespace(total=total))

        assert _stated_snow_cm(week) == stated  # type: ignore[arg-type]

    def test_no_week(self) -> None:
        """No week at all: nothing stated."""
        assert _stated_snow_cm(None) is None


class TestBuildRegionScan:
    """The region the phone is in, past every resort."""

    def test_region_body(self) -> None:
        """The region's name and level, the nearest point's weather, the map on it."""
        # The region's centre is a fetched point, so it can be the nearest.
        location = LocationFactory.create(latitude=46.2, longitude=7.3)
        region = MicroRegionFactory.create(
            region_id="CH-4115", name="Martigny-Verbier", centroid_location=location
        )
        _rate(region, timezone.localdate())
        WeatherFactory.create(
            location=location, snowfall_sum=0.0, freezing_level_height=2500.0
        )
        following_days(location, timezone.localdate(), [0] * 6, snow=[1.0] * 6)

        body = build_region_scan(region, 46.2, 7.3, timezone.now())

        assert body.title == "Martigny-Verbier"
        assert body.snow is None
        assert body.weather is not None
        assert body.weather["freezing_level_m"] == 2500
        assert body.weather["snow_cm"] == 6
        assert body.weather["source"] is not None
        assert body.weather["source"].location == location
        assert body.danger is not None
        assert body.map_url.endswith("#CH-4115")
        assert "utm_source=sticker" in body.map_url
        assert body.map_card is not None
        assert (body.map_card["latitude"], body.map_card["longitude"]) == (46.2, 7.3)
        (point,) = body.map_card["points"]
        assert (point["latitude"], point["longitude"]) == (46.2, 7.3)

    def test_light_snow_is_summed_before_rounding(self) -> None:
        """Seven days of 0.4 cm are about 3 cm, never "no snow"."""
        location = LocationFactory.create(latitude=46.2, longitude=7.3)
        region = MicroRegionFactory.create(centroid_location=location)
        WeatherFactory.create(location=location, snowfall_sum=0.4)
        following_days(location, timezone.localdate(), [0] * 6, snow=[0.4] * 6)

        body = build_region_scan(region, 46.2, 7.3, timezone.now())

        assert body.weather is not None
        assert body.weather["snow_cm"] == 3


class TestNearestPlace:
    """The phone's place: a resort, else its region, else nothing."""

    def test_resort_within_range(self, django_assert_num_queries: Any) -> None:
        """A resort 4 km away is the place, in one query."""
        resort = _resort([0.0] * 6)

        with django_assert_num_queries(1):
            found = nearest_resort(46.13, 7.25)

        assert found == resort

    def test_touring_terrain_and_retired_are_skipped(self) -> None:
        """Only live ski resorts stand for a place."""
        ResortFactory.create(
            latitude=46.1, longitude=7.23, kind=Resort.Kind.TOURING_TERRAIN
        )
        ResortFactory.create(latitude=46.1, longitude=7.23, retired=True)

        assert nearest_resort(46.1, 7.23) is None

    def test_region_past_the_resorts(self) -> None:
        """Beyond SCAN_NEAR_KM of every resort: the region holding the point."""
        region = MicroRegionFactory.create(name="Far region", boundary=SQUARE)
        ResortFactory.create(latitude=47.5, longitude=9.0)

        body = nearest_scan_place(46.25, 7.25, timezone.now())

        assert SCAN_NEAR_KM == 30
        assert body is not None
        assert body.title == region.name

    def test_nothing_off_the_map(self) -> None:
        """Outside every region and resort: nothing."""
        assert nearest_scan_place(51.5, -0.12, timezone.now()) is None
