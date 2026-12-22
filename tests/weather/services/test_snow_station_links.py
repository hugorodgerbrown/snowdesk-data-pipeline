"""
tests/weather/services/test_snow_station_links.py — SLF snow stations as weather points (SNOW-1726).

Which stations are weather points, which resort points take a station
(1 km and 100 m, nearest first, one to one), the station's own point when
nothing does, what a re-run and a withdrawal do, and which regions hold a
station.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest
from django.utils import timezone

from apps.locations.models import Location
from apps.weather.models import SnowStation
from apps.weather.services.snow_station_links import (
    CREATED,
    LINKED,
    MOVED,
    RELINKED,
    UNCHANGED,
    UNLINKED,
    apply_plan,
    plan_links,
    regions_with_stations,
)
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
)

pytestmark = pytest.mark.django_db

# The station factory's point: near Verbier, at 2,200 m.
LAT, LON, HEIGHT = 46.08, 7.25, 2200.0
# A degree of latitude is about 111.2 km, so these sit just inside and just
# outside 1 km due north.
INSIDE_KM = 0.0089
OUTSIDE_KM = 0.0091


def _resort_point(**overrides: Any) -> Location:
    """Return a resort's linked point at the station's spot, fields overridden."""
    values = {"latitude": LAT, "longitude": LON, "elevation_m": HEIGHT}
    values.update(overrides)
    link = ResortLocationFactory.create(
        **{f"location__{name}": value for name, value in values.items()}
    )
    return link.location


def _link(now: dt.datetime | None = None) -> dict[str, int]:
    """Plan and apply, returning the counts."""
    plan = plan_links(now or timezone.now())
    apply_plan(plan)
    return plan.counts


def _location_of(station: SnowStation) -> Location | None:
    """Return the station's linked point, read fresh."""
    station.refresh_from_db()
    return station.location


class TestTolerance:
    """A resort point takes a station within 1 km and 100 m, both."""

    def test_just_inside_one_kilometre_matches(self) -> None:
        """0.99 km away: the resort point takes the station."""
        point = _resort_point(latitude=LAT + INSIDE_KM)
        station = SnowStationFactory.create()
        assert _link()[LINKED] == 1
        assert _location_of(station) == point

    def test_just_outside_one_kilometre_does_not(self) -> None:
        """1.01 km away: the station gets a point of its own."""
        point = _resort_point(latitude=LAT + OUTSIDE_KM)
        station = SnowStationFactory.create()
        assert _link()[CREATED] == 1
        assert _location_of(station) != point

    def test_one_hundred_metres_higher_matches(self) -> None:
        """Exactly 100 m of height is within the rule."""
        point = _resort_point(elevation_m=HEIGHT + 100)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == point

    def test_one_hundred_and_one_metres_lower_does_not(self) -> None:
        """101 m of height is outside it, however close."""
        point = _resort_point(elevation_m=HEIGHT - 101)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != point

    def test_a_point_of_unknown_height_never_matches(self) -> None:
        """Without a height the 100 m rule cannot be checked."""
        point = _resort_point(elevation_m=None)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != point

    def test_a_resort_pin_matches(self) -> None:
        """A resort's pin is a resort point too."""
        pin = LocationFactory.create(
            anonymous=True, latitude=LAT, longitude=LON, elevation_m=HEIGHT
        )
        ResortFactory.create(location=pin)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == pin


class TestEligibility:
    """Only Swiss depth stations reporting in the last fortnight are points."""

    @pytest.mark.parametrize("station_type", ["WIND", "FLOWCAPT"])
    def test_a_ridge_station_is_ignored(self, station_type: str) -> None:
        """The wind strips the snow where it stands: never a weather point."""
        station = SnowStationFactory.create(station_type=station_type)
        assert _link() == dict.fromkeys(
            (CREATED, LINKED, RELINKED, UNLINKED, MOVED, UNCHANGED), 0
        )
        assert _location_of(station) is None

    def test_a_foreign_station_is_ignored(self) -> None:
        """SLF lists a few stations over the border; they are not ours."""
        station = SnowStationFactory.create(country="IT")
        _link()
        assert _location_of(station) is None

    def test_a_station_silent_for_a_fortnight_is_ignored(self) -> None:
        """Fifteen days since its last depth: no weather point."""
        station = SnowStationFactory.create(
            measured_at=timezone.now() - dt.timedelta(days=15)
        )
        _link()
        assert _location_of(station) is None

    def test_a_study_plot_is_a_weather_point(self) -> None:
        """An observer's plot has no type and is a village point."""
        station = SnowStationFactory.create(
            network=SnowStation.Network.STUDY_PLOT, station_type="", label="Arolla"
        )
        _link()
        point = _location_of(station)
        assert point is not None
        assert point.kind == Location.KIND.VILLAGE


