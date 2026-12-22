"""
tests/weather/services/test_snow_station_links.py — SLF snow stations as weather points (SNOW-1726).

Which stations are weather points, which resort points take a station
(1 km and 100 m, nearest first, one to one, curated and unretired), the
station's own point when nothing does, that only an owned point is ever
rewritten, what a re-run and a withdrawal do, a silent station's inactive
point, and which regions hold a station point with weather.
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
    WeatherFactory,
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
    values = {
        "name": "Resort top",
        "latitude": LAT,
        "longitude": LON,
        "elevation_m": HEIGHT,
    }
    values.update(overrides)
    link = ResortLocationFactory.create(
        **{f"location__{name}": value for name, value in values.items()}
    )
    return link.location


def _curated_fields(location: Location) -> tuple[Any, ...]:
    """Return a point's name, coordinate and height, read fresh."""
    location.refresh_from_db()
    return (location.name, location.latitude, location.longitude, location.elevation_m)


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


class TestCandidates:
    """Only a curated, unretired resort's point may take a station."""

    def test_a_retired_resorts_point_does_not_match(self) -> None:
        """A retired resort is off every public surface."""
        link = ResortLocationFactory.create(
            resort__retired=True,
            location__latitude=LAT,
            location__longitude=LON,
            location__elevation_m=HEIGHT,
        )
        station = SnowStationFactory.create()
        assert _link()[CREATED] == 1
        assert _location_of(station) != link.location

    def test_a_retired_resorts_pin_does_not_match(self) -> None:
        """Its pin no more than its links."""
        pin = LocationFactory.create(
            anonymous=True, latitude=LAT, longitude=LON, elevation_m=HEIGHT
        )
        ResortFactory.create(location=pin, retired=True)
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != pin

    def test_an_uncurated_resorts_point_does_not_match(self) -> None:
        """A listed resort's point is not fetched, so takes no station."""
        link = ResortLocationFactory.create(
            resort__curated=False,
            location__latitude=LAT,
            location__longitude=LON,
            location__elevation_m=HEIGHT,
        )
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) != link.location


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

    def test_a_full_tie_goes_to_the_lower_location_id(self) -> None:
        """One station, two points at one spot and height: the older row wins."""
        first = _resort_point()
        second = _resort_point()
        assert first.pk < second.pk
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == first
        assert not second.snow_stations.exists()

    def test_a_nearer_resort_point_takes_the_station_over(self) -> None:
        """A point added nearer than the one it shares: relinked."""
        farther = _resort_point(latitude=LAT + 0.005)
        station = SnowStationFactory.create()
        _link()
        nearer = _resort_point()
        assert _link()[RELINKED] == 1
        assert _location_of(station) == nearer
        assert not farther.snow_stations.exists()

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
        station.refresh_from_db()
        assert station.owns_location
        assert station.location_active

    def test_a_label_longer_than_a_location_name_is_cut(self) -> None:
        """A 128-character label fits Location.name's 120, not the commit."""
        station = SnowStationFactory.create(label="x" * 128)
        assert _link()[CREATED] == 1
        point = _location_of(station)
        assert point is not None
        assert point.name == "x" * 120

    def test_a_shared_resort_point_is_not_owned(self) -> None:
        """A station on a resort point does not own it."""
        _resort_point()
        station = SnowStationFactory.create()
        _link()
        station.refresh_from_db()
        assert not station.owns_location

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

    def test_a_resort_point_taking_the_station_releases_its_own(self) -> None:
        """The own point is let go, and owning passes to no one."""
        station = SnowStationFactory.create()
        _link()
        own = _location_of(station)
        resort = _resort_point()
        assert _link()[RELINKED] == 1
        assert _location_of(station) == resort
        station.refresh_from_db()
        assert not station.owns_location
        assert own not in Location.objects.public()


