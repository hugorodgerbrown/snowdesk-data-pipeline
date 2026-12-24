"""
tests/trips/test_models.py — Tests for apps.trips.models.

apps.trips.models.Trip:
  to_string() names the trip, falling back to the source route's label;
  display_name prefers the trip's own name;
  distance_km converts;
  duration_hm spells the day's length exactly as Route.duration_hm does,
    and is None for an untimed source route;
  Meta.ordering is by the day the trip happens, not when it was planned;
  for_user() returns trips the user is ON, not trips they created —
    a joined trip is present and an unrelated one is absent;
  upcoming()/past() split on the trip's own date, and a trip dated today
    counts as upcoming;
  not_happened()/happened() split on has_happened, which defaults to
    False, happened most recent first (SNOW-1569);
  notes is blank by default, and a trip lists its observations (SNOW-1563).
  planned_duration and planned_moving are nullable, stored apart from
    duration (SNOW-1570).

  share_is_live is asserted equivalent to shared(), the pair being the
    Python and SQL statements of one predicate.
  The example trip (SNOW-1604): example() returns it alone, shared() and
    share_is_live keep it live past its share_expires_at, and the partial
    unique constraint refuses a second one.

  line_is_live (SNOW-1733): no token is not live, a token is, and Stop
    sharing (line_off_at) turns it off; tokens are unique.

apps.trips.models.TripParticipant:
  to_string();
  the (trip, user) uniqueness constraint;
  the roster reads in join order.

apps.trips.models.TrackShare (SNOW-1572):
  live() keeps the unrevoked shares and is_live agrees with it;
  one live share per trip, any number revoked beside it;
  to_string() names the trip and the state; newest first.
"""

from __future__ import annotations

import datetime
import math
from typing import Any

import pytest
from django.db import IntegrityError
from freezegun import freeze_time

from apps.trips.models import TrackShare, Trip, TripParticipant
from tests.factories import (
    DRIFTING_TRACK,
    FieldObservationFactory,
    RouteFactory,
    TrackShareFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
    drifting_track_record,
)
from tests.routes.terrain import terrain_of
from track.geo import EARTH_RADIUS_M


@pytest.mark.django_db
class TestTripToString:
    """Trip.to_string() and the two display helpers."""

    def test_names_the_trip_and_its_day(self) -> None:
        """The label, the date and the meeting time, in that order."""
        trip = TripFactory.create(
            name="Rosablanche",
            date=datetime.date(2026, 3, 14),
            start_time=datetime.time(7, 30),
        )
        assert trip.to_string() == "Rosablanche — 2026-03-14 07:30"
        assert str(trip) == trip.to_string()

    def test_falls_back_to_the_source_routes_name(self) -> None:
        """A trip created without a label reads as the route it uses."""
        trip = TripFactory.create(name="", route_name="Mont Fort traverse")
        assert trip.display_name == "Mont Fort traverse"
        assert "Mont Fort traverse" in trip.to_string()

    def test_a_trip_with_no_label_at_all_is_still_readable(self) -> None:
        """Neither name nor route_name still yields a usable string."""
        trip = TripFactory.create(name="", route_name="")
        assert trip.to_string().startswith("Untitled trip")

    def test_distance_km_converts_from_metres(self) -> None:
        """The stored unit is metres; a route is read in kilometres."""
        trip = TripFactory.create(distance_m=2500.0)
        assert trip.distance_km == 2.5


@pytest.mark.django_db
class TestTripOrdering:
    """Meta.ordering — an agenda, not an audit log."""

    def test_orders_by_the_day_the_trip_happens(self) -> None:
        """Created last but dated first still comes first."""
        later = TripFactory.create(date=datetime.date(2026, 3, 20))
        earlier = TripFactory.create(date=datetime.date(2026, 3, 14))
        assert list(Trip.objects.all()) == [earlier, later]

    def test_orders_by_start_time_within_a_day(self) -> None:
        """Two trips on one day read in the order they start."""
        afternoon = TripFactory.create(
            date=datetime.date(2026, 3, 14), start_time=datetime.time(13, 0)
        )
        dawn = TripFactory.create(
            date=datetime.date(2026, 3, 14), start_time=datetime.time(5, 30)
        )
        assert list(Trip.objects.all()) == [dawn, afternoon]


