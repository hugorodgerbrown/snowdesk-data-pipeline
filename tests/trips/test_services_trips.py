"""
tests/trips/test_services_trips.py — Tests for apps.trips.services.trips.

create_trip:
  copies the snapshot from the source route, nulls included;
  writes the organiser's own participant row;
  mints a per-trip anonymous Location for the meeting point, defaulting to
    the route's FIRST coordinate and honouring an explicit override;
  never reuses another trip's Location for the same coordinates;
  refuses a route belonging to somebody else;
  enforces settings.TRIPS_MAX_PER_USER, and counts organised trips only;
  the snapshot does NOT move when the source route is later renamed,
    edited or deleted.

update_trip:
  edits the plan and moves the trip's own Location in place;
  clears the cached three word address when the pin MOVES, and keeps it
    when the edit leaves the coordinate alone (a conversion is billed);
  is organiser-scoped.

delete_trip / delete_trips_for_user:
  sweep the minted Location, leave a curated one alone, and are
    organiser-scoped; a tour goes with its roster and meeting point, and a
    plan's delete leaves its source route (SNOW-1562).

create_tour (SNOW-1562):
  the day and start are Zurich wall-clock (a UTC instant across midnight);
  it has happened, the recording on the row, the points keep t;
  the meeting point is the first point; no Route is written; the walk and
    the lift naming are queued; an untimed file is refused; at the trips
    cap nothing is written; a failure after the insert rolls it all back;
    it is named by the nearest resort, else the first region, else "Trip",
    and never by the file (SNOW-1568).

create_trip from a tour (SNOW-1562): the plan's line is time-free and it
  carries no recording; a participant may plan from it; a stranger is not
  found. SNOW-1570: a plan may be planned again, keeping its estimate.

The plan's estimate (SNOW-1570): a timed source gives planned_duration and
  planned_moving from its recording, an untimed one its duration alone;
  replace_trip_line never touches either.

attach_recording / attach_pending_recording (SNOW-1568):
  copies the recording, keeps the target's name and date, deletes the
    source; refuses a non-organiser and a target already recorded;
  Save then Add and Add then Save both leave the route linked to the target;
  the pending variant writes the stash and clears it;
  add_to_candidates is same-day, unrecorded and organised.
  SNOW-1652: attach_recording moves the Suunto ledger row to the target;
    add_to_offers lists, for a page of trips, each organised recorded
    trip's same-day unrecorded plans, leaving out a trip Add to would
    refuse; with_from_suunto marks the trips the ledger links.

create_tour's after_create (SNOW-1652) runs inside the write with the
saved tour, and a raise rolls the tour back.

Trip notes and Upload GPX (SNOW-1563; no date gate, Hugo 2026-11-26):
  save_trip_notes (SNOW-1569) saves the notes and makes a plan a trip on
    any day; blank notes leave a plan a plan, clearing them makes a trip a
    plan again unless an observation or a recording holds it, and it is
    refused for anyone but the organiser;
  organised_trip is the organiser's plan on any day, or tour;
  replace_trip_line, timed, keeps every point's t, the timing and the two
    ends, and makes a plan a trip (dated by the start in Zurich) while a
    trip that had happened keeps its day; untimed clears them and a plan
    stays a plan, and a recorded trip with nothing else becomes a plan
    again (SNOW-1569) while one with notes stays a trip; both drop the old
    terrain and edit, re-stamp the render and queue the walk (the lift
    naming for a timed file only).

The attach paths recompute has_happened on the target (SNOW-1569).
"""

from __future__ import annotations

import dataclasses
import datetime
from typing import Any
from unittest.mock import patch

import pytest
from django.test import override_settings
from django.utils import timezone

from apps.locations.models import Location
from apps.routes.models import Route
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    NoPendingUpload,
    stash_pending_upload,
)
from apps.trips.models import Trip, TripParticipant
from apps.trips.services import trips as trips_service
from apps.trips.services.routes import save_recorded_route
from apps.trips.services.trip_naming import trip_name
from apps.trips.services.trips import (
    RecordingTargetRefused,
    TripLimitReached,
    add_to_candidates,
    add_to_offers,
    attach_pending_recording,
    attach_recording,
    create_tour,
    create_trip,
    delete_trip,
    delete_trip_instance,
    delete_trips_for_user,
    organised_trip,
    rename_trip,
    replace_trip_line,
    save_trip_notes,
    update_trip,
    with_from_suunto,
)
from tests.factories import (
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    RouteFactory,
    TripFactory,
    UserFactory,
)
from tests.suunto.factories import SuuntoImportedWorkoutFactory

_DATE = datetime.date(2026, 3, 14)
_TIME = datetime.time(7, 30)


@pytest.mark.django_db
class TestCreateTripSnapshot:
    """The snapshot is copied at creation and never re-read."""

    def test_copies_the_geometry_and_figures(self) -> None:
        """Every snapshot field matches the source route."""
        route = RouteFactory.create(name="Rosablanche")
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.points == route.points
        assert trip.bounds == route.bounds
        assert trip.distance_m == route.distance_m
        assert trip.ascent_m == route.ascent_m
        assert trip.descent_m == route.descent_m
        assert trip.point_count == route.point_count
        assert trip.duration == route.duration
        assert trip.route_name == "Rosablanche"

    def test_a_timed_route_s_snapshot_has_no_time_but_keeps_its_duration(
        self,
    ) -> None:
        """SNOW-751: a trip is a plan, so ``t`` stays on the route."""
        route = RouteFactory.create(timed=True)
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        trip.refresh_from_db()
        assert trip.points == [point[:3] for point in route.points]
        assert trip.duration == route.duration == datetime.timedelta(hours=2)
        assert trip.track_render == route.track_render

    def test_a_timed_route_gives_the_plan_its_estimate(self) -> None:
        """SNOW-1570: the recording's total and moving time."""
        route = RouteFactory.create(timed=True)
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.planned_duration == datetime.timedelta(hours=2)
        assert trip.planned_moving == datetime.timedelta(hours=1, minutes=40)

    def test_an_untimed_route_gives_no_estimate(self) -> None:
        """SNOW-1570: nothing recorded, nothing estimated."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.planned_duration == route.duration
        assert trip.planned_moving is None

    def test_a_null_ascent_is_copied_as_null_never_zero(self) -> None:
        """Unknown and flat are different facts, and only one is zero."""
        route = RouteFactory.create(
            ascent_m=None,
            descent_m=None,
            points=[[7.4, 46.1, None], [7.41, 46.11, None]],
            point_count=2,
        )
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.ascent_m is None
        assert trip.descent_m is None

    def test_a_null_duration_is_copied_as_null_never_zero(self) -> None:
        """An untimed route is the common case, not a zero-length day.

        Only an activity or workout export carries per-point times; a
        route or course export carries none, and ``Route.duration`` is
        None for it. The trip must show nothing rather than "0m".
        """
        route = RouteFactory.create(started_at=None, finished_at=None)
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.duration is None

    def test_the_duration_is_a_length_not_the_route_s_timestamps(self) -> None:
        """The reason a trip may carry this while the two ends stay off.

        The recording happened on some other day, so its timestamps mean
        nothing for a trip planned for next Saturday. Its LENGTH does.
        """
        route = RouteFactory.create(
            started_at=datetime.datetime(2026, 3, 13, 9, 0, tzinfo=datetime.UTC),
            finished_at=datetime.datetime(2026, 3, 13, 15, 0, tzinfo=datetime.UTC),
        )
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )

        assert trip.duration == datetime.timedelta(hours=6)
        # SNOW-1562: a Trip has the fields now, for a tour; a plan leaves
        # them null.
        assert trip.started_at is None
        assert trip.finished_at is None

    def test_the_snapshot_survives_the_route_being_renamed(self) -> None:
        """A trip stays what its organiser shared."""
        route = RouteFactory.create(name="Rosablanche")
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        route.name = "Something else entirely"
        route.points = [[0.0, 0.0, 0.0], [0.1, 0.1, 0.0]]
        route.save(update_fields=["name", "points", "updated_at"])

        trip.refresh_from_db()
        assert trip.route_name == "Rosablanche"
        assert trip.points[0] == [7.4, 46.1, 1500.0]

    def test_the_snapshot_survives_the_route_being_deleted(self) -> None:
        """SET_NULL nulls the provenance FK and leaves the trip whole."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        route.delete()

        trip.refresh_from_db()
        assert trip.route_id is None
        assert trip.point_count == 3
        assert trip.distance_m == 2500.0


