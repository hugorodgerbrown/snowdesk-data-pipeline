"""
tests/mcp_server/test_trip_tools.py — Tests for apps.mcp_server.trip_tools (SNOW-1512).

Planning a trip through Claude: ``find_trip_options`` near a place (the
skier's own routes and SAC tours, nobody else's routes; each option's
danger per crossed region, exposure, forecast, ascent and time; limits that
reorder and never drop; a change of day reported), ``create_trip`` and
``update_trip`` (preview writes nothing, commit writes through the trip
services, nobody else's route or trip), and ``my_trips``.
"""

from __future__ import annotations

import datetime
import uuid
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test.utils import CaptureQueriesContext, override_settings
from django.urls import reverse
from freezegun import freeze_time

from apps.bulletins.models import RegionDayRating
from apps.bulletins.services.render_model import RENDER_MODEL_VERSION
from apps.mcp_server import protocol, trip_tools
from apps.mcp_server.tools import ToolError
from apps.regions.models import MicroRegion
from apps.routes.models import Route, SkiTour
from apps.trips.models import Trip, TripParticipant
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    RouteFactory,
    SkiTourFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
    WeatherFactory,
    following_days,
)

pytestmark = pytest.mark.django_db

TODAY = datetime.date(2026, 3, 12)
SATURDAY = datetime.date(2026, 3, 14)
SUNDAY = datetime.date(2026, 3, 15)
VERBIER = (46.10, 7.23)

_SQUARE = {
    "type": "Polygon",
    "coordinates": [
        [[7.0, 45.9], [7.5, 45.9], [7.5, 46.3], [7.0, 46.3], [7.0, 45.9]],
    ],
}


@pytest.fixture(autouse=True)
def _frozen() -> Iterator[None]:
    """Freeze the clock on Thursday 12 March 2026, with no cached pool."""
    cache.clear()
    with freeze_time("2026-03-12 09:00:00"):
        yield


@pytest.fixture(autouse=True)
def _no_sampling() -> Iterator[None]:
    """Keep the terrain walkers off the tile origin."""
    with (
        patch("apps.trips.services.trips.enqueue_trip_slope_sampling"),
        patch("apps.routes.services.ski_tours.enqueue_route_slope_sampling"),
    ):
        yield


def _record(
    lon: float, lat: float, aspect_deg: float, *, steep: bool = True
) -> dict[str, Any]:
    """Return a three-segment terrain record climbing north from a point."""
    angle = 35.0 if steep else 15.0
    return {
        "points": [[lon, lat + i * 0.001] for i in range(4)],
        "segments": [{"angle_deg": angle, "aspect_deg": aspect_deg}] * 3,
        "heights": [2500.0, 2600.0, 2700.0, 2800.0],
    }


def _tour(
    name: str, lon: float, ascent: int, time_label: str, record: dict[str, Any]
) -> SkiTour:
    """Return an SAC tour climbing north from (``lon``, 46.10)."""
    lat = VERBIER[0]
    return SkiTourFactory.create(
        name=name,
        target_name="",
        ascent_m=ascent,
        ascent_time_label=time_label,
        geometry={
            "type": "MultiLineString",
            "coordinates": [[[lon, lat], [lon, lat + 0.003]]],
        },
        west=lon,
        south=lat,
        east=lon,
        north=lat + 0.003,
        slope_samples=record,
        urls={"en": f"https://sac.example/{name}"},
    )


def _render_model(aspects: list[str]) -> dict[str, Any]:
    """Return a built render model: one considerable wind slab above 2,400 m."""
    return {
        "version": RENDER_MODEL_VERSION,
        "source": "slf",
        "danger": {"key": "considerable", "number": "3", "subdivision": None},
        "danger_patterns": [],
        "traits": [
            {
                "category": "dry",
                "time_period": "all_day",
                "title": "Dry avalanches",
                "geography": {"source": "problems"},
                "problems": [
                    {
                        "problem_type": "wind_slab",
                        "aspects": aspects,
                        "elevation": {"lower": "2400", "upper": None},
                        "danger_rating_value": "considerable",
                    }
                ],
                "danger_level": 3,
            }
        ],
        "metadata": {"lang": "en", "unscheduled": False},
        "prose": {},
    }


