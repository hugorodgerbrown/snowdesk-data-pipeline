"""
apps/weather/services/grid_areas.py — Connected areas of the storm grid (SNOW-1694).

The storm grid has one point per 10 km square of the Alps, sampled
anywhere in its square. Two points are *neighbours* when they lie within
``NEIGHBOUR_KM`` of each other, so points in squares that touch are
usually neighbours and a gap of a square or more breaks the link. A
*connected area* is a set of points that neighbours link together.

Storm detection (``storm_detection.py``) reads a day's significant points
as areas: a storm is a large connected area, wherever it lies and however
many borders it crosses.

  neighbours(coordinates)
      Each point's neighbours, found with a spatial bucket so only points
      in nearby cells are compared, never every pair.

  connected_areas(members, adjacency)
      The connected areas among ``members``, largest first.

Pure: no Django, no database.
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping

logger = logging.getLogger(__name__)

# Two grid points closer than this, in km, are neighbours.
NEIGHBOUR_KM = 20.0

# Mean radius of the Earth, in km.
EARTH_RADIUS_KM = 6371.0

# Km per degree of latitude.
KM_PER_DEGREE = math.pi * EARTH_RADIUS_KM / 180.0

# (latitude, longitude) in degrees.
Coordinate = tuple[float, float]

# {point pk: the pks of its neighbours}.
Adjacency = dict[int, frozenset[int]]


def distance_km(a: Coordinate, b: Coordinate) -> float:
    """Return the great-circle distance between two points, in km.

    Args:
        a: The first point's (latitude, longitude).
        b: The second point's (latitude, longitude).

    Returns:
        The haversine distance.

    """
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    half = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(min(1.0, math.sqrt(half)))


def neighbours(
    coordinates: Mapping[int, Coordinate], within_km: float = NEIGHBOUR_KM
) -> Adjacency:
    """Return each point's neighbours: the other points within ``within_km``.

    Points are dropped into cells at least ``within_km`` wide at the
    grid's most northerly latitude, where a degree of longitude is
    shortest, so any two neighbours lie in the same cell or in touching
    ones. Only those are compared.

    Args:
        coordinates: ``{point pk: (latitude, longitude)}``.
        within_km: The neighbour distance.

    Returns:
        ``{point pk: its neighbours}``, every point present, an isolated
        one with none.

    """
    if not coordinates:
        return {}
    lat_step = within_km / KM_PER_DEGREE
    northmost = max(abs(lat) for lat, _lon in coordinates.values())
    # Close to a pole a degree of longitude has no length; one cell wraps it.
    cos_lat = max(math.cos(math.radians(northmost)), 1e-6)
    lon_step = within_km / (KM_PER_DEGREE * cos_lat)
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    for pk, (lat, lon) in coordinates.items():
        cells[(math.floor(lat / lat_step), math.floor(lon / lon_step))].append(pk)
    found: dict[int, set[int]] = {pk: set() for pk in coordinates}
    for (row, column), members in cells.items():
        nearby = [
            other
            for d_row in (-1, 0, 1)
            for d_column in (-1, 0, 1)
            for other in cells.get((row + d_row, column + d_column), [])
        ]
        for pk in members:
            here = coordinates[pk]
            for other in nearby:
                if other != pk and distance_km(here, coordinates[other]) <= within_km:
                    found[pk].add(other)
    return {pk: frozenset(others) for pk, others in found.items()}


def connected_areas(
    members: Iterable[int], adjacency: Mapping[int, Iterable[int]]
) -> list[frozenset[int]]:
    """Return the connected areas among ``members``, largest first.

    Only members link: a neighbour outside ``members`` never joins two
    areas through itself.

    Args:
        members: The points to group, e.g. one day's significant points.
        adjacency: Every point's neighbours, from ``neighbours``.

    Returns:
        The areas, largest first, then by their smallest pk.

    """
    wanted = set(members)
    seen: set[int] = set()
    areas: list[frozenset[int]] = []
    for start in sorted(wanted):
        if start in seen:
            continue
        area = {start}
        queue = [start]
        seen.add(start)
        while queue:
            pk = queue.pop()
            for other in adjacency.get(pk, ()):
                if other in wanted and other not in seen:
                    seen.add(other)
                    area.add(other)
                    queue.append(other)
        areas.append(frozenset(area))
    return sorted(areas, key=lambda area: (-len(area), min(area)))
