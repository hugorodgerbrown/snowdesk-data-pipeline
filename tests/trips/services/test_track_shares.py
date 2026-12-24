"""
tests/trips/services/test_track_shares.py — a trip's track, shared (SNOW-1572).

Covers ``apps/trips/services/track_shares.py``:

* ``mint_track_share`` is idempotent while a share is live, mints a new
  token after a revoke, refuses a non-organiser, an unknown uuid and a trip
  with no recorded track, and answers the winner's row when an overlapping
  mint loses the one-live-share constraint; rotating the trip's own link
  leaves the track share alone;
* ``revoke_track_share`` (SNOW-1596) stamps the row and keeps it, is
  idempotent, refuses a non-organiser and a plan, and leaves
  ``Trip.share_token`` alone, as revoking the trip's own link leaves the
  track share alone;
* ``shared_by_name`` is the display name, or "" for an empty one or a
  user with no Account, never the email's local part;
* ``untimed_track`` is the line with its times stripped, named after the
  trip, carrying only its lift rides in metres (SNOW-1736).
"""

from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from freezegun import freeze_time

from apps.routes.services.edits import edit_recording
from apps.routes.services.track_render import copied_timing, lift_ranges_of
from apps.trips.models import TrackShare, Trip
from apps.trips.services.shares import (
    TripShareTokenCollision,
    mint_trip_share,
    revoke_trip_share,
)
from apps.trips.services.track_shares import (
    TrackShareRefused,
    live_share_for,
    mint_track_share,
    revoke_track_share,
    shared_by_name,
    untimed_track,
)
from tests.factories import AccountFactory, TripFactory, UserFactory
from tests.trips.recordings import verbier_trip

pytestmark = pytest.mark.django_db

# Before the tour trait's date, so the trip's own link is live once minted.
_NOW = "2026-03-01T09:00:00+00:00"


def _recorded() -> Trip:
    """Return a trip with a recorded track."""
    return TripFactory.create(tour=True)


class TestMintTrackShare:
    """``mint_track_share``: one live link per trip."""

    def test_mints_a_live_share_for_the_organiser(self) -> None:
        """A url-safe token on a live row, created by the organiser."""
        trip = _recorded()

        share = mint_track_share(trip.created_by, trip.uuid)

        assert share.is_live
        assert share.trip == trip
        assert share.created_by == trip.created_by
        assert len(share.token) == 11

    def test_is_idempotent_while_live(self) -> None:
        """Pressing Share track again hands out the same link."""
        trip = _recorded()

        first = mint_track_share(trip.created_by, trip.uuid)
        second = mint_track_share(trip.created_by, trip.uuid)

        assert second.pk == first.pk
        assert TrackShare.objects.count() == 1

    def test_revoking_then_minting_gives_a_new_token(self) -> None:
        """The revoked link stays dead; the new one is a new row."""
        trip = _recorded()
        first = mint_track_share(trip.created_by, trip.uuid)
        revoke_track_share(trip.created_by, trip.uuid)

        second = mint_track_share(trip.created_by, trip.uuid)

        assert second.token != first.token
        first.refresh_from_db()
        assert first.revoked_at is not None
        assert second.is_live

    def test_a_non_organiser_gets_does_not_exist(self) -> None:
        """Organiser-scoped by the lookup: not theirs reads as not found."""
        trip = _recorded()

        with pytest.raises(Trip.DoesNotExist):
            mint_track_share(UserFactory.create(), trip.uuid)

    def test_an_unknown_uuid_gets_does_not_exist(self) -> None:
        """A uuid that matches nothing."""
        with pytest.raises(Trip.DoesNotExist):
            mint_track_share(UserFactory.create(), uuid.uuid4())

    def test_a_trip_with_no_recorded_track_is_refused(self) -> None:
        """A plan has a line, but no track to share."""
        trip = TripFactory.create()

        with pytest.raises(TrackShareRefused):
            mint_track_share(trip.created_by, trip.uuid)
        assert not TrackShare.objects.exists()

    def test_an_overlapping_mint_answers_the_winners_row(self) -> None:
        """The second insert loses the constraint and reads the first's."""
        trip = _recorded()
        winner = TrackShare.objects.create(
            trip=trip, created_by=trip.created_by, token="winner"
        )
        # The loser looked before the winner wrote, so it saw no live row.
        with patch(
            "apps.trips.services.track_shares.live_share_for",
            side_effect=[None, winner],
        ):
            share = mint_track_share(trip.created_by, trip.uuid)

        assert share.pk == winner.pk
        assert TrackShare.objects.count() == 1

    def test_gives_up_after_every_token_collides(self) -> None:
        """A runaway guard: the same token every time."""
        trip = _recorded()
        TrackShare.objects.create(
            trip=TripFactory.create(tour=True), created_by=trip.created_by, token="same"
        )

        with (
            patch("secrets.token_urlsafe", return_value="same"),
            pytest.raises(TripShareTokenCollision),
        ):
            mint_track_share(trip.created_by, trip.uuid)


