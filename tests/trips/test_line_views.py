"""
tests/trips/test_line_views.py — the map's trip lines feed (SNOW-1731).

trip_lines_geojson (GET /trips/lines.geojson): every trip the reader is on,
organised or joined, as its line at rest. Recorded when the trip has
``started_at``; Planned otherwise, a past trip with only notes included. A
recorded line is cut at its lift rides into a ``line`` and a ``lift``
Feature. 403 signed out, ``private, no-store``, and one query for the
trips however many there are, plus one for every trip whose render is stale.

SNOW-1742: every Feature carries its trip's ``date``; a recorded ``line``
Feature also carries ``distance_m`` and the render's ``descent_m``.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.identity import PRINCIPAL_RESPONSE_HEADER
from apps.routes.services.edits import edit_recording
from apps.trips.models import Trip
from tests.factories import (
    AccountFactory,
    TripFactory,
    TripParticipantFactory,
    UserFactory,
)
from tests.trips.recordings import verbier_trip

URL = "trips:lines_geojson"


def _features(client: Client) -> list[dict[str, Any]]:
    """Return the feed's Features for the signed-in client."""
    response = client.get(reverse(URL))
    assert response.status_code == 200
    features: list[dict[str, Any]] = response.json()["features"]
    return features


def _render(trip: Any) -> dict[str, Any]:
    """Return the trip's stored render, which the factories always set."""
    render: dict[str, Any] | None = trip.track_render
    assert render is not None
    return render


def _of(features: list[dict[str, Any]], trip: Any) -> list[dict[str, Any]]:
    """Return the Features of one trip."""
    return [f for f in features if f["properties"]["trip_uuid"] == str(trip.uuid)]


