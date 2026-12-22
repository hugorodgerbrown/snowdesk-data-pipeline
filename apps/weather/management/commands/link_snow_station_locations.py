"""
apps/weather/management/commands/link_snow_station_locations.py — SLF station points.

Makes every Swiss SLF snow station a weather point (SNOW-1726), through
``apps.weather.services.snow_station_links``: a curated, unretired resort's
point within 1 km and 100 m takes the station, and its forecast is fetched
there; any other station gets a named point of its own, at its own
coordinate and height (``SnowStation.owns_location``). Only an owned point
is ever moved, renamed or re-heighted. A station that is no longer
eligible — a ridge station, one silent for 14 days, one outside
Switzerland — keeps its own point, inactive (``location_active``), or lets
a shared resort point go.

Without ``--commit`` it plans and prints how many stations would be
created, linked, relinked, unlinked, moved and left unchanged, writing
nothing. With it, the plan is written in one transaction and each changed
station's id and label are printed.

Not a streamed row walk (rule 5 of ``docs/management-commands.md``): the
stations are matched to the resort points as a whole, nearest pair first,
so the plan needs every eligible station at once. About 400 stations and
a few thousand points: seconds, inline.

Run after ``fetch_snow_depths`` has filled ``SnowStation`` and after a
resort point is added or moved. Then ``fetch_weather --commit`` mirrors the
change to the weather service.

Usage:
    # Preview — writes nothing.
    uv run python manage.py link_snow_station_locations

    # Write.
    uv run python manage.py link_snow_station_locations --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_register import RegisteredCommand
from apps.weather.services.snow_station_links import (
    OUTCOMES,
    UNCHANGED,
    LinkPlan,
    apply_plan,
    plan_links,
)

logger = logging.getLogger(__name__)


class Command(RegisteredCommand):
    """Link every Swiss SLF snow station to its weather point."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Make every Swiss SLF snow station a weather point: a resort point "
        "within 1 km and 100 m, or a named point of its own. Read-only "
        "unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the links. Without it the plan is counted only.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Plan the links and, with --commit, write them."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        label = "" if commit else " [READ-ONLY]"
        if verbosity >= 1:
            self.stdout.write(
                self.style.MIGRATE_HEADING(f"Linking SLF snow stations{label}")
            )

        try:
            plan = plan_links(timezone.now())
            if commit:
                apply_plan(plan)
        except Exception as exc:  # noqa: BLE001 — any failure is reported as a non-zero exit
            logger.exception("link_snow_station_locations failed")
            self.tally("failed", 1)
            raise CommandError(f"link_snow_station_locations failed: {exc}") from exc

        for outcome in OUTCOMES:
            self.tally(outcome, plan.counts[outcome])
        if verbosity >= 1:
            self._report(plan, commit=commit)
        logger.info("link_snow_station_locations: commit=%s %s", commit, plan.counts)

    def _report(self, plan: LinkPlan, *, commit: bool) -> None:
        """Print the changed stations on a commit, then the counts.

        Args:
            plan: The plan, applied or not.
            commit: Whether it was written.

        """
        if commit:
            for change in plan.changes:
                if change.outcome == UNCHANGED:
                    continue
                station = change.station
                self.stdout.write(
                    f"  {station.pk} {station.code} {station.label}: {change.outcome}"
                )
        summary = ", ".join(f"{plan.counts[o]} {o}" for o in OUTCOMES)
        self.stdout.write(f"  {len(plan.changes)} stations: {summary}")
        if commit:
            self.stdout.write(self.style.SUCCESS("Done."))
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    "Read-only run complete. Nothing written. Pass --commit to persist."
                )
            )
