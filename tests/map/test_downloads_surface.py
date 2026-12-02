"""
tests/map/test_downloads_surface.py — the map's downloads surface (SNOW-749).

Covers ``apps.map.views._downloads_context`` and the one element its
output reaches the page through: ``#map-custom-download-control``, the
bottom-right roundel, which SNOW-749 makes the config carrier for BOTH
download start controls and for the account sync.

Three things are worth asserting here and nowhere else:

  1. **Eligibility is the whole gate, and it is one attribute.**
     ``data-downloads-eligible`` is authentication, and the client paints
     a sign-in state from it. SNOW-749 briefly carried a second attribute
     beside it for a ``download_sync`` rollout flag; the flag was dropped
     before merge on query cost, so there is one fact here now and one
     attribute for it.

  2. **The helper costs no query.** That is why the flag went, so it is
     the property most worth pinning against a future edit that quietly
     reintroduces a lookup — the homepage is the site's most-requested
     page and its count is monitored (docs/query-counts.md).

  3. **The URL templates survive ``<str:area_id>``.** ``_downloads_context``
     reverses with a placeholder and string-replaces it, the same trick
     ``_favourites_context`` uses for ``__UUID__`` — but a bracketed token
     would not match the converter, so the placeholder is a bare
     alphanumeric run and the round trip has to be pinned.

The endpoints behind those URLs are covered in ``tests/downloads/``; the
client behaviour they drive is covered in ``tests/js/``. This module is
only about what the page ships.

Scoped to the Django test client — rendering a template needs no browser.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client, RequestFactory
from django.urls import reverse

from apps.design_system._component_fixtures import DOWNLOADS_INVENTORY_VARIANTS
from apps.map.views import _downloads_context
from tests.factories import UserFactory

# The roundel's opening tag, up to the first ``>``. Every attribute this
# module asserts lives on that one element, so the assertions are scoped to
# it rather than to the whole 200 KB page — an attribute that moved onto
# some other control would otherwise still pass.
_ROUNDEL_RE = re.compile(r'<button[^>]*id="map-custom-download-control"[^>]*>')


def _offline_links(html: str) -> list[str]:
    """The data hook of every link on ``html`` to /offline/, in order.

    SNOW-1582: the failed-download toast's and the failed row's View log
    link to the page, and since 2 Dec 2026 (Hugo) the header's network
    menu's Offline report row does too. Anything else would be a new route
    to it, which Hugo kept unlisted from SNOW-1420.
    """
    href = f'href="{reverse("public:offline_page")}"'
    hooks = []
    for match in re.finditer(r"<a\b[^>]*>", html):
        tag = match.group(0)
        if href in tag:
            hook = re.search(r"\b(data-[a-z-]+-link)\b", tag)
            hooks.append(hook.group(1) if hook else tag)
    return hooks


def _roundel(client: Client) -> str:
    """Render the homepage and return the downloads roundel's opening tag."""
    response = client.get(reverse("public:map"))
    assert response.status_code == 200
    match = _ROUNDEL_RE.search(response.content.decode())
    assert match is not None, "#map-custom-download-control is not on the page"
    return match.group(0)


