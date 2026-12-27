"""
tests/map/test_map_intro.py — the first-launch intro on /map/ (SNOW-1729).

#map-intro (public/partials/_map_intro.html) says what Snowdesk does: eight
picture cards, each a heading and one line, then Get started. It replaced
"What's the plan?" (#map-tour-offer). Covers:
  - the intro renders hidden, with its headline and Get started;
  - eight cards in order while the weather page is open to the reader
    (``weather_page`` flag, or staff), seven without the weather map;
  - the weather map's picture is the loop over its still;
  - the dots are buttons, labelled "Card n of 8", the first current;
  - each Show me renders only while its guide has something to show;
  - "What's the plan?" is gone;
  - every still the map page draws fits under the service worker's
    page-image cap, so the shell warm keeps them all for an offline first
    launch.

What the intro does in a browser is covered in tests/js/test_map_intro.js
and tests/js/test_map_intro_core.js.
"""

from __future__ import annotations

import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.http import HttpRequest
from django.test import Client, RequestFactory
from django.urls import reverse
from waffle.testutils import override_flag

from apps.public.map_shared import INTRO_CARDS, intro_cards
from tests.factories import (
    MicroRegionFactory,
    ResortFactory,
    RouteShareFactory,
    UserFactory,
)

EIGHT_HEADINGS = [
    "Avalanche bulletins",
    "7-day forecasts",
    "Weather map",
    "Terrain",
    "Routes",
    "Alerts",
    "Offline maps",
    "Snowdesk & AI",
]

# static/js/sw.js's PAGE_IMAGE_LIMIT: the most images one page's warm keeps.
SW_PAGE_IMAGE_LIMIT = 100


def _map_html(client: Client | None = None) -> str:
    """Return /map/'s HTML."""
    return (client or Client()).get(reverse("public:map")).content.decode()


def _intro(content: str) -> str:
    """Return #map-intro's markup, from its opening tag to Get started's foot."""
    match = re.search(
        r'<div\s+id="map-intro".*?class="map-intro-foot">.*?</div>', content, re.DOTALL
    )
    assert match is not None, "#map-intro should render on /map/"
    return match.group(0)


def _card(intro: str, key: str) -> str:
    """Return one card's markup by key."""
    match = re.search(rf'<li[^>]*data-intro-card="{key}".*?</li>', intro, re.DOTALL)
    assert match is not None, f"no {key} card"
    return match.group(0)


def _headings(intro: str) -> list[str]:
    """Return the cards' headings, in order."""
    return re.findall(r'<h3 class="[^"]*">([^<]*)</h3>', intro)


@pytest.mark.django_db
class TestIntroRenders:
    """The intro is on the map page, hidden, with its copy."""

    def test_hidden_with_headline_and_get_started(self) -> None:
        """Hidden in the HTML; the headline and Get started are there."""
        content = _map_html()
        opening = re.search(r'<div\s+id="map-intro"[^>]*>', content)
        assert opening is not None
        assert re.search(r"\shidden[\s>]", opening.group(0))
        intro = _intro(content)
        assert "Know your line before you leave." in intro
        assert "avi-savvy" not in intro
        start = re.search(
            r'<button[^>]*id="map-intro-start"[^>]*>\s*Get started\s*</button>', intro
        )
        assert start is not None
        assert 'type="button"' in start.group(0)

    @override_flag("weather_page", active=True)
    def test_eight_cards_in_order_with_the_weather_page_open(self) -> None:
        """With the weather page open to the reader, all eight cards, in order."""
        intro = _intro(_map_html())
        assert _headings(intro) == EIGHT_HEADINGS
        assert intro.count("data-intro-dot") == 8
        assert "Live bulletins across Switzerland, France, Austria, Italy." in intro
        assert (
            "Add Snowdesk to your AI chat and ask about conditions and routes." in intro
        )

    @override_flag("weather_page", active=True)
    def test_the_dots_are_labelled_buttons(self) -> None:
        """One button a card, labelled by its place, the first current."""
        intro = _intro(_map_html())
        dots = re.findall(r"<button[^>]*data-intro-dot[^>]*>", intro, re.DOTALL)
        assert len(dots) == 8
        assert all('type="button"' in dot for dot in dots)
        labels = [re.findall(r'aria-label="([^"]*)"', dot) for dot in dots]
        assert labels == [[f"Card {n} of 8"] for n in range(1, 9)]
        assert ['aria-current="true"' in dot for dot in dots] == [True] + [False] * 7
        assert 'class="map-intro-dots" aria-hidden' not in intro

    @override_flag("weather_page", active=False)
    def test_no_weather_card_without_the_weather_page(self) -> None:
        """Off the weather_page flag, the weather map's card is not rendered."""
        intro = _intro(_map_html())
        assert _headings(intro) == [h for h in EIGHT_HEADINGS if h != "Weather map"]
        assert 'data-intro-card="weather-map"' not in intro
        assert intro.count("data-intro-dot") == 7
        assert "weather.mp4" not in intro

    @override_flag("weather_page", active=False)
    def test_staff_see_the_weather_card(self) -> None:
        """Staff can always open the weather page, so they see its card."""
        client = Client()
        client.force_login(UserFactory.create(is_staff=True))
        assert 'data-intro-card="weather-map"' in _intro(_map_html(client))

    @override_flag("weather_page", active=True)
    def test_the_weather_card_is_the_loop_over_its_still(self) -> None:
        """A muted, looping, inline video whose poster is the still."""
        card = _card(_intro(_map_html()), "weather-map")
        video = re.search(r"<video[^>]*>", card, re.DOTALL)
        assert video is not None
        tag = video.group(0)
        for attribute in ("muted", "loop", "playsinline", "data-intro-loop"):
            assert attribute in tag
        assert "autoplay" not in tag
        assert 'poster="/static/img/intro/weather-map.webp"' in tag
        assert 'src="/static/img/intro/weather.mp4"' in card

    def test_each_card_draws_its_picture(self) -> None:
        """A card other than the weather map draws its still as an <img>."""
        intro = _intro(_map_html())
        assert 'src="/static/img/intro/hero.webp"' in intro
        assert 'src="/static/img/intro/bulletins.webp"' in _card(intro, "bulletins")
        assert 'src="/static/img/intro/ai.webp"' in _card(intro, "ai")

    def test_whats_the_plan_is_gone(self) -> None:
        """SNOW-1729: the intro replaced "What's the plan?"."""
        content = _map_html()
        assert 'id="map-tour-offer"' not in content
        assert "What’s the plan?" not in content
        assert "Just show me the map" not in content

    @override_flag("weather_page", active=True)
    def test_the_stills_fit_under_the_service_workers_image_cap(self) -> None:
        """Every image the page draws is warmed, so none may be past the cap."""
        content = _map_html()
        images = set(
            re.findall(
                r'(?:src|poster)=["\']([^"\'\s]+\.(?:svg|png|webp|jpe?g|gif))', content
            )
        )
        assert "/static/img/intro/weather-map.webp" in images
        assert len(images) <= SW_PAGE_IMAGE_LIMIT


