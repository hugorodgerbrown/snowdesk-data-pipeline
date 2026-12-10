"""
tests/accounts/test_pace_view.py — Settings' "Your pace" group (SNOW-1650).

Covers the read rows in their three sources (default, recorded days, set
by hand), the "Use my days" button, the ``?edit=pace`` editor with its
CSRF token and stepper script, and ``pace_view``: save within range,
refuse out of range with the editor re-rendered, clear, and the
anonymous and Account-less cases.
"""

from __future__ import annotations

import datetime
import re
from decimal import Decimal
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Account
from tests.factories import AccountFactory, TripFactory, UserFactory

pytestmark = pytest.mark.django_db

SETTINGS = reverse("accounts:settings")
PACE = reverse("accounts:pace")


def _client(account: Account) -> Client:
    """Return a client signed in as the account's user."""
    client = Client()
    client.force_login(account.user)
    return client


def _two_days(account: Account) -> None:
    """Give the account two recorded days of 400 m an hour at 6 units."""
    for day in (1, 2):
        TripFactory.create(
            created_by=account.user,
            date=datetime.date(2026, 2, day),
            pace={
                "v": 1,
                "lifts": 0,
                "climb": {"units": 6.0, "seconds": 3600, "metres": 400.0},
                "descent": {"units": 0.0, "seconds": 0.0, "metres": 0.0},
            },
        )


def _figures(body: str, direction: str) -> str:
    """Return a row's figures line as plain text, popovers left out."""
    match = re.search(
        rf'data-testid="pace-{direction}-figures">(.*?)</p>', body, re.DOTALL
    )
    assert match is not None
    text = re.sub(r"<div[^>]*popover.*?</div>", "", match.group(1), flags=re.DOTALL)
    return " ".join(re.sub(r"<[^>]+>", " ", text).split())


class TestRows:
    """The two rows say the rate, its m/h and where it comes from."""

    def test_default(self) -> None:
        """No days, nothing set: the textbook rates."""
        body = _client(AccountFactory.create()).get(SETTINGS).content.decode()
        assert 'id="pace"' in body
        assert _figures(body, "up").startswith("M4")
        assert "270 m/h · default" in _figures(body, "up")
        assert "670 m/h · default" in _figures(body, "down")
        assert 'data-testid="pace-use-days"' not in body

    def test_recorded_days(self) -> None:
        """Two days stand: their rate and the day count."""
        account = AccountFactory.create()
        _two_days(account)
        body = _client(account).get(SETTINGS).content.decode()
        assert _figures(body, "up").startswith("M6")
        assert "400 m/h · 2 days" in _figures(body, "up")

    def test_set_by_hand_offers_the_days(self) -> None:
        """Your own rate shows as yours, with "Use my days" when days stand."""
        account = AccountFactory.create(pace_up_munter=Decimal("3.5"))
        _two_days(account)
        body = _client(account).get(SETTINGS).content.decode()
        assert "230 m/h · yours" in _figures(body, "up")
        assert "Use my days · M6" in body

    def test_hint_ids_are_unique(self) -> None:
        """The two Munter hints do not share a popover id."""
        body = _client(AccountFactory.create()).get(SETTINGS).content.decode()
        assert 'id="munter-pace-up"' in body
        assert 'id="munter-pace-down"' in body

    def test_staff_without_an_account_see_no_group(self, client: Client) -> None:
        """No Account, nowhere to keep a pace."""
        client.force_login(UserFactory.create(is_staff=True))
        body = client.get(SETTINGS).content.decode()
        assert 'data-testid="settings-pace"' not in body


class TestEditor:
    """``?edit=pace`` turns the rows into inputs."""

    def test_editor_renders(self) -> None:
        """Two inputs at the current rates, the token, and the stepper."""
        account = AccountFactory.create(pace_up_munter=Decimal("3.5"))
        body = _client(account).get(f"{SETTINGS}?edit=pace").content.decode()
        assert 'data-testid="pace-editor"' in body
        editor = body.split('data-testid="pace-editor"')[1].split("</form>")[0]
        assert 'name="csrfmiddlewaretoken"' in editor
        assert re.search(r'name="up"[^>]*value="3.5"', editor)
        assert re.search(r'name="down"[^>]*value="10.0"', editor)
        assert "js/pace_stepper.js" in body

    def test_no_editor_without_the_parameter(self) -> None:
        """The plain page shows the rows and no stepper."""
        body = _client(AccountFactory.create()).get(SETTINGS).content.decode()
        assert 'data-testid="pace-editor"' not in body
        assert "js/pace_stepper.js" not in body


class TestPaceView:
    """Save, refuse, clear."""

    def _post(self, account: Account, **data: Any) -> Any:
        """POST to the pace view as the account."""
        return _client(account).post(PACE, data)

    def test_save(self) -> None:
        """Both rates are stored and the page returns to the group."""
        account = AccountFactory.create()
        response = self._post(account, action="save", up="3.7", down="9")
        assert response.status_code == 302
        assert response["Location"] == f"{SETTINGS}#pace"
        account.refresh_from_db()
        assert account.pace_up_munter == Decimal("3.7")
        assert account.pace_down_munter == Decimal("9.0")

    @pytest.mark.parametrize("up", ["0.5", "21", "", "fast"])
    def test_out_of_range_is_refused(self, up: str) -> None:
        """A rate outside 1–20 re-renders the editor with a 400."""
        account = AccountFactory.create()
        response = self._post(account, action="save", up=up, down="9")
        assert response.status_code == 400
        assert 'data-testid="pace-editor"' in response.content.decode()
        account.refresh_from_db()
        assert account.pace_up_munter is None

    def test_unknown_action_is_refused(self) -> None:
        """Neither save nor clear: nothing is stored."""
        account = AccountFactory.create()
        response = self._post(account, action="other", up="3", down="9")
        assert response.status_code == 400
        assert "That change could not be saved." in response.content.decode()

    def test_clear(self) -> None:
        """Use my days clears both rates."""
        account = AccountFactory.create(
            pace_up_munter=Decimal("3.5"), pace_down_munter=Decimal("9")
        )
        response = self._post(account, action="clear")
        assert response.status_code == 302
        account.refresh_from_db()
        assert account.pace_up_munter is None
        assert account.pace_down_munter is None

    def test_anonymous_is_sent_to_sign_in(self, client: Client) -> None:
        """Signed out: to sign-in."""
        response = client.post(PACE, {"action": "clear"})
        assert response.status_code == 302
        assert response["Location"] == reverse("accounts:sign_in")

    def test_staff_without_an_account(self, client: Client) -> None:
        """No Account: a 400."""
        client.force_login(UserFactory.create(is_staff=True))
        assert client.post(PACE, {"action": "clear"}).status_code == 400

    def test_get_is_not_allowed(self) -> None:
        """POST only."""
        assert _client(AccountFactory.create()).get(PACE).status_code == 405