@pytest.mark.django_db
class TestDownloadsContext:
    """``_downloads_context`` for both visitor states."""

    def test_an_anonymous_visitor_is_not_eligible(self, rf: RequestFactory) -> None:
        """Anonymous means no download may be STARTED once the flag is on."""
        request = rf.get("/")
        request.user = AnonymousUser()

        assert _downloads_context(request)["downloads_eligible"] is False

    def test_an_authenticated_visitor_is_eligible(self, rf: RequestFactory) -> None:
        """A signed-in user passes the gate."""
        request = rf.get("/")
        request.user = UserFactory.create()

        assert _downloads_context(request)["downloads_eligible"] is True

    def test_every_url_is_present(self, rf: RequestFactory) -> None:
        """All five URLs are emitted for every visitor.

        They are ``reverse()`` output rather than data, and each endpoint
        403s an anonymous request on its own — so there is nothing to
        withhold, and withholding the sign-in URL would leave the
        signed-out path unable to say where it leads.
        """
        request = rf.get("/")
        request.user = UserFactory.create()
        ctx = _downloads_context(request)

        assert ctx["download_sync_url"] == reverse("downloads:sync")
        assert ctx["download_areas_url"] == reverse("downloads:areas")
        assert ctx["downloads_signin_url"] == reverse("accounts:sign_in")

    def test_the_rename_and_forget_urls_are_area_id_templated(
        self, rf: RequestFactory
    ) -> None:
        """``__AREA_ID__`` round-trips through the ``<str:area_id>`` converter.

        The placeholder reversed with has to be something the converter
        accepts, so it is ``AREAID`` rather than a bracketed token — and
        the replacement has to leave a marker the client can substitute
        into. Both halves are asserted, because getting either wrong
        yields a URL that looks plausible and 404s.
        """
        request = rf.get("/")
        request.user = UserFactory.create()
        ctx = _downloads_context(request)

        assert ctx["download_rename_url_template"].endswith("/__AREA_ID__/rename/")
        assert ctx["download_forget_url_template"].endswith("/__AREA_ID__/forget/")
        # The substituted URL is the one the endpoint actually serves.
        assert ctx["download_forget_url_template"].replace(
            "__AREA_ID__", "region-ch-4115"
        ) == reverse("downloads:forget", args=["region-ch-4115"])

    def test_it_costs_no_query_at_all(
        self, rf: RequestFactory, django_assert_num_queries: Any
    ) -> None:
        """Every value is ``reverse()``; nothing here looks anything up.

        The reason this is a test and not a comment: SNOW-749 shipped a
        ``download_sync`` waffle flag read from this helper, which took the
        homepage from 5 queries to 8 and had to be rebased into
        ``perf/query_counts.txt``. The flag was removed for exactly that,
        so the zero is the decision — asserted on the FIRST call, with no
        cache to warm, because a cached lookup is still a lookup (waffle
        reads through Django's ``default`` cache, which in production is
        ``DatabaseCache``).
        """
        request = rf.get("/")
        request.user = AnonymousUser()

        with django_assert_num_queries(0):
            _downloads_context(request)


@pytest.mark.django_db
class TestDownloadsRoundelAttributes:
    """The roundel carries the wiring both start controls read off it."""

    def test_it_carries_every_attribute_the_js_reads(self, client: Client) -> None:
        """Six attributes, one element.

        map_region_download.js, map_downloads_manager.js and
        downloads_sync.js all read their configuration from this element —
        the region roundel's own button deliberately carries none of it, so
        a missing attribute here disables the gate silently rather than
        loudly.
        """
        tag = _roundel(client)

        for attribute in (
            "data-downloads-eligible",
            "data-signin-url",
            "data-download-sync-url",
            "data-download-areas-url",
            "data-download-rename-url-template",
            "data-download-forget-url-template",
        ):
            assert attribute in tag, f"{attribute} missing from the roundel"

    def test_an_anonymous_visitor_reads_as_ineligible(self, client: Client) -> None:
        """The signed-out state the sign-in CTA branches on."""
        assert 'data-downloads-eligible="false"' in _roundel(client)

    def test_a_signed_in_visitor_reads_as_eligible(self, client: Client) -> None:
        """And the signed-in state, which starts a real run."""
        user = UserFactory.create()
        client.force_login(user)

        assert 'data-downloads-eligible="true"' in _roundel(client)

    def test_it_carries_no_rollout_flag_attribute(self, client: Client) -> None:
        """``data-downloads-sync`` is gone, not rendered always-true.

        The flag it carried was dropped on query cost. An attribute left
        behind reading ``"true"`` on every request would be a gate with no
        off state that three JS modules still branch on — dead weight that
        reads as a live control.
        """
        assert "data-downloads-sync" not in _roundel(client)


@pytest.mark.django_db
class TestDownloadsSheetCopy:
    """SNOW-1137: the sheet's link, the roundel's name and the region toasts."""

    def test_the_header_no_longer_links_to_the_offline_page(
        self, client: Client
    ) -> None:
        """SNOW-1420: /offline/ is unlisted, so the header's pointer went."""
        html = client.get(reverse("public:map")).content.decode()

        assert "See what this device holds" not in html
        assert "See it all in Settings" not in html
        # The network menu's Offline report, then SNOW-1582's two View logs.
        assert _offline_links(html) == [
            "data-network-report-link",
            "data-toast-link",
            "data-row-log-link",
        ]


