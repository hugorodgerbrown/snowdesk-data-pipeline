"""
apps/routes/services/edits.py — removing a route's start or its end (SNOW-1536).

An owner can cut the boot-room walk off the front of a recording, or the
stroll to the bar off the back, from the route panel's "…" menu. Two
entry points, both owner-scoped, both used by ``apps/routes/views.py``:

* ``edit_route`` — cut the route to a window. Asked either as a SIDE and
  a cut in metres along the route as it is now (``side="start"``,
  ``cut_m=4600``: what the edit panel sends), or as the KEPT window
  itself in metres along the original (``kept=[from_m, to_m]``: what Undo
  sends back, from the ``previous_kept`` the last edit answered).
* ``restore_route`` — put the original back: ``edit_route`` with the
  whole original as the kept window.

## Every edit is a cut of the original

The first edit snapshots the route into ``Route.original`` — the stored
points and every figure an edit rewrites, plus the terrain record they
were walked with — and every edit after is a cut of THAT, never of the
last cut. So an edit is one window, ``original["kept"]``, in metres along
the original's points; Undo is a second edit back to the window before;
an edit back to the whole original is a Restore; and nothing is lost
however many times the owner changes their mind. ``original`` is written
once, on the first edit, and NEVER cleared (Hugo: keep it there forever):
a Restore rewrites the live fields from it and sets ``kept`` to the whole
line, so a restored route can be cut again from the same original, and a
second Restore rewrites the same fields. ``is_trimmed`` says whether the
route is now less than its original. It is the stored,
simplified track, never the uploaded file, which is parsed and discarded
(docs/decisions/gpx-uploads-are-parsed-not-stored.md). Why the original
is kept at all: docs/decisions/an-edited-route-keeps-its-original.md.

## What a cut writes

The kept points (``track.trim.cut_line``, ends interpolated) and the
figures re-derived from them:

* ``distance_m`` — the original's full-resolution figure, scaled by the
  share of the stored line kept. The full-resolution track is gone, and
  scaling keeps the kept part's figure on the same footing as the whole.
* ``ascent_m`` / ``descent_m`` — summed over the kept points' own
  heights (``climb_totals``), or null when the original's were. The
  climb ridden on a kept lift is left out, as the upload's was (SNOW-994).
* ``started_at`` / ``finished_at`` — for a timed track (SNOW-751), the
  original's ``started_at`` plus the first and the last kept point's
  original ``t``; the kept points' ``t`` are re-based so the first is 0,
  keeping ``t = 0`` at ``started_at``
  (docs/decisions/a-stored-point-carries-its-time.md). Null for an
  untimed track, because its cut has no time of its own to show. A
  Restore puts the original's back.
* ``timing`` — the original's pauses, gaps and lift rides cut and
  re-based to the same window (``track.trim.rebase_timing``). An untimed
  copy of a recorded day keeps only its rides, in metres
  (``track_render.copied_timing``, SNOW-1736), and they are cut by
  distance (``track.trim.cut_metre_ranges``); null for any other untimed
  track.
  A Restore puts the original's back.
* ``crossed_regions`` — resolved again for the kept line.
* ``slope_samples`` — null: the kept line has not been walked. The walk
  is enqueued after the commit, as an upload's is.
* ``track_render`` — the INTERIM drawing until that walk lands: the
  pre-edit terrain geometry cut to the kept window
  (``track_render.interim_render``), so the profile and the figures the
  owner just saw stay the terrain model's rather than falling back to the
  altimeter. It is
  replaced when the walk is stored. The walk may land after a later edit
  has moved the line again, so ``slope_segments._walk_and_store`` drops a
  walk whose points are no longer the row's.

``source_point_count`` — null: it counts the coordinates the FILE held
before thinning, and the kept points are not that file's. The original
keeps it, and a Restore puts it back.

## Edit recording (SNOW-1741)

A recording is edited in one panel: the owner marks missed lifts, turns
lifts back into runs, joins runs, hides legs and trims the ends. Hide,
Show and trim change only ``kept``; the rest are MARKS, kept beside it in
``original["marks"]`` (``ORIGINAL_VERSION`` 3; a version-2 original reads
as no marks):

* ``lifts_added`` — ``[[from_m, to_m, kind_or_null], …]``: stretches the
  owner says were a lift. The kind is filled once the lift is named from
  the map (``lift_kinds.name_lifts``).
* ``lifts_removed`` — ``[[from_m, to_m], …]``: detected rides the owner
  turned back into climbs and descents, each by its range as
  ``track.lifts.ride_ranges_m`` places it. One matching no ride any more
  is dropped when the marks are applied.
* ``joins`` — ``[at_m, …]``: row boundaries the panel joins. Only the
  panel reads them (static/js/recording_edit_core.js).

Every position is metres along the original's points, rounded to 0.1 m,
each list sorted and free of overlaps (``clean_marks``). ``apply_marks``
applies the lift marks to a COPY of the original's timing before the cut
and the rebase, so every figure, the render, the profile and a copy read
``timing`` as before, and no edit changes the rides stored in
``original["timing"]``. A save that changes the marks alone writes the
whole line again from the original with them (``_marked_fields``), its
terrain kept. A Restore clears them.

## Rides missed in a signal gap (SNOW-1740)

The one exception to the rides stored in ``original["timing"]`` never
changing: ``add_missed_rides`` (the ``find_missed_lifts`` command's task)
APPENDS a ride the upload missed in a signal gap
(``track.lifts.missed_rides``), with no kind and ``lifts_checked``
False, so it is named from the map. It never removes, moves or renames
a ride, and never touches the marks: a ride over a stored one (removed or
not) or a marked lift is not added. A route never edited has no
``original`` written; its live timing, climb, drop and render are written
again as ``_marked_fields`` writes them. An edited one has the ride added
to its original, and the live fields rebuilt with its windows and marks
(``_cut_fields``, or ``_marked_fields`` for the whole line) only when the
ride lies in the kept line. A Restore reads ``original["timing"]``, so
it keeps the ride.

``recording_legs`` lists the original's pieces (``track.day_legs``) with
the marks and the kept windows, for the panel. Only a recording offers it
(``is_recording``): an uploaded file or, on a trip, a Suunto workout.

## Save as line (SNOW-1743)

``clean_stretches`` checks the stretches Edit recording's Save as line
posts, in metres along the original as ``kept`` is, and
``apps.routes.services.routes.save_recording_part`` cuts them into a line
of their own. ``line_is_recorded`` says whether a line carries a recorded
time, which no longer offers Share line
(docs/decisions/only-a-saved-line-is-shared.md).

## A tour is edited as a route is (SNOW-1562)

A tour is a ``Trip`` carrying a Route's recorded fields under the same
names (``track_render.Recording``), so the cut and the Restore are the
same for it. ``edit_recording`` and ``restore_recording`` take the model
and a primary key the caller has already authorised; ``edit_route`` and
``restore_route`` are the owner-scoped Route entry points over them, and
``apps.trips`` holds the organiser-scoped tour ones. A Trip stores its
``duration`` rather than deriving it, so its cut writes that too. The
terrain walk is enqueued through the function the caller passes, because
this app may not import the trips app's sampler.

## Locking

The row is read and written under ``select_for_update`` inside one
transaction, so two edits racing each other (a double tap, Undo pressed
as an edit lands) serialise on the row and each cuts what the other left.
The walk is enqueued after the commit, never inside it — the reason is
``enqueue_route_slope_sampling``'s own.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.db import models, transaction

from apps.regions.services.track_regions import resolve_track_regions
from apps.routes.models import Route
from apps.routes.services.lift_kinds import KINDS, enqueue_lift_kinds
from apps.routes.services.slope_segments import enqueue_route_slope_sampling
from apps.routes.services.track_render import (
    COPIED_LIFTS_KEY,
    Recording,
    interim_render,
    interim_windows_render,
    kept_duration,
    lift_ranges_of,
)
from track.day_legs import ADDED, DETECTED, LiftSpan, Piece, day_legs, place_m
from track.lifts import missed_rides
from track.render import build_track_render, is_current
from track.stretches import clean_breaks, offsets
from track.terrain_heights import (
    climb_totals,
    has_terrain_heights,
    terrain_points,
    terrain_stretches,
)
from track.timing import strip_time
from track.trim import (
    TrimError,
    cut_metre_windows,
    cut_windows,
    line_length_m,
    rebase_windows,
)

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# The two ends an edit can remove.
SIDES = ("start", "end")

# The shortest stretch an edit may keep, in metres, as the agreed scope sets
# it. Four terrain segments: a route shorter than this has no profile worth
# drawing.
MIN_KEPT_M = 100.0

# How near the original's ends, in metres, a window may stop and still be
# the whole original — and so a Restore rather than an edit of nothing.
_WHOLE_TOLERANCE_M = 1.0

# The shape of ``Route.original``; raised whenever its keys change. 2
# (SNOW-1732): ``kept`` is an ordered list of windows, and ``breaks`` holds
# the gaps the line had when it was snapshotted. A version-1 original's
# ``kept`` is one ``[from_m, to_m]`` pair, and is still read. 3
# (SNOW-1741): ``marks``, the owner's lift and join marks; an original
# without them has none.
ORIGINAL_VERSION = 3

# The three lists of ``original["marks"]`` (SNOW-1741).
MARK_KEYS = ("lifts_added", "lifts_removed", "joins")

# The most marks one original may hold, in all.
MAX_MARKS = 200

# Marks are placed to a tenth of a metre.
_MARK_PRECISION = 1

# How far apart, in metres, a removal and a ride's range may lie and still
# name the same ride: both are ``ride_ranges_m``'s 0.1 m figures.
_SAME_RIDE_M = 0.5

# How much of a detected ride an added lift may overlap, metres: none, to
# the precision a row edge is placed with.
_LIFT_OVERLAP_M = 0.5

# The longest lift kind a mark may carry.
_MAX_KIND_LENGTH = 32


class RouteEditError(ValueError):
    """Raised for an edit that cannot be made: a bad side, cut, window or mark."""


@dataclass(frozen=True)
class EditResult:
    """What an edit or a Restore did.

    Attributes:
        route: The route (or tour, SNOW-1562), as written.
        previous_kept: The window it was before, ``[from_m, to_m]`` in
            metres along the original's points — what Undo sends back as
            ``kept``. A route that kept several windows (SNOW-1732) was
            them all, ``[[from_m, to_m], …]``.
        previous_marks: The marks it carried before (SNOW-1741), which
            Undo sends back beside ``previous_kept``.

    """

    route: Any
    previous_kept: list[Any]
    previous_marks: dict[str, list[Any]]


@dataclass(frozen=True)
class MissedLifts:
    """What ``add_missed_rides`` did (SNOW-1740).

    Attributes:
        route: The route or tour, as written (or as read, when nothing
            was added).
        added: How many rides it added.

    """

    route: Any
    added: int


def empty_marks() -> dict[str, list[Any]]:
    """Return a fresh set of no marks."""
    return {key: [] for key in MARK_KEYS}


def original_marks(original: dict[str, Any] | None) -> dict[str, list[Any]]:
    """Return an original's marks, whichever version wrote it (SNOW-1741).

    Args:
        original: A ``Route.original``, or None for a route never edited.

    Returns:
        The three lists; empty for no original, or one from before
        version 3.

    """
    marks = (original or {}).get("marks")
    if not isinstance(marks, dict):
        return empty_marks()
    return {key: list(marks.get(key) or []) for key in MARK_KEYS}


def _iso(value: datetime | None) -> str | None:
    """Return a datetime as ISO 8601 for the JSON snapshot, or None."""
    return value.isoformat() if value is not None else None


def _from_iso(value: str | None) -> datetime | None:
    """Return a snapshot's ISO 8601 string as a tz-aware datetime, or None."""
    return datetime.fromisoformat(value) if value else None


