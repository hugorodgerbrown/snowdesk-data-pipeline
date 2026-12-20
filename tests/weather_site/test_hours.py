"""
tests/weather_site/test_hours.py — the timeline's hour-by-hour snow (SNOW-1693).

``services/hours.py``: the rolling 24-hour window and its first day from
00:00, a missing hour counted as 0, the 23:00 value equal to the day's
``snowfall_cm`` and in the same band either side of every threshold, a
point without the run's hours left out, nothing under the coverage bar or
for an older run, and the payload's shape, order and cache. The 850 hPa
``warming`` wash (SNOW-1696): the detector's own smoothed change, by grid
point id, a missing end left out, every axis hour, and its threshold.
The ``rain`` rings (SNOW-1697): the snow's window judged by the day's own
rule, 1 mm and a freezing level above the point, rounded as the day's
record rounds; missing hours; and the 23:00 verdict equal to the day's at
every point with hours. SNOW-1702: the same payload after the rows are
copied through the ``grid-hourly`` data feed, as staging's are.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

import pytest
from django.conf import settings
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext

from apps.weather.models import GridHourly, GridPoint
from apps.weather.services.forecast_record import summarise_hours
from apps.weather.services.front_detection import (
    PointHour,
    smooth,
    temperature_changes,
)
from apps.weather.services.storm_detection import grid_adjacency, load_grid
from apps.weather_site.services import hours
from apps.weather_site.services.map_layers import BANDS, DRY_BELOW_CM, band_for
from apps.weather_site.services.story import load_story, rains
from tests.factories import ForecastRecordFactory, GridHourlyFactory, GridPointFactory
from tests.weather_site.conftest import copy_hours_through_feed

RUN = dt.date(2026, 12, 10)
START = dt.datetime(2026, 12, 10, tzinfo=dt.UTC)
WEEK = 7 * 24


def _times(count: int = WEEK, start: dt.datetime = START) -> list[str]:
    """Return ``count`` hourly ISO times from ``start``, as rows store them."""
    return [(start + dt.timedelta(hours=n)).isoformat() for n in range(count)]


def _row(
    snowfall: Sequence[float | None],
    *,
    run: dt.date = RUN,
    times: list[str] | None = None,
    point: GridPoint | None = None,
) -> GridHourly:
    """Write one point's hours: ``snowfall`` from the run's 00:00 UTC."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    return GridHourlyFactory.create(
        grid_point=point or GridPointFactory.create(),
        forecast_on=run,
        hours={
            "time": times if times is not None else _times(len(snowfall), start),
            "snowfall": list(snowfall),
            "temperature_2m": [-5.0] * len(snowfall),
        },
    )


def _week(**hourly: float) -> list[float]:
    """Return a week of hourly snowfall, 0 except ``h<index>=cm``."""
    values = [0.0] * WEEK
    for key, cm in hourly.items():
        values[int(key.removeprefix("h"))] = cm
    return values


