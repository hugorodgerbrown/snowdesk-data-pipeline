"""
apps/explorer/services/analyse.py — one GPX file, analysed in memory (SNOW-1540).

The explorer's whole server side: raw ``.gpx`` bytes in, the payload its
map and profile draw out. Nothing is saved — no file, no ``Route``, no row
of any kind — per ``docs/decisions/gpx-uploads-are-parsed-not-stored.md``,
which the explorer takes one step further: the derived track is dropped
too, once the response is rendered.

The steps are the ones a saved route goes through, reused rather than
copied, so a file draws on the explorer exactly as it would once saved:

1. ``apps.routes.services.gpx.parse_gpx`` — defusedxml, so an XXE or
   entity-bomb payload is a ``GPXParseError`` like any other bad file.
2. ``apps.routes.services.slope_segments.build_slope_samples`` — the
   terrain walk, on the request path as ``route_draw_preview`` runs it.
   The terrain model covers the Alps (SNOW-1459); where it has no
   survey it answers None and the device's own heights are drawn.
3. ``track.render.build_track_render`` — the geometry, the legs, the
   climb figures and, on a recorded day, the lift rides (SNOW-1545),
   placed on the timed points by ``lift_ranges_of`` as an upload's are,
   so the climb they made is left out of the ascent.
4. SNOW-1545: ``track.timing_summary.timing_summary`` — the total and
   moving time and the stops — and ``track.day_breakdown.day_breakdown``,
   the day cut into lift, climb, descent and stop rows, each climb and
   descent with its speed (``track.speeds``). An untimed file has no
   summary, and its rows are its legs alone, with no time.

The route Feature carries ``lift_ranges`` and ``timing_summary`` as a
saved route's does, so the shared drawing and profile draw the lifts in
teal and a pause mark at each stop. The payload carries the rows, in the
profile's segment indices and the map's vertex indices, for the
breakdown's highlight.

The breakdown is then cut into legs
(``apps.explorer.services.legs.simplify``): a stop folds into the leg it
interrupts, like joins like, and a climb or descent of under 50 m joins
its neighbour. Each leg is numbered in the day's order ("Leg 3").

The track's bounds are then checked against the map's supported area
(``apps.regions.services.basemap_tiles.SUPPORTED_AREA_BOUNDS``). A track
that leaves it is still drawn, and flagged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from apps.core.durations import split_hours_minutes
from apps.explorer.services.legs import simplify
from apps.regions.services.basemap_tiles import SUPPORTED_AREA_BOUNDS
from apps.routes.services.drawn import MAX_DRAWN_DISTANCE_M
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.routes.services.slope_segments import build_slope_samples
from apps.routes.services.track_render import lift_ranges_of
from track.day_breakdown import day_breakdown
from track.render import build_track_render
from track.speeds import day_speeds, row_speed
from track.timing import strip_time
from track.timing_summary import timing_summary

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Analysis:
    """One analysed GPX file.

    Attributes:
        name: The name the file carries, or "" when it names none.
        distance_m: The full-resolution track's length.
        ascent_m: The climb, from the terrain model where it covers the
            track and the file's own heights elsewhere; None when neither
            is known.
        descent_m: The descent, on the same rule.
        outside_supported_area: True when the track leaves the map's
            supported area.
        payload: What the page's ``json_script`` carries for the map and
            the profile: ``route`` (a LineString Feature), ``bounds``,
            ``max_bounds``, ``outside_supported_area``, and (SNOW-1545)
            ``timed`` and ``breakdown``, the rows.
        timed: SNOW-1545 — whether the file carried times, so lifts,
            stops, moving time and speeds could be read.
        breakdown: The day's rows (``track.day_breakdown``), each with
            its ``speed`` (``track.speeds.row_speed``) and its
            ``duration_hm``, ``moving_hm`` and ``distance_km`` for display.
        day: The day's summary figures: ``rides`` (how many lift rows),
            ``lift_gain_m``, ``total_hm`` and ``moving_hm``
            (``split_hours_minutes``), ``ascent_m_per_h`` and
            ``descent_km_per_h``. Empty for an untimed file.
        started_at: When the recording started, or None for an untimed
            file; the day header's date.
        start: The track's first point, ``(lon, lat)``, which the view
            names the day after (``apps.explorer.services.place``).

    """

    name: str
    distance_m: float
    ascent_m: float | None
    descent_m: float | None
    outside_supported_area: bool
    payload: dict[str, Any]
    timed: bool = False
    breakdown: tuple[dict[str, Any], ...] = ()
    day: dict[str, Any] | None = None
    started_at: datetime | None = None
    start: tuple[float, float] | None = None

    @property
    def distance_km(self) -> float:
        """Return the track's length in kilometres, to one decimal place."""
        return round(self.distance_m / 1000, 1)

    @property
    def descents(self) -> int:
        """Return how many descent rows the day has, for the day header."""
        return sum(1 for row in self.breakdown if row["kind"] == "descent")

    @property
    def legs(self) -> list[tuple[int, dict[str, Any]]]:
        """Return the legs a visitor can select, each with its payload index.

        The breakdown holds legs only (``legs.simplify`` folds the stops
        in). The index is the row's place in the payload's ``breakdown``,
        which the page's script reads off each leg card.
        """
        return list(enumerate(self.breakdown))


