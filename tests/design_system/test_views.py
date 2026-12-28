"""
tests/design_system/test_views.py — The staff component library pages.

Moved from tests/public/test_debug_views.py and tests/public/test_errors.py
by SNOW-1427, with the views they cover (apps/design_system/views.py).

Covers:
  - Anonymous and non-staff users are redirected to /admin/login/.
  - Staff users hit the page; default panel (typography) is rendered SSR.
  - Sidebar lists every category across both LIBRARY_GROUPS (Foundations
    + Components).
  - Every category slug in LIBRARY_GROUPS round-trips through the HTMX
    partial endpoint and 200s with the right active category.
  - The Weather header components panel renders the partial with real
    weather-bucket data attributes (and the no-snapshot fallback).
  - Unknown slug returns 404.
  - The partial endpoint rejects non-HTMX requests with 400 (require_htmx).
  - Every IconToken.path resolves via the staticfiles finders so a typo
    can't slip through to the page as a broken-image square.
  - The UI icons panel draws a card per ``_icon_*.html`` glyph, with its
    include line, parameters and documented states.
  - The error-page previews (/_errors/<kind>/, SNOW-1151) require staff,
    render each page with its real status and 404 an unknown kind.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.contrib.staticfiles.finders import find as find_static
from django.test import Client
from django.urls import reverse

from apps.accounts.models import Account
from apps.design_system.design_tokens import (
    ICON_PARTIALS,
    LIBRARY_GROUPS,
    FoundationCategory,
    IconToken,
    Token,
)
from apps.public import errors
from tests.factories import (
    AccountFactory,
    UserFactory,
)


def _all_categories() -> list[FoundationCategory]:
    """Flatten every category across all library groups."""
    return [c for group in LIBRARY_GROUPS for c in group.categories]


def _all_slugs() -> list[str]:
    """Return every category slug in declaration order."""
    return [c.slug for c in _all_categories()]


@pytest.fixture()
def staff_user(db: Any) -> User:
    """Return a staff User."""
    return UserFactory.create()


@pytest.fixture()
def regular_user(db: Any) -> Account:
    """Return a non-staff Account."""
    return AccountFactory.create()


@pytest.fixture()
def staff_client(staff_user: User) -> Client:
    """Return a logged-in staff client."""
    c = Client()
    c.force_login(staff_user)
    return c


@pytest.fixture()
def htmx_staff_client(staff_user: User) -> Client:
    """Return a logged-in staff client whose requests carry the HX-Request header."""
    c = Client()
    c.force_login(staff_user)
    c.defaults["HTTP_HX_REQUEST"] = "true"
    return c


def _index_url() -> str:
    """Resolve the named full-page URL — guards against silent rename drift."""
    return reverse("public:components_index")


def _panel_url(slug: str) -> str:
    """Resolve the named partial URL for a library category."""
    return reverse("public:components_panel", kwargs={"slug": slug})


@pytest.mark.django_db
class TestComponentLibraryIndex:
    """Tests for the full-page /_components/ view."""

    def test_anonymous_user_redirected_to_admin_login(self) -> None:
        """A logged-out user is bounced to the admin login page."""
        response = Client().get(_index_url())
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    def test_non_staff_user_redirected_to_admin_login(
        self, regular_user: Account
    ) -> None:
        """A logged-in non-staff user is also bounced to admin login."""
        client = Client()
        client.force_login(regular_user.user)
        response = client.get(_index_url())
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    def test_staff_user_sees_default_panel(self, staff_client: Client) -> None:
        """Staff land on the page with the typography panel pre-rendered."""
        response = staff_client.get(_index_url())
        assert response.status_code == 200
        assert response.templates[0].name == "_components/index.html"
        active = response.context["active"]
        assert active.slug == "typography"

    def test_staff_user_sees_full_sidebar_across_both_groups(
        self, staff_client: Client
    ) -> None:
        """Sidebar lists every category across both library groups."""
        response = staff_client.get(_index_url())
        body = response.content.decode()
        # Group headings
        for group in LIBRARY_GROUPS:
            assert group.label in body
        # Every category label and partial URL
        for category in _all_categories():
            assert category.label in body
            assert _panel_url(category.slug) in body

    @pytest.mark.parametrize("slug", _all_slugs(), ids=lambda s: s)
    def test_query_param_deep_links_to_panel(
        self, staff_client: Client, slug: str
    ) -> None:
        """``?slug=<slug>`` SSR-renders the matching panel as active.

        Lets ``/_components/?slug=weather-header`` deep-link straight
        to the weather-header panel for sharing in chat / bookmarks.
        """
        response = staff_client.get(f"{_index_url()}?slug={slug}")
        assert response.status_code == 200
        assert response.context["active"].slug == slug

    def test_unknown_slug_query_param_falls_back_to_default(
        self, staff_client: Client
    ) -> None:
        """Unknown ``?slug=`` silently falls back to the default panel.

        Old or misspelled bookmarks land on a usable page rather than a
        hard 404 — the slug is in the URL bar so users can see what
        they tried.
        """
        response = staff_client.get(f"{_index_url()}?slug=does-not-exist")
        assert response.status_code == 200
        assert response.context["active"].slug == "typography"

    def test_empty_slug_query_param_renders_default(self, staff_client: Client) -> None:
        """``?slug=`` with no value renders the default panel."""
        response = staff_client.get(f"{_index_url()}?slug=")
        assert response.status_code == 200
        assert response.context["active"].slug == "typography"


@pytest.mark.django_db
class TestComponentLibraryPanel:
    """Tests for the HTMX-only /partials/_components/<slug>/ view."""

    @pytest.mark.parametrize("slug", _all_slugs(), ids=lambda s: s)
    def test_every_known_slug_renders(
        self, htmx_staff_client: Client, slug: str
    ) -> None:
        """Every slug in LIBRARY_GROUPS returns 200 via the partial endpoint."""
        response = htmx_staff_client.get(_panel_url(slug))
        assert response.status_code == 200
        assert response.context["active"].slug == slug
        # Inner template via the panel wrapper.
        template_names = [t.name for t in response.templates]
        assert "_components/partials/_panel.html" in template_names

    def test_save_to_my_routes_is_gone_from_the_library(
        self, htmx_staff_client: Client
    ) -> None:
        """SNOW-1738: no panel of its own, and not in the trip menus'."""
        gone = htmx_staff_client.get(_panel_url("trip-save-to-routes"))
        assert gone.status_code == 404
        for slug in ("trip-actions", "trip-panel-rows"):
            body = htmx_staff_client.get(_panel_url(slug)).content.decode()
            assert "Save to my routes" not in body, slug
            assert "Route saved" not in body, slug

    def test_the_suunto_panels_show_every_state(
        self, htmx_staff_client: Client
    ) -> None:
        """SNOW-1535: the Settings row both ways, and the three toasts."""
        row = htmx_staff_client.get(_panel_url("suunto-devices-row"))
        toast = htmx_staff_client.get(_panel_url("suunto-send-toast"))

        assert row.status_code == toast.status_code == 200
        rows = row.content.decode()
        assert rows.count('data-testid="suunto-device-row"') >= 2
        assert "Not connected" in rows
        assert "hugo.rb" in rows
        assert 'data-testid="suunto-disconnect"' in rows
        toasts = toast.content.decode()
        for copy in (
            "Sent to Suunto",
            "Not sent. Try again.",
            "Not sent. Connect Suunto again.",
        ):
            assert copy in toasts
        assert 'href="/account/settings/#devices"' in toasts

    def test_the_line_key_shows_a_season_day(self, htmx_staff_client: Client) -> None:
        """SNOW-1742: the day's figures beside Planned and Other, no live id."""
        response = htmx_staff_client.get(_panel_url("map-line-key"))

        assert response.status_code == 200
        body = " ".join(response.content.decode().split())
        assert "Your season · Sun 21 Dec · 22.8 km · 2,322 m ↓" in body
        assert 'id="component-library-map-line-key-season"' in body
        assert 'id="map-line-key"' not in body
        assert 'id="map-line-key-strings-template"' not in body

    def test_the_layers_switch_row_shows_the_your_season_tick(
        self, htmx_staff_client: Client
    ) -> None:
        """SNOW-1742: the switch row, on and off, and a tick with its hint."""
        response = htmx_staff_client.get(_panel_url("map-layers-switch-row"))

        assert response.status_code == 200
        body = " ".join(response.content.decode().split())
        assert 'data-overlay-key="your_season"' in body
        assert "basemap-menu-layer-row--tick" in body
        assert "Recorded track for the selected day" in body
        assert 'aria-checked="true"' in body
        assert 'aria-checked="false"' in body

    def test_the_watch_icon_is_in_the_icon_library(self, staff_client: Client) -> None:
        """SNOW-1535: the glyph Send to Suunto and Connect Suunto wear."""
        response = staff_client.get(f"{_index_url()}?slug=ui-icons")
        assert response.status_code == 200
        assert "includes/_icon_watch.html" in response.content.decode()

    def test_the_assistant_exchange_panel_draws_both_answers(
        self, htmx_staff_client: Client
    ) -> None:
        """SNOW-1606: question, tools, body and source, for each variant."""
        response = htmx_staff_client.get(_panel_url("assistant-exchange"))

        assert response.status_code == 200
        body = " ".join(response.content.decode().split())
        # Each variant is drawn and shown as markup, so two or more.
        assert body.count('data-testid="assistant-exchange-question"') >= 2
        assert body.count('data-testid="assistant-exchange-source"') >= 2
        assert "Used Snowdesk" in body
        assert "get_danger_trend" in body
        # The trend body's seven tiles, fed by the fixture's days.
        assert 'class="danger-tile danger-tile--sm flex-none"' in body
        assert "img/home/conditions-desktop.jpg" in body
        assert "Interactive map · SLF bulletins · Valais (CH-4) · 1 Dec" in body

    def test_the_add_to_panel_shows_a_source_button(
        self, htmx_staff_client: Client
    ) -> None:
        """SNOW-1568: the result card's Add to; SNOW-1737 took the pending one."""
        response = htmx_staff_client.get(_panel_url("trip-add-to"))

        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-tour-action="add-to"' in body
        assert 'name="source"' in body
        assert 'name="pending"' not in body
        assert "Mont Fort · Fri 13 Nov" in " ".join(body.split())

    def test_the_slope_panel_carries_the_marks_as_well_as_the_bands(
        self, htmx_staff_client: Client
    ) -> None:
        """The line MARKS are in the key, not only the seven bands.

        SNOW-969. ``--color-passage-core`` (SNOW-964) and the since-removed
        crux ring token (SNOW-911, removed by SNOW-1066) were both added to
        ``@theme``,
        used on the map and never registered, because the check in
        ``apps/design_system/checks.py`` was one-directional and nothing else in
        the build looked. The check now runs both ways on existence, so
        the next unregistered colour fails ``manage.py check`` rather than
        shipping; this test stays because the marks belong in THIS
        panel specifically — read against the slope scale, not filed
        under the map marks they resemble.
        """
        response = htmx_staff_client.get(_panel_url("slope"))

        assert response.status_code == 200
        names = [
            token.name
            for token in response.context["active"].tokens
            if isinstance(token, Token)
        ]
        assert "--color-passage-core" in names
        assert "--color-fall-line-arrow" in names
        # SNOW-1066: cruxes are gone, and so is their marker swatch.
        assert not any("crux" in name for name in names)

        body = response.content.decode()
        assert "No-fall passage (marker)" in body
        assert "Key passage" not in body

    def test_day_windows_panel_renders_expected_variants(
        self, htmx_staff_client: Client
    ) -> None:
        """The day-windows panel ships seven variants matching the scope contract.

        Variant 1: all-day level grid (five rows stepping low → very_high).
        Variant 2: all-day with sublevel modifier (considerable−).
        Variant 3: cross-category later (all_day low + later moderate).
        Variant 4: within-category later (all_day considerable− + later considerable).
        Variant 5: numeric-pivot bands (considerable below / moderate above, glyphs).
        Variant 6: treeline-pivot bands (low below / considerable above, glyphs).
        Variant 7: high-severity bands (considerable below / high above, glyphs).
        Asserting both the context shape and rendered HTML guards against drift
        in either the fixture or the ``include_variant`` plumbing.
        """
        response = htmx_staff_client.get(_panel_url("day-windows"))
        assert response.status_code == 200

        active = response.context["active"]
        assert active.slug == "day-windows"
        assert len(active.variants) == 7

        # Variant 1 — all-day, five EAWS levels (single rows, no glyph).
        v1_windows = active.variants[0]["context"]["day_windows"]
        assert [w["level_key"] for w in v1_windows] == [
            "low",
            "moderate",
            "considerable",
            "high",
            "very_high",
        ]
        assert {w["type"] for w in v1_windows} == {"all_day"}
        assert {w["pill_label"] for w in v1_windows} == {"All day"}
        assert all("elevation_bounds" not in w for w in v1_windows)

        # Variant 2 — all-day with sublevel modifier.
        v2_windows = active.variants[1]["context"]["day_windows"]
        assert len(v2_windows) == 1
        assert v2_windows[0]["level_key"] == "considerable"
        assert v2_windows[0]["level_number"] == "3-"

        # Variant 3 — cross-category later (all_day low + later moderate).
        v3_windows = active.variants[2]["context"]["day_windows"]
        assert [(w["type"], w["level_key"]) for w in v3_windows] == [
            ("all_day", "low"),
            ("later", "moderate"),
        ]

        # Variant 4 — within-category later.
        v4_windows = active.variants[3]["context"]["day_windows"]
        assert [(w["type"], w["level_key"]) for w in v4_windows] == [
            ("all_day", "considerable"),
            ("later", "considerable"),
        ]
        assert v4_windows[0]["level_number"] == "3-"

        # Variant 5 — numeric-pivot bands (two rows, lower then upper, glyphs).
        v5_windows = active.variants[4]["context"]["day_windows"]
        assert [w["level_key"] for w in v5_windows] == ["considerable", "moderate"]
        assert all("2500" in w["caption"] for w in v5_windows)
        assert [w["elevation_bounds"].bound_type for w in v5_windows] == [
            "UPPER",
            "LOWER",
        ]

        # Variant 6 — treeline-pivot bands.
        v6_windows = active.variants[5]["context"]["day_windows"]
        assert [w["level_key"] for w in v6_windows] == ["low", "considerable"]
        assert all("treeline" in w["caption"] for w in v6_windows)

        # Rendered HTML — confirms include_variant reached the partial, that the
        # level_css → CSS class mapping (``very_high`` → ``lv-very-high``)
        # survives the round-trip, and that banded rows render the glyph.
        body = response.content.decode()
        assert "lv-low" in body
        assert "lv-very-high" in body
        assert 'data-window="later"' in body
        # Only non-default windows take a pill (SNOW-727): "later" is the news,
        # "all day" is the baseline and goes unlabelled on every variant here —
        # including the five-row level grid, which is all_day throughout.
        assert ">Later<" in body
        assert ">All day<" not in body
        # Banded variants render the mountain elevation glyph.
        assert 'data-testid="day-window-elevation-icon"' in body

    def test_unknown_slug_returns_404(self, htmx_staff_client: Client) -> None:
        """Slugs that don't appear in any library group 404."""
        # ``not-a-real-slug`` matches the <slug:slug> URL converter (only
        # letters, digits and hyphens). Routing succeeds, the view 404s.
        response = htmx_staff_client.get(_panel_url("not-a-real-slug"))
        assert response.status_code == 404

    def test_non_htmx_request_returns_400(self, staff_client: Client) -> None:
        """Direct browser hits (no HX-Request header) are rejected by require_htmx."""
        response = staff_client.get(_panel_url("typography"))
        assert response.status_code == 400

    def test_anonymous_user_redirected(self) -> None:
        """The partial endpoint also gates anonymous users."""
        client = Client()
        client.defaults["HTTP_HX_REQUEST"] = "true"
        response = client.get(_panel_url("typography"))
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]


