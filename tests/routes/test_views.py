"""
tests/routes/test_views.py — Tests for apps.routes.views.

Covers:
  route_create — anonymous → 403; non-HTMX → 400; no file → 400;
                 a valid .gpx → 200 and a stored Route;
                 over ROUTE_UPLOAD_MAX_BYTES → 413 (and never parsed);
                 a non-GPX body → 400; a waypoint-only .gpx → 400;
                 at ROUTES_MAX_PER_USER → 409 with the limit partial;
                 rate-limited → 429; SNOW-1562: a file with times is a
                 tour and no Route, never counted against the routes cap;
                 SNOW-1737: with 25 trips already, it still makes a trip
                 whose card offers Add to, and nothing waits in the
                 session.
  route_rename — owner renames; another user's uuid → 404 (no existence
                 oracle); an unknown uuid → 404; name over max_length →
                 400; anonymous → 403; non-HTMX → 400.
  route_delete — owner deletes; another user's uuid → 404 and the row
                 survives; anonymous → 403; non-HTMX → 400.
  route_list   — SNOW-686: the owner's own routes only; the empty state;
                 anonymous → 403; non-HTMX → 400; POST → 405; one row
                 shape since SNOW-803 (the map sheet's), whose name is a
                 button carrying the route's bbox.
  routes_geojson — SNOW-687: anonymous → 403 JSON; served without an
                 HX-Request header (a fetch(), not a swap); private/no-store;
                 LineString geometry carrying ``points`` verbatim in
                 [lon, lat, ele] order; every property the popup and the
                 fit-to-bounds read; a null ``ascent_m`` surviving as null
                 (and a zero staying a zero); owner scoping; freshness
                 headers WITHOUT X-Data-Unsafe-After; and a query count that
                 does not grow with the number of routes.
  SNOW-764's widening of the last two — route_list and routes_geojson
                 answering for an anonymous session that holds a pending
                 share; the pending rows sorting above the owned ones; a
                 pending FEATURE carrying token + pending and NO uuid; and
                 the headers unchanged.

Scoped to the Django test client throughout — per AGENTS.md's layer rules
there is nothing browser-shaped in this ticket, and a 404 needs no browser.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import uuid4

import pytest
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from waffle.testutils import override_flag

from apps.core.freshness import DEFAULT_MAX_AGE_SECONDS
from apps.routes.models import Route
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.edits import edit_route
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    stash_pending_upload,
)
from apps.trips.models import Trip
from tests.factories import (
    DRIFTING_TRACK,
    AccountFactory,
    RouteFactory,
    RouteShareFactory,
    SkiTourFactory,
    TripFactory,
    UserFactory,
    drifting_track_record,
)
from tests.suunto.factories import SuuntoConnectionFactory
from track.leg_wire import wire_legs
from track.terrain_detail import terrain_detail
from track.terrain_heights import climb_totals, terrain_points

FIXTURES = Path(__file__).parent / "fixtures"

CREATE_URL = "/routes/partials/create/"

HTMX_HEADERS: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}


def _fixture(name: str) -> bytes:
    """Return the raw bytes of a GPX fixture."""
    return (FIXTURES / name).read_bytes()


def _upload(name: str = "single_track.gpx") -> SimpleUploadedFile:
    """Build a multipart upload from a GPX fixture."""
    return SimpleUploadedFile(name, _fixture(name), content_type="application/gpx+xml")


def _rename_url(uuid: object) -> str:
    """Build the rename URL for a route's uuid."""
    return f"/routes/partials/{uuid}/rename/"


def _delete_url(uuid: object) -> str:
    """Build the delete URL for a route's uuid."""
    return f"/routes/partials/{uuid}/delete/"


LIST_URL = "/routes/partials/list/"

# SNOW-803: one shape — the map sheet's. Kept as a name so the tests that
# read as "the sheet's list" still do.
MAP_LIST_URL = LIST_URL

# SNOW-687: the map layer's data endpoint. Outside the ``partials/`` prefix
# on purpose — it is a plain-JSON fetch target, not an HTMX fragment.
GEOJSON_URL = "/routes/routes.geojson"


# ---------------------------------------------------------------------------
# route_create — POST /routes/partials/create/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRouteCreateGates:
    """Auth and HTMX gates."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous POST returns 403."""
        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400 (invariant 4)."""
        client.force_login(UserFactory.create())
        response = client.post(CREATE_URL, {"file": _upload()})
        assert response.status_code == 400

    def test_get_is_not_allowed(self, client: Client) -> None:
        """The endpoint is POST-only."""
        client.force_login(UserFactory.create())
        response = client.get(CREATE_URL, **HTMX_HEADERS)
        assert response.status_code == 405


@pytest.mark.django_db
class TestRouteCreateSuccess:
    """A valid .gpx creates a row and returns the route-row partial."""

    def test_valid_upload_creates_a_route(self, client: Client) -> None:
        """200, one row, derived figures stored."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 200
        route = Route.objects.get(user=user)
        assert route.name == "Col de Balme"
        assert route.point_count == 4
        assert route.ascent_m == pytest.approx(300.0)

    def test_a_multi_track_upload_says_it_took_the_first(self, client: Client) -> None:
        """SNOW-996: a two-track file's row says which one it imported."""
        client.force_login(UserFactory.create())

        response = client.post(
            CREATE_URL, {"file": _upload("multi_track.gpx")}, **HTMX_HEADERS
        )

        body = response.content.decode()
        assert "Imported the first of 2 tracks" in body
        # The line is part of the row's one list item, not a sibling of it.
        notice = body.index("ugc-row-notice")
        assert body.index('id="route-') < notice < body.rindex("</li>")
        assert body.rstrip().endswith("</li>")

    def test_a_skipped_empty_track_is_named_by_position(self, client: Client) -> None:
        """An empty first track: the second is imported and called 2 of 2."""
        client.force_login(UserFactory.create())
        raw = _fixture("multi_track.gpx").replace(
            b'<trkpt lat="46.0000" lon="7.0000"><ele>1000.0</ele></trkpt>\n'
            b'      <trkpt lat="46.0100" lon="7.0000"><ele>1100.0</ele></trkpt>',
            b"",
        )
        upload = SimpleUploadedFile("two.gpx", raw, content_type="application/gpx+xml")

        response = client.post(CREATE_URL, {"file": upload}, **HTMX_HEADERS)

        assert response.status_code == 200
        assert "Imported track 2 of 2" in response.content.decode()

    def test_a_single_track_upload_says_nothing_about_tracks(
        self, client: Client
    ) -> None:
        """One track, no line."""
        client.force_login(UserFactory.create())
        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)
        assert "ugc-row-notice" not in response.content.decode()

    def test_the_list_never_shows_the_import_line(self, client: Client) -> None:
        """Nothing is stored, so reopening the panel drops the line."""
        client.force_login(UserFactory.create())
        client.post(CREATE_URL, {"file": _upload("multi_track.gpx")}, **HTMX_HEADERS)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "Imported" not in body

    def test_a_failed_sampling_enqueue_still_answers_the_upload(
        self, client: Client
    ) -> None:
        """SNOW-1228: an enqueue failure after the commit is not the user's 500.

        The route is stored; the upload answers with its row, exactly one
        route exists, and its ``slope_samples`` stays null for the daily
        reconcile job.
        """
        user = UserFactory.create()
        client.force_login(user)

        with patch(
            "apps.routes.services.slope_segments._worker_sample_route_slopes"
        ) as worker:
            worker.enqueue.side_effect = RuntimeError("queue unavailable")
            response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 200
        route = Route.objects.get(user=user)
        assert route.slope_samples is None
        assert f'id="route-{route.uuid}"' in response.content.decode()

    def test_source_filename_is_recorded(self, client: Client) -> None:
        """The upload's name is kept as a label."""
        user = UserFactory.create()
        client.force_login(user)

        client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert Route.objects.get(user=user).source_filename == "single_track.gpx"

    def test_response_renders_the_route_row_partial(self, client: Client) -> None:
        """The fragment carries the row element HTMX will swap in."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        route = Route.objects.get(user=user)
        assert f'id="route-{route.uuid}"' in response.content.decode()

    def test_an_elevation_free_file_stores_a_null_ascent(self, client: Client) -> None:
        """Null, not zero, all the way through the view."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            CREATE_URL, {"file": _upload("no_elevation.gpx")}, **HTMX_HEADERS
        )

        assert response.status_code == 200
        assert Route.objects.get(user=user).ascent_m is None


@pytest.mark.django_db
class TestRouteCreateValidation:
    """Missing, oversized and unreadable uploads."""

    def test_no_file_returns_400(self, client: Client) -> None:
        """A POST with no file part is a 400."""
        client.force_login(UserFactory.create())
        response = client.post(CREATE_URL, {}, **HTMX_HEADERS)
        assert response.status_code == 400

    def test_oversized_upload_returns_413(self, client: Client, settings: Any) -> None:
        """Over ROUTE_UPLOAD_MAX_BYTES is 413, and nothing is stored."""
        settings.ROUTE_UPLOAD_MAX_BYTES = 10
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 413
        assert not Route.objects.for_user(user).exists()

    def test_oversized_upload_is_never_parsed(
        self, client: Client, settings: Any
    ) -> None:
        """The size gate runs before the XML parser sees the bytes."""
        settings.ROUTE_UPLOAD_MAX_BYTES = 10
        client.force_login(UserFactory.create())

        with patch("apps.routes.services.routes.parse_gpx") as mock_parse:
            client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        mock_parse.assert_not_called()

    def test_an_upload_at_the_limit_is_accepted(
        self, client: Client, settings: Any
    ) -> None:
        """The bound is inclusive — exactly at the limit is fine."""
        raw = _fixture("single_track.gpx")
        settings.ROUTE_UPLOAD_MAX_BYTES = len(raw)
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 200
        assert Route.objects.for_user(user).count() == 1

    def test_non_gpx_body_returns_400(self, client: Client) -> None:
        """Bytes that are not GPX are a handled 400, not a 500."""
        user = UserFactory.create()
        client.force_login(user)
        upload = SimpleUploadedFile(
            "notes.gpx", b"this is not xml at all", content_type="application/gpx+xml"
        )

        response = client.post(CREATE_URL, {"file": upload}, **HTMX_HEADERS)

        assert response.status_code == 400
        assert not Route.objects.for_user(user).exists()

    def test_waypoint_only_gpx_returns_400(self, client: Client) -> None:
        """Well-formed GPX with no route in it is still a 400."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            CREATE_URL, {"file": _upload("waypoints_only.gpx")}, **HTMX_HEADERS
        )

        assert response.status_code == 400
        assert not Route.objects.for_user(user).exists()

    def test_a_parse_failure_does_not_echo_the_parser_message(
        self, client: Client
    ) -> None:
        """CodeQL py/stack-trace-exposure: exception detail stays in the log.

        expat's message names the line and column it choked on. That is
        parser internals, not something the uploader can act on, so the
        response is a fixed string.
        """
        client.force_login(UserFactory.create())

        response = client.post(
            CREATE_URL, {"file": _upload("malformed.gpx")}, **HTMX_HEADERS
        )

        body = response.content.decode()
        assert response.status_code == 400
        assert "mismatched tag" not in body
        assert "column" not in body

    def test_a_rejected_entity_payload_is_not_reflected_back(
        self, client: Client
    ) -> None:
        """The rejected payload's own system_id must not come back out.

        defusedxml names the entity and its system_id in the exception it
        raises — echoing that would reflect the attacker's input verbatim.
        """
        client.force_login(UserFactory.create())

        response = client.post(CREATE_URL, {"file": _upload("xxe.gpx")}, **HTMX_HEADERS)

        body = response.content.decode()
        assert response.status_code == 400
        assert "system_id" not in body
        assert "/etc/passwd" not in body

    def test_xxe_upload_returns_400(self, client: Client) -> None:
        """A hostile payload is a 400 from the parser, not a file read."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload("xxe.gpx")}, **HTMX_HEADERS)

        assert response.status_code == 400
        assert "root:" not in response.content.decode()
        assert not Route.objects.for_user(user).exists()


@pytest.mark.django_db
class TestRouteCreateCap:
    """Reaching the per-user cap renders the limit partial at 409."""

    def test_cap_reached_returns_409_with_limit_partial(
        self, client: Client, settings: Any
    ) -> None:
        """409, not 429 or 200 — a cap is a permanent failure until a delete.

        Mirrors ``favourite_create``'s contract so a client mutation queue
        classifies the doomed upload the same way (SNOW-479).
        """
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 409
        assert Route.objects.for_user(user).count() == 1
        assert "limit" in response.content.decode().lower()


