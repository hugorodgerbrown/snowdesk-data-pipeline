"""
tests/trips/test_migrations.py — Tests for apps.trips data migrations.

trips.0004_trip_duration.fill_duration_from_source_route:
  a trip whose route is still there and still matches gets the route's
    elapsed time;
  a trip whose route was deleted keeps its null;
  a trip whose route is untimed keeps its null;
  a trip whose snapshot no longer matches the route's geometry keeps its
    null, because a route that has moved on is a different track and its
    recording time does not describe this trip's day;
  a non-positive span is skipped rather than written as a zero;
  a re-run is idempotent.

trips.0009_trip_has_happened.derive_has_happened (SNOW-1569):
  notes, a recording and an observation each make a trip; blank notes do
    not; a trip closed by an empty Submit becomes a plan again; a re-run
    is idempotent.

trips.0011_trip_planned_estimate.backfill_planned_duration (SNOW-1570):
  a plan's duration is copied into planned_duration; a trip that has
  happened, an untimed plan and a plan with an estimate already are left
  alone; a re-run is idempotent.

The migration's own function is called directly with a stand-in ``apps``
registry rather than run through Django's migration executor, matching
tests/routes/test_migrations.py: the behaviour under test is the guard
logic, and the executor would add a schema rebuild per test for nothing.
``schema_editor`` is unused by the function and passed as None.
"""

from __future__ import annotations

import datetime
from importlib import import_module
from typing import Any

import pytest

from apps.observations.models import FieldObservation
from apps.trips.models import Trip
from tests.factories import FieldObservationFactory, RouteFactory, TripFactory

# ``import_module`` rather than a plain import: the module name starts with
# a digit, so it is not a legal Python identifier.
_MIGRATION = import_module("apps.trips.migrations.0004_trip_duration")

_STARTED = datetime.datetime(2026, 3, 13, 9, 0, tzinfo=datetime.UTC)
_FINISHED = datetime.datetime(2026, 3, 13, 15, 0, tzinfo=datetime.UTC)


class _StubApps:
    """Minimal stand-in for the historical app registry.

    ``fill_duration_from_source_route`` only ever asks for the ``Trip``
    model, and the concrete one is a faithful stand-in: the migration
    reads ``route``, ``points`` and ``duration``, none of which has moved
    since this migration was written.
    """

    def get_model(self, app_label: str, model_name: str) -> Any:
        """Return the concrete model for the requested label.

        Args:
            app_label: The app label being asked for.
            model_name: The model name being asked for.

        Returns:
            The ``Trip`` model.

        """
        assert (app_label, model_name) == ("trips", "Trip")
        return Trip


def _run_backfill() -> None:
    """Invoke the migration's backfill against the test database."""
    _MIGRATION.fill_duration_from_source_route(_StubApps(), None)


@pytest.mark.django_db
class TestFillDurationFromSourceRoute:
    """The one-off backfill of Trip.duration onto pre-existing rows."""

    def test_fills_from_a_route_that_still_matches(self) -> None:
        """The ordinary case: route present, timed, geometry unchanged."""
        route = RouteFactory.create(started_at=_STARTED, finished_at=_FINISHED)
        trip = TripFactory.create(route=route, points=route.points, duration=None)

        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration == datetime.timedelta(hours=6)

    def test_a_deleted_route_leaves_the_null(self) -> None:
        """``route`` is SET_NULL, so there is nothing left to read."""
        trip = TripFactory.create(route=None, duration=None)

        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration is None

    def test_an_untimed_route_leaves_the_null(self) -> None:
        """No per-point times in the source file, so no figure to copy."""
        route = RouteFactory.create(started_at=None, finished_at=None)
        trip = TripFactory.create(route=route, points=route.points, duration=None)

        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration is None

    def test_a_diverged_snapshot_leaves_the_null(self) -> None:
        """A route whose geometry has moved on is a different track.

        The same pairing guard ``_inherited_record`` uses for the slope
        record. Filling from it would put one track's recording time
        against another track's day.
        """
        route = RouteFactory.create(started_at=_STARTED, finished_at=_FINISHED)
        trip = TripFactory.create(
            route=route,
            points=[[7.9, 46.9, 2000.0], [7.91, 46.91, 2100.0]],
            duration=None,
        )

        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration is None

    def test_a_non_positive_span_is_skipped(self) -> None:
        """Two identical stamps are a recording artefact, not a day."""
        route = RouteFactory.create(started_at=_STARTED, finished_at=_STARTED)
        trip = TripFactory.create(route=route, points=route.points, duration=None)

        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration is None

    def test_a_second_run_changes_nothing(self) -> None:
        """Idempotent: a re-run writes the same figure it already wrote."""
        route = RouteFactory.create(started_at=_STARTED, finished_at=_FINISHED)
        trip = TripFactory.create(route=route, points=route.points, duration=None)

        _run_backfill()
        _run_backfill()

        trip.refresh_from_db()
        assert trip.duration == datetime.timedelta(hours=6)


