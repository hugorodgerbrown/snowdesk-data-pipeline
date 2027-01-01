"""
apps/ingest/sources/slf_stations.py — SLF's measuring stations and their snow depth.

SLF publishes its station network's measurements on a public JSON API
(SNOW-1725): the automatic IMIS stations, which report every half hour, and
the observer study plots, read each morning. No key; the data is CC BY 4.0,
and whatever shows it credits SLF with a link.

  fetch_station_snow(period_days, base=None) -> SlfStationSnow
      Five requests — each network's station list and its latest
      measurements, and IMIS's daily snow — returned as one reading per
      station (where it is, what kind of station it is, and the latest snow
      depth it reported, ``HS`` in cm, with when, or none) and one
      ``DailySnowReading`` per station and day (SNOW-1782): the new snow
      (``HN_1D``) and depth for the day.

**Daily snow** (SNOW-1782). Two series, because neither goes back far:

* IMIS ``daily-snow?period_in_days=N`` returns today and the N days before
  it, one row per station and day. ``measure_date`` is the local day the
  snow fell (``"2027-01-01T00:00:00"``); today's row is still accumulating.
  Its ``HN_1D`` is modelled by SNOWPACK from the measured depth. SLF keeps
  7 days at most.
* A study plot's ``measurements`` row is the observer's morning reading
  (about 07:00 local, ``"…T06:00:00Z"``), with the measured ``HN_1D``: the
  24 hours ending that morning. Only the latest reading is published, so
  its day is the reading's local date and history builds up one day at a
  time.

Every station is returned with its IMIS ``station_type``, the ridge wind
(``WIND``) and snow-drift (``FLOWCAPT``) stations included: a ridge reading
is no measure of the snow on the ground, but whether to skip it is each
caller's choice, not the import's. A study plot has no type (``""``).

The measurements endpoints return every half-hourly row of the last day or
so (IMIS) or the morning reading (study plots). The latest row with a
non-null ``HS`` is the station's depth; a station whose rows carry no depth
is returned with ``snow_depth_cm=None``.

The base URL is ``SLF_MEASUREMENT_API_BASE_URL`` (``apps/ingest/conf.py``).
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests
from django.utils.dateparse import parse_datetime

from apps.ingest import conf

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 30  # seconds

DEFAULT_BASE_URL = "https://measurement-api.slf.ch/public/api"

# The two networks, as SLF names them in its paths, and as a reading names
# its network. A station's code is unique within its network.
NETWORK_IMIS = "IMIS"
NETWORK_STUDY_PLOT = "STUDY_PLOT"

_NETWORK_PATHS = {
    NETWORK_IMIS: "imis",
    NETWORK_STUDY_PLOT: "study-plot",
}

# SLF's stations stand in Switzerland: a study plot's reading is dated in
# Swiss local time.
SLF_TIME_ZONE = ZoneInfo("Europe/Zurich")

# The most days IMIS's daily-snow endpoint holds.
MAX_PERIOD_DAYS = 7


@dataclass(frozen=True)
class SnowStationReading:
    """One SLF station and the latest snow depth it reported.

    Attributes:
        network: ``"IMIS"`` or ``"STUDY_PLOT"``.
        code: SLF's station code, unique within its network (``"DAV2"``).
        label: SLF's name for the station (``"Bärentälli"``).
        latitude: Degrees north.
        longitude: Degrees east.
        elevation_m: The station's height, in metres.
        country_code: ISO-3166-1 alpha-2, as SLF gives it (``"CH"``).
        station_type: The IMIS type — ``SNOW_FLAT``, ``SNOW_SLOPE``,
            ``WIND`` or ``FLOWCAPT`` — or ``""`` for a study plot.
        snow_depth_cm: The latest non-null ``HS``, in cm, or ``None``.
        measured_at: When that depth was measured (aware, UTC), or ``None``.

    """

    network: str
    code: str
    label: str
    latitude: float
    longitude: float
    elevation_m: float
    country_code: str
    station_type: str
    snow_depth_cm: float | None
    measured_at: datetime | None


@dataclass(frozen=True)
class DailySnowReading:
    """One SLF station's new snow and depth for one day (SNOW-1782).

    Attributes:
        network: ``"IMIS"`` or ``"STUDY_PLOT"``.
        code: SLF's station code, unique within its network.
        day: The local day: for IMIS the day the snow fell, for a study
            plot the morning the observer read it.
        new_snow_cm: ``HN_1D``, in cm, or ``None``. Modelled from depth at
            an IMIS station; measured by hand at a study plot.
        snow_depth_cm: ``HS``, in cm, or ``None``.

    """

    network: str
    code: str
    day: date
    new_snow_cm: float | None
    snow_depth_cm: float | None


@dataclass(frozen=True)
class SlfStationSnow:
    """What one fetch returns: every station, and the daily snow (SNOW-1782).

    Attributes:
        stations: One reading per station, IMIS first, then study plots.
        days: One reading per station and day, IMIS first, then study plots.

    """

    stations: list[SnowStationReading]
    days: list[DailySnowReading]


def base_url() -> str:
    """Return the measurement API's base URL, without a trailing slash."""
    return (conf.text("SLF_MEASUREMENT_API_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _get_json(url: str, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """GET one endpoint and return its JSON list.

    Args:
        url: The endpoint's full URL.
        params: Query parameters, if any.

    Returns:
        The decoded list; anything else is an error.

    Raises:
        requests.HTTPError: The API returned a non-2xx status.
        ValueError: The body was not a JSON list.

    """
    response = requests.get(url, params=params, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError(f"SLF measurement API: {url} did not return a list")
    return payload


def latest_depths(
    measurements: list[dict[str, Any]],
) -> dict[str, tuple[float, datetime]]:
    """Return each station's latest non-null snow depth and when it was measured.

    Args:
        measurements: One network's measurement rows, each with
            ``station_code``, ``measure_date`` and ``HS``.

    Returns:
        Station code → ``(depth_cm, measured_at)``. A station whose rows all
        lack ``HS``, or whose dates do not parse, is absent.

    """
    latest: dict[str, tuple[float, datetime]] = {}
    for row in measurements:
        code = row.get("station_code")
        depth = row.get("HS")
        when = parse_datetime(str(row.get("measure_date") or ""))
        if not code or depth is None or when is None:
            continue
        held = latest.get(code)
        if held is None or when > held[1]:
            latest[code] = (float(depth), when)
    return latest


def parse_snow_stations(
    network: str,
    stations: list[dict[str, Any]],
    measurements: list[dict[str, Any]],
) -> list[SnowStationReading]:
    """Merge one network's station list with its latest depths.

    Args:
        network: ``NETWORK_IMIS`` or ``NETWORK_STUDY_PLOT``.
        stations: The network's station rows (``code``, ``label``, ``lat``,
            ``lon``, ``elevation``, ``country_code`` and, for IMIS, ``type``).
        measurements: The network's measurement rows.

    Returns:
        One reading per station with a code and a position, in SLF's order.

    """
    depths = latest_depths(measurements)
    readings: list[SnowStationReading] = []
    for row in stations:
        code = row.get("code")
        lat, lon, elevation = row.get("lat"), row.get("lon"), row.get("elevation")
        if not code or lat is None or lon is None or elevation is None:
            logger.warning("SLF %s station skipped, incomplete: %r", network, row)
            continue
        depth, when = depths.get(code, (None, None))
        readings.append(
            SnowStationReading(
                network=network,
                code=str(code),
                label=str(row.get("label") or code),
                latitude=float(lat),
                longitude=float(lon),
                elevation_m=float(elevation),
                country_code=str(row.get("country_code") or "").upper(),
                station_type=str(row.get("type") or "")
                if network == NETWORK_IMIS
                else "",
                snow_depth_cm=depth,
                measured_at=when,
            )
        )
    return readings


def _number(value: Any) -> float | None:
    """Return ``value`` as a float, or None when it is missing or not finite."""
    if value is None:
        return None
    try:
        number = float(value)
    except TypeError, ValueError:
        return None
    return number if math.isfinite(number) else None


def parse_imis_daily_snow(rows: list[dict[str, Any]]) -> list[DailySnowReading]:
    """Parse IMIS ``daily-snow`` rows into one reading per station and day.

    Args:
        rows: The endpoint's rows, each with ``station_code``,
            ``measure_date`` (the local day, ``"2027-01-01T00:00:00"``),
            ``HS`` and ``HN_1D``.

    Returns:
        One reading per row with a code and a date, in SLF's order. A null
        ``HN_1D`` or ``HS`` stays None.

    """
    readings: list[DailySnowReading] = []
    for row in rows:
        code = row.get("station_code")
        try:
            day = date.fromisoformat(str(row.get("measure_date") or "")[:10])
        except ValueError:
            day = None
        if not code or day is None:
            logger.warning("SLF IMIS daily snow row skipped: %r", row)
            continue
        readings.append(
            DailySnowReading(
                network=NETWORK_IMIS,
                code=str(code),
                day=day,
                new_snow_cm=_number(row.get("HN_1D")),
                snow_depth_cm=_number(row.get("HS")),
            )
        )
    return readings


def parse_study_plot_days(rows: list[dict[str, Any]]) -> list[DailySnowReading]:
    """Parse study-plot measurement rows into one reading per station and day.

    The day is the reading's local date in Switzerland. Should a station
    carry more than one row for a day, the latest reading is kept.

    Args:
        rows: The study-plot ``measurements`` rows, each with
            ``station_code``, ``measure_date`` (UTC), ``HS`` and ``HN_1D``.

    Returns:
        One reading per station and day. A null ``HN_1D`` or ``HS`` stays
        None; a row with no code or an unparseable date is skipped.

    """
    latest: dict[tuple[str, date], tuple[datetime, DailySnowReading]] = {}
    for row in rows:
        code = row.get("station_code")
        when = parse_datetime(str(row.get("measure_date") or ""))
        if not code or when is None or when.tzinfo is None:
            logger.warning("SLF study plot row skipped: %r", row)
            continue
        day = when.astimezone(SLF_TIME_ZONE).date()
        key = (str(code), day)
        held = latest.get(key)
        if held is not None and held[0] >= when:
            continue
        latest[key] = (
            when,
            DailySnowReading(
                network=NETWORK_STUDY_PLOT,
                code=str(code),
                day=day,
                new_snow_cm=_number(row.get("HN_1D")),
                snow_depth_cm=_number(row.get("HS")),
            ),
        )
    return [reading for _when, reading in latest.values()]


def fetch_station_snow(period_days: int = 3, base: str | None = None) -> SlfStationSnow:
    """Fetch every SLF station, its latest snow depth and its daily snow.

    Args:
        period_days: How many days before today to ask IMIS for, 1 to
            ``MAX_PERIOD_DAYS``; today is always included.
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.

    Returns:
        The stations, IMIS first, and the daily readings, IMIS first.

    Raises:
        ValueError: ``period_days`` is out of range, or a response was not
            a JSON list.
        requests.RequestException: A request failed; nothing is returned.

    """
    if not 1 <= period_days <= MAX_PERIOD_DAYS:
        raise ValueError(f"period_days must be 1 to {MAX_PERIOD_DAYS}: {period_days}")
    root = (base or base_url()).rstrip("/")
    stations: list[SnowStationReading] = []
    measured: dict[str, list[dict[str, Any]]] = {}
    for network, path in _NETWORK_PATHS.items():
        station_rows = _get_json(f"{root}/{path}/stations")
        measured[network] = _get_json(f"{root}/{path}/measurements")
        stations.extend(parse_snow_stations(network, station_rows, measured[network]))
    daily = _get_json(
        f"{root}/{_NETWORK_PATHS[NETWORK_IMIS]}/daily-snow",
        params={"period_in_days": period_days},
    )
    days = parse_imis_daily_snow(daily) + parse_study_plot_days(
        measured[NETWORK_STUDY_PLOT]
    )
    logger.info(
        "SLF measurement API: %d stations, %d daily readings", len(stations), len(days)
    )
    return SlfStationSnow(stations=stations, days=days)
