"""
tests/public/test_scan_views.py — the scan page and its local fragment (SNOW-1773).

Covers ``apps.public.views.scan_sticker`` (rendered, tagged) and
``apps.public.views.scan_local``: Verbier's danger and card on load, the
map link, the strings and the script, no position anywhere in the page;
then the fragment's HTMX guard, its private no-store headers, its
coordinate checks, a nearby resort, the region past every resort, and the
map's own words off the map.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache
from django.template.loader import render_to_string
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.bulletins.models import RegionDayRating
from apps.design_system._component_fixtures import SCAN_BODY_VARIANTS
from apps.public import views
from apps.public.views import SCAN_STICKER_TARGET
from apps.regions.models import Resort
from tests.factories import (
    BulletinFactory,
    LocationFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
    following_days,
)

pytestmark = pytest.mark.django_db

SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


def _verbier(top_snow: list[float] | None = None) -> Resort:
    """Return Verbier, rated Moderate today, with a Base and a Top week."""
    today = timezone.localdate()
    region = MicroRegionFactory.create(
        region_id="CH-4115", name="Martigny-Verbier", boundary=SQUARE
    )
    resort = ResortFactory.create(
        name="Verbier", region=region, latitude=46.1, longitude=7.23
    )
    RegionDayRatingFactory.create(
        region=region,
        date=today,
        max_rating=RegionDayRating.Rating.MODERATE,
        source_bulletin=BulletinFactory.create(
            render_model={
                "version": 1,
                "traits": [
                    {
                        "problems": [
                            {"comment_html": "<p>Weak layers above 2,200 m.</p>"}
                        ]
                    }
                ],
                "prose": {},
            }
        ),
    )
    for role, height, snow in (
        ("BASE", 1500.0, [0.0] * 6),
        ("TOP", 3292.0, top_snow or [0.0] * 6),
    ):
        location = LocationFactory.create(elevation_m=height, name=f"{role} point")
        ResortLocationFactory.create(
            resort=resort, location=location, role=role, is_primary=role == "BASE"
        )
        WeatherFactory.create(
            location=location,
            snowfall_sum=0.0,
            wind_speed_10m_max=20.0,
            wind_direction_10m_dominant=225.0,
            freezing_level_height=2900.0,
        )
        following_days(location, today, [0] * 6, snow=snow)
    return resort


def _page(client: Client) -> str:
    """Return the tagged scan page's HTML."""
    response = client.get(SCAN_STICKER_TARGET)
    assert response.status_code == 200
    return response.content.decode()


def _local(client: Client, **params: Any) -> Any:
    """GET the local fragment as HTMX."""
    return client.get(
        reverse("public:scan_local"), params, headers={"HX-Request": "true"}
    )


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """Start every test without a rendered body left by another."""
    cache.clear()


