"""
apps/weather/management/commands/generate_storm_grid.py — Make the storm grid.

Makes the storm grid (SNOW-1641): about one ``GridPoint`` per 10 km square
of mountain terrain across France, Switzerland, Austria and Italy, each
forecast once a day by ``fetch_storm_grid``. How a square's point is
chosen, and its country, is ``apps.weather.services.storm_grid``: a fixed
3×3 lattice per square, heights from Open-Meteo's elevation endpoint a
hundred to a request, the sample nearest the band's midpoint kept.
``--min-elevation`` and ``--max-elevation`` move the band (2,000–2,500 m
by default).

**Dry run by default.** Without ``--commit`` it walks every square inline
and still asks Open-Meteo for the heights, since that is the only way to
count, but writes nothing. Tallies ``cells`` and ``points_found``. A 429
or an outage opens the ``open-meteo`` breaker and fails the run.

**``--commit`` only enqueues** (AGENTS.md command rule 7): one
``generate_grid_row_task`` per latitude row of squares, through
``enqueue_each``, paced on the shared ``open-meteo`` slot. Each task
upserts its row's points on their rounded coordinates, so a second run
writes nothing but a point whose height or country moved; a point a
narrower band no longer chooses is left in place. Tallies ``cells``
(computed, no request) and ``enqueued``, ``already_queued`` and
``failed``; exits non-zero when a task run inline failed.

Offered to the ops MCP server's ``run_command``: it only enqueues, so it
finishes in seconds. Staging's ``run_command`` refuses (tasks run inline
there), so staging runs it from a shell.

Usage:
    # Count the points the default band gives — writes nothing.
    uv run python manage.py generate_storm_grid

    # Try a different band.
    uv run python manage.py generate_storm_grid --min-elevation 1800 \
        --max-elevation 2400

    # Enqueue one task per row of squares.
    uv run python manage.py generate_storm_grid --commit
"""

from __future__ import annotations

import logging
import math
from argparse import ArgumentParser
from typing import Any

import requests
from django.core.management.base import CommandError

from apps.core.command_iteration import countdown, non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import back_off, enqueue_each
from apps.ingest.public import upstream_unavailable
from apps.locations.services.elevation import OPEN_METEO, OPEN_METEO_BACK_OFF_S
from apps.weather.services.grid_tasks import generate_grid_row_task
from apps.weather.services.storm_grid import (
    CELLS_PER_LOOKUP,
    DEFAULT_MAX_ELEVATION_M,
    DEFAULT_MIN_ELEVATION_M,
    Cell,
    Choice,
    choose_points,
    countries,
    grid_cells,
)

logger = logging.getLogger(__name__)

# Seconds between one elevation request and the next: the courtesy pace
# fill_location_elevations uses for the same endpoint.
DEFAULT_DELAY_S = 0.2


