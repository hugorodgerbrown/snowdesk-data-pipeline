"""
tests/suunto/management/commands/test_import_suunto_workouts.py (SNOW-1652).

The daily catch-up on missed Suunto webhooks. The Suunto client is a mock,
patched where the command and the task build it; tasks run inline
(``ImmediateBackend``), so a committed run's imports are visible at once.

  a dry run lists, says what it would import, and changes nothing — not
    even an expired token, which it skips;
  --commit imports each listed snow workout the ledger lacks, and nothing
    else (another sport, a workout already in);
  it pages by offset until a page comes back short;
  the window starts at the later of import_since and seven days ago;
  connections with the switch off or the flag off are not listed;
  it tallies what it listed, skipped, failed and enqueued, zeros included;
  a listing that fails exits non-zero, after the other connections ran.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone
from freezegun import freeze_time
from waffle.testutils import override_flag

from apps.core.models import CommandRun
from apps.suunto.client import SuuntoError
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from apps.suunto.workout_import import CATCH_UP_PAGE_SIZE
from apps.trips.models import Trip
from tests.routes.fit_files import fit_activity
from tests.suunto.factories import SuuntoConnectionFactory

pytestmark = pytest.mark.django_db

_NOW = datetime(2026, 12, 12, 18, 0, tzinfo=UTC)
_START = datetime(2026, 12, 12, 9, 0, tzinfo=UTC)
_POINTS = [
    (7.0, 46.0 + index * 0.01, 1000.0 + index * 50, index * 1200) for index in range(4)
]


def _item(key: str, activity: int = 901, start: datetime = _START) -> dict[str, Any]:
    """Return one workout as Suunto's list gives it."""
    return {
        "workoutKey": key,
        "activityId": activity,
        "startTime": int(start.timestamp() * 1000),
    }


@pytest.fixture(autouse=True)
def _frozen_and_flagged() -> Iterator[None]:
    """Freeze the clock and turn the import flag on."""
    with freeze_time(_NOW), override_flag("suunto_workout_import", active=True):
        yield


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """Patch the Suunto client the command and the task build."""
    instance = MagicMock()
    instance.export_fit.return_value = fit_activity(_POINTS, start=_START)
    instance.list_workouts.return_value = []
    with (
        patch(
            "apps.suunto.management.commands.import_suunto_workouts.SuuntoClient",
            return_value=instance,
        ),
        patch("apps.suunto.workout_import.SuuntoClient", return_value=instance),
    ):
        yield instance


def _connection(**fields: Any) -> SuuntoConnection:
    """Return an enabled connection, its switch on since two days ago."""
    defaults: dict[str, Any] = {
        "access": "live",
        "import_enabled": True,
        "import_since": _NOW - timedelta(days=2),
        "expires_at": _NOW + timedelta(hours=1),
    }
    return SuuntoConnectionFactory.create(**{**defaults, **fields})


def _run(*args: str) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command("import_suunto_workouts", *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the latest run's tallies."""
    counts: dict[str, int] = (
        CommandRun.objects.filter(command="import_suunto_workouts")
        .latest("started_at")
        .counts
    )
    return counts


def test_a_dry_run_changes_nothing(client: MagicMock) -> None:
    _connection()
    client.list_workouts.return_value = [_item("wk-1")]

    out = _run()

    assert "Would enqueue 1 workout(s)" in out
    assert not Trip.objects.exists()
    assert not SuuntoImportedWorkout.objects.exists()
    client.export_fit.assert_not_called()


def test_a_dry_run_skips_an_expired_token_without_refreshing(
    client: MagicMock,
) -> None:
    connection = _connection(expires_at=_NOW - timedelta(minutes=1))

    out = _run()

    assert "token expired" in out
    client.refresh.assert_not_called()
    assert SuuntoConnection.objects.filter(pk=connection.pk).exists()
    assert _counts()["connections_skipped"] == 1


def test_commit_imports_the_missing_snow_workouts(client: MagicMock) -> None:
    connection = _connection()
    SuuntoImportedWorkout.objects.create(user=connection.user, workout_key="wk-in")
    client.list_workouts.return_value = [
        _item("wk-new"),
        _item("wk-in"),
        _item("wk-run", activity=3),
    ]

    out = _run("--commit")

    assert "Enqueued 1 workout(s)" in out
    client.export_fit.assert_called_once_with("live", "wk-new")
    row = SuuntoImportedWorkout.objects.get(workout_key="wk-new")
    assert row.trip is not None
    assert row.trip.created_by_id == connection.user_id


def test_it_pages_until_a_short_page(client: MagicMock) -> None:
    _connection()
    full = [_item(f"other-{n}", activity=3) for n in range(CATCH_UP_PAGE_SIZE)]
    client.list_workouts.side_effect = [full, full, [_item("wk-1", activity=3)]]

    _run()

    offsets = [call.kwargs["offset"] for call in client.list_workouts.call_args_list]
    assert offsets == [0, CATCH_UP_PAGE_SIZE, 2 * CATCH_UP_PAGE_SIZE]
    assert all(
        call.kwargs["limit"] == CATCH_UP_PAGE_SIZE
        for call in client.list_workouts.call_args_list
    )


@pytest.mark.parametrize(
    ("since_days", "window_days"),
    [(2, 2), (30, 7)],
    ids=["import_since is later", "a week ago is later"],
)
def test_the_window_is_the_later_of_import_since_and_a_week(
    client: MagicMock, since_days: int, window_days: int
) -> None:
    _connection(import_since=_NOW - timedelta(days=since_days))

    _run()

    access, since, until = client.list_workouts.call_args.args
    assert access == "live"
    assert since == _NOW - timedelta(days=window_days)
    assert until == timezone.now()


def test_the_switch_off_or_the_flag_off_is_not_listed(client: MagicMock) -> None:
    _connection(import_enabled=False)
    with override_flag("suunto_workout_import", active=False):
        _connection()
        _run()

    client.list_workouts.assert_not_called()


def test_it_tallies_zeros_included(client: MagicMock) -> None:
    _run("--commit")

    assert _counts() == {
        "connections_listed": 0,
        "connections_skipped": 0,
        "connections_failed": 0,
        "enqueued": 0,
        "already_queued": 0,
        "failed": 0,
    }


def test_a_failed_listing_exits_non_zero_after_the_rest(client: MagicMock) -> None:
    _connection()
    # Listed newest id first, so the newer connection is the one that fails.
    broken = _connection()

    def listing(access: str, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        if client.list_workouts.call_count == 1:
            raise SuuntoError("Suunto's workout list carried an error")
        return [_item("wk-1")]

    client.list_workouts.side_effect = listing

    with pytest.raises(CommandError, match="1 connection"):
        _run("--commit")

    assert client.list_workouts.call_count == 2
    assert SuuntoImportedWorkout.objects.exclude(user=broken.user).count() == 1
    assert _counts()["connections_failed"] == 1
