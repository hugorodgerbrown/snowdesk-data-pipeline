"""
apps/weather/management/commands/detect_fronts.py — Command: detect_fronts.

Finds the warm and cold fronts in the storm grid's latest run, hour by
hour (SNOW-1676), on the whole grid and every day of the forecast, and
prints each 6-hour snapshot of each:

    Fronts in the 2026-12-18 run (850 hPa change of 1.6 °C, smoothed 1
    time(s), areas of 4 grid points)
      Cold AT, CH 12-19 06:00..12:00: 9 points, -2.4 °C, moving towards 110°

A read-only run touches nothing and says what it would write and remove;
``--commit`` writes the run's fronts and its ``FrontRun`` marker and
removes the fronts a refined forecast no longer has, in one transaction.
The rules are in ``apps/weather/services/front_detection.py``; the
figures are the ``FRONT_*`` settings unless a flag overrides them for this
run. Staff only: nothing is sent to anyone.

With no ``--day`` it reads the newest run any grid point holds hours for
(``GridHourly``), which keeps only its latest run: a past run cannot be
rebuilt.

Scheduled daily at 07:10 UTC in ``schedule.py``, behind the
``schedule_detect_fronts`` switch: after the 05:30 grid fetch and the
07:00 ``detect_storms`` run.

Exits non-zero when the run has no hours (``RunMissing``): the grid fetch
has not landed, and "no front" would be a guess. Nothing is written then,
so the stored fronts stay.

Usage:
    # The latest run, read-only.
    uv run python manage.py detect_fronts

    # Write it.
    uv run python manage.py detect_fronts --commit

    # A given run; or other figures for one run.
    uv run python manage.py detect_fronts --day 2026-12-18
    uv run python manage.py detect_fronts --delta 2.0 --area-points 6
"""

from __future__ import annotations

import datetime
import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_iteration import non_negative_float, positive_int
from apps.core.command_register import RegisteredCommand
from apps.weather.management.commands.forecast_history import iso_date
from apps.weather.models import Front
from apps.weather.services.front_detection import (
    FrontParameters,
    RunMissing,
    detect_fronts,
    latest_run,
)

logger = logging.getLogger(__name__)


class Command(RegisteredCommand):
    """Find and record the fronts in one run of the grid's hours.

    SNOW-602 exempt: no row loop — it aggregates one run's ``GridHourly``
    rows (about 740 points × 28 six-hourly snapshots) into a few dozen
    fronts in memory, and prints a line per front.
    """

    # One aggregated pass over a run's hours; finishes in seconds.
    mcp_runnable = True

    help = (
        "Find the warm and cold fronts in the storm grid's latest run, on the "
        "whole grid and every forecast day. Read-only unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Write the run's fronts and its marker, and remove the fronts "
                "it no longer finds. Without this flag nothing is written."
            ),
        )
        parser.add_argument(
            "--day",
            type=iso_date,
            default=None,
            help=(
                "The run (YYYY-MM-DD, its UTC day). Defaults to the newest run "
                "the grid holds hours for."
            ),
        )
        parser.add_argument(
            "--delta",
            type=non_negative_float,
            default=None,
            help=(
                "The smoothed 850 hPa change in °C over a snapshot that puts a "
                "point on a front (default: the FRONT_DELTA_C setting)."
            ),
        )
        parser.add_argument(
            "--area-points",
            type=positive_int,
            default=None,
            help=(
                "Neighbouring leading-edge points one front needs (default: "
                "the FRONT_AREA_POINTS setting)."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Detect the run's fronts and print them."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        run_day: datetime.date = (
            options["day"]
            or latest_run()
            or timezone.now().astimezone(datetime.UTC).date()
        )
        parameters = FrontParameters.from_settings(
            delta_c=options["delta"], area_points=options["area_points"]
        )
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Fronts in the {run_day} run (850 hPa change of "
                f"{parameters.delta_c:g} °C, smoothed {parameters.smoothing} "
                f"time(s), areas of {parameters.area_points} grid points)"
                f"{flag_label}"
            )
        )
        try:
            detection = detect_fronts(run_day, parameters=parameters, commit=commit)
        except RunMissing as exc:
            for kind in Front.Kind.values:
                self.tally(kind.lower(), 0)
            self.tally("removed", 0)
            raise CommandError(
                f"detect_fronts: {exc}. Has fetch_storm_grid run? Nothing was "
                f"written; the stored fronts stay."
            ) from exc

        for found in detection.found:
            self.stdout.write(f"  {found.to_string()}")
            if verbosity >= 2:
                self.stdout.write(
                    "      " + " ".join(f"{lat},{lon}" for lat, lon in found.points)
                )
        counts = detection.by_kind()
        for kind, count in counts.items():
            self.tally(kind.lower(), count)
        self.tally("removed", detection.removed)

        if verbosity >= 1:
            verb = "written" if commit else "would be written"
            gone = "removed" if commit else "would be removed"
            kinds = ", ".join(
                f"{count} {Front.Kind(kind).label.lower()}"
                for kind, count in counts.items()
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {len(detection.found)} front(s) {verb} ({kinds}), "
                    f"{detection.removed} stale {gone}; {detection.rows} grid "
                    f"row(s) read."
                )
            )
