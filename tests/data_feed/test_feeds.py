"""
tests/data_feed/test_feeds.py — Tests for apps.data_feed.feeds (SNOW-1197).

What each host feed may read (the allowlist — no favourite's weather, no
anonymous location, no resort without a slug), what an item looks like, and
a page's fixed query count. The bulletins feed and the paging rule moved to
apps.ingest with SNOW-1250 and are tested in tests/ingest/api/.
"""

from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from oauth2_provider.models import Application

from apps.data_feed.feeds import FEEDS, FEEDS_V2
from apps.ingest.public import FEED_MAX_LIMIT, feed_page
from apps.locations.models import ResortLocation
from apps.weather.models import Weather
from tests.factories import (
    FavouriteFactory,
    ForecastRecordFactory,
    FrontFactory,
    FrontRunFactory,
    GridHourlyFactory,
    GridPointFactory,
    LocationFactory,
    MicroRegionFactory,
    OAuthAccessTokenFactory,
    PassFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
    StormCandidateFactory,
    WeatherFactory,
)


def _all(name: str, **kwargs: Any) -> list[dict]:
    """Return every item of feed ``name``, following the cursor to the end."""
    items: list[dict] = []
    cursor = None
    while True:
        body = feed_page(FEEDS[name], since=None, cursor=cursor, limit=2, **kwargs)
        items += body["results"]
        cursor = body["next_cursor"]
        if cursor is None:
            return items


@pytest.mark.django_db
class TestAllowlist:
    """Each feed reads only what may leave production."""

    def test_weather_is_only_for_curated_locations(self) -> None:
        """A favourite's pin is fetched for weather, but its weather never leaves."""
        curated = ResortLocationFactory.create().location
        WeatherFactory.create(location=curated)
        WeatherFactory.create(location=FavouriteFactory.create().location)
        assert [i["location"] for i in _all("weather")] == [str(curated.uuid)]

    def test_locations_are_only_the_curated_estate(self) -> None:
        """An anonymous point (a favourite, a report) is never served."""
        linked = ResortLocationFactory.create().location
        centroid = LocationFactory.create()
        MicroRegionFactory.create(region_id="CH-9001", centroid_location=centroid)
        FavouriteFactory.create()
        LocationFactory.create(name="Named but reached by nothing")
        served = {i["uuid"] for i in _all("locations")}
        assert served == {str(linked.uuid), str(centroid.uuid)}

    def test_an_imported_place_is_served_with_its_osm_columns(self) -> None:
        """SNOW-1609: the OSM id and alternate names are served."""
        LocationFactory.create(place=True, osm_id="node/1", alt_names=["Sankt Anton"])
        (item,) = _all("locations")
        assert item["fields"]["osm_id"] == "node/1"
        assert item["fields"]["alt_names"] == ["Sankt Anton"]

    def test_a_listed_place_is_served_with_its_flag(self) -> None:
        """SNOW-1608: a place is public, so it is served, ``listed`` and all."""
        place = LocationFactory.create(place=True)
        (item,) = _all("locations")
        assert item["uuid"] == str(place.uuid)
        assert item["fields"]["listed"] is True


