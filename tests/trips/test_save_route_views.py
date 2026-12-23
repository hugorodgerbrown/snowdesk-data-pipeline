"""
tests/trips/test_save_route_views.py — the Save route endpoints (SNOW-824).

trips:save_route_shared (POST /trips/partials/s/<token>/save-route/) and
trips:save_route (POST /trips/partials/<uuid>/save-route/):
  400 for a plain request, 403 anonymous, 404 for a dead token / a trip the
    caller is not on;
  a save writes a route owned by the caller and answers the saved-state
    control;
  a second save writes no second route;
  409 at the routes cap.

On the rendered pages, SNOW-848 inverted every assertion: the control is
offered NOWHERE. A trip is saved whole now — "Join this trip … keeps it in
your trips with the route and meeting point" — and a separate Save-route
button beside that asked two questions where the design asks one. The
endpoints stay and stay tested; only the surfaces changed. See
``TestNoSaveRouteControlOnEitherSurface``.

trips:save_recorded_route and trips:attach_recording (SNOW-1568):
  organiser only (403 for a participant, 404 for a stranger), 400 for a
    plain request, GET refused; Save has no date gate, answers "Route
    saved" (as a menu item with menu=1) and 409 at the routes cap; Add to
    answers the target's result card, 409 for a recorded target, 400 with
    no recording named (``pending=1`` included, SNOW-1737).

The trip page's "…" menu (SNOW-1570): Save to my routes is offered to the
  organiser of a recorded trip and to nobody else, reads "Route saved"
  once the line is a route, and its page post (page=1) also fills the
  page's status line out of band.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from freezegun import freeze_time

from apps.routes.models import Route
from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from apps.trips.services.shares import mint_trip_share
from tests.factories import RouteFactory, TripFactory, UserFactory

_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}

# Well before TripFactory's default date, so a minted link is live.
_NOW = "2026-01-10T09:00:00+00:00"


def _shared_trip(**kwargs: Any) -> Any:
    """Return a trip with a live share link, refreshed from the database."""
    trip = TripFactory.create(**kwargs)
    mint_trip_share(trip.created_by, trip.uuid)
    trip.refresh_from_db()
    return trip


@freeze_time(_NOW)
@pytest.mark.django_db
class TestSaveRouteFromTheShareLink:
    """POST /trips/partials/s/<token>/save-route/."""

    def test_writes_a_route_owned_by_the_caller(self, client: Client) -> None:
        """The recipient keeps the track, whether or not they join."""
        trip = _shared_trip()
        viewer = UserFactory.create()
        client.force_login(viewer)

        response = client.post(
            reverse("trips:save_route_shared", args=[trip.share_token]), **_HTMX
        )

        assert response.status_code == 200
        route = Route.objects.for_user(viewer).get()
        assert route.points == trip.points
        assert 'data-testid="trip-route-saved"' in response.content.decode()

    def test_saving_does_not_join(self, client: Client) -> None:
        """Two different acts: one puts a track on your map, one puts you
        in a group.
        """
        trip = _shared_trip()
        viewer = UserFactory.create()
        client.force_login(viewer)

        client.post(
            reverse("trips:save_route_shared", args=[trip.share_token]), **_HTMX
        )

        assert not trip.participants.filter(user=viewer).exists()

    def test_a_second_save_writes_no_second_route(self, client: Client) -> None:
        """A double tap must not spend a slot of the caller's cap."""
        trip = _shared_trip()
        viewer = UserFactory.create()
        client.force_login(viewer)
        url = reverse("trips:save_route_shared", args=[trip.share_token])

        assert client.post(url, **_HTMX).status_code == 200
        assert client.post(url, **_HTMX).status_code == 200
        assert Route.objects.for_user(viewer).count() == 1

    def test_400_without_the_htmx_header(self, client: Client) -> None:
        """Invariant 4."""
        trip = _shared_trip()
        client.force_login(UserFactory.create())
        url = reverse("trips:save_route_shared", args=[trip.share_token])
        assert client.post(url).status_code == 400

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """A saved route needs an account to sit on."""
        trip = _shared_trip()
        url = reverse("trips:save_route_shared", args=[trip.share_token])
        assert client.post(url, **_HTMX).status_code == 403

    def test_404_for_a_dead_token(self, client: Client) -> None:
        """One answer for unknown, revoked and expired alike."""
        client.force_login(UserFactory.create())
        url = reverse("trips:save_route_shared", args=["neverexisted"])
        assert client.post(url, **_HTMX).status_code == 404

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_409_at_the_routes_cap(self, client: Client) -> None:
        """A cap is a permanent failure, so 409 and not the transient 429."""
        trip = _shared_trip()
        viewer = UserFactory.create()
        # Different geometry from the trip's snapshot, or ``already_saved``
        # short-circuits to the saved state before the cap is ever reached —
        # RouteFactory and TripFactory share a default track.
        RouteFactory.create(user=viewer, points=[[1.0, 1.0, 0.0], [1.1, 1.1, 0.0]])
        client.force_login(viewer)

        response = client.post(
            reverse("trips:save_route_shared", args=[trip.share_token]), **_HTMX
        )

        assert response.status_code == 409
        assert Route.objects.for_user(viewer).count() == 1


