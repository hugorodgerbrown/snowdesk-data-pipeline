"""
tests/trips/test_line_links.py — a line's one permanent link (SNOW-1733).

Covers ``apps/trips/services/line_links.py``:

* Share line mints a token once: it is stable through Stop sharing and
  sharing again, through a plan getting its recording (Add to), and a trip
  whose line is shared is never the source Add to deletes;
* anyone on a trip may share and stop its line; a stranger is refused; a
  route only by its owner;
* a forced token collision retries, on the pre-check and on the unique
  index's IntegrityError, and gives up after every attempt collides;
* ``resolve`` finds a trip, then a route, else None;
* SNOW-1743: Share line refuses a recording (``RecordingNotShared``) and
  leaves a never-shared one and a stopped one as they were; Stop sharing
  still turns a recording's live link off;
* ``save_copy`` writes an untimed route under the cap, gaps and all;
* ``shared_by_name`` and ``untimed_line`` (moved from track_shares.py).
"""

from __future__ import annotations

import datetime
import uuid
from unittest.mock import patch

import pytest
from django.db import IntegrityError
from django.test import override_settings

from apps.routes.models import Route
from apps.routes.services.edits import edit_recording
from apps.routes.services.routes import RouteLimitReached
from apps.routes.services.track_render import copied_timing, lift_ranges_of
from apps.trips.models import Trip
from apps.trips.services import line_links
from apps.trips.services.line_links import (
    LineLinkCollision,
    RecordingNotShared,
    resolve,
    save_copy,
    share_route_line,
    share_trip_line,
    shared_by_name,
    stop_route_line,
    stop_trip_line,
    untimed_line,
)
from apps.trips.services.trips import RecordingTargetRefused, attach_recording
from tests.factories import (
    AccountFactory,
    RouteFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
)
from tests.trips.recordings import verbier_trip

pytestmark = pytest.mark.django_db


