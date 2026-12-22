"""
apps/weather/services/snow_station_links.py — SLF snow stations as weather points.

SNOW-1726. Every Swiss SLF station whose depth is the snow on the ground,
and which has reported in the last fortnight, is a weather point: a public,
fetched ``Location`` linked through ``SnowStation.location``, whose
forecast is fetched at the station (``Location.forecast_point``).

  plan_links(now) -> LinkPlan
      Match the stations to our curated resort points as a whole. A resort
      point — a curated, unretired resort's ``ResortLocation`` or pin —
      within ``MAX_DISTANCE_KM`` and ``MAX_HEIGHT_M`` of a station takes
      the station: its forecast moves to the station, its own coordinate,
      name and pin do not, and no second point is drawn. Pairs are taken
      greedily, nearest first, so each station has one point and each
      point one station. A station nothing matches gets a named point of
      its own, at its own coordinate and height.

  apply_plan(plan)
      Write a plan, in one transaction.

  regions_with_stations(observed_on)
      The micro-regions holding an active station point with weather for
      the day. The map hides a region centroid there: the station is the
      better point.

Ownership is stored, never inferred. ``SnowStation.owns_location`` is set
only on a point this module made for the station, and only an owned point
is renamed, moved or re-heighted to follow the station — never while a
resort link, a resort pin or a region reaches it. A resort point a station
shares is never rewritten: when it stops matching, the station is relinked
or unlinked. One exception keeps a link as it is: a resort point whose
height is unknown for now, still within ``MAX_DISTANCE_KM``.

A station that stops being eligible (a ridge station, silent for a
fortnight, outside Switzerland) keeps an owned point, marked inactive
(``location_active=False``): the point is no weather point until the
station reports again, when it is taken up once more. A station sharing a
resort point is unlinked instead.

Region centroids never match: a centroid stands for its region, and it is
what the region's alerts read. A listed place never matches either: it
buys no weather. ``link_snow_station_locations`` runs this.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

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

# The outcomes counted, in the order they are reported. ``linked`` is also
# a station taking up its own inactive point again; ``unlinked`` is also a
# station's own point made inactive.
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

# A point a curated resort that is not retired reaches, by a
# ``ResortLocation`` or its pin: as ``Location.objects.fetched()`` reads a
# resort's points, less the retired. Each clause is one join, so the two
# conditions hold of the same resort.
_RESORT_POINT = models.Q(
    resort_locations__resort__curated=True,
    resort_locations__resort__retired_at__isnull=True,
) | models.Q(pinned_resorts__curated=True, pinned_resorts__retired_at__isnull=True)

# Any relation that makes a point someone else's: a resort's link or pin,
# or a region's centroid. A point one reaches is never rewritten.
_REACHED = (
    models.Q(resort_locations__isnull=False)
    | models.Q(pinned_resorts__isnull=False)
    | models.Q(micro_regions__isnull=False)
)


@dataclass
class StationChange:
    """What the plan does with one station.

    Attributes:
        station: The station.
        outcome: One of ``OUTCOMES``.
        location: The point it is to be linked to, or None when a point is
            to be created for it, it is unlinked, or its own point is made
            inactive (``owns`` and not ``active``).
        owns: The station's ``owns_location`` after the change.
        active: Its ``location_active`` after the change.
        rewrite: Whether ``location``, the station's own point, is moved,
            renamed and re-heighted to the station's.

    """

    station: SnowStation
    outcome: str
    location: Location | None = None
    owns: bool = False
    active: bool = True
    rewrite: bool = False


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


@dataclass
class _HeldPoints:
    """The points eligible stations are linked to now, and what reaches them.

    Attributes:
        rows: ``{pk: slim row}``.
        reached: The pks a resort link, a resort pin or a region reaches.
        heightless: The pks that are resort points but for an unknown
            height, and no region's centroid.

    """

    rows: dict[int, Location]
    reached: set[int]
    heightless: set[int]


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

    A point a curated, unretired resort reaches by a ``ResortLocation`` or
    its pin (``_RESORT_POINT``), with a known height. A region centroid
    never matches, even one a resort also reaches: it stands for its
    region. A listed place, a user's point and a station's own point are
    not reached by a resort, so are not here.

    Returns:
        Slim rows, by id.

    """
    return list(
        Location.objects.filter(_RESORT_POINT)
        .filter(micro_regions__isnull=True, elevation_m__isnull=False)
        .distinct()
        .only(*_LOCATION_FIELDS)
        .order_by("id")
    )


