"""
apps/trips/services/happened.py — whether a trip has happened (SNOW-1569).

A plan and a trip are one object. It counts as a trip, ``has_happened``,
while it holds anything that shows the day happened: trip notes that are
not blank, a recording with times (``started_at``) or at least one
observation filed for it. Take them all away and it is a plan again.

``recompute_has_happened`` is the one place that rule lives. Every service
that changes one of the three inputs calls it inline, after its write and
inside its transaction where it has one: ``save_trip_notes``,
``replace_trip_line``, ``attach_recording``, ``attach_pending_recording``,
``create_observations`` and ``delete_observation_instance``. No signal and
no ``Trip.save()`` hook (``docs/decisions/no-signals-for-side-effects.md``).

The recompute locks the trip row first, so two changes to one trip's inputs
recompute one after the other. Without the lock, two requests deleting a
trip's last two observations each see the other's observation, still
uncommitted, and both leave the flag True.
"""

from __future__ import annotations

import logging

from apps.observations.models import FieldObservation
from apps.trips.models import Trip

logger = logging.getLogger(__name__)


def recompute_has_happened(trip_pk: int) -> bool:
    """Derive a trip's ``has_happened`` and store it if it changed.

    Locks the trip row (``select_for_update``), then reads its notes and
    ``started_at`` and asks whether any observation names it. The lock
    serialises concurrent recomputes for one trip: the second waits for the
    first to commit, then sees its writes. Must run inside the caller's
    ``transaction.atomic()`` block, as every caller does. Writes only when
    the flag changes. A trip that no longer exists is left alone.

    Args:
        trip_pk: The trip's primary key.

    Returns:
        The trip's flag after the recompute; False for a missing trip.

    """
    trip = (
        Trip.objects.select_for_update()
        .filter(pk=trip_pk)
        .only("pk", "notes", "started_at", "has_happened")
        .first()
    )
    if trip is None:
        return False
    derived = (
        bool(trip.notes.strip())
        or trip.started_at is not None
        or FieldObservation.objects.filter(trip_id=trip_pk).exists()
    )
    if derived != trip.has_happened:
        trip.has_happened = derived
        trip.save(update_fields=["has_happened", "updated_at"])
        logger.info("Trip %s has_happened=%s", trip_pk, derived)
    return derived