def _bounds(points: list[list[Any]]) -> list[float]:
    """Return the GeoJSON bbox of a point list: ``[w, s, e, n]``.

    Args:
        points: ``[lon, lat, …]`` entries.

    Returns:
        ``[min_lon, min_lat, max_lon, max_lat]``.

    """
    longitudes = [float(point[0]) for point in points]
    latitudes = [float(point[1]) for point in points]
    return [min(longitudes), min(latitudes), max(longitudes), max(latitudes)]


def snapshot(route: Recording) -> dict[str, Any]:
    """Return the ``Route.original`` a first edit writes for ``route``.

    Every field an edit rewrites, as it is now, plus the length of the
    stored line (the scale every window is in) and ``kept``, the whole of
    it as one window. The terrain record is kept too, so a Restore draws
    the original's terrain at once rather than walking it again. A line
    that has gaps already (a copy of a kept line, SNOW-1732) keeps them in
    ``breaks``, and its length is in kept metres, a gap adding none.

    Args:
        route: The route, not yet edited.

    Returns:
        The snapshot.

    """
    breaks = clean_breaks(getattr(route, "breaks", None), len(route.points))
    length_m = line_length_m(route.points, breaks)
    return {
        "v": ORIGINAL_VERSION,
        "points": route.points,
        "breaks": breaks,
        "length_m": length_m,
        "distance_m": route.distance_m,
        "ascent_m": route.ascent_m,
        "descent_m": route.descent_m,
        "started_at": _iso(route.started_at),
        "finished_at": _iso(route.finished_at),
        "point_count": route.point_count,
        "source_point_count": route.source_point_count,
        "bounds": route.bounds,
        "crossed_regions": route.crossed_regions,
        "slope_samples": route.slope_samples,
        # SNOW-751: the pauses and gaps, so a Restore puts them back.
        "timing": route.timing,
        "kept": [[0.0, length_m]],
    }


def original_windows(original: dict[str, Any]) -> list[list[float]]:
    """Return an original's kept windows, whichever version wrote it.

    Args:
        original: A ``Route.original``.

    Returns:
        ``[[from_m, to_m], …]``: version 2's list as it is, or version 1's
        single pair as a list of one.

    """
    kept = original["kept"]
    if kept and isinstance(kept[0], int | float) and not isinstance(kept[0], bool):
        return [[float(kept[0]), float(kept[1])]]
    return [[float(window[0]), float(window[1])] for window in kept]


def kept_windows(route: Recording) -> list[list[float]]:
    """Return the stretches of its original a route now is, in metres.

    Args:
        route: Any route.

    Returns:
        ``original_windows`` for an edited route; the whole stored line,
        ``[[0, length]]``, for one never edited.

    """
    if route.original is not None:
        return original_windows(route.original)
    breaks = clean_breaks(getattr(route, "breaks", None), len(route.points))
    return [[0.0, line_length_m(route.points, breaks)]]


def kept_window(route: Recording) -> list[float]:
    """Return the outer span of what a route keeps of its original, in metres.

    Args:
        route: Any route.

    Returns:
        ``[from_m, to_m]``: the first window's start and the last's end.

    """
    windows = kept_windows(route)
    return [windows[0][0], windows[-1][1]]


def undo_value(windows: list[list[float]]) -> list[Any]:
    """Return the ``kept`` value Undo sends back for a set of windows.

    One window is the ``[from_m, to_m]`` pair the edit endpoints have
    always answered; several are the list (SNOW-1732).

    Args:
        windows: The windows.

    Returns:
        The pair, or the list.

    """
    return list(windows[0]) if len(windows) == 1 else [list(w) for w in windows]


def is_trimmed(route: Recording) -> bool:
    """Return whether a route is now less than its original.

    An edited route restored to the whole line keeps its ``original``
    but is not trimmed.

    Args:
        route: Any route.

    Returns:
        True when ``original`` is set and ``kept`` is not the whole of it:
        a window stops short of either end by more than a metre, or there
        is more than one.

    """
    original = route.original
    if original is None:
        return False
    return not _is_whole(kept_windows(route), float(original["length_m"]))


