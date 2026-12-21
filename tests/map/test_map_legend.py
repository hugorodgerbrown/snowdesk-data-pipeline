"""
tests/map/test_map_legend.py — the map legend's two tiers (3 Nov 2026).

The (i) card opens on "On the map now", one compact key per layer that
static/js/map_legend.js shows only while the current view draws it, and
keeps every key and the sources on a second page, "All keys & sources"
(reached by "Show all", SNOW-1586),
whose full descriptions are the help page's "Map key" topic. These tests
pin the server-rendered half: the two pages, the keys and their order, the
danger scale shown once, the wildlife zones behind their flag, "Show
map demo" moved from the card to the "?" menu, and the card's header:
the shared panel header with the info glyph, "Map key" and ×, at every
width (SNOW-1517's phone-only ×, made every width by SNOW-1523).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from waffle.testutils import override_flag

from tests.factories import UserFactory

#: The map partial the card is rendered from.
EMBED_TEMPLATE = "apps/map/templates/public/partials/_map_embed.html"

TERRAIN_CLASS_URL = "https://tiles.example.test/terrain-class/{z}/{x}/{y}.png"

#: The first tier's keys, in card order: the day's first, then every day's.
#: Mirrors KEYS in static/js/map_legend_core.js.
KEYS = [
    "danger",
    "problem_terrain",
    "community_reports",
    "weather",
    "terrain_filter",
    "ski_tours",
    "rest_zones",
    "routes",
    "pins",
    "boundaries",
    "location",
    "downloads",
]


def _section(page: str, marker: str) -> str:
    """Return the section a marker opens, to its closing tag.

    Args:
        page: One of the card's pages.
        marker: An attribute that names the section.

    Returns:
        The section's markup.

    """
    section = page[page.index(marker) :]
    return section[: section.index("</section>")]


def _map(client: Client | None = None) -> str:
    """Return the map page's markup.

    Args:
        client: The client to fetch with; an anonymous one by default.

    Returns:
        The decoded page.

    """
    return (client or Client()).get(reverse("public:map")).content.decode()


def _card(content: str) -> str:
    """Return the legend card's markup, up to the date picker that follows it.

    Args:
        content: The map page.

    Returns:
        The card's markup.

    """
    card = content[content.index('id="map-legend-card"') :]
    return card[: card.index('id="map-calendar"')]


def _panel(content: str, name: str) -> str:
    """Return one of the card's two pages.

    Args:
        content: The map page.
        name: ``now`` or ``all``.

    Returns:
        The page's markup, to the start of the next one or the card's end.

    """
    card = _card(content)
    panel = card[card.index(f'data-legend-panel="{name}"') :]
    if name == "now":
        panel = panel[: panel.index('data-legend-panel="all"')]
    return panel


@pytest.fixture(autouse=True)
def _terrain_tiles(settings: Any) -> None:
    """Serve terrain-class tiles, which the two terrain keys are gated on."""
    settings.TERRAIN_CLASS_TILE_URL = TERRAIN_CLASS_URL


@pytest.fixture
def signed_in_drawer() -> Client:
    """Return a client signed in with the route_drawing flag on for it."""
    client = Client()
    client.force_login(UserFactory.create())
    return client


@pytest.mark.django_db
class TestTwoPages:
    """The card is two pages, and it opens on the first."""

    def test_the_card_opens_on_the_map_now(self) -> None:
        """The first page is shown, the second hidden, the card says which."""
        card = _card(_map())
        assert 'data-legend-page="now"' in card
        assert re.search(r'data-legend-panel="now"\s*>', card)
        assert re.search(r'data-legend-panel="all"\s+hidden', card)

    def test_each_page_leads_to_the_other(self) -> None:
        """The "Show all" button (SNOW-1586) goes on; the back button comes back."""
        content = _map()
        now = _panel(content, "now")
        assert 'data-legend-go="all"' in now
        more = now[now.index('data-legend-go="all"') :]
        assert (
            more[: more.index("</button>")]
            .split(">", 1)[1]
            .strip()
            .startswith("Show all")
        )
        assert "All keys & sources" not in now
        back = _panel(content, "all")
        assert 'data-legend-go="now"' in back
        assert "aria-label='Back to on the map now'" in back


def _phone_spans(css: str) -> list[tuple[int, int]]:
    """Return the start and end of every phone-width block in a stylesheet.

    Args:
        css: The stylesheet.

    Returns:
        One (start, end) offset pair per ``@media (max-width: 639.98px)``.

    """
    query = "@media (max-width: 639.98px) {"
    spans, start = [], css.find(query)
    while start != -1:
        depth, i = 1, start + len(query)
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        spans.append((start, i))
        start = css.find(query, i)
    return spans


@pytest.mark.django_db
class TestTheHeader:
    """SNOW-1523: the shared panel header, above both pages, every width.

    SNOW-1517 gave the card a phone-only ×; this ticket makes the header
    every roundel's panel shares: the info glyph, "Map key" and ×.
    """

    def _head(self) -> str:
        card = _card(_map())
        head = card[card.index('class="map-legend-card-head"') :]
        return head[: head.index('data-legend-panel="now"')]

    def test_the_card_carries_the_shared_header(self) -> None:
        """The info glyph, then "Map key", then a × the card closes on."""
        head = self._head()
        icon = render_to_string("includes/_icon_info.html", {"size": 22})
        assert icon in head
        title = re.search(r'text-lg font-semibold text-text-1"\s*>\s*Map key\s*<', head)
        assert title
        assert head.index(icon) < title.start()
        button = re.search(r"<button[^>]*data-action=\"legend-close\"[^>]*>", head)
        assert button
        assert 'type="button"' in button[0]
        assert 'aria-label="Close map key"' in button[0]
        assert title.start() < button.start()

    def test_the_header_sits_outside_both_pages(self) -> None:
        """Above "On the map now" and "All keys & sources", in neither."""
        content = _map()
        card = _card(content)
        assert card.index("map-legend-card-head") < card.index(
            'data-legend-panel="now"'
        )
        for page in ("now", "all"):
            assert 'data-action="legend-close"' not in _panel(content, page)
            assert ">Map key<" not in _panel(content, page)

    def test_the_old_eyebrow_is_gone(self) -> None:
        """No "On the map now" label on the first page."""
        now = _panel(_map(), "now")
        assert "On the map now" not in now
        assert "map-legend-eyebrow" not in now

    def test_the_header_shows_at_every_width(self) -> None:
        """Nothing hides the head or its ×, and it is pinned everywhere."""
        css = Path(settings.BASE_DIR, "static/css/map.css").read_text()
        assert "map-legend-close" not in css
        assert "basemap-menu-close" not in css
        head = re.search(r"\n\.map-legend-card-head \{([^}]*)\}", css)
        assert head
        assert "position: sticky;" in head[1]
        assert "display: none" not in head[1]
        spans = _phone_spans(css)
        for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", css):
            if re.search(r"\.map-legend-card-head\b", match[1]):
                assert "display: none" not in match[2], match[1].strip()
                if any(a < match.start() < b for a, b in spans):
                    # A phone rule only repaints it on the opaque card.
                    assert "position" not in match[2], match[1].strip()

    def test_the_second_page_head_stops_under_it(self) -> None:
        """The pinned "All keys & sources" head sits under the card's head."""
        css = Path(settings.BASE_DIR, "static/css/map.css").read_text()
        rule = re.search(
            r"\n\.map-legend-all-head \{\s*position: sticky;([^}]*)\}", css
        )
        assert rule
        assert "top: 54px;" in rule[1]

    def test_the_closed_card_is_out_of_the_tab_order(self) -> None:
        """Hidden once closed at every width, not only on a phone."""
        css = Path(settings.BASE_DIR, "static/css/map.css").read_text()
        spans = _phone_spans(css)
        closed = re.search(r"\n\.map-legend-card \{[^}]*visibility: hidden;", css)
        assert closed
        assert not any(a < closed.start() < b for a, b in spans)
        opened = re.search(
            r'\n\.map-legend\[data-state="expanded"\] \.map-legend-card \{[^}]*'
            r"visibility: visible;",
            css,
        )
        assert opened
        assert not any(a < opened.start() < b for a, b in spans)

    def test_the_title_is_translated(self) -> None:
        """Its name is a catalogue string, not a literal in the markup."""
        template = Path(settings.BASE_DIR, EMBED_TEMPLATE).read_text()
        assert '{% trans "Map key" as legend_card_title %}' in template
        catalogue = Path(settings.BASE_DIR, "locale/en/LC_MESSAGES/django.po")
        assert 'msgid "Map key"' in catalogue.read_text()