@pytest.mark.django_db
class TestRouteCreateTour:
    """SNOW-1562: a GPX with times becomes a tour under Trips, not a route."""

    def test_an_untimed_file_is_a_route(self, client: Client) -> None:
        """No times, no tour: the route it always was."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        assert response.status_code == 200
        assert Route.objects.for_user(user).count() == 1
        assert not Trip.objects.filter(created_by=user).exists()
        assert "data-upload-tour" not in response.content.decode()

    def test_a_timed_file_is_a_tour_and_no_route(self, client: Client) -> None:
        """The answer is the tour's row, its bbox and its line on it."""
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            CREATE_URL, {"file": _upload("timed_track.gpx")}, **HTMX_HEADERS
        )

        assert response.status_code == 200
        tour = Trip.objects.get(created_by=user)
        assert tour.has_happened
        assert not Route.objects.for_user(user).exists()
        body = response.content.decode()
        assert f'data-upload-tour="{tour.uuid}"' in body
        assert f'data-upload-date="{tour.date:%Y-%m-%d}"' in body
        assert "data-row-focus" in body
        assert "it is a trip on the day you skied" in body

    def test_the_result_offers_open_trip_and_no_save(self, client: Client) -> None:
        """SNOW-1568: the card's actions, and the trip named by place.

        SNOW-1738: no Save to my routes, since the line is already in Routes.
        """
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(
            CREATE_URL, {"file": _upload("timed_track.gpx")}, **HTMX_HEADERS
        )

        tour = Trip.objects.get(created_by=user)
        body = response.content.decode()
        assert "data-tour-actions" in body
        assert f"?trip={tour.uuid}" in body
        assert "Open trip" in body
        assert "save-recorded-route" not in body
        assert "Save to my routes" not in body
        assert "Route saved" not in body
        assert "suuntoapp" not in tour.name
        assert "Add to" not in body
        # SNOW-1741: one edit, Edit recording, opening the trip's panel.
        assert "Edit recording" in body
        assert "Edit route" not in body
        assert "Choose runs" not in body
        assert f"?trip={tour.uuid}&amp;tool=edit" in body
        assert f'data-open-tool="edit" data-open-trip="{tour.uuid}"' in body

    def test_add_to_lists_only_same_day_unrecorded_organised_trips(
        self, client: Client
    ) -> None:
        """SNOW-1568: one button per candidate, nothing attached yet."""
        user = UserFactory.create()
        client.force_login(user)
        day = date(2026, 3, 13)
        plan = TripFactory.create(created_by=user, date=day, name="Mont Fort")
        TripFactory.create(created_by=user, date=day, tour=True, name="Recorded")
        TripFactory.create(created_by=user, date=date(2026, 3, 14), name="Next day")
        TripFactory.create(date=day, name="Someone else's")

        response = client.post(
            CREATE_URL, {"file": _upload("timed_track.gpx")}, **HTMX_HEADERS
        )

        body = response.content.decode()
        assert reverse("trips:attach_recording", args=[plan.uuid]) in body
        assert "Add to Mont Fort · Fri 13 Mar" in body
        assert body.count('data-tour-action="add-to"') == 1
        plan.refresh_from_db()
        assert plan.started_at is None
        assert Trip.objects.filter(created_by=user).count() == 4

    def test_with_25_trips_it_still_makes_a_trip_and_offers_add_to(
        self, client: Client
    ) -> None:
        """SNOW-1737: no trips cap; the card offers Add to the same-day plan."""
        user = UserFactory.create()
        client.force_login(user)
        plan = TripFactory.create(
            created_by=user, date=date(2026, 3, 13), name="Mont Fort"
        )
        TripFactory.create_batch(24, created_by=user, date=date(2026, 3, 20))

        response = client.post(
            CREATE_URL, {"file": _upload("timed_track.gpx")}, **HTMX_HEADERS
        )

        assert response.status_code == 200
        assert Trip.objects.filter(created_by=user).count() == 26
        tour = Trip.objects.filter(created_by=user).exclude(pk=plan.pk).latest("pk")
        body = response.content.decode()
        assert f'data-upload-tour="{tour.uuid}"' in body
        assert reverse("trips:attach_recording", args=[plan.uuid]) in body
        assert f'name="source" value="{tour.uuid}"' in body
        assert 'name="pending"' not in body
        assert PENDING_UPLOAD_SESSION_KEY not in client.session

    def test_the_routes_cap_is_never_consulted(
        self, client: Client, settings: Any
    ) -> None:
        """An owner at the routes cap still gets a tour."""
        settings.ROUTES_MAX_PER_USER = 1
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        response = client.post(
            CREATE_URL, {"file": _upload("timed_track.gpx")}, **HTMX_HEADERS
        )

        assert response.status_code == 200
        assert Trip.objects.filter(created_by=user).count() == 1


@pytest.mark.django_db
class TestRouteCreateRateLimit:
    """Rate limit returns 429 when exceeded."""

    def test_rate_limited_branch_returns_429(self) -> None:
        """When request.limited is True, the view returns 429.

        Mirrors ``tests/favourites/test_views.py::TestFavouriteCreateRateLimit``
        — django-ratelimit ORs a pre-set ``request.limited=True`` with its
        own (unmet) check, so pre-setting it short-circuits into the 429
        branch.
        """
        user = UserFactory.create()

        from django.contrib.sessions.backends.db import SessionStore  # noqa: PLC0415
        from django.http import HttpResponse as _HR  # noqa: PLC0415
        from django.test import RequestFactory  # noqa: PLC0415
        from django_htmx.middleware import HtmxMiddleware  # noqa: PLC0415

        rf = RequestFactory()
        request = rf.post(CREATE_URL, {"file": _upload()}, HTTP_HX_REQUEST="true")
        request.limited = True  # type: ignore[attr-defined]
        request.user = user
        request.session = SessionStore()

        HtmxMiddleware(lambda r: _HR())(request)

        from apps.routes.views import route_create  # noqa: PLC0415

        assert route_create(request).status_code == 429


# ---------------------------------------------------------------------------
# route_rename — POST /routes/partials/<uuid>/rename/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRouteRename:
    """Owner-checked rename."""

    def test_owner_can_rename(self, client: Client) -> None:
        """The new name is persisted and echoed back in the partial."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Old")

        response = client.post(_rename_url(route.uuid), {"name": "New"}, **HTMX_HEADERS)

        assert response.status_code == 200
        route.refresh_from_db()
        assert route.name == "New"

    def test_rename_advances_updated_at(self, client: Client) -> None:
        """updated_at is in update_fields, so auto_now actually lands."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Old")
        before = route.updated_at

        client.post(_rename_url(route.uuid), {"name": "New"}, **HTMX_HEADERS)

        route.refresh_from_db()
        assert route.updated_at > before

    def test_another_users_uuid_returns_404_not_403(self, client: Client) -> None:
        """Owner scoping gives no existence oracle."""
        owner = UserFactory.create()
        other = UserFactory.create()
        client.force_login(other)
        route = RouteFactory.create(user=owner, name="Theirs")

        response = client.post(
            _rename_url(route.uuid), {"name": "Mine now"}, **HTMX_HEADERS
        )

        assert response.status_code == 404
        route.refresh_from_db()
        assert route.name == "Theirs"

    def test_unknown_uuid_returns_404(self, client: Client) -> None:
        """An uuid nobody owns answers the same 404 as one somebody else does."""
        client.force_login(UserFactory.create())
        response = client.post(
            _rename_url("00000000-0000-0000-0000-000000000000"),
            {"name": "x"},
            **HTMX_HEADERS,
        )
        assert response.status_code == 404

    def test_name_over_max_length_returns_400(self, client: Client) -> None:
        """An over-length name is a handled 400, not a DB DataError."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Old")

        response = client.post(
            _rename_url(route.uuid), {"name": "x" * 101}, **HTMX_HEADERS
        )

        assert response.status_code == 400
        route.refresh_from_db()
        assert route.name == "Old"

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous rename returns 403."""
        route = RouteFactory.create()
        response = client.post(_rename_url(route.uuid), {"name": "x"}, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        response = client.post(_rename_url(route.uuid), {"name": "x"})
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# route_delete — POST /routes/partials/<uuid>/delete/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRouteDelete:
    """Owner-checked deletion."""

    def test_owner_can_delete(self, client: Client) -> None:
        """The row is gone and the response is an empty 200."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)

        response = client.post(_delete_url(route.uuid), **HTMX_HEADERS)

        assert response.status_code == 200
        assert response.content == b""
        assert not Route.objects.filter(pk=route.pk).exists()

    def test_another_users_uuid_returns_404_and_the_row_survives(
        self, client: Client
    ) -> None:
        """Owner scoping again — 404, never 403, and nothing is deleted."""
        owner = UserFactory.create()
        other = UserFactory.create()
        client.force_login(other)
        route = RouteFactory.create(user=owner)

        response = client.post(_delete_url(route.uuid), **HTMX_HEADERS)

        assert response.status_code == 404
        assert Route.objects.filter(pk=route.pk).exists()

    def test_unknown_uuid_returns_404(self, client: Client) -> None:
        """An unknown uuid is the same 404."""
        client.force_login(UserFactory.create())
        response = client.post(
            _delete_url("00000000-0000-0000-0000-000000000000"), **HTMX_HEADERS
        )
        assert response.status_code == 404

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous delete returns 403."""
        route = RouteFactory.create()
        response = client.post(_delete_url(route.uuid), **HTMX_HEADERS)
        assert response.status_code == 403
        assert Route.objects.filter(pk=route.pk).exists()

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain POST without HX-Request returns 400."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        response = client.post(_delete_url(route.uuid))
        assert response.status_code == 400


# ---------------------------------------------------------------------------
# route_list — GET /routes/partials/list/
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRouteListGates:
    """Auth, HTMX and method gates."""

    def test_anonymous_gets_403(self, client: Client) -> None:
        """An anonymous list request returns 403."""
        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 403

    def test_non_htmx_returns_400(self, client: Client) -> None:
        """A plain GET without HX-Request returns 400."""
        client.force_login(UserFactory.create())
        response = client.get(MAP_LIST_URL)
        assert response.status_code == 400

    def test_post_is_not_allowed(self, client: Client) -> None:
        """The endpoint is GET-only."""
        client.force_login(UserFactory.create())
        response = client.post(MAP_LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 405


@pytest.mark.django_db
class TestRouteListScoping:
    """The list is the requesting user's own routes and nobody else's."""

    def test_owners_routes_are_listed(self, client: Client) -> None:
        """Each of the user's own routes renders, addressed by its uuid."""
        user = UserFactory.create()
        client.force_login(user)
        first = RouteFactory.create(user=user, name="Haute Route")
        second = RouteFactory.create(user=user, name="Vallée Blanche")

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        body = response.content.decode()

        assert response.status_code == 200
        assert "Haute Route" in body
        assert "Vallée Blanche" in body
        assert f'id="route-{first.uuid}"' in body
        assert f'id="route-{second.uuid}"' in body

    def test_another_users_routes_are_not_listed(self, client: Client) -> None:
        """Owner scoping — a route belonging to someone else never appears."""
        user = UserFactory.create()
        other = UserFactory.create()
        client.force_login(user)
        mine = RouteFactory.create(user=user, name="Mine")
        theirs = RouteFactory.create(user=other, name="Theirs")

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        body = response.content.decode()

        assert "Mine" in body
        assert "Theirs" not in body
        assert str(theirs.uuid) not in body
        assert str(mine.uuid) in body

    def test_empty_state_is_rendered(self, client: Client) -> None:
        """A user with no routes gets the empty line, not a bare list.

        The distinction matters to the panel: routes.js writes its OWN
        failed-load line for a request that did not arrive, so this empty
        state must only ever mean "you really have none".
        """
        client.force_login(UserFactory.create())

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        body = response.content.decode()

        assert response.status_code == 200
        assert 'data-testid="route-list-empty"' in body

    def test_empty_state_names_where_a_gpx_comes_from(self, client: Client) -> None:
        """The map panel's empty clause names a source for a .gpx (SNOW-721).

        The same clause the account page renders — one partial, included by
        both variants — so this asserts the map sheet really does get it and
        the two surfaces cannot drift back apart.
        """
        client.force_login(UserFactory.create())

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "Routes can be recorded with smart devices" in body

    def test_empty_state_names_all_three_ways_with_drawing_on(
        self, client: Client
    ) -> None:
        """With the route_drawing flag on it names find, draw and upload (SNOW-1278)."""
        client.force_login(UserFactory.create())

        with override_flag("route_drawing", active=True):
            body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "Start from a known tour, draw one, or upload a track" in body
        assert "Routes can be recorded with smart devices" not in body

    def test_empty_state_is_absent_once_a_route_exists(self, client: Client) -> None:
        """A user WITH a route gets no empty clause at all."""
        user = UserFactory.create()
        RouteFactory.create(user=user)
        client.force_login(user)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="route-list-empty"' not in body
        assert "Upload routes as GPX files." not in body


def _shareable_route(**fields: Any) -> Route:
    """Return an untimed route, which offers Share line (SNOW-1743).

    The factory's route carries recorded times, and a recording offers no
    Share line: only a saved line is shared.
    """
    return RouteFactory.create(started_at=None, finished_at=None, **fields)


@pytest.mark.django_db
class TestRouteRowOverflowMenu:
    """One "…" trigger, four items behind it (SNOW-830).

    SNOW-764 put a Share icon on this row and SNOW-819 a full-width "Plan
    a trip" link, which left four controls competing for the right-hand
    end of a 380px panel row and the route's own name rendering as "Mont
    Fort – Ba…". Collapsing them behind one trigger gives the name back
    the row it is scanned by.

    What is asserted here is the SERVER's whole share of that: the
    trigger's ARIA wiring, that every control moved INTO the menu rather
    than disappearing, and that each keeps the exact hook its delegated
    reader resolves by. The menu's behaviour — where it is placed, what
    closes it — is static/js/overflow_menu.js's and is covered in
    tests/js/test_overflow_menu.js.
    """

    def test_the_row_renders_one_trigger_naming_the_route(self, client: Client) -> None:
        """The trigger names the row: "More actions" alone names nothing."""
        user = UserFactory.create()
        client.force_login(user)
        route = _shareable_route(user=user, name="Haute Route")

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert body.count("data-overflow-trigger") == 1
        assert 'aria-label="Actions for Haute Route"' in body
        assert 'aria-haspopup="menu"' in body
        assert f'aria-controls="route-actions-menu-{route.uuid}"' in body
        assert f'id="route-actions-menu-{route.uuid}"' in body

    def test_the_trigger_and_menu_ids_are_per_row(self, client: Client) -> None:
        """``aria-controls`` has to name ONE element, and a panel lists many.

        The ids are keyed on the route's uuid. overflow_menu.js itself
        never reads them — it is scoped by ``closest()`` — so this is an
        assertion about ARIA correctness, not about the script.
        """
        user = UserFactory.create()
        client.force_login(user)
        first = _shareable_route(user=user)
        second = _shareable_route(user=user)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert f'id="route-actions-{first.uuid}"' in body
        assert f'id="route-actions-{second.uuid}"' in body

    def test_every_control_keeps_the_hook_its_reader_resolves_by(
        self, client: Client
    ) -> None:
        """The move is invisible to all five delegated modules.

        routes.js, inline_rename.js, row_rename_commit.js and
        row_removed.js each resolve by upward ``closest()`` or a
        row-scoped ``querySelector``, never by depth or sibling position.
        A hook renamed or dropped here breaks a click that still LOOKS
        wired, which is why each is asserted by name.
        """
        user = UserFactory.create()
        client.force_login(user)
        route = _shareable_route(user=user)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert f'data-route-plan-trip="{route.uuid}"' in body
        assert f'data-route-share="{route.uuid}"' in body
        # SNOW-1733: Share line carries its endpoint and the sheet's title.
        assert f'data-line-share-url="/l/route/{route.uuid}/share/"' in body
        assert "Share line" in body
        assert "data-row-rename" in body
        assert f'data-route-rename="{route.uuid}"' in body
        assert "data-row-remove" in body
        assert f"/routes/partials/{route.uuid}/delete/" in body

    def test_the_items_are_menuitems_inside_the_role_menu(self, client: Client) -> None:
        """Five items, each carrying the role — a ``<li>`` cannot.

        SNOW-1741: an uploaded route adds Edit recording.

        The separator between the two halves is ``aria-hidden`` and takes
        no role of its own: it groups the items visually and would
        otherwise be a stop between Share and Rename.
        """
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert body.count('role="menu"') == 1
        assert body.count('role="menuitem"') == 5
        assert '<li aria-hidden="true"' in body

    def test_the_items_still_name_the_row_they_act_on(self, client: Client) -> None:
        """A bare "Rename" names nothing with a list of rows on screen.

        Unchanged from the inline cluster — the same four msgids, so the
        catalogue gains nothing and a translated panel reads as it did.
        """
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user, name="Haute Route")

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'aria-label="Plan a trip using Haute Route"' in body
        assert 'aria-label="Share the line of Haute Route"' in body
        assert 'aria-label="Rename Haute Route"' in body
        assert 'aria-label="Delete Haute Route"' in body

    def test_the_deletes_visible_label_matches_its_accessible_name(
        self, client: Client
    ) -> None:
        """WCAG 2.5.3 — the pair moves together, so it moved together.

        This test guarded the pairing in the other direction until
        SNOW-886: the item said "Remove" because the accessible name
        already did, and a visible "Delete" over an accessible "Remove
        <name>" would leave a speech user saying "click Delete" with
        nothing to press. That constraint is unchanged; what changed is
        which word both halves carry. Hugo's rule decides it —
        routes:delete destroys the Route row and its uploaded geometry,
        so it is a Delete — and the aria-label moved in the same edit.
        """
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user, name="Haute Route")

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()
        items = re.findall(r"role=\"menuitem\"(.*?)</(?:button|a)>", body, re.S)
        labels = [re.sub(r"<[^>]+>", "", item).split()[-1] for item in items]

        assert labels[-1] == "Delete"
        assert 'aria-label="Delete Haute Route"' in body
        assert "Remove" not in body

    def test_a_recording_offers_only_edit_recording(self, client: Client) -> None:
        """SNOW-1741: after the rule, before Rename; a drawn route has none."""
        user = UserFactory.create()
        client.force_login(user)
        route = _shareable_route(user=user)
        drawn = _shareable_route(user=user, source=Route.Source.DRAWN)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        edit = body.index(f'data-open-route="{route.uuid}"')
        rename = body.index(f'data-route-rename="{route.uuid}"')
        assert edit < rename
        assert f"?route={route.uuid}&amp;tool=edit" in body
        assert body.count('data-open-tool="edit"') == 1
        assert "Edit recording" in body
        assert "Edit route" not in body
        assert "Choose runs" not in body
        assert 'data-open-tool="runs"' not in body
        assert f'data-open-route="{drawn.uuid}"' not in body

    def test_sharing_disabled_drops_only_the_share_item(self) -> None:
        """A surface with no handler wired for Share draws no Share item.

        Rendered directly rather than through a URL: SNOW-803 collapsed
        the two list variants into one and every request now sets
        ``sharing_enabled`` True, so the False branch has no route to
        reach it — and it is still the contract the flag carries (see
        routes/partials/_route_row_actions.html). The other three items
        survive: it is a surface check, not an ownership one.
        """
        route = RouteFactory.build(user=UserFactory.build())
        route.uuid = uuid4()

        body = render_to_string(
            "routes/partials/_route_row_actions.html",
            {"route": route, "label": "Haute Route", "sharing_enabled": False},
        )

        assert "data-route-share" not in body
        assert "data-overflow-trigger" in body
        # SNOW-1741: Edit recording for the uploaded route.
        assert body.count('role="menuitem"') == 4

    def test_delete_asks_first_through_hx_confirm_naming_the_route(
        self, client: Client
    ) -> None:
        """Delete carries an ``hx-confirm`` that names the route.

        Behind a menu a mis-tap is likelier than it was on a 44x44 trash
        a user aimed at, and route_delete is immediate — the route is gone
        and the .gpx is theirs to find again.

        THIS ASSERTION IS THE ONE THAT MATTERS, because the mechanism it
        pins down replaced one that did not work. The confirm shipped for
        a day as a delegated ``submit`` listener on the sheet calling
        ``preventDefault()``; htmx binds its submit handling to the FORM,
        a descendant of the sheet, so htmx's handler ran first in bubble
        phase and the DELETE was already away by the time the listener was
        reached. Declining the dialogue deleted the route anyway, and the
        jsdom tests covering it passed throughout, because a synthetic
        submit into a document with no htmx in it has only our listener on
        it. The attribute has no ordering to get wrong.

        It names the route because the menu that was open is closed by the
        time the dialogue is on screen, so "this route" would leave the
        user guessing which one they are about to lose.
        """
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user, name="Haute Route")

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "hx-confirm=" in body
        assert "Delete Haute Route?" in body

    def test_the_pending_rows_claim_never_asks_for_confirmation(
        self, client: Client
    ) -> None:
        """Saving a route somebody sent you is constructive, so it just saves."""
        client.force_login(UserFactory.create())
        share = RouteShareFactory.create()
        _follow(client, share.token)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "hx-confirm=" not in body

    def test_a_pending_row_gets_no_menu_at_all(self, client: Client) -> None:
        """Its one control is the claim, and a menu of one is a puzzle.

        The owner's four are all owner-scoped server-side, so a rendered
        menu would offer a recipient three controls that 404 and a Share
        for a route they do not hold.
        """
        client.force_login(UserFactory.create())
        share = RouteShareFactory.create()
        _follow(client, share.token)

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "data-overflow-menu" not in body
        assert f"/routes/partials/share/{share.token}/claim/" in body


