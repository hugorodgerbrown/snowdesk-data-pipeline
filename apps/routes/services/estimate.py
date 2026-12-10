"""
apps/routes/services/estimate.py — how long a line would take you (SNOW-1651).

A line with no recording can only carry an ESTIMATE, and it must read as
one everywhere ("~5h20m at your pace"), never in the slot a recording uses
for its elapsed time. Nothing here is stored: each reader's estimate is
worked out on read from their own pace.

THE RULE: Munter at the reader's own pace (SNOW-1650's ``personal_pace``).
The line is cut into climbs and descents exactly as GPX Explorer and the
trip page cut it, by ``track.day_breakdown`` on the untimed line, so a
plan's legs and its estimate agree. A climb's units (km along + metres up
/ 100) are timed at the Up rate, a descent's (km + metres down / 100) at
the Down rate. The sum is rounded to ten minutes: an estimate quoted to
the minute claims a precision the rule does not have. It replaces the DIN
33466 rule (SNOW-1258), which had no callers once routes stopped carrying
a time (SNOW-1568).

Null in, null out: a line with no known climb (outside the terrain
model's coverage, or not yet sampled) gets no estimate, because a rate
applied to a flat line would quote a walking time for a mountain.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import Any

from track.day_breakdown import day_breakdown
from track.speeds import munter_units

logger = logging.getLogger(__name__)

ROUND_TO_S = 600
_SECONDS_PER_HOUR = 3600
#: Which rate times each kind of row, and which height it climbs or loses.
_RATES = {"climb": ("up", "ascent_m"), "descent": ("down", "descent_m")}


def munter_duration_s(
    rows: Iterable[dict[str, Any]], pace: dict[str, float]
) -> int | None:
    """Return how long a line's climbs and descents take at a pace.

    Args:
        rows: The line's untimed ``track.day_breakdown`` rows.
        pace: ``{"up": munter, "down": munter}``, units an hour.

    Returns:
        Whole seconds rounded to the nearest ten minutes (never below ten
        minutes for a line of any length), or None when the line has no
        rows, a height is unknown, or it takes no time.

    """
    hours = 0.0
    counted = 0
    for row in rows:
        if row.get("kind") not in _RATES:
            continue
        direction, height_key = _RATES[row["kind"]]
        height = row.get(height_key)
        if height is None:
            return None
        rate = pace[direction]
        if rate <= 0:
            return None
        units = munter_units(max(row.get("distance_m") or 0.0, 0.0), max(height, 0.0))
        hours += units / rate
        counted += 1
    if not counted or hours <= 0:
        return None
    rounded = round(hours * _SECONDS_PER_HOUR / ROUND_TO_S) * ROUND_TO_S
    return int(max(rounded, ROUND_TO_S))


def estimate_for(
    points: Sequence[Any],
    render: dict[str, Any],
    samples: dict[str, Any] | None,
    pace: dict[str, float],
) -> int | None:
    """Return a line's estimate at a pace, from its render.

    Args:
        points: The stored line.
        render: Its ``track.render`` record (``current_render``).
        samples: The slope record the render was built from, or None.
        pace: ``{"up": munter, "down": munter}``.

    Returns:
        ``munter_duration_s`` of the line's untimed breakdown.

    """
    rows = day_breakdown(points, render, samples=samples, timing=None, summary=None)
    return munter_duration_s(rows, pace)
