"""
tests/public/test_page_meta.py — The sharing-metadata standard (SNOW-553).

Nine pages shipped with generic, un-deduped link-unfurl cards because
omitting og:title / og:description / og:url looked exactly like deciding
not to set them. These tests remove that ambiguity: every page rendered
from ``public/base.html`` must be in one of two states, and a page in
neither fails.

  1. **Sharing.** The full page-identity set is present: og:title,
     og:description, og:url, twitter:title, twitter:description.
  2. **Opted out.** None of the og:/twitter: identity tags is present.
     og:url still is — that is the page's identity, not a card.

A newly added page inherits base.html's fallback page_meta block, which
emits an empty description and no title of its own, so it fails
``test_every_page_sets_a_title_and_description`` rather than shipping a
generic card.

The whitespace sweep is the regression test for the second defect in the
ticket: block bodies reflowed by ``djangofmt`` leaked literal newlines and
indentation into ``content="…"`` attributes, which reached the Google SERP
snippet.
"""

from __future__ import annotations

import datetime
import re

import pytest
from django.conf import settings
from django.test import Client
from django.urls import reverse
from pytest_django.fixtures import Settings

from apps.public.views import SCAN_STICKER_TARGET
from apps.trips.services.shares import mint_trip_share
from tests.factories import (
    MicroRegionFactory,
    ResortFactory,
    SubRegionFactory,
    TripFactory,
)
from tests.public.test_social_briefing import (
    DAY as BRIEFING_DAY,
    briefing_bulletin,
    verbier_render_model,
)

# Every meta/title tag this module reasons about.
IDENTITY_PROPERTIES = ("og:title", "og:description")
IDENTITY_NAMES = ("twitter:title", "twitter:description")

_META_CONTENT_RE = re.compile(
    r"<meta[^>]*\scontent=\"(?P<content>[^\"]*)\"[^>]*>", re.IGNORECASE
)
_TITLE_RE = re.compile(r"<title>(?P<title>.*?)</title>", re.IGNORECASE | re.DOTALL)


def _has_property(html: str, prop: str) -> bool:
    """Return True when ``html`` carries a ``<meta property="prop">`` tag."""
    return f'property="{prop}"' in html


def _has_name(html: str, name: str) -> bool:
    """Return True when ``html`` carries a ``<meta name="name">`` tag."""
    return f'name="{name}"' in html


def _meta_content(html: str, prop: str) -> str:
    """Return the ``content`` of the ``<meta property="prop">`` tag."""
    match = re.search(
        rf'<meta\s+property="{re.escape(prop)}"\s+content="([^"]*)"', html
    )
    assert match is not None, f"no {prop} tag in page"
    return match.group(1)


@pytest.fixture
def sharing_pages(db: None) -> dict[str, str]:
    """URLs of every page expected to emit a full sharing set.

    This dict is HAND-MAINTAINED — nothing here walks the URL conf — so a
    new shareable page has to be added by hand or nothing checks it.
    """
    subregion = SubRegionFactory.create()
    region = MicroRegionFactory.create(
        region_id="CH-4115", name="Valais", subregion=subregion
    )
    resort = ResortFactory.create(name="Verbier", region=region)
    return {
        "home": reverse("public:home"),
        "map": reverse("public:map"),
        "help": reverse("public:help"),
        "colophon": reverse("public:colophon"),
        # SNOW-836. Built to be shared — it is the page a link to Snowdesk
        # gets sent alongside — so a full card is the whole point of it.
        "compare": reverse("public:compare"),
        # SNOW-1606. Snowdesk in Claude: shared to show what an assistant can
        # answer, with its own card (tests/public/test_claude_page.py).
        "claude": reverse("public:claude"),
        "privacy": reverse("public:privacy"),
        # ``public:terms`` is deliberately absent: SNOW-770 merged its page
        # into the Terms of Service and left the URL as a permanent
        # redirect. A redirect renders no metadata of its own, and the page
        # it lands on is the next entry.
        "terms_of_service": reverse("public:terms_of_service"),
        "how_to_read_bulletin": reverse("public:how_to_read_bulletin"),
        # SNOW-1797. How accurate snow forecasts are.
        "forecast_accuracy": reverse("public:forecast_accuracy"),
        "resort": resort.get_absolute_url(),
        # SNOW-1150. The resorts index is a search landing page and the hub
        # every resort page hangs off, so it carries a full card.
        "resorts": reverse("public:resorts"),
        "bulletin": region.get_absolute_url(),
        # SNOW-821. The trip share page carries a full card AND `noindex`,
        # which are independent (see includes/_page_meta.html): unfurling
        # in a message is the point of the link, being findable in search
        # would defeat the token. Dated a week out from the real clock
        # rather than pinned, because the link's liveness is measured from
        # the trip's own date — a fixed past date would mint a dead link.
        #
        # ``/trips/`` and ``/trips/<uuid>/`` are deliberately in NEITHER
        # dict: both are behind auth, and this module's client is
        # anonymous, so either would assert against a 302 with no body.
        # They are covered in tests/trips/ with a signed-in client.
        "trip_share": _shared_trip_url(),
    }


