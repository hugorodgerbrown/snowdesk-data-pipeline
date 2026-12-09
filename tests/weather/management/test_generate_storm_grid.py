"""
tests/weather/management/test_generate_storm_grid.py — the storm grid's points (SNOW-1641).

The box is shrunk to a few squares so a run is a request or two. The
elevation endpoint is mocked with a slope: height rises with latitude, so
the southern squares sit below the band, the middle ones inside it and the
northern ones above it. A dry run asks for the heights but writes nothing,
and counts what ``--commit`` writes; a second ``--commit`` writes nothing;
the band options move the choice; a point's country is its region's,
blank outside every region.
"""

from __future__ import annotations

from io import StringIO
from typing import Any
from unittest import mock

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.command_tasks import backing_off
from apps.core.models import CommandRun
from apps.locations.services.elevation import OPEN_METEO
from apps.weather.management.commands import generate_storm_grid
from apps.weather.models import GridPoint
from tests.factories import non_swiss_micro_region

GET = "apps.ingest.sources.open_meteo.requests.get"


def _height(latitude: float) -> float:
    """Return the mocked terrain height: 1,000 m at 46 N, rising 80 m a km."""
    return 1000.0 + (latitude - 46.0) * 8000.0


def _elevations(*args: Any, **kwargs: Any) -> mock.Mock:
    """Answer an elevation request with the slope's height at each latitude."""
    latitudes = [float(lat) for lat in kwargs["params"]["latitude"].split(",")]
    response = mock.Mock()
    response.json.return_value = {"elevation": [_height(lat) for lat in latitudes]}
    response.raise_for_status.return_value = None
    return response


@pytest.fixture(autouse=True)
def _small_box(monkeypatch: pytest.MonkeyPatch) -> None:
    """Shrink the box to four rows of four squares around 46.2 N, 7.3 E."""
    monkeypatch.setattr(generate_storm_grid, "SOUTH", 46.0)
    monkeypatch.setattr(generate_storm_grid, "NORTH", 46.35)
    monkeypatch.setattr(generate_storm_grid, "WEST", 7.0)
    monkeypatch.setattr(generate_storm_grid, "EAST", 7.5)


def _run(*args: str) -> tuple[str, dict[str, int]]:
    """Run the command at verbosity 2; return its output and tallies."""
    out = StringIO()
    with mock.patch(GET, side_effect=_elevations):
        call_command("generate_storm_grid", *args, "--verbosity", "2", stdout=out)
    run = CommandRun.objects.filter(command="generate_storm_grid").latest("started_at")
    return out.getvalue(), run.counts


def _printed(output: str) -> set[tuple[float, float]]:
    """Return the coordinates the run listed at verbosity 2."""
    found = set()
    for line in output.splitlines():
        if line.startswith("  ") and "@" in line:
            lat, lon = line.split()[0].split(",")
            found.add((float(lat), float(lon)))
    return found


class TestCells:
    """The squares and their samples are fixed by the box alone."""

    def test_the_box_is_cut_into_ten_km_squares(self) -> None:
        """Four rows of four from the fixed corner, 10 km a side."""
        cells = generate_storm_grid.grid_cells()
        assert len(cells) == 16
        assert (cells[0].south, cells[0].west) == (46.0, 7.0)
        assert cells[0].height == pytest.approx(10 / 111.32)
        # Longitude spacing is 10 km at the row's own centre latitude.
        assert cells[0].width == pytest.approx(0.1295, abs=1e-4)

    def test_nine_lattice_samples_to_four_places(self) -> None:
        """Each square samples a fixed 3×3 lattice, rounded to 4 dp."""
        samples = generate_storm_grid.grid_cells()[0].samples()
        assert len(samples) == 9
        assert samples[0] == (
            round(46.0 + (10 / 111.32) / 6, 4),
            round(7.0 + 0.1295 / 6, 4),
        )
        assert all(
            round(lat, 4) == lat and round(lon, 4) == lon for lat, lon in samples
        )
        assert samples == generate_storm_grid.grid_cells()[0].samples()

    def test_the_sample_nearest_the_midpoint_wins(self) -> None:
        """Inside the band, the closest to its middle; outside it, nothing."""
        samples = [(46.0, 7.0), (46.1, 7.1), (46.2, 7.2)]
        choice = generate_storm_grid.choose(
            samples, [2010.0, 2300.0, 2200.0], 2000, 2500
        )
        assert choice == generate_storm_grid.Choice(46.1, 7.1, 2300.0)
        assert (
            generate_storm_grid.choose(samples, [1900.0, 2600.0, 3000.0], 2000, 2500)
            is None
        )


