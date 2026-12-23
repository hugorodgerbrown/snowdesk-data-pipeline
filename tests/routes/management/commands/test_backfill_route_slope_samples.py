"""
tests/routes/management/commands/test_backfill_route_slope_samples.py

Covers ``backfill_route_slope_samples`` (SNOW-910; one task per route since
SNOW-1398, run inline here under ``ImmediateBackend``):
  - Dry-run makes NO REQUEST and writes nothing — the read-only default
    this command's rules require, and stricter than "no write", because the
    work here is outbound traffic rather than a UPDATE.
  - ``--commit`` samples and stores, on the one column.
  - A sampled route is not a candidate, so a second run is a no-op.
  - A route the sampler could not answer for is left NULL rather than
    written as a record of nothing, so a later run retries it — and that
    is not counted as a failure.
  - One failing route does not abort the batch; the command exits non-zero.
  - ``--limit`` stops where it says it will.
  - It is offered to the ops MCP server, and a task whose route was
    sampled since it was enqueued walks nothing.
  - ``--unsurveyed`` (SNOW-1459) also takes current records whose summary
    is partly unsurveyed, read-only by default, tallying zeros.

``build_slope_samples`` is patched throughout: the walk and the record are
``tests/routes/test_slope_segments.py``'s subject, and what this file
asserts is the command around it.
"""

from __future__ import annotations

from io import StringIO
from typing import Any
from unittest.mock import patch

import pytest
from django.core.management import call_command, load_command_class
from django.core.management.base import CommandError

from apps.core.command_tasks import back_off
from apps.core.models import CommandRun
from apps.routes.services.slope_segments import (
    TILE_ORIGIN,
    backfill_route_slopes_task,
)
from tests.factories import RouteFactory

COMMAND = "backfill_route_slope_samples"
_BUILDER = "apps.routes.services.slope_segments.build_slope_samples"
_MSA_URL = "https://tiles.example.test/msa/{z}/{x}/{y}.png"

# A record of the shape build_slope_samples returns: one segment, bounded
# by the two coordinates the module's N + 1 rule requires.
RECORD: dict[str, Any] = {
    "window_m": 10.0,
    "stride_m": 25.0,
    "grid": "snowdesk-terrain-5m-3035",
    "points": [[7.4, 46.1], [7.41, 46.11]],
    "segments": [{"angle_deg": 34.2, "aspect_deg": 105.3}],
    # A CURRENT record carries ``heights`` (SNOW-1043), one per boundary:
    # the key's presence is what the candidate queryset reads as "this
    # row is up to date".
    "heights": [2000.0, 2010.0],
}


def _run(*args: str) -> str:
    """Run the command with no delay and return its stdout.

    ``--delay 0`` on every call: the default paces itself a second per
    route against the tile origin, and a test that waited for that would
    be measuring ``time.sleep``.

    Args:
        args: Extra command-line arguments.

    Returns:
        Everything the command wrote to stdout.

    """
    out = StringIO()
    call_command(COMMAND, "--delay", "0", *args, stdout=out)
    return out.getvalue()


@pytest.mark.django_db
class TestReadOnlyByDefault:
    """The bare invocation reports and does nothing else."""

    def test_it_makes_no_request_at_all(self) -> None:
        """Not merely no write: a preview must not spend the origin's bandwidth."""
        RouteFactory.create()

        with patch(_BUILDER) as builder:
            output = _run()

        builder.assert_not_called()
        assert "[READ-ONLY]" in output

    def test_it_writes_nothing(self) -> None:
        """The candidate is still a candidate afterwards."""
        route = RouteFactory.create()

        with patch(_BUILDER, return_value=RECORD):
            _run()

        route.refresh_from_db()
        assert route.slope_samples is None

    def test_it_counts_the_candidates(self) -> None:
        """Two unsampled routes are two the operator would be committing to."""
        RouteFactory.create()
        RouteFactory.create()

        with patch(_BUILDER):
            output = _run()

        assert "2 route(s)" in output


