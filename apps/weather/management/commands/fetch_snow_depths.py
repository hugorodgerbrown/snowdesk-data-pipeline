"""
apps/weather/management/commands/fetch_snow_depths.py — The fetch_snow_depths command.

Fetches every SLF measuring station and the latest snow depth it reported
(SNOW-1725), from SLF's public measurement API through
``apps.ingest.public``, and writes one ``SnowStation`` row per station. The
resort page shows the depth at up to two stations near each Swiss resort.

**A daily record** (SNOW-1782). The same run keeps what each Swiss depth
station measured a day at a time, one ``SnowStationDay`` per station per
day: the new snow in 24 hours and the depth. Two sources feed it: IMIS's
``daily-snow`` series (SNOWPACK's new snow from the measured depth) and
each study plot's morning reading, read from the study-plot measurements
the depth update already fetched — so an hourly run is five requests, the
four station requests plus ``daily-snow``. Today and yesterday
(Europe/Zurich) are refined in place; an older day is created if missing
and frozen once held (``apps.weather.services.snow_depth.store_station_day``).
A commit also prunes the days older than a season
(``SnowStationDay.objects.expired``).

``--days 7`` is the first-run backfill: it asks ``daily-snow`` for seven
days rather than three and pulls each Swiss study plot's last seven
mornings, one request per plot (about 85). SLF keeps no more than a week.

A preview asks SLF and counts what a commit would create, update, leave
unchanged, skip and prune, writing nothing. An hourly run is five requests
and about 900 rows; the backfill about 90 requests. Seconds to a minute or
two, so it runs inline rather than as a task per row
(``docs/management-commands.md``, rule 7 is for long work). Not a row walk
over our own table either — each reading is matched to its row — so only
the backfill's per-plot requests print a countdown.

A station that reports no new depth keeps the one it had; a station SLF
stops listing is kept. Either goes stale, and the resort page shows only
depths measured in the last 36 hours.

Scheduled hourly at :35 in ``schedule.py``, behind the
``schedule_fetch_snow_depths`` switch.

Usage:
    # Preview — asks SLF, writes nothing.
    uv run python manage.py fetch_snow_depths

    # Write.
    uv run python manage.py fetch_snow_depths --commit

    # First run: the last week of days too.
    uv run python manage.py fetch_snow_depths --days 7 --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

import requests
from django.core.management.base import CommandError

from apps.core.command_iteration import countdown
from apps.core.command_register import RegisteredCommand
from apps.ingest.public import (
    DailySnowReading,
    SlfPayload,
    SnowStationReading,
    fetch_imis_daily_snow,
    fetch_payloads,
    fetch_snow_stations,
    fetch_study_plot_history,
    parse_study_plot_days,
)
from apps.weather.models import SnowStation, SnowStationDay
from apps.weather.services.snow_depth import (
    DAY_COUNTRY,
    reading_values,
    station_day_values,
    store_snow_station,
    store_station_day,
    swiss_today,
)

logger = logging.getLogger(__name__)

# The outcomes counted, in the order they are printed.
OUTCOMES = ("created", "updated", "unchanged")

# A measured day's outcomes, in the order they are printed.
DAY_OUTCOMES = ("created", "updated", "unchanged", "skipped")

# How many days of daily snow an hourly run asks for, and the backfill's.
DEFAULT_DAYS = 3
BACKFILL_DAYS = 7


class Command(RegisteredCommand):
    """Fetch SLF's stations, their latest snow depth and their measured days."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Fetch every SLF measuring station and its latest snow depth into "
        "SnowStation, and each Swiss depth station's measured new snow into "
        "SnowStationDay. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Write, and prune days older than a season. Without it the "
                "stations and days are fetched and counted only."
            ),
        )
        parser.add_argument(
            "--days",
            type=int,
            choices=(DEFAULT_DAYS, BACKFILL_DAYS),
            default=DEFAULT_DAYS,
            help=(
                "How many days of measured new snow to ask for (default 3). "
                "7 also pulls each Swiss study plot's last week: the "
                "first-run backfill."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Fetch the stations and days and write them, only with --commit."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        days: int = options["days"]

        label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Fetching SLF snow depths{label}")
        )

        try:
            payloads = fetch_payloads()
            readings = fetch_snow_stations(payloads=payloads)
            # A preview prints no line per row (command rule 2).
            day_readings = self._fetch_days(
                payloads, readings, days, verbosity if commit else 0
            )
        except (requests.RequestException, ValueError) as exc:
            logger.error("fetch_snow_depths: SLF request failed: %s", exc)
            self.tally("failed", 1)
            raise CommandError(f"SLF measurement API failed: {exc}") from exc

        counts = dict.fromkeys(OUTCOMES, 0)
        for reading in readings:
            counts[store_snow_station(reading_values(reading), commit=commit)] += 1

        today = swiss_today()
        day_counts = dict.fromkeys(DAY_OUTCOMES, 0)
        for day_reading in day_readings:
            outcome = store_station_day(
                station_day_values(day_reading), today=today, commit=commit
            )
            day_counts[outcome] += 1

        expired = SnowStationDay.objects.expired(today)
        pruned = expired.delete()[0] if commit else expired.count()

        self.tally("stations", len(readings))
        for outcome in OUTCOMES:
            self.tally(outcome, counts[outcome])
        for outcome in DAY_OUTCOMES:
            self.tally(f"days_{outcome}", day_counts[outcome])
        self.tally("days_pruned", pruned)
        if verbosity >= 1:
            summary = ", ".join(f"{counts[o]} {o}" for o in OUTCOMES)
            self.stdout.write(f"  {len(readings)} stations: {summary}")
            day_summary = ", ".join(f"{day_counts[o]} {o}" for o in DAY_OUTCOMES)
            self.stdout.write(f"  {len(day_readings)} days: {day_summary}")
            verb = "pruned" if commit else "to prune"
            self.stdout.write(f"  {pruned} expired days {verb}")
            if commit:
                self.stdout.write(self.style.SUCCESS("Done."))
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        "Read-only run complete. Nothing written. Pass --commit "
                        "to persist."
                    )
                )
        logger.info(
            "fetch_snow_depths: commit=%s days=%s %s days %s pruned=%s",
            commit,
            days,
            counts,
            day_counts,
            pruned,
        )

    def _fetch_days(
        self,
        payloads: list[SlfPayload],
        readings: list[SnowStationReading],
        days: int,
        verbosity: int,
    ) -> list[DailySnowReading]:
        """Return every measured day to store, one per station and day.

        IMIS's daily series, then each study plot's backfilled week (with
        ``--days 7``), then the study plots' latest morning, read from the
        payload already fetched. A later reading for the same station and
        day replaces an earlier one, so a preview counts each day once.

        Args:
            payloads: The station requests' responses.
            readings: The stations parsed from them.
            days: How many days to ask ``daily-snow`` for.
            verbosity: Django's ``--verbosity``.

        Returns:
            The readings, one per ``(network, code, day)``.

        Raises:
            requests.RequestException: A request failed.
            ValueError: A response was not a JSON list.

        """
        collected: list[DailySnowReading] = list(fetch_imis_daily_snow(days))
        if days == BACKFILL_DAYS:
            plots = [
                reading
                for reading in readings
                if reading.network == SnowStation.Network.STUDY_PLOT
                and reading.country_code == DAY_COUNTRY
            ]
            for plot in countdown(
                self,
                plots,
                total=len(plots),
                verbosity=verbosity,
                label="study plot(s)",
                describe=lambda r: f"{r.code} {r.label}",
            ):
                collected.extend(fetch_study_plot_history(plot.code, days))
        for payload in payloads:
            if payload.network == SnowStation.Network.STUDY_PLOT:
                collected.extend(parse_study_plot_days(payload.measurements))
        unique = {(r.network, r.code, r.day): r for r in collected}
        return list(unique.values())