@pytest.mark.django_db
class TestPayload:
    """What ``hours_payload`` serves."""

    def test_the_window_is_the_hour_and_the_23_before(self) -> None:
        """1 cm an hour: the sum grows to 24 cm, then holds."""
        _row([1.0] * WEEK)
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        assert snow[23] == 2400
        assert snow[24] == 2400
        assert snow[100] == 2400
        assert snow[-1] == 2400

    def test_the_first_day_counts_from_midnight(self) -> None:
        """Before 23:00 on the run's day, the window starts at 00:00 UTC."""
        _row([1.0] * WEEK)
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        assert snow[:3] == [100, 200, 300]
        assert snow[10] == 1100

    def test_a_snowfall_leaves_the_window_24_hours_later(self) -> None:
        """5 cm at 30:00 is counted from that hour for 24 hours, then not."""
        _row(_week(h30=5.0))
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        assert snow[29] == 0
        assert snow[30] == 500
        assert snow[53] == 500
        assert snow[54] == 0

    def test_a_missing_hour_counts_as_zero(self) -> None:
        """A null value, and an hour the row lacks, add nothing."""
        times = _times()
        del times[2]
        values: list[float | None] = [1.0] * (WEEK - 1)
        values[0] = None
        _row(values, times=times)
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        assert snow[:4] == [0, 100, 100, 200]

    def test_an_hour_off_the_axis_is_ignored(self) -> None:
        """An hour before the run's 00:00 or after its week is not counted."""
        times = _times(WEEK + 2, START - dt.timedelta(hours=1))
        _row([3.0] * (WEEK + 2), times=times)
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        assert snow[0] == 300
        assert snow[-1] == 7200

    def test_the_payloads_shape_and_order(self) -> None:
        """One axis, every point's coordinates and series, in grid-point order."""
        first = GridPointFactory.create(latitude=46.123456, longitude=8.765432)
        second = GridPointFactory.create(latitude=47.0, longitude=9.0)
        _row([0.5] * WEEK, point=second)
        _row([0.25] * WEEK, point=first)
        payload = hours.hours_payload(RUN)
        assert payload is not None
        assert set(payload) == {
            "run",
            "times",
            "snapshots",
            "points",
            "snow",
            "warming",
            "delta_tenths",
            "rain",
        }
        assert payload["run"] == "2026-12-10"
        assert len(payload["times"]) == WEEK
        assert payload["times"][0] == "2026-12-10T00:00:00+00:00"
        assert payload["times"][-1] == "2026-12-16T23:00:00+00:00"
        assert payload["points"] == [[8.7654, 46.1235], [9.0, 47.0]]
        assert [series[0] for series in payload["snow"]] == [25, 50]
        assert all(len(series) == WEEK for series in payload["snow"])
        assert all(isinstance(cm, int) for cm in payload["snow"][0])
        # Every time the front detector ends a 6-hour snapshot on, empty or not.
        assert payload["snapshots"][0] == "2026-12-10T06:00:00+00:00"
        assert payload["snapshots"][1] == "2026-12-10T12:00:00+00:00"
        assert payload["snapshots"][-1] == "2026-12-16T18:00:00+00:00"
        assert len(payload["snapshots"]) == WEEK // 6 - 1
        # One "0"/"1" string per point, a character per axis hour.
        assert payload["rain"] == ["0" * WEEK, "0" * WEEK]


@pytest.mark.django_db
class TestAgreesWithTheDay:
    """The 23:00 value is the day's ``snowfall_cm``, in the same band."""

    @staticmethod
    def _day_and_hour(values: list[float]) -> tuple[float | None, int]:
        """Return the record's snowfall for day 2 and the payload's 23:00 value."""
        week = [0.0] * WEEK
        week[24:48] = values
        _row(week)
        day = RUN + dt.timedelta(days=1)
        summary = summarise_hours(
            day,
            [
                {"time": START + dt.timedelta(hours=n), "snowfall": cm}
                for n, cm in enumerate(week)
            ],
        )
        snow = hours.hours_payload(RUN)["snow"][0]  # type: ignore[index]
        return summary.snowfall_cm, snow[47]

    def test_awkward_hours_sum_to_the_day(self) -> None:
        """Thirds and sevenths of a cm: summed, then rounded once."""
        cm, hundredths = self._day_and_hour([1 / 3, 1 / 7, 0.105, 0.0049] + [0.0] * 20)
        assert cm is not None
        assert hundredths / 100 == cm

    @pytest.mark.parametrize(
        "threshold", [DRY_BELOW_CM, *(band.high for band in BANDS if band.high)]
    )
    @pytest.mark.parametrize("offset", [-0.005, -0.001, 0.004, 0.005])
    def test_either_side_of_each_threshold(
        self, threshold: float, offset: float
    ) -> None:
        """4.995 cm and 5.004 cm (and so on) land where the day's record does."""
        total = threshold + offset
        cm, hundredths = self._day_and_hour([total / 3] * 3 + [0.0] * 21)
        assert hundredths / 100 == cm
        assert band_for(hundredths / 100) == band_for(cm)


