"""
tests/public/test_app_tabbar.py — the installed phone app's tab bar (SNOW-1476;
Today out in SNOW-1479, back as a link to the Today page on 15 Nov 2026, the
Today card over the map since SNOW-1507).

Covers:
  - The bar renders on pages that extend public/base.html, signed in and
    signed out, with its four tabs: Map, Today, Saved, Help.
  - On the map the four tabs are buttons, Today's opening the Today card;
    elsewhere Today, Saved and Help are links to /map/?panel=….
  - The tab lit on load: Today on the Today page, Help on the help and
    legal pages, none on an account page (the header's avatar menu leads there), Map everywhere
    else.
  - The header keeps its avatar menu, as on the web (Hugo, 8 Nov 2026).
  - On the map the Help tab's "?" menu carries the Map key and the legal
    line, only in the installed app (`app-only`); the layers menu's
    Downloaded areas row opens the downloads sheet; the Saved tabs
    (five icons) and a + roundel head each of the five Saved sheets,
    `app-only`, and each + carries its tab's hook — Trips' + a picker of
    the reader's routes, with its strings and item template; nothing in a
    Saved sheet is `app-hidden` (SNOW-1486); the Today tab carries the
    alert dot.
  - The Today page loads today_seen.js for a signed-in reader, which
    clears the dot. (The avatar menu's Today, `app-hidden` now, is in
    tests/public/test_nav_partial.py.)
  - The CSS gate: the bar and the hidden chrome are drawn only under
    ``(max-width: 639.98px)`` with ``<html data-app-bar>`` (SNOW-1768), and
    `.app-hidden` hides only inside it. The Saved sheets' and the "?" menu's
    card, heights and fit rule sit in the phone query every phone shares,
    not in the gate (SNOW-1486). No browser here runs standalone, so the
    stylesheets are read as text.
  - Behind the ``phone_tabs`` flag (SNOW-1754), the bar by subject in its
    place: five tabs in order, buttons on the map and links to
    /map/?tab=… elsewhere, ``<html data-phone-tabs>``, and what the gate
    then hides and gives back. Its panels are in tests/map/test_map_page.py.
  - Behind ``desktop_tabs`` (SNOW-1774), the same bar as the map's sidebar.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template import Context, Template
from django.test import Client, RequestFactory
from django.urls import reverse
from waffle.testutils import override_flag

from tests.factories import (
    MicroRegionFactory,
    ResortFactory,
    TripFactory,
    UserFactory,
)

GATE = "@media (max-width: 639.98px)"
# Who gets the bar, beside the width. The rules under it wear it at no
# specificity, so `_gated_blocks` can leave it out of what it returns.
BAR = ":where([data-app-bar])"
TABS = ("map", "today", "saved", "help")
SAVED_SHEETS = {
    "places": "favourite-list-template",
    "routes": "route-list-template",
    "trips": "trips-sheet-template",
    "observations": "report-list-template",
    # SNOW-1518: Downloads, the fifth Saved tab.
    "downloads": "map-downloads-body-template",
}
FIVE_TABS = ["places", "routes", "trips", "observations", "downloads"]


def _template(content: str, template_id: str) -> str:
    """Return the body of the ``<template id=…>`` element in ``content``."""
    opener = f'<template id="{template_id}">'
    start = content.index(opener) + len(opener)
    return content[start : content.index("</template>", start)]


def _bar(content: str) -> str:
    """Return the tab bar's markup from a page."""
    match = re.search(
        r'<div\s+role="navigation".*?data-testid="app-tabbar".*?</div>', content, re.S
    )
    assert match, "no tab bar on the page"
    return match.group(0)


def _lit(bar: str) -> list[str]:
    """Return the tabs marked aria-current in the bar."""
    tabs = re.findall(r"<(?:a|button)\b[^>]*>", bar)
    return [
        re.search(r'data-app-tab="(\w+)"', tag).group(1)  # type: ignore[union-attr]
        for tag in tabs
        if 'aria-current="page"' in tag
    ]


def _gated_source(css: str) -> list[str]:
    """Return every block under the bar's gate, as the stylesheet spells it.

    The map has other rules at the gate's width; the bar's name ``BAR``.
    """
    out = []
    for match in re.finditer(re.escape(GATE) + r"\s*\{", css):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        if BAR in css[match.end() : i - 1]:
            out.append(css[match.end() : i - 1])
    return out


def _gated_blocks(css: str) -> str:
    """Return the text of every block under the bar's gate, without ``BAR``."""
    return "\n".join(
        re.sub(rf"(?<!\S){re.escape(BAR)} ", "", block).replace(BAR, "")
        for block in _gated_source(css)
    )


def _representative_urls(user: object) -> dict[str, str]:
    """Return the pages the bar must reach, one of each kind."""
    region = MicroRegionFactory.create()
    return {
        "home": reverse("public:home"),
        "map": reverse("public:map"),
        "bulletin": region.get_absolute_url(),
        "resort": ResortFactory.create(region=region).get_absolute_url(),
        "trip": reverse(
            "trips:detail", kwargs={"uuid": TripFactory.create(created_by=user).uuid}
        ),
        "settings": reverse("accounts:settings"),
        "help": reverse("public:help"),
        "privacy": reverse("public:privacy"),
        "resorts": reverse("public:resorts"),
        "today": reverse("public:today"),
        "today_as_of": reverse("public:today_as_of", kwargs={"day": "2026-11-14"}),
    }


EXPECTED_LIT = {
    "home": "map",
    "map": "map",
    "bulletin": "map",
    "resort": "map",
    "trip": "map",
    "settings": "",
    "help": "help",
    "privacy": "help",
    "resorts": "map",
    "today": "today",
    "today_as_of": "today",
}


@pytest.mark.django_db
@pytest.mark.parametrize("signed_in", [True, False], ids=["signed-in", "signed-out"])
def test_every_kind_of_page_carries_the_bar(client: Client, signed_in: bool) -> None:
    """A page that stops extending public/base.html loses the bar and fails."""
    user = UserFactory.create()
    if signed_in:
        client.force_login(user)
    for kind, url in _representative_urls(user).items():
        response = client.get(url, follow=True)
        if response.status_code != 200:
            # Signed out, the settings and trip pages send a visitor to sign
            # in, which is a page of its own and carries the bar too.
            assert not signed_in and kind in {"settings", "trip"}, (kind, url)
            continue
        bar = _bar(response.content.decode())
        for tab in TABS:
            assert f'data-app-tab="{tab}"' in bar, kind
        if signed_in or kind not in {"settings", "trip"}:
            expected = [EXPECTED_LIT[kind]] if EXPECTED_LIT[kind] else []
            assert _lit(bar) == expected, kind


