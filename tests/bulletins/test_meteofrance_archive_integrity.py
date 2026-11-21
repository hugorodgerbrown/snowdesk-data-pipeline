# tests/bulletins/test_meteofrance_archive_integrity.py — Invariants for the
# committed Météo-France archive.
#
# apps/bulletins/local_mirrors/meteofrance_archive.ndjson is a generated
# artefact, about 7,000 bulletins translated from the BRA archive's XML on
# data.gouv.fr by scripts/fetch_meteofrance_archive.py (SNOW-1539), so it is
# not reviewed by its diff. These tests are the review: the properties a
# regenerated file must keep. They replaced the PDF-scrape checks (prose
# clipping, synthetic midnights, future-dated records), which the XML cannot
# fail.
#
# Regeneration: docs/runbooks/reload-meteofrance-from-xml.md
"""Invariants for the committed Météo-France archive NDJSON."""

from __future__ import annotations

import datetime
import json
from collections import Counter
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from django.conf import settings
from django.core.management import call_command

from apps.bulletins.models import Bulletin
from apps.bulletins.services.apply import apply_bulletin
from apps.bulletins.services.meteofrance_xml_reload import (
    RELOAD_FIRST_DAY,
    RELOAD_LAST_DAY,
)
from apps.ingest.public import BULLETIN_ID_RE, NormalisedBulletin
from tests.factories import PipelineRunFactory

ARCHIVE = (
    Path(__file__).resolve().parents[2]
    / "apps"
    / "bulletins"
    / "local_mirrors"
    / "meteofrance_archive.ndjson"
)

_PARIS = ZoneInfo("Europe/Paris")

# A bulletin covers the day it was published (a morning refresh) or the
# day after (every other issue).
MAX_COVER_LAG_DAYS = 1


def _instant(value: str) -> datetime.datetime:
    """Parse a CAAML timestamp, UTC when it carries no offset."""
    parsed = datetime.datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=datetime.UTC)


def covered_day(record: dict[str, Any]) -> datetime.date:
    """Return the Paris day a bulletin covers: its ``validTime.endTime``'s.

    The rule the archive walk keeps a bulletin by (``_covered_day`` in
    ``apps/ingest/runs.py``).
    """
    return _instant(record["validTime"]["endTime"]).astimezone(_PARIS).date()


