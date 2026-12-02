"""
tests/trips/test_services_routes.py — Tests for saving a trip's route
(SNOW-824).

save_trip_route:
  writes a route owned by the CALLER, from the trip's snapshot;
  works after the organiser has deleted the source route, which is the
    whole reason it reads the snapshot rather than the FK;
  copies null ascent/descent as null, never as zero;
  carries NO timing and NO source filename — a trip is a plan, never a
    recording;
  seeds the name from the trip, falling back to the snapshot's route_name;
  refuses at settings.ROUTES_MAX_PER_USER, through the routes app's own
    cap rather than a second copy of the arithmetic.

The terrain sampling save_trip_route enqueues (SNOW-910) is covered in
tests/routes/test_slope_segments.py::TestTripSavedRoutesAreSampled, beside
the same assertions for create_route and claim_route_share — that module
owns the grid fixture and the sample_slope patch the end-to-end path needs.

save_recorded_route (SNOW-1568):
  copies the line with its times stripped, nulls the timing, the ends and
    the GPX provenance, and sets skied_on_trip;
  a second save answers the same route, with no duplicate;
  refused at the routes cap, for a non-organiser and for an unrecorded trip;
  deleting either side leaves the other.

already_saved:
  matches a timed route against its trip's time-free copy (SNOW-751);
  False for a stranger's route and for an anonymous viewer;
  True once the geometry is on the caller's account, which is what makes a
    second save a no-op.
"""

from __future__ import annotations

import datetime

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import override_settings

from apps.routes.models import Route
from apps.routes.services.routes import RouteLimitReached
from apps.trips.models import Trip
from apps.trips.services.routes import (
    already_saved,
    save_recorded_route,
    save_trip_route,
)
from apps.trips.services.trips import create_trip
from tests.factories import RouteFactory, TripFactory, UserFactory


@pytest.mark.django_db
class TestSaveTripRoute:
    """The copy, and what it deliberately does not carry."""

    def test_writes_a_route_owned_by_the_caller(self) -> None:
        """Not the organiser's: the whole point is a copy on my account."""
        trip = TripFactory.create()
        viewer = UserFactory.create()

        route = save_trip_route(viewer, trip)

        assert route.user_id == viewer.pk
        assert Route.objects.for_user(viewer).count() == 1

    def test_copies_the_geometry_from_the_snapshot(self) -> None:
        """Every field the page drew, and the same figures beside it."""
        trip = TripFactory.create()
        viewer = UserFactory.create()

        route = save_trip_route(viewer, trip)

        assert route.points == trip.points
        assert route.bounds == trip.bounds
        assert route.distance_m == trip.distance_m
        assert route.point_count == trip.point_count

    def test_survives_the_organiser_deleting_their_source_route(self) -> None:
        """The reason it reads the snapshot rather than Trip.route.

        The FK is SET_NULL, so a save that read through it would fail
        exactly when a copy is most useful.
        """
        source = RouteFactory.create()
        trip = TripFactory.create(route=source)
        source.delete()
        trip.refresh_from_db()
        assert trip.route_id is None

        route = save_trip_route(UserFactory.create(), trip)

        assert route.points == trip.points

    def test_null_elevation_is_copied_as_null(self) -> None:
        """Unknown and flat are different facts, and only one is zero."""
        trip = TripFactory.create(ascent_m=None, descent_m=None)

        route = save_trip_route(UserFactory.create(), trip)

        assert route.ascent_m is None
        assert route.descent_m is None

    def test_the_copy_carries_no_timing_and_no_filename(self) -> None:
        """A trip is a PLAN and was never a recording."""
        trip = TripFactory.create()

        route = save_trip_route(UserFactory.create(), trip)

        assert route.started_at is None
        assert route.finished_at is None
        assert route.source_filename == ""

    def test_a_recorded_trips_copy_drops_the_point_times(self) -> None:
        """A recorded trip's ``[lon, lat, ele, t]`` line is saved time-free.

        The copy nulls its timing, so a ``t`` left on each point would be
        a time with nothing to read it against.
        """
        trip = TripFactory.create(tour=True)
        assert all(len(point) == 4 for point in trip.points)

        route = save_trip_route(UserFactory.create(), trip)

        assert route.points == [point[:3] for point in trip.points]

    def test_the_name_seeds_from_the_trip(self) -> None:
        """The organiser's own words, not ours."""
        trip = TripFactory.create(name="Rosablanche", route_name="track.gpx")

        route = save_trip_route(UserFactory.create(), trip)

        assert route.name == "Rosablanche"

    def test_the_name_falls_back_to_the_snapshots_route_name(self) -> None:
        """Which is why the snapshot carries route_name at all."""
        trip = TripFactory.create(name="", route_name="Mont Fort traverse")

        route = save_trip_route(UserFactory.create(), trip)

        assert route.name == "Mont Fort traverse"

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_refuses_at_the_routes_cap(self) -> None:
        """The routes app's own cap, reused rather than re-derived."""
        viewer = UserFactory.create()
        RouteFactory.create(user=viewer)
        trip = TripFactory.create()

        with pytest.raises(RouteLimitReached):
            save_trip_route(viewer, trip)

        assert Route.objects.for_user(viewer).count() == 1

    def test_the_organisers_own_route_is_untouched(self) -> None:
        """A copy, never a transfer."""
        source = RouteFactory.create(name="Rosablanche")
        trip = TripFactory.create(route=source, created_by=source.user)

        save_trip_route(UserFactory.create(), trip)

        source.refresh_from_db()
        assert source.user_id == trip.created_by_id
        assert source.name == "Rosablanche"


