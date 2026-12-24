"""
track/day_legs.py — a recorded day cut into the legs its owner edits (SNOW-1741).

Edit recording lists every climb, descent and lift of a recording in one
panel, and the owner marks missed lifts, joins runs, hides legs and trims
the ends. Every one of those is an edit of the ORIGINAL
(``apps.routes.services.edits``): this module cuts the original into the
PIECES the panel builds its rows from, pure of Django like the rest of
``track/``: ``apps.routes.services.edits.recording_legs`` reads the row's
original, its marks and its kept windows, asks here, and answers the
panel.

A PIECE is a stretch of the original that is one thing all along:

* part of one of ``track.legs.detect_legs``'s legs, walked over the
  original on terrain-model heights (the file's own where the terrain walk
  has not landed), so a climb or a descent is the one the profile draws;
* inside one lift or none: a lift is a ride detection found and the owner
  has not turned back into a run, or one the owner marked;
* wholly kept or wholly hidden.

So the line is split at every leg boundary, every lift's two ends, every
kept window's two ends and any EDGE the caller names (a removed ride's ends,
so selecting it again restores it exactly). Boundaries closer than
``_MIN_PIECE_M`` are one, the stronger kept: a stretch end, then a lift,
window or edge, then a leg's own turn. The pieces cover the whole line.

The pieces inside one lift, of one hidden state, become ONE lift piece
that carries them as ``under``: what the stretch would be without the
lift, so the panel can show Run before anything is saved.

A piece's KIND is the kind of the leg it lies in: ``"climb"``,
``"descent"``, or ``"lift"``. A stretch without heights has no legs, and
its pieces read as descents with no vertical, so they travel with their
neighbours in the panel. A piece under ``MIN_RUN_VERTICAL_M`` of its own
vertical gets no row of its own there (static/js/recording_edit_core.js).

Every distance is in metres along the ORIGINAL's stored points, a gap
adding none (``track.stretches``), which is the scale ``kept`` windows
and marks are written in. ``place_m`` finds the stored point at such a
distance, interpolated, for whoever needs a time or a place there.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Any

from track.legs import detect_legs
from track.slope_samples import cumulative_distances, split_record
from track.stretches import clean_breaks, split
from track.terrain_heights import has_terrain_heights, terrain_points
from track.trim import TrimError, cut_line

logger = logging.getLogger(__name__)

#: The least vertical a leg gets a row of its own with, in metres (Hugo,
#: 2026-12-23). Shorter pieces travel with a neighbour in the panel.
MIN_RUN_VERTICAL_M = 50.0

#: Closer than this, in metres, two boundaries are one.
_MIN_PIECE_M = 1.0

#: Decimal places a piece's drawn line keeps: about a metre, enough to draw.
_LINE_PRECISION = 5

CLIMB = "climb"
DESCENT = "descent"
LIFT = "lift"

#: Where a lift came from: detection at upload, or the owner's mark.
DETECTED = "detected"
ADDED = "added"


@dataclass(frozen=True)
class LiftSpan:
    """One lift in force on the original, as the panel names it.

    Attributes:
        from_m: Where the ride starts, metres along the original. For a
            detected ride, exactly ``track.lifts.ride_ranges_m``'s figure,
            which is what a removal names it by.
        to_m: Where it ends.
        source: ``DETECTED`` or ``ADDED``.
        kind: The lift's kind (``"gondola"`` …), or None when unknown.

    """

    from_m: float
    to_m: float
    source: str
    kind: str | None = None


@dataclass(frozen=True)
class Piece:
    """One stretch of the original that is one thing all along.

    Attributes:
        kind: ``"climb"``, ``"descent"`` or ``"lift"``.
        from_m: Where it starts, metres along the original's stored points.
        to_m: Where it ends.
        ascent_m: The climb inside it, terrain heights where there are any.
        descent_m: The drop inside it, as a positive magnitude.
        t_from: The original time of its first point, seconds from the
            recording's start, or None for an untimed line.
        t_to: The original time of its last point, or None.
        line: Its points, ``[lon, lat]``, to draw it on the map.
        kept: Whether the kept windows hold it (it is shown).
        lift: The lift it is, for a lift piece; None otherwise.
        under: For a lift piece, the climbs and descents it covers.

    """

    kind: str
    from_m: float
    to_m: float
    ascent_m: float
    descent_m: float
    t_from: int | None
    t_to: int | None
    line: list[list[float]]
    kept: bool = True
    lift: LiftSpan | None = None
    under: tuple[Piece, ...] = ()

    @property
    def vertical_m(self) -> float:
        """Return its own vertical: a climb's or lift's ascent, a descent's drop."""
        return self.descent_m if self.kind == DESCENT else self.ascent_m


