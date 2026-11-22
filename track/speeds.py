"""
track/speeds.py — ascent and descent speed, per row and for the day (SNOW-1545).

The GPX Explorer quotes two speeds, each over MOVING time, so neither a
stop nor a lift ride flatters or drags it (the GPX Explorer brief's
question 6, as SNOW-1545 scoped it):

* **ascent speed** — vertical metres an hour on a climb: the row's
  ``ascent_m`` over its ``moving_s``, "380 m/h";
* **descent speed** — average kilometres an hour on a descent: the row's
  ``distance_m`` over its ``moving_s``, "34 km/h".

The rows are ``track.day_breakdown``'s. A row's moving time already
leaves out every pause and ride inside it, so these divide and nothing
else. The day figures are the same sums over every climb, and every
descent: total height over total moving time, not an average of the
rows' speeds, so a two-minute climb weighs what two minutes do.

A speed is None when it cannot be read: an untimed day, a row moving
for less than ``MIN_MOVING_S`` (a few seconds of a fix's scatter would
read as hundreds of metres an hour), a climb with no height known, and
any lift or stop row.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

logger = logging.getLogger(__name__)

_SECONDS_PER_HOUR = 3600

#: The least moving time, seconds, a speed is read over: under a minute,
#: a row is a few fixes, and their scatter is the speed.
MIN_MOVING_S = 60

# Decimal places a descent speed is kept to; an ascent speed is whole
# metres an hour.
_KM_PER_H_PRECISION = 1


def _ascent_m_per_h(ascent_m: float | None, moving_s: float | None) -> float | None:
    """Return vertical metres an hour, or None when it cannot be read.

    Args:
        ascent_m: Height climbed.
        moving_s: Moving seconds it took.

    Returns:
        Whole metres an hour, or None.

    """
    if ascent_m is None or not moving_s or moving_s < MIN_MOVING_S:
        return None
    return float(round(ascent_m / moving_s * _SECONDS_PER_HOUR))


def _descent_km_per_h(distance_m: float | None, moving_s: float | None) -> float | None:
    """Return average kilometres an hour, or None when it cannot be read.

    Args:
        distance_m: Ground covered.
        moving_s: Moving seconds it took.

    Returns:
        Kilometres an hour to one decimal place, or None.

    """
    if distance_m is None or not moving_s or moving_s < MIN_MOVING_S:
        return None
    return round(
        distance_m / 1000 / (moving_s / _SECONDS_PER_HOUR), _KM_PER_H_PRECISION
    )


def row_speed(row: dict[str, Any]) -> float | None:
    """Return one row's speed: m/h on a climb, km/h on a descent.

    Args:
        row: A ``track.day_breakdown`` row.

    Returns:
        The climb's ascent speed or the descent's descent speed; None for
        a lift or a stop, or when the row has no moving time.

    """
    if row["kind"] == "climb":
        return _ascent_m_per_h(row.get("ascent_m"), row.get("moving_s"))
    if row["kind"] == "descent":
        return _descent_km_per_h(row.get("distance_m"), row.get("moving_s"))
    return None


def _total(rows: list[dict[str, Any]], key: str) -> float | None:
    """Return a key's sum over rows, or None when any row lacks it.

    Args:
        rows: Rows of one kind.
        key: The figure to add.

    Returns:
        The sum, or None.

    """
    total = 0.0
    for row in rows:
        value = row.get(key)
        if value is None:
            return None
        total += float(value)
    return total if rows else None


def day_speeds(rows: Iterable[dict[str, Any]]) -> dict[str, float | None]:
    """Return the day's ascent and descent speed over every climb and descent.

    Args:
        rows: The day's ``track.day_breakdown`` rows.

    Returns:
        ``{"ascent_m_per_h", "descent_km_per_h"}``, each None when it
        cannot be read.

    """
    listed = list(rows)
    climbs = [row for row in listed if row["kind"] == "climb"]
    descents = [row for row in listed if row["kind"] == "descent"]
    return {
        "ascent_m_per_h": _ascent_m_per_h(
            _total(climbs, "ascent_m"), _total(climbs, "moving_s")
        ),
        "descent_km_per_h": _descent_km_per_h(
            _total(descents, "distance_m"), _total(descents, "moving_s")
        ),
    }
