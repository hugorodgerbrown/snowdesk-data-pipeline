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

## Choose runs (SNOW-1732)

``recording_runs`` lists a recording's climbs and descents
(``track.runs.day_runs``) over its ORIGINAL, every one of them whatever
is kept now, each ticked when the kept windows overlap it. Choosing posts
the ticked runs' windows to the same edit endpoints as ``kept``, so a
choice is an edit like any other: Undo sends back what was kept before,
and Restore original puts the whole day back. Only a recording offers it
(``is_recording``): an uploaded file or, on a trip, a Suunto workout.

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
from apps.routes.services.slope_segments import enqueue_route_slope_sampling
from apps.routes.services.track_render import (
    COPIED_LIFTS_KEY,
    Recording,
    interim_render,
    interim_windows_render,
    kept_duration,
    lift_ranges_of,
)
from track.render import build_track_render, is_current
from track.runs import Run, day_runs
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
# ``kept`` is one ``[from_m, to_m]`` pair, and is still read.
ORIGINAL_VERSION = 2


class RouteEditError(ValueError):
    """Raised for an edit that cannot be made: a bad side, cut or window."""


@dataclass(frozen=True)
class EditResult:
    """What an edit or a Restore did.

    Attributes:
        route: The route (or tour, SNOW-1562), as written.
        previous_kept: The window it was before, ``[from_m, to_m]`` in
            metres along the original's points — what Undo sends back as
            ``kept``. A route that kept several windows (SNOW-1732) was
            them all, ``[[from_m, to_m], …]``.

    """

    route: Any
    previous_kept: list[Any]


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
    if not math.isfinite(value):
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
            ``MIN_KEPT_M`` (SNOW-1732): Choose runs may keep one short run,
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
    route: Recording, original: dict[str, Any], windows: list[list[float]]
) -> dict[str, Any]:
    """Return the field values a cut to ``windows`` writes.

    One window is the cut SNOW-1536 made. Several (SNOW-1732) are one line
    with a gap between each (``breaks``): every figure is worked stretch
    by stretch, so no length, climb, time or region comes from a gap.

    Args:
        route: The route as it is now.
        original: Its original.
        windows: The windows, metres along the original.

    Returns:
        Field name to value, ``original`` included.

    """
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
        timing = rebase_windows(original.get("timing"), cut.spans)
    else:
        started_at, finished_at = None, None
        # SNOW-1736: an untimed copy of a recorded day keeps its rides in
        # metres along its points; they are cut to the same windows.
        timing = _cut_copied_timing(
            original["points"], original.get("timing"), windows, original_breaks
        )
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
        "original": {**original, "v": ORIGINAL_VERSION, "kept": windows},
    }


def _restored_fields(original: dict[str, Any]) -> dict[str, Any]:
    """Return the field values a Restore writes: the original's own.

    Args:
        original: The route's original.

    Returns:
        Field name to value, ``original`` kept with ``kept`` set to the
        whole line as one window.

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

    Returns:
        The ``EditResult``. A window that is the whole original restores
        it, as Restore does: the live fields come back from ``original``,
        which is kept, with ``kept`` set to the whole line.

    Raises:
        model.DoesNotExist: When there is no such row.
        RouteEditError: When the edit cannot be made.

    """
    with transaction.atomic():
        route = model._default_manager.select_for_update().get(pk=pk)
        previous = kept_windows(route)  # type: ignore[arg-type]
        original = route.original or snapshot(route)  # type: ignore[attr-defined, arg-type]
        windows = requested_window(
            route,  # type: ignore[arg-type]
            original,
            side=side,
            cut_m=cut_m,
            kept=kept,
        )
        if _is_whole(windows, float(original["length_m"])):
            if route.original is None:  # type: ignore[attr-defined]
                raise RouteEditError("the edit removes nothing")
            fields = _restored_fields(original)
        else:
            try:
                fields = _cut_fields(route, original, windows)  # type: ignore[arg-type]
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
    return EditResult(route=route, previous_kept=undo_value(previous))


def restore_recording(
    model: type[models.Model], pk: Any, *, enqueue_walk: Callable[[Any], None]
) -> EditResult:
    """Put one edited recording back as it was first stored (SNOW-1562).

    ``edit_recording`` with the whole original as the kept window, so a
    Restore keeps ``original`` and a second one rewrites the same fields.

    Args:
        model: ``Route`` or ``Trip``.
        pk: The row's primary key, already authorised by the caller.
        enqueue_walk: As ``edit_recording``'s.

    Returns:
        The ``EditResult``; ``previous_kept`` is the window Undo returns to.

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
) -> EditResult:
    """Cut one of the user's routes to the window an edit asks for.

    Args:
        user: The route's owner.
        uuid: The route's uuid.
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the route as it is now.
        kept: ``[from_m, to_m]`` along the original, instead of the two.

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
# Choose runs (SNOW-1732)
# ---------------------------------------------------------------------------