@pytest.mark.django_db
class TestGenerateStormGrid:
    """The command contract and what it writes."""

    def test_a_dry_run_writes_nothing_and_counts_what_commit_writes(self) -> None:
        """Same coordinates either way; only --commit stores them."""
        dry_output, dry = _run()
        assert not GridPoint.objects.exists()
        assert dry["cells"] == 16
        assert dry["points_written"] == 0
        assert dry["points_found"] > 0

        output, counts = _run("--commit")
        stored = set(GridPoint.objects.values_list("latitude", "longitude"))
        assert counts["points_found"] == dry["points_found"] == len(stored)
        assert counts["points_written"] == len(stored)
        assert _printed(dry_output) == _printed(output) == stored
        assert all(2000 <= p.elevation_m <= 2500 for p in GridPoint.objects.all())

    def test_one_request_per_hundred_samples(self) -> None:
        """16 squares × 9 samples are two requests: 99 and 45."""
        with mock.patch(GET, side_effect=_elevations) as get:
            call_command("generate_storm_grid", stdout=StringIO())
        sizes = [
            len(call.kwargs["params"]["latitude"].split(","))
            for call in get.call_args_list
        ]
        assert sizes == [99, 45]

    def test_commit_is_idempotent(self) -> None:
        """A second run finds the same points and writes none."""
        _run("--commit")
        first = sorted(GridPoint.objects.values_list("latitude", "longitude", "uuid"))
        _output, counts = _run("--commit")
        assert (
            sorted(GridPoint.objects.values_list("latitude", "longitude", "uuid"))
            == first
        )
        assert counts["points_written"] == 0

    def test_each_square_keeps_the_sample_nearest_the_midpoint(self) -> None:
        """Only the squares whose samples reach the band give a point."""
        _run("--commit")
        rows = {
            round((p.latitude - 46.0) / (10 / 111.32) - 0.5)
            for p in GridPoint.objects.all()
        }
        # Row 0 sits at 1,000–1,700 m and row 3 above 3,100 m: neither gives one.
        assert rows <= {1, 2}
        assert GridPoint.objects.count() <= 8
        for point in GridPoint.objects.all():
            assert abs(point.elevation_m - 2250) <= 250

    def test_the_band_options_move_the_choice(self) -> None:
        """A lower band picks the southern squares instead."""
        _run("--commit", "--min-elevation", "1000", "--max-elevation", "1500")
        heights = list(GridPoint.objects.values_list("elevation_m", flat=True))
        assert heights
        assert all(1000 <= h <= 1500 for h in heights)
        # Four squares in the first row, each nearest 1,250 m.
        assert len(heights) == 4
        assert all(abs(h - 1250) < 300 for h in heights)

    def test_an_inverted_band_is_refused(self) -> None:
        """The floor above the ceiling is a usage error, asked nothing."""
        with mock.patch(GET) as get, pytest.raises(CommandError, match="above"):
            call_command(
                "generate_storm_grid",
                "--min-elevation",
                "2500",
                "--max-elevation",
                "2000",
                stdout=StringIO(),
            )
        get.assert_not_called()

    def test_country_comes_from_the_region_and_is_blank_outside(self) -> None:
        """A point inside an Italian region is IT; one outside every region is blank."""
        non_swiss_micro_region(
            country="it",
            major_prefix="IT-21",
            name_en="Piemonte",
            boundary={
                "type": "Polygon",
                "coordinates": [
                    [[7.0, 46.0], [7.25, 46.0], [7.25, 46.4], [7.0, 46.4], [7.0, 46.0]]
                ],
            },
        )
        _run("--commit")
        west = GridPoint.objects.filter(longitude__lt=7.25)
        east = GridPoint.objects.filter(longitude__gte=7.25)
        assert west.exists() and east.exists()
        assert set(west.values_list("country", flat=True)) == {"IT"}
        assert set(east.values_list("country", flat=True)) == {""}

    def test_a_refused_lookup_writes_nothing_and_opens_the_breaker(self) -> None:
        """A 429 fails the run before anything is written."""
        refused = requests.HTTPError("429", response=mock.Mock(status_code=429))
        with (
            mock.patch(GET, side_effect=refused),
            pytest.raises(CommandError, match="nothing was written"),
        ):
            call_command("generate_storm_grid", "--commit", stdout=StringIO())
        assert not GridPoint.objects.exists()
        assert backing_off(OPEN_METEO)

    def test_a_bad_request_leaves_the_breaker_shut(self) -> None:
        """A 4xx is the run's own failure, not Open-Meteo's."""
        refused = requests.HTTPError("400", response=mock.Mock(status_code=400))
        with mock.patch(GET, side_effect=refused), pytest.raises(CommandError):
            call_command("generate_storm_grid", stdout=StringIO())
        assert not backing_off(OPEN_METEO)
