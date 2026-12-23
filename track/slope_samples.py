"""
track/slope_samples.py — how steep the ground under a track is.

Walks a stored ``Route.points`` track at a fixed stride, asks
``track.terrain.sample_slope`` how steep the GROUND is at
the middle of each stride, and returns the record a Route, a Trip or a SkiTour stores as
``slope_samples``. Pure of Django (SNOW-1316): the caller loads the grid
(``track.terrain_grid.load_grid``) and stores what comes back.

**THE TERRAIN, NEVER THE TRACK.** ``Route.points`` already carries an
elevation per coordinate, so a gradient along the track is free arithmetic
— and it is the wrong number. A skin track zigzagging up a 38 degree face
rises about 15 degrees along its own length, and a rising traverse across
the same face rises near zero. Colouring either of those as gentle ground
is precisely the "the map said it was fine" failure the feature exists to
prevent, so nothing here reads the third ordinate of a point.

**AND THE HEIGHTS COME FROM THE MODEL TOO** (SNOW-1043). The record carries
the terrain model's height at every boundary, read with ``sample_height``
over the same coordinates the walk already placed. That is not the track's
third ordinate either: a stored elevation is whatever the recording
device's barometric altimeter said, and an altimeter drifts. On the Mont
Fort – Backside canonical tour the recorded height starts 139 m above the
ground and is 744 m above it 1.5 km later, while the skier is descending,
so every figure read off the device series — the profile, the legs, the
ascent and descent totals, the along-track gradient — inherits a climb
that never happened. ``track.terrain_heights`` is where the
readers put these heights back onto the track.

The record written to ``Route.slope_samples``::

    {
      "window_m": 10.0,
      "stride_m": 25.0,
      "grid": "snowdesk-terrain-5m-3035",
      "points":   [[lon, lat], …],                         # N + 1
      "segments": [{"angle_deg": 34.2, "aspect_deg": 105.3},
                   {"unknown": "outside_coverage"}, …],    # N
      "summary":  {"sampled_m": …, "surveyed_m": …, …},    # SNOW-961
      "heights":  [2834.6, null, …],                       # N + 1, SNOW-1043
      "steepest": [38.5, null, …]                          # N, SNOW-1728
    }

``heights`` pairs with ``points``: one terrain height per boundary, in
metres to one decimal, and ``null`` where the model has no answer — outside
its coverage, or a hole inside it. A null is per boundary and is permanent;
a reader falls back to the device's own elevation there. An OUTAGE during
the height pass is different, and omits the key entirely: a missing key
says "we could not look", which keeps the row a backfill candidate, where
a list of nulls would say "there is no ground here" for good.

``steepest`` pairs with ``segments``: the steepest ground within 40 m of
the segment's middle, in degrees (``track.terrain_msa``), which is what the
risk marks rate. It is written only when the caller passes the tileset's
template, as saved routes alone do. ``null`` means the tileset has no figure
there, and an outage omits the key, both on the ``heights`` rule.

A record sampled before SNOW-1066 may also carry a ``cruxes`` list and a
``crux`` flag on some segments (SNOW-911). Nothing writes or reads them
any more — where the dangerous ground is is the daily avalanche terrain
layer's question (SNOW-979) — and they are left in place rather than
migrated away.

``summary`` is the track in figures — how much of it is steep, how steep
it gets, how much went unsurveyed — written here because this is the only
place the exact segment lengths exist, and read by every surface that
quotes a number back to the user. Its shape and the reason it is stored
rather than derived on each read are in
``track.slope_summary``.

``points`` and ``segments`` share endpoints: N + 1 coordinates bound N
segments, so consecutive segments are not each given their own copy of the
coordinate between them. On a 15 km tour that is 600 coordinates rather
than 1,200, and the saving is real because the whole record has to travel
to the map and sit in the offline cache.

**SAMPLE POINTS ARE NOT STORED POINTS.** The stride interpolates along the
track, so a sample coordinate usually falls between two of ``Route.points``
and the segment geometry is independent of it. That is why ``points`` is
part of the record at all rather than being recoverable from the route.

**A SEGMENT'S ANGLE IS SAMPLED AT ITS MIDDLE**, not at either end. One
sample per segment, and the one that is most representative of the ground
the segment actually crosses: an end-sampled segment would take its colour
from a point it only touches, and would have to choose between its two
ends to do it.

Aspect is carried per segment even though nothing renders it yet. It comes
free with the angle (``sample_slope`` computes both from the same kernel),
and SNOW-839 needs it to score a route against a bulletin's aspect bands —
re-sampling a whole route later to recover a figure we already had would be
a second pass over the tile origin for nothing.

All three of ``TerrainUnknown``'s reasons are preserved per segment even
though the map collapses them to one dashed treatment, per that module's
contract that a reason is never reduced to a null.

**A KEPT LINE WITH GAPS IS WALKED STRETCH BY STRETCH** (SNOW-1732). Given
``breaks``, each stretch is walked on its own and the records joined
(``join_records``): one ``{"unknown": "gap"}`` segment stands between two
stretches, so the record keeps its N + 1 to N pairing, and its
``breaks`` names the boundary each later stretch starts on.
``split_record`` gives each reader its stretch's part back.

**AN ALL-UNAVAILABLE RESULT IS NOT STORED.** ``UNAVAILABLE`` is ours and is
transient — an unreachable tile origin answers it for every point on a
track. Writing that out would be a record that says nothing about the
ground AND would take the row out of the backfill command's candidate set,
which selects on the field being null. So a sampling run that learned
nothing leaves the field as it found it.

**AND IT IS NOT WAITED OUT.** The walk gives up the moment an outage is
confirmed rather than at the end. A failure is deliberately not memoised
by ``terrain.py`` — an outage has to be retried, not cached — so without
this every midpoint on a long track re-attempts the same dead tiles at the
transport's full timeout, which on a production task worker is minutes of
a shared worker spent to reach the same "learned nothing" answer. See
``_UNAVAILABLE_RUN_LIMIT``.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from typing import Any

from track.geo import haversine_m
from track.slope_summary import summarise
from track.stretches import clean_breaks, split
from track.terrain import (
    TerrainSlope,
    TerrainUnknown,
    sample_height,
    sample_slope,
)
from track.terrain_grid import TerrainGrid
from track.terrain_msa import sample_steepest

logger = logging.getLogger(__name__)

# One figure, or the reason there is none.
_Reading = tuple[float | None, TerrainUnknown | None]

# How far apart the samples are taken, in metres along the track.
#
# Decided with the ticket rather than derived. 25 m is about the length of
# ground a skier commits to at a time, and it is fine enough to catch the
# single steep roll in an otherwise gentle valley — the thing the 10 m
# raster's averaging already threatens to hide. Halving it would double
# both the tile reads and the payload for detail the eye cannot separate on
# a line a few pixels wide.
SAMPLE_STRIDE_M = 25.0

# Decimal places kept on a stored angle or bearing.
#
# One. The gradient comes off a 10 m analysis window over a 5 m grid, so
# the tenth of a degree is already past what the source can support and the
# second would be noise with a byte cost on every segment of every route.
_ANGLE_PRECISION = 1

# Decimal places kept on a stored terrain height. One: the grid stores
# heights in whole decimetres at best, and the cell is 5 m across, so a
# finer figure would be precision the source never had.
_HEIGHT_PRECISION = 1

# Decimal places kept on a stored sample coordinate. Six is about 0.1 m at
# these latitudes — far finer than the 5 m cell the sample came from, and
# it keeps a coordinate to a fixed, short length in the JSON.
_COORDINATE_PRECISION = 6

# How many UNAVAILABLE answers IN A ROW end the walk.
#
# Three. One or two are a blip — a single tile the origin failed to serve,
# on a track whose other 130 samples are fine — and aborting on those would
# throw away a run that was about to store good data. Three consecutive is
# the origin being down, and every remaining midpoint would spend the
# transport's full timeout to be told so again: a 15 km track is 600
# samples, which at a 10 s timeout is over an hour of a task worker for an
# answer already known after the third.
#
# CONSECUTIVE, not cumulative, and the counter resets on ANY other result.
# ``OUTSIDE_COVERAGE`` and ``NO_DATA`` are answers about the ground rather
# than failures to reach it, so they break a run exactly as an angle does —
# a track along the coverage edge must not read as an outage.
_UNAVAILABLE_RUN_LIMIT = 3


def build_slope_samples(
    points: list[list[float | None]],
    label: str,
    *,
    grid: TerrainGrid | None,
    msa_template: str | None = None,
    breaks: Sequence[int] | None = None,
) -> dict[str, Any] | None:
    """Sample the terrain along a track, stretch by stretch, and return the record.

    A line with no gap is walked whole (``_walk``). A kept line with gaps
    (SNOW-1732) is walked one stretch at a time and the records joined
    (``join_records``): no stride runs across a gap, so no segment is
    sampled on ground nobody kept.

    Args:
        points: The stored track, as ``[lon, lat, ele]`` triples.
        label: How the caller names this track in a log line.
        grid: The loaded grid definition, or None.
        msa_template: The MSA40 tileset's XYZ template, or None.
        breaks: The line's breaks (``track.stretches``), or None.

    Returns:
        ``_walk``'s record, or the joined record; None when any stretch
        learned nothing, so the row stays a candidate for the next walk.

    """
    cleaned = clean_breaks(list(breaks or ()), len(points))
    if not cleaned:
        return _walk(points, label, grid=grid, msa_template=msa_template)
    records: list[dict[str, Any]] = []
    for number, stretch in enumerate(split(points, cleaned), start=1):
        record = _walk(
            stretch,
            f"{label} stretch {number}",
            grid=grid,
            msa_template=msa_template,
        )
        if record is None:
            return None
        records.append(record)
    return join_records(records)


def _walk(
    points: list[list[float | None]],
    label: str,
    *,
    grid: TerrainGrid | None,
    msa_template: str | None = None,
) -> dict[str, Any] | None:
    """Sample the terrain along a track and return the record for it.

    Pure of the database: takes a stored track, returns what should be
    stored beside it, and writes nothing. Takes the POINTS rather than the
    row holding them, because a ``Trip`` snapshots the same track and is
    sampled by the same walk (SNOW-962) — and because the points are the
    whole of the input, so a signature naming a model would be claiming a
    dependency this function does not have.

    ``apps.routes.services.slope_segments`` saves a route's result, and
    the ingest SAC render (``track.sac.walk_tour``) shares this function,
    so no two paths can produce differently-shaped records.

    NEVER RAISES for a data problem, because ``sample_slope`` does not —
    every failure to answer arrives as a reason on a segment.

    Args:
        points: The stored track, as ``[lon, lat, ele]`` triples.
        label: How the caller names this track in a log line, e.g.
            ``"route pk=12"``. Never a coordinate — no log line in this
            module carries one (SNOW-718/732).
        grid: The loaded grid definition, or None when it could not be
            loaded, which stores nothing.
        msa_template: The MSA40 tileset's XYZ template, to add the
            ``steepest`` key; None, or empty, reads none of it.

    Returns:
        The record described in the module docstring, or None when there
        is nothing worth storing: a track too short to hold one segment,
        a run in which the tile origin answered nothing at all, or one
        abandoned part-way because it had (see the module docstring on
        ``UNAVAILABLE``).

    """
    if grid is None:
        # No definition means no sample can succeed, so this is the
        # all-unavailable case reached before doing any work.
        logger.warning(
            "slope sampling: terrain grid unavailable, %s left unsampled",
            label,
        )
        return None

    cumulative = cumulative_distances(points)
    if not cumulative or cumulative[-1] <= 0:
        return None

    boundaries = stride_distances(cumulative[-1], SAMPLE_STRIDE_M)
    if len(boundaries) < 2:
        return None
    midpoints = [
        (boundaries[index] + boundaries[index + 1]) / 2
        for index in range(len(boundaries) - 1)
    ]

    coordinates = _interpolate_along(points, cumulative, boundaries)

    # A loop rather than a comprehension, for the short-circuit below: the
    # run of consecutive failures has to be counted AS the walk proceeds,
    # because the whole point is not to finish it.
    segments: list[dict[str, Any]] = []
    unavailable_run = 0
    middles = _interpolate_along(points, cumulative, midpoints)
    for longitude, latitude in middles:
        segment = _segment_record(sample_slope(grid, latitude, longitude))
        segments.append(segment)
        if segment.get("unknown") != TerrainUnknown.UNAVAILABLE:
            unavailable_run = 0
            continue
        unavailable_run += 1
        if unavailable_run >= _UNAVAILABLE_RUN_LIMIT:
            # Same outcome as the all-unavailable branch below — the field
            # is left null for the backfill to retry — reached in seconds
            # instead of minutes. Logged separately because the two say
            # different things to an operator: this one is an origin that
            # went down, and it names the route and nothing else (no
            # coordinate ever reaches a log line — SNOW-718/732).
            logger.warning(
                "slope sampling: %d consecutive unavailable samples, %s "
                "abandoned unsampled",
                unavailable_run,
                label,
            )
            return None

    # Still needed with the short-circuit above: a route short enough to
    # hold fewer than _UNAVAILABLE_RUN_LIMIT segments can be entirely
    # unavailable without ever reaching it.
    if all(
        segment.get("unknown") == TerrainUnknown.UNAVAILABLE for segment in segments
    ):
        logger.warning(
            "slope sampling: every sample was unavailable, %s left unsampled",
            label,
        )
        return None

    record: dict[str, Any] = {
        "window_m": grid.default_analysis_window_m,
        "stride_m": SAMPLE_STRIDE_M,
        "grid": grid.grid,
        "points": [
            [
                round(longitude, _COORDINATE_PRECISION),
                round(latitude, _COORDINATE_PRECISION),
            ]
            for longitude, latitude in coordinates
        ],
        "segments": segments,
    }

    # SNOW-1043: the model's height at every boundary. After the walk so
    # an aborted walk pays for none of it, and with an omitted key on an
    # outage. The tiles are the ones the walk has just read, so this is
    # mostly cache hits rather than a second pass over the origin.
    record.update(_height_record(grid, coordinates, label))
    record.update(_steepest_record(msa_template, middles, label))
    record["summary"] = _walk_summary(boundaries, segments)
    return record


def _height_record(
    grid: TerrainGrid, coordinates: list[tuple[float, float]], label: str
) -> dict[str, Any]:
    """Return the ``heights`` key for a walked track, or no key at all.

    Args:
        grid: The loaded grid definition.
        coordinates: Every segment boundary, as ``(longitude, latitude)``.
        label: How the caller names this track in a log line.

    Returns:
        ``{"heights": [...]}`` — one entry per boundary, metres or None —
        when every boundary was answered, and an EMPTY DICT when the
        origin could not be reached for any of them.

    """

    def read(latitude: float, longitude: float) -> _Reading:
        """Read one boundary's height."""
        answer = sample_height(grid, latitude, longitude)
        if answer.height_m is None:
            return None, answer.unknown
        return round(answer.height_m, _HEIGHT_PRECISION), None

    heights = _read_all(coordinates, read, "height", label)
    return {} if heights is None else {"heights": heights}