@dataclass(frozen=True)
class DayLegs:
    """What the panel can list for one recording.

    Attributes:
        ready: Whether the line has heights to find legs on. An untimed
            file without heights is not ready until its terrain walk lands.
        pieces: The pieces, in order along the line; empty when not ready.

    """

    ready: bool
    pieces: list[Piece]


def _heights_of(points: Sequence[Sequence[Any]]) -> bool:
    """Return whether every point carries a numeric height."""
    return all(
        len(point) > 2
        and isinstance(point[2], int | float)
        and not isinstance(point[2], bool)
        for point in points
    )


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


def _boundaries(
    start_m: float,
    end_m: float,
    strong: Sequence[float],
    weak: Sequence[float],
) -> list[float]:
    """Return where one stretch is split, near neighbours made one.

    Args:
        start_m: The stretch's start, metres along the original.
        end_m: Its end.
        strong: Lift, window and named edges: kept over a leg's turn.
        weak: The legs' own boundaries.

    Returns:
        The sorted boundaries, the stretch's two ends included, no two
        closer than ``_MIN_PIECE_M``.

    """
    chosen = [start_m, end_m]

    def far(at: float) -> bool:
        """Return whether ``at`` is clear of every boundary chosen so far."""
        return all(abs(at - other) >= _MIN_PIECE_M for other in chosen)

    for group in (strong, weak):
        for at in sorted(group):
            if start_m < at < end_m and far(at):
                chosen.append(at)
    return sorted(chosen)


def _inside(at: float, spans: Sequence[tuple[float, float]]) -> bool:
    """Return whether a position lies inside any ``(from_m, to_m)`` span."""
    return any(start <= at <= end for start, end in spans)


def _line(points: list[list[Any]]) -> list[list[float]]:
    """Return a cut's points as ``[lon, lat]`` to draw, rounded to a metre."""
    return [
        [
            round(float(point[0]), _LINE_PRECISION),
            round(float(point[1]), _LINE_PRECISION),
        ]
        for point in points
    ]


@dataclass(frozen=True)
class _Stretch:
    """One stretch of the original, ready to cut into pieces.

    Attributes:
        stored: Its stored points.
        geometry: The same stretch on the heights to read, or None when it
            has none.
        offset_m: The metres of the original before it.
        scale: Stored metres per metre of ``geometry``.
        terrain_cumulative: ``geometry``'s cumulative distances.

    """

    stored: list[list[Any]]
    geometry: list[list[Any]] | None
    offset_m: float
    scale: float
    terrain_cumulative: list[float]

    @property
    def length_m(self) -> float:
        """Return its stored length."""
        cumulative = cumulative_distances(self.stored)
        return cumulative[-1] if cumulative else 0.0


def _piece(
    stretch: _Stretch, from_m: float, to_m: float, kind: str | None, kept: bool
) -> Piece | None:
    """Return one piece of a stretch, its figures read, or None if empty.

    Args:
        stretch: The stretch it lies in.
        from_m: Where it starts, metres along the original.
        to_m: Where it ends.
        kind: Its leg's kind, or None to read it from its own net climb.
        kept: Whether it is shown.

    Returns:
        The ``Piece``, or None when it is too short to cut.

    """
    ascent = descent = 0.0
    if stretch.geometry is not None and stretch.scale > 0:
        ascent, descent = _climb_between(
            stretch.geometry,
            stretch.terrain_cumulative,
            (from_m - stretch.offset_m) / stretch.scale,
            (to_m - stretch.offset_m) / stretch.scale,
        )
    if kind is None:
        kind = CLIMB if ascent - descent > 0 else DESCENT
    try:
        cut = cut_line(
            stretch.stored, from_m - stretch.offset_m, to_m - stretch.offset_m
        )
    except TrimError:
        return None
    return Piece(
        kind=kind,
        from_m=round(from_m, 1),
        to_m=round(to_m, 1),
        ascent_m=ascent,
        descent_m=descent,
        t_from=cut.t_from,
        t_to=cut.t_to,
        line=_line(cut.points),
        kept=kept,
    )