def _finite(value: Any) -> float:
    """Return ``value`` as a finite float, or raise ``RouteEditError``.

    Args:
        value: A number from a request body.

    Returns:
        The float.

    Raises:
        RouteEditError: For anything that is not a finite number.

    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise RouteEditError("not a number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        # An int too large for a float (10**400) cannot be one.
        finite = False
    if not finite:
        raise RouteEditError("not a finite number")
    return float(value)


def _checked_windows(kept: Any, length_m: float) -> list[list[float]]:
    """Return the windows a request's ``kept`` names, checked.

    Args:
        kept: ``[from_m, to_m]``, or ``[[from_m, to_m], …]`` (SNOW-1732).
        length_m: The original's length.

    Returns:
        The windows, each clamped to the original.

    Raises:
        RouteEditError: For a value that is neither shape, a window off
            the original, an empty one, or windows that overlap or run
            backwards.

    """
    if not isinstance(kept, list | tuple) or not kept:
        raise RouteEditError("kept is not a [from_m, to_m] pair")
    pairs = (
        list(kept) if all(isinstance(item, list | tuple) for item in kept) else [kept]
    )
    windows: list[list[float]] = []
    for pair in pairs:
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            raise RouteEditError("kept is not a [from_m, to_m] pair")
        from_m, to_m = _finite(pair[0]), _finite(pair[1])
        if from_m < -_WHOLE_TOLERANCE_M or to_m > length_m + _WHOLE_TOLERANCE_M:
            raise RouteEditError("kept runs off the original")
        window = [max(from_m, 0.0), min(to_m, length_m)]
        if window[1] - window[0] < _WHOLE_TOLERANCE_M:
            raise RouteEditError("a kept window is empty")
        if windows and window[0] < windows[-1][1]:
            raise RouteEditError("the kept windows overlap or run backwards")
        windows.append(window)
    return windows


def _slice_windows(
    windows: list[list[float]], from_m: float, to_m: float
) -> list[list[float]]:
    """Return the part of a set of windows between two kept-line distances.

    Args:
        windows: Windows along the original, in order.
        from_m: Where the part starts, metres along the KEPT line (the
            route as it is now, a gap adding none).
        to_m: Where it ends.

    Returns:
        The windows that part covers, in metres along the original.

    """
    sliced: list[list[float]] = []
    reached = 0.0
    for start, end in windows:
        length = end - start
        low, high = max(from_m - reached, 0.0), min(to_m - reached, length)
        if high > low:
            sliced.append([start + low, start + high])
        reached += length
    return sliced


def requested_window(
    route: Recording,
    original: dict[str, Any],
    *,
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
) -> list[list[float]]:
    """Return the windows an edit asks for, in metres along the original.

    Args:
        route: The route as it is now.
        original: Its original (or the snapshot a first edit will write).
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the route as it is now —
            along the kept line, a gap adding none (SNOW-1732).
        kept: ``[from_m, to_m]`` along the original, or an ordered list of
            such windows, instead of the two.

    Returns:
        ``[[from_m, to_m], …]``; one window for the side-and-cut form and
        for a pair.

    Raises:
        RouteEditError: For a request that names neither or both forms, a
            side that is not one, a cut off the route, or a cut that keeps
            less than ``MIN_KEPT_M`` in all. A ``kept`` list is not held to
            ``MIN_KEPT_M`` (SNOW-1732): Edit recording may keep one short leg,
            and Undo sends back what was kept before.

    """
    length_m = float(original["length_m"])
    if kept is not None:
        if side is not None or cut_m is not None:
            raise RouteEditError("send a side and a cut, or a kept window, not both")
        windows = _checked_windows(kept, length_m)
    else:
        if side not in SIDES:
            raise RouteEditError("side is not start or end")
        cut = _finite(cut_m)
        current = kept_windows(route)
        kept_m = sum(end - start for start, end in current)
        if not 0 < cut < kept_m:
            raise RouteEditError("the cut is not on the route")
        windows = (
            _slice_windows(current, cut, kept_m)
            if side == "start"
            else _slice_windows(current, 0.0, cut)
        )
        if sum(end - start for start, end in windows) < MIN_KEPT_M:
            raise RouteEditError("the edit keeps too little of the route")
    return windows


def _is_whole(windows: list[list[float]], length_m: float) -> bool:
    """Return whether a set of windows is the whole original, to a metre."""
    return (
        len(windows) == 1
        and windows[0][0] <= _WHOLE_TOLERANCE_M
        and windows[0][1] >= length_m - _WHOLE_TOLERANCE_M
    )


def _interim(
    route: Recording,
    original: dict[str, Any],
    windows: list[list[float]],
    lifts: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the drawing a cut shows until its terrain walk lands.

    The pre-edit TERRAIN geometry cut to the new windows
    (``track_render.interim_render``): the route's own render when it was
    drawn from terrain and still covers a single window (a second cut
    inside the first), else the original's terrain, else None, and the
    caller draws the kept points as they are. Several windows, or an
    original with gaps of its own (SNOW-1732), are cut from the original's
    terrain stretch by stretch.

    Args:
        route: The route as it is now.
        original: Its original.
        windows: The new windows, metres along the original.
        lifts: The kept line's lift rides (SNOW-994), metres along it.

    Returns:
        A ``track_render`` record, or None when no terrain covers it.

    """
    current = kept_windows(route)
    original_breaks = clean_breaks(original.get("breaks"), len(original["points"]))
    if (
        len(windows) == 1
        and len(current) == 1
        and not original_breaks
        and is_current(route.track_render)
        and has_terrain_heights(route.slope_samples)
        and current[0][0] <= windows[0][0]
        and windows[0][1] <= current[0][1]
    ):
        geometry = route.track_render["geometry"]
        offset_m, reference_m = current[0][0], line_length_m(route.points)
        geometry_breaks: list[int] = []
    elif has_terrain_heights(original.get("slope_samples")):
        parts = (
            terrain_stretches(
                original["points"], original["slope_samples"], original_breaks
            )
            if original_breaks
            else [terrain_points(original["points"], original["slope_samples"])]
        )
        geometry = [vertex for part in parts for vertex in part]
        geometry_breaks = offsets([len(part) for part in parts])[1:]
        offset_m, reference_m = 0.0, float(original["length_m"])
    else:
        return None
    # The terrain geometry's boundary points are rounded to six decimals,
    # so it measures a hair longer than the stored line it lies on: the
    # window is placed by share of each, so the ends meet.
    measured = line_length_m(geometry, geometry_breaks)
    scale = measured / reference_m if reference_m > 0 else 1.0
    scaled = [
        [(start - offset_m) * scale, (end - offset_m) * scale] for start, end in windows
    ]
    if len(scaled) == 1 and not geometry_breaks:
        return interim_render(geometry, scaled[0][0], scaled[0][1], lifts=lifts)
    return interim_windows_render(geometry, scaled, lifts=lifts, breaks=geometry_breaks)


def _cut_copied_timing(
    points: list[list[Any]],
    timing: dict[str, Any] | None,
    windows: list[list[float]],
    breaks: list[int] | None = None,
) -> dict[str, Any] | None:
    """Return an untimed copy's ``timing`` cut to ``windows`` (SNOW-1736).

    A copy of a recorded day holds its lift rides in metres along its
    points (``track_render.copied_timing``), not by time, so the cut moves
    them by distance (``track.trim.cut_metre_windows``).

    Args:
        points: The original's stored points, time-free.
        timing: The original's timing record, or None.
        windows: The kept windows, metres along the original.
        breaks: The original's own gaps, or None.

    Returns:
        ``{"lift_ranges": [...]}`` with the rides left, or None when the
        original carried none or the windows keep none of them.

    """
    ranges = cut_metre_windows(lift_ranges_of(points, timing, breaks), windows)
    return {COPIED_LIFTS_KEY: ranges} if ranges else None