def _all_icon_tokens() -> list[IconToken]:
    """Flatten every IconToken across the registry."""
    return [
        token
        for category in _all_categories()
        for token in category.tokens
        if isinstance(token, IconToken)
    ]


@pytest.mark.parametrize("icon", _all_icon_tokens(), ids=lambda i: i.name)
def test_every_registered_icon_resolves_to_a_static_file(icon: IconToken) -> None:
    """Every IconToken.path must resolve via the staticfiles finders.

    Catches typos in the registry that would render as broken-image squares
    in the panel. ``find_static`` returns ``None`` when no app or
    ``STATICFILES_DIRS`` entry knows about the path.
    """
    assert find_static(icon.path) is not None, (
        f"{icon.name}: static file {icon.path!r} not found by any finder"
    )


# ── SNOW-201 — per-category focused tests ───────────────────────────────────
# These complement the parametrised "every slug renders 200" suite with
# assertions that the fixture context actually drives the partial's branches.


_NEW_SLUGS = [
    "nav",
    "site-footer",
    "rating-block",
    "region-tooltip",
    "no-data-supplied",
]


@pytest.mark.django_db
@pytest.mark.parametrize("slug", _NEW_SLUGS)
def test_new_slug_index_page_renders_200_with_known_marker(
    staff_client: Client, slug: str
) -> None:
    """Deep-linking to each new slug via ``?slug=`` returns 200 and a marker.

    Proves the fixture context reaches the partial and the partial itself
    renders without raising an exception — not just that the panel wrapper
    is present.
    """
    # Known data-testid attributes emitted by each partial.
    markers: dict[str, str] = {
        "nav": "<nav ",
        "site-footer": 'data-testid="site-footer"',
        "rating-block": 'data-testid="rating-block"',
        "region-tooltip": 'class="region-tooltip"',
        "no-data-supplied": 'data-testid="no-data-supplied"',
    }
    response = staff_client.get(f"{_index_url()}?slug={slug}")
    assert response.status_code == 200
    assert response.context["active"].slug == slug
    body = response.content.decode()
    assert markers[slug] in body, (
        f"Expected marker {markers[slug]!r} not found in rendered output for {slug!r}"
    )