def _held_points(stations: list[SnowStation]) -> _HeldPoints:
    """Load the points the stations are linked to now. Three queries.

    Args:
        stations: The eligible stations.

    Returns:
        The points and what reaches them.

    """
    pks = {station.location_id for station in stations if station.location_id}
    held = Location.objects.filter(pk__in=pks)
    return _HeldPoints(
        rows={row.pk: row for row in held.only(*_LOCATION_FIELDS)},
        reached=set(held.filter(_REACHED).values_list("pk", flat=True)),
        heightless=set(
            held.filter(_RESORT_POINT)
            .filter(micro_regions__isnull=True, elevation_m__isnull=True)
            .values_list("pk", flat=True)
        ),
    )


def _distance_km(station: SnowStation, location: Location) -> float:
    """Return how far a point is from a station, in km.

    Args:
        station: The station.
        location: The point.

    Returns:
        The great-circle distance.

    """
    return haversine_km(
        station.latitude, station.longitude, location.latitude, location.longitude
    )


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
    distance = _distance_km(station, location)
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
        stations: The stations to match.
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


def _kept_point(station: SnowStation, held: _HeldPoints) -> Location | None:
    """Return the heightless resort point a station keeps its link to, if any.

    A resort point whose height is unknown cannot be checked against
    ``MAX_HEIGHT_M``, so it is no candidate; but a height cleared for a
    while (a move of the pin, an edit) is no reason to drop a link the
    point had. The station keeps it while the point is within
    ``MAX_DISTANCE_KM``, and nothing about it is changed.

    Args:
        station: An eligible station.
        held: ``_held_points``' result.

    Returns:
        The point, kept unchanged, or None.

    """
    pk = station.location_id
    if pk is None or not station.location_active or pk not in held.heightless:
        return None
    point = held.rows[pk]
    return point if _distance_km(station, point) <= MAX_DISTANCE_KM else None


def _plan_eligible(
    plan: LinkPlan,
    station: SnowStation,
    target: Location | None,
    held: _HeldPoints,
) -> None:
    """Add one eligible station's change to the plan.

    Args:
        plan: The plan.
        station: The station.
        target: The resort point it matched, or None.
        held: ``_held_points``' result.

    """
    current = station.location_id
    if target is not None:
        if current == target.pk:
            outcome = UNCHANGED if station.location_active else LINKED
        else:
            outcome = LINKED if current is None else RELINKED
        owns = station.owns_location and current == target.pk
        plan.add(StationChange(station, outcome, target, owns=owns))
        return

    # No resort point: the station's own, when it has one nothing else
    # has since reached. Anything else it holds is let go, never rewritten.
    if current is not None and station.owns_location and current not in held.reached:
        own = held.rows[current]
        rewrite = _own_point_differs(station, own)
        if rewrite:
            outcome = MOVED
        elif not station.location_active:
            outcome = LINKED
        else:
            outcome = UNCHANGED
        plan.add(StationChange(station, outcome, own, owns=True, rewrite=rewrite))
        return
    plan.add(StationChange(station, CREATED, None, owns=True))


