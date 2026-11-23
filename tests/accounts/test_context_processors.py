"""
tests/accounts/test_context_processors.py — accounts template context processors.

Covers ``apps.accounts.context_processors.account_time_zone`` (SNOW-1551)
through the base shell: the time-zone notice renders on the first page of a
signed-in session and not on the second, carries the saved and declined
zones and the "Keep …" label, renders nothing for anonymous visitors, and
nothing (and no error) for a signed-in user without an Account. And that it
is lazy: building the context alone neither queries nor marks the session.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.sessions.backends.db import SessionStore
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.accounts.context_processors import (
    TIME_ZONE_CHECKED_SESSION_KEY,
    account_time_zone,
)
from tests.factories import AccountFactory, UserFactory

_NOTICE = 'data-testid="time-zone-notice"'
_SCRIPT = "js/account_time_zone.js"


def _page(client: Client) -> str:
    """Return the body of a plain page that extends public/base.html."""
    response = client.get(reverse("public:privacy"))
    assert response.status_code == 200
    return response.content.decode()


@pytest.mark.django_db
class TestTimeZoneNotice:
    """The notice in the base shell, once per sign-in."""

    def test_renders_once_per_session(self, client: Client) -> None:
        """First page: notice and script. Second page: neither."""
        account = AccountFactory.create(time_zone="Europe/Zurich")
        client.force_login(account.user)
        first = _page(client)
        assert _NOTICE in first
        assert _SCRIPT in first
        assert client.session[TIME_ZONE_CHECKED_SESSION_KEY] is True
        second = _page(client)
        assert _NOTICE not in second
        assert _SCRIPT not in second

    def test_new_sign_in_offers_it_again(self, client: Client) -> None:
        """A fresh login cycles the session, so the notice comes back."""
        account = AccountFactory.create()
        client.force_login(account.user)
        _page(client)
        client.logout()
        client.force_login(account.user)
        assert _NOTICE in _page(client)

    def test_carries_saved_and_declined_zones(self, client: Client) -> None:
        """The script's inputs and the Keep label come from the account."""
        account = AccountFactory.create(
            time_zone="America/New_York", time_zone_declined="Europe/London"
        )
        client.force_login(account.user)
        body = _page(client)
        assert 'data-saved-zone="America/New_York"' in body
        assert 'data-declined-zone="Europe/London"' in body
        assert f'data-url="{reverse("accounts:time_zone")}"' in body
        assert "Keep New York time" in body
        assert 'id="account-time-zone-strings-template"' in body

    def test_blank_zone_keeps_zurich_and_empty_saved(self, client: Client) -> None:
        """No saved zone: the script is told so (it posts auto); Keep says Zurich."""
        account = AccountFactory.create(time_zone="")
        client.force_login(account.user)
        body = _page(client)
        assert 'data-saved-zone=""' in body
        assert "Keep Zurich time" in body

    def test_ships_hidden(self, client: Client) -> None:
        """The script decides whether to reveal it."""
        account = AccountFactory.create()
        client.force_login(account.user)
        body = _page(client)
        notice = body.split('id="account-time-zone-notice"')[1].split(">")[0]
        assert "hidden" in notice

    def test_not_rendered_for_anonymous(self, client: Client) -> None:
        """A visitor who is not signed in gets no notice and no script."""
        body = _page(client)
        assert _NOTICE not in body
        assert _SCRIPT not in body

    def test_user_without_account_renders_cleanly(self, client: Client) -> None:
        """Staff with no Account: the page renders, with no notice."""
        client.force_login(UserFactory.create(is_staff=True))
        body = _page(client)
        assert _NOTICE not in body
        assert _SCRIPT not in body


@pytest.mark.django_db
class TestAccountTimeZoneProcessor:
    """The processor is lazy: only reading the value has an effect."""

    def test_building_context_costs_nothing(self) -> None:
        """Unread, it runs no query and leaves the session unmarked."""
        account = AccountFactory.create()
        request = RequestFactory().get("/")
        request.user = account.user
        request.session = SessionStore()
        with CaptureQueriesContext(connection) as queries:
            account_time_zone(request)
        assert len(queries) == 0
        assert TIME_ZONE_CHECKED_SESSION_KEY not in request.session

    def test_anonymous_reads_no_session(self) -> None:
        """An anonymous request evaluates to {} without touching the session."""
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        request.session = SessionStore()
        value = account_time_zone(request)["ACCOUNT_TIME_ZONE"]
        assert not value
        assert TIME_ZONE_CHECKED_SESSION_KEY not in request.session

    def test_request_without_session_is_inert(self) -> None:
        """A request built without the session middleware evaluates to {}."""
        account = AccountFactory.create()
        request = RequestFactory().get("/")
        request.user = account.user
        assert not account_time_zone(request)["ACCOUNT_TIME_ZONE"]
