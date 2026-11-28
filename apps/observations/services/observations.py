"""
apps/observations/services/observations.py — writing field observations.

``create_observations`` (SNOW-1563) is the report's write, moved out of
``report_submit``: one row per type, sharing one submission, one Location
and one instant, and optionally the trip the report was added to from its
Trip notes sheet, which the reporter must be on.

Provides ``delete_observation_instance`` (one row, already loaded),
``delete_observation`` (one of a user's own rows, by uuid) and
``delete_observations_for_user`` (the whole set, for account erasure).

SNOW-1569: an observation filed for a trip is one of the things that make
it count as having happened, so ``create_observations`` and
``delete_observation_instance`` call ``recompute_has_happened`` for the
trip inline, in their transactions. Every delete path goes through the
latter, so the flag follows the last observation out.

Every delete path — the user's own delete view, account erasure and both
admin deletes — routes through here, because a report mints an anonymous
``Location`` holding the exact coordinate it was filed at.
``FieldObservation.location`` is ``PROTECT``, so a plain ``delete()`` or a
cascade from the user removes the report and strands that coordinate
indefinitely (SNOW-1170). Each delete removes the row, then sweeps its
location with ``delete_location_if_orphaned``, inline rather than via a
signal.
"""

from __future__ import annotations

import datetime
import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid4

from django.db import transaction
from django.utils import timezone

from apps.locations.models import Location
from apps.locations.services.orphans import delete_location_if_orphaned
from apps.observations.models import FieldObservation
from apps.trips.models import Trip
from apps.trips.services.happened import recompute_has_happened

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)


class NotOnTrip(Exception):
    """Raised when a report names a trip its reporter is not on (SNOW-1563)."""


def create_observations(
    user: "User",
    *,
    location: tuple[float, float],
    instant: datetime.datetime | None,
    types: list[str],
    trip: Trip | None = None,
    **fields: Any,
) -> list[FieldObservation]:
    """Write one report: one row per type, one Location, one instant.

    The rows share a submission, the ``Location`` minted for the report and
    ``instant``, so the map and the region panel can put the report back
    together (SNOW-1289). The Location and its rows are one write
    (SNOW-1228): a failed insert leaves no orphan Location behind. Nothing
    in the block does I/O; the caller resolves the region first.

    The Location is minted per report rather than matched (SNOW-709): exact
    float equality on a user coordinate is a false economy, and wrongly
    merging two reports into one place is worse than an extra row. It has
    no elevation: an observation shows no forecast panel, and resolving one
    would put an Open-Meteo call on the report path.

    SNOW-1563: ``trip`` links every row to the trip whose Trip notes sheet
    the report was added from. The reporter must be on it, checked here at
    the write rather than trusted from the caller. The trip's
    ``has_happened`` is recomputed in the same transaction (SNOW-1569).

    Args:
        user: The reporter.
        location: The report's ``(latitude, longitude)``.
        instant: When it was observed; now when None.
        types: ``OBSERVATION_TYPE`` values, already validated, one row each.
        trip: The trip it was added to, or None.
        fields: The rest of each row, as ``FieldObservation`` takes them
            (``region``, ``location_source``, the GPS fix, the accuracy).

    Returns:
        The rows, in ``types``' order.

    Raises:
        NotOnTrip: When ``trip`` is given and ``user`` is not on it.

    """
    if trip is not None and not Trip.objects.for_user(user).filter(pk=trip.pk).exists():
        raise NotOnTrip(f"User {user.pk} is not on trip {trip.uuid}.")
    submission = uuid4()
    stamp = instant if instant is not None else timezone.now()
    latitude, longitude = location
    with transaction.atomic():
        place = Location.objects.create(latitude=latitude, longitude=longitude)
        rows = [
            FieldObservation.objects.create(
                user=user,
                location=place,
                observed_at=stamp,
                submission=submission,
                observation_type=observation_type,
                trip=trip,
                **fields,
            )
            for observation_type in types
        ]
        if trip is not None:
            recompute_has_happened(trip.pk)
        return rows


def delete_observation_instance(observation: FieldObservation) -> None:
    """Delete one field observation and sweep the location it minted.

    The row and the sweep share one atomic block, so a failed sweep leaves
    the report in place rather than deleting it and stranding its
    coordinate. SNOW-1569: the trip it was filed for, read before the
    delete, has its ``has_happened`` recomputed in the same block, so a
    trip whose last observation goes is a plan again unless notes or a
    timed GPX hold it.

    Args:
        observation: The observation to delete.

    """
    with transaction.atomic():
        location = observation.location
        trip_pk = observation.trip_id
        observation.delete()
        delete_location_if_orphaned(location)
        if trip_pk is not None:
            recompute_has_happened(trip_pk)


def delete_observation(user: "User", uuid: UUID) -> UUID | None:
    """Delete one of the user's own field observations, location included.

    Owner-scoped: the lookup filters on ``user``, so another user's uuid is
    not found rather than deleted.

    Args:
        user: The user whose observation to delete.
        uuid: The observation's uuid.

    Returns:
        The uuid of the trip it was filed for, or None (SNOW-1569), so the
        view can tell the page which trip changed.

    Raises:
        FieldObservation.DoesNotExist: When the user owns no observation
            with that uuid.

    """
    observation = FieldObservation.objects.select_related("location").get(
        uuid=uuid, user=user
    )
    trip_uuid: UUID | None = None
    if observation.trip_id is not None:
        trip_uuid = (
            Trip.objects.filter(pk=observation.trip_id)
            .values_list("uuid", flat=True)
            .first()
        )
    delete_observation_instance(observation)
    return trip_uuid


def delete_observations_for_user(user: "User") -> int:
    """Delete every field observation the user filed, locations included.

    Account erasure calls this before deleting the user: the ``CASCADE`` on
    ``FieldObservation.user`` would delete the rows in bulk and leave every
    minted location behind. Deletes one row at a time so each location is
    swept as its last referent goes, mirroring
    ``apps.favourites.services.delete_favourites_for_user``.

    Args:
        user: The user whose observations to delete.

    Returns:
        The number of observations deleted.

    """
    deleted = 0
    with transaction.atomic():
        for observation in FieldObservation.objects.for_user(user).select_related(
            "location"
        ):
            delete_observation_instance(observation)
            deleted += 1
    if deleted:
        logger.info("Observations deleted for user=%s: %s row(s)", user.pk, deleted)
    return deleted
