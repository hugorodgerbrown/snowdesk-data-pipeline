"""
apps/bulletins/management/commands/round_grouping_boundaries.py — Management command.

Rounds the ``BulletinGrouping.boundary`` rows stored before SNOW-1788 to the
precision ingest now writes (``DRAWN_PLACES`` decimal places, about 10 cm).
The outline is only ever drawn, and full precision made a day's outlines
about 60% larger to download.

Read-only by default — pass ``--commit`` to write. A second run finds nothing
to change. Pure computation on stored rows, so no task queue and no pace.

Typical use::

    python manage.py round_grouping_boundaries            # count the rows
    python manage.py round_grouping_boundaries --commit   # round them
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.db import transaction

from apps.bulletins.models import BulletinGrouping
from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.regions.services.geometry import round_geometry

logger = logging.getLogger(__name__)

# Outlines run to tens of kilobytes each, so few are held at once.
_CHUNK_SIZE = 50


def _round_row(pk: int) -> bool:
    """Round one grouping under a lock, so a concurrent ingest is not undone.

    Args:
        pk: The grouping's primary key.

    Returns:
        True when the row was written, False when it has gone or an ingest
        has already stored it rounded.

    """
    with transaction.atomic():
        row = BulletinGrouping.objects.select_for_update().filter(pk=pk).first()
        if row is None:
            return False
        rounded = round_geometry(row.boundary)
        if rounded == row.boundary:
            return False
        row.boundary = rounded
        row.save(update_fields=["boundary", "updated_at"])
    return True


class Command(RegisteredCommand):
    """Round every stored bulletin outline to the drawn precision."""

    help = (
        "Round every BulletinGrouping.boundary to the precision the map draws "
        "(6 decimal places). Read-only unless --commit."
    )

    # A few thousand small writes: it finishes in minutes.
    mcp_runnable = True

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to register on.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the rounded outlines. Without it, only count them.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Count, and with ``--commit`` round, the full-precision outlines.

        Args:
            args: Unused positional arguments.
            options: Parsed command-line options.

        """
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        updated = unchanged = 0
        rows = iterate_rows(
            self,
            BulletinGrouping.objects.only("pk", "target_date", "countries", "boundary"),
            # A read-only run prints its summary and no line per row.
            verbosity=verbosity if commit else 0,
            describe=lambda row: f"{row.target_date} {','.join(row.countries)}",
            chunk_size=_CHUNK_SIZE,
        )
        for row in rows:
            needs_rounding = round_geometry(row.boundary) != row.boundary
            if needs_rounding and (not commit or _round_row(row.pk)):
                updated += 1
            else:
                unchanged += 1

        self.tally("updated", updated)
        self.tally("unchanged", unchanged)
        verb = "updated" if commit else "would be updated"
        self.stdout.write(
            self.style.SUCCESS(
                f"BulletinGrouping: 0 created, {updated} {verb}, 0 deleted, "
                f"{unchanged} unchanged."
                + ("" if commit else " [READ-ONLY] Pass --commit to write.")
            )
        )
        logger.info(
            "round_grouping_boundaries finished: updated=%d unchanged=%d commit=%s",
            updated,
            unchanged,
            commit,
        )
