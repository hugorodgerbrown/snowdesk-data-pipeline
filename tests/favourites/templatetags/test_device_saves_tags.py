"""tests/favourites/templatetags/test_device_saves_tags.py — ``{% device_saves %}``."""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.template import Context, Template
from django.test import Client, RequestFactory
from django.urls import reverse

from tests.factories import UserFactory

pytestmark = pytest.mark.django_db


def _render(**context: Any) -> str:
    """Return the tag's markup."""
    template = Template("{% load device_saves_tags %}{% device_saves %}")
    return str(template.render(Context(context)))


def _for(user: Any) -> str:
    """Return the tag's markup for a reader."""
    request = RequestFactory().get("/")
    request.user = user
    return _render(request=request)


def test_a_guest_saves_on_the_device(settings: Any) -> None:
    """With the account's own limit."""
    settings.FAVOURITES_MAX_PER_USER = 7
    html = _for(AnonymousUser())
    assert 'data-on-device="true"' in html
    assert 'data-limit="7"' in html


def test_an_account_does_not() -> None:
    """Its page still carries where a move is sent."""
    html = _for(UserFactory.create())
    assert 'data-on-device="false"' in html
    assert f'data-import="{reverse("favourites:device_import")}"' in html


def test_the_addresses_carry_their_tokens() -> None:
    """What device_saves_core.js reads a uuid and a region id out of."""
    urls = dict(re.findall(r'data-([a-z-]+)="(/[^"]*)"', _for(AnonymousUser())))
    assert urls["remove"] == "/favourites/partials/__UUID__/delete/"
    assert urls["rename"] == "/favourites/partials/__UUID__/rename/"
    assert "__UUID__" in urls["pin-sheet"]
    assert "XX-0000" in urls["region-toggle"]


def test_nobody_to_ask_about() -> None:
    """An error page drawn with no request saves and moves nothing."""
    assert _render().strip() == ""


def test_it_is_on_a_page_that_is_not_the_map(client: Client) -> None:
    """Signing in can land anywhere, and the first page moves what waits."""
    html = client.get(reverse("public:help")).content.decode()
    assert 'id="device-saves-template"' in html
    order = [
        html.index(f"js/{name}") for name in ("device_saves_core", "device_saves.")
    ]
    assert order == sorted(order)
    assert html.index("js/forget_account") < html.index("js/mutation_queue.")