def _shared_trip_url() -> str:
    """Return the public URL of a freshly shared, future-dated trip."""
    trip = TripFactory.create(
        name="Rosablanche",
        date=datetime.date.today() + datetime.timedelta(days=7),
    )
    mint_trip_share(trip.created_by, trip.uuid)
    trip.refresh_from_db()
    return reverse("trips:share_page", args=[trip.share_token])


@pytest.fixture
def opted_out_pages(db: None) -> dict[str, str]:
    """URLs of every page expected to opt out of the sharing set."""
    return {
        "sign_in": reverse("accounts:sign_in"),
        "register": reverse("accounts:register"),
        "reset_password": reverse("accounts:reset_password"),
        # A _status_page.html child, so this also covers the eleven
        # confirmation pages that share that parent.
        "account_deleted": reverse("accounts:account_deleted"),
        # SNOW-1630. A briefing slide is raw material for a post, public
        # only so the screenshot job needs no session: no card, noindex.
        "briefing_slide": _briefing_slide_url(),
        # SNOW-1773. The sticker's page lives only behind a QR code: noindex.
        "scan_page": SCAN_STICKER_TARGET,
    }


def _briefing_slide_url() -> str:
    """Return the cover slide's URL for a resort whose region has a bulletin."""
    region = MicroRegionFactory.create(subregion=SubRegionFactory.create())
    resort = ResortFactory.create(name="Bruson", region=region)
    briefing_bulletin(region, verbier_render_model())
    return reverse(
        "public:briefing_slide", args=[resort.slug, BRIEFING_DAY.isoformat(), 1]
    )


