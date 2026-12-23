"""
tests/trips/management/commands/test_backfill_trip_slope_samples.py

Covers ``backfill_trip_slope_samples`` (SNOW-962), the one path by which a
trip created before the column gains a terrain record — raised by review
on the pull request that added it, because nothing else would ever fill
one in.

The claims worth testing are about WHICH PATH a row takes:

  - a trip whose source route is present, sampled and geometrically
    identical INHERITS, and the tile origin is not asked;
  - a trip whose route is gone, unsampled, or no longer matches WALKS;
  - a read-only run does neither, and counts the candidates;
  - a walk that learns nothing leaves the field null, so a later run
    retries it, and that is not a failure;
  - one failure does not abort the batch, and the command still exits
    non-zero;
  - since SNOW-1398 each trip is one task (run inline here): the command is
    offered to the ops MCP server, and a task whose trip was filled in
    since it was enqueued does nothing.
  - ``--unsurveyed`` (SNOW-1459) also takes current records whose summary
    is partly unsurveyed, read-only by default, tallying zeros.
"""

from __future__ import annotations

from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from django.core.management import call_command, load_command_class
from django.core.management.base import CommandError

from apps.core.command_tasks import back_off, clear_back_off
from apps.core.models import CommandRun
from apps.routes.services.slope_segments import TILE_ORIGIN
from apps.trips.services.slope import backfill_trip_slopes_task
from tests.factories import RouteFactory, TripFactory, UserFactory

_BUILDER = "apps.trips.services.slope.build_slope_samples"

MERIDIAN_TRACK = [[7.0, 46.0, 1000.0], [7.0, 46.01, 1200.0]]

RECORD: dict[str, Any] = {
    "window_m": 10.0,
    "stride_m": 25.0,
    "grid": "snowdesk-terrain-5m-3035",
    "points": [[7.0, 46.0], [7.0, 46.01]],
    "segments": [{"angle_deg": 34.2, "aspect_deg": 180.0}],
    # A CURRENT record carries ``heights`` (SNOW-1043), one per boundary
    # — the key's presence is what marks the row up to date.
    "heights": [2000.0, 2010.0],
}


def _route_record(angle_deg: float) -> dict[str, Any]:
    """Return a stored record distinguishable by its angle."""
    return {
        **RECORD,
        "segments": [{"angle_deg": angle_deg, "aspect_deg": 180.0}],
    }


def _run(*args: str) -> str:
    """Run the command unpaced and return its stdout."""
    out = StringIO()
    call_command(
        "backfill_trip_slope_samples",
        "--delay",
        "0",
        *args,
        stdout=out,
        stderr=StringIO(),
    )
    return out.getvalue()


@pytest.mark.django_db
class TestTheCopyPath:
    """A record already exists for this exact track — take it."""

    def test_a_matching_sampled_route_is_inherited_without_a_walk(self) -> None:
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser,
            points=MERIDIAN_TRACK,
            slope_samples=_route_record(51.0),
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch(
            _BUILDER, side_effect=AssertionError("the origin must not be asked")
        ):
            _run("--commit")

        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert trip.slope_samples["segments"][0]["angle_deg"] == 51.0

    def test_a_route_whose_geometry_no_longer_matches_is_not_copied(self) -> None:
        """A trip can outlive the track it was taken from.

        Copying then would paint one track's steepness onto another's,
        which is the failure the whole feature exists to prevent.
        """
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser,
            points=[[8.0, 47.0, 900.0], [8.0, 47.01, 950.0]],
            slope_samples=_route_record(51.0),
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch(_BUILDER, return_value=RECORD):
            _run("--commit")

        trip.refresh_from_db()
        assert trip.slope_samples is not None
        # The walk's answer, not the route's.
        assert trip.slope_samples["segments"][0]["angle_deg"] == 34.2

    def test_an_unsampled_route_leaves_the_trip_to_the_walk(self) -> None:
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=None
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch(_BUILDER, return_value=RECORD) as builder:
            _run("--commit")

        builder.assert_called_once()
        trip.refresh_from_db()
        assert trip.slope_samples is not None


