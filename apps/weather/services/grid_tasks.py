"""
apps/weather/services/grid_tasks.py — the storm grid's row tasks (SNOW-1641).

The storm grid's two commands only enqueue, through
``apps.core.command_tasks.enqueue_each``:

  generate_grid_row_task(row, min_elevation, max_elevation, delay_s)
      ``generate_storm_grid --commit``, one task per latitude row of
      10 km squares. Looks the row's samples up on Open-Meteo's elevation
      endpoint, a hundred to a request, chooses one point per square
      (``apps.weather.services.storm_grid``), resolves each point's
      country and upserts the row's points in one transaction: an
      unchanged point is untouched and nothing is deleted.

  fetch_grid_point_task(point_pk, delay_s)
      ``fetch_storm_grid --commit``, one task per grid point. One
      ``GridPoint``'s week of hourly forecast in UTC, summarised into
      one ``ForecastRecord`` per UTC day and kept hour by hour as its
      ``GridHourly`` row (SNOW-1691), in one transaction. The reply also
      holds the day before the run (SNOW-1708, ``GRID_PAST_DAYS``): it
      writes no record, and only the ``GridHourly`` row keeps it. The run is
      the UTC day the task runs, not the day it was enqueued. It writes no
      ``Weather``, ``SourceLocation`` or ``SourceWeather`` row: the grid is
      nobody's place and reaches no page or feed.

Both call Open-Meteo, so both are registered with ``calls_outside`` and take
their turn on the shared ``OPEN_METEO`` slot, as ``fetch_station_task`` does.
A 429, or an outage (``upstream_unavailable``), opens the ``OPEN_METEO``
breaker for ``OPEN_METEO_BACK_OFF_S`` and fails the task: every Open-Meteo
task after it returns without asking and leaves its row or point for the
next run. A failure that is the row's or point's own fails its task alone.
"""

from __future__ import annotations

import logging
from datetime import UTC

import requests
from django.db import transaction
from django.utils import timezone
from django_tasks import task

from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    back_off,
    backing_off,
    calls_outside,
    wait_for_slot,
)
from apps.ingest.public import (
    fetch_grid_forecast,
    parse_grid_forecast,
    upstream_unavailable,
)
from apps.locations.services.elevation import OPEN_METEO, OPEN_METEO_BACK_OFF_S
from apps.weather.models import GridPoint
from apps.weather.services.forecast_record import (
    record_grid_forecast,
    record_grid_hours,
)
from apps.weather.services.station_tasks import OpenMeteoThrottled
from apps.weather.services.storm_grid import (
    choose_points,
    countries,
    row_cells,
    upsert_points,
)

logger = logging.getLogger(__name__)


def _throttled(command: str, at: str, why: str) -> OpenMeteoThrottled:
    """Open the breaker and return the error the task raises.

    Args:
        command: The command the task serves, for the message.
        at: The row or point whose request was refused or met the outage.
        why: ``"throttled"`` or ``"unavailable"``.

    """
    back_off(OPEN_METEO, OPEN_METEO_BACK_OFF_S)
    return OpenMeteoThrottled(f"{command}: Open-Meteo {why} at {at}")


def raise_if_throttled(exc: requests.RequestException, command: str, at: str) -> None:
    """Open the breaker and raise when ``exc`` is a 429, a key refusal or an outage.

    A 401 or 403 means the key or plan is refused for every request alike
    (a customer host the key has no access to), so the breaker opens as for
    a 429 rather than letting each queued unit fail on its own.

    Args:
        exc: The failed request's error.
        command: The command the task serves, for the message.
        at: The row or point the request was for.

    Raises:
        OpenMeteoThrottled: Open-Meteo answered 429, 401 or 403, or is down.

    """
    if (
        isinstance(exc, requests.HTTPError)
        and exc.response is not None
        and exc.response.status_code in {401, 403, 429}
    ):
        why = "throttled" if exc.response.status_code == 429 else "refused"
        raise _throttled(command, at, why) from exc
    if upstream_unavailable(exc):
        raise _throttled(command, at, "unavailable") from exc


@task(priority=BULK_TASK_PRIORITY)
def generate_grid_row_task(
    row: int, min_elevation: float, max_elevation: float, delay_s: float = 0.0
) -> int | None:
    """Background worker: choose one row's grid points and upsert them.

    Args:
        row: The latitude row of squares, 0 at the box's southern edge.
        min_elevation: The band's floor in metres.
        max_elevation: The band's ceiling in metres.
        delay_s: Seconds between one Open-Meteo call's start and the next.

    Returns:
        The points created or changed, kept on the task result, or None
        when the breaker is open.

    Raises:
        OpenMeteoThrottled: Open-Meteo answered 429 or is down; the breaker
            is open and nothing of the row was written.

    """
    if backing_off(OPEN_METEO):
        logger.info(
            "generate_storm_grid: backing off Open-Meteo; row %s left for the next run",
            row,
        )
        return None
    cells = row_cells(row)
    try:
        chosen = list(choose_points(cells, min_elevation, max_elevation, delay_s))
    except requests.RequestException as exc:
        raise_if_throttled(exc, "generate_storm_grid", f"row {row}")
        raise
    found = countries(chosen)
    written = upsert_points(chosen, found)
    logger.info(
        "generate_storm_grid: row %s: cells=%d found=%d written=%d",
        row,
        len(cells),
        len(chosen),
        written,
    )
    return written


# The task calls Open-Meteo, so enqueue_each refuses it unpaced.
calls_outside(generate_grid_row_task)


@task(priority=BULK_TASK_PRIORITY)
def fetch_grid_point_task(point_pk: int, delay_s: float = 0.0) -> int | None:
    """Background worker: fetch one grid point's week and record it.

    Args:
        point_pk: The ``GridPoint``'s primary key.
        delay_s: Seconds between one Open-Meteo call's start and the next.

    Returns:
        The records written, kept on the task result, or None when the
        point is gone or the breaker is open.

    Raises:
        OpenMeteoThrottled: Open-Meteo answered 429 or is down; the breaker
            is open.

    """
    if backing_off(OPEN_METEO):
        logger.info(
            "fetch_storm_grid: backing off Open-Meteo; grid point pk=%s left "
            "for the next run",
            point_pk,
        )
        return None
    point = GridPoint.objects.filter(pk=point_pk).first()
    if point is None:
        return None
    wait_for_slot(OPEN_METEO, delay_s)
    try:
        payload = fetch_grid_forecast(point.latitude, point.longitude)
    except requests.RequestException as exc:
        raise_if_throttled(exc, "fetch_storm_grid", f"grid point pk={point_pk}")
        raise
    hours = parse_grid_forecast(payload)
    forecast_on = timezone.now().astimezone(UTC).date()
    # One transaction: a failed write leaves none of the week behind, daily
    # records and hours alike (SNOW-1691).
    with transaction.atomic():
        records = record_grid_forecast(point, hours, forecast_on)
        record_grid_hours(point, hours, forecast_on)
    return len(records)


# The task calls Open-Meteo, so enqueue_each refuses it unpaced.
calls_outside(fetch_grid_point_task)