@pytest.mark.django_db
class TestTripForUser:
    """for_user() is scoped by PARTICIPATION, not by created_by."""

    def test_returns_a_trip_the_user_joined_but_did_not_create(self) -> None:
        """The whole reason the roster is one relation."""
        joiner = UserFactory.create()
        trip = TripFactory.create()
        TripParticipantFactory.create(trip=trip, user=joiner)
        assert list(Trip.objects.for_user(joiner)) == [trip]

    def test_omits_a_trip_the_user_created_but_has_no_row_on(self) -> None:
        """created_by alone does not put a trip on the list.

        The ``without_organiser`` trait builds the one state no real trip
        is ever in — ``create_trip`` always writes the organiser's row — so
        that this can assert the scoping is genuinely the participants
        relation rather than a union that happens to include created_by.
        """
        organiser = UserFactory.create()
        TripFactory.create(created_by=organiser, without_organiser=True)
        assert list(Trip.objects.for_user(organiser)) == []

    def test_omits_an_unrelated_trip(self) -> None:
        """Somebody else's trip is not on my list."""
        viewer = UserFactory.create()
        TripParticipantFactory.create()
        assert list(Trip.objects.for_user(viewer)) == []


@pytest.mark.django_db
class TestTripUpcomingAndPast:
    """The upcoming / past split, against an explicit date."""

    def test_a_trip_dated_today_is_upcoming(self) -> None:
        """The day it exists for has not finished."""
        today = datetime.date(2026, 3, 14)
        trip = TripFactory.create(date=today)
        assert list(Trip.objects.upcoming(today)) == [trip]
        assert list(Trip.objects.past(today)) == []

    def test_yesterday_is_past(self) -> None:
        """The boundary belongs to upcoming and nothing either side."""
        today = datetime.date(2026, 3, 14)
        trip = TripFactory.create(date=datetime.date(2026, 3, 13))
        assert list(Trip.objects.past(today)) == [trip]
        assert list(Trip.objects.upcoming(today)) == []

    def test_upcoming_is_soonest_first(self) -> None:
        """An agenda reads forwards."""
        today = datetime.date(2026, 3, 1)
        far = TripFactory.create(date=datetime.date(2026, 4, 1))
        near = TripFactory.create(date=datetime.date(2026, 3, 5))
        assert list(Trip.objects.upcoming(today)) == [near, far]

    def test_past_is_most_recent_first(self) -> None:
        """A history reads backwards."""
        today = datetime.date(2026, 3, 20)
        old = TripFactory.create(date=datetime.date(2026, 1, 5))
        recent = TripFactory.create(date=datetime.date(2026, 3, 19))
        assert list(Trip.objects.past(today)) == [recent, old]


@pytest.mark.django_db
class TestHappenedAndNotHappened:
    """A plan and a trip are one object, split on has_happened (SNOW-1569)."""

    def test_a_new_trip_has_not_happened(self) -> None:
        """The flag defaults to False: a plan."""
        assert TripFactory.create().has_happened is False

    def test_not_happened_is_the_plans_whatever_the_date(self) -> None:
        """A past plan with nothing added is still a plan."""
        plan = TripFactory.create(date=datetime.date(2020, 1, 1))
        TripFactory.create(tour=True)
        assert list(Trip.objects.not_happened()) == [plan]

    def test_happened_is_most_recent_first(self) -> None:
        """A history reads backwards."""
        TripFactory.create()
        old = TripFactory.create(tour=True, date=datetime.date(2026, 1, 5))
        recent = TripFactory.create(tour=True, date=datetime.date(2026, 3, 1))
        assert list(Trip.objects.happened()) == [recent, old]

    def test_a_tour_with_no_route_still_names_itself(self) -> None:
        """A tour has no source route; its own name and day label it."""
        tour = TripFactory.create(tour=True, name="Pigne")
        assert tour.route is None
        assert tour.to_string() == "Pigne — 2026-03-13 10:00"


