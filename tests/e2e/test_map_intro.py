"""tests/e2e/test_map_intro.py — The intro opens at its link and from "?"; the tour is behind "?".

The first-launch intro (#map-intro, SNOW-1729) says what Snowdesk does. It
replaced "What's the plan?". /map/?intro opens it on any device and leaves
the address bar; its cards swipe sideways under dots (CSS scroll-snap,
which only a real browser lays out); Get started lands on the map; the "?"
menu's "Where to start" opens it again. The coachmark tour is help mode's
"Walkthrough", reached through "?": its second step selects a region on
the real map (SNOW-1118), which only a browser running map.js can show.

Smoke test — one user journey, mirroring docs/testing-scenarios.md.
Read docs/client-side-tests.md before adding anything here: the suite
is capped, and bin/e2e-lint enforces the cap.

Scenario: 1, MS7, MS8
"""

from __future__ import annotations

import re

from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer


def test_the_intro_and_the_tour_are_behind_help(
    live_server: LiveServer,
    page: Page,
    _load_test_data: None,
) -> None:
    """?intro opens the intro; Get started leaves the map; "?" reaches it and the tour."""
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    # No service worker: one cannot intercept the load or outlive the test.
    page.add_init_script(
        "Object.defineProperty(navigator, 'serviceWorker', "
        "{ value: undefined, configurable: true });"
    )
    page.goto(f"{live_server.url}/map/?intro")
    intro = page.locator("#map-intro")
    expect(intro).to_be_visible()
    expect(page).not_to_have_url(re.compile(r"[?&]intro"))
    page.locator("[data-intro-cards]").evaluate(
        "el => el.scrollTo({ left: el.scrollWidth })"
    )
    expect(page.locator('[data-intro-card="ai"]')).to_be_in_viewport()
    expect(page.locator("[data-intro-dot]").last).to_have_class(re.compile(r"--on"))
    page.locator("#map-intro-start").click()
    expect(intro).to_be_hidden()

    page.locator("#map-help-toggle").click()
    page.locator('[data-help-menu="welcome"]').click()
    expect(intro).to_be_visible()
    page.keyboard.press("Escape")

    page.locator("#map-help-toggle").click()
    page.locator('[data-help-menu="help-mode"]').click()
    page.locator("#map-help-mode-tour").click()
    expect(page.locator("#map-help-step-count")).to_contain_text(
        "Step 1 of", ignore_case=True
    )
    page.locator("#map-help-next").click()
    expect(page.locator("#map-help-tooltip-title")).to_have_text("Tap a region")
    expect(page).to_have_url(re.compile(r"#\w"))
    assert page_errors == [], f"JS errors: {page_errors}"
