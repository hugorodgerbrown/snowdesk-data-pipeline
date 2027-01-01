"""
apps/weather/services/snow_depth.py — SLF's snow depth, stored and matched to resorts.

SNOW-1725. Two halves:

  store_snow_station(values, commit=True) -> "created" | "updated" | "unchanged"
      Write one station's row, keyed by ``(network, code)``. Shared by
      ``fetch_snow_depths`` (from SLF, through ``reading_values``) and the
      v2 ``snow-stations`` apply on staging, so both keep the same rules:
      a reading with no depth keeps the depth already held, and an older
      reading never replaces a newer one.

  day_station_ids() -> dict[(network, code), id]
  store_station_day(station_id, reading, commit=True) -> outcome
      SNOW-1782: keep each station's new snow and depth by day, as
      ``SnowStationDay``. Only Swiss stations that measure snow on the
      ground hold days (``day_station_ids``). A missing day is created for
      any day SLF returns, past days included, so the first run backfills
      the week SLF holds; a held day takes SLF's current figures while SLF
      still returns it, but a null never replaces a held figure. A day SLF
      no longer returns is never touched.

  resort_snow_depths(resort, now) -> list[SnowDepth]
      The stations whose depth the resort page shows: up to two, low first.

**The match** (Hugo, 22 Dec 2026; ``docs/decisions/snow-depth-matches-at-render.md``).
A Swiss resort's candidates are the stations that measure snow on the
ground (``SnowStation.objects.depth_capable``: no ridge wind or snow-drift
stations) with a depth measured in the last ``FRESH_FOR``, within
``RADIUS_KM`` of the resort's pin, and inside its height range: from
``BELOW_BASE_M`` under its base to ``ABOVE_TOP_M`` over its top. A resort
with no base height recorded takes its range as the ``FALLBACK_SPAN_M``
below its top (to ``ABOVE_TOP_M`` over it), with no margin under that.
The resort's own heights are split at their midpoint and the nearest
station in each half is shown, the lower first. Computed at render: about 300
stations and a bounding-box query, so there is nothing worth storing.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from django.db import transaction

from apps.weather.models import SnowStation, SnowStationDay
from track.geo import haversine_km

if TYPE_CHECKING:
    from apps.ingest.public import DailySnowReading, SnowStationReading
    from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# How far from a resort's pin a station may stand.
RADIUS_KM = 12.0

# How far below a resort's base, and above its top, a station may stand.
BELOW_BASE_M = 200
ABOVE_TOP_M = 50

# The height range of a resort with only its top recorded.
FALLBACK_SPAN_M = 1000

# How old a depth may be and still be shown.
FRESH_FOR = timedelta(hours=36)

# The most stations shown: one from each half of the range.
MAX_STATIONS = 2

# The fields a write compares and copies, besides the key.
STATION_FIELDS = (
    "label",
    "latitude",
    "longitude",
    "elevation_m",
    "country",
    "station_type",
    "snow_depth_cm",
    "measured_at",
)

# The fields a day's write compares and copies, besides the key.
DAY_FIELDS = ("new_snow_cm", "snow_depth_cm")

# The only country whose stations hold days (SNOW-1782).
DAY_COUNTRY = "CH"

# Degrees of latitude per km, for the bounding box.
_DEGREES_PER_KM = 1 / 111.32


@dataclass(frozen=True)
class SnowDepth:
    """One station's depth, as the resort page shows it.

    Attributes:
        label: The station's name.
        elevation_m: The station's height, in metres.
        depth_cm: The depth, in whole cm.
        measured_at: When it was measured.
        distance_km: How far the station stands from the resort's pin.

    """

    label: str
    elevation_m: int
    depth_cm: int
    measured_at: datetime
    distance_km: float


def reading_values(reading: SnowStationReading) -> dict[str, Any]:
    """Return a station's row values from one SLF reading.

    Args:
        reading: One station, as ``fetch_station_snow`` returns it.

    Returns:
        The key (``network``, ``code``) and every ``STATION_FIELDS`` value.

    """
    return {
        "network": reading.network,
        "code": reading.code,
        "label": reading.label,
        "latitude": reading.latitude,
        "longitude": reading.longitude,
        "elevation_m": reading.elevation_m,
        "country": reading.country_code[:2],
        "station_type": reading.station_type,
        "snow_depth_cm": reading.snow_depth_cm,
        "measured_at": reading.measured_at,
    }


def _merged(station: SnowStation | None, values: Mapping[str, Any]) -> dict[str, Any]:
    """Return what the row should hold once ``values`` are applied.

    A reading with no depth, or one measured before the depth already held,
    keeps the held depth and its time.

    Args:
        station: The row already held, or None.
        values: The incoming values.

    Returns:
        Every ``STATION_FIELDS`` value to write.

    """
    merged = {name: values.get(name) for name in STATION_FIELDS}
    merged["country"] = merged["country"] or ""
    merged["station_type"] = merged["station_type"] or ""
    if station is None:
        return merged
    incoming_at: datetime | None = values.get("measured_at")
    held_at = station.measured_at
    stale = values.get("snow_depth_cm") is None or incoming_at is None
    if incoming_at is not None and held_at is not None:
        stale = stale or incoming_at < held_at
    if stale:
        merged["snow_depth_cm"] = station.snow_depth_cm
        merged["measured_at"] = station.measured_at
    return merged


def store_snow_station(values: Mapping[str, Any], *, commit: bool = True) -> str:
    """Create or update one station's row.

    Args:
        values: ``network``, ``code`` and the ``STATION_FIELDS``.
        commit: Whether to write; without it, only say what would change.

    Returns:
        ``"created"``, ``"updated"`` or ``"unchanged"``.

    """
    with transaction.atomic():
        rows = SnowStation.objects.filter(
            network=values["network"], code=values["code"]
        )
        station = (rows.select_for_update() if commit else rows).first()
        merged = _merged(station, values)
        if station is None:
            if commit:
                SnowStation.objects.create(
                    network=values["network"], code=values["code"], **merged
                )
            return "created"
        changed = [
            name for name in STATION_FIELDS if getattr(station, name) != merged[name]
        ]
        if not changed:
            return "unchanged"
        if commit:
            for name in changed:
                setattr(station, name, merged[name])
            station.save(update_fields=[*changed, "updated_at"])
        return "updated"


def day_station_ids() -> dict[tuple[str, str], Any]:
    """Return the stations that hold days, keyed by ``(network, code)``.

    Swiss stations that measure snow on the ground: flat and slope IMIS
    stations and the study plots. Ridge wind and snow-drift stations, and
    stations outside Switzerland, hold none.

    Returns:
        ``(network, code)`` → the station's pk.

    """
    rows = (
        SnowStation.objects.depth_capable()
        .filter(country=DAY_COUNTRY)
        .values_list("network", "code", "pk")
    )
    return {(network, code): pk for network, code, pk in rows}


def store_station_day(
    station_id: Any, reading: DailySnowReading, *, commit: bool = True
) -> str:
    """Create or refine one station's row for one day.

    Args:
        station_id: The station's pk, from ``day_station_ids``.
        reading: The day's figures, as ``fetch_station_snow`` returns them.
        commit: Whether to write; without it, only say what would change.

    Returns:
        ``"created"``, ``"updated"`` or ``"unchanged"``.

    """
    incoming = {
        "new_snow_cm": reading.new_snow_cm,
        "snow_depth_cm": reading.snow_depth_cm,
    }
    with transaction.atomic():
        rows = SnowStationDay.objects.filter(station_id=station_id, day=reading.day)
        held = (rows.select_for_update() if commit else rows).first()
        if held is None:
            if commit:
                SnowStationDay.objects.create(
                    station_id=station_id, day=reading.day, **incoming
                )
            return "created"
        changed = [
            name
            for name in DAY_FIELDS
            if incoming[name] is not None and getattr(held, name) != incoming[name]
        ]
        if not changed:
            return "unchanged"
        if commit:
            for name in changed:
                setattr(held, name, incoming[name])
            held.save(update_fields=[*changed, "updated_at"])
        return "updated"


def height_range(resort: Resort) -> tuple[int, int, float] | None:
    """Return the heights a resort's stations may stand between, and its midpoint.

    From ``BELOW_BASE_M`` under the resort's base to ``ABOVE_TOP_M`` over its
    top. A resort with only its top recorded takes the ``FALLBACK_SPAN_M``
    below its top as its range, with no margin under it. The midpoint splits
    the resort's own heights, base (or fallback) to top.

    Args:
        resort: The resort.

    Returns:
        ``(lowest, highest, midpoint)`` in metres, or None without a top height.

    """
    top = resort.top_elevation_m
    if not top:
        return None
    base = resort.base_elevation_m
    if base and base < top:
        lowest = base - BELOW_BASE_M
    else:
        base = max(0, top - FALLBACK_SPAN_M)
        lowest = base
    return (lowest, top + ABOVE_TOP_M, (base + top) / 2)


def resort_snow_depths(resort: Resort, now: datetime) -> list[SnowDepth]:
    """Return the measured depths the resort page shows, low station first.

    Args:
        resort: The resort, its region's major region selected for
            ``country``.
        now: The time "recent" is measured from.

    Returns:
        Up to ``MAX_STATIONS`` depths; empty outside Switzerland, without a
        pin or a top height, or with no station in range.

    """
    pin = resort.pin_coordinates
    band = height_range(resort)
    if pin is None or band is None or resort.country != "CH":
        return []
    latitude, longitude = pin
    lowest, highest, midpoint = band
    lat_span = RADIUS_KM * _DEGREES_PER_KM
    lon_span = lat_span / max(0.1, math.cos(math.radians(latitude)))
    candidates = (
        SnowStation.objects.depth_capable()
        .reporting_since(now - FRESH_FOR)
        .within_box(
            latitude - lat_span,
            longitude - lon_span,
            latitude + lat_span,
            longitude + lon_span,
        )
        .filter(elevation_m__gte=lowest, elevation_m__lte=highest)
    )
    nearest: dict[bool, tuple[float, SnowStation]] = {}
    for station in candidates:
        distance = haversine_km(
            latitude, longitude, station.latitude, station.longitude
        )
        if distance > RADIUS_KM:
            continue
        upper = station.elevation_m >= midpoint
        held = nearest.get(upper)
        if held is None or distance < held[0]:
            nearest[upper] = (distance, station)
    depths = [
        SnowDepth(
            label=station.label,
            elevation_m=round(station.elevation_m),
            depth_cm=round(station.snow_depth_cm or 0),
            measured_at=station.measured_at,  # type: ignore[arg-type]  # reporting_since: never null
            distance_km=round(distance, 1),
        )
        for upper in (False, True)
        if upper in nearest
        for distance, station in [nearest[upper]]
    ]
    return depths[:MAX_STATIONS]
