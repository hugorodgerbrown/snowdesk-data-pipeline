"""
tests/weather/services/test_storm_grid.py — how the storm grid's points are chosen (SNOW-1641).

The squares and their lattice samples are fixed by the box alone; a
square keeps the sample nearest the band's midpoint; heights are asked a
hundred to a request whatever the squares' rows; and ``upsert_points``
leaves an unchanged point alone and deletes nothing.
"""

from __future__ import annotations

from unittest import mock

import pytest

from apps.weather.models import GridPoint
from apps.weather.services import storm_grid
from apps.weather.services.storm_grid import Choice
from tests.factories import GridPointFactory


@pytest.mark.usefixtures("storm_grid_slope")
class TestCells:
    """The squares and their samples are fixed by the box alone."""

    def test_the_box_is_cut_into_ten_km_squares(self) -> None:
        """Four rows of four from the fixed corner, 10 km a side."""
        cells = storm_grid.grid_cells()
        assert len(cells) == 16
        assert (cells[0].south, cells[0].west) == (46.0, 7.0)
        assert cells[0].height == pytest.approx(10 / 111.32)
        # Longitude spacing is 10 km at the row's own centre latitude.
        assert cells[0].width == pytest.approx(0.1295, abs=1e-4)

    def test_a_row_is_its_squares_west_to_east(self) -> None:
        """Row 2's four squares, and none for a row outside the box."""
        row = storm_grid.row_cells(2)
        assert [cell.column for cell in row] == [0, 1, 2, 3]
        assert {cell.row for cell in row} == {2}
        assert row == [c for c in storm_grid.grid_cells() if c.row == 2]
        assert storm_grid.row_cells(9) == []

    def test_nine_lattice_samples_to_four_places(self) -> None:
        """Each square samples a fixed 3×3 lattice, rounded to 4 dp."""
        samples = storm_grid.grid_cells()[0].samples()
        assert len(samples) == 9
        assert samples[0] == (
            round(46.0 + (10 / 111.32) / 6, 4),
            round(7.0 + 0.1295 / 6, 4),
        )
        assert all(
            round(lat, 4) == lat and round(lon, 4) == lon for lat, lon in samples
        )
        assert samples == storm_grid.grid_cells()[0].samples()

    def test_the_sample_nearest_the_midpoint_wins(self) -> None:
        """Inside the band, the closest to its middle; outside it, nothing."""
        samples = [(46.0, 7.0), (46.1, 7.1), (46.2, 7.2)]
        choice = storm_grid.choose(samples, [2010.0, 2300.0, 2200.0], 2000, 2500)
        assert choice == Choice(46.1, 7.1, 2300.0)
        assert storm_grid.choose(samples, [1900.0, 2600.0, 3000.0], 2000, 2500) is None


@pytest.mark.django_db
@pytest.mark.usefixtures("storm_grid_slope")
class TestChoosePoints:
    """The batch walk asks a hundred samples at a time."""

    def test_one_request_per_hundred_samples(self, storm_grid_slope: mock.Mock) -> None:
        """16 squares × 9 samples are two requests: 99 and 45."""
        list(storm_grid.choose_points(storm_grid.grid_cells(), 2000, 2500, 0))
        sizes = [
            len(call.kwargs["params"]["latitude"].split(","))
            for call in storm_grid_slope.call_args_list
        ]
        assert sizes == [99, 45]

    def test_batching_never_changes_a_choice(self) -> None:
        """Row by row or all at once, the same points."""
        whole = list(storm_grid.choose_points(storm_grid.grid_cells(), 2000, 2500, 0))
        by_row = [
            choice
            for row in range(4)
            for choice in storm_grid.choose_points(
                storm_grid.row_cells(row), 2000, 2500, 0
            )
        ]
        assert whole
        assert whole == by_row


@pytest.mark.django_db
class TestUpsertPoints:
    """Upsert on the coordinate; nothing deleted."""

    def test_creates_updates_and_leaves_alone(self) -> None:
        """A new point is made, a moved one updated, a same one untouched."""
        same = GridPointFactory.create(
            latitude=46.1, longitude=7.1, elevation_m=2200.0, country="CH"
        )
        moved = GridPointFactory.create(
            latitude=46.2, longitude=7.2, elevation_m=2100.0, country=""
        )
        other = GridPointFactory.create(latitude=45.0, longitude=6.0)
        stamp = GridPoint.objects.get(pk=same.pk).updated_at
        written = storm_grid.upsert_points(
            [
                Choice(46.1, 7.1, 2200.0),
                Choice(46.2, 7.2, 2150.0),
                Choice(46.3, 7.3, 2300.0),
            ],
            ["CH", "IT", ""],
        )
        assert written == 2
        assert GridPoint.objects.get(pk=same.pk).updated_at == stamp
        moved.refresh_from_db()
        assert (moved.elevation_m, moved.country) == (2150.0, "IT")
        assert GridPoint.objects.filter(latitude=46.3, longitude=7.3).exists()
        assert GridPoint.objects.filter(pk=other.pk).exists()
