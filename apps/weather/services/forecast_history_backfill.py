"""
apps/weather/services/forecast_history_backfill.py — Plan the history backfill.

``ForecastRecord`` holds only the runs Snowdesk fetched live, so a storm
from before the records began has no lead time to measure. Open-Meteo's
Previous Runs API keeps each run's hours for leads 1 to 6, and the day's
own (lead 0), back to the 2024-25 season. ``backfill_forecast_history``
buys them once, one request per owner per window:

  WINDOWS
      The three windows wanted, newest first: 1 Nov–8 Dec 2026, then
      1 Dec–30 Apr of 2025-26 and of 2024-25.

  HistoryUnit
      One owner's window: one request's worth, and one task.

  first_live_runs(kind)
      The day of each owner's first live run: a window ends the day
      before it, so a backfill never reaches a day the live fetch covers.

  is_done(kind, pk, start, end)
      Whether the owner already holds a backfilled day-itself (lead 0)
      record on both the window's first and last day. A unit writes in one
      transaction, so both ends held means a unit covering this whole
      window ran; a narrower run (``--floor``/``--until``) leaves an end
      missing and the wider window is planned again.

  plan_history(*, budget, kinds, floor, until)
      The units one run buys: grid points first, then active locations;
      for each, newest window first, newest owner first; stopping before
      the unit that would take the plan past ``budget`` weighted calls.

Nothing here calls out or writes: ``backfill_forecast_history_task`` does,
one unit at a time.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from django.db.models import Min, QuerySet

from apps.ingest.public import previous_runs_weight
from apps.locations.models import Location
from apps.weather.models import ForecastRecord, GridPoint

logger = logging.getLogger(__name__)

# The kinds of owner, as a task's first argument.
GRID = "grid"
LOCATION = "location"
KINDS = (GRID, LOCATION)

# The windows the backfill fills, newest first (SNOW-1646): the first weeks
# of 2026-27 up to the day before the records began, then two winters.
WINDOWS: tuple[tuple[datetime.date, datetime.date], ...] = (
    (datetime.date(2026, 11, 1), datetime.date(2026, 12, 8)),
    (datetime.date(2025, 12, 1), datetime.date(2026, 4, 30)),
    (datetime.date(2024, 12, 1), datetime.date(2025, 4, 30)),
)


@dataclass(frozen=True)
class HistoryUnit:
    """One owner's window: one Previous Runs request.

    Attributes:
        kind: ``GRID`` or ``LOCATION``.
        pk: The owner's primary key.
        start: First day of the window.
        end: Last day, inclusive, already clipped to the owner's records.
        weight: Weighted calls its request costs.
        label: How an operator reads the owner, for a countdown.

    """

    kind: str
    pk: int
    start: datetime.date
    end: datetime.date
    weight: float
    label: str


def owner_field(kind: str) -> str:
    """Return the ``ForecastRecord`` foreign key a kind of owner fills.

    Args:
        kind: ``GRID`` or ``LOCATION``.

    """
    return "grid_point" if kind == GRID else "location"


def owners(kind: str) -> QuerySet[GridPoint] | QuerySet[Location]:
    """Return the owners of a kind, slim: the storm grid or the active locations.

    Args:
        kind: ``GRID`` or ``LOCATION``.

    """
    if kind == GRID:
        return GridPoint.objects.only(
            "id", "latitude", "longitude", "elevation_m", "country"
        )
    return Location.objects.active().only(
        "id", "name", "kind", "latitude", "longitude", "elevation_m"
    )


def first_live_runs(kind: str) -> dict[int, datetime.date]:
    """Return each owner's first live run day, for owners that have one.

    Args:
        kind: ``GRID`` or ``LOCATION``.

    Returns:
        ``{owner pk: earliest live forecast_on}``.

    """
    field = owner_field(kind)
    rows = (
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE, **{f"{field}__isnull": False}
        )
        .values(field)
        .annotate(first=Min("forecast_on"))
        .values_list(field, "first")
    )
    return dict(rows)


def _held_ends(
    kind: str, days: Iterable[datetime.date]
) -> set[tuple[int, datetime.date]]:
    """Return the (owner pk, day) pairs holding a backfilled lead-0 record.

    Lead 0 is the day itself, which every unit asks for on every day of its
    window, so a unit's first and last day are where its coverage shows.

    Args:
        kind: ``GRID`` or ``LOCATION``.
        days: The days to look on.

    """
    field = owner_field(kind)
    return set(
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.BACKFILL,
            lead_days=0,
            observed_on__in=set(days),
            **{f"{field}__isnull": False},
        ).values_list(field, "observed_on")
    )


def is_done(kind: str, pk: int, start: datetime.date, end: datetime.date) -> bool:
    """Return whether one owner's whole window was already backfilled.

    A unit's records are written in one transaction, so a backfilled lead-0
    record on both the window's first and last day means a unit covering
    the whole window ran. A run narrowed by ``--floor`` or ``--until``
    leaves one end missing, so the full window is not mistaken for done.

    Args:
        kind: ``GRID`` or ``LOCATION``.
        pk: The owner's primary key.
        start: Window start.
        end: Window end, inclusive.

    """
    held = {day for owner, day in _held_ends(kind, (start, end)) if owner == pk}
    return start in held and end in held


def windows(
    floor: datetime.date | None = None, until: datetime.date | None = None
) -> list[tuple[datetime.date, datetime.date]]:
    """Return ``WINDOWS`` narrowed to ``[floor, until]``, newest first.

    Args:
        floor: Earliest day wanted; None for no floor.
        until: Last day wanted, inclusive; None for no limit.

    Returns:
        The windows that still hold a day, each clipped.

    """
    narrowed: list[tuple[datetime.date, datetime.date]] = []
    for start, end in WINDOWS:
        start = max(start, floor) if floor else start
        end = min(end, until) if until else end
        if start <= end:
            narrowed.append((start, end))
    return narrowed


def plan_history(
    *,
    budget: float | None,
    kinds: Iterable[str] = KINDS,
    floor: datetime.date | None = None,
    until: datetime.date | None = None,
) -> Iterator[HistoryUnit]:
    """Yield the units one budgeted run buys, grid first, newest window first.

    For each kind, each window, newest owner first: an owner whose window,
    clipped to the day before its first live run, is empty or already done
    is skipped. The plan stops **before** the unit that would take it past
    ``budget``. A unit whose task has not run yet is planned again by the
    next run, and found already queued.

    Args:
        budget: Weighted calls the run may plan; None for no limit.
        kinds: Which owners, in order. Defaults to grid, then locations.
        floor: Earliest day wanted; None for no floor.
        until: Last day wanted, inclusive; None for no limit.

    Yields:
        Each unit, in the order its task should run.

    """
    spent = 0.0
    for kind in kinds:
        first_live = first_live_runs(kind)
        for start, end in windows(floor, until):
            stops = {
                pk: min(end, day - datetime.timedelta(days=1))
                for pk, day in first_live.items()
            }
            held = _held_ends(kind, {start, end, *stops.values()})
            for owner in owners(kind).order_by("-id").iterator():
                stop = stops.get(owner.pk, end)
                if stop < start:
                    continue
                if (owner.pk, start) in held and (owner.pk, stop) in held:
                    continue
                weight = previous_runs_weight(
                    (stop - start).days + 1, grid=kind == GRID
                )
                if budget is not None and spent + weight > budget:
                    return
                spent += weight
                yield HistoryUnit(
                    kind, owner.pk, start, stop, weight, owner.to_string()
                )
