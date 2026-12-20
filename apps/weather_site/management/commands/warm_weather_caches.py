"""
apps/weather_site/management/commands/warm_weather_caches.py — warm_weather_caches.

Fills the weather page's caches for the latest complete run before anyone
opens the page (SNOW-1711). The page's story and the encoded bodies of
``hours.json``, ``wind.json`` and ``air.json`` are cached on the run's
data, so new forecast data, a ``detect_storms`` run or a release that bumps
a cache's version empties them, and until now the first visitor waited
while they were built:

    Weather caches for the 2026-12-20 run [READ-ONLY]
      story  cached
      hours  would build
      wind   would build
      air    would build
    Done. 1 cached, 3 to build, 0 built, 0 skipped.

A read-only run builds nothing and says which caches are cached and which
it would build; ``--commit`` builds the missing ones. A JSON cache for a run
too few grid points hold the hours of is skipped, as its endpoint answers
404. The scheduler shares the web service's cache (``DatabaseCache``), so
a build here serves the page.

Scheduled hourly at :25 in ``schedule.py``, behind the
``schedule_warm_weather_caches`` switch: within the hour of the 05:30 grid
fetch, the 07:00 ``detect_storms`` run and any release.

Usage:
    # Which caches are cold, read-only.
    uv run python manage.py warm_weather_caches

    # Fill them.
    uv run python manage.py warm_weather_caches --commit
"""

from __future__ import annotations

import datetime as dt
import logging
from argparse import ArgumentParser
from collections.abc import Callable
from typing import Any

from django.core.cache import cache

from apps.core.command_register import RegisteredCommand
from apps.weather_site.services import air, hours, wind
from apps.weather_site.services.json_body import body_key
from apps.weather_site.services.story import (
    cached_story,
    latest_complete_run,
    story_cache_key,
)

logger = logging.getLogger(__name__)

# What each run's tally counts.
TALLIES = ("cached", "to_build", "built", "skipped")


def caches(
    run: dt.date,
) -> list[tuple[str, Callable[[], str | None], Callable[[], object]]]:
    """Return each cache's name, its key's getter and its builder, for ``run``.

    Args:
        run: The run's day.

    Returns:
        ``(name, key, build)``: ``key()`` is the cache key the page reads,
        or None when the run is not covered; ``build()`` fills it.

    """

    def body(module: Any) -> Callable[[], str | None]:
        """Return the getter of ``module``'s body key, or None uncovered."""

        def key() -> str | None:
            payload_key = module.cache_key(run)
            return body_key(payload_key) if payload_key else None

        return key

    return [
        ("story", lambda: story_cache_key(run), lambda: cached_story(run)),
        ("hours", body(hours), lambda: hours.hours_body(run)),
        ("wind", body(wind), lambda: wind.wind_body(run)),
        ("air", body(air), lambda: air.air_body(run)),
    ]


def warm(run: dt.date, *, commit: bool) -> list[tuple[str, str]]:
    """Return each cache's state for ``run``, building the cold ones on commit.

    Args:
        run: The run's day.
        commit: Whether to build a cache that is missing.

    Returns:
        ``(name, state)`` per cache, ``state`` one of ``TALLIES``.

    """
    states: list[tuple[str, str]] = []
    for name, key, build in caches(run):
        cache_key = key()
        if cache_key is None:
            state = "skipped"
        elif cache.get(cache_key) is not None:
            state = "cached"
        elif commit:
            build()
            state = "built"
        else:
            state = "to_build"
        states.append((name, state))
    return states


class Command(RegisteredCommand):
    """Fill the weather page's caches for the latest complete run.

    SNOW-602 exempt: no row loop — it checks four cache keys and builds
    each missing aggregate once, printing a line per cache.
    """

    # Four cache builds; seconds, at most a minute on a cold cache.
    mcp_runnable = True

    help = (
        "Fill the weather page's caches (story, hours, wind and air) for the "
        "latest complete run. Read-only unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Build the caches that are missing. Without it nothing is built.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Report, and with --commit fill, each cold cache."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        counts = dict.fromkeys(TALLIES, 0)
        run = latest_complete_run()
        if run is None:
            for name in TALLIES:
                self.tally(name, 0)
            self.stdout.write("No complete run: nothing to warm.")
            return
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Weather caches for the {run} run{flag_label}")
        )
        for name, state in warm(run, commit=commit):
            counts[state] += 1
            if verbosity >= 1:
                label = "would build" if state == "to_build" else state
                self.stdout.write(f"  {name:<6} {label}")
        for name in TALLIES:
            self.tally(name, counts[name])
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {counts['cached']} cached, {counts['to_build']} to "
                    f"build, {counts['built']} built, {counts['skipped']} skipped."
                )
            )