# ``import_module`` rather than a plain import, as above.
_HAPPENED = import_module("apps.trips.migrations.0009_trip_has_happened")


class _HappenedApps:
    """Stand-in registry for ``derive_has_happened`` (SNOW-1569).

    It asks for ``Trip`` and ``FieldObservation``; the concrete models are
    faithful stand-ins, since it reads only ``notes``, ``started_at``,
    ``has_happened`` and the observation's ``trip``.
    """

    def get_model(self, app_label: str, model_name: str) -> Any:
        """Return the concrete model for the requested label.

        Args:
            app_label: The app label being asked for.
            model_name: The model name being asked for.

        Returns:
            ``Trip`` or ``FieldObservation``.

        """
        models = {
            ("trips", "Trip"): Trip,
            ("observations", "FieldObservation"): FieldObservation,
        }
        return models[(app_label, model_name)]


def _derive() -> None:
    """Invoke the 0009 derivation against the test database."""
    _HAPPENED.derive_has_happened(_HappenedApps(), None)


def _flag(trip: Trip) -> bool:
    """Return the stored flag, read afresh."""
    return Trip.objects.values_list("has_happened", flat=True).get(pk=trip.pk)


@pytest.mark.django_db
class TestDeriveHasHappened:
    """trips.0009: has_happened derived for every trip from three inputs."""

    def test_each_input_makes_a_trip(self) -> None:
        """Notes, a recording and an observation each count."""
        noted = TripFactory.create(notes="Good corn")
        recorded = TripFactory.create(started_at=_STARTED)
        observed = TripFactory.create()
        FieldObservationFactory.create(trip=observed)
        plan = TripFactory.create(notes="   ")

        _derive()

        assert [_flag(t) for t in (noted, recorded, observed)] == [True] * 3
        assert _flag(plan) is False

    def test_a_trip_closed_by_an_empty_submit_becomes_a_plan(self) -> None:
        """closed_at is not read: an empty Submit held nothing (intended)."""
        closed = TripFactory.create(has_happened=True, notes="")

        _derive()

        assert _flag(closed) is False

    def test_a_rerun_is_idempotent(self) -> None:
        """Running twice leaves the same flags."""
        noted = TripFactory.create(notes="Windy")
        plan = TripFactory.create()

        _derive()
        _derive()

        assert (_flag(noted), _flag(plan)) == (True, False)


# ``import_module`` rather than a plain import, as above.
_ESTIMATE = import_module("apps.trips.migrations.0011_trip_planned_estimate")


def _backfill() -> None:
    """Invoke the 0011 backfill against the test database."""
    _ESTIMATE.backfill_planned_duration(_StubApps(), None)


def _planned(trip: Trip) -> datetime.timedelta | None:
    """Return the stored planned_duration, read afresh."""
    return Trip.objects.values_list("planned_duration", flat=True).get(pk=trip.pk)


@pytest.mark.django_db
class TestBackfillPlannedDuration:
    """trips.0011: a plan's duration becomes its estimate."""

    def test_a_plans_duration_is_copied(self) -> None:
        """A plan with a duration gets it as its estimate."""
        plan = TripFactory.create(
            duration=datetime.timedelta(hours=4, minutes=30), planned_duration=None
        )

        _backfill()

        assert _planned(plan) == datetime.timedelta(hours=4, minutes=30)

    def test_a_trip_that_happened_is_left_alone(self) -> None:
        """Its duration is the day's recording, not a plan's estimate."""
        trip = TripFactory.create(tour=True)

        _backfill()

        assert _planned(trip) is None

    def test_an_untimed_plan_keeps_its_null(self) -> None:
        """No duration, no estimate."""
        plan = TripFactory.create(duration=None)

        _backfill()

        assert _planned(plan) is None

    def test_an_estimate_already_there_is_kept(self) -> None:
        """Only an empty estimate is filled."""
        plan = TripFactory.create(
            duration=datetime.timedelta(hours=2),
            planned_duration=datetime.timedelta(hours=5),
        )

        _backfill()

        assert _planned(plan) == datetime.timedelta(hours=5)

    def test_a_rerun_is_idempotent(self) -> None:
        """Running twice leaves the same estimate."""
        plan = TripFactory.create(
            duration=datetime.timedelta(hours=3), planned_duration=None
        )

        _backfill()
        _backfill()

        assert _planned(plan) == datetime.timedelta(hours=3)
