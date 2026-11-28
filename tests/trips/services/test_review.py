"""
tests/trips/services/test_review.py — a trip's recorded line, reviewed (SNOW-1571).

Covers ``apps/trips/services/review.py``: ``trip_review`` answers None for a
plan and for a trip whose line has no times, and for the Verbier recording
the Explorer's legs, key, timeline and stops, with the name, distance and
ascent the page's payload needs.
"""

from __future__ import annotations

import pytest

from apps.trips.services.review import trip_review
from tests.factories import TripFactory
from tests.trips.recordings import verbier_trip

pytestmark = pytest.mark.django_db


class TestTripReview:
    """``trip_review``: the Explorer's analysis, from a stored trip."""

    def test_a_plan_has_none(self) -> None:
        """A plan's line carries no times, so it has no review."""
        assert trip_review(TripFactory.create()) is None

    def test_an_untimed_trip_has_none(self) -> None:
        """A trip whose line has no timing keeps the plain line."""
        trip = verbier_trip(timing=None)

        assert trip.has_happened
        assert trip_review(trip) is None

    def test_a_timed_trip_has_its_day(self) -> None:
        """The legs, the key, the timeline and the stops, as on the Explorer."""
        trip = verbier_trip()

        review = trip_review(trip)

        assert review is not None
        assert review.timed is True
        assert review.legs
        assert [entry["kind"] for entry in review.key] == ["lift", "climb", "descent"]
        assert review.key[0]["count"] == 5
        assert review.timeline
        assert review.payload["timeline"]["blocks"]
        assert review.stops
        assert review.timeline_length

    def test_the_payload_carries_the_trips_figures(self) -> None:
        """The name, distance and ascent come from the trip's stored line."""
        trip = verbier_trip()

        review = trip_review(trip)

        assert review is not None
        assert review.name == "Verbier lifts"
        assert review.distance_m == trip.distance_m
        assert review.payload["route"]["properties"]["distance_m"] == trip.distance_m
        assert review.ascent_m == trip.climb.ascent_m
        assert review.started_at == trip.started_at
        assert review.payload["bounds"] == trip.bounds
