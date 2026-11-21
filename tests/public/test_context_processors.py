"""
tests/public/test_context_processors.py — apps/public/context_processors.py.

Covers ``csrf_cookie_name`` (SNOW-1541): the CSRF cookie's name, which both
shells render for ``static/js/csrf_cookie.js``. The other processors here
are covered by the tests of the surface each one feeds
(``test_fivebar_tag.py``, ``test_pwa_version_check.py`` and others).
"""

from __future__ import annotations

from django.test import RequestFactory, override_settings

from apps.public.context_processors import csrf_cookie_name


class TestCsrfCookieName:
    """The CSRF cookie's name, from settings."""

    @override_settings(CSRF_COOKIE_NAME="staging_snowdesk_csrftoken")
    def test_returns_the_setting(self) -> None:
        """Whatever the setting names is what the page is told."""
        request = RequestFactory().get("/")

        assert csrf_cookie_name(request) == {
            "csrf_cookie_name": "staging_snowdesk_csrftoken"
        }

    def test_defaults_to_snowdesks_name(self) -> None:
        """With no env value it is ``snowdesk_csrftoken``, not Django's."""
        request = RequestFactory().get("/")

        assert csrf_cookie_name(request)["csrf_cookie_name"] == "snowdesk_csrftoken"
