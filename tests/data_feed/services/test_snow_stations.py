"""
tests/data_feed/services/test_snow_stations.py — apply the ``snow-stations`` v2 feed (SNOW-1725).

An item round-trips from ``serialise_snow_station``; the apply has its
three outcomes, writes nothing on a dry run, keeps a newer depth over an
older item, and refuses a network it does not know. SNOW-1726: it links
the weather point the item names.
"""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from apps.data_feed.feeds import serialise_snow_station
from apps.data_feed.services.reference import CREATED, UNCHANGED, UPDATED
from apps.data_feed.services.snow_stations import apply_snow_station
from apps.weather.models import SnowStation
from tests.factories import LocationFactory, SnowStationFactory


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


@pytest.mark.django_db
class TestLocation:
    """SNOW-1726: the station's weather point travels by its source uuid."""

    def test_the_station_is_linked_to_the_named_point(self) -> None:
        """The point carrying the item's uuid is linked."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        item = _item_of(SnowStationFactory.create(location=point))
        assert item["location"] == str(point.source_uuid)
        assert apply_snow_station(item, commit=True) == CREATED
        assert SnowStation.objects.get().location == point

    def test_a_new_link_on_an_unchanged_station_is_an_update(self) -> None:
        """The depth is the same; the link is the change."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        station = SnowStationFactory.create()
        item = serialise_snow_station(station)
        item["location"] = str(point.source_uuid)
        assert apply_snow_station(item, commit=False) == UPDATED
        station.refresh_from_db()
        assert station.location_id is None
        assert apply_snow_station(item, commit=True) == UPDATED
        assert SnowStation.objects.get(pk=station.pk).location == point
        assert apply_snow_station(item, commit=True) == UNCHANGED

    def test_an_unknown_point_leaves_the_station_unlinked(self) -> None:
        """A point this instance has not pulled yet: no link, no error."""
        item = _item_of(SnowStationFactory.create())
        item["location"] = str(uuid.uuid4())
        assert apply_snow_station(item, commit=True) == CREATED
        assert SnowStation.objects.get().location is None

    def test_no_point_unlinks_the_station(self) -> None:
        """Production unlinked it, so staging does too."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        station = SnowStationFactory.create(location=point)
        item = serialise_snow_station(station)
        item["location"] = None
        assert apply_snow_station(item, commit=True) == UPDATED
        station.refresh_from_db()
        assert station.location is None

    def test_a_missing_location_member_leaves_the_link_alone(self) -> None:
        """An item from a release before the link says nothing of it."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        station = SnowStationFactory.create(
            location=point, owns_location=True, location_active=False
        )
        item = serialise_snow_station(station)
        for member in ("location", "owns_location", "location_active"):
            del item[member]
        assert apply_snow_station(item, commit=True) == UNCHANGED
        station.refresh_from_db()
        assert (station.location, station.owns_location, station.location_active) == (
            point,
            True,
            False,
        )

    def test_ownership_and_activity_travel_with_the_link(self) -> None:
        """Staging knows the point is the station's own, and kept inactive."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        item = _item_of(
            SnowStationFactory.create(
                location=point, owns_location=True, location_active=False
            )
        )
        assert (item["owns_location"], item["location_active"]) == (True, False)
        assert apply_snow_station(item, commit=True) == CREATED
        station = SnowStation.objects.get()
        assert (station.location, station.owns_location, station.location_active) == (
            point,
            True,
            False,
        )

    def test_a_change_of_activity_alone_is_an_update(self) -> None:
        """Production made the station's point inactive; staging follows."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        station = SnowStationFactory.create(location=point, owns_location=True)
        item = serialise_snow_station(station)
        item["location_active"] = False
        assert apply_snow_station(item, commit=True) == UPDATED
        station.refresh_from_db()
        assert not station.location_active
        assert apply_snow_station(item, commit=True) == UNCHANGED

    def test_an_explicit_null_clears_ownership_too(self) -> None:
        """Unlinked, the station owns nothing and is active by default."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        station = SnowStationFactory.create(
            location=point, owns_location=True, location_active=False
        )
        item = serialise_snow_station(station)
        item["location"] = None
        assert apply_snow_station(item, commit=True) == UPDATED
        station.refresh_from_db()
        assert (station.location, station.owns_location, station.location_active) == (
            None,
            False,
            True,
        )