def _render_from_list(client: Client, user: User) -> str:
    """The route row as the panel's list renders it."""
    _shareable_route(user=user)
    return client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()


def _render_from_create(client: Client, user: User) -> str:
    """The route row an untimed upload answers."""
    return client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS).content.decode()


def _render_from_rename(client: Client, user: User) -> str:
    """The route row a rename answers."""
    route = _shareable_route(user=user)
    return client.post(
        _rename_url(route.uuid), {"name": "Renamed"}, **HTMX_HEADERS
    ).content.decode()


def _render_from_share_claim(client: Client, user: User) -> str:
    """The route row a claimed share answers."""
    share = RouteShareFactory.create()
    return client.post(
        f"/routes/partials/share/{share.token}/claim/", **HTMX_HEADERS
    ).content.decode()


def _render_from_upload_claim(client: Client, user: User) -> str:
    """The route row a saved GPX Explorer upload answers."""
    session = client.session
    stash_pending_upload(session, parse_gpx(_fixture("single_track.gpx")), "ride.gpx")
    session.save()
    return client.post(
        "/routes/partials/upload/claim/", **HTMX_HEADERS
    ).content.decode()


_RENDERERS: dict[str, Callable[[Client, User], str]] = {
    "route_list": _render_from_list,
    "route_create": _render_from_create,
    "route_rename": _render_from_rename,
    "route_share_claim": _render_from_share_claim,
    "route_upload_claim": _render_from_upload_claim,
}


def _signed_in(client: Client, *, connected: bool) -> User:
    """Sign in a new reader, with Suunto connected or not."""
    user = SuuntoConnectionFactory.create().user if connected else UserFactory.create()
    client.force_login(user)
    return user


@pytest.mark.django_db
class TestRouteRowMenuFromEveryRenderer:
    """Every view that renders an owned row passes the menu's flags.

    SNOW-1535 put them in one helper (``_route_row_menu_context``). Before
    it only ``route_list`` passed ``gpx_download_enabled``, so a row just
    uploaded, renamed or claimed lost its Download GPX until the panel was
    read again — a defect fixed with it.
    """

    @pytest.mark.parametrize("renderer", _RENDERERS)
    def test_download_gpx_shows_with_route_drawing(
        self, client: Client, renderer: str
    ) -> None:
        """On with route_drawing, whatever Suunto's flag says."""
        user = _signed_in(client, connected=False)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=False),
        ):
            assert "data-route-gpx" in _RENDERERS[renderer](client, user)

    @pytest.mark.parametrize("renderer", _RENDERERS)
    def test_download_gpx_hides_without_route_drawing(
        self, client: Client, renderer: str
    ) -> None:
        """Off without route_drawing, even with Suunto's flag on."""
        user = _signed_in(client, connected=False)
        with (
            override_flag("route_drawing", active=False),
            override_flag("suunto_route_sync", active=True),
        ):
            assert "data-route-gpx" not in _RENDERERS[renderer](client, user)

    @pytest.mark.parametrize("renderer", _RENDERERS)
    def test_without_a_connection_the_item_is_connect_suunto(
        self, client: Client, renderer: str
    ) -> None:
        user = _signed_in(client, connected=False)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            body = _RENDERERS[renderer](client, user)

        assert "data-route-suunto-connect" in body
        assert "Connect Suunto" in body
        assert f'href="{reverse("accounts:settings")}#devices"' in body
        assert "data-route-suunto-send" not in body

    @pytest.mark.parametrize("renderer", _RENDERERS)
    def test_with_a_connection_the_item_is_send_to_suunto(
        self, client: Client, renderer: str
    ) -> None:
        user = _signed_in(client, connected=True)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            body = _RENDERERS[renderer](client, user)

        route = Route.objects.for_user(user).get()
        assert f'data-route-suunto-send="{route.uuid}"' in body
        assert f'hx-post="{reverse("suunto:send", args=[route.uuid])}"' in body
        assert 'hx-target="#suunto-send-toast"' in body
        assert "Send to Suunto" in body
        assert "data-route-suunto-connect" not in body

    @pytest.mark.parametrize("renderer", _RENDERERS)
    def test_no_suunto_item_outside_its_flag(
        self, client: Client, renderer: str
    ) -> None:
        user = _signed_in(client, connected=True)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=False),
        ):
            body = _RENDERERS[renderer](client, user)

        assert "Suunto" not in body


@pytest.mark.django_db
class TestRouteRowMenuSuuntoOrder:
    """After Download GPX, before the rule; Rename and Delete after it."""

    @staticmethod
    def _order(body: str, marker: str) -> list[int]:
        """Return the positions of the menu's landmarks, in menu order."""
        landmarks = [
            "data-route-plan-trip",
            "data-route-share",
            "data-route-gpx",
            marker,
            '<li aria-hidden="true"',
            "data-route-rename",
            "data-row-remove",
        ]
        return [body.index(landmark) for landmark in landmarks]

    def test_connect_suunto_sits_after_download_gpx(self, client: Client) -> None:
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        positions = self._order(body, "data-route-suunto-connect")
        assert positions == sorted(positions)
        assert body.count('role="menuitem"') == 7

    def test_send_to_suunto_sits_after_download_gpx(self, client: Client) -> None:
        connection = SuuntoConnectionFactory.create()
        client.force_login(connection.user)
        _shareable_route(user=connection.user)
        with (
            override_flag("route_drawing", active=True),
            override_flag("suunto_route_sync", active=True),
        ):
            body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        positions = self._order(body, "data-route-suunto-send")
        assert positions == sorted(positions)
        assert body.count('role="menuitem"') == 7

    def test_both_items_wear_the_watch(self, client: Client) -> None:
        """includes/_icon_watch.html, on Connect and on Send alike."""
        watch = 'd="M12 10v2l1.5 1.5"'
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user)
        with override_flag("suunto_route_sync", active=True):
            unconnected = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()
            SuuntoConnectionFactory.create(user=user)
            connected = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        for body, marker in (
            (unconnected, "data-route-suunto-connect"),
            (connected, "data-route-suunto-send"),
        ):
            item = body[body.index(marker) :]
            assert watch in item[: item.index("</li>")]

    def test_the_flag_off_costs_no_connection_query(self, client: Client) -> None:
        """Outside the flag the connection is never asked about."""
        user = UserFactory.create()
        client.force_login(user)
        _shareable_route(user=user)
        with (
            override_flag("suunto_route_sync", active=False),
            CaptureQueriesContext(connection) as queries,
        ):
            client.get(MAP_LIST_URL, **HTMX_HEADERS)

        assert not any("suunto_suuntoconnection" in q["sql"] for q in queries)


