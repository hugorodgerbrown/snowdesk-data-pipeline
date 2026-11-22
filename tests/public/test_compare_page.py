"""
tests/public/test_compare_page.py — Tests for the /compare page (SNOW-836).

The page is a public comparison of the avalanche apps in this category,
derived from ``docs/competitors.md`` — an internal document written from
our own side of the table. Most of what these tests pin is therefore not
"does it render" but "did the internal framing stay out of it", because
that is the failure mode with consequences: the source doc carries a
feature backlog, a scan process, and lines about where competitors
threaten us, and any of it reaching a public URL is the defect.

Covers:

  * ``GET /compare/`` returns 200 for an anonymous user, and the page
    carries its section markers.
  * Every profiled competitor is named. A comparison page that quietly
    dropped one would still render, still look complete, and be worse
    than useless to the reader it exists for.
  * The page recommends competitors by name for the cases where they are
    the better choice. This is the honesty property the page is built on
    and the one most likely to be edited away later.
  * The publisher disclosure and the "the bulletin is the authority"
    line are both present.
  * None of the internal framing survives — the backlog vocabulary, the
    scan bookkeeping, and the from-our-side phrasing are each asserted
    absent by literal string.
  * Our own entry states its gaps, and does NOT claim the two things
    ``docs/competitors.md`` still records as missing but which shipped
    (slope angle, national topo basemaps). The doc went stale on both;
    the page is checked against the code instead, and this test is what
    stops the stale claim being reintroduced from the doc.
  * ``public:compare`` resolves. Nothing in the site links to the
    page any more — the footer link SNOW-836 added was removed — so
    it is reached from the sitemap and from a direct URL only.

Sharing metadata is covered by ``tests/public/test_page_meta.py``, which
carries ``compare`` in its hand-maintained ``sharing_pages`` fixture.

The page itself issues no model queries — it renders authored prose plus
the static matrix in ``apps.public.competitor_matrix``. The module still
carries ``django_db`` because the *request path* touches the database
regardless of the view: the CSP middleware and the request-log capture
both do, so a page can be entirely static and still need a database to be
fetched through a client. No factories are needed.
"""

from __future__ import annotations

import pytest
from django.test import Client
from django.urls import reverse

# Every product the page profiles in full. Hand-maintained: a product
# added to the page without a line here is a product nothing checks.
PROFILED_PRODUCTS = (
    "WhiteRisk",
    "SnowSafe",
    "AvalancheClarity",
    "Skitourenguru",
    "Yéti",
    "Whympr",
    "OpenSnow",
    "Snowdesk",
)

# Vocabulary that belongs to docs/competitors.md and must never reach the
# public page. Each is a literal from that document or its idiom.
INTERNAL_FRAMING = (
    "Feature inspiration",
    "Not yet profiled",
    "unclaimed differentiator",
    "Our answer to",
    "escalate",
    "worth copying",
    "idle infrastructure",
    "EGRESS_BLOCKED",
    "scan update",
    "routine competitor scan",
)


# The view is static, but the request path is not — see the module
# docstring. Applied at module level so a new test class cannot forget it.
pytestmark = pytest.mark.django_db


@pytest.fixture()
def client() -> Client:
    """An anonymous Django test client."""
    return Client()


@pytest.fixture()
def page(client: Client) -> str:
    """The rendered /compare/ page as a decoded HTML string."""
    response = client.get(reverse("public:compare"))
    assert response.status_code == 200
    return response.content.decode()


class TestComparePageRenders:
    """The page is reachable and structurally complete."""

    def test_returns_200_for_anonymous_user(self, client: Client) -> None:
        """The page is public — no account, no gate."""
        assert client.get(reverse("public:compare")).status_code == 200

    def test_url_resolves(self) -> None:
        """``public:compare`` reverses to the documented path."""
        assert reverse("public:compare") == "/compare/"

    @pytest.mark.parametrize(
        "testid",
        [
            "compare-heading",
            "compare-start-here",
            "compare-table",
            "compare-matrix",
            "compare-focus",
            "compare-planning",
            "compare-profiles",
            "compare-others",
            "compare-method",
            "compare-disclosure",
        ],
    )
    def test_section_is_present(self, page: str, testid: str) -> None:
        """Each section the page is built from renders."""
        assert f'data-testid="{testid}"' in page

    @pytest.mark.parametrize("product", PROFILED_PRODUCTS)
    def test_every_profiled_product_is_named(self, page: str, product: str) -> None:
        """A dropped competitor makes the page quietly incomplete."""
        assert product in page


