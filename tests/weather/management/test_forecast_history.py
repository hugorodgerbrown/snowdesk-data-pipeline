"""
tests/weather/management/test_forecast_history.py — how a storm built up (SNOW-1640).

Covers the command contract from AGENTS.md's management-command rules: it
runs with no arguments, changes no data, registers its run and tallies.
Then the count itself: ski resorts only, each once at its point, "N of M"
per lead day, a missing lead shown as "without a forecast", resorts with
no point in the footer, and the --day, --threshold and --country flags.
"""

from __future__ import annotations

import datetime
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from apps.core.models import CommandRun
from apps.locations.models import ResortLocation
from apps.regions.models import Resort
from apps.weather.management.commands.forecast_history import Command
from apps.weather.models import ForecastRecord
from tests.factories import (
    ForecastRecordFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SubRegionFactory,
)

DAY = datetime.date(2026, 12, 11)


def _resort(region: object, **kwargs: object) -> int:
    """Return the location pk of a new curated resort's Mid point in ``region``."""
    resort = ResortFactory.create(region=region, curated=True, **kwargs)
    link = ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.MID)
    return link.location_id


def _record(location_id: int, lead: int, cm: float | None) -> None:
    """Record ``cm`` of snow for DAY at ``lead`` days out."""
    ForecastRecordFactory.create(
        location_id=location_id,
        observed_on=DAY,
        forecast_on=DAY - datetime.timedelta(days=lead),
        lead_days=lead,
        snowfall_cm=cm,
    )


def _run(*args: str) -> str:
    """Run the command and return its output."""
    stdout = StringIO()
    call_command("forecast_history", *args, stdout=stdout)
    return stdout.getvalue()


@pytest.fixture
def swiss_region() -> object:
    """Return a Swiss micro-region."""
    region = MicroRegionFactory.create()
    assert region.subregion.major.country.upper() == "CH"
    return region


@pytest.mark.django_db
class TestForecastHistory:
    """The command contract and the count."""

    def test_runs_with_no_arguments_and_changes_nothing(
        self, swiss_region: object
    ) -> None:
        """Today and six days ahead; no record is written or removed."""
        location = _resort(swiss_region)
        ForecastRecordFactory.create(location_id=location)
        before = list(ForecastRecord.objects.values_list("pk", "snowfall_cm"))
        output = _run()
        today = timezone.localdate()
        assert f"{today:%a %d %b %Y}" in output
        assert f"{today + datetime.timedelta(days=6):%a %d %b %Y}" in output
        assert list(ForecastRecord.objects.values_list("pk", "snowfall_cm")) == before

    def test_it_is_offered_to_the_ops_server(self) -> None:
        """mcp_runnable: it finishes in seconds."""
        assert Command.mcp_runnable is True

    def test_counts_n_of_m_per_lead(self, swiss_region: object) -> None:
        """Each lead day shows how many resorts reached the threshold."""
        snowy = _resort(swiss_region)
        dry = _resort(swiss_region)
        for lead in range(7):
            _record(snowy, lead, 25.0 if lead <= 3 else 5.0)
            _record(dry, lead, 0.0)
        output = _run("--day", DAY.isoformat())
        assert "6 days out   0 of 2 resorts" in output
        assert "3 days out   1 of 2 resorts" in output
        assert "on the day   1 of 2 resorts" in output

    def test_a_missing_lead_is_without_a_forecast(self, swiss_region: object) -> None:
        """A resort with a point but no record at a lead is named, not counted."""
        location = _resort(swiss_region)
        _resort(swiss_region)
        _record(location, 1, 30.0)
        output = _run("--day", DAY.isoformat())
        assert "1 day out    1 of 2 resorts (1 without a forecast)" in output
        assert "6 days out   0 of 2 resorts (2 without a forecast)" in output

    def test_threshold_is_respected(self, swiss_region: object) -> None:
        """--threshold moves the bar; a null snowfall never counts."""
        high = _resort(swiss_region)
        unknown = _resort(swiss_region)
        _record(high, 2, 25.0)
        _record(unknown, 2, None)
        assert "2 days out   1 of 2 resorts" in _run("--day", DAY.isoformat())
        assert "2 days out   0 of 2 resorts" in _run(
            "--day", DAY.isoformat(), "--threshold", "30"
        )

    def test_only_ski_resorts_in_the_country_count(self, swiss_region: object) -> None:
        """Touring terrain and other countries are left out."""
        _record(_resort(swiss_region), 0, 40.0)
        _record(_resort(swiss_region, kind=Resort.Kind.TOURING_TERRAIN), 0, 40.0)
        major = MajorRegionFactory.create(prefix="AT-02", country="AT")
        austrian = MicroRegionFactory.create(
            subregion=SubRegionFactory.create(prefix="AT-02-1", major=major)
        )
        _record(_resort(austrian), 0, 40.0)
        assert "on the day   1 of 1 resorts" in _run("--day", DAY.isoformat())
        assert "on the day   1 of 1 resorts" in _run(
            "--day", DAY.isoformat(), "--country", "at"
        )

    def test_each_resort_counts_once_at_its_point(self, swiss_region: object) -> None:
        """A resort's Top is never read, even when it is the snowiest."""
        resort = ResortFactory.create(region=swiss_region, curated=True)
        base = ResortLocationFactory.create(
            resort=resort, role=ResortLocation.ROLE.BASE
        )
        top = ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.TOP)
        _record(base.location_id, 0, 5.0)
        _record(top.location_id, 0, 50.0)
        assert "on the day   0 of 1 resorts" in _run("--day", DAY.isoformat())

    def test_resorts_with_no_point_are_in_the_footer(
        self, swiss_region: object
    ) -> None:
        """An uncurated resort has no fetched point and is counted once below."""
        _resort(swiss_region)
        ResortFactory.create(region=swiss_region, curated=False)
        output = _run("--day", DAY.isoformat())
        assert "1 resorts have no forecast point." in output

    def test_registers_its_run_and_tallies(self, swiss_region: object) -> None:
        """A CommandRun with days and resorts counted."""
        _resort(swiss_region)
        _run("--day", DAY.isoformat())
        run = CommandRun.objects.filter(command="forecast_history").latest("started_at")
        assert run.counts == {"days": 1, "resorts": 1}

    def test_a_bad_day_is_rejected(self) -> None:
        """--day must be an ISO date."""
        with pytest.raises(Exception, match="ISO date"):
            _run("--day", "11/12/2026")