@pytest.mark.django_db
class TestRouteListFocus:
    """The row's name frames the route on the map — and only on the map.

    Hugo: "For routes, resorts, and observations, clicking on the name of an
    item should zoom in to it." The server's whole share of that is two
    attributes on the name, and both are asserted here because the JS half
    (static/js/row_focus.js) can only be as right as what it reads.
    """

    def test_the_map_row_carries_the_routes_bbox(self, client: Client) -> None:
        """``data-row-focus`` is Route.bounds, west/south/east/north.

        The ordinates are formatted through ``%f`` in Python rather than
        interpolated as floats: a template renders a float through the
        active locale, and a decimal comma in a comma-separated attribute
        cannot even be split apart again.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, bounds=[7.4, 46.1, 7.42, 46.12])

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'data-row-focus="7.400000,46.100000,7.420000,46.120000"' in body

    def test_the_created_row_carries_the_new_routes_bbox(self, client: Client) -> None:
        """route_create renders with ``map_focus=True`` too (SNOW-886).

        The map sheet is the only surface this response reaches since
        SNOW-803, so a row without the attribute would be a row whose name
        frames nothing — and static/js/routes.js reads the bbox straight
        out of THIS response to fit the camera to the track just
        uploaded, rather than racing a re-read of the list and then
        guessing which of its rows is the new one.
        """
        user = UserFactory.create()
        client.force_login(user)

        response = client.post(CREATE_URL, {"file": _upload()}, **HTMX_HEADERS)

        route = Route.objects.get(user=user)
        west, south, east, north = route.bounds
        assert (
            f'data-row-focus="{west:f},{south:f},{east:f},{north:f}"'
            in response.content.decode()
        )

    def test_the_renamed_row_still_carries_the_bbox(self, client: Client) -> None:
        """route_rename renders with ``map_focus=True`` as well (SNOW-886).

        Its response replaces the row in place — ``hx-swap="outerHTML"`` on
        the row's own id — so whatever it renders IS the row from then until
        the next full list read. Without the flag a rename would quietly
        turn the name back into an inert span, and the row a user had just
        named would be the one row on the panel that no longer frames its
        own track. The three renderers of this partial therefore pass the
        same flag: there is one surface left, so there is one shape.
        """
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Haute Route")

        response = client.post(
            _rename_url(route.uuid), {"name": "Verbier skin track"}, **HTMX_HEADERS
        )

        west, south, east, north = route.bounds
        assert (
            f'data-row-focus="{west:f},{south:f},{east:f},{north:f}"'
            in response.content.decode()
        )

    def test_the_map_rows_name_is_a_real_button(self, client: Client) -> None:
        """A `<button>`, not a clickable `<span>`.

        This is the whole reason the label was allowed to grow a second job
        at all: the argument that took rename away from it (SNOW-658) was
        that a span's click is mouse-only. A control announcing "Zoom to
        <name>" is the shape that argument asked for.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, name="Haute Route")

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "<button" in body
        assert 'aria-label="Zoom to Haute Route"' in body


@pytest.mark.django_db
class TestRouteListFigures:
    """The map row's meta line — distance, plus ascent/descent when known."""

    def test_distance_and_ascent_are_rendered(self, client: Client) -> None:
        """Both figures appear, one decimal for km and none for metres."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, distance_m=12400.0, ascent_m=850.0)

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        body = response.content.decode()

        assert "12.4km" in body
        assert "850m ↑" in body

    def test_the_row_shows_the_model_figures_when_heights_exist(
        self, client: Client
    ) -> None:
        """SNOW-1043: the row quotes what the map feed sends, not the column.

        The drifting track records 200 m of climb; the terrain model has
        40 m. The feed sends 40, so the row must too.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            points=DRIFTING_TRACK,
            distance_m=111.2,
            ascent_m=200.0,
            descent_m=0.0,
            slope_samples=drifting_track_record(),
        )

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()
        feed = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "40m ↑" in body
        assert "200m ↑" not in body
        assert feed["ascent_m"] == 40.0

    def test_descent_is_rendered_beside_ascent(self, client: Client) -> None:
        """Both vertical figures, not one netted against the other.

        An out-and-back and a one-way traverse can carry the same length
        and the same climb; the descent is what separates them, so it is
        shown rather than subtracted.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, distance_m=12400.0, ascent_m=850.0, descent_m=1100.0
        )

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "850m ↑" in body
        assert "1100m ↓" in body

    def test_a_null_descent_is_omitted(self, client: Client) -> None:
        """Descent obeys the same unknown-is-not-flat rule as ascent."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, distance_m=12400.0, ascent_m=850.0, descent_m=None
        )

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "850m ↑" in body
        assert "m ↓" not in body

    def test_a_zero_descent_is_still_rendered(self, client: Client) -> None:
        """A measured zero — a track that only climbs — states itself."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, distance_m=12400.0, ascent_m=850.0, descent_m=0.0
        )

        assert "0m ↓" in client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

    def test_a_null_ascent_is_omitted(self, client: Client) -> None:
        """A route with no elevation data shows its distance alone.

        ``ascent_m`` is null — not zero — when the source GPX carried no
        ``<ele>`` at all, and Route's own docstring is explicit that "we
        don't know" and "flat" are different facts. Rendering "0m ↑"
        for the first would be a false statement about a route somebody may
        be planning to ski, so the meta line drops the figure entirely.

        Asserted on the ARROWS, which are the whole of what a vertical
        figure looks like now. This guard was " m asc" not in body plus
        "0 m" not in body, and closing the space between a value and its
        unit made both vacuous in the same edit — nothing renders "0 m"
        any more whatever the data says. Only this route is in the list,
        so an arrow in the body can only be its own.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, distance_m=12400.0, ascent_m=None, descent_m=None
        )

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        body = response.content.decode()

        assert "12.4km" in body
        assert "↑" not in body
        assert "↓" not in body

    def test_a_zero_ascent_is_still_rendered(self, client: Client) -> None:
        """Zero is a real measurement and must not be mistaken for absent.

        The inverse of the test above, and the reason the template tests
        ``is not None`` rather than truthiness: a genuinely flat route with
        elevation data present says so.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, distance_m=5000.0, ascent_m=0.0)

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)

        assert "0m ↑" in response.content.decode()

    def test_a_timed_route_shows_no_duration(self, client: Client) -> None:
        """SNOW-1568: a route carries no time, so the row has no duration.

        A legacy route that still stores its two ends reads as untimed.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            distance_m=12400.0,
            started_at=datetime(2026, 3, 13, 9, 0, tzinfo=UTC),
            finished_at=datetime(2026, 3, 13, 13, 15, tzinfo=UTC),
        )

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()

        assert "4h15m" not in body
        assert "13 Mar 2026" not in body

    def test_an_untimed_route_omits_the_segment_entirely(self, client: Client) -> None:
        """The twin of test_a_null_ascent_is_omitted, for the timing.

        A planned ``<rte>``, or a track exported without timestamps,
        carries no timing at all — and "we don't know" is not "it took no
        time". The pair is always set or unset together, never one of the
        two.

        Asserted on the WHOLE meta line rather than on the absence of a
        substring. The guard here was "0m" not in body, which closing the
        space between a value and its unit turned into a false failure:
        "1100m" ends in "0m". Pinning the entire line is what actually
        says "and nothing follows the descent".
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            distance_m=12400.0,
            ascent_m=850.0,
            descent_m=1100.0,
            started_at=None,
            finished_at=None,
        )

        body = client.get(MAP_LIST_URL, **HTMX_HEADERS).content.decode()
        meta = re.search(r"data-row-meta[^>]*>(.*?)</span>", body, re.S)

        assert meta is not None
        assert meta.group(1).strip() == "12.4km · 850m ↑ · 1100m ↓"

    def test_an_unnamed_route_falls_back_to_its_filename(self, client: Client) -> None:
        """A blank name reads as the uploaded filename, never as an empty row."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, name="", source_filename="mont-blanc.gpx")

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)

        assert "mont-blanc.gpx" in response.content.decode()

    def test_a_route_with_neither_name_nor_filename_reads_as_untitled(
        self, client: Client
    ) -> None:
        """The last fallback, so a row always has something to name it."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, name="", source_filename="")

        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)

        assert "Untitled route" in response.content.decode()


# ---------------------------------------------------------------------------
# routes_geojson — GET /routes/routes.geojson (SNOW-687)
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestRoutesGeojsonGates:
    """Auth gate and cache directives."""

    def test_anonymous_gets_403_json(self, client: Client) -> None:
        """An anonymous request is refused in the shape the JS client parses."""
        response = client.get(GEOJSON_URL)

        assert response.status_code == 403
        assert response.json() == {"error": "authentication_required"}

    def test_response_is_private_and_no_store(self, client: Client) -> None:
        """Per-user data must never be held by an intermediate cache."""
        client.force_login(UserFactory.create())

        response = client.get(GEOJSON_URL)

        cache_control = response["Cache-Control"]
        assert "private" in cache_control
        assert "no-store" in cache_control

    def test_not_htmx_gated(self, client: Client) -> None:
        """A plain fetch (no HX-Request header) is served, unlike the partials."""
        client.force_login(UserFactory.create())

        response = client.get(GEOJSON_URL)

        assert response.status_code == 200


@pytest.mark.django_db
class TestRoutesGeojsonQueries:
    """SNOW-1568: a skied route's trip link costs no query per route."""

    def _count(self, client: Client) -> int:
        """Return the queries one GET of the feed takes."""
        from django.db import connection  # noqa: PLC0415
        from django.test.utils import CaptureQueriesContext  # noqa: PLC0415

        with CaptureQueriesContext(connection) as queries:
            response = client.get(GEOJSON_URL)
        assert response.status_code == 200
        return len(queries)

    def test_two_skied_routes_take_the_queries_one_does(self, client: Client) -> None:
        """The trips are joined in, not read one by one."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, skied=True)
        self._count(client)  # warm the session and the user
        one = self._count(client)
        RouteFactory.create(user=user, skied=True)

        two = self._count(client)
        features = client.get(GEOJSON_URL).json()["features"]

        assert two == one
        assert all("skied_on_trip" in f["properties"] for f in features)


@pytest.mark.django_db
class TestRoutesGeojsonShape:
    """The FeatureCollection the MapLibre source consumes."""

    def test_empty_collection_for_a_user_with_no_routes(self, client: Client) -> None:
        """A valid, empty FeatureCollection — never an error, never a null."""
        client.force_login(UserFactory.create())

        payload = client.get(GEOJSON_URL).json()

        assert payload == {"type": "FeatureCollection", "features": []}

    def test_geometry_is_a_linestring_of_the_stored_points(
        self, client: Client
    ) -> None:
        """``points`` is handed over verbatim — [lon, lat, ele], GeoJSON order.

        The stored order is already RFC 7946's, so any transform here would
        be a chance to swap the axes. Asserting identity is what pins that.
        """
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)

        feature = client.get(GEOJSON_URL).json()["features"][0]

        assert feature["type"] == "Feature"
        assert feature["geometry"]["type"] == "LineString"
        assert feature["geometry"]["coordinates"] == route.points
        # Longitude first: the factory's track sits around 7.4E / 46.1N.
        assert feature["geometry"]["coordinates"][0][0] == pytest.approx(7.4)
        assert feature["geometry"]["coordinates"][0][1] == pytest.approx(46.1)

    def test_a_timed_route_is_sent_three_ordinate(self, client: Client) -> None:
        """SNOW-751: ``t`` stays on the row; the wire shape is unchanged."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, timed=True)

        feature = client.get(GEOJSON_URL).json()["features"][0]

        coordinates = feature["geometry"]["coordinates"]
        assert coordinates == [point[:3] for point in route.points]
        assert all(len(point) == 3 for point in coordinates)

    def test_every_property_the_client_reads_is_present(self, client: Client) -> None:
        """uuid, name, the figures, duration_s, bounds, legs — popup, fitBounds, rail."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Haute Route")

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties == {
            "uuid": str(route.uuid),
            # SNOW-1731: no Planned trip was planned from it.
            "planned": False,
            "name": "Haute Route",
            "distance_m": route.distance_m,
            "ascent_m": route.ascent_m,
            "descent_m": route.descent_m,
            "bounds": route.bounds,
            # SNOW-1536: never edited, so the menu offers no Restore.
            "edited": False,
            # SNOW-1255: how the route arrived.
            "source": "GPX",
            # SNOW-1568: any upload is "Uploaded"; a route carries no
            # ``duration_s``, ``timing_summary`` or ``estimate_s``.
            "provenance": {"kind": "uploaded"},
            # SNOW-1733: its line's link is not live, so no Stop sharing.
            "line_shared": False,
            # SNOW-1743: the factory's route has recorded times, so it
            # offers no Share line.
            "line_recorded": True,
            "legs": wire_legs(route.points, None),
        }

    @pytest.mark.parametrize(
        ("source", "element", "creator", "expected"),
        [
            # SNOW-1568: <trk> and <rte> both read "Uploaded"; no creator.
            ("GPX", "TRK", "Suunto", {"kind": "uploaded"}),
            ("GPX", "", "Garmin", {"kind": "uploaded"}),
            ("GPX", "RTE", "Komoot", {"kind": "uploaded"}),
            ("DRAWN", "", "", {"kind": "drawn"}),
            ("SKI_TOUR", "", "", {"kind": "sac"}),
            # SNOW-1743: part of a recording, saved by Save as line.
            ("REC_PART", "", "", {"kind": "part"}),
        ],
    )
    def test_provenance_names_where_the_route_came_from(
        self,
        client: Client,
        source: str,
        element: str,
        creator: str,
        expected: dict[str, str],
    ) -> None:
        """SNOW-1568: one kind per source; "recorded" and the creator are gone."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, source=source, gpx_element=element, gpx_creator=creator
        )

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["provenance"] == expected

    def test_a_skied_route_names_its_day_and_links_its_trip(
        self, client: Client
    ) -> None:
        """SNOW-1568: "Route · Skied Fri 13 Mar", and the trip for its owner."""
        route = RouteFactory.create(skied=True)
        client.force_login(route.user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert route.skied_on_trip is not None
        assert properties["provenance"] == {"kind": "skied", "day": "Fri 13 Mar"}
        assert properties["skied_on_trip"] == str(route.skied_on_trip.uuid)

    def test_a_legacy_timed_route_reads_as_untimed(self, client: Client) -> None:
        """SNOW-1568: stored times stay, but no route shows time."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, timed=True)
        RouteFactory.create(user=user, source="DRAWN")

        features = client.get(GEOJSON_URL).json()["features"]

        for feature in features:
            properties = feature["properties"]
            assert "timing_summary" not in properties
            assert "duration_s" not in properties
            assert "estimate_s" not in properties
            assert "started_at" not in properties
            assert "finished_at" not in properties

    def test_a_null_descent_passes_through_as_null(self, client: Client) -> None:
        """Descent's null survives serialisation exactly as ascent's does."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, ascent_m=None, descent_m=None)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["descent_m"] is None

    def test_per_point_elevation_reaches_the_client_in_the_geometry(
        self, client: Client
    ) -> None:
        """The profile chart's whole data source — no property of its own.

        ``static/js/elevation_profile_core.js`` draws from the third
        ordinate of each coordinate, which RFC 7946 allows and MapLibre
        ignores. If serialisation ever flattened positions to [lon, lat]
        the chart would silently vanish, so this asserts the third slot
        survives with its value.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        coordinates = client.get(GEOJSON_URL).json()["features"][0]["geometry"][
            "coordinates"
        ]

        assert [point[2] for point in coordinates] == [1500.0, 1550.0, 1600.0]

    def test_a_null_ascent_passes_through_as_null(self, client: Client) -> None:
        """A GPX with no <ele> means "unknown", and must not become a zero.

        ``Route``'s docstring is explicit that rendering "flat" for
        "we don't know" is a safety-relevant lie; the client omits the
        ascent line entirely, which it can only do if the null survives
        serialisation.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, ascent_m=None)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["ascent_m"] is None

    def test_a_zero_ascent_is_still_a_zero(self, client: Client) -> None:
        """The other half of the pair: a genuinely flat track reports 0."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, ascent_m=0.0)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["ascent_m"] == 0.0


def _slope_record(*segments: dict[str, object]) -> dict[str, object]:
    """Build a stored slope record bounding ``segments`` (SNOW-910).

    The N + 1 boundary coordinates are generated to match, since the
    pairing is the invariant ``_compact_slope`` checks and a test that
    hand-wrote both would eventually get it wrong for the wrong reason.

    Args:
        segments: The per-segment records, in order.

    Returns:
        A record of the shape ``build_slope_samples`` returns.

    """
    return {
        "window_m": 10.0,
        "stride_m": 25.0,
        "grid": "snowdesk-terrain-5m-3035",
        "points": [[7.4 + index / 1000, 46.1] for index in range(len(segments) + 1)],
        "segments": list(segments),
    }


@pytest.mark.django_db
class TestRoutesGeojsonSlope:
    """The compact slope property (SNOW-910).

    Three states, and the payload has to keep them apart: never sampled,
    sampled with an answer, and sampled without one.
    """

    def test_a_never_sampled_route_carries_no_slope_key_at_all(
        self, client: Client
    ) -> None:
        """Absent, not null — the map filters on the key's presence."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties

    def test_a_sampled_route_carries_points_and_angles(self, client: Client) -> None:
        """N + 1 coordinates and N angles, the segments' geometry and colour."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 34.2, "aspect_deg": 105.3},
                {"angle_deg": 41.0, "aspect_deg": 110.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["angles"] == [34.2, 41.0]
        assert len(slope["points"]) == 3

    def test_the_seams_index_the_features_own_geometry(self, client: Client) -> None:
        """SNOW-1053: one seam per boundary, into the coordinates sent."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, points=DRIFTING_TRACK, slope_samples=drifting_track_record()
        )

        feature = client.get(GEOJSON_URL).json()["features"][0]
        slope = feature["properties"]["slope"]
        coordinates = feature["geometry"]["coordinates"]

        assert len(slope["seams"]) == len(slope["points"])
        assert slope["seams"][0] == 0
        assert slope["seams"][-1] == len(coordinates) - 1
        for boundary, seam in zip(
            slope["points"][1:-1], slope["seams"][1:-1], strict=True
        ):
            assert coordinates[seam][:2] == boundary

    def test_a_record_off_the_geometry_sends_no_seams(self, client: Client) -> None:
        """Boundaries that do not fit the track fall back to chords."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, slope_samples=_slope_record({"angle_deg": 34.2}))

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert "seams" not in slope

    def test_an_unknown_segment_travels_as_a_null_angle(self, client: Client) -> None:
        """Sampled with no answer — distinguishable from a missing key."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 34.2, "aspect_deg": 105.3},
                {"unknown": "outside_coverage"},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["angles"] == [34.2, None]

    def test_a_fully_unknown_route_still_carries_a_slope_key(
        self, client: Client
    ) -> None:
        """Every segment unknown is a SAMPLED route, and must not read as unsampled."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"unknown": "outside_coverage"},
                {"unknown": "no_data"},
            ),
        )

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["slope"]["angles"] == [None, None]

    def test_the_aspect_and_the_unknown_reason_stay_on_the_server(
        self, client: Client
    ) -> None:
        """Neither is drawn, and a 600-segment route would carry both."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 34.2, "aspect_deg": 105.3},
                {"unknown": "outside_coverage"},
            ),
        )

        body = client.get(GEOJSON_URL).content.decode()

        assert "aspect_deg" not in body
        assert "outside_coverage" not in body

    def test_a_record_whose_halves_do_not_pair_up_is_dropped(
        self, client: Client
    ) -> None:
        """Segments against the wrong ground is worse than no colouring at all."""
        user = UserFactory.create()
        client.force_login(user)
        malformed = _slope_record({"angle_deg": 34.2, "aspect_deg": 105.3})
        malformed["points"] = [[7.4, 46.1]]
        RouteFactory.create(user=user, slope_samples=malformed)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties


def _backside() -> tuple[Any, dict[str, Any]]:
    """Return the Mont Fort – Backside canonical track and its slope record.

    The record was captured from the live tile origin by
    ``bin/record-slope-fixtures`` and carries the model's ``heights``.

    Returns:
        ``(parsed, record)`` — the ``ParsedRoute`` and the stored record.

    """
    parsed = parse_gpx((CANONICAL_DIR / "mont-fort-backside.gpx").read_bytes())
    record = json.loads(
        (
            Path(__file__).parent
            / "fixtures"
            / "slope_records"
            / "mont-fort-backside.json"
        ).read_text()
    )
    return parsed, record


@pytest.mark.django_db
class TestRoutesGeojsonModelHeights:
    """SNOW-1043: the heights on the wire are the terrain model's.

    The Backside's altimeter drifts 600 m upward over its first descent;
    the feed must send the model's series, and every figure read off it —
    the legs, the ascent, the descent — must follow the same series.
    """

    def _feature(
        self, client: Client, record: dict[str, Any]
    ) -> tuple[Route, dict[str, Any]]:
        """Store the Backside with ``record`` and return its feature."""
        parsed, _ = _backside()
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(
            user=user,
            points=parsed.points,
            bounds=parsed.bounds,
            ascent_m=parsed.ascent_m,
            descent_m=parsed.descent_m,
            slope_samples=record,
        )
        return route, client.get(GEOJSON_URL).json()["features"][0]

    def test_the_coordinates_carry_the_model_heights(self, client: Client) -> None:
        """The terrain track: every stored vertex, in order, plus boundaries.

        The boundary points lie on the stored line, so the drawn line is
        the same one; the stored vertices appear in it in their own order.
        """
        _, record = _backside()
        route, feature = self._feature(client, record)

        coordinates = feature["geometry"]["coordinates"]

        assert coordinates == terrain_points(route.points, record)
        assert len(coordinates) > len(route.points)
        served = iter(point[:2] for point in coordinates)
        assert all(point[:2] in served for point in route.points)
        assert coordinates[0][2] != route.points[0][2]

    def test_the_leg_indices_slice_the_served_coordinates(self, client: Client) -> None:
        """``point_to`` of the last leg is the last served coordinate."""
        _, record = _backside()
        _, feature = self._feature(client, record)

        legs = feature["properties"]["legs"]
        coordinates = feature["geometry"]["coordinates"]

        assert legs[-1]["point_to"] == len(coordinates) - 1
        for leg, following in zip(legs, legs[1:], strict=False):
            assert leg["point_to"] == following["point_from"]

    def test_the_legs_follow_the_model_heights(self, client: Client) -> None:
        """Down, up, down — not the recording's phantom opening climb."""
        _, record = _backside()
        route, feature = self._feature(client, record)

        legs = feature["properties"]["legs"]

        assert legs == wire_legs(terrain_points(route.points, record), record)
        assert [leg["climbing"] for leg in legs] == [False, True, False]

    def test_ascent_and_descent_follow_the_model_heights(self, client: Client) -> None:
        """Summed over the served coordinates, not the stored columns."""
        _, record = _backside()
        route, feature = self._feature(client, record)

        properties = feature["properties"]

        ascent_m, descent_m = climb_totals(terrain_points(route.points, record))
        assert properties["ascent_m"] == ascent_m
        assert properties["descent_m"] == descent_m
        assert properties["ascent_m"] < route.ascent_m

    def test_a_record_without_heights_serves_the_stored_figures(
        self, client: Client
    ) -> None:
        """A record sampled before SNOW-1043 changes nothing on the wire."""
        _, record = _backside()
        del record["heights"]
        route, feature = self._feature(client, record)

        assert feature["geometry"]["coordinates"] == route.points
        assert feature["properties"]["ascent_m"] == route.ascent_m
        assert feature["properties"]["descent_m"] == route.descent_m
        assert [leg["climbing"] for leg in feature["properties"]["legs"]] == [
            True,
            False,
            True,
            False,
        ]


@pytest.mark.django_db
class TestRoutesGeojsonLegs:
    """The route cut at its transitions, for the rail (SNOW-1018).

    ``from``/``to`` index the segments ``slope.angles`` holds, or will
    hold once the route is sampled.
    """

    def test_a_sampled_route_carries_legs_over_its_samples(
        self, client: Client
    ) -> None:
        """The factory's steady climb is one leg across every segment."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 20.0, "aspect_deg": 90.0},
                {"angle_deg": 22.0, "aspect_deg": 90.0},
                {"angle_deg": 24.0, "aspect_deg": 90.0},
            ),
        )

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["legs"] == [
            {
                "i": 1,
                "from": 0,
                "to": 2,
                "climbing": True,
                "point_from": 0,
                "point_to": len(route.points) - 1,
            }
        ]

    def test_an_unsampled_route_carries_legs(self, client: Client) -> None:
        """Legs come from the geometry, so no slope still means legs."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties
        assert properties["legs"] == wire_legs(route.points, None)
        assert properties["legs"][0]["from"] == 0
        assert properties["legs"][0]["point_from"] == 0
        assert properties["legs"][-1]["point_to"] == len(route.points) - 1

    def test_a_malformed_slope_record_indexes_the_stride_walk(
        self, client: Client
    ) -> None:
        """A record ``compact_slope`` refuses is not the legs' index space."""
        user = UserFactory.create()
        client.force_login(user)
        malformed = _slope_record({"angle_deg": 34.2, "aspect_deg": 105.3})
        malformed["points"] = [[7.4, 46.1]]
        route = RouteFactory.create(user=user, slope_samples=malformed)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties
        assert properties["legs"] == wire_legs(route.points, None)


@pytest.mark.django_db
class TestRoutesGeojsonCruxes:
    """Route-level cruxes are gone from the feed (SNOW-1066)."""

    def test_a_stored_record_with_cruxes_is_served_without_them(
        self, client: Client
    ) -> None:
        """An old row keeps its ``cruxes`` key; the feed never sends it."""
        user = UserFactory.create()
        client.force_login(user)
        record = _slope_record(
            {"angle_deg": 41.0, "aspect_deg": 90.0, "crux": True},
            {"angle_deg": 20.0, "aspect_deg": 90.0},
        )
        points = record["points"]
        assert isinstance(points, list)
        record["cruxes"] = [points[0]]
        RouteFactory.create(user=user, slope_samples=record)

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert "cruxes" not in slope
        assert slope["angles"] == [41.0, 20.0]