class TestComparePageIsHonest:
    """The properties that make the page worth publishing at all.

    Each assertion here corresponds to a promise the page makes to a
    reader who knows we publish it. They are separated from the render
    tests because an edit that breaks one of these does not break the
    page — it breaks its reason to exist.
    """

    def test_makes_no_crux_claim(self, page: str) -> None:
        """SNOW-1066 removed route-level cruxes; the page names none."""
        assert "crux" not in page.lower()

    def test_claims_no_per_route_bulletin_reading(self, page: str) -> None:
        """SNOW-948: the reading SNOW-1062 withdrew is not claimed anywhere."""
        assert "where your line enters the ground" not in page
        assert "meets each problem" not in page

    def test_surfaces_sacs_grade_without_calling_it_a_rating(self, page: str) -> None:
        """The tour row's note and the profile both name SAC's grade (SNOW-948)."""
        assert "Shows SAC&#x27;s grade, not today&#x27;s risk" in page
        assert "SAC's tours carry SAC's own grade" in page

    def test_discloses_that_snowdesk_publishes_it(self, page: str) -> None:
        """The conflict of interest is stated, not implied."""
        assert "published by Snowdesk, which is one of the products" in page

    def test_recommends_whiterisk_over_us_for_switzerland(self, page: str) -> None:
        """The page concedes the case where a competitor plainly wins."""
        assert "WhiteRisk is the better product and it is not close" in page

    def test_names_competitors_in_the_start_here_guide(self, page: str) -> None:
        """The decision guide routes readers away from us where it should."""
        for expected in ("SnowSafe", "Skitourenguru", "Yéti", "OpenSnow"):
            assert expected in page

    def test_states_the_bulletin_is_the_authority(self, page: str) -> None:
        """No app framing is allowed to displace the official forecast."""
        assert "The bulletin is the authority" in page

    def test_flags_the_unverified_prices(self, page: str) -> None:
        """docs/competitors.md marks these second-hand; the page must say so.

        The doc's own instruction is that OpenSnow's pricing is "worth
        re-checking before it is quoted anywhere externally". This page is
        that external quote.
        """
        assert "unconfirmed" in page
        assert "Check both yourself before" in page

    def test_does_not_claim_a_feature_the_competitor_may_simply_not_advertise(
        self, page: str
    ) -> None:
        """Absence in our notes is reported as absence of evidence.

        The planning section is where this matters: a competitor that is
        not described as sharing a plan may never have been asked.
        """
        assert "No equivalent was found in any other product checked" in page

    @pytest.mark.parametrize("phrase", INTERNAL_FRAMING)
    def test_internal_framing_does_not_leak(self, page: str, phrase: str) -> None:
        """Nothing written from our side of the table reaches the reader."""
        assert phrase not in page