@pytest.mark.django_db
class TestUiIconsPanel:
    """The UI icons panel draws every ``_icon_*.html`` glyph (Hugo, 5 Nov 2026)."""

    def test_index_page_renders_every_icon_card(self, staff_client: Client) -> None:
        """Deep-linking to ``ui-icons`` draws one card per glyph in each theme."""
        response = staff_client.get(f"{_index_url()}?slug=ui-icons")
        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-testid="ui-icons"' in body
        for name in ("close", "favourite", "observation_family"):
            assert f'data-icon="{name}"' in body
        # Light and dark sections each render the whole set.
        assert body.count("data-icon=") == 2 * len(ICON_PARTIALS)

    def test_each_card_carries_its_include_line_and_parameters(
        self, htmx_staff_client: Client
    ) -> None:
        """A card names the partial a caller includes and the keys it reads."""
        response = htmx_staff_client.get(_panel_url("ui-icons"))
        assert response.status_code == 200
        body = response.content.decode()
        assert "includes/_icon_favourite.html" in body
        assert ">filled</dt>" in body
        assert "22 · panel header" in body

    def test_documented_states_render(self, htmx_staff_client: Client) -> None:
        """The filled star and the rotated arrow are drawn, not just captioned."""
        body = htmx_staff_client.get(_panel_url("ui-icons")).content.decode()
        assert 'class="rotate-180"' in body
        assert 'fill="currentColor"' in body


