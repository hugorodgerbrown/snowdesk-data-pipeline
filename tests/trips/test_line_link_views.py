"""
tests/trips/test_line_link_views.py — a line's link, its endpoints (SNOW-1733).

line_link (/l/<token>/):
  the route's owner goes to /map/?route=, the trip's organiser to
  /map/?trip=; a participant, a stranger and a signed-out reader all go to
  /map/?line=<token>; 404 for an unknown token, 410 once stopped, 429 past
  the rate limit; every answer no-store.

line_geojson:
  the payload holds ONLY the allowed keys, for a plan, a recording and a
  route; a recording's times and organiser are formatted by the server;
  no notes, people, meeting point, uuid or per-point time; 404/410/429.

line_terrain: the rows, and 404/410.

line_save (HTMX):
  an untimed copy on the reader's account; 409 at the cap; 403 signed
  out; 400 without HTMX; 404/410.

trip_line_share / trip_line_stop and route_line_share / route_line_stop:
  the absolute link; a participant may share and stop; a stranger gets
  404; signed out 403; a GET 405.

Only a saved line is shared (SNOW-1743): Share line on a recorded trip or
  route answers 409 and changes nothing; an untimed upload and a planned
  trip still share; a recording's link minted before still resolves
  through line_link and line_geojson, and so does a planned trip's once a
  recording is added; Stop sharing still turns it off.

The rate-limit tests patch ``is_ratelimited``, as tests/trips/test_share_views.py
explains.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.routes.models import Route
from apps.trips.models import Trip
from apps.trips.services.trips import attach_recording
from tests.factories import (
    AccountFactory,
    RouteFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

_TOKEN = "line-token-aaaaaaaaaaaa"

# What a link holder's Feature may carry, and nothing more.
_COMMON_KEYS = {
    "kind",
    "line_token",
    "name",
    "bounds",
    "distance_m",
    "ascent_m",
    "descent_m",
    "urls",
    "save_url",
    "signin_url",
}
_DRAWING_KEYS = {"slope", "legs", "breaks", "lift_ranges", "terrain"}


def _link(client: Client, token: str = _TOKEN) -> Any:
    """GET a line's link."""
    return client.get(reverse("lines:link", args=[token]))


def _payload(client: Client, token: str = _TOKEN) -> Any:
    """GET a line's geojson."""
    return client.get(reverse("lines:geojson", args=[token]))


def _properties(response: Any) -> dict[str, Any]:
    """Return the one Feature's properties."""
    features = response.json()["features"]
    assert len(features) == 1
    properties: dict[str, Any] = features[0]["properties"]
    return properties


class TestLineLink:
    """Where the link sends each reader."""

    def test_the_trips_organiser_opens_their_trip(self, client: Client) -> None:
        """Their own trip, with everything on it."""
        trip = TripFactory.create(line_token=_TOKEN)
        client.force_login(trip.created_by)

        response = _link(client)

        assert response.status_code == 302
        assert response["Location"] == f"/map/?trip={trip.uuid}"
        assert response["Cache-Control"] == "no-store"

    def test_the_routes_owner_opens_their_route(self, client: Client) -> None:
        """Their own route."""
        route = RouteFactory.create(line_token=_TOKEN)
        client.force_login(route.user)

        response = _link(client)

        assert response["Location"] == f"/map/?route={route.uuid}"

    def test_a_participant_gets_the_line_alone(self, client: Client) -> None:
        """Only the organiser opens it as their own."""
        trip = TripFactory.create(line_token=_TOKEN)
        client.force_login(TripParticipantFactory.create(trip=trip).user)

        response = _link(client)

        assert response["Location"] == f"/map/?line={_TOKEN}"

    def test_a_stranger_gets_the_line_alone(self, client: Client) -> None:
        """Signed in, not on the trip."""
        TripFactory.create(line_token=_TOKEN)
        client.force_login(UserFactory.create())

        assert _link(client)["Location"] == f"/map/?line={_TOKEN}"

    def test_a_signed_out_reader_gets_the_line_alone(self, client: Client) -> None:
        """No account needed, for a trip or a route."""
        RouteFactory.create(line_token=_TOKEN)

        assert _link(client)["Location"] == f"/map/?line={_TOKEN}"

    def test_unknown_is_404(self, client: Client) -> None:
        """No line holds it."""
        assert _link(client, "nobody").status_code == 404

    def test_stopped_is_410(self, client: Client) -> None:
        """Stop sharing turns it off, and the holder is told."""
        TripFactory.create(line_token=_TOKEN, line_off_at=timezone.now())

        response = _link(client)

        assert response.status_code == 410
        assert response["Cache-Control"] == "no-store"

    def test_rate_limited_is_429(self, client: Client) -> None:
        """django-ratelimit sets request.limited; the view answers 429."""
        TripFactory.create(line_token=_TOKEN)
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            assert _link(client).status_code == 429


