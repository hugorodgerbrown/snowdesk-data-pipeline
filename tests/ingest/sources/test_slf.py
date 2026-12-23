"""
tests/ingest/sources/test_slf.py — Tests for apps.ingest.sources.slf.

Moved from tests/bulletins/services/test_slf_fetcher.py with the HTTP code
(SNOW-1249):
  - fetch_bulletin_page: HTTP call with mocked responses
  - log_caaml_shape and the page fetch's shape logging (SNOW-900)
  - resolve_base_url: the SLF_API_LEGACY_URL pin (SNOW-900)
  - fetch_active_bulletins: the single-bulletin endpoint (SNOW-999)
"""

import logging
from datetime import UTC, datetime
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.test import override_settings

from apps.ingest.sources import slf
from apps.ingest.sources.slf import (
    fetch_active_bulletins,
    fetch_bulletin_page,
    log_caaml_shape,
    resolve_base_url,
)

# The ``sources.slf`` logger, named once rather than spelled out at each
# ``caplog.at_level`` call site.
_LOGGER_NAME = "apps.ingest.sources.slf"


def _make_raw_bulletin(
    bulletin_id: str = "test-001",
    publication_time: str = "2025-03-15T08:00:00Z",
    **overrides: Any,
) -> dict[str, Any]:
    """
    Build a raw bulletin dict matching the SLF CAAML API shape.

    Args:
        bulletin_id: The bulletin identifier.
        publication_time: ISO-8601 publication timestamp.
        **overrides: Additional keys to merge into the bulletin dict.

    Returns:
        A dict matching the shape returned by the SLF CAAML API.

    """
    base: dict[str, Any] = {
        "bulletinID": bulletin_id,
        "publicationTime": publication_time,
        "validTime": {
            "startTime": "2025-03-15T17:00:00Z",
            "endTime": "2025-03-16T17:00:00Z",
        },
        "nextUpdate": "2025-03-16T08:00:00Z",
        "lang": "en",
        "unscheduled": False,
        "regions": [
            {"regionID": "CH-4115", "name": "Piz Buin"},
            {"regionID": "CH-7111", "name": "Engadin"},
        ],
        "dangerRatings": [],
        "avalancheProblems": [],
        "customData": {"CH": {}},
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# fetch_bulletin_page
# ---------------------------------------------------------------------------


class TestFetchBulletinPage:
    """Tests for fetch_bulletin_page."""

    @patch("apps.ingest.sources.slf.requests.get")
    def test_returns_normalised_bulletins(self, mock_get: MagicMock) -> None:
        """Fetches a page from the API and normalises the response."""
        mock_response = MagicMock()
        mock_response.json.return_value = [_make_raw_bulletin()]
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        result = fetch_bulletin_page("en", 50, 0)

        assert len(result) == 1
        assert result[0]["bulletinID"] == "test-001"
        mock_get.assert_called_once_with(
            "https://aws.slf.ch/api/bulletin-list/caaml/en/json",
            params={"limit": 50, "offset": 0},
            timeout=30,
        )

    @patch("apps.ingest.sources.slf.requests.get")
    def test_raises_on_http_error(self, mock_get: MagicMock) -> None:
        """Raises HTTPError when the API returns a non-2xx status."""
        mock_response = MagicMock()
        mock_response.raise_for_status.side_effect = requests.HTTPError("500")
        mock_get.return_value = mock_response

        with pytest.raises(requests.HTTPError):
            fetch_bulletin_page("en", 50, 0)

    @patch("apps.ingest.sources.slf.requests.get")
    def test_passes_lang_in_url(self, mock_get: MagicMock) -> None:
        """The language code is included in the URL path."""
        mock_response = MagicMock()
        mock_response.json.return_value = []
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        fetch_bulletin_page("de", 10, 5)

        url = mock_get.call_args[0][0]
        assert "/de/json" in url

    @patch("apps.ingest.sources.slf.requests.get")
    def test_base_url_override_replaces_default(self, mock_get: MagicMock) -> None:
        """``base_url=`` swaps out the API base for that single call."""
        mock_response = MagicMock()
        mock_response.json.return_value = []
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        fetch_bulletin_page(
            "en",
            50,
            0,
            base_url="http://localhost:8000/dev/slf-mirror/api/bulletin-list/caaml",
        )

        url = mock_get.call_args[0][0]
        assert url == (
            "http://localhost:8000/dev/slf-mirror/api/bulletin-list/caaml/en/json"
        )

    @override_settings(
        SLF_API_BASE_URL="https://override.example/api/bulletin-list/caaml"
    )
    @patch("apps.ingest.sources.slf.requests.get")
    def test_default_base_url_falls_back_to_settings(self, mock_get: MagicMock) -> None:
        """Without ``base_url=``, the call reads ``settings.SLF_API_BASE_URL``."""
        mock_response = MagicMock()
        mock_response.json.return_value = []
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        fetch_bulletin_page("en", 50, 0)

        url = mock_get.call_args[0][0]
        assert url == "https://override.example/api/bulletin-list/caaml/en/json"


def _per_region_bulletin(
    index: int,
    **overrides: Any,
) -> dict[str, Any]:
    """
    Build a raw bulletin in SLF's 2026/27 one-region-per-bulletin shape.

    Args:
        index: Distinguishes bulletins within a page; used for both the
            bulletin ID and the region ID.
        **overrides: Additional keys merged into the bulletin dict.

    Returns:
        A raw bulletin dict carrying exactly one region.

    """
    return _make_raw_bulletin(
        bulletin_id=f"v5-{index:03d}",
        regions=[{"regionID": f"CH-{4000 + index}", "name": f"Region {index}"}],
        **overrides,
    )


class TestLogCaamlShape:
    """The changeover has to announce itself in the log."""

    def test_the_new_export_logs_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A per-region page is the event an operator must not miss."""
        page = [_per_region_bulletin(i) for i in range(133)]

        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            log_caaml_shape(page, "https://aws.slf.ch/api/bulletin-list/caaml")

        record = caplog.records[-1]
        assert record.levelno == logging.WARNING
        assert "shape=per-region" in record.getMessage()
        assert "bulletins=133" in record.getMessage()

    def test_todays_export_logs_at_info(self, caplog: pytest.LogCaptureFixture) -> None:
        """An aggregated page is business as usual, and stays quiet."""
        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            log_caaml_shape(
                [_make_raw_bulletin()], "https://aws.slf.ch/api/bulletin-list/caaml"
            )

        record = caplog.records[-1]
        assert record.levelno == logging.INFO
        assert "shape=aggregated" in record.getMessage()

    def test_the_base_url_is_in_the_message(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Shape and URL together, because the shape is not a property of it.

        Seeing both is what tells an operator whether pinning
        ``SLF_API_LEGACY_URL`` actually changed what arrived — SLF
        confirmed the legacy path preserves the format but not
        necessarily the aggregation.
        """
        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            log_caaml_shape([_make_raw_bulletin()], "https://legacy.example/caaml")

        assert "https://legacy.example/caaml" in caplog.records[-1].getMessage()


class TestFetchBulletinPageClassifiesTheShape:
    """The fetch path classifies without changing what it returns."""

    @patch("apps.ingest.sources.slf.requests.get")
    def test_a_new_shape_page_is_returned_unchanged(
        self, mock_get: MagicMock, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Detection is observation only — it never filters or rejects."""
        page = [_per_region_bulletin(i) for i in range(133)]
        mock_response = MagicMock()
        mock_response.json.return_value = page
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            result = fetch_bulletin_page("en", 50, 0)

        assert len(result) == 133
        assert result[0]["bulletinID"] == "v5-000"
        assert any(
            "shape=per-region" in record.getMessage() for record in caplog.records
        )


# ---------------------------------------------------------------------------
# _resolve_base_url — SNOW-900
# ---------------------------------------------------------------------------


class TestResolveBaseUrl:
    """Which endpoint one SLF fetch reads.

    These sit at the fetcher rather than at ``fetch_bulletins`` on
    purpose. The pin first shipped in the command, which left
    ``BulletinAdmin.backfill_view`` — the other caller of
    ``run_slf_pipeline``, and one that passes no ``base_url`` — reading
    the live URL straight past a configured rollback.
    """

    def test_no_pin_uses_the_live_api(self) -> None:
        """The default is an empty pin, so nothing changes until it is set."""
        assert resolve_base_url(None) == "https://aws.slf.ch/api/bulletin-list/caaml"

    @override_settings(SLF_API_LEGACY_URL="https://aws.slf.ch/api/bulletin/caaml/v3")
    def test_a_set_pin_replaces_the_live_api(self) -> None:
        """A non-empty setting is the whole switch — no flag to remember."""
        assert resolve_base_url(None) == "https://aws.slf.ch/api/bulletin/caaml/v3"

    @override_settings(SLF_API_LEGACY_URL="https://aws.slf.ch/api/bulletin/caaml/v3")
    def test_an_explicit_url_still_wins(self) -> None:
        """``--local-mirror`` passes one, and must outrank an ambient pin.

        Otherwise a pin left set in a dev ``.env`` would silently send
        mirror runs at the live SLF API.
        """
        assert resolve_base_url("http://localhost:8000/dev/slf-mirror") == (
            "http://localhost:8000/dev/slf-mirror"
        )

    @override_settings(SLF_API_LEGACY_URL="https://aws.slf.ch/api/bulletin/caaml/v3")
    def test_the_pin_is_logged_every_time(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """An emergency lever pointed at a doomed endpoint stays loud."""
        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            resolve_base_url(None)

        record = caplog.records[-1]
        assert record.levelno == logging.WARNING
        assert "SLF_API_LEGACY_URL" in record.getMessage()

    @override_settings(SLF_API_LEGACY_URL="https://aws.slf.ch/api/bulletin/caaml/v3")
    @patch("apps.ingest.sources.slf.requests.get")
    def test_the_pin_reaches_a_caller_that_passes_no_url(
        self, mock_get: MagicMock
    ) -> None:
        """The admin backfill's shape: ``run_slf_pipeline`` with no base_url.

        Asserted through ``fetch_bulletin_page`` rather than the resolver
        alone, because the defect this guards was a caller reaching the
        request URL without passing through the pin at all.
        """
        mock_response = MagicMock()
        mock_response.json.return_value = []
        mock_response.raise_for_status = MagicMock()
        mock_get.return_value = mock_response

        fetch_bulletin_page("en", 50, 0)

        assert mock_get.call_args[0][0] == (
            "https://aws.slf.ch/api/bulletin/caaml/v3/en/json"
        )


class TestCutOffPages:
    """A page cut off mid-transfer is asked for again (Sentry, 3 December 2026)."""

    @patch("apps.ingest.sources.slf.time.sleep")
    @patch("apps.ingest.sources.slf.requests.get")
    def test_a_cut_off_page_is_fetched_again(
        self, mock_get: MagicMock, mock_sleep: MagicMock
    ) -> None:
        """One ChunkedEncodingError, then the page: the page is returned."""
        good = MagicMock()
        good.json.return_value = []
        mock_get.side_effect = [requests.exceptions.ChunkedEncodingError("cut"), good]
        assert fetch_bulletin_page("en", 50, 0) == []
        assert mock_get.call_count == 2
        mock_sleep.assert_called_once_with(slf.RETRY_WAIT_SECONDS)

    @patch("apps.ingest.sources.slf.time.sleep")
    @patch("apps.ingest.sources.slf.requests.get")
    def test_the_last_attempts_error_is_raised(
        self, mock_get: MagicMock, mock_sleep: MagicMock
    ) -> None:
        """Every attempt cut off: the error reaches the pipeline run."""
        mock_get.side_effect = requests.exceptions.ConnectionError("down")
        with pytest.raises(requests.exceptions.ConnectionError):
            fetch_bulletin_page("en", 50, 0)
        assert mock_get.call_count == slf.FETCH_ATTEMPTS
        assert mock_sleep.call_count == slf.FETCH_ATTEMPTS - 1

    @patch("apps.ingest.sources.slf.time.sleep")
    @patch("apps.ingest.sources.slf.requests.get")
    def test_an_http_error_is_not_retried(
        self, mock_get: MagicMock, mock_sleep: MagicMock
    ) -> None:
        """The API answered with an error: no second request."""
        bad = MagicMock()
        bad.raise_for_status.side_effect = requests.HTTPError("503")
        mock_get.return_value = bad
        with pytest.raises(requests.HTTPError):
            fetch_bulletin_page("en", 50, 0)
        assert mock_get.call_count == 1
        mock_sleep.assert_not_called()


# ---------------------------------------------------------------------------
# fetch_active_bulletins — SNOW-999
# ---------------------------------------------------------------------------


class TestFetchActiveBulletins:
    """The single-bulletin endpoint, asked for one instant."""

    @patch("apps.ingest.sources.slf.requests.get")
    def test_asks_the_endpoint_for_the_instant(self, mock_get: MagicMock) -> None:
        """The URL is the setting's, the instant is UTC ``activeAt``."""
        mock_get.return_value.json.return_value = {"bulletins": [_make_raw_bulletin()]}

        result = fetch_active_bulletins(datetime(2026, 12, 24, 20, 5, tzinfo=UTC))

        assert [raw["bulletinID"] for raw in result] == ["test-001"]
        mock_get.assert_called_once_with(
            "https://aws.slf.ch/api/bulletin/caaml/en/json",
            params={"activeAt": "2026-12-24T20:05:00Z"},
            timeout=30,
        )

    @override_settings(SLF_API_BULLETIN_URL="https://mirror.example/caaml")
    @patch("apps.ingest.sources.slf.requests.get")
    def test_the_setting_is_honoured(self, mock_get: MagicMock) -> None:
        """Another endpoint is read when the setting names one."""
        mock_get.return_value.json.return_value = []

        fetch_active_bulletins(datetime(2026, 12, 24, 20, 5, tzinfo=UTC))

        assert mock_get.call_args[0][0] == "https://mirror.example/caaml/en/json"

    @patch("apps.ingest.sources.slf.requests.get")
    def test_raises_on_a_non_2xx_status(self, mock_get: MagicMock) -> None:
        """An error status is raised, not read as an empty answer."""
        mock_get.return_value.raise_for_status.side_effect = requests.HTTPError("503")

        with pytest.raises(requests.HTTPError):
            fetch_active_bulletins(datetime(2026, 12, 24, 20, 5, tzinfo=UTC))
