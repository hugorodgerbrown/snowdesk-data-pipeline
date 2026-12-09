"""
apps/weather/management/commands/generate_storm_grid.py — Make the storm grid.

Makes the storm grid (SNOW-1641): about one ``GridPoint`` per 10 km square
of mountain terrain across France, Switzerland, Austria and Italy, each
forecast once a day by ``fetch_storm_grid``.

**How a point is chosen.** The box 43.5–48.5 N, 5–16.5 E is cut into
10 km squares from a fixed corner (43.5 N, 5 E): rows 10 km of latitude
apart, each row's columns 10 km of longitude apart at the row's centre
latitude. Each square is sampled at a fixed 3×3 lattice, at 1/6, 3/6 and
5/6 of each side, rounded to 4 dp: no randomness, so a run gives the same
coordinates every time. The samples' heights come from Open-Meteo's
elevation endpoint, a hundred to a request (eleven squares of nine), each
request after its turn on the shared ``open-meteo`` slot. A square keeps
the sample nearest the band's midpoint, 2,250 m by default, among those
inside the band, 2,000–2,500 m; a square with none inside gives no point.
``--min-elevation`` and ``--max-elevation`` move the band.

**Country.** Each kept point's country is that of the avalanche region
holding it (``regions_for_points``, then the region's major region);
blank when it falls outside every region we hold. The grid is collected
there all the same.

**Dry run by default.** Without ``--commit`` it still asks Open-Meteo for
the heights, since that is the only way to count, but writes nothing.
``--commit`` upserts each point on its rounded coordinate, so a second run
writes nothing but a point whose height or country moved. A point a
narrower band no longer chooses is left in place.

Tallies ``cells``, ``points_found`` and ``points_written``.

Not offered to the ops MCP server: it is a one-off per environment (the
deploy step ``generate_storm_grid --commit``), and its ~450 paced
elevation requests hold the worker for several minutes.

Usage:
    # Count the points the default band gives — writes nothing.
    uv run python manage.py generate_storm_grid

    # Try a different band.
    uv run python manage.py generate_storm_grid --min-elevation 1800 \
        --max-elevation 2400

    # Write the grid.
    uv run python manage.py generate_storm_grid --commit
"""

from __future__ import annotations

import logging
import math
from argparse import ArgumentParser
from collections.abc import Iterator
from typing import Any, NamedTuple

import requests
from django.core.management.base import CommandError
from django.db import transaction

from apps.core.command_iteration import countdown, non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import back_off, wait_for_slot
from apps.ingest.public import fetch_elevations, upstream_unavailable
from apps.locations.services.elevation import OPEN_METEO, OPEN_METEO_BACK_OFF_S
from apps.regions.models import MicroRegion
from apps.regions.services.point_match import regions_for_points
from apps.weather.models import GridPoint

logger = logging.getLogger(__name__)

# The box the grid covers, in degrees, and the corner every square is
# measured from: the Alps from Provence to the Austrian east.
SOUTH = 43.5
NORTH = 48.5
WEST = 5.0
EAST = 16.5

# A square's side, and the kilometres in a degree of latitude.
CELL_KM = 10.0
KM_PER_DEGREE = 111.32

# Where in a square each sample sits, as a share of its side: a 3×3 lattice.
LATTICE = (1 / 6, 3 / 6, 5 / 6)

# Squares looked up per elevation request: 11 × 9 samples = 99, inside
# Open-Meteo's 100 coordinates a request.
CELLS_PER_LOOKUP = 11

# The default height band, in metres; the target is its midpoint.
DEFAULT_MIN_ELEVATION_M = 2000.0
DEFAULT_MAX_ELEVATION_M = 2500.0

# Seconds between one elevation request and the next: the courtesy pace
# fill_location_elevations uses for the same endpoint.
DEFAULT_DELAY_S = 0.2

# Coordinates are kept to 4 dp: about 10 m, and the key a re-run upserts on.
PLACES = 4


class Cell(NamedTuple):
    """One 10 km square: its row and column, south-west corner and size."""

    row: int
    column: int
    south: float
    west: float
    height: float
    width: float

    def samples(self) -> list[tuple[float, float]]:
        """Return the square's nine lattice samples, ``(lat, lon)`` to 4 dp."""
        return [
            (
                round(self.south + down * self.height, PLACES),
                round(self.west + across * self.width, PLACES),
            )
            for down in LATTICE
            for across in LATTICE
        ]

    def label(self) -> str:
        """Return the square's countdown label."""
        return f"r{self.row} c{self.column} ({self.south:.4f},{self.west:.4f})"


class Choice(NamedTuple):
    """The sample a square keeps."""

    latitude: float
    longitude: float
    elevation_m: float


def grid_cells() -> list[Cell]:
    """Return every square of the box, south to north, west to east.

    Returns:
        The squares whose south-west corner lies inside the box.

    """
    height = CELL_KM / KM_PER_DEGREE
    cells: list[Cell] = []
    row = 0
    while (south := SOUTH + row * height) < NORTH:
        centre = math.radians(south + height / 2)
        width = CELL_KM / (KM_PER_DEGREE * math.cos(centre))
        column = 0
        while (west := WEST + column * width) < EAST:
            cells.append(Cell(row, column, south, west, height, width))
            column += 1
        row += 1
    return cells


