"""
tests/trips/services/test_example.py — the sample shared trip (SNOW-1604).

Covers ``apps/trips/services/example.py``:
  - ``set_example_trip`` makes one trip, owned by the example owner, on the
    owner's copy of the Backside Mont Fort track, shared and marked, its
    meeting point at the Médran lift station with the stored three words.
  - The owner's organiser row is the one ``create_trip`` writes.
  - A second run changes nothing.
  - An existing owner route is reused, and an earlier example unmarked.
  - ``pending_example_trip_changes`` reads without writing, and agrees
    with what a run then does.

``build_slope_samples`` is patched on the upload worker's path, as the
``set_example_route`` tests do, so nothing asks the terrain origin.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from freezegun import freeze_time

from apps.routes.models import Route
from apps.routes.services.canonical import canonical_documents
from apps.routes.services.example import EXAMPLE_OWNER_EMAIL, example_owner
from apps.routes.services.routes import create_route
from apps.trips.models import Trip, TripParticipant
from apps.trips.services.example import (
    EXAMPLE_MEETING_LATITUDE,
    EXAMPLE_MEETING_LONGITUDE,
    EXAMPLE_MEETING_WHAT3WORDS,
    EXAMPLE_TRIP_DESCRIPTION,
    EXAMPLE_TRIP_NAME,
    EXAMPLE_TRIP_TRACK,
    ExampleTripChanges,
    example_trip,
    pending_example_trip_changes,
    set_example_trip,
)
from tests.factories import TripFactory

pytestmark = pytest.mark.django_db

_WORKER_BUILDER = "apps.routes.services.slope_segments.build_slope_samples"

RECORD: dict[str, Any] = {
    "window_m": 10.0,
    "stride_m": 25.0,
    "grid": "snowdesk-terrain-5m-3035",
    "points": [[7.4, 46.1], [7.41, 46.11]],
    "segments": [{"angle_deg": 34.2, "aspect_deg": 105.3}],
}


@pytest.fixture
def builder() -> Iterator[MagicMock]:
    """Patch the terrain sampler to return ``RECORD``.

    Yields:
        The patched builder.

    """
    with patch(_WORKER_BUILDER, return_value=RECORD) as patched:
        yield patched


@freeze_time("2026-12-01T08:00:00+00:00")
class TestSetExampleTrip:
    """``set_example_trip``: the only writer of the example trip."""

    def test_it_makes_the_example(self, builder: MagicMock) -> None:
        """One trip, the owner's, shared, at Médran, with its three words."""
        trip, changes = set_example_trip()

        assert changes == ExampleTripChanges(
            routes_created=1, trips_created=1, example_set=1
        )
        assert Trip.objects.count() == 1
        assert example_trip() == trip
        assert trip.created_by.email == EXAMPLE_OWNER_EMAIL
        assert not trip.created_by.has_usable_password()
        assert trip.route is not None
        assert trip.route.source_filename == EXAMPLE_TRIP_TRACK
        assert trip.name == EXAMPLE_TRIP_NAME
        assert trip.description == EXAMPLE_TRIP_DESCRIPTION
        assert trip.start_time.isoformat() == "09:00:00"
        assert trip.share_token
        assert trip.is_example
        trip.meeting_point.refresh_from_db()
        assert trip.meeting_point.latitude == pytest.approx(EXAMPLE_MEETING_LATITUDE)
        assert trip.meeting_point.longitude == pytest.approx(EXAMPLE_MEETING_LONGITUDE)
        assert trip.meeting_point.what3words == "bead.shout.tailwind"
        assert trip.meeting_point.what3words == EXAMPLE_MEETING_WHAT3WORDS
        assert trip.meeting_point.what3words_fetched_at is not None

    def test_the_organiser_row_is_create_trips(self, builder: MagicMock) -> None:
        """The owner is on the trip, and nobody else."""
        trip, _ = set_example_trip()

        assert list(TripParticipant.objects.for_trip(trip).values_list("user_id")) == [
            (trip.created_by_id,)
        ]

    def test_a_second_run_changes_nothing(self, builder: MagicMock) -> None:
        """Idempotent: one route, one trip, one token."""
        first, _ = set_example_trip()

        second, changes = set_example_trip()

        assert changes == ExampleTripChanges(
            routes_created=0, trips_created=0, example_set=0
        )
        assert not changes.any
        assert second.pk == first.pk
        assert second.share_token == first.share_token
        assert Trip.objects.count() == 1
        assert Route.objects.filter(source_filename=EXAMPLE_TRIP_TRACK).count() == 1

    def test_an_owner_route_already_there_is_reused(self, builder: MagicMock) -> None:
        """The route step is skipped when the owner already holds the track."""
        document = dict(canonical_documents())[EXAMPLE_TRIP_TRACK]
        route = create_route(
            example_owner(), document, source_filename=EXAMPLE_TRIP_TRACK
        )

        trip, changes = set_example_trip()

        assert changes.routes_created == 0
        assert trip.route_id == route.pk

    def test_an_earlier_example_is_unmarked(self, builder: MagicMock) -> None:
        """One example, ever: the old one becomes an ordinary trip."""
        earlier = TripFactory.create(example=True)

        trip, _ = set_example_trip()

        earlier.refresh_from_db()
        assert not earlier.is_example
        assert example_trip() == trip


@freeze_time("2026-12-01T08:00:00+00:00")
class TestPendingExampleTripChanges:
    """What a run would change, read without writing."""

    def test_an_empty_database_would_change_everything(self) -> None:
        """And asking creates not even the owner account."""
        changes = pending_example_trip_changes()

        assert changes == ExampleTripChanges(
            routes_created=1, trips_created=1, example_set=1
        )
        assert not get_user_model().objects.filter(email=EXAMPLE_OWNER_EMAIL).exists()

    def test_after_a_run_nothing_would_change(self, builder: MagicMock) -> None:
        """The plan agrees with the run."""
        set_example_trip()

        assert not pending_example_trip_changes().any

    def test_an_unmarked_trip_would_only_be_marked(self, builder: MagicMock) -> None:
        """A trip whose flag was cleared needs only the last step."""
        trip, _ = set_example_trip()
        Trip.objects.filter(pk=trip.pk).update(is_example=False)

        assert pending_example_trip_changes() == ExampleTripChanges(
            routes_created=0, trips_created=0, example_set=1
        )
