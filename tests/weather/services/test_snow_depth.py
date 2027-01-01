"""
tests/weather/services/test_snow_depth.py — Tests for apps.weather.services.snow_depth.

SNOW-1725: storing a station's latest depth (an older or empty reading
keeps the depth held) and matching stations to a resort at render: depth
stations only, within 12 km, inside the height range, fresh, one per half
of the range, low first.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.ingest.public import DailySnowReading, SnowStationReading
from apps.regions.models import Resort
from apps.weather.models import SnowStation, SnowStationDay
from apps.weather.services.snow_depth import (
    FALLBACK_SPAN_M,
    SnowDepth,
    day_station_ids,
    height_range,
    reading_values,
    resort_snow_depths,
    store_snow_station,
    store_station_day,
)
from tests.factories import ResortFactory, SnowStationFactory, non_swiss_micro_region

NOW = dt.datetime(2026, 12, 22, 7, 0, tzinfo=dt.UTC)
# Verbier's pin; about 0.009 degrees of latitude to the km.
PIN = (46.0963, 7.2286)
KM = 1 / 111.32


def _values(**overrides: object) -> dict[str, object]:
    """Return one station's values, as reading_values builds them."""
    values: dict[str, object] = {
        "network": "IMIS",
        "code": "VER2",
        "label": "Les Ruinettes",
        "latitude": 46.0812,
        "longitude": 7.2465,
        "elevation_m": 2200.0,
        "country": "CH",
        "station_type": "SNOW_FLAT",
        "snow_depth_cm": 72.0,
        "measured_at": NOW,
    }
    values.update(overrides)
    return values


def _resort(**overrides: object) -> Resort:
    """Return a Swiss resort pinned at Verbier, 1,500–3,300 m."""
    fields: dict[str, object] = {
        "latitude": PIN[0],
        "longitude": PIN[1],
        "base_elevation_m": 1500,
        "top_elevation_m": 3300,
    }
    fields.update(overrides)
    return ResortFactory.create(**fields)


def _station(km_north: float, elevation_m: float, **overrides: object) -> SnowStation:
    """Return a station ``km_north`` km north of the pin, measured an hour ago."""
    fields: dict[str, object] = {
        "latitude": PIN[0] + km_north * KM,
        "longitude": PIN[1],
        "elevation_m": elevation_m,
        "measured_at": NOW - dt.timedelta(hours=1),
    }
    fields.update(overrides)
    return SnowStationFactory.create(**fields)


# ---------------------------------------------------------------------------
# store_snow_station
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_store_creates_then_leaves_then_updates() -> None:
    """Created once, unchanged on the same values, updated on a newer depth."""
    assert store_snow_station(_values()) == "created"
    assert store_snow_station(_values()) == "unchanged"
    later = NOW + dt.timedelta(hours=1)
    assert (
        store_snow_station(_values(snow_depth_cm=75.0, measured_at=later)) == "updated"
    )
    station = SnowStation.objects.get()
    assert (station.snow_depth_cm, station.measured_at) == (75.0, later)


@pytest.mark.django_db
def test_store_keeps_the_depth_held_on_an_older_reading() -> None:
    """An older reading never replaces a newer one."""
    store_snow_station(_values())
    older = NOW - dt.timedelta(hours=3)
    assert (
        store_snow_station(_values(snow_depth_cm=10.0, measured_at=older))
        == "unchanged"
    )
    assert SnowStation.objects.get().snow_depth_cm == 72.0


@pytest.mark.django_db
def test_store_keeps_the_depth_held_on_an_empty_reading_but_takes_the_rest() -> None:
    """A reading with no depth keeps the depth, and still renames the station."""
    store_snow_station(_values())
    outcome = store_snow_station(
        _values(label="Ruinettes", snow_depth_cm=None, measured_at=None)
    )
    assert outcome == "updated"
    station = SnowStation.objects.get()
    assert (station.label, station.snow_depth_cm, station.measured_at) == (
        "Ruinettes",
        72.0,
        NOW,
    )


