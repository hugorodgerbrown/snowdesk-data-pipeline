"""
tests/trips/management/commands/test_make_tours.py

Covers ``make_tours`` (SNOW-1562), which turns each stored route with
times into a tour and deletes the route:

  - a bare run changes nothing and lists what it would convert;
  - ``--commit`` makes one tour per route, carrying its track, recording,
    terrain and edit, with its organiser on the roster, and deletes the
    route; only a tour with no terrain record is walked; a route with no
    times stays a route;
  - a rerun converts nothing;
  - a route behind a live share, and one with no finish time, are
    skipped and kept;
  - an owner pushed over the trips cap is converted anyway and tallied
    once in ``over_cap_owners``;
  - a route whose write fails stays, the others convert, and the run
    exits non-zero;
  - every tally lands on the run's register row, zeros included.
"""

from __future__ import annotations

import datetime
from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from apps.core.models import CommandRun
from apps.routes.models import Route
from apps.trips.models import Trip
from apps.trips.services.trips import write_tour
from tests.factories import RouteFactory, RouteShareFactory, TripFactory, UserFactory

pytestmark = pytest.mark.django_db

_RECORD: dict[str, Any] = {
    "window_m": 10.0,
    "stride_m": 25.0,
    "grid": "snowdesk-terrain-5m-3035",
    "points": [[7.4, 46.1], [7.42, 46.12]],
    "segments": [{"angle_deg": 31.0, "aspect_deg": 90.0}],
    "heights": [1500.0, 1600.0],
}


@pytest.fixture(autouse=True)
def _no_walk() -> Any:
    """Keep the terrain walk an unsampled tour queues from calling out."""
    with patch("apps.trips.services.slope._worker_sample_trip_slopes") as walk:
        yield walk


def _run(*args: str) -> str:
    """Run the command, returning its output."""
    out = StringIO()
    call_command("make_tours", *args, stdout=out)
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the latest run's tallies."""
    run = CommandRun.objects.filter(command="make_tours").latest("started_at")
    counts: dict[str, int] = run.counts
    return counts


class TestPreview:
    """A bare run writes nothing."""

    def test_changes_nothing_and_counts(self) -> None:
        route = RouteFactory.create(timed=True, name="Pigne")

        out = _run()

        assert Route.objects.filter(pk=route.pk).exists()
        assert not Trip.objects.exists()
        assert "READ-ONLY" in out
        assert "Pigne" in out
        assert _counts() == {
            "converted": 1,
            "skipped": 0,
            "over_cap_owners": 0,
            "failed": 0,
        }


class TestCommit:
    """--commit converts and deletes."""

    def test_a_route_becomes_a_tour(self) -> None:
        route = RouteFactory.create(
            timed=True,
            edited=True,
            name="Pigne",
            slope_samples=_RECORD,
            crossed_regions=["CH-4115"],
        )
        user, points, original = route.user, route.points, route.original

        _run("--commit")

        assert not Route.objects.filter(pk=route.pk).exists()
        tour = Trip.objects.tours().get(created_by=user)
        assert tour.name == "Pigne"
        assert tour.points == points
        assert tour.timing == route.timing
        assert tour.started_at == route.started_at
        assert tour.closed_at == route.finished_at
        assert tour.duration == datetime.timedelta(hours=2)
        assert tour.slope_samples == _RECORD
        assert tour.original == original
        assert tour.crossed_regions == ["CH-4115"]
        assert tour.gpx_element == Route.GpxElement.TRK
        assert tour.route is None
        assert list(tour.participants.values_list("user", flat=True)) == [user.pk]
        # Swiss wall-clock: 09:00Z is 10:00 in March.
        assert tour.start_time == datetime.time(10, 0)

    def test_only_an_unsampled_tour_is_walked(self, _no_walk: Any) -> None:
        RouteFactory.create(slope_samples=_RECORD)
        RouteFactory.create()

        _run("--commit")

        assert _no_walk.enqueue.call_count == 1

    def test_an_untimed_route_stays(self) -> None:
        route = RouteFactory.create(started_at=None, finished_at=None)

        _run("--commit")

        assert Route.objects.filter(pk=route.pk).exists()
        assert not Trip.objects.exists()

    def test_a_rerun_converts_nothing(self) -> None:
        RouteFactory.create(timed=True)
        _run("--commit")

        _run("--commit")

        assert Trip.objects.count() == 1
        assert _counts()["converted"] == 0


class TestSkipped:
    """Routes the command leaves as they are."""

    def test_a_route_behind_a_live_share(self) -> None:
        route = RouteFactory.create(timed=True)
        RouteShareFactory.create(route=route)

        out = _run("--commit")

        assert Route.objects.filter(pk=route.pk).exists()
        assert "behind a live share" in out
        assert _counts()["skipped"] == 1

    def test_an_expired_share_does_not_hold_a_route(self) -> None:
        route = RouteFactory.create(timed=True)
        RouteShareFactory.create(
            route=route,
            expires_at=datetime.datetime(2026, 1, 1, tzinfo=datetime.UTC),
        )

        _run("--commit")

        assert not Route.objects.filter(pk=route.pk).exists()

    def test_a_route_with_no_finish(self) -> None:
        route = RouteFactory.create(finished_at=None)

        _run("--commit")

        assert Route.objects.filter(pk=route.pk).exists()
        assert _counts()["skipped"] == 1


class TestTheCap:
    """The trips cap is tallied, not enforced."""

    @override_settings(TRIPS_MAX_PER_USER=2)
    def test_an_owner_over_the_cap_is_converted_and_counted_once(self) -> None:
        owner = UserFactory.create()
        TripFactory.create(created_by=owner, route=None)
        RouteFactory.create(user=owner)
        RouteFactory.create(user=owner)
        RouteFactory.create()

        _run("--commit")

        assert Trip.objects.filter(created_by=owner).count() == 3
        assert _counts()["over_cap_owners"] == 1
        assert _counts()["converted"] == 3

    @override_settings(TRIPS_MAX_PER_USER=2)
    def test_the_preview_counts_it_too(self) -> None:
        owner = UserFactory.create()
        TripFactory.create(created_by=owner, route=None)
        RouteFactory.create(user=owner)
        RouteFactory.create(user=owner)

        _run()

        assert _counts()["over_cap_owners"] == 1


class TestFailure:
    """One route's failure stops nothing else."""

    def test_the_others_convert_and_the_run_fails(self) -> None:
        kept = RouteFactory.create(name="Broken")
        RouteFactory.create(name="Fine")

        def flaky(user: Any, fields: dict[str, Any], **kwargs: Any) -> Trip:
            """Fail for the one route, write the other."""
            if kwargs["name"] == "Broken":
                raise RuntimeError("boom")
            return write_tour(user, fields, **kwargs)

        with (
            patch("apps.trips.management.commands.make_tours.write_tour", flaky),
            pytest.raises(CommandError, match="1 failure"),
        ):
            _run("--commit")

        assert Route.objects.filter(pk=kept.pk).exists()
        assert Trip.objects.count() == 1
        assert _counts()["failed"] == 1
        assert _counts()["converted"] == 1
