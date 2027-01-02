"""
tests/public/test_resort_detail.py — Tests for the resort detail page (SNOW-504).

Covers ``apps.public.views.resort_detail`` (``/resorts/<slug>/``, SNOW-796):
  - 200 + content: resort name and parent region name.
  - A resort has no avalanche danger of its own (Hugo, 25 Oct 2026): no
    level, no problem cards, no season danger calendar, whatever the
    region's bulletin says — one neutral row naming the region, which links
    its bulletin page for the day; and the title and description make no
    danger claim. This retired the SNOW-1124 / SNOW-1156 / SNOW-1203
    bulletin card and the SNOW-1126 season strip the page carried.
  - SNOW-1155: the header's mono eyebrow (alternative name · canton ·
    country, each part omitted when blank, the element omitted when all
    are; "Tyrol · Austria" outside Switzerland, SNOW-1509).
  - SNOW-1627: the stand-alone page — the breadcrumb and its
    BreadcrumbList JSON-LD, the round Save and Share icons, the lede (the
    write-up, or a sentence from the facts) as the meta description, the
    "At a glance" strip with dashes, the map card (only with a pin), About
    without the staff notes, the conditions under one dated eyebrow, the
    nearby resorts with their levels in a flat number of queries, the
    sources line, and another day's strip over the same layout.
  - The pre-slug ``/resorts/<id>/<slug>/`` form 301s to the canonical URL
    whatever suffix it carries (``resort_legacy_redirect``), and does not
    loop.
  - A resort with ``needs_review=True`` or null coordinates still renders.
  - An unknown slug returns 404.
  - Favourite-star state: sign-in CTA for anonymous/ineligible visitors,
    the button (unfavourited or favourited) for eligible ones.
  - SNOW-807: each curated location is a link to its weather page.
  - SNOW-1125: each location row carries today's brief one-day weather
    (icon, condition, high/low, snowfall, wind — no freezing level, no sun
    times), read in one batched query; no row today means the link alone.
  - SNOW-1122: the title and description name the resort beside the terms
    people search for, and "weather" only when there are forecasts.
  - SNOW-1123: the schema.org SkiResort JSON-LD — core properties, optional
    ones omitted when unset, and a ``</script>`` that cannot break out.
  - SNOW-1636: "Snow this week" under the intro — the Top's week leads,
    rows highest first with their totals, yesterday drawn as fallen from
    the same query, rain days, the no-snow and at-least states, no card
    without a figure or on another day, and a borrowed Base's week.
  - Resort facts (SNOW-695; the glance strip and About since SNOW-1627):
    formatted as on the sheet, a genuine zero kept, a one-sided range read
    "from …", and the notes never rendered.
"""

from __future__ import annotations

import datetime
import html
import json
import re
from html.parser import HTMLParser
from typing import Any

import pytest
from django.conf import settings
from django.db import connection
from django.test import Client, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time

from apps.bulletins.models import Bulletin
from apps.bulletins.services.render_model import (
    RENDER_MODEL_VERSION,
    build_render_model,
)
from apps.regions.models import MicroRegion, Resort
from tests.factories import (
    BulletinFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionBulletinFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SnowStationFactory,
    SubRegionFactory,
    UserFactory,
    WeatherFactory,
    non_swiss_micro_region,
    weather_rows_from_days,
)


def _todays_bulletin(
    region: MicroRegion,
    *,
    valid_from: datetime.datetime | None = None,
    **problem_overrides: Any,
) -> Bulletin:
    """Create an SLF bulletin covering all of today with one wind-slab problem.

    The render model is built from the CAAML properties exactly as ingestion
    builds it, so the page reads the same shape production stores.
    ``problem_overrides`` replace keys of the one problem; a ``None`` value
    removes the key (``elevation=None`` is a problem with no elevation).
    """
    today = timezone.now().date()
    start = valid_from or datetime.datetime(
        today.year, today.month, today.day, tzinfo=datetime.UTC
    )
    problem: dict[str, Any] = {
        "problemType": "wind_slab",
        "comment": "<p>Fresh wind slabs on shady slopes.</p>",
        "aspects": ["N", "NE", "E"],
        "elevation": {"lowerBound": "2200"},
        "dangerRatingValue": "considerable",
        "validTimePeriod": "all_day",
    }
    problem.update(problem_overrides)
    problem = {key: value for key, value in problem.items() if value is not None}
    properties: dict[str, Any] = {
        "dangerRatings": [{"mainValue": "considerable"}],
        "avalancheProblems": [problem],
        "customData": {
            "CH": {"aggregation": [{"category": "dry", "problemTypes": ["wind_slab"]}]}
        },
    }
    bulletin = BulletinFactory.create(
        raw_data={"type": "Feature", "geometry": None, "properties": properties},
        render_model=build_render_model(properties),
        render_model_version=RENDER_MODEL_VERSION,
        issued_at=start,
        valid_from=start,
        valid_to=start + datetime.timedelta(hours=23, minutes=59),
    )
    RegionBulletinFactory.create(bulletin=bulletin, region=region)
    return bulletin


def _text(markup: str) -> str:
    """Return markup's visible text, tags stripped and whitespace squished."""
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", markup)).split())