@pytest.mark.django_db
class TestCoverage:
    """Only a run most of the grid holds the hours of."""

    def test_a_point_without_the_runs_hours_is_left_out(self) -> None:
        """Ten points on the run, one on an older run, one with none: 10 drawn."""
        for _ in range(10):
            _row([1.0] * WEEK)
        stale = GridPointFactory.create()
        _row([9.0] * WEEK, run=RUN - dt.timedelta(days=1), point=stale)
        payload = hours.hours_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 10
        assert len(payload["snow"]) == 10
        assert [stale.longitude, stale.latitude] not in payload["points"]

    def test_none_under_the_coverage_bar(self) -> None:
        """Eight of ten points: under 90%, so no hours; nine is enough."""
        for _ in range(8):
            _row([1.0] * WEEK)
        GridPointFactory.create_batch(2)
        assert hours.hours_payload(RUN) is None
        assert not hours.is_covered(RUN)
        _row([1.0] * WEEK, point=GridPoint.objects.order_by("-id").first())
        assert hours.is_covered(RUN)
        assert hours.hours_payload(RUN) is not None

    def test_none_with_no_grid(self) -> None:
        """No grid points at all: no hours."""
        assert hours.hours_payload(RUN) is None

    def test_none_for_an_older_run(self) -> None:
        """The rows hold the latest run's hours only; an older run has none."""
        _row([1.0] * WEEK)
        assert hours.hours_payload(RUN - dt.timedelta(days=1)) is None

    def test_a_row_with_no_times_is_left_out(self) -> None:
        """A row of the run with no time list draws no point."""
        for _ in range(9):
            _row([1.0] * WEEK)
        GridHourlyFactory.create(forecast_on=RUN, hours={})
        payload = hours.hours_payload(RUN)
        assert payload is not None
        assert len(payload["points"]) == 9


@pytest.mark.django_db
class TestCache:
    """Built once per state of the run's hours."""

    def test_a_second_read_is_cached_until_the_hours_change(self) -> None:
        """No rows are read again; a rewritten row builds it afresh."""
        row = _row([1.0] * WEEK)
        hours.hours_payload(RUN)
        with CaptureQueriesContext(connection) as warm:
            hours.hours_payload(RUN)
        assert not any(
            "weather_gridpoint" in q["sql"] and "JOIN" in q["sql"]
            for q in warm.captured_queries
        )
        row.hours = {"time": _times(), "snowfall": [2.0] * WEEK}
        row.save()
        assert hours.hours_payload(RUN)["snow"][0][0] == 200  # type: ignore[index]


