"""backfill_trip_pace — give recorded trips their pace record (SNOW-1650).

``Trip.pace`` is written whenever a trip's recording, terrain or render
changes (``apps.trips.services.pace.refresh_trip_pace``), so every trip
recorded from SNOW-1650 on has one. A trip recorded before it has a null,
and nothing else would fill it in: Settings' "Your pace" would not count
those days. This command selects every trip with a recording's start and
no record (``needs_pace``) and enqueues one ``backfill_trip_pace_task``
per trip, through ``apps.core.command_tasks.enqueue_each``. The task
re-reads its row, so a duplicate enqueue or a trip refreshed since is a
no-op, and the command is idempotent.

A trip whose line has no times answers no record, and stays a candidate:
there are few, and it costs a read each run. Pure computation in the task,
with no outside call, so no ``--delay``.

Usage:
    # Preview — how many trips would get a record; writes nothing.
    uv run python manage.py backfill_trip_pace

    # Enqueue one task per trip.
    uv run python manage.py backfill_trip_pace --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError

from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.trips.models import Trip
from apps.trips.services.pace import backfill_trip_pace_task, needs_pace

logger = logging.getLogger(__name__)


class Command(RegisteredCommand):
    """Enqueue a pace record for every recorded Trip that has none.

    Read-only by default; pass --commit to enqueue. Exits non-zero if any
    enqueue failed.
    """

    help = (
        "Enqueue a pace record (SNOW-1650) for every Trip with a recording "
        "and no Trip.pace. Read-only unless --commit."
    )

    # It only enqueues, so it finishes in seconds.
    mcp_runnable = True

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to register on.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Enqueue one task per trip. Without this flag the command "
                "reports the candidates and writes nothing."
            ),
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Enqueue at most this many trips. Defaults to 0: every candidate.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Enqueue every candidate trip.

        Args:
            args: Unused positional arguments.
            options: Parsed command-line options.

        Raises:
            CommandError: When any enqueue failed, so cron/CI sees non-zero.

        """
        commit: bool = options["commit"]
        limit: int = options["limit"]
        verbosity: int = options["verbosity"]

        # Slim: the task re-reads its row.
        candidates = Trip.objects.filter(needs_pace()).only("pk", "uuid")
        total = candidates.count()
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Recording the pace of {total} trip(s){flag_label}"
            )
        )
        counts = enqueue_each(
            self,
            candidates,
            backfill_trip_pace_task,
            args=lambda row: (row.pk,),
            describe=lambda row: row.uuid,
            commit=commit,
            verbosity=verbosity,
            limit=limit,
        )
        logger.info(
            "backfill_trip_pace finished: enqueued=%d already_queued=%d "
            "failed=%d commit=%s",
            counts.enqueued,
            counts.already_queued,
            counts.failed,
            commit,
        )
        if verbosity >= 1:
            verb = "enqueued" if commit else "would be enqueued"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {counts.enqueued} trip(s) {verb}, "
                    f"{counts.already_queued} already queued."
                )
            )
        if counts.failed:
            raise CommandError(
                f"backfill_trip_pace completed with {counts.failed} "
                "failure(s). Check logs for details."
            )
