"""
tests/public/test_shell_csrf_cookie.py — both shells name the CSRF cookie (SNOW-1541).

``public/base.html`` and ``explorer/base.html`` render
``<meta name="csrf-cookie-name">`` with ``settings.CSRF_COOKIE_NAME`` and
load ``static/js/csrf_cookie.js`` before any other script, so every script
that posts with the token finds ``window.pwaCsrf`` defined whatever its own
tag's position.
"""

from __future__ import annotations

import re

import pytest
from django.test import Client
from django.urls import reverse
from pytest_django.fixtures import Settings

_EXPLORER_HOST = "gpx.example.test"


def _main_site_page(client: Client) -> str:
    """Return a main-site page rendered through public/base.html."""
    return client.get(reverse("public:map")).content.decode()


def _explorer_page(settings: Settings) -> str:
    """Return the explorer's landing, rendered through explorer/base.html."""
    settings.EXPLORER_HOST = _EXPLORER_HOST
    settings.ALLOWED_HOSTS = [_EXPLORER_HOST, "testserver"]
    return Client(HTTP_HOST=_EXPLORER_HOST).get("/").content.decode()


def _scripts(html: str) -> list[str]:
    """Return the opening tag of every script file on the page, in document order.

    Inline scripts are left out: the head's (SNOW-1768) runs before any file
    and never posts.
    """
    return re.findall(r"<script\b[^>]*\bsrc=[^>]*>", html)


@pytest.mark.django_db
class TestShellsNameTheCsrfCookie:
    """The meta tag and the reader are on both shells, reader first."""

    @pytest.mark.parametrize("shell", ["main", "explorer"])
    def test_renders_the_cookie_name(
        self, shell: str, client: Client, settings: Settings
    ) -> None:
        """The meta tag carries the configured name."""
        settings.CSRF_COOKIE_NAME = "staging_snowdesk_csrftoken"
        html = _main_site_page(client) if shell == "main" else _explorer_page(settings)

        assert (
            '<meta name="csrf-cookie-name" content="staging_snowdesk_csrftoken">'
            in html
        )

    @pytest.mark.parametrize("shell", ["main", "explorer"])
    def test_loads_the_reader_before_any_other_script(
        self, shell: str, client: Client, settings: Settings
    ) -> None:
        """csrf_cookie.js is the first script file, and deferred."""
        html = _main_site_page(client) if shell == "main" else _explorer_page(settings)
        scripts = _scripts(html)

        assert scripts, "no scripts"
        assert "js/csrf_cookie.js" in scripts[0]
        assert "defer" in scripts[0]
        assert sum("js/csrf_cookie.js" in tag for tag in scripts) == 1
