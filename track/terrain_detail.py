"""
track/terrain_detail.py — one row per segment, five figures.

SNOW-1020. Four numbers describe what the ground is doing under a route at
any point: the slope angle, the aspect, the track's bearing, and the
gradient along the track. All four were available and no two could be
read together: ``compact_slope`` kept the aspect off the wire (it sends
an eight-sector index since SNOW-976, never the degree), ``passages``
derives the bearing and throws it away, and nothing computed the
along-track gradient at all. This module puts them in one row per
segment, for the staff page in ``apps.public.debug_views`` and its CSV.

**NOTHING HERE IS STORED.** ``docs/decisions/a-slope-segment-is-the-
shared-record.md`` rejected storing derived terrain figures, and every
figure below is a pure function of the stored record and the route's own
points. Nothing is re-sampled either.

## Where each figure comes from

* ``ele_from_m`` / ``ele_to_m`` — the height at the segment's two
  boundaries, the series ``track_gradient_deg`` is measured on (below).
* ``angle_deg`` / ``aspect_deg`` — the stored segment, verbatim.
* ``bearing_deg`` — the chord between the segment's two stored boundaries,
  the same measurement ``passages`` votes with.
* ``fall_line`` — ``passages.fall_line_alignment`` over those two, so this
  table and a passage's label can never be two measurements.
* ``track_gradient_deg`` — the along-track gradient, SIGNED: positive
  climbing, negative descending, in the direction the track was recorded.
* ``roll_deg`` — the bank angle across the track (SNOW-1021), SIGNED:
  positive where the ground falls away on the skier's right.
  ``bank.bank_angle_deg`` over the stored angle and aspect and the
  unrounded chord bearing, so it is the figure ``compact_slope`` sends as
  ``banks`` before that rounds it to a whole degree.

## The track gradient reads the model's heights, the track's as fallback

Since SNOW-1043 the record carries ``heights``: the terrain model's height
at every boundary, sampled by the same walk that placed the boundary. That
is what the gradient is measured on. The track's own third ordinate is a
barometric altimeter's reading, and an altimeter drifts — on the Mont Fort
– Backside tour the recorded height starts 139 m above the ground and is
744 m above it 1.5 km later, while the skier descends — so a gradient read
from it measures the instrument as much as the track.

The device series is still read, and for two reasons. A boundary the model
has no height for (outside its coverage, or a hole in it) takes the
track's elevation there, REBASED onto the model's datum by the offset
measured either side of the uncovered run (``terrain_heights``), so a
coverage edge is not a vertical cliff; and a record written before
SNOW-1043 has no ``heights`` at all and is read from the track throughout,
as before. The
track's elevation at a boundary is recovered by walking ``Route.points``
again with the sampler's own functions (``cumulative_distances``,
``stride_distances``) at the record's own ``stride_m``, and interpolating
the third ordinate at each boundary distance. Using the same walk is what
makes the recovered boundaries the stored ones; when the count does not
match — the points are not the ones the record was sampled from — the
track contributes nothing rather than a figure placed against the wrong
ground.

**THE REJECTION BELOW IS NOW MOSTLY A DEVICE-HEIGHT CHECK.** A model
height and the ground angle beside it come from the same grid, so a
segment read on model heights can only outrun its ground by the
difference between a 5 m cell's height and a 10 m window's gradient.
Measured on the four canonical tracks, the device series rejects 4, 9, 29
and 17 segments (Chamonix, Hidden Valley, Backside, Col de la Chaux) and
the model heights reject 0, 0, 1 and 0 — the one being that cell-versus-
window difference on steep ground, not a recording fault. What the check
still catches in earnest is a device height standing in where the model
has none.

## A segment steeper than its ground is rejected, then the rest smoothed

**A TRACK ON THE GROUND CANNOT RISE FASTER THAN THE GROUND DOES.** So a
segment whose own raw gradient exceeds its stored ground angle by more
than ``GRADIENT_TOLERANCE_DEG`` is not a measurement of the track, and it
is REJECTED: its gradient is None, ``track_gradient_rejected`` says why,
and its rise is left out of every neighbour's window. Leaving it in is
what made smoothing fail on the reference track (SNOW-1020): Mont Fort –
Backside falls 359.6 m across two consecutive stored gaps totalling 5.1 m
horizontally (244.8 m over 2.7 m, then 114.8 m over 2.4 m) — a break in
the recording, not a slope — and a ±2 window spread it into five segments
of about 72 degrees instead of removing it.

The test needs a ground angle, so an unknown segment cannot be checked
and is never rejected. Its raw gradient stands, and a recording break on
unsurveyed ground passes through. That is the honest limit of a check
against the ground: where there is no ground there is nothing to check.

Then the gradient at segment i is the rise over the run across the
ACCEPTED segments from ``i - window`` to ``i + window``: summed height
change over summed length, then the arctangent. That is a length-weighted
mean of the slope RATIO, not a mean of angles, which is the physically
honest average — ``atan`` is not linear. Both are keyword arguments, as
every gate in ``fall_line`` and ``passages`` is.

## What the gradient can never be better than

**THE ORIGINAL GPX IS NOT KEPT** (``docs/decisions/gpx-uploads-are-parsed-
not-stored.md``), so this reads ``Route.points`` and nothing finer. Two
ramifications, both recorded in that decision's consequences:

* On an upload over ``gpx.MAX_POINTS`` the points are the Douglas–Peucker
  remnant. Simplification keeps real elevations at the surviving vertices
  but shortens the horizontal run across every cut corner, so the
  gradient is OVERSTATED on a switchback — the one shape a skin track is
  made of — and more of it is rejected by the check above. The four
  canonical tracks are all under the bound and stored whole, so the
  figures measured on them do not show this.
* A recording break, like the Backside one, is in the stored points for
  good. It can be rejected here; it cannot be repaired, and a rule that
  would repair it applies to new uploads only.

## The smoothing window stops at the leg's ends

A leg (``track.legs``) turns on a summit or a low point, so
a window reaching past it sums a descent with the climb behind it: the
first segment down from the Col de la Chaux drops 5.2 m in 25 m, about 12
degrees, and read 5.6 across the col. Each segment is therefore smoothed
only with segments of its own leg — the legs the routes feed sends
(``leg_wire.wire_legs`` over the terrain track). ``track_gradient_from``
and ``track_gradient_to`` name the window that was used, so a reader can
see which segments a figure stands on. A track with no legs keeps the
whole window.

## An unknown segment keeps its track figures

An unknown segment carries its reason, and ``angle_deg``, ``aspect_deg``,
``fall_line`` and ``roll_deg`` are None — an unknown is a reason, never a
zero. Its bearing and track gradient are NOT blanked: they are
measurements of the track rather than of the ground, and the terrain
model having no answer for the ground says nothing about which way the
skier was going.
"""