@pytest.mark.django_db
class TestDownloadsSheetAnswersOffline:
    """SNOW-1420: the Downloads sheet is the one home for offline.

    Each row carries a verdict dot and one reason line, painted by
    ``map_downloads_manager.js`` from ``map_downloads_sync_all.js``. Every
    word is rendered here (docs/i18n.md).
    """

    def _template(self, html: str, template_id: str) -> str:
        """The inner markup of one ``<template id=…>``."""
        return html.split(f'<template id="{template_id}">', 1)[1].split(
            "</template>", 1
        )[0]

    def test_the_row_carries_a_verdict_dot_and_a_reason_line(
        self, client: Client
    ) -> None:
        """Both hooks, empty for the script: neutral dot, hidden notice."""
        html = client.get(reverse("public:map")).content.decode()
        row = self._template(html, "map-downloads-row-template")

        assert "data-row-status" in row
        assert "bg-sync-off" in row.split("data-row-status", 1)[1].split(">", 1)[0]
        notice = row.split("data-row-notice", 1)[1].split(">", 1)[0]
        assert "hidden" in notice

    def test_every_answer_is_in_the_strings_template(self, client: Client) -> None:
        """Ready, unchecked and syncing; SNOW-1583 took the reasons out."""
        html = client.get(reverse("public:map")).content.decode()
        strings = self._template(html, "map-downloads-strings-template")

        for key, words in (
            ("area-status-ready", "Works offline"),
            ("area-status-unknown", "Not checked yet"),
            ("area-status-running", "Syncing…"),
        ):
            assert f'<span data-string="{key}">{words}</span>' in strings
        assert "Download again" not in strings

    def test_the_row_carries_the_inventory_disclosure(self, client: Client) -> None:
        """SNOW-1418: the shared chevron, and the row's own empty panel."""
        html = client.get(reverse("public:map")).content.decode()
        row = self._template(html, "map-downloads-row-template")

        toggle = row.split("data-row-disclosure", 1)[1].split(">", 1)[0]
        assert 'aria-controls="downloads-row-inventory"' in toggle
        assert 'aria-expanded="false"' in toggle
        assert "hx-get" not in toggle
        assert 'id="downloads-row-inventory"' in row
        assert "data-row-panel" in row

    def test_the_inventory_template_and_its_words_render(self, client: Client) -> None:
        """SNOW-1418: one item with its three hooks, and every label."""
        html = client.get(reverse("public:map")).content.decode()
        inventory = self._template(html, "map-downloads-inventory-template")
        strings = self._template(html, "map-downloads-strings-template")

        for hook in (
            "data-inventory-list",
            "data-inventory-item",
            "data-inventory-dot",
            "data-inventory-label",
            "data-inventory-value",
            "data-inventory-status",
        ):
            assert hook in inventory
        assert "bg-tag" in inventory
        for key, words in (
            ("inventory-toggle-label", "What's in %(name)s"),
            ("inventory-map", "Map"),
            ("inventory-terrain", "Terrain"),
            ("inventory-bulletin", "Avalanche bulletin"),
            ("inventory-weather", "Weather"),
            ("inventory-routes", "Your routes"),
            ("inventory-trips", "Trips"),
            ("inventory-places", "Saved places"),
            ("inventory-tours", "SAC tours"),
            ("inventory-resorts", "Ski resorts"),
            ("inventory-reports", "Community observations"),
            ("inventory-today", "Today"),
            ("inventory-status-missing", "Missing"),
        ):
            assert f'<span data-string="{key}">{words}</span>' in strings

    def test_the_foot_carries_no_sync_all(self, client: Client) -> None:
        """Hugo, 19 Nov 2026: Sync all took the room the list needed.

        Its Stop and the "Last synced" line under it went with it, and so
        did their words; each row's "…" menu keeps its own Sync now.
        """
        html = client.get(reverse("public:map")).content.decode()
        body = self._template(html, "map-downloads-body-template")
        strings = self._template(html, "map-downloads-strings-template")
        row = self._template(html, "map-downloads-row-template")

        foot = body.split("data-panel-foot", 1)[1]
        for hook in (
            "data-downloads-sync-all",
            "data-downloads-sync-stop",
            "data-downloads-sync-foot",
        ):
            assert hook not in foot
        assert "Sync all" not in html
        assert "Last synced" not in strings
        assert 'id="downloads-sync-all-strings-template"' not in html
        # The budget is the foot now.
        assert "data-downloads-budget" in foot
        assert "data-downloads-sync" in row

    def test_the_foot_offers_no_download_buttons(self, client: Client) -> None:
        """The + frames an area; a region downloads from its own sheet.

        Hugo, 18 Nov 2026: "Download a region" and "Download an area" left
        the foot, so the + beside the Saved tabs is the sheet's one add.
        """
        html = client.get(reverse("public:map")).content.decode()
        body = self._template(html, "map-downloads-body-template")

        assert "Download a region" not in body
        assert "data-panel-add-region" not in body
        assert len(re.findall(r"data-panel-add(?![-\w])", body)) == 1
        tab_row = body.split("data-saved-tab-row", 1)[1].split("data-panel-scroll", 1)[
            0
        ]
        assert "data-panel-add" in tab_row

    def test_the_map_loads_the_sync_all_module_before_the_manager(
        self, client: Client
    ) -> None:
        """The manager reads ``window.pwaDownloadsSyncAll`` at render time."""
        html = client.get(reverse("public:map")).content.decode()

        assert html.index("map_downloads_sync_all.js") < html.index(
            "map_downloads_manager.js"
        )

    def test_the_roundel_is_named_downloads(self, client: Client) -> None:
        """The feature is "downloads"; the roundel says so without "offline".

        SNOW-1520: it is the Saved rail's last roundel, named as its tab is.
        """
        tag = _roundel(client)

        assert 'aria-label="Downloads"' in tag
        assert 'data-saved-choice="downloads"' in tag
        assert "offline" not in tag.split(">")[0]

    def test_a_region_run_has_its_own_quota_and_budget_toasts(
        self, client: Client
    ) -> None:
        """A region cannot be framed smaller, so its toasts never say to."""
        html = " ".join(client.get(reverse("public:map")).content.decode().split())

        for toast_id in (
            "map-download-error-toast-quota-region",
            "map-download-error-toast-budget-region",
        ):
            assert f'id="{toast_id}"' in html
        assert "Not enough storage to save this region." in html
        assert "Raise the budget in Manage downloads" in html


