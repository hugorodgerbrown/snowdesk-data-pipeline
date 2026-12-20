"""
tests/weather_site/test_story.py — one run, summarised (SNOW-1655, SNOW-1690).

The run picked by default, the day summaries and the order storms are told
in. SNOW-1664: the day's median high and highest freezing level, nulls left
out. SNOW-1690: the summaries are per climate band, whichever country; a
point outside every region is in none; the share of points at the storm
threshold; a storm falls on a band only through its own countries' points
on its own days (SNOW-1694: a storm lists every country it covers), and is
one storm however many bands it falls on; under a new cache key.
SNOW-1697: one rain rule, ``rains``, fills ``Story.rain`` (each day's
raining points, whatever their snow or band) and the band's rain share,
which leaves out a point with no freezing level. SNOW-1698: the three days
before the run, each from its own live lead-0 records only, a day under
the complete share left out, the run's days, totals and forecast grid
untouched, a past day's missing point undrawn; under cache key v7.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.weather.models import ForecastRecord
from apps.weather.services.climate_bands import INNER, NORTH, SOUTH
from apps.weather_site.services import story as story_module
from apps.weather_site.services.story import (
    Story,
    Wind,
    cached_story,
    load_story,
    prevailing_wind,
    quantile,
    rains,
    story_cache_key,
    summarise_day,
)
from tests.factories import ForecastRecordFactory
from tests.weather_site.conftest import OUTSIDE, RUN, BuildRun, storm

FRIDAY = RUN + dt.timedelta(days=1)
SATURDAY = RUN + dt.timedelta(days=2)


def _band(story: Story, band: str) -> story_module.BandStory:
    """Return one band's story."""
    return next(each for each in story.bands if each.band == band)


def test_quantile_is_nearest_rank() -> None:
    """The middle and top tenth come from the values themselves."""
    values = [float(n) for n in range(1, 11)]
    assert quantile(values, 0.5) == 5.0
    assert quantile(values, 0.9) == 9.0
    assert quantile([], 0.5) is None


def test_prevailing_wind_is_a_speed_weighted_vector_mean() -> None:
    """Directions average as vectors, so north-west and north make NNW."""
    wind = prevailing_wind([(315.0, 50.0), (0.0, 50.0)])
    assert wind is not None
    assert wind.direction_deg == pytest.approx(337.5)
    assert wind.speed_kmh == pytest.approx(46.2)


def test_prevailing_wind_wraps_and_cancels() -> None:
    """350° and 10° mean north; opposite winds cancel to calm."""
    north = prevailing_wind([(350.0, 40.0), (10.0, 40.0)])
    assert north is not None
    assert north.direction_deg in (0.0, 360.0)
    calm = prevailing_wind([(90.0, 30.0), (270.0, 30.0)])
    assert calm is not None
    assert calm.speed_kmh == 0.0


def test_prevailing_wind_measures_how_steady_it_is() -> None:
    """One direction is fully steady; winds that mostly cancel are not."""
    steady = prevailing_wind([(290.0, 30.0), (290.0, 10.0)])
    assert steady is not None
    assert steady.steadiness == 1.0
    mixed = prevailing_wind([(180.0, 30.0), (90.0, 30.0), (0.0, 30.0), (270.0, 20.0)])
    assert mixed is not None
    assert mixed.steadiness < 0.2
    calm = prevailing_wind([(90.0, 0.0)])
    assert calm is not None
    assert calm.steadiness == 0.0


def test_prevailing_wind_needs_samples() -> None:
    """No readings, no wind."""
    assert prevailing_wind([]) is None


def test_downwind_is_where_it_blows_to() -> None:
    """A north-west wind blows to the south-east."""
    assert Wind(direction_deg=315.0, speed_kmh=60.0).downwind_deg == 135.0
    assert Wind(direction_deg=90.0, speed_kmh=60.0).downwind_deg == 270.0


def test_rains_needs_1_mm_and_the_freezing_level_above_the_point() -> None:
    """The one rule (SNOW-1697): a level exactly at the point is not rain."""
    assert rains(1.0, 2251.0, 2250.0) is True
    assert rains(0.99, 2600.0, 2250.0) is False
    assert rains(4.0, 2250.0, 2250.0) is False
    assert rains(4.0, 2000.0, 2250.0) is False


