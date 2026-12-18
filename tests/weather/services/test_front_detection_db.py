"""
tests/weather/services/test_front_detection_db.py — fronts read from and written to the database (SNOW-1676).

Covers ``load_run_hours``, ``reconcile_fronts``, ``detect_fronts`` and the
storm link: with mixed runs only the requested run's ``GridHourly`` rows
are read; missing hours drop their points; a missing run raises
``RunMissing`` and leaves the stored fronts untouched; reconciling is
idempotent and removes stale rows; a refined run that goes from some
fronts to none writes ``FrontRun(fronts_found=0)`` and deletes the old
ones; a full forecast week finds fronts on days 5–7, where no storm is, so
``storms_for_front`` returns nothing; and the link functions match and
miss by run, day and country. The pure rules are in
``test_front_detection.py``.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any

import pytest

from apps.weather.models import Front, FrontRun, GridPoint
from apps.weather.services.front_detection import (
    FrontParameters,
    RunMissing,
    detect_fronts,
    fronts_for_storm,
    latest_run,
    load_run_hours,
    reconcile_fronts,
    storms_for_front,
)
from apps.weather.services.grid_areas import KM_PER_DEGREE
from tests.factories import (
    FrontFactory,
    GridHourlyFactory,
    GridPointFactory,
    StormCandidateFactory,
)

RUN = datetime.date(2026, 12, 18)
MIDNIGHT = datetime.datetime(2026, 12, 18, tzinfo=datetime.UTC)
PARAMETERS = FrontParameters(delta_c=1.6, smoothing=0, area_points=2, step_hours=6)

LAT_STEP = round(15 / KM_PER_DEGREE, 4)


def _at(hours: int) -> datetime.datetime:
    """Return the time ``hours`` after the run's midnight."""
    return MIDNIGHT + datetime.timedelta(hours=hours)


def _column(count: int, country: str = "CH") -> list[GridPoint]:
    """Make ``count`` grid points in a north-south line, 15 km apart."""
    return [
        GridPointFactory.create(
            latitude=round(46.0 + n * LAT_STEP, 4), longitude=7.0, country=country
        )
        for n in range(count)
    ]


def _hours(
    temperatures: Mapping[int, float | None],
    *,
    run: datetime.date = RUN,
    last: int = 12,
) -> dict[str, Any]:
    """Return a GridHourly ``hours`` blob, 6-hourly up to ``last`` hours.

    ``temperatures`` maps an hour after the run's midnight to its 850 hPa
    temperature; any other hour is 0 °C. The wind is calm throughout.
    """
    midnight = datetime.datetime.combine(run, datetime.time(), tzinfo=datetime.UTC)
    times = [midnight + datetime.timedelta(hours=h) for h in range(0, last + 1, 6)]
    offsets = range(0, last + 1, 6)
    return {
        "time": [t.isoformat() for t in times],
        "temperature_850hpa": [temperatures.get(h, 0.0) for h in offsets],
        "wind_direction_700hpa": [None for _ in offsets],
        "wind_speed_700hpa": [None for _ in offsets],
    }


def _warming(points: list[GridPoint], *, at: int = 6, run: datetime.date = RUN) -> None:
    """Give each point a run that warms by 3 °C in the snapshot ending at ``at``."""
    for point in points:
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=run,
            hours=_hours(
                {h: (3.0 if h >= at else 0.0) for h in range(0, 13, 6)}, run=run
            ),
        )


