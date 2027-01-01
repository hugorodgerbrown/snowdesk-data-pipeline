"""
tests/weather/management/test_fetch_snow_depths.py — the fetch_snow_depths command (SNOW-1725).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, a preview writes nothing, ``--commit`` stores one
row per station, it registers its run with a tally per outcome (zeros
included), and a failed request exits non-zero. Since SNOW-1782 it also
keeps each Swiss depth station's daily snow. SLF is mocked at
``fetch_station_snow``; the parsing is tested in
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
from apps.ingest.public import DailySnowReading, SlfStationSnow, SnowStationReading
from apps.weather.management.commands.fetch_snow_depths import Command
from apps.weather.models import SnowStation, SnowStationDay
from tests.factories import SnowStationDayFactory, SnowStationFactory

FETCH = "apps.weather.management.commands.fetch_snow_depths.fetch_station_snow"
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


DAY = dt.date(2026, 12, 22)

DAYS = [
    DailySnowReading("IMIS", "VER2", DAY, 3.0, 74.0),
    DailySnowReading("IMIS", "VER2", DAY - dt.timedelta(days=1), 0.0, 71.0),
    DailySnowReading("IMIS", "VER1", DAY, None, None),
]


def _snow(
    stations: list[SnowStationReading] | None = None,
    days: list[DailySnowReading] | None = None,
) -> SlfStationSnow:
    """Return one fetch's result: READINGS and no days unless given."""
    return SlfStationSnow(
        stations=READINGS if stations is None else stations,
        days=[] if days is None else days,
    )


def _run(*args: str, days: list[DailySnowReading] | None = None) -> str:
    """Run the command with SLF mocked, and return its output."""
    out = StringIO()
    with patch(FETCH, return_value=_snow(days=days)):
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
        with patch(FETCH, return_value=_snow(newer)):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 75.0
        empty = [dataclasses.replace(READINGS[0], snow_depth_cm=None, measured_at=None)]
        with patch(FETCH, return_value=_snow(empty)):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        station = SnowStation.objects.get(code="VER2")
        assert (station.snow_depth_cm, station.measured_at) == (75.0, later)

    def test_a_station_slf_no_longer_lists_is_kept(self) -> None:
        """A vanished station is never deleted; it goes stale instead."""
        _run("--commit")
        with patch(FETCH, return_value=_snow(READINGS[:1])):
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
            "days_created": 0,
            "days_updated": 0,
            "days_unchanged": 0,
            "days_skipped": 0,
            "days_pruned": 0,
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
        """mcp_runnable: five requests and about 900 rows, done in seconds."""
        assert Command.mcp_runnable is True


@pytest.mark.django_db
class TestFetchSnowDepthsDays:
    """fetch_snow_depths keeps each Swiss depth station's daily snow (SNOW-1782)."""

    def test_commit_writes_the_days_of_depth_stations_only(self) -> None:
        """The flat station's two days are written; the wind station's is skipped."""
        output = _run("--commit", days=DAYS)
        assert "3 station days: 2 created, 0 updated, 0 unchanged, 1 skipped" in output
        assert sorted(
            SnowStationDay.objects.values_list("station__code", "day", "new_snow_cm")
        ) == [
            ("VER2", DAY - dt.timedelta(days=1), 0.0),
            ("VER2", DAY, 3.0),
        ]

    def test_a_preview_counts_days_and_writes_nothing(self) -> None:
        """No --commit: held stations' days are counted, none written."""
        _run("--commit")
        output = _run(days=DAYS)
        assert "3 station days: 2 created, 0 updated, 0 unchanged, 1 skipped" in output
        assert not SnowStationDay.objects.exists()

    def test_a_second_run_refines_and_leaves(self) -> None:
        """Today's grown figure updates; yesterday's same figure is unchanged."""
        _run("--commit", days=DAYS)
        grown = [dataclasses.replace(DAYS[0], new_snow_cm=6.0), DAYS[1]]
        output = _run("--commit", days=grown)
        assert "2 station days: 0 created, 1 updated, 1 unchanged, 0 skipped" in output
        assert SnowStationDay.objects.get(day=DAY).new_snow_cm == 6.0

    def test_foreign_and_unknown_stations_are_skipped(self) -> None:
        """A station abroad, or one we do not hold, holds no days."""
        SnowStationFactory.create(code="AUT1", country="AT")
        days = [
            DailySnowReading("IMIS", "AUT1", DAY, 1.0, 50.0),
            DailySnowReading("IMIS", "NOPE", DAY, 1.0, 50.0),
        ]
        output = _run("--commit", days=days)
        assert "0 created, 0 updated, 0 unchanged, 2 skipped" in output
        assert not SnowStationDay.objects.exists()

    def test_commit_prunes_expired_days_and_a_preview_counts_them(self) -> None:
        """Days older than a year go with --commit; a preview only counts them."""
        old = SnowStationDayFactory.create(day=dt.date(2020, 1, 1))
        assert "1 expired days would be pruned" in _run()
        assert SnowStationDay.objects.filter(pk=old.pk).exists()
        assert "1 expired days pruned" in _run("--commit")
        assert not SnowStationDay.objects.filter(pk=old.pk).exists()
        run = CommandRun.objects.filter(command="fetch_snow_depths").latest(
            "started_at"
        )
        assert run.counts["days_pruned"] == 1

    def test_a_day_older_than_a_year_is_skipped_not_written(self) -> None:
        """A reading past retention is skipped, so it is never written then pruned."""
        old = [DailySnowReading("IMIS", "VER2", dt.date(2020, 1, 1), 1.0, 50.0)]
        _run("--commit")
        output = _run("--commit", days=old)
        assert "0 created, 0 updated, 0 unchanged, 1 skipped" in output
        assert not SnowStationDay.objects.exists()

    def test_days_defaults_to_three_and_passes_seven(self) -> None:
        """--days goes to SLF; three by default."""
        with patch(FETCH, return_value=_snow()) as fetch:
            call_command("fetch_snow_depths", stdout=StringIO())
            call_command("fetch_snow_depths", "--days", "7", stdout=StringIO())
        assert [c.kwargs["period_days"] for c in fetch.call_args_list] == [3, 7]

    @pytest.mark.parametrize("bad", ["0", "8", "lots"])
    def test_days_out_of_range_is_refused(self, bad: str) -> None:
        """--days is 1 to 7."""
        with pytest.raises(CommandError):
            call_command("fetch_snow_depths", "--days", bad, stdout=StringIO())
