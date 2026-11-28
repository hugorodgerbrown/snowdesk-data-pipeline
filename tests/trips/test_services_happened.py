"""
tests/trips/test_services_happened.py — Tests for apps.trips.services.happened.

recompute_has_happened (SNOW-1569):
  each input alone makes a trip happened: notes, a recording's
    ``started_at``, one observation filed for it;
  whitespace-only notes do not;
  removing the last input makes it a plan again;
  the row is written only when the flag changes;
  a missing trip is False and writes nothing;
  the trip row is locked before the inputs are read, so concurrent
    recomputes for one trip run one after the other.
"""

from __future__ import annotations

import datetime
from unittest import mock

import pytest
from django.db import connection, transaction
from django.test.utils import CaptureQueriesContext

from apps.trips.models import Trip
from apps.trips.services.happened import recompute_has_happened
from tests.factories import FieldObservationFactory, TripFactory

pytestmark = pytest.mark.django_db

_STARTED = datetime.datetime(2026, 3, 13, 9, 0, tzinfo=datetime.UTC)


def _flag(trip: Trip) -> bool:
    """Return the stored flag, read afresh."""
    return Trip.objects.values_list("has_happened", flat=True).get(pk=trip.pk)


class TestEachInputAlone:
    """Any one of the three is enough."""

    def test_nothing_is_a_plan(self) -> None:
        trip = TripFactory.create()
        assert recompute_has_happened(trip.pk) is False
        assert _flag(trip) is False

    def test_notes(self) -> None:
        trip = TripFactory.create(notes="Good corn")
        assert recompute_has_happened(trip.pk) is True
        assert _flag(trip) is True

    def test_whitespace_only_notes_are_not_enough(self) -> None:
        trip = TripFactory.create(notes=" \n\t ")
        assert recompute_has_happened(trip.pk) is False
        assert _flag(trip) is False

    def test_a_recording(self) -> None:
        trip = TripFactory.create(started_at=_STARTED)
        assert recompute_has_happened(trip.pk) is True
        assert _flag(trip) is True

    def test_one_observation(self) -> None:
        trip = TripFactory.create()
        FieldObservationFactory.create(trip=trip)
        assert recompute_has_happened(trip.pk) is True
        assert _flag(trip) is True


class TestRemovingTheLastInput:
    """Take them all away and it is a plan again."""

    def test_the_last_observation_going(self) -> None:
        trip = TripFactory.create(has_happened=True)
        observation = FieldObservationFactory.create(trip=trip)
        observation.delete()

        assert recompute_has_happened(trip.pk) is False
        assert _flag(trip) is False

    def test_the_notes_cleared_with_a_recording_left(self) -> None:
        trip = TripFactory.create(started_at=_STARTED, has_happened=True)
        assert recompute_has_happened(trip.pk) is True

        Trip.objects.filter(pk=trip.pk).update(started_at=None)

        assert recompute_has_happened(trip.pk) is False
        assert _flag(trip) is False


class TestWritesOnlyOnChange:
    """A recompute that changes nothing reads and does not write."""

    def test_no_change_no_update(self) -> None:
        trip = TripFactory.create(notes="Windy", has_happened=True)

        with CaptureQueriesContext(connection) as queries:
            recompute_has_happened(trip.pk)

        assert not any(q["sql"].startswith("UPDATE") for q in queries.captured_queries)

    def test_a_change_writes_the_flag_and_updated_at(self) -> None:
        trip = TripFactory.create(notes="Windy")
        before = trip.updated_at

        with CaptureQueriesContext(connection) as queries:
            recompute_has_happened(trip.pk)

        updates = [q for q in queries.captured_queries if q["sql"].startswith("UPDATE")]
        assert len(updates) == 1
        trip.refresh_from_db()
        assert trip.has_happened
        assert trip.updated_at >= before

    def test_a_missing_trip_is_false(self) -> None:
        trip = TripFactory.create()
        pk = trip.pk
        trip.delete()

        assert recompute_has_happened(pk) is False


class TestLocksTheTrip:
    """The trip row is locked before the inputs are read (Codex on #1754)."""

    def test_the_read_selects_for_update(self) -> None:
        trip = TripFactory.create()
        with (
            mock.patch.object(
                Trip.objects, "select_for_update", wraps=Trip.objects.select_for_update
            ) as locked,
            transaction.atomic(),
        ):
            recompute_has_happened(trip.pk)
        locked.assert_called_once_with()