@pytest.mark.django_db
class TestFirstTier:
    """One key per layer, in order, compact, each switched by map_legend.js."""

    @override_flag("route_drawing", active=True)
    def test_every_key_is_there_in_order(self, signed_in_drawer: Client) -> None:
        """Every overlay has a key, once each, the day's first."""
        now = _panel(_map(signed_in_drawer), "now")
        found = re.findall(r'data-legend-key="([a-z_]+)"', now)
        assert found == KEYS

    def test_the_danger_scale_is_shown_once(self) -> None:
        """The strip is the scale; problem slopes say "same colours"."""
        now = _panel(_map(), "now")
        assert now.count("map-legend-strip ") + now.count('map-legend-strip"') == 1
        for level in (
            "low",
            "moderate",
            "considerable",
            "high",
            "very-high",
            "no-rating",
        ):
            assert f"map-legend-swatch--{level}" in now
        problem = now[now.index('data-legend-key="problem_terrain"') :]
        problem = problem[: problem.index("</section>")]
        assert "map-legend-swatch--terrain-" in problem
        assert "map-legend-swatch--terrain-very_high" not in problem
        assert "Danger colours where the model is not used" in problem
        # SNOW-1720: the SLABS model's own pair, and what it is.
        assert "map-legend-swatch--terrain-slabs-high" in problem
        assert "map-legend-swatch--terrain-slabs-elevated" in problem
        assert "A planning starting point, not a verdict" in problem

    def test_the_danger_key_carries_the_sub_levels(self) -> None:
        """SNOW-1529: 3-, 3= and 3+ under the scale, view-tested on page one.

        Spelled as stored, "=" included, with the dotted swatches the map
        draws; page two shows the same rows unconditionally.
        """
        now = _panel(_map(), "now")
        danger = _section(now, 'data-legend-key="danger"')
        assert 'data-legend-item="danger-sublevels"' in danger
        assert "map-legend-swatch--leans-down" in danger
        assert "map-legend-swatch--leans-up" in danger
        for label in ("3-", "3=", "3+"):
            assert label in danger, label
        assert "SLF sub-levels" in danger
        everything = _panel(_map(), "all")
        assert "map-legend-swatch--leans-up" in everything
        assert "3=" in everything

    def test_the_rows_inside_a_key_are_view_tested(self) -> None:
        """Field-report families and states, and the pins, each name a row."""
        now = _panel(_map(), "now")
        for item in (
            "report-WARNING",
            "report-SURFACE",
            "report-TRAIL",
            "report-live",
            "report-recent",
            "pin-pinned",
            "pin-favourite",
            "route-climb",
            "route-descent",
            "route-slope",
            "route-flat",
            "route-transition",
            "route-ends",
            "route-risk-elevated",
            "route-risk-high",
            "boundary-major",
            "boundary-minor",
            "boundary-micro",
            "boundary-unsupported",
            "boundary-grouping",
        ):
            assert f'data-legend-item="{item}"' in now, item
        # SNOW-1504: resorts are not a map layer, so no plain "Resort" row.
        assert 'data-legend-item="pin-resort"' not in now

    @override_flag("route_drawing", active=True)
    def test_ski_tours_are_keyed_as_drawn(self, signed_in_drawer: Client) -> None:
        """A way up, a way down, a summit and a hut, each a mark of its own."""
        tours = _section(
            _panel(_map(signed_in_drawer), "now"), 'data-legend-key="ski_tours"'
        )
        for item, mark in (
            ("tour-up", "map-legend-line--tour-up"),
            ("tour-down", "map-legend-line--tour-down"),
            ("tour-summit", "map-legend-mark--summit"),
            ("tour-hut", "map-legend-mark--hut"),
        ):
            assert f'data-legend-item="{item}"' in tours
            assert mark in tours

    def test_weather_boundaries_and_position_are_keyed(self) -> None:
        """The weather symbol, the boundary tiers and the position dot."""
        now = _panel(_map(), "now")
        weather = _section(now, 'data-legend-key="weather"')
        assert "partly_cloudy-day.svg" in weather
        assert "Height of the point" in weather
        boundaries = _section(now, 'data-legend-key="boundaries"')
        for tier in ("major", "minor", "micro", "unsupported", "grouping"):
            assert f"map-legend-line--{tier}" in boundaries
        assert "map-legend-mark--location" in _section(
            now, 'data-legend-key="location"'
        )

    def test_it_says_so_when_nothing_needs_a_key(self) -> None:
        """An empty view gets a line, hidden until map_legend.js shows it."""
        now = _panel(_map(), "now")
        assert re.search(r"data-legend-empty\s+hidden", now)
        assert "Nothing in this view needs a key." in now

    def test_the_credit_line_and_no_long_attribution(self) -> None:
        """The first tier carries the one-line credit; the licences are page two."""
        content = _map()
        now = _panel(content, "now")
        assert "data-legend-sources" in now
        assert 'id="map-attribution-section"' not in now
        assert "Avalanche data" not in now
        everything = _panel(content, "all")
        assert 'id="map-attribution-section"' in everything
        assert "Avalanche data" in everything
        assert reverse("public:colophon") in everything