class Command(RegisteredCommand):
    """Count the storm grid's points or, with --commit, enqueue their rows.

    Read-only by default: it counts the points the band gives. Exits
    non-zero when a lookup, or a row task run inline, failed.
    """

    # Offered to the ops MCP server's run_command (apps.core.remote_commands):
    # with --commit it only enqueues, so it finishes in seconds.
    mcp_runnable = True

    help = (
        "Choose about one storm-grid point per 10 km square of terrain in "
        "the height band across the Alps. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Enqueue one task per row of squares, each writing its "
                "points. Without this flag the command only counts."
            ),
        )
        parser.add_argument(
            "--min-elevation",
            type=float,
            default=DEFAULT_MIN_ELEVATION_M,
            help=(f"The band's floor in metres (default {DEFAULT_MIN_ELEVATION_M:g})."),
        )
        parser.add_argument(
            "--max-elevation",
            type=float,
            default=DEFAULT_MAX_ELEVATION_M,
            help=(
                f"The band's ceiling in metres (default {DEFAULT_MAX_ELEVATION_M:g})."
            ),
        )
        parser.add_argument(
            "--delay",
            type=non_negative_float,
            default=DEFAULT_DELAY_S,
            help=(
                f"Seconds between one elevation request and the next "
                f"(default {DEFAULT_DELAY_S}). 0 disables the pacing."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Count the grid's points, or enqueue one task per row to write them."""
        commit: bool = options["commit"]
        low: float = options["min_elevation"]
        high: float = options["max_elevation"]
        delay: float = options["delay"]
        verbosity: int = options["verbosity"]
        if low > high:
            raise CommandError(
                f"--min-elevation ({low:g}) is above --max-elevation ({high:g})."
            )

        cells = grid_cells()
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Storm grid: {len(cells)} square(s), band {low:g}–{high:g} m"
                f"{flag_label}"
            )
        )
        self.tally("cells", len(cells))
        if commit:
            self._enqueue(cells, low, high, delay, verbosity)
        else:
            self._count(cells, low, high, delay, verbosity)

    def _enqueue(
        self, cells: list[Cell], low: float, high: float, delay: float, verbosity: int
    ) -> None:
        """Enqueue one row task per latitude row of squares.

        Args:
            cells: Every square, in walk order.
            low: The band's floor.
            high: The band's ceiling.
            delay: The pace on the ``open-meteo`` slot, between requests.
            verbosity: Django's ``--verbosity``.

        Raises:
            CommandError: A task run inline failed.

        """
        souths: dict[int, float] = {}
        widths: dict[int, int] = {}
        for cell in cells:
            souths.setdefault(cell.row, cell.south)
            widths[cell.row] = widths.get(cell.row, 0) + 1
        rows = sorted(souths)
        # A row task makes one request per CELLS_PER_LOOKUP squares, each
        # after ``delay`` on the slot: the widest row's spread is the stagger.
        lookups = max(
            (math.ceil(width / CELLS_PER_LOOKUP) for width in widths.values()),
            default=1,
        )
        counts = enqueue_each(
            self,
            rows,
            generate_grid_row_task,
            args=lambda row: (row, low, high, delay),
            describe=lambda row: f"row {row} ({souths[row]:.3f} N)",
            commit=True,
            verbosity=verbosity,
            pace=delay * lookups,
        )
        logger.info(
            "generate_storm_grid finished: cells=%d enqueued=%d "
            "already_queued=%d failed=%d",
            len(cells),
            counts.enqueued,
            counts.already_queued,
            counts.failed,
        )
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {counts.enqueued} row(s) of {len(cells)} square(s) "
                    f"enqueued, {counts.already_queued} already queued, "
                    f"{counts.failed} failed."
                )
            )
        if counts.failed:
            raise CommandError(
                f"generate_storm_grid completed with {counts.failed} row "
                f"failure(s). Check logs for details."
            )

    def _count(
        self, cells: list[Cell], low: float, high: float, delay: float, verbosity: int
    ) -> None:
        """Walk every square inline and count the points, writing nothing.

        Args:
            cells: Every square, in walk order.
            low: The band's floor.
            high: The band's ceiling.
            delay: The pace on the ``open-meteo`` slot, between requests.
            verbosity: Django's ``--verbosity``.

        Raises:
            CommandError: An elevation lookup failed.

        """
        walk = countdown(
            self,
            cells,
            total=len(cells),
            verbosity=verbosity,
            label="square(s)",
            describe=Cell.label,
        )
        try:
            chosen: list[Choice] = list(choose_points(walk, low, high, delay))
        except requests.RequestException as exc:
            if upstream_unavailable(exc) or (
                isinstance(exc, requests.HTTPError)
                and exc.response is not None
                and exc.response.status_code == 429
            ):
                back_off(OPEN_METEO, OPEN_METEO_BACK_OFF_S)
            raise CommandError(
                f"generate_storm_grid: elevation lookup failed ({exc}); "
                f"nothing was written."
            ) from exc
        found = countries(chosen)
        if verbosity >= 2:
            for choice, country in zip(chosen, found, strict=True):
                self.stdout.write(
                    f"  {choice.latitude:.4f},{choice.longitude:.4f} "
                    f"@{choice.elevation_m:.0f}m {country or '-'}"
                )
        self.tally("points_found", len(chosen))
        logger.info(
            "generate_storm_grid finished: cells=%d found=%d (read-only)",
            len(cells),
            len(chosen),
        )
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {len(chosen)} point(s) found in {len(cells)} "
                    f"square(s); nothing written."
                )
            )