def _warm_row(
    temperatures: Sequence[float | None], point: GridPoint, *, run: dt.date = RUN
) -> GridHourly:
    """Write one point's hours: dry, with ``temperatures`` at 850 hPa."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    return GridHourlyFactory.create(
        grid_point=point,
        forecast_on=run,
        hours={
            "time": _times(len(temperatures), start),
            "snowfall": [0.0] * len(temperatures),
            "temperature_850hpa": list(temperatures),
        },
    )


def _ramp(slope: float, offset: float = 0.0) -> list[float | None]:
    """Return a week of 850 hPa temperatures rising ``slope`` °C an hour."""
    return [offset + slope * n for n in range(WEEK)]


@pytest.mark.django_db
class TestWarming:
    """The 850 hPa wash: the front detector's own smoothed change."""

    @staticmethod
    def _line(count: int) -> list[GridPoint]:
        """Return ``count`` grid points in a row, about 8 km apart."""
        return [
            GridPointFactory.create(latitude=46.0, longitude=round(7.0 + n * 0.1, 4))
            for n in range(count)
        ]

    def test_it_is_the_detectors_smoothed_change(self) -> None:
        """Each hour equals ``smooth(temperature_changes(...))`` in tenths."""
        points = self._line(3)
        slopes = [0.1, 0.5, -0.3]
        for point, slope in zip(points, slopes, strict=True):
            _warm_row(_ramp(slope), point)
        payload = hours.build_payload(RUN)
        step = settings.FRONT_STEP_HOURS
        axis = hours.time_axis(RUN)
        at = axis[40]
        by_time = {
            when: {
                point.pk: PointHour(slope * axis.index(when), None, None)
                for point, slope in zip(points, slopes, strict=True)
            }
            for when in (at, at - dt.timedelta(hours=step))
        }
        expected = smooth(
            temperature_changes(by_time, at, step),
            grid_adjacency(load_grid()),
            settings.FRONT_SMOOTHING,
        )
        assert [series[40] for series in payload["warming"]] == [
            round(expected[point.pk] * 10) for point in points
        ]
        # The middle point is pulled towards its neighbours, not left alone.
        assert payload["warming"][1][40] != round(0.5 * step * 10)

    def test_ids_not_consecutive_keep_their_own_values(self) -> None:
        """Neighbours are by grid point id, not row position."""
        first, gap, second = self._line(3)
        far = GridPointFactory.create(latitude=50.0, longitude=12.0)
        gap.delete()
        _warm_row(_ramp(0.2), first)
        _warm_row(_ramp(-0.2), far)
        _warm_row(_ramp(0.4), second)
        payload = hours.build_payload(RUN)
        assert payload["points"][2] == [12.0, 50.0]
        # The two remaining line points are ~16 km apart: neighbours, mean 0.3.
        assert payload["warming"][0][10] == 18
        assert payload["warming"][1][10] == 18
        # The far point has no neighbour: its own change, -0.2 x 6 hours.
        assert payload["warming"][2][10] == -12

    def test_a_missing_end_stays_out_of_its_neighbours_mean(self) -> None:
        """A point with a missing hour reads 0 and does not pull its neighbour."""
        lone, beside = self._line(2)
        temperatures = _ramp(1.0)
        temperatures[20] = None
        _warm_row(temperatures, lone)
        _warm_row(_ramp(0.5), beside)
        payload = hours.build_payload(RUN)
        assert payload["warming"][0][20] == 0
        assert payload["warming"][0][26] == 0
        assert payload["warming"][1][20] == 30
        # Both ends held: the two are averaged.
        assert payload["warming"][1][21] == 45

    def test_a_missing_column_is_zero_not_freezing(self) -> None:
        """A row with no 850 hPa temperatures reads 0 everywhere."""
        _row([1.0] * WEEK)
        payload = hours.build_payload(RUN)
        assert payload["warming"] == [[0] * WEEK]

    def test_an_hour_between_snapshots_has_a_value(self) -> None:
        """Every axis hour is computed, not only the snapshot ends."""
        (point,) = self._line(1)
        _warm_row(_ramp(0.25), point)
        payload = hours.build_payload(RUN)
        assert "2026-12-10T09:00:00+00:00" not in payload["snapshots"]
        assert payload["warming"][0][9] == 15

    def test_the_first_steps_hours_are_zero(self) -> None:
        """No earlier hour: the first ``FRONT_STEP_HOURS`` hours read 0."""
        (point,) = self._line(1)
        _warm_row(_ramp(1.0), point)
        series = hours.build_payload(RUN)["warming"][0]
        step = settings.FRONT_STEP_HOURS
        assert series[:step] == [0] * step
        assert series[step] == step * 10
        assert len(series) == WEEK

    @override_settings(FRONT_DELTA_C=2.35)
    def test_delta_tenths_follows_the_setting(self) -> None:
        """The page scales the wash by the detector's own threshold."""
        (point,) = self._line(1)
        _warm_row(_ramp(0.1), point)
        assert hours.build_payload(RUN)["delta_tenths"] == 24

    def test_another_runs_points_are_left_out(self) -> None:
        """A neighbour holding an older run neither shows nor smooths."""
        here, stale = self._line(2)
        _warm_row(_ramp(0.5), here)
        _warm_row(_ramp(-5.0), stale, run=RUN - dt.timedelta(days=1))
        payload = hours.build_payload(RUN)
        assert len(payload["warming"]) == 1
        assert payload["warming"][0][12] == 30

    def test_the_cache_version_is_bumped(self) -> None:
        """The payload gained ``rain`` (SNOW-1697): an old one is never read."""
        assert hours.CACHE_VERSION == "weather-hours:v4"


