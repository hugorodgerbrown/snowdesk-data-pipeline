"""
track/trim.py — a track cut to the stretch its owner keeps (SNOW-1536).

An owner can remove a route's start or its end in the app: the boot-room
walk to the lift, the stroll from the last run to the bar. This module is
the arithmetic of that cut, pure of Django like the rest of ``track/``:
``apps.routes.services.edits`` reads a row, asks here, and writes.

Three functions, one per thing a cut changes:

* ``cut_line`` — the stored points between two along-track distances.
  The ends are INTERPOLATED onto the cut rather than snapped to the
  nearest vertex, so a cut placed between two points of a sparse track
  lands where the owner put it. Every ordinate past ``lon, lat`` is
  carried: the elevation, and the per-point time SNOW-751 adds as a
  fourth (``[lon, lat, ele, t]``, ``t`` whole seconds since the start).
  A numeric ordinate is interpolated at a cut; a null one stays null, and
  so does a cut between a null and a number — an invented height is the
  failure ``Route.points``' null exists to prevent. A timed track is
  re-based so its first kept point is at ``t = 0``.
* ``rebase_timing`` — SNOW-751's ``Route.timing`` record cut to the same
  window: pauses and gaps outside it dropped, those crossing it clipped
  (and dropped if clipping leaves less than the record's grain), every
  time moved so the window starts at 0, and ``paused_s`` summed again
  from what is left. Lift rides (SNOW-994) are clipped the same way,
  keeping their kind, and dropped only when nothing of them is left.
* ``cut_profile`` — a stored track render's geometry cut to the window,
  with the climb and the drop summed over what is left: the INTERIM
  drawing a route shows between an edit and its new terrain walk.
* ``cut_metre_ranges`` — an untimed copy's lift rides (SNOW-1736), kept
  in metres along its points rather than by time, cut to the same window
  as ``rebase_timing`` cuts a recording's.

Distances are measured with ``track.slope_samples.cumulative_distances``,
the sampler's own walk, so a cut in metres means the same ground here as
on the profile the owner placed it on.
"""

from __future__ import annotations

import bisect
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from track.slope_samples import cumulative_distances
from track.stretches import clean_breaks, split
from track.terrain_heights import climb_totals

logger = logging.getLogger(__name__)

# The ordinate a timed point carries its time in (SNOW-751): lon, lat, ele, t.
_T_INDEX = 3

# Decimal places an interpolated ordinate is written to: six for a
# coordinate (about 0.1 m, what the slope record and the export hold), one
# for a height (what the parser and the terrain model write).
_PRECISION = (6, 6, 1)

# How close, in metres, a cut may fall to a stored point and be taken as
# that point rather than interpolated beside it. Stored coordinates hold six
# decimals (about 0.1 m), so anything closer is the same place.
_ON_VERTEX_M = 0.05
# A stored ride with its station anchors (SNOW-1546):
# ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]``.
_RIDE_LEN_ANCHORED = 7


class TrimError(ValueError):
    """Raised when a cut does not leave a line: an empty or inverted window."""


@dataclass(frozen=True)
class Cut:
    """One track cut to a window.

    Attributes:
        points: The kept points, ends interpolated, a timed track re-based
            so its first point is at ``t = 0``.
        t_from: The ORIGINAL time of the first kept point, before the
            re-base — what the route's ``started_at`` moves on by, and the
            window ``rebase_timing`` cuts from. None for an untimed track.
        t_to: The original time of the last kept point, or None.

    """

    points: list[list[Any]]
    t_from: int | None
    t_to: int | None


@dataclass(frozen=True)
class CutProfile:
    """A render's geometry cut to a window, with its totals.

    Attributes:
        geometry: The kept geometry, ``[[lon, lat, ele], …]``.
        ascent_m: The climb over it, or None with no elevation at all.
        descent_m: The drop over it, as a positive magnitude, or None.

    """

    geometry: list[list[Any]]
    ascent_m: float | None
    descent_m: float | None


def line_length_m(
    points: list[list[Any]], breaks: Sequence[int] | None = None
) -> float:
    """Return a track's length along its stored points, in metres.

    Args:
        points: The track, ``[[lon, lat, …], …]``.
        breaks: Its gaps (SNOW-1732), or None. A gap adds nothing.

    Returns:
        The summed leg length; 0.0 for fewer than two points.

    """
    cumulative = cumulative_distances(points, breaks)
    return cumulative[-1] if cumulative else 0.0