def _steepest_record(
    template: str | None, midpoints: list[tuple[float, float]], label: str
) -> dict[str, Any]:
    """Return the ``steepest`` key for a walked track, or no key at all.

    Args:
        template: The MSA40 tileset's XYZ template; None or empty reads none.
        midpoints: Every segment's middle, as ``(longitude, latitude)`` —
            where its angle was sampled.
        label: How the caller names this track in a log line.

    Returns:
        ``{"steepest": [...]}`` — one entry per segment, degrees or None —
        when every segment was answered, else an EMPTY DICT.

    """
    if not template:
        return {}

    def read(latitude: float, longitude: float) -> _Reading:
        """Read one segment's steepest ground."""
        answer = sample_steepest(template, latitude, longitude)
        return answer.degrees, answer.unknown

    steepest = _read_all(midpoints, read, "steepest-ground", label)
    return {} if steepest is None else {"steepest": steepest}


def _read_all(
    coordinates: list[tuple[float, float]],
    read: Callable[[float, float], _Reading],
    what: str,
    label: str,
) -> list[float | None] | None:
    """Read one figure at every coordinate, or give the pass up.

    **ONE UNAVAILABLE ANSWER VOIDS THE PASS**: a ``null`` in the list is
    a permanent statement that there is no figure there, and filing an
    outage under it would keep the fallback at that place for good. Three
    in a row end the pass early, on ``_UNAVAILABLE_RUN_LIMIT``'s arithmetic.

    Args:
        coordinates: Where to read, as ``(longitude, latitude)``.
        read: Reads one place, given ``(latitude, longitude)``.
        what: What is being read, for the log line.
        label: How the caller names this track in a log line.

    Returns:
        One figure or None per coordinate, or None for the whole list when
        any of them went unanswered.

    """
    figures: list[float | None] = []
    unavailable = unavailable_run = 0
    for longitude, latitude in coordinates:
        figure, unknown = read(latitude, longitude)
        figures.append(figure)
        if unknown != TerrainUnknown.UNAVAILABLE:
            unavailable_run = 0
            continue
        unavailable += 1
        unavailable_run += 1
        if unavailable_run >= _UNAVAILABLE_RUN_LIMIT:
            break
    if not unavailable:
        return figures
    logger.warning(
        "%s sampling: %d unavailable sample(s), %s stored without them",
        what,
        unavailable,
        label,
    )
    return None