@pytest.mark.django_db
class TestTheWalkPath:
    """No record to inherit — ask the origin."""

    def test_a_walk_that_learned_nothing_leaves_the_field_null(self) -> None:
        """Null is "never sampled", and this command's own candidate set
        selects on it, so a later run picks the row up again.
        """
        trip = TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=None, route=None
        )

        with patch(_BUILDER, return_value=None):
            output = _run("--commit")

        trip.refresh_from_db()
        assert trip.slope_samples is None
        assert "1 trip(s) enqueued" in output

    def test_one_failure_does_not_abort_the_others(self) -> None:
        first = TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=None, route=None
        )
        second = TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=None, route=None
        )

        def _explode_once(points: Any, label: str) -> dict[str, Any]:
            """Fail for one trip, succeed for the rest."""
            if label == f"trip pk={second.pk}":
                raise RuntimeError("tile origin misbehaved")
            return RECORD

        with patch(_BUILDER, side_effect=_explode_once):
            with pytest.raises(CommandError, match="1 failure"):
                _run("--commit")

        first.refresh_from_db()
        second.refresh_from_db()
        assert first.slope_samples is not None
        assert second.slope_samples is None


@pytest.mark.django_db
class TestReadOnlyByDefault:
    """The house rule: no writes, and here no requests either."""

    def test_a_bare_run_writes_nothing_and_asks_nothing(self) -> None:
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser,
            points=MERIDIAN_TRACK,
            slope_samples=_route_record(51.0),
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch(
            _BUILDER, side_effect=AssertionError("a read-only run must not walk")
        ):
            output = _run()

        trip.refresh_from_db()
        assert trip.slope_samples is None
        assert "READ-ONLY" in output
        assert "1 trip(s) would be enqueued" in output

    def test_a_record_without_cruxes_is_current(self) -> None:
        """SNOW-1066 removed cruxes, so their key no longer selects a row."""
        assert "cruxes" not in RECORD
        TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=RECORD, route=None
        )

        output = _run()

        assert "0 trip(s)" in output

    def test_a_record_written_before_heights_is_a_candidate_again(self) -> None:
        """SNOW-1043 added a key; its presence marks a row current."""
        legacy = {k: v for k, v in RECORD.items() if k != "heights"}
        TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=legacy, route=None
        )

        output = _run()

        assert "1 trip(s)" in output

    def test_a_record_without_the_40_m_figure_is_current(self, settings: Any) -> None:
        """SNOW-1728: routes alone carry it, even where its tileset is set."""
        settings.TERRAIN_MSA_TILE_URL = "https://tiles.example.test/{z}/{x}/{y}.png"
        TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=RECORD, route=None
        )

        output = _run()

        assert "0 trip(s)" in output

    def test_a_route_record_without_heights_is_not_inherited(self) -> None:
        """Inheriting one would never converge.

        The trip would still be missing the key the candidate queryset
        selects on, so it would be re-copied on every run for ever.
        """
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser,
            points=MERIDIAN_TRACK,
            slope_samples={k: v for k, v in RECORD.items() if k != "heights"},
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch(_BUILDER, return_value=RECORD) as builder:
            _run("--commit")

        builder.assert_called_once()
        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert "heights" in trip.slope_samples

    def test_a_sampled_trip_is_not_a_candidate(self) -> None:
        """Idempotent — a second run selects only what the first missed."""
        TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=RECORD, route=None
        )

        output = _run()

        assert "0 trip(s)" in output


