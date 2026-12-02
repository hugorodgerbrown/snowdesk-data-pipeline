"""
apps/locations/services/places.py — taking a listed place off the list.

``unlist_place`` is the one copy of the step that clears ``Location.listed``
(SNOW-1608). The ops tool ``remove_place`` calls it, and so does checking a
reader's "Not a ski village?" (``place_suggestions.check``, SNOW-1610), so
the two cannot drift: both keep the row, so a reader who saved the place
keeps it as their own pin, and both drop an approved place candidate so a
refresh never lists the place again (SNOW-1609).
"""

from __future__ import annotations

import logging

from django.utils import timezone

from apps.locations.models import Location, PlaceCandidate

logger = logging.getLogger(__name__)


class PlaceIsCurated(Exception):
    """The place has become a resort, so it is not a place to unlist."""


def unlist_place(location: Location) -> Location:
    """Clear ``listed`` on a place, under its row lock.

    The caller holds the transaction. ``set_resort_pin(place=…)`` takes the
    same row lock to adopt a place, so the check that it is still a place is
    made under it: a place curated since the caller last looked is refused.

    Args:
        location: The listed place.

    Returns:
        The locked, saved row.

    Raises:
        PlaceIsCurated: A resort now pins or links the place.

    """
    locked = Location.objects.select_for_update().get(pk=location.pk)
    if not Location.objects.places().filter(pk=locked.pk).exists():
        raise PlaceIsCurated(locked.name)
    locked.listed = False
    locked.save(update_fields=["listed", "updated_at"])
    # SNOW-1609: a place approved from a candidate stays off the list for
    # good — its candidate is dropped, so a refresh never re-lists it.
    PlaceCandidate.objects.filter(
        location=locked, status=PlaceCandidate.STATUS.APPROVED
    ).update(status=PlaceCandidate.STATUS.DROPPED, updated_at=timezone.now())
    logger.info("Place %s taken off the list", locked.short_id)
    return locked