@pytest.mark.django_db
class TestDownloadsSheetCopyReport:
    """SNOW-1488: Copy report in the sheet's header menu.

    The installed app has no address bar, so the menu is how its reader
    reaches the offline report; /offline/ itself stays unlinked.
    """

    def _template(self, html: str, template_id: str) -> str:
        """The inner markup of one ``<template id=…>``."""
        return html.split(f'<template id="{template_id}">', 1)[1].split(
            "</template>", 1
        )[0]

    def _host(self, html: str) -> str:
        """The hidden report host's opening tag."""
        match = re.search(r"<div[^>]*data-offline-audit-host[^>]*>", html)
        assert match is not None, "the report host is not on the page"
        return match.group(0)

    def test_the_header_menu_offers_copy_report(self, client: Client) -> None:
        """A "…" roundel beside the +, holding the one item (SNOW-1518)."""
        html = client.get(reverse("public:map")).content.decode()
        body = self._template(html, "map-downloads-body-template")

        assert 'id="downloads-header-menu-trigger"' in body
        menu = body.split('id="downloads-header-menu"', 1)[1]
        assert "data-downloads-copy-report" in menu
        assert "Copy report" in menu

    def test_the_report_host_carries_the_offline_pages_inputs(
        self, client: Client, settings: Any
    ) -> None:
        """The same attributes /offline/'s panel renders, so the same checks."""
        settings.TERRAIN_CLASS_TILE_URL = "https://terrain.example/{z}/{x}/{y}.png"
        map_html = client.get(reverse("public:map")).content.decode()
        offline_html = client.get(reverse("public:offline_page")).content.decode()
        host = self._host(map_html)
        panel = re.search(r"<div[^>]*data-offline-audit\s[^>]*>", offline_html)
        assert panel is not None

        def attrs(tag: str) -> dict[str, str]:
            return dict(re.findall(r'(data-[a-z-]+)="([^"]*)"', tag))

        expected = attrs(panel.group(0))
        assert "hidden" in host
        assert "data-offline-audit " not in host
        assert attrs(host) | {"data-offline-audit-host": ""} == expected | {
            "data-offline-audit-host": ""
        }
        assert expected["data-terrain-class-tile-url"].startswith("https://terrain")

    def test_both_toasts_are_in_the_strings_template(self, client: Client) -> None:
        """Rendered words, not JavaScript literals (docs/i18n.md)."""
        html = client.get(reverse("public:map")).content.decode()
        strings = self._template(html, "map-downloads-strings-template")

        assert (
            '<span data-string="report-copied">'
            "Report copied. Paste it into a message to send it.</span>"
        ) in strings
        assert "report-copy-failed" in strings

    def test_the_map_loads_the_report_before_the_manager(self, client: Client) -> None:
        """The manager calls ``window.pwaOfflineAudit.copyReport`` on a click."""
        html = client.get(reverse("public:map")).content.decode()

        core = html.index("js/offline_audit_core.js")
        audit = html.index("js/offline_audit.js")
        assert core < audit < html.index("map_downloads_manager.js")

    def test_still_no_link_to_the_offline_page(self, client: Client) -> None:
        """Hugo, 10 Nov 2026: a menu action, not a link to the page.

        SNOW-1582: other than the failed download's View log links, which
        open one area's log on it, and the header's network menu (Hugo,
        2 Dec 2026).
        """
        html = client.get(reverse("public:map")).content.decode()

        assert _offline_links(html) == [
            "data-network-report-link",
            "data-toast-link",
            "data-row-log-link",
        ]