@pytest.fixture(scope="module")
def records() -> list[dict[str, Any]]:
    """Return every archive line, parsed once per module."""
    # The archive is git-tracked, so absence is a real failure, not a reason
    # to skip: a skip would turn every assertion below into a silent no-op.
    assert ARCHIVE.exists(), f"Archive not present: {ARCHIVE}"
    with ARCHIVE.open(encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


class TestShape:
    """Each line is a bare CAAML bulletin, as the other two archives hold."""

    def test_lines_are_bare_caaml_not_envelopes(
        self, records: list[dict[str, Any]]
    ) -> None:
        """No GeoJSON Feature envelope, as the PDF scrape wrote."""
        wrapped = [r for r in records if "properties" in r or r.get("type")]
        assert not wrapped, f"{len(wrapped)} enveloped line(s)"

    def test_no_line_came_from_a_pdf(self, records: list[dict[str, Any]]) -> None:
        """Nothing carries ``customData.MF.source_file``.

        A line that did would load as a PDF-derived row, which
        ``purge_pdf_meteofrance_bulletins`` deletes.
        """
        scraped = [
            r["bulletinID"]
            for r in records
            if "source_file" in ((r.get("customData") or {}).get("MF") or {})
        ]
        assert not scraped, f"PDF-derived line(s): {scraped[:5]}"

    def test_lines_are_sorted_by_start_time(
        self, records: list[dict[str, Any]]
    ) -> None:
        """Ascending ``validTime.startTime``, so regeneration diffs read."""
        starts = [r["validTime"]["startTime"] for r in records]
        assert starts == sorted(starts)


class TestIdentity:
    """Every bulletin is individually identifiable, as the pipeline names it."""

    def test_every_id_is_publication_stamped(
        self, records: list[dict[str, Any]]
    ) -> None:
        """``FR-{NN}-{covered day}-{publication stamp}``, the live grammar."""
        bad = [
            r.get("bulletinID")
            for r in records
            if not BULLETIN_ID_RE.match(r.get("bulletinID") or "")
        ]
        assert not bad, f"{len(bad)} malformed id(s): {bad[:5]}"

    def test_ids_are_unique(self, records: list[dict[str, Any]]) -> None:
        """One line per bulletin."""
        counts = Counter(r["bulletinID"] for r in records)
        repeated = [bid for bid, n in counts.items() if n > 1]
        assert not repeated, f"repeated id(s): {repeated[:5]}"

    def test_the_id_names_the_region_and_covered_day(
        self, records: list[dict[str, Any]]
    ) -> None:
        """The id's region and day are the bulletin's own."""
        wrong = [
            r["bulletinID"]
            for r in records
            if not r["bulletinID"].startswith(
                f"{r['regions'][0]['regionID']}-{covered_day(r).isoformat()}-"
            )
        ]
        assert not wrong, f"{len(wrong)} id(s) disagree: {wrong[:5]}"


class TestCoverage:
    """The archive is the configured massifs over the reload window."""

    def test_every_bulletin_covers_a_day_in_the_window(
        self, records: list[dict[str, Any]]
    ) -> None:
        """Nothing outside the 2025/26 season the reload covers."""
        outside = [
            r["bulletinID"]
            for r in records
            if not RELOAD_FIRST_DAY <= covered_day(r) <= RELOAD_LAST_DAY
        ]
        assert not outside, f"{len(outside)} outside the window: {outside[:5]}"

    def test_every_massif_is_configured(self, records: list[dict[str, Any]]) -> None:
        """Only ``METEOFRANCE_MASSIF_IDS``, as the pipeline fetches."""
        massifs = {r["customData"]["MF"]["mfInternalId"] for r in records}
        assert massifs <= set(settings.METEOFRANCE_MASSIF_IDS)

    def test_every_day_of_the_window_is_held(
        self, records: list[dict[str, Any]]
    ) -> None:
        """No day of the season is missing outright."""
        held = {covered_day(r) for r in records}
        span = (RELOAD_LAST_DAY - RELOAD_FIRST_DAY).days + 1
        missing = [
            RELOAD_FIRST_DAY + datetime.timedelta(days=offset)
            for offset in range(span)
            if RELOAD_FIRST_DAY + datetime.timedelta(days=offset) not in held
        ]
        assert not missing, f"{len(missing)} day(s) missing: {missing[:5]}"

    def test_covered_day_follows_publication(
        self, records: list[dict[str, Any]]
    ) -> None:
        """A bulletin covers the Paris day it was published or the next."""
        implausible = []
        for record in records:
            published = _instant(record["publicationTime"]).astimezone(_PARIS).date()
            lag = (covered_day(record) - published).days
            if not 0 <= lag <= MAX_COVER_LAG_DAYS:
                implausible.append((record["bulletinID"], lag))
        assert not implausible, f"implausible lag(s): {implausible[:5]}"


def _first(records: list[dict[str, Any]], *, morning: bool) -> dict[str, Any]:
    """Return the first bulletin published on its covered day, or the day before.

    Args:
        records: The archive.
        morning: A morning refresh (published on the day it covers) when
            True; else an afternoon issue for the next day.

    """
    for record in records:
        published = _instant(record["publicationTime"]).astimezone(_PARIS).date()
        if (published == covered_day(record)) is morning:
            return record
    pytest.skip("the archive holds no such issue")


@pytest.mark.django_db
class TestTargetDateMatchesArchiveDate:
    """target_date, derived uniformly from valid_from, agrees with the archive.

    Since SNOW-560 every provider's ``target_date`` is
    ``target_day_for_valid_from(valid_from)``. For a Météo-France bulletin
    that must be the day the archive walk keeps it for, its
    ``validTime.endTime`` in Paris — the day its id names. Pinned for an
    afternoon issue, which starts the day before it covers, and for a
    morning refresh, which starts on it. Moved here from the retired PDF
    loader's tests (SNOW-1539).
    """

    @pytest.fixture(autouse=True)
    def _fr_regions(self, db: object) -> None:
        """Load the French micro-regions the bulletins resolve to."""
        call_command("loaddata", "eaws_FR", verbosity=0)

    @pytest.mark.parametrize("morning", [False, True], ids=["afternoon", "morning"])
    def test_target_date_is_the_covered_day(
        self, records: list[dict[str, Any]], morning: bool
    ) -> None:
        """The stored bulletin's target_date is its covered day."""
        record = _first(records, morning=morning)
        run = PipelineRunFactory.create()
        apply_bulletin(
            NormalisedBulletin(record["bulletinID"], "METEOFRANCE", record, lambda: ""),
            run,
        )

        bulletin = Bulletin.objects.get(bulletin_id=record["bulletinID"])
        assert bulletin.target_date == covered_day(record)
