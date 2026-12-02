"""
tests/trips/test_track_share_views.py — Share track (SNOW-1572).

trip_track_share_create (POST, JSON):
  the organiser gets the Explorer's absolute URL, the same while live;
  403 anonymous, 404 for anyone but the organiser, 409 for a plan, 429
  past the rate limit; with no Explorer served, the mint is a 404.

trip_track_share_revoke (POST, JSON, SNOW-1596):
  the organiser turns the link off and its old link answers 410 on the
  Explorer; a GET is 405; 403 anonymous, 404 for a participant or a
  stranger (the link stays live), 409 for a plan, 429 past the rate limit.

The trip page (trips:detail):
  on the organiser's recorded trip the "…" menu offers Share trip and
  Share track, and the root carries both revoke URL templates;
  a plan's menu offers Share trip alone; a participant has neither.

The rate-limit tests patch ``is_ratelimited``, as tests/trips/test_share_views.py
explains.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.fixtures import Settings

from apps.trips.models import TrackShare, Trip
from apps.trips.services.participants import join_trip
from apps.trips.services.track_shares import mint_track_share
from tests.factories import TripFactory, UserFactory
from tests.trips.recordings import verbier_trip

_EXPLORER = "gpx.example.test"


@pytest.fixture(autouse=True)
def _explorer(settings: Settings) -> None:
    """Serve the GPX Explorer on its own host."""
    settings.EXPLORER_HOST = _EXPLORER
    settings.EXPLORER_AT_PATH = False
    settings.ALLOWED_HOSTS = [_EXPLORER, "testserver"]
    settings.SITE_BASE_URL = "https://snowdesk.example"


def _recorded() -> Trip:
    """Return a trip with a recorded track."""
    return TripFactory.create(tour=True)


def _create(client: Client, trip: Trip) -> Any:
    """POST Share track for a trip."""
    url = reverse("trips:track_share_create", args=[trip.uuid])
    return client.post(url)


def _revoke(client: Client, trip: Trip) -> Any:
    """POST Stop sharing the track for a trip."""
    url = reverse("trips:track_share_revoke", args=[trip.uuid])
    return client.post(url)


@pytest.mark.django_db
class TestTrackShareCreate:
    """POST /trips/<uuid>/track-share/."""

    def test_returns_the_explorers_absolute_url(self, client: Client) -> None:
        """The body goes straight to the native share sheet."""
        trip = _recorded()
        client.force_login(trip.created_by)

        response = _create(client, trip)

        assert response.status_code == 200
        share = TrackShare.objects.get(trip=trip)
        assert response.json() == {"url": f"https://{_EXPLORER}/t/{share.token}/"}

    def test_is_the_same_link_while_live(self, client: Client) -> None:
        """Pressing Share track again hands out the same link."""
        trip = _recorded()
        client.force_login(trip.created_by)

        first = _create(client, trip).json()
        second = _create(client, trip).json()

        assert first == second

    def test_is_under_gpx_on_staging(self, client: Client, settings: Settings) -> None:
        """With the Explorer mounted at /gpx/, the link is there."""
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = True
        trip = _recorded()
        client.force_login(trip.created_by)

        url = _create(client, trip).json()["url"]

        assert url.startswith("https://snowdesk.example/gpx/t/")

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """Sharing is a signed-in act."""
        assert _create(client, _recorded()).status_code == 403

    def test_404_for_anyone_but_the_organiser(self, client: Client) -> None:
        """A participant and a stranger alike: not theirs reads as not found."""
        trip = _recorded()
        participant = UserFactory.create()
        join_trip(participant, trip)

        for user in (participant, UserFactory.create()):
            client.force_login(user)
            assert _create(client, trip).status_code == 404
        assert not TrackShare.objects.exists()

    def test_409_for_a_plan(self, client: Client) -> None:
        """A plan has no recorded track."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = _create(client, trip)

        assert response.status_code == 409
        assert response.json() == {"error": "not_recorded"}

    def test_404_where_no_explorer_is_served(
        self, client: Client, settings: Settings
    ) -> None:
        """There is no page for the link to open."""
        settings.EXPLORER_HOST = ""
        trip = _recorded()
        client.force_login(trip.created_by)

        assert _create(client, trip).status_code == 404
        assert not TrackShare.objects.exists()

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """django-ratelimit sets request.limited; the view answers 429."""
        trip = _recorded()
        client.force_login(trip.created_by)

        with (
            patch("apps.trips.views.mint_track_share") as mint,
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        ):
            response = _create(client, trip)

        assert response.status_code == 429
        mint.assert_not_called()


