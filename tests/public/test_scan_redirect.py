"""
tests/public/test_scan_redirect.py — the promo QR sticker's /scan redirect.

The sticker's QR code encodes https://snowdesk.info/scan (SNOW-1710). It lands
on the homepage with the sticker's utm tags for fivebar, matches any
capitalisation, and stays a temporary, uncached redirect so its target can
change after the stickers are printed.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import Resolver404, resolve, reverse

from apps.public.views import SCAN_STICKER_TARGET

PATHS = ["/scan", "/scan/", "/Scan", "/SCAN", "/SCAN/"]

STICKER_TAGS = {
    "utm_source": ["sticker"],
    "utm_medium": ["print"],
    "utm_campaign": ["stickers-2026"],
}


@pytest.mark.django_db
@pytest.mark.parametrize("path", PATHS)
class TestScanStickerRedirect:
    """Every spelling of the sticker's QR address."""

    def test_redirects_to_the_tagged_homepage(self, client: Client, path: str) -> None:
        """A 302 straight to the target, with no slash hop first."""
        response = client.get(path)

        assert response.status_code == 302
        assert response["Location"] == SCAN_STICKER_TARGET

    def test_is_never_cached(self, client: Client, path: str) -> None:
        """Neither a browser nor Cloudflare may keep the target."""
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


def test_target_names_the_homepage_and_the_campaign() -> None:
    """The homepage and the sticker's three utm tags, nothing else."""
    parts = urlsplit(SCAN_STICKER_TARGET)

    assert parts.path == reverse("public:home")
    assert parse_qs(parts.query) == STICKER_TAGS


def test_is_reversible() -> None:
    """The route is named, so a link to it can be reversed."""
    assert reverse("public:scan_sticker") in ("/scan", "/scan/")


@pytest.mark.django_db
def test_target_renders_the_homepage(client: Client) -> None:
    """The tags alone are not map state, so the homepage renders, not a 301."""
    response = client.get(SCAN_STICKER_TARGET)

    assert response.status_code == 200
    assert "public/home.html" in [t.name for t in response.templates]
