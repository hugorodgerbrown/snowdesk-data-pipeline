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
  the trips cap, the switch off, the flag off and an open breaker import
    nothing; a FIT with no track is claimed with no trip.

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
from django.test import override_settings
from django.utils import timezone
from waffle.testutils import override_flag

from apps.core.command_tasks import back_off, backing_off
from apps.suunto import workout_import
from apps.suunto.activities import SNOW_ACTIVITY_IDS
from apps.suunto.client import SuuntoAuthExpired, SuuntoError, SuuntoTokens
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from apps.suunto.workout_import import (
    _enqueue_then_close,
    _runs_inline,
    import_suunto_workout,
    queue_import,
    valid_signature,
    workout_from,
)
from apps.trips.models import Trip
from tests.factories import TripFactory
from tests.routes.fit_files import fit_activity
from tests.suunto.factories import SuuntoConnectionFactory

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

        def failing_claim(user: Any, key: str) -> Any:
            claim = real_claim(user, key)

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

        def broken_claim(user: Any, key: str) -> Any:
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

    def test_the_trips_cap_imports_nothing(
        self, client: MagicMock, connection: SuuntoConnection
    ) -> None:
        TripFactory.create(created_by=connection.user)
        with override_settings(TRIPS_MAX_PER_USER=1):
            assert import_suunto_workout.call(connection.pk, "wk-1") is None
        assert Trip.objects.filter(created_by=connection.user).count() == 1
        assert not SuuntoImportedWorkout.objects.exists()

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
