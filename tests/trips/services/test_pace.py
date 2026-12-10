"""
tests/trips/services/test_pace.py — a trip's pace record, and an account's pace.

SNOW-1650. Covers:

  - ``trip_pace_record`` / ``refresh_trip_pace`` on the Verbier recording:
    a record for a timed tour, none for a plan, a write only on change;
  - every writer that changes what the breakdown reads refreshes the
    record inline (``create_tour``, ``replace_trip_line``, ``edit_tour``,
    ``restore_tour``, the terrain walk and the render rebuild);
  - ``backfill_trip_pace_task`` re-reads its row, so a repeat is a no-op;
  - ``recorded_days``: organised trips only, examples left out, one date
    counts once, the latest ten touring days;
  - ``personal_pace``: set by hand, then recorded days once they stand,
    then the textbook rate, with the recorded rate reported either way.
"""

from __future__ import annotations

import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import patch

import pytest

from apps.routes.services.gpx import parse_gpx
from apps.trips.models import Trip
from apps.trips.services.pace import (
    backfill_trip_pace_task,
    own_pace,
    personal_pace,
    recorded_days,
    refresh_trip_pace,
    trip_pace_record,
)
from apps.trips.services.render_tasks import rebuild_trip_render_task
from apps.trips.services.slope import _walk_and_store
from apps.trips.services.tours import edit_tour, restore_tour
from apps.trips.services.trips import attach_recording, create_tour, replace_trip_line
from tests.factories import AccountFactory, TripFactory
from tests.trips.recordings import verbier_trip
from tests.trips.test_services_trips import _timed_gpx
from tests.trips.test_slope import MERIDIAN_TRACK, _grid, _known
from track.pace import PACE_RECORD_VERSION

pytestmark = pytest.mark.django_db

_WALK = "apps.trips.services.slope._worker_sample_trip_slopes"
_LIFTS = "apps.trips.services.trips.enqueue_tour_lift_kinds"


def _record(
    climb_s: float = 3600, climb_m: float = 400, units: float = 6, lifts: int = 0
) -> dict[str, Any]:
    """Return a pace record with one climb sum and no descent."""
    return {
        "v": PACE_RECORD_VERSION,
        "lifts": lifts,
        "climb": {"units": units, "seconds": climb_s, "metres": climb_m},
        "descent": {"units": 0.0, "seconds": 0.0, "metres": 0.0},
    }


def _day(account: Any, day: int, **record: Any) -> Trip:
    """Return a trip the account organised on 1 + ``day`` Feb, with a record."""
    return TripFactory.create(
        created_by=account.user,
        date=datetime.date(2026, 2, 1) + datetime.timedelta(days=day),
        pace=_record(**record),
    )


def _unrecorded_trip() -> Trip:
    """Return the Verbier trip with its record cleared, as before SNOW-1650."""
    trip = verbier_trip()
    Trip.objects.filter(pk=trip.pk).update(pace=None)
    return trip


class TestTripRecord:
    """The record a trip's recording holds, and when it is written."""

    def test_a_recorded_tour_has_a_record(self) -> None:
        """The Verbier day: its lift rides and a climb that counts."""
        record = trip_pace_record(verbier_trip())
        assert record is not None
        assert record["v"] == PACE_RECORD_VERSION
        assert record["lifts"] > 0
        assert record["climb"]["seconds"] > 0
        assert record["climb"]["metres"] >= 100

    def test_a_plan_has_none(self) -> None:
        """A line with no times holds no pace."""
        assert trip_pace_record(TripFactory.create()) is None

    def test_refresh_writes_only_on_change(self) -> None:
        """The first refresh stores it; the second finds nothing to write."""
        trip = verbier_trip()
        record = refresh_trip_pace(trip)
        trip.refresh_from_db()
        assert trip.pace == record
        with patch.object(Trip.objects, "filter") as write:
            assert refresh_trip_pace(trip) == record
        write.assert_not_called()


