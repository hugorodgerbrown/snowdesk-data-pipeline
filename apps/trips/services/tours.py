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
  or its end, edits its recording (SNOW-1741), or puts it back.
  Organiser-scoped by the lookup: a uuid that is not a tour this user
  organised raises ``Trip.DoesNotExist``, which the view answers 404 for a
  stranger and 403 for a participant.
- ``tour_legs`` — the legs Edit recording lists for a recorded trip
  (SNOW-1741), organiser-scoped the same way.
- ``add_missed_tour_lifts_task`` — the tour twin of
  ``apps.routes.services.missed_lifts.add_missed_route_lifts_task``
  (SNOW-1740): adds the lift rides a saved tour missed in a signal gap,
  queued by ``find_missed_lifts --commit``, and refreshes its pace.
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

from django.db.models import Q
from django_tasks import task

from apps.core.command_tasks import BULK_TASK_PRIORITY, calls_outside
from apps.routes.services.edits import (
    EditResult,
    add_missed_rides,
    edit_recording,
    recording_legs,
    restore_recording,
)
from apps.routes.services.lift_kinds import enqueue_lift_kinds, run_lift_kinds
from apps.trips.models import Trip
from apps.trips.services.pace import refresh_trip_pace
from apps.trips.services.slope import enqueue_trip_slope_sampling

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


def editable_line_q() -> Q:
    """Return the trips whose line the organiser may edit (SNOW-1732).

    A tour (``has_happened``), and any trip whose line came from a file
    or a Suunto workout (``gpx_element`` set): an untimed GPX uploaded
    into a plan leaves it a plan, and it is still a recording.
    """
    return Q(has_happened=True) | ~Q(gpx_element="")


def _organised_tour_pk(user: "User", uuid: UUID) -> int:
    """Return the pk of a tour ``user`` organised, or raise ``DoesNotExist``.

    SNOW-1732: a trip holding an untimed upload counts (``editable_line_q``).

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
        Trip.objects.filter(editable_line_q(), created_by=user)
        .values_list("pk", flat=True)
        .get(uuid=uuid)
    )
    return pk


def tour_legs(user: "User", uuid: UUID) -> dict[str, Any]:
    """Return the legs Edit recording lists for one of the organiser's trips.

    Args:
        user: The organiser.
        uuid: The trip's uuid.

    Returns:
        ``apps.routes.services.edits.recording_legs``'s answer.

    Raises:
        Trip.DoesNotExist: When the uuid is not a trip this user organised
            whose line is a recording.

    """
    trip = Trip.objects.exclude(gpx_element="").get(uuid=uuid, created_by=user)
    return recording_legs(trip)


def edit_tour(
    user: "User",
    uuid: UUID,
    *,
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
    marks: Any = None,
) -> EditResult:
    """Cut one of the organiser's tours, as ``edit_route`` cuts a route.

    Args:
        user: The tour's organiser.
        uuid: The tour's uuid.
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the tour as it is now.
        kept: ``[from_m, to_m]`` along the original, instead of the two.
        marks: The recording's marks (SNOW-1741), or None to keep them.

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
        marks=marks,
        enqueue_kinds=enqueue_tour_lift_kinds,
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


@task(priority=BULK_TASK_PRIORITY)
def add_missed_tour_lifts_task(trip_pk: int) -> str:
    """Background worker: add the lift rides one saved tour missed (SNOW-1740).

    ``apps.routes.services.edits.add_missed_rides`` on the Trip, its walk
    and its naming going to the trip's own tasks; a tour that gained a
    ride has its pace record built again (SNOW-1650), since a lift is not
    time on foot.

    Args:
        trip_pk: The ``Trip``'s primary key.

    Returns:
        ``"added"``, ``"unchanged"`` when nothing was missed, or ``"gone"``
        when the trip was deleted; kept on the task result.

    """
    try:
        result = add_missed_rides(
            Trip,
            trip_pk,
            enqueue_walk=enqueue_trip_slope_sampling,
            enqueue_kinds=enqueue_tour_lift_kinds,
            # Inside the row lock: pace built from the row just written.
            on_written=refresh_trip_pace,
        )
    except Trip.DoesNotExist:
        logger.info("Missed lifts: trip pk=%s is gone", trip_pk)
        return "gone"
    return "added" if result.added else "unchanged"
