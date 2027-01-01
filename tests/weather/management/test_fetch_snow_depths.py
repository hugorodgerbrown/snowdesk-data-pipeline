"""
tests/weather/management/test_fetch_snow_depths.py — the fetch_snow_depths command (SNOW-1725, SNOW-1782).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, a preview writes nothing, ``--commit`` stores one
row per station and one per measured day, prunes the expired days, it
registers its run with a tally per outcome (zeros included), and a failed
request exits non-zero. SLF is mocked at ``requests.get``, answered from
the recorded responses in ``tests/fixtures/slf_stations/`` plus an IMIS
``daily-snow`` series and a study plot's history; the parsing is tested in
``tests/ingest/sources/test_slf_stations.py``.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
from io import StringIO
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.weather.management.commands.fetch_snow_depths import Command
from apps.weather.models import SnowStation, SnowStationDay
from tests.factories import SnowStationDayFactory, SnowStationFactory

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "slf_stations"
GET = "apps.ingest.sources.slf_stations.requests.get"
TODAY_AT = "apps.weather.management.commands.fetch_snow_depths.swiss_today"
TODAY = dt.date(2026, 12, 22)

# IMIS's daily series: three days at the flat station, one at the ridge.
DAILY_SNOW = [
    {
        "station_code": "VER2",
        "measure_date": f"2026-12-{day}T00:00:00",
        "HS": hs,
        "HN_1D": hn,
    }
    for day, hs, hn in (("20", 60.0, 0.0), ("21", 70.0, 10.0), ("22", 72.0, 2.0))
] + [
    {
        "station_code": "VER1",
        "measure_date": "2026-12-22T00:00:00",
        "HS": None,
        "HN_1D": 5.0,
    }
]

# One study plot's last week of mornings, 16 to 22 December.
HISTORY = [
    {
        "station_code": "4VE",
        "measure_date": f"2026-12-{day}T06:00:00Z",
        "HS": 10.0,
        "HN_1D": 1.0,
    }
    for day in range(16, 23)
]


def _response(payload: Any) -> MagicMock:
    """Return a mocked 200 response carrying ``payload``."""
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _by_url(url: str, timeout: int) -> MagicMock:
    """Answer each SLF endpoint with its recorded or canned response."""
    if "/imis/daily-snow" in url:
        return _response(DAILY_SNOW)
    if "/study-plot/station/4VE/measurements" in url:
        return _response(HISTORY)
    for path in (
        "imis/stations",
        "imis/measurements",
        "study-plot/stations",
        "study-plot/measurements",
    ):
        if url.endswith(f"/{path}"):
            name = path.replace("-", "_").replace("/", "_")
            return _response(json.loads((FIXTURES / f"{name}.json").read_text()))
    raise AssertionError(f"unexpected URL {url}")


def _run(*args: str) -> tuple[str, MagicMock]:
    """Run the command with SLF mocked; return its output and the mock."""
    out = StringIO()
    with patch(GET, side_effect=_by_url) as get, patch(TODAY_AT, return_value=TODAY):
        call_command("fetch_snow_depths", *args, stdout=out)
    return out.getvalue(), get


def _latest_run() -> CommandRun:
    """Return the latest fetch_snow_depths run."""
    return CommandRun.objects.filter(command="fetch_snow_depths").latest("started_at")


def _seed_stations() -> None:
    """Hold the three fixture stations: a flat one, a ridge one, a study plot."""
    SnowStationFactory.create(code="VER2", station_type="SNOW_FLAT")
    SnowStationFactory.create(code="VER1", station_type="WIND")
    SnowStationFactory.create(
        code="4VE", network=SnowStation.Network.STUDY_PLOT, station_type=""
    )


@pytest.mark.django_db
class TestFetchSnowDepths:
    """The fetch_snow_depths command."""

    def test_a_preview_counts_and_writes_nothing(self) -> None:
        """No --commit: each outcome is printed and no row is written or pruned."""
        _seed_stations()
        old = SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=400))
        output, _ = _run()
        assert "3 stations: 0 created, 3 updated, 0 unchanged" in output
        assert "5 days: 4 created, 0 updated, 0 unchanged, 1 skipped" in output
        assert "1 expired days to prune" in output
        assert "Nothing written" in output
        assert list(SnowStationDay.objects.all()) == [old]

    def test_commit_stores_every_station_and_day(self) -> None:
        """--commit writes each station, then each Swiss depth station's days."""
        output, _ = _run("--commit")
        assert set(SnowStation.objects.values_list("code", flat=True)) == {
            "VER1",
            "VER2",
            "4VE",
        }
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 72.4
        assert "5 days: 4 created, 0 updated, 0 unchanged, 1 skipped" in output
        days = {
            (row.station.code, row.day): row.new_snow_cm
            for row in SnowStationDay.objects.select_related("station")
        }
        assert days == {
            ("VER2", dt.date(2026, 12, 20)): 0.0,
            ("VER2", dt.date(2026, 12, 21)): 10.0,
            ("VER2", dt.date(2026, 12, 22)): 2.0,
            # The 07:00 reading on the 22nd is the snow of the 21st.
            ("4VE", dt.date(2026, 12, 21)): 2.0,
        }

    def test_commit_prunes_expired_days(self) -> None:
        """A day older than a season is deleted; one inside it is kept."""
        _seed_stations()
        SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=366))
        kept = SnowStationDayFactory.create(day=TODAY - dt.timedelta(days=365))
        output, _ = _run("--commit")
        assert "1 expired days pruned" in output
        assert SnowStationDay.objects.filter(pk=kept.pk).exists()
        assert not SnowStationDay.objects.filter(
            day=TODAY - dt.timedelta(days=366)
        ).exists()
        assert _latest_run().counts["days_pruned"] == 1

    def test_a_second_run_changes_nothing(self) -> None:
        """Idempotent: the same readings leave every row unchanged."""
        _run("--commit")
        output, _ = _run("--commit")
        assert "0 created, 0 updated, 3 unchanged" in output
        assert "5 days: 0 created, 0 updated, 4 unchanged, 1 skipped" in output

    def test_an_hourly_run_makes_exactly_five_requests(self) -> None:
        """The four station requests plus three days of daily snow."""
        _, get = _run()
        urls = [call.args[0] for call in get.call_args_list]
        assert len(urls) == 5
        assert sum("daily-snow?period_in_days=3" in url for url in urls) == 1

    def test_days_7_backfills_the_week(self) -> None:
        """--days 7 asks daily-snow for a week and one history per study plot."""
        output, get = _run("--days", "7", "--commit")
        urls = [call.args[0] for call in get.call_args_list]
        assert len(urls) == 6
        assert sum("daily-snow?period_in_days=7" in url for url in urls) == 1
        assert [u for u in urls if "/study-plot/station/" in u] == [
            "https://measurement-api.slf.ch/public/api/study-plot/station/4VE"
            "/measurements?period_in_days=7"
        ]
        assert "1 study plot(s) remaining 4VE Verbier" in output
        plot_days = SnowStationDay.objects.filter(station__code="4VE")
        assert sorted(plot_days.values_list("day", flat=True)) == [
            dt.date(2026, 12, 15) + dt.timedelta(days=n) for n in range(7)
        ]
        # The latest morning from the measurements payload wins its day.
        assert plot_days.get(day=dt.date(2026, 12, 21)).new_snow_cm == 2.0

    def test_days_accepts_only_3_or_7(self) -> None:
        """SLF answers 1, 3 or 7; the command offers the hourly 3 and the backfill 7."""
        with pytest.raises(CommandError):
            call_command("fetch_snow_depths", "--days", "5", stdout=StringIO())

    def test_a_changed_depth_updates_and_a_missing_one_keeps_the_last(self) -> None:
        """A newer depth updates its row; a reading with no depth keeps the held one."""
        _run("--commit")
        later = {
            "station_code": "VER2",
            "measure_date": "2026-12-22T07:00:00Z",
            "HS": 75.0,
        }
        original = _by_url

        def newer(url: str, timeout: int) -> MagicMock:
            """Answer IMIS measurements with a later depth."""
            if url.endswith("/imis/measurements"):
                return _response([later])
            return original(url, timeout)

        with patch(GET, side_effect=newer), patch(TODAY_AT, return_value=TODAY):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 75.0

        def empty(url: str, timeout: int) -> MagicMock:
            """Answer IMIS measurements with no depth at all."""
            if url.endswith("/imis/measurements"):
                return _response([])
            return original(url, timeout)

        with patch(GET, side_effect=empty), patch(TODAY_AT, return_value=TODAY):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert SnowStation.objects.get(code="VER2").snow_depth_cm == 75.0

    def test_registers_its_run_with_a_tally_per_outcome(self) -> None:
        """A CommandRun counting stations, days and each outcome, zeros included."""
        _run("--commit")
        assert _latest_run().counts == {
            "stations": 3,
            "created": 3,
            "updated": 0,
            "unchanged": 0,
            "days_created": 4,
            "days_updated": 0,
            "days_unchanged": 0,
            "days_skipped": 1,
            "days_pruned": 0,
        }

    def test_a_failed_request_exits_non_zero(self) -> None:
        """SLF unreachable: a CommandError, a failed tally, no rows."""
        with (
            patch(GET, side_effect=requests.ConnectionError("down")),
            pytest.raises(CommandError, match="SLF measurement API failed"),
        ):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert _latest_run().counts == {"failed": 1}
        assert not SnowStation.objects.exists()

    def test_a_failed_daily_snow_request_writes_nothing(self) -> None:
        """Every request is made before any write, so a late failure leaves no rows."""

        def failing(url: str, timeout: int) -> MagicMock:
            """Fail the daily-snow request only."""
            if "daily-snow" in url:
                response = _response([])
                response.raise_for_status.side_effect = requests.HTTPError("503")
                return response
            return _by_url(url, timeout)

        with (
            patch(GET, side_effect=failing),
            pytest.raises(CommandError, match="SLF measurement API failed"),
        ):
            call_command("fetch_snow_depths", "--commit", stdout=StringIO())
        assert not SnowStation.objects.exists()
        assert not SnowStationDay.objects.exists()

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """mcp_runnable: five requests and about 900 rows, done in seconds."""
        assert Command.mcp_runnable is True