@pytest.mark.django_db
class TestCreateTripRoster:
    """The organiser is on the trip from the first moment it exists."""

    def test_writes_the_organisers_participant_row(self) -> None:
        """One relation answers "everyone on this trip"."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        rows = list(TripParticipant.objects.for_trip(trip))
        assert [row.user_id for row in rows] == [route.user.pk]

    def test_the_organiser_is_on_their_own_for_user_list(self) -> None:
        """The consequence the participant row exists for."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert list(Trip.objects.for_user(route.user)) == [trip]


@pytest.mark.django_db
class TestCreateTripMeetingPoint:
    """The meeting point mints its own anonymous Location."""

    def test_defaults_to_the_routes_first_coordinate(self) -> None:
        """points stores [lon, lat, ele]; the Location reads them named."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.meeting_point.latitude == pytest.approx(46.1)
        assert trip.meeting_point.longitude == pytest.approx(7.4)

    def test_an_explicit_pair_wins(self) -> None:
        """Latitude first in the signature, per the repo convention."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user,
            route_uuid=route.uuid,
            date=_DATE,
            start_time=_TIME,
            latitude=46.5,
            longitude=7.9,
        )
        assert trip.meeting_point.latitude == pytest.approx(46.5)
        assert trip.meeting_point.longitude == pytest.approx(7.9)

    def test_the_minted_location_is_anonymous(self) -> None:
        """No name and no kind — naming a place is a curation act."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.meeting_point.name == ""
        assert trip.meeting_point.kind == ""

    def test_two_trips_at_one_coordinate_get_two_locations(self) -> None:
        """Never anchor_location() — a meeting point is per-instance."""
        route = RouteFactory.create()
        second_route = RouteFactory.create(user=route.user)
        first = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        second = create_trip(
            route.user,
            route_uuid=second_route.uuid,
            date=_DATE,
            start_time=_TIME,
        )
        assert first.meeting_point_id != second.meeting_point_id


@pytest.mark.django_db
class TestCreateTripOwnership:
    """A trip can only be planned from the caller's own route."""

    def test_refuses_another_users_route(self) -> None:
        """The lookup is owner-scoped, so this is DoesNotExist not 403."""
        route = RouteFactory.create()
        stranger = UserFactory.create()
        with pytest.raises(Route.DoesNotExist):
            create_trip(stranger, route_uuid=route.uuid, date=_DATE, start_time=_TIME)
        assert Trip.objects.count() == 0


@pytest.mark.django_db
class TestCreateTripCap:
    """settings.TRIPS_MAX_PER_USER."""

    @override_settings(TRIPS_MAX_PER_USER=1)
    def test_refuses_past_the_cap(self) -> None:
        """A second trip for a one-trip user is refused."""
        route = RouteFactory.create()
        create_trip(route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME)
        with pytest.raises(TripLimitReached):
            create_trip(route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME)
        assert Trip.objects.count() == 1

    @override_settings(TRIPS_MAX_PER_USER=1)
    def test_leaves_no_orphaned_location_when_refused(self) -> None:
        """The mint is inside the transaction the cap re-check guards."""
        route = RouteFactory.create()
        create_trip(route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME)
        before = Location.objects.count()
        with pytest.raises(TripLimitReached):
            create_trip(route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME)
        assert Location.objects.count() == before

    @override_settings(TRIPS_MAX_PER_USER=1)
    def test_counts_organised_trips_only(self) -> None:
        """Joining a friend's trip does not spend my own budget."""
        route = RouteFactory.create()
        joined = TripFactory.create()
        joined.participants.create(user=route.user)
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        assert trip.created_by_id == route.user.pk


@pytest.mark.django_db
class TestUpdateTrip:
    """The plan is editable; the snapshot is not."""

    def test_edits_the_plan(self) -> None:
        """Day, time, label and note all move."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        update_trip(
            route.user,
            trip.uuid,
            date=datetime.date(2026, 3, 21),
            start_time=datetime.time(6, 0),
            name="Moved a week",
            description="Bring skins.",
        )
        trip.refresh_from_db()
        assert trip.date == datetime.date(2026, 3, 21)
        assert trip.start_time == datetime.time(6, 0)
        assert trip.name == "Moved a week"
        assert trip.description == "Bring skins."

    def test_moves_the_meeting_point_in_place(self) -> None:
        """The trip's own Location is edited, not replaced."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        original_location_id = trip.meeting_point_id
        before = Location.objects.count()

        update_trip(
            route.user,
            trip.uuid,
            date=_DATE,
            start_time=_TIME,
            latitude=46.9,
            longitude=8.1,
        )

        trip.refresh_from_db()
        assert trip.meeting_point_id == original_location_id
        assert trip.meeting_point.latitude == pytest.approx(46.9)
        assert Location.objects.count() == before

    def test_leaves_the_snapshot_alone(self) -> None:
        """There is no argument that could change it."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        update_trip(route.user, trip.uuid, date=_DATE, start_time=_TIME, name="Renamed")
        trip.refresh_from_db()
        assert trip.points == route.points
        assert trip.route_name == route.name

    def test_is_organiser_scoped(self) -> None:
        """Somebody else's trip is not editable."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        stranger = UserFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            update_trip(stranger, trip.uuid, date=_DATE, start_time=datetime.time(9, 0))

    def test_a_new_date_re_times_the_share_link(self) -> None:
        """SNOW-1584: the link's life follows the trip's day."""
        stale = datetime.datetime(2030, 1, 11, 23, 59, tzinfo=datetime.UTC)
        trip = TripFactory.create(
            date=datetime.date(2030, 1, 10),
            share_token="tok-redate",
            share_expires_at=stale,
        )

        update_trip(
            trip.created_by,
            trip.uuid,
            date=datetime.date(2030, 2, 20),
            start_time=_TIME,
        )

        trip.refresh_from_db()
        assert trip.share_expires_at == datetime.datetime.combine(
            datetime.date(2030, 2, 21), datetime.time.max, tzinfo=datetime.UTC
        )

    def test_an_unchanged_date_leaves_the_share_link_alone(self) -> None:
        """Renaming a shared trip does not move its link's expiry."""
        stale = datetime.datetime(2030, 1, 11, 23, 59, tzinfo=datetime.UTC)
        trip = TripFactory.create(
            date=datetime.date(2030, 1, 10),
            share_token="tok-same-day",
            share_expires_at=stale,
        )

        update_trip(
            trip.created_by,
            trip.uuid,
            date=datetime.date(2030, 1, 10),
            start_time=_TIME,
            name="Renamed",
        )

        trip.refresh_from_db()
        assert trip.share_expires_at == stale