def _walk_summary(
    boundaries: list[float], segments: list[dict[str, Any]]
) -> dict[str, Any]:
    """Return the figures for a completed walk (SNOW-961).

    Computed here rather than by a reader because this is the only place
    the EXACT segment lengths exist: ``boundaries`` is the along-track
    walk, so a delta between consecutive entries is the ground a segment
    actually covers. A later reader has only the boundary coordinates and
    has to measure the chord between them instead — see
    ``track.slope_summary``.

    Args:
        boundaries: The along-track distance of every segment boundary.
        segments: The per-segment records, one per gap between them.

    Returns:
        The summary. Never None: the two arguments pair by construction —
        the walk builds one segment per boundary gap — so ``summarise``
        declining would be a programming error in this module rather than
        a fact about the track, and storing an empty summary for it would
        state a track of zero metres.

    """
    lengths_m = [
        boundaries[index + 1] - boundaries[index]
        for index in range(len(boundaries) - 1)
    ]
    summary = summarise(segments, lengths_m)
    if summary is None:  # pragma: no cover — the two pair by construction
        raise ValueError(
            f"slope walk produced {len(segments)} segment(s) for "
            f"{len(lengths_m)} boundary gap(s)"
        )
    return summary


#: The reason the segment standing for a gap carries (SNOW-1732). Not one of
#: ``TerrainUnknown``'s: the ground there was never asked about, because
#: nobody kept it.
GAP_REASON = "gap"