@pytest.mark.django_db
class TestTask:
    """The row task is idempotent; a copy waits for no slot."""

    def test_the_command_is_offered_to_the_ops_server(self) -> None:
        """It only enqueues, so run_command may start it."""
        command = load_command_class("apps.trips", "backfill_trip_slope_samples")
        assert getattr(command, "mcp_runnable") is True

    def test_a_trip_filled_in_since_is_left_alone(self) -> None:
        """A duplicate or late task re-reads the row and does nothing."""
        trip = TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=RECORD, route=None
        )

        with patch(_BUILDER) as builder:
            assert backfill_trip_slopes_task.call(trip.pk) is None

        builder.assert_not_called()

    def test_a_copy_waits_for_no_slot(self) -> None:
        """Only a walk asks the origin, so only a walk takes a turn."""
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=RECORD
        )
        trip = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )

        with patch("apps.trips.services.slope.wait_for_slot") as wait:
            assert backfill_trip_slopes_task.call(trip.pk, 1.0) == "copied"

        wait.assert_not_called()

    def test_an_open_breaker_stops_a_walk_but_not_a_copy(self) -> None:
        """The copy asks the origin nothing, so only the walk waits it out."""
        organiser = UserFactory.create()
        route = RouteFactory.create(
            user=organiser, points=MERIDIAN_TRACK, slope_samples=RECORD
        )
        copyable = TripFactory.create(
            created_by=organiser,
            route=route,
            points=MERIDIAN_TRACK,
            point_count=2,
            slope_samples=None,
        )
        walkable = TripFactory.create(
            points=MERIDIAN_TRACK, point_count=2, slope_samples=None, route=None
        )
        back_off(TILE_ORIGIN, 60)
        try:
            with patch(_BUILDER) as builder:
                assert backfill_trip_slopes_task.call(copyable.pk) == "copied"
                assert backfill_trip_slopes_task.call(walkable.pk) is None
        finally:
            clear_back_off(TILE_ORIGIN)

        builder.assert_not_called()


def _summarised(sampled_m: float, surveyed_m: float) -> dict[str, Any]:
    """Return RECORD with a summary of the given lengths (SNOW-1459).

    Args:
        sampled_m: The walk's own length.
        surveyed_m: Of it, the part the grid answered.

    Returns:
        A current record, partly unsurveyed when ``surveyed_m`` is short.

    """
    return {**RECORD, "summary": {"sampled_m": sampled_m, "surveyed_m": surveyed_m}}


@pytest.mark.django_db
class TestUnsurveyed:
    """SNOW-1459: ``--unsurveyed`` also fills in current, partly unsurveyed trips."""

    def test_it_selects_only_partly_unsurveyed_rows(self) -> None:
        """A short survey is a candidate; a full one, or no summary, is not."""
        short = TripFactory.create(
            route=None, points=MERIDIAN_TRACK, slope_samples=_summarised(1200.0, 400.0)
        )
        TripFactory.create(route=None, slope_samples=_summarised(1200.0, 1200.0))
        TripFactory.create(route=None, slope_samples=RECORD)

        with patch(_BUILDER, return_value=_summarised(1200.0, 1200.0)) as builder:
            output = _run("--unsurveyed", "--commit")

        assert "1 trip(s)" in output
        builder.assert_called_once()
        short.refresh_from_db()
        assert short.slope_samples is not None
        assert short.slope_samples["summary"]["surveyed_m"] == 1200.0

    def test_without_it_a_partly_unsurveyed_row_is_current(self) -> None:
        """The plain run is unchanged."""
        TripFactory.create(route=None, slope_samples=_summarised(1200.0, 400.0))

        with patch(_BUILDER) as builder:
            output = _run("--commit")

        builder.assert_not_called()
        assert "0 trip(s)" in output

    def test_it_is_read_only_by_default(self) -> None:
        """No --commit: counted, not walked, not written."""
        trip = TripFactory.create(route=None, slope_samples=_summarised(1200.0, 400.0))

        with patch(_BUILDER) as builder:
            output = _run("--unsurveyed")

        builder.assert_not_called()
        assert "[READ-ONLY]" in output
        assert "1 trip(s)" in output
        trip.refresh_from_db()
        assert trip.slope_samples is not None
        assert trip.slope_samples["summary"]["surveyed_m"] == 400.0

    def test_it_tallies_zeros_too(self) -> None:
        """Every count reaches the register, a zero included."""
        TripFactory.create(route=None, slope_samples=_summarised(1200.0, 1200.0))

        with patch(_BUILDER):
            _run("--unsurveyed")

        run = CommandRun.objects.filter(command="backfill_trip_slope_samples").latest(
            "created_at"
        )
        assert run.counts["enqueued"] == 0
        assert run.counts["already_queued"] == 0
        assert run.counts["failed"] == 0