@pytest.mark.django_db
class TestDeleteTrip:
    """Deleting sweeps the minted Location."""

    def test_moving_the_pin_clears_the_cached_address(self) -> None:
        """A three word address does not survive its coordinate changing.

        The cache lasts as long as the licence allows, so without this the
        trip page would name the square the pin USED to stand on for up to
        30 days — while the coordinates in the same element's ``title``
        said somewhere else. An address nobody can trust is worse than the
        coordinates it replaced, because the point of showing one is that
        somebody navigates to it.
        """
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        location = trip.meeting_point
        location.what3words = "filled.count.soap"
        location.what3words_fetched_at = timezone.now()
        location.save(
            update_fields=["what3words", "what3words_fetched_at", "updated_at"]
        )

        update_trip(
            route.user,
            trip.uuid,
            date=_DATE,
            start_time=_TIME,
            latitude=46.9,
            longitude=8.1,
        )

        # Read back through ``values()`` rather than ``refresh_from_db``:
        # assigning the literal above narrows the attribute to ``str`` for
        # mypy, which then calls the ``is None`` check unreachable. This
        # also asserts what the DATABASE holds rather than what the
        # instance was left with, which is the stronger claim anyway.
        stored = Location.objects.values("what3words", "what3words_fetched_at").get(
            pk=location.pk
        )
        assert stored["what3words"] is None
        assert stored["what3words_fetched_at"] is None

    def test_moving_the_meeting_point_clears_its_elevation(self) -> None:
        """SNOW-845: the height was resolved at the old pin, so it goes too."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        location = trip.meeting_point
        location.elevation_m = 2100.0
        location.save(update_fields=["elevation_m", "updated_at"])

        update_trip(
            route.user,
            trip.uuid,
            date=_DATE,
            start_time=_TIME,
            latitude=46.9,
            longitude=8.1,
        )

        stored = Location.objects.values("latitude", "longitude", "elevation_m").get(
            pk=location.pk
        )
        assert stored == {"latitude": 46.9, "longitude": 8.1, "elevation_m": None}

    def test_an_edit_that_does_not_move_the_pin_keeps_the_address(self) -> None:
        """A conversion is billed, so a time change must not spend one."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        location = trip.meeting_point
        location.what3words = "filled.count.soap"
        location.what3words_fetched_at = timezone.now()
        location.save(
            update_fields=["what3words", "what3words_fetched_at", "updated_at"]
        )

        update_trip(
            route.user,
            trip.uuid,
            date=_DATE,
            start_time=datetime.time(9, 0),
            latitude=location.latitude,
            longitude=location.longitude,
        )

        location.refresh_from_db()
        assert location.what3words == "filled.count.soap"

    def test_sweeps_the_meeting_point(self) -> None:
        """The anonymous row goes with the last thing referencing it."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        location_id = trip.meeting_point_id

        delete_trip(route.user, trip.uuid)

        assert not Location.objects.filter(pk=location_id).exists()

    def test_leaves_a_curated_location_alone(self) -> None:
        """A trip meeting at Mont Fort must not delete Mont Fort."""
        named = LocationFactory.create(name="Mont Fort")
        trip = TripFactory.create(meeting_point=named)

        delete_trip(trip.created_by, trip.uuid)

        assert Location.objects.filter(pk=named.pk).exists()

    def test_is_organiser_scoped(self) -> None:
        """A participant cannot delete the trip out from under everyone."""
        trip = TripFactory.create()
        stranger = UserFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            delete_trip(stranger, trip.uuid)
        assert Trip.objects.filter(pk=trip.pk).exists()

    def test_removes_every_participant_row(self) -> None:
        """CASCADE: deleting a trip removes it for everyone on it."""
        route = RouteFactory.create()
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        trip.participants.create(user=UserFactory.create())

        delete_trip(route.user, trip.uuid)

        assert TripParticipant.objects.count() == 0


@pytest.mark.django_db
class TestRenameTrip:
    """SNOW-1479: the label alone, organiser-scoped."""

    def test_writes_the_trimmed_name_and_nothing_else(self) -> None:
        trip = TripFactory.create(name="Old", description="Bring skins")
        renamed = rename_trip(trip.created_by, trip.uuid, "  " + "x" * 120)
        trip.refresh_from_db()
        assert renamed.pk == trip.pk
        assert trip.name == "x" * 100
        assert trip.description == "Bring skins"

    def test_another_users_trip_does_not_exist(self) -> None:
        trip = TripFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            rename_trip(UserFactory.create(), trip.uuid, "Mine")


@pytest.mark.django_db
class TestDeleteTripsForUser:
    """The account-erasure counterpart."""

    def test_sweeps_every_organised_trips_location(self) -> None:
        """The gap a bulk CASCADE leaves, closed."""
        route = RouteFactory.create()
        second_route = RouteFactory.create(user=route.user)
        first = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        second = create_trip(
            route.user,
            route_uuid=second_route.uuid,
            date=_DATE,
            start_time=_TIME,
        )
        location_ids = [first.meeting_point_id, second.meeting_point_id]

        assert delete_trips_for_user(route.user) == 2

        assert not Location.objects.filter(pk__in=location_ids).exists()

    def test_leaves_trips_the_user_merely_joined(self) -> None:
        """Erasure removes what they organised, not what they attended."""
        joiner = UserFactory.create()
        trip = TripFactory.create()
        trip.participants.create(user=joiner)

        assert delete_trips_for_user(joiner) == 0
        assert Trip.objects.filter(pk=trip.pk).exists()


_SLOPE_WORKER = "apps.trips.services.slope._worker_sample_trip_slopes"


@pytest.mark.django_db
class TestEnqueueFailuresAfterCommit:
    """SNOW-1228: a failed enqueue never fails a trip that has been saved."""

    def test_create_trip_survives_the_slope_enqueue_failing(self) -> None:
        """The trip is saved even when its slope sampling cannot be queued."""
        route = RouteFactory.create(slope_samples=None)
        with patch(_SLOPE_WORKER) as slope_worker:
            slope_worker.enqueue.side_effect = RuntimeError("queue unavailable")
            trip = create_trip(
                route.user,
                route_uuid=route.uuid,
                date=timezone.localdate() + datetime.timedelta(days=1),
                start_time=_TIME,
            )

        slope_worker.enqueue.assert_called_once_with(trip.pk)
        assert Trip.objects.filter(created_by=route.user).count() == 1
        trip.refresh_from_db()
        assert trip.slope_samples is None


@pytest.mark.django_db
class TestDeleteTripInstance:
    """The one-row delete every path shares sweeps the meeting point."""

    def test_deletes_the_trip_its_participants_and_its_meeting_point(self) -> None:
        """The trip, its participant rows and its meeting point all go."""
        trip = TripFactory.create()
        trip_pk = trip.pk
        location_pk = trip.meeting_point_id
        assert TripParticipant.objects.filter(trip_id=trip_pk).exists()

        delete_trip_instance(trip)

        assert not Trip.objects.filter(pk=trip_pk).exists()
        assert not TripParticipant.objects.filter(trip_id=trip_pk).exists()
        assert not Location.objects.filter(pk=location_pk).exists()


def _crossed_box(
    west: float, south: float, east: float, north: float
) -> dict[str, object]:
    """Return a GeoJSON Polygon for a lon/lat rectangle (SNOW-945 tests)."""
    return {
        "type": "Polygon",
        "coordinates": [
            [[west, south], [east, south], [east, north], [west, north], [west, south]],
        ],
    }


@pytest.mark.django_db
class TestCreateTripCrossedRegions:
    """SNOW-945: a trip stores the regions its route crosses."""

    def test_the_route_list_is_inherited(self) -> None:
        """Taken from the route, not resolved again."""
        route = RouteFactory.create(crossed_regions=["CH-1", "CH-2"])

        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )

        assert trip.crossed_regions == ["CH-1", "CH-2"]

    def test_a_route_from_before_the_backfill_is_resolved(self) -> None:
        """A null route list is resolved from its points."""
        MicroRegionFactory.create(
            region_id="CH-7005", boundary=_crossed_box(7.3, 46.0, 7.5, 46.2)
        )
        route = RouteFactory.create()

        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )

        assert trip.crossed_regions == ["CH-7005"]

    def test_the_trip_keeps_its_list_after_the_route_goes(self) -> None:
        """Stored on the trip because the route can be deleted."""
        route = RouteFactory.create(crossed_regions=["CH-1"])
        trip = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )

        route.delete()
        trip.refresh_from_db()

        assert trip.crossed_regions == ["CH-1"]


def _timed_gpx(start: str = "2026-03-13T23:30:00Z", name: str = "Pigne") -> bytes:
    """Return a timed four-point track starting at ``start`` (SNOW-1562).

    The default is 23:30 UTC, which is 00:30 the next day in Zurich, so a
    test reading the tour's date sees the wall-clock day, not the UTC one.
    """
    base = datetime.datetime.fromisoformat(start)
    points = "".join(
        f'<trkpt lat="{46.0 + index * 0.01:.4f}" lon="7.0000">'
        f"<ele>{1000 + index * 50:.1f}</ele>"
        f"<time>{(base + datetime.timedelta(minutes=20 * index)):%Y-%m-%dT%H:%M:%SZ}</time>"
        "</trkpt>"
        for index in range(4)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="Suunto app" '
        'xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><name>{name}</name><trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


@pytest.mark.django_db
class TestCreateTour:
    """SNOW-1562: a GPX with times becomes a tour, and no Route."""

    def _parsed(self, **kwargs: str) -> ParsedRoute:
        """Return the timed track, parsed."""
        return parse_gpx(_timed_gpx(**kwargs))

    def test_the_day_and_time_are_zurich_wall_clock(self) -> None:
        """23:30 UTC on the 13th is 00:30 on the 14th in Zurich."""
        user = UserFactory.create()
        tour = create_tour(user, self._parsed())
        assert tour.date == datetime.date(2026, 3, 14)
        assert tour.start_time == datetime.time(0, 30)

    def test_it_has_happened_and_carries_the_recording(self) -> None:
        """SNOW-1569: a recorded trip has happened; the recording is on the row."""
        parsed = self._parsed()
        tour = create_tour(UserFactory.create(), parsed)
        tour.refresh_from_db()
        assert tour.has_happened
        assert tour.started_at == parsed.started_at
        assert tour.duration == datetime.timedelta(hours=1)
        assert tour.gpx_element == "TRK"
        assert tour.gpx_creator == "Suunto app"
        assert tour.route is None

    def test_it_is_named_by_place_and_date_never_the_file(self) -> None:
        """SNOW-1568: "<resort> · <day>", not the GPX's name or the file's."""
        ResortFactory.create(name="Verbier", latitude=46.015, longitude=7.0)
        tour = create_tour(
            UserFactory.create(),
            self._parsed(),
            source_filename="suuntoapp-DownhillSkiing-2026-03-13T09-18-26Z.gpx",
        )
        assert tour.name == "Verbier · Sat 14 Mar"
        assert tour.route_name == tour.name

    def test_with_no_resort_near_the_region_names_it(self) -> None:
        """SNOW-1568: the first crossed region is the fallback."""
        region = MicroRegionFactory.create(name="Val de Bagnes")
        with patch(
            "apps.trips.services.trips.resolve_track_regions",
            return_value=[region.region_id],
        ):
            tour = create_tour(UserFactory.create(), self._parsed())
        assert tour.name == "Val de Bagnes · Sat 14 Mar"

    def test_with_nothing_near_it_is_a_trip(self) -> None:
        """SNOW-1568: no resort and no region: "Trip"."""
        tour = create_tour(UserFactory.create(), self._parsed(), "pigne.gpx")
        assert tour.name == "Trip · Sat 14 Mar"

    def test_the_points_keep_their_time(self) -> None:
        """Unlike a plan's snapshot, a tour's line is the recording."""
        tour = create_tour(UserFactory.create(), self._parsed())
        assert [point[3] for point in tour.points] == [0, 1200, 2400, 3600]

    def test_the_meeting_point_is_the_first_point(self) -> None:
        """Minted for this tour alone, at the start of the track."""
        tour = create_tour(UserFactory.create(), self._parsed())
        assert tour.meeting_point.latitude == pytest.approx(46.0)
        assert tour.meeting_point.longitude == pytest.approx(7.0)
        assert tour.meeting_point.name == ""

    def test_no_route_is_written_and_the_organiser_is_on_it(self) -> None:
        """No Route row; one participant row, the organiser's."""
        user = UserFactory.create()
        tour = create_tour(user, self._parsed())
        assert Route.objects.count() == 0
        assert list(tour.participants.values_list("user_id", flat=True)) == [user.pk]

    def test_the_walk_and_the_lift_naming_are_queued(self) -> None:
        """After the commit, as an upload's are."""
        with (
            patch("apps.trips.services.trips.enqueue_trip_slope_sampling") as walk,
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds") as lifts,
        ):
            tour = create_tour(UserFactory.create(), self._parsed())
        walk.assert_called_once_with(tour)
        lifts.assert_called_once_with(tour)

    def test_an_untimed_file_is_refused(self) -> None:
        """A file with no times is a route, never a tour."""
        parsed = dataclasses.replace(self._parsed(), started_at=None)
        with pytest.raises(ValueError):
            create_tour(UserFactory.create(), parsed)

    @override_settings(TRIPS_MAX_PER_USER=1)
    def test_at_the_trips_cap_it_writes_nothing(self) -> None:
        """Refused, with no trip, no Location and no participant row."""
        user = UserFactory.create()
        TripFactory.create(created_by=user)
        before = (Trip.objects.count(), Location.objects.count())
        with pytest.raises(TripLimitReached):
            create_tour(user, self._parsed())
        assert (Trip.objects.count(), Location.objects.count()) == before

    def test_a_failure_after_the_insert_rolls_everything_back(self) -> None:
        """One transaction: no trip, meeting point or participant survives."""
        before = (
            Trip.objects.count(),
            Location.objects.count(),
            TripParticipant.objects.count(),
        )
        with (
            patch(
                "apps.trips.services.trips.TripParticipant.objects.create",
                side_effect=RuntimeError("boom"),
            ),
            pytest.raises(RuntimeError),
        ):
            create_tour(UserFactory.create(), self._parsed())
        assert (
            Trip.objects.count(),
            Location.objects.count(),
            TripParticipant.objects.count(),
        ) == before

    def test_after_create_sees_the_saved_tour_inside_the_write(self) -> None:
        """SNOW-1652: the callback gets the tour, its organiser row written."""
        seen: list[tuple[int, bool]] = []

        def _after(trip: Trip) -> None:
            seen.append((trip.pk, trip.participants.exists()))

        tour = create_tour(UserFactory.create(), self._parsed(), after_create=_after)
        assert seen == [(tour.pk, True)]

    def test_a_raising_after_create_rolls_the_tour_back(self) -> None:
        """SNOW-1652: the callback's failure leaves no trip behind."""
        before = (Trip.objects.count(), Location.objects.count())

        def _after(trip: Trip) -> None:
            raise RuntimeError("claim refused")

        with pytest.raises(RuntimeError):
            create_tour(UserFactory.create(), self._parsed(), after_create=_after)
        assert (Trip.objects.count(), Location.objects.count()) == before


