"""tests/e2e/test_favourites.py — A signed-in user drops a favourite pin on the map and it persists.

Smoke test — one user journey, mirroring docs/testing-scenarios.md.
Read docs/client-side-tests.md before adding anything here: the suite
is capped, and bin/e2e-lint enforces the cap.

SNOW-1486 adds the same journey at a phone viewport, where the layout is
what is under test and only a real browser lays it out: Saved opens as
the 12px-inset card at its fit, no taller than half the screen, its
handle takes it to full under the date row and a drag down closes it,
and Help and New pin are as tall as their content.

SNOW-1485: the hold test drops the pin by holding a finger on the map,
which needs MapLibre's real canvas and real touch events (sent through a
Chromium CDP session; Playwright's touchscreen only taps).

The add flow drops the pin with Place pin and opens the form from the
bar's Save pin, the pin still shown (Hugo, 25 Nov 2026).

Scenario: P14, 12c, 12d
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import Page, ViewportSize

from apps.locations.models import Location
from tests.e2e.conftest import FavouritesPage


def _navigate_home(page: Page, live_server_url: str) -> None:
    """Navigate to / and wait for the map to finish its boot fetch."""
    page.goto(f"{live_server_url}/map/")
    page.wait_for_load_state("domcontentloaded")
    # SNOW-794: `state="attached"`, not the default "visible". The scrubber
    # is hidden while the day the map is showing is off its track, and it is
    # not rendered below 640px at all. SNOW-1431 put today on the track in
    # every month, but `data-state="ready"` is still set on a hidden element,
    # and it is the ratings-loaded signal this wait actually wants;
    # visibility never was.
    page.wait_for_selector('#season-scrubber[data-state="ready"]', state="attached")
    page.wait_for_function(
        "() => typeof MAP !== 'undefined' && MAP !== null && MAP.loaded()"
    )


# Polls the map's favourites source for the AUTHORITATIVE pin — the one the
# drain replayed — rather than the optimistic `pending` feature the sheet
# renders straight away. Reading the source once races that fetch: reliable
# locally, flaky in CI where the create round trip is slower.
_AUTHORITATIVE_PIN_JS = """() => {
    const src = MAP.getSource('favourites');
    if (!src) return false;
    const data = src.serialize().data;
    return (data.features || []).some(
        (f) => f.properties && f.properties.name === 'Test Peak'
               && !f.properties.pending,
    );
}"""


# A phone in a browser: the card's heights are fractions of this one.
_PHONE = ViewportSize(width=390, height=844)
_INSET = 12


def _open_saved_places(page: Page) -> None:
    """Open Saved › Places: the Saved tab, then the Places row."""
    page.click("#phone-tab-saved")
    page.click('#subject-saved-sheet [data-panel-open="saved-places"]')
    page.wait_for_selector("#favourite-sheet:not([hidden])")


def _card_box(page: Page, selector: str, height: float | None = None) -> Any:
    """Return the card's box once it has settled, at `height` px if given.

    The card's height transitions between detents, and again when its rows
    land after its loading line, so the box is read once ten frames in a
    row agree (and match `height`). The predicate returns a plain boolean:
    one that returned a Promise read as truthy at once, so the old wait
    never waited. Its 12px insets are asserted.
    """
    page.wait_for_function(
        """([s, h]) => {
            const box = document.querySelector(s)?.getBoundingClientRect();
            const seen = (window.__cardBoxSeen ??= {});
            const last = seen[s];
            const same = !!box && !!last && box.height > 0
                && Math.abs(box.height - last.height) < 0.5;
            seen[s] = { height: box ? box.height : 0, run: same ? last.run + 1 : 0 };
            return seen[s].run >= 10 && (h === null || Math.abs(box.height - h) < 3);
        }""",
        arg=[selector, height],
        polling="raf",
    )
    box = page.locator(selector).bounding_box()
    assert box is not None
    assert box["x"] == pytest.approx(_INSET, abs=1)
    assert _PHONE["width"] - box["x"] - box["width"] == pytest.approx(_INSET, abs=1)
    return box


def _drag_handle(page: Page, selector: str, dy: float) -> None:
    """Drag the sheet's grab handle `dy` px (negative is up)."""
    handle = page.locator(f"{selector} [data-sheet-handle]").first.bounding_box()
    assert handle is not None
    x, y = handle["x"] + handle["width"] / 2, handle["y"] + handle["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y + dy, steps=8)
    page.mouse.up()


@pytest.mark.django_db(transaction=True)
def test_signed_in_add_flow_creates_favourite(
    favourites_page: FavouritesPage, django_db_blocker: Any
) -> None:
    """Add -> pan -> name -> Save creates a Favourite at the map's centre."""
    page = favourites_page.page
    _navigate_home(page, favourites_page.live_server_url)

    # Saved › Places' +, Place pin (the pin drops), then Save pin: the form.
    _open_saved_places(page)
    page.locator("[data-panel-add]:visible").click()
    page.click('#map-hold-bar [data-action="place-pin"]')
    page.click('#map-hold-bar [data-action="place-confirm"]:visible')
    page.wait_for_selector("#favourite-create-form")
    page.wait_for_selector("#map-place-pin:not([hidden])")

    # MAP.setCenter fires a real pan's 'moveend'; the map moves under the pin.
    page.evaluate("() => MAP.setCenter([7.6, 46.2])")
    page.wait_for_function(
        "() => { "
        "const el = document.querySelector('#favourite-create-form input[name=lat]'); "
        "return el && Math.abs(parseFloat(el.value) - 46.2) < 0.01; "
        "}"
    )

    page.fill("#favourite-name-input", "Test Peak")
    # SNOW-479: Save routes through the client mutation queue, not htmx.
    page.wait_for_function(
        "() => typeof window.pwaMutationQueue === 'object'"
        " && typeof window.pwaDb === 'object'"
    )
    page.click("#favourite-create-form button[type=submit]")

    page.wait_for_function(_AUTHORITATIVE_PIN_JS)

    with django_db_blocker.unblock():
        pin = Location.objects.get(
            favourites__user=favourites_page.account.user, favourites__name="Test Peak"
        )
        assert pin.latitude == pytest.approx(46.2, abs=0.01)
        assert pin.longitude == pytest.approx(7.6, abs=0.01)


@pytest.mark.django_db(transaction=True)
def test_phone_sheets_are_one_card(favourites_page: FavouritesPage) -> None:
    """Saved at ½ or less, full under the date row, then shut; Help and New pin fit."""
    page = favourites_page.page
    page.set_viewport_size(_PHONE)
    _navigate_home(page, favourites_page.live_server_url)
    half = _PHONE["height"] * 0.5
    row = page.locator("#map-utility-cluster").bounding_box()
    assert row is not None
    full = _PHONE["height"] - _INSET - (row["y"] + row["height"])

    _open_saved_places(page)
    # Half fits the content, up to half the screen: a short Saved list
    # stops where it ends.
    at_half = _card_box(page, "#favourite-sheet")
    assert at_half["height"] <= half + 1
    _drag_handle(page, "#favourite-sheet", -250)
    page.wait_for_selector("#favourite-sheet[data-detent=full]")
    at_full = _card_box(page, "#favourite-sheet")
    # Every sheet's full stops just under the date row (one mechanic).
    assert row["y"] + row["height"] <= at_full["y"]
    assert at_full["height"] <= full
    _drag_handle(page, "#favourite-sheet", 600)
    page.wait_for_selector("#favourite-sheet", state="hidden")

    page.click("#map-help-toggle")
    help_card = _card_box(page, "#map-help-menu > .map-tour-offer-card")
    # As tall as its rows, which with the walkthrough's two pass half.
    assert help_card["height"] <= full
    page.click("#map-help-menu [data-action=help-menu-close]")
    page.wait_for_selector("#map-help-menu", state="hidden")

    _open_saved_places(page)
    page.locator("[data-panel-add]:visible").click()
    page.click('#map-hold-bar [data-action="place-pin"]')
    page.click('#map-hold-bar [data-action="place-confirm"]:visible')
    page.wait_for_selector("#favourite-create-form")
    new_pin = _card_box(page, "#favourite-sheet")
    assert new_pin["height"] < half
    assert new_pin["height"] <= full


@pytest.mark.django_db(transaction=True)
def test_hold_on_the_map_then_save_pin(
    favourites_page: FavouritesPage, django_db_blocker: Any
) -> None:
    """Hold -> the held point under the pin -> pan -> Save pin -> Save."""
    page = favourites_page.page
    _navigate_home(page, favourites_page.live_server_url)
    box = page.locator("#map canvas").bounding_box()
    assert box is not None
    x, y = box["width"] / 2 + 60, box["height"] / 3
    held = page.evaluate(f"() => MAP.unproject([{x}, {y}]).toArray()")
    cdp = page.context.new_cdp_session(page)
    cdp.send("Emulation.setTouchEmulationEnabled", {"enabled": True})
    point = {"x": box["x"] + x, "y": box["y"] + y}
    cdp.send("Input.dispatchTouchEvent", {"type": "touchStart", "touchPoints": [point]})
    page.wait_for_selector("#map-hold-bar:not([hidden])")
    cdp.send("Input.dispatchTouchEvent", {"type": "touchEnd", "touchPoints": []})
    centre = page.evaluate("() => MAP.getCenter().toArray()")
    assert centre == pytest.approx(held, abs=1e-4)

    # Fine-tune, then hand over: the form opens on the panned point.
    page.evaluate("() => MAP.setCenter([7.6, 46.2])")
    page.click('#map-hold-bar [data-hold-action="save-pin"]')
    page.wait_for_selector("#favourite-create-form")
    page.fill("#favourite-name-input", "Test Peak")
    page.wait_for_function("() => typeof window.pwaMutationQueue === 'object'")
    page.click("#favourite-create-form button[type=submit]")
    page.wait_for_function(_AUTHORITATIVE_PIN_JS)

    with django_db_blocker.unblock():
        pin = Location.objects.get(favourites__name="Test Peak")
        assert pin.latitude == pytest.approx(46.2, abs=0.01)
        assert pin.longitude == pytest.approx(7.6, abs=0.01)
