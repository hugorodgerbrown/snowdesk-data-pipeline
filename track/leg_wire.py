"""
track/leg_wire.py — a route's legs as they go to a client.

SNOW-1018. ``track.legs.detect_legs`` cuts a route at its
transitions and answers in indices into ``Route.points``. The rail draws
the route's profile against the SLOPE record instead — the ``angles``
array the map already holds, one entry per 25 m segment — and the cursor
(``static/js/route_cursor_core.js``) is keyed on that array's index. So a
leg goes on the wire as two SAMPLE indices, never as two point indices.

**THE TWO INDEX SPACES ARE NOT THE SAME LENGTH, AND NOT PROPORTIONAL.**
The slope record is resampled on its own fixed stride
(``track.slope_samples.stride_distances``), while the stored points fall
wherever the recording device put them — every 4 m on one canonical
track and every 19 m on another, unevenly within each. A point index
copied across as a segment index would land on the wrong ground, and on
a long track run off the end of ``angles`` altogether. So each transition
is mapped by ALONG-TRACK DISTANCE: the transition point's distance down
the stored track, measured with the sampler's own
``cumulative_distances``, placed against the segment boundaries the
sampler's own ``stride_distances`` produced. Using the sampler's two
functions is what makes the two distance scales one scale.

## An unsampled route has legs too

A leg is a fact about the GEOMETRY — ``detect_legs`` reads nothing but
``Route.points`` — and so is the segment index space: the stride walk
above is a pure function of the track's length. So a route the sampler
has never visited is still cut into legs, in the indices its record WILL
have once it is sampled, and the client sizes its cursor from the legs
(the last ``to`` plus one) when there is no ``angles`` array to size it
from. Tying legs to ``slope`` would leave every unsampled route drawn as
one uncut profile, which reads as a route with no transitions — a claim,
and a false one.

Placed in its own module rather than inside ``slope_wire.compact_slope``
because it needs ``Route.points``, which ``compact_slope`` does not take —
and ``compact_slope`` has a second caller (the trip page) that has no use
for legs.

## The wire shape

``[{"i": 1, "from": 0, "to": 41, "climbing": true}, …]`` — ``from`` and
``to`` are the first and last segment of the leg, BOTH INCLUSIVE, so the
legs tile ``angles`` exactly: the first ``from`` is 0, the last ``to`` is
N − 1, and each ``from`` is the previous ``to`` plus one. Unlike
``Leg.start``/``Leg.end``, adjacent legs do not share a boundary here: a
segment is a stretch of ground and belongs to one leg, where a point is a
boundary and belongs to both.

Each leg also carries ``point_from`` and ``point_to`` (SNOW-1017): the
same leg in indices into the ``points`` this function was given, so the
map can slice the feature's own geometry into one line per leg. The routes
feed passes the terrain track (``terrain_heights.terrain_points``,
SNOW-1043), which is the list it also sends as the geometry, so the two
index spaces are one — the slope record's 25 m points are
absent on an unsampled route, and the stored points are what the flat
line has always drawn. These DO share a boundary, as ``Leg.start`` and
``Leg.end`` do: each leg's ``point_to`` is the next leg's ``point_from``,
the first ``point_from`` is the first leg's start and the last
``point_to`` the last leg's end, so the lines meet with no gap. A leg
dropped for collapsing to no segment hands its points to the span before
it, which is what the reset after the merge below does.

``[{"i": 1, "from": 0, "to": 41, "climbing": true,
"point_from": 0, "point_to": 212}, …]``
"""

from __future__ import annotations

import bisect
import logging
from typing import Any

from track.legs import detect_legs
from track.slope_samples import (
    SAMPLE_STRIDE_M,
    cumulative_distances,
    stride_distances,
)

logger = logging.getLogger(__name__)


def _segment_boundaries(
    total_m: float, samples: dict[str, Any], segment_count: int
) -> list[float]:
    """Return the along-track distance of each segment boundary.

    The sampler's own walk, re-run at the record's own ``stride_m`` over
    the track's own length. When that walk does not reproduce the stored
    segment count — a record written without a stride, or points that are
    not the ones the record was sampled from — the boundaries are spread
    evenly along the track instead, which is the same share-of-length
    convention the client uses to place a sample index on the profile.

    Args:
        total_m: The stored track's length in metres.
        samples: The stored slope record.
        segment_count: How many segments the record holds.

    Returns:
        ``segment_count + 1`` ascending distances from 0.0 to ``total_m``.

    """
    stride_m = samples.get("stride_m")
    if isinstance(stride_m, int | float) and stride_m > 0:
        boundaries = stride_distances(total_m, float(stride_m))
        if len(boundaries) == segment_count + 1:
            return boundaries
        logger.debug(
            "leg wire: stride walk gave %d boundaries for %d segments; "
            "placing legs by share of length",
            len(boundaries),
            segment_count,
        )
    return [total_m * index / segment_count for index in range(segment_count + 1)]


