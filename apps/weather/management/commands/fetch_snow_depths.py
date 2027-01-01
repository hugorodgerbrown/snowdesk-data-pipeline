"""
apps/weather/management/commands/fetch_snow_depths.py — The fetch_snow_depths command.

Fetches every SLF measuring station, the latest snow depth it reported
(SNOW-1725) and each station's new snow and depth by day (SNOW-1782), from
SLF's public measurement API through ``apps.ingest.public.fetch_station_snow``.
It writes one ``SnowStation`` row per station, then one ``SnowStationDay``
row per Swiss depth station and day. The resort page shows the depth at up
to two stations near each Swiss resort; the ops tool ``forecast_check`` sets
the daily new snow beside the forecast.

A preview asks SLF and counts what a commit would create, update, leave
unchanged, skip and prune, writing nothing. A station a commit would create
is not yet held, so a preview counts its days as skipped. Five requests and
about 900 rows: seconds of work, so it runs inline rather than as a task per
row (``docs/management-commands.md``, rule 7 is for long work). Not a row walk
over our own table either — each reading is matched to its row — so there is
no per-row countdown.

A station that reports no new depth keeps the one it had; a station SLF
stops listing is kept. Either goes stale, and the resort page shows only
depths measured in the last 36 hours. A day is created for any day SLF
returns and takes SLF's current figures while SLF still returns it; a day
older than the forecast history's retention (365 days) is pruned.

``--days`` says how many days before today to ask IMIS for (default 3,
at most 7, all SLF keeps). The first run after deploy passes ``--days 7``
to backfill the week SLF still holds. A study plot publishes only its
latest reading, so its days start on the first run.

Scheduled hourly at :35 in ``schedule.py``, behind the
``schedule_fetch_snow_depths`` switch.

Usage:
    # Preview — asks SLF, writes nothing.
    uv run python manage.py fetch_snow_depths

    # Write.
    uv run python manage.py fetch_snow_depths --commit

    # First run: backfill the week SLF holds.
    uv run python manage.py fetch_snow_depths --days 7 --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser, ArgumentTypeError
from datetime import timedelta
from typing import Any

import requests
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_register import RegisteredCommand
from apps.ingest.public import (
    SLF_MAX_PERIOD_DAYS,
    DailySnowReading,
    SnowStationReading,
    fetch_station_snow,
)
from apps.weather.models import FORECAST_RECORD_RETENTION_DAYS, SnowStationDay
from apps.weather.services.snow_depth import (
    day_station_ids,
    reading_values,
    store_snow_station,
    store_station_day,
)

logger = logging.getLogger(__name__)

# The outcomes counted, in the order they are printed.
OUTCOMES = ("created", "updated", "unchanged")

# How many days before today IMIS is asked for on an ordinary run: enough to
# catch a late revision, well inside the 7 SLF keeps.
DEFAULT_DAYS = 3


def _period(value: str) -> int:
    """Parse ``--days``: a whole number from 1 to ``SLF_MAX_PERIOD_DAYS``."""
    try:
        days = int(value)
    except ValueError as exc:
        raise ArgumentTypeError(f"not a whole number: {value!r}") from exc
    if not 1 <= days <= SLF_MAX_PERIOD_DAYS:
        raise ArgumentTypeError(f"must be 1 to {SLF_MAX_PERIOD_DAYS}: {days}")
    return days


class Command(RegisteredCommand):
    """Fetch SLF's stations, their latest snow depth and their daily snow."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Fetch every SLF measuring station and its latest snow depth into "
        "SnowStation, and each Swiss depth station's daily new snow and depth "
        "into SnowStationDay. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write. Without it the stations are fetched and counted only.",
        )
        parser.add_argument(
            "--days",
            type=_period,
            default=DEFAULT_DAYS,
            help=(
                "Days before today to ask SLF's automatic stations for, 1 to "
                f"{SLF_MAX_PERIOD_DAYS} (default {DEFAULT_DAYS}). Pass "
                f"{SLF_MAX_PERIOD_DAYS} on the first run to backfill."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Fetch the stations and days; write them only with --commit."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Fetching SLF snow depths{label}")
        )

        try:
            snow = fetch_station_snow(period_days=options["days"])
        except (requests.RequestException, ValueError) as exc:
            logger.error("fetch_snow_depths: SLF request failed: %s", exc)
            self.tally("failed", 1)
            raise CommandError(f"SLF measurement API failed: {exc}") from exc

        counts = self._store_stations(snow.stations, commit=commit)
        day_counts, skipped = self._store_days(snow.days, commit=commit)
        pruned = self._prune(commit=commit)

        self.tally("stations", len(snow.stations))
        for outcome in OUTCOMES:
            self.tally(outcome, counts[outcome])
        for outcome in OUTCOMES:
            self.tally(f"days_{outcome}", day_counts[outcome])
        self.tally("days_skipped", skipped)
        self.tally("days_pruned", pruned)

        if verbosity >= 1:
            self._report(
                len(snow.stations),
                counts,
                len(snow.days),
                day_counts,
                skipped,
                pruned,
                commit=commit,
            )
        logger.info(
            "fetch_snow_depths: commit=%s stations=%s days=%s skipped=%d pruned=%d",
            commit,
            counts,
            day_counts,
            skipped,
            pruned,
        )

    def _store_stations(
        self, readings: list[SnowStationReading], *, commit: bool
    ) -> dict[str, int]:
        """Write each station's row and count the outcomes."""
        counts: dict[str, int] = dict.fromkeys(OUTCOMES, 0)
        for reading in readings:
            counts[store_snow_station(reading_values(reading), commit=commit)] += 1
        return counts

    def _store_days(
        self, readings: list[DailySnowReading], *, commit: bool
    ) -> tuple[dict[str, int], int]:
        """Write each held station's day and count the outcomes and skips.

        A day older than the retention window is skipped too, so it is not
        written only to be pruned again.
        """
        counts: dict[str, int] = dict.fromkeys(OUTCOMES, 0)
        skipped = 0
        station_ids = day_station_ids()
        oldest = timezone.localdate() - timedelta(days=FORECAST_RECORD_RETENTION_DAYS)
        for reading in readings:
            station_id = station_ids.get((reading.network, reading.code))
            if station_id is None or reading.day < oldest:
                skipped += 1
                continue
            counts[store_station_day(station_id, reading, commit=commit)] += 1
        return counts, skipped

    def _prune(self, *, commit: bool) -> int:
        """Delete the expired days with --commit; return how many expire."""
        expired = SnowStationDay.objects.expired()
        pruned = expired.count()
        if commit and pruned:
            expired.delete()
        return pruned

    def _report(  # noqa: PLR0913 -- one figure per printed line
        self,
        stations: int,
        counts: dict[str, int],
        days: int,
        day_counts: dict[str, int],
        skipped: int,
        pruned: int,
        *,
        commit: bool,
    ) -> None:
        """Print the summary."""
        summary = ", ".join(f"{counts[o]} {o}" for o in OUTCOMES)
        self.stdout.write(f"  {stations} stations: {summary}")
        day_summary = ", ".join(f"{day_counts[o]} {o}" for o in OUTCOMES)
        self.stdout.write(f"  {days} station days: {day_summary}, {skipped} skipped")
        verb = "pruned" if commit else "would be pruned"
        self.stdout.write(f"  {pruned} expired days {verb}")
        if commit:
            self.stdout.write(self.style.SUCCESS("Done."))
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "Read-only run complete. Nothing written. Pass --commit to persist."
                )
            )
