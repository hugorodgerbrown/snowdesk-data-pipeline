"""
tests/ingest/test_runs.py — Tests for apps.ingest.runs, the provider walks.

The walks never touch a database, so these run without one: each provider's
HTTP source is patched and the yielded items are read directly. The app-side
pipelines that consume them are tested in tests/bulletins/services/
(SNOW-1249).
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests

from apps.ingest.normalise.fetcher_common import OUTCOME_FAILED, OUTCOME_SKIPPED
from apps.ingest.normalise.meteofrance.translator import (
    MeteoFranceDelegatedRegionError,
    MeteoFranceTranslationError,
)
from apps.ingest.runs import (
    OUTCOME_DELEGATED,
    OUTCOME_DUPLICATE,
    OUTCOME_SKIPPED_NEWER,
    OUTCOME_SKIPPED_OLDER,
    OUTCOME_SKIPPED_TENDENCY,
    PROVIDER_ALBINA,
    PROVIDER_METEOFRANCE,
    PROVIDER_SLF,
    FetchOutcome,
    FetchStats,
    NormalisedBulletin,
    SlfConflictingBulletinIdError,
    fetch_bulletins,
    paris_today,
)

DAY = date(2026, 1, 15)


def _raw(bulletin_id: str, published: str) -> dict[str, Any]:
    """A minimal raw CAAML bulletin."""
    return {
        "bulletinID": bulletin_id,
        "publicationTime": published,
        "validTime": {"startTime": published, "endTime": published},
        "lang": "en",
    }


class TestNormalisedBulletin:
    """The record a walk yields."""

    def test_the_pdf_url_is_resolved_only_when_asked(self) -> None:
        """A bulletin never written never pays for its PDF lookup."""
        resolve = MagicMock(return_value="https://example/x.pdf")
        record = NormalisedBulletin("b1", PROVIDER_SLF, {}, resolve)
        resolve.assert_not_called()
        assert record.pdf_url() == "https://example/x.pdf"
        assert str(record) == "SLF b1"


class TestDispatch:
    """fetch_bulletins picks the provider's walk."""

    def test_an_unknown_provider_is_refused(self) -> None:
        """Only the three providers have a walk."""
        with pytest.raises(ValueError, match="Unknown provider"):
            fetch_bulletins("NOPE", DAY, DAY)