def nearest_boundary(boundaries: list[float], distance_m: float) -> int:
    """Return the index of the segment boundary nearest ``distance_m``.

    Nearest rather than the enclosing segment's start, so a transition
    that falls late in a segment hands that segment to the leg it mostly
    belongs to.

    Args:
        boundaries: Ascending boundary distances.
        distance_m: A distance along the track.

    Returns:
        An index into ``boundaries``.

    """
    position = bisect.bisect_left(boundaries, distance_m)
    if position <= 0:
        return 0
    if position >= len(boundaries):
        return len(boundaries) - 1
    before = distance_m - boundaries[position - 1]
    after = boundaries[position] - distance_m
    return position - 1 if before <= after else position


def wire_boundaries(total_m: float, samples: dict[str, Any] | None) -> list[float]:
    """Return the segment boundaries a wire range is indexed against.

    The record's own segments when it has any, placed by
    ``_segment_boundaries``; otherwise the stride walk the sampler WILL
    take at ``SAMPLE_STRIDE_M``, so an unsampled route is indexed as its
    record will be. Public because ``track.lift_wire`` (SNOW-994) indexes
    its lift ranges on the same boundaries the legs use.

    Args:
        total_m: The track's length in metres.
        samples: The row's ``slope_samples``, or None if never sampled.

    Returns:
        Ascending distances from 0.0 to ``total_m``; one entry (no
        segment) for a track too short to hold one.

    """
    segment_count = len((samples or {}).get("segments") or [])
    if segment_count:
        return _segment_boundaries(total_m, samples or {}, segment_count)
    return stride_distances(total_m, SAMPLE_STRIDE_M)


def wire_legs(
    points: list[list[float | None]], samples: dict[str, Any] | None
) -> list[dict[str, Any]] | None:
    """Return a route's legs in slope-sample indices, for the map's rail.

    A leg that collapses to no segment at all — two transitions inside one
    25 m stride — is dropped, and the neighbours it separated merge if
    they now read the same way, so coverage stays exact and contiguous and
    no two adjacent legs are both climbs or both descents.

    Args:
        points: The track the legs are cut from and indexed into —
            ``Route.points``, or the terrain track the feed sends as the
            geometry — ``[lon, lat, ele]`` in track order.
        samples: The row's ``slope_samples``, or None if never sampled.
            When None (or segment-less) the boundaries are the stride
            walk the sampler would take at ``SAMPLE_STRIDE_M``.

    Returns:
        ``[{"i", "from", "to", "climbing", "point_from", "point_to"}, …]``,
        or None when there is
        nothing to send: a track ``detect_legs`` finds no leg in, or one
        too short to hold a segment.

    """
    legs = detect_legs(points)
    if not legs:
        return None

    cumulative = cumulative_distances(points)
    boundaries = wire_boundaries(cumulative[-1], samples)
    segment_count = len(boundaries) - 1
    if segment_count == 0:
        return None

    # One cut per leg start: leg k covers segments cuts[k] .. cuts[k+1] - 1.
    cuts = [0]
    cuts.extend(nearest_boundary(boundaries, cumulative[leg.start]) for leg in legs[1:])
    cuts.append(segment_count)

    # [first segment, last segment, climbing, first point, last point].
    spans: list[list[Any]] = []
    for index, leg in enumerate(legs):
        first, last = cuts[index], cuts[index + 1] - 1
        if last < first:
            continue
        if spans and spans[-1][2] == leg.climbing:
            spans[-1][1] = last
            spans[-1][4] = leg.end
            continue
        spans.append([first, last, leg.climbing, leg.start, leg.end])

    # A dropped leg would otherwise leave a gap in the points: close every
    # seam onto the next span's start, and pin both ends to the track's.
    spans[0][3] = legs[0].start
    for span, following in zip(spans, spans[1:], strict=False):
        span[4] = following[3]
    spans[-1][4] = legs[-1].end

    return [
        {
            "i": number,
            "from": first,
            "to": last,
            "climbing": climbing,
            "point_from": point_from,
            "point_to": point_to,
        }
        for number, (first, last, climbing, point_from, point_to) in enumerate(
            spans, start=1
        )
    ]


def join_legs(
    parts: list[list[dict[str, Any]] | None],
    segment_offsets: list[int],
    point_offsets: list[int],
) -> list[dict[str, Any]]:
    """Return a kept line's legs, each stretch's own, re-indexed (SNOW-1732).

    No leg runs across a gap: each stretch is cut into its own legs, and
    they are moved on by the stretch's first segment and first vertex in
    the joined line, and numbered again from 1. The gap's segment belongs
    to no leg, and the last leg of one stretch ends on that stretch's last
    vertex, so no leg's line is drawn across a gap.

    Args:
        parts: Each stretch's ``wire_legs`` answer, or None.
        segment_offsets: Where each stretch's segments start.
        point_offsets: Where each stretch's vertices start.

    Returns:
        The legs, in track order.

    """
    joined: list[dict[str, Any]] = []
    for legs, segment_offset, point_offset in zip(
        parts, segment_offsets, point_offsets, strict=True
    ):
        for leg in legs or []:
            joined.append(
                {
                    **leg,
                    "i": len(joined) + 1,
                    "from": leg["from"] + segment_offset,
                    "to": leg["to"] + segment_offset,
                    "point_from": leg["point_from"] + point_offset,
                    "point_to": leg["point_to"] + point_offset,
                }
            )
    return joined
