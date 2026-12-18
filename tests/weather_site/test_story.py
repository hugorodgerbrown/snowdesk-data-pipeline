"""
tests/weather_site/test_story.py — one run, summarised (SNOW-1655).

The run picked by default, the per-country day summaries, storm totals
and the order storms are told in. SNOW-1664: the day's median high and
highest freezing level, nulls left out, under a new cache key.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from apps.weather.models import ForecastRecord
from apps.weather_site.services import story as story_module
from apps.weather_site.services.story import (
    Story,
    Wind,
    cached_story,
    load_story,
    prevailing_wind,
    quantile,
    summarise_day,
)
from tests.factories import GridPointFactory, MicroRegionFactory
from tests.weather_site.conftest import RUN, BuildRun, storm

FRIDAY = RUN + dt.timedelta(days=1)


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


def test_prevailing_wind_needs_samples() -> None:
    """No readings, no wind."""
    assert prevailing_wind([]) is None


def test_downwind_is_where_it_blows_to() -> None:
    """A north-west wind blows to the south-east."""
    assert Wind(direction_deg=315.0, speed_kmh=60.0).downwind_deg == 135.0
    assert Wind(direction_deg=90.0, speed_kmh=60.0).downwind_deg == 270.0


@pytest.mark.django_db
class TestLoadStory:
    """load_story: which run, and what is summarised."""

    def test_no_run_at_all(self) -> None:
        """With no grid records, there is no run and nothing to tell."""
        story = load_story()
        assert (story.run, story.countries, story.runs) == (None, [], [])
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
        swiss = load_story(RUN).countries[0]
        friday, saturday = swiss.days[1], swiss.days[2]
        assert (friday.points, friday.snow_mid, friday.snow_top) == (5, 6.0, 30.0)
        assert (friday.freezing_m, friday.temperature_c, friday.gust_kmh) == (
            1650.0,
            -12.0,
            70.0,
        )
        assert friday.rain_share == 0.0
        # Rain counts only where the freezing level is above the point.
        assert saturday.rain_share == 0.0
        assert swiss.days[0].points == 0

    def test_rain_needs_the_freezing_level_above_the_point(
        self, build_run: BuildRun
    ) -> None:
        """1 mm or more, with the freezing level over 2,250 m, is rain."""
        build_run({1: [0.0, 0.0]}, freezing={1: 2400.0}, rain={1: 4.0})
        assert load_story(RUN).countries[0].days[1].rain_share == 1.0

    def test_missing_values_are_left_out(self, build_run: BuildRun) -> None:
        """A None figure is skipped, not read as zero."""
        build_run(
            {1: [None, 10.0, 20.0]},
            freezing={1: None},
            temperature={1: None},
            gust={1: None},
        )
        friday = load_story(RUN).countries[0].days[1]
        assert (friday.snow_mid, friday.snow_top) == (10.0, 20.0)
        assert (friday.freezing_m, friday.temperature_c, friday.gust_kmh) == (
            None,
            None,
            None,
        )

    def test_highs_are_medians(self, build_run: BuildRun) -> None:
        """The day's median high and highest freezing level (SNOW-1664)."""
        build_run({1: [5.0] * 3}, temperature_max={1: 3.0}, freezing_max={1: 2800.0})
        friday = load_story(RUN).countries[0].days[1]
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

    def test_switzerland_always_and_first(self, build_run: BuildRun) -> None:
        """CH has a card with no storm; a country with a storm follows it."""
        build_run({1: [12.0] * 3}, country="AT")
        GridPointFactory.create(country="CH")
        storm(country="AT")
        codes = [c.country for c in load_story(RUN).countries]
        assert codes == ["CH", "AT"]

    def test_storm_totals_and_the_snowiest_point(self, build_run: BuildRun) -> None:
        """Totals run over the first storm's days; the top point is named."""
        grid = build_run({1: [10.0, 20.0, 40.0], 2: [5.0, 10.0, 38.0]})
        top = grid[2]
        MicroRegionFactory.create(
            name="Glarus Süd",
            boundary={
                "type": "Polygon",
                "coordinates": [
                    [
                        [top.longitude - 0.1, top.latitude - 0.1],
                        [top.longitude + 0.1, top.latitude - 0.1],
                        [top.longitude + 0.1, top.latitude + 0.1],
                        [top.longitude - 0.1, top.latitude + 0.1],
                        [top.longitude - 0.1, top.latitude - 0.1],
                    ]
                ],
            },
        )
        storm()
        swiss = load_story(RUN).countries[0]
        assert (swiss.total_mid, swiss.total_top) == (30.0, 78.0)
        assert swiss.snowiest is not None
        assert (swiss.snowiest.total_cm, swiss.snowiest.region) == (78.0, "Glarus Süd")

    def test_storm_totals_need_snow_in_the_window(self, build_run: BuildRun) -> None:
        """A storm with no records in its window leaves the totals empty."""
        build_run({5: [3.0]})
        storm()
        swiss = load_story(RUN).countries[0]
        assert (swiss.total_mid, swiss.snowiest) == (None, None)

    def test_lead_storm_is_earliest_then_switzerland(self, build_run: BuildRun) -> None:
        """The title's storm: earliest first day; CH wins a tie."""
        build_run({1: [12.0]})
        austrian = storm(country="AT")
        swiss = storm(country="CH", first_day=RUN + dt.timedelta(days=1))
        story = load_story(RUN)
        assert story.lead == swiss
        assert story.candidates == [swiss, austrian]
        assert story.opening_day() == FRIDAY
        saturday = FRIDAY + dt.timedelta(days=1)
        assert story.region_days == {"CH-4115": {FRIDAY, saturday}}
        assert story.storms_on(FRIDAY) == [swiss, austrian]
        assert story.storms_on(RUN) == []

    def test_opening_day_without_a_storm_is_tomorrow(self, build_run: BuildRun) -> None:
        """No storm: the map opens on the day after the run."""
        build_run({1: [1.0]})
        assert load_story(RUN).opening_day() == FRIDAY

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

    def test_the_key_is_version_two(
        self, build_run: BuildRun, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A story pickled before the highs were added is never read (SNOW-1664)."""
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
        assert keys and keys[0].startswith("storm-story:v3:")

    def test_new_records_or_storms_build_it_afresh(self, build_run: BuildRun) -> None:
        """A fetch adding records, or a detector run, changes the story."""
        grid = build_run({1: [5.0] * 2})
        assert cached_story(RUN).countries[0].candidates == []
        storm()
        assert len(cached_story(RUN).countries[0].candidates) == 1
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
        assert cached_story(RUN).countries[0].candidates[0].resorts_hit == 7

    def test_a_newer_run_refreshes_the_arrows(self, build_run: BuildRun) -> None:
        """An older run's cached story learns of the run after it."""
        older = RUN - dt.timedelta(days=1)
        grid = build_run({1: [5.0] * 2}, run=older)
        assert cached_story(older).next_run() is None
        build_run({1: [6.0] * 2}, points=grid)
        assert cached_story(older).next_run() == RUN