def _position(value: Any, length_m: float) -> float:
    """Return a mark's position, checked to lie on the line, to 0.1 m.

    Args:
        value: A number from a request body.
        length_m: The original's length.

    Returns:
        The position, clamped to the line.

    Raises:
        RouteEditError: For anything not a finite number on the line.

    """
    at = _finite(value)
    if at < -_WHOLE_TOLERANCE_M or at > length_m + _WHOLE_TOLERANCE_M:
        raise RouteEditError("a mark lies off the line")
    return round(min(max(at, 0.0), length_m), _MARK_PRECISION)


def _ranges(
    entries: Any,
    length_m: float,
    *,
    with_kind: bool,
    stored: list[list[Any]] | None = None,
) -> list[list[Any]]:
    """Return one list of ranged marks, checked.

    A kind is taken from the client only when it is one a lift is named
    (``lift_kinds.KINDS``) or the kind already stored for the same range;
    any other name is stored as null, so the lift is named from the map.

    Args:
        entries: ``[[from_m, to_m], …]``, or with a kind third.
        length_m: The original's length.
        with_kind: Whether each entry carries a lift kind (or null).
        stored: The added lifts the original holds now, whose kinds a
            client may send back.

    Returns:
        The entries, positions rounded and clamped.

    Raises:
        RouteEditError: For a malformed entry, one shorter than a metre,
            or a list out of order or overlapping.

    """
    if not isinstance(entries, list | tuple):
        raise RouteEditError("a mark list is not a list")
    checked: list[list[Any]] = []
    for entry in entries:
        if not isinstance(entry, list | tuple) or len(entry) not in (2, 3):
            raise RouteEditError("a mark is not a [from_m, to_m] range")
        from_m, to_m = _position(entry[0], length_m), _position(entry[1], length_m)
        if to_m - from_m < _WHOLE_TOLERANCE_M:
            raise RouteEditError("a marked range is shorter than a metre")
        if checked and from_m < checked[-1][1]:
            raise RouteEditError("the marks overlap or run backwards")
        if with_kind:
            kind = entry[2] if len(entry) == 3 else None
            checked.append([from_m, to_m, _checked_kind(kind, from_m, to_m, stored)])
        else:
            checked.append([from_m, to_m])
    return checked


# The kinds a lift is named, as the map's tiles name them.
_KNOWN_KINDS = frozenset(KINDS.values())


def _checked_kind(
    kind: Any, from_m: float, to_m: float, stored: list[list[Any]] | None
) -> str | None:
    """Return the lift kind a client sent for a range, if it may be stored.

    Args:
        kind: The kind the client sent, or None.
        from_m: The range's start, checked.
        to_m: Its end, checked.
        stored: The added lifts the original holds now, or None.

    Returns:
        The kind when it is a known one or the kind stored for the same
        range; None otherwise.

    Raises:
        RouteEditError: For a kind that is not a short name.

    """
    if kind is None:
        return None
    if not isinstance(kind, str) or not 0 < len(kind) <= _MAX_KIND_LENGTH:
        raise RouteEditError("a lift kind is not a name")
    if kind in _KNOWN_KINDS:
        return kind
    for entry in stored or []:
        if (
            isinstance(entry, list | tuple)
            and len(entry) == 3
            and entry[2] == kind
            and abs(float(entry[0]) - from_m) <= _SAME_RIDE_M
            and abs(float(entry[1]) - to_m) <= _SAME_RIDE_M
        ):
            return kind
    return None


def _same_ride(entry: list[Any], ride: dict[str, Any]) -> bool:
    """Return whether a removal names a ride: its range, to half a metre."""
    return (
        abs(float(entry[0]) - float(ride["from_m"])) <= _SAME_RIDE_M
        and abs(float(entry[1]) - float(ride["to_m"])) <= _SAME_RIDE_M
    )