@pytest.mark.django_db
class TestRestZones:
    """The wildlife zones' key ships with the layer, behind route_drawing."""

    @override_flag("route_drawing", active=True)
    def test_four_rows_in_the_readers_words(self, signed_in_drawer: Client) -> None:
        """Hugo's labels: by law and advised, each in season and faint out of it."""
        now = _panel(_map(signed_in_drawer), "now")
        zones = now[now.index('data-legend-key="rest_zones"') :]
        zones = zones[: zones.index("</section>")]
        assert "Closed by law" in zones
        assert "Advised" in zones
        assert "Closed by law, out of season" in zones
        assert "Advised, out of season" in zones
        for kind in (
            "binding",
            "recommended",
            "binding-out-of-season",
            "recommended-out-of-season",
        ):
            assert f'data-legend-item="rest-{kind}"' in zones
            assert f"map-legend-swatch--rest-{kind}" in zones

    def test_no_key_without_the_layer(self) -> None:
        """Anonymous, the flag is never asked, and neither page names the zones."""
        card = _card(_map())
        assert 'data-legend-key="rest_zones"' not in card
        assert 'data-legend-on="rest_zones"' not in card


@pytest.mark.django_db
class TestSecondTier:
    """Every key short, the "On" marks, and the way to the full descriptions."""

    @override_flag("route_drawing", active=True)
    def test_every_key_has_an_on_mark(self, signed_in_drawer: Client) -> None:
        """One hidden "On" per first-tier key, for map_legend.js to show."""
        everything = _panel(_map(signed_in_drawer), "all")
        marks = re.findall(r'data-legend-on="([a-z_]+)"\s+hidden', everything)
        assert marks == KEYS

    def test_the_full_scale_and_the_help_topic(self) -> None:
        """The danger scale in words, and a link to the Map key topic."""
        everything = _panel(_map(), "all")
        for label in (
            "Low (1)",
            "Moderate (2)",
            "Considerable (3)",
            "High (4)",
            "Very high (5)",
        ):
            assert label in everything
        assert "#help-topic-map-key" in everything

    @override_flag("route_drawing", active=True)
    def test_every_key_is_drawn_not_described(self, signed_in_drawer: Client) -> None:
        """Hugo: "the entries must be visual" — each key is its marks, no prose.

        Every section of the second page but the sources carries a swatch,
        a line sample or a mark, and none carries a paragraph.
        """
        everything = _panel(_map(signed_in_drawer), "all")
        keys = everything[: everything.index("map-legend-help-link")]
        sections = keys.split('<section class="map-legend-section">')[1:]
        assert len(sections) == len(KEYS)
        for section in sections:
            assert re.search(r"map-legend-(swatch|line|mark|pin|icon)", section), (
                section[:200]
            )
            assert "map-legend-attribution" not in section, section[:200]

    def test_the_second_page_rows_are_not_view_tested(self) -> None:
        """Page two shows every row: it carries no data-legend-item, no test ids."""
        everything = _panel(_map(), "all")
        assert "data-legend-item" not in everything
        assert 'data-testid="map-legend-observations-' not in everything
        assert "data-terrain-filter-key" not in everything