@pytest.mark.django_db
class TestDownloadsSheetSaysWhatSyncIsDoing:
    """SNOW-1487: a sync says what it is doing, and a failed step says why.

    The row a sync is on gets its step, its counts and a bar; a row whose
    last sync could not add the Swiss map or the terrain data gets a notice
    with its remedy. Every word is rendered here (docs/i18n.md).
    """

    def _template(self, html: str, template_id: str) -> str:
        """The inner markup of one ``<template id=…>``."""
        return html.split(f'<template id="{template_id}">', 1)[1].split(
            "</template>", 1
        )[0]

    def _words(self, strings: str, key: str) -> str:
        """One string's words, whitespace collapsed as pwaStrings reads it."""
        tail = strings.split(f'data-string="{key}"', 1)[1]
        return " ".join(tail.split(">", 1)[1].split("</span>", 1)[0].split())

    def _page(self, client: Client) -> str:
        """The map page's markup."""
        response = client.get(reverse("public:map"))
        assert response.status_code == 200
        return response.content.decode()

    def test_every_new_word_is_in_the_strings_template(self, client: Client) -> None:
        """The row's step and its counts."""
        strings = self._template(self._page(client), "map-downloads-strings-template")

        for key, words in (
            ("row-step-map", "Saving the map"),
            ("row-step-terrain", "Saving terrain"),
            ("row-step-bulletins", "Saving bulletins"),
            ("row-step-weather", "Saving weather"),
            ("row-step-things", "Saving your trips and pins"),
            ("row-step-counts", "%(done)s of %(total)s"),
            ("inventory-swiss", "Swiss map"),
        ):
            assert self._words(strings, key) == words, key
        # SNOW-951's one sentence is gone, and SNOW-1583 took the toast.
        assert 'data-string="sync-failed"' not in strings

    def test_the_row_progress_template_renders(self, client: Client) -> None:
        """Every hook the manager fills, on design tokens."""
        progress = self._template(
            self._page(client), "map-downloads-row-progress-template"
        )

        for hook in (
            "data-row-progress",
            "data-row-progress-step",
            "data-row-progress-counts",
            "data-row-progress-track",
            "data-row-progress-bar",
        ):
            assert hook in progress
        assert 'role="progressbar"' in progress


