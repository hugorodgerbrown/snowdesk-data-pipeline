"""
apps/routes/services/track_render.py — a track's drawing, built once and stored.

The builder is ``track.render`` (SNOW-1316), pure of Django; this module
is its Django half: reading a row's fields into it, and the one writer.

SNOW-1309. Hugo, 2026-10-30: "Tours and routes don't change. All of the
render data should be precalculated. Both should store the same shape of
data. Only the source changes." So a Route, a SkiTour and a Trip each hold
one ``track_render`` record: everything the map, the route panel, the
point card and the trip page draw a line from. It is built by one pure
function (``track.render.build_track_render``, whose header documents the
record), written here, by one writer, and every reader only reads it.

The row's own stored columns (``distance_m``, ``bounds``, ``duration``)
are not copied in: they are already stored, and a second copy is a
second place for them to disagree.

## Time-free (SNOW-751)

A timed route's points are ``[lon, lat, ele, t]``. ``render_of`` and
``stamped_fields`` hand ``track.timing.strip_time`` of them to the
builder, so ``t`` never reaches ``geometry`` or the fingerprint: a timed
route and its untimed twin draw and fingerprint alike, and every render
path (upload, the stale-render fallback, a share's copy, the slope task's
re-render) goes through one of the two.

## Lift rides (SNOW-994)

A recorded Route's (or tour's) lift rides are stored by time in its
``timing``. The builder takes them in along-track metres, so
``lift_ranges_of`` places them on the TIMED points
(``track.lifts.ride_ranges_m``) before ``strip_time`` takes ``t`` away. A
SkiTour's line is SAC's and has no ride. A route uploaded before SNOW-994
has no ``lifts`` key, and renders with none.

## A copy keeps its rides in metres (SNOW-1736)

A copy of a recorded day — a trip planned from it, or a shared track
saved to someone's map — has no clock: its points are time-free, so a
ride stored by time could not be placed on them, and once terrain heights
landed its climb was summed again with the lifts in. ``copied_timing``
gives the copy a ``timing`` of its own holding the rides already placed,
``{"lift_ranges": [{"from_m", "to_m", "kind", "duration_s": None}]}`` in
metres along the same points (no ride time travels), and
``lift_ranges_of`` answers those for an untimed track. So the render,
``Route.climb`` / ``Trip.climb`` and ``store_terrain`` leave the rides out
of a copy as they do of the recording, and its sheet draws them as lifts.
A copy made before SNOW-1736 holds no ranges, and is not repaired.

## The one writer

``store_terrain`` is the only path that writes ``slope_samples``, and it
writes the render with it, so the two cannot be left describing different
things. A creation path stamps the no-terrain render with ``stamp_render``
before its row is first saved. A SkiTour is the exception in one respect:
its no-terrain state is a NULL render (``cleared_terrain``), read by the
tours layer as SAC's own stored line, because the order its line runs in
is a guess from the summits until the terrain is walked (SNOW-1306).

## The interim drawing (SNOW-1536)

An edit that removes a route's start or its end clears its terrain, which
must be walked again for the kept line, and the walk is queued. Until it
lands the route is drawn by ``interim_render``: the pre-edit terrain
geometry cut to the kept part, so the profile and the climb stay the
terrain model's rather than falling back to the altimeter for a minute.
``store_terrain`` replaces it when the walk is stored, as it replaces any
render.

## Readers

``current_render`` answers the stored record when it is current. A missing
or stale one — a deploy before ``rebuild_track_renders --commit`` has run,
or an unsaved draft — is built in memory, and a saved row's is logged. A
GET never writes one.
"""

from __future__ import annotations

import logging
from typing import Any, Protocol

from django.db import models
from django.db.models import Q
from django.utils import timezone

from track.lifts import ride_ranges_m
from track.render import (
    TRACK_RENDER_VERSION,
    build_track_render,
    is_current,
    same_render,
)
from track.timing import strip_time
from track.trim import cut_profile

logger = logging.getLogger(__name__)


class Tracked(Protocol):
    """What the builder reads off a Route, a Trip or a draft Route.

    ``Recording`` below adds what the recording services read (SNOW-1562).
    """

    pk: Any
    points: Any
    slope_samples: dict[str, Any] | None
    ascent_m: Any
    descent_m: Any
    track_render: dict[str, Any] | None


class Recording(Tracked, Protocol):
    """A Tracked row that may hold a recording: a Route, or a tour (SNOW-1562).

    A tour is a ``Trip`` carrying the recorded fields a Route carries,
    under the same names, so the services that read a recording — the GPX
    export, the edit and the lift naming — take either. What differs (a
    Route's ``source`` and ``source_filename``) is read with a default.
    """

    uuid: Any
    name: str
    timing: dict[str, Any] | None
    started_at: Any
    finished_at: Any
    original: dict[str, Any] | None
    point_count: int
    source_point_count: int | None
    bounds: Any
    distance_m: float
    crossed_regions: Any


