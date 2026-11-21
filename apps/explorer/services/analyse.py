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
   The terrain model covers Switzerland only; elsewhere it answers None
   and the device's own heights are drawn.
3. ``track.render.build_track_render`` — the geometry, the legs and the
   climb figures. No lift rides: those are SNOW-1545's.

The track's bounds are then checked against the map's supported area
(``apps.regions.services.basemap_tiles.SUPPORTED_AREA_BOUNDS``). A track
that leaves it is still drawn, and flagged.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from apps.regions.services.basemap_tiles import SUPPORTED_AREA_BOUNDS
from apps.routes.services.drawn import MAX_DRAWN_DISTANCE_M
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.routes.services.slope_segments import build_slope_samples
from track.render import build_track_render
from track.timing import strip_time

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
            ``max_bounds`` and ``outside_supported_area``.

    """

    name: str
    distance_m: float
    ascent_m: float | None
    descent_m: float | None
    outside_supported_area: bool
    payload: dict[str, Any]

    @property
    def distance_km(self) -> float:
        """Return the track's length in kilometres, to one decimal place."""
        return round(self.distance_m / 1000, 1)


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


def _route_feature(parsed: ParsedRoute, render: dict[str, Any]) -> dict[str, Any]:
    """Return the track as the route Feature the shared drawing reads.

    The shape ``apps.trips.views._trip_map_payload`` sends for a trip: the
    render's terrain geometry, and its ``slope`` and ``legs`` only when it
    has them, because the drawing and the profile read their presence.

    Args:
        parsed: The parsed file.
        render: Its ``build_track_render`` record.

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
            **{key: render[key] for key in ("slope", "legs") if key in render},
        },
    }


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
            "route": _route_feature(parsed, render),
            "bounds": parsed.bounds,
            "max_bounds": list(SUPPORTED_AREA_BOUNDS),
            "outside_supported_area": outside,
        },
    )