# The rain tests' point stands at 2,250 m (GridPointFactory's default).
HIGH = 2600.0


def _rain_row(
    precipitation: Sequence[float | None],
    freezing: Sequence[float | None],
    *,
    snowfall: Sequence[float | None] | None = None,
    point: GridPoint | None = None,
) -> GridHourly:
    """Write one point's week of rain hours, from the run's 00:00 UTC."""
    return GridHourlyFactory.create(
        grid_point=point or GridPointFactory.create(),
        forecast_on=RUN,
        hours={
            "time": _times(len(precipitation)),
            "snowfall": list(snowfall or [0.0] * len(precipitation)),
            "precipitation": list(precipitation),
            "freezing_level_height": list(freezing),
        },
    )


def _at(
    hourly: dict[int, float | None], fill: float | None = 0.0
) -> list[float | None]:
    """Return a week of hourly values, ``fill`` except ``{index: value}``."""
    values: list[float | None] = [fill] * WEEK
    for index, value in hourly.items():
        values[index] = value
    return values


def _rain(payload: dict[str, object] | None, row: int = 0) -> str:
    """Return one point's ``rain`` string from a payload."""
    assert payload is not None
    series = payload["rain"]
    assert isinstance(series, list)
    return str(series[row])


@pytest.mark.django_db
class TestRain:
    """The rolling window's rain, by the day's rule (SNOW-1697)."""

    @pytest.mark.parametrize(
        ("hourly", "expected"),
        [
            ({30: 0.99}, "0"),
            ({30: 1.0}, "1"),
            ({30: 0.6, 31: 0.9}, "1"),
            # 0.996 mm rounds once, to 1.00 mm: rain, as the day's record says.
            ({30: 0.332, 31: 0.332, 32: 0.332}, "1"),
        ],
    )
    def test_the_window_needs_1_mm(
        self, hourly: dict[int, float | None], expected: str
    ) -> None:
        """Under 1 mm is dry; 1 mm or more, summed then rounded, is rain."""
        _rain_row(_at(hourly), [HIGH] * WEEK)
        assert _rain(hours.build_payload(RUN))[40] == expected

    def test_snow_water_is_not_rain(self) -> None:
        """5 mm that fell as 3.5 cm of snow leaves no rain."""
        _rain_row(_at({30: 5.0}), [HIGH] * WEEK, snowfall=_at({30: 3.5}))
        assert _rain(hours.build_payload(RUN))[30] == "0"

    @pytest.mark.parametrize(
        ("level", "expected"), [(2000.0, "0"), (2250.0, "0"), (2251.0, "1")]
    )
    def test_the_freezing_level_must_be_above_the_point(
        self, level: float, expected: str
    ) -> None:
        """Below or exactly at the point's 2,250 m is not rain; above is."""
        _rain_row(_at({30: 4.0}), [level] * WEEK)
        assert _rain(hours.build_payload(RUN))[30] == expected

    def test_the_point_is_judged_at_its_own_height(self) -> None:
        """The same hours rain at 1,500 m and not at 3,000 m."""
        low = GridPointFactory.create(elevation_m=1500.0)
        high = GridPointFactory.create(elevation_m=3000.0)
        _rain_row(_at({30: 4.0}), [HIGH] * WEEK, point=low)
        _rain_row(_at({30: 4.0}), [HIGH] * WEEK, point=high)
        payload = hours.build_payload(RUN)
        assert (_rain(payload, 0)[30], _rain(payload, 1)[30]) == ("1", "0")

    def test_a_low_reading_leaves_the_window_24_hours_later(self) -> None:
        """A 1,500 m level at 20:00 holds rain off until 20:00 the next day."""
        _rain_row([2.0] * WEEK, _at({20: 1500.0}, HIGH))
        rain = _rain(hours.build_payload(RUN))
        assert rain[19] == "1"
        assert rain[20:44] == "0" * 24
        # Across midnight: 00:00 on day two still holds 20:00 of day one.
        assert rain[24] == "0"
        assert rain[44] == "1"

    def test_the_first_day_counts_from_midnight(self) -> None:
        """1 mm at 00:00 is rain from that hour to 23:00, then not."""
        _rain_row(_at({0: 1.0}), [HIGH] * WEEK)
        rain = _rain(hours.build_payload(RUN))
        assert rain[:24] == "1" * 24
        assert rain[24] == "0"

    def test_missing_precipitation_counts_as_none(self) -> None:
        """Missing hours add nothing; a window with no figure at all is dry."""
        _rain_row(_at({30: 1.0}, None), [HIGH] * WEEK)
        rain = _rain(hours.build_payload(RUN))
        assert rain[29] == "0"
        assert rain[30] == "1"
        assert rain[54] == "0"

    def test_a_missing_hour_is_not_a_value(self) -> None:
        """An hour the row lacks altogether adds no rain and no level."""
        times = _times()
        del times[30]
        precipitation = [5.0] * (WEEK - 1)
        freezing: list[float | None] = [None] * (WEEK - 1)
        freezing[30] = HIGH  # now 31:00's reading, 30:00 being gone
        GridHourlyFactory.create(
            forecast_on=RUN,
            hours={
                "time": times,
                "snowfall": [0.0] * (WEEK - 1),
                "precipitation": precipitation,
                "freezing_level_height": freezing,
            },
        )
        rain = _rain(hours.build_payload(RUN))
        assert rain[30] == "0"
        assert rain[31] == "1"

    def test_missing_freezing_levels_are_left_out(self) -> None:
        """No level in the window is no rain; one reading above the point is."""
        _rain_row([3.0] * WEEK, _at({60: HIGH}, None))
        rain = _rain(hours.build_payload(RUN))
        assert rain[59] == "0"
        assert rain[60:84] == "1" * 24
        assert rain[84] == "0"


