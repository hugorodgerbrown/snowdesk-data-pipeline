"""
apps/explorer/services/legs.py — the day as the GPX Explorer shows it: legs.

``track.day_breakdown`` cuts a day finely: every stop is a row, a stop
splits the climb or descent it falls in, and the walk to a cabin or a few
metres of drift can come out as its own "Climb · 2 m". Hugo (23 Nov 2026):
"There needs to be some kind of minimum criteria for a climb (or descent)
to be cut as a leg." The explorer shows the day as a reader would cut it
looking at the map: lift, run, lift, run.

``simplify`` turns the breakdown into those legs, in three steps, until
nothing changes:

1. **Stops fold into the leg they interrupt.** A stop is a pause, not a
   leg: its time joins the row before it (the next, at the very start),
   as standing time, never moving time.
2. **Like joins like.** Two climbs, or two descents, side by side are one
   leg. Two lifts side by side stay two: they are two rides.
3. **A small climb or descent is not a leg.** One that gains or loses
   less than ``MIN_LEG_HEIGHT_M`` joins its neighbour: the climb or
   descent beside it where there is one, the lift beside it otherwise. A
   joined climb and descent become whichever way the pair went further.

Every figure is a sum of the rows joined, so the day's totals (distance,
height, moving time, total time) are what the breakdown's were. Pure: no
Django, no I/O.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

#: How far a climb or a descent must go up or down to be a leg of its own.
MIN_LEG_HEIGHT_M = 50.0


def _add(first: float | None, second: float | None) -> float | None:
    """Return two figures' sum, None when either is unknown.

    Args:
        first: One figure, or None.
        second: The other, or None.

    Returns:
        The sum, or None.

    """
    if first is None or second is None:
        return None
    return first + second


def _height(row: dict[str, Any]) -> float:
    """Return how far a climb went up or a descent went down.

    Args:
        row: A climb or descent row.

    Returns:
        Its ascent for a climb, its descent for a descent, in metres.

    """
    key = "ascent_m" if row["kind"] == "climb" else "descent_m"
    return float(row.get(key) or 0.0)


def join(first: dict[str, Any], second: dict[str, Any], kind: str) -> dict[str, Any]:
    """Return two adjacent rows as one, of ``kind``.

    Args:
        first: The earlier row.
        second: The row straight after it.
        kind: The joined row's kind.

    Returns:
        A row spanning both, its figures summed and its ends theirs.

    """
    joined = dict(first)
    joined.update(
        {
            "kind": kind,
            "to": second["to"],
            "point_to": second["point_to"],
            "to_m": second.get("to_m"),
            "ele_to": second.get("ele_to"),
            "distance_m": (first.get("distance_m") or 0.0)
            + (second.get("distance_m") or 0.0),
            "ascent_m": _add(first.get("ascent_m"), second.get("ascent_m")),
            "descent_m": _add(first.get("descent_m"), second.get("descent_m")),
            "duration_s": _add(first.get("duration_s"), second.get("duration_s")),
            "moving_s": _add(first.get("moving_s"), second.get("moving_s")),
        }
    )
    if kind != "lift":
        joined["lift_kind"] = None
    for key in ("lon", "lat", "along_m"):
        joined.pop(key, None)
    return joined


def _joined_kind(first: dict[str, Any], second: dict[str, Any]) -> str:
    """Return the kind two joined rows take.

    A lift stays a lift; otherwise the pair is a climb when it went up
    further than it came down, and a descent when not.

    Args:
        first: The earlier row.
        second: The later row.

    Returns:
        "lift", "climb" or "descent".

    """
    if "lift" in (first["kind"], second["kind"]):
        return "lift"
    up = (first.get("ascent_m") or 0.0) + (second.get("ascent_m") or 0.0)
    down = (first.get("descent_m") or 0.0) + (second.get("descent_m") or 0.0)
    return "climb" if up > down else "descent"


def _fold_stops(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the rows with each stop folded into the row before it.

    A stop's segments are its neighbour's, so only its time moves: into
    the row before it, or the row after a stop that opens the day.

    Args:
        rows: The day's rows, in order.

    Returns:
        The rows with no stop among them.

    """
    out: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for row in rows:
        if row["kind"] == "stop":
            if out:
                out[-1] = {
                    **out[-1],
                    "duration_s": _add(
                        out[-1].get("duration_s"), row.get("duration_s")
                    ),
                }
            else:
                pending.append(row)
            continue
        for stop in pending:
            row = {
                **row,
                "duration_s": _add(row.get("duration_s"), stop.get("duration_s")),
            }
        pending = []
        out.append(row)
    return out


def _join_alike(rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """Return the rows with each run of climbs, or of descents, as one.

    Args:
        rows: The day's rows, with no stops.

    Returns:
        The rows, and whether any were joined.

    """
    out: list[dict[str, Any]] = []
    changed = False
    for row in rows:
        if out and row["kind"] == out[-1]["kind"] and row["kind"] != "lift":
            out[-1] = join(out[-1], row, row["kind"])
            changed = True
        else:
            out.append(row)
    return out, changed


def _join_smallest(rows: list[dict[str, Any]], min_height_m: float) -> bool:
    """Join the smallest too-small climb or descent into a neighbour, in place.

    Args:
        rows: The day's rows, with no stops.
        min_height_m: The height a climb or descent needs to stand alone.

    Returns:
        Whether a row was joined.

    """
    small = [
        (_height(row), i)
        for i, row in enumerate(rows)
        if row["kind"] != "lift" and _height(row) < min_height_m
    ]
    if not small or len(rows) < 2:
        return False
    _, i = min(small)
    before = rows[i - 1] if i > 0 else None
    after = rows[i + 1] if i + 1 < len(rows) else None
    # A climb or descent beside it takes it before a lift does.
    if after is None or (
        before is not None and (before["kind"] != "lift" or after["kind"] == "lift")
    ):
        start = i - 1
    else:
        start = i
    first, second = rows[start], rows[start + 1]
    rows[start : start + 2] = [join(first, second, _joined_kind(first, second))]
    return True


def simplify(
    rows: list[dict[str, Any]], min_height_m: float = MIN_LEG_HEIGHT_M
) -> list[dict[str, Any]]:
    """Return a day's breakdown rows as the legs the explorer shows.

    Args:
        rows: ``track.day_breakdown`` rows, in order.
        min_height_m: The height a climb or descent needs to stand alone.

    Returns:
        Lift, climb and descent rows: no stops, no two climbs or two
        descents side by side, and no climb or descent under
        ``min_height_m`` while it has a neighbour to join.

    """
    legs = _fold_stops(rows)
    while True:
        legs, _ = _join_alike(legs)
        if not _join_smallest(legs, min_height_m):
            break
    logger.debug("Explorer legs: %s rows -> %s legs", len(rows), len(legs))
    return legs
