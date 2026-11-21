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

from track.geo import EARTH_RADIUS_M, haversine_m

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


# How many fixes ``_run_end`` checks one by one before it asks the
# ``_DiskIndex``. A moving anchor's run ends within a fix or two, so the
# common case never builds or reads the index.
_LINEAR_PROBE = 4

# The haversine ``a`` term at ``PAUSE_RADIUS_M``, less a margin far wider
# than float error, under which a whole block of fixes is inside the disk.
_INSIDE_A = math.sin(PAUSE_RADIUS_M / (2 * EARTH_RADIUS_M)) ** 2 * (1 - 1e-6)


def _within(anchor: Point, fix: Point) -> bool:
    """Return whether ``fix`` is within ``PAUSE_RADIUS_M`` of ``anchor``."""
    return haversine_m(anchor[1], anchor[0], fix[1], fix[0]) <= PAUSE_RADIUS_M


class _DiskIndex:
    """A segment tree of lat/lon boxes over the fixes, for ``first_outside``.

    Without it a file of many fixes at one place within two minutes costs a
    scan of the whole cluster per anchor: quadratic, on the request path. A
    box whose every fix is provably inside an anchor's disk is skipped
    whole; only fixes in a box the disk may not cover are measured, with
    the same ``haversine_m`` the scan uses, so the answer is exact. Built
    on its first query, so a file that never needs it never pays for it.
    """

    def __init__(self, points: Sequence[Point]) -> None:
        """Hold the fixes; the boxes are built when first asked for.

        Args:
            points: The fixes, ``[lon, lat, …]``.

        """
        self.points = points
        self.count = len(points)
        self.size = 0

    def _build(self) -> None:
        """Build the boxes, leaves first, in radians.

        Each box keeps the largest cosine of latitude it spans, so a query
        needs no trigonometry beyond two sines. Padding leaves past the
        last fix are empty boxes, always inside.
        """
        size = 1
        while size < self.count:
            size *= 2
        self.size = size
        inf = math.inf
        self.lat_lo = [inf] * (2 * size)
        self.lat_hi = [-inf] * (2 * size)
        self.lon_lo = [inf] * (2 * size)
        self.lon_hi = [-inf] * (2 * size)
        self.cos_hi = [0.0] * (2 * size)
        for index, point in enumerate(self.points):
            node = size + index
            lat, lon = math.radians(point[1]), math.radians(point[0])
            self.lat_lo[node] = self.lat_hi[node] = lat
            self.lon_lo[node] = self.lon_hi[node] = lon
            self.cos_hi[node] = math.cos(lat)
        for node in range(size - 1, 0, -1):
            left, right = 2 * node, 2 * node + 1
            self.lat_lo[node] = min(self.lat_lo[left], self.lat_lo[right])
            self.lat_hi[node] = max(self.lat_hi[left], self.lat_hi[right])
            self.lon_lo[node] = min(self.lon_lo[left], self.lon_lo[right])
            self.lon_hi[node] = max(self.lon_hi[left], self.lon_hi[right])
            # The cosine peaks at the equator, so a box spanning it reaches 1.
            spans_equator = self.lat_lo[node] <= 0.0 <= self.lat_hi[node]
            self.cos_hi[node] = (
                1.0 if spans_equator else max(self.cos_hi[left], self.cos_hi[right])
            )

    def _inside(self, node: int, lat: float, lon: float, cos_lat: float) -> bool:
        """Return whether every fix in ``node``'s box is inside the disk.

        An upper bound on the haversine ``a`` term over the box, from its
        largest latitude and longitude offsets and its largest cosine.

        Args:
            node: The box.
            lat: The anchor's latitude, radians.
            lon: The anchor's longitude, radians.
            cos_lat: The cosine of ``lat``.

        Returns:
            True when the whole box is within the disk.

        """
        d_phi = max(self.lat_hi[node] - lat, lat - self.lat_lo[node], 0.0)
        d_lambda = max(self.lon_hi[node] - lon, lon - self.lon_lo[node], 0.0)
        if d_lambda >= math.pi:
            # The raw offset crosses the antimeridian, where sin² stops
            # growing with it, so the bound no longer holds: check the leaves.
            return False
        bound = (
            math.sin(d_phi / 2) ** 2
            + cos_lat * self.cos_hi[node] * math.sin(d_lambda / 2) ** 2
        )
        return bound <= _INSIDE_A

    def _first_open_leaf(
        self, node: int, lat: float, lon: float, cos_lat: float
    ) -> int:
        """Return the leftmost leaf under ``node`` the disk may not cover.

        Args:
            node: A box that is not wholly inside.
            lat: The anchor's latitude, radians.
            lon: The anchor's longitude, radians.
            cos_lat: The cosine of ``lat``.

        Returns:
            A leaf node, to be measured exactly.

        """
        while node < self.size:
            node *= 2
            if self._inside(node, lat, lon, cos_lat):
                node += 1
        return node

    def first_outside(self, anchor: Point, start: int) -> int:
        """Return the first index from ``start`` outside ``anchor``'s disk.

        Walks the boxes left to right from ``start``'s leaf, skipping each
        box that is wholly inside and opening each that may not be.

        Args:
            anchor: The run's first fix.
            start: The first index to consider.

        Returns:
            That index, or the fix count when every fix from ``start`` on
            is inside.

        """
        if not self.size:
            self._build()
        size = self.size
        lat, lon = math.radians(anchor[1]), math.radians(anchor[0])
        cos_lat = math.cos(lat)
        node = size + start
        while True:
            if not self._inside(node, lat, lon, cos_lat):
                node = self._first_open_leaf(node, lat, lon, cos_lat)
                index = node - size
                if index < self.count and not _within(anchor, self.points[index]):
                    return index
            # On to the next box to the right: climb while a right child.
            while node & 1:
                node >>= 1
            if node == 0:
                return self.count
            node += 1