class TestShareTripLine:
    """Share line on a trip: one token, for anyone on it."""

    def test_mints_a_token_once(self) -> None:
        """The first share mints; a second hands out the same link."""
        trip = TripFactory.create()

        first = share_trip_line(trip.created_by, trip.uuid)
        second = share_trip_line(trip.created_by, trip.uuid)

        assert first.line_token
        assert len(first.line_token) >= 20
        assert second.line_token == first.line_token
        assert second.line_is_live

    def test_stable_through_stop_and_share_again(self) -> None:
        """Stop sharing keeps the token; sharing again turns it back on."""
        trip = TripFactory.create()
        token = share_trip_line(trip.created_by, trip.uuid).line_token

        stop_trip_line(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        assert trip.line_token == token
        assert not trip.line_is_live

        again = share_trip_line(trip.created_by, trip.uuid)
        assert again.line_token == token
        assert again.line_is_live

    def test_stop_is_idempotent_and_needs_no_token(self) -> None:
        """Stopping a line never shared leaves it unshared."""
        trip = TripFactory.create()

        stop_trip_line(trip.created_by, trip.uuid)
        stop_trip_line(trip.created_by, trip.uuid)

        trip.refresh_from_db()
        assert trip.line_token is None
        assert trip.line_off_at is None

    def test_a_participant_may_share_and_stop(self) -> None:
        """Anyone on the trip, not only the organiser."""
        trip = TripFactory.create()
        friend = TripParticipantFactory.create(trip=trip).user

        token = share_trip_line(friend, trip.uuid).line_token
        stop_trip_line(friend, trip.uuid)

        trip.refresh_from_db()
        assert trip.line_token == token
        assert not trip.line_is_live

    def test_a_stranger_is_refused(self) -> None:
        """Not on the trip: DoesNotExist, so the view answers 404."""
        trip = TripFactory.create()
        stranger = UserFactory.create()

        with pytest.raises(Trip.DoesNotExist):
            share_trip_line(stranger, trip.uuid)
        with pytest.raises(Trip.DoesNotExist):
            stop_trip_line(stranger, trip.uuid)

    def test_a_plan_keeps_its_link_when_it_gets_its_recording(self) -> None:
        """Add to puts a recording on the plan; the link does not change."""
        user = UserFactory.create()
        plan = TripFactory.create(
            created_by=user, date=datetime.date(2026, 3, 13), duration=None
        )
        source = TripFactory.create(created_by=user, tour=True)
        token = share_trip_line(user, plan.uuid).line_token

        trip = attach_recording(user, source, plan)

        trip.refresh_from_db()
        assert trip.pk == plan.pk
        assert trip.started_at is not None
        assert trip.line_token == token
        assert trip.line_is_live

    def test_a_shared_recording_is_never_deleted_by_add_to(self) -> None:
        """A trip whose line is shared holds more than its recording."""
        user = UserFactory.create()
        plan = TripFactory.create(
            created_by=user, date=datetime.date(2026, 3, 13), duration=None
        )
        # SNOW-1743: a recording is no longer shared, so its link is one
        # sent before: seeded directly.
        source = TripFactory.create(
            created_by=user, tour=True, line_token="sent-before-aaaaaaaaaa"
        )

        with pytest.raises(RecordingTargetRefused):
            attach_recording(user, source, plan)
        assert Trip.objects.filter(pk=source.pk).exists()


class TestShareRouteLine:
    """Share line on a route: its owner alone."""

    def test_the_owner_shares_and_stops(self) -> None:
        """One token, kept through Stop sharing: an untimed route."""
        route = RouteFactory.create(started_at=None, finished_at=None)

        token = share_route_line(route.user, route.uuid).line_token
        stop_route_line(route.user, route.uuid)

        route.refresh_from_db()
        assert route.line_token == token
        assert not route.line_is_live
        assert share_route_line(route.user, route.uuid).line_token == token

    def test_another_user_is_refused(self) -> None:
        """A route is its owner's to share."""
        route = RouteFactory.create()

        with pytest.raises(Route.DoesNotExist):
            share_route_line(UserFactory.create(), route.uuid)
        with pytest.raises(Route.DoesNotExist):
            stop_route_line(UserFactory.create(), route.uuid)

    def test_an_unknown_uuid_is_refused(self) -> None:
        """No such route."""
        with pytest.raises(Route.DoesNotExist):
            share_route_line(UserFactory.create(), uuid.uuid4())


class TestARecordingIsNotShared:
    """SNOW-1743: only a saved line is shared."""

    def test_a_never_shared_recording_is_refused_unchanged(self) -> None:
        """No token is minted."""
        trip = TripFactory.create(tour=True)

        with pytest.raises(RecordingNotShared):
            share_trip_line(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        assert trip.line_token is None

    def test_a_stopped_recording_stays_stopped(self) -> None:
        """Share line does not turn a stopped link back on."""
        route = RouteFactory.create(line_token="sent-before-bbbbbbbbbb")
        stop_route_line(route.user, route.uuid)
        route.refresh_from_db()
        stopped_at = route.line_off_at

        with pytest.raises(RecordingNotShared):
            share_route_line(route.user, route.uuid)
        route.refresh_from_db()
        assert route.line_token == "sent-before-bbbbbbbbbb"
        assert route.line_off_at == stopped_at
        assert not route.line_is_live

    def test_stop_sharing_still_works_on_a_live_recording(self) -> None:
        """A link sent before can be stopped."""
        trip = TripFactory.create(tour=True, line_token="sent-before-cccccccccc")
        assert trip.line_is_live

        stop_trip_line(trip.created_by, trip.uuid)

        stopped = Trip.objects.get(pk=trip.pk)
        assert not stopped.line_is_live
        assert stopped.line_token == "sent-before-cccccccccc"


class TestTokenCollision:
    """One namespace: a token another line holds is never handed out."""

    def test_a_token_a_route_holds_is_skipped(self) -> None:
        """The pre-check sees the route's token and tries again."""
        RouteFactory.create(line_token="taken-token-aaaaaaaaaaa")
        trip = TripFactory.create()

        with patch.object(
            line_links.secrets,
            "token_urlsafe",
            side_effect=["taken-token-aaaaaaaaaaa", "fresh-token-bbbbbbbbbbb"],
        ):
            shared = share_trip_line(trip.created_by, trip.uuid)

        assert shared.line_token == "fresh-token-bbbbbbbbbbb"

    def test_an_integrity_error_retries(self) -> None:
        """A token that lands between the check and the write is retried."""
        RouteFactory.create(line_token="raced-token-ccccccccccc")
        route = RouteFactory.create(started_at=None, finished_at=None)

        with (
            patch.object(line_links, "_token_taken", return_value=False),
            patch.object(
                line_links.secrets,
                "token_urlsafe",
                side_effect=["raced-token-ccccccccccc", "fresh-token-ddddddddddd"],
            ),
        ):
            shared = share_route_line(route.user, route.uuid)

        assert shared.line_token == "fresh-token-ddddddddddd"

    def test_gives_up_after_every_attempt_collides(self) -> None:
        """A runaway guard, not a realistic path."""
        trip = TripFactory.create()

        with (
            patch.object(line_links, "_token_taken", return_value=True),
            pytest.raises(LineLinkCollision),
        ):
            share_trip_line(trip.created_by, trip.uuid)

    def test_gives_up_after_every_insert_is_refused(self) -> None:
        """Every write refused by the index: the same guard."""
        route = RouteFactory.create(started_at=None, finished_at=None)

        with (
            patch.object(line_links, "_token_taken", return_value=False),
            patch.object(
                Route.objects, "filter", side_effect=IntegrityError("refused")
            ),
            pytest.raises(LineLinkCollision),
        ):
            line_links._share(Route, route.pk)


class TestResolve:
    """``resolve``: the trip or route behind a token."""

    def test_finds_a_trip_then_a_route(self) -> None:
        """Either kind of line answers its token."""
        trip = TripFactory.create(line_token="trip-token")
        route = RouteFactory.create(line_token="route-token")

        assert resolve("trip-token") == trip
        assert resolve("route-token") == route

    def test_a_stopped_line_still_resolves(self) -> None:
        """The view tells a stopped link (410) from an unknown one (404)."""
        trip = TripFactory.create(
            line_token="stopped",
            line_off_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        )

        assert resolve("stopped") == trip

    def test_unknown_and_empty_are_none(self) -> None:
        """No line holds it."""
        assert resolve("nobody") is None
        assert resolve("") is None


class TestSaveCopy:
    """``save_copy``: an untimed route on the reader's account."""

    def test_copies_a_recorded_trip_untimed(self) -> None:
        """No times, the trip's name, the reader's route."""
        trip = TripFactory.create(tour=True, name="Friday on Mont Fort")
        reader = UserFactory.create()

        route = save_copy(reader, trip)

        assert route.user == reader
        assert route.name == "Friday on Mont Fort"
        assert route.started_at is None
        assert route.finished_at is None
        assert all(len(point) == 3 for point in route.points)
        assert route.skied_on_trip is None

    def test_copies_a_route_with_its_gaps(self) -> None:
        """SNOW-1732: a kept line's breaks travel with the copy."""
        trip = TripFactory.create(tour=True)
        edit_recording(
            Trip,
            trip.pk,
            enqueue_walk=lambda _: None,
            kept=[[0.0, 800.0], [1500.0, 2500.0]],
        )
        trip.refresh_from_db()

        route = save_copy(UserFactory.create(), trip)

        assert route.breaks == trip.breaks == [2]

    def test_copies_a_route(self) -> None:
        """A route's line, named as it is."""
        source = RouteFactory.create(name="Col de Balme")

        route = save_copy(UserFactory.create(), source)

        assert route.name == "Col de Balme"
        assert route.pk != source.pk

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_respects_the_cap(self) -> None:
        """At the cap, nothing is written."""
        reader = UserFactory.create()
        RouteFactory.create(user=reader)

        with pytest.raises(RouteLimitReached):
            save_copy(reader, RouteFactory.create())
        assert Route.objects.filter(user=reader).count() == 1


class TestSharedByName:
    """``shared_by_name``: the display name, else nothing."""

    def test_is_the_display_name(self) -> None:
        """The name the account chose, stripped."""
        account = AccountFactory.create(display_name="  Hugo ")

        assert shared_by_name(account.user) == "Hugo"

    def test_is_empty_for_an_empty_display_name(self) -> None:
        """Never the email's local part."""
        account = AccountFactory.create(
            display_name="", user__email="marta.secret@example.com"
        )

        assert shared_by_name(account.user) == ""

    def test_is_empty_for_a_user_with_no_account(self) -> None:
        """A staff superuser may have no Account."""
        assert shared_by_name(UserFactory.create()) == ""


class TestUntimedLine:
    """``untimed_line``: the line as Save a copy writes it."""

    def test_strips_the_times_and_names_it_after_the_trip(self) -> None:
        """No times, no timing, no start: an ordinary route's shape."""
        trip = TripFactory.create(tour=True, name="Friday on Mont Fort")

        parsed = untimed_line(trip)

        assert parsed.name == "Friday on Mont Fort"
        assert parsed.points == [point[:3] for point in trip.points]
        assert parsed.started_at is None
        assert parsed.finished_at is None
        assert parsed.timing is None
        assert parsed.bounds == trip.bounds

    def test_carries_the_days_lift_rides_in_metres(self) -> None:
        """SNOW-1736: the rides alone, placed on the line, no ride time."""
        trip = verbier_trip()

        parsed = untimed_line(trip)

        assert parsed.timing == copied_timing(trip.points, trip.timing)
        assert parsed.timing is not None
        assert set(parsed.timing) == {"lift_ranges"}
        assert (
            lift_ranges_of(parsed.points, parsed.timing) == parsed.timing["lift_ranges"]
        )
