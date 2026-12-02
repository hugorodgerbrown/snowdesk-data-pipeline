"""
tests/accounts/test_shared_session.py — one sign-in across snowdesk.info (SNOW-1541).

Production sets ``SESSION_COOKIE_DOMAIN`` and ``CSRF_COOKIE_DOMAIN`` to
``.snowdesk.info``, so the cookies sign-in sets are sent to
gpx.snowdesk.info as well. Covers the three steps of that journey through
the test client:

* signing in sets the session cookie under its configured name and domain;
* that cookie, sent to the explorer's host, is a signed-in request there,
  and the explorer's header shows the account menu;
* Sign out, posted from the explorer to snowdesk.info with the explorer's
  ``Origin``, passes the CSRF check and signs the reader out of both.

Django's test client keeps one cookie jar and sends every cookie in it to
whatever host a request names, so a second client is handed the cookie by
hand: what the browser does for a cookie whose domain covers both hosts,
which the first test pins.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from django.urls import reverse
from pytest_django.fixtures import Settings

from tests.factories import UserFactory

_SITE_HOST = "snowdesk.example"
_EXPLORER_HOST = "gpx.snowdesk.example"
_DOMAIN = ".snowdesk.example"
_EXPLORER_ORIGIN = f"https://{_EXPLORER_HOST}"
_PASSWORD = "Str0ngPassw0rd!"
_EMAIL = "shared@example.com"


@pytest.fixture(autouse=True)
def _two_hosts(settings: Settings) -> Iterator[None]:
    """Serve snowdesk and its explorer on two hosts sharing a cookie domain."""
    settings.EXPLORER_HOST = _EXPLORER_HOST
    settings.ALLOWED_HOSTS = [_SITE_HOST, _EXPLORER_HOST, "testserver"]
    settings.SITE_BASE_URL = f"https://{_SITE_HOST}"
    settings.SESSION_COOKIE_DOMAIN = _DOMAIN
    settings.CSRF_COOKIE_DOMAIN = _DOMAIN
    settings.CSRF_TRUSTED_ORIGINS = [f"https://{_SITE_HOST}", _EXPLORER_ORIGIN]
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def reader(db: None) -> User:
    """Return a reader who signs in with a password."""
    user = UserFactory.create(email=_EMAIL, is_staff=False)
    user.set_password(_PASSWORD)
    user.save()
    return user


def _sign_in(settings: Settings) -> Client:
    """Sign in on snowdesk's host and return that host's client."""
    site = Client(HTTP_HOST=_SITE_HOST)
    response = site.post(
        reverse("accounts:sign_in"),
        {"email": _EMAIL, "password": _PASSWORD},
        secure=True,
    )
    assert response.status_code == 302
    assert settings.SESSION_COOKIE_NAME in response.cookies
    return site


def _explorer_with(site: Client, settings: Settings) -> Client:
    """Return a client on the explorer's host holding snowdesk's cookies.

    Args:
        site: The signed-in client on snowdesk's host.
        settings: The test settings, for the cookie names.

    Returns:
        A client sending the session and CSRF cookies to the explorer.

    """
    explorer = Client(HTTP_HOST=_EXPLORER_HOST, enforce_csrf_checks=True)
    for name in (settings.SESSION_COOKIE_NAME, settings.CSRF_COOKIE_NAME):
        if name in site.cookies:
            explorer.cookies[name] = site.cookies[name].value
    return explorer


def _is_signed_in(client: Client, host: str) -> bool:
    """Return whether ``client``'s session is a signed-in one on ``host``.

    Reads the header each host renders: the avatar for a signed-in reader,
    Sign in for anyone else.

    """
    html = client.get("/" if host == _EXPLORER_HOST else reverse("public:map")).content
    return b'id="subscriber-menu-toggle"' in html


@pytest.mark.django_db
class TestSharedSession:
    """Signed in on snowdesk.info is signed in on gpx.snowdesk.info."""

    def test_sign_in_sets_the_named_cookie_on_the_shared_domain(
        self, reader: User, settings: Settings
    ) -> None:
        """The session cookie carries the configured name and domain."""
        site = Client(HTTP_HOST=_SITE_HOST)
        response = site.post(
            reverse("accounts:sign_in"),
            {"email": _EMAIL, "password": _PASSWORD},
            secure=True,
        )

        cookie = response.cookies[settings.SESSION_COOKIE_NAME]
        assert settings.SESSION_COOKIE_NAME == "snowdesk_sessionid"
        assert cookie["domain"] == _DOMAIN
        assert "sessionid" not in response.cookies

    def test_the_session_cookie_signs_the_reader_in_on_the_explorer(
        self, reader: User, settings: Settings
    ) -> None:
        """The explorer reads the same session, and its header shows it."""
        explorer = _explorer_with(_sign_in(settings), settings)

        response = explorer.get("/")

        assert response.wsgi_request.user == reader
        html = response.content.decode()
        assert 'id="subscriber-menu-toggle"' in html
        assert 'id="nav-sign-in"' not in html

    def test_the_explorer_sets_its_csrf_cookie_on_the_shared_domain(
        self, settings: Settings
    ) -> None:
        """A token the explorer hands out is one snowdesk.info can check."""
        response = Client(HTTP_HOST=_EXPLORER_HOST).get("/")

        cookie = response.cookies[settings.CSRF_COOKIE_NAME]
        assert settings.CSRF_COOKIE_NAME == "snowdesk_csrftoken"
        assert cookie["domain"] == _DOMAIN

    def test_sign_out_from_the_explorer_signs_out_of_both(
        self, reader: User, settings: Settings
    ) -> None:
        """Sign out posted from gpx to snowdesk passes CSRF and ends both."""
        site = _sign_in(settings)
        explorer = _explorer_with(site, settings)
        page = explorer.get("/")
        token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()
        )
        assert token is not None
        assert settings.CSRF_COOKIE_NAME in explorer.cookies

        # The browser posts the form to snowdesk's host with the explorer's
        # Origin, carrying the cookies both hosts share.
        response = explorer.post(
            reverse("accounts:sign_out"),
            {"csrfmiddlewaretoken": token.group(1)},
            HTTP_HOST=_SITE_HOST,
            HTTP_ORIGIN=_EXPLORER_ORIGIN,
            secure=True,
        )

        assert response.status_code == 302
        assert not _is_signed_in(explorer, _EXPLORER_HOST)
        # snowdesk's client still holds the cookie it signed in with: the
        # session it names was ended on the server, not just forgotten here.
        assert site.cookies[settings.SESSION_COOKIE_NAME].value
        assert not _is_signed_in(site, _SITE_HOST)

    def test_sign_out_from_an_untrusted_origin_is_refused(
        self, reader: User, settings: Settings
    ) -> None:
        """Without gpx in CSRF_TRUSTED_ORIGINS, its post is a 403."""
        settings.CSRF_TRUSTED_ORIGINS = [f"https://{_SITE_HOST}"]
        explorer = _explorer_with(_sign_in(settings), settings)
        page = explorer.get("/")
        token = re.search(
            r'name="csrfmiddlewaretoken" value="([^"]+)"', page.content.decode()
        )
        assert token is not None

        response = explorer.post(
            reverse("accounts:sign_out"),
            {"csrfmiddlewaretoken": token.group(1)},
            HTTP_HOST=_SITE_HOST,
            HTTP_ORIGIN=_EXPLORER_ORIGIN,
            secure=True,
        )

        assert response.status_code == 403
        assert _is_signed_in(explorer, _EXPLORER_HOST)


_ADMIN_HOST = "admin.snowdesk.example"


@pytest.mark.django_db
class TestSharedSessionOnTheAdminHost:
    """SNOW-1612: signed in on snowdesk.info is signed in on the admin host."""

    def test_staff_signed_in_on_the_site_reach_the_admin_index(
        self, settings: Settings
    ) -> None:
        """The shared session cookie opens the admin index, with no login."""
        settings.ADMIN_HOST = _ADMIN_HOST
        settings.ALLOWED_HOSTS = [*settings.ALLOWED_HOSTS, _ADMIN_HOST]
        staff = UserFactory.create(email=_EMAIL, is_staff=True, is_superuser=True)
        staff.set_password(_PASSWORD)
        staff.save()
        site = _sign_in(settings)
        assert site.cookies[settings.SESSION_COOKIE_NAME]["domain"] == _DOMAIN

        response = site.get("/", HTTP_HOST=_ADMIN_HOST, secure=True)

        assert response.status_code == 200
        assert response.wsgi_request.user == staff
        assert b"Site administration" in response.content
