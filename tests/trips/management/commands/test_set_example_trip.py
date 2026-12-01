"""
tests/trips/management/commands/test_set_example_trip.py

Covers ``set_example_trip`` (SNOW-1604):
  - A bare run on an empty database writes nothing, says so, and tallies
    routes_created=1, trips_created=1, example_set=1.
  - A bare run after ``--commit`` tallies all zeros and says it is up to
    date.
  - ``--commit`` writes the example and tallies what it changed.
  - A failure exits non-zero and tallies it.
  - The command is not runnable over MCP.

``build_slope_samples`` is patched on the upload worker's path, as the
``set_example_route`` tests do, so nothing asks the terrain origin.
"""

from __future__ import annotations

from collections.abc import Iterator
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.routes.models import Route
from apps.trips.management.commands.set_example_trip import UP_TO_DATE, Command
from apps.trips.models import Trip
from apps.trips.services.example import example_trip

COMMAND = "set_example_trip"
_WORKER_BUILDER = "apps.routes.services.slope_segments.build_slope_samples"

RECORD: dict[str, Any] = {
    "window_m": 10.0,
    "stride_m": 25.0,
    "grid": "snowdesk-terrain-5m-3035",
    "points": [[7.4, 46.1], [7.41, 46.11]],
    "segments": [{"angle_deg": 34.2, "aspect_deg": 105.3}],
}


def _run(*args: str) -> str:
    """Run the command and return its stdout.

    Args:
        args: Extra command-line arguments.

    Returns:
        Everything the command wrote to stdout.

    """
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the latest run's tallies from the CommandRun register.

    Returns:
        The counts the last run recorded.

    """
    counts: dict[str, int] = (
        CommandRun.objects.filter(command=COMMAND).latest("started_at").counts
    )
    return counts


@pytest.fixture
def builder() -> Iterator[MagicMock]:
    """Patch the terrain sampler to return ``RECORD``.

    Yields:
        The patched builder.

    """
    with patch(_WORKER_BUILDER, return_value=RECORD) as patched:
        yield patched


@pytest.mark.django_db
class TestSetExampleTrip:
    """The only writer of the example trip."""

    def test_the_bare_run_writes_nothing(self, builder: MagicMock) -> None:
        """Read-only by default, and it tallies what --commit would do."""
        out = _run()

        assert "No example trip is set." in out
        assert "READ-ONLY" in out
        assert not Trip.objects.exists()
        assert not Route.objects.exists()
        assert not get_user_model().objects.exists()
        builder.assert_not_called()
        counts = _counts()
        assert counts["routes_created"] == 1
        assert counts["trips_created"] == 1
        assert counts["example_set"] == 1

    def test_commit_writes(self, builder: MagicMock) -> None:
        """The example trip is set and its changes tallied."""
        out = _run("--commit")

        trip = example_trip()
        assert trip is not None
        assert "Example trip set" in out
        counts = _counts()
        assert counts["routes_created"] == 1
        assert counts["trips_created"] == 1
        assert counts["example_set"] == 1

    def test_a_bare_run_after_commit_tallies_zeros(self, builder: MagicMock) -> None:
        """Nothing left to do, and it says so."""
        _run("--commit")

        out = _run()

        assert "Current example trip: Backside Mont Fort" in out
        assert UP_TO_DATE in out
        counts = _counts()
        assert counts["routes_created"] == 0
        assert counts["trips_created"] == 0
        assert counts["example_set"] == 0

    def test_a_second_commit_changes_nothing(self, builder: MagicMock) -> None:
        """Idempotent, and quiet enough for bin/init-worktree."""
        _run("--commit")

        out = _run("--commit")

        assert UP_TO_DATE in out
        assert Trip.objects.count() == 1
        assert _counts()["trips_created"] == 0

    def test_a_failure_exits_non_zero(self, builder: MagicMock) -> None:
        """A route that cannot be imported fails the run."""
        with (
            patch(
                "apps.trips.services.example.create_route",
                side_effect=RuntimeError("terrain origin down"),
            ),
            pytest.raises(CommandError, match="terrain origin down"),
        ):
            _run("--commit")

        assert not Trip.objects.exists()
        assert _counts()["failed"] == 1

    def test_it_is_not_runnable_over_mcp(self) -> None:
        """create_route calls the terrain origin, so it stays off the MCP."""
        assert Command.mcp_runnable is False
