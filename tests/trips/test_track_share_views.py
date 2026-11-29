"""
tests/trips/test_track_share_views.py — Share track (SNOW-1572).

trip_track_share_create (POST, JSON):
  the organiser gets the Explorer's absolute URL, the same while live;
  403 anonymous, 404 for anyone but the organiser, 409 for a plan, 429
  past the rate limit; with no Explorer served, the mint is a 404.

Stop sharing the track is gone (SNOW-1584): its URL no longer resolves,
and a row revoked before then still answers 410 on the Explorer.

The trip page (trips:detail):
  on the organiser's recorded trip the "…" menu offers Share trip and
  Share track, with no "Shared track" line and no Stop sharing;
  a plan's menu offers Share trip alone; a participant has neither.

The rate-limit tests patch ``is_ratelimited``, as tests/trips/test_share_views.py
explains.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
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
class TestStopSharingTheTrackIsGone:
    """SNOW-1584: no control turns a track's link off any more."""

    def test_the_revoke_url_no_longer_resolves(self) -> None:
        """The endpoint is removed, not just unlinked."""
        with pytest.raises(NoReverseMatch):
            reverse("trips:track_share_revoke", args=[_recorded().uuid])

    def test_the_old_path_is_a_404(self, client: Client) -> None:
        """A stale client posting to it finds nothing there."""
        trip = _recorded()
        client.force_login(trip.created_by)

        response = client.post(f"/trips/{trip.uuid}/track-share/revoke/")

        assert response.status_code == 404

    def test_a_row_revoked_before_still_answers_410(self) -> None:
        """Links turned off before SNOW-1584 keep saying so."""
        trip = verbier_trip()
        share = mint_track_share(trip.created_by, trip.uuid)
        TrackShare.objects.filter(pk=share.pk).update(revoked_at=timezone.now())

        gone = Client(HTTP_HOST=_EXPLORER).get(f"/t/{share.token}/")

        assert gone.status_code == 410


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
        assert 'id="trip-share-choices"' not in html
        assert "revoke" not in html
        assert 'data-testid="trip-track-share-note"' not in html

    def test_no_stop_sharing_once_the_track_is_shared(self, client: Client) -> None:
        """A live track link adds no line and no Stop sharing."""
        trip = _recorded()
        mint_track_share(trip.created_by, trip.uuid)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "Stop sharing" not in html
        assert "Shared track" not in html

    def test_a_plan_offers_share_trip_alone(self, client: Client) -> None:
        """No recorded track: Share trip in the menu, and no Share track."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-share-trip"' in html
        assert "data-trip-track-share" not in html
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