def detected_rides(original: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the rides stored with an original, each with its own entry.

    A recording's rides are placed one at a time
    (``track_render.lift_ranges_of``), so a ride that places to nothing
    is left out and the others keep their entry; an untimed copy's are its
    stored ranges (SNOW-1736).

    Args:
        original: A ``Route.original``.

    Returns:
        ``[{"from_m", "to_m", "kind", "entry"}, …]`` in order, ``entry``
        the timing record's own ride, or None for a copy's range.

    """
    points = original["points"]
    breaks = clean_breaks(original.get("breaks"), len(points))
    timing = original.get("timing")
    if not isinstance(timing, dict):
        return []
    rides: list[dict[str, Any]] = []
    for ride in timing.get("lifts") or []:
        for placed in lift_ranges_of(points, {"lifts": [ride]}, breaks):
            rides.append({**placed, "entry": ride})
    if rides or timing.get("lifts"):
        return rides
    return [
        {**placed, "entry": None} for placed in lift_ranges_of(points, timing, breaks)
    ]


def _joins(values: Any, length_m: float) -> list[float]:
    """Return a request's joins, checked: on the line and strictly in order.

    Args:
        values: ``[at_m, …]``.
        length_m: The original's length.

    Returns:
        The positions, rounded to 0.1 m.

    Raises:
        RouteEditError: For a position off the line or out of order.

    """
    joins: list[float] = []
    for value in values:
        at = _position(value, length_m)
        if joins and at <= joins[-1]:
            raise RouteEditError("the joins overlap or run backwards")
        joins.append(at)
    return joins


def _check_added(
    added: list[list[Any]], removed: list[list[Any]], original: dict[str, Any]
) -> None:
    """Refuse an added lift that lies over a detected ride still in force.

    Args:
        added: The checked ``lifts_added``.
        removed: The checked ``lifts_removed``.
        original: The original whose rides are read.

    Raises:
        RouteEditError: When one does.

    """
    if not added:
        return
    in_force = [
        ride
        for ride in detected_rides(original)
        if not any(_same_ride(entry, ride) for entry in removed)
    ]
    for start, end, _kind in added:
        for ride in in_force:
            overlap = min(end, float(ride["to_m"])) - max(start, float(ride["from_m"]))
            if overlap > _LIFT_OVERLAP_M:
                raise RouteEditError("an added lift lies over a detected one")


def clean_marks(marks: Any, original: dict[str, Any]) -> dict[str, list[Any]]:
    """Return the marks a request names, checked against the contract.

    Args:
        marks: ``{"lifts_added", "lifts_removed", "joins"}``; a list left
            out is empty, and None is no marks.
        original: The original they are marks on.

    Returns:
        The three lists, positions rounded to 0.1 m and clamped to the
        line.

    Raises:
        RouteEditError: For an unknown key, a list that is not sorted or
            overlaps, a position off the line, an added lift over a
            detected ride still in force, or more than ``MAX_MARKS``.

    """
    if marks is None:
        return empty_marks()
    if not isinstance(marks, dict) or set(marks) - set(MARK_KEYS):
        raise RouteEditError("marks are not lifts_added, lifts_removed and joins")
    length_m = float(original["length_m"])
    raw = {key: marks.get(key) or [] for key in MARK_KEYS}
    if any(not isinstance(value, list | tuple) for value in raw.values()):
        raise RouteEditError("a mark list is not a list")
    if sum(len(value) for value in raw.values()) > MAX_MARKS:
        raise RouteEditError("too many marks")
    added = _ranges(
        raw["lifts_added"],
        length_m,
        with_kind=True,
        stored=original_marks(original)["lifts_added"],
    )
    removed = _ranges(raw["lifts_removed"], length_m, with_kind=False)
    joins = _joins(raw["joins"], length_m)
    _check_added(added, removed, original)
    return {"lifts_added": added, "lifts_removed": removed, "joins": joins}


def _added_ride(
    points: list[list[Any]], breaks: list[int], mark: list[Any]
) -> list[Any] | None:
    """Return the timed ride an added lift is, anchored at its two ends.

    Args:
        points: The original's timed points.
        breaks: Their gaps.
        mark: ``[from_m, to_m, kind]``.

    Returns:
        ``[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]`` in
        the record's own seconds, or None when an end has no time.

    """
    bottom = place_m(points, breaks, float(mark[0]))
    top = place_m(points, breaks, float(mark[1]))
    if bottom is None or top is None or len(bottom) < 4 or len(top) < 4:
        return None
    t_from, t_to = round(float(bottom[3])), round(float(top[3]))
    if t_to <= t_from:
        return None
    return [t_from, t_to, mark[2], bottom[0], bottom[1], top[0], top[1]]


def apply_marks(
    original: dict[str, Any], marks: dict[str, list[Any]]
) -> tuple[dict[str, Any] | None, dict[str, list[Any]]]:
    """Return the original's timing with its lift marks applied (SNOW-1741).

    A copy: the original's own record is never changed, so the rides
    detection stored stay underneath the owner's marks. A removed ride
    leaves the copy; an added lift joins it, as a timed ride anchored at
    its two ends on a recording with times, or as a range in metres
    (``lift_ranges``) on an untimed line. An added lift still waiting for
    its kind sets ``lifts_checked`` False, so it is named from the map.

    Args:
        original: A ``Route.original``.
        marks: Its marks, already checked (``clean_marks``).

    Returns:
        ``(timing, marks)``: the timing to cut and draw, and the marks as
        they now hold, a removal that names no ride any more dropped.

    """
    timing = original.get("timing")
    points = original["points"]
    breaks = clean_breaks(original.get("breaks"), len(points))
    rides = detected_rides(original)
    removed = [
        entry
        for entry in marks["lifts_removed"]
        if any(_same_ride(entry, ride) for ride in rides)
    ]
    held = {**marks, "lifts_removed": removed}
    added = marks["lifts_added"]
    if not removed and not added:
        return timing, held
    gone = [ride for ride in rides if any(_same_ride(e, ride) for e in removed)]
    waiting = any(mark[2] is None for mark in added)
    if _from_iso(original.get("started_at")) is not None:
        record: dict[str, Any] = dict(timing or {})
        gone_entries = [ride["entry"] for ride in gone]
        lifts = [ride for ride in record.get("lifts") or [] if ride not in gone_entries]
        for mark in added:
            ride = _added_ride(points, breaks, mark)
            if ride is not None:
                lifts.append(ride)
        record["lifts"] = sorted(lifts, key=lambda ride: float(ride[0]))
        if waiting:
            record["lifts_checked"] = False
        return record, held
    ranges = [
        {key: ride[key] for key in ("from_m", "to_m", "kind", "duration_s")}
        for ride in rides
        if ride not in gone
    ]
    ranges.extend(
        {"from_m": mark[0], "to_m": mark[1], "kind": mark[2], "duration_s": None}
        for mark in added
    )
    record = {
        **(timing if isinstance(timing, dict) else {}),
        COPIED_LIFTS_KEY: sorted(ranges, key=lambda ride: float(ride["from_m"])),
    }
    if waiting:
        record["lifts_checked"] = False
    return record, held


def _regions(line: list[list[Any]], breaks: list[int]) -> list[str]:
    """Return the regions a kept line crosses, stretch by stretch (SNOW-1732).

    No stretch is joined to the next, so a region only the gap passes
    through is not crossed. First-entered order, de-duplicated.

    Args:
        line: The kept points, time-free.
        breaks: Their gaps.

    Returns:
        ``MicroRegion.region_id`` values.

    """
    return resolve_track_regions(line, breaks)


def _cut_fields(
    route: Recording,
    original: dict[str, Any],
    windows: list[list[float]],
    marks: dict[str, list[Any]] | None = None,
) -> dict[str, Any]:
    """Return the field values a cut to ``windows`` writes.

    One window is the cut SNOW-1536 made. Several (SNOW-1732) are one line
    with a gap between each (``breaks``): every figure is worked stretch
    by stretch, so no length, climb, time or region comes from a gap. The
    marks (SNOW-1741) are applied to the original's timing first
    (``apply_marks``), so a marked lift is cut and drawn as a lift.

    Args:
        route: The route as it is now.
        original: Its original.
        windows: The windows, metres along the original.
        marks: The marks to apply; the original's own when None.

    Returns:
        Field name to value, ``original`` included.

    """
    marked_timing, held = apply_marks(
        original, marks if marks is not None else original_marks(original)
    )
    original_breaks = clean_breaks(original.get("breaks"), len(original["points"]))
    cut = cut_windows(original["points"], windows, original_breaks)
    points, breaks = cut.points, cut.breaks
    # Everything but the stored points reads the line time-free (SNOW-751).
    line = strip_time(points)
    kept_m = sum(end - start for start, end in windows)
    share = kept_m / float(original["length_m"])
    started_at = _from_iso(original["started_at"])
    timing: dict[str, Any] | None = None
    if started_at is not None and cut.spans:
        # t = 0 is started_at (docs/decisions/a-stored-point-carries-its-
        # time.md): the kept points are re-based to the first kept one, so
        # the start moves on by its original time, and the timing record
        # is cut and re-based to the same windows.
        finished_at: datetime | None = started_at + timedelta(seconds=cut.spans[-1][1])
        started_at += timedelta(seconds=cut.spans[0][0])
        timing = rebase_windows(marked_timing, cut.spans)
    else:
        started_at, finished_at = None, None
        # SNOW-1736: an untimed copy of a recorded day keeps its rides in
        # metres along its points; they are cut to the same windows.
        timing = _cut_copied_timing(
            original["points"], marked_timing, windows, original_breaks
        )
        # An added lift still waiting for its kind stays queued for naming.
        if (
            timing
            and isinstance(marked_timing, dict)
            and marked_timing.get("lifts_checked") is False
        ):
            timing = {**timing, "lifts_checked": False}
    # SNOW-994: the kept rides, in metres along the kept points, so the
    # climb summed again leaves them out as the upload's did.
    lifts = lift_ranges_of(points, timing, breaks)
    if original["ascent_m"] is None and original["descent_m"] is None:
        ascent_m, descent_m = None, None
    else:
        ascent_m, descent_m = climb_totals(line, lifts, breaks)
    render = _interim(route, original, windows, lifts) or build_track_render(
        line, None, ascent_m=ascent_m, descent_m=descent_m, lifts=lifts, breaks=breaks
    )
    return {
        "points": points,
        "breaks": breaks,
        "point_count": len(points),
        "source_point_count": None,
        "bounds": _bounds(points),
        "distance_m": float(original["distance_m"]) * share,
        "ascent_m": ascent_m,
        "descent_m": descent_m,
        "started_at": started_at,
        "finished_at": finished_at,
        "timing": timing,
        "crossed_regions": _regions(line, breaks),
        "slope_samples": None,
        "track_render": render,
        "original": {
            **original,
            "v": ORIGINAL_VERSION,
            "kept": windows,
            "marks": held,
        },
    }


def _marked_fields(
    original: dict[str, Any], marks: dict[str, list[Any]]
) -> dict[str, Any]:
    """Return the field values the whole line with new marks writes (SNOW-1741).

    The original's own points and fields, as a Restore writes them, with
    the marks applied to its timing: the climb and the drop are summed
    again with the marked lifts left out, and the render drawn again on
    the original's terrain record, which still fits the unchanged line.

    Args:
        original: The route's original (or the snapshot a first save
            writes).
        marks: The marks, already checked.

    Returns:
        Field name to value, ``original`` included with ``kept`` the whole
        line and its marks.

    """
    fields = _restored_fields(original)
    timing, held = apply_marks(original, marks)
    breaks = fields["breaks"]
    line = strip_time(original["points"])
    lifts = lift_ranges_of(original["points"], timing, breaks)
    if original["ascent_m"] is None and original["descent_m"] is None:
        ascent_m, descent_m = None, None
    else:
        ascent_m, descent_m = climb_totals(line, lifts, breaks)
    return {
        **fields,
        "ascent_m": ascent_m,
        "descent_m": descent_m,
        "timing": timing,
        "track_render": build_track_render(
            line,
            original["slope_samples"],
            ascent_m=ascent_m,
            descent_m=descent_m,
            lifts=lifts,
            breaks=breaks,
        ),
        "original": {**fields["original"], "marks": held},
    }


def _restored_fields(original: dict[str, Any]) -> dict[str, Any]:
    """Return the field values a Restore writes: the original's own.

    Args:
        original: The route's original.

    Returns:
        Field name to value, ``original`` kept with ``kept`` set to the
        whole line as one window and its marks cleared (SNOW-1741).

    """
    breaks = clean_breaks(original.get("breaks"), len(original["points"]))
    return {
        "points": original["points"],
        "breaks": breaks,
        "point_count": original["point_count"],
        "source_point_count": original.get("source_point_count"),
        "bounds": original["bounds"],
        "distance_m": original["distance_m"],
        "ascent_m": original["ascent_m"],
        "descent_m": original["descent_m"],
        "started_at": _from_iso(original["started_at"]),
        "finished_at": _from_iso(original["finished_at"]),
        "timing": original.get("timing"),
        "crossed_regions": original["crossed_regions"],
        "slope_samples": original["slope_samples"],
        "track_render": build_track_render(
            strip_time(original["points"]),
            original["slope_samples"],
            ascent_m=original["ascent_m"],
            descent_m=original["descent_m"],
            lifts=lift_ranges_of(original["points"], original.get("timing"), breaks),
            breaks=breaks,
        ),
        "original": {
            **original,
            "v": ORIGINAL_VERSION,
            "kept": [[0.0, float(original["length_m"])]],
            "marks": empty_marks(),
        },
    }


# Where a tour's wall-clock day and start are read, as write_tour reads them.
_TOUR_ZONE = ZoneInfo("Europe/Zurich")


def _write(route: models.Model, fields: dict[str, Any]) -> None:
    """Write ``fields`` onto ``route`` and save exactly those columns.

    A Route derives its ``duration`` from the two timestamps; a Trip
    stores one (SNOW-995), so a tour's is written beside them (SNOW-1562).
    A tour's ``date`` and ``start_time`` are its start in Swiss wall-clock
    (docs/decisions/a-tour-is-a-closed-trip.md), so they move with it.
    """
    if not isinstance(route, Route) and "started_at" in fields:
        started, finished = fields["started_at"], fields["finished_at"]
        duration = finished - started if started and finished else None
        if duration is not None and fields.get("breaks"):
            # SNOW-1732: the windows' sum; a gap is not time on the line.
            duration = kept_duration(fields["points"], fields["breaks"]) or duration
        fields = {**fields, "duration": duration}
        if started is not None:
            local_start = started.astimezone(_TOUR_ZONE)
            fields["date"] = local_start.date()
            fields["start_time"] = local_start.time().replace(
                microsecond=0, tzinfo=None
            )
    for name, value in fields.items():
        setattr(route, name, value)
    route.save(update_fields=[*fields, "updated_at"])


def _needs_walk(route: Recording) -> bool:
    """Return whether a written route's terrain must be walked again.

    A ``Route`` restored to a record older than the 40 m figure is walked
    for it (SNOW-1728); a ``Trip`` never carries one.
    """
    samples = route.slope_samples
    if not isinstance(samples, dict) or "heights" not in samples:
        return True
    return (
        isinstance(route, Route)
        and bool(settings.TERRAIN_MSA_TILE_URL)
        and "steepest" not in samples
    )


def edit_recording(
    model: type[models.Model],
    pk: Any,
    *,
    enqueue_walk: Callable[[Any], None],
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
    marks: Any = None,
    enqueue_kinds: Callable[[Any], None] | None = None,
) -> EditResult:
    """Cut one recording — a Route or a tour — to the window an edit asks for.

    The caller has authorised ``pk`` already (SNOW-1562): ``edit_route``
    scopes it to the route's owner, and a tour's edit to its organiser.

    Args:
        model: ``Route`` or ``Trip``.
        pk: The row's primary key.
        enqueue_walk: Queues the kept line's terrain walk, after the
            commit: the model's own sampler.
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the line as it is now.
        kept: ``[from_m, to_m]`` along the original, or an ordered list
            of such windows (SNOW-1732), instead of the two.
        marks: The marks to hold from now on (SNOW-1741,
            ``clean_marks``); None keeps the original's own.
        enqueue_kinds: Queues the naming of a marked lift still waiting
            for its kind, after the commit: the model's own lift task.

    Returns:
        The ``EditResult``. A window that is the whole original with no
        marks restores it, as Restore does: the live fields come back from
        ``original``, which is kept, with ``kept`` set to the whole line.
        The whole line with marks is written from the original with them
        (``_marked_fields``).

    Raises:
        model.DoesNotExist: When there is no such row.
        RouteEditError: When the edit cannot be made, including one that
            changes neither what is kept nor the marks of a route never
            edited, and one that keeps nothing.

    """
    with transaction.atomic():
        route = model._default_manager.select_for_update().get(pk=pk)
        previous = kept_windows(route)  # type: ignore[arg-type]
        previous_marks = original_marks(route.original)  # type: ignore[attr-defined]
        original = route.original or snapshot(route)  # type: ignore[attr-defined, arg-type]
        windows = requested_window(
            route,  # type: ignore[arg-type]
            original,
            side=side,
            cut_m=cut_m,
            kept=kept,
        )
        held = clean_marks(marks, original) if marks is not None else previous_marks
        if held != empty_marks() and not is_recording(route):  # type: ignore[arg-type]
            raise RouteEditError("only a recording holds marks")
        if _is_whole(windows, float(original["length_m"])):
            if held != empty_marks():
                fields = _marked_fields(original, held)
            elif route.original is None:  # type: ignore[attr-defined]
                raise RouteEditError("the edit removes nothing")
            else:
                fields = _restored_fields(original)
        else:
            try:
                fields = _cut_fields(route, original, windows, held)  # type: ignore[arg-type]
            except TrimError as exc:
                raise RouteEditError(str(exc)) from exc
        _write(route, fields)

    logger.info(
        "Recording edited: %s pk=%s kept %d window(s), %.1f-%.1f of %.1f m",
        model.__name__,
        pk,
        len(windows),
        windows[0][0],
        windows[-1][1],
        float(original["length_m"]),
    )
    # After the commit, never inside it — see enqueue_route_slope_sampling.
    if _needs_walk(route):  # type: ignore[arg-type]
        enqueue_walk(route)
    if enqueue_kinds is not None:
        enqueue_kinds(route)
    return EditResult(
        route=route,
        previous_kept=undo_value(previous),
        previous_marks=previous_marks,
    )


def restore_recording(
    model: type[models.Model], pk: Any, *, enqueue_walk: Callable[[Any], None]
) -> EditResult:
    """Put one edited recording back as it was first stored (SNOW-1562).

    ``edit_recording`` with the whole original as the kept window and no
    marks (SNOW-1741), so a Restore keeps ``original``, clears its marks,
    and a second one rewrites the same fields.

    Args:
        model: ``Route`` or ``Trip``.
        pk: The row's primary key, already authorised by the caller.
        enqueue_walk: As ``edit_recording``'s.

    Returns:
        The ``EditResult``; ``previous_kept`` and ``previous_marks`` are
        what Undo returns to.

    Raises:
        model.DoesNotExist: When there is no such row.
        RouteEditError: When it was never edited.

    """
    original = (
        model._default_manager.filter(pk=pk).values_list("original", flat=True).get()
    )
    if original is None:
        raise RouteEditError("the route has not been edited")
    return edit_recording(
        model,
        pk,
        enqueue_walk=enqueue_walk,
        kept=[0.0, float(original["length_m"])],
        marks=empty_marks(),
    )


def _owned_route_pk(user: "User", uuid: UUID) -> int:
    """Return the pk of one of ``user``'s routes, or raise ``DoesNotExist``."""
    pk: int = Route.objects.for_user(user).values_list("pk", flat=True).get(uuid=uuid)
    return pk