@pytest.mark.django_db
class TestStormGridFeeds:
    """SNOW-1657: the storm grid's three v2 feeds."""

    def _all(self, name: str) -> list[dict]:
        """Return every item of v2 feed ``name``."""
        body = feed_page(FEEDS_V2[name], since=None, cursor=None, limit=100)
        return list(body["results"])

    def test_only_the_grid_records_are_served(self) -> None:
        """A place's own forecast record never leaves production."""
        point = GridPointFactory.create(latitude=46.5, longitude=8.0)
        ForecastRecordFactory.create(location=None, grid_point=point)
        ForecastRecordFactory.create()  # a place's
        (item,) = self._all("grid-forecasts")
        assert item["grid_point"] == [46.5, 8.0]
        assert set(item["fields"]) == {
            "lead_days",
            "snowfall_cm",
            "rain_mm",
            "freezing_level_min_m",
            "temperature_min_c",
            "gust_max_kmh",
            "wind_direction_deg",
            "wind_speed_700_kmh",
            "wind_direction_700_deg",
            "wind_speed_250_kmh",
            "wind_direction_250_deg",
            "temperature_max_c",
            "freezing_level_max_m",
        }

    def test_a_storm_carries_what_the_page_reads(self) -> None:
        """Every field the storm page reads; never ``continues``."""
        StormCandidateFactory.create(countries=["AT", "CH"])
        (item,) = self._all("storm-candidates")
        assert {"forecast_on", "first_day"} <= set(item)
        assert "country" not in item  # SNOW-1694: keyed by run and first day
        fields = item["fields"]
        assert fields["countries"] == ["AT", "CH"]
        assert "continues" not in fields
        for name in ("last_day", "pattern", "regions", "runs_seen", "resorts_hit"):
            assert name in fields

    def test_a_front_travels_by_its_key_with_its_points(self) -> None:
        """SNOW-1676: the key at the top, the points as coordinates."""
        front = FrontFactory.create(countries=["AT", "CH"])
        FrontRunFactory.create(forecast_on=front.forecast_on, fronts_found=1)
        (item,) = self._all("fronts")
        assert item["forecast_on"] == front.forecast_on.isoformat()
        assert item["valid_to"] == front.valid_to.isoformat()
        assert item["kind"] == "COLD"
        assert item["anchor"] == [front.anchor_latitude, front.anchor_longitude]
        assert item["fields"]["points"] == front.points
        assert item["fields"]["countries"] == ["AT", "CH"]
        (marker,) = self._all("front-runs")
        assert marker["forecast_on"] == front.forecast_on.isoformat()
        assert marker["fields"] == {"fronts_found": 1}

    def test_every_grid_point_is_served(self) -> None:
        """The grid is terrain: every point goes."""
        GridPointFactory.create()
        GridPointFactory.create(country="")
        assert len(self._all("grid-points")) == 2

    def test_every_snow_station_is_served_by_network_and_code(self) -> None:
        """SNOW-1725: SLF's public stations, ridge ones included, keyed by network and code."""
        SnowStationFactory.create(code="VER2", snow_depth_cm=72)
        SnowStationFactory.create(code="VER1", station_type="WIND", snow_depth_cm=None)
        items = {i["code"]: i for i in self._all("snow-stations")}
        assert set(items) == {"VER1", "VER2"}
        assert items["VER2"]["network"] == "IMIS"
        assert items["VER2"]["fields"]["snow_depth_cm"] == 72
        assert isinstance(items["VER2"]["fields"]["measured_at"], str)

    def test_a_snow_station_names_its_weather_point(self) -> None:
        """SNOW-1726: the linked point's source uuid, or None."""
        point = LocationFactory.create(source_uuid=uuid.uuid4())
        SnowStationFactory.create(code="VER2", location=point)
        SnowStationFactory.create(code="VER1")
        items = {i["code"]: i for i in self._all("snow-stations")}
        assert items["VER2"]["location"] == str(point.source_uuid)
        assert items["VER1"]["location"] is None
        assert "location" not in items["VER2"]["fields"]