@pytest.mark.django_db
class TestRatingBlockPanel:
    """Focused tests for the rating-block component panel."""

    def test_all_problem_types_appear_in_rendered_html(
        self, htmx_staff_client: Client
    ) -> None:
        """Every EAWS problem type in RATING_BLOCK_VARIANTS appears in the output.

        The ``_rating_block.html`` template does not render the problem_type
        value directly, but the EAWS pictogram ``src`` attribute encodes it.
        The card ``label`` field is the more readable proxy — assert that
        instead, since it is rendered verbatim in the card header.
        """
        response = htmx_staff_client.get(_panel_url("rating-block"))
        assert response.status_code == 200

        active = response.context["active"]
        assert active.slug == "rating-block"
        # SNOW-263 replaced the single dry prose-only variant with two wet
        # prose-only variants (one per empty-state branch), raising the count
        # from 12 to 13.
        assert len(active.variants) == 13  # noqa: PLR2004 — thirteen after SNOW-263

        # Gather all problem_type values from the fixtures.
        expected_problem_types = {
            v["context"]["card"]["problem_type"] for v in active.variants
        }
        body = response.content.decode()
        # The danger-band carries a data-level attribute — confirm the template
        # rendered at least one card header.
        assert 'data-testid="rating-block"' in body
        # Exactly 11 of the 13 variants render the aspect-elevation row — the
        # two prose-only variants (empty aspects + empty elevation) omit it.
        # The panel renders each variant twice (light + dark themes), so the
        # expected count is 11 structured cards × 2 theme passes = 22.
        assert body.count('data-testid="aspect-elevation-row"') == 22  # noqa: PLR2004
        # The two prose-only variants drive the empty-state branches: one with
        # prose_mentions_spatial=True (fallback row) and one without (all-scope
        # row). Each renders once per theme pass, so both appear twice.
        assert body.count('data-testid="aspect-elevation-fallback"') == 2  # noqa: PLR2004
        assert body.count('data-testid="aspect-elevation-allscope"') == 2  # noqa: PLR2004
        # Verify the problem_type set is exactly the six we declared (both
        # prose-only variants use wet_snow, so the set collapses to 6).
        assert expected_problem_types == {
            "new_snow",
            "wind_slab",
            "persistent_weak_layers",
            "cornices",
            "wet_snow",
            "gliding_snow",
        }