def _records_for(point: GridPoint, week: list[dict[str, object]]) -> None:
    """Write the point's daily records, summarised from the same hours."""
    for offset in range(7):
        day = RUN + dt.timedelta(days=offset)
        summary = summarise_hours(day, week)
        ForecastRecordFactory.create(
            location=None,
            grid_point=point,
            forecast_on=RUN,
            observed_on=day,
            snowfall_cm=summary.snowfall_cm,
            rain_mm=summary.rain_mm,
            freezing_level_min_m=summary.freezing_level_min_m,
        )


def _hour_dicts(
    precipitation: list[float | None],
    freezing: list[float | None],
    snowfall: list[float | None],
) -> list[dict[str, object]]:
    """Return a week of hours as ``summarise_hours`` reads them."""
    return [
        {
            "time": START + dt.timedelta(hours=n),
            "precipitation": precipitation[n],
            "freezing_level_height": freezing[n],
            "snowfall": snowfall[n],
        }
        for n in range(WEEK)
    ]


@pytest.mark.django_db
class TestRainAgreesWithTheDay:
    """At 23:00 the hourly ring is the day's ring (SNOW-1697)."""

    @pytest.mark.parametrize(
        ("precipitation", "freezing", "snowfall"),
        [
            (_at({30: 0.332, 31: 0.332, 32: 0.332}), [HIGH] * WEEK, _at({})),
            (_at({30: 0.33, 31: 0.33, 32: 0.33}), [HIGH] * WEEK, _at({})),
            (_at({30: 3.0}), _at({40: 2250.0}, HIGH), _at({})),
            (_at({30: 3.0}), _at({20: 1500.0}, HIGH), _at({})),
            (_at({30: 3.0, 31: None}), _at({}, None), _at({})),
            (_at({30: 2.0, 31: 1.0}), [HIGH] * WEEK, _at({30: 0.7})),
        ],
    )
    def test_23_00_is_the_days_verdict(
        self,
        precipitation: list[float | None],
        freezing: list[float | None],
        snowfall: list[float | None],
    ) -> None:
        """Each day's 23:00 character is ``rains`` on that day's record."""
        row = _rain_row(precipitation, freezing, snowfall=snowfall)
        week = _hour_dicts(precipitation, freezing, snowfall)
        rain = _rain(hours.build_payload(RUN))
        for offset in range(7):
            summary = summarise_hours(RUN + dt.timedelta(days=offset), week)
            verdict = rains(
                summary.rain_mm,
                summary.freezing_level_min_m,
                row.grid_point.elevation_m,
            )
            assert rain[offset * 24 + 23] == ("1" if verdict else "0")

    def test_points_without_hours_have_no_hourly_ring(self) -> None:
        """Nine points with hours agree with the day; the tenth has no entry."""
        story_points: list[GridPoint] = []
        for n in range(9):
            point = GridPointFactory.create(elevation_m=1500.0 + 150 * n)
            precipitation = _at({30 + n: 0.4 * n, 31: 0.6})
            freezing = _at({}, 1500.0 + 200 * n)
            snowfall = _at({})
            _rain_row(precipitation, freezing, snowfall=snowfall, point=point)
            _records_for(point, _hour_dicts(precipitation, freezing, snowfall))
            story_points.append(point)
        tenth = GridPointFactory.create(elevation_m=1500.0)
        _records_for(tenth, _hour_dicts(_at({30: 5.0}), [HIGH] * WEEK, _at({})))
        payload = hours.hours_payload(RUN)
        assert payload is not None
        story = load_story(RUN)
        friday = RUN + dt.timedelta(days=1)
        assert tenth.pk in story.rain[friday]
        assert [tenth.longitude, tenth.latitude] not in payload["points"]
        assert len(payload["rain"]) == 9
        rings = {
            point.pk: _rain(payload, at)[47] for at, point in enumerate(story_points)
        }
        assert rings == {
            point.pk: "1" if point.pk in story.rain[friday] else "0"
            for point in story_points
        }
        assert "1" in rings.values() and "0" in rings.values()


