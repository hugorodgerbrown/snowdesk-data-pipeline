"""
apps/trips/services/tours.py — a tour's recording, after it is made (SNOW-1562).

A tour is a ``Trip`` that has happened (``has_happened``, SNOW-1569),
and one made from an uploaded GPX with times carries the recording a
Route carries, in the same fields
(``apps.routes.services.track_render.Recording``). So the route services
that read a recording — the edit, the Restore and the lift naming — run on
a tour unchanged; this module is their trip-shaped entry points, here
because ``apps.routes`` may not import ``apps.trips``.

- ``edit_tour`` / ``restore_tour`` — the organiser removes the tour's start
  or its end, or puts it back. Organiser-scoped by the lookup: a uuid that
  is not a tour this user organised raises ``Trip.DoesNotExist``, which the
  view answers 404 for a stranger and 403 for a participant.
- ``resolve_trip_lift_kinds`` — the tour twin of
  ``apps.routes.services.lift_kinds.resolve_lift_kinds``: one task per tour
  with rides still to name, queued on commit by ``enqueue_tour_lift_kinds``.

The terrain walk an edit needs is the trip's own sampler
(``apps.trips.services.slope.enqueue_trip_slope_sampling``), passed in.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django_tasks import task

from apps.core.command_tasks import calls_outside
from apps.routes.services.edits import (
    EditResult,
    edit_recording,
    restore_recording,
)
from apps.routes.services.lift_kinds import enqueue_lift_kinds, run_lift_kinds
from apps.trips.models import Trip
from apps.trips.services.pace import refresh_trip_pace
from apps.trips.services.slope import enqueue_trip_slope_sampling

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


def _organised_tour_pk(user: "User", uuid: UUID) -> int:
    """Return the pk of a tour ``user`` organised, or raise ``DoesNotExist``.

    Args:
        user: The organiser.
        uuid: The tour's uuid.

    Returns:
        Its primary key.

    Raises:
        Trip.DoesNotExist: When no tour with that uuid was organised by
            ``user``.

    """
    pk: int = (
        Trip.objects.happened()
        .filter(created_by=user)
        .values_list("pk", flat=True)
        .get(uuid=uuid)
    )
    return pk


def edit_tour(
    user: "User",
    uuid: UUID,
    *,
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
) -> EditResult:
    """Cut one of the organiser's tours, as ``edit_route`` cuts a route.

    Args:
        user: The tour's organiser.
        uuid: The tour's uuid.
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the tour as it is now.
        kept: ``[from_m, to_m]`` along the original, instead of the two.

    Returns:
        The ``EditResult``, its ``route`` the Trip.

    Raises:
        Trip.DoesNotExist: When the uuid is not a tour this user organised.
        apps.routes.services.edits.RouteEditError: When the edit cannot be
            made.

    """
    result = edit_recording(
        Trip,
        _organised_tour_pk(user, uuid),
        enqueue_walk=enqueue_trip_slope_sampling,
        side=side,
        cut_m=cut_m,
        kept=kept,
    )
    # SNOW-1650: here, not in the generic editor, which imports no trips.
    refresh_trip_pace(result.route)
    return result


def restore_tour(user: "User", uuid: UUID) -> EditResult:
    """Put one of the organiser's edited tours back as it was first stored.

    Args:
        user: The tour's organiser.
        uuid: The tour's uuid.

    Returns:
        The ``EditResult``; ``previous_kept`` is the window Undo returns to.

    Raises:
        Trip.DoesNotExist: When the uuid is not a tour this user organised.
        apps.routes.services.edits.RouteEditError: When it was never edited.

    """
    result = restore_recording(
        Trip,
        _organised_tour_pk(user, uuid),
        enqueue_walk=enqueue_trip_slope_sampling,
    )
    refresh_trip_pace(result.route)  # SNOW-1650
    return result


@task()
def resolve_trip_lift_kinds(trip_pk: int) -> str | None:
    """Background worker: name a tour's lift rides from the map.

    Args:
        trip_pk: Primary key of the ``Trip``.

    Returns:
        ``run_lift_kinds``' answer, kept on the task result.

    """
    return run_lift_kinds(Trip, trip_pk)


# The task asks two outside tile hosts, as the route's does.
calls_outside(resolve_trip_lift_kinds)


def enqueue_tour_lift_kinds(trip: Trip) -> None:
    """Queue ``resolve_trip_lift_kinds`` for a tour once its row commits.

    Args:
        trip: The stored tour.

    """
    enqueue_lift_kinds(trip, resolve_trip_lift_kinds)
