"""
track/speeds.py — speed and Munter rate, per row and for the day.

SNOW-1545 gave the GPX Explorer two speeds; SNOW-1649 reads them over a
leg's own time and adds the Munter rate beside them:

* **ascent speed** — vertical metres an hour on a climb: the row's
  ``ascent_m`` over its leg time, "250 m/h";
* **descent speed** — average kilometres an hour on a descent: the row's
  ``distance_m`` over its leg time, "5 km/h";
* **Munter rate** — Munter units an hour on a climb or a descent. One
  unit is a kilometre along the ground or 100 metres of height (ascent on
  a climb, descent on a descent), so a rate of 4 is the textbook pace on
  skis going up and 10 coming down. Printed "M3.7" below 10 and "M14"
  from 10 up (``round_munter``).

**Leg time** is the time from a leg's start to its end, less any stop
folded into it (Hugo, 9 Dec 2026: "leg time, breathers in"). Moving time
left out every breather and skin change, so a climb read 549 m/h and
M7.1 on Hugo's own days when the hours it took gave 250 m/h and M3.7
(``docs/decisions/speeds-read-over-leg-time.md``). On a
``track.day_breakdown`` row, stops of ``STOP_MIN_S`` or more and lift
rides are rows of their own, so the leg time is the row's ``duration_s``.
On one of the Explorer's legs (``apps.explorer.services.legs``) it is
``leg_s``, which leaves out the stops the legs fold in. ``leg_seconds``
reads whichever the row carries.

The day figures are the same sums over every climb, and every descent:
total height (or ground, or units) over total leg time, not an average of
the rows' figures, so a two-minute climb weighs what two minutes do.

A figure is None when it cannot be read: an untimed day, a row of under
``MIN_LEG_S`` (a few seconds of a fix's scatter would read as hundreds of
metres an hour), a climb or descent with no height known, and any lift or
stop row.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

_SECONDS_PER_HOUR = 3600

#: The least leg time, seconds, a speed or rate is read over: under a
#: minute, a row is a few fixes, and their scatter is the speed.
MIN_LEG_S = 60

#: Metres of height worth one Munter unit, as a kilometre along is.
MUNTER_HEIGHT_M_PER_UNIT = 100.0

#: The rate from which Munter is printed whole ("M14", not "M14.2").
MUNTER_WHOLE_FROM = 10.0

# Decimal places a descent speed is kept to; an ascent speed is whole
# metres an hour.
_KM_PER_H_PRECISION = 1

# The kinds that have a speed and a rate, and the height each counts.
_HEIGHT_KEY = {"climb": "ascent_m", "descent": "descent_m"}


def leg_seconds(row: dict[str, Any]) -> float | None:
    """Return a row's leg time: its ``leg_s`` where it has one, else its span.

    Args:
        row: A ``track.day_breakdown`` row, or one of the Explorer's legs.

    Returns:
        Seconds, or None on an untimed row.

    """
    seconds = row["leg_s"] if "leg_s" in row else row.get("duration_s")
    return None if seconds is None else float(seconds)


def _readable(seconds: float | None) -> float | None:
    """Return a span when it is long enough to read a figure over.

    Args:
        seconds: The leg time, or None.

    Returns:
        The span when it is at least ``MIN_LEG_S``, else None.

    """
    if seconds is None or seconds < MIN_LEG_S:
        return None
    return seconds


def _ascent_m_per_h(ascent_m: float | None, seconds: float | None) -> float | None:
    """Return vertical metres an hour, or None when it cannot be read.

    Args:
        ascent_m: Height climbed.
        seconds: Leg time it took.

    Returns:
        Whole metres an hour, or None.

    """
    span = _readable(seconds)
    if ascent_m is None or span is None:
        return None
    return float(round(ascent_m / span * _SECONDS_PER_HOUR))


def _descent_km_per_h(distance_m: float | None, seconds: float | None) -> float | None:
    """Return average kilometres an hour, or None when it cannot be read.

    Args:
        distance_m: Ground covered.
        seconds: Leg time it took.

    Returns:
        Kilometres an hour to one decimal place, or None.

    """
    span = _readable(seconds)
    if distance_m is None or span is None:
        return None
    return round(distance_m / 1000 / (span / _SECONDS_PER_HOUR), _KM_PER_H_PRECISION)


def round_munter(rate: float) -> float:
    """Return a Munter rate as it is printed: one decimal under 10, whole above.

    Args:
        rate: Units an hour.

    Returns:
        3.74 → 3.7; 3.75 → 3.8; 14.2 → 14.0; 14.5 → 15.0.

    """
    # Half up, not Python's half-to-even: 14.5 prints "M15".
    if rate < MUNTER_WHOLE_FROM:
        return math.floor(rate * 10 + 0.5) / 10
    return float(math.floor(rate + 0.5))


def munter_units(distance_m: float, height_m: float) -> float:
    """Return a stretch's Munter units: km along plus height over 100 m.

    Args:
        distance_m: Ground covered.
        height_m: Height gained (a climb) or lost (a descent).

    Returns:
        Units, unrounded.

    """
    return distance_m / 1000 + height_m / MUNTER_HEIGHT_M_PER_UNIT


def _munter(
    distance_m: float | None, height_m: float | None, seconds: float | None
) -> float | None:
    """Return Munter units an hour, or None when it cannot be read.

    Args:
        distance_m: Ground covered.
        height_m: Height gained or lost.
        seconds: Leg time it took.

    Returns:
        The rate, rounded by ``round_munter``, or None.

    """
    span = _readable(seconds)
    if distance_m is None or height_m is None or span is None:
        return None
    return round_munter(munter_units(distance_m, height_m) / (span / _SECONDS_PER_HOUR))


def row_speed(row: dict[str, Any]) -> float | None:
    """Return one row's speed: m/h on a climb, km/h on a descent.

    Args:
        row: A ``track.day_breakdown`` row, or one of the Explorer's legs.

    Returns:
        The climb's ascent speed or the descent's descent speed, over its
        leg time; None for a lift or a stop, or when it cannot be read.

    """
    if row["kind"] == "climb":
        return _ascent_m_per_h(row.get("ascent_m"), leg_seconds(row))
    if row["kind"] == "descent":
        return _descent_km_per_h(row.get("distance_m"), leg_seconds(row))
    return None


def row_munter(row: dict[str, Any]) -> float | None:
    """Return one row's Munter rate, over its leg time.

    Args:
        row: A ``track.day_breakdown`` row, or one of the Explorer's legs.

    Returns:
        Units an hour on a climb (height is its ascent) or a descent
        (height is its descent); None for a lift or a stop, or when it
        cannot be read.

    """
    height_key = _HEIGHT_KEY.get(row["kind"])
    if height_key is None:
        return None
    return _munter(row.get("distance_m"), row.get(height_key), leg_seconds(row))


def _total(values: Iterable[float | None], count: int) -> float | None:
    """Return a figure's sum over rows, or None when any row lacks it.

    Args:
        values: The figure on each row.
        count: How many rows there are; a sum over none is None.

    Returns:
        The sum, or None.

    """
    total = 0.0
    for value in values:
        if value is None:
            return None
        total += float(value)
    return total if count else None


def day_speeds(rows: Iterable[dict[str, Any]]) -> dict[str, float | None]:
    """Return the day's speeds and Munter rates over every climb and descent.

    Args:
        rows: The day's ``track.day_breakdown`` rows, or its legs.

    Returns:
        ``{"ascent_m_per_h", "descent_km_per_h", "ascent_munter",
        "descent_munter"}``, each None when it cannot be read.

    """
    listed = list(rows)
    figures: dict[str, float | None] = {}
    for kind, speed, munter in (
        ("climb", "ascent_m_per_h", "ascent_munter"),
        ("descent", "descent_km_per_h", "descent_munter"),
    ):
        legs = [row for row in listed if row["kind"] == kind]
        seconds = _total((leg_seconds(row) for row in legs), len(legs))
        distance = _total((row.get("distance_m") for row in legs), len(legs))
        height = _total((row.get(_HEIGHT_KEY[kind]) for row in legs), len(legs))
        figures[speed] = (
            _ascent_m_per_h(height, seconds)
            if kind == "climb"
            else _descent_km_per_h(distance, seconds)
        )
        figures[munter] = _munter(distance, height, seconds)
    return figures