class TestSharingPages:
    """Pages that must carry a complete, self-consistent sharing set."""

    def test_every_page_sets_a_title_and_description(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """No page renders base.html's empty fallback metadata."""
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            title = _TITLE_RE.search(html)
            assert title is not None, f"{label}: no <title> tag"
            assert title.group("title").strip(), f"{label}: empty <title>"
            description = re.search(r'<meta name="description" content="([^"]*)"', html)
            assert description is not None, f"{label}: no description meta"
            assert description.group(1).strip(), f"{label}: empty description"

    def test_every_page_emits_the_full_identity_set(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """og:title/description and twitter:title/description are all present.

        This is the assertion that would have caught the original bug —
        nine of these ten pages emitted none of these four tags.
        """
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            for prop in IDENTITY_PROPERTIES:
                assert _has_property(html, prop), f"{label}: missing {prop}"
            for name in IDENTITY_NAMES:
                assert _has_name(html, name), f"{label}: missing {name}"

    def test_og_title_matches_twitter_title(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """The two card titles cannot drift — one emitter fills both."""
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            og = _meta_content(html, "og:title")
            twitter = re.search(r'<meta name="twitter:title" content="([^"]*)"', html)
            assert twitter is not None, f"{label}: no twitter:title"
            assert og == twitter.group(1), f"{label}: card titles disagree"

    def test_og_url_is_absolute_and_origin_keyed(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """og:url is built from SITE_BASE_URL, not the request's Host header."""
        base = settings.SITE_BASE_URL.rstrip("/")
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            og_url = _meta_content(html, "og:url")
            assert og_url.startswith(base), (
                f"{label}: og:url {og_url!r} not under {base}"
            )


class TestOptedOutPages:
    """Pages that deliberately emit no share card."""

    def test_no_card_identity_tags(
        self, client: Client, opted_out_pages: dict[str, str]
    ) -> None:
        """None of the four card-identity tags is present."""
        for label, url in opted_out_pages.items():
            html = client.get(url).content.decode()
            for prop in IDENTITY_PROPERTIES:
                assert not _has_property(html, prop), f"{label}: leaked {prop}"
            for name in IDENTITY_NAMES:
                assert not _has_name(html, name), f"{label}: leaked {name}"

    def test_title_and_description_still_render(
        self, client: Client, opted_out_pages: dict[str, str]
    ) -> None:
        """Opting out withholds the card, not the tab title or the SERP snippet."""
        for label, url in opted_out_pages.items():
            html = client.get(url).content.decode()
            title = _TITLE_RE.search(html)
            assert title is not None and title.group("title").strip(), (
                f"{label}: opting out should not drop the <title>"
            )

    def test_og_url_is_still_emitted(
        self, client: Client, opted_out_pages: dict[str, str]
    ) -> None:
        """og:url is page identity, not a sharing affordance — it stays."""
        for label, url in opted_out_pages.items():
            html = client.get(url).content.decode()
            assert _has_property(html, "og:url"), f"{label}: lost og:url"


class TestNoWhitespaceLeaks:
    """Every rendered meta content attribute is a clean single line.

    The bulletin and resort descriptions used to render with literal
    newlines and template indentation inside content="…", because
    djangofmt reflowed the block bodies that filled them. The |squish
    filter in the shared emitter is what prevents it; this is the test
    that keeps it prevented.
    """

    def test_no_newlines_or_double_spaces_in_meta_content(
        self,
        client: Client,
        sharing_pages: dict[str, str],
        opted_out_pages: dict[str, str],
    ) -> None:
        """No meta content attribute contains a newline or a run of two spaces."""
        for label, url in {**sharing_pages, **opted_out_pages}.items():
            html = client.get(url).content.decode()
            for match in _META_CONTENT_RE.finditer(html):
                content = match.group("content")
                assert "\n" not in content, f"{label}: newline in {content!r}"
                assert "  " not in content, f"{label}: double space in {content!r}"

    def test_title_tag_is_a_clean_single_line(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """The <title> is squished too — it shares the emitter."""
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            title = _TITLE_RE.search(html)
            assert title is not None
            assert "\n" not in title.group("title"), f"{label}: newline in <title>"
            assert "  " not in title.group("title"), f"{label}: double space in <title>"


class TestNoDoubleEscaping:
    """A name with an apostrophe is escaped exactly once in every title tag.

    Page titles are built with ``{% blocktrans … asvar %}``, which escapes
    the name and marks the result safe. ``|squish`` used to return a plain
    string, so autoescape ran again and the tab for "Val d'Entremont-Val
    Ferret" read "Val d&#x27;Entremont…" (the HTML had ``&amp;#x27;``).
    """

    @pytest.fixture
    def apostrophe_pages(self, db: None) -> dict[str, str]:
        """URLs of a bulletin and a resort page whose names carry an apostrophe."""
        subregion = SubRegionFactory.create()
        region = MicroRegionFactory.create(
            region_id="CH-4244",
            name="Val d'Entremont-Val Ferret",
            subregion=subregion,
        )
        resort = ResortFactory.create(name="Val d'Isère", region=region)
        return {
            "bulletin": region.get_absolute_url(),
            "resort": resort.get_absolute_url(),
        }

    def test_title_and_share_tags_escape_apostrophe_once(
        self, client: Client, apostrophe_pages: dict[str, str]
    ) -> None:
        """<title>, og:title and twitter:title carry &#x27;, never &amp;#x27;."""
        for label, url in apostrophe_pages.items():
            html = client.get(url).content.decode()
            assert "&amp;#x27;" not in html, f"{label}: apostrophe double-escaped"
            title = _TITLE_RE.search(html)
            assert title is not None, f"{label}: no <title> tag"
            assert "d&#x27;" in title.group("title"), f"{label}: {title.group()!r}"
            assert "d&#x27;" in _meta_content(html, "og:title"), label
            twitter = re.search(r'<meta name="twitter:title" content="([^"]*)"', html)
            assert twitter is not None and "d&#x27;" in twitter.group(1), label


class TestBulletinEmptyState:
    """A bulletin page for a date with no data keeps its identity."""

    def test_empty_state_still_emits_og_url(self, client: Client, db: None) -> None:
        """The danger_key guard used to strip og:url from empty-state pages.

        That was the worst case of the bug: the page most in need of
        being deduped against its populated twin was the one that lost
        the tag platforms dedupe on.
        """
        subregion = SubRegionFactory.create()
        region = MicroRegionFactory.create(
            region_id="CH-4116", name="Berner Oberland", subregion=subregion
        )
        url = region.get_absolute_url(datetime.date(2020, 1, 1))
        html = client.get(url).content.decode()
        assert _has_property(html, "og:url")
        assert _has_property(html, "og:title")
        assert _has_property(html, "og:description")

    def test_empty_state_og_url_is_the_canonical_url(
        self, client: Client, db: None
    ) -> None:
        """og:url and <link rel=canonical> agree, so neither can drift."""
        subregion = SubRegionFactory.create()
        region = MicroRegionFactory.create(
            region_id="CH-4117", name="Graubünden", subregion=subregion
        )
        url = region.get_absolute_url(datetime.date(2020, 1, 1))
        html = client.get(url).content.decode()
        og_url = _meta_content(html, "og:url")
        canonical = re.search(r'<link rel="canonical" href="([^"]*)"', html)
        assert canonical is not None, "no canonical link"
        assert og_url == canonical.group(1)


class TestOgType:
    """og:type is a page-level choice, not a site-wide constant (SNOW-555)."""

    def test_non_bulletin_pages_are_website(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """Every page except the bulletin keeps og:type=website."""
        for label, url in sharing_pages.items():
            if label == "bulletin":
                continue
            html = client.get(url).content.decode()
            assert _meta_content(html, "og:type") == "website", (
                f"{label}: wrong og:type"
            )

    def test_non_bulletin_pages_carry_no_article_properties(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """No page picks up orphaned article:* properties."""
        for label, url in sharing_pages.items():
            if label == "bulletin":
                continue
            html = client.get(url).content.decode()
            assert "article:published_time" not in html, (
                f"{label}: leaked published_time"
            )
            assert "article:modified_time" not in html, f"{label}: leaked modified_time"

    def test_og_type_is_emitted_exactly_once(
        self, client: Client, sharing_pages: dict[str, str]
    ) -> None:
        """Moving og:type out of base.html must not leave a duplicate behind."""
        for label, url in sharing_pages.items():
            html = client.get(url).content.decode()
            head = html.split("</head>")[0]
            assert head.count('property="og:type"') == 1, f"{label}: duplicate og:type"


class TestStagingIsNoindex:
    """Off production every page is noindex, so staging never competes."""

    def test_staging_pages_are_noindex(
        self, client: Client, sharing_pages: dict[str, str], settings: Settings
    ) -> None:
        """On staging, every sharing page carries one robots noindex tag."""
        settings.SITE_ENVIRONMENT = "staging"
        for label, url in sharing_pages.items():
            head = client.get(url).content.decode().split("</head>")[0]
            assert head.count('<meta name="robots" content="noindex') == 1, (
                f"{label}: not noindex on staging"
            )

    def test_production_pages_stay_indexable(
        self, client: Client, sharing_pages: dict[str, str], settings: Settings
    ) -> None:
        """On production, only the pages that ask for noindex carry it."""
        settings.SITE_ENVIRONMENT = "production"
        for label in ("home", "map", "resort", "bulletin"):
            html = client.get(sharing_pages[label]).content.decode()
            assert 'name="robots"' not in html, f"{label}: noindex on production"
