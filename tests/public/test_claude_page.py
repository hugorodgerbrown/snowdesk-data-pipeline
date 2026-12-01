"""
tests/public/test_claude_page.py — the /claude/ page (SNOW-1606).

Covers:
  - 200 signed out and signed in, with no query beyond the shell's.
  - The connector address: SITE_BASE_URL plus the MCP endpoint, as plain
    selectable text outside the Copy button, which the server renders
    ``hidden`` (the no-JavaScript state); the "Copied" strings template.
  - The six examples, each with a source line naming its region, day and
    source, and the page naming the examples' day.
  - The setup switch: Claude checked, two panels of three steps; the Claude
    panel links to claude.ai/plugins; the ChatGPT panel names Settings,
    Plugins and Add MCP server, links to OpenAI's help page and carries the
    plan caveat; both state the free confirmed-email account and that other
    MCP assistants connect the same way.
  - The closing row's three lines, the disconnect link to settings.
  - Page metadata and the page's own share card in place of og-default.png.
  - The approval picture's wording matches mcp_auth/authorize.html.
"""

from __future__ import annotations

import re
from types import SimpleNamespace

import pytest
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client, RequestFactory, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.public.views import CLAUDE_EXAMPLES_DAY
from tests.factories import UserFactory

pytestmark = pytest.mark.django_db

URL = "/claude/"


def _page(client: Client) -> str:
    """Return the rendered /claude/ page.

    Args:
        client: The client to request it as.

    Returns:
        The page's HTML.

    """
    response = client.get(URL)
    assert response.status_code == 200
    return response.content.decode()


def _squish(html: str) -> str:
    """Return ``html`` with every run of whitespace collapsed to one space.

    Args:
        html: Rendered markup.

    Returns:
        The same markup on one line.

    """
    return " ".join(html.split())


def _between(html: str, testid: str, end: str) -> str:
    """Return the markup from a ``data-testid`` up to the next ``end``.

    Args:
        html: Rendered markup.
        testid: The ``data-testid`` to start at.
        end: The string to stop at.

    Returns:
        The slice of markup.

    """
    start = html.index(f'data-testid="{testid}"')
    return html[start : html.index(end, start)]


def _panel(html: str, assistant: str) -> str:
    """Return one assistant's setup panel.

    Args:
        html: The rendered page.
        assistant: ``claude`` or ``chatgpt``.

    Returns:
        The panel's markup, up to the next panel or the end of the section.

    """
    start = html.index(f'data-testid="claude-setup-panel-{assistant}"')
    if assistant == "claude":
        stop = html.index('data-testid="claude-setup-panel-chatgpt"')
    else:
        stop = html.index('data-testid="claude-closing"')
    return html[start:stop]


class TestRenders:
    """The page renders for everyone, from no data of its own."""

    def test_route_name(self) -> None:
        """The page is public:claude at /claude/."""
        assert reverse("public:claude") == URL

    def test_signed_out(self, client: Client) -> None:
        """A signed-out visitor sees the page."""
        assert "Ask Claude about the snow." in _page(client)

    def test_signed_in(self, client: Client) -> None:
        """A signed-in reader sees the same page."""
        client.force_login(UserFactory.create())
        assert "Ask Claude about the snow." in _page(client)

    def test_reads_no_more_than_the_help_page(self, client: Client) -> None:
        """The examples are fixed: the page queries no more than /help/ does."""
        client.get(reverse("public:help"))
        with CaptureQueriesContext(connection) as help_queries:
            client.get(reverse("public:help"))
        with CaptureQueriesContext(connection) as claude_queries:
            client.get(URL)
        assert len(claude_queries) <= len(help_queries)


class TestConnectorAddress:
    """The address to paste, with its Copy button."""

    @override_settings(SITE_BASE_URL="https://snowdesk.example/")
    def test_address_is_absolute_plain_text(self, client: Client) -> None:
        """SITE_BASE_URL plus the MCP endpoint, as text in a <code>."""
        html = _page(client)
        address = "https://snowdesk.example" + reverse("api:mcp:endpoint")
        for testid in ("claude-address", "claude-setup-address"):
            assert re.search(
                rf'data-testid="{testid}"\s*>{re.escape(address)}</code>', html
            )

    @override_settings(SITE_BASE_URL="https://snowdesk.example/")
    def test_copy_button_is_hidden_until_the_script_runs(self, client: Client) -> None:
        """Both buttons carry the address and ``hidden`` in the server HTML."""
        html = _page(client)
        address = "https://snowdesk.example" + reverse("api:mcp:endpoint")
        buttons = re.findall(r"<button[^>]*data-action=\"copy-text\"[^>]*>", html)
        assert len(buttons) == 2
        for button in buttons:
            assert f'data-copy-value="{address}"' in button
            assert re.search(r"\shidden[\s>]", button)

    def test_address_sits_outside_the_button(self, client: Client) -> None:
        """The <code> closes before the button opens, so it selects alone."""
        html = _page(client)
        code = html.index('data-testid="claude-address"')
        assert html.index("</code>", code) < html.index("<button", code)

    def test_copied_string_and_script(self, client: Client) -> None:
        """The module and its "Copied" strings template are on the page."""
        html = _page(client)
        assert 'id="copy-text-strings-template"' in html
        assert 'data-string="copied">Copied</span>' in html
        assert "js/copy_text.js" in html


