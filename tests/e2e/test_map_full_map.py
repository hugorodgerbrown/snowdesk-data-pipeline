"""tests/e2e/test_map_full_map.py — A reader hides every map control with one header roundel, and brings them back.

Smoke test — one user journey, mirroring docs/testing-scenarios.md.
Read docs/client-side-tests.md before adding anything here: the suite
is capped, and bin/e2e-lint enforces the cap.

Here for what jsdom cannot answer (SNOW-1597): that MapLibre's real canvas
grows into the room the hidden controls and tabs leave, that a real turn
of the map draws the header's compass and its press brings the map back to
north, that the choice survives a reload before the first paint, and
(SNOW-1605) that the corner credits show on entry and at the reload, and
a real drag folds them. The
toggle's rules and wiring are in tests/js/test_map_full_map_core.js and
tests/js/test_map_full_map.js; the markup and CSS in tests/map/test_map_page.py.

Scenario: MS11
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer

from tests.e2e.conftest import FavouritesPage


def test_full_map_on_a_phone_signed_out(live_server: LiveServer, page: Page) -> None:
    """The controls go, the canvas grows, the compass comes and goes, and it sticks."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{live_server.url}/map/")
    page.wait_for_function("() => window.pwaMapFullMap && MAP && MAP.loaded()")
    before = page.evaluate("MAP.getCanvas().clientHeight")
    page.locator("#map-full-toggle").click()
    expect(page.locator("#map-full-toggle")).to_have_attribute("aria-pressed", "true")
    controls = (
        "#map-utility-cluster",
        "#map-controls-br",
        "#map-legend",
        "#phone-tabbar",
    )
    for hidden in (*controls, "#nav-sign-in"):
        expect(page.locator(hidden)).to_be_hidden()
    expect(page.locator("#map-full-locate")).to_be_visible()
    expect(page.locator("#map-full-compass")).to_be_hidden()
    expect(page.locator("#map-full-credits")).to_have_text(re.compile(r"\S"))
    page.wait_for_function(
        f"() => MAP.getCanvas().clientHeight > {before}"
        " && Math.abs(MAP.getCanvas().getBoundingClientRect().bottom - innerHeight) < 2"
    )

    page.evaluate("MAP.rotateTo(40, { duration: 0 })")
    expect(page.locator("#map-full-compass")).to_be_visible()
    page.locator("#map-full-compass").click()
    page.wait_for_function("() => Math.abs(MAP.getBearing()) < 0.5")
    expect(page.locator("#map-full-compass")).to_be_hidden()

    page.reload()
    expect(page.locator("#map-controls-br")).to_be_hidden()
    page.wait_for_function("() => window.pwaMapFullMap")
    expect(page.locator("#map-full-toggle")).to_have_attribute("aria-pressed", "true")
    page.locator("#map-full-toggle").click()
    for shown in (*controls, "#nav-sign-in"):
        expect(page.locator(shown)).to_be_visible()
    expect(page.locator("#map-full-credits")).to_be_hidden()


def test_full_map_credits_fold_at_a_drag(live_server: LiveServer, page: Page) -> None:
    """SNOW-1605: the corner credits show in full map, a real drag folds them, a reload shows them."""
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto(f"{live_server.url}/map/")
    page.wait_for_function("() => window.pwaMapFullMap && MAP && MAP.loaded()")
    page.locator("#map-full-toggle").click()
    corner = page.locator("#map-full-credits")
    expect(page.locator("#map-full-credits-toggle")).to_be_visible()
    expect(corner).to_have_text(re.compile(r"\S"))
    expect(corner).to_be_visible()
    page.mouse.move(200, 400)
    page.mouse.down()
    page.mouse.move(120, 300, steps=5)
    page.mouse.up()
    expect(corner).to_be_hidden()
    page.reload()
    page.wait_for_function("() => window.pwaMapFullMap")
    expect(corner).to_be_visible()


@pytest.mark.django_db(transaction=True)
def test_full_map_on_a_desktop_takes_the_sidebar(
    favourites_page: FavouritesPage,
) -> None:
    """Full map hides the sidebar, account menu and all, and gives it back (SNOW-1774)."""
    page = favourites_page.page
    page.set_viewport_size({"width": 1280, "height": 800})
    page.goto(f"{favourites_page.live_server_url}/map/")
    page.wait_for_function("() => window.pwaMapFullMap")
    page.locator("#map-full-toggle").click()
    expect(page.locator("#phone-tabbar")).to_be_hidden()
    expect(page.locator("#map-full-locate")).to_be_visible()
    expect(page.locator("#subscriber-menu-toggle")).to_be_hidden()
    page.locator("#map-full-toggle").click()
    for shown in ("#phone-tabbar", "#side-nav-help", "#subscriber-menu-toggle"):
        expect(page.locator(shown)).to_be_visible()
