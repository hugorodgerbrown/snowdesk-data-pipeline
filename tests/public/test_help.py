"""
tests/public/test_help.py — Tests for the /help page (SNOW-456).

Covers:

  * ``GET /help/`` returns HTTP 200 for an anonymous user; the URL reverses
    to ``/help/``; the heading marker is present.
  * The fifteen always-on topic panels render regardless of waffle flag
    state.
  * The map panel's favourites-overlay, community-reports, and
    Report-button sentences are always present.
  * Every control in the map's own control column has a topic here, and the
    map's coachmark tour has a step for each one. Routes shipped with
    neither, which is what that pair of tests exists to stop recurring.
  * The map tour itself (SNOW-1525): nine steps in four chapters; the Saved
    step names all five kinds, each with its icon; Saved and Help fall
    through to their tab-bar tabs in the installed app, and Help's copy
    names no "?"; no step targets an element CSS never draws.
  * The SNOW-744 illustrations: each illustrated topic renders one, every
    illustration is inert, the four panel illustrations carry namespaced
    switch ids, and none of them reaches the database.
  * The Sync-log panel is gated on the ``sync_log`` per-user waffle flag —
    absent by default, present under ``@override_flag``. It is the only
    gated panel left, and now the only gate on this page at all: SNOW-724
    opened the Map-weather (SNOW-573) and Slope-angle (SNOW-691) topics to
    everyone, and SNOW-749's downloads paragraphs ship ungated after its
    own ``download_sync`` flag was dropped on query cost.
  * The Routes topic is "Routes and trips" (SNOW-1568): it says a file
    with times becomes a trip named by place and date, offers Save to my
    routes and Add to, names observations, keeps its anchor, and the map's
    help mode sends Trips to it; trip notes are saved with Save and
    nothing closes a trip (SNOW-1569); it explains Share line, and Share
    track is gone (SNOW-1733).
  * The bulletin-guide cross-link is present in the page content.
  * The footer and top nav (both rendered on the homepage) independently
    link to /help/.

No factories or database fixtures are required — the page's own content is
entirely static. It is not query-free: since the admin-managed site
banners landed, every page extending ``public/base.html`` looks them up
(``apps.public.banners``, counted in ``docs/query-counts.md``).
"""

from __future__ import annotations

import html as html_module
import re
from html.parser import HTMLParser
from typing import Any

import pytest
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from waffle.testutils import override_flag

from tests.factories import UserFactory

# `client` is pytest-django's built-in fixture (an anonymous ``Client()``);
# no local override needed.

ALWAYS_ON_TESTIDS = [
    "help-topic-overview",
    "help-topic-bulletins",
    "help-topic-problems",
    "help-topic-map",
    "help-topic-timeline",
    "help-topic-layers",
    "help-topic-map-key",
    "help-topic-favourites",
    "help-topic-observations",
    "help-topic-routes",
    "help-topic-munter",
    "help-topic-downloads",
    "help-topic-accounts",
    "help-topic-claude",
    "help-topic-install",
]

# Every layers-menu row, each documented by its own paragraph in
# ``_topic_layers.html``. Asserted individually rather than as "the layers
# panel is non-empty": a row added to #basemap-menu with no paragraph here
# is exactly the drift this list is for.
#
# SNOW-904 made this list longer, because the menu did. Four overlays that
# lived behind a "Display on the map" switch in their own panel — downloads,
# favourites, field observations and routes — are rows here now, so the
# paragraph that used to send a reader off to those panels is replaced by
# paragraphs describing the rows.
LAYERS_GROUP_TESTIDS = [
    "help-layers-resorts",
    "help-layers-ugc",
    "help-layers-bulletins",
    "help-layers-weather",
    "help-layers-observations",
    # SNOW-1742: the Your recordings row.
    "help-layers-your-season",
    "help-layers-boundaries",
    "help-layers-basemaps",
    "help-layers-slope",
    "help-layers-downloads",
]

ALWAYS_ON_MAP_SENTENCE_TESTIDS = [
    # SNOW-1077: the zoom control and the two layers it marks.
    "help-map-zoom",
    "help-map-favourites",
    "help-map-community",
    "help-map-report",
]

# Where the Routes topic sends a reader to look at a .gpx before uploading
# it: the GPX Explorer, on its own host as production serves it (Hugo,
# 2026-11-26), the one route tool the help names. It draws a file and keeps nothing,
# so the copy names Edit route for a trim and never claims it edits.
EXPLORER_HOST = "gpx.snowdesk.example"
ROUTE_EXPLORER_URL = f"https://{EXPLORER_HOST}/"


_DETAILS = re.compile(r"<details\b[^>]*>", re.S)
_TAG = re.compile(r"<[^>]+>")


def _checked_platform(content: str) -> str:
    """Return the value of the checked install-platform radio on the page."""
    match = re.search(
        r'name="install-platform"\s+value="(\w+)"\s+class="[^"]*"\s+checked', content
    )
    assert match, "no install-platform radio is checked"
    return match.group(1)


def _text(html: str) -> str:
    """Collapse a fragment to its words: tags dropped, whitespace single."""
    return " ".join(_TAG.sub(" ", html).split())


_ATTR = re.compile(r'([a-z-]+)="([^"]*)"')


def _panel_attrs(content: str) -> list[dict[str, str]]:
    """Return the attributes of every help topic's ``<details>``, in order."""
    panels = [dict(_ATTR.findall(tag)) for tag in _DETAILS.findall(content)]
    return [p for p in panels if p.get("data-testid", "").startswith("help-topic-")]


def _details_id_of(content: str, testid: str) -> str | None:
    """Return the ``id`` on the help topic ``<details>`` with this testid."""
    for attrs in _panel_attrs(content):
        if attrs.get("data-testid") == testid:
            return attrs.get("id")
    return None


@pytest.mark.django_db
class TestHelpTopicAnchorsAndFilter:
    """SNOW-743: every topic is a link target and the page carries a filter."""

    @pytest.mark.parametrize("gated_on", [False, True])
    def test_every_topic_carries_its_testid_as_its_id(
        self, client: Client, gated_on: bool
    ) -> None:
        """Both gated states: the id equals the testid, and none repeats.

        SNOW-1377 took the problem-terrain topic's flag off, so it is in
        both counts. The map key topic (3 Nov 2026) is in both as well, and
        so is "Use Snowdesk in Claude" (17 Nov 2026), and "Munter pace"
        (SNOW-1649).
        """
        with (
            override_flag("sync_log", active=gated_on),
            override_flag("what3words", active=gated_on),
        ):
            content = client.get(reverse("public:help")).content.decode()
        panels = _panel_attrs(content)
        assert len(panels) == (22 if gated_on else 20)
        for attrs in panels:
            assert attrs.get("id") == attrs["data-testid"], attrs
        ids = re.findall(r'\bid="(help-topic-[a-z0-9-]+)"', content)
        assert len(ids) == len(set(ids))

    def test_the_filter_box_is_labelled_and_hidden_until_the_script_runs(
        self, client: Client
    ) -> None:
        """With JavaScript off there is no box; with it, the label names it."""
        content = client.get(reverse("public:help")).content.decode()
        assert re.search(r"<div[^>]*data-help-filter[^>]*\bhidden", content)
        assert re.search(r'<label\s+for="help-filter-input"', content)
        assert 'id="help-filter-input"' in content

    def test_the_strings_template_and_script_are_on_the_page(
        self, client: Client
    ) -> None:
        """The JS reads its copy from the page and is loaded by it."""
        content = client.get(reverse("public:help")).content.decode()
        assert 'id="help-filter-strings-template"' in content
        for key in ("no-match", "one-match", "some-match"):
            assert f'data-string="{key}"' in content
        assert "js/help_filter.js" in content

    def test_the_four_section_headings_carry_the_hook(self, client: Client) -> None:
        """The filter hides a heading by this hook when its topics all go."""
        content = client.get(reverse("public:help")).content.decode()
        assert content.count('data-hook="help-section"') == 4