@pytest.mark.django_db
class TestRoutesGeojsonPassages:
    """The no-fall passages on a route feature (SNOW-964).

    Derived on every read rather than stored, so there is no "we could
    not look" state. A record that can be
    read at all carries the key, and an empty list means nothing
    qualified.

    ``_slope_record`` lays its boundaries out due EAST, so a segment
    facing 90 degrees is one the track descends.
    """

    def test_a_clean_route_carries_an_empty_list(self, client: Client) -> None:
        """Nothing qualified is a complete answer, and is said out loud."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 34.2, "aspect_deg": 90.0},
                {"angle_deg": 41.0, "aspect_deg": 90.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["passages"] == []

    def test_a_no_fall_stretch_travels_as_indices_a_length_and_a_word(
        self, client: Client
    ) -> None:
        """Two indices into ``angles``, not a second copy of the geometry.

        A second geometry could disagree with the first; two ints into an
        array the client already holds cannot.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 20.0, "aspect_deg": 90.0},
                {"angle_deg": 52.0, "aspect_deg": 90.0},
                {"angle_deg": 20.0, "aspect_deg": 90.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["passages"] == [
            {"from": 1, "to": 1, "m": 25.0, "fall_line": "descending"}
        ]

    def test_the_word_is_a_word_and_never_the_angle_behind_it(
        self, client: Client
    ) -> None:
        """A number on the wire invites a client to draw a barb on the line."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 52.0, "aspect_deg": 270.0},
                {"angle_deg": 20.0, "aspect_deg": 90.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["passages"][0]["fall_line"] == "climbing"
        assert "fall_line_deg" not in slope["passages"][0]

    def test_a_never_sampled_route_carries_no_slope_key_and_so_no_passages(
        self, client: Client
    ) -> None:
        """The passages ride INSIDE ``slope``, which is absent when unsampled."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties

    def test_nothing_is_written_back_to_the_record(self, client: Client) -> None:
        """The derivation is read-only — no threshold ever reaches the row."""
        user = UserFactory.create()
        client.force_login(user)
        record = _slope_record({"angle_deg": 52.0, "aspect_deg": 90.0})
        route = RouteFactory.create(user=user, slope_samples=record)

        client.get(GEOJSON_URL)

        route.refresh_from_db()
        assert route.slope_samples is not None
        assert "passages" not in route.slope_samples
        assert "passages" not in route.slope_samples.get("summary", {})


@pytest.mark.django_db
class TestRoutesGeojsonFallLines:
    """The fall-line marks on a route feature.

    Derived on every read, on the ``passages`` terms and with the same
    states: a record that can be read at all carries the key, and an
    empty list means nothing qualified.

    ``_slope_record`` lays its boundaries out due EAST, which is what
    makes the aspects below distinguishable from the track's own heading
    — a mark reporting a bearing off the chord would answer 90.
    """

    def test_a_steep_stretch_travels_as_an_index_and_a_bearing(
        self, client: Client
    ) -> None:
        """An index into ``angles``, not a second copy of the geometry.

        The ``passages`` rule: the client already holds the boundary
        coordinates, so a mark that carried its own could disagree with
        the colour drawn under it.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 12.0, "aspect_deg": 10.0},
                {"angle_deg": 38.0, "aspect_deg": 205.0},
                {"angle_deg": 12.0, "aspect_deg": 10.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["fall_lines"] == [{"i": 1, "deg": 205}]

    def test_a_gentle_route_carries_an_empty_list(self, client: Client) -> None:
        """Nothing qualified is a complete answer, and is said out loud.

        The aspect is present on every segment and deliberately draws
        no arrow: an arrow on ground the colour scale calls gentle is a
        bearing off a stream bank.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 8.0, "aspect_deg": 205.0},
                {"angle_deg": 21.0, "aspect_deg": 205.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["fall_lines"] == []

    def test_the_aspect_travels_as_a_sector_not_a_degree(self, client: Client) -> None:
        """A bearing per PLACE for the arrows, a sector per segment beside.

        Until SNOW-976 no per-segment aspect was sent: the arrows are a
        bearing per place, and a flat array of degrees would have cost
        the payload the decision doc rejects. The aspect wheel reads
        the ground under the rail cursor on moderate ground too, so
        ``aspects`` now travels — as an eight-sector index, never the
        stored degree, and the marks still carry no aspect field.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 38.0, "aspect_deg": 205.0},
                {"angle_deg": 20.0, "aspect_deg": 92.0},
                {"angle_deg": 3.0, "aspect_deg": 92.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert slope["aspects"] == [5, 2, None]
        assert all("aspect_deg" not in mark for mark in slope["fall_lines"])

    def test_a_never_sampled_route_carries_no_slope_key_and_so_no_marks(
        self, client: Client
    ) -> None:
        """The marks ride INSIDE ``slope``, which is absent when unsampled."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "slope" not in properties

    def test_nothing_is_written_back_to_the_record(self, client: Client) -> None:
        """The derivation is read-only — no threshold ever reaches the row.

        The whole reason the marks are derived rather than stored: a
        stored list would select into ``backfill_route_slope_samples``
        and make re-tuning a walk over the tile origin.
        """
        user = UserFactory.create()
        client.force_login(user)
        record = _slope_record({"angle_deg": 38.0, "aspect_deg": 205.0})
        route = RouteFactory.create(user=user, slope_samples=record)

        client.get(GEOJSON_URL)

        route.refresh_from_db()
        assert route.slope_samples is not None
        assert "fall_lines" not in route.slope_samples
        assert "fall_lines" not in route.slope_samples.get("summary", {})


@pytest.mark.django_db
class TestRoutesGeojsonBanks:
    """The bank angle on a route feature (SNOW-1021).

    A flat per-segment list aligned with ``angles``, whole degrees,
    signed. ``_slope_record`` lays its boundaries out due EAST, so a
    south-facing segment falls away on the skier's right (+) and a
    north-facing one on the left (-).
    """

    def test_banks_align_with_angles_and_keep_their_sign(self, client: Client) -> None:
        """One signed whole degree per segment, null for an unknown."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 38.0, "aspect_deg": 180.0},
                {"unknown": "outside_coverage"},
                {"angle_deg": 38.0, "aspect_deg": 0.0},
                {"angle_deg": 30.0, "aspect_deg": 90.0},
            ),
        )

        slope = client.get(GEOJSON_URL).json()["features"][0]["properties"]["slope"]

        assert len(slope["banks"]) == len(slope["angles"])
        assert slope["banks"] == [38, None, -38, 0]
        assert all(isinstance(bank, int) for bank in slope["banks"] if bank)

    def test_nothing_is_written_back_to_the_record(self, client: Client) -> None:
        """Derived on read, like the fall-line marks — never stored."""
        user = UserFactory.create()
        client.force_login(user)
        record = _slope_record({"angle_deg": 38.0, "aspect_deg": 180.0})
        route = RouteFactory.create(user=user, slope_samples=record)

        client.get(GEOJSON_URL)

        route.refresh_from_db()
        assert route.slope_samples is not None
        assert "banks" not in route.slope_samples
        assert "banks" not in route.slope_samples.get("summary", {})


@pytest.mark.django_db
class TestRoutesGeojsonTerrain:
    """The terrain summary on a route feature (SNOW-961).

    A separate key from ``slope`` and a separate set of states: the
    colouring answers "is this line already painted", the summary answers
    "what does the ground under it amount to".
    """

    def test_a_never_sampled_route_carries_no_terrain_key(self, client: Client) -> None:
        """Nothing looked, so there is nothing to say — not even a gap."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user, slope_samples=None)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "terrain" not in properties

    def test_a_stored_summary_reaches_the_feature(self, client: Client) -> None:
        """The sampler's own figures, not a second count of the same track."""
        user = UserFactory.create()
        client.force_login(user)
        record = _slope_record(
            {"angle_deg": 34.2, "aspect_deg": 105.3},
            {"angle_deg": 41.0, "aspect_deg": 110.0},
        )
        record["summary"] = {
            "sampled_m": 50.0,
            "surveyed_m": 50.0,
            "steep_m": 50.0,
            "bands": {"slope-30": 25.0, "slope-40": 25.0},
            "steepest_deg": 41.0,
        }
        RouteFactory.create(user=user, slope_samples=record)

        terrain = client.get(GEOJSON_URL).json()["features"][0]["properties"]["terrain"]

        assert terrain["steepest_deg"] == 41.0
        assert terrain["steep_m"] == 50.0

    def test_a_record_written_before_the_summary_is_summarised_on_read(
        self, client: Client
    ) -> None:
        """The legacy path, which is what spares a backfill over the origin."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"angle_deg": 34.2, "aspect_deg": 105.3},
                {"angle_deg": 41.0, "aspect_deg": 110.0},
            ),
        )

        terrain = client.get(GEOJSON_URL).json()["features"][0]["properties"]["terrain"]

        assert terrain["steepest_deg"] == 41.0
        # Both segments are at or above 30°, so every surveyed metre is
        # steep — measured from the stored coordinates rather than from
        # boundaries the record no longer carries.
        assert terrain["steep_m"] == terrain["surveyed_m"] > 0

    def test_a_fully_unknown_route_reports_a_walk_with_nothing_surveyed(
        self, client: Client
    ) -> None:
        """The coverage gap, stated — the whole point outside Switzerland."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user,
            slope_samples=_slope_record(
                {"unknown": "outside_coverage"},
                {"unknown": "outside_coverage"},
            ),
        )

        terrain = client.get(GEOJSON_URL).json()["features"][0]["properties"]["terrain"]

        assert terrain["sampled_m"] > 0
        assert terrain["surveyed_m"] == 0
        # No bands and no steepest: a zero here would be a claim about
        # ground nothing measured.
        assert terrain["bands"] == {}
        assert "steepest_deg" not in terrain

    def test_a_malformed_record_carries_no_terrain_key(self, client: Client) -> None:
        """Same refusal the colouring makes, for the same reason."""
        user = UserFactory.create()
        client.force_login(user)
        malformed = _slope_record({"angle_deg": 34.2, "aspect_deg": 105.3})
        malformed["points"] = [[7.4, 46.1]]
        RouteFactory.create(user=user, slope_samples=malformed)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "terrain" not in properties


@pytest.mark.django_db
class TestRoutesGeojsonScoping:
    """Owner scoping — the layer draws the requesting user's routes alone."""

    def test_another_users_routes_are_absent(self, client: Client) -> None:
        """A route belonging to somebody else never reaches this payload."""
        user = UserFactory.create()
        other = UserFactory.create()
        client.force_login(user)
        mine = RouteFactory.create(user=user, name="Mine")
        theirs = RouteFactory.create(user=other, name="Theirs")

        payload = client.get(GEOJSON_URL).json()

        uuids = [f["properties"]["uuid"] for f in payload["features"]]
        assert uuids == [str(mine.uuid)]
        assert str(theirs.uuid) not in uuids


@pytest.mark.django_db
class TestRoutesGeojsonFreshness:
    """Freshness headers follow community_reports_geojson, not favourites."""

    def test_generated_at_is_the_newest_routes_updated_at(self, client: Client) -> None:
        """The client's freshness dot reads the most recent edit, not "now"."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)
        newest = RouteFactory.create(user=user)

        response = client.get(GEOJSON_URL)

        assert response["X-Data-Generated-At"] == newest.updated_at.isoformat(
            timespec="seconds"
        )

    def test_headers_are_present_for_an_empty_set(self, client: Client) -> None:
        """A user with no routes still gets a generated-at, falling back to now."""
        client.force_login(UserFactory.create())

        response = client.get(GEOJSON_URL)

        assert response["X-Data-Generated-At"]
        assert response["X-Data-Max-Age"] == str(DEFAULT_MAX_AGE_SECONDS)

    def test_no_unsafe_after_header(self, client: Client) -> None:
        """A user's own track is not safety-critical data.

        ``unsafe_after=None`` means the client's freshness state saturates
        at "stale" and never escalates to "unsafe" — the same call
        ``community_reports_geojson`` makes, and the reason that endpoint
        rather than ``favourites_geojson`` is the precedent here.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        response = client.get(GEOJSON_URL)

        assert "X-Data-Unsafe-After" not in response


@pytest.mark.django_db
class TestRoutesGeojsonQueryCount:
    """The endpoint stays flat as a user's route count grows."""

    def test_query_count_does_not_grow_with_route_count(self, client: Client) -> None:
        """One route and five routes cost the same number of queries.

        Measured rather than asserted at a literal: the client's session
        and auth lookups are counted too, and pinning their number here
        would make this test fail on an unrelated middleware change. What
        matters is that nothing is per-route.
        """
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        with CaptureQueriesContext(connection) as one_route:
            client.get(GEOJSON_URL)

        RouteFactory.create_batch(4, user=user)

        with CaptureQueriesContext(connection) as five_routes:
            response = client.get(GEOJSON_URL)

        assert len(response.json()["features"]) == 5
        assert len(five_routes) == len(one_route)


