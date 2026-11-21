"""
apps/bulletins/management/commands/reload_meteofrance_from_xml.py — The reload.

SNOW-1539. The 2025/26 Météo-France season is held as bulletins scraped
from BRA PDFs. This command reloads every day of it,
``RELOAD_FIRST_DAY`` to ``RELOAD_LAST_DAY``, from the BRA archive's XML on
data.gouv.fr (SNOW-1538), the document the live API serves: one
``load_meteofrance_day_task`` per day, newest first, through
``apps.core.command_tasks.enqueue_each`` (AGENTS.md command rule 7). Each
task runs ``run_meteofrance_pipeline(day, day)``, which stores and applies
the day's XML bulletins alongside the PDF rows; their ids differ, so
nothing is overwritten. ``purge_pdf_meteofrance_bulletins`` removes the
PDF rows afterwards.

A read-only run counts the days it would enqueue and the French rows
already held in the window: those scraped from a PDF and those from the
XML. Re-running it after a reload is the check that the XML rows landed.
The tasks are paced on the archive and back off when a run fails outright;
a day that fails stays a candidate, and a re-run reloads it (a day already
held is listed but its files are not fetched again).

On a queued backend (production) ``--commit`` returns in seconds; under
``ImmediateBackend`` (dev, test, staging) each day runs inline, about half
a minute each, and a failed one counts towards the exit code.

Usage:
    uv run python manage.py reload_meteofrance_from_xml           # preview
    uv run python manage.py reload_meteofrance_from_xml --commit  # enqueue

Runbook: docs/runbooks/reload-meteofrance-from-xml.md.
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from datetime import date
from typing import Any

from django.core.management.base import CommandError

from apps.bulletins.services.meteofrance_xml_reload import (
    RELOAD_FIRST_DAY,
    RELOAD_LAST_DAY,
    RELOAD_PACE_S,
    load_meteofrance_day_task,
    reload_days,
)
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.ingest.public import SourceBulletin

logger = logging.getLogger(__name__)


def held_counts() -> tuple[int, int]:
    """Return how many French rows the window holds, from PDFs and from XML.

    Returns:
        ``(pdf_rows, xml_rows)``.

    """
    window = SourceBulletin.objects.filter(
        provider=SourceBulletin.Provider.METEOFRANCE,
        target_date__gte=RELOAD_FIRST_DAY,
        target_date__lte=RELOAD_LAST_DAY,
    )
    pdf_rows = SourceBulletin.objects.pdf_derived(
        RELOAD_FIRST_DAY, RELOAD_LAST_DAY
    ).count()
    return pdf_rows, window.count() - pdf_rows


class Command(RegisteredCommand):
    """Enqueue the reload of each 2025/26 Météo-France day from the XML archive."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Enqueue one background task per day of the 2025/26 Météo-France "
        f"season ({RELOAD_FIRST_DAY} to {RELOAD_LAST_DAY}); each reloads the "
        "day from the BRA archive's XML on data.gouv.fr. Read-only unless "
        "--commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to configure.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Enqueue the tasks. Without it the command counts them.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Count the held rows, then enqueue a task per day.

        Raises:
            CommandError: A task run inline failed.

        """
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        pdf_rows, xml_rows = held_counts()
        self.tally("pdf_rows", pdf_rows)
        self.tally("xml_rows", xml_rows)
        days = reload_days()
        label = "" if commit else " [READ-ONLY]"
        if verbosity >= 1:
            self.stdout.write(
                self.style.MIGRATE_HEADING(
                    f"Reloading {len(days)} Météo-France day(s), "
                    f"{RELOAD_FIRST_DAY} to {RELOAD_LAST_DAY}, from the XML "
                    f"archive{label}"
                )
            )
            self.stdout.write(
                f"Held in the window: {pdf_rows} from PDFs, {xml_rows} from XML."
            )

        counts = enqueue_each(
            self,
            days,
            load_meteofrance_day_task,
            args=lambda day: (day.isoformat(),),
            describe=date.isoformat,
            commit=commit,
            verbosity=verbosity,
            pace=RELOAD_PACE_S,
        )
        if verbosity >= 1:
            verb = "Enqueued" if commit else "Would enqueue"
            self.stdout.write(
                self.style.SUCCESS(
                    f"{verb} {counts.enqueued} day(s); "
                    f"{counts.already_queued} already queued; "
                    f"{counts.failed} failed."
                )
            )
        logger.info(
            "reload_meteofrance_from_xml: enqueued=%d already_queued=%d failed=%d "
            "pdf_rows=%d xml_rows=%d commit=%s",
            counts.enqueued,
            counts.already_queued,
            counts.failed,
            pdf_rows,
            xml_rows,
            commit,
        )
        if counts.failed:
            raise CommandError(f"{counts.failed} day reload(s) failed")
