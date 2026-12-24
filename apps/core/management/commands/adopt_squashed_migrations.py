"""
apps/core/management/commands/adopt_squashed_migrations.py — Adopt the squash.

SNOW-1739 replaced each app's migration history (215 files) with one or two
migrations generated from the models. A database built before the squash
already holds that schema, but its ``django_migrations`` table names the old
files, so a plain ``migrate`` would try to create every table again.

This command records the squashed migrations as applied on such a database,
without running them. It does so only when the database had applied every
old migration up to the point of the squash, which is the one state in which
its schema is known to match (proved by a schema comparison when the squash
was made: every column, constraint and index). A database that stops short
of that point is refused with a non-zero exit, so ``bin/build.sh`` stops the
deploy before ``migrate`` and the old release keeps running.

The old rows are left where they are. They cost nothing, and they let an
older release still recognise the database if a deploy is rolled back.

A fresh database (no old rows) and an adopted one (squash rows present) need
nothing, so the command is safe to run on every deploy, before ``migrate``.
Read-only by default; ``--commit`` writes the rows.

See docs/decisions/migrations-were-squashed-by-adoption.md.
"""

from __future__ import annotations

import argparse
import logging
from typing import Any

from django.core.management.base import CommandError
from django.db import DEFAULT_DB_ALIAS, connections, transaction
from django.db.migrations.recorder import MigrationRecorder

from apps.core.command_register import RegisteredCommand

logger = logging.getLogger(__name__)

# The last old migration of each squashed app: a database must have applied
# every one of these before it can adopt the squash.
SQUASHED_AFTER: dict[str, str] = {
    "accounts": "0016_account_pace",
    "bulletins": "0032_albina_provider_label",
    "core": "0012_tunablevalue",
    "downloads": "0003_downloadarea_shape",
    "favourites": "0014_favourite_unique_user_location",
    "feedback": "0002_remove_feedbackmessage_page",
    "ingest": "0015_source_tendency",
    "locations": "0013_location_weather_requested_at",
    "map": "0003_delete_map_3d_share",
    "oauth": "0003_delete_hand_written_oauth_server",
    "observations": "0013_fieldobservation_trip",
    "regions": "0029_resort_curated",
    "routes": "0021_timing_lift_ranges_help_text",
    "suunto": "0002_workout_import",
    "trips": "0016_timing_lift_ranges_help_text",
    "weather": "0020_snowstation_location",
}

# The migrations that replaced them. ``oauth`` has no models left, so it has
# no squashed migration at all.
SQUASHED_MIGRATIONS: tuple[tuple[str, str], ...] = (
    ("accounts", "0001_squashed"),
    ("accounts", "0002_squashed"),
    ("bulletins", "0001_squashed"),
    ("bulletins", "0002_squashed"),
    ("core", "0001_squashed"),
    ("downloads", "0001_squashed"),
    ("favourites", "0001_squashed"),
    ("favourites", "0002_squashed"),
    ("feedback", "0001_squashed"),
    ("ingest", "0001_squashed"),
    ("locations", "0001_squashed"),
    ("locations", "0002_squashed"),
    ("map", "0001_squashed"),
    ("observations", "0001_squashed"),
    ("observations", "0002_squashed"),
    ("regions", "0001_squashed"),
    ("routes", "0001_squashed"),
    ("routes", "0002_squashed"),
    ("suunto", "0001_squashed"),
    ("trips", "0001_squashed"),
    ("weather", "0001_squashed"),
)


class Command(RegisteredCommand):
    """Record the squashed migrations as applied on a pre-squash database.

    SNOW-602 exempt: no per-row queryset loop. It reads one small table
    (``django_migrations``) once and writes at most 21 rows.
    """

    verbosity = 1

    help = (
        "Record the squashed migrations as applied on a database built before "
        "the squash, after checking it had applied every old migration. "
        "Does nothing on a fresh or already adopted database. Read-only by "
        "default; pass --commit to write."
    )

    def add_arguments(self, parser: argparse.ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the rows. Without this flag the command is read-only.",
        )
        parser.add_argument(
            "--database",
            default=DEFAULT_DB_ALIAS,
            help="The database to adopt. Defaults to 'default'.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Execute the command."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        self.verbosity = verbosity
        connection = connections[options["database"]]
        recorder = MigrationRecorder(connection)

        to_record = self._plan(recorder)
        self.tally("recorded", len(to_record))
        if not to_record:
            return

        if verbosity >= 1:
            self.stdout.write(
                f"Would record {len(to_record)} squashed migrations as applied."
                if not commit
                else f"Recording {len(to_record)} squashed migrations as applied."
            )
        if not commit:
            self.stdout.write(
                self.style.WARNING(
                    "[READ-ONLY] dry-run — no rows written. Pass --commit to persist."
                )
            )
            return

        with transaction.atomic(using=connection.alias):
            for app_label, name in to_record:
                recorder.record_applied(app_label, name)
        logger.info("Adopted the squash: recorded %d migrations", len(to_record))
        if verbosity >= 1:
            self.stdout.write(self.style.SUCCESS("Squash adopted."))

    def _plan(self, recorder: MigrationRecorder) -> list[tuple[str, str]]:
        """Return the squashed migrations to record, or raise if the DB is behind.

        Args:
            recorder: The migration recorder for the target database.

        Returns:
            The (app, name) pairs to record; empty for a fresh database or
            one that has already adopted the squash.

        Raises:
            CommandError: The database applied some old migrations but not
                all of them, or holds part of the squash.

        """
        if not recorder.has_table():
            self._say("Fresh database: nothing to adopt.")
            return []
        applied = set(recorder.applied_migrations())
        squash = set(SQUASHED_MIGRATIONS)
        held = squash & applied
        if held == squash:
            self._say("The squash is already adopted.")
            return []
        if held:
            raise CommandError(
                "This database records only part of the squash "
                f"({len(held)} of {len(squash)} migrations). Fix it by hand."
            )
        old = {key for key in applied if key[0] in SQUASHED_AFTER}
        if not old:
            self._say("Fresh database: nothing to adopt.")
            return []
        missing = sorted(
            f"{app_label}.{name}"
            for app_label, name in SQUASHED_AFTER.items()
            if (app_label, name) not in applied
        )
        if missing:
            raise CommandError(
                "This database stops short of the squash, so its schema cannot be "
                "trusted to match. Deploy the last release before the squash first "
                "(locally: delete db.sqlite3 and let bin/init-worktree reseed it). "
                f"Not applied: {', '.join(missing)}"
            )
        return sorted(squash)

    def _say(self, message: str) -> None:
        """Write an informational line at verbosity 1 and above.

        Args:
            message: The line to write.

        """
        if self.verbosity >= 1:
            self.stdout.write(message)
