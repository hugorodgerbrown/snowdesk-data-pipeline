"""
tests/weather/management/test_backfill_forecast_history.py — the forecast history command (SNOW-1646).

The command contract: it runs with no arguments and writes and enqueues
nothing; ``--commit`` enqueues one task per owner per window, grid first,
within the budget, skipping a unit whose task is already waiting; it
tallies what it planned, zeros included; it exits non-zero when a task run
inline failed; it is offered to the ops server. The task and the plan are
covered in ``tests/weather/services/``.
"""

from __future__ import annotations

import datetime
from io import StringIO
from unittest import mock

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from django_tasks_db.models import DBTaskResult

from apps.core.models import CommandRun
from apps.ingest.public import daily_spare
from apps.weather.management.commands.backfill_forecast_history import Command
from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_history_backfill import GRID, WINDOWS
from apps.weather.services.forecast_history_tasks import (
    backfill_forecast_history_task,
)
from tests.factories import GridPointFactory, LocationFactory, ResortLocationFactory

GET = "apps.ingest.sources.open_meteo.requests.get"
SLEEP = "apps.core.command_tasks.time.sleep"
DATABASE = {"default": {"BACKEND": "django_tasks_db.DatabaseBackend"}}


def _counts() -> dict[str, int]:
    """Return the tallies of the last backfill_forecast_history run."""
    run = CommandRun.objects.filter(command="backfill_forecast_history").latest(
        "started_at"
    )
    counts: dict[str, int] = run.counts
    return counts


def _empty_response() -> mock.Mock:
    """Return a response with no hours: the task asks and writes nothing."""
    response = mock.Mock()
    response.json.return_value = {"hourly": {"time": []}}
    response.raise_for_status.return_value = None
    return response


def test_it_is_offered_to_the_ops_server() -> None:
    """It only plans and enqueues, so run_command may run it."""
    assert Command.mcp_runnable is True