@pytest.mark.django_db
class TestCommit:
    """--commit samples the terrain and stores the answer."""

    def test_it_stores_the_record(self) -> None:
        """The row ends up carrying exactly what the sampler returned."""
        route = RouteFactory.create()

        with patch(_BUILDER, return_value=RECORD):
            _run("--commit")

        route.refresh_from_db()
        assert route.slope_samples == RECORD

    def test_an_already_sampled_route_is_not_a_candidate(self) -> None:
        """Idempotent: a second run has nothing to do."""
        RouteFactory.create(slope_samples=RECORD)

        with patch(_BUILDER) as builder:
            output = _run("--commit")

        builder.assert_not_called()
        assert "0 route(s)" in output

    def test_a_record_without_cruxes_is_current(self) -> None:
        """SNOW-1066 removed cruxes, so their key no longer selects a row.

        A record carrying ``heights`` and no ``cruxes`` — every record
        written since — is up to date, and re-walking it would spend
        terrain requests to learn nothing.
        """
        RouteFactory.create(slope_samples=RECORD)
        assert "cruxes" not in RECORD

        with patch(_BUILDER) as builder:
            output = _run("--commit")

        builder.assert_not_called()
        assert "0 route(s)" in output

    def test_a_record_written_before_heights_is_a_candidate_again(self) -> None:
        """SNOW-1043 added a key; a record without it serves device heights.

        Only a re-walk adds the model's heights, so a route sampled before
        that ticket keeps its altimeter's drift for good unless this
        command selects it.
        """
        legacy = {k: v for k, v in RECORD.items() if k != "heights"}
        route = RouteFactory.create(slope_samples=legacy)

        with patch(_BUILDER, return_value=RECORD) as builder:
            _run("--commit")

        builder.assert_called_once()
        route.refresh_from_db()
        assert route.slope_samples is not None
        assert "heights" in route.slope_samples

    def test_a_route_the_sampler_could_not_answer_for_stays_null(self) -> None:
        """Null keeps meaning NEVER SAMPLED, so a later run picks it up again."""
        route = RouteFactory.create()

        with patch(_BUILDER, return_value=None):
            output = _run("--commit")

        route.refresh_from_db()
        assert route.slope_samples is None
        assert "1 route(s) enqueued" in output

    def test_an_unanswered_route_is_not_a_failure(self) -> None:
        """An unreachable origin is retryable, not a partial run to alert on."""
        RouteFactory.create()

        with patch(_BUILDER, return_value=None):
            # No CommandError: the run completed, it just learned nothing.
            _run("--commit")

    def test_limit_stops_where_it_says(self) -> None:
        """The first small batch an operator watches before the whole table."""
        for _ in range(3):
            RouteFactory.create()

        with patch(_BUILDER, return_value=RECORD) as builder:
            _run("--commit", "--limit", "2")

        assert builder.call_count == 2


@pytest.mark.django_db
class TestSteepestWithin40M:
    """SNOW-1728: setting the tileset's URL makes older records stale."""

    @pytest.mark.parametrize(
        ("url", "extra", "stale"),
        [
            (_MSA_URL, {}, True),
            ("", {}, False),
            # Nulls are answers: no figure there, not "never looked".
            (_MSA_URL, {"steepest": [None]}, False),
        ],
    )
    def test_which_records_are_stale(
        self, settings: Any, url: str, extra: dict[str, Any], stale: bool
    ) -> None:
        """The key's absence, and only while the setting is set."""
        settings.TERRAIN_MSA_TILE_URL = url
        route = RouteFactory.create(slope_samples={**RECORD, **extra})
        walked = {**RECORD, "steepest": [38.5]}

        with patch(_BUILDER, return_value=walked) as builder:
            output = _run("--commit")

        assert f"{int(stale)} route(s)" in output
        assert builder.called is stale
        route.refresh_from_db()
        assert route.slope_samples == (walked if stale else {**RECORD, **extra})

    def test_the_walk_asks_for_the_figure(self) -> None:
        """Passed by every walk of a saved route, whatever the setting."""
        RouteFactory.create()

        with patch(_BUILDER, return_value=RECORD) as builder:
            _run("--commit")

        assert builder.call_args.kwargs == {"steepest": True}


@pytest.mark.django_db
class TestFailures:
    """One bad route must not take the batch with it."""

    def test_one_failure_does_not_abort_the_others(self) -> None:
        """The surviving routes are sampled; the command still exits non-zero."""
        first = RouteFactory.create()
        second = RouteFactory.create()

        def _explode_once(
            points: Any, label: str, *, steepest: bool = False
        ) -> dict[str, Any]:
            """Fail for the first route processed, succeed for the rest.

            Keyed on the LABEL, which carries the pk — ``points`` alone
            cannot tell two routes apart, and the label is what the walk
            is given to name a track in its own log lines.
            """
            if label == f"route pk={second.pk}":
                raise RuntimeError("tile origin misbehaved")
            return RECORD

        with patch(_BUILDER, side_effect=_explode_once):
            with pytest.raises(CommandError, match="1 failure"):
                _run("--commit")

        first.refresh_from_db()
        second.refresh_from_db()
        # ``-id`` ordering means the second row is processed first, so the
        # one that survived is the one created earlier.
        assert first.slope_samples == RECORD
        assert second.slope_samples is None


