r"""
apps/bulletins/management/commands/purge_pdf_meteofrance_bulletins.py — The purge.

SNOW-1539, the second half of the XML reload. Once
``reload_meteofrance_from_xml`` has stored the 2025/26 French season from
the BRA archive's XML, the bulletins scraped from PDFs
(``SourceBulletin.objects.pdf_derived``: a ``customData.MF.source_file``)
are duplicates under other ids. This command deletes each one whose XML
sibling is held — same region code and target day, no ``source_file``,
published within ``PAIRING_TOLERANCE``, and applied as a ``Bulletin`` —
through one ``purge_pdf_bulletin_task`` per row
(``apps.core.command_tasks.enqueue_each``, AGENTS.md command rule 7). Each
task deletes the ``SourceBulletin`` and its ``Bulletin`` and recomputes the
day ratings they governed, in one transaction.

Every run first walks the candidates and reports how many are paired, how
many have no sibling (kept; reload their day and run again) and how many
of the paired are pointed at by a ``BulletinShare``. A share's bulletin
link is ``SET_NULL``, so ``--commit`` refuses while any paired row is
shared, unless ``--allow-orphaned-shares`` is passed — the gate the retired
``purge_legacy_meteofrance_bulletins`` kept (SNOW-562). A share keeps its
region and day, so its page still opens.

Read-only unless ``--commit`` is passed.

Usage:
    uv run python manage.py purge_pdf_meteofrance_bulletins           # preview
    uv run python manage.py purge_pdf_meteofrance_bulletins --commit  # enqueue
    # delete even bulletins a share points at
    uv run python manage.py purge_pdf_meteofrance_bulletins --commit \
        --allow-orphaned-shares

Runbook: docs/runbooks/reload-meteofrance-from-xml.md.
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from dataclasses import dataclass, field
from typing import Any

from django.core.management.base import CommandError

from apps.bulletins.services.meteofrance_xml_reload import (
    RELOAD_FIRST_DAY,
    RELOAD_LAST_DAY,
    purge_pdf_bulletin_task,
    shares_of,
    xml_sibling,
)
from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.core.command_tasks import enqueue_each
from apps.ingest.public import SourceBulletin

logger = logging.getLogger(__name__)

# What the walk and the countdown read off a candidate.
_ROW_FIELDS: tuple[str, ...] = (
    "pk",
    "bulletin_id",
    "provider",
    "caaml",
    "target_date",
    "region_codes",
)


@dataclass
class _Preview:
    """What one walk of the candidates found.

    Attributes:
        paired: Primary keys of the rows whose XML sibling is held.
        unpaired: How many candidates have no sibling.
        shared: How many paired rows a ``BulletinShare`` points at.

    """

    paired: list[int] = field(default_factory=list)
    unpaired: int = 0
    shared: int = 0


class Command(RegisteredCommand):
    """Enqueue the deletion of each PDF-scraped French bulletin the XML replaced."""

    # Offered to the ops MCP server's run_command (apps.core.remote_commands).
    mcp_runnable = True

    help = (
        "Enqueue one background task per Météo-France bulletin scraped from a "
        f"PDF ({RELOAD_FIRST_DAY} to {RELOAD_LAST_DAY}) whose XML sibling is "
        "held; each deletes it and recomputes its day ratings. Read-only "
        "unless --commit is passed."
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
        parser.add_argument(
            "--allow-orphaned-shares",
            action="store_true",
            help=(
                "Delete bulletins a BulletinShare points at, nulling the "
                "share's bulletin link. Without it --commit refuses while any "
                "is shared."
            ),
        )

    def _candidates(self) -> Any:
        """Return the PDF-scraped rows in the window, slim."""
        return SourceBulletin.objects.pdf_derived(
            RELOAD_FIRST_DAY, RELOAD_LAST_DAY
        ).only(*_ROW_FIELDS)

    def _walk(self, verbosity: int) -> _Preview:
        """Stream the candidates, pairing each with its XML sibling.

        Args:
            verbosity: Django's ``--verbosity``; the walk's countdown prints
                from 2, as the enqueue's prints from 1.

        Returns:
            The preview.

        """
        preview = _Preview()
        for row in iterate_rows(
            self,
            self._candidates(),
            verbosity=max(verbosity - 1, 0),
            describe=SourceBulletin.to_string,
        ):
            if xml_sibling(row) is None:
                preview.unpaired += 1
                continue
            preview.paired.append(row.pk)
            if shares_of(row.bulletin_id):
                preview.shared += 1
        return preview

    def handle(self, *args: Any, **options: Any) -> None:
        """Walk the candidates, gate on shares, then enqueue a task per pair.

        Raises:
            CommandError: ``--commit`` while a paired bulletin is shared
                without ``--allow-orphaned-shares``, or a task run inline
                failed.

        """
        commit: bool = options["commit"]
        allow: bool = options["allow_orphaned_shares"]
        verbosity: int = options["verbosity"]
        label = "" if commit else " [READ-ONLY]"
        if verbosity >= 1:
            self.stdout.write(
                self.style.MIGRATE_HEADING(
                    "Pairing PDF-scraped Météo-France bulletins with their XML "
                    f"siblings{label}"
                )
            )
        preview = self._walk(verbosity)
        self.tally("paired", len(preview.paired))
        self.tally("unpaired", preview.unpaired)
        self.tally("shared", preview.shared)
        if verbosity >= 1:
            self.stdout.write(
                f"{len(preview.paired)} paired, {preview.unpaired} with no XML "
                f"sibling (kept), {preview.shared} paired and shared."
            )
        if commit and preview.shared and not allow:
            raise CommandError(
                f"{preview.shared} paired bulletin(s) are pointed at by a "
                "BulletinShare; deleting them nulls the share's bulletin link. "
                "Pass --allow-orphaned-shares to proceed."
            )

        counts = enqueue_each(
            self,
            self._candidates().filter(pk__in=preview.paired),
            purge_pdf_bulletin_task,
            args=lambda row: (row.pk, allow),
            describe=SourceBulletin.to_string,
            commit=commit,
            verbosity=verbosity,
        )
        if verbosity >= 1:
            verb = "Enqueued" if commit else "Would enqueue"
            self.stdout.write(
                self.style.SUCCESS(
                    f"{verb} {counts.enqueued} purge(s); "
                    f"{counts.already_queued} already queued; "
                    f"{counts.failed} failed."
                )
            )
        if preview.unpaired and verbosity >= 1:
            self.stdout.write(
                self.style.WARNING(
                    f"{preview.unpaired} PDF row(s) have no XML sibling and stay; "
                    "reload their days and run again."
                )
            )
        logger.info(
            "purge_pdf_meteofrance_bulletins: paired=%d unpaired=%d shared=%d "
            "enqueued=%d failed=%d commit=%s",
            len(preview.paired),
            preview.unpaired,
            preview.shared,
            counts.enqueued,
            counts.failed,
            commit,
        )
        if counts.failed:
            raise CommandError(f"{counts.failed} purge task(s) failed")
