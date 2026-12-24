"""
tests/routes/gap_day.py — a saved day with a lift ridden out of signal (SNOW-1740).

Shared by the tests of ``find_missed_lifts``: the service that adds the
ride (``tests/routes/test_edits.py``), the route and tour tasks, and the
command. The day is stored as an upload saved before PR #2080 was: its
chair is a stored ride, and its cable car, hidden in a signal gap that
ends on a stale fix, is not.
"""

from __future__ import annotations

from typing import Any

# Metres in a degree of latitude, near enough for a synthetic line.
_M_PER_DEGREE_LAT = 111_195.0

#: The ride the upload stored: the chair, 0 s to 300 s.
STORED_RIDE = [0, 300, "chairlift"]
#: The signal gap the upload recorded: the cable car, out of signal.
GAP = [660, 895]
#: The ride the upload missed, in the record's seconds.
MISSED = [660, 903]


def gap_day_points() -> list[list[Any]]:
    """Return a timed day on one meridian, about 2,380 m long.

    A chair up (0-300 s, stored as a ride), a run down, a wait at the
    bottom station, then the Mont Gelée shape: a 235 s gap ending on a
    stale fix with the top's height 220 m up the line, the top 600 m on
    eight seconds later, a wait and a run down. The missed ride runs from
    660 s to 903 s, about 1,110 m to 1,930 m along the line.

    Returns:
        ``[lon, lat, ele, t]`` points.

    """
    points: list[list[Any]] = []
    north, ele, t = 0.0, 2000.0, 0

    def add() -> None:
        """Log the current position."""
        points.append([7.0, round(46.0 + north / _M_PER_DEGREE_LAT, 7), ele, t])

    add()
    for step, climb, seconds, count in (
        (22.0, 10.0, 10, 30),
        (15.0, -10.0, 10, 30),
        (0.0, 0.0, 10, 6),
        (220.0, 263.0, 235, 1),
        (600.0, 0.0, 8, 1),
        (0.0, 0.0, 10, 6),
        (15.0, -8.0, 10, 30),
    ):
        for _ in range(count):
            north, ele, t = north + step, round(ele + climb, 1), t + seconds
            add()
    return points


def gap_day_timing() -> dict[str, Any]:
    """Return the day's timing record: the chair stored, the gap recorded.

    Returns:
        ``track.timing``'s record, its rides named and checked.

    """
    return {
        "v": 1,
        "paused_s": 0,
        "pauses": [],
        "gaps": [list(GAP)],
        "lifts": [list(STORED_RIDE)],
        "lifts_checked": True,
    }
