"""
track/runs.py — a recorded day cut into the runs its owner can choose (SNOW-1732).

Choose runs lists every climb and descent of a recording and keeps the
ones the owner ticks, as windows of the original (``kept``). This module
finds them, pure of Django like the rest of ``track/``:
``apps.routes.services.edits.recording_runs`` reads the row's original,
asks here, and answers the chooser.

A RUN is one of ``track.legs.detect_legs``'s legs, walked over the
original on terrain-model heights (the file's own where the terrain walk
has not landed), so the climbs and descents are the ones the profile
draws. On a recording with times, the lift rides are cut OUT of every
leg: a ride is never offered and never kept, so "all runs" leaves the
lifts behind. A line with no time has no rides to cut, so it offers its
climbs and descents as they are.

A run with less than ``MIN_RUN_VERTICAL_M`` of its own vertical (the
climb of a climb, the drop of a descent) is not offered: a 30 m roll
between two real runs is noise in a list of the day (Hugo, 2026-12-23).

Every distance is in metres along the ORIGINAL's stored points, a gap
adding none (``track.stretches``), which is the scale ``kept`` windows are
written in.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from track.legs import detect_legs
from track.slope_samples import cumulative_distances, split_record
from track.stretches import clean_breaks, split
from track.terrain_heights import has_terrain_heights, terrain_points
from track.trim import TrimError, cut_line

logger = logging.getLogger(__name__)

#: The least vertical a run is offered with, in metres (Hugo, 2026-12-23).
MIN_RUN_VERTICAL_M = 50.0

#: Shorter than this, in metres, a piece left between two rides is no run.
_MIN_PIECE_M = 1.0

#: Decimal places a run's drawn line keeps: about a metre, enough to draw.
_LINE_PRECISION = 5

CLIMB = "climb"
DESCENT = "descent"


@dataclass(frozen=True)
class Run:
    """One climb or descent of a recording, as the chooser lists it.

    Attributes:
        kind: ``"climb"`` or ``"descent"``.
        from_m: Where it starts, metres along the original's stored points.
        to_m: Where it ends.
        ascent_m: The climb inside it, terrain heights where there are any.
        descent_m: The drop inside it, as a positive magnitude.
        t_from: The original time of its first point, seconds from the
            recording's start, or None for an untimed line.
        t_to: The original time of its last point, or None.
        line: Its points, ``[lon, lat]``, to draw it on the map.

    """

    kind: str
    from_m: float
    to_m: float
    ascent_m: float
    descent_m: float
    t_from: int | None
    t_to: int | None
    line: list[list[float]]

    @property
    def vertical_m(self) -> float:
        """Return the run's own vertical: a climb's ascent, a descent's drop."""
        return self.ascent_m if self.kind == CLIMB else self.descent_m


@dataclass(frozen=True)
class DayRuns:
    """What the chooser can offer for one recording.

    Attributes:
        ready: Whether the line has heights to find runs on. An untimed
            file without heights is not ready until its terrain walk lands.
        runs: The runs, in order along the line; empty when not ready.

    """

    ready: bool
    runs: list[Run]


def _heights_of(points: Sequence[Sequence[Any]]) -> bool:
    """Return whether every point carries a numeric height."""
    return all(
        len(point) > 2
        and isinstance(point[2], int | float)
        and not isinstance(point[2], bool)
        for point in points
    )


