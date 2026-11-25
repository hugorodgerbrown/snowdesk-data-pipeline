"""
tests/trips/test_trip_notes_views.py — Trip notes and Upload GPX (SNOW-1563).

apps/trips/views.py:

trip_notes:
  GET and POST are 400 on a plain request, 403 for a participant and for a
    plan whose day has not come, 404 off the roster, and 200 on the day
    and for a tour;
  GET renders the sheet — Notes, the trip's observations, + Add
    observation, Upload GPX, Cancel and Submit;
  POST closes a plan with nothing filled in, keeps a tour closed, and
    refuses notes over the limit.

trip_upload: no file 400, over the limit 413, not GPX 400, a timed and an
  untimed file 200 with ``HX-Trigger: trip-line-changed``, a future plan
  403, a participant 403.

The plan's Add trip notes: the route Feature's ``urls`` carry notes and
  upload from the plan's day and not before; the Trips row's menu leads
  with Add trip notes and Upload GPX from the day, in the plan's order and
  the tour's.

The tour panel: the tour's Feature lists each observation filed for it,
  with its notes.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.observations.models import FieldObservation
from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from tests.factories import (
    FieldObservationFactory,
    LocationFactory,
    TripFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
_WALK = "apps.trips.services.slope._worker_sample_trip_slopes"
_FIXTURES = Path(__file__).parent.parent / "routes" / "fixtures"


def _today() -> datetime.date:
    """Return today in Switzerland, the day a plan's notes open on."""
    return timezone.localdate(timezone=ZoneInfo("Europe/Zurich"))


def _plan(days: int = 0, **fields: Any) -> Trip:
    """Return a plan dated ``days`` from today."""
    return TripFactory.create(date=_today() + datetime.timedelta(days=days), **fields)


def _upload(name: str) -> SimpleUploadedFile:
    """Return a fixture GPX as an upload."""
    return SimpleUploadedFile(
        name, (_FIXTURES / name).read_bytes(), content_type="application/gpx+xml"
    )


def _notes_url(trip: Trip) -> str:
    """Return trips:notes for a trip."""
    return reverse("trips:notes", args=[trip.uuid])


def _upload_url(trip: Trip) -> str:
    """Return trips:upload for a trip."""
    return reverse("trips:upload", args=[trip.uuid])


def _feature(client: Client, trip: Trip) -> dict[str, Any]:
    """Return the route Feature's properties of a trip's collection."""
    response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))
    assert response.status_code == 200
    props: dict[str, Any] = response.json()["features"][0]["properties"]
    return props


def _menu_labels(html: str) -> list[str]:
    """Return the Trips row menu's item labels, in order."""
    labels = re.findall(
        r'role="menuitem"[^>]*>(.*?)</(?:a|button)>', html, flags=re.DOTALL
    )
    return [re.sub(r"<[^>]+>|\s+", " ", label).strip() for label in labels]


class TestTripNotesAccess:
    """Who may open and submit the Trip notes sheet, and when."""

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_a_plain_request_is_400(self, client: Client, method: str) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        response = getattr(client, method)(_notes_url(plan))
        assert response.status_code == 400

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_a_participant_is_403(self, client: Client, method: str) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        response = getattr(client, method)(_notes_url(plan), **_HTMX)
        assert response.status_code == 403

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_a_stranger_is_404(self, client: Client, method: str) -> None:
        plan = _plan()
        client.force_login(UserFactory.create())
        response = getattr(client, method)(_notes_url(plan), **_HTMX)
        assert response.status_code == 404

    def test_anonymous_is_403(self, client: Client) -> None:
        response = client.get(_notes_url(_plan()), **_HTMX)
        assert response.status_code == 403

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_a_future_plan_is_403(self, client: Client, method: str) -> None:
        plan = _plan(days=1)
        client.force_login(plan.created_by)
        response = getattr(client, method)(_notes_url(plan), **_HTMX)
        assert response.status_code == 403
        plan.refresh_from_db()
        assert plan.closed_at is None

    @pytest.mark.parametrize("days", [0, -3])
    def test_on_and_after_the_day_is_200(self, client: Client, days: int) -> None:
        plan = _plan(days=days)
        client.force_login(plan.created_by)
        assert client.get(_notes_url(plan), **_HTMX).status_code == 200

    def test_a_tour_is_200(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)
        assert client.get(_notes_url(tour), **_HTMX).status_code == 200


