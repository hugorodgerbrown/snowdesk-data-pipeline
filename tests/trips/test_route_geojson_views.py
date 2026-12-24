"""
tests/trips/test_route_geojson_views.py — the SNOW-828 map endpoints.

The two endpoints behind "View on the map", split by who may ask:

trip_route_geojson (GET /trips/<uuid>/route.geojson):
  200 for the organiser and for a participant who joined;
  403 anonymous, 404 for a trip the requester is not on.

trip_share_route_geojson (GET /trips/s/<token>/route.geojson):
  200 for an ANONYMOUS link-holder who is not a participant — that is the
  whole point of the ticket, and the case that was unreachable before it;
  404 for an unknown, rotated or expired token, all three identically,
  matching ``trip_share_page``;
  429 past the (token, IP) rate limit.

Plus what both answer with: geometry from the SNAPSHOT, surviving the
source route's deletion, carrying the terrain model's heights where the
snapshot's slope record has them (SNOW-1043) — as does the trip page's own
inline payload; a ``page_url`` addressed the way its own caller
may address the trip (uuid for a participant, token for a link-holder);
and a ``Cache-Control`` that keeps it out of every shared cache —
``private, no-cache`` on the uuid endpoint, so the service worker may keep
a participant's own copy for a downloaded area (SNOW-965), and
``no-store`` on the token endpoint.

SNOW-1579, what the map's trip sheet reads: ``trip_date`` on both
endpoints, for a plan and for a tour, which the date row moves to, and
today for the example trip (SNOW-1604) whatever its stored day; a
tour's Feature without ``timing_summary`` or ``duration_s``, so the sheet
shows no times, while the trip page keeps its own Time line; and
``saved_route_uuid`` for the owner of the saved route alone — never a
participant, a link-holder, or a trip with no route saved.

The rate-limit test patches ``is_ratelimited`` rather than spending a real
budget, for the reason ``test_share_views.py`` states: ``RATELIMIT_ENABLE``
is False under the development settings this suite runs on.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from django.test import Client
from django.urls import reverse
from freezegun import freeze_time

from apps.accounts.identity import PRINCIPAL_RESPONSE_HEADER
from apps.routes.services.canonical import CANONICAL_DIR
from apps.routes.services.edits import edit_recording
from apps.routes.services.gpx import parse_gpx
from apps.trips.models import Trip
from apps.trips.services.participants import join_trip
from apps.trips.services.shares import mint_trip_share
from apps.trips.views import _trip_map_payload
from tests.factories import AccountFactory, RouteFactory, TripFactory, UserFactory
from tests.trips.recordings import verbier_trip
from track.terrain_heights import climb_totals, terrain_points

# Well before TripFactory's default date, so a minted link is live.
_NOW = "2026-01-10T09:00:00+00:00"


def _route_feature(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the LineString Feature from a FeatureCollection payload."""
    feature: dict[str, Any] = next(
        f for f in payload["features"] if f["properties"]["kind"] == "route"
    )
    return feature


