"""
tests/track/gapped.py — a kept line with one gap, for the track tests (SNOW-1732).

Two stretches far apart: a climb on one meridian and a climb on another
about 7.6 km east, so a pair across the gap would add kilometres, a 960 m
step in height, a slope segment and the time between them. Every module
test that says "a gap adds nothing" builds on these, and asserts the
gapped line reads as the two stretches read alone.
"""

from __future__ import annotations

from typing import Any

from track.slope_samples import SAMPLE_STRIDE_M, join_records, stride_coordinates

#: Points per stretch.
STRETCH_POINTS = 5


def stretch(
    lon: float, base_m: float, *, step_m: float = 10.0, t0: int | None = None
) -> list[list[Any]]:
    """Return one stretch: a meridian line about 440 m long, climbing.

    Args:
        lon: Its longitude.
        base_m: Its first height.
        step_m: The height each point climbs.
        t0: The first point's time, for a timed stretch, or None.

    Returns:
        ``STRETCH_POINTS`` points, ``[lon, lat, ele]`` or with ``t`` a
        minute apart.

    """
    points: list[list[Any]] = []
    for index in range(STRETCH_POINTS):
        point: list[Any] = [lon, 46.0 + 0.001 * index, base_m + step_m * index]
        if t0 is not None:
            point.append(t0 + 60 * index)
        points.append(point)
    return points


FIRST = stretch(7.0, 2000.0)
SECOND = stretch(7.1, 3000.0)
#: The kept line: FIRST then SECOND, one gap between.
LINE = FIRST + SECOND
BREAKS = [STRETCH_POINTS]


def record(track: list[list[Any]]) -> dict[str, Any]:
    """Return a slope record walked along one stretch, with model heights.

    Args:
        track: The stretch.

    Returns:
        A record of ``_walk``'s shape: a 20 degree segment per stride, east
        facing, and the stretch's own height at each boundary.

    """
    boundaries = stride_coordinates(track, SAMPLE_STRIDE_M)
    first = float(track[0][2])
    rise = (float(track[-1][2]) - first) / max(len(boundaries) - 1, 1)
    return {
        "window_m": 10.0,
        "stride_m": SAMPLE_STRIDE_M,
        "grid": "test-grid",
        "points": [[round(lon, 6), round(lat, 6)] for lon, lat in boundaries],
        "segments": [{"angle_deg": 20.0, "aspect_deg": 90.0} for _ in boundaries[1:]],
        "heights": [round(first + rise * index, 1) for index in range(len(boundaries))],
        "steepest": [25.0 for _ in boundaries[1:]],
    }


def joined_record() -> dict[str, Any]:
    """Return the stored record of ``LINE``: each stretch walked, joined."""
    return join_records([record(FIRST), record(SECOND)])
