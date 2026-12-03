"""
tests/public/test_nav_partial.py — Tests for the nav partial's two dropdowns.

Covers:
  - Staff users (is_staff=True) see the admin menu and all four links
    (component library, push demo, edit map, Django admin).
  - Non-staff users (is_staff=False) do not see the admin menu element.
  - Anonymous users (AnonymousUser) do not see the admin menu element.
  - **Every entry in the account menu**, one assertion each. Routes used
    to appear and disappear with the ``routes`` waffle flag; SNOW-724
    retired it, so the entry is now asserted unconditionally like its
    siblings.
  - The anonymous "Sign in" button, which since SNOW-826 carries the page
    the visitor is on as ``?next=`` so signing in from the nav returns them
    to it.
  - The SNOW-748 offline surfaces, split the way a phone splits aeroplane
    mode: a header SYMBOL every viewer gets, and an "Offline mode" switch
    that sets what it reports. SNOW-921 moved that switch out of the
    account menu and into the network menu the symbol opens, so BOTH are
    now rendered for every viewer — the asymmetry the earlier tests pinned
    is the thing this file now pins the removal of.
  - The SNOW-921 additions to that menu: the traffic arrows beside the
    symbol, and the flag-gated "Debug log" row.
  - The wordmark: no 3D specs for anyone since 2 Dec 2026, inside map_3d
    or not, and the logo and wordmark open the flat /map/, never 3D. No Labs entry in the account menu.
  - The logo mark before the wordmark, in every variant, and the installed
    phone app's logo-only header: the words carry `app-hidden` and an
    `app-only` sr-only "Snowdesk" keeps the link named there.

That last group is not decoration. ``docs/decisions/
account-area-navigation-lives-in-the-nav-menu.md`` makes this menu the
account area's ONLY navigation, and two pages have already shipped without
an entry in it: ``/account/observations/`` (SNOW-677) and
``/account/routes/`` (SNOW-713) were both mounted, tested and unreachable —
their tests reverse the URL directly, so a green suite said nothing about
whether a user could get there. SNOW-668 added the entries and this file is
what stops a sixth page shipping the same way.

The template is rendered in isolation via render_to_string + RequestFactory
so no database views or URL routing are needed. ``request=`` is load-bearing
rather than incidental: it builds a RequestContext, which is what runs the
context processors nav.html depends on (``nav_subscriptions``) — this
partial renders on pages that pass no context of their own, this one
included. (SNOW-802 removed ``nav_subscriptions``; the menu no longer
lists regions.)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import AnonymousUser, User
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse, set_urlconf
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.explorer.middleware import EXPLORER_URLCONF
from tests.factories import UserFactory


@pytest.fixture()
def rf() -> RequestFactory:
    """Return a Django RequestFactory."""
    return RequestFactory()


@pytest.fixture()
def staff_user(db: Any) -> User:
    """Return a staff Django user."""
    return UserFactory.create(is_staff=True)


@pytest.fixture()
def regular_user(db: Any) -> User:
    """Return a non-staff Django user."""
    return UserFactory.create(is_staff=False)


def _render_nav_for(rf: RequestFactory, user: User | AnonymousUser) -> str:
    """Render nav.html for one viewer and return the HTML.

    Attaches a session because a bare ``RequestFactory`` request has none
    and a real one always does. It was load-bearing while the nav's Routes
    entry was flag-gated — waffle reads a session when evaluating a
    percentage rollout — and SNOW-724 removed that gate; the attach stays
    because rendering a nav against a request no browser could send is a
    worse test, not because a specific line needs it today.

    Args:
        rf: The RequestFactory building the request.
        user: The viewer to render for.

    Returns:
        The rendered nav HTML.

    """
    request = rf.get("/")
    request.user = user
    SessionMiddleware(lambda _req: HttpResponse()).process_request(request)
    return render_to_string("includes/nav.html", {}, request=request)


@pytest.mark.django_db
class TestNavAdminMenu:
    """Tests for the staff-only Admin dropdown rendered inside nav.html."""

    def test_staff_sees_admin_links(self, rf: RequestFactory, staff_user: User) -> None:
        """Staff users see the admin menu and all five destination links.

        SNOW-755 made it five: the single "Edit map" item pointed only at
        ``?edit=resorts``, so the location editor had no entry point at
        all and could only be reached by typing the querystring.
        """
        request = rf.get("/")
        request.user = staff_user
        html = render_to_string("includes/nav.html", {}, request=request)
        assert 'id="admin-menu"' in html
        assert reverse("public:components_index") in html
        assert reverse("public:push_demo") in html
        assert reverse("public:map") + "?edit=resorts" in html
        assert reverse("public:map") + "?edit=locations" in html
        assert reverse("admin:index") in html

    def test_the_admin_link_is_on_the_admin_host(
        self, rf: RequestFactory, staff_user: User, settings: Any
    ) -> None:
        """SNOW-1612: with ADMIN_HOST set, "Django admin" goes to that host."""
        # config/urls.py reads ADMIN_HOST once, at import. Reverse first so
        # the root URL conf is imported with the admin mounted; were this
        # the first test to import it, every later reverse("admin:index")
        # in the run would fail.
        reverse("admin:index")
        settings.ADMIN_HOST = "admin.example.test"
        settings.SITE_BASE_URL = "https://snowdesk.example"
        request = rf.get("/")
        request.user = staff_user
        html = render_to_string("includes/nav.html", {}, request=request)
        assert 'href="https://admin.example.test/"' in html

    def test_both_editors_are_named_in_the_menu(
        self, rf: RequestFactory, staff_user: User
    ) -> None:
        """The label says which estate, because two items now share a shape.

        "Edit map" was unambiguous while there was one editor. With two it
        would say nothing about which one the item opens.
        """
        request = rf.get("/")
        request.user = staff_user
        html = render_to_string("includes/nav.html", {}, request=request)
        assert "Edit resorts" in html
        assert "Edit locations" in html

    def test_non_staff_sees_no_admin_menu(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Non-staff authenticated users do not see the admin menu."""
        request = rf.get("/")
        request.user = regular_user
        html = render_to_string("includes/nav.html", {}, request=request)
        assert 'id="admin-menu"' not in html

    def test_anonymous_sees_no_admin_menu(self, rf: RequestFactory) -> None:
        """Anonymous users do not see the admin menu."""
        request = rf.get("/")
        request.user = AnonymousUser()
        html = render_to_string("includes/nav.html", {}, request=request)
        assert 'id="admin-menu"' not in html