def _meeting_feature(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the Point Feature from a FeatureCollection payload."""
    feature: dict[str, Any] = next(
        f for f in payload["features"] if f["properties"]["kind"] == "meeting"
    )
    return feature


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTripRouteGeojson:
    """GET /trips/<uuid>/route.geojson — for somebody on the trip."""

    def test_the_organiser_gets_the_route(self, client: Client) -> None:
        """The organiser holds a participant row from creation."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response.status_code == 200
        payload = response.json()
        assert payload["type"] == "FeatureCollection"
        assert _route_feature(payload)["geometry"]["coordinates"] == trip.points

    def test_a_participant_who_joined_gets_the_route(self, client: Client) -> None:
        """Scoped by MEMBERSHIP, not authorship."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        joiner = UserFactory.create()
        join_trip(joiner, trip)
        client.force_login(joiner)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response.status_code == 200

    def test_anonymous_is_refused(self, client: Client) -> None:
        """403 rather than a sign-in redirect: a script reads this, not a person."""
        trip = TripFactory.create()

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response.status_code == 403

    def test_somebody_not_on_the_trip_gets_404(self, client: Client) -> None:
        """Not-yours and doesn't-exist answer identically."""
        trip = TripFactory.create()
        client.force_login(UserFactory.create())

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response.status_code == 404

    def test_the_page_url_is_uuid_addressed(self, client: Client) -> None:
        """A participant has the uuid, and the banner links them to it."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert _route_feature(response.json())["properties"]["page_url"] == reverse(
            "trips:detail", args=[trip.uuid]
        )

    def test_it_is_private_and_revalidated(self, client: Client) -> None:
        """Never shared, always revalidated, but keepable by its own reader.

        SNOW-965: ``private, no-cache`` rather than ``no-store``, so the
        service worker can carry a participant's route offline.
        """
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response["Cache-Control"] == "private, no-cache"

    def test_it_names_its_viewer_as_the_page_meta_does(self, client: Client) -> None:
        """SNOW-965: the worker stamps a kept copy from this header.

        The same ``Account.uuid`` the ``pwa-user-id`` meta carries, so a
        route is stamped for the viewer it was rendered for and never from
        a principal the worker read asynchronously.
        """
        account = AccountFactory.create()
        trip = TripFactory.create(created_by=account.user)
        client.force_login(account.user)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response[PRINCIPAL_RESPONSE_HEADER] == str(account.uuid)

    def test_a_viewer_with_no_account_is_named_by_no_header(
        self, client: Client
    ) -> None:
        """No identity, no header — which the worker reads as "do not keep"."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert not response.has_header(PRINCIPAL_RESPONSE_HEADER)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTripShareRouteGeojson:
    """GET /trips/s/<token>/route.geojson — for somebody holding the link."""

    def test_an_anonymous_link_holder_gets_the_route(self, client: Client) -> None:
        """The case SNOW-828 exists for: a recipient who has not joined.

        ``routes:geojson`` is owner-scoped, so before this endpoint there
        was no route on the map for this person to focus at all.
        """
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        response = client.get(
            reverse("trips:share_route_geojson", args=[trip.share_token])
        )

        assert response.status_code == 200
        payload = response.json()
        assert _route_feature(payload)["geometry"]["coordinates"] == trip.points
        assert _meeting_feature(payload)["geometry"]["coordinates"] == [
            trip.meeting_point.longitude,
            trip.meeting_point.latitude,
        ]

    def test_it_is_never_stored(self, client: Client) -> None:
        """A link-holder's answer is never kept — SNOW-965 left this alone."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        response = client.get(
            reverse("trips:share_route_geojson", args=[trip.share_token])
        )

        assert response["Cache-Control"] == "no-store"

    def test_it_names_no_viewer(self, client: Client) -> None:
        """SNOW-965: never kept, so it never attests a principal — even signed in."""
        account = AccountFactory.create()
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        client.force_login(account.user)

        response = client.get(
            reverse("trips:share_route_geojson", args=[trip.share_token])
        )

        assert not response.has_header(PRINCIPAL_RESPONSE_HEADER)

    def test_somebody_without_the_link_cannot_guess_it(self, client: Client) -> None:
        """An unknown token is a 404, like every other dead link."""
        TripFactory.create()

        response = client.get(
            reverse("trips:share_route_geojson", args=["not-a-real-token"])
        )

        assert response.status_code == 404

    def test_a_rotated_token_draws_nothing(self, client: Client) -> None:
        """Sharing again stops the old map link, not just the old page."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        token = trip.share_token
        mint_trip_share(trip.created_by, trip.uuid)

        response = client.get(reverse("trips:share_route_geojson", args=[token]))

        assert response.status_code == 404

    def test_an_expired_token_draws_nothing(self, client: Client) -> None:
        """A link past its expiry draws nothing — see share_expiry_for."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()
        token = trip.share_token
        trip.share_expires_at = datetime.datetime(
            2026, 1, 9, tzinfo=datetime.timezone.utc
        )
        trip.save(update_fields=["share_expires_at"])

        response = client.get(reverse("trips:share_route_geojson", args=[token]))

        assert response.status_code == 404

    def test_the_page_url_is_token_addressed(self, client: Client) -> None:
        """A link-holder must never be handed the uuid."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        response = client.get(
            reverse("trips:share_route_geojson", args=[trip.share_token])
        )

        page_url = _route_feature(response.json())["properties"]["page_url"]
        assert page_url == reverse("trips:share_page", args=[trip.share_token])
        assert str(trip.uuid) not in response.content.decode()

    def test_it_answers_429_past_the_rate_limit(self, client: Client) -> None:
        """The same token-guessing surface as the share page, so the same key."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        with patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
            response = client.get(
                reverse("trips:share_route_geojson", args=[trip.share_token])
            )

        assert response.status_code == 429


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheGeometryIsTheSnapshot:
    """The snapshot is the trip — never the ``route`` FK."""

    def test_it_survives_the_organiser_deleting_the_source_route(
        self, client: Client
    ) -> None:
        """A trip outlives the route it was planned from (SNOW-820)."""
        trip = TripFactory.create()
        expected = list(trip.points)
        assert trip.route is not None
        trip.route.delete()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert response.status_code == 200
        assert _route_feature(response.json())["geometry"]["coordinates"] == expected


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheControlOnThePage:
    """The map control ships to both trip surfaces, addressed differently."""

    def test_the_object_page_links_by_uuid(self, client: Client) -> None:
        """A participant has the uuid, so the participant endpoint serves it."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:detail", args=[trip.uuid]))

        assert f"?trip={trip.uuid}" in response.content.decode()

    def test_the_share_page_links_by_token(self, client: Client) -> None:
        """And a link-holder gets the token, never the uuid."""
        trip = TripFactory.create()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        response = client.get(reverse("trips:share_page", args=[trip.share_token]))

        body = response.content.decode()
        assert f"?trip_share={trip.share_token}" in body
        assert str(trip.uuid) not in body


