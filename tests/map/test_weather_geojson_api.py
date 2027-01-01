"""
tests/map/test_weather_geojson_api.py — Tests for /api/weather.geojson.

The map's Weather overlay feed (SNOW-761). One Location-anchored payload
replacing the resort-anchored and region-anchored feeds SNOW-762 removed.

The load-bearing assertion here is the **privacy** one: the feed is filtered
by ``Location.objects.public()``, so a location reachable only from a
``Favourite`` must not appear. Getting that wrong puts a stranger's private
pin and its coordinates on a public map, which is why it is a test rather
than a comment in the view.
"""

from __future__ import annotations

import datetime
import gzip
from typing import Any

import pytest
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.map.models import FeedBody
from tests.factories import (
    FavouriteFactory,
    FeedBodyFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
    WeatherFactory,
    weather_rows_from_days,
)


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """Clear the per-day payload cache between tests.

    The view memoises its payload under one key per day, so without this a
    payload built by one test would be served to the next.
    """
    cache.clear()


def _get() -> dict[str, Any]:
    """Fetch the feed and return its parsed payload.

    Returns:
        The decoded FeatureCollection.

    """
    response = Client().get(reverse("api:weather_geojson"))
    assert response.status_code == 200
    payload: dict[str, Any] = response.json()
    return payload