class TestNeverMatched:
    """A listed place, a region centroid and a user's point never take a station."""

    def test_a_listed_place_does_not_match(self) -> None:
        """A place buys no weather, so the station gets its own point."""
        place = LocationFactory.create(
            place=True, latitude=LAT, longitude=LON, elevation_m=HEIGHT
        )
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != place
        assert place in Location.objects.places()

    def test_a_region_centroid_does_not_match(self) -> None:
        """A centroid stands for its region."""
        centroid = LocationFactory.create(
            anonymous=True, latitude=LAT, longitude=LON, elevation_m=HEIGHT
        )
        MicroRegionFactory.create(centroid_location=centroid)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != centroid

    def test_a_centroid_a_resort_reaches_does_not_match(self) -> None:
        """A resort point that is also a centroid stays the region's."""
        point = _resort_point()
        MicroRegionFactory.create(centroid_location=point)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != point

    def test_a_users_point_does_not_match(self) -> None:
        """A favourite's pin is private."""
        favourite = FavouriteFactory.create(
            location__latitude=LAT,
            location__longitude=LON,
            location__elevation_m=HEIGHT,
        )
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != favourite.location


class TestOneToOne:
    """Nearest first; one station a point and one point a station."""

    def test_two_stations_near_one_point_the_nearer_takes_it(self) -> None:
        """The farther station gets a point of its own."""
        point = _resort_point()
        near = SnowStationFactory.create(latitude=LAT + 0.001)
        far = SnowStationFactory.create(latitude=LAT + 0.005)
        counts = _link()
        assert _location_of(near) == point
        assert _location_of(far) not in (None, point)
        assert (counts[LINKED], counts[CREATED]) == (1, 1)

    def test_one_station_near_two_points_takes_the_nearer(self) -> None:
        """The farther point keeps its own forecast."""
        near = _resort_point(latitude=LAT + 0.001)
        far = _resort_point(latitude=LAT + 0.005)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == near
        assert not far.snow_stations.exists()

    def test_at_one_distance_the_smaller_height_gap_wins(self) -> None:
        """Distance ties are broken by the height difference."""
        higher = _resort_point(elevation_m=HEIGHT + 80)
        closer = _resort_point(elevation_m=HEIGHT + 10)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == closer
        assert not higher.snow_stations.exists()

    def test_a_full_tie_goes_to_the_lower_station_code(self) -> None:
        """Two stations at one spot: the code first in order wins."""
        point = _resort_point()
        second = SnowStationFactory.create(code="ZZZ1")
        first = SnowStationFactory.create(code="AAA1")
        _link()
        assert _location_of(first) == point
        assert _location_of(second) != point

    def test_the_arolla_case_a_resort_pin_beside_a_centroid(self) -> None:
        """A resort pin and a centroid by one station: the resort takes it."""
        centroid = LocationFactory.create(
            anonymous=True, latitude=LAT, longitude=LON, elevation_m=HEIGHT
        )
        MicroRegionFactory.create(centroid_location=centroid)
        pin = LocationFactory.create(
            anonymous=True,
            latitude=LAT + 0.002,
            longitude=LON,
            elevation_m=HEIGHT + 30,
        )
        ResortFactory.create(location=pin)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == pin
        # The pin keeps its own coordinate; only the forecast moves.
        pin.refresh_from_db()
        assert pin.latitude == LAT + 0.002
        assert pin.forecast_point() == (LAT, LON, HEIGHT)


