"""
tests/bulletins/services/test_meteofrance_xml_reload.py — The XML reload's two tasks.

SNOW-1539: ``load_meteofrance_day_task`` reloads one day from the BRA XML
archive through ``run_meteofrance_pipeline``, failing on a failed run or a
failed record — both with the pipeline stubbed and, in
``TestLoadDayFromTheArchive``, against the real archive fixtures of 12
November 2026 with only the archive's listing and file fetches stubbed;
``purge_pdf_bulletin_task`` deletes one PDF-scraped French
bulletin once its XML sibling is held, and recomputes the day ratings it
governed.

The bulletins are stored through the real path (``apply_bulletin``), from
the Météo-France sentinel A (Belledonne, FR-08, 18 May 2026): the sentinel
is the XML row, and a copy carrying ``customData.MF.source_file`` and its
own id is the PDF row.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import requests
from django.core.management import call_command

from apps.bulletins.models import Bulletin, BulletinShare, PipelineRun, RegionDayRating
from apps.bulletins.services import meteofrance_xml_reload as reload
from apps.bulletins.services.apply import apply_bulletin
from apps.core.command_tasks import backing_off, clear_back_off
from apps.ingest.public import NormalisedBulletin, SourceBulletin, SourceDayRating
from apps.regions.models import MicroRegion
from tests.factories import BulletinShareFactory, PipelineRunFactory

SENTINEL = (
    Path(__file__).resolve().parents[2]
    / "sentinels"
    / "meteofrance"
    / "A-single-level"
    / "source.json"
)
DAY = dt.date(2026, 5, 18)
PDF_ID = "FR-08-2026-05-18-pdf"


@pytest.fixture(autouse=True)
def _breaker() -> Any:
    """Close the archive breaker around each test."""
    clear_back_off(reload.METEOFRANCE_ARCHIVE)
    yield
    clear_back_off(reload.METEOFRANCE_ARCHIVE)


@pytest.fixture()
def fr_regions(db: object) -> None:
    """Load the French micro-regions the bulletins resolve to."""
    call_command("loaddata", "eaws_FR", verbosity=0)


def xml_caaml() -> dict[str, Any]:
    """Return the sentinel's CAAML, as the XML walk stores it."""
    data: dict[str, Any] = json.loads(SENTINEL.read_text(encoding="utf-8"))
    caaml: dict[str, Any] = data.get("properties", data)
    return caaml


def pdf_caaml(*, minutes_later: int = 5) -> dict[str, Any]:
    """Return a PDF-scraped twin of the sentinel.

    Args:
        minutes_later: How long after the XML's its publication time is.

    """
    caaml = copy.deepcopy(xml_caaml())
    published = dt.datetime.fromisoformat(
        caaml["publicationTime"].replace("Z", "+00:00")
    ) + dt.timedelta(minutes=minutes_later)
    caaml["publicationTime"] = published.isoformat()
    caaml["bulletinID"] = PDF_ID
    caaml.setdefault("customData", {}).setdefault("MF", {})["source_file"] = (
        "BRA.BELLEDONNE.2026-05-17.pdf"
    )
    return caaml


def store(caaml: dict[str, Any]) -> SourceBulletin:
    """Store and apply one bulletin, as the pipeline does.

    Args:
        caaml: The bulletin.

    Returns:
        Ingest's row for it.

    """
    run = PipelineRunFactory.create()
    record = NormalisedBulletin(caaml["bulletinID"], "METEOFRANCE", caaml, lambda: "")
    apply_bulletin(record, run)
    return SourceBulletin.objects.get(bulletin_id=caaml["bulletinID"])


