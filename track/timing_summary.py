"""
track/timing_summary.py — a recorded route's total and moving time, and its stops.

SNOW-1537. The route panel shows one Time line under the profile on a
recorded route ("4h25m total · 2h11m moving") and a pause mark on the
profile at each stop. Both are read off what the upload already stored:
the timed points (``[lon, lat, ele, t]``, ``t`` seconds since
``started_at``) and the timing record (``track.timing``, with SNOW-994's
``lifts``). Nothing here is stored; the summary is worked out on read, so
the stop threshold (``track.timing.STOP_MIN_S``) can change without a
rebuild.

``{"total_s": n, "moving_s": n,
   "stops": [{"lon", "lat", "along_m", "duration_s"}, …]}``

* **total** is the last stored point's ``t`` less the first's: the span
  the route covers now, after any trim (``track.trim.rebase_timing``
  re-bases the record and the points together).
* **moving** is total less every pause and every lift ride. A pause and a
  ride can touch at a station (a pause's last fix and the ride's first
  can be seconds apart, and their spans may overlap by a few), so the two
  are merged into one set of intervals before they are measured: no second
  counted twice. Clamped at 0. A signal gap (``timing["gaps"]``) is NOT
  taken off: the device lost its fix, not the skier their pace, and a gap
  that is a lift ride (the Verbier Jumbo) is already one of the rides.
  Only pauses and rides are subtracted, as SNOW-1537 scoped it.
* **a stop** is a pause of ``STOP_MIN_S`` or more (``track.timing.stops``).
  It is served at its stored anchor, ``[lon, lat]`` (the pause's first
  fix), and at ``along_m``: the anchor projected onto the stored line, in
  the sampler's own metres (``track.slope_samples.cumulative_distances``).
  The projection is held to the stored segments whose time span overlaps
  the pause's, so an out-and-back route that passes the same spot twice
  places the stop on the leg it was made on. It is not placed by time:
  stored points are thinned, and interpolating a time between two
  survivors assumes a constant speed the stop itself breaks (a line
  reaching its midpoint at 1,000 s, stopped until 2,200 s and finished at
  3,200 s, thinned to its two ends, would put the stop at 31% rather than
  50%). Only a pause no stored segment overlaps — which a trim leaves
  none of — falls back to ``track.lifts.metres_at`` on its start. The
  projection is ``track.lifts.anchored_metres``, which also places a
  ride's stations (SNOW-1546). The render geometry adds vertices only on
  stored segments (terrain boundaries, a ride's stations), so ``along_m``
  is the same distance along it, and the profile, drawn from that
  geometry, places the mark there.

An untimed route, or one with no timing record, has no summary: None.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

from track.lifts import anchored_metres
from track.slope_samples import cumulative_distances
from track.stretches import clean_breaks, stretch_bounds
from track.timing import stops

logger = logging.getLogger(__name__)

# Decimal places a stop's metres are written to, as a ride's are.
_METRE_PRECISION = 1

Point = Sequence[Any]


def _is_time(value: Any) -> bool:
    """Return whether an ordinate is a usable time (a number, never a bool).

    Args:
        value: The fourth ordinate.

    Returns:
        True for an int or float that is not a bool.

    """
    return isinstance(value, int | float) and not isinstance(value, bool)


def merged_s(spans: list[tuple[float, float]], start: float, end: float) -> float:
    """Return how many seconds a set of spans covers inside ``[start, end]``.

    Overlapping spans are merged first, so a second two spans share counts
    once. Public because ``track.day_breakdown`` (SNOW-1545) measures each
    row's moving time with it, against the same spans the summary takes
    off, so the rows' moving times add up to the summary's.

    Args:
        spans: ``(t_from, t_to)`` pairs, in any order.
        start: The window's start.
        end: Its end.

    Returns:
        Seconds covered.

    """
    clipped = sorted(
        (max(t_from, start), min(t_to, end))
        for t_from, t_to in spans
        if min(t_to, end) > max(t_from, start)
    )
    covered = 0.0
    run_from: float | None = None
    run_to = 0.0
    for t_from, t_to in clipped:
        if run_from is None or t_from > run_to:
            if run_from is not None:
                covered += run_to - run_from
            run_from, run_to = t_from, t_to
        else:
            run_to = max(run_to, t_to)
    if run_from is not None:
        covered += run_to - run_from
    return covered


def kept_spans(
    points: Sequence[Point], breaks: Sequence[int] | None
) -> list[tuple[float, float]]:
    """Return the ``(t_from, t_to)`` of each stretch of a timed line.

    SNOW-1732: a gap is not time on the line. The clock keeps running
    across one (the points either side of it carry their own ``t``), and
    the time between them is the part nobody kept.

    Args:
        points: The stored track, every point timed.
        breaks: Its gaps, already clean, or None.

    Returns:
        One span per stretch, in order.

    """
    return [
        (float(points[start][3]), float(points[end - 1][3]))
        for start, end in stretch_bounds(len(points), breaks)
    ]


def timing_summary(
    points: Sequence[Point],
    timing: dict[str, Any] | None,
    breaks: Sequence[int] | None = None,
) -> dict[str, Any] | None:
    """Return a recorded route's total and moving time and its stops.

    Args:
        points: The stored track, ``[lon, lat, ele, t]``.
        timing: The route's timing record (``track.timing``), or None.
        breaks: The line's gaps (SNOW-1732), or None. Total and moving
            time are summed stretch by stretch, so the time a gap stood
            for counts in neither, and a stop's ``along_m`` is in metres
            along the kept line, a gap adding none.

    Returns:
        The summary described in this module's header, or None for an
        untimed route.

    """
    if not timing or len(points) < 2:
        return None
    if not all(len(point) > 3 and _is_time(point[3]) for point in points):
        return None
    cleaned = clean_breaks(list(breaks or ()), len(points))
    times = [float(point[3]) for point in points]
    excluded = [
        (float(span[0]), float(span[1]))
        for span in [*timing.get("pauses", []), *(timing.get("lifts") or [])]
    ]
    total_s = 0
    moving_s = 0
    for start, end in kept_spans(points, cleaned):
        span_s = max(int(round(end - start)), 0)
        total_s += span_s
        moving_s += max(int(round(span_s - merged_s(excluded, start, end))), 0)
    cumulative = cumulative_distances([list(point) for point in points], cleaned)
    return {
        "total_s": total_s,
        "moving_s": moving_s,
        "stops": [
            {
                "lon": float(stop[2]),
                "lat": float(stop[3]),
                "along_m": round(
                    anchored_metres(
                        points,
                        times,
                        cumulative,
                        float(stop[0]),
                        float(stop[1]),
                        (float(stop[2]), float(stop[3])),
                    ),
                    _METRE_PRECISION,
                ),
                "duration_s": int(stop[1]) - int(stop[0]),
            }
            for stop in stops(timing)
        ],
    }