class TestWritersRefresh:
    """Each writer that moves what the breakdown reads refreshes inline."""

    def test_create_tour_stores_the_record(self) -> None:
        """An upload with times is a tour with its pace record."""
        user = AccountFactory.create().user
        with patch(_WALK), patch(_LIFTS):
            tour = create_tour(user, parse_gpx(_timed_gpx()))
        tour.refresh_from_db()
        assert tour.pace is not None

    def test_replace_trip_line_follows_the_file(self) -> None:
        """A timed file gives a plan a record; an untimed one takes it away."""
        plan = TripFactory.create()
        with patch(_WALK), patch(_LIFTS):
            trip = replace_trip_line(plan, parse_gpx(_timed_gpx()))
        trip.refresh_from_db()
        assert trip.pace is not None

    def test_add_to_rebuilds_the_record_on_the_target(self) -> None:
        """Add to moves the recording; the target gets its own record."""
        source = verbier_trip()
        plan = TripFactory.create(
            created_by=source.created_by, date=source.date, duration=None
        )
        assert plan.pace is None
        with patch(_WALK), patch(_LIFTS):
            trip = attach_recording(source.created_by, source, plan)
        trip.refresh_from_db()
        assert trip.pace is not None
        assert trip.pace == trip_pace_record(trip)

    def test_edit_and_restore_refresh(self) -> None:
        """A cut and its Restore each refresh the tour's record."""
        points = [
            [7.0, 46.0 + index * 0.001, 1000.0 + index * 10, index * 60]
            for index in range(11)
        ]
        tour = TripFactory.create(
            tour=True, points=points, point_count=len(points), timing=None
        )
        target = "apps.trips.services.tours.refresh_trip_pace"
        with patch(_WALK), patch(target) as refresh:
            edit_tour(tour.created_by, tour.uuid, side="start", cut_m=300.0)
            restore_tour(tour.created_by, tour.uuid)
        assert refresh.call_count == 2
        assert all(call.args[0].pk == tour.pk for call in refresh.call_args_list)

    def test_render_rebuild_refreshes(self) -> None:
        """A rebuilt render can move a lift ride, so the record follows."""
        trip = TripFactory.create(track_render=None)
        target = "apps.trips.services.render_tasks.refresh_trip_pace"
        with patch(target) as refresh:
            rebuild_trip_render_task.call(trip.pk)
        refresh.assert_called_once()
        assert refresh.call_args.args[0].pk == trip.pk

    def test_terrain_walk_refreshes(self) -> None:
        """The record reads the terrain's heights, so a stored walk refreshes."""
        tour = TripFactory.create(tour=True, points=MERIDIAN_TRACK, slope_samples=None)
        with (
            patch(
                "apps.routes.services.slope_segments.load_grid", return_value=_grid()
            ),
            patch("track.slope_samples.sample_slope", return_value=_known(34.0)),
            patch("apps.trips.services.slope.refresh_trip_pace") as refresh,
        ):
            assert _walk_and_store(tour) == "sampled"
        refresh.assert_called_once_with(tour)


class TestBackfillTask:
    """The backfill task gives one trip its record, once."""

    def test_records_then_skips(self) -> None:
        """A recorded trip gets its record; a second run does nothing."""
        trip = _unrecorded_trip()
        assert backfill_trip_pace_task.call(trip.pk) == "recorded"
        trip.refresh_from_db()
        assert trip.pace is not None
        assert backfill_trip_pace_task.call(trip.pk) is None

    def test_untimed_and_gone(self) -> None:
        """A trip with a start but no times answers untimed; a gone one, None."""
        trip = TripFactory.create(
            started_at=datetime.datetime(2026, 2, 1, 8, tzinfo=datetime.UTC)
        )
        assert backfill_trip_pace_task.call(trip.pk) == "untimed"
        assert backfill_trip_pace_task.call(999_999) is None

    def test_the_row_is_locked_while_it_is_refreshed(self) -> None:
        """Read with select_for_update, so an edit cannot land in between."""
        trip = _unrecorded_trip()
        with patch(
            "apps.trips.services.pace.Trip.objects.select_for_update",
            wraps=Trip.objects.select_for_update,
        ) as locked:
            assert backfill_trip_pace_task.call(trip.pk) == "recorded"
        locked.assert_called_once()


