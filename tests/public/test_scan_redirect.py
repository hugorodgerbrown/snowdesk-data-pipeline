"""
tests/public/test_scan_redirect.py — the promo QR sticker's /scan address.

The sticker's QR code encodes https://snowdesk.info/scan (SNOW-1710). Since
SNOW-1773 /scan is the scan page itself: a visit without the sticker's utm
tags is sent once, uncached, to the tagged address so fivebar counts it;
the tagged address renders. Any capitalisation works.
"""

from __future__ import annotations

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
class TestScanStickerRedirect:
    """Every spelling of the sticker's QR address, untagged."""

    def test_redirects_to_the_tagged_page(self, client: Client, path: str) -> None:
        """A 302 straight to the tagged page."""
        response = client.get(path)

        assert response.status_code == 302
        assert response["Location"] == SCAN_STICKER_TARGET

    def test_is_never_cached(self, client: Client, path: str) -> None:
        """Neither a browser nor Cloudflare may keep the redirect."""
        response = client.get(path)

        cache_control = response["Cache-Control"]
        assert "no-cache" in cache_control
        assert "no-store" in cache_control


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
