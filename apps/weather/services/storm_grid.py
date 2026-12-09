"""
apps/weather/services/storm_grid.py — How the storm grid chooses its points (SNOW-1641).

The pure half of the storm grid, shared by ``generate_storm_grid`` (whose
read-only run walks every square inline, to count) and
``generate_grid_row_task`` (which writes one latitude row of squares).

**How a point is chosen.** The box 43.5–48.5 N, 5–16.5 E is cut into
10 km squares from a fixed corner (43.5 N, 5 E): rows 10 km of latitude
apart, each row's columns 10 km of longitude apart at the row's centre
latitude. Each square is sampled at a fixed 3×3 lattice, at 1/6, 3/6 and
5/6 of each side, rounded to 4 dp: no randomness, so a run gives the same
coordinates every time, however the squares are batched. The samples'
heights come from Open-Meteo's elevation endpoint, a hundred to a request
(eleven squares of nine), each request after its turn on the shared
``open-meteo`` slot. A square keeps the sample nearest the band's
midpoint, 2,250 m by default, among those inside the band, 2,000–2,500 m;
a square with none inside gives no point.

**Country.** Each kept point's country is that of the avalanche region
holding it (``regions_for_points``, then the region's major region);
blank when it falls outside every region we hold.

**Writing.** ``upsert_points`` writes on the rounded coordinate in one
transaction: an unchanged point is left alone, a moved height or country
is updated, and nothing is deleted.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable, Iterator
from typing import NamedTuple

from django.db import transaction

from apps.core.command_tasks import wait_for_slot
from apps.ingest.public import fetch_elevations
from apps.locations.services.elevation import OPEN_METEO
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


def row_cells(row: int) -> list[Cell]:
    """Return one latitude row's squares, west to east.

    Args:
        row: The row's index, 0 at the box's southern edge.

    Returns:
        The row's squares; empty for a row outside the box.

    """
    return [cell for cell in grid_cells() if cell.row == row]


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


def choose_points(
    cells: Iterable[Cell], low: float, high: float, delay: float
) -> Iterator[Choice]:
    """Yield each square's chosen sample, looking heights up in batches.

    Squares are looked up ``CELLS_PER_LOOKUP`` to a request, each request
    after its turn on the ``open-meteo`` slot. The batching never changes
    a choice: each square's choice reads its own nine heights alone.

    Args:
        cells: The squares, in walk order; a countdown may wrap them.
        low: The band's floor.
        high: The band's ceiling.
        delay: The pace on the ``open-meteo`` slot, in seconds.

    Yields:
        The chosen sample of each square that has one.

    Raises:
        requests.RequestException: An elevation request failed; the caller
            decides whether it opens the breaker.

    """
    pending: list[Cell] = []
    for cell in cells:
        pending.append(cell)
        if len(pending) == CELLS_PER_LOOKUP:
            yield from _choose_batch(pending, low, high, delay)
            pending = []
    if pending:
        yield from _choose_batch(pending, low, high, delay)


def _choose_batch(
    cells: list[Cell], low: float, high: float, delay: float
) -> Iterator[Choice]:
    """Look up a batch of squares' samples and yield each square's choice.

    Args:
        cells: At most ``CELLS_PER_LOOKUP`` squares.
        low: The band's floor.
        high: The band's ceiling.
        delay: The pace on the ``open-meteo`` slot, in seconds.

    """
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


def upsert_points(chosen: list[Choice], found: list[str]) -> int:
    """Upsert every chosen point on its coordinate, in one transaction.

    A point already held with the same height and country is left alone,
    so a second run writes nothing. No point is deleted.

    Args:
        chosen: The kept samples.
        found: Their countries, in the same order.

    Returns:
        The points created or changed.

    """
    written = 0
    with transaction.atomic():
        held = {
            (point.latitude, point.longitude): point
            for point in GridPoint.objects.filter(
                latitude__in={choice.latitude for choice in chosen}
            ).only("id", "latitude", "longitude", "elevation_m", "country")
        }
        for choice, country in zip(chosen, found, strict=True):
            point = held.get((choice.latitude, choice.longitude))
            if point is None:
                GridPoint.objects.create(
                    latitude=choice.latitude,
                    longitude=choice.longitude,
                    elevation_m=choice.elevation_m,
                    country=country,
                )
            elif (point.elevation_m, point.country) != (choice.elevation_m, country):
                point.elevation_m = choice.elevation_m
                point.country = country
                point.save(update_fields=["elevation_m", "country", "updated_at"])
            else:
                continue
            written += 1
    return written
