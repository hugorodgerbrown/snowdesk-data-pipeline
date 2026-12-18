"""
tests/weather/management/test_detect_fronts.py — the detect_fronts command (SNOW-1676).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments on the latest run, a dry run writes nothing,
``--commit`` writes the fronts and the run's marker, ``--day`` picks a
run, ``--delta`` and ``--area-points`` override the settings, it registers
its run with a tally per kind, and it exits non-zero, writing nothing,
when the run has no hours. The rules are tested in
``tests/weather/services/test_front_detection.py`` and
``test_front_detection_db.py``.
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.models import CommandRun
from apps.weather.management.commands.detect_fronts import Command
from apps.weather.models import Front, FrontRun
from apps.weather.services.grid_areas import KM_PER_DEGREE
from tests.factories import FrontFactory, GridHourlyFactory, GridPointFactory

RUN = datetime.date(2026, 12, 18)
LAT_STEP = round(15 / KM_PER_DEGREE, 4)


@pytest.fixture(autouse=True)
def _figures(settings: Any) -> None:
    """Two points make a front, with no smoothing, at the default 1.6 °C."""
    settings.FRONT_DELTA_C = 1.6
    settings.FRONT_SMOOTHING = 0
    settings.FRONT_AREA_POINTS = 2
    settings.FRONT_STEP_HOURS = 6


def _grid(
    points: int = 2,
    *,
    run: datetime.date = RUN,
    change: float = 2.0,
    longitude: float = 7.0,
) -> None:
    """Make ``points`` grid points in a line whose 850 hPa air warms by ``change``.

    0 °C at the run's midnight, ``change`` six hours later; calm wind.
    """
    midnight = datetime.datetime.combine(run, datetime.time(), tzinfo=datetime.UTC)
    for n in range(points):
        GridHourlyFactory.create(
            grid_point=GridPointFactory.create(
                latitude=round(46.0 + n * LAT_STEP, 4), longitude=longitude
            ),
            forecast_on=run,
            hours={
                "time": [
                    midnight.isoformat(),
                    (midnight + datetime.timedelta(hours=6)).isoformat(),
                ],
                "temperature_850hpa": [0.0, change],
            },
        )


def _run(*args: str) -> str:
    """Run the command and return its output."""
    stdout = StringIO()
    call_command("detect_fronts", *args, stdout=stdout)
    return stdout.getvalue()


@pytest.mark.django_db
class TestDetectFronts:
    """The command contract."""

    def test_runs_with_no_arguments_on_the_latest_run(self) -> None:
        """No arguments: the newest run the grid holds, read-only."""
        _grid()
        output = _run()
        assert f"Fronts in the {RUN} run" in output
        assert "[READ-ONLY]" in output
        assert "Warm CH" in output

    def test_a_dry_run_writes_nothing(self) -> None:
        """A stale front stays and none is written; no marker."""
        _grid()
        stale = FrontFactory.create(forecast_on=RUN)
        output = _run("--day", RUN.isoformat())
        assert "1 front(s) would be written (1 warm, 0 cold, 0 occluded)" in output
        assert "1 stale would be removed" in output
        assert list(Front.objects.all()) == [stale]
        assert not FrontRun.objects.exists()

    def test_commit_writes(self) -> None:
        """--commit writes the front, removes the stale one and marks the run."""
        _grid()
        FrontFactory.create(forecast_on=RUN)
        output = _run("--day", RUN.isoformat(), "--commit")
        assert "1 stale removed" in output
        front = Front.objects.get()
        assert front.kind == Front.Kind.WARM
        assert FrontRun.objects.get(forecast_on=RUN).fronts_found == 1

    def test_day_picks_the_run(self) -> None:
        """--day reads that run's rows, not the newest."""
        _grid(run=RUN)
        _grid(run=RUN - datetime.timedelta(days=1), change=-3.0, longitude=9.0)
        output = _run("--day", (RUN - datetime.timedelta(days=1)).isoformat())
        assert "1 front(s) would be written (0 warm, 1 cold, 0 occluded)" in output

    def test_the_flags_override_the_settings(self) -> None:
        """--delta and --area-points apply to this run and are named."""
        _grid()
        output = _run("--delta", "2.5")
        assert "850 hPa change of 2.5 °C" in output
        assert "0 front(s)" in output
        output = _run("--area-points", "3")
        assert "areas of 3 grid points" in output
        assert "0 front(s)" in output
        assert "1 front(s)" in _run("--delta", "1.0", "--area-points", "1")

    @pytest.mark.parametrize(
        ("flag", "value"), [("--area-points", "0"), ("--delta", "-1")]
    )
    def test_a_bad_figure_is_rejected(self, flag: str, value: str) -> None:
        """--area-points must be positive, --delta not negative."""
        with pytest.raises(CommandError, match=flag.lstrip("-")):
            _run(flag, value)

    def test_registers_its_run_and_tallies_by_kind(self) -> None:
        """A CommandRun counting each kind, zeros included, and the removed."""
        _grid()
        _run("--commit")
        run = CommandRun.objects.filter(command="detect_fronts").latest("started_at")
        assert run.counts == {"warm": 1, "cold": 0, "occluded": 0, "removed": 0}

    def test_points_print_at_verbosity_two(self) -> None:
        """-v 2 lists each front's points under it."""
        _grid()
        assert f"46.0,7.0 {round(46.0 + LAT_STEP, 4)},7.0" in _run("-v", "2")

    def test_a_missing_run_exits_non_zero_and_writes_nothing(self) -> None:
        """No hours for the run: a failure, and the stored fronts stay."""
        _grid()
        held = FrontFactory.create(forecast_on=RUN - datetime.timedelta(days=2))
        with pytest.raises(CommandError, match="Has fetch_storm_grid run"):
            _run("--day", (RUN - datetime.timedelta(days=2)).isoformat(), "--commit")
        assert list(Front.objects.all()) == [held]
        assert not FrontRun.objects.exists()
        run = CommandRun.objects.filter(command="detect_fronts").latest("started_at")
        assert run.counts["removed"] == 0

    def test_no_hours_at_all_exits_non_zero(self) -> None:
        """With no grid hours, today's run is asked for and is missing."""
        with pytest.raises(CommandError, match="no usable grid hours"):
            _run()

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """mcp_runnable: one aggregated pass, done in seconds."""
        assert Command.mcp_runnable is True
