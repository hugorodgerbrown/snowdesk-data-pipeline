"""
apps/routes/services/missed_lifts.py — the task adding missed lift rides (SNOW-1740).

A day saved before the stale-fix and queued-gap rules (PR #2080) can hold
a lift ridden out of signal as runs, its climb counted. The
``find_missed_lifts`` command finds those days and, with ``--commit``,
queues this task once per route through
``apps.core.command_tasks.enqueue_each``.

The task re-reads its row under a lock and checks it again
(``apps.routes.services.edits.add_missed_rides``), so a run queued twice,
or an edit landing first, adds nothing twice. Pure computation: the
lift naming it queues asks the map, through its own task.

The tour twin lives in ``apps.trips.services.tours``, because this app
may not import the trips app.
"""

from __future__ import annotations

import logging

from django_tasks import task

from apps.core.command_tasks import BULK_TASK_PRIORITY
from apps.routes.models import Route
from apps.routes.services.edits import add_missed_rides
from apps.routes.services.lift_kinds import enqueue_lift_kinds
from apps.routes.services.slope_segments import enqueue_route_slope_sampling

logger = logging.getLogger(__name__)


@task(priority=BULK_TASK_PRIORITY)
def add_missed_route_lifts_task(route_pk: int) -> str:
    """Background worker: add the lift rides one saved route missed.

    Args:
        route_pk: The ``Route``'s primary key.

    Returns:
        ``"added"``, ``"unchanged"`` when nothing was missed, or ``"gone"``
        when the route was deleted; kept on the task result.

    """
    try:
        result = add_missed_rides(
            Route,
            route_pk,
            enqueue_walk=enqueue_route_slope_sampling,
            enqueue_kinds=enqueue_lift_kinds,
        )
    except Route.DoesNotExist:
        logger.info("Missed lifts: route pk=%s is gone", route_pk)
        return "gone"
    return "added" if result.added else "unchanged"