from __future__ import annotations

import math
from typing import Any

from track.bank import bank_angle_deg
from track.geo import initial_bearing_deg
from track.leg_wire import wire_legs
from track.passages import fall_line_alignment
from track.slope_samples import GAP_REASON, cumulative_distances, stride_distances
from track.slope_summary import segment_lengths_m
from track.terrain_heights import boundary_heights, terrain_points

# Half-width of the track-gradient smoothing window, in segments either
# side. Two: five segments, about 125 m on a 25 m stride — enough to take
# the spike out of a GPS elevation trace and short enough to keep a real
# 100 m steep step visible.
GRADIENT_WINDOW = 2

# How far a segment's raw track gradient may exceed its ground angle, in
# degrees, before it is rejected as not a measurement of the track.
#
# Five: a 2 m error in one boundary's elevation — ordinary for GPS, and
# the stored ground angle is itself an average over a 10 m window — tilts
# a 25 m segment by about 4.6 degrees. Measured on the four canonical
# tracks and the seeded Verbier track, 5 degrees rejects 4 to 29 segments
# a route (at most 5.6 %), including the Backside recording break; 2
# degrees rejects nearly twice as many, which is noise being thrown away
# as if it were a gap.
GRADIENT_TOLERANCE_DEG = 5.0

# Decimal places kept on a reported angle or bearing, matching the stored
# record's own precision (``track.slope_samples._ANGLE_PRECISION``).
_ANGLE_PRECISION = 1