@pytest.mark.django_db
class TestPlanFromATour:
    """SNOW-1562: Plan a trip from a tour gives a time-free plan."""

    def test_the_plan_copies_the_line_without_its_times(self) -> None:
        """A plan is never a recording."""
        tour = TripFactory.create(tour=True, name="Pigne")
        plan = create_trip(
            tour.created_by, tour_uuid=tour.uuid, date=_DATE, start_time=_TIME
        )
        assert all(len(point) == 3 for point in plan.points)
        assert plan.timing is None
        assert plan.started_at is None
        assert plan.has_happened is False
        assert plan.route is None
        assert plan.route_name == "Pigne"

    def test_a_participant_may_plan_from_it(self) -> None:
        """Being on the tour is enough to plan the day again."""
        tour = TripFactory.create(tour=True)
        joiner = UserFactory.create()
        tour.participants.create(user=joiner)
        plan = create_trip(joiner, tour_uuid=tour.uuid, date=_DATE, start_time=_TIME)
        assert plan.created_by == joiner

    def test_a_stranger_is_not_found(self) -> None:
        """Only a trip the user is on."""
        tour = TripFactory.create(tour=True)
        with pytest.raises(Trip.DoesNotExist):
            create_trip(
                UserFactory.create(), tour_uuid=tour.uuid, date=_DATE, start_time=_TIME
            )

    def test_a_plan_may_be_planned_again(self) -> None:
        """SNOW-1570: Plan again is on a plan's page too."""
        source = TripFactory.create(
            name="Dawn patrol",
            planned_duration=datetime.timedelta(hours=4, minutes=30),
            planned_moving=datetime.timedelta(hours=3),
        )
        plan = create_trip(
            source.created_by, tour_uuid=source.uuid, date=_DATE, start_time=_TIME
        )
        assert plan.route_name == "Dawn patrol"
        assert plan.has_happened is False
        assert plan.planned_duration == datetime.timedelta(hours=4, minutes=30)
        assert plan.planned_moving == datetime.timedelta(hours=3)

    def test_an_auto_named_source_gives_the_place_alone(self) -> None:
        """SNOW-1584: not "Verbier · Fri 13 Mar" on a plan for another day."""
        ResortFactory.create(name="Verbier", geocoded=True)
        tour = TripFactory.create(tour=True, bounds=[7.39, 46.09, 7.41, 46.11])
        tour.name = tour.route_name = trip_name(
            tour.date, tour.bounds, tour.crossed_regions
        )
        tour.save(update_fields=["name", "route_name"])
        assert tour.name == "Verbier · Fri 13 Mar"

        plan = create_trip(
            tour.created_by, tour_uuid=tour.uuid, date=_DATE, start_time=_TIME
        )

        assert plan.route_name == "Verbier"
        assert plan.display_name == "Verbier"

    def test_a_name_the_user_typed_is_kept(self) -> None:
        """A renamed trip keeps its name, date and all."""
        ResortFactory.create(name="Verbier", geocoded=True)
        tour = TripFactory.create(
            tour=True, bounds=[7.39, 46.09, 7.41, 46.11], name="Mont Fort · Fri"
        )

        plan = create_trip(
            tour.created_by, tour_uuid=tour.uuid, date=_DATE, start_time=_TIME
        )

        assert plan.route_name == "Mont Fort · Fri"

    def test_the_plan_copies_the_recordings_estimate(self) -> None:
        """SNOW-1570: total and moving time, read before the times go."""
        tour = TripFactory.create(tour=True)
        plan = create_trip(
            tour.created_by, tour_uuid=tour.uuid, date=_DATE, start_time=_TIME
        )
        assert plan.planned_duration == datetime.timedelta(hours=2)
        assert plan.planned_moving == datetime.timedelta(hours=1, minutes=40)


