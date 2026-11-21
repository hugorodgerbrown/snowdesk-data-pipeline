"""
tests/ingest/sources/test_meteofrance.py — Tests for apps.ingest.sources.meteofrance.

Moved from tests/bulletins/services/test_meteofrance_fetcher.py with the HTTP
code (SNOW-1249):
  - fetch_meteofrance_bulletin: HTTP success, 404 raises, HTTP error, live URL
    construction, missing API key error, file:// local mirror path, the
    session it is given (SNOW-1380).
  - dpbra_session: the key header, a connect-only retry, a refused connect
    retried then raised (SNOW-1380).
  - _read_local_mirror: file present → bytes, file absent → None.
  - resolve_base_url: live by default, mirror only when explicit.
  - the BRA archive on data.gouv.fr (SNOW-1538): list_archive_day (one
    page, a paginated pair, an empty day, a non-2xx, a body that is not a
    listing), fetch_archive_file (the quoted URL, a non-2xx),
    ArchiveListings (one request per day, a failure kept) and
    bulletin_pdf_url (the nearest PDF of the massif's issue day, failing
    open to "").

The archive fixtures under tests/fixtures/meteofrance/archive/ are real: three
XML issues of 12 November 2026 and the bucket's ListObjectsV2 answer for that
day, trimmed to three massifs.
"""

import tempfile
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.test import override_settings
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection
from urllib3.exceptions import NewConnectionError

