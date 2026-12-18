"""
tests/weather/management/test_detect_storms.py — the detect_storms command (SNOW-1642).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, a dry run writes and deletes nothing, ``--commit``
writes and reconciles, the flags override the settings (``--area-points``
validated as a positive integer; ``--country`` and ``--breadth`` gone,
SNOW-1694), ``--last-runs`` rebuilds runs oldest first, it registers its
run with its tallies, and it exits non-zero when the grid's run has not
landed. The detection rules are tested in
``tests/weather/services/test_storm_detection.py``.
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.models import CommandRun
from apps.locations.models import ResortLocation
from apps.weather.management.commands.detect_storms import Command
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    StormCandidateFactory,
)

RUN = datetime.date(2026, 12, 8)


@pytest.fixture(autouse=True)
def _small_area(settings: Any) -> None:
    """Make three neighbouring points a storm, so a few points will do."""
    settings.STORM_AREA_POINTS = 3


def _grid(snowy: int, total: int = 10, lead: int = 1, run: datetime.date = RUN) -> None:
    """Make ``total`` Swiss grid points, ``snowy`` of them with 25 cm at ``lead``.

    The factory's points lie metres apart, so every snowy point is one area.
    """
    points = list(GridPoint.objects.order_by("pk")) or [
        GridPointFactory.create(country="CH") for _ in range(total)
    ]
    for n, point in enumerate(points):
        ForecastRecord.objects.create(
            grid_point=point,
            forecast_on=run,
            observed_on=run + datetime.timedelta(days=lead),
            lead_days=lead,
            snowfall_cm=25.0 if n < snowy else 0.0,
            wind_direction_700_deg=315.0,
            wind_speed_700_kmh=60.0,
        )


def _run(*args: str) -> str:
    """Run the command and return its output."""
    stdout = StringIO()
    call_command("detect_storms", *args, stdout=stdout)
    return stdout.getvalue()


@pytest.mark.django_db
class TestDetectStorms:
    """The command contract."""

    def test_runs_with_no_arguments_on_todays_utc_run(self) -> None:
        """No arguments: today's UTC run, read-only."""
        today = timezone.now().astimezone(datetime.UTC).date()
        _grid(5, run=today)
        output = _run()
        assert f"Storms in the {today} run" in output
        assert "[READ-ONLY]" in output
        assert "Nordstau" in output

    def test_a_dry_run_writes_and_deletes_nothing(self) -> None:
        """A stale candidate stays and none is written."""
        _grid(5)
        stale = StormCandidateFactory.create(
            forecast_on=RUN, first_day=RUN + datetime.timedelta(days=3)
        )
        output = _run("--day", RUN.isoformat())
        assert "1 storm candidate(s) would be written" in output
        assert "1 stale would be removed" in output
        assert list(StormCandidate.objects.all()) == [stale]

    def test_commit_writes_and_reconciles(self) -> None:
        """--commit writes the window and removes the stale candidate."""
        _grid(5)
        StormCandidateFactory.create(
            forecast_on=RUN, first_day=RUN + datetime.timedelta(days=3)
        )
        output = _run("--day", RUN.isoformat(), "--commit")
        assert "1 stale removed" in output
        candidate = StormCandidate.objects.get()
        assert candidate.first_day == RUN + datetime.timedelta(days=1)
        assert candidate.pattern == StormCandidate.Pattern.NORDSTAU

    def test_the_area_defaults_to_the_setting(self) -> None:
        """No --area-points: STORM_AREA_POINTS, named in the heading."""
        _grid(3)
        output = _run("--day", RUN.isoformat())
        assert "areas of 3 grid points at 10 cm" in output
        assert "1 storm candidate(s)" in output

    def test_flags_override_the_settings(self) -> None:
        """--area-points, --point-threshold and --threshold apply to this run."""
        _grid(3)
        assert "0 storm candidate(s)" in _run(
            "--day", RUN.isoformat(), "--area-points", "4"
        )
        assert "0 storm candidate(s)" in _run(
            "--day", RUN.isoformat(), "--point-threshold", "30"
        )
        _run("--day", RUN.isoformat(), "--threshold", "35", "--commit")
        assert StormCandidate.objects.get().threshold_cm == 35.0

    @pytest.mark.parametrize("value", ["0", "-3", "0.4", "many"])
    def test_a_bad_area_is_rejected(self, value: str) -> None:
        """--area-points must be a positive integer."""
        with pytest.raises(CommandError, match="area-points"):
            _run("--area-points", value)

    @pytest.mark.parametrize("flag", ["--country", "--breadth"])
    def test_the_country_and_breadth_flags_are_gone(self, flag: str) -> None:
        """Detection runs on the whole grid; a share is no longer the bar."""
        with pytest.raises(CommandError, match="unrecognized arguments"):
            _run(flag, "CH")

    def test_last_runs_rebuilds_oldest_first(self) -> None:
        """Three runs over one storm: written in order, so the chain is whole."""
        storm_day = RUN + datetime.timedelta(days=3)
        for lead in (3, 2, 1):
            _grid(5, lead=lead, run=storm_day - datetime.timedelta(days=lead))
        output = _run(
            "--day",
            (RUN + datetime.timedelta(days=2)).isoformat(),
            "--last-runs",
            "3",
            "--commit",
        )
        assert output.index(f"the {RUN} run") < output.index(
            f"the {RUN + datetime.timedelta(days=2)} run"
        )
        chain = list(StormCandidate.objects.order_by("forecast_on"))
        assert [c.runs_seen for c in chain] == [1, 2, 3]
        assert "3 storm candidate(s) written (2 confirmed)" in output
        again = _run(
            "--day",
            (RUN + datetime.timedelta(days=2)).isoformat(),
            "--last-runs",
            "3",
            "--commit",
        )
        assert "0 stale removed" in again
        assert StormCandidate.objects.count() == 3

    def test_last_runs_names_each_run_that_has_not_landed(self) -> None:
        """A missing run among several fails the command, naming it."""
        _grid(5)
        with pytest.raises(CommandError, match=f"{RUN - datetime.timedelta(days=1)}"):
            _run("--day", RUN.isoformat(), "--last-runs", "2")

    def test_registers_its_run_and_tallies(self) -> None:
        """A CommandRun with candidates, confirmed and removed counted."""
        _grid(5)
        _run("--day", RUN.isoformat(), "--commit")
        run = CommandRun.objects.filter(command="detect_storms").latest("started_at")
        assert run.counts == {"candidates": 1, "confirmed": 0, "removed": 0}

    def test_regions_print_at_verbosity_two(self) -> None:
        """-v 2 lists each window's regions under it."""
        _grid(5)
        region = MicroRegionFactory.create(name="Obergoms")
        resort = ResortFactory.create(region=region, curated=True)
        link = ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.MID)
        ForecastRecordFactory.create(
            location_id=link.location_id,
            forecast_on=RUN,
            observed_on=RUN + datetime.timedelta(days=1),
            snowfall_cm=30.0,
        )
        output = _run("--day", RUN.isoformat(), "-v", "2")
        assert "1 of 1 resorts" in output
        assert f"{region.region_id} Obergoms: 1" in output

    def test_exits_non_zero_when_the_run_has_not_landed(self) -> None:
        """A grid with no records for the run is a failure, not a clear sky."""
        GridPointFactory.create(country="CH")
        with pytest.raises(CommandError, match="Has fetch_storm_grid run"):
            _run("--day", RUN.isoformat())

    def test_no_grid_is_nothing_to_do(self) -> None:
        """Before generate_storm_grid there is nothing to detect."""
        assert not GridPoint.objects.exists()
        assert "0 storm candidate(s)" in _run("--day", RUN.isoformat())

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """mcp_runnable: one aggregated pass, done in seconds."""
        assert Command.mcp_runnable is True