def choose(
    samples: list[tuple[float, float]],
    heights: list[float],
    low: float,
    high: float,
) -> Choice | None:
    """Return the sample nearest the band's midpoint, among those inside it.

    Args:
        samples: One square's samples, in lattice order.
        heights: Their heights in metres, in the same order.
        low: The band's floor, inclusive.
        high: The band's ceiling, inclusive.

    Returns:
        The chosen sample — the first in lattice order on a tie — or None
        when no sample is inside the band.

    """
    target = (low + high) / 2
    best: Choice | None = None
    for (latitude, longitude), height in zip(samples, heights, strict=True):
        if not low <= height <= high:
            continue
        if best is None or abs(height - target) < abs(best.elevation_m - target):
            best = Choice(latitude, longitude, height)
    return best


def countries(choices: list[Choice]) -> list[str]:
    """Return each chosen point's country: its avalanche region's, else blank.

    Args:
        choices: The kept samples.

    Returns:
        One upper-case ISO code per choice, in order; ``""`` outside every
        region.

    """
    regions = regions_for_points([(c.latitude, c.longitude) for c in choices])
    by_region = dict(MicroRegion.objects.values_list("pk", "subregion__major__country"))
    return [
        (by_region.get(region.pk) or "").upper() if region is not None else ""
        for region in regions
    ]


class Command(RegisteredCommand):
    """Choose the storm grid's points and, with --commit, write them.

    Read-only by default: it counts the points the band gives.
    """

    help = (
        "Choose about one storm-grid point per 10 km square of terrain in "
        "the height band across the Alps. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the points. Without this flag the command only counts.",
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
        """Walk the squares, choose a point in each, and write them."""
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
        try:
            chosen = list(self._walk(cells, low, high, delay, verbosity))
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
        written = self._write(chosen, found) if commit else 0

        self.tally("cells", len(cells))
        self.tally("points_found", len(chosen))
        self.tally("points_written", written)
        logger.info(
            "generate_storm_grid finished: cells=%d found=%d written=%d commit=%s",
            len(cells),
            len(chosen),
            written,
            commit,
        )
        if verbosity >= 1:
            outcome = f"{written} written" if commit else "nothing written"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {len(chosen)} point(s) found in {len(cells)} "
                    f"square(s); {outcome}."
                )
            )

    def _walk(
        self, cells: list[Cell], low: float, high: float, delay: float, verbosity: int
    ) -> Iterator[Choice]:
        """Yield each square's chosen sample, looking heights up in batches.

        Args:
            cells: The squares, in walk order.
            low: The band's floor.
            high: The band's ceiling.
            delay: The pace on the ``open-meteo`` slot.
            verbosity: Django's ``--verbosity``.

        Yields:
            The chosen sample of each square that has one.

        """
        pending: list[Cell] = []
        for cell in countdown(
            self,
            cells,
            total=len(cells),
            verbosity=verbosity,
            label="square(s)",
            describe=Cell.label,
        ):
            pending.append(cell)
            if len(pending) == CELLS_PER_LOOKUP:
                yield from self._choose(pending, low, high, delay)
                pending = []
        if pending:
            yield from self._choose(pending, low, high, delay)

    @staticmethod
    def _choose(
        cells: list[Cell], low: float, high: float, delay: float
    ) -> Iterator[Choice]:
        """Look up a batch of squares' samples and yield each square's choice."""
        samples = [cell.samples() for cell in cells]
        heights = fetch_elevations(
            [sample for group in samples for sample in group],
            before_request=lambda: wait_for_slot(OPEN_METEO, delay),
        )
        for index, group in enumerate(samples):
            start = index * len(LATTICE) ** 2
            choice = choose(group, heights[start : start + len(group)], low, high)
            if choice is not None:
                yield choice

    @staticmethod
    def _write(chosen: list[Choice], found: list[str]) -> int:
        """Upsert every chosen point on its coordinate, in one transaction.

        A point already held with the same height and country is left
        alone, so a second run writes nothing.

        Returns:
            The points created or changed.

        """
        held = {
            (point.latitude, point.longitude): point
            for point in GridPoint.objects.only(
                "id", "latitude", "longitude", "elevation_m", "country"
            )
        }
        written = 0
        with transaction.atomic():
            for choice, country in zip(chosen, found, strict=True):
                point = held.get((choice.latitude, choice.longitude))
                if point is None:
                    GridPoint.objects.create(
                        latitude=choice.latitude,
                        longitude=choice.longitude,
                        elevation_m=choice.elevation_m,
                        country=country,
                    )
                elif (point.elevation_m, point.country) != (
                    choice.elevation_m,
                    country,
                ):
                    point.elevation_m = choice.elevation_m
                    point.country = country
                    point.save(update_fields=["elevation_m", "country", "updated_at"])
                else:
                    continue
                written += 1
        return written
