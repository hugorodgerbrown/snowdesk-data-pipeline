"""
apps/bulletins/migrations/0030_slf_white_risk_bulletin_page.py — one White Risk link for SLF.

SNOW-1527 follow-up: migration 0029_slf_pdf_url_to_white_risk pointed each 2026/27 SLF bulletin at
White Risk's conditions page in the bulletin's own language. Every such link
now goes to one page, White Risk's English bulletin overview, from which a
reader navigates to their region. This rewrites every stored White Risk link
to it. Archive PDFs from earlier seasons still resolve and are left alone.
Self-contained, as a migration must be: it mirrors
``apps.ingest.normalise.slf.SLF_BULLETIN_PAGE_URL`` at the time of writing.
"""

from __future__ import annotations

import logging
from typing import Any

from django.db import migrations

logger = logging.getLogger(__name__)

_WHITE_RISK_BASE = "https://whiterisk.ch/"
_BULLETIN_PAGE = "https://whiterisk.ch/en/conditions/bulletin"


def repoint(apps: Any, schema_editor: Any) -> None:
    """Rewrite every stored SLF White Risk link to the bulletin overview."""
    model = apps.get_model("bulletins", "Bulletin")
    updated = (
        model.objects.filter(source="SLF", pdf_url__startswith=_WHITE_RISK_BASE)
        .exclude(pdf_url=_BULLETIN_PAGE)
        .update(pdf_url=_BULLETIN_PAGE)
    )
    logger.info("SNOW-1527: repointed %d SLF White Risk links", updated)


class Migration(migrations.Migration):
    """Point every SLF White Risk link at one page (SNOW-1527)."""

    dependencies = [
        ("bulletins", "0029_slf_pdf_url_to_white_risk"),
    ]

    operations = [
        migrations.RunPython(repoint, migrations.RunPython.noop),
    ]
