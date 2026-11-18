"""
tests/ingest/migrations/test_0011_slf_white_risk_bulletin_page.py — SNOW-1527 follow-up repoint.

Runs the migration's function against the current models: every stored SLF
White Risk link becomes the one bulletin overview page, while an archive PDF,
another provider's link and a blank one are left alone.
"""

from __future__ import annotations

import importlib

import pytest
from django.apps import apps

from tests.factories import SourceBulletinFactory

migration = importlib.import_module(
    "apps.ingest.migrations.0011_slf_white_risk_bulletin_page"
)

PAGE = "https://whiterisk.ch/en/conditions/bulletin"
ARCHIVE = (
    "https://www.slf.ch/fileadmin/avalanche_bulletin/pdf/2026/03/"
    "Bulletin_2026-03-15_17-00_en.pdf"
)
ALBINA = "https://api.avalanche.report/albina/api/bulletins/pdf?date=x"


@pytest.mark.django_db
def test_repoint_sends_every_white_risk_link_to_the_bulletin_page() -> None:
    """Per-language White Risk links are repointed; nothing else changes."""
    english = SourceBulletinFactory.create(
        provider="SLF", pdf_url="https://whiterisk.ch/en/conditions"
    )
    french = SourceBulletinFactory.create(
        provider="SLF", pdf_url="https://whiterisk.ch/fr/conditions"
    )
    current = SourceBulletinFactory.create(provider="SLF", pdf_url=PAGE)
    archive = SourceBulletinFactory.create(provider="SLF", pdf_url=ARCHIVE)
    blank = SourceBulletinFactory.create(provider="SLF", pdf_url="")
    other = SourceBulletinFactory.create(provider="ALBINA", pdf_url=ALBINA)

    migration.repoint(apps, None)

    for row in (english, french, current, archive, blank, other):
        row.refresh_from_db()
    assert english.pdf_url == PAGE
    assert french.pdf_url == PAGE
    assert current.pdf_url == PAGE
    assert archive.pdf_url == ARCHIVE
    assert blank.pdf_url == ""
    assert other.pdf_url == ALBINA
