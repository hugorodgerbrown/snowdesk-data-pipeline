"""
apps/data_feed/services/storm_grid.py — apply the storm grid's v2 feeds (SNOW-1657).

Staging has no scheduler, so it never fetches the storm grid or runs the
detector. ``pull_reference_data`` copies production's instead, through the
three v2 feeds ``apps/data_feed/feeds.py`` serves, so staging's storm page
shows the same runs:

* ``apply_grid_point`` — a grid point, matched on its coordinates;
* ``apply_grid_forecast`` — one point's record for one day of one run,
  matched on the point and the two days;
* ``apply_storm_candidate`` — one storm, matched on its run and first day
  (SNOW-1694), its ``countries`` a field; ``continues`` is not sent and
  stays null here. An item with no ``countries`` is an older producer's
  country row: two of them can share both dates, so it is ``skipped``,
  never written;
* ``apply_grid_hourly`` — one point's latest run, hour by hour (SNOW-1702),
  matched on the point alone (``GridHourly`` keeps one row a point). The
  newer run wins: an item from a run older than the row held here is
  ``unchanged`` and writes nothing. Only ``contract.GRID_HOURLY_COLUMNS``
  are stored; an item without a ``time`` list, or whose run day does not
  parse, is refused;
* ``reconcile_candidates`` — removes a storm production no longer has.
  ``detect_storms`` rewrites each run whole, so for every run the feed
  served, the served storms are the whole set. A skipped legacy row is not
  served, so a run of only those is left alone.

Each apply returns ``created``, ``updated`` or ``unchanged`` and writes
nothing on a dry run. Every write path here is the model's own: these rows
have no derived state to rebuild.
"""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Iterable
from typing import Any

from django.db.models import Model
from django.utils.dateparse import parse_datetime

from apps.data_feed import contract
from apps.data_feed.services.reference import CREATED, DELETED, UNCHANGED, UPDATED
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    StormCandidate,
)

logger = logging.getLogger(__name__)

# A record whose grid point is not here (only in a dry run, before the
# points it hangs off are written), or a storm in the old country-keyed
# shape (SNOW-1694), while production still serves one.
SKIPPED = "skipped"

# (latitude, longitude) → grid point pk.
GridIndex = dict[tuple[float, float], int]

# A front snapshot's key: run, valid_to, kind, anchor latitude and longitude.
FrontKey = tuple[dt.date, dt.datetime, str, float, float]


def grid_point_index() -> GridIndex:
    """Return every grid point's pk by its coordinates."""
    return {
        (lat, lon): pk
        for pk, lat, lon in GridPoint.objects.values_list("pk", "latitude", "longitude")
    }


def _date(value: Any) -> dt.date:
    """Return an ISO date string (or a date) as a date.

    Raises:
        ValueError: The value is not an ISO date.

    """
    return value if isinstance(value, dt.date) else dt.date.fromisoformat(str(value))


def _upsert(
    model: type[Model],
    existing: Model | None,
    keys: dict[str, Any],
    values: dict[str, Any],
    *,
    commit: bool,
) -> str:
    """Create, update or leave one row, and return which.

    Args:
        model: The model.
        existing: The row already here, or None.
        keys: Its natural key, for a new row.
        values: The fields the item carries.
        commit: Whether to write.

    Returns:
        ``created``, ``updated`` or ``unchanged``.

    """
    if existing is None:
        if commit:
            model._default_manager.create(**keys, **values)
        return CREATED
    changed = {k: v for k, v in values.items() if getattr(existing, k) != v}
    if not changed:
        return UNCHANGED
    if commit:
        for name, value in changed.items():
            setattr(existing, name, value)
        existing.save(update_fields=[*changed, "updated_at"])
    return UPDATED


