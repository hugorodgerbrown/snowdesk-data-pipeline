"""import_suunto_workouts — catch up on Suunto workouts the webhook missed (SNOW-1652).

Suunto tells Snowdesk about each new workout by webhook, and the import
happens then. A webhook can be lost (an outage either side, a deploy at the
wrong moment), so this runs once a day: for every connection with "Bring in
my tours" on, whose reader the ``suunto_workout_import`` flag covers, it
lists the workouts that started in the last week (never before
``import_since``), keeps the snow sports the ledger has not seen, and
enqueues ``import_suunto_workout`` for each, through
``apps.core.command_tasks.enqueue_each``. The task re-checks everything
and writes in one transaction, so a workout the webhook brings in while
this runs is imported once.

Listing is read-only and runs in both modes, so a dry run says what would
come in. A read-only run never refreshes a token, since a refused refresh
deletes the connection: a connection whose token has expired, or that
Suunto refuses, is skipped and said so. With ``--commit`` the token rules
are ``send_route``'s (``apps.suunto.services.with_fresh_token``).

Exits non-zero when any connection's listing failed (an outage, or an
answer carrying an error) or any task run inline failed.

Usage:
    # Preview — lists, says what would be imported, enqueues nothing.
    uv run python manage.py import_suunto_workouts

    # Enqueue one import per missing workout.
    uv run python manage.py import_suunto_workouts --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from django.core.management.base import CommandError
from django.utils import timezone

from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.suunto.client import SuuntoAuthExpired, SuuntoClient, SuuntoError
from apps.suunto.crypto import TokenDecryptionError
from apps.suunto.models import SuuntoConnection
from apps.suunto.services import with_fresh_token
from apps.suunto.workout_import import (
    SUUNTO_PACE_S,
    Workout,
    flag_on_for,
    import_suunto_workout,
    snow_workouts_to_import,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Unit:
    """One workout to import: the connection's pk and Suunto's key."""

    connection_pk: int
    workout_key: str
    label: str


class _Skipped(Exception):
    """A read-only run will not touch this connection's token."""


def _describe(connection: SuuntoConnection) -> str:
    """Return a connection's countdown label, from loaded fields only."""
    return connection.to_string()


class Command(RegisteredCommand):
    """Enqueue an import for each recent Suunto snow workout not yet in.

    Read-only by default; pass --commit to enqueue.
    """

    help = (
        "List each enabled Suunto connection's workouts from the last week and "
        "enqueue an import for every snow workout not yet brought in. "
        "Read-only unless --commit is passed."
    )

    # It lists a page or two per reader and only enqueues: minutes at most.
    mcp_runnable = True

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Enqueue one import per missing workout. Without this flag the "
                "command lists and reports, and enqueues nothing."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """List each enabled connection and enqueue its missing workouts."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        units, listed, skipped, failed = self._collect(commit, verbosity)
        self.tally("connections_listed", listed)
        self.tally("connections_skipped", skipped)
        self.tally("connections_failed", failed)
        counts = enqueue_each(
            self,
            units,
            import_suunto_workout,
            args=lambda unit: (unit.connection_pk, unit.workout_key),
            describe=lambda unit: unit.label,
            commit=commit,
            verbosity=verbosity,
            pace=SUUNTO_PACE_S,
        )
        logger.info(
            "import_suunto_workouts finished: listed=%d skipped=%d failed=%d "
            "enqueued=%d already_queued=%d task_failed=%d commit=%s",
            listed,
            skipped,
            failed,
            counts.enqueued,
            counts.already_queued,
            counts.failed,
            commit,
        )
        if verbosity >= 1:
            verb = "Enqueued" if commit else "Would enqueue"
            self.stdout.write(
                self.style.SUCCESS(
                    f"{verb} {counts.enqueued} workout(s) from {listed} "
                    f"connection(s); {counts.already_queued} already queued."
                )
            )
            if not commit:
                self.stdout.write(
                    self.style.NOTICE("Read-only run — pass --commit to enqueue.")
                )
        if failed or counts.failed:
            raise CommandError(
                f"import_suunto_workouts: {failed} connection(s) could not be "
                f"listed and {counts.failed} import(s) failed. Check logs."
            )

    def _collect(
        self, commit: bool, verbosity: int
    ) -> tuple[list[_Unit], int, int, int]:
        """List every enabled connection; return what to enqueue and counts.

        Args:
            commit: Whether the run may refresh tokens.
            verbosity: Django's ``--verbosity``.

        Returns:
            ``(units, listed, skipped, failed)``.

        """
        now = timezone.now()
        client = SuuntoClient()
        connections = SuuntoConnection.objects.filter(
            import_enabled=True
        ).select_related("user")
        units: list[_Unit] = []
        listed = skipped = failed = 0
        for connection in iterate_rows(
            self, connections, verbosity=verbosity, describe=_describe
        ):
            if not flag_on_for(connection.user):
                skipped += 1
                continue
            try:
                found = self._list(connection, client, now, commit)
            except _Skipped as reason:
                self._say(verbosity, f"  skipped: {reason}")
                skipped += 1
                continue
            except SuuntoAuthExpired:
                self._say(verbosity, "  Suunto refused the sign-in; disconnected")
                skipped += 1
                continue
            except SuuntoError as exc:
                logger.error(
                    "import_suunto_workouts: listing failed for user %s: %s",
                    connection.user_id,
                    exc,
                )
                failed += 1
                continue
            listed += 1
            label = connection.to_string()
            units.extend(
                _Unit(connection.pk, workout.key, f"{label} {workout.key}")
                for workout in found
            )
        return units, listed, skipped, failed

    def _list(
        self,
        connection: SuuntoConnection,
        client: SuuntoClient,
        now: datetime,
        commit: bool,
    ) -> list[Workout]:
        """Return the connection's snow workouts the ledger lacks.

        Args:
            connection: The reader's connection.
            client: The Suunto client.
            now: The run's clock.
            commit: Whether the run may refresh the token.

        Returns:
            The workouts to enqueue.

        Raises:
            _Skipped: A read-only run met an expired or unreadable token.
            SuuntoAuthExpired: Suunto refused the reader (with --commit the
                connection has been deleted).
            SuuntoError: The listing failed.

        """
        if commit:
            return with_fresh_token(
                connection,
                lambda access: list(
                    snow_workouts_to_import(connection, access, client, now)
                ),
                client=client,
                what="workout list",
            )
        if connection.is_expired:
            raise _Skipped("token expired; a --commit run refreshes it")
        try:
            access = connection.access_token
        except TokenDecryptionError:
            raise _Skipped("stored token unreadable") from None
        return list(snow_workouts_to_import(connection, access, client, now))

    def _say(self, verbosity: int, text: str) -> None:
        """Write ``text`` at verbosity 1 and above.

        Args:
            verbosity: Django's ``--verbosity``.
            text: The line.

        """
        if verbosity >= 1:
            self.stdout.write(text)
