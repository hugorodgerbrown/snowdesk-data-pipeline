"""
tests/trips/test_trip_notes_views.py — Trip notes and Upload GPX (SNOW-1563).

apps/trips/views.py:

No date gate (Hugo, 2026-11-26): every trip of the organiser's, plan or
tour, past or future, takes notes and a GPX.

trip_notes:
  GET and POST are 400 on a plain request, 403 for a participant, 404 off
    the roster, and 200 for a plan on any day and for a tour, a future
    plan's notes making it a trip;
  GET renders the sheet — Notes, the trip's observations, + Add
    observation, Upload GPX, Cancel and Save, and no Submit (SNOW-1569);
  POST saves the notes with ``HX-Trigger: trip-notes-saved``, makes a plan
    a trip only when the notes are not blank, keeps a recorded trip a
    trip, and refuses notes over the limit.

No date gate on a PAST plan with nothing added (SNOW-1569): it stays a
  plan, and notes, one observation or a timed GPX each make it a trip.

trip_upload: no file 400, over the limit 413, not GPX 400, a timed and an
  untimed file 200 with ``HX-Trigger: trip-line-changed``; a timed file
  makes a future plan a tour, listed under Tours with ``trip_kind`` tour,
  an untimed one leaves it a plan; a participant 403.

The trip's actions: the route Feature's ``urls`` carry notes and upload
  for the organiser on any day, and ``trip_uuid`` for everyone on the trip,
  not for a link-holder; the Trips row leads with Add observation, then
  the organiser's Add trip notes and Upload GPX, in the plan's order and
  the tour's; a participant's tour is a "…" of Add observation and Plan a
  trip, and a participant's plan a "…" of View on the map and Add
  observation (SNOW-1570), every menu led by View on the map.

The trip panel: a tour's and a plan's Feature list each observation filed
  for it, with its notes.

Page mode, ``?page=1`` (SNOW-1570), from the trip's own page: trip_notes's
  GET answers the in-page form and its POST HX-Redirect to the page;
  trip_upload's POST answers HX-Redirect to the page; both are 403 for a
  participant and 400 without HTMX.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.observations.models import FieldObservation
from apps.observations.services.observations import create_observations
from apps.trips.models import Trip
from apps.trips.services.line_links import share_trip_line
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


def _plan(days: int = 0, **fields: Any) -> Trip:
    """Return a plan dated ``days`` from today."""
    day = timezone.localdate() + datetime.timedelta(days=days)
    return TripFactory.create(date=day, **fields)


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

    @pytest.mark.parametrize("days", [30, 0, -3])
    def test_a_plan_on_any_day_is_200(self, client: Client, days: int) -> None:
        plan = _plan(days=days)
        client.force_login(plan.created_by)
        assert client.get(_notes_url(plan), **_HTMX).status_code == 200

    def test_a_future_plans_notes_make_it_a_trip(self, client: Client) -> None:
        plan = _plan(days=30)
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": "Early"}, **_HTMX)

        assert response.status_code == 200
        plan.refresh_from_db()
        assert plan.has_happened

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
        assert ">Save<" in re.sub(r"\s+", "", html)
        assert "Submit" not in html
        assert f'hx-post="{_notes_url(plan)}"' in html
        # The box the placing step frames for + Add observation.
        bounds = ",".join(str(value) for value in plan.bounds)
        assert f'data-trip-bounds="{bounds}"' in html


class TestTripNotesSave:
    """POST trips:notes, Save (SNOW-1569)."""

    def test_notes_make_a_plan_a_trip(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": "Windy"}, **_HTMX)

        assert response.status_code == 200
        trigger = json.loads(response["HX-Trigger"])
        assert trigger == {"trip-notes-saved": {"trip": str(plan.uuid)}}
        plan.refresh_from_db()
        assert plan.notes == "Windy"
        assert plan.has_happened

    def test_empty_notes_leave_a_plan_a_plan(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": ""}, **_HTMX)

        assert response.status_code == 200
        assert "trip-notes-saved" in json.loads(response["HX-Trigger"])
        plan.refresh_from_db()
        assert plan.has_happened is False

    def test_a_recorded_trip_stays_a_trip(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        client.post(_notes_url(tour), {"notes": "Windy"}, **_HTMX)
        tour.refresh_from_db()
        assert tour.notes == "Windy"
        assert tour.has_happened

        client.post(_notes_url(tour), {"notes": ""}, **_HTMX)
        tour.refresh_from_db()
        assert tour.has_happened

    def test_notes_over_the_limit_are_400(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(_notes_url(plan), {"notes": "x" * 5001}, **_HTMX)

        assert response.status_code == 400
        plan.refresh_from_db()
        assert plan.notes == ""
        assert plan.has_happened is False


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
        # A recording makes the plan a trip; a line alone leaves it a plan.
        assert plan.has_happened is timed

    def test_a_timed_file_lists_a_future_plan_as_earlier(self, client: Client) -> None:
        """The recording re-dates the plan to the day it was skied."""
        plan = _plan(days=30)
        client.force_login(plan.created_by)

        with patch(_WALK):
            client.post(
                _upload_url(plan), {"file": _upload("timed_track.gpx")}, **_HTMX
            )

        assert _feature(client, plan)["trip_kind"] == "tour"
        html = client.get(reverse("trips:panel_list"), **_HTMX).content.decode()
        assert 'data-testid="trip-panel-upcoming"' not in html
        earlier = html.split('data-testid="trip-panel-earlier"')[1]
        assert str(plan.uuid) in earlier

    def test_an_untimed_file_keeps_a_future_plan_a_plan(self, client: Client) -> None:
        plan = _plan(days=30)
        client.force_login(plan.created_by)

        with patch(_WALK):
            client.post(
                _upload_url(plan), {"file": _upload("single_track.gpx")}, **_HTMX
            )

        assert "trip_kind" not in _feature(client, plan)
        html = client.get(reverse("trips:panel_list"), **_HTMX).content.decode()
        assert 'data-testid="trip-panel-earlier"' not in html

    def test_a_participant_is_403(self, client: Client) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        response = client.post(
            _upload_url(plan), {"file": _upload("single_track.gpx")}, **_HTMX
        )
        assert response.status_code == 403


class TestTheTripsActions:
    """Where each trip action shows: the route panel's and the Trips row's."""

    @pytest.mark.parametrize("days", [30, 0, -3])
    def test_the_feature_carries_notes_on_any_day(
        self, client: Client, days: int
    ) -> None:
        plan = _plan(days=days)
        client.force_login(plan.created_by)

        props = _feature(client, plan)

        assert props["urls"] == {"notes": _notes_url(plan), "upload": _upload_url(plan)}
        assert props["trip_uuid"] == str(plan.uuid)

    def test_a_participant_has_the_trip_but_no_notes(self, client: Client) -> None:
        plan = _plan(days=30)
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)

        props = _feature(client, plan)

        assert "urls" not in props
        # What the panel's Add observation files for and frames.
        assert props["trip_uuid"] == str(plan.uuid)
        assert props["bounds"] == plan.bounds

    def test_anyone_on_it_gets_share_line(self, client: Client) -> None:
        """SNOW-1733: Share line and Stop sharing, and whether it is live."""
        plan = _plan(days=30)
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)

        props = _feature(client, plan)

        assert props["line_share_url"] == f"/l/trip/{plan.uuid}/share/"
        assert props["line_stop_url"] == f"/l/trip/{plan.uuid}/stop/"
        assert props["line_shared"] is False

        share_trip_line(plan.created_by, plan.uuid)

        assert _feature(client, plan)["line_shared"] is True

    def test_a_link_holder_has_neither(self, client: Client) -> None:
        _plan(
            share_token="tok456",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )

        response = client.get(reverse("trips:share_route_geojson", args=["tok456"]))

        props = response.json()["features"][0]["properties"]
        assert "trip_uuid" not in props
        assert "urls" not in props
        assert "line_share_url" not in props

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

    @pytest.mark.parametrize("days", [30, 0, -3])
    def test_the_plan_menus_order_on_any_day(self, client: Client, days: int) -> None:
        plan = _plan(days=days)
        client.force_login(plan.created_by)

        html = self._rows(client)

        assert _menu_labels(html) == [
            "View on the map",
            "Add observation",
            "Add trip notes",
            "Upload GPX",
            "Share line",
            "Share trip",
            "Rename",
            "Delete",
        ]
        assert f'data-trip-panel-observe="{plan.uuid}"' in html

    def test_the_tour_menus_order(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        assert _menu_labels(self._rows(client)) == [
            "View on the map",
            "Add observation",
            "Edit trip notes",
            "Upload GPX",
            "Plan a trip",
            # SNOW-1743: a recorded day has no Share line.
            "Share trip",
            # SNOW-1741: a recording's line offers one edit.
            "Edit recording",
            "Rename",
            "Delete",
        ]

    def test_a_participants_tour_is_a_menu_of_two(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        html = self._rows(client)

        # SNOW-1743: a recorded day has no Share line.
        assert _menu_labels(html) == [
            "View on the map",
            "Add observation",
            "Plan a trip",
        ]
        assert "data-overflow-trigger" in html
        assert "data-row-rename" not in html

    def test_a_participants_plan_is_a_menu_of_two(self, client: Client) -> None:
        """SNOW-1570: View on the map joined Add observation, so a "…"."""
        plan = _plan(days=30)
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)

        html = self._rows(client)

        assert _menu_labels(html) == [
            "View on the map",
            "Add observation",
            "Share line",
        ]
        assert "data-overflow-trigger" in html
        assert f'data-trip-panel-observe="{plan.uuid}"' in html
        assert "Add trip notes" not in html


class TestTheTourPanel:
    """A trip's Feature lists what was filed for it, tour or plan."""

    def test_a_plan_lists_its_observations_too(self, client: Client) -> None:
        plan = _plan(days=30)
        FieldObservationFactory.create(
            trip=plan,
            observation_type=FieldObservation.OBSERVATION_TYPE.WHUMPFING,
            location=LocationFactory.create(anonymous=True, elevation_m=None),
        )
        client.force_login(plan.created_by)

        props = _feature(client, plan)

        assert [row["label"] for row in props["observations"]] == [
            FieldObservation.OBSERVATION_TYPE.WHUMPFING.label
        ]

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