class TestExamples:
    """Six real answers from one named day."""

    def test_six_examples_each_with_a_source_line(self, client: Client) -> None:
        """Six cards in the grid, each ending on its source line."""
        html = _page(client)
        grid = _between(html, "claude-examples", "</ol>\n            </section>")
        assert grid.count('data-testid="claude-example"') == 6
        assert grid.count('data-testid="assistant-exchange-source"') == 6

    @pytest.mark.parametrize(
        "source",
        [
            "SLF bulletin · Zermatt (CH-4222) · 1 Dec",
            "SLF bulletins · Martigny–Verbier (CH-4115) · 25 Nov – 1 Dec",
            "SLF bulletins · Valais (CH-4) · 1 Dec",
            "Interactive map · SLF bulletins · Valais (CH-4) · 1 Dec",
            "SAC route · Snowdesk forecast · Arolla · 5 Dec · your trips",
            "Open-Meteo · Ruinettes, 2,177 m · 25 Nov – 1 Dec",
        ],
    )
    def test_each_source_names_region_day_and_source(
        self, client: Client, source: str
    ) -> None:
        """Every answer says where, when and from what, as Claude's do."""
        assert source in _page(client)

    @pytest.mark.parametrize(
        "question",
        [
            "What should I watch for in Zermatt today?",
            "Is the danger rising or falling in Verbier?",
            "Which Valais regions are quietest today?",
            "Show me the danger map for the Valais",
            "Plan a tour from Arolla on Saturday for two of us",
            "How much snow has fallen at Verbier this week?",
        ],
    )
    def test_each_question_is_asked(self, client: Client, question: str) -> None:
        """The six questions, from today's problem to new snow."""
        assert question in _page(client)

    def test_the_page_names_the_examples_day(self, client: Client) -> None:
        """The page says the day: Real answers from Tuesday 1 December 2026."""
        assert CLAUDE_EXAMPLES_DAY.isoformat() == "2026-12-01"
        html = _squish(_page(client))
        assert "Real answers from Tuesday 1 December 2026." in html

    def test_the_pictures_are_drawn(self, client: Client) -> None:
        """Danger tiles, the aspect rose, three regions, the trip, the bars."""
        html = _page(client)
        assert html.count('data-testid="claude-example-trend-days"') == 2
        assert 'data-testid="aspect-elevation"' in html
        assert "above 2,400 m" in html
        assert _between(html, "claude-example-regions", "</ul>").count("<li") == 3
        assert 'data-testid="claude-example-trip-card"' in html
        snow = _between(html, "claude-example-snow-days", "</ol>")
        assert snow.count("<li") == 7
        assert snow.count("bg-chart-snow") == 2

    def test_the_opening_shows_an_answer(self, client: Client) -> None:
        """An example conversation sits beside the address."""
        hero = _between(_page(client), "claude-hero", "</section>")
        assert 'data-testid="claude-hero-exchange"' in hero
        assert 'data-testid="claude-address"' in hero


class TestSetup:
    """The Claude · ChatGPT switch and its three steps each."""

    def test_claude_is_chosen_first(self, client: Client) -> None:
        """Two radios in a fieldset; Claude's is checked, ChatGPT's is not."""
        html = _page(client)
        assert re.search(
            r'name="assistant"\s+value="claude"\s+class="peer sr-only"\s+checked',
            html,
        )
        assert not re.search(
            r'name="assistant"\s+value="chatgpt"\s+class="peer sr-only"\s+checked',
            html,
        )

    def test_three_steps_in_each_panel(self, client: Client) -> None:
        """Each panel has its three numbered steps."""
        html = _page(client)
        for assistant in ("claude", "chatgpt"):
            panel = _panel(html, assistant)
            assert panel.count('data-testid="claude-setup-step"') == 3

    def test_panels_switch_by_css_alone(self, client: Client) -> None:
        """ChatGPT's panel is shown by the checked radio, Claude's hidden by it."""
        html = _page(client)
        claude = html[: html.index('data-testid="claude-setup-panel-claude"')]
        chatgpt = html[: html.index('data-testid="claude-setup-panel-chatgpt"')]
        claude_class = claude[claude.rindex("class=") :]
        chatgpt_class = chatgpt[chatgpt.rindex("class=") :]
        assert "group-has-[[value=chatgpt]:checked]/setup:hidden" in claude_class
        assert "hidden group-has-[[value=chatgpt]:checked]/setup:block" in (
            chatgpt_class
        )

    def test_claude_panel_links_to_plugins(self, client: Client) -> None:
        """Step 1 links to claude.ai/plugins, then Add custom connector."""
        panel = _squish(_panel(_page(client), "claude"))
        assert 'href="https://claude.ai/plugins"' in panel
        assert "choose Add and then Add custom connector" in panel

    def test_chatgpt_panel_names_its_menus(self, client: Client) -> None:
        """Settings, then Plugins, then Add, then Add MCP server."""
        panel = _squish(_panel(_page(client), "chatgpt"))
        assert (
            "In ChatGPT, open Settings, then Plugins, choose Add and then Add MCP "
            "server." in panel
        )

    def test_chatgpt_panel_carries_the_plan_caveat(self, client: Client) -> None:
        """It depends on the plan, and OpenAI's page says which."""
        panel = _squish(_panel(_page(client), "chatgpt"))
        assert "Adding your own MCP server depends on your ChatGPT plan." in panel
        assert (
            'href="https://help.openai.com/en/articles/'
            '12584461-developer-mode-and-mcp-apps-in-chatgpt"' in panel
        )

    @pytest.mark.parametrize("assistant", ["claude", "chatgpt"])
    def test_both_panels_state_who_can_connect(
        self, client: Client, assistant: str
    ) -> None:
        """A free account with a confirmed email; other assistants alike."""
        panel = _squish(_panel(_page(client), assistant))
        assert (
            "You need a free Snowdesk account with a confirmed email address." in panel
        )
        assert (
            "Any other assistant that supports MCP connectors connects the same way."
            in panel
        )


