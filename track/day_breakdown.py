"""
track/day_breakdown.py — a recorded day cut into lifts, climbs, descents and stops.

SNOW-1545. The GPX Explorer lists a day as it was lived: "Lift · 0h06m",
"Descent · 690 m", "Stop · 0h48m", "Climb · 410 m", in the order they
happened. Each row is built from what the render and the timing record
already hold — the legs (``track.leg_wire``), the lift rides
(``track.lifts``), the stops (``track.timing_summary``) — so the list
agrees with the profile and the map line it highlights on.

## A row

``{"kind": "lift" | "climb" | "descent" | "stop",
   "from", "to",              # 25 m segments, both inclusive (leg_wire's)
   "point_from", "point_to",  # render geometry vertices (leg_wire's)
   "from_m", "to_m",          # metres along the geometry
   "distance_m", "ascent_m", "descent_m", "ele_from", "ele_to",
   "duration_s", "moving_s",  # None on an untimed day
   "lift_kind",               # a lift row's ``kind``, or None
   "lon", "lat", "along_m"}`` # a stop row's anchor and place

The two index pairs are the ones the profile and the map already read a
leg and a ride in, so a row highlights the same stretch in both.

## How the day is cut

Read in TIME, because a day is a sequence of things done:

* **Precedence.** A lift ride is laid first, over its own ``[t_from,
  t_to]`` and between its two stations' metres
  (``track.lifts.ride_ranges_m``). A stop is laid next, over its pause's
  span, clipped clear of any ride it touches at a station: the ride wins.
  A pause that holds a whole ride (two station waits the pause detector
  joined across a short ride) leaves two stops, one each side of it; the
  second sits at the ride's top station.
  Whatever time is left between them is moving, and that is cut by the
  legs.
* **Stop placement.** A stop sits at its ``along_m`` (the pause's anchor
  projected onto the line, ``track.timing_summary``) and has no length.
  A stop inside a leg splits it: "Climb, Stop, Climb", the two climbs
  each with its own time.
* **Leftovers.** A lift usually starts and ends inside a climbing leg —
  the ride is most of the leg's height — and the leg's remnant either
  side of it is the walk to the cabin and out of it. A remnant shorter
  than ``LEFTOVER_MIN_SEGMENTS`` slope segments joins the lift it was
  cut by, rather than showing as a ten-metre "Climb": the lift takes its
  segments, and its seconds go to the nearest climb or descent row, so a
  lift row's time stays its ride's and its moving time 0. A stop cuts
  remnants too (the few metres from where it was made to the leg's
  turn): one beside no lift joins the climb or descent beside it, whose
  kind it takes.

## The time at a cut

A cut inside a moving stretch (a leg's turn) is given the time the
skier reached it. Stored points are thinned, so a stored segment can
hold a short pause, and interpolating the clock across it would put the
cut mid-pause, or before the stop the stretch starts at. The cut is
interpolated on the MOVING clock instead — which stands still through a
pause — and turned back into a time inside the stretch
(``_Day.when_moved``).

## The time invariants

Every row's ``duration_s`` and ``moving_s`` are read off one running
clock, ``(t − start)`` and ``(t − start)`` less the merged pauses and
rides (``track.timing_summary.merged_s``), each rounded to whole seconds
at the row's two ends and differenced. So the rows tile the day: their
durations add up to the summary's ``total_s`` and their moving times to
its ``moving_s``, exactly, whatever the rounding. A ride's and a stop's
own moving time is 0: their spans are among the ones taken off.

## An untimed day

A planned route or a file with no times has no stops and no clock: its
rows are its legs, climbs and descents, with every time field None. A
copy of a recorded day (SNOW-1736) still draws its lift rides, from the
render's ``lift_ranges``; each ride's stretch is taken out of the legs it
crosses, and a leg a ride cuts through is split in two, so "at your pace"
(``apps.routes.services.estimate``) never times a lift as a walked climb.
The rides themselves are left out: nothing on an untimed day is timed.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import bisect
import logging
from collections.abc import Sequence
from typing import Any

from track.leg_wire import nearest_boundary, wire_boundaries
from track.lifts import ride_ranges_m
from track.render import stretch_renders
from track.slope_samples import cumulative_distances, split_record
from track.stretches import clean_breaks, split
from track.timing import stops
from track.timing_summary import merged_s, timing_summary
from track.trim import rebase_timing

logger = logging.getLogger(__name__)

#: A leg's remnant beside a lift shorter than this many 25 m segments joins
#: the lift: the shuffle to and from the cabin, not a climb of its own.
LEFTOVER_MIN_SEGMENTS = 2

# Halvings ``_Day.when_moved`` takes: a day of under 2^20 s, to well
# under a second.
_BISECTIONS = 40

# Decimal places a row's metres are written to, as a ride's are.
_METRE_PRECISION = 1

Point = Sequence[Any]


def time_at(times: list[float], cumulative: list[float], metres: float) -> float:
    """Return the time a track first reached ``metres`` along it.

    The inverse of ``track.lifts.metres_at``: linear between the two
    stored points either side, clamped to the track's ends. Where the
    track stood still (two points at the same metres), the earlier time.

    Args:
        times: Each stored point's ``t``, never decreasing.
        cumulative: Each stored point's along-track distance.
        metres: The distance along the track.

    Returns:
        Seconds since the track's start.

    """
    after = bisect.bisect_left(cumulative, metres)
    if after <= 0:
        return times[0]
    if after >= len(cumulative):
        return times[-1]
    before = after - 1
    span = cumulative[after] - cumulative[before]
    fraction = 0.0 if span <= 0 else (metres - cumulative[before]) / span
    return times[before] + fraction * (times[after] - times[before])


def _height_at(
    geometry: list[list[Any]], cumulative: list[float], metres: float
) -> float | None:
    """Return the line's height ``metres`` along it, interpolated.

    Args:
        geometry: The render geometry, ``[lon, lat, ele]``.
        cumulative: Its along-track distances.
        metres: The distance along it.

    Returns:
        Metres above sea level, or None where either vertex has none.

    """
    after = bisect.bisect_left(cumulative, metres)
    if after <= 0:
        return _ele(geometry[0])
    if after >= len(cumulative):
        return _ele(geometry[-1])
    before = after - 1
    low, high = _ele(geometry[before]), _ele(geometry[after])
    if low is None or high is None:
        return None
    span = cumulative[after] - cumulative[before]
    fraction = 0.0 if span <= 0 else (metres - cumulative[before]) / span
    return low + fraction * (high - low)


def _ele(vertex: Sequence[Any]) -> float | None:
    """Return a vertex's height, or None when it has none.

    Args:
        vertex: ``[lon, lat, ele]``.

    Returns:
        The height as a float, or None.

    """
    if len(vertex) < 3 or vertex[2] is None:
        return None
    return float(vertex[2])


def _climb(
    geometry: list[list[Any]], cumulative: list[float], from_m: float, to_m: float
) -> tuple[float | None, float | None]:
    """Return the height gained and lost between two distances along the line.

    Every vertex strictly inside the stretch, and the two ends
    interpolated; a pair with a height missing is skipped.

    Args:
        geometry: The render geometry.
        cumulative: Its along-track distances.
        from_m: The stretch's start.
        to_m: Its end.

    Returns:
        ``(ascent_m, descent_m)``, both positive, or ``(None, None)`` when
        no pair in the stretch has two heights.

    """
    inside = [
        _ele(geometry[index])
        for index in range(len(cumulative))
        if from_m < cumulative[index] < to_m
    ]
    heights = [
        _height_at(geometry, cumulative, from_m),
        *inside,
        _height_at(geometry, cumulative, to_m),
    ]
    ascent = descent = 0.0
    known = False
    for low, high in zip(heights, heights[1:], strict=False):
        if low is None or high is None:
            continue
        known = True
        if high > low:
            ascent += high - low
        else:
            descent += low - high
    if not known:
        return None, None
    return round(ascent, _METRE_PRECISION), round(descent, _METRE_PRECISION)


def _nearest_vertex(cumulative: list[float], metres: float) -> int:
    """Return the index of the vertex nearest ``metres`` along the line.

    Args:
        cumulative: The line's along-track distances, ascending.
        metres: A distance along it.

    Returns:
        An index into the line.

    """
    position = bisect.bisect_left(cumulative, metres)
    if position <= 0:
        return 0
    if position >= len(cumulative):
        return len(cumulative) - 1
    before = metres - cumulative[position - 1]
    after = cumulative[position] - metres
    return position - 1 if before <= after else position


def _leg_spans(
    render: dict[str, Any], geometry: list[list[Any]], cumulative: list[float]
) -> list[tuple[float, float, bool]]:
    """Return the render's legs as ``(from_m, to_m, climbing)`` spans.

    A render with no legs (no heights, or too short) is one span, read as
    a climb when its end is higher than its start.

    Args:
        render: The ``track.render.build_track_render`` record.
        geometry: Its geometry.
        cumulative: The geometry's along-track distances.

    Returns:
        The spans in track order, tiling the line.

    """
    legs = render.get("legs") or []
    if not legs:
        start, end = _ele(geometry[0]), _ele(geometry[-1])
        climbing = start is not None and end is not None and end > start
        return [(0.0, cumulative[-1], climbing)]
    return [
        (cumulative[leg["point_from"]], cumulative[leg["point_to"]], leg["climbing"])
        for leg in legs
    ]


class _Day:
    """What every row of one day is measured against.

    Attributes:
        geometry: The render geometry.
        cumulative: Its along-track distances.
        boundaries: The 25 m segment boundaries the legs are indexed on.
        start: The day's first ``t``.
        excluded: The pauses and rides moving time leaves out.

    """

    def __init__(
        self,
        geometry: list[list[Any]],
        boundaries: list[float],
        start: float,
        excluded: list[tuple[float, float]],
    ) -> None:
        """Hold one day's measures.

        Args:
            geometry: The render geometry.
            boundaries: The segment boundaries.
            start: The day's first ``t``.
            excluded: The pauses and rides, ``(t_from, t_to)``.

        """
        self.geometry = geometry
        self.cumulative = cumulative_distances(geometry)
        self.boundaries = boundaries
        self.start = start
        self.excluded = excluded

    @property
    def segment_count(self) -> int:
        """Return how many 25 m segments the line holds."""
        return len(self.boundaries) - 1

    def elapsed(self, t: float) -> int:
        """Return the whole seconds from the day's start to ``t``."""
        return int(round(t - self.start))

    def moving_clock(self, t: float) -> float:
        """Return the moving seconds from the day's start to ``t``, unrounded."""
        return (t - self.start) - merged_s(self.excluded, self.start, t)

    def moving(self, t: float) -> int:
        """Return the whole moving seconds from the day's start to ``t``."""
        return int(round(self.moving_clock(t)))

    def when_moved(self, moved: float, window: tuple[float, float]) -> float:
        """Return the first time in ``window`` the moving clock reads ``moved``.

        The moving clock never runs back, so a bisection finds it; it
        stands still through a pause, and the window (one moving
        stretch) says which side of a stop the time falls.

        Args:
            moved: A moving-clock reading, seconds.
            window: ``(t_from, t_to)`` to look in.

        Returns:
            A time in the window, clamped to its ends.

        """
        low, high = window
        if self.moving_clock(low) >= moved:
            return low
        if self.moving_clock(high) <= moved:
            return high
        for _ in range(_BISECTIONS):
            middle = (low + high) / 2
            if self.moving_clock(middle) < moved:
                low = middle
            else:
                high = middle
        return high

    def segments(self, from_m: float, to_m: float) -> tuple[int, int]:
        """Return the first and last segment a stretch covers, as the wire does.

        Args:
            from_m: The stretch's start.
            to_m: Its end.

        Returns:
            ``(first, last)``; ``last < first`` for a stretch covering no
            segment.

        """
        last_index = max(self.segment_count - 1, 0)
        first = min(nearest_boundary(self.boundaries, from_m), last_index)
        last = min(nearest_boundary(self.boundaries, to_m) - 1, last_index)
        return first, last


