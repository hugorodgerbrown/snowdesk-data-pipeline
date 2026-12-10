"""
apps/weather/management/commands/detect_storms.py — Command: detect_storms.

Finds the storms in one run of the storm grid's forecast (SNOW-1642),
country by country, one to four days ahead, and prints each:

    Storms in the 2026-12-08 run (30% of grid points at 10 cm, resorts at 20 cm)
      CH 2026-12-09..2026-12-09 Nordstau: 42% of 120 grid points,
        18 of 41 resorts, run 2 (confirmed)

A read-only run touches nothing and says what it would write and remove;
``--commit`` writes the run's candidates and removes the ones a refined
forecast no longer has, one transaction per country. The rules are in
``apps/weather/services/storm_detection.py``; the thresholds are the
``STORM_*`` settings unless a flag overrides them for this run. Staff
only: nothing is sent to anyone.

Scheduled daily at 07:00 UTC in ``schedule.py``, behind the
``schedule_detect_storms`` switch: after the 05:30 grid fetch and the 06:00
``fetch_weather`` run whose resort records it counts.

Exits non-zero when the grid exists but the run has no records: the grid
fetch has not landed, and "no storm" would be a guess. A grid that does
not exist yet is nothing to do.

Usage:
    # Today's run (UTC), read-only.
    uv run python manage.py detect_storms

    # Write it.
    uv run python manage.py detect_storms --commit

    # An earlier run, Austria only; or a higher bar for one run.
    uv run python manage.py detect_storms --day 2026-12-08 --country AT
    uv run python manage.py detect_storms --breadth 0.4 --threshold 25
"""

from __future__ import annotations

import datetime
import logging
from argparse import ArgumentParser, ArgumentTypeError
from typing import Any

from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_iteration import non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.weather.management.commands.forecast_history import iso_date
from apps.weather.services.storm_detection import (
    Thresholds,
    detect_storms,
    grid_countries,
)

logger = logging.getLogger(__name__)


def share(value: str) -> float:
    """Parse ``--breadth``: a share above 0 and at most 1.

    Args:
        value: The argument, e.g. ``0.3``.

    Returns:
        The share.

    Raises:
        ArgumentTypeError: The value is not a number in (0, 1].

    """
    try:
        parsed = float(value)
    except ValueError as exc:
        raise ArgumentTypeError(f"not a number: {value!r}") from exc
    if not 0 < parsed <= 1:
        raise ArgumentTypeError(f"must be above 0 and at most 1 (got {parsed})")
    return parsed


class Command(RegisteredCommand):
    """Find and record the storms in one run of the grid forecast.

    SNOW-602 exempt: no row loop — it aggregates one run's grid records
    (about 740 points × 5 days) into a few windows per country in memory,
    and prints a line per window.
    """

    # One aggregated pass over a run's records; finishes in seconds.
    mcp_runnable = True

    help = (
        "Find the storms one to four days ahead in one run of the storm "
        "grid's forecast, country by country. Read-only unless --commit."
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
            "--breadth",
            type=share,
            default=None,
            help=(
                "Share of a country's grid points that makes a day stormy "
                "(default: the STORM_BREADTH_SHARE setting)."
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
        parser.add_argument(
            "--country",
            default=None,
            help="Only this ISO country code. Defaults to every country.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Detect the run's storms and print them."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        country: str | None = (options["country"] or "").upper() or None
        run_day: datetime.date = (
            options["day"] or timezone.now().astimezone(datetime.UTC).date()
        )
        thresholds = Thresholds.from_settings(
            breadth=options["breadth"],
            point_cm=options["point_threshold"],
            resort_cm=options["threshold"],
        )

        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Storms in the {run_day} run ({thresholds.breadth:.0%} of grid "
                f"points at {thresholds.point_cm:g} cm, resorts at "
                f"{thresholds.resort_cm:g} cm){flag_label}"
            )
        )
        has_grid = bool(grid_countries(country))
        detection = detect_storms(
            run_day, thresholds=thresholds, country=country, commit=commit
        )
        for found in detection.found:
            self.stdout.write(f"  {found.to_string()}")
            if verbosity >= 2:
                for region in found.resorts.regions:
                    self.stdout.write(
                        f"      {region['region_id']} {region['name']}: "
                        f"{region['count']}"
                    )

        self.tally("candidates", len(detection.found))
        self.tally("confirmed", detection.confirmed)
        self.tally("removed", detection.removed)

        if verbosity >= 1:
            verb = "written" if commit else "would be written"
            gone = "removed" if commit else "would be removed"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {len(detection.found)} storm candidate(s) {verb} "
                    f"({detection.confirmed} confirmed), {detection.removed} "
                    f"stale {gone}; {detection.records} grid record(s) read."
                )
            )
        if has_grid and not detection.records:
            raise CommandError(
                f"detect_storms: the grid has no live records for the "
                f"{run_day} run. Has fetch_storm_grid run?"
            )
        if not has_grid:
            logger.info("detect_storms: no grid points; nothing to detect")