class TestSnowdeskEntryMatchesTheCode:
    """Our own row is checked against this repository, not against the doc.

    ``docs/competitors.md`` recorded slope angle and national topo
    basemaps as things we lack. Both shipped — the slope layer (since
    SNOW-1073 the terrain filter's slope mode) and
    ``settings.BASEMAP_STYLES`` — and the doc did not catch up. These
    tests exist because the doc is the page's input, so the stale claim
    has an obvious route back in.
    """

    def test_claims_the_slope_layer_we_actually_ship(self, page: str) -> None:
        """We have it; the page says so, and credits where it comes from.

        SNOW-1073: the slope layer is the terrain filter's slope mode, so
        "shipped" is the sheet carrying the mode control — and the claim is
        the Alps, from swissALTI3D in Switzerland and national surveys beyond
        it, because that is what our class tiles cover (SNOW-1459).
        """
        from pathlib import Path

        from django.conf import settings

        sheet = (
            Path(settings.BASE_DIR)
            / "apps/map/templates/public/partials/_map_terrain_filter_sheet.html"
        ).read_text()
        assert 'value="slope"' in sheet
        assert "slope-angle layer across the Alps" in page
        assert "slope-angle layer for Switzerland" not in page
        assert "swissALTI3D" in page

    def test_claims_the_national_basemaps_we_actually_ship(self, page: str) -> None:
        """swisstopo, IGN and basemap.at are all in BASEMAP_STYLES."""
        from django.conf import settings

        for key in ("swisstopo_winter", "ign_plan", "basemap_at"):
            assert key in settings.BASEMAP_STYLES
        assert "national topographic basemaps" in page

    def test_states_the_gaps_that_are_still_real(self, page: str) -> None:
        """Station data is genuinely absent; scoring is refused.

        Weather stations were re-verified when the page was written —
        ``apps/weather/`` is Open-Meteo forecast only. Alerting left this
        list when alerts went public (SNOW-1361); the page now says what
        they send, and must no longer call alerting a gap.

        **Per-tour scoring is a different kind of entry and the wording
        has to keep it that way.** SNOW-839 joined a route to the
        bulletin and SNOW-1062 withdrew that reading in favour of the
        problem-terrain map layer; what does not exist, and will not, is a
        RATING. The page must go on naming scoring as something Snowdesk
        does not do, which is why the assertion below is on the refusal —
        reworded by SNOW-948, which also names SAC's grade as the one fixed
        fact a tour carries.
        """
        assert "alerting, which it does not do at all" not in page
        assert "alerts when the bulletin changes for a place you" in page
        assert "no live station network" in page
        assert "deliberately does not do" in page
        assert "nothing rates a tour for the day" in page

    def test_describes_weather_as_forecasts_not_observations(self, page: str) -> None:
        """The distinction is the whole of the claim.

        "No weather" would be wrong — forecasts refresh four times a day.
        "Weather stations" would also be wrong. Only the pair is true.
        """
        assert "forecasts refreshed four times a day" in page

    def test_describes_the_shared_trip(self, page: str) -> None:
        """The companion half of the product is on the page, not just the bulletin."""
        assert "a trip is a shared object" in page


class TestComparePageIsNotLinkedFromTheFooter:
    """The footer link SNOW-836 added was removed again.

    The page stays and the sitemap still carries it, but no surface links
    to it. This pins the removal so a later edit re-adding the link is a
    deliberate one rather than a revert nobody noticed.
    """

    def test_footer_does_not_link_to_it(self, page: str) -> None:
        """``_site_footer.html`` is on every page extending base.html."""
        footer = page[page.index('data-testid="site-footer"') :]
        assert reverse("public:compare") not in footer
        assert "Compare apps" not in footer


