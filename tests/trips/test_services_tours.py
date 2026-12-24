"""
tests/trips/test_services_tours.py — Tests for apps.trips.services.tours (SNOW-1562).

edit_tour / restore_tour:
  the organiser cuts a tour's start and puts it back, the terrain walk
    going to the trip's sampler;
  a participant, a stranger and a plan are all not found — the edit is the
    organiser's, and a plan has no recording to cut;
  marks (SNOW-1741) are saved, and a marked lift queues the tour's naming.

tour_legs (SNOW-1741): the organiser's recording answers its legs; a
  participant and a drawn plan are not found.

add_missed_tour_lifts_task (SNOW-1740): a tour gets back the lift it
  missed in a signal gap and its pace is built again; a second run, a
  tour with nothing missed and a deleted one change nothing.

resolve_trip_lift_kinds / enqueue_tour_lift_kinds:
  the task names a tour's rides (here against the tests' refused host,
    which leaves them checked and unknown);
  the enqueue queues the tour's task on commit, and only with rides
    waiting.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

import pytest

from apps.routes.services.edits import RouteEditError
from apps.trips.models import Trip
from apps.trips.services.pace import trip_pace_record
from apps.trips.services.tours import (
    add_missed_tour_lifts_task,
    edit_tour,
    enqueue_tour_lift_kinds,
    resolve_trip_lift_kinds,
    restore_tour,
    tour_legs,
)
from tests.factories import TripFactory, TripParticipantFactory, UserFactory
from tests.routes.gap_day import MISSED, gap_day_points, gap_day_timing

pytestmark = pytest.mark.django_db

_WALK = "apps.trips.services.slope._worker_sample_trip_slopes"
_TASK = "apps.trips.services.tours.resolve_trip_lift_kinds"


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
        timing=None,
        **fields,
    )


def _waiting() -> dict[str, Any]:
    """Return a timing record with one ride still to name."""
    return {
        "v": 1,
        "pauses": [],
        "gaps": [],
        "paused_s": 0,
        "lifts": [[0, 120, None]],
        "lifts_checked": False,
    }


class TestEditTour:
    """The organiser's cut and Restore."""

    def test_the_organiser_cuts_and_restores(self) -> None:
        """The start goes, the walk is queued, and Restore brings it back."""
        tour = _meridian_tour()
        before = [list(point) for point in tour.points]

        with patch(_WALK) as walk:
            result = edit_tour(tour.created_by, tour.uuid, side="start", cut_m=300.0)
        walk.enqueue.assert_called_once_with(tour.pk)
        tour.refresh_from_db()
        assert result.route.pk == tour.pk
        assert tour.original is not None
        assert len(tour.points) < len(before)

        with patch(_WALK):
            restore_tour(tour.created_by, tour.uuid)
        tour.refresh_from_db()
        assert tour.points == before

    def test_a_participant_cannot_edit(self) -> None:
        """Being on the tour is not organising it."""
        tour = _meridian_tour()
        joiner = UserFactory.create()
        TripParticipantFactory.create(trip=tour, user=joiner)
        with pytest.raises(Trip.DoesNotExist):
            edit_tour(joiner, tour.uuid, side="start", cut_m=300.0)
        with pytest.raises(Trip.DoesNotExist):
            restore_tour(joiner, tour.uuid)

    def test_a_plan_is_not_a_tour(self) -> None:
        """A plan has no recording to cut."""
        plan = TripFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            edit_tour(plan.created_by, plan.uuid, side="start", cut_m=300.0)

    def test_restoring_an_unedited_tour_is_refused(self) -> None:
        """Nothing to put back."""
        tour = _meridian_tour()
        with pytest.raises(RouteEditError):
            restore_tour(tour.created_by, tour.uuid)


