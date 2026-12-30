"""
tests/public/test_scan_redirect.py — the promo QR sticker's /scan address.

The sticker's QR code encodes https://snowdesk.info/scan (SNOW-1710). Since
SNOW-1773 /scan is the scan page itself. A visit without the sticker's utm
tags renders at once (the redirect it used to get cost a first visit a round
trip, Hugo 30 Dec 2026) and puts the tags in the address bar before fivebar
reads it. Any capitalisation works.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import Resolver404, resolve, reverse

from apps.public.views import SCAN_STICKER_TARGET
from tests.factories import UserFactory

PATHS = ["/scan", "/scan/", "/Scan", "/SCAN", "/SCAN/"]

STICKER_TAGS = {
    "utm_source": ["sticker"],
    "utm_medium": ["print"],
    "utm_campaign": ["stickers-2026"],
}


@pytest.mark.django_db
@pytest.mark.parametrize("path", PATHS)
class TestScanStickerUntagged:
    """Every spelling of the sticker's QR address, untagged."""

    def test_renders_the_page_at_once(self, client: Client, path: str) -> None:
        """No redirect: the page itself, cacheable like the tagged one."""
        response = client.get(path)

        assert response.status_code == 200
        assert "public/scan.html" in [t.name for t in response.templates]
        assert "max-age=300" in response["Cache-Control"]

    def test_tags_the_address_before_fivebar(
        self, client: Client, path: str, settings: Any
    ) -> None:
        """The tagged address goes into the bar ahead of fivebar's tag."""
        settings.FIVEBAR_DOMAIN = "snowdesk.info"

        html = client.get(path).content.decode()

        meta = html.index('name="scan-tag-url"')
        assert "/scan/?utm_source=sticker" in html[meta : meta + 200]
        assert meta < html.index("history.replaceState(")
        assert html.index("history.replaceState(") < html.index("fiveb.ar/js/tally.js")


@pytest.mark.django_db
def test_a_tagged_visit_leaves_the_address_alone(client: Client) -> None:
    """Already tagged: nothing rewrites the address."""
    html = client.get(SCAN_STICKER_TARGET).content.decode()

    assert "history.replaceState(" not in html


@pytest.mark.parametrize("path", ["/scanx/", "/xscan/"])
def test_a_lookalike_path_is_not_the_sticker(path: str) -> None:
    """Only the word itself is the sticker's route; a longer slug falls through."""
    try:
        url_name = resolve(path).url_name
    except Resolver404:
        url_name = None
    assert url_name != "scan_sticker"


def test_target_names_the_page_and_the_campaign() -> None:
    """The scan page and the sticker's three utm tags, nothing else."""
    parts = urlsplit(SCAN_STICKER_TARGET)

    assert parts.path == "/scan/"
    assert parse_qs(parts.query) == STICKER_TAGS


def test_is_reversible() -> None:
    """The route is named, so a link to it can be reversed."""
    assert reverse("public:scan_sticker") in ("/scan", "/scan/")


@pytest.mark.django_db
def test_target_renders_the_scan_page(client: Client) -> None:
    """The tagged address renders the page, cacheable for five minutes."""
    response = client.get(SCAN_STICKER_TARGET)

    assert response.status_code == 200
    assert "public/scan.html" in [t.name for t in response.templates]
    cache_control = response["Cache-Control"]
    assert "public" in cache_control
    assert "max-age=300" in cache_control
    assert "no-store" not in cache_control


@pytest.mark.django_db
def test_signed_in_page_is_never_stored(client: Client) -> None:
    """The shell names a signed-in reader, so their page stays private."""
    client.force_login(UserFactory.create())

    cache_control = client.get(SCAN_STICKER_TARGET)["Cache-Control"]

    assert "private" in cache_control
    assert "no-store" in cache_control
    assert "public" not in cache_control
