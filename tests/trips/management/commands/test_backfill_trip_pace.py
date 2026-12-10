"""
tests/trips/management/commands/test_backfill_trip_pace.py

Covers ``backfill_trip_pace`` (SNOW-1650): read-only by default, one task
per recorded trip with no record under ``--commit`` (run inline here), a
trip that already has its record left alone, ``--limit``, and the command
offered to the ops MCP server.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command, load_command_class

from apps.trips.models import Trip
from tests.factories import TripFactory
from tests.trips.recordings import verbier_trip

pytestmark = pytest.mark.django_db


def _run(*args: str) -> str:
    """Run the command and return its stdout."""
    out = StringIO()
    call_command("backfill_trip_pace", *args, stdout=out, stderr=StringIO())
    return out.getvalue()


def _unrecorded() -> Trip:
    """Return the Verbier trip with its record cleared, as before SNOW-1650."""
    trip = verbier_trip()
    Trip.objects.filter(pk=trip.pk).update(pace=None)
    return trip


def test_read_only_by_default() -> None:
    """Without --commit the candidates are counted and nothing is written."""
    trip = _unrecorded()
    TripFactory.create()  # a plan: no recording, not a candidate
    output = _run()
    assert "1 trip(s) [READ-ONLY]" in output
    assert "1 trip(s) would be enqueued" in output
    trip.refresh_from_db()
    assert trip.pace is None


def test_commit_records_each_candidate() -> None:
    """--commit gives the trip its record; a second run finds none to do."""
    trip = _unrecorded()
    assert "1 trip(s) enqueued" in _run("--commit")
    trip.refresh_from_db()
    assert trip.pace is not None
    assert "Recording the pace of 0 trip(s)" in _run("--commit")


def test_limit() -> None:
    """--limit enqueues at most that many."""
    _unrecorded()
    _unrecorded()
    assert "1 trip(s) enqueued" in _run("--commit", "--limit", "1")
    assert Trip.objects.filter(pace__isnull=True, started_at__isnull=False).count() == 1


def test_offered_to_the_ops_server() -> None:
    """It only enqueues, so it is runnable remotely."""
    command = load_command_class("apps.trips", "backfill_trip_pace")
    assert getattr(command, "mcp_runnable") is True