class TestScanPage:
    """The page on load: Verbier."""

    def test_verbier_danger_and_weather(self, client: Client) -> None:
        """Name, eyebrow, level, the bulletin's line and the weather card."""
        _verbier()

        html = _page(client)

        assert 'data-testid="scan-title"' in html
        assert "Verbier" in html
        assert "Today ·" in html
        assert 'data-testid="scan-danger-tile"' in html
        assert "Moderate" in html
        assert "Weak layers above 2,200 m." in html
        assert 'data-testid="scan-weather"' in html
        assert "No snow forecast this week" in html
        assert "Freezing level 2,900 m" in html
        assert "Terrain. Conditions. Tours." in html
        assert "BASE point, 1,500" in " ".join(html.split())

    def test_danger_line_names_the_problem_and_where(self, client: Client) -> None:
        """A typed problem: "Wind slabs, all aspects above 2,000 m."."""
        _verbier()
        bulletin = RegionDayRating.objects.get().source_bulletin
        assert bulletin is not None
        bulletin.render_model["traits"][0]["problems"][0].update(
            {
                "problem_type": "wind_slab",
                "aspects": ["N", "NE", "E", "SE", "S", "SW", "W", "NW"],
                "elevation": {"lower": 2000, "upper": None},
            }
        )
        bulletin.save(update_fields=["render_model"])

        html = _page(client)

        assert "Wind slabs, all aspects above 2,000\u00a0m." in html
        assert "Weak layers above 2,200 m." not in html

    def test_danger_line_is_one_sentence_in_full(self, client: Client) -> None:
        """The first sentence, whole, under the tile and level word."""
        _verbier()
        bulletin = RegionDayRating.objects.get().source_bulletin
        assert bulletin is not None
        bulletin.render_model["traits"][0]["problems"][0]["comment_html"] = (
            "<p>Wind slabs above 2,200 m are easily released. Mostly small.</p>"
        )
        bulletin.save(update_fields=["render_model"])

        html = _page(client)

        assert "Wind slabs above 2,200 m are easily released." in html
        assert "Mostly small." not in html
        assert "line-clamp" not in html

    def test_long_first_sentence_is_not_cut(self, client: Client) -> None:
        """A first sentence past the widget's 280 characters still shows whole."""
        _verbier()
        bulletin = RegionDayRating.objects.get().source_bulletin
        assert bulletin is not None
        sentence = "Wind slabs " + "above the tree line " * 20 + "are touchy."
        bulletin.render_model["traits"][0]["problems"][0]["comment_html"] = (
            f"<p>{sentence} Mostly small.</p>"
        )
        bulletin.save(update_fields=["render_model"])

        html = " ".join(_page(client).split())

        assert len(sentence) > 280
        assert sentence in html
        assert "Mostly small." not in html

    def test_map_card_sits_under_the_title(self, client: Client) -> None:
        """Verbier's map card comes straight after the title, before danger."""
        _verbier()

        html = _page(client)

        assert (
            html.index('data-testid="scan-title"')
            < html.index('data-testid="scan-map-card"')
            < html.index('data-testid="scan-danger-tile"')
        )
        assert "© swisstopo" in html

    def test_map_card_waits_for_the_page(self, client: Client) -> None:
        """No picture: the card holds the place and the map loads after the page."""
        _verbier()

        html = _page(client)
        start = html.rindex("<a", 0, html.index('data-testid="scan-map-card"'))
        card = html[start : html.index(">", start)]

        assert "aspect-[720/298]" in card
        assert "data-scan-map" in card
        assert "ch.swisstopo.basemap-winter.vt/style.json" in card
        assert "js/maplibre-gl.min.js" in card
        assert "data-osm-style-url=" in card
        assert "js/map_beyond_switzerland.js" in card
        assert "data-contour-worker-url" not in card
        assert '<script src="/static/js/maplibre-gl.min.js' not in html
        assert "js/scan_map.js" in html
        assert "img/scan/" not in html

    def test_body_is_built_once_then_read_back(
        self, client: Client, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A second visit reads the rendered body back instead of rebuilding."""
        _verbier()
        calls: list[object] = []
        real = views.build_resort_scan

        def counting(*args: Any, **kwargs: Any) -> Any:
            """Count builds, then build."""
            calls.append(args)
            return real(*args, **kwargs)

        monkeypatch.setattr(views, "build_resort_scan", counting)

        first, second = _page(client), _page(client)

        assert len(calls) == 1
        assert 'data-testid="scan-danger-tile"' in first
        assert 'data-testid="scan-danger-tile"' in second

    def test_a_new_release_rebuilds_the_body(
        self, client: Client, settings: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The cached body is keyed on the release, so a deploy shows its own."""
        _verbier()
        calls: list[object] = []
        real = views.build_resort_scan

        def counting(*args: Any, **kwargs: Any) -> Any:
            """Count builds, then build."""
            calls.append(args)
            return real(*args, **kwargs)

        monkeypatch.setattr(views, "build_resort_scan", counting)
        _page(client)
        settings.RELEASE_VERSION = "next"
        _page(client)

        assert len(calls) == 2

    def test_title_names_the_place_and_the_day(self, client: Client) -> None:
        """The tab reads "Verbier · Wed 30 Dec", not a generic title."""
        _verbier()
        day = timezone.localdate()

        html = _page(client)

        assert f"<title>Verbier · {day:%a} {day.day} {day:%b}" in html
        assert "Today's conditions" not in html.split("</title>")[0]

    def test_contour_band(self, client: Client) -> None:
        """The header carries the contour band."""
        _verbier()

        assert "contour-band" in _page(client)

    def test_open_the_map_is_centred(self, client: Client) -> None:
        """The anchor CTA carries text-center, like the button under it."""
        _verbier()

        html = _page(client)

        anchor = html[
            html.index('id="scan-open-map"') - 400 : html.index('id="scan-open-map"')
        ]
        assert "text-center" in anchor

    def test_some_snow_is_stated(self, client: Client) -> None:
        """Under five centimetres: the weather card says how much."""
        _verbier([2.0, 1.0, 0.0, 0.0, 0.0, 0.0])

        html = _page(client)

        assert 'data-testid="scan-weather"' in html
        assert "3 cm of snow forecast this week" in html
        assert "No snow forecast this week" not in html

    def test_snow_card(self, client: Client) -> None:
        """Five centimetres at the top: the snow card."""
        _verbier([2.0, 3.0, 0.0, 0.0, 0.0, 0.0])

        html = _page(client)

        assert 'data-testid="scan-snow"' in html
        assert 'data-testid="scan-weather"' not in html
        # One total, the height in its line, no key with no bar for yesterday.
        assert html.count('data-testid="snow-week-total"') == 1
        assert 'data-testid="snow-week-point-total"' not in html
        assert "(3,292 m)" in html
        assert "</span>yesterday</span>" not in html
        # SNOW-1797: the accuracy link under the chart.
        assert 'data-testid="snow-week-accuracy-link"' in html
        assert reverse("public:forecast_accuracy") in html
        # The week's weather at the village, one row under it.
        assert 'data-testid="scan-week"' in html
        assert html.count('data-testid="scan-weather-day"') == 7
        assert 'data-testid="scan-weather-place"' in html
        assert "BASE point, 1,500" in " ".join(html.split())
        assert 'data-testid="scan-weather-line"' not in html

    def test_buttons_and_script(self, client: Client) -> None:
        """The tagged map link, the locate button, its strings and its script."""
        _verbier()

        html = _page(client)

        assert (
            'href="/map/?resort=verbier&amp;utm_source=sticker&amp;utm_medium=print'
            '&amp;utm_campaign=stickers-2026"'
        ) in html
        assert 'data-action="scan-locate"' in html
        assert "Show me local conditions" in html
        assert 'id="scan-strings-template"' in html
        assert "Location is off" in html
        assert "js/scan.js" in html
        assert "js/htmx.min.js" in html
        assert 'data-local-url="/partials/scan/local/"' in html

    def test_no_position_and_no_unfurl(self, client: Client) -> None:
        """The page never asks for or carries a position, and is noindex."""
        _verbier()

        html = _page(client)

        assert "geolocation" not in html
        assert "lat=" not in html
        assert 'content="noindex, nofollow"' in html
        assert "og:title" not in html

    def test_empty_database(self, client: Client) -> None:
        """No Verbier: the page still renders, with nothing in its body."""
        html = _page(client)

        assert 'data-testid="scan-body"' not in html


class TestScanLocal:
    """``/partials/scan/local/``."""

    def test_plain_request_is_refused(self, client: Client) -> None:
        """Not HTMX: 400."""
        response = client.get(
            reverse("public:scan_local"), {"lat": "46.1", "lon": "7.2"}
        )

        assert response.status_code == 400

    @pytest.mark.parametrize(
        "params",
        [
            {},
            {"lat": "x", "lon": "7"},
            {"lat": "91", "lon": "7"},
            {"lat": "46", "lon": "nan"},
        ],
    )
    def test_bad_position_is_refused(
        self, client: Client, params: dict[str, str]
    ) -> None:
        """A missing, unreadable or impossible position: 400."""
        assert _local(client, **params).status_code == 400

    def test_is_private_and_never_stored(self, client: Client) -> None:
        """A body that says where the reader is never sits in a shared cache."""
        _verbier()

        cache_control = _local(client, lat="46.13", lon="7.25")["Cache-Control"]

        assert "private" in cache_control
        assert "no-store" in cache_control

    def test_nearby_resort(self, client: Client) -> None:
        """Four kilometres from Zermatt: Zermatt, "Near you", the map on it."""
        _verbier()
        zermatt = ResortFactory.create(name="Zermatt", latitude=46.02, longitude=7.75)

        response = _local(client, lat="46.0", lon="7.74")
        html = response.content.decode()

        assert response.status_code == 200
        assert "Zermatt" in html
        assert "Near you ·" in html
        assert f"/map/?resort={zermatt.slug}&amp;" in html
        assert 'data-action="scan-locate"' not in html

    def test_region_past_every_resort(self, client: Client) -> None:
        """Beyond 30 km of any resort but inside a region: the region."""
        region = MicroRegionFactory.create(
            region_id="CH-9999", name="Far region", boundary=SQUARE
        )
        ResortFactory.create(name="Elsewhere", latitude=47.5, longitude=9.0)
        location = LocationFactory.create(
            latitude=46.4, longitude=7.4, name="Col point", elevation_m=2400.0
        )
        region.centroid_location = location
        region.save(update_fields=["centroid_location"])
        WeatherFactory.create(location=location)

        html = _local(client, lat="46.45", lon="7.45").content.decode()

        assert region.name in html
        assert "#CH-9999" in html
        assert 'data-testid="scan-forecast-source"' in html
        assert "(2400 m)" in html or "(2,400 m)" in html
        assert "km from you." in html

    def test_off_the_map(self, client: Client) -> None:
        """Outside every region: Verbier again, in the map's own words."""
        _verbier()

        html = _local(client, lat="51.5", lon="-0.12").content.decode()

        assert "Verbier" in html
        assert "Off the map" in html
        assert "Your location is outside the mapped regions." in html
        assert 'data-action="scan-locate"' in html

    def test_off_the_map_banner_is_as_wide_as_the_cards(self, client: Client) -> None:
        """The banner fills the column, not the floating banner's own width."""
        _verbier()

        html = _local(client, lat="51.5", lon="-0.12").content.decode()
        tag = html[html.index('id="scan-offmap"') :]
        tag = tag[: tag.index(">")]

        assert "w-full" in tag
        assert "max-w-md" not in tag
        assert "100vw" not in tag


def test_map_weather_is_drawn_as_the_map_draws_it() -> None:
    """No boxed badge: the symbol, the temperature, the mark and the height."""
    context = SCAN_BODY_VARIANTS[0]["context"]

    html = render_to_string("public/partials/_scan_body.html", context)

    assert html.count('data-testid="scan-map-badge"') == 3
    assert "map-weather-label__height" in html
    assert "1494&nbsp;m" in html
    assert "rounded-pill bg-card" not in html
