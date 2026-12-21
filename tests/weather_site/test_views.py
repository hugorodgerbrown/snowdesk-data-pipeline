"""
tests/weather_site/test_views.py — the weather page on its host and at /weather/ (SNOW-1655).

Access, crawler controls, what the page says about a run, every day drawn
into one map (SNOW-1661), the warm-up after a storm (SNOW-1664), the map on
the winter basemap (SNOW-1665), staging's /weather/ path, and SNOW-1690's
three climate band cards, weather first, with "storm" said only where a
storm is called out. SNOW-1692: each day headed by its kind of weather,
with its name underneath and a Storm badge on storm days. Stored fronts
(SNOW-1676) are not drawn (20 Dec 2026). SNOW-1693: the
timeline under the map on the latest run, and its hours.json. SNOW-1697:
the rain rings' key line and each dot's ``rain``, with or without hours.
SNOW-1698: three past days before the run, labelled and muted, openable
by ``?day=``, with the timeline off on one and no extra query per day.
SNOW-1702: hours copied through the data feed, as staging's are, play the
same timeline. SNOW-1707: production's form, /weather/ on the main host,
for staff always and for anyone else behind the ``weather_page`` flag, with
"Forecast from" and earlier runs kept for staff. SNOW-1709: ``point.json``
for a tapped dot, guarded as the other JSON is but not by coverage, its
URL on the latest run's map only, and the point sheet rendered closed.
"""

from __future__ import annotations

import datetime as dt
import gzip
import html as html_module
import json
import re
from collections.abc import Iterator
from typing import Any

import pytest
from django.conf import settings as django_settings
from django.core.cache import cache
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from pytest_django.fixtures import Settings
from waffle.testutils import override_flag

from apps.weather.models import Front, GridHourly, GridPoint
from apps.weather.services.climate_bands import INNER, SOUTH
from tests.factories import (
    AccountFactory,
    ForecastRecordFactory,
    FrontFactory,
    GridHourlyFactory,
    MicroRegionFactory,
    TunableValueFactory,
    UserFactory,
)
from tests.weather_site.conftest import (
    RUN,
    BuildRun,
    copy_hours_through_feed,
    dot_features,
    storm,
)

HOST = "weather.example.test"

# The climate bands' names, in the order the page lists them.
BAND_ORDER = ("Northern Alps", "Inner Alps", "Southern Alps")

# A region boundary, for a storm region the map no longer outlines.
SQUARE = {
    "type": "Polygon",
    "coordinates": [[[8.0, 46.0], [9.0, 46.0], [9.0, 47.0], [8.0, 47.0], [8.0, 46.0]]],
}

_ON_HOST = override_settings(
    WEATHER_HOST=HOST, ALLOWED_HOSTS=[HOST, "testserver", "snowdesk.example.test"]
)


@pytest.fixture
def staff() -> Client:
    """Return a client on the weather host, signed in as staff."""
    client = Client(HTTP_HOST=HOST)
    client.force_login(UserFactory.create())
    return client


@pytest.fixture(autouse=True)
def _weather_host() -> Iterator[None]:
    """Serve the weather page on a test host."""
    with _ON_HOST:
        yield


