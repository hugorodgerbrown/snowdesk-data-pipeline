"""
apps/weather/services/forecast_record.py — Keep a slim record of each run (SNOW-1640).

``Weather`` keeps only the latest forecast for a day, so what the forecast
said four days before a storm is gone by the time the storm arrives. This
module keeps a few numbers from every run instead, enough to measure a
storm's lead time and persistence after the fact:

  summarise_day(row)
      Pure: one ``Weather`` row's day reduced to the record's scalars.

  record_forecast(location, applied_rows)
      Write (or refine) one ``ForecastRecord`` per day the fetch just
      applied. Called by ``fetch_station_task`` in its own transaction.

  prune_forecast_records(*, commit)
      Delete every record whose run is older than a year, across every
      location — including one no longer fetched. Called by
      ``fetch_weather --commit``.

  resort_count_points(resort_ids)
      The forecast point each resort is counted at: its Mid, else the
      resort itself (its Base link, else its pin). Hugo, 2026-12-09: "the
      base is the resort". Top is never read, which is why this is not
      ``_resort_powder_points`` (alerts read Mid → Top → Base → pin).

**Rain.** ``Weather`` has no rain figure: ``precipitation`` is rain and
snow together. Each hour's rain is its precipitation less the water its
snowfall accounts for, at the day strips' ``SNOW_CM_PER_MM``, never below
zero. An hour with precipitation and no snowfall figure counts all of it
as rain.

**Nulls.** A scalar is null when the forecast carried nothing to derive it
from: a null daily field, a null ``hourly`` block, or no hour with the
inputs it needs. Partial hours use only the hours that have them.
"""

from __future__ import annotations

import datetime
import logging
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from apps.locations.models import Location, ResortLocation
from apps.regions.models import Resort
from apps.weather.models import ForecastRecord, Weather
from apps.weather.services.day_strips import SNOW_CM_PER_MM

logger = logging.getLogger(__name__)

# Below this the vector sum is treated as zero: the winds cancel and there
# is no main direction to name.
_CALM_VECTOR = 1e-9


@dataclass(frozen=True)
class DaySummary:
    """One day's forecast reduced to the scalars a ``ForecastRecord`` keeps."""

    snowfall_cm: float | None
    rain_mm: float | None
    freezing_level_min_m: float | None
    temperature_min_c: float | None
    gust_max_kmh: float | None
    wind_direction_deg: float | None


def _hours(hourly: Any) -> list[dict[str, Any]]:
    """Return the hourly series as a list of dicts, or empty when there is none."""
    if not isinstance(hourly, list):
        return []
    return [hour for hour in hourly if isinstance(hour, dict)]


def _rain_mm(hours: Sequence[dict[str, Any]]) -> float | None:
    """Return the day's rain: precipitation less the water its snow accounts for.

    Args:
        hours: The day's hourly entries.

    Returns:
        The total in mm, or None when no hour has a precipitation figure.

    """
    total = 0.0
    seen = False
    for hour in hours:
        precipitation = hour.get("precipitation")
        if precipitation is None:
            continue
        seen = True
        snow_water = (hour.get("snowfall") or 0.0) / SNOW_CM_PER_MM
        total += max(0.0, precipitation - snow_water)
    return round(total, 2) if seen else None


def _freezing_level_min(hours: Sequence[dict[str, Any]]) -> float | None:
    """Return the day's lowest hourly freezing level, or None when no hour has one."""
    levels = [
        hour["freezing_level_height"]
        for hour in hours
        if hour.get("freezing_level_height") is not None
    ]
    return min(levels) if levels else None


def _wind_direction(hours: Sequence[dict[str, Any]]) -> float | None:
    """Return the speed-weighted vector mean of the hourly wind directions.

    A direction is where the wind blows from, in degrees. Each hour is a
    vector of its speed along its direction; the mean is the direction of
    their sum, so 350° and 10° average to 0°, not 180°.

    Args:
        hours: The day's hourly entries.

    Returns:
        The direction in ``[0, 360)``, or None when no hour has both a
        direction and a speed above zero, or when the vectors cancel.

    """
    east = north = 0.0
    seen = False
    for hour in hours:
        direction = hour.get("wind_direction_10m")
        speed = hour.get("wind_speed_10m")
        if direction is None or speed is None or speed <= 0:
            continue
        seen = True
        angle = math.radians(direction)
        east += speed * math.sin(angle)
        north += speed * math.cos(angle)
    if not seen or math.hypot(east, north) < _CALM_VECTOR:
        return None
    return round(math.degrees(math.atan2(east, north)) % 360, 1)


