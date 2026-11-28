"""
tests/trips/test_tour_views.py — a tour's views (SNOW-1562).

apps/trips/views.py, for a tour (a closed trip):

trip_route_geojson:
  the route Feature carries the recording — ``trip_kind`` "tour", the
    "Tour · …" label, ``timing_summary``, ``lift_ranges``, ``duration_s`` —
    and never a route uuid or ``provenance``;
  its ``urls``: terrain, GPX and Plan a trip for everyone on it, and
    Share, Edit and Restore for the organiser alone;
  a plan's Feature is as it was; a link-holder's carries no URL.

trip_terrain / trip_gpx: 200 for a participant, 403 anonymous, 404 off the
  roster and for a plan.

trip_edit_route / trip_restore_route: the organiser's cut answers the
  Feature with ``previous_kept``; a participant is refused 403, a
  stranger 404; a bad body is 400.

trip_new / trip_create with ``trip``: a tour plans a time-free plan; a
  plan or a stranger's tour is 404.

trip_detail: every trip's eyebrow is "Trip · …", past or future, and a
  tour's Time line shows.

"The route" (SNOW-1568): the Feature's ``saved_route_url`` and the trip
  page's link, for the owner of the saved route alone — never a
  participant or a link-holder.
"""

from __future__ import annotations

import datetime
import json
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from tests.factories import RouteFactory, TripFactory, UserFactory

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
        assert props["timing_summary"]["total_s"] == 7200
        assert props["duration_s"] == 7200
        assert props["edited"] is False
        assert "uuid" not in props
        assert "provenance" not in props

    def test_a_plan_names_its_day_too(self, client: Client) -> None:
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        props = _feature(client, plan)["properties"]

        assert props["trip_label"] == "Trip · Sat 14 Mar"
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
        assert len(answer["previous_kept"]) == 2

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

    def test_eyebrow_and_time_line(self, client: Client) -> None:
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        body = client.get(reverse("trips:detail", args=[tour.uuid])).content.decode()

        assert "Trip · Fri 13 Mar" in body
        assert "Tour ·" not in body
        assert 'data-testid="trip-time-line"' in body
        assert "2h00m total" in body

    def test_a_plan_keeps_its_attribution(self, client: Client) -> None:
        plan = TripFactory.create()
        client.force_login(plan.created_by)

        body = client.get(reverse("trips:detail", args=[plan.uuid])).content.decode()

        assert "Your trip" in body
        assert "Trip · Sat 14 Mar" in body
        assert "Plan ·" not in body
        assert 'data-testid="trip-time-line"' not in body


class TestTripEyebrowAheadOrPast:
    """SNOW-1568: "Trip · <date>" whether the day is ahead or past."""

    def test_a_future_trip_reads_trip(self, client: Client) -> None:
        day = timezone.localdate() + datetime.timedelta(days=10)
        plan = TripFactory.create(date=day)
        client.force_login(plan.created_by)

        body = client.get(reverse("trips:detail", args=[plan.uuid])).content.decode()
        props = _feature(client, plan)["properties"]

        label = f"Trip · {day:%a} {day.day} {day:%b}"
        assert label in body
        assert props["trip_label"] == label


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
