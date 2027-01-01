"""
apps/mcp_server/trip_tools.py — planning a trip with Claude, turn by turn (SNOW-1512).

Four tools on the public catalogue, so a skier can ask Claude for
"something near Verbier on Saturday", narrow it ("under 1,200 m", "less
north-facing", "Sunday instead"), book one and change it, all from a chat:

* ``find_trip_options`` — **reads the actor.** A short list of SAC tours and
  the skier's own saved routes near a place, each with that day's danger
  for every region it crosses, its exposure — how much of its steep ground
  falls inside the bulletin's problem aspects and heights
  (``apps.trips.services.exposure``) — the forecast, the ascent and the
  time. Narrowing is a repeat call: the tool keeps no state, and a changed
  date recomputes the danger, the exposure and the forecast.
* ``create_trip`` — **writes**, and needs the ``trips`` scope. Books one
  option for a day and a meeting time.
* ``update_trip`` — **writes**, and needs the ``trips`` scope. Moves a trip
  the skier organises to another day, time or meeting point, or renames it.
* ``my_trips`` — **reads the actor.** The skier's upcoming trips, organised
  and joined.

**Limits reorder, never filter** (``docs/decisions/location-first-
information-model.md``). The list is ordered by limits first (options that
keep to them lead), then least problem terrain (an option whose exposure is
not known follows those whose exposure is), then distance (SNOW-1793). An
option that breaks a maximum ascent, a maximum time or aspects to avoid says
which limit and by how much; no option leaves the list, each call states the
order (``changes``) and suggests a next question (``next_question``).

**A tour's forecast comes from tour height** (SNOW-1793,
``docs/decisions/tour-forecasts-prefer-a-point-at-tour-height.md``): the
nearest forecast point between 2,000 and 3,000 m within 10 km of the start,
else the nearest point; the answer names it and its height.

**A downhill-only route says so**: climbing no more than
``DESCENT_ONLY_MAX_ASCENT_M`` while dropping at least
``DESCENT_ONLY_MIN_DESCENT_M``, its line gives the descent, not "↑0 m".

**Writes follow the ops resort tools** (``apps.mcp_server.resort_tools``):
``commit`` is required and has no default. A preview validates the change
and returns what it would write, writing nothing; Claude shows it and
commits only after the skier says yes. A trip is made through
``apps.trips.services.trips``, exactly as the Plan page makes one, and no
share link is minted: inviting the group stays the trip page's job.

Every result carries a short ``summary`` (the text a phone shows) and the
links that matter: the trip page, the SAC guide, the Plan page.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from django.conf import settings
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.mcp_server import resolvers
from apps.mcp_server.tools import ToolError, ToolSpec
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.point_match import regions_for_points
from apps.regions.services.track_regions import REGION_STRIDE_M
from apps.routes.models import Route, SkiTour
from apps.routes.services.routes import RouteLimitReached
from apps.routes.services.ski_tours import (
    localised,
    sac_time_seconds,
    save_ski_tour,
    summits,
    tour_points,
    tour_title,
)
from apps.trips.models import Trip
from apps.trips.services import exposure as exposure_service, trips as trip_service
from apps.trips.services.plan_days import trip_dangers
from apps.weather.services.nearest import nearest_forecasts
from apps.weather.services.weather_display import build_point_forecast_panel
from track import sac
from track.geo import OCTANTS, haversine_km
from track.render import is_current
from track.slope_samples import stride_coordinates

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.ingest.public import TerrainRule
    from apps.weather.services.weather_display import ForecastPanelDay

logger = logging.getLogger(__name__)

#: How far from the place an option may start, as a box's half-width.
SEARCH_RADIUS_KM: float = 15.0
#: Most options a call lists, and most of them the skier's own routes.
MAX_OPTIONS: int = 8
MAX_OWN_ROUTES: int = 4

#: A tour's forecast point: the nearest in this height band within this
#: distance of the start, else the nearest (SNOW-1793).
FORECAST_BAND_M: tuple[float, float] = (2000.0, 3000.0)
FORECAST_BAND_RADIUS_KM: float = 10.0
#: A route that climbs no more than this and drops at least this is a
#: descent (SNOW-1793).
DESCENT_ONLY_MAX_ASCENT_M: float = 50.0
DESCENT_ONLY_MIN_DESCENT_M: float = 100.0

_KM_PER_DEGREE = 111.32
_TRIPS_SCOPE = "trips"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _site_url(path: str) -> str:
    """Return ``path`` as an absolute URL on this site."""
    return f"{settings.SITE_BASE_URL.rstrip('/')}{path}"


def _trip_url(trip: Trip) -> str:
    """Return the absolute URL of a trip's own page."""
    return _site_url(reverse("trips:detail", args=[trip.uuid]))


def _hours_label(seconds: int | None) -> str | None:
    """Return a duration as the app writes one, ``"4 h 05"``, or None."""
    if seconds is None:
        return None
    hours, minutes = divmod(round(seconds / 60), 60)
    if not hours:
        return f"{minutes} min"
    return f"{hours} h {minutes:02d}" if minutes else f"{hours} h"


def _day_label(day: dt.date) -> str:
    """Return a day as a phone reads it, ``"Sat 14 Mar"``."""
    return day.strftime("%a %-d %b")


def _commit(arguments: dict[str, Any]) -> bool:
    """Return the required boolean ``commit`` argument.

    Raises:
        ToolError: ``commit`` is missing or not a boolean.

    """
    value = arguments.get("commit")
    if not isinstance(value, bool):
        raise ToolError("'commit' is required: false to preview, true to write.")
    return value


def _optional_str(arguments: dict[str, Any], key: str) -> str | None:
    """Return a stripped optional string argument, or None when absent.

    Raises:
        ToolError: The value is present but not a string.

    """
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be a string.")
    return value.strip()


def _optional_number(arguments: dict[str, Any], key: str) -> float | None:
    """Return a positive optional number argument, or None when absent.

    Raises:
        ToolError: The value is present but not a positive number.

    """
    value = arguments.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value <= 0:
        raise ToolError(f"'{key}' must be a positive number.")
    return float(value)


def _day(value: Any, key: str, today: dt.date) -> dt.date:
    """Parse an ISO date that must be today or later.

    Raises:
        ToolError: Not a ``YYYY-MM-DD`` string, or a day already past.

    """
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be a YYYY-MM-DD date.")
    try:
        day = dt.date.fromisoformat(value)
    except ValueError as exc:
        raise ToolError(f"'{key}' is not a valid YYYY-MM-DD date: {value!r}.") from exc
    if day < today:
        raise ToolError(f"'{key}' is in the past: pick today or a day after it.")
    return day