@freeze_time("2026-01-10T09:00:00+00:00")
@pytest.mark.django_db
class TestShareIsLive:
    """The row-level predicate and its SQL twin must never disagree.

    Django cannot share a predicate between Python and SQL, so the two
    conditions are written twice — once in ``Trip.share_is_live`` and once
    in ``TripQuerySet.shared()``. This is the assertion that keeps them in
    step, and it is the same one ``tests/routes/test_models.py`` makes for
    ``RouteShare.is_live`` / ``active()``.
    """

    @pytest.mark.parametrize(
        ("token", "expires_at"),
        [
            # Live: a token, and a window still open.
            ("livetoken01", datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)),
            # Revoked: no token at all.
            (None, datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC)),
            # Expired: a token whose window has closed.
            ("deadtoken01", datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)),
            # Never shared: neither half.
            (None, None),
        ],
    )
    def test_the_predicate_and_the_queryset_agree(
        self, token: str | None, expires_at: datetime.datetime | None
    ) -> None:
        """Every state the two halves can be in, checked both ways."""
        trip = TripFactory.create(share_token=token, share_expires_at=expires_at)

        in_queryset = Trip.objects.shared().filter(pk=trip.pk).exists()

        assert trip.share_is_live == in_queryset

    def test_an_expired_example_agrees_too(self) -> None:
        """SNOW-1604: the example is live in both halves, window or not."""
        trip = TripFactory.create(example=True)

        in_queryset = Trip.objects.shared().filter(pk=trip.pk).exists()

        assert trip.share_is_live is True
        assert in_queryset is True


@freeze_time("2026-01-10T09:00:00+00:00")
@pytest.mark.django_db
class TestLineIsLive:
    """Trip.line_is_live — the line's own link (SNOW-1733)."""

    def test_no_token_is_not_live(self) -> None:
        """Never shared, no link."""
        assert TripFactory.create().line_is_live is False

    def test_a_token_is_live_until_stopped(self) -> None:
        """Minted is live; line_off_at turns it off."""
        trip = TripFactory.create(line_token="tok")
        assert trip.line_is_live is True
        trip.line_off_at = datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC)
        assert trip.line_is_live is False

    def test_tokens_are_unique(self) -> None:
        """Two trips never hold one link."""
        TripFactory.create(line_token="same")
        with pytest.raises(IntegrityError):
            TripFactory.create(line_token="same")


@pytest.mark.django_db
class TestExampleTrip:
    """The sample shared trip the homepage opens (SNOW-1604)."""

    def test_example_returns_only_the_example(self) -> None:
        """Ordinary shared trips are left out."""
        example = TripFactory.create(example=True)
        TripFactory.create(
            share_token="ordinary001",
            share_expires_at=datetime.datetime(2026, 3, 1, tzinfo=datetime.UTC),
        )

        assert list(Trip.objects.example()) == [example]

    def test_shared_keeps_an_example_whose_window_has_passed(self) -> None:
        """Its link never expires, as the example route's never does."""
        example = TripFactory.create(example=True)

        assert example.share_expires_at is not None
        assert example.share_expires_at < datetime.datetime(
            2026, 1, 10, tzinfo=datetime.UTC
        )
        assert Trip.objects.shared().filter(pk=example.pk).exists()

    def test_an_example_without_a_token_is_not_shared(self) -> None:
        """Nulling the token still stops the link."""
        TripFactory.create(is_example=True, share_token=None)

        assert not Trip.objects.example().exists()

    def test_the_constraint_refuses_a_second_example(self) -> None:
        """One example, ever."""
        TripFactory.create(example=True)

        with pytest.raises(IntegrityError):
            TripFactory.create(example=True)

    def test_a_trip_is_not_the_example_by_default(self) -> None:
        """Every ordinary trip carries the flag off."""
        assert TripFactory.create().is_example is False


@pytest.mark.django_db
class TestTripParticipant:
    """The roster row."""

    def test_to_string_names_the_person_and_the_trip(self) -> None:
        """Format: ``{user} on {trip}``."""
        participant = TripParticipantFactory.create()
        rendered = participant.to_string()
        assert str(participant.user) in rendered
        assert participant.trip.to_string() in rendered
        assert str(participant) == rendered

    def test_one_user_cannot_join_one_trip_twice(self) -> None:
        """The (trip, user) uniqueness constraint holds at the database."""
        participant = TripParticipantFactory.create()
        with pytest.raises(IntegrityError):
            TripParticipant.objects.create(trip=participant.trip, user=participant.user)

    def test_the_roster_reads_in_join_order(self) -> None:
        """Meta.ordering is joined_at, so the list reads as it filled up."""
        # ``without_organiser``: this asserts the ORDER of two rows, and
        # the organiser's own row would be a third, written first.
        trip = TripFactory.create(without_organiser=True)
        second = TripParticipantFactory.create(
            trip=trip,
            joined_at=datetime.datetime(2026, 3, 2, 9, 0, tzinfo=datetime.UTC),
        )
        first = TripParticipantFactory.create(
            trip=trip,
            joined_at=datetime.datetime(2026, 3, 1, 9, 0, tzinfo=datetime.UTC),
        )
        assert list(TripParticipant.objects.for_trip(trip)) == [first, second]