@pytest.mark.django_db
class TestHelpPage:
    """The /help page satisfies the SNOW-456 acceptance criteria."""

    def test_returns_200_for_anonymous_user(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert response.status_code == 200

    def test_url_reverses_correctly(self) -> None:
        assert reverse("public:help") == "/help/"

    def test_has_heading(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-heading"' in response.content

    @pytest.mark.parametrize("testid", ALWAYS_ON_TESTIDS)
    def test_always_on_sections_present(self, client: Client, testid: str) -> None:
        response = client.get(reverse("public:help"))
        assert f'data-testid="{testid}"'.encode() in response.content

    @pytest.mark.parametrize("testid", ALWAYS_ON_MAP_SENTENCE_TESTIDS)
    def test_always_on_map_sentences_present(self, client: Client, testid: str) -> None:
        response = client.get(reverse("public:help"))
        assert f'data-testid="{testid}"'.encode() in response.content

    @override_settings(
        SITE_BASE_URL="https://snowdesk.example", EXPLORER_HOST=EXPLORER_HOST
    )
    def test_routes_panel_names_edit_route_and_the_explorer(
        self, client: Client
    ) -> None:
        """The Routes topic says where a route is trimmed and a file looked at.

        Edit route trims a route's ends; the GPX Explorer only draws a
        file, so the paragraph links it for a look and claims no editing.
        """
        body = client.get(reverse("public:help")).content.decode()
        paragraph = body[body.index('data-testid="help-routes-editing"') :]
        paragraph = paragraph[: paragraph.index("</p>")]
        assert "Edit route" in paragraph
        link = re.search(r"<a [^>]*>GPX Explorer ↗</a>", paragraph)
        assert link is not None
        assert f'href="{ROUTE_EXPLORER_URL}"' in link.group()
        assert 'target="_blank"' in link.group()
        assert 'rel="noopener"' in link.group()
        assert "gpx.studio" not in body
        # The 29 November 2026 page audit (N22): the file, not the route.
        assert "never keeps your file" in paragraph
        assert "keeps nothing" not in paragraph

    @override_settings(EXPLORER_HOST="", EXPLORER_AT_PATH=False)
    def test_no_explorer_paragraph_where_it_is_not_served(self, client: Client) -> None:
        """With no explorer to point at, the paragraph is left out."""
        body = client.get(reverse("public:help")).content.decode()
        assert 'data-testid="help-routes-editing"' not in body

    @override_settings(
        SITE_BASE_URL="https://snowdesk.example", EXPLORER_HOST=EXPLORER_HOST
    )
    def test_routes_topic_explains_share_line(self, client: Client) -> None:
        """SNOW-1733: Share line, its one link, and Stop sharing; no Share track."""
        body = client.get(reverse("public:help")).content.decode()
        assert 'data-testid="help-routes-share-track"' not in body
        assert "Share track" not in body
        sharing = body[body.index('data-testid="help-routes-sharing"') :]
        sharing = html_module.unescape(_text(sharing[: sharing.index("</p>")]))
        assert "Share line" in sharing
        assert "it never changes" in sharing
        assert "Anyone on a trip can share its line" in sharing
        # SNOW-1743: a recording is not shared; a saved line is.
        assert "A recording has no Share line" in sharing
        assert "Save as line" in sharing
        copy = body[body.index('data-testid="help-routes-sharing-copy"') :]
        copy = html_module.unescape(_text(copy[: copy.index("</p>")]))
        assert "Stop sharing" in copy
        assert "few weeks" not in copy
        assert "link to a recording sent before keeps working" in copy
        assert "cannot be turned back on" in copy
        notes = body.split('data-testid="help-routes-trip-notes"', 1)[1]
        notes = " ".join(notes.split("</p>", 1)[0].split())
        assert "Share line (not on a recorded day)" in notes

    def test_routes_topic_explains_a_recording_and_a_line(self, client: Client) -> None:
        """SNOW-1743: the section, and Edit recording's live picture."""
        body = client.get(reverse("public:help")).content.decode()
        assert "A recording and a line" in body
        section = body.split('data-testid="help-routes-recording-and-line"', 1)[1]
        section = html_module.unescape(_text(section.split("</p>", 1)[0]))
        assert "Save as line" in section
        assert "A recording has no Share line" in section
        assert "Descent 6 · Verbier · Wed 18 Feb" in section
        start = body.index('data-testid="help-routes-save-line-illustration"')
        wrapper = body[body.rfind("<div", 0, start) : start]
        assert "inert" in wrapper
        assert 'aria-hidden="true"' in wrapper
        picture = body[start:]
        picture = picture.split('data-testid="help-routes-observations"', 1)[0]
        assert 'data-action="recording-edit-save-line"' in picture
        assert "Save as line" in picture
        assert "Descent 6" in picture
        assert "1 selected" in picture
        # Inert and script-free: none of the ids the map's panel is read by.
        assert 'id="recording-edit-row-template"' not in body
        assert 'id="recording-edit-strings-template"' not in body

    def test_routes_topic_is_routes_and_trips(self, client: Client) -> None:
        """One topic tells a route and a trip apart (SNOW-1568).

        The upload decides between a route and a trip for the reader, so
        the topic says which file becomes which, and keeps its anchor so
        the links into it still land.
        """
        body = client.get(reverse("public:help")).content.decode()
        assert "Routes and trips" in body
        assert "Routes, plans and tours" not in body
        assert 'id="help-topic-routes"' in body
        assert 'data-testid="help-routes-kinds"' in body
        trips = body.split('data-testid="help-routes-tours"', 1)[1].split("</p>", 1)[0]
        trips = " ".join(trips.split())
        assert "A trip is a day" in trips
        assert "Coming up and then Earlier" in trips
        assert "makes a trip on that day" in trips
        assert "file with no times becomes a route" in trips
        assert "Add to" in trips
        assert "tour" not in trips.lower()
        # SNOW-1738: Save to my routes is retired, and help no longer says it.
        assert 'data-testid="help-routes-save"' not in body
        assert "Save to my routes" not in body
        assert 'data-testid="help-routes-observations"' in body

    def test_placing_a_report_or_pin_is_two_steps(self, client: Client) -> None:
        """Place pin, then move the map; never the device's position."""
        body = client.get(reverse("public:help")).content.decode()
        location = body.split('data-testid="help-observations-location"', 1)[1]
        location = location.split("</p>", 1)[0]
        assert "Place pin" in location
        assert "Add observation" in location
        assert "never used" in location
        assert "GPS" not in location
        assert "tap Place pin to drop it" in body
        assert "then tap Save pin to name it" in body

    def test_routes_topic_offers_every_trip_action(self, client: Client) -> None:
        """Every trip action on any day, from the trip's panel (2026-11-26)."""
        body = client.get(reverse("public:help")).content.decode()
        notes = body.split('data-testid="help-routes-trip-notes"', 1)[1].split(
            "</p>", 1
        )[0]
        notes = " ".join(notes.split())
        assert "Add observation" in notes
        assert "anyone on the trip can add one" in notes
        assert "Upload GPX" in notes
        assert "organiser" in notes
        assert "Open the trip" in notes
        assert "day onward" not in body

    def test_routes_topic_explains_edit_recording(self, client: Client) -> None:
        """SNOW-1741: the panel's four buttons, Save, and the two ways back."""
        body = client.get(reverse("public:help")).content.decode()
        edit = body.split('data-testid="help-routes-edit-recording"', 1)[1].split(
            "</p>", 1
        )[0]
        edit = " ".join(edit.split())
        assert "Edit recording" in edit
        for word in ("Lift", "Run", "Combine", "Hide", "Show", "Save"):
            assert word in edit
        assert "Undo" in edit
        assert "Restore original" in edit
        assert "Choose runs" not in body

    def test_routes_topic_says_trip_notes_are_saved_not_submitted(
        self, client: Client
    ) -> None:
        """SNOW-1569: Save, like any other change; nothing closes a trip."""
        body = client.get(reverse("public:help")).content.decode()
        notes = body.split('data-testid="help-routes-trip-notes"', 1)[1].split(
            "</p>", 1
        )[0]
        notes = " ".join(notes.split())
        assert "Trip notes are saved with Save" in notes
        assert "nothing closes a trip" in notes
        assert "Submit" not in notes

    def test_help_names_every_line_kind(self, client: Client) -> None:
        """SNOW-1731: every line on one map, and the three headings."""
        body = client.get(reverse("public:help")).content.decode()
        lines = body.split('data-testid="help-map-key-lines"', 1)[1].split("</p>", 1)[0]
        lines = " ".join(lines.split())
        assert "recorded trip is solid green" in lines
        assert "planned trip is dashed blue" in lines
        assert "thin, dashed" in lines
        panel = body.split('data-testid="help-routes-panel"', 1)[1].split("</p>", 1)[0]
        panel = " ".join(panel.split())
        assert "Planned, Recorded and Other" in panel
        assert "on until you turn it off" in panel
        # SNOW-1743: a recording's menu has no Share line, so Help says so.
        assert (
            "share its line (a recording has none: save a part of it as a line "
            "and share that)" in panel
        )
        routes = body.split('data-testid="help-map-key-routes"', 1)[1].split("</p>", 1)[
            0
        ]
        assert "not worked out yet" not in routes

    def test_the_map_sends_trips_to_the_routes_topic(self, client: Client) -> None:
        """The map's help mode points its Trips row at the one topic."""
        body = client.get(reverse("public:map")).content.decode()
        trips = body.split('data-control="#trips-btn"', 1)[1].split("</li>", 1)[0]
        assert 'data-topic="help-topic-routes"' in trips

    @pytest.mark.parametrize("testid", LAYERS_GROUP_TESTIDS)
    def test_layers_panel_covers_every_menu_group(
        self, client: Client, testid: str
    ) -> None:
        response = client.get(reverse("public:help"))
        assert f'data-testid="{testid}"'.encode() in response.content

    def test_layers_panel_explains_the_sync_dots(self, client: Client) -> None:
        """The dot on each row is the map's offline-availability readout.

        It is the one part of the menu whose meaning cannot be guessed
        from the row it sits on, and a user checking what will still work
        without signal is reading it for a safety answer.
        """
        content = client.get(reverse("public:help")).content
        assert b"help-layers-sync-dots" in content
        assert b"help-layers-disabled-rows" in content
        # SNOW-904: and the rows that carry no dot are named, because a
        # missing dot on one row among seventeen reads as a bug rather than
        # as a refusal to claim something the app cannot check.
        assert b"neither could answer honestly" in content

    def test_layers_panel_explains_the_two_kinds_of_row(self, client: Client) -> None:
        """SNOW-1266: a switch says on or off; a row with an arrow has options.

        The options live one tap down, so the copy has to say they are
        there rather than leave them to be found.
        """
        content = client.get(reverse("public:help")).content
        assert b"help-layers-sections" in content

    def test_install_panel_does_not_promise_always_fresh_data(
        self, client: Client
    ) -> None:
        """The cache CAN serve a danger rating, and the page has to say so.

        This copy claimed the opposite ("Snowdesk never shows you a stale
        danger rating from the cache") for as long as ``static/js/sw.js``
        had been serving the API feeds stale-while-revalidate. It is the
        one error on this page with a safety cost, so the correction is
        pinned rather than left to the next reader's judgement.
        """
        content = client.get(reverse("public:help")).content
        assert b"never shows you a stale danger rating" not in content
        assert b"help-install-staleness" in content

    def test_install_panel_shows_three_pictured_steps_per_platform(
        self, client: Client
    ) -> None:
        """Install is three numbered pictures for each platform, not prose.

        Hugo (13 Dec 2026): the old copy was a paragraph with no pictures.
        Each picture's alt text is its caption, so the step reads the same
        to a screen reader.
        """
        content = client.get(reverse("public:help")).content.decode()
        assert content.count('data-testid="help-install-step"') == 6
        for name in ("ios-1", "ios-2", "ios-3", "android-1", "android-2", "android-3"):
            assert f"img/help/install/{name}" in content
        assert 'alt="Add to Home Screen"' in content
        assert 'alt="Install"' in content

    def test_install_panel_opens_on_iphone_by_default(self, client: Client) -> None:
        """A reader who is not on Android starts on the iPhone & iPad steps."""
        content = client.get(
            reverse("public:help"),
            HTTP_USER_AGENT=(
                "Mozilla/5.0 (iPhone; CPU iPhone OS 26_1 like Mac OS X) "
                "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.1 Safari/604.1"
            ),
        ).content.decode()
        assert _checked_platform(content) == "ios"

    def test_install_panel_opens_on_android_for_an_android_reader(
        self, client: Client
    ) -> None:
        """An Android User-Agent opens the install topic on the Android steps."""
        content = client.get(
            reverse("public:help"),
            HTTP_USER_AGENT=(
                "Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/143.0.0.0 Mobile Safari/537.36"
            ),
        ).content.decode()
        assert _checked_platform(content) == "android"

    def test_munter_topic_explains_the_unit_rates_and_limits(
        self, client: Client
    ) -> None:
        """SNOW-1649: the topic every Munter hint links to."""
        content = client.get(reverse("public:help")).content.decode()
        topic = _text(content[content.index('id="help-topic-munter"') :])
        assert (
            "One unit is a kilometre along the ground, or 100 metres up or down"
            in topic
        )
        assert "5.2 + 13.2 = 18.4 units: 4h36m at 4, and 5h00m at 3.7" in topic
        assert "Stops of ten minutes or more and lift rides do not" in topic
        assert "What it cannot tell you" in topic

    @override_settings(SITE_BASE_URL="https://snowdesk.example/")
    def test_claude_topic_links_to_the_claude_page(self, client: Client) -> None:
        """SNOW-1606: two sentences and a link to /claude/, under its old anchor."""
        content = client.get(reverse("public:help")).content.decode()
        topic = content[content.index('id="help-topic-claude"') :]
        assert re.search(
            r'href="/claude/"\s+data-testid="help-claude-link"\s*>'
            r"https://snowdesk\.example/claude/</a>",
            topic,
        )
        assert 'data-testid="help-claude-url"' not in content

    def test_links_to_bulletin_guide(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert reverse("public:how_to_read_bulletin").encode() in response.content


@pytest.mark.django_db
class TestHelpPageFlagGating:
    """The one gated topic renders only for users who can see the feature.

    SNOW-724 retired the ``weather_layer`` and ``slope_layer`` flags, so
    those two topics are asserted present for an anonymous visitor rather
    than under an override.
    """

    def test_sync_log_panel_absent_by_default(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-sync-log"' not in response.content

    @override_flag("sync_log", active=True)
    def test_sync_log_panel_present_when_flag_active(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-sync-log"' in response.content

    def test_what3words_panel_absent_by_default(self, client: Client) -> None:
        """SNOW-840: no documentation for words a trip page does not show."""
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-what3words"' not in response.content

    @override_flag("what3words", active=True)
    def test_what3words_panel_present_when_flag_active(self, client: Client) -> None:
        """With the flag on, the topic explains what /// means."""
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-what3words"' in response.content
        assert b"help-what3words-fallback" in response.content

    def test_map_modes_panel_absent_by_default(self, client: Client) -> None:
        """SNOW-1394: no documentation for a switch the map does not show."""
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-map-modes"' not in response.content

    def test_map_modes_panel_present_signed_out_with_the_flag(
        self, client: Client
    ) -> None:
        """The toggle reaches signed-out readers since the launch, so its
        topic does too.
        """
        with override_flag("map_modes", active=True):
            response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-map-modes"' in response.content

    def test_map_modes_panel_present_behind_the_flag(self, client: Client) -> None:
        """Signed in with the flag, the topic explains the Conditions switch
        for a first-time reader (SNOW-1586): the map is always the terrain,
        the switch lays the day over it, where it is, what off does, and the
        way back to today.
        """
        client.force_login(UserFactory.create())
        with override_flag("map_modes", active=True):
            content = client.get(reverse("public:help")).content.decode()
        assert _details_id_of(content, "help-topic-map-modes") == "help-topic-map-modes"
        for testid in (
            "help-map-modes-two",
            "help-map-modes-switch",
            "help-map-modes-kept",
            "help-map-modes-today",
        ):
            assert f'data-testid="{testid}"' in content
        assert "The Conditions switch" in content
        assert "Conditions and Terrain" not in content
        topic = content[content.index('data-testid="help-map-modes-two"') :]
        topic = topic[: topic.index("</div>")]
        assert "The map always shows the mountains themselves" in topic
        assert "The Conditions switch lays a day over them" in topic
        assert "heads the Conditions group at the top of the layers" in topic
        # The two-map model and its controls are gone.
        assert "Snowdesk has two maps." not in topic
        assert "tabs" not in topic
        assert "Dated" not in topic
        # 30 Nov 2026: the switch changes the map, not the sheets, so
        # SNOW-1422's Terrain rules are gone from the copy.
        assert "The switch changes only the map" in topic
        assert "A tap on a region does" not in topic
        assert "one Today row" not in topic
        # 5 Nov 2026: the calendar's Today. The Today panel's Show today
        # went on 8 Nov 2026.
        assert "open the calendar and press Today" in topic
        assert "Show today" not in topic

    def test_the_accounts_topic_says_alerts_exist(self, client: Client) -> None:
        """SNOW-1361: alerts are public, so the help page says so.

        It no longer says Snowdesk sends no bulletin alerts, and it links
        the settings page where they are turned on.
        """
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-accounts-alerts"')
        paragraph = content[start : content.index("</p>", start)]

        assert "sends no bulletin alerts" not in content
        assert "when the avalanche bulletin changes" in paragraph
        # The 29 November 2026 page audit (N28): snow alerts too (SNOW-1575).
        assert "20 cm or more of snow is forecast there" in " ".join(paragraph.split())
        assert f'href="{reverse("accounts:settings")}"' in paragraph

    def test_downloads_account_paragraphs_are_always_present(
        self, client: Client
    ) -> None:
        """SNOW-749: the sign-in gate and the cross-device split, ungated.

        The second is the one that matters. A user who sees an area listed
        on a new phone and assumes the map is there too is the failure that
        paragraph exists to prevent — and since the feature ships to
        everyone, so must its explanation. These were briefly behind a
        ``download_sync`` flag; it was dropped before merge on query cost.
        """
        response = client.get(reverse("public:help"))

        assert b'data-testid="help-downloads-signin"' in response.content
        assert b'data-testid="help-downloads-cross-device"' in response.content

    def test_restoring_onto_a_new_device_is_explained(self, client: Client) -> None:
        """SNOW-1140: the new-device notice and "Download all" are described."""
        response = client.get(reverse("public:help"))
        content = response.content.decode()

        assert 'data-testid="help-downloads-restore-all"' in content
        assert "Download all" in content

    def test_the_superseded_device_local_claim_is_gone(self, client: Client) -> None:
        """The old paragraph is deleted, not merely joined by the new ones.

        "They do not follow your account to your phone" is now false, and a
        help page that says both things leaves a reader to pick. Asserted
        separately from the presence check above because the two failures
        are different: one is a missing explanation, this one is a wrong
        one.
        """
        response = client.get(reverse("public:help"))

        assert b"They do not follow your account to your phone" not in response.content

    def test_the_bin_is_described_as_this_device_only(self, client: Client) -> None:
        """SNOW-1135: Remove means this device; Forget clears the account.

        The paragraph used to say the bin took an area off the account and
        so off the user's other devices. That is no longer what it does, and
        the help page is where a user checks before pressing it.
        """
        response = client.get(reverse("public:help"))
        content = response.content.decode()

        assert "removes that download from this device" in content
        assert '"Not on this device"' in content
        assert "use Forget on that row" in content
        assert "so it goes from your other devices too" not in content

    def test_the_downloads_copy_matches_the_sheet(self, client: Client) -> None:
        """SNOW-1137: three ways to store an area, and a download holds bulletins.

        Since SNOW-924 a download stores the bulletins and weather inside
        its boundary, so "stores the map, not the avalanche bulletins" is
        wrong; the drop zone made "two ways" wrong; and the sheet groups by
        presence, not under a heading per basemap.
        """
        content = client.get(reverse("public:help")).content.decode()

        assert "There are three ways to store an area" in content
        assert "drop a zone" in content
        assert "two ways to store an area" not in content
        assert "not the avalanche bulletins" not in content
        assert "a heading per base map" not in content
        assert "A download stores the avalanche bulletins and the weather" in content

    def test_slope_panel_present_for_anonymous(self, client: Client) -> None:
        response = client.get(reverse("public:help"))
        assert b'data-testid="help-topic-slope"' in response.content

    def test_slope_panel_is_an_anchor_target(self, client: Client) -> None:
        """SNOW-691: the map legend links here, so the id has to exist.

        The legend carries the five class swatches and nothing else; the
        heading is a link to ``#help-topic-slope`` and that fragment is the
        only route from the map to the layer's caveats. A panel that
        rendered without the id would leave the link landing at the top of
        the page with the warnings still collapsed somewhere below.
        """
        response = client.get(reverse("public:help"))
        assert b'id="help-topic-slope"' in response.content

    def test_slope_panel_anchor_is_on_its_own_details(self, client: Client) -> None:
        """SNOW-743: the id sits on the <details>, not on a wrapper div.

        The wrapper swallowed the panel's ``last:mb-0`` margin (SNOW-691) and
        had to repeat it; with the id on the panel itself there is nothing to
        repeat, and every topic is the same bare sibling the filter walks.
        """
        content = client.get(reverse("public:help")).content.decode()
        assert '<div id="help-topic-slope"' not in content
        assert _details_id_of(content, "help-topic-slope") == "help-topic-slope"

    def test_slope_panel_states_the_layer_is_not_a_verdict(
        self, client: Client
    ) -> None:
        """SNOW-691, SNOW-1073: the shortcomings are the point of this panel.

        Asserted individually rather than as "the panel is non-empty",
        because each is a distinct thing a reader could otherwise get wrong:
        the measuring window hides small features, nothing is drawn below
        zoom 11, coverage stops at the Swiss border with unshaded ground on
        both sides of the edge, and the layer is an input rather than
        permission to ski a slope. SNOW-1073 dropped the stitched-models
        accuracy note with swisstopo's combined raster: swissALTI3D is one
        model.
        """
        content = client.get(reverse("public:help")).content
        for testid in (
            b"help-slope-resolution",
            b"help-slope-zoom",
            b"help-slope-coverage",
            b"help-slope-not-a-decision",
        ):
            assert testid in content, testid
        assert b"help-slope-accuracy" not in content
        # SNOW-1459: the class tiles reach the Alps, and the topic says
        # where they come from outside Switzerland in one sentence.
        assert b"It covers the Alps" in content
        assert b"national surveys of varying detail" in content
        assert b"It stops at the Swiss border." not in content
        assert b"drawn from zoom level 11" in content

    def test_slope_panel_says_how_to_turn_it_on_and_where_it_comes_from(
        self, client: Client
    ) -> None:
        """SNOW-1073: the layer is a mode of the terrain filter, from swissALTI3D.

        There is no "Display slope angles" row any more, so the panel names
        the way in; and the colours are now ours, computed from swisstopo's
        elevation model, so it says so and credits the model — not the
        "Slope classes over 30°" raster the map no longer shows.
        """
        content = client.get(reverse("public:help")).content.decode()
        assert 'data-testid="help-slope-how-to"' in content
        assert "By slope" in content
        assert "Colour by slope" not in content
        assert 'data-testid="help-slope-source"' in content
        assert "swissALTI3D" in content
        assert "resampled to a 5 metre grid" in content
        assert "Slope classes over 30" not in content
        assert "Display slope angles" not in content

    def test_slope_panel_explains_how_a_route_is_read(self, client: Client) -> None:
        """SNOW-1065: the coloured line and the point card.

        Rail two, and with it the band strip, the bank wedges and the
        passage bars, is gone, so the panel sends the reader to the map
        line's colours and the point card's two lines — with the avalanche
        services' words for the ground. SNOW-1095 removed the route detail
        sheet that listed no-fall passages, so SNOW-1073 took the two
        paragraphs describing it out with the rest of the rewrite.
        """
        content = client.get(reverse("public:help")).content
        for testid in (
            b"help-slope-route-colouring",
            b"help-slope-readout",
        ):
            assert testid in content, testid
        for gone in (b"help-slope-passages", b"help-slope-passages-smoothed"):
            assert gone not in content, gone
        for gone in (b"help-slope-bank-ribbon", b"help-slope-bank-averaged"):
            assert gone not in content
        assert b"second rail" not in content
        # The ground's classes are the avalanche services', with their
        # thresholds said out loud.
        assert b"very steep from 35 and extremely steep from 40" in content
        assert b"Ground under 5 degrees reads" in content

    def test_slope_panel_describes_no_mark_the_map_no_longer_draws(
        self, client: Client
    ) -> None:
        """SNOW-1019 took the crux rings, fall-line arrows and split line off.

        Copy describing a mark the map does not draw sends the reader
        looking for it — and the map legend links here.
        """
        content = client.get(reverse("public:help")).content
        for testid in (
            b"help-slope-cruxes",
            b"help-slope-cruxes-not-exhaustive",
            b"help-slope-fall-line",
            b"help-slope-profile-colouring",
        ):
            assert b'data-testid="' + testid + b'"' not in content, testid
        assert b"the line splits" not in content
        assert b"Small arrows along a saved route" not in content

    def test_slope_panel_says_nothing_about_cruxes(self, client: Client) -> None:
        """SNOW-1066 removed route-level cruxes; no copy may describe them."""
        content = client.get(reverse("public:help")).content.decode().lower()
        assert "crux" not in content
        assert "key passage" not in content

    def test_slope_panel_explains_a_flat_traverse_drawn_steep(
        self, client: Client
    ) -> None:
        """SNOW-960: the mirror of the zigzag case, and the one that looks broken.

        A path cut across a face is level underfoot while the ground it
        crosses is not, and a 10 m analysis window cannot see a track a few
        metres wide. So a dead-flat stretch of a profile can carry 40 and 50
        degree colours, which reads as a defect until it is explained. The
        panel explains it beside the rule it follows from.
        """
        content = client.get(reverse("public:help")).content
        assert b"help-slope-flat-on-steep" in content


@pytest.mark.django_db
class TestHelpPageDiscoverability:
    """The homepage links to /help/ from the footer; the top nav does not.

    SNOW-445 removed the header Help link to declutter the nav bar — the
    footer link is now the sole entry point. The footer link is asserted
    positively and the nav's absence negatively, each as its own regression
    test so a reintroduced nav link or a dropped footer link is caught.
    """

    def test_footer_links_to_help(self, client: Client) -> None:
        response = client.get(reverse("public:map"))
        content = response.content
        footer_start = content.index(b'data-testid="site-footer"')
        assert reverse("public:help").encode() in content[footer_start:]

    def test_nav_does_not_link_to_help(self, client: Client) -> None:
        response = client.get(reverse("public:map"))
        content = response.content
        nav_start = content.index(b"<nav")
        nav_end = content.index(b"</nav>", nav_start)
        assert reverse("public:help").encode() not in content[nav_start:nav_end]


@pytest.mark.django_db
class TestHelpCoversTheMapControls:
    """Every roundel in the map's control column is documented twice over.

    A map control is discoverable through the coachmark tour on the map
    (``#map-help-steps``) and explained on this page; the routes roundel
    shipped in SNOW-686/687 with neither, and stayed that way through two
    more tickets that touched the stack. These two tests fail the moment a
    sixth control is added to the column without both.
    """

    #: Control-column button ids, paired with the /help/ topic that
    #: explains what opening it does.
    CONTROL_TO_TOPIC = {
        "basemap-toggle": "help-topic-layers",
        "map-custom-download-control": "help-topic-downloads",
        "favourite-add-btn": "help-topic-favourites",
        "report-btn": "help-topic-observations",
        "route-add-btn": "help-topic-routes",
    }

    @pytest.mark.parametrize("control,topic", CONTROL_TO_TOPIC.items())
    def test_each_control_has_a_help_topic(
        self, client: Client, control: str, topic: str
    ) -> None:
        home = client.get(reverse("public:map")).content
        assert f'id="{control}"'.encode() in home, control

        help_page = client.get(reverse("public:help")).content
        assert f'data-testid="{topic}"'.encode() in help_page, topic

    @pytest.mark.parametrize("control", CONTROL_TO_TOPIC)
    def test_each_control_has_a_coachmark_step(
        self, client: Client, control: str
    ) -> None:
        """The tour rings the control, or names it in a step that does.

        SNOW-1118 folded the four "yours" roundels into one step that rings
        their capsule and lists them a row each; a row says which roundel it
        describes with ``data-help-names``.
        """
        home = client.get(reverse("public:map")).content
        targets = re.findall(rb'data-help-target="([^"]*)"', home)
        targeted = any(
            f"#{control}".encode()
            in [t.strip() for t in target.replace(b"|", b",").split(b",")]
            for target in targets
        )
        named = f'data-help-names="#{control}"'.encode() in home
        assert targeted or named, control


class _TourPage(HTMLParser):
    """Collect the tour's steps and every id the map page renders.

    Each step is the ``<li>`` under ``#map-help-steps`` with its target,
    chapter, action, title, body text and the ``data-help-names`` of its
    rows. Each id is kept with the ids of its ancestors, so a test can tell
    an element CSS never draws (one inside ``#season-ribbon``) from one it
    does.
    """

    def __init__(self) -> None:
        """Start with an empty stack and nothing found."""
        super().__init__()
        self.stack: list[tuple[str, str]] = []
        self.ancestors: dict[str, set[str]] = {}
        self.attrs: list[dict[str, str]] = []
        self.chapters: list[str] = []
        self.steps: list[dict[str, Any]] = []
        self._in_body = False

    def _inside(self, element_id: str) -> bool:
        """Whether the current tag is inside the element with this id."""
        return element_id in {i for _, i in self.stack}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record ids, chapters, steps and the rows of a step."""
        attr = {k: v or "" for k, v in attrs}
        self.attrs.append(attr)
        if attr.get("id"):
            self.ancestors[attr["id"]] = {i for _, i in self.stack if i}
        parent = self.stack[-1][1] if self.stack else ""
        if tag == "li" and parent == "map-help-chapters":
            self.chapters.append(attr.get("data-chapter", ""))
        if tag == "li" and parent == "map-help-steps":
            self.steps.append(
                {
                    "target": attr.get("data-help-target", ""),
                    "chapter": attr.get("data-help-chapter", ""),
                    "action": attr.get("data-help-action", ""),
                    "title": attr.get("data-help-title", ""),
                    "body": "",
                    "names": [],
                    "icons": 0,
                    "extra": "",
                }
            )
        if self.steps and self._inside("map-help-steps"):
            self._record_row(tag, attr)
        if "data-help-body" in attr:
            self._in_body = True
        if tag not in _VOID:
            self.stack.append((tag, attr.get("id", "")))

    def _record_row(self, tag: str, attr: dict[str, str]) -> None:
        """Keep the roundel a step's row names, and count the rows' icons."""
        if "data-help-names" in attr:
            self.steps[-1]["names"].append(attr["data-help-names"])
        if tag == "svg" and any(t == "li" for t, _ in self.stack[-2:]):
            self.steps[-1]["icons"] += 1

    def handle_endtag(self, tag: str) -> None:
        """Pop back to the tag being closed."""
        if tag in _VOID:
            return
        while self.stack:
            popped = self.stack.pop()[0]
            if popped == "p":
                self._in_body = False
            if popped == tag:
                break

    def handle_data(self, data: str) -> None:
        """Keep a step's body text, and the text of its rows."""
        if not self.steps or not self._inside("map-help-steps"):
            return
        if self._in_body:
            self.steps[-1]["body"] += data
        else:
            self.steps[-1]["extra"] += data


_VOID = frozenset({"br", "img", "input", "link", "meta", "hr", "source", "wbr"})


def _tour(client: Client) -> _TourPage:
    """Render /map/ with the 3D switch drawn and parse its tour.

    ``map_3d`` is a kill switch on for everyone; the test database holds no
    flag, so it is switched on here as production has it.

    Args:
        client: The client to render with.

    Returns:
        The parsed page.

    """
    with override_flag("map_3d", active=True):
        content = client.get(reverse("public:map")).content.decode()
    page = _TourPage()
    page.feed(content)
    for step in page.steps:
        step["body"] = " ".join(step["body"].split())
        step["extra"] = " ".join(step["extra"].split())
    return page


def _alternatives(target: str) -> list[str]:
    """Every selector a step's target names, its ``,`` and ``|`` parts alike."""
    return [s.strip() for s in re.split(r"[,|]", target) if s.strip()]


@pytest.mark.django_db
class TestTheMapTour:
    """SNOW-1525: steps in four chapters, each pointing at something drawn."""

    def test_eleven_steps_in_the_order_the_screen_reads(self, client: Client) -> None:
        """18 Nov 2026: one pass over the screen, "Find your way" split.

        SNOW-1597: eleven, full map's header roundel closing "move".
        """
        page = _tour(client)
        assert page.chapters == ["read", "find", "move", "help"]
        assert [(s["chapter"], s["title"]) for s in page.steps] == [
            ("read", "Colour is the day’s danger"),
            ("read", "Tap a region"),
            ("read", "Choose the day"),
            ("find", "Search"),
            ("find", "Saved"),
            ("move", "Zoom and north"),
            ("move", "Locate me"),
            ("move", "Layers"),
            ("move", "3D"),
            ("move", "Full map"),
            ("help", "Help is always here"),
        ]

    def test_saved_sits_in_the_find_chapter(self, client: Client) -> None:
        content = client.get(reverse("public:map")).content.decode()
        assert '<li data-chapter="find">Find</li>' in content
        assert 'data-chapter="saved"' not in content
        assert 'data-chapter="yours"' not in content

    def test_the_saved_step_names_all_five_kinds_with_an_icon_each(
        self, client: Client
    ) -> None:
        saved = _tour(client).steps[4]
        assert saved["action"] == "show-saved"
        assert saved["names"] == [
            "#favourite-add-btn",
            "#route-add-btn",
            "#trips-btn",
            "#report-btn",
            "#map-custom-download-control",
        ]
        for kind in ("Places", "Routes", "Trips", "Observations", "Downloads"):
            assert kind in saved["extra"], kind
        assert saved["icons"] == 5
        assert "roundel" not in saved["body"] + saved["extra"]

    def test_saved_and_help_each_fall_through_to_their_tab(
        self, client: Client
    ) -> None:
        page = _tour(client)
        saved, help_step = page.steps[4], page.steps[10]
        assert saved["target"].split(" | ") == [
            "#map-saved-row",
            "#map-saved-star",
            "[data-app-tab='saved']",
        ]
        assert help_step["target"].split(" | ") == [
            "#map-help-toggle",
            "[data-app-tab='help']",
        ]
        tabs = {a.get("data-app-tab") for a in page.attrs if "data-app-tab" in a}
        assert {"saved", "help"} <= tabs

    def test_the_help_step_names_no_control_the_app_hides(self, client: Client) -> None:
        body = _tour(client).steps[10]["body"]
        assert body
        assert "?" not in body
        assert "Tap ?" not in body

    def test_the_region_step_says_where_save_download_and_share_are(
        self, client: Client
    ) -> None:
        body = _tour(client).steps[1]["body"]
        assert "Open it further" not in body
        for verb in ("Save", "Download", "Share", "“…”"):
            assert verb in body, verb

    def test_the_3d_step_says_why_it_may_be_greyed_out(self, client: Client) -> None:
        body = _tour(client).steps[8]["body"]
        assert "relief" in body
        assert "greyed out" in body

    def test_no_step_targets_an_element_that_is_never_drawn(
        self, client: Client
    ) -> None:
        """Every id a step names renders, and none sits in the season ribbon.

        The ribbon is ``display: none`` at every width (map.css), so a
        control inside it is never on screen.
        """
        page = _tour(client)
        for step in page.steps:
            for selector in _alternatives(step["target"]):
                if selector.startswith("#"):
                    element_id = selector[1:]
                    assert element_id in page.ancestors, selector
                    assert "season-ribbon" not in page.ancestors[element_id], selector
                else:
                    match = re.fullmatch(r"\[([\w-]+)='([\w-]+)'\]", selector)
                    assert match, selector
                    name, value = match.groups()
                    assert any(a.get(name) == value for a in page.attrs), selector


@pytest.mark.django_db
class TestHelpIllustrations:
    """Six topics render the real component they describe (SNOW-744).

    The illustrations are live mocks rather than screenshots — see
    docs/decisions/help-illustrations-are-live-mocks.md — so what these
    tests protect is the wiring and the two properties a decoration made
    of real components has to hold: it must not be reachable, and it must
    not answer to the ids the real components answer to.
    """

    #: Topics that carry an illustration, and a marker proving the right
    #: component rendered inside it rather than merely a wrapper.
    ILLUSTRATED = {
        "help-topic-bulletins": b'data-testid="day-windows-panel"',
        "help-topic-problems": b"Wind slab",
        # Each panel illustration is marked by its own add-CTA label, which
        # is the one string that differs between the four. (SNOW-904 moved
        # these off the switch ids; the switch is back, but the labels are
        # still the clearer marker.)
        "help-topic-favourites": b"Add a place",
        "help-topic-observations": b"Add observation",
        "help-topic-routes": b"Add a route",
        "help-topic-downloads": b"Download an area",
    }

    @pytest.mark.parametrize("testid,marker", ILLUSTRATED.items())
    def test_illustrated_topics_render_their_component(
        self, client: Client, testid: str, marker: bytes
    ) -> None:
        content = client.get(reverse("public:help")).content
        assert f'data-testid="{testid}-illustration"'.encode() in content
        assert marker in content

    def test_unillustrated_topics_render_no_wrapper(self, client: Client) -> None:
        """A topic without an illustration is untouched by the new slot.

        The season timeline is the deliberate example: its demo partial
        exists, but the styles that make it legible live in
        static/css/map.css, which /help/ does not load.
        """
        content = client.get(reverse("public:help")).content
        for testid in ("help-topic-timeline", "help-topic-layers", "help-topic-map"):
            assert f'data-testid="{testid}-illustration"'.encode() not in content

    def test_every_illustration_is_inert(self, client: Client) -> None:
        """Illustrations hold real, focusable, dead controls.

        aria-hidden alone would leave a switch and a close button in the
        tab order while telling a screen reader they are not there.
        """
        content = client.get(reverse("public:help")).content.decode()
        for testid in self.ILLUSTRATED:
            start = content.index(f'data-testid="{testid}-illustration"')
            # The attributes sit on the same element, just before the testid.
            opening = content.rfind("<div", 0, start)
            wrapper = content[opening:start]
            assert "inert" in wrapper, testid
            assert 'aria-hidden="true"' in wrapper, testid

    def test_illustrations_never_answer_to_the_real_switch_ids(
        self, client: Client
    ) -> None:
        """Each panel illustration's switch carries a namespaced id.

        static/js/map_panel_overlay_switch.js finds each panel's "Show on
        the map" switch by id, so a decoration must never answer to one of
        those ids — on /help/ the module is not loaded, but the guarantee
        is cheap and the ids are the contract.
        """
        content = client.get(reverse("public:help")).content
        for real_id in (
            b"map-favourites-overlay-toggle",
            b"map-community-reports-overlay-toggle",
            b"map-routes-overlay-toggle",
            b"map-downloads-overlay-toggle",
        ):
            assert real_id not in content, real_id
        for illustration_id in (
            b"help-illustration-toggle-favourites",
            b"help-illustration-toggle-observations",
            b"help-illustration-toggle-routes",
            b"help-illustration-toggle-downloads",
        ):
            assert illustration_id in content, illustration_id

    def test_help_page_issues_no_illustration_queries(self, client: Client) -> None:
        """The illustrations are built in memory, and must stay that way.

        The season grid is the one that could regress: the real builder
        reads RegionDayRating, and a future edit that reached for it
        instead of the synthetic cells would put a bulletin query on a
        static page.

        Asserted against the tables the illustrations would have to touch
        rather than as a flat ``django_assert_num_queries(0)``. The page is
        no longer query-free: every page extending ``public/base.html``
        now looks up the admin-managed site banners
        (``apps.public.banners``), which is a deliberate, documented cost
        (``docs/query-counts.md``) and says nothing about whether an
        illustration went to the database. The flat count also could not
        distinguish the two, and would fail on the banner lookup while a
        real illustration regression hid behind it.
        """
        with CaptureQueriesContext(connection) as ctx:
            client.get(reverse("public:help"))

        illustration_queries = [
            q["sql"]
            for q in ctx.captured_queries
            if "regiondayrating" in q["sql"].lower()
            or "bulletins_bulletin" in q["sql"].lower()
            or "regions_microregion" in q["sql"].lower()
        ]
        assert illustration_queries == []


@pytest.mark.django_db
class TestBulletinIllustrationsMatchTheirCopy:
    """The bulletin illustrations and the prose beside them must agree.

    Both of these caught a real mismatch while the illustrations were
    being built: the copy claimed the all-day row is labelled "All day"
    when day_windows.html deliberately tags only earlier/later windows,
    and the problem card carried a scattered aspect set the prose then
    described as contiguous. An illustration that contradicts the
    sentence under it is worse than no illustration.
    """

    def test_day_risk_panel_tags_only_the_later_window(self, client: Client) -> None:
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-topic-bulletins-illustration"')
        end = content.index("</details>", start)
        panel = content[start:end]

        # Two rows, one tag: the all-day baseline is untagged by design.
        assert panel.count('data-testid="day-window-row"') == 2
        assert panel.count('data-testid="day-window-pill"') == 1

    def test_problem_card_aspects_are_contiguous(self, client: Client) -> None:
        """A scattered set is a shape no real bulletin publishes."""
        from apps.public.component_previews import help_illustrations

        compass = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
        aspects = help_illustrations()["card"]["aspects"]
        positions = [compass.index(a) for a in aspects]
        assert positions == list(range(positions[0], positions[0] + len(positions)))

    def test_weather_panel_icon_exists_on_disk(self) -> None:
        """Production's manifest storage raises on a name it never collected."""
        from django.conf import settings
        from django.contrib.staticfiles import finders

        from apps.public.component_previews import help_illustrations
        from apps.weather.icon_sets import icon_set_dir

        filename = help_illustrations()["weather_panel"]["weather_display"][
            "icon_filename"
        ]
        assert finders.find(icon_set_dir(settings.WEATHER_ICON_SET) + filename)


@pytest.mark.django_db
class TestTerrainFilterHelpTopic:
    """SNOW-978: the terrain filter's caveats live on /help/."""

    def test_topic_is_an_anchor_target(self, client: Client) -> None:
        """The map legend and the filter sheet link to this fragment."""
        content = client.get(reverse("public:help")).content.decode()
        assert (
            _details_id_of(content, "help-topic-terrain-filter")
            == "help-topic-terrain-filter"
        )

    def test_topic_states_each_limit(self, client: Client) -> None:
        """Terrain only, no runout, not a verdict, Switzerland only, and
        hatched means no data — each a distinct thing to get wrong.
        """
        content = client.get(reverse("public:help")).content
        for testid in (
            b"help-terrain-filter-modes",
            b"help-terrain-filter-hatched",
            b"help-terrain-filter-terrain-only",
            b"help-terrain-filter-runout",
            b"help-terrain-filter-not-a-verdict",
            b"help-terrain-filter-coverage",
        ):
            assert testid in content, testid

    @pytest.mark.parametrize("phone_tabs", [True, False])
    def test_topic_explains_sync_with_bulletin(
        self, client: Client, phone_tabs: bool
    ) -> None:
        """SNOW-1749: what sync sets, and what hatched and clear then mean,
        for readers who have the panel it is in.
        """
        with override_flag("phone_tabs", active=phone_tabs):
            content = client.get(reverse("public:help")).content.decode()
        marker = 'data-testid="help-terrain-filter-sync"'
        assert (marker in content) is phone_tabs
        if phone_tabs:
            start = content.index(marker)
            paragraph = content[start : content.index("</p>", start)]
            assert "hatched" in paragraph
            assert re.search(r"does\s+not\s+make\s+it\s+safe", paragraph)

    @pytest.mark.parametrize("phone_tabs", [True, False])
    def test_topics_explain_the_apps_tabs(
        self, client: Client, phone_tabs: bool
    ) -> None:
        """SNOW-1753, SNOW-1752: for readers whose bar has the tabs."""
        with override_flag("phone_tabs", active=phone_tabs):
            content = client.get(reverse("public:help")).content.decode()
        assert ('data-testid="help-routes-tab"' in content) is phone_tabs
        assert ('data-testid="help-saved-tab"' in content) is phone_tabs

    @pytest.mark.parametrize("phone_tabs", [True, False])
    def test_a_control_the_bar_moved_has_a_direction_for_the_phone(
        self, client: Client, phone_tabs: bool
    ) -> None:
        """SNOW-1756: every topic says it one way, and none without the flag."""
        with (
            override_flag("map_modes", active=True),
            override_flag("phone_tabs", active=phone_tabs),
        ):
            content = client.get(reverse("public:help")).content.decode()
        found = re.findall(
            r'data-help-on-a-phone\s+data-testid="([\w-]+)"[^>]*>(.*?)</p>',
            content,
            re.DOTALL,
        )
        if not phone_tabs:
            assert "data-help-on-a-phone" not in content
            assert "On a computer, a tablet or in a browser." not in content
            return
        assert {testid for testid, _text in found} == {
            "help-map-phone",
            "help-layers-phone",
            "help-map-modes-phone",
            "help-weather-layer-phone",
            "help-terrain-filter-phone",
            "help-bulletin-terrain-phone",
            "help-slope-phone",
            "help-saved-tab",
            "help-favourites-today-phone",
            "help-routes-tab",
            "help-observations-phone",
            "help-downloads-phone",
            "help-map-key-phone",
        }
        for testid, text in found:
            words = re.sub(r"<[^>]+>", "", text).split("In the app on a phone.")
            assert len(words) == 2, testid
            assert len(words[1].split()) > 5, testid

    def test_the_directions_are_for_every_phone_once_browsers_have_the_bar(
        self, client: Client
    ) -> None:
        """SNOW-1768: "the app" is wrong for a reader whose browser has it."""
        with (
            override_flag("phone_tabs", active=True),
            override_flag("phone_tabs_browser", active=True),
        ):
            content = client.get(reverse("public:help")).content.decode()
        assert re.search(r"<strong\s*>On a phone\.</strong>", content)
        assert re.search(r"<strong\s*>On a computer or a tablet\.</strong>", content)
        assert "In the app on a phone." not in content
        assert "a tablet or in a browser." not in content

    @pytest.mark.parametrize(
        ("app", "browser", "wide", "here", "elsewhere"),
        [
            (False, False, True, "On a computer or a tablet.", "On a phone."),
            (False, True, True, "On a computer or a tablet.", "On a phone."),
            (
                True,
                False,
                True,
                "On a computer, a tablet or in the app on a phone.",
                "In a browser on a phone.",
            ),
            (True, True, False, "On a phone.", "On a computer or a tablet."),
        ],
    )
    def test_a_direction_names_the_screens_with_the_panels(
        self,
        client: Client,
        app: bool,
        browser: bool,
        wide: bool,
        here: str,
        elsewhere: str,
    ) -> None:
        """SNOW-1775: the panels first, then the paragraph for the rest."""
        with (
            override_flag("phone_tabs", active=app),
            override_flag("phone_tabs_browser", active=browser),
            override_flag("desktop_tabs", active=wide),
        ):
            content = client.get(reverse("public:help")).content.decode()
        directions = re.findall(
            r"data-help-on-a-phone[^>]*>\s*<strong\s*>([^<]+)</strong>", content
        )
        assert len(directions) == content.count("data-help-on-a-phone") > 10
        assert set(directions) == {here}
        controls = content[content.index('data-testid="help-map-controls"') :]
        lead = re.search(r"<strong\s*>([^<]+)</strong>", controls)
        assert lead is not None
        assert lead.group(1) == elsewhere

    def test_the_other_way_goes_once_every_screen_has_the_panels(
        self, client: Client
    ) -> None:
        """SNOW-1775: no lead-in, no second paragraph, no Conditions topic."""
        with (
            override_flag("map_modes", active=True),
            override_flag("phone_tabs", active=True),
            override_flag("phone_tabs_browser", active=True),
            override_flag("desktop_tabs", active=True),
        ):
            content = client.get(reverse("public:help")).content.decode()
        assert content.count("data-help-on-a-phone") > 10
        assert not re.search(r"data-help-on-a-phone[^>]*>\s*<strong", content)
        for testid in (
            "help-map-controls",
            "help-favourites-today",
            "help-observations-panel",
            "help-slope-how-to",
            "help-bulletin-terrain-switch",
            "help-topic-map-modes",
        ):
            assert f'data-testid="{testid}"' not in content, testid
        for words in ("On a phone.", "On a computer", "In a browser on a phone."):
            assert words not in content, words

    def test_the_map_and_layers_topics_say_what_the_map_does(
        self, client: Client
    ) -> None:
        """SNOW-1756: terrain draws from zoom 11, and Layers has no count."""
        content = re.sub(
            r"\s+", " ", client.get(reverse("public:help")).content.decode()
        )
        assert re.search(r"layer from level 11, and a route", content)
        assert "count at the top of the menu" not in content

    def test_topic_says_it_covers_the_alps(self, client: Client) -> None:
        """SNOW-1459: the filter reaches the Alps, from surveys of varying detail."""
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-terrain-filter-coverage"')
        paragraph = content[start : content.index("</p>", start)]
        assert "It covers the Alps" in paragraph
        assert "national surveys of varying detail" in paragraph
        assert "Switzerland only" not in paragraph

    def test_layers_topic_describes_the_row(self, client: Client) -> None:
        """Every layers-menu row has its paragraph in the layers topic."""
        content = client.get(reverse("public:help")).content
        assert b'data-testid="help-layers-terrain-filter"' in content


@pytest.mark.django_db
class TestBulletinTerrainHelpTopic:
    """SNOW-979: the problem-terrain layer's caveats live on /help/.

    SNOW-1377: for every reader, as the layer is — each test reads the page
    signed out.
    """

    def test_topic_is_an_anchor_target(self, client: Client) -> None:
        """The region sheet's switch links to this fragment."""
        content = client.get(reverse("public:help")).content.decode()
        assert (
            _details_id_of(content, "help-topic-bulletin-terrain")
            == "help-topic-bulletin-terrain"
        )

    def test_topic_states_each_limit(self, client: Client) -> None:
        """Unpainted is not safe, undecided ground, no runout, not a verdict,
        Switzerland only — each a distinct thing to get wrong.
        """
        content = client.get(reverse("public:help")).content
        for testid in (
            b"help-bulletin-terrain-model",
            b"help-bulletin-terrain-rules",
            b"help-bulletin-terrain-undescribed",
            b"help-bulletin-terrain-undecided",
            b"help-bulletin-terrain-runout",
            b"help-bulletin-terrain-not-a-verdict",
            b"help-bulletin-terrain-coverage",
        ):
            assert testid in content, testid

    def test_topic_explains_the_colours_and_the_model(self, client: Client) -> None:
        """SNOW-1769: two purples and clear, and a start, not a decision."""
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-bulletin-terrain-colours"')
        topic = _text(
            content[start : content.index("help-bulletin-terrain-undecided", start)]
        )
        assert "Dark purple is high risk." in topic
        assert "Light purple is elevated risk." in topic
        assert "Slopes that are not purple may still be dangerous." in topic
        assert "use it to start planning, not to decide" in topic
        assert "does not cover danger levels 4 and 5" in topic

    def test_topic_says_ground_beside_steep_slopes_is_coloured(
        self, client: Client
    ) -> None:
        """SNOW-1728: 30° is no longer a floor, and both choices are named."""
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-bulletin-terrain-what"')
        end = content.index('data-testid="help-bulletin-terrain-choices"')
        topic = _text(content[start:end])
        assert "Ground beside a steep slope is coloured too." in topic
        assert "within 40 metres" in topic
        assert "never coloured" not in topic
        choices = _text(content[end : content.index("</p>", end)])
        assert "at the point" in choices
        assert "under 30 degrees clear" in choices

    def test_topic_shows_the_paint_in_pictures(self, client: Client) -> None:
        """Zoomed out, zoomed in and a danger-colour day, each described."""
        from django.contrib.staticfiles import finders

        content = client.get(reverse("public:help")).content.decode()
        for name in ("zoomed-out", "zoomed-in", "danger-colours"):
            path = f"img/help/problem-terrain/{name}.webp"
            assert finders.find(path), path
            tag = content[content.index(path) :]
            tag = tag[: tag.index(">")]
            assert 'alt="The map ' in tag, name

    def test_topic_says_the_change_comes_with_the_zoom(self, client: Client) -> None:
        """SNOW-1378: the slopes take over by themselves as the map zooms in."""
        content = client.get(reverse("public:help")).content.decode()
        what = content[content.index('data-testid="help-bulletin-terrain-what"') :]
        what = _text(what[: what.index("</p>")])
        assert "Zoom in" in what
        assert "in purple" in what
        # SNOW-1769: over the danger colour, not in place of it.
        assert "The region keeps its danger colour underneath." in what

    def test_topic_names_the_control(self, client: Client) -> None:
        """Names the one switch, on to start with, that goes off with the
        bulletin — no longer the Steep terrain panel.
        """
        content = client.get(reverse("public:help")).content.decode()
        switch = content[content.index('data-testid="help-bulletin-terrain-switch"') :]
        switch = _text(switch[: switch.index("</p>")])
        assert "&ldquo;Highlight problem terrain&rdquo;" in switch
        assert "with the bulletin" in switch
        assert "on to start with" in switch
        assert "Steep terrain panel" not in switch
        assert "Sync with map terrain" not in content

    def test_layers_topic_names_the_row_and_the_precedence(
        self, client: Client
    ) -> None:
        """SNOW-1377: the bulletins paragraph names the row; the Steep
        terrain paragraph says its colours replace the bulletin's slopes.
        """
        content = client.get(reverse("public:help")).content.decode()
        fill = content[content.index('data-testid="help-layers-fill"') :]
        fill = _text(fill[: fill.index("</p>")])
        assert '"Highlight problem terrain"' in fill
        assert "It needs the bulletin" in fill
        assert "in Switzerland" in fill
        steep = content[content.index('data-testid="help-layers-terrain-filter"') :]
        steep = _text(steep[: steep.index("</p>")])
        assert "its colours replace the bulletin's slopes" in steep
        assert "Highlight problem terrain" not in steep


@pytest.mark.django_db
class TestObservationsHelpTopic:
    """SNOW-1578: the binoculars start a new observation; the list is in Saved."""

    def test_topic_says_the_binoculars_add_a_new_observation(
        self, client: Client
    ) -> None:
        """The panel paragraph says one tap adds one, with no route or trip."""
        content = client.get(reverse("public:help")).content.decode()
        para = content[content.index('data-testid="help-observations-panel"') :]
        para = _text(para[: para.index("</p>")])
        assert (
            "tap the binoculars among the roundels on the left of the map to add a "
            "new observation, wherever the map is" in para
        )
        assert "No route or trip is needed." in para
        assert "Your past observations are in Saved, under Observations" in para
        assert "to open your observations" not in para

    def test_topic_calls_it_an_observation_never_a_report(self, client: Client) -> None:
        """SNOW-1578: no paragraph of the topic calls an observation a report."""
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-observations-panel"')
        topic = content[content.rindex("<div", 0, start) :]
        topic = _text(topic[: topic.index("</div>")])
        assert re.search(r"\breports?\b", topic, re.I) is None, topic


@pytest.mark.django_db
def test_the_help_page_offers_feedback_first(client: Client) -> None:
    """A Send feedback note sits above the topics (SNOW-1503)."""
    html = client.get("/help/").content.decode()
    note = html.index('data-testid="help-feedback"')
    assert note < html.index('data-testid="help-topic-overview"')
    assert "/feedback/?from=%2Fhelp%2F" in html


@pytest.mark.django_db
def test_the_footer_links_feedback_on_every_page(client: Client) -> None:
    """The footer line carries Feedback beside Help (SNOW-1503)."""
    html = client.get("/help/").content.decode()
    assert ">Help</a>" in html
    assert ">Feedback</a>" in html


@pytest.mark.django_db
class TestHelpOverviewCoverage:
    """SNOW-1458: the overview topic names Austria and northern Italy."""

    def test_albina_covers_austria_and_northern_italy(self, client: Client) -> None:
        """The overview no longer limits ALBINA to Austria/EUREGIO."""
        content = client.get(reverse("public:help")).content.decode()
        start = content.index('data-testid="help-topic-overview"')
        overview = _text(content[start : content.index("</details>", start)])

        assert "ALBINA (Austria and northern Italy)" in overview
        assert "Austria/EUREGIO" not in overview
        assert "Tyrol, South Tyrol and Trentino" not in content


# ---------------------------------------------------------------------------
# SNOW-1742: Recordings and Your recordings
# ---------------------------------------------------------------------------


def _paragraph(body: str, testid: str) -> str:
    """One paragraph's words, by its test id, entities decoded."""
    start = body.index(f'data-testid="{testid}"')
    return html_module.unescape(_text(body[start : body.index("</p>", start)]))


def _illustration(body: str, testid: str) -> tuple[str, str]:
    """An illustration's wrapper tag and its markup, by its test id."""
    start = body.index(f'data-testid="{testid}"')
    opening = body[body.rfind("<div", 0, start) : body.index(">", start) + 1]
    inner = body[start:]
    return opening, inner[: inner.index("</details>")]


@pytest.mark.django_db
class TestRecordingsAndYourSeason:
    """The routes topic's new section, its pictures and the corrected copy."""

    def test_the_section_says_what_a_recording_is_and_where_it_shows(
        self, client: Client
    ) -> None:
        """The whole day as the watch kept it, on its own day, from the row."""
        body = client.get(reverse("public:help")).content.decode()
        routes = body[body.index('id="help-topic-routes"') :]

        assert "Recordings" in routes
        assert "the whole day as your watch kept it" in _paragraph(
            routes, "help-routes-recordings"
        )
        where = _paragraph(routes, "help-routes-your-season")
        assert "only on its own day" in where
        assert "Your recordings row in the layers menu, under Observations" in where
        assert "Conditions" not in where
        key = _paragraph(routes, "help-routes-your-season-key")
        assert "closing it keeps the day you moved to" in key

    def test_behind_map_modes_it_names_conditions(self, client: Client) -> None:
        """The row is a tick in Layers › Conditions, with the calendar on."""
        with override_flag("map_modes", active=True):
            body = client.get(reverse("public:help")).content.decode()

        where = _paragraph(body, "help-routes-your-season")
        assert "with the calendar on" in where
        assert "Layers › Conditions" in where
        assert "in Conditions under Observations" in _paragraph(
            body, "help-layers-your-season"
        )
        assert "With Conditions on" in _paragraph(body, "help-map-key-your-season")
        _, row = _illustration(body, "help-routes-your-season-row-illustration")
        assert "basemap-menu-layer-row--tick" in row

    def test_both_pictures_are_the_real_partials_inert(self, client: Client) -> None:
        """The row ticked with its hint, and the key with one day's figures."""
        body = client.get(reverse("public:help")).content.decode()

        wrapper, row = _illustration(body, "help-routes-your-season-row-illustration")
        assert "inert" in wrapper
        assert 'aria-hidden="true"' in wrapper
        season = row[row.index('data-overlay-key="your_season"') :]
        assert 'aria-checked="true"' in season[: season.index(">")]
        assert "GPX recordings for the selected day" in season
        assert "basemap-menu-layer-row--tick" not in row

        wrapper, key = _illustration(body, "help-routes-your-season-key-illustration")
        assert "inert" in wrapper
        assert 'aria-hidden="true"' in wrapper
        assert 'id="help-illustration-map-line-key"' in key
        assert "Your recordings · Sun 21 Dec · 22.8 km · 2,322 m ↓" in " ".join(
            key.split()
        )
        # SNOW-1742: each figure is kept whole, so the line breaks only
        # after a "·".
        nbsp = "\u00a0"
        assert (
            f"Sun{nbsp}21{nbsp}Dec{nbsp}· 22.8{nbsp}km{nbsp}· 2,322{nbsp}m{nbsp}↓"
            in key
        )
        assert "Planned" not in key

    def test_the_live_ids_are_absent(self, client: Client) -> None:
        """Nothing on /help/ answers to the map's own key or its strings."""
        body = client.get(reverse("public:help")).content.decode()

        assert 'id="map-line-key"' not in body
        assert "map-line-key-strings-template" not in body
        assert 'data-testid="map-line-key"' not in body

    def test_routes_draws_plans_and_routes_not_recordings(self, client: Client) -> None:
        """The copy that said Routes draws everything is corrected."""
        body = client.get(reverse("public:help")).content.decode()

        panel = _paragraph(body, "help-routes-panel")
        assert "draws your planned trips and your routes as lines" in panel
        assert "draws them all" not in panel
        ugc = _paragraph(body, "help-layers-ugc")
        assert "Routes draws your routes and your planned trips" in ugc
        assert "every track you have uploaded" not in ugc
        assert "Your recordings are not part of Routes" in ugc
        lines = _paragraph(body, "help-map-key-lines")
        assert "Every trip and route you have is on the map" not in lines
        assert "drawn only on its own day, through Your recordings" in lines
        key = _paragraph(body, "help-map-key-your-season")
        assert "the key beside the (i) button reads Your recordings" in key
        assert "names them" not in lines
        assert "Conditions" not in key
