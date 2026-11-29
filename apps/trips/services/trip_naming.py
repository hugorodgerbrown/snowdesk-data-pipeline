"""
apps/trips/services/trip_naming.py — the name a recorded trip is given (SNOW-1568).

A GPX with times becomes a trip named by place and date, "Verbier · Fri 13
Mar", and never after the uploaded file ("suuntoapp-DownhillSkiing-…").

The place is, in order:

1. the live, pinned ``Resort`` nearest the centre of the track's bounds,
   when one lies within ``NAMING_RADIUS_KM``;
2. otherwise the name of the first ``MicroRegion`` the track crosses;
3. otherwise the word "Trip".

The date is the trip's own day, which ``write_tour`` reads in Europe/Zurich
wall-clock from the recording's start, formatted as every trip eyebrow
formats it (``D j M``). The name is written once, onto ``Trip.name`` and
``Trip.route_name``, and is the organiser's to rename afterwards.

``plan_again_name`` is the route name a plan drawn from a trip takes
(SNOW-1584): the place alone while the trip still carries its generated
name, so a plan for another day is not called "Verbier · Fri 13 Mar".

See docs/decisions/a-trip-is-a-day-a-route-is-a-line.md.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Sequence
from typing import TYPE_CHECKING

from django.utils.formats import date_format
from django.utils.translation import gettext

from apps.regions.models import MicroRegion, Resort
from track.geo import haversine_km

if TYPE_CHECKING:
    from apps.trips.models import Trip

logger = logging.getLogger(__name__)

# How far the nearest resort may be from the middle of the track and still
# name it. About the reach of one ski area: past this the resort is a
# neighbour's, and the avalanche region names the place more honestly.
NAMING_RADIUS_KM = 10.0


def _centre_of(bounds: Sequence[float]) -> tuple[float, float]:
    """Return the ``(latitude, longitude)`` at the middle of a GeoJSON bbox.

    Args:
        bounds: ``[min_lon, min_lat, max_lon, max_lat]``.

    Returns:
        The centre, latitude first.

    """
    west, south, east, north = (float(edge) for edge in bounds[:4])
    return (south + north) / 2, (west + east) / 2


def nearest_resort_name(
    bounds: Sequence[float] | None, radius_km: float = NAMING_RADIUS_KM
) -> str:
    """Return the name of the resort nearest the track's centre, or "".

    A full scan of the pinned live resorts — a few hundred rows, one
    query — as ``apps.regions.services.resort_edit`` scans them.

    Args:
        bounds: The track's GeoJSON bbox, or None.
        radius_km: The furthest a resort may be and still name the trip.

    Returns:
        The nearest resort's name, or "" when none is within ``radius_km``.

    """
    if not bounds or len(bounds) < 4:
        return ""
    latitude, longitude = _centre_of(bounds)
    best_name, best_km = "", radius_km
    for resort in Resort.objects.geocoded().select_related("location"):
        pin = resort.pin_coordinates
        if pin is None:
            continue
        distance = haversine_km(latitude, longitude, pin[0], pin[1])
        if distance <= best_km:
            best_name, best_km = resort.name, distance
    return best_name


def first_region_name(crossed_regions: Sequence[str] | None) -> str:
    """Return the name of the first region the track crosses, or "".

    Args:
        crossed_regions: ``MicroRegion.region_id`` values in first-entered
            order, as ``resolve_track_regions`` returns them.

    Returns:
        That region's name, or "" when the track crosses none.

    """
    if not crossed_regions:
        return ""
    region = (
        MicroRegion.objects.filter(region_id=crossed_regions[0]).only("name").first()
    )
    return region.name if region is not None else ""


def place_name(
    bounds: Sequence[float] | None, crossed_regions: Sequence[str] | None
) -> str:
    """Return the place a recorded trip is named after.

    Args:
        bounds: The track's GeoJSON bbox.
        crossed_regions: The regions it crosses, first-entered first.

    Returns:
        The nearest resort, else the first region, else "Trip".

    """
    return (
        nearest_resort_name(bounds)
        or first_region_name(crossed_regions)
        or gettext("Trip")
    )


def trip_name(
    day: datetime.date,
    bounds: Sequence[float] | None,
    crossed_regions: Sequence[str] | None,
) -> str:
    """Return "<place> · <Fri 13 Mar>" for a recorded trip.

    Args:
        day: The trip's date.
        bounds: The track's GeoJSON bbox.
        crossed_regions: The regions it crosses, first-entered first.

    Returns:
        The name, for ``Trip.name`` and ``Trip.route_name``.

    """
    place = place_name(bounds, crossed_regions)
    name = gettext("%(place)s · %(date)s") % {
        "place": place,
        "date": date_format(day, "D j M"),
    }
    logger.debug("Trip named %r from bounds=%s", name, bounds)
    return name


def plan_again_name(source: Trip) -> str:
    """Return the route name a plan drawn from ``source`` takes (SNOW-1584).

    A recorded trip is named "<place> · <date>" (``trip_name``), and a plan
    drawn from it is for another day, so while the trip still carries that
    generated name the plan takes the place alone, "Verbier". A name the
    user typed is theirs and is kept as it is.

    Args:
        source: The trip being planned again.

    Returns:
        The place, or the trip's own label.

    """
    label = source.display_name
    if label and label == trip_name(source.date, source.bounds, source.crossed_regions):
        return place_name(source.bounds, source.crossed_regions)
    return label
