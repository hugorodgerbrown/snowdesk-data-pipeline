"""
tests/design_system/test_components_partials.py — Tests for the new component partials.

Covers:
  _button.html     — all three variants × both sizes, full_width, is_anchor,
                     extra_classes, button_id, button_type default.
  _card.html       — chrome classes present, padding forwarded, center flag,
                     extra classes, inner content preserved.
  _status_page.html — rendered via real child templates (manage_sent,
                     link_expired, account_deleted) using the test client;
                     asserts on structural chrome and content.

Follows the pattern in tests/public/test_nav_partial.py: render_to_string
for partials, test client for full-page templates.
"""

from __future__ import annotations

import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.template.loader import render_to_string
from django.test import Client, RequestFactory

from apps.public.templatetags.components import (
    _button_chrome_classes,
    _card_chrome_classes,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture()
def rf() -> RequestFactory:
    """Return a Django RequestFactory."""
    return RequestFactory()


@pytest.fixture()
def anon_request(rf: RequestFactory) -> HttpRequest:
    """Return a GET request with an anonymous user attached."""
    request = rf.get("/")
    request.user = AnonymousUser()
    return request


# ---------------------------------------------------------------------------
# Helper function unit tests (pure Python, no DB)
# ---------------------------------------------------------------------------


class TestButtonChromeClasses:
    """Unit tests for the _button_chrome_classes helper."""

    def test_primary_standard_anchor(self) -> None:
        """Primary standard anchor includes bg-text-1, size and inline-block."""
        cls = _button_chrome_classes("primary", "standard", False, True)
        assert "bg-text-1" in cls
        assert "text-card" in cls
        assert "px-5 py-2.5" in cls
        assert "inline-block" in cls
        assert "w-full" not in cls

    def test_primary_compact_button(self) -> None:
        """Primary compact button uses smaller padding, no inline-block."""
        cls = _button_chrome_classes("primary", "compact", False, False)
        assert "px-4 py-2" in cls
        assert "inline-block" not in cls

    def test_secondary_standard(self) -> None:
        """Secondary variant includes border-text-1 and bg-card."""
        cls = _button_chrome_classes("secondary", "standard", False, True)
        assert "bg-card" in cls
        assert "border-text-1" in cls
        assert "text-text-1" in cls

    def test_ghost_standard(self) -> None:
        """Ghost variant includes border-text-3/30 and text-text-2."""
        cls = _button_chrome_classes("ghost", "standard", False, False)
        assert "border-text-3/30" in cls
        assert "text-text-2" in cls

    def test_destructive_is_outlined_not_filled(self) -> None:
        """SNOW-746: destructive draws the status-error colour on the border.

        Outlined, not filled — the settings page's Delete account row sits
        among quiet outlines, and a solid red button there would be the
        loudest thing on the page. The fill belongs to hover only.
        """
        cls = _button_chrome_classes("destructive", "compact", False, False)
        assert "border-status-error-text" in cls
        assert "text-status-error-text" in cls
        assert "hover:bg-status-error-bg" in cls

    def test_destructive_is_distinguishable_from_ghost(self) -> None:
        """The delete control must not resolve to the same chrome as Reset.

        Both sit on the settings page; if the variants collapsed, the page
        would offer two identical-looking buttons for a reversible and an
        irreversible action.
        """
        destructive = _button_chrome_classes("destructive", "compact", False, False)
        ghost = _button_chrome_classes("ghost", "compact", False, False)
        assert destructive != ghost

    def test_accent_is_filled_in_the_interactive_blue(self) -> None:
        """SNOW-848: the control that saves somebody else's object.

        Filled, unlike ``destructive``, and in accent rather than the ink
        ``primary`` uses. The trip page's links and its w3w address are
        already accent; its one filled control matches its own page rather
        than importing the black CTA from the account forms.
        """
        cls = _button_chrome_classes("accent", "compact", False, False)
        assert "bg-accent" in cls
        assert "text-accent-text" in cls
        assert "hover:bg-accent-hover" in cls

    def test_accent_is_distinguishable_from_primary(self) -> None:
        """Two filled variants that resolved to one chrome would make the
        distinction the docstring above draws invisible.
        """
        accent = _button_chrome_classes("accent", "compact", False, False)
        primary = _button_chrome_classes("primary", "compact", False, False)
        assert accent != primary

    def test_full_width(self) -> None:
        """full_width=True appends w-full."""
        cls = _button_chrome_classes("primary", "standard", True, False)
        assert "w-full" in cls

    def test_unknown_variant_falls_back_to_primary(self) -> None:
        """An unrecognised variant name falls back to primary styling."""
        cls = _button_chrome_classes("nonexistent", "standard", False, False)
        assert "bg-text-1" in cls


class TestCardChromeClasses:
    """Unit tests for the _card_chrome_classes helper."""

    def test_default_chrome_present(self) -> None:
        """Default call produces all four chrome classes."""
        cls = _card_chrome_classes("p-6", False, "")
        assert "bg-card" in cls
        assert "rounded-card" in cls
        assert "border-text-3/10" in cls
        assert "shadow-sm" in cls
        assert "p-6" in cls

    def test_center_adds_text_center(self) -> None:
        """center=True appends text-center."""
        cls = _card_chrome_classes("p-6", True, "")
        assert "text-center" in cls

    def test_extra_appended(self) -> None:
        """extra string is appended verbatim."""
        cls = _card_chrome_classes("p-4", False, "mb-3 passkey-card")
        assert "mb-3" in cls
        assert "passkey-card" in cls

    def test_no_center_by_default(self) -> None:
        """center=False does not produce text-center."""
        cls = _card_chrome_classes("p-8", False, "")
        assert "text-center" not in cls


# ---------------------------------------------------------------------------
# _button.html partial rendering
# ---------------------------------------------------------------------------


class TestButtonPartial:
    """Tests for the _button.html partial template."""

    def test_primary_anchor_renders_a_tag(self) -> None:
        """href supplied → renders an <a> with primary classes and inline-block."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Click me", "href": "/foo/", "variant": "primary"},
        )
        assert "<a" in html
        assert 'href="/foo/"' in html
        assert "bg-text-1" in html
        assert "text-card" in html
        assert "inline-block" in html
        assert "<button" not in html

    def test_primary_button_renders_button_tag(self) -> None:
        """No href → renders a <button> with type=submit."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Submit", "variant": "primary"},
        )
        assert "<button" in html
        assert "submit" in html
        assert "<a" not in html
        assert "inline-block" not in html

    def test_secondary_anchor(self) -> None:
        """secondary variant anchor includes border-text-1."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Map", "href": "/map/", "variant": "secondary"},
        )
        assert "border-text-1" in html
        assert "bg-card" in html

    def test_ghost_standard(self) -> None:
        """ghost variant button includes border-text-3/30."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Passkey", "variant": "ghost"},
        )
        assert "border-text-3/30" in html
        assert "text-text-2" in html

    def test_destructive_button(self) -> None:
        """SNOW-746: destructive variant button carries the status-error border."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Delete account", "variant": "destructive"},
        )
        assert "border-status-error-text" in html
        assert "text-status-error-text" in html

    def test_compact_size(self) -> None:
        """size=compact uses px-4 py-2 padding."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Subscribe", "variant": "primary", "size": "compact"},
        )
        assert "px-4 py-2" in html
        assert "px-5 py-2.5" not in html

    def test_full_width(self) -> None:
        """full_width=True adds w-full."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Confirm", "variant": "primary", "full_width": True},
        )
        assert "w-full" in html

    def test_extra_classes_appended(self) -> None:
        """extra_classes value is appended to the class attribute."""
        html = render_to_string(
            "includes/_button.html",
            {
                "label": "Subscribe",
                "variant": "primary",
                "size": "compact",
                "extra_classes": "whitespace-nowrap",
            },
        )
        assert "whitespace-nowrap" in html

    def test_button_id_rendered(self) -> None:
        """button_id is rendered as an auto-escaped ``id`` attribute."""
        html = render_to_string(
            "includes/_button.html",
            {
                "label": "Passkey",
                "variant": "ghost",
                "button_type": "button",
                "button_id": "btn-passkey",
            },
        )
        assert 'id="btn-passkey"' in html
        assert 'type="button"' in html

    def test_button_type_default_is_submit(self) -> None:
        """button_type defaults to submit when not supplied."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "Go", "variant": "primary"},
        )
        assert "submit" in html

    def test_label_present(self) -> None:
        """The label string appears as button text."""
        html = render_to_string(
            "includes/_button.html",
            {"label": "View a sample bulletin →", "href": "#", "variant": "primary"},
        )
        assert "View a sample bulletin" in html


