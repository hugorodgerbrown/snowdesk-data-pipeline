"""
tests/weather/conftest.py — fixtures shared by the weather tests.

The weather commands enqueue one task per station (SNOW-1399), each taking
its turn on the shared ``open-meteo`` slot and opening its breaker on a
429. Both marks live in the cache, which outlives a test, so they are
cleared around every test here; and the commands' default pace is zeroed,
so a test that runs tasks inline measures the command, not ``time.sleep``.

``storm_grid_slope`` shrinks the storm grid's box to four rows of four
squares and answers every elevation request with a slope, for the tests of
``generate_storm_grid``, its row task and ``storm_grid``.
"""

from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.core.cache import cache

from apps.core.command_tasks import _SLOT_KEY, clear_back_off
from apps.locations.services.elevation import OPEN_METEO
from apps.weather.services import storm_grid

OPEN_METEO_GET = "apps.ingest.sources.open_meteo.requests.get"


def slope_height(latitude: float) -> float:
    """Return the mocked terrain height: 1,000 m at 46 N, rising 80 m a km."""
    return 1000.0 + (latitude - 46.0) * 8000.0


def _slope_elevations(*args: Any, **kwargs: Any) -> mock.Mock:
    """Answer an elevation request with the slope's height at each latitude."""
    latitudes = [float(lat) for lat in kwargs["params"]["latitude"].split(",")]
    response = mock.Mock()
    response.json.return_value = {"elevation": [slope_height(lat) for lat in latitudes]}
    response.raise_for_status.return_value = None
    return response


@pytest.fixture
def storm_grid_slope(monkeypatch: pytest.MonkeyPatch) -> Iterator[mock.Mock]:
    """Shrink the grid to four rows of four squares around 46.2 N, 7.3 E.

    Height rises with latitude, so row 0 sits below the default band, rows
    1 and 2 reach it and row 3 is above it. Yields the patched ``get``.
    """
    monkeypatch.setattr(storm_grid, "SOUTH", 46.0)
    monkeypatch.setattr(storm_grid, "NORTH", 46.35)
    monkeypatch.setattr(storm_grid, "WEST", 7.0)
    monkeypatch.setattr(storm_grid, "EAST", 7.5)
    with mock.patch(OPEN_METEO_GET, side_effect=_slope_elevations) as get:
        yield get


def _clear() -> None:
    """Close the Open-Meteo breaker and forget its next slot."""
    clear_back_off(OPEN_METEO)
    cache.delete(_SLOT_KEY.format(OPEN_METEO))


@pytest.fixture(autouse=True)
def _fresh_open_meteo(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Start each test with Open-Meteo unthrottled and the pace at zero."""
    monkeypatch.setattr(
        "apps.weather.management.commands.fetch_weather.DEFAULT_DELAY_S", 0.0
    )
    monkeypatch.setattr("apps.weather.services.backfill.INTER_LOCATION_DELAY", 0.0)
    # SNOW-1641: the storm grid's two commands pace on the same slot.
    monkeypatch.setattr(
        "apps.weather.management.commands.fetch_storm_grid.DEFAULT_DELAY_S", 0.0
    )
    monkeypatch.setattr(
        "apps.weather.management.commands.generate_storm_grid.DEFAULT_DELAY_S", 0.0
    )
    _clear()
    yield
    _clear()