# Decimal places kept on a reported distance, matching ``slope_summary``.
_LENGTH_PRECISION = 1

# The columns, in order. The CSV header and the page's table both read
# this, so the two cannot list different fields.
COLUMNS: tuple[str, ...] = (
    "i",
    "from_m",
    "length_m",
    "ele_from_m",
    "ele_to_m",
    "angle_deg",
    "aspect_deg",
    "bearing_deg",
    "track_gradient_deg",
    "track_gradient_rejected",
    "track_gradient_from",
    "track_gradient_to",
    "roll_deg",
    "fall_line",
    "unknown",
)


def terrain_detail(
    record: dict[str, Any] | None,
    points: list[list[float | None]] | None,
    *,
    gradient_window: int = GRADIENT_WINDOW,
    tolerance_deg: float = GRADIENT_TOLERANCE_DEG,
) -> list[dict[str, Any]] | None:
    """Return one row per segment of a stored slope record.

    Args:
        record: A ``Route.slope_samples`` (or ``Trip.slope_samples``)
            value, or None for a track that has never been sampled.
        points: The track the record was sampled from, as
            ``[[lon, lat, ele], …]``. Read only for its elevations, and
            only where the record carries no model height.
        gradient_window: Half-width of the track-gradient smoothing, in
            segments. 0 gives each accepted segment's raw gradient.
        tolerance_deg: How far a segment's raw gradient may exceed its
            ground angle before it is rejected.

    Returns:
        One dict per segment, in track order, keyed by ``COLUMNS``. Every
        figure that could not be derived is None. None overall when there
        is nothing to read — never sampled, or a record whose boundaries
        and segments do not pair up — the refusals ``route_passages``
        makes, for the same reason.

    """
    if not record:
        return None
    boundaries = record.get("points") or []
    segments = record.get("segments") or []
    if len(boundaries) != len(segments) + 1 or not segments:
        return None

    lengths = segment_lengths_m(record)
    elevations = _boundary_elevations(record, points or [], len(boundaries))
    rises: list[float | None] = [
        None if a is None or b is None else b - a
        for a, b in zip(elevations, elevations[1:], strict=False)
    ]
    rejected = [
        _steeper_than_ground(
            rises[index],
            lengths[index],
            _number(segment.get("angle_deg")),
            tolerance_deg,
        )
        for index, segment in enumerate(segments)
    ]
    accepted = [
        None if bad else rise for rise, bad in zip(rises, rejected, strict=True)
    ]
    windows = _gradient_windows(record, points or [], len(segments), gradient_window)
    gradients = _track_gradients(accepted, lengths, windows)

    rows: list[dict[str, Any]] = []
    from_m = 0.0
    for index, segment in enumerate(segments):
        angle_deg = _number(segment.get("angle_deg"))
        aspect_deg = (
            _number(segment.get("aspect_deg")) if angle_deg is not None else None
        )
        # (lat, lon), the house argument order — the record stores
        # GeoJSON axis order, so the pairs are swapped at the call.
        bearing_deg = initial_bearing_deg(
            boundaries[index][1],
            boundaries[index][0],
            boundaries[index + 1][1],
            boundaries[index + 1][0],
        )
        rows.append(
            {
                "i": index,
                "from_m": round(from_m, _LENGTH_PRECISION),
                "length_m": round(lengths[index], _LENGTH_PRECISION),
                "ele_from_m": _rounded(elevations[index]),
                "ele_to_m": _rounded(elevations[index + 1]),
                "angle_deg": angle_deg,
                "aspect_deg": aspect_deg,
                "bearing_deg": _rounded(bearing_deg),
                "track_gradient_deg": (
                    None if rejected[index] else _rounded(gradients[index])
                ),
                "track_gradient_rejected": rejected[index],
                "track_gradient_from": windows[index][0],
                "track_gradient_to": windows[index][1],
                "roll_deg": _rounded(
                    bank_angle_deg(angle_deg, aspect_deg, bearing_deg)
                ),
                "fall_line": fall_line_alignment(bearing_deg, aspect_deg),
                "unknown": segment.get("unknown"),
            }
        )
        from_m += lengths[index]
    return rows


