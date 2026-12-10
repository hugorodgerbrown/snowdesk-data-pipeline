"""
apps/weather/management/commands/backfill_forecast_history.py — Forecast history.

Buys the forecast history ``ForecastRecord`` never had (SNOW-1646): for
every storm-grid point and every active location, the runs of 1 Dec–30 Apr
2024-25, 1 Dec–30 Apr 2025-26 and 1 Nov–8 Dec 2026 from Open-Meteo's
Previous Runs API, leads 1 to 6 and the day itself (lead 0), written as
``source=BACKFILL`` records that never overwrite a live one and are never
pruned. Each window ends the day before the owner's first live record.

**Planned here, filled on the task runner.** ``plan_history`` yields one
unit per owner per window — grid points first, newest window first —
stopping before the unit that would take the run past ``--budget``
weighted calls; one ``backfill_forecast_history_task`` per unit is
enqueued through ``enqueue_each``, paced by ``--delay``. A unit already
written, or already waiting in the queue, is not enqueued again, so the
command is run by hand, again, until it plans nothing; stopping it part way
loses nothing. Not scheduled.

**The budget.** By default one day's spare: ``OPEN_METEO_DAILY_CALLS`` ×
0.9 less what ``fetch_weather`` and ``fetch_storm_grid`` spend
(``daily_spare``). A location's three windows cost about 105 weighted
calls, a grid point's about 114.5. A 429 opens the ``open-meteo`` breaker
for five minutes: the tasks behind it return without asking and their
units are planned again by the next run.

Usage:
    # Preview the plan — asks the API nothing, writes nothing.
    uv run python manage.py backfill_forecast_history

    # Enqueue one day's spare.
    uv run python manage.py backfill_forecast_history --commit

    # Enqueue 60,000 weighted calls' worth of grid points.
    uv run python manage.py backfill_forecast_history --commit --budget 60000
        --grid-only
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from datetime import date
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_iteration import non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.ingest.public import SourceLocation, daily_spare
from apps.weather.models import GridPoint
from apps.weather.services.forecast_history_backfill import (
    GRID,
    KINDS,
    LOCATION,
    plan_history,
)
from apps.weather.services.forecast_history_tasks import (
    backfill_forecast_history_task,
)

logger = logging.getLogger(__name__)

# Seconds between one unit's request and the next. A unit is one request
# of up to 151 days, so five seconds keeps the backfill to twelve requests
# a minute, beside the live fetches' own pace.
DEFAULT_DELAY_S = 5.0


class Command(RegisteredCommand):
    """Enqueue the forecast history backfill, one task per owner per window.

    Read-only by default; pass --commit to enqueue. Exits non-zero when a
    task run inline failed or was throttled.
    """

    # Offered to the ops MCP server's run_command (apps.core.remote_commands):
    # it plans and enqueues, so it finishes in seconds.
    mcp_runnable = True

    help = (
        "Backfill ForecastRecord history from Open-Meteo's Previous Runs API: "
        "one task per grid point or active location per window, grid first, "
        "newest window first, within a budget of weighted calls. Read-only "
        "unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Enqueue one task per planned unit. Without this flag the "
                "command plans and counts, and asks nothing."
            ),
        )
        parser.add_argument(
            "--budget",
            type=non_negative_float,
            default=None,
            help=(
                "Weighted Open-Meteo calls this run may plan. Defaults to one "
                "day's spare of OPEN_METEO_DAILY_CALLS after the live fetches."
            ),
        )
        parser.add_argument(
            "--delay",
            type=non_negative_float,
            default=DEFAULT_DELAY_S,
            help=(
                f"Seconds between one request's start and the next (default "
                f"{DEFAULT_DELAY_S:g}). 0 disables the pacing."
            ),
        )
        parser.add_argument(
            "--floor",
            type=date.fromisoformat,
            default=None,
            help="Earliest day to backfill (ISO date). Defaults to every window.",
        )
        parser.add_argument(
            "--until",
            type=date.fromisoformat,
            default=None,
            help=(
                "Last day to backfill (ISO date), inclusive. Defaults to every window."
            ),
        )
        only = parser.add_mutually_exclusive_group()
        only.add_argument(
            "--grid-only",
            action="store_true",
            help="Only the storm grid's points.",
        )
        only.add_argument(
            "--locations-only",
            action="store_true",
            help="Only the active locations.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Plan one budgeted run and enqueue it."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        delay: float = options["delay"]
        budget: float | None = options["budget"]
        if budget is None:
            budget = daily_spare(
                SourceLocation.objects.fetched().count(),
                grid_points=GridPoint.objects.count(),
            )
        kinds: tuple[str, ...] = KINDS
        if options["grid_only"]:
            kinds = (GRID,)
        elif options["locations_only"]:
            kinds = (LOCATION,)

        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Backfilling forecast history for {', '.join(kinds)}, "
                f"budget {budget:.0f} weighted call(s){flag_label}"
            )
        )
        # Bounded by the budget, so a list: enqueue_each counts it down.
        units = list(
            plan_history(
                budget=budget,
                kinds=kinds,
                floor=options["floor"],
                until=options["until"],
            )
        )
        weight = sum(unit.weight for unit in units)
        counts = enqueue_each(
            self,
            units,
            backfill_forecast_history_task,
            args=lambda unit: (
                unit.kind,
                unit.pk,
                unit.start.isoformat(),
                unit.end.isoformat(),
                delay,
            ),
            describe=lambda unit: f"{unit.label} {unit.start} → {unit.end}",
            commit=commit,
            verbosity=verbosity,
            pace=delay,
        )
        # Counts for the command run register (SNOW-1190).
        self.tally("weighted_calls", round(weight))
        self.tally("grid_units", sum(1 for unit in units if unit.kind == GRID))
        self.tally("location_units", sum(1 for unit in units if unit.kind == LOCATION))
        logger.info(
            "backfill_forecast_history finished: units=%d weight=%.1f "
            "enqueued=%d already_queued=%d failed=%d commit=%s",
            len(units),
            weight,
            counts.enqueued,
            counts.already_queued,
            counts.failed,
            commit,
        )
        if verbosity >= 1:
            verb = "enqueued" if commit else "would be enqueued"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {len(units)} unit(s) planned, {weight:.1f} weighted "
                    f"call(s): {counts.enqueued} {verb}, "
                    f"{counts.already_queued} already queued, "
                    f"{counts.failed} failed."
                )
            )
        if counts.failed:
            raise CommandError(
                f"backfill_forecast_history completed with {counts.failed} "
                f"failed unit(s) (a 429 among them opens the breaker); the "
                f"next run resumes."
            )
