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
    lift_ranges_of,
)
from track.render import build_track_render, is_current
from track.terrain_heights import climb_totals, has_terrain_heights, terrain_points
from track.timing import strip_time
from track.trim import (
    TrimError,
    cut_line,
    cut_metre_ranges,
    line_length_m,
    rebase_timing,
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

# The shape of ``Route.original``; raised whenever its keys change.
ORIGINAL_VERSION = 1


class RouteEditError(ValueError):
    """Raised for an edit that cannot be made: a bad side, cut or window."""


@dataclass(frozen=True)
class EditResult:
    """What an edit or a Restore did.

    Attributes:
        route: The route (or tour, SNOW-1562), as written.
        previous_kept: The window it was before, ``[from_m, to_m]`` in
            metres along the original's points — what Undo sends back as
            ``kept``.

    """

    route: Any
    previous_kept: list[float]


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
    it. The terrain record is kept too, so a Restore draws the original's
    terrain at once rather than walking it again.

    Args:
        route: The route, not yet edited.

    Returns:
        The snapshot.

    """
    length_m = line_length_m(route.points)
    return {
        "v": ORIGINAL_VERSION,
        "points": route.points,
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
        "kept": [0.0, length_m],
    }


def kept_window(route: Recording) -> list[float]:
    """Return the stretch of its original a route now is, in metres.

    Args:
        route: Any route.

    Returns:
        ``original["kept"]`` for an edited route; the whole stored line,
        ``[0, length]``, for one never edited.

    """
    if route.original is not None:
        return [float(value) for value in route.original["kept"]]
    return [0.0, line_length_m(route.points)]


def is_trimmed(route: Recording) -> bool:
    """Return whether a route is now less than its original.

    An edited route restored to the whole line keeps its ``original``
    but is not trimmed.

    Args:
        route: Any route.

    Returns:
        True when ``original`` is set and ``kept`` stops short of either
        end of it, by more than a metre.

    """
    original = route.original
    if original is None:
        return False
    return not _is_whole(kept_window(route), float(original["length_m"]))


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


def requested_window(
    route: Recording,
    original: dict[str, Any],
    *,
    side: str | None = None,
    cut_m: Any = None,
    kept: Any = None,
) -> list[float]:
    """Return the window an edit asks for, in metres along the original.

    Args:
        route: The route as it is now.
        original: Its original (or the snapshot a first edit will write).
        side: ``"start"`` or ``"end"``, with ``cut_m``.
        cut_m: Where the cut falls, metres along the route as it is now.
        kept: ``[from_m, to_m]`` along the original, instead of the two.

    Returns:
        ``[from_m, to_m]``.

    Raises:
        RouteEditError: For a request that names neither or both forms, a
            side that is not one, a cut off the route, or a window that
            keeps less than ``MIN_KEPT_M``.

    """
    length_m = float(original["length_m"])
    if kept is not None:
        if side is not None or cut_m is not None:
            raise RouteEditError("send a side and a cut, or a kept window, not both")
        if not isinstance(kept, list | tuple) or len(kept) != 2:
            raise RouteEditError("kept is not a [from_m, to_m] pair")
        from_m, to_m = _finite(kept[0]), _finite(kept[1])
        if from_m < -_WHOLE_TOLERANCE_M or to_m > length_m + _WHOLE_TOLERANCE_M:
            raise RouteEditError("kept runs off the original")
        window = [max(from_m, 0.0), min(to_m, length_m)]
    else:
        if side not in SIDES:
            raise RouteEditError("side is not start or end")
        cut = _finite(cut_m)
        current = kept_window(route)
        if not 0 < cut < current[1] - current[0]:
            raise RouteEditError("the cut is not on the route")
        window = (
            [current[0] + cut, current[1]]
            if side == "start"
            else [current[0], current[0] + cut]
        )
    if window[1] - window[0] < MIN_KEPT_M:
        raise RouteEditError("the edit keeps too little of the route")
    return window


def _is_whole(window: list[float], length_m: float) -> bool:
    """Return whether a window is the whole original, to a metre."""
    return window[0] <= _WHOLE_TOLERANCE_M and window[1] >= length_m - (
        _WHOLE_TOLERANCE_M
    )


def _interim(
    route: Recording,
    original: dict[str, Any],
    window: list[float],
    lifts: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    """Return the drawing a cut shows until its terrain walk lands.

    The pre-edit TERRAIN geometry cut to the new window
    (``track_render.interim_render``): the route's own render when it was
    drawn from terrain and still covers the window (a second cut inside
    the first), else the original's terrain, else None, and the caller
    draws the kept points as they are.

    Args:
        route: The route as it is now.
        original: Its original.
        window: The new window, metres along the original.
        lifts: The kept line's lift rides (SNOW-994), metres along it.

    Returns:
        A ``track_render`` record, or None when no terrain covers it.

    """
    current = kept_window(route)
    if (
        is_current(route.track_render)
        and has_terrain_heights(route.slope_samples)
        and current[0] <= window[0]
        and window[1] <= current[1]
    ):
        geometry = route.track_render["geometry"]
        offset_m, reference_m = current[0], line_length_m(route.points)
    elif has_terrain_heights(original.get("slope_samples")):
        geometry = terrain_points(original["points"], original["slope_samples"])
        offset_m, reference_m = 0.0, float(original["length_m"])
    else:
        return None
    # The terrain geometry's boundary points are rounded to six decimals,
    # so it measures a hair longer than the stored line it lies on: the
    # window is placed by share of each, so the ends meet.
    scale = line_length_m(geometry) / reference_m if reference_m > 0 else 1.0
    return interim_render(
        geometry,
        (window[0] - offset_m) * scale,
        (window[1] - offset_m) * scale,
        lifts=lifts,
    )


def _cut_copied_timing(
    points: list[list[Any]], timing: dict[str, Any] | None, window: list[float]
) -> dict[str, Any] | None:
    """Return an untimed copy's ``timing`` cut to ``window`` (SNOW-1736).

    A copy of a recorded day holds its lift rides in metres along its
    points (``track_render.copied_timing``), not by time, so the cut moves
    them by distance (``track.trim.cut_metre_ranges``).

    Args:
        points: The original's stored points, time-free.
        timing: The original's timing record, or None.
        window: The kept window, metres along the original.

    Returns:
        ``{"lift_ranges": [...]}`` with the rides left, or None when the
        original carried none or the window keeps none of them.

    """
    ranges = cut_metre_ranges(lift_ranges_of(points, timing), window[0], window[1])
    return {COPIED_LIFTS_KEY: ranges} if ranges else None


def _cut_fields(
    route: Recording, original: dict[str, Any], window: list[float]
) -> dict[str, Any]:
    """Return the field values a cut to ``window`` writes.

    Args:
        route: The route as it is now.
        original: Its original.
        window: The window, metres along the original.

    Returns:
        Field name to value, ``original`` included.

    """
    cut = cut_line(original["points"], window[0], window[1])
    points = cut.points
    # Everything but the stored points reads the line time-free (SNOW-751).
    line = strip_time(points)
    share = (window[1] - window[0]) / float(original["length_m"])
    started_at = _from_iso(original["started_at"])
    timing: dict[str, Any] | None = None
    if started_at is not None and cut.t_from is not None and cut.t_to is not None:
        # t = 0 is started_at (docs/decisions/a-stored-point-carries-its-
        # time.md): the kept points are re-based to the first kept one, so
        # the start moves on by its original time, and the timing record
        # is cut and re-based to the same window.
        finished_at: datetime | None = started_at + timedelta(seconds=cut.t_to)
        started_at += timedelta(seconds=cut.t_from)
        timing = rebase_timing(original.get("timing"), cut.t_from, cut.t_to)
    else:
        started_at, finished_at = None, None
        # SNOW-1736: an untimed copy of a recorded day keeps its rides in
        # metres along its points; they are cut to the same window.
        timing = _cut_copied_timing(original["points"], original.get("timing"), window)
    # SNOW-994: the kept rides, in metres along the kept points, so the
    # climb summed again leaves them out as the upload's did.
    lifts = lift_ranges_of(points, timing)
    if original["ascent_m"] is None and original["descent_m"] is None:
        ascent_m, descent_m = None, None
    else:
        ascent_m, descent_m = climb_totals(line, lifts)
    render = _interim(route, original, window, lifts) or build_track_render(
        line, None, ascent_m=ascent_m, descent_m=descent_m, lifts=lifts
    )
    return {
        "points": points,
        "point_count": len(points),
        "source_point_count": None,
        "bounds": _bounds(points),
        "distance_m": float(original["distance_m"]) * share,
        "ascent_m": ascent_m,
        "descent_m": descent_m,
        "started_at": started_at,
        "finished_at": finished_at,
        "timing": timing,
        "crossed_regions": resolve_track_regions(line),
        "slope_samples": None,
        "track_render": render,
        "original": {**original, "kept": window},
    }


def _restored_fields(original: dict[str, Any]) -> dict[str, Any]:
    """Return the field values a Restore writes: the original's own.

    Args:
        original: The route's original.

    Returns:
        Field name to value, ``original`` kept with ``kept`` set to the
        whole line.

    """
    return {
        "points": original["points"],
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
            lifts=lift_ranges_of(original["points"], original.get("timing")),
        ),
        "original": {**original, "kept": [0.0, float(original["length_m"])]},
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
        fields = {
            **fields,
            "duration": finished - started if started and finished else None,
        }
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
        kept: ``[from_m, to_m]`` along the original, instead of the two.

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
        previous = kept_window(route)  # type: ignore[arg-type]
        original = route.original or snapshot(route)  # type: ignore[attr-defined, arg-type]
        window = requested_window(
            route,  # type: ignore[arg-type]
            original,
            side=side,
            cut_m=cut_m,
            kept=kept,
        )
        if _is_whole(window, float(original["length_m"])):
            if route.original is None:  # type: ignore[attr-defined]
                raise RouteEditError("the edit removes nothing")
            fields = _restored_fields(original)
        else:
            try:
                fields = _cut_fields(route, original, window)  # type: ignore[arg-type]
            except TrimError as exc:
                raise RouteEditError(str(exc)) from exc
        _write(route, fields)

    logger.info(
        "Recording edited: %s pk=%s kept=%.1f-%.1f of %.1f m",
        model.__name__,
        pk,
        window[0],
        window[1],
        float(original["length_m"]),
    )
    # After the commit, never inside it — see enqueue_route_slope_sampling.
    if _needs_walk(route):  # type: ignore[arg-type]
        enqueue_walk(route)
    return EditResult(route=route, previous_kept=previous)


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