@pytest.mark.usefixtures("fr_regions")
class TestPurge:
    """``purge_one_pdf_bulletin`` deletes a paired PDF row and re-rates its day."""

    def test_deletes_the_pdf_row_and_keeps_the_xml(self) -> None:
        """Both of the PDF bulletin's rows go; the XML's stay."""
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())

        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.PURGED

        assert not SourceBulletin.objects.filter(pk=pdf.pk).exists()
        assert not Bulletin.objects.filter(bulletin_id=PDF_ID).exists()
        assert SourceBulletin.objects.filter(pk=xml.pk).exists()
        assert Bulletin.objects.filter(bulletin_id=xml.bulletin_id).exists()

    def test_recomputes_both_day_ratings_onto_the_xml(self) -> None:
        """The instance and service ratings now come from the XML bulletin."""
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())
        region = MicroRegion.objects.get(region_id="FR-08")
        # The PDF row is published later, so it governs the day until purged.
        assert RegionDayRating.objects.get(
            region=region, date=DAY
        ).source_bulletin == Bulletin.objects.get(bulletin_id=PDF_ID)

        reload.purge_one_pdf_bulletin(pdf.pk)

        rating = RegionDayRating.objects.get(region=region, date=DAY)
        assert rating.source_bulletin == Bulletin.objects.get(
            bulletin_id=xml.bulletin_id
        )
        source = SourceDayRating.objects.get(region_code="FR-08", date=DAY)
        assert source.bulletin_id == xml.bulletin_id

    def test_keeps_a_row_whose_sibling_is_too_far_apart(self) -> None:
        """A sibling published more than 15 minutes away is not a pair."""
        store(xml_caaml())
        pdf = store(pdf_caaml(minutes_later=16))

        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()

    def test_keeps_a_row_whose_sibling_is_not_applied(self) -> None:
        """A sibling held in ingest but missing from Bulletin does not count."""
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())
        Bulletin.objects.filter(bulletin_id=xml.bulletin_id).delete()

        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED

    @pytest.mark.parametrize("version", [0, reload.RENDER_MODEL_VERSION - 1])
    def test_keeps_a_row_whose_sibling_bulletin_has_an_outdated_model(
        self, version: int
    ) -> None:
        """A sibling Bulletin the day ratings would not rate from does not count.

        Version 0 is a failed render-model build; one below the current
        version is outdated. Either way recompute_region_day skips it.
        """
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())
        Bulletin.objects.filter(bulletin_id=xml.bulletin_id).update(
            render_model_version=version
        )

        assert reload.xml_sibling(pdf) is None
        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()
        assert Bulletin.objects.filter(bulletin_id=PDF_ID).exists()

    def test_keeps_a_row_whose_sibling_source_has_an_outdated_model(self) -> None:
        """A sibling SourceBulletin the service rating skips does not count."""
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())
        SourceBulletin.objects.filter(pk=xml.pk).update(render_model_version=0)

        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()

    def test_keeps_a_row_whose_sibling_model_goes_stale_before_it_is_locked(
        self,
    ) -> None:
        """The locked re-check applies the render-model predicate too."""
        xml = store(xml_caaml())
        pdf = store(pdf_caaml())
        Bulletin.objects.filter(bulletin_id=xml.bulletin_id).update(
            render_model_version=0
        )

        with patch.object(reload, "xml_sibling", return_value=xml.bulletin_id):
            assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()
        assert Bulletin.objects.filter(bulletin_id=PDF_ID).exists()

    def test_keeps_a_row_whose_sibling_goes_before_it_is_locked(self) -> None:
        """A sibling deleted between the pairing check and its lock unpairs the row."""
        store(xml_caaml())
        pdf = store(pdf_caaml())

        with patch.object(reload, "xml_sibling", return_value="FR-08-gone"):
            assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.UNPAIRED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()
        assert Bulletin.objects.filter(bulletin_id=PDF_ID).exists()

    def test_keeps_a_shared_bulletin(self) -> None:
        """A share link holds the bulletin unless orphaning is allowed."""
        store(xml_caaml())
        pdf = store(pdf_caaml())
        BulletinShareFactory.create(bulletin=Bulletin.objects.get(bulletin_id=PDF_ID))

        assert reload.purge_one_pdf_bulletin(pdf.pk) == reload.SHARED
        assert SourceBulletin.objects.filter(pk=pdf.pk).exists()

    def test_orphans_a_share_when_allowed(self) -> None:
        """With the flag the bulletin goes and the share keeps its row."""
        store(xml_caaml())
        pdf = store(pdf_caaml())
        share = BulletinShareFactory.create(
            bulletin=Bulletin.objects.get(bulletin_id=PDF_ID)
        )

        outcome = reload.purge_one_pdf_bulletin(pdf.pk, allow_orphaned_shares=True)

        assert outcome == reload.PURGED
        assert BulletinShare.objects.get(pk=share.pk).bulletin is None

    def test_skips_a_row_that_is_not_a_candidate(self) -> None:
        """A gone row, or one from the XML, is left alone."""
        xml = store(xml_caaml())

        assert reload.purge_one_pdf_bulletin(xml.pk) is None
        assert reload.purge_one_pdf_bulletin(999_999) is None
        assert SourceBulletin.objects.filter(pk=xml.pk).exists()

    def test_the_task_returns_the_outcome(self) -> None:
        """The task wrapper runs the body inline under ImmediateBackend."""
        store(xml_caaml())
        pdf = store(pdf_caaml())

        result = reload.purge_pdf_bulletin_task.enqueue(pdf.pk, False)

        assert result.return_value == reload.PURGED


