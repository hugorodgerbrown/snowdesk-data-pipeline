"""
tests/explorer/test_prefixed_urls.py — the GPX Explorer at /gpx/, for staging.

With ``EXPLORER_AT_PATH`` on, ``apps.explorer.middleware`` serves
``apps.explorer.prefixed_urls`` — the explorer's routes mounted under
``/gpx/`` — on any host, and the rest of the site is untouched. Off, the
default, ``/gpx/`` is the main site's 404. Staging turns it on
(tests/config/test_staging_settings.py). SNOW-1572: a shared track's
page, download and Save resolve under it too.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import resolve, reverse
from pytest_django.fixtures import Settings

from apps.explorer import views
from tests.factories import TrackShareFactory
from tests.trips.recordings import verbier_trip


@pytest.fixture(autouse=True)
def _explorer_at_path(settings: Settings) -> Iterator[None]:
    """Serve the explorer at /gpx/ with no explorer host."""
    settings.EXPLORER_AT_PATH = True
    settings.EXPLORER_HOST = ""
    settings.SITE_BASE_URL = "https://staging.example.test"
    cache.clear()
    yield
    cache.clear()


@pytest.mark.django_db
class TestExplorerAtPath:
    """The explorer's pages under /gpx/."""

    def test_the_landing_answers_at_gpx(self, client: Client) -> None:
        """/gpx/ is the explorer's landing page."""
        response = client.get("/gpx/")

        assert response.status_code == 200
        assert 'data-testid="explorer-drop-zone"' in response.content.decode()

    def test_its_urls_reverse_under_gpx(self, client: Client) -> None:
        """The page's own posts and canonical URL carry the /gpx/ prefix."""
        html = client.get("/gpx/").content.decode()

        assert 'hx-post="/gpx/partials/upload/"' in html
        assert 'href="/gpx/example/verbier-ski-day.gpx"' in html
        assert '<meta property="og:url" content="http://testserver/gpx/">' in html

    def test_links_to_the_main_site_carry_no_prefix(self, client: Client) -> None:
        """The privacy link is the main site's, not a /gpx/ path."""
        html = client.get("/gpx/").content.decode()

        assert 'href="https://staging.example.test/privacy/#gpx-explorer"' in html

    def test_the_example_downloads_under_gpx(self, client: Client) -> None:
        """The example day's file is served under the prefix."""
        response = client.get("/gpx/example/verbier-ski-day.gpx")
        # Closing the streamed response resets the URL conf for the next test.
        response.close()

        assert response.status_code == 200
        assert response["Content-Disposition"].startswith("attachment")

    def test_bare_gpx_redirects_to_the_slash(self, client: Client) -> None:
        """/gpx is sent on to /gpx/."""
        response = client.get("/gpx")

        assert response.status_code == 301
        assert response["Location"] == "/gpx/"

    def test_the_main_site_is_untouched(self, client: Client) -> None:
        """Paths outside /gpx/ keep the main site's routes."""
        assert client.get("/livez").status_code == 200
        assert client.get("/privacy/").status_code == 200

    def test_main_site_routes_are_not_under_gpx(self, client: Client) -> None:
        """/gpx/privacy/ is the explorer's 404, not the main site's page."""
        assert client.get("/gpx/privacy/").status_code == 404


@pytest.mark.django_db
def test_off_by_default_gpx_is_not_the_explorer(
    settings: Settings, client: Client
) -> None:
    """With EXPLORER_AT_PATH off, /gpx/ is not the explorer."""
    settings.EXPLORER_AT_PATH = False

    response = client.get("/gpx/")

    assert 'data-testid="explorer-drop-zone"' not in response.content.decode()


@pytest.mark.django_db
class TestHostRootFilesStayAtTheRoot:
    """SNOW-1564: the explorer host's root files are not mounted under /gpx/."""

    @pytest.mark.parametrize("path", ["robots.txt", "sitemap.xml", "favicon.ico"])
    def test_not_under_gpx(self, client: Client, path: str) -> None:
        """/gpx/<file> is a 404: it means nothing to a crawler there."""
        assert client.get(f"/gpx/{path}").status_code == 404

    def test_the_staging_roots_robots_is_the_main_sites(self, client: Client) -> None:
        """/robots.txt on the staging host is still the main site's."""
        body = client.get("/robots.txt").content.decode()

        assert "Sitemap: https://staging.example.test/sitemap.xml" in body
        assert "Disallow: /admin/" in body


@pytest.mark.django_db
class TestTrackShareAtPath:
    """SNOW-1572: a shared track's three routes under /gpx/."""

    def test_the_three_routes_resolve_under_gpx(self) -> None:
        """Page, download and Save, each to its own view."""
        urlconf = "apps.explorer.prefixed_urls"
        for name, path, view in (
            ("track_share", "/gpx/t/abc/", views.track_share),
            ("track_share_gpx", "/gpx/t/abc/track.gpx", views.track_share_gpx),
            ("track_share_save", "/gpx/t/abc/save/", views.track_share_save),
        ):
            assert reverse(name, args=["abc"], urlconf=urlconf) == path
            assert resolve(path, urlconf=urlconf).func is view

    def test_the_page_answers_under_gpx(self, client: Client) -> None:
        """Its actions carry the prefix."""
        share = TrackShareFactory.create(trip=verbier_trip())

        response = client.get(f"/gpx/t/{share.token}/")

        assert response.status_code == 200
        html = response.content.decode()
        assert f'href="/gpx/t/{share.token}/track.gpx"' in html
        assert f'action="/gpx/t/{share.token}/save/"' in html
