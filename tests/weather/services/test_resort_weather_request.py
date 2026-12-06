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
from django.core.cache import cache
from django.utils import timezone

from apps.locations.models import Location, ResortLocation
from apps.public.bulletin_panels import resort_own_points
from apps.weather.services import resort_weather_request
from apps.weather.services.resort_weather_request import (
    fetch_requested_weather_task,
    request_resort_weather,
    weather_feed_cache_key,
)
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


@pytest.mark.django_db
class TestFetchRequestedWeatherTask:
    """The task fetches the point, then drops today's feed memo."""

    def test_primes_the_point_and_clears_the_feed_memo(self) -> None:
        """The map feed shows the new point at once, not after its memo."""
        key = weather_feed_cache_key(timezone.localdate())
        cache.set(key, ({"stale": True}, None))

        with mock.patch.object(resort_weather_request, "prime_location") as prime:
            fetch_requested_weather_task.call(42)

        prime.assert_called_once_with(42)
        assert cache.get(key) is None


def test_the_feed_cache_key_names_the_day() -> None:
    """One key per day, versioned."""
    assert weather_feed_cache_key(datetime.date(2026, 12, 6)) == (
        "weather-geojson:v4:2026-12-06"
    )
