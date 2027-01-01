"""
tests/weather/services/test_snow_depth.py — Tests for apps.weather.services.snow_depth.

SNOW-1725: storing a station's latest depth (an older or empty reading
keeps the depth held) and matching stations to a resort at render: depth
stations only, within 12 km, inside the height range, fresh, one per half
of the range, low first.

SNOW-1794: the station choice, split out as ``resort_snow_stations``.

SNOW-1782: storing a station's measured day — Swiss depth stations only,
today and yesterday refined in place, an older day created if missing and
frozen once held.
"""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

import pytest

from apps.ingest.public import DailySnowReading, SnowStationReading
from apps.regions.models import Resort
from apps.weather.models import SnowStation, SnowStationDay
from apps.weather.services.snow_depth import (
    FALLBACK_SPAN_M,
    SnowDepth,
    height_range,
    reading_values,
    resort_snow_depths,
    resort_snow_stations,
    station_day_values,
    store_snow_station,
    store_station_day,
    swiss_today,
)
from tests.factories import (
    ResortFactory,
    SnowStationDayFactory,
    SnowStationFactory,
    non_swiss_micro_region,
)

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
def test_the_stations_are_the_ones_the_depths_are_read_from() -> None:
    """SNOW-1794: the station choice, split out, is the page's, low first."""
    _station(2, 2900, label="High near")
    _station(1, 1600, label="Low near")
    _station(6, 1700, label="Low far")
    stations = resort_snow_stations(_resort(), NOW)
    assert [near.station.label for near in stations] == ["Low near", "High near"]
    assert stations[0].distance_km == pytest.approx(1.0, abs=0.05)
    assert [d.label for d in resort_snow_depths(_resort(), NOW)] == [
        near.station.label for near in stations
    ]
    assert resort_snow_stations(_resort(top_elevation_m=None), NOW) == []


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


# ---------------------------------------------------------------------------
# store_station_day (SNOW-1782)
# ---------------------------------------------------------------------------

TODAY = dt.date(2027, 1, 1)


def _day(**overrides: object) -> dict[str, object]:
    """Return one measured day's values, as station_day_values builds them."""
    values: dict[str, object] = {
        "network": "IMIS",
        "code": "VER2",
        "day": TODAY,
        "new_snow_cm": 4.0,
        "snow_depth_cm": 76.0,
    }
    values.update(overrides)
    return values


def test_station_day_values_maps_a_reading() -> None:
    """Every field of the reading is carried."""
    reading = DailySnowReading("STUDY_PLOT", "1AD0", TODAY, None, 8.0)
    assert station_day_values(reading) == {
        "network": "STUDY_PLOT",
        "code": "1AD0",
        "day": TODAY,
        "new_snow_cm": None,
        "snow_depth_cm": 8.0,
    }


def test_swiss_today_is_the_zurich_date() -> None:
    """23:30 UTC on 31 December is already 1 January in Zurich."""
    late = dt.datetime(2026, 12, 31, 23, 30, tzinfo=dt.UTC)
    with patch("apps.weather.services.snow_depth.timezone.now", return_value=late):
        assert swiss_today() == TODAY


@pytest.mark.django_db
def test_store_day_creates_and_refines_the_open_window() -> None:
    """Today and yesterday are created, then refined in place."""
    SnowStationFactory.create(code="VER2")
    yesterday = TODAY - dt.timedelta(days=1)
    assert store_station_day(_day(), today=TODAY) == "created"
    assert store_station_day(_day(day=yesterday), today=TODAY) == "created"
    assert store_station_day(_day(), today=TODAY) == "unchanged"
    assert store_station_day(_day(new_snow_cm=9.5), today=TODAY) == "updated"
    assert (
        store_station_day(_day(day=yesterday, snow_depth_cm=80.0), today=TODAY)
        == "updated"
    )
    rows = {row.day: row for row in SnowStationDay.objects.all()}
    assert (rows[TODAY].new_snow_cm, rows[TODAY].snow_depth_cm) == (9.5, 76.0)
    assert rows[yesterday].snow_depth_cm == 80.0
    assert SnowStationDay.objects.count() == 2


@pytest.mark.django_db
def test_store_day_keeps_a_held_figure_on_an_empty_reading() -> None:
    """A null figure in the open window does not erase the one held."""
    SnowStationFactory.create(code="VER2")
    store_station_day(_day(), today=TODAY)
    assert store_station_day(_day(new_snow_cm=None), today=TODAY) == "unchanged"
    assert SnowStationDay.objects.get().new_snow_cm == 4.0


@pytest.mark.django_db
def test_store_day_creates_a_missing_older_day_but_freezes_a_held_one() -> None:
    """Before the open window a missing day is created; a held one never changes."""
    station = SnowStationFactory.create(code="VER2")
    old = TODAY - dt.timedelta(days=2)
    assert store_station_day(_day(day=old), today=TODAY) == "created"
    assert (
        store_station_day(_day(day=old, new_snow_cm=30.0), today=TODAY) == "unchanged"
    )
    held = SnowStationDayFactory.create(
        station=station, day=TODAY - dt.timedelta(days=5), new_snow_cm=1.0
    )
    assert (
        store_station_day(_day(day=held.day, new_snow_cm=2.0), today=TODAY)
        == "unchanged"
    )
    assert SnowStationDay.objects.get(day=old).new_snow_cm == 4.0
    held.refresh_from_db()
    assert held.new_snow_cm == 1.0


@pytest.mark.django_db
def test_store_day_skips_ridge_foreign_and_unknown_stations() -> None:
    """WIND, FLOWCAPT, non-CH and unheld stations get no row."""
    SnowStationFactory.create(code="WND1", station_type="WIND")
    SnowStationFactory.create(code="FLC1", station_type="FLOWCAPT")
    SnowStationFactory.create(code="AUT1", country="AT")
    for code in ("WND1", "FLC1", "AUT1", "NONE"):
        assert store_station_day(_day(code=code), today=TODAY) == "skipped"
    assert not SnowStationDay.objects.exists()


@pytest.mark.django_db
def test_store_day_skips_a_day_older_than_the_season() -> None:
    """A day past the kept season is skipped rather than written and pruned."""
    SnowStationFactory.create(code="VER2")
    stale = TODAY - dt.timedelta(days=366)
    assert store_station_day(_day(day=stale), today=TODAY) == "skipped"
    kept = TODAY - dt.timedelta(days=365)
    assert store_station_day(_day(day=kept), today=TODAY) == "created"


@pytest.mark.django_db
def test_store_day_accepts_a_swiss_study_plot() -> None:
    """A study plot, which has no IMIS type, is a depth station."""
    SnowStationFactory.create(
        code="1AD0", network=SnowStation.Network.STUDY_PLOT, station_type=""
    )
    assert (
        store_station_day(_day(network="STUDY_PLOT", code="1AD0"), today=TODAY)
        == "created"
    )


@pytest.mark.django_db
def test_store_day_without_commit_writes_nothing() -> None:
    """A preview says what would change and writes no row."""
    SnowStationFactory.create(code="VER2")
    assert store_station_day(_day(), today=TODAY, commit=False) == "created"
    assert not SnowStationDay.objects.exists()
    store_station_day(_day(), today=TODAY)
    assert (
        store_station_day(_day(new_snow_cm=20.0), today=TODAY, commit=False)
        == "updated"
    )
    assert SnowStationDay.objects.get().new_snow_cm == 4.0
