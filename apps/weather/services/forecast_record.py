"""
apps/weather/services/forecast_record.py — Keep a slim record of each run (SNOW-1640).

``Weather`` keeps only the latest forecast for a day, so what the forecast
said four days before a storm is gone by the time the storm arrives. This
module keeps a few numbers from every run instead, enough to measure a
storm's lead time and persistence after the fact:

  summarise_hours(day, hours)
      Pure: one day's hours reduced to the record's scalars, including the
      700 and 250 hPa winds where the hours carry them (SNOW-1641) and the
      day's high temperature and highest freezing level (SNOW-1664).
      Shared by both kinds of record.

  hour_rain_mm(precipitation, snowfall), window_rain(rain, freezing)
      Pure: one hour's rain, and a window's rain and lowest freezing level,
      rounded once (SNOW-1697). Shared with the weather map's hourly rain
      rings, so a window that is one UTC day equals its record.

  summarise_day(row)
      Pure: one ``Weather`` row's day reduced to the record's scalars —
      ``summarise_hours`` over its hourly series, with snowfall, minimum
      and maximum temperature and gust read from the row's daily fields.

  record_forecast(location, applied_rows)
      Write (or refine) one ``ForecastRecord`` per day the fetch just
      applied. Called by ``fetch_station_task`` in its own transaction.

  record_grid_forecast(point, hours, forecast_on)
      Write (or refine) one ``ForecastRecord`` per UTC day of a storm-grid
      point's week (SNOW-1641). Called by ``fetch_grid_point_task`` in its
      own transaction.

  record_grid_hours(point, hours, forecast_on)
      Keep a storm-grid point's latest usable run hour by hour, as its one
      ``GridHourly`` row (SNOW-1691). Called by ``fetch_grid_point_task``
      in the same transaction as ``record_grid_forecast``.

  record_backfilled_forecast(owner, parsed, start, end)
      Insert one ``source=BACKFILL`` record per (run, day) that the
      Previous Runs API returned hours for (SNOW-1646), never touching a
      record already held. Called by ``backfill_forecast_history_task`` in
      its own transaction.

  prune_forecast_records(*, commit)
      Delete every live record whose run is older than a year, across
      every location — including one no longer fetched. A backfilled
      record is kept for good (SNOW-1646). Called by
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

**The grid's day is a UTC day** (SNOW-1641). Its forecast is asked for in
UTC, and every daily figure, snowfall, minimum and maximum temperature
and gust included, is derived from that day's hours: snowfall is their sum. A day
with no hours writes no record. The pressure-level winds are the day's
strongest speed and its speed-weighted main direction, as at 10 m.

**A grid point's hours are replaced, not kept** (SNOW-1691). One
``GridHourly`` row per point holds one run's hours. A newer or same-day run
replaces it; an older run never does. A reply is complete when it holds
every hour of the ``GRID_FORECAST_DAYS`` days from its run; a partial one
never replaces a complete week, whatever its run, but is stored when the
point has no row or only a partial one. An empty reply writes nothing.

**A backfilled record** (SNOW-1646) is summarised from its hours alone,
snowfall included, by ``summarise_hours``, a location's on its local day
and a grid point's on its UTC day. Its run is ``observed_on`` less its
lead: a lead-N value is the run N × 24 hours earlier. Leads 1 to 6 carry
no freezing level and no pressure-level wind, because the Previous Runs
API keeps none; lead 0 carries what the live request asks for.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from django.db import IntegrityError, transaction

from apps.ingest.public import GRID_FORECAST_DAYS, GridHour, parse_dt_preserve_offset
from apps.locations.models import Location, ResortLocation
from apps.regions.models import Resort
from apps.weather.models import ForecastRecord, GridHourly, GridPoint, Weather
from apps.weather.services.day_strips import SNOW_CM_PER_MM

logger = logging.getLogger(__name__)

# The owner of a record: a location or a storm-grid point.
Owner = Location | GridPoint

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
    wind_speed_700_kmh: float | None = None
    wind_direction_700_deg: float | None = None
    wind_speed_250_kmh: float | None = None
    wind_direction_250_deg: float | None = None
    temperature_max_c: float | None = None
    freezing_level_max_m: float | None = None


# The days a grid point's run covers: today and the six after it.
GRID_RECORD_DAYS = 7

Hour = Mapping[str, Any]


def _hours(hourly: Any) -> list[dict[str, Any]]:
    """Return the hourly series as a list of dicts, or empty when there is none."""
    if not isinstance(hourly, list):
        return []
    return [hour for hour in hourly if isinstance(hour, dict)]


def _hour_day(value: Any) -> datetime.date | None:
    """Return the calendar day an hour's ``time`` falls on, in its own offset.

    Args:
        value: An ISO-8601 string (a ``Weather`` row's hour, local time) or
            a datetime (a ``GridHour``, UTC).

    Returns:
        The day, or None when the hour carries no time.

    """
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, str):
        return parse_dt_preserve_offset(value).date()
    return None


def _values(hours: Sequence[Hour], key: str) -> list[float]:
    """Return the hours' non-null values of one variable."""
    return [hour[key] for hour in hours if hour.get(key) is not None]


def hour_rain_mm(precipitation: float | None, snowfall: float | None) -> float | None:
    """Return one hour's rain: its precipitation less the water its snow accounts for.

    Args:
        precipitation: The hour's precipitation, in mm, or None.
        snowfall: The hour's snowfall, in cm, or None (no snow water).

    Returns:
        The rain in mm, never below zero; None when the hour has no
        precipitation figure.

    """
    if precipitation is None:
        return None
    return max(0.0, precipitation - (snowfall or 0.0) / SNOW_CM_PER_MM)


def window_rain(
    rain: Iterable[float | None], freezing: Iterable[float | None]
) -> tuple[float | None, float | None]:
    """Return a window's rain and its lowest freezing level (SNOW-1697).

    Shared by a day's record (``_rain_mm``) and the weather map's rolling
    hourly windows, so both round alike: the hours' rain is summed in time
    order and rounded once to 2 dp.

    Args:
        rain: Each hour's rain, from ``hour_rain_mm``, in time order; None
            where the hour has no precipitation figure.
        freezing: Each hour's freezing level, in metres; None where missing.

    Returns:
        ``(rain_mm, freezing_level_min_m)``: the rain None when no hour has
        a figure, the level None when no hour has a reading.

    """
    total = 0.0
    seen = False
    for mm in rain:
        if mm is None:
            continue
        seen = True
        total += mm
    levels = [level for level in freezing if level is not None]
    return (
        round(total, 2) if seen else None,
        min(levels) if levels else None,
    )


def _rain_mm(hours: Sequence[Hour]) -> float | None:
    """Return the day's rain: precipitation less the water its snow accounts for.

    Args:
        hours: The day's hourly entries.

    Returns:
        The total in mm, or None when no hour has a precipitation figure.

    """
    rain, _level = window_rain(
        (
            hour_rain_mm(hour.get("precipitation"), hour.get("snowfall"))
            for hour in hours
        ),
        (),
    )
    return rain


def _freezing_level_min(hours: Sequence[Hour]) -> float | None:
    """Return the day's lowest hourly freezing level, or None when no hour has one."""
    levels = _values(hours, "freezing_level_height")
    return min(levels) if levels else None


def _wind_direction(
    hours: Sequence[Hour],
    direction_key: str = "wind_direction_10m",
    speed_key: str = "wind_speed_10m",
) -> float | None:
    """Return the speed-weighted vector mean of the hourly wind directions.

    A direction is where the wind blows from, in degrees. Each hour is a
    vector of its speed along its direction; the mean is the direction of
    their sum, so 350° and 10° average to 0°, not 180°.

    Args:
        hours: The day's hourly entries.
        direction_key: The hourly direction variable: 10 m by default, or
            a pressure level's (SNOW-1641).
        speed_key: The matching hourly speed variable.

    Returns:
        The direction in ``[0, 360)``, or None when no hour has both a
        direction and a speed above zero, or when the vectors cancel.

    """
    east = north = 0.0
    seen = False
    for hour in hours:
        direction = hour.get(direction_key)
        speed = hour.get(speed_key)
        if direction is None or speed is None or speed <= 0:
            continue
        seen = True
        angle = math.radians(direction)
        east += speed * math.sin(angle)
        north += speed * math.cos(angle)
    if not seen or math.hypot(east, north) < _CALM_VECTOR:
        return None
    return round(math.degrees(math.atan2(east, north)) % 360, 1)


def _max(hours: Sequence[Hour], key: str) -> float | None:
    """Return the hours' largest value of one variable, or None when none has one."""
    values = _values(hours, key)
    return max(values) if values else None


def summarise_hours(day: datetime.date, hours: Iterable[Hour]) -> DaySummary:
    """Reduce one day's hours to the record's scalars.

    Only the hours whose ``time`` falls on ``day``, in the offset they carry,
    are read, so a grid point's whole week can be passed one day at a time.
    Snowfall is the hours' sum, rounded to 2 dp; the minimum and maximum
    temperature, the strongest gust and the lowest and highest freezing
    level are the hours'; each
    wind's speed is the strongest and its direction the speed-weighted
    vector mean. An hour missing a variable is skipped for that variable.

    Args:
        day: The day to summarise.
        hours: Hourly entries keyed like ``HourlyRow``, or a ``GridHour``'s
            fields (which add the 700 and 250 hPa winds).

    Returns:
        The summary; each scalar None when no hour derives it.

    """
    today = [hour for hour in hours if _hour_day(hour.get("time")) == day]
    snow = _values(today, "snowfall")
    temperatures = _values(today, "temperature_2m")
    return DaySummary(
        snowfall_cm=round(sum(snow), 2) if snow else None,
        rain_mm=_rain_mm(today),
        freezing_level_min_m=_freezing_level_min(today),
        temperature_min_c=min(temperatures) if temperatures else None,
        gust_max_kmh=_max(today, "wind_gusts_10m"),
        wind_direction_deg=_wind_direction(today),
        wind_speed_700_kmh=_max(today, "wind_speed_700hpa"),
        wind_direction_700_deg=_wind_direction(
            today, "wind_direction_700hpa", "wind_speed_700hpa"
        ),
        wind_speed_250_kmh=_max(today, "wind_speed_250hpa"),
        wind_direction_250_deg=_wind_direction(
            today, "wind_direction_250hpa", "wind_speed_250hpa"
        ),
        temperature_max_c=max(temperatures) if temperatures else None,
        freezing_level_max_m=_max(today, "freezing_level_height"),
    )


def summarise_day(row: Weather) -> DaySummary:
    """Reduce one ``Weather`` row's day to the record's scalars.

    ``summarise_hours`` over the row's hourly series, except that snowfall,
    the minimum temperature and the strongest gust are the row's own daily
    fields, as they have been since SNOW-1640, and so is the maximum
    temperature (SNOW-1664). The highest freezing level, like the lowest,
    comes from the hours. A resort's hours carry no
    pressure-level wind, so those four stay None.

    Args:
        row: The day's ``Weather`` row, as just applied.

    Returns:
        The summary; each scalar None when nothing derives it.

    """
    return dataclasses.replace(
        summarise_hours(row.observed_on, _hours(row.hourly)),
        snowfall_cm=row.snowfall_sum,
        temperature_min_c=row.temperature_2m_min,
        temperature_max_c=row.temperature_2m_max,
        gust_max_kmh=row.wind_gusts_10m_max,
    )


def _defaults(lead: int, summary: DaySummary) -> dict[str, Any]:
    """Return a record's written fields: its lead and every summary scalar."""
    return {"lead_days": lead, **dataclasses.asdict(summary)}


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
        record, _created = ForecastRecord.objects.update_or_create(
            location=location,
            forecast_on=row.forecast_on,
            observed_on=row.observed_on,
            defaults=_defaults(lead, summarise_day(row)),
        )
        written.append(record)
    logger.debug("record_forecast: location=%s records=%d", location.pk, len(written))
    return written


def record_grid_forecast(
    point: GridPoint, hours: Sequence[GridHour], forecast_on: datetime.date
) -> list[ForecastRecord]:
    """Write or refine one ``ForecastRecord`` per UTC day of a grid point's week.

    The run is ``forecast_on``, the UTC day the task ran; the days are it
    and the six after it. A day with no hours writes no record; an hour
    outside the week is ignored. A second run the same day refines the
    same records in place.

    Args:
        point: The storm-grid point just fetched.
        hours: Its parsed hours, in UTC.
        forecast_on: The run's UTC day.

    Returns:
        The records written, oldest day first.

    """
    entries = [dataclasses.asdict(hour) for hour in hours]
    present = {hour.time.date() for hour in hours}
    written: list[ForecastRecord] = []
    for lead in range(GRID_RECORD_DAYS):
        day = forecast_on + datetime.timedelta(days=lead)
        if day not in present:
            continue
        record, _created = ForecastRecord.objects.update_or_create(
            grid_point=point,
            forecast_on=forecast_on,
            observed_on=day,
            defaults=_defaults(lead, summarise_hours(day, entries)),
        )
        written.append(record)
    logger.debug("record_grid_forecast: point=%s records=%d", point.pk, len(written))
    return written


# The hours a complete reply holds: every hour of the grid's forecast days.
GRID_WEEK_HOURS = GRID_FORECAST_DAYS * 24

# The ``GridHour`` fields stored as columns of ``GridHourly.hours``, after
# ``time``, in the dataclass's own order.
_GRID_HOUR_COLUMNS = tuple(
    field.name for field in dataclasses.fields(GridHour) if field.name != "time"
)


def _week_hours(times: Iterable[datetime.datetime], forecast_on: datetime.date) -> int:
    """Return how many distinct hours of a run's forecast days ``times`` covers.

    Args:
        times: The hours' times, tz-aware.
        forecast_on: The run's UTC day, the first of its forecast days.

    Returns:
        The count of distinct times falling on the run's
        ``GRID_FORECAST_DAYS`` days, in UTC.

    """
    end = forecast_on + datetime.timedelta(days=GRID_FORECAST_DAYS)
    return len(
        {
            when
            for when in times
            if forecast_on <= when.astimezone(datetime.UTC).date() < end
        }
    )


def _is_complete(row: GridHourly) -> bool:
    """Return whether a stored row holds every hour of its run's week."""
    times = row.hours.get("time") if isinstance(row.hours, dict) else None
    if not isinstance(times, list):
        return False
    parsed = [datetime.datetime.fromisoformat(value) for value in times]
    return _week_hours(parsed, row.forecast_on) >= GRID_WEEK_HOURS


def _columns(hours: Sequence[GridHour]) -> dict[str, list[Any]]:
    """Return a run's hours column-oriented, each list aligned to ``time``.

    Args:
        hours: The parsed hours, in UTC.

    Returns:
        ``{"time": [ISO-8601 UTC, ...], <variable>: [...], ...}``.

    """
    columns: dict[str, list[Any]] = {
        "time": [hour.time.astimezone(datetime.UTC).isoformat() for hour in hours]
    }
    for name in _GRID_HOUR_COLUMNS:
        columns[name] = [getattr(hour, name) for hour in hours]
    return columns


def _replaces(held: GridHourly, forecast_on: datetime.date, complete: bool) -> bool:
    """Return whether a reply may replace the point's stored hours.

    An older run never replaces a newer one, and a partial reply never
    replaces a complete week, whatever its run.

    Args:
        held: The point's stored row, locked.
        forecast_on: The reply's run.
        complete: Whether the reply holds every hour of its week.

    """
    if forecast_on < held.forecast_on:
        return False
    return complete or not _is_complete(held)


def _locked(point: GridPoint) -> GridHourly | None:
    """Return the point's stored row, locked for the compare, or None."""
    return GridHourly.objects.select_for_update().filter(grid_point=point).first()


def _update_held(
    held: GridHourly,
    forecast_on: datetime.date,
    columns: dict[str, list[Any]],
    complete: bool,
) -> GridHourly | None:
    """Compare the point's locked row with the reply and replace it if allowed.

    Args:
        held: The point's stored row, locked.
        forecast_on: The reply's run.
        columns: The reply's hours, column-oriented.
        complete: Whether the reply holds every hour of its week.

    Returns:
        The row written, or None when the stored row is kept.

    """
    if not _replaces(held, forecast_on, complete):
        return None
    held.forecast_on = forecast_on
    held.hours = columns
    held.save(update_fields=["forecast_on", "hours", "updated_at"])
    return held


def record_grid_hours(
    point: GridPoint, hours: Sequence[GridHour], forecast_on: datetime.date
) -> GridHourly | None:
    """Keep a grid point's latest usable run, hour by hour (SNOW-1691).

    Replaces the point's one ``GridHourly`` row when the reply is from the
    same or a newer run and is a complete week, or when the stored row is
    itself partial. An older run, or a partial reply over a complete week,
    leaves the row as it is, its own ``forecast_on`` included. An empty
    reply writes nothing.

    The existing row is locked with ``select_for_update`` before the
    compare. With no row yet the insert relies on the unique
    ``grid_point``: a concurrent insert that loses raises ``IntegrityError``
    inside a savepoint and is retried once as the locked compare.

    Args:
        point: The storm-grid point just fetched.
        hours: Its parsed hours, in UTC.
        forecast_on: The run's UTC day.

    Returns:
        The row written, or None when nothing was.

    """
    if not hours:
        logger.debug("record_grid_hours: point=%s empty reply; kept", point.pk)
        return None
    complete = (
        _week_hours((hour.time for hour in hours), forecast_on) >= GRID_WEEK_HOURS
    )
    columns = _columns(hours)
    held = _locked(point)
    if held is not None:
        written = _update_held(held, forecast_on, columns, complete)
    else:
        try:
            with transaction.atomic():
                written = GridHourly.objects.create(
                    grid_point=point, forecast_on=forecast_on, hours=columns
                )
        except IntegrityError:
            # A concurrent fetch inserted first: compare against its row.
            held = GridHourly.objects.select_for_update().get(grid_point=point)
            written = _update_held(held, forecast_on, columns, complete)
    logger.debug(
        "record_grid_hours: point=%s run=%s hours=%d complete=%s written=%s",
        point.pk,
        forecast_on,
        len(hours),
        complete,
        written is not None,
    )
    return written


def _owner_field(owner: Owner) -> str:
    """Return the record's foreign key that names ``owner``."""
    return "grid_point" if isinstance(owner, GridPoint) else "location"


def record_backfilled_forecast(
    owner: Owner,
    parsed: Mapping[int, Sequence[Hour]],
    start: datetime.date,
    end: datetime.date,
) -> int:
    """Insert the backfilled records one Previous Runs response holds (SNOW-1646).

    For each lead and each day of ``[start, end]`` the lead has hours for,
    one record with ``forecast_on = day - lead``, ``lead_days = lead`` and
    ``source = BACKFILL``. A (run, day) the owner already holds a record
    for, live or backfilled, is skipped, so a live record always wins and
    a re-run writes nothing; the insert ignores a conflict besides, so a
    live fetch racing it cannot fail it.

    Args:
        owner: The location or grid point the hours are for.
        parsed: ``parse_previous_runs``'s hours per lead.
        start: First day of the window.
        end: Last day of the window, inclusive.

    Returns:
        The records inserted.

    """
    field = _owner_field(owner)
    held = set(
        ForecastRecord.objects.filter(
            **{field: owner}, observed_on__gte=start, observed_on__lte=end
        ).values_list("forecast_on", "observed_on")
    )
    records: list[ForecastRecord] = []
    for lead, hours in sorted(parsed.items()):
        days: dict[datetime.date, list[Hour]] = {}
        for hour in hours:
            day = _hour_day(hour.get("time"))
            if day is not None and start <= day <= end:
                days.setdefault(day, []).append(hour)
        for day, day_hours in sorted(days.items()):
            forecast_on = day - datetime.timedelta(days=lead)
            if (forecast_on, day) in held:
                continue
            records.append(
                ForecastRecord(
                    **{field: owner},
                    forecast_on=forecast_on,
                    observed_on=day,
                    source=ForecastRecord.Source.BACKFILL,
                    **_defaults(lead, summarise_hours(day, day_hours)),
                )
            )
    ForecastRecord.objects.bulk_create(records, ignore_conflicts=True)
    logger.debug(
        "record_backfilled_forecast: %s=%s records=%d", field, owner.pk, len(records)
    )
    return len(records)


def prune_forecast_records(*, commit: bool, today: datetime.date | None = None) -> int:
    """Delete every live record whose run is older than a year, everywhere.

    A backfilled record is never pruned (SNOW-1646). Global rather than
    per location, so a point that is no longer fetched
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
