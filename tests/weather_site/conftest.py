"""
tests/weather_site/conftest.py — a storm grid run to tell (SNOW-1655).

``build_run`` writes a small run: grid points in two countries, seven days
of records, and the storms the detector would have found, so the page and
its services have something real-shaped to read.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable, Sequence

import pytest
from django.core.cache import cache

from apps.weather.models import GridPoint, StormCandidate
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    StormCandidateFactory,
)

RUN = dt.date(2026, 12, 10)

BuildRun = Callable[..., list[GridPoint]]


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """Start each test with no cached story (SNOW-1661)."""
    cache.clear()


@pytest.fixture
def build_run() -> BuildRun:
    """Return a builder for one run's grid records.

    The builder takes ``snow``: per day offset (0-6), the snowfall at each
    point; plus optional per-day ``freezing``, ``temperature``, ``gust``,
    ``rain``, ``temperature_max`` and ``freezing_max`` (one value for every
    point; SNOW-1664 the last two), per-day 700 hPa ``wind`` as
    ``(direction, speed)``, ``country`` and ``run``.
    """

    def build(
        snow: dict[int, Sequence[float | None]],
        *,
        country: str = "CH",
        run: dt.date = RUN,
        freezing: dict[int, float | None] | None = None,
        temperature: dict[int, float | None] | None = None,
        gust: dict[int, float | None] | None = None,
        rain: dict[int, float] | None = None,
        wind: dict[int, tuple[float, float]] | None = None,
        temperature_max: dict[int, float | None] | None = None,
        freezing_max: dict[int, float | None] | None = None,
        points: list[GridPoint] | None = None,
    ) -> list[GridPoint]:
        width = max(len(values) for values in snow.values())
        grid = points or [
            GridPointFactory.create(
                country=country, latitude=46.5 + n * 0.05, elevation_m=2250.0
            )
            for n in range(width)
        ]
        for offset, values in snow.items():
            direction, speed = (wind or {}).get(offset, (None, None))
            for point, cm in zip(grid, values, strict=False):
                ForecastRecordFactory.create(
                    location=None,
                    grid_point=point,
                    forecast_on=run,
                    observed_on=run + dt.timedelta(days=offset),
                    snowfall_cm=cm,
                    freezing_level_min_m=(freezing or {}).get(offset, 1800.0),
                    temperature_min_c=(temperature or {}).get(offset, -6.0),
                    gust_max_kmh=(gust or {}).get(offset, 40.0),
                    rain_mm=(rain or {}).get(offset, 0.0),
                    temperature_max_c=(temperature_max or {}).get(offset, -1.0),
                    freezing_level_max_m=(freezing_max or {}).get(offset, 2000.0),
                    wind_direction_700_deg=direction,
                    wind_speed_700_kmh=speed,
                )
        return grid

    return build


def storm(**kwargs: object) -> StormCandidate:
    """Return a saved storm candidate for the run, Friday to Saturday by default."""
    values: dict[str, object] = {
        "forecast_on": RUN,
        "first_day": RUN + dt.timedelta(days=1),
        "last_day": RUN + dt.timedelta(days=2),
    }
    values.update(kwargs)
    return StormCandidateFactory.create(**values)