_SLOPE_RECORD = (
    Path(__file__).parent.parent
    / "routes"
    / "fixtures"
    / "slope_records"
    / "mont-fort-backside.json"
)


def _backside_trip(*, with_heights: bool = True) -> Trip:
    """Return a trip whose snapshot is the Mont Fort – Backside tour.

    Args:
        with_heights: Whether the snapshot's slope record keeps its
            ``heights`` — False is a record sampled before SNOW-1043.

    Returns:
        The trip, with the recorded ascent and descent in its columns.

    """
    parsed = parse_gpx((CANONICAL_DIR / "mont-fort-backside.gpx").read_bytes())
    record = json.loads(_SLOPE_RECORD.read_text())
    if not with_heights:
        del record["heights"]
    return TripFactory.create(
        points=parsed.points,
        bounds=parsed.bounds,
        ascent_m=parsed.ascent_m,
        descent_m=parsed.descent_m,
        slope_samples=record,
    )


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheHeightsAreTheModels:
    """SNOW-1043: a trip's heights on the wire come from the terrain model."""

    def test_the_map_endpoint_serves_model_heights(self, client: Client) -> None:
        """Coordinates and totals follow the model, not the altimeter."""
        trip = _backside_trip()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        feature = _route_feature(response.json())
        points = terrain_points(trip.points, trip.slope_samples)
        ascent_m, descent_m = climb_totals(points)
        assert feature["geometry"]["coordinates"] == points
        assert feature["properties"]["ascent_m"] == ascent_m
        assert feature["properties"]["descent_m"] == descent_m
        assert ascent_m is not None and trip.ascent_m is not None
        assert ascent_m < trip.ascent_m

    def test_the_map_endpoint_carries_the_route_drawing(self, client: Client) -> None:
        """SNOW-1213: the map draws the trip's legs and opens its panel.

        The slope record and the legs are the trip page's own, so the map
        and the trip page draw one track the same way, and the legs index
        the geometry sent beside them.
        """
        trip = _backside_trip()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        feature = _route_feature(response.json())
        inline = _trip_map_payload(trip)["route"]["properties"]
        assert feature["properties"]["legs"] == inline["legs"]
        assert feature["properties"]["slope"] == inline["slope"]
        last = feature["properties"]["legs"][-1]
        assert last["point_to"] == len(feature["geometry"]["coordinates"]) - 1

    def test_the_inline_payload_serves_model_heights(self) -> None:
        """The trip page's own map reads the same series as the map's."""
        trip = _backside_trip()

        route = _trip_map_payload(trip)["route"]

        points = terrain_points(trip.points, trip.slope_samples)
        assert route["geometry"]["coordinates"] == points
        assert (route["properties"]["ascent_m"], route["properties"]["descent_m"]) == (
            climb_totals(points)
        )

    def test_a_record_without_heights_serves_the_snapshot(self) -> None:
        """A record sampled before SNOW-1043 changes nothing."""
        trip = _backside_trip(with_heights=False)

        route = _trip_map_payload(trip)["route"]

        assert route["geometry"]["coordinates"] == trip.points
        assert route["properties"]["ascent_m"] == trip.ascent_m
        assert route["properties"]["descent_m"] == trip.descent_m


