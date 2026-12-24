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
* ``point_from`` / ``point_to`` — the render geometry's vertices AT the
  ride's two ends, so the map slices the feature's own coordinates into
  the lift line, and the point card reads the two stations' heights off
  them.

**THE STATIONS ARE VERTICES.** A simplified straight stretch with no
terrain walk can hold both of a ride's ends between the same two stored
vertices, and snapping each end to its nearest vertex would then collapse
the ride, or stretch it over ground it never covered.
``with_ride_stations`` inserts each end into the render geometry, on the
line and with its height interpolated, before anything indexes it; an end
already within ``_STATION_COINCIDENT_M`` of a vertex uses that vertex. A
route with no ride gets its geometry back untouched.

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

#: How near a vertex a ride's end may lie and be taken as that vertex,
#: metres — ``terrain_heights``' coincidence tolerance.
_STATION_COINCIDENT_M = 0.5

#: Decimals a station's inserted coordinate is kept to — the terrain
#: track's (``terrain_heights``), about 0.1 m.
_COORDINATE_DECIMALS = 6

#: Decimals an inserted station's height is kept to, as the terrain
#: track's heights are.
_HEIGHT_DECIMALS = 1


def _between(
    before: list[float | None], after: list[float | None], share: float
) -> list[float | None]:
    """Return the point ``share`` of the way from one vertex to the next.

    Args:
        before: The vertex behind.
        after: The vertex ahead.
        share: How far along, 0 to 1.

    Returns:
        ``[lon, lat, ele]``; the height is None unless both ends have one.

    """
    lon = float(before[0]) + (float(after[0]) - float(before[0])) * share  # type: ignore[arg-type]
    lat = float(before[1]) + (float(after[1]) - float(before[1])) * share  # type: ignore[arg-type]
    low = before[2] if len(before) > 2 else None
    high = after[2] if len(after) > 2 else None
    height = (
        None
        if low is None or high is None
        else round(float(low) + (float(high) - float(low)) * share, _HEIGHT_DECIMALS)
    )
    return [round(lon, _COORDINATE_DECIMALS), round(lat, _COORDINATE_DECIMALS), height]


def with_ride_stations(
    geometry: list[list[float | None]], lifts_m: list[dict[str, Any]] | None
) -> list[list[float | None]]:
    """Return the geometry with a vertex at each end of every ride.

    Args:
        geometry: The render's geometry, ``[[lon, lat, ele], …]``.
        lifts_m: The rides, in metres along it, or None.

    Returns:
        A new list with the missing station vertices inserted, or
        ``geometry`` itself when there is no ride or nothing to insert.

    """
    if not lifts_m or len(geometry) < 2:
        return geometry
    cumulative = cumulative_distances(geometry)
    total = cumulative[-1]
    wanted: set[float] = set()
    for ride in lifts_m:
        for key in ("from_m", "to_m"):
            distance = min(max(float(ride[key]), 0.0), total)
            if abs(cumulative[_nearest_vertex(cumulative, distance)] - distance) > (
                _STATION_COINCIDENT_M
            ):
                wanted.add(distance)
    if not wanted:
        return geometry
    result: list[list[float | None]] = [geometry[0]]
    stations = sorted(wanted)
    for index in range(1, len(geometry)):
        start, end = cumulative[index - 1], cumulative[index]
        while stations and stations[0] < end:
            share = (stations.pop(0) - start) / (end - start)
            result.append(_between(geometry[index - 1], geometry[index], share))
        result.append(geometry[index])
    return result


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


def join_lifts(
    parts: list[list[dict[str, Any]]],
    segment_offsets: list[int],
    point_offsets: list[int],
) -> list[dict[str, Any]]:
    """Return a kept line's rides, each stretch's own, re-indexed (SNOW-1732).

    A ride is placed on one stretch (a window keeps a ride's part inside
    it), so no ride's line is drawn across a gap; each is moved on by its
    stretch's first segment and first vertex, and numbered again from 1.

    Args:
        parts: Each stretch's ``wire_lifts`` answer.
        segment_offsets: Where each stretch's segments start.
        point_offsets: Where each stretch's vertices start.

    Returns:
        The rides, in track order.

    """
    joined: list[dict[str, Any]] = []
    for rides, segment_offset, point_offset in zip(
        parts, segment_offsets, point_offsets, strict=True
    ):
        for ride in rides:
            joined.append(
                {
                    **ride,
                    "i": len(joined) + 1,
                    "from": ride["from"] + segment_offset,
                    "to": ride["to"] + segment_offset,
                    "point_from": ride["point_from"] + point_offset,
                    "point_to": ride["point_to"] + point_offset,
                }
            )
    return joined