def _boundary_elevations(
    record: dict[str, Any],
    points: list[list[float | None]],
    boundary_count: int,
) -> list[float | None]:
    """Return the elevation at each of the record's boundaries.

    ``terrain_heights.boundary_heights`` when the record carries model
    heights for these points (SNOW-1043) — the model's height at each
    boundary, with a run the model does not cover read from the track and
    rebased onto the model's datum, so a coverage edge is not a cliff. The
    track's own elevation throughout otherwise.

    Args:
        record: The stored record, read for its ``heights`` and
            ``stride_m``.
        points: The route's ``[lon, lat, ele]`` track.
        boundary_count: How many boundaries the record stores.

    Returns:
        One elevation per boundary. From the track, it is None where
        either stored point around it has no elevation, and None
        throughout when the walk cannot be repeated — no stride on the
        record (one written before the sampler stored it), or a re-walk
        that lands a different number of boundaries, which means these
        are not the points the record came from.

    """
    model = boundary_heights(points, record)
    if model is not None and len(model) == boundary_count:
        return model
    return _device_elevations(record, points, boundary_count)


def _device_elevations(
    record: dict[str, Any],
    points: list[list[float | None]],
    boundary_count: int,
) -> list[float | None]:
    """Return the TRACK's elevation at each of the record's boundaries.

    Args:
        record: The stored record, read for its ``stride_m``.
        points: The route's ``[lon, lat, ele]`` track.
        boundary_count: How many boundaries the record stores.

    Returns:
        One elevation per boundary, None where either stored point around
        it has no elevation, and all None when the walk cannot be
        repeated — see ``_boundary_elevations``.

    """
    missing: list[float | None] = [None] * boundary_count
    stride_m = record.get("stride_m")
    if not isinstance(stride_m, int | float) or stride_m <= 0:
        return missing
    cumulative = cumulative_distances(points)
    if not cumulative or cumulative[-1] <= 0:
        return missing
    targets = stride_distances(cumulative[-1], float(stride_m))
    if len(targets) != boundary_count:
        return missing
    return _interpolate_elevations(points, cumulative, targets)


def _interpolate_elevations(
    points: list[list[float | None]],
    cumulative: list[float],
    targets: list[float],
) -> list[float | None]:
    """Return the elevation at each along-track distance.

    Linear between the two stored points a target falls between, walked
    the way ``track.slope_samples._interpolate_along`` walks the coordinates so
    a target lands between the same pair of points in both.

    Args:
        points: The route's ``[lon, lat, ele]`` track.
        cumulative: Its cumulative distances.
        targets: Ascending along-track distances, in metres.

    Returns:
        One elevation per target, None where either neighbour has none.

    """
    result: list[float | None] = []
    leg = 0
    for target in targets:
        while leg < len(cumulative) - 2 and cumulative[leg + 1] < target:
            leg += 1
        start = _number(points[leg][2] if len(points[leg]) > 2 else None)
        end = _number(points[leg + 1][2] if len(points[leg + 1]) > 2 else None)
        if start is None or end is None:
            result.append(None)
            continue
        span = cumulative[leg + 1] - cumulative[leg]
        fraction = 0.0 if span <= 0 else (target - cumulative[leg]) / span
        fraction = min(max(fraction, 0.0), 1.0)
        result.append(start + (end - start) * fraction)
    return result


def _steeper_than_ground(
    rise_m: float | None,
    length_m: float,
    angle_deg: float | None,
    tolerance_deg: float,
) -> bool:
    """Return whether a segment's raw gradient is steeper than its ground.

    Args:
        rise_m: Height change across the segment, or None when unknown.
        length_m: Its along-track length.
        angle_deg: The stored ground angle, or None for an unknown segment.
        tolerance_deg: The allowance above the ground angle.

    Returns:
        True only when both figures exist and the track outruns the
        ground. An unknown segment, or one with no elevation, is never
        rejected: there is nothing to check it against.

    """
    if rise_m is None or angle_deg is None or length_m <= 0:
        return False
    return math.degrees(math.atan(abs(rise_m) / length_m)) > angle_deg + tolerance_deg