class TestLineGeojson:
    """The allow-listed payload."""

    def test_a_plan_carries_only_the_allowed_keys(self, client: Client) -> None:
        """Name, line, figures and its day: nothing of the trip's people."""
        trip = TripFactory.create(
            line_token=_TOKEN, name="Mont Fort", notes="Bring the rope."
        )

        response = _payload(client)

        assert response.status_code == 200
        assert response["Cache-Control"] == "no-store"
        props = _properties(response)
        assert set(props) - _DRAWING_KEYS == _COMMON_KEYS | {
            "trip_date",
            "trip_label",
        }
        assert props["name"] == "Mont Fort"
        assert props["trip_date"] == trip.date.isoformat()
        assert props["urls"] == {"terrain": f"/l/{_TOKEN}/terrain.json"}
        assert props["save_url"] == f"/l/partials/{_TOKEN}/save/"
        # Sign in comes back to the line, whose ?line= the map strips.
        assert props["signin_url"] == (
            f"/account/sign-in/?next=%2Fmap%2F%3Fline%3D{_TOKEN}"
        )
        body = response.content.decode()
        assert str(trip.uuid) not in body
        assert "Bring the rope" not in body

    def test_a_recording_adds_its_times_and_organiser(self, client: Client) -> None:
        """Start, finish, duration and who recorded it; still no people."""
        trip = TripFactory.create(tour=True, line_token=_TOKEN)
        AccountFactory.create(user=trip.created_by, display_name="Hugo")
        TripParticipantFactory.create(trip=trip)

        props = _properties(_payload(client))

        assert set(props) - _DRAWING_KEYS == _COMMON_KEYS | {
            "trip_date",
            "trip_label",
            "recorded",
        }
        recorded = props["recorded"]
        assert set(recorded) == {"start", "finish", "duration", "by"}
        assert recorded["by"] == "Hugo"
        assert recorded["start"] and recorded["finish"] and recorded["duration"]
        assert "h" in recorded["duration"] or recorded["duration"].endswith("m")

    def test_a_recordings_points_carry_no_time(self, client: Client) -> None:
        """Only [lon, lat, ele]: never a per-point time."""
        TripFactory.create(tour=True, line_token=_TOKEN)

        geometry = _payload(client).json()["features"][0]["geometry"]

        assert all(len(point) <= 3 for point in geometry["coordinates"])

    def test_a_route_carries_no_day(self, client: Client) -> None:
        """A route is a line, not a day."""
        route = RouteFactory.create(line_token=_TOKEN, name="Col de Balme")

        response = _payload(client)

        props = _properties(response)
        assert set(props) - _DRAWING_KEYS == _COMMON_KEYS
        assert props["name"] == "Col de Balme"
        assert str(route.uuid) not in response.content.decode()

    def test_unknown_stopped_and_limited(self, client: Client) -> None:
        """404, 410, 429."""
        assert _payload(client, "nobody").status_code == 404
        TripFactory.create(line_token=_TOKEN, line_off_at=timezone.now())
        assert _payload(client).status_code == 410
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            assert _payload(client).status_code == 429


class TestLineTerrain:
    """The terrain rows behind a linked line."""

    def test_answers_the_rows(self, client: Client) -> None:
        """A list, no-store."""
        RouteFactory.create(line_token=_TOKEN)

        response = client.get(reverse("lines:terrain", args=[_TOKEN]))

        assert response.status_code == 200
        assert isinstance(response.json()["rows"], list)
        assert response["Cache-Control"] == "no-store"

    def test_unknown_stopped_and_limited(self, client: Client) -> None:
        """404, 410, 429."""
        url = reverse("lines:terrain", args=[_TOKEN])
        assert client.get(url).status_code == 404
        RouteFactory.create(line_token=_TOKEN, line_off_at=timezone.now())
        assert client.get(url).status_code == 410
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            assert client.get(url).status_code == 429


