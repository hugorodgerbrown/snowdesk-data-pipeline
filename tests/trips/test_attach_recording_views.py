"""
tests/trips/test_attach_recording_views.py — Add to, and no Save to my routes.

trips:attach_recording (SNOW-1568):
  organiser only (403 for a participant, 404 for a stranger), 400 for a
    plain request, GET refused; Add to answers the target's result card,
    409 for a recorded target or another day's trip, 400 with no recording
    named (``pending=1`` included, SNOW-1737), and from a "…" menu
    (SNOW-1652) an HX-Redirect to the plan.

SNOW-1738 retired Save to my routes and the older Save route (SNOW-824):
  every line is already in Routes, so a copy only made a duplicate. No Save
    control renders on the upload's result card, the trip page's "…" menu
    or the Trips row's "…" menu, and neither "Route saved";
  the three old endpoints (``save-recorded-route/``, ``save-route/`` and
    the share link's ``s/<token>/save-route/``) are 404 and write nothing;
  a route saved before keeps its "Skied" link and is not offered again.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.test import Client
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

# What SNOW-1738 took away, on every surface that offered it.
_SAVE_MARKS = (
    "Save to my routes",
    "Route saved",
    'data-testid="trip-save-to-routes"',
    'data-testid="trip-route-saved"',
    "data-trip-save-to-routes",
    "save-recorded-route",
)


def _assert_no_save(html: str) -> None:
    """Assert ``html`` offers no Save to my routes in either state."""
    for mark in _SAVE_MARKS:
        assert mark not in html, mark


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
class TestNoSaveToMyRoutes:
    """SNOW-1738: no surface offers Save to my routes, or says Route saved."""

    def test_not_on_the_upload_result_card(self, client: Client) -> None:
        """The card Add to answers is the upload's: Open trip, no Save."""
        user = UserFactory.create()
        plan = TripFactory.create(created_by=user, date=datetime.date(2026, 3, 13))
        source = TripFactory.create(created_by=user, tour=True)
        client.force_login(user)

        response = client.post(
            reverse("trips:attach_recording", args=[plan.uuid]),
            {"source": source.uuid},
            **_HTMX,
        )

        body = response.content.decode()
        assert "Open trip" in body
        _assert_no_save(body)

    def test_not_in_the_trip_pages_menu(self, client: Client) -> None:
        """The organiser of a recorded trip gets neither state."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert 'data-testid="trip-plan-again"' in html
        _assert_no_save(html)

    def test_not_in_the_trip_pages_menu_once_a_route_was_saved(
        self, client: Client
    ) -> None:
        """A copy saved before the retirement turns no item to Route saved."""
        route = RouteFactory.create(skied=True)
        trip = route.skied_on_trip
        assert trip is not None
        client.force_login(route.user)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        _assert_no_save(html)

    def test_not_in_the_trips_row_menu(self, client: Client) -> None:
        """Saved > Trips: a recorded trip and one with an older copy alike."""
        user = UserFactory.create()
        TripFactory.create(created_by=user, tour=True)
        RouteFactory.create(skied=True, user=user)
        client.force_login(user)

        html = client.get(reverse("trips:panel_list"), **_HTMX).content.decode()

        assert "Edit trip notes" in html
        _assert_no_save(html)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheOldSaveEndpointsAreGone:
    """SNOW-1738: the three Save URLs no longer resolve, so they 404."""

    @pytest.mark.parametrize(
        "path",
        [
            "/trips/partials/{uuid}/save-recorded-route/",
            "/trips/partials/{uuid}/save-route/",
            "/trips/partials/s/{token}/save-route/",
        ],
    )
    def test_a_post_is_404_and_writes_nothing(self, client: Client, path: str) -> None:
        """The organiser's own recorded trip, with a live link: still 404."""
        trip = TripFactory.create(tour=True)
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        client.force_login(trip.created_by)

        response = client.post(
            path.format(uuid=trip.uuid, token=trip.share_token), **_HTMX
        )

        assert response.status_code == 404
        assert not Route.objects.for_user(trip.created_by).exists()