class TestTripLinkAndTrackLink:
    """The trip's own link and the track's are separate rows."""

    @freeze_time(_NOW)
    def test_rotating_the_trips_link_leaves_the_track_share(self) -> None:
        """Sharing the trip again leaves the track link live."""
        trip = _recorded()
        mint_trip_share(trip.created_by, trip.uuid)
        share = mint_track_share(trip.created_by, trip.uuid)

        mint_trip_share(trip.created_by, trip.uuid)

        share.refresh_from_db()
        assert share.is_live
        assert live_share_for(trip) == share


class TestRevokeTrackShare:
    """``revoke_track_share``: off, and kept (SNOW-1596)."""

    def test_stamps_the_row_and_keeps_it(self) -> None:
        """The old link can say it is no longer shared."""
        trip = _recorded()
        share = mint_track_share(trip.created_by, trip.uuid)

        revoke_track_share(trip.created_by, trip.uuid)

        share.refresh_from_db()
        assert share.revoked_at is not None
        assert live_share_for(trip) is None

    def test_is_idempotent(self) -> None:
        """Revoking twice, or with no live share, is not an error."""
        trip = _recorded()
        share = mint_track_share(trip.created_by, trip.uuid)

        revoke_track_share(trip.created_by, trip.uuid)
        share.refresh_from_db()
        first_stamp = share.revoked_at
        revoke_track_share(trip.created_by, trip.uuid)

        share.refresh_from_db()
        assert share.revoked_at == first_stamp
        assert TrackShare.objects.count() == 1

    def test_a_non_organiser_gets_does_not_exist(self) -> None:
        """The same lookup as the mint; the link stays live."""
        trip = _recorded()
        mint_track_share(trip.created_by, trip.uuid)

        with pytest.raises(Trip.DoesNotExist):
            revoke_track_share(UserFactory.create(), trip.uuid)
        assert live_share_for(trip) is not None

    def test_a_trip_with_no_recorded_track_is_refused(self) -> None:
        """Both endpoints refuse a plan."""
        trip = TripFactory.create()

        with pytest.raises(TrackShareRefused):
            revoke_track_share(trip.created_by, trip.uuid)

    @freeze_time(_NOW)
    def test_leaves_the_trips_own_link_alone(self) -> None:
        """Stop sharing the track does not touch Trip.share_token."""
        trip = _recorded()
        mint_trip_share(trip.created_by, trip.uuid)
        mint_track_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        token = trip.share_token

        revoke_track_share(trip.created_by, trip.uuid)

        trip.refresh_from_db()
        assert trip.share_token == token
        assert trip.share_is_live

    @freeze_time(_NOW)
    def test_revoking_the_trips_link_leaves_the_track_share(self) -> None:
        """And the reverse: Stop sharing the trip leaves the track link live."""
        trip = _recorded()
        mint_trip_share(trip.created_by, trip.uuid)
        share = mint_track_share(trip.created_by, trip.uuid)

        revoke_trip_share(trip.created_by, trip.uuid)

        share.refresh_from_db()
        assert share.is_live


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


class TestUntimedTrack:
    """``untimed_track``: the line as Save to Snowdesk hands it over."""

    def test_strips_the_times_and_names_it_after_the_trip(self) -> None:
        """No times, no timing, no start: an ordinary route's shape."""
        trip = TripFactory.create(tour=True, name="Friday on Mont Fort")

        parsed = untimed_track(trip)

        assert parsed.name == "Friday on Mont Fort"
        assert all(len(point) == 3 for point in parsed.points)
        assert parsed.points == [point[:3] for point in trip.points]
        assert parsed.started_at is None
        assert parsed.finished_at is None
        assert parsed.timing is None
        assert parsed.distance_m == trip.distance_m
        assert parsed.bounds == trip.bounds
        assert parsed.creator == ""

    def test_a_kept_lines_breaks_travel_with_it(self) -> None:
        """SNOW-1732: the saved route has the same gaps."""
        trip = TripFactory.create(tour=True)
        edit_recording(
            Trip,
            trip.pk,
            enqueue_walk=lambda _: None,
            kept=[[0.0, 800.0], [1500.0, 2500.0]],
        )
        trip.refresh_from_db()

        parsed = untimed_track(trip)

        assert parsed.breaks == trip.breaks == [2]

    def test_carries_the_days_lift_rides_in_metres(self) -> None:
        """SNOW-1736: the rides alone, placed on the line, no ride time."""
        trip = verbier_trip()

        parsed = untimed_track(trip)

        assert parsed.timing == copied_timing(trip.points, trip.timing)
        assert parsed.timing is not None
        assert set(parsed.timing) == {"lift_ranges"}
        assert all(ride["duration_s"] is None for ride in parsed.timing["lift_ranges"])
        assert (
            lift_ranges_of(parsed.points, parsed.timing) == parsed.timing["lift_ranges"]
        )
