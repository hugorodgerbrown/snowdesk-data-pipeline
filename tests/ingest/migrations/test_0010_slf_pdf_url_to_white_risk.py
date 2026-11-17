"""
tests/ingest/migrations/test_0010_slf_pdf_url_to_white_risk.py — SNOW-1527 repair.

Runs the migration's function against the current models: every 2026/27 SLF
archive PDF URL becomes the White Risk page in its own language, while an
earlier season's PDF, another provider's link and a blank one are left alone.
"""

from __future__ import annotations

import importlib

import pytest
from django.apps import apps

from tests.factories import SourceBulletinFactory

migration = importlib.import_module(
    "apps.ingest.migrations.0010_slf_pdf_url_to_white_risk"
)

BASE = "https://www.slf.ch/fileadmin/avalanche_bulletin/pdf"
DEAD_EN = f"{BASE}/2026/11/Bulletin_2026-11-17_17-00_en.pdf"
DEAD_FR = f"{BASE}/2026/11/Bulletin_2026-11-16_08-00_fr.pdf"
LIVE = f"{BASE}/2026/03/Bulletin_2026-03-15_17-00_en.pdf"
ALBINA = "https://api.avalanche.report/albina/api/bulletins/pdf?date=x"


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (DEAD_EN, "https://whiterisk.ch/en/conditions"),
        (DEAD_FR, "https://whiterisk.ch/fr/conditions"),
        (
            f"{BASE}/2026/07/Bulletin_2026-07-01_08-00_xx.pdf",
            "https://whiterisk.ch/en/conditions",
        ),
        (LIVE, None),
        (f"{BASE}/2026/06/Bulletin_2026-06-30_17-00_en.pdf", None),
        (ALBINA, None),
        (f"{BASE}/example.pdf", None),
        ("", None),
    ],
)
def test_white_risk_url_for(url: str, expected: str | None) -> None:
    """Only an SLF archive PDF from the cutover on is rewritten."""
    assert migration.white_risk_url_for(url) == expected


@pytest.mark.django_db
def test_repair_rewrites_only_dead_slf_links() -> None:
    """Dead SLF rows are rewritten; live, other-provider and blank rows are not."""
    dead_en = SourceBulletinFactory.create(provider="SLF", pdf_url=DEAD_EN)
    dead_fr = SourceBulletinFactory.create(provider="SLF", pdf_url=DEAD_FR)
    live = SourceBulletinFactory.create(provider="SLF", pdf_url=LIVE)
    blank = SourceBulletinFactory.create(provider="SLF", pdf_url="")
    other = SourceBulletinFactory.create(provider="ALBINA", pdf_url=ALBINA)

    migration.repair(apps, None)

    for row in (dead_en, dead_fr, live, blank, other):
        row.refresh_from_db()
    assert dead_en.pdf_url == "https://whiterisk.ch/en/conditions"
    assert dead_fr.pdf_url == "https://whiterisk.ch/fr/conditions"
    assert live.pdf_url == LIVE
    assert blank.pdf_url == ""
    assert other.pdf_url == ALBINA
