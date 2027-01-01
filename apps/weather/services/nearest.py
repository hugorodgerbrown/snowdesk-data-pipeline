"""
apps/weather/services/nearest.py — the curated forecast a place borrows.

Hugo, 2026-10-28: Snowdesk decides where a forecast is fetched, because
Snowdesk pays for it. Only the curated estate (``Location.objects.fetched()``:
resort points and region centroids) is fetched. Everything else — a saved
pin, a trip's meeting point, a route's start — borrows the nearest curated
point that has a row for the day, **at any distance**, and says which point
it is, how high and how far away. "As long as we are open about where the
nearest point is, the distance doesn't matter. If it turns out it does
matter, we add more points."

By default the point is chosen by distance alone; its height is stated, not
used to choose. A resort's peak and its village can sit a thousand metres
apart, so the caption names the height and the reader judges.

**A tour may ask for a point at tour height** (SNOW-1793,
``docs/decisions/tour-forecasts-prefer-a-point-at-tour-height.md``).
``nearest_forecasts`` takes an optional ``band`` and ``band_radius_km``: the
nearest point whose height is in the band, within the radius, wins; with none,
the nearest point at any height, as before. Only the MCP's tour shortlist
passes a band. Trip pages, the map, alerts and resorts keep nearest by
distance.

**One small scan, then one row.** The candidates are every public location
with a row for the day — the estate is a few hundred points — read as bare
coordinates, so the heavy ``hourly`` and ``forecast`` columns are loaded for
the winner only. ``fetched()`` (SNOW-1608): a listed place is public but has
no weather of its own, so it lends nothing; and ``fetched()`` is inside
``public()``, so a stranger's private pin is never named on someone else's
page.

**The scan and the choice are separate helpers** (SNOW-965).
``forecast_candidates`` reads the day's candidates once and
``nearest_candidate`` picks from them, so a caller resolving many places —
``apps.map.area_items`` borrowing a forecast for every pin in a
downloaded area — pays one scan however many places it asks about.
``nearest_forecast`` is their composition, with the same tie-break: the
first candidate at the smallest distance wins.

**A list of places borrows in a fixed number of queries** (SNOW-1359).
``nearest_forecasts`` is ``nearest_forecast`` for many places at once: one
scan, one fetch of every chosen row, and the labels read from prefetched
relations by ``_prefetched_label``, the same precedence as
``forecast_label`` without its per-place queries.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple, TypeVar

from apps.locations.models import Location
from apps.weather.models import Weather
from track.geo import haversine_km

logger = logging.getLogger(__name__)

K = TypeVar("K")

# Under this a place IS the forecast point, near enough — a saved resort's
# own pin — and the caption drops the distance rather than print "0 km".
SAME_PLACE_KM = 0.1


@dataclass(frozen=True)
class NearestForecast:
    """A curated forecast point, the row read from it and how far away it is.

    Attributes:
        row: The point's ``Weather`` row for the day asked for.
        label: How the point is named — its own name, its resort's or its
            region's (``forecast_label``).
        distance_km: How far the point is from the place that borrows it.

    """

    row: Weather
    label: str
    distance_km: float

    @property
    def location(self) -> Location:
        """Return the forecast point."""
        return self.row.location

    @property
    def elevation_m(self) -> int | None:
        """Return the point's height, rounded, or None when unknown."""
        height = self.row.location.elevation_m
        return round(height) if height is not None else None

    @property
    def is_same_place(self) -> bool:
        """Return whether the point is, near enough, the place itself."""
        return self.distance_km < SAME_PLACE_KM

    def to_string(self) -> str:
        """Return the point and its distance, for logs and test failures."""
        return f"{self.label or self.location} ({self.distance_km:.1f} km)"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def forecast_label(location: Location) -> str:
    """Name a public location the way its forecast page heads it.

    Its own name, else its resort's (the resort it pins, or one it is
    linked to), else its region's — the precedence
    ``apps.public.views.location_weather`` uses, because most public
    locations are unnamed region centroids. Three small queries at most.

    Args:
        location: The forecast point.

    Returns:
        The point's name, or "" when nothing names it.

    """
    if location.name:
        return location.name
    pinned = location.pinned_resorts.first()
    if pinned is not None:
        return pinned.name
    link = location.resort_locations.select_related("resort").first()
    if link is not None:
        return link.resort.name
    region = location.micro_regions.first()
    return region.name if region is not None else ""


class ForecastCandidate(NamedTuple):
    """One public point with a row for the day, as bare coordinates.

    Attributes:
        pk: The ``Weather`` row's primary key.
        short_id: The point's ``Location.short_id`` — what the weather
            sheet's URL is addressed by.
        lat: The point's latitude.
        lon: The point's longitude.
        elevation_m: The point's height, or None when unknown.

    """

    pk: int
    short_id: str
    lat: float
    lon: float
    elevation_m: float | None = None


def forecast_candidates(observed_on: datetime.date) -> list[ForecastCandidate]:
    """Return every public point with a row for one day, as bare coordinates.

    One query, and none of the heavy ``hourly`` / ``forecast`` columns.

    Args:
        observed_on: The day whose rows count.

    Returns:
        The candidates, in the database's order — the order
        ``nearest_candidate`` breaks a tie by.

    """
    rows = (
        Weather.objects.on_date(observed_on)
        # SNOW-1608: ``fetched()``, the rows with weather of their own. A
        # listed place is public but has none; it borrows too.
        .filter(location__in=Location.objects.fetched())
        .values_list(
            "pk",
            "location__short_id",
            "location__latitude",
            "location__longitude",
            "location__elevation_m",
        )
    )
    return [
        ForecastCandidate(
            pk=pk, short_id=short_id, lat=lat, lon=lon, elevation_m=elevation
        )
        for pk, short_id, lat, lon, elevation in rows
    ]


