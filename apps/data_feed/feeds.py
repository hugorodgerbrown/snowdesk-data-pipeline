"""
apps/data_feed/feeds.py — What each data feed serves, and how it is paged.

One ``Feed`` per endpoint under ``/api/data/v1/``: the queryset it reads
and how one row becomes one item. The ``Feed`` type and ``page()``, the
paging rule all four share, live in ``apps/ingest/api/paging.py``; the
``bulletins`` feed itself is ingest's (``apps/ingest/api/bulletins.py``,
SNOW-1250).

**What is served is an allowlist, not the database.** The four querysets
below are the only reads, and none of them touches a user-owned table:

* ``bulletins`` — every ``SourceBulletin`` ingest has stored: the
  provider's CAAML as normalised, plus its PDF link. Nothing derived
  (region links, day ratings, groupings, the render model) is sent; a
  client rebuilds those with its own ``upsert_bulletin``, so they are
  always its own code's output.
* ``weather`` — ``Weather`` rows for ``Location.objects.public()`` only.
  A favourite's pin is an active location too (it is fetched), but it is
  one person's saved place, so its weather never leaves production.
* ``locations`` — ``Location.objects.public()``: the curated estate a
  resort, a resort pin or a region centroid reaches. Never an anonymous
  point minted from a favourite or a field report.
* ``resorts`` — every ``Resort`` with a slug, with its region, pin, passes
  and location links as natural keys.

On v2 only (SNOW-1657), the storm grid, for staging's storm page:
``grid-points`` (terrain, nobody's place), ``grid-forecasts`` (the grid's
own live records, never a place's) and ``storm-candidates``; since
SNOW-1676, ``front-runs`` and ``fronts``, the fronts found on the grid and
a marker per run reconciled; since SNOW-1702, ``grid-hourly``, each grid
point's latest run hour by hour, trimmed to the series the weather page
reads, in pages of at most ``FEED_GRID_HOURLY_MAX_LIMIT``.

Since SNOW-1725, ``snow-stations``: SLF's stations and the depth each last
measured, public data, for staging's resort pages.

Since SNOW-999, ``tendencies``: SLF's tendency bulletins as ingest read
them (level, subdivision, hazard text), no CAAML; ingest's
``TENDENCIES_FEED``.

Paging is a keyset on ``(updated_at, id)``; see ``apps/ingest/api/paging.py``.
"""

from __future__ import annotations

import logging
from typing import Any

from django.conf import settings
from django.db.models import Prefetch, QuerySet

from apps.data_feed import contract
from apps.ingest.public import (
    BULLETINS_FEED,
    BULLETINS_FEED_V2,
    DAY_RATINGS_FEED,
    LOCATIONS_FEED,
    PASSES_FEED,
    RESORTS_FEED,
    REST_ZONES_FEED,
    SKI_NETWORK_FEED,
    SKI_TOURS_FEED,
    TENDENCIES_FEED,
    WEATHER_FEED_V2,
    Feed,
)
from apps.locations.models import Location, ResortLocation
from apps.regions.models import MicroRegion, Pass, Resort
from apps.weather.models import (
    ForecastRecord,
    Front,
    FrontRun,
    GridHourly,
    GridPoint,
    SnowStation,
    StormCandidate,
    Weather,
)

logger = logging.getLogger(__name__)

# SNOW-1702: the most GridHourly rows one page holds, unless the
# FEED_GRID_HOURLY_MAX_LIMIT setting says otherwise. A row is a week of
# hours in eight series, about 11 KB of JSON, so a page is held well under
# the shared ceiling.
GRID_HOURLY_MAX_LIMIT = 50

# ---------------------------------------------------------------------------
# Serialisers — one row, one item
# ---------------------------------------------------------------------------


def serialise_weather(weather: Weather) -> dict[str, Any]:
    """Return one location-day of weather, keyed by location uuid and day.

    Args:
        weather: A row with its ``location`` selected.

    Returns:
        The wire item.

    """
    return {
        "location": str(weather.location.uuid),
        "observed_on": contract.to_wire(weather.observed_on),
        "updated_at": contract.to_wire(weather.updated_at),
        "fields": contract.dump_fields(weather, contract.WEATHER_FIELDS),
    }