@pytest.mark.django_db
class TestLoadRunHours:
    """Which rows and hours are read."""

    def test_only_the_requested_run_is_read(self) -> None:
        """A point still holding yesterday's run takes no part."""
        today = _column(2)
        _warming(today)
        stale = GridPointFactory.create(latitude=46.0, longitude=7.2, country="AT")
        GridHourlyFactory.create(
            grid_point=stale,
            forecast_on=RUN - datetime.timedelta(days=1),
            hours=_hours({6: 9.0}, run=RUN - datetime.timedelta(days=1)),
        )
        hours, read = load_run_hours(RUN, 6)
        assert read == 2
        assert all(stale.pk not in points for points in hours.values())
        detection = detect_fronts(RUN, parameters=PARAMETERS)
        assert [front.countries for front in detection.found] == [["CH"]]

    def test_off_step_hours_are_not_kept(self) -> None:
        """An hour that is not a step after midnight is never a snapshot."""
        [point] = _column(1)
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=RUN,
            hours={
                "time": [_at(0).isoformat(), _at(1).isoformat(), _at(6).isoformat()],
                "temperature_850hpa": [0.0, 5.0],
            },
        )
        hours, _read = load_run_hours(RUN, 6)
        assert sorted(hours) == [_at(0), _at(6)]
        # The column is shorter than the times: the last hour has none.
        assert hours[_at(6)][point.pk].temperature_850_c is None

    def test_missing_hours_drop_their_points(self) -> None:
        """A point with no temperature six hours before has no change."""
        points = _column(3)
        _warming(points[:2])
        GridHourlyFactory.create(
            grid_point=points[2],
            forecast_on=RUN,
            hours=_hours({0: None, 6: 3.0}),
        )
        [front] = detect_fronts(RUN, parameters=PARAMETERS).found
        assert len(front.points) == 2

    def test_a_row_without_times_reads_nothing(self) -> None:
        """A row holding no hours still counts as read, with no change."""
        [point] = _column(1)
        GridHourlyFactory.create(grid_point=point, forecast_on=RUN, hours={})
        assert load_run_hours(RUN, 6) == ({}, 1)


@pytest.mark.django_db
class TestDetectAndReconcile:
    """Writing a run's fronts."""

    def test_a_missing_run_raises_and_leaves_fronts_untouched(self) -> None:
        """No rows for the run: RunMissing, nothing written or removed."""
        held = FrontFactory.create(forecast_on=RUN)
        with pytest.raises(RunMissing):
            detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert list(Front.objects.all()) == [held]
        assert not FrontRun.objects.exists()

    def test_a_run_with_no_usable_hours_raises_and_leaves_fronts_untouched(
        self,
    ) -> None:
        """Rows for the run but no times on them: RunMissing, not a calm run."""
        GridHourlyFactory.create(
            grid_point=GridPointFactory.create(), forecast_on=RUN, hours={}
        )
        held = FrontFactory.create(forecast_on=RUN)
        with pytest.raises(RunMissing):
            detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert list(Front.objects.all()) == [held]
        assert not FrontRun.objects.exists()

    def test_a_run_with_no_temperatures_raises_and_leaves_fronts_untouched(
        self,
    ) -> None:
        """Times on the step grid but every 850 hPa value missing: RunMissing."""
        for point in _column(3):
            GridHourlyFactory.create(
                grid_point=point,
                forecast_on=RUN,
                hours=_hours({h: None for h in range(0, 13, 6)}),
            )
        held = FrontFactory.create(forecast_on=RUN)
        with pytest.raises(RunMissing):
            detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert list(Front.objects.all()) == [held]
        assert not FrontRun.objects.exists()

    def test_a_dry_run_writes_nothing(self) -> None:
        """Without commit, the fronts are found but not stored."""
        _warming(_column(2))
        detection = detect_fronts(RUN, parameters=PARAMETERS)
        assert len(detection.found) == 1
        assert not Front.objects.exists()
        assert not FrontRun.objects.exists()

    def test_reconcile_is_idempotent_and_removes_stale_rows(self) -> None:
        """A re-run changes nothing; a front the run no longer has goes."""
        _warming(_column(2))
        first = detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        [front] = Front.objects.all()
        assert front.kind == Front.Kind.WARM
        assert front.valid_from == _at(0)
        assert front.valid_to == _at(6)
        assert front.points == [[46.0, 7.0], [round(46.0 + LAT_STEP, 4), 7.0]]
        assert (front.anchor_latitude, front.anchor_longitude) == (46.0, 7.0)
        assert front.mean_change_c == 3.0
        assert first.by_kind() == {"WARM": 1, "COLD": 0, "OCCLUDED": 0}

        again = detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert again.removed == 0
        assert list(Front.objects.all()) == [front]

        stale = FrontFactory.create(forecast_on=RUN)
        other_run = FrontFactory.create(forecast_on=RUN - datetime.timedelta(days=1))
        assert reconcile_fronts(RUN, again.found, commit=False) == 1
        assert Front.objects.filter(pk=stale.pk).exists()
        assert reconcile_fronts(RUN, again.found, commit=True) == 1
        assert not Front.objects.filter(pk=stale.pk).exists()
        assert Front.objects.filter(pk=other_run.pk).exists()
        assert FrontRun.objects.get(forecast_on=RUN).fronts_found == 1

    def test_a_refined_run_with_no_fronts_marks_zero_and_deletes(self) -> None:
        """From some fronts to none: FrontRun(fronts_found=0), the old ones gone."""
        points = _column(2)
        _warming(points)
        detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert Front.objects.count() == 1
        for point in points:
            point.hourly_forecast.hours = _hours({})
            point.hourly_forecast.save()
        detection = detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        assert detection.found == []
        assert detection.removed == 1
        assert not Front.objects.exists()
        assert FrontRun.objects.get(forecast_on=RUN).fronts_found == 0

    def test_latest_run(self) -> None:
        """The newest run any point holds; None with no hours at all."""
        assert latest_run() is None
        points = _column(2)
        GridHourlyFactory.create(grid_point=points[0], forecast_on=RUN)
        GridHourlyFactory.create(
            grid_point=points[1], forecast_on=RUN - datetime.timedelta(days=1)
        )
        assert latest_run() == RUN


