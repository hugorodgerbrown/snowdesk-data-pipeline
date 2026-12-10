"""
apps/weather/services/forecast_history_tasks.py — The history backfill's task.

``backfill_forecast_history --commit`` plans one unit per owner per window
(``apps.weather.services.forecast_history_backfill``) and enqueues one task
per unit through ``apps.core.command_tasks.enqueue_each``:

  backfill_forecast_history_task(kind, pk, start, end, delay_s)
      One location's or grid point's window from Open-Meteo's Previous
      Runs API, leads 0 to 6, written as ``source=BACKFILL``
      ``ForecastRecord`` rows in one transaction. A unit already done, or
      an owner gone, asks nothing.

It calls Open-Meteo, so it is registered with ``calls_outside`` and takes
its turn on the shared ``OPEN_METEO`` slot, as ``fetch_grid_point_task``
does. A 429, or an outage, opens the ``OPEN_METEO`` breaker for
``OPEN_METEO_BACK_OFF_S`` and fails the task: every Open-Meteo task after
it returns without asking, and its unit is planned again by the next run.
"""

from __future__ import annotations

import datetime
import logging

import requests
from django.db import transaction
from django_tasks import task

from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    backing_off,
    calls_outside,
    wait_for_slot,
)
from apps.ingest.public import fetch_previous_runs, parse_previous_runs
from apps.locations.models import Location
from apps.locations.services.elevation import OPEN_METEO
from apps.weather.models import GridPoint
from apps.weather.services.forecast_history_backfill import GRID, is_done
from apps.weather.services.forecast_record import record_backfilled_forecast
from apps.weather.services.grid_tasks import _raise_if_throttled

logger = logging.getLogger(__name__)

COMMAND = "backfill_forecast_history"


def _owner(kind: str, pk: int) -> GridPoint | Location | None:
    """Return the unit's owner, or None when it is gone or no longer fetched.

    Args:
        kind: ``GRID`` or ``LOCATION``.
        pk: The owner's primary key.

    """
    if kind == GRID:
        return GridPoint.objects.filter(pk=pk).first()
    return Location.objects.active().filter(pk=pk).first()


@task(priority=BULK_TASK_PRIORITY)
def backfill_forecast_history_task(
    kind: str, pk: int, start: str, end: str, delay_s: float = 0.0
) -> int | None:
    """Background worker: backfill one owner's window of past runs.

    Args:
        kind: ``GRID`` or ``LOCATION``.
        pk: The owner's primary key.
        start: First day of the window, ISO.
        end: Last day of the window, inclusive, ISO.
        delay_s: Seconds between one Open-Meteo call's start and the next.

    Returns:
        The records written, kept on the task result; 0 when the unit was
        already done; None when the owner is gone or the breaker is open.

    Raises:
        OpenMeteoThrottled: Open-Meteo answered 429 or is down; the breaker
            is open and nothing of the unit was written.

    """
    at = f"{kind} pk={pk} {start} → {end}"
    if backing_off(OPEN_METEO):
        logger.info("%s: backing off Open-Meteo; %s left for the next run", COMMAND, at)
        return None
    first = datetime.date.fromisoformat(start)
    last = datetime.date.fromisoformat(end)
    if is_done(kind, pk, first, last):
        return 0
    owner = _owner(kind, pk)
    if owner is None:
        return None
    grid = kind == GRID
    wait_for_slot(OPEN_METEO, delay_s)
    try:
        payload = fetch_previous_runs(
            owner.latitude,
            owner.longitude,
            first,
            last,
            grid=grid,
            elevation=None if grid else owner.elevation_m,
        )
    except requests.RequestException as exc:
        _raise_if_throttled(exc, COMMAND, at)
        raise
    parsed = parse_previous_runs(payload)
    # One transaction: a failed write leaves none of the window behind, so
    # one backfilled record in it is proof the unit ran (``is_done``).
    with transaction.atomic():
        written = record_backfilled_forecast(owner, parsed, first, last)
    logger.info("%s: %s: records=%d", COMMAND, at, written)
    return written


# The task calls Open-Meteo, so enqueue_each refuses it unpaced.
calls_outside(backfill_forecast_history_task)
