"""
load_region_fixtures — reload the EAWS region fixtures, then relink centroids.

The region reference data (``MajorRegion`` / ``SubRegion`` / ``MicroRegion``)
ships as one fixture per country, ``apps/regions/fixtures/eaws_<CC>.json``.
No deploy loads them (SNOW-771): an operator reloads a country after its
fixture changes. Until SNOW-1674 that meant Django's own ``loaddata`` in a
Render shell, followed — every time, by memory — by
``link_region_centroid_locations --commit``, because ``loaddata`` resets
every column a fixture does not carry and none carries
``centroid_location``.

This command is both halves in one run, so the relink cannot be forgotten,
and it is a ``RegisteredCommand`` with ``mcp_runnable = True``, so a release
can name it as a ``Deploy-Step:`` that the ops MCP server's ``run_command``
can start (``tests/core/test_remote_commands.py`` refuses a release whose
steps it cannot).

Read-only by default: a bare run reads each named fixture and reports how
many objects of each model it holds. ``--commit`` loads them and relinks.

Usage:
    # Preview every country's fixture (default — no writes).
    uv run python manage.py load_region_fixtures

    # Reload Austria and Italy, then relink every region's centroid.
    uv run python manage.py load_region_fixtures AT IT --commit
"""

from __future__ import annotations

import json
import logging
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from typing import Any

from django.core.management import call_command

from apps.core.command_register import RegisteredCommand

logger = logging.getLogger(__name__)

# The countries with an EAWS fixture, in the order a full reload runs them.
COUNTRIES: tuple[str, ...] = ("CH", "AT", "FR", "IT")

FIXTURES_DIR = Path(__file__).resolve().parents[2] / "fixtures"


def fixture_name(country: str) -> str:
    """Return the ``loaddata`` name of one country's region fixture.

    Args:
        country: An ISO country code from ``COUNTRIES``.

    Returns:
        The fixture name, such as ``eaws_AT``.

    """
    return f"eaws_{country}"


def count_fixture(country: str) -> Counter[str]:
    """Count the objects in one country's fixture, by model label.

    Args:
        country: An ISO country code from ``COUNTRIES``.

    Returns:
        ``{"regions.microregion": 173, ...}`` for that fixture.

    """
    path = FIXTURES_DIR / f"{fixture_name(country)}.json"
    with path.open(encoding="utf-8") as handle:
        objects = json.load(handle)
    return Counter(obj["model"] for obj in objects)


class Command(RegisteredCommand):
    """Reload the named countries' region fixtures, then relink centroids.

    Read-only unless ``--commit``. There is no growable queryset to stream:
    the unit of work is a fixture file, at most four of them, so
    ``iterate_rows`` does not apply.
    """

    # Offered to the ops MCP server's run_command (apps.core.remote_commands):
    # the four fixtures load in well under a minute.
    mcp_runnable = True

    help = (
        "Reload the EAWS region fixtures for the named countries (default: "
        "all), then relink every region's centroid Location. Read-only "
        "unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "countries",
            nargs="*",
            choices=COUNTRIES,
            metavar="COUNTRY",
            help=f"Countries to reload, from {', '.join(COUNTRIES)} (default: all).",
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Load the fixtures and relink the centroids. Without this "
                "flag the command reports what it would load and writes nothing."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Report, or load and relink, the chosen countries' fixtures."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        countries: list[str] = list(dict.fromkeys(options["countries"])) or list(
            COUNTRIES
        )

        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Region fixtures for {', '.join(countries)}{flag_label}"
            )
        )

        total = 0
        for country in countries:
            counts = count_fixture(country)
            total += sum(counts.values())
            if verbosity >= 1:
                detail = ", ".join(
                    f"{n} {label}" for label, n in sorted(counts.items())
                )
                self.stdout.write(f"  {fixture_name(country)}: {detail}")

        self.tally("fixtures", len(countries))
        self.tally("objects", total)

        if not commit:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Read-only run complete — {total} object(s) would be "
                    "loaded, then every centroid relinked. Pass --commit to "
                    "persist."
                )
            )
            logger.info(
                "load_region_fixtures dry run: countries=%s objects=%d",
                countries,
                total,
            )
            return

        call_command(
            "loaddata",
            *(fixture_name(country) for country in countries),
            verbosity=verbosity,
            stdout=self.stdout,
            stderr=self.stderr,
        )
        # loaddata has just NULLed every reloaded region's centroid_location
        # (no fixture carries it), so relink in the same run. A relink
        # failure raises CommandError, which exits this command non-zero.
        call_command(
            "link_region_centroid_locations",
            "--commit",
            verbosity=verbosity,
            stdout=self.stdout,
            stderr=self.stderr,
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Done. {total} object(s) loaded and every centroid relinked."
            )
        )
        logger.info(
            "load_region_fixtures loaded: countries=%s objects=%d",
            countries,
            total,
        )