def _share(trip: Trip) -> str:
    """Mint ``trip``'s link and return its token."""
    mint_trip_share(trip.created_by, trip.uuid)
    trip.refresh_from_db()
    assert trip.share_token is not None
    return trip.share_token


def _uuid_props(client: Client, trip: Trip) -> dict[str, Any]:
    """Return the route Feature's properties off the uuid endpoint."""
    response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))
    assert response.status_code == 200
    props: dict[str, Any] = _route_feature(response.json())["properties"]
    return props


def _token_props(client: Client, token: str) -> dict[str, Any]:
    """Return the route Feature's properties off the share endpoint."""
    response = client.get(reverse("trips:share_route_geojson", args=[token]))
    assert response.status_code == 200
    props: dict[str, Any] = _route_feature(response.json())["properties"]
    return props


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheTripsDay:
    """SNOW-1579: ``trip_date``, the day the map's date row moves to."""

    @pytest.mark.parametrize("tour", [False, True], ids=["plan", "tour"])
    def test_the_uuid_endpoint_names_the_day(self, client: Client, tour: bool) -> None:
        """For a plan and for a tour, read by somebody on the trip."""
        trip = TripFactory.create(tour=tour)
        client.force_login(trip.created_by)

        assert _uuid_props(client, trip)["trip_date"] == trip.date.isoformat()

    @pytest.mark.parametrize("tour", [False, True], ids=["plan", "tour"])
    def test_the_share_endpoint_names_the_day(self, client: Client, tour: bool) -> None:
        """A link-holder's map moves to the trip's day too."""
        trip = TripFactory.create(tour=tour)
        token = _share(trip)

        assert _token_props(client, token)["trip_date"] == trip.date.isoformat()

    @pytest.mark.parametrize(
        ("tour", "recorded"), [(False, False), (True, True)], ids=["plan", "tour"]
    )
    def test_both_endpoints_say_whether_it_is_a_recording(
        self, client: Client, tour: bool, recorded: bool
    ) -> None:
        """SNOW-1742: ``recorded`` decides whether closing keeps a new day.

        True only for a trip with a recording (``started_at``), on the
        uuid endpoint and for a link-holder alike.
        """
        trip = TripFactory.create(tour=tour)
        token = _share(trip)
        client.force_login(trip.created_by)

        assert _uuid_props(client, trip)["recorded"] is recorded
        client.logout()
        assert _token_props(client, token)["recorded"] is recorded

    def test_an_untimed_trip_that_happened_is_not_a_recording(
        self, client: Client
    ) -> None:
        """SNOW-1742: no ``started_at``, no recording, whatever happened."""
        trip = TripFactory.create(has_happened=True, started_at=None)
        client.force_login(trip.created_by)

        assert _uuid_props(client, trip)["recorded"] is False

    def test_the_example_names_today(self, client: Client) -> None:
        """SNOW-1604: the example is always today's, whatever it stores."""
        trip = TripFactory.create(example=True, date=datetime.date(2025, 3, 14))
        assert trip.share_token is not None

        props = _token_props(client, trip.share_token)

        assert props["trip_date"] == "2026-01-10"
        trip.refresh_from_db()
        assert trip.date == datetime.date(2025, 3, 14)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestNoTimesOnTheSheet:
    """SNOW-1579: the map's sheet has no times; the trip page keeps them."""

    def test_a_tours_collection_carries_no_timing(self, client: Client) -> None:
        """No ``timing_summary``, so no stop marks; no ``duration_s``."""
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        props = _uuid_props(client, tour)

        assert "timing_summary" not in props
        assert "duration_s" not in props

    def test_the_trip_page_shows_its_times_in_the_review(self, client: Client) -> None:
        """SNOW-1571's page reads the recording, not this Feature.

        SNOW-1584 dropped the Time line under the title; the review's
        timeline is where a recorded trip's times are read.
        """
        tour = verbier_trip()
        client.force_login(tour.created_by)

        body = client.get(reverse("trips:detail", args=[tour.uuid])).content.decode()

        assert 'data-testid="trip-time-line"' not in body
        assert 'data-testid="explorer-timeline"' in body