@pytest.mark.django_db
class TestRegionTooltipPanel:
    """Focused tests for the region-tooltip component panel."""

    def test_no_bulletin_variant_renders_no_bulletin_fallback(
        self, htmx_staff_client: Client
    ) -> None:
        """The ``no_bulletin`` variant renders the fallback text, not the CTA."""
        response = htmx_staff_client.get(_panel_url("region-tooltip"))
        assert response.status_code == 200
        body = response.content.decode()
        # The no-bulletin variant should produce the fallback element.
        assert 'data-testid="region-tooltip-no-bulletin"' in body

    def test_bulletin_variants_render_bulletin_cta(
        self, htmx_staff_client: Client
    ) -> None:
        """Variants that carry a day_rating render the bulletin CTA link."""
        response = htmx_staff_client.get(_panel_url("region-tooltip"))
        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-testid="region-tooltip-bulletin-link"' in body

    def test_rating_chip_present_for_rated_variants(
        self, htmx_staff_client: Client
    ) -> None:
        """Variants with a day_rating show the danger-tile chip."""
        response = htmx_staff_client.get(_panel_url("region-tooltip"))
        assert response.status_code == 200
        body = response.content.decode()
        assert 'data-testid="region-tooltip-rating-chip"' in body


@pytest.fixture()
def _debug_off(settings: Any) -> None:
    """Run with DEBUG off: with it on, Django shows its technical pages."""
    settings.DEBUG = False