# ---------------------------------------------------------------------------
# _card.html partial rendering
# ---------------------------------------------------------------------------


class TestCardPartial:
    """Tests for the _card.html showcase partial."""

    def test_default_p6_chrome(self) -> None:
        """p-6 card has all four chrome classes."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "My title", "body": "My body", "padding": "p-6"},
        )
        assert "bg-card" in html
        assert "rounded-card" in html
        assert "border-text-3/10" in html
        assert "shadow-sm" in html
        assert "p-6" in html

    def test_padding_forwarded(self) -> None:
        """Custom padding value appears in the rendered class attribute."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "T", "body": "B", "padding": "px-5 py-4"},
        )
        assert "px-5 py-4" in html

    def test_center_adds_text_center(self) -> None:
        """center=True appends text-center to the wrapper div."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "T", "body": "B", "padding": "p-8", "center": True},
        )
        assert "text-center" in html

    def test_no_center_by_default(self) -> None:
        """No center kwarg → text-center absent."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "T", "body": "B", "padding": "p-6"},
        )
        assert "text-center" not in html

    def test_inner_content_preserved(self) -> None:
        """Title and body text appear inside the rendered card."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "Hello card", "body": "This is the body.", "padding": "p-6"},
        )
        assert "Hello card" in html
        assert "This is the body." in html

    def test_extra_classes_forwarded(self) -> None:
        """extra kwarg classes appear on the wrapper div."""
        html = render_to_string(
            "includes/_card.html",
            {"title": "T", "body": "B", "padding": "p-4", "extra": "mb-3 foo-bar"},
        )
        assert "mb-3" in html
        assert "foo-bar" in html


# ---------------------------------------------------------------------------
# Status page children rendered via test client
# ---------------------------------------------------------------------------


@pytest.mark.django_db
class TestStatusPageChildren:
    """Tests for templates that extend _status_page.html.

    Uses the test client so URL resolution and context processors work
    correctly (mirrors the approach in test_nav_partial.py for full-page
    templates rather than partials).
    """

    def test_manage_sent_renders_status_shell(self, client: Client) -> None:
        """manage_sent.html renders the centred flex shell and card chrome."""
        # manage_sent is rendered by manage_view on unauthenticated POST;
        # render directly via render_to_string with a request so context
        # processors fire, then check structural classes.
        rf = RequestFactory()
        request = rf.get("/")
        request.user = AnonymousUser()
        html = render_to_string("accounts/manage_sent.html", {}, request=request)
        assert "min-h-[80vh]" in html
        assert "bg-card" in html
        assert "rounded-card" in html
        assert "Check your inbox" in html
        # No CTA block rendered. Scope the check to the status card column
        # (marked by `max-w-md`) so the nav's own "Sign in" anchor button —
        # which legitimately carries `inline-block` for anonymous viewers —
        # does not register as a false CTA.
        status_card = html.split("max-w-md", 1)[1]
        assert "inline-block" not in status_card

    def test_link_expired_has_cta_button(self, anon_request: HttpRequest) -> None:
        """link_expired.html renders the 'Request a new link' primary anchor."""
        html = render_to_string("accounts/link_expired.html", {}, request=anon_request)
        assert "This link has expired" in html
        assert "Request a new link" in html
        assert "inline-block" in html

    def test_account_deleted_has_cta_button(self, anon_request: HttpRequest) -> None:
        """account_deleted.html renders the 'Back to Snowdesk' anchor."""
        html = render_to_string(
            "accounts/account_deleted.html", {}, request=anon_request
        )
        assert "Your account has been deleted" in html
        assert "Back to Snowdesk" in html
        assert "inline-block" in html

    def test_all_status_pages_share_chrome(self, anon_request: HttpRequest) -> None:
        """All three status pages share the same flex + card wrapper classes.

        SNOW-707 removed a fourth, ``manage_saved.html`` — an orphan left
        by SNOW-802 that no view rendered and that still announced
        "Subscriptions saved".
        """
        templates = [
            "accounts/manage_sent.html",
            "accounts/link_expired.html",
            "accounts/account_deleted.html",
        ]
        for tpl in templates:
            html = render_to_string(tpl, {}, request=anon_request)
            assert "min-h-[80vh]" in html, f"{tpl}: missing flex shell"
            assert "max-w-md" in html, f"{tpl}: missing max-w-md"
            assert "bg-card" in html, f"{tpl}: missing card chrome"
            assert "rounded-card" in html, f"{tpl}: missing card chrome"


class TestComponentLibraryWeatherIcons:
    """Every weather icon a library fixture names must be a real file.

    SNOW-781: the day-strip fixture built its filename as
    ``f"{icon_bucket}-day.svg"``, which was then right for eleven of the
    twelve icon buckets and wrong for ``cloudy`` — the one that shipped a
    single file rather than a day/night pair. The library rendered a broken
    image for the Overcast column, and no test noticed because every
    assertion was about markup rather than about whether the asset existed.
    That strip is now the day picker and the day line (SNOW-789); the helper
    the fixtures share is the same one, so the trap is too — and SNOW-791
    widened it, since the current set draws a pair for two buckets only.

    This walks the filenames the fixtures actually carry, so it covers the
    hand-written ones as well as the derived ones.
    """

    def _icon_names(self) -> set[str]:
        """Collect every icon filename the weather fixtures name.

        Returns:
            The set of basenames, e.g. ``{"cloudy.svg", "clear-day.svg"}``.

        """
        from apps.design_system._component_fixtures import (
            WEATHER_DAY_LINE_VARIANTS,
            WEATHER_DAY_PICKER_VARIANTS,
            WEATHER_PANEL_VARIANTS,
        )

        names: set[str] = set()
        for variant in WEATHER_DAY_PICKER_VARIANTS:
            for day in variant["context"]["panel"]["days"]:
                names.add(day["icon_filename"])
        for variant in WEATHER_DAY_LINE_VARIANTS:
            names.add(variant["context"]["day"]["icon_filename"])
        for variant in WEATHER_PANEL_VARIANTS:
            display = variant["context"]["weather_display"]
            if display.get("icon_filename"):
                names.add(display["icon_filename"])
        return names

    def test_the_fixtures_name_icons_that_exist(self) -> None:
        """No fixture asks for an icon that is not on disk."""
        from django.conf import settings

        from apps.weather.icon_sets import active_icon_dir

        names = self._icon_names()
        assert names, "fixtures named no icons — the walk is broken, not clean"
        icon_dir = settings.BASE_DIR / "static" / active_icon_dir()
        missing = sorted(name for name in names if not (icon_dir / name).is_file())
        assert not missing, f"fixtures name icons that do not exist: {missing}"

    def test_every_resolvable_filename_exists_on_disk(self) -> None:
        """Every bucket resolves, at either hour, to a file that is there.

        Wider than the fixture walk above, and deliberately so: that one
        covers the filenames the library HAPPENS to name, which is why
        SNOW-781's broken Overcast column reached the page. This one covers
        the helper's whole output — 12 buckets by two times of day — so a
        bucket no fixture exercises cannot go missing quietly.
        """
        from django.conf import settings

        from apps.weather.icon_sets import active_icon_dir
        from apps.weather.services.weather_display import (
            WEATHER_ICON_BUCKETS,
            weather_icon_filename,
        )

        icon_dir = settings.BASE_DIR / "static" / active_icon_dir()
        resolved = {
            weather_icon_filename(bucket, time_of_day)
            for bucket in WEATHER_ICON_BUCKETS
            for time_of_day in ("day", "night")
        }
        assert resolved, "the helper resolved nothing — the walk is broken, not clean"
        missing = sorted(name for name in resolved if not (icon_dir / name).is_file())
        assert not missing, f"buckets resolve to icons that do not exist: {missing}"

    def test_single_file_buckets_resolve_to_one_file_at_either_hour(self) -> None:
        """A bucket with no day/night pair must not have one invented for it.

        Ten of the twelve buckets ship a single drawing: the icon set draws
        a day/night variant only where a sun or a moon appears, so weather
        in front of a cloud is one file (SNOW-791). This asserted ``cloudy``
        alone until then, which would still have passed while stating
        something false.
        """
        from apps.weather.services.weather_display import (
            WEATHER_ICON_BUCKETS,
            WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT,
            weather_icon_filename,
        )

        single = [
            bucket
            for bucket in WEATHER_ICON_BUCKETS
            if bucket not in WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT
        ]
        assert len(single) == 10, "the single-file set changed — is that intended?"
        for bucket in single:
            assert weather_icon_filename(bucket, "day") == f"{bucket}.svg"
            assert weather_icon_filename(bucket, "night") == f"{bucket}.svg"

    def test_paired_buckets_resolve_to_a_distinct_file_per_hour(self) -> None:
        """The two buckets that DO have a pair resolve to different files."""
        from apps.weather.services.weather_display import (
            WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT,
            weather_icon_filename,
        )

        assert WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT == {"clear", "partly_cloudy"}
        for bucket in WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT:
            assert weather_icon_filename(bucket, "day") == f"{bucket}-day.svg"
            assert weather_icon_filename(bucket, "night") == f"{bucket}-night.svg"


# ---------------------------------------------------------------------------
# SNOW-1479 — icon segmented options, the Saved tabs and their fixtures
# ---------------------------------------------------------------------------


class TestIconSegmentedOption:
    """includes/_segmented_option.html with an ``icon_template``."""

    def _render(self, checked: bool) -> str:
        return render_to_string(
            "includes/_segmented_option.html",
            {
                "name": "saved-tab",
                "value": "routes",
                "label": "Routes",
                "icon_template": "includes/_icon_route.html",
                "checked": checked,
            },
        )

    def test_the_label_is_in_the_accessible_name_on_every_option(self) -> None:
        """Inside the <label> that wraps the radio, so it names it, checked or not."""
        for checked in (False, True):
            html = self._render(checked)
            assert html.index("<label") < html.index("Routes") < html.index("</label>")
            assert '<span class="sr-only" data-segmented-label>' in html

    def test_the_glyph_alone_is_drawn_checked_or_not(self) -> None:
        """Hugo, 18 Nov 2026: the Saved title names the tab, not the tab."""
        for checked in (False, True):
            html = self._render(checked)
            assert "not-sr-only" not in html
            assert "<svg" in html
            assert 'aria-hidden="true"' in html

    def test_a_text_option_is_unchanged(self) -> None:
        html = render_to_string(
            "includes/_segmented_option.html",
            {"name": "theme", "value": "dark", "label": "Dark"},
        )
        assert "sr-only group-has-checked" not in html
        assert 'class="cursor-pointer"' in html


class TestSavedTabs:
    """includes/_saved_tabs.html: five icon tabs, one checked (SNOW-1479, -1518)."""

    def test_five_tabs_in_order_and_the_current_one_checked(self) -> None:
        html = render_to_string(
            "includes/_saved_tabs.html",
            {"saved_tab": "trips", "favourites_eligible": True},
        )
        values = re.findall(r'name="saved-tab"\s+value="(\w+)"', html)
        assert values == ["places", "routes", "trips", "observations", "downloads"]
        checked = re.findall(r'value="(\w+)"\s+class="peer sr-only"\s+checked', html)
        assert checked == ["trips"]
        # SNOW-1481: drawn on every screen, not the installed app alone.
        assert "app-only" not in html

    def test_a_reader_who_is_not_signed_in_gets_all_five(self) -> None:
        """SNOW-1518: Trips is offered signed out; its sheet asks them to sign in."""
        html = render_to_string("includes/_saved_tabs.html", {"saved_tab": "places"})
        values = re.findall(r'name="saved-tab"\s+value="(\w+)"', html)
        assert values == ["places", "routes", "trips", "observations", "downloads"]

    def test_downloads_wears_the_frame_glyph_and_can_be_checked(self) -> None:
        html = render_to_string("includes/_saved_tabs.html", {"saved_tab": "downloads"})
        checked = re.findall(r'value="(\w+)"\s+class="peer sr-only"\s+checked', html)
        assert checked == ["downloads"]
        option = html[html.index('value="downloads"') :]
        assert "M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2" in option
        assert ">Downloads<" in option
        assert "app-only" not in html

    def test_each_tab_wears_its_content_types_one_icon(self) -> None:
        """SNOW-1521: Places is the pin, Trips the two people.

        Each option carries the partial its content type uses everywhere,
        so the tab, the rail and the panel cannot disagree.
        """
        html = render_to_string("includes/_saved_tabs.html", {"saved_tab": "places"})
        glyphs = {
            "places": "includes/_icon_pin.html",
            "routes": "includes/_icon_route.html",
            "trips": "includes/_icon_trip.html",
            "observations": "includes/_icon_observation.html",
            "downloads": "includes/_icon_downloads.html",
        }
        for value, partial in glyphs.items():
            option = html[html.index(f'value="{value}"') :]
            option = option[: option.index("</label>")]
            body = render_to_string(partial).split(">", 1)[1].strip()[:60]
            assert body in option, value
        places = html[html.index('value="places"') :]
        assert "6.5 6.5 0 1 0-13 0" in places[: places.index("</label>")]
        trips = html[html.index('value="trips"') :]
        assert 'd="M2.5 20a6.5 6.5 0 0 1 13 0"' in trips[: trips.index("</label>")]


class TestTheSavedRailSharesTheTabs:
    """SNOW-1520: the rail and the tabs loop over one list, in one order."""

    @staticmethod
    def _rail(context: dict[str, object]) -> str:
        return render_to_string("public/partials/_map_saved_rail.html", context)

    @pytest.mark.parametrize("favourites_eligible", [True, False])
    def test_the_rail_offers_what_the_tabs_offer_in_their_order(
        self, favourites_eligible: bool
    ) -> None:
        """Signed in or out (SNOW-1518: all five either way)."""
        context = {"saved_tab": "places", "favourites_eligible": favourites_eligible}
        tabs = re.findall(
            r'name="saved-tab"\s+value="(\w+)"',
            render_to_string("includes/_saved_tabs.html", context),
        )
        rail = re.findall(r'data-saved-choice="(\w+)"', self._rail(context))
        assert (
            rail == tabs == ["places", "routes", "trips", "observations", "downloads"]
        )

    def test_each_roundel_wears_its_tab_glyph(self) -> None:
        """The icon partial is the tab's, so the two cannot drift."""
        from apps.public.templatetags.components import saved_choices

        html = self._rail({})
        for choice in saved_choices():
            glyph = render_to_string(choice["icon_template"], {"size": 18}).strip()
            start = html.index(f'data-saved-choice="{choice["value"]}"')
            assert glyph.split(">", 1)[1][:60] in html[start:], choice["value"]

    def test_the_library_render_takes_a_mode(self) -> None:
        folded = self._rail({"saved_rail_mode": "flyout"})
        assert 'data-saved-mode="flyout"' in folded
        assert "data-saved-open" not in folded
        out = self._rail({"saved_rail_mode": "flyout", "saved_rail_open": True})
        assert "data-saved-open" in out
        star = out[out.index('id="map-saved-star"') :].split(">", 1)[0]
        assert 'aria-expanded="true"' in star
        assert 'data-saved-mode="rail"' in self._rail({})