def edit_route(
    user: "User",
    uuid: UUID,
    *,
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
    marks: Any = None,
) -> EditResult:
    """Cut one of the user's routes to the window an edit asks for.

    Args:
        user: The route's owner.
        uuid: The route's uuid.
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the route as it is now.
        kept: ``[from_m, to_m]`` along the original, instead of the two.
        marks: The recording's marks (SNOW-1741), or None to keep them.

    Returns:
        The ``EditResult``; see ``edit_recording``.

    Raises:
        Route.DoesNotExist: When the uuid is not this user's route.
        RouteEditError: When the edit cannot be made.

    """
    return edit_recording(
        Route,
        _owned_route_pk(user, uuid),
        enqueue_walk=enqueue_route_slope_sampling,
        side=side,
        cut_m=cut_m,
        kept=kept,
        marks=marks,
        enqueue_kinds=enqueue_lift_kinds,
    )


def restore_route(user: "User", uuid: UUID) -> EditResult:
    """Put one of the user's edited routes back as it was first stored.

    Args:
        user: The route's owner.
        uuid: The route's uuid.

    Returns:
        The ``EditResult``; ``previous_kept`` is the window Undo returns to.

    Raises:
        Route.DoesNotExist: When the uuid is not this user's route.
        RouteEditError: When the route was never edited.

    """
    return restore_recording(
        Route,
        _owned_route_pk(user, uuid),
        enqueue_walk=enqueue_route_slope_sampling,
    )