def test_rains_is_not_judged_without_both_readings() -> None:
    """A missing rain or freezing-level figure gives no verdict."""
    assert rains(None, 2600.0, 2250.0) is None
    assert rains(4.0, None, 2250.0) is None


@pytest.mark.django_db
class TestLoadStory:
    """load_story: which run, and what is summarised."""

    def test_no_run_at_all(self) -> None:
        """With no grid records, there is no run and nothing to tell."""
        story = load_story()
        assert (story.run, story.bands, story.runs) == (None, [], [])
        assert story.rain == {}
        assert story.opening_day() is None

    def test_defaults_to_the_latest_complete_run(self, build_run: BuildRun) -> None:
        """A run still landing (under 90% of points at lead 1) is skipped."""
        grid = build_run({0: [5.0] * 10, 1: [5.0] * 10})
        build_run({1: [9.0] * 5}, run=RUN + dt.timedelta(days=1), points=grid[:5])
        story = load_story()
        assert story.run == RUN
        assert story.runs == [RUN + dt.timedelta(days=1), RUN]
        assert story.next_run() == RUN + dt.timedelta(days=1)
        assert story.previous_run() is None

    def test_an_asked_for_run_is_shown_whatever_its_state(
        self, build_run: BuildRun
    ) -> None:
        """?run= shows a partial run as it stands."""
        grid = build_run({1: [5.0] * 10})
        late = RUN + dt.timedelta(days=1)
        build_run({1: [9.0] * 2}, run=late, points=grid[:2])
        story = load_story(late)
        assert story.run == late
        assert story.previous_run() == RUN
        assert story.days[0] == late and len(story.days) == 7

    def test_day_summaries(self, build_run: BuildRun) -> None:
        """Each day's middle, top tenth, levels and rain share."""
        build_run(
            {1: [2.0, 4.0, 6.0, 8.0, 30.0], 2: [0.0] * 5},
            freezing={1: 1650.0},
            temperature={1: -12.0},
            gust={1: 70.0},
            rain={2: 3.0},
        )
        north = _band(load_story(RUN), NORTH)
        friday, saturday = north.days[1], north.days[2]
        assert (friday.points, friday.snow_mid, friday.snow_top) == (5, 6.0, 30.0)
        assert (friday.freezing_m, friday.temperature_c, friday.gust_kmh) == (
            1650.0,
            -12.0,
            70.0,
        )
        assert friday.rain_share == 0.0
        # Rain counts only where the freezing level is above the point.
        assert saturday.rain_share == 0.0
        assert north.days[0].points == 0

    def test_rain_needs_the_freezing_level_above_the_point(
        self, build_run: BuildRun
    ) -> None:
        """1 mm or more, with the freezing level over 2,250 m, is rain."""
        build_run({1: [0.0, 0.0]}, freezing={1: 2400.0}, rain={1: 4.0})
        assert _band(load_story(RUN), NORTH).days[1].rain_share == 1.0

    def test_rain_holds_each_days_raining_points(self, build_run: BuildRun) -> None:
        """Rain with snow, rain alone and rain outside every band all count."""
        snowy, dry = build_run(
            {1: [12.0, None], 2: [0.0, 0.0]}, freezing={1: 2600.0}, rain={1: 3.0}
        )
        (outside,) = build_run(
            {1: [0.0]}, band=OUTSIDE, freezing={1: 2600.0}, rain={1: 3.0}
        )
        story = load_story(RUN)
        assert story.rain == {FRIDAY: {snowy.pk, dry.pk, outside.pk}}
        assert story.snow[FRIDAY] == {snowy.pk: 12.0, outside.pk: 0.0}

    def test_no_freezing_level_is_no_rain_and_out_of_the_share(
        self, build_run: BuildRun
    ) -> None:
        """A wet point with no freezing level is neither raining nor dry."""
        build_run({1: [0.0]}, freezing={1: None}, rain={1: 5.0})
        build_run({1: [0.0]}, freezing={1: 2600.0}, rain={1: 5.0})
        story = load_story(RUN)
        assert len(story.rain[FRIDAY]) == 1
        assert _band(story, NORTH).days[1].rain_share == 1.0

    def test_missing_values_are_left_out(self, build_run: BuildRun) -> None:
        """A None figure is skipped, not read as zero."""
        build_run(
            {1: [None, 10.0, 20.0]},
            freezing={1: None},
            temperature={1: None},
            gust={1: None},
        )
        friday = _band(load_story(RUN), NORTH).days[1]
        assert (friday.snow_mid, friday.snow_top) == (10.0, 20.0)
        assert (friday.freezing_m, friday.temperature_c, friday.gust_kmh) == (
            None,
            None,
            None,
        )

    def test_highs_are_medians(self, build_run: BuildRun) -> None:
        """The day's median high and highest freezing level (SNOW-1664)."""
        build_run({1: [5.0] * 3}, temperature_max={1: 3.0}, freezing_max={1: 2800.0})
        friday = _band(load_story(RUN), NORTH).days[1]
        assert (friday.temperature_max_c, friday.freezing_max_m) == (3.0, 2800.0)

    def test_highs_leave_out_missing_values(self) -> None:
        """A point with no high is skipped, not read as zero (SNOW-1664)."""
        point = story_module.Point(46.5, 8.0, 2250.0, "CH")
        rows = [
            (point, ForecastRecord(temperature_max_c=t, freezing_level_max_m=f))
            for t, f in ((None, None), (1.0, 2400.0), (4.0, 3000.0), (None, None))
        ]
        summary = summarise_day(FRIDAY, rows)
        assert (summary.temperature_max_c, summary.freezing_max_m) == (1.0, 2400.0)
        unknown = [(point, ForecastRecord())] * 2
        empty = summarise_day(FRIDAY, unknown)
        assert (empty.temperature_max_c, empty.freezing_max_m) == (None, None)

    def test_rain_share_leaves_out_points_missing_a_reading(self) -> None:
        """Only points with both rain and freezing level are judged."""
        point = story_module.Point(46.5, 8.0, 2250.0, "CH")
        wet = ForecastRecord(rain_mm=4.0, freezing_level_min_m=2600.0)
        unknown = ForecastRecord(rain_mm=None, freezing_level_min_m=None)
        rows = [(point, wet)] * 3 + [(point, unknown)] * 7
        assert summarise_day(FRIDAY, rows).rain_share == 1.0

    def test_summarise_an_empty_day(self) -> None:
        """No records: zero points and no figures."""
        summary = summarise_day(FRIDAY, [])
        assert (summary.points, summary.snow_mid, summary.rain_share) == (0, None, 0.0)

    def test_three_bands_always_in_order(self, build_run: BuildRun) -> None:
        """North, Inner, South, each named, even a band with no points."""
        build_run({1: [12.0] * 2})
        story = load_story(RUN)
        assert [b.band for b in story.bands] == [NORTH, INNER, SOUTH]
        assert [b.name for b in story.bands] == [
            "Northern Alps",
            "Inner Alps",
            "Southern Alps",
        ]
        assert _band(story, SOUTH).days[1].points == 0

    def test_two_countries_in_one_band_are_summarised_together(
        self, build_run: BuildRun
    ) -> None:
        """Swiss and Austrian points in the Northern Alps make one day."""
        build_run({1: [10.0, 20.0]})
        build_run({1: [30.0, 40.0]}, country="AT")
        friday = _band(load_story(RUN), NORTH).days[1]
        assert (friday.points, friday.snow_mid, friday.snow_top) == (4, 20.0, 40.0)

    def test_either_side_of_the_ridge_is_two_bands(self, build_run: BuildRun) -> None:
        """One country's points north and south of the ridge split."""
        build_run({1: [30.0] * 2})
        build_run({1: [2.0] * 3}, band=SOUTH)
        story = load_story(RUN)
        assert _band(story, NORTH).days[1].snow_top == 30.0
        assert _band(story, SOUTH).days[1].points == 3
        assert _band(story, SOUTH).days[1].snow_top == 2.0
        assert {p.band for p in story.points.values()} == {NORTH, SOUTH}

    def test_a_point_outside_every_region_is_in_no_band(
        self, build_run: BuildRun
    ) -> None:
        """It stays on the map but in no card."""
        grid = build_run({1: [50.0]}, band=OUTSIDE)
        story = load_story(RUN)
        assert story.points[grid[0].pk].band is None
        assert story.snow[FRIDAY] == {grid[0].pk: 50.0}
        assert all(b.days[1].points == 0 for b in story.bands)

    def test_bands_are_found_without_a_query_per_point(
        self, build_run: BuildRun
    ) -> None:
        """Twenty points cost the same queries as two."""
        build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [5.0] * 20})
        with CaptureQueriesContext(connection) as few:
            load_story(RUN - dt.timedelta(days=1))
        with CaptureQueriesContext(connection) as many:
            load_story(RUN)
        assert len(many.captured_queries) == len(few.captured_queries)

    def test_snowing_share(self, build_run: BuildRun) -> None:
        """Readings 9, 10 and none: half the read points reach 10 cm."""
        build_run({1: [9.0, 10.0, None]})
        build_run({1: [30.0]}, band=OUTSIDE)
        assert _band(load_story(RUN), NORTH).days[1].snowing_share == 0.5

    def test_snowing_share_needs_a_reading(self) -> None:
        """No snowfall reading at any point: no share."""
        point = story_module.Point(46.5, 8.0, 2250.0, "CH", NORTH)
        rows = [(point, ForecastRecord(snowfall_cm=None))] * 2
        assert summarise_day(FRIDAY, rows).snowing_share is None
        assert summarise_day(FRIDAY, []).snowing_share is None

    def test_week_totals(self, build_run: BuildRun) -> None:
        """Each point's snow over the run's days: middle and top tenth."""
        build_run({1: [10.0, 20.0, 40.0], 2: [5.0, 10.0, 38.0]})
        north = _band(load_story(RUN), NORTH)
        assert (north.total_mid, north.total_top) == (30.0, 78.0)
        inner = _band(load_story(RUN), INNER)
        assert (inner.total_mid, inner.total_top) == (None, None)

    def test_a_storm_falls_on_its_own_countrys_snowy_band(
        self, build_run: BuildRun
    ) -> None:
        """Only its own country's points, on its own days, attach it."""
        build_run({1: [12.0]})  # Swiss snow in the north on Friday
        build_run({1: [30.0]}, country="AT", band=INNER)  # Austrian, inner
        build_run({5: [30.0]}, band=SOUTH)  # Swiss, south, after the storm
        swiss = storm()
        story = load_story(RUN)
        assert _band(story, NORTH).storms == [swiss]
        assert _band(story, INNER).storms == []  # another country's snow
        assert _band(story, SOUTH).storms == []  # outside its days
        assert _band(story, NORTH).storm == swiss

    def test_a_storm_needs_the_threshold(self, build_run: BuildRun) -> None:
        """Snow under 10 cm at every point does not attach a storm."""
        build_run({1: [9.0] * 3})
        storm()
        assert _band(load_story(RUN), NORTH).storms == []

    def test_a_storm_over_two_bands_is_one_storm(self, build_run: BuildRun) -> None:
        """It is on both cards, and once in the run's storms and days."""
        build_run({1: [12.0]})
        build_run({2: [15.0]}, band=INNER)
        swiss = storm()
        story = load_story(RUN)
        assert _band(story, NORTH).storms == [swiss]
        assert _band(story, INNER).storms == [swiss]
        assert story.storms == [swiss]
        assert story.storms_on(FRIDAY) == [swiss]

    def test_a_storm_with_no_points_is_not_lost(self, build_run: BuildRun) -> None:
        """A storm no band holds is still the run's, and still names the day."""
        build_run({1: [1.0]})
        french = storm(countries=["FR"])
        story = load_story(RUN)
        assert all(b.storms == [] for b in story.bands)
        assert story.storms == [french]
        assert story.lead == french

    def test_lead_storm_is_the_earliest(self, build_run: BuildRun) -> None:
        """The title's storm: the earliest first day, whatever its countries."""
        build_run({1: [12.0]})
        later = storm(
            countries=["CH"],
            first_day=RUN + dt.timedelta(days=3),
            last_day=RUN + dt.timedelta(days=4),
        )
        border = storm(countries=["AT", "CH"])
        story = load_story(RUN)
        assert story.lead == border
        assert story.storms == [border, later]
        assert story.opening_day() == FRIDAY
        assert story.storms_on(FRIDAY) == [border]
        assert story.storms_on(RUN) == []

    def test_a_border_storm_falls_on_each_countrys_band(
        self, build_run: BuildRun
    ) -> None:
        """Austrian snow in the inner band and Swiss in the north: both cards."""
        build_run({1: [12.0]})
        build_run({1: [30.0]}, country="AT", band=INNER)
        build_run({1: [30.0]}, country="IT", band=SOUTH)
        border = storm(countries=["AT", "CH"])
        story = load_story(RUN)
        assert _band(story, NORTH).storms == [border]
        assert _band(story, INNER).storms == [border]
        assert _band(story, SOUTH).storms == []  # Italy is not among its countries

    def test_opening_day_without_a_storm_is_tomorrow(self, build_run: BuildRun) -> None:
        """No storm: the map opens on the day after the run."""
        build_run({1: [1.0]})
        assert load_story(RUN).opening_day() == FRIDAY

    def test_opening_day_is_today_when_shown(self, build_run: BuildRun) -> None:
        """Today is shown: the map opens on it, not on a later storm (Hugo, 20 Dec 2026)."""
        build_run({1: [10.0, 20.0, 30.0, 40.0]})
        storm()
        story = load_story(RUN)
        assert story.lead is not None
        assert story.opening_day(today=RUN) == RUN

    def test_opening_day_for_an_older_run_is_its_next_day(
        self, build_run: BuildRun
    ) -> None:
        """A run that does not show today opens on the day after it, storm or not."""
        build_run({1: [10.0, 20.0, 30.0, 40.0]})
        storm()
        later = RUN + dt.timedelta(days=30)
        assert load_story(RUN).opening_day(today=later) == FRIDAY

    def test_only_live_grid_records_are_read(self, build_run: BuildRun) -> None:
        """Backfilled records are not a run."""
        grid = build_run({1: [5.0]})
        ForecastRecord.objects.filter(grid_point=grid[0]).update(
            source=ForecastRecord.Source.BACKFILL
        )
        assert load_story().run is None

    def test_wind_by_day(self, build_run: BuildRun) -> None:
        """Each day with readings has a prevailing wind; others have none."""
        build_run({1: [5.0] * 2, 2: [5.0] * 2}, wind={1: (300.0, 80.0)})
        story = load_story()
        wind = story.wind[RUN + dt.timedelta(days=1)]
        assert wind.direction_deg == pytest.approx(300.0)
        assert wind.speed_kmh == pytest.approx(80.0)
        assert wind.over == "grid"  # two points at 5 cm: none snowing
        assert RUN + dt.timedelta(days=2) not in story.wind

    def test_wind_where_it_snows_else_the_grid(self, build_run: BuildRun) -> None:
        """Ten or more points at 10 cm give the day their wind; fewer, the grid's."""
        build_run(
            {1: [12.0] * 10, 2: [12.0] * 9},
            wind={1: (180.0, 50.0), 2: (180.0, 50.0)},
        )
        build_run(
            {1: [0.0] * 20, 2: [0.0] * 20},
            country="AT",
            wind={1: (0.0, 60.0), 2: (0.0, 60.0)},
        )
        story = load_story()
        snowing = story.wind[FRIDAY]
        assert snowing.over == "snow"
        assert snowing.direction_deg == pytest.approx(180.0)
        grid = story.wind[FRIDAY + dt.timedelta(days=1)]
        assert grid.over == "grid"
        assert grid.direction_deg == pytest.approx(0.0)

    def test_complete_share_is_a_setting_of_the_module(self) -> None:
        """The 90% rule is one constant."""
        assert story_module.COMPLETE_SHARE == 0.9