def _is_number(value: Any) -> bool:
    """Return whether an ordinate is a usable number (never a bool).

    Args:
        value: One ordinate.

    Returns:
        True for an int or a float that is not a bool.

    """
    return isinstance(value, int | float) and not isinstance(value, bool)


def _between(first: list[Any], second: list[Any], fraction: float) -> list[Any]:
    """Return the point ``fraction`` of the way from ``first`` to ``second``.

    Linear in every ordinate, as the sampler's own ``_interpolate_along``
    is in longitude and latitude, rounded to the precision the rest of the
    track holds. An ordinate either end lacks is null; a time (two ints)
    stays a whole second.

    Args:
        first: The point before the cut.
        second: The point after it.
        fraction: How far along the leg, 0 to 1.

    Returns:
        A new point with as many ordinates as ``first``.

    """
    point: list[Any] = []
    for index, start in enumerate(first):
        end = second[index] if index < len(second) else None
        if not _is_number(start) or not _is_number(end):
            point.append(None)
            continue
        value = start + (end - start) * fraction
        if isinstance(start, int) and isinstance(end, int):
            value = round(value)
        else:
            value = round(value, _PRECISION[min(index, len(_PRECISION) - 1)])
        point.append(value)
    return point


def _is_timed(points: list[list[Any]]) -> bool:
    """Return whether a track carries per-point times (SNOW-751).

    Args:
        points: The track.

    Returns:
        True when its first point has a numeric fourth ordinate.

    """
    return (
        bool(points) and len(points[0]) > _T_INDEX and _is_number(points[0][_T_INDEX])
    )


def _point_at(
    points: list[list[Any]], cumulative: list[float], distance_m: float
) -> tuple[list[Any], int, int]:
    """Return the point at one along-track distance, and where it sits.

    Args:
        points: The track.
        cumulative: Its cumulative distances.
        distance_m: Where to cut, already inside ``[0, length]``.

    Returns:
        ``(point, before, after)``: the point itself (a stored one when the
        cut falls on it), the index of the last stored point strictly
        before it, and of the first strictly after it.

    """
    at = bisect.bisect_left(cumulative, distance_m)
    # On a stored point (or within a hair of one): that point, unchanged.
    for index in (at - 1, at):
        if 0 <= index < len(points) and abs(cumulative[index] - distance_m) <= (
            _ON_VERTEX_M
        ):
            return list(points[index]), index - 1, index + 1
    before, after = at - 1, at
    span = cumulative[after] - cumulative[before]
    fraction = 0.0 if span <= 0 else (distance_m - cumulative[before]) / span
    return _between(points[before], points[after], fraction), before, after


def cut_line(points: list[list[Any]], from_m: float, to_m: float) -> Cut:
    """Return the stretch of a track between two along-track distances.

    Args:
        points: The track, ``[[lon, lat, ele], …]`` or, timed,
            ``[[lon, lat, ele, t], …]``.
        from_m: Where the kept stretch starts, metres from the start.
            Clamped to the track.
        to_m: Where it ends. Clamped to the track.

    Returns:
        The ``Cut``.

    Raises:
        TrimError: When the track has no length, or the window is empty or
            inverted once clamped.

    """
    cumulative = cumulative_distances(points)
    if not cumulative or cumulative[-1] <= 0:
        raise TrimError("the track has no length to cut")
    total = cumulative[-1]
    start_m = min(max(from_m, 0.0), total)
    end_m = min(max(to_m, 0.0), total)
    if end_m - start_m <= _ON_VERTEX_M:
        raise TrimError("the kept stretch is empty")

    first, _, first_after = _point_at(points, cumulative, start_m)
    last, last_before, _ = _point_at(points, cumulative, end_m)
    kept = [first, *(list(point) for point in points[first_after : last_before + 1])]
    kept.append(last)

    t_from: int | None = None
    t_to: int | None = None
    if _is_timed(points) and _is_number(first[_T_INDEX]):
        t_from = int(first[_T_INDEX])
        last_t: Any = last[_T_INDEX] if len(last) > _T_INDEX else None
        t_to = int(last_t) if _is_number(last_t) else None
        for point in kept:
            if len(point) > _T_INDEX and _is_number(point[_T_INDEX]):
                point[_T_INDEX] = int(point[_T_INDEX]) - t_from
    return Cut(points=kept, t_from=t_from, t_to=t_to)


