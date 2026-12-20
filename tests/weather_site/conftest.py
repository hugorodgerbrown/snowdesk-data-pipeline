"""
tests/weather_site/conftest.py — a weather grid run to tell (SNOW-1655, SNOW-1690).

``build_run`` writes a small run: grid points in two countries, seven days
of records, and the storms the detector would have found, so the page and
its services have something real-shaped to read.

``copy_hours_through_feed`` replays every ``GridHourly`` row through the
``grid-hourly`` data feed (SNOW-1702), as staging's pull does: serialised,
deleted, then applied, so a payload built before and after can be compared.

``band_regions`` lays three avalanche regions side by side, one per
climate band, each a strip of longitude: a point's band comes from the
region holding it, as in a real run. ``build_run`` places its points in
the strip of the band it is asked for (``band``), or outside every region
(``OUTSIDE``).
"""

from __future__ import annotations

import datetime as dt
import itertools
from collections.abc import Callable, Sequence
from typing import Any

import pytest
from django.core.cache import cache

from apps.data_feed.feeds import serialise_grid_hourly
from apps.data_feed.services.reference import CREATED
from apps.data_feed.services.storm_grid import apply_grid_hourly, grid_point_index
from apps.regions.models import MicroRegion
from apps.weather.models import GridHourly, GridPoint, StormCandidate
from apps.weather.services.climate_bands import INNER, NORTH, SOUTH
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    MicroRegionFactory,
    StormCandidateFactory,
)

RUN = dt.date(2026, 12, 10)

BuildRun = Callable[..., list[GridPoint]]

# Somewhere in no avalanche region.
OUTSIDE = "outside"

# Each band's strip of longitude starts here; points sit 0.2° into it. The
# strips stay clear of the 8–9° E squares the page tests draw regions with.
STRIP_WEST: dict[str, float] = {NORTH: 6.8, INNER: 10.0, SOUTH: 11.0, OUTSIDE: 13.0}

# Each band's region, by a code band_for places in it.
BAND_REGION_IDS: dict[str, str] = {
    NORTH: "CH-1201",
    INNER: "CH-4201",
    SOUTH: "CH-6201",
}

# Spreads points along a strip, so no two builds' points collide.
_NUDGE = itertools.count()


def strip(west: float) -> dict[str, object]:
    """Return a GeoJSON polygon 0.6° wide from ``west``, 45–48.5° N."""
    east = west + 0.6
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, 45.0], [east, 45.0], [east, 48.5], [west, 48.5], [west, 45.0]]
        ],
    }


@pytest.fixture
def band_regions(db: None) -> dict[str, MicroRegion]:
    """Return one avalanche region per climate band, side by side."""
    return {
        band: MicroRegionFactory.create(
            region_id=region_id, boundary=strip(STRIP_WEST[band])
        )
        for band, region_id in BAND_REGION_IDS.items()
    }


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """Start each test with no cached story (SNOW-1661)."""
    cache.clear()


@pytest.fixture
def build_run(band_regions: dict[str, MicroRegion]) -> BuildRun:
    """Return a builder for one run's grid records.

    The builder takes ``snow``: per day offset (0-6), the snowfall at each
    point; plus optional per-day ``freezing``, ``temperature``, ``gust``,
    ``rain``, ``temperature_max`` and ``freezing_max`` (one value for every
    point; SNOW-1664 the last two), per-day 700 hPa ``wind`` as
    ``(direction, speed)``, ``country``, ``band`` (the Northern Alps by
    default, or ``OUTSIDE``; SNOW-1690) and ``run``.
    """

    def build(
        snow: dict[int, Sequence[float | None]],
        *,
        country: str = "CH",
        band: str = NORTH,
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
                country=country,
                latitude=46.5 + n * 0.05,
                longitude=round(STRIP_WEST[band] + 0.2 + next(_NUDGE) * 0.0001, 4),
                elevation_m=2250.0,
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


def copy_hours_through_feed() -> None:
    """Replace every ``GridHourly`` row with its copy through the feed (SNOW-1702).

    Each row is serialised as production serves it, every row is deleted,
    and each item is applied as staging's ``pull_reference_data`` applies
    it. The cache is cleared too, so no payload built before is read back.
    """
    items = [
        serialise_grid_hourly(row)
        for row in GridHourly.objects.select_related("grid_point")
    ]
    GridHourly.objects.all().delete()
    cache.clear()
    index = grid_point_index()
    for item in items:
        assert apply_grid_hourly(item, commit=True, index=index) == CREATED


def dot_features(compact: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the GeoJSON features ``storm_map.js``'s ``expandDots`` builds.

    ``map_layers.dots`` sends a compact shape since SNOW-1711; the tests
    read it the way the page does: one Point per row, day by day.
    """
    points = compact["points"]
    return [
        {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": points[i]},
            "properties": {"day": day, "band": band, "cm": cm, "rain": bool(rain)},
        }
        for day, rows in compact["days"].items()
        for i, cm, band, rain in rows
    ]
