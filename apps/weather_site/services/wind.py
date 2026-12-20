"""
apps/weather_site/services/wind.py — the weather map's moving wind (SNOW-1695).

Under the weather page's map, a Wind switch draws particles flowing with
the 3,000 m (700 hPa) wind at the timeline's hour. Its script
(``static/js/storm_wind.js``) fetches one JSON payload the first time the
switch is turned on, built here from each grid point's ``GridHourly`` row,
so ``hours.json`` keeps its size:

* ``times`` — the timeline's axis (``hours.time_axis``), as ISO-8601 UTC;
* ``points`` — ``[lon, lat]`` of each point that holds the run's hours, in
  the order and rounding of ``hours.json``'s ``points``. A point whose row
  is from another run is left out;
* ``u`` and ``v`` — per point, the wind's east and north components at
  each axis hour, in integer km/h. ``wind_direction_700hpa`` is where the
  wind blows FROM (meteorological), so the vector points the other way:
  ``u = -speed·sin(dir)``, ``v = -speed·cos(dir)``. An hour the row lacks,
  or holds no speed or direction for, is ``null``, never 0: missing wind
  is not calm, and the page moves no particles there.

Hours are placed on the axis by their UTC time, as ``hours._aligned`` does.

**Only a covered run.** Served under the same rule as ``hours.json``
(``hours._coverage``): None when fewer than ``COMPLETE_SHARE`` of the grid's
points hold the run's hours. Coverage counts rows, not usable wind, so a
covered run can still have hours with no wind anywhere; the page draws
nothing for those.

The payload is cached on the run, its row count and its newest change, as
``hours_payload`` is, under its own ``CACHE_VERSION``.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from typing import Any

from django.core.cache import cache

from apps.weather.models import GridHourly
from apps.weather_site.services.hours import _aligned_or_none, _coverage, time_axis
from apps.weather_site.services.json_body import JsonBody, cached_body
from apps.weather_site.services.map_layers import COORD_DECIMALS

logger = logging.getLogger(__name__)

# How long a payload is kept. The key changes whenever the run's hours do,
# so this only bounds how long an unread entry lingers.
WIND_CACHE_SECONDS = 60 * 60 * 24

# Bumped whenever the payload's shape changes, so an old one is never read.
CACHE_VERSION = "weather-wind:v1"


def components(
    speed: float | None, direction: float | None
) -> tuple[int | None, int | None]:
    """Return a wind's east and north components, in integer km/h.

    Args:
        speed: The wind's speed, in km/h.
        direction: Where it blows from, in degrees clockwise from north.

    Returns:
        ``(u, v)``, the way the air moves: a north wind (from 0°) gives
        ``(0, -speed)``. ``(None, None)`` when either input is missing.

    """
    if speed is None or direction is None:
        return None, None
    radians = math.radians(direction)
    # ``+ 0`` turns a rounded -0 into 0, so the JSON never says "-0".
    return (
        round(-speed * math.sin(radians)) + 0,
        round(-speed * math.cos(radians)) + 0,
    )


def build_payload(run: dt.date) -> dict[str, Any]:
    """Build the run's wind payload from its ``GridHourly`` rows.

    Reads only each row's point, coordinates, times and 700 hPa wind.

    Args:
        run: The run's UTC day.

    Returns:
        ``{"run", "times", "points", "u", "v"}``, points in grid-point
        order; ``u`` and ``v`` aligned to ``points``, one value or None per
        axis hour.

    """
    axis_times = time_axis(run)
    axis = {when: index for index, when in enumerate(axis_times)}
    rows = (
        GridHourly.objects.filter(forecast_on=run)
        .order_by("grid_point_id")
        .values_list(
            "grid_point__longitude",
            "grid_point__latitude",
            "hours__time",
            "hours__wind_speed_700hpa",
            "hours__wind_direction_700hpa",
        )
    )
    points: list[list[float]] = []
    east: list[list[int | None]] = []
    north: list[list[int | None]] = []
    for lon, lat, times, speed, direction in rows:
        # The same points as hours.json: a row with no time list is left out.
        if not isinstance(times, list):
            continue
        speeds = _aligned_or_none(times, speed, axis)
        directions = _aligned_or_none(times, direction, axis)
        pairs = [components(s, d) for s, d in zip(speeds, directions, strict=True)]
        points.append([round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)])
        east.append([u for u, _ in pairs])
        north.append([v for _, v in pairs])
    return {
        "run": run.isoformat(),
        "times": [when.isoformat() for when in axis_times],
        "points": points,
        "u": east,
        "v": north,
    }


def cache_key(run: dt.date) -> str | None:
    """Return the cache key of the run's wind payload, or None.

    The key holds the run, its ``GridHourly`` row count and newest change,
    so a fetch that rewrites a point's hours changes it (SNOW-1711 split it
    out, so ``warm_weather_caches`` can tell a hit from a miss).

    Args:
        run: The run's UTC day.

    Returns:
        The key; None when fewer than ``COMPLETE_SHARE`` of the grid's
        points hold this run's hours.

    """
    covered = _coverage(run)
    if covered is None:
        return None
    count, latest = covered
    return ":".join(
        (
            CACHE_VERSION,
            run.isoformat(),
            str(count),
            latest.isoformat() if latest else "none",
        )
    )


def wind_payload(run: dt.date) -> dict[str, Any] | None:
    """Return the run's hour-by-hour 700 hPa wind for the Wind switch, or None.

    Args:
        run: The run's UTC day.

    Returns:
        The payload (see ``build_payload``), from the cache when the run's
        hours have not changed; None when fewer than ``COMPLETE_SHARE`` of
        the grid's points hold this run's hours.

    """
    key = cache_key(run)
    if key is None:
        return None
    hit = cache.get(key)
    if isinstance(hit, dict):
        return hit
    payload = build_payload(run)
    cache.set(key, payload, WIND_CACHE_SECONDS)
    logger.debug("Built weather wind for run %s", run)
    return payload


def wind_body(run: dt.date) -> JsonBody | None:
    """Return the run's wind payload encoded for ``wind.json``, or None.

    Args:
        run: The run's UTC day.

    Returns:
        The gzipped JSON and its ETag, encoded once per key (SNOW-1711);
        None when the run is not covered.

    """
    key = cache_key(run)
    if key is None:
        return None
    return cached_body(key, lambda: wind_payload(run), WIND_CACHE_SECONDS)