def _row(
    day: _Day,
    kind: str,
    span_m: tuple[float, float],
    span_t: tuple[float, float] | None,
) -> dict[str, Any]:
    """Return one row, measured over a stretch of line and of time.

    Args:
        day: The day's measures.
        kind: ``"lift"``, ``"climb"``, ``"descent"`` or ``"stop"``.
        span_m: ``(from_m, to_m)`` along the geometry.
        span_t: ``(t_from, t_to)``, or None on an untimed day.

    Returns:
        The row, its indices and figures filled in.

    """
    from_m, to_m = span_m
    first, last = day.segments(from_m, to_m)
    if kind == "stop":
        # A stop is a point: the segment after the boundary nearest it.
        first = last = min(
            nearest_boundary(day.boundaries, from_m), max(day.segment_count - 1, 0)
        )
    elif kind == "lift":
        last = max(last, first)
    ascent, descent = _climb(day.geometry, day.cumulative, from_m, to_m)
    ele_from = _height_at(day.geometry, day.cumulative, from_m)
    ele_to = _height_at(day.geometry, day.cumulative, to_m)
    return {
        "kind": kind,
        "from": first,
        "to": last,
        "point_from": _nearest_vertex(day.cumulative, from_m),
        "point_to": _nearest_vertex(day.cumulative, to_m),
        "from_m": round(from_m, _METRE_PRECISION),
        "to_m": round(to_m, _METRE_PRECISION),
        "distance_m": round(to_m - from_m, _METRE_PRECISION),
        "ascent_m": ascent,
        "descent_m": descent,
        "ele_from": None if ele_from is None else round(ele_from),
        "ele_to": None if ele_to is None else round(ele_to),
        "duration_s": (
            None if span_t is None else day.elapsed(span_t[1]) - day.elapsed(span_t[0])
        ),
        "moving_s": (
            None if span_t is None else day.moving(span_t[1]) - day.moving(span_t[0])
        ),
        "lift_kind": None,
        "_span_m": span_m,
        "_span_t": span_t,
        "_extra": (0, 0),
    }