from apps.ingest.normalise.meteofrance.translator import parse_dpbra_xml
from apps.ingest.sources.meteofrance import (
    CONNECT_BACKOFF_FACTOR,
    CONNECT_RETRIES,
    MF_USER_AGENT,
    ArchiveListingError,
    ArchiveListings,
    _read_local_mirror,
    bulletin_pdf_url,
    dpbra_session,
    fetch_archive_file,
    fetch_meteofrance_bulletin,
    list_archive_day,
    resolve_base_url,
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_SAMPLE_DIR = (
    Path(__file__).resolve().parent.parent.parent.parent
    / "docs"
    / "research"
    / "meteofrance"
    / "bulletins-2026-05-18"
)

# The ``bulletin_id`` the FR-01 sample document produces: massif, covered date,
# and @DATEDIFFUSION (2026-05-17T16:02:00 Paris → 14:02:00Z) as the publication
# stamp that separates the day's issues (SNOW-559).
_LIVE_ID = "FR-01-2026-05-18-20260517140200"


def _sample(filename: str) -> bytes:
    """Return raw bytes from the research sample directory."""
    return (_SAMPLE_DIR / filename).read_bytes()


def _mock_ok(content: bytes) -> MagicMock:
    """Build a mock requests.Response with status 200 and given content."""
    mock = MagicMock()
    mock.status_code = 200
    mock.content = content
    mock.raise_for_status.return_value = None
    return mock


def _mock_404() -> MagicMock:
    """Build a mock requests.Response with status 404 that raises, as requests does."""
    return _mock_http_error(404)


def _mock_http_error(status: int = 500) -> MagicMock:
    """Build a mock requests.Response that raises on raise_for_status."""
    mock = MagicMock()
    mock.status_code = status
    mock.raise_for_status.side_effect = requests.HTTPError(
        f"HTTP {status}", response=mock
    )
    return mock


# ---------------------------------------------------------------------------
# fetch_meteofrance_bulletin — HTTP path
# ---------------------------------------------------------------------------


class TestFetchMeteofrance:
    """fetch_meteofrance_bulletin handles HTTP and file:// paths."""

    @patch("apps.ingest.sources.meteofrance.requests.Session.get")
    def test_returns_bytes_on_200(self, mock_get: MagicMock) -> None:
        """A 200 response returns the content bytes."""
        mock_get.return_value = _mock_ok(b"<xml/>")
        result = fetch_meteofrance_bulletin(1, "https://api.example.com", "key123")
        assert result == b"<xml/>"

    @patch("apps.ingest.sources.meteofrance.requests.Session.get")
    def test_raises_on_404(self, mock_get: MagicMock) -> None:
        """A 404 raises: it is never read as "no bulletin today" (SNOW-1534)."""
        mock_get.return_value = _mock_404()
        with pytest.raises(requests.HTTPError, match="404"):
            fetch_meteofrance_bulletin(1, "https://api.example.com", "key123")

    @patch("apps.ingest.sources.meteofrance.requests.Session.get")
    def test_raises_on_http_error(self, mock_get: MagicMock) -> None:
        """A 500 response raises requests.HTTPError."""
        mock_get.return_value = _mock_http_error(500)
        with pytest.raises(requests.HTTPError):
            fetch_meteofrance_bulletin(1, "https://api.example.com", "key123")

    @patch("apps.ingest.sources.meteofrance.requests.Session.get")
    def test_url_uses_massif_id(self, mock_get: MagicMock) -> None:
        """The massif goes in the query string of /massif/BRA (SNOW-1534)."""
        mock_get.return_value = _mock_ok(b"<xml/>")
        fetch_meteofrance_bulletin(7, "https://api.example.com/", "key")
        assert mock_get.call_args[0][0] == "https://api.example.com/massif/BRA"
        assert mock_get.call_args.kwargs["params"] == {
            "id-massif": 7,
            "format": "xml",
        }

    def test_the_live_url_matches_the_endpoint_meteo_france_serves(self) -> None:
        """The prepared URL is the one Météo-France documents (SNOW-1534)."""
        session = MagicMock()
        session.get.return_value = _mock_ok(b"<xml/>")
        fetch_meteofrance_bulletin(
            1,
            "https://public-api.meteofrance.fr/public/DPBRA/v1",
            "k",
            session=session,
        )
        args, kwargs = session.get.call_args
        prepared = requests.Request("GET", args[0], params=kwargs["params"]).prepare()
        assert prepared.url == (
            "https://public-api.meteofrance.fr/public/DPBRA/v1"
            "/massif/BRA?id-massif=1&format=xml"
        )

    def test_uses_the_session_it_is_given(self) -> None:
        """A passed session makes the request; no other session is built."""
        session = MagicMock()
        session.get.return_value = _mock_ok(b"<xml/>")
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            result = fetch_meteofrance_bulletin(
                3, "https://api.example.com", "key", session=session
            )
        assert result == b"<xml/>"
        build.assert_not_called()
        session.get.assert_called_once()
        assert session.get.call_args.kwargs["params"]["id-massif"] == 3

    def test_builds_a_dpbra_session_when_none_given(self) -> None:
        """A lone call goes through a keyed dpbra_session and closes it."""
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            build.return_value.get.return_value = _mock_ok(b"<xml/>")
            fetch_meteofrance_bulletin(1, "https://api.example.com", "my-key")
        build.assert_called_once_with("my-key")
        build.return_value.close.assert_called_once_with()

    def test_a_lone_call_closes_its_session_when_the_request_fails(self) -> None:
        """The one-off session is closed even when the request raises."""
        with patch("apps.ingest.sources.meteofrance.dpbra_session") as build:
            build.return_value.get.side_effect = requests.ConnectionError("refused")
            with pytest.raises(requests.ConnectionError):
                fetch_meteofrance_bulletin(1, "https://api.example.com", "my-key")
        build.return_value.close.assert_called_once_with()

    def test_a_given_session_is_left_open(self) -> None:
        """A session the caller passes is the caller's to close."""
        session = MagicMock()
        session.get.return_value = _mock_ok(b"<xml/>")
        fetch_meteofrance_bulletin(1, "https://api.example.com", "k", session=session)
        session.close.assert_not_called()

    def test_raises_when_no_api_key_and_live_url(self) -> None:
        """An empty api_key with a live URL raises RuntimeError."""
        with pytest.raises(RuntimeError, match="METEOFRANCE_API_KEY"):
            fetch_meteofrance_bulletin(1, "https://api.example.com", "")


# ---------------------------------------------------------------------------
# dpbra_session — one keep-alive session with a bounded connect retry
# ---------------------------------------------------------------------------


class TestDpbraSession:
    """dpbra_session carries the key and retries a failed connect only (SNOW-1380)."""

    def test_sends_the_api_key_and_user_agent(self) -> None:
        """The key rides on every request as the apikey header."""
        session = dpbra_session("my-secret-key")
        assert session.headers["apikey"] == "my-secret-key"
        assert session.headers["User-Agent"] == MF_USER_AGENT

    def test_retries_connects_and_nothing_else(self) -> None:
        """The https adapter retries a connect three times, never a read or status."""
        adapter = dpbra_session("k").get_adapter("https://public-api.meteofrance.fr/")
        assert isinstance(adapter, HTTPAdapter)
        retry = adapter.max_retries
        assert retry.connect == CONNECT_RETRIES == 3
        assert retry.total == CONNECT_RETRIES
        assert retry.read == 0
        assert retry.status == 0
        assert retry.other == 0
        assert retry.backoff_factor == CONNECT_BACKOFF_FACTOR

    def test_a_refused_connect_is_retried_then_raises(self) -> None:
        """Every refused connect is retried; the last refusal is a ConnectionError.

        No network: urllib3's connect is replaced by a refusal, so the test
        counts the attempts the adapter makes (one plus three retries).
        """

        def refuse(conn: HTTPConnection) -> None:
            raise NewConnectionError(conn, "[Errno 111] Connection refused")

        with (
            patch("apps.ingest.sources.meteofrance.CONNECT_BACKOFF_FACTOR", 0),
            patch.object(
                HTTPConnection, "_new_conn", autospec=True, side_effect=refuse
            ) as connect,
        ):
            session = dpbra_session("k")
            with pytest.raises(requests.ConnectionError):
                fetch_meteofrance_bulletin(
                    18, "https://public-api.example", "k", session=session
                )
        assert connect.call_count == 1 + CONNECT_RETRIES

    @patch("apps.ingest.sources.meteofrance.requests.Session.get")
    def test_one_session_serves_many_fetches(self, mock_get: MagicMock) -> None:
        """Successive fetches reuse the session's connection pool."""
        mock_get.return_value = _mock_ok(b"<xml/>")
        session = dpbra_session("k")
        for massif_id in (1, 2, 3):
            fetch_meteofrance_bulletin(
                massif_id, "https://api.example.com", "k", session=session
            )
        assert mock_get.call_count == 3


# ---------------------------------------------------------------------------
# _read_local_mirror
# ---------------------------------------------------------------------------


class TestReadLocalMirror:
    """_read_local_mirror reads files from a file:// directory."""

    def test_returns_bytes_when_file_exists(self) -> None:
        """When massif-001.xml is present, returns its bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            massif_file = Path(tmp) / "massif-001.xml"
            massif_file.write_bytes(b"<test/>")
            result = _read_local_mirror(1, f"file://{tmp}")
            assert result == b"<test/>"

    def test_returns_none_when_file_absent(self) -> None:
        """Missing file for a massif returns None: a mirror need not hold every massif."""
        with tempfile.TemporaryDirectory() as tmp:
            result = _read_local_mirror(99, f"file://{tmp}")
            assert result is None

    def test_file_path_uses_three_digit_padding(self) -> None:
        """The file name is massif-{id:03d}.xml (zero-padded to 3 digits)."""
        with tempfile.TemporaryDirectory() as tmp:
            # Create massif-005.xml (not massif-5.xml)
            (Path(tmp) / "massif-005.xml").write_bytes(b"<padded/>")
            result = _read_local_mirror(5, f"file://{tmp}")
            assert result == b"<padded/>"

    def test_reads_a_percent_encoded_path(self, tmp_path: Path) -> None:
        """A mirror URI from ``Path.as_uri()`` reads a directory with a space."""
        mirror = tmp_path / "snowdesk dev"
        mirror.mkdir()
        (mirror / "massif-001.xml").write_bytes(b"<spaced/>")
        uri = mirror.as_uri()
        assert "%20" in uri
        assert _read_local_mirror(1, uri) == b"<spaced/>"


# ---------------------------------------------------------------------------
# _resolve_base_url — live by default, mirror only when explicit
# ---------------------------------------------------------------------------


class TestResolveBaseUrl:
    """_resolve_base_url never picks up the mirror setting implicitly."""

    @override_settings(
        METEOFRANCE_API_BASE_URL="https://api.example.com",
        METEOFRANCE_API_LOCAL_MIRROR_URL="file:///should/not/be/used",
    )
    def test_uses_live_when_base_url_none_even_if_mirror_set(self) -> None:
        """A stale mirror setting must not redirect a default (live) run."""
        assert resolve_base_url(None) == "https://api.example.com"

    @override_settings(
        METEOFRANCE_API_BASE_URL="https://api.example.com",
        METEOFRANCE_API_LOCAL_MIRROR_URL="",
    )
    def test_uses_live_when_mirror_empty(self) -> None:
        """With no mirror configured, the live setting is used."""
        assert resolve_base_url(None) == "https://api.example.com"

    @override_settings(METEOFRANCE_API_BASE_URL="https://api.example.com")
    def test_explicit_base_url_wins(self) -> None:
        """An explicit base_url argument always wins."""
        assert resolve_base_url("file:///explicit/mirror") == "file:///explicit/mirror"


# ---------------------------------------------------------------------------
# fetch_meteofrance_bulletin — local-mirror path
# ---------------------------------------------------------------------------


class TestFetchMeteofrancoLocalMirror:
    """fetch_meteofrance_bulletin reads from file:// without network I/O."""

    def test_returns_bytes_from_local_mirror(self) -> None:
        """A file:// base_url reads from the local directory, no HTTP call."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "massif-001.xml").write_bytes(b"<local/>")
            result = fetch_meteofrance_bulletin(1, f"file://{tmp}", "")
            assert result == b"<local/>"

    def test_no_api_key_required_for_local_mirror(self) -> None:
        """Empty api_key is fine for file:// mirrors."""
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "massif-002.xml").write_bytes(b"<local/>")
            # Must not raise even though api_key is ""
            result = fetch_meteofrance_bulletin(2, f"file://{tmp}", "")
            assert result == b"<local/>"

    def test_mirror_never_touches_a_session(self) -> None:
        """A file:// read builds no session and makes no request (SNOW-1380)."""
        session = MagicMock()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("apps.ingest.sources.meteofrance.dpbra_session") as build,
        ):
            (Path(tmp) / "massif-003.xml").write_bytes(b"<local/>")
            result = fetch_meteofrance_bulletin(3, f"file://{tmp}", "", session=session)
        assert result == b"<local/>"
        build.assert_not_called()
        session.get.assert_not_called()


