"""
tests/public/test_home_card_links.py — every homepage link lands somewhere.

The homepage's feature cards once linked to a 404 (Routes, with no example
route set on staging) and to a sign-in wall (Share trip plans). These tests
follow every internal link on the rendered homepage, as the visitor who
would click it, and fail on any that does not end on a 200 page or that
bounces a signed-out visitor to sign in.

Covers:
  - Signed out, with no example route: every link ends on a 200, and none
    redirects to sign-in.
  - Signed out, with the example route and the example trip set: the
    same, and the cards open the example route, Martigny–Verbier, the Mont
    Fort weather point on the map (SNOW-1603) and the example trip's share
    page (SNOW-1604), with no sign-in.
  - With an example trip set, the Trips card opens /trips/example/ signed
    out and signed in; with none, Help signed out and My trips signed in.
  - The Routes card falls back to the map with no example route.
  - The Ask Claude card opens the /claude/ page (SNOW-1606).
  - A second homepage request reads the card targets from the cache.
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urlsplit

import pytest
from django.conf import settings
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.public.views import HOME_CARD_TARGETS_CACHE_KEY, HOME_WEATHER_SHORT_ID
from tests.factories import (
    LocationFactory,
    MicroRegionFactory,
    RouteShareFactory,
    TripFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _fresh_card_targets() -> None:
    """Drop the cached card targets, so each test reads its own rows."""
    cache.delete(HOME_CARD_TARGETS_CACHE_KEY)


class _HrefCollector(HTMLParser):
    """Collect the ``href`` of every ``<a>`` in a document, in order."""

    def __init__(self) -> None:
        """Start with no links collected."""
        super().__init__()
        self.hrefs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record an anchor's href.

        Args:
            tag: The element name.
            attrs: The element's attributes.

        """
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.hrefs.append(href)


def _internal_links(content: str) -> list[str]:
    """Return the homepage's internal page links, deduplicated, fragment off.

    Static files, other hosts, ``mailto:`` and bare fragments are
    left out: they are not pages this site routes.

    Args:
        content: The rendered homepage.

    Returns:
        Each internal path (with its query string), once, in page order.

    """
    collector = _HrefCollector()
    collector.feed(content)
    links: list[str] = []
    for href in collector.hrefs:
        parts = urlsplit(href)
        if parts.scheme or parts.netloc or not parts.path.startswith("/"):
            continue
        # MEDIA_URL is "/" in development, so it would match every path.
        if parts.path.startswith(settings.STATIC_URL):
            continue
        link = parts.path + (f"?{parts.query}" if parts.query else "")
        if link not in links:
            links.append(link)
    return links


def _card_href(content: str, testid: str) -> str:
    """Return the href of the first link inside a homepage feature card.

    Args:
        content: The rendered homepage.
        testid: The card's ``data-testid``.

    Returns:
        The card's link.

    """
    card = content.split(f'data-testid="{testid}"', 1)[1]
    collector = _HrefCollector()
    collector.feed(card)
    return collector.hrefs[0]


def _assert_every_link_lands(client: Client) -> None:
    """Follow every internal homepage link and fail on a dead one.

    A link to the sign-in page itself (the header's Sign in) is the one
    allowed to end there; any other that ends on sign-in is a wall.

    Args:
        client: The client, signed in or not, to follow the links as.

    """
    sign_in = reverse("accounts:sign_in")
    links = _internal_links(client.get("/").content.decode())
    assert links, "the homepage rendered no internal links"
    for link in links:
        response = client.get(link, follow=True)
        assert response.status_code == 200, f"{link} ends on {response.status_code}"
        if not link.startswith(sign_in):
            final = response.redirect_chain[-1][0] if response.redirect_chain else link
            assert not urlsplit(final).path.startswith(sign_in), (
                f"{link} sends the visitor to sign in"
            )


