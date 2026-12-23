"""
tests/explorer/test_views.py — the GPX Explorer's pages (SNOW-1540).

Covers ``apps/explorer/views.py`` through the test client, on the explorer's
host: the landing page and its metadata, the upload fragment and every way
it fails, the link on to Snowdesk and its fivebar goal, the "Open this route
in Snowdesk" hand-off and every way it fails (SNOW-1542), the day summary,
the breakdown's rows and the example day (SNOW-1545), the first or last
leg trimmed and the trimmed download (SNOW-1560), the result rendered
through partials/_review.html with no meeting point and the landing's
scripts loaded once each (SNOW-1571), a trip's shared track, its GPX,
its Save to Snowdesk, its dead links and its rate limits (SNOW-1572), and
the header the explorer shares with the main site. The terrain walk answers None here
(the autouse ``_no_live_terrain_origin`` fixture), as it does outside the
terrain model's coverage.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from defusedxml import ElementTree as DefusedET
from django.conf import settings as django_settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.templatetags.static import static
from django.test import Client
from django.urls import NoReverseMatch, reverse
from django.utils import timezone as django_timezone
from freezegun import freeze_time
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.explorer import views
from apps.explorer.middleware import EXPLORER_URLCONF
from apps.explorer.services.analyse import analyse_gpx
from apps.explorer.services.trim import trim_gpx
from apps.public.site_environment import PWAEnvironmentIdentity
from apps.routes.models import Route
from apps.routes.services.gpx import parse_gpx
from apps.routes.services.pending_uploads import (
    PENDING_UPLOAD_SESSION_KEY,
    pending_upload,
)
from apps.trips.models import TrackShare, Trip
from apps.trips.services.participants import join_trip
from tests.factories import (
    AccountFactory,
    FieldObservationFactory,
    LocationFactory,
    TrackShareFactory,
    UserFactory,
)
from tests.trips.recordings import verbier_trip

_HOST = "gpx.example.test"
_FIXTURES = Path(__file__).resolve().parents[1] / "routes" / "fixtures"
_SEND = "apps.explorer.views.fivebar.send"

UPLOAD_URL = "/partials/upload/"

_BAD_FILE = "That file isn't a GPX track we can read. Choose another file."
_NO_FILE = "Choose a GPX file to see it on the map."

# What only a drawn result carries: the map, the profile, the payload.
_RESULT_MARKERS = ("data-explorer-map", "data-route-rail-lane", 'id="explorer-payload"')


@pytest.fixture(autouse=True)
def _explorer_host(settings: Settings) -> Iterator[None]:
    """Serve the explorer on a test host, with its fivebar site set."""
    settings.EXPLORER_HOST = _HOST
    settings.ALLOWED_HOSTS = [_HOST, "testserver"]
    settings.EXPLORER_FIVEBAR_DOMAIN = "gpx.snowdesk.info"
    settings.SITE_BASE_URL = "https://snowdesk.info"
    cache.clear()
    yield
    cache.clear()


@pytest.fixture
def explorer() -> Client:
    """Return a client on the explorer's host."""
    return Client(HTTP_HOST=_HOST)


def _route_name(html: str) -> str:
    """Return the day header's title text."""
    name = re.search(
        r'data-testid="explorer-route-name"\s*>\s*(.*?)\s*</h2>', html, re.DOTALL
    )
    assert name is not None
    return name.group(1)


def _file(name: str = "single_track.gpx") -> SimpleUploadedFile:
    """Return one of the routes app's GPX fixtures as an upload."""
    return SimpleUploadedFile(name, (_FIXTURES / name).read_bytes())


def _outside_file() -> SimpleUploadedFile:
    """Return a GPX track in Norway, outside the supported area."""
    return SimpleUploadedFile(
        "lyngen.gpx",
        b"""<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="tests" xmlns="http://www.topografix.com/GPX/1/1">
  <trk><trkseg>
    <trkpt lat="69.60" lon="20.10"><ele>100</ele></trkpt>
    <trkpt lat="69.61" lon="20.10"><ele>400</ele></trkpt>
  </trkseg></trk>
</gpx>""",
    )


def _post(client: Client, data: dict[str, object] | None = None) -> HttpResponse:
    """POST to the upload fragment as htmx does."""
    return client.post(UPLOAD_URL, data or {}, HTTP_HX_REQUEST="true")  # type: ignore[return-value]


def _assert_nothing_drawn(html: str) -> None:
    """Assert a response carries no map, no profile and no payload."""
    for marker in _RESULT_MARKERS:
        assert marker not in html


def _nav_row_classes(html: str) -> tuple[str, str]:
    """Return the classes of the header's <nav> and of its row."""
    match = re.search(
        r'<nav class="([^"]*)">\s*(?:\{#.*?#\}\s*)*<div class="([^"]*)"', html
    )
    assert match is not None, "no nav row"
    return match.group(1), match.group(2)