def _properties_by_name(payload: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Index a payload's feature properties by location name.

    Args:
        payload: The decoded FeatureCollection.

    Returns:
        Mapping of location name to its properties dict.

    """
    return {f["properties"]["name"]: f["properties"] for f in payload["features"]}


@pytest.mark.django_db
class TestPrivacy:
    """A favourite must never reach a public feed."""

    def test_a_favourite_only_location_is_absent(self) -> None:
        """``public()``, not ``active()`` — the difference is a leak.

        ``active()`` is the billable set (what we pay Open-Meteo for) and
        includes every location a Favourite reaches. Serving it here would
        publish a stranger's saved place and its coordinates.
        """
        favourite = FavouriteFactory.create()
        WeatherFactory.create(
            location=favourite.location, observed_on=timezone.localdate()
        )

        payload = _get()

        assert payload["features"] == []

    def test_a_curated_location_is_present(self) -> None:
        """A location a resort or a region centroid reaches is public."""
        resort_location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=resort_location)
        centroid = LocationFactory.create(name="CH-1000 centroid")
        MicroRegionFactory.create(centroid_location=centroid)

        payload = _get()

        assert sorted(_properties_by_name(payload)) == [
            "CH-1000 centroid",
            "Mont Fort",
        ]

    def test_a_listed_place_is_absent(self) -> None:
        """SNOW-1608: a place is public but has no weather of its own."""
        LocationFactory.create(place=True, name="Bruson")

        assert _get()["features"] == []


@pytest.mark.django_db
class TestPayloadShape:
    """Four properties per feature, and no more."""

    def test_a_feature_carries_exactly_the_six_declared_properties(self) -> None:
        """No ``kind`` and no ``region_id``.

        Nothing on the map reads them, and a field every visitor downloads
        and no visitor sees is payload for nothing.
        """
        location = LocationFactory.create(name="Mont Fort", elevation_m=3328.0)
        ResortLocationFactory.create(location=location)
        WeatherFactory.create(location=location, observed_on=timezone.localdate())

        feature = _get()["features"][0]

        assert set(feature["properties"]) == {
            "short_id",
            "name",
            "elevation_m",
            "resort_id",
            "resort_name",
            "days",
        }
        assert feature["properties"]["elevation_m"] == 3328.0
        # SNOW-797: the identifier is the opaque short id — the feed is
        # public and cacheable, so the pk must not be in it anywhere.
        assert feature["properties"]["short_id"] == location.short_id
        assert len(feature["properties"]["short_id"]) == 11
        assert str(location.pk) not in feature["properties"].values()

    def test_a_resort_pin_names_its_resort(self) -> None:
        """The map labels a resort's weather by name, drawn pin or not."""
        resort = ResortFactory.create(name="Zermatt", latitude=46.02, longitude=7.75)
        assert resort.location is not None
        WeatherFactory.create(
            location=resort.location, observed_on=timezone.localdate()
        )

        properties = _get()["features"][0]["properties"]

        assert properties["resort_id"] == resort.slug
        assert properties["resort_name"] == "Zermatt"

    def test_a_point_that_is_no_resort_pin_names_none(self) -> None:
        """A region centroid or a linked point carries empty strings."""
        linked = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=linked)
        MicroRegionFactory.create(centroid_location=LocationFactory.create(name="C"))

        for properties in _properties_by_name(_get()).values():
            assert properties["resort_id"] == ""
            assert properties["resort_name"] == ""

    def test_a_shared_pin_is_named_by_its_first_resort_by_name(self) -> None:
        """Two resorts on one Location: the first by name, as standing_at."""
        first = ResortFactory.create(name="Arolla", latitude=46.02, longitude=7.48)
        ResortFactory.create(name="Zinal", location=first.location)

        assert _get()["features"][0]["properties"]["resort_name"] == "Arolla"

    def test_a_retired_resort_does_not_name_its_pin(self) -> None:
        """A retired resort is off every public surface, the label too."""
        live = ResortFactory.create(name="Live", latitude=46.02, longitude=7.48)
        ResortFactory.create(name="Aaa retired", location=live.location, retired=True)

        assert _get()["features"][0]["properties"]["resort_name"] == "Live"

    def test_geometry_is_lon_lat(self) -> None:
        """GeoJSON ordering is [longitude, latitude] per RFC 7946."""
        location = LocationFactory.create(latitude=46.1, longitude=7.4)
        ResortLocationFactory.create(location=location)

        feature = _get()["features"][0]

        assert feature["geometry"]["coordinates"] == [7.4, 46.1]

    def test_days_carries_today_and_the_forward_window(self) -> None:
        """One row per location supplies the whole week via ``forecast``."""
        today = timezone.localdate()
        tomorrow = today + datetime.timedelta(days=1)
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        WeatherFactory.create(
            location=location,
            observed_on=today,
            weather_code=3,
            temperature_2m_max=4.5,
        )
        weather_rows_from_days(
            location,
            [
                {
                    "date": tomorrow.isoformat(),
                    "weather_code": 71,
                    "sunrise": f"{tomorrow}T06:30:00+00:00",
                    "sunset": f"{tomorrow}T20:15:00+00:00",
                    "temperature_2m_max": 1.0,
                }
            ],
        )

        days = _get()["features"][0]["properties"]["days"]

        assert days == {
            today.isoformat(): {"code": 3, "icon": "cloudy.svg", "tmax": 4.5},
            tomorrow.isoformat(): {
                "code": 71,
                "icon": "light_snow.svg",
                "tmax": 1.0,
            },
        }

    def test_each_day_carries_its_icon_derived_from_its_code(self) -> None:
        """SNOW-1343: the feed serves the icon, so the map holds no table.

        Each day's icon is derived from its own row's code (SNOW-1337: one
        row per day). A day/night pair is always the day variant on the map.
        """
        today = timezone.localdate()
        tomorrow = today + datetime.timedelta(days=1)
        after = today + datetime.timedelta(days=2)
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        WeatherFactory.create(location=location, observed_on=today, weather_code=0)
        WeatherFactory.create(location=location, observed_on=tomorrow, weather_code=2)
        WeatherFactory.create(location=location, observed_on=after, weather_code=86)

        days = _get()["features"][0]["properties"]["days"]

        assert {key: day["icon"] for key, day in days.items()} == {
            today.isoformat(): "clear-day.svg",
            tomorrow.isoformat(): "partly_cloudy-day.svg",
            after.isoformat(): "heavy_snow.svg",
        }

    def test_a_location_with_no_row_gets_a_feature_with_no_days(self) -> None:
        """Absence would be indistinguishable from "we don't know this place".

        The map filters an empty ``days`` out at draw time, so the feature
        costs nothing and the payload stays a complete answer to "which
        locations are public".
        """
        location = LocationFactory.create(name="Unfetched")
        ResortLocationFactory.create(location=location)

        assert _get()["features"][0]["properties"]["days"] == {}