def _time(value: Any, key: str) -> dt.time:
    """Parse a wall-clock ``HH:MM`` time.

    Raises:
        ToolError: Not an ``HH:MM`` string.

    """
    if not isinstance(value, str):
        raise ToolError(f"'{key}' must be an HH:MM time.")
    try:
        parsed = dt.time.fromisoformat(value.strip())
    except ValueError as exc:
        raise ToolError(f"'{key}' is not a valid HH:MM time: {value!r}.") from exc
    return parsed.replace(second=0, microsecond=0)


def _uuid(value: Any, key: str) -> uuid.UUID:
    """Parse a uuid argument.

    Raises:
        ToolError: Not a uuid string.

    """
    if not isinstance(value, str):
        raise ToolError(f"'{key}' is required and must be a uuid.")
    try:
        return uuid.UUID(value.strip())
    except ValueError as exc:
        raise ToolError(f"'{key}' is not a uuid: {value!r}.") from exc


def _meeting(arguments: dict[str, Any]) -> tuple[float, float] | None:
    """Return the meeting point as ``(latitude, longitude)``, or None.

    Raises:
        ToolError: Only one of the pair is given, or either is out of range.

    """
    latitude = arguments.get("meeting_latitude")
    longitude = arguments.get("meeting_longitude")
    if latitude is None and longitude is None:
        return None
    for key, value, bound in (
        ("meeting_latitude", latitude, 90),
        ("meeting_longitude", longitude, 180),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, int | float)
            or not -bound <= value <= bound
        ):
            raise ToolError(
                "'meeting_latitude' and 'meeting_longitude' go together, "
                f"each a number; '{key}' must be within ±{bound}."
            )
    return float(latitude), float(longitude)  # type: ignore[arg-type]


def _aspects(arguments: dict[str, Any]) -> list[int]:
    """Return the aspects to avoid as octant indices, N=0 … NW=7.

    Raises:
        ToolError: Not a list of compass octant names.

    """
    value = arguments.get("avoid_aspects")
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(a, str) for a in value):
        raise ToolError("'avoid_aspects' must be a list such as ['N', 'NE', 'NW'].")
    wanted = [a.strip().upper() for a in value]
    unknown = [a for a in wanted if a not in OCTANTS]
    if unknown:
        raise ToolError(
            f"'avoid_aspects' takes {', '.join(OCTANTS)}; not {', '.join(unknown)}."
        )
    return sorted({OCTANTS.index(a) for a in wanted})


# ---------------------------------------------------------------------------
# find_trip_options
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Place:
    """Where the skier asked about.

    Attributes:
        name: The place's name, as matched.
        latitude: Its latitude.
        longitude: Its longitude.

    """

    name: str
    latitude: float
    longitude: float

    def box(self) -> tuple[float, float, float, float]:
        """Return ``(west, south, east, north)`` ``SEARCH_RADIUS_KM`` around it."""
        dlat = SEARCH_RADIUS_KM / _KM_PER_DEGREE
        dlon = SEARCH_RADIUS_KM / (
            _KM_PER_DEGREE * max(math.cos(math.radians(self.latitude)), 0.01)
        )
        return (
            self.longitude - dlon,
            self.latitude - dlat,
            self.longitude + dlon,
            self.latitude + dlat,
        )


def _region_place(region: MicroRegion) -> Place:
    """Return a region as a place, at its centre.

    Raises:
        ToolError: The region has no centre to search around.

    """
    centre = region.centre_point()
    if centre is None:
        raise ToolError(f"{region.name} has no centre to search around.")
    return Place(region.name, *centre)


def resolve_place(place: str | None, region_id: str | None) -> Place:
    """Find the point to search around, from a place name or a region id.

    A resort's own pin when the name matches a resort; a region's centre
    otherwise.

    Args:
        place: A free-text place name, e.g. "Verbier".
        region_id: An exact region id, e.g. "CH-4115".

    Returns:
        The place.

    Raises:
        ToolError: Neither given, or nothing matches.

    """
    if region_id:
        region = resolvers.resolve_region(region_id)
        if region is None:
            raise ToolError(f"No region with id {region_id!r}.")
        return _region_place(region)
    if not place:
        raise ToolError("Give a 'place' (e.g. 'Verbier') or a 'region_id'.")
    hits = resolvers.search_places(place, limit=5)
    if not hits:
        raise ToolError(f"No place matching {place!r}. Try a resort or a region.")
    best = hits[0]
    if best["kind"] == "resort":
        resort = (
            Resort.objects.select_related("location")
            .filter(
                Q(name__iexact=best["name"]) | Q(name_alt__iexact=best["name"]),
                region__region_id=best["region_id"],
            )
            .first()
        )
        pin = resort.pin_coordinates if resort is not None else None
        if pin is not None:
            return Place(best["name"], *pin)
    region = resolvers.resolve_region(best["region_id"])
    if region is None:  # pragma: no cover — the pool only names known regions
        raise ToolError(f"No place matching {place!r}.")
    place_at = _region_place(region)
    return Place(best["name"], place_at.latitude, place_at.longitude)


@dataclass
class Candidate:
    """One line the list can offer: an SAC tour or one of the skier's routes.

    Attributes:
        kind: ``"sac_tour"`` or ``"route"``.
        option_id: The tour's ``source_uuid`` or the route's ``uuid``.
        name: How the option is named.
        points: The line, ``[[lon, lat, ele], …]``.
        record: Its terrain record, or None when never sampled.
        ascent_m: The ascent, or None when unknown.
        descent_m: The descent, or None when unknown.
        time_s: The time, in seconds, or None when unknown.
        url: Where to read more.
        grade: SAC's grade, or "" for a route.
        distance_km: How far its start is from the place.
        crossed: The regions the line crosses.
        segment_regions: Each terrain segment's region id, or None.

    """

    kind: str
    option_id: str
    name: str
    points: list[list[Any]]
    record: dict[str, Any] | None
    ascent_m: float | None
    time_s: int | None
    url: str
    grade: str = ""
    distance_km: float = 0.0
    descent_m: float | None = None
    crossed: list[MicroRegion] = field(default_factory=list)
    segment_regions: list[str | None] = field(default_factory=list)

    @property
    def start(self) -> tuple[float, float]:
        """Return the line's first point as ``(latitude, longitude)``."""
        lon, lat, *_ = self.points[0]
        return float(lat), float(lon)

    @property
    def descent_only(self) -> bool:
        """Return whether the line only goes downhill, near enough."""
        return (
            self.ascent_m is not None
            and self.descent_m is not None
            and self.ascent_m <= DESCENT_ONLY_MAX_ASCENT_M
            and self.descent_m >= DESCENT_ONLY_MIN_DESCENT_M
        )


