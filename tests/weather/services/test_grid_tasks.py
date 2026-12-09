"""
tests/weather/services/test_grid_tasks.py — one grid point's fetch (SNOW-1641).

The task writes a grid point's week in one transaction, refines the same
records on a second run the same day, and opens the Open-Meteo breaker on
a 429, leaving the point for the next run. Nothing it writes reaches a
``Weather``, ``SourceLocation`` or ``SourceWeather`` row, the map's weather
feed, the v2 weather data feed or an offline download.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest import mock

import pytest
import requests
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from freezegun import freeze_time
from oauth2_provider.models import Application

from apps.core.command_tasks import backing_off
from apps.ingest.public import SourceLocation, SourceWeather
from apps.locations.services.elevation import OPEN_METEO
from apps.weather.models import ForecastRecord, Weather
from apps.weather.services.grid_tasks import fetch_grid_point_task
from apps.weather.services.station_tasks import OpenMeteoThrottled
from tests.factories import (
    GridPointFactory,
    OAuthAccessTokenFactory,
    OAuthApplicationFactory,
)

GET = "apps.ingest.sources.open_meteo.requests.get"
# 23:30 UTC on the 9th: already the 10th in the Alps, still the 9th in UTC.
NOW = datetime.datetime(2026, 12, 9, 23, 30, tzinfo=datetime.UTC)
DAY = datetime.date(2026, 12, 9)


def _payload(snow: float = 1.0) -> dict[str, Any]:
    """Return two UTC days of hours, ``snow`` cm an hour, a westerly jet."""
    times = [
        f"{(DAY + datetime.timedelta(days=d)).isoformat()}T{h:02d}:00"
        for d in range(2)
        for h in range(24)
    ]
    count = len(times)
    return {
        "hourly": {
            "time": times,
            "snowfall": [snow] * count,
            "precipitation": [snow * 0.7] * count,
            "temperature_2m": [-6.0] * count,
            "freezing_level_height": [1400.0] * count,
            "wind_speed_10m": [20.0] * count,
            "wind_direction_10m": [280.0] * count,
            "wind_gusts_10m": [55.0] * count,
            "wind_speed_700hPa": [60.0] * count,
            "wind_direction_700hPa": [270.0] * count,
            "wind_speed_250hPa": [180.0] * count,
            "wind_direction_250hPa": [260.0] * count,
        }
    }


def _response(payload: dict[str, Any]) -> mock.Mock:
    """Return a mock response yielding ``payload``."""
    response = mock.Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


@pytest.mark.django_db
class TestFetchGridPointTask:
    """One grid point's week, written together."""

    def test_writes_a_record_per_utc_day_of_the_run(self) -> None:
        """The run is the UTC day; each day carries the steering winds."""
        point = GridPointFactory.create()
        with freeze_time(NOW), mock.patch(GET, return_value=_response(_payload())):
            assert fetch_grid_point_task.call(point.pk) == 2
        records = list(ForecastRecord.objects.order_by("observed_on"))
        assert [(r.forecast_on, r.observed_on, r.lead_days) for r in records] == [
            (DAY, DAY, 0),
            (DAY, DAY + datetime.timedelta(days=1), 1),
        ]
        first = records[0]
        assert first.grid_point_id == point.pk
        assert first.location_id is None
        assert first.snowfall_cm == 24.0
        assert first.temperature_min_c == -6.0
        assert first.gust_max_kmh == 55.0
        assert first.freezing_level_min_m == 1400.0
        assert first.wind_speed_700_kmh == 60.0
        assert first.wind_direction_700_deg == 270.0
        assert first.wind_speed_250_kmh == 180.0
        assert first.wind_direction_250_deg == 260.0

    def test_one_transaction(self) -> None:
        """A failure part-way through the week leaves none of it."""
        point = GridPointFactory.create()
        real = ForecastRecord.objects.update_or_create
        calls = {"n": 0}

        def _second_fails(*args: Any, **kwargs: Any) -> Any:
            """Write the first day, then fail."""
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("boom")
            return real(*args, **kwargs)

        with (
            freeze_time(NOW),
            mock.patch(GET, return_value=_response(_payload())),
            mock.patch.object(
                ForecastRecord.objects, "update_or_create", side_effect=_second_fails
            ),
            pytest.raises(RuntimeError),
        ):
            fetch_grid_point_task.call(point.pk)
        assert not ForecastRecord.objects.exists()

    def test_a_second_run_the_same_day_refines(self) -> None:
        """The same records, rewritten with the newer forecast."""
        point = GridPointFactory.create()
        with freeze_time(NOW):
            with mock.patch(GET, return_value=_response(_payload(1.0))):
                fetch_grid_point_task.call(point.pk)
            with mock.patch(GET, return_value=_response(_payload(2.0))):
                fetch_grid_point_task.call(point.pk)
        assert ForecastRecord.objects.count() == 2
        assert set(ForecastRecord.objects.values_list("snowfall_cm", flat=True)) == {
            48.0
        }

    def test_a_429_opens_the_breaker_and_leaves_the_point(self) -> None:
        """The task fails, writes nothing, and the next task asks nothing."""
        point = GridPointFactory.create()
        other = GridPointFactory.create()
        refused = requests.HTTPError("429", response=mock.Mock(status_code=429))
        with (
            freeze_time(NOW),
            mock.patch(GET, side_effect=refused) as get,
        ):
            with pytest.raises(OpenMeteoThrottled, match="throttled"):
                fetch_grid_point_task.call(point.pk)
            assert fetch_grid_point_task.call(other.pk) is None
        assert get.call_count == 1
        assert backing_off(OPEN_METEO)
        assert not ForecastRecord.objects.exists()

    def test_an_outage_opens_the_breaker(self) -> None:
        """A timeout is Open-Meteo's, not the point's."""
        point = GridPointFactory.create()
        with (
            mock.patch(GET, side_effect=requests.Timeout("slow")),
            pytest.raises(OpenMeteoThrottled, match="unavailable"),
        ):
            fetch_grid_point_task.call(point.pk)
        assert backing_off(OPEN_METEO)

    def test_a_bad_request_fails_the_point_alone(self) -> None:
        """A 4xx raises as it is and leaves the breaker shut."""
        point = GridPointFactory.create()
        refused = requests.HTTPError("400", response=mock.Mock(status_code=400))
        with mock.patch(GET, side_effect=refused), pytest.raises(requests.HTTPError):
            fetch_grid_point_task.call(point.pk)
        assert not backing_off(OPEN_METEO)

    def test_a_deleted_point_asks_nothing(self) -> None:
        """The task re-checks its row."""
        point = GridPointFactory.create()
        pk = point.pk
        point.delete()
        with mock.patch(GET) as get:
            assert fetch_grid_point_task.call(pk) is None
        get.assert_not_called()


