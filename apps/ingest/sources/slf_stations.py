"""
apps/ingest/sources/slf_stations.py — SLF's measuring stations and their snow depth.

SLF publishes its station network's measurements on a public JSON API
(SNOW-1725): the automatic IMIS stations, which report every half hour, and
the observer study plots, read each morning. No key; the data is CC BY 4.0,
and whatever shows it credits SLF with a link.

  fetch_payloads(base=None) -> list[SlfPayload]
      Four requests — each network's station list and its latest
      measurements — kept as they came, one ``SlfPayload`` per network, so
      one caller can read them twice without asking SLF twice (SNOW-1782).

  fetch_snow_stations(base=None, payloads=None) -> list[SnowStationReading]
      Those payloads merged into one reading per station: where it is, what
      kind of station it is, and the latest snow depth it reported (``HS``,
      in cm) with when, or none. Given ``payloads``, it makes no request.

  parse_study_plot_days(measurements) -> list[DailySnowReading]
  fetch_imis_daily_snow(period_days, base=None) -> list[DailySnowReading]
  fetch_study_plot_history(code, period_days, base=None) -> list[DailySnowReading]
      Measured new snow, one reading per station per day (SNOW-1782): the
      study plots' latest morning reading, IMIS's daily series, and one
      study plot's last week of mornings.

Every station is returned with its IMIS ``station_type``, the ridge wind
(``WIND``) and snow-drift (``FLOWCAPT``) stations included: a ridge reading
is no measure of the snow on the ground, but whether to skip it is each
caller's choice, not the import's. A study plot has no type (``""``).

The measurements endpoints return every half-hourly row of the last day or
so (IMIS) or the morning reading (study plots). The latest row with a
non-null ``HS`` is the station's depth; a station whose rows carry no depth
is returned with ``snow_depth_cm=None``.

**Measured new snow** (SNOW-1782). Each network reports the new snow of
the last 24 hours (``HN_1D``, in cm) once a day, but not in the same way:

* IMIS ``/imis/daily-snow`` gives one row per station per day; its
  ``measure_date`` is a naive local date-time whose date is the day the
  snow fell (today's row still accumulating), and it is taken as given.
  ``HN_1D`` there is modelled by SNOWPACK from the measured depth.
* A study plot's reading is taken about 07:00 local and covers the 24 hours
  before it. A reading taken on the morning of day D is stored as day D−1,
  the day most of that snow fell: ``measure_date`` is converted to
  Europe/Zurich and one day taken from its date.

SLF answers ``period_in_days`` of 1, 3 or 7 only, and keeps no more than
seven days; ``PERIODS`` names them.

The base URL is ``SLF_MEASUREMENT_API_BASE_URL`` (``apps/ingest/conf.py``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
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

# The periods SLF's daily endpoints accept, in days.
PERIODS = (1, 3, 7)

# The zone a study plot's morning reading is dated in.
SLF_ZONE = ZoneInfo("Europe/Zurich")


@dataclass(frozen=True)
class SlfPayload:
    """One network's two responses, as SLF returned them (SNOW-1782).

    Attributes:
        network: ``"IMIS"`` or ``"STUDY_PLOT"``.
        stations: The network's station rows.
        measurements: The network's latest measurement rows.

    """

    network: str
    stations: list[dict[str, Any]]
    measurements: list[dict[str, Any]]


@dataclass(frozen=True)
class DailySnowReading:
    """One station's measured new snow and depth on one day (SNOW-1782).

    Attributes:
        network: ``"IMIS"`` or ``"STUDY_PLOT"``.
        code: SLF's station code, unique within its network.
        day: The day the snow fell (the day rule in the module header).
        new_snow_cm: ``HN_1D``, the new snow in 24 hours, in cm, or ``None``.
        snow_depth_cm: ``HS``, the depth, in cm, or ``None``.

    """

    network: str
    code: str
    day: date
    new_snow_cm: float | None
    snow_depth_cm: float | None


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


def base_url() -> str:
    """Return the measurement API's base URL, without a trailing slash."""
    return (conf.text("SLF_MEASUREMENT_API_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")


def _get_json(url: str) -> list[dict[str, Any]]:
    """GET one endpoint and return its JSON list.

    Args:
        url: The endpoint's full URL.

    Returns:
        The decoded list; anything else is an error.

    Raises:
        requests.HTTPError: The API returned a non-2xx status.
        ValueError: The body was not a JSON list.

    """
    response = requests.get(url, timeout=REQUEST_TIMEOUT)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, list):
        raise ValueError(f"SLF measurement API: {url} did not return a list")
    return payload