def _held_record(tour: SkiTour, reverse: bool) -> dict[str, Any] | None:
    """Return the terrain record a tour holds for its line's order, or None.

    ``tour_slope_samples(tour, sample=False)``'s answer, with the order
    already worked out: a record walked there and back, or in the other
    order, is not the line's.
    """
    held = sac.usable(tour.slope_samples)
    if held is not None and bool(held.get(sac.WALKED_REVERSED, False)) != reverse:
        return None
    return held


def _tour_candidate(tour: SkiTour, summit_map: Any) -> Candidate:
    """Return an SAC tour as an option.

    Args:
        tour: The tour.
        summit_map: ``summits()``, read once for every tour in the list:
            ``tour_points`` and ``tour_slope_samples`` each read it per
            call, and its cache stamp is a query each time.

    """
    render = tour.track_render
    ascent = render["ascent_m"] if is_current(render) else tour.ascent_m
    descent = render["descent_m"] if is_current(render) else tour.descent_m
    reverse = sac.runs_reversed(tour, summit_map)
    return Candidate(
        kind="sac_tour",
        option_id=str(tour.source_uuid),
        name=tour_title(tour),
        points=sac.tour_points(tour, summit_map, reverse=reverse),
        record=_held_record(tour, reverse),
        ascent_m=ascent,
        descent_m=descent,
        time_s=sac_time_seconds(tour.ascent_time_label),
        url=localised(tour.urls, tour.urls.get("de", "")),
        grade=localised(tour.grades, tour.grade) or tour.grade,
    )


def _route_candidate(route: Route) -> Candidate:
    """Return one of the skier's routes as an option."""
    duration = route.duration
    climb = route.climb
    return Candidate(
        kind="route",
        option_id=str(route.uuid),
        name=route.name,
        points=route.points,
        record=route.slope_samples,
        ascent_m=climb.ascent_m,
        descent_m=climb.descent_m,
        time_s=round(duration.total_seconds()) if duration is not None else None,
        url=_site_url(f"{reverse('trips:new')}?route={route.uuid}"),
    )


def _overlaps(bounds: Any, box: tuple[float, float, float, float]) -> bool:
    """Return whether a stored ``[w, s, e, n]`` bbox overlaps ``box``."""
    if not isinstance(bounds, list) or len(bounds) != 4:
        return False
    west, south, east, north = box
    return bool(
        bounds[0] <= east
        and bounds[2] >= west
        and bounds[1] <= north
        and bounds[3] >= south
    )


def _nearest_first(
    rows: list[tuple[int, float, float]], place: Place, limit: int
) -> list[int]:
    """Return the pks of the ``limit`` rows whose centre is nearest the place.

    Args:
        rows: ``(pk, latitude, longitude)`` per row.
        place: The place.
        limit: How many.

    Returns:
        Pks, nearest first.

    """
    ranked = sorted(
        rows, key=lambda r: haversine_km(place.latitude, place.longitude, r[1], r[2])
    )
    return [pk for pk, _lat, _lon in ranked[:limit]]


def gather_candidates(actor: User, place: Place) -> list[Candidate]:
    """Return the options near a place: the skier's routes, then SAC tours.

    Up to ``MAX_OWN_ROUTES`` of the skier's own routes in the box, nearest
    first, and SAC tours to fill ``MAX_OPTIONS``. A tour the skier has saved
    is listed once, as their route. Nobody else's route is ever read.

    Args:
        actor: The signed-in skier.
        place: Where to search around.

    Returns:
        The candidates, nearest start first.

    """
    box = place.box()
    own_rows = [
        (pk, (b[1] + b[3]) / 2, (b[0] + b[2]) / 2)
        for pk, b in Route.objects.for_user(actor).values_list("pk", "bounds")
        if _overlaps(b, box)
    ]
    own = list(
        Route.objects.filter(pk__in=_nearest_first(own_rows, place, MAX_OWN_ROUTES))
    )
    saved_tours = set(
        Route.objects.for_user(actor)
        .filter(ski_tour_uuid__isnull=False)
        .values_list("ski_tour_uuid", flat=True)
    )
    tour_rows = [
        (pk, (south + north) / 2, (west + east) / 2)
        for pk, tour_uuid, west, south, east, north in SkiTour.objects.intersecting(
            *box
        ).values_list("pk", "source_uuid", "west", "south", "east", "north")
        if tour_uuid not in saved_tours
    ]
    tours = list(
        SkiTour.objects.filter(
            pk__in=_nearest_first(tour_rows, place, MAX_OPTIONS - len(own))
        )
    )
    summit_map = summits() if tours else {}
    candidates = [_route_candidate(r) for r in own if r.points] + [
        _tour_candidate(t, summit_map) for t in tours
    ]
    candidates = [c for c in candidates if c.points]
    for candidate in candidates:
        candidate.distance_km = haversine_km(
            place.latitude, place.longitude, *candidate.start
        )
    candidates.sort(key=lambda c: c.distance_km)
    return candidates


def _region_samples(points: list[list[Any]]) -> list[tuple[float, float]]:
    """Return the ``(lat, lon)`` samples a line's crossed regions are read from.

    The walk ``apps.regions.services.track_regions`` makes, so an option
    names the regions its trip page will.
    """
    if len(points) < 2:
        return [(float(points[0][1]), float(points[0][0]))] if points else []
    track = [list(point) for point in points]
    return [(lat, lon) for lon, lat in stride_coordinates(track, REGION_STRIDE_M)]


def locate_regions(candidates: list[Candidate]) -> list[MicroRegion]:
    """Fill each candidate's crossed regions and per-segment regions.

    One ``regions_for_points`` call for every candidate's samples — one
    query, however many options.

    Args:
        candidates: The options, changed in place.

    Returns:
        Every region any option crosses, de-duplicated.

    """
    batches: list[tuple[Candidate, int, int]] = []
    samples: list[tuple[float, float]] = []
    for candidate in candidates:
        crossing = _region_samples(candidate.points)
        mids = exposure_service.segment_midpoints(candidate.record)
        batches.append((candidate, len(crossing), len(mids)))
        samples.extend(crossing)
        samples.extend(mids)
    found = regions_for_points(samples)
    every: dict[int, MicroRegion] = {}
    cursor = 0
    for candidate, n_crossing, n_mids in batches:
        crossed: dict[int, MicroRegion] = {}
        for region in found[cursor : cursor + n_crossing]:
            if region is not None:
                crossed.setdefault(region.pk, region)
        cursor += n_crossing
        candidate.crossed = list(crossed.values())
        segment_regions = found[cursor : cursor + n_mids]
        cursor += n_mids
        candidate.segment_regions = [
            region.region_id if region is not None else None
            for region in segment_regions
        ]
        every.update(crossed)
        every.update((r.pk, r) for r in segment_regions if r is not None)
    return list(every.values())