@pytest.mark.django_db
class TestBackfillForecastHistory:
    """Planning, enqueueing, tallies and the exit status."""

    def test_runs_with_no_arguments_and_writes_nothing(self) -> None:
        """A dry run plans every unit and asks nothing."""
        GridPointFactory.create()
        out = StringIO()
        with mock.patch(GET) as get:
            call_command("backfill_forecast_history", stdout=out)
        get.assert_not_called()
        assert "[READ-ONLY]" in out.getvalue()
        assert "3 would be enqueued" in out.getvalue()
        assert not ForecastRecord.objects.exists()
        counts = _counts()
        assert counts["enqueued"] == 3
        assert counts["grid_units"] == 3
        assert counts["location_units"] == 0
        assert counts["failed"] == 0
        assert counts["already_queued"] == 0
        assert counts["weighted_calls"] == round(4.7 * (38 + 151 + 151) / 14)

    def test_commit_enqueues_one_task_per_point_per_window_grid_first(self) -> None:
        """Each unit's task runs inline here and asks once, grid first."""
        GridPointFactory.create()
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        with (
            mock.patch(GET, return_value=_empty_response()) as get,
            mock.patch(SLEEP),
        ):
            call_command(
                "backfill_forecast_history",
                "--commit",
                "--delay",
                "0",
                stdout=StringIO(),
            )
        assert get.call_count == 6
        timezones = [call.kwargs["params"]["timezone"] for call in get.call_args_list]
        assert timezones == ["UTC"] * 3 + ["auto"] * 3
        assert get.call_args_list[0].kwargs["params"]["start_date"] == "2026-11-01"
        assert _counts()["enqueued"] == 6

    def test_the_budget_bounds_the_run(self) -> None:
        """--budget 20 buys one grid point's newest window and no more."""
        GridPointFactory.create()
        GridPointFactory.create()
        with mock.patch(GET, return_value=_empty_response()) as get:
            call_command(
                "backfill_forecast_history",
                "--commit",
                "--budget",
                "20",
                "--delay",
                "0",
                stdout=StringIO(),
            )
        assert get.call_count == 1
        assert _counts()["enqueued"] == 1

    def test_the_default_budget_is_one_days_spare(self) -> None:
        """No --budget: what the live fetches leave of the daily allowance."""
        GridPointFactory.create()
        out = StringIO()
        call_command("backfill_forecast_history", stdout=out)
        expected = daily_spare(0, grid_points=1)
        assert f"budget {expected:.0f} weighted call(s)" in out.getvalue()

    def test_grid_only_and_locations_only(self) -> None:
        """Each flag plans one kind of owner."""
        GridPointFactory.create()
        ResortLocationFactory.create(location=LocationFactory.create())
        call_command("backfill_forecast_history", "--grid-only", stdout=StringIO())
        assert (_counts()["grid_units"], _counts()["location_units"]) == (3, 0)
        call_command("backfill_forecast_history", "--locations-only", stdout=StringIO())
        assert (_counts()["grid_units"], _counts()["location_units"]) == (0, 3)

    def test_floor_and_until_narrow_the_windows(self) -> None:
        """--floor 2026-01-01 keeps the newest window and part of the last winter."""
        GridPointFactory.create()
        call_command(
            "backfill_forecast_history", "--floor", "2026-01-01", stdout=StringIO()
        )
        assert _counts()["enqueued"] == 2

    @override_settings(TASKS=DATABASE)
    def test_a_unit_already_queued_is_not_enqueued_again(self) -> None:
        """A waiting task for a unit is skipped; the others are queued."""
        point = GridPointFactory.create()
        start, end = WINDOWS[0]
        DBTaskResult.objects.create(
            task_path=backfill_forecast_history_task.module_path,
            args_kwargs={
                "args": [GRID, point.pk, start.isoformat(), end.isoformat(), 5.0],
                "kwargs": {},
            },
            status="READY",
            run_after=timezone.now(),
            backend_name="default",
        )
        # What is under test is the skip, not django-tasks-db's enqueue.
        with mock.patch(
            "apps.core.command_tasks._enqueue_one", return_value=False
        ) as enqueue:
            call_command("backfill_forecast_history", "--commit", stdout=StringIO())
        counts = _counts()
        assert (counts["enqueued"], counts["already_queued"]) == (2, 1)
        queued = [call.args[1][2] for call in enqueue.call_args_list]
        assert start.isoformat() not in queued

    def test_a_failed_unit_exits_non_zero(self) -> None:
        """A task that raises fails the run."""
        GridPointFactory.create()
        refused = requests.HTTPError("400", response=mock.Mock(status_code=400))
        with (
            mock.patch(GET, side_effect=refused),
            pytest.raises(CommandError, match="3 failed unit"),
        ):
            call_command(
                "backfill_forecast_history",
                "--commit",
                "--delay",
                "0",
                stdout=StringIO(),
            )
        assert _counts()["failed"] == 3

    def test_nothing_to_plan_is_a_clean_run(self) -> None:
        """No owners: every tally is written, as zero."""
        call_command("backfill_forecast_history", "--commit", stdout=StringIO())
        assert _counts() == {
            "enqueued": 0,
            "already_queued": 0,
            "failed": 0,
            "weighted_calls": 0,
            "grid_units": 0,
            "location_units": 0,
        }

    def test_a_done_window_is_not_planned(self) -> None:
        """A window holding backfilled day-itself records at both ends is left alone."""
        point = GridPointFactory.create()
        for day in (datetime.date(2026, 11, 1), datetime.date(2026, 12, 8)):
            ForecastRecord.objects.create(
                grid_point=point,
                forecast_on=day,
                observed_on=day,
                lead_days=0,
                source=ForecastRecord.Source.BACKFILL,
            )
        call_command("backfill_forecast_history", stdout=StringIO())
        assert _counts()["enqueued"] == 2
