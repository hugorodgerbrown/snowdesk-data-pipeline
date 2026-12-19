"""
tests/weather_site/test_hours.py — the timeline's hour-by-hour snow (SNOW-1693).

``services/hours.py``: the rolling 24-hour window and its first day from
00:00, a missing hour counted as 0, the 23:00 value equal to the day's
``snowfall_cm`` and in the same band either side of every threshold, a
point without the run's hours left out, nothing under the coverage bar or
for an older run, and the payload's shape, order and cache.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.weather.models import GridHourly, GridPoint
from apps.weather.services.forecast_record import summarise_hours
from apps.weather_site.services import hours
from apps.weather_site.services.map_layers import BANDS, DRY_BELOW_CM, band_for
from tests.factories import GridHourlyFactory, GridPointFactory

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
        assert set(payload) == {"run", "times", "snapshots", "points", "snow"}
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