class TestOwnPoint:
    """A station nothing matches is a named point of its own."""

    def test_an_unmatched_station_creates_a_named_public_fetched_point(self) -> None:
        """Named as SLF names it, at its height, kind by network."""
        station = SnowStationFactory.create(label="Lac des Vaux", elevation_m=2580)
        assert _link()[CREATED] == 1
        point = _location_of(station)
        assert point is not None
        assert (point.name, point.kind) == ("Lac des Vaux", Location.KIND.MID)
        assert (point.latitude, point.longitude, point.elevation_m) == (
            LAT,
            LON,
            2580,
        )
        assert point in Location.objects.public()
        assert point in Location.objects.fetched()

    def test_a_rerun_changes_nothing(self) -> None:
        """A second run finds every station where the first left it."""
        _resort_point()
        SnowStationFactory.create()
        SnowStationFactory.create(latitude=46.3)
        _link()
        counts = _link()
        assert counts[UNCHANGED] == 2
        assert sum(counts.values()) == 2
        assert Location.objects.count() == 2

    def test_the_own_point_follows_a_moved_station(self) -> None:
        """SLF re-places a station: its own point moves, renamed and re-heighted."""
        station = SnowStationFactory.create(label="Old name")
        _link()
        point = _location_of(station)
        assert point is not None
        point.what3words = "filled.count.soap"
        point.save()
        SnowStation.objects.filter(pk=station.pk).update(
            latitude=46.2, elevation_m=2400, label="New name"
        )
        assert _link()[MOVED] == 1
        point.refresh_from_db()
        assert (point.latitude, point.elevation_m, point.name) == (
            46.2,
            2400,
            "New name",
        )
        assert _location_of(station) == point
        # Last: mypy narrows the column to None from here on.
        assert point.what3words is None

    def test_a_station_back_from_silence_takes_up_its_old_point(self) -> None:
        """A study plot silent all summer reuses its point in the winter."""
        station = SnowStationFactory.create(label="Arolla")
        _link()
        point = _location_of(station)
        SnowStation.objects.filter(pk=station.pk).update(
            measured_at=timezone.now() - dt.timedelta(days=30)
        )
        assert _link()[UNLINKED] == 1
        SnowStation.objects.filter(pk=station.pk).update(measured_at=timezone.now())
        assert _link()[LINKED] == 1
        assert _location_of(station) == point
        assert Location.objects.count() == 1


class TestWithdrawal:
    """A station that stops being a weather point loses its link."""

    def test_a_station_reclassified_as_wind_is_unlinked(self) -> None:
        """Its resort point keeps its own forecast again."""
        point = _resort_point()
        station = SnowStationFactory.create()
        _link()
        SnowStation.objects.filter(pk=station.pk).update(station_type="WIND")
        assert _link()[UNLINKED] == 1
        assert _location_of(station) is None
        point.refresh_from_db()
        assert point.forecast_point() == (LAT, LON, HEIGHT)

    def test_a_silent_station_is_unlinked_and_its_point_leaves_public(self) -> None:
        """Its own point is no longer public, fetched or mirrored."""
        station = SnowStationFactory.create()
        _link()
        point = _location_of(station)
        SnowStation.objects.filter(pk=station.pk).update(
            measured_at=timezone.now() - dt.timedelta(days=15)
        )
        _link()
        assert _location_of(station) is None
        assert point not in Location.objects.public()
        assert point not in Location.objects.fetched()

    def test_a_station_moved_beyond_reach_is_relinked_to_its_own_point(self) -> None:
        """Moved 2 km from the resort point it shared: a point of its own."""
        point = _resort_point()
        station = SnowStationFactory.create()
        _link()
        SnowStation.objects.filter(pk=station.pk).update(latitude=LAT + 0.02)
        assert _link()[CREATED] == 1
        assert _location_of(station) not in (None, point)
        assert not point.snow_stations.exists()

    def test_a_dry_plan_writes_nothing(self) -> None:
        """``plan_links`` alone counts but does not write."""
        SnowStationFactory.create()
        assert plan_links(timezone.now()).counts[CREATED] == 1
        assert not Location.objects.exists()


class TestRegionsWithStations:
    """The regions that hold a station-linked point."""

    def test_only_the_region_holding_a_station_point(self) -> None:
        """A region with no station point is not named."""
        holding = MicroRegionFactory.create(
            region_id="CH-4115",
            boundary={
                "type": "Polygon",
                "coordinates": [
                    [[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]
                ],
            },
        )
        MicroRegionFactory.create(
            region_id="CH-4116",
            boundary={
                "type": "Polygon",
                "coordinates": [
                    [[8.0, 46.0], [8.5, 46.0], [8.5, 46.5], [8.0, 46.5], [8.0, 46.0]]
                ],
            },
        )
        SnowStationFactory.create()
        _link()
        assert regions_with_stations() == {holding.region_id}

    def test_none_without_a_station_point(self) -> None:
        """No link, no region."""
        assert regions_with_stations() == set()