def apply_grid_point(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``grid-points`` item.

    Args:
        item: ``{latitude, longitude, fields}``.
        commit: Whether to write.

    Returns:
        The outcome.

    """
    keys = {"latitude": float(item["latitude"]), "longitude": float(item["longitude"])}
    values = contract.load_fields(
        GridPoint, contract.GRID_POINT_FIELDS, item.get("fields") or {}
    )
    existing = GridPoint.objects.filter(**keys).first()
    return _upsert(GridPoint, existing, keys, values, commit=commit)


def apply_grid_forecast(item: dict[str, Any], *, commit: bool, index: GridIndex) -> str:
    """Apply one ``grid-forecasts`` item.

    Args:
        item: ``{grid_point: [lat, lon], forecast_on, observed_on, fields}``.
        commit: Whether to write.
        index: Grid point pks by coordinates, from ``grid_point_index``.

    Returns:
        The outcome; ``skipped`` when its point is not here.

    """
    lat, lon = item["grid_point"]
    point = index.get((float(lat), float(lon)))
    if point is None:
        return SKIPPED
    keys = {
        "grid_point_id": point,
        "forecast_on": _date(item["forecast_on"]),
        "observed_on": _date(item["observed_on"]),
    }
    values = contract.load_fields(
        ForecastRecord, contract.GRID_FORECAST_FIELDS, item.get("fields") or {}
    )
    values["source"] = ForecastRecord.Source.LIVE
    existing = ForecastRecord.objects.filter(**keys).first()
    return _upsert(ForecastRecord, existing, keys, values, commit=commit)


def grid_hours(item: dict[str, Any]) -> dict[str, Any]:
    """Return a ``grid-hourly`` item's hours, trimmed to the columns stored.

    Args:
        item: ``{grid_point, forecast_on, fields: {hours}}``.

    Returns:
        The hours, holding only ``contract.GRID_HOURLY_COLUMNS``.

    Raises:
        ValueError: The hours are not a dict with a ``time`` list, or a
            kept series is not a list.

    """
    hours = (item.get("fields") or {}).get("hours")
    if not isinstance(hours, dict) or not isinstance(hours.get("time"), list):
        raise ValueError("hours carry no time list")
    trimmed = contract.trim_hours(hours)
    for name, series in trimmed.items():
        if not isinstance(series, list):
            raise ValueError(f"hours: {name} is not a list")
    return trimmed


def apply_grid_hourly(item: dict[str, Any], *, commit: bool, index: GridIndex) -> str:
    """Apply one ``grid-hourly`` item (SNOW-1702).

    A point holds one row, its latest run's, so the row is matched on the
    point alone and the run day is a value: a newer run replaces the row,
    the same run updates it, and an older run leaves it as it is.

    Args:
        item: ``{grid_point: [lat, lon], forecast_on, fields: {hours}}``.
        commit: Whether to write.
        index: Grid point pks by coordinates, from ``grid_point_index``.

    Returns:
        The outcome; ``unchanged`` for a run older than the row held here,
        ``skipped`` when its point is not here.

    Raises:
        ValueError: The run day does not parse, or the hours carry no
            ``time`` list.

    """
    forecast_on = _date(item["forecast_on"])
    hours = grid_hours(item)
    lat, lon = item["grid_point"]
    point = index.get((float(lat), float(lon)))
    if point is None:
        return SKIPPED
    existing = GridHourly.objects.filter(grid_point_id=point).first()
    if existing is not None and existing.forecast_on > forecast_on:
        return UNCHANGED
    return _upsert(
        GridHourly,
        existing,
        {"grid_point_id": point},
        {"forecast_on": forecast_on, "hours": hours},
        commit=commit,
    )


def is_legacy_candidate(item: dict[str, Any]) -> bool:
    """Return whether a ``storm-candidates`` item is an old country row (SNOW-1694).

    Its ``fields`` carry no ``countries``: a producer still on a release
    that found storms country by country.
    """
    return "countries" not in (item.get("fields") or {})


def candidate_key(item: dict[str, Any]) -> tuple[dt.date, dt.date]:
    """Return a ``storm-candidates`` item's natural key: its run and first day."""
    return (_date(item["forecast_on"]), _date(item["first_day"]))


def apply_storm_candidate(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``storm-candidates`` item.

    Args:
        item: ``{forecast_on, first_day, fields}``, ``fields`` holding
            ``countries``.
        commit: Whether to write.

    Returns:
        The outcome; ``skipped`` for an old country row.

    """
    if is_legacy_candidate(item):
        return SKIPPED
    forecast_on, first_day = candidate_key(item)
    keys = {"forecast_on": forecast_on, "first_day": first_day}
    values = contract.load_fields(
        StormCandidate, contract.STORM_CANDIDATE_FIELDS, item.get("fields") or {}
    )
    existing = StormCandidate.objects.filter(**keys).first()
    return _upsert(StormCandidate, existing, keys, values, commit=commit)


def reconcile_candidates(
    served: Iterable[tuple[dt.date, dt.date]], *, commit: bool
) -> list[str]:
    """Remove the storms production no longer has, run by run.

    Only runs the feed served at least one storm for are touched: a run it
    served nothing for may simply be outside the window. Call this only
    once the feed has been read to the end.

    Args:
        served: Every served storm's ``(run, first day)``; an old country
            row skipped on the way is not among them.
        commit: Whether to delete.

    Returns:
        One ``deleted`` outcome per storm removed (or that would be).

    """
    keys = set(served)
    runs = {run for run, _first in keys}
    stale = [
        candidate
        for candidate in StormCandidate.objects.filter(forecast_on__in=runs).only(
            "pk", "countries", "forecast_on", "first_day"
        )
        if (candidate.forecast_on, candidate.first_day) not in keys
    ]
    if commit and stale:
        # continues points between runs; a stale row may be another's
        # predecessor, which SET_NULL handles.
        StormCandidate.objects.filter(pk__in=[c.pk for c in stale]).delete()
    for candidate in stale:
        logger.info(
            "storm candidate %s %s %s no longer served%s",
            candidate.countries_label,
            candidate.forecast_on,
            candidate.first_day,
            "" if commit else " (would be removed)",
        )
    return [DELETED] * len(stale)


def _datetime(value: Any) -> dt.datetime:
    """Return an ISO datetime string (or a datetime) as an aware datetime.

    Raises:
        ValueError: The value is not an ISO datetime with an offset.

    """
    parsed = value if isinstance(value, dt.datetime) else parse_datetime(str(value))
    if parsed is None or parsed.tzinfo is None:
        raise ValueError(f"{value!r} is not an ISO 8601 datetime with an offset")
    return parsed


def front_run_day(item: dict[str, Any]) -> dt.date:
    """Return a ``front-runs`` item's natural key: its run."""
    return _date(item["forecast_on"])


def front_key(item: dict[str, Any]) -> FrontKey:
    """Return a ``fronts`` item's natural key: run, valid_to, kind and anchor.

    Raises:
        KeyError: A key member is missing.
        ValueError: A date, the kind or the anchor does not parse.

    """
    kind = str(item["kind"])
    if kind not in Front.Kind.values:
        raise ValueError(f"{kind!r} is not a front kind")
    latitude, longitude = item["anchor"]
    return (
        _date(item["forecast_on"]),
        _datetime(item["valid_to"]),
        kind,
        float(latitude),
        float(longitude),
    )


def apply_front_run(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``front-runs`` item.

    Args:
        item: ``{forecast_on, fields}``.
        commit: Whether to write.

    Returns:
        The outcome.

    """
    keys = {"forecast_on": front_run_day(item)}
    values = contract.load_fields(
        FrontRun, contract.FRONT_RUN_FIELDS, item.get("fields") or {}
    )
    existing = FrontRun.objects.filter(**keys).first()
    return _upsert(FrontRun, existing, keys, values, commit=commit)


def apply_front(item: dict[str, Any], *, commit: bool) -> str:
    """Apply one ``fronts`` item.

    Args:
        item: ``{forecast_on, valid_to, kind, anchor: [lat, lon], fields}``.
        commit: Whether to write.

    Returns:
        The outcome.

    """
    forecast_on, valid_to, kind, latitude, longitude = front_key(item)
    keys = {
        "forecast_on": forecast_on,
        "valid_to": valid_to,
        "kind": kind,
        "anchor_latitude": latitude,
        "anchor_longitude": longitude,
    }
    values = contract.load_fields(
        Front, contract.FRONT_FIELDS, item.get("fields") or {}
    )
    existing = Front.objects.filter(**keys).first()
    return _upsert(Front, existing, keys, values, commit=commit)


def reconcile_fronts_from_feed(
    runs: Iterable[dt.date], served: Iterable[FrontKey], *, commit: bool
) -> list[str]:
    """Remove the fronts production no longer has, for the runs it marked.

    ``detect_fronts --commit`` rewrites a run whole and marks it, a run
    with no front included, so for each run ``front-runs`` listed, the
    served fronts are the whole set. A run without a marker is left alone.
    Call this only once both ``front-runs`` and ``fronts`` were read to
    the end without error.

    Args:
        runs: The runs ``front-runs`` served a marker for.
        served: Every served front's key, one that failed to apply included.
        commit: Whether to delete.

    Returns:
        One ``deleted`` outcome per front removed (or that would be).

    """
    keys = set(served)
    stale = [
        front
        for front in Front.objects.filter(forecast_on__in=set(runs)).only(
            "pk",
            "forecast_on",
            "valid_to",
            "kind",
            "anchor_latitude",
            "anchor_longitude",
        )
        if (
            front.forecast_on,
            front.valid_to,
            front.kind,
            front.anchor_latitude,
            front.anchor_longitude,
        )
        not in keys
    ]
    if commit and stale:
        Front.objects.filter(pk__in=[front.pk for front in stale]).delete()
    for front in stale:
        logger.info(
            "front %s %s %s at %s,%s no longer served%s",
            front.kind,
            front.forecast_on,
            front.valid_to.isoformat(),
            front.anchor_latitude,
            front.anchor_longitude,
            "" if commit else " (would be removed)",
        )
    return [DELETED] * len(stale)