@pytest.mark.django_db
class TestTask:
    """The row task is idempotent and takes its turn on the tile origin."""

    def test_the_command_is_offered_to_the_ops_server(self) -> None:
        """It only enqueues, so run_command may start it."""
        command = load_command_class("apps.routes", COMMAND)
        assert getattr(command, "mcp_runnable") is True

    def test_a_route_sampled_since_is_not_walked(self) -> None:
        """A duplicate or late task re-reads the row and does nothing."""
        route = RouteFactory.create(slope_samples=RECORD)

        with patch(_BUILDER) as builder:
            assert backfill_route_slopes_task.call(route.pk) is None

        builder.assert_not_called()

    def test_a_walk_waits_for_the_tile_origin_slot(self) -> None:
        """The pace is the gap on the slot the SAC tour render shares."""
        route = RouteFactory.create()

        with (
            patch(_BUILDER, return_value=RECORD),
            patch("apps.routes.services.slope_segments.wait_for_slot") as wait,
        ):
            assert backfill_route_slopes_task.call(route.pk, 1.5) == "sampled"

        wait.assert_called_once_with(TILE_ORIGIN, 1.5)

    def test_an_open_breaker_leaves_the_route_for_the_next_run(self) -> None:
        """The tour render's outage mark keeps this task off the origin too."""
        route = RouteFactory.create()
        back_off(TILE_ORIGIN, 60)

        with patch(_BUILDER) as builder:
            assert backfill_route_slopes_task.call(route.pk) is None

        builder.assert_not_called()


def _surveyed(sampled_m: float, surveyed_m: float) -> dict[str, Any]:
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
    """SNOW-1459: ``--unsurveyed`` also walks current, partly unsurveyed routes."""

    def test_it_selects_only_partly_unsurveyed_rows(self) -> None:
        """A short survey is a candidate; a full one, or no summary, is not."""
        short = RouteFactory.create(slope_samples=_surveyed(1200.0, 400.0))
        RouteFactory.create(slope_samples=_surveyed(1200.0, 1200.0))
        RouteFactory.create(slope_samples=RECORD)

        with patch(_BUILDER, return_value=_surveyed(1200.0, 1200.0)) as builder:
            output = _run("--unsurveyed", "--commit")

        assert "1 route(s)" in output
        builder.assert_called_once()
        short.refresh_from_db()
        assert short.slope_samples is not None
        assert short.slope_samples["summary"]["surveyed_m"] == 1200.0

    def test_it_still_takes_the_stale_rows(self) -> None:
        """The option adds to the stale rows rather than replacing them."""
        RouteFactory.create()
        RouteFactory.create(slope_samples=_surveyed(1200.0, 400.0))

        with patch(_BUILDER):
            output = _run("--unsurveyed")

        assert "2 route(s)" in output

    def test_without_it_a_partly_unsurveyed_row_is_current(self) -> None:
        """The plain run is unchanged: it never walks a current record."""
        RouteFactory.create(slope_samples=_surveyed(1200.0, 400.0))

        with patch(_BUILDER) as builder:
            output = _run("--commit")

        builder.assert_not_called()
        assert "0 route(s)" in output

    def test_it_is_read_only_by_default(self) -> None:
        """No --commit: counted, not walked, not written."""
        route = RouteFactory.create(slope_samples=_surveyed(1200.0, 400.0))

        with patch(_BUILDER) as builder:
            output = _run("--unsurveyed")

        builder.assert_not_called()
        assert "[READ-ONLY]" in output
        assert "1 route(s)" in output
        route.refresh_from_db()
        assert route.slope_samples is not None
        assert route.slope_samples["summary"]["surveyed_m"] == 400.0

    def test_it_tallies_zeros_too(self) -> None:
        """Every count reaches the register, a zero included."""
        RouteFactory.create(slope_samples=_surveyed(1200.0, 1200.0))

        with patch(_BUILDER):
            _run("--unsurveyed")

        run = CommandRun.objects.filter(command=COMMAND).latest("created_at")
        assert run.counts["enqueued"] == 0
        assert run.counts["already_queued"] == 0
        assert run.counts["failed"] == 0
