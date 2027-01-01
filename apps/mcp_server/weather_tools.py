"""
apps/mcp_server/weather_tools.py — the public MCP server's weather tools (SNOW-1794).

Six read-only tools that give Claude the weather Snowdesk holds, in the
public catalogue beside ``get_location_weather``. Each reads a service a
page already uses, so the connector and the site never tell two stories:

* ``get_alps_week`` — the weather page's week (``cached_story``): each
  day's headline (``narrative.day_title``), the snow level and amount by
  Northern, Inner and Southern Alps (``snowfall.day_level``,
  ``narrative.amount``), snow alert days, the 3,000 m wind line, and the
  past days "per the model", with the page's link (``weather_page_url``).
  It follows the page: refused unless the ``weather_page`` flag is on for
  the account, or the account is staff (``ToolSpec.required_flag``).
* ``get_place_forecast`` — 7 days at each of a place's weather points
  (Base, Mid, Top, as ``resort_points_by_role`` chooses them), a borrowed
  forecast naming its lender (``borrowed_base``).
* ``get_measured_snow`` — daily measured new snow and depth at the SLF
  stations near a place (``resort_snow_stations``, the resort page's), as
  far back as the record goes. Switzerland only.
* ``get_forecast_accuracy`` — for each past day, the measured new snow at
  those stations beside what the forecast said 1 to 6 days before, each
  station's forecast read as the ops ``forecast_check`` reads it
  (``apps.weather.services.forecast_check``).
* ``get_forecast_changes`` — for each coming day, what each daily run
  forecast at the place's one point (``resolvers.lead_point``).
* ``get_observations`` — the field reports near a place, as the public map
  shows them (``reports_near``), with nothing about who sent them.

A place is a ``short_id`` or a resort's name (``resolvers.resolve_place``).
A ``short_id`` a resort stands at gets the resort's points in
``get_place_forecast``; in the other tools it is that exact point. Where a
place has several points and one is needed, the point in 2,000–3,000 m is
used, as the resort page's snow week does.

Every tool is a plain function plus a ``_handle_*`` adapter, as in
``apps.mcp_server.tools``. Merged into ``PUBLIC_SERVER`` by
``apps.mcp_server.protocol``.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.cache import cache
from django.db.models import Min
from django.db.models.query import prefetch_related_objects
from django.utils import timezone

from apps.locations.models import Location, ResortLocation
from apps.mcp_server import resolvers
from apps.mcp_server.tools import ToolError, ToolSpec, _optional_iso_date
from apps.observations.services.ground import reports_near
from apps.public.bulletin_panels import borrowed_base, resort_points_by_role
from apps.public.map_shared import WEATHER_PAGE_FLAG
from apps.public.templatetags.weather_tags import compass_point
from apps.weather.models import (
    ForecastRecord,
    GridPoint,
    SnowStation,
    SnowStationDay,
    Weather,
)
from apps.weather.services.forecast_check import forecast_source, read_forecasts
from apps.weather.services.nearest import NearestForecast
from apps.weather.services.snow_depth import (
    DAY_COUNTRY,
    RADIUS_KM,
    resort_snow_stations,
    swiss_today,
)
from apps.weather_site.services import narrative, snowfall
from apps.weather_site.services.links import weather_page_url
from apps.weather_site.services.story import (
    STORY_CACHE_SECONDS,
    Story,
    Wind,
    cached_story,
    latest_complete_run,
    story_cache_key,
)
from track.geo import haversine_km

logger = logging.getLogger(__name__)

# How many days a place's forecast holds, today included.
FORECAST_DAYS = 7

# The leads the accuracy tool sets beside each measured day, in days before it.
ACCURACY_LEADS: tuple[int, ...] = (1, 2, 3, 4, 5, 6)

# The accuracy tool's default window, in days ending yesterday.
ACCURACY_DEFAULT_DAYS = 7

# The longest window the measured-snow tools accept: a season, as the
# records are kept (FORECAST_RECORD_RETENTION_DAYS), plus one.
MAX_WINDOW_DAYS = 366

# For a point with no station linked to it: the nearest depth station within
# the resort page's radius and this much height of the point.
POINT_STATION_HEIGHT_M = 200

# get_observations' default and longest window, in local days, today
# included; its radius; and the most reports it returns.
OBSERVATION_DAYS = 7
MAX_OBSERVATION_DAYS = 14
OBSERVATION_RADIUS_KM = 12.0
MAX_OBSERVATIONS = 50

# What an SLF network's new-snow figure is (SNOW-1782): IMIS's is modelled
# by SNOWPACK from the measured depth, a study plot's an observer's reading.
NEW_SNOW_KIND: dict[str, str] = {
    SnowStation.Network.IMIS: "modelled",
    SnowStation.Network.STUDY_PLOT: "observed",
}

# The roles a resort's points are read in, in order, as the page lists them.
POINT_ROLES: tuple[str, ...] = (
    ResortLocation.ROLE.BASE,
    ResortLocation.ROLE.MID,
    ResortLocation.ROLE.TOP,
)

# The role a lone point is reported under, when it has none at a resort.
LONE_ROLE = "point"

# Degrees of latitude per km, for the point station's bounding box.
_DEGREES_PER_KM = 1 / 111.32

# The Alps' week payload's cache prefix; bump it when the payload changes.
_WEEK_CACHE_PREFIX = "mcp:alps-week:v1"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _resolve(place: str) -> resolvers.Place:
    """Return the place the words name, or raise the resolver's answer."""
    try:
        return resolvers.resolve_place(place)
    except resolvers.PlaceNotFound as exc:
        raise ToolError(str(exc)) from exc


