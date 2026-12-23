"""
track/render.py — a track's drawing, as one pure function of its inputs.

SNOW-1309 stored one ``track_render`` record on every Route, Trip and
SkiTour; SNOW-1316 moved its builder here, out of ``apps.routes``, so the
ingest service renders SAC's tours with the same code an instance renders
a user's upload with. Nothing here touches a database: the writers —
``store_terrain`` and friends — stay in ``apps.routes.services.track_render``.

## The record

``{"v": TRACK_RENDER_VERSION,
   "fp": render_fingerprint(…),        # what it was built from
   "geometry": [[lon, lat, ele], …],   # terrain_points
   "ascent_m": …, "descent_m": …,      # climb_figures
   "slope": {…},                        # compact_slope — omitted when None
   "legs": [{…}, …],                   # wire_legs — omitted when none
   "lift_ranges": [{…}, …],            # wire_lifts — omitted when none
   "terrain": {…},                      # summarise_record — omitted when None
   "rows": [{…}, …]}                   # terrain_detail — [] when none``

The keys a Feature reads by their PRESENCE (``slope``, ``legs``,
``lift_ranges``, ``terrain``) are omitted rather than nulled, so a reader
spreads them straight onto the wire.

``lift_ranges`` (SNOW-994) are a recorded route's lift rides, passed in
by the caller as along-track metres (``track.lifts.ride_ranges_m``) and
indexed here against the geometry and the segments (``track.lift_wire``).
The climb they made is left out of ``ascent_m`` on the terrain path. A
recording (a Route or a tour) has rides placed by time, and a copy of one
(a plan made from it, or a shared track saved to a map) carries them in
metres (SNOW-1736); a SkiTour and a drawn route pass none, and their
record is what it was.

## A kept line with gaps (SNOW-1732)

A line given ``breaks`` (``track.stretches``) is built stretch by stretch
and the pieces concatenated (``_build_stretches``): nothing pairs the last
point of one stretch with the first of the next. The record then also
holds ``"breaks"``, the index in ``geometry`` of each stretch's first
vertex after the first, and ``slope["gaps"]``, the one null segment that
stands for each gap; a line with no gap holds neither key, and its record
and fingerprint are what they were, so the version did not move.
``stretch_renders`` undoes the join for a reader that works a day stretch
by stretch.

## The fingerprint

``fp`` is a sha256 of every input the builder reads, in canonical JSON,
with the version. Two calls with equal inputs answer equal fingerprints,
so a writer that finds the stored ``fp`` equal to the new one has nothing
to write: a second run is a no-op. The rides join the payload only when
there are some, so a track without one hashes as it did before them. The
terrain model's version needs no place of its own: every slope record
names its ``grid`` and ``window_m``.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Any, SupportsFloat, TypeGuard

from track.leg_wire import join_legs, wire_boundaries, wire_legs
from track.lift_wire import join_lifts, wire_lifts, with_ride_stations
from track.slope_samples import cumulative_distances, split_record
from track.slope_summary import summarise_record
from track.slope_wire import compact_slope, join_slopes
from track.stretches import clean_breaks, offsets, split
from track.terrain_detail import join_rows, terrain_detail
from track.terrain_heights import climb_figures, terrain_points
from track.trim import cut_metre_ranges

# Raise whenever the record's shape or any of its builders changes what it
# answers; ``rebuild_track_renders --commit`` then rebuilds every row below
# it, and readers build in memory until it has.
TRACK_RENDER_VERSION = 3


def build_track_render(
    points: list[list[float | None]],
    slope_samples: dict[str, Any] | None,
    *,
    ascent_m: float | None,
    descent_m: float | None,
    lifts: list[dict[str, Any]] | None = None,
    breaks: Sequence[int] | None = None,
) -> dict[str, Any]:
    """Return the render record for one track.

    Exactly what ``_route_feature`` and the trip page built per request
    before SNOW-1309, in one place. A pure function of its arguments, so
    the same track renders byte-identically on a Route, a Trip and a
    SkiTour, and on every instance.

    Args:
        points: The stored track, ``[[lon, lat, ele], …]``.
        slope_samples: Its slope record, or None if never sampled.
        ascent_m: The row's stored ascent — shown when the record carries
            no model height (``climb_figures``).
        descent_m: The row's stored descent, on the same rule.
        lifts: A recorded route's lift rides in metres along ``points``
            (``track.lifts.ride_ranges_m``), or None.
        breaks: The line's gaps (SNOW-1732), or None. A line with gaps is
            built stretch by stretch (``_build_stretches``).

    Returns:
        The record described in this module's header.

    """
    cleaned = clean_breaks(list(breaks or ()), len(points))
    if cleaned:
        return _build_stretches(
            points,
            slope_samples,
            ascent_m=ascent_m,
            descent_m=descent_m,
            lifts=lifts,
            breaks=cleaned,
        )
    # SNOW-1043: the heights are the terrain model's wherever the record
    # has them; the geometry, the legs and the totals all read THESE points.
    geometry = terrain_points(points, slope_samples)
    # SNOW-994: a vertex at each end of every ride, before anything below
    # indexes the geometry; untouched when the route rode no lift.
    geometry = with_ride_stations(geometry, lifts)
    # SNOW-1053: the slope's ``seams`` index into this geometry.
    slope = compact_slope(slope_samples, coordinates=geometry)
    # The record is passed to the legs only when ``slope`` is sent: with
    # no ``angles`` on the wire the legs must index the stride walk.
    legs = wire_legs(geometry, slope_samples if slope is not None else None)
    # SNOW-994: indexed on the same boundaries as the legs.
    lift_ranges = wire_lifts(
        geometry, slope_samples if slope is not None else None, lifts
    )
    terrain = summarise_record(slope_samples)
    climb = climb_figures(points, slope_samples, ascent_m, descent_m, lifts)
    return {
        "v": TRACK_RENDER_VERSION,
        "fp": render_fingerprint(
            points,
            slope_samples,
            ascent_m=ascent_m,
            descent_m=descent_m,
            lifts=lifts,
        ),
        "geometry": geometry,
        "ascent_m": climb.ascent_m,
        "descent_m": climb.descent_m,
        **({"slope": slope} if slope is not None else {}),
        **({"legs": legs} if legs else {}),
        **({"lift_ranges": lift_ranges} if lift_ranges else {}),
        **({"terrain": terrain} if terrain is not None else {}),
        "rows": terrain_detail(slope_samples, points) or [],
    }


def _stretch_lifts(
    lifts: list[dict[str, Any]] | None, starts_m: list[float], lengths_m: list[float]
) -> list[list[dict[str, Any]]]:
    """Return the rides of a kept line in metres along each of its stretches.

    Args:
        lifts: The rides, in metres along the kept line (a gap adds none).
        starts_m: Where each stretch starts along it.
        lengths_m: Each stretch's length.

    Returns:
        One list per stretch, each ride clipped to it and moved back to
        its start.

    """
    return [
        cut_metre_ranges(lifts, start_m, start_m + length_m) if lifts else []
        for start_m, length_m in zip(starts_m, lengths_m, strict=True)
    ]


def _build_stretches(
    points: list[list[float | None]],
    slope_samples: dict[str, Any] | None,
    *,
    ascent_m: float | None,
    descent_m: float | None,
    lifts: list[dict[str, Any]] | None,
    breaks: list[int],
) -> dict[str, Any]:
    """Return the render record of a kept line with gaps (SNOW-1732).

    Every piece is built for each stretch on its own, with its own part of
    the slope record (``slope_samples.split_record``), and the pieces are
    concatenated: nothing pairs the last point of one stretch with the
    first of the next. The record gains ``breaks``, the index in
    ``geometry`` of each stretch's first vertex after the first, which
    the Feature carries so the client draws no line across a gap; and
    ``slope`` gains ``gaps``, the segments standing for them
    (``slope_wire.join_slopes``). Legs, rides and rows are each stretch's
    own, re-indexed. The climb is summed stretch by stretch
    (``climb_figures``); with no model height the stored totals stand, as
    they do on a line with no gap, and an edit sums those per stretch.

    Args:
        points: The stored track.
        slope_samples: Its slope record (``join_records``'), or None.
        ascent_m: The stored ascent.
        descent_m: The stored descent.
        lifts: The rides, in metres along the kept line, or None.
        breaks: The line's gaps, already clean.

    Returns:
        The record, with ``breaks``.

    """
    stretches = split(points, breaks)
    records = split_record(slope_samples, len(stretches))
    lengths_m = [(cumulative_distances(stretch) or [0.0])[-1] for stretch in stretches]
    starts_m = [sum(lengths_m[:index]) for index in range(len(lengths_m))]
    stretch_lifts = _stretch_lifts(lifts, starts_m, lengths_m)
    geometries = [
        with_ride_stations(terrain_points(stretch, record), rides)
        for stretch, record, rides in zip(
            stretches, records, stretch_lifts, strict=True
        )
    ]
    slopes = [
        compact_slope(record, coordinates=geometry)
        for record, geometry in zip(records, geometries, strict=True)
    ]
    sampled = all(slope is not None for slope in slopes)
    walked = [record if sampled else None for record in records]
    legs = [
        wire_legs(geometry, record)
        for geometry, record in zip(geometries, walked, strict=True)
    ]
    rides = [
        wire_lifts(geometry, record, stretch_rides)
        for geometry, record, stretch_rides in zip(
            geometries, walked, stretch_lifts, strict=True
        )
    ]
    segment_counts = [
        len(slope["angles"])  # type: ignore[index]
        if sampled
        else len(wire_boundaries(length_m, None)) - 1
        for slope, length_m in zip(slopes, lengths_m, strict=True)
    ]
    # One segment stands for each gap, between the stretches.
    segment_offsets = offsets([count + 1 for count in segment_counts])
    point_offsets = offsets([len(geometry) for geometry in geometries])
    geometry = [vertex for part in geometries for vertex in part]
    slope = (
        join_slopes(slopes, point_offsets)  # type: ignore[arg-type]
        if sampled
        else None
    )
    joined_legs = join_legs(legs, segment_offsets, point_offsets)
    lift_ranges = join_lifts(rides, segment_offsets, point_offsets)
    terrain = summarise_record(slope_samples)
    climb = climb_figures(points, slope_samples, ascent_m, descent_m, lifts, breaks)
    return {
        "v": TRACK_RENDER_VERSION,
        "fp": render_fingerprint(
            points,
            slope_samples,
            ascent_m=ascent_m,
            descent_m=descent_m,
            lifts=lifts,
            breaks=breaks,
        ),
        "geometry": geometry,
        "breaks": point_offsets[1:],
        "ascent_m": climb.ascent_m,
        "descent_m": climb.descent_m,
        **({"slope": slope} if slope is not None else {}),
        **({"legs": joined_legs} if joined_legs else {}),
        **({"lift_ranges": lift_ranges} if lift_ranges else {}),
        **({"terrain": terrain} if terrain is not None else {}),
        "rows": join_rows(
            [
                terrain_detail(record, stretch)
                for record, stretch in zip(records, stretches, strict=True)
            ]
        ),
    }


def stretch_renders(render: dict[str, Any]) -> list[dict[str, Any]]:
    """Return a stored render of a kept line as one render per stretch.

    ``_build_stretches`` undone, for a reader that works a day stretch by
    stretch (``track.day_breakdown``): each stretch's geometry, and the
    legs and rides on it moved back to its own first segment and vertex.
    ``slope`` is kept as a key, so a reader that tests its presence still
    can, holding that stretch's ``angles``. ``offset`` says where the
    stretch starts in the whole line: ``{"segment", "point"}``.

    Args:
        render: A render record.

    Returns:
        ``[render]`` for a line with no gap; else one record per stretch.

    """
    breaks = render.get("breaks") or []
    if not breaks:
        return [render]
    geometry = render.get("geometry") or []
    point_edges = [0, *breaks, len(geometry)]
    slope = render.get("slope")
    gaps = (slope or {}).get("gaps") or []
    parts: list[dict[str, Any]] = []
    for index in range(len(point_edges) - 1):
        first_point, end_point = point_edges[index], point_edges[index + 1]
        first_segment = gaps[index - 1] + 1 if index and len(gaps) >= index else None
        if first_segment is None:
            first_segment = 0 if index == 0 else _first_segment(render, first_point)
        part: dict[str, Any] = {
            "v": render.get("v"),
            "geometry": geometry[first_point:end_point],
            "offset": {"segment": first_segment, "point": first_point},
        }
        for key in ("legs", "lift_ranges"):
            part[key] = [
                {
                    **item,
                    "from": item["from"] - first_segment,
                    "to": item["to"] - first_segment,
                    "point_from": item["point_from"] - first_point,
                    "point_to": item["point_to"] - first_point,
                }
                for item in render.get(key) or []
                if first_point <= item["point_from"] < end_point
            ]
        if slope is not None:
            end_segment = gaps[index] if index < len(gaps) else len(slope["angles"])
            part["slope"] = {"angles": slope["angles"][first_segment:end_segment]}
        parts.append(part)
    return parts


def _first_segment(render: dict[str, Any], first_point: int) -> int:
    """Return the first segment of the stretch starting at ``first_point``.

    For an unsampled line, whose segments are the stride walk's: read off
    the first leg on the stretch, else one past the last leg before it.

    Args:
        render: A render record with ``breaks``.
        first_point: The stretch's first vertex.

    Returns:
        A segment index.

    """
    after = [
        leg["from"]
        for leg in render.get("legs") or []
        if leg["point_from"] >= first_point
    ]
    if after:
        return int(min(after))
    before = [
        leg["to"] for leg in render.get("legs") or [] if leg["point_from"] < first_point
    ]
    return max(before) + 2 if before else 0


def is_current(record: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    """Return whether a stored record was built by the current builder."""
    return bool(record) and record.get("v") == TRACK_RENDER_VERSION  # type: ignore[union-attr]


def leg_lines(
    render: dict[str, Any] | None,
) -> list[tuple[bool, list[list[float]]]]:
    """Return a stored record's legs as ``(climbing, [[lon, lat], …])`` lines.

    The record's own geometry sliced at each leg's ``point_from`` and
    ``point_to``: a read, no computation. Empty when the record is not
    current or holds no leg.

    Args:
        render: A ``track_render`` value, or the two keys of one.

    Returns:
        The lines, in track order.

    """
    if not is_current(render):
        return []
    geometry = render.get("geometry") or []
    return [
        (
            bool(leg["climbing"]),
            [
                [float(lon), float(lat)]
                for lon, lat, *_ in geometry[leg["point_from"] : leg["point_to"] + 1]
            ],
        )
        for leg in render.get("legs") or []
    ]


def render_fingerprint(
    points: list[list[float | None]],
    slope_samples: dict[str, Any] | None,
    *,
    ascent_m: SupportsFloat | None,
    descent_m: SupportsFloat | None,
    lifts: list[dict[str, Any]] | None = None,
    breaks: Sequence[int] | None = None,
) -> str:
    """Return the fingerprint of everything ``build_track_render`` reads.

    Canonical JSON — sorted keys, no whitespace — so the same inputs hash
    the same in every process. A ``Decimal`` from a model column is
    written as its float, as the builder reads it.

    It hashes three-ordinate geometry, ``[lon, lat, ele]``: a timed
    route's ``t`` is stripped by the caller
    (``apps.routes.services.track_render``, SNOW-751), so time never moves
    the fingerprint and a timed route renders as its untimed twin does.

    Args:
        points: The track, ``[[lon, lat, ele], …]``.
        slope_samples: Its slope record, or None.
        ascent_m: The stored ascent, or None.
        descent_m: The stored descent, or None.
        lifts: The lift rides, in metres; hashed only when there are some.
        breaks: The line's gaps (SNOW-1732); hashed only when there are
            some, so a line with none hashes as it did before them.

    Returns:
        A 64-character hex digest.

    """
    payload: dict[str, Any] = {
        "v": TRACK_RENDER_VERSION,
        "points": points,
        "slope_samples": slope_samples,
        "ascent_m": None if ascent_m is None else float(ascent_m),
        "descent_m": None if descent_m is None else float(descent_m),
    }
    if lifts:
        payload["lifts"] = lifts
    if breaks:
        payload["breaks"] = list(breaks)
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def same_render(stored: dict[str, Any] | None, built: dict[str, Any]) -> bool:
    """Return whether ``stored`` is ``built`` already, by fingerprint.

    A record from before the fingerprint (no ``fp``) is never the same, so
    the first write after SNOW-1316 stamps one.
    """
    return bool(stored) and stored.get("fp") == built["fp"]  # type: ignore[union-attr]