@pytest.mark.django_db
class TestLanding:
    """The page at gpx.snowdesk.info."""

    def test_renders_the_drop_zone(self, explorer: Client) -> None:
        """The landing page answers 200 with its drop zone."""
        response = explorer.get("/")

        assert response.status_code == 200
        assert 'data-testid="explorer-drop-zone"' in response.content.decode()

    def test_the_drop_zone_shows_it_is_reading(self, explorer: Client) -> None:
        """A glyph that draws itself and a bar, while the file is read.

        Hugo, 23 Nov 2026: an upload needs something to show it is working.
        main.css runs both while the drop zone is busy.
        """
        html = explorer.get("/").content.decode()

        zone = html[html.index('data-testid="explorer-drop-zone"') :]
        zone = zone[: zone.index("</label>")]
        assert "explorer-drop-icon" in zone
        assert 'data-testid="explorer-drop-busy"' in zone

    def test_the_card_sits_over_a_backdrop(self, explorer: Client) -> None:
        """A blurred map behind a narrow card with its heading, at rest."""
        html = explorer.get("/").content.decode()

        main = re.search(r"<main([^>]*)>", html, re.DOTALL)
        assert main is not None
        assert 'data-explorer-state="landing"' in main.group(1)
        backdrop = re.search(
            r'<div([^>]*)data-testid="explorer-backdrop"', html, re.DOTALL
        )
        assert backdrop is not None
        assert 'aria-hidden="true"' in backdrop.group(1)
        assert "pointer-events-none" in backdrop.group(1)
        assert "data-explorer-backdrop" in html
        assert re.search(
            r"<h1[^>]*>\s*See your ski day or tour on the Alps map\s*</h1>", html
        )
        assert "max-w-md" in html
        assert "Choose a file" in html

    def test_the_backdrop_and_heading_go_with_a_result(self, explorer: Client) -> None:
        """explorer.js's result state hides both (group-data variants)."""
        html = explorer.get("/").content.decode()

        backdrop = re.search(
            r'<div([^>]*)data-testid="explorer-backdrop"', html, re.DOTALL
        )
        assert backdrop is not None
        assert "group-data-[explorer-state=result]:hidden" in backdrop.group(1)
        heading = html.index("See your ski day or tour on the Alps map")
        card = html.rindex("shadow-glass", 0, heading)
        tag = html[html.rindex("<", 0, card) : html.index(">", card)]
        assert "group-data-[explorer-state=result]:hidden" in tag

    def test_title_and_share_card(self, explorer: Client) -> None:
        """The title and snippet name the product and what people search for."""
        html = explorer.get("/").content.decode()
        title = str(views.PAGE_TITLE)
        description = str(views.PAGE_DESCRIPTION)

        assert f"<title>{title}</title>" in html
        assert f'<meta property="og:title" content="{title}">' in html
        assert f'<meta name="twitter:title" content="{title}">' in html
        assert f'<meta name="description" content="{description}">' in html
        assert f'<meta property="og:url" content="http://{_HOST}/">' in html
        assert "GPX viewer" in title
        assert "Alps ski tours" in title
        assert len(title) <= 60
        assert len(description) <= 155

    def test_share_card_is_the_explorers_own(self, explorer: Client) -> None:
        """og:image and twitter:image are the explorer's card, not the danger map."""
        html = explorer.get("/").content.decode()

        assert re.search(
            r'property="og:image" content="[^"]*og-explorer[^"]*\.jpg"', html
        )
        assert re.search(
            r'name="twitter:image" content="[^"]*og-explorer[^"]*\.jpg"', html
        )
        assert 'property="og:image:alt"' in html
        assert "og-default" not in html

    def test_about_section_describes_the_tool(self, explorer: Client) -> None:
        """Below the fold, crawlable text says what it does and answers the FAQs."""
        html = explorer.get("/").content.decode()
        main_end = html.index("</main>")
        about = html.index('data-testid="explorer-about"')

        assert about > main_end
        assert "A GPX viewer built for ski days and ski tours" in html
        assert "How do I get a GPX file from my watch or app?" in html
        assert "Does it work outside the Alps?" in html
        assert "Can I edit the route?" in html

    def test_about_section_hides_once_a_file_is_drawn(self, explorer: Client) -> None:
        """The section is <main>'s sibling and carries the result-state ~ hide."""
        html = explorer.get("/").content.decode()
        about = html.index('data-testid="explorer-about"')
        tag = html[html.rindex("<section", 0, about) : html.index(">", about)]

        assert "[[data-explorer-state=result]~&]:hidden" in tag

    def test_canonical_link_ignores_the_query_string(self, explorer: Client) -> None:
        """A link with ?utm_source still declares the bare landing URL."""
        html = explorer.get("/?utm_source=forum").content.decode()

        assert f'<link rel="canonical" href="http://{_HOST}/">' in html

    def test_production_landing_is_indexable(self, explorer: Client) -> None:
        """The production landing page carries no robots noindex tag."""
        html = explorer.get("/").content.decode()

        assert 'name="robots"' not in html

    def test_structured_data_is_a_free_web_application(self, explorer: Client) -> None:
        """The JSON-LD names a free WebApplication published by Snowdesk."""
        html = explorer.get("/").content.decode()
        match = re.search(
            r'<script type="application/ld\+json"[^>]*>(.*?)</script>', html, re.S
        )
        assert match is not None
        data = json.loads(match.group(1))

        assert data["@type"] == "WebApplication"
        assert data["url"] == f"http://{_HOST}/"
        assert data["description"] == str(views.PAGE_DESCRIPTION)
        assert data["isAccessibleForFree"] is True
        assert data["offers"]["price"] == "0"
        assert data["publisher"] == {
            "@type": "Organization",
            "name": "Snowdesk",
            "url": "https://snowdesk.info/",
        }

    def test_structured_data_cannot_close_its_script_tag(self) -> None:
        """A "</" in any string is escaped, so the tag cannot be ended early."""
        with patch.object(views, "PAGE_DESCRIPTION", "</script><b>"):
            payload = views._structured_data("https://gpx.example/")

        assert "</" not in payload
        assert json.loads(payload)["description"] == "</script><b>"

    def test_footer_links_to_the_privacy_policy(self, explorer: Client) -> None:
        """The footer links to the policy's GPX Explorer section on snowdesk.info."""
        html = explorer.get("/").content.decode()

        assert 'href="https://snowdesk.info/privacy/#gpx-explorer"' in html

    def test_renders_the_strings(self, explorer: Client) -> None:
        """The strings explorer.js writes, and the profile's, are on the page."""
        html = explorer.get("/").content.decode()

        assert 'id="explorer-strings-template"' in html
        assert 'data-string="drop-over"' in html
        assert 'data-string="start-again-confirm"' in html
        assert 'id="route-profile-strings-template"' in html

    def test_loads_htmx_and_the_explorer_modules(self, explorer: Client) -> None:
        """htmx and the map modules load; the app's telemetry chain does not."""
        html = explorer.get("/").content.decode()

        assert "js/htmx" in html
        assert "js/explorer.js" in html
        assert "js/route_drawing_core.js" in html
        assert "js/route_rail.js" not in html
        assert "js/telemetry.js" not in html

    def test_renders_the_explorer_fivebar_tag(self, explorer: Client) -> None:
        """The tag reports to the explorer's own fivebar site."""
        html = explorer.get("/").content.decode()

        assert 'data-domain="gpx.snowdesk.info"' in html

    def test_carries_the_munter_hints(self, explorer: Client) -> None:
        """SNOW-1649: the shared day reads Munter as the Explorer does."""
        html = explorer.get(_track_url(_shared())).content.decode()

        assert 'popovertarget="munter-day-climb"' in html
        assert 'href="https://snowdesk.info/help/#help-topic-munter"' in html
        _assert_hints_pair_up(html)

    @override_flag("map_beyond_switzerland_contours", active=True)
    def test_the_map_is_drawn_past_the_swiss_border(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The page carries /map/'s URLs for the splice, and loads it."""
        settings.OPENFREEMAP_STYLE_URL = "https://tiles.example/styles/liberty"
        settings.MAP_3D_DEM_TILE_URL = "https://tiles.example/dem/{z}/{x}/{y}.webp"
        html = explorer.get("/").content.decode()

        main = re.search(r"<main[^>]*data-explorer[^>]*>", html)
        assert main is not None
        tag = main.group(0)
        assert "data-osm-style-url" in tag
        assert "js/osm_clip_worker.js" in tag
        assert "js/alpine_relief_worker.js" in tag
        assert "js/contour_worker.js" in tag
        assert 'data-osm-style-url="https://tiles.example/styles/liberty"' in tag
        assert 'data-dem-tile-url="https://tiles.example/dem/{z}/{x}/{y}.webp"' in tag
        assert "data-relief-tuning" not in tag
        for script in (
            "swisstopo_extent.js",
            "beyond_switzerland_core.js",
            "osm_clip_core.js",
            "alpine_relief_core.js",
            "map_beyond_switzerland.js",
        ):
            assert f"js/{script}" in html
        assert html.index("js/map_beyond_switzerland.js") < html.index("js/explorer.js")

    @override_flag("map_beyond_switzerland_contours", active=False)
    def test_the_contour_kill_switch_leaves_the_contours_out(
        self, explorer: Client
    ) -> None:
        """With the contours' kill switch off, no contour worker is named."""
        html = explorer.get("/").content.decode()

        assert "data-osm-style-url" in html
        assert "js/contour_worker.js" not in html

    def test_unknown_path_is_a_404(self, explorer: Client) -> None:
        """A path the explorer does not have is not found, not an error."""
        assert explorer.get("/map/").status_code == 404


@pytest.mark.django_db
class TestHeader:
    """The explorer wears Snowdesk's header, at the same height."""

    def test_the_wordmark_reads_gpx_by_snowdesk(self, explorer: Client) -> None:
        """The wordmark carries the prefix and links to the landing page."""
        html = explorer.get("/").content.decode()

        wordmark = re.search(
            r'<a\s+href="([^"]*)"[^>]*data-testid="nav-wordmark-prefixed"[^>]*>(.*?)</a>',
            html,
            re.DOTALL,
        )
        assert wordmark is not None
        assert wordmark.group(1) == "/"
        assert '<span class="text-text-2">GPX by</span> Snowdesk' in wordmark.group(2)

    def test_the_nav_row_matches_the_map_pages(self, explorer: Client) -> None:
        """The <nav> and its row carry the same classes as /map/'s."""
        explorer_nav = _nav_row_classes(explorer.get("/").content.decode())
        map_nav = _nav_row_classes(Client().get(reverse("public:map")).content.decode())

        assert explorer_nav == map_nav

    def test_the_main_sites_controls_are_left_out(self, explorer: Client) -> None:
        """No sync badge, network menu or admin menu; SNOW-1541 keeps Sign in."""
        html = explorer.get("/").content.decode()

        assert 'id="nav-controls"' not in html
        assert "data-sync-badge" not in html
        assert '<details class="relative" data-network-panel>' not in html
        assert "data-admin-menu>" not in html
        assert 'id="nav-sign-in"' in html

    def test_no_main_site_url_name_resolves_here(self) -> None:
        """The explorer's URL conf has none of the main site's names."""
        with pytest.raises(NoReverseMatch):
            reverse("public:map", urlconf=EXPLORER_URLCONF)
        assert reverse("landing", urlconf=EXPLORER_URLCONF) == "/"

    def test_the_main_sites_nav_is_unchanged(self, client: Client) -> None:
        """Without the explorer mode the wordmark is plain and links to the map."""
        html = client.get(reverse("public:map")).content.decode()

        assert "nav-wordmark-prefixed" not in html
        assert "GPX by" not in html
        assert 'id="nav-controls"' in html


@pytest.mark.django_db
class TestUpload:
    """The fragment a dropped file is posted to."""

    def test_a_good_file_renders_the_map_profile_and_payload(
        self, explorer: Client
    ) -> None:
        """The map container, the profile and the json_script payload render."""
        response = _post(explorer, {"gpx": _file()})

        assert response.status_code == 200
        html = response.content.decode()
        for marker in _RESULT_MARKERS:
            assert marker in html
        assert "Col de Balme" in html
        assert "outside the supported area" not in html

    def test_a_file_outside_the_area_is_flagged(self, explorer: Client) -> None:
        """A track in Norway is drawn, and flagged."""
        response = _post(explorer, {"gpx": _outside_file()})

        assert response.status_code == 200
        html = response.content.decode()
        assert "outside the supported area" in html
        assert '"outside_supported_area": true' in html
        assert 'id="explorer-payload"' in html

    @pytest.mark.parametrize("name", ["malformed.gpx", "xxe.gpx"])
    def test_a_bad_file_is_a_400_with_nothing_drawn(
        self, explorer: Client, name: str
    ) -> None:
        """A malformed file and an XXE payload each get the clear message."""
        response = _post(explorer, {"gpx": _file(name)})

        assert response.status_code == 400
        html = response.content.decode()
        assert _BAD_FILE.replace("'", "&#x27;") in html
        assert 'data-testid="explorer-error"' in html
        _assert_nothing_drawn(html)

    def test_an_oversized_file_is_a_413_with_nothing_drawn(
        self, explorer: Client, settings: Settings
    ) -> None:
        """A file over EXPLORER_UPLOAD_MAX_BYTES gets its message, unparsed."""
        settings.EXPLORER_UPLOAD_MAX_BYTES = 1024 * 1024
        big = SimpleUploadedFile("big.gpx", b"x" * (1024 * 1024 + 1))
        with patch("apps.explorer.views.analyse_gpx") as analyse:
            response = _post(explorer, {"gpx": big})

        assert response.status_code == 413
        html = response.content.decode()
        assert "That file is larger than 1 MB." in html
        _assert_nothing_drawn(html)
        analyse.assert_not_called()

    def test_no_file_is_a_400_with_nothing_drawn(self, explorer: Client) -> None:
        """A POST with no file gets its message."""
        response = _post(explorer)

        assert response.status_code == 400
        html = response.content.decode()
        assert _NO_FILE in html
        _assert_nothing_drawn(html)

    def test_the_ip_rate_limit_is_a_429(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The eleventh upload in a minute from one IP is refused.

        The development settings turn django-ratelimit off for the suite,
        so it is turned back on here. The limit counts in fixed one-minute
        windows, so the clock is frozen mid-minute: a run that crossed a
        minute boundary would start a new window and answer 400.
        """
        settings.RATELIMIT_ENABLE = True
        with freeze_time("2026-11-21 12:00:30+00:00"):
            for _ in range(10):
                assert _post(explorer).status_code == 400

            response = _post(explorer)

        assert response.status_code == 429
        html = response.content.decode()
        assert "Too many files at once." in html
        _assert_nothing_drawn(html)

    def test_a_plain_request_is_a_400(self, explorer: Client) -> None:
        """The partial answers htmx only."""
        response = explorer.post(UPLOAD_URL, {"gpx": _file()})

        assert response.status_code == 400
        _assert_nothing_drawn(response.content.decode())

    def test_no_rows_are_written(self, explorer: Client) -> None:
        """An upload writes no Route and no Trip."""
        _post(explorer, {"gpx": _file()})

        assert Route.objects.count() == 0
        assert Trip.objects.count() == 0

    def test_a_good_upload_sends_the_uploaded_goal(self, explorer: Client) -> None:
        """``explorer.uploaded`` goes to the explorer's fivebar site."""
        with patch(_SEND) as send:
            _post(explorer, {"gpx": _file()})

        send.assert_called_once()
        assert send.call_args.args[0] == "explorer.uploaded"
        assert send.call_args.kwargs["domain"] == "gpx.snowdesk.info"

    def test_a_failed_upload_sends_no_goal(self, explorer: Client) -> None:
        """Only a file that drew counts as uploaded."""
        with patch(_SEND) as send:
            _post(explorer, {"gpx": _file("malformed.gpx")})

        send.assert_not_called()


@pytest.mark.django_db
class TestResultLayout:
    """The result as Hugo's mockup lays it out: one column, in order."""

    def _html(self, explorer: Client) -> str:
        """Return a drawn result's markup."""
        return _post(explorer, {"gpx": _verbier_file()}).content.decode()

    def test_the_cta_submits_the_drop_zones_form(self, explorer: Client) -> None:
        """SNOW-1542: Open in Snowdesk re-posts the held file to /open-in-snowdesk/."""
        html = self._html(explorer)

        cta = re.search(r'data-testid="explorer-cta"\s*>(.*?)</div>', html, re.DOTALL)
        assert cta is not None
        submit = re.search(
            r'<button\s+type="submit"(.*?)</button>', cta.group(1), re.DOTALL
        )
        assert submit is not None
        assert 'form="explorer-form"' in submit.group(1)
        assert 'formaction="/open-in-snowdesk/"' in submit.group(1)
        assert "Open in Snowdesk" in submit.group(1)
        assert "href=" not in cta.group(1)

    def test_download_gpx_sits_beside_it_and_sends_nothing(
        self, explorer: Client
    ) -> None:
        """Download GPX is a plain button the page's script saves the file from."""
        html = self._html(explorer)

        cta = re.search(r'data-testid="explorer-cta"\s*>(.*?)</div>', html, re.DOTALL)
        assert cta is not None
        download = re.search(
            r'<button\s+type="button"([^>]*)>\s*Download GPX', cta.group(1)
        )
        assert download is not None
        assert 'data-action="download-gpx"' in download.group(1)
        assert "form=" not in download.group(1)
        assert cta.group(1).index("Download GPX") < cta.group(1).index(
            "Open in Snowdesk"
        )

    def test_the_form_it_submits_posts_a_file(self, explorer: Client) -> None:
        """The landing form carries what a plain multipart submit needs."""
        html = explorer.get("/").content.decode()

        form = re.search(r"<form\s([^>]*)data-explorer-form", html, re.DOTALL)
        assert form is not None
        assert 'id="explorer-form"' in form.group(1)
        assert 'method="post"' in form.group(1)
        assert 'enctype="multipart/form-data"' in form.group(1)

    def test_day_map_leg_profile_then_actions(self, explorer: Client) -> None:
        """One column: the day, the map, the leg, the profile, the actions."""
        html = self._html(explorer)

        order = [
            'data-testid="explorer-day"',
            "data-explorer-map",
            "data-explorer-legs",
            "data-explorer-profile",
            'data-testid="explorer-cta"',
        ]
        positions = [html.index(marker) for marker in order]
        assert positions == sorted(positions)
        assert "md:grid-cols" not in html
        assert "data-explorer-panel" not in html

    def test_the_old_breakdown_list_is_gone(self, explorer: Client) -> None:
        """No row list beside the map: the profile and the leg card carry it."""
        html = self._html(explorer)

        assert "data-explorer-breakdown" not in html
        assert "data-leg-index" not in html


@pytest.mark.django_db
class TestResultReview:
    """SNOW-1571: the upload's result renders through partials/_review.html."""

    @pytest.mark.parametrize("name", ["verbier", "untimed"])
    def test_both_fragments_render_the_review_with_their_controls(
        self, explorer: Client, name: str
    ) -> None:
        """The review, then Start again, Download GPX and Open in Snowdesk."""
        upload = _verbier_file() if name == "verbier" else _file()

        html = _post(explorer, {"gpx": upload}).content.decode()

        assert 'data-testid="explorer-review"' in html
        assert 'data-action="start-again"' in html
        assert 'data-action="download-gpx"' in html
        assert "Open in Snowdesk" in html
        assert html.index('data-testid="explorer-review"') < html.index(
            'data-testid="explorer-cta"'
        )

    @pytest.mark.parametrize("name", ["verbier", "untimed"])
    def test_neither_carries_a_meeting_point(self, explorer: Client, name: str) -> None:
        """The upload's own page has no meeting point, nor a review wrapper."""
        upload = _verbier_file() if name == "verbier" else _file()

        html = _post(explorer, {"gpx": upload}).content.decode()

        assert "data-meeting-point" not in html
        assert "data-explorer-review" not in html

    def test_a_recorded_day_keeps_its_leg_edits(self, explorer: Client) -> None:
        """The upload's legs still carry the ⋯ trim edits."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-action="trim-legs"' in html

    def test_the_landing_page_emits_each_script_once(self, explorer: Client) -> None:
        """The shared prefix, then the review's scripts, once each, in order."""
        html = explorer.get("/").content.decode()

        sources = re.findall(r'<script[^>]*\ssrc="([^"]+)"', html)
        assert sorted({src for src in sources if sources.count(src) > 1}) == []
        order = [
            next(i for i, src in enumerate(sources) if src.endswith(name))
            for name in (
                "js/maplibre-gl.min.js",
                "js/route_lifts_core.js",
                "js/route_profile.js",
                "js/explorer_3d.js",
                "js/explorer_core.js",
                "js/explorer.js",
            )
        ]
        assert order == sorted(order)


def _csp_sources(response: Any, directive: str) -> set[str]:
    """Return one directive's sources from the response's CSP headers."""
    sources: set[str] = set()
    for header in ("Content-Security-Policy", "Content-Security-Policy-Report-Only"):
        for chunk in str(response.headers.get(header, "")).split(";"):
            name, _, values = chunk.strip().partition(" ")
            if name == directive:
                sources |= set(values.split())
    return sources


@pytest.mark.django_db
class TestThreeD:
    """SNOW-1543: the explorer's map in 3D, for everyone, with no flag."""

    def test_the_landing_page_loads_the_3d_view(self, explorer: Client) -> None:
        """The shared cores, the compass and the runner load before explorer.js."""
        html = explorer.get("/").content.decode()

        explorer_at = html.index("js/explorer.js")
        for script in (
            "map_view_core.js",
            "map_3d_core.js",
            "map_3d_terrain.js",
            "map_compass.js",
            "explorer_3d.js",
        ):
            assert f"js/{script}" in html, script
            assert html.index(f"js/{script}") < explorer_at, script
        assert html.index("js/map_3d_core.js") < html.index("js/map_3d_terrain.js")
        assert html.index("js/map_3d_terrain.js") < html.index("js/explorer_3d.js")
        assert "js/map_view_3d.js" not in html
        assert "js/map_sheet.js" not in html

    def test_the_landing_page_loads_the_shared_controls_css_alone(
        self, explorer: Client
    ) -> None:
        """The switch's look comes from map_view_controls.css, not map.css."""
        html = explorer.get("/").content.decode()

        assert "css/map_view_controls.css" in html
        assert "css/map.css" not in html

    def test_the_landing_page_carries_the_3d_lines(self, explorer: Client) -> None:
        """The 3D lines are in the strings template, in /map/'s words."""
        html = explorer.get("/").content.decode()
        strings = re.search(
            r'<template id="explorer-3d-strings-template">(.*?)</template>',
            html,
            re.DOTALL,
        )
        assert strings is not None
        body = strings.group(1)
        for key, text in (
            ("why-zoom", "Zoom in to see 3D"),
            ("why-device", "3D is not available on this device"),
            ("zoom-floor", "3D stops here. Switch to 2D to zoom out."),
            ("slow-prompt", "3D is running slowly here"),
            ("switch-2d", "Switch to 2D"),
            ("keep-3d", "Keep 3D"),
            ("left-webgl", "The map's graphics reset, so it is flat again."),
        ):
            assert f'data-string="{key}">{text}</span>' in body, key

    def test_the_csp_lets_the_elevation_tiles_in(self, explorer: Client) -> None:
        """The DEM origin is in connect-src on the explorer's page."""
        response = explorer.get("/")

        assert django_settings.MAP_3D_DEM_TILE_ORIGIN in _csp_sources(
            response, "connect-src"
        )

    @override_flag("map_3d", active=False)
    def test_the_result_has_the_switch_and_the_compass(
        self, explorer: Client, settings: Settings
    ) -> None:
        """An anonymous visitor's result has the switch, the compass and the toast."""
        settings.MAP_3D_DEM_TILE_URL = "https://tiles.example/dem/{z}/{x}/{y}.webp"
        html = _post(explorer, {"gpx": _file()}).content.decode()

        controls = re.search(
            r"<div[^>]*data-explorer-map-controls[^>]*>(.*?)</div>\s*<div[^>]*data-explorer-profile",
            html,
            re.DOTALL,
        )
        assert controls is not None
        assert re.search(r"<div[^>]*data-explorer-map-controls[^>]*\bhidden\b", html)
        body = controls.group(1)
        assert 'id="map-view-toggle"' in body
        assert 'data-dem-tile-url="https://tiles.example/dem/{z}/{x}/{y}.webp"' in body
        assert 'aria-pressed="false"' in body
        assert 'class="map-control-group"' in body
        assert 'id="map-compass"' in body
        assert 'id="explorer-3d-toast"' in html
        # The toast is included ``only``: the result's own CTA label must
        # not leak into it as a second "Open Snowdesk's map" button.
        toast = re.search(r'<div[^>]*id="explorer-3d-toast".*?</div>', html, re.DOTALL)
        assert toast is not None
        assert "Open Snowdesk" not in toast.group(0)
        assert 'data-action="reload"' not in toast.group(0)
        assert html.index("data-explorer-map-controls") > html.index(
            "data-explorer-map"
        )

    def test_a_failed_upload_has_no_switch(self, explorer: Client) -> None:
        """An error fragment draws no map, so no switch either."""
        html = _post(explorer).content.decode()

        assert 'id="map-view-toggle"' not in html
        assert 'id="map-compass"' not in html


OPEN_URL = "/open-in-snowdesk/"


@pytest.mark.django_db
class TestOpenInSnowdesk:
    """SNOW-1542: the CTA carries the file's track over to Snowdesk's map."""

    def test_stashes_the_track_and_redirects_to_the_map(self, explorer: Client) -> None:
        """A 302 to /map/?route_upload=1, the parsed track in the session."""
        response = explorer.post(OPEN_URL, {"gpx": _file("timed_track.gpx")})

        assert response.status_code == 302
        assert response["Location"] == "https://snowdesk.info/map/?route_upload=1"
        upload = pending_upload(explorer.session)
        assert upload is not None
        assert upload.source_filename == "timed_track.gpx"
        assert upload.parsed == parse_gpx((_FIXTURES / "timed_track.gpx").read_bytes())

    def test_snowdesk_draws_it_from_the_same_session(self, explorer: Client) -> None:
        """The session the explorer wrote is the one Snowdesk's layer reads.

        One test client, one cookie jar, as SNOW-1541's shared cookie makes
        it for the two hosts.
        """
        explorer.post(OPEN_URL, {"gpx": _file()})

        response = explorer.get("/routes/routes.geojson", HTTP_HOST="testserver")

        assert response.status_code == 200
        (feature,) = response.json()["features"]
        assert feature["properties"]["upload"] is True

    def test_writes_nothing_to_an_account(self, explorer: Client) -> None:
        """Carrying a route over saves nothing until Save is pressed."""
        explorer.post(OPEN_URL, {"gpx": _file()})

        assert not Route.objects.exists()

    def test_a_second_route_replaces_the_first(self, explorer: Client) -> None:
        """One pending upload per session: the newest."""
        explorer.post(OPEN_URL, {"gpx": _file("single_track.gpx")})
        explorer.post(OPEN_URL, {"gpx": _file("timed_track.gpx")})

        upload = pending_upload(explorer.session)
        assert upload is not None
        assert upload.source_filename == "timed_track.gpx"

    def test_sends_the_cta_goal(self, explorer: Client) -> None:
        """``explorer.cta_clicked`` goes to the explorer's fivebar site."""
        with patch(_SEND) as send:
            explorer.post(OPEN_URL, {"gpx": _file()})

        send.assert_called_once()
        assert send.call_args.args[0] == "explorer.cta_clicked"
        assert send.call_args.kwargs["domain"] == "gpx.snowdesk.info"

    def test_a_bad_file_is_a_400_page_and_stashes_nothing(
        self, explorer: Client
    ) -> None:
        """The landing page, its message in the result area, no entry."""
        with patch(_SEND) as send:
            response = explorer.post(OPEN_URL, {"gpx": _file("malformed.gpx")})

        assert response.status_code == 400
        html = response.content.decode()
        assert _BAD_FILE.replace("'", "&#x27;") in html
        assert 'data-testid="explorer-error"' in html
        assert 'data-testid="explorer-drop-zone"' in html
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session
        send.assert_not_called()

    def test_no_file_is_a_400(self, explorer: Client) -> None:
        """A submit with nothing on the input."""
        response = explorer.post(OPEN_URL, {})

        assert response.status_code == 400
        assert _NO_FILE in response.content.decode()
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session

    def test_an_oversized_file_is_a_413_unparsed(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The size cap is checked before the parser sees a byte."""
        settings.EXPLORER_UPLOAD_MAX_BYTES = 1024 * 1024
        big = SimpleUploadedFile("big.gpx", b"x" * (1024 * 1024 + 1))
        with patch("apps.explorer.views.parse_gpx") as parse:
            response = explorer.post(OPEN_URL, {"gpx": big})

        assert response.status_code == 413
        assert "That file is larger than 1 MB." in response.content.decode()
        parse.assert_not_called()
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session

    def test_the_ip_rate_limit_is_a_429(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The eleventh hand-off in a minute from one IP is refused."""
        settings.RATELIMIT_ENABLE = True
        with freeze_time("2026-11-21 12:00:30+00:00"):
            for _ in range(10):
                assert explorer.post(OPEN_URL, {}).status_code == 400

            response = explorer.post(OPEN_URL, {"gpx": _file()})

        assert response.status_code == 429
        assert "Too many files at once." in response.content.decode()
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session

    def test_get_is_not_allowed(self, explorer: Client) -> None:
        """Carrying a route over is a POST."""
        assert explorer.get(OPEN_URL).status_code == 405

    def test_a_plain_analyse_stashes_nothing(self, explorer: Client) -> None:
        """The explorer keeps nothing because a file was analysed."""
        response = _post(explorer, {"gpx": _file()})

        assert response.status_code == 200
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session


@pytest.mark.django_db
class TestGoToSnowdesk:
    """``/go/map/`` counts the click and goes on to Snowdesk's map."""

    def test_redirects_to_snowdesks_map(self, explorer: Client) -> None:
        """A 302 to https://snowdesk.info/map/."""
        response = explorer.get("/go/map/")

        assert response.status_code == 302
        assert response["Location"] == "https://snowdesk.info/map/"

    def test_sends_the_cta_goal_to_the_explorer_site(self, explorer: Client) -> None:
        """``explorer.cta_clicked`` goes to EXPLORER_FIVEBAR_DOMAIN."""
        with patch(_SEND) as send:
            explorer.get("/go/map/")

        send.assert_called_once()
        assert send.call_args.args[0] == "explorer.cta_clicked"
        assert send.call_args.kwargs["domain"] == "gpx.snowdesk.info"

    def test_a_prefetch_is_not_counted(self, explorer: Client) -> None:
        """A speculative request is redirected without a goal."""
        send: MagicMock
        with patch(_SEND) as send:
            response = explorer.get("/go/map/", HTTP_SEC_PURPOSE="prefetch")

        assert response.status_code == 302
        send.assert_not_called()


EXAMPLE_URL = "/example/verbier-ski-day.gpx"


def _download(client: Client, method: str = "get", **extra: str) -> tuple[Any, bytes]:
    """Fetch the example file, read it and close the response.

    The file is a streamed ``FileResponse``. Django resets the host-routed
    URL conf only when a streamed response is closed, so a test that left
    one open would hand the explorer's URL conf to the next test on its
    worker.
    """
    response = getattr(client, method)(EXAMPLE_URL, **extra)
    body = (
        b"".join(response.streaming_content) if response.streaming else response.content
    )
    response.close()
    return response, body


def _verbier_file() -> SimpleUploadedFile:
    """Return the canonical lift-served day as an upload."""
    return SimpleUploadedFile("verbier.gpx", views.EXAMPLE_GPX.read_bytes())


def _payload(html: str) -> dict[str, Any]:
    """Return a result's json_script payload."""
    script = re.search(
        r'<script id="explorer-payload" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert script is not None
    payload: dict[str, Any] = json.loads(script.group(1))
    return payload


@pytest.mark.django_db
class TestDayHeader:
    """The day at the top of the result (Hugo's mockup, 23 Nov 2026)."""

    def test_a_recorded_day_takes_its_title_from_the_file(
        self, explorer: Client
    ) -> None:
        """The track's own name, then its date, distance and time."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        analysis = analyse_gpx(views.EXAMPLE_GPX.read_bytes())

        assert analysis.name
        assert _route_name(html) == analysis.name
        assert "A day in" not in html
        figures = re.search(
            r'data-testid="explorer-figures">(.*?)</p>', html, re.DOTALL
        )
        assert figures is not None
        assert " ".join(figures.group(1).split()) == "13 March 2026 · 35.1 km · 7h 42m"

    def test_a_track_with_no_name_takes_the_files_name(self, explorer: Client) -> None:
        """No track name: the uploaded file's name, without its extension."""
        body = re.sub(rb"<name>.*?</name>", b"", _verbier_file().read(), flags=re.S)
        upload = SimpleUploadedFile("bruson-tuesday.gpx", body)

        html = _post(explorer, {"gpx": upload}).content.decode()

        assert _route_name(html) == "bruson-tuesday"

    def test_the_day_key_counts_each_kind_with_height_and_speed(
        self, explorer: Client
    ) -> None:
        """A dot, a count, a height and a speed per kind, as on the map."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        key = {
            kind: re.sub(
                r"\s+", " ", re.sub(r"<[^>]+>", "", _without_popovers(text))
            ).strip()
            for kind, text in re.findall(
                r'data-testid="explorer-key-(\w+)">(.*?)</li>', html, re.DOTALL
            )
        }
        expected = {}
        for entry in analyse_gpx(views.EXAMPLE_GPX.read_bytes()).key:
            unit = "m/h" if entry["kind"] == "climb" else "km/h"
            speed = "" if entry["speed"] is None else f" · {entry['speed']:,.0f} {unit}"
            munter = "" if entry["munter"] is None else f" · M{entry['munter']:g}"
            expected[entry["kind"]] = (
                f"{entry['count']} {entry['kind']}s {entry['height_m']:,} m{speed}{munter}"
            )
        assert key == expected
        assert set(key) == {"lift", "climb", "descent"}
        assert key["lift"].endswith(" m")
        assert "bg-route-lift" in html
        assert "bg-route-rail-climb" in html
        assert "bg-route-rail-descent" in html

    def test_a_result_offers_start_again(self, explorer: Client) -> None:
        """Start again, beside the title, takes the page back to empty."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-action="start-again"' in html
        assert "Start again" in html

    def test_an_untimed_file_has_no_date_time_or_lifts(self, explorer: Client) -> None:
        """A plan, not a day: its distance alone, and no lifts in its key."""
        html = _post(explorer, {"gpx": _file()}).content.decode()

        figures = re.search(
            r'data-testid="explorer-figures">(.*?)</p>', html, re.DOTALL
        )
        assert figures is not None
        assert re.fullmatch(r"[\d.]+ km", " ".join(figures.group(1).split()))
        assert 'data-testid="explorer-key-lift"' not in html


@pytest.mark.django_db
class TestTimeline:
    """The day's moving time and stops, with Play (Hugo, 23 Nov 2026)."""

    def test_a_recorded_day_draws_its_timeline_and_stops(
        self, explorer: Client
    ) -> None:
        """The bar, Play, the elapsed readout and a card per stop."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        payload = _payload(html)

        assert 'data-testid="explorer-timeline"' in html
        assert 'data-action="play"' in html
        elapsed = re.search(r'data-testid="explorer-elapsed"[^>]*>(.*?)<', html)
        assert elapsed is not None
        total_s = payload["timeline"]["total_s"]
        assert total_s // 60 == 7 * 60 + 42
        assert elapsed.group(1) == "00h00m / 07h42m"
        stops = [
            i
            for i, b in enumerate(payload["timeline"]["blocks"])
            if b["kind"] == "stop"
        ]
        cards = [int(i) for i in re.findall(r'data-stop-card="(\d+)"', html)]
        assert cards == stops
        stopped = re.search(
            r'data-testid="explorer-stopped"[^>]*>(.*?)</', html, re.DOTALL
        )
        assert stopped is not None
        assert " ".join(stopped.group(1).split()).startswith(f"Skip {len(stops)} stops")

    def test_the_leader_band_then_the_bar_then_play(self, explorer: Client) -> None:
        """Profile, leader band, bar and ticks, and Play under them all.

        Hugo, 23 Nov 2026: Play moved below the timeline, and no rule
        between the profile and the timeline, which the band crosses.
        """
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        order = [
            html.index('data-testid="explorer-profile"'),
            html.index('data-testid="explorer-leader"'),
            html.index("data-explorer-timeline-bar"),
            html.index("data-explorer-timeline-ticks"),
            html.index('data-action="play"'),
        ]
        assert order == sorted(order)
        timeline = re.search(r"<div[^>]*data-explorer-timeline[\s>][^>]*>", html)
        assert timeline is not None
        assert "border-t" not in timeline.group(0)

    def test_a_stop_card_reads_its_length_and_clock(self, explorer: Client) -> None:
        """'Stop · 46 min' over '17:10 to 17:56', in Alps time."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        titles = [
            " ".join(t.split())
            for t in re.findall(
                r'data-testid="explorer-stop-title"\s*>(.*?)</span>', html, re.DOTALL
            )
        ]
        metas = [
            _words(m)
            for m in re.findall(
                r'data-testid="explorer-stop-meta"\s*>(.*?)</p>', html, re.DOTALL
            )
        ]
        assert "Stop · 46 min" in titles
        assert "17:10 to 17:56" in metas

    def test_an_untimed_file_has_no_timeline(self, explorer: Client) -> None:
        """No times, no timeline and no Play."""
        html = _post(explorer, {"gpx": _file()}).content.decode()

        assert 'data-testid="explorer-timeline"' not in html
        assert 'data-action="play"' not in html
        assert 'data-action="skip-stops"' not in html
        assert _payload(html)["timeline"] is None


@pytest.mark.django_db
class TestLegCards:
    """The leg under the profile (Hugo's mockup, 23 Nov 2026)."""

    def test_every_leg_has_a_hidden_card_indexed_into_the_payload(
        self, explorer: Client
    ) -> None:
        """One card per leg: the payload's breakdown holds legs only."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        payload = _payload(html)

        indices = [int(i) for i in re.findall(r'data-leg-card="(\d+)"', html)]
        assert indices == list(range(len(payload["breakdown"])))
        assert all(row["kind"] != "stop" for row in payload["breakdown"])
        cards = re.findall(r'<div[^>]*data-leg-card="\d+"[^>]*>', html)
        assert all(" hidden" in card for card in cards)
        assert 'data-testid="explorer-leg-hint"' in html

    def test_the_first_descent_reads_as_the_mockup(self, explorer: Client) -> None:
        """The card reads 'Leg 1 · Descent · 472 m' over 'km · time · km/h · M'."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        row = analyse_gpx(views.EXAMPLE_GPX.read_bytes()).breakdown[0]

        card = re.search(
            r'data-leg-card="0"(.*?)data-action="clear-leg"', html, re.DOTALL
        )
        assert card is not None
        title = re.search(
            r'data-testid="explorer-leg-title"\s*>(.*?)</span>',
            card.group(1),
            re.DOTALL,
        )
        meta = re.search(
            r'data-testid="explorer-leg-meta"\s*>(.*?)</p>', card.group(1), re.DOTALL
        )
        assert title is not None and meta is not None
        assert " ".join(title.group(1).split()) == (
            f"Leg 1 · Descent · {round(row['descent_m']):,} m"
        )
        assert re.fullmatch(
            rf"{row['distance_km']} km · \d+ min · {row['speed']:.0f} km/h"
            rf" · M{row['munter']:g}",
            _words(_without_popovers(meta.group(1))),
        )

    def test_a_lift_reads_its_gain_and_ride(self, explorer: Client) -> None:
        """A lift: its number, the height it gained, its distance and ride."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        analysis = analyse_gpx(views.EXAMPLE_GPX.read_bytes())
        index, row = next((i, r) for i, r in analysis.legs if r["kind"] == "lift")

        card = re.search(
            rf'data-leg-card="{index}"(.*?)data-action="clear-leg"', html, re.DOTALL
        )
        assert card is not None
        text = " ".join(re.sub(r"<[^>]+>", " ", card.group(1)).split())
        assert f"Leg {row['number']} · Lift · {round(row['ascent_m']):,} m" in text
        assert "km/h" not in text and "m/h" not in text

    def test_a_lift_ridden_down_reads_its_drop(self, explorer: Client) -> None:
        """SNOW-1559: 'Leg N · Lift · H m down' over its distance and ride alone."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        analysis = analyse_gpx(views.EXAMPLE_GPX.read_bytes())
        index, row = next(
            (i, r)
            for i, r in analysis.legs
            if r["kind"] == "lift" and r["descent_m"] > r["ascent_m"]
        )

        card = re.search(
            rf'data-leg-card="{index}"(.*?)data-action="clear-leg"', html, re.DOTALL
        )
        assert card is not None
        title = re.search(
            r'data-testid="explorer-leg-title"\s*>(.*?)</span>',
            card.group(1),
            re.DOTALL,
        )
        meta = re.search(
            r'data-testid="explorer-leg-meta"\s*>(.*?)</p>', card.group(1), re.DOTALL
        )
        assert title is not None and meta is not None
        assert " ".join(title.group(1).split()) == (
            f"Leg {row['number']} · Lift · {round(row['descent_m']):,} m down"
        )
        assert re.fullmatch(
            rf"{row['distance_km']} km · (\d+ min|\d+h \d+m)",
            _words(meta.group(1)),
        )

    def test_a_leg_with_length_but_no_time_shows_its_distance_alone(self) -> None:
        """A climb walked inside a pause has no moving time: no "0 min"."""
        html = render_to_string(
            "explorer/partials/_leg_card.html",
            {
                "index": 2,
                "row": {
                    "kind": "climb",
                    "number": 3,
                    "ascent_m": 94.0,
                    "descent_m": 0.0,
                    "distance_km": 0.7,
                    "moving_hm": None,
                    "duration_hm": None,
                    "speed": None,
                },
            },
        )

        meta = re.search(
            r'data-testid="explorer-leg-meta"\s*>(.*?)</p>', html, re.DOTALL
        )
        assert meta is not None
        assert _words(meta.group(1)) == "0.7 km"

    def test_an_untimed_file_has_climbs_and_descents_only(
        self, explorer: Client
    ) -> None:
        """No times: climbs and descents, and their distance alone."""
        html = _post(explorer, {"gpx": _file()}).content.decode()

        titles = re.findall(
            r'data-testid="explorer-leg-title"\s*>\s*Leg \d+ · (\w+)', html
        )
        assert titles and set(titles) <= {"Climb", "Descent"}
        strip = html.split("data-explorer-legs", 1)[1].split("explorer-profile")[0]
        assert " min" not in _words(strip)

    def test_the_lift_drawing_loads_before_the_profile(self, explorer: Client) -> None:
        """route_lifts_core.js is read by the profile and the drawing."""
        html = explorer.get("/").content.decode()

        lifts = html.index("js/route_lifts_core.js")
        assert lifts < html.index("js/route_drawing_core.js")
        assert lifts < html.index("js/route_profile.js")

    def test_the_cursor_modules_are_no_longer_loaded(self, explorer: Client) -> None:
        """The profile selects legs, so it places no point on the line."""
        html = explorer.get("/").content.decode()

        assert "js/route_cursor_core.js" not in html
        assert "js/route_cursor_map_core.js" not in html


def _assert_hints_pair_up(html: str) -> None:
    """Assert every Munter hint's popover id is on the page exactly once."""
    ids = re.findall(r'\bid="([^"]+)"', html)
    targets = re.findall(r'popovertarget="(munter-[^"]+)"', html)
    assert targets
    assert len(targets) == len(set(targets))
    for target in targets:
        assert ids.count(target) == 1, target


@pytest.mark.django_db
class TestMunterHints:
    """SNOW-1649: every Munter rate is a hint, read over leg time."""

    def test_the_day_key_and_every_leg_card_carry_a_hint(
        self, explorer: Client
    ) -> None:
        """Climbs and descents in the key, and each leg with a rate."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        analysis = analyse_gpx(views.EXAMPLE_GPX.read_bytes())

        assert 'popovertarget="munter-day-climb"' in html
        assert 'popovertarget="munter-day-descent"' in html
        assert 'popovertarget="munter-day-lift"' not in html
        with_rate = [i for i, row in analysis.legs if row["munter"] is not None]
        assert len(with_rate) > 3
        for index in with_rate:
            assert f'popovertarget="munter-leg-{index}"' in html
        _assert_hints_pair_up(html)

    def test_a_hint_explains_munter_and_links_to_help_on_the_main_site(
        self, explorer: Client
    ) -> None:
        """The popover defines a unit and links to the Help topic."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        popover = re.search(
            r'<span\s+popover\s+id="munter-day-climb"(.*?)</span>', html, re.DOTALL
        )
        assert popover is not None
        assert "One unit is 1 km along, or 100 m up or down." in popover.group(1)
        assert 'href="https://snowdesk.info/help/#help-topic-munter"' in popover.group(
            1
        )
        assert "How Munter works" in popover.group(1)
        assert 'class="glossary-term"' in html

    def test_a_climb_card_shows_its_leg_time(self, explorer: Client) -> None:
        """Leg time, not moving time: breathers in, the stop at the top out."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        analysis = analyse_gpx(views.EXAMPLE_GPX.read_bytes())
        index, row = next(
            (i, r)
            for i, r in analysis.legs
            if r["kind"] == "climb" and r["leg_hm"] != r["moving_hm"] and r["stop_s"]
        )

        card = re.search(
            rf'data-leg-card="{index}"(.*?)data-action="clear-leg"', html, re.DOTALL
        )
        assert card is not None
        text = _words(_without_popovers(card.group(1)))
        leg_time = f"{int(row['leg_hm']['minutes'])} min"
        assert leg_time in text
        assert f"{int(row['moving_hm']['minutes'])} min" not in text
        assert row["leg_s"] < row["duration_s"]


@pytest.mark.django_db
class TestExample:
    """SNOW-1555: "No file? Download a day in Verbier", saved to upload."""

    def test_the_landing_offers_the_download(self, explorer: Client) -> None:
        """A plain download link to the example file, not an htmx post."""
        html = explorer.get("/").content.decode()

        link = re.search(r"<a([^>]*)data-explorer-example", html, re.DOTALL)
        assert link is not None
        assert f'href="{EXAMPLE_URL}"' in link.group(1)
        assert " download " in f"{link.group(1)} "
        assert "hx-post" not in link.group(1)
        assert "Download a day in Verbier" in html
        assert "then drop it above." in html

    def test_downloads_the_verbier_day(self, explorer: Client) -> None:
        """An attachment named for the disk, holding the recording."""
        response, body = _download(explorer)

        assert response.status_code == 200
        assert response["Content-Type"] == "application/gpx+xml"
        assert (
            response["Content-Disposition"]
            == 'attachment; filename="verbier-ski-day.gpx"'
        )
        assert body == views.EXAMPLE_GPX.read_bytes()

    def test_the_downloaded_file_uploads(self, explorer: Client) -> None:
        """Dropped back on the page, the file draws as any upload does."""
        _, body = _download(explorer)
        upload = SimpleUploadedFile("verbier-ski-day.gpx", body)
        html = _post(explorer, {"gpx": upload}).content.decode()

        for marker in _RESULT_MARKERS:
            assert marker in html
        assert 'data-testid="explorer-key-lift"' in html
        assert 'formaction="/open-in-snowdesk/"' in html

    def test_sends_the_example_opened_goal(self, explorer: Client) -> None:
        """``explorer.example_opened`` goes to the explorer's fivebar site."""
        with patch(_SEND) as send:
            _download(explorer)

        send.assert_called_once()
        assert send.call_args.args[0] == "explorer.example_opened"
        assert send.call_args.kwargs["domain"] == "gpx.snowdesk.info"

    def test_a_prefetch_or_head_is_not_counted(self, explorer: Client) -> None:
        """Only a real GET is the goal."""
        with patch(_SEND) as send:
            _download(explorer, HTTP_SEC_PURPOSE="prefetch")
            _download(explorer, "head")

        send.assert_not_called()

    def test_a_post_is_refused(self, explorer: Client) -> None:
        """``require_safe``: the file is fetched, never posted."""
        assert explorer.post(EXAMPLE_URL).status_code == 405

    def test_the_old_fragment_is_gone(self, explorer: Client) -> None:
        """SNOW-1545's partials/example/ no longer answers."""
        response = explorer.post("/partials/example/", HTTP_HX_REQUEST="true")

        assert response.status_code == 404

    def test_example_param_no_longer_short_circuits(self, explorer: Client) -> None:
        """``?example=1`` with no file is a missing file, like any other."""
        response = explorer.post(f"{OPEN_URL}?example=1")

        assert response.status_code == 400
        assert pending_upload(explorer.session) is None


@pytest.mark.django_db
class TestMinLegControl:
    """Staff tune the smallest leg live (Hugo, 23 Nov 2026)."""

    def _legs(self, html: str) -> int:
        """Return how many legs the result's payload carries."""
        return len(_payload(html)["breakdown"])

    def test_staff_see_the_control_at_the_default(
        self, explorer: Client, settings: Settings
    ) -> None:
        """'Smallest leg' at the setting's height, with the leg count."""
        settings.EXPLORER_MIN_LEG_HEIGHT_M = 25.0
        explorer.force_login(UserFactory.create(is_staff=True))

        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-explorer-min-leg="25"' in html
        value = re.search(
            r'data-testid="explorer-min-leg-value"\s*>(.*?)</span>', html, re.DOTALL
        )
        assert value is not None
        assert " ".join(value.group(1).split()) == "25 m"
        count = re.search(
            r'data-testid="explorer-min-leg-count">(.*?)</span>', html, re.DOTALL
        )
        assert count is not None
        assert " ".join(count.group(1).split()) == f"{self._legs(html)} legs"

    def test_a_step_shows_the_result_recalculating(self, explorer: Client) -> None:
        """A bar over the map, the result faded, and "Recalculating…".

        Hugo, 23 Nov 2026: a re-split needs something to show it is
        working. explorer.js marks the page busy for the request.
        """
        explorer.force_login(UserFactory.create(is_staff=True))

        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-testid="explorer-result-busy"' in html
        for hook in ("explorer-map", "explorer-profile", "explorer-timeline"):
            tag = re.search(rf'<div[^>]*data-testid="{hook}"', html)
            assert tag is not None
            assert "data-explorer-dims" in tag.group(0), hook
        busy = re.search(
            r'data-testid="explorer-min-leg-busy"\s*>(.*?)</span>', html, re.DOTALL
        )
        assert busy is not None
        assert busy.group(1).strip() == "Recalculating…"

    def test_a_visitor_sees_no_control(self, explorer: Client) -> None:
        """Signed out, the result has no control."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-testid="explorer-min-leg"' not in html

    def test_a_signed_in_non_staff_user_sees_no_control(self, explorer: Client) -> None:
        """A Snowdesk account that is not staff gets the visitor's page."""
        explorer.force_login(UserFactory.create(is_staff=False))

        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-testid="explorer-min-leg"' not in html

    def test_staff_re_split_the_file_with_their_height(self, explorer: Client) -> None:
        """A larger smallest leg joins more legs, and the control shows it."""
        explorer.force_login(UserFactory.create(is_staff=True))
        default = self._legs(_post(explorer, {"gpx": _verbier_file()}).content.decode())

        html = _post(
            explorer, {"gpx": _verbier_file(), "min_leg_m": "200"}
        ).content.decode()

        assert self._legs(html) < default
        assert 'data-explorer-min-leg="200"' in html

    @pytest.mark.parametrize("value", ["abc", "-5", "501", ""])
    def test_a_bad_height_falls_back_to_the_setting(
        self, explorer: Client, settings: Settings, value: str
    ) -> None:
        """Not a number from 0 to 500: the setting's height."""
        settings.EXPLORER_MIN_LEG_HEIGHT_M = 25.0
        explorer.force_login(UserFactory.create(is_staff=True))

        html = _post(
            explorer, {"gpx": _verbier_file(), "min_leg_m": value}
        ).content.decode()

        assert 'data-explorer-min-leg="25"' in html

    def test_a_visitors_height_is_ignored(self, explorer: Client) -> None:
        """Only staff can change the split."""
        default = self._legs(_post(explorer, {"gpx": _verbier_file()}).content.decode())

        html = _post(
            explorer, {"gpx": _verbier_file(), "min_leg_m": "200"}
        ).content.decode()

        assert self._legs(html) == default

    def test_staff_are_not_rate_limited(self, explorer: Client) -> None:
        """Stepping the control re-posts the file; ten a minute would stop it."""
        explorer.force_login(UserFactory.create(is_staff=True))

        statuses = [
            _post(explorer, {"gpx": _file(), "min_leg_m": str(5 * i)}).status_code
            for i in range(12)
        ]

        assert statuses == [200] * 12

    def test_the_drop_zone_form_carries_the_field(self, explorer: Client) -> None:
        """The landing's form has the hidden field the control fills in."""
        html = explorer.get("/").content.decode()

        assert 'name="min_leg_m"' in html


DOWNLOAD_URL = "/download/"


def _verbier_window(*, start_legs: int = 0, end_legs: int = 0) -> dict[str, str]:
    """Return the trim fields the page posts for the Verbier day.

    The window the page's ``trimWindow`` works out: from the first block of
    the first leg kept to the end of the last block of the last leg kept,
    counted from the payload's ``started_at``.

    Args:
        start_legs: Legs taken off the start.
        end_legs: Legs taken off the end.

    Returns:
        The four ``trim_*`` fields.

    """
    payload = analyse_gpx(views.EXAMPLE_GPX.read_bytes()).payload
    started_at = datetime.fromisoformat(payload["started_at"])
    blocks = payload["timeline"]["blocks"]
    last_leg = len(payload["breakdown"]) - 1 - end_legs
    first = next(b for b in blocks if b["leg"] == start_legs)
    last = [b for b in blocks if b["leg"] == last_leg][-1]
    start = started_at + timedelta(seconds=first["start_s"])
    end = started_at + timedelta(seconds=last["start_s"] + last["duration_s"])
    return {
        "trim_from": start.isoformat(),
        "trim_to": end.isoformat(),
        "trim_start_legs": str(start_legs),
        "trim_end_legs": str(end_legs),
    }


def _words(fragment: str) -> str:
    """Return a leg card fragment's words, tags dropped, as the line reads.

    The meta's leading "·" joins it to the title on one line; it is
    dropped here, as it is on a phone's second line.
    """
    text = " ".join(re.sub(r"<[^>]+>", " ", fragment).split())
    return text.removeprefix("· ")


def _without_popovers(fragment: str) -> str:
    """Return a fragment with each hint's popover dropped (SNOW-1649).

    The popover is in the markup but not in the line: it shows only when
    its term is tapped.
    """
    return re.sub(r"<span\s+popover\b.*?</span>", "", fragment, flags=re.DOTALL)


def _leg_cards(html: str) -> list[str]:
    """Return each leg card's markup, in order."""
    return re.findall(
        r'(<div\s+class="[^"]*"\s+data-leg-card=.*?data-action="clear-leg")',
        html,
        re.DOTALL,
    )


def _cta(html: str) -> str:
    """Return the result's actions row."""
    cta = re.search(r'data-testid="explorer-cta"\s*>(.*?)</div>', html, re.DOTALL)
    assert cta is not None
    return cta.group(1)


@pytest.mark.django_db
class TestTrim:
    """SNOW-1560: legs trimmed from the ends, undone and downloaded."""

    def test_the_drop_zone_form_carries_the_trim_fields(self, explorer: Client) -> None:
        """Four hidden fields travel with every post of the file."""
        html = explorer.get("/").content.decode()

        for name in ("trim_from", "trim_to", "trim_start_legs", "trim_end_legs"):
            assert re.search(rf'<input\s+type="hidden"\s+name="{name}"', html)

    def test_the_ends_offer_this_leg_and_all_others(self, explorer: Client) -> None:
        """The first and last legs: Delete this leg, Delete all other legs."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        cards = _leg_cards(html)
        count = len(_payload(html)["breakdown"])
        assert len(cards) == count > 2
        for index, card in ((0, cards[0]), (count - 1, cards[-1])):
            assert re.findall(r'data-trim="(\w+)"', card) == ["self", "others"]
            assert f'data-leg="{index}"' in card
            assert "Delete this leg" in card
            assert "Delete all other legs" in card
            assert "Delete previous legs" not in card
            others = re.search(r'data-trim="others".*?</button>', card, re.DOTALL)
            assert others is not None
            assert _words(others.group(0)).endswith(
                f"Delete all other legs {count - 1}"
            )

    def test_a_middle_leg_offers_previous_and_subsequent(
        self, explorer: Client
    ) -> None:
        """A middle leg can be isolated: its menu counts what each removes."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        cards = _leg_cards(html)
        count = len(cards)
        for index, card in enumerate(cards[1:-1], start=1):
            assert re.findall(r'data-trim="(\w+)"', card) == ["before", "after"]
            before = re.search(r'data-trim="before".*?</button>', card, re.DOTALL)
            after = re.search(r'data-trim="after".*?</button>', card, re.DOTALL)
            assert before is not None and after is not None
            assert _words(before.group(0)).endswith(f"Delete previous legs {index}")
            assert _words(after.group(0)).endswith(
                f"Delete subsequent legs {count - 1 - index}"
            )
            assert "Delete this leg" not in card
        assert "Only the first or last leg can be removed" not in html
        assert "explorer-trim-hint" not in html

    def test_each_leg_menu_has_its_own_ids(self, explorer: Client) -> None:
        """The ⋯ trigger's aria-controls names its own menu."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        menus = re.findall(r'aria-controls="(explorer-leg-menu-\d+)"', html)
        assert len(menus) == len(_leg_cards(html))
        assert len(set(menus)) == len(menus)
        for menu in menus:
            assert f'id="{menu}"' in html

    def test_an_untimed_file_offers_no_edits(self, explorer: Client) -> None:
        """A leg is cut away by its time, so a plan has no ⋯ menu."""
        html = _post(explorer, {"gpx": _file()}).content.decode()

        assert 'data-action="trim-legs"' not in html
        assert "explorer-leg-menu-" not in html

    def test_a_single_leg_card_offers_no_edits(self) -> None:
        """Not trimmable: the card renders with no menu."""
        html = render_to_string(
            "explorer/partials/_leg_card.html",
            {"index": 0, "row": {"kind": "descent", "number": 1}, "first": True},
        )

        assert "trim-legs" not in html
        assert "data-overflow-menu" not in html

    def test_an_untrimmed_result_has_no_undo_and_the_script_download(
        self, explorer: Client
    ) -> None:
        """Nothing trimmed: no line, no Undo, and Download GPX saves in script."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'data-testid="explorer-trimmed"' not in html
        assert 'data-action="undo-trim"' not in html
        assert 'data-action="download-gpx"' in _cta(html)
        assert "/download/" not in _cta(html)

    def test_a_trimmed_upload_draws_the_day_without_its_ends(
        self, explorer: Client
    ) -> None:
        """One leg off each end: two fewer legs, a later start, an earlier end."""
        whole = _payload(_post(explorer, {"gpx": _verbier_file()}).content.decode())

        html = _post(
            explorer,
            {"gpx": _verbier_file(), **_verbier_window(start_legs=1, end_legs=1)},
        ).content.decode()

        trimmed = _payload(html)
        assert len(trimmed["breakdown"]) == len(whole["breakdown"]) - 2
        assert trimmed["started_at"] > whole["started_at"]
        assert trimmed["timeline"]["total_s"] < whole["timeline"]["total_s"]

    def test_a_staff_re_split_keeps_the_trim(self, explorer: Client) -> None:
        """Staff's smallest leg and the window, both applied to one post."""
        explorer.force_login(UserFactory.create(is_staff=True))
        window = _verbier_window(start_legs=1)
        trimmed = _payload(
            _post(explorer, {"gpx": _verbier_file(), **window}).content.decode()
        )

        html = _post(
            explorer, {"gpx": _verbier_file(), **window, "min_leg_m": "200"}
        ).content.decode()

        assert 'data-explorer-min-leg="200"' in html
        assert 'data-action="undo-trim"' in html
        resplit = _payload(html)
        assert resplit["started_at"] == trimmed["started_at"]
        assert len(resplit["breakdown"]) < len(trimmed["breakdown"])

    @pytest.mark.parametrize(
        ("start_legs", "end_legs", "expected"),
        [
            (1, 0, "1 leg trimmed from the start"),
            (2, 0, "2 legs trimmed from the start"),
            (0, 1, "1 leg trimmed from the end"),
            (2, 1, "2 legs trimmed from the start · 1 leg trimmed from the end"),
        ],
    )
    def test_the_day_header_says_what_was_trimmed(
        self, explorer: Client, start_legs: int, end_legs: int, expected: str
    ) -> None:
        """Counted from each end, pluralised, with Undo."""
        html = _post(
            explorer,
            {
                "gpx": _verbier_file(),
                **_verbier_window(start_legs=start_legs, end_legs=end_legs),
            },
        ).content.decode()

        line = re.search(
            r'data-testid="explorer-trimmed"\s*>\s*<span>(.*?)</span>', html, re.DOTALL
        )
        assert line is not None
        assert " ".join(line.group(1).split()) == expected
        assert 'data-action="undo-trim"' in html

    def test_a_trimmed_result_downloads_through_the_form(
        self, explorer: Client
    ) -> None:
        """Download trimmed GPX submits the drop zone's form to /download/."""
        html = _post(
            explorer, {"gpx": _verbier_file(), **_verbier_window(start_legs=1)}
        ).content.decode()

        cta = _cta(html)
        download = re.search(
            r'<button\s+type="submit"([^>]*)>\s*Download trimmed GPX', cta
        )
        assert download is not None
        assert 'form="explorer-form"' in download.group(1)
        assert 'formaction="/download/"' in download.group(1)
        assert 'data-action="download-gpx"' not in cta
        assert cta.index("Download trimmed GPX") < cta.index("Open in Snowdesk")

    @pytest.mark.parametrize(
        "fields",
        [
            {"trim_from": "2026-03-13T10:00:00", "trim_to": "2026-03-13T15:00:00"},
            {"trim_from": "not-a-date"},
            {"trim_from": "2026-03-13T15:00:00+00:00"},
            {"trim_start_legs": "-1"},
            {"trim_end_legs": "1000"},
            {"trim_start_legs": "one"},
            {"trim_to": ""},
        ],
    )
    def test_bad_trim_fields_leave_the_file_whole(
        self, explorer: Client, fields: dict[str, str]
    ) -> None:
        """A naive or malformed instant, from after to, or a bad count."""
        whole = _payload(_post(explorer, {"gpx": _verbier_file()}).content.decode())
        posted = {**_verbier_window(start_legs=1), **fields}
        if fields.get("trim_from", "").startswith("2026-03-13T15"):
            posted["trim_to"] = "2026-03-13T10:00:00+00:00"

        html = _post(explorer, {"gpx": _verbier_file(), **posted}).content.decode()

        assert _payload(html)["breakdown"] == whole["breakdown"]
        assert 'data-testid="explorer-trimmed"' not in html

    def test_a_window_that_leaves_no_route_is_a_400(self, explorer: Client) -> None:
        """Under two points left: the file's one clear message."""
        response = _post(
            explorer,
            {
                "gpx": _verbier_file(),
                "trim_from": "2020-01-01T00:00:00+00:00",
                "trim_to": "2020-01-02T00:00:00+00:00",
                "trim_start_legs": "1",
                "trim_end_legs": "0",
            },
        )

        assert response.status_code == 400
        _assert_nothing_drawn(response.content.decode())

    def test_open_in_snowdesk_carries_the_trimmed_route(self, explorer: Client) -> None:
        """The hand-off stashes the day as drawn, without its trimmed ends."""
        window = _verbier_window(start_legs=1, end_legs=1)

        response = explorer.post(OPEN_URL, {"gpx": _verbier_file(), **window})

        assert response.status_code == 302
        upload = pending_upload(explorer.session)
        assert upload is not None
        expected = parse_gpx(
            trim_gpx(
                views.EXAMPLE_GPX.read_bytes(),
                datetime.fromisoformat(window["trim_from"]),
                datetime.fromisoformat(window["trim_to"]),
            )
        )
        assert upload.parsed == expected
        assert upload.source_filename == "verbier.gpx"


@pytest.mark.django_db
class TestDownloadTrimmed:
    """SNOW-1560: /download/ sends the posted file back, trimmed."""

    def test_sends_the_trimmed_file_as_an_attachment(self, explorer: Client) -> None:
        """Named after the file, typed as GPX, starting at the window."""
        window = _verbier_window(start_legs=1)

        response = explorer.post(DOWNLOAD_URL, {"gpx": _verbier_file(), **window})

        assert response.status_code == 200
        assert response["Content-Type"] == "application/gpx+xml"
        assert response["Content-Disposition"] == (
            'attachment; filename="verbier-trimmed.gpx"'
        )
        parsed = parse_gpx(response.content)
        assert parsed.started_at is not None
        assert parsed.started_at >= datetime.fromisoformat(window["trim_from"])
        assert parsed.name == analyse_gpx(views.EXAMPLE_GPX.read_bytes()).name

    @pytest.mark.parametrize("name", ['a"b\r\nX-Evil: y.gpx', "réseau.gpx"])
    def test_a_hostile_or_accented_name_is_one_safe_header(
        self, explorer: Client, name: str
    ) -> None:
        """Quotes, line breaks and accents never break the header."""
        upload = _verbier_file()
        upload.name = name

        response = explorer.post(
            DOWNLOAD_URL, {"gpx": upload, **_verbier_window(start_legs=1)}
        )

        assert response.status_code == 200
        header = response["Content-Disposition"]
        assert "\r" not in header
        assert "\n" not in header
        assert header.startswith("attachment; filename")
        assert "X-Evil" not in response.headers

    def test_a_window_with_no_legs_counted_is_no_trim(self, explorer: Client) -> None:
        """Both counts 0: the file whole, and no trimmed header or label."""
        window = {**_verbier_window(start_legs=1), "trim_start_legs": "0"}

        html = _post(explorer, {"gpx": _verbier_file(), **window}).content.decode()

        assert 'data-action="undo-trim"' not in html
        assert "Download trimmed GPX" not in html

    def test_with_no_window_it_sends_the_file_whole(self, explorer: Client) -> None:
        """Nothing to cut: the same bytes back."""
        response = explorer.post(DOWNLOAD_URL, {"gpx": _verbier_file()})

        assert response.status_code == 200
        assert response.content == views.EXAMPLE_GPX.read_bytes()

    def test_keeps_nothing(self, explorer: Client) -> None:
        """No pending upload, no route."""
        explorer.post(DOWNLOAD_URL, {"gpx": _verbier_file(), **_verbier_window()})

        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session
        assert not Route.objects.exists()

    def test_a_bad_file_is_a_400_page(self, explorer: Client) -> None:
        """The landing page, with the message in its result area."""
        response = explorer.post(DOWNLOAD_URL, {"gpx": _file("malformed.gpx")})

        assert response.status_code == 400
        assert 'data-testid="explorer-error"' in response.content.decode()

    def test_no_file_is_a_400(self, explorer: Client) -> None:
        """A submit with nothing on the input."""
        response = explorer.post(DOWNLOAD_URL, {})

        assert response.status_code == 400
        assert _NO_FILE in response.content.decode()

    def test_an_oversized_file_is_a_413_unparsed(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The size cap is checked before the parser sees a byte."""
        settings.EXPLORER_UPLOAD_MAX_BYTES = 1024 * 1024
        big = SimpleUploadedFile("big.gpx", b"x" * (1024 * 1024 + 1))
        with patch("apps.explorer.views.parse_gpx") as parse:
            response = explorer.post(DOWNLOAD_URL, {"gpx": big})

        assert response.status_code == 413
        parse.assert_not_called()

    def test_the_ip_rate_limit_is_a_429(
        self, explorer: Client, settings: Settings
    ) -> None:
        """The eleventh in a minute from one IP is refused."""
        settings.RATELIMIT_ENABLE = True
        with freeze_time("2026-11-21 12:00:30+00:00"):
            for _ in range(10):
                assert explorer.post(DOWNLOAD_URL, {}).status_code == 400

            response = explorer.post(DOWNLOAD_URL, {"gpx": _file()})

        assert response.status_code == 429

    def test_get_is_not_allowed(self, explorer: Client) -> None:
        """A download of a posted file is a POST."""
        assert explorer.get(DOWNLOAD_URL).status_code == 405


@pytest.mark.django_db
class TestLegStripAndDayFold:
    """Hugo, 24 Nov 2026: the leg strip under the map, the phone's day fold."""

    def test_the_leg_strip_sits_between_the_map_and_the_profile(
        self, explorer: Client
    ) -> None:
        """Map, then the strip, then the profile, in one card."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        map_at = html.index('data-testid="explorer-map"')
        strip_at = html.index('data-testid="explorer-legs"')
        profile_at = html.index('data-testid="explorer-profile"')
        assert map_at < strip_at < profile_at
        strip = re.search(r'<div[^>]*data-testid="explorer-legs"', html, re.DOTALL)
        assert strip is not None
        assert "h-13" in strip.group(0)
        assert "max-sm:data-[open]:h-17" in strip.group(0)

    def test_every_leg_card_has_the_phone_chevron_and_the_desktop_close(
        self, explorer: Client
    ) -> None:
        """The chevron shows on a phone only, the × from sm up."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        for card in _leg_cards(html):
            assert 'data-action="expand-legs"' in card
            assert 'aria-expanded="false"' in card

    def test_the_speed_is_on_the_phone_second_line(self, explorer: Client) -> None:
        """A descent's speed is hidden on a phone until the strip opens."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        speed = re.search(
            r'<span\s+class="([^"]*)"\s+data-testid="explorer-leg-speed"', html
        )
        assert speed is not None
        assert "max-sm:hidden" in speed.group(1)
        assert "max-sm:group-data-[open]/strip:inline" in speed.group(1)

    def test_the_day_folds_with_start_again_inside(self, explorer: Client) -> None:
        """A chevron opens the key and the phone's Start again."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        day = html[
            html.index('data-testid="explorer-day"') : html.index(
                'data-testid="explorer-map"'
            )
        ]
        assert 'data-action="toggle-day"' in day
        assert 'aria-controls="explorer-day-detail"' in day
        detail = day[day.index('id="explorer-day-detail"') :]
        assert 'data-testid="explorer-day-key"' in detail
        assert day.count('data-action="start-again"') == 2
        assert 'data-action="start-again"' in detail

    def test_the_leg_menu_script_loads(self, explorer: Client) -> None:
        """The ⋯ menu's delegated script, before the explorer's own."""
        html = explorer.get("/").content.decode()

        assert html.index("js/overflow_menu.js") < html.index("js/explorer.js")

    def test_the_leader_edges_are_paths(self, explorer: Client) -> None:
        """The band's edges are curves, so paths, not lines."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert html.count('class="explorer-leader-edge"') == 2
        assert '<path class="explorer-leader-edge"' in html


@pytest.mark.django_db
class TestSkipStops:
    """Hugo, 24 Nov 2026: a toggle that squeezes the stops and skips them."""

    def _toggle(self, html: str) -> str:
        """Return the Skip stops button's markup."""
        found = re.search(
            r'<button[^>]*data-action="skip-stops".*?</button>', html, re.DOTALL
        )
        assert found is not None
        return found.group(0)

    def test_the_toggle_sits_after_play_and_starts_off(self, explorer: Client) -> None:
        """One toggle, at the right of the Play row, not pressed."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert html.count('data-action="skip-stops"') == 1
        assert html.index('data-action="play"') < html.index('data-action="skip-stops"')
        toggle = self._toggle(html)
        assert 'type="button"' in toggle
        assert 'aria-pressed="false"' in toggle
        assert "aria-pressed:bg-accent-tint" in toggle

    def test_a_phone_reads_skip_stops_and_a_desktop_names_them(
        self, explorer: Client
    ) -> None:
        """The figures are for a desktop; a phone has room for the words alone."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()
        stops = sum(
            1 for b in _payload(html)["timeline"]["blocks"] if b["kind"] == "stop"
        )

        toggle = self._toggle(html)
        phone = re.search(r'<span class="sm:hidden">(.*?)</span>', toggle, re.DOTALL)
        assert phone is not None
        assert phone.group(1).strip() == "Skip stops"
        desktop = re.search(
            r'<span class="max-sm:hidden"[^>]*>(.*?)</span>', toggle, re.DOTALL
        )
        assert desktop is not None
        assert " ".join(desktop.group(1).split()).startswith(f"Skip {stops} stops ·")

    def test_the_toggle_draws_the_skip_glyph(self, explorer: Client) -> None:
        """Two chevrons pointing on, from includes/_icon_skip.html."""
        html = _post(explorer, {"gpx": _verbier_file()}).content.decode()

        assert 'd="m13 6 6 6-6 6"' in self._toggle(html)


@pytest.mark.django_db
class TestHostRootFiles:
    """SNOW-1564: the explorer host's own robots.txt, sitemap and favicon."""

    def test_robots_lets_crawlers_read_the_page(self, explorer: Client) -> None:
        """robots.txt allows the page, skips the form-only paths, names the sitemap."""
        response = explorer.get("/robots.txt")

        assert response.status_code == 200
        assert response["Content-Type"] == "text/plain; charset=utf-8"
        assert response["Cache-Control"] == "public, max-age=300"
        lines = response.content.decode().splitlines()
        assert "Allow: /" in lines
        for path in (
            "/partials/",
            "/download/",
            "/open-in-snowdesk/",
            "/go/",
            "/csp/",
        ):
            assert f"Disallow: {path}" in lines
        # SNOW-1572: a shared track's page must stay reachable by the
        # unfurlers that preview it; noindex keeps it out of search.
        assert not any(line.startswith("Disallow: /t") for line in lines)
        assert f"Sitemap: http://{_HOST}/sitemap.xml" in lines

    def test_sitemap_lists_the_landing_page(self, explorer: Client) -> None:
        """sitemap.xml is a urlset whose one <loc> is the landing on this host."""
        response = explorer.get("/sitemap.xml")

        assert response.status_code == 200
        assert response["Content-Type"] == "application/xml"
        assert response["Cache-Control"] == "public, max-age=86400"
        root = DefusedET.fromstring(response.content)
        ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
        locs = [loc.text for loc in root.findall("sm:url/sm:loc", ns)]
        assert locs == [f"http://{_HOST}/"]

    def test_favicon_redirects_to_the_pages_icon(self, explorer: Client) -> None:
        """favicon.ico is a cached 302 to the SVG the page names in its <head>."""
        response = explorer.get("/favicon.ico")

        assert response.status_code == 302
        assert response["Location"] == static(
            PWAEnvironmentIdentity.from_settings().favicon
        )
        assert response["Cache-Control"] == "public, max-age=86400"


# ---------------------------------------------------------------------------
# A trip's track, shared (SNOW-1572)
# ---------------------------------------------------------------------------

# What the trip holds that the shared page must never show.
_PRIVATE = (
    "Meet by the secret car park",
    "Bring the spare skins for Marta",
    "Secret Car Park",
    "pat.private@example.com",
    "Participant Pat",
)


def _shared(display_name: str = "Hugo", **trip_fields: Any) -> TrackShare:
    """Return a live share of the Verbier recording, with private details.

    The trip carries a description, trip notes, a named meeting point, a
    participant and an observation, so a test can assert none reaches the
    page.
    """
    account = AccountFactory.create(
        display_name=display_name, user__email="hugo.sharer@example.com"
    )
    fields: dict[str, Any] = {
        "created_by": account.user,
        "name": "Friday on Mont Fort",
        "description": "Meet by the secret car park",
        "notes": "Bring the spare skins for Marta",
        "meeting_point": LocationFactory.create(name="Secret Car Park"),
        **trip_fields,
    }
    trip = verbier_trip(**fields)
    pat = AccountFactory.create(
        display_name="Participant Pat", user__email="pat.private@example.com"
    )
    join_trip(pat.user, trip)
    FieldObservationFactory.create(trip=trip, user=account.user)
    return TrackShareFactory.create(trip=trip, created_by=account.user)


def _track_url(share: TrackShare, suffix: str = "") -> str:
    """Return the shared track's path on the explorer host."""
    return f"/t/{share.token}/{suffix}"


@pytest.mark.django_db
class TestTrackSharePage:
    """GET /t/<token>/: the trip's line, the Explorer's way, for anyone."""

    def test_opens_signed_out_with_the_name_date_and_shared_by(
        self, explorer: Client
    ) -> None:
        """The day header names the trip, its date and the sharer."""
        share = _shared()

        response = explorer.get(_track_url(share))

        assert response.status_code == 200
        html = response.content.decode()
        assert _route_name(html) == "Friday on Mont Fort"
        assert "13 March 2026" in html
        assert 'data-testid="explorer-shared-by"' in html
        assert "Shared by Hugo" in html

    def test_carries_the_legs_key_the_map_and_the_payload(
        self, explorer: Client
    ) -> None:
        """The review, read-only: key, map, legs, timeline and Play."""
        html = explorer.get(_track_url(_shared())).content.decode()

        assert 'data-testid="explorer-day-key"' in html
        assert 'data-testid="explorer-key-lift"' in html
        assert 'id="explorer-payload"' in html
        assert "data-explorer-review" in html
        assert 'data-testid="explorer-legs"' in html
        assert 'data-testid="explorer-timeline"' in html
        assert 'data-action="play"' in html
        assert 'data-action="start-again"' not in html
        assert 'data-action="trim-legs"' not in html

    @override_flag("map_beyond_switzerland_contours", active=True)
    def test_the_map_is_drawn_past_the_swiss_border(
        self, explorer: Client, settings: Settings
    ) -> None:
        """A track outside Switzerland keeps the landing's cross-border map."""
        settings.OPENFREEMAP_STYLE_URL = "https://tiles.example/styles/liberty"
        settings.MAP_3D_DEM_TILE_URL = "https://tiles.example/dem/{z}/{x}/{y}.webp"
        html = explorer.get(_track_url(_shared())).content.decode()

        wrapper = re.search(r"<div[^>]*data-explorer-review[^>]*>", html)
        assert wrapper is not None
        tag = wrapper.group(0)
        assert "data-osm-style-url" in tag
        assert "js/osm_clip_worker.js" in tag
        assert "js/contour_worker.js" in tag
        assert 'data-osm-style-url="https://tiles.example/styles/liberty"' in tag
        assert 'data-dem-tile-url="https://tiles.example/dem/{z}/{x}/{y}.webp"' in tag
        assert html.count("js/map_beyond_switzerland.js") == 1
        assert html.index("js/map_beyond_switzerland.js") < html.index("js/explorer.js")

    def test_shows_nothing_private(self, explorer: Client) -> None:
        """No notes, description, observations, people or meeting point."""
        html = explorer.get(_track_url(_shared())).content.decode()

        for text in _PRIVATE:
            assert text not in html, text
        assert "data-meeting-point" not in html
        assert "hugo.sharer" not in html
        assert "Whumpf" not in html

    def test_never_hands_out_the_trips_uuid(self, explorer: Client) -> None:
        """The uuid keys the participant-only endpoints."""
        share = _shared()

        html = explorer.get(_track_url(share)).content.decode()
        gpx = explorer.get(_track_url(share, "track.gpx")).content.decode()

        assert str(share.trip.uuid) not in html
        assert str(share.trip.uuid) not in gpx

    def test_shared_by_is_left_out_without_a_display_name(
        self, explorer: Client
    ) -> None:
        """No display name, no line: never the email's local part."""
        html = explorer.get(_track_url(_shared(display_name=""))).content.decode()

        assert 'data-testid="explorer-shared-by"' not in html
        assert "Shared by" not in html
        assert "hugo.sharer" not in html

    def test_shared_by_is_left_out_without_an_account(self, explorer: Client) -> None:
        """A user with no Account has no display name."""
        user = UserFactory.create(email="no.account@example.com")
        share = TrackShareFactory.create(
            trip=verbier_trip(created_by=user), created_by=user
        )

        html = explorer.get(_track_url(share)).content.decode()

        assert "Shared by" not in html
        assert "no.account" not in html

    def test_a_revoked_link_says_it_is_no_longer_shared(self, explorer: Client) -> None:
        """410, in the Explorer's shell, with nothing of the track."""
        share = _shared()
        share.revoked_at = django_timezone.now()
        share.save()

        response = explorer.get(_track_url(share))

        assert response.status_code == 410
        html = response.content.decode()
        assert "This track is no longer shared." in html
        assert 'data-testid="explorer-footer"' in html
        assert "Friday on Mont Fort" not in html
        assert 'id="explorer-payload"' not in html

    def test_an_unknown_token_is_not_found(self, explorer: Client) -> None:
        """404, never 410: nothing ever existed there."""
        assert explorer.get("/t/never-minted/").status_code == 404

    def test_a_deleted_trips_link_is_not_found(self, explorer: Client) -> None:
        """The row goes with the trip, so its link is a plain 404."""
        share = _shared()
        token = share.token
        share.trip.delete()

        assert explorer.get(f"/t/{token}/").status_code == 404

    def test_a_trip_whose_line_lost_its_times_is_no_longer_shared(
        self, explorer: Client
    ) -> None:
        """An untimed Upload GPX leaves no track to show."""
        share = _shared()
        Trip.objects.filter(pk=share.trip.pk).update(started_at=None, timing=None)

        assert explorer.get(_track_url(share)).status_code == 410

    def test_previews_as_the_trips_name_and_date(self, explorer: Client) -> None:
        """og:title and og:description, and noindex."""
        html = explorer.get(_track_url(_shared())).content.decode()

        assert '<meta property="og:title" content="Friday on Mont Fort">' in html
        assert (
            '<meta property="og:description" content="Friday on Mont Fort, '
            '13 March 2026">'
        ) in html
        assert '<meta name="robots" content="noindex, nofollow">' in html
        assert f'content="http://{_HOST}/t/' in html

    def test_the_preview_escapes_the_name_once(self, explorer: Client) -> None:
        """&, < and ' are escaped in og:title and og:description, not twice."""
        share = _shared(name="Tom & Jerry's <Col>")

        html = explorer.get(_track_url(share)).content.decode()

        title = re.search(r'<meta property="og:title" content="([^"]*)">', html)
        description = re.search(
            r'<meta property="og:description" content="([^"]*)">', html
        )
        assert title is not None
        assert description is not None
        assert title.group(1) == "Tom &amp; Jerry&#x27;s &lt;Col&gt;"
        assert description.group(1) == (
            "Tom &amp; Jerry&#x27;s &lt;Col&gt;, 13 March 2026"
        )
        assert "&amp;amp;" not in html
        assert "<Col>" not in html

    def test_the_gone_page_is_noindex(self, explorer: Client) -> None:
        """A turned-off link is kept out of search, and has no share card."""
        share = _shared()
        share.revoked_at = django_timezone.now()
        share.save()

        html = explorer.get(_track_url(share)).content.decode()

        assert '<meta name="robots" content="noindex, nofollow">' in html
        assert 'property="og:title"' not in html

    def test_is_never_stored_by_a_cache(self, explorer: Client) -> None:
        """no-store on the page, its download and a dead link."""
        share = _shared()

        assert explorer.get(_track_url(share))["Cache-Control"] == "no-store"
        assert (
            explorer.get(_track_url(share, "track.gpx"))["Cache-Control"] == "no-store"
        )
        share.revoked_at = django_timezone.now()
        share.save()
        assert explorer.get(_track_url(share))["Cache-Control"] == "no-store"

    def test_has_download_gpx_and_save_to_snowdesk(self, explorer: Client) -> None:
        """The two actions, under the review."""
        share = _shared()

        html = explorer.get(_track_url(share)).content.decode()

        assert f'href="/t/{share.token}/track.gpx"' in html
        assert f'action="/t/{share.token}/save/"' in html
        assert "Download GPX" in html
        assert "Save to Snowdesk" in html


@pytest.mark.django_db
class TestTrackShareGpx:
    """GET /t/<token>/track.gpx: the trip's GPX, its times kept."""

    def test_the_download_carries_times(self, explorer: Client) -> None:
        """Every track point has its own <time>."""
        share = _shared()

        response = explorer.get(_track_url(share, "track.gpx"))

        assert response.status_code == 200
        assert response["Content-Type"] == "application/gpx+xml"
        assert response["Content-Disposition"].startswith("attachment")
        assert "Friday" in response["Content-Disposition"]
        root = DefusedET.fromstring(response.content)
        ns = {"g": "http://www.topografix.com/GPX/1/1"}
        points = root.findall(".//g:trkpt", ns)
        assert points
        assert all(point.find("g:time", ns) is not None for point in points)

    def test_a_revoked_link_downloads_nothing(self, explorer: Client) -> None:
        """410, as the page."""
        share = _shared()
        share.revoked_at = django_timezone.now()
        share.save()

        assert explorer.get(_track_url(share, "track.gpx")).status_code == 410

    def test_an_unknown_token_is_not_found(self, explorer: Client) -> None:
        """404, as the page."""
        assert explorer.get("/t/never-minted/track.gpx").status_code == 404


@pytest.mark.django_db
class TestTrackShareSave:
    """POST /t/<token>/save/: the line, untimed, to Snowdesk's map."""

    def test_stashes_an_untimed_track_and_redirects_to_the_map(
        self, explorer: Client
    ) -> None:
        """The Explorer's hand-off, with the times stripped."""
        share = _shared()

        response = explorer.post(_track_url(share, "save/"))

        assert response.status_code == 302
        assert response["Location"] == "https://snowdesk.info/map/?route_upload=1"
        upload = pending_upload(explorer.session)
        assert upload is not None
        assert upload.parsed.name == "Friday on Mont Fort"
        assert upload.parsed.started_at is None
        # SNOW-1736: only the day's lift rides travel, in metres.
        timing = upload.parsed.timing
        assert timing is None or set(timing) == {"lift_ranges"}
        assert all(len(point) == 3 for point in upload.parsed.points)
        assert str(share.trip.uuid) not in upload.source_filename

    def test_nothing_is_written_to_an_account(self, explorer: Client) -> None:
        """That takes a Save on the map."""
        explorer.post(_track_url(_shared(), "save/"))

        assert not Route.objects.exists()

    def test_a_get_is_refused(self, explorer: Client) -> None:
        """Save is a POST."""
        assert explorer.get(_track_url(_shared(), "save/")).status_code == 405

    def test_a_revoked_link_saves_nothing(self, explorer: Client) -> None:
        """410, and nothing in the session."""
        share = _shared()
        share.revoked_at = django_timezone.now()
        share.save()

        response = explorer.post(_track_url(share, "save/"))

        assert response.status_code == 410
        assert PENDING_UPLOAD_SESSION_KEY not in explorer.session


@pytest.mark.django_db
class TestTrackShareRateLimits:
    """Each token endpoint answers 429 once limited, before the lookup."""

    @pytest.mark.parametrize(
        ("method", "suffix"),
        [("get", ""), ("get", "track.gpx"), ("post", "save/")],
    )
    def test_each_endpoint_is_rate_limited(
        self, explorer: Client, method: str, suffix: str
    ) -> None:
        """The page, the download and Save each have a (token, IP) budget."""
        share = _shared()

        with (
            patch("django_ratelimit.decorators.is_ratelimited", return_value=True),
            patch("apps.explorer.views._shared_track") as lookup,
        ):
            response = getattr(explorer, method)(_track_url(share, suffix))

        assert response.status_code == 429
        lookup.assert_not_called()

    def test_the_bucket_is_the_token_and_the_ip(self) -> None:
        """One link's budget is not another's."""
        request = MagicMock()
        request.resolver_match.kwargs = {"token": "abc"}
        request.META = {"REMOTE_ADDR": "203.0.113.9"}

        with patch("apps.explorer.views.client_ip", return_value="203.0.113.9"):
            key = views._track_share_rate_limit_key("group", request)

        assert key == "abc|203.0.113.9"
