"""
apps/routes/management/commands/find_missed_lifts.py — add lift rides saved days missed.

SNOW-1740. A day saved before the stale-fix and queued-gap rules (PR
#2080) can hold a lift ridden out of signal as runs: it counts as
climbing, and the map, the profile and the lift list show no lift. The
file is gone, so the rides are looked for again on the stored points
(``track.lifts.missed_rides``, through
``apps.routes.services.edits.missed_lifts``): only a ride up a signal gap
the upload recorded, that no stored ride and no lift the owner marked
already covers. No ride is removed, moved or renamed.

Two passes. The first streams every timed recording — an uploaded Route
and a Trip holding a file or a Suunto workout, newest first — loading only
what the check reads, and keeps the primary keys of the rows that missed a
ride. Without ``--commit`` it stops there and prints how many routes and
tours it would update and how many rides it would add. With it, it
enqueues one task per kept row through ``enqueue_each``
(``add_missed_route_lifts_task``, ``add_missed_tour_lifts_task``), each
of which locks its row, checks it again and writes in one transaction, so
a second run adds nothing. Pure computation: the lift naming each task
queues asks the map through its own task.

Runs once per environment after the release that ships it, as the
``Deploy-Step: find_missed_lifts --commit`` trailer on its commit.

Usage:
    # Preview — how many routes, tours and rides; writes nothing.
    uv run python manage.py find_missed_lifts

    # Enqueue one task per day that missed a ride.
    uv run python manage.py find_missed_lifts --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError
from django.db.models import QuerySet

from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.routes.models import Route
from apps.routes.services.edits import missed_lifts
from apps.routes.services.missed_lifts import add_missed_route_lifts_task
from apps.trips.models import Trip
from apps.trips.services.tours import add_missed_tour_lifts_task

logger = logging.getLogger(__name__)

# What the check reads, and what a countdown line names a row by.
_CHECK_FIELDS = (
    "id",
    "uuid",
    "name",
    "points",
    "breaks",
    "timing",
    "original",
    "started_at",
)

# Rows streamed at once: each holds its stored line, and its original's.
_CHUNK_SIZE = 100


def _describe_route(row: Any) -> str:
    """Return a route's countdown label, from loaded fields only."""
    return f"route {row.name or row.uuid}"


def _describe_tour(row: Any) -> str:
    """Return a tour's countdown label, from loaded fields only."""
    return f"tour {row.name or row.uuid}"


class Command(RegisteredCommand):
    """Add the lift rides saved recordings missed in a signal gap.

    Read-only by default; pass --commit to enqueue. Exits non-zero when a
    row could not be checked or a task failed to enqueue.
    """

    help = (
        "Find saved recordings holding a lift ridden out of signal as runs, "
        "and enqueue a task per day to add the ride. Read-only unless --commit."
    )

    # The scan is computation over each recording, and the writes are
    # enqueued, so it finishes in minutes (AGENTS.md rule 7).
    mcp_runnable = True

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to register on.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Enqueue one task per day that missed a ride. Without it, "
            "only count them.",
        )

    def _scan(
        self, rows: QuerySet[Any], describe: Any, verbosity: int
    ) -> tuple[list[int], int, int]:
        """Check every row read-only and keep those that missed a ride.

        Args:
            rows: The timed recordings of one model, slim.
            describe: The countdown label.
            verbosity: The countdown's verbosity.

        Returns:
            ``(keys, rides, failed)``: the matching primary keys, the
            rides they would gain, and the rows the check failed on.

        """
        keys: list[int] = []
        rides = failed = 0
        for row in iterate_rows(
            self,
            rows,
            verbosity=verbosity,
            describe=describe,
            chunk_size=_CHUNK_SIZE,
        ):
            try:
                found = missed_lifts(row)
            except Exception:  # noqa: BLE001 — one malformed recording must not stop the scan; counted and the run exits non-zero
                logger.exception(
                    "find_missed_lifts: %s pk=%s could not be checked",
                    type(row).__name__,
                    row.pk,
                )
                failed += 1
                continue
            if found:
                keys.append(int(row.pk))
                rides += len(found)
        return keys, rides, failed

    def handle(self, *args: Any, **options: Any) -> None:
        """Find the days that missed a ride, then enqueue them with --commit.

        Args:
            args: Unused positional arguments.
            options: Parsed command-line options.

        Raises:
            CommandError: When a row could not be checked or a task failed
                to enqueue, so cron and the ops server see non-zero.

        """
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        # A read-only run is a preview read from its summary, so its
        # per-row lines need --verbosity 2.
        scan_verbosity = verbosity if commit else max(0, verbosity - 1)
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(f"Checking saved recordings{flag_label}")
        )

        route_keys, route_rides, route_failed = self._scan(
            Route.objects.filter(
                source=Route.Source.GPX, started_at__isnull=False
            ).only(*_CHECK_FIELDS),
            _describe_route,
            scan_verbosity,
        )
        tour_keys, tour_rides, tour_failed = self._scan(
            Trip.objects.exclude(gpx_element="")
            .filter(started_at__isnull=False)
            .only(*_CHECK_FIELDS),
            _describe_tour,
            scan_verbosity,
        )
        rides = route_rides + tour_rides
        failed = route_failed + tour_failed
        self.tally("routes", len(route_keys))
        self.tally("tours", len(tour_keys))
        self.tally("rides", rides)
        self.tally("created", 0)
        self.tally("deleted", 0)
        # A row the check failed on; enqueue_each adds its own.
        self.tally("failed", failed)

        already_queued = 0
        if commit:
            for keys, model, task, describe in (
                (route_keys, Route, add_missed_route_lifts_task, _describe_route),
                (tour_keys, Trip, add_missed_tour_lifts_task, _describe_tour),
            ):
                counts = enqueue_each(
                    self,
                    model.objects.filter(pk__in=keys)
                    .only("id", "uuid", "name")
                    .order_by("-id"),
                    task,
                    args=lambda row: (row.pk,),
                    describe=describe,
                    commit=True,
                    verbosity=verbosity,
                    tally_as="enqueued",
                )
                already_queued += counts.already_queued
                failed += counts.failed

        verb = "Enqueued updates to" if commit else "Would update"
        self.stdout.write(
            self.style.SUCCESS(
                f"{verb} {len(route_keys)} route(s) and {len(tour_keys)} "
                f"tour(s), adding {rides} lift ride(s); 0 created, 0 deleted; "
                f"{already_queued} already queued; {failed} failed."
            )
        )
        logger.info(
            "find_missed_lifts finished: commit=%s routes=%d tours=%d rides=%d "
            "already_queued=%d failed=%d",
            commit,
            len(route_keys),
            len(tour_keys),
            rides,
            already_queued,
            failed,
        )
        if failed:
            raise CommandError(
                f"find_missed_lifts completed with {failed} failure(s). "
                "Check logs for details."
            )