# ---------------------------------------------------------------------------
# The BRA archive on data.gouv.fr (SNOW-1538)
# ---------------------------------------------------------------------------

_ARCHIVE_DIR = (
    Path(__file__).resolve().parent.parent.parent
    / "fixtures"
    / "meteofrance"
    / "archive"
)
_ISSUE_DAY = date(2026, 11, 12)
_LIST_URL = "https://list.example/"
_FILE_URL = "https://files.example/meteofrance/data/BULLETIN/BRA"
_PREFIX = "data/BULLETIN/BRA/2026/11/12/"


def _archive(filename: str) -> bytes:
    """Return one archive fixture's bytes."""
    return (_ARCHIVE_DIR / filename).read_bytes()


def _session(*responses: MagicMock) -> MagicMock:
    """Build a mock session whose get() answers ``responses`` in turn."""
    session = MagicMock(spec=requests.Session)
    session.get.side_effect = list(responses)
    return session


@pytest.fixture
def archive_urls(settings: Any) -> None:
    """Point the archive at hosts no test can reach."""
    settings.METEOFRANCE_ARCHIVE_LIST_URL = _LIST_URL
    settings.METEOFRANCE_ARCHIVE_FILE_URL = _FILE_URL


@pytest.mark.usefixtures("archive_urls")
class TestListArchiveDay:
    """list_archive_day reads the bucket's ListObjectsV2 answer."""

    def test_returns_every_key_of_the_day(self) -> None:
        """One page: every key, xml and pdf, with the day's prefix asked for."""
        session = _session(_mock_ok(_archive("listing-2026-11-12.xml")))
        keys = list_archive_day(_ISSUE_DAY, session)
        assert len(keys) == 12
        assert f"{_PREFIX}xml/Aspe Ossau_20261112160300.xml" in keys
        assert f"{_PREFIX}pdf/VANOISE_20261112182721.pdf" in keys
        session.get.assert_called_once()
        call = session.get.call_args
        assert call.args == (_LIST_URL,)
        assert call.kwargs["params"] == {"list-type": "2", "prefix": _PREFIX}

    def test_follows_the_continuation_token(self) -> None:
        """A truncated page is followed by the next, until the listing ends."""
        session = _session(
            _mock_ok(_archive("listing-2026-11-12-page-1.xml")),
            _mock_ok(_archive("listing-2026-11-12-page-2.xml")),
        )
        keys = list_archive_day(_ISSUE_DAY, session)
        whole = list_archive_day(
            _ISSUE_DAY, _session(_mock_ok(_archive("listing-2026-11-12.xml")))
        )
        assert keys == whole
        assert session.get.call_count == 2
        first, second = session.get.call_args_list
        assert "continuation-token" not in first.kwargs["params"]
        assert second.kwargs["params"]["continuation-token"] == "cGFnZS0y"

    def test_an_empty_day_is_an_empty_list(self) -> None:
        """Out of season, or not yet uploaded: no keys, and no error."""
        body = (
            b"<?xml version='1.0' encoding='UTF-8'?>"
            b'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            b"<Name>meteofrance</Name><Prefix>data/BULLETIN/BRA/2026/07/01/</Prefix>"
            b"<KeyCount>0</KeyCount><MaxKeys>1000</MaxKeys>"
            b"<IsTruncated>false</IsTruncated></ListBucketResult>"
        )
        assert list_archive_day(date(2026, 7, 1), _session(_mock_ok(body))) == []

    def test_a_truncated_page_with_no_token_raises(self) -> None:
        """Truncated but no next token: the listing cannot be completed."""
        body = _archive("listing-2026-11-12-page-1.xml").replace(
            b"<NextContinuationToken>cGFnZS0y</NextContinuationToken>", b""
        )
        with pytest.raises(ArchiveListingError, match="no continuation token"):
            list_archive_day(_ISSUE_DAY, _session(_mock_ok(body)))

    def test_a_repeated_token_raises(self) -> None:
        """A bucket handing back the same token would page forever."""
        page = _archive("listing-2026-11-12-page-1.xml")
        session = _session(_mock_ok(page), _mock_ok(page))
        with pytest.raises(ArchiveListingError, match="repeated token"):
            list_archive_day(_ISSUE_DAY, session)
        assert session.get.call_count == 2

    @pytest.mark.parametrize("status", [403, 404, 500, 503])
    def test_a_non_2xx_raises(self, status: int) -> None:
        """Any error status surfaces; the walk counts the day as failed."""
        with pytest.raises(requests.HTTPError):
            list_archive_day(_ISSUE_DAY, _session(_mock_http_error(status)))

    @pytest.mark.parametrize("body", [b"not xml", b"<Error><Code>x</Code></Error>"])
    def test_a_body_that_is_not_a_listing_raises(self, body: bytes) -> None:
        """Garbage, or an S3 error document, is not read as an empty day."""
        with pytest.raises(ArchiveListingError):
            list_archive_day(_ISSUE_DAY, _session(_mock_ok(body)))


