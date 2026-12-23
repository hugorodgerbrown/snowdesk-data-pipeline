"""
tests/suunto/test_workout_import.py — Suunto workouts arrive as trips (SNOW-1652).

The Suunto client is a mock (``SuuntoClient`` patched where the import
builds it), and the FIT it hands back is built in memory by
tests/routes/fit_files.py.

import_suunto_workout:
  a workout becomes a tour with the watch's times and figures, linked in
    the ledger, and the row's last import time is set;
  a same-day plan is left untouched;
  deleted, then caught up, it is not imported again;
  a concurrent claim makes one trip; an IntegrityError that is not the
    ledger's propagates;
  a failure after the trip is written rolls the trip and the ledger back
    together, and a retry then imports it;
  an expired token is refreshed first; a refused one removes the
    connection; an outage opens the breaker and raises;
  the switch off, the flag off and an open breaker import nothing; a FIT
    with no track is claimed with no trip; a reader already organising 25
    trips still gets the workout (SNOW-1737).

SNOW-1670, "Import old trips":
  older_workouts keeps snow sports only, pages past 50, reads a 365-day
    window ending at ``until`` (never before OLDER_FLOOR), sorts newest
    first whatever Suunto's order, and marks a ledger row with a trip as
    in Snowdesk and one whose trip was deleted as not;
  a chosen import comes in with the switch off and before import_since,
    still respects the flag and a live ledger row, comes in for a reader
    already organising 25 trips (SNOW-1737), and a deleted-trip key comes
    in again with the unique key holding;
  _connection_to_import passes a null-trip row only when chosen;
  queue_chosen runs one thread inline and enqueues each key otherwise.

SNOW-1717, workout_line (a route to look at before choosing):
  returns the drawing: geometry, legs and bounds, and no slope;
  a FIT with no track is an answer, cached like a drawing; an unreadable
    FIT and a Suunto failure raise, and the next call downloads again;
  two readers of one key each download and get their own;
  a 429 opens the breaker, an outage does not, and an open breaker raises
    without a call; a refused sign-in raises SuuntoAuthExpired;
  no ledger row and no trip is written.

valid_signature, workout_from and the activity list:
  the signature is lower-case hex HMAC-SHA256 of the body; a non-ASCII
    one is refused, not an error;
  a workout's startTime is epoch milliseconds, in UTC;
  the default activity list is the five snow sports.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.db import IntegrityError
from django.utils import timezone
from waffle.testutils import override_flag

from apps.core.command_tasks import back_off, backing_off
from apps.suunto import workout_import
from apps.suunto.activities import SNOW_ACTIVITY_IDS
from apps.suunto.client import SuuntoAuthExpired, SuuntoError, SuuntoTokens
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from apps.suunto.workout_import import (
    OLDER_FLOOR,
    _connection_to_import,
    _enqueue_chosen_then_close,
    _enqueue_then_close,
    _runs_inline,
    has_live_import,
    import_suunto_workout,
    older_workouts,
    queue_chosen,
    queue_import,
    valid_signature,
    workout_from,
    workout_line,
)
from apps.trips.models import Trip
from tests.factories import TripFactory
from tests.routes.fit_files import fit_activity
from tests.suunto.factories import (
    SuuntoConnectionFactory,
    SuuntoImportedWorkoutFactory,
)

_SINCE = datetime(2026, 12, 12, 7, 0, tzinfo=UTC)
_START = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)

# Four points twenty minutes apart, climbing north up a valley.
_POINTS = [
    (7.0, 46.0 + index * 0.01, 1000.0 + index * 50, index * 1200) for index in range(4)
]


def _fit(start: datetime = _START) -> bytes:
    """Return the test workout as Suunto would export it."""
    return fit_activity(_POINTS, start=start)


@pytest.fixture(autouse=True)
def _flag_on(db: None) -> Iterator[None]:
    """Turn the import flag on, as each test's default."""
    with override_flag("suunto_workout_import", active=True):
        yield


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """Patch the Suunto client the import builds; it exports the workout."""
    instance = MagicMock()
    instance.export_fit.return_value = _fit()
    with patch("apps.suunto.workout_import.SuuntoClient", return_value=instance):
        yield instance


@pytest.fixture
def connection() -> SuuntoConnection:
    """A connection with the switch on since before the workout."""
    return SuuntoConnectionFactory.create(
        access="live", import_enabled=True, import_since=_SINCE
    )


