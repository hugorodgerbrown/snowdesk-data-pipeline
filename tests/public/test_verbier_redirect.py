"""
tests/public/test_verbier_redirect.py — the Verbier flier's /verbier redirect.

The printed flier's QR code encodes https://snowdesk.info/verbier (SNOW-1590).
The ``verbier_card_to_home`` switch picks where it lands (SNOW-1623): the
homepage when on, the map flown to Verbier when off. Either way it carries
the flier's utm tags for fivebar, matches any capitalisation, and stays a
temporary, uncached redirect so its target can change after the cards are
printed.
"""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from django.test import Client
from django.urls import Resolver404, resolve, reverse
from waffle.testutils import override_switch

from apps.public.views import (
    VERBIER_CARD_SWITCH,
    VERBIER_FLIER_HOME_TARGET,
    VERBIER_FLIER_TARGET,
)

PATHS = ["/verbier", "/verbier/", "/Verbier", "/Verbier/", "/VERBIER"]

FLIER_TAGS = {
    "utm_source": ["flier"],
    "utm_medium": ["print"],
    "utm_campaign": ["verbier-2026"],
}


@pytest.mark.django_db
@pytest.mark.parametrize("path", PATHS)
class TestVerbierFlierRedirect:
    """Every spelling of the QR address, with the switch either way."""

    def test_switch_on_redirects_to_the_homepage(
        self, client: Client, path: str
    ) -> None:
        """On: a 302 straight to the tagged homepage."""
        with override_switch(VERBIER_CARD_SWITCH, active=True):
            response = client.get(path)

        assert response.status_code == 302
        assert response["Location"] == VERBIER_FLIER_HOME_TARGET

    def test_switch_off_redirects_to_the_map(self, client: Client, path: str) -> None:
        """Off: a 302 straight to the tagged map URL, with no slash hop first."""
        with override_switch(VERBIER_CARD_SWITCH, active=False):
            response = client.get(path)

        assert response.status_code == 302
        assert response["Location"] == VERBIER_FLIER_TARGET

    def test_is_never_cached(self, client: Client, path: str) -> None:
        """Neither a browser nor Cloudflare may keep the target."""
        response = client.get(path)

        cache_control = response["Cache-Control"]
        assert "no-cache" in cache_control
        assert "no-store" in cache_control


@pytest.mark.parametrize("path", ["/verbierx/", "/xverbier/"])
def test_a_lookalike_path_is_not_the_flier(path: str) -> None:
    """Only the word itself is the flier's route; a longer slug falls through."""
    try:
        url_name = resolve(path).url_name
    except Resolver404:
        url_name = None
    assert url_name != "verbier_flier"


class TestVerbierFlierTargets:
    """What the redirect points at."""

    def test_map_target_names_the_map_the_resort_and_the_campaign(self) -> None:
        """The map page, the verbier resort, and the flier's three utm tags."""
        parts = urlsplit(VERBIER_FLIER_TARGET)

        assert parts.path == reverse("public:map")
        assert resolve(parts.path).url_name == "map"
        assert parse_qs(parts.query) == {"resort": ["verbier"], **FLIER_TAGS}

    def test_home_target_names_the_homepage_and_the_campaign(self) -> None:
        """The homepage and the flier's three utm tags, nothing else."""
        parts = urlsplit(VERBIER_FLIER_HOME_TARGET)

        assert parts.path == reverse("public:home")
        assert parse_qs(parts.query) == FLIER_TAGS

    def test_is_reversible(self) -> None:
        """The route is named, so a link to it can be reversed."""
        assert reverse("public:verbier_flier") in ("/verbier", "/verbier/")


@pytest.mark.django_db
def test_home_target_renders_the_homepage(client: Client) -> None:
    """The tags alone are not map state, so the homepage renders, not a 301."""
    response = client.get(VERBIER_FLIER_HOME_TARGET)

    assert response.status_code == 200
    assert "public/home.html" in [t.name for t in response.templates]


def test_the_switch_is_seeded_on() -> None:
    """The manifest creates the switch on its first deploy, sending cards home."""
    manifest = (
        Path(__file__).resolve().parents[2] / "apps/core/fixtures/waffle_switches.json"
    )
    switches = {s["name"]: s for s in json.loads(manifest.read_text())["switches"]}

    assert switches[VERBIER_CARD_SWITCH]["active"] is True
