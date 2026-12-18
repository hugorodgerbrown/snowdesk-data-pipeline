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

from apps.data_feed import contract
from apps.data_feed.services.reference import CREATED, DELETED, UNCHANGED, UPDATED
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate

logger = logging.getLogger(__name__)

# A record whose grid point is not here (only in a dry run, before the
# points it hangs off are written), or a storm in the old country-keyed
# shape (SNOW-1694), while production still serves one.
SKIPPED = "skipped"

# (latitude, longitude) → grid point pk.
GridIndex = dict[tuple[float, float], int]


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