@pytest.mark.django_db
class TestShowMe:
    """Each Show me renders only while its guide has something to show."""

    def test_forecasts_starts_the_resort_walkthrough(self) -> None:
        """The resort walkthrough needs nothing seeded: it leads with search."""
        card = _card(_intro(_map_html()), "forecasts")
        assert 'data-intro-show-me="resort"' in card
        assert "Show me" in card

    def test_bulletins_needs_a_popular_resort(self) -> None:
        """No popular resort, no region to open, no Show me."""
        card = _card(_intro(_map_html()), "bulletins")
        assert "data-intro-show-me" not in card

    def test_bulletins_opens_a_popular_resorts_region(self) -> None:
        """A popular resort with a pin gives the bulletins card its Show me."""
        region = MicroRegionFactory.create(region_id="CH-4115", name="Martigny-Verbier")
        ResortFactory.create(name="Verbier", region=region, geocoded=True)
        card = _card(_intro(_map_html()), "bulletins")
        assert 'data-intro-show-me="region"' in card

    def test_routes_has_no_show_me_without_an_example(self) -> None:
        """No example route set, no link."""
        card = _card(_intro(_map_html()), "routes")
        assert "data-intro-show-me" not in card

    def test_routes_links_to_the_example_once_set(self) -> None:
        """While an example route is set, Routes' Show me links to it."""
        RouteShareFactory.create(example=True)
        card = _card(_intro(_map_html()), "routes")
        assert re.search(
            rf'<a[^>]*href="{reverse("routes:example")}"[^>]*data-intro-show-me="example"',
            card,
            re.DOTALL,
        )

    @pytest.mark.parametrize("has_example", [True, False])
    def test_routes_opens_the_routes_panel_with_the_bar_by_subject(
        self, has_example: bool
    ) -> None:
        """SNOW-1756: each side of the bar's gate has its own Show me."""
        if has_example:
            RouteShareFactory.create(example=True)
        with override_flag("phone_tabs", active=True):
            card = _card(_intro(_map_html()), "routes")
        shown = re.findall(
            r'data-intro-show-me="(\w+)"\s+data-phone-gate="(\w+)"', card
        )
        assert ("routes", "in") in shown
        assert (("example", "out") in shown) is has_example
        without = _card(_intro(_map_html()), "routes")
        assert 'data-intro-show-me="routes"' not in without

    @pytest.mark.parametrize(
        "key", ["weather-map", "terrain", "alerts", "offline", "ai"]
    )
    def test_the_other_cards_have_none(self, key: str) -> None:
        """Only bulletins, forecasts and routes have a guide today."""
        with override_flag("weather_page", active=True):
            card = _card(_intro(_map_html()), key)
        assert "data-intro-show-me" not in card


def test_the_cards_run_in_the_order_of_the_bar_by_subject() -> None:
    """SNOW-1756: bulletins, weather, terrain, routes, as the tabs are."""
    keys = [key for key, _, _ in INTRO_CARDS]
    order = [
        keys.index(key) for key in ("bulletins", "weather-map", "terrain", "routes")
    ]
    assert order == sorted(order)


@pytest.mark.django_db
class TestIntroCards:
    """``intro_cards`` hands the template keys, pictures and Show mes only."""

    def _request(self) -> HttpRequest:
        """Return an anonymous GET of /map/."""
        request = RequestFactory().get("/map/")
        request.user = AnonymousUser()
        return request

    @override_flag("weather_page", active=True)
    def test_every_card_with_every_guide(self) -> None:
        """All eight, each {key, image, show_me}, every Show me available."""
        cards = intro_cards(self._request(), has_example=True, has_popular=True)
        assert [c["key"] for c in cards] == [key for key, _, _ in INTRO_CARDS]
        assert all(set(c) == {"key", "image", "show_me"} for c in cards)
        assert {c["key"]: c["show_me"] for c in cards if c["show_me"]} == {
            "bulletins": "region",
            "forecasts": "resort",
            "routes": "example",
        }
        assert all(c["image"].startswith("img/intro/") for c in cards)

    @override_flag("weather_page", active=False)
    def test_without_the_guides_or_the_weather_page(self) -> None:
        """Seven cards; only the resort walkthrough is left to show."""
        cards = intro_cards(self._request(), has_example=False, has_popular=False)
        assert "weather-map" not in [c["key"] for c in cards]
        assert [c["show_me"] for c in cards if c["show_me"]] == ["resort"]