def _stretch_pieces(
    stretch: _Stretch,
    lifts: Sequence[LiftSpan],
    windows: Sequence[tuple[float, float]],
    edges: Sequence[float],
) -> list[Piece]:
    """Return one stretch's pieces, lifts not yet grouped.

    Args:
        stretch: The stretch.
        lifts: The lifts in force, metres along the whole original.
        windows: The kept windows.
        edges: Further boundaries to split at.

    Returns:
        Its pieces in order, each a climb or a descent, its ``lift`` set
        when it lies in one.

    """
    start_m = stretch.offset_m
    end_m = start_m + stretch.length_m
    legs = detect_legs(stretch.geometry) if stretch.geometry is not None else []
    turns = [
        start_m + stretch.terrain_cumulative[leg.end] * stretch.scale
        for leg in legs[:-1]
    ]
    strong = [
        *(at for lift in lifts for at in (lift.from_m, lift.to_m)),
        *(at for window in windows for at in window),
        *edges,
    ]
    cuts = _boundaries(start_m, end_m, strong, turns)
    pieces: list[Piece] = []
    for low, high in zip(cuts, cuts[1:], strict=False):
        middle = (low + high) / 2
        kind: str | None = None
        ends = [*turns, end_m] if legs else []
        for leg, ends_at in zip(legs, ends, strict=True):
            if middle <= ends_at:
                kind = CLIMB if leg.climbing else DESCENT
                break
        if stretch.geometry is None:
            kind = DESCENT
        piece = _piece(stretch, low, high, kind, _inside(middle, windows))
        if piece is None:
            continue
        lift = next(
            (lift for lift in lifts if lift.from_m <= middle <= lift.to_m), None
        )
        pieces.append(
            piece if lift is None else replace(piece, lift=lift)
        )
    return pieces


def _grouped(stretch: _Stretch, pieces: list[Piece]) -> list[Piece]:
    """Return a stretch's pieces with each lift's run of pieces made one.

    Consecutive pieces in the same lift, of the same hidden state, become
    one lift piece carrying them as ``under``.

    Args:
        stretch: The stretch they lie in.
        pieces: ``_stretch_pieces``'s answer.

    Returns:
        The pieces, lifts grouped.

    """
    grouped: list[Piece] = []
    index = 0
    while index < len(pieces):
        first = pieces[index]
        if first.lift is None:
            grouped.append(first)
            index += 1
            continue
        end = index
        while (
            end + 1 < len(pieces)
            and pieces[end + 1].lift == first.lift
            and pieces[end + 1].kept == first.kept
        ):
            end += 1
        under = tuple(
            replace(piece, lift=None) for piece in pieces[index : end + 1]
        )
        last = pieces[end]
        try:
            cut = cut_line(
                stretch.stored,
                first.from_m - stretch.offset_m,
                last.to_m - stretch.offset_m,
            )
            line = _line(cut.points)
        except TrimError:
            line = [point for piece in under for point in piece.line]
        grouped.append(
            Piece(
                kind=LIFT,
                from_m=first.from_m,
                to_m=last.to_m,
                ascent_m=sum(piece.ascent_m for piece in under),
                descent_m=sum(piece.descent_m for piece in under),
                t_from=first.t_from,
                t_to=last.t_to,
                line=line,
                kept=first.kept,
                lift=first.lift,
                under=under,
            )
        )
        index = end + 1
    return grouped


