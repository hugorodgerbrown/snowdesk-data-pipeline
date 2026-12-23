"""
apps/trips/services/slope.py — sampling the ground under a trip's snapshot.

A trip carries its own copy of the source route's terrain record
(``Trip.slope_samples``, SNOW-962), copied at creation and never re-read,
the same rule the geometry beside it follows. This module is the one case
that copy cannot cover: a trip created from a route that has never been
sampled, or created in the window before that route's own sampler
finished, has nothing to inherit and samples for itself.

**WHY NOT JUST RE-READ THE ROUTE LATER.** Because the snapshot is the
trip. A route can be renamed, deleted or resampled against a rebuilt
grid, and a trip that went looking for its terrain at render time would
show the organiser one thing and a participant another — which is the
whole failure the snapshot exists to prevent.

**WHY THIS LIVES IN apps/trips AND NOT BESIDE THE ROUTE SAMPLER.**
``apps.routes`` must not import ``apps.trips``: trips already depends on
routes (it copies a route's geometry and saves routes back out), and a
second edge in the other direction would make the pair mutually
dependent. So the walk is imported from there and the trip-shaped worker
lives here.

The walk itself is ``apps.routes.services.slope_segments`` unchanged —
same stride, same record, same rule that an all-unavailable run stores
NOTHING so the field stays null and a later run can retry.

``backfill_trip_slopes_task`` (SNOW-1398) is ``backfill_trip_slope_samples``'
one task per stale trip, through ``apps.core.command_tasks.enqueue_each``.
It COPIES BEFORE IT WALKS: where the source route is still there, current,
and its ``points`` equal the snapshot's, its record answers this trip
exactly and costs nothing (``inherited_record``). Only a walk takes a turn
on the shared ``TILE_ORIGIN`` slot. With ``unsurveyed`` (SNOW-1459) it
also takes a current but partly unsurveyed trip, and copies only a route
record that is not itself partly unsurveyed: copying one would leave the
trip exactly as short as it was.
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import transaction
from django_tasks import task

from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    backing_off,
    calls_outside,
    wait_for_slot,
)
from apps.routes.services.slope_segments import (
    STALE_TERRAIN,
    TILE_ORIGIN,
    UNSURVEYED_TERRAIN,
    build_slope_samples,
    partly_unsurveyed,
)
from apps.routes.services.track_render import fill_original_terrain, store_terrain
from apps.trips.models import Trip
from apps.trips.services.pace import refresh_trip_pace
from track.timing import same_geometry

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Worker function — decorated with @task so django-tasks can enqueue and
# replay it. Accepts only JSON-serialisable primitives.
# ---------------------------------------------------------------------------


@task()
def _worker_sample_trip_slopes(trip_pk: int) -> None:
    """Background worker: sample one trip's snapshot and store the result.

    Mirrors ``_worker_sample_route_slopes`` exactly — a primary key rather
    than the row, re-loaded inside so the task body is JSON-serialisable
    and replayable, and a missing row treated as the expected race rather
    than a failure.

    ``save(update_fields=…)`` writes the one column: the row is the
    organiser's, and a full save would race them renaming the trip or
    moving its meeting point while the sampling ran.

    Args:
        trip_pk: Primary key of the ``Trip`` to sample.

    """
    try:
        trip = Trip.objects.get(pk=trip_pk)
    except Trip.DoesNotExist:
        logger.info(
            "trip pk=%s no longer exists — skipping slope sampling worker",
            trip_pk,
        )
        return

    _walk_and_store(trip)


def _walk_and_store(trip: Trip) -> str:
    """Walk one trip's snapshot and store it; both workers' shared body.

    SNOW-1562: A TOUR'S LINE MAY HAVE MOVED DURING THE WALK. Its organiser
    can remove its start or its end (``apps.trips.services.tours``), and a
    walk takes seconds to minutes, so an edit, an Undo or a Restore can
    land while one is under way. So, as
    ``apps.routes.services.slope_segments._walk_and_store`` does for a
    route, the row is locked and its points read again before the write,
    and a walk of points that are no longer the row's is dropped: the edit
    enqueued a walk of its own line.

    Args:
        trip: The trip, loaded.

    Returns:
        ``"sampled"``, ``"unanswered"`` when the walk learned nothing, or
        ``"stale"`` when the trip's line changed while it was walked.

    """
    # SNOW-1732: a kept line with gaps is walked stretch by stretch.
    gaps = {"breaks": trip.breaks} if trip.breaks else {}
    samples = build_slope_samples(trip.points, f"trip pk={trip.pk}", **gaps)
    if samples is None:
        # Left null on purpose: null is "never sampled", which is what a
        # run that learned nothing leaves true.
        return "unanswered"

    with transaction.atomic():
        stored = (
            Trip.objects.select_for_update()
            .filter(pk=trip.pk)
            .values_list("points", "breaks")
            .first()
        )
        # The walk read the geometry alone, so a line whose times were
        # re-based but which did not move keeps its walk. SNOW-1732: one
        # whose gaps moved does not.
        if (
            stored is None
            or not same_geometry(stored[0], trip.points)
            or list(stored[1] or []) != list(trip.breaks or [])
        ):
            logger.info(
                "trip pk=%s changed or went while its terrain was walked; "
                "the walk is dropped",
                trip.pk,
            )
            return "stale"
        # SNOW-1309: the record and its render, written together.
        store_terrain(trip, samples)
        # SNOW-1732: an edit made before this walk landed gets it too.
        fill_original_terrain(trip, samples)
        # SNOW-1650: the pace record reads the terrain's heights.
        refresh_trip_pace(trip)
    logger.info(
        "trip slopes sampled: pk=%s uuid=%s segments=%d unknown=%d",
        trip.pk,
        trip.uuid,
        len(samples["segments"]),
        sum(1 for segment in samples["segments"] if "unknown" in segment),
    )
    return "sampled"


def inherited_record(trip: Trip) -> dict[str, Any] | None:
    """Return the source route's record when it describes THIS track.

    Three conditions, and each is load-bearing: the route must still exist
    (``Trip.route`` is provenance and may be null), it must have been
    sampled, and its geometry must be identical to the snapshot's — a trip
    may outlive its route, and a record copied off a different track would
    paint one track's steepness onto another.

    Args:
        trip: The trip being filled in.

    Returns:
        The record to copy, or None when the trip has to be walked.

    """
    route = trip.route
    if route is None or route.slope_samples is None:
        return None
    # SNOW-751: geometry only, so a timed route's record still answers
    # its time-free snapshot.
    if not same_geometry(route.points, trip.points):
        return None
    # A record the route itself has not brought up to date is not worth
    # inheriting: the trip would still be missing the key the backfill
    # selects on, so it would be re-copied on every run and never
    # converge. Walking answers it once.
    if "heights" not in route.slope_samples:
        return None
    record: dict[str, Any] = route.slope_samples
    return record


@task(priority=BULK_TASK_PRIORITY)
def backfill_trip_slopes_task(
    trip_pk: int, delay_s: float = 0.0, unsurveyed: bool = False
) -> str | None:
    """Background worker: fill in one stale trip for the backfill (SNOW-1398).

    Re-reads the row through ``STALE_TERRAIN``, so a duplicate enqueue or a
    trip filled in since is a no-op. Copies the source route's record when
    it answers this track; otherwise waits its turn on the tile origin and
    walks.

    With ``unsurveyed`` (SNOW-1459) the row is re-read through
    ``STALE_TERRAIN | UNSURVEYED_TERRAIN``, and the route's record is
    copied only when it is not itself partly unsurveyed; otherwise the
    trip is walked.

    Args:
        trip_pk: Primary key of the ``Trip`` to fill in.
        delay_s: Seconds between one walk's start and the next.
        unsurveyed: Fill in a partly unsurveyed record too.

    Returns:
        ``"copied"``, ``"sampled"``, ``"unanswered"`` or ``"stale"``, kept on the task
        result, or None when the trip no longer needed filling in or it
        needed a walk while the tile origin's breaker was open.

    """
    needs_walk = STALE_TERRAIN | UNSURVEYED_TERRAIN if unsurveyed else STALE_TERRAIN
    trip = Trip.objects.filter(needs_walk, pk=trip_pk).select_related("route").first()
    if trip is None:
        logger.info("trip pk=%s needs no walk; skipping backfill task", trip_pk)
        return None
    inherited = inherited_record(trip)
    if unsurveyed and partly_unsurveyed(inherited):
        # The route has not been brought up to the widened grid itself (the
        # route backfill runs first, so it was outside it or failed): its
        # record would leave the trip as short as it is. Walk instead.
        inherited = None
    if inherited is not None:
        # SNOW-1309: the record and its render, written together.
        store_terrain(trip, inherited)
        refresh_trip_pace(trip)  # SNOW-1650
        return "copied"
    if backing_off(TILE_ORIGIN):
        # The copy above needs no origin; only a walk waits out the breaker.
        logger.info(
            "trip pk=%s: backing off the tile origin; left for the next run",
            trip_pk,
        )
        return None
    wait_for_slot(TILE_ORIGIN, delay_s)
    return _walk_and_store(trip)


# A walk asks the tile origin, so enqueue_each refuses it unpaced.
calls_outside(backfill_trip_slopes_task)


def enqueue_trip_slope_sampling(trip: Trip) -> None:
    """Enqueue terrain sampling for ``trip``, if it has nothing to draw.

    **CALL THIS OUTSIDE ANY OPEN TRANSACTION**, for the reason
    ``enqueue_route_slope_sampling`` states at length: under
    ``ImmediateBackend`` — dev, test AND staging — ``.enqueue()`` runs the
    worker INLINE, so an enqueue inside ``create_trip``'s ``atomic()``
    block would hold its transaction open for a tile-origin round trip per
    terrain tile the track crosses.

    A NO-OP WHEN THE SNAPSHOT ALREADY CARRIES A RECORD, which is the
    common case: a trip is normally made from a route uploaded long
    enough ago to have been sampled, and re-walking the same track would
    buy an identical answer at the cost of a second pass over the tile
    origin.

    SNOW-1228: AN ENQUEUE FAILURE IS LOGGED, NOT RAISED. This runs after
    the trip has committed, so raising would answer the user with a 500
    for a trip that does exist, and would skip whatever the caller enqueues
    next. The row keeps a null ``slope_samples``, which the daily
    ``reconcile_slope_samples`` job (``schedule.py``) picks up.

    Args:
        trip: The trip just created.

    """
    if trip.slope_samples is not None:
        return
    try:
        _worker_sample_trip_slopes.enqueue(trip.pk)
    except Exception:  # noqa: BLE001 — broad catch intentional: any backend failure must not fail a committed trip
        logger.exception("trip slope sampling enqueue failed: trip pk=%s", trip.pk)
