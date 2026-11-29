"""
tests/trips/test_naming.py — Tests for apps.trips.services.trip_naming (SNOW-1568).

trip_name:
  the nearest live, pinned resort within NAMING_RADIUS_KM of the centre of
    the track's bounds names the trip, the nearest of two winning;
  a resort past the radius, a retired one and an unpinned one do not;
  with none, the first crossed region's name does;
  with neither, the word "Trip";
  the date reads "Fri 13 Mar".

plan_again_name (SNOW-1584):
  a trip still carrying its generated name gives the place alone;
  a name the user typed is kept.
"""

from __future__ import annotations

import datetime

import pytest

from apps.trips.services.trip_naming import (
    NAMING_RADIUS_KM,
    first_region_name,
    nearest_resort_name,
    plan_again_name,
    trip_name,
)
from tests.factories import MicroRegionFactory, ResortFactory, TripFactory

# A small box centred on (46.1, 7.4), the factory resort's pin.
_BOUNDS = [7.39, 46.09, 7.41, 46.11]
_DAY = datetime.date(2026, 3, 13)


@pytest.mark.django_db
class TestTripName:
    """The place, then the date."""

    def test_the_nearest_resort_names_the_trip(self) -> None:
        """A resort at the centre of the bounds is the place."""
        ResortFactory.create(name="Verbier", geocoded=True)
        assert trip_name(_DAY, _BOUNDS, []) == "Verbier · Fri 13 Mar"

    def test_the_nearer_of_two_resorts_wins(self) -> None:
        """Two in range: the closer one."""
        ResortFactory.create(name="Far", latitude=46.15, longitude=7.4)
        ResortFactory.create(name="Near", latitude=46.101, longitude=7.4)
        assert nearest_resort_name(_BOUNDS) == "Near"

    def test_a_resort_past_the_radius_does_not_name_it(self) -> None:
        """About 0.2° of latitude is over 20 km: too far to name the place."""
        ResortFactory.create(name="Elsewhere", latitude=46.3, longitude=7.4)
        assert NAMING_RADIUS_KM < 20
        assert nearest_resort_name(_BOUNDS) == ""

    def test_a_retired_or_unpinned_resort_does_not_name_it(self) -> None:
        """Only a live resort with a pin is a place."""
        ResortFactory.create(name="Gone", geocoded=True, retired=True)
        ResortFactory.create(name="Nowhere")
        assert nearest_resort_name(_BOUNDS) == ""

    def test_the_first_crossed_region_is_the_fallback(self) -> None:
        """No resort near: the first region the track enters."""
        first = MicroRegionFactory.create(name="Martigny-Verbier")
        second = MicroRegionFactory.create(name="Val de Bagnes")
        name = trip_name(_DAY, _BOUNDS, [first.region_id, second.region_id])
        assert name == "Martigny-Verbier · Fri 13 Mar"

    def test_an_unknown_region_id_names_nothing(self) -> None:
        """A stale id is no name."""
        assert first_region_name(["XX-0"]) == ""

    def test_trip_is_the_last_fallback(self) -> None:
        """No resort and no region: "Trip"."""
        assert trip_name(_DAY, _BOUNDS, []) == "Trip · Fri 13 Mar"

    def test_no_bounds_falls_through(self) -> None:
        """An empty track has no centre to measure from."""
        ResortFactory.create(name="Verbier", geocoded=True)
        assert trip_name(_DAY, None, None) == "Trip · Fri 13 Mar"


@pytest.mark.django_db
class TestPlanAgainName:
    """SNOW-1584: a plan for another day is not named after the old day."""

    def test_a_generated_name_gives_the_place(self) -> None:
        ResortFactory.create(name="Verbier", geocoded=True)
        trip = TripFactory.create(
            tour=True, date=_DAY, bounds=_BOUNDS, crossed_regions=[]
        )
        trip.name = trip_name(_DAY, _BOUNDS, [])

        assert plan_again_name(trip) == "Verbier"

    def test_a_typed_name_is_kept(self) -> None:
        ResortFactory.create(name="Verbier", geocoded=True)
        trip = TripFactory.create(
            tour=True, date=_DAY, bounds=_BOUNDS, name="Dawn patrol"
        )

        assert plan_again_name(trip) == "Dawn patrol"

    def test_an_unnamed_plan_keeps_its_route_name(self) -> None:
        trip = TripFactory.create(name="", route_name="Pigne")

        assert plan_again_name(trip) == "Pigne"