def nearest_candidate(
    latitude: float, longitude: float, candidates: Sequence[ForecastCandidate]
) -> tuple[ForecastCandidate, float] | None:
    """Return the candidate nearest a place, and how far away it is.

    No query: the candidates are read once by ``forecast_candidates``.
    The first candidate at the smallest distance wins a tie.

    Args:
        latitude: The place's latitude.
        longitude: Its longitude.
        candidates: The day's candidates.

    Returns:
        ``(candidate, distance_km)``, or None when there are no candidates.

    """
    best: tuple[ForecastCandidate, float] | None = None
    for candidate in candidates:
        distance = haversine_km(latitude, longitude, candidate.lat, candidate.lon)
        if best is None or distance < best[1]:
            best = (candidate, distance)
    return best


def _in_band(candidate: ForecastCandidate, band: tuple[float, float]) -> bool:
    """Return whether a candidate's height is inside ``band``, ends included."""
    height = candidate.elevation_m
    return height is not None and band[0] <= height <= band[1]


def preferred_candidate(
    latitude: float,
    longitude: float,
    candidates: Sequence[ForecastCandidate],
    band: tuple[float, float],
    band_radius_km: float,
) -> tuple[ForecastCandidate, float] | None:
    """Return the nearest candidate in a height band near a place, else the nearest.

    No query. A candidate in ``band`` (ends included, unknown height never)
    within ``band_radius_km`` of the place wins, nearest first; with none,
    ``nearest_candidate``'s answer.

    Args:
        latitude: The place's latitude.
        longitude: Its longitude.
        candidates: The day's candidates.
        band: ``(lowest_m, highest_m)``.
        band_radius_km: How far a point in the band may be.

    Returns:
        ``(candidate, distance_km)``, or None when there are no candidates.

    """
    in_band = [c for c in candidates if _in_band(c, band)]
    best = nearest_candidate(latitude, longitude, in_band)
    if best is not None and best[1] <= band_radius_km:
        return best
    return nearest_candidate(latitude, longitude, candidates)


def nearest_forecast(
    latitude: float, longitude: float, observed_on: datetime.date
) -> NearestForecast | None:
    """Return the nearest curated forecast point to a place, for one day.

    Args:
        latitude: The place's latitude — a pin, a meeting point, a route's
            start.
        longitude: Its longitude.
        observed_on: The day whose row is read: today for a live forecast,
            a past day for the record of what was known then.

    Returns:
        The nearest public point with a row for ``observed_on``, or None
        when no public point has one (an empty estate, or a day nothing
        was fetched).

    """
    best = nearest_candidate(latitude, longitude, forecast_candidates(observed_on))
    if best is None:
        return None
    candidate, distance = best
    row = Weather.objects.select_related("location").get(pk=candidate.pk)
    return NearestForecast(
        row=row, label=forecast_label(row.location), distance_km=distance
    )


def _prefetched_label(location: Location) -> str:
    """Name a point as ``forecast_label`` does, from prefetched relations.

    The same precedence (its own name, a resort it pins, a resort it is
    linked to, its region), read from ``.all()`` so a location fetched by
    ``nearest_forecasts`` costs no further query.
    """
    if location.name:
        return location.name
    for resort in location.pinned_resorts.all():
        return resort.name
    for link in location.resort_locations.all():
        return link.resort.name
    for region in location.micro_regions.all():
        return region.name
    return ""


def nearest_forecasts(
    points: Mapping[K, tuple[float, float]],
    observed_on: datetime.date,
    *,
    band: tuple[float, float] | None = None,
    band_radius_km: float = 0.0,
) -> dict[K, NearestForecast]:
    """Return the nearest curated forecast for each of many places.

    ``nearest_forecast`` for a list, in a fixed number of queries however
    many places there are: the day's candidates once, then every chosen row
    with its location and the relations its label is read from.

    Args:
        points: Each place's ``(latitude, longitude)``, by any key.
        observed_on: The day whose rows are read.
        band: Optional ``(lowest_m, highest_m)``: prefer the nearest point
            in this height band within ``band_radius_km`` (SNOW-1793,
            ``preferred_candidate``). Off by default.
        band_radius_km: How far a point in the band may be.

    Returns:
        A ``NearestForecast`` per key; a key is absent when no public point
        has a row for the day.

    """
    if not points:
        return {}
    candidates = forecast_candidates(observed_on)
    chosen: dict[K, tuple[int, float]] = {}
    for key, (lat, lon) in points.items():
        best = (
            preferred_candidate(lat, lon, candidates, band, band_radius_km)
            if band is not None
            else nearest_candidate(lat, lon, candidates)
        )
        if best is not None:
            chosen[key] = (best[0].pk, best[1])
    rows = (
        Weather.objects.filter(pk__in={pk for pk, _ in chosen.values()})
        .select_related("location")
        .prefetch_related(
            "location__pinned_resorts",
            "location__resort_locations__resort",
            "location__micro_regions",
        )
    )
    by_pk = {row.pk: row for row in rows}
    labels = {pk: _prefetched_label(row.location) for pk, row in by_pk.items()}
    return {
        key: NearestForecast(row=by_pk[pk], label=labels[pk], distance_km=distance)
        for key, (pk, distance) in chosen.items()
        if pk in by_pk
    }
