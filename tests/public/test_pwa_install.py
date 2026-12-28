"""
Server-side tests for the install card (SNOW-379; install moments,
SNOW-1513; one card, SNOW-1589).

The JS decides when the card shows and which foot it shows
(tests/js/test_pwa_install.js and test_pwa_install_core.js). Here: the
card every page ships hidden, its copy, the menus' signed-in-only "Install the app" and its CSS gate, and
the installed app's first-launch card, which renders only for a signed-in
reader with the bulletin_alerts flag on.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
from django.template.loader import render_to_string
from django.test import Client, RequestFactory
from django.urls import reverse
from waffle.testutils import override_flag

from apps.public.context_processors import pwa_first_launch
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    MicroRegionFactory,
    UserFactory,
)


def _card(body: str) -> str:
    """The live install card's markup, from its id on.

    Args:
        body: A rendered page.

    Returns:
        The page from ``id="pwa-install-card"`` on.

    """
    # Partitioned, not split: the card's data-testid repeats the id string.
    return body.partition(' id="pwa-install-card"')[2]


@pytest.mark.django_db
class TestInstallCard:
    """One "Install Snowdesk" card for every install moment (SNOW-1589)."""

    def test_says_why_it_is_here_only_when_told_to(self) -> None:
        """SNOW-1767: the reasons ship hidden, the saves one with Sign in."""
        card = _card(Client().get("/").content.decode())
        for why, words in (
            ("download", "Downloads need the installed app."),
            ("download-guest", "and a free account. Sign in or create one"),
            ("saves", "Your saves stay in this browser. Sign in before"),
        ):
            part = card.partition(f'data-pwa-install-why="{why}"')[2]
            assert " hidden" in part.split(">", 1)[0].replace("\n", " ")
            assert words in part.partition("data-pwa-install")[0]
        assert 'id="pwa-install-signin"' in card

    def test_ships_hidden_on_every_page(self) -> None:
        """pwa_install.js reveals it; the server never shows it."""
        body = Client().get("/").content.decode()
        opening = _card(body).split(">", 1)[0]
        assert "hidden fixed bottom-4" in opening
        assert "data-overlay" in opening
        assert "Install Snowdesk" in body

    def test_says_the_three_things_the_app_adds(self) -> None:
        """Alerts, offline and the Home Screen, the same on every phone."""
        body = Client().get("/").content.decode()
        for line in (
            "Bulletin alerts",
            "Push alerts direct to your phone",
            "Works offline",
            "Download map data before heading out",
            "On your Home Screen",
            "App shortcut installed",
        ):
            assert line in body

    def test_ships_all_three_feet_hidden(self) -> None:
        """The module shows the one foot that fits the browser."""
        card = _card(Client().get("/").content.decode())
        for foot in ("ios", "prompt", "generic"):
            tag = re.search(rf'<[a-z]+\s+data-pwa-install-foot="{foot}"[^>]*>', card)
            assert tag, foot
            assert re.search(r"\shidden[\s>]", tag.group(0)), foot
        assert "Add to Home Screen" in card

    def test_install_button_has_expected_id(self) -> None:
        """The prompt foot's Install button is found by ``#pwa-install-accept``."""
        body = Client().get("/").content.decode()
        assert 'id="pwa-install-accept"' in body

    def test_the_old_prompts_are_gone(self) -> None:
        """The banner, the iOS guide, the download banner and the nudge."""
        body = Client().get("/").content.decode()
        for gone in (
            'id="pwa-install-banner"',
            'id="pwa-install-ios"',
            'id="pwa-install-download"',
            'id="pwa-install-nudge-template"',
            'id="pwa-install-strings-template"',
            "data-pwa-install-slot",
        ):
            assert gone not in body
        nudge = Path(settings.BASE_DIR, "templates/includes/_pwa_install_nudge.html")
        assert not nudge.exists()

    def test_script_loaded_core_first(self) -> None:
        """pwa_install.js reads window.pwaInstallCore."""
        body = Client().get("/").content.decode()
        assert body.index("js/pwa_install_core.js") < body.index("js/pwa_install.js")


@pytest.mark.parametrize("foot", ["ios", "prompt", "generic"])
def test_component_library_variant_shows_only_its_foot(foot: str) -> None:
    """The library renders the card shown, with one foot and no live ids."""
    html = render_to_string(
        "includes/_pwa_install_card.html", {"static": True, "foot": foot}
    )
    assert ' id="pwa-install-card"' not in html
    assert 'id="pwa-install-accept"' not in html
    assert "data-overlay" not in html
    for other in ("ios", "prompt", "generic"):
        tag = re.search(rf'<[a-z]+\s+data-pwa-install-foot="{other}"[^>]*>', html)
        assert tag, other
        shown = not re.search(r"\shidden[\s>]", tag.group(0))
        assert shown is (other == foot), other