class TestTripNotesSheet:
    """The sheet trips:notes renders."""

    def test_it_holds_notes_observations_and_upload(self, client: Client) -> None:
        plan = _plan(notes="Good snow")
        FieldObservationFactory.create(
            trip=plan,
            observation_type=FieldObservation.OBSERVATION_TYPE.WIND_SLAB,
            location=LocationFactory.create(anonymous=True, elevation_m=3050.0),
        )
        client.force_login(plan.created_by)

        html = client.get(_notes_url(plan), **_HTMX).content.decode()

        assert "Good snow</textarea>" in html
        assert "Fresh wind slab · 3,050 m" in html
        assert "+ Add observation" in html
        assert "Upload GPX" in html
        assert 'hx-encoding="multipart/form-data"' in html
        assert "Cancel" in html
        assert "Submit" in html
        assert f'hx-post="{_notes_url(plan)}"' in html
        # The box the placing step frames for + Add observation.
        bounds = ",".join(str(value) for value in plan.bounds)
        assert f'data-trip-bounds="{bounds}"' in html


class TestTripNotesSubmit:
    """POST trips:notes, Submit."""

    def test_empty_notes_close_a_plan(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": ""}, **_HTMX)

        assert response.status_code == 200
        trigger = json.loads(response["HX-Trigger"])
        assert trigger == {"trip-notes-saved": {"trip": str(plan.uuid)}}
        plan.refresh_from_db()
        assert plan.closed_at is not None
        assert plan.is_tour

    def test_a_tour_keeps_its_close(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        closed_at = tour.closed_at
        client.force_login(tour.created_by)

        client.post(_notes_url(tour), {"notes": "Windy"}, **_HTMX)

        tour.refresh_from_db()
        assert tour.notes == "Windy"
        assert tour.closed_at == closed_at

    def test_notes_over_the_limit_are_400(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": "x" * 5001}, **_HTMX)

        assert response.status_code == 400
        plan.refresh_from_db()
        assert plan.closed_at is None


class TestTripUpload:
    """POST trips:upload, Upload GPX."""

    def test_a_plain_request_is_400(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        response = client.post(_upload_url(plan), {"file": _upload("single_track.gpx")})
        assert response.status_code == 400

    def test_no_file_is_400(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        assert client.post(_upload_url(plan), {}, **_HTMX).status_code == 400

    def test_over_the_limit_is_413(self, client: Client, settings: Any) -> None:
        settings.ROUTE_UPLOAD_MAX_BYTES = 10
        plan = _plan()
        client.force_login(plan.created_by)
        response = client.post(
            _upload_url(plan), {"file": _upload("single_track.gpx")}, **_HTMX
        )
        assert response.status_code == 413

    def test_a_malformed_file_is_400(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        response = client.post(
            _upload_url(plan), {"file": _upload("malformed.gpx")}, **_HTMX
        )
        assert response.status_code == 400

    @pytest.mark.parametrize(
        ("name", "timed"), [("timed_track.gpx", True), ("single_track.gpx", False)]
    )
    def test_a_file_replaces_the_line(
        self, client: Client, name: str, timed: bool
    ) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        with patch(_WALK):
            response = client.post(_upload_url(plan), {"file": _upload(name)}, **_HTMX)

        assert response.status_code == 200
        assert json.loads(response["HX-Trigger"]) == {
            "trip-line-changed": {"trip": str(plan.uuid)}
        }
        assert f"The line now comes from {name}." in response.content.decode()
        plan.refresh_from_db()
        assert (plan.started_at is not None) is timed
        assert plan.closed_at is None

    def test_a_future_plan_is_403(self, client: Client) -> None:
        plan = _plan(days=1)
        client.force_login(plan.created_by)
        response = client.post(
            _upload_url(plan), {"file": _upload("single_track.gpx")}, **_HTMX
        )
        assert response.status_code == 403

    def test_a_participant_is_403(self, client: Client) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        response = client.post(
            _upload_url(plan), {"file": _upload("single_track.gpx")}, **_HTMX
        )
        assert response.status_code == 403


class TestAddTripNotes:
    """Where Add trip notes shows: the route panel's and the Trips row's."""

    def test_the_feature_carries_it_from_the_day(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        urls = _feature(client, plan)["urls"]

        assert urls == {"notes": _notes_url(plan), "upload": _upload_url(plan)}

    def test_not_before_the_day(self, client: Client) -> None:
        plan = _plan(days=1)
        client.force_login(plan.created_by)
        assert "urls" not in _feature(client, plan)

    def test_not_for_a_participant(self, client: Client) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        assert "urls" not in _feature(client, plan)

    def test_a_tours_urls_gain_them(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        urls = _feature(client, tour)["urls"]

        assert urls["notes"] == _notes_url(tour)
        assert urls["upload"] == _upload_url(tour)
        assert "edit" in urls

    def _rows(self, client: Client) -> str:
        """Return the Trips rows' HTML."""
        response = client.get(reverse("trips:panel_list"), **_HTMX)
        assert response.status_code == 200
        return response.content.decode()

    def test_the_plan_menus_order_from_the_day(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        assert _menu_labels(self._rows(client)) == [
            "Add trip notes",
            "Upload GPX",
            "Share",
            "Rename",
            "Delete",
        ]

    def test_the_plan_menu_before_the_day(self, client: Client) -> None:
        plan = _plan(days=1)
        client.force_login(plan.created_by)

        html = self._rows(client)

        assert _menu_labels(html) == ["Share", "Rename", "Delete"]
        assert "Add trip notes" not in html

    def test_the_tour_menus_order(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        assert _menu_labels(self._rows(client)) == [
            "Edit trip notes",
            "Upload GPX",
            "Plan a trip",
            "Share",
            "Edit route",
            "Rename",
            "Delete",
        ]


class TestTheTourPanel:
    """A tour's Feature lists what was filed for it."""

    def test_it_lists_each_observation(self, client: Client) -> None:
        tour = TripFactory.create(tour=True, notes="Deep and cold")
        first = FieldObservationFactory.create(
            trip=tour,
            observation_type=FieldObservation.OBSERVATION_TYPE.WIND_SLAB,
            location=LocationFactory.create(anonymous=True, elevation_m=3050.0),
            observed_at=datetime.datetime(2026, 3, 13, 9, 30, tzinfo=datetime.UTC),
        )
        FieldObservationFactory.create(
            trip=tour,
            observation_type=FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            location=LocationFactory.create(anonymous=True, elevation_m=None),
            observed_at=datetime.datetime(2026, 3, 13, 10, 30, tzinfo=datetime.UTC),
        )
        FieldObservationFactory.create()  # not on the tour
        client.force_login(tour.created_by)

        props = _feature(client, tour)

        assert props["notes"] == "Deep and cold"
        assert [row["label"] for row in props["observations"]] == [
            "Fresh wind slab · 3,050 m",
            FieldObservation.OBSERVATION_TYPE.WHUMPFING.label,
        ]
        assert props["observations"][0]["latitude"] == first.location.latitude

    def test_a_link_holder_sees_neither(self, client: Client) -> None:
        tour = TripFactory.create(
            tour=True,
            notes="Deep and cold",
            share_token="tok123",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )
        FieldObservationFactory.create(trip=tour)

        response = client.get(reverse("trips:share_route_geojson", args=["tok123"]))

        props = response.json()["features"][0]["properties"]
        assert "notes" not in props
        assert "observations" not in props


class TestTheSheetOnTheMap:
    """The map page carries the Trip notes sheet, a form panel."""

    def test_it_is_an_empty_form_panel(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        html = client.get(reverse("public:map")).content.decode()

        tag = re.search(r'<[^>]*id="trip-notes-sheet"[^>]*>', html)
        assert tag is not None
        assert "data-detents" not in tag.group(0)
        assert 'data-string="notes-failed"' in html
