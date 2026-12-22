"""
tests/weather/management/test_fetch_snow_depths.py — the fetch_snow_depths command (SNOW-1725).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, a preview writes nothing, ``--commit`` stores one
row per station, it registers its run with a tally per outcome (zeros
included), and a failed request exits non-zero. SLF is mocked at
``fetch_snow_stations``; the parsing is tested in
``tests/ingest/sources/test_slf_stations.py``.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from io import StringIO
from unittest.mock import patch

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.ingest.public import SnowStationReading
from apps.weather.management.commands.fetch_snow_depths import Command
from apps.weather.models import SnowStation

FETCH = "apps.weather.management.commands.fetch_snow_depths.fetch_snow_stations"
NOW = dt.datetime(2026, 12, 22, 6, 0, tzinfo=dt.UTC)

READINGS = [
    SnowStationReading(
        "IMIS",
        "VER2",
        "Les Ruinettes",
        46.08,
        7.25,
        2200.0,
        "CH",
        "SNOW_FLAT",
        72.0,
        NOW,
    ),
    SnowStationReading(
        "IMIS", "VER1", "Creppon Blanc", 46.07, 7.29, 2713.0, "CH", "WIND", None, None
    ),
]


def _run(*args: str) -> str:
    """Run the command with SLF mocked, and return its output."""
    out = StringIO()
    with patch(FETCH, return_value=READINGS):
        call_command("fetch_snow_depths", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
class TestFetchSnowDepths:
    """The fetch_snow_depths command."""

    def test_a_preview_counts_and_writes_nothing(self) -> None:
        """No --commit: the outcomes are printed and no row is written."""
        output = _run()
        assert "2 stations: 2 created, 0 updated, 0 unchanged" in output
        assert "Nothing written" in output
        assert not SnowStation.objects.exists()

    def test_commit_stores_every_station(self) -> None:
        """--commit writes one row per station, the wind station included."""
        _run("--commit")
        assert set(SnowStation.objects.values_list("code", flat=True)) == {
            "VER1",
            "VER2",
        }
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 72.0

    def test_a_second_run_changes_nothing(self) -> None:
        """Idempotent: the same readings leave every row unchanged."""
        _run("--commit")
        assert "0 created, 0 updated, 2 unchanged" in _run("--commit")

    def test_a_changed_depth_updates_and_a_missing_one_keeps_the_last(self) -> None:
        """A newer depth updates its row; a reading with no depth keeps the held one."""
        _run("--commit")
        later = NOW + dt.timedelta(hours=1)
        newer = [
            dataclasses.replace(READINGS[0], snow_depth_cm=75.0, measured_at=later)
        ]
        with patch(FETCH, return_value=newer):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 75.0
        empty = [dataclasses.replace(READINGS[0], snow_depth_cm=None, measured_at=None)]
        with patch(FETCH, return_value=empty):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        station = SnowStation.objects.get(code="VER2")
        assert (station.snow_depth_cm, station.measured_at) == (75.0, later)

    def test_a_station_slf_no_longer_lists_is_kept(self) -> None:
        """A vanished station is never deleted; it goes stale instead."""
        _run("--commit")
        with patch(FETCH, return_value=READINGS[:1]):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert SnowStation.objects.filter(code="VER1").exists()

    def test_registers_its_run_with_a_tally_per_outcome(self) -> None:
        """A CommandRun counting stations and each outcome, zeros included."""
        _run("--commit")
        run = CommandRun.objects.filter(command="fetch_snow_depths").latest(
            "started_at"
        )
        assert run.counts == {
            "stations": 2,
            "created": 2,
            "updated": 0,
            "unchanged": 0,
        }

    def test_a_failed_request_exits_non_zero(self) -> None:
        """SLF unreachable: a CommandError, a failed tally, no rows."""
        with (
            patch(FETCH, side_effect=requests.ConnectionError("down")),
            pytest.raises(CommandError, match="SLF measurement API failed"),
        ):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        run = CommandRun.objects.filter(command="fetch_snow_depths").latest(
            "started_at"
        )
        assert run.counts == {"failed": 1}
        assert not SnowStation.objects.exists()

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """mcp_runnable: four requests and about 300 rows, done in seconds."""
        assert Command.mcp_runnable is True
