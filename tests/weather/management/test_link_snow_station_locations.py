"""
tests/weather/management/test_link_snow_station_locations.py — the link_snow_station_locations command (SNOW-1726).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, a preview writes nothing and prints counts by type,
``--commit`` writes and names each changed station, it registers its run
with a tally per outcome (zeros included), and a failure exits non-zero.
The matching itself is tested in
``tests/weather/services/test_snow_station_links.py``.
"""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.locations.models import Location
from apps.weather.management.commands.link_snow_station_locations import Command
from tests.factories import SnowStationFactory

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    """Run the command and return its output."""
    out = StringIO()
    call_command("link_snow_station_locations", *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the latest run's tallies."""
    run = CommandRun.objects.filter(command="link_snow_station_locations").latest(
        "started_at"
    )
    counts: dict[str, int] = run.counts
    return counts


def test_a_preview_writes_nothing_and_counts_by_type() -> None:
    """No arguments: the plan is counted, no point made, no row printed."""
    station = SnowStationFactory.create(label="Lac des Vaux")
    output = _run()
    assert "1 created" in output
    assert "Read-only" in output
    assert "Lac des Vaux" not in output
    assert not Location.objects.exists()
    station.refresh_from_db()
    assert station.location is None


def test_commit_writes_and_names_each_changed_station() -> None:
    """--commit links the station and prints its id and label."""
    station = SnowStationFactory.create(code="VER2", label="Lac des Vaux")
    output = _run("--commit")
    station.refresh_from_db()
    assert station.location is not None
    assert f"{station.pk} VER2 Lac des Vaux: created" in output
    assert "Done." in output


def test_registers_its_run_with_a_tally_per_outcome() -> None:
    """A CommandRun counting each outcome, zeros included."""
    SnowStationFactory.create()
    _run("--commit")
    assert _counts() == {
        "created": 1,
        "linked": 0,
        "relinked": 0,
        "unlinked": 0,
        "moved": 0,
        "unchanged": 0,
    }


def test_a_failure_exits_non_zero() -> None:
    """An error is a CommandError and a failed tally."""
    with (
        patch(
            "apps.weather.management.commands.link_snow_station_locations.plan_links",
            side_effect=RuntimeError("boom"),
        ),
        pytest.raises(CommandError, match="boom"),
    ):
        call_command("link_snow_station_locations", stdout=StringIO())
    assert _counts() == {"failed": 1}


def test_it_is_offered_to_the_ops_server() -> None:
    """mcp_runnable: a few hundred stations, matched in seconds."""
    assert Command.mcp_runnable is True
