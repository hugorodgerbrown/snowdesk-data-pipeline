"""
tests/core/test_admin_urls.py — links into the admin, from any host (SNOW-1612).

Covers ``apps/core/admin_urls.py``: ``admin_url`` is absolute on
``ADMIN_HOST`` when that is set and the ``/admin/…`` path otherwise (on
``SITE_BASE_URL`` when asked), and ``site_link`` puts a main-site path on
``SITE_BASE_URL`` for the admin's links out.
"""

from __future__ import annotations

from pytest_django.fixtures import Settings

from apps.core.admin_urls import admin_url, site_link


class TestAdminUrl:
    """``admin_url``: one admin page, wherever the admin is served."""

    def test_is_the_main_site_path_with_no_admin_host(self, settings: Settings) -> None:
        """No ADMIN_HOST: the /admin/ path from ROOT_URLCONF."""
        settings.ADMIN_HOST = ""

        assert admin_url("admin:index") == "/admin/"
        assert admin_url("admin:bulletins_bulletin_change", 42) == (
            "/admin/bulletins/bulletin/42/change/"
        )

    def test_absolute_is_on_site_base_url(self, settings: Settings) -> None:
        """No ADMIN_HOST but an absolute link: the path on SITE_BASE_URL."""
        settings.ADMIN_HOST = ""
        settings.SITE_BASE_URL = "https://snowdesk.example/"

        assert admin_url("admin:index", absolute=True) == (
            "https://snowdesk.example/admin/"
        )

    def test_is_the_admin_host_root_when_set(self, settings: Settings) -> None:
        """ADMIN_HOST set: absolute, at its root, on SITE_BASE_URL's scheme."""
        settings.ADMIN_HOST = "Admin.snowdesk.example"
        settings.SITE_BASE_URL = "https://snowdesk.example"

        assert admin_url("admin:index") == "https://admin.snowdesk.example/"
        assert admin_url("admin:feedback_feedbackmessage_change", 7) == (
            "https://admin.snowdesk.example/feedback/feedbackmessage/7/change/"
        )
        assert admin_url("admin:index", absolute=True) == (
            "https://admin.snowdesk.example/"
        )

    def test_keeps_the_site_port(self, settings: Settings) -> None:
        """A local run on :8000 links to the admin host on :8000 too."""
        settings.ADMIN_HOST = "admin.localhost"
        settings.SITE_BASE_URL = "http://localhost:8000"

        assert admin_url("admin:index") == "http://admin.localhost:8000/"


class TestSiteLink:
    """``site_link``: a main-site path as the admin links to it."""

    def test_is_on_site_base_url(self, settings: Settings) -> None:
        """The path goes on SITE_BASE_URL, with no double slash."""
        settings.SITE_BASE_URL = "https://snowdesk.example/"

        assert site_link("/resorts/verbier/") == (
            "https://snowdesk.example/resorts/verbier/"
        )

    def test_an_empty_path_stays_empty(self) -> None:
        """An object with no public page gets no link."""
        assert site_link("") == ""