def _rate(
    region: MicroRegion, day: datetime.date, rating: str, aspects: list[str]
) -> None:
    """Give ``region`` a built bulletin and a peak rating for ``day``."""
    bulletin = BulletinFactory.create(
        target_date=day,
        render_model=_render_model(aspects),
        render_model_version=RENDER_MODEL_VERSION,
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    RegionDayRatingFactory.create(region=region, date=day, max_rating=rating)


@pytest.fixture
def region() -> MicroRegion:
    """Martigny-Verbier, with Verbier pinned in it."""
    region = MicroRegionFactory.create(
        region_id="CH-4115",
        name="Martigny-Verbier",
        boundary=_SQUARE,
        centre={"lon": 7.25, "lat": 46.1},
    )
    ResortFactory.create(
        name="Verbier", region=region, latitude=VERBIER[0], longitude=VERBIER[1]
    )
    return region


@pytest.fixture
def tours(region: MicroRegion) -> dict[str, SkiTour]:
    """Three tours, nearest first: steep north, steep south, gentle."""
    return {
        "north": _tour("Mont Gelée", 7.235, 1500, "05:00 h", _record(7.235, 46.1, 0)),
        "south": _tour("Pierre Avoi", 7.26, 900, "03:00 h", _record(7.26, 46.1, 180)),
        "gentle": _tour(
            "Col de Mille", 7.30, 1100, "04:00 h", _record(7.3, 46.1, 0, steep=False)
        ),
    }


@pytest.fixture
def forecast() -> None:
    """A public forecast point at Verbier, today's row and the days after."""
    location = LocationFactory.create(
        name="Verbier", latitude=VERBIER[0], longitude=VERBIER[1], elevation_m=1520.0
    )
    ResortLocationFactory.create(location=location)
    WeatherFactory.create(location=location, observed_on=TODAY)
    following_days(location, TODAY, [73, 0, 3, 2])


@pytest.fixture
def skier() -> User:
    """The signed-in skier."""
    return UserFactory.create()


def _find(skier: User, **arguments: Any) -> dict[str, Any]:
    """Call the tool through its adapter, for Saturday near Verbier."""
    return trip_tools._handle_find_trip_options(
        {"place": "Verbier", "date": SATURDAY.isoformat(), **arguments}, skier
    )


def _names(result: dict[str, Any]) -> list[str]:
    """Return the options' names, in order."""
    return [option["name"] for option in result["options"]]


class TestFindTripOptions:
    """``find_trip_options``."""

    @pytest.fixture(autouse=True)
    def _saturday(self, region: MicroRegion, forecast: None) -> None:
        """Rate Saturday considerable, north and north-east above 2,400 m."""
        _rate(region, SATURDAY, RegionDayRating.Rating.CONSIDERABLE, ["N", "NE"])

    def test_lists_tours_near_the_place_with_everything_an_option_needs(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """Danger per region, exposure, forecast, ascent and time, nearest first."""
        result = _find(skier)
        assert _names(result) == ["Mont Gelée", "Pierre Avoi", "Col de Mille"]
        first = result["options"][0]
        assert first["kind"] == "sac_tour"
        assert first["option_id"] == str(tours["north"].source_uuid)
        assert first["danger"] == [
            {
                "region_id": "CH-4115",
                "region": "Martigny-Verbier",
                "rating": "considerable",
                "level": "3",
                "label": "Considerable (3)",
            }
        ]
        assert first["exposure"]["described_share"] == 1.0
        assert first["exposure"]["peak_rating"] == 3
        assert first["ascent_m"] == 1500
        assert first["time"] == "5 h"
        assert first["forecast"]["point"] == "Verbier"
        assert first["url"] == "https://sac.example/Mont Gelée"
        assert result["options"][1]["exposure"]["described_m"] == 0
        assert result["options"][2]["exposure"]["steep_m"] == 0
        assert result["changes"] == "No limits set: nearest first."
        assert "another day" in result["next_question"]
        assert result["summary"].startswith("3 option(s) near ")
        assert "1. Mont Gelée — danger 3 · 100% of" in result["summary"]

    def test_the_skiers_own_routes_are_included_and_nobody_elses(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """A route of mine near the place is an option; another skier's is not."""
        mine = RouteFactory.create(
            user=skier,
            name="My couloir",
            points=[[7.231, 46.1, 1600.0], [7.232, 46.11, 2400.0]],
            bounds=[7.231, 46.1, 7.232, 46.11],
        )
        RouteFactory.create(
            name="Not mine",
            points=[[7.231, 46.1, 1600.0], [7.232, 46.11, 2400.0]],
            bounds=[7.231, 46.1, 7.232, 46.11],
        )
        RouteFactory.create(  # Mine, but far away.
            user=skier, points=[[9.0, 47.0, 0.0]], bounds=[9.0, 47.0, 9.0, 47.0]
        )
        result = _find(skier)
        names = _names(result)
        assert "My couloir" in names
        assert "Not mine" not in names
        option = next(o for o in result["options"] if o["name"] == "My couloir")
        assert option["kind"] == "route"
        assert option["option_id"] == str(mine.uuid)
        assert option["url"].endswith(f"{reverse('trips:new')}?route={mine.uuid}")

    def test_a_saved_tour_is_listed_once_as_the_skiers_route(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """A tour the skier saved appears as their route, not twice."""
        RouteFactory.create(
            user=skier,
            name="Mont Gelée (mine)",
            ski_tour_uuid=tours["north"].source_uuid,
            points=[[7.235, 46.1, 2500.0], [7.235, 46.103, 2800.0]],
            bounds=[7.235, 46.1, 7.235, 46.103],
        )
        names = _names(_find(skier))
        assert "Mont Gelée (mine)" in names
        assert "Mont Gelée" not in names

    def test_an_option_with_no_slope_samples_says_so(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """No terrain record: no exposure figure, and a note saying why."""
        RouteFactory.create(
            user=skier,
            name="Unsampled",
            points=[[7.231, 46.1, 1600.0], [7.232, 46.11, 2400.0]],
            bounds=[7.231, 46.1, 7.232, 46.11],
        )
        result = _find(skier)
        option = next(o for o in result["options"] if o["name"] == "Unsampled")
        assert option["exposure"] is None
        assert "not been measured" in option["exposure_note"]
        assert "no steep-ground data" in option["line"]

    @pytest.mark.parametrize(
        ("limit", "order", "moved"),
        [
            (
                {"max_ascent_m": 1200},
                ["Pierre Avoi", "Col de Mille", "Mont Gelée"],
                "Mont Gelée (ascent 1,500 m, over 1,200 m)",
            ),
            (
                {"max_hours": 3.5},
                ["Pierre Avoi", "Mont Gelée", "Col de Mille"],
                "Col de Mille (time 4 h, over 3 h 30)",
            ),
            (
                {"avoid_aspects": ["nw", "N", "NE"]},
                ["Pierre Avoi", "Col de Mille", "Mont Gelée"],
                "Mont Gelée (334 m of steep ground facing N, NE, NW)",
            ),
        ],
    )
    def test_each_limit_reorders_and_never_drops(
        self,
        skier: User,
        tours: dict[str, SkiTour],
        limit: dict[str, Any],
        order: list[str],
        moved: str,
    ) -> None:
        """The options breaking a limit move down; every option stays."""
        result = _find(skier, **limit)
        assert _names(result) == order
        assert result["changes"].startswith("Moved down: ")
        assert moved in result["changes"]
        assert result["changes"].endswith("Nothing was dropped.")
        assert [o["rank"] for o in result["options"]] == [1, 2, 3]
        assert result["next_question"].startswith("Book Pierre Avoi?")

    def test_limits_every_option_meets_leave_the_order(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """Nothing breaks the limit: the order and the changes line say so."""
        result = _find(skier, max_ascent_m=3000)
        assert _names(result) == ["Mont Gelée", "Pierre Avoi", "Col de Mille"]
        assert "the order is unchanged" in result["changes"]

    def test_over_a_limit_and_already_last_is_not_moved_down(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """The last option breaking a limit stays last, and is named."""
        result = _find(skier, max_hours=4.5, max_ascent_m=1000)
        assert _names(result)[-1] == "Mont Gelée"
        result = _find(skier, avoid_aspects=["S"], place=None, region_id="CH-4115")
        assert "Pierre Avoi" in result["changes"]

    def test_saturday_then_sunday_recomputes_and_reports(
        self, skier: User, region: MicroRegion, tours: dict[str, SkiTour]
    ) -> None:
        """A changed day reads its own danger and rules, and says what moved."""
        _rate(region, SUNDAY, RegionDayRating.Rating.MODERATE, ["S"])
        saturday = _find(skier)
        sunday = _find(skier, date=SUNDAY.isoformat(), previous_date="2026-03-14")
        assert saturday["options"][0]["danger"][0]["level"] == "3"
        assert sunday["options"][0]["danger"][0]["level"] == "2"
        assert sunday["options"][0]["exposure"]["described_m"] == 0
        assert sunday["options"][1]["exposure"]["described_m"] == 334
        assert sunday["date"] == "2026-03-15"
        assert "Since Sat 14 Mar: Mont Gelée: danger 3 → 2" in sunday["changes"]
        assert "problem terrain 0 m → 334 m" in sunday["changes"]
        assert saturday["options"][0]["forecast"] != sunday["options"][0]["forecast"]

    def test_the_query_count_does_not_grow_with_the_options(
        self, skier: User, django_assert_max_num_queries: Any
    ) -> None:
        """Two options or eight: the same fixed number of queries, so an N+1 fails."""

        def add(n: int) -> None:
            """Add one SAC tour and one of the skier's routes."""
            lon = 7.235 + n * 0.01
            _tour(f"Tour {n}", lon, 1000, "03:00 h", _record(lon, 46.1, 0))
            RouteFactory.create(
                user=skier,
                points=[[lon, 46.1, 1600.0], [lon, 46.11, 2400.0]],
                bounds=[lon, 46.1, lon, 46.11],
                slope_samples=_record(lon, 46.1, 180),
            )

        add(0)
        with CaptureQueriesContext(connection) as two:
            assert len(_find(skier)["options"]) == 2
        for n in range(1, 4):
            add(n)
        cache.clear()
        with django_assert_max_num_queries(len(two)):
            assert len(_find(skier)["options"]) == 8
        assert len(two) <= 26

    def test_the_same_day_twice_reports_nothing_new(
        self, skier: User, region: MicroRegion, tours: dict[str, SkiTour]
    ) -> None:
        """Two days alike: the comparison says they are the same."""
        _rate(region, SUNDAY, RegionDayRating.Rating.CONSIDERABLE, ["N", "NE"])
        sunday = _find(skier, date=SUNDAY.isoformat(), previous_date="2026-03-14")
        assert "Same danger and problem terrain as Sat 14 Mar." in sunday["changes"]

    def test_an_unrated_day_says_the_problem_terrain_is_not_known(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """A day no bulletin covers: no level, and exposure says so."""
        result = _find(skier, date="2026-03-20")
        first = result["options"][0]
        assert first["danger"][0]["label"] == "Not rated for this day"
        assert "no bulletin rates this day yet" in first["exposure"]["sentence"]
        assert first["forecast"] is None

    def test_nothing_near_the_place(self, skier: User) -> None:
        """No candidates: an empty list and a question to try elsewhere."""
        result = _find(skier)
        assert result["options"] == []
        assert result["summary"].startswith("No SAC tours or saved routes near")
        assert "bigger place" in result["next_question"]

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"place": "Zzzzqqq"}, "No place matching"),
            ({"place": None}, "Give a 'place'"),
            ({"place": None, "region_id": "XX-0000"}, "No region with id"),
            ({"date": "2026-03-01"}, "in the past"),
            ({"date": "soon"}, "not a valid"),
            ({"date": 5}, "must be a YYYY-MM-DD"),
            ({"max_ascent_m": -1}, "positive number"),
            ({"avoid_aspects": "N"}, "must be a list"),
            ({"avoid_aspects": ["UP"]}, "not UP"),
            ({"place": 7}, "must be a string"),
        ],
    )
    def test_bad_arguments_are_tool_errors(
        self, skier: User, arguments: dict[str, Any], message: str
    ) -> None:
        """Each malformed argument is refused with a message saying which."""
        with pytest.raises(ToolError, match=message):
            _find(skier, **arguments)

    def test_a_region_without_a_centre_is_refused(self, skier: User) -> None:
        """Nothing to search around."""
        MicroRegionFactory.create(region_id="CH-9999", centre=None)
        with pytest.raises(ToolError, match="no centre"):
            _find(skier, place=None, region_id="CH-9999")


def _create(skier: User, option: Any, **arguments: Any) -> dict[str, Any]:
    """Call ``create_trip`` through its adapter, Saturday at 07:00."""
    return trip_tools._handle_create_trip(
        {
            "option_id": str(option),
            "date": SATURDAY.isoformat(),
            "start_time": "07:00",
            "commit": True,
            **arguments,
        },
        skier,
    )


class TestCreateTrip:
    """``create_trip``."""

    def test_a_preview_writes_nothing(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """Commit false: what it would write, and no route or trip."""
        result = _create(skier, tours["north"].source_uuid, commit=False)
        assert result["committed"] is False
        assert result["saves_route"] is True
        assert result["meeting_point"]["label"] == "the start of the route"
        assert "Say yes" in result["summary"]
        assert "saved to your routes" in result["summary"]
        assert not Route.objects.exists()
        assert not Trip.objects.exists()

    def test_commit_from_an_sac_tour_saves_the_route_and_the_trip(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """The skier's copy of the tour, and a trip on it, both theirs."""
        result = _create(skier, tours["north"].source_uuid)
        route = Route.objects.get()
        trip = Trip.objects.get()
        assert route.user == skier
        assert route.ski_tour_uuid == tours["north"].source_uuid
        assert trip.created_by == skier
        assert trip.route == route
        assert trip.date == SATURDAY
        assert trip.start_time == datetime.time(7, 0)
        assert result["committed"] is True
        assert result["trip_id"] == str(trip.uuid)

    def test_the_link_is_the_trip_page_and_no_share_link_is_minted(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """An absolute trips:detail URL, and the share token stays null."""
        result = _create(skier, tours["north"].source_uuid)
        trip = Trip.objects.get()
        assert result["url"].startswith("http")
        assert result["url"].endswith(reverse("trips:detail", args=[trip.uuid]))
        assert result["url"] in result["summary"]
        assert trip.share_token is None

    def test_a_tour_already_saved_reuses_the_skiers_copy(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """Booking a tour twice saves it once."""
        copy = RouteFactory.create(user=skier, ski_tour_uuid=tours["north"].source_uuid)
        result = _create(skier, tours["north"].source_uuid, commit=False)
        assert result["saves_route"] is False
        _create(skier, tours["north"].source_uuid)
        assert Route.objects.get() == copy
        assert Trip.objects.get().route == copy

    def test_commit_from_an_owned_route_makes_no_new_route(self, skier: User) -> None:
        """The skier's route as it is."""
        route = RouteFactory.create(user=skier)
        _create(skier, route.uuid, name="Saturday", description="Bring skins")
        assert Route.objects.count() == 1
        trip = Trip.objects.get()
        assert trip.route == route
        assert trip.name == "Saturday"
        assert trip.description == "Bring skins"

    def test_another_skiers_route_is_refused(self, skier: User) -> None:
        """Answered as an id that names nothing."""
        theirs = RouteFactory.create()
        with pytest.raises(ToolError, match="none of your routes"):
            _create(skier, theirs.uuid)
        assert not Trip.objects.exists()

    def test_the_meeting_point_defaults_to_the_routes_first_point(
        self, skier: User
    ) -> None:
        """No meeting point named: the start of the route."""
        route = RouteFactory.create(user=skier)
        _create(skier, route.uuid)
        point = Trip.objects.get().meeting_point
        assert (point.latitude, point.longitude) == (46.1, 7.4)

    def test_a_named_meeting_point_is_used(self, skier: User) -> None:
        """A meeting point given is where the trip meets."""
        route = RouteFactory.create(user=skier)
        result = _create(
            skier, route.uuid, meeting_latitude=46.2, meeting_longitude=7.3
        )
        point = Trip.objects.get().meeting_point
        assert (point.latitude, point.longitude) == (46.2, 7.3)
        assert "the point given" in result["summary"]

    def test_a_skier_with_25_trips_books_another(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """SNOW-1737: there is no trips cap; the 26th trip is booked."""
        TripFactory.create_batch(25, created_by=skier)

        result = _create(skier, tours["north"].source_uuid)

        assert result["committed"] is True
        assert Trip.objects.filter(created_by=skier).count() == 26
        assert Route.objects.filter(user=skier).count() == 1

    @override_settings(ROUTES_MAX_PER_USER=0)
    def test_the_route_cap_is_respected(
        self, skier: User, tours: dict[str, SkiTour]
    ) -> None:
        """Booking a tour saves a route, so a full account is refused."""
        with pytest.raises(ToolError, match="routes, the most"):
            _create(skier, tours["north"].source_uuid)

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"commit": None}, "'commit' is required"),
            ({"option_id": "nope"}, "not a uuid"),
            ({"option_id": None}, "must be a uuid"),
            ({"start_time": "7am"}, "not a valid HH:MM"),
            ({"start_time": 7}, "must be an HH:MM"),
            ({"meeting_latitude": 46.2}, "go together"),
            ({"meeting_latitude": 99, "meeting_longitude": 7}, "within ±90"),
        ],
    )
    def test_bad_arguments_are_tool_errors(
        self, skier: User, arguments: dict[str, Any], message: str
    ) -> None:
        """Each malformed argument is refused with a message saying which."""
        route = RouteFactory.create(user=skier)
        with pytest.raises(ToolError, match=message):
            _create(skier, route.uuid, **arguments)

    def test_a_route_with_no_line_is_refused(self, skier: User) -> None:
        """Nothing to meet at the start of."""
        route = RouteFactory.create(user=skier, points=[])
        with pytest.raises(ToolError, match="no line"):
            _create(skier, route.uuid)


def _update(skier: User, trip: Trip, **arguments: Any) -> dict[str, Any]:
    """Call ``update_trip`` through its adapter."""
    return trip_tools._handle_update_trip(
        {"trip_id": str(trip.uuid), "commit": True, **arguments}, skier
    )


class TestUpdateTrip:
    """``update_trip``."""

    @pytest.fixture
    def trip(self, skier: User) -> Trip:
        """A trip the skier organises, on Saturday at 07:30."""
        return TripFactory.create(created_by=skier, date=SATURDAY, name="Saturday tour")

    def test_a_non_organiser_is_refused(self, trip: Trip) -> None:
        """Even a participant cannot change it."""
        participant = TripParticipantFactory.create(trip=trip).user
        with pytest.raises(ToolError, match="only a trip you organise"):
            _update(participant, trip, date=SUNDAY.isoformat())
        trip.refresh_from_db()
        assert trip.date == SATURDAY

    def test_a_preview_writes_nothing(self, skier: User, trip: Trip) -> None:
        """Old → new, and the row as it was."""
        result = _update(
            skier, trip, date=SUNDAY.isoformat(), start_time="08:00", commit=False
        )
        assert result["committed"] is False
        assert result["diff"] == {
            "date": {"old": "2026-03-14", "new": "2026-03-15"},
            "start_time": {"old": "07:30", "new": "08:00"},
        }
        assert "Say yes" in result["summary"]
        trip.refresh_from_db()
        assert trip.date == SATURDAY

    def test_commit_changes_the_fields(self, skier: User, trip: Trip) -> None:
        """Day, time, name, note and meeting point, through the service."""
        result = _update(
            skier,
            trip,
            date=SUNDAY.isoformat(),
            start_time="07:45",
            name="Sunday tour",
            description="Earlier start",
            meeting_latitude=46.2,
            meeting_longitude=7.3,
        )
        trip.refresh_from_db()
        assert trip.date == SUNDAY
        assert trip.start_time == datetime.time(7, 45)
        assert trip.name == "Sunday tour"
        assert trip.description == "Earlier start"
        assert (trip.meeting_point.latitude, trip.meeting_point.longitude) == (
            46.2,
            7.3,
        )
        assert result["committed"] is True
        assert result["url"].endswith(reverse("trips:detail", args=[trip.uuid]))

    def test_a_time_alone_keeps_the_rest(self, skier: User, trip: Trip) -> None:
        """Only what was given changes."""
        _update(skier, trip, start_time="07:00")
        trip.refresh_from_db()
        assert trip.start_time == datetime.time(7, 0)
        assert trip.date == SATURDAY
        assert trip.name == "Saturday tour"
        assert (trip.meeting_point.latitude, trip.meeting_point.longitude) == (
            46.1,
            7.4,
        )

    def test_nothing_to_change_is_refused(self, skier: User, trip: Trip) -> None:
        """A call that would change nothing says so."""
        with pytest.raises(ToolError, match="Nothing to change"):
            _update(skier, trip, start_time="07:30")


class TestMyTrips:
    """``my_trips``."""

    def test_organised_and_joined_upcoming_trips_only(self, skier: User) -> None:
        """Mine and the ones I joined, soonest first; not past, not others'."""
        joined = TripFactory.create(date=SUNDAY, name="Joined")
        TripParticipantFactory.create(trip=joined, user=skier)
        organised = TripFactory.create(created_by=skier, date=SATURDAY, name="Mine")
        TripFactory.create(created_by=skier, date=TODAY - datetime.timedelta(days=1))
        TripFactory.create(date=SATURDAY, name="Someone else's")

        result = trip_tools._handle_my_trips({}, skier)

        assert [t["name"] for t in result["trips"]] == ["Mine", "Joined"]
        assert result["trips"][0]["organiser"] is True
        assert result["trips"][1]["organiser"] is False
        assert result["trips"][0]["trip_id"] == str(organised.uuid)
        assert "(joined)" in result["summary"]
        assert result["summary"].startswith("2 upcoming trip(s):")

    def test_no_trips(self, skier: User) -> None:
        """An empty list says so."""
        assert trip_tools.my_trips(skier)["summary"] == "No upcoming trips."


def test_the_tools_are_on_the_public_catalogue() -> None:
    """Four tools, the writes needing the trips scope."""
    tools = protocol.PUBLIC_SERVER.tools
    assert tools["find_trip_options"].reads_actor is True
    assert tools["my_trips"].reads_actor is True
    for name in ("create_trip", "update_trip"):
        assert tools[name].writes is True
        assert tools[name].required_scope == "trips"
        assert "commit" in tools[name].input_schema["required"]


def test_hours_label() -> None:
    """Durations as the app writes them."""
    assert trip_tools._hours_label(None) is None
    assert trip_tools._hours_label(45 * 60) == "45 min"
    assert trip_tools._hours_label(4 * 3600 + 5 * 60) == "4 h 05"


def test_an_unknown_tour_uuid_is_refused(skier: User) -> None:
    """A random uuid names nothing."""
    with pytest.raises(ToolError, match="find_trip_options"):
        _create(skier, uuid.uuid4())


def test_trip_participant_rows_are_written(skier: User) -> None:
    """A trip made here has its organiser on the roster, as the Plan page's."""
    _create(skier, RouteFactory.create(user=skier).uuid)
    assert TripParticipant.objects.get().user == skier


def test_a_region_name_searches_around_the_regions_centre(region: MicroRegion) -> None:
    """A place that is a region, not a resort, is its centre."""
    place = trip_tools.resolve_place("Martigny", None)
    assert (place.latitude, place.longitude) == (46.1, 7.25)


def test_a_resort_name_searches_around_its_pin(region: MicroRegion) -> None:
    """A resort is its own pin."""
    place = trip_tools.resolve_place("Verbier", None)
    assert (place.name, place.latitude, place.longitude) == ("Verbier", *VERBIER)


def test_limits_in_words() -> None:
    """The limits as the changes line names them."""
    limits = trip_tools.Limits(max_ascent_m=1200, max_hours=4, avoid=(0, 7))
    assert str(limits) == "ascent under 1,200 m; under 4 h; avoiding N, NW"
    assert str(trip_tools.Limits()) == "no limits"
    assert trip_tools.Limits().any is False


def test_stored_bounds_that_are_not_a_box_overlap_nothing() -> None:
    """A malformed ``bounds`` is never in the search box."""
    box = (7.0, 46.0, 7.5, 46.5)
    assert trip_tools._overlaps(None, box) is False
    assert trip_tools._overlaps([7.1, 46.1], box) is False
    assert trip_tools._overlaps([7.1, 46.1, 7.2, 46.2], box) is True


def test_a_one_point_line_is_sampled_at_its_point() -> None:
    """The regions of a one-point line are read at that point."""
    assert trip_tools._region_samples([[7.2, 46.1, None]]) == [(46.1, 7.2)]
    assert trip_tools._region_samples([]) == []


def test_a_record_walked_the_other_way_is_not_the_lines() -> None:
    """A record whose walk order disagrees with the line's is not held."""
    record = {**_record(7.2, 46.1, 0), "walked_reversed": True}
    tour = SkiTourFactory.create(slope_samples=record)
    assert trip_tools._held_record(tour, reverse=False) is None
    assert trip_tools._held_record(tour, reverse=True) == record


class TestExposurePhrase:
    """An option's short exposure phrase never reads unknown as zero."""

    @staticmethod
    def _exposure(**figures: Any) -> dict[str, Any]:
        """Return an exposure dict with every figure zero unless given."""
        base = {
            "steep_m": 0,
            "described_m": 0,
            "described_share": 0.0,
            "undecided_m": 0,
            "undescribed_m": 0,
            "unrated_m": 0,
            "unknown_m": 0,
        }
        return {**base, **figures}

    def test_a_day_no_bulletin_rated_is_not_zero_exposure(self) -> None:
        """All steep ground unrated: "not yet rated", never "0% … in problem terrain"."""
        phrase = trip_tools._exposure_phrase(self._exposure(steep_m=900, unrated_m=900))
        assert phrase == "900 m steep ground, day not yet rated"
        assert "0%" not in phrase

    def test_undecided_and_unrated_ground_are_kept(self) -> None:
        """Partly placed: the share, then what the bulletin cannot place or rate."""
        phrase = trip_tools._exposure_phrase(
            self._exposure(
                steep_m=900,
                described_m=300,
                described_share=0.33,
                undecided_m=200,
                unrated_m=100,
            )
        )
        assert phrase == (
            "33% of 900 m steep ground in problem terrain, "
            "200 m undecided, 100 m not yet rated"
        )

    def test_unmeasured_ground_qualifies_no_steep_ground(self) -> None:
        """Gentle where measured, unmeasured elsewhere: "found", with the gap."""
        assert (
            trip_tools._exposure_phrase(self._exposure(unknown_m=400))
            == "no steep ground found, 400 m with no terrain data"
        )
        assert trip_tools._exposure_phrase(self._exposure()) == "no steep ground"


def test_the_trip_reads_need_no_trips_scope_and_the_writes_do() -> None:
    """SNOW-1776: ``trips`` is the permission to change; reading is on ``mcp``.

    The consent page names routes and trips because of the two reads here,
    so a read that starts to need ``trips`` (or a write that stops) changes
    what the page must say.
    """
    reads = {
        n: s for n, s in trip_tools.TRIP_TOOLS.items() if s.reads_actor and not s.writes
    }
    writes = {n: s for n, s in trip_tools.TRIP_TOOLS.items() if s.writes}
    assert set(reads) == {"find_trip_options", "my_trips"}
    assert all(spec.required_scope is None for spec in reads.values())
    assert set(writes) == {"create_trip", "update_trip"}
    assert all(spec.required_scope == "trips" for spec in writes.values())
