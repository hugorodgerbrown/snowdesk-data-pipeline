"""
tests/weather/services/test_reference.py — The app's side of the weather service.

SNOW-1253: production mirrors its curated estate into ingest's place list,
and applies each service row into ``Weather`` through
``Location.source_uuid``. A favourite never reaches the service.
"""

from __future__ import annotations

import datetime as dt

import pytest
from django.utils import timezone

from apps.ingest.public import SourceLocation
from apps.weather.exceptions import ImmutableWeatherRowError
from apps.weather.models import Weather
from apps.weather.services.reference import (
    apply_source_weather,
    mirror_reference_locations,
)
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
    SourceLocationFactory,
    SourceWeatherFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db


class TestMirrorReferenceLocations:
    """Production's curated estate is the station list."""

    def test_a_public_location_becomes_a_station_under_its_own_uuid(self) -> None:
        """The location is linked to the station by its own uuid, coordinate exact."""
        link = ResortLocationFactory.create(
            location__name="Attelas",
            location__latitude=46.0987654,
            location__longitude=7.2512345,
            location__elevation_m=2727.0,
        )
        counts = mirror_reference_locations()

        location = link.location
        location.refresh_from_db()
        assert location.source_uuid == location.uuid
        station = SourceLocation.objects.get()
        assert station.uuid == location.uuid
        assert (station.latitude, station.longitude) == (46.0987654, 7.2512345)
        assert station.elevation_m == 2727.0
        assert station.name == "Attelas"
        assert counts["linked"] == 1
        assert counts["created"] == 1

    def test_a_station_carries_what_a_client_needs_to_rebuild_the_row(
        self,
    ) -> None:
        """SNOW-1271: kind, short id, address and the regions it centres."""
        fetched = timezone.now()
        location = LocationFactory.create(
            what3words="filled.count.soap", what3words_fetched_at=fetched
        )
        MicroRegionFactory.create(region_id="CH-2222", centroid_location=location)
        MicroRegionFactory.create(region_id="CH-1111", centroid_location=location)
        mirror_reference_locations()
        document = SourceLocation.objects.get().document
        assert document == {
            "short_id": location.short_id,
            "kind": location.kind,
            "what3words": "filled.count.soap",
            "what3words_fetched_at": fetched.isoformat(),
            "listed": False,
            "osm_id": None,
            "alt_names": [],
            "centroid_of": ["CH-1111", "CH-2222"],
        }

    def test_a_favourite_never_becomes_a_station(self) -> None:
        """User data never leaves the instance."""
        favourite = FavouriteFactory.create()
        mirror_reference_locations()
        assert SourceLocation.objects.count() == 0
        location = favourite.location
        assert location is not None
        location.refresh_from_db()
        assert location.source_uuid is None

    def test_a_second_run_changes_nothing(self) -> None:
        """Linked once; afterwards the mirror is a no-op."""
        ResortLocationFactory.create()
        mirror_reference_locations()
        counts = mirror_reference_locations()
        assert counts["linked"] == 0
        assert counts["unchanged"] == 1

    def test_a_place_no_longer_curated_is_tombstoned(self) -> None:
        """Unlinking a resort's location tombstones its station."""
        link = ResortLocationFactory.create()
        mirror_reference_locations()
        link.delete()
        counts = mirror_reference_locations()
        assert counts["deleted"] == 1
        assert SourceLocation.objects.get().deleted_at is not None


class TestMirrorStationPoints:
    """SNOW-1726: a place sharing an SLF snow station is forecast there."""

    def test_a_matched_place_carries_the_stations_point(self) -> None:
        """The forecast point is the station's; the place keeps its own."""
        link = ResortLocationFactory.create(
            location__latitude=46.1,
            location__longitude=7.2,
            location__elevation_m=2000.0,
        )
        SnowStationFactory.create(
            location=link.location,
            latitude=46.105,
            longitude=7.205,
            elevation_m=2050.0,
        )
        mirror_reference_locations()
        row = SourceLocation.objects.get()
        assert (row.latitude, row.longitude, row.elevation_m) == (46.1, 7.2, 2000.0)
        assert row.forecast_point() == (46.105, 7.205, 2050.0)

    def test_an_unlinked_place_has_no_forecast_point(self) -> None:
        """No station, no override: the forecast is fetched at the place."""
        ResortLocationFactory.create()
        mirror_reference_locations()
        row = SourceLocation.objects.get()
        assert row.forecast_latitude is None
        assert row.forecast_longitude is None
        assert row.forecast_elevation_m is None

    def test_an_inactive_link_moves_no_forecast(self) -> None:
        """A silent station's link carries no override."""
        link = ResortLocationFactory.create()
        SnowStationFactory.create(location=link.location, location_active=False)
        mirror_reference_locations()
        assert SourceLocation.objects.get().forecast_latitude is None

    def test_a_station_point_is_mirrored_and_fetched(self) -> None:
        """A station's own named point is public and fetched."""
        point = LocationFactory.create(name="Lac des Vaux")
        SnowStationFactory.create(location=point)
        mirror_reference_locations()
        row = SourceLocation.objects.get()
        assert row.name == "Lac des Vaux"
        assert row.fetched is True