class TestLineSave:
    """Save a copy."""

    def _save(self, client: Client, token: str = _TOKEN, htmx: bool = True) -> Any:
        """POST Save a copy."""
        headers = {"HX-Request": "true"} if htmx else {}
        return client.post(reverse("lines:save", args=[token]), headers=headers)

    def test_makes_an_untimed_copy(self, client: Client) -> None:
        """The reader's own route, no times, rendered as a row."""
        TripFactory.create(tour=True, line_token=_TOKEN, name="Friday")
        reader = UserFactory.create()
        client.force_login(reader)

        response = self._save(client)

        assert response.status_code == 200
        copy = Route.objects.get(user=reader)
        assert copy.name == "Friday"
        assert copy.started_at is None
        assert str(copy.uuid) in response.content.decode()

    @override_settings(ROUTES_MAX_PER_USER=1)
    def test_respects_the_cap(self, client: Client) -> None:
        """409 and the limit row at the cap."""
        RouteFactory.create(line_token=_TOKEN)
        reader = UserFactory.create()
        RouteFactory.create(user=reader)
        client.force_login(reader)

        assert self._save(client).status_code == 409
        assert Route.objects.filter(user=reader).count() == 1

    def test_rejects_a_non_htmx_request(self, client: Client) -> None:
        """require_htmx: 400."""
        RouteFactory.create(line_token=_TOKEN)
        client.force_login(UserFactory.create())

        assert self._save(client, htmx=False).status_code == 400

    def test_refusals(self, client: Client) -> None:
        """403 signed out, 404 unknown, 410 stopped, 429 limited."""
        route = RouteFactory.create(line_token=_TOKEN)
        assert self._save(client).status_code == 403
        client.force_login(UserFactory.create())
        assert self._save(client, "nobody").status_code == 404
        Route.objects.filter(pk=route.pk).update(line_off_at=timezone.now())
        assert self._save(client).status_code == 410
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            assert self._save(client).status_code == 429


class TestShareAndStop:
    """Share line and Stop sharing, by POST."""

    def test_a_participant_shares_and_stops_a_trips_line(self, client: Client) -> None:
        """The absolute link, then off."""
        trip = TripFactory.create()
        client.force_login(TripParticipantFactory.create(trip=trip).user)

        response = client.post(reverse("lines:trip_share", args=[trip.uuid]))

        assert response.status_code == 200
        trip.refresh_from_db()
        assert response.json()["url"] == f"http://testserver/l/{trip.line_token}/"
        stop = client.post(reverse("lines:trip_stop", args=[trip.uuid]))
        assert stop.json() == {"ok": True}
        trip.refresh_from_db()
        assert not trip.line_is_live

    def test_a_stranger_gets_404(self, client: Client) -> None:
        """Not on the trip, not the route's owner."""
        trip = TripFactory.create()
        route = RouteFactory.create()
        client.force_login(UserFactory.create())

        for name, uuid in (
            ("lines:trip_share", trip.uuid),
            ("lines:trip_stop", trip.uuid),
            ("lines:route_share", route.uuid),
            ("lines:route_stop", route.uuid),
        ):
            assert client.post(reverse(name, args=[uuid])).status_code == 404

    def test_the_owner_shares_and_stops_a_route(self, client: Client) -> None:
        """The same link before and after Stop sharing: an untimed route."""
        route = RouteFactory.create(started_at=None, finished_at=None)
        client.force_login(route.user)

        first = client.post(reverse("lines:route_share", args=[route.uuid])).json()
        client.post(reverse("lines:route_stop", args=[route.uuid]))
        again = client.post(reverse("lines:route_share", args=[route.uuid])).json()

        assert first["url"] == again["url"]
        route.refresh_from_db()
        assert route.line_is_live

    def test_refusals(self, client: Client) -> None:
        """403 signed out, 405 for a GET, 429 limited, 503 on collision."""
        trip = TripFactory.create()
        url = reverse("lines:trip_share", args=[trip.uuid])
        assert client.post(url).status_code == 403
        client.force_login(trip.created_by)
        assert client.get(url).status_code == 405
        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            assert client.post(url).status_code == 429
            assert (
                client.post(reverse("lines:route_stop", args=[trip.uuid])).status_code
                == 429
            )
        with patch("apps.trips.services.line_links._token_taken", return_value=True):
            assert client.post(url).status_code == 503
            route = RouteFactory.create(
                user=trip.created_by, started_at=None, finished_at=None
            )
            response = client.post(reverse("lines:route_share", args=[route.uuid]))
            assert response.status_code == 503

    def test_stop_signed_out_is_403(self, client: Client) -> None:
        """Every write needs an account."""
        route = RouteFactory.create()
        assert (
            client.post(reverse("lines:route_stop", args=[route.uuid])).status_code
            == 403
        )
        assert (
            client.post(reverse("lines:trip_stop", args=[route.uuid])).status_code
            == 403
        )
        assert (
            client.post(reverse("lines:route_share", args=[route.uuid])).status_code
            == 403
        )


