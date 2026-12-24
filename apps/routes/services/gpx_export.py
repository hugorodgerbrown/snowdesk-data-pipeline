"""
apps/routes/services/gpx_export.py — a stored route, back out as a .gpx file.

SNOW-988. ``apps.routes.services.gpx`` reads a GPX file into a ``Route``;
this is the other direction, and it exists because a stored route is a JSON
column. Reading one means a shell, and getting it into anything that
understands tracks — a mapping tool, a design session, another developer's
machine — means hand-writing a converter, which is exactly what happened
the week this was written.

**A RECONSTITUTION, NEVER THE ORIGINAL.** The uploaded ``.gpx`` is parsed
and discarded at ingest and no copy survives
(``docs/decisions/gpx-uploads-are-parsed-not-stored.md``), so what comes
back out is built from what was kept. Up to three things differ from the
file that went in, and the document says so in its own ``<desc>`` rather
than leaving a reader to discover them:

* **Per-point ``<time>`` only for a timed route** (SNOW-751). A route
  uploaded since SNOW-751 from a fully timed file stores each point's own
  time as ``t``, seconds since ``started_at``, and every ``<trkpt>`` gets
  ``started_at + t`` back — so the export uploads again as a timed route.
  An older route stores only the recording's two ends (``started_at`` /
  ``finished_at``), so they go in ``<metadata>`` and no track point
  carries a stamp. Interpolating a time per point from the span would be
  inventing a pace the recording never had — the same refusal
  ``Route.duration``'s docstring makes about moving time.
* **The geometry may be the SIMPLIFIED track.** Above
  ``gpx.MAX_POINTS`` the stored line has been thinned, and
  ``source_point_count`` (when known) says by how much. The ``<desc>``
  carries both figures so a reader can tell a 894-point recording from a
  894-point remnant of 30,000.
* **The totals are the full-resolution ones.** ``distance_m``,
  ``ascent_m`` and ``descent_m`` were measured before simplification, so
  re-deriving them from the emitted track gives slightly smaller numbers.
  They are not written into the file at all: GPX has no standard place for
  them, and a reader who recomputes should get the track's own figures
  rather than a mix.

**Elevation is omitted per point, not defaulted.** ``ele`` is ``None``
wherever the source had no ``<ele>``, and such a point is emitted without
the element. Writing a zero would put a track at sea level; writing the
neighbouring value would invent terrain. This mirrors what
``elevation_profile_core.js`` does on the same nulls — break the line
rather than bridge it.

**An edited route says so** (SNOW-1536). Once its owner has removed its
start or its end, the stored points are a cut of what was stored at
upload, so the "simplified from N in the source file" claim would compare
the kept part with the whole file. The ``<desc>`` says it was edited, how
many of the points stored at upload were kept, and states the source
count against those, not against the cut.

**A kept line with gaps is one ``<trkseg>`` per stretch** (SNOW-1732), so
nothing reading the file joins the two ends of a gap.

**A tour exports as a route does** (SNOW-1562). A tour is a ``Trip``
carrying the recorded fields a Route carries (``track_render.Recording``),
so the same document is built for it, named for the trip and described as
a tour; it has no ``source`` and is read as an upload.

Everything here is pure: it takes a ``Route`` or a tour and returns a
string. Nothing writes to disk, and the admin action that calls it streams
the result.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

# ``escape`` is a pure string function — it replaces &, < and > and parses
# nothing. The defusedxml rule fires on any ``xml.*`` import because the
# PARSERS in that package are XXE-vulnerable; this module only ever WRITES
# XML, and there is no document here to attack. Same suppression, for the
# same reason, as the type-only import in ``apps.routes.services.gpx``.
# nosemgrep: python.lang.security.use-defused-xml.use-defused-xml
from xml.sax.saxutils import escape

from apps.routes.services.track_render import Recording, recording_label
from track.stretches import clean_breaks, split

if TYPE_CHECKING:
    from datetime import datetime

logger = logging.getLogger(__name__)

# Coordinate precision, in decimal places. Six is ~0.1 m at these
# latitudes — finer than any consumer GPS, and the precision
# ``Route.points`` already holds, so rounding here loses nothing that
# survived ingest.
_COORD_DP = 6

# Elevation precision. One place matches what the parser stores; a metre is
# already below the vertical accuracy of the devices that record these.
_ELE_DP = 1

_CREATOR = "Snowdesk route export"

_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def _timestamp(value: "datetime | None") -> str:
    """Render a datetime as a GPX UTC stamp, or "" when it is absent.

    Args:
        value: A tz-aware datetime, or None.

    Returns:
        The formatted stamp, or "" when there is nothing to format.

    """
    if value is None:
        return ""
    return value.strftime(_TIME_FORMAT)


def _is_timed(route: Recording) -> bool:
    """Return whether every stored point carries its own time (SNOW-751).

    Args:
        route: The route being exported.

    Returns:
        True when ``started_at`` is known and every point has a ``t``.

    """
    return route.started_at is not None and all(
        len(point) > 3 and point[3] is not None for point in route.points
    )


def _edited_parts(
    route: Recording, original: dict[str, Any], *, timed: bool
) -> list[str]:
    """Return the ``<desc>`` sentences an upload its owner cut adds (SNOW-1536).

    Args:
        route: The edited route.
        original: Its ``Route.original``.
        timed: Whether its kept points carry their own time (SNOW-751).

    Returns:
        How much of the stored track was kept, then what its times are.

    """
    parts = [
        f"Edited in Snowdesk: its owner removed its start or its end, "
        f"keeping {route.point_count} of the {int(original['point_count'])} "
        "points stored at upload."
    ]
    if timed:
        # SNOW-751: the kept points were re-based, so started_at is the
        # first kept point's own time and every <time> is still true.
        parts.append("Its times start at the first point kept.")
    elif original.get("started_at"):
        parts.append(
            "The recording's start and finish times are left out: they "
            "are not known for the part kept."
        )
    return parts


def _describe(route: Recording) -> str:
    """Return the ``<desc>`` text that keeps the file from passing as the upload.

    Three claims, each of which a reader would otherwise have to know from
    the codebase: where it came from, that the original is gone, and how
    many coordinates were thinned to reach the stored track. An untimed
    route adds a fourth: that its points carry no time.

    Args:
        route: The route being exported.

    Returns:
        The description text, unescaped.

    """
    # SNOW-1536: the owner removed its start or its end in the app. A route
    # restored to the whole line keeps its ``original`` but is the upload
    # again, so it is described as one. Imported here, as terrain_points is
    # below: the edit service imports the models this module sits beside.
    from apps.routes.services.edits import is_trimmed  # noqa: PLC0415

    original = route.original if is_trimmed(route) else None
    edited = original is not None
    edited_note = " Its owner has since removed its start or its end." if edited else ""
    # A tour has no ``source``: it was an upload (SNOW-1562).
    source = getattr(route, "source", "GPX")
    noun = "route" if hasattr(route, "source") else "tour"
    if source == "SKI_TOUR":
        # SNOW-1278: a copy of an SAC tour's line, credited to its source.
        sac_uuid = getattr(route, "ski_tour_uuid", None)
        return (
            f"Copied in Snowdesk (route {route.uuid}) from SAC ski tour "
            f"{sac_uuid}, as swisstopo publishes it (© swisstopo). "
            "Heights are the terrain model's wherever it covers the route; "
            f"there are no recorded heights or timestamps.{edited_note}"
        )
    if source == "DRAWN":
        # SNOW-1255: there was never a file, so the upload's three claims do
        # not apply. What a reader needs instead is where the heights came
        # from — the points carry none of their own.
        return (
            f"Drawn on the map in Snowdesk (route {route.uuid}): "
            f"{route.point_count} waypoints joined by straight lines. Heights "
            "are the terrain model's wherever it covers the route; there are "
            f"no recorded heights or timestamps.{edited_note}"
        )
    parts = [
        f"Reconstituted from Snowdesk stored points ({noun} {route.uuid}).",
        "The uploaded file was parsed and discarded at ingest; this is not it.",
    ]
    stored_count = route.point_count
    timed = _is_timed(route)
    source_count = route.source_point_count
    if original is not None:
        # The source count describes the points stored at upload, which the
        # original holds (a cut clears the row's own, SNOW-1536); the kept
        # part is said to be a part of them.
        stored_count = int(original["point_count"])
        source_count = original.get("source_point_count")
        parts += _edited_parts(route, original, timed=timed)
    if source_count is None:
        parts.append(
            f"{stored_count} points stored; the source count was not "
            "recorded for this route."
        )
    elif source_count > stored_count:
        parts.append(
            f"{stored_count} points stored, simplified from "
            f"{source_count} in the source file."
        )
    else:
        parts.append(
            f"{stored_count} points, the source file's own count — not simplified."
        )
    if not timed:
        parts.append("Per-point timestamps are not stored and are absent here.")
    return " ".join(parts)


def _export_segments(route: Recording) -> list[list[list[float | None]]]:
    """Return the points to write for one route, one list per ``<trkseg>``.

    SNOW-1732: a kept line with gaps is written one track segment per
    stretch, so a reader draws no line across a gap and counts no length
    or climb over it. A line with no gap is one segment, as before.

    Args:
        route: The route being exported.

    Returns:
        One point list per stretch.

    """
    points = _export_points(route)
    breaks = clean_breaks(getattr(route, "breaks", None), len(route.points))
    if not breaks:
        return [points]
    if points is route.points:
        return split(points, breaks)
    # A drawn line's terrain track has more vertices than its stored
    # points: built again stretch by stretch.
    from track.terrain_heights import terrain_stretches  # noqa: PLC0415 — see _export_points

    return terrain_stretches(route.points, route.slope_samples, breaks)


def _export_points(route: Recording) -> list[list[float | None]]:
    """Return the points to write for one route.

    An upload's stored points, verbatim — the reconstitution this module's
    header describes. A DRAWN route's terrain track instead (SNOW-1255): its
    stored waypoints carry no height and are joined by straight lines that
    may be kilometres long, so a watch reading them would draw a flat line
    between two dots. The terrain track is the same line densified at the
    sampler's 25 m boundaries with the model's height on every point — the
    geometry the map itself draws — and falls back to the waypoints when the
    route has not been sampled or lies outside the model's coverage.

    Args:
        route: The route being exported.

    Returns:
        ``[lon, lat, ele]`` points, ``ele`` possibly None.

    """
    # A tour's copy has no recorded heights either (SNOW-1278).
    if getattr(route, "source", "GPX") not in ("DRAWN", "SKI_TOUR"):
        stored: list[list[float | None]] = route.points
        return stored
    # Imported here: terrain_heights imports the slope sampler, which
    # imports the models this module is imported beside.
    from track.terrain_heights import terrain_points  # noqa: PLC0415

    return terrain_points(route.points, route.slope_samples)


def build_gpx(route: Recording) -> str:
    """Render one stored route as a GPX 1.1 document.

    Args:
        route: The route to export. Its ``points`` are emitted verbatim,
            in the order stored.

    Returns:
        The GPX document as a string, ready to be encoded UTF-8.

    """
    label = recording_label(route) or f"route-{route.uuid}"
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<gpx version="1.1" creator="{escape(_CREATOR)}"',
        '     xmlns="http://www.topografix.com/GPX/1/1"',
        '     xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"',
        '     xsi:schemaLocation="http://www.topografix.com/GPX/1/1'
        ' http://www.topografix.com/GPX/1/1/gpx.xsd">',
        "  <metadata>",
        f"    <name>{escape(label)}</name>",
        f"    <desc>{escape(_describe(route))}</desc>",
    ]

    started = _timestamp(route.started_at)
    if started:
        lines.append(f"    <time>{started}</time>")

    bounds = route.bounds or []
    if len(bounds) == 4:
        lines.append(
            f'    <bounds minlat="{bounds[1]}" minlon="{bounds[0]}"'
            f' maxlat="{bounds[3]}" maxlon="{bounds[2]}"/>'
        )

    lines += [
        "  </metadata>",
        "  <trk>",
        f"    <name>{escape(label)}</name>",
    ]

    # SNOW-751: a timed route's points carry their own time back out.
    started_at = route.started_at if _is_timed(route) else None
    for segment in _export_segments(route):
        lines.append("    <trkseg>")
        lines.extend(_trkpt(point, started_at) for point in segment)
        lines.append("    </trkseg>")

    lines += [
        "  </trk>",
        "</gpx>",
        "",
    ]
    return "\n".join(lines)


def _trkpt(point: list[float | None], started_at: "datetime | None") -> str:
    """Return one ``<trkpt>`` line.

    Args:
        point: ``[lon, lat, ele]`` or, timed, ``[lon, lat, ele, t]``.
        started_at: The route's start, for a timed route; else None.

    Returns:
        The element, indented.

    """
    lon, lat = point[0], point[1]
    ele = point[2] if len(point) > 2 else None
    head = f'      <trkpt lat="{lat:.{_COORD_DP}f}" lon="{lon:.{_COORD_DP}f}">'
    body = "" if ele is None else f"<ele>{ele:.{_ELE_DP}f}</ele>"
    offset = point[3] if len(point) > 3 else None
    if started_at is not None and offset is not None:
        moment = started_at + timedelta(seconds=float(offset))
        body += f"<time>{_timestamp(moment)}</time>"
    return f"{head}{body}</trkpt>"


def gpx_filename(route: Recording) -> str:
    """Return a filesystem-safe download name for one route's export.

    Built from the route's own label so a staff member downloading several
    can tell them apart, and reduced to characters that survive every
    platform's download handling. Falls back to the uuid when the label
    reduces to nothing — an all-emoji route name is not a filename.

    Args:
        route: The route being exported.

    Returns:
        A name ending in ``.gpx``.

    """
    label = recording_label(route)
    safe = "".join(
        character if character.isalnum() or character in "-_" else "-"
        for character in label
    ).strip("-")
    while "--" in safe:
        safe = safe.replace("--", "-")
    if not safe:
        safe = f"route-{route.uuid}"
    return f"{safe[:80]}.gpx"
