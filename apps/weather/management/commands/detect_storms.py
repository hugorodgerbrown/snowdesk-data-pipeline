"""
apps/weather/management/commands/detect_storms.py — Command: detect_storms.

Finds the storms in one run of the storm grid's forecast (SNOW-1642), on
the whole grid (SNOW-1694), one to four days ahead, and prints each:

    Storms in the 2026-12-08 run (areas of 40 grid points at 10 cm,
    resorts at 20 cm)
      AT, CH 2026-12-09..2026-12-09 Nordstau: 212 of 740 grid points in
        one area (29%), 180 of 900 resorts, run 2 (confirmed)

A read-only run touches nothing and says what it would write and remove;
``--commit`` writes the run's candidates and removes the ones a refined
forecast no longer has, in one transaction. The rules are in
``apps/weather/services/storm_detection.py``; the thresholds are the
``STORM_*`` settings unless a flag overrides them for this run. Staff
only: nothing is sent to anyone.

``--last-runs N`` detects the N runs ending with ``--day`` (default
today), oldest first, since each run links to the candidates of the run
before it. The SNOW-1694 deploy step rebuilds the last week with it after
the migration deleted the country-keyed candidates; re-running it changes
nothing.

Scheduled daily at 07:00 UTC in ``schedule.py``, behind the
``schedule_detect_storms`` switch: after the 05:30 grid fetch and the 06:00
``fetch_weather`` run whose resort records it counts.

Exits non-zero when the grid exists but a run asked for has no records:
the grid fetch has not landed, and "no storm" would be a guess. A grid
that does not exist yet is nothing to do.

Usage:
    # Today's run (UTC), read-only.
    uv run python manage.py detect_storms

    # Write it.
    uv run python manage.py detect_storms --commit

    # An earlier run; or a higher bar for one run.
    uv run python manage.py detect_storms --day 2026-12-08
    uv run python manage.py detect_storms --area-points 60 --threshold 25

    # Rebuild the last week's runs, oldest first.
    uv run python manage.py detect_storms --last-runs 7 --commit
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
from apps.weather.models import GridPoint
from apps.weather.services.storm_detection import (
    Detection,
    Thresholds,
    detect_storms,
)

logger = logging.getLogger(__name__)


class Command(RegisteredCommand):
    """Find and record the storms in one run of the grid forecast, or several.

    SNOW-602 exempt: no row loop — it aggregates one run's grid records
    (about 740 points × 5 days) into a few windows in memory, and prints a
    line per window. ``--last-runs`` repeats that for a handful of runs,
    each printed as it goes.
    """

    # One aggregated pass per run over a run's records; finishes in seconds.
    mcp_runnable = True

    help = (
        "Find the storms one to four days ahead in one run of the storm "
        "grid's forecast, on the whole grid. Read-only unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Write the run's storm candidates and remove the ones it no "
                "longer finds. Without this flag nothing is written."
            ),
        )
        parser.add_argument(
            "--day",
            type=iso_date,
            default=None,
            help="The run (YYYY-MM-DD, its UTC day). Defaults to today's.",
        )
        parser.add_argument(
            "--last-runs",
            type=positive_int,
            default=1,
            help=(
                "Detect this many runs ending with --day, oldest first "
                "(default 1: --day's run only)."
            ),
        )
        parser.add_argument(
            "--area-points",
            type=positive_int,
            default=None,
            help=(
                "Neighbouring grid points one area needs to make a day stormy "
                "(default: the STORM_AREA_POINTS setting)."
            ),
        )
        parser.add_argument(
            "--point-threshold",
            type=non_negative_float,
            default=None,
            help=(
                "New snow in cm that makes a grid point significant "
                "(default: the STORM_POINT_SNOW_CM setting)."
            ),
        )
        parser.add_argument(
            "--threshold",
            type=non_negative_float,
            default=None,
            help=(
                "New snow in cm a resort must reach on a day of the storm "
                "(default: the STORM_RESORT_SNOW_CM setting)."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Detect each run's storms and print them."""
        commit: bool = options["commit"]
        last: datetime.date = (
            options["day"] or timezone.now().astimezone(datetime.UTC).date()
        )
        runs = [
            last - datetime.timedelta(days=n)
            for n in range(options["last_runs"] - 1, -1, -1)
        ]
        thresholds = Thresholds.from_settings(
            area_points=options["area_points"],
            point_cm=options["point_threshold"],
            resort_cm=options["threshold"],
        )
        has_grid = GridPoint.objects.exists()
        detections = [
            self._detect(
                run_day, thresholds, commit=commit, verbosity=options["verbosity"]
            )
            for run_day in runs
        ]

        found = sum(len(d.found) for d in detections)
        confirmed = sum(d.confirmed for d in detections)
        removed = sum(d.removed for d in detections)
        read = sum(d.records for d in detections)
        self.tally("candidates", found)
        self.tally("confirmed", confirmed)
        self.tally("removed", removed)

        if options["verbosity"] >= 1:
            verb = "written" if commit else "would be written"
            gone = "removed" if commit else "would be removed"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {found} storm candidate(s) {verb} ({confirmed} "
                    f"confirmed), {removed} stale {gone}; {read} grid "
                    f"record(s) read."
                )
            )
        missing = [d.run_day.isoformat() for d in detections if not d.records]
        if has_grid and missing:
            raise CommandError(
                f"detect_storms: the grid has no live records for the "
                f"{', '.join(missing)} run(s). Has fetch_storm_grid run?"
            )
        if not has_grid:
            logger.info("detect_storms: no grid points; nothing to detect")

    def _detect(
        self,
        run_day: datetime.date,
        thresholds: Thresholds,
        *,
        commit: bool,
        verbosity: int,
    ) -> Detection:
        """Detect one run's storms and print its heading and windows.

        Args:
            run_day: The run.
            thresholds: The figures to compare against.
            commit: Write the run's candidates when True.
            verbosity: The command's verbosity.

        Returns:
            What the run found.

        """
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Storms in the {run_day} run (areas of "
                f"{thresholds.area_points} grid points at "
                f"{thresholds.point_cm:g} cm, resorts at "
                f"{thresholds.resort_cm:g} cm){flag_label}"
            )
        )
        detection = detect_storms(run_day, thresholds=thresholds, commit=commit)
        for found in detection.found:
            self.stdout.write(f"  {found.to_string()}")
            if verbosity >= 2:
                for region in found.resorts.regions:
                    self.stdout.write(
                        f"      {region['region_id']} {region['name']}: "
                        f"{region['count']}"
                    )
        return detection