class TestNoDateGateOnAPastPlan:
    """SNOW-1569: a past plan stays a plan until something shows it happened.

    Each case starts from a fresh plan dated three days ago with nothing on
    it.
    """

    def test_with_nothing_added_it_stays_a_plan(self, client: Client) -> None:
        plan = _plan(days=-3)
        client.force_login(plan.created_by)

        html = client.get(reverse("trips:panel_list"), **_HTMX).content.decode()

        plan.refresh_from_db()
        assert plan.has_happened is False
        assert Trip.objects.not_happened().filter(pk=plan.pk).exists()
        assert "Add trip notes" in html
        assert "Edit trip notes" not in html

    def test_notes_make_it_a_trip(self, client: Client) -> None:
        plan = _plan(days=-3)
        client.force_login(plan.created_by)

        client.post(_notes_url(plan), {"notes": "Good corn"}, **_HTMX)

        plan.refresh_from_db()
        assert plan.has_happened

    def test_one_observation_makes_it_a_trip(self, client: Client) -> None:
        plan = _plan(days=-3)

        create_observations(
            plan.created_by,
            location=(46.1, 7.1),
            instant=None,
            types=["WHUMPFING"],
            trip=plan,
            location_source=FieldObservation.LOCATION_SOURCE.GPS,
        )

        plan.refresh_from_db()
        assert plan.has_happened

    def test_a_timed_gpx_makes_it_a_trip(self, client: Client) -> None:
        plan = _plan(days=-3)
        client.force_login(plan.created_by)

        with patch(_WALK):
            client.post(
                _upload_url(plan), {"file": _upload("timed_track.gpx")}, **_HTMX
            )

        plan.refresh_from_db()
        assert plan.has_happened


