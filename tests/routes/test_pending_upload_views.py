"""
tests/routes/test_pending_upload_views.py — the routes endpoints' handling of
a route carried over from the GPX Explorer (SNOW-1542).

routes_geojson:
  the pending upload is a feature with ``token``, ``pending`` and ``upload``
    and no ``uuid``, drawn flat — none of ``slope``, ``legs``,
    ``fall_line``, ``lift_ranges``, ``terrain`` or ``lifts_pending``;
  an anonymous session holding one gets the layer, holding none a 403;
  after the claim the same route comes through the owned path: a ``uuid``
    and no ``pending``.

route_list:
  the pending row is listed, keyed ``route-upload-pending``, with a Save
    posting to routes:upload_claim, and renders before every owned route
    and before a pending share;
  a signed-out visitor's row links to sign-in with ``next`` back to
    ``/map/?route_upload=1``;
  the entry survives ``login()``, so the row is still there with its Save.

route_upload_claim:
  200 with the new owned row, one Route written, the entry dropped (an
    untimed track);
  SNOW-1562, a track with times: one tour and no Route, answered with
    _tour_uploaded.html, the entry dropped; at the trips cap 409 with
    _trip_limit.html, nothing written and the entry kept, though the
    routes cap is full; the pending row's Save and the map feature say it
    will be a tour;
  403 signed out, 400 without HTMX, 405 on GET, 404 with nothing pending,
    409 with _route_limit.html at the cap (the entry kept), 429 when
    rate-limited.

The entry is seated with ``stash_pending_upload`` on the client's own
session — the explorer's hand-off that writes it in production is covered
in tests/explorer/test_views.py.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client

from apps.routes.models import Route
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    pending_upload,
    stash_pending_upload,
)
from apps.trips.models import Trip
from tests.factories import RouteFactory, RouteShareFactory, TripFactory, UserFactory

FIXTURES = Path(__file__).parent / "fixtures"
HTMX_HEADERS: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
GEOJSON_URL = "/routes/routes.geojson"
LIST_URL = "/routes/partials/list/"
CLAIM_URL = "/routes/partials/upload/claim/"

# Every key a saved route's terrain record can put on its feature, which an
# unsaved upload must not carry (the user scope: a plain line until saved).
_TERRAIN_KEYS = ("slope", "legs", "fall_line", "lift_ranges", "terrain")


def _stash(client: Client, fixture: str = "single_track.gpx") -> None:
    """Seat a pending upload in the test client's session.

    Untimed by default: since SNOW-1562 a track with times is saved as a
    tour, which ``TestRouteUploadClaimTour`` covers.
    """
    session = client.session
    stash_pending_upload(
        session, parse_gpx((FIXTURES / fixture).read_bytes()), "ride.gpx"
    )
    session.save()


def _upload_features(response: Any) -> list[dict[str, Any]]:
    """Return the pending-upload features in a routes.geojson response."""
    return [f for f in response.json()["features"] if f["properties"].get("upload")]


@pytest.mark.django_db
class TestRoutesGeojson:
    """The map layer draws the pending upload, flat and uuid-free."""

    def test_the_feature_is_pending_and_keyed_on_the_fixed_token(
        self, client: Client
    ) -> None:
        """token, pending and upload; never a uuid."""
        _stash(client)

        response = client.get(GEOJSON_URL)

        assert response.status_code == 200
        (feature,) = _upload_features(response)
        props = feature["properties"]
        assert props["token"] == "upload"
        assert props["pending"] is True
        assert props["upload"] is True
        assert "uuid" not in props
        assert props["bounds"]
        assert feature["geometry"]["type"] == "LineString"

    def test_the_feature_carries_no_terrain(self, client: Client) -> None:
        """Drawn flat: no slope, legs, fall line or lift keys."""
        _stash(client)

        props = _upload_features(client.get(GEOJSON_URL))[0]["properties"]

        for key in (*_TERRAIN_KEYS, "lifts_pending"):
            assert key not in props
        for key in _TERRAIN_KEYS:
            assert key not in props.get("slope", {})

    def test_an_anonymous_session_without_one_gets_403(self, client: Client) -> None:
        """The widening is for a session holding an upload, nobody else."""
        assert client.get(GEOJSON_URL).status_code == 403

    def test_a_signed_in_owner_gets_both(self, client: Client) -> None:
        """Their own routes, and the upload beside them."""
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)
        _stash(client)

        features = client.get(GEOJSON_URL).json()["features"]

        assert len(features) == 2
        assert sum(1 for f in features if f["properties"].get("upload")) == 1

    def test_after_the_claim_it_is_an_owned_route(self, client: Client) -> None:
        """The saved route arrives with its uuid and no pending marks."""
        user = UserFactory.create()
        client.force_login(user)
        _stash(client)
        assert client.post(CLAIM_URL, **HTMX_HEADERS).status_code == 200

        features = client.get(GEOJSON_URL).json()["features"]

        (feature,) = features
        route = Route.objects.for_user(user).get()
        assert feature["properties"]["uuid"] == str(route.uuid)
        assert "pending" not in feature["properties"]
        assert "upload" not in feature["properties"]
        assert "token" not in feature["properties"]


@pytest.mark.django_db
class TestRouteList:
    """The panel lists the pending upload first, with its Save."""

    def test_an_anonymous_session_with_one_gets_the_row(self, client: Client) -> None:
        """The row, keyed on its fixed id, offering sign-in rather than Save."""
        _stash(client)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        body = response.content.decode()
        assert 'id="route-upload-pending"' in body
        assert "Sign in to save this route" in body
        assert "next=%2Fmap%2F%3Froute_upload%3D1" in body
        assert 'hx-post="/routes/partials/upload/claim/"' not in body

    def test_a_signed_in_visitor_gets_save(self, client: Client) -> None:
        """A Save form posting to the claim, targeting its own row."""
        client.force_login(UserFactory.create())
        _stash(client)

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'hx-post="/routes/partials/upload/claim/"' in body
        assert 'hx-target="#route-upload-pending"' in body
        assert "Save route" in body
        assert "Sign in to save this route" not in body

    def test_the_row_is_not_renameable(self, client: Client) -> None:
        """No uuid, no rename, no menu — there is no row yet."""
        client.force_login(UserFactory.create())
        _stash(client)

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()
        row = body.split('id="route-upload-pending"', 1)[1].split("</li>", 1)[0]

        assert "data-overflow-menu" not in row
        assert "data-row-renameable" not in row

    def test_it_renders_before_every_owned_route_and_share(
        self, client: Client
    ) -> None:
        """At the top of the panel: above the owned rows and a pending share."""
        user = UserFactory.create()
        owned = RouteFactory.create(user=user, name="Owned route")
        share = RouteShareFactory.create(route=RouteFactory.create(name="Sent"))
        client.force_login(user)
        client.get(f"/routes/s/{share.token}/")
        _stash(client)

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        upload_at = body.index('id="route-upload-pending"')
        assert upload_at < body.index(f'id="route-share-{share.token}"')
        assert upload_at < body.index(f'id="route-{owned.uuid}"')

    def test_the_entry_survives_login(self, client: Client) -> None:
        """Stashed signed out, still there with its Save once signed in."""
        _stash(client)
        client.force_login(UserFactory.create())

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert PENDING_UPLOAD_SESSION_KEY in client.session
        assert 'id="route-upload-pending"' in body
        assert 'hx-post="/routes/partials/upload/claim/"' in body

    def test_the_empty_clause_is_silenced(self, client: Client) -> None:
        """A list holding only the upload is not an empty list."""
        client.force_login(UserFactory.create())
        _stash(client)

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="route-list-empty"' not in body


@pytest.mark.django_db
class TestRouteUploadClaim:
    """Saving the pending upload."""

    def test_saves_the_route_and_returns_its_row(self, client: Client) -> None:
        """200, one Route, the owned row, and the entry dropped."""
        user = UserFactory.create()
        client.force_login(user)
        _stash(client)

        response = client.post(CLAIM_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        route = Route.objects.for_user(user).get()
        assert route.source_filename == "ride.gpx"
        assert f'id="route-{route.uuid}"' in response.content.decode()
        assert pending_upload(client.session) is None

    def test_anonymous_gets_403(self, client: Client) -> None:
        """A Save needs an account to save onto."""
        _stash(client)
        assert client.post(CLAIM_URL, **HTMX_HEADERS).status_code == 403
        assert not Route.objects.exists()

    def test_a_plain_request_gets_400(self, client: Client) -> None:
        """require_htmx (Invariant 4)."""
        client.force_login(UserFactory.create())
        _stash(client)
        assert client.post(CLAIM_URL).status_code == 400

    def test_get_is_not_allowed(self, client: Client) -> None:
        """Saving writes a row, so it is a POST."""
        client.force_login(UserFactory.create())
        assert client.get(CLAIM_URL, **HTMX_HEADERS).status_code == 405

    def test_nothing_pending_gets_404(self, client: Client) -> None:
        """No entry (expired, already saved, never there), no row."""
        user = UserFactory.create()
        client.force_login(user)

        assert client.post(CLAIM_URL, **HTMX_HEADERS).status_code == 404
        assert not Route.objects.for_user(user).exists()

    def test_at_the_cap_it_answers_409_with_the_limit_message(
        self, client: Client, settings: Any
    ) -> None:
        """The usual route-limit message, and the route stays pending."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)
        _stash(client)

        response = client.post(CLAIM_URL, **HTMX_HEADERS)

        assert response.status_code == 409
        assert "saved-route limit" in response.content.decode()
        assert Route.objects.for_user(user).count() == 1
        assert pending_upload(client.session) is not None

    def test_the_rate_limited_branch_returns_429(self, client: Client) -> None:
        """django-ratelimit sets request.limited; the view answers 429."""
        client.force_login(UserFactory.create())
        _stash(client)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = client.post(CLAIM_URL, **HTMX_HEADERS)
        assert response.status_code == 429
        assert not Route.objects.exists()