@pytest.mark.django_db
class TestTripDuration:
    """duration_hm — the length of the day, spelled as the route spells it.

    The point of these is not the arithmetic, which
    apps.core.durations.split_hours_minutes owns and tests/routes covers.
    It is that a trip and the route it was planned from produce the SAME
    string for the same span: a reader meeting "4h05m" on both is meeting
    one measurement, and two spellings would read as two.
    """

    def test_matches_the_source_route_for_the_same_span(self) -> None:
        """One measurement, one spelling, across two models."""
        started = datetime.datetime(2026, 3, 13, 9, 0, tzinfo=datetime.UTC)
        finished = datetime.datetime(2026, 3, 13, 13, 5, 40, tzinfo=datetime.UTC)
        route = RouteFactory.create(started_at=started, finished_at=finished)
        trip = TripFactory.create(duration=finished - started)

        assert trip.duration_hm == route.duration_hm
        assert trip.duration_hm == {"hours": "4", "minutes": "06"}

    def test_breaks_a_half_minute_tie_upwards(self) -> None:
        """The one input class the builtin ``round`` would get wrong.

        4h30m30s is 270.5 minutes. Banker's rounding gives 270, JavaScript's
        Math.round gives 271, and the trip card and the map popup would
        disagree by a minute about the same day.
        """
        trip = TripFactory.create(
            duration=datetime.timedelta(hours=4, minutes=30, seconds=30)
        )

        assert trip.duration_hm == {"hours": "4", "minutes": "31"}

    def test_states_an_hours_figure_under_an_hour(self) -> None:
        """Under an hour the day still has an hours figure: 0h41m, not 41m."""
        trip = TripFactory.create(duration=datetime.timedelta(minutes=41))

        assert trip.duration_hm == {"hours": "0", "minutes": "41"}

    def test_is_none_when_the_source_route_was_untimed(self) -> None:
        """The common case: a route or course export carries no times.

        Null, never a zero — the template omits the cell rather than
        drawing an empty one, on the same rule ascent_m already follows.
        """
        trip = TripFactory.create(duration=None)

        assert trip.duration_hm is None

    def test_is_none_for_a_non_positive_span(self) -> None:
        """Two identical stamps are a recording artefact, not a day."""
        trip = TripFactory.create(duration=datetime.timedelta(0))

        assert trip.duration_hm is None


def _copied_lift_day() -> tuple[list[list[float]], dict[str, Any], dict[str, Any]]:
    """Return a copy's untimed line, its rides in metres and its terrain.

    A walk 500 m and 100 m up, a chair 1,000 m and 500 m up, a walk 300 m
    and 50 m up (SNOW-1736): the climb without the chair is 150 m.
    """
    metres_per_degree = EARTH_RADIUS_M * math.pi / 180
    points = [
        [7.0, 46.0 + north / metres_per_degree, ele]
        for north, ele in (
            (0.0, 1400.0),
            (500.0, 1500.0),
            (1500.0, 2000.0),
            (1800.0, 2050.0),
        )
    ]
    timing = {
        "lift_ranges": [
            {"from_m": 500.0, "to_m": 1500.0, "kind": "chair_lift", "duration_s": None}
        ]
    }
    return points, timing, terrain_of(points)


