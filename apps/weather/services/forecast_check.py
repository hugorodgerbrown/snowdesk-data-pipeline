"""
apps/weather/services/forecast_check.py — measured snow beside its forecasts.

SNOW-1782 built this inside the ops MCP server's ``forecast_check`` tool;
SNOW-1794 moved it here, because the public server's
``get_forecast_accuracy`` reads the same thing for a place's stations over
several days, and the two must read a station's forecast alike.

Where a station's forecast is read (``forecast_source``):

  * its **current** weather point (``SnowStation.location``, SNOW-1726)
    when it has one;
  * otherwise the nearest storm-grid point in its country, by
    equirectangular distance (``nearest_grid_point``), whether or not
    that point has records.

``read_forecasts`` then reads the live ``ForecastRecord`` snowfall for
those sources over any set of days and leads, in one query. A backfilled
record (SNOW-1646) is never read: only what a live run said counts as the
forecast. A missing record is absent from the result; a record with no
snowfall is None.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections.abc import Iterable
from typing import Any

from django.db.models import Q

from apps.weather.models import ForecastRecord, GridPoint, SnowStation

logger = logging.getLogger(__name__)

# The last forecast day a run holds, in days after the run.
LAST_LEAD: int = 6

# The leads a check reads, in days before the measured day: 0 is the
# on-the-day forecast, 6 the furthest a run reaches.
CHECK_LEADS: tuple[int, ...] = tuple(range(LAST_LEAD + 1))

# The Earth's mean radius, in km, for the nearest grid point.
EARTH_RADIUS_KM: float = 6371.0

# A forecast source's lookup key: ``("location" | "grid_point", owner id)``.
SourceKey = tuple[str, int]


def equirectangular_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Return the equirectangular distance between two points, in km.

    Close enough at the scale of a 10 km grid, and cheaper than haversine
    over every grid point in a country.

    Args:
        lat1: The first point's latitude, degrees.
        lon1: The first point's longitude, degrees.
        lat2: The second point's latitude, degrees.
        lon2: The second point's longitude, degrees.

    Returns:
        The distance, in km.

    """
    mean_lat = math.radians((lat1 + lat2) / 2)
    x = math.radians(lon2 - lon1) * math.cos(mean_lat)
    y = math.radians(lat2 - lat1)
    return EARTH_RADIUS_KM * math.hypot(x, y)


def nearest_grid_point(
    station: SnowStation, points: list[GridPoint]
) -> tuple[GridPoint, float] | None:
    """Return the grid point nearest a station, and how far it is.

    Args:
        station: The station.
        points: The candidate grid points.

    Returns:
        ``(point, distance_km)``, or None when there are no points.

    """
    best: tuple[GridPoint, float] | None = None
    for point in points:
        distance = equirectangular_km(
            station.latitude, station.longitude, point.latitude, point.longitude
        )
        if best is None or distance < best[1]:
            best = (point, distance)
    return best


def forecast_source(
    station: SnowStation, grid_points: list[GridPoint]
) -> tuple[SourceKey, dict[str, Any]] | None:
    """Return where a station's forecast is read, as a lookup key and its description.

    The station's current weather point when it has one, otherwise the
    nearest grid point.

    Args:
        station: The station, its ``location`` selected.
        grid_points: The grid points in the station's country.

    Returns:
        ``((kind, owner id), forecast_from)``, or None with neither a
        weather point nor a grid point.

    """
    if station.location_id is not None:
        label = station.location.name if station.location else ""
        return (
            ("location", station.location_id),
            {"kind": "location", "location_id": station.location_id, "label": label},
        )
    nearest = nearest_grid_point(station, grid_points)
    if nearest is None:
        return None
    point, distance = nearest
    return (
        ("grid_point", point.pk),
        {
            "kind": "grid_point",
            "grid_point_id": point.pk,
            "distance_km": round(distance, 1),
        },
    )


def read_forecasts(
    days: Iterable[dt.date],
    keys: Iterable[SourceKey],
    leads: Iterable[int] = CHECK_LEADS,
) -> dict[tuple[str, int, dt.date, int], float | None]:
    """Return the live forecast snowfall for each source, day and lead, in one query.

    Args:
        days: The forecast days (``observed_on``).
        keys: ``(kind, owner id)`` pairs, kind ``location`` or ``grid_point``.
        leads: The leads to read, in days before each day.

    Returns:
        ``(kind, owner id, day, lead)`` → snowfall in cm (None when the
        record carries none). A missing record is absent.

    """
    keys = list(keys)
    days = list(days)
    location_ids = {owner for kind, owner in keys if kind == "location"}
    grid_point_ids = {owner for kind, owner in keys if kind == "grid_point"}
    forecasts: dict[tuple[str, int, dt.date, int], float | None] = {}
    if not days or not keys:
        return forecasts
    records = (
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            observed_on__in=days,
            lead_days__in=list(leads),
        )
        .filter(Q(location_id__in=location_ids) | Q(grid_point_id__in=grid_point_ids))
        .only("location_id", "grid_point_id", "observed_on", "lead_days", "snowfall_cm")
    )
    for record in records:
        if record.location_id is not None:
            key = ("location", record.location_id, record.observed_on, record.lead_days)
        else:
            key = (
                "grid_point",
                record.grid_point_id or 0,
                record.observed_on,
                record.lead_days,
            )
        forecasts[key] = record.snowfall_cm
    return forecasts
