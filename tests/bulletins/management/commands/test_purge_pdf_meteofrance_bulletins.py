"""
tests/bulletins/management/commands/test_purge_pdf_meteofrance_bulletins.py — The purge.

purge_pdf_meteofrance_bulletins (SNOW-1539): every run walks the
PDF-scraped French rows and counts those paired with an XML sibling, those
with none and the paired ones a share points at; read-only by default;
``--commit`` refuses while a paired bulletin is shared unless
``--allow-orphaned-shares``, then enqueues one ``purge_pdf_bulletin_task``
per paired row. Tests run under ``ImmediateBackend``; the task is
tests/bulletins/services/test_meteofrance_xml_reload.py's subject.
"""

from __future__ import annotations

from io import StringIO

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from apps.bulletins.models import Bulletin
from apps.core.models import CommandRun
from apps.ingest.public import SourceBulletin
from tests.bulletins.services.test_meteofrance_xml_reload import (
    PDF_ID,
    pdf_caaml,
    store,
    xml_caaml,
)
from tests.factories import BulletinShareFactory

pytestmark = pytest.mark.usefixtures("fr_regions")


@pytest.fixture()
def fr_regions(db: object) -> None:
    """Load the French micro-regions the bulletins resolve to."""
    call_command("loaddata", "eaws_FR", verbosity=0)


def _run(*args: str) -> str:
    """Call the command and return its stdout."""
    out = StringIO()
    call_command(
        "purge_pdf_meteofrance_bulletins", *args, stdout=out, stderr=StringIO()
    )
    return out.getvalue()


def _counts() -> dict[str, int]:
    """Return the command's last registered counts."""
    run = CommandRun.objects.filter(command="purge_pdf_meteofrance_bulletins").latest(
        "pk"
    )
    counts: dict[str, int] = run.counts
    return counts


def test_runs_with_no_arguments_and_deletes_nothing() -> None:
    """The bare run reports the pairing and keeps every row."""
    store(xml_caaml())
    store(pdf_caaml())

    out = _run()

    assert "READ-ONLY" in out
    assert "1 paired, 0 with no XML sibling" in out
    assert "Would enqueue 1 purge(s)" in out
    assert SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()
    assert _counts()["paired"] == 1
    assert _counts()["enqueued"] == 1


def test_commit_deletes_the_paired_row() -> None:
    """With --commit the paired PDF bulletin goes; the XML stays."""
    xml = store(xml_caaml())
    store(pdf_caaml())

    out = _run("--commit")

    assert "Enqueued 1 purge(s)" in out
    assert not SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()
    assert not Bulletin.objects.filter(bulletin_id=PDF_ID).exists()
    assert Bulletin.objects.filter(bulletin_id=xml.bulletin_id).exists()


def test_an_unpaired_row_is_counted_and_kept() -> None:
    """A PDF row with no sibling is reported, never enqueued."""
    store(pdf_caaml())

    out = _run("--commit")

    assert "1 PDF row(s) have no XML sibling" in out
    assert SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()
    assert _counts()["unpaired"] == 1
    assert _counts()["enqueued"] == 0


def test_a_sibling_with_an_outdated_render_model_is_unpaired() -> None:
    """The walk counts a row whose XML sibling the ratings skip as unpaired."""
    xml = store(xml_caaml())
    store(pdf_caaml())
    Bulletin.objects.filter(bulletin_id=xml.bulletin_id).update(
        render_model_version=0
    )

    out = _run("--commit")

    assert "1 PDF row(s) have no XML sibling" in out
    assert SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()
    assert _counts()["unpaired"] == 1
    assert _counts()["enqueued"] == 0


def test_a_shared_bulletin_blocks_commit() -> None:
    """A share on a paired bulletin refuses --commit; the preview reports it."""
    store(xml_caaml())
    store(pdf_caaml())
    BulletinShareFactory.create(bulletin=Bulletin.objects.get(bulletin_id=PDF_ID))

    assert "1 paired and shared" in _run()
    with pytest.raises(CommandError, match="--allow-orphaned-shares"):
        _run("--commit")
    assert SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()


def test_allow_orphaned_shares_deletes_a_shared_bulletin() -> None:
    """With the flag the shared bulletin goes and the share loses its link."""
    store(xml_caaml())
    store(pdf_caaml())
    share = BulletinShareFactory.create(
        bulletin=Bulletin.objects.get(bulletin_id=PDF_ID)
    )

    _run("--commit", "--allow-orphaned-shares")

    share.refresh_from_db()
    assert share.bulletin is None
    assert not SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()


def test_a_failed_task_fails_the_command(monkeypatch: pytest.MonkeyPatch) -> None:
    """A purge that raises inline is a non-zero exit."""
    store(xml_caaml())
    store(pdf_caaml())

    def _boom(*args: object, **kwargs: object) -> None:
        """Fail the recompute."""
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "apps.bulletins.services.meteofrance_xml_reload.recompute_region_day", _boom
    )
    with pytest.raises(CommandError, match="1 purge task"):
        _run("--commit")
    # The delete rolled back with the recompute.
    assert SourceBulletin.objects.filter(bulletin_id=PDF_ID).exists()