class TestOneSheetDesign:
    """SNOW-1518: the Saved header's one layout, the Help handle, the card."""

    def _saved_header(self) -> str:
        return render_to_string(
            "includes/_sheet_header.html",
            {
                "title": "Saved",
                "icon_template": "includes/_icon_favourite.html",
                "close_action": "dismiss",
                "title_class": "text-lg font-semibold",
                "lead_template": "includes/_saved_tabs.html",
                "actions_template": "includes/_saved_add_roundel.html",
                "saved_tab": "places",
                "cta_label": "Add a favourite",
            },
        )

    def test_the_saved_header_is_star_title_and_close_over_tabs_and_plus(
        self,
    ) -> None:
        """SNOW-1518: one layout on every width, at the other panels' sizes."""
        html = self._saved_header()
        assert "grid-area" not in html
        assert "sm:hidden" not in html
        box = re.search(
            r'<span class="flex h-6\.5 w-6\.5 flex-none[^"]*" aria-hidden="true">'
            r"\s*<svg[^>]*>",
            html,
        )
        assert box
        assert 'width="22"' in box.group(0)
        title = re.search(r'text-lg font-semibold text-text-1"\s*>\s*Saved\s*<', html)
        assert title
        close = html.index('data-action="dismiss"')
        row = html.index("data-saved-tab-row")
        assert box.start() < title.start() < close < row
        assert row < html.index("data-saved-tabs")
        assert html.index("data-saved-tabs") < html.index(
            'data-testid="saved-add-roundel"'
        )
        assert "app-hidden" not in html
        assert "data-sheet-handle" not in html

    def test_a_plain_header_is_unchanged(self) -> None:
        """No lead_template: the one row of icon, title and × as before."""
        html = render_to_string(
            "includes/_sheet_header.html",
            {"title": "Report", "close_action": "dismiss"},
        )
        assert (
            '<div class="flex items-center justify-between gap-4 px-2 pt-1 pb-3">'
            in html
        )
        assert '<span class="flex min-w-0 items-center gap-2.5">' in html
        assert "grid-area" not in html
        assert "data-sheet-handle" not in html
        assert "data-sheet-drag" not in html

    def test_the_help_header_draws_a_phone_handle(self) -> None:
        html = render_to_string(
            "includes/_sheet_header.html",
            {"title": "Help", "close_action": "help-menu-close", "handle": True},
        )
        handle = re.search(r"<div\s+data-sheet-handle[^>]*>", html, re.S)
        assert handle
        assert "sm:hidden" in handle.group(0)
        assert 'aria-hidden="true"' in handle.group(0)
        assert html.index("data-sheet-handle") < html.index("Help")
        assert 'data-action="help-menu-close"' in html

    def test_the_title_carries_heading_id_when_given(self) -> None:
        """SNOW-1523: a panel can point aria-labelledby at its title."""
        html = render_to_string(
            "includes/_sheet_header.html",
            {
                "title": "Help",
                "close_action": "help-menu-close",
                "heading_id": "map-help-menu-title",
            },
        )
        title = re.search(r'<span\s+id="map-help-menu-title"[^>]*>\s*Help', html)
        assert title
        assert "truncate" in title.group(0)

    def test_the_title_is_a_focusable_heading_when_asked(self) -> None:
        """SNOW-1757: a panel's other side moves the reader to its title."""
        context = {"title": "How it works", "close_action": "dismiss"}
        plain = render_to_string("includes/_sheet_header.html", context)
        assert 'role="heading"' not in plain
        html = render_to_string(
            "includes/_sheet_header.html", {**context, "heading": True}
        )
        title = re.search(r"<span[^>]*>\s*How it works", html)
        assert title
        assert 'role="heading" aria-level="2" tabindex="-1"' in title.group(0)

    def test_the_title_has_no_id_without_heading_id(self) -> None:
        """No heading_id: the title renders no id at all."""
        html = render_to_string(
            "includes/_sheet_header.html",
            {"title": "Help", "close_action": "help-menu-close"},
        )
        assert "id=" not in html

    def test_the_close_names_what_it_closes_when_given(self) -> None:
        """close_label names the ×; without it, "Close"."""
        labelled = render_to_string(
            "includes/_sheet_header.html",
            {
                "title": "Map key",
                "close_action": "legend-close",
                "close_label": "Close map key",
            },
        )
        assert 'aria-label="Close map key"' in labelled
        plain = render_to_string(
            "includes/_sheet_header.html",
            {"title": "Help", "close_action": "help-menu-close"},
        )
        assert 'aria-label="Close"' in plain

    def test_the_tabs_carry_no_trim_of_their_own(self) -> None:
        """The header gives the tabs' cell the -12px trim from sm."""
        html = render_to_string("includes/_saved_tabs.html", {"saved_tab": "places"})
        assert '<fieldset class="min-w-0 flex-1" data-saved-tabs>' in html