@dataclass(frozen=True)
class DayReading:
    """One day's danger and problem rules for every region in play.

    Attributes:
        day: The day.
        levels: Each rated region's level, by region pk.
        rules: Each region's terrain rules, by region id; a region no
            built bulletin covers is absent.

    """

    day: dt.date
    levels: dict[int, Any]
    rules: dict[str, list[TerrainRule]]


def read_day(regions: list[MicroRegion], day: dt.date) -> DayReading:
    """Read the danger and terrain rules for the regions on one day.

    Two queries: the day's ratings (``trip_dangers``) and the day's
    bulletins (``exposure.day_rules``).
    """
    levels = {danger.region.pk: danger.level for danger in trip_dangers(day, regions)}
    return DayReading(day, levels, exposure_service.day_rules(regions, day))


def _dangers(candidate: Candidate, reading: DayReading) -> list[dict[str, Any]]:
    """Return the day's danger for every region the option crosses."""
    dangers = []
    for region in candidate.crossed:
        level = reading.levels.get(region.pk)
        dangers.append(
            {
                "region_id": region.region_id,
                "region": region.name,
                "rating": level.rating if level is not None else None,
                "level": level.digit if level is not None else None,
                "label": str(level.rating_label)
                if level is not None
                else "Not rated for this day",
            }
        )
    return dangers


def _exposure(
    candidate: Candidate, reading: DayReading
) -> exposure_service.TrackExposure | exposure_service.NoExposure:
    """Measure the option's steep ground against the day's rules."""
    segment_rules = [
        reading.rules.get(region_id) if region_id is not None else None
        for region_id in candidate.segment_regions
    ]
    return exposure_service.measure(candidate.record, segment_rules)


def _forecast(day: ForecastPanelDay | None, nearest: Any) -> dict[str, Any] | None:
    """Return one forecast day as the option's ``forecast``, or None."""
    if day is None or nearest is None:
        return None
    return {
        "point": nearest.label,
        "point_elevation_m": nearest.elevation_m,
        "point_distance_km": round(nearest.distance_km, 1),
        "condition": day["condition_label"],
        "temp_max_c": day["temp_max"],
        "temp_min_c": day["temp_min"],
        "new_snow_cm": day["snowfall_sum"],
        "freezing_level_m": day["freezing_level_height"],
        "wind_max_kmh": day["wind_speed_max"],
        "wind_gust_kmh": day["wind_gusts_max"],
        "precipitation_chance_pct": day["precipitation_probability_max"],
    }


def _forecasts(
    candidates: list[Candidate], day: dt.date, today: dt.date
) -> dict[str, dict[str, Any] | None]:
    """Return each option's forecast for the day, from a point at tour height.

    Today's row of the nearest public forecast point in ``FORECAST_BAND_M``
    within ``FORECAST_BAND_RADIUS_KM`` of the option's start, else of the
    nearest point at any height (SNOW-1793), read for every option in a
    fixed number of queries. The trip pages keep nearest by distance.
    """
    nearest = nearest_forecasts(
        {c.option_id: c.start for c in candidates},
        today,
        band=FORECAST_BAND_M,
        band_radius_km=FORECAST_BAND_RADIUS_KM,
    )
    # One panel per forecast point, not per option: neighbouring options
    # share a point, and building a panel reads the point's days ahead.
    panels: dict[int, dict[Any, Any]] = {}
    found: dict[str, dict[str, Any] | None] = {}
    for candidate in candidates:
        point = nearest.get(candidate.option_id)
        if point is not None and point.row.pk not in panels:
            panel = build_point_forecast_panel(point.row)
            panels[point.row.pk] = (
                {d["date"]: d for d in panel["days"]} if panel else {}
            )
        days = panels[point.row.pk] if point is not None else {}
        found[candidate.option_id] = _forecast(days.get(day), point)
    return found


@dataclass(frozen=True)
class Limits:
    """What the skier asked to keep under, or away from.

    Attributes:
        max_ascent_m: The most ascent, or None.
        max_hours: The most time, in hours, or None.
        avoid: Aspect octants to keep off, N=0 … NW=7.

    """

    max_ascent_m: float | None = None
    max_hours: float | None = None
    avoid: tuple[int, ...] = ()

    @property
    def any(self) -> bool:
        """Return whether any limit is set."""
        return bool(self.max_ascent_m or self.max_hours or self.avoid)

    def to_string(self) -> str:
        """Return the limits in words, for logs and the ``changes`` line."""
        words = []
        if self.max_ascent_m:
            words.append(f"ascent under {round(self.max_ascent_m):,} m")
        if self.max_hours:
            words.append(f"under {_hours_label(round(self.max_hours * 3600))}")
        if self.avoid:
            words.append(f"avoiding {', '.join(OCTANTS[i] for i in self.avoid)}")
        return "; ".join(words) or "no limits"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _broken(
    candidate: Candidate,
    measured: exposure_service.TrackExposure | exposure_service.NoExposure,
    limits: Limits,
) -> list[str]:
    """Return each limit an option breaks, saying by how much.

    ``"climbs 1,384 m, 184 m over your 1,200 m"``, ``"takes 5 h 30, 30 min
    over your 5 h"``, ``"75 m of steep ground faces NW"``. The aspect phrase
    names only the avoided aspects the line's steep ground actually faces
    (SNOW-1793). An option with no steep-ground data is not marked for
    aspects it cannot be shown to have; its ``exposure_note`` says so.

    Returns:
        The phrases, ascent then time then aspects; empty when it keeps to
        every limit.

    """
    broken = []
    # Compared as shown, to the metre and the minute, so no option is ever
    # said to break a limit by "0 m" or "0 min".
    ascent = round(candidate.ascent_m or 0)
    if limits.max_ascent_m and ascent > round(limits.max_ascent_m):
        broken.append(
            f"climbs {ascent:,} m, "
            f"{ascent - round(limits.max_ascent_m):,} m over your "
            f"{round(limits.max_ascent_m):,} m"
        )
    seconds = candidate.time_s or 0
    most = round((limits.max_hours or 0) * 3600)
    if limits.max_hours and round(seconds / 60) > round(most / 60):
        broken.append(
            f"takes {_hours_label(seconds)}, {_hours_label(seconds - most)} over "
            f"your {_hours_label(most)}"
        )
    if limits.avoid and isinstance(measured, exposure_service.TrackExposure):
        faced = [i for i in limits.avoid if measured.facing_m([i])]
        avoided = measured.facing_m(faced) if faced else 0
        if avoided:
            broken.append(
                f"{avoided:,} m of steep ground faces "
                f"{' or '.join(OCTANTS[i] for i in faced)}"
            )
    return broken