# Where a run's start time is read, as a tour's day is.
_RUNS_ZONE = _TOUR_ZONE


def is_recording(route: Recording) -> bool:
    """Return whether a line is a recording, which Choose runs is offered on.

    A Route uploaded as a file; a trip whose line came from a file or a
    Suunto workout (its ``gpx_element`` is set, an untimed upload into a
    trip included). Drawn, SAC and planned lines are not.

    Args:
        route: A Route or a Trip.

    Returns:
        True for a recording.

    """
    if isinstance(route, Route):
        return bool(route.source == Route.Source.GPX)
    return bool(getattr(route, "gpx_element", ""))


def _overlaps(run: Run, windows: list[list[float]]) -> bool:
    """Return whether any kept window covers more than a metre of a run."""
    return any(
        min(run.to_m, end) - max(run.from_m, start) > _WHOLE_TOLERANCE_M
        for start, end in windows
    )


def _clock(started_at: datetime | None, t: int | None) -> str | None:
    """Return a run's start as Swiss wall-clock ``HH:MM``, or None untimed."""
    if started_at is None or t is None:
        return None
    return (started_at + timedelta(seconds=t)).astimezone(_RUNS_ZONE).strftime("%H:%M")


def recording_runs(route: Recording) -> dict[str, Any]:
    """Return what the chooser lists for one recording.

    Every run of the ORIGINAL (``track.runs.day_runs``), on its terrain
    heights where the walk has landed, with the lift rides of a timed
    recording cut out. A run is ticked (``kept``) when the windows kept
    now overlap it, so the chooser reopens on the current choice.

    Args:
        route: A Route or a Trip that ``is_recording``.

    Returns:
        ``{"ready", "timed", "edited", "length_m", "runs"}``: ``edited``
        and ``length_m`` (the original's walk length) let the chooser
        tell a choice that keeps the whole of an unedited original, which
        changes nothing, from an edit. Each run ``{"kind", "number",
        "from_m", "to_m", "distance_m", "ascent_m", "descent_m",
        "vertical_m", "start", "duration_s", "kept", "line"}``, in order
        along the day. ``number`` counts climbs and descents apart, from 1.

    """
    original = route.original or snapshot(route)
    points = original["points"]
    breaks = clean_breaks(original.get("breaks"), len(points))
    started_at = _from_iso(original.get("started_at"))
    timed = started_at is not None
    lifts = (
        [
            (float(ride["from_m"]), float(ride["to_m"]))
            for ride in lift_ranges_of(points, original.get("timing"), breaks)
        ]
        if timed
        else []
    )
    found = day_runs(points, original.get("slope_samples"), breaks, lifts)
    length_m = float(original["length_m"]) or 1.0
    # The figures a kept run will show: the original's distance by share.
    scale = float(original.get("distance_m") or length_m) / length_m
    windows = kept_windows(route)
    counts: dict[str, int] = {}
    runs: list[dict[str, Any]] = []
    for run in found.runs:
        counts[run.kind] = counts.get(run.kind, 0) + 1
        duration = (
            run.t_to - run.t_from
            if run.t_from is not None and run.t_to is not None
            else None
        )
        runs.append(
            {
                "kind": run.kind,
                "number": counts[run.kind],
                "from_m": run.from_m,
                "to_m": run.to_m,
                "distance_m": round((run.to_m - run.from_m) * scale, 1),
                "ascent_m": round(run.ascent_m),
                "descent_m": round(run.descent_m),
                "vertical_m": round(run.vertical_m),
                "start": _clock(started_at, run.t_from),
                "duration_s": duration,
                "kept": _overlaps(run, windows),
                "line": run.line,
            }
        )
    return {
        "ready": found.ready,
        "timed": timed,
        "edited": route.original is not None,
        "length_m": float(original["length_m"]),
        "runs": runs,
    }


def owned_route_runs(user: "User", uuid: UUID) -> dict[str, Any]:
    """Return the runs of one of the user's recorded routes.

    Args:
        user: The route's owner.
        uuid: The route's uuid.

    Returns:
        ``recording_runs``'s answer.

    Raises:
        Route.DoesNotExist: When the uuid is not this user's uploaded route.

    """
    route = Route.objects.for_user(user).get(uuid=uuid, source=Route.Source.GPX)
    return recording_runs(route)