def day_legs(
    points: list[list[Any]],
    samples: dict[str, Any] | None,
    breaks: Sequence[int] | None = None,
    lifts: Sequence[LiftSpan] = (),
    kept: Sequence[Sequence[float]] | None = None,
    edges: Sequence[float] = (),
) -> DayLegs:
    """Return the pieces of a recording's original, for the panel.

    Args:
        points: The original's stored points, timed or not.
        samples: Its slope record (terrain heights), or None.
        breaks: Its own gaps, or None.
        lifts: The lifts in force on it (detected rides not turned back
            into runs, and marked ones), metres along it.
        kept: The kept windows, ``[[from_m, to_m], …]``; None keeps all.
        edges: Further positions to split at, such as a removed ride's
            two ends.

    Returns:
        The ``DayLegs``. Not ready when no stretch has heights to read:
        neither terrain heights nor a height on every stored point.

    """
    cleaned = clean_breaks(breaks, len(points))
    stretches = split(points, cleaned)
    terrain = has_terrain_heights(samples)
    records = (
        split_record(samples, len(stretches)) if terrain else [None] * len(stretches)
    )
    total_m = sum(
        (cumulative_distances(stretch) or [0.0])[-1] for stretch in stretches
    )
    windows = (
        [(float(window[0]), float(window[1])) for window in kept]
        if kept is not None
        else [(0.0, total_m)]
    )
    ready = False
    pieces: list[Piece] = []
    offset_m = 0.0
    for stretch, record in zip(stretches, records, strict=True):
        if terrain and has_terrain_heights(record):
            geometry: list[list[Any]] | None = terrain_points(stretch, record)
        else:
            geometry = [list(point[:3]) for point in stretch]
        if geometry is not None and _heights_of(geometry):
            ready = True
        else:
            geometry = None
        stored_cumulative = cumulative_distances(stretch)
        terrain_cumulative = cumulative_distances(geometry) if geometry else []
        scale = (
            stored_cumulative[-1] / terrain_cumulative[-1]
            if stored_cumulative and terrain_cumulative and terrain_cumulative[-1] > 0
            else 0.0
        )
        # The terrain track's boundary points are rounded, so it measures a
        # hair off the stored line it lies on: a place is carried by share.
        piece_stretch = _Stretch(
            stored=stretch,
            geometry=geometry if scale > 0 else None,
            offset_m=offset_m,
            scale=scale,
            terrain_cumulative=terrain_cumulative,
        )
        pieces.extend(
            _grouped(
                piece_stretch, _stretch_pieces(piece_stretch, lifts, windows, edges)
            )
        )
        offset_m += stored_cumulative[-1] if stored_cumulative else 0.0
    if not ready:
        logger.debug("legs: %d points without heights, not ready", len(points))
        return DayLegs(ready=False, pieces=[])
    return DayLegs(ready=True, pieces=pieces)


def place_m(
    points: list[list[Any]], breaks: Sequence[int] | None, at_m: float
) -> list[Any] | None:
    """Return the stored point at a distance along a line, interpolated.

    Every member is interpolated between the two stored points either
    side, so a timed line answers a time (``t``) too.

    Args:
        points: The stored points, timed or not.
        breaks: Their gaps, or None; a gap adds no metres.
        at_m: The distance, metres along the line; clamped to it.

    Returns:
        ``[lon, lat, ele, …]``, or None for a line with no points.

    """
    if not points:
        return None
    offset_m = 0.0
    stretches = split(points, clean_breaks(breaks, len(points)))
    for number, stretch in enumerate(stretches):
        cumulative = cumulative_distances(stretch)
        length = cumulative[-1] if cumulative else 0.0
        if at_m <= offset_m + length or number == len(stretches) - 1:
            along = min(max(at_m - offset_m, 0.0), length)
            for index in range(1, len(stretch)):
                if cumulative[index] >= along:
                    low, high = cumulative[index - 1], cumulative[index]
                    share = (along - low) / (high - low) if high > low else 0.0
                    before, after = stretch[index - 1], stretch[index]
                    return [
                        (
                            float(first)
                            + (float(second) - float(first)) * share
                            if isinstance(first, int | float)
                            and isinstance(second, int | float)
                            else first
                        )
                        for first, second in zip(before, after, strict=False)
                    ]
            return list(stretch[-1])
        offset_m += length
    return list(points[-1])