class TestRecordedDays:
    """Which days an account's pace reads."""

    def test_only_trips_the_account_organised(self) -> None:
        """Another organiser's trips, and example trips, are not yours."""
        account = AccountFactory.create()
        _day(account, 0)
        TripFactory.create(date=datetime.date(2026, 2, 2), pace=_record())
        TripFactory.create(
            created_by=account.user,
            date=datetime.date(2026, 2, 3),
            pace=_record(),
            example=True,
        )
        assert len(recorded_days(account)) == 1

    def test_one_date_counts_once(self) -> None:
        """Two trips on one date merge into one day."""
        account = AccountFactory.create()
        _day(account, 0)
        _day(account, 0, climb_m=200)
        days = recorded_days(account)
        assert len(days) == 1
        assert days[0]["climb"]["metres"] == 600

    def test_latest_ten_touring_days(self) -> None:
        """Twelve days read as the latest ten; a piste day takes no place."""
        account = AccountFactory.create()
        for day in range(12):
            _day(account, day)
        _day(account, 20, climb_s=0, climb_m=0, units=0, lifts=4)
        days = recorded_days(account)
        assert len(days) == 10
        assert all(day["lifts"] == 0 for day in days)


class TestPersonalPace:
    """Set by hand, then recorded once it stands, then the textbook."""

    def test_default_with_no_days(self) -> None:
        """No days, nothing set: M4 up, M10 down."""
        pace = personal_pace(AccountFactory.create())
        assert pace["up"] == {
            "munter": 4.0,
            "m_per_h": 270,
            "source": "default",
            "days": 0,
            "recorded": None,
        }
        assert pace["down"]["munter"] == 10.0
        assert pace["down"]["source"] == "default"

    def test_one_day_does_not_stand(self) -> None:
        """One day is counted but is not yet a pace."""
        account = AccountFactory.create()
        _day(account, 0, climb_m=1500)
        up = personal_pace(account)["up"]
        assert up["source"] == "default"
        assert up["days"] == 1
        assert up["recorded"] is None

    def test_recorded_days_once_they_stand(self) -> None:
        """Two days of 400 m an hour read M6.0 at 400 m/h."""
        account = AccountFactory.create()
        _day(account, 0)
        _day(account, 1)
        up = personal_pace(account)["up"]
        assert up["source"] == "days"
        assert (up["munter"], up["m_per_h"], up["days"]) == (6.0, 400, 2)
        assert up["recorded"]["stands"]

    def test_set_by_hand_wins_and_keeps_the_recorded_rate(self) -> None:
        """Your own rate wins; the recorded one stays for "Use my days"."""
        account = AccountFactory.create(pace_up_munter=Decimal("3.5"))
        _day(account, 0)
        _day(account, 1)
        up = personal_pace(account)["up"]
        assert (up["munter"], up["m_per_h"], up["source"]) == (3.5, 230, "yours")
        assert up["recorded"]["munter"] == 6.0
        assert personal_pace(account)["down"]["source"] == "default"


class TestOwnPace:
    """The rates a reader's estimates use: their own, never the default."""

    def test_signed_out_and_staff(self) -> None:
        """No Account, no pace."""
        from django.contrib.auth.models import AnonymousUser

        from tests.factories import UserFactory

        assert own_pace(AnonymousUser()) is None
        assert own_pace(UserFactory.create(is_staff=True)) is None

    def test_default_is_not_yours(self) -> None:
        """The textbook rate times nothing."""
        assert own_pace(AccountFactory.create().user) is None

    def test_set_or_recorded(self) -> None:
        """A set Up rate, or recorded days that stand, give a pace."""
        account = AccountFactory.create(pace_up_munter=Decimal("3.7"))
        assert own_pace(account.user) == {"up": 3.7, "down": 10.0}
        recorded = AccountFactory.create()
        _day(recorded, 0)
        _day(recorded, 1)
        assert own_pace(recorded.user) == {"up": 6.0, "down": 10.0}
