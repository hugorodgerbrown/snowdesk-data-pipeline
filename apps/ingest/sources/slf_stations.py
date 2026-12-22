"""
apps/ingest/sources/slf_stations.py — SLF's measuring stations and their snow depth.

SLF publishes its station network's measurements on a public JSON API
(SNOW-1725): the automatic IMIS stations, which report every half hour, and
the observer study plots, read each morning. No key; the data is CC BY 4.0,
and whatever shows it credits SLF with a link.

  fetch_snow_stations(base=None) -> list[SnowStationReading]
      Four requests — each network's station list and its latest
      measurements — merged into one reading per station: where it is, what
      kind of station it is, and the latest snow depth it reported (``HS``,
      in cm) with when, or none.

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
from dataclasses import dataclass
from datetime import datetime
from typing import Any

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


def fetch_snow_stations(base: str | None = None) -> list[SnowStationReading]:
    """Fetch every SLF station and its latest snow depth.

    Args:
        base: The API's base URL; ``SLF_MEASUREMENT_API_BASE_URL`` when
            omitted.

    Returns:
        IMIS stations first, then study plots.

    Raises:
        requests.RequestException: A request failed; nothing is returned.
        ValueError: A response was not a JSON list.

    """
    root = (base or base_url()).rstrip("/")
    readings: list[SnowStationReading] = []
    for network, path in _NETWORK_PATHS.items():
        stations = _get_json(f"{root}/{path}/stations")
        measurements = _get_json(f"{root}/{path}/measurements")
        readings.extend(parse_snow_stations(network, stations, measurements))
    logger.info("SLF measurement API: %d stations", len(readings))
    return readings
