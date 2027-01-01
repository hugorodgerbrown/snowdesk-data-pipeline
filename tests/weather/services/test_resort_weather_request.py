"""
tests/weather/services/test_resort_weather_request.py — a listed resort's own weather, on demand.

SNOW-1628: ``request_resort_weather`` stamps each of a listed resort's own
points once and enqueues one fetch per point stamped; the task fetches the
point and drops the map feed's memo for today.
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
from django.utils import timezone

from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    back_off,
    backing_off,
    is_outside,
)
from apps.ingest.public import SourceLocation, SourceWeather
from apps.locations.models import Location, ResortLocation
from apps.locations.services.elevation import OPEN_METEO
from apps.public.bulletin_panels import resort_own_points
from apps.weather.models import Weather
from apps.weather.services import resort_weather_request
from apps.weather.services.resort_weather_request import (
    fetch_requested_weather_task,
    request_resort_weather,
    weather_feed_stale_key,
)
from apps.weather.services.station_tasks import OpenMeteoThrottled
from tests.factories import LocationFactory, ResortFactory, ResortLocationFactory


@pytest.fixture
def enqueued() -> Any:
    """Replace the task's enqueue with a mock and return it."""
    # A task is a frozen dataclass, so the module's name for it is replaced.
    with mock.patch.object(resort_weather_request, "fetch_requested_weather_task") as t:
        yield t.enqueue


def _listed_resort() -> Any:
    """Return a listed (uncurated) resort with a pin."""
    return ResortFactory.create(curated=False, latitude=45.92, longitude=6.87)


