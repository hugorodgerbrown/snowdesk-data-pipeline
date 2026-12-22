"""
apps/weather/services/snow_station_links.py — SLF snow stations as weather points.

SNOW-1726. Every Swiss SLF station whose depth is the snow on the ground,
and which has reported in the last fortnight, is a weather point: a public,
fetched ``Location`` linked through ``SnowStation.location``, whose
forecast is fetched at the station (``Location.forecast_point``).

  plan_links(now) -> LinkPlan
      Match the stations to our curated resort points as a whole. A resort
      point — a ``ResortLocation``'s or a resort's pin — within
      ``MAX_DISTANCE_KM`` and ``MAX_HEIGHT_M`` of a station takes the
      station: its forecast moves to the station, its own coordinate, name
      and pin do not, and no second point is drawn. Pairs are taken
      greedily, nearest first, so each station has one point and each
      point one station. A station nothing matches gets a named point of
      its own, at its own coordinate and height. A station that is no
      longer eligible (a ridge station, silent for a fortnight, outside
      Switzerland) loses its link.

  apply_plan(plan)
      Write a plan, in one transaction.

  regions_with_stations()
      The micro-regions holding a station-linked point. The map hides a
      region centroid there: the station is the better point.

Region centroids never match: a centroid stands for its region, and it is
what the region's alerts read. A listed place never matches either: it
buys no weather. ``link_snow_station_locations`` runs this.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.db import models, transaction

from apps.locations.models import Location
from apps.regions.services.point_match import regions_for_points
from apps.weather.models import SnowStation
from track.geo import haversine_km

logger = logging.getLogger(__name__)

# How close a resort point must be to take a station: both limits hold.
MAX_DISTANCE_KM = 1.0
MAX_HEIGHT_M = 100

# A station silent for longer than this is no weather point.
REPORTING_WINDOW = timedelta(days=14)

# The outcomes counted, in the order they are reported.
CREATED = "created"
LINKED = "linked"
RELINKED = "relinked"
UNLINKED = "unlinked"
MOVED = "moved"
UNCHANGED = "unchanged"
OUTCOMES = (CREATED, LINKED, RELINKED, UNLINKED, MOVED, UNCHANGED)

# A degree of latitude is ~111 km, so this box holds every point within
# 1 km; a cheap test before the haversine.
_BOX_DEGREES = 0.02

# The Location columns the plan reads.
_LOCATION_FIELDS = ("id", "name", "latitude", "longitude", "elevation_m")


@dataclass
class StationChange:
    """What the plan does with one station.

    Attributes:
        station: The station.
        outcome: One of ``OUTCOMES``.
        location: The existing point it is linked to, or None when a point
            is to be created for it or it is unlinked.
        own_point: Whether ``location`` is the station's own point, kept at
            the station's coordinate, height and name.

    """

    station: SnowStation
    outcome: str
    location: Location | None = None
    own_point: bool = False


@dataclass
class LinkPlan:
    """Every station's change, and the counts by outcome.

    Attributes:
        changes: One entry per station the plan considered.
        counts: How many stations each outcome holds, zeros included.

    """

    changes: list[StationChange] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=lambda: dict.fromkeys(OUTCOMES, 0))

    def add(self, change: StationChange) -> None:
        """Record one station's change.

        Args:
            change: The change.

        """
        self.changes.append(change)
        self.counts[change.outcome] += 1


def eligible_stations(now: datetime) -> list[SnowStation]:
    """Return the stations that are weather points.

    Swiss, measuring the snow on the ground (``depth_capable``: never a
    WIND or FLOWCAPT station) and reporting within ``REPORTING_WINDOW``.

    Args:
        now: An aware datetime.

    Returns:
        The stations, by code.

    """
    return list(
        SnowStation.objects.filter(country="CH")
        .depth_capable()
        .reporting_since(now - REPORTING_WINDOW)
        .order_by("code", "network")
    )


def candidate_locations() -> list[Location]:
    """Return the curated resort points a station may take.

    A point a ``ResortLocation`` or a resort's pin reaches, with a known
    height. A region centroid never matches, even one a resort also
    reaches: it stands for its region. A listed place, a user's point and
    a station's own point are not reached by a resort, so are not here.

    Returns:
        Slim rows, by id.

    """
    return list(
        Location.objects.filter(
            models.Q(resort_locations__isnull=False)
            | models.Q(pinned_resorts__isnull=False)
        )
        .filter(micro_regions__isnull=True, elevation_m__isnull=False)
        .distinct()
        .only(*_LOCATION_FIELDS)
        .order_by("id")
    )


def _dormant_points() -> dict[str, list[Location]]:
    """Return named points nothing reaches, by name.

    A station's own point stays when the station falls silent (study plots
    do every summer); this is how the same point is taken up again when it
    reports once more, rather than a second one being made.

    Returns:
        ``{name: [rows]}``.

    """
    dormant: dict[str, list[Location]] = {}
    for location in (
        Location.objects.named()
        .filter(
            listed=False,
            resort_locations__isnull=True,
            pinned_resorts__isnull=True,
            micro_regions__isnull=True,
            snow_stations__isnull=True,
        )
        .only(*_LOCATION_FIELDS)
        .order_by("id")
    ):
        dormant.setdefault(location.name, []).append(location)
    return dormant


def _gap(station: SnowStation, location: Location) -> tuple[float, float] | None:
    """Return how far a resort point is from a station, if close enough to match.

    Args:
        station: The station.
        location: A resort point.

    Returns:
        ``(distance in km, height difference in m)`` when within both
        ``MAX_DISTANCE_KM`` and ``MAX_HEIGHT_M``, else None.

    """
    if (
        location.elevation_m is None
        or abs(location.latitude - station.latitude) > _BOX_DEGREES
        or abs(location.longitude - station.longitude) > _BOX_DEGREES
    ):
        return None
    height = abs(location.elevation_m - station.elevation_m)
    distance = haversine_km(
        station.latitude, station.longitude, location.latitude, location.longitude
    )
    if height > MAX_HEIGHT_M or distance > MAX_DISTANCE_KM:
        return None
    return distance, height


def _matches(
    stations: list[SnowStation], candidates: list[Location]
) -> dict[int, Location]:
    """Pair stations with resort points, nearest first, one to one.

    Every pair within ``MAX_DISTANCE_KM`` and ``MAX_HEIGHT_M`` is ranked by
    distance, then height difference, then station code, then location id,
    and taken greedily: a station or point already paired is skipped.

    Args:
        stations: The eligible stations.
        candidates: The resort points.

    Returns:
        ``{station pk: location}``.

    """
    pairs: list[tuple[float, float, str, int, SnowStation, Location]] = []
    for station in stations:
        for location in candidates:
            gap = _gap(station, location)
            if gap is not None:
                pairs.append((*gap, station.code, location.pk, station, location))
    pairs.sort(key=lambda pair: pair[:4])

    matched: dict[int, Location] = {}
    taken: set[int] = set()
    for _, _, _, location_pk, station, location in pairs:
        if station.pk in matched or location_pk in taken:
            continue
        matched[station.pk] = location
        taken.add(location_pk)
    return matched


def _own_point_differs(station: SnowStation, location: Location) -> bool:
    """Return whether a station's own point no longer stands where it does.

    Args:
        station: The station.
        location: Its own point.

    Returns:
        True when the coordinate, height or name differs.

    """
    return (
        location.latitude,
        location.longitude,
        location.elevation_m,
        location.name,
    ) != (station.latitude, station.longitude, station.elevation_m, station.label)


def plan_links(now: datetime) -> LinkPlan:
    """Decide every station's weather point.

    Args:
        now: An aware datetime; the reporting window ends here.

    Returns:
        The plan. Nothing is written.

    """
    plan = LinkPlan()
    stations = eligible_stations(now)
    candidates = candidate_locations()
    candidate_pks = {location.pk for location in candidates}
    matched = _matches(stations, candidates)
    eligible_pks = {station.pk for station in stations}

    # The points stations hold now, loaded once.
    held = {
        location.pk: location
        for location in Location.objects.filter(snow_stations__in=stations).only(
            *_LOCATION_FIELDS
        )
    }
    dormant = _dormant_points()

    for station in stations:
        current = station.location_id
        target = matched.get(station.pk)
        if target is not None:
            if current == target.pk:
                outcome = UNCHANGED
            else:
                outcome = LINKED if current is None else RELINKED
            plan.add(StationChange(station, outcome, target))
            continue

        # No resort point: the station's own. Kept when it already has one.
        if current is not None and current not in candidate_pks:
            own = held[current]
            outcome = MOVED if _own_point_differs(station, own) else UNCHANGED
            plan.add(StationChange(station, outcome, own, own_point=True))
            continue

        reused = _take_dormant(dormant, station)
        if reused is not None:
            outcome = LINKED if current is None else RELINKED
            plan.add(StationChange(station, outcome, reused, own_point=True))
            continue
        plan.add(StationChange(station, CREATED, None, own_point=True))

    # A station that is no weather point any more loses its link.
    for station in (
        SnowStation.objects.filter(location__isnull=False)
        .exclude(pk__in=eligible_pks)
        .order_by("code", "network")
    ):
        plan.add(StationChange(station, UNLINKED))

    return plan


def _take_dormant(
    dormant: dict[str, list[Location]], station: SnowStation
) -> Location | None:
    """Take a dormant point named as the station and within reach of it.

    Args:
        dormant: ``_dormant_points()``, consumed as points are taken.
        station: The station.

    Returns:
        The point, or None.

    """
    for location in dormant.get(station.label, []):
        distance = haversine_km(
            station.latitude, station.longitude, location.latitude, location.longitude
        )
        if distance <= MAX_DISTANCE_KM:
            dormant[station.label].remove(location)
            return location
    return None


def _own_point_kind(station: SnowStation) -> str:
    """Return the kind a station's own point is given.

    An observer's study plot stands by a village; an automatic station on
    the mountain.

    Args:
        station: The station.

    Returns:
        A ``Location.KIND`` value.

    """
    if station.network == SnowStation.Network.STUDY_PLOT:
        return Location.KIND.VILLAGE
    return Location.KIND.MID


def _place_own_point(station: SnowStation, location: Location) -> None:
    """Move, rename and re-height a station's own point to the station's.

    Args:
        station: The station.
        location: Its own point.

    """
    fields = location.move_to(station.latitude, station.longitude)
    location.elevation_m = station.elevation_m
    location.name = station.label
    location.save(update_fields=sorted({*fields, "elevation_m", "name", "updated_at"}))


def apply_plan(plan: LinkPlan) -> None:
    """Write a plan, in one transaction.

    Args:
        plan: ``plan_links``' result.

    """
    with transaction.atomic():
        for change in plan.changes:
            station = change.station
            if change.outcome == UNLINKED:
                station.location = None
            elif change.outcome == CREATED:
                station.location = Location.objects.create(
                    name=station.label,
                    kind=_own_point_kind(station),
                    latitude=station.latitude,
                    longitude=station.longitude,
                    elevation_m=station.elevation_m,
                )
            else:
                location = change.location
                if location is None:
                    continue
                if change.own_point and _own_point_differs(station, location):
                    _place_own_point(station, location)
                if station.location_id == location.pk:
                    continue
                station.location = location
            station.save(update_fields=["location", "updated_at"])
            logger.info(
                "link_snow_station_locations: %s %s -> %s",
                change.outcome,
                station.code,
                station.location_id,
            )


def regions_with_stations() -> set[str]:
    """Return the ids of the micro-regions holding a station-linked point.

    One query for the points, and ``regions_for_points``' one over the
    region boundaries.

    Returns:
        Region ids, such as ``CH-4115``.

    """
    points = list(
        Location.objects.filter(snow_stations__isnull=False)
        .distinct()
        .values_list("latitude", "longitude")
    )
    return {
        region.region_id for region in regions_for_points(points) if region is not None
    }