@pytest.mark.django_db
class TestCachedStory:
    """The run's story is built once per state of its data (SNOW-1661)."""

    def test_no_run_is_an_empty_story(self) -> None:
        """With no grid run there is nothing to cache."""
        assert cached_story().run is None

    def test_a_second_read_is_the_cached_story(
        self, build_run: BuildRun, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The second read does not build the story again."""
        build_run({1: [5.0] * 2})
        built: list[object] = []
        real = story_module.load_story

        def counting(run: dt.date | None = None) -> Story:
            built.append(run)
            return real(run)

        monkeypatch.setattr(story_module, "load_story", counting)
        first = cached_story(RUN)
        second = cached_story()
        assert built == [RUN]
        assert first.run == second.run == RUN
        assert second.snow == first.snow

    def test_the_story_is_cached_under_story_cache_key(
        self, build_run: BuildRun
    ) -> None:
        """SNOW-1711: the key the warm command checks is the one written."""
        from django.core.cache import cache

        build_run({1: [5.0] * 2})
        assert cache.get(story_cache_key(RUN)) is None
        story = cached_story(RUN)
        hit = cache.get(story_cache_key(RUN))
        assert isinstance(hit, Story)
        assert hit.run == story.run == RUN

    def test_the_key_is_version_seven(
        self, build_run: BuildRun, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A story pickled before ``Story.past`` is never read (SNOW-1698)."""
        build_run({1: [5.0] * 2})
        keys: list[str] = []

        class Recording:
            """A cache that remembers the keys it is asked for."""

            def get(self, key: str) -> None:
                """Miss, noting the key."""
                keys.append(key)

            def set(self, key: str, value: Any, timeout: int) -> None:
                """Keep nothing."""

        monkeypatch.setattr(story_module, "cache", Recording())
        cached_story(RUN)
        assert keys and keys[0].startswith("weather-story:v8:")

    def test_new_records_or_storms_build_it_afresh(self, build_run: BuildRun) -> None:
        """A fetch adding records, or a detector run, changes the story."""
        grid = build_run({1: [5.0] * 2})
        assert cached_story(RUN).storms == []
        storm()
        assert len(cached_story(RUN).storms) == 1
        build_run({2: [9.0] * 2}, points=grid)
        assert set(cached_story(RUN).snow) == {
            RUN + dt.timedelta(days=1),
            RUN + dt.timedelta(days=2),
        }

    def test_edited_records_or_storms_build_it_afresh(
        self, build_run: BuildRun
    ) -> None:
        """A refetched record or a re-run storm, same counts, changes the story."""
        build_run({1: [5.0] * 2})
        found = storm(resorts_hit=3)
        tomorrow = RUN + dt.timedelta(days=1)
        assert set(cached_story(RUN).snow[tomorrow].values()) == {5.0}
        record = ForecastRecord.objects.filter(forecast_on=RUN).first()
        assert record is not None
        record.snowfall_cm = 25.0
        record.save()
        assert 25.0 in cached_story(RUN).snow[tomorrow].values()
        found.resorts_hit = 7
        found.save()
        assert cached_story(RUN).storms[0].resorts_hit == 7

    def test_a_newer_run_refreshes_the_arrows(self, build_run: BuildRun) -> None:
        """An older run's cached story learns of the run after it."""
        older = RUN - dt.timedelta(days=1)
        grid = build_run({1: [5.0] * 2}, run=older)
        assert cached_story(older).next_run() is None
        build_run({1: [6.0] * 2}, points=grid)
        assert cached_story(older).next_run() == RUN


def _past(run: dt.date, offset: int) -> dt.date:
    """Return the day ``offset`` days before ``run``."""
    return run - dt.timedelta(days=offset)


@pytest.mark.django_db
class TestPastDays:
    """SNOW-1698: the days before the run, each by its own last forecast."""

    def test_past_days_come_from_live_lead_zero_only(self, build_run: BuildRun) -> None:
        """A day's own run-day records tell it; lead 1+ and backfill do not."""
        grid = build_run({0: [5.0] * 4, 1: [5.0] * 4})
        yesterday = _past(RUN, 1)
        # Yesterday's own run, lead 0: kept, 8 cm.
        build_run({0: [8.0] * 4}, run=yesterday, points=grid)
        # Two days back: only a lead-1 forecast of it (from three days back).
        build_run({1: [9.0] * 4}, run=_past(RUN, 3), points=grid)
        # Three days back: a backfilled lead-0 record, never read.
        for point in grid:
            ForecastRecordFactory.create(
                location=None,
                grid_point=point,
                forecast_on=_past(RUN, 3),
                observed_on=_past(RUN, 3),
                source=ForecastRecord.Source.BACKFILL,
                snowfall_cm=40.0,
            )
        story = load_story(RUN)
        assert story.past == [yesterday]
        assert story.shown_days == [yesterday, *story.days]
        assert set(story.snow[yesterday].values()) == {8.0}
        assert _past(RUN, 2) not in story.snow
        assert _band(story, NORTH).days[0].day == yesterday
        assert _band(story, NORTH).days[0].snow_top == 8.0

    def test_a_day_under_the_complete_share_is_left_out(
        self, build_run: BuildRun
    ) -> None:
        """Eight of ten points is under 90%: the day is not shown, not dry."""
        grid = build_run({0: [5.0] * 10, 1: [5.0] * 10})
        build_run({0: [3.0] * 8}, run=_past(RUN, 1), points=grid[:8])
        build_run({0: [0.0] * 9}, run=_past(RUN, 2), points=grid[:9])
        story = load_story(RUN)
        assert story.past == [_past(RUN, 2)]
        assert _past(RUN, 1) not in story.snow
        assert all(len(band.days) == 8 for band in story.bands)

    def test_the_runs_days_and_totals_are_unchanged(self, build_run: BuildRun) -> None:
        """Past snow joins no week total; the run keeps its seven days."""
        grid = build_run({0: [5.0] * 2, 1: [10.0] * 2})
        before = load_story(RUN)
        build_run({0: [50.0] * 2}, run=_past(RUN, 1), points=grid)
        after = load_story(RUN)
        assert after.past == [_past(RUN, 1)]
        assert after.days == before.days
        assert len(after.days) == 7
        north_before, north_after = _band(before, NORTH), _band(after, NORTH)
        assert (north_after.total_mid, north_after.total_top) == (
            north_before.total_mid,
            north_before.total_top,
        )
        assert north_after.total_top == 15.0

    def test_history_adds_no_point_to_the_forecast_grid(
        self, build_run: BuildRun
    ) -> None:
        """A point only yesterday holds is drawn on yesterday alone."""
        grid = build_run({0: [5.0] * 2, 1: [5.0] * 2})
        extra = build_run({0: [7.0]}, run=_past(RUN, 1))
        build_run({0: [6.0] * 2}, run=_past(RUN, 1), points=grid)
        story = load_story(RUN)
        assert story.past == [_past(RUN, 1)]
        assert set(story.points) == {point.pk for point in grid}
        assert set(story.past_points[_past(RUN, 1)]) == {
            point.pk for point in [*grid, *extra]
        }

    def test_a_past_day_holds_only_its_own_points(self, build_run: BuildRun) -> None:
        """A point with no record that day is not among the day's points."""
        grid = build_run({0: [5.0] * 10, 1: [5.0] * 10})
        build_run({0: [2.0] * 9}, run=_past(RUN, 1), points=grid[:9])
        story = load_story(RUN)
        assert story.past == [_past(RUN, 1)]
        assert grid[9].pk not in story.past_points[_past(RUN, 1)]
        assert grid[9].pk in story.points

    def test_an_earlier_run_shows_the_days_before_it(self, build_run: BuildRun) -> None:
        """?run= of an older run gives the three days before that run."""
        older = _past(RUN, 2)
        grid = build_run({0: [1.0] * 2}, run=_past(RUN, 5))
        for offset in (4, 3):
            build_run({0: [2.0] * 2}, run=_past(RUN, offset), points=grid)
        build_run({0: [3.0] * 2, 1: [3.0] * 2}, run=older, points=grid)
        build_run({0: [4.0] * 2, 1: [4.0] * 2}, points=grid)
        story = load_story(older)
        assert story.run == older
        assert story.past == [_past(RUN, 5), _past(RUN, 4), _past(RUN, 3)]
        assert story.days[0] == older

    def test_no_past_days_without_their_records(self, build_run: BuildRun) -> None:
        """A run with no history before it shows none and counts no grid."""
        build_run({1: [5.0] * 2})
        with CaptureQueriesContext(connection) as queries:
            story = load_story(RUN)
        assert story.past == []
        assert story.past_points == {}
        assert not any(
            "weather_gridpoint" in q["sql"] and "COUNT" in q["sql"]
            for q in queries.captured_queries
        )

    def test_the_cache_key_changes_with_a_past_record(
        self, build_run: BuildRun
    ) -> None:
        """A refetched past record builds the story afresh."""
        grid = build_run({1: [5.0] * 2})
        build_run({0: [3.0] * 2}, run=_past(RUN, 1), points=grid)
        assert set(cached_story(RUN).snow[_past(RUN, 1)].values()) == {3.0}
        record = ForecastRecord.objects.filter(forecast_on=_past(RUN, 1)).first()
        assert record is not None
        record.snowfall_cm = 12.0
        record.save()
        assert 12.0 in cached_story(RUN).snow[_past(RUN, 1)].values()