@pytest.mark.django_db
class TestRouteUploadClaimTour:
    """Saving a carried-over track with times makes a tour (SNOW-1562)."""

    @pytest.fixture(autouse=True)
    def _no_walk(self) -> Any:
        """Keep the tour's terrain walk from calling out."""
        with patch("apps.trips.services.slope._worker_sample_trip_slopes") as walk:
            yield walk

    def test_a_timed_track_is_saved_as_a_tour(self, client: Client) -> None:
        """One tour, no Route, the tour's answer, and the entry dropped."""
        user = UserFactory.create()
        client.force_login(user)
        _stash(client, "timed_track.gpx")

        response = client.post(CLAIM_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        tour = Trip.objects.happened().get(created_by=user)
        assert not Route.objects.for_user(user).exists()
        assert f'data-upload-tour="{tour.uuid}"' in response.content.decode()
        assert tour.started_at is not None
        assert pending_upload(client.session) is None

    def test_the_routes_cap_does_not_hold_a_tour(
        self, client: Client, settings: Any
    ) -> None:
        """A full routes allowance is not asked."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)
        _stash(client, "timed_track.gpx")

        assert client.post(CLAIM_URL, **HTMX_HEADERS).status_code == 200
        assert Trip.objects.happened().filter(created_by=user).count() == 1

    def test_at_the_trips_cap_nothing_is_written_and_the_entry_stays(
        self, client: Client, settings: Any
    ) -> None:
        """409 with the trip-limit message; no tour, no Route."""
        settings.TRIPS_MAX_PER_USER = 1
        user = UserFactory.create()
        TripFactory.create(created_by=user, route=None)
        client.force_login(user)
        _stash(client, "timed_track.gpx")

        response = client.post(CLAIM_URL, **HTMX_HEADERS)

        assert response.status_code == 409
        assert 'data-testid="trip-limit"' in response.content.decode()
        assert Trip.objects.filter(created_by=user).count() == 1
        assert not Route.objects.for_user(user).exists()
        assert pending_upload(client.session) is not None

    def test_the_row_and_the_feature_say_it_will_be_a_tour(
        self, client: Client
    ) -> None:
        """The pending row's Save reads "Save trip"; the feature is marked."""
        client.force_login(UserFactory.create())
        _stash(client, "timed_track.gpx")

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()
        (feature,) = _upload_features(client.get(GEOJSON_URL))

        assert "Save trip" in body
        assert feature["properties"]["saves_as_tour"] is True

    def test_an_untimed_track_keeps_save_route(self, client: Client) -> None:
        """No times, no tour: the Save and the feature are as they were."""
        client.force_login(UserFactory.create())
        _stash(client)

        body = client.get(LIST_URL, **HTMX_HEADERS).content.decode()
        (feature,) = _upload_features(client.get(GEOJSON_URL))

        assert "Save route" in body
        assert "saves_as_tour" not in feature["properties"]