@pytest.mark.django_db
class TestSnow1479Fixtures:
    """Every new component's fixtures render in the library."""

    @pytest.mark.parametrize(
        "slug",
        [
            "saved-tabs",
            "map-saved-rail",
            "saved-add-roundel",
            "route-add-menu",
            "trip-route-picker",
            "places-list",
            "trip-panel-rows",
            "segmented-option",
            "overflow-menu",
            "sheet-header",
            "overlay-sheet",
        ],
    )
    def test_renders(self, admin_client: Client, slug: str) -> None:
        response = admin_client.get(
            f"/partials/_components/{slug}/", HTTP_HX_REQUEST="true"
        )
        assert response.status_code == 200, slug

    def test_the_route_add_menu_shows_its_three_ways(
        self, admin_client: Client
    ) -> None:
        response = admin_client.get(
            "/partials/_components/route-add-menu/", HTTP_HX_REQUEST="true"
        )
        html = response.content.decode()
        assert 'id="route-add-menu-trigger"' in html
        for title in ("Find a route", "Create a route", "Upload a GPX"):
            assert title in html

    def test_the_trip_route_picker_is_previewed_with_its_label(
        self, admin_client: Client
    ) -> None:
        response = admin_client.get(
            "/partials/_components/trip-route-picker/", HTTP_HX_REQUEST="true"
        )
        html = response.content.decode()
        assert 'id="trip-route-picker-trigger"' in html
        assert "Plan a trip from" in html
        assert "app-only" not in html