def _parse_when(value: Any) -> datetime | None:
    """Parse an SLF ``measure_date``; ``None`` when it is missing or impossible.

    ``parse_datetime`` returns ``None`` for a malformed string but raises on a
    well-formed impossible one (month 13), and one such row must not abort a
    run: it is skipped like any other bad date.

    Args:
        value: The raw ``measure_date``.

    Returns:
        The date-time, or ``None``.

    """
    try:
        return parse_datetime(str(value or ""))
    except ValueError:
        return None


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
        when = _parse_when(row.get("measure_date"))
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


def fetch_payloads(base: str | None = None) -> list[SlfPayload]:
    """Fetch each network's station list and latest measurements.

    Args:
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.

    Returns:
        One payload per network, IMIS first.

    Raises:
        requests.RequestException: A request failed; nothing is returned.
        ValueError: A response was not a JSON list.

    """
    root = (base or base_url()).rstrip("/")
    return [
        SlfPayload(
            network=network,
            stations=_get_json(f"{root}/{path}/stations"),
            measurements=_get_json(f"{root}/{path}/measurements"),
        )
        for network, path in _NETWORK_PATHS.items()
    ]


def fetch_snow_stations(
    base: str | None = None, payloads: list[SlfPayload] | None = None
) -> list[SnowStationReading]:
    """Fetch every SLF station and its latest snow depth.

    Args:
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.
        payloads: What ``fetch_payloads`` already returned; given, no
            request is made.

    Returns:
        IMIS stations first, then study plots.

    Raises:
        requests.RequestException: A request failed; nothing is returned.
        ValueError: A response was not a JSON list.

    """
    if payloads is None:
        payloads = fetch_payloads(base)
    readings: list[SnowStationReading] = []
    for payload in payloads:
        readings.extend(
            parse_snow_stations(payload.network, payload.stations, payload.measurements)
        )
    logger.info("SLF measurement API: %d stations", len(readings))
    return readings


def _number(value: Any) -> float | None:
    """Return ``value`` as a float, or None when it is missing or not a number."""
    if value is None:
        return None
    try:
        return float(value)
    except TypeError, ValueError:
        return None


def _study_plot_day(when: datetime) -> date:
    """Return the day a study-plot reading taken at ``when`` is stored as.

    The morning reading on day D covers the 24 hours before it, so it is
    stored as D−1. A naive ``when`` is taken to be UTC.

    Args:
        when: When the reading was taken.

    Returns:
        The local date of the reading, less one day.

    """
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when.astimezone(SLF_ZONE).date() - timedelta(days=1)


def _study_plot_reading(row: dict[str, Any], when: datetime) -> DailySnowReading:
    """Return one study-plot row as the day it is stored as.

    Args:
        row: The measurement row.
        when: Its parsed ``measure_date``.

    Returns:
        The reading, dated by the day rule.

    """
    return DailySnowReading(
        network=NETWORK_STUDY_PLOT,
        code=str(row["station_code"]),
        day=_study_plot_day(when),
        new_snow_cm=_number(row.get("HN_1D")),
        snow_depth_cm=_number(row.get("HS")),
    )