@pytest.mark.django_db
class TestDownloadsSheetShowsWhatAnAreaHolds:
    """SNOW-1583: the dot carries the state, and a failed row says only
    "Download failed · View log".

    The sheet renders the new words (Sync now, Missing, the boundaries
    row) and none of the ones the ticket removed: the reason lines, the
    step notices, the sync result toasts and the Retry label.
    """

    def _page(self, client: Client) -> str:
        """The map page's markup."""
        response = client.get(reverse("public:map"))
        assert response.status_code == 200
        return response.content.decode()

    def _strings(self, html: str) -> str:
        """The inner markup of the sheet's strings template."""
        return html.split('<template id="map-downloads-strings-template">', 1)[1].split(
            "</template>", 1
        )[0]

    def test_the_new_words_render(self, client: Client) -> None:
        """Sync now, Missing and the boundaries row."""
        strings = self._strings(self._page(client))

        for key, words in (
            ("complete-download-row-label", "Sync %(name)s now"),
            ("inventory-missing", "Missing"),
            ("inventory-boundaries", "Region boundaries"),
        ):
            assert f'<span data-string="{key}">{words}</span>' in strings, key

    @pytest.mark.parametrize(
        "key",
        [
            "area-reason-conditions",
            "area-reason-things",
            "area-reason-terrain",
            "area-status-open-map",
            "sync-done-ready",
            "sync-done-unfinished",
            "sync-done-stopped",
            "sync-done-absent",
            "step-part-basemap",
            "step-notice-network",
            "step-notice-interrupted",
            "step-notice-budget",
            "step-notice-quota",
            "step-notice-plan",
            "step-remedy-network",
            "step-remedy-budget",
            "inventory-status-partial",
            "inventory-not-added",
            "inventory-never",
            "kind-content-incomplete",
        ],
    )
    def test_the_removed_strings_are_gone(self, client: Client, key: str) -> None:
        """No reason line, step notice, sync toast or shortfall clause."""
        assert f'data-string="{key}"' not in self._strings(self._page(client))

    def test_the_step_notice_template_is_gone(self, client: Client) -> None:
        """The notice under a row that could not add a part is removed."""
        html = self._page(client)

        assert "map-downloads-step-notice-template" not in html
        assert "data-row-step-notice" not in html

    def test_the_component_library_shows_what_the_sheet_paints(
        self, client: Client
    ) -> None:
        """The library's inventory uses the sheet's own words.

        Each status is one the sheet renders, a missing part says only
        "Missing", and every variant has the region boundaries row.
        """
        strings = self._strings(self._page(client))
        words = dict(
            re.findall(
                r'<span data-string="(inventory-[a-z-]+)">([^<]*)</span>', strings
            )
        )
        statuses = {words[key] for key in words if key.startswith("inventory-status-")}
        labels = {words[key] for key in words}

        for variant in DOWNLOADS_INVENTORY_VARIANTS:
            items = variant["context"]["items"]
            assert "Region boundaries" in [item["label"] for item in items]
            for item in items:
                assert item["status"] in statuses, item
                assert item["label"] in labels, item
                if item["status"] == words["inventory-status-missing"]:
                    assert item["value"] == words["inventory-missing"], item
                    assert item["dot"] in ("bg-sync-partial", "bg-sync-blocked"), item
                else:
                    assert item["dot"] == "bg-sync-ok", item

    def test_the_row_menu_says_sync_now_not_retry(self, client: Client) -> None:
        """A region a failed download left behind is synced, like any row."""
        html = self._page(client)
        item = html.split("data-downloads-complete", 1)[1].split("</button>", 1)[0]

        assert 'aria-label="Sync now"' in item
        assert "Sync now" in item
        assert "Retry" not in item