@pytest.mark.django_db
class TestHelpMenuPanelsDemo:
    """The "?" menu's demo is the panels demo, not the exploded layers (18 Nov 2026)."""

    @staticmethod
    def _menu(content: str) -> str:
        """Return the "?" menu's list."""
        menu = content[content.index('id="map-help-menu"') :]
        return menu[: menu.index("</ul>")]

    def test_the_exploded_layers_link_is_gone_from_the_menu_and_the_card(self) -> None:
        """Show map demo and Show me around again are both gone."""
        content = _map()
        assert "Show map demo" not in content
        assert 'id="map-explainer-link"' not in content
        assert "Show me around again" not in self._menu(content)

    def test_where_to_start_comes_first(self) -> None:
        """The "Where to start" row reopens the first-visit card, first.

        SNOW-1573 put it second, after help mode; on 30 Nov 2026 Hugo moved
        it to the top and renamed help mode's row "Map tour". The card
        always has Find my resort, so the row is never left out.
        """
        menu = self._menu(_map())
        assert "Where to start" in menu
        assert "Map tour" in menu
        assert "Show me the panels" not in menu
        assert menu.index('data-help-menu="welcome"') < menu.index(
            'data-help-menu="help-mode"'
        )
        assert menu.index('data-help-menu="help-mode"') < menu.index(
            'data-help-menu="pages"'
        )


