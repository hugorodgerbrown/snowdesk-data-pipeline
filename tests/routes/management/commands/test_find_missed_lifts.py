"""
tests/routes/management/commands/test_find_missed_lifts.py — SNOW-1740.

``find_missed_lifts``: a preview reports how many routes, tours and rides
it would change and writes nothing; untimed rows, drawn routes and plans
are left out; ``--commit`` enqueues only the rows that missed a ride, and
the tasks (inline here, ``ImmediateBackend``) add it; a second run finds
nothing; a row the check fails on, or a task that fails to enqueue, exits
non-zero. Every run lands in the command register with its tallies.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import StringIO
from typing import Any
from unittest import mock

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.core.command_tasks import enqueue_each
from apps.core.models import CommandRun
from apps.routes.models import Route
from apps.trips.models import Trip
from tests.factories import RouteFactory, TripFactory
from tests.routes.gap_day import MISSED, gap_day_points, gap_day_timing

pytestmark = pytest.mark.django_db

_START = datetime(2026, 12, 15, 9, 33, tzinfo=UTC)
_COMMAND = "apps.routes.management.commands.find_missed_lifts"


def _run(*args: str) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command("find_missed_lifts", *args, stdout=out)
    return out.getvalue()


def _recorded(**fields: Any) -> dict[str, Any]:
    """Return the gap day's recorded fields."""
    points = gap_day_points()
    return {
        "points": points,
        "point_count": len(points),
        "ascent_m": 563.0,
        "descent_m": 540.0,
        "started_at": _START,
        "finished_at": _START + timedelta(seconds=points[-1][3]),
        "timing": gap_day_timing(),
        **fields,
    }


def _route(**fields: Any) -> Route:
    """Return the gap day saved as a route."""
    return RouteFactory.create(**_recorded(**fields))


def _tour(**fields: Any) -> Trip:
    """Return the gap day saved as a tour."""
    return TripFactory.create(tour=True, **_recorded(**fields))


def _rides(row: Route | Trip) -> list[list[Any]]:
    """Return a row's rides as ``[t_from, t_to, kind]``, re-read."""
    row.refresh_from_db()
    assert row.timing is not None
    return [ride[:3] for ride in row.timing["lifts"]]


def test_a_preview_counts_and_writes_nothing() -> None:
    """One route, one tour, two rides; no per-row line; nothing written."""
    route, tour = _route(name="Mont Gelée"), _tour()

    out = _run()

    assert "Would update 1 route(s) and 1 tour(s), adding 2 lift ride(s)" in out
    assert "0 created, 0 deleted" in out
    assert "Mont Gelée" not in out
    assert len(_rides(route)) == 1
    assert len(_rides(tour)) == 1
    run = CommandRun.objects.get(command="find_missed_lifts")
    assert run.counts == {
        "routes": 1,
        "tours": 1,
        "rides": 2,
        "created": 0,
        "deleted": 0,
        "failed": 0,
    }


def test_a_preview_names_each_row_at_verbosity_two() -> None:
    """Debugging a preview: the countdown comes back."""
    _route(name="Mont Gelée")
    out = StringIO()
    call_command("find_missed_lifts", verbosity=2, stdout=out)
    assert "route Mont Gelée" in out.getvalue()


def test_untimed_drawn_and_planned_rows_are_left_out() -> None:
    """No times, no recording: never checked, never counted."""
    _route(started_at=None, finished_at=None)
    _route(source=Route.Source.DRAWN)
    _tour(started_at=None, finished_at=None)
    TripFactory.create(route=None, **_recorded(gpx_element=""))

    with mock.patch(f"{_COMMAND}.missed_lifts", return_value=[]) as check:
        out = _run()

    check.assert_not_called()
    assert "Would update 0 route(s) and 0 tour(s), adding 0 lift ride(s)" in out


def test_commit_enqueues_only_the_rows_that_missed_a_ride() -> None:
    """The day that rode nothing out of signal is not enqueued."""
    route, tour = _route(name="Mont Gelée"), _tour()
    plain = _route(name="Plain", timing={**gap_day_timing(), "gaps": []})

    with mock.patch(f"{_COMMAND}.enqueue_each", wraps=enqueue_each) as each:
        out = _run("--commit")

    enqueued = [
        list(call.args[1].values_list("pk", flat=True)) for call in each.mock_calls
    ]
    assert enqueued == [[route.pk], [tour.pk]]
    assert plain.pk not in enqueued[0]
    assert f"{route.pk} route Mont Gelée" in out


def test_commit_adds_the_rides_and_a_second_run_finds_nothing() -> None:
    """The tasks run inline: the ride joins each day, once."""
    route, tour = _route(), _tour()

    out = _run("--commit")

    assert "Enqueued updates to 1 route(s) and 1 tour(s)" in out
    assert _rides(route)[1] == [*MISSED, None]
    assert _rides(tour)[1] == [*MISSED, None]
    run = CommandRun.objects.filter(command="find_missed_lifts").latest("id")
    assert run.counts["enqueued"] == 2
    assert "Would update 0 route(s) and 0 tour(s)" in _run()
    assert len(_rides(route)) == 2


def test_a_row_the_check_fails_on_exits_non_zero() -> None:
    """The scan carries on past it, and the run is a failure."""
    _route()
    with (
        mock.patch(f"{_COMMAND}.missed_lifts", side_effect=ValueError("bad")),
        pytest.raises(CommandError, match="1 failure"),
    ):
        _run()


def test_a_failed_enqueue_exits_non_zero() -> None:
    """A task the backend refused fails the run."""
    _route()
    with (
        mock.patch("apps.core.command_tasks._enqueue_one", return_value=True),
        pytest.raises(CommandError, match="1 failure"),
    ):
        _run("--commit")