@pytest.mark.django_db
class TestTrackShareRevoke:
    """POST /trips/<uuid>/track-share/revoke/ (SNOW-1596)."""

    def test_turns_the_link_off(self, client: Client) -> None:
        """The old link then says the track is no longer shared."""
        trip = verbier_trip()
        share = mint_track_share(trip.created_by, trip.uuid)
        client.force_login(trip.created_by)

        response = _revoke(client, trip)

        assert response.status_code == 200
        assert response.json() == {"revoked": True}
        gone = Client(HTTP_HOST=_EXPLORER).get(f"/t/{share.token}/")
        assert gone.status_code == 410
        assert "This track is no longer shared." in gone.content.decode()

    def test_405_for_a_get(self, client: Client) -> None:
        """A write: a GET changes nothing."""
        trip = _recorded()
        mint_track_share(trip.created_by, trip.uuid)
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:track_share_revoke", args=[trip.uuid]))

        assert response.status_code == 405
        assert TrackShare.objects.live().filter(trip=trip).exists()

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """Revoking is a signed-in act."""
        trip = _recorded()
        mint_track_share(trip.created_by, trip.uuid)

        assert _revoke(client, trip).status_code == 403
        assert TrackShare.objects.live().filter(trip=trip).exists()

    def test_404_for_anyone_but_the_organiser(self, client: Client) -> None:
        """A participant and a stranger alike; the link stays live."""
        trip = _recorded()
        mint_track_share(trip.created_by, trip.uuid)
        participant = UserFactory.create()
        join_trip(participant, trip)

        for user in (participant, UserFactory.create()):
            client.force_login(user)
            assert _revoke(client, trip).status_code == 404
        assert TrackShare.objects.live().filter(trip=trip).exists()

    def test_409_for_a_plan(self, client: Client) -> None:
        """Both endpoints refuse a plan."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        assert _revoke(client, trip).status_code == 409

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """As the mint."""
        trip = _recorded()
        client.force_login(trip.created_by)

        with (
            patch("apps.trips.views.revoke_track_share") as revoke,
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
        ):
            response = _revoke(client, trip)

        assert response.status_code == 429
        revoke.assert_not_called()


@pytest.mark.django_db
class TestTripPageShareChoices:
    """The trip page's Share on a recorded trip, and on a plan."""

    def test_a_recorded_trip_offers_both_in_the_menu(self, client: Client) -> None:
        """The "…" menu holds Share trip and Share track."""
        trip = _recorded()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        menu = html[html.index('id="trip-page-actions-menu"') :]
        assert f'data-trip-share="{trip.uuid}"' in menu
        assert f'data-trip-track-share="{trip.uuid}"' in menu
        assert "Share trip" in html
        assert "Share track" in html
        assert 'data-trip-track-share-url="/trips/__UUID__/track-share/"' in html
        assert (
            'data-trip-track-share-revoke-url="/trips/__UUID__/track-share/revoke/"'
        ) in html
        assert 'id="trip-share-choices"' not in html

    def test_a_plan_offers_share_trip_alone(self, client: Client) -> None:
        """No recorded track: Share trip in the menu, and no Share track."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-share-trip"' in html
        assert "data-trip-track-share=" not in html
        assert "data-trip-track-share-url" not in html
        assert "Share track" not in html

    def test_a_participant_has_neither(self, client: Client) -> None:
        """Sharing is the organiser's."""
        trip = _recorded()
        reader = UserFactory.create()
        join_trip(reader, trip)
        client.force_login(reader)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "data-trip-track-share" not in html
        assert "data-trip-share=" not in html
        assert "Share track" not in html