@pytest.mark.usefixtures("archive_urls")
class TestFetchArchiveFile:
    """fetch_archive_file reads one key from the file host."""

    def test_quotes_the_key_under_the_file_url(self) -> None:
        """The key loses its common prefix, and its space is quoted."""
        session = _session(_mock_ok(b"<xml/>"))
        body = fetch_archive_file(
            f"{_PREFIX}xml/Aspe Ossau_20261112160300.xml", session
        )
        assert body == b"<xml/>"
        assert session.get.call_args.args == (
            f"{_FILE_URL}/2026/11/12/xml/Aspe%20Ossau_20261112160300.xml",
        )

    def test_a_non_2xx_raises(self) -> None:
        """A missing or refused file is an error, never empty bytes."""
        with pytest.raises(requests.HTTPError):
            fetch_archive_file(f"{_PREFIX}xml/x.xml", _session(_mock_http_error(404)))


@pytest.mark.usefixtures("archive_urls")
class TestArchiveListings:
    """ArchiveListings lists each issue day once per run."""

    def test_lists_a_day_once(self) -> None:
        """A second ask for the same day makes no request."""
        session = _session(_mock_ok(_archive("listing-2026-11-12.xml")))
        listings = ArchiveListings(session)
        assert listings.keys(_ISSUE_DAY) == listings.keys(_ISSUE_DAY)
        session.get.assert_called_once()
        assert str(listings) == "ArchiveListings(1 day(s))"

    def test_keeps_a_failure(self) -> None:
        """A failed day raises again without a second request."""
        session = _session(_mock_http_error(500))
        listings = ArchiveListings(session)
        for _ in range(2):
            with pytest.raises(requests.HTTPError):
                listings.keys(_ISSUE_DAY)
        session.get.assert_called_once()


