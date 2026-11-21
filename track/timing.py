"""
track/timing.py — a recording's pauses and signal gaps, and its time-free geometry.

SNOW-751. A timed stored point is ``[lon, lat, ele, t]``, where ``t`` is
whole seconds since the route's ``started_at``. Stored points are thinned
(up to 17 minutes apart on the Verbier day against 1 second in the file),
so pace and stops are never read off neighbouring stored points: they are
worked out once, at upload, from the full-resolution series, and kept as
the route's **timing record**:

``{"v": 1,
   "grain": {"radius_m": 30, "pause_s": 120, "join_s": 120, "gap_s": 60},
   "paused_s": n,
   "pauses": [[t_from, t_to, lon, lat], …],
   "gaps": [[t_from, t_to], …]}``

* A **pause** is a maximal run of fixes that stays within ``radius_m`` of
  the run's first fix for at least ``pause_s``. Pauses with under
  ``join_s`` between one's end and the next's start join into one: the
  first-fix anchor otherwise splits a lunch in two when the skier shuffles.
* A **stop** is a pause of at least ``STOP_MIN_S``. It is classified when
  the record is READ, through ``stops``, so the threshold can change (or
  become a per-user setting) without a migration or a re-upload. Only the
  grain is fixed at upload, because the file is not kept.
* A **signal gap** is two consecutive fixes more than ``gap_s`` apart.

Offsets share ``t``'s base, so they line up with the stored points. See
``docs/decisions/a-stored-point-carries-its-time.md``.

``strip_time`` and ``same_geometry`` keep time invisible to everything that
predates it: the render, its fingerprint, region and slope sampling, and the
trip snapshot all read three ordinates.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from typing import Any

from track.geo import haversine_m

logger = logging.getLogger(__name__)

# The record's shape version. Raise it when the record's keys change.
TIMING_VERSION = 1

# The grain the record is recorded at, fixed at upload: a pause stays within
# this many metres of its first fix ...
PAUSE_RADIUS_M = 30.0
# ... for at least this many seconds ...
PAUSE_MIN_S = 120
# ... and two pauses closer than this join into one.
PAUSE_JOIN_S = 120
# Consecutive fixes further apart than this are a signal gap.
GAP_MIN_S = 60

# A stop is a pause at least this long (Hugo, 2026-11-20: two minutes is
# catching breath or changing a layer; twenty at a col is a stop). Applied
# on read, never stored.
STOP_MIN_S = 600

Point = Sequence[Any]


def strip_time(points: Sequence[Point]) -> list[list[Any]]:
    """Return the track as ``[lon, lat, ele]`` entries, dropping any ``t``.

    Args:
        points: Three- or four-ordinate entries.

    Returns:
        A new list of three-ordinate lists; the input is not mutated.

    """
    return [list(point[:3]) for point in points]


def same_geometry(first: Sequence[Point], second: Sequence[Point]) -> bool:
    """Return whether two tracks have the same geometry, ignoring time.

    A timed route and its untimed copy (a trip's snapshot) are the same
    track; a moved or re-heighted point is not.

    Args:
        first: One track, three- or four-ordinate.
        second: The other.

    Returns:
        True when every ``[lon, lat, ele]`` matches, in order.

    """
    return strip_time(first) == strip_time(second)


def _within(anchor: Point, fix: Point) -> bool:
    """Return whether ``fix`` is within ``PAUSE_RADIUS_M`` of ``anchor``."""
    return haversine_m(anchor[1], anchor[0], fix[1], fix[0]) <= PAUSE_RADIUS_M


def _one_per_second(points: Sequence[Point]) -> list[Point]:
    """Return the fixes with at most one per whole second, the first kept.

    This is what bounds the pause scan. With ``t`` strictly increasing in
    whole seconds, a run that fails to last ``PAUSE_MIN_S`` holds at most
    ``PAUSE_MIN_S`` fixes after its anchor, so no anchor measures more than
    that many: the scan is linear in the fixes, whatever their layout. A
    file packing many fixes into one second (a crafted upload, or a logger
    stuck at one timestamp) would otherwise make it quadratic, on the
    request path. A real recording logs at most one fix a second, so this
    drops nothing from one.

    Args:
        points: ``[lon, lat, ele, t]`` entries, ``t`` never decreasing.

    Returns:
        A new list, ``t`` strictly increasing in whole seconds.

    """
    kept: list[Point] = []
    last_second: int | None = None
    for point in points:
        second = math.floor(point[3])
        if second != last_second:
            kept.append(point)
            last_second = second
    return kept


def _raw_pauses(points: Sequence[Point]) -> list[list[Any]]:
    """Return every pause before joining, as ``[t_from, t_to, lon, lat]``.

    From each anchor the run is the longest stretch of following fixes all
    within ``PAUSE_RADIUS_M`` of it; a run lasting ``PAUSE_MIN_S`` is a
    pause, and the next anchor is the fix after it. Otherwise the next fix
    is tried. Read one fix per second (``_one_per_second``), so a failed
    anchor measures at most ``PAUSE_MIN_S`` fixes and a pause's fixes are
    measured once: linear in the fixes.

    Args:
        points: Full-resolution ``[lon, lat, ele, t]`` entries, ``t``
            never decreasing.

    Returns:
        The pauses in order, each anchored on its first fix.

    """
    fixes = _one_per_second(points)
    pauses: list[list[Any]] = []
    count = len(fixes)
    index = 0
    while index < count:
        anchor = fixes[index]
        end = index
        while end + 1 < count and _within(anchor, fixes[end + 1]):
            end += 1
        if fixes[end][3] - anchor[3] >= PAUSE_MIN_S:
            pauses.append([anchor[3], fixes[end][3], anchor[0], anchor[1]])
            index = end + 1
        else:
            index += 1
    return pauses


def _joined(pauses: list[list[Any]]) -> list[list[Any]]:
    """Join pauses less than ``PAUSE_JOIN_S`` apart into one.

    The joined pause keeps the first one's anchor and runs to the last
    one's end.

    Args:
        pauses: ``[t_from, t_to, lon, lat]`` entries, in order.

    Returns:
        A new list of the joined pauses.

    """
    joined: list[list[Any]] = []
    for pause in pauses:
        if joined and pause[0] - joined[-1][1] < PAUSE_JOIN_S:
            joined[-1][1] = pause[1]
        else:
            joined.append(list(pause))
    return joined


def _gaps(points: Sequence[Point]) -> list[list[Any]]:
    """Return every signal gap as ``[t_from, t_to]``.

    Args:
        points: Full-resolution ``[lon, lat, ele, t]`` entries.

    Returns:
        Each consecutive pair more than ``GAP_MIN_S`` apart, in order.

    """
    return [
        [previous[3], current[3]]
        for previous, current in zip(points, points[1:], strict=False)
        if current[3] - previous[3] > GAP_MIN_S
    ]


def detect_pauses(points: Sequence[Point]) -> dict[str, Any]:
    """Return the timing record for one full-resolution timed track.

    Args:
        points: Every fix the file held, ``[lon, lat, ele, t]``, ``t``
            whole seconds since the first fix and never decreasing.

    Returns:
        The record described in this module's header.

    """
    pauses = _joined(_raw_pauses(points))
    return {
        "v": TIMING_VERSION,
        "grain": {
            "radius_m": int(PAUSE_RADIUS_M),
            "pause_s": PAUSE_MIN_S,
            "join_s": PAUSE_JOIN_S,
            "gap_s": GAP_MIN_S,
        },
        "paused_s": sum(pause[1] - pause[0] for pause in pauses),
        "pauses": pauses,
        "gaps": _gaps(points),
    }


def stops(timing: dict[str, Any] | None, min_s: int = STOP_MIN_S) -> list[list[Any]]:
    """Return the pauses long enough to count as stops.

    Args:
        timing: A route's timing record, or None for an untimed route.
        min_s: The stop threshold in seconds; ``STOP_MIN_S`` by default.

    Returns:
        The record's pauses lasting at least ``min_s``, in order; empty
        for an untimed route.

    """
    if not timing:
        return []
    return [pause for pause in timing["pauses"] if pause[1] - pause[0] >= min_s]