def serialise_location(location: Location) -> dict[str, Any]:
    """Return a curated location, with the regions whose centroid it is.

    Args:
        location: A row with ``micro_regions`` prefetched (slim).

    Returns:
        The wire item.

    """
    return {
        "uuid": str(location.uuid),
        "updated_at": contract.to_wire(location.updated_at),
        "fields": contract.dump_fields(location, contract.LOCATION_FIELDS),
        "centroid_of": sorted(r.region_id for r in location.micro_regions.all()),
    }


def serialise_resort(resort: Resort) -> dict[str, Any]:
    """Return a resort with its relations as natural keys.

    Args:
        resort: A row with ``region`` and ``location`` selected and
            ``passes`` and ``resort_locations`` prefetched.

    Returns:
        The wire item.

    """
    return {
        "slug": resort.slug,
        "updated_at": contract.to_wire(resort.updated_at),
        "fields": contract.dump_fields(resort, contract.RESORT_FIELDS),
        "region": resort.region.region_id,
        "location": str(resort.location.uuid) if resort.location else None,
        "passes": [
            {"slug": p.slug, "name": p.name, "website": p.website}
            for p in resort.passes.all()
        ],
        "locations": [
            {
                "location": str(link.location.uuid),
                "role": link.role,
                "is_primary": link.is_primary,
            }
            for link in resort.resort_locations.all()
        ],
    }


# ---------------------------------------------------------------------------
# Querysets — the allowlist
# ---------------------------------------------------------------------------


def _weather() -> QuerySet[Weather]:
    """Return weather for the public (curated) locations only — never a favourite's."""
    return Weather.objects.filter(
        location__in=Location.objects.public().values("pk")
    ).select_related("location")


def _locations() -> QuerySet[Location]:
    """Return the curated estate, with the regions each is the centroid of."""
    return Location.objects.public().prefetch_related(
        # The FK must be loaded: a prefetch matches each region back to its
        # location through it, and a deferred one is fetched row by row.
        Prefetch(
            "micro_regions",
            queryset=MicroRegion.objects.only("pk", "region_id", "centroid_location"),
        )
    )


def _resorts() -> QuerySet[Resort]:
    """Return every resort with a slug — a slug is the resort's key on the wire.

    Retired ones included (SNOW-1404): they carry their ``retired_*``
    fields, so a retirement, and a restore, reach the pulling instance.
    """
    # The region and pin are prefetched slim rather than joined: a
    # MicroRegion row carries its boundary polygon, and the item needs only
    # the region's code.
    return Resort.all_objects.exclude(slug="").prefetch_related(
        Prefetch("region", queryset=MicroRegion.objects.only("pk", "region_id")),
        Prefetch("location", queryset=Location.objects.only("pk", "uuid")),
        Prefetch("passes", queryset=Pass.objects.only("pk", "slug", "name", "website")),
        Prefetch(
            "resort_locations",
            queryset=ResortLocation.objects.select_related("location").only(
                "pk", "resort_id", "role", "is_primary", "location__uuid"
            ),
        ),
    )


def serialise_grid_point(point: GridPoint) -> dict[str, Any]:
    """Return one storm grid point, keyed by its coordinates (SNOW-1657).

    Args:
        point: The grid point.

    Returns:
        The wire item.

    """
    return {
        "latitude": point.latitude,
        "longitude": point.longitude,
        "updated_at": contract.to_wire(point.updated_at),
        "fields": contract.dump_fields(point, contract.GRID_POINT_FIELDS),
    }


def serialise_snow_station(station: SnowStation) -> dict[str, Any]:
    """Return one SLF station, keyed by its network and code (SNOW-1725).

    SNOW-1726: ``location`` is the ``source_uuid`` of the weather point the
    station is linked to, or None, so staging links the same point;
    ``owns_location`` and ``location_active`` travel beside it, so staging
    knows the point is the station's own and whether it is live.

    Args:
        station: The station, with its ``location`` selected.

    Returns:
        The wire item.

    """
    location = station.location
    return {
        "network": station.network,
        "code": station.code,
        "updated_at": contract.to_wire(station.updated_at),
        "fields": contract.dump_fields(station, contract.SNOW_STATION_FIELDS),
        "location": (
            str(location.source_uuid)
            if location is not None and location.source_uuid is not None
            else None
        ),
        "owns_location": station.owns_location,
        "location_active": station.location_active,
    }