@pytest.mark.django_db
class TestXmlSibling:
    """The pairing rule's edges that need no stored bulletin."""

    def test_no_publication_time_has_no_sibling(self) -> None:
        """A row whose publication time cannot be read pairs with nothing."""
        row = SourceBulletin(
            bulletin_id="x", caaml={}, target_date=DAY, region_codes=["FR-08"]
        )
        assert reload.xml_sibling(row) is None

    def test_unparseable_publication_time_reads_as_none(self) -> None:
        """A malformed or offset-less time is read as None or UTC."""
        assert reload._published({"publicationTime": "not a time"}) is None
        naive = reload._published({"publicationTime": "2026-05-17T13:37:00"})
        assert naive == dt.datetime(2026, 5, 17, 13, 37, tzinfo=dt.UTC)


def _run(status: str, records_failed: int = 0) -> PipelineRun:
    """Return a finished run with ``status`` and ``records_failed``."""
    return PipelineRunFactory.create(status=status, records_failed=records_failed)


@pytest.mark.django_db
class TestLoadDay:
    """``load_meteofrance_day_task`` reloads one day and fails loudly."""

    def test_runs_the_pipeline_for_the_one_day(self) -> None:
        """The day is both ends of the window; the run's pk is returned."""
        run = _run(PipelineRun.Status.SUCCESS)
        with patch.object(
            reload, "run_meteofrance_pipeline", return_value=run
        ) as pipeline:
            result = reload.load_meteofrance_day_task.enqueue(DAY.isoformat())

        assert result.return_value == run.pk
        args, kwargs = pipeline.call_args
        assert args == (DAY, DAY)
        assert kwargs["triggered_by"] == reload.TRIGGERED_BY

    def test_a_failed_record_fails_the_task(self) -> None:
        """A partial run fails without opening the breaker."""
        run = _run(PipelineRun.Status.PARTIAL, records_failed=2)
        with (
            patch.object(reload, "run_meteofrance_pipeline", return_value=run),
            pytest.raises(reload.MeteoFranceReloadFailed) as caught,
        ):
            reload.load_meteofrance_day(DAY)

        assert caught.value.outage is False
        with patch.object(reload, "run_meteofrance_pipeline", return_value=run):
            result = reload.load_meteofrance_day_task.enqueue(DAY.isoformat())
        assert result.status == "FAILED"
        assert not backing_off(reload.METEOFRANCE_ARCHIVE)

    def test_a_failed_run_opens_the_breaker(self) -> None:
        """A run that failed outright backs every later task off."""
        run = _run(PipelineRun.Status.FAILED)
        with patch.object(reload, "run_meteofrance_pipeline", return_value=run):
            result = reload.load_meteofrance_day_task.enqueue(DAY.isoformat())

        assert result.status == "FAILED"
        assert backing_off(reload.METEOFRANCE_ARCHIVE)

    def test_an_open_breaker_leaves_the_day(self) -> None:
        """While backing off, the task returns without a run."""
        reload.back_off(reload.METEOFRANCE_ARCHIVE, 60)
        with patch.object(reload, "run_meteofrance_pipeline") as pipeline:
            result = reload.load_meteofrance_day_task.enqueue(DAY.isoformat())

        assert result.return_value is None
        pipeline.assert_not_called()


_ARCHIVE_DIR = (
    Path(__file__).resolve().parents[2] / "fixtures" / "meteofrance" / "archive"
)
_ISSUE_DAY = dt.date(2026, 11, 12)
_COVERED = dt.date(2026, 11, 13)
_PREFIX = "data/BULLETIN/BRA/2026/11/12/"
# The three real issues of 12 November 2026, all covering the 13th, and the
# PDFs the same listing names for them.
_ARCHIVE_XML = {
    f"{_PREFIX}xml/Vanoise_20261112160200.xml": "Vanoise_20261112160200.xml",
    f"{_PREFIX}xml/Vanoise_20261112192300.xml": "Vanoise_20261112192300.xml",
    f"{_PREFIX}xml/Aravis_20261112155500.xml": "Aravis_20261112155500.xml",
}
_ARCHIVE_PDF = [
    f"{_PREFIX}pdf/VANOISE_20261112150258.pdf",
    f"{_PREFIX}pdf/VANOISE_20261112182721.pdf",
    f"{_PREFIX}pdf/ARAVIS_20261112145539.pdf",
]
_ARCHIVE_IDS = {
    "FR-10-2026-11-13-20261112150200",
    "FR-10-2026-11-13-20261112182300",
    "FR-02-2026-11-13-20261112145500",
}