def _exposure_known(
    measured: exposure_service.TrackExposure | exposure_service.NoExposure,
) -> bool:
    """Return whether an option's problem-terrain share can be ranked on.

    Not known with no terrain record, when every metre of steep ground is in
    an unrated region, or when no steep ground was found but some of the
    line has no terrain data (SNOW-1793).
    """
    if not isinstance(measured, exposure_service.TrackExposure):
        return False
    if measured.steep_m:
        return measured.unrated_m < measured.steep_m
    return not measured.unknown_m


def _exposure_phrase(exposure: dict[str, Any]) -> str:
    """Return an option's exposure as a short phrase, keeping what is unknown.

    Ground no bulletin rates, ground the bulletin cannot place and ground
    with no terrain data are never folded into a share of zero: a phone
    reader must not read "not known" as "not exposed".

    Args:
        exposure: The option's ``TrackExposure.as_dict()``.

    Returns:
        The phrase, e.g. ``"47% of 900 m steep ground in problem terrain,
        120 m undecided"``.

    """
    steep = exposure["steep_m"]
    qualifiers = []
    if not steep:
        phrase = "no steep ground found" if exposure["unknown_m"] else "no steep ground"
    elif exposure["unrated_m"] >= steep:
        phrase = f"{steep} m steep ground, day not yet rated"
    else:
        phrase = (
            f"{round(exposure['described_share'] * 100)}% of {steep} m steep "
            "ground in problem terrain"
        )
        if exposure["undecided_m"]:
            qualifiers.append(f"{exposure['undecided_m']} m undecided")
        if exposure["unrated_m"]:
            qualifiers.append(f"{exposure['unrated_m']} m not yet rated")
    if exposure["unknown_m"]:
        qualifiers.append(f"{exposure['unknown_m']} m with no terrain data")
    return ", ".join([phrase, *qualifiers])


def _option_line(option: dict[str, Any]) -> str:
    """Return one option as a line a phone can show."""
    levels = "/".join(d["level"] or "–" for d in option["danger"]) or "no region"
    parts = [f"danger {levels}"]
    exposure = option["exposure"]
    parts.append(
        _exposure_phrase(exposure) if exposure is not None else "no steep-ground data"
    )
    if option["descent_only"]:
        parts.append(f"descent {option['descent_m']:,} m")
    elif option["ascent_m"] is not None:
        parts.append(f"↑{option['ascent_m']:,} m")
    if option["time"]:
        parts.append(option["time"])
    forecast = option["forecast"]
    if forecast is not None and forecast["point"]:
        height = forecast["point_elevation_m"]
        at = f"{forecast['point']}, {height:,} m" if height else forecast["point"]
        parts.append(f"forecast at {at}")
    line = f"{option['rank']}. {option['name']} — " + " · ".join(parts)
    broken = option["over_limits"]
    if broken:
        noun = "limit" if len(broken) == 1 else "limits"
        line += f". Breaks your {noun}: " + "; ".join(broken)
    return line


def _serialise(
    candidate: Candidate,
    reading: DayReading,
    forecast: dict[str, Any] | None,
) -> tuple[
    dict[str, Any], exposure_service.TrackExposure | exposure_service.NoExposure
]:
    """Return one option's result entry, unranked, and its measured exposure."""
    measured = _exposure(candidate, reading)
    entry: dict[str, Any] = {
        "option_id": candidate.option_id,
        "kind": candidate.kind,
        "name": candidate.name,
        "grade": candidate.grade or None,
        "distance_km": round(candidate.distance_km, 1),
        "start": {"latitude": candidate.start[0], "longitude": candidate.start[1]},
        "ascent_m": round(candidate.ascent_m)
        if candidate.ascent_m is not None
        else None,
        "descent_m": round(candidate.descent_m)
        if candidate.descent_m is not None
        else None,
        "descent_only": candidate.descent_only,
        "time": _hours_label(candidate.time_s),
        "danger": _dangers(candidate, reading),
        "forecast": forecast,
        "url": candidate.url,
    }
    if isinstance(measured, exposure_service.TrackExposure):
        entry["exposure"] = measured.as_dict()
        entry["exposure_note"] = None
    else:
        entry["exposure"] = None
        entry["exposure_note"] = measured.message
    return entry, measured


_ORDER_RULE = "least problem terrain, then nearest"


def _changes(ordered: list[dict[str, Any]], limits: Limits) -> str:
    """Return how the list is ordered and how many options break a limit."""
    if not limits.any:
        return f"Ordered by {_ORDER_RULE}."
    broken = sum(1 for o in ordered if o["over_limits"])
    if not broken:
        return f"All keep to your limits ({limits}). Ordered by {_ORDER_RULE}."
    noun = "option breaks" if broken == 1 else "options break"
    return (
        f"Ordered by your limits ({limits}) first, then {_ORDER_RULE}. "
        f"{broken} {noun} a limit; none was dropped."
    )


def _compare_days(
    entries: list[dict[str, Any]],
    previous: dict[str, dict[str, Any]],
    previous_day: dt.date,
) -> str:
    """Return what changed for each option since ``previous_day``'s reading."""
    notes = []
    for entry in entries:
        before = previous[entry["option_id"]]
        now_levels = "/".join(d["level"] or "–" for d in entry["danger"])
        then_levels = "/".join(d["level"] or "–" for d in before["danger"])
        bits = []
        if now_levels != then_levels:
            bits.append(f"danger {then_levels or '–'} → {now_levels or '–'}")
        now_x, then_x = entry["exposure"], before["exposure"]
        if now_x and then_x and now_x["described_m"] != then_x["described_m"]:
            bits.append(
                f"problem terrain {then_x['described_m']} m → {now_x['described_m']} m"
            )
        if bits:
            notes.append(f"{entry['name']}: {', '.join(bits)}")
    if not notes:
        return f"Same danger and problem terrain as {_day_label(previous_day)}."
    return f"Since {_day_label(previous_day)}: " + "; ".join(notes) + "."