@pytest.mark.django_db
class TestTripLinesGeojson:
    """GET /trips/lines.geojson."""

    def test_a_plan_is_planned(self, client: Client) -> None:
        """No recording: one Planned line, on the stored render's geometry."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        [feature] = _of(_features(client), trip)

        assert feature["properties"] == {
            "trip_uuid": str(trip.uuid),
            "kind": "planned",
            "role": "line",
            "date": trip.date.isoformat(),
        }
        assert feature["geometry"] == {
            "type": "MultiLineString",
            "coordinates": [_render(trip)["geometry"]],
        }

    def test_a_past_trip_with_notes_and_no_recording_is_planned(
        self, client: Client
    ) -> None:
        """It stays Planned until a recording is added (Hugo, 23 Dec)."""
        trip = TripFactory.create(
            date=datetime.date(2025, 1, 4), notes="Great snow", has_happened=True
        )
        client.force_login(trip.created_by)

        [feature] = _of(_features(client), trip)

        assert feature["properties"]["kind"] == "planned"

    def test_a_timed_recording_without_lifts_is_one_recorded_line(
        self, client: Client
    ) -> None:
        """``started_at`` makes it Recorded; with no ride there is no lift."""
        trip = TripFactory.create(tour=True)
        client.force_login(trip.created_by)

        features = _of(_features(client), trip)

        assert [f["properties"]["role"] for f in features] == ["line"]
        assert features[0]["properties"]["kind"] == "recorded"

    def test_a_recording_is_cut_at_its_lift_rides(self, client: Client) -> None:
        """The rides are their own Feature, the stretches between them another."""
        trip = verbier_trip()
        rides = _render(trip)["lift_ranges"]
        geometry = _render(trip)["geometry"]
        client.force_login(trip.created_by)

        features = _of(_features(client), trip)

        by_role = {f["properties"]["role"]: f for f in features}
        assert set(by_role) == {"line", "lift"}
        assert all(f["properties"]["kind"] == "recorded" for f in features)
        lifts = by_role["lift"]["geometry"]["coordinates"]
        assert len(lifts) == len(rides)
        first = rides[0]
        assert lifts[0] == geometry[first["point_from"] : first["point_to"] + 1]
        # The line keeps every point outside the rides, ends included.
        lines = by_role["line"]["geometry"]["coordinates"]
        assert lines[0][0] == geometry[0]
        assert lines[-1][-1] == geometry[-1]

    def test_every_feature_carries_its_day(self, client: Client) -> None:
        """SNOW-1742: the trip's own date, as stored, on line and lift alike."""
        trip = verbier_trip()
        client.force_login(trip.created_by)

        features = _of(_features(client), trip)

        assert {f["properties"]["role"] for f in features} == {"line", "lift"}
        assert {f["properties"]["date"] for f in features} == {trip.date.isoformat()}

    def test_a_recorded_line_carries_its_figures(self, client: Client) -> None:
        """SNOW-1742: length and the render's descent; the lift carries neither."""
        trip = verbier_trip()
        client.force_login(trip.created_by)

        by_role = {f["properties"]["role"]: f for f in _of(_features(client), trip)}

        line = by_role["line"]["properties"]
        assert line["distance_m"] == trip.distance_m
        assert line["descent_m"] == _render(trip)["descent_m"]
        assert "distance_m" not in by_role["lift"]["properties"]
        assert "descent_m" not in by_role["lift"]["properties"]

    def test_the_descent_is_the_renders_not_the_stored_column(
        self, client: Client
    ) -> None:
        """SNOW-1742: the figure the trip's sheet shows, from the terrain model."""
        trip = TripFactory.create(tour=True)
        render = _render(trip)
        Trip.objects.filter(pk=trip.pk).update(
            descent_m=(render["descent_m"] or 0) + 500.0
        )
        client.force_login(trip.created_by)

        [feature] = _of(_features(client), trip)

        assert feature["properties"]["descent_m"] == render["descent_m"]

    def test_an_unknown_descent_is_null(self, client: Client) -> None:
        """SNOW-1742: a render with no descent sends null, not zero."""
        trip = TripFactory.create(tour=True)
        render = {**_render(trip), "descent_m": None}
        Trip.objects.filter(pk=trip.pk).update(track_render=render)
        client.force_login(trip.created_by)

        [feature] = _of(_features(client), trip)

        assert feature["properties"]["descent_m"] is None

    def test_a_planned_line_carries_no_figures(self, client: Client) -> None:
        """SNOW-1742: only a recorded line is summed by the key."""
        trip = TripFactory.create()
        client.force_login(trip.created_by)

        [feature] = _of(_features(client), trip)

        assert "distance_m" not in feature["properties"]

    def test_a_joined_trip_is_included(self, client: Client) -> None:
        """Scoped by participation, not authorship."""
        trip = TripFactory.create()
        joiner = UserFactory.create()
        TripParticipantFactory.create(trip=trip, user=joiner)
        client.force_login(joiner)

        assert len(_of(_features(client), trip)) == 1

    def test_another_users_trip_is_not(self, client: Client) -> None:
        """A trip the reader is not on is never drawn."""
        TripFactory.create()
        client.force_login(UserFactory.create())

        assert _features(client) == []

    def test_signed_out_is_refused(self, client: Client) -> None:
        """403, as the other map feeds answer a script."""
        response = client.get(reverse(URL))

        assert response.status_code == 403

    def test_it_is_private_and_not_kept(self, client: Client) -> None:
        """One account's days: never in a shared cache, and named for them."""
        account = AccountFactory.create()
        TripFactory.create(created_by=account.user)
        client.force_login(account.user)

        response = client.get(reverse(URL))

        assert response["Cache-Control"] == "private, no-store"
        assert response[PRINCIPAL_RESPONSE_HEADER] == str(account.uuid)

    def test_the_query_count_does_not_grow_with_trips(self, client: Client) -> None:
        """One query reads every trip, with its render."""
        user = UserFactory.create()
        TripFactory.create(created_by=user)
        client.force_login(user)
        client.get(reverse(URL))
        with CaptureQueriesContext(connection) as one:
            client.get(reverse(URL))

        TripFactory.create(created_by=user)
        TripFactory.create(created_by=user, tour=True)
        with CaptureQueriesContext(connection) as three:
            features = _features(client)

        assert len(features) == 3
        assert len(three) == len(one)

    def test_stale_renders_are_rebuilt_without_a_query_each(
        self, client: Client
    ) -> None:
        """A stale render is rebuilt from the track, read in one more query."""
        user = UserFactory.create()
        first = TripFactory.create(created_by=user)
        expected = _render(first)["geometry"]
        Trip.objects.filter(pk=first.pk).update(track_render=None)
        client.force_login(user)
        client.get(reverse(URL))
        with CaptureQueriesContext(connection) as one:
            features = _features(client)

        assert _of(features, first)[0]["geometry"]["coordinates"] == [expected]

        for tour in (False, True):
            trip = TripFactory.create(created_by=user, tour=tour)
            Trip.objects.filter(pk=trip.pk).update(track_render=None)
        with CaptureQueriesContext(connection) as three:
            features = _features(client)

        assert len(features) == 3
        assert len(three) == len(one)


@pytest.mark.django_db
def test_a_kept_line_with_gaps_is_drawn_in_stretches(client: Client) -> None:
    """SNOW-1732: one line per stretch, none across the gap."""
    user = UserFactory.create()
    trip = TripFactory.create(created_by=user, tour=True)
    edit_recording(
        Trip,
        trip.pk,
        enqueue_walk=lambda _: None,
        kept=[[0.0, 800.0], [1500.0, 2500.0]],
    )
    trip.refresh_from_db()
    client.force_login(user)

    (line,) = _of(_features(client), trip)

    geometry = _render(trip)["geometry"]
    (gap,) = _render(trip)["breaks"]
    assert line["geometry"]["coordinates"] == [geometry[:gap], geometry[gap:]]