def plan_links(now: datetime) -> LinkPlan:
    """Decide every station's weather point.

    Args:
        now: An aware datetime; the reporting window ends here.

    Returns:
        The plan. Nothing is written.

    """
    plan = LinkPlan()
    stations = eligible_stations(now)
    held = _held_points(stations)

    # A station on a heightless resort point keeps it, out of the match.
    kept: dict[int, Location] = {}
    for station in stations:
        point = _kept_point(station, held)
        if point is not None:
            kept[station.pk] = point
    kept_point_pks = {point.pk for point in kept.values()}
    matched = _matches(
        [station for station in stations if station.pk not in kept],
        [row for row in candidate_locations() if row.pk not in kept_point_pks],
    )

    for station in stations:
        if station.pk in kept:
            plan.add(
                StationChange(
                    station, UNCHANGED, kept[station.pk], owns=station.owns_location
                )
            )
            continue
        _plan_eligible(plan, station, matched.get(station.pk), held)

    # A station that is no weather point any more: its own point is kept,
    # inactive, for when it reports again; a shared one is let go.
    eligible_pks = {station.pk for station in stations}
    for station in (
        SnowStation.objects.filter(location__isnull=False)
        .exclude(pk__in=eligible_pks)
        .exclude(owns_location=True, location_active=False)
        .order_by("code", "network")
    ):
        if station.owns_location:
            plan.add(StationChange(station, UNLINKED, owns=True, active=False))
        else:
            plan.add(StationChange(station, UNLINKED))

    return plan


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
        location: Its own point, which nothing else reaches.

    """
    fields = location.move_to(station.latitude, station.longitude)
    location.elevation_m = station.elevation_m
    location.name = _point_name(station)
    location.save(update_fields=sorted({*fields, "elevation_m", "name", "updated_at"}))


def _point_name(station: SnowStation) -> str:
    """Return the name a station's own point carries.

    SLF's label, cut to ``Location.name``'s length: ``SnowStation.label``
    allows 128 characters and ``Location.name`` 120, and one long label
    must not fail the whole ``--commit`` transaction.

    Args:
        station: The station.

    Returns:
        The name.

    """
    max_length = Location._meta.get_field("name").max_length or 120
    return station.label[:max_length]


def apply_plan(plan: LinkPlan) -> None:
    """Write a plan, in one transaction.

    Args:
        plan: ``plan_links``' result.

    """
    with transaction.atomic():
        for change in plan.changes:
            if change.outcome == UNCHANGED:
                continue
            station = change.station
            if change.outcome == CREATED:
                station.location = Location.objects.create(
                    name=_point_name(station),
                    kind=_own_point_kind(station),
                    latitude=station.latitude,
                    longitude=station.longitude,
                    elevation_m=station.elevation_m,
                )
            elif change.outcome == UNLINKED and change.owns:
                # Kept, inactive: the link itself stays.
                pass
            else:
                if change.rewrite and change.location is not None:
                    _place_own_point(station, change.location)
                station.location = change.location
            station.owns_location = change.owns
            station.location_active = change.active
            station.save(
                update_fields=[
                    "location",
                    "owns_location",
                    "location_active",
                    "updated_at",
                ]
            )
            logger.info(
                "link_snow_station_locations: %s %s -> %s (owned=%s, active=%s)",
                change.outcome,
                station.code,
                station.location_id,
                change.owns,
                change.active,
            )


def regions_with_stations(observed_on: date) -> set[str]:
    """Return the micro-regions holding an active station point with weather.

    Only a point actively linked to a station and holding a ``Weather``
    row for ``observed_on`` counts, so a point made today, whose forecast
    has not been fetched yet, covers no region. One query for the points,
    and ``regions_for_points``' one over the region boundaries.

    Args:
        observed_on: The day the point must have weather for.

    Returns:
        Region ids, such as ``CH-4115``.

    """
    points = list(
        Location.objects.filter(
            snow_stations__location_active=True, weather__observed_on=observed_on
        )
        .distinct()
        .values_list("latitude", "longitude")
    )
    if not points:
        return set()
    return {
        region.region_id for region in regions_for_points(points) if region is not None
    }