def _page(url: str) -> str:
    """Return an endpoint's page-mode URL (SNOW-1570)."""
    return f"{url}?page=1"


class TestPageMode:
    """SNOW-1570: Trip notes and Upload GPX from the trip's own page."""

    def test_notes_get_answers_the_in_page_form(self, client: Client) -> None:
        plan = _plan(notes="")
        client.force_login(plan.created_by)

        response = client.get(_page(_notes_url(plan)), **_HTMX)

        assert response.status_code == 200
        html = response.content.decode()
        assert 'data-testid="trip-notes-page-form"' in html
        assert f'hx-post="{_notes_url(plan)}?page=1"' in html
        # The sheet's observations and GPX rows are the map's, not the page's.
        assert "data-trip-notes-body" not in html
        assert reverse("trips:detail", args=[plan.uuid]) in html

    def test_notes_post_redirects_to_the_page(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        response = client.post(
            _page(_notes_url(plan)), {"notes": "Wind crust above 3,000 m."}, **_HTMX
        )

        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("trips:detail", args=[plan.uuid])
        assert "HX-Trigger" not in response
        plan.refresh_from_db()
        assert plan.notes == "Wind crust above 3,000 m."
        assert plan.has_happened is True

    def test_upload_redirects_to_the_page(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)

        with patch(_WALK):
            response = client.post(
                _page(_upload_url(plan)),
                {"file": _upload("single_track.gpx")},
                **_HTMX,
            )

        assert response.status_code == 200
        assert response["HX-Redirect"] == reverse("trips:detail", args=[plan.uuid])

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_notes_are_403_for_a_participant(self, client: Client, method: str) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        response = getattr(client, method)(_page(_notes_url(plan)), **_HTMX)
        assert response.status_code == 403

    def test_upload_is_403_for_a_participant(self, client: Client) -> None:
        plan = _plan()
        joiner = UserFactory.create()
        join_trip(joiner, plan)
        client.force_login(joiner)
        response = client.post(
            _page(_upload_url(plan)), {"file": _upload("single_track.gpx")}, **_HTMX
        )
        assert response.status_code == 403

    @pytest.mark.parametrize("method", ["get", "post"])
    def test_notes_are_400_without_htmx(self, client: Client, method: str) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        response = getattr(client, method)(_page(_notes_url(plan)))
        assert response.status_code == 400

    def test_upload_is_400_without_htmx(self, client: Client) -> None:
        plan = _plan()
        client.force_login(plan.created_by)
        response = client.post(
            _page(_upload_url(plan)), {"file": _upload("single_track.gpx")}
        )
        assert response.status_code == 400