@pytest.mark.django_db
class TestAlreadySaved:
    """The geometry match that makes a second save a no-op."""

    def test_false_before_the_save(self) -> None:
        """A viewer with no routes has not saved this one."""
        trip = TripFactory.create()
        assert already_saved(UserFactory.create(), trip) is False

    def test_true_after_the_save(self) -> None:
        """Exact geometry, since nothing links the copy back to the trip."""
        trip = TripFactory.create()
        viewer = UserFactory.create()
        save_trip_route(viewer, trip)

        assert already_saved(viewer, trip) is True

    def test_false_for_an_anonymous_viewer_without_a_query(self) -> None:
        """They can hold no routes, so the answer needs no database."""
        trip = TripFactory.create()
        assert already_saved(AnonymousUser(), trip) is False

    def test_another_users_copy_does_not_count(self) -> None:
        """Owner-scoped: my friend saving it is not me saving it."""
        trip = TripFactory.create()
        save_trip_route(UserFactory.create(), trip)

        assert already_saved(UserFactory.create(), trip) is False

    def test_true_for_a_timed_route_and_its_trip_s_copy(self) -> None:
        """SNOW-751: the snapshot drops ``t``, and the match ignores it."""
        viewer = UserFactory.create()
        route = RouteFactory.create(user=viewer, timed=True)
        trip = create_trip(
            viewer,
            route_uuid=route.uuid,
            date=datetime.date(2026, 3, 14),
            start_time=datetime.time(7, 30),
        )

        assert trip.points != route.points
        assert already_saved(viewer, trip) is True

    def test_a_different_track_does_not_match(self) -> None:
        """A route with the same point count but different points."""
        trip = TripFactory.create()
        viewer = UserFactory.create()
        RouteFactory.create(
            user=viewer,
            point_count=trip.point_count,
            distance_m=trip.distance_m,
            points=[[1.0, 1.0, 0.0], [1.1, 1.1, 0.0], [1.2, 1.2, 0.0]],
        )

        assert already_saved(viewer, trip) is False


@pytest.mark.django_db
class TestSaveTripRouteCrossedRegions:
    """SNOW-945: a saved route carries the trip's list."""

    def test_the_trip_list_is_carried(self) -> None:
        """The saved route crosses what the trip page said it crossed."""
        trip = TripFactory.create(crossed_regions=["CH-1", "CH-2"])

        route = save_trip_route(UserFactory.create(), trip)

        assert route.crossed_regions == ["CH-1", "CH-2"]


@pytest.mark.django_db
class TestSaveRecordedRoute:
    """SNOW-1568: Save to my routes on a recorded trip."""

    def test_the_route_is_the_line_without_its_times(self) -> None:
        """Times stripped, no timing, no ends, no provenance; linked back."""
        trip = TripFactory.create(tour=True, name="Verbier · Fri 13 Mar")

        route = save_recorded_route(trip.created_by, trip)

        assert route.user == trip.created_by
        assert route.skied_on_trip == trip
        assert route.name == "Verbier · Fri 13 Mar"
        assert all(len(point) == 3 for point in route.points)
        assert route.timing is None
        assert route.started_at is None
        assert route.finished_at is None
        assert route.gpx_element == ""
        assert route.gpx_creator == ""
        assert route.source_filename == ""
        assert route.distance_m == trip.distance_m

    def test_a_second_save_makes_no_duplicate(self) -> None:
        """Idempotent through the link."""
        trip = TripFactory.create(tour=True)

        first = save_recorded_route(trip.created_by, trip)
        second = save_recorded_route(trip.created_by, trip)

        assert first.pk == second.pk
        assert Route.objects.filter(user=trip.created_by).count() == 1

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_at_the_routes_cap_it_is_refused(self) -> None:
        """The routes cap holds through write_route_copy."""
        trip = TripFactory.create(tour=True)
        RouteFactory.create(user=trip.created_by)

        with pytest.raises(RouteLimitReached):
            save_recorded_route(trip.created_by, trip)

        assert not Route.objects.filter(skied_on_trip=trip).exists()

    def test_a_non_organiser_is_refused(self) -> None:
        """The organiser's alone."""
        trip = TripFactory.create(tour=True)

        with pytest.raises(Trip.DoesNotExist):
            save_recorded_route(UserFactory.create(), trip)

    def test_an_unrecorded_trip_is_refused(self) -> None:
        """A plan has no recorded line."""
        trip = TripFactory.create()

        with pytest.raises(ValueError):
            save_recorded_route(trip.created_by, trip)

    def test_deleting_the_trip_leaves_the_route(self) -> None:
        """Each keeps its own copy of the line."""
        trip = TripFactory.create(tour=True)
        route = save_recorded_route(trip.created_by, trip)

        trip.delete()
        route.refresh_from_db()

        assert route.skied_on_trip is None
        assert route.point_count == 3

    def test_deleting_the_route_leaves_the_trip(self) -> None:
        """And the trip's menu offers Save again."""
        trip = TripFactory.create(tour=True)
        save_recorded_route(trip.created_by, trip).delete()

        trip.refresh_from_db()

        assert trip.started_at is not None
        assert save_recorded_route(trip.created_by, trip).skied_on_trip == trip