def test_a_trips_day_is_its_own(client: Client) -> None:
    """trip_date is the trip's own day, for the eyebrow and the date row."""
    TripFactory.create(line_token=_TOKEN, date=datetime.date(2026, 12, 20))

    props = _properties(_payload(client))

    assert props["trip_date"] == "2026-12-20"
    assert "20 Dec" in props["trip_label"]


class TestOnlyASavedLineIsShared:
    """SNOW-1743: a line with a recorded time offers no Share line."""

    def test_a_recorded_trip_is_refused_409(self, client: Client) -> None:
        """Nothing is minted."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        response = client.post(reverse("lines:trip_share", args=[trip.uuid]))

        assert response.status_code == 409
        assert response.json() == {"error": "recording_not_shared"}
        trip.refresh_from_db()
        assert trip.line_token is None

    def test_a_recorded_route_is_refused_409(self, client: Client) -> None:
        """A Route with started_at."""
        route = RouteFactory.create()
        assert route.started_at is not None
        client.force_login(route.user)

        response = client.post(reverse("lines:route_share", args=[route.uuid]))

        assert response.status_code == 409
        route.refresh_from_db()
        assert route.line_token is None

    def test_an_untimed_upload_and_a_plan_still_share(self, client: Client) -> None:
        """Hugo's answer: an untimed upload keeps Share line."""
        route = RouteFactory.create(started_at=None, finished_at=None)
        plan = TripFactory.create(created_by=route.user)
        client.force_login(route.user)

        assert (
            client.post(reverse("lines:route_share", args=[route.uuid])).status_code
            == 200
        )
        assert (
            client.post(reverse("lines:trip_share", args=[plan.uuid])).status_code
            == 200
        )

    def test_a_link_sent_before_keeps_working(self, client: Client) -> None:
        """A recording's token minted before still opens the line."""
        TripFactory.create(tour=True, line_token=_TOKEN)

        assert _link(client).status_code == 302
        assert _payload(client).status_code == 200

    def test_stop_sharing_turns_it_off_for_good(self, client: Client) -> None:
        """Stop works on a recording; Share line cannot turn it back on."""
        trip = TripFactory.create(tour=True, line_token=_TOKEN)
        client.force_login(trip.created_by)

        assert client.post(reverse("lines:trip_stop", args=[trip.uuid])).json() == {
            "ok": True
        }
        assert (
            client.post(reverse("lines:trip_share", args=[trip.uuid])).status_code
            == 409
        )
        client.logout()
        assert _link(client).status_code == 410

    def test_a_plans_link_follows_its_recording(self, client: Client) -> None:
        """Shared as a plan, then given a recording: the link shows it."""
        user = UserFactory.create()
        plan = TripFactory.create(
            created_by=user, date=datetime.date(2026, 3, 13), duration=None
        )
        source = TripFactory.create(created_by=user, tour=True)
        client.force_login(user)
        shared = client.post(reverse("lines:trip_share", args=[plan.uuid]))
        assert shared.status_code == 200
        token = Trip.objects.get(pk=plan.pk).line_token
        assert token

        attach_recording(user, source, plan)
        client.logout()

        assert _link(client, token).status_code == 302
        payload = _properties(_payload(client, token))
        assert "recorded" in payload
