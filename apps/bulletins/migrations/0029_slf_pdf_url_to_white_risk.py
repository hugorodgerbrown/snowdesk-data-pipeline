"""
apps/bulletins/migrations/0029_slf_pdf_url_to_white_risk.py — repair 2026/27 SLF links.

SNOW-1527: SLF stopped publishing a whole-country PDF bulletin from winter
2026/27, so every archive PDF URL stored for this season 404s. A re-fetch
whose content hash is unchanged writes nothing, so the stored rows would
keep the dead link; this rewrites each to SLF's White Risk bulletin page in
the PDF's own language. Earlier seasons' PDFs still resolve and are left
alone. Self-contained, as a migration must be: it mirrors
``apps.ingest.normalise.slf.slf_pdf_url`` at the time of writing.
"""

from __future__ import annotations

import logging
import re
from datetime import date
from typing import Any

from django.db import migrations

logger = logging.getLogger(__name__)

_ARCHIVE_BASE = "https://www.slf.ch/fileadmin/avalanche_bulletin/pdf/"
_ARCHIVE_PDF = re.compile(
    r"/Bulletin_(?P<day>\d{4}-\d{2}-\d{2})_\d{2}-\d{2}_(?P<lang>[a-z]{2})\.pdf$"
)
_RETIRED_FROM = date(2026, 7, 1)
_WHITE_RISK_LANGS = frozenset({"de", "fr", "it", "en"})


def white_risk_url_for(pdf_url: str) -> str | None:
    """
    Return the White Risk page a dead SLF archive PDF URL should become.

    Args:
        pdf_url: A stored ``pdf_url``.

    Returns:
        The replacement URL, or ``None`` when the URL is not an SLF archive
        PDF issued on or after the cutover.

    """
    if not pdf_url.startswith(_ARCHIVE_BASE):
        return None
    match = _ARCHIVE_PDF.search(pdf_url)
    if match is None or date.fromisoformat(match["day"]) < _RETIRED_FROM:
        return None
    lang = match["lang"] if match["lang"] in _WHITE_RISK_LANGS else "en"
    return f"https://whiterisk.ch/{lang}/conditions"


def repair(apps: Any, schema_editor: Any) -> None:
    """Rewrite every 2026/27 SLF archive PDF URL to White Risk."""
    model = apps.get_model("bulletins", "Bulletin")
    rows = (
        model.objects.filter(source="SLF", pdf_url__startswith=_ARCHIVE_BASE)
        .only("pk", "pdf_url")
        .order_by("-id")
    )
    changed = []
    for row in rows.iterator():
        new_url = white_risk_url_for(row.pdf_url)
        if new_url is not None:
            row.pdf_url = new_url
            changed.append(row)
    model.objects.bulk_update(changed, ["pdf_url"], batch_size=500)
    logger.info("SNOW-1527: rewrote %d SLF pdf_url values", len(changed))


class Migration(migrations.Migration):
    """Repair stored 2026/27 SLF links (SNOW-1527)."""

    dependencies = [
        ("bulletins", "0028_bulletinalert_push_delivery"),
    ]

    operations = [
        migrations.RunPython(repair, migrations.RunPython.noop),
    ]
