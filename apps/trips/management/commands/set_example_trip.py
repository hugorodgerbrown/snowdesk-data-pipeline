"""set_example_trip — set the sample shared trip the homepage opens.

SNOW-1604. The homepage's Trips card opens one shared trip, Backside Mont
Fort, so a first-time visitor sees what a trip link shows before they have
one. This command is the only thing that sets it
(``apps.trips.services.example.set_example_trip``), and it takes the
example route's own steps (``set_example_route``):

1. makes sure the example owner account exists
   (``apps.routes.services.example.EXAMPLE_OWNER_EMAIL``, which nobody
   signs in to, so the trip sits in nobody's own trips list);
2. creates the canonical ``mont-fort-backside.gpx`` as one of its routes,
   through ``create_route``, unless the owner already holds it;
3. plans the trip on that route through ``create_trip``, unless the owner
   already has it, with the meeting point's three words stored;
4. shares the trip and marks it the example.

Bare, it says what the example is now and tallies what a ``--commit`` run
would change (``routes_created``, ``trips_created``, ``example_set``, each
0 or 1); it writes nothing and asks the terrain origin nothing.
``mcp_runnable``: one route and one trip, finishing in seconds, so the ops
server can run it as a release's post-deploy step
(``tests/core/test_remote_commands.py``). ``--commit`` makes one terrain
lookup through ``create_route``, as ``import_ski_tours`` makes its one
download.

Usage:
    # Preview.
    uv run python manage.py set_example_trip

    # Set it.
    uv run python manage.py set_example_trip --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.core.management.base import CommandError
from django.urls import reverse

from apps.core.command_register import RegisteredCommand
from apps.trips.models import Trip
from apps.trips.services.example import (
    EXAMPLE_TRIP_TRACK,
    ExampleTripChanges,
    example_trip,
    pending_example_trip_changes,
    set_example_trip,
)

logger = logging.getLogger(__name__)

# What a run that has nothing to do prints last. bin/init-worktree greps for
# it to stay quiet on a session where the example is already set.
UP_TO_DATE = "Example trip up to date."


def _describe(current: Trip | None) -> str:
    """Say what the example trip is now, for the run's first line.

    Args:
        current: The live example trip, or None.

    Returns:
        One line for stdout.

    """
    if current is None:
        return "No example trip is set."
    return (
        f"Current example trip: {current.display_name} "
        f"(share {current.share_token}, "
        f"{reverse('trips:share_page', args=[current.share_token])})"
    )


class Command(RegisteredCommand):
    """Set the example trip the homepage's Trips card opens.

    Read-only by default; pass --commit to write. Exits non-zero when the
    track cannot be imported or the trip cannot be made.
    """

    mcp_runnable = True
    help = (
        "Set the sample shared trip the homepage opens (Backside Mont Fort), "
        "creating the example owner's route and trip if absent. Read-only "
        "unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to register on.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the change. Without it the command only reports.",
        )

    def _tally_changes(self, changes: ExampleTripChanges) -> None:
        """Tally each change by name, zeros included.

        Args:
            changes: What the run changed, or would change.

        """
        self.tally("routes_created", changes.routes_created)
        self.tally("trips_created", changes.trips_created)
        self.tally("example_set", changes.example_set)

    def handle(self, *args: Any, **options: Any) -> None:
        """Report, and with --commit set, the example trip.

        Args:
            args: Unused positional arguments.
            options: Parsed command-line options.

        Raises:
            CommandError: When the route or the trip cannot be made.

        """
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        if verbosity >= 1:
            self.stdout.write(_describe(example_trip()))

        if not commit:
            changes = pending_example_trip_changes()
            self._tally_changes(changes)
            if verbosity >= 1:
                if not changes.any:
                    self.stdout.write(UP_TO_DATE)
                    return
                self.stdout.write(
                    f"Would set the example trip from {EXAMPLE_TRIP_TRACK}: "
                    f"routes_created={changes.routes_created} "
                    f"trips_created={changes.trips_created} "
                    f"example_set={changes.example_set} [READ-ONLY]"
                )
                self.stdout.write(
                    "Read-only run — nothing written. Pass --commit to apply."
                )
            return

        try:
            trip, changes = set_example_trip()
        except Exception as exc:  # noqa: BLE001 — reported as the command's failure, with the cause
            self.tally("failed", 1)
            logger.exception("set_example_trip: could not set the example trip")
            raise CommandError(f"Could not set the example trip: {exc}") from exc
        self._tally_changes(changes)
        if verbosity >= 1:
            if not changes.any:
                self.stdout.write(UP_TO_DATE)
                return
            self.stdout.write(
                f"Example trip set: {trip.display_name} (share {trip.share_token})"
            )
