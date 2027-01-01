"""
tests/map/management/commands/test_warm_map_feeds.py — SNOW-1787.

``warm_map_feeds`` stores the map's feeds: read-only by default, every state
tallied, ``--from`` compares settled days again, and a feed that cannot be
built makes it exit non-zero with the others stored.
"""

from __future__ import annotations

import datetime
from io import StringIO
from unittest import mock

import pytest
from django.core.management import CommandError, call_command
from django.utils import timezone

from apps.core.models import CommandRun
from apps.map.models import FeedBody
from apps.map.problem_terrain import PROBLEM_TERRAIN_FEED
from apps.map.services.feed_bodies import STATES

pytestmark = pytest.mark.django_db

# With nothing rated the track is today alone: four season variants and a day
# for ratings and for sub-levels, a day each of outlines and problem terrain,
# and two days of weather.
_ALL = 14


def _run(*args: str) -> tuple[str, dict[str, int]]:
    """Run the command; return its output and its run's tallies."""
    out = StringIO()
    call_command("warm_map_feeds", *args, stdout=out)
    run = CommandRun.objects.filter(command="warm_map_feeds").order_by("-id")[0]
    return out.getvalue(), run.counts


def _counts(**found: int) -> dict[str, int]:
    """Return every state's count, zero unless given."""
    return dict.fromkeys(STATES, 0) | found


def test_read_only_by_default() -> None:
    """It says what it would build, per feed, and stores nothing."""
    out, counts = _run()
    assert "[READ-ONLY]" in out
    assert "GROUPINGS        1 to build" in out
    assert counts == _counts(to_build=_ALL)
    assert not FeedBody.objects.exists()


def test_commit_builds_and_a_second_run_finds_nothing_to_do() -> None:
    """Each built answer is named; an unchanged one is only counted."""
    out, counts = _run("--commit")
    assert f"built RATINGS {timezone.localdate()} CH" in out
    assert counts == _counts(built=_ALL)
    assert FeedBody.objects.count() == _ALL
    out, counts = _run("--commit")
    assert "built RATINGS" not in out
    assert counts == _counts(unchanged=_ALL)


def test_from_compares_settled_days() -> None:
    """Without it a settled day is skipped."""
    _run("--commit")
    FeedBody.objects.filter(day=timezone.localdate()).exclude(
        feed=FeedBody.Feed.WEATHER
    ).update(settled=True, source_version="v1:old")
    FeedBody.objects.filter(feed=FeedBody.Feed.PROBLEM_TERRAIN).update(
        source_version=f"{PROBLEM_TERRAIN_FEED.version_prefix}old"
    )
    assert _run()[1] == _counts(settled=4, unchanged=_ALL - 4)
    tomorrow = timezone.localdate() + datetime.timedelta(days=1)
    assert _run("--from", tomorrow.isoformat())[1]["settled"] == 4
    assert _run("--from", timezone.localdate().isoformat(), "--commit")[1] == _counts(
        built=4, unchanged=_ALL - 4
    )


def test_a_failure_exits_non_zero_with_the_other_feeds_stored() -> None:
    """One broken builder costs its own feed only."""
    with (
        mock.patch("apps.map.api._build_ratings_payload", side_effect=ValueError),
        pytest.raises(CommandError, match="5 stored map feeds"),
    ):
        _run("--commit")
    assert FeedBody.objects.count() == _ALL - 5
