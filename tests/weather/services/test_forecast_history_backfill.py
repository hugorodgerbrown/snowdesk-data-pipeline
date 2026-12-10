"""
tests/weather/services/test_forecast_history_backfill.py — the forecast history plan (SNOW-1646).

``plan_history`` yields one unit per owner per window, grid points before
locations and newest window first; clips each window to the day before the
owner's first live run; skips an owner whose window is already backfilled;
stops before the unit that would pass the budget; and narrows to
``--floor`` / ``--until``. Each unit weighs what its request costs.
"""

from __future__ import annotations

import datetime

import pytest

from apps.locations.models import Location
from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_history_backfill import (
    GRID,
    LOCATION,
    WINDOWS,
    first_live_runs,
    is_done,
    plan_history,
    windows,
)
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    LocationFactory,
    ResortLocationFactory,
)

NEWEST, MIDDLE, OLDEST = WINDOWS


def _backfilled_day(point: object, day: datetime.date) -> ForecastRecord:
    """Create a grid point's backfilled day-itself (lead 0) record on ``day``."""
    return ForecastRecordFactory.create(
        location=None,
        grid_point=point,
        forecast_on=day,
        observed_on=day,
        source=ForecastRecord.Source.BACKFILL,
    )


def active_location() -> Location:
    """Return a location ``Location.objects.active()`` reaches: a resort's link."""
    location = LocationFactory.create()
    ResortLocationFactory.create(location=location)
    assert Location.objects.active().filter(pk=location.pk).exists()
    return location


def test_the_windows_are_the_three_the_user_scope_names() -> None:
    """Newest first: 1 Nov–8 Dec 2026, then the two winters' Dec–Apr."""
    assert WINDOWS == (
        (datetime.date(2026, 11, 1), datetime.date(2026, 12, 8)),
        (datetime.date(2025, 12, 1), datetime.date(2026, 4, 30)),
        (datetime.date(2024, 12, 1), datetime.date(2025, 4, 30)),
    )


def test_floor_and_until_narrow_the_windows() -> None:
    """A window outside the range drops; one straddling it is clipped."""
    assert windows(datetime.date(2026, 3, 1), datetime.date(2026, 11, 10)) == [
        (datetime.date(2026, 11, 1), datetime.date(2026, 11, 10)),
        (datetime.date(2026, 3, 1), datetime.date(2026, 4, 30)),
    ]


@pytest.mark.django_db
class TestPlanHistory:
    """The units one run buys."""

    def test_grid_first_then_locations_newest_window_first(self) -> None:
        """Each owner gets one unit per window; grid before location."""
        point = GridPointFactory.create()
        location = active_location()
        units = list(plan_history(budget=None))
        assert [(u.kind, u.pk, u.start, u.end) for u in units] == [
            (GRID, point.pk, *NEWEST),
            (GRID, point.pk, *MIDDLE),
            (GRID, point.pk, *OLDEST),
            (LOCATION, location.pk, *NEWEST),
            (LOCATION, location.pk, *MIDDLE),
            (LOCATION, location.pk, *OLDEST),
        ]

    def test_each_unit_weighs_its_request(self) -> None:
        """151 days: 4.7 × 151/14 for a grid point, 4.3 × 151/14 a location."""
        GridPointFactory.create()
        active_location()
        units = list(plan_history(budget=None, floor=MIDDLE[0], until=MIDDLE[1]))
        assert [round(u.weight, 2) for u in units] == [
            round(4.7 * 151 / 14, 2),
            round(4.3 * 151 / 14, 2),
        ]

    def test_an_inactive_location_is_not_planned(self) -> None:
        """A bare location is fetched by nobody, so it has no history to buy."""
        LocationFactory.create()
        assert list(plan_history(budget=None)) == []

    def test_a_window_ends_the_day_before_the_first_live_run(self) -> None:
        """Live records from 20 Nov: the newest window stops on 19 Nov."""
        point = GridPointFactory.create()
        ForecastRecordFactory.create(
            location=None,
            grid_point=point,
            forecast_on=datetime.date(2026, 11, 20),
            observed_on=datetime.date(2026, 11, 22),
        )
        assert first_live_runs(GRID) == {point.pk: datetime.date(2026, 11, 20)}
        newest = next(iter(plan_history(budget=None, kinds=[GRID])))
        assert (newest.start, newest.end) == (
            datetime.date(2026, 11, 1),
            datetime.date(2026, 11, 19),
        )

    def test_a_window_wholly_after_the_first_live_run_is_skipped(self) -> None:
        """Live records from 1 Nov leave nothing of the newest window."""
        location = active_location()
        ForecastRecordFactory.create(
            location=location, forecast_on=datetime.date(2026, 11, 1)
        )
        starts = [u.start for u in plan_history(budget=None, kinds=[LOCATION])]
        assert starts == [MIDDLE[0], OLDEST[0]]

    def test_a_done_window_is_not_planned_again(self) -> None:
        """Backfilled lead-0 records on both ends of a window mark it done."""
        point = GridPointFactory.create()
        for day in MIDDLE:
            _backfilled_day(point, day)
        assert is_done(GRID, point.pk, *MIDDLE)
        assert not is_done(GRID, point.pk, *OLDEST)
        starts = [u.start for u in plan_history(budget=None, kinds=[GRID])]
        assert starts == [NEWEST[0], OLDEST[0]]

    def test_a_narrower_run_does_not_mark_the_whole_window_done(self) -> None:
        """A --floor 1 Jan run holds Jan–Apr only: Dec–Apr is planned again."""
        point = GridPointFactory.create()
        _backfilled_day(point, datetime.date(2026, 1, 1))
        _backfilled_day(point, MIDDLE[1])
        assert is_done(GRID, point.pk, datetime.date(2026, 1, 1), MIDDLE[1])
        assert not is_done(GRID, point.pk, *MIDDLE)
        starts = [u.start for u in plan_history(budget=None, kinds=[GRID])]
        assert MIDDLE[0] in starts

    def test_a_live_record_does_not_mark_a_window_done(self) -> None:
        """Only a backfilled record proves the unit ran."""
        location = active_location()
        ForecastRecordFactory.create(
            location=location,
            forecast_on=datetime.date(2026, 12, 9),
            observed_on=datetime.date(2026, 12, 10),
        )
        assert not is_done(LOCATION, location.pk, *NEWEST)

    def test_the_budget_stops_the_plan_before_the_unit_that_passes_it(self) -> None:
        """64 buys the 38-day window (12.8) and a winter (50.7); 60 only the first."""
        GridPointFactory.create()
        units = list(plan_history(budget=64.0))
        assert [u.start for u in units] == [NEWEST[0], MIDDLE[0]]
        assert list(plan_history(budget=60.0)) == units[:1]
        assert list(plan_history(budget=0.0)) == []

    def test_the_kinds_select_the_owners(self) -> None:
        """--grid-only and --locations-only plan one kind."""
        GridPointFactory.create()
        active_location()
        assert {u.kind for u in plan_history(budget=None, kinds=[GRID])} == {GRID}
        assert {u.kind for u in plan_history(budget=None, kinds=[LOCATION])} == {
            LOCATION
        }

    def test_the_label_names_the_owner(self) -> None:
        """The countdown reads the owner's own to_string."""
        point = GridPointFactory.create()
        unit = next(iter(plan_history(budget=None)))
        point.refresh_from_db()
        assert unit.label == point.to_string()