class TestOwnershipIsStored:
    """Only a point the station owns is ever rewritten (SNOW-1726 review)."""

    def _linked_resort_point(self) -> tuple[SnowStation, Location, tuple[Any, ...]]:
        """Link a station to a resort point, then move and rename the station.

        Returns:
            The station, the point and the point's fields before the re-run.

        """
        point = _resort_point()
        station = SnowStationFactory.create()
        _link()
        assert _location_of(station) == point
        SnowStation.objects.filter(pk=station.pk).update(
            latitude=LAT + 0.001, elevation_m=HEIGHT + 20, label="Renamed station"
        )
        return station, point, _curated_fields(point)

    def test_a_resort_point_that_becomes_a_centroid_is_not_rewritten(self) -> None:
        """No longer a candidate; let go, its name, place and height kept."""
        station, point, before = self._linked_resort_point()
        MicroRegionFactory.create(centroid_location=point)
        assert _link()[CREATED] == 1
        assert _curated_fields(point) == before
        assert _location_of(station) != point

    def test_a_resort_point_whose_height_is_cleared_keeps_its_link(self) -> None:
        """A height cleared for a while: the link stays, the point untouched."""
        station, point, before = self._linked_resort_point()
        Location.objects.filter(pk=point.pk).update(elevation_m=None)
        counts = _link()
        assert counts[UNCHANGED] == 1
        assert sum(counts.values()) == 1
        assert _curated_fields(point) == (*before[:3], None)
        assert _location_of(station) == point

    def test_a_point_whose_resort_link_is_removed_is_not_rewritten(self) -> None:
        """No resort reaches it now; let go, not taken as the station's own."""
        station, point, before = self._linked_resort_point()
        point.resort_locations.all().delete()
        assert _link()[CREATED] == 1
        assert _curated_fields(point) == before
        assert _location_of(station) != point

    def test_an_own_point_a_region_takes_up_is_not_rewritten(self) -> None:
        """Owned, but now a region's centroid: left as the region has it."""
        station = SnowStationFactory.create(label="Lac des Vaux")
        _link()
        own = _location_of(station)
        assert own is not None
        MicroRegionFactory.create(centroid_location=own)
        before = _curated_fields(own)
        SnowStation.objects.filter(pk=station.pk).update(
            latitude=LAT + 0.001, label="Renamed station"
        )
        assert _link()[CREATED] == 1
        assert _curated_fields(own) == before
        assert _location_of(station) != own


class TestInactivePoint:
    """A silent station keeps its own point, inactive, and takes it up again."""

    def _silence(self, station: SnowStation, days: int = 30) -> None:
        """Make ``station``'s last depth ``days`` old."""
        SnowStation.objects.filter(pk=station.pk).update(
            measured_at=timezone.now() - dt.timedelta(days=days)
        )

    def test_a_silent_station_keeps_its_point_inactive(self) -> None:
        """Kept and owned, but no weather point."""
        station = SnowStationFactory.create()
        _link()
        point = _location_of(station)
        self._silence(station)
        assert _link()[UNLINKED] == 1
        assert _location_of(station) == point
        assert (station.owns_location, station.location_active) == (True, False)
        assert point not in Location.objects.public()
        assert point not in Location.objects.fetched()
        assert point not in Location.objects.places()
        assert point not in Location.objects.orphaned()

    def test_an_inactive_point_is_left_alone_on_a_rerun(self) -> None:
        """Nothing to do for a station already inactive."""
        station = SnowStationFactory.create()
        _link()
        self._silence(station)
        _link()
        assert sum(_link().values()) == 0

    def test_a_station_back_from_silence_takes_up_its_old_point(self) -> None:
        """A study plot silent all summer reuses its point in the winter."""
        station = SnowStationFactory.create(label="Arolla")
        _link()
        point = _location_of(station)
        self._silence(station)
        _link()
        SnowStation.objects.filter(pk=station.pk).update(measured_at=timezone.now())
        assert _link()[LINKED] == 1
        assert _location_of(station) == point
        assert station.location_active
        assert Location.objects.count() == 1

    def test_a_station_back_somewhere_else_moves_its_point(self) -> None:
        """Back from silence, re-placed by SLF: the same point, moved."""
        station = SnowStationFactory.create()
        _link()
        point = _location_of(station)
        self._silence(station)
        _link()
        SnowStation.objects.filter(pk=station.pk).update(
            measured_at=timezone.now(), latitude=46.2
        )
        assert _link()[MOVED] == 1
        assert _location_of(station) == point
        assert station.location_active
        assert point is not None
        point.refresh_from_db()
        assert point.latitude == 46.2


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

    def test_a_silent_station_lets_its_resort_point_go(self) -> None:
        """A shared point is unlinked, not kept inactive."""
        point = _resort_point()
        station = SnowStationFactory.create()
        _link()
        SnowStation.objects.filter(pk=station.pk).update(
            measured_at=timezone.now() - dt.timedelta(days=15)
        )
        assert _link()[UNLINKED] == 1
        assert _location_of(station) is None
        assert _curated_fields(point) == ("Resort top", LAT, LON, HEIGHT)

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
        station = SnowStationFactory.create()
        _link()
        today = timezone.localdate()
        WeatherFactory.create(location=_location_of(station), observed_on=today)
        assert regions_with_stations(today) == {holding.region_id}

    def test_a_point_without_weather_for_the_day_covers_nothing(self) -> None:
        """A point made since the last fetch holds no region yet."""
        MicroRegionFactory.create(
            region_id="CH-4115",
            boundary={
                "type": "Polygon",
                "coordinates": [
                    [[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]
                ],
            },
        )
        SnowStationFactory.create()
        _link()
        assert regions_with_stations(timezone.localdate()) == set()

    def test_none_without_a_station_point(self) -> None:
        """No link, no region."""
        assert regions_with_stations(timezone.localdate()) == set()