@dataclass(frozen=True)
class WindowsCut:
    """One track cut to several windows: a kept line with gaps (SNOW-1732).

    Attributes:
        points: Every window's kept points, in order, as one list. A timed
            track is re-based so its first point is at ``t = 0``; a later
            window's points keep their own clock on the same base, so the
            time a gap stood for is still readable off the points either
            side of it, and is never counted (``track.timing_summary``).
        breaks: The index of each window's first point after the first.
        spans: Each window's ORIGINAL ``(t_from, t_to)``, or None for an
            untimed track — what ``rebase_windows`` cuts the timing to.

    """

    points: list[list[Any]]
    breaks: list[int]
    spans: list[tuple[int, int]] | None

    @property
    def t_from(self) -> int | None:
        """Return the original time of the first kept point, or None."""
        return self.spans[0][0] if self.spans else None

    @property
    def t_to(self) -> int | None:
        """Return the original time of the last kept point, or None."""
        return self.spans[-1][1] if self.spans else None


def cut_windows(
    points: list[list[Any]],
    windows: Sequence[Sequence[float]],
    breaks: Sequence[int] | None = None,
) -> WindowsCut:
    """Return a track cut to an ordered list of windows (SNOW-1732).

    Each window is ``cut_line``'s, ends interpolated; the cuts are
    concatenated and ``breaks`` records where each later one starts. A
    single window is ``cut_line`` with no break.

    A track that has gaps already (``breaks``) is measured in kept metres,
    a gap adding none, and cut stretch by stretch: a window reaching over
    one of its gaps keeps that gap.

    Args:
        points: The track.
        windows: ``[[from_m, to_m], …]`` in metres along it, ascending and
            not overlapping.
        breaks: The track's own gaps, or None.

    Returns:
        The ``WindowsCut``.

    Raises:
        TrimError: When there is no window, one is empty, or they overlap
            or run backwards.

    """
    _check_windows(windows)
    cuts = [
        cut_line(stretch, start, end)
        for stretch, start, end in _stretch_windows(points, windows, breaks)
    ]
    if not cuts:
        raise TrimError("the kept stretch is empty")
    timed = all(cut.t_from is not None and cut.t_to is not None for cut in cuts)
    base = cuts[0].t_from if timed else None
    kept: list[list[Any]] = []
    cut_breaks: list[int] = []
    for cut in cuts:
        if kept:
            cut_breaks.append(len(kept))
        shift = (cut.t_from or 0) - (base or 0)
        for point in cut.points:
            if shift and len(point) > _T_INDEX and _is_number(point[_T_INDEX]):
                point[_T_INDEX] = int(point[_T_INDEX]) + shift
            kept.append(point)
    spans = (
        [(int(cut.t_from), int(cut.t_to)) for cut in cuts]  # type: ignore[arg-type]
        if timed
        else None
    )
    return WindowsCut(points=kept, breaks=cut_breaks, spans=spans)


def _check_windows(windows: Sequence[Sequence[float]]) -> None:
    """Raise ``TrimError`` unless the windows are some, in order, apart.

    Args:
        windows: ``[[from_m, to_m], …]``.

    Raises:
        TrimError: For no window, or two that overlap or run backwards.

    """
    if not windows:
        raise TrimError("no window to keep")
    for previous, following in zip(windows, windows[1:], strict=False):
        if float(following[0]) < float(previous[1]):
            raise TrimError("the kept windows overlap or run backwards")


def _stretch_windows(
    points: list[list[Any]],
    windows: Sequence[Sequence[float]],
    breaks: Sequence[int] | None,
) -> list[tuple[list[list[Any]], float, float]]:
    """Return each window as cuts of the track's own stretches.

    Args:
        points: The track.
        windows: Kept metres along it, a gap adding none.
        breaks: Its gaps, or None.

    Returns:
        ``(stretch, from_m, to_m)`` per piece, in order, in metres along
        that stretch; a piece shorter than a cut can hold is dropped. A
        track with no gap answers each window on the whole track.

    """
    cleaned = clean_breaks(list(breaks or ()), len(points))
    if not cleaned:
        return [(points, float(start), float(end)) for start, end in windows]
    pieces: list[tuple[list[list[Any]], float, float]] = []
    offset_m = 0.0
    for stretch in split(points, cleaned):
        length_m = line_length_m(stretch)
        for start, end in windows:
            low = max(float(start), offset_m) - offset_m
            high = min(float(end), offset_m + length_m) - offset_m
            if high - low > _ON_VERTEX_M:
                pieces.append((stretch, low, high))
        offset_m += length_m
    return pieces


