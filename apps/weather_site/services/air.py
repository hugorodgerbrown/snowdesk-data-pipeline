"""
apps/weather_site/services/air.py — the weather map's air-change wash (SNOW-1708).

Under the weather page's map, a "Warmer or colder air" switch draws a light
red or blue wash where the air at about 1,500 m (850 hPa) is warmer or
colder than at the same hour the day before. Its script
(``static/js/storm_air.js``) fetches one JSON payload the first time the
switch is on, built here from each grid point's ``GridHourly`` row:

* ``times`` — the timeline's axis (``hours.time_axis``), as ISO-8601 UTC;
* ``points`` — ``[lon, lat]`` of each point that holds the run's hours, in
  the order and rounding of ``hours.json``'s ``points``;
* ``change`` — per point, the 850 hPa temperature at each axis hour less
  the same point's 24 hours before, smoothed ``AIR_SMOOTHING`` times over
  its neighbours, in integer tenths of °C. ``null`` where either hour is
  missing: a missing change is not "no change";
* ``start_c`` and ``full_c`` — where the wash starts and where it is full,
  so the page and this module share one rule.

**Why 24 hours.** The front study (SNOW-1675) found that a 6-hour change
mostly follows the day/night cycle. The same hour yesterday has the same
sun, so what is left is a change of air mass. The first day compares with
the day before the run, which the grid fetches since SNOW-1708
(``open_meteo.GRID_PAST_DAYS``); a row stored before that has no such
hours, and its first day's changes are null.

**Only a covered run.** Served under the same rule as ``hours.json``
(``hours._coverage``), and cached on the run, its row count and its newest
change, under its own ``CACHE_VERSION``.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.core.cache import cache

from apps.weather.models import GridHourly
from apps.weather.services.front_detection import smooth
from apps.weather.services.storm_detection import grid_adjacency, load_grid
from apps.weather_site.services.hours import _aligned_or_none, _coverage, time_axis
from apps.weather_site.services.json_body import JsonBody, cached_body
from apps.weather_site.services.map_layers import COORD_DECIMALS

logger = logging.getLogger(__name__)

# The change, in °C, at which the wash starts; a smaller one draws nothing.
AIR_START_C = 3.0

# The change, in °C, at which the wash is at full strength.
AIR_FULL_C = 6.0

# How far back each hour is compared: the same hour the day before.
AIR_STEP_HOURS = 24

# Passes of neighbour averaging, so one point's spike does not paint a blob.
AIR_SMOOTHING = 1

# How long a payload is kept. The key changes whenever the run's hours do.
AIR_CACHE_SECONDS = 60 * 60 * 24

# Bumped whenever the payload's shape changes, so an old one is never read.
CACHE_VERSION = "weather-air:v1"


def tenths(value: float | None) -> int | None:
    """Return a change in integer tenths of a degree, or None.

    Args:
        value: The change, in °C.

    Returns:
        ``round(value * 10)``; ``+ 0`` keeps a rounded -0 out of the JSON.

    """
    if value is None:
        return None
    return round(value * 10) + 0


def changes(temperatures: list[float | None], step: int) -> list[float | None]:
    """Return each hour's change from ``step`` hours before.

    Args:
        temperatures: A point's temperatures on the long axis: ``step``
            hours before the run, then the run's axis.
        step: How many hours back to compare.

    Returns:
        One change or None per run axis hour: None where either hour is
        missing.

    """
    out: list[float | None] = []
    for index in range(step, len(temperatures)):
        now = temperatures[index]
        before = temperatures[index - step]
        out.append(None if now is None or before is None else now - before)
    return out


def build_payload(run: dt.date) -> dict[str, Any]:
    """Build the run's air-change payload from its ``GridHourly`` rows.

    Reads only each row's point, coordinates, times and 850 hPa temperature.

    Args:
        run: The run's UTC day.

    Returns:
        ``{"run", "times", "points", "change", "start_c", "full_c"}``,
        points in grid-point order and ``change`` aligned to them.

    """
    axis_times = time_axis(run)
    step = dt.timedelta(hours=AIR_STEP_HOURS)
    long_times = [
        axis_times[0] - step + dt.timedelta(hours=n) for n in range(AIR_STEP_HOURS)
    ] + axis_times
    long_axis = {when: index for index, when in enumerate(long_times)}
    rows = (
        GridHourly.objects.filter(forecast_on=run)
        .order_by("grid_point_id")
        .values_list(
            "grid_point_id",
            "grid_point__longitude",
            "grid_point__latitude",
            "hours__time",
            "hours__temperature_850hpa",
        )
    )
    pks: list[int] = []
    points: list[list[float]] = []
    raw: list[list[float | None]] = []
    for pk, lon, lat, times, temperature in rows:
        # The same points as hours.json: a row with no time list is left out.
        if not isinstance(times, list):
            continue
        pks.append(pk)
        points.append([round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)])
        raw.append(
            changes(_aligned_or_none(times, temperature, long_axis), AIR_STEP_HOURS)
        )
    smoothed: list[list[float | None]] = [[None] * len(axis_times) for _ in pks]
    if pks:
        adjacency = grid_adjacency(load_grid())
        for hour in range(len(axis_times)):
            known: dict[int, float] = {}
            for pk, values in zip(pks, raw, strict=True):
                value = values[hour]
                if value is not None:
                    known[pk] = value
            hour_values = smooth(known, adjacency, AIR_SMOOTHING)
            for at, pk in enumerate(pks):
                smoothed[at][hour] = hour_values.get(pk)
    return {
        "run": run.isoformat(),
        "times": [when.isoformat() for when in axis_times],
        "points": points,
        "change": [[tenths(value) for value in values] for values in smoothed],
        "start_c": AIR_START_C,
        "full_c": AIR_FULL_C,
    }


def cache_key(run: dt.date) -> str | None:
    """Return the cache key of the run's air payload, or None.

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


def air_payload(run: dt.date) -> dict[str, Any] | None:
    """Return the run's hour-by-hour air change for the wash, or None.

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
    cache.set(key, payload, AIR_CACHE_SECONDS)
    logger.debug("Built weather air for run %s", run)
    return payload


def air_body(run: dt.date) -> JsonBody | None:
    """Return the run's air payload encoded for ``air.json``, or None.

    Args:
        run: The run's UTC day.

    Returns:
        The gzipped JSON and its ETag, encoded once per key (SNOW-1711);
        None when the run is not covered.

    """
    key = cache_key(run)
    if key is None:
        return None
    return cached_body(key, lambda: air_payload(run), AIR_CACHE_SECONDS)
