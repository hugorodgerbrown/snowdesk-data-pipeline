"""
tests/trips/test_services_shares.py — Tests for apps.trips.services.shares.

mint_trip_share:
  sets a token and an expiry, and is organiser-scoped;
  minting again ROTATES, so the previous link stops working;
  the collision-retry loop exhausts into TripShareTokenCollision.

revoke_trip_share (SNOW-1596):
  nulls the token, is idempotent, and is organiser-scoped.

share_expiry_for (SNOW-1584):
  before the trip's day, the end of the day after it;
  on the day and after it, 24 hours from the share.

The whole file runs under a frozen clock. It is not only the expiry
assertions that need it: TripFactory's default date is fixed, so whether
any link is live at all depends on where "now" sits relative to it, and a
suite that passed in March and failed in September would be a suite about
the calendar.
"""

from __future__ import annotations

import datetime
from unittest.mock import patch

import pytest
from django.db import IntegrityError
from freezegun import freeze_time

from apps.trips.models import Trip
from apps.trips.services.shares import (
    TripShareTokenCollision,
    mint_trip_share,
    revoke_trip_share,
    share_expiry_for,
)
from tests.factories import TripFactory, UserFactory

# A fixed "now" for every expiry assertion, before TripFactory's default
# date, so a freshly minted link is live.
_NOW = "2026-01-10T09:00:00+00:00"
_NOW_DT = datetime.datetime(2026, 1, 10, 9, 0, tzinfo=datetime.UTC)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestMintTripShare:
    """Minting the one link a trip has."""

    def test_sets_a_token_and_an_expiry(self) -> None:
        """Both halves, or the link is not live."""
        trip = TripFactory.create()
        minted = mint_trip_share(trip.created_by, trip.uuid)
        assert minted.share_token
        assert minted.share_expires_at is not None
        assert minted.share_is_live

    def test_is_organiser_scoped(self) -> None:
        """A participant cannot mint a link for somebody else's trip."""
        trip = TripFactory.create()
        stranger = UserFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            mint_trip_share(stranger, trip.uuid)

    def test_a_link_shared_before_the_day_lasts_until_the_day_after(
        self,
    ) -> None:
        """Minted months ahead, the link works until the end of the day after."""
        trip = TripFactory.create(date=datetime.date(2026, 4, 18))
        minted = mint_trip_share(trip.created_by, trip.uuid)

        assert minted.share_expires_at == datetime.datetime(
            2026, 4, 19, 23, 59, 59, 999999, tzinfo=datetime.UTC
        )

    def test_a_link_shared_after_the_day_lasts_24_hours(self) -> None:
        """A past trip's fresh link is live, for a day from the share."""
        trip = TripFactory.create(date=datetime.date(2025, 12, 1))
        minted = mint_trip_share(trip.created_by, trip.uuid)

        assert minted.share_expires_at == _NOW_DT + datetime.timedelta(hours=24)
        assert minted.share_is_live
        assert Trip.objects.shared().filter(pk=trip.pk).exists()

    def test_minting_again_rotates_the_token(self) -> None:
        """The organiser's only revoke-and-reshare."""
        trip = TripFactory.create()
        first = mint_trip_share(trip.created_by, trip.uuid).share_token
        second = mint_trip_share(trip.created_by, trip.uuid).share_token

        assert first != second
        assert not Trip.objects.shared().filter(share_token=first).exists()
        assert Trip.objects.shared().filter(share_token=second).exists()

    def test_a_collision_is_retried_and_eventually_raises(self) -> None:
        """The ceiling is a runaway guard, and it is reachable.

        Forced by making every save collide. With ~66 bits of entropy this
        cannot happen in practice, which is exactly why it needs a test
        rather than a production incident to exercise it.
        """
        trip = TripFactory.create()
        with (
            patch.object(Trip, "save", side_effect=IntegrityError("token")),
            pytest.raises(TripShareTokenCollision),
        ):
            mint_trip_share(trip.created_by, trip.uuid)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestRevokeTripShare:
    """Stop sharing the link (SNOW-1596)."""

    def test_nulls_the_token(self) -> None:
        """Nulled, not expired, so the value is free for a later mint."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)

        revoked = revoke_trip_share(trip.created_by, trip.uuid)

        revoked.refresh_from_db()
        assert revoked.share_token is None
        assert revoked.share_expires_at is None
        assert not revoked.share_is_live
        assert not Trip.objects.shared().filter(pk=trip.pk).exists()

    def test_is_idempotent(self) -> None:
        """Revoking an unshared trip is not an error."""
        trip = TripFactory.create()
        assert revoke_trip_share(trip.created_by, trip.uuid).share_token is None
        assert revoke_trip_share(trip.created_by, trip.uuid).share_token is None

    def test_is_organiser_scoped(self) -> None:
        """A participant or stranger cannot kill the organiser's link."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        stranger = UserFactory.create()

        with pytest.raises(Trip.DoesNotExist):
            revoke_trip_share(stranger, trip.uuid)

        trip.refresh_from_db()
        assert trip.share_is_live


class TestShareExpiryFor:
    """SNOW-1584: a trip's link lasts until the day after the trip."""

    def test_before_the_day_is_the_end_of_the_day_after(self) -> None:
        """The evening before, the day and the day after."""
        trip = Trip(date=datetime.date(2026, 3, 14))
        now = datetime.datetime(2026, 3, 13, 20, 0, tzinfo=datetime.UTC)

        assert share_expiry_for(trip, now) == datetime.datetime(
            2026, 3, 15, 23, 59, 59, 999999, tzinfo=datetime.UTC
        )

    def test_on_the_day_is_24_hours_from_now(self) -> None:
        """Shared on the morning of the trip: a day from the share."""
        trip = Trip(date=datetime.date(2026, 3, 14))
        now = datetime.datetime(2026, 3, 14, 7, 30, tzinfo=datetime.UTC)

        assert share_expiry_for(trip, now) == now + datetime.timedelta(hours=24)

    def test_after_the_day_is_24_hours_from_now(self) -> None:
        """Shared a week later, to show the group what they did."""
        trip = Trip(date=datetime.date(2026, 3, 14))
        now = datetime.datetime(2026, 3, 21, 18, 0, tzinfo=datetime.UTC)

        assert share_expiry_for(trip, now) == now + datetime.timedelta(hours=24)

    @pytest.mark.django_db
    def test_rotating_on_the_day_gives_a_fresh_24_hours(self) -> None:
        """Sharing again mints a new token on the same rule, from now."""
        trip = TripFactory.create(date=datetime.date(2026, 3, 14))
        with freeze_time("2026-03-14T08:00:00+00:00"):
            first = mint_trip_share(trip.created_by, trip.uuid)
            first_token = first.share_token
        with freeze_time("2026-03-14T20:00:00+00:00"):
            second = mint_trip_share(trip.created_by, trip.uuid)

        assert second.share_token != first_token
        assert second.share_expires_at == datetime.datetime(
            2026, 3, 15, 20, 0, tzinfo=datetime.UTC
        )