@pytest.mark.django_db
class TestSendFeedbackInHelpMenu:
    """The "?" menu ends with a Send feedback line (SNOW-1503)."""

    def test_a_line_under_the_list_opens_feedback_from_the_map(self) -> None:
        """A line after the rows, not a row, carrying the map as ?from=."""
        content = _map()
        menu = content[content.index('id="map-help-menu"') :]
        rows, after = menu.split("</ul>", 1)
        assert 'data-help-menu="feedback"' not in rows
        line = after[: after.index('data-testid="map-help-menu-legal"')]
        assert 'data-testid="map-help-menu-feedback"' in line
        assert 'href="/feedback/?from=%2Fmap%2F"' in line
        assert "Send feedback" in line


@pytest.mark.django_db
class TestMapKeyHelpTopic:
    """The legend's long form is a help topic of its own."""

    def test_the_topic_describes_every_key(self) -> None:
        """One paragraph per key, rest zones' three states among them."""
        content = Client().get(reverse("public:help")).content.decode()
        assert 'id="help-topic-map-key"' in content
        for part in (
            "tiers",
            "danger",
            "problem-terrain",
            "field-reports",
            "weather",
            "steep-terrain",
            "ski-tours",
            "rest-zones",
            "routes",
            "pins",
            "boundaries",
            "location",
            "downloads",
        ):
            assert f'data-testid="help-map-key-{part}"' in content, part
        assert "Closed by law, out of season" in content
        assert "Advised, out of season" in content