# ---------------------------------------------------------------------------
# Edit recording (SNOW-1741)
# ---------------------------------------------------------------------------

# Where a leg's start time is read, as a tour's day is.
_LEGS_ZONE = _TOUR_ZONE


def is_recording(route: Recording) -> bool:
    """Return whether a line is a recording, which Edit recording is offered on.

    A Route uploaded as a file; a trip whose line came from a file or a
    Suunto workout (its ``gpx_element`` is set, an untimed upload into a
    trip included). Drawn, SAC and planned lines are not: they keep Edit
    route.

    Args:
        route: A Route or a Trip.

    Returns:
        True for a recording.

    """
    if isinstance(route, Route):
        return bool(route.source == Route.Source.GPX)
    return bool(getattr(route, "gpx_element", ""))


def line_is_recorded(line: Recording) -> bool:
    """Return whether a line carries a recorded time (SNOW-1743).

    A Trip or a Route with ``started_at``: a recorded day, which offers no
    Share line (docs/decisions/only-a-saved-line-is-shared.md). Narrower
    than ``is_recording``, which also counts an untimed upload: that one
    keeps Share line and offers Save as line too. Drawn, SAC and planned
    lines and a saved part of a recording carry no time.

    Args:
        line: A Route or a Trip.

    Returns:
        True for a line with a recorded time.

    """
    return getattr(line, "started_at", None) is not None


# The most stretches one Save as line may send: Edit recording's marks cap.
MAX_STRETCHES = MAX_MARKS


def clean_stretches(stretches: Any, length_m: float) -> list[list[float]]:
    """Return the stretches Save as line sends, checked (SNOW-1743).

    Each is ``[from_m, to_m]`` in metres along the original, the scale of
    ``kept`` and the marks: finite numbers, ascending, not overlapping,
    inside the line and none empty, at most ``MAX_STRETCHES``. An end a
    hair past the line (``_WHOLE_TOLERANCE_M``) is clamped to it.

    Args:
        stretches: The request's ``stretches``.
        length_m: The original's length.

    Returns:
        ``[[from_m, to_m], …]``, each rounded to 0.1 m.

    Raises:
        RouteEditError: For anything else.

    """
    if not isinstance(stretches, list | tuple) or not stretches:
        raise RouteEditError("stretches is not a list of [from_m, to_m] pairs")
    if len(stretches) > MAX_STRETCHES:
        raise RouteEditError("too many stretches")
    cleaned: list[list[float]] = []
    for pair in stretches:
        if not isinstance(pair, list | tuple) or len(pair) != 2:
            raise RouteEditError("a stretch is not a [from_m, to_m] pair")
        from_m, to_m = _finite(pair[0]), _finite(pair[1])
        if from_m < -_WHOLE_TOLERANCE_M or to_m > length_m + _WHOLE_TOLERANCE_M:
            raise RouteEditError("a stretch runs off the original")
        stretch = [
            round(max(from_m, 0.0), _MARK_PRECISION),
            round(min(to_m, length_m), _MARK_PRECISION),
        ]
        if stretch[1] <= stretch[0]:
            raise RouteEditError("a stretch is empty")
        if cleaned and stretch[0] < cleaned[-1][1]:
            raise RouteEditError("the stretches overlap or run backwards")
        cleaned.append(stretch)
    return cleaned


def _clock(started_at: datetime | None, t: int | None) -> str | None:
    """Return a leg's start as Swiss wall-clock ``HH:MM``, or None untimed."""
    if started_at is None or t is None:
        return None
    return (started_at + timedelta(seconds=t)).astimezone(_LEGS_ZONE).strftime("%H:%M")


def _piece_answer(
    piece: Piece, started_at: datetime | None, scale: float
) -> dict[str, Any]:
    """Return one piece as the panel reads it.

    Args:
        piece: A ``track.day_legs.Piece``.
        started_at: The original's start, or None untimed.
        scale: The original's distance per metre of its stored line.

    Returns:
        ``{"kind", "from_m", "to_m", "distance_m", "ascent_m",
        "descent_m", "vertical_m", "start", "duration_s", "kept", "line",
        "lift", "under"}``; ``lift`` is ``{"source", "from_m", "to_m",
        "kind"}`` on a lift, and ``under`` its climbs and descents.

    """
    duration = (
        piece.t_to - piece.t_from
        if piece.t_from is not None and piece.t_to is not None
        else None
    )
    return {
        "kind": piece.kind,
        "from_m": piece.from_m,
        "to_m": piece.to_m,
        "distance_m": round((piece.to_m - piece.from_m) * scale, 1),
        "ascent_m": round(piece.ascent_m, 1),
        "descent_m": round(piece.descent_m, 1),
        "vertical_m": round(piece.vertical_m, 1),
        "start": _clock(started_at, piece.t_from),
        "duration_s": duration,
        "kept": piece.kept,
        "line": piece.line,
        "lift": (
            {
                "source": piece.lift.source,
                "from_m": piece.lift.from_m,
                "to_m": piece.lift.to_m,
                "kind": piece.lift.kind,
            }
            if piece.lift is not None
            else None
        ),
        "under": [_piece_answer(under, started_at, scale) for under in piece.under],
    }


def recording_legs(route: Recording) -> dict[str, Any]:
    """Return what Edit recording lists for one recording.

    Every piece of the ORIGINAL (``track.day_legs.day_legs``), on its
    terrain heights where the walk has landed, split at every lift in
    force (detected rides not turned back into runs, and marked ones),
    every kept window's ends and every removed ride's ends. A piece is
    ``kept`` when the windows kept now hold it, so the panel reopens on
    the current state.

    Args:
        route: A Route or a Trip that ``is_recording``.

    Returns:
        ``{"ready", "timed", "edited", "length_m", "kept", "marks",
        "pieces"}``: ``kept`` the windows kept now, ``marks`` the marks
        that hold (``apply_marks``), ``pieces`` ``_piece_answer``'s, in
        order along the day.

    """
    original = route.original or snapshot(route)
    points = original["points"]
    breaks = clean_breaks(original.get("breaks"), len(points))
    started_at = _from_iso(original.get("started_at"))
    _, held = apply_marks(original, original_marks(route.original))
    rides = detected_rides(original)
    lifts = [
        LiftSpan(float(ride["from_m"]), float(ride["to_m"]), DETECTED, ride["kind"])
        for ride in rides
        if not any(_same_ride(entry, ride) for entry in held["lifts_removed"])
    ]
    lifts.extend(
        LiftSpan(float(mark[0]), float(mark[1]), ADDED, mark[2])
        for mark in held["lifts_added"]
    )
    windows = kept_windows(route)
    found = day_legs(
        points,
        original.get("slope_samples"),
        breaks,
        sorted(lifts, key=lambda lift: lift.from_m),
        windows,
        [float(end) for entry in held["lifts_removed"] for end in entry],
    )
    length_m = float(original["length_m"]) or 1.0
    # The figures a leg shows: the original's distance by share.
    scale = float(original.get("distance_m") or length_m) / length_m
    return {
        "ready": found.ready,
        "timed": started_at is not None,
        "edited": route.original is not None,
        "length_m": float(original["length_m"]),
        "kept": windows,
        "marks": held,
        "pieces": [_piece_answer(piece, started_at, scale) for piece in found.pieces],
    }


