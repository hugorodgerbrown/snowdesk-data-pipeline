"""
tests/weather/management/test_generate_storm_grid.py — the storm grid command (SNOW-1641).

The box is shrunk to four rows of four squares and the elevation endpoint
answers with a slope (``storm_grid_slope`` in ``tests/weather/conftest.py``).
A dry run asks for the heights, writes nothing, and counts what the row
tasks write; ``--commit`` enqueues one task per row, asks nothing itself
and exits non-zero when a task run inline failed. The row task is covered
in ``tests/weather/services/test_grid_tasks.py``.
"""

from __future__ import annotations

from io import StringIO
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
from apps.weather.services.grid_tasks import generate_grid_row_task

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("storm_grid_slope")]


def _run(*args: str) -> tuple[str, dict[str, int]]:
    """Run the command at verbosity 2; return its output and tallies."""
    out = StringIO()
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


class TestDryRun:
    """Without --commit: walk inline, count, write nothing."""

    def test_counts_what_every_row_task_writes(self) -> None:
        """The dry run's points are exactly those the four row tasks write."""
        output, counts = _run()
        assert not GridPoint.objects.exists()
        assert set(counts) == {"cells", "points_found"}
        assert counts["cells"] == 16
        assert counts["points_found"] > 0
        assert "[READ-ONLY]" in output

        written = sum(
            generate_grid_row_task.call(row, 2000.0, 2500.0) or 0 for row in range(4)
        )
        stored = set(GridPoint.objects.values_list("latitude", "longitude"))
        assert written == counts["points_found"] == len(stored)
        assert _printed(output) == stored

    def test_one_request_per_hundred_samples(self, storm_grid_slope: mock.Mock) -> None:
        """16 squares × 9 samples are two requests: 99 and 45."""
        call_command("generate_storm_grid", stdout=StringIO())
        sizes = [
            len(call.kwargs["params"]["latitude"].split(","))
            for call in storm_grid_slope.call_args_list
        ]
        assert sizes == [99, 45]

    def test_an_inverted_band_is_refused(self, storm_grid_slope: mock.Mock) -> None:
        """The floor above the ceiling is a usage error, asked nothing."""
        with pytest.raises(CommandError, match="above"):
            call_command(
                "generate_storm_grid",
                "--min-elevation",
                "2500",
                "--max-elevation",
                "2000",
                stdout=StringIO(),
            )
        storm_grid_slope.assert_not_called()

    def test_a_refused_lookup_fails_and_opens_the_breaker(
        self, storm_grid_slope: mock.Mock
    ) -> None:
        """A 429 fails the run and opens the breaker."""
        storm_grid_slope.side_effect = requests.HTTPError(
            "429", response=mock.Mock(status_code=429)
        )
        with pytest.raises(CommandError, match="nothing was written"):
            call_command("generate_storm_grid", stdout=StringIO())
        assert not GridPoint.objects.exists()
        assert backing_off(OPEN_METEO)

    def test_a_bad_request_leaves_the_breaker_shut(
        self, storm_grid_slope: mock.Mock
    ) -> None:
        """A 4xx is the run's own failure, not Open-Meteo's."""
        storm_grid_slope.side_effect = requests.HTTPError(
            "400", response=mock.Mock(status_code=400)
        )
        with pytest.raises(CommandError):
            call_command("generate_storm_grid", stdout=StringIO())
        assert not backing_off(OPEN_METEO)


class TestCommit:
    """With --commit: one task per row, enqueued; nothing done inline."""

    def test_enqueues_one_task_per_row_and_writes_nothing_itself(
        self, storm_grid_slope: mock.Mock
    ) -> None:
        """Four rows, four tasks; no request and no point from the command."""
        # A task is a frozen dataclass, so the module's name for it is replaced.
        with mock.patch.object(generate_storm_grid, "generate_grid_row_task") as task:
            output, counts = _run(
                "--commit", "--min-elevation", "1800", "--max-elevation", "2400"
            )
        assert [call.args for call in task.enqueue.call_args_list] == [
            (row, 1800.0, 2400.0, 0.0) for row in range(4)
        ]
        storm_grid_slope.assert_not_called()
        assert not GridPoint.objects.exists()
        assert counts == {"cells": 16, "enqueued": 4, "already_queued": 0, "failed": 0}
        assert "row 2 (46.180 N)" in output

    def test_inline_tasks_write_the_grid_and_a_rerun_writes_nothing(self) -> None:
        """Run inline here, the tasks write; a second run changes nothing."""
        _run("--commit")
        first = sorted(GridPoint.objects.values_list("latitude", "longitude", "uuid"))
        assert first
        _run("--commit")
        assert (
            sorted(GridPoint.objects.values_list("latitude", "longitude", "uuid"))
            == first
        )

    def test_a_failed_row_exits_non_zero(self, storm_grid_slope: mock.Mock) -> None:
        """A task run inline that raises fails the run."""
        storm_grid_slope.side_effect = requests.HTTPError(
            "400", response=mock.Mock(status_code=400)
        )
        with pytest.raises(CommandError, match="4 row failure"):
            call_command("generate_storm_grid", "--commit", stdout=StringIO())
        assert not GridPoint.objects.exists()