def _place_json(place: resolvers.Place) -> dict[str, Any]:
    """Return a place as every weather tool names it."""
    return {
        "name": place.name,
        "country": place.country or None,
        "short_id": place.location.short_id if place.location is not None else None,
        "url": place.url,
    }


def _optional_int(
    arguments: dict[str, Any],
    key: str,
    default: int | None,
    maximum: int,
    *,
    clamp: bool = False,
) -> int | None:
    """Return ``arguments[key]`` as a whole number from 1 to ``maximum``.

    Args:
        arguments: The raw JSON-RPC ``arguments`` dict.
        key: The argument name.
        default: The value when the argument is absent.
        maximum: The largest value accepted.
        clamp: Whether a value over ``maximum`` is cut to it rather than
            refused: a window the record bounds answers what it holds.

    Returns:
        The number, or ``default``.

    Raises:
        ToolError: The value is not a whole number in range.

    """
    value = arguments.get(key)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolError(f"'{key}' must be a whole number from 1 to {maximum}.")
    if clamp and value > maximum:
        return maximum
    if not 1 <= value <= maximum:
        raise ToolError(f"'{key}' must be a whole number from 1 to {maximum}.")
    return value


def _rounded(value: float | None, places: int = 1) -> float | None:
    """Return ``value`` rounded for the answer, or None."""
    return None if value is None else round(value, places)


def _cm(value: float) -> str:
    """Return a snow figure for a summary: ``"23"``, ``"2.5"``."""
    return f"{round(value, 1):g}"


def _day_label(day: dt.date) -> str:
    """Return ``"Sat 3 Jan"`` for a summary."""
    return f"{narrative.short_day(day)} {day:%b}"


# ---------------------------------------------------------------------------
# A place's weather points (get_place_forecast, get_forecast_changes)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Point:
    """One weather point of a place, and where its forecast is read.

    ``location`` is the point itself; ``read_from`` the point whose rows
    are read, the lender's when ``source`` is a borrowed forecast.
    """

    role: str
    location: Location
    read_from: Location
    source: NearestForecast | None


def _forecast_points(
    place: resolvers.Place, today: dt.date, *, whole_resort: bool
) -> tuple[list[_Point], dict[int, list[Weather]]]:
    """Return a place's weather points and their rows from ``today``.

    A resort's points are the page's (``resort_points_by_role``); an
    uncurated resort's Base, and a lone point, borrow the nearest fetched
    forecast when they have no row of their own today, as the page does
    (``borrowed_base``). ``hourly`` is never read.

    Args:
        place: The place.
        today: The first day read.
        whole_resort: Whether a ``short_id`` a resort stands at widens to
            the resort's points (``get_place_forecast``) or stays the
            exact point (every other tool).

    Returns:
        The points, Base to Top, and each read-from point's rows by
        location id, oldest first.

    """
    resort = place.resort
    lone_role = LONE_ROLE
    if resort is not None and (whole_resort or place.location is None):
        by_role = resort_points_by_role(resort)
        borrow = not resort.curated
        lone = False
    elif place.location is not None:
        if resort is not None:
            # The exact point, named by the role it has at its resort.
            lone_role = next(
                (
                    str(role).lower()
                    for role, location in resort_points_by_role(resort).items()
                    if location.pk == place.location.pk
                ),
                LONE_ROLE,
            )
        by_role = {ResortLocation.ROLE.BASE: place.location}
        borrow = True
        lone = True
    else:
        return [], {}
    week: dict[int, list[Weather]] = defaultdict(list)
    rows = (
        Weather.objects.filter(
            location_id__in=[location.pk for location in by_role.values()]
        )
        .window(today, FORECAST_DAYS)
        .defer("hourly")
    )
    for row in rows:
        week[row.location_id].append(row)
    past: dict[int, list[Weather]] = defaultdict(list)
    source = borrowed_base(by_role, week, today, past) if borrow else None
    points: list[_Point] = []
    for role in POINT_ROLES:
        location = by_role.get(role)
        if location is None:
            continue
        point_source = source if role == ResortLocation.ROLE.BASE else None
        points.append(
            _Point(
                role=lone_role if lone else str(role).lower(),
                location=location,
                read_from=point_source.location if point_source else location,
                source=point_source,
            )
        )
    return points, week


def _point_json(point: _Point, place: resolvers.Place) -> dict[str, Any]:
    """Return one point as the forecast tools describe it."""
    location = point.location
    source = point.source
    return {
        "id": location.short_id or None,
        "role": point.role,
        "name": location.name or place.name,
        "elevation_m": (
            round(location.elevation_m) if location.elevation_m is not None else None
        ),
        "borrowed_from": (
            None
            if source is None
            else {
                "label": source.label,
                "distance_km": round(source.distance_km, 1),
                "elevation_m": source.elevation_m,
            }
        ),
    }


def _point_label(point: dict[str, Any]) -> str:
    """Return ``"Mid (2,200 m)"`` for a summary."""
    role = str(point["role"]).capitalize()
    height = point["elevation_m"]
    return f"{role} ({height:,} m)" if height is not None else role


# ---------------------------------------------------------------------------
# get_alps_week
# ---------------------------------------------------------------------------


def _mcp_scheme() -> str:
    """Return ``SITE_BASE_URL``'s scheme, the one the MCP links with."""
    return urlsplit(settings.SITE_BASE_URL).scheme or "https"