def rebase_windows(
    timing: dict[str, Any] | None, spans: Sequence[tuple[int, int]]
) -> dict[str, Any] | None:
    """Return a timing record cut to several windows (SNOW-1732).

    ``rebase_timing`` per window, every window moved onto the first
    window's base, and the lists concatenated: a pause, a signal gap or a
    ride in the time a gap stood for is dropped, and one crossing a
    window's edge is clipped to it. ``paused_s`` is summed again.

    Args:
        timing: The record, or None for an untimed route.
        spans: Each window's original ``(t_from, t_to)``, in order.

    Returns:
        A new record, or None when ``timing`` is None.

    """
    if timing is None or not spans:
        return None
    if len(spans) == 1:
        return rebase_timing(timing, spans[0][0], spans[0][1])
    base = spans[0][0]
    joined: dict[str, Any] = {**timing, "pauses": [], "gaps": []}
    if "lifts" in timing:
        joined["lifts"] = []
    for t_from, t_to in spans:
        part = rebase_timing(timing, t_from, t_to) or {}
        shift = t_from - base
        for key in ("pauses", "gaps", "lifts"):
            if key not in joined:
                continue
            joined[key].extend(
                [span[0] + shift, span[1] + shift, *span[2:]]
                for span in part.get(key) or []
            )
    joined["paused_s"] = sum(end - start for start, end, *_ in joined["pauses"])
    return joined


def cut_metre_windows(
    ranges: list[dict[str, Any]] | None, windows: Sequence[Sequence[float]]
) -> list[dict[str, Any]]:
    """Return lift rides in metres cut to several windows (SNOW-1732).

    ``cut_metre_ranges`` per window, each window's rides moved on by the
    kept length of the windows before it: a gap adds no metre.

    Args:
        ranges: ``[{"from_m", "to_m", …}, …]``, or None.
        windows: ``[[from_m, to_m], …]`` along the line the ranges are on.

    Returns:
        The rides left, in metres along the kept line.

    """
    kept: list[dict[str, Any]] = []
    offset_m = 0.0
    for start, end in windows:
        for ride in cut_metre_ranges(ranges, float(start), float(end)):
            kept.append(
                {
                    **ride,
                    "from_m": round(ride["from_m"] + offset_m, 1),
                    "to_m": round(ride["to_m"] + offset_m, 1),
                }
            )
        offset_m += float(end) - float(start)
    return kept


def rebase_timing(
    timing: dict[str, Any] | None, t_from: int, t_to: int
) -> dict[str, Any] | None:
    """Return SNOW-751's timing record cut to the window ``[t_from, t_to]``.

    The record (``track.timing.detect_pauses``) holds ``pauses`` as
    ``[t_from, t_to, lon, lat]`` and ``gaps`` as ``[t_from, t_to]``, in
    seconds since the track's start. An entry wholly outside the window is
    dropped and one crossing an edge is clipped to it; every time left is
    moved back by ``t_from`` so the window starts at 0, as the kept points
    are. A pause keeps its place. ``paused_s`` is summed again from the
    pauses that are left; ``v`` and ``grain`` are carried as they are.

    ``lifts`` (SNOW-994), ``[t_from, t_to, kind]``, is clipped and
    re-based the same way and keeps its kind; a ride is dropped only when
    none of it lies in the window. A record from before it, with no
    ``lifts`` key, stays without one. A ride's station anchors
    (SNOW-1546), ``[…, kind, lon_from, lat_from, lon_to, lat_to]``, are
    kept for an end the window does not cut; a cut end is no longer at a
    station, so its pair becomes None and ``track.lifts.ride_ranges_m``
    places that end by time. A ride without anchors stays three items.

    A clipped entry must still be one at the record's own grain: a pause
    clipped below ``grain["pause_s"]``, or a gap to ``grain["gap_s"]`` or
    less, is dropped, because the record claims every pause and gap at
    that grain and nothing finer. The part that was clipped off is the
    part the owner removed.

    Args:
        timing: The record, or None for an untimed route.
        t_from: The window's start, in the record's own seconds.
        t_to: Its end.

    Returns:
        A new record, or None when ``timing`` is None.

    """
    if timing is None:
        return None
    grain = timing.get("grain") or {}
    pause_min_s = int(grain.get("pause_s", 0))
    gap_min_s = int(grain.get("gap_s", 0))

    def clipped(spans: Any, *, shortest_s: int, strictly: bool) -> list[list[Any]]:
        """Return the spans inside the window, clipped and re-based."""
        kept: list[list[Any]] = []
        for span in spans or []:
            start, end = max(int(span[0]), t_from), min(int(span[1]), t_to)
            length = end - start
            if length <= 0 or length < shortest_s:
                continue
            if strictly and length <= shortest_s:
                continue
            kept.append([start - t_from, end - t_from, *span[2:]])
        return kept

    pauses = clipped(timing.get("pauses"), shortest_s=pause_min_s, strictly=False)
    gaps = clipped(timing.get("gaps"), shortest_s=gap_min_s, strictly=True)
    rebased = {
        **timing,
        "pauses": pauses,
        "gaps": gaps,
        "paused_s": sum(end - start for start, end, *_ in pauses),
    }
    if "lifts" in timing:
        # SNOW-994: a ride is clipped like a pause, keeping its kind, and
        # dropped only when nothing of it is left: the part on the kept
        # stretch was still ridden.
        # SNOW-1546: and loses the station anchor of an end the window cuts.
        rebased["lifts"] = _rebased_lifts(timing["lifts"], t_from, t_to)
    return rebased