@pytest.mark.django_db
class TestInstallMenuItem:
    """The avatar and "?" menus' "Install the app", signed in only."""

    def test_absent_for_a_signed_out_reader(self) -> None:
        """No markup at all, so a signed-out phone is never offered it."""
        body = Client().get(reverse("public:map")).content.decode()
        assert 'data-testid="account-menu-install"' not in body
        assert 'data-testid="map-help-menu-install"' not in body
        assert 'data-pwa-install="menu"' not in body

    def test_present_and_gated_for_a_signed_in_reader(self) -> None:
        """Hidden on desktop by its own class and in the app by installed-hidden."""
        client = Client()
        client.force_login(UserFactory.create())
        body = client.get(reverse("public:map")).content.decode()
        avatar = re.search(
            r'<button[^>]*data-testid="account-menu-install"[^>]*>', body, re.S
        )
        assert avatar
        assert 'data-pwa-install="menu"' in avatar.group(0)
        assert "installed-hidden" in avatar.group(0)
        assert "app-hidden" not in avatar.group(0)
        assert "pwa-install-phone-only" in avatar.group(0)
        help_item = re.search(
            r'<p class="([^"]*)">[^<]*<button[^>]*data-testid="map-help-menu-install"',
            body,
        )
        assert help_item
        assert {"installed-hidden", "pwa-install-phone-only"} <= set(
            help_item.group(1).split()
        )


class TestPhoneOnlyGate:
    """`.pwa-install-phone-only` hides at the tab bar's 640px line and up."""

    main = Path(settings.BASE_DIR, "src/css/main.css").read_text()

    def test_hidden_at_640_and_up(self) -> None:
        """One rule, inside a min-width: 640px block."""
        block = re.search(
            r"@media \(min-width: 640px\) \{\s*\.pwa-install-phone-only\s*\{"
            r"\s*display:\s*none !important;",
            self.main,
        )
        assert block
        assert self.main.count(".pwa-install-phone-only {") == 1


@pytest.mark.django_db
class TestFirstLaunchCard:
    """The installed app's "Turn on alerts?" card (SNOW-1513)."""

    def test_absent_for_a_signed_out_reader(self) -> None:
        """No sign-in, no alerts to offer."""
        with override_flag("bulletin_alerts", active=True):
            body = Client().get("/").content.decode()
        assert 'id="pwa-first-launch"' not in body
        assert "js/alerts_optin.js" not in body

    def test_absent_with_the_flag_off(self) -> None:
        """Alerts are behind the flag; so is the card that offers them."""
        client = Client()
        client.force_login(UserFactory.create())
        with override_flag("bulletin_alerts", active=False):
            body = client.get("/").content.decode()
        assert 'id="pwa-first-launch"' not in body

    def test_renders_hidden_with_its_scripts_for_a_flagged_reader(self) -> None:
        """Shipped hidden: pwa_install.js decides it is the first launch."""
        client = Client()
        client.force_login(UserFactory.create())
        with override_flag("bulletin_alerts", active=True):
            body = client.get("/").content.decode()
        card = body.split('id="pwa-first-launch"')[1].split(">")[0]
        assert "hidden" in card
        assert "Turn on alerts?" in body
        assert 'id="pwa-first-launch-accept"' in body
        assert 'name="vapid-public-key"' in body
        assert body.index("js/alerts_optin.js") < body.index("js/pwa_install.js")

    def test_counts_places_with_alerts_on_and_off(self) -> None:
        """Every place the reader follows, switch on or off."""
        user = UserFactory.create()
        FavouriteFactory.create(
            user=user, region=MicroRegionFactory.create(), region_pin=True, alerts=True
        )
        FavouriteFactory.create(
            user=user, region=MicroRegionFactory.create(), region_pin=True, alerts=False
        )
        client = Client()
        client.force_login(user)
        with override_flag("bulletin_alerts", active=True):
            body = client.get("/").content.decode()
        assert "You follow 2 places." in body

    def test_settings_page_loads_the_opt_in_once(self) -> None:
        """base.html carries it, so settings.html leaves its own copy out."""
        account = AccountFactory.create()
        client = Client()
        client.force_login(account.user)
        with override_flag("bulletin_alerts", active=True):
            body = client.get(reverse("accounts:settings")).content.decode()
        assert body.count("js/alerts_optin.js") == 1
        assert body.count('name="vapid-public-key"') == 1


@pytest.mark.django_db
class TestFirstLaunchQueryCost:
    """The first-launch context costs an anonymous request nothing."""

    def test_anonymous_request_runs_no_query(
        self, django_assert_num_queries: object
    ) -> None:
        """is_authenticated is checked before the flag and account_places."""
        request = RequestFactory().get("/")
        request.user = AnonymousUser()
        context = pwa_first_launch(request)
        with django_assert_num_queries(0):  # type: ignore[operator]
            assert not dict(context["PWA_FIRST_LAUNCH"])
