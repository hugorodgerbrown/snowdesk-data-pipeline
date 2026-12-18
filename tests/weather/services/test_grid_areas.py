"""
tests/weather/services/test_grid_areas.py — connected areas of the storm grid (SNOW-1694).

Covers ``apps.weather.services.grid_areas``: neighbours within
``NEIGHBOUR_KM`` on a 10 km grid, found by the spatial bucket the same as
by comparing every pair; connected areas largest first; a storm across a
border as one area; an isolated snowy spot as its own; and a gap of one
square splitting an area in two.
"""

from __future__ import annotations

import itertools

import pytest

from apps.weather.services.grid_areas import (
    NEIGHBOUR_KM,
    Coordinate,
    connected_areas,
    distance_km,
    neighbours,
)

# One 10 km square of latitude, in degrees, and of longitude at 46° N.
LAT_STEP = 10 / 111.195
LON_STEP = 10 / (111.195 * 0.6947)


def square(row: float, column: float) -> Coordinate:
    """Return the centre of the grid square at ``row``, ``column`` from 46° N, 7° E."""
    return (46.0 + row * LAT_STEP, 7.0 + column * LON_STEP)


def block(rows: int, columns: int, first_pk: int = 1, column0: int = 0) -> dict:
    """Return ``{pk: coordinate}`` for a ``rows`` × ``columns`` block of squares."""
    return {
        first_pk + n: square(row, column0 + column)
        for n, (row, column) in enumerate(
            itertools.product(range(rows), range(columns))
        )
    }


class TestDistance:
    """The haversine distance."""

    def test_one_square_is_ten_km(self) -> None:
        """Squares that touch are 10 km apart."""
        assert distance_km(square(0, 0), square(1, 0)) == pytest.approx(10, abs=0.1)
        assert distance_km(square(0, 0), square(0, 1)) == pytest.approx(10, abs=0.1)


class TestNeighbours:
    """Neighbours lie within NEIGHBOUR_KM."""

    def test_touching_squares_are_neighbours_and_three_apart_are_not(self) -> None:
        """10 km and 14 km link; 30 km does not."""
        found = neighbours(
            {1: square(0, 0), 2: square(0, 1), 3: square(1, 1), 4: square(0, 4)}
        )
        assert found[1] == {2, 3}
        assert found[4] == frozenset()

    def test_the_bound_is_inclusive(self) -> None:
        """Exactly NEIGHBOUR_KM apart is a neighbour; a metre more is not."""
        lat_per_km = 1 / 111.195
        near = {1: (46.0, 7.0), 2: (46.0 + NEIGHBOUR_KM * lat_per_km * 0.9999, 7.0)}
        far = {1: (46.0, 7.0), 2: (46.0 + (NEIGHBOUR_KM + 0.01) * lat_per_km, 7.0)}
        assert neighbours(near)[1] == {2}
        assert neighbours(far)[1] == frozenset()

    def test_the_bucket_finds_what_every_pair_finds(self) -> None:
        """Scattered samples, one per square anywhere in it: the same as all pairs."""
        # A fixed scatter: each sample somewhere in its square, never central.
        coordinates = {
            n: (
                46.0 + (row + (row * 7 + column * 3) % 10 / 10) * LAT_STEP,
                6.0 + (column + (row * 3 + column * 7) % 10 / 10) * LON_STEP,
            )
            for n, (row, column) in enumerate(itertools.product(range(12), range(12)))
        }
        expected = {
            pk: frozenset(
                other
                for other, there in coordinates.items()
                if other != pk and distance_km(here, there) <= NEIGHBOUR_KM
            )
            for pk, here in coordinates.items()
        }
        assert neighbours(coordinates) == expected

    def test_no_points(self) -> None:
        """An empty grid has no neighbours."""
        assert neighbours({}) == {}


class TestConnectedAreas:
    """The connected areas among a day's points."""

    def test_a_border_storm_is_one_area(self) -> None:
        """A block spanning two countries' squares is one area."""
        swiss = block(4, 4)
        austrian = block(4, 4, first_pk=100, column0=4)
        adjacency = neighbours({**swiss, **austrian})
        [area] = connected_areas([*swiss, *austrian], adjacency)
        assert area == frozenset(swiss) | frozenset(austrian)

    def test_an_isolated_spot_is_its_own_area(self) -> None:
        """A snowy point four squares off is a second, one-point area."""
        storm = block(3, 3)
        spot = {50: square(0, 7)}
        adjacency = neighbours({**storm, **spot})
        areas = connected_areas([*storm, 50], adjacency)
        assert areas == [frozenset(storm), frozenset({50})]

    def test_a_gap_in_the_grid_splits(self) -> None:
        """Three empty columns between two blocks make two areas, largest first."""
        west = block(2, 2)
        east = block(3, 3, first_pk=10, column0=5)
        adjacency = neighbours({**west, **east})
        areas = connected_areas([*west, *east], adjacency)
        assert areas == [frozenset(east), frozenset(west)]

    def test_only_members_link(self) -> None:
        """A dry point between two snowy ones never joins them."""
        # 12 km apart in a row: 1 and 3 are 24 km apart, linked only through 2.
        adjacency = neighbours({1: square(0, 0), 2: square(0, 1.2), 3: square(0, 2.4)})
        assert connected_areas([1, 3], adjacency) == [frozenset({1}), frozenset({3})]

    def test_no_members_no_areas(self) -> None:
        """A day with no significant point has no area."""
        assert connected_areas([], {}) == []