def _next_question(limits: Limits, ordered: list[dict[str, Any]]) -> str:
    """Return a question to suggest next."""
    if not ordered:
        return "Try a bigger place nearby, or another region?"
    if not limits.any:
        return (
            "Keep the ascent or the time under a limit, stay off some aspects, "
            "or try another day?"
        )
    return (
        f"Book {ordered[0]['name']}? Say the meeting time, and where to meet "
        "if not the start."
    )


def find_trip_options(
    actor: User,
    *,
    place: str | None,
    region_id: str | None,
    day: dt.date,
    limits: Limits,
    previous_day: dt.date | None = None,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """List SAC tours and the skier's routes near a place, for one day.

    Args:
        actor: The signed-in skier, whose own routes are included.
        place: A place name, e.g. "Verbier".
        region_id: Or an exact region id.
        day: The day to read the danger, exposure and forecast for.
        limits: What to keep under or away from; reorders, never filters.
        previous_day: The day the skier looked at before, to report what a
            change of day did.
        today: The site's current day, for the forecast; defaults to today.

    Returns:
        ``place``, ``date``, ``limits``, ``options`` (ranked), ``changes``,
        ``next_question`` and ``summary``.

    """
    today = today or timezone.localdate()
    where = resolve_place(place, region_id)
    candidates = gather_candidates(actor, where)
    regions = locate_regions(candidates)
    reading = read_day(regions, day)
    forecasts = _forecasts(candidates, day, today)

    entries = []
    keys: dict[str, tuple[bool, bool, float, float]] = {}
    for candidate in candidates:
        entry, measured = _serialise(candidate, reading, forecasts[candidate.option_id])
        entry["over_limits"] = _broken(candidate, measured, limits)
        known = _exposure_known(measured)
        share = (
            measured.described_share
            if known and isinstance(measured, exposure_service.TrackExposure)
            else 0.0
        )
        # SNOW-1793's order: keeps to every limit first, then known exposure
        # before unknown, then least problem terrain, then nearest. No
        # option is ever removed.
        keys[candidate.option_id] = (
            bool(entry["over_limits"]),
            not known,
            share,
            candidate.distance_km,
        )
        entries.append(entry)
    ordered = sorted(entries, key=lambda e: keys[e["option_id"]])
    for rank, entry in enumerate(ordered, start=1):
        entry["rank"] = rank
        entry["line"] = _option_line(entry)

    changes = _changes(ordered, limits)
    if previous_day is not None and previous_day != day:
        then = read_day(regions, previous_day)
        previous = {c.option_id: _serialise(c, then, None)[0] for c in candidates}
        changes += " " + _compare_days(ordered, previous, previous_day)

    next_question = _next_question(limits, ordered)
    heading = f"{len(ordered)} option(s) near {where.name} on {_day_label(day)}"
    if not ordered:
        summary = f"No SAC tours or saved routes near {where.name}."
    else:
        summary = "\n".join(
            [f"{heading}:", *(o["line"] for o in ordered), changes, next_question]
        )
    logger.info(
        "mcp find_trip_options: user=%s options=%d limits=%s",
        actor.pk,
        len(ordered),
        limits,
    )
    return {
        "place": {
            "name": where.name,
            "latitude": where.latitude,
            "longitude": where.longitude,
        },
        "date": day.isoformat(),
        "limits": {
            "max_ascent_m": limits.max_ascent_m,
            "max_hours": limits.max_hours,
            "avoid_aspects": [OCTANTS[i] for i in limits.avoid],
        },
        "options": ordered,
        "changes": changes,
        "next_question": next_question,
        "summary": summary,
    }


def _handle_find_trip_options(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``find_trip_options`` arguments and call it."""
    today = timezone.localdate()
    previous = arguments.get("previous_date")
    return find_trip_options(
        actor,
        place=_optional_str(arguments, "place"),
        region_id=_optional_str(arguments, "region_id"),
        day=_day(arguments.get("date"), "date", today),
        limits=Limits(
            max_ascent_m=_optional_number(arguments, "max_ascent_m"),
            max_hours=_optional_number(arguments, "max_hours"),
            avoid=tuple(_aspects(arguments)),
        ),
        previous_day=(
            _day(previous, "previous_date", today) if previous is not None else None
        ),
        today=today,
    )


# ---------------------------------------------------------------------------
# create_trip
# ---------------------------------------------------------------------------


def _resolve_option(actor: User, option_id: uuid.UUID) -> SkiTour | Route:
    """Return the SAC tour, or the skier's own route, an option id names.

    Raises:
        ToolError: Neither — including another skier's route, which is
            answered exactly as a uuid that names nothing, so a probe cannot
            tell the two apart.

    """
    tour = SkiTour.objects.filter(source_uuid=option_id).first()
    if tour is not None:
        return tour
    route = Route.objects.for_user(actor).filter(uuid=option_id).first()
    if route is None:
        raise ToolError(
            "No SAC tour, and none of your routes, has that id. Use an "
            "option_id from find_trip_options."
        )
    return route


def _saved_copy(actor: User, tour: SkiTour) -> Route | None:
    """Return the skier's saved copy of an SAC tour, if they have one."""
    return (
        Route.objects.for_user(actor)
        .filter(ski_tour_uuid=tour.source_uuid)
        .order_by("-created_at")
        .first()
    )


def _save_tour(actor: User, tour: SkiTour) -> Route:
    """Save an SAC tour to the skier's routes, as the tour panel's Save does.

    Raises:
        ToolError: The skier is at the route cap.

    """
    try:
        return save_ski_tour(actor, tour)
    except RouteLimitReached as exc:
        raise ToolError(
            f"You already have {settings.ROUTES_MAX_PER_USER} routes, the most "
            "an account can, and booking an SAC tour saves it as one. "
            "Delete a route on Snowdesk first."
        ) from exc


def create_trip(
    actor: User,
    option_id: uuid.UUID,
    day: dt.date,
    start_time: dt.time,
    meeting: tuple[float, float] | None,
    name: str,
    description: str,
    *,
    commit: bool,
) -> dict[str, Any]:
    """Preview or create a trip from an option.

    From an SAC tour, the trip's route is the skier's saved copy of it —
    the one they already have, or a new one saved here
    (``save_ski_tour``, which holds the route cap). From one of the skier's
    routes, that route as it is. No share link is minted.

    Args:
        actor: The organiser.
        option_id: An SAC tour's or the skier's route's uuid.
        day: The trip's day.
        start_time: When the group meets.
        meeting: Where, as ``(latitude, longitude)``; None for the route's
            start.
        name: The trip's name, or "" for the route's.
        description: A note to the group.
        commit: False to preview, True to write.

    Returns:
        What it would write (or wrote), ``committed``, the trip's ``url``
        once written, and ``summary``.

    Raises:
        ToolError: An unknown option, or the route cap reached.

    """
    option = _resolve_option(actor, option_id)
    route: Route | None
    if isinstance(option, Route):
        route = option
        route_name, points = option.name, option.points
    else:
        route = _saved_copy(actor, option)
        route_name = route.name if route is not None else tour_title(option)[:100]
        points = route.points if route is not None else tour_points(option)
    saves_route = route is None
    if not points:
        raise ToolError("That option has no line to plan from.")
    meeting_at = meeting or (float(points[0][1]), float(points[0][0]))
    plan = {
        "route": route_name,
        "date": day.isoformat(),
        "start_time": start_time.strftime("%H:%M"),
        "meeting_point": {
            "latitude": meeting_at[0],
            "longitude": meeting_at[1],
            "label": "the start of the route" if meeting is None else "as given",
        },
        "name": name or route_name,
        "description": description,
        "saves_route": saves_route,
    }
    where = "the start of the route" if meeting is None else "the point given"
    sentence = (
        f"{plan['name']} on {_day_label(day)}, meeting at "
        f"{plan['start_time']} at {where}"
    )
    if not commit:
        extra = (
            " A copy of the SAC tour will be saved to your routes."
            if saves_route
            else ""
        )
        return {
            **plan,
            "committed": False,
            "url": None,
            "summary": f"Ready to create: {sentence}.{extra} Say yes to create it.",
        }

    if route is None:
        # Only a tour the skier has not saved leaves no route to plan from.
        route = _save_tour(actor, cast("SkiTour", option))
    trip = trip_service.create_trip(
        actor,
        route_uuid=route.uuid,
        date=day,
        start_time=start_time,
        name=name,
        description=description,
        latitude=meeting_at[0],
        longitude=meeting_at[1],
    )
    url = _trip_url(trip)
    logger.info(
        "mcp create_trip: user=%s trip=%s route=%s", actor.pk, trip.uuid, route.uuid
    )
    return {
        **plan,
        "committed": True,
        "trip_id": str(trip.uuid),
        "url": url,
        "summary": f"Created: {sentence}. {url}",
    }


def _handle_create_trip(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``create_trip`` arguments and call it."""
    return create_trip(
        actor,
        _uuid(arguments.get("option_id"), "option_id"),
        _day(arguments.get("date"), "date", timezone.localdate()),
        _time(arguments.get("start_time"), "start_time"),
        _meeting(arguments),
        (_optional_str(arguments, "name") or "")[:100],
        _optional_str(arguments, "description") or "",
        commit=_commit(arguments),
    )


# ---------------------------------------------------------------------------
# update_trip
# ---------------------------------------------------------------------------


def _plan_of(trip: Trip) -> dict[str, Any]:
    """Return a trip's editable plan, as the preview's old and new sides."""
    return {
        "date": trip.date.isoformat(),
        "start_time": trip.start_time.strftime("%H:%M"),
        "name": trip.name,
        "description": trip.description,
        "meeting_latitude": trip.meeting_point.latitude,
        "meeting_longitude": trip.meeting_point.longitude,
    }


def _changed_plan(before: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    """Return a trip's plan with ``changes`` applied, in ``_plan_of``'s shape."""
    after = dict(before)
    if "date" in changes:
        after["date"] = changes["date"].isoformat()
    if "start_time" in changes:
        after["start_time"] = changes["start_time"].strftime("%H:%M")
    for key in ("name", "description"):
        if key in changes:
            after[key] = changes[key]
    if "meeting" in changes:
        after["meeting_latitude"], after["meeting_longitude"] = changes["meeting"]
    return after


def update_trip(
    actor: User,
    trip_id: uuid.UUID,
    changes: dict[str, Any],
    *,
    commit: bool,
) -> dict[str, Any]:
    """Preview or change a trip the skier organises.

    Args:
        actor: The signed-in skier, who must be the organiser.
        trip_id: The trip's uuid.
        changes: The parsed new values: any of ``date``, ``start_time``,
            ``name``, ``description`` and ``meeting`` (a pair).
        commit: False to preview, True to write.

    Returns:
        ``diff`` (field → ``{"old", "new"}``), ``committed``, ``url`` and
        ``summary``.

    Raises:
        ToolError: No trip the skier organises has that id, or nothing
            would change.

    """
    trip = (
        Trip.objects.select_related("meeting_point")
        .filter(uuid=trip_id, created_by=actor)
        .first()
    )
    if trip is None:
        raise ToolError(
            "You can change only a trip you organise, and none of yours has "
            "that id. my_trips lists them."
        )
    before = _plan_of(trip)
    after = _changed_plan(before, changes)
    diff = {
        key: {"old": before[key], "new": after[key]}
        for key in before
        if before[key] != after[key]
    }
    if not diff:
        raise ToolError(
            "Nothing to change: give a new date, time, name, note or meeting point."
        )
    url = _trip_url(trip)
    words = ", ".join(f"{key} {d['old']} → {d['new']}" for key, d in diff.items())
    label = trip.display_name
    if not commit:
        return {
            "trip_id": str(trip.uuid),
            "diff": diff,
            "committed": False,
            "url": url,
            "summary": f"Ready to change {label}: {words}. Say yes to save it.",
        }
    moved = "meeting_latitude" in diff or "meeting_longitude" in diff
    trip_service.update_trip(
        actor,
        trip.uuid,
        date=dt.date.fromisoformat(after["date"]),
        start_time=dt.time.fromisoformat(after["start_time"]),
        name=after["name"],
        description=after["description"],
        latitude=after["meeting_latitude"] if moved else None,
        longitude=after["meeting_longitude"] if moved else None,
    )
    logger.info("mcp update_trip: user=%s trip=%s", actor.pk, trip.uuid)
    return {
        "trip_id": str(trip.uuid),
        "diff": diff,
        "committed": True,
        "url": url,
        "summary": f"Changed {label}: {words}. {url}",
    }


def _handle_update_trip(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:
    """Validate ``update_trip`` arguments and call it."""
    changes: dict[str, Any] = {}
    if arguments.get("date") is not None:
        changes["date"] = _day(arguments["date"], "date", timezone.localdate())
    if arguments.get("start_time") is not None:
        changes["start_time"] = _time(arguments["start_time"], "start_time")
    for key in ("name", "description"):
        value = _optional_str(arguments, key)
        if value is not None:
            changes[key] = value[:100] if key == "name" else value
    meeting = _meeting(arguments)
    if meeting is not None:
        changes["meeting"] = meeting
    return update_trip(
        actor,
        _uuid(arguments.get("trip_id"), "trip_id"),
        changes,
        commit=_commit(arguments),
    )


# ---------------------------------------------------------------------------
# my_trips
# ---------------------------------------------------------------------------


def my_trips(actor: User, today: dt.date | None = None) -> dict[str, Any]:
    """Return the skier's upcoming trips, organised and joined, soonest first.

    Args:
        actor: The signed-in skier.
        today: The site's current day; defaults to today. A trip dated
            today still counts as upcoming.

    Returns:
        ``trips`` and ``summary``.

    """
    today = today or timezone.localdate()
    rows = list(Trip.objects.for_user(actor).upcoming(today))
    trips = [
        {
            "trip_id": str(trip.uuid),
            "name": trip.display_name,
            "route": trip.route_name,
            "date": trip.date.isoformat(),
            "start_time": trip.start_time.strftime("%H:%M"),
            "organiser": trip.created_by_id == actor.pk,
            "url": _trip_url(trip),
        }
        for trip in rows
    ]
    if not trips:
        summary = "No upcoming trips."
    else:
        lines = [
            f"{_day_label(trip.date)} {trip.start_time.strftime('%H:%M')} — "
            f"{trip.display_name}"
            f"{'' if trip.created_by_id == actor.pk else ' (joined)'}: "
            f"{_trip_url(trip)}"
            for trip in rows
        ]
        summary = "\n".join([f"{len(trips)} upcoming trip(s):", *lines])
    return {"trips": trips, "summary": summary}


def _handle_my_trips(arguments: dict[str, Any], actor: Any) -> dict[str, Any]:  # noqa: ARG001 — my_trips takes no arguments
    """Call ``my_trips`` for the actor."""
    return my_trips(actor)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_COMMIT_SCHEMA: dict[str, Any] = {
    "type": "boolean",
    "description": "False previews and writes nothing; true writes.",
}
_MEETING_SCHEMA: dict[str, Any] = {
    "meeting_latitude": {
        "type": "number",
        "description": "Where to meet; with meeting_longitude. Omit for the start.",
    },
    "meeting_longitude": {"type": "number"},
}
_DATE_SCHEMA: dict[str, Any] = {
    "type": "string",
    "description": "ISO date YYYY-MM-DD, today or later.",
}

TRIP_TOOLS: dict[str, ToolSpec] = {
    "find_trip_options": ToolSpec(
        name="find_trip_options",
        description=(
            "Suggest ski tours for a day near a place: up to 8 SAC tours and "
            "the user's own saved routes, each with the day's avalanche "
            "danger for every region it crosses, its exposure (how much of "
            "its steep ground, 30° and over, lies in the bulletin's problem "
            "aspects and heights), the forecast from a point at tour height "
            "(named, with its height), the ascent (or the descent, for a "
            "downhill-only route) and the time. Ordered by limits, then "
            "least problem terrain, then distance. "
            "To narrow, call again with limits: max_ascent_m, max_hours, "
            "avoid_aspects (e.g. 'less north-facing' is ['NW', 'N', 'NE']), "
            "or another date with previous_date set to the one shown before. "
            "An option that breaks a limit says which and by how much, and "
            "stays in the list: show every option's line as given, then the "
            "'changes' line and the 'next_question'. Nothing is saved."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "place": {
                    "type": "string",
                    "description": "A resort or region name, e.g. 'Verbier'.",
                },
                "region_id": {
                    "type": "string",
                    "description": "Or an exact region id, e.g. 'CH-4115'.",
                },
                "date": _DATE_SCHEMA,
                "max_ascent_m": {"type": "number", "exclusiveMinimum": 0},
                "max_hours": {"type": "number", "exclusiveMinimum": 0},
                "avoid_aspects": {
                    "type": "array",
                    "items": {"type": "string", "enum": list(OCTANTS)},
                },
                "previous_date": {
                    "type": "string",
                    "description": (
                        "The date the last list was for, to report what changed."
                    ),
                },
            },
            "required": ["date"],
        },
        handler=_handle_find_trip_options,
        reads_actor=True,
    ),
    "create_trip": ToolSpec(
        name="create_trip",
        description=(
            "Create a trip on Snowdesk from one option of find_trip_options: "
            "its option_id, the date and the meeting time. With no meeting "
            "point it is the start of the route. Always preview first "
            "(commit false), show the user the route, date, time and meeting "
            "point, and commit only after they say yes; then give them the "
            "trip page link. Booking an SAC tour saves it to their routes. "
            "No share link is made: they invite the group from the trip page."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "option_id": {
                    "type": "string",
                    "description": "An option_id from find_trip_options.",
                },
                "date": _DATE_SCHEMA,
                "start_time": {
                    "type": "string",
                    "description": "Meeting time, HH:MM, local to the place.",
                },
                **_MEETING_SCHEMA,
                "name": {"type": "string", "description": "Optional trip name."},
                "description": {"type": "string", "description": "Optional note."},
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["option_id", "date", "start_time", "commit"],
        },
        handler=_handle_create_trip,
        writes=True,
        idempotent=False,
        required_scope=_TRIPS_SCOPE,
    ),
    "update_trip": ToolSpec(
        name="update_trip",
        description=(
            "Change a trip the user organises: its date, meeting time, name, "
            "note or meeting point. Always preview first (commit false), "
            "show the user the old and new values, and commit only after "
            "they say yes."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "trip_id": {
                    "type": "string",
                    "description": "A trip_id from my_trips or create_trip.",
                },
                "date": _DATE_SCHEMA,
                "start_time": {"type": "string", "description": "HH:MM."},
                **_MEETING_SCHEMA,
                "name": {"type": "string"},
                "description": {"type": "string"},
                "commit": _COMMIT_SCHEMA,
            },
            "required": ["trip_id", "commit"],
        },
        handler=_handle_update_trip,
        writes=True,
        required_scope=_TRIPS_SCOPE,
    ),
    "my_trips": ToolSpec(
        name="my_trips",
        description=(
            "List the user's upcoming trips, soonest first: those they "
            "organise and those they joined, each with its trip page link."
        ),
        input_schema={"type": "object", "properties": {}},
        handler=_handle_my_trips,
        reads_actor=True,
    ),
}
