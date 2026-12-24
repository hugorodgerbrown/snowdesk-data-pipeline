"""
track/lifts.py — the lift rides on a recorded track (SNOW-994).

A lift-served day climbs most of its height sitting down. Read as a
plain series, a cable car is 640 m of ascent the skier never made, so a
recorded route quotes a climb several times what was walked or skinned.
This module finds the rides once, at upload, from the full-resolution
timed series (the file is not kept, so nothing later can), and answers
them by TIME, with the two stations' positions:

``[[t_from, t_to, lon_from, lat_from, lon_to, lat_to], …]`` — seconds
since the route's ``started_at``, the same base as the timing record's
pauses (``track.timing``), so a ride survives the point thinning, a trim
(``track.trim.rebase_timing``) and a re-render untouched; and the first
and last fix on the lift (SNOW-1546), its stations, which the thinning
would otherwise lose. The ingest stores each as
``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]`` in
``Route.timing["lifts"]`` — the anchors after ``kind``, so a reader of
the first three is unchanged, and a ride stored before SNOW-1546 is
``[t_from, t_to, kind]`` alone. The kind is named later, from the map
(``apps.routes.services.lift_kinds``).

## What a ride is

A ride is what nothing on skis or on foot does: a long, straight climb or
fall at a steady machine speed. A ride goes up or down (SNOW-1559): a
skier "downloads" a gondola into the valley at the end of a day. Read over
``WINDOW_S`` windows of the series, a window is lift-like when:

* it climbs or falls at least ``CLIMB_RATE_MIN_MS`` (not a traverse);
* its ground speed (chord over time) lies in ``SPEED_MIN_MS`` to
  ``SPEED_MAX_MS`` — a skinner manages 0.5 m/s, a skier going up does not
  exist, and a chair, a gondola or a drag runs at 2 to 7 (a drag at
  2.2 to 2.4 on the Bruson day, SNOW-1561);
* its chord is at least ``STRAIGHTNESS_MIN`` of its path: a lift runs on
  a cable, and a skin track zigzags.

Climbs and falls are read in two passes, so a lift up and a run straight
down off it never make one candidate. Every step a lift-like window covers
is on a ride. A **signal gap** (two
consecutive fixes more than ``GAP_S`` apart: a cabin's metal shell cuts
the GPS) is lift-like on its own when the speed and climb it implies fit
the same band; the Verbier Jumbo is one 403 s gap, 644 m up. A gap counts
going up only: it has no speed series to show it was steady, and a jump
down across one is also a skier out of signal on a run. A gap may also
hold the queue at the bottom station, which can be five minutes or more
(Hugo, 24 Dec 2026), and that pulls its ground speed under
``SPEED_MIN_MS``; so a gap up is also a ride when it climbs at least
``GAP_CLIMB_RATE_MIN_MS`` across its whole time, which no one skinning or
walking holds.

**A stale fix after a gap is dropped.** The first fix a watch writes as
it finds the sky again can carry the height of where it is but a
position it has not caught up with: on the Mont Gelée cable car (15 Dec
2026) the fix after a 235 s gap sat 2,983 m up but only 220 m from the
bottom station, and the next, 8 s later, 600 m on at the top. Judged as
it stands, the gap moves too slowly to be a ride and the step after it
impossibly fast, so the ride was lost. A fix just after a gap that the
next fix leaves faster than ``STALE_SPEED_MS`` (nothing on a lift, on
skis or on foot) is that stale position, and is left out, so the gap
runs to the first fix that is where it says. Consecutive
lift-like steps are one candidate ride; candidates less than ``MERGE_S``
apart join when the joined run is still straight (a chair slowing at a
pylon); and a candidate is a ride when it climbs or falls at least
``CLIMB_MIN_M`` in all and holds the speed and straightness bands over
its whole length.

**A ride down must also be steady.** A schuss down a cat track is
straight and fast enough to pass every test above; what it is not is
steady. A cabin holds its speed, and a skier's swings and checks do not:
the coefficient of variation of ground speed over ``STEADY_WINDOW_S``
windows is at most ``DOWN_STEADINESS_MAX`` on a ride down (0.05 to 0.09 on
the two real downloads we hold) and 0.22 or more on every straight ski run
on the same days. Only moving windows count, so a cabin stood still
mid-line does not read as unsteady.

**A cabin that stops mid-line** splits a ride down in two: on the Verbier
day it stands for two minutes, mostly out of signal, above the village.
Two descending candidates at most ``HALT_S`` apart, whose facing ends are
within ``HALT_M`` of each other (it did not move), join when the joined
run stays straight, and its speed is read over the time it moved. The
join needs two candidates that each passed the
speed tests, so a gap down on its own is still never a ride. Rides up are
read exactly as before.

A ride runs **station to station**: a window reaching into a ride from
the station flags the seconds stood there too, so each run then loses
the steps at either end slower than ``STATION_SPEED_MS``, and its ends
are the fixes where it left one station and reached the other. It spans
the time on the lift and no more. The calibration is the canonical lift-served day
(``apps/routes/fixtures/recordings/verbier-lift-served-day.gpx``): four
rides, and the midday climb on foot (0.1 m/s vertical) is not one.

## Into metres

``ride_ranges_m`` maps rides onto a stored track in the sampler's own
along-track metres (``track.slope_samples.cumulative_distances``), so a
ride lands on the same ground the profile, the terrain walk and a trim
measure in. Each end is placed by its station anchor, projected onto the
stored segments whose time span holds that end's time
(``anchored_metres``, SNOW-1546): a thinned line keeps one point at the
start of a station wait and the next up the cable, so interpolating the
ride's time between them would start the ride mid-wait. An end with no
anchor falls back to its time. ``within_ride`` is the ingest's test for a
climb pair inside a ride, and ``position_at`` where a stored track was at
a time, for the kind lookup of a ride with no anchors. ``metres_at`` is
the one time-to-metres rule; ``anchored_metres`` is the one projection,
which ``track.timing_summary`` uses for a stop (SNOW-1537).

## Rides missed in a signal gap

``missed_rides`` (SNOW-1740) finds, on a day already saved, the rides up
a signal gap that the rules above now see and the upload's did not. The
file is gone, so it reads the stored, thinned points, and keeps a ride
only where the timing record's own gaps hold at least
``GAP_CLIMB_SHARE_MIN`` of its climb: a wide spacing the thinning left
looks like a gap here, and is not one.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import bisect
import logging
import math
from collections.abc import Sequence
from typing import Any

from track.geo import haversine_m
from track.slope_samples import cumulative_distances
from track.stretches import split

logger = logging.getLogger(__name__)

# The window a ride is read over, in seconds: long enough to average out a
# fix's scatter, short enough that the ends of a ride stay sharp.
WINDOW_S = 30
# A window shorter than this share of ``WINDOW_S`` (the end of the series,
# or one cut short by a signal gap) is too short to judge.
_WINDOW_SHARE_MIN = 0.5
# Ground speed, metres a second, a lift runs at.
SPEED_MIN_MS = 2.0
SPEED_MAX_MS = 7.0
# A ride's chord over its path: a lift runs straight up its cable.
STRAIGHTNESS_MIN = 0.97
# How fast a window must climb, metres a second, to be ascending.
CLIMB_RATE_MIN_MS = 0.1
# The least height a ride climbs, metres. Below it, a flat cat track at
# speed is not worth calling a lift.
CLIMB_MIN_M = 40.0
# Consecutive fixes further apart than this are a signal gap (the timing
# record's own ``GAP_MIN_S``).
GAP_S = 60
# SNOW-1559: the windows a ride down's steadiness is read over, in seconds,
# and the most its ground speed may vary over them (coefficient of
# variation): a cabin holds its speed, a skier does not.
STEADY_WINDOW_S = 10
DOWN_STEADINESS_MAX = 0.15
# SNOW-1559: a cabin stopped mid-line. Two descending candidates this far
# apart in seconds, and this close in metres across the break, are one ride.
HALT_S = 180
HALT_M = 30.0
# Two candidate rides this close, in seconds, may be one ride.
MERGE_S = 30
# A gap climbing at least this fast, metres a second over its whole time,
# is a ride however long the queue inside it: 1,080 m an hour, which no
# skinner holds out of signal.
GAP_CLIMB_RATE_MIN_MS = 0.3
# Such a gap must also cover at least this much ground per metre it climbs:
# no cable rises steeper than about 63°, and a gap that climbs while going
# nowhere is a watch whose position froze (the Bruson day has six).
GAP_RUN_PER_RISE_MIN = 0.5
# SNOW-1732 follow-up: faster than this, metres a second, a step out of
# a fix just after a signal gap means that fix's position was stale.
STALE_SPEED_MS = 40.0
# A step at a ride's either end slower than this, metres a second, is the
# skier still in the station: a window reaching into the ride flags it.
STATION_SPEED_MS = 1.0

#: How far a ride's end may sit below its top (or a ride down's above its
#: bottom) before the tail is cut back to it, metres: past a station's
#: height noise (SNOW-1561).
EXTREME_TOLERANCE_M = 3.0

# Decimal places a ride's metres are written to.
_METRE_PRECISION = 1

Point = Sequence[Any]


def _is_number(value: Any) -> bool:
    """Return whether an ordinate is a usable number (never a bool).

    Args:
        value: One ordinate.

    Returns:
        True for an int or float that is not a bool.

    """
    return isinstance(value, int | float) and not isinstance(value, bool)


def _without_stale_fixes(fixes: list[Point]) -> list[Point]:
    """Return the fixes with each stale position after a signal gap left out.

    A fix that follows a gap of more than ``GAP_S`` and that the next fix
    leaves faster than ``STALE_SPEED_MS`` is the watch's first guess as
    the signal came back; it is dropped, and the test runs again on the
    fix after it, so the gap ends on the first fix that is where it says.

    Args:
        fixes: ``[lon, lat, ele, t]``, ``t`` strictly increasing.

    Returns:
        A new list; the same fixes when no gap ends on a stale one.

    """
    kept: list[Point] = []
    index = 0
    while index < len(fixes):
        fix = fixes[index]
        if (
            kept
            and index + 1 < len(fixes)
            and fix[3] - kept[-1][3] > GAP_S
            and _distance_m(fix, fixes[index + 1])
            > STALE_SPEED_MS * (fixes[index + 1][3] - fix[3])
        ):
            index += 1
            continue
        kept.append(fix)
        index += 1
    return kept


def _distance_m(first: Point, second: Point) -> float:
    """Return the great-circle distance between two ``[lon, lat, …]`` fixes.

    Args:
        first: One fix.
        second: The other.

    Returns:
        Metres.

    """
    return haversine_m(first[1], first[0], second[1], second[0])


def _one_per_second(points: Sequence[Point]) -> list[Point]:
    """Return the fixes with at most one per whole second, the first kept.

    The same bound ``track.timing`` puts on its own scan: a crafted file
    packing many fixes into one second cannot make a window hold more
    fixes than it has seconds.

    Args:
        points: ``[lon, lat, ele, t]`` fixes, ``t`` never decreasing.

    Returns:
        A new list, ``t`` strictly increasing in whole seconds.

    """
    kept: list[Point] = []
    last_second: int | None = None
    for point in points:
        second = math.floor(point[3])
        if second != last_second:
            kept.append(point)
            last_second = second
    return kept


def _fits(
    chord_m: float,
    path_m: float,
    climb_m: float,
    seconds: float,
    *,
    direction: int = 1,
) -> bool:
    """Return whether one stretch moves the way a lift does.

    Args:
        chord_m: Straight-line distance between its ends.
        path_m: Distance along its fixes.
        climb_m: Height gained end to end; negative for a fall.
        seconds: Time it took.
        direction: 1 to look for a climb, -1 for a fall (SNOW-1559).

    Returns:
        True when its speed, straightness and climb rate all fit.

    """
    if seconds <= 0 or path_m <= 0:
        return False
    speed = chord_m / seconds
    climb = climb_m * direction
    return (
        SPEED_MIN_MS <= speed <= SPEED_MAX_MS
        and chord_m / path_m >= STRAIGHTNESS_MIN
        and climb / seconds >= CLIMB_RATE_MIN_MS
    )


def _queued_ride_up(chord_m: float, climb_m: float, seconds: float) -> bool:
    """Return whether a signal gap is a ride up with a queue inside it.

    The wait at the bottom station pulls a gap's ground speed under
    ``SPEED_MIN_MS``; its climb over the whole time still outruns anyone
    on foot or on skins.

    Args:
        chord_m: Straight-line distance across the gap.
        climb_m: Height gained across it.
        seconds: Its length.

    Returns:
        True when it climbs at least ``GAP_CLIMB_RATE_MIN_MS``, covers at
        least ``GAP_RUN_PER_RISE_MIN`` of ground per metre of climb, and
        moves no faster than ``SPEED_MAX_MS``.

    """
    return (
        seconds > 0
        and climb_m / seconds >= GAP_CLIMB_RATE_MIN_MS
        and chord_m >= climb_m * GAP_RUN_PER_RISE_MIN
        and chord_m / seconds <= SPEED_MAX_MS
    )


def _gap_fits(first: Point, following: Point) -> bool:
    """Return whether a signal gap implies a lift ride.

    Args:
        first: The fix before the gap.
        following: The fix after it.

    Returns:
        True when the straight jump across it fits the bands, going up:
        a jump down is also a skier out of signal on a run (SNOW-1559).

    """
    if not (_is_number(first[2]) and _is_number(following[2])):
        return False
    chord = _distance_m(first, following)
    climb = following[2] - first[2]
    seconds = following[3] - first[3]
    return _fits(chord, chord, climb, seconds) or _queued_ride_up(chord, climb, seconds)


def _window_fits(
    fixes: list[Point],
    cumulative: list[float],
    start: int,
    end: int,
    direction: int,
) -> bool:
    """Return whether the window from fix ``start`` to fix ``end`` is lift-like.

    Args:
        fixes: The series.
        cumulative: Its along-track distances.
        start: The window's first fix.
        end: Its last.
        direction: 1 for a climb, -1 for a fall.

    Returns:
        True when it is long enough to judge and fits the bands.

    """
    first, last = fixes[start], fixes[end]
    seconds = last[3] - first[3]
    if seconds < WINDOW_S * _WINDOW_SHARE_MIN:
        return False
    if not (_is_number(first[2]) and _is_number(last[2])):
        return False
    return _fits(
        _distance_m(first, last),
        cumulative[end] - cumulative[start],
        last[2] - first[2],
        seconds,
        direction=direction,
    )


def _lift_steps(
    fixes: list[Point], cumulative: list[float], direction: int = 1
) -> list[bool]:
    """Return, per step ``i → i + 1``, whether it is on a lift.

    Climbs and falls are read in separate passes (SNOW-1559), so a lift
    up and a straight run down straight after it never make one
    candidate whose net height cancels out.

    Args:
        fixes: ``[lon, lat, ele, t]``, one per second at most.
        cumulative: Their along-track distances.
        direction: 1 for steps on a ride up, -1 for a ride down.

    Returns:
        ``len(fixes) - 1`` flags.

    """
    count = len(fixes)
    on_lift = [False] * max(count - 1, 0)
    end = 0
    flagged_to = 0
    for start in range(count - 1):
        if fixes[start + 1][3] - fixes[start][3] > GAP_S:
            # A gap counts going up only.
            on_lift[start] = direction == 1 and _gap_fits(
                fixes[start], fixes[start + 1]
            )
            continue
        # The window: the first fix WINDOW_S on, never across a gap.
        end = max(end, start + 1)
        while (
            end < count - 1
            and fixes[end][3] - fixes[start][3] < WINDOW_S
            and fixes[end + 1][3] - fixes[end][3] <= GAP_S
        ):
            end += 1
        if _window_fits(fixes, cumulative, start, end, direction):
            # Each step flagged once however many windows cover it.
            for step in range(max(start, flagged_to), end):
                on_lift[step] = True
            flagged_to = max(flagged_to, end)
    return on_lift


def _runs(on_lift: list[bool]) -> list[list[int]]:
    """Return each maximal run of lift steps as ``[first fix, last fix]``.

    Args:
        on_lift: Per-step flags.

    Returns:
        The runs in order.

    """
    runs: list[list[int]] = []
    for step, flag in enumerate(on_lift):
        if not flag:
            continue
        if runs and runs[-1][1] == step:
            runs[-1][1] = step + 1
        else:
            runs.append([step, step + 1])
    return runs


def _step_speed(fixes: list[Point], step: int) -> float:
    """Return the ground speed of one step ``step → step + 1``, m/s.

    Args:
        fixes: The series.
        step: The step's first fix.

    Returns:
        Metres a second; 0.0 for a step taking no time.

    """
    seconds = float(fixes[step + 1][3] - fixes[step][3])
    if seconds <= 0:
        return 0.0
    return _distance_m(fixes[step], fixes[step + 1]) / seconds


def _to_extremes(
    fixes: list[Point], first: int, last: int, direction: int
) -> tuple[int, int]:
    """Return a run cut back to its lowest and highest fixes, past noise.

    A window reaching from a lift's top into the run down off it still
    climbs on balance, so it flags the first seconds of the run, and they
    move too fast for the station trim (SNOW-1561). A ride up ends at its
    highest fix and starts at its lowest (a ride down the other way
    round), so a tail that gives back more than ``EXTREME_TOLERANCE_M``
    beyond that fix is cut. Less is the height's own noise at a station.

    Args:
        fixes: The series.
        first: The run's first fix.
        last: Its last.
        direction: 1 for a ride up, -1 for a ride down.

    Returns:
        ``(first, last)``, cut back where a tail went the other way.

    """
    heights = [
        (fixes[i][2] * direction, i)
        for i in range(first, last + 1)
        if _is_number(fixes[i][2])
    ]
    if not heights:
        return first, last
    top, top_at = max(heights)
    bottom, bottom_at = min(heights)
    if (
        _is_number(fixes[last][2])
        and fixes[last][2] * direction < top - EXTREME_TOLERANCE_M
    ):
        last = top_at
    if (
        _is_number(fixes[first][2])
        and fixes[first][2] * direction > bottom + EXTREME_TOLERANCE_M
    ):
        first = bottom_at
    return first, last


def _in_station(fixes: list[Point], step: int, direction: int) -> bool:
    """Return whether one step at a run's end is the skier still in a station.

    A step slower than ``STATION_SPEED_MS`` is, except a gap up that is a
    ride on its own (``_gap_fits``): a queue inside the gap pulls its speed
    down, but the ride is in it too.

    Args:
        fixes: The series.
        step: The step's first fix.
        direction: 1 for rides up, -1 for rides down.

    Returns:
        True when the step should be trimmed off the run.

    """
    if _step_speed(fixes, step) >= STATION_SPEED_MS:
        return False
    return not (
        direction == 1
        and fixes[step + 1][3] - fixes[step][3] > GAP_S
        and _gap_fits(fixes[step], fixes[step + 1])
    )


def _trimmed(
    fixes: list[Point], runs: list[list[int]], direction: int = 1
) -> list[list[int]]:
    """Return runs with their station ends cut off.

    A window straddling a ride's start reads as lift-like while its first
    seconds still stand in the station, so it flags them too. Each run
    loses the steps at either end slower than ``STATION_SPEED_MS``, which
    leaves its ends on the fixes where the ride left and reached a station.

    It is also cut back to its lowest and highest fixes where a tail
    went the other way (``_to_extremes``, SNOW-1561).

    Args:
        fixes: The series.
        runs: ``[first fix, last fix]`` runs.
        direction: 1 for rides up, -1 for rides down.

    Returns:
        The trimmed runs; a run left with no step is dropped.

    """
    trimmed: list[list[int]] = []
    for first, last in runs:
        first, last = _to_extremes(fixes, first, last, direction)
        while first < last and _in_station(fixes, first, direction):
            first += 1
        while last > first and _in_station(fixes, last - 1, direction):
            last -= 1
        if last > first:
            trimmed.append([first, last])
    return trimmed


def _straight(fixes: list[Point], cumulative: list[float], run: list[int]) -> bool:
    """Return whether a run of fixes is straight enough to be a ride.

    Args:
        fixes: The series.
        cumulative: Its along-track distances.
        run: ``[first fix, last fix]``.

    Returns:
        True when its chord is at least ``STRAIGHTNESS_MIN`` of its path.

    """
    path = cumulative[run[1]] - cumulative[run[0]]
    if path <= 0:
        return False
    return _distance_m(fixes[run[0]], fixes[run[1]]) / path >= STRAIGHTNESS_MIN


def _merged(
    fixes: list[Point], cumulative: list[float], runs: list[list[int]]
) -> list[list[int]]:
    """Join candidate rides less than ``MERGE_S`` apart that stay straight.

    Args:
        fixes: The series.
        cumulative: Its along-track distances.
        runs: Candidate rides, in order.

    Returns:
        A new list of runs.

    """
    merged: list[list[int]] = []
    for run in runs:
        if merged and (
            fixes[run[0]][3] - fixes[merged[-1][1]][3] <= MERGE_S
            or _halted(fixes, merged[-1], run)
        ):
            joined = [merged[-1][0], run[1]]
            if _straight(fixes, cumulative, joined):
                merged[-1] = joined
                continue
        merged.append(list(run))
    return merged


def _falls(fixes: list[Point], run: list[int]) -> bool:
    """Return whether a run ends lower than it starts.

    Args:
        fixes: The series.
        run: ``[first fix, last fix]``.

    Returns:
        True when both ends have a height and the last is the lower.

    """
    first, last = fixes[run[0]], fixes[run[1]]
    return _is_number(first[2]) and _is_number(last[2]) and last[2] < first[2]


def _halted(fixes: list[Point], before: list[int], after: list[int]) -> bool:
    """Return whether two descending candidates are one cabin that stopped.

    SNOW-1559: a cabin stood still mid-line, often out of signal, splits a
    ride down in two. Rides up are left as they were.

    Args:
        fixes: The series.
        before: The earlier candidate.
        after: The later one.

    Returns:
        True when both fall, the break lasts at most ``HALT_S`` and the
        fixes either side of it are within ``HALT_M`` of each other.

    """
    end, start = fixes[before[1]], fixes[after[0]]
    return (
        _falls(fixes, before)
        and _falls(fixes, after)
        and start[3] - end[3] <= HALT_S
        and _distance_m(end, start) <= HALT_M
    )


def _steady(fixes: list[Point], run: list[int]) -> bool:
    """Return whether a run holds its speed the way a cabin does.

    SNOW-1559: a ride down must pass this as well; a schuss is straight
    and fast, but a skier's speed swings. The ground speed is read over
    ``STEADY_WINDOW_S`` windows, leaving out a window across a signal gap
    or slower than ``STATION_SPEED_MS`` (a cabin stood still mid-line).

    Args:
        fixes: The series.
        run: ``[first fix, last fix]``.

    Returns:
        True when the speeds' coefficient of variation is at most
        ``DOWN_STEADINESS_MAX``; False with fewer than two windows to read.

    """
    speeds: list[float] = []
    start = run[0]
    while start < run[1]:
        end = start
        while end < run[1] and fixes[end][3] - fixes[start][3] < STEADY_WINDOW_S:
            end += 1
        seconds = fixes[end][3] - fixes[start][3]
        if seconds >= STEADY_WINDOW_S and seconds <= GAP_S:
            speed = _distance_m(fixes[start], fixes[end]) / seconds
            if speed >= STATION_SPEED_MS:
                speeds.append(speed)
        start = end
    if len(speeds) < 2:
        return False
    mean = sum(speeds) / len(speeds)
    spread = math.sqrt(sum((s - mean) ** 2 for s in speeds) / len(speeds))
    return spread / mean <= DOWN_STEADINESS_MAX


def _moving_s(fixes: list[Point], run: list[int]) -> float:
    """Return the seconds of a run spent moving, a standstill left out.

    SNOW-1559: a ride down joined across a halt (``_halted``) is judged on
    its speed while the cabin moved, so a stop mid-line does not pull it
    under ``SPEED_MIN_MS``. A step across a signal gap, or slower than
    ``STATION_SPEED_MS``, is the halt.

    Args:
        fixes: The series.
        run: ``[first fix, last fix]``.

    Returns:
        The seconds in its moving steps.

    """
    moving = 0.0
    for step in range(run[0], run[1]):
        seconds = fixes[step + 1][3] - fixes[step][3]
        if seconds <= GAP_S and _step_speed(fixes, step) >= STATION_SPEED_MS:
            moving += seconds
    return moving


def _has_gap(fixes: list[Point], run: list[int]) -> bool:
    """Return whether a run has a step across a signal gap.

    Args:
        fixes: The series.
        run: ``[first fix, last fix]``.

    Returns:
        True when two of its consecutive fixes are more than ``GAP_S`` apart.

    """
    return any(
        fixes[step + 1][3] - fixes[step][3] > GAP_S for step in range(run[0], run[1])
    )


def _is_ride(fixes: list[Point], cumulative: list[float], run: list[int]) -> bool:
    """Return whether a candidate run is a whole lift ride.

    Args:
        fixes: The series.
        cumulative: Its along-track distances.
        run: ``[first fix, last fix]``.

    Returns:
        True when it climbs or falls ``CLIMB_MIN_M`` and holds the bands
        end to end; a fall must also be steady (``_steady``, SNOW-1559).

    """
    first, last = fixes[run[0]], fixes[run[1]]
    if not (_is_number(first[2]) and _is_number(last[2])):
        return False
    climb = last[2] - first[2]
    if abs(climb) < CLIMB_MIN_M:
        return False
    # A ride up is timed end to end, as before; a ride down on the move.
    seconds = last[3] - first[3] if climb > 0 else _moving_s(fixes, run)
    path = cumulative[run[1]] - cumulative[run[0]]
    if seconds <= 0 or not _straight(fixes, cumulative, run):
        return False
    if climb > 0 and _has_gap(fixes, run) and _queued_ride_up(path, climb, seconds):
        # A queue out of signal at the bottom station (Hugo, 24 Dec 2026).
        return True
    return SPEED_MIN_MS <= path / seconds <= SPEED_MAX_MS and (
        climb > 0 or _steady(fixes, run)
    )


def detect_lifts(points: Sequence[Point]) -> list[list[Any]]:
    """Return the lift rides on one full-resolution timed track.

    Args:
        points: Every fix the file held, ``[lon, lat, ele, t]``, ``t``
            whole seconds since the first fix and never decreasing.

    Returns:
        ``[[t_from, t_to, lon_from, lat_from, lon_to, lat_to], …]`` in
        order, station to station: the times and positions of the first
        and last fix on the lift (SNOW-1546); empty when the track rode
        nothing.

    """
    fixes = _without_stale_fixes(_one_per_second(points))
    if len(fixes) < 2:
        return []
    cumulative = cumulative_distances([list(fix) for fix in fixes])
    # SNOW-1559: rides up and rides down are found apart, then interleaved.
    runs = sorted(
        run
        for direction in (1, -1)
        for run in _merged(
            fixes,
            cumulative,
            _trimmed(
                fixes, _runs(_lift_steps(fixes, cumulative, direction)), direction
            ),
        )
    )
    rides: list[list[Any]] = []
    for run in runs:
        if not _is_ride(fixes, cumulative, run):
            continue
        bottom, top = fixes[run[0]], fixes[run[1]]
        rides.append(
            [
                int(bottom[3]),
                int(top[3]),
                float(bottom[0]),
                float(bottom[1]),
                float(top[0]),
                float(top[1]),
            ]
        )
    return rides


def within_ride(lifts: Sequence[Sequence[Any]], t_from: float, t_to: float) -> bool:
    """Return whether the span ``[t_from, t_to]`` lies inside one ride.

    Args:
        lifts: Rides as ``[t_from, t_to, …]``.
        t_from: The span's start, seconds.
        t_to: Its end.

    Returns:
        True when some ride starts at or before ``t_from`` and ends at or
        after ``t_to``.

    """
    return any(ride[0] <= t_from and t_to <= ride[1] for ride in lifts)


def metres_at(times: list[float], cumulative: list[float], t: float) -> float:
    """Return the along-track distance a track had reached at time ``t``.

    Linear between the two stored points either side; clamped to the
    track's ends. Public because ``track.timing_summary`` falls back to it
    for a stop it cannot place by its anchor (SNOW-1537).

    Args:
        times: Each stored point's ``t``, never decreasing.
        cumulative: Each stored point's along-track distance.
        t: The time, seconds.

    Returns:
        Metres along the track.

    """
    after = bisect.bisect_right(times, t)
    if after <= 0:
        return cumulative[0]
    if after >= len(times):
        return cumulative[-1]
    before = after - 1
    span = times[after] - times[before]
    fraction = 0.0 if span <= 0 else (t - times[before]) / span
    return cumulative[before] + fraction * (cumulative[after] - cumulative[before])


def _foot(
    anchor: tuple[float, float], first: Point, second: Point
) -> tuple[float, float]:
    """Return where ``anchor`` falls on one stored segment, and how far off.

    Measured on a local plane at the segment's latitude (longitude scaled
    by its cosine), which over a stored segment's length is exact to well
    under a metre.

    Args:
        anchor: ``(lon, lat)``.
        first: The segment's start, ``[lon, lat, …]``.
        second: Its end.

    Returns:
        ``(share, distance²)``: the foot's share of the segment, clamped to
        0..1, and the squared plane distance to it, for comparing segments.

    """
    scale = math.cos(math.radians(float(first[1])))
    ax, ay = float(first[0]) * scale, float(first[1])
    bx, by = float(second[0]) * scale, float(second[1])
    px, py = anchor[0] * scale, anchor[1]
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    share = 0.0 if length2 <= 0 else ((px - ax) * dx + (py - ay) * dy) / length2
    share = min(max(share, 0.0), 1.0)
    fx, fy = ax + share * dx, ay + share * dy
    return share, (px - fx) ** 2 + (py - fy) ** 2


def anchored_metres(
    points: Sequence[Point],
    times: list[float],
    cumulative: list[float],
    t_from: float,
    t_to: float,
    anchor: tuple[float, float] | None,
) -> float:
    """Return where an anchor lies along the stored line, held to its time.

    The anchor is projected onto the nearest stored segment among those
    whose time span overlaps ``[t_from, t_to]`` (inclusive), so a line that
    passes the same spot twice places it on the leg it belongs to. With no
    anchor, or no segment overlapping, ``t_from`` is interpolated
    (``metres_at``). A stop (``track.timing_summary``, SNOW-1537) passes its
    pause's span and first fix; a ride's end (``ride_ranges_m``, SNOW-1546)
    passes ``[t, t]`` and its station.

    Args:
        points: The stored track, ``[lon, lat, …]``.
        times: Each point's ``t``, never decreasing.
        cumulative: Each point's along-track distance.
        t_from: The window's start, seconds.
        t_to: Its end.
        anchor: ``(lon, lat)``, or None to place by time alone.

    Returns:
        Metres along the line.

    """
    if anchor is None:
        return metres_at(times, cumulative, t_from)
    best: tuple[float, float] | None = None
    for index in range(len(points) - 1):
        if times[index] > t_to or times[index + 1] < t_from:
            continue
        share, off = _foot(anchor, points[index], points[index + 1])
        if best is None or off < best[1]:
            span = cumulative[index + 1] - cumulative[index]
            best = (cumulative[index] + share * span, off)
    if best is None:
        return metres_at(times, cumulative, t_from)
    return best[0]


def station_anchor(ride: Sequence[Any], *, top: bool) -> tuple[float, float] | None:
    """Return one of a stored ride's station anchors (SNOW-1546), or None.

    Public because the lift-kind lookup (``apps.routes.services.lift_kinds``)
    reads its stations from the same anchors ``ride_ranges_m`` places by.

    Args:
        ride: ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]``,
            or a ride from before SNOW-1546, ``[t_from, t_to, kind]``.
        top: True for the top station (the ride's end), False for the
            bottom (its start).

    Returns:
        ``(lon, lat)``; None when the ride holds no anchors, or a trim cut
        that end (``track.trim.rebase_timing`` writes None there).

    """
    lon_index = 5 if top else 3
    if len(ride) <= lon_index + 1:
        return None
    lon, lat = ride[lon_index], ride[lon_index + 1]
    if not (_is_number(lon) and _is_number(lat)):
        return None
    return float(lon), float(lat)


def ride_ranges_m(
    points: Sequence[Point], lifts: Sequence[Sequence[Any]] | None
) -> list[dict[str, Any]]:
    """Return rides as along-track metres on a stored timed track.

    Each end is placed at its station: the anchor projected onto the
    stored segments whose time span holds that end's time
    (``anchored_metres``, window ``[t, t]``), because a thinned line keeps
    one point at the start of a station wait and the next up the cable,
    and interpolating the ride's time between them lands mid-wait. An end
    with no anchor (a ride stored before SNOW-1546, or an end a trim cut)
    falls back to its time (``metres_at``).

    Args:
        points: The stored track, ``[lon, lat, ele, t]``. An untimed track
            has nowhere to place a time, and answers no range.
        lifts: The timing record's ``lifts``,
            ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]``
            (or the first three alone), or None.

    Returns:
        ``[{"from_m", "to_m", "kind", "duration_s"}, …]`` in order. A ride
        that falls off the track or collapses to no length is dropped.

    """
    if not lifts or len(points) < 2:
        return []
    if not all(len(point) > 3 and _is_number(point[3]) for point in points):
        return []
    times = [float(point[3]) for point in points]
    cumulative = cumulative_distances([list(point) for point in points])
    ranges: list[dict[str, Any]] = []
    for ride in lifts:
        t_from, t_to = float(ride[0]), float(ride[1])
        from_m = round(
            anchored_metres(
                points,
                times,
                cumulative,
                t_from,
                t_from,
                station_anchor(ride, top=False),
            ),
            _METRE_PRECISION,
        )
        to_m = round(
            anchored_metres(
                points, times, cumulative, t_to, t_to, station_anchor(ride, top=True)
            ),
            _METRE_PRECISION,
        )
        if to_m <= from_m:
            continue
        ranges.append(
            {
                "from_m": from_m,
                "to_m": to_m,
                "kind": ride[2] if len(ride) > 2 else None,
                "duration_s": int(ride[1]) - int(ride[0]),
            }
        )
    return ranges


def position_at(points: Sequence[Point], t: float) -> tuple[float, float] | None:
    """Return where a stored timed track was at time ``t``, as ``(lon, lat)``.

    Linear between the two stored points either side, as ``ride_ranges_m``
    places a time; clamped to the track's ends. What the lift-kind lookup
    reads a ride's stations from when the ride holds no anchors.

    Args:
        points: The stored track, ``[lon, lat, ele, t]``.
        t: The time, seconds since its start.

    Returns:
        ``(lon, lat)``, or None for an untimed or empty track.

    """
    if not points or not all(
        len(point) > 3 and _is_number(point[3]) for point in points
    ):
        return None
    times = [float(point[3]) for point in points]
    after = bisect.bisect_right(times, t)
    if after <= 0:
        return float(points[0][0]), float(points[0][1])
    if after >= len(points):
        return float(points[-1][0]), float(points[-1][1])
    before = after - 1
    span = times[after] - times[before]
    fraction = 0.0 if span <= 0 else (t - times[before]) / span
    first, second = points[before], points[after]
    return (
        float(first[0]) + (float(second[0]) - float(first[0])) * fraction,
        float(first[1]) + (float(second[1]) - float(first[1])) * fraction,
    )


#: SNOW-1740: the least share of a missed ride's climb that must fall
#: across the recording's own signal gaps. Below it, the climb happened
#: where the watch had a fix, and the upload's full-resolution detection
#: already judged it.
GAP_CLIMB_SHARE_MIN = 0.5


def _height_at(points: Sequence[Point], times: list[float], t: float) -> float | None:
    """Return a stored timed track's height at time ``t``, or None.

    Linear between the two stored points either side, as ``metres_at``
    places a distance; clamped to the track's ends.

    Args:
        points: The stored track, ``[lon, lat, ele, t]``.
        times: Each point's ``t``.
        t: The time, seconds.

    Returns:
        Metres; None when either point it is read between has no height.

    """
    after = bisect.bisect_right(times, t)
    before = min(max(after - 1, 0), len(points) - 1)
    after = min(after, len(points) - 1)
    low, high = points[before][2], points[after][2]
    if not (_is_number(low) and _is_number(high)):
        return None
    span = times[after] - times[before]
    fraction = 0.0 if span <= 0 else (t - times[before]) / span
    return float(low) + (float(high) - float(low)) * fraction


def _gap_climb(
    points: Sequence[Point],
    times: list[float],
    gaps: Sequence[Sequence[Any]],
    t_from: float,
    t_to: float,
) -> float | None:
    """Return the height gained across recorded gaps inside a ride.

    Each gap is clipped to the ride's span, so a gap that starts at the
    bottom station or ends past the top counts only its part on the ride.

    Args:
        points: The stored track.
        times: Each point's ``t``.
        gaps: The timing record's ``gaps``, ``[[t_from, t_to], …]``.
        t_from: The ride's start.
        t_to: Its end.

    Returns:
        Metres climbed across them; None when no recorded gap lies inside
        the ride, or a height is missing.

    """
    climb = 0.0
    found = False
    for gap in gaps:
        if not (
            isinstance(gap, Sequence)
            and len(gap) >= 2
            and _is_number(gap[0])
            and _is_number(gap[1])
        ):
            continue
        low, high = max(float(gap[0]), t_from), min(float(gap[1]), t_to)
        if high <= low:
            continue
        start, end = _height_at(points, times, low), _height_at(points, times, high)
        if start is None or end is None:
            return None
        climb += end - start
        found = True
    return climb if found else None


def _climbs_in_gaps(
    points: Sequence[Point],
    times: list[float],
    gaps: Sequence[Sequence[Any]],
    ride: Sequence[Any],
) -> bool:
    """Return whether a ride climbs, mostly across recorded signal gaps.

    Args:
        points: The stored stretch it was found on.
        times: Each point's ``t``.
        gaps: The timing record's ``gaps``.
        ride: ``detect_lifts``' ride.

    Returns:
        True when it ends higher than it starts and the gaps inside it
        hold at least ``GAP_CLIMB_SHARE_MIN`` of that climb.

    """
    t_from, t_to = float(ride[0]), float(ride[1])
    bottom = _height_at(points, times, t_from)
    top = _height_at(points, times, t_to)
    if bottom is None or top is None or top <= bottom:
        return False
    gap_climb = _gap_climb(points, times, gaps, t_from, t_to)
    return gap_climb is not None and gap_climb >= GAP_CLIMB_SHARE_MIN * (top - bottom)


def _overlaps(
    from_m: float, to_m: float, taken: Sequence[Sequence[float]], overlap_m: float
) -> bool:
    """Return whether a range overlaps any taken range by more than ``overlap_m``."""
    return any(
        min(to_m, float(other[1])) - max(from_m, float(other[0])) > overlap_m
        for other in taken
    )


def missed_rides(
    points: Sequence[Point],
    breaks: Sequence[int] | None,
    gaps: Sequence[Sequence[Any]] | None,
    taken: Sequence[Sequence[float]],
    *,
    overlap_m: float,
) -> list[dict[str, Any]]:
    """Return the rides up a signal gap that a stored recording does not hold.

    SNOW-1740. A day saved before the stale-fix and queued-gap rules
    (PR #2080) can hold a lift ridden out of signal as runs. The file is
    gone, so ``detect_lifts`` is run again on the STORED points, one
    stretch between ``breaks`` at a time. The stored points are thinned,
    and a wide spacing looks like a signal gap to it, so a ride found is
    only taken when it is one the upload's own gaps explain:

    * it climbs;
    * a gap the timing record holds (``gaps``, from the full-resolution
      series) lies inside it;
    * the climb across those gaps is at least ``GAP_CLIMB_SHARE_MIN`` of
      the ride's;
    * it overlaps no range in ``taken`` (the rides already stored, removed
      ones included, and the lifts the owner marked) by more than
      ``overlap_m``.

    Args:
        points: The stored timed track, ``[lon, lat, ele, t]``.
        breaks: Its gaps between stretches (SNOW-1732), already clean, or None.
        gaps: The timing record's signal gaps, in the same ``t`` base.
        taken: ``[[from_m, to_m], …]`` along the line, a break adding none.
        overlap_m: How much a ride may overlap a taken range, metres.

    Returns:
        ``[{"ride", "from_m", "to_m"}, …]`` in order: ``ride`` is
        ``detect_lifts``' ``[t_from, t_to, lon_from, lat_from, lon_to,
        lat_to]``, and the metres are where ``ride_ranges_m`` places it.
        Empty for an untimed track or one with no recorded gap.

    """
    if not gaps or not all(len(point) > 3 and _is_number(point[3]) for point in points):
        return []
    found: list[dict[str, Any]] = []
    offset_m = 0.0
    for stretch in split(points, breaks):
        times = [float(point[3]) for point in stretch]
        for ride in detect_lifts(stretch):
            if not _climbs_in_gaps(stretch, times, gaps, ride):
                continue
            placed = ride_ranges_m(stretch, [[ride[0], ride[1], None, *ride[2:]]])
            if not placed:
                continue
            from_m = round(placed[0]["from_m"] + offset_m, _METRE_PRECISION)
            to_m = round(placed[0]["to_m"] + offset_m, _METRE_PRECISION)
            if _overlaps(from_m, to_m, taken, overlap_m):
                continue
            found.append({"ride": ride, "from_m": from_m, "to_m": to_m})
        lengths = cumulative_distances([list(point) for point in stretch])
        offset_m += lengths[-1] if lengths else 0.0
    return found