@pytest.mark.django_db
class TestDeleteATour:
    """SNOW-1562: deleting a tour removes it, its roster and its meeting point."""

    def test_the_tour_its_participants_and_meeting_point_go(self) -> None:
        """Nothing of it is left."""
        tour = TripFactory.create(tour=True)
        location_pk = tour.meeting_point.pk
        delete_trip(tour.created_by, tour.uuid)
        assert not Trip.objects.filter(pk=tour.pk).exists()
        assert not TripParticipant.objects.filter(trip_id=tour.pk).exists()
        assert not Location.objects.filter(pk=location_pk).exists()

    def test_deleting_a_plan_leaves_its_route(self) -> None:
        """A plan's source route is the organiser's own; it stays."""
        route = RouteFactory.create()
        plan = create_trip(
            route.user, route_uuid=route.uuid, date=_DATE, start_time=_TIME
        )
        delete_trip(route.user, plan.uuid)
        assert Route.objects.filter(pk=route.pk).exists()


def _untimed_gpx() -> bytes:
    """Return a four-point track with no times (SNOW-1563)."""
    points = "".join(
        f'<trkpt lat="{46.2 + index * 0.01:.4f}" lon="7.1000">'
        f"<ele>{1500 + index * 40:.1f}</ele></trkpt>"
        for index in range(4)
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<gpx version="1.1" creator="planner" '
        'xmlns="http://www.topografix.com/GPX/1/1">'
        f"<trk><name>Planned</name><trkseg>{points}</trkseg></trk></gpx>"
    ).encode()


def _days_from_now(days: int) -> datetime.date:
    """Return a day ``days`` from today: a future plan, or a past one."""
    return timezone.localdate() + datetime.timedelta(days=days)