class TestTourLiftKinds:
    """The tour's own lift-naming task."""

    def test_the_task_checks_the_tours_rides(self) -> None:
        """The tests' closed port: checked, kind unknown, no exception."""
        tour = _meridian_tour()
        tour.timing = _waiting()
        tour.save(update_fields=["timing"])

        resolve_trip_lift_kinds.call(tour.pk)

        tour.refresh_from_db()
        assert tour.timing is not None
        assert tour.timing["lifts_checked"] is True

    def test_enqueued_on_commit_only_with_rides(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """A tour with rides waiting queues its task; one without, never."""
        waiting = _meridian_tour()
        waiting.timing = _waiting()
        plain = _meridian_tour()
        with (
            patch(_TASK) as task_,
            django_capture_on_commit_callbacks(execute=True),
        ):
            enqueue_tour_lift_kinds(waiting)
            enqueue_tour_lift_kinds(plain)
        task_.enqueue.assert_called_once_with(waiting.pk)


class TestRecordingEdit:
    """SNOW-1741: the tour's Edit recording, its legs and its marks."""

    def test_the_organiser_gets_the_legs(self) -> None:
        """One climb along the meridian, kept."""
        tour = _meridian_tour()

        answer = tour_legs(tour.created_by, tour.uuid)

        assert answer["timed"] is True
        assert [piece["kind"] for piece in answer["pieces"]] == ["climb"]

    def test_a_participant_and_a_drawn_plan_get_none(self) -> None:
        """The legs are the organiser's, of a recording."""
        tour = _meridian_tour()
        joiner = UserFactory.create()
        TripParticipantFactory.create(trip=tour, user=joiner)
        plan = TripFactory.create()
        with pytest.raises(Trip.DoesNotExist):
            tour_legs(joiner, tour.uuid)
        with pytest.raises(Trip.DoesNotExist):
            tour_legs(plan.created_by, plan.uuid)

    def test_a_marked_lift_queues_the_tours_naming(
        self, django_capture_on_commit_callbacks: Any
    ) -> None:
        """The added lift waits for its kind: the tour's task is queued."""
        tour = _meridian_tour()

        with (
            patch(_WALK),
            patch(_TASK) as task_,
            django_capture_on_commit_callbacks(execute=True),
        ):
            result = edit_tour(
                tour.created_by,
                tour.uuid,
                kept=[[0.0, 1100.0]],
                marks={"lifts_added": [[100.0, 600.0, None]]},
            )

        tour.refresh_from_db()
        assert result.previous_marks["lifts_added"] == []
        assert tour.original is not None
        assert tour.original["marks"]["lifts_added"] == [[100.0, 600.0, None]]
        assert tour.timing is not None
        assert tour.timing["lifts_checked"] is False
        task_.enqueue.assert_called_once_with(tour.pk)


class TestMissedTourLifts:
    """SNOW-1740: the tour twin of the route's missed-lift task."""

    _PACE = "apps.trips.services.tours.refresh_trip_pace"

    def _gap_tour(self) -> Trip:
        """Return a tour holding the gap day's recording."""
        points = gap_day_points()
        return TripFactory.create(
            tour=True,
            points=points,
            point_count=len(points),
            ascent_m=563.0,
            descent_m=540.0,
            timing=gap_day_timing(),
        )

    def test_the_ride_is_added_and_the_pace_refreshed(self) -> None:
        """One run adds it and builds the pace again; a second does neither."""
        tour = self._gap_tour()
        with patch(self._PACE) as pace, patch(_TASK):
            assert add_missed_tour_lifts_task.call(tour.pk) == "added"
            assert add_missed_tour_lifts_task.call(tour.pk) == "unchanged"
        pace.assert_called_once()
        assert pace.call_args.args[0].pk == tour.pk
        tour.refresh_from_db()
        assert tour.timing is not None
        assert [ride[:3] for ride in tour.timing["lifts"]][1] == [*MISSED, None]
        assert tour.original is None

    def test_the_pace_record_counts_the_ride(self) -> None:
        """Unpatched: the stored pace is the one the new timing gives."""
        tour = self._gap_tour()
        with patch(_TASK):
            add_missed_tour_lifts_task.call(tour.pk)
        tour.refresh_from_db()
        assert tour.pace is not None
        assert tour.pace == trip_pace_record(tour)

    def test_a_tour_with_nothing_missed_is_unchanged(self) -> None:
        """The factory's tour rode nothing out of signal."""
        tour = _meridian_tour()
        with patch(self._PACE) as pace:
            assert add_missed_tour_lifts_task.call(tour.pk) == "unchanged"
        pace.assert_not_called()

    def test_a_deleted_tour_is_gone(self) -> None:
        """Deleted between the command and the task."""
        tour = self._gap_tour()
        pk = tour.pk
        tour.delete()
        assert add_missed_tour_lifts_task.call(pk) == "gone"