def _listed() -> ArchiveListings:
    """An ArchiveListings answering the 12 November fixture listing."""
    return ArchiveListings(_session(_mock_ok(_archive("listing-2026-11-12.xml"))))


@pytest.mark.usefixtures("archive_urls")
class TestBulletinPdfUrl:
    """bulletin_pdf_url finds the PDF of a bulletin's own issue."""

    @pytest.mark.parametrize(
        ("filename", "pdf"),
        [
            # Published 16:02 Paris (15:02Z); the PDF is stamped 15:02:58Z.
            ("Vanoise_20261112160200.xml", "VANOISE_20261112150258.pdf"),
            # The evening issue, 19:23 Paris (18:23Z): its PDF is 18:27:21Z.
            ("Vanoise_20261112192300.xml", "VANOISE_20261112182721.pdf"),
            ("Aravis_20261112155500.xml", "ARAVIS_20261112145539.pdf"),
        ],
    )
    def test_picks_the_nearest_pdf_of_the_massif(self, filename: str, pdf: str) -> None:
        """Of a massif's two PDFs that day, the one nearest its publication."""
        raw = parse_dpbra_xml(_archive(filename))
        assert bulletin_pdf_url(raw, _listed()) == f"{_FILE_URL}/2026/11/12/pdf/{pdf}"

    def test_folds_a_spaced_massif_onto_the_hyphenated_key(self) -> None:
        """``ASPE OSSAU`` in the bulletin is ``ASPE-OSSAU`` in the archive."""
        raw = {
            "bulletinID": "FR-66-2026-11-13-20261112150300",
            "publicationTime": "2026-11-12T15:03:00Z",
            "customData": {"MF": {"massif": "ASPE OSSAU"}},
        }
        assert bulletin_pdf_url(raw, _listed()) == (
            f"{_FILE_URL}/2026/11/12/pdf/ASPE-OSSAU_20261112150354.pdf"
        )

    def test_lists_the_paris_day_of_publication(self) -> None:
        """23:30Z on the 11th is the 12th in Paris: the 12th is listed."""
        session = _session(_mock_ok(_archive("listing-2026-11-12.xml")))
        raw = {
            "publicationTime": "2026-11-11T23:30:00Z",
            "customData": {"MF": {"massif": "VANOISE"}},
        }
        bulletin_pdf_url(raw, ArchiveListings(session))
        assert session.get.call_args.kwargs["params"]["prefix"] == _PREFIX

    def test_no_pdf_for_the_massif_yet_is_empty(self) -> None:
        """A massif the day holds no PDF for fails open to ""."""
        raw = {
            "publicationTime": "2026-11-12T15:00:00Z",
            "customData": {"MF": {"massif": "CHABLAIS"}},
        }
        assert bulletin_pdf_url(raw, _listed()) == ""

    def test_a_failed_listing_is_empty(self) -> None:
        """A listing error never stops a bulletin being stored."""
        raw = parse_dpbra_xml(_archive("Aravis_20261112155500.xml"))
        listings = ArchiveListings(_session(_mock_http_error(503)))
        assert bulletin_pdf_url(raw, listings) == ""

    @pytest.mark.parametrize(
        "raw",
        [
            {"publicationTime": "2026-11-12T15:00:00Z"},
            {"customData": {"MF": {"massif": "VANOISE"}}},
            {
                "publicationTime": "not a time",
                "customData": {"MF": {"massif": "VANOISE"}},
            },
        ],
    )
    def test_a_bulletin_it_cannot_place_is_empty(self, raw: dict[str, Any]) -> None:
        """No massif, no publication time, or an unreadable one: no request."""
        session = MagicMock(spec=requests.Session)
        assert bulletin_pdf_url(raw, ArchiveListings(session)) == ""
        session.get.assert_not_called()