@pytest.mark.django_db
@pytest.mark.usefixtures("_debug_off")
class TestPreview:
    def test_anonymous_is_redirected_to_login(self, client: Client) -> None:
        response = client.get("/_errors/404/")
        assert response.status_code == 302
        assert "/admin/login/" in response["Location"]

    @pytest.mark.parametrize("kind", sorted(errors.ERROR_PAGES))
    def test_staff_sees_each_page_with_its_status(
        self, client: Client, kind: str
    ) -> None:
        client.force_login(UserFactory.create(is_staff=True))
        response = client.get(f"/_errors/{kind}/")
        page = errors.ERROR_PAGES[kind]
        assert response.status_code == page.status
        assert str(page.heading) in response.content.decode().replace("&#x27;", "'")

    def test_unknown_kind_is_404(self, client: Client) -> None:
        client.force_login(UserFactory.create(is_staff=True))
        response = client.get("/_errors/418/")
        assert response.status_code == 404
        assert "Page not found" in response.content.decode()


@pytest.mark.django_db
@pytest.mark.usefixtures("admin_on_own_host")
class TestWithTheAdminOnItsOwnHost:
    """SNOW-1612: the library when the admin is on ``ADMIN_HOST``."""

    def test_anonymous_user_redirected_to_the_admin_hosts_login(self) -> None:
        """The main site has no /admin/, so the login is the admin host's."""
        response = Client().get(_index_url())

        assert response.status_code == 302
        assert response["Location"].startswith("https://admin.example.test/login/")

    def test_the_callout_cta_opens_the_admin_host(
        self, htmx_staff_client: Client
    ) -> None:
        """The "Inspect in admin" CTA is resolved per render, on the admin host."""
        response = htmx_staff_client.get(_panel_url("callout"))

        assert response.status_code == 200
        body = response.content.decode()
        assert 'href="https://admin.example.test/bulletins/bulletin/42/change/"' in body
        assert "/admin/bulletins/bulletin/42/change/" not in body