def join_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Return one stored record for a kept line walked stretch by stretch.

    SNOW-1732. The stretches' boundaries are concatenated, and ONE segment
    stands between each pair of stretches, ``{"unknown": "gap"}``, so the
    record keeps its ``N + 1`` boundaries to ``N`` segments and every
    reader that checks that pairing still reads it. ``breaks`` says which
    boundary starts each stretch after the first; the gap segment is the
    one just before it. ``heights`` are concatenated (a boundary each);
    ``steepest`` pairs with the segments and holds null at a gap; each is
    kept only when every stretch has it. The ``summary`` is worked out
    again over the real segments, with their exact lengths: a gap adds
    nothing to it.

    Args:
        records: One ``_walk`` record per stretch, in order.

    Returns:
        The joined record; the one record itself when there is one.

    """
    if len(records) == 1:
        return records[0]
    first = records[0]
    breaks: list[int] = []
    segments: list[dict[str, Any]] = []
    total = 0
    for record in records:
        if total:
            breaks.append(total)
            segments.append({"unknown": GAP_REASON})
        segments.extend(record["segments"])
        total += len(record["points"])
    joined: dict[str, Any] = {
        "window_m": first.get("window_m"),
        "stride_m": first.get("stride_m"),
        "grid": first.get("grid"),
        "points": [point for record in records for point in record["points"]],
        "segments": segments,
        "breaks": breaks,
    }
    if all(isinstance(record.get("heights"), list) for record in records):
        joined["heights"] = [h for record in records for h in record["heights"]]
    if all(isinstance(record.get("steepest"), list) for record in records):
        joined["steepest"] = _with_gaps([record["steepest"] for record in records])
    summary = summarise(
        [segment for record in records for segment in record["segments"]],
        [length for record in records for length in segment_lengths_of(record)],
    )
    if summary is not None:
        joined["summary"] = summary
    return joined


def _with_gaps(parts: list[list[Any]]) -> list[Any]:
    """Return per-segment lists joined, a null standing for each gap."""
    joined: list[Any] = []
    for index, part in enumerate(parts):
        if index:
            joined.append(None)
        joined.extend(part)
    return joined


def segment_lengths_of(record: dict[str, Any]) -> list[float]:
    """Return one walked stretch's exact segment lengths, in metres.

    The stride walk over the stretch's own length, as ``_walk_summary``
    measures it; a record that does not repeat the walk (no stride) is
    measured along its boundary chords instead.

    Args:
        record: One stretch's record.

    Returns:
        One length per segment.

    """
    boundaries = record.get("points") or []
    cumulative = cumulative_distances(boundaries)  # type: ignore[arg-type]
    stride_m = record.get("stride_m")
    count = len(record.get("segments") or [])
    if cumulative and isinstance(stride_m, int | float) and stride_m > 0:
        walk = stride_distances(cumulative[-1], float(stride_m))
        if len(walk) == count + 1:
            return [walk[index + 1] - walk[index] for index in range(count)]
    if len(cumulative) == count + 1:
        return [cumulative[index + 1] - cumulative[index] for index in range(count)]
    return [0.0] * count


def split_record(
    record: dict[str, Any] | None, stretch_count: int
) -> list[dict[str, Any] | None]:
    """Return a stored record as one record per stretch (SNOW-1732).

    ``join_records`` undone: each stretch's boundaries, segments,
    ``heights`` and ``steepest``, with the walk's own ``stride_m``,
    ``window_m`` and ``grid``. The summary is the whole line's, so it is
    left out of the parts.

    Args:
        record: A stored record, or None.
        stretch_count: How many stretches the line holds now.

    Returns:
        ``stretch_count`` records. A record whose own ``breaks`` do not
        describe that many stretches was walked along another line, and
        answers None for every stretch, as an unwalked line does.

    """
    if not record:
        return [None] * stretch_count
    own = record.get("breaks") or []
    if len(own) + 1 != stretch_count:
        return [None] * stretch_count
    if not own:
        return [record]
    points = record.get("points") or []
    segments = record.get("segments") or []
    heights = record.get("heights")
    steepest = record.get("steepest")
    edges = [0, *own, len(points)]
    parts: list[dict[str, Any] | None] = []
    for index in range(len(edges) - 1):
        start, end = edges[index], edges[index + 1]
        # Segment k lies between boundaries k and k + 1, so this stretch's
        # are ``start .. end - 2``; segment ``end - 1`` is the gap.
        part: dict[str, Any] = {
            "window_m": record.get("window_m"),
            "stride_m": record.get("stride_m"),
            "grid": record.get("grid"),
            "points": points[start:end],
            "segments": segments[start : end - 1],
        }
        if isinstance(heights, list):
            part["heights"] = heights[start:end]
        if isinstance(steepest, list):
            part["steepest"] = steepest[start : end - 1]
        parts.append(part)
    return parts


def stride_distances(total_m: float, stride_m: float) -> list[float]:
    """Return the along-track distance of every segment boundary.

    The whole stride walk, and the only place its one rule lives. The
    first boundary is the track's start and the last is its end, so the
    boundaries span the track and never stop short of it.

    **THE TRAILING STUB IS ABSORBED, NOT APPENDED.** A track whose length
    is not a whole number of strides would otherwise end in a segment of
    whatever remainder was left — possibly centimetres, painted a colour
    the eye reads as a real stretch of ground, and sampled at a midpoint
    that is effectively the track's last metre. So a remainder under half
    a stride REPLACES the last whole-stride boundary rather than following
    it, which bounds every segment to between half and one and a half
    strides.

    Args:
        total_m: The track's full length in metres.
        stride_m: Distance along the track between boundaries, in metres.

    Returns:
        Ascending distances starting at 0.0 and ending at ``total_m``; a
        single ``[0.0]`` for a track with no length, which holds no
        segment.

    """
    if total_m <= 0:
        return [0.0]

    whole_strides = int(total_m // stride_m)
    boundaries = [index * stride_m for index in range(whole_strides + 1)]
    if len(boundaries) > 1 and total_m - boundaries[-1] < stride_m / 2:
        boundaries[-1] = total_m
    else:
        boundaries.append(total_m)
    return boundaries


def stride_coordinates(
    points: list[list[float | None]], stride_m: float
) -> list[tuple[float, float]]:
    """Walk a stored track and return a coordinate every ``stride_m``.

    ``stride_distances`` decides where the boundaries fall; this places
    them on the track. Separated so the rule can be tested without a
    track and the interpolation without a stride.

    Args:
        points: The stored track as ``[[lon, lat, ele], …]``. The
            elevation is ignored — see the module docstring.
        stride_m: Distance along the track between coordinates, in metres.

    Returns:
        ``(lon, lat)`` pairs, start first. Empty for a track of fewer than
        two points; a single pair for a track with no length at all, which
        the caller discards as holding no segment.

    """
    cumulative = cumulative_distances(points)
    if not cumulative:
        return []

    boundaries = stride_distances(cumulative[-1], stride_m)
    if len(boundaries) < 2:
        return [_coordinate(points[0])]
    return _interpolate_along(points, cumulative, boundaries)


def _segment_record(slope: TerrainSlope) -> dict[str, Any]:
    """Turn one terrain sample into the segment's stored record.

    Args:
        slope: What ``sample_slope`` answered for the segment's midpoint.

    Returns:
        Either ``{"angle_deg": …, "aspect_deg": …}`` or
        ``{"unknown": "<reason>"}`` — never both, and never a null angle,
        so a reader cannot mistake one for the other.

    """
    if slope.angle_deg is None:
        # Branched on the ANGLE rather than on the reason, which is what
        # narrows the type for the return below. The two are equivalent:
        # TerrainSlope.__post_init__ rejects a result carrying neither or
        # both, so no angle means exactly one named reason.
        return {"unknown": str(slope.unknown)}
    return {
        "angle_deg": round(slope.angle_deg, _ANGLE_PRECISION),
        # None on exactly level ground, which faces nowhere — see
        # TerrainSlope.aspect_deg. Not an unknown: the angle is known.
        "aspect_deg": (
            None
            if slope.aspect_deg is None
            else round(slope.aspect_deg, _ANGLE_PRECISION)
        ),
    }


def cumulative_distances(
    points: list[list[float | None]], breaks: Sequence[int] | None = None
) -> list[float]:
    """Return the along-track distance of each stored point.

    Public because ``track.terrain_detail`` (SNOW-1020) is
    its second caller: it re-walks the same track to find each segment
    boundary's elevation, and the boundaries only line up with the stored
    ones if both walks measure the track with this one function.

    SNOW-1732: a gap (``breaks``) is not ground, so the pair across one
    adds nothing: the first point after a gap is as far along the kept
    line as the last point before it.

    Args:
        points: The stored track as ``[[lon, lat, ele], …]``.
        breaks: The line's breaks (``track.stretches``), or None.

    Returns:
        One distance per point, starting at 0.0 — empty for a track of
        fewer than two points, which has nothing to walk.

    """
    if not points or len(points) < 2:
        return []

    gaps = set(breaks or ())
    distances = [0.0]
    for index, (previous, current) in enumerate(
        zip(points, points[1:], strict=False), start=1
    ):
        if index in gaps:
            distances.append(distances[-1])
            continue
        start_lon, start_lat = _coordinate(previous)
        end_lon, end_lat = _coordinate(current)
        # (lat, lon), the house argument order — the stored points are
        # (lon, lat, ele), so the pair is swapped at the call.
        distances.append(
            distances[-1] + haversine_m(start_lat, start_lon, end_lat, end_lon)
        )
    return distances


def _interpolate_along(
    points: list[list[float | None]],
    cumulative: list[float],
    targets: list[float],
) -> list[tuple[float, float]]:
    """Return the coordinate at each along-track distance.

    Linear in longitude and latitude between the two stored points a
    target falls between. That is a straight line in the projection rather
    than a great circle, and over one leg of a simplified ski track — tens
    to a few hundred metres — the difference is far under the 5 m cell the
    result is sampled against.

    ``targets`` must be ascending, which lets one pass over the track
    answer all of them.

    Args:
        points: The stored track as ``[[lon, lat, ele], …]``.
        cumulative: That track's cumulative leg distances.
        targets: Ascending along-track distances, in metres.

    Returns:
        One ``(lon, lat)`` pair per target.

    """
    result: list[tuple[float, float]] = []
    leg = 0
    for target in targets:
        while leg < len(cumulative) - 2 and cumulative[leg + 1] < target:
            leg += 1
        span = cumulative[leg + 1] - cumulative[leg]
        # A zero-length leg (two identical stored points) has no direction
        # to walk along, so the target lands on its start.
        fraction = 0.0 if span <= 0 else (target - cumulative[leg]) / span
        fraction = min(max(fraction, 0.0), 1.0)
        start_lon, start_lat = _coordinate(points[leg])
        end_lon, end_lat = _coordinate(points[leg + 1])
        result.append(
            (
                start_lon + (end_lon - start_lon) * fraction,
                start_lat + (end_lat - start_lat) * fraction,
            )
        )
    return result


def _coordinate(point: list[float | None]) -> tuple[float, float]:
    """Return one stored point's ``(lon, lat)``, dropping its elevation.

    Args:
        point: One entry of ``Route.points`` — ``[lon, lat, ele]``, where
            the elevation may be null.

    Returns:
        The longitude and latitude.

    """
    # The ``or 0.0`` is for the type checker, not for real data: only the
    # THIRD ordinate is ever null (Route.points' help_text), and 0.0 is
    # its own truthiness fallback so a genuine zero coordinate survives.
    return float(point[0] or 0.0), float(point[1] or 0.0)