@freeze_time(_NOW)
@pytest.mark.django_db
class TestTheSavedRoute:
    """SNOW-1579: ``saved_route_uuid``, for the route's owner alone."""

    def _saved(self) -> tuple[Trip, Any]:
        """Return a tour and the route its organiser saved from it."""
        route = RouteFactory.create(skied=True)
        trip = route.skied_on_trip
        assert trip is not None
        return trip, route

    def test_the_owner_gets_it(self, client: Client) -> None:
        """The map selects this route rather than drawing the trip."""
        trip, route = self._saved()
        client.force_login(trip.created_by)

        assert _uuid_props(client, trip)["saved_route_uuid"] == str(route.uuid)

    def test_another_participant_does_not(self, client: Client) -> None:
        """The route is not theirs to open."""
        trip, _route = self._saved()
        friend = UserFactory.create()
        join_trip(friend, trip)
        client.force_login(friend)

        assert "saved_route_uuid" not in _uuid_props(client, trip)

    def test_a_link_holder_does_not(self, client: Client) -> None:
        """The share endpoint never carries it."""
        trip, _route = self._saved()
        token = _share(trip)

        assert "saved_route_uuid" not in _token_props(client, token)

    def test_no_saved_route_none_named(self, client: Client) -> None:
        """A tour nobody saved a route from carries none."""
        tour = TripFactory.create(tour=True)
        client.force_login(tour.created_by)

        assert "saved_route_uuid" not in _uuid_props(client, tour)


@freeze_time(_NOW)
@pytest.mark.django_db
class TestAKeptLineWithGaps:
    """SNOW-1732: the trip's route Feature and its share carry ``breaks``."""

    def _gapped(self) -> Any:
        """Return a tour edited to two windows."""
        trip = TripFactory.create(tour=True, date=datetime.date(2026, 3, 13))
        edit_recording(
            Trip,
            trip.pk,
            enqueue_walk=lambda _: None,
            kept=[[0.0, 800.0], [1500.0, 2500.0]],
        )
        trip.refresh_from_db()
        return trip

    def test_the_route_feature_carries_its_breaks(self, client: Client) -> None:
        """In the geometry's vertex indices, as the render holds them."""
        trip = self._gapped()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        feature = _route_feature(response.json())
        assert feature["properties"]["breaks"] == trip.track_render["breaks"]

    def test_the_shared_route_carries_them_too(self, client: Client) -> None:
        """A link-holder's drawing joins no two stretches either."""
        trip = self._gapped()
        mint_trip_share(trip.created_by, trip.uuid)
        trip.refresh_from_db()

        response = client.get(
            reverse("trips:share_route_geojson", args=[trip.share_token])
        )

        feature = _route_feature(response.json())
        assert feature["properties"]["breaks"] == trip.track_render["breaks"]

    def test_a_line_with_no_gap_has_no_key(self, client: Client) -> None:
        """Every line before SNOW-1732 is drawn as it was."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        response = client.get(reverse("trips:route_geojson", args=[trip.uuid]))

        assert "breaks" not in _route_feature(response.json())["properties"]