def wind_line(wind: Wind) -> str:
    """Return a day's 3,000 m wind as the weather page's Map key words it."""
    where = "where it snows" if wind.over == "snow" else "across the Alps"
    return (
        f"{compass_point(wind.direction_deg)} wind {wind.speed_kmh:.0f} km/h "
        f"at 3,000 m, {where}"
    )


def _week_days(story: Story) -> list[dict[str, Any]]:
    """Return each shown day of a run as ``get_alps_week`` tells it."""
    past = set(story.past)
    by_band = {
        band.band: {summary.day: summary for summary in band.days}
        for band in story.bands
    }
    days: list[dict[str, Any]] = []
    for day in story.shown_days:
        wind = story.wind.get(day)
        levels: dict[str, dict[str, str]] = {}
        for band, summaries in by_band.items():
            summary = summaries.get(day)
            levels[band] = {
                "level": str(snowfall.day_level(summary)),
                "amount": (
                    narrative.amount(summary)
                    if summary is not None
                    else narrative.NO_DATA
                ),
            }
        days.append(
            {
                "date": day.isoformat(),
                "past": day in past,
                "snow_alert": day not in past and bool(story.storms_on(day)),
                "heading": narrative.day_title(story, day).heading,
                "wind_line": wind_line(wind) if wind is not None else None,
                "levels": levels,
            }
        )
    return days


def _week_summary(days: list[dict[str, Any]], run: dt.date, url: str) -> str:
    """Return the Alps' week in a few lines Claude can quote."""
    lines = [f"The Alps' week, from the {run.isoformat()} forecast run:"]
    for entry in days:
        day = dt.date.fromisoformat(entry["date"])
        marks = []
        if entry["past"]:
            marks.append("past, per the model")
        if entry["snow_alert"]:
            marks.append("snow alert")
        mark = f" ({', '.join(marks)})" if marks else ""
        bands = ", ".join(
            f"{band} {level['amount']}" for band, level in entry["levels"].items()
        )
        lines.append(f"{_day_label(day)}{mark}: {entry['heading']}. Snow: {bands}.")
    lines.append(f"Weather page: {url}")
    return "\n".join(lines)


def _opening_day(
    run: dt.date, days: list[dict[str, Any]], today: dt.date | None
) -> dt.date | None:
    """Return the day the page opens on, by ``Story.opening_day``'s rule."""
    shown = [dt.date.fromisoformat(entry["date"]) for entry in days]
    past = [dt.date.fromisoformat(entry["date"]) for entry in days if entry["past"]]
    story = Story(
        run=run,
        runs=[],
        days=[day for day in shown if day not in past],
        points={},
        snow={},
        bands=[],
        past=past,
    )
    return story.opening_day(today)


def get_alps_week(*, today: dt.date | None = None) -> dict[str, Any]:
    """Return the weather page's week across the Alps.

    The latest complete run, as the page shows it: each day's headline, the
    snow level and amount by climate band, snow alert days, the 3,000 m
    wind and the past days per the model. The days are cached under a key
    built from ``story_cache_key(run)``, so a repeat call reads a small
    dict rather than unpickling the whole ``Story``.

    Args:
        today: The UTC day the page would open on; the current one when
            None. A settable-in-tests seam.

    Returns:
        ``run``, ``opening_day``, ``days``, ``weather_url`` and ``summary``.

    """
    url = weather_page_url(_mcp_scheme())
    run = latest_complete_run()
    if run is None:
        return {
            "run": None,
            "opening_day": None,
            "days": [],
            "weather_url": url,
            "summary": f"No weather forecast run has landed yet. Weather page: {url}",
        }
    key = f"{_WEEK_CACHE_PREFIX}:{story_cache_key(run)}"
    days = cache.get(key)
    if not isinstance(days, list):
        days = _week_days(cached_story(run))
        cache.set(key, days, STORY_CACHE_SECONDS)
    opening = _opening_day(run, days, today)
    return {
        "run": run.isoformat(),
        "opening_day": opening.isoformat() if opening else None,
        "days": days,
        "weather_url": url,
        "summary": _week_summary(days, run, url),
    }