@pytest.mark.django_db
class TestCaching:
    """The feed is shared-cached, so it must not vary on the session."""

    def test_response_is_publicly_cacheable_and_does_not_vary_on_cookie(
        self,
    ) -> None:
        """``Vary: Cookie`` would defeat the CDN cache entirely.

        The ``@vary_on_headers`` decorator is necessary but not sufficient —
        any middleware that read ``request.user`` here would make
        SessionMiddleware add the header back.
        """
        response = Client().get(reverse("api:weather_geojson"))

        assert "public" in response["Cache-Control"]
        assert "Cookie" not in response.get("Vary", "")

    def test_freshness_headers_report_the_oldest_row(self) -> None:
        """A payload is only as fresh as its stalest constituent."""
        today = timezone.localdate()
        older = timezone.now() - datetime.timedelta(hours=6)
        for offset, fetched_at in ((0.0, timezone.now()), (0.5, older)):
            location = LocationFactory.create(latitude=46.1 + offset)
            ResortLocationFactory.create(location=location)
            WeatherFactory.create(
                location=location, observed_on=today, fetched_at=fetched_at
            )

        response = Client().get(reverse("api:weather_geojson"))

        generated_at = datetime.datetime.fromisoformat(response["X-Data-Generated-At"])
        assert abs((generated_at - older).total_seconds()) < 1

    def test_a_row_stored_by_an_older_version_is_not_served(self) -> None:
        """A changed feature shape rebuilds the row after the deploy (SNOW-1787)."""
        FeedBodyFactory.create(
            feed=FeedBody.Feed.WEATHER, country="", source_version="v3:old"
        )

        assert _get() == {"type": "FeatureCollection", "features": []}

    def test_a_stored_row_is_sent_as_it_is(self) -> None:
        """One query, gzipped or plain, and a 304 for a copy still held."""
        location = LocationFactory.create(name="Mont Fort")
        ResortLocationFactory.create(location=location)
        WeatherFactory.create(location=location, observed_on=timezone.localdate())
        url = reverse("api:weather_geojson")
        plain = Client().get(url)

        with CaptureQueriesContext(connection) as ctx:
            zipped = Client().get(url, headers={"accept-encoding": "gzip"})
        assert len(ctx) == 1
        assert zipped["Content-Encoding"] == "gzip"
        assert gzip.decompress(zipped.content) == plain.content
        for name in ("Cache-Control", "X-Data-Generated-At", "ETag"):
            assert zipped[name] == plain[name]

        held = Client().get(url, headers={"if-none-match": plain["ETag"]})
        assert held.status_code == 304
        assert held.content == b""
        assert held["X-Data-Generated-At"] == plain["X-Data-Generated-At"]


@pytest.mark.django_db
class TestQueries:
    """The feed reads what the map draws and nothing more."""

    def test_hourly_is_not_loaded(self) -> None:
        """The hourly column is the bulk of a row and the map never reads it."""
        location = LocationFactory.create()
        ResortLocationFactory.create(location=location)
        WeatherFactory.create(location=location, observed_on=timezone.localdate())

        with CaptureQueriesContext(connection) as queries:
            _get()

        weather_reads = [
            q["sql"] for q in queries.captured_queries if "weather_weather" in q["sql"]
        ]
        assert weather_reads
        assert all('"hourly"' not in sql for sql in weather_reads)