def serialise_grid_forecast(record: ForecastRecord) -> dict[str, Any]:
    """Return one grid point's record for one day of one run (SNOW-1657).

    Args:
        record: A grid-owned record with its ``grid_point`` selected.

    Returns:
        The wire item; the point travels as ``[latitude, longitude]``.

    """
    point = record.grid_point
    return {
        "grid_point": [point.latitude, point.longitude] if point else None,
        "forecast_on": contract.to_wire(record.forecast_on),
        "observed_on": contract.to_wire(record.observed_on),
        "updated_at": contract.to_wire(record.updated_at),
        "fields": contract.dump_fields(record, contract.GRID_FORECAST_FIELDS),
    }


def serialise_storm_candidate(candidate: StormCandidate) -> dict[str, Any]:
    """Return one storm the detector found, keyed by run and first day (SNOW-1694).

    Its ``countries`` travel in ``fields``.

    Args:
        candidate: The storm candidate.

    Returns:
        The wire item.

    """
    return {
        "forecast_on": contract.to_wire(candidate.forecast_on),
        "first_day": contract.to_wire(candidate.first_day),
        "updated_at": contract.to_wire(candidate.updated_at),
        "fields": contract.dump_fields(candidate, contract.STORM_CANDIDATE_FIELDS),
    }


def serialise_front_run(marker: FrontRun) -> dict[str, Any]:
    """Return one run detect_fronts reconciled, keyed by its run (SNOW-1676).

    Args:
        marker: The run's marker.

    Returns:
        The wire item.

    """
    return {
        "forecast_on": contract.to_wire(marker.forecast_on),
        "updated_at": contract.to_wire(marker.updated_at),
        "fields": contract.dump_fields(marker, contract.FRONT_RUN_FIELDS),
    }


def serialise_front(front: Front) -> dict[str, Any]:
    """Return one front snapshot, keyed by run, valid_to, kind and anchor (SNOW-1676).

    Args:
        front: The front.

    Returns:
        The wire item; the anchor travels as ``[latitude, longitude]``.

    """
    return {
        "forecast_on": contract.to_wire(front.forecast_on),
        "valid_to": contract.to_wire(front.valid_to),
        "kind": front.kind,
        "anchor": [front.anchor_latitude, front.anchor_longitude],
        "updated_at": contract.to_wire(front.updated_at),
        "fields": contract.dump_fields(front, contract.FRONT_FIELDS),
    }


def serialise_grid_hourly(row: GridHourly) -> dict[str, Any]:
    """Return one grid point's latest run, hour by hour (SNOW-1702).

    Args:
        row: A row with its ``grid_point`` selected.

    Returns:
        The wire item; the point travels as ``[latitude, longitude]`` and
        ``hours`` holds only ``contract.GRID_HOURLY_COLUMNS``.

    """
    point = row.grid_point
    return {
        "grid_point": [point.latitude, point.longitude],
        "forecast_on": contract.to_wire(row.forecast_on),
        "updated_at": contract.to_wire(row.updated_at),
        "fields": {"hours": contract.trim_hours(row.hours)},
    }


def _grid_points() -> QuerySet[GridPoint]:
    """Every storm grid point."""
    return GridPoint.objects.all()


def _snow_stations() -> QuerySet[SnowStation]:
    """Every SLF station, with the point it is linked to (SNOW-1726)."""
    return SnowStation.objects.select_related("location")


def _grid_forecasts() -> QuerySet[ForecastRecord]:
    """Return the grid's own live records, never a place's."""
    return ForecastRecord.objects.filter(
        grid_point__isnull=False, source=ForecastRecord.Source.LIVE
    ).select_related("grid_point")


def _grid_hourly() -> QuerySet[GridHourly]:
    """Every grid point's latest run of hours, with its point."""
    return GridHourly.objects.select_related("grid_point")