def _listing(day: dt.date, session: Any) -> list[str]:
    """Answer list_archive_day: 12 November holds the fixtures, any other day none."""
    return [*_ARCHIVE_XML, *_ARCHIVE_PDF] if day == _ISSUE_DAY else []


def _archive_file(key: str, session: Any) -> bytes:
    """Answer fetch_archive_file from the fixtures."""
    return (_ARCHIVE_DIR / _ARCHIVE_XML[key]).read_bytes()


@pytest.mark.usefixtures("fr_regions")
class TestLoadDayFromTheArchive:
    """The load task end to end, with only the archive's HTTP calls stubbed."""

    @pytest.fixture(autouse=True)
    def _archive(self, settings: Any) -> Any:
        """Point the PDF links at a test host; skip the task's pacing wait."""
        settings.METEOFRANCE_API_KEY = ""
        settings.METEOFRANCE_ARCHIVE_FILE_URL = "https://files.example/BRA"
        with patch.object(reload, "wait_for_slot"):
            yield

    def test_a_day_is_stored_from_the_archive_with_its_pdf_links(self) -> None:
        """Each XML issue is held and applied, linked to its PDF, under one run."""
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                side_effect=_listing,
            ),
            patch(
                "apps.ingest.sources.meteofrance.fetch_archive_file",
                side_effect=_archive_file,
            ),
        ):
            result = reload.load_meteofrance_day_task.enqueue(_COVERED.isoformat())

        assert result.status == "SUCCESSFUL"
        run = PipelineRun.objects.get(triggered_by=reload.TRIGGERED_BY)
        assert result.return_value == run.pk
        assert run.status == PipelineRun.Status.SUCCESS
        assert run.records_failed == 0
        assert run.records_created == len(_ARCHIVE_IDS)
        rows = SourceBulletin.objects.filter(target_date=_COVERED)
        assert set(rows.values_list("bulletin_id", flat=True)) == _ARCHIVE_IDS
        for row in rows:
            assert "source_file" not in row.caaml.get("customData", {}).get("MF", {})
        aravis = "FR-02-2026-11-13-20261112145500"
        url = "https://files.example/BRA/2026/11/12/pdf/ARAVIS_20261112145539.pdf"
        assert SourceBulletin.objects.get(bulletin_id=aravis).pdf_url == url
        assert Bulletin.objects.get(bulletin_id=aravis).pdf_url == url
        applied = Bulletin.objects.filter(target_date=_COVERED)
        assert set(applied.values_list("bulletin_id", flat=True)) == _ARCHIVE_IDS

    def test_a_failed_listing_fails_the_run_and_the_task(self) -> None:
        """An unanswered listing is a failed record on the day's run; the task fails.

        The walk counts each issue day's listing that fails and goes on, so
        the run finishes PARTIAL rather than FAILED, and nothing is stored.
        """
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                side_effect=requests.HTTPError("503"),
            ),
            patch("apps.ingest.sources.meteofrance.fetch_archive_file") as fetch,
        ):
            result = reload.load_meteofrance_day_task.enqueue(_COVERED.isoformat())

        assert result.status == "FAILED"
        run = PipelineRun.objects.get(triggered_by=reload.TRIGGERED_BY)
        assert run.status == PipelineRun.Status.PARTIAL
        # One for each issue day the covered day is read from.
        assert run.records_failed == 2
        fetch.assert_not_called()
        assert not SourceBulletin.objects.filter(target_date=_COVERED).exists()


def test_reload_days_walk_the_season_newest_first() -> None:
    """Every day of the window, last day first."""
    days = reload.reload_days()
    assert days[0] == reload.RELOAD_LAST_DAY
    assert days[-1] == reload.RELOAD_FIRST_DAY
    assert len(days) == (reload.RELOAD_LAST_DAY - reload.RELOAD_FIRST_DAY).days + 1
