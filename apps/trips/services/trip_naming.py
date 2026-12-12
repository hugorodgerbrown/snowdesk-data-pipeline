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

``has_generated_name`` is that test on its own (SNOW-1652): whether a
trip's label is still the automatic place-and-date one. A past trip's row
leads with the day while it is, and with the name once it is anything
else, typed by the organiser or inherited from the route the plan was
drawn from. No provenance field is needed: the comparison is the record.

``PlaceNames`` answers the place for a whole list of trips with two
queries however long the list, so the Earlier rows' "near <place>" line
and their title test add no query per row.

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


# One resort pin: its name, latitude and longitude.
ResortPin = tuple[str, float, float]


def resort_pins() -> list[ResortPin]:
    """Return every pinned live resort as ``(name, latitude, longitude)``.

    A full scan of the pinned live resorts — a few hundred rows, one
    query — as ``apps.regions.services.resort_edit`` scans them.

    Returns:
        The pins, in the queryset's order.

    """
    pins: list[ResortPin] = []
    for resort in Resort.objects.geocoded().select_related("location"):
        pin = resort.pin_coordinates
        if pin is not None:
            pins.append((resort.name, pin[0], pin[1]))
    return pins


def nearest_resort_name(
    bounds: Sequence[float] | None,
    radius_km: float = NAMING_RADIUS_KM,
    *,
    pins: Sequence[ResortPin] | None = None,
) -> str:
    """Return the name of the resort nearest the track's centre, or "".

    Args:
        bounds: The track's GeoJSON bbox, or None.
        radius_km: The furthest a resort may be and still name the trip.
        pins: The resorts to choose from, as ``resort_pins`` returns them;
            read here when not given. ``PlaceNames`` passes one list for a
            whole page (SNOW-1652).

    Returns:
        The nearest resort's name, or "" when none is within ``radius_km``.

    """
    if not bounds or len(bounds) < 4:
        return ""
    latitude, longitude = _centre_of(bounds)
    best_name, best_km = "", radius_km
    for name, pin_latitude, pin_longitude in (
        pins if pins is not None else resort_pins()
    ):
        distance = haversine_km(latitude, longitude, pin_latitude, pin_longitude)
        if distance <= best_km:
            best_name, best_km = name, distance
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
    name = generated_name(day, place_name(bounds, crossed_regions))
    logger.debug("Trip named %r from bounds=%s", name, bounds)
    return name


def generated_name(day: datetime.date, place: str) -> str:
    """Return "<place> · <Fri 13 Mar>", the shape ``trip_name`` writes.

    Args:
        day: The trip's date.
        place: The place, as ``place_name`` gives it.

    Returns:
        The automatic name.

    """
    return gettext("%(place)s · %(date)s") % {
        "place": place,
        "date": date_format(day, "D j M"),
    }


def has_generated_name(trip: Trip, place: str | None = None) -> bool:
    """Return whether ``trip`` still carries its automatic name (SNOW-1652).

    True while its label is the "<place> · <date>" that ``trip_name``
    wrote, so a past trip's row may lead with the day instead. A name the
    organiser typed, or the name of the route a plan was drawn from, is
    not generated, and is the row's title.

    Args:
        trip: The trip, with ``name``, ``route_name``, ``date``, ``bounds``
            and ``crossed_regions`` loaded.
        place: Its place, when the caller already knows it
            (``PlaceNames.place_of``); worked out here otherwise.

    Returns:
        Whether the label is the generated one.

    """
    label = trip.display_name
    if not label:
        return False
    if place is None:
        place = place_name(trip.bounds, trip.crossed_regions)
    return label == generated_name(trip.date, place)


class PlaceNames:
    """The place each of a page's trips is near, read once (SNOW-1652).

    ``place_name`` reads the resort pins and a region's name per call,
    which is one or two queries a trip. A list of past trips asks it for
    every row, so this reads the pins once and every first-crossed
    region's name in one query, then answers from memory. Built per
    request: nothing is kept between pages.
    """

    def __init__(self, trips: Sequence[Trip]) -> None:
        """Read what the places of ``trips`` need, in two queries at most.

        Args:
            trips: The trips the page shows.

        """
        self._pins: list[ResortPin] | None = None
        first_regions = {
            trip.crossed_regions[0] for trip in trips if trip.crossed_regions
        }
        self._regions: dict[str, str] = (
            dict(
                MicroRegion.objects.filter(region_id__in=first_regions).values_list(
                    "region_id", "name"
                )
            )
            if first_regions
            else {}
        )

    def _resort_pins(self) -> list[ResortPin]:
        """Return the resort pins, read on first use."""
        if self._pins is None:
            self._pins = resort_pins()
        return self._pins

    def place_of(self, trip: Trip) -> str:
        """Return the place ``trip`` is near, or "" when nothing names it.

        The nearest resort, else the first region crossed, as
        ``place_name``; unlike it, "" rather than the word "Trip".

        Args:
            trip: One of the trips this was built for.

        Returns:
            The place's name, or "".

        """
        resort = nearest_resort_name(trip.bounds, pins=self._resort_pins())
        if resort:
            return resort
        if trip.crossed_regions:
            return self._regions.get(trip.crossed_regions[0], "")
        return ""

    def has_generated_name(self, trip: Trip) -> bool:
        """Return ``has_generated_name(trip)`` with the place read from here.

        Args:
            trip: One of the trips this was built for.

        Returns:
            Whether its label is the automatic one.

        """
        return has_generated_name(trip, self.place_of(trip) or gettext("Trip"))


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
    place = place_name(source.bounds, source.crossed_regions)
    if has_generated_name(source, place):
        return place
    return source.display_name