def _grid_hourly_max_limit() -> int:
    """Return the most ``GridHourly`` rows one page holds (SNOW-1702).

    Read at call time, so ``FEED_GRID_HOURLY_MAX_LIMIT`` moves the ceiling
    with no code change; a value that is not a whole number of at least
    one falls back to ``GRID_HOURLY_MAX_LIMIT`` with a warning.
    """
    raw = getattr(settings, "FEED_GRID_HOURLY_MAX_LIMIT", GRID_HOURLY_MAX_LIMIT)
    try:
        value = int(raw)
    except TypeError, ValueError:
        value = 0
    if value < 1:
        logger.warning(
            "FEED_GRID_HOURLY_MAX_LIMIT=%r is not a whole number of at least "
            "one; using %d",
            raw,
            GRID_HOURLY_MAX_LIMIT,
        )
        return GRID_HOURLY_MAX_LIMIT
    return value


def _storm_candidates() -> QuerySet[StormCandidate]:
    """Every storm candidate."""
    return StormCandidate.objects.all()


def _front_runs() -> QuerySet[FrontRun]:
    """Every run detect_fronts reconciled."""
    return FrontRun.objects.all()


def _fronts() -> QuerySet[Front]:
    """Every front snapshot."""
    return Front.objects.all()


FEEDS: dict[str, Feed] = {
    "bulletins": BULLETINS_FEED,
    "weather": Feed("weather", _weather, serialise_weather),
    "locations": Feed("locations", _locations, serialise_location),
    "resorts": Feed("resorts", _resorts, serialise_resort),
}

# /api/data/v2/: the reference-data service's own tables, every item keyed
# by the service's uuid (a client's source_uuid) rather than production's
# own ids, tombstones included. ``weather`` is SNOW-1253's; ``locations``,
# ``passes`` and ``resorts`` SNOW-1271's; ``day-ratings`` SNOW-1270's, keyed
# by region code and day; ``ski-network`` and ``ski-tours`` SNOW-1276's,
# swisstopo's lines; ``rest-zones`` SNOW-1263's, FOEN's polygons;
# ``bulletins`` is v1's feed, served here too so one v2 token reads the
# whole service (SNOW-1272). v1 stays served until
# staging's pull has moved to pull_reference_data.
FEEDS_V2: dict[str, Feed] = {
    "bulletins": BULLETINS_FEED_V2,
    "weather": WEATHER_FEED_V2,
    "locations": LOCATIONS_FEED,
    "passes": PASSES_FEED,
    "resorts": RESORTS_FEED,
    "day-ratings": DAY_RATINGS_FEED,
    # SNOW-999: SLF's tendency bulletins, never a bulletin or a day rating.
    "tendencies": TENDENCIES_FEED,
    "ski-network": SKI_NETWORK_FEED,
    "ski-tours": SKI_TOURS_FEED,
    "rest-zones": REST_ZONES_FEED,
    # SNOW-1657: the storm grid, for staging's storm page.
    "grid-points": Feed("grid-points", _grid_points, serialise_grid_point, version=2),
    "grid-forecasts": Feed(
        "grid-forecasts",
        _grid_forecasts,
        serialise_grid_forecast,
        version=2,
        day_field="forecast_on",
    ),
    # SNOW-1702: each point's latest run, hour by hour, for the staff
    # weather page's timeline; heavy rows, so a ceiling of their own.
    "grid-hourly": Feed(
        "grid-hourly",
        _grid_hourly,
        serialise_grid_hourly,
        version=2,
        day_field="forecast_on",
        max_limit=_grid_hourly_max_limit,
    ),
    "storm-candidates": Feed(
        "storm-candidates",
        _storm_candidates,
        serialise_storm_candidate,
        version=2,
        day_field="forecast_on",
    ),
    # SNOW-1676: the fronts, and a marker per run so a client can tell a
    # run with no front from one it has not heard of.
    "front-runs": Feed(
        "front-runs",
        _front_runs,
        serialise_front_run,
        version=2,
        day_field="forecast_on",
    ),
    "fronts": Feed(
        "fronts",
        _fronts,
        serialise_front,
        version=2,
        day_field="forecast_on",
    ),
    # SNOW-1725: SLF's stations and their latest depth, for the resort page.
    "snow-stations": Feed(
        "snow-stations", _snow_stations, serialise_snow_station, version=2
    ),
}