@pytest.mark.django_db
class TestNothingLeaks:
    """A grid fetch reaches no place, feed or download."""

    @pytest.fixture(autouse=True)
    def _fetched(self) -> None:
        """Fetch one grid point at 46.15 N, 7.15 E, then clear the caches."""
        self.point = GridPointFactory.create(latitude=46.15, longitude=7.15)
        with freeze_time(NOW), mock.patch(GET, return_value=_response(_payload())):
            fetch_grid_point_task.call(self.point.pk)
        assert ForecastRecord.objects.filter(grid_point=self.point).count() == 2
        cache.clear()

    def test_no_weather_or_service_rows(self) -> None:
        """Only ForecastRecord rows are written."""
        assert not Weather.objects.exists()
        assert not SourceLocation.objects.exists()
        assert not SourceWeather.objects.exists()

    def test_not_on_the_maps_weather_feed(self) -> None:
        """/api/weather.geojson draws no grid point."""
        response = Client().get(reverse("api:weather_geojson"))
        assert response.status_code == 200
        assert response.json()["features"] == []

    def test_not_in_the_offline_area_payload(self) -> None:
        """An offline download over the point names no weather to warm."""
        response = Client().get(
            reverse("api:area_content"), {"bbox": "7.1,46.1,7.2,46.2"}
        )
        assert response.status_code == 200
        assert response.json()["weather"] == []

    def test_not_in_the_v2_weather_data_feed(self) -> None:
        """/api/data/v2/weather/ serves no grid record."""
        service = OAuthApplicationFactory.create(
            name="Staging",
            client_type=Application.CLIENT_CONFIDENTIAL,
            authorization_grant_type=Application.GRANT_CLIENT_CREDENTIALS,
            redirect_uris="",
        )
        token = OAuthAccessTokenFactory.create(
            user=None,
            application=service,
            scope="data",
            resource=["http://testserver/api/data/v2/"],
        ).raw_token
        response = Client().get(
            reverse("api:data_feed:weather_v2"),
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 200
        assert response.json()["results"] == []
        assert str(self.point.uuid) not in response.content.decode()