@pytest.mark.django_db
class TestSaveTripNotes:
    """SNOW-1569: Save saves the notes; notes make a plan a trip, on any day."""

    @pytest.mark.parametrize("days", [-1, 0, 30])
    def test_notes_make_a_plan_a_trip_on_any_day(self, days: int) -> None:
        plan = TripFactory.create(date=_days_from_now(days))

        trip = save_trip_notes(plan.created_by, plan.uuid, "Wind slab")

        assert trip.has_happened
        assert Trip.objects.happened().filter(pk=plan.pk).exists()

    @pytest.mark.parametrize("days", [-1, 0, 30])
    def test_blank_notes_leave_a_plan_a_plan(self, days: int) -> None:
        """Nothing closes: an empty Save is just a save."""
        plan = TripFactory.create(date=_days_from_now(days))

        trip = save_trip_notes(plan.created_by, plan.uuid, "   ")

        assert trip.notes == ""
        assert trip.has_happened is False
        assert Trip.objects.not_happened().filter(pk=plan.pk).exists()

    def test_it_saves_the_notes(self) -> None:
        plan = TripFactory.create()

        trip = save_trip_notes(plan.created_by, plan.uuid, " Wind slab above 3000 m ")

        assert trip.notes == "Wind slab above 3000 m"

    def test_clearing_the_notes_makes_it_a_plan_again(self) -> None:
        plan = TripFactory.create()
        save_trip_notes(plan.created_by, plan.uuid, "Good day")

        trip = save_trip_notes(plan.created_by, plan.uuid, "")

        trip.refresh_from_db()
        assert trip.has_happened is False

    def test_clearing_the_notes_of_a_recorded_trip_keeps_it_a_trip(self) -> None:
        """The recording still shows the day happened."""
        tour = TripFactory.create(tour=True, notes="Edited before")

        trip = save_trip_notes(tour.created_by, tour.uuid, "")

        trip.refresh_from_db()
        assert trip.notes == ""
        assert trip.has_happened

    def test_a_participant_is_refused(self) -> None:
        plan = TripFactory.create()
        joiner = UserFactory.create()
        TripParticipant.objects.create(trip=plan, user=joiner)

        with pytest.raises(Trip.DoesNotExist):
            save_trip_notes(joiner, plan.uuid, "Not mine")

        plan.refresh_from_db()
        assert plan.notes == ""
        assert plan.has_happened is False


@pytest.mark.django_db
class TestOrganisedTrip:
    """What Save and Upload GPX write to: the organiser's, on any day."""

    @pytest.mark.parametrize("days", [-3, 0, 30])
    def test_the_organisers_plan_on_any_day(self, days: int) -> None:
        plan = TripFactory.create(date=_days_from_now(days))
        assert organised_trip(plan.created_by, plan.uuid) == plan

    def test_a_tour(self) -> None:
        tour = TripFactory.create(tour=True)
        assert organised_trip(tour.created_by, tour.uuid) == tour

    def test_a_participant_or_a_stranger_is_not_found(self) -> None:
        plan = TripFactory.create()
        joiner = UserFactory.create()
        TripParticipant.objects.create(trip=plan, user=joiner)
        for user in (joiner, UserFactory.create()):
            with pytest.raises(Trip.DoesNotExist):
                organised_trip(user, plan.uuid)


@pytest.mark.django_db
class TestReplaceTripLine:
    """SNOW-1563: Upload GPX makes the file the trip's line."""

    def test_a_timed_file_keeps_its_times(self) -> None:
        plan = TripFactory.create(slope_samples={"x": 1})
        parsed = parse_gpx(_timed_gpx(start="2026-03-14T08:00:00Z"))

        with (
            patch(_SLOPE_WORKER) as walk,
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds") as lifts,
        ):
            trip = replace_trip_line(plan, parsed)

        assert trip.points == parsed.points
        assert all(len(point) == 4 for point in trip.points)
        assert trip.timing == parsed.timing
        assert trip.started_at == parsed.started_at
        assert trip.finished_at == parsed.finished_at
        assert trip.duration == datetime.timedelta(hours=1)
        assert trip.gpx_creator == "Suunto app"
        assert trip.slope_samples is None
        assert trip.track_render is not None
        walk.enqueue.assert_called_once_with(trip.pk)
        lifts.assert_called_once_with(trip)

    def test_the_plans_estimate_is_left_alone(self) -> None:
        """SNOW-1570: Upload GPX rewrites ``duration``, never the estimate."""
        plan = TripFactory.create(
            planned_duration=datetime.timedelta(hours=4, minutes=30),
            planned_moving=datetime.timedelta(hours=3),
        )
        parsed = parse_gpx(_timed_gpx(start="2026-03-14T08:00:00Z"))

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds"),
        ):
            trip = replace_trip_line(plan, parsed)

        assert trip.duration == datetime.timedelta(hours=1)
        assert trip.planned_duration == datetime.timedelta(hours=4, minutes=30)
        assert trip.planned_moving == datetime.timedelta(hours=3)

    def test_a_timed_file_makes_a_future_plan_a_trip(self) -> None:
        """A recording has happened: the plan is now a trip (Hugo; SNOW-1569)."""
        plan = TripFactory.create(date=_days_from_now(30), start_time=_TIME)
        # 23:30 UTC on the 13th is 00:30 on the 14th in Zurich.
        parsed = parse_gpx(_timed_gpx())

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds"),
        ):
            trip = replace_trip_line(plan, parsed)

        assert trip.pk == plan.pk
        assert trip.has_happened
        assert trip.date == datetime.date(2026, 3, 14)
        assert trip.start_time == datetime.time(0, 30)
        assert Trip.objects.happened().filter(pk=plan.pk).exists()

    def test_an_untimed_file_keeps_a_plan_a_plan(self) -> None:
        day = _days_from_now(30)
        plan = TripFactory.create(date=day, start_time=_TIME)
        with patch(_SLOPE_WORKER):
            trip = replace_trip_line(plan, parse_gpx(_untimed_gpx()))
        assert trip.has_happened is False
        assert (trip.date, trip.start_time) == (day, _TIME)
        assert all(len(point) == 3 for point in trip.points)

    def test_a_timed_file_keeps_a_happened_trips_day(self) -> None:
        tour = TripFactory.create(tour=True)
        day, start = tour.date, tour.start_time

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds"),
        ):
            trip = replace_trip_line(tour, parse_gpx(_timed_gpx()))

        assert trip.has_happened
        assert (trip.date, trip.start_time) == (day, start)

    def test_a_timed_file_keeps_the_day_of_a_trip_with_notes(self) -> None:
        """A trip that happened through its notes is not re-dated."""
        plan = TripFactory.create(date=_days_from_now(-2), start_time=_TIME)
        trip = save_trip_notes(plan.created_by, plan.uuid, "Windy")

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds"),
        ):
            trip = replace_trip_line(trip, parse_gpx(_timed_gpx()))

        assert (trip.date, trip.start_time) == (_days_from_now(-2), _TIME)
        assert trip.started_at is not None

    def test_an_untimed_file_clears_them(self) -> None:
        tour = TripFactory.create(tour=True)
        tour.original = {"points": tour.points, "kept": [0, 1]}
        tour.save(update_fields=["original"])
        parsed = parse_gpx(_untimed_gpx())

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds") as lifts,
        ):
            trip = replace_trip_line(tour, parsed)

        assert all(len(point) == 3 for point in trip.points)
        assert trip.timing is None
        assert trip.started_at is None
        assert trip.finished_at is None
        assert trip.duration is None
        assert trip.gpx_element == ""
        assert trip.original is None
        assert trip.distance_m == parsed.distance_m
        # SNOW-1569: the times were all that held it, so it is a plan again.
        assert trip.has_happened is False
        lifts.assert_not_called()

    def test_an_untimed_file_keeps_a_trip_with_notes_a_trip(self) -> None:
        tour = TripFactory.create(tour=True, notes="Deep snow")

        with patch(_SLOPE_WORKER):
            trip = replace_trip_line(tour, parse_gpx(_untimed_gpx()))

        assert trip.started_at is None
        assert trip.has_happened

    def test_a_route_saved_from_the_old_line_is_unlinked(self) -> None:
        """The saved route no longer answers "Route saved" for the new line."""
        tour = TripFactory.create(tour=True)
        route = save_recorded_route(tour.created_by, tour)

        with patch(_SLOPE_WORKER):
            replace_trip_line(tour, parse_gpx(_untimed_gpx()))

        route.refresh_from_db()
        assert route.skied_on_trip_id is None

    def test_a_restamped_date_re_times_the_share_link(self) -> None:
        """SNOW-1584: a plan dated by its recording's start re-times its link."""
        stale = datetime.datetime(2030, 6, 2, 23, 59, tzinfo=datetime.UTC)
        plan = TripFactory.create(
            date=datetime.date(2030, 6, 1),
            share_token="tok-restamp",
            share_expires_at=stale,
        )
        # 23:30 UTC on the 13th is 00:30 on the 14th in Zurich.
        parsed = parse_gpx(_timed_gpx(start="2030-03-13T23:30:00Z"))

        with (
            patch(_SLOPE_WORKER),
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds"),
        ):
            trip = replace_trip_line(plan, parsed)

        assert trip.date == datetime.date(2030, 3, 14)
        assert trip.share_expires_at == datetime.datetime.combine(
            datetime.date(2030, 3, 15), datetime.time.max, tzinfo=datetime.UTC
        )