class TestEveryHomepageLinkLands:
    """No homepage link ends on an error or, signed out, on sign-in."""

    def test_signed_out_with_nothing_set(self, client: Client) -> None:
        """With no example route and no weather point, every link lands."""
        _assert_every_link_lands(client)

    def test_signed_out_with_the_examples_set(self, client: Client) -> None:
        """With the examples and the weather point set, every link lands.

        The example trip's link among them: /trips/example/ lands on its
        share page, a 200 with no sign-in (SNOW-1604).
        """
        RouteShareFactory.create(example=True)
        TripFactory.create(example=True)
        MicroRegionFactory.create(
            region_id="CH-4115",
            centroid_location=LocationFactory.create(short_id=HOME_WEATHER_SHORT_ID),
        )

        assert reverse("trips:example") in _internal_links(
            client.get("/").content.decode()
        )
        _assert_every_link_lands(client)

    def test_signed_in(self, client: Client) -> None:
        """A signed-in reader's links land too, My trips among them."""
        client.force_login(UserFactory.create())

        _assert_every_link_lands(client)


class TestCardDestinations:
    """Each feature card opens the page that shows what it promises."""

    def test_routes_card_opens_the_example_route(self, client: Client) -> None:
        """While an example route is set, the Routes card opens it."""
        RouteShareFactory.create(example=True)

        href = _card_href(client.get("/").content.decode(), "home-feature-route")

        assert href == reverse("routes:example")

    def test_routes_card_falls_back_to_the_map(self, client: Client) -> None:
        """With no example route, the Routes card opens the map, not a 404."""
        href = _card_href(client.get("/").content.decode(), "home-feature-route")

        assert href == reverse("public:map")

    def test_conditions_card_opens_martigny_verbier(self, client: Client) -> None:
        """The bulletin map's picture is CH-4115 open, so its link opens it."""
        href = _card_href(client.get("/").content.decode(), "home-feature-conditions")

        assert href == f"{reverse('public:map')}#CH-4115"

    def test_forecast_card_opens_the_weather_point(self, client: Client) -> None:
        """The 7-day forecasts card opens a weather point on the map."""
        href = _card_href(client.get("/").content.decode(), "home-feature-weather")

        assert href == f"{reverse('public:map')}?weather={HOME_WEATHER_SHORT_ID}"

    def test_trips_card_opens_help_when_signed_out(self, client: Client) -> None:
        """Signed out, the Trips card opens Help on routes and trips."""
        href = _card_href(client.get("/").content.decode(), "home-feature-trip")

        assert href == f"{reverse('public:help')}#help-topic-routes"

    def test_trips_card_opens_my_trips_when_signed_in(self, client: Client) -> None:
        """Signed in, the Trips card opens My trips."""
        client.force_login(UserFactory.create())

        href = _card_href(client.get("/").content.decode(), "home-feature-trip")

        assert href == reverse("trips:list")

    def test_trips_card_opens_the_example_trip_signed_out(self, client: Client) -> None:
        """SNOW-1604: while an example trip is set, the card opens it."""
        TripFactory.create(example=True)

        href = _card_href(client.get("/").content.decode(), "home-feature-trip")

        assert href == reverse("trips:example")

    def test_trips_card_opens_the_example_trip_signed_in(self, client: Client) -> None:
        """The example is for every reader, not My trips, while it is set."""
        TripFactory.create(example=True)
        client.force_login(UserFactory.create())

        href = _card_href(client.get("/").content.decode(), "home-feature-trip")

        assert href == reverse("trips:example")

    def test_ask_claude_card_opens_the_claude_page(self, client: Client) -> None:
        """SNOW-1606: the Ask Claude picture opens /claude/, a 200 for anyone."""
        href = _card_href(client.get("/").content.decode(), "home-feature-mcp")

        assert href == reverse("public:claude")
        assert client.get(href).status_code == 200


class TestCardTargetsAreCached:
    """The homepage keeps its query baseline (monitor_query_counts)."""

    def test_a_second_request_reads_the_cache(self, client: Client) -> None:
        """Inside the cache window the homepage asks no card-target query."""
        client.get("/")

        with CaptureQueriesContext(connection) as queries:
            client.get("/")

        sql = " ".join(q["sql"] for q in queries.captured_queries)
        assert "routes_routeshare" not in sql
        assert "trips_trip" not in sql