@pytest.mark.django_db
class TestRequestResortWeather:
    """Stamp once, enqueue once, and leave curated or retired resorts alone."""

    def test_stamps_the_pin_and_enqueues_one_fetch(
        self, enqueued: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The first view stamps the pin and fetches it, on commit."""
        resort = _listed_resort()

        with django_capture_on_commit_callbacks(execute=True):
            stamped = request_resort_weather(resort, resort_own_points(resort))

        assert stamped == 1
        resort.location.refresh_from_db()
        assert resort.location.weather_requested_at is not None
        enqueued.assert_called_once_with(resort.location.pk)

    def test_a_second_view_does_nothing(
        self, enqueued: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The conditional update is the guard: a stamped point is never re-asked."""
        resort = _listed_resort()
        with django_capture_on_commit_callbacks(execute=True):
            request_resort_weather(resort, resort_own_points(resort))
        first = Location.objects.get(pk=resort.location.pk).weather_requested_at

        with django_capture_on_commit_callbacks(execute=True):
            stamped = request_resort_weather(resort, resort_own_points(resort))

        assert stamped == 0
        assert enqueued.call_count == 1
        assert Location.objects.get(pk=resort.location.pk).weather_requested_at == first

    def test_a_base_link_apart_from_the_pin_is_requested_too(
        self, enqueued: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The page shows its Base link, so that point is the resort's own weather."""
        resort = _listed_resort()
        base = LocationFactory.create(latitude=45.93, longitude=6.88)
        ResortLocationFactory.create(
            resort=resort, location=base, role=ResortLocation.ROLE.BASE
        )

        points = resort_own_points(resort)
        with django_capture_on_commit_callbacks(execute=True):
            stamped = request_resort_weather(resort, points)

        assert [p.pk for p in points] == [base.pk, resort.location.pk]
        assert stamped == 2
        assert sorted(c.args[0] for c in enqueued.call_args_list) == sorted(
            [base.pk, resort.location.pk]
        )
        assert set(Location.objects.fetched()) >= {base, resort.location}

    def test_a_curated_resort_is_left_alone(self, enqueued: Any) -> None:
        """A curated resort fetches its own already."""
        resort = ResortFactory.create(curated=True, latitude=46.0, longitude=7.7)

        assert request_resort_weather(resort, [resort.location]) == 0
        assert resort.location is not None
        resort.location.refresh_from_db()
        assert resort.location.weather_requested_at is None
        enqueued.assert_not_called()

    def test_a_retired_resort_is_left_alone(self, enqueued: Any) -> None:
        """A retired resort is on no surface."""
        resort = ResortFactory.create(
            curated=False, retired=True, latitude=46.0, longitude=7.7
        )

        assert request_resort_weather(resort, [resort.location]) == 0
        enqueued.assert_not_called()

    def test_none_and_repeated_points_are_ignored(
        self, enqueued: Any, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A missing Base and a pin given twice stamp one row."""
        resort = _listed_resort()

        with django_capture_on_commit_callbacks(execute=True):
            stamped = request_resort_weather(
                resort, [None, resort.location, resort.location]
            )

        assert stamped == 1
        enqueued.assert_called_once()


def _forecast(start: datetime.date, count: int = 2) -> mock.Mock:
    """Return a mock Open-Meteo response holding ``count`` days from ``start``."""
    days = [start + datetime.timedelta(days=offset) for offset in range(count)]
    response = mock.Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "daily": {
            "time": [d.isoformat() for d in days],
            "weather_code": [3] * count,
            "sunrise": [f"{d.isoformat()}T06:30+02:00" for d in days],
            "sunset": [f"{d.isoformat()}T18:45+02:00" for d in days],
            "temperature_2m_max": [4.5] * count,
            "temperature_2m_min": [-2.0] * count,
        }
    }
    return response


def _requested_pin() -> Location:
    """Return a listed resort's pin, already stamped as requested."""
    resort = _listed_resort()
    pin: Location | None = resort.location
    assert pin is not None
    Location.objects.filter(pk=pin.pk).update(weather_requested_at=timezone.now())
    return pin


@pytest.mark.django_db
class TestFetchRequestedWeatherTask:
    """Mirror, fetch the one station like fetch_weather, mark the feed stale."""

    def test_writes_the_station_and_the_point_and_marks_the_feed(self) -> None:
        """The service's rows and this host's copy are written; the feed is marked."""
        pin = _requested_pin()
        key = weather_feed_stale_key(timezone.localdate())
        cache.delete(key)

        with mock.patch(
            "requests.get", return_value=_forecast(timezone.localdate())
        ) as get:
            counts = fetch_requested_weather_task.call(pin.pk)

        assert get.call_count == 1
        assert counts == {"created": 2, "updated": 0}
        pin.refresh_from_db()
        assert pin.source_uuid is not None
        station = SourceLocation.objects.get(uuid=pin.source_uuid)
        assert station.fetched is True
        assert SourceWeather.objects.filter(location=station).count() == 2
        assert Weather.objects.filter(location=pin).count() == 2
        assert cache.get(key) is True

    def test_the_next_feed_request_carries_the_new_symbol(self, client: Client) -> None:
        """A row stored before the fetch is rebuilt once, on the next request."""
        pin = _requested_pin()
        today = timezone.localdate()
        cache.delete(weather_feed_stale_key(today))
        url = reverse("api:weather_geojson")

        def days() -> dict[str, Any]:
            """Return the pin's days in the feed."""
            [feature] = client.get(url).json()["features"]
            found: dict[str, Any] = feature["properties"]["days"]
            return found

        assert days() == {}
        with mock.patch("requests.get", return_value=_forecast(today)):
            fetch_requested_weather_task.call(pin.pk)
        assert today.isoformat() in days()
        assert cache.get(weather_feed_stale_key(today)) is None

    def test_an_open_breaker_asks_nothing(self) -> None:
        """Opening resorts never bypasses the shared Open-Meteo breaker."""
        pin = _requested_pin()
        back_off(OPEN_METEO, 60)

        with mock.patch("requests.get") as get:
            assert fetch_requested_weather_task.call(pin.pk) is None

        assert get.call_count == 0
        assert not Weather.objects.filter(location=pin).exists()

    def test_a_429_opens_the_breaker(self) -> None:
        """A throttled fetch fails the task and stops the scheduled ones too."""
        pin = _requested_pin()
        refused = requests.HTTPError("429", response=mock.Mock(status_code=429))

        with (
            mock.patch("requests.get", side_effect=refused),
            pytest.raises(OpenMeteoThrottled),
        ):
            fetch_requested_weather_task.call(pin.pk)

        assert backing_off(OPEN_METEO)

    def test_runs_at_bulk_priority_and_is_paced(self) -> None:
        """It queues behind interactive work and counts as an outside call."""
        assert fetch_requested_weather_task.priority == BULK_TASK_PRIORITY
        assert is_outside(fetch_requested_weather_task)


def test_the_stale_key_names_the_day() -> None:
    """One key per day."""
    assert weather_feed_stale_key(datetime.date(2026, 12, 6)) == (
        "weather-geojson:stale:2026-12-06"
    )