class TestMirrorListedPlaces:
    """SNOW-1608: a listed place is mirrored, but never fetched."""

    def test_a_place_is_mirrored_unfetched_and_listed(self) -> None:
        """A client learns of the place; the service pays nothing for it."""
        place = LocationFactory.create(place=True, name="Bruson")
        mirror_reference_locations()
        station = SourceLocation.objects.get()
        assert station.uuid == place.uuid
        assert station.fetched is False
        assert station.document["listed"] is True
        assert station.document["kind"] == "VILLAGE"
        assert list(SourceLocation.objects.fetched()) == []

    def test_an_imported_place_carries_its_osm_id_and_alternates(self) -> None:
        """SNOW-1609: a client rebuilds the place with both."""
        LocationFactory.create(
            place=True, osm_id="node/123", alt_names=["Sankt Anton am Arlberg"]
        )
        mirror_reference_locations()
        document = SourceLocation.objects.get().document
        assert document["osm_id"] == "node/123"
        assert document["alt_names"] == ["Sankt Anton am Arlberg"]

    def test_a_curated_place_is_fetched(self) -> None:
        """Once a resort pins it, the station is fetched like any other."""
        place = LocationFactory.create(place=True)
        mirror_reference_locations()
        ResortFactory.create(location=place)
        counts = mirror_reference_locations()
        assert counts["updated"] == 1
        assert SourceLocation.objects.get().fetched is True

    def test_a_removed_place_is_tombstoned(self) -> None:
        """Clearing ``listed`` takes the place out of the list."""
        place = LocationFactory.create(place=True)
        mirror_reference_locations()
        place.listed = False
        place.save()
        counts = mirror_reference_locations()
        assert counts["deleted"] == 1
        assert SourceLocation.objects.get().deleted_at is not None


class TestApplySourceWeather:
    """A service row lands in the Weather of the location carrying its uuid."""

    def test_the_row_is_copied_into_weather(self) -> None:
        """Every column is copied; the key is the location and the day."""
        station = SourceLocationFactory.create()
        location = LocationFactory.create(source_uuid=station.uuid)
        row = SourceWeatherFactory.create(
            location=station,
            weather_code=71,
            snowfall_sum=12.5,
            hourly=[{"time": "x"}],
            forecast_on=timezone.localdate(),
        )

        weather, created = apply_source_weather(row)  # type: ignore[misc]

        assert created
        assert weather.location == location
        assert weather.observed_on == row.observed_on
        assert weather.weather_code == 71
        assert weather.snowfall_sum == 12.5
        assert weather.hourly == [{"time": "x"}]
        assert weather.forecast_on == row.forecast_on
        assert weather.fetched_at == row.fetched_at

    def test_todays_row_is_refined_on_a_second_apply(self) -> None:
        """The same day applied twice updates the one Weather row."""
        station = SourceLocationFactory.create()
        LocationFactory.create(source_uuid=station.uuid)
        row = SourceWeatherFactory.create(location=station)
        apply_source_weather(row)
        row.weather_code = 0
        row.save()
        _, created = apply_source_weather(row)  # type: ignore[misc]
        assert not created
        assert Weather.objects.get().weather_code == 0

    def test_a_place_this_instance_lacks_is_skipped(self) -> None:
        """No location carries the uuid yet: nothing is written."""
        assert apply_source_weather(SourceWeatherFactory.create()) is None
        assert Weather.objects.count() == 0

    def test_the_past_day_rule_still_holds(self) -> None:
        """Applying cannot rewrite a past Weather row."""
        yesterday = timezone.localdate() - dt.timedelta(days=1)
        station = SourceLocationFactory.create()
        location = LocationFactory.create(source_uuid=station.uuid)
        WeatherFactory.create(location=location, observed_on=yesterday)
        row = SourceWeatherFactory.create(location=station, observed_on=yesterday)
        with pytest.raises(ImmutableWeatherRowError):
            apply_source_weather(row)


class TestMirrorUncuratedResortPoints:
    """SNOW-1510: an uncurated resort's points are mirrored, never fetched."""

    def test_an_uncurated_resort_pin_is_mirrored_unfetched(self) -> None:
        """The service holds the pin; it fetches nothing for it."""
        pin = LocationFactory.create(anonymous=True)
        resort = ResortFactory.create(location=pin, curated=False)
        mirror_reference_locations()
        assert SourceLocation.objects.get().fetched is False

        resort.curated = True
        resort.save(update_fields=["curated"])
        mirror_reference_locations()

        assert SourceLocation.objects.get().fetched is True