def _add_seconds(row: dict[str, Any], elapsed: int, moving: int) -> None:
    """Credit a row with seconds from a piece folded elsewhere.

    The seconds are kept apart (``_extra``) so a later join, which
    remeasures the row from its spans, carries them over.

    Args:
        row: The row credited.
        elapsed: Wall seconds.
        moving: Moving seconds among them.

    """
    if row["duration_s"] is None:
        return
    row["duration_s"] += elapsed
    row["moving_s"] += moving
    row["_extra"] = (row["_extra"][0] + elapsed, row["_extra"][1] + moving)


def _ride_spans(day: _Day, render: dict[str, Any]) -> list[tuple[float, float]]:
    """Return the render's lift rides as ``(from_m, to_m)`` along its geometry.

    Read off the wire rides' ``point_from`` / ``point_to``, the geometry's
    vertices at the two stations (``track.lift_wire``), so the metres are
    the geometry's own. A ride whose indices do not hold together is
    skipped.

    Args:
        day: The day's measures.
        render: The render record.

    Returns:
        The rides, in track order.

    """
    spans: list[tuple[float, float]] = []
    last = len(day.cumulative) - 1
    for ride in render.get("lift_ranges") or []:
        first, final = ride.get("point_from"), ride.get("point_to")
        if not isinstance(first, int) or not isinstance(final, int):
            continue
        if not 0 <= first < final <= last:
            continue
        spans.append((day.cumulative[first], day.cumulative[final]))
    return sorted(spans)


