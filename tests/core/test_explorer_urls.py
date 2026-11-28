"""
tests/core/test_explorer_urls.py — absolute URLs on the GPX Explorer (SNOW-1572).

Covers ``apps/core/explorer_urls.py``: a path on ``EXPLORER_HOST`` on the
site's scheme, under ``/gpx/`` where ``EXPLORER_AT_PATH`` serves it, and ""
where nothing does, with ``explorer_is_served`` agreeing.
"""

from __future__ import annotations

from pytest_django.fixtures import Settings

from apps.core.explorer_urls import explorer_is_served, explorer_url


class TestExplorerUrl:
    """``explorer_url``: one path, on wherever the Explorer is served."""

    def test_a_path_on_the_explorer_host(self, settings: Settings) -> None:
        """The host wins over the path mount, on SITE_BASE_URL's scheme."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        settings.EXPLORER_HOST = "GPX.snowdesk.example"
        settings.EXPLORER_AT_PATH = True

        assert explorer_url("/t/abc/") == "https://gpx.snowdesk.example/t/abc/"
        assert explorer_url() == "https://gpx.snowdesk.example/"
        assert explorer_is_served() is True

    def test_a_path_under_gpx_on_staging(self, settings: Settings) -> None:
        """With no host and the path mount on, the path sits under /gpx/."""
        settings.SITE_BASE_URL = "https://staging.snowdesk.example/"
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = True

        assert explorer_url("t/abc/") == "https://staging.snowdesk.example/gpx/t/abc/"

    def test_nothing_where_it_is_not_served(self, settings: Settings) -> None:
        """No explorer, no link."""
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = False

        assert explorer_url("/t/abc/") == ""
        assert explorer_is_served() is False