def _json_script(html: str, element_id: str) -> Any:
    """Return the value a page's ``json_script`` block holds."""
    found = re.search(
        rf'<script id="{element_id}" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert found is not None, element_id
    return json.loads(found.group(1))


def _visible_main(html: str) -> str:
    """Return the words a reader sees in the page's <main>: no tags, no scripts."""
    main = html[html.index("<main") : html.index("</main>")]
    main = re.sub(r"<script\b.*?</script>", " ", main, flags=re.DOTALL)
    main = re.sub(r"<[^>]+>", " ", main)
    return " ".join(main.split())


def _meta(html: str, key: str, *, attr: str = "property") -> str:
    """Return the ``content`` of the page's one ``<meta {attr}="{key}">`` tag."""
    found = re.findall(rf'<meta\s+{attr}="{re.escape(key)}"\s+content="([^"]*)"', html)
    assert len(found) == 1, (key, found)
    return str(found[0])


def _day_line(html: str, day: str) -> str:
    """Return one day's line under the page heading (Hugo, 20 Dec 2026)."""
    start = html.index(f'data-map-day="{day}"\n')
    return html[start : html.index("</p>", start)]


def _desktop_table(html: str) -> str:
    """Return the snowfall table the page shows from sm up."""
    start = html.index('data-testid="snowfall-table"')
    return html[start : html.index("</table>", start)]


def _phone_table(html: str) -> str:
    """Return the snowfall table the page shows on a phone."""
    start = html.index('data-testid="snowfall-table-phone"')
    return html[start : html.index("</table>", start)]


def _levels(html: str, band: str) -> list[str]:
    """Return a band's snow level on each day, from the desktop table's row."""
    table = _desktop_table(html)
    row = table[table.index(f'data-band="{band}"') :]
    row = row[: row.index("</tr>")]
    return re.findall(r'data-snow-level="(\w+)"', row)


def _csp_sources(response: Any, directive: str) -> set[str]:
    """Return one directive's sources from the response's CSP headers."""
    sources: set[str] = set()
    for header in ("Content-Security-Policy", "Content-Security-Policy-Report-Only"):
        for chunk in str(response.headers.get(header, "")).split(";"):
            name, _, values = chunk.strip().partition(" ")
            if name == directive:
                sources |= set(values.split())
    return sources


@pytest.fixture
def stormy_run(build_run: BuildRun) -> None:
    """Write a Nordstau run: Swiss snow Friday and Saturday, one storm over CH and AT."""
    build_run(
        {
            0: [2.0] * 4,
            1: [10.0, 20.0, 30.0, 40.0],
            2: [5.0, 10.0, 15.0, 20.0],
            3: [0.0] * 4,
        },
        gust={1: 75.0},
    )
    build_run({1: [12.0] * 2}, country="AT")
    storm(runs_seen=2, countries=["AT", "CH"])


@pytest.mark.django_db
class TestAccess:
    """Staff always; everyone else, with the weather_page flag off, gets not-found."""

    @override_flag("weather_page", active=False)
    def test_anonymous_gets_404(self) -> None:
        """A signed-out visitor sees not-found while the flag is off."""
        assert Client(HTTP_HOST=HOST).get("/").status_code == 404

    @override_flag("weather_page", active=False)
    def test_non_staff_gets_404(self) -> None:
        """A signed-in reader without staff sees not-found, with noindex, flag off."""
        client = Client(HTTP_HOST=HOST)
        client.force_login(AccountFactory.create().user)
        response = client.get("/")
        assert response.status_code == 404
        assert response["X-Robots-Tag"] == "noindex, nofollow"

    def test_staff_gets_the_page(self, staff: Client) -> None:
        """Staff get 200, never indexed."""
        response = staff.get("/")
        assert response.status_code == 200
        assert response["X-Robots-Tag"] == "noindex, nofollow"
        assert b'name="robots" content="noindex, nofollow"' in response.content

    def test_the_card_on_the_weather_host(self, staff: Client) -> None:
        """On its own host (the path form off) og:url is the host's root."""
        html = staff.get("/").content.decode()
        assert _meta(html, "og:url") == f"http://{HOST}/"

    def test_robots_disallows_everything(self) -> None:
        """The host's robots.txt keeps every crawler out."""
        response = Client(HTTP_HOST=HOST).get("/robots.txt")
        assert response.content.decode() == "User-agent: *\nDisallow: /\n"

    def test_the_csp_report_uri_resolves_on_the_host(self, staff: Client) -> None:
        """django-csp-plus reverses its report endpoint here too."""
        response = staff.get("/")
        header = response.get("Content-Security-Policy") or response.get(
            "Content-Security-Policy-Report-Only", ""
        )
        assert "/csp/" in header

    def test_the_main_site_does_not_serve_it(self) -> None:
        """Off the weather host, / is the main site's home page."""
        client = Client(HTTP_HOST="snowdesk.example.test")
        client.force_login(UserFactory.create())
        response = client.get("/")
        assert b'data-testid="day-heading"' not in response.content


@pytest.mark.django_db
class TestPage:
    """What the page says about a run."""

    def test_no_run_yet(self, staff: Client) -> None:
        """Without a grid run the page says so."""
        response = staff.get("/")
        assert b'data-testid="no-run"' in response.content
        assert b"No forecast yet" in response.content
        assert b"No forecast has landed yet." in response.content
        assert (
            b"<title>No forecast yet \xc2\xb7 Snowdesk Weather</title>"
            in response.content
        )
        assert b"storm" not in _visible_main(response.content.decode()).encode()

    def test_the_url_is_named_for_weather(self) -> None:
        """The page's URL name is weather_page, at the host's root."""
        assert reverse("weather_page", urlconf="apps.weather_site.urls") == "/"

    def test_title_and_the_snowfall_table(
        self, staff: Client, stormy_run: None
    ) -> None:
        """A generic heading, the day's line, then the snowfall table (Hugo, 20 Dec 2026)."""
        html = staff.get("/").content.decode()
        heading = re.search(
            r'data-testid="page-heading"\s*>(.*?)</h1>', html, re.DOTALL
        )
        assert heading is not None
        assert " ".join(heading.group(1).split()) == "Weather forecast, 10–16 Dec"
        friday = _day_line(html, "2026-12-11")
        assert "Snow in the Northern Alps: 10–40 cm" in friday
        # The header names no countries and no storm dates now.
        assert "Austria" not in friday and "Fri 11 – Sat 12 Dec" not in friday
        assert 'data-testid="snowfall-card"' in html
        assert "Snowfall by day" in html
        assert 'data-testid="band-card"' not in html
        assert 'data-testid="day-line"' not in html
        assert 'data-testid="band-lead"' not in html
        assert 'data-testid="country-card"' not in html
        assert 'data-testid="storm-meta"' not in html
        assert "resorts ≥20 cm" not in html
        assert 'data-testid="storm-outline"' not in html  # no region boundaries

    def test_a_band_is_told_from_its_own_points(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """Snow south of the ridge is in the Southern Alps row alone."""
        build_run({1: [0.0] * 2})
        build_run({1: [20.0, 30.0]}, country="IT", band=SOUTH)
        build_run({1: [1.0]}, band=INNER)
        html = staff.get("/?day=2026-12-11").content.decode()
        assert _levels(html, "south")[1] == "heavy"
        assert _levels(html, "inner")[1] == "light"
        assert _levels(html, "north")[1] == "none"
        assert (
            '<span data-testid="day-heading">Snow in the Southern Alps: 20–30 cm</span>'
            in _day_line(html, "2026-12-11")
        )

    def test_the_reader_never_reads_storm(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """A run with no storm: the words say snow alert, never storm (Hugo, 18 Dec)."""
        build_run({1: [12.0] * 2, 2: [0.0] * 2})
        build_run({1: [3.0]}, band=SOUTH)
        html = staff.get("/").content.decode()
        visible = _visible_main(html).lower()
        assert "snow" in visible
        assert "storm" not in visible
        assert visible.count("snow alert day") == 2  # the map key and the table key

    def test_a_storm_day_reads_snow_alert(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The storm day's badge says Snow alert; no visible word says storm."""
        html = staff.get("/").content.decode()
        friday = html[html.index('data-map-day="2026-12-11"') :]
        friday = friday[: friday.index("</div>")]
        badge = re.search(r'data-testid="storm-badge"\s*>([^<]*)<', friday)
        assert badge is not None and badge.group(1) == "Snow alert"
        assert "storm" not in _visible_main(html).lower()

    def test_a_storm_elsewhere_is_placed_by_country(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """Only Austria has a storm: the day carries the badge, and no country."""
        build_run({1: [12.0] * 2}, country="AT")
        build_run({1: [1.0] * 2})
        storm(countries=["AT"])
        html = staff.get("/").content.decode()
        friday = _day_line(html, "2026-12-11")
        assert 'data-testid="storm-badge"' in friday
        assert "Austria" not in friday

    def test_opens_on_the_first_storm_day(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The map's day is the storm's first."""
        html = staff.get("/").content.decode()
        assert "Friday 11 Dec" in html

    def test_a_chosen_day_and_a_bad_one(self, staff: Client, stormy_run: None) -> None:
        """?day= in the run moves the map; outside it, the opening day."""
        assert "Saturday 12 Dec" in staff.get("/?day=2026-12-12").content.decode()
        assert "Friday 11 Dec" in staff.get("/?day=2027-01-01").content.decode()
        assert "Friday 11 Dec" in staff.get("/?day=soon").content.decode()

    def test_no_template_comment_leaks_into_the_page(
        self, staff: Client, stormy_run: None
    ) -> None:
        """A multi-line {# #} renders as text; none may reach the page."""
        html = staff.get("/").content.decode()
        assert "{#" not in html
        assert "#}" not in html

    def test_the_heading_follows_the_day(self, staff: Client, stormy_run: None) -> None:
        """Each day has its own line; only the map's day shows (Hugo, 18 Dec)."""
        html = staff.get("/?day=2026-12-13").content.decode()
        titles = re.findall(
            r'<p\s+class="[^"]*"\s+data-map-day="([\d-]+)"\s+data-testid="day-title"([^>]*)>',
            html,
        )
        assert len(titles) == 7
        assert [day for day, rest in titles if "data-off" not in rest] == ["2026-12-13"]
        sunday = _day_line(html, "2026-12-13")
        # Only the Northern Alps have points here, so the dry claim is narrowed.
        assert ">Dry in the Northern Alps</span>" in sunday
        assert ">Sun 13</b>" in sunday
        assert 'data-testid="storm-badge"' not in sunday
        friday = _day_line(html, "2026-12-11")
        assert ">Snow in the Northern Alps: 10–40 cm</span>" in friday
        assert 'data-testid="storm-badge"' in friday

    def test_the_day_names_its_kind(self, staff: Client, build_run: BuildRun) -> None:
        """Headline, name line, snowiest region and amount together (SNOW-1692)."""
        build_run({1: [10.0, 20.0, 30.0, 40.0]}, wind={1: (320.0, 60.0)})
        build_run({1: [1.0, 3.0]}, band=INNER, wind={1: (320.0, 60.0)})
        html = staff.get("/?day=2026-12-11").content.decode()
        shown = _day_line(html, "2026-12-11")
        assert (
            ">Snow on the north side of the Alps: 20–40 cm in the Northern Alps</span>"
        ) in shown
        # One line a day: the kind's name stays off it (Hugo, 20 Dec 2026).
        assert "Nordstau" not in shown
        assert 'data-testid="storm-badge"' not in shown

    def test_the_opening_days_title(self, staff: Client, build_run: BuildRun) -> None:
        """The <title> is the opening day's headline, with its storms' places."""
        build_run({1: [10.0, 20.0, 30.0, 40.0]}, wind={1: (320.0, 60.0)})
        storm()
        html = staff.get("/").content.decode()
        title = html[html.index("<title>") + 7 : html.index("</title>")]
        assert " ".join(title.split()) == (
            "Snow on the north side of the Alps: 20–40 cm in the Northern Alps"
            " · Switzerland Fri 11 – Sat 12 Dec · Snowdesk Weather"
        )

    def test_the_storm_notes_are_gone(self, staff: Client, stormy_run: None) -> None:
        """A day off the storm says its weather, not the detector's notes (Hugo, 20 Dec 2026)."""
        html = staff.get("/").content.decode()
        today = _day_line(html, "2026-12-10")
        assert "Snow alerts are looked for" not in today
        assert "Next:" not in today
        assert 'data-testid="day-heading"' in today
        assert 'data-testid="storm-badge"' not in today

    def test_no_storm_region_outlines(self, staff: Client, stormy_run: None) -> None:
        """A storm region with a boundary is not outlined, nor in the key.

        Hugo took the outlines off on 20 Dec 2026: "not useful".
        """
        MicroRegionFactory.create(region_id="CH-4115", boundary=SQUARE)
        html = staff.get("/").content.decode()
        assert "outlines" not in _json_script(html, "storm-map-layers")
        assert 'data-testid="outline-key"' not in html
        assert "region with a resort ≥20 cm" not in html

    def test_the_run_arrows_are_a_staff_line_at_the_foot(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The forecast-run control sits below the cards, marked as staff."""
        html = staff.get("/").content.decode()
        assert html.index('data-testid="run-nav"') > html.index('data-band="south"')
        assert "Staff:" in html

    def test_run_arrows(self, staff: Client, build_run: BuildRun) -> None:
        """Arrows step to the run before and after."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        latest = staff.get("/").content.decode()
        assert 'data-testid="run-previous"' in latest
        assert 'data-testid="run-next"' not in latest
        older = staff.get("/?run=2026-12-09").content.decode()
        assert "?run=2026-12-10" in older and 'data-testid="run-next"' in older

    def test_run_arrows_keep_the_day(self, staff: Client, build_run: BuildRun) -> None:
        """Stepping between forecasts keeps the day, to compare one day across runs."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        latest = staff.get("/?day=2026-12-13").content.decode()
        assert 'href="/?run=2026-12-09&amp;day=2026-12-13"' in latest
        older = staff.get("/?run=2026-12-09&day=2026-12-13").content.decode()
        assert "Sunday 13 Dec" in older
        assert 'href="/?run=2026-12-10&amp;day=2026-12-13"' in older

    def test_day_links_link_and_show_their_day(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Each day link is a full-page link the script turns into a day switch."""
        html = staff.get("/").content.decode()
        assert 'href="/?run=2026-12-10&amp;day=2026-12-12"' in html
        assert 'data-day-link="2026-12-12"' in html
        assert "js/storm_days.js" in html
        assert "hx-" not in html and "js/htmx" not in html

    def test_day_tabs_step_the_map(self, staff: Client, stormy_run: None) -> None:
        """Seven day tabs; the shown day is current, storm days marked."""
        html = staff.get("/").content.decode()  # opens on Fri 11
        assert html.count('data-testid="day-tab"') == 7
        assert html.count('aria-current="date"') == 1
        assert html.count('data-testid="storm-day"') == 2  # Fri and Sat
        assert 'href="/?run=2026-12-10&amp;day=2026-12-16"' in html
        current = _tag(html, r'<a\s[^>]*aria-current="date"[^>]*>')
        assert 'aria-label="Fri 11 Dec"' in current

    def test_every_day_is_drawn_and_one_shown(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Every day's dots are in the page; only the shown day's wind layer is visible."""
        html = staff.get("/?day=2026-12-12").content.decode()
        layers = re.findall(r"<g\s+data-map-day=\"([\d-]+)\"[^>]*>", html)
        assert len(layers) == 7
        shown = re.findall(r"<g\s+data-map-day=\"([\d-]+)\"(?:(?!hidden)[^>])*>", html)
        assert shown == ["2026-12-12"]
        assert 'data-label="New snow at every grid point on Saturday 12 Dec"' in html
        assert 'data-shown-day="2026-12-12"' in html
        dots = dot_features(_json_script(html, "storm-map-layers")["dots"])
        # Four Swiss and two Austrian points, on each of seven days.
        assert len(dots) == 6 * 7
        assert {dot["properties"]["day"] for dot in dots} == {
            f"2026-12-{day}" for day in range(10, 17)
        }

    def test_a_second_visit_reads_the_cached_story(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The run's records are read once; the next visit is the same page."""
        first = staff.get("/").content.decode()
        with CaptureQueriesContext(connection) as warm:
            second = staff.get("/").content.decode()
        nonce = re.compile(r'nonce="[^"]*"')
        assert nonce.sub("", first) == nonce.sub("", second)
        assert not any(
            "weather_forecastrecord" in query["sql"] and "JOIN" in query["sql"]
            for query in warm.captured_queries
        ), "the run's records were read again"

    def test_the_run_is_one_line(self, staff: Client, stormy_run: None) -> None:
        """The run reads as the forecast's day, apart from the map's day."""
        html = staff.get("/").content.decode()
        assert "Forecast from" in html
        assert "Thu 10 Dec" in html

    def test_prevailing_wind(self, staff: Client, build_run: BuildRun) -> None:
        """The day's 700 hPa wind shows as a compass point and speed."""
        build_run({1: [12.0] * 2}, wind={1: (315.0, 70.0)})
        storm()
        html = staff.get("/").content.decode()
        assert 'data-testid="map-wind"' in html
        assert "NW wind 70 km/h at 3,000 m, across the Alps" in html
        assert "rotate(135)" in html
        assert 'data-testid="wind-arrow"' in html

    def test_no_wind_no_arrow(self, staff: Client, stormy_run: None) -> None:
        """Without wind readings the line is left out."""
        assert 'data-testid="map-wind"' not in staff.get("/").content.decode()

    def test_the_map_has_a_strength_slider(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The Map slider is its strength, 15 to 100, at 60 until moved."""
        html = staff.get("/").content.decode()
        assert re.search(
            r'type="range"[^>]*min="15"[^>]*max="100"[^>]*value="60"'
            r"[^>]*data-storm-map-fade",
            html,
            re.DOTALL,
        )
        assert "Strength of the map" in html

    def test_the_sliders_share_one_grid_faded_to_strong(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Wind, Regions and Map share one grid, each faded (left) to strong (right).

        Hugo, 20 Dec 2026: the same width for every slider, all one way.
        """
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        grid = html.split('data-testid="storm-map-sliders"', 1)[1]
        grid = grid.split("</div>", 1)[0]
        sliders = re.findall(r"<input[^>]*type=\"range\"[^>]*>", grid, re.DOTALL)
        assert [re.findall(r"data-(storm-[a-z-]+)", each)[0] for each in sliders] == [
            "storm-wind-strength",
            "storm-map-regions",
            "storm-map-fade",
        ]
        for each in sliders:
            assert "w-full" in each
            before, after = grid.split(each, 1)
            assert before.rstrip().endswith("faded</span>")
            assert after.lstrip().startswith(
                '<span class="text-text-3" aria-hidden="true">strong'
            )
            grid = after

    def test_each_slider_shows_its_value_and_ticks_its_default(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Each slider reads "<n> %" at its row end and ticks its default.

        Hugo, 20 Dec 2026: read a moved slider against its default.
        """
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        for ident, default in (
            ("storm-wind-strength", "50"),
            ("storm-map-regions", "35"),
            ("storm-map-fade", "60"),
        ):
            slider = _tag(html, rf"<input\s[^>]*id=\"{ident}\"[^>]*>")
            assert f'list="{ident}-default"' in slider
            readout = re.search(
                rf"<output[^>]*for=\"{ident}\"[^>]*>([^<]*)</output>", html
            )
            assert readout is not None and readout.group(1) == f"{default} %"
            assert "data-storm-readout" in readout.group(0)
            assert re.search(
                rf'<datalist id="{ident}-default">\s*<option value="{default}"></option>',
                html,
            )

    def test_the_layers_panel_follows_the_admin_defaults(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Each switch, slider, tick and readout renders the saved override (SNOW-1713)."""
        _hours_for_every_point()
        for key, value in (
            ("eaws", False),
            ("alpine", False),
            ("wind", True),
            ("air", False),
            ("wind_strength", 30),
            ("regions", 50),
            ("fade", 80),
        ):
            TunableValueFactory.create(key=f"weather.map.{key}", value=value)
        html = staff.get("/").content.decode()
        for ident, on in (
            ("storm-layer-eaws", False),
            ("storm-layer-alpine", False),
            ("storm-wind-switch", True),
            ("storm-layer-air", False),
        ):
            switch = _tag(html, rf"<input\s[^>]*id=\"{ident}\"[^>]*>")
            assert bool(re.search(r"\schecked\s", switch)) is on, ident
        for ident, shown in (
            ("storm-wind-strength", "30"),
            ("storm-map-regions", "50"),
            ("storm-map-fade", "80"),
        ):
            slider = _tag(html, rf"<input\s[^>]*id=\"{ident}\"[^>]*>")
            assert f'value="{shown}"' in slider
            assert re.search(
                rf'<datalist id="{ident}-default">\s*<option value="{shown}"></option>',
                html,
            )
            readout = re.search(
                rf"<output[^>]*for=\"{ident}\"[^>]*>([^<]*)</output>", html
            )
            assert readout is not None and readout.group(1) == f"{shown} %"

    def test_the_layers_panel_keeps_the_code_defaults_with_no_override(
        self, staff: Client, stormy_run: None
    ) -> None:
        """No override: EAWS, Alpine and air on, Wind off (SNOW-1713)."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        for ident, on in (
            ("storm-layer-eaws", True),
            ("storm-layer-alpine", True),
            ("storm-wind-switch", False),
            ("storm-layer-air", True),
        ):
            switch = _tag(html, rf"<input\s[^>]*id=\"{ident}\"[^>]*>")
            assert bool(re.search(r"\schecked\s", switch)) is on, ident

    def test_the_layers_panel_has_a_reset_button(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Reset is a secondary button storm_panels.js hooks (SNOW-1713)."""
        html = staff.get("/").content.decode()
        button = _tag(html, r"<button\s[^>]*data-action=\"storm-layers-reset\"[^>]*>")
        assert 'type="button"' in button

    def test_the_wind_slider_starts_disabled_at_half(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The Wind slider is disabled until Wind is on, at 50 until moved."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        tag = _tag(html, r"<input\s[^>]*data-storm-wind-strength[^>]*>")
        assert 'min="10"' in tag and 'max="100"' in tag and 'value="50"' in tag
        assert re.search(r"\sdisabled\s", tag)

    def test_the_map_has_a_regions_slider(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The map carries the regions slider, 0 to 100, at 35 until moved."""
        html = staff.get("/").content.decode()
        assert re.search(
            r'type="range"[^>]*min="0"[^>]*max="100"[^>]*value="35"'
            r"[^>]*data-storm-map-regions",
            html,
            re.DOTALL,
        )
        assert "Strength of the climate regions" in html

    def test_the_sliders_sit_in_the_show_row(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Both sliders sit in the Show row, off the map (Hugo, 20 Dec 2026)."""
        html = staff.get("/").content.decode()
        row = html.split('data-testid="storm-map-layers"', 1)[1]
        row = row.split('id="storm-map-layers"', 1)[0]
        assert "data-storm-map-regions" in row
        assert "data-storm-map-fade" in row
        map_box = html.split("data-storm-map-canvas", 1)[1].split(
            'data-testid="storm-map-layers"', 1
        )[0]
        assert "data-storm-map-regions" not in map_box

    def test_l4_borders_with_no_switches(self, staff: Client, stormy_run: None) -> None:
        """The map gets the L4 borders as one collection, and no border switches."""
        html = staff.get("/").content.decode()
        assert "data-border-toggle" not in html
        assert "Countries (always)" not in html
        borders = _json_script(html, "storm-map-borders")
        assert borders["type"] == "FeatureCollection"

    def test_climate_bands_on_the_map(self, staff: Client, stormy_run: None) -> None:
        """The map gets each band's area and label, and the key names their colours."""
        html = staff.get("/").content.decode()
        bands = _json_script(html, "storm-map-climate-bands")
        assert bands["type"] == "FeatureCollection"
        assert [
            (f["properties"]["band"], f["properties"]["kind"])
            for f in bands["features"]
        ] == [
            ("north", "area"),
            ("north", "label"),
            ("inner", "area"),
            ("inner", "label"),
            ("south", "area"),
            ("south", "label"),
        ]
        assert 'data-testid="climate-key"' in html
        assert ">Climate regions<" in html
        for band, name in (
            ("north", "Northern Alps"),
            ("inner", "Inner Alps"),
            ("south", "Southern Alps"),
        ):
            assert re.search(
                rf'data-testid="climate-key-{band}".*?fill-climate-{band} '
                rf"stroke-climate-{band}.*?{name}",
                html,
                re.DOTALL,
            )

    def test_the_key_explains_the_dots(self, staff: Client, stormy_run: None) -> None:
        """Each dot is a grid point; a dry one is in the key too."""
        html = staff.get("/").content.decode()
        assert "New snow in 24 hours at 2,000–2,500 m" in html
        assert "During Play: the 24 hours up to the hour shown." in html
        assert "0–1 cm" in html
        assert 'data-testid="storm-day-key"' in html


@pytest.mark.django_db
class TestSnowfallTable:
    """The week's snowfall by band and day, as symbols (Hugo, 18 Dec 2026)."""

    def test_three_rows_by_seven_days(self, staff: Client, stormy_run: None) -> None:
        """Northern, Inner, Southern Alps across the run's seven days."""
        html = staff.get("/").content.decode()
        table = _desktop_table(html)
        bands = re.findall(r'data-testid="snowfall-row" data-band="(\w+)"', table)
        assert bands == ["north", "inner", "south"]
        names = [table.index(name) for name in BAND_ORDER]
        assert names == sorted(names)
        assert table.count('data-testid="snowfall-day"') == 7
        assert all(len(_levels(html, band)) == 7 for band in bands)
        phone = _phone_table(html)
        assert phone.count('data-testid="snowfall-phone-row"') == 7
        assert re.findall(r'abbr="[^"]+">\s*(\w+)\s*</th>', phone) == [
            "Northern",
            "Inner",
            "Southern",
        ]
        assert phone.count("data-snow-level=") == 21

    def test_each_day_is_a_level_never_a_number(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Thu light, Fri and Sat heavy, then none; no figure in a cell."""
        html = staff.get("/").content.decode()
        assert _levels(html, "north")[:4] == ["light", "heavy", "heavy", "none"]
        # No reading in a band is no data, not no snow.
        assert set(_levels(html, "south")) == {"no_data"}
        for table in (_desktop_table(html), _phone_table(html)):
            cells = re.findall(r"<td\b.*?</td>", table, re.DOTALL)
            assert len(cells) == 21
            for cell in cells:
                words = re.sub(r"<[^>]+>", " ", cell)
                assert not re.search(r"\d", words), words
            assert " cm" not in re.sub(r"<[^>]+>", " ", table)

    def test_symbols_carry_alt_text(self, staff: Client, build_run: BuildRun) -> None:
        """Each symbol is the icon set's, named in its alt; the word sits under it."""
        build_run({0: [0.0] * 2, 1: [10.0] * 2, 2: [2.0] * 2, 3: [30.0] * 2})
        table = _desktop_table(staff.get("/").content.decode())
        assert re.search(
            r'src="[^"]*icons/weather/snowdesk/heavy_snow\.svg"\s+alt="Heavy snow"',
            table,
        )
        assert 'alt="Moderate snow"' in table and 'alt="Light snow"' in table
        assert (
            '<span class="text-meta text-text-2" aria-hidden="true">Heavy</span>'
            in (table)
        )
        assert 'aria-label="No snow"' in table
        assert 'aria-label="No data"' in table

    def test_the_shown_day_is_shaded(self, staff: Client, stormy_run: None) -> None:
        """The map's day: its column on desktop, its row on a phone."""
        html = staff.get("/?day=2026-12-12").content.decode()
        for table in (_desktop_table(html), _phone_table(html)):
            shaded = re.findall(r'data-day-cell="([\d-]+)"\s+data-shown', table)
            # The heading and one cell per band.
            assert shaded == ["2026-12-12"] * 4
            assert "data-shown:bg-accent-tint" in table

    def test_day_headings_switch_the_map(self, staff: Client, stormy_run: None) -> None:
        """Each heading links to its day's full page, as a day tab does."""
        html = staff.get("/").content.decode()
        for table in (_desktop_table(html), _phone_table(html)):
            assert 'href="/?run=2026-12-10&amp;day=2026-12-13"' in table
            assert 'data-day-link="2026-12-13"' in table

    def test_snow_alert_days_are_marked(self, staff: Client, stormy_run: None) -> None:
        """The bar on desktop and the Snow alert chip on a phone, Fri and Sat."""
        html = staff.get("/").content.decode()
        assert _desktop_table(html).count('data-testid="snowfall-alert-day"') == 2
        phone = _phone_table(html)
        assert phone.count('data-testid="snowfall-alert-chip"') == 2
        chip = phone[phone.index('data-testid="snowfall-alert-chip"') :]
        assert chip[chip.index(">") + 1 : chip.index("<")] == "Snow alert"

    def test_the_key(self, staff: Client, stormy_run: None) -> None:
        """No snow, the three levels with their thresholds and the alert bar."""
        html = staff.get("/").content.decode()
        key = html[html.index('data-testid="snowfall-key">') + 27 :]
        key = " ".join(re.sub(r"<[^>]+>", " ", key[: key.index("</ul>")]).split())
        assert key == (
            "· no snow Light (1–5 cm) Moderate (5–20 cm) Heavy (20 cm or more)"
            " snow alert day"
        )


@pytest.mark.django_db
class TestPhoneTabs:
    """On a phone the map and the table are tabs (Hugo, 20 Dec 2026, v14 A)."""

    def test_map_then_forecast_tabs_under_the_day_line(
        self, staff: Client, stormy_run: None
    ) -> None:
        """A phone-only radio group, Map checked, between the day line and the map."""
        html = staff.get("/").content.decode()
        tabs = html.index('data-testid="phone-tabs"')
        assert html.index('data-testid="day-titles"') < tabs
        assert tabs < html.index('data-testid="phone-tab-map"')
        fieldset = html[tabs - 200 : html.index("</fieldset>", tabs)]
        assert 'class="sm:hidden"' in fieldset
        inputs = re.findall(r"<input\b[^>]*>", fieldset)
        values = [re.findall(r'value="(\w+)"', each)[0] for each in inputs]
        assert values == ["map", "forecast"]
        assert ["checked" in each for each in inputs] == [True, False]
        words = re.sub(r"<[^>]+>", " ", fieldset).split()
        assert words[-2:] == ["Map", "Forecast"]

    def test_the_table_is_the_forecast_tab(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The map sits in the Map panel, the table in the Forecast panel."""
        html = staff.get("/").content.decode()
        forecast = html.index('data-testid="phone-tab-forecast"')
        assert (
            html.index('data-testid="phone-tab-map"')
            < html.index("data-storm-map")
            < forecast
        )
        assert forecast < html.index('data-testid="snowfall-card"')
        assert "storm_phone_tabs.js" in html


@pytest.mark.django_db
class TestMap:
    """SNOW-1665: the map is MapLibre on the winter basemap."""

    def test_the_map_svg_is_gone(self, staff: Client, stormy_run: None) -> None:
        """No server-drawn map: no storm-map-svg, no dots as circles, no viewBox."""
        html = staff.get("/").content.decode()
        assert 'data-testid="storm-map-svg"' not in html
        assert "data-view-box" not in html
        assert 'data-layer="national"' not in html
        assert 'data-testid="storm-map"' in html

    def test_the_map_root_and_its_payloads(
        self, staff: Client, stormy_run: None
    ) -> None:
        """A light map surface on the winter style, with its GeoJSON embedded."""
        html = staff.get("/").content.decode()
        root = re.search(r"<div[^>]*data-storm-map[^>]*>", html)
        assert root is not None
        tag = root.group(0)
        assert "map-surface-light" in tag
        style = django_settings.BASEMAP_STYLES["swisstopo_winter"]
        assert f'data-style-url="{style}"' in tag
        layers = _json_script(html, "storm-map-layers")
        assert set(layers) == {"dots", "bounds", "grid", "past"}
        # The map may not leave the storm grid's box (Hugo, 20 Dec 2026).
        assert layers["grid"] == [[5.0, 43.5], [16.5, 48.5]]
        assert "sm:aspect-[1.596]" in tag
        (west, south), (east, north) = layers["bounds"]
        for dot in dot_features(layers["dots"]):
            lon, lat = dot["geometry"]["coordinates"]
            assert west <= lon <= east and south <= lat <= north
        assert 'data-testid="storm-map-reset"' in html

    @override_flag("map_beyond_switzerland_contours", active=True)
    def test_the_map_carries_the_winter_style_past_the_border(
        self, staff: Client, settings: Settings, stormy_run: None
    ) -> None:
        """The root has every beyond-Switzerland attribute; the scripts load."""
        settings.OPENFREEMAP_STYLE_URL = "https://tiles.example/styles/liberty"
        settings.MAP_3D_DEM_TILE_URL = "https://tiles.example/dem/{z}/{x}/{y}.webp"
        html = staff.get("/").content.decode()
        root = re.search(r"<div[^>]*data-storm-map[^>]*>", html)
        assert root is not None
        tag = root.group(0)
        assert 'data-osm-style-url="https://tiles.example/styles/liberty"' in tag
        assert 'data-dem-tile-url="https://tiles.example/dem/{z}/{x}/{y}.webp"' in tag
        for attribute, script in (
            ("data-osm-clip-worker-url", "osm_clip_worker.js"),
            ("data-alpine-relief-worker-url", "alpine_relief_worker.js"),
            ("data-contour-worker-url", "contour_worker.js"),
            ("data-contour-core-url", "contour_core.js"),
            ("data-vector-tile-kit-url", "vector_tile_kit.min.js"),
            ("data-osm-clip-core-url", "osm_clip_core.js"),
            ("data-alpine-relief-core-url", "alpine_relief_core.js"),
        ):
            assert re.search(rf'{attribute}="[^"]*js/{script}"', tag), attribute
        scripts = (
            "maplibre-gl.min.js",
            "swisstopo_extent.js",
            "beyond_switzerland_core.js",
            "map_beyond_switzerland.js",
            "explorer_core.js",
            "storm_map.js",
            "storm_days.js",
        )
        at = [html.index(f"js/{script}") for script in scripts]
        assert at == sorted(at)
        assert "css/maplibre-gl.css" in html

    def test_the_csp_names_the_map_origins(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The style, glyph and tile hosts, OpenFreeMap and the DEM are allowed."""
        connect = _csp_sources(staff.get("/"), "connect-src")
        assert "https://vectortiles.geo.admin.ch" in connect  # style, glyphs
        for shard in range(5):
            assert f"https://vectortiles{shard}.geo.admin.ch" in connect  # tiles
        assert django_settings.OPENFREEMAP_ORIGIN in connect
        assert django_settings.MAP_3D_DEM_TILE_ORIGIN in connect

    def test_no_run_no_map(self, staff: Client) -> None:
        """Without a run there is no map and MapLibre is not loaded."""
        html = staff.get("/").content.decode()
        assert "data-storm-map" not in html
        assert "maplibre-gl.min.js" not in html


def _day_block(html: str, day: str) -> str:
    """Return one day's heading block, up to the next day's."""
    start = html.index(f'data-map-day="{day}"')
    rest = html[start + 1 :]
    following = re.search(r'data-map-day="[\d-]+"\s+data-testid="day-title"', rest)
    return rest[: following.start()] if following else rest


def _front(hour: int, day: dt.date, **fields: object) -> Front:
    """Write one front snapshot of the run, ending at ``hour`` UTC on ``day``."""
    fields.setdefault("forecast_on", RUN)
    return FrontFactory.create(
        valid_to=dt.datetime.combine(day, dt.time(hour), tzinfo=dt.UTC),
        points=[[46.0, 8.0], [46.5, 8.6], [47.0, 9.2]],
        **fields,
    )


@pytest.mark.django_db
class TestFronts:
    """Stored fronts are not drawn (Hugo, 20 Dec 2026, after SNOW-1675)."""

    FRIDAY = dt.date(2026, 12, 11)

    def test_a_stored_front_is_not_drawn_or_read(
        self, staff: Client, stormy_run: None
    ) -> None:
        """No front layer, line, key, switch or wash; no front query."""
        _front(6, self.FRIDAY, mean_direction_deg=135.0)
        with CaptureQueriesContext(connection) as queries:
            html = staff.get("/").content.decode()
        assert "fronts" not in _json_script(html, "storm-map-layers")
        for marker in (
            'data-testid="day-fronts"',
            'data-testid="fronts-key"',
            'id="storm-layer-fronts"',
            "data-storm-wash-key",
            "front-warm",
            "front-cold",
        ):
            assert marker not in html
        assert not [q for q in queries.captured_queries if "weather_front" in q["sql"]]


@pytest.mark.django_db
class TestStagingPath:
    """Staging serves the same page at /weather/, by its weather_page name."""

    @pytest.fixture(autouse=True)
    def _staging(self, settings: Settings) -> None:
        """No weather host; the path form on, as config.settings.staging has."""
        settings.WEATHER_HOST = ""
        settings.WEATHER_SITE_AT_PATH = True

    def test_weather_path(self, stormy_run: None) -> None:
        """/weather/ renders the page with links under /weather/."""
        client = Client()
        client.force_login(UserFactory.create())
        html = client.get("/weather/").content.decode()
        assert "Weather forecast, 10–16 Dec" in html
        assert 'href="/weather/?run=2026-12-10&amp;day=2026-12-11"' in html
        assert 'data-testid="snowfall-card"' in html

    def test_air_json_under_the_path(self, stormy_run: None) -> None:
        """SNOW-1708: /weather/air.json is the page's, linked from the page."""
        start = dt.datetime.combine(RUN, dt.time(0), tzinfo=dt.UTC)
        times = [(start + dt.timedelta(hours=n)).isoformat() for n in range(7 * 24)]
        for point in GridPoint.objects.all():
            GridHourlyFactory.create(
                grid_point=point,
                forecast_on=RUN,
                hours={"time": times, "temperature_850hpa": [-5.0] * len(times)},
            )
        client = Client()
        client.force_login(UserFactory.create())
        html = client.get("/weather/").content.decode()
        assert 'data-air-url="/weather/air.json?run=2026-12-10"' in html
        response = client.get("/weather/air.json?run=2026-12-10")
        assert response.status_code == 200
        assert len(response.json()["times"]) == 7 * 24

    def test_the_old_storms_path_redirects(self) -> None:
        """/storms/ was the page's path until SNOW-1705: it now redirects."""
        response = Client().get("/storms/?day=2026-12-11")
        assert response.status_code == 301
        assert response["Location"] == "/weather/?day=2026-12-11"

    def test_robots_is_not_under_the_path(self) -> None:
        """/weather/robots.txt is not a page; the staging root keeps its own."""
        assert Client().get("/weather/robots.txt").status_code == 404

    def test_the_share_card(self, stormy_run: None, settings: Settings) -> None:
        """The card: evergreen title and text, its own image, one og:url (Hugo, 21 Dec 2026)."""
        settings.SITE_BASE_URL = "https://snowdesk.example.test"
        client = Client()
        client.force_login(UserFactory.create())
        html = html_module.unescape(
            client.get("/weather/?day=2026-12-12").content.decode()
        )
        assert _meta(html, "og:title") == (
            "Snowdesk Weather: where will it snow in the Alps?"
        )
        assert _meta(html, "twitter:title", attr="name") == _meta(html, "og:title")
        assert _meta(html, "og:description").startswith(
            "New snow, wind, temperature and freezing level across the Alps"
        )
        assert _meta(html, "og:url") == "https://snowdesk.example.test/weather/"
        assert _meta(html, "og:image") == (
            "https://snowdesk.example.test/static/social/og-weather.jpg"
        )
        assert _meta(html, "twitter:card", attr="name") == "summary_large_image"
        # The tab keeps the day's weather; the card does not.
        title = html[html.index("<title>") + 7 : html.index("</title>")]
        assert "Snowdesk Weather" in title
        assert title != _meta(html, "og:title")
        assert html.count('name="robots"') == 1


MAIN = "snowdesk.example.test"


def _reader(*, signed_in: bool) -> Client:
    """Return a client on the main host: signed out, or a signed-in non-staff reader."""
    client = Client(HTTP_HOST=MAIN)
    if signed_in:
        client.force_login(AccountFactory.create().user)
    return client


@pytest.fixture
def main_staff() -> Client:
    """Return a client on the main host, signed in as staff."""
    client = Client(HTTP_HOST=MAIN)
    client.force_login(UserFactory.create())
    return client


@pytest.fixture
def two_runs(build_run: BuildRun) -> None:
    """Write an older run, 9 Dec, and the latest, 10 Dec, with the latest's hours.

    A grid point holds one run's hours, the latest's, so an older run's
    JSON is not found for anyone.
    """
    grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
    build_run({1: [6.0] * 2}, points=grid)
    _hours_for_every_point()


@pytest.mark.django_db
class TestProductionPath:
    """SNOW-1707: /weather/ on the main host; staff always, anyone else by the flag."""

    PATHS = (
        "/weather/",
        "/weather/hours.json?run=2026-12-10",
        "/weather/wind.json?run=2026-12-10",
    )

    @pytest.fixture(autouse=True)
    def _production(self, settings: Settings) -> None:
        """The path form on, as config.settings.production has."""
        settings.WEATHER_SITE_AT_PATH = True

    @pytest.mark.parametrize("signed_in", [False, True])
    @override_flag("weather_page", active=False)
    def test_flag_off_readers_get_404(self, stormy_run: None, signed_in: bool) -> None:
        """Signed out or not staff, the flag off: the page and its JSON are not found."""
        _hours_for_every_point()
        client = _reader(signed_in=signed_in)
        for path in self.PATHS:
            response = client.get(path)
            assert response.status_code == 404, path
            assert response["X-Robots-Tag"] == "noindex, nofollow"

    @pytest.mark.parametrize("signed_in", [False, True])
    @override_flag("weather_page", active=True)
    def test_flag_on_readers_get_the_page(
        self, stormy_run: None, signed_in: bool
    ) -> None:
        """Signed out or not staff, the flag on: the page and its JSON, never indexed."""
        _hours_for_every_point()
        client = _reader(signed_in=signed_in)
        for path in self.PATHS:
            response = client.get(path)
            assert response.status_code == 200, path
            assert response["X-Robots-Tag"] == "noindex, nofollow"
        html = client.get("/weather/").content.decode()
        assert "Weather forecast, 10–16 Dec" in html
        assert 'name="robots" content="noindex, nofollow"' in html

    @override_flag("weather_page", active=False)
    def test_staff_get_the_page_with_the_flag_off(
        self, main_staff: Client, stormy_run: None
    ) -> None:
        """Staff need no flag: the page and its JSON, never indexed."""
        _hours_for_every_point()
        for path in self.PATHS:
            response = main_staff.get(path)
            assert response.status_code == 200, path
            assert response["X-Robots-Tag"] == "noindex, nofollow"

    @override_flag("weather_page", active=True)
    def test_a_reader_always_sees_the_latest_run(self, two_runs: None) -> None:
        """?run= of an older run shows a reader the latest, with no Forecast from."""
        html = _reader(signed_in=True).get("/weather/?run=2026-12-09").content.decode()
        assert "Weather forecast, 10–16 Dec" in html
        assert "Weather forecast, 9–15 Dec" not in html
        assert 'data-testid="run-nav"' not in html
        assert "Forecast from" not in html
        assert 'data-timeline-url="/weather/hours.json?run=2026-12-10"' in html

    @override_flag("weather_page", active=True)
    def test_staff_still_step_runs(self, main_staff: Client, two_runs: None) -> None:
        """Staff read the older run they ask for, with the run arrows."""
        html = main_staff.get("/weather/?run=2026-12-09").content.decode()
        assert "Weather forecast, 9–15 Dec" in html
        assert 'data-testid="run-nav"' in html
        assert 'data-testid="run-next"' in html
        assert 'href="/weather/?run=2026-12-10' in html

    @override_flag("weather_page", active=True)
    def test_a_reader_gets_the_latest_runs_json_only(self, two_runs: None) -> None:
        """hours.json and wind.json: the latest run 200, an older one 404."""
        client = _reader(signed_in=False)
        for name in ("hours", "wind"):
            latest = client.get(f"/weather/{name}.json?run=2026-12-10")
            assert latest.status_code == 200, name
            assert latest.json()["run"] == "2026-12-10"
            assert client.get(f"/weather/{name}.json?run=2026-12-09").status_code == 404

    def test_staff_get_the_latest_runs_json_only(
        self, main_staff: Client, two_runs: None
    ) -> None:
        """As before SNOW-1707, staff too are served the latest run's JSON only."""
        for name in ("hours", "wind"):
            assert (
                main_staff.get(f"/weather/{name}.json?run=2026-12-10").status_code
                == 200
            )
            assert (
                main_staff.get(f"/weather/{name}.json?run=2026-12-09").status_code
                == 404
            )


@pytest.mark.django_db
class TestWeatherHostRedirects:
    """SNOW-1707: with the path form on, the weather host sends readers to /weather/."""

    @pytest.fixture(autouse=True)
    def _production(self, settings: Settings) -> None:
        """The path form on, with the main host as SITE_BASE_URL."""
        settings.WEATHER_SITE_AT_PATH = True
        settings.SITE_BASE_URL = f"https://{MAIN}"

    def test_the_page_redirects(self, staff: Client) -> None:
        """The host's page answers a 301 to the same path and query under /weather/."""
        response = staff.get("/?day=2026-12-11")
        assert response.status_code == 301
        assert response["Location"] == f"https://{MAIN}/weather/?day=2026-12-11"
        response = staff.get("/hours.json?run=2026-12-10")
        assert (
            response["Location"] == f"https://{MAIN}/weather/hours.json?run=2026-12-10"
        )

    def test_robots_is_not_redirected(self) -> None:
        """The host's robots.txt keeps its disallow-all answer, never indexed."""
        response = Client(HTTP_HOST=HOST).get("/robots.txt")
        assert response.status_code == 200
        assert response.content.decode() == "User-agent: *\nDisallow: /\n"
        assert response["X-Robots-Tag"] == "noindex, nofollow"


def _hours_for_every_point(run: dt.date = RUN) -> None:
    """Give every grid point a week of the run's hours, 0.5 cm each."""
    start = dt.datetime.combine(run, dt.time(0), tzinfo=dt.UTC)
    times = [(start + dt.timedelta(hours=n)).isoformat() for n in range(7 * 24)]
    for point in GridPoint.objects.all():
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=run,
            hours={"time": times, "snowfall": [0.5] * len(times)},
        )


def _timeline(html: str) -> str | None:
    """Return the root tag of a timeline that plays hours, or None.

    The bar shows on every run (Hugo, 20 Dec 2026); a run with no hours
    marks it data-timeline-days-only, which counts as no hourly timeline.
    """
    found = re.search(r"<div[^>]*data-storm-timeline(?=[\s>])[^>]*>", html, re.DOTALL)
    if not found or "data-timeline-days-only" in found.group(0):
        return None
    return found.group(0)


def _days_only(html: str) -> str:
    """Return the root tag of a timeline that steps days, failing if absent."""
    found = re.search(r"<div[^>]*data-storm-timeline(?=[\s>])[^>]*>", html, re.DOTALL)
    assert found is not None
    assert "data-timeline-days-only" in found.group(0)
    assert "data-timeline-url" not in found.group(0)
    return found.group(0)


@pytest.mark.django_db
class TestTimeline:
    """SNOW-1693: the hour-by-hour timeline and its JSON, latest run only."""

    URL = "/hours.json?run=2026-12-10"

    @override_flag("weather_page", active=False)
    def test_hours_are_not_found_for_anyone_but_staff(self, stormy_run: None) -> None:
        """A signed-out or non-staff reader gets not-found while the flag is off."""
        _hours_for_every_point()
        assert Client(HTTP_HOST=HOST).get(self.URL).status_code == 404
        client = Client(HTTP_HOST=HOST)
        client.force_login(AccountFactory.create().user)
        assert client.get(self.URL).status_code == 404

    def test_staff_get_the_hours_gzipped(self, staff: Client, stormy_run: None) -> None:
        """200, JSON, gzipped for a client that takes it."""
        _hours_for_every_point()
        response = staff.get(self.URL, HTTP_ACCEPT_ENCODING="gzip")
        assert response.status_code == 200
        assert response["Content-Type"] == "application/json"
        assert response["Content-Encoding"] == "gzip"
        payload = json.loads(gzip.decompress(response.content))
        assert payload["run"] == "2026-12-10"
        assert len(payload["points"]) == 6
        assert payload["snow"][0][:2] == [50, 100]
        assert set(payload) == {"run", "times", "points", "snow", "rain"}
        # SNOW-1697: no precipitation in these hours, so no rain anywhere.
        assert payload["rain"] == ["0" * 7 * 24] * 6

    def test_only_a_get(self, staff: Client, stormy_run: None) -> None:
        """A POST is refused."""
        _hours_for_every_point()
        assert staff.post(self.URL).status_code == 405

    @pytest.mark.parametrize("name", ["hours", "wind", "air"])
    def test_the_json_carries_an_etag_and_a_private_max_age(
        self, staff: Client, stormy_run: None, name: str
    ) -> None:
        """SNOW-1711: each JSON names its version and may be kept five minutes."""
        _hours_for_every_point()
        response = staff.get(f"/{name}.json?run=2026-12-10")
        assert response.status_code == 200
        assert response["ETag"].startswith('W/"')
        assert response["Cache-Control"] == "private, max-age=300"
        assert "Accept-Encoding" in response["Vary"]
        # No gzip asked for: plain JSON.
        assert "Content-Encoding" not in response
        assert json.loads(response.content)["run"] == "2026-12-10"

    @pytest.mark.parametrize("name", ["hours", "wind", "air"])
    def test_a_matching_etag_gets_304_and_no_body(
        self, staff: Client, stormy_run: None, name: str
    ) -> None:
        """SNOW-1711: a browser holding the JSON downloads nothing again."""
        _hours_for_every_point()
        url = f"/{name}.json?run=2026-12-10"
        etag = staff.get(url)["ETag"]
        again = staff.get(url, HTTP_IF_NONE_MATCH=etag)
        assert again.status_code == 304
        assert again.content == b""
        assert again["ETag"] == etag
        stale = staff.get(url, HTTP_IF_NONE_MATCH='W/"0000"')
        assert stale.status_code == 200

    def test_the_etag_changes_when_the_hours_do(
        self, staff: Client, stormy_run: None
    ) -> None:
        """SNOW-1711: a rewritten point's hours give a new ETag, so a fresh body."""
        _hours_for_every_point()
        before = staff.get(self.URL)["ETag"]
        row = GridHourly.objects.first()
        assert row is not None
        row.save()
        assert staff.get(self.URL)["ETag"] != before

    def test_the_body_is_encoded_once(
        self, staff: Client, stormy_run: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """SNOW-1711: a second request copies the cached bytes; it encodes nothing."""
        from apps.weather_site.services import json_body

        _hours_for_every_point()
        calls: list[str] = []
        real = json_body.encode

        def counting(key: str, payload: dict[str, object]) -> json_body.JsonBody:
            calls.append(key)
            return real(key, payload)

        monkeypatch.setattr(json_body, "encode", counting)
        first = staff.get(self.URL, HTTP_ACCEPT_ENCODING="gzip").content
        second = staff.get(self.URL, HTTP_ACCEPT_ENCODING="gzip").content
        assert first == second
        assert len(calls) == 1

    @pytest.mark.parametrize("query", ["", "?run=", "?run=soon"])
    def test_a_run_is_required(
        self, staff: Client, stormy_run: None, query: str
    ) -> None:
        """No run, or not a date: not-found."""
        _hours_for_every_point()
        assert staff.get(f"/hours.json{query}").status_code == 404

    def test_an_older_run_is_not_found(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """An earlier forecast has no hours: not-found."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        _hours_for_every_point()
        assert staff.get("/hours.json?run=2026-12-09").status_code == 404
        assert staff.get(self.URL).status_code == 200

    def test_a_newer_run_since_the_page_loaded(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The page's run was replaced after it loaded: not-found."""
        _hours_for_every_point()
        assert 'data-timeline-url="/hours.json?run=2026-12-10"' in (
            staff.get("/").content.decode()
        )
        for point in GridPoint.objects.all():
            for offset in range(7):
                ForecastRecordFactory.create(
                    location=None,
                    grid_point=point,
                    forecast_on=RUN + dt.timedelta(days=1),
                    observed_on=RUN + dt.timedelta(days=1 + offset),
                )
        assert staff.get(self.URL).status_code == 404

    def test_too_few_points_hold_the_hours(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Staging holds no hours: not-found."""
        assert staff.get(self.URL).status_code == 404

    def test_the_timeline_sits_under_the_map_on_the_latest_run(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Play, a scrubber over every hour, the label and its strings."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        tag = _timeline(html)
        assert tag is not None
        assert 'data-timeline-url="/hours.json?run=2026-12-10"' in tag
        assert 'data-string-play="Play"' in tag
        assert 'data-string-pause="Pause"' in tag
        # The label is the timeline's position (Hugo, 20 Dec 2026): day, then hour.
        assert 'data-string-whole-day="%(day)s"' in tag
        assert "data-string-since" not in tag
        assert 'data-string-hour="%(day)s, %(hour)s UTC"' in tag
        assert html.index('data-testid="storm-map"') < html.index(
            'data-testid="storm-timeline"'
        )
        assert re.search(
            r'type="range"[^>]*min="0"[^>]*max="167"[^>]*value="36"'
            r"[^>]*data-storm-timeline-range",
            html,
            re.DOTALL,
        )
        assert 'data-action="storm-timeline-play"' in html
        assert 'aria-live="polite"' in html
        label = re.search(r"data-storm-timeline-label[^>]*>([^<]*)<", html)
        assert label is not None
        assert " ".join(label.group(1).split()) == "Fri 11 Dec"
        assert _json_script(html, "storm-timeline-bands") == {
            "dry_below": 1.0,
            "dry": "snow-dry",
            "bands": [
                {"high": 5, "key": "snow-1"},
                {"high": 10, "key": "snow-2"},
                {"high": 20, "key": "snow-3"},
                {"high": 30, "key": "snow-4"},
                {"high": None, "key": "snow-5"},
            ],
        }
        days = _json_script(html, "storm-timeline-days")
        assert days["2026-12-10"] == "Thu 10 Dec"
        assert len(days) == 7
        assert "js/storm_timeline.js" in html

    def test_one_bar_holds_the_track_and_the_day_markers(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Play, then the track: its fill, a dot per day on it, the range (v6 mockup)."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        bar = html[html.index('data-testid="storm-timeline"') :]
        track = bar[bar.index("data-storm-timeline-track") :]
        assert bar.index('data-action="storm-timeline-play"') < bar.index(
            "data-storm-timeline-track"
        )
        play = _tag(html, r'<button[^>]*data-action="storm-timeline-play"[^>]*>')
        assert "size-10" in play  # 40px, as the roundels (Hugo, 20 Dec 2026)
        assert track.index("data-storm-timeline-fill") < track.index(
            'data-testid="day-tab"'
        )
        assert track.index('data-testid="day-tab"') < track.index(
            "data-storm-timeline-range"
        )
        dots = track[: track.index("data-storm-timeline-range")]
        assert dots.count('data-testid="day-tab"') == 7
        assert 'data-testid="storm-timeline-days"' not in html
        # Each dot is named by its aria-label: no words on the track.
        assert 'aria-label="Thu 10 Dec"' in dots
        assert "Thu 10<" not in dots

    def test_the_show_switches_with_wind_beside_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """EAWS and Alpine regions switches, on; Wind joins them."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        row = html[html.index('data-testid="storm-map-layers"') :]
        for group in ("eaws", "alpine"):
            assert re.search(
                rf'id="storm-layer-{group}"[^>]*role="switch"[^>]*checked',
                row,
                re.DOTALL,
            )
        assert row.index("EAWS regions") < row.index('id="storm-wind-switch"')
        assert ">Alpine regions<" in row

    def test_play_is_an_icon_button(self, staff: Client, stormy_run: None) -> None:
        """Play is a glyph named "Play", the pause glyph hidden (Hugo, 20 Dec 2026)."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        button = re.search(
            r'<button[^>]*data-action="storm-timeline-play"[^>]*>(.*?)</button>',
            html,
            re.DOTALL,
        )
        assert button is not None
        assert 'aria-label="Play"' in button.group(0)
        assert 'title="Play"' in button.group(0)
        assert re.search(
            r'data-storm-timeline-glyph="play"\s*>\s*<svg', button.group(1)
        )
        assert re.search(
            r'data-storm-timeline-glyph="pause"\s+hidden\s*>\s*<svg', button.group(1)
        )
        # No word in the button: its name is the aria-label.
        assert re.sub(r"<[^>]+>", "", button.group(1)).strip() == ""

    def test_the_settings_and_the_key_are_roundel_panels(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Layers and Map key roundels each control a closed overlay sheet (rule 6)."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        bodies = {}
        for name, testid, inner in (
            ("layers", "storm-map-settings", 'data-testid="storm-map-layers"'),
            ("key", "map-key-reveal", 'data-testid="map-key"'),
        ):
            roundel = _tag(html, rf'<button[^>]*data-storm-panel-toggle="{name}"[^>]*>')
            assert 'aria-expanded="false"' in roundel
            assert f'aria-controls="storm-panel-{name}"' in roundel
            # includes/_overlay_sheet.html, inside the map's frame.
            panel = _tag(html, rf'<div\s[^>]*id="storm-panel-{name}"[^>]*>')
            assert f'data-testid="{testid}"' in panel
            assert "data-overlay" in panel
            assert "absolute" in panel and "fixed" not in panel
            assert re.search(r"\shidden(\s|>|$)", panel)
            bodies[name] = html.index(panel)
            assert html.index(inner) > bodies[name]
        settings = html[bodies["layers"] : bodies["key"]]
        for control in (
            'id="storm-layer-eaws"',
            'id="storm-wind-switch"',
            "data-storm-map-regions",
            "data-storm-map-fade",
        ):
            assert control in settings
        assert 'data-testid="map-key"' not in settings
        assert "js/storm_panels.js" in html

    def test_the_show_switches_without_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Staging, with no hours: the switches stay, with no Wind and no day marks."""
        html = staff.get("/").content.decode()
        assert 'id="storm-layer-eaws"' in html
        assert 'id="storm-layer-alpine"' in html
        assert 'id="storm-wind-switch"' not in html
        assert 'data-testid="storm-timeline-days"' not in html

    def test_the_latest_run_asked_by_name_has_the_timeline(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """?run= of the latest run keeps it; an earlier run's page has none."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        _hours_for_every_point()
        assert _timeline(staff.get("/?run=2026-12-10").content.decode())
        older = staff.get("/?run=2026-12-09").content.decode()
        assert _timeline(older) is None
        _days_only(older)
        assert "data-timeline-url" not in older
        assert "js/storm_wind.js" not in older

    def test_no_timeline_when_too_few_points_hold_the_hours(
        self, staff: Client, stormy_run: None
    ) -> None:
        """No hours held: the bar steps days, with Play, the label and the knob."""
        html = staff.get("/").content.decode()
        assert _timeline(html) is None
        _days_only(html)
        assert "js/storm_timeline.js" in html
        assert "js/storm_wind.js" not in html
        assert 'data-testid="storm-timeline-play"' in html
        assert 'data-testid="storm-timeline-label"' in html
        assert 'data-testid="storm-timeline-range"' in html
        assert 'data-testid="day-tab"' in html

    def test_hours_url_on_the_host(self) -> None:
        """hours.json is at the weather host's root."""
        assert (
            reverse("weather_hours", urlconf="apps.weather_site.urls") == "/hours.json"
        )


@pytest.mark.django_db
class TestTimelineOnStagingPath:
    """Under /weather/ the timeline's JSON is reversed under the path."""

    @pytest.fixture(autouse=True)
    def _staging(self, settings: Settings) -> None:
        """No weather host; the path form on, as config.settings.staging has."""
        settings.WEATHER_HOST = ""
        settings.WEATHER_SITE_AT_PATH = True

    def test_hours_url_under_weather(self, stormy_run: None) -> None:
        """The page points at /weather/hours.json, which serves the hours."""
        _hours_for_every_point()
        client = Client()
        client.force_login(UserFactory.create())
        html = client.get("/weather/").content.decode()
        assert 'data-timeline-url="/weather/hours.json?run=2026-12-10"' in html
        response = client.get("/weather/hours.json?run=2026-12-10")
        assert response.status_code == 200
        assert response.json()["run"] == "2026-12-10"


@pytest.mark.django_db
class TestThroughTheFeed:
    """SNOW-1702: staging's copy of the hours plays the timeline."""

    HOURS = "/hours.json?run=2026-12-10"
    WIND = "/wind.json?run=2026-12-10"

    def test_the_copied_hours_play_the_timeline(
        self, staff: Client, stormy_run: None
    ) -> None:
        """The selected run has its timeline, and both endpoints answer."""
        _hours_for_every_point()
        copy_hours_through_feed()
        assert _timeline(staff.get("/?run=2026-12-10").content.decode())
        assert staff.get(self.HOURS).status_code == 200
        assert staff.get(self.WIND).status_code == 200

    def test_under_the_bar_the_page_works_by_day(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Five of six points copied is under 90%: day view, endpoints 404."""
        _hours_for_every_point()
        dropped = GridHourly.objects.order_by("pk").first()
        assert dropped is not None
        dropped.delete()
        copy_hours_through_feed()
        html = staff.get("/").content.decode()
        assert _timeline(html) is None
        assert 'data-testid="day-tab"' in html
        assert staff.get(self.HOURS).status_code == 404
        assert staff.get(self.WIND).status_code == 404


def _rain_key(html: str) -> str:
    """Return the rain key line's words, tags stripped and unescaped."""
    row = re.search(r'<li[^>]*data-testid="rain-key"[^>]*>(.*?)</li>', html, re.DOTALL)
    assert row is not None
    return html_module.unescape(" ".join(re.sub(r"<[^>]+>", " ", row.group(1)).split()))


@pytest.mark.django_db
class TestRainRings:
    """SNOW-1697: the day's rain rings, and their key line, with or without hours."""

    def test_the_key_has_one_rain_line(self, staff: Client, stormy_run: None) -> None:
        """One line, a ring swatch in the rain token."""
        _hours_for_every_point()
        html = staff.get("/").content.decode()
        assert html.count('data-testid="rain-key"') == 1
        assert _rain_key(html) == "Ring: rain at the point's height"
        row = html[html.index('data-testid="rain-key"') :]
        row = row[: row.index("</li>")]
        assert "stroke-rain" in row
        assert "stroke-text-1" in row

    def test_day_rings_without_the_timeline(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """No hours: no timeline, but the key line and each dot's rain are there."""
        first, second = build_run({1: [0.0, 0.0]}, freezing={1: 2600.0}, rain={1: 3.0})
        (snowy,) = build_run({1: [8.0]})
        html = staff.get("/").content.decode()
        assert _timeline(html) is None
        assert _rain_key(html) == "Ring: rain at the point's height"
        dots = dot_features(_json_script(html, "storm-map-layers")["dots"])
        friday = {
            tuple(dot["geometry"]["coordinates"]): dot["properties"]["rain"]
            for dot in dots
            if dot["properties"]["day"] == "2026-12-11"
        }
        assert friday == {
            (first.longitude, first.latitude): True,
            (second.longitude, second.latitude): True,
            (snowy.longitude, snowy.latitude): False,
        }
        assert all(isinstance(dot["properties"]["rain"], bool) for dot in dots)


YESTERDAY = RUN - dt.timedelta(days=1)
PAST = [RUN - dt.timedelta(days=n) for n in (3, 2, 1)]


@pytest.fixture
def past_run(build_run: BuildRun, stormy_run: None) -> None:
    """Give the stormy run three days before it, each its own lead-0 forecast."""
    grid = list(GridPoint.objects.order_by("pk"))
    for day in PAST:
        build_run({0: [6.0] * len(grid)}, run=day, points=grid, wind={0: (200.0, 40.0)})


def _tag(html: str, pattern: str) -> str:
    """Return the first opening tag matching ``pattern``."""
    found = re.search(pattern, html, re.DOTALL)
    assert found is not None, pattern
    return found.group(0)


@pytest.mark.django_db
class TestPastDays:
    """SNOW-1698: three past days before the run, each its own last forecast."""

    def test_past_days_have_no_marker_but_keep_their_lines(
        self, staff: Client, past_run: None
    ) -> None:
        """Seven markers, the run's days; past days keep their labelled lines (Hugo, 20 Dec 2026)."""
        html = staff.get("/").content.decode()
        tabs = re.findall(r"<a\s[^>]*data-testid=\"day-tab\"[^>]*>", html, re.DOTALL)
        assert len(tabs) == 7
        days = [_tag(tab, r'data-day-link="[\d-]+"')[15:-1] for tab in tabs]
        assert days[0] == RUN.isoformat()
        assert not any(day.isoformat() in days for day in PAST)
        assert html.count('data-testid="day-label-past"') == 3
        yesterday = _day_line(html, YESTERDAY.isoformat())
        assert "What happened, per the model" in yesterday
        assert 'data-testid="storm-badge"' not in yesterday
        friday = _day_line(html, "2026-12-11")
        assert 'data-testid="storm-badge"' in friday
        assert html.count('data-testid="storm-day"') == 2

    def test_a_past_day_opens_from_its_link(
        self, staff: Client, past_run: None
    ) -> None:
        """?day= of a past day shows it: tab, wind line and dots."""
        html = staff.get(f"/?day={YESTERDAY.isoformat()}").content.decode()
        assert f'data-shown-day="{YESTERDAY.isoformat()}"' in html
        # Past days have no marker for now (Hugo, 20 Dec 2026): none is current.
        assert 'aria-current="date"' not in html
        wind = _tag(
            html,
            rf'<p\s[^>]*data-map-day="{YESTERDAY.isoformat()}"\s+'
            r'data-testid="map-wind"[^>]*>',
        )
        assert "hidden" not in wind
        assert re.search(r"\w+ wind 40 km/h at 3,000 m", _visible_main(html))
        layers = _json_script(html, "storm-map-layers")
        assert layers["past"] == [day.isoformat() for day in PAST]
        past_dots = [
            dot
            for dot in dot_features(layers["dots"])
            if dot["properties"]["day"] == YESTERDAY.isoformat()
        ]
        assert len(past_dots) == 6

    def test_the_past_column_is_muted_and_selected_on_desktop_and_phone(
        self, staff: Client, past_run: None
    ) -> None:
        """The shown past day's column (sm up) and row (phone) are shaded and past."""
        html = staff.get(f"/?day={YESTERDAY.isoformat()}").content.decode()
        for table in (_desktop_table(html), _phone_table(html)):
            cells = re.findall(
                rf'<t[hd]\s[^>]*data-day-cell="{YESTERDAY.isoformat()}"[^>]*>',
                table,
                re.DOTALL,
            )
            assert len(cells) == 4  # its heading and three bands
            for cell in cells:
                bare = re.sub(r"data-(past|shown):\S+", "", cell)
                assert "data-shown" in bare
                assert "data-past" in bare
        desktop = _desktop_table(html)
        heads = re.findall(r'data-testid="snowfall-day"', desktop)
        assert len(heads) == 10
        assert desktop.index(f'data-day-cell="{PAST[0].isoformat()}"') < (
            desktop.index(f'data-day-cell="{RUN.isoformat()}"')
        )
        assert _levels(html, "north")[:3] == ["moderate"] * 3

    def test_a_bad_or_too_old_day_opens_the_opening_day(
        self, staff: Client, past_run: None
    ) -> None:
        """A day before the three past ones is not shown; the page opens as usual."""
        older = RUN - dt.timedelta(days=4)
        html = staff.get(f"/?day={older.isoformat()}").content.decode()
        assert 'data-shown-day="2026-12-11"' in html

    def test_the_timeline_is_off_when_opened_on_a_past_day(
        self, staff: Client, past_run: None
    ) -> None:
        """Opened on a past day: the scrubber disabled and the not-kept note."""
        _hours_for_every_point()
        html = staff.get(f"/?day={YESTERDAY.isoformat()}").content.decode()
        tag = _timeline(html)
        assert tag is not None
        assert "data-timeline-past" in tag
        assert 'data-string-past="Hours are not kept for past days."' in tag
        scrubber = _tag(html, r"<input[^>]*data-storm-timeline-range[^>]*>")
        assert " disabled" in scrubber
        label = re.search(r"data-storm-timeline-label[^>]*>([^<]*)<", html)
        assert label is not None
        assert " ".join(label.group(1).split()) == "Hours are not kept for past days."
        forecast = staff.get("/").content.decode()
        tag = _timeline(forecast)
        assert tag is not None
        assert "data-timeline-past" not in tag
        assert " disabled" not in _tag(
            forecast, r"<input[^>]*data-storm-timeline-range[^>]*>"
        )

    def test_the_hours_are_unchanged_by_past_days(
        self, staff: Client, stormy_run: None, build_run: BuildRun
    ) -> None:
        """weather_hours serves the same payload with past records in."""
        _hours_for_every_point()
        before = json.loads(staff.get("/hours.json?run=2026-12-10").content)
        grid = list(GridPoint.objects.order_by("pk"))
        build_run({0: [6.0] * len(grid)}, run=YESTERDAY, points=grid)
        after = json.loads(staff.get("/hours.json?run=2026-12-10").content)
        assert after == before
        assert len(after["times"]) == 7 * 24

    def test_page_queries_stay_flat_cold_and_warm(
        self, staff: Client, past_run: None
    ) -> None:
        """Past days add no query per day, cold or warm."""

        def count(*, cold: bool) -> int:
            """Return the queries one page load makes."""
            if cold:
                cache.clear()
            else:
                staff.get("/")
            with CaptureQueriesContext(connection) as queries:
                assert staff.get("/").status_code == 200
            return len(queries.captured_queries)

        staff.get("/")  # build the per-process borders and climate bands
        cold, warm = count(cold=True), count(cold=False)
        assert count(cold=True) == cold
        assert count(cold=False) == warm
        assert warm < cold


@pytest.mark.django_db
class TestPastDaysOnStaging:
    """SNOW-1698: staging's /weather/ shows the past days the same way."""

    @pytest.fixture(autouse=True)
    def _staging(self, settings: Settings) -> None:
        """No weather host; the path form on."""
        settings.WEATHER_HOST = ""
        settings.WEATHER_SITE_AT_PATH = True

    def test_past_days_under_weather(self, past_run: None) -> None:
        """The past tabs link under /weather/ and open there."""
        client = Client()
        client.force_login(UserFactory.create())
        day = YESTERDAY.isoformat()
        html = client.get(f"/weather/?day={day}").content.decode()
        assert f'href="/weather/?run=2026-12-10&amp;day={day}"' in html
        assert html.count('data-testid="day-label-past"') == 3
        assert f'data-shown-day="{day}"' in html


def _point_query(point: GridPoint | None = None) -> str:
    """Return ``lon`` and ``lat`` for a grid point, as its dot carries them."""
    point = point or GridPoint.objects.order_by("id").first()
    assert point is not None
    return f"lon={round(point.longitude, 4)}&lat={round(point.latitude, 4)}"


@pytest.mark.django_db
class TestPointJson:
    """SNOW-1709: ``point.json``, staff or the flag; the latest run only."""

    URL = "/point.json?run=2026-12-10"

    @override_flag("weather_page", active=False)
    def test_not_found_for_anyone_but_staff(self, stormy_run: None) -> None:
        """A signed-out or non-staff reader gets not-found while the flag is off."""
        url = f"{self.URL}&{_point_query()}"
        assert Client(HTTP_HOST=HOST).get(url).status_code == 404
        client = Client(HTTP_HOST=HOST)
        client.force_login(AccountFactory.create().user)
        assert client.get(url).status_code == 404

    @override_flag("weather_page", active=True)
    def test_a_reader_with_the_flag_gets_it(self, stormy_run: None) -> None:
        """The flag on, a signed-out reader is served."""
        url = f"{self.URL}&{_point_query()}"
        assert Client(HTTP_HOST=HOST).get(url).status_code == 200

    def test_staff_get_the_point_gzipped(self, staff: Client, stormy_run: None) -> None:
        """200, JSON, gzipped, the point's hours aligned to its times."""
        _hours_for_every_point()
        point = GridPoint.objects.order_by("id").first()
        assert point is not None
        response = staff.get(
            f"{self.URL}&{_point_query(point)}", HTTP_ACCEPT_ENCODING="gzip"
        )
        assert response.status_code == 200
        assert response["Content-Type"] == "application/json"
        assert response["Content-Encoding"] == "gzip"
        payload = json.loads(gzip.decompress(response.content))
        assert set(payload) == {
            "lon",
            "lat",
            "elevation_m",
            "times",
            "temperature_c",
            "freezing_level_m",
            "wind_kmh",
            "wind_from_deg",
        }
        assert payload["elevation_m"] == point.elevation_m
        assert len(payload["times"]) == 7 * 24
        assert payload["times"][0] == "2026-12-10T00:00:00+00:00"
        # _hours_for_every_point writes snowfall alone.
        assert payload["temperature_c"] is None

    def test_served_on_a_run_too_few_points_hold_the_hours_of(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Coverage gates the timeline, not the point: its place, no hours."""
        response = staff.get(f"{self.URL}&{_point_query()}")
        assert response.status_code == 200
        assert response.json()["times"] == []

    def test_only_a_get(self, staff: Client, stormy_run: None) -> None:
        """A POST is refused."""
        assert staff.post(f"{self.URL}&{_point_query()}").status_code == 405

    @pytest.mark.parametrize(
        "query",
        [
            "",
            "lon=8.0",
            "lat=46.0",
            "lon=east&lat=46.0",
            "lon=nan&lat=46.0",
            "lon=NaN&lat=46.0",
            "lon=8e0&lat=46.0",
            "lon=8.0&lat=inf",
            "lon=200&lat=46.0",
            "lon=8.0&lat=-91",
            "lon=1.2345&lat=40.0",
        ],
    )
    def test_a_bad_or_unknown_point_is_not_found(
        self, staff: Client, stormy_run: None, query: str
    ) -> None:
        """Missing, not a number, out of range, or no grid point there: 404."""
        assert staff.get(f"{self.URL}&{query}").status_code == 404

    def test_a_run_is_required(self, staff: Client, stormy_run: None) -> None:
        """No run: not-found."""
        assert staff.get(f"/point.json?{_point_query()}").status_code == 404

    def test_an_older_run_is_not_found(self, staff: Client, two_runs: None) -> None:
        """An earlier forecast's point is not served, to staff either."""
        query = _point_query()
        assert staff.get(f"/point.json?run=2026-12-09&{query}").status_code == 404
        assert staff.get(f"{self.URL}&{query}").status_code == 200

    def test_point_url_on_the_host(self) -> None:
        """point.json is at the weather host's root, beside hours.json."""
        assert (
            reverse("weather_point", urlconf="apps.weather_site.urls") == "/point.json"
        )


@pytest.mark.django_db
class TestPointOnProductionPath:
    """SNOW-1709: /weather/point.json on the main host, behind the flag."""

    @pytest.fixture(autouse=True)
    def _production(self, settings: Settings) -> None:
        """The path form on, as config.settings.production has."""
        settings.WEATHER_SITE_AT_PATH = True

    @override_flag("weather_page", active=False)
    def test_flag_off_readers_get_404(self, stormy_run: None) -> None:
        """Signed out, the flag off: not found."""
        url = f"/weather/point.json?run=2026-12-10&{_point_query()}"
        assert _reader(signed_in=False).get(url).status_code == 404

    @override_flag("weather_page", active=True)
    def test_flag_on_readers_get_it(self, stormy_run: None) -> None:
        """Signed out, the flag on: served under /weather/."""
        url = f"/weather/point.json?run=2026-12-10&{_point_query()}"
        assert _reader(signed_in=False).get(url).status_code == 200

    @override_flag("weather_page", active=True)
    def test_the_page_carries_the_url_without_a_timeline(
        self, stormy_run: None
    ) -> None:
        """Too few points hold the hours: no timeline, the point URL all the same."""
        html = _reader(signed_in=False).get("/weather/").content.decode()
        _days_only(html)
        root = _tag(html, r"<div[^>]*data-storm-map(?=[\s>])[^>]*>")
        assert 'data-point-url="/weather/point.json?run=2026-12-10"' in root

    @override_flag("weather_page", active=False)
    def test_an_older_runs_page_has_no_point_url(
        self, main_staff: Client, two_runs: None
    ) -> None:
        """Staff reading an earlier run: the sheet fetches nothing."""
        older = main_staff.get("/weather/?run=2026-12-09").content.decode()
        assert 'data-point-url=""' in _tag(
            older, r"<div[^>]*data-storm-map(?=[\s>])[^>]*>"
        )
        latest = main_staff.get("/weather/?run=2026-12-10").content.decode()
        assert 'data-point-url="/weather/point.json?run=2026-12-10"' in latest


@pytest.mark.django_db
class TestPointSheet:
    """SNOW-1709: the point sheet, closed in the page until a dot is tapped."""

    ROWS = (
        "Location",
        "Elevation",
        "Snowfall",
        "Wind @ 3,000 m",
        "Temperature",
        "Freezing level",
    )

    def test_the_sheet_renders_closed_and_docked_left(
        self, staff: Client, stormy_run: None
    ) -> None:
        """An object sheet in the map's frame: left on a desktop, peek and full."""
        html = staff.get("/").content.decode()
        sheet = _tag(html, r'<div\s[^>]*id="storm-point-sheet"[^>]*>')
        assert re.search(r"\shidden(\s|>|$)", sheet)
        assert "absolute" in sheet and "fixed" not in sheet
        assert "sm:left-2.5 sm:right-auto" in sheet
        assert "sm:right-16" not in sheet
        assert 'data-sheet-side="left"' in sheet
        assert 'data-detents="peek,full"' in sheet
        assert 'data-detent-initial="full"' in sheet
        assert 'data-testid="storm-point-sheet"' in sheet
        # Inside the map's root, so the leader and the frame hold it.
        assert html.index('data-testid="storm-map"') < html.index(sheet)
        body = html[html.index(sheet) :]
        assert body.index("data-sheet-handle") < body.index("data-storm-point-heading")
        assert 'id="storm-point-title"' in body
        assert 'data-action="storm-point-close"' in body

    def test_six_rows_in_order_all_hidden(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Location first, Freezing level last; none shown until filled."""
        html = staff.get("/").content.decode()
        rows = html[html.index('data-testid="storm-point-rows"') :]
        rows = rows[: rows.index("</dl>")]
        keys = re.findall(r'data-storm-point-row="(\w+)"', rows)
        assert keys == [
            "location",
            "elevation",
            "snowfall",
            "wind",
            "temperature",
            "freezing",
        ]
        labels = [
            html_module.unescape(label)
            for label in re.findall(r"<dt[^>]*>(.*?)</dt>", rows)
        ]
        assert labels == list(self.ROWS)
        tags = re.findall(r"<div[^>]*data-storm-point-row[^>]*>", rows)
        assert all(re.search(r"\shidden(\s|>|$)", tag) for tag in tags)

    def test_the_strings_template(self, staff: Client, stormy_run: None) -> None:
        """Every format, the compass and each shown day's label, past days too."""
        html = staff.get("/").content.decode()
        start = html.index('<template id="storm-point-strings">')
        strings = html[start : html.index("</template>", start)]
        found = dict(re.findall(r'data-string="([\w-]+)">\s*(.*?)\s*</span>', strings))
        assert html_module.unescape(found["hour"]) == "%(day)s, %(hour)s UTC"
        assert html_module.unescape(found["snowfall"]) == "%(cm)s cm / 24 h"
        assert html_module.unescape(found["wind"]) == "%(direction)s %(kmh)s km/h"
        assert html_module.unescape(found["temperature"]) == "%(value)s °C"
        assert [found[f"compass-{n}"] for n in (0, 4, 8, 13)] == [
            "N",
            "E",
            "S",
            "WNW",
        ]
        assert found["day-2026-12-11"] == "Fri 11 Dec"

    def test_the_scripts_follow_the_map(self, staff: Client, stormy_run: None) -> None:
        """The sheet's scripts load after storm_map.js, which they read."""
        html = staff.get("/").content.decode()
        order = [
            html.index(f"js/{name}")
            for name in (
                "storm_map.js",
                "i18n_strings.js",
                "sheet_detents_core.js",
                "route_leader_core.js",
                "storm_point.js",
                "sheet_leader.js",
            )
        ]
        assert order == sorted(order)

    def test_no_sheet_without_a_run(self, staff: Client) -> None:
        """No forecast yet: no map, so no sheet and no script."""
        html = staff.get("/").content.decode()
        assert "storm-point-sheet" not in html
        assert "js/storm_point.js" not in html
