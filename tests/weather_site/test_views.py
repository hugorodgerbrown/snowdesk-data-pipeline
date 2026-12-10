"""
tests/weather_site/test_views.py — the storm page on its host and at /storms/ (SNOW-1655).

Access, crawler controls, what the page says about a run, the map
fragment, and staging's /storms/ path.
"""

from __future__ import annotations

import datetime as dt
import re
from collections.abc import Iterator

import pytest
from django.test import Client, override_settings
from pytest_django.fixtures import Settings

from tests.factories import AccountFactory, UserFactory
from tests.weather_site.conftest import RUN, BuildRun, storm

HOST = "weather.example.test"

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
    """Serve the storm page on a test host."""
    with _ON_HOST:
        yield


@pytest.fixture
def stormy_run(build_run: BuildRun) -> None:
    """Write a Nordstau run: Swiss snow Friday and Saturday, an Austrian storm."""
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
    storm(runs_seen=2)
    storm(country="AT")


@pytest.mark.django_db
class TestAccess:
    """Staff only; everyone else gets the not-found page."""

    def test_anonymous_gets_404(self) -> None:
        """A signed-out visitor sees not-found."""
        assert Client(HTTP_HOST=HOST).get("/").status_code == 404

    def test_non_staff_gets_404(self) -> None:
        """A signed-in reader without staff sees not-found, with noindex."""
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
        assert b'data-testid="storm-title"' not in response.content


@pytest.mark.django_db
class TestPage:
    """What the page says about a run."""

    def test_no_run_yet(self, staff: Client) -> None:
        """Without a grid run the page says so."""
        response = staff.get("/")
        assert b'data-testid="no-run"' in response.content
        assert b"No storm in the next four days" in response.content

    def test_title_cards_and_lines(self, staff: Client, stormy_run: None) -> None:
        """The lead storm's title, CH then AT cards, seven lines each."""
        html = staff.get("/").content.decode()
        assert "Nordstau" in html and "Fri 11 – Sat 12 Dec" in html
        assert html.index('data-country="CH"') < html.index('data-country="AT"')
        assert html.count('data-testid="day-line"') == 14
        assert "18 of 41 resorts ≥20 cm" in html
        assert "Shown by 2 forecasts running" in html
        assert "First forecast to show it" in html
        assert "A northwest wind is driving snow into the northern Alps." in html
        assert "Gusts 75 km/h." in html
        assert 'data-testid="storm-outline"' not in html  # no region boundaries

    def test_switzerland_without_a_storm(
        self, staff: Client, build_run: BuildRun
    ) -> None:
        """CH gets a card even when only Austria has a storm."""
        build_run({1: [12.0] * 2}, country="AT")
        build_run({1: [1.0] * 2})
        storm(country="AT")
        html = staff.get("/").content.decode()
        assert 'data-country="CH"' in html and "No storm" in html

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

    def test_run_arrows(self, staff: Client, build_run: BuildRun) -> None:
        """Arrows step to the run before and after."""
        grid = build_run({1: [5.0] * 2}, run=RUN - dt.timedelta(days=1))
        build_run({1: [6.0] * 2}, points=grid)
        latest = staff.get("/").content.decode()
        assert 'data-testid="run-previous"' in latest
        assert 'data-testid="run-next"' not in latest
        older = staff.get("/?run=2026-12-09").content.decode()
        assert "?run=2026-12-10" in older and 'data-testid="run-next"' in older

    def test_day_lines_link_and_swap_the_map(
        self, staff: Client, stormy_run: None
    ) -> None:
        """Each line is a full-page link and an htmx swap of the map."""
        html = staff.get("/").content.decode()
        assert 'href="/?run=2026-12-10&amp;day=2026-12-12"' in html
        assert 'hx-get="/partials/map/?run=2026-12-10&amp;day=2026-12-12"' in html
        assert 'hx-target="#storm-map"' in html
        assert "js/htmx" in html

    def test_day_tabs_step_the_map(self, staff: Client, stormy_run: None) -> None:
        """Seven day tabs swap the map; the shown day is current, storm days marked."""
        html = staff.get("/").content.decode()  # opens on Fri 11
        assert html.count('data-testid="day-tab"') == 7
        assert html.count('aria-current="date"') == 1
        assert html.count('data-testid="storm-day"') == 2  # Fri and Sat
        assert 'hx-get="/partials/map/?run=2026-12-10&amp;day=2026-12-16"' in html
        assert 'hx-push-url="/?run=2026-12-10&amp;day=2026-12-16"' in html
        current = html.index('aria-current="date"')
        assert html.index("Fri 11", current) - current < 200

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
        assert "NW wind 70 km/h at 3,000 m" in html
        assert "rotate(135)" in html
        assert 'data-testid="wind-arrow"' in html

    def test_no_wind_no_arrow(self, staff: Client, stormy_run: None) -> None:
        """Without wind readings the line is left out."""
        assert 'data-testid="map-wind"' not in staff.get("/").content.decode()

    def test_border_toggles(self, staff: Client, stormy_run: None) -> None:
        """L1 is on, L2 and L4 off; each layer hides with its box unticked."""
        html = staff.get("/").content.decode()
        assert 'data-testid="border-toggles"' in html
        assert re.search(r'id="border-l1"\s+checked', html)
        assert re.search(r'id="border-l2"\s+data-testid', html)
        assert re.search(r'id="border-l4"\s+data-testid', html)
        for level in ("l1", "l2", "l4"):
            assert f"group-has-[#border-{level}:not(:checked)]:hidden" in html
        assert 'data-layer="national"' in html

    def test_the_key_explains_the_dots(self, staff: Client, stormy_run: None) -> None:
        """Each dot is a grid point; a dry one is in the key too."""
        html = staff.get("/").content.decode()
        assert "One dot per grid point, 2,000–2,500 m:" in html
        assert "0–1 cm" in html
        assert "region with a resort ≥20 cm" in html
        assert 'data-testid="storm-day-key"' in html


