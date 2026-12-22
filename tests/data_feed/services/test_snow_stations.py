"""
tests/data_feed/services/test_snow_stations.py — apply the ``snow-stations`` v2 feed (SNOW-1725).

An item round-trips from ``serialise_snow_station``; the apply has its
three outcomes, writes nothing on a dry run, keeps a newer depth over an
older item, and refuses a network it does not know.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.data_feed.feeds import serialise_snow_station
from apps.data_feed.services.reference import CREATED, UNCHANGED, UPDATED
from apps.data_feed.services.snow_stations import apply_snow_station
from apps.weather.models import SnowStation
from tests.factories import SnowStationFactory


def _item_of(station: SnowStation) -> dict:
    """Serialise ``station``, then delete it, so the apply starts empty."""
    item = serialise_snow_station(station)
    station.delete()
    return item


@pytest.mark.django_db
def test_a_station_round_trips() -> None:
    """Created from its item, then unchanged, with every field as served."""
    item = _item_of(SnowStationFactory.create(code="VER2", label="Les Ruinettes"))
    assert apply_snow_station(item, commit=True) == CREATED
    assert apply_snow_station(item, commit=True) == UNCHANGED
    station = SnowStation.objects.get()
    assert (station.network, station.code, station.label) == (
        "IMIS",
        "VER2",
        "Les Ruinettes",
    )
    assert station.measured_at is not None and station.measured_at.tzinfo is not None


@pytest.mark.django_db
def test_a_newer_depth_updates_and_an_older_one_does_not() -> None:
    """The newer reading wins, whichever side it comes from."""
    station = SnowStationFactory.create(code="VER2", snow_depth_cm=72)
    item = serialise_snow_station(station)
    held_at = station.measured_at
    assert held_at is not None
    item["fields"]["snow_depth_cm"] = 80
    item["fields"]["measured_at"] = (held_at + dt.timedelta(hours=1)).isoformat()
    assert apply_snow_station(item, commit=True) == UPDATED
    assert SnowStation.objects.get().snow_depth_cm == 80
    item["fields"]["snow_depth_cm"] = 10
    item["fields"]["measured_at"] = (held_at - dt.timedelta(hours=5)).isoformat()
    assert apply_snow_station(item, commit=True) == UNCHANGED
    assert SnowStation.objects.get().snow_depth_cm == 80


@pytest.mark.django_db
def test_a_dry_run_writes_nothing() -> None:
    """commit=False counts the row it would create and creates none."""
    item = _item_of(SnowStationFactory.create())
    assert apply_snow_station(item, commit=False) == CREATED
    assert not SnowStation.objects.exists()


@pytest.mark.django_db
def test_an_unknown_network_is_refused() -> None:
    """A network this release does not know is an error, not a row."""
    item = _item_of(SnowStationFactory.create())
    item["network"] = "satellite"
    with pytest.raises(ValueError, match="unknown network"):
        apply_snow_station(item, commit=True)
    assert not SnowStation.objects.exists()