@pytest.mark.django_db
class TestOnEveryPage:
    """The bar on pages off the map: links, and which tab is lit."""

    def test_signed_out_every_tab_is_a_link(self, client: Client) -> None:
        bar = _bar(client.get(reverse("public:resorts")).content.decode())

        tabs = re.findall(
            r'<a\s+href="[^"]+"\s+class="app-tab"\s+data-app-tab="(\w+)"', bar
        )
        assert tabs == list(TABS)
        assert "<button" not in bar
        assert 'href="/map/?panel=today"' in bar
        assert f'href="{reverse("public:today")}"' not in bar
        assert 'href="/map/?panel=saved"' in bar
        assert 'href="/map/?panel=help"' in bar
        assert _lit(bar) == ["map"]

    @pytest.mark.parametrize(
        "name", ["public:help", "public:privacy", "public:colophon"]
    )
    def test_help_is_lit_on_help_and_legal_pages(
        self, client: Client, name: str
    ) -> None:
        assert _lit(_bar(client.get(reverse(name)).content.decode())) == ["help"]

    def test_today_is_lit_on_the_today_page_signed_out_too(
        self, client: Client
    ) -> None:
        bar = _bar(client.get(reverse("public:today")).content.decode())

        assert _lit(bar) == ["today"]

    def test_nothing_is_lit_on_an_account_page(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        bar = _bar(client.get(reverse("accounts:settings")).content.decode())

        assert _lit(bar) == []

    @pytest.mark.parametrize("name", ["public:resorts", "public:map"])
    def test_taps_are_counted_wherever_the_bar_is(
        self, client: Client, name: str
    ) -> None:
        """SNOW-1758: the tap counter loads once, from the bundle on the map."""
        content = client.get(reverse(name)).content.decode()

        assert content.count("js/app_tab_taps") == 1

    def test_the_header_keeps_the_avatar_menu(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:resorts")).content.decode()

        assert "data-subscriber-menu" in content
        assert "account-menu-offline-areas" not in content

    def test_the_today_page_marks_alerts_seen_for_a_signed_in_reader(
        self, client: Client
    ) -> None:
        """today_seen.js clears the dot; a visitor has no alerts to clear."""
        signed_out = client.get(reverse("public:today")).content.decode()
        client.force_login(UserFactory.create())

        signed_in = client.get(reverse("public:today")).content.decode()

        assert "js/today_seen" not in signed_out
        assert "js/today_seen" in signed_in


@pytest.mark.django_db
class TestOnTheMap:
    """On the map the tabs are buttons, and the panels they open are there."""

    def test_every_tab_is_a_button_on_the_map(self, client: Client) -> None:
        """SNOW-1507: Today opens the Today card in place, as Saved and Help do."""
        bar = _bar(client.get(reverse("public:map")).content.decode())

        assert "data-app-tabbar-on-map" in bar
        order = re.findall(r'<(a|button)\b[^>]*data-app-tab="(\w+)"', bar)
        assert order == [
            ("button", "map"),
            ("button", "today"),
            ("button", "saved"),
            ("button", "help"),
        ]
        assert "<a " not in bar
        assert _lit(bar) == ["map"]

    def test_each_tab_button_carries_an_id_for_help_mode(self, client: Client) -> None:
        """SNOW-1525: help mode names a control by its id, so each tab has one."""
        bar = _bar(client.get(reverse("public:map")).content.decode())

        ids = re.findall(r'<button\b[^>]*\bid="([\w-]+)"[^>]*data-app-tab="(\w+)"', bar)
        assert ids == [(f"app-tab-{tab}", tab) for tab in TABS]

    def test_off_the_map_the_links_carry_no_ids(self, client: Client) -> None:
        """There is no help mode off the map, and nothing else reads them."""
        bar = _bar(client.get(reverse("public:resorts")).content.decode())

        assert 'id="app-tab-' not in bar

    @pytest.mark.parametrize("signed_in", [True, False])
    def test_the_today_card_is_on_the_map_for_every_reader(
        self, client: Client, signed_in: bool
    ) -> None:
        """The tab's card renders signed out too: it holds the sign-in prompt."""
        if signed_in:
            client.force_login(UserFactory.create())
        content = client.get(reverse("public:map")).content.decode()

        assert 'id="today-sheet"' in content
        assert 'id="today-sheet-template"' in content
        assert reverse("public:today_sheet_partial") in content

    def test_the_today_tab_carries_the_alert_dot(self, client: Client) -> None:
        bar = _bar(client.get(reverse("public:map")).content.decode())

        today = re.search(r'data-app-tab="today".*?</button>', bar, re.S)
        assert today and "data-app-tab-dot" in today.group(0)
        assert bar.count("data-app-tab-dot") == 1

    def test_the_help_menu_gains_the_map_key_and_legal_line_for_the_app(
        self, client: Client
    ) -> None:
        content = client.get(reverse("public:map")).content.decode()

        menu = content[content.index('id="map-help-menu"') :]
        key = re.search(
            r'<li class="app-only">\s*<button[^>]*data-help-menu="key"', menu
        )
        assert key, "no app-only Map key item in the help menu"
        legal = re.search(
            r'<div class="app-only[^"]*"[^>]*data-testid="map-help-menu-legal"', menu
        )
        assert legal, "no app-only legal line in the help menu"
        line = menu[legal.end() :]
        line = line[: line.index("</div>")]
        assert reverse("public:help") not in line
        assert reverse("public:terms_of_service") in line

    def test_downloaded_areas_is_one_row_that_opens_the_sheet(
        self, client: Client
    ) -> None:
        """One row: its left half opens the downloads sheet, its switch shows them."""
        content = client.get(reverse("public:map")).content.decode()

        rows = re.findall(
            r'<li role="none" class="basemap-menu-layer">\s*<button[^>]*'
            r"data-downloads-open.*?</li>",
            content,
            re.S,
        )
        assert rows
        for row in rows:
            assert 'data-overlay-key="downloads"' in row
        assert content.count('data-overlay-key="downloads"') == len(rows)
        assert "Offline areas" not in content

    def test_the_site_footer_keeps_help(self, client: Client) -> None:
        content = client.get(reverse("public:help")).content.decode()

        footer = content[content.index('data-testid="site-footer"') :]
        assert f'href="{reverse("public:help")}"' in footer

    def test_each_saved_sheet_carries_the_five_tabs_on_its_own(
        self, client: Client
    ) -> None:
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        for current, template_id in SAVED_SHEETS.items():
            body = _template(content, template_id)
            [row] = re.findall(
                r"<fieldset[^>]*data-saved-tabs.*?</fieldset>", body, re.S
            )
            # SNOW-1481: on every screen, not only in the app.
            assert "app-only" not in row, current
            values = re.findall(r'name="saved-tab"\s+value="(\w+)"', row)
            assert values == FIVE_TABS
            checked = re.findall(r'value="(\w+)"\s+class="peer sr-only"\s+checked', row)
            assert checked == [current]

    def test_the_tabs_are_icons_and_the_title_names_the_tab(
        self, client: Client
    ) -> None:
        """Every tab's name is `sr-only`; the title says which is on show.

        Hugo, 18 Nov 2026: the checked tab used to show its name and hide
        it again on a row short of room (SNOW-1518), so Observations and
        Downloads lost theirs. Now every tab is its icon, each name is the
        radio's accessible name, and the sheet's title reads "Saved – Places".
        """
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        titles = {
            "places": "Places",
            "routes": "Routes",
            "trips": "Trips",
            "observations": "Observations",
            "downloads": "Downloads",
        }
        for current, template_id in SAVED_SHEETS.items():
            body = _template(content, template_id)
            [row] = re.findall(
                r"<fieldset[^>]*data-saved-tabs.*?</fieldset>", body, re.S
            )
            names = re.findall(
                r'<span class="([^"]*)" data-segmented-label>[^<]+</span>', row
            )
            assert names == ["sr-only"] * 5, current
            assert "not-sr-only" not in row, current
            assert re.search(
                rf">\s*Saved – {titles[current]}\s*<", body.split(row)[0]
            ), current

    def test_every_tab_keeps_its_name_for_a_screen_reader(self, client: Client) -> None:
        """Each of the five options carries its name, hidden but read out."""
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        for current, template_id in SAVED_SHEETS.items():
            body = _template(content, template_id)
            [row] = re.findall(
                r"<fieldset[^>]*data-saved-tabs.*?</fieldset>", body, re.S
            )
            assert row.count("data-saved-tabs-track") == 1, current
            assert row.count("data-segmented-label") == 5, current

    def test_a_signed_out_reader_gets_all_five_tabs(self, client: Client) -> None:
        """SNOW-1518: a visitor sees Places to Downloads, Trips included."""
        content = client.get(reverse("public:map")).content.decode()

        rows = re.findall(r"<fieldset[^>]*data-saved-tabs.*?</fieldset>", content, re.S)
        assert len(rows) == len(SAVED_SHEETS)
        for row in rows:
            values = re.findall(r'name="saved-tab"\s+value="(\w+)"', row)
            assert values == FIVE_TABS

    def test_the_header_is_saved_over_the_tabs_and_plus(self, client: Client) -> None:
        """Context line and section label hidden; the star, "Saved" and × shown.

        SNOW-1518: one header on every screen and in the app, the star and
        "Saved" beside the ×, with nothing `app-hidden` or `sm:hidden`.
        Downloads has no section label: its group headings are its own.
        """
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        for current, template_id in SAVED_SHEETS.items():
            body = _template(content, template_id)
            assert "Saved items" not in body, current
            assert re.search(r">\s*Saved – \w+\s*</span>", body), current
            close = re.search(r'<button[^>]*data-action="dismiss"[^>]*>', body, re.S)
            assert close, current
            assert "sm:hidden" not in close.group(0), current
            assert "app-hidden" not in body, current
            assert re.search(r'<p hidden class="-mt-1.5 px-2', body), current
            if current != "downloads":
                assert re.search(r'class="[^"]*hidden pb-1 font-medium', body), current

    def test_each_tabs_plus_carries_its_hook(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        def plus(template_id: str) -> str:
            body = _template(content, template_id)
            match = re.search(
                r'<button[^>]*data-testid="saved-add-roundel"[^>]*>', body, re.S
            )
            assert match, template_id
            assert "app-only" not in match.group(0)
            return match.group(0)

        assert "data-panel-add" in plus(SAVED_SHEETS["places"])
        assert "data-panel-add" in plus(SAVED_SHEETS["observations"])
        # Routes without route drawing: the + uploads, as the foot's button.
        assert "data-panel-add" in plus(SAVED_SHEETS["routes"])
        # SNOW-1518: Downloads' + frames a custom area, as its foot's does.
        assert "data-panel-add" in plus(SAVED_SHEETS["downloads"])

    def test_trips_plus_is_a_picker_of_the_readers_routes(self, client: Client) -> None:
        """A + named "Plan a trip" opens "Plan a trip from", on every screen."""
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        body = _template(content, SAVED_SHEETS["trips"])
        assert 'data-testid="saved-add-roundel"' not in body
        assert "data-saved-go" not in body
        trigger = re.search(
            r'<button[^>]*id="trip-route-picker-trigger"[^>]*>', body, re.S
        )
        assert trigger
        assert "app-only" not in trigger.group(0)
        assert 'aria-label="Plan a trip"' in trigger.group(0)
        assert 'aria-haspopup="menu"' in trigger.group(0)
        assert "Plan a trip from" in body
        slot = re.search(r"<li[^>]*data-trip-route-picker-items[^>]*>", body, re.S)
        assert slot
        assert f'data-routes-url="{reverse("routes:geojson")}"' in slot.group(0)
        assert f'data-trip-new-url="{reverse("trips:new")}"' in slot.group(0)

    def test_trips_picker_strings_and_item_are_on_the_page(
        self, client: Client
    ) -> None:
        """trips_panel.js reads its copy and clones each route from here."""
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        strings = _template(content, "trips-strings-template")
        assert re.search(r'data-string="picker-empty">Add a route first<', strings)
        assert re.search(
            r'data-string="picker-error">Your routes couldn(\'|&#x27;)t be loaded\.<',
            strings,
        )
        assert 'data-string="picker-untitled">Untitled route<' in strings
        assert 'data-string="meta-km">%(km)skm<' in strings
        assert re.search(
            r'data-string="meta-ascent">%\(km\)skm · %\(ascent\)sm ↑<', strings
        )
        item = _template(content, "trips-route-picker-item-template")
        assert re.search(r'<a\s+role="menuitem"\s+data-trip-route-picker-item', item)
        assert "data-trip-route-picker-name" in item
        assert "data-trip-route-picker-meta" in item
        assert "text-label font-semibold text-text-1" in item
        assert "text-sm text-text-3" in item

    def test_routes_plus_is_the_add_menu_with_route_drawing(
        self, client: Client
    ) -> None:
        """The patch's Find / Create / Upload menu, shown everywhere."""
        client.force_login(UserFactory.create())

        with override_flag("route_drawing", active=True):
            content = client.get(reverse("public:map")).content.decode()

        body = _template(content, SAVED_SHEETS["routes"])
        assert 'id="route-add-menu-trigger"' in body
        assert 'data-testid="saved-add-roundel"' not in body

    def test_the_foot_add_button_is_hidden(self, client: Client) -> None:
        """The header's + adds, so the foot holding only the button is hidden."""
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        for template_id in (SAVED_SHEETS["places"], SAVED_SHEETS["observations"]):
            body = _template(content, template_id)
            foot = re.search(r"<div\s+data-panel-foot[^>]*>", body, re.S)
            assert foot, template_id
            assert re.search(r"\bhidden\b", foot.group(0)), template_id
            assert "app-hidden" not in foot.group(0), template_id

    def test_the_trips_sheet_renders_for_every_reader(self, client: Client) -> None:
        """SNOW-1518: signed out, Trips is a sign-in prompt and lists nothing."""
        content = client.get(reverse("public:map")).content.decode()
        body = _template(content, SAVED_SHEETS["trips"])
        rows = re.search(r"<div\s+data-trips-rows[^>]*>", body, re.S)
        assert rows
        assert 'data-trips-eligible="false"' in rows.group(0)
        assert f'data-signin-url="{reverse("accounts:sign_in")}"' in rows.group(0)
        strings = _template(content, "trips-strings-template")
        assert re.search(
            r'data-string="signin-prompt"\s*>'
            r"A trip is a day you share with other people, so it needs an account\.<",
            strings,
        )
        assert 'data-string="signin-cta">Sign in<' in strings
        client.force_login(UserFactory.create())
        content = client.get(reverse("public:map")).content.decode()
        assert 'id="trips-sheet"' in content
        assert reverse("trips:panel_list") in content
        rows = re.search(
            r"<div\s+data-trips-rows[^>]*>",
            _template(content, SAVED_SHEETS["trips"]),
            re.S,
        )
        assert rows
        assert 'data-trips-eligible="true"' in rows.group(0)

    def test_the_script_is_in_the_map_bundle(self) -> None:
        bundle = Path(
            settings.BASE_DIR, "static/js/bundles/map_surfaces.txt"
        ).read_text()
        assert "app_tabbar.js" in bundle
        assert "trips_panel.js" in bundle
        assert bundle.index("trips_panel.js") < bundle.index("app_tabbar.js")
        # SNOW-1481: Saved after the five sheets, before the bar that calls it.
        scripts = [
            line.strip()
            for line in bundle.splitlines()
            if line.strip() and not line.startswith("#")
        ]
        saved = scripts.index("saved_panel.js")
        for sheet_script in (
            "favourites.js",
            "routes.js",
            "trips_panel.js",
            "report.js",
            "map_downloads_manager.js",
        ):
            assert scripts.index(sheet_script) < saved
        # SNOW-1520: the rail's flyout sits between, after the Saved it asks.
        assert scripts.index("saved_flyout.js") == saved + 1
        assert saved == scripts.index("app_tabbar.js") - 2
        # SNOW-1754: the core before the bar that reads it.
        assert scripts.index("phone_tabs_core.js") < scripts.index("phone_tabs.js")


class TestTheStateTag:
    """``{% app_tabbar_state %}`` without a resolved request."""

    def test_a_bare_render_is_map_off_the_map(self) -> None:
        out = Template(
            "{% load app_tabbar %}{% app_tabbar_state as s %}{{ s.active }} {{ s.on_map }}"
        ).render(Context({"request": RequestFactory().get("/anything/")}))
        assert out == "map False"

    def test_no_request_is_map_off_the_map(self) -> None:
        out = Template(
            "{% load app_tabbar %}{% app_tabbar_state as s %}{{ s.active }} {{ s.on_map }}"
        ).render(Context({}))
        assert out == "map False"


class TestTheGate:
    """Drawn only in the installed app on a phone."""

    main = Path(settings.BASE_DIR, "src/css/main.css").read_text()
    map_css = Path(settings.BASE_DIR, "static/css/map.css").read_text()

    def test_the_bar_is_hidden_outside_the_gate(self) -> None:
        assert re.search(r"^\.app-tabbar\s*\{\s*display:\s*none", self.main, re.M)
        assert ".app-saved-chips" not in self.main

    def test_app_hidden_hides_only_inside_the_gate(self) -> None:
        """The reverse of `.app-only` (SNOW-1479)."""
        gated = _gated_blocks(self.main)
        assert re.search(r"\.app-hidden\s*\{\s*display:\s*none !important", gated)
        assert self.main.count(".app-hidden {") == 1

    def test_the_gate_draws_the_bar_and_hides_what_it_replaces(self) -> None:
        gated = _gated_blocks(self.main)
        assert ".app-tabbar" in gated
        assert 'footer[data-testid="site-footer"]' in gated
        # The header's avatar menu and Sign in stay in the app.
        assert "[data-subscriber-menu]" not in gated
        assert "#nav-sign-in" not in gated

    def _phone_card_block(self) -> str:
        """Return the "One sheet design on a phone" phone-query block."""
        start = self.map_css.index("/* —— One sheet design on a phone (SNOW-1486")
        query = self.map_css.index("@media (max-width: 639.98px) {", start)
        depth, i = 1, query + len("@media (max-width: 639.98px) {")
        while depth:
            depth += {"{": 1, "}": -1}.get(self.map_css[i], 0)
            i += 1
        return self.map_css[query:i]

    def test_the_today_card_is_the_shared_full(self) -> None:
        """SNOW-1507: on every phone, from under the date row to the bar.

        It is the shared card's full, so it sets no top or height of its
        own and Saved's full stands at the same top (Hugo, 15 Nov 2026).
        """
        start = self.map_css.index("/* —— The Today card (SNOW-1507)")
        query = self.map_css.index("@media (max-width: 639.98px) {", start)
        block = self.map_css[query : self.map_css.index("\n}\n", query)]
        assert "top:" not in block
        assert "height" not in block
        assert "#today-sheet" not in _gated_blocks(self.map_css)

    def test_every_sheet_shares_one_top_room_and_peek(self) -> None:
        """Hugo, 15 Nov 2026: one mechanic for every sheet.

        ``--map-sheet-top`` is the measured foot of the date row
        (static/js/map_sheet.js writes it), ``--map-sheet-room`` the room
        from the sheets' one bottom up to it, and ``--map-sheet-peek`` the
        one peek. Every detent sheet's peek and full read them, so a sheet
        whose content overflows stands exactly as tall at full as every
        other, and every sheet peeks at the same height.
        """
        block = self._phone_card_block()
        assert re.search(
            r"--map-sheet-top: calc\(env\(safe-area-inset-top, 0px\) \+ 116px\);",
            block,
        )
        assert re.search(
            r"--map-sheet-room: calc\(100dvh - var\(--map-sheet-top\) - var\(--map-edge-inset-bottom\)\);",
            block,
        )
        assert re.search(r"--map-sheet-peek: \d+px;", block)
        assert re.search(
            r"^    \[data-detents\]\[data-detent='peek'\] \{\s*height: var\(--map-sheet-peek\);",
            self.map_css,
            re.M,
        )
        assert re.search(
            r"^    \[data-detents\]\[data-detent='full'\] \{\s*height: var\(--sheet-full-height, var\(--map-sheet-room\)\);",
            self.map_css,
            re.M,
        )
        assert "75dvh" not in block

    def test_no_sheet_sets_a_height_of_its_own(self) -> None:
        """Hugo, 15 Nov 2026: "Three panels extended to full height. Three
        different heights."

        Each token is defined once, and no sheet rule (the cards, Today, the
        "?" menu, the object sheets, in the browser or in the app's gate)
        sets a height or max-height from the screen's own height: only the
        shared tokens, the measured fit, or ``auto`` for a task. A rule that
        measures from anything else (the old ``--map-edge-inset-top``, a
        fixed ``75dvh``) fails here, and so does a peek or full scoped to
        one kind of sheet.
        """
        for token in ("--map-sheet-top:", "--map-sheet-room:", "--map-sheet-peek:"):
            assert len(re.findall(re.escape(token), self.map_css)) == 1, token
        sheet_rule = re.compile(
            r"(?P<sel>[^{}]*(?:\[data-detents\]|\[data-sheet-card\]|#today-sheet|#map-help-menu)[^{}]*)\{(?P<body>[^{}]*)\}"
        )
        for match in sheet_rule.finditer(self.map_css):
            for line in match["body"].splitlines():
                prop = line.strip().split(":", 1)[0]
                if prop not in ("height", "max-height"):
                    continue
                assert "100dvh" not in line, (match["sel"].strip(), line.strip())
                assert "--map-edge-inset-top" not in line, (match["sel"].strip(), line)
            selector = match["sel"]
            if "data-detent='peek'" in selector or "data-detent='full'" in selector:
                assert "height:" not in match["body"] or ":not(" not in selector, (
                    selector.strip()
                )
        assert len(re.findall(r"var\(--map-sheet-room\)", self.map_css)) >= 2

    def test_one_card_on_every_phone(self) -> None:
        """Every sheet is the inset card on every phone (Hugo, 15 Nov 2026).

        Every phone, app or browser: the same insets, corners and shadow for
        every detent sheet and the "?" menu, capped at the room under the
        date row, and a task as tall as its content. None of it is in the
        standalone gate.
        """
        block = self._phone_card_block()
        assert re.search(
            r"\[data-detents\],\s*#map-help-menu \{\s*left: var\(--map-edge-inset-left\);",
            block,
        )
        assert re.search(
            r"\[data-detents\],\s*#map-help-menu > \.map-tour-offer-card \{\s*max-height: var\(--map-sheet-room\);",
            block,
        )
        assert "border-radius: var(--radius-card);" in block
        assert "box-shadow: var(--shadow-glass);" in block
        assert re.search(
            r"\[data-sheet-card\]:has\(\[data-sheet-fit\]\) \{\s*height: auto;", block
        )
        assert re.search(r"#map-help-menu \{\s*position: fixed;", block)
        gated = _gated_blocks(self.map_css)
        assert "data-detents]" not in gated
        assert "data-sheet-card]" not in gated
        assert "75dvh" not in gated
        assert "50dvh" not in gated

    def test_the_icon_tabs_go_only_where_saved_has_rows(self) -> None:
        """SNOW-1752: they stay wherever the five panels are not in use."""
        rule = re.compile(
            r"([^{}]*:has\(> \[data-saved-tabs\]\)[^{}]*)\{\s*display: none;"
        )
        (selector,) = rule.findall(self.map_css)
        assert ":root[data-subject-nav] [data-saved-tab-row]" in selector

    def _phone_blocks(self) -> list[str]:
        """Return the body of every phone-width block in map.css."""
        query = "@media (max-width: 639.98px) {"
        out = []
        start = self.map_css.find(query)
        while start != -1:
            depth, i = 1, start + len(query)
            while depth:
                depth += {"{": 1, "}": -1}.get(self.map_css[i], 0)
                i += 1
            out.append(self.map_css[start + len(query) : i - 1])
            start = self.map_css.find(query, i)
        return out

    def test_layers_and_the_map_key_are_the_phone_card(self) -> None:
        """SNOW-1517: both roundel panels join the shared card on a phone.

        The layers menu (#basemap-menu) and the map key (#map-legend-card)
        take the card's insets, cap, corners and shadow from the shared
        rule, fixed to the viewport, and set no phone height of their own.
        """
        block = self._phone_card_block()
        assert re.search(
            r"#basemap-menu,\s*#map-legend-card,\s*\[data-detents\],\s*#map-help-menu \{"
            r"\s*left: var\(--map-edge-inset-left\);"
            r"\s*right: var\(--map-edge-inset-right\);"
            r"\s*bottom: var\(--map-edge-inset-bottom\);",
            block,
        )
        assert re.search(
            r"#basemap-menu,\s*#map-legend-card,\s*\[data-detents\],"
            r"\s*#map-help-menu > \.map-tour-offer-card \{\s*max-height: var\(--map-sheet-room\);",
            block,
        )
        panel = re.compile(r"[#.](?:basemap-menu|map-legend-card)(?![-\w])")
        fixed = {"basemap-menu": False, "map-legend-card": False}
        for css in self._phone_blocks():
            for match in re.finditer(r"(?P<sel>[^{}]*)\{(?P<body>[^{}]*)\}", css):
                selector = match["sel"]
                if not panel.search(selector) or "[data-detents]" in selector:
                    continue
                props = [
                    line.strip().split(":", 1)[0]
                    for line in match["body"].splitlines()
                    if ":" in line
                ]
                assert "height" not in props, selector.strip()
                assert "max-height" not in props, selector.strip()
                if "position: fixed;" in match["body"]:
                    for name in fixed:
                        if re.search(rf"[#.]{name}(?![-\w])", selector):
                            fixed[name] = True
        assert fixed == {"basemap-menu": True, "map-legend-card": True}

    def test_layers_and_the_map_key_paint_over_the_roundels(self) -> None:
        """SNOW-1517: each card covers the roundel column on a phone.

        The layers menu states its z-index rather than relying on document
        order. The map key cannot lift itself out of .map-legend (z-index 3,
        under the right-hand column's 4), so the open cluster rises.
        """
        phone = "\n".join(self._phone_blocks())
        assert re.search(r"[#.]basemap-menu \{[^}]*z-index: var\(--z-popup\);", phone)
        assert re.search(
            r'\.map-legend\[data-state="expanded"\] \{[^}]*z-index: var\(--z-popup\);',
            phone,
        )

    def test_no_sheet_is_flush_to_the_foot(self) -> None:
        """The object sheets were flush, full-width, until 15 Nov 2026."""
        assert not re.search(
            r"\[data-detents\]\[data-detent\][^{]*\{[^}]*\bleft: 0;", self.map_css
        )
        assert not re.search(
            r"\[data-detents\]\[data-detent\][^{]*\{[^}]*border-radius: [^;]*0 0;",
            self.map_css,
        )

    def test_the_gate_keeps_no_sheet_rule(self) -> None:
        """SNOW-1486: no full-height Saved rule and no right-aligned "?" menu.

        The Saved sheets (four then) lost their `top: …56px` rule and the two
        `top: auto` releases; the "?" menu its right-hand corner; the object
        sheets their own bar offset once every sheet became the inset card,
        whose bottom inset already clears the bar (15 Nov 2026).
        """
        gated = _gated_blocks(self.map_css)
        for sheet in (
            "#favourite-sheet",
            "#route-sheet",
            "#trips-sheet",
            "#report-sheet",
            "#today-sheet",
            "#map-help-menu",
            "[data-detents]",
        ):
            assert sheet not in gated, sheet
        assert "top: auto;" not in gated

    def test_a_first_open_rises_on_every_screen(self) -> None:
        """The star's open rises as the app's Saved tab does (SNOW-1481)."""
        outside = self.map_css.replace(_gated_blocks(self.map_css), "")
        assert re.search(
            r"^\[data-tab-open\] \{\s*animation: app-tab-panel-rise", outside, re.M
        )
        assert "[data-tab-open] {" not in _gated_blocks(self.map_css)

    def test_the_star_inverts_rather_than_fills_while_saved_is_open(self) -> None:
        """SNOW-1516 dropped SNOW-1481's filled star: the open roundel inverts."""
        assert "map-saved-star--filled" not in self.map_css
        assert re.search(
            r":is\([^)]*#favourite-add-btn[^)]*\)\[aria-expanded=\"true\"\] \{",
            self.map_css,
        )

    def test_a_tab_panels_list_runs_down_to_its_foot(self) -> None:
        """No gap and blank card under a long list (SNOW-1479).

        Most of the body's 1.125rem flex gap before "Show on the map" moves
        inside the scroll area, so the list runs to just above the switch and
        scrolls under its own edge; 0.5rem stays, the gap between region
        cards, so a part-scrolled row clips at a clear edge. SNOW-1486: a
        Saved card's rule is in the phone query every phone shares. SNOW-1507:
        the Today card has no foot, so no rule of its own.
        """
        assert "#today-sheet" not in _gated_blocks(self.map_css)
        for css, selector in ((self._phone_card_block(), r"\[data-sheet-card\] "),):
            rule = re.search(
                selector
                + r"\[data-panel-scroll\]:has\(~ \[data-panel-overlay-toggle\]\)\s*\{([^}]*)\}",
                css,
            )
            assert rule, selector
            # 1.125rem gap - 0.625rem pulled back = 0.5rem left above the switch.
            assert "margin-bottom: -0.625rem" in rule.group(1)
            assert "padding-bottom: 0.625rem" in rule.group(1)

    @pytest.mark.django_db
    def test_the_scroll_area_carries_the_hook(self, client: Client) -> None:
        client.force_login(UserFactory.create())

        content = client.get(reverse("public:map")).content.decode()

        for template_id in SAVED_SHEETS.values():
            body = _template(content, template_id)
            assert re.search(
                r"<div data-panel-scroll class=\"[^\"]*overflow-y-auto", body
            )

    def test_app_only_is_hidden_by_the_negated_gate(self) -> None:
        """By the width, and by the attribute at any width (SNOW-1768)."""
        for selectors in (
            "@media not all and (max-width: 639.98px) {\n  .app-only,\n"
            "  .installed-only {\n    ",
            ":root:not([data-app-bar]) .app-only,\n"
            ':root:not([data-app-bar="installed"]) .installed-only {\n  ',
        ):
            assert f"{selectors}display: none !important;" in self.main

    def test_every_rule_of_the_gate_names_who_gets_the_bar(self) -> None:
        """SNOW-1768: at that width alone, a phone browser would match too."""
        for css in (self.main, self.map_css):
            (block,) = _gated_source(css)
            block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
            for selectors in re.findall(r"([^{}]+)\{", block):
                for selector in selectors.split(","):
                    # The map's bar by subject with only its sidebar's flag on
                    # is nobody's bar at this width (SNOW-1774).
                    if ":root:not([data-phone-tabs]) [data-phone-tabbar]" in selector:
                        continue
                    assert ":where([data-app-bar" in selector, selector

    def test_what_goes_with_the_app_alone_stays_in_a_browser(self) -> None:
        """SNOW-1768: the header's name and "Install the app"."""
        assert re.search(
            r':where\(\[data-app-bar="installed"\]\) \.installed-hidden \{'
            r"\s*display: none !important",
            _gated_blocks(self.main),
        )
        assert self.main.count(".installed-hidden {") == 1

    def test_nothing_outside_the_gate_hides_what_the_bar_replaces(self) -> None:
        for css in (self.main, self.map_css):
            rest = css
            for block in _gated_source(css):
                rest = rest.replace(block, "")
            # The sidebar replaces the same things (SNOW-1774).
            rest = re.sub(r":root\[data-(?:subject|side)-nav\][^{},]*", "", rest)
            for selector in (
                'body > footer[data-testid="site-footer"]',
                "#map-today-panel-toggle,",
            ):
                assert selector not in rest, selector

    def test_the_map_hides_its_roundels_only_under_the_gate(self) -> None:
        gated = _gated_blocks(self.map_css)
        assert "#map-today-panel-toggle" in gated
        # SNOW-1520: the Saved rail, which the Saved tab replaces.
        assert "#map-saved-rail" in gated
        assert "#map-help-toggle" in gated
        assert "#map-legend-toggle" in gated
        assert "--app-tabbar-h" in gated

    def test_the_map_key_keeps_no_right_hand_corner_in_the_app(self) -> None:
        """SNOW-1517: the app's map key is the phone card, as in a browser."""
        assert "#map-legend-card" not in _gated_blocks(self.map_css)

    def test_the_tab_swap_is_gone(self) -> None:
        """SNOW-1486: no `data-tab-swap` rule or its keyframes remain."""
        assert "data-tab-swap" not in self.map_css
        assert "app-tab-panel-swap" not in self.map_css
        script = Path(settings.BASE_DIR, "static/js/app_tabbar.js").read_text()
        assert "swap" not in script
        assert "SWAP_MS" not in script


PHONE_TABS = ("avalanche", "weather", "terrain", "routes", "saved")


@pytest.mark.django_db
class TestTheBarBySubject:
    """The five subject tabs, behind ``phone_tabs`` (SNOW-1754)."""

    def _bar(self, content: str) -> str:
        """Return the subject bar's markup from a page."""
        match = re.search(
            r'<div\s+role="navigation".*?data-testid="phone-tabbar".*?</div>',
            content,
            re.S,
        )
        assert match, "no subject bar on the page"
        return match.group(0)

    def test_the_flag_off_keeps_the_first_bar(self, client: Client) -> None:
        for name in ("map", "help"):
            content = client.get(reverse(f"public:{name}")).content.decode()
            assert 'data-testid="app-tabbar"' in content, name
            assert 'data-testid="phone-tabbar"' not in content, name
            opener = re.search(r"<html\b[^>]*>", content)
            assert opener and "data-phone-tabs" not in opener.group(0), name

    @override_flag("phone_tabs", active=True)
    def test_every_page_carries_it_in_the_first_bars_place(
        self, client: Client
    ) -> None:
        user = UserFactory.create()
        client.force_login(user)
        for kind, url in _representative_urls(user).items():
            content = client.get(url).content.decode()
            assert content.count('data-testid="phone-tabbar"') == 1, kind
            assert 'data-testid="app-tabbar"' not in content, kind
            opener = re.search(r"<html\b[^>]*>", content)
            assert opener and "data-phone-tabs" in opener.group(0), kind

    @override_flag("phone_tabs", active=True)
    def test_on_the_map_the_tabs_are_buttons(self, client: Client) -> None:
        bar = self._bar(client.get(reverse("public:map")).content.decode())
        order = re.findall(r'<(a|button)\b[^>]*data-app-tab="(\w+)"', bar)
        assert order == [("button", tab) for tab in PHONE_TABS]
        assert "data-phone-tabbar-on-map" in bar
        assert bar.count('aria-expanded="false"') == 5
        # The hidden words behind the blue strokes.
        assert bar.count("data-app-tab-layers-on") == 5
        # The alert dot, off until phone_tabs.js finds one (SNOW-1751).
        (dot,) = re.findall(r"<span[^>]*data-app-tab-dot[^>]*>", bar)
        assert "hidden" in dot
        start = bar.index('data-app-tab="avalanche"')
        assert start < bar.index(dot) < bar.index('data-app-tab="weather"')
        assert "aria-current" not in bar

    @override_flag("phone_tabs", active=True)
    def test_elsewhere_they_are_links_to_the_map(self, client: Client) -> None:
        bar = self._bar(client.get(reverse("public:help")).content.decode())
        links = re.findall(r'<a\b[^>]*href="([^"]+)"[^>]*data-app-tab="(\w+)"', bar)
        assert links == [(f"/map/?tab={tab}", tab) for tab in PHONE_TABS]
        assert "data-phone-tabbar-on-map" not in bar
        assert "aria-expanded" not in bar
        assert "aria-current" not in bar

    @override_flag("phone_tabs", active=True)
    def test_the_help_menu_keeps_the_key(self, client: Client) -> None:
        """SNOW-1756: the key has its roundel back, and its row here too."""
        content = client.get(reverse("public:map")).content.decode()
        assert 'data-testid="map-help-menu-key"' in content
        # The map's footer stays hidden, so the legal line stays here.
        assert 'data-testid="map-help-menu-legal"' in content

    def test_the_tag_without_a_request_says_no(self) -> None:
        out = Template("{% load app_tabbar %}{% phone_tabs_on as on %}{{ on }}").render(
            Context({})
        )
        assert out == "False"


class TestTheGateBySubject:
    """What the bar by subject hides and gives back."""

    main = _gated_blocks(Path(settings.BASE_DIR, "src/css/main.css").read_text())
    map_source = Path(settings.BASE_DIR, "static/css/map.css").read_text()
    map_css = _gated_blocks(map_source)

    def _hidden(self, css: str) -> set[str]:
        """Return every selector the gate sets to ``display: none``."""
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
        return {
            selector.strip()
            for selectors in re.findall(r"([^{}]+)\{\s*display:\s*none[^}]*\}", css)
            for selector in selectors.split(",")
        }

    def test_the_footer_comes_back_off_the_map_only(self) -> None:
        footer = 'footer[data-testid="site-footer"]'
        rules = {s for s in self._hidden(self.main) if footer in s}
        assert rules == {
            # The first bar hides it on every page.
            f":root:not([data-phone-tabs]) body > {footer}",
            # The map and the phone homepage have no room for one.
            f"body.map-fullscreen > {footer}",
            f"body.home-intro-page > {footer}",
        }

    def test_the_question_mark_and_the_key_come_back(self) -> None:
        hidden = self._hidden(self.map_css)
        for roundel in (
            "#map-help-toggle",
            "#map-legend-toggle",
        ):
            assert f":root:not([data-phone-tabs]) {roundel}" in hidden
            assert roundel not in hidden
        # Saved has its tab on either bar, and Today's bulletins have the
        # first bar's Today or the second's Avalanche (SNOW-1751).
        assert "#map-saved-rail" in hidden
        assert "#map-today-panel-toggle" in hidden

    def test_what_the_panels_replace_goes_on_any_screen(self) -> None:
        """SNOW-1774: keyed on ``data-subject-nav``, with no width beside it."""
        start = self.map_source.index("/* WHAT THE FIVE PANELS REPLACE")
        block = self.map_source[start : self.map_source.index("@media", start)]
        hidden = self._hidden(block)
        for control in (
            "#map-saved-rail",
            "#map-today-panel-toggle",
            "#map-conditions-switch",
            "[data-map-conditions-group]",
        ):
            assert f":root[data-subject-nav] {control}" in hidden

    def test_a_row_for_one_side_of_the_gate_is_hidden_on_the_other(self) -> None:
        """``data-phone-gate``: "in"/"out" the panels, "not-phone" a wide screen."""
        hidden = self._hidden(self.map_source)
        assert ':root:not([data-subject-nav]) [data-phone-gate="in"]' in hidden
        assert ':root[data-subject-nav] [data-phone-gate="out"]' in hidden
        value = ':root[data-subject-nav] [data-phone-gate="not-phone"]'
        assert re.search(
            re.escape(f"@media (max-width: 639.98px) {{\n    {value} {{")
            + r"\s*display: none;",
            self.map_source,
        )
        assert '[data-phone-gate="phone"]' not in self.map_source

    def test_the_script_and_the_stylesheets_share_one_gate(self) -> None:
        core = Path(settings.BASE_DIR, "static/js/phone_tabs_core.js").read_text()
        assert f"const GATE = '{GATE.removeprefix('@media ')}';" in core
        assert "const BAR_ATTR = 'data-app-bar';" in core


@pytest.mark.django_db
class TestTheSidebar:
    """SNOW-1774: the same bar on the map from 640px, behind ``desktop_tabs``."""

    def _get(self, client: Client, name: str, *, phone: bool, desktop: bool) -> str:
        """Return a page with the two flags set."""
        with (
            override_flag("phone_tabs", active=phone),
            override_flag("desktop_tabs", active=desktop),
        ):
            return client.get(reverse(f"public:{name}")).content.decode()

    def test_its_help_menu_has_the_map_key(self) -> None:
        """The walkthrough's last step says so (SNOW-1775)."""
        css = Path(settings.BASE_DIR, "src/css/main.css").read_text()
        assert re.search(
            r':root\[data-side-nav\] #map-help-menu li:has\(> \[data-help-menu="key"\]\),'
            r"[^{}]*\{\s*display: block !important;",
            css,
        )

    @pytest.mark.parametrize("phone", [False, True])
    @pytest.mark.parametrize("desktop", [False, True])
    def test_only_the_map_has_it_and_no_page_has_two(
        self, client: Client, phone: bool, desktop: bool
    ) -> None:
        for name in ("map", "help"):
            content = self._get(client, name, phone=phone, desktop=desktop)
            sidebar = desktop and name == "map"
            opener = re.search(r"<html\b[^>]*>", content)
            assert opener
            assert ('data-side-nav="names"' in opener.group(0)) is sidebar, name
            assert ("data-phone-tabs" in opener.group(0)) is phone, name
            bars = content.count('data-testid="phone-tabbar"')
            assert bars == int(phone or sidebar), name
            # The first bar is the installed app's wherever phone_tabs is off.
            assert content.count('data-testid="app-tabbar"') == int(not phone), name
            for control in ("side-nav-toggle", "side-nav-help"):
                assert content.count(f' id="{control}"') == int(sidebar), name

    @pytest.mark.parametrize(
        ("phone", "desktop"), [(False, True), (True, False), (True, True)]
    )
    def test_either_flag_renders_each_panel_once(
        self, client: Client, phone: bool, desktop: bool
    ) -> None:
        content = self._get(client, "map", phone=phone, desktop=desktop)
        for tab in PHONE_TABS:
            assert content.count(f'<template id="subject-{tab}-sheet-template"') == 1

    def test_neither_flag_renders_none(self, client: Client) -> None:
        content = self._get(client, "map", phone=False, desktop=False)
        assert "subject-avalanche-sheet" not in content

    def test_a_panel_covers_an_open_routes_card(self, client: Client) -> None:
        """Every subject panel and Saved list, by the id it has in the page."""
        client.force_login(UserFactory.create())
        content = self._get(client, "map", phone=True, desktop=True)
        css = Path(settings.BASE_DIR, "static/css/map.css").read_text()
        rule = re.search(
            r":root\[data-side-nav\]:has\(:is\((.*?)\):not\(\[hidden\]\)\) "
            r":is\(#route-rail, \.route-leader\) \{\s*visibility: hidden;",
            css,
        )
        assert rule
        subjects, *lists = rule.group(1).split(", ")
        assert subjects == "[id^='subject-'][id$='-sheet']"
        for tab in PHONE_TABS:
            assert f' id="subject-{tab}-sheet"' in content
        for sheet in lists:
            assert f' id="{sheet.removeprefix("#")}"' in content, sheet

    def test_full_map_hides_the_sidebar_and_its_width(self) -> None:
        css = Path(settings.BASE_DIR, "src/css/main.css").read_text()
        full = r":root\[data-side-nav\]\[data-full-map\]"
        assert re.search(full + r" \{\s*--side-nav-w: 0px;", css)
        assert re.search(
            full
            + r" \.site-nav > div > :not\(#nav-controls\),\s*"
            + full
            + r" #nav-controls > :not\(\.map-header-controls\) \{\s*display: none",
            css,
        )

    def test_the_markup_runs_in_the_order_the_sidebar_shows(
        self, client: Client
    ) -> None:
        content = self._get(client, "map", phone=True, desktop=True)
        start = content.index('class="site-nav')
        order = [
            content.index(mark, start)
            for mark in (
                'data-testid="nav-wordmark-words"',
                'id="side-nav-toggle"',
                'data-app-tab="avalanche"',
                'data-app-tab="saved"',
                'id="side-nav-help"',
                'id="nav-sign-in"',
                "</nav>",
            )
        ]
        assert order == sorted(order)

    def test_the_folded_state_is_restored_before_the_first_paint(
        self, client: Client
    ) -> None:
        content = self._get(client, "map", phone=True, desktop=True)
        assert "snowdesk.side_nav" in content[: content.index("<body")]

    def test_the_tag_without_a_request_says_no(self) -> None:
        source = "{% load app_tabbar %}{% desktop_tabs_on as on %}{{ on }}"
        assert Template(source).render(Context()) == "False"


@pytest.mark.django_db
class TestTheBarInAPhoneBrowser:
    """SNOW-1768: ``phone_tabs_browser``, and who the head script gives a bar."""

    @pytest.mark.parametrize(
        ("phone_tabs", "browser", "expected"),
        [
            (False, False, None),
            # A browser never had the first bar, so this flag needs the other.
            (False, True, None),
            (True, False, ""),
            (True, True, "browser"),
        ],
    )
    def test_the_page_says_who_the_bar_is_for(
        self, client: Client, phone_tabs: bool, browser: bool, expected: str | None
    ) -> None:
        with (
            override_flag("phone_tabs", active=phone_tabs),
            override_flag("phone_tabs_browser", active=browser),
        ):
            for name in ("map", "help"):
                content = client.get(reverse(f"public:{name}")).content.decode()
                opener = re.search(r"<html\b[^>]*>", content)
                assert opener
                value = re.search(r'data-phone-tabs(?:="(\w+)")?', opener.group(0))
                assert (value and (value.group(1) or "")) == expected, name

    @pytest.mark.parametrize("signed_in", [False, True])
    def test_a_guest_and_an_account_get_the_same_bar(
        self, client: Client, signed_in: bool
    ) -> None:
        if signed_in:
            client.force_login(UserFactory.create())
        with (
            override_flag("phone_tabs", active=True),
            override_flag("phone_tabs_browser", active=True),
        ):
            for name in ("map", "help"):
                content = client.get(reverse(f"public:{name}")).content.decode()
                assert 'data-phone-tabs="browser"' in content, name
                assert content.count('data-testid="phone-tabbar"') == 1, name
                assert 'data-testid="app-tabbar"' not in content, name

    def test_the_bar_is_settled_before_the_first_paint(self, client: Client) -> None:
        """Ahead of every stylesheet, and allowed to run."""
        content = client.get(reverse("public:map")).content.decode()
        script = re.search(
            r'<script nonce="[^"]+">\s*\(function\(root\) \{.*?</script>', content, re.S
        )
        assert script
        assert 'matchMedia("(display-mode: standalone)")' in script.group(0)
        assert content.index('rel="stylesheet"') > script.end()

    def test_a_browser_reads_one_name_for_the_wordmark(self, client: Client) -> None:
        """The words stand in a browser's bar, and the app's spare name goes."""
        with (
            override_flag("phone_tabs", active=True),
            override_flag("phone_tabs_browser", active=True),
        ):
            content = client.get(reverse("public:map")).content.decode()
        assert content.count("nav-wordmark-words installed-hidden") == 1
        assert content.count("sr-only installed-only") == 1
        css = Path(settings.BASE_DIR, "src/css/main.css").read_text()
        assert ':root:not([data-app-bar="installed"]) .installed-only' in css
        hidden = re.findall(r"[^\n]*\.installed-hidden\b[^\n]*\{", css)
        assert [rule.strip() for rule in hidden] == [
            ':where([data-app-bar="installed"]) .installed-hidden {'
        ]

    def test_the_tag_answers_no_without_a_request(self) -> None:
        source = "{% load app_tabbar %}{% phone_tabs_browser_on as on %}{{ on }}"
        assert Template(source).render(Context()) == "False"


def test_a_panel_turns_only_for_a_reader_who_allows_motion() -> None:
    """SNOW-1757: every rule of the turn is inside the no-preference query."""
    css = Path(settings.BASE_DIR, "static/css/map.css").read_text()
    block = re.search(
        r"@media \(prefers-reduced-motion: no-preference\) \{\n(.*?panel-turn.*?)\n\}\n",
        css,
        re.S,
    )
    assert block
    assert "[data-panel-turning='away']" in block.group(1)
    outside = css.replace(block.group(0), "")
    assert "data-panel-turning" not in outside
    assert "panel-turn-" not in outside