@pytest.mark.django_db
class TestAttachRecording:
    """SNOW-1568: Add to puts an upload's recording on a same-day trip."""

    def _pair(self) -> tuple[Trip, Trip]:
        """Return a plan and a recorded trip, the same organiser and day."""
        user = UserFactory.create()
        plan = TripFactory.create(
            created_by=user,
            date=datetime.date(2026, 3, 13),
            name="Mont Fort",
            duration=None,
        )
        source = TripFactory.create(created_by=user, tour=True)
        return plan, source

    def test_the_recording_moves_and_the_source_goes(self) -> None:
        """Copied onto the plan, which keeps its name and date."""
        plan, source = self._pair()

        trip = attach_recording(plan.created_by, source, plan)

        assert trip.pk == plan.pk
        assert trip.name == "Mont Fort"
        assert trip.date == datetime.date(2026, 3, 13)
        assert trip.started_at == source.started_at
        assert trip.finished_at == source.finished_at
        assert trip.timing == source.timing
        assert trip.points == source.points
        assert trip.gpx_creator == "Suunto"
        assert trip.has_happened
        assert trip.original is None
        assert not Trip.objects.filter(pk=source.pk).exists()

    def test_a_non_organiser_is_refused(self) -> None:
        """Both trips must be the caller's."""
        plan, source = self._pair()

        with pytest.raises(Trip.DoesNotExist):
            attach_recording(UserFactory.create(), source, plan)

        assert Trip.objects.filter(pk=source.pk).exists()

    def test_a_recorded_target_is_refused(self) -> None:
        """Add to never replaces a recording."""
        _plan, source = self._pair()
        recorded = TripFactory.create(created_by=source.created_by, tour=True)

        with pytest.raises(RecordingTargetRefused):
            attach_recording(source.created_by, source, recorded)

        assert Trip.objects.filter(pk=source.pk).exists()

    def test_another_days_trip_is_refused(self) -> None:
        """Only a trip on the recording's day may take it, whatever is posted."""
        plan, source = self._pair()
        other_day = TripFactory.create(
            created_by=source.created_by, date=datetime.date(2026, 3, 14)
        )

        with pytest.raises(RecordingTargetRefused):
            attach_recording(source.created_by, source, other_day)

        other_day.refresh_from_db()
        assert other_day.started_at is None
        assert Trip.objects.filter(pk=source.pk).exists()

    def test_a_target_recorded_after_the_check_is_refused(self) -> None:
        """The write re-checks: a recording that lands meanwhile is kept."""
        plan, source = self._pair()
        racer = datetime.datetime(2026, 3, 13, 7, 0, tzinfo=datetime.UTC)
        check = trips_service._assert_target

        def check_then_race(user: Any, target: Trip, day: datetime.date) -> None:
            """Pass the check, then let another request record the target."""
            check(user, target, day)
            Trip.objects.filter(pk=target.pk).update(started_at=racer)

        with (
            patch.object(trips_service, "_assert_target", check_then_race),
            pytest.raises(RecordingTargetRefused),
        ):
            attach_recording(plan.created_by, source, plan)

        plan.refresh_from_db()
        assert plan.started_at == racer
        assert plan.points != source.points
        assert Trip.objects.filter(pk=source.pk).exists()

    def test_a_source_taken_meanwhile_is_refused(self) -> None:
        """Two Add to taps on one upload: the second finds it gone."""
        plan, source = self._pair()
        second = TripFactory.create(
            created_by=source.created_by, date=datetime.date(2026, 3, 13)
        )
        attach_recording(plan.created_by, source, plan)

        with pytest.raises(RecordingTargetRefused):
            attach_recording(source.created_by, source, second)

        second.refresh_from_db()
        assert second.started_at is None
        assert second.points != source.points

    def test_a_source_consumed_meanwhile_is_refused(self) -> None:
        """A source whose recording went after it was read is not copied."""
        plan, source = self._pair()
        Trip.objects.filter(pk=source.pk).update(started_at=None)

        with pytest.raises(RecordingTargetRefused):
            attach_recording(plan.created_by, source, plan)

        plan.refresh_from_db()
        assert plan.started_at is None
        assert Trip.objects.filter(pk=source.pk).exists()

    def test_save_then_add_links_the_route_to_the_target(self) -> None:
        """The saved route follows the recording, never left unlinked."""
        plan, source = self._pair()
        route = save_recorded_route(source.created_by, source)

        attach_recording(plan.created_by, source, plan)
        route.refresh_from_db()

        assert route.skied_on_trip_id == plan.pk

    def test_add_then_save_links_the_route_to_the_target(self) -> None:
        """Save on the trip the recording joined."""
        plan, source = self._pair()

        trip = attach_recording(plan.created_by, source, plan)
        route = save_recorded_route(trip.created_by, trip)

        assert route.skied_on_trip_id == plan.pk

    def test_the_walk_and_the_lift_naming_are_queued(self) -> None:
        """After the commit, as Upload GPX's are."""
        plan, source = self._pair()
        with (
            patch("apps.trips.services.trips.enqueue_trip_slope_sampling") as walk,
            patch("apps.trips.services.trips.enqueue_tour_lift_kinds") as lifts,
        ):
            trip = attach_recording(plan.created_by, source, plan)
        walk.assert_called_once_with(trip)
        lifts.assert_called_once_with(trip)

    def test_a_source_with_notes_is_refused(self) -> None:
        """Deleting it would lose the notes, so it is not taken."""
        plan, source = self._pair()
        Trip.objects.filter(pk=source.pk).update(notes="Wind slab")

        with pytest.raises(RecordingTargetRefused):
            attach_recording(plan.created_by, source, plan)

        plan.refresh_from_db()
        assert plan.started_at is None
        assert Trip.objects.filter(pk=source.pk).exists()

    def test_a_source_with_another_participant_is_refused(self) -> None:
        """Deleting it would drop a group member's trip."""
        plan, source = self._pair()
        TripParticipant.objects.create(trip=source, user=UserFactory.create())

        with pytest.raises(RecordingTargetRefused):
            attach_recording(plan.created_by, source, plan)

        assert Trip.objects.filter(pk=source.pk).exists()
        assert source.participants.count() == 2

    def test_a_shared_source_is_refused(self) -> None:
        """Deleting it would break a link already sent."""
        plan, source = self._pair()
        Trip.objects.filter(pk=source.pk).update(share_token="tok-source")

        with pytest.raises(RecordingTargetRefused):
            attach_recording(plan.created_by, source, plan)

        assert Trip.objects.filter(pk=source.pk).exists()