@pytest.mark.django_db
class TestTripClimb:
    """``Trip.climb`` — the figures every surface shows (SNOW-1043)."""

    def test_model_heights_replace_the_stored_figures(self) -> None:
        """With heights, the terrain model's totals."""
        trip = TripFactory.create(
            points=DRIFTING_TRACK,
            ascent_m=200.0,
            descent_m=0.0,
            slope_samples=drifting_track_record(),
        )

        assert trip.climb == (40.0, 0.0)

    def test_without_heights_the_stored_figures_stand(self) -> None:
        """An unsampled trip shows what the parser measured."""
        trip = TripFactory.create(ascent_m=850.0, descent_m=1100.0, slope_samples=None)

        assert trip.climb == (850.0, 1100.0)

    def test_with_no_render_a_copys_rides_are_left_out(self) -> None:
        """SNOW-1736: the in-memory path reads a copy's metre ranges."""
        points, timing, record = _copied_lift_day()
        trip = TripFactory.create(
            points=points, timing=timing, ascent_m=150.0, slope_samples=record
        )
        trip.track_render = None

        assert trip.climb.ascent_m == pytest.approx(150.0, abs=0.5)
        trip.timing = None
        assert trip.climb.ascent_m == pytest.approx(650.0, abs=0.5)


@pytest.mark.django_db
class TestTripNotes:
    """SNOW-1563: the trip's notes and the observations added to it."""

    def test_notes_are_blank_by_default(self) -> None:
        assert TripFactory.create().notes == ""

    def test_a_trip_lists_its_observations(self) -> None:
        trip = TripFactory.create()
        linked = FieldObservationFactory.create(trip=trip)
        FieldObservationFactory.create()

        assert list(trip.observations.all()) == [linked]


@pytest.mark.django_db
class TestTripPlannedEstimate:
    """SNOW-1570: a plan's estimate, stored apart from ``duration``."""

    def test_the_estimate_is_null_when_not_given(self) -> None:
        """A trip made from an upload carries no estimate."""
        trip = TripFactory.create(tour=True)

        assert trip.planned_duration is None
        assert trip.planned_moving is None

    def test_the_estimate_is_stored_apart_from_the_duration(self) -> None:
        """Both fields round-trip, independent of ``duration``."""
        trip = TripFactory.create(
            duration=datetime.timedelta(hours=2),
            planned_duration=datetime.timedelta(hours=4, minutes=30),
            planned_moving=datetime.timedelta(hours=3),
        )
        trip.refresh_from_db()

        assert trip.duration == datetime.timedelta(hours=2)
        assert trip.planned_duration == datetime.timedelta(hours=4, minutes=30)
        assert trip.planned_moving == datetime.timedelta(hours=3)


@pytest.mark.django_db
class TestTrackShare:
    """SNOW-1572: one link to a trip's track, revocable on its own."""

    _REVOKED = datetime.datetime(2026, 3, 14, 10, 0, tzinfo=datetime.UTC)

    def test_live_keeps_the_unrevoked_shares(self) -> None:
        """live() and is_live state one predicate."""
        live = TrackShareFactory.create()
        revoked = TrackShareFactory.create(revoked_at=self._REVOKED)

        assert list(TrackShare.objects.live()) == [live]
        assert live.is_live is True
        assert revoked.is_live is False

    def test_one_live_share_per_trip(self) -> None:
        """The partial unique constraint refuses a second live row."""
        share = TrackShareFactory.create()

        with pytest.raises(IntegrityError):
            TrackShareFactory.create(trip=share.trip)

    def test_revoked_rows_sit_beside_the_live_one(self) -> None:
        """Revoked shares are kept, so their links can say so."""
        first = TrackShareFactory.create(revoked_at=self._REVOKED)
        TrackShareFactory.create(trip=first.trip, revoked_at=self._REVOKED)
        TrackShareFactory.create(trip=first.trip)

        assert first.trip.track_shares.count() == 3
        assert first.trip.track_shares.live().count() == 1

    def test_to_string_names_the_trip_and_the_state(self) -> None:
        """str() delegates to to_string()."""
        share = TrackShareFactory.create(trip__name="Mont Fort")

        assert str(share) == f"Track of {share.trip.to_string()} (live)"
        share.revoked_at = self._REVOKED
        assert share.to_string().endswith("(revoked)")

    def test_newest_first(self) -> None:
        """Meta.ordering is -created_at."""
        with freeze_time("2026-03-13T09:00:00Z"):
            older = TrackShareFactory.create(revoked_at=self._REVOKED)
        with freeze_time("2026-03-14T09:00:00Z"):
            newer = TrackShareFactory.create(trip=older.trip)

        assert list(TrackShare.objects.all()) == [newer, older]