@pytest.mark.django_db
class TestImport:
    """One workout, one tour."""

    def test_a_workout_becomes_a_tour(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        uuid = import_suunto_workout.call(connection.pk, "wk-1")
        assert uuid is not None

        trip = Trip.objects.get(uuid=uuid)
        assert trip.created_by_id == connection.user_id
        assert trip.started_at == _START
        assert trip.finished_at == _START + timedelta(hours=1)
        assert trip.has_happened
        assert trip.distance_m == pytest.approx(3335.85, abs=1)
        assert trip.ascent_m == pytest.approx(150.0)
        assert trip.gpx_creator == "Suunto"
        row = SuuntoImportedWorkout.objects.get(workout_key="wk-1")
        assert row.trip_id == trip.pk
        connection.refresh_from_db()
        assert connection.last_imported_at is not None
        client.export_fit.assert_called_once_with("live", "wk-1")

    def test_a_same_day_plan_is_left_alone(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        plan = TripFactory.create(
            created_by=connection.user, date=_START.date(), name="Mont Fort"
        )

        uuid = import_suunto_workout.call(connection.pk, "wk-1")

        plan.refresh_from_db()
        assert plan.started_at is None
        assert plan.name == "Mont Fort"
        assert str(plan.uuid) != uuid
        assert Trip.objects.filter(created_by=connection.user).count() == 2

    def test_deleted_then_caught_up_it_is_not_imported_again(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        uuid = import_suunto_workout.call(connection.pk, "wk-1")
        assert uuid is not None
        Trip.objects.get(uuid=uuid).delete()
        client.list_workouts.return_value = [
            {
                "workoutKey": "wk-1",
                "activityId": 901,
                "startTime": int(_START.timestamp() * 1000),
            }
        ]

        found = list(
            workout_import.snow_workouts_to_import(
                connection, "live", client, timezone.now()
            )
        )

        assert found == []
        assert import_suunto_workout.call(connection.pk, "wk-1") is None
        assert not Trip.objects.filter(created_by=connection.user).exists()
        assert SuuntoImportedWorkout.objects.get(workout_key="wk-1").trip is None

    def test_a_concurrent_claim_makes_one_trip(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        """The other task claimed it after this one looked: its tour goes."""
        first = import_suunto_workout.call(connection.pk, "wk-1")

        with patch("apps.suunto.workout_import.already_imported", return_value=False):
            second = import_suunto_workout.call(connection.pk, "wk-1")

        assert first is not None
        assert second is None
        assert Trip.objects.filter(created_by=connection.user).count() == 1
        assert SuuntoImportedWorkout.objects.count() == 1

    def test_a_failure_after_the_trip_rolls_both_back_and_a_retry_imports(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        real_claim = workout_import._claim

        def failing_claim(user: Any, key: str, **kwargs: Any) -> Any:
            claim = real_claim(user, key, **kwargs)

            def after(trip: Trip) -> None:
                claim(trip)
                raise RuntimeError("worker died")

            return after

        with (
            patch("apps.suunto.workout_import._claim", failing_claim),
            pytest.raises(RuntimeError),
        ):
            import_suunto_workout.call(connection.pk, "wk-1")

        assert not Trip.objects.filter(created_by=connection.user).exists()
        assert not SuuntoImportedWorkout.objects.exists()

        assert import_suunto_workout.call(connection.pk, "wk-1") is not None
        assert SuuntoImportedWorkout.objects.get(workout_key="wk-1").trip is not None

    def test_an_integrity_error_with_no_ledger_row_propagates(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        """Only the ledger's own key counts as "already claimed"."""

        def broken_claim(user: Any, key: str, **kwargs: Any) -> Any:
            def after(trip: Trip) -> None:
                raise IntegrityError("some other constraint")

            return after

        with (
            patch("apps.suunto.workout_import._claim", broken_claim),
            pytest.raises(IntegrityError),
        ):
            import_suunto_workout.call(connection.pk, "wk-1")

        assert not Trip.objects.filter(created_by=connection.user).exists()
        assert not SuuntoImportedWorkout.objects.exists()

    def test_25_trips_already_still_imports(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        """SNOW-1737: there is no trips cap; the 26th trip comes in."""
        TripFactory.create_batch(25, created_by=connection.user)

        uuid = import_suunto_workout.call(connection.pk, "wk-1")

        assert uuid is not None
        assert Trip.objects.filter(created_by=connection.user).count() == 26
        row = SuuntoImportedWorkout.objects.get(workout_key="wk-1")
        assert str(row.trip.uuid) == uuid  # type: ignore[union-attr]

    def test_a_workout_before_import_since_is_not_imported(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.return_value = _fit(_SINCE - timedelta(hours=1))
        assert import_suunto_workout.call(connection.pk, "wk-1") is None
        assert not Trip.objects.exists()

    def test_a_fit_with_no_track_is_claimed_with_no_trip(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.return_value = fit_activity([], no_position=True)

        assert import_suunto_workout.call(connection.pk, "wk-1") is None

        row = SuuntoImportedWorkout.objects.get(workout_key="wk-1")
        assert row.trip is None

    def test_an_unreadable_fit_is_left_for_the_catch_up(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        raw = _fit(_SINCE + timedelta(hours=1))
        client.export_fit.return_value = raw[: len(raw) - 20]

        assert import_suunto_workout.call(connection.pk, "wk-1") is None

        assert not SuuntoImportedWorkout.objects.exists()
        assert not Trip.objects.exists()


@pytest.mark.django_db
class TestImportGates:
    """The task re-checks its row before it calls Suunto."""

    def test_the_switch_off(self, client: MagicMock) -> None:
        connection = SuuntoConnectionFactory.create(
            import_enabled=False, import_since=_SINCE
        )
        assert import_suunto_workout.call(connection.pk, "wk-1") is None
        client.export_fit.assert_not_called()

    def test_the_flag_off(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        with override_flag("suunto_workout_import", active=False):
            assert import_suunto_workout.call(connection.pk, "wk-1") is None
        client.export_fit.assert_not_called()

    def test_a_connection_gone(self, client: MagicMock) -> None:
        assert import_suunto_workout.call(999_999, "wk-1") is None
        client.export_fit.assert_not_called()

    def test_the_breaker_open(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        back_off(workout_import.SUUNTO, 60)
        assert import_suunto_workout.call(connection.pk, "wk-1") is None
        client.export_fit.assert_not_called()


@pytest.mark.django_db
class TestImportTokens:
    """The download keeps Send to Suunto's token rules."""

    def test_an_expired_token_is_refreshed_first(self, client: MagicMock) -> None:
        connection = SuuntoConnectionFactory.create(
            access="old",
            import_enabled=True,
            import_since=_SINCE,
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        client.refresh.return_value = SuuntoTokens(
            access_token="fresh",
            refresh_token="r2",
            expires_at=timezone.now() + timedelta(hours=1),
            username="",
        )

        assert import_suunto_workout.call(connection.pk, "wk-1") is not None

        client.export_fit.assert_called_once_with("fresh", "wk-1")
        connection.refresh_from_db()
        assert connection.access_token == "fresh"

    def test_a_refused_token_removes_the_connection(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.side_effect = SuuntoAuthExpired("401", 401)
        client.refresh.side_effect = SuuntoAuthExpired("refused", 400)

        assert import_suunto_workout.call(connection.pk, "wk-1") is None

        assert not SuuntoConnection.objects.filter(pk=connection.pk).exists()
        assert not Trip.objects.exists()

    def test_an_outage_opens_the_breaker_and_raises(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.side_effect = SuuntoError("down", 503)

        with pytest.raises(SuuntoError):
            import_suunto_workout.call(connection.pk, "wk-1")

        assert backing_off(workout_import.SUUNTO)
        assert not SuuntoImportedWorkout.objects.exists()

    def test_a_refused_workout_keeps_the_breaker_closed(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.side_effect = SuuntoError("gone", 404)

        with pytest.raises(SuuntoError):
            import_suunto_workout.call(connection.pk, "wk-1")

        assert not backing_off(workout_import.SUUNTO)


class TestSignatureAndPayload:
    """The webhook's signature and a workout's three facts."""

    def test_the_signature_is_hex_hmac_sha256_of_the_body(self) -> None:
        body = b'{"type": "WORKOUT_CREATED"}'
        signature = hmac.new(
            b"test-notification-secret", body, hashlib.sha256
        ).hexdigest()

        assert valid_signature(body, signature)
        assert not valid_signature(body + b" ", signature)
        assert not valid_signature(body, "")
        assert not valid_signature(body, "caf\u00e9")

    def test_start_time_is_epoch_milliseconds_in_utc(self) -> None:
        workout = workout_from(
            {"workoutKey": "abc_1-2", "activityId": 5, "startTime": 1_765_530_000_000}
        )

        assert workout is not None
        assert workout.started_at == datetime(2025, 12, 12, 9, 0, tzinfo=UTC)
        assert workout.activity_id == 5

    @pytest.mark.parametrize(
        "payload",
        [None, [], {}, {"workoutKey": ""}, {"workoutKey": "a/b"}, {"workoutKey": 7}],
    )
    def test_no_usable_key_is_no_workout(self, payload: Any) -> None:
        assert workout_from(payload) is None

    def test_a_missing_start_or_activity_is_none(self) -> None:
        workout = workout_from({"workoutKey": "k", "activityId": True})

        assert workout is not None
        assert workout.activity_id is None
        assert workout.started_at is None


def test_the_default_activity_list_is_the_five_snow_sports() -> None:
    """Ski touring, splitboarding, snowshoeing, backcountry and downhill skiing.

    The ids are Suunto's, from its Activities.pdf, in that order.
    """
    assert SNOW_ACTIVITY_IDS == (31, 110, 65, 107, 13)


@pytest.mark.django_db
class TestQueueImport:
    """The webhook never runs an inline import on the request thread."""

    def test_an_inline_backend_runs_the_import_on_a_daemon_thread(
        self, settings: Any
    ) -> None:
        settings.SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS = True
        with (
            patch("apps.suunto.workout_import.threading.Thread") as thread,
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
        ):
            queue_import(7, "wk-1")

        task_.enqueue.assert_not_called()
        kwargs = thread.call_args.kwargs
        assert kwargs["daemon"] is True
        assert kwargs["args"] == (7, "wk-1")
        thread.return_value.start.assert_called_once()

    def test_the_thread_enqueues_and_closes_its_connection(self) -> None:
        with (
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
            patch("apps.suunto.workout_import.close_old_connections") as close,
        ):
            _enqueue_then_close(7, "wk-1")

        task_.enqueue.assert_called_once_with(7, "wk-1")
        close.assert_called_once()

    def test_a_failure_on_the_thread_is_logged_not_raised(self) -> None:
        with (
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
            patch("apps.suunto.workout_import.close_old_connections") as close,
        ):
            task_.enqueue.side_effect = RuntimeError("boom")
            _enqueue_then_close(7, "wk-1")

        close.assert_called_once()

    def test_a_worker_backend_enqueues_directly(self, settings: Any) -> None:
        settings.SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS = True
        with (
            patch("apps.suunto.workout_import._runs_inline", return_value=False),
            patch("apps.suunto.workout_import.threading.Thread") as thread,
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
        ):
            queue_import(7, "wk-1")

        thread.assert_not_called()
        task_.enqueue.assert_called_once_with(7, "wk-1")

    def test_the_test_suite_runs_inline(self) -> None:
        assert _runs_inline() is True


def _listed(
    key: str, started_at: datetime, activity_id: int = 901, **extra: Any
) -> dict[str, Any]:
    """Return one item of Suunto's workout list."""
    return {
        "workoutKey": key,
        "activityId": activity_id,
        "startTime": int(started_at.timestamp() * 1000),
        **extra,
    }


_UNTIL = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


@pytest.mark.django_db
class TestOlderWorkouts:
    """SNOW-1670: twelve months of snow workouts, newest first."""

    def test_snow_sports_only_with_their_figures(
        self, connection: SuuntoConnection
    ) -> None:
        client = MagicMock()
        client.list_workouts.return_value = [
            _listed(
                "ski",
                _UNTIL - timedelta(days=7),
                totalDistance=14200.0,
                totalAscent=1610,
                totalTime=21900.0,
            ),
            _listed("run", _UNTIL - timedelta(days=6), activity_id=3),
            {"workoutKey": "no-start", "activityId": 901},
        ]

        found = older_workouts(connection, "live", client, _UNTIL)

        assert [workout.key for workout in found] == ["ski"]
        assert found[0].distance_m == 14200.0
        assert found[0].ascent_m == 1610.0
        assert found[0].duration_s == 21900.0
        assert found[0].in_snowdesk is False

    def test_missing_or_junk_figures_are_none(
        self, connection: SuuntoConnection
    ) -> None:
        client = MagicMock()
        client.list_workouts.return_value = [
            _listed(
                "ski",
                _UNTIL - timedelta(days=7),
                totalDistance="far",
                totalAscent=True,
                totalTime=-1,
            )
        ]

        (workout,) = older_workouts(connection, "live", client, _UNTIL)

        assert workout.distance_m is None
        assert workout.ascent_m is None
        assert workout.duration_s is None

    def test_the_window_is_365_days_ending_at_until(
        self, connection: SuuntoConnection
    ) -> None:
        client = MagicMock()
        client.list_workouts.return_value = []

        older_workouts(connection, "live", client, _UNTIL)

        args = client.list_workouts.call_args
        assert args.args[1:] == (_UNTIL - timedelta(days=365), _UNTIL)

    def test_the_window_stops_at_the_floor(self, connection: SuuntoConnection) -> None:
        client = MagicMock()
        client.list_workouts.return_value = []
        until = OLDER_FLOOR + timedelta(days=30)

        older_workouts(connection, "live", client, until)

        assert client.list_workouts.call_args.args[1] == OLDER_FLOOR

    def test_it_pages_past_fifty(self, connection: SuuntoConnection) -> None:
        start = _UNTIL - timedelta(days=200)
        first = [_listed(f"k{i}", start + timedelta(hours=i)) for i in range(50)]
        second = [_listed("k50", start + timedelta(hours=50))]
        client = MagicMock()
        client.list_workouts.side_effect = [first, second]

        found = older_workouts(connection, "live", client, _UNTIL)

        assert len(found) == 51
        offsets = [c.kwargs["offset"] for c in client.list_workouts.call_args_list]
        assert offsets == [0, 50]

    def test_out_of_order_across_months_comes_back_newest_first(
        self, connection: SuuntoConnection
    ) -> None:
        client = MagicMock()
        client.list_workouts.return_value = [
            _listed("mar", datetime(2026, 3, 21, 8, tzinfo=UTC)),
            _listed("dec", datetime(2026, 12, 6, 8, tzinfo=UTC)),
            _listed("jan", datetime(2026, 1, 15, 8, tzinfo=UTC)),
            _listed("dec2", datetime(2026, 12, 12, 8, tzinfo=UTC)),
        ]

        found = older_workouts(connection, "live", client, _UNTIL)

        assert [w.key for w in found] == ["dec2", "dec", "mar", "jan"]

    def test_a_live_ledger_row_is_in_snowdesk_a_deleted_one_is_not(
        self, connection: SuuntoConnection
    ) -> None:
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="live")
        SuuntoImportedWorkoutFactory.create(
            user=connection.user, workout_key="deleted", trip=None
        )
        SuuntoImportedWorkoutFactory.create(workout_key="fresh")  # someone else's
        client = MagicMock()
        client.list_workouts.return_value = [
            _listed("live", _UNTIL - timedelta(days=3)),
            _listed("deleted", _UNTIL - timedelta(days=2)),
            _listed("fresh", _UNTIL - timedelta(days=1)),
        ]

        found = {
            w.key: w.in_snowdesk
            for w in older_workouts(connection, "live", client, _UNTIL)
        }

        assert found == {"live": True, "deleted": False, "fresh": False}


@pytest.mark.django_db
class TestChosenImport:
    """SNOW-1670: a workout the reader chose comes in whatever the switch."""

    def test_the_switch_off_and_before_import_since(self, client: MagicMock) -> None:
        connection = SuuntoConnectionFactory.create(
            access="live", import_enabled=False, import_since=_SINCE
        )
        client.export_fit.return_value = _fit(_SINCE - timedelta(days=300))

        uuid = import_suunto_workout.call(connection.pk, "wk-old", chosen=True)

        assert uuid is not None
        row = SuuntoImportedWorkout.objects.get(workout_key="wk-old")
        assert str(row.trip.uuid) == uuid  # type: ignore[union-attr]

    def test_the_flag_off_imports_nothing(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        with override_flag("suunto_workout_import", active=False):
            assert (
                import_suunto_workout.call(connection.pk, "wk-1", chosen=True) is None
            )
        client.export_fit.assert_not_called()

    def test_a_live_ledger_row_imports_nothing(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="wk-1")

        assert import_suunto_workout.call(connection.pk, "wk-1", chosen=True) is None
        client.export_fit.assert_not_called()

    def test_25_trips_already_still_imports(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        """SNOW-1737: a chosen older workout comes in past the old cap too."""
        TripFactory.create_batch(25, created_by=connection.user)

        uuid = import_suunto_workout.call(connection.pk, "wk-old", chosen=True)

        assert uuid is not None
        assert Trip.objects.filter(created_by=connection.user).count() == 26
        row = SuuntoImportedWorkout.objects.get(workout_key="wk-old")
        assert str(row.trip.uuid) == uuid  # type: ignore[union-attr]

    def test_a_deleted_trip_comes_in_again_and_the_key_holds(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        first = import_suunto_workout.call(connection.pk, "wk-1")
        assert first is not None
        Trip.objects.get(uuid=first).delete()

        again = import_suunto_workout.call(connection.pk, "wk-1", chosen=True)

        assert again is not None
        assert again != first
        rows = SuuntoImportedWorkout.objects.filter(workout_key="wk-1")
        assert rows.count() == 1
        assert str(rows.get().trip.uuid) == again  # type: ignore[union-attr]
        # Chosen twice: the second stops at the live row.
        assert import_suunto_workout.call(connection.pk, "wk-1", chosen=True) is None
        assert Trip.objects.filter(created_by=connection.user).count() == 1

    def test_a_chosen_workout_with_no_track_stays_claimed_with_no_trip(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        SuuntoImportedWorkoutFactory.create(
            user=connection.user, workout_key="wk-1", trip=None
        )
        client.export_fit.return_value = fit_activity([], no_position=True)

        assert import_suunto_workout.call(connection.pk, "wk-1", chosen=True) is None

        assert SuuntoImportedWorkout.objects.get(workout_key="wk-1").trip is None
        assert not Trip.objects.exists()


@pytest.mark.django_db
class TestConnectionToImportGate:
    """SNOW-1670: which ledger rows stop a chosen import."""

    def test_a_null_trip_row_passes_only_when_chosen(self) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        SuuntoImportedWorkoutFactory.create(
            user=connection.user, workout_key="wk-1", trip=None
        )

        assert _connection_to_import(connection.pk, "wk-1", chosen=True) == connection
        assert _connection_to_import(connection.pk, "wk-1") is None

    def test_a_live_trip_row_stops_both(self) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=True)
        SuuntoImportedWorkoutFactory.create(user=connection.user, workout_key="wk-1")

        assert _connection_to_import(connection.pk, "wk-1", chosen=True) is None
        assert _connection_to_import(connection.pk, "wk-1") is None

    def test_the_switch_off_passes_only_when_chosen(self) -> None:
        connection = SuuntoConnectionFactory.create(import_enabled=False)

        assert _connection_to_import(connection.pk, "wk-1", chosen=True) == connection
        assert _connection_to_import(connection.pk, "wk-1") is None

    def test_has_live_import(self) -> None:
        row = SuuntoImportedWorkoutFactory.create(workout_key="wk-1")

        assert has_live_import(row.user_id, "wk-1")
        assert not has_live_import(row.user_id, "wk-2")
        row.trip = None
        row.save()
        assert not has_live_import(row.user_id, "wk-1")


@pytest.mark.django_db
class TestQueueChosen:
    """SNOW-1670: one task per chosen key, never inline on the request."""

    def test_an_inline_backend_runs_every_key_on_one_thread(
        self, settings: Any
    ) -> None:
        settings.SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS = True
        with (
            patch("apps.suunto.workout_import.threading.Thread") as thread,
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
        ):
            queue_chosen(7, ["a", "b"])

        task_.enqueue.assert_not_called()
        thread.assert_called_once()
        assert thread.call_args.kwargs["args"] == (7, ["a", "b"])
        assert thread.call_args.kwargs["daemon"] is True
        thread.return_value.start.assert_called_once()

    def test_otherwise_each_key_is_enqueued_chosen(self) -> None:
        with (
            patch("apps.suunto.workout_import.threading.Thread") as thread,
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
        ):
            queue_chosen(7, ["a", "b"])

        thread.assert_not_called()
        assert task_.enqueue.call_args_list == [
            ((7, "a"), {"chosen": True}),
            ((7, "b"), {"chosen": True}),
        ]

    def test_no_keys_queues_nothing(self) -> None:
        with patch("apps.suunto.workout_import.import_suunto_workout") as task_:
            queue_chosen(7, [])
        task_.enqueue.assert_not_called()

    def test_the_thread_enqueues_each_logs_a_failure_and_closes(self) -> None:
        with (
            patch("apps.suunto.workout_import.import_suunto_workout") as task_,
            patch("apps.suunto.workout_import.close_old_connections") as close,
        ):
            task_.enqueue.side_effect = [RuntimeError("boom"), None]
            _enqueue_chosen_then_close(7, ["a", "b"])

        assert task_.enqueue.call_count == 2
        close.assert_called_once()


@pytest.mark.django_db
class TestWorkoutLine:
    """One workout's route, looked at before it is chosen (SNOW-1717)."""

    def test_returns_the_drawing_and_writes_nothing(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        # Up for three points, then down for three.
        points = [
            (7.0, 46.0 + index * 0.01, 1000.0 + ele, index * 1200)
            for index, ele in enumerate([0, 300, 600, 900, 600, 300, 0])
        ]
        client.export_fit.return_value = fit_activity(points, start=_START)

        line = workout_line(connection, "wk-1")

        assert line.has_track
        assert line.geometry[0] == pytest.approx([7.0, 46.0, 1000.0], abs=1e-5)
        assert {len(point) for point in line.geometry} == {3}
        assert [leg["climbing"] for leg in line.legs] == [True, False]
        assert line.legs[-1]["point_to"] == len(line.geometry) - 1
        assert line.bounds == pytest.approx([7.0, 46.0, 7.0, 46.06], abs=1e-5)
        client.export_fit.assert_called_once_with("live", "wk-1")
        assert not SuuntoImportedWorkout.objects.exists()
        assert not Trip.objects.exists()

    def test_a_second_look_is_served_from_the_cache(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        first = workout_line(connection, "wk-1")
        assert workout_line(connection, "wk-1") == first
        client.export_fit.assert_called_once()

    def test_a_cached_drawing_is_answered_with_the_breaker_open(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        first = workout_line(connection, "wk-1")
        back_off(workout_import.SUUNTO, 60)
        assert workout_line(connection, "wk-1") == first

    def test_no_track_is_an_answer_and_is_cached(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.return_value = fit_activity([], no_position=True)

        assert not workout_line(connection, "wk-1").has_track
        assert not workout_line(connection, "wk-1").has_track

        client.export_fit.assert_called_once()
        assert not SuuntoImportedWorkout.objects.exists()

    def test_an_unreadable_fit_raises_and_is_fetched_again(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.return_value = _fit()[:-20]
        with pytest.raises(SuuntoError):
            workout_line(connection, "wk-1")

        client.export_fit.return_value = _fit()
        assert workout_line(connection, "wk-1").has_track
        assert client.export_fit.call_count == 2

    @pytest.mark.parametrize("status", [None, 503])
    def test_an_outage_raises_keeps_the_breaker_closed_and_is_tried_again(
        self, client: MagicMock, connection: SuuntoConnection, status: int | None
    ) -> None:
        client.export_fit.side_effect = SuuntoError("down", status)
        with pytest.raises(SuuntoError):
            workout_line(connection, "wk-1")
        assert not backing_off(workout_import.SUUNTO)

        client.export_fit.side_effect = None
        assert workout_line(connection, "wk-1").has_track
        assert client.export_fit.call_count == 2

    def test_a_429_opens_the_breaker_and_the_next_look_calls_nothing(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.side_effect = SuuntoError("slow down", 429)
        with pytest.raises(SuuntoError):
            workout_line(connection, "wk-1")
        assert backing_off(workout_import.SUUNTO)

        with pytest.raises(SuuntoError):
            workout_line(connection, "wk-1")
        client.export_fit.assert_called_once()

    def test_a_refused_sign_in_raises_and_removes_the_connection(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        client.export_fit.side_effect = SuuntoAuthExpired("401", 401)
        client.refresh.side_effect = SuuntoAuthExpired("refused", 400)

        with pytest.raises(SuuntoAuthExpired):
            workout_line(connection, "wk-1")
        assert not SuuntoConnection.objects.filter(pk=connection.pk).exists()

    def test_two_readers_of_one_key_each_get_their_own(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        other = SuuntoConnectionFactory.create(access="other")
        mine = workout_line(connection, "wk-1")
        client.export_fit.return_value = fit_activity([], no_position=True)

        assert not workout_line(other, "wk-1").has_track

        assert client.export_fit.call_count == 2
        assert workout_line(connection, "wk-1") == mine
