"""
tests/trips/test_tour_views.py — a tour's views (SNOW-1562).

apps/trips/views.py, for a tour (a closed trip):

trip_route_geojson:
  the route Feature carries the recording — ``trip_kind`` "tour", the
    "Tour · …" label and ``lift_ranges`` — and never a route uuid or
    ``provenance``, nor (SNOW-1579) ``timing_summary`` or ``duration_s``;
  its ``urls``: terrain, GPX and Plan a trip for everyone on it, and
    Share, Edit and Restore for the organiser alone;
  a plan's Feature is as it was; a link-holder's carries no URL.

trip_terrain / trip_gpx: 200 for a participant, 403 anonymous, 404 off the
  roster and for a plan.

trip_edit_route / trip_restore_route: the organiser's cut answers the
  Feature with ``previous_kept`` and ``previous_marks``; ``marks``
  (SNOW-1741) are taken and checked; a participant is refused 403, a
  stranger 404; a bad body is 400; a spent budget is 429.

trip_legs (SNOW-1741): the organiser's recording answers its legs; a
  participant 403, a stranger 404, a drawn plan none. An untimed upload
  into a plan offers Edit recording and takes an edit.

trip_save_line (SNOW-1743): the organiser's recording saves a line on
  their routes, 201, and the trip is unchanged; its URL rides in the
  Feature's ``urls`` beside ``legs``; a participant 403, a stranger 404,
  anonymous 403, the organiser's trip whose line is no recording 404; a
  bad body 400, the routes limit 409, a spent budget 429.

trip_new / trip_create with ``trip``: a tour plans a time-free plan; a
  plan or a stranger's tour is 404.

trip_detail: every trip's eyebrow is "Trip · …", past or future, and a
  tour's Time line shows.

"The route" (SNOW-1568): the Feature's ``saved_route_url`` and the trip
  page's link, for the owner of the saved route alone — never a
  participant or a link-holder.

The review (SNOW-1571): a timed trip's page shows the GPX Explorer's day
  header, map, legs, profile and timeline, read-only, with Download GPX,
  View on the map and the meeting pin; a plan and an untimed trip keep the
  route card; a non-participant gets 404; the review adds no query. Each
  script is loaded once on the timed trip page, the plan page and the
  share page, whose map and profile scripts are all there.
"""

from __future__ import annotations

import datetime
import json
import re
from html import unescape
from typing import Any
from unittest.mock import patch

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.routes.models import Route
from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from tests.factories import RouteFactory, TripFactory, UserFactory
from tests.trips.recordings import verbier_trip
from track.trim import line_length_m

pytestmark = pytest.mark.django_db

_HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
_WALK = "apps.trips.services.slope._worker_sample_trip_slopes"


def _meridian_tour(**fields: Any) -> Trip:
    """Return a timed tour of 11 points about 111 m apart, 60 s each."""
    points = [
        [7.0, 46.0 + index * 0.001, 1000.0 + index * 10, index * 60]
        for index in range(11)
    ]
    return TripFactory.create(
        tour=True,
        points=points,
        point_count=len(points),
        distance_m=1200.0,
        **fields,
    )


def _feature(client: Client, trip: Trip) -> dict[str, Any]:
    """Return the route Feature of a trip's uuid-addressed collection."""
    response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))
    assert response.status_code == 200
    feature: dict[str, Any] = response.json()["features"][0]
    return feature