def summarise_day(row: Weather) -> DaySummary:
    """Reduce one ``Weather`` row's day to the record's scalars.

    Args:
        row: The day's ``Weather`` row, as just applied.

    Returns:
        The summary; each scalar None when nothing derives it.

    """
    hours = _hours(row.hourly)
    return DaySummary(
        snowfall_cm=row.snowfall_sum,
        rain_mm=_rain_mm(hours),
        freezing_level_min_m=_freezing_level_min(hours),
        temperature_min_c=row.temperature_2m_min,
        gust_max_kmh=row.wind_gusts_10m_max,
        wind_direction_deg=_wind_direction(hours),
    )


def record_forecast(
    location: Location, applied_rows: Iterable[Weather]
) -> list[ForecastRecord]:
    """Write or refine one ``ForecastRecord`` per day the fetch just applied.

    The run is each row's ``forecast_on``. A later fetch on the same day
    refines the same records in place, so four fetches a day leave one
    record per day ahead. A row for a day before its run (a backfilled past
    day) is not a forecast and is skipped.

    Args:
        location: The forecast point just fetched.
        applied_rows: The ``Weather`` rows the fetch applied.

    Returns:
        The records written.

    """
    written: list[ForecastRecord] = []
    for row in applied_rows:
        lead = (row.observed_on - row.forecast_on).days
        if lead < 0:
            continue
        summary = summarise_day(row)
        record, _created = ForecastRecord.objects.update_or_create(
            location=location,
            forecast_on=row.forecast_on,
            observed_on=row.observed_on,
            defaults={
                "lead_days": lead,
                "snowfall_cm": summary.snowfall_cm,
                "rain_mm": summary.rain_mm,
                "freezing_level_min_m": summary.freezing_level_min_m,
                "temperature_min_c": summary.temperature_min_c,
                "gust_max_kmh": summary.gust_max_kmh,
                "wind_direction_deg": summary.wind_direction_deg,
            },
        )
        written.append(record)
    logger.debug("record_forecast: location=%s records=%d", location.pk, len(written))
    return written


def prune_forecast_records(*, commit: bool, today: datetime.date | None = None) -> int:
    """Delete every record whose run is older than a year, across all locations.

    Global rather than per location, so a point that is no longer fetched
    still loses its old records. Idempotent: a second run finds nothing.

    Args:
        commit: Delete when True; otherwise only count.
        today: The day to measure from. Defaults to the local date.

    Returns:
        The records deleted, or that would be.

    """
    expired = ForecastRecord.objects.expired(today)
    if not commit:
        return expired.count()
    deleted, _ = expired.delete()
    logger.info("prune_forecast_records: deleted=%d", deleted)
    return deleted


def resort_count_points(resort_ids: Iterable[int]) -> dict[int, int]:
    """Return the forecast point each resort is counted at in a storm count.

    The resort's fetched Mid link (primary first, then by name); otherwise
    the resort itself: its fetched Base link, else its pin. Top is never
    read (Hugo, 2026-12-09: "the base is the resort"). Only a fetched
    (``active()``) location counts, since only it has records. Three
    queries, however many resorts.

    Args:
        resort_ids: ``regions.Resort`` primary keys.

    Returns:
        ``{resort pk: location pk}``; a resort with no fetched point is
        absent.

    """
    wanted = set(resort_ids)
    if not wanted:
        return {}
    active = Location.objects.active()
    points: dict[int, int] = {}
    for role in (ResortLocation.ROLE.MID, ResortLocation.ROLE.BASE):
        links = (
            ResortLocation.objects.filter(
                resort_id__in=wanted - points.keys(),
                role=role,
                location__in=active,
            )
            .order_by("-is_primary", "location__name")
            .values_list("resort_id", "location_id")
        )
        for resort_id, location_id in links:
            points.setdefault(resort_id, location_id)
    pins = Resort.objects.filter(
        pk__in=wanted - points.keys(), location__in=active
    ).values_list("pk", "location_id")
    points.update(dict(pins))
    return points
