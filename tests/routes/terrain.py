"""
tests/routes/terrain.py — a slope record whose heights follow a stored line.

Shared by the tests that need a row's climb summed on the terrain path
(``track.terrain_heights.climb_figures``), where a lift ride's climb is
left out by its metres: the render's tests (SNOW-1546) and the copies of a
recorded day (SNOW-1736).
"""

from __future__ import annotations

import bisect
from typing import Any

from track.slope_samples import (
    SAMPLE_STRIDE_M,
    cumulative_distances,
    stride_coordinates,
)


def terrain_of(points: list[list[Any]]) -> dict[str, Any]:
    """Return a slope record whose model heights follow the stored line.

    One height per 25 m boundary, interpolated along the stored points.

    Args:
        points: The stored line, ``[lon, lat, ele, …]``.

    Returns:
        A minimal record: stride, boundary coordinates and heights.

    """
    cumulative = cumulative_distances(points)
    boundaries = stride_coordinates(points, SAMPLE_STRIDE_M)
    heights: list[float | None] = []
    for index in range(len(boundaries)):
        along = min(index * SAMPLE_STRIDE_M, cumulative[-1])
        leg = min(max(bisect.bisect_right(cumulative, along) - 1, 0), len(points) - 2)
        span = cumulative[leg + 1] - cumulative[leg]
        share = (along - cumulative[leg]) / span if span > 0 else 0.0
        low, high = points[leg][2], points[leg + 1][2]
        heights.append(
            None if low is None or high is None else low + share * (high - low)
        )
    return {
        "stride_m": SAMPLE_STRIDE_M,
        "points": [[round(lon, 6), round(lat, 6)] for lon, lat in boundaries],
        "heights": heights,
    }