def _handle_get_alps_week(arguments: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001 — the tool takes no arguments
    """Adapt the ``get_alps_week`` JSON-RPC arguments to the tool function."""
    return get_alps_week()


# ---------------------------------------------------------------------------
# get_place_forecast
# ---------------------------------------------------------------------------


def _forecast_day(day: dt.date, row: Weather | None) -> dict[str, Any]:
    """Return one day of one point's forecast; nulls with no row."""
    if row is None:
        return {
            "date": day.isoformat(),
            "snowfall_cm": None,
            "temperature_max_c": None,
            "temperature_min_c": None,
            "gust_max_kmh": None,
            "wind_direction_deg": None,
            "freezing_level_m": None,
        }
    return {
        "date": day.isoformat(),
        "snowfall_cm": _rounded(row.snowfall_sum),
        "temperature_max_c": _rounded(row.temperature_2m_max),
        "temperature_min_c": _rounded(row.temperature_2m_min),
        "gust_max_kmh": _rounded(row.wind_gusts_10m_max, 0),
        "wind_direction_deg": _rounded(row.wind_direction_10m_dominant, 0),
        "freezing_level_m": _rounded(row.freezing_level_height, 0),
    }


def get_place_forecast(place: str, *, today: dt.date | None = None) -> dict[str, Any]:
    """Return 7 days of forecast at each of a place's weather points.

    Args:
        place: A ``short_id`` or a resort's name.
        today: The first day; the local date when None. A test seam.

    Returns:
        ``place``, ``points`` (each with its 7 ``days``) and ``summary``.

    Raises:
        ToolError: The words name no resort or public point.

    """
    resolved = _resolve(place)
    today = today or timezone.localdate()
    points, week = _forecast_points(resolved, today, whole_resort=True)
    dates = [today + dt.timedelta(days=n) for n in range(FORECAST_DAYS)]
    answered: list[dict[str, Any]] = []
    for point in points:
        by_day = {row.observed_on: row for row in week.get(point.read_from.pk, [])}
        answered.append(
            {
                **_point_json(point, resolved),
                "days": [_forecast_day(day, by_day.get(day)) for day in dates],
            }
        )
    return {
        "place": _place_json(resolved),
        "points": answered,
        "summary": _place_forecast_summary(resolved, today, answered),
    }


def _place_forecast_summary(
    place: resolvers.Place, today: dt.date, points: list[dict[str, Any]]
) -> str:
    """Return a place's week of snow, point by point, in a line."""
    if not points:
        return f"{place.name} has no weather point."
    parts = []
    for point in points:
        known = [
            d["snowfall_cm"] for d in point["days"] if d["snowfall_cm"] is not None
        ]
        snow = f"{_cm(sum(known))} cm of snow" if known else "no forecast held"
        lender = point["borrowed_from"]
        borrowed = f", borrowed from {lender['label']}" if lender else ""
        parts.append(f"{_point_label(point)} {snow}{borrowed}")
    return f"{place.name}, 7 days from {today.isoformat()}: " + "; ".join(parts) + "."


def _handle_get_place_forecast(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_place_forecast`` JSON-RPC arguments to the tool function."""
    return get_place_forecast(_require_place(arguments))


def _require_place(arguments: dict[str, Any]) -> str:
    """Return the ``place`` argument, or raise ToolError."""
    value = arguments.get("place")
    if not isinstance(value, str) or not value.strip():
        raise ToolError(
            "'place' is required: a resort's name, or a location's short_id."
        )
    return value


# ---------------------------------------------------------------------------
# Measured snow: the stations (get_measured_snow, get_forecast_accuracy)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Stations:
    """The SLF stations a place's measured snow is read at, or why none.

    ``reason`` is ``"outside_switzerland"`` or ``"no_station"`` with no
    stations, else None. ``distances`` are each station's from the place,
    in km, parallel to ``stations``.
    """

    stations: list[SnowStation]
    distances: list[float]
    reason: str | None


def _point_station(location: Location) -> tuple[SnowStation, float] | None:
    """Return the station a point's measured snow is read at, and its distance.

    The station linked to the point (SNOW-1726), else the nearest Swiss
    depth station within ``RADIUS_KM`` and ``POINT_STATION_HEIGHT_M`` of
    the point's height. A point of unknown height matches only a linked
    station.
    """
    stations = SnowStation.objects.depth_capable().filter(country=DAY_COUNTRY)
    linked = stations.filter(location=location).order_by("network", "code").first()
    if linked is not None:
        distance = haversine_km(
            location.latitude, location.longitude, linked.latitude, linked.longitude
        )
        return linked, distance
    if location.elevation_m is None:
        return None
    lat_span = RADIUS_KM * _DEGREES_PER_KM
    lon_span = lat_span / max(0.1, math.cos(math.radians(location.latitude)))
    candidates = stations.within_box(
        location.latitude - lat_span,
        location.longitude - lon_span,
        location.latitude + lat_span,
        location.longitude + lon_span,
    ).filter(
        elevation_m__gte=location.elevation_m - POINT_STATION_HEIGHT_M,
        elevation_m__lte=location.elevation_m + POINT_STATION_HEIGHT_M,
    )
    best: tuple[SnowStation, float] | None = None
    for station in candidates:
        distance = haversine_km(
            location.latitude, location.longitude, station.latitude, station.longitude
        )
        if distance <= RADIUS_KM and (best is None or distance < best[1]):
            best = (station, distance)
    return best


def _place_stations(place: resolvers.Place, now: dt.datetime) -> _Stations:
    """Return the stations a place's measured snow is read at.

    A resort named by name reads the resort page's stations
    (``resort_snow_stations``: within ``RADIUS_KM``, inside its heights,
    reported within 36 hours); a point reads ``_point_station``.
    """
    if place.country != DAY_COUNTRY:
        return _Stations([], [], "outside_switzerland")
    if place.location is None and place.resort is not None:
        near = resort_snow_stations(place.resort, now)
        stations = [entry.station for entry in near]
        distances = [entry.distance_km for entry in near]
    elif place.location is not None:
        found = _point_station(place.location)
        stations = [found[0]] if found else []
        distances = [found[1]] if found else []
    else:
        stations, distances = [], []
    return _Stations(stations, distances, None if stations else "no_station")


def _no_stations_summary(place: resolvers.Place, reason: str | None) -> str:
    """Return why a place has no measured snow."""
    if reason == "outside_switzerland":
        return (
            f"Snowdesk holds measured snow only in Switzerland, from SLF's "
            f"stations; {place.name} is not in Switzerland."
        )
    return (
        f"No SLF station that measures snow on the ground is near {place.name} "
        f"(within {RADIUS_KM:g} km and its heights), so no measured snow is held."
    )


def _station_json(station: SnowStation, distance_km: float) -> dict[str, Any]:
    """Return one station as the measured-snow tools name it."""
    return {
        "name": station.label,
        "network": station.network,
        "code": station.code,
        "elevation_m": round(station.elevation_m),
        "distance_km": round(distance_km, 1),
        "new_snow": NEW_SNOW_KIND.get(station.network, "measured"),
    }


def _record_start() -> dt.date | None:
    """Return the first day of the measured record, or None with none held."""
    start: dt.date | None = SnowStationDay.objects.aggregate(first=Min("day"))["first"]
    return start


def _span(start: dt.date, end: dt.date) -> list[dt.date]:
    """Return every day from ``start`` to ``end``, both included."""
    return [start + dt.timedelta(days=n) for n in range((end - start).days + 1)]


# ---------------------------------------------------------------------------
# get_measured_snow
# ---------------------------------------------------------------------------


def get_measured_snow(
    place: str,
    days: int | None = None,
    *,
    today: dt.date | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Return daily measured new snow and depth at the SLF stations near a place.

    Args:
        place: A ``short_id`` or a resort's name.
        days: The last N days only; every day from the record's first when
            None.
        today: The last day; today in Europe/Zurich when None. A test seam.
        now: When "reported recently" is measured from. A test seam.

    Returns:
        ``place``, ``record_starts``, ``from``, ``to``, ``stations`` (each
        with its ``days``, a null for a day with no reading), ``reason``
        when there are no stations, and ``summary``.

    Raises:
        ToolError: The words name no resort or public point.

    """
    resolved = _resolve(place)
    today = today or swiss_today()
    found = _place_stations(resolved, now or timezone.now())
    base: dict[str, Any] = {"place": _place_json(resolved)}
    if not found.stations:
        return {
            **base,
            "stations": [],
            "reason": found.reason,
            "summary": _no_stations_summary(resolved, found.reason),
        }
    record_start = _record_start()
    start = record_start or today
    if days is not None:
        start = max(start, today - dt.timedelta(days=min(days, MAX_WINDOW_DAYS) - 1))
    rows = SnowStationDay.objects.filter(
        station__in=found.stations, day__gte=start, day__lte=today
    ).only("station_id", "day", "new_snow_cm", "snow_depth_cm")
    held: dict[tuple[int, dt.date], SnowStationDay] = {
        (row.station_id, row.day): row for row in rows
    }
    dates = _span(start, today)
    stations: list[dict[str, Any]] = []
    for station, distance in zip(found.stations, found.distances, strict=True):
        station_days = []
        for day in dates:
            row = held.get((station.pk, day))
            station_days.append(
                {
                    "date": day.isoformat(),
                    "new_snow_cm": _rounded(row.new_snow_cm) if row else None,
                    "snow_depth_cm": _rounded(row.snow_depth_cm) if row else None,
                }
            )
        stations.append({**_station_json(station, distance), "days": station_days})
    return {
        **base,
        "record_starts": record_start.isoformat() if record_start else None,
        "from": start.isoformat(),
        "to": today.isoformat(),
        "stations": stations,
        "reason": None,
        "summary": _measured_summary(resolved, stations, record_start),
    }


def _measured_summary(
    place: resolvers.Place,
    stations: list[dict[str, Any]],
    record_start: dt.date | None,
) -> str:
    """Return each station's new snow and latest depth in a line."""
    if record_start is None:
        return f"No measured days are held yet for the stations near {place.name}."
    if not stations[0]["days"]:
        # The record starts after the window ends: nothing to tell yet.
        return (
            f"No measured days are held yet for the stations near {place.name}; "
            f"the record starts {record_start.isoformat()}."
        )
    parts = []
    for station in stations:
        new = [
            d["new_snow_cm"] for d in station["days"] if d["new_snow_cm"] is not None
        ]
        depths = [d for d in station["days"] if d["snow_depth_cm"] is not None]
        latest = (
            f", {_cm(depths[-1]['snow_depth_cm'])} cm deep on {depths[-1]['date']}"
            if depths
            else ""
        )
        name = (
            f"{station['name']} ({station['elevation_m']:,} m, "
            f"{station['distance_km']:g} km)"
        )
        if not new:
            parts.append(f"{name}: no new snow measurement is held for these days")
            continue
        parts.append(
            f"{name}: {_cm(sum(new))} cm new snow "
            f"({station['new_snow']}) over {len(new)} day(s) held{latest}"
        )
    return (
        f"Measured snow near {place.name} since {stations[0]['days'][0]['date']} "
        f"(the record starts {record_start.isoformat()}): " + "; ".join(parts) + "."
    )


def _handle_get_measured_snow(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_measured_snow`` JSON-RPC arguments to the tool function."""
    place = _require_place(arguments)
    days = _optional_int(arguments, "days", None, MAX_WINDOW_DAYS, clamp=True)
    return get_measured_snow(place, days)


# ---------------------------------------------------------------------------
# get_forecast_accuracy
# ---------------------------------------------------------------------------


def get_forecast_accuracy(
    place: str,
    days: int = ACCURACY_DEFAULT_DAYS,
    *,
    today: dt.date | None = None,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Return measured new snow beside what was forecast 1 to 6 days before.

    The ``days`` days ending yesterday (today's measurement is still
    running), at the stations ``get_measured_snow`` reads. Each station's
    forecast is read as ``forecast_check`` reads it: its linked weather
    point, else the nearest grid point, which the answer names. Live
    records only; a missing record is null.

    Args:
        place: A ``short_id`` or a resort's name.
        days: How many days, ending yesterday.
        today: Today in Europe/Zurich when None. A test seam.
        now: When "reported recently" is measured from. A test seam.

    Returns:
        ``place``, ``record_starts``, ``from``, ``to``, ``stations`` (each
        with ``forecast_from``, its ``days`` and per-lead ``totals``),
        ``reason`` when there are no stations, and ``summary``.

    Raises:
        ToolError: The words name no resort or public point.

    """
    resolved = _resolve(place)
    today = today or swiss_today()
    found = _place_stations(resolved, now or timezone.now())
    base: dict[str, Any] = {"place": _place_json(resolved)}
    if not found.stations:
        return {
            **base,
            "stations": [],
            "reason": found.reason,
            "summary": _no_stations_summary(resolved, found.reason),
        }
    end = today - dt.timedelta(days=1)
    asked = end - dt.timedelta(days=min(days, MAX_WINDOW_DAYS) - 1)
    record_start = _record_start()
    start = max(asked, record_start) if record_start else asked
    dates = _span(start, end) if start <= end else []
    rows = SnowStationDay.objects.filter(
        station__in=found.stations, day__gte=start, day__lte=end
    ).only("station_id", "day", "new_snow_cm")
    measured = {(row.station_id, row.day): row.new_snow_cm for row in rows}
    prefetch_related_objects(found.stations, "location")
    grid_points: list[GridPoint] = []
    if any(station.location_id is None for station in found.stations):
        grid_points = list(
            GridPoint.objects.in_country(DAY_COUNTRY).only(
                "id", "latitude", "longitude"
            )
        )
    sources = [forecast_source(station, grid_points) for station in found.stations]
    forecasts = read_forecasts(
        dates, (src[0] for src in sources if src), ACCURACY_LEADS
    )
    stations = [
        _accuracy_station(station, distance, source, dates, measured, forecasts)
        for station, distance, source in zip(
            found.stations, found.distances, sources, strict=True
        )
    ]
    shortened = record_start is not None and asked < record_start
    return {
        **base,
        "record_starts": record_start.isoformat() if record_start else None,
        "from": start.isoformat(),
        "to": end.isoformat(),
        "stations": stations,
        "reason": None,
        "summary": _accuracy_summary(
            resolved, stations, len(dates), record_start if shortened else None
        ),
    }


def _accuracy_station(
    station: SnowStation,
    distance: float,
    source: tuple[tuple[str, int], dict[str, Any]] | None,
    dates: list[dt.date],
    measured: dict[tuple[int, dt.date], float | None],
    forecasts: dict[tuple[str, int, dt.date, int], float | None],
) -> dict[str, Any]:
    """Return one station's days of measured snow beside its forecasts."""
    totals = {
        str(lead): {"measured_cm": 0.0, "forecast_cm": 0.0, "days": 0}
        for lead in ACCURACY_LEADS
    }
    station_days = []
    for day in dates:
        new_snow = measured.get((station.pk, day))
        leads: dict[str, float | None] = {}
        for lead in ACCURACY_LEADS:
            forecast = forecasts.get((*source[0], day, lead)) if source else None
            leads[str(lead)] = _rounded(forecast)
            if forecast is not None and new_snow is not None:
                total = totals[str(lead)]
                total["measured_cm"] += new_snow
                total["forecast_cm"] += forecast
                total["days"] += 1
        station_days.append(
            {
                "date": day.isoformat(),
                "measured_cm": _rounded(new_snow),
                "forecast_cm": leads,
            }
        )
    for total in totals.values():
        total["measured_cm"] = round(total["measured_cm"], 1)
        total["forecast_cm"] = round(total["forecast_cm"], 1)
    return {
        **_station_json(station, distance),
        "forecast_from": source[1] if source else None,
        "days": station_days,
        "totals": totals,
    }


def _lead_phrase(lead: str, total: dict[str, Any]) -> str:
    """Return ``"22 forecast 3 days out"``, with its days when it lacks some."""
    unit = "day" if lead == "1" else "days"
    return (
        f"{_cm(total['forecast_cm'])} forecast {lead} {unit} out "
        f"(against {_cm(total['measured_cm'])} measured on {total['days']} day(s))"
    )


def _accuracy_summary(
    place: resolvers.Place,
    stations: list[dict[str, Any]],
    day_count: int,
    record_start: dt.date | None,
) -> str:
    """Return, per station, measured snow beside each lead's forecast."""
    parts = []
    for station in stations:
        leads = [
            _lead_phrase(lead, total)
            for lead, total in station["totals"].items()
            if total["days"]
        ]
        measured = [
            d["measured_cm"] for d in station["days"] if d["measured_cm"] is not None
        ]
        name = f"{station['name']} ({station['elevation_m']:,} m)"
        if not measured:
            parts.append(f"{name}: no measurement is held for these days")
            continue
        head = f"{name}: {_cm(sum(measured))} cm measured"
        parts.append(f"{head}; " + ", ".join(leads) if leads else head)
    note = (
        f" The record starts {record_start.isoformat()}, so the window is shorter."
        if record_start
        else ""
    )
    return (
        f"Forecast against measured snow near {place.name}, the last "
        f"{day_count} day(s) to yesterday: " + "; ".join(parts) + "." + note
    )


def _handle_get_forecast_accuracy(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_forecast_accuracy`` JSON-RPC arguments to the tool function."""
    place = _require_place(arguments)
    days = _optional_int(
        arguments, "days", ACCURACY_DEFAULT_DAYS, MAX_WINDOW_DAYS, clamp=True
    )
    return get_forecast_accuracy(place, days or ACCURACY_DEFAULT_DAYS)


# ---------------------------------------------------------------------------
# get_forecast_changes
# ---------------------------------------------------------------------------


def get_forecast_changes(
    place: str, date: dt.date | None = None, *, today: dt.date | None = None
) -> dict[str, Any]:
    """Return how the forecast for each coming day changed as it got closer.

    At the place's one point (``resolvers.lead_point``: the point in
    2,000–3,000 m, else Top, else the highest), read from its lender when
    the point borrows. For each day, every live run that forecast it,
    earliest first, with how many days before it was made.

    Args:
        place: A ``short_id`` or a resort's name.
        date: One coming day, from today to today + 6; every one when None.
        today: The local date when None. A test seam.

    Returns:
        ``place``, ``point``, ``days`` (each with its ``runs``) and
        ``summary``.

    Raises:
        ToolError: The words name no place, or ``date`` is out of range.

    """
    today = today or timezone.localdate()
    last = today + dt.timedelta(days=FORECAST_DAYS - 1)
    if date is not None and not today <= date <= last:
        raise ToolError(
            f"'date' must be a coming day, from {today.isoformat()} to "
            f"{last.isoformat()}."
        )
    resolved = _resolve(place)
    points, _week = _forecast_points(resolved, today, whole_resort=False)
    dates = [date] if date is not None else _span(today, last)
    if not points:
        return {
            "place": _place_json(resolved),
            "point": None,
            "days": [],
            "summary": f"{resolved.name} has no weather point.",
        }
    point = points[
        resolvers.lead_point([(p.role, _elevation(p.location)) for p in points])
    ]
    records = (
        ForecastRecord.objects.filter(
            location=point.read_from,
            observed_on__in=dates,
            source=ForecastRecord.Source.LIVE,
        )
        .order_by("observed_on", "forecast_on")
        .only("observed_on", "forecast_on", "lead_days", "snowfall_cm")
    )
    runs: dict[dt.date, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        runs[record.observed_on].append(
            {
                "forecast_on": record.forecast_on.isoformat(),
                "days_before": record.lead_days,
                "snowfall_cm": _rounded(record.snowfall_cm),
            }
        )
    answered = [{"date": day.isoformat(), "runs": runs.get(day, [])} for day in dates]
    point_json = _point_json(point, resolved)
    return {
        "place": _place_json(resolved),
        "point": point_json,
        "days": answered,
        "summary": _changes_summary(resolved, point_json, answered),
    }


def _elevation(location: Location) -> int | None:
    """Return a point's height in whole metres, or None."""
    return round(location.elevation_m) if location.elevation_m is not None else None


def _changes_summary(
    place: resolvers.Place, point: dict[str, Any], days: list[dict[str, Any]]
) -> str:
    """Return each day's forecasts, earliest run first, in a line."""
    parts = []
    for entry in days:
        day = _day_label(dt.date.fromisoformat(entry["date"]))
        runs = [run for run in entry["runs"] if run["snowfall_cm"] is not None]
        if not runs:
            parts.append(f"{day}: no forecast held")
            continue
        amounts = [_cm(run["snowfall_cm"]) for run in runs]
        leads = [str(run["days_before"]) for run in runs]
        if len(runs) == 1:
            parts.append(f"{day}: {amounts[0]} cm at {leads[0]} days out")
        else:
            parts.append(
                f"{day}: {', '.join(amounts[:-1])}, then {amounts[-1]} cm at "
                f"{', '.join(leads[:-1])} and {leads[-1]} days out"
            )
    lender = point["borrowed_from"]
    borrowed = f", borrowed from {lender['label']}" if lender else ""
    return (
        f"How the forecast changed at {place.name}, {_point_label(point)}"
        f"{borrowed}: " + "; ".join(parts) + "."
    )


def _handle_get_forecast_changes(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_forecast_changes`` JSON-RPC arguments to the tool function."""
    place = _require_place(arguments)
    return get_forecast_changes(place, _optional_iso_date(arguments, "date"))


# ---------------------------------------------------------------------------
# get_observations
# ---------------------------------------------------------------------------


def get_observations(
    place: str, days: int = OBSERVATION_DAYS, *, today: dt.date | None = None
) -> dict[str, Any]:
    """Return the field reports near a place, as the public map shows them.

    The last ``days`` local days, today included, within
    ``OBSERVATION_RADIUS_KM``, at most ``MAX_OBSERVATIONS``, newest first.
    Each report carries only its types, family, time, region and its
    coordinate rounded to 3 dp, with the distance measured from that: no
    user, trip, GPS fix, accuracy radius, submission id or what3words.

    Args:
        place: A ``short_id`` or a resort's name.
        days: How many local days, today included.
        today: The local date when None. A test seam.

    Returns:
        ``place``, ``days``, ``radius_km``, ``reports``, ``count`` and
        ``summary``.

    Raises:
        ToolError: The words name no place, or it has no coordinate.

    """
    resolved = _resolve(place)
    coordinates = resolved.coordinates
    if coordinates is None:
        raise ToolError(f"{resolved.name} has no position to look near.")
    today = today or timezone.localdate()
    near = reports_near(
        *coordinates,
        days=days,
        radius_km=OBSERVATION_RADIUS_KM,
        limit=MAX_OBSERVATIONS,
        today=today,
    )
    reports = [
        {
            "types": list(entry.types),
            "type_labels": list(entry.report.labels),
            "family": entry.report.family,
            "observed_at": entry.report.observed_at.isoformat(),
            "observed_on": timezone.localdate(entry.report.observed_at).isoformat(),
            "region_id": entry.region_id,
            "region_name": entry.region_name,
            "latitude": entry.latitude,
            "longitude": entry.longitude,
            "distance_km": entry.distance_km,
        }
        for entry in near
    ]
    return {
        "place": _place_json(resolved),
        "days": days,
        "radius_km": OBSERVATION_RADIUS_KM,
        "reports": reports,
        "count": len(reports),
        "summary": _observations_summary(resolved, days, reports),
    }


def _observations_summary(
    place: resolvers.Place, days: int, reports: list[dict[str, Any]]
) -> str:
    """Return the reports near a place in a line."""
    where = f"within {OBSERVATION_RADIUS_KM:g} km of {place.name}"
    if not reports:
        return f"No field reports {where} in the last {days} day(s)."
    listed = "; ".join(
        f"{', '.join(report['type_labels'])} on {report['observed_on']}, "
        f"{report['distance_km']:g} km away"
        for report in reports[:10]
    )
    more = f" and {len(reports) - 10} more" if len(reports) > 10 else ""
    return (
        f"{len(reports)} field report(s) {where} in the last {days} day(s): "
        f"{listed}{more}."
    )


def _handle_get_observations(arguments: dict[str, Any]) -> dict[str, Any]:
    """Adapt the ``get_observations`` JSON-RPC arguments to the tool function."""
    place = _require_place(arguments)
    days = _optional_int(arguments, "days", OBSERVATION_DAYS, MAX_OBSERVATION_DAYS)
    return get_observations(place, days or OBSERVATION_DAYS)


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

_PLACE_SCHEMA: dict[str, Any] = {
    "type": "string",
    "description": (
        "A resort's name (e.g. 'Verbier'), or a location's short_id from "
        "list_locations_in_region or a /weather/<short_id>/ URL."
    ),
}

WEATHER_TOOLS: dict[str, ToolSpec] = {
    "get_alps_week": ToolSpec(
        name="get_alps_week",
        description=(
            "The weather across the Alps this week, as Snowdesk's weather page "
            "shows it: for each day its headline, the snow in the Northern, "
            "Inner and Southern Alps (level none, light, moderate or heavy, "
            "and the amount: a cm range, dry, rain or no data), whether it is "
            "a snow alert day, and the wind at 3,000 m. The first days are "
            "past days, per the model ('past': true). Links to the page. Only "
            "for accounts the weather page is open to."
        ),
        input_schema={"type": "object", "properties": {}},
        handler=_handle_get_alps_week,
        required_flag=WEATHER_PAGE_FLAG,
    ),
    "get_place_forecast": ToolSpec(
        name="get_place_forecast",
        description=(
            "7-day forecast at each of a place's weather points (Base, Mid "
            "and Top, where they exist) in one call: each day's snowfall, "
            "high and low temperature, strongest gust, the day's prevailing "
            "wind direction, and freezing level. A point with no forecast of "
            "its own borrows the nearest one and names it in 'borrowed_from'."
        ),
        input_schema={
            "type": "object",
            "properties": {"place": _PLACE_SCHEMA},
            "required": ["place"],
        },
        handler=_handle_get_place_forecast,
    ),
    "get_measured_snow": ToolSpec(
        name="get_measured_snow",
        description=(
            "Measured snow near a place: each day's new snow and snow depth "
            "at the SLF stations near it, with each station's name, height "
            "and distance, since the record began (the answer gives its "
            "start date) to today, or the last 'days' days. A day with no "
            "reading is null. "
            "IMIS new snow is modelled from the measured depth; study plots "
            "are an observer's. Switzerland only: elsewhere it says no "
            "measurements are held."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "place": _PLACE_SCHEMA,
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "Only the last N days. Default: the whole record; "
                        "more than it holds returns what it holds."
                    ),
                },
            },
            "required": ["place"],
        },
        handler=_handle_get_measured_snow,
    ),
    "get_forecast_accuracy": ToolSpec(
        name="get_forecast_accuracy",
        description=(
            "How good the snow forecast has been near a place: for each past "
            "day, the new snow measured at the SLF stations near it beside "
            "what the forecast said 1 to 6 days before ('forecast_cm' by "
            "days ahead, null where none was kept), with totals per lead. "
            "Each station's forecast is its weather point's, or the nearest "
            "grid point's, named in 'forecast_from'. Switzerland only."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "place": _PLACE_SCHEMA,
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "description": (
                        "How many days, ending yesterday. Default 7; a longer "
                        "ask stops at the record's start, which the answer names."
                    ),
                },
            },
            "required": ["place"],
        },
        handler=_handle_get_forecast_accuracy,
    ),
    "get_forecast_changes": ToolSpec(
        name="get_forecast_changes",
        description=(
            "How the snow forecast for a coming day changed as the day got "
            "closer: each daily run's snowfall for the day and how many days "
            "before it was made, earliest first. At the place's point in "
            "2,000–3,000 m (else its top). One day, or every day of the "
            "coming week."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "place": _PLACE_SCHEMA,
                "date": {
                    "type": "string",
                    "description": (
                        "ISO date (YYYY-MM-DD) from today to today + 6. "
                        "Default: every coming day."
                    ),
                },
            },
            "required": ["place"],
        },
        handler=_handle_get_forecast_changes,
    ),
    "get_observations": ToolSpec(
        name="get_observations",
        description=(
            "Field observations people reported near a place (within 12 km), "
            "as Snowdesk's public map shows them: what was seen (e.g. "
            "whumpfing, powder), when, the region and roughly where "
            "(coordinates to about 100 m). Nothing about who reported it. "
            "The last 7 days by default, at most 14; at most 50 reports."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "place": _PLACE_SCHEMA,
                "days": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_OBSERVATION_DAYS,
                    "description": "How many days back, today included. Default 7.",
                },
            },
            "required": ["place"],
        },
        handler=_handle_get_observations,
    ),
}