@pytest.mark.django_db
class TestNavObservationsLink:
    """The Observations link was removed from the nav (menu cleanup, #497)."""

    def test_link_absent(self, rf: RequestFactory) -> None:
        """The link is absent for every viewer."""
        request = rf.get("/")
        request.user = AnonymousUser()
        html = render_to_string("includes/nav.html", {}, request=request)
        assert reverse("public:observations") not in html


@pytest.mark.django_db
class TestNavAuthArea:
    """The unauthenticated auth area shows a single "Sign in" button."""

    def test_anonymous_sees_sign_in_button(self, rf: RequestFactory) -> None:
        """Anonymous users see a "Sign in" link to the sign-in page..."""
        request = rf.get("/")
        request.user = AnonymousUser()
        html = render_to_string("includes/nav.html", {}, request=request)
        assert reverse("accounts:sign_in") in html
        assert "Sign in" in html

    def test_the_sign_in_button_carries_the_current_page_as_next(
        self, rf: RequestFactory
    ) -> None:
        """SNOW-826: signing in from the nav returns the visitor here.

        The sibling above asserts only that the sign-in URL appears, which
        a bare link satisfies just as well as one carrying a destination —
        so it cannot catch this regressing. The path is asserted encoded
        and in full, query string included: an unencoded ``?`` would end
        the ``next`` value at the destination's own query string and land
        the visitor on the map for that day rather than this one.
        """
        request = rf.get("/", {"d": "2026-04-08"})
        request.user = AnonymousUser()

        html = render_to_string("includes/nav.html", {}, request=request)

        expected = f'href="{reverse("accounts:sign_in")}?next=/%3Fd%3D2026-04-08"'
        assert expected in html

    def test_the_sign_in_button_carries_a_page_with_no_query_string(
        self, rf: RequestFactory
    ) -> None:
        """The common case, where the path is its own whole destination."""
        request = rf.get("/trips/")
        request.user = AnonymousUser()

        html = render_to_string("includes/nav.html", {}, request=request)

        assert f'href="{reverse("accounts:sign_in")}?next=/trips/"' in html

    def test_anonymous_sees_no_register_link(self, rf: RequestFactory) -> None:
        """...and no standalone Register link (registration lives on sign-in)."""
        request = rf.get("/")
        request.user = AnonymousUser()
        html = render_to_string("includes/nav.html", {}, request=request)
        assert reverse("accounts:register") not in html

    def test_authenticated_sees_the_settings_link(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Authenticated users see the "Settings" menu item.

        "Subscriptions" was the entry until SNOW-802 folded the hub into the
        map's pins sheet; "My account" the one before that (SNOW-668). Inside
        /account/ the possessive carries no information.
        """
        html = _render_nav_for(rf, regular_user)
        assert reverse("accounts:settings") in html
        assert "Settings" in html
        assert "Subscriptions" not in html
        assert "My account" not in html


@pytest.mark.django_db
class TestNavAccountMenuEntries:
    """Every account page is reachable from this menu, asserted one by one.

    The regression guard for the defect SNOW-668 fixed: an account page can
    be mounted, covered by its own passing tests, and reachable only by
    typing its URL, because those tests reverse the URL rather than
    following a link. Deleting an assertion here is deleting the only thing
    that would notice.
    """

    def test_every_entry_is_present(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Trips, Downloads, Settings and Sign out — each asserted by name.

        SNOW-803 removed Favourites, Routes and Observations and SNOW-802
        Subscriptions: those are map sheets now, reached from the map's
        roundels. SNOW-823 added Trips, which is not a fourth of those —
        a trip is indexed by WHEN and the map indexes by where
        (docs/decisions/two-documents-and-a-map.md). Every entry keeps a
        positive assertion, so one cannot vanish the way the two orphaned
        pages once shipped.
        """
        html = _render_nav_for(rf, regular_user)

        for url_name, label in (
            ("public:today", "Today"),
            ("trips:list", "Trips"),
            ("accounts:settings", "Settings"),
            ("accounts:sign_out", "Sign out"),
        ):
            assert f'href="{reverse(url_name)}"' in html or (
                # Sign out is a POST form, not an anchor.
                f'action="{reverse(url_name)}"' in html
            ), url_name
            assert label in html, label

    def test_entries_render_in_the_ranked_order(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Trips, then Settings, then Sign out (SNOW-705's ranking).

        Order is the ranking, so a reshuffle is a real regression. Trips is
        a destination a signed-in user goes to; Settings is machinery they
        visit rarely; Sign out is last on the rule that was already here.
        """
        html = _render_nav_for(rf, regular_user)

        assert html.index(f'href="{reverse("trips:list")}"') < html.index(
            f'href="{reverse("accounts:settings")}"'
        )
        assert html.index(f'href="{reverse("accounts:settings")}"') < html.index(
            f'action="{reverse("accounts:sign_out")}"'
        )

    def test_today_comes_first_and_is_hidden_in_the_app(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Today heads the menu (SNOW-1497), `app-hidden` in the installed app.

        It is the page every alert opens; the phone app reaches it from its
        Today tab (Hugo, 15 Nov 2026).
        """
        html = _render_nav_for(rf, regular_user)
        today = re.search(
            r'<a[^>]*href="' + re.escape(reverse("public:today")) + r'"[^>]*>',
            html,
            re.S,
        )
        assert today and "app-hidden" in today.group(0)
        assert html.index(f'href="{reverse("public:today")}"') < html.index(
            f'href="{reverse("trips:list")}"'
        )

    def test_trips_is_hidden_in_the_installed_app(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Trips carries `app-hidden`; Settings does not (SNOW-1479).

        In the installed phone app the trips are a tab of Saved, so the avatar
        menu would be a second way to the same list. On the web it stays.
        """
        html = _render_nav_for(rf, regular_user)

        trips = re.search(
            r'<a[^>]*href="' + re.escape(reverse("trips:list")) + r'"[^>]*>',
            html,
            re.S,
        )
        settings = re.search(
            r'<a[^>]*href="' + re.escape(reverse("accounts:settings")) + r'"[^>]*>',
            html,
            re.S,
        )
        assert trips and "app-hidden" in trips.group(0)
        assert settings and "app-hidden" not in settings.group(0)

    def test_downloads_sits_between_trips_and_settings(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Downloads comes after Trips and before Settings (Hugo, 11 Nov 2026).

        He looked in this menu first for his downloaded areas; the layers
        menu's Downloaded areas row was the only way in.
        """
        html = _render_nav_for(rf, regular_user)
        downloads = f'href="{reverse("public:map")}?downloads=open"'

        assert html.index(f'href="{reverse("trips:list")}"') < html.index(downloads)
        assert html.index(downloads) < html.index(
            f'href="{reverse("accounts:settings")}"'
        )

    def test_send_feedback_sits_above_settings(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Send feedback opens /feedback/ from this page, above Settings (SNOW-1503)."""
        html = _render_nav_for(rf, regular_user)
        feedback = f'href="{reverse("feedback:feedback")}?from=%2F"'

        assert "Send feedback" in html
        assert html.index(f'href="{reverse("public:map")}?downloads=open"') < (
            html.index(feedback)
        )
        assert html.index(feedback) < html.index(
            f'href="{reverse("accounts:settings")}"'
        )

    def test_downloads_opens_the_sheet_and_shows_in_the_app(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """The link carries the sheet's opener hook and is not `app-hidden`.

        `data-downloads-open` lets the map open the sheet in place; the
        installed app is where the entry is needed most, so it stays visible.
        """
        html = _render_nav_for(rf, regular_user)

        link = re.search(
            r'<a[^>]*href="'
            + re.escape(reverse("public:map") + "?downloads=open")
            + r'"[^>]*>\s*Downloads\s*</a>',
            html,
            re.S,
        )
        assert link
        assert "data-downloads-open" in link.group(0)
        assert "app-hidden" not in link.group(0)

    def test_the_three_list_entries_are_gone(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Favourites, Routes and Observations no longer appear (SNOW-803).

        Their URLs still resolve — as permanent redirects to the map with the
        matching sheet open — but the menu must not offer a link to a
        redirect, and the map's own roundels are where those lists live.
        """
        html = _render_nav_for(rf, regular_user)
        for url_name, label in (
            ("accounts:favourites", ">Favourites<"),
            ("accounts:routes", ">Routes<"),
            ("accounts:observations", ">Observations<"),
            ("accounts:hub", ">Subscriptions<"),
        ):
            assert f'href="{reverse(url_name)}"' not in html, url_name
            assert label not in html, label

    def test_anonymous_sees_no_account_entries(self, rf: RequestFactory) -> None:
        """The whole menu is behind the authenticated branch.

        Routes is named in the loop below alongside its siblings: with no
        flag left to hide it, an entry that escaped the
        ``request.user.is_authenticated`` guard shows up here.
        """
        html = _render_nav_for(rf, AnonymousUser())

        for url_name in (
            "accounts:hub",
            "accounts:favourites",
            "accounts:routes",
            "accounts:observations",
            "accounts:settings",
        ):
            assert f'href="{reverse(url_name)}"' not in html, url_name


def _class_tokens(opening_tag: str) -> set[str]:
    """Return the class utilities on an opening tag, as whole tokens.

    ``"hidden" in tag`` is not the same question as "is this element
    hidden": a Tailwind variant such as
    ``[&::-webkit-details-marker]:hidden`` contains the substring while
    hiding only the disclosure triangle. Every ``<summary>`` in this nav
    carries exactly that, so the distinction is load-bearing here.
    """
    _, _, after = opening_tag.partition('class="')
    return set(after.partition('"')[0].split())


def _opening_tag_around(html: str, marker: str) -> str:
    """Return the whole opening tag containing ``marker``.

    The attribute a test locates an element by is rarely the first one on
    the tag, so splitting forward from it drops everything written before —
    which is where ``role`` and ``aria-checked`` live on the offline-mode
    row. This takes the tag from its own ``<`` to its own ``>``, so an
    assertion about the element's attributes cannot pass or fail on the
    order they happen to be written in.
    """
    before, _, after = html.partition(marker)
    return f"<{before.rsplit('<', 1)[1]}{marker}{after.split('>', 1)[0]}>"


@pytest.mark.django_db
class TestNavConnectivitySymbol:
    """The SNOW-748 connectivity symbol, beside the sync badge.

    The status-bar half of the aeroplane-mode model this feature follows,
    and PERMANENT: it renders on every page for every viewer, online or
    off, signed in or not, and is never ``hidden``. An earlier pass hid it
    in ``'auto'`` on the phone's-aeroplane-glyph model, which meant the one
    element telling a user whether their avalanche data was live existed
    only once it was not. Its permanence is what allowed
    ``includes/_offline_banner.html`` to be deleted.

    It is a control, but a DISCLOSURE: it is the ``<summary>`` of a native
    ``<details>``, and pressing it opens the connection-status panel
    (``includes/_connection_panel.html``) anchored beneath it — the third
    disclosure in this header, built like the two dropdowns beside it. It
    never changes the network mode — that is the switch below, and a control
    in the status area that changes the thing it reports invites exactly the
    misread that the symbol IS the switch.

    It is shown to anonymous viewers as well as signed-in ones, unlike the
    switch. The worker latches itself for anybody, so the state the symbol
    reports is one an anonymous user can be in, and the panel's CTA is
    their only way out of it; only CHOOSING the mode needs an account.
    """

    def test_anonymous_sees_the_symbol(self, rf: RequestFactory) -> None:
        """Anonymous users get it.

        Deliberate, not an oversight: an anonymous user can be latched
        offline by the worker exactly as a signed-in one can, and a state
        nothing announces is a state the user has to guess at.
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert "data-network-indicator" in html

    def test_authenticated_sees_the_symbol(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """...and so do signed-in users, in the same place."""
        html = _render_nav_for(rf, regular_user)
        assert "data-network-indicator" in html

    def test_symbol_is_never_hidden(self, rf: RequestFactory) -> None:
        """It ships visible, in the "using the network" state.

        The assertion that carries the whole rework: the banner this
        replaced only appeared once something was wrong, so a user learned
        where to look by losing their connection. A permanent mark that
        changes appearance is the stronger guarantee, and it is only
        stronger while it is actually permanent.
        """
        opening_tag = _opening_tag_around(
            _render_nav_for(rf, AnonymousUser()), "data-network-indicator"
        )
        # The class TOKEN, not the substring: the summary carries
        # ``[&::-webkit-details-marker]:hidden`` to suppress the disclosure
        # triangle, exactly as its two sibling menus do, and a substring
        # check reads that as the element hiding itself.
        assert "hidden" not in _class_tokens(opening_tag)
        assert 'data-network-state="online"' in opening_tag

    def test_symbol_is_a_disclosure_not_a_toggle(self, rf: RequestFactory) -> None:
        """``aria-expanded`` + ``aria-controls``, never ``aria-pressed``.

        SNOW-748 shipped this as a ``<button aria-pressed>`` that switched
        the network mode. It is a control again, but for a different job: it
        discloses the panel and nothing else. These assertions are what
        stops it drifting back into a mode control.
        """
        opening_tag = _opening_tag_around(
            _render_nav_for(rf, AnonymousUser()), "data-network-indicator"
        )
        assert 'aria-expanded="false"' in opening_tag
        assert 'aria-controls="pwa-connection-panel"' in opening_tag
        assert "aria-pressed" not in opening_tag

    def test_symbol_is_the_summary_of_a_native_disclosure(
        self, rf: RequestFactory
    ) -> None:
        """A ``<details data-network-panel>`` wrapping a ``<summary>``.

        The same primitive as the account and admin menus, and the reason
        this surface needs no dismissal mechanism of its own: opening,
        closing, Enter/Space and focus are the browser's, and nav.html's
        shared ``enhanceDisclosure`` script adds outside-click and Escape to
        all three alike. The first pass anchored nothing and fixed the panel
        to the bottom of the viewport instead.
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert '<details class="relative" data-network-panel>' in html
        opening_tag = _opening_tag_around(html, "data-network-indicator")
        assert opening_tag.startswith("<summary")
        assert 'id="network-indicator-toggle"' in opening_tag

    def test_symbol_carries_both_glyphs(self, rf: RequestFactory) -> None:
        """Both marks are server-rendered; the script only toggles ``hidden``.

        Building either glyph in JavaScript would put a mark on the page
        that no template ever declared, and the struck-through one would
        arrive a frame after the state it reports.
        """
        html = _render_nav_for(rf, AnonymousUser())
        element = html.split("data-network-indicator", 1)[1].split("</summary>", 1)[0]
        assert 'data-role="network-online-icon"' in element
        assert 'data-role="network-offline-icon"' in element

    def test_symbol_paints_available_online_and_muted_offline(
        self, rf: RequestFactory
    ) -> None:
        """Coloured means reaching the network; grey means not.

        The sync-status pair, whose whole purpose is "available / not
        available" — the question this symbol answers. It shipped inverted
        for one pass: the plain arcs took the muted ``text-text-3`` and the
        struck-through ones ``text-status-warning-text``, which both read
        the wrong way round (the working state was the greyed one) and
        borrowed a flash-message severity for a state that is not an error.
        A user who has chosen offline mode is not being warned.
        """
        html = _render_nav_for(rf, AnonymousUser())
        online = _class_tokens(
            _opening_tag_around(html, 'data-role="network-online-icon"')
        )
        offline = _class_tokens(
            _opening_tag_around(html, 'data-role="network-offline-icon"')
        )
        assert "text-sync-ok" in online
        assert "text-sync-off" in offline
        assert not [cls for cls in online | offline if cls.startswith("text-status-")]

    def test_symbol_has_an_accessible_name_for_each_state(
        self, rf: RequestFactory
    ) -> None:
        """The glyphs are aria-hidden, so sr-only text carries the name.

        Both ``includes/_icon_wifi.html`` and ``_icon_wifi_off.html`` set
        ``aria-hidden="true"`` on their own <svg>, which is right for a
        decorative mark and would leave this button nameless. Two names,
        one per state, rendered here and toggled by ``hidden`` — a name
        assigned from a JS literal ships English to every locale, because
        ``makemessages`` never scans ``static/js``.
        """
        html = _render_nav_for(rf, AnonymousUser())
        element = html.split("data-network-indicator", 1)[1].split("</summary>", 1)[0]
        assert "Network menu: using the network" in element
        assert "Network menu: offline" in element


@pytest.mark.django_db
class TestNavTrafficArrows:
    """The SNOW-921 traffic pair, beside the connectivity glyph.

    The header could say whether the app COULD reach the server and when it
    last DID, and nothing at all about whether anything was moving right
    now. A pan over a downloaded region and a pan spending a roaming
    connection looked identical from the top bar.

    Two arrows, one mark rotated, lit for a beat by
    ``static/js/pwa_offline.js``: up when a request goes out, down when a
    response comes back. Deliberately approximate — they answer "is
    anything moving", not "how much" — so nothing here asserts a count.

    What the assertions below pin is the part a refactor would quietly get
    wrong: that the pair is decoration in the accessibility sense and says
    so, that it is one partial rather than two drawings of the same idea,
    and that it is painted by a data attribute rather than a class the
    script builds.
    """

    def test_both_directions_render_for_every_viewer(self, rf: RequestFactory) -> None:
        """Anonymous readers get them too, like the glyph they sit beside.

        The pair belongs to the symbol, and the symbol is permanent for
        every viewer (see ``TestNavConnectivitySymbol``). Nothing about
        watching traffic needs an account.
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert 'data-traffic-arrow="up"' in html
        assert 'data-traffic-arrow="down"' in html

    def test_the_pair_is_hidden_from_assistive_technology(
        self, rf: RequestFactory
    ) -> None:
        """``aria-hidden`` on the wrapper, and no string of their own.

        Not an omission. Announcing "sent, received, sent, received" over a
        tile burst would be noise, and everything the arrows hint at is
        already said in words by the symbol's own accessible name and the
        menu's summary line. A future pass that gives them a label should
        have to delete this test and argue with it.
        """
        html = _render_nav_for(rf, AnonymousUser())
        wrapper = _opening_tag_around(html, "data-traffic-arrows")
        assert 'aria-hidden="true"' in wrapper

    def test_the_down_arrow_is_the_up_arrow_rotated(self, rf: RequestFactory) -> None:
        """One partial, two orientations — never two drawings.

        The same contract ``includes/_icon_chevron.html`` has with the row
        disclosure, and for the same reason the wifi pair has its own: a
        reader takes the difference between the two marks as meaning
        something, so the only difference allowed is the rotation.
        """
        html = _render_nav_for(rf, AnonymousUser())
        up = html.split('data-traffic-arrow="up"', 1)[1].split("</span>", 1)[0]
        down = html.split('data-traffic-arrow="down"', 1)[1].split("</span>", 1)[0]
        # The path data is identical; only the down one carries the rotation.
        assert 'd="M12 20V5"' in up
        assert 'd="M12 20V5"' in down
        assert "rotate-180" not in up
        assert "rotate-180" in down

    def test_the_pair_is_staggered_and_overlapped(self, rf: RequestFactory) -> None:
        """Shoulder to shoulder, not stacked in a column.

        The wrapper is a ``flex`` ROW: two arrows in a vertical column read
        as two separate lamps that happen to be adjacent, and the point of
        the pair is that they are not independent — a user is meant to read
        "traffic, in this direction". The stagger and the overlap that turn
        them into one transfer mark are in ``src/css/main.css`` with the
        paint, so what is pinned here is the axis, which is the half a
        stylesheet cannot put back if a later pass restacks them.
        """
        html = _render_nav_for(rf, AnonymousUser())
        classes = _class_tokens(_opening_tag_around(html, "data-traffic-arrows"))
        assert "inline-flex" in classes
        assert "flex-col" not in classes

    def test_arrows_carry_no_class_of_their_own(self, rf: RequestFactory) -> None:
        """Colour, opacity AND geometry live in ``src/css/main.css``.

        The rest state is 22% opacity with a transition either side of it,
        which Tailwind cannot express on a JS-driven state — so
        ``[data-traffic-arrow]`` owns the whole appearance and
        ``pwa_offline.js`` only sets and clears ``data-active``. That is
        what keeps a colour out of a JS class string, where ``bin/ds-lint``
        would have to catch it and a typo would not show up at all.

        The offsets went the same way rather than into Tailwind utilities
        here: they are chosen against the colour they sit next to, and a
        mark whose geometry is in one file and whose paint is in another is
        a mark nobody adjusts correctly.
        """
        html = _render_nav_for(rf, AnonymousUser())
        for direction in ("up", "down"):
            assert "class" not in _opening_tag_around(
                html, f'data-traffic-arrow="{direction}"'
            )


@pytest.mark.django_db
class TestNavConnectionPanel:
    """The SNOW-748 connection-status panel, anchored to the symbol above.

    Built first on ``includes/_toast.html`` and rebuilt here, because a toast
    is transient, system-initiated, bottom-centred and status-coloured, and
    this surface is none of those: it is user-invoked, persistent, read at
    the point that summoned it, and it describes a healthy connection as
    often as a broken one. Every complaint the toast version drew — a new
    blue, the wrong end of the screen, a "×" that was neither top-right nor
    a tap target — followed from that one wrong primitive.

    What replaces it is the shape this header already uses twice: a popover
    anchored under its disclosure, on the card tokens, closed by the shared
    ``enhanceDisclosure`` script. The tests below pin the three properties a
    later refactor would silently drop — where it is anchored, that it is
    neutral rather than status-coloured, and that its close control is a real
    44×44 target — plus the CTA, which is the only exit an anonymous reader
    has from an auto-latched service worker.
    """

    def test_panel_is_anchored_under_the_symbol(self, rf: RequestFactory) -> None:
        """Positioned like the account and admin dropdowns, not fixed.

        ``absolute right-0 top-full`` inside the ``relative`` <details> puts
        the detail under the finger that asked for it. The toast version was
        ``fixed bottom-4 left-1/2``, i.e. as far from the control as the
        screen allows, on a page whose control is in the top-right corner.
        """
        html = _render_nav_for(rf, AnonymousUser())
        classes = _class_tokens(_opening_tag_around(html, 'id="pwa-connection-panel"'))
        assert {"absolute", "right-0", "top-full"} <= classes
        assert "fixed" not in classes

    def test_panel_is_a_card_not_a_status_colour(self, rf: RequestFactory) -> None:
        """Neutral surface tokens, and no ``status-*`` paint anywhere on it.

        The toast version passed ``kind="info"``, so the panel painted itself
        ``status-info`` blue while the symbol beside it painted the same state
        ``status-warning`` amber. Neither carries a ``status-*`` colour now:
        the symbol paints the sync-status pair (see
        ``test_symbol_paints_available_online_and_muted_offline``), and the
        panel is the card the detail is read on.
        """
        html = _render_nav_for(rf, AnonymousUser())
        classes = _class_tokens(_opening_tag_around(html, 'id="pwa-connection-panel"'))
        assert {"bg-card", "border-border", "text-text-1"} <= classes
        assert not [cls for cls in classes if cls.startswith("bg-status-")]

    def test_panel_is_height_bounded_and_scrolls(self, rf: RequestFactory) -> None:
        """It floats over the map, and that rule has no exceptions here.

        ``dvh`` rather than ``vh``: ``vh`` ignores mobile browser chrome, so
        a ``vh``-bounded panel resolves taller than the visible viewport
        exactly where the bound is needed.
        """
        html = _render_nav_for(rf, AnonymousUser())
        classes = _class_tokens(_opening_tag_around(html, 'id="pwa-connection-panel"'))
        assert "max-h-[60dvh]" in classes
        assert "overflow-y-auto" in classes

    def test_the_panel_has_no_close_control(self, rf: RequestFactory) -> None:
        """Hugo, 2 Dec 2026: the "×" went; Escape and an outside tap close it.

        It sat at the end of the Network status row and pushed that row's
        value in from the edge the switches below line up on.
        """
        html = _render_nav_for(rf, AnonymousUser())
        panel = html.split('id="pwa-connection-panel"', 1)[1].split("</details>", 1)[0]
        assert "data-disclosure-close" not in panel
        assert "Dismiss" not in panel

    def test_close_control_uses_the_shared_disclosure_mechanism(
        self, rf: RequestFactory
    ) -> None:
        """Outside-click and Escape come from nav.html's own script.

        Not a third dismissal mechanism and not ``overlays.js``: the same
        script gives all three of this header's disclosures outside-click
        and Escape, so there is one answer to "how does a nav disclosure
        close".
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert "enhanceDisclosure('data-network-panel'" in html
        assert "[data-disclosure-close]" in html

    def test_panel_carries_every_state_and_the_way_back(
        self, rf: RequestFactory
    ) -> None:
        """Every message, explanation and CTA label is server-rendered.

        ``makemessages`` never scans ``static/js``, so a string set from a JS
        literal ships as English to every locale — ``bin/i18n-lint`` fails on
        exactly that. Every variant is rendered here and toggled by
        ``hidden`` in ``static/js/pwa_offline.js``. SNOW-1415 dropped the
        "last synced" clock and every explanation under the state line: the
        line says it (Hugo, in the PR).
        """
        html = _render_nav_for(rf, AnonymousUser())
        panel = html.split('id="pwa-connection-panel"', 1)[1]
        for role in (
            "online-message",
            "offline-message",
            "latched-message",
            "reconnect-label",
        ):
            assert f'data-role="{role}"' in panel
        for gone in (
            # SNOW-1420: a forced mode's way back is the switch itself.
            "resume-label",
            "synced-at",
            "online-explainer",
            "offline-explainer",
            "latched-explainer",
            "forced-explainer",
            "downloads-age",
        ):
            assert f'data-role="{gone}"' not in panel

    def test_the_way_back_ships_hidden(self, rf: RequestFactory) -> None:
        """The reconnect CTA is for the two offline modes only.

        Hidden at rest, because the page renders the online state before
        any script runs; ``pwa_offline.js`` reveals it in ``offline`` only
        (SNOW-1420: a forced mode's way back is the switch).
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert "hidden" in _class_tokens(
            _opening_tag_around(html, "data-network-reconnect")
        )

    def test_anonymous_gets_the_panel_and_its_way_back(
        self, rf: RequestFactory
    ) -> None:
        """The whole menu renders for a signed-out reader.

        The service worker latches offline for anybody, so the state this
        menu describes is one an anonymous reader can be in, and a refactor
        that folded it into the account dropdown would take it away from
        exactly the people who cannot do without it.

        SNOW-748 made the CTA below their ONLY exit from that state,
        because the "Offline mode" switch was in the account menu. SNOW-921
        ended that asymmetry by moving the switch in here — see
        ``TestNavOfflineModeSwitch`` — so an anonymous reader now has both.
        The CTA is still asserted here because it is what the panel
        promises in its own right.
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert 'id="pwa-connection-panel"' in html
        assert "data-network-reconnect" in html
        assert "Try reconnecting" in html
        assert "Use the network again" not in html

    def test_panel_ships_closed(self, rf: RequestFactory) -> None:
        """Closed at rest: the <details> has no ``open`` attribute.

        Visibility belongs to the disclosure, not to a class the script
        toggles — which is why nothing in ``pwa_offline.js`` opens or closes
        this panel any more.
        """
        html = _render_nav_for(rf, AnonymousUser())
        assert '<details class="relative" data-network-panel>' in html
        assert "data-network-panel open" not in html


@pytest.mark.django_db
class TestNavPanelHoldsNoAreas:
    """SNOW-1420: the per-area answer moved to the map's Downloads sheet.

    SNOW-1415 put one row per downloaded area in this panel, a Sync, an
    empty-state callout and a readiness mark on the header symbol. All of it
    moved (``tests/map/test_downloads_surface.py``), and the panel keeps
    the state line, the Offline mode switch and "Try reconnecting".
    """

    def _panel(self, rf: RequestFactory) -> str:
        """The rendered panel, up to the end of its disclosure."""
        html = _render_nav_for(rf, AnonymousUser())
        return html.split('id="pwa-connection-panel"', 1)[1].split("</details>", 1)[0]

    def test_no_area_rows_sync_or_empty_state(self, rf: RequestFactory) -> None:
        """Nothing of SNOW-1415's area block is left in the panel."""
        panel = self._panel(rf)
        for gone in (
            "data-network-sync",
            "data-network-ready",
            "data-network-empty",
            "data-area-status",
            "data-area-redownload",
        ):
            assert gone not in panel

    def test_the_symbol_carries_no_readiness_mark(self, rf: RequestFactory) -> None:
        """The header symbol shows signal and traffic only."""
        html = _render_nav_for(rf, AnonymousUser())
        summary = html.split("data-network-indicator", 1)[1].split("</summary>", 1)[0]
        assert "readiness-" not in summary
        assert "data-offline-readiness" not in _opening_tag_around(
            html, "data-network-indicator"
        )


@pytest.mark.django_db
class TestNavOfflineModeSwitch:
    """The "Offline mode" switch is back in the network menu (SNOW-1420).

    SNOW-921 put it here, SNOW-1415 moved it to the /offline/ debug page,
    and SNOW-1420 brought it back: it tells the service worker not to try
    the network on a radio that says it is connected but moves no data, a
    control for users rather than for debugging. The account-menu assertions
    stay: the switch must not drift there.
    """

    def test_every_viewer_gets_the_switch_in_the_panel(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Signed out and signed in alike, hidden until the script reveals it."""
        for user in (AnonymousUser(), regular_user):
            html = _render_nav_for(rf, user)
            panel = html.split('id="pwa-connection-panel"', 1)[1].split(
                "</details>", 1
            )[0]
            row = _opening_tag_around(panel, "data-network-toggle")
            assert "hidden" in _class_tokens(row)
            assert 'id="nav-offline-mode"' in panel
            assert 'for="nav-offline-mode"' in panel
            assert "Offline mode" in panel

    def test_account_menu_no_longer_carries_it(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """One switch, in one place."""
        html = _render_nav_for(rf, regular_user)
        menu = html.split('id="subscriber-menu"', 1)[1]
        assert "data-network-toggle" not in menu
        assert "nav-offline-mode" not in menu

    def test_the_account_menu_keeps_no_orphaned_divider(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """The rule the switch sat above went with it.

        The specific failure this caught: the switch was lifted out of the
        account dropdown and the ``<div class="border-t">`` that had
        separated its section from the destinations below was left behind,
        so the open menu drew a line across its own top with nothing on one
        side of it. Asserted as "the first thing in the menu is a link".
        """
        html = _render_nav_for(rf, regular_user)
        menu = html.split('id="subscriber-menu"', 1)[1]
        first_element = re.search(r"<(?!/)([a-z]+)", menu.split(">", 1)[1])
        assert first_element is not None
        assert first_element.group(1) == "a"


@pytest.mark.django_db
class TestNavDebugLinks:
    """The network menu's Offline report link and Debug log switch (Hugo, 2 Dec 2026).

    SNOW-1415 took Debug log out of this menu and SNOW-1420 left nothing
    linking to /offline/. Both came back so they are always reachable, the
    installed app included, which has no address bar and hides the footer.
    "Offline report" is for everyone (Hugo's pick); the "Debug log" switch
    follows the ``debug_log`` flag (GRP_DEBUG), as the drawer it shows does,
    and is the drawer's only on/off: there is no handle on the page.
    """

    def _panel(self, rf: RequestFactory, user: User | AnonymousUser) -> str:
        """The rendered network menu, up to the end of its disclosure."""
        html = _render_nav_for(rf, user)
        return html.split('id="pwa-connection-panel"', 1)[1].split("</details>", 1)[0]

    def test_everyone_gets_the_offline_status_link(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Signed out and signed in alike, with no flag."""
        offline = reverse("public:offline_page")
        for user in (AnonymousUser(), regular_user):
            panel = self._panel(rf, user)
            link = _opening_tag_around(panel, 'data-testid="network-offline-page"')
            assert f'href="{offline}"' in link
            assert "Offline report" in panel

    def test_no_debug_log_row_without_the_flag(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Outside GRP_DEBUG the row would open a drawer that is not there."""
        with override_flag("debug_log", active=False):
            panel = self._panel(rf, regular_user)
        assert "data-network-debug-log" not in panel
        assert "data-open-debug-log" not in panel

    @override_flag("debug_log", active=True)
    def test_the_flag_adds_a_debug_log_switch_last(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """An on/off switch for the drawer, below Offline report and a rule."""
        panel = self._panel(rf, regular_user)
        row = _opening_tag_around(panel, "data-network-debug-log")
        assert "border-t" in _class_tokens(row)
        assert 'id="nav-debug-log"' in panel
        assert 'role="switch"' in panel.split('id="nav-debug-log"', 1)[1][:200]
        assert 'for="nav-debug-log"' in panel
        assert panel.index('data-testid="network-offline-page"') < panel.index(
            "data-network-debug-log"
        )

    def test_rows_read_label_then_value(self, rf: RequestFactory) -> None:
        """Hugo, 2 Dec 2026: Network status, Offline mode, Offline report."""
        panel = self._panel(rf, AnonymousUser())
        labels = ("Network status", "Offline mode", "Offline report")
        positions = [panel.index(label) for label in labels]
        assert positions == sorted(positions)

    @override_flag("debug_log", active=True)
    def test_an_anonymous_viewer_gets_no_debug_log_row(
        self, rf: RequestFactory
    ) -> None:
        """The flag never reaches a visitor with no session (SNOW-812)."""
        assert "data-network-debug-log" not in self._panel(rf, AnonymousUser())


@pytest.mark.django_db
class TestNav3dWordmark:
    """The wordmark wears no 3D specs and opens the flat map, flag or not.

    The specs (SNOW-1451) were retired on 2 Dec 2026, with the link to
    ``/map/?view=3d``. The account menu has no Labs entry: 3D is a mode of
    the map, reached from the map itself.
    """

    @pytest.mark.parametrize("map_3d", [True, False])
    def test_signed_in_reader_gets_the_text_wordmark_to_the_flat_map(
        self, rf: RequestFactory, regular_user: User, map_3d: bool
    ) -> None:
        """Inside map_3d or not, the wordmark is text and opens /map/."""
        with (
            override_flag("map_3d", active=map_3d),
            override_flag("map_modes", active=True),
        ):
            html = _render_nav_for(rf, regular_user)
        assert 'data-testid="wordmark-3d"' not in html
        assert f'href="{reverse("public:map")}"' in html
        assert "?view=3d" not in html

    @pytest.mark.parametrize("map_3d", [True, False])
    def test_anonymous_viewer_gets_the_text_wordmark(
        self, rf: RequestFactory, map_3d: bool
    ) -> None:
        """A signed-out viewer gets no specs either, inside map_3d or not."""
        with override_flag("map_3d", active=map_3d):
            html = _render_nav_for(rf, AnonymousUser())
        assert 'data-testid="wordmark-3d"' not in html
        assert "?view=3d" not in html

    def test_the_account_menu_has_no_labs_entry(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """3D is a map mode now, so the menu offers no "3D map" Labs row."""
        with (
            override_flag("map_3d", active=True),
            override_flag("map_modes", active=True),
        ):
            html = _render_nav_for(rf, regular_user)
        assert "Labs" not in html
        assert reverse("public:map_3d") not in html


def _wordmark_link(html: str) -> str:
    """Return the nav's wordmark ``<a>``, from its opening tag to its close.

    Args:
        html: The rendered nav.

    Returns:
        The wordmark link's markup.

    """
    match = re.search(
        r'<a\s[^>]*>\s*<svg[^>]*data-testid="nav-logo".*?</a>', html, re.S
    )
    assert match, "no wordmark link with the logo mark"
    return match.group(0)


@pytest.mark.django_db
class TestNavLogoMark:
    """The logo mark stands before the wordmark; the installed phone app drops the words."""

    @pytest.mark.parametrize("map_3d", [True, False])
    def test_the_logo_comes_before_the_words(
        self, rf: RequestFactory, map_3d: bool
    ) -> None:
        """Text or 3D, the link opens with the mark, then the words."""
        with override_flag("map_3d", active=map_3d):
            link = _wordmark_link(_render_nav_for(rf, AnonymousUser()))
        assert link.index('data-testid="nav-logo"') < link.index(
            'data-testid="nav-wordmark-words"'
        )

    def test_the_mark_is_the_favicons_peaks_and_decorative(
        self, rf: RequestFactory
    ) -> None:
        """The mark draws favicon.svg's peaks and is hidden from assistive tech."""
        link = _wordmark_link(_render_nav_for(rf, AnonymousUser()))
        favicon = (_static_dir() / "favicon.svg").read_text()
        peaks = re.search(r'<path d="([^"]+)"', favicon)
        assert peaks and f'd="{peaks.group(1)}"' in link
        logo = re.search(r'<svg[^>]*data-testid="nav-logo"[^>]*>', link)
        assert logo and 'aria-hidden="true"' in logo.group(0)

    def test_the_installed_app_hides_the_words_and_keeps_the_name(
        self, rf: RequestFactory
    ) -> None:
        """The words are `app-hidden`; an `app-only` sr-only span names the link."""
        link = _wordmark_link(_render_nav_for(rf, AnonymousUser()))
        words = re.search(r'<span[^>]*data-testid="nav-wordmark-words"[^>]*>', link)
        assert words and "app-hidden" in words.group(0)
        assert '<span class="sr-only app-only">Snowdesk</span>' in link


def _static_dir() -> Path:
    """Return the repository's ``static/`` directory."""
    return Path(django_settings.BASE_DIR) / "static"


_SITE = "https://snowdesk.example"


def _render_explorer_nav_for(rf: RequestFactory, user: User | AnonymousUser) -> str:
    """Render nav.html in its explorer mode, under the explorer's URL conf.

    The thread's URL conf is the explorer's while it renders, as it is on
    gpx.snowdesk.info, so a ``{% url %}`` naming a main-site route would
    raise ``NoReverseMatch`` here exactly as it would there.

    Args:
        rf: The RequestFactory building the request.
        user: The viewer to render for.

    Returns:
        The rendered nav HTML.

    """
    request = rf.get("/")
    request.user = user
    SessionMiddleware(lambda _req: HttpResponse()).process_request(request)
    set_urlconf(EXPLORER_URLCONF)
    try:
        return render_to_string(
            "includes/nav.html",
            {"explorer": True, "explorer_href": "/"},
            request=request,
        )
    finally:
        set_urlconf(None)


def _account_menu(html: str) -> str:
    """Return the account menu's markup, from its opening tag to its </div>."""
    match = re.search(
        r'<div\s+id="subscriber-menu".*?</form>\s*</div>', html, re.DOTALL
    )
    assert match is not None, "no account menu"
    return match.group(0)


@pytest.mark.django_db
class TestNavExplorerAccountArea:
    """SNOW-1541: the explorer's header carries the account menu or Sign in.

    The session cookie is shared across snowdesk.info, so a reader signed in
    there is signed in on gpx.snowdesk.info and sees the same avatar. Every
    link goes back to snowdesk.info, since the explorer has none of those
    pages, and Sign out posts there.
    """

    @pytest.fixture(autouse=True)
    def _site(self, settings: Settings) -> None:
        """Point SITE_BASE_URL at a test origin, with a trailing slash."""
        settings.SITE_BASE_URL = f"{_SITE}/"

    def test_signed_in_sees_the_avatar(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """The same avatar disclosure as the main site's, lettered by email."""
        html = _render_explorer_nav_for(rf, regular_user)

        assert 'id="subscriber-menu-toggle"' in html
        assert "data-subscriber-menu" in html
        assert regular_user.email[0].upper() in html
        assert 'id="nav-sign-in"' not in html

    def test_every_menu_link_is_on_snowdesk(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Every href and the form's action start with SITE_BASE_URL."""
        menu = _account_menu(_render_explorer_nav_for(rf, regular_user))
        targets = re.findall(r'(?:href|action)="([^"]*)"', menu)

        assert len(targets) == 6
        for target in targets:
            assert target.startswith(f"{_SITE}/"), target
        for url_name in (
            "public:today",
            "trips:list",
            "feedback:feedback",
            "accounts:settings",
        ):
            assert f'href="{_SITE}{reverse(url_name)}"' in menu, url_name
        assert f'href="{_SITE}{reverse("public:map")}?downloads=open"' in menu

    def test_sign_out_posts_to_snowdesk(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Sign out is a POST to snowdesk.info carrying a CSRF token."""
        menu = _account_menu(_render_explorer_nav_for(rf, regular_user))
        form = re.search(r"<form\b[^>]*>(.*?)</form>", menu, re.DOTALL)

        assert form is not None
        assert 'method="post"' in form.group(0)
        assert f'action="{_SITE}{reverse("accounts:sign_out")}"' in form.group(0)
        assert 'name="csrfmiddlewaretoken"' in form.group(1)
        assert "Sign out" in form.group(1)

    def test_no_install_row(self, rf: RequestFactory, regular_user: User) -> None:
        """The explorer is not the app, so the menu offers no install."""
        html = _render_explorer_nav_for(rf, regular_user)

        assert 'data-testid="account-menu-install"' not in html
        assert "Install the app" not in html

    def test_staff_see_no_admin_menu(
        self, rf: RequestFactory, staff_user: User
    ) -> None:
        """The admin menu stays on the main site."""
        html = _render_explorer_nav_for(rf, staff_user)

        assert 'id="subscriber-menu-toggle"' in html
        assert "data-admin-menu>" not in html

    def test_signed_out_sees_sign_in_on_snowdesk(self, rf: RequestFactory) -> None:
        """Sign in goes to snowdesk.info's sign-in page, with no ?next=."""
        html = _render_explorer_nav_for(rf, AnonymousUser())
        button = _opening_tag_around(html, 'id="nav-sign-in"')

        assert f'href="{_SITE}{reverse("accounts:sign_in")}"' in button
        assert "Sign in" in html
        assert 'id="subscriber-menu-toggle"' not in html

    def test_the_main_sites_menu_is_unchanged(
        self, rf: RequestFactory, regular_user: User
    ) -> None:
        """Outside the explorer the links stay paths and Install stays in."""
        menu = _account_menu(_render_nav_for(rf, regular_user))

        assert _SITE not in menu
        assert f'href="{reverse("public:today")}"' in menu
        assert f'action="{reverse("accounts:sign_out")}"' in menu
        assert 'href="/feedback/?from=%2F"' in menu
        assert 'data-testid="account-menu-install"' in menu


@pytest.mark.django_db
class TestNavTopBarRoundels:
    """Every icon control in the top bar is one size: a ``.nav-roundel``.

    Hugo's phone screenshot (3 Dec 2026) showed the full map toggle as a
    40px raised disc beside 28px flat marks. Every header control now
    carries the one shared class, and none keeps a size of its own.
    """

    _TOGGLES = (
        'id="network-indicator-toggle"',
        'id="subscriber-menu-toggle"',
        'id="admin-menu-toggle"',
    )

    def test_every_header_control_is_a_nav_roundel(
        self, rf: RequestFactory, staff_user: User
    ) -> None:
        """The network menu, the avatar and the cog share one class."""
        html = _render_nav_for(rf, staff_user)

        for marker in self._TOGGLES:
            tokens = _class_tokens(_opening_tag_around(html, marker))
            assert "nav-roundel" in tokens, marker
            assert "hover-affordance" in tokens, marker
            assert not tokens & {"w-7", "h-7", "h-8", "w-8"}, marker

    def test_the_map_header_controls_are_nav_roundels(
        self, rf: RequestFactory, staff_user: User
    ) -> None:
        """Full map, Locate me and the compass are the same roundel."""
        request = rf.get("/map/")
        request.user = staff_user
        SessionMiddleware(lambda _req: HttpResponse()).process_request(request)
        html = render_to_string(
            "includes/nav.html", {"map_controls": True}, request=request
        )

        for marker in (
            'id="map-full-toggle"',
            'id="map-full-locate"',
            'id="map-full-compass"',
        ):
            tokens = _class_tokens(_opening_tag_around(html, marker))
            assert "nav-roundel" in tokens, marker
        assert "map-header-roundel" not in html

    def test_one_rule_sizes_the_roundel(self) -> None:
        """``.nav-roundel`` is defined once, in main.css, at 40px."""
        css = Path(django_settings.BASE_DIR, "src/css/main.css").read_text()
        rule = re.search(r"\.nav-roundel \{([^}]*)\}", css)

        assert rule is not None
        assert "width: 40px;" in rule.group(1)
        assert "height: 40px;" in rule.group(1)
        assert "box-shadow: var(--shadow-glass);" in rule.group(1)
        map_css = Path(django_settings.BASE_DIR, "static/css/map.css").read_text()
        assert ".map-header-roundel" not in map_css

    def test_full_map_on_a_phone_keeps_the_logo_and_drops_the_words(
        self,
    ) -> None:
        """The words go visually in full map below 640px, never ``display: none``."""
        css = Path(django_settings.BASE_DIR, "static/css/map.css").read_text()
        rule = re.search(r"html\[data-full-map\] \.nav-wordmark-words \{([^}]*)\}", css)

        assert rule is not None
        assert "display: none" not in rule.group(1)
        assert "clip-path: inset(50%);" in rule.group(1)