class TestMapHoldBar:
    """includes/_map_hold_bar.html: the hold bar's body (SNOW-1485)."""

    def test_the_line_the_close_and_both_actions(self) -> None:
        html = render_to_string("includes/_map_hold_bar.html")
        assert "Move the map to fine-tune." in html
        assert 'data-action="dismiss"' in html
        actions = re.findall(r'data-hold-action="([\w-]+)"', html)
        assert actions == ["save-pin", "report"]
        assert "Save pin" in html
        assert "Add observation" in html

    def test_each_action_carries_its_roundel_glyph(self) -> None:
        html = render_to_string("includes/_map_hold_bar.html")
        save, report = re.split(r'data-hold-action="report"', html)
        # Both are 24-grid strokes (the binoculars since SNOW-1516).
        assert 'viewBox="0 0 24 24"' in save.split('data-hold-action="save-pin"')[1]
        assert 'viewBox="0 0 24 24"' in report
        assert "M5 7V4.5" in report  # the binoculars' left eyepiece

    @pytest.mark.django_db
    def test_the_library_renders_it(self, admin_client: Client) -> None:
        response = admin_client.get(
            "/partials/_components/map-hold-bar/", HTTP_HX_REQUEST="true"
        )
        assert response.status_code == 200
        html = response.content.decode()
        assert 'data-hold-action="save-pin"' in html
        assert "Move the map to fine-tune." in html


