"""
apps/map/management/commands/warm_map_feeds.py — warm_map_feeds.

Builds the map's stored feeds before anybody asks for them (SNOW-1787):
ratings, sub-levels, bulletin outlines, problem terrain and weather, for
every day on the map's date track, and the whole season where the map asks
for it (``apps/map/services/feed_bodies.py``):

    Stored map feeds [READ-ONLY]
      RATINGS          4 unchanged, 92 settled, 1 to build
      ...
    Done. 12 unchanged, 360 settled, 3 to build, 0 built, 0 failed, 0 deleted.

Read-only it builds nothing. ``--commit`` builds each answer that is
missing or whose source tables have changed, printing a line for each one.
A day no scheduled ingest can change is ``settled`` and is not compared
with its tables again: after rewriting past days by hand, pass
``--from <day>``. An answer that cannot be built is logged and counted
``failed``, the rest are still built, and the command exits non-zero.

Scheduled every five minutes in ``schedule.py``, behind the
``schedule_warm_map_feeds`` switch, and run straight after each
``fetch_bulletins``.

Usage:
    # What is out of date, read-only.
    uv run python manage.py warm_map_feeds

    # Build it.
    uv run python manage.py warm_map_feeds --commit

    # After rewriting past days.
    uv run python manage.py warm_map_feeds --from 2026-11-01 --commit
"""

from __future__ import annotations

import datetime as dt
import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_register import RegisteredCommand
from apps.map.api import GROUPINGS_FEED, RATINGS_FEED, SUBDIVISIONS_FEED, WEATHER_FEED
from apps.map.models import FeedBody
from apps.map.problem_terrain import PROBLEM_TERRAIN_FEED
from apps.map.services.feed_bodies import BUILT, DELETED, FAILED, STATES, warm

logger = logging.getLogger(__name__)

# Every stored feed, in the order they are built.
FEEDS = (
    RATINGS_FEED,
    SUBDIVISIONS_FEED,
    GROUPINGS_FEED,
    PROBLEM_TERRAIN_FEED,
    WEATHER_FEED,
)


def _summary(counts: dict[str, int], *, zeros: bool) -> str:
    """Return counts as prose, ``"4 unchanged, 1 to build"``.

    Args:
        counts: How many variants ended in each state.
        zeros: Whether to name a state nothing ended in.

    Returns:
        The summary.

    """
    parts = [
        f"{n} {state.replace('_', ' ')}" for state, n in counts.items() if n or zeros
    ]
    return ", ".join(parts) or "nothing to do"


class Command(RegisteredCommand):
    """Build the map's stored feeds that are missing or out of date.

    SNOW-602 exempt: no row loop — it walks the feeds' variants, a few per
    day of the season, holding each stored row without its body.
    """

    # A few seconds when nothing changed; minutes for a whole season.
    mcp_runnable = True

    help = (
        "Build the map's stored feeds (ratings, sub-levels, outlines, problem "
        "terrain, weather) that are missing or out of date. Read-only unless "
        "--commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Build and store what is out of date. Without it nothing is built.",
        )
        parser.add_argument(
            "--from",
            dest="from_day",
            type=dt.date.fromisoformat,
            metavar="YYYY-MM-DD",
            help="Compare settled days from this one on as well, after a rewrite.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Report, and with --commit build, each feed's out-of-date answers."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        flag_label = "" if commit else " [READ-ONLY]"
        if verbosity >= 1:
            self.stdout.write(
                self.style.MIGRATE_HEADING(f"Stored map feeds{flag_label}")
            )
        counts = {feed.name: dict.fromkeys(STATES, 0) for feed in FEEDS}
        for feed, label, state in warm(
            FEEDS, commit=commit, recheck_from=options["from_day"]
        ):
            counts[feed.name][state] += 1
            if commit and verbosity >= 1 and state in (BUILT, DELETED, FAILED):
                self.stdout.write(f"    {state} {label}")
        totals = {state: sum(c[state] for c in counts.values()) for state in STATES}
        for state, n in totals.items():
            self.tally(state, n)
        if verbosity >= 1:
            self._report(counts, totals)
        if totals[FAILED]:
            raise CommandError(f"{totals[FAILED]} stored map feeds could not be built.")

    def _report(
        self, counts: dict[FeedBody.Feed, dict[str, int]], totals: dict[str, int]
    ) -> None:
        """Print how each feed's variants ended, then the totals.

        Args:
            counts: Variants by state, per feed.
            totals: Variants by state, over every feed.

        """
        for name, held in counts.items():
            self.stdout.write(f"  {name:<16} {_summary(held, zeros=False)}")
        self.stdout.write(self.style.SUCCESS(f"Done. {_summary(totals, zeros=True)}."))
