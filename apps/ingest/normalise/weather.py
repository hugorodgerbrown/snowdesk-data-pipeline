"""
apps/ingest/normalise/weather.py — Pure parsing of Open-Meteo forecast responses.

Moved out of ``apps/weather/services/fetch.py`` (SNOW-1248), which keeps the
HTTP and the write. Everything here takes the ``daily`` and ``hourly`` blocks
of an Open-Meteo response and returns plain values; none of it reads a
location, a setting or the database. ``apps/ingest/backfill.py`` reads the
historical host's responses through the same functions, because the two
endpoints answer in the same shape.

Also the shape of one hour, the contract for the ``hourly`` JSON column:

  HourlyRow    one hour of one day — the shape of every entry in
               ``Weather.hourly`` and ``SourceWeather.hourly``.

Every day of the fetch window is its own row since SNOW-1337, each with its
own hourly series, so there is no forward-day shape any more.

The storm grid's forecast (SNOW-1641) has its own, hourly-only shape:

  GRID_DAILY_VARIABLES    the eleven its daily summary is derived from,
                          including the wind at 700 hPa (about 3,000 m) and
                          250 hPa (about 9,000 m); what a Previous Runs
                          request asks at lead 0.
  GRID_HOURLY_VARIABLES   what one grid point's request asks for: those
                          eleven plus the 850 hPa temperature and the
                          700 hPa humidity (SNOW-1691).
  GridHour                one parsed hour of it, timed in UTC.
  parse_grid_forecast     a response's ``hourly`` block as ``GridHour`` rows.

Open-Meteo's Previous Runs API (SNOW-1646) answers the past runs of the
same variables, each ``_previous_dayN`` series being the run ``N`` days
earlier, stitched together hour by hour:

  PREVIOUS_RUN_LEADS      the leads backfilled: 1 to 6 days.
  previous_runs_variables what one location's or grid point's request asks
                          for: the plain variables (lead 0) and the surface
                          ones at every lead.
  parse_previous_runs     a response's ``hourly`` block as hours per lead.

Two behaviours here each have their own test, because each was a bug found the
hard way: rows key off the provider's own ``daily.time`` (SNOW-466,
``daily_dates``), and a day past the model's horizon is dropped rather than
stored as null (SNOW-628, ``day_is_complete``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, TypedDict, cast


class HourlyRow(TypedDict):
    """One hour of one day, as stored in an hourly series.

    ``time`` is the provider's own ISO-8601 string with its UTC offset
    preserved — local time, not normalised to UTC, because the consumer
    wants the hour as it is experienced at the location. Every other key
    is ``None`` when Open-Meteo omitted that variable for the hour.
    """

    time: str
    temperature_2m: float | None
    snowfall: float | None
    precipitation: float | None
    wind_speed_10m: float | None
    wind_gusts_10m: float | None
    wind_direction_10m: float | None
    freezing_level_height: float | None


# The daily variables requested. Ordered as the model declares them so the
# two lists can be read against each other.
DAILY_VARIABLES = (
    "weather_code,sunrise,sunset,"
    "temperature_2m_max,temperature_2m_min,"
    "apparent_temperature_max,apparent_temperature_min,"
    "precipitation_sum,snowfall_sum,"
    "precipitation_probability_max,precipitation_hours,"
    "wind_speed_10m_max,wind_gusts_10m_max,wind_direction_10m_dominant,"
    "uv_index_max,daylight_duration,sunshine_duration"
)

# Ski-relevant hourly variables. Open-Meteo publishes no daily
# freezing-level aggregate, so the daily column is derived from this block.
HOURLY_VARIABLES = (
    "temperature_2m,snowfall,precipitation,"
    "wind_speed_10m,wind_gusts_10m,wind_direction_10m,"
    "freezing_level_height"
)

# The storm grid's daily-summary variables (SNOW-1641): the eleven every
# ``ForecastRecord`` of a grid point is derived from. No daily block: every
# daily figure the grid keeps is derived from these hours. 700 hPa is about
# 3,000 m and 250 hPa about 9,000 m: the steering wind. The Previous Runs
# request is built from this list, not the live one (SNOW-1691), so the
# backfill's request and weight stay as they were.
GRID_DAILY_VARIABLES = (
    "precipitation,snowfall,temperature_2m,freezing_level_height,"
    "wind_speed_10m,wind_direction_10m,wind_gusts_10m,"
    "wind_speed_700hPa,wind_direction_700hPa,"
    "wind_speed_250hPa,wind_direction_250hPa"
)

# The storm grid's hourly variables, exactly as requested: the daily
# summary's eleven plus, since SNOW-1691, the temperature at 850 hPa (about
# 1,500 m) and the humidity at 700 hPa (about 3,000 m), kept with the
# point's latest hours (``GridHourly``) and in no daily summary.
GRID_HOURLY_VARIABLES = (
    f"{GRID_DAILY_VARIABLES},temperature_850hPa,relative_humidity_700hPa"
)

# The keys written onto each HourlyRow, in order. Must match ``HourlyRow``
# above.
_HOURLY_FIELDS = (
    "temperature_2m",
    "snowfall",
    "precipitation",
    "wind_speed_10m",
    "wind_gusts_10m",
    "wind_direction_10m",
    "freezing_level_height",
)

# The daily scalars read via a degrade-to-None accessor. ``weather_code``,
# ``sunrise`` and ``sunset`` are absent because they are required — they are
# indexed directly and a day missing one is dropped, not stored as null.
_OPTIONAL_DAILY_FIELDS = (
    "temperature_2m_max",
    "temperature_2m_min",
    "apparent_temperature_max",
    "apparent_temperature_min",
    "precipitation_sum",
    "snowfall_sum",
    "precipitation_probability_max",
    "precipitation_hours",
    "wind_speed_10m_max",
    "wind_gusts_10m_max",
    "wind_direction_10m_dominant",
    "uv_index_max",
    "daylight_duration",
    "sunshine_duration",
)

# The fields required for a day to be storable at all. All three are
# non-null on the model, and all three are what a day past the model's
# horizon comes back missing (SNOW-628).
_REQUIRED_DAILY_FIELDS = ("weather_code", "sunrise", "sunset")


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------


def parse_dt_preserve_offset(value: str) -> datetime:
    """
    Parse an ISO-8601 datetime, preserving the original UTC offset.

    Open-Meteo returns sunrise/sunset and hourly timestamps with the
    location's own offset when ``timezone=auto`` is requested — e.g.
    ``"2026-05-01T05:32+02:00"``. The offset is deliberately **not**
    normalised to UTC: a consumer comparing "is it light yet" wants the
    hour as it is experienced at the location, not in Greenwich.

    This is the opposite of ``apps.ingest.normalise.slf.parse_dt``, which always
    normalises. Naive input is assumed UTC.

    Args:
        value: An ISO-8601 formatted datetime string.

    Returns:
        A tz-aware datetime, in the input's own offset.

    """
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed


def daily_dates(daily: dict[str, Any], location_pk: object) -> list[date]:
    """
    Parse and validate the provider's ``daily.time`` array.

    The returned dates are what every stored day is keyed off. Deriving
    them as ``observed_on + idx`` instead would attach weather to the wrong
    calendar day the moment a response came back shifted, gapped or
    reordered, and would do it silently (SNOW-466).

    Args:
        daily: The ``"daily"`` block of an Open-Meteo forecast response.
        location_pk: What to call the point (a pk or a uuid), for error messages only.

    Returns:
        The provider-supplied dates, in response order.

    Raises:
        ValueError: ``time`` is empty, or a required per-day array does not
            align 1:1 with it — a misaligned batch is rejected whole.
        KeyError: A required array is absent entirely.

    """
    dates = [date.fromisoformat(d) for d in daily["time"]]
    if not dates:
        raise ValueError(
            f"Open-Meteo forecast for location={location_pk}: empty 'time' array."
        )
    for name in _REQUIRED_DAILY_FIELDS:
        values = daily[name]
        if len(values) != len(dates):
            raise ValueError(
                f"Open-Meteo forecast for location={location_pk}: '{name}' has "
                f"{len(values)} entries but 'time' has {len(dates)} — refusing "
                f"to store misaligned data."
            )
    return dates


def day_is_complete(daily: dict[str, Any], idx: int) -> bool:
    """
    Return whether every required field carries a value for one day.

    A day beyond the backing model's horizon returns a null
    ``weather_code`` while ``sunrise``/``sunset`` stay populated, because
    those are astronomical rather than modelled. Such a day cannot be
    stored against three non-null columns, so callers drop it (SNOW-628).

    Args:
        daily: The ``"daily"`` block of an Open-Meteo forecast response.
        idx: Index of the day to check.

    Returns:
        True when all three required fields are present and non-null.

    """
    for key in _REQUIRED_DAILY_FIELDS:
        values = daily.get(key)
        if not values or idx >= len(values) or values[idx] is None:
            return False
    return True


def hourly_rows_for_day(hourly: dict[str, Any] | None, day: date) -> list[HourlyRow]:
    """
    Return one day's hourly rows from an Open-Meteo hourly block.

    Args:
        hourly: The ``"hourly"`` block — a dict of parallel arrays keyed by
            variable name, plus ``"time"`` — or None when the response
            carried none.
        day: The calendar date to filter to.

    Returns:
        One ``HourlyRow`` per matching hour, each variable None where
        Open-Meteo omitted it. Empty when there is no hourly block or no
        hour falls on ``day``.

    """
    if not hourly:
        return []
    times: list[str] = hourly.get("time", [])
    rows: list[HourlyRow] = []
    for idx, time_str in enumerate(times):
        if parse_dt_preserve_offset(time_str).date() != day:
            continue
        row: dict[str, Any] = {"time": time_str}
        for field in _HOURLY_FIELDS:
            values = hourly.get(field)
            row[field] = (
                values[idx] if values is not None and idx < len(values) else None
            )
        # Safe by construction: the dict is built from _HOURLY_FIELDS, which
        # is the same tuple HourlyRow declares, so there is nothing a
        # runtime check could catch that a drift in that tuple would not
        # already break at the model.
        rows.append(cast(HourlyRow, row))
    return rows


def daily_max_freezing_level(hourly: dict[str, Any] | None, day: date) -> float | None:
    """
    Derive a day's freezing level from its hourly values.

    Open-Meteo publishes no daily freezing-level aggregate, so the daily
    column is the maximum of the day's hourly readings — the height the
    freezing level reached, which is the figure that matters for whether
    the snowpack got wet.

    Args:
        hourly: The ``"hourly"`` block, or None.
        day: The calendar date to derive for.

    Returns:
        The day's maximum hourly freezing level in metres, or None when no
        hourly value is available for it.

    """
    values = [
        row["freezing_level_height"]
        for row in hourly_rows_for_day(hourly, day)
        if row["freezing_level_height"] is not None
    ]
    return max(values) if values else None


def daily_fields(daily: dict[str, Any], idx: int) -> dict[str, Any]:
    """
    Read one day's scalars out of the daily block.

    ``weather_code``, ``sunrise`` and ``sunset`` are indexed directly — a
    ``KeyError`` there is a genuine API-shape problem, and the caller has
    already dropped any day where they are null. Every other variable is
    read through a degrade-to-None accessor, because Open-Meteo omits some
    depending on which model backs the coordinates.

    Args:
        daily: The ``"daily"`` block of an Open-Meteo forecast response.
        idx: Index into each daily array.

    Returns:
        A mapping of column name to value.

    """

    def _optional(key: str) -> Any:
        """Return the variable at idx, or None when omitted or short."""
        values = daily.get(key)
        if values is None or idx >= len(values):
            return None
        return values[idx]

    fields: dict[str, Any] = {
        "weather_code": daily["weather_code"][idx],
        "sunrise": parse_dt_preserve_offset(daily["sunrise"][idx]),
        "sunset": parse_dt_preserve_offset(daily["sunset"][idx]),
    }
    for key in _OPTIONAL_DAILY_FIELDS:
        fields[key] = _optional(key)
    return fields


# ---------------------------------------------------------------------------
# The storm grid (SNOW-1641)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GridHour:
    """One hour of one grid point's forecast, timed in UTC.

    Each variable is None when Open-Meteo omitted it for the hour. Speeds
    are km/h, directions degrees (where the wind blows from), snowfall cm,
    precipitation mm, temperatures °C, the freezing level metres and the
    humidity per cent.
    """

    time: datetime
    precipitation: float | None = None
    snowfall: float | None = None
    temperature_2m: float | None = None
    freezing_level_height: float | None = None
    wind_speed_10m: float | None = None
    wind_direction_10m: float | None = None
    wind_gusts_10m: float | None = None
    wind_speed_700hpa: float | None = None
    wind_direction_700hpa: float | None = None
    wind_speed_250hpa: float | None = None
    wind_direction_250hpa: float | None = None
    temperature_850hpa: float | None = None
    relative_humidity_700hpa: float | None = None


# ``GridHour`` attribute → the response's hourly key. Pressure-level keys
# carry Open-Meteo's ``hPa`` spelling; the attributes are lower case.
_GRID_FIELDS = {
    variable.replace("hPa", "hpa"): variable
    for variable in GRID_HOURLY_VARIABLES.split(",")
}


def parse_grid_forecast(payload: dict[str, Any]) -> list[GridHour]:
    """Return a grid forecast response's hours, in response order.

    The request asks for ``timezone=UTC``, so each time is UTC; a naive
    time is read as UTC and an offset one converted to it, so the day an
    hour falls on is always its UTC day.

    Args:
        payload: The parsed body of one grid point's forecast request.

    Returns:
        One ``GridHour`` per entry of ``hourly.time``; each variable None
        where the response omitted it or its array ran short. Empty when
        the response carried no hourly block.

    """
    hourly = payload.get("hourly") or {}
    times: list[str] = hourly.get("time") or []
    hours: list[GridHour] = []
    for idx, time_str in enumerate(times):
        values: dict[str, Any] = {}
        for attribute, key in _GRID_FIELDS.items():
            series = hourly.get(key)
            values[attribute] = (
                series[idx] if series is not None and idx < len(series) else None
            )
        when = parse_dt_preserve_offset(time_str).astimezone(UTC)
        hours.append(GridHour(time=when, **values))
    return hours


# ---------------------------------------------------------------------------
# Previous runs (SNOW-1646)
# ---------------------------------------------------------------------------

# The leads a forecast history backfill asks for, in days. Lead 7 is skipped:
# a live run reaches six days ahead.
PREVIOUS_RUN_LEADS = (1, 2, 3, 4, 5, 6)

# The variables the Previous Runs API keeps per lead. It answers
# ``freezing_level_height_previous_dayN`` with nulls and refuses the
# pressure-level winds at any lead (probed 10 Dec 2026), so those are asked
# for at lead 0 alone.
PREVIOUS_RUN_SURFACE_VARIABLES = (
    "temperature_2m",
    "snowfall",
    "precipitation",
    "wind_speed_10m",
    "wind_gusts_10m",
    "wind_direction_10m",
)


def previous_runs_variables(*, grid: bool) -> str:
    """Return the ``hourly`` parameter of one Previous Runs request.

    The live request's own variables, for lead 0, then each surface
    variable's ``_previous_dayN`` series for every lead in
    ``PREVIOUS_RUN_LEADS``.

    Args:
        grid: True for a storm-grid point (``GRID_DAILY_VARIABLES``),
            False for a location (``HOURLY_VARIABLES``).

    Returns:
        The comma-separated variable list.

    """
    # SNOW-1691: the grid's daily eleven, not its live list. The Previous
    # Runs API refuses pressure-level variables at past leads, and the
    # live list's 850 hPa temperature and 700 hPa humidity feed no record.
    plain = GRID_DAILY_VARIABLES if grid else HOURLY_VARIABLES
    leads = [
        f"{variable}_previous_day{lead}"
        for lead in PREVIOUS_RUN_LEADS
        for variable in PREVIOUS_RUN_SURFACE_VARIABLES
    ]
    return ",".join([plain, *leads])


def _lead_of(key: str) -> tuple[str, int]:
    """Return a response key's variable and lead: ``snowfall_previous_day3`` → 3.

    Args:
        key: One key of the ``hourly`` block.

    Returns:
        The plain variable, its ``hPa`` spelt ``hpa`` as ``summarise_hours``
        reads it, and the lead in days; 0 for a key with no suffix.

    """
    variable, _, lead = key.rpartition("_previous_day")
    if variable and lead.isdigit():
        return variable.replace("hPa", "hpa"), int(lead)
    return key.replace("hPa", "hpa"), 0


def parse_previous_runs(payload: dict[str, Any]) -> dict[int, list[dict[str, Any]]]:
    """Return a Previous Runs response's hours, grouped by lead.

    Each hour is a dict keyed like ``HourlyRow`` (and, at lead 0 for a grid
    point, ``GridHour``'s pressure-level names), with ``time`` the
    response's own string, so ``summarise_hours`` reads it as it reads a
    live hour. A variable whose series is null, absent or short is None for
    the hour. An hour where every variable of its lead is None is dropped:
    the run did not reach it, so it has nothing to record.

    Args:
        payload: The parsed body of one Previous Runs request.

    Returns:
        ``{lead: [hour, ...]}`` for every lead the response carried a
        series for, each in response order. Empty when it carried no
        hourly block.

    """
    hourly = payload.get("hourly") or {}
    times: list[str] = hourly.get("time") or []
    series: dict[int, dict[str, list[Any] | None]] = {}
    for key, values in hourly.items():
        if key == "time":
            continue
        variable, lead = _lead_of(key)
        series.setdefault(lead, {})[variable] = values
    by_lead: dict[int, list[dict[str, Any]]] = {}
    for lead, variables in sorted(series.items()):
        hours: list[dict[str, Any]] = []
        for idx, time_str in enumerate(times):
            hour: dict[str, Any] = {
                variable: (
                    values[idx] if values is not None and idx < len(values) else None
                )
                for variable, values in variables.items()
            }
            if all(value is None for value in hour.values()):
                continue
            hours.append({"time": time_str, **hour})
        by_lead[lead] = hours
    return by_lead
