"""
track/pace.py — a recorded day's pace record, and a pace read from many days.

SNOW-1650. Snowdesk learns your climbing and descending pace, as Munter
rates, from the tours you record. Three pure steps:

1. ``pace_record`` turns one recorded day's ``track.day_breakdown`` rows
   into a slim **pace record**: how many lift rides it had, and for its
   climbs and its descents the Munter units, the leg time and the height.
   Only legs that can be read count: a climb of at least
   ``MIN_LEG_HEIGHT_M`` up over at least ``MIN_LEG_S`` of leg time, and a
   descent likewise down. Leg time is the row's ``duration_s``: stops of
   ten minutes or more and lift rides are rows of their own
   (``docs/decisions/speeds-read-over-leg-time.md``).
2. ``merge_records`` sums the records of one date, so two trips on one
   day count as one day.
3. ``recorded_rate`` reads a rate from the latest days' records: Σunits
   over Σhours, and m/h as Σheight over Σhours. Down reads only days with
   no lift ride, so laps on a piste don't make you look fast. A rate stands
   once ``MIN_DAYS`` days and ``MIN_TOTAL_HEIGHT_M`` of height hold it.

``estimated_m_per_h`` turns a Munter rate someone set by hand into the m/h
it is near on a typical tour: 1 km along for every 200 m of height.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
import math
from collections.abc import Iterable
from typing import Any

from track.speeds import munter_units, round_munter

logger = logging.getLogger(__name__)

#: The record's shape. Bump it when a field's meaning changes.
PACE_RECORD_VERSION = 1

#: The least height a climb or descent must go to count toward a pace.
MIN_LEG_HEIGHT_M = 100.0

#: The least leg time, seconds, a climb or descent must take to count.
MIN_LEG_S = 600

#: How many days, and how much height, a recorded rate needs to stand.
MIN_DAYS = 2
MIN_TOTAL_HEIGHT_M = 500.0

#: How many of the latest touring days a recorded rate reads.
WINDOW_DAYS = 10

#: The textbook rates on skis: 4 going up, 10 coming down.
DEFAULT_MUNTER = {"up": 4.0, "down": 10.0}

#: A typical tour's gradient, for a set rate's m/h: metres of height per
#: kilometre along.
TYPICAL_HEIGHT_PER_KM = 200.0

_SECONDS_PER_HOUR = 3600
_KINDS = {"climb": "ascent_m", "descent": "descent_m"}


def _empty() -> dict[str, float]:
    """Return a kind's sums with nothing in them.

    Returns:
        ``{"units": 0, "seconds": 0, "metres": 0}``.

    """
    return {"units": 0.0, "seconds": 0.0, "metres": 0.0}


def pace_record(rows: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Return one recorded day's pace record, or None for an untimed day.

    Args:
        rows: The day's ``track.day_breakdown`` rows.

    Returns:
        ``{"v", "lifts", "climb": {"units", "seconds", "metres"},
        "descent": {...}}``; None when the day has no rows or no times.

    """
    listed = list(rows)
    if not listed or any(row.get("duration_s") is None for row in listed):
        return None
    record: dict[str, Any] = {
        "v": PACE_RECORD_VERSION,
        "lifts": sum(1 for row in listed if row["kind"] == "lift"),
    }
    for kind, height_key in _KINDS.items():
        sums = _empty()
        for row in listed:
            height = row.get(height_key)
            seconds = row["duration_s"]
            if row["kind"] != kind or height is None:
                continue
            if height < MIN_LEG_HEIGHT_M or seconds < MIN_LEG_S:
                continue
            sums["units"] += munter_units(row.get("distance_m") or 0.0, height)
            sums["seconds"] += seconds
            sums["metres"] += height
        record[kind] = {key: round(value, 3) for key, value in sums.items()}
    return record


def merge_records(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Return one day's records summed into one.

    Args:
        records: The pace records of trips on one date.

    Returns:
        A record whose lifts and sums are theirs added together.

    """
    merged: dict[str, Any] = {"v": PACE_RECORD_VERSION, "lifts": 0}
    for kind in _KINDS:
        merged[kind] = _empty()
    for record in records:
        merged["lifts"] += int(record.get("lifts") or 0)
        for kind in _KINDS:
            part = record.get(kind) or {}
            for key in ("units", "seconds", "metres"):
                merged[kind][key] += float(part.get(key) or 0.0)
    return merged


def is_touring_day(record: dict[str, Any]) -> bool:
    """Return whether a day's record can tell a pace.

    A day counts when it has a climb that counts, or a descent that counts
    and no lift ride. A day of piste laps holds neither, so it does not
    take one of the ``WINDOW_DAYS`` places.

    Args:
        record: A day's (merged) pace record.

    Returns:
        True for a touring day.

    """
    if (record.get("climb") or {}).get("seconds"):
        return True
    return not record.get("lifts") and bool(
        (record.get("descent") or {}).get("seconds")
    )


def recorded_rate(days: Iterable[dict[str, Any]], direction: str) -> dict[str, Any]:
    """Return the rate the days hold for one direction.

    Args:
        days: Each day's merged record, the latest ``WINDOW_DAYS`` touring
            days.
        direction: ``"up"`` (climbs) or ``"down"`` (descents, from days
            with no lift ride only).

    Returns:
        ``{"munter", "m_per_h", "days", "metres", "stands"}``: the rate and
        its m/h (None when no day holds any), how many days and metres it
        is read over, and whether that is enough (``MIN_DAYS`` and
        ``MIN_TOTAL_HEIGHT_M``).

    """
    kind = "climb" if direction == "up" else "descent"
    sums = _empty()
    count = 0
    for record in days:
        if kind == "descent" and record.get("lifts"):
            continue
        part = record.get(kind) or {}
        if not part.get("seconds"):
            continue
        count += 1
        for key in sums:
            sums[key] += float(part.get(key) or 0.0)
    hours = sums["seconds"] / _SECONDS_PER_HOUR
    return {
        "munter": round_munter(sums["units"] / hours) if hours else None,
        "m_per_h": _to_ten(sums["metres"] / hours) if hours else None,
        "days": count,
        "metres": round(sums["metres"]),
        "stands": count >= MIN_DAYS and sums["metres"] >= MIN_TOTAL_HEIGHT_M,
    }


def _to_ten(value: float) -> int:
    """Return a figure rounded half up to the nearest ten.

    Args:
        value: The figure.

    Returns:
        232 → 230; 235 → 240.

    """
    return int(math.floor(value / 10 + 0.5) * 10)


def estimated_m_per_h(munter: float) -> int:
    """Return the m/h a Munter rate is near on a typical tour.

    At ``TYPICAL_HEIGHT_PER_KM`` a kilometre along is 1 + 2 = 3 units for
    200 m of height, so the height an hour is ``munter / 3 × 200``.

    Args:
        munter: Units an hour.

    Returns:
        Metres of height an hour, to the nearest ten: M4 → 270.

    """
    units_per_km = 1 + TYPICAL_HEIGHT_PER_KM / 100
    return _to_ten(munter / units_per_km * TYPICAL_HEIGHT_PER_KM)
