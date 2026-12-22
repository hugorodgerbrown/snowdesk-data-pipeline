"""
apps/weather/management/commands/fetch_snow_depths.py — The fetch_snow_depths command.

Fetches every SLF measuring station and the latest snow depth it reported
(SNOW-1725), from SLF's public measurement API through
``apps.ingest.public.fetch_snow_stations``, and writes one ``SnowStation``
row per station. The resort page shows the depth at up to two stations
near each Swiss resort.

A preview asks SLF and counts what a commit would create, update and leave
unchanged, writing nothing. Four requests and about 300 rows: seconds of
work, so it runs inline rather than as a task per row
(``docs/management-commands.md``, rule 7 is for long work). Not a row walk
over our own table either — each reading is matched to its row — so there
is no per-row countdown.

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
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

import requests
from django.core.management.base import CommandError

from apps.core.command_register import RegisteredCommand
from apps.ingest.public import fetch_snow_stations
from apps.weather.services.snow_depth import reading_values, store_snow_station

logger = logging.getLogger(__name__)

# The outcomes counted, in the order they are printed.
OUTCOMES = ("created", "updated", "unchanged")


class Command(RegisteredCommand):
    """Fetch SLF's stations and their latest snow depth."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Fetch every SLF measuring station and its latest snow depth into "
        "SnowStation. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write. Without it the stations are fetched and counted only.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Fetch the stations and write them, keeping the writes only with --commit."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Fetching SLF snow depths{label}")
        )

        try:
            readings = fetch_snow_stations()
        except (requests.RequestException, ValueError) as exc:
            logger.error("fetch_snow_depths: SLF request failed: %s", exc)
            self.tally("failed", 1)
            raise CommandError(f"SLF measurement API failed: {exc}") from exc

        counts = dict.fromkeys(OUTCOMES, 0)
        for reading in readings:
            counts[store_snow_station(reading_values(reading), commit=commit)] += 1

        self.tally("stations", len(readings))
        for outcome in OUTCOMES:
            self.tally(outcome, counts[outcome])
        if verbosity >= 1:
            summary = ", ".join(f"{counts[o]} {o}" for o in OUTCOMES)
            self.stdout.write(f"  {len(readings)} stations: {summary}")
            if commit:
                self.stdout.write(self.style.SUCCESS("Done."))
            else:
                self.stdout.write(
                    self.style.SUCCESS(
                        "Read-only run complete. Nothing written. Pass --commit "
                        "to persist."
                    )
                )
        logger.info("fetch_snow_depths: commit=%s %s", commit, counts)