@pytest.mark.django_db
class TestRequestedListedResort:
    """SNOW-1628: a listed resort's pin joins the feed once a reader asks."""

    def test_a_requested_listed_pin_is_in_the_feed_named(self) -> None:
        """Before the request it is absent; after it, named by its resort."""
        resort = ResortFactory.create(
            name="Chamonix", curated=False, latitude=45.92, longitude=6.87
        )
        assert resort.location is not None
        assert _get()["features"] == []

        resort.location.weather_requested_at = timezone.now()
        resort.location.save()
        cache.clear()

        properties = _get()["features"][0]["properties"]
        assert properties["resort_name"] == "Chamonix"


_WEST = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}
_EAST = {
    "type": "Polygon",
    "coordinates": [[[8.0, 46.0], [8.5, 46.0], [8.5, 46.5], [8.0, 46.5], [8.0, 46.0]]],
}


@pytest.mark.django_db
class TestCentroidsAStationReplaces:
    """SNOW-1726: a centroid gives way to a snow station's point in its region."""

    def _centroid(self, name: str, *boundaries: dict[str, Any]) -> Any:
        """Return a named centroid of a new region for each of ``boundaries``."""
        centroid = LocationFactory.create(name=name)
        for boundary in boundaries:
            MicroRegionFactory.create(centroid_location=centroid, boundary=boundary)
        return centroid

    def _station_point(
        self, latitude: float = 46.2, longitude: float = 7.2, *, today: bool = True
    ) -> Any:
        """Return a station's point, with a weather row for today if ``today``."""
        point = LocationFactory.create(
            name="Lac des Vaux", latitude=latitude, longitude=longitude
        )
        SnowStationFactory.create(location=point, owns_location=True)
        if today:
            WeatherFactory.create(location=point, observed_on=timezone.localdate())
        return point

    def test_a_centroid_whose_region_holds_a_station_point_is_hidden(self) -> None:
        """The station's point is drawn; the centroid beside it is not."""
        self._centroid("West centre", _WEST)
        self._centroid("East centre", _EAST)
        self._station_point()

        names = set(_properties_by_name(_get()))

        assert names == {"Lac des Vaux", "East centre"}

    def test_a_centroid_a_resort_reaches_is_kept(self) -> None:
        """A centroid that is also a resort's point stays, as that point."""
        centroid = self._centroid("Village centre", _WEST)
        ResortLocationFactory.create(location=centroid)
        self._station_point()

        assert set(_properties_by_name(_get())) == {"Village centre", "Lac des Vaux"}

    def test_every_centroid_is_drawn_without_stations(self) -> None:
        """No station point, nothing hidden."""
        self._centroid("West centre", _WEST)

        assert set(_properties_by_name(_get())) == {"West centre"}

    def test_a_centroid_of_two_regions_needs_a_station_in_both(self) -> None:
        """A station in one of its regions leaves the other uncovered: kept."""
        self._centroid("Shared centre", _WEST, _EAST)
        self._station_point()

        assert set(_properties_by_name(_get())) == {"Shared centre", "Lac des Vaux"}

    def test_a_centroid_of_two_regions_each_holding_a_station_is_hidden(
        self,
    ) -> None:
        """Both its regions covered: the centroid gives way."""
        self._centroid("Shared centre", _WEST, _EAST)
        self._station_point()
        self._station_point(longitude=8.2)

        assert set(_properties_by_name(_get())) == {"Lac des Vaux"}

    def test_a_station_point_with_no_weather_today_covers_nothing(self) -> None:
        """A point made since the last fetch: the centroid stays drawn."""
        self._centroid("West centre", _WEST)
        self._station_point(today=False)

        assert "West centre" in set(_properties_by_name(_get()))

    def test_an_inactive_station_point_covers_nothing(self) -> None:
        """A silent station's kept point is no weather point."""
        self._centroid("West centre", _WEST)
        point = self._station_point()
        point.snow_stations.update(location_active=False)

        assert set(_properties_by_name(_get())) == {"West centre"}