def owned_route_legs(user: "User", uuid: UUID) -> dict[str, Any]:
    """Return the legs of one of the user's recorded routes.

    Args:
        user: The route's owner.
        uuid: The route's uuid.

    Returns:
        ``recording_legs``'s answer.

    Raises:
        Route.DoesNotExist: When the uuid is not this user's uploaded route.

    """
    route = Route.objects.for_user(user).get(uuid=uuid, source=Route.Source.GPX)
    return recording_legs(route)


# ---------------------------------------------------------------------------
# Rides missed in a signal gap (SNOW-1740)
# ---------------------------------------------------------------------------


def _line_source(route: Recording) -> dict[str, Any]:
    """Return the line a missed ride is looked for on: the original's, or the live one.

    Reads only ``original``, or ``points``, ``breaks``, ``timing`` and
    ``started_at`` for a route never edited, so a command's ``.only()``
    row answers it without a query per row.

    Args:
        route: A Route or a Trip.

    Returns:
        ``{"points", "breaks", "timing", "started_at"}``, ``started_at``
        as ISO 8601 or None.

    """
    original = route.original
    if original is not None:
        return {
            "points": original["points"],
            "breaks": original.get("breaks"),
            "timing": original.get("timing"),
            "started_at": original.get("started_at"),
        }
    return {
        "points": route.points,
        "breaks": getattr(route, "breaks", None),
        "timing": route.timing,
        "started_at": _iso(route.started_at),
    }


def missed_lifts(route: Recording) -> list[dict[str, Any]]:
    """Return the rides a saved recording missed in a signal gap: read-only.

    ``track.lifts.missed_rides`` over the original's points (the live
    ones for a route never edited), with every ride already stored,
    removed ones included, and every lift the owner marked as taken.

    Args:
        route: A Route or a Trip.

    Returns:
        ``missed_rides``' answer; empty for an untimed line or one with no
        timing record.

    """
    source = _line_source(route)
    timing = source["timing"]
    points = source["points"]
    if source["started_at"] is None or not isinstance(timing, dict) or not points:
        return []
    breaks = clean_breaks(source["breaks"], len(points))
    marks = original_marks(route.original)
    taken = [
        [float(ride["from_m"]), float(ride["to_m"])] for ride in detected_rides(source)
    ] + [[float(mark[0]), float(mark[1])] for mark in marks["lifts_added"]]
    return missed_rides(
        points, breaks, timing.get("gaps"), taken, overlap_m=_LIFT_OVERLAP_M
    )


def _with_rides(source: dict[str, Any], rides: list[list[Any]]) -> dict[str, Any]:
    """Return an original (or a snapshot) with rides added to its timing.

    The rides already there are kept as they are; the new ones join them
    in time order, unnamed, and the record waits for a kind. The climb and
    the drop are summed again over the stored line with every ride left
    out, as an edit sums them.

    Args:
        source: A ``Route.original``, or a snapshot of a route never edited.
        rides: ``[t_from, t_to, None, lon_from, lat_from, lon_to, lat_to]``.

    Returns:
        A new dict.

    """
    timing = dict(source["timing"])
    timing["lifts"] = sorted(
        [*(timing.get("lifts") or []), *rides], key=lambda ride: float(ride[0])
    )
    timing["lifts_checked"] = False
    updated = {**source, "timing": timing}
    if source["ascent_m"] is not None or source["descent_m"] is not None:
        points = source["points"]
        breaks = clean_breaks(source.get("breaks"), len(points))
        lifts = lift_ranges_of(points, timing, breaks)
        updated["ascent_m"], updated["descent_m"] = climb_totals(
            strip_time(points), lifts, breaks
        )
    return updated


def _in_kept_line(found: list[dict[str, Any]], windows: list[list[float]]) -> bool:
    """Return whether any found ride lies in a kept window, past the overlap."""
    return any(
        min(entry["to_m"], end) - max(entry["from_m"], start) > _LIFT_OVERLAP_M
        for entry in found
        for start, end in windows
    )


def _missed_fields(route: Recording, found: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the field values adding ``found`` to a recording writes.

    Args:
        route: The row, locked.
        found: ``missed_lifts``' answer, not empty.

    Returns:
        Field name to value: the live timing, climb, drop and render for a
        route never edited; for an edited one, ``original`` alone, or every
        field an edit writes when a ride lies in the kept line.

    Raises:
        RouteEditError: When the kept windows no longer cut.

    """
    rides = [[*entry["ride"][:2], None, *entry["ride"][2:]] for entry in found]
    if route.original is None:
        fields = _marked_fields(_with_rides(snapshot(route), rides), empty_marks())
        return {
            name: fields[name]
            for name in ("timing", "ascent_m", "descent_m", "track_render")
        }
    original = _with_rides(route.original, rides)
    windows = original_windows(original)
    if not _in_kept_line(found, windows):
        return {"original": original}
    marks = original_marks(original)
    if _is_whole(windows, float(original["length_m"])):
        return _marked_fields(original, marks)
    try:
        return _cut_fields(route, original, windows, marks)
    except TrimError as exc:
        raise RouteEditError(str(exc)) from exc


def add_missed_rides(
    model: type[models.Model],
    pk: Any,
    *,
    enqueue_walk: Callable[[Any], None],
    enqueue_kinds: Callable[[Any], None],
    on_written: Callable[[Any], object] | None = None,
) -> MissedLifts:
    """Add the rides a saved recording missed in a signal gap (SNOW-1740).

    The row is locked and checked again (``missed_lifts``), so a second
    run, or an edit landing first, adds nothing twice. The terrain walk
    (when a cut dropped the terrain record) and the naming of the new rides are
    queued after the commit.

    Args:
        model: ``Route`` or ``Trip``.
        pk: The row's primary key.
        enqueue_walk: Queues the line's terrain walk: the model's sampler.
        enqueue_kinds: Queues the naming of the new rides: the model's
            lift task.
        on_written: Called with the row inside the same locked transaction,
            after the write, for a record derived from it (a tour's pace),
            so no later writer's newer row can be overwritten with one
            built from this stale copy. None for nothing.

    Returns:
        The ``MissedLifts``; ``added`` is 0 when nothing was missed, or
        the row is not a recording.

    Raises:
        model.DoesNotExist: When there is no such row.
        RouteEditError: When the kept windows no longer cut.

    """
    with transaction.atomic():
        route: Any = model._default_manager.select_for_update().get(pk=pk)
        found = missed_lifts(route) if is_recording(route) else []
        if not found:
            return MissedLifts(route=route, added=0)
        fields = _missed_fields(route, found)
        _write(route, fields)
        if on_written is not None:
            on_written(route)

    logger.info(
        "Missed lifts added: %s pk=%s rides=%s",
        model.__name__,
        pk,
        [entry["ride"][:2] for entry in found],
    )
    # After the commit, never inside it — see enqueue_route_slope_sampling.
    # Only a write that set the terrain record (a cut drops it) may need
    # the walk; one that kept it drew the render on it.
    if "slope_samples" in fields and _needs_walk(route):
        enqueue_walk(route)
    enqueue_kinds(route)
    return MissedLifts(route=route, added=len(found))