class TestFeatureMatrix:
    """The matrix is where a dishonest page would be easiest to build.

    Ticks are cheap and a grid reads as objective, so these tests pin the
    two properties that keep it honest: that we do not mark a competitor
    absent on evidence we never gathered, and that our own column is not a
    clean sweep. Both would still render perfectly if broken.
    """

    def test_every_feature_answers_every_product(self) -> None:
        """A blank cell would render as a dash and read as "no".

        ``_cells`` raises at import time on a missing answer, so this is
        really asserting that the guard is still wired to the real product
        list rather than to a stale copy of it.
        """
        from apps.public.competitor_matrix import FEATURES, PRODUCTS

        keys = {product.key for product in PRODUCTS}
        for feature in FEATURES:
            assert set(feature.cells) == keys, f"{feature.key} is incomplete"

    def test_unknown_is_used_rather_than_no(self) -> None:
        """Absence of evidence must be represented, not rounded down.

        If this ever reaches zero, someone has converted "our notes do not
        say" into "the product does not do it" — which is the one way this
        page could actively mislead a reader in our own favour.
        """
        from apps.public.competitor_matrix import FEATURES, Support

        unknowns = [
            cell
            for feature in FEATURES
            for cell in feature.cells.values()
            if cell.support is Support.UNKNOWN
        ]
        assert unknowns, "no UNKNOWN cells — absence of evidence has been rounded down"

    def test_snowdesk_does_not_sweep_the_matrix(self) -> None:
        """Our own column has real gaps, and they are marked as gaps."""
        from apps.public.competitor_matrix import FEATURES, Support

        ours = [feature.cells["snowdesk"].support for feature in FEATURES]
        assert Support.NO in ours, "our column claims everything"
        # Station data was verified against the code when the page was
        # written and is still absent. Alerts are not since SNOW-1361.
        #
        # ``tour_score`` is back in this list (SNOW-948). SNOW-839 made it a
        # YES for a per-route bulletin reading that SNOW-1062 withdrew; the
        # cell is NO again, and its note names the one tour fact we do
        # show — SAC's grade — without claiming it reads the day.
        by_key = {feature.key: feature.cells["snowdesk"] for feature in FEATURES}
        for key in ("stations", "tour_score"):
            assert by_key[key].support is Support.NO, f"{key} is not a gap any more"
        assert by_key["alerts"].support is Support.YES
        assert "push or email" in str(by_key["alerts"].note)
        assert "SAC's grade" in str(by_key["tour_score"].note)

    def test_no_competitor_column_is_all_unknown(self) -> None:
        """A column of nothing but dots is a product we should not have listed."""
        from apps.public.competitor_matrix import FEATURES, PRODUCTS, Support

        for product in PRODUCTS:
            states = {feature.cells[product.key].support for feature in FEATURES}
            assert states != {Support.UNKNOWN}, f"{product.key} is entirely unchecked"

    def test_every_state_is_explained_in_the_legend(self, page: str) -> None:
        """A reader meeting a glyph can find out what it means."""
        from apps.public.competitor_matrix import SUPPORT_LABELS

        for label in SUPPORT_LABELS.values():
            assert str(label) in page

    def test_matrix_renders_a_cell_per_product_per_feature(self, page: str) -> None:
        """The grid is complete on the page, not just in the data."""
        from apps.public.competitor_matrix import FEATURES, PRODUCTS

        assert page.count('data-support="') == len(FEATURES) * len(PRODUCTS)

    def test_glyphs_are_hidden_from_assistive_technology(self, page: str) -> None:
        """A screen reader gets the label, never the decorative mark."""
        assert 'aria-hidden="true"' in page
        assert "Not established" in page


class TestFocusSectionStaysHonest:
    """The restraint argument is the easiest section to let drift into a boast.

    It claims an advantage from ABSENCE, which no feature table can check,
    so the guard has to be that the same paragraph keeps naming what the
    absence costs. Each test here pins one half of that trade.
    """

    def test_concedes_the_matrix_favours_bigger_products(self, page: str) -> None:
        """The page admits its own table is biased towards accumulation."""
        assert "counts what a product has" in page

    def test_names_what_our_restraint_costs_the_reader(self, page: str) -> None:
        """Three concessions, each naming the competitor who does it better."""
        assert "Restraint is a trade, not a free win" in page
        assert "WhiteRisk will teach you properly and we will not" in page
        assert "a hundred thousand and we have none" in page

    def test_applies_the_no_business_model_risk_to_us_too(self, page: str) -> None:
        """We flag this about AvalancheClarity; it has to cut both ways.

        Without this the page criticises a competitor for being free with
        no visible income while presenting the same fact about ourselves
        as a virtue two sections later.
        """
        assert "That is exactly as true of us." in page

    def test_absence_rows_keep_the_grid_polarity(self) -> None:
        """A filled dot means "what the reader wants" on every row.

        The two absence-shaped rows are phrased positively for this
        reason. If either is ever relabelled to "Has ads" the dots invert
        meaning mid-table and every skim-reader misreads them.
        """
        from apps.public.competitor_matrix import FEATURES, Support

        by_key = {f.key: f for f in FEATURES}
        assert by_key["no_ads"].cells["snowsafe"].support is Support.NO
        assert by_key["no_ads"].cells["snowdesk"].support is Support.YES
        assert by_key["no_iap"].cells["whympr"].support is Support.NO
        assert by_key["no_iap"].cells["snowdesk"].support is Support.YES