@pytest.mark.django_db
class TestRoutesGeojsonSacTour:
    """A saved copy of an SAC tour keeps SAC's facts (SNOW-1303)."""

    def test_a_copy_carries_its_tours_properties(self, client: Client) -> None:
        """Grade, time, guide and which half the line is; no Save to offer."""
        user = UserFactory.create()
        client.force_login(user)
        tour = SkiTourFactory.create(
            grade="AD",
            ascent_time_label="03:30 h",
            urls={"de": "https://www.sac-cas.ch/de/"},
        )
        RouteFactory.create(
            user=user, source=Route.Source.SKI_TOUR, ski_tour_uuid=tour.source_uuid
        )
        RouteFactory.create(user=user)

        features = client.get(GEOJSON_URL).json()["features"]

        sac = [f["properties"].get("sac") for f in features]
        held = [s for s in sac if s]
        assert len(held) == 1
        assert held[0]["tour_uuid"] == str(tour.source_uuid)
        assert held[0]["grade"] == "AD"
        assert held[0]["sac_time"] == "3 h 30"
        assert held[0]["sac_url"] == "https://www.sac-cas.ch/de/"
        assert held[0]["down"] is False

    def _copy_for(self, user: User) -> None:
        """Save a there-and-back SAC copy, 600 m up and down, for ``user``."""
        tour = SkiTourFactory.create(ascent_time_label="04:00 h")
        up = [[7.0, 46.0 + index * 0.002, 1500.0 + index * 60] for index in range(11)]
        points = [*up, *reversed(up[:-1])]
        RouteFactory.create(
            user=user,
            source=Route.Source.SKI_TOUR,
            ski_tour_uuid=tour.source_uuid,
            points=points,
            point_count=len(points),
            slope_samples=None,
            track_render=None,
        )

    def _sac(self, client: Client) -> dict[str, Any]:
        """Return the one copy's ``sac``."""
        features = client.get(GEOJSON_URL).json()["features"]
        sac: dict[str, Any] = next(
            f["properties"]["sac"] for f in features if "sac" in f["properties"]
        )
        return sac

    def test_a_copy_carries_the_readers_own_time(self, client: Client) -> None:
        """SNOW-1651: at M4 up, M10 down, the line takes 2h50m."""
        account = AccountFactory.create(pace_up_munter=Decimal("4.2"))
        client.force_login(account.user)
        self._copy_for(account.user)
        sac = self._sac(client)
        # 8.224 units at 4.2 (1.958 h) + 8.224 at 10 (0.822 h) = 2.78 h.
        assert sac["your_time_s"] == 2 * 3600 + 50 * 60
        assert sac["your_munter"] == 4.2

    def test_no_own_time_on_the_default_pace(self, client: Client) -> None:
        """SNOW-1651: SAC's time alone for a reader with no pace of their own."""
        account = AccountFactory.create()
        client.force_login(account.user)
        self._copy_for(account.user)
        sac = self._sac(client)
        assert "your_time_s" not in sac
        assert sac["sac_time_s"] == 4 * 3600

    def test_a_copy_of_a_tour_since_removed_reads_as_any_route(
        self, client: Client
    ) -> None:
        """No ``sac`` once the sync has dropped the tour."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, source=Route.Source.SKI_TOUR, ski_tour_uuid=uuid4()
        )

        feature = client.get(GEOJSON_URL).json()["features"][0]

        assert "sac" not in feature["properties"]

    def test_the_tours_cost_one_query_however_many_copies(self, client: Client) -> None:
        """One copy and three copies cost the same number of queries."""
        user = UserFactory.create()
        client.force_login(user)

        def copy() -> None:
            tour = SkiTourFactory.create()
            RouteFactory.create(
                user=user, source=Route.Source.SKI_TOUR, ski_tour_uuid=tour.source_uuid
            )

        copy()
        with CaptureQueriesContext(connection) as one:
            client.get(GEOJSON_URL)
        copy()
        copy()
        with CaptureQueriesContext(connection) as three:
            response = client.get(GEOJSON_URL)

        assert sum("sac" in f["properties"] for f in response.json()["features"]) == 3
        assert len(three) == len(one)


# ---------------------------------------------------------------------------
# SNOW-764 — the two widened endpoints
# ---------------------------------------------------------------------------


def _follow(client: Client, token: str) -> None:
    """Follow a share link so the client's session holds its token.

    Through the real redirect rather than by writing the session by hand:
    the whole point of the widening is that a token can only arrive this
    way, and a test that planted one directly would pass even if that
    stopped being true.
    """
    response = client.get(f"/routes/s/{token}/")
    assert response.status_code == 302


@pytest.mark.django_db
class TestRouteListPendingShares:
    """route_list answers for a session holding a followed share."""

    def test_an_anonymous_session_with_nothing_pending_still_gets_403(
        self, client: Client
    ) -> None:
        """The widening is not a general opening — this is every visitor."""
        assert client.get(LIST_URL, **HTMX_HEADERS).status_code == 403

    def test_an_anonymous_session_with_a_pending_share_gets_the_list(
        self, client: Client
    ) -> None:
        """They were sent a route; the panel is where a route is read."""
        share = RouteShareFactory.create(route=RouteFactory.create(name="Col Ferret"))
        _follow(client, share.token)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert "Col Ferret" in response.content.decode()

    def test_a_pending_row_is_marked_as_shared(self, client: Client) -> None:
        """The row says it is not yet theirs before the button does.

        "Shared", one word, since SNOW-1479 ("Shared with you" before).
        """
        share = RouteShareFactory.create()
        _follow(client, share.token)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        content = response.content.decode()
        assert re.search(r"Shared ·\s", content)
        assert "Shared with you" not in content

    def test_a_pending_row_is_keyed_on_the_token_not_the_uuid(
        self, client: Client
    ) -> None:
        """A non-owner is never handed the identifier the owner's endpoints use."""
        route = RouteFactory.create()
        share = RouteShareFactory.create(route=route)
        _follow(client, share.token)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert f"route-share-{share.token}" in content
        assert str(route.uuid) not in content

    def test_a_pending_row_offers_save_and_not_rename_or_remove(
        self, client: Client
    ) -> None:
        """Its one control is the claim; the owner's three would all 404.

        Signed in, because the claim itself is: an anonymous recipient gets
        a sign-in link in that one control's place, since the claim endpoint
        answers them 403 and an HTMX form swallows it. That branch is
        covered by tests/routes/test_share_views.py's
        TestPendingRowClaimControl; what is asserted here is that the OWNER's
        three controls stay away either way.
        """
        client.force_login(UserFactory.create())
        share = RouteShareFactory.create()
        _follow(client, share.token)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert f"/routes/partials/share/{share.token}/claim/" in content
        assert "data-row-rename" not in content
        assert "data-row-remove" not in content

    def test_pending_rows_sort_above_owned_ones(self, client: Client) -> None:
        """The claim is the reason the panel was opened."""
        user = UserFactory.create()
        RouteFactory.create(user=user, name="My own route")
        share = RouteShareFactory.create(route=RouteFactory.create(name="Sent to me"))
        client.force_login(user)
        _follow(client, share.token)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert content.index("Sent to me") < content.index("My own route")

    def test_an_expired_pending_share_drops_out(self, client: Client) -> None:
        """A token that dies between the follow and the read is pruned."""
        share = RouteShareFactory.create()
        _follow(client, share.token)
        share.expires_at = timezone.now() - timedelta(days=1)
        share.save(update_fields=["expires_at", "updated_at"])

        response = client.get(LIST_URL, **HTMX_HEADERS)

        # Nothing pending and nobody signed in — back to the plain 403.
        assert response.status_code == 403

    def test_the_empty_clause_is_silenced_by_a_pending_row(
        self, client: Client
    ) -> None:
        """Saying they have no routes beneath a visible row is a wrong claim."""
        user = UserFactory.create()
        share = RouteShareFactory.create()
        client.force_login(user)
        _follow(client, share.token)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert 'data-testid="route-list-empty"' not in content

    def test_an_owned_row_keeps_its_own_controls_beside_a_pending_one(
        self, client: Client
    ) -> None:
        """The pending row's context must not leak into the owned loop.

        Both rows render through the same partial, and ``pending_share``
        is what switches it. Set once for the pending loop and left in
        scope, it would turn every owned row into a Save button too.
        """
        user = UserFactory.create()
        route = RouteFactory.create(user=user)
        share = RouteShareFactory.create()
        client.force_login(user)
        _follow(client, share.token)

        content = client.get(LIST_URL, **HTMX_HEADERS).content.decode()

        assert f'id="route-{route.uuid}"' in content
        assert "data-row-rename" in content
        assert "data-row-remove" in content

    def test_the_map_variant_renders_pending_rows_too(self, client: Client) -> None:
        """Both surfaces list the same thing; the deep link lands on the map."""
        share = RouteShareFactory.create()
        _follow(client, share.token)

        response = client.get(LIST_URL, **HTMX_HEADERS)

        assert response.status_code == 200
        assert f"route-share-{share.token}" in response.content.decode()


@pytest.mark.django_db
class TestRoutesGeojsonPendingShares:
    """routes_geojson draws a followed share's line."""

    def test_an_anonymous_session_with_nothing_pending_still_gets_403(
        self, client: Client
    ) -> None:
        """Unchanged for every visitor who has not followed a link."""
        assert client.get(GEOJSON_URL).status_code == 403

    def test_a_pending_share_is_drawn(self, client: Client) -> None:
        """The deep link has to land on a map that can show the route."""
        share = RouteShareFactory.create()
        _follow(client, share.token)

        response = client.get(GEOJSON_URL)

        assert response.status_code == 200
        features = response.json()["features"]
        assert len(features) == 1
        assert features[0]["geometry"]["type"] == "LineString"

    def test_a_pending_feature_carries_the_token_and_the_flag(
        self, client: Client
    ) -> None:
        """map.js keys the pending line and its Save CTA off these two."""
        share = RouteShareFactory.create()
        _follow(client, share.token)

        props = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert props["token"] == share.token
        assert props["pending"] is True

    def test_a_pending_feature_carries_no_uuid(self, client: Client) -> None:
        """The owner-scoped endpoints are addressed by uuid; a guest gets none."""
        route = RouteFactory.create()
        share = RouteShareFactory.create(route=route)
        _follow(client, share.token)

        body = client.get(GEOJSON_URL)
        props = body.json()["features"][0]["properties"]

        assert "uuid" not in props
        assert str(route.uuid) not in body.content.decode()

    def test_a_pending_feature_carries_the_same_display_fields(
        self, client: Client
    ) -> None:
        """One route reads the same whoever is looking at it."""
        route = RouteFactory.create(name="Col Ferret", distance_m=8200.0)
        share = RouteShareFactory.create(route=route)
        _follow(client, share.token)

        props = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert props["name"] == "Col Ferret"
        assert props["distance_m"] == 8200.0
        assert props["ascent_m"] == route.ascent_m
        assert props["descent_m"] == route.descent_m
        assert props["bounds"] == route.bounds
        # SNOW-1568: no route carries time, owned or pending.
        assert "duration_s" not in props

    def test_a_shared_skied_route_carries_no_trip_link(self, client: Client) -> None:
        """SNOW-1568: the trip is the sharer's; the recipient gets no uuid."""
        route = RouteFactory.create(skied=True)
        share = RouteShareFactory.create(route=route)
        _follow(client, share.token)

        props = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "skied_on_trip" not in props

    def test_a_shared_skied_route_reads_as_its_source(self, client: Client) -> None:
        """The sharer's trip day is the owner's alone; the recipient sees "Uploaded"."""
        route = RouteFactory.create(skied=True)
        share = RouteShareFactory.create(route=route)
        _follow(client, share.token)

        props = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert route.skied_on_trip is not None
        assert props["provenance"] == {"kind": "uploaded"}

    def test_owned_features_still_carry_a_uuid_and_no_flag(
        self, client: Client
    ) -> None:
        """The owned branch is untouched by the widening."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user)
        client.force_login(user)

        props = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert props["uuid"] == str(route.uuid)
        assert "token" not in props
        assert "pending" not in props

    def test_owned_and_pending_features_arrive_together(self, client: Client) -> None:
        """A signed-in recipient sees both their own lines and the sent one."""
        user = UserFactory.create()
        RouteFactory.create(user=user)
        share = RouteShareFactory.create()
        client.force_login(user)
        _follow(client, share.token)

        features = client.get(GEOJSON_URL).json()["features"]

        assert len(features) == 2

    def test_the_payload_is_still_private_and_not_stored(self, client: Client) -> None:
        """It varied per user; it now varies per session too, needing the same."""
        share = RouteShareFactory.create()
        _follow(client, share.token)

        response = client.get(GEOJSON_URL)

        assert "private" in response["Cache-Control"]
        assert "no-store" in response["Cache-Control"]


# ---------------------------------------------------------------------------
# routes:terrain (SNOW-1146)
# ---------------------------------------------------------------------------


def _terrain_url(uuid: object) -> str:
    """Return the owner-scoped terrain rows URL for a route uuid."""
    return f"/routes/{uuid}/terrain.json"


@pytest.mark.django_db
class TestRouteTerrain:
    """The route panel's terrain data, the owner's own rows only."""

    def test_anonymous_gets_403_json(self, client: Client) -> None:
        """An anonymous caller is refused, as routes.geojson refuses one."""
        route = RouteFactory.create()

        response = client.get(_terrain_url(route.uuid))

        assert response.status_code == 403
        assert response.json() == {"error": "authentication_required"}

    def test_another_users_route_is_404(self, client: Client) -> None:
        """A route the caller does not own is not found, staff included."""
        route = RouteFactory.create(
            points=DRIFTING_TRACK, slope_samples=drifting_track_record()
        )
        client.force_login(UserFactory.create(is_staff=True))

        response = client.get(_terrain_url(route.uuid))

        assert response.status_code == 404

    def test_an_unknown_route_is_404(self, client: Client) -> None:
        """A uuid that names no route is not found."""
        client.force_login(UserFactory.create())

        response = client.get(_terrain_url(uuid4()))

        assert response.status_code == 404

    def test_the_owner_gets_the_terrain_detail_rows(self, client: Client) -> None:
        """The rows are terrain_detail's own, so the staff page cannot disagree."""
        user = UserFactory.create()
        route = RouteFactory.create(
            user=user, points=DRIFTING_TRACK, slope_samples=drifting_track_record()
        )
        client.force_login(user)

        response = client.get(_terrain_url(route.uuid))

        assert response.status_code == 200
        rows = response.json()["rows"]
        assert rows == json.loads(
            json.dumps(terrain_detail(route.slope_samples, route.points))
        )
        assert rows
        assert "aspect_deg" in rows[0]

    def test_an_unsampled_route_has_no_rows(self, client: Client) -> None:
        """A route never sampled answers an empty list, not an error."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user, slope_samples=None)
        client.force_login(user)

        response = client.get(_terrain_url(route.uuid))

        assert response.json() == {"rows": []}

    def test_response_is_private_and_no_store(self, client: Client) -> None:
        """Per-user data must never be held by an intermediate cache."""
        user = UserFactory.create()
        route = RouteFactory.create(user=user)
        client.force_login(user)

        response = client.get(_terrain_url(route.uuid))

        assert "private" in response["Cache-Control"]
        assert "no-store" in response["Cache-Control"]


def _ridden_line() -> list[list[Any]]:
    """Return a timed line north, a point every 100 m and 30 s, climbing."""
    return [[7.0, 46.0 + k * 0.0009, 1500.0 + 50 * k, 30 * k] for k in range(11)]


def _ride_timing(*, checked: bool) -> dict[str, Any]:
    """Return a timing record with one ride, 60 s to 240 s."""
    return {
        "v": 1,
        "pauses": [],
        "gaps": [],
        "paused_s": 0,
        "lifts": [[60, 240, "gondola" if checked else None]],
        "lifts_checked": checked,
    }


@pytest.mark.django_db
class TestRoutesGeojsonLifts:
    """A recorded route's lift rides on the feed (SNOW-994)."""

    def test_a_ridden_route_carries_its_lift_ranges(self, client: Client) -> None:
        """The render's ranges, and nothing pending once the kind is in."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, points=_ridden_line(), timing=_ride_timing(checked=True)
        )

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["lift_ranges"] == [
            {
                "i": 1,
                "from": 8,
                "to": 31,
                "point_from": 2,
                "point_to": 8,
                "kind": "gondola",
                "duration_s": 180,
            }
        ]
        assert "lifts_pending" not in properties

    def test_a_ride_waiting_for_its_kind_is_pending(self, client: Client) -> None:
        """The map refetches until the lookup has run."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(
            user=user, points=_ridden_line(), timing=_ride_timing(checked=False)
        )

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert properties["lifts_pending"] is True
        assert properties["lift_ranges"][0]["kind"] is None

    def test_an_untimed_route_carries_neither(self, client: Client) -> None:
        """No clock, no ride, nothing pending."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        properties = client.get(GEOJSON_URL).json()["features"][0]["properties"]

        assert "lift_ranges" not in properties
        assert "lifts_pending" not in properties


# ---------------------------------------------------------------------------
# SNOW-1731: every line, on the map and under Planned, Recorded and Other
# ---------------------------------------------------------------------------


def _owned_feature(client: Client, route: Route) -> dict[str, Any]:
    """Return one owned route's Feature from the routes feed."""
    features = client.get(GEOJSON_URL).json()["features"]
    feature: dict[str, Any] = next(
        f for f in features if f["properties"].get("uuid") == str(route.uuid)
    )
    return feature