def outside_supported_area(bounds: list[float]) -> bool:
    """Return whether a track's bbox leaves the map's supported area.

    Any part outside counts: the map will not pan there, so a track that
    crosses the edge cannot be seen whole.

    Args:
        bounds: The track's ``[min_lon, min_lat, max_lon, max_lat]``.

    Returns:
        True unless the bbox lies wholly inside ``SUPPORTED_AREA_BOUNDS``.

    """
    west, south, east, north = SUPPORTED_AREA_BOUNDS
    min_lon, min_lat, max_lon, max_lat = bounds
    return not (
        west <= min_lon and max_lon <= east and south <= min_lat and max_lat <= north
    )


def _route_feature(
    parsed: ParsedRoute,
    render: dict[str, Any],
    summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the track as the route Feature the shared drawing reads.

    The shape ``apps.trips.views._trip_map_payload`` sends for a trip: the
    render's terrain geometry, and its ``slope``, ``legs`` and (SNOW-1545)
    ``lift_ranges`` only when it has them, because the drawing and the
    profile read their presence; and a recorded day's ``timing_summary``,
    whose stops the profile marks, as the route panel's Feature carries it.

    Args:
        parsed: The parsed file.
        render: Its ``build_track_render`` record.
        summary: Its ``timing_summary``, or None for an untimed file.

    Returns:
        A GeoJSON LineString Feature.

    """
    return {
        "type": "Feature",
        "geometry": {"type": "LineString", "coordinates": render["geometry"]},
        "properties": {
            "distance_m": parsed.distance_m,
            "ascent_m": render["ascent_m"],
            "descent_m": render["descent_m"],
            **{
                key: render[key]
                for key in ("slope", "legs", "lift_ranges")
                if key in render
            },
            **({"timing_summary": summary} if summary is not None else {}),
        },
    }


def _hm(seconds: int | None) -> dict[str, str] | None:
    """Return a span in seconds split for display ("0h06m"), or None.

    Args:
        seconds: The span, or None when unknown.

    Returns:
        ``apps.core.durations.split_hours_minutes``'s answer, and None for
        a span that rounds to no minute: the breakdown shows "—" for it,
        never "0h00m".

    """
    if seconds is None:
        return None
    split = split_hours_minutes(timedelta(seconds=seconds))
    if split == {"hours": "0", "minutes": "00"}:
        return None
    return split


def _day(rows: list[dict[str, Any]], summary: dict[str, Any]) -> dict[str, Any]:
    """Return a recorded day's summary figures, for the day summary card.

    Args:
        rows: The day's breakdown rows.
        summary: Its ``timing_summary``.

    Returns:
        The ``Analysis.day`` mapping.

    """
    lifts = [row for row in rows if row["kind"] == "lift"]
    return {
        "rides": len(lifts),
        "lift_gain_m": round(sum(row["ascent_m"] or 0.0 for row in lifts)),
        "total_hm": _hm(summary["total_s"]),
        "moving_hm": _hm(summary["moving_s"]),
        **day_speeds(rows),
    }


def _numbered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return the legs, each numbered in the day's order ("Leg 3").

    One count through the day, whatever the kind (Hugo, 23 Nov 2026):
    numbering each kind on its own read "Lift 1, Descent 2, Climb 2".

    Args:
        rows: The day's legs, in order.

    Returns:
        The same rows, each with a ``number``, 1 for the first.

    """
    return [{**row, "number": i} for i, row in enumerate(rows, start=1)]


def _start(parsed: ParsedRoute) -> tuple[float, float] | None:
    """Return the track's first point, ``(lon, lat)``, or None with no points.

    Args:
        parsed: The parsed file.

    Returns:
        Its first point's longitude and latitude.

    """
    if not parsed.points:
        return None
    lon, lat = parsed.points[0][0], parsed.points[0][1]
    if lon is None or lat is None:
        return None
    return (float(lon), float(lat))


def should_sample(parsed: ParsedRoute, *, outside: bool) -> bool:
    """Return whether the terrain sampler may run on this track.

    The sampler allocates a boundary every 25 m of track before it looks
    at terrain coverage, so its cost follows the track's length, not its
    point count. ``parse_gpx`` bounds only the points, and a small file
    whose points leap across the Alps would allocate tens of millions of
    boundaries on this anonymous request path. A track longer than the
    drawn-route budget (``MAX_DRAWN_DISTANCE_M``, the same bound
    ``route_draw_preview`` keeps), or wholly outside the supported area
    where there is no terrain model, is drawn from the device's own
    heights instead.

    Args:
        parsed: The parsed file.
        outside: Whether the track lies wholly outside the supported area.

    Returns:
        True when sampling is bounded and can find terrain.

    """
    return not outside and parsed.distance_m <= MAX_DRAWN_DISTANCE_M


def analyse_gpx(raw: bytes) -> Analysis:
    """Analyse one uploaded GPX file, writing nothing.

    Args:
        raw: The file's bytes.

    Returns:
        The analysis.

    Raises:
        GPXParseError: When the bytes are not a GPX file with a usable
            track (``parse_gpx``).

    """
    parsed = parse_gpx(raw)
    outside = outside_supported_area(parsed.bounds)
    slope_samples = (
        build_slope_samples(parsed.points, "explorer upload")
        if should_sample(parsed, outside=outside)
        else None
    )
    render = build_track_render(
        strip_time(parsed.points),
        slope_samples,
        ascent_m=parsed.ascent_m,
        descent_m=parsed.descent_m,
        # SNOW-1545: placed on the timed points, before ``strip_time``
        # takes their clock away, as an upload's are.
        lifts=lift_ranges_of(parsed.points, parsed.timing) or None,
    )
    summary = timing_summary(parsed.points, parsed.timing)
    rows = _numbered(
        [
            {
                **row,
                "speed": row_speed(row),
                "duration_hm": _hm(row["duration_s"]),
                "moving_hm": _hm(row["moving_s"]),
                "distance_km": round(row["distance_m"] / 1000, 1),
            }
            for row in simplify(
                day_breakdown(
                    parsed.points,
                    render,
                    samples=slope_samples,
                    timing=parsed.timing,
                    summary=summary,
                )
            )
        ]
    )
    logger.info(
        "Explorer analysed a track: points=%s sampled=%s outside=%s",
        parsed.point_count,
        slope_samples is not None,
        outside,
    )
    return Analysis(
        name=parsed.name,
        distance_m=parsed.distance_m,
        ascent_m=render["ascent_m"],
        descent_m=render["descent_m"],
        outside_supported_area=outside,
        payload={
            "route": _route_feature(parsed, render, summary),
            "bounds": parsed.bounds,
            "max_bounds": list(SUPPORTED_AREA_BOUNDS),
            "outside_supported_area": outside,
            "timed": summary is not None,
            "breakdown": [_wire_row(row) for row in rows],
        },
        timed=summary is not None,
        breakdown=tuple(rows),
        day=_day(rows, summary) if summary is not None else None,
        started_at=parsed.started_at,
        start=_start(parsed),
    )


#: What the page's script reads off a row to highlight it: the two index
#: pairs, and a stop's place.
_WIRE_ROW_KEYS = (
    "kind",
    "from",
    "to",
    "point_from",
    "point_to",
    "lon",
    "lat",
    "along_m",
)


def _wire_row(row: dict[str, Any]) -> dict[str, Any]:
    """Return the part of a breakdown row the page's script reads.

    Args:
        row: A breakdown row.

    Returns:
        Its kind, its segment and vertex indices and, for a stop, its
        anchor and metres.

    """
    return {key: row[key] for key in _WIRE_ROW_KEYS if key in row}
