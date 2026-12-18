"""
apps/weather/management/commands/fetch_storm_grid.py — The fetch_storm_grid command.

Fetches the storm grid's forecast (SNOW-1641): for every ``GridPoint``, a
week of hourly forecast in UTC, kept as one ``ForecastRecord`` per day —
the resort history's figures plus the wind at about 3,000 m (700 hPa) and
about 9,000 m (250 hPa) — and, since SNOW-1691, as the point's latest
hours (``GridHourly``), with the temperature at about 1,500 m (850 hPa)
and the humidity at about 3,000 m (700 hPa). With ``--commit`` it enqueues one
``fetch_grid_point_task`` per point through ``enqueue_each``; a read-only
run asks Open-Meteo nothing and writes nothing: it counts.

**Paced, with a breaker**, exactly as ``fetch_weather``: ``--delay``
staggers the tasks and is the gap each waits for on the shared
``open-meteo`` slot, and a 429 opens the breaker for five minutes, leaving
the rest of the grid for the next day's run.

The grid's records are pruned with every other record by ``fetch_weather
--commit``, a year after their run. The grid itself is made once per
environment by ``generate_storm_grid --commit``.

Scheduled daily at 05:30 UTC in ``schedule.py``, behind the
``schedule_fetch_storm_grid`` switch: about a thousand points at half a
second apiece are done before the 06:00 ``fetch_weather`` run.

Usage:
    # Preview — counts the grid points, asks and writes nothing.
    uv run python manage.py fetch_storm_grid

    # Enqueue one fetch per grid point.
    uv run python manage.py fetch_storm_grid --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_iteration import non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.weather.models import GridPoint
from apps.weather.services.grid_tasks import fetch_grid_point_task

logger = logging.getLogger(__name__)

# Seconds between one grid point's request and the next. A point costs 1.3
# weighted calls (SNOW-1691), about 1,001 a day over the grid, so half a
# second keeps a run near 156 calls a minute, well under the free tier's
# 600, with the weather fetch's own pace.
DEFAULT_DELAY_S = 0.5


class Command(RegisteredCommand):
    """Enqueue the storm grid's forecast, one task per grid point.

    Read-only by default; pass --commit to enqueue. Exits non-zero when a
    task run inline failed.
    """

    # Offered to the ops MCP server's run_command (apps.core.remote_commands):
    # it only enqueues, so it finishes in seconds.
    mcp_runnable = True

    help = (
        "Enqueue the storm grid's forecast — one task per grid point, each "
        "writing a ForecastRecord per day of its week. Read-only unless "
        "--commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Enqueue one fetch per grid point. Without this flag the "
                "command counts the points and asks nothing."
            ),
        )
        parser.add_argument(
            "--delay",
            type=non_negative_float,
            default=DEFAULT_DELAY_S,
            help=(
                f"Seconds between one grid point's request and the next "
                f"(default {DEFAULT_DELAY_S}). 0 disables the pacing."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Enqueue a fetch for every grid point."""
        commit: bool = options["commit"]
        delay: float = options["delay"]
        verbosity: int = options["verbosity"]

        points = GridPoint.objects.only(
            "id", "latitude", "longitude", "elevation_m", "country"
        )
        total = points.count()
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Fetching the storm grid: {total} point(s){flag_label}"
            )
        )
        counts = enqueue_each(
            self,
            points,
            fetch_grid_point_task,
            args=lambda row: (row.pk, delay),
            describe=lambda row: row.to_string(),
            commit=commit,
            verbosity=verbosity,
            pace=delay,
        )
        logger.info(
            "fetch_storm_grid finished: enqueued=%d already_queued=%d "
            "failed=%d commit=%s",
            counts.enqueued,
            counts.already_queued,
            counts.failed,
            commit,
        )
        if verbosity >= 1:
            verb = "enqueued" if commit else "would be enqueued"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {counts.enqueued} grid point(s) {verb}, "
                    f"{counts.already_queued} already queued, "
                    f"{counts.failed} failed."
                )
            )
        if counts.failed:
            raise CommandError(
                f"fetch_storm_grid completed with {counts.failed} grid point "
                f"failure(s). Check logs for details."
            )