class TestTourFeature:
    """The tour's route Feature, for the route panel."""

    def test_carries_the_recording(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        props = _feature(client, tour)["properties"]

        assert props["kind"] == "route"
        assert props["trip_kind"] == "tour"
        assert props["tour_date"] == "2026-03-13"
        assert props["trip_label"] == "Trip · Fri 13 Mar"
        # SNOW-1579: the map's sheet carries no times; the trip page does.
        assert "timing_summary" not in props
        assert "duration_s" not in props
        assert props["edited"] is False
        assert "uuid" not in props
        assert "provenance" not in props

    def test_a_recorded_day_says_so_for_share_line(self, client: Client) -> None:
        """SNOW-1743: ``line_recorded`` hides Share line on the map's sheet."""
        tour = TripFactory.create(tour=True)
        plan = TripFactory.create(created_by=tour.created_by)
        client.force_login(tour.created_by)

        assert _feature(client, tour)["properties"]["line_recorded"] is True
        assert "line_recorded" not in _feature(client, plan)["properties"]

    def test_a_plan_names_its_day_too(self, client: Client) -> None:
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        props = _feature(client, plan)["properties"]

        # SNOW-1584: a plan says it is planned.
        assert props["trip_label"] == "Planned trip · Sat 14 Mar"
        assert "trip_kind" not in props

    def test_lift_ranges_ride_along(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        tour.track_render = {
            **(tour.track_render or {}),
            "lift_ranges": [{"kind": None}],
        }
        tour.save(update_fields=["track_render"])
        client.force_login(tour.created_by)

        assert _feature(client, tour)["properties"]["lift_ranges"] == [{"kind": None}]

    def test_the_organisers_urls(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        urls = _feature(client, tour)["properties"]["urls"]

        assert set(urls) == {
            "terrain",
            "gpx",
            "plan",
            "share",
            "edit",
            "restore",
            # SNOW-1741: a recording offers Edit recording.
            "legs",
            # SNOW-1743: and Save as line inside it.
            "save_line",
            # SNOW-1563: Edit trip notes and Upload GPX.
            "notes",
            "upload",
        }
        assert urls["edit"] == reverse("trips:edit_route", args=[tour.uuid])
        assert urls["plan"] == f"{reverse('trips:new')}?trip={tour.uuid}"

    def test_a_participants_urls_are_the_reads(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        urls = _feature(client, tour)["properties"]["urls"]

        assert set(urls) == {"terrain", "gpx", "plan"}

    def test_a_plans_feature_has_no_tour_facts(self, client: Client) -> None:
        # Its ``urls`` are Trip notes alone, on any day
        # (tests/trips/test_trip_notes_views.py).
        plan = TripFactory.create(
            date=timezone.localdate() + datetime.timedelta(days=2)
        )
        client.force_login(plan.created_by)

        props = _feature(client, plan)["properties"]

        assert "trip_kind" not in props
        assert set(props["urls"]) == {"notes", "upload"}
        assert "timing_summary" not in props

    def test_a_link_holder_gets_no_urls(self, client: Client) -> None:
        tour = TripFactory.create(
            tour=True,
            share_token="tok123",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )

        response = client.get(reverse("trips:share_route_geojson", args=["tok123"]))

        props = response.json()["features"][0]["properties"]
        assert props["trip_kind"] == "tour"
        assert "urls" not in props
        assert str(tour.uuid) not in response.content.decode()


class TestTourReads:
    """trips:terrain and trips:gpx."""

    def test_a_participant_reads_both(self, client: Client) -> None:
        tour = TripFactory.create(tour=True, name="Pigne")
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        terrain = client.get(reverse("trips:terrain", args=[tour.uuid]))
        gpx = client.get(reverse("trips:gpx", args=[tour.uuid]))

        assert terrain.status_code == 200
        assert "rows" in terrain.json()
        assert gpx.status_code == 200
        assert gpx["Content-Disposition"] == 'attachment; filename="Pigne.gpx"'
        assert b"<time>" in gpx.content

    def test_anonymous_is_refused(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        assert client.get(reverse("trips:terrain", args=[tour.uuid])).status_code == 403
        assert client.get(reverse("trips:gpx", args=[tour.uuid])).status_code == 403

    def test_off_the_roster_or_a_plan_is_not_found(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        plan = TripFactory.create()
        client.force_login(plan.created_by)
        for trip in (tour, plan):
            assert (
                client.get(reverse("trips:terrain", args=[trip.uuid])).status_code
                == 404
            )
            assert client.get(reverse("trips:gpx", args=[trip.uuid])).status_code == 404


class TestTourWrites:
    """trips:edit_route and trips:restore_route."""

    def _post(self, client: Client, name: str, trip: Trip, body: Any) -> Any:
        """POST a JSON body to one of the two writes."""
        return client.post(
            reverse(name, args=[trip.uuid]),
            data=json.dumps(body) if body is not None else "",
            content_type="application/json",
        )

    def test_the_organiser_cuts_and_restores(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)

        with patch(_WALK):
            edited = self._post(
                client, "trips:edit_route", tour, {"side": "start", "cut_m": 300.0}
            )
        assert edited.status_code == 200
        answer = edited.json()
        assert answer["properties"]["edited"] is True
        assert answer["properties"]["trip_kind"] == "tour"
        # SNOW-1732: the map replaces the trip's line, plan or tour alike.
        assert answer["properties"]["trip_line"] is True
        assert len(answer["previous_kept"]) == 2
        assert answer["previous_marks"] == {
            "lifts_added": [],
            "lifts_removed": [],
            "joins": [],
        }

        with patch(_WALK):
            restored = self._post(client, "trips:restore_route", tour, None)
        assert restored.status_code == 200

    def test_a_participant_is_refused_403(self, client: Client) -> None:
        tour = _meridian_tour()
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        edit = self._post(
            client, "trips:edit_route", tour, {"side": "start", "cut_m": 300.0}
        )
        restore = self._post(client, "trips:restore_route", tour, None)

        assert edit.status_code == 403
        assert restore.status_code == 403
        tour.refresh_from_db()
        assert tour.original is None

    def test_a_stranger_is_not_found(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(UserFactory.create())
        edit = self._post(
            client, "trips:edit_route", tour, {"side": "start", "cut_m": 300.0}
        )
        assert edit.status_code == 404

    def test_a_bad_body_is_400(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)
        assert self._post(client, "trips:edit_route", tour, [1]).status_code == 400
        assert (
            self._post(
                client, "trips:edit_route", tour, {"side": "middle", "cut_m": 1}
            ).status_code
            == 400
        )
        assert self._post(client, "trips:restore_route", tour, None).status_code == 400

    def test_anonymous_is_refused(self, client: Client) -> None:
        tour = _meridian_tour()
        assert self._post(client, "trips:edit_route", tour, {}).status_code == 403
        assert self._post(client, "trips:restore_route", tour, None).status_code == 403

    def test_the_organiser_saves_marks(self, client: Client) -> None:
        """SNOW-1741: Edit recording's Save, and a mark off the contract."""
        tour = _meridian_tour()
        client.force_login(tour.created_by)
        length = line_length_m(tour.points)

        with patch(_WALK):
            saved = self._post(
                client,
                "trips:edit_route",
                tour,
                {"kept": [[0.0, length]], "marks": {"joins": [300.0]}},
            )
            refused = self._post(
                client,
                "trips:edit_route",
                tour,
                {"kept": [[0.0, length]], "marks": {"joins": "x"}},
            )

        assert saved.status_code == 200
        assert refused.status_code == 400
        tour.refresh_from_db()
        assert tour.original is not None
        assert tour.original["marks"]["joins"] == [300.0]

    def test_a_save_is_rate_limited(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = self._post(client, "trips:edit_route", tour, {"kept": [0, 1]})
        assert response.status_code == 429


class TestTourLegs:
    """trips:legs and an untimed upload's plan (SNOW-1741)."""

    def test_the_organiser_gets_the_legs(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)

        response = client.get(reverse("trips:legs", args=[tour.uuid]))

        assert response.status_code == 200
        assert response.json()["timed"] is True
        assert response["Cache-Control"] == "private, no-store"

    def test_a_participant_is_refused_403(self, client: Client) -> None:
        tour = _meridian_tour()
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        assert client.get(reverse("trips:legs", args=[tour.uuid])).status_code == 403

    def test_a_stranger_and_anonymous_are_refused(self, client: Client) -> None:
        tour = _meridian_tour()
        url = reverse("trips:legs", args=[tour.uuid])
        assert client.get(url).status_code == 403
        client.force_login(UserFactory.create())
        assert client.get(url).status_code == 404

    def test_a_drawn_plan_has_no_legs(self, client: Client) -> None:
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        assert client.get(reverse("trips:legs", args=[plan.uuid])).status_code == 404
        assert "legs" not in _feature(client, plan)["properties"].get("urls", {})

    def test_an_untimed_upload_into_a_plan_edits(self, client: Client) -> None:
        """A plan whose line came from a file offers Edit recording."""
        plan = TripFactory.create(gpx_element="TRK")
        client.force_login(plan.created_by)

        props = _feature(client, plan)["properties"]

        assert {"edit", "restore", "legs"} <= set(props["urls"])
        assert props["edited"] is False
        assert "trip_kind" not in props
        assert client.get(reverse("trips:legs", args=[plan.uuid])).status_code == 200
        with patch(_WALK):
            edited = client.post(
                reverse("trips:edit_route", args=[plan.uuid]),
                data=json.dumps({"kept": [[0.0, 300.0]]}),
                content_type="application/json",
            )
        assert edited.status_code == 200
        assert edited.json()["properties"]["edited"] is True


class TestTourSaveLine:
    """trips:save_line, Edit recording's Save as line (SNOW-1743)."""

    _BODY = {"stretches": [[200.0, 600.0]], "label": "Climb 1"}

    def _post(self, client: Client, trip: Trip, body: Any) -> Any:
        return client.post(
            reverse("trips:save_line", args=[trip.uuid]),
            data=json.dumps(body),
            content_type="application/json",
        )

    def test_the_organiser_saves_a_line(self, client: Client) -> None:
        """201; the line is the organiser's route, the trip unchanged."""
        tour = _meridian_tour()
        before = tour.points
        client.force_login(tour.created_by)

        response = self._post(client, tour, self._BODY)

        assert response.status_code == 201
        part = Route.objects.get(uuid=response.json()["uuid"])
        assert part.user == tour.created_by
        assert part.source == Route.Source.RECORDING_PART
        assert part.name.startswith("Climb 1 · ")
        assert part.name.endswith(" · Fri 13 Mar")
        tour.refresh_from_db()
        assert tour.points == before
        assert tour.original is None

    def test_the_feature_carries_the_url(self, client: Client) -> None:
        """Beside legs, for the organiser of a recording."""
        tour = _meridian_tour()
        client.force_login(tour.created_by)

        urls = _feature(client, tour)["properties"]["urls"]

        assert urls["save_line"] == reverse("trips:save_line", args=[tour.uuid])

    def test_a_participant_is_refused_403(self, client: Client) -> None:
        tour = _meridian_tour()
        joiner = UserFactory.create()
        join_trip(joiner, tour)
        client.force_login(joiner)

        assert self._post(client, tour, self._BODY).status_code == 403
        assert not Route.objects.filter(user=joiner).exists()

    def test_a_stranger_is_refused_404(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(UserFactory.create())

        assert self._post(client, tour, self._BODY).status_code == 404

    def test_anonymous_is_refused_403(self, client: Client) -> None:
        tour = _meridian_tour()

        assert self._post(client, tour, self._BODY).status_code == 403

    def test_a_line_that_is_not_a_recording_is_404(self, client: Client) -> None:
        """The organiser's drawn plan has no legs to save."""
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        assert self._post(client, plan, self._BODY).status_code == 404

    def test_a_bad_body_is_400(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)

        assert self._post(client, tour, [1]).status_code == 400
        assert self._post(client, tour, {"stretches": [[600, 200]]}).status_code == 400
        not_json = client.post(
            reverse("trips:save_line", args=[tour.uuid]),
            data="{",
            content_type="application/json",
        )
        assert not_json.status_code == 400

    def test_the_routes_limit_is_409(self, client: Client, settings: Any) -> None:
        settings.ROUTES_MAX_PER_USER = 1
        tour = _meridian_tour()
        RouteFactory.create(user=tour.created_by)
        client.force_login(tour.created_by)

        response = self._post(client, tour, self._BODY)

        assert response.status_code == 409
        assert response.json() == {"error": "route_limit_reached"}

    def test_a_save_is_rate_limited(self, client: Client) -> None:
        tour = _meridian_tour()
        client.force_login(tour.created_by)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = self._post(client, tour, self._BODY)
        assert response.status_code == 429


class TestPlanFromATour:
    """trips:new and trips:create with a tour as the source."""

    def test_the_form_names_the_tour(self, client: Client) -> None:
        tour = TripFactory.create(tour=True, name="Pigne")
        client.force_login(tour.created_by)

        response = client.get(f"{reverse('trips:new')}?trip={tour.uuid}")

        assert response.status_code == 200
        body = response.content.decode()
        assert f'name="tour" value="{tour.uuid}"' in body
        assert 'name="route"' not in body

    def test_a_strangers_tour_is_404(self, client: Client) -> None:
        plan = TripFactory.create()
        tour = TripFactory.create(tour=True)
        client.force_login(plan.created_by)
        assert client.get(f"{reverse('trips:new')}?trip={tour.uuid}").status_code == 404

    def test_a_plan_may_be_planned_again(self, client: Client) -> None:
        """SNOW-1570: Plan again is on a plan's page too."""
        plan = TripFactory.create(name="Dawn patrol")
        client.force_login(plan.created_by)

        response = client.get(f"{reverse('trips:new')}?trip={plan.uuid}")

        assert response.status_code == 200
        assert f'name="tour" value="{plan.uuid}"' in response.content.decode()

    def test_create_makes_a_time_free_plan(self, client: Client) -> None:
        tour = TripFactory.create(tour=True, name="Pigne")
        client.force_login(tour.created_by)
        tomorrow = timezone.localdate() + datetime.timedelta(days=1)

        response = client.post(
            reverse("trips:create"),
            {
                "tour": str(tour.uuid),
                "date": tomorrow.isoformat(),
                "start_time": "08:00",
                "name": "",
                "description": "",
                "latitude": "46.1",
                "longitude": "7.4",
            },
            **_HTMX,
        )

        assert response.status_code == 200
        plan = Trip.objects.not_happened().get(created_by=tour.created_by)
        assert all(len(point) == 3 for point in plan.points)
        assert plan.route_name == "Pigne"


class TestTourPage:
    """The trip page says what a tour is."""

    def test_eyebrow_and_no_time_line(self, client: Client) -> None:
        """SNOW-1584: the kind line stays; the Time line under it goes."""
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        body = client.get(reverse("trips:detail", args=[tour.uuid])).content.decode()

        assert "Trip · Fri 13 Mar" in body
        assert "Tour ·" not in body
        assert 'data-testid="trip-time-line"' not in body
        assert "2h00m total" not in body

    def test_a_plan_reads_planned_trip(self, client: Client) -> None:
        """SNOW-1584: "Planned trip", and no "Your trip" to its organiser."""
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        body = client.get(reverse("trips:detail", args=[plan.uuid])).content.decode()

        assert "Your trip<" not in body
        assert 'data-testid="trip-attribution"' not in body
        assert "Planned trip · Sat 14 Mar" in body
        assert "Plan ·" not in body


class TestTripEyebrowAheadOrPast:
    """SNOW-1584: "Planned trip · <date>" until it happens, then "Trip · …"."""

    def test_a_future_plan_reads_planned_trip(self, client: Client) -> None:
        day = timezone.localdate() + datetime.timedelta(days=10)
        plan = TripFactory.create(date=day)
        client.force_login(plan.created_by)

        body = client.get(reverse("trips:detail", args=[plan.uuid])).content.decode()
        props = _feature(client, plan)["properties"]

        label = f"Planned trip · {day:%a} {day.day} {day:%b}"
        assert label in body
        assert props["trip_label"] == label

    def test_a_trip_that_happened_reads_trip(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        props = _feature(client, tour)["properties"]

        assert props["trip_label"] == "Trip · Fri 13 Mar"
        assert "Planned" not in props["trip_label"]


class TestTheRouteLink:
    """SNOW-1568: "The route", for the owner of the saved route alone."""

    def _saved(self) -> tuple[Trip, Any]:
        route = RouteFactory.create(skied=True)
        trip = route.skied_on_trip
        assert trip is not None
        return trip, route

    def test_the_owner_sees_it_on_the_panel_and_the_page(self, client: Client) -> None:
        trip, route = self._saved()
        client.force_login(trip.created_by)

        props = _feature(client, trip)["properties"]
        body = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert props["saved_route_url"] == f"/map/?route={route.uuid}"
        assert 'data-testid="trip-saved-route-link"' in body
        assert f"?route={route.uuid}" in body

    def test_a_participant_sees_no_link(self, client: Client) -> None:
        trip, route = self._saved()
        friend = UserFactory.create()
        join_trip(friend, trip)
        client.force_login(friend)

        props = _feature(client, trip)["properties"]
        body = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        assert "saved_route_url" not in props
        assert str(route.uuid) not in body

    def test_a_link_holder_sees_no_link(self, client: Client) -> None:
        trip, route = self._saved()
        token = "tok1568"
        trip.share_token = token
        trip.share_expires_at = timezone.now() + datetime.timedelta(days=1)
        trip.save()

        body = client.get(reverse("trips:share_page", args=[token])).content.decode()
        collection = client.get(
            reverse("trips:share_route_geojson", args=[token])
        ).json()

        assert str(route.uuid) not in body
        assert "saved_route_url" not in collection["features"][0]["properties"]

    def test_no_saved_route_no_link(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        assert "saved_route_url" not in _feature(client, tour)["properties"]


_SRC = re.compile(r'<script[^>]*\ssrc="([^"]+)"')

#: The scripts the trip map, the review and their shared prefix load.
_MAP_SCRIPTS = (
    "js/maplibre-gl.min.js",
    "js/elevation_profile_core.js",
    "js/route_drawing_core.js",
    "js/route_profile.js",
    "js/trip_route_profile.js",
    "js/trip_map.js",
)
_REVIEW_SCRIPTS = ("js/explorer_core.js", "js/explorer.js", "js/explorer_3d.js")


def _scripts(html: str) -> list[str]:
    """Return every external script's ``src`` on a page, in order."""
    return _SRC.findall(html)


def _assert_each_once(html: str) -> list[str]:
    """Assert no script is loaded twice, and return the page's scripts."""
    sources = _scripts(html)
    repeated = sorted({src for src in sources if sources.count(src) > 1})
    assert repeated == []
    return sources


def _loads(sources: list[str], name: str) -> bool:
    """Return whether a page's scripts include one static file."""
    return any(src.endswith(name) for src in sources)


class TestTripReviewPage:
    """SNOW-1571: a timed trip's page shows the GPX Explorer's review."""

    def _html(self, client: Client, trip: Trip) -> str:
        """Return the trip page, as its organiser."""
        client.force_login(trip.created_by)
        response = client.get(reverse("trips:detail", args=[trip.uuid]))
        assert response.status_code == 200
        return response.content.decode()

    def test_a_timed_trip_shows_the_review(self, client: Client) -> None:
        """The map, the legs, the profile and the timeline; no day header.

        SNOW-1584: the page's own title and meeting card say the day, so
        the review's day-header card is left out.
        """
        trip = verbier_trip()

        html = self._html(client, trip)

        assert 'data-testid="explorer-day"' not in html
        assert 'data-testid="explorer-day-key"' not in html
        for marker in (
            "data-explorer-review",
            'data-testid="explorer-map"',
            'data-testid="explorer-legs"',
            'data-testid="explorer-profile"',
            'data-testid="explorer-timeline"',
            'data-testid="explorer-skip-stops"',
            'id="explorer-payload"',
            'id="explorer-strings-template"',
        ):
            assert marker in html, marker
        assert "data-trip-map" not in html

    def test_under_it_download_gpx_and_view_on_the_map(self, client: Client) -> None:
        """The trip's GPX, times kept, and the deep link to the map."""
        trip = verbier_trip()

        html = self._html(client, trip)

        actions = html[html.index('data-testid="trip-review-actions"') :]
        assert f'href="{reverse("trips:gpx", args=[trip.uuid])}"' in actions
        assert f'href="/map/?trip={trip.uuid}"' in actions
        assert "Download GPX" in actions
        assert "View on the map" in actions

    def test_it_pins_the_meeting_point(self, client: Client) -> None:
        """The review's map carries the trip's meeting point."""
        trip = verbier_trip()
        point = trip.meeting_point

        html = self._html(client, trip)

        match = re.search(r'data-meeting-point="([^"]+)"', html)
        assert match is not None
        pin = json.loads(unescape(match.group(1)))
        assert pin == {
            "lon": point.longitude,
            "lat": point.latitude,
            "label": "Meeting point",
        }

    def test_it_is_read_only(self, client: Client) -> None:
        """No Start again, no trim line and no ⋯ edits on the legs."""
        html = self._html(client, verbier_trip())

        assert 'data-action="start-again"' not in html
        assert 'data-action="undo-trim"' not in html
        assert 'data-action="trim-legs"' not in html
        assert 'id="explorer-leg-menu-' not in html

    def test_a_plan_keeps_the_route_card(self, client: Client) -> None:
        """A plan's line has no times: the line and profile as before."""
        html = self._html(client, TripFactory.create())

        assert "data-trip-map" in html
        assert 'data-testid="trip-profile"' in html
        assert "data-explorer-review" not in html

    def test_an_untimed_trip_keeps_the_route_card(self, client: Client) -> None:
        """A trip whose line has no times draws as it did."""
        html = self._html(client, verbier_trip(timing=None))

        assert "data-trip-map" in html
        assert 'data-testid="trip-profile"' in html
        assert "data-explorer-review" not in html

    def test_a_non_participant_is_not_found(self, client: Client) -> None:
        """The review is behind the page's own participant scope."""
        trip = verbier_trip()
        client.force_login(UserFactory.create())

        response = client.get(reverse("trips:detail", args=[trip.uuid]))

        assert response.status_code == 404

    def test_the_query_count_does_not_grow(self, client: Client) -> None:
        """The review reads the trip's own fields: no query of its own."""
        timed = verbier_trip()
        untimed = verbier_trip(timing=None, created_by=timed.created_by)
        client.force_login(timed.created_by)
        # One request first, so a per-process cache warmed by the first
        # page counts against neither.
        client.get(reverse("trips:detail", args=[untimed.uuid]))

        counts = []
        for trip in (untimed, timed):
            with CaptureQueriesContext(connection) as queries:
                client.get(reverse("trips:detail", args=[trip.uuid]))
            counts.append(len(queries))

        assert counts[1] == counts[0]


class TestTripPageScripts:
    """SNOW-1571: each script is emitted exactly once on every trip page."""

    def test_the_timed_trip_page(self, client: Client) -> None:
        """The shared prefix, the trip map's scripts, then the review's."""
        trip = verbier_trip()
        client.force_login(trip.created_by)

        html = client.get(reverse("trips:detail", args=[trip.uuid])).content.decode()

        sources = _assert_each_once(html)
        for name in (*_MAP_SCRIPTS, *_REVIEW_SCRIPTS, "js/trip_meeting_picker.js"):
            assert _loads(sources, name), name
        order = [
            next(i for i, src in enumerate(sources) if src.endswith(name))
            for name in ("js/maplibre-gl.min.js", "js/trip_map.js", "js/explorer.js")
        ]
        assert order == sorted(order)

    def test_the_plan_page(self, client: Client) -> None:
        """The shared prefix and the trip map's scripts; no review."""
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        html = client.get(reverse("trips:detail", args=[plan.uuid])).content.decode()

        sources = _assert_each_once(html)
        for name in _MAP_SCRIPTS:
            assert _loads(sources, name), name
        assert not _loads(sources, "js/explorer.js")

    def test_the_share_page(self, client: Client) -> None:
        """The share page's review starts, on a timed trip (SNOW-1584)."""
        # A live link: a minted one expires with the trip's day, long past.
        trip = verbier_trip(
            share_token="verbier0001",
            share_expires_at=timezone.now() + datetime.timedelta(days=1),
        )

        html = client.get(
            reverse("trips:share_page", args=[trip.share_token])
        ).content.decode()

        sources = _assert_each_once(html)
        for name in (*_MAP_SCRIPTS, *_REVIEW_SCRIPTS):
            assert _loads(sources, name), name
        assert "data-explorer-review" in html
        assert "data-trip-map" not in html
        assert not _loads(sources, "js/trip_meeting_picker.js")
