"""tests/e2e/test_map_tour_offer.py — A first-time visitor is asked "What's the plan?" once the map settles, and finds the tour behind "?".

A first visit opens on "What's the plan?" (SNOW-1573; from 18 Nov 2026 it
landed on help mode, and before that on the "Explore Snowdesk" card,
SNOW-1230). "Just show me the map" leaves the plain map. The coachmark tour
is help mode's "Walkthrough", reached through "?". The tour's second step selects a region on the real map
(SNOW-1118), which only a browser running map.js can show, and lets it go on
the step after.

Smoke test — one user journey, mirroring docs/testing-scenarios.md.
Read docs/client-side-tests.md before adding anything here: the suite
is capped, and bin/e2e-lint enforces the cap.

Scenario: 1, MS7, MS8
"""

from __future__ import annotations

import re

import pytest
from playwright.sync_api import Page, expect
from pytest_django.live_server_helper import LiveServer


@pytest.mark.shows_tour_offer
def test_first_visit_asks_whats_the_plan_and_the_tour_is_behind_help(
    live_server: LiveServer,
    page: Page,
    _load_test_data: None,
) -> None:
    """The map opens clean; the card follows it; "?" reaches the tour."""
    page_errors: list[str] = []
    page.on("pageerror", lambda err: page_errors.append(str(err)))
    # No service worker: one cannot intercept the load or outlive the test.
    page.add_init_script(
        "Object.defineProperty(navigator, 'serviceWorker', "
        "{ value: undefined, configurable: true });"
    )
    page.goto(f"{live_server.url}/map/")
    card = page.locator("#map-tour-offer")
    bar = page.locator("#map-help-mode-bar")
    expect(card).to_be_hidden()

    expect(card).to_be_visible(timeout=15_000)
    expect(card).to_contain_text("What’s the plan?")
    expect(bar).to_be_hidden()
    page.locator("#map-tour-offer-close").click()
    expect(card).to_be_hidden()
    expect(bar).to_be_hidden()

    page.locator("#map-help-toggle").click()
    page.locator('[data-help-menu="help-mode"]').click()
    page.locator("#map-help-mode-tour").click()
    expect(page.locator("#map-help-overlay")).to_be_visible()
    expect(page.locator("#map-help-step-count")).to_contain_text(
        "Step 1 of", ignore_case=True
    )
    page.locator("#map-help-next").click()
    expect(page.locator("#map-help-tooltip-title")).to_have_text("Tap a region")
    expect(page).to_have_url(re.compile(r"#\w"))
    page.locator("#map-help-next").click()
    expect(page).not_to_have_url(re.compile(r"#\w"))
    stored = page.evaluate("() => localStorage.getItem('snowdesk.map.tour-offer')")
    assert stored == "dismissed"
    assert page_errors == [], f"JS errors: {page_errors}"