@pytest.mark.django_db
class TestMapPartial:
    """The map fragment a day line swaps in."""

    def test_needs_htmx(self, staff: Client) -> None:
        """A plain request is refused."""
        assert staff.get("/partials/map/").status_code == 400

    def test_returns_the_days_map(self, staff: Client, stormy_run: None) -> None:
        """The fragment shows the asked-for day's dots, never indexed."""
        response = staff.get(
            "/partials/map/?run=2026-12-10&day=2026-12-12", HTTP_HX_REQUEST="true"
        )
        html = response.content.decode()
        assert response.status_code == 200
        assert "Saturday 12 Dec" in html and "<html" not in html
        assert html.count("<circle") >= 6
        assert response["X-Robots-Tag"] == "noindex, nofollow"

    def test_non_staff_gets_404(self) -> None:
        """The fragment is staff only too."""
        response = Client(HTTP_HOST=HOST).get("/partials/map/", HTTP_HX_REQUEST="true")
        assert response.status_code == 404


@pytest.mark.django_db
class TestStagingPath:
    """Staging serves the same page at /storms/."""

    @pytest.fixture(autouse=True)
    def _staging(self, settings: Settings) -> None:
        """No weather host; the path form on, as config.settings.staging has."""
        settings.WEATHER_HOST = ""
        settings.WEATHER_SITE_AT_PATH = True

    def test_storms_path(self, stormy_run: None) -> None:
        """/storms/ renders the page with links under /storms/."""
        client = Client()
        client.force_login(UserFactory.create())
        html = client.get("/storms/").content.decode()
        assert "Nordstau" in html
        assert 'hx-get="/storms/partials/map/?run=2026-12-10' in html

    def test_robots_is_not_under_the_path(self) -> None:
        """/storms/robots.txt is not a page; the staging root keeps its own."""
        assert Client().get("/storms/robots.txt").status_code == 404