@pytest.mark.django_db
class TestAttachPendingRecording:
    """SNOW-1568: Add to at the trips cap writes the session's upload."""

    def test_the_stash_is_written_and_cleared(self) -> None:
        """The plan takes the file's recording; the session forgets it."""
        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415

        user = UserFactory.create()
        plan = TripFactory.create(created_by=user, date=datetime.date(2026, 3, 14))
        session = SessionStore()
        stash_pending_upload(session, parse_gpx(_timed_gpx()), "pigne.gpx")
        session.save()

        trip = attach_pending_recording(user, session, plan)

        assert trip.started_at is not None
        assert trip.has_happened
        assert [point[3] for point in trip.points] == [0, 1200, 2400, 3600]
        assert trip.gpx_element == "TRK"
        assert PENDING_UPLOAD_SESSION_KEY not in session
        assert Trip.objects.filter(created_by=user).count() == 1

    def test_no_stash_is_refused(self) -> None:
        """Nothing waiting, nothing written."""
        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415

        plan = TripFactory.create()
        with pytest.raises(NoPendingUpload):
            attach_pending_recording(plan.created_by, SessionStore(), plan)

    def test_a_recorded_target_is_refused(self) -> None:
        """The same rule as attach_recording; the stash is kept."""
        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415

        recorded = TripFactory.create(tour=True, date=datetime.date(2026, 3, 14))
        session = SessionStore()
        stash_pending_upload(session, parse_gpx(_timed_gpx()), "pigne.gpx")
        session.save()

        with pytest.raises(RecordingTargetRefused):
            attach_pending_recording(recorded.created_by, session, recorded)

        assert PENDING_UPLOAD_SESSION_KEY in session

    def test_another_days_trip_is_refused(self) -> None:
        """The stash goes only onto a trip on its own day."""
        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415

        plan = TripFactory.create(date=datetime.date(2026, 3, 20))
        session = SessionStore()
        stash_pending_upload(session, parse_gpx(_timed_gpx()), "pigne.gpx")
        session.save()

        with pytest.raises(RecordingTargetRefused):
            attach_pending_recording(plan.created_by, session, plan)

        plan.refresh_from_db()
        assert plan.started_at is None
        assert PENDING_UPLOAD_SESSION_KEY in session

    def test_a_target_recorded_during_the_claim_keeps_the_stash(self) -> None:
        """The conditional write refuses, and the take rolls back with it."""
        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415

        user = UserFactory.create()
        plan = TripFactory.create(created_by=user, date=datetime.date(2026, 3, 14))
        session = SessionStore()
        stash_pending_upload(session, parse_gpx(_timed_gpx()), "pigne.gpx")
        session.save()
        racer = datetime.datetime(2026, 3, 14, 7, 0, tzinfo=datetime.UTC)
        check = trips_service._assert_target

        def check_then_race(user: Any, target: Trip, day: datetime.date) -> None:
            """Pass the check, then let another request record the target."""
            check(user, target, day)
            Trip.objects.filter(pk=target.pk).update(started_at=racer)

        with (
            patch.object(trips_service, "_assert_target", check_then_race),
            pytest.raises(RecordingTargetRefused),
        ):
            attach_pending_recording(user, session, plan)

        plan.refresh_from_db()
        assert plan.started_at == racer
        assert PENDING_UPLOAD_SESSION_KEY in session


@pytest.mark.django_db
class TestAddToCandidates:
    """SNOW-1568: same day, no recorded line, organised by the user."""

    def test_only_same_day_unrecorded_organised_trips(self) -> None:
        """Every other trip is left out."""
        user = UserFactory.create()
        day = datetime.date(2026, 3, 13)
        plan = TripFactory.create(created_by=user, date=day)
        own = TripFactory.create(created_by=user, date=day, tour=True)
        TripFactory.create(created_by=user, date=datetime.date(2026, 3, 12))
        TripFactory.create(date=day)

        assert list(add_to_candidates(user, day, exclude_pk=own.pk)) == [plan]


@pytest.mark.django_db
class TestSuuntoLedgerAndOffers:
    """SNOW-1652: the ledger follows Add to; the menu's offers; the mark."""

    def _pair(self) -> tuple[Trip, Trip]:
        tour = TripFactory.create(tour=True)
        plan = TripFactory.create(
            created_by=tour.created_by, date=tour.date, name="Mont Fort"
        )
        return tour, plan

    def test_attach_recording_keeps_the_ledger_link(self) -> None:
        tour, plan = self._pair()
        row = SuuntoImportedWorkoutFactory.create(user=tour.created_by, trip=tour)

        attach_recording(tour.created_by, tour, plan)

        row.refresh_from_db()
        assert row.trip_id == plan.pk

    def test_offers_each_same_day_plan(self) -> None:
        tour, plan = self._pair()

        offers = add_to_offers(tour.created_by, [tour, plan])

        assert list(offers) == [tour.pk]
        assert [target.pk for target in offers[tour.pk]] == [plan.pk]

    def test_nothing_for_another_users_trip(self) -> None:
        tour, _plan = self._pair()

        assert add_to_offers(UserFactory.create(), [tour]) == {}

    def test_nothing_without_a_plan_that_day(self) -> None:
        tour = TripFactory.create(tour=True)

        assert add_to_offers(tour.created_by, [tour]) == {}

    def test_nothing_for_a_tour_holding_more(self) -> None:
        tour, _plan = self._pair()
        TripParticipant.objects.create(trip=tour, user=UserFactory.create())

        assert add_to_offers(tour.created_by, [tour]) == {}

    def test_with_from_suunto_marks_the_linked_trip(self) -> None:
        tour, plan = self._pair()
        SuuntoImportedWorkoutFactory.create(user=tour.created_by, trip=tour)

        annotated = with_from_suunto(Trip.objects.filter(pk__in=[tour.pk, plan.pk]))
        # The django-stubs plugin cannot see an annotation added by a helper.
        marks = dict(annotated.values_list("pk", "from_suunto"))  # type: ignore[misc]

        assert marks == {tour.pk: True, plan.pk: False}