def _off_rides(
    span: tuple[float, float], rides: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Return the stretches of ``span`` that lie on no ride.

    Args:
        span: ``(from_m, to_m)``.
        rides: ``(from_m, to_m)`` rides, in track order.

    Returns:
        The pieces left, in order; ``[span]`` when no ride touches it.

    """
    pieces: list[tuple[float, float]] = []
    cursor, end = span
    for ride_from, ride_to in rides:
        if ride_to <= cursor or ride_from >= end:
            continue
        if ride_from > cursor:
            pieces.append((cursor, ride_from))
        cursor = max(cursor, ride_to)
    if cursor < end:
        pieces.append((cursor, end))
    return pieces


def _untimed_rows(day: _Day, render: dict[str, Any]) -> list[dict[str, Any]]:
    """Return an untimed day's rows: its legs, with no time, rides taken out.

    SNOW-1736: a copy of a recorded day carries its rides. Each ride's
    stretch is subtracted from every leg it crosses, and a leg a ride cuts
    through becomes two rows; a leg no ride touches is one row in its own
    indices, as before.

    Args:
        day: The day's measures.
        render: The render record.

    Returns:
        Climb and descent rows, in track order.

    """
    rides = _ride_spans(day, render)
    rows = []
    for leg in render.get("legs") or []:
        span = (day.cumulative[leg["point_from"]], day.cumulative[leg["point_to"]])
        kind = "climb" if leg["climbing"] else "descent"
        pieces = _off_rides(span, rides)
        if pieces == [span]:
            row = _row(day, kind, span, None)
            row.update(
                {
                    "from": leg["from"],
                    "to": leg["to"],
                    "point_from": leg["point_from"],
                    "point_to": leg["point_to"],
                }
            )
            rows.append(row)
            continue
        rows.extend(_row(day, kind, piece, None) for piece in pieces)
    return rows


def _rides(
    points: Sequence[Point], timing: dict[str, Any], day: _Day
) -> list[dict[str, Any]]:
    """Return the day's lift rides as events, by time and by metres.

    Args:
        points: The stored timed track.
        timing: Its timing record.
        day: The day's measures.

    Returns:
        ``{"kind": "lift", "t", "m", "lift_kind"}`` per ride, in order;
        ``t`` and ``m`` are ``(from, to)`` pairs.

    """
    rides = []
    for ride in timing.get("lifts") or []:
        placed = ride_ranges_m(points, [ride])
        if not placed:
            continue
        from_m, to_m = placed[0]["from_m"], placed[0]["to_m"]
        # The wire drops a ride whose stations meet on one vertex
        # (``track.lift_wire.wire_lifts``); so does the list.
        if _nearest_vertex(day.cumulative, to_m) <= _nearest_vertex(
            day.cumulative, from_m
        ):
            continue
        rides.append(
            {
                "kind": "lift",
                "t": (float(ride[0]), float(ride[1])),
                "m": (from_m, to_m),
                "lift_kind": placed[0]["kind"],
            }
        )
    return rides


def _clear_of_rides(
    t_from: float, t_to: float, rides: list[dict[str, Any]]
) -> list[tuple[float, float, dict[str, Any] | None]]:
    """Return what is left of a stop once every ride it touches is taken out.

    ``track.timing.detect_pauses`` joins waits up to two minutes apart, so a
    short ride between a wait at its bottom station and one at its top can
    sit inside a single pause. Taking the ride out leaves both waits, and
    each is a stop of its own: the one before keeps the pause's anchor, and
    the one after sits at the top station of the ride it follows.

    Args:
        t_from: The stop's start.
        t_to: Its end.
        rides: The day's ride events, in time order.

    Returns:
        ``(t_from, t_to, after)`` for each portion with time left, in order.
        ``after`` is the ride the portion follows, or None when it starts
        with the pause itself.

    """
    portions: list[tuple[float, float, dict[str, Any] | None]] = []
    start, after = t_from, None
    for ride in sorted(rides, key=lambda event: event["t"][0]):
        ride_from, ride_to = ride["t"]
        if not (start < ride_to and ride_from < t_to):
            continue
        if start < ride_from:
            portions.append((start, ride_from, after))
        start, after = max(start, ride_to), ride
    if start < t_to:
        portions.append((start, t_to, after))
    return portions


def _top_station(day: _Day, ride: dict[str, Any]) -> dict[str, Any]:
    """Return where a wait after a ride is placed: at the ride's top station.

    Args:
        day: The day's measures.
        ride: The ride event the wait follows.

    Returns:
        ``{"lon", "lat", "along_m"}`` at the geometry vertex nearest the
        ride's end.

    """
    along_m = ride["m"][1]
    vertex = day.geometry[_nearest_vertex(day.cumulative, along_m)]
    return {"lon": vertex[0], "lat": vertex[1], "along_m": along_m}


def _events(
    points: Sequence[Point],
    timing: dict[str, Any],
    summary: dict[str, Any],
    day: _Day,
) -> list[dict[str, Any]]:
    """Return the day's rides and stops, in time order, the stops clipped.

    Args:
        points: The stored timed track.
        timing: Its timing record.
        summary: Its ``timing_summary``.
        day: The day's measures.

    Returns:
        ``{"kind", "t", "m", …}`` events: ``t`` and ``m`` are
        ``(from, to)`` pairs; a stop carries its summary entry.

    """
    rides = _rides(points, timing, day)
    laid = []
    # ``timing_summary`` builds its stops from ``stops(timing)``, one for
    # one and in order, so the two zip exactly.
    for pause, stop in zip(stops(timing), summary["stops"], strict=True):
        for t_from, t_to, after in _clear_of_rides(
            float(pause[0]), float(pause[1]), rides
        ):
            place = stop if after is None else {**stop, **_top_station(day, after)}
            laid.append(
                {
                    "kind": "stop",
                    "t": (t_from, t_to),
                    "m": (place["along_m"], place["along_m"]),
                    "stop": place,
                }
            )
    return sorted([*rides, *laid], key=lambda event: event["t"][0])


def _moving_pieces(
    day: _Day,
    legs: list[tuple[float, float, bool]],
    span_m: tuple[float, float],
    span_t: tuple[float, float],
    clock: tuple[list[float], list[float]],
) -> list[dict[str, Any]]:
    """Return one moving stretch, cut into climbs and descents by the legs.

    Args:
        day: The day's measures.
        legs: The leg spans, ``(from_m, to_m, climbing)``.
        span_m: The stretch's metres.
        span_t: Its time.
        clock: The stored track's ``(moving clock, cumulative)``: each
            stored point's moving-clock reading and metres, for the time
            at each cut.

    Returns:
        The rows, in order; one with no length when the stretch has none.

    """
    from_m, to_m = span_m
    cuts = sorted({leg[0] for leg in legs if from_m < leg[0] < to_m})
    marks = [from_m, *cuts, to_m]
    times = [span_t[0]]
    for cut in cuts:
        moved = time_at(clock[0], clock[1], cut)
        times.append(day.when_moved(moved, (times[-1], span_t[1])))
    times.append(span_t[1])
    rows: list[dict[str, Any]] = []
    if from_m >= to_m and span_t[1] <= span_t[0]:
        # No ground and no time: nothing happened between the two events.
        return rows
    for index in range(len(marks) - 1):
        middle = (marks[index] + marks[index + 1]) / 2
        climbing = next(
            (leg[2] for leg in legs if leg[0] <= middle <= leg[1]), legs[-1][2]
        )
        rows.append(
            _row(
                day,
                "climb" if climbing else "descent",
                (marks[index], marks[index + 1]),
                (times[index], times[index + 1]),
            )
        )
    return rows


def _join(day: _Day, keep: dict[str, Any], other: dict[str, Any]) -> dict[str, Any]:
    """Return ``keep`` grown over ``other``, its neighbour, remeasured.

    Args:
        day: The day's measures.
        keep: The row whose kind survives.
        other: The row it absorbs.

    Returns:
        A new row spanning both.

    """
    span_m = (
        min(keep["_span_m"][0], other["_span_m"][0]),
        max(keep["_span_m"][1], other["_span_m"][1]),
    )
    span_t = (
        min(keep["_span_t"][0], other["_span_t"][0]),
        max(keep["_span_t"][1], other["_span_t"][1]),
    )
    joined = _row(day, keep["kind"], span_m, span_t)
    joined["lift_kind"] = keep["lift_kind"]
    for row in (keep, other):
        _add_seconds(joined, *row["_extra"])
    return joined


def _join_into_lift(
    day: _Day, rows: list[dict[str, Any]], lift: int, piece: int
) -> bool:
    """Fold a leftover piece's ground into a lift, its seconds into a leg row.

    A lift row carries ride time only, so its time stays its ride's span
    and its moving time 0. The piece's seconds — the shuffle to or from
    the cabin, moving or not — go to the nearest climb or descent row
    (a long one first), so the time invariant still counts each once.

    Args:
        day: The day's measures.
        rows: The rows in order; changed in place.
        lift: The lift row's index.
        piece: The leftover's index.

    Returns:
        False, leaving the rows as they were, when the day has no climb or
        descent row to take the seconds.

    """
    moving = ("climb", "descent")
    others = sorted(
        (n for n in range(len(rows)) if n != piece and rows[n]["kind"] in moving),
        key=lambda n: (_segment_count(rows[n]) < LEFTOVER_MIN_SEGMENTS, abs(n - piece)),
    )
    if not others:
        return False
    taker = rows[others[0]]
    _add_seconds(taker, rows[piece]["duration_s"] or 0, rows[piece]["moving_s"] or 0)
    keep, other = rows[lift], rows[piece]
    span_m = (
        min(keep["_span_m"][0], other["_span_m"][0]),
        max(keep["_span_m"][1], other["_span_m"][1]),
    )
    joined = _row(day, "lift", span_m, keep["_span_t"])
    joined["lift_kind"] = keep["lift_kind"]
    _add_seconds(joined, *keep["_extra"])
    rows[lift] = joined
    del rows[piece]
    return True


def _segment_count(row: dict[str, Any]) -> int:
    """Return how many segments a row covers (0 for none)."""
    return max(int(row["to"]) - int(row["from"]) + 1, 0)


def _absorb_leftovers(day: _Day, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Fold each too-short moving piece into its neighbour.

    A climb or descent of fewer than ``LEFTOVER_MIN_SEGMENTS`` segments
    beside a lift gives the lift its ground (the one before it first) and
    its seconds to the nearest climb or descent (``_join_into_lift``). One beside no
    lift joins the climb or descent beside it, whose kind it takes; one
    with a stop on either side is kept.

    Args:
        day: The day's measures.
        rows: The rows in order.

    Returns:
        The rows with the leftovers folded in.

    """
    moving = ("climb", "descent")
    for target in (("lift",), moving):
        index = 0
        while index < len(rows):
            row = rows[index]
            short = _segment_count(row) < LEFTOVER_MIN_SEGMENTS
            if row["kind"] not in moving or not short:
                index += 1
                continue
            neighbours = [n for n in (index - 1, index + 1) if 0 <= n < len(rows)]
            into = next((n for n in neighbours if rows[n]["kind"] in target), None)
            if into is None:
                index += 1
                continue
            if target == ("lift",):
                if not _join_into_lift(day, rows, into, index):
                    index += 1
                    continue
            else:
                rows[into] = _join(day, rows[into], row)
                del rows[index]
            index = max(index - 1, 0)
    return rows


def day_breakdown(
    points: Sequence[Point],
    render: dict[str, Any],
    *,
    samples: dict[str, Any] | None,
    timing: dict[str, Any] | None,
    summary: dict[str, Any] | None,
    breaks: Sequence[int] | None = None,
) -> list[dict[str, Any]]:
    """Return a day's rows, in the order they happened.

    Args:
        points: The stored track, ``[lon, lat, ele, t]`` when timed.
        render: Its ``track.render.build_track_render`` record, built with
            the rides (``lifts=``) so the stations are vertices.
        samples: The slope record the render was built from, or None.
        timing: The track's timing record, or None.
        summary: Its ``track.timing_summary.timing_summary``, or None for
            an untimed day.
        breaks: The stored line's gaps (SNOW-1732), or None. A render
            with ``breaks`` is cut stretch by stretch (``_stretch_rows``).

    Returns:
        The rows described in this module's header; empty for a line too
        short to hold one.

    """
    if render.get("breaks"):
        return _stretch_rows(
            points,
            render,
            samples=samples,
            timing=timing,
            timed=summary is not None,
            breaks=breaks,
        )
    return _day_rows(points, render, samples=samples, timing=timing, summary=summary)


def _stretch_rows(
    points: Sequence[Point],
    render: dict[str, Any],
    *,
    samples: dict[str, Any] | None,
    timing: dict[str, Any] | None,
    timed: bool,
    breaks: Sequence[int] | None,
) -> list[dict[str, Any]]:
    """Return the rows of a kept line with gaps, one stretch at a time.

    SNOW-1732. Each stretch is a day of its own (``_day_rows``) over its
    own render (``track.render.stretch_renders``), slope record, points
    and timing, so no row runs across a gap and no second of the time a
    gap stood for is in any row. Each stretch's rows are moved on by its
    first segment, its first vertex and the kept metres before it.

    Args:
        points: The stored track.
        render: Its render record, with ``breaks``.
        samples: Its slope record, or None.
        timing: Its timing record, or None.
        timed: Whether the day has a clock (a summary was made).
        breaks: The stored line's gaps.

    Returns:
        The rows, in order.

    """
    parts = stretch_renders(render)
    cleaned = clean_breaks(list(breaks or ()), len(points))
    stretches = (
        split(list(points), cleaned)
        if len(cleaned) + 1 == len(parts)
        else [[] for _ in parts]
    )
    records = split_record(samples, len(parts))
    rows: list[dict[str, Any]] = []
    metres_offset = 0.0
    for part, stretch, record in zip(parts, stretches, records, strict=True):
        segment_offset = int(part["offset"]["segment"])
        point_offset = int(part["offset"]["point"])
        stretch_timing, stretch_summary = None, None
        if timed and timing and stretch:
            t_from, t_to = int(stretch[0][3]), int(stretch[-1][3])
            stretch = [[*point[:3], int(point[3]) - t_from] for point in stretch]
            stretch_timing = rebase_timing(timing, t_from, t_to)
            stretch_summary = timing_summary(stretch, stretch_timing)
        for row in _day_rows(
            stretch,
            part,
            samples=record,
            timing=stretch_timing,
            summary=stretch_summary,
        ):
            rows.append(_moved(row, segment_offset, point_offset, metres_offset))
        metres_offset += (cumulative_distances(part.get("geometry") or []) or [0.0])[-1]
    return rows


def _moved(
    row: dict[str, Any], segments: int, points: int, metres: float
) -> dict[str, Any]:
    """Return a stretch's row moved on into the whole line's indexes.

    Args:
        row: A row as ``_day_rows`` answers it.
        segments: The stretch's first segment in the whole line.
        points: Its first vertex.
        metres: The kept metres before it.

    Returns:
        A new row.

    """
    moved = dict(row)
    for key, offset in (
        ("from", segments),
        ("to", segments),
        ("point_from", points),
        ("point_to", points),
    ):
        if isinstance(moved.get(key), int):
            moved[key] += offset
    for key in ("from_m", "to_m", "along_m"):
        if isinstance(moved.get(key), int | float):
            moved[key] = round(moved[key] + metres, _METRE_PRECISION)
    return moved


def _day_rows(
    points: Sequence[Point],
    render: dict[str, Any],
    *,
    samples: dict[str, Any] | None,
    timing: dict[str, Any] | None,
    summary: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Return one stretch's rows: ``day_breakdown``'s body, for one line.

    Args:
        points: The stored track.
        render: Its render record.
        samples: Its slope record, or None.
        timing: Its timing record, or None.
        summary: Its timing summary, or None for an untimed day.

    Returns:
        The rows.

    """
    geometry = render.get("geometry") or []
    if len(geometry) < 2:
        return []
    cumulative = cumulative_distances(geometry)
    boundaries = wire_boundaries(cumulative[-1], samples if "slope" in render else None)
    if len(boundaries) < 2:
        return []
    if summary is None or not timing:
        day = _Day(geometry, boundaries, 0.0, [])
        return [_public(row) for row in _untimed_rows(day, render)]

    times = [float(point[3]) for point in points]
    excluded = [
        (float(span[0]), float(span[1]))
        for span in [*timing.get("pauses", []), *(timing.get("lifts") or [])]
    ]
    day = _Day(geometry, boundaries, times[0], excluded)
    clock = (
        [day.moving_clock(t) for t in times],
        cumulative_distances([list(point) for point in points]),
    )
    legs = _leg_spans(render, geometry, day.cumulative)

    rows: list[dict[str, Any]] = []
    t_cursor, m_cursor = times[0], 0.0
    for event in _events(points, timing, summary, day):
        # Held to the recording: a span the record runs past the last
        # point would otherwise leave the clock running backwards.
        t_from = min(max(event["t"][0], t_cursor), times[-1])
        m_from = min(max(event["m"][0], m_cursor), day.cumulative[-1])
        rows.extend(
            _moving_pieces(day, legs, (m_cursor, m_from), (t_cursor, t_from), clock)
        )
        t_to = min(max(event["t"][1], t_from), times[-1])
        m_to = min(max(event["m"][1], m_from), day.cumulative[-1])
        row = _row(day, event["kind"], (m_from, m_to), (t_from, t_to))
        if event["kind"] == "lift":
            row["lift_kind"] = event["lift_kind"]
        else:
            stop = event["stop"]
            row.update(
                {"lon": stop["lon"], "lat": stop["lat"], "along_m": stop["along_m"]}
            )
        rows.append(row)
        t_cursor, m_cursor = t_to, m_to
    rows.extend(
        _moving_pieces(
            day, legs, (m_cursor, day.cumulative[-1]), (t_cursor, times[-1]), clock
        )
    )
    rows = _absorb_leftovers(day, rows)
    logger.debug("day breakdown: %d rows", len(rows))
    return [_public(row) for row in rows]


def _public(row: dict[str, Any]) -> dict[str, Any]:
    """Return a row without its working spans.

    Args:
        row: A row as built here.

    Returns:
        A copy, the ``_span_*`` keys dropped.

    """
    return {key: value for key, value in row.items() if not key.startswith("_")}