class TestClosingRow:
    """Where answers come from, the authority, and disconnecting."""

    def test_three_lines(self, client: Client) -> None:
        """Each of the three says its piece."""
        html = _squish(_page(client))
        assert "Every answer says where it's from" in html
        assert "The bulletin is the authority" in html
        assert "Disconnect any time" in html

    def test_disconnect_links_to_settings(self, client: Client) -> None:
        """The settings link is accounts:settings, where Connected apps is."""
        line = _between(_page(client), "claude-closing-disconnect", "</p>")
        assert f'href="{reverse("accounts:settings")}"' in line
        assert "Connected apps" in line


class TestPageMeta:
    """The page's title, description and own share card."""

    def test_title_and_description(self, client: Client) -> None:
        """Through includes/_page_meta.html, like every page."""
        html = _page(client)
        assert "<title>Ask Claude about the snow · Snowdesk</title>" in _squish(html)
        assert 'property="og:title"' in html
        assert 'name="description"' in html

    @override_settings(SITE_BASE_URL="https://snowdesk.example/")
    def test_share_card_is_its_own(self, client: Client) -> None:
        """og:image and twitter:image are og-claude.jpg at 1200×630."""
        html = _page(client)
        assert re.search(
            r'property="og:image" content="https://snowdesk\.example/static/'
            r'social/og-claude\.jpg"',
            html,
        )
        assert re.search(
            r'name="twitter:image" content="https://snowdesk\.example/static/'
            r'social/og-claude\.jpg"',
            html,
        )
        assert '<meta property="og:image:width" content="1200">' in html
        assert '<meta property="og:image:height" content="630">' in html
        assert 'name="twitter:card" content="summary_large_image"' in html
        assert "og-default.png" not in html


class TestApprovalPicture:
    """Step 3's picture uses the consent page's own words."""

    def test_wording_matches_the_consent_page(self, client: Client) -> None:
        """Heading, Allow and Cancel read as mcp_auth/authorize.html renders them."""
        request = RequestFactory().get("/oauth/authorize/")
        request.user = UserFactory.create()
        consent = _squish(
            render_to_string(
                "mcp_auth/authorize.html",
                {
                    "application": SimpleNamespace(name="Claude"),
                    "scopes": [],
                    "form": [],
                    "account_name": "someone@example.com",
                    "redirect_host": "claude.ai",
                    "consent_path": "/oauth/authorize/",
                },
                request=request,
            )
        )
        heading = re.search(r"<h1[^>]*>\s*(.*?)\s*</h1>", consent)
        assert heading is not None
        assert heading.group(1) == "Connect Claude to Snowdesk?"
        allow = re.search(
            r'data-testid="oauth-approve"[^>]*>\s*(.*?)\s*</button>', consent
        )
        deny = re.search(r'data-testid="oauth-deny"[^>]*>\s*(.*?)\s*</button>', consent)
        assert allow is not None and deny is not None

        panel = _squish(_panel(_page(client), "claude"))
        assert re.search(
            rf'data-testid="claude-approve-heading">\s*{re.escape(heading.group(1))}\s*</p>',
            panel,
        )
        for testid, label in (
            ("claude-approve-allow", allow.group(1)),
            ("claude-approve-cancel", deny.group(1)),
        ):
            assert re.search(
                rf'data-testid="{testid}"\s*>{re.escape(label)}</span>', panel
            )

    def test_chatgpt_is_named_in_its_own_panel(self, client: Client) -> None:
        """The same heading with ChatGPT's name."""
        panel = _squish(_panel(_page(client), "chatgpt"))
        assert "Connect ChatGPT to Snowdesk?" in panel
