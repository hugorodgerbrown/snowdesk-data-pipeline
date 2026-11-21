"""
track/lift_wire.py — a route's lift rides as they go to a client (SNOW-994).

A ride is stored by time (``Route.timing["lifts"]``) and placed on the
track in along-track metres (``track.lifts.ride_ranges_m``). The map and
the profile need it in their own two index spaces, the same two a leg is
sent in (``track.leg_wire``):

* ``from`` / ``to`` — the first and last 25 m slope segment the ride
  covers, both inclusive, on the boundaries the legs use
  (``leg_wire.wire_boundaries``): the profile draws its teal band over
  these, and the point card tests the cursor against them.
* ``point_from`` / ``point_to`` — the render geometry's vertices nearest
  the ride's two ends, so the map slices the feature's own coordinates
  into the lift line, and the point card reads the two stations' heights
  off them.

**METRES, NEVER INDEXES, UNTIL HERE.** The render geometry is the stored
points with the terrain walk's boundaries merged in
(``terrain_heights.terrain_points``), so an index into the stored points
names a different vertex in the geometry; a distance names the same
ground in both. Each index is found from the metres at the last moment,
against the list it indexes.

## The wire shape

``[{"i": 1, "from": 38, "to": 151, "point_from": 120, "point_to": 131,
"kind": "gondola", "duration_s": 432}, …]`` — ``kind`` is
``cable_car``, ``gondola``, ``chair_lift``, ``drag_lift`` or null (not
known, or not looked up yet); ``duration_s`` is the time on the lift.
"""

from __future__ import annotations

import bisect
import logging
from typing import Any

from track.leg_wire import nearest_boundary, wire_boundaries
from track.slope_samples import cumulative_distances

logger = logging.getLogger(__name__)


def _nearest_vertex(cumulative: list[float], distance_m: float) -> int:
    """Return the index of the vertex nearest ``distance_m`` along a line.

    Args:
        cumulative: The line's cumulative distances, ascending.
        distance_m: A distance along it.

    Returns:
        An index into the line.

    """
    position = bisect.bisect_left(cumulative, distance_m)
    if position <= 0:
        return 0
    if position >= len(cumulative):
        return len(cumulative) - 1
    before = distance_m - cumulative[position - 1]
    after = cumulative[position] - distance_m
    return position - 1 if before <= after else position


def wire_lifts(
    geometry: list[list[float | None]],
    samples: dict[str, Any] | None,
    lifts_m: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Return a route's rides in slope-segment and geometry indexes.

    Args:
        geometry: The render's geometry, ``[[lon, lat, ele], …]``.
        samples: The slope record the legs are indexed against — the
            row's, when the render sends ``slope``; None otherwise.
        lifts_m: The rides, ``{"from_m", "to_m", "kind", "duration_s"}``
            in metres along the stored track, or None.

    Returns:
        ``[{"i", "from", "to", "point_from", "point_to", "kind",
        "duration_s"}, …]`` in order; empty when there is no ride, or the
        line is too short to hold a segment. A ride that collapses onto
        one vertex is dropped: there is no line to draw.

    """
    if not lifts_m or len(geometry) < 2:
        return []
    cumulative = cumulative_distances(geometry)
    boundaries = wire_boundaries(cumulative[-1], samples)
    if len(boundaries) < 2:
        return []
    wired: list[dict[str, Any]] = []
    for ride in lifts_m:
        from_m = min(max(float(ride["from_m"]), 0.0), cumulative[-1])
        to_m = min(max(float(ride["to_m"]), 0.0), cumulative[-1])
        point_from = _nearest_vertex(cumulative, from_m)
        point_to = _nearest_vertex(cumulative, to_m)
        if point_to <= point_from:
            continue
        first = nearest_boundary(boundaries, from_m)
        last = max(nearest_boundary(boundaries, to_m) - 1, first)
        wired.append(
            {
                "i": len(wired) + 1,
                "from": min(first, len(boundaries) - 2),
                "to": min(last, len(boundaries) - 2),
                "point_from": point_from,
                "point_to": point_to,
                "kind": ride.get("kind"),
                "duration_s": ride.get("duration_s"),
            }
        )
    return wired