@pytest.mark.django_db
class TestDownloadsIsASavedTab:
    """SNOW-1518: Downloads is Saved's fifth tab, for every reader."""

    def _sheet(self, html: str) -> str:
        """The downloads sheet's opening tag."""
        match = re.search(r'<div\s+id="map-downloads-sheet"[^>]*>', html, re.S)
        assert match is not None, "#map-downloads-sheet is not on the page"
        return match.group(0)

    def _body(self, html: str) -> str:
        """The inner markup of the sheet's body template."""
        return html.split('<template id="map-downloads-body-template">', 1)[1].split(
            "</template>", 1
        )[0]

    @pytest.mark.parametrize("signed_in", [False, True])
    def test_the_sheet_is_a_left_docked_card_with_detents(
        self, client: Client, signed_in: bool
    ) -> None:
        """Docked left under search, the phone card at full, for anyone.

        Hugo, 19 Nov 2026: it opens at full, which fits its content up to
        the room under the date row, and from a Saved tab switch too.
        """
        if signed_in:
            client.force_login(UserFactory.create())
        tag = self._sheet(client.get(reverse("public:map")).content.decode())

        assert 'data-sheet-side="left"' in tag
        assert 'data-detents="peek,half,full"' in tag
        assert 'data-detent-initial="full"' in tag
        assert "data-detent-initial-wins" in tag
        assert "data-sheet-card" in tag
        # The body still scrolls between a pinned header and foot.
        assert "flex flex-col overflow-hidden" in tag

    def test_the_header_is_saved_with_downloads_checked(self, client: Client) -> None:
        """The star, "Saved" and ×, then the five tabs with Downloads checked."""
        body = self._body(client.get(reverse("public:map")).content.decode())

        assert re.search(r">\s*Saved\s*<", body)
        assert "Saved items" not in body
        values = re.findall(r'name="saved-tab"\s+value="(\w+)"', body)
        assert values == ["places", "routes", "trips", "observations", "downloads"]
        checked = re.findall(r'value="(\w+)"\s+class="peer sr-only"\s+checked', body)
        assert checked == ["downloads"]

    def test_the_menu_sits_beside_the_plus_in_the_tab_row(self, client: Client) -> None:
        """Answer 1 (Hugo): the + frames a custom area, the "…" beside it."""
        body = self._body(client.get(reverse("public:map")).content.decode())
        row = body[body.index("data-saved-tab-row") :]

        tabs_end = row.index("</fieldset>")
        plus = re.search(r'<button[^>]*data-testid="saved-add-roundel"[^>]*>', row)
        assert plus is not None
        assert re.search(r"data-panel-add(?![-\w])", plus.group(0))
        menu = row.index('id="downloads-header-menu-trigger"')
        assert tabs_end < plus.start() < menu
        # The × is on the row above, beside "Saved", not in the tab row.
        assert 'data-action="dismiss"' not in row[:menu]


@pytest.mark.django_db
class TestAFailedDownloadSaysSo:
    """SNOW-1582: "Download failed · View log", in the toast and on the row."""

    def _page(self, client: Client) -> str:
        """The map page, whitespace collapsed."""
        return " ".join(client.get(reverse("public:map")).content.decode().split())

    def _toast(self, html: str) -> str:
        """The failed-download toast's markup."""
        start = html.index('id="map-download-failed-toast"')
        return html[start : html.index("</div>", start)]

    def test_the_toast_says_download_failed_and_links_to_the_log(
        self, client: Client
    ) -> None:
        """One toast, its body two words and a plain link to /offline/."""
        toast = self._toast(self._page(client))

        assert ">Download failed</span>" in toast
        assert f'href="{reverse("public:offline_page")}"' in toast
        assert "data-toast-link" in toast
        assert ">View log</a>" in toast

    def test_the_connection_is_no_longer_blamed(self, client: Client) -> None:
        """The generic toast and the no-worker toast are gone."""
        html = self._page(client)

        assert "Download failed. Check your connection" not in html
        assert 'id="map-download-error-toast"' not in html
        assert 'id="map-download-error-toast-no-worker"' not in html
        assert "Offline maps aren't active on this page yet" not in html

    def test_the_refusals_keep_their_own_toasts(self, client: Client) -> None:
        """Quota, budget and busy still say what to do."""
        html = self._page(client)

        for toast_id in (
            "map-download-error-toast-quota",
            "map-download-error-toast-budget",
            "map-download-error-toast-busy",
        ):
            assert f'id="{toast_id}"' in html

    def test_the_failed_row_says_download_failed_with_a_view_log_link(
        self, client: Client
    ) -> None:
        """The row's template replaces "Incomplete" and its popover."""
        html = self._page(client)
        row = html.split('<template id="map-downloads-failed-template">', 1)[1]
        row = row.split("</template>", 1)[0]

        assert ">Download failed</span>" in row
        assert ">View log</a>" in row
        assert f'href="{reverse("public:offline_page")}"' in row
        assert "map-downloads-incomplete-template" not in html
        assert "data-incomplete-term" not in html
        assert "Choose Retry in the … menu" not in html
        assert "Part of the map is missing" not in html

    def test_the_rows_words_are_in_the_strings_template(self, client: Client) -> None:
        """A shell that predates the row template still has the words."""
        html = self._page(client)

        assert '<span data-string="row-failed">Download failed</span>' in html
        assert '<span data-string="row-view-log">View log</span>' in html
        assert 'data-string="kind-incomplete"' not in html