@pytest.mark.django_db
class TestAWeekWithoutStorms:
    """Fronts on every day of the forecast, stormy or not."""

    def test_fronts_on_days_five_to_seven_match_no_storm(self) -> None:
        """A front each day of days 5-7 is stored; the only storm is days 2-3."""
        points = _column(2)
        last = 7 * 24 - 6
        # A 3 °C step at 06:00 on each of days 5, 6 and 7 (leads 4-6).
        steps = [lead * 24 + 6 for lead in (4, 5, 6)]
        temperatures = {
            h: 3.0 * sum(1 for step in steps if h >= step)
            for h in range(0, last + 1, 6)
        }
        for point in points:
            GridHourlyFactory.create(
                grid_point=point, forecast_on=RUN, hours=_hours(temperatures, last=last)
            )
        StormCandidateFactory.create(
            forecast_on=RUN,
            first_day=RUN + datetime.timedelta(days=1),
            last_day=RUN + datetime.timedelta(days=2),
            countries=["CH"],
        )
        detect_fronts(RUN, parameters=PARAMETERS, commit=True)
        days = sorted(
            front.valid_to.astimezone(datetime.UTC).date()
            for front in Front.objects.all()
        )
        assert days == [RUN + datetime.timedelta(days=lead) for lead in (4, 5, 6)]
        for front in Front.objects.all():
            assert storms_for_front(front) == []


@pytest.mark.django_db
class TestStormLink:
    """Same run, the valid_to day inside the storm, and a shared country."""

    def _storm(self) -> Any:
        """A storm of the run over AT and CH, on days one and two."""
        return StormCandidateFactory.create(
            forecast_on=RUN,
            first_day=RUN + datetime.timedelta(days=1),
            last_day=RUN + datetime.timedelta(days=2),
            countries=["AT", "CH"],
        )

    def _front(self, **kwargs: Any) -> Front:
        """A front of the run ending at noon on day two, in CH."""
        valid_to = kwargs.pop(
            "valid_to",
            datetime.datetime.combine(
                RUN + datetime.timedelta(days=2), datetime.time(12), tzinfo=datetime.UTC
            ),
        )
        return FrontFactory.create(
            forecast_on=kwargs.pop("forecast_on", RUN),
            valid_to=valid_to,
            countries=kwargs.pop("countries", ["CH"]),
            **kwargs,
        )

    def test_a_match_both_ways(self) -> None:
        """A front in CH on day two crosses the AT/CH storm, and back."""
        storm = self._storm()
        front = self._front()
        assert storms_for_front(front) == [storm]
        assert fronts_for_storm(storm) == [front]

    def test_the_last_snapshot_of_a_day_ends_on_the_next(self) -> None:
        """valid_to at midnight after the storm's last day is outside it."""
        storm = self._storm()
        front = self._front(
            valid_to=datetime.datetime.combine(
                storm.last_day + datetime.timedelta(days=1),
                datetime.time(),
                tzinfo=datetime.UTC,
            )
        )
        assert storms_for_front(front) == []
        assert fronts_for_storm(storm) == []

    @pytest.mark.parametrize(
        "change",
        [
            {"forecast_on": RUN - datetime.timedelta(days=1)},
            {"countries": ["FR"]},
            {"countries": []},
            {
                "valid_to": datetime.datetime(2026, 12, 22, 6, tzinfo=datetime.UTC),
            },
        ],
    )
    def test_a_miss(self, change: dict[str, Any]) -> None:
        """Another run, no shared country, or another day: no link."""
        storm = self._storm()
        front = self._front(**change)
        assert storms_for_front(front) == []
        assert fronts_for_storm(storm) == []