@pytest.mark.django_db
class TestRoutesGeojsonPlanned:
    """``planned``: a Planned trip of the reader's was planned from the route."""

    def test_a_route_a_plan_was_made_from_is_planned(self, client: Client) -> None:
        """The plan draws its own line, so the route is kept off at rest."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        TripFactory.create(created_by=user, route=route)

        assert _owned_feature(client, route)["properties"]["planned"] is True

    def test_a_recorded_trip_does_not_hide_its_route(self, client: Client) -> None:
        """A trip with a recording draws the recording, not the plan."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        TripFactory.create(
            created_by=user,
            route=route,
            started_at=datetime(2026, 3, 14, 8, 0, tzinfo=UTC),
        )

        assert _owned_feature(client, route)["properties"]["planned"] is False

    def test_a_deleted_plan_gives_the_route_back(self, client: Client) -> None:
        """It returns when no planned trip uses it."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        TripFactory.create(created_by=user, route=route).delete()

        assert _owned_feature(client, route)["properties"]["planned"] is False

    def test_a_trip_the_reader_is_not_on_does_not_count(self, client: Client) -> None:
        """Only the reader's own Planned trips hide a route."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)
        TripFactory.create(created_by=UserFactory.create(), route=route)

        assert _owned_feature(client, route)["properties"]["planned"] is False

    def test_the_query_count_does_not_grow_with_plans(self, client: Client) -> None:
        """One query for the planned-from routes, however many plans."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user, route=RouteFactory.create(user=user))
        with CaptureQueriesContext(connection) as one:
            client.get(GEOJSON_URL)

        for _ in range(3):
            TripFactory.create(created_by=user, route=RouteFactory.create(user=user))
        with CaptureQueriesContext(connection) as four:
            client.get(GEOJSON_URL)

        assert len(four) == len(one)


@pytest.mark.django_db
class TestRouteListLines:
    """Saved → Routes: every line under Planned, Recorded and Other."""

    def _body(self, client: Client) -> str:
        """Return the list's HTML for the signed-in client."""
        response = client.get(MAP_LIST_URL, **HTMX_HEADERS)
        assert response.status_code == 200
        return response.content.decode()

    def test_the_headings_are_in_order(self, client: Client) -> None:
        """Planned, then Recorded, then Other."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user, name="Dawn patrol")
        TripFactory.create(created_by=user, tour=True, name="Verbier day")
        RouteFactory.create(user=user, name="Mont Fort")

        body = self._body(client)

        order = [
            body.index('data-testid="route-list-section-planned"'),
            body.index('data-testid="route-list-section-recorded"'),
            body.index('data-testid="route-list-section-other"'),
        ]
        assert order == sorted(order)
        assert body.index("Dawn patrol") < body.index("Verbier day")
        assert body.index("Verbier day") < body.index("Mont Fort")

    def test_an_empty_heading_is_omitted(self, client: Client) -> None:
        """A reader with routes alone sees Other and nothing else."""
        user = UserFactory.create()
        client.force_login(user)
        RouteFactory.create(user=user)

        body = self._body(client)

        assert "route-list-section-other" in body
        assert "route-list-section-planned" not in body
        assert "route-list-section-recorded" not in body

    def test_each_row_leads_with_its_lines_sample(self, client: Client) -> None:
        """The sample names the line by how the map draws it."""
        user = UserFactory.create()
        client.force_login(user)
        plan = TripFactory.create(created_by=user)
        tour = TripFactory.create(created_by=user, tour=True)
        route = RouteFactory.create(user=user)

        body = self._body(client)

        for row_id, kind in (
            (f"route-trip-{plan.uuid}", "planned"),
            (f"route-trip-{tour.uuid}", "recorded"),
            (f"route-{route.uuid}", "other"),
        ):
            row = body[body.index(f'id="{row_id}"') :]
            assert row.index(f'data-line-sample="{kind}"') < row.index("</li>")

    def test_a_trip_row_opens_the_trip(self, client: Client) -> None:
        """Its name frames the line and names the trip to open; no menu."""
        user = UserFactory.create()
        client.force_login(user)
        trip = TripFactory.create(created_by=user, name="Dawn patrol")

        body = self._body(client)

        row = body[body.index(f'id="route-trip-{trip.uuid}"') :]
        row = row[: row.index("</li>")]
        assert f'data-trip-open="{trip.uuid}"' in row
        assert "data-row-focus=" in row
        assert "data-overflow-menu" not in row

    def test_a_trip_row_shares_its_line_with_a_bare_icon(self, client: Client) -> None:
        """SNOW-1733: one action, Share line, for anyone on the trip."""
        user = UserFactory.create()
        client.force_login(user)
        trip = TripFactory.create(name="Their plan")
        trip.participants.create(user=user)

        body = self._body(client)

        row = body[body.index(f'id="route-trip-{trip.uuid}"') :]
        row = row[: row.index("</li>")]
        assert f'data-line-share-url="/l/trip/{trip.uuid}/share/"' in row
        assert 'data-share-title="Their plan"' in row
        assert 'aria-label="Share the line of Their plan"' in row
        assert '<span class="flex shrink-0 items-center">' in row

    def test_a_recorded_trip_row_has_no_action(self, client: Client) -> None:
        """SNOW-1743: a recorded day is not shared: no icon, no empty slot."""
        user = UserFactory.create()
        client.force_login(user)
        tour = TripFactory.create(created_by=user, tour=True)

        body = self._body(client)

        row = body[body.index(f'id="route-trip-{tour.uuid}"') :]
        row = row[: row.index("</li>")]
        assert "data-line-share-url" not in row
        assert '<span class="flex shrink-0 items-center">' not in row

    def test_a_saved_part_is_listed_under_other_with_its_actions(
        self, client: Client
    ) -> None:
        """SNOW-1743: Save as line's route reads as Other, and shares."""
        user = UserFactory.create()
        client.force_login(user)
        part = RouteFactory.create(
            user=user,
            source=Route.Source.RECORDING_PART,
            started_at=None,
            finished_at=None,
            gpx_element="",
        )

        body = self._body(client)

        row = body[body.index(f'id="route-{part.uuid}"') :]
        assert row.index('data-line-sample="other"') < row.index("</li>")
        assert f'data-route-share="{part.uuid}"' in body
        assert f'data-route-rename="{part.uuid}"' in body
        assert f"/routes/partials/{part.uuid}/delete/" in body
        assert f'data-open-route="{part.uuid}"' not in body

    def test_a_route_row_opens_the_route(self, client: Client) -> None:
        """A press opens its sheet as well as framing it."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user)

        body = self._body(client)

        assert f'data-route-open="{route.uuid}"' in body

    def test_planned_is_soonest_first_and_recorded_newest_first(
        self, client: Client
    ) -> None:
        """An agenda reads forwards, a history backwards."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user, name="Later plan", date=date(2026, 4, 2))
        TripFactory.create(created_by=user, name="Sooner plan", date=date(2026, 4, 1))
        TripFactory.create(
            created_by=user, tour=True, name="Older day", date=date(2026, 1, 1)
        )
        TripFactory.create(
            created_by=user, tour=True, name="Newer day", date=date(2026, 2, 1)
        )

        body = self._body(client)

        assert body.index("Sooner plan") < body.index("Later plan")
        assert body.index("Newer day") < body.index("Older day")

    def test_a_planned_from_route_is_not_listed_under_other(
        self, client: Client
    ) -> None:
        """The plan is the line; listing the route as well would list it twice."""
        user = UserFactory.create()
        client.force_login(user)
        route = RouteFactory.create(user=user, name="Planned from")
        kept = RouteFactory.create(user=user, name="No plan")
        TripFactory.create(created_by=user, route=route, name="The plan")

        body = self._body(client)

        assert f'id="route-{route.uuid}"' not in body
        assert f'id="route-{kept.uuid}"' in body
        assert "The plan" in body

    def test_a_joined_trip_is_listed(self, client: Client) -> None:
        """Trips you joined count."""
        user = UserFactory.create()
        client.force_login(user)
        trip = TripFactory.create(name="Their plan")
        trip.participants.create(user=user)

        assert "Their plan" in self._body(client)

    def test_a_planned_row_says_its_day_time_and_figures(self, client: Client) -> None:
        """Its day, meeting time and figures, from the trip's snapshot."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user)

        body = self._body(client)

        assert re.search(r"Sat 14 Mar · 07:30 · 2\.5km · \d+m ↑", body)

    def test_a_recorded_row_says_its_day_figures_and_length(
        self, client: Client
    ) -> None:
        """The day, the figures and the day's length, "2h00m"."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user, tour=True)

        body = self._body(client)

        assert re.search(r"Fri 13 Mar · 2\.5km · \d+m ↑ · 2h00m", body)

    def test_pending_rows_stay_above_the_headings(self, client: Client) -> None:
        """A share sent to the reader leads the list, as it did."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user)
        share = RouteShareFactory.create(route=RouteFactory.create(name="Sent"))
        _follow(client, share.token)

        body = self._body(client)

        assert body.index(f'id="route-share-{share.token}"') < body.index(
            "route-list-section-planned"
        )

    def test_a_reader_with_trips_alone_gets_no_empty_clause(
        self, client: Client
    ) -> None:
        """A trip is a line, so the list is not empty."""
        user = UserFactory.create()
        client.force_login(user)
        TripFactory.create(created_by=user)

        assert 'data-testid="route-list-empty"' not in self._body(client)


@pytest.mark.django_db
class TestRoutesGeojsonBreaks:
    """SNOW-1732: a kept line with gaps carries ``breaks`` on its Feature."""

    def test_a_gapped_route_carries_its_breaks(self, client: Client) -> None:
        """The render's vertex indices; the geometry is the render's."""
        route = RouteFactory.create(
            points=[[7.0, 46.0 + index * 0.001, 1000.0] for index in range(11)],
            point_count=11,
        )
        with patch("apps.routes.services.edits.enqueue_route_slope_sampling"):
            edit_route(route.user, route.uuid, kept=[[0.0, 250.0], [550.0, 1000.0]])
        route.refresh_from_db()
        client.force_login(route.user)

        feature = client.get(GEOJSON_URL).json()["features"][0]

        render = route.track_render or {}
        assert feature["properties"]["breaks"] == render["breaks"]
        assert feature["geometry"]["coordinates"] == render["geometry"]

    def test_a_whole_route_has_no_key(self, client: Client) -> None:
        """A line with no gap is drawn as it always was."""
        route = RouteFactory.create()
        client.force_login(route.user)

        feature = client.get(GEOJSON_URL).json()["features"][0]

        assert "breaks" not in feature["properties"]