@freeze_time(_NOW)
@pytest.mark.django_db
class TestSaveRouteFromTheObjectPage:
    """POST /trips/partials/<uuid>/save-route/."""

    def test_a_participant_can_save(self, client: Client) -> None:
        """The same act, on the surface a participant reads the trip on."""
        trip = TripFactory.create()
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        response = client.post(reverse("trips:save_route", args=[trip.uuid]), **_HTMX)

        assert response.status_code == 200
        assert Route.objects.for_user(joiner).count() == 1

    def test_the_organiser_can_save_their_own_trips_route(self, client: Client) -> None:
        """They already own the source route, but this is a copy of the
        SNAPSHOT — which may differ, and which is what the page shows.
        """
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.post(reverse("trips:save_route", args=[trip.uuid]), **_HTMX)

        assert response.status_code == 200

    def test_404_for_somebody_not_on_the_trip(self, client: Client) -> None:
        """Participation-scoped by the lookup — never an existence oracle."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())
        url = reverse("trips:save_route", args=[trip.uuid])
        assert client.post(url, **_HTMX).status_code == 404

    def test_400_without_the_htmx_header(self, client: Client) -> None:
        """Invariant 4."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)
        assert (
            client.post(reverse("trips:save_route", args=[trip.uuid])).status_code
            == 400
        )

    def test_403_for_an_anonymous_request(self, client: Client) -> None:
        """No account to save onto."""
        trip = TripFactory.create()
        url = reverse("trips:save_route", args=[trip.uuid])
        assert client.post(url, **_HTMX).status_code == 403


@freeze_time(_NOW)
@pytest.mark.django_db
class TestNoSaveRouteControlOnEitherSurface:
    """SNOW-848 took the control off the pages, and left the endpoints.

    A trip is now saved WHOLE — "Join this trip … keeps it in your trips
    with the route and meeting point" — and a second, separate Save-route
    button beside it made the page ask two questions where the design asks
    one. The endpoints above are untouched and still tested: what changed
    is that no rendered surface posts to them.

    These are the tests that used to assert the three rendered states.
    They are kept, inverted, so a control reappearing on a trip page is a
    failure rather than a silent regression of the simplification.
    """

    def test_not_offered_to_a_link_holder(self, client: Client) -> None:
        """The share page's one control is Join this trip."""
        trip = _shared_trip()
        client.force_login(UserFactory.create())

        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        assert 'data-testid="trip-save-route-form"' not in html
        assert 'data-testid="trip-save-form"' in html

    def test_not_offered_on_the_trips_own_page(self, client: Client) -> None:
        """Nor to somebody who has already saved the trip."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-save-route"' not in html

    def test_the_share_page_is_token_addressed_throughout(self, client: Client) -> None:
        """A link-holder must never be handed the trip's uuid."""
        trip = _shared_trip()
        client.force_login(UserFactory.create())

        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        assert trip.share_token in html
        assert str(trip.uuid) not in html

    def test_an_anonymous_visitor_gets_no_save_route_link(self, client: Client) -> None:
        """The sign-in path they DO get belongs to Join this trip."""
        trip = _shared_trip()

        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        assert 'data-testid="trip-save-route"' not in html
        assert reverse("accounts:sign_in") in html


