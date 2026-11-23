"""
apps/explorer/services/place.py — the place a GPX Explorer day is named after.

The day header reads "A day in Verbier": the resort whose pin is nearest
the track's first point, within ``PLACE_RADIUS_KM``. A recorded ski day
starts in the resort it was skied in, so the first point names it better
than the track's middle, which can be a far valley. Touring terrain and
retired resorts are passed over: neither is a place a visitor would call
their day by. With no resort in range the header falls back to the name
the file carries.

One query over the pinned resorts, a few hundred rows
(``apps.regions.services.resort_edit.nearby_resorts``).
"""

from __future__ import annotations

import logging

from apps.regions.models import Resort
from apps.regions.services.resort_edit import nearby_resorts

logger = logging.getLogger(__name__)

#: How far from a resort's pin a track may start and still be named after it.
PLACE_RADIUS_KM = 8.0


def place_name(start: tuple[float, float] | None) -> str:
    """Return the name of the resort nearest a track's start, or "".

    Args:
        start: The track's first point, ``(lon, lat)``, or None.

    Returns:
        The nearest live ski resort's name within ``PLACE_RADIUS_KM``, or
        "" when there is none.

    """
    if start is None:
        return ""
    lon, lat = start
    for hit in nearby_resorts(lat, lon, radius_km=PLACE_RADIUS_KM):
        resort = hit.resort
        if resort.retired_at is None and resort.kind == Resort.Kind.RESORT:
            return resort.name
    return ""