@pytest.mark.django_db
class TestResortDetailContent:
    """200 response with the expected content."""

    def test_returns_200_with_resort_and_region_content(self) -> None:
        """The page shows the resort name and parent region name."""
        region = MicroRegionFactory.create(name="Martigny – Verbier")
        resort = ResortFactory.create(name="Verbier", region=region, canton="VS")

        client = Client()
        response = client.get(resort.get_absolute_url())

        assert response.status_code == 200
        content = response.content.decode()
        assert "Verbier" in content
        assert "Martigny" in content

    def test_includes_name_alt_when_set(self) -> None:
        """An alternative/marketing name renders when set."""
        resort = ResortFactory.create(name="Verbier", name_alt="4 Vallées")

        client = Client()
        response = client.get(resort.get_absolute_url())

        assert "4 Vallées" in response.content.decode()

    def test_shows_no_danger_even_when_a_bulletin_covers_today(self) -> None:
        """A resort has no avalanche danger of its own (Hugo, 25 Oct 2026).

        The region's level, its problems and its season calendar are the
        region's, on the region's page: none of them render here.
        """
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        _todays_bulletin(region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        for gone in (
            "day-windows-panel",
            "resort-danger",
            "resort-problems",
            "resort-season",
            "resort-no-rating",
        ):
            assert f'data-testid="{gone}"' not in content
        # No level card; a bulletin with no day rating reads as no bulletin.
        assert "data-level=" not in content

    def test_the_region_row_names_the_region_and_links_its_bulletin(self) -> None:
        """One row with the region's level, linking today's bulletin page."""
        region = MicroRegionFactory.create(name="Martigny – Verbier")
        resort = ResortFactory.create(region=region)
        bulletin = _todays_bulletin(region)
        RegionDayRatingFactory.create(
            region=region,
            date=timezone.localdate(),
            max_rating="considerable",
            source="SLF",
            source_bulletin=bulletin,
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        start = content.index('data-testid="resort-region-link"')
        row = content[content.rindex("<a", 0, start) : content.index("</a>", start)]
        assert f'href="{region.get_absolute_url()}"' in row
        assert 'data-panel-open="region"' in row
        assert f'data-panel-id="{region.region_id}"' in row
        assert "Martigny – Verbier" in html.unescape(row)
        assert "View bulletin" in row
        assert 'data-level="considerable"' in row

    def test_the_facts_are_open_and_come_before_the_conditions(self) -> None:
        """SNOW-1627: the page's About is open, above the region row."""
        resort = ResortFactory.create(num_lifts=34, operator_name="Téléverbier")
        _todays_bulletin(resort.region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        about = content.index('data-testid="resort-about"')
        assert about < content.index('data-testid="resort-region"')
        assert 'data-testid="resort-facts-panel"' not in content


@pytest.mark.django_db
@freeze_time("2026-02-20 12:00:00+00:00")
@pytest.mark.django_db
class TestResortLegacyRedirect:
    """The pre-SNOW-796 ``/resorts/<id>/<slug>/`` form 301s to ``/resorts/<slug>/``."""

    def test_legacy_url_301s_to_canonical(self) -> None:
        """The integer form redirects to resort.get_absolute_url()."""
        resort = ResortFactory.create(name="Verbier")

        client = Client()
        response = client.get(f"/resorts/{resort.pk}/verbier/")

        assert response.status_code == 301
        assert response["Location"] == "/resorts/verbier/"

    def test_legacy_suffix_is_ignored(self) -> None:
        """A stale name suffix still lands on the stored slug's page."""
        resort = ResortFactory.create(name="Verbier")

        client = Client()
        response = client.get(f"/resorts/{resort.pk}/wrong-slug/")

        assert response.status_code == 301
        assert response["Location"] == resort.get_absolute_url()

    def test_canonical_slug_renders_without_redirect(self) -> None:
        """The canonical slug renders directly with no redirect."""
        resort = ResortFactory.create(name="Verbier")

        client = Client()
        response = client.get(resort.get_absolute_url())

        assert response.status_code == 200

    def test_redirect_target_itself_is_canonical(self) -> None:
        """Following the 301 lands on a 200 — the redirect doesn't loop."""
        resort = ResortFactory.create(name="Verbier")

        client = Client()
        response = client.get(f"/resorts/{resort.pk}/wrong-slug/", follow=True)

        assert response.status_code == 200
        assert response.redirect_chain == [(resort.get_absolute_url(), 301)]

    def test_unknown_pk_returns_404(self) -> None:
        """An integer nothing owns is a 404, not a redirect to nowhere."""
        client = Client()
        response = client.get("/resorts/999999/nowhere/")
        assert response.status_code == 404


@pytest.mark.django_db
class TestResortDetailEdgeCases:
    """A resort needing review or missing coordinates still renders."""

    def test_needs_review_resort_still_renders(self) -> None:
        """needs_review=True does not hide the page."""
        resort = ResortFactory.create(needs_review=True)

        client = Client()
        response = client.get(resort.get_absolute_url())

        assert response.status_code == 200

    def test_null_coordinates_resort_still_renders(self) -> None:
        """A resort with no latitude/longitude still renders."""
        resort = ResortFactory.create(latitude=None, longitude=None)

        client = Client()
        response = client.get(resort.get_absolute_url())

        assert response.status_code == 200

    def test_unknown_slug_returns_404(self) -> None:
        """An unknown slug returns 404."""
        client = Client()
        response = client.get("/resorts/nowhere/")
        assert response.status_code == 404


@pytest.mark.django_db
class TestResortDetailFavouriteState:
    """Favourite-star state mirrors apps.public.api.resort_popup's contract."""

    def test_a_guest_has_the_same_round_save_button(self) -> None:
        """SNOW-1760: saved to the device by resort_page_save.js, not htmx."""
        resort = ResortFactory.create(geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()
        button = re.search(
            r'<button\b[^>]*data-testid="resort-favourite-toggle"[^>]*>(.*?)</button>',
            content,
            re.S,
        )

        assert button is not None
        assert "hx-post" not in button.group(0)
        assert f'data-resort-page-save="{resort.slug}"' in button.group(0)
        assert 'aria-label="Save resort"' in button.group(0)
        assert 'data-label-saved="Saved"' in button.group(0)
        assert "rounded-full" in button.group(0)
        assert "<svg" in button.group(1)
        assert _text(button.group(1)) == ""
        assert "js/resort_page_save.js" in content
        assert "data-device-save-note" in content

    def test_an_account_does_not_load_the_guests_script(self) -> None:
        """Its button is htmx's, and there is no note to show."""
        client = Client()
        client.force_login(UserFactory.create())
        content = client.get(ResortFactory.create().get_absolute_url())
        assert "resort_page_save.js" not in content.content.decode()

    def test_authenticated_not_favourited_shows_unfavourited_button(self) -> None:
        """An eligible, not-yet-favouriting user sees the toggle, unfavourited."""
        resort = ResortFactory.create()
        user = UserFactory.create()

        client = Client()
        client.force_login(user)
        response = client.get(resort.get_absolute_url())

        content = response.content.decode()
        assert 'data-testid="resort-favourite-toggle"' in content
        assert 'data-favourited="false"' in content

    def test_authenticated_already_favourited_shows_saved_state(self) -> None:
        """An already-favourited resort shows the toggle in its saved state."""
        resort = ResortFactory.create(latitude=46.1, longitude=7.4)
        user = UserFactory.create()
        FavouriteFactory.create(
            user=user,
            resort=resort,
            latitude=46.1,
            longitude=7.4,
        )

        client = Client()
        client.force_login(user)
        response = client.get(resort.get_absolute_url())

        assert 'data-favourited="true"' in response.content.decode()


@pytest.mark.django_db
class TestResortDetailUrl:
    """URL-reversal sanity check."""

    def test_url_reverses_to_expected_path(self) -> None:
        """public:resort reverses to /resorts/<slug>/ — no pk in it."""
        resort = ResortFactory.create(name="Verbier")
        url = reverse("public:resort", kwargs={"slug": resort.slug})
        assert url == "/resorts/verbier/"
        assert str(resort.pk) not in url


# SNOW-1125/1157: a fixed winter day. 11:00 UTC is midday in Europe/Zurich
# and 21:00 UTC is evening on the same local date, so
# ``timezone.localdate()`` (the day the view reads) is TODAY under both.
TODAY = datetime.date(2026, 1, 15)
MIDDAY = "2026-01-15T11:00:00+00:00"
EVENING = "2026-01-15T21:00:00+00:00"
SUNRISE = datetime.datetime(2026, 1, 15, 7, 0, tzinfo=datetime.UTC)
SUNSET = datetime.datetime(2026, 1, 15, 16, 0, tzinfo=datetime.UTC)


def _forecast_day(offset: int, **overrides: Any) -> dict[str, Any]:
    """Return one ``forecast[]`` entry ``offset`` days after TODAY."""
    day = TODAY + datetime.timedelta(days=offset)
    entry: dict[str, Any] = {
        "date": day.isoformat(),
        "weather_code": 73,
        "sunrise": f"{day.isoformat()}T08:00:00+01:00",
        "sunset": f"{day.isoformat()}T17:00:00+01:00",
        "temperature_2m_max": -2.0,
        "temperature_2m_min": -7.0,
        "snowfall_sum": 0.0,
    }
    entry.update(overrides)
    return entry


def _todays_weather(location: Any, **overrides: Any) -> Any:
    """Create today's Weather row for a location, and the six days after it.

    ``forecast`` names the day dicts for the rows after today (SNOW-1337:
    one row per day); ``None`` or ``[]`` writes today alone.
    """
    fields: dict[str, Any] = {
        "location": location,
        "observed_on": TODAY,
        "fetched_at": datetime.datetime(2026, 1, 15, 11, 0, tzinfo=datetime.UTC),
        "sunrise": SUNRISE,
        "sunset": SUNSET,
        "weather_code": 0,
        "temperature_2m_max": 4.0,
        "temperature_2m_min": -6.0,
        "snowfall_sum": 12.0,
        "wind_speed_10m_max": 35.0,
        "wind_gusts_10m_max": 60.0,
        "wind_direction_10m_dominant": 315.0,
        "freezing_level_height": 1900.0,
    }
    following = overrides.pop(
        "forecast", [_forecast_day(offset) for offset in range(1, 7)]
    )
    fields.update(overrides)
    row = WeatherFactory.create(**fields)
    weather_rows_from_days(location, following)
    return row


class _ElementSource(HTMLParser):
    """Collect the source of the first element carrying a given ``data-testid``.

    Tracks nesting depth from that element's start tag to its matching end
    tag, so nested ``</div>`` tags inside it do not end the capture early.
    """

    _VOID = frozenset({"br", "hr", "img", "input", "link", "meta", "source"})

    def __init__(self, testid: str) -> None:
        """Start looking for ``[data-testid=testid]``."""
        super().__init__(convert_charrefs=False)
        self.testid = testid
        self.depth = 0
        self.done = False
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Open (or deepen) the capture."""
        if self.done:
            return
        if self.depth == 0 and ("data-testid", self.testid) not in attrs:
            return
        self.parts.append(self.get_starttag_text() or "")
        if tag not in self._VOID:
            self.depth += 1

    def handle_endtag(self, tag: str) -> None:
        """Close one level; finish at the element's own end tag."""
        if self.done or self.depth == 0:
            return
        self.parts.append(f"</{tag}>")
        self.depth -= 1
        if self.depth == 0:
            self.done = True

    def handle_data(self, data: str) -> None:
        """Keep text inside the capture."""
        if self.depth and not self.done:
            self.parts.append(data)

    def handle_entityref(self, name: str) -> None:
        """Keep a named entity (``&deg;``) inside the capture, as written."""
        self.handle_data(f"&{name};")

    def handle_charref(self, name: str) -> None:
        """Keep a numeric entity inside the capture, as written."""
        self.handle_data(f"&#{name};")


def _section(content: str, testid: str) -> str:
    """Return the markup of the first ``[data-testid=testid]`` element."""
    parser = _ElementSource(testid)
    parser.feed(content)
    assert parser.done, f"{testid} not found"
    return "".join(parser.parts)


def _role_link(resort: Resort, role: str, **location_fields: Any) -> Any:
    """Link a new location to ``resort`` in ``role`` and return the location."""
    location = LocationFactory.create(**location_fields)
    ResortLocationFactory.create(resort=resort, location=location, role=role)
    return location


@pytest.mark.django_db
@freeze_time(MIDDAY)
class TestResortForecastPoints:
    """SNOW-1157: Base / Mid / Top, from the roles, the pin standing in for Base.

    Each test gives one point today's row: with none anywhere the card gives
    way to one line (SNOW-1205).
    """

    def test_one_chip_per_role_in_base_mid_summit_order(self) -> None:
        """Each role's location is a chip, in that order, with its elevation."""
        resort = ResortFactory.create(name="Verbier")
        _todays_weather(_role_link(resort, "TOP", name="Mont Fort", elevation_m=3329.6))
        _role_link(resort, "BASE", name="Verbier village", elevation_m=1494.0)
        _role_link(resort, "MID", name="Les Ruinettes", elevation_m=2200.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        chips = _section(content, "resort-forecast-chips")
        base = chips.index('data-testid="resort-forecast-chip-base"')
        mid = chips.index('data-testid="resort-forecast-chip-mid"')
        top = chips.index('data-testid="resort-forecast-chip-top"')
        assert base < mid < top
        text = re.sub(r"\s+", " ", chips)
        assert "Base 1,494" in text
        assert "Mid 2,200" in text
        assert "Top 3,330" in text

    def test_the_chips_are_a_labelled_group_of_radios_with_base_checked(
        self,
    ) -> None:
        """Hidden radios share a name; the first point is checked; no script."""
        resort = ResortFactory.create()
        _todays_weather(_role_link(resort, "BASE", elevation_m=1500.0))
        _role_link(resort, "TOP", elevation_m=3000.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        section = _section(content, "resort-forecast")
        radios = re.findall(r"<input[^>]*>", section)
        assert len(radios) == 2
        assert all('name="resort-forecast-point"' in radio for radio in radios)
        assert "checked" in radios[0]
        assert "checked" not in radios[1]
        assert 'role="group"' in section
        assert 'aria-label="Forecast location"' in section
        assert 'for="resort-forecast-point-0"' in section
        assert "<script" not in section

    def test_the_pin_stands_in_for_base(self) -> None:
        """No BASE link: the resort's own pin is the Base point."""
        resort = ResortFactory.create(name="Ovronnaz", geocoded=True)
        assert resort.location is not None
        _todays_weather(_role_link(resort, "TOP", elevation_m=2500.0))

        content = Client().get(resort.get_absolute_url()).content.decode()

        link = _section(content, "resort-forecast-provenance-base")
        assert f'href="{resort.location.get_absolute_url()}"' in link
        assert 'data-testid="resort-forecast-chip-top"' in content
        assert 'data-testid="resort-forecast-chip-mid"' not in content

    def test_a_base_link_beats_the_pin(self) -> None:
        """A curated BASE location is the Base point, not the pin."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        village = _role_link(resort, "BASE", elevation_m=1500.0)
        _todays_weather(village)

        content = Client().get(resort.get_absolute_url()).content.decode()

        link = _section(content, "resort-forecast-provenance-base")
        assert f'href="{village.get_absolute_url()}"' in link
        assert resort.location.get_absolute_url() not in content

    def test_the_primary_link_leads_within_a_role(self) -> None:
        """Two TOP links: the primary one is the Top point."""
        resort = ResortFactory.create()
        _role_link(resort, "TOP", name="Aaa peak")
        primary = LocationFactory.create(name="Zzz peak")
        ResortLocationFactory.create(
            resort=resort, location=primary, role="TOP", is_primary=True
        )
        _todays_weather(primary)

        content = Client().get(resort.get_absolute_url()).content.decode()

        link = _section(content, "resort-forecast-provenance-top")
        assert f'href="{primary.get_absolute_url()}"' in link
        assert content.count('data-testid="resort-forecast-chip-top"') == 1

    def test_a_single_point_is_still_one_chip(self) -> None:
        """A resort with only a pin shows a Base chip over its strip."""
        resort = ResortFactory.create(geocoded=True)
        _todays_weather(resort.location)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast-chip-base"' in content
        assert content.count("<label") >= 1
        assert 'data-testid="resort-forecast-chip-mid"' not in content
        assert 'data-testid="resort-forecast-chip-top"' not in content

    def test_unknown_elevation_omits_the_elevation(self) -> None:
        """A chip reads just its role when the elevation is not resolved."""
        resort = ResortFactory.create()
        _todays_weather(_role_link(resort, "MID", elevation_m=None))

        content = Client().get(resort.get_absolute_url()).content.decode()

        chip = _section(content, "resort-forecast-chip-mid")
        assert re.sub(r"<[^>]+>|\s+", "", chip) == "Mid"

    def test_a_blank_role_link_is_not_a_point(self) -> None:
        """A role-less link names no altitude: no chip, and alone no section."""
        resort = ResortFactory.create()
        ResortLocationFactory.create(
            resort=resort, location=LocationFactory.create(anonymous=True), role=""
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast"' not in content

    def test_no_pin_and_no_role_links_means_no_section(self) -> None:
        """An unpinned resort with no links renders no Forecast section."""
        resort = ResortFactory.create()

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast"' not in content
        assert "Forecast •" not in content

    def test_the_old_location_list_is_gone(self) -> None:
        """SNOW-807's list of links with one-day rows is replaced."""
        resort = ResortFactory.create(geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-locations"' not in content
        assert "resort-location-0" not in content
        assert 'id="weather-panel' not in content


@pytest.mark.django_db
class TestResortForecastStrip:
    """SNOW-1157: seven tiles per point, today first, from one row."""

    @freeze_time(MIDDAY)
    def test_eyebrow_names_the_source_and_its_time(self) -> None:
        """The h2 reads "Weather • Open-Meteo HH:MM" (27 Oct 2026)."""
        resort = ResortFactory.create(geocoded=True)
        _todays_weather(resort.location)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert re.search(
            r'<h2[^>]*id="resort-forecast-point-heading"[^>]*>'
            r"\s*Weather • Open-Meteo \d\d:\d\d\s*</h2>",
            content,
        )

    @freeze_time(MIDDAY)
    def test_the_chips_and_link_sit_under_the_week(self) -> None:
        """27 Oct 2026: panes, then the one row of chips, then the link."""
        resort = ResortFactory.create()
        base = _role_link(resort, "BASE", elevation_m=1494.0)
        _todays_weather(base)
        _role_link(resort, "TOP", elevation_m=3292.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        section = _section(content, "resort-forecast")
        pane = section.index('data-testid="resort-forecast-pane-base"')
        chips = section.index('data-testid="resort-forecast-chips"')
        link = section.index('data-testid="resort-forecast-provenance-base"')
        assert pane < chips < link

    @freeze_time(MIDDAY)
    def test_the_today_tile_names_its_point(self) -> None:
        """The chips are below, so today's tile says which point it is."""
        resort = ResortFactory.create()
        _todays_weather(_role_link(resort, "BASE", elevation_m=1494.0))

        content = Client().get(resort.get_absolute_url()).content.decode()

        tile = _section(content, "resort-forecast-today-point")
        assert "Base 1,494 m" in re.sub(r"\s+", " ", tile)

    @freeze_time(MIDDAY)
    def test_half_ends_under_today_in_the_sheet_only(self) -> None:
        """The today tile marks the phone sheet's HALF; the page has none."""
        resort = ResortFactory.create()
        _todays_weather(_role_link(resort, "BASE", elevation_m=1494.0))

        page = Client().get(resort.get_absolute_url()).content.decode()
        sheet = (
            Client()
            .get(
                reverse("public:resort_sheet_partial", args=[resort.slug]),
                HTTP_HX_REQUEST="true",
            )
            .content.decode()
        )

        assert "data-sheet-half" not in page
        today = sheet.index('data-testid="resort-forecast-today"')
        assert 'data-sheet-half="fit"' in sheet[today : sheet.index(">", today)]

    @freeze_time(MIDDAY)
    def test_seven_tiles_today_first(self) -> None:
        """Today's tile leads with Max / Min / New snow; six days follow."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(resort.location)

        content = Client().get(resort.get_absolute_url()).content.decode()

        pane = _section(content, "resort-forecast-pane-base")
        today = pane.index('data-testid="resort-forecast-today"')
        assert pane.count('data-testid="resort-forecast-today"') == 1
        assert pane.count('data-testid="resort-forecast-day"') == 6
        assert today < pane.index('data-testid="resort-forecast-day"')
        tile = _section(pane, "resort-forecast-today")
        assert "<dl" in tile
        for label in ("Max", "Min", "New snow"):
            assert re.search(rf"<dt[^>]*>\s*{label}\s*</dt>", tile)
        assert "4&deg;" in tile
        assert "-6&deg;" in tile
        assert "12 cm" in tile
        assert "clear-day.svg" in tile
        dates = re.findall(r'data-date="([\d-]+)"', pane)
        assert dates == [
            (TODAY + datetime.timedelta(days=offset)).isoformat() for offset in range(7)
        ]

    @freeze_time(MIDDAY)
    def test_the_other_tiles_show_day_icon_high_low_and_snow(self) -> None:
        """An unlabelled tile: weekday, icon, high, low and new snow."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(
            resort.location,
            forecast=[_forecast_day(1, snowfall_sum=8.4, temperature_2m_max=-1.6)],
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        tile = _section(content, "resort-forecast-day")
        assert re.search(r">\s*Fri\s*<", tile)
        assert "moderate_snow.svg" in tile
        assert "-2&deg;" in tile
        assert "-7&deg;" in tile
        assert "8 cm" in tile
        assert "<dt" not in tile

    @freeze_time(MIDDAY)
    def test_zero_new_snow_reads_zero_cm(self) -> None:
        """0 cm is a statement on an avalanche page, never a blank."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(
            resort.location,
            snowfall_sum=0.0,
            forecast=[_forecast_day(1, snowfall_sum=0.0)],
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert re.search(r">\s*0 cm\s*<", _section(content, "resort-forecast-today"))
        assert re.search(r">\s*0 cm\s*<", _section(content, "resort-forecast-day"))

    @freeze_time(MIDDAY)
    def test_a_short_forecast_renders_what_exists(self) -> None:
        """Two forward days: three tiles, no padding."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(resort.location, forecast=[_forecast_day(1), _forecast_day(2)])

        content = Client().get(resort.get_absolute_url()).content.decode()

        pane = _section(content, "resort-forecast-pane-base")
        assert pane.count('data-testid="resort-forecast-today"') == 1
        assert pane.count('data-testid="resort-forecast-day"') == 2

    @freeze_time(MIDDAY)
    def test_a_backfilled_row_is_today_alone(self) -> None:
        """A row with no rows after it (a backfilled day) is one tile."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(resort.location, forecast=None)

        content = Client().get(resort.get_absolute_url()).content.decode()

        pane = _section(content, "resort-forecast-pane-base")
        assert pane.count('data-testid="resort-forecast-today"') == 1
        assert 'data-testid="resort-forecast-day"' not in pane

    @freeze_time(MIDDAY)
    def test_a_longer_window_is_capped_at_seven(self) -> None:
        """Eight rows ahead still draw seven tiles."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(
            resort.location, forecast=[_forecast_day(offset) for offset in range(1, 9)]
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert content.count('data-testid="resort-forecast-day"') == 6

    @freeze_time(MIDDAY)
    def test_each_tile_is_a_group_with_a_spoken_summary(self) -> None:
        """Today's label leads with "Today,"; the others name their weekday."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(resort.location, forecast=[_forecast_day(1)])

        content = Client().get(resort.get_absolute_url()).content.decode()

        today = _section(content, "resort-forecast-today")
        day = _section(content, "resort-forecast-day")
        assert 'role="group"' in today
        assert 'role="group"' in day
        assert (
            'aria-label="Today, Thursday, clear, high 4°, low -6°, 12 cm new snow"'
            in today
        )
        assert 'aria-label="Friday, snow, high -2°, low -7°, 0 cm new snow"' in day
        assert 'alt=""' in day

    @freeze_time(MIDDAY)
    def test_missing_temperatures_drop_out_of_the_summary(self) -> None:
        """A dropped variable reads "—" and is left out of the label."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(
            resort.location,
            forecast=[
                _forecast_day(
                    1,
                    temperature_2m_max=None,
                    temperature_2m_min=None,
                    snowfall_sum=None,
                )
            ],
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        day = _section(content, "resort-forecast-day")
        assert 'aria-label="Friday, snow"' in day
        assert day.count("&mdash;") == 3

    @freeze_time(EVENING)
    def test_after_sunset_today_still_draws_the_day_icon(self) -> None:
        """A strip tile is a day, not the hour it is read at (SNOW-1298)."""
        resort = ResortFactory.create(geocoded=True)
        assert resort.location is not None
        _todays_weather(resort.location)

        content = Client().get(resort.get_absolute_url()).content.decode()

        today = _section(content, "resort-forecast-today")
        assert "clear-day.svg" in today
        assert "clear-night.svg" not in today

    @freeze_time(MIDDAY)
    def test_each_point_has_its_own_hourly_link(self) -> None:
        """One "View hourly forecast" link per point, no footer attribution."""
        resort = ResortFactory.create()
        base = _role_link(resort, "BASE", elevation_m=1500.0)
        top = _role_link(resort, "TOP", elevation_m=3000.0)
        _todays_weather(base)
        _todays_weather(top)

        content = Client().get(resort.get_absolute_url()).content.decode()

        for role, location in (("base", base), ("top", top)):
            footer = _section(content, f"resort-forecast-provenance-{role}")
            assert "Open-Meteo" not in footer
            link = _section(footer, f"resort-forecast-provenance-{role}-link")
            assert f'href="/weather/{location.short_id}/"' in link
            assert "View hourly forecast →" in link

    @freeze_time(MIDDAY)
    def test_a_point_with_no_row_today_says_so_and_keeps_its_link(self) -> None:
        """Beside a point with a row today, a stale one says No forecast yet."""
        resort = ResortFactory.create()
        base = _role_link(resort, "BASE")
        _todays_weather(base, observed_on=datetime.date(2026, 1, 14))
        _todays_weather(_role_link(resort, "TOP"))

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert "resort-forecast-none" not in content
        pane = _section(content, "resort-forecast-pane-base")
        assert "No forecast yet." in pane
        assert "resort-forecast-today" not in pane
        assert "Open-Meteo" not in pane
        link = _section(content, "resort-forecast-provenance-base")
        assert f'href="{base.get_absolute_url()}"' in link

    @freeze_time(MIDDAY)
    def test_no_forecast_at_any_point_is_one_line(self) -> None:
        """SNOW-1205: no row anywhere draws one line, no card, chip or link."""
        resort = ResortFactory.create()
        location = _role_link(resort, "BASE")
        _todays_weather(location, observed_on=datetime.date(2026, 1, 14))

        content = Client().get(resort.get_absolute_url()).content.decode()

        section = _section(content, "resort-forecast")
        line = _section(section, "resort-forecast-none")
        assert "No forecast available for 15 January 2026" in line
        assert "resort-forecast-chips" not in section
        assert "No forecast yet." not in section
        assert "Read the full 7-day forecast" not in section
        assert location.get_absolute_url() not in section

    @freeze_time(MIDDAY)
    def test_the_query_count_does_not_grow_with_the_points(
        self, django_assert_num_queries: Any
    ) -> None:
        """One batched Weather read, whatever the number of points."""

        def resort_with(roles: tuple[str, ...]) -> Resort:
            resort = ResortFactory.create()
            for role in roles:
                _todays_weather(_role_link(resort, role))
            return resort

        one = resort_with(("BASE",))
        three = resort_with(("BASE", "MID", "TOP"))
        client = Client()
        # Warm any per-process caches (waffle flags, content types) first.
        client.get(resort_with(("MID",)).get_absolute_url())

        with CaptureQueriesContext(connection) as single:
            client.get(one.get_absolute_url())
        with django_assert_num_queries(len(single.captured_queries)):
            content = client.get(three.get_absolute_url()).content.decode()

        assert content.count('data-testid="resort-forecast-today"') == 3


def _yesterdays_weather(location: Any, snowfall_sum: float) -> Any:
    """Create the location's row for the day before TODAY."""
    return WeatherFactory.create(
        location=location,
        observed_on=TODAY - datetime.timedelta(days=1),
        snowfall_sum=snowfall_sum,
        precipitation_sum=snowfall_sum,
    )


@pytest.mark.django_db
@freeze_time(MIDDAY)
class TestResortSnowWeek:
    """SNOW-1636: "Snow this week", under the resort's intro.

    ``_todays_weather`` writes 12 cm today and nothing for the six days
    after, so a point's week totals 12 cm unless a test says otherwise.
    """

    def _verbier(self) -> Resort:
        """Return a resort with Base, Mid and Top, each with its week."""
        resort = ResortFactory.create(name="Verbier")
        _todays_weather(
            _role_link(resort, "BASE", name="Verbier village", elevation_m=1494.0),
            snowfall_sum=2.0,
            forecast=[_forecast_day(1, snowfall_sum=10.0, precipitation_sum=10.0)]
            + [
                _forecast_day(offset, snowfall_sum=0.0, precipitation_sum=6.0)
                for offset in range(2, 7)
            ],
        )
        _todays_weather(_role_link(resort, "MID", name="Ruinettes", elevation_m=2177.0))
        top = _role_link(resort, "TOP", name="Mont Fort", elevation_m=3292.0)
        _todays_weather(
            top,
            forecast=[_forecast_day(1, snowfall_sum=18.0)]
            + [_forecast_day(offset, snowfall_sum=4.0) for offset in range(2, 7)],
        )
        _yesterdays_weather(top, 5.0)
        return resort

    def test_the_card_leads_with_the_ski_areas_week(self) -> None:
        """Ruinettes, in 2,000-3,000 m, leads over Mont Fort (Hugo, 29 Dec 2026)."""
        content = Client().get(self._verbier().get_absolute_url()).content.decode()

        card = _section(content, "snow-week")
        assert 'data-state="snowy"' in card
        assert _text(_section(card, "snow-week-lead")) == ("12 cm on Ruinettes by Wed")

    def test_one_row_per_point_highest_first(self) -> None:
        """Top, Mid, Base, each with its own total."""
        card = _section(
            Client().get(self._verbier().get_absolute_url()).content.decode(),
            "snow-week",
        )
        roles = re.findall(r'data-testid="snow-week-row"\s+data-role="(\w+)"', card)
        assert roles == ["top", "mid", "base"]
        totals = [
            _text(total)
            for total in re.findall(
                r'data-testid="snow-week-point-total">(.*?)</div>', card, re.S
            )
        ]
        assert totals == ["50 cm", "12 cm", "12 cm"]

    def test_yesterday_is_drawn_as_fallen_and_today_is_marked(self) -> None:
        """Yesterday's row is read in the same query and drawn as fallen."""
        card = _section(
            Client().get(self._verbier().get_absolute_url()).content.decode(),
            "snow-week",
        )
        top = _section(card, "snow-week-row")
        days = re.findall(r'data-testid="snow-week-day"[^>]*>', top)
        assert len(days) == 8
        assert 'data-kind="fallen"' in days[0]
        assert "data-gap" not in days[0]
        assert "data-today" in days[1]
        assert all('data-kind="forecast"' in day for day in days[1:])
        bars = re.findall(r'class="w-full rounded-t-sm ([^"]+)"', top)
        assert bars[0] == "bg-accent"
        assert bars[1] == "bg-accent/40"

    def test_tomorrow_onwards_is_dashed_and_fades(self) -> None:
        """SNOW-1797: a dashed outline at the figure, the fill paler each day."""
        card = _section(
            Client().get(self._verbier().get_absolute_url()).content.decode(),
            "snow-week",
        )
        top = _section(card, "snow-week-row")
        bars = re.findall(r'class="w-full rounded-t-sm ([^"]+)"', top)
        assert "border-dashed" not in bars[0]
        assert "border-dashed" not in bars[1]
        assert bars[2:] == [
            f"{fill} border border-b-0 border-dashed border-accent"
            for fill in (
                "bg-accent/35",
                "bg-accent/30",
                "bg-accent/25",
                "bg-accent/20",
                "bg-accent/15",
                "bg-accent/10",
            )
        ]
        assert top.count("data-uncertain") == 6

    def test_the_card_links_to_forecast_accuracy(self) -> None:
        """SNOW-1797: "How accurate are forecasts?" under the key."""
        card = _section(
            Client().get(self._verbier().get_absolute_url()).content.decode(),
            "snow-week",
        )
        link = _section(card, "snow-week-accuracy-link")
        assert f'href="{reverse("public:forecast_accuracy")}"' in link
        assert "How accurate are forecasts?" in link

    def test_a_rain_day_says_rain(self) -> None:
        """The village's snowless wet days read rain."""
        card = _section(
            Client().get(self._verbier().get_absolute_url()).content.decode(),
            "snow-week",
        )
        assert card.count('data-testid="snow-week-rain"') == 5

    def test_the_card_sits_under_the_intro_before_at_a_glance(self) -> None:
        """It is the first section of the page body."""
        content = Client().get(self._verbier().get_absolute_url()).content.decode()
        assert content.index('data-testid="snow-week"') < content.index(
            'data-testid="resort-glance"'
        )

    def test_the_source_line_and_hourly_link(self) -> None:
        """Open-Meteo, the fetch time, and the Top's hourly forecast."""
        resort = self._verbier()
        content = Client().get(resort.get_absolute_url()).content.decode()
        source = _section(content, "snow-week-source")
        assert "Open-Meteo" in source
        assert "updated 11:00" in source
        mid = resort.resort_locations.get(role="MID").location
        assert f'href="{mid.get_absolute_url()}"' in source

    def test_a_dry_week_says_no_snow(self) -> None:
        """Under 1 cm at every point reads "No snow forecast this week"."""
        resort = ResortFactory.create()
        _todays_weather(_role_link(resort, "TOP"), snowfall_sum=0.0)

        card = _section(
            Client().get(resort.get_absolute_url()).content.decode(), "snow-week"
        )
        assert 'data-state="no_snow"' in card
        assert "No snow forecast this week" in _text(card)

    def test_missing_days_say_at_least(self) -> None:
        """Days with no row: "At least", and how many days are held."""
        resort = ResortFactory.create()
        _todays_weather(
            _role_link(resort, "TOP", name="Summit"),
            forecast=[_forecast_day(1, snowfall_sum=8.0)],
        )

        card = _section(
            Client().get(resort.get_absolute_url()).content.decode(), "snow-week"
        )
        assert 'data-state="partial"' in card
        assert _text(_section(card, "snow-week-lead")) == (
            "At least 20 cm on Summit by Wed 2 of 7 days forecast"
        )

    def test_no_row_at_all_draws_no_card(self) -> None:
        """A resort with no figure for the week has no card."""
        resort = ResortFactory.create()
        _yesterdays_weather(_role_link(resort, "TOP"), 10.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="snow-week"' not in content

    def test_another_days_page_draws_no_card(self) -> None:
        """The week is about the days ahead of today."""
        resort = self._verbier()
        url = reverse(
            "public:resort_date",
            kwargs={"slug": resort.slug, "date_str": "2026-01-17"},
        )

        content = Client().get(url).content.decode()

        assert 'data-testid="snow-week"' not in content

    def test_yesterdays_row_leaves_the_forecast_strip_alone(self) -> None:
        """The Weather card still opens on today, with six days after it."""
        content = Client().get(self._verbier().get_absolute_url()).content.decode()

        pane = _section(content, "resort-forecast-pane-top")
        assert pane.count('data-testid="resort-forecast-today"') == 1
        assert pane.count('data-testid="resort-forecast-day"') == 6
        assert "New snow 12 cm" in _text(_section(pane, "resort-forecast-today"))

    def test_an_unnamed_lender_keeps_its_own_name(self) -> None:
        """A borrowed unnamed point is named as the Weather card names it."""
        lender = LocationFactory.create(
            name="", latitude=46.11, longitude=7.4, elevation_m=2200.0
        )
        ResortLocationFactory.create(
            location=lender,
            role="TOP",
            resort=ResortFactory.create(name="Nendaz"),
        )
        _todays_weather(lender)
        resort = ResortFactory.create(name="Bruson", geocoded=True, curated=False)

        card = _section(
            Client().get(resort.get_absolute_url()).content.decode(), "snow-week"
        )

        assert _text(_section(card, "snow-week-lead")) == "12 cm on Nendaz by Wed"

    def test_a_borrowed_base_brings_its_week(self) -> None:
        """An uncurated resort's card reads the lender's rows, yesterday too."""
        lender = LocationFactory.create(
            name="Mont Fort", latitude=46.11, longitude=7.4, elevation_m=3329.0
        )
        ResortLocationFactory.create(location=lender, role="TOP")
        _todays_weather(lender)
        _yesterdays_weather(lender, 6.0)
        resort = ResortFactory.create(name="Bruson", geocoded=True, curated=False)

        card = _section(
            Client().get(resort.get_absolute_url()).content.decode(), "snow-week"
        )

        assert _text(_section(card, "snow-week-lead")) == "12 cm on Mont Fort by Wed"
        assert "Bruson" not in _text(card)
        row = _section(card, "snow-week-row")
        first = re.search(r'data-testid="snow-week-day"[^>]*>', row)
        assert first is not None
        assert "data-gap" not in first.group(0)


def _meta_description(content: str) -> str:
    """Return the rendered meta description, or "" when the page emits none."""
    match = re.search(r'<meta name="description" content="([^"]*)"', content)
    return match.group(1) if match else ""


@pytest.mark.django_db
class TestResortMetaDescription:
    """SNOW-1627: the description is the page's own lede, not a template."""

    def test_the_write_up_is_the_description(self) -> None:
        """A curated write-up is the snippet, word for word."""
        resort = ResortFactory.create(
            name="Verbier", why_it_matters="Home of the Freeride World Tour."
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert html.unescape(_meta_description(content)) == (
            "Home of the Freeride World Tour."
        )

    def test_without_a_write_up_the_facts_sentence_is_the_description(
        self,
    ) -> None:
        """The lede built from the facts names the place and its bulletin."""
        region = MicroRegionFactory.create(name="Val de Bagnes")
        resort = ResortFactory.create(
            name="Verbier",
            region=region,
            base_elevation_m=821,
            top_elevation_m=3330,
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        description = html.unescape(_meta_description(content))
        assert description.startswith(
            "Verbier is a ski resort in Valais, Switzerland, between 821 and 3,330 m."
        )
        assert "Val de Bagnes bulletin" in description
        lede = _section(content, "resort-lede")
        assert description == _text(lede)

    def test_a_long_write_up_is_trimmed_to_a_snippet(self) -> None:
        """A write-up longer than a snippet is cut at a word, with an ellipsis."""
        resort = ResortFactory.create(why_it_matters="Steep north faces. " * 12)

        content = Client().get(resort.get_absolute_url()).content.decode()

        description = html.unescape(_meta_description(content))
        assert len(description) <= 155
        assert description.endswith("…")

    def test_the_description_is_one_clean_line(self) -> None:
        """No newline or doubled space leaks from the lede into the meta tag."""
        resort = ResortFactory.create(name="Verbier", geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        description = _meta_description(content)
        assert "\n" not in description
        assert "  " not in description
        assert description == description.strip()


def _page_title(content: str) -> str:
    """Return the rendered <title> text, unescaped for '&'."""
    match = re.search(r"<title>([^<]*)</title>", content)
    return match.group(1).replace("&amp;", "&").strip() if match else ""


@pytest.mark.django_db
class TestResortSearchTerms:
    """SNOW-1122: title and description name the resort beside the search terms."""

    def test_title_with_locations_names_conditions_avalanche_and_weather(
        self,
    ) -> None:
        """A resort with forecasts gets all four target terms in its title."""
        resort = ResortFactory.create(name="Adelboden")
        ResortLocationFactory.create(
            resort=resort,
            location=LocationFactory.create(name="Adelboden", kind="VILLAGE"),
            role="BASE",
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        title = _page_title(content)
        assert title.startswith(
            "Adelboden avalanche forecast, snow & weather · Snowdesk"
        )

    def test_title_without_locations_does_not_promise_weather(self) -> None:
        """No Forecasts section, so "weather" stays out of the title."""
        resort = ResortFactory.create(name="Adelboden")

        content = Client().get(resort.get_absolute_url()).content.decode()

        title = _page_title(content)
        assert title.startswith("Adelboden avalanche forecast · Snowdesk")
        assert "weather" not in title

    def test_description_makes_no_danger_claim(self) -> None:
        """A resort has no danger of its own, rated day or not (25 Oct 2026)."""
        resort = ResortFactory.create(name="Adelboden")
        _todays_bulletin(resort.region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        description = _meta_description(content)
        assert description.startswith("Adelboden")
        assert "Danger" not in description
        assert "  " not in description

    def test_forecast_description_fits_a_search_snippet(self) -> None:
        """The longest branch stays inside the ~155-character snippet budget."""
        region = MicroRegionFactory.create(name="Bernese Oberland")
        resort = ResortFactory.create(name="Adelboden", region=region)
        ResortLocationFactory.create(
            resort=resort,
            location=LocationFactory.create(name="Adelboden", kind="VILLAGE"),
            role="BASE",
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        description = html.unescape(_meta_description(content))
        assert "Bernese Oberland bulletin" in description
        assert len(description) <= 155

    def test_body_carries_the_bulletin_heading(self) -> None:
        """The target terms appear in the visible page, not only the meta tags.

        SNOW-1156 retired the "Avalanche danger and mountain conditions"
        heading; the region row's own h2 carries "avalanche" (25 Oct 2026).
        """
        resort = ResortFactory.create(
            name="Adelboden", region=MicroRegionFactory.create(name="Frutigen")
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert re.search(
            r'<h2[^>]*id="resort-region-heading"[^>]*>\s*Avalanche bulletin',
            content,
        )
        assert "Frutigen" in content


def _json_ld(content: str) -> dict[str, Any]:
    """Return the page's parsed JSON-LD payload."""
    match = re.search(
        r'<script type="application/ld\+json"[^>]*>(.*?)</script>', content, re.S
    )
    assert match, "expected a JSON-LD script tag"
    payload: dict[str, Any] = json.loads(
        re.sub(r"\{#.*?#\}", "", match.group(1), flags=re.S)
    )
    return payload


@pytest.mark.django_db
class TestResortStructuredData:
    """SNOW-1123: the page emits schema.org SkiResort JSON-LD."""

    def test_payload_names_the_resort_its_url_and_its_address(self) -> None:
        """The core properties match the resort row."""
        region = MicroRegionFactory.create(name="Martigny – Verbier")
        resort = ResortFactory.create(
            name="Verbier",
            region=region,
            canton="VS",
            name_alt="4 Vallées",
            website="https://www.verbier4vallees.ch/",
            geocoded=True,
        )

        data = _json_ld(Client().get(resort.get_absolute_url()).content.decode())

        assert data["@context"] == "https://schema.org"
        assert data["@type"] == "SkiResort"
        assert data["name"] == "Verbier"
        assert data["alternateName"] == "4 Vallées"
        assert data["url"] == f"{settings.SITE_BASE_URL.rstrip('/')}/resorts/verbier/"
        assert data["address"]["@type"] == "PostalAddress"
        # SNOW-1509: the area's name (``area_label``), not the canton code.
        assert data["address"]["addressRegion"] == "Valais"
        assert data["address"]["addressCountry"] == (region.subregion.major.country)
        assert data["geo"] == {
            "@type": "GeoCoordinates",
            "latitude": 46.1,
            "longitude": 7.4,
        }
        assert data["sameAs"] == "https://www.verbier4vallees.ch/"
        assert data["containedInPlace"]["name"] == "Martigny – Verbier"
        assert data["subjectOf"]["url"].endswith(region.get_absolute_url())

    def test_an_austrian_resort_names_its_area_and_country(self) -> None:
        """SNOW-1509: a Tyrolean resort is addressed in Tyrol, AT — no canton."""
        resort = ResortFactory.create(
            name="Ischgl", region=non_swiss_micro_region(), canton=""
        )

        data = _json_ld(Client().get(resort.get_absolute_url()).content.decode())

        assert data["address"] == {
            "@type": "PostalAddress",
            "addressRegion": "Tyrol",
            "addressCountry": "AT",
        }

    def test_geo_comes_from_the_pin_location(self) -> None:
        """SNOW-1144: GeoCoordinates read the resort's Location, not the mirror."""
        pin = LocationFactory.create(anonymous=True, latitude=46.5, longitude=7.5)
        resort = ResortFactory.create(latitude=46.0, longitude=7.0, location=pin)

        data = _json_ld(Client().get(resort.get_absolute_url()).content.decode())

        assert (data["geo"]["latitude"], data["geo"]["longitude"]) == (46.5, 7.5)

    def test_touring_terrain_is_a_place_not_a_ski_resort(self) -> None:
        """A lift-less pass is not a SkiResort, so it is typed Place."""
        resort = ResortFactory.create(name="Grimsel", kind=Resort.Kind.TOURING_TERRAIN)

        data = _json_ld(Client().get(resort.get_absolute_url()).content.decode())

        assert data["@type"] == "Place"
        assert data["name"] == "Grimsel"

    def test_optional_properties_are_omitted_when_unset(self) -> None:
        """No coordinates, no alternate name, no website: no empty keys."""
        resort = ResortFactory.create(name="Verbier")

        data = _json_ld(Client().get(resort.get_absolute_url()).content.decode())

        assert "geo" not in data
        assert "alternateName" not in data
        assert "sameAs" not in data

    def test_a_script_close_in_the_name_cannot_break_out(self) -> None:
        """``</script>`` in a curated string is escaped inside the tag."""
        resort = ResortFactory.create(name="Evil</script><b>x</b>")

        content = Client().get(resort.get_absolute_url()).content.decode()

        block = content.split('<script type="application/ld+json"', 1)[1]
        block = block.split("</script>", 1)[0]
        assert "<\\/script>" in block
        assert _json_ld(content)["name"] == "Evil</script><b>x</b>"


def _valais_region(**kwargs: Any) -> MicroRegion:
    """Create a micro-region under CH-4 Valais, as Verbier's is."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH", name_en="Valais")
    subregion = SubRegionFactory.create(prefix="CH-41", major=major)
    return MicroRegionFactory.create(region_id="CH-4115", subregion=subregion, **kwargs)


def _eyebrow_text(content: str) -> str | None:
    """Return the rendered eyebrow's text, or None when there is none."""
    match = re.search(r'data-testid="resort-eyebrow"\s*>([^<]*)<', content)
    return html.unescape(match.group(1)).strip() if match else None


@pytest.mark.django_db
class TestResortHeader:
    """SNOW-1155: the header frame — eyebrow, title, tagline, two actions."""

    def test_eyebrow_names_alternative_name_canton_and_country(self) -> None:
        """All three parts render in order, joined by a middle dot."""
        resort = ResortFactory.create(
            name="Verbier", name_alt="Les 4 Vallées", region=_valais_region()
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _eyebrow_text(content) == "Les 4 Vallées · Valais · Switzerland"
        # A paragraph, not a heading: the page's one h1 is the name.
        assert re.search(r'<p\s+class="[^"]*"\s+data-testid="resort-eyebrow"', content)

    def test_eyebrow_names_a_non_swiss_area_and_its_country(self) -> None:
        """SNOW-1509: a Tyrolean resort reads "Tyrol · Austria", no canton."""
        resort = ResortFactory.create(
            name_alt="", region=non_swiss_micro_region(), canton=""
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _eyebrow_text(content) == "Tyrol · Austria"

    def test_eyebrow_omits_a_blank_alternative_name(self) -> None:
        """No name_alt means no leading part and no dangling separator."""
        resort = ResortFactory.create(name_alt="", region=_valais_region())

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _eyebrow_text(content) == "Valais · Switzerland"

    def test_eyebrow_omits_a_blank_canton(self) -> None:
        """A major region with no English name drops the canton part."""
        major = MajorRegionFactory.create(prefix="CH-9", country="CH", name_en="")
        region = MicroRegionFactory.create(
            region_id="CH-9111",
            subregion=SubRegionFactory.create(prefix="CH-91", major=major),
        )
        resort = ResortFactory.create(name_alt="Alt", region=region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _eyebrow_text(content) == "Alt · Switzerland"

    def test_eyebrow_omits_an_unknown_country(self) -> None:
        """A country code with no English name is left out, not shown raw."""
        major = MajorRegionFactory.create(prefix="DE-1", country="DE", name_en="Bayern")
        region = MicroRegionFactory.create(
            region_id="DE-1111",
            subregion=SubRegionFactory.create(prefix="DE-11", major=major),
        )
        resort = ResortFactory.create(name_alt="", region=region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _eyebrow_text(content) == "Bayern"

    def test_no_parts_means_no_eyebrow_element(self) -> None:
        """Every part blank renders no empty eyebrow."""
        major = MajorRegionFactory.create(prefix="XX-1", country="XX", name_en="")
        region = MicroRegionFactory.create(
            region_id="XX-1111",
            subregion=SubRegionFactory.create(prefix="XX-11", major=major),
        )
        resort = ResortFactory.create(name_alt="", region=region)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-eyebrow"' not in content
        assert 'data-testid="resort-heading"' in content

    def test_the_old_location_lines_are_gone(self) -> None:
        """The separate canton · region line no longer renders."""
        resort = ResortFactory.create(canton="VS", region=_valais_region())

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-location"' not in content

    def test_the_header_has_no_see_on_the_map_button(self) -> None:
        """SNOW-1627: the map card replaces the header's map button."""
        resort = ResortFactory.create(name="Verbier", geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        header = content[: content.index("</header>", content.index("resort-detail"))]
        assert "See on the map" not in content
        assert "/map/?resort=" not in header

    def test_the_reports_link_is_gone(self) -> None:
        """SNOW-807's "Reports near here on the map" was replaced (SNOW-1155)."""
        resort = ResortFactory.create(geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-observations"' not in content
        assert "panel=reports" not in content
        assert "Reports near here" not in content

    def test_actions_sit_beside_the_title_before_the_sections(self) -> None:
        """Save and Share are in the title row, above the sections."""
        resort = ResortFactory.create(geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        heading = content.index('data-testid="resort-heading"')
        actions = content.index('data-testid="resort-actions"')
        assert heading < actions < content.index('data-testid="resort-glance"')
        assert actions < content.index('data-testid="resort-favourite-toggle"')
        assert actions < content.index('data-testid="resort-share"')

    def test_save_and_share_are_icons_named_by_aria_labels(self) -> None:
        """Both round icons carry their names for a screen reader."""
        resort = ResortFactory.create(geocoded=True)
        client = Client()
        client.force_login(UserFactory.create())

        content = client.get(resort.get_absolute_url()).content.decode()

        actions = _section(content, "resort-actions")
        assert 'aria-label="Save resort"' in actions
        assert 'aria-label="Share"' in actions
        assert f'data-resort-share="{resort.get_absolute_url()}"' in actions
        assert _text(actions) == ""
        # Share's outcomes are the page's own words, hidden until needed.
        assert re.search(r'data-share-status="copied"\s+hidden', content)

    def test_the_old_all_resorts_link_is_gone(self) -> None:
        """SNOW-1627: the breadcrumb replaces the "All resorts" link above it."""
        resort = ResortFactory.create()

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-all-resorts-link"' not in content


@pytest.mark.django_db
class TestResortWhyItMatters:
    """The curated "why it matters" line on the resort page (SNOW-542).

    The field is curated over time rather than in one pass, so all three
    blank branches are behaviour worth pinning: staff get a curation hint,
    anonymous visitors get a register prompt (the empty slot is the most
    natural place on the page to ask for a sign-up), and a signed-in reader
    — who has no way to contribute copy — gets nothing at all.
    """

    def test_curated_line_is_the_lede(self) -> None:
        """SNOW-1627: a written line opens the page, and is not said twice."""
        resort = ResortFactory.create(
            why_it_matters="High plateau above Adelboden, own cable car."
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        lede = _section(content, "resort-lede")
        assert _text(lede) == "High plateau above Adelboden, own cable car."
        main = _section(content, "resort-detail")
        assert main.count("High plateau above Adelboden") == 1
        assert 'data-testid="resort-why-it-matters-signup"' not in content

    def test_the_signup_line_no_longer_opens_the_page(self) -> None:
        """SNOW-1627: the invitation sits in About, under the lede."""
        resort = ResortFactory.create(name="Haldigrat")

        content = Client().get(resort.get_absolute_url()).content.decode()

        signup = content.index('data-testid="resort-why-it-matters-signup"')
        assert content.index('data-testid="resort-lede"') < signup
        assert content.index('data-testid="resort-about"') < signup

    def test_blank_line_anonymous_prompts_register(self) -> None:
        """An anonymous visitor sees the register prompt, naming the resort."""
        resort = ResortFactory.create(name="Haldigrat")

        client = Client()
        response = client.get(resort.get_absolute_url())

        html = response.content.decode()
        assert 'data-testid="resort-why-it-matters-signup"' in html
        assert reverse("accounts:register") in html

    def test_blank_line_staff_shows_curation_hint(self) -> None:
        """Staff see the curation hint instead of the register prompt."""
        resort = ResortFactory.create()

        client = Client()
        client.force_login(UserFactory.create(is_staff=True))
        response = client.get(resort.get_absolute_url())

        html = response.content.decode()
        assert 'data-testid="resort-why-it-matters-hint"' in html
        assert "resort-why-it-matters-signup" not in html

    def test_blank_line_signed_in_reader_sees_nothing(self) -> None:
        """A signed-in non-staff reader gets no prompt — there is nowhere to send them."""
        resort = ResortFactory.create()

        client = Client()
        client.force_login(UserFactory.create(is_staff=False))
        response = client.get(resort.get_absolute_url())

        content = response.content.decode()
        assert "resort-why-it-matters" not in content
        # With no facts either, About would be empty, so it is left out.
        assert 'data-testid="resort-about"' not in content


@pytest.mark.django_db
class TestResortFacts:
    """The resort's facts on its page: the glance strip and About (SNOW-1627).

    The measures are the "At a glance" strip, whose four cells are always
    drawn — a missing fact is a dash. About lists the operator, other names
    and website, and never the staff notes. Every value is formatted by
    ``apps.public.resort_facts``, as on the map's sheet.
    """

    @staticmethod
    def _fully_curated() -> dict[str, object]:
        """Return kwargs setting every field the facts read."""
        return {
            "operator_name": "Zermatt Bergbahnen AG",
            "name_alt": "Matterhorn Paradise",
            "website": "https://www.zermatt.ch/",
            "notes": "Staff only: lift-served access to the Theodul glacier.",
            "num_lifts": 34,
            "num_runs": 53,
            "total_piste_km": 196.5,
            "base_elevation_m": 1620,
            "top_elevation_m": 3899,
            "typical_season_open": "11-23",
            "typical_season_close": "04-27",
        }

    def test_the_glance_strip_shows_the_four_measures(self) -> None:
        """Elevation, lifts, pistes and season, formatted as on the sheet."""
        resort = ResortFactory.create(**self._fully_curated())

        content = Client().get(resort.get_absolute_url()).content.decode()

        glance = _section(content, "resort-glance")
        assert "At a glance" in glance
        cells = {
            key: _text(_section(glance, f"resort-glance-{key}"))
            for key in ("elevation", "lifts", "piste", "season")
        }
        assert cells == {
            "elevation": "Elevation 1,620–3,899 m",
            "lifts": "Lifts 34",
            "piste": "Pistes 196.5 km",
            "season": "Season 23 Nov – 27 Apr",
        }

    def test_a_missing_fact_is_a_dash(self) -> None:
        """Every cell is drawn; one with no fact shows a dash, said in words."""
        resort = ResortFactory.create(num_lifts=4)

        content = Client().get(resort.get_absolute_url()).content.decode()

        elevation = _section(content, "resort-glance-elevation")
        assert "—" in elevation
        assert "Not known yet" in elevation
        assert "Lifts 4" == _text(_section(content, "resort-glance-lifts"))

    def test_a_one_sided_range_reads_from(self) -> None:
        """A base elevation with no top degrades to a one-sided reading."""
        resort = ResortFactory.create(
            base_elevation_m=1343, typical_season_open="12-14"
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert "from 1,343 m" in _section(content, "resort-glance-elevation")
        assert "from 14 Dec" in _section(content, "resort-glance-season")

    def test_zero_lifts_is_a_fact_not_a_dash(self) -> None:
        """A genuine zero is a fact; the cells test `is not None`."""
        resort = ResortFactory.create(num_lifts=0, total_piste_km=0.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _text(_section(content, "resort-glance-lifts")) == "Lifts 0"
        assert _text(_section(content, "resort-glance-piste")) == "Pistes 0 km"

    def test_about_lists_operator_other_names_and_website(self) -> None:
        """One <dl> under "About <name>": operator, other names, website."""
        resort = ResortFactory.create(name="Zermatt", **self._fully_curated())

        content = Client().get(resort.get_absolute_url()).content.decode()

        about = _section(content, "resort-about")
        assert "About Zermatt" in about
        assert about.count("<dl") == 1
        assert about.count("<dt") == 3
        for testid in ("operator", "other_names", "website"):
            assert f'data-testid="resort-facts-{testid}"' in about
        assert "Zermatt Bergbahnen AG" in about
        assert "Matterhorn Paradise" in about
        website = _section(about, "resort-facts-website")
        href = re.search(r'href="([^"]+)"', website)
        assert href is not None
        assert href.group(1) == self._fully_curated()["website"]
        assert "Official website" in website
        assert 'target="_blank"' in website

    def test_staff_notes_are_never_rendered(self) -> None:
        """Notes are for staff; the page leaves them out, row and text."""
        resort = ResortFactory.create(**self._fully_curated())

        for client in (Client(), Client()):
            content = client.get(resort.get_absolute_url()).content.decode()
            assert "Theodul glacier" not in content
            assert "resort-facts-notes" not in content
            client.force_login(UserFactory.create(is_staff=True))

    def test_nothing_curated_and_signed_in_omits_about(self) -> None:
        """No fact and no blank state to show renders no empty About card."""
        resort = ResortFactory.create()
        client = Client()
        client.force_login(UserFactory.create(is_staff=False))

        content = client.get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-about"' not in content
        # The glance strip still keeps its shape.
        assert content.count("Not known yet") == 4


@pytest.mark.django_db
class TestResortDatedPage:
    """SNOW-1164: the page takes a day, as the bulletin page does."""

    _DAY = datetime.date(2026, 2, 3)

    def _dated_url(self, resort: Resort, day: datetime.date | str) -> str:
        """Reverse the dated resort URL."""
        date_str = day if isinstance(day, str) else day.isoformat()
        return reverse(
            "public:resort_date", kwargs={"slug": resort.slug, "date_str": date_str}
        )

    def test_get_absolute_url_names_another_day(self) -> None:
        resort = ResortFactory.create()
        assert resort.get_absolute_url(self._DAY) == self._dated_url(resort, self._DAY)
        assert resort.get_absolute_url(timezone.localdate()) == reverse(
            "public:resort", kwargs={"slug": resort.slug}
        )

    def test_todays_dated_url_redirects_to_the_bare_one(self) -> None:
        resort = ResortFactory.create()
        response = Client().get(self._dated_url(resort, timezone.localdate()))
        assert response.status_code == 302
        assert response["Location"] == resort.get_absolute_url()

    def test_a_malformed_day_is_404(self) -> None:
        resort = ResortFactory.create()
        assert Client().get(self._dated_url(resort, "not-a-day")).status_code == 404

    def test_another_day_links_that_days_bulletin(self) -> None:
        """The region row links the region's page for the day shown."""
        region = MicroRegionFactory.create()
        resort = ResortFactory.create(region=region)
        content = Client().get(self._dated_url(resort, self._DAY)).content.decode()
        assert f'href="{region.get_absolute_url(self._DAY)}"' in content
        assert 'data-testid="day-windows-panel"' not in content

    def test_another_day_is_noindex_and_today_is_not(self) -> None:
        resort = ResortFactory.create()
        dated = Client().get(self._dated_url(resort, self._DAY)).content.decode()
        bare = Client().get(resort.get_absolute_url()).content.decode()
        assert 'name="robots" content="noindex' in dated
        assert 'name="robots"' not in bare

    def test_an_undescribed_listed_resort_is_noindex(self) -> None:
        """Hugo, 5 Dec 2026: a thin listed page stays out of search."""
        resort = ResortFactory.create(curated=False)
        content = Client().get(resort.get_absolute_url()).content.decode()
        assert 'name="robots" content="noindex' in content

    def test_a_described_listed_resort_is_indexed(self) -> None:
        """One describing fact makes a listed resort's page indexable."""
        resort = ResortFactory.create(curated=False, top_elevation_m=3842)
        content = Client().get(resort.get_absolute_url()).content.decode()
        assert 'name="robots"' not in content

    def test_today_names_the_bare_url_as_canonical(self) -> None:
        """Today's page is canonical at its bare URL; another day names none."""
        resort = ResortFactory.create()
        bare = Client().get(resort.get_absolute_url() + "?utm_source=x")
        dated = Client().get(self._dated_url(resort, self._DAY))
        canonical = (
            f'<link rel="canonical" href="'
            f'{settings.SITE_BASE_URL.rstrip("/")}{resort.get_absolute_url()}">'
        )
        assert canonical in bare.content.decode()
        assert 'rel="canonical"' not in dated.content.decode()

    def test_another_day_links_back_to_today(self) -> None:
        """SNOW-1165: the strip names the day and links to the bare URL."""
        resort = ResortFactory.create()
        content = Client().get(self._dated_url(resort, self._DAY)).content.decode()
        start = content.index('data-testid="another-day-strip"')
        strip = content[start : content.index("</div>", start)]
        assert "Showing Tue 3 Feb 2026" in strip
        assert f'<a href="{resort.get_absolute_url()}"' in strip
        assert "Back to today" in strip
        # Above the page, not inside the shared body.
        assert start < content.index('data-testid="resort-detail"')

    def test_today_has_no_strip(self) -> None:
        """SNOW-1165: the bare URL is today, so it carries no strip."""
        resort = ResortFactory.create()
        content = Client().get(resort.get_absolute_url()).content.decode()
        assert 'data-testid="another-day-strip"' not in content


@pytest.mark.django_db
@freeze_time(MIDDAY)
class TestUncuratedResortBody:
    """SNOW-1510: a resort listed before it is curated.

    It is promised its pin, its region and a forecast borrowed from the
    nearest fetched point, named under the card; it has no Mid or Top. The
    map's sheet leads with the status ladder; since SNOW-1627 the page does
    not draw it — its dashes and lede say what is known.
    """

    def _lender(self) -> Any:
        """Return a curated resort's point 1.1 km north of 46.1, 7.4, with a row."""
        point = LocationFactory.create(
            name="Mont Fort", latitude=46.11, longitude=7.4, elevation_m=3329.0
        )
        ResortLocationFactory.create(location=point, role="TOP")
        _todays_weather(point)
        return point

    def test_the_base_forecast_is_borrowed_and_named(self) -> None:
        """No row of its own: the nearest fetched point's week, named."""
        lender = self._lender()
        resort = ResortFactory.create(name="Bruson", geocoded=True, curated=False)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast-chip-base"' in content
        source = _section(content, "resort-forecast-source")
        assert " ".join(re.sub(r"<[^>]+>", "", source).split()) == (
            "Forecast for Mont Fort (3329 m), 1.1 km from the resort."
        )
        link = _section(content, "resort-forecast-provenance-base")
        assert f'href="{lender.get_absolute_url()}"' in link
        # SNOW-1628: the same first view asks for the resort's own weather,
        # and borrows meanwhile — nothing is fetched on the request path.
        assert resort.location is not None
        resort.location.refresh_from_db()
        assert resort.location.weather_requested_at is not None

    def test_an_uncurated_resort_shows_no_mid_or_top(self) -> None:
        """Its MID and TOP links are not points: they are not fetched."""
        self._lender()
        resort = ResortFactory.create(geocoded=True, curated=False)
        _todays_weather(_role_link(resort, "MID", elevation_m=2200.0))
        _role_link(resort, "TOP", elevation_m=3000.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast-chip-base"' in content
        assert 'data-testid="resort-forecast-chip-mid"' not in content
        assert 'data-testid="resort-forecast-chip-top"' not in content

    def test_a_base_with_its_own_row_reads_it(self) -> None:
        """A row of its own wins over borrowing, and names no source."""
        self._lender()
        resort = ResortFactory.create(geocoded=True, curated=False)
        assert resort.location is not None
        _todays_weather(resort.location)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-forecast-chip-base"' in content
        assert "resort-forecast-source" not in content

    def test_a_base_with_only_yesterdays_row_still_borrows(self) -> None:
        """SNOW-1636: yesterday's row is not a forecast of its own."""
        self._lender()
        resort = ResortFactory.create(geocoded=True, curated=False)
        assert resort.location is not None
        _yesterdays_weather(resort.location, 4.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert "resort-forecast-source" in content

    def test_a_curated_resort_never_borrows(self) -> None:
        """A curated resort with no row says so, rather than borrowing."""
        self._lender()
        resort = ResortFactory.create(geocoded=True)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert "resort-forecast-source" not in content
        assert 'data-testid="place-status-ladder"' not in content

    def test_the_ladder_leaves_the_page(self) -> None:
        """SNOW-1627: the page draws no ladder, even for a listed resort."""
        resort = ResortFactory.create(geocoded=True, curated=False)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="place-status-ladder"' not in content

    @staticmethod
    def _sheet(resort: Resort) -> str:
        """Return the resort's place sheet, as the map requests it."""
        url = reverse("public:resort_sheet_partial", kwargs={"slug": resort.slug})
        return Client().get(url, HTTP_HX_REQUEST="true").content.decode()

    def test_the_ladder_lights_located_alone_with_no_facts(self) -> None:
        """An undescribed resort has reached Located, and nothing more."""
        resort = ResortFactory.create(geocoded=True, curated=False)

        ladder = _section(self._sheet(resort), "place-status-ladder")
        assert re.findall(r'data-step="(\w+)"\s+data-reached', ladder) == ["located"]

    def test_a_fact_lights_described(self) -> None:
        """One describing fact set reaches Described; Curated stays dim."""
        resort = ResortFactory.create(geocoded=True, curated=False, num_lifts=4)

        ladder = _section(self._sheet(resort), "place-status-ladder")
        assert re.findall(r'data-step="(\w+)"\s+data-reached', ladder) == [
            "located",
            "described",
        ]

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            ("num_lifts", 0),
            ("num_runs", 12),
            ("total_piste_km", 30.0),
            ("base_elevation_m", 1500),
            ("top_elevation_m", 2500),
            ("typical_season_open", "12-01"),
            ("website", "https://example.com/"),
            ("why_it_matters", "Steep north faces above the village."),
        ],
    )
    def test_each_describing_fact_counts(self, field: str, value: Any) -> None:
        """Any one of the eight facts makes the resort described."""
        from apps.public.bulletin_panels import build_resort_body

        resort = ResortFactory.create(curated=False, **{field: value})

        body = build_resort_body(resort, TODAY)

        assert body["described"] is True
        assert body["ladder_reached"] == 2

    def test_typical_season_close_alone_does_not_describe(self) -> None:
        """The close date is not on the list; the open date is."""
        from apps.public.bulletin_panels import build_resort_body

        resort = ResortFactory.create(curated=False, typical_season_close="04-30")

        body = build_resort_body(resort, TODAY)

        assert body["described"] is False
        assert body["ladder_reached"] == 1
        assert body["listed"] is True


def _all_json_ld(content: str) -> list[dict[str, Any]]:
    """Return every JSON-LD payload on the page, parsed, in source order."""
    return [
        json.loads(re.sub(r"\{#.*?#\}", "", raw, flags=re.S))
        for raw in re.findall(
            r'<script type="application/ld\+json"[^>]*>(.*?)</script>', content, re.S
        )
    ]


@pytest.mark.django_db
class TestResortPageSections:
    """SNOW-1627: the stand-alone page's sections, in the signed-off order."""

    def test_the_sections_come_in_order(self) -> None:
        """Glance, map, About, conditions, nearby, then the sources line."""
        resort = ResortFactory.create(
            latitude=46.0, longitude=7.0, operator_name="Bergbahnen AG"
        )
        ResortFactory.create(latitude=46.01, longitude=7.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        order = [
            content.index(f'data-testid="{testid}"')
            for testid in (
                "resort-breadcrumb",
                "resort-heading",
                "resort-lede",
                "resort-glance",
                "resort-map",
                "resort-about",
                "resort-conditions",
                "resort-region",
                "resort-forecast",
                "resort-nearby",
                "resort-sources",
            )
        ]
        assert order == sorted(order)

    def test_the_conditions_name_the_day(self) -> None:
        """One "Conditions · <day>" eyebrow over the region row and forecast."""
        resort = ResortFactory.create()

        with freeze_time("2026-12-05 12:00:00+00:00"):
            content = Client().get(resort.get_absolute_url()).content.decode()

        heading = _section(content, "resort-conditions")
        assert "Conditions · Sat 5 Dec" in _text(heading)

    def test_the_breadcrumb_reaches_search_engines(self) -> None:
        """A BreadcrumbList follows the SkiResort, ending at the resort."""
        resort = ResortFactory.create(name="Verbier", canton="VS")
        base = settings.SITE_BASE_URL.rstrip("/")

        content = Client().get(resort.get_absolute_url()).content.decode()

        ski_resort, trail = _all_json_ld(content)
        assert ski_resort["@type"] == "SkiResort"
        assert trail["@type"] == "BreadcrumbList"
        assert [
            (item["position"], item["name"], item["item"])
            for item in trail["itemListElement"]
        ] == [
            (1, "Resorts", f"{base}/resorts/"),
            (2, "Switzerland", f"{base}/resorts/#country-ch"),
            (3, "Valais", f"{base}/resorts/#area-ch-valais"),
            (4, "Verbier", f"{base}/resorts/verbier/"),
        ]

    def test_the_ski_resort_carries_the_lede_as_its_description(self) -> None:
        """The structured data says what the page's first paragraph says."""
        resort = ResortFactory.create(why_it_matters="Steep north faces.")

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert _json_ld(content)["description"] == "Steep north faces."

    def test_a_script_close_in_the_breadcrumb_cannot_break_out(self) -> None:
        """The breadcrumb payload is escaped like the SkiResort's."""
        resort = ResortFactory.create(name="Evil</script><b>x")

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert "Evil</script>" not in content
        assert _all_json_ld(content)[1]["itemListElement"][-1]["name"] == (
            "Evil</script><b>x"
        )

    def test_a_pinned_resort_draws_the_map_card(self) -> None:
        """The card links to the map at the resort and loads MapLibre."""
        resort = ResortFactory.create(name="Verbier", latitude=46.1, longitude=7.2)

        content = Client().get(resort.get_absolute_url()).content.decode()

        card = _section(content, "resort-map")
        href = f"{reverse('public:map')}?resort={resort.slug}"
        assert f'href="{href}"' in _section(card, "resort-map-area")
        assert f'href="{href}"' in _section(card, "resort-map-link")
        assert "Open the map →" in card
        payload = re.search(
            r'<script id="resort-map-payload" type="application/json">(.*?)</script>',
            card,
        )
        assert payload is not None
        assert json.loads(payload.group(1))["center"] == [7.2, 46.1]
        assert 'id="resort-basemaps"' in card
        for script in ("maplibre-gl.min.js", "basemap_style_core.js", "resort_map.js"):
            assert f"js/{script}" in content
        assert "css/maplibre-gl.css" in content
        assert "(map)" in _text(_section(content, "resort-sources"))

    @override_settings(OPENFREEMAP_STYLE_URL="https://tiles.example/styles/liberty")
    def test_the_map_card_draws_the_winter_style_past_the_border(self) -> None:
        """A resort outside Switzerland gets the OSM layers, not a blank map."""
        resort = ResortFactory.create(name="Chamonix", latitude=45.92, longitude=6.87)

        content = Client().get(resort.get_absolute_url()).content.decode()

        container = re.search(r"<div[^>]*data-resort-map\b[^>]*>", content)
        assert container is not None
        assert 'data-osm-style-url="https://tiles.example/styles/liberty"' in (
            container.group(0)
        )
        assert "js/osm_clip_worker.js" in container.group(0)
        assert content.index("js/map_beyond_switzerland.js") < content.index(
            "js/resort_map.js"
        )

    def test_a_resort_with_no_pin_draws_no_map_card(self) -> None:
        """No pin, not on the map: no card, no MapLibre, no map credit."""
        resort = ResortFactory.create(latitude=None, longitude=None, location=None)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-map"' not in content
        assert "/map/?resort=" not in content
        assert "maplibre-gl" not in content
        assert "resort_map.js" not in content

    def test_nearby_lists_four_live_neighbours_with_their_level(self) -> None:
        """At most four, nearest first; itself and retired ones left out."""
        resort = ResortFactory.create(name="Here", latitude=46.0, longitude=7.0)
        ResortFactory.create(
            name="Retired", retired=True, latitude=46.001, longitude=7.0
        )
        near = [
            ResortFactory.create(
                name=f"Near {n}", latitude=46.0 + n / 100, longitude=7.0
            )
            for n in range(1, 6)
        ]
        RegionDayRatingFactory.create(
            region=near[0].region,
            date=timezone.localdate(),
            max_rating="considerable",
            source_bulletin=BulletinFactory.create(),
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        section = _section(content, "resort-nearby")
        items = re.findall(
            r'<a\s+href="([^"]+)"[^>]*data-testid="resort-nearby-item"', section
        )
        assert items == [r.get_absolute_url() for r in near[:4]]
        assert "Retired" not in section
        assert "/resorts/here/" not in section
        assert 'data-level="considerable"' in section
        assert "Considerable" in section
        assert "1 km · Valais" in _text(section)
        # The neighbours with no bulletin today draw the empty tile.
        assert section.count('data-testid="danger-tile-empty"') == 3

    def test_no_neighbours_means_no_section(self) -> None:
        """A resort alone in 40 km draws no empty "Resorts nearby"."""
        resort = ResortFactory.create(latitude=46.0, longitude=7.0)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-nearby"' not in content

    def test_the_query_count_stays_flat_as_neighbours_grow(
        self, django_assert_num_queries: Any
    ) -> None:
        """The neighbours' levels are read in one query, however many."""

        def neighbours(lat: float, count: int) -> Resort:
            resort = ResortFactory.create(latitude=lat, longitude=7.0)
            for n in range(count):
                neighbour = ResortFactory.create(
                    latitude=lat + (n + 1) / 200, longitude=7.0
                )
                RegionDayRatingFactory.create(
                    region=neighbour.region,
                    date=timezone.localdate(),
                    max_rating="moderate",
                    source_bulletin=BulletinFactory.create(),
                )
            return resort

        one = neighbours(45.0, 1)
        four = neighbours(47.0, 4)
        client = Client()
        client.get(neighbours(49.0, 1).get_absolute_url())  # warm the caches

        with CaptureQueriesContext(connection) as single:
            client.get(one.get_absolute_url())
        with django_assert_num_queries(len(single.captured_queries)):
            content = client.get(four.get_absolute_url()).content.decode()

        assert content.count('data-testid="resort-nearby-item"') == 4

    def test_the_sources_line_names_the_provider_and_the_area(self) -> None:
        """The bulletin's provider, and "All resorts in <area>" to the index."""
        resort = ResortFactory.create(canton="VS")
        RegionDayRatingFactory.create(
            region=resort.region,
            date=timezone.localdate(),
            max_rating="moderate",
            source="SLF",
            source_bulletin=BulletinFactory.create(),
        )

        content = Client().get(resort.get_absolute_url()).content.decode()

        sources = _section(content, "resort-sources")
        assert "SLF (avalanche bulletin)" in _text(sources)
        link = _section(sources, "resort-area-link")
        assert 'href="/resorts/#area-ch-valais"' in link
        assert _text(link) == "All resorts in Valais"

    def test_another_day_keeps_its_strip_and_the_layout(self) -> None:
        """The dated page has the "Showing …" strip over the same sections."""
        resort = ResortFactory.create(latitude=46.0, longitude=7.0)
        ResortFactory.create(latitude=46.01, longitude=7.0)
        day = timezone.localdate() - datetime.timedelta(days=3)

        content = Client().get(resort.get_absolute_url(day)).content.decode()

        assert 'data-testid="another-day-strip"' in content
        for testid in (
            "resort-breadcrumb",
            "resort-lede",
            "resort-glance",
            "resort-map",
            "resort-conditions",
            "resort-nearby",
        ):
            assert f'data-testid="{testid}"' in content, testid


@pytest.mark.django_db
class TestResortPageRequestsWeather:
    """SNOW-1628: opening a listed resort's page asks for its own weather."""

    def test_a_listed_resort_page_stamps_its_pin(self) -> None:
        """The page renders as before; the pin is now requested."""
        resort = ResortFactory.create(curated=False, latitude=45.92, longitude=6.87)

        response = Client().get(resort.get_absolute_url())

        assert response.status_code == 200
        assert resort.location is not None
        resort.location.refresh_from_db()
        assert resort.location.weather_requested_at is not None

    def test_a_curated_resort_page_requests_nothing(self) -> None:
        """A curated resort fetches its own already."""
        resort = ResortFactory.create(curated=True, latitude=46.02, longitude=7.75)

        Client().get(resort.get_absolute_url())

        assert resort.location is not None
        resort.location.refresh_from_db()
        assert resort.location.weather_requested_at is None


@pytest.mark.django_db
class TestResortSnowDepth:
    """SNOW-1725: the depth measured at SLF's stations, below the weather."""

    def _verbier(self) -> Resort:
        """A Swiss resort, 1,500–3,300 m, with a neighbour so Nearby draws."""
        ResortFactory.create(name="Neighbour", latitude=46.11, longitude=7.23)
        return ResortFactory.create(
            name="Verbier",
            latitude=46.0963,
            longitude=7.2286,
            base_elevation_m=1500,
            top_elevation_m=3300,
        )

    def _stations(self) -> None:
        """A high station listed first, so the order is the page's own."""
        SnowStationFactory.create(
            label="Lac des Vaux",
            latitude=46.105,
            longitude=7.2286,
            elevation_m=2550,
            snow_depth_cm=96,
        )
        SnowStationFactory.create(
            label="Les Ruinettes",
            latitude=46.10,
            longitude=7.2286,
            elevation_m=2200,
            snow_depth_cm=72,
        )

    def test_two_stations_below_the_weather_low_first(self) -> None:
        """Name over height on the left, depth on the right; after Conditions, before Nearby."""
        resort = self._verbier()
        self._stations()

        content = Client().get(resort.get_absolute_url()).content.decode()

        card = content.index('data-testid="resort-snow-depth"')
        assert content.index('data-testid="resort-conditions"') < card
        assert card < content.index('data-testid="resort-nearby"')
        section = _section(content, "resort-snow-depth")
        assert _text(section) == (
            "Snow depth • SLF Les Ruinettes 2,200 m 72 cm Lac des Vaux 2,550 m 96 cm"
        )
        assert (
            'href="https://www.slf.ch/en/services-and-products/slf-data-service/"'
            in section
        )

    def test_no_station_in_range_means_no_card(self) -> None:
        """Nothing within 12 km: no empty "Snow depth"."""
        resort = self._verbier()
        SnowStationFactory.create(latitude=46.5, longitude=7.2286, elevation_m=2200)

        content = Client().get(resort.get_absolute_url()).content.decode()

        assert 'data-testid="resort-snow-depth"' not in content

    def test_another_days_page_shows_no_depth(self) -> None:
        """A depth is today's: a dated page carries none."""
        resort = self._verbier()
        self._stations()
        yesterday = timezone.localdate() - datetime.timedelta(days=1)

        content = (
            Client()
            .get(
                reverse(
                    "public:resort_date",
                    kwargs={"slug": resort.slug, "date_str": yesterday.isoformat()},
                )
            )
            .content.decode()
        )

        assert 'data-testid="resort-snow-depth"' not in content
