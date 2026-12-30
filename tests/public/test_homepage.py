"""
tests/public/test_homepage.py — Tests for the marketing homepage at / and
the map's move to /map/.

Covers:
  - A bare / renders the homepage: 200, the homepage template, a link to
    /map/, and no map JavaScript.
  - / with map query parameters 301s to /map/ with the query string intact.
  - / with only attribution parameters (utm_*, ref) still renders the
    homepage.
  - /map/ renders the interactive map.
  - /observations/ 301s to /map/?panel=reports.
  - The manifest's start_url is /map/ while its id stays /.
  - The daily read (SNOW-1357, SNOW-1526): under the hero on a rated day,
    with its 14-day chart, key, chips and map button; absent off season;
    cached; never built for a map-state 301.
  - The 3D branding, only for a reader who can open the map in 3D (map_3d,
    SNOW-1451): the nav wordmark wearing specs, and the 3D card under the
    hero (SNOW-1454) linking to the map in 3D up the Mattertal.
  - The phone homepage (SNOW-1730): the map's intro in page mode, shown
    below md, with the long page, nav and footer hidden there; eight cards
    (seven off the weather_page flag), plain Show me links, Get started to
    the map, Sign in or Account; no new card-target or resort query; the
    page metadata unchanged.
"""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.template.loader import render_to_string
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.public.daily_read import (
    CountryRead,
    DailyRead,
    DayColumn,
    present_daily_read,
)
from apps.public.views import HOME_CARD_TARGETS_CACHE_KEY, HOME_WEATHER_SHORT_ID
from apps.regions.models import MicroRegion
from tests.factories import (
    BulletinFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    RouteShareFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db


class TestHomepage:
    """The bare root renders the static homepage."""

    def test_bare_root_renders_the_homepage(self, client: Client) -> None:
        """GET / is a 200 rendered from public/home.html."""
        response = client.get("/")

        assert response.status_code == 200
        assert "public/home.html" in [t.name for t in response.templates]
        assert "public/map.html" not in [t.name for t in response.templates]

    def test_home_reverses_to_the_root(self) -> None:
        """``public:home`` is / and ``public:map`` is /map/."""
        assert reverse("public:home") == "/"
        assert reverse("public:map") == "/map/"

    def test_links_into_the_map(self, client: Client) -> None:
        """The primary call to action points at /map/."""
        content = client.get("/").content.decode()

        assert 'id="home-open-map"' in content
        assert 'href="/map/"' in content

    def test_loads_no_map_javascript(self, client: Client) -> None:
        """The map image is a still; neither MapLibre nor map.js is loaded."""
        content = client.get("/").content.decode()

        assert "maplibre" not in content.lower()
        assert "js/map.js" not in content
        assert 'id="map"' not in content

    def test_has_no_help_compare_or_blog_panels(self, client: Client) -> None:
        """The Help, Compare apps and build-blog panels are off until reworked."""
        content = client.get("/").content.decode()

        assert 'data-testid="home-links"' not in content
        assert f'href="{reverse("public:compare")}"' not in content
        assert 'href="https://build.snowdesk.info/"' not in content

    def test_promises_no_per_route_bulletin_reading(self, client: Client) -> None:
        """SNOW-948: the home page does not claim the reading SNOW-1062 withdrew."""
        body = client.get(reverse("public:home")).content.decode()
        assert "each avalanche problem names" not in body
        assert "No score and no verdict" in body


class TestExplorerLinks:
    """The links from snowdesk.info to the GPX Explorer (25 Nov 2026)."""

    @pytest.fixture(autouse=True)
    def _explorer_host(self, settings: Settings) -> None:
        """Serve the explorer on its own host, as production does."""
        settings.SITE_BASE_URL = "https://snowdesk.example"
        settings.EXPLORER_HOST = "gpx.snowdesk.example"

    def test_footer_links_to_the_explorer(self, client: Client) -> None:
        """The footer names GPX Explorer, after Feedback, before the legal links."""
        content = client.get("/").content.decode()

        footer = content[content.index('data-testid="site-footer"') :]
        link = re.search(
            r"<a [^>]*site-footer-explorer[^>]*>\s*GPX Explorer</a>", footer
        )
        assert link is not None
        assert 'href="https://gpx.snowdesk.example/"' in link.group()
        assert footer.index(">Feedback<") < link.start()
        assert link.end() < footer.index(">Terms of Service<")

    def test_routes_card_offers_the_explorer(self, client: Client) -> None:
        """Under the routes card's copy, one line sends a recorded day there."""
        content = client.get("/").content.decode()

        line = content[content.index('data-testid="home-explorer-link"') :]
        line = line[: line.index("</p>")]
        assert "Just want to see a recorded ski day?" in line
        assert 'href="https://gpx.snowdesk.example/"' in line
        assert "Drop the GPX in GPX Explorer" in line

    def test_no_links_where_the_explorer_is_not_served(
        self, client: Client, settings: Settings
    ) -> None:
        """With no explorer to point at, neither link renders."""
        settings.EXPLORER_HOST = ""
        settings.EXPLORER_AT_PATH = False

        content = client.get("/").content.decode()

        assert "site-footer-explorer" not in content
        assert "home-explorer-link" not in content

    def test_help_menu_copy_leaves_it_out(self) -> None:
        """The "?" menu's legal-only line (without_help) has no explorer link."""
        html = render_to_string(
            "public/_site_footer_links.html", {"without_help": True}
        )

        assert "GPX Explorer" not in html


class TestHomepage3dBranding:
    """SNOW-1454: the 3D card shows only to readers who can open the map in 3D."""

    MAP_3D_URL = "/map/?view=3d&at=7.748,46.012,10.9,72,197"
    # As the template renders it, autoescaped.
    MAP_3D_HREF = MAP_3D_URL.replace("&", "&amp;")

    @pytest.fixture(autouse=True)
    def _clear_cache(self) -> None:
        """Each test builds its own daily read."""
        cache.clear()

    def _rated_day(self) -> None:
        """Rate one region today, so the daily read renders."""
        place = MicroRegionFactory.create(region_id="CH-4115")
        RegionDayRatingFactory.create(
            region=place,
            date=timezone.localdate() - datetime.timedelta(days=1),
            max_rating=RegionDayRating.Rating.MODERATE,
        )
        RegionDayRatingFactory.create(
            region=place,
            date=timezone.localdate(),
            max_rating=RegionDayRating.Rating.HIGH,
        )

    @staticmethod
    def _card(body: str) -> str:
        """Return the card's own HTML, up to its closing section."""
        start = body.index('data-testid="home-3d-card"')
        return body[start : body.index("</section>", start)]

    @override_flag("map_3d", active=True)
    def test_the_card_renders_between_the_daily_read_and_the_features(
        self, client: Client
    ) -> None:
        """With map_3d, signed in: the card, in place, with its heading and CTA.

        Today's conditions lead: the daily read sits above the 3D card (Hugo,
        2026-11-17). The card is the picture, so it carries no paragraph and
        no coverage line (option A2, Hugo, 2026-11-30).
        """
        self._rated_day()
        client.force_login(UserFactory.create())
        body = client.get("/").content.decode()

        assert (
            body.index('id="home-heading"')
            < body.index('data-testid="home-daily-read"')
            < body.index('data-testid="home-3d-card"')
            < body.index('data-testid="home-features"')
        )
        card = self._card(body)
        assert "New · 3D" in card
        assert "3D visualisations across the Alps" in card
        assert "Tilt the map" not in card
        assert "3D covers" not in card
        assert f'href="{self.MAP_3D_HREF}"' in card
        assert 'id="home-open-3d"' in card
        assert "3-D" not in card

    @override_flag("map_3d", active=True)
    def test_beyond_switzerland_the_card_says_the_alps(self, client: Client) -> None:
        """SNOW-1460/1615: 3D covers the Alps, not Switzerland, for every reader."""
        client.force_login(UserFactory.create())
        card = self._card(client.get("/").content.decode())

        assert "3D visualisations across the Alps" in card
        assert "Switzerland" not in card

    @override_flag("map_3d", active=True)
    def test_the_picture_is_eager_with_both_captures(self, client: Client) -> None:
        """A <picture> naming both captures, sized and described, not lazy."""
        client.force_login(UserFactory.create())
        card = self._card(client.get("/").content.decode())

        assert "img/home/3d-mobile.jpg" in card
        assert "img/home/3d-desktop.jpg" in card
        assert 'width="780"' in card
        assert 'height="1040"' in card
        assert 'alt="The Snowdesk map in 3D: the Mattertal' in card
        assert 'loading="lazy"' not in card

    @override_flag("map_3d", active=True)
    def test_the_faded_backdrop_shows_with_the_card(self, client: Client) -> None:
        """Inside the flag the body carries the 3D backdrop class (2026-11-30)."""
        body = client.get("/").content.decode()

        assert re.search(r'<body class="[^"]*\bhome-3d-backdrop\b', body)

    @override_flag("map_3d", active=False)
    def test_no_backdrop_outside_the_flag(self, client: Client) -> None:
        """Outside the flag the page keeps its plain background."""
        body = client.get("/").content.decode()

        assert "home-3d-backdrop" not in body

    @pytest.mark.parametrize("flag", [True, False])
    def test_the_old_tilted_hero_image_is_gone(
        self, client: Client, flag: bool
    ) -> None:
        """The temporary hero image (#1504) is gone whatever the flag."""
        client.force_login(UserFactory.create())
        with override_flag("map_3d", active=flag):
            body = client.get("/").content.decode()

        assert 'data-testid="home-3d-image"' not in body

    @override_flag("map_3d", active=False)
    def test_flag_off_keeps_the_plain_hero(self, client: Client) -> None:
        """Outside the flag there is no card and no link to 3D."""
        client.force_login(UserFactory.create())
        body = client.get("/").content.decode()

        assert 'data-testid="home-3d-card"' not in body
        assert "view=3d" not in body
        assert ">Terrain. Conditions. Tours.</p>" in body

    @override_flag("map_3d", active=True)
    def test_anonymous_reader_sees_it_with_the_flag(self, client: Client) -> None:
        """Since the launch a signed-out visitor inside the flag gets the card."""
        body = client.get("/").content.decode()

        assert 'data-testid="home-3d-card"' in body
        assert "view=3d" in body

    def test_the_card_follows_the_gate_not_the_flags(
        self, client: Client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The card asks map_3d_view_enabled, so patching it shows the card."""
        monkeypatch.setattr("apps.public.views.map_3d_view_enabled", lambda _r: True)
        body = client.get("/").content.decode()

        assert 'data-testid="home-3d-card"' in body
        assert f'href="{self.MAP_3D_HREF}"' in body

    @pytest.mark.parametrize("name", ["3d-mobile.jpg", "3d-desktop.jpg"])
    def test_both_captures_exist(self, name: str) -> None:
        """The two pictures the card names are in static/img/home/."""
        assert (Path(settings.BASE_DIR) / "static" / "img" / "home" / name).is_file()

    @pytest.mark.parametrize(
        "query", ["utm_source=newsletter&utm_medium=email", "ref=producthunt"]
    )
    def test_attribution_parameters_still_render_the_homepage(
        self, client: Client, query: str
    ) -> None:
        """A campaign link to / lands on the homepage, not the map."""
        response = client.get(f"/?{query}")

        assert response.status_code == 200
        assert "public/home.html" in [t.name for t in response.templates]


@pytest.mark.django_db
class TestHomepageAskClaudeCard:
    """The fifth feature card: Snowdesk through the MCP server, in Claude."""

    def test_spans_the_grid_after_the_four_cards(self, client: Client) -> None:
        """It is the last card in the grid and takes both columns."""
        body = client.get("/").content.decode()

        features = body[body.index('data-testid="home-features"') :]
        assert features.index('data-testid="home-feature-trip"') < features.index(
            'data-testid="home-feature-mcp"'
        )
        start = features.rindex("<section", 0, features.index("home-feature-mcp"))
        card = features[start:]
        card = card[: card.index("</section>")]
        assert "md:col-span-2" in card
        assert "Snowdesk in your AI assistant" in card
        assert "Free with a Snowdesk account." in card

    def test_links_to_the_claude_page(self, client: Client) -> None:
        """SNOW-1606: the card opens /claude/, where connecting is explained."""
        body = client.get("/").content.decode()

        assert f'href="{reverse("public:claude")}"' in body
        assert "#help-topic-claude" not in body

    @pytest.mark.parametrize("name", ["mcp-mobile.jpg", "mcp-desktop.jpg"])
    def test_both_captures_exist(self, name: str) -> None:
        """The two pictures the card names are in static/img/home/."""
        assert (Path(settings.BASE_DIR) / "static" / "img" / "home" / name).is_file()


class TestDailyRead:
    """SNOW-1357: "Across the Alps today" under the hero."""

    @pytest.fixture(autouse=True)
    def _clear_cache(self) -> None:
        """Each test builds its own read."""
        cache.clear()

    def _swing_day(self, bulletin: Bulletin | None = None) -> MicroRegion:
        """Rate one region up a level since yesterday; return it."""
        today = timezone.localdate()
        place = MicroRegionFactory.create(
            region_id="CH-4115", name="Martigny – Verbier"
        )
        RegionDayRatingFactory.create(
            region=place,
            date=today - datetime.timedelta(days=1),
            max_rating=RegionDayRating.Rating.MODERATE,
        )
        RegionDayRatingFactory.create(
            region=place,
            date=today,
            max_rating=RegionDayRating.Rating.HIGH,
            source_bulletin=bulletin,
        )
        return place

    # Midday UTC keeps "updated HH:MM today" on one local day: near midnight
    # the factory's issue time can fall on the day before.
    @freeze_time("2026-11-22 12:00:00+00:00", tick=True)
    def test_renders_under_the_hero_with_the_chart(self, client: Client) -> None:
        """The read follows the hero: heading, 14-day chart, key, chips, button."""
        self._swing_day(
            BulletinFactory.create(
                source=Bulletin.Source.SLF, target_date=timezone.localdate()
            )
        )

        content = client.get("/").content.decode()

        assert 'data-testid="home-daily-read"' in content
        assert content.index('data-testid="home-hero"') < content.index(
            'data-testid="home-daily-read"'
        )
        assert content.index('data-testid="home-daily-read"') < content.index(
            'data-testid="home-features"'
        )
        card = content[content.index('data-testid="home-daily-read"') :]
        card = card[: card.index("</section>")]
        assert "Highest danger level today: High" in card
        providers = card[card.index('data-testid="daily-read-providers"') :]
        assert re.search(r"SLF · updated \d\d:\d\d today", providers)
        assert "Avalanche danger · 14 days" in card
        assert card.count('data-testid="daily-read-day"') == 14
        assert "Avalanche danger · 7 days" in card
        assert 'popovertarget="daily-read-hint-CH"' in card
        hint = card[card.index('id="daily-read-hint-CH"') :]
        assert "how many regions the provider rated at each danger level" in hint
        assert "Number of regions at each level" not in card
        # A phone shows the last seven days, as the slim line does.
        assert card.count("min-w-0 hidden md:block") == 7
        assert card.count("data-today") == 2  # the line's pie and the column
        assert 'data-testid="daily-read-key"' in card
        assert "No bulletin" in card
        assert 'data-testid="daily-read-snow"' in card
        assert "Every level is the provider's own." in card
        # SNOW-1745: the country's map opens on that country.
        assert 'href="/map/?country=ch"' in card
        assert "Open today's map" in card
        assert "Biggest change" not in card
        assert 'data-testid="daily-read-details"' in card
        assert "<details" in card and " open" not in card.split("<summary")[0]
        line = card[card.index("<summary") : card.index("</summary>")]
        assert line.count('data-testid="daily-read-pie"') == 14
        assert line.count("data-today") == 1
        assert "Switzerland" in line
        assert 'data-testid="daily-read-snow-notice"' not in card
        assert "since yesterday" not in card

    def test_each_country_opens_on_its_own(self) -> None:
        """One <details> per country, each with its own chevron and panel."""
        today = datetime.date(2026, 11, 27)
        stored = datetime.datetime(2026, 11, 27, 6, 12, tzinfo=datetime.UTC)

        def read_for(code: str, source: str) -> CountryRead:
            """Return a one-day read for ``code`` rated by ``source``."""
            return CountryRead(
                country=code,
                rated_count=1,
                peak_level="low",
                peak_count=1,
                top_problem=None,
                top_problem_count=0,
                region_total=2,
                history=(DayColumn(date=today, levels=(("low", 1),), new_snow=0),),
                sources=(source,),
            )

        read = present_daily_read(
            DailyRead(
                day=today,
                countries=(
                    read_for("CH", Bulletin.Source.SLF),
                    read_for("AT", Bulletin.Source.ALBINA),
                ),
                providers=(
                    (Bulletin.Source.SLF, stored),
                    (Bulletin.Source.ALBINA, stored),
                ),
            )
        )

        html = render_to_string(
            "public/partials/_daily_read.html",
            {"daily_read": read, "map_url": "/map/"},
        )

        groups = html.split("<details")[1:]
        assert len(groups) == 2
        for code, name, provider, other in (
            ("CH", "Switzerland", "SLF", "ALBINA"),
            ("AT", "Austria", "ALBINA", "SLF"),
        ):
            group = next(g for g in groups if f'data-country="{code}"' in g)
            group = group[: group.index("</details>")]
            line = group[group.index("<summary") : group.index("</summary>")]
            assert "M6 9l6 6 6-6" in line  # its own chevron
            assert f"Show the last 14 days in {name}" in line
            panel = group[group.index("</summary>") :]
            assert panel.count('data-testid="daily-read-country"') == 1
            assert f'<h3 class="text-lg font-semibold text-text-1">{name}</h3>' in panel
            assert f"{provider} · updated" in panel
            assert f"{other} · updated" not in panel
            assert "Open today's map" in panel
            assert f'href="/map/?country={code.lower()}"' in panel

    def test_the_new_snow_notice_on_a_snowy_day(self) -> None:
        """With new snow today the notice sits above the slim line."""
        read = present_daily_read(
            DailyRead(
                day=datetime.date(2026, 11, 17),
                countries=(
                    CountryRead(
                        country="CH",
                        rated_count=1,
                        peak_level="low",
                        peak_count=1,
                        top_problem=None,
                        top_problem_count=0,
                        region_total=2,
                        history=(
                            DayColumn(
                                date=datetime.date(2026, 11, 17),
                                levels=(("low", 1),),
                                new_snow=2,
                            ),
                        ),
                    ),
                ),
            )
        )

        html = render_to_string(
            "public/partials/_daily_read.html",
            {"daily_read": read, "map_url": "/map/"},
        )

        notice = html.index('data-testid="daily-read-snow-notice"')
        assert notice < html.index("<details")
        assert "New snow in the Alps · 2 regions" in html

    def test_absent_off_season(self, client: Client) -> None:
        """No rated region today: the page reads as it always has."""
        RegionDayRatingFactory.create(
            date=timezone.localdate(), max_rating=RegionDayRating.Rating.NO_RATING
        )

        content = client.get("/").content.decode()

        assert 'data-testid="home-daily-read"' not in content

    def test_a_second_request_reads_the_cache(self, client: Client) -> None:
        """Inside the cache window the homepage makes no query for the read.

        The page's other queries (the site banners) are not the read's, so
        the check is on the tables the read reads.
        """
        self._swing_day()
        client.get("/")

        with CaptureQueriesContext(connection) as queries:
            client.get("/")

        sql = " ".join(q["sql"] for q in queries.captured_queries)
        assert "regiondayrating" not in sql
        assert "bulletins_bulletin" not in sql

    def test_a_map_state_redirect_builds_no_read(self, client: Client) -> None:
        """/?d=… 301s before the read is built, so nothing is cached."""
        self._swing_day()

        response = client.get("/?d=2026-01-14")

        assert response.status_code == 301
        assert cache.get(f"daily-read:v3:{timezone.localdate().isoformat()}") is None


class TestLegacyMapLinksOnRoot:
    """Map URLs minted while the map lived at / keep working."""

    @pytest.mark.parametrize(
        "query",
        [
            "d=2026-02-16",
            "panel=reports",
            "route_share=abc123",
            # SNOW-1603: a weather point link minted against / still lands.
            "weather=vtPEc23P-_0",
            "d=2026-02-16&panel=favourites",
            "utm_source=x&d=2026-02-16",
        ],
    )
    def test_map_query_redirects_permanently_to_map(
        self, client: Client, query: str
    ) -> None:
        """/?<map state> 301s to /map/?<same query>."""
        response = client.get(f"/?{query}")

        assert response.status_code == 301
        assert response["Location"] == f"/map/?{query}"

    def test_fragment_links_are_forwarded_client_side(self, client: Client) -> None:
        """/#CH-4115 never reaches the server, so the page forwards it.

        The bulletin back-link was ``/#CH-4115`` before the map moved; the
        homepage carries a nonce'd head script that replaces the location
        with ``/map/`` plus the search and fragment when a fragment is set.
        """
        content = client.get("/").content.decode()

        assert "location.hash.length > 1" in content
        assert 'location.replace("/map/" + location.search + location.hash)' in content
        assert 'addEventListener("hashchange"' in content

    def test_installed_app_launches_are_forwarded(self, client: Client) -> None:
        """An app installed before the move launches /; it must open the map.

        The manifest's ``start_url`` is /map/ now, but an existing install
        keeps launching / until the browser refreshes its metadata, and an
        iOS home-screen icon may never. The head script forwards when the
        page runs standalone.
        """
        content = client.get("/").content.decode()

        assert 'matchMedia("(display-mode: standalone)")' in content
        assert "navigator.standalone === true" in content

    def test_redirect_preserves_the_query_string_verbatim(self, client: Client) -> None:
        """Encoded values survive the redirect unchanged."""
        response = client.get("/?d=x&loc=46.1%2C7.2")

        assert response["Location"] == "/map/?d=x&loc=46.1%2C7.2"


class TestMapPage:
    """The interactive map is served at /map/."""

    def test_map_renders_at_map_path(self, client: Client) -> None:
        """GET /map/ is a 200 rendered from public/map.html with #map."""
        response = client.get("/map/")

        assert response.status_code == 200
        assert "public/map.html" in [t.name for t in response.templates]
        assert b'id="map"' in response.content

    def test_map_with_query_renders_in_place(self, client: Client) -> None:
        """/map/?d= renders the map — it does not redirect."""
        response = client.get("/map/?d=2026-02-16")

        assert response.status_code == 200


class TestObservationsRedirect:
    """/observations/ (SNOW-804) lands on the map's reports sheet."""

    def test_observations_redirects_to_map_reports_panel(self, client: Client) -> None:
        """/observations/ 301s straight to /map/?panel=reports."""
        response = client.get("/observations/")

        assert response.status_code == 301
        assert response["Location"] == "/map/?panel=reports"


class TestManifest:
    """The installed app opens on the map."""

    def test_start_url_is_the_map_and_id_is_unchanged(self, client: Client) -> None:
        """start_url moves to /map/; id stays / so existing installs match."""
        manifest = json.loads(client.get("/manifest.webmanifest").content)

        assert manifest["start_url"].endswith("/map/")
        assert manifest["id"].endswith("/")
        assert not manifest["id"].endswith("/map/")
        assert manifest["scope"].endswith("/")


class TestAttributionListsMatchTheWorker:
    """views.home and static/js/sw.js apply the same attribution rule."""

    def test_worker_lists_equal_the_view_lists(self) -> None:
        """The worker answers the legacy redirect offline; the rule must match.

        A parameter treated as attribution on one side and map state on the
        other would send the same link to the homepage online and to the map
        offline.
        """
        from apps.public import views

        source = (Path(__file__).resolve().parents[2] / "static/js/sw.js").read_text()
        prefixes = re.search(r"const ATTRIBUTION_PARAM_PREFIXES = \[([^\]]*)\]", source)
        params = re.search(
            r"const ATTRIBUTION_PARAMS = new Set\(\[([^\]]*)\]\)", source
        )
        assert prefixes and params

        def names(group: str) -> set[str]:
            return set(re.findall(r"'([^']+)'", group))

        assert names(prefixes.group(1)) == set(views._ATTRIBUTION_PARAM_PREFIXES)
        assert names(params.group(1)) == set(views._ATTRIBUTION_PARAMS)


class TestHomepageCoverage:
    """SNOW-1458: the coverage line names Austria and northern Italy."""

    def test_albina_covers_austria_and_northern_italy(self, client: Client) -> None:
        """``home-coverage`` no longer limits ALBINA to the EUREGIO three."""
        content = client.get(reverse("public:home")).content.decode()
        start = content.index('data-testid="home-coverage"')
        paragraph = " ".join(content[start : content.index("</p>", start)].split())

        assert "ALBINA (Austria and northern Italy)" in paragraph
        assert "Tyrol, South Tyrol" not in paragraph
        assert "Trentino" not in paragraph


def _home_intro(content: str) -> str:
    """Return #home-intro's markup, from its opening tag to Get started's foot."""
    match = re.search(
        r'<div\s+id="home-intro".*?class="map-intro-foot">.*?</div>',
        content,
        re.DOTALL,
    )
    assert match is not None, "#home-intro should render on /"
    return match.group(0)


def _intro_card(intro: str, key: str) -> str:
    """Return one intro card's markup by key."""
    match = re.search(rf'<li[^>]*data-intro-card="{key}".*?</li>', intro, re.DOTALL)
    assert match is not None, f"no {key} card"
    return match.group(0)


class TestPhoneHomepageIsTheIntro:
    """SNOW-1730: below md the homepage is the map's intro, and nothing else."""

    @pytest.fixture(autouse=True)
    def _fresh_card_targets(self) -> None:
        """Drop the cached example flags, so each test reads its own rows."""
        cache.delete(HOME_CARD_TARGETS_CACHE_KEY)

    def test_renders_the_intro_shown_in_page_mode(self, client: Client) -> None:
        """In flow, not a dialog, not hidden, light in dark mode, below md only."""
        content = client.get("/").content.decode()
        opening = re.search(r'<div\s+id="home-intro"[^>]*>', content)
        assert opening is not None
        tag = opening.group(0)
        assert "map-intro--page" in tag
        assert "map-surface-light" in tag
        assert 'role="dialog"' not in tag
        assert not re.search(r"\shidden[\s>]", tag)
        assert "aria-labelledby" not in tag
        assert 'id="map-intro"' not in content

    def test_the_body_marks_the_intro_page_for_the_app_tab_bar(
        self, client: Client
    ) -> None:
        """The body carries the hook main.css hides the installed app's bar by."""
        content = client.get("/").content.decode()
        body = re.search(r'<body class="([^"]*)"', content)
        assert body is not None
        assert "home-intro-page" in body.group(1).split()
        assert "home-intro-page" not in client.get("/help/").content.decode()

    def test_one_main_holds_the_intro_and_the_long_page(self, client: Client) -> None:
        """A phone has a main landmark: the intro sits in the page's one <main>."""
        content = client.get("/").content.decode()
        assert content.count("<main") == 1
        main = re.search(r'<main class="([^"]*)">(.*)</main>', content, re.DOTALL)
        assert main is not None
        assert "hidden" not in main.group(1).split()
        assert re.match(
            r'\s*<section class="md:hidden" aria-labelledby="home-intro-title">'
            r'\s*(?:\{#.*?#\}\s*)*<div\s+id="home-intro"',
            main.group(2),
            re.DOTALL,
        )
        assert re.search(
            r'</section>\s*<div class="hidden md:block[^"]*">', main.group(2)
        )

    def test_card_headings_follow_the_h1(self, client: Client) -> None:
        """Under the intro's h1 each card heading is an h2, not an h3."""
        intro = _home_intro(client.get("/").content.decode())
        assert len(re.findall(r"<h2 class=[^>]*>[^<]+</h2>", intro)) == len(
            re.findall(r"data-intro-card=", intro)
        )
        assert "<h3" not in intro

    def test_each_card_has_its_own_heading(self, client: Client) -> None:
        """No card repeats the one before it, so Routes is headed Routes."""
        intro = _home_intro(client.get("/").content.decode())
        headings = re.findall(r"<h2 class=[^>]*>([^<]+)</h2>", intro)
        assert len(set(headings)) == len(headings)
        routes = _intro_card(intro, "routes")
        assert 'aria-label="Routes"' in routes
        assert ">Routes</h2>" in routes

    def test_the_headline(self, client: Client) -> None:
        """The headline is "Know your line before you leave."."""
        intro = _home_intro(client.get("/").content.decode())
        assert re.search(
            r'<h1 id="home-intro-title"[^>]*>Know your line before you leave\.</h1>',
            intro,
        )

    @override_flag("weather_page", active=True)
    def test_eight_cards_with_the_weather_page_open(self, client: Client) -> None:
        """All eight cards and their dots while the weather page is open."""
        intro = _home_intro(client.get("/").content.decode())
        assert intro.count("data-intro-card=") == 8
        assert intro.count("data-intro-dot") == 8
        assert 'data-intro-card="weather-map"' in intro

    @override_flag("weather_page", active=False)
    def test_seven_cards_without_the_weather_page(self, client: Client) -> None:
        """Off the weather_page flag, no weather map card, as in the app."""
        intro = _home_intro(client.get("/").content.decode())
        assert intro.count("data-intro-card=") == 7
        assert 'data-intro-card="weather-map"' not in intro

    def test_show_me_links_to_real_pages(self, client: Client) -> None:
        """Bulletins opens Martigny–Verbier, forecasts Mont Fort, routes the example."""
        RouteShareFactory.create(example=True)
        intro = _home_intro(client.get("/").content.decode())
        expected = {
            "bulletins": ("region", "/map/#CH-4115"),
            "forecasts": ("resort", f"/map/?weather={HOME_WEATHER_SHORT_ID}"),
            "routes": ("example", reverse("routes:example")),
        }
        for key, (choice, href) in expected.items():
            card = _intro_card(intro, key)
            assert re.search(
                rf'<a[^>]*href="{re.escape(href)}"[^>]*data-intro-show-me="{choice}"',
                card,
                re.DOTALL,
            ), key
        assert "<button" not in _intro_card(intro, "bulletins")

    def test_no_routes_show_me_without_an_example(self, client: Client) -> None:
        """With no example route set, Routes has no Show me."""
        intro = _home_intro(client.get("/").content.decode())
        assert "data-intro-show-me" not in _intro_card(intro, "routes")
        assert 'data-intro-show-me="region"' in _intro_card(intro, "bulletins")

    def test_get_started_links_to_the_map(self, client: Client) -> None:
        """Get started is a link to /map/, not a button."""
        intro = _home_intro(client.get("/").content.decode())
        assert re.search(
            r'<a\s+href="/map/"[^>]*id="home-intro-start"[^>]*>Get started</a>', intro
        )

    def test_sign_in_for_a_visitor(self, client: Client) -> None:
        """A visitor gets a Sign in pill to the sign-in page."""
        intro = _home_intro(client.get("/").content.decode())
        pill = re.search(
            r'<a\s+href="([^"]*)"[^>]*id="home-intro-account"[^>]*>([^<]*)</a>', intro
        )
        assert pill is not None
        assert pill.group(1).startswith(reverse("accounts:sign_in"))
        assert pill.group(2) == "Sign in"

    def test_account_once_signed_in(self, client: Client) -> None:
        """A signed-in reader gets Account, to the account hub."""
        client.force_login(UserFactory.create())
        intro = _home_intro(client.get("/").content.decode())
        pill = re.search(
            r'<a\s+href="([^"]*)"[^>]*id="home-intro-account"[^>]*>([^<]*)</a>', intro
        )
        assert pill is not None
        assert pill.group(1) == reverse("accounts:hub") == "/account/"
        assert pill.group(2) == "Account"

    def test_the_rest_of_the_page_is_hidden_below_md(self, client: Client) -> None:
        """The long page, the nav and the footer still render, from md up only."""
        content = client.get("/").content.decode()
        assert re.search(r'</section>\s*<div class="hidden md:block[^"]*">', content)
        assert re.search(
            r'<div class="hidden md:block">\s*(?:\{#.*?#\}\s*)*<nav', content
        )
        assert re.search(
            r'<div class="hidden md:block">\s*(?:<!--.*?-->\s*)*<footer',
            content,
            re.DOTALL,
        )

    def test_loads_the_carousel_and_its_analytics(self, client: Client) -> None:
        """The dots and the analytics, but not the map's intro script."""
        content = client.get("/").content.decode()
        assert "js/intro_carousel.js" in content
        assert "js/home_intro.js" in content
        assert "js/map_intro.js" not in content

    def test_page_meta_carries_the_strapline(self, client: Client) -> None:
        """Search results and share cards carry the strapline and the description."""
        content = client.get("/").content.decode()
        assert "<title>Snowdesk · Terrain. Conditions. Tours.</title>" in content
        assert (
            "Know your line before you leave. Avalanche bulletins, weather forecasts, "
            "and route analysis for the Alps. Create and share trip plans."
        ) in content

    def test_no_new_query_but_the_weather_flag(self, client: Client) -> None:
        """The intro reads the cached example flags, and no popular resort."""
        client.get("/")

        with CaptureQueriesContext(connection) as queries:
            client.get("/")

        sql = " ".join(q["sql"] for q in queries.captured_queries)
        assert "routes_routeshare" not in sql
        assert "regions_resort" not in sql
