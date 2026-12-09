"""
apps/weather/management/commands/forecast_history.py — Command: forecast_history.

Shows how a storm built up in the forecast (SNOW-1640). For each forecast
day it prints, for each lead day from six out to the day itself, how many
resorts the forecast then had at or above a snowfall threshold:

    Fri 11 Dec 2026 — resorts forecast 20 cm or more
      6 days out   12 of 160 resorts (148 without a forecast)
      4 days out   25 of 160 resorts
      1 day out    35 of 160 resorts

Each resort is counted once, at its Mid point, else at the resort itself
(its Base link, else its pin) — ``resort_count_points``. M is the resorts
that have a point to read; a resort with a point but no record at a lead
is shown as "without a forecast" and is not in N; resorts with no point at
all are counted once in the footer. Only ski resorts (``Resort.Kind
.RESORT``), live, in the chosen country.

Read-only: it changes no data.

Usage:
    # Today and the six days after it, 20 cm, Switzerland.
    uv run python manage.py forecast_history

    # One day in Austria.
    uv run python manage.py forecast_history --day 2026-12-11 --country AT

    # A higher bar.
    uv run python manage.py forecast_history --threshold 30
"""

from __future__ import annotations

import datetime
import logging
from argparse import ArgumentParser, ArgumentTypeError
from collections import defaultdict
from typing import Any

from django.utils import timezone

from apps.core.command_iteration import non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.regions.models import Resort
from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_record import resort_count_points

logger = logging.getLogger(__name__)

DEFAULT_THRESHOLD_CM = 20.0
DEFAULT_COUNTRY = "CH"
DEFAULT_DAYS = 7
MAX_LEAD_DAYS = 6


def iso_date(value: str) -> datetime.date:
    """Parse an ISO date for ``--day``.

    Args:
        value: The argument, e.g. ``2026-12-11``.

    Returns:
        The date.

    Raises:
        ArgumentTypeError: The value is not an ISO date.

    """
    try:
        return datetime.date.fromisoformat(value)
    except ValueError as exc:
        raise ArgumentTypeError(f"not an ISO date: {value!r}") from exc


def lead_label(lead: int) -> str:
    """Return a lead day as words: ``on the day``, ``1 day out``, ``4 days out``."""
    if lead == 0:
        return "on the day"
    return f"{lead} day out" if lead == 1 else f"{lead} days out"


Snow = dict[tuple[datetime.date, int], dict[int, float | None]]


def snow_by_day_and_lead(
    days: list[datetime.date], location_ids: set[int]
) -> tuple[Snow, int]:
    """Return each (day, lead)'s snowfall by location, and the records read.

    Args:
        days: The forecast days.
        location_ids: The points the resorts are read at.

    Returns:
        ``{(day, lead): {location pk: snowfall}}`` and the record count.

    """
    snow: Snow = defaultdict(dict)
    read = 0
    records = (
        ForecastRecord.objects.for_days(days)
        .filter(location_id__in=location_ids)
        .values_list("observed_on", "lead_days", "location_id", "snowfall_cm")
    )
    for observed_on, lead, location_id, snowfall in records:
        snow[(observed_on, lead)][location_id] = snowfall
        read += 1
    return snow, read


def count_line(
    lead: int,
    by_location: dict[int, float | None],
    points: dict[int, int],
    threshold: float,
) -> str:
    """Return one lead day's line: ``N of M resorts``, and any without a forecast.

    Args:
        lead: Days before the forecast day.
        by_location: That run's snowfall by location.
        points: ``{resort pk: location pk}``, one point per resort.
        threshold: The snowfall in cm a resort must reach.

    Returns:
        The line to print.

    """
    hits = missing = 0
    for location_id in points.values():
        if location_id not in by_location:
            missing += 1
            continue
        snowfall = by_location[location_id]
        if snowfall is not None and snowfall >= threshold:
            hits += 1
    line = f"  {lead_label(lead):<12} {hits} of {len(points)} resorts"
    if missing:
        line += f" ({missing} without a forecast)"
    return line


class Command(RegisteredCommand):
    """Print how many resorts each run forecast a storm at, per lead day.

    SNOW-602 exempt: no row loop — it aggregates one query of forecast
    records per run into counts, and prints a line per lead day.
    """

    # Read-only and finishes in seconds (SNOW-1640).
    mcp_runnable = True

    help = (
        "Show, for each forecast day, how many resorts each earlier run "
        "forecast at or above a snowfall threshold. Read-only."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--day",
            type=iso_date,
            default=None,
            help=(
                "One forecast day (YYYY-MM-DD). Defaults to today and the "
                f"{DEFAULT_DAYS - 1} days after it."
            ),
        )
        parser.add_argument(
            "--threshold",
            type=non_negative_float,
            default=DEFAULT_THRESHOLD_CM,
            help=(
                "New snow in cm a resort must reach "
                f"(default {DEFAULT_THRESHOLD_CM:g})."
            ),
        )
        parser.add_argument(
            "--country",
            default=DEFAULT_COUNTRY,
            help=(
                f"ISO country code of the resorts to count (default {DEFAULT_COUNTRY})."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Print the counts for each forecast day."""
        threshold: float = options["threshold"]
        country: str = options["country"].upper()
        verbosity: int = options["verbosity"]
        day: datetime.date | None = options["day"]

        if day is not None:
            days = [day]
        else:
            today = timezone.localdate()
            days = [today + datetime.timedelta(days=n) for n in range(DEFAULT_DAYS)]

        resort_ids = list(
            Resort.objects.resorts()
            .filter(region__subregion__major__country__iexact=country)
            .values_list("pk", flat=True)
        )
        points = resort_count_points(resort_ids)
        readable = len(points)
        pointless = len(resort_ids) - readable

        snow, read = snow_by_day_and_lead(days, set(points.values()))

        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Resorts in {country} forecast {threshold:g} cm or more "
                f"({readable} with a forecast point)"
            )
        )
        for forecast_day in days:
            self.stdout.write(f"{forecast_day:%a %d %b %Y}")
            for lead in range(MAX_LEAD_DAYS, -1, -1):
                by_location = snow.get((forecast_day, lead), {})
                self.stdout.write(count_line(lead, by_location, points, threshold))
        if pointless:
            self.stdout.write(f"{pointless} resorts have no forecast point.")

        self.tally("days", len(days))
        self.tally("resorts", readable)
        logger.info(
            "forecast_history: days=%d resorts=%d no_point=%d threshold=%s country=%s",
            len(days),
            readable,
            pointless,
            threshold,
            country,
        )
        if verbosity >= 2:
            self.stdout.write(f"Read {read} record(s).")
