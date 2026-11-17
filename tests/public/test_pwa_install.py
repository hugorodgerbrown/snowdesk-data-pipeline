"""
Server-side tests for the install prompts (SNOW-379; install moments,
SNOW-1513).

The JS decides when a prompt shows (tests/js/test_pwa_install.js and
test_pwa_install_core.js). Here: the markup every page ships hidden, the
copy, the menus' signed-in-only "Install the app" and its CSS gate, and
the installed app's first-launch card, which renders only for a signed-in
reader with the bulletin_alerts flag on.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import AnonymousUser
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


@pytest.mark.django_db
def test_android_install_banner_ships_hidden() -> None:
    """The Android / Chromium banner renders on every page and is hidden."""
    response = Client().get("/")
    body = response.content.decode("utf-8")
    assert 'id="pwa-install-banner"' in body
    # The container carries the `hidden` Tailwind utility until JS
    # strips it.
    assert 'id="pwa-install-banner"\n     role="dialog"' in body or (
        'id="pwa-install-banner"' in body and "hidden fixed bottom-4" in body
    )


@pytest.mark.django_db
def test_ios_install_guide_ships_hidden() -> None:
    """The iOS visual guide renders on every page and is hidden."""
    response = Client().get("/")
    body = response.content.decode("utf-8")
    assert 'id="pwa-install-ios"' in body
    assert "Add Snowdesk to your Home Screen" in body


@pytest.mark.django_db
def test_pwa_install_script_loaded() -> None:
    """The install-prompt JS is loaded on every page."""
    response = Client().get("/")
    body = response.content.decode("utf-8")
    assert "pwa_install.js" in body


@pytest.mark.django_db
def test_install_accept_button_has_expected_id() -> None:
    """The Install CTA carries ``id="pwa-install-accept"`` for JS lookup.

    The JS binds the click handler via ``getElementById`` — a bare
    ``[data-action]`` selector would be fragile because ``_button.html``
    doesn't accept custom data attributes.
    """
    response = Client().get("/")
    body = response.content.decode("utf-8")
    assert 'id="pwa-install-accept"' in body


# ---------------------------------------------------------------------------
# SNOW-1513: install moments — the markup the moments render into, the
# menus' item, its CSS gate, and the installed app's first-launch card.
# ---------------------------------------------------------------------------

_PROMPT = Path(settings.BASE_DIR, "templates/includes/_pwa_install_prompt.html")


class TestInstallPromptCopy:
    """The copy leads with the platform's reason and makes no storage claim."""

    source = _PROMPT.read_text()

    def test_no_either_way(self) -> None:
        """Downloads work the same in the browser; the copy says nothing else."""
        assert "either way" not in self.source

    def test_carries_both_pitches(self) -> None:
        """Alerts on iPhone, the app itself on Android."""
        assert (
            "Snowdesk tells you when the bulletin changes for your places."
            in self.source
        )
        assert (
            "The whole screen for the map, and Map, Today and Saved one tap apart."
            in self.source
        )

    @pytest.mark.django_db
    def test_every_page_ships_the_download_banner_and_nudge_hidden(self) -> None:
        """Both are revealed or cloned by pwa_install.js only."""
        body = Client().get("/").content.decode()
        banner = body.split('id="pwa-install-download"')[1].split(">")[0]
        assert "hidden" in banner
        assert 'id="pwa-install-nudge-template"' in body
        assert 'id="pwa-install-strings-template"' in body

    @pytest.mark.django_db
    def test_the_core_loads_before_the_dom_layer(self) -> None:
        """pwa_install.js reads window.pwaInstallCore."""
        body = Client().get("/").content.decode()
        assert body.index("js/pwa_install_core.js") < body.index("js/pwa_install.js")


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
        """Hidden on desktop by its own class and in the app by app-hidden."""
        client = Client()
        client.force_login(UserFactory.create())
        body = client.get(reverse("public:map")).content.decode()
        avatar = re.search(
            r'<button[^>]*data-testid="account-menu-install"[^>]*>', body, re.S
        )
        assert avatar
        assert 'data-pwa-install="menu"' in avatar.group(0)
        assert "app-hidden" in avatar.group(0)
        assert "pwa-install-phone-only" in avatar.group(0)
        help_item = re.search(
            r'<li class="([^"]*)">\s*<button[^>]*data-testid="map-help-menu-install"',
            body,
        )
        assert help_item
        assert set(help_item.group(1).split()) == {
            "app-hidden",
            "pwa-install-phone-only",
        }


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
