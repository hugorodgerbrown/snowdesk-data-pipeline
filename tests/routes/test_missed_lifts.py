"""
tests/routes/test_missed_lifts.py — the route task adding missed lift rides (SNOW-1740).

The task re-reads its row and checks it again, so a second run, or a
duplicate enqueue, finds nothing to add; a route deleted since the
command ran is reported gone. What the service writes is tested in
``tests/routes/test_edits.py``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from apps.routes.models import Route
from apps.routes.services.missed_lifts import add_missed_route_lifts_task
from tests.factories import RouteFactory
from tests.routes.gap_day import MISSED, gap_day_points, gap_day_timing

pytestmark = pytest.mark.django_db

_KINDS = "apps.routes.services.missed_lifts.enqueue_lift_kinds"


def _gap_day() -> Route:
    """Return the gap day stored as a route saved before PR #2080."""
    points = gap_day_points()
    start = datetime(2026, 12, 15, 9, 33, tzinfo=UTC)
    return RouteFactory.create(
        points=points,
        point_count=len(points),
        ascent_m=563.0,
        descent_m=540.0,
        started_at=start,
        finished_at=start + timedelta(seconds=points[-1][3]),
        timing=gap_day_timing(),
    )


def test_the_task_adds_the_ride_once() -> None:
    """The first run adds it and queues the naming; the second re-checks."""
    route = _gap_day()
    with patch(_KINDS) as kinds:
        assert add_missed_route_lifts_task.call(route.pk) == "added"
        assert add_missed_route_lifts_task.call(route.pk) == "unchanged"
    kinds.assert_called_once()
    route.refresh_from_db()
    assert route.timing is not None
    assert [ride[:3] for ride in route.timing["lifts"]][1] == [*MISSED, None]


def test_a_deleted_route_is_gone() -> None:
    """Deleted between the command and the task: nothing to do."""
    route = _gap_day()
    pk = route.pk
    route.delete()
    assert add_missed_route_lifts_task.call(pk) == "gone"
