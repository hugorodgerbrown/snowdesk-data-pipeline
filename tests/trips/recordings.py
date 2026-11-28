"""
tests/trips/recordings.py — a trip holding the Verbier recording (SNOW-1571).

The canonical lift-served day (``verbier-lift-served-day.gpx``), parsed and
stored on a trip as ``create_tour`` stores an upload: the timed points, the
timing record with its lifts and pauses, and the start. Shared by the
review service's tests and the trip page's, which both need a trip whose
line has times.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.trips.models import Trip
from tests.factories import TripFactory


@cache
def _verbier() -> ParsedRoute:
    """Return the canonical lift-served day, parsed once per run."""
    return parse_gpx(dict(recording_documents())["verbier-lift-served-day.gpx"])


def verbier_trip(**fields: Any) -> Trip:
    """Return a trip whose line is the Verbier recording.

    Args:
        **fields: Passed to ``TripFactory.create`` over the recording.

    Returns:
        The trip.

    """
    parsed = _verbier()
    recording: dict[str, Any] = {
        "tour": True,
        "points": parsed.points,
        "point_count": parsed.point_count,
        "bounds": parsed.bounds,
        "distance_m": parsed.distance_m,
        "ascent_m": parsed.ascent_m,
        "descent_m": parsed.descent_m,
        "timing": parsed.timing,
        "started_at": parsed.started_at,
        "finished_at": parsed.finished_at,
        "route_name": "Verbier lifts",
    }
    return TripFactory.create(**{**recording, **fields})