@pytest.mark.django_db
def test_store_without_commit_writes_nothing() -> None:
    """A dry run says what would change and writes no row."""
    assert store_snow_station(_values(), commit=False) == "created"
    assert not SnowStation.objects.exists()
    store_snow_station(_values())
    later = NOW + dt.timedelta(hours=1)
    assert (
        store_snow_station(_values(snow_depth_cm=80.0, measured_at=later), commit=False)
        == "updated"
    )
    assert SnowStation.objects.get().snow_depth_cm == 72.0


def test_reading_values_maps_a_reading_to_the_row() -> None:
    """Every field is carried; the country is cut to two letters."""
    reading = SnowStationReading(
        network="STUDY_PLOT",
        code="4VE",
        label="Verbier",
        latitude=46.0975,
        longitude=7.2287,
        elevation_m=1500.0,
        country_code="CHE",
        station_type="",
        snow_depth_cm=18.0,
        measured_at=NOW,
    )
    values = reading_values(reading)
    assert values["network"] == "STUDY_PLOT"
    assert values["code"] == "4VE"
    assert values["country"] == "CH"
    assert values["snow_depth_cm"] == 18.0


# ---------------------------------------------------------------------------
# height_range
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_height_range_runs_from_below_the_base_to_over_the_top() -> None:
    """Base less 200 m to top plus 50 m."""
    assert height_range(_resort()) == (1300, 3350, 2400)


@pytest.mark.django_db
def test_height_range_without_a_base_takes_the_span_below_the_top() -> None:
    """Only a top: the range starts FALLBACK_SPAN_M below it, with no margin."""
    resort = _resort(base_elevation_m=None, top_elevation_m=2500)
    assert height_range(resort) == (2500 - FALLBACK_SPAN_M, 2550, 2000)


@pytest.mark.django_db
def test_without_a_base_a_station_under_the_fallback_is_not_shown() -> None:
    """Top 2,500 m, no base: 1,500 m matches, 1,400 m does not (Codex, PR 2054)."""
    _station(1, 1400, label="Too low")
    _station(2, 1500, label="At the floor")
    resort = _resort(base_elevation_m=None, top_elevation_m=2500)
    assert [d.label for d in resort_snow_depths(resort, NOW)] == ["At the floor"]


@pytest.mark.django_db
def test_height_range_needs_a_top() -> None:
    """No top height, no range."""
    assert height_range(_resort(top_elevation_m=None)) is None


# ---------------------------------------------------------------------------
# resort_snow_depths
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_the_nearest_station_in_each_half_low_first() -> None:
    """Of two low and two high stations, the nearest of each, the lower first."""
    _station(2, 2900, label="High near")
    _station(1, 1600, label="Low near", snow_depth_cm=20)
    _station(6, 1700, label="Low far")
    _station(8, 3000, label="High far")
    depths = resort_snow_depths(_resort(), NOW)
    assert [d.label for d in depths] == ["Low near", "High near"]
    low = depths[0]
    assert isinstance(low, SnowDepth)
    assert (low.elevation_m, low.depth_cm, low.distance_km) == (1600, 20, 1.0)


@pytest.mark.django_db
def test_one_station_when_only_one_half_has_one() -> None:
    """Both stations in the upper half: only the nearer is shown."""
    _station(2, 2800, label="Nearer")
    _station(3, 3000, label="Further")
    assert [d.label for d in resort_snow_depths(_resort(), NOW)] == ["Nearer"]


@pytest.mark.django_db
def test_a_station_out_of_range_is_not_shown() -> None:
    """Too far, too low, too high, too old, or a ridge station: no card."""
    _station(13, 2000)
    _station(1, 1200)
    _station(1, 3400)
    _station(1, 2000, measured_at=NOW - dt.timedelta(hours=37))
    _station(1, 2000, station_type="WIND")
    _station(1, 2000, snow_depth_cm=None)
    assert resort_snow_depths(_resort(), NOW) == []