def recording_label(obj: Recording) -> str:
    """Return a recording's own label: a Route's name or file, a tour's name.

    Args:
        obj: A Route, or a Trip.

    Returns:
        The name, the file's name, or a trip's source route's name; "" when
        it has none.

    """
    return (
        obj.name
        or getattr(obj, "source_filename", "")
        or getattr(obj, "route_name", "")
        or ""
    )


#: The key a copy's ``timing`` holds its rides under, in metres (SNOW-1736).
COPIED_LIFTS_KEY = "lift_ranges"


def _stored_ranges(timing: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a copy's rides as stored, each checked to hold two metres.

    Args:
        timing: A copy's timing record (``copied_timing``).

    Returns:
        ``[{"from_m", "to_m", "kind", "duration_s"}, …]``; a malformed or
        empty ride is dropped.

    """
    stored = timing.get(COPIED_LIFTS_KEY)
    if not isinstance(stored, list):
        return []
    ranges: list[dict[str, Any]] = []
    for ride in stored:
        if not isinstance(ride, dict):
            continue
        from_m, to_m = ride.get("from_m"), ride.get("to_m")
        if not isinstance(from_m, int | float) or not isinstance(to_m, int | float):
            continue
        if to_m <= from_m:
            continue
        ranges.append(
            {
                "from_m": float(from_m),
                "to_m": float(to_m),
                "kind": ride.get("kind"),
                "duration_s": ride.get("duration_s"),
            }
        )
    return ranges


def lift_ranges_of(
    points: list[list[Any]] | None, timing: dict[str, Any] | None
) -> list[dict[str, Any]]:
    """Return a route's lift rides in metres along its stored points.

    Args:
        points: The stored track: timed (``[lon, lat, ele, t]``) for a
            recording, time-free for a copy of one.
        timing: Its timing record, a copy's (``copied_timing``), or None.

    Returns:
        ``track.lifts.ride_ranges_m``'s answer for a recording; a copy's
        stored ranges (SNOW-1736) when its rides cannot be placed by time;
        empty for an untimed route with neither, or a record from before
        SNOW-994.

    """
    if not points or not isinstance(timing, dict):
        return []
    rides = ride_ranges_m(points, timing.get("lifts"))
    if rides:
        return rides
    return _stored_ranges(timing)


def copied_timing(
    points: list[list[Any]] | None, timing: dict[str, Any] | None
) -> dict[str, Any] | None:
    """Return the ``timing`` a time-free copy of a track carries (SNOW-1736).

    Only the lift rides travel, already placed in metres along the same
    points (``lift_ranges_of``), because the copy's points have no clock to
    place them by. No ride time is copied: ``duration_s`` is None. A copy
    of a copy carries its source's ranges on.

    Args:
        points: The source's stored track, timed or not.
        timing: The source's timing record, or None.

    Returns:
        ``{"lift_ranges": [{"from_m", "to_m", "kind", "duration_s"}]}``, or
        None when the source rode no lift.

    """
    ranges = lift_ranges_of(points, timing)
    if not ranges:
        return None
    return {
        COPIED_LIFTS_KEY: [
            {
                "from_m": ride["from_m"],
                "to_m": ride["to_m"],
                "kind": ride.get("kind"),
                "duration_s": None,
            }
            for ride in ranges
        ]
    }


def _route_lifts(obj: Tracked) -> list[dict[str, Any]]:
    """Return ``obj``'s lift rides in metres, or none when it rode none.

    A recording's are placed by time; a copy's are stored in metres
    (SNOW-1736); a row with no ``timing`` answers none.

    Args:
        obj: A Route, a Trip or a draft Route.

    Returns:
        The rides, ``lift_ranges_of``'s shape.

    """
    return lift_ranges_of(obj.points, getattr(obj, "timing", None))


def render_of(
    obj: Tracked, *, points: list[list[float | None]] | None = None
) -> dict[str, Any]:
    """Build ``obj``'s record from its own fields.

    Args:
        obj: A Route, a Trip or a draft Route.
        points: The track, in place of ``obj.points`` — a SkiTour's line
            as ``tour_points`` orders it. Its stored ascent and descent are
            then not used: SAC's figures are not the line's (SNOW-1302).

    Returns:
        The record.

    """
    if points is not None:
        return build_track_render(
            strip_time(points), obj.slope_samples, ascent_m=None, descent_m=None
        )
    # SNOW-994: the rides are placed on the timed points, before
    # ``strip_time`` takes their clock away.
    return build_track_render(
        strip_time(obj.points),
        obj.slope_samples,
        ascent_m=obj.ascent_m,
        descent_m=obj.descent_m,
        lifts=_route_lifts(obj),
    )


def stale_q() -> Q:
    """Return the filter for rows whose record is missing or out of date."""
    return Q(track_render__isnull=True) | ~Q(track_render__v=TRACK_RENDER_VERSION)


def current_render(
    obj: Tracked, *, points: list[list[float | None]] | None = None
) -> dict[str, Any]:
    """Return ``obj``'s render record: the stored one, or one built in memory.

    Never writes. A saved row met with no current record is logged, since
    every writer stores one: it means ``rebuild_track_renders`` has not
    run since the builder changed.

    Args:
        obj: A Route, a Trip or a draft Route.
        points: As ``render_of``'s.

    Returns:
        The record.

    """
    if is_current(obj.track_render):
        return obj.track_render
    if obj.pk is not None:
        logger.warning(
            "Track render missing or stale; built in memory: %s pk=%s",
            type(obj).__name__,
            obj.pk,
        )
    return render_of(obj, points=points)


def stamp_render(obj: Tracked) -> None:
    """Give an unsaved row its record before it is first written.

    Args:
        obj: A Route or Trip about to be created, ``slope_samples`` set.

    """
    obj.track_render = render_of(obj)


def stamped_fields(fields: dict[str, Any]) -> dict[str, Any]:
    """Return a create() field dict with ``track_render`` built from it.

    For the copy paths, which create from values rather than from an
    instance: the record is built from the copied track and terrain, not
    taken from the source, so a copy can never carry a stale one.

    A claimed share copies the route's ``timing``, and so draws its lift
    rides (SNOW-994); a trip's snapshot carries ``copied_timing``'s, and
    draws its rides from that (SNOW-1736).

    Args:
        fields: Holds ``points``, ``slope_samples``, ``ascent_m`` and
            ``descent_m``, and ``timing`` when the copy keeps it.

    Returns:
        ``fields`` with ``track_render``.

    """
    return {
        **fields,
        "track_render": build_track_render(
            strip_time(fields["points"]),
            fields.get("slope_samples"),
            ascent_m=fields.get("ascent_m"),
            descent_m=fields.get("descent_m"),
            lifts=lift_ranges_of(fields["points"], fields.get("timing")),
        ),
    }


def store_terrain(
    obj: models.Model,
    record: dict[str, Any] | None,
    *,
    points: list[list[float | None]] | None = None,
) -> None:
    """Write ``record`` as ``obj``'s terrain, and its render with it.

    The one writer of ``slope_samples`` (SNOW-1309). ``updated_at`` moves
    too, which is what the tours overview's cache key reads. Nothing is
    written when the stored render's fingerprint equals the new one
    (SNOW-1316): the record and the render are already these.

    Args:
        obj: A saved Route, Trip or SkiTour.
        record: The slope record, or None to clear it.
        points: As ``render_of``'s; a SkiTour passes its ordered line.

    """
    stored = obj.track_render  # type: ignore[attr-defined]
    obj.slope_samples = record  # type: ignore[attr-defined]
    obj.track_render = render_of(obj, points=points)  # type: ignore[arg-type, attr-defined]
    if same_render(stored, obj.track_render):  # type: ignore[attr-defined]
        # SNOW-1316: built from exactly what the stored one was, so there
        # is nothing to write — a second call is a no-op.
        return
    type(obj)._default_manager.filter(pk=obj.pk).update(
        slope_samples=record,
        track_render=obj.track_render,  # type: ignore[attr-defined]
        updated_at=timezone.now(),
    )


def interim_render(
    geometry: list[list[float | None]],
    from_m: float,
    to_m: float,
    lifts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return the drawing an edited route shows until its walk lands.

    Built from a terrain geometry cut to the kept window, with no slope
    record: the line draws uncoloured and its legs and climb read the
    model's heights the geometry carries. The ``slope`` key is absent, so
    the map knows the route's terrain is still to come.

    Args:
        geometry: A render's ``geometry``, drawn from terrain.
        from_m: Where the kept part starts, metres along it.
        to_m: Where it ends.
        lifts: The kept route's lift rides (SNOW-994), in metres along
            the kept part, or None. Their climb is left out of the totals.

    Returns:
        The record.

    Raises:
        track.trim.TrimError: When the window keeps nothing.

    """
    # A render's geometry is three-ordinate already; stripped all the same,
    # so no ``t`` reaches the drawing or its fingerprint (SNOW-751).
    profile = cut_profile(strip_time(geometry), from_m, to_m, lifts)
    return build_track_render(
        profile.geometry,
        None,
        ascent_m=profile.ascent_m,
        descent_m=profile.descent_m,
        lifts=lifts,
    )


def cleared_terrain() -> dict[str, None]:
    """Return the field values a SkiTour sync writes to forget its terrain.

    Both fields together, always: a tour whose line changed holds neither
    a record nor a drawing of the old line. A bulk sync writes values, not
    instances, so this is its half of ``store_terrain``'s rule.
    """
    return {"slope_samples": None, "track_render": None}