def _subtract(
    span: tuple[float, float], holes: Sequence[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Return what is left of a span once every hole is cut out of it.

    Args:
        span: ``(from_m, to_m)``.
        holes: ``(from_m, to_m)`` ranges, any order, any overlap.

    Returns:
        The pieces left, in order, each at least ``_MIN_PIECE_M`` long.

    """
    pieces = [span]
    for hole_from, hole_to in sorted(holes):
        kept: list[tuple[float, float]] = []
        for start, end in pieces:
            if hole_to <= start or hole_from >= end:
                kept.append((start, end))
                continue
            if hole_from > start:
                kept.append((start, hole_from))
            if hole_to < end:
                kept.append((hole_to, end))
        pieces = kept
    return [(start, end) for start, end in pieces if end - start >= _MIN_PIECE_M]


def _climb_between(
    geometry: list[list[Any]], cumulative: list[float], from_m: float, to_m: float
) -> tuple[float, float]:
    """Return the ascent and the descent over part of a height series.

    The ends are interpolated, so a piece that starts between two vertices
    counts only its own share of that step.

    Args:
        geometry: ``[lon, lat, ele]`` with every height set.
        cumulative: Its cumulative distances.
        from_m: Where the part starts, metres along ``geometry``.
        to_m: Where it ends.

    Returns:
        ``(ascent_m, descent_m)``, both positive.

    """
    ascent = descent = 0.0
    for index in range(1, len(geometry)):
        low, high = cumulative[index - 1], cumulative[index]
        if high <= from_m or low >= to_m or high <= low:
            continue
        share = (min(high, to_m) - max(low, from_m)) / (high - low)
        step = (float(geometry[index][2]) - float(geometry[index - 1][2])) * share
        if step > 0:
            ascent += step
        else:
            descent -= step
    return ascent, descent


def _stretch_runs(
    stored: list[list[Any]],
    geometry: list[list[Any]],
    offset_m: float,
    lifts_m: Sequence[tuple[float, float]],
) -> list[Run]:
    """Return one stretch's runs, in metres along the whole original.

    Args:
        stored: The stretch's stored points.
        geometry: The same stretch on the heights to read (terrain or own).
        offset_m: The kept metres before this stretch.
        lifts_m: The rides to leave out, metres along the whole original.

    Returns:
        The stretch's runs, rides cut out and short ones dropped.

    """
    stored_cumulative = cumulative_distances(stored)
    terrain_cumulative = cumulative_distances(geometry)
    if not stored_cumulative or not terrain_cumulative or terrain_cumulative[-1] <= 0:
        return []
    stored_m = stored_cumulative[-1]
    # The terrain track's boundary points are rounded, so it measures a
    # hair off the stored line it lies on: a place is carried by share.
    scale = stored_m / terrain_cumulative[-1]
    runs: list[Run] = []
    for leg in detect_legs(geometry):
        span = (
            offset_m + terrain_cumulative[leg.start] * scale,
            offset_m + terrain_cumulative[leg.end] * scale,
        )
        for from_m, to_m in _subtract(span, lifts_m):
            ascent, descent = _climb_between(
                geometry,
                terrain_cumulative,
                (from_m - offset_m) / scale,
                (to_m - offset_m) / scale,
            )
            kind = CLIMB if ascent - descent > 0 else DESCENT
            if (ascent if kind == CLIMB else descent) < MIN_RUN_VERTICAL_M:
                continue
            try:
                cut = cut_line(stored, from_m - offset_m, to_m - offset_m)
            except TrimError:
                continue
            runs.append(
                Run(
                    kind=kind,
                    from_m=round(from_m, 1),
                    to_m=round(to_m, 1),
                    ascent_m=ascent,
                    descent_m=descent,
                    t_from=cut.t_from,
                    t_to=cut.t_to,
                    line=[
                        [
                            round(float(point[0]), _LINE_PRECISION),
                            round(float(point[1]), _LINE_PRECISION),
                        ]
                        for point in cut.points
                    ],
                )
            )
    return runs


def day_runs(
    points: list[list[Any]],
    samples: dict[str, Any] | None,
    breaks: Sequence[int] | None = None,
    lifts_m: Sequence[tuple[float, float]] = (),
) -> DayRuns:
    """Return the runs of a recording's original, for the chooser.

    Args:
        points: The original's stored points, timed or not.
        samples: Its slope record (terrain heights), or None.
        breaks: Its own gaps, or None.
        lifts_m: Its lift rides, ``(from_m, to_m)`` metres along it; empty
            for an untimed line, which offers climbs and descents only.

    Returns:
        The ``DayRuns``. Not ready when no stretch has heights to read:
        neither terrain heights nor a height on every stored point.

    """
    cleaned = clean_breaks(breaks, len(points))
    stretches = split(points, cleaned)
    terrain = has_terrain_heights(samples)
    records = (
        split_record(samples, len(stretches)) if terrain else [None] * len(stretches)
    )
    ready = False
    runs: list[Run] = []
    offset_m = 0.0
    for stretch, record in zip(stretches, records, strict=True):
        if terrain and has_terrain_heights(record):
            geometry = terrain_points(stretch, record)
        else:
            geometry = [list(point[:3]) for point in stretch]
        if _heights_of(geometry):
            ready = True
            runs.extend(_stretch_runs(stretch, geometry, offset_m, lifts_m))
        stored = cumulative_distances(stretch)
        offset_m += stored[-1] if stored else 0.0
    if not ready:
        logger.debug("runs: %d points without heights, not ready", len(points))
        return DayRuns(ready=False, runs=[])
    return DayRuns(ready=True, runs=runs)