@pytest.mark.django_db
class TestSaveRecordedRouteView:
    """SNOW-1568: Save to my routes, the organiser's, on any day."""

    def _url(self, trip: Any) -> str:
        return reverse("trips:save_recorded_route", args=[trip.uuid])

    def test_the_organiser_saves_and_sees_route_saved(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        response = client.post(self._url(trip), **_HTMX)

        assert response.status_code == 200
        assert "Route saved" in response.content.decode()
        assert Route.objects.filter(skied_on_trip=trip).exists()

    def test_no_date_gate(self, client: Client) -> None:
        """A recording dated in the future still saves."""
        trip = TripFactory.create(tour=True, date=datetime.date(2099, 1, 1))
        client.force_login(trip.created_by)

        assert client.post(self._url(trip), **_HTMX).status_code == 200

    def test_the_menu_copy_answers_a_menu_item(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        body = client.post(self._url(trip), {"menu": "1"}, **_HTMX).content.decode()

        assert '<li role="none"' in body
        assert 'data-testid="trip-route-saved"' in body

    def test_the_page_copy_fills_the_status_line(self, client: Client) -> None:
        """SNOW-1570: the page's menu closes on the press, so it says so."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        body = client.post(
            self._url(trip), {"menu": "1", "page": "1"}, **_HTMX
        ).content.decode()

        assert 'data-testid="trip-route-saved"' in body
        assert 'id="trip-page-status" hx-swap-oob="innerHTML"' in body
        assert "Saved to your routes." in body

    def test_the_row_copy_does_not(self, client: Client) -> None:
        """The Trips row's menu has no status line to fill."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        body = client.post(self._url(trip), {"menu": "1"}, **_HTMX).content.decode()

        assert "trip-page-status" not in body

    def test_a_participant_is_refused(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        friend = UserFactory.create()
        join_trip(friend, trip)
        client.force_login(friend)

        assert client.post(self._url(trip), **_HTMX).status_code == 403

    def test_a_stranger_is_not_found(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(UserFactory.create())

        assert client.post(self._url(trip), **_HTMX).status_code == 404

    def test_a_plain_request_is_400(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        assert client.post(self._url(trip)).status_code == 400

    def test_get_is_refused(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        assert client.get(self._url(trip), **_HTMX).status_code == 405

    def test_an_unrecorded_trip_is_400(self, client: Client) -> None:
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        assert client.post(self._url(trip), **_HTMX).status_code == 400

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_at_the_routes_cap_it_is_409(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        RouteFactory.create(user=trip.created_by)
        client.force_login(trip.created_by)

        response = client.post(self._url(trip), **_HTMX)

        assert response.status_code == 409
        assert "limit" in response.content.decode()


@pytest.mark.django_db
class TestAttachRecordingView:
    """SNOW-1568: Add to, the organiser's."""

    def _pair(self) -> tuple[Trip, Trip]:
        user = UserFactory.create()
        plan = TripFactory.create(
            created_by=user, date=datetime.date(2026, 3, 13), name="Mont Fort"
        )
        return plan, TripFactory.create(created_by=user, tour=True)

    def _url(self, trip: Any) -> str:
        return reverse("trips:attach_recording", args=[trip.uuid])

    def test_the_organiser_adds_and_gets_the_targets_card(self, client: Client) -> None:
        plan, source = self._pair()
        client.force_login(plan.created_by)

        response = client.post(self._url(plan), {"source": source.uuid}, **_HTMX)

        assert response.status_code == 200
        body = response.content.decode()
        assert f'data-upload-tour="{plan.uuid}"' in body
        assert "Added to Mont Fort." in body
        assert not Trip.objects.filter(pk=source.pk).exists()

    def test_the_menu_copy_lands_on_the_plan(self, client: Client) -> None:
        """SNOW-1652: "Add to <plan>" from a "…" menu leaves one trip."""
        plan, source = self._pair()
        client.force_login(plan.created_by)

        response = client.post(
            self._url(plan), {"source": source.uuid, "menu": "1"}, **_HTMX
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("trips:detail", args=[plan.uuid])
        assert list(
            Trip.objects.filter(created_by=plan.created_by).values_list("pk", flat=True)
        ) == [plan.pk]
        plan.refresh_from_db()
        assert plan.started_at == source.started_at

    def test_a_recorded_target_is_409(self, client: Client) -> None:
        _plan, source = self._pair()
        recorded = TripFactory.create(created_by=source.created_by, tour=True)
        client.force_login(source.created_by)

        response = client.post(self._url(recorded), {"source": source.uuid}, **_HTMX)

        assert response.status_code == 409

    def test_a_second_add_to_for_the_same_upload_is_refused(
        self, client: Client
    ) -> None:
        """The upload's trip is gone once added, so a second tap finds nothing."""
        plan, source = self._pair()
        second = TripFactory.create(
            created_by=source.created_by, date=datetime.date(2026, 3, 13)
        )
        client.force_login(source.created_by)
        client.post(self._url(plan), {"source": source.uuid}, **_HTMX)

        response = client.post(self._url(second), {"source": source.uuid}, **_HTMX)

        assert response.status_code == 404
        second.refresh_from_db()
        assert second.started_at is None

    def test_another_days_trip_is_409(self, client: Client) -> None:
        """A hand-made POST cannot put the recording on a different day."""
        _plan, source = self._pair()
        other_day = TripFactory.create(
            created_by=source.created_by, date=datetime.date(2026, 3, 14)
        )
        client.force_login(source.created_by)

        response = client.post(self._url(other_day), {"source": source.uuid}, **_HTMX)

        assert response.status_code == 409
        other_day.refresh_from_db()
        assert other_day.started_at is None
        assert Trip.objects.filter(pk=source.pk).exists()

    def test_a_participant_is_refused(self, client: Client) -> None:
        plan, source = self._pair()
        friend = UserFactory.create()
        join_trip(friend, plan)
        client.force_login(friend)

        response = client.post(self._url(plan), {"source": source.uuid}, **_HTMX)

        assert response.status_code == 403

    def test_someone_elses_source_is_not_found(self, client: Client) -> None:
        plan, _source = self._pair()
        other = TripFactory.create(tour=True)
        client.force_login(plan.created_by)

        response = client.post(self._url(plan), {"source": other.uuid}, **_HTMX)

        assert response.status_code == 404

    def test_no_recording_named_is_400(self, client: Client) -> None:
        plan, _source = self._pair()
        client.force_login(plan.created_by)

        assert client.post(self._url(plan), **_HTMX).status_code == 400

    def test_a_pending_post_names_no_recording(self, client: Client) -> None:
        """SNOW-1737: Add to from the session's upload is gone; 400."""
        plan, _source = self._pair()
        client.force_login(plan.created_by)

        response = client.post(self._url(plan), {"pending": "1"}, **_HTMX)

        assert response.status_code == 400

    def test_a_plain_request_is_400(self, client: Client) -> None:
        plan, source = self._pair()
        client.force_login(plan.created_by)

        assert client.post(self._url(plan), {"source": source.uuid}).status_code == 400

    def test_get_is_refused(self, client: Client) -> None:
        plan, _source = self._pair()
        client.force_login(plan.created_by)

        assert client.get(self._url(plan), **_HTMX).status_code == 405


@pytest.mark.django_db
class TestSaveRecordedRouteOnTheTripPage:
    """SNOW-1570: the trip page's "…" menu, under SNOW-1568's own gate."""

    def _html(self, client: Client, trip: Trip, viewer: Any = None) -> str:
        """Render the trip's page for ``viewer``, its organiser by default."""
        client.force_login(viewer or trip.created_by)
        return client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

    def test_offered_to_the_organiser_of_a_recorded_trip(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)

        html = self._html(client, trip)

        assert 'data-testid="trip-save-to-routes"' in html
        assert '<input type="hidden" name="page" value="1">' in html

    def test_not_offered_on_a_plan(self, client: Client) -> None:
        html = self._html(client, TripFactory.create())

        assert 'data-testid="trip-save-to-routes"' not in html

    def test_not_offered_to_a_participant(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        friend = UserFactory.create()
        join_trip(friend, trip)

        html = self._html(client, trip, friend)

        assert 'data-testid="trip-save-to-routes"' not in html

    def test_route_saved_once_it_is_a_route(self, client: Client) -> None:
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)
        client.post(reverse("trips:save_recorded_route", args=[trip.uuid]), **_HTMX)

        html = self._html(client, trip)

        assert 'data-testid="trip-route-saved"' in html
        assert 'data-testid="trip-save-to-routes"' not in html