def _rebased_lifts(rides: Any, t_from: int, t_to: int) -> list[list[Any]]:
    """Return a record's rides clipped and re-based to ``[t_from, t_to]``.

    The pause rule with no shortest length: a ride is dropped only when
    none of it lies in the window. A ride holding station anchors
    (SNOW-1546) keeps the anchor of each end the window leaves alone; a cut
    end is no longer at a station, so its ``lon, lat`` become None.

    Args:
        rides: The record's ``lifts``.
        t_from: The window's start, in the record's own seconds.
        t_to: Its end.

    Returns:
        The rides left, in order.

    """
    kept: list[list[Any]] = []
    for ride in rides or []:
        start, end = max(int(ride[0]), t_from), min(int(ride[1]), t_to)
        if end <= start:
            continue
        clipped = [start - t_from, end - t_from, *ride[2:]]
        if len(clipped) >= _RIDE_LEN_ANCHORED:
            if int(ride[0]) < t_from:
                clipped[3] = clipped[4] = None
            if int(ride[1]) > t_to:
                clipped[5] = clipped[6] = None
        kept.append(clipped)
    return kept


def cut_profile(
    geometry: list[list[Any]],
    from_m: float,
    to_m: float,
    lifts: list[dict[str, Any]] | None = None,
) -> CutProfile:
    """Return a render's geometry cut to a window, with its climb and drop.

    The geometry is a stored track render's (``track.render``): the
    stored points merged with the terrain walk's boundaries, each on the
    model's height. Its boundary points lie on the stored line, so a
    distance along it is the same distance along the stored points.

    Args:
        geometry: The render's ``geometry``.
        from_m: Where the kept stretch starts, metres along it.
        to_m: Where it ends.
        lifts: Lift rides (SNOW-994) in metres along the KEPT stretch,
            whose climb is left out of ``ascent_m``; or None.

    Returns:
        The ``CutProfile``.

    Raises:
        TrimError: As ``cut_line``.

    """
    cut = cut_line(geometry, from_m, to_m)
    ascent_m, descent_m = climb_totals(cut.points, lifts)
    return CutProfile(geometry=cut.points, ascent_m=ascent_m, descent_m=descent_m)


def cut_metre_ranges(
    ranges: list[dict[str, Any]] | None, from_m: float, to_m: float
) -> list[dict[str, Any]]:
    """Return lift rides in metres cut to the window ``[from_m, to_m]``.

    SNOW-1736. A copy of a recorded day keeps its rides as metres along
    its untimed points (``apps.routes.services.track_render.copied_timing``),
    so a cut moves them as ``rebase_timing`` moves a recording's: a ride
    wholly outside the window is dropped, one crossing an edge is clipped
    to it, and every distance left is moved back by ``from_m`` so the
    window starts at 0, as the kept points do. Every other key of a ride
    is kept.

    Args:
        ranges: ``[{"from_m", "to_m", …}, …]``, or None.
        from_m: The window's start, metres along the line the ranges are on.
        to_m: Its end.

    Returns:
        The rides left, in order; empty when none is.

    """
    kept: list[dict[str, Any]] = []
    for ride in ranges or []:
        start = max(float(ride["from_m"]), from_m)
        end = min(float(ride["to_m"]), to_m)
        if end <= start:
            continue
        kept.append(
            {
                **ride,
                "from_m": round(start - from_m, 1),
                "to_m": round(end - from_m, 1),
            }
        )
    return kept