class TestIconObservation:
    """includes/_icon_observation.html: the binoculars, in outline (SNOW-1516)."""

    def test_it_is_a_24_grid_stroke(self) -> None:
        """Every roundel glyph is an outline at rest, the binoculars included."""
        html = render_to_string("includes/_icon_observation.html")
        assert 'viewBox="0 0 24 24"' in html
        assert 'fill="none"' in html
        assert 'stroke="currentColor"' in html
        assert 'stroke-width="2"' in html
        assert 'fill="currentColor"' not in html
        assert "0 0 512" not in html

    def test_the_panel_header_size(self) -> None:
        """The panel header passes 22; the roundel takes the default 18."""
        assert 'width="22"' in render_to_string(
            "includes/_icon_observation.html", {"size": 22}
        )
        assert 'width="18"' in render_to_string("includes/_icon_observation.html")


class TestIconFavourite:
    """includes/_icon_favourite.html keeps its filled variant (SNOW-1516)."""

    def test_outline_by_default_and_filled_on_request(self) -> None:
        """The roundel's star is an outline; the place sheet's may be filled."""
        assert 'fill="none"' in render_to_string("includes/_icon_favourite.html")
        assert 'fill="currentColor"' in render_to_string(
            "includes/_icon_favourite.html", {"filled": True}
        )


class TestSavedTitle:
    """The ``saved_title`` tag: the Saved sheet's title names its tab."""

    def test_each_tab_is_named_after_saved(self) -> None:
        """Hugo, 18 Nov 2026: "Saved – Places", one per tab in tab order."""
        from apps.public.templatetags.components import saved_choices, saved_title

        for choice in saved_choices():
            assert saved_title(choice["value"]) == f"Saved – {choice['label']}"

    def test_an_unknown_tab_is_plain_saved(self) -> None:
        from apps.public.templatetags.components import saved_title

        assert saved_title("nope") == "Saved"
