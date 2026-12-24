"""
apps/trips/services/review.py — a trip's recorded line, reviewed (SNOW-1571).

A trip with a timed line shows the day the way GPX Explorer does: the
day header with lifts, climbs and descents, the legs on the map, the leg
strip, the profile and the timeline with Play and Skip stops. The trip
already stores everything the Explorer derives from a dropped file: the
timed ``points`` (``[lon, lat, ele, t]``), the ``timing`` record with its
pauses and lifts, ``started_at``, ``slope_samples`` and the stored render.
So ``trip_review`` feeds them to the Explorer's own analysis
(``apps.explorer.services.analyse.analyse_recording``), with no parse and
no terrain walk, and nothing is written.

A trip counts as timed when ``track.timing_summary.timing_summary`` answers
for its points and timing. A plan's line has no times
(``_snapshot_of`` strips them), and an untimed upload has no timing, so
both answer None and keep the plain line and profile.
"""

from __future__ import annotations

import logging

from apps.explorer.services.analyse import Analysis, analyse_recording
from apps.routes.services.track_render import current_render
from apps.trips.models import Trip
from track.timing_summary import timing_summary

logger = logging.getLogger(__name__)


def trip_review(trip: Trip) -> Analysis | None:
    """Return the Explorer's analysis of a trip's timed line, or None.

    Args:
        trip: The trip, read for its stored track, recording and render.

    Returns:
        The analysis, or None for a plan or a trip whose line has no times.

    """
    if timing_summary(trip.points, trip.timing, trip.breaks) is None:
        return None
    return analyse_recording(
        name=trip.route_name,
        points=trip.points,
        timing=trip.timing,
        started_at=trip.started_at,
        render=current_render(trip),
        slope_samples=trip.slope_samples,
        bounds=trip.bounds,
        distance_m=trip.distance_m,
        # SNOW-1732: a kept line with gaps is reviewed stretch by stretch.
        breaks=trip.breaks,
    )