def parse_study_plot_days(measurements: list[dict[str, Any]]) -> list[DailySnowReading]:
    """Return each study plot's latest morning reading, as the day it is stored as.

    SLF returns one latest row per station; should it return more, the
    latest per station is taken.

    Args:
        measurements: The study plots' measurement rows (``station_code``,
            ``measure_date``, ``HS``, ``HN_1D``).

    Returns:
        One reading per station, in the order SLF first lists it. A row
        without a code or with a date that does not parse is skipped.

    """
    latest: dict[str, tuple[datetime, dict[str, Any]]] = {}
    for row in measurements:
        code = row.get("station_code")
        when = _parse_when(row.get("measure_date"))
        if not code or when is None:
            logger.warning("SLF study-plot reading skipped: %r", row)
            continue
        held = latest.get(code)
        if held is None or _aware(when) > _aware(held[0]):
            latest[code] = (when, row)
    return [_study_plot_reading(row, when) for when, row in latest.values()]


def _aware(when: datetime) -> datetime:
    """Return ``when``, taken as UTC when it is naive, so any two compare."""
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _check_period(period_days: int) -> None:
    """Refuse a period SLF does not answer.

    Args:
        period_days: The requested period, in days.

    Raises:
        ValueError: ``period_days`` is not one of ``PERIODS``.

    """
    if period_days not in PERIODS:
        raise ValueError(f"SLF period_in_days must be one of {PERIODS}")


def parse_imis_daily_snow(rows: list[dict[str, Any]]) -> list[DailySnowReading]:
    """Return IMIS's daily new-snow rows, each dated as SLF gives it.

    Args:
        rows: The ``daily-snow`` rows (``station_code``, ``measure_date``,
            ``HS``, ``HN_1D``).

    Returns:
        One reading per row, in SLF's order. A row without a code or with a
        date that does not parse is skipped.

    """
    readings: list[DailySnowReading] = []
    for row in rows:
        code = row.get("station_code")
        when = _parse_when(row.get("measure_date"))
        if not code or when is None:
            logger.warning("SLF IMIS daily-snow row skipped: %r", row)
            continue
        readings.append(
            DailySnowReading(
                network=NETWORK_IMIS,
                code=str(code),
                day=when.date(),
                new_snow_cm=_number(row.get("HN_1D")),
                snow_depth_cm=_number(row.get("HS")),
            )
        )
    return readings


def fetch_imis_daily_snow(
    period_days: int, base: str | None = None
) -> list[DailySnowReading]:
    """Fetch every IMIS station's daily new snow over the last days.

    Args:
        period_days: How many days back, one of ``PERIODS``.
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.

    Returns:
        One reading per station per day.

    Raises:
        ValueError: The period is not one SLF answers, or the response was
            not a JSON list.
        requests.RequestException: The request failed.

    """
    _check_period(period_days)
    root = (base or base_url()).rstrip("/")
    rows = _get_json(f"{root}/imis/daily-snow?period_in_days={period_days}")
    readings = parse_imis_daily_snow(rows)
    logger.info("SLF IMIS daily snow: %d readings", len(readings))
    return readings


def fetch_study_plot_history(
    code: str, period_days: int, base: str | None = None
) -> list[DailySnowReading]:
    """Fetch one study plot's morning readings over the last days.

    Args:
        code: The study plot's code.
        period_days: How many days back, one of ``PERIODS``.
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.

    Returns:
        One reading per morning, each dated by the day rule. A row with a
        date that does not parse is skipped. A plot SLF lists but holds no
        recent readings for answers 404 (8 of 100 on 1 Jan 2027); it has no
        history, so this returns nothing rather than failing the backfill.

    Raises:
        ValueError: The period is not one SLF answers, or the response was
            not a JSON list.
        requests.RequestException: The request failed with anything but 404.

    """
    _check_period(period_days)
    root = (base or base_url()).rstrip("/")
    url = f"{root}/study-plot/station/{code}/measurements?period_in_days={period_days}"
    try:
        rows = _get_json(url)
    except requests.HTTPError as exc:
        if exc.response is None or exc.response.status_code != 404:
            raise
        logger.warning("SLF study-plot %s has no history (404)", code)
        return []
    readings: list[DailySnowReading] = []
    for row in rows:
        when = _parse_when(row.get("measure_date"))
        if when is None:
            logger.warning("SLF study-plot %s reading skipped: %r", code, row)
            continue
        readings.append(_study_plot_reading({**row, "station_code": code}, when))
    return readings
