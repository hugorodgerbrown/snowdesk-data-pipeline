"""
apps/weather_site/services/hours.py — the weather map's hour-by-hour snow (SNOW-1693).

The weather page's timeline plays the forecast week hour by hour. Its script
(``static/js/storm_timeline.js``) fetches one JSON payload the first time it
is used, built here from each grid point's ``GridHourly`` row (SNOW-1691):

* ``times`` — one shared axis, every hour of the run's ``DAYS`` days from
  the run day's 00:00 UTC, as ISO-8601 UTC;
* ``points`` — ``[lon, lat]`` of each point that holds the run's hours,
  rounded as the map's dots are. A point whose row is from another run is
  left out, not drawn dry;
* ``snow`` — per point, its rolling 24-hour snowfall at each hour of the
  axis, in integer hundredths of a cm: the hour and the 23 before it. On
  the run's first day no earlier hour is stored, so the window starts at
  00:00 and the page says "since 00:00 UTC". An hour the row lacks counts
  as 0;
* ``warming`` — per point, the change in its 850 hPa temperature (air at
  about 1,500 m) over the ``FRONT_STEP_HOURS`` ending at each hour of the
  axis, smoothed over its neighbours as the front detector smooths it
  (SNOW-1696), in integer tenths of a °C. The page washes the map red
  where it warms and blue where it cools. 0 where either end is missing
  and for the first ``FRONT_STEP_HOURS`` hours, which have no earlier one;
* ``delta_tenths`` — ``FRONT_DELTA_C`` in tenths of a °C, so the page
  scales the wash by the detector's own threshold;
* ``rain`` — per point, one ``"0"``/``"1"`` character per axis hour: whether
  the same rolling 24-hour window as ``snow`` counts as rain at the point's
  own elevation (SNOW-1697), by ``story.rains``, the day's own rule. The
  page rings a raining dot.

**Rain is the day's rule over the snow's window.** Each hour's rain is its
precipitation less its snow's water (``forecast_record.hour_rain_mm``); a
window's rain and lowest freezing level come from
``forecast_record.window_rain``, as a day's record's do, so the 23:00
verdict is the day's ``Story.rain`` at every point with hours. A missing
precipitation hour adds nothing, a missing freezing level is left out of
the minimum, and a window with no freezing level at all is not rain. A low
reading drops out of the window 24 hours later, across midnight too.

**The wash is the detector's own change.** Each hour's values come from
``front_detection.temperature_changes`` and ``front_detection.smooth`` at
``FRONT_SMOOTHING`` passes, over the neighbours ``find_fronts`` uses
(``storm_detection.grid_adjacency`` of the whole grid, by grid point id).
Every axis hour is computed, not only the snapshot times, so the wash
moves hour by hour between fronts. A missing temperature stays missing:
it is left out of its neighbours' means, and only the output reads 0.

**Summed, then rounded once.** Each window's raw hourly values are summed
in time order and rounded to 2 dp, as ``forecast_record.summarise_hours``
rounds a day's snowfall, so the 23:00 value is the day's ``snowfall_cm``
exactly and lands in the same ``map_layers.band_for`` band.

**Only a covered run.** ``GridHourly`` keeps each point's latest run alone,
so a run is served only while at least ``COMPLETE_SHARE`` of the grid's
points hold its hours; under that (an older run, or a run still landing)
``hours_payload`` returns None and the view answers 404, and ``is_covered``
tells the page not to show the timeline. Staging holds production's hours,
copied by ``pull_reference_data`` through the ``grid-hourly`` feed
(SNOW-1702), so it plays the same timeline for the same run.

The payload is cached on the run, its row count and its newest change, so a
fetch that rewrites a point's hours builds it afresh.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Max

from apps.weather.models import GridHourly, GridPoint
from apps.weather.services.forecast_record import hour_rain_mm, window_rain
from apps.weather.services.front_detection import (
    PointHour,
    smooth,
    snapshot_times,
    temperature_changes,
)
from apps.weather.services.storm_detection import grid_adjacency, load_grid
from apps.weather_site.services.map_layers import COORD_DECIMALS
from apps.weather_site.services.story import COMPLETE_SHARE, DAYS, rains

logger = logging.getLogger(__name__)

# How many hours a rolling window holds: the hour and the 23 before it.
WINDOW_HOURS = 24

# How long a payload is kept. The key changes whenever the run's hours do,
# so this only bounds how long an unread entry lingers.
HOURS_CACHE_SECONDS = 60 * 60 * 24

# Bumped whenever the payload's shape changes, so an old one is never read.
CACHE_VERSION = "weather-hours:v4"


def time_axis(run: dt.date) -> list[dt.datetime]:
    """Return every hour of the run's days, from its 00:00 UTC.

    Args:
        run: The run's UTC day.

    Returns:
        ``DAYS * 24`` tz-aware UTC hours, earliest first.

    """
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    return [start + dt.timedelta(hours=n) for n in range(DAYS * 24)]


def _aligned(
    times: Any, snowfall: Any, axis: dict[dt.datetime, int]
) -> list[float] | None:
    """Return a row's hourly snowfall on the axis, 0 where it has none.

    Args:
        times: The row's ``hours["time"]``.
        snowfall: The row's ``hours["snowfall"]``.
        axis: Each axis hour's index.

    Returns:
        One value per axis hour, or None when the row holds no time list.

    """
    if not isinstance(times, list):
        return None
    values = [0.0] * len(axis)
    snow = snowfall if isinstance(snowfall, list) else []
    for at, cm in zip(times, snow, strict=False):
        if not isinstance(cm, int | float) or not isinstance(at, str):
            continue
        try:
            when = dt.datetime.fromisoformat(at).astimezone(dt.UTC)
        except ValueError:
            continue
        index = axis.get(when)
        if index is not None:
            values[index] = float(cm)
    return values


def _aligned_or_none(
    times: Any, column: Any, axis: dict[dt.datetime, int]
) -> list[float | None]:
    """Return a row's hourly values on the axis, None where it has none.

    Matches hours as ``_aligned`` does, but a missing hour stays None: a
    missing temperature is not 0 °C.

    Args:
        times: The row's ``hours["time"]``.
        column: One of the row's hourly columns.
        axis: Each axis hour's index.

    Returns:
        One value or None per axis hour.

    """
    values: list[float | None] = [None] * len(axis)
    if not isinstance(times, list) or not isinstance(column, list):
        return values
    for at, value in zip(times, column, strict=False):
        if not isinstance(value, int | float) or not isinstance(at, str):
            continue
        try:
            when = dt.datetime.fromisoformat(at).astimezone(dt.UTC)
        except ValueError:
            continue
        index = axis.get(when)
        if index is not None:
            values[index] = float(value)
    return values


def warming_tenths(
    axis_times: list[dt.datetime],
    temperatures: dict[int, list[float | None]],
    order: list[int],
) -> list[list[int]]:
    """Return each point's smoothed 850 hPa change at every axis hour.

    Args:
        axis_times: The axis, earliest first.
        temperatures: ``{grid point id: its 850 hPa temperature per axis
            hour, None where missing}``.
        order: The grid point ids in the payload's ``points`` order.

    Returns:
        One list per id in ``order``: the change over ``FRONT_STEP_HOURS``
        ending at each axis hour, smoothed ``FRONT_SMOOTHING`` times over
        the grid's neighbours, in integer tenths of a °C; 0 where it has
        none.

    """
    step = settings.FRONT_STEP_HOURS
    passes = settings.FRONT_SMOOTHING
    adjacency = grid_adjacency(load_grid())
    by_time = {
        at: {
            pk: PointHour(
                temperature_850_c=series[index],
                wind_direction_700_deg=None,
                wind_speed_700_kmh=None,
            )
            for pk, series in temperatures.items()
            if series[index] is not None
        }
        for index, at in enumerate(axis_times)
    }
    found = [[0] * len(axis_times) for _ in order]
    for index in range(step, len(axis_times)):
        changes = temperature_changes(by_time, axis_times[index], step)
        if not changes:
            continue
        smoothed = smooth(changes, adjacency, passes)
        for row, pk in enumerate(order):
            value = smoothed.get(pk)
            if value is not None:
                found[row][index] = round(value * 10)
    return found


def rolling_hundredths(values: list[float]) -> list[int]:
    """Return each hour's snowfall over the window ending there, in hundredths.

    Each window is summed afresh, in time order, then rounded once to 2 dp,
    as ``summarise_hours`` rounds a day, so a window that is one UTC day
    equals that day's ``snowfall_cm``.

    Args:
        values: One hourly snowfall per axis hour, in cm, from the run's
            00:00 UTC.

    Returns:
        One integer per hour: the hundredths of a cm over the hour and the
        ``WINDOW_HOURS - 1`` before it, or since the axis's first hour.

    """
    found = []
    for index in range(len(values)):
        start = max(0, index - WINDOW_HOURS + 1)
        total = round(sum(values[start : index + 1]), 2)
        found.append(round(total * 100))
    return found


def rolling_rain(
    precipitation: list[float | None],
    snowfall: list[float],
    freezing: list[float | None],
    elevation_m: float,
) -> str:
    """Return whether each hour's window counts as rain at a point (SNOW-1697).

    The window is ``rolling_hundredths``'s: the hour and the
    ``WINDOW_HOURS - 1`` before it, or since the axis's first hour. Its rain
    and lowest freezing level are ``window_rain``'s, and the verdict
    ``story.rains``', so a window that is one UTC day agrees with the day.

    Args:
        precipitation: The point's precipitation per axis hour, in mm,
            None where missing.
        snowfall: Its snowfall per axis hour, in cm, 0 where missing.
        freezing: Its freezing level per axis hour, in metres, None where
            missing.
        elevation_m: The point's own elevation.

    Returns:
        One character per axis hour: ``"1"`` where the window rains,
        ``"0"`` where it does not or cannot be judged.

    """
    rain = [
        hour_rain_mm(mm, cm) for mm, cm in zip(precipitation, snowfall, strict=True)
    ]
    found = []
    for index in range(len(rain)):
        start = max(0, index - WINDOW_HOURS + 1)
        rain_mm, level = window_rain(
            rain[start : index + 1], freezing[start : index + 1]
        )
        found.append("1" if rains(rain_mm, level, elevation_m) else "0")
    return "".join(found)


def _coverage(run: dt.date) -> tuple[int, dt.datetime | None] | None:
    """Return the run's row count and newest change, or None under the bar.

    Args:
        run: The run's UTC day.

    Returns:
        ``(rows, newest updated_at)`` when at least ``COMPLETE_SHARE`` of
        the grid's points hold the run's hours; otherwise None.

    """
    grid = GridPoint.objects.count()
    if not grid:
        return None
    rows = GridHourly.objects.filter(forecast_on=run).aggregate(
        n=Count("id"), latest=Max("updated_at")
    )
    if rows["n"] < COMPLETE_SHARE * grid:
        return None
    return rows["n"], rows["latest"]


def is_covered(run: dt.date) -> bool:
    """Return whether enough grid points hold the run's hours to play it.

    The page shows the timeline only then (SNOW-1693's user scope), so a
    run the JSON would refuse never offers it.

    Args:
        run: The run's UTC day.

    Returns:
        True when at least ``COMPLETE_SHARE`` of the grid's points hold
        ``GridHourly`` rows of the run.

    """
    return _coverage(run) is not None


def build_payload(run: dt.date) -> dict[str, Any]:
    """Build the run's hours payload from its ``GridHourly`` rows.

    Reads only each row's point, its coordinates and elevation, and its
    times, snowfall, precipitation, freezing level and 850 hPa temperature,
    not its other variables.

    Args:
        run: The run's UTC day.

    Returns:
        ``{"run", "times", "snapshots", "points", "snow", "warming",
        "delta_tenths", "rain"}``, points in grid-point order. ``snapshots`` are
        every time the front detector ends a snapshot on
        (``front_detection.snapshot_times``), empty ones included, so the
        timeline clears a front once a later snapshot finds none.
        ``warming`` is aligned to ``points`` (see ``warming_tenths``), and
        ``delta_tenths`` is ``FRONT_DELTA_C`` in tenths of a °C. ``rain``
        is aligned to ``points`` too (see ``rolling_rain``).

    """
    axis_times = time_axis(run)
    axis = {when: index for index, when in enumerate(axis_times)}
    rows = (
        GridHourly.objects.filter(forecast_on=run)
        .order_by("grid_point_id")
        .values_list(
            "grid_point_id",
            "grid_point__longitude",
            "grid_point__latitude",
            "grid_point__elevation_m",
            "hours__time",
            "hours__snowfall",
            "hours__temperature_850hpa",
            "hours__precipitation",
            "hours__freezing_level_height",
        )
    )
    points: list[list[float]] = []
    snow: list[list[int]] = []
    order: list[int] = []
    rain: list[str] = []
    temperatures: dict[int, list[float | None]] = {}
    for (
        pk,
        lon,
        lat,
        elevation,
        times,
        snowfall,
        temperature,
        precipitation,
        freezing,
    ) in rows:
        values = _aligned(times, snowfall, axis)
        if values is None:
            continue
        points.append([round(lon, COORD_DECIMALS), round(lat, COORD_DECIMALS)])
        snow.append(rolling_hundredths(values))
        rain.append(
            rolling_rain(
                _aligned_or_none(times, precipitation, axis),
                values,
                _aligned_or_none(times, freezing, axis),
                elevation,
            )
        )
        order.append(pk)
        temperatures[pk] = _aligned_or_none(times, temperature, axis)
    return {
        "run": run.isoformat(),
        "times": [when.isoformat() for when in axis_times],
        "snapshots": [
            when.isoformat()
            for when in snapshot_times(axis_times, run, settings.FRONT_STEP_HOURS)
        ],
        "points": points,
        "snow": snow,
        "warming": warming_tenths(axis_times, temperatures, order),
        "delta_tenths": round(settings.FRONT_DELTA_C * 10),
        "rain": rain,
    }


def hours_payload(run: dt.date) -> dict[str, Any] | None:
    """Return the run's hour-by-hour snow for the timeline, or None.

    Args:
        run: The run's UTC day.

    Returns:
        The payload (see ``build_payload``), from the cache when the run's
        hours have not changed; None when fewer than ``COMPLETE_SHARE`` of
        the grid's points hold this run's hours.

    """
    covered = _coverage(run)
    if covered is None:
        return None
    count, latest = covered
    key = ":".join(
        (
            CACHE_VERSION,
            run.isoformat(),
            str(count),
            latest.isoformat() if latest else "none",
        )
    )
    hit = cache.get(key)
    if isinstance(hit, dict):
        return hit
    payload = build_payload(run)
    cache.set(key, payload, HOURS_CACHE_SECONDS)
    logger.debug("Built weather hours for run %s: %d points", run, count)
    return payload