@pytest.mark.django_db
def test_no_depths_outside_switzerland() -> None:
    """SLF measures Switzerland only."""
    _station(1, 2000)
    resort = _resort(region=non_swiss_micro_region())
    assert resort_snow_depths(resort, NOW) == []


@pytest.mark.django_db
def test_no_depths_without_a_pin_or_a_top() -> None:
    """A resort with no pin, or no top height, shows nothing."""
    _station(1, 2000)
    assert resort_snow_depths(_resort(latitude=None, longitude=None), NOW) == []
    assert resort_snow_depths(_resort(top_elevation_m=None), NOW) == []


def _day(day: dt.date, new: float | None, depth: float | None) -> DailySnowReading:
    """Return one IMIS day's reading."""
    return DailySnowReading("IMIS", "VER2", day, new, depth)


DAY = dt.date(2026, 12, 22)


@pytest.mark.django_db
def test_store_day_creates_a_past_day() -> None:
    """A day SLF returns and we lack is created, however old (the backfill)."""
    station = SnowStationFactory.create()
    past = DAY - dt.timedelta(days=6)
    assert store_station_day(station.pk, _day(past, 4.0, 70.0)) == "created"
    row = SnowStationDay.objects.get(station=station, day=past)
    assert (row.new_snow_cm, row.snow_depth_cm) == (4.0, 70.0)


@pytest.mark.django_db
def test_store_day_refines_today_then_leaves_it() -> None:
    """Today's growing figure updates the row; the same figure leaves it."""
    station = SnowStationFactory.create()
    store_station_day(station.pk, _day(DAY, 2.0, 72.0))
    assert store_station_day(station.pk, _day(DAY, 5.5, 75.0)) == "updated"
    assert store_station_day(station.pk, _day(DAY, 5.5, 75.0)) == "unchanged"
    row = SnowStationDay.objects.get(station=station, day=DAY)
    assert (row.new_snow_cm, row.snow_depth_cm) == (5.5, 75.0)


@pytest.mark.django_db
def test_store_day_keeps_a_held_figure_against_a_null() -> None:
    """A null never replaces a held figure; the other one still updates."""
    station = SnowStationFactory.create()
    store_station_day(station.pk, _day(DAY, 3.0, 72.0))
    assert store_station_day(station.pk, _day(DAY, None, 74.0)) == "updated"
    row = SnowStationDay.objects.get(station=station, day=DAY)
    assert (row.new_snow_cm, row.snow_depth_cm) == (3.0, 74.0)
    assert store_station_day(station.pk, _day(DAY, None, None)) == "unchanged"


@pytest.mark.django_db
def test_store_day_without_commit_writes_nothing() -> None:
    """A preview says what would change and writes nothing."""
    station = SnowStationFactory.create()
    assert store_station_day(station.pk, _day(DAY, 3.0, 72.0), commit=False) == (
        "created"
    )
    assert not SnowStationDay.objects.exists()
    store_station_day(station.pk, _day(DAY, 3.0, 72.0))
    assert store_station_day(station.pk, _day(DAY, 9.0, 80.0), commit=False) == (
        "updated"
    )
    assert SnowStationDay.objects.get().new_snow_cm == 3.0


@pytest.mark.django_db
def test_day_stations_are_swiss_and_depth_capable() -> None:
    """Flat, slope and study-plot stations in Switzerland; no ridge, no abroad."""
    flat = SnowStationFactory.create(code="FLAT")
    plot = SnowStationFactory.create(
        code="PLOT", network=SnowStation.Network.STUDY_PLOT, station_type=""
    )
    SnowStationFactory.create(code="WIND", station_type="WIND")
    SnowStationFactory.create(code="DRIFT", station_type="FLOWCAPT")
    SnowStationFactory.create(code="ABROAD", country="AT")
    assert day_station_ids() == {
        ("IMIS", "FLAT"): flat.pk,
        ("STUDY_PLOT", "PLOT"): plot.pk,
    }
