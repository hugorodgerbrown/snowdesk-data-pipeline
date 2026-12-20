"""
apps/weather_site/services/point.py — one weather-map dot's weather (SNOW-1709).

A tap on a dot of the weather page's map opens the point sheet
(``templates/weather_site/_point_sheet.html``), whose script
(``static/js/storm_point.js``) fetches ``point.json`` once per point. This
builds that payload from the point's ``GridPoint`` and its ``GridHourly``
row:

* ``lon``, ``lat`` — the point, rounded to ``map_layers.COORD_DECIMALS``
  as the dots are;
* ``elevation_m`` — the terrain height there;
* ``times`` — the row's own hours, as ISO-8601 UTC (``+00:00``, the way
  the timeline writes them), so the script finds an hour by its string;
* ``temperature_c`` (``temperature_2m``), ``freezing_level_m``
  (``freezing_level_height``), ``wind_kmh`` (``wind_speed_700hpa``) and
  ``wind_from_deg`` (``wind_direction_700hpa``, where the wind blows
  FROM) — each aligned to ``times``, a value or None per hour; a series
  the row does not hold is None as a whole.

The point is found by its rounded coordinates, as the dot carries them.
Only the run's own row counts (``forecast_on == run``): a point whose row
is from another run, or that has none, gets its location and elevation
with ``times`` empty and every series None. No point there: None.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from apps.weather.models import GridHourly, GridPoint
from apps.weather_site.services.map_layers import COORD_DECIMALS

logger = logging.getLogger(__name__)

# Each payload series, by the GridHourly column it is read from.
SERIES: tuple[tuple[str, str], ...] = (
    ("temperature_c", "temperature_2m"),
    ("freezing_level_m", "freezing_level_height"),
    ("wind_kmh", "wind_speed_700hpa"),
    ("wind_from_deg", "wind_direction_700hpa"),
)

# How far a stored coordinate may sit from the asked one and still round
# to it: half the last kept decimal.
_TOLERANCE = 0.5 * 10**-COORD_DECIMALS


def _point_at(lon: float, lat: float) -> GridPoint | None:
    """Return the grid point whose rounded coordinates are ``lon``, ``lat``.

    Args:
        lon: Longitude, as the dot carries it.
        lat: Latitude, as the dot carries it.

    Returns:
        The point, or None when no point rounds to those coordinates.

    """
    lon = round(lon, COORD_DECIMALS)
    lat = round(lat, COORD_DECIMALS)
    candidates = GridPoint.objects.filter(
        longitude__gte=lon - _TOLERANCE,
        longitude__lte=lon + _TOLERANCE,
        latitude__gte=lat - _TOLERANCE,
        latitude__lte=lat + _TOLERANCE,
    )
    for point in candidates:
        if (
            round(point.longitude, COORD_DECIMALS) == lon
            and round(point.latitude, COORD_DECIMALS) == lat
        ):
            return point
    return None


def _utc(value: Any) -> str | None:
    """Return an hour as ISO-8601 UTC, or None when it is not a time.

    Args:
        value: One of the row's ``hours["time"]`` entries.

    Returns:
        ``YYYY-MM-DDTHH:MM:SS+00:00``, or None.

    """
    if not isinstance(value, str):
        return None
    try:
        when = dt.datetime.fromisoformat(value)
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.UTC)
    return when.astimezone(dt.UTC).isoformat()


def _series(column: Any, count: int) -> list[float | None] | None:
    """Return one hourly column, a number or None per hour, or None.

    Args:
        column: The row's column, or None when it holds none.
        count: How many hours the row holds.

    Returns:
        ``count`` values, None where the column has no number; None when
        the row holds no such column.

    """
    if not isinstance(column, list):
        return None
    values: list[float | None] = []
    for at in range(count):
        value = column[at] if at < len(column) else None
        if isinstance(value, int | float) and not isinstance(value, bool):
            values.append(float(value))
        else:
            values.append(None)
    return values


def point_payload(run: dt.date, lon: float, lat: float) -> dict[str, Any] | None:
    """Return one grid point's weather for the run, for the point sheet.

    Args:
        run: The run's UTC day.
        lon: The dot's longitude.
        lat: The dot's latitude.

    Returns:
        ``{"lon", "lat", "elevation_m", "times", "temperature_c",
        "freezing_level_m", "wind_kmh", "wind_from_deg"}`` (see the module
        docstring); None when no grid point is at those coordinates.

    """
    point = _point_at(lon, lat)
    if point is None:
        return None
    payload: dict[str, Any] = {
        "lon": round(point.longitude, COORD_DECIMALS),
        "lat": round(point.latitude, COORD_DECIMALS),
        "elevation_m": point.elevation_m,
        "times": [],
        **{name: None for name, _ in SERIES},
    }
    row = GridHourly.objects.filter(grid_point=point, forecast_on=run).first()
    hours = row.hours if row is not None else None
    if not isinstance(hours, dict) or not isinstance(hours.get("time"), list):
        return payload
    raw_times: list[Any] = hours["time"]
    # An hour that is not a time is dropped with its values, so every
    # series stays aligned to ``times``.
    kept = [(at, _utc(value)) for at, value in enumerate(raw_times)]
    kept = [(at, when) for at, when in kept if when is not None]
    payload["times"] = [when for _, when in kept]
    for name, column in SERIES:
        values = _series(hours.get(column), len(raw_times))
        payload[name] = None if values is None else [values[at] for at, _ in kept]
    return payload