class TestSlfWalk:
    """iter_slf, through fetch_bulletins."""

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_yields_the_window_and_counts_pages(self, page: MagicMock) -> None:
        """Newer is an outcome, in-window a record, past the slack stops the walk."""
        page.return_value = [
            _raw("new", "2026-01-16T08:00:00Z"),
            _raw("in", "2026-01-15T08:00:00Z"),
            _raw("old", "2026-01-12T08:00:00Z"),
        ]
        seen: list[str] = []
        stats = FetchStats()
        items = list(
            fetch_bulletins(
                PROVIDER_SLF,
                DAY,
                DAY,
                on_item=lambda raw: seen.append(raw["bulletinID"]),
                stats=stats,
            )
        )
        assert items[0] == FetchOutcome(OUTCOME_SKIPPED_NEWER)
        assert isinstance(items[1], NormalisedBulletin)
        assert items[1].bulletin_id == "in"
        assert len(items) == 2
        assert seen == ["new", "in", "old"]
        assert stats.requests == 1

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_a_tendency_bulletin_is_held_back(
        self, page: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A next-day tendency bulletin is an outcome, not a record (SNOW-1436).

        ``on_item`` still sees it, so ``--stash`` archives it, and the skip is
        logged at INFO with its id and region.
        """
        day = _raw("day", "2026-01-15T16:00:00Z")
        tendency = _raw("tendency", "2026-01-15T16:00:00Z")
        tendency["validTime"]["startTime"] = "2026-01-16T16:00:00Z"
        tendency["regions"] = [{"regionID": "CH-1122", "name": "Gruyère"}]
        page.side_effect = [[day, tendency], []]
        seen: list[str] = []

        with caplog.at_level("INFO", logger="apps.ingest.runs"):
            items = list(
                fetch_bulletins(
                    PROVIDER_SLF,
                    DAY,
                    DAY,
                    on_item=lambda raw: seen.append(raw["bulletinID"]),
                )
            )

        assert isinstance(items[0], NormalisedBulletin)
        assert items[0].bulletin_id == "day"
        assert items[1] == FetchOutcome(OUTCOME_SKIPPED_TENDENCY)
        assert seen == ["day", "tendency"]
        assert "Skipping SLF tendency bulletin tendency for CH-1122" in caplog.text

    @patch("apps.ingest.sources.slf.FIRST_PAGE_SIZE", 2)
    @patch("apps.ingest.sources.slf.PAGE_SIZE", 2)
    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_an_identical_repeat_across_pages_is_a_duplicate(
        self, page: MagicMock
    ) -> None:
        """Paging overlap repeats a bulletin; the walk yields it once (SNOW-998).

        SLF publishing mid-walk shifts every offset by the new issue's
        size, so the next page starts with what the last one ended on.
        """
        first = _raw("a", "2026-01-15T09:00:00Z")
        second = _raw("b", "2026-01-15T08:00:00Z")
        page.side_effect = [[first, second], [dict(second)], []]

        items = list(fetch_bulletins(PROVIDER_SLF, DAY, DAY))

        assert [type(item).__name__ for item in items] == [
            "NormalisedBulletin",
            "NormalisedBulletin",
            "FetchOutcome",
        ]
        assert items[2] == FetchOutcome(OUTCOME_DUPLICATE)

    @patch("apps.ingest.sources.slf.PAGE_SIZE", 8)
    @patch("apps.ingest.sources.slf.FIRST_PAGE_SIZE", 2)
    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_pages_start_small_and_double_up_to_the_cap(self, page: MagicMock) -> None:
        """``limit`` counts issues: 2, then 4, then 8, then 8 (SNOW-1567)."""
        in_window = _raw("in", "2026-01-15T08:00:00Z")
        page.side_effect = [
            [in_window] * 2,
            [in_window] * 4,
            [in_window] * 8,
            [in_window] * 8,
            [],
        ]

        list(fetch_bulletins(PROVIDER_SLF, DAY, DAY))

        calls = [(c.args[1], c.args[2]) for c in page.call_args_list]
        assert calls == [(2, 0), (4, 2), (8, 6), (8, 14), (8, 22)]

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_an_older_issue_within_the_slack_does_not_end_the_walk(
        self, page: MagicMock
    ) -> None:
        """SLF can list an issue a day and a half out of order (SNOW-1567).

        The 26 Nov list read 23 Nov 07:00 ahead of 24 Nov 16:00; the
        in-window bulletin after the older one is still yielded.
        """
        page.side_effect = [
            [
                _raw("older", "2026-01-14T07:00:00Z"),
                _raw("in", "2026-01-15T16:00:00Z"),
            ],
            [],
        ]

        items = list(fetch_bulletins(PROVIDER_SLF, DAY, DAY))

        assert items[0] == FetchOutcome(OUTCOME_SKIPPED_OLDER)
        assert isinstance(items[1], NormalisedBulletin)
        assert items[1].bulletin_id == "in"

    @patch("apps.ingest.sources.slf.FIRST_PAGE_SIZE", 1)
    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_the_slack_holds_across_a_page_boundary(self, page: MagicMock) -> None:
        """An older issue ending one page does not stop the next being read."""
        page.side_effect = [
            [_raw("older", "2026-01-14T07:00:00Z")],
            [_raw("in", "2026-01-15T16:00:00Z")],
        ]

        items = list(fetch_bulletins(PROVIDER_SLF, DAY, DAY))

        assert items[0] == FetchOutcome(OUTCOME_SKIPPED_OLDER)
        assert isinstance(items[1], NormalisedBulletin)
        assert page.call_count == 2

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_an_issue_past_the_slack_ends_the_walk_without_another_request(
        self, page: MagicMock
    ) -> None:
        """More than two days before the start, the walk stops at once."""
        page.side_effect = [
            [
                _raw("in", "2026-01-15T08:00:00Z"),
                _raw("gone", "2026-01-12T16:00:00Z"),
                _raw("never", "2026-01-15T09:00:00Z"),
            ],
        ]
        stats = FetchStats()

        items = list(fetch_bulletins(PROVIDER_SLF, DAY, DAY, stats=stats))

        assert [getattr(item, "bulletin_id", None) for item in items] == ["in"]
        assert stats.requests == 1

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_a_conflicting_repeat_raises(self, page: MagicMock) -> None:
        """One id with two region sets means the id names nothing; stop."""
        zermatt = _raw("shared", "2026-01-15T08:00:00Z")
        zermatt["regions"] = [{"regionID": "CH-4222", "name": "Zermatt"}]
        saas = dict(zermatt, regions=[{"regionID": "CH-4223", "name": "Saas Fee"}])
        page.return_value = [zermatt, saas]

        walk = fetch_bulletins(PROVIDER_SLF, DAY, DAY)
        assert isinstance(next(walk), NormalisedBulletin)
        with pytest.raises(SlfConflictingBulletinIdError, match="shared"):
            next(walk)

    @patch("apps.ingest.sources.slf.fetch_bulletin_page")
    def test_key_order_is_not_a_conflict(self, page: MagicMock) -> None:
        """The fingerprint is of canonical JSON, so reordered keys still match."""
        original = _raw("a", "2026-01-15T08:00:00Z")
        reordered = dict(reversed(list(original.items())))
        page.return_value = [original, reordered]

        items = list(fetch_bulletins(PROVIDER_SLF, DAY, DAY))

        assert items[1] == FetchOutcome(OUTCOME_DUPLICATE)


class TestAlbinaWalk:
    """iter_albina, through fetch_bulletins."""

    @patch("apps.ingest.sources.albina.fetch_albina_for_date")
    def test_a_failed_slot_and_a_repeat_are_outcomes(self, fetch: MagicMock) -> None:
        """A slot's HTTP error fails the slot; a repeat is a duplicate."""
        bulletin = _raw("a1", "2026-01-15T16:00:00Z")
        fetch.side_effect = [
            requests.HTTPError("500"),
            [bulletin],
            [bulletin, {"bulletinID": ""}],
            [],
            [],
            [],
        ]
        stats = FetchStats()
        items = list(
            fetch_bulletins(
                PROVIDER_ALBINA,
                DAY,
                DAY,
                regions=("AT-05", "AT-07", "IT-32-TN"),
                stats=stats,
            )
        )
        assert items[0] == FetchOutcome(OUTCOME_FAILED)
        assert isinstance(items[1], NormalisedBulletin)
        assert "region=AT-07" in items[1].pdf_url()
        assert items[2:] == [
            FetchOutcome(OUTCOME_DUPLICATE),
            FetchOutcome(OUTCOME_SKIPPED),
        ]
        assert stats.requests == 6

    @patch("apps.ingest.sources.albina.fetch_albina_for_date")
    def test_the_next_days_file_is_visited(self, fetch: MagicMock) -> None:
        """Tonight's bulletin for tomorrow, filed under tomorrow, is kept.

        The EAWS feed files a bulletin under the date it is valid for, so
        the walk reads the file for the day after its window; a bulletin
        that file holds but which was issued after the window is skipped.
        """
        tonight = _raw("tonight", "2026-01-15T16:00:00Z")
        later = _raw("later", "2026-01-16T16:00:00Z")
        fetch.side_effect = [[], [tonight, later]]

        items = list(fetch_bulletins(PROVIDER_ALBINA, DAY, DAY, regions=("AT-05",)))

        assert [call.args[0] for call in fetch.call_args_list] == [
            DAY,
            DAY + timedelta(days=1),
        ]
        assert isinstance(items[0], NormalisedBulletin)
        assert items[0].bulletin_id == "tonight"
        assert items[0].pdf_url() == ""
        assert items[1] == FetchOutcome(OUTCOME_SKIPPED)


    @patch("apps.ingest.sources.albina.fetch_albina_for_date")
    def test_a_joint_bulletin_is_yielded_from_tyrol_and_repeated_in_carinthia(
        self, fetch: MagicMock
    ) -> None:
        """A joint EUREGIO bulletin is kept once, from the AT-07 slot.

        The EAWS feed publishes a bulletin covering Tyrol and Carinthia in
        both region files. ``ALBINA_REGIONS`` lists AT-07 before AT-02, so
        the Tyrol copy is yielded and the Carinthia copy is a duplicate.
        """
        joint = _raw("joint", "2026-01-15T16:00:00Z")
        joint["regions"] = [
            {"regionID": "AT-07-01", "name": "Allgäu Alps"},
            {"regionID": "AT-02-01", "name": "Lienz Dolomites"},
        ]
        files = {("AT-07", DAY): [joint], ("AT-02", DAY): [dict(joint)]}

        def _file(day: date, region: str, base_url: str | None = None) -> list[Any]:
            """Return the region's file for ``day``; every other slot is empty."""
            return files.get((region, day), [])

        fetch.side_effect = _file
        stats = FetchStats()

        items = list(fetch_bulletins(PROVIDER_ALBINA, DAY, DAY, stats=stats))

        assert len(items) == 2
        assert isinstance(items[0], NormalisedBulletin)
        assert items[0].bulletin_id == "joint"
        assert "region=AT-07" in items[0].pdf_url()
        assert items[1] == FetchOutcome(OUTCOME_DUPLICATE)
        slots = [(call.args[1], call.args[0]) for call in fetch.call_args_list]
        assert slots.index(("AT-07", DAY)) < slots.index(("AT-02", DAY))


class TestMeteofranceWalk:
    """iter_meteofrance's live walk, through fetch_bulletins, for today."""

    @pytest.fixture(autouse=True)
    def _api_key(self, settings: Any) -> None:
        """A live walk needs a key; it is checked once, up front (SNOW-1380)."""
        settings.METEOFRANCE_API_KEY = "test-key"

    @patch("apps.ingest.runs.parse_dpbra_xml")
    @patch("apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin")
    def test_every_way_a_massif_can_end(
        self, fetch: MagicMock, parse: MagicMock
    ) -> None:
        """Failed fetch, mirror miss, delegated, untranslatable, and a bulletin."""
        fetch.side_effect = [requests.HTTPError("500"), None, b"x", b"x", b"x"]
        parse.side_effect = [
            MeteoFranceDelegatedRegionError("Andorre"),
            MeteoFranceTranslationError("bad"),
            _raw("FR-01", "2026-01-15T16:00:00Z"),
        ]
        items = list(
            fetch_bulletins(
                "METEOFRANCE",
                paris_today(),
                paris_today(),
                massif_ids=(1, 2, 3, 4, 5),
                base_url="https://mf.example",
            )
        )
        assert items[:4] == [
            FetchOutcome(OUTCOME_FAILED),
            FetchOutcome(OUTCOME_SKIPPED),
            FetchOutcome(OUTCOME_DELEGATED),
            FetchOutcome(OUTCOME_FAILED),
        ]
        record = items[4]
        assert isinstance(record, NormalisedBulletin)
        assert record.bulletin_id == "FR-01"
        # No customData.MF.massif, so no archive lookup and no URL.
        assert record.pdf_url() == ""

    @pytest.mark.parametrize(
        "body",
        [
            # The API's answer for a massif with no bulletin (2026-11-20).
            b'{"detail":"no matching blob"}',
            # The gateway's answer for the retired /massif/{id}/BRA path.
            b'{"code":"404","type":"Status report","message":"Runtime Error",'
            b'"description":"No matching resource found for given API Request"}',
        ],
    )
    def test_a_404_fails_its_massif(self, body: bytes) -> None:
        """Every 404 from the API is a failure, not a skip (SNOW-1534).

        The old endpoint 404'd for every massif and each run passed as a
        success; a failed massif fails the run and reaches Sentry. Out of
        season the Météo-France ingest is switched off, not tolerated.
        """
        response = requests.Response()
        response.status_code = 404
        response._content = body
        response.url = "https://mf.example/massif/BRA?id-massif=1&format=xml"
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            build.return_value.get.return_value = response
            items = list(
                fetch_bulletins(
                    "METEOFRANCE",
                    paris_today(),
                    paris_today(),
                    massif_ids=(1,),
                    base_url="https://mf.example",
                )
            )
        assert items == [FetchOutcome(OUTCOME_FAILED)]

    @patch("apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin")
    def test_one_dpbra_session_serves_every_massif(self, fetch: MagicMock) -> None:
        """The walk builds one keyed session and hands it to every massif (SNOW-1380)."""
        fetch.return_value = None
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            list(
                fetch_bulletins(
                    "METEOFRANCE",
                    paris_today(),
                    paris_today(),
                    massif_ids=(1, 2, 3),
                    base_url="https://mf.example",
                )
            )
        build.assert_called_once_with("test-key")
        sessions = {call.kwargs["session"] for call in fetch.call_args_list}
        assert sessions == {build.return_value}
        assert fetch.call_count == 3

    @pytest.mark.parametrize(
        "error",
        [
            requests.ConnectionError("[Errno 111] Connection refused"),
            requests.Timeout("read timed out"),
        ],
    )
    @patch("apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin")
    def test_a_failed_request_fails_only_its_massif(
        self, fetch: MagicMock, error: requests.RequestException
    ) -> None:
        """A refused or timed-out massif is a failure; the next is still fetched."""
        fetch.side_effect = [None, error, None]
        items = list(
            fetch_bulletins(
                "METEOFRANCE",
                paris_today(),
                paris_today(),
                massif_ids=(1, 2, 3),
                base_url="https://mf.example",
            )
        )
        assert items == [
            FetchOutcome(OUTCOME_SKIPPED),
            FetchOutcome(OUTCOME_FAILED),
            FetchOutcome(OUTCOME_SKIPPED),
        ]
        assert [call.args[0] for call in fetch.call_args_list] == [1, 2, 3]

    @patch("apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin")
    def test_a_missing_key_fails_the_walk_once(
        self, fetch: MagicMock, settings: Any
    ) -> None:
        """A live URL with no key raises before any request is made."""
        settings.METEOFRANCE_API_KEY = ""
        walk = fetch_bulletins(
            "METEOFRANCE",
            paris_today(),
            paris_today(),
            massif_ids=(1, 2),
            base_url="https://mf.example",
        )
        with pytest.raises(RuntimeError, match="METEOFRANCE_API_KEY"):
            list(walk)
        fetch.assert_not_called()

    def test_a_mirror_walks_without_a_key_or_a_session(
        self, tmp_path: Path, settings: Any
    ) -> None:
        """A file:// mirror needs no key and builds no DPBRA session."""
        settings.METEOFRANCE_API_KEY = ""
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            items = list(
                fetch_bulletins(
                    "METEOFRANCE",
                    paris_today(),
                    paris_today(),
                    massif_ids=(1,),
                    base_url=f"file://{tmp_path}",
                )
            )
        assert items == [FetchOutcome(OUTCOME_SKIPPED)]
        build.assert_not_called()


_ARCHIVE_DIR = (
    Path(__file__).resolve().parent.parent / "fixtures" / "meteofrance" / "archive"
)
_PREFIX = "data/BULLETIN/BRA/2026/11/12/"
# The three real issues of 12 November 2026, all covering the 13th.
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
_COVERED = date(2026, 11, 13)
# The ids the live walk gives the same issues: massif, covered day and
# @DATEDIFFUSION in UTC (16:02 Paris is 15:02Z in November).
_VANOISE_AFTERNOON = "FR-10-2026-11-13-20261112150200"
_VANOISE_EVENING = "FR-10-2026-11-13-20261112182300"
_ARAVIS_AFTERNOON = "FR-02-2026-11-13-20261112145500"


def _archive_file(key: str, session: Any) -> bytes:
    """Answer fetch_archive_file from the fixtures."""
    return (_ARCHIVE_DIR / _ARCHIVE_XML[key]).read_bytes()


class TestMeteofranceArchiveWalk:
    """iter_meteofrance's archive walk, for days before today (SNOW-1538)."""

    @pytest.fixture(autouse=True)
    def _no_key(self, settings: Any) -> None:
        """A past window needs no key: the archive is open data."""
        settings.METEOFRANCE_API_KEY = ""
        settings.METEOFRANCE_ARCHIVE_FILE_URL = "https://files.example/BRA"

    @pytest.fixture()
    def listing(self) -> Any:
        """Stub the listing: 12 November holds the fixtures, any other day nothing."""
        with patch("apps.ingest.sources.meteofrance.list_archive_day") as stub:
            stub.side_effect = lambda day, session: (
                [*_ARCHIVE_XML, *_ARCHIVE_PDF] if day == date(2026, 11, 12) else []
            )
            yield stub

    @pytest.fixture()
    def files(self) -> Any:
        """Stub each file fetch with its fixture."""
        with patch(
            "apps.ingest.sources.meteofrance.fetch_archive_file",
            side_effect=_archive_file,
        ) as stub:
            yield stub

    def _walk(self, start: date, end: date, **kwargs: Any) -> list[Any]:
        """Run the Météo-France walk over a window."""
        kwargs.setdefault("massif_ids", (2, 10))
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as dpbra:
            items = list(fetch_bulletins("METEOFRANCE", start, end, **kwargs))
        dpbra.assert_not_called()
        return items

    def test_a_past_day_is_read_from_the_issue_day_before(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """The 13th is listed at the 12th and the 13th; each issue is a bulletin."""
        stats = FetchStats()
        seen: list[dict[str, Any]] = []
        items = self._walk(_COVERED, _COVERED, stats=stats, on_item=seen.append)
        assert [call.args[0] for call in listing.call_args_list] == [
            date(2026, 11, 12),
            date(2026, 11, 13),
        ]
        assert [item.bulletin_id for item in items] == [
            _VANOISE_AFTERNOON,
            _VANOISE_EVENING,
            _ARAVIS_AFTERNOON,
        ]
        assert all(item.provider == PROVIDER_METEOFRANCE for item in items)
        assert [raw["bulletinID"] for raw in seen] == [i.bulletin_id for i in items]
        # Two listings and three files; the PDFs are never fetched.
        assert files.call_count == 3
        assert stats.requests == 5

    def test_the_pdf_link_reuses_the_days_listing(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """Each issue's own PDF, with no listing beyond the walk's own two."""
        items = self._walk(_COVERED, _COVERED)
        assert [item.pdf_url() for item in items] == [
            "https://files.example/BRA/2026/11/12/pdf/VANOISE_20261112150258.pdf",
            "https://files.example/BRA/2026/11/12/pdf/VANOISE_20261112182721.pdf",
            "https://files.example/BRA/2026/11/12/pdf/ARAVIS_20261112145539.pdf",
        ]
        assert listing.call_count == 2

    def test_only_the_configured_massifs_are_kept(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """Aravis is fetched but dropped when only Vanoise is asked for."""
        items = self._walk(_COVERED, _COVERED, massif_ids=(10,))
        assert [item.bulletin_id for item in items] == [
            _VANOISE_AFTERNOON,
            _VANOISE_EVENING,
        ]

    def test_a_non_configured_massif_is_not_fetched(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """Aravis's name settles it: with only Vanoise asked for, no fetch."""
        self._walk(_COVERED, _COVERED, massif_ids=(10,))
        assert [call.args[0] for call in files.call_args_list] == [
            f"{_PREFIX}xml/Vanoise_20261112160200.xml",
            f"{_PREFIX}xml/Vanoise_20261112192300.xml",
        ]

    def test_an_issue_held_with_its_pdf_is_not_fetched(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """One question for the day; a held issue is skipped, not fetched."""
        held = MagicMock(return_value={_VANOISE_AFTERNOON})
        items = self._walk(_COVERED, _COVERED, held_with_pdf=held)
        held.assert_called_once_with(
            {_VANOISE_AFTERNOON, _VANOISE_EVENING, _ARAVIS_AFTERNOON}
        )
        assert items[0] == FetchOutcome(OUTCOME_SKIPPED)
        assert [getattr(i, "bulletin_id", None) for i in items[1:]] == [
            _VANOISE_EVENING,
            _ARAVIS_AFTERNOON,
        ]
        assert files.call_count == 2

    def test_an_unknown_slug_is_fetched(self, files: MagicMock) -> None:
        """A name whose massif slug is not catalogued is fetched, never guessed."""
        unknown = f"{_PREFIX}xml/Nowhere Massif_20261112160300.xml"
        held = MagicMock(return_value=set())
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                return_value=[unknown],
            ),
            patch(
                "apps.ingest.sources.meteofrance.fetch_archive_file",
                side_effect=requests.HTTPError("404"),
            ) as fetch,
        ):
            items = self._walk(_COVERED, _COVERED, held_with_pdf=held)
        assert fetch.call_args.args[0] == unknown
        assert items == [FetchOutcome(OUTCOME_FAILED)]
        held.assert_not_called()

    @pytest.mark.parametrize(
        ("name", "candidate"),
        [
            # Pyrenees and Corsica: outside SLUG_TO_CODE, inside the catalogue.
            ("Aspe Ossau", "FR-65-2026-11-13-20261112150300"),
            ("Cinto Rotondo", "FR-40-2026-11-13-20261112150300"),
        ],
    )
    def test_a_pyrenean_or_corsican_issue_held_is_not_fetched(
        self, name: str, candidate: str
    ) -> None:
        """Every catalogued massif resolves, so a held one is skipped."""
        key = f"{_PREFIX}xml/{name}_20261112160300.xml"
        held = MagicMock(return_value={candidate})
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                return_value=[key],
            ),
            patch("apps.ingest.sources.meteofrance.fetch_archive_file") as fetch,
        ):
            items = self._walk(
                _COVERED, _COVERED, massif_ids=(40, 65), held_with_pdf=held
            )
        held.assert_called_once_with({candidate})
        assert items == [FetchOutcome(OUTCOME_SKIPPED)]
        fetch.assert_not_called()

    def test_a_bulletin_covering_another_day_is_dropped(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """Issues listed for the day before that cover a different day are not kept."""
        with patch("apps.ingest.runs._covered_day", return_value=date(2026, 11, 14)):
            assert self._walk(_COVERED, _COVERED) == []

    def test_each_day_of_the_window_is_listed(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """A three-day window lists four issue days, each once."""
        items = self._walk(date(2026, 11, 13), date(2026, 11, 15))
        assert [call.args[0] for call in listing.call_args_list] == [
            date(2026, 11, 12),
            date(2026, 11, 13),
            date(2026, 11, 14),
            date(2026, 11, 15),
        ]
        assert len(items) == 3

    def test_a_failed_listing_fails_its_day_only(self, files: MagicMock) -> None:
        """One failure for the issue day; the rest of the window is still walked."""

        def answer(day: date, session: Any) -> list[str]:
            if day == date(2026, 11, 11):
                raise requests.HTTPError("503")
            return [*_ARCHIVE_XML] if day == date(2026, 11, 12) else []

        with patch(
            "apps.ingest.sources.meteofrance.list_archive_day", side_effect=answer
        ):
            items = self._walk(date(2026, 11, 12), date(2026, 11, 13))
        assert items[0] == FetchOutcome(OUTCOME_FAILED)
        assert len(items) == 4

    def test_an_unreadable_listing_fails_its_day(self, files: MagicMock) -> None:
        """A body that is not a listing is a failure, not an empty day."""
        from apps.ingest.sources.meteofrance import ArchiveListingError

        with patch(
            "apps.ingest.sources.meteofrance.list_archive_day",
            side_effect=ArchiveListingError("not a listing"),
        ):
            # One failure per issue day, each reported once.
            assert self._walk(_COVERED, _COVERED) == [FetchOutcome(OUTCOME_FAILED)] * 2

    @patch("apps.ingest.runs.parse_dpbra_xml")
    def test_every_way_a_file_can_end(
        self, parse: MagicMock, listing: MagicMock
    ) -> None:
        """A failed fetch, a delegated massif and a bad translation, then the rest."""
        with patch(
            "apps.ingest.sources.meteofrance.fetch_archive_file",
            side_effect=[requests.HTTPError("404"), b"x", b"x"],
        ):
            parse.side_effect = [
                MeteoFranceDelegatedRegionError("Andorre"),
                MeteoFranceTranslationError("bad"),
            ]
            items = self._walk(_COVERED, _COVERED)
        assert items == [
            FetchOutcome(OUTCOME_FAILED),
            FetchOutcome(OUTCOME_DELEGATED),
            FetchOutcome(OUTCOME_FAILED),
        ]

    def test_a_window_reaching_today_walks_the_live_api_after(
        self, listing: MagicMock, files: MagicMock, settings: Any
    ) -> None:
        """Past days from the archive, then today's issue from DPBRA."""
        settings.METEOFRANCE_API_KEY = "test-key"
        with (
            patch("apps.ingest.runs.paris_today", return_value=date(2026, 11, 14)),
            patch(
                "apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin",
                return_value=None,
            ) as live,
            patch("apps.ingest.sources.meteofrance.dpbra_session"),
        ):
            items = list(
                fetch_bulletins(
                    "METEOFRANCE",
                    _COVERED,
                    date(2026, 11, 14),
                    massif_ids=(2, 10),
                    base_url="https://mf.example",
                )
            )
        assert [call.args[0] for call in listing.call_args_list] == [
            date(2026, 11, 12),
            date(2026, 11, 13),
        ]
        assert [getattr(i, "bulletin_id", None) for i in items[:3]] == [
            _VANOISE_AFTERNOON,
            _VANOISE_EVENING,
            _ARAVIS_AFTERNOON,
        ]
        assert items[3:] == [FetchOutcome(OUTCOME_SKIPPED)] * 2
        assert [call.args[0] for call in live.call_args_list] == [2, 10]

    def test_a_utc_today_end_still_walks_the_live_api(
        self, listing: MagicMock, files: MagicMock, settings: Any
    ) -> None:
        """At 01:00 Paris the UTC end is Paris yesterday; the live walk still runs."""
        settings.METEOFRANCE_API_KEY = "test-key"
        with (
            patch("apps.ingest.runs.paris_today", return_value=date(2026, 11, 14)),
            patch("apps.ingest.runs._utc_today", return_value=_COVERED),
            patch(
                "apps.ingest.sources.meteofrance.fetch_meteofrance_bulletin",
                return_value=None,
            ) as live,
            patch("apps.ingest.sources.meteofrance.dpbra_session"),
        ):
            items = list(
                fetch_bulletins(
                    "METEOFRANCE",
                    _COVERED,
                    _COVERED,
                    massif_ids=(2, 10),
                    base_url="https://mf.example",
                )
            )
        assert [call.args[0] for call in listing.call_args_list] == [
            date(2026, 11, 12),
            date(2026, 11, 13),
        ]
        assert len(items) == 5
        assert [call.args[0] for call in live.call_args_list] == [2, 10]

    def test_a_past_window_with_a_missing_key_needs_none(
        self, listing: MagicMock, files: MagicMock
    ) -> None:
        """The key is checked only when the window reaches today."""
        assert len(self._walk(_COVERED, _COVERED)) == 3

    def test_a_mirror_ignores_the_window(
        self, listing: MagicMock, tmp_path: Path
    ) -> None:
        """A file:// mirror has no archive: the past window reads the mirror."""
        items = self._walk(_COVERED, _COVERED, base_url=f"file://{tmp_path}")
        assert items == [FetchOutcome(OUTCOME_SKIPPED)] * 2
        listing.assert_not_called()


class TestCoveredDay:
    """_covered_day reads the Paris day of a bulletin's validTime end."""

    @pytest.mark.parametrize(
        ("valid_time", "expected"),
        [
            # 18:00 Paris on the 13th, in UTC.
            ({"endTime": "2026-11-13T17:00:00Z"}, date(2026, 11, 13)),
            # 23:30Z on the 13th is already the 14th in Paris.
            ({"endTime": "2026-11-13T23:30:00Z"}, date(2026, 11, 14)),
            # A naive time is read as UTC.
            ({"endTime": "2026-11-13T17:00:00"}, date(2026, 11, 13)),
            ({"endTime": "not a time"}, None),
            ({}, None),
        ],
    )
    def test_reads_the_paris_day(
        self, valid_time: dict[str, str], expected: date | None
    ) -> None:
        """The day a bulletin covers, or None when it cannot be read."""
        from apps.ingest.runs import _covered_day

        assert _covered_day({"validTime": valid_time}) == expected


@patch("apps.ingest.runs.time.sleep")
def test_the_archive_walk_pauses_between_files(sleep: MagicMock) -> None:
    """--delay paces the archive's file fetches, not the first one."""
    with (
        patch(
            "apps.ingest.sources.meteofrance.list_archive_day",
            return_value=[*_ARCHIVE_XML],
        ),
        patch(
            "apps.ingest.sources.meteofrance.fetch_archive_file",
            side_effect=_archive_file,
        ),
    ):
        items = list(
            fetch_bulletins(
                "METEOFRANCE", _COVERED, _COVERED, massif_ids=(2, 10), delay=0.5
            )
        )
    assert len(items) == 3
    assert sleep.call_count == 2


# The 35 massif names the BRA archive filed XML under on 19 November 2026.
_ARCHIVE_NAMES = (
    "Aravis", "Aspe Ossau", "Aure Louron", "Bauges", "Beaufortain",
    "Belledonne", "Capcir Puymorens", "Cerdagne Canigou", "Chablais",
    "Champsaur", "Chartreuse", "Cinto Rotondo", "Couserans", "Devoluy",
    "Embrunais Parpaillon", "Grandes-Rousses", "Haut-Var Haut-Verdon",
    "Haute-Ariege", "Haute-Bigorre", "Haute-Maurienne", "Haute-Tarentaise",
    "Luchonnais", "Maurienne", "Mercantour", "Mont-Blanc", "Oisans",
    "Orlu St-Barthelemy", "Pays-Basque", "Pelvoux", "Queyras",
    "Renoso Incudine", "Thabor", "Ubaye", "Vanoise", "Vercors",
)  # fmt: skip


def test_every_archive_massif_name_resolves(settings: Any) -> None:
    """Each of the archive's names gives a code, all 35 distinct and configured."""
    from apps.ingest.runs import _archive_name

    names = [
        _archive_name(f"{_PREFIX}xml/{name}_20261112160300.xml")
        for name in _ARCHIVE_NAMES
    ]
    codes = {name[0] if name is not None else None for name in names}
    assert None not in codes
    assert len(codes) == 35
    assert codes == set(settings.METEOFRANCE_MASSIF_IDS)


_MORNING_KEY = "data/BULLETIN/BRA/2026/11/07/xml/Champsaur_20261107084400.xml"
_MORNING_AFTERNOON_KEY = "data/BULLETIN/BRA/2026/11/07/xml/Champsaur_20261107155700.xml"
# Champsaur (19), the 08:44 Paris refresh (07:44Z) of 7 November, covering
# the 7th itself: filed under issue day 7 November, not the 6th.
_MORNING_ID = "FR-19-2026-11-07-20261107074400"


class TestMeteofranceMorningRefresh:
    """A same-day morning refresh is read from the covered day's own listing."""

    @pytest.fixture(autouse=True)
    def _no_key(self, settings: Any) -> None:
        """A past window needs no key."""
        settings.METEOFRANCE_API_KEY = ""

    def _walk(self, **kwargs: Any) -> tuple[list[Any], MagicMock, MagicMock]:
        """Walk 7 November with the morning issue and an afternoon one listed."""
        body = (_ARCHIVE_DIR / "Champsaur_20261107084400.xml").read_bytes()
        with (
            patch(
                "apps.ingest.sources.meteofrance.list_archive_day",
                side_effect=lambda day, session: (
                    [_MORNING_KEY, _MORNING_AFTERNOON_KEY]
                    if day == date(2026, 11, 7)
                    else []
                ),
            ) as listing,
            patch(
                "apps.ingest.sources.meteofrance.fetch_archive_file",
                return_value=body,
            ) as fetch,
        ):
            items = list(
                fetch_bulletins(
                    "METEOFRANCE",
                    date(2026, 11, 7),
                    date(2026, 11, 7),
                    massif_ids=(19,),
                    **kwargs,
                )
            )
        return items, listing, fetch

    def test_the_morning_issue_covers_its_own_day(self) -> None:
        """Listed at the 6th and the 7th; the 7th's morning file is the bulletin."""
        items, listing, fetch = self._walk()
        assert [call.args[0] for call in listing.call_args_list] == [
            date(2026, 11, 6),
            date(2026, 11, 7),
        ]
        assert [getattr(i, "bulletin_id", None) for i in items] == [_MORNING_ID]
        # The afternoon issue covers the 8th: left to that day's walk.
        assert [call.args[0] for call in fetch.call_args_list] == [_MORNING_KEY]

    def test_a_held_morning_issue_is_skipped_by_its_own_id(self) -> None:
        """The candidate id carries the covered day the stamp gives: the 7th."""
        held = MagicMock(return_value={_MORNING_ID})
        items, _, fetch = self._walk(held_with_pdf=held)
        held.assert_called_once_with({_MORNING_ID})
        assert items == [FetchOutcome(OUTCOME_SKIPPED)]
        fetch.assert_not_called()


@pytest.mark.parametrize(
    ("stamp", "covers"),
    [
        ("20261107084400", date(2026, 11, 7)),
        ("20261107115900", date(2026, 11, 7)),
        ("20261107120000", date(2026, 11, 8)),
        ("20261107194200", date(2026, 11, 8)),
    ],
)
def test_the_stamp_gives_the_covered_day(stamp: str, covers: date) -> None:
    """Before noon Paris covers its own day; noon or later covers the next."""
    from apps.ingest.runs import _archive_name

    name = _archive_name(f"data/BULLETIN/BRA/2026/11/07/xml/Champsaur_{stamp}.xml")
    assert name is not None
    assert name[1] == covers