def _hours(run: dt.date, count: int = 3) -> dict[str, list]:
    """Return ``count`` hours of every series a row may hold, from ``run``."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    names = (
        "snowfall",
        "precipitation",
        "temperature_850hpa",
        "freezing_level_height",
        "wind_speed_700hpa",
        "wind_direction_700hpa",
        "temperature_2m",
        "relative_humidity_700hpa",
        "wind_gusts_10m",
    )
    hours: dict[str, list] = {
        "time": [(start + dt.timedelta(hours=n)).isoformat() for n in range(count)]
    }
    for n, name in enumerate(names):
        hours[name] = [float(n + 1)] * count
    return hours


@pytest.mark.django_db
class TestGridHourlyFeed:
    """SNOW-1702: each grid point's latest run, hour by hour."""

    RUN = dt.date(2026, 12, 10)

    def test_only_the_sent_series_travel(self) -> None:
        """The point by its coordinates, the run at the top, eight series."""
        point = GridPointFactory.create(latitude=46.5, longitude=8.0)
        GridHourlyFactory.create(
            grid_point=point, forecast_on=self.RUN, hours=_hours(self.RUN)
        )
        body = feed_page(FEEDS_V2["grid-hourly"], since=None, cursor=None, limit=10)
        (item,) = body["results"]
        assert item["grid_point"] == [46.5, 8.0]
        assert item["forecast_on"] == "2026-12-10"
        assert "updated_at" in item
        assert set(item["fields"]) == {"hours"}
        hours = item["fields"]["hours"]
        assert list(hours) == [
            "time",
            "snowfall",
            "precipitation",
            "temperature_850hpa",
            "freezing_level_height",
            "wind_speed_700hpa",
            "wind_direction_700hpa",
            "temperature_2m",
        ]
        assert hours["time"][0] == "2026-12-10T00:00:00+00:00"
        assert hours["snowfall"] == [1.0] * 3
        # The point sheet's temperature (SNOW-1709).
        assert hours["temperature_2m"] == [7.0] * 3

    def test_windowed_by_run_day(self) -> None:
        """from/to select rows by their run, not by when they changed."""
        GridHourlyFactory.create(forecast_on=self.RUN)
        GridHourlyFactory.create(forecast_on=self.RUN - dt.timedelta(days=3))
        body = feed_page(
            FEEDS_V2["grid-hourly"],
            since=None,
            cursor=None,
            limit=10,
            day_from=self.RUN - dt.timedelta(days=1),
            day_to=None,
        )
        assert [item["forecast_on"] for item in body["results"]] == ["2026-12-10"]

    def test_pages_by_cursor_under_its_own_ceiling(self, settings: Any) -> None:
        """A client asking for the most it may gets the feed's ceiling a page."""
        del settings.FEED_MAX_LIMIT
        settings.FEED_GRID_HOURLY_MAX_LIMIT = 2
        for _ in range(3):
            GridHourlyFactory.create(forecast_on=self.RUN)
        feed = FEEDS_V2["grid-hourly"]
        first = feed_page(feed, since=None, cursor=None, limit=FEED_MAX_LIMIT)
        assert len(first["results"]) == 2
        rest = feed_page(
            feed, since=None, cursor=first["next_cursor"], limit=FEED_MAX_LIMIT
        )
        assert len(rest["results"]) == 1
        assert rest["next_cursor"] is None

    def test_the_ceiling_defaults_to_50(self, settings: Any) -> None:
        """Unset, or set to nonsense, the ceiling is 50 rows."""
        feed = FEEDS_V2["grid-hourly"]
        assert feed.max_limit is not None
        del settings.FEED_GRID_HOURLY_MAX_LIMIT
        assert feed.max_limit() == 50
        settings.FEED_GRID_HOURLY_MAX_LIMIT = "lots"
        assert feed.max_limit() == 50
        settings.FEED_GRID_HOURLY_MAX_LIMIT = 0
        assert feed.max_limit() == 50

    def test_it_needs_a_v2_token(
        self, client: Client, service_client: Application, feed_token: str
    ) -> None:
        """Served under /api/data/v2/ only, to a token bound there."""
        GridHourlyFactory.create(forecast_on=self.RUN)
        url = "/api/data/v2/grid-hourly/"
        refused = client.get(url, headers={"Authorization": f"Bearer {feed_token}"})
        assert refused.status_code == 401
        token = OAuthAccessTokenFactory.create(
            user=None,
            application=service_client,
            scope="data",
            resource=["http://testserver/api/data/v2/"],
        ).raw_token
        response = client.get(url, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 200
        body = response.json()
        assert (body["feed"], body["version"]) == ("grid-hourly", 2)
        assert len(body["results"]) == 1
        assert client.get("/api/data/v1/grid-hourly/").status_code in (401, 404)


@pytest.mark.django_db
class TestItems:
    """What one item carries."""

    def test_weather_carries_its_columns(self) -> None:
        """A weather item is keyed by location uuid and day."""
        location = ResortLocationFactory.create().location
        WeatherFactory.create(location=location, observed_on=dt.date(2026, 10, 1))
        (item,) = _all("weather")
        assert item["observed_on"] == "2026-10-01"
        assert item["fields"]["temperature_2m_max"] == 4.5
        assert item["fields"]["forecast_on"] == "2026-10-01"

    def test_location_names_the_regions_it_is_centroid_of(self) -> None:
        """centroid_of carries region codes, not ids."""
        location = LocationFactory.create(name="Centre")
        MicroRegionFactory.create(region_id="CH-9002", centroid_location=location)
        (item,) = _all("locations")
        assert item["centroid_of"] == ["CH-9002"]
        assert item["fields"]["name"] == "Centre"

    def test_resort_carries_its_relations_as_natural_keys(self) -> None:
        """Region, pin, passes and links all travel as natural keys."""
        resort = ResortFactory.create(
            name="Verbier", geocoded=True, region__region_id="CH-4224"
        )
        resort.passes.add(PassFactory.create(slug="magic-pass", name="Magic Pass"))
        link = ResortLocationFactory.create(
            resort=resort, role=ResortLocation.ROLE.BASE, is_primary=True
        )
        (item,) = _all("resorts")
        assert item["slug"] == "verbier"
        assert item["region"] == "CH-4224"
        assert resort.location is not None
        assert item["location"] == str(resort.location.uuid)
        assert item["passes"] == [
            {"slug": "magic-pass", "name": "Magic Pass", "website": ""}
        ]
        assert item["locations"] == [
            {"location": str(link.location.uuid), "role": "BASE", "is_primary": True}
        ]
        assert item["fields"]["latitude"] == 46.1


@pytest.mark.django_db
def test_weather_queryset_is_not_a_favourites_query() -> None:
    """The weather feed's filter reads the public() set, nothing wider."""
    sql = str(FEEDS["weather"].queryset().query)
    assert "favourites_favourite" not in sql
    assert Weather._meta.db_table in sql


def _build(name: str, n: int) -> None:
    """Make ``n`` rows that feed ``name`` serves, each with every relation."""
    for _ in range(n):
        if name == "weather":
            WeatherFactory.create(location=ResortLocationFactory.create().location)
        elif name == "locations":
            MicroRegionFactory.create(centroid_location=LocationFactory.create())
        else:
            resort = ResortFactory.create(geocoded=True)
            resort.passes.add(PassFactory.create())
            ResortLocationFactory.create(resort=resort)


@pytest.mark.django_db
@pytest.mark.parametrize("name", [name for name in FEEDS if name != "bulletins"])
def test_a_page_costs_the_same_queries_at_any_size(name: str) -> None:
    """No N+1: a page of 12 rows reads the database as often as a page of 2."""
    _build(name, 13)
    first = feed_page(FEEDS[name], since=None, cursor=None, limit=1)

    def queries(limit: int) -> int:
        """Count the queries for one cursor page of ``limit`` rows."""
        with CaptureQueriesContext(connection) as ctx:
            body = feed_page(
                FEEDS[name], since=None, cursor=first["next_cursor"], limit=limit
            )
        assert len(body["results"]) == limit
        return len(ctx.captured_queries)

    assert queries(2) == queries(12)
