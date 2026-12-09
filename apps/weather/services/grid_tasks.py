"""
apps/weather/services/grid_tasks.py — the storm grid's row task (SNOW-1641).

``fetch_storm_grid --commit`` only enqueues, through
``apps.core.command_tasks.enqueue_each``, one task per grid point:

  fetch_grid_point_task(point_pk, delay_s)
      One ``GridPoint``'s week of hourly forecast in UTC, summarised into
      one ``ForecastRecord`` per UTC day in one transaction. The run is
      the UTC day the task runs, not the day it was enqueued. It writes no
      ``Weather``, ``SourceLocation`` or ``SourceWeather`` row: the grid is
      nobody's place and reaches no page or feed.

It calls Open-Meteo, so it is registered with ``calls_outside`` and takes
its turn on the shared ``OPEN_METEO`` slot, as ``fetch_station_task`` does.
A 429, or an outage (``upstream_unavailable``), opens the ``OPEN_METEO``
breaker for ``OPEN_METEO_BACK_OFF_S`` and fails the task: every Open-Meteo
task after it returns without asking and leaves its point for the next
run. A failure that is the point's own fails its task alone.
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
from apps.weather.services.forecast_record import record_grid_forecast
from apps.weather.services.station_tasks import OpenMeteoThrottled

logger = logging.getLogger(__name__)


def _throttled(point_pk: int, why: str) -> OpenMeteoThrottled:
    """Open the breaker and return the error the task raises.

    Args:
        point_pk: The grid point whose request was refused or met the outage.
        why: ``"throttled"`` or ``"unavailable"``.

    """
    back_off(OPEN_METEO, OPEN_METEO_BACK_OFF_S)
    return OpenMeteoThrottled(
        f"fetch_storm_grid: Open-Meteo {why} at grid point pk={point_pk}"
    )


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
        if (
            isinstance(exc, requests.HTTPError)
            and exc.response is not None
            and exc.response.status_code == 429
        ):
            raise _throttled(point_pk, "throttled") from exc
        if upstream_unavailable(exc):
            raise _throttled(point_pk, "unavailable") from exc
        raise
    hours = parse_grid_forecast(payload)
    forecast_on = timezone.now().astimezone(UTC).date()
    # One transaction: a failed write leaves none of the week behind.
    with transaction.atomic():
        records = record_grid_forecast(point, hours, forecast_on)
    return len(records)


# The task calls Open-Meteo, so enqueue_each refuses it unpaced.
calls_outside(fetch_grid_point_task)