def _gradient_windows(
    record: dict[str, Any],
    points: list[list[float | None]],
    count: int,
    window: int,
) -> list[tuple[int, int]]:
    """Return the segments each segment's gradient is smoothed over.

    ``window`` segments either side, stopped at the track's ends and at
    the ends of the segment's own leg (see the module docstring).

    Args:
        record: The slope record.
        points: The track it was sampled from.
        count: The number of segments.
        window: Half-width of the smoothing, in segments.

    Returns:
        One ``(first, last)`` pair per segment, both inclusive.

    """
    bounds = [(0, count - 1)] * count
    for leg in wire_legs(terrain_points(points, record), record) or []:
        for index in range(leg["from"], min(leg["to"], count - 1) + 1):
            bounds[index] = (leg["from"], min(leg["to"], count - 1))
    return [
        (max(low, index - window), min(high, index + window))
        for index, (low, high) in enumerate(bounds)
    ]


def _track_gradients(
    rises: list[float | None],
    lengths: list[float],
    windows: list[tuple[int, int]],
) -> list[float | None]:
    """Return the smoothed, signed along-track gradient of each segment.

    Args:
        rises: One height change per segment, None where unknown or
            rejected — either way it contributes nothing to any window.
        lengths: One along-track length per segment, in metres.
        windows: The ``(first, last)`` segments each one is summed over.

    Returns:
        Degrees, positive climbing. None for a segment whose window holds
        no segment with a usable rise.

    """
    gradients: list[float | None] = []
    for index in range(len(lengths)):
        rise = 0.0
        run = 0.0
        for neighbour in range(windows[index][0], windows[index][1] + 1):
            neighbour_rise = rises[neighbour]
            if neighbour_rise is None:
                continue
            rise += neighbour_rise
            run += lengths[neighbour]
        gradients.append(math.degrees(math.atan2(rise, run)) if run > 0 else None)
    return gradients


def _number(value: Any) -> float | None:
    """Return a stored value as a float, or None when it is not a number.

    Args:
        value: One field of a stored segment or point.

    Returns:
        The float, or None.

    """
    return float(value) if isinstance(value, int | float) else None


def _rounded(value: float | None) -> float | None:
    """Round an angle to the record's precision, keeping None.

    Args:
        value: Degrees, or None.

    Returns:
        The rounded value, or None.

    """
    return None if value is None else round(value, _ANGLE_PRECISION)


def join_rows(parts: list[list[dict[str, Any]] | None]) -> list[dict[str, Any]]:
    """Return a kept line's rows, each stretch's own, joined (SNOW-1732).

    One row per segment of the joined record, so one row stands for each
    gap: no length, no height, no figure, and ``unknown`` set to
    ``slope_samples.GAP_REASON``. Each stretch's rows are numbered on and
    their ``from_m`` moved on by the kept metres before them; a gap adds
    none. Each stretch was smoothed on its own, so no gradient window
    reaches across a gap.

    Args:
        parts: Each stretch's ``terrain_detail`` answer, or None.

    Returns:
        The rows; empty when any stretch has none, as a line that was
        never walked has none.

    """
    if any(not rows for rows in parts):
        return []
    joined: list[dict[str, Any]] = []
    from_m = 0.0
    for rows in parts:
        if joined:
            gap = dict.fromkeys(COLUMNS)
            gap.update(
                {
                    "i": len(joined),
                    "from_m": round(from_m, _LENGTH_PRECISION),
                    "length_m": 0.0,
                    "track_gradient_rejected": None,
                    "unknown": GAP_REASON,
                }
            )
            joined.append(gap)
        offset = len(joined)
        for row in rows or []:
            joined.append(
                {
                    **row,
                    "i": row["i"] + offset,
                    "from_m": round(row["from_m"] + from_m, _LENGTH_PRECISION),
                    "track_gradient_from": _moved(row["track_gradient_from"], offset),
                    "track_gradient_to": _moved(row["track_gradient_to"], offset),
                }
            )
        from_m += sum(float(row["length_m"]) for row in rows or [])
    return joined


def _moved(index: Any, offset: int) -> Any:
    """Return a row index moved on by ``offset``; None stays None."""
    return index + offset if isinstance(index, int) else index