def _by_point(payload: dict[str, object] | None) -> dict[tuple, tuple]:
    """Return each point's snow, warming and rain, keyed by its coordinates."""
    assert payload is not None
    points = payload["points"]
    assert isinstance(points, list)
    return {
        tuple(coords): (
            payload["snow"][n],  # type: ignore[index]
            payload["warming"][n],  # type: ignore[index]
            payload["rain"][n],  # type: ignore[index]
        )
        for n, coords in enumerate(points)
    }


@pytest.mark.django_db
class TestThroughTheFeed:
    """SNOW-1702: staging's copy of the hours plays the same timeline."""

    def test_snow_warming_and_rain_survive_the_feed(self) -> None:
        """Every point's series, built from the copy, equals production's."""
        for n in range(9):
            point = GridPointFactory.create(
                latitude=46.0, longitude=round(7.0 + n * 0.1, 4), elevation_m=1800.0
            )
            precipitation = _at({30 + n: 0.4 * n + 0.5, 31: 1.2, 80 + n: 2.0})
            freezing = _at({40: 1500.0}, 1900.0 + 50 * n)
            snowfall = _at({30 + n: 0.3 * n, 100: 1.5, 101 + n: 0.25})
            GridHourlyFactory.create(
                grid_point=point,
                forecast_on=RUN,
                hours={
                    "time": _times(),
                    "snowfall": snowfall,
                    "precipitation": precipitation,
                    "freezing_level_height": freezing,
                    "temperature_850hpa": _ramp(0.05 * (n + 1), offset=-8.0 + n),
                    "temperature_2m": [-3.0] * WEEK,
                    "relative_humidity_700hpa": [80.0] * WEEK,
                },
            )
            _records_for(point, _hour_dicts(precipitation, freezing, snowfall))
        before = hours.hours_payload(RUN)
        assert before is not None
        assert any(any(series) for series in before["snow"])
        assert any(any(series) for series in before["warming"])
        assert any("1" in series for series in before["rain"])

        copy_hours_through_feed()

        after = hours.hours_payload(RUN)
        assert after is not None
        assert after["times"] == before["times"]
        assert after["snapshots"] == before["snapshots"]
        assert _by_point(after) == _by_point(before)