def _run_end(points: Sequence[Point], index: int, disks: _DiskIndex) -> int:
    """Return the last index of the run anchored on ``points[index]``.

    A few fixes are measured one by one; past those, ``disks`` answers.

    Args:
        points: The fixes.
        index: The anchor's index.
        disks: The index over the same fixes.

    Returns:
        The index of the run's last fix, ``index`` itself when the next
        fix is already outside.

    """
    anchor = points[index]
    end = index
    while end + 1 < len(points) and end - index < _LINEAR_PROBE:
        if not _within(anchor, points[end + 1]):
            return end
        end += 1
    if end + 1 >= len(points):
        return end
    return disks.first_outside(anchor, end + 1) - 1


def _raw_pauses(points: Sequence[Point]) -> list[list[Any]]:
    """Return every pause before joining, as ``[t_from, t_to, lon, lat]``.

    From each anchor the run is the longest stretch of following fixes all
    within ``PAUSE_RADIUS_M`` of it; a run lasting ``PAUSE_MIN_S`` is a
    pause, and the next anchor is the fix after it. Otherwise the next fix
    is tried, with two exact shortcuts: no anchor can start a pause once
    the recording has under ``PAUSE_MIN_S`` left, and a fix at the same
    place as a failed anchor ends its run at the same fix, later, so it
    fails too.

    Args:
        points: Full-resolution ``[lon, lat, ele, t]`` entries, ``t``
            never decreasing.

    Returns:
        The pauses in order, each anchored on its first fix.

    """
    pauses: list[list[Any]] = []
    count = len(points)
    if count == 0:
        return pauses
    last_t = points[-1][3]
    disks = _DiskIndex(points)
    index = 0
    while index < count:
        anchor = points[index]
        if last_t - anchor[3] < PAUSE_MIN_S:
            break
        end = _run_end(points, index, disks)
        if points[end][3] - anchor[3] >= PAUSE_MIN_S:
            pauses.append([anchor[3], points[end][3], anchor[0], anchor[1]])
            index = end + 1
            continue
        index += 1
        while (
            index <= end
            and points[index][0] == anchor[0]
            and points[index][1] == anchor[1]
        ):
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
