"""
tests/public/test_verbier_redirect.py — the Verbier flier's /verbier redirect (SNOW-1590).

The printed flier's QR code encodes https://snowdesk.info/verbier. It must
land on the map flown to Verbier, carry the flier's utm tags for fivebar,
and stay a temporary, uncached redirect so its target can change after the
cards are printed.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import resolve, reverse

from apps.public.urls import VERBIER_FLIER_TARGET


@pytest.mark.django_db
@pytest.mark.parametrize("path", ["/verbier", "/verbier/"])
class TestVerbierFlierRedirect:
    """Both spellings of the QR address."""

    def test_is_a_temporary_redirect_to_the_map(
        self, client: Client, path: str
    ) -> None:
        """A 302, straight to the tagged map URL, with no slash hop first."""
        response = client.get(path)

        assert response.status_code == 302
        assert response["Location"] == VERBIER_FLIER_TARGET

    def test_is_never_cached(self, client: Client, path: str) -> None:
        """Neither a browser nor Cloudflare may keep the target."""
        response = client.get(path)

        cache_control = response["Cache-Control"]
        assert "no-cache" in cache_control
        assert "no-store" in cache_control


class TestVerbierFlierTarget:
    """What the redirect points at."""

    def test_names_the_map_the_resort_and_the_campaign(self) -> None:
        """The map page, the verbier resort, and the flier's three utm tags."""
        parts = urlsplit(VERBIER_FLIER_TARGET)

        assert parts.path == reverse("public:map")
        assert resolve(parts.path).url_name == "map"
        assert parse_qs(parts.query) == {
            "resort": ["verbier"],
            "utm_source": ["flier"],
            "utm_medium": ["print"],
            "utm_campaign": ["verbier-2026"],
        }

    def test_is_reversible(self) -> None:
        """The route is named, so a link to it can be reversed."""
        assert reverse("public:verbier_flier") in ("/verbier", "/verbier/")
