"""
tests/offline/test_sprite_failure_keeps_map.py — a map symbol sheet that
won't load keeps the map drawn and says so (SNOW-1531).

On 18 Nov 2026 Hugo's map on staging drew plain grey with only the region
outlines, online, over a full tile cache. One failed sprite fetch
reproduces it: MapLibre reports it as a style-level error before the style
has loaded, and map.js's SNOW-483 handler took that for "there is no
usable style" and swapped in the blank fallback.

The subject is the failure as it arrived: the service worker's passive
basemap cache holding the winter style with its ``sprite`` pointing at a
file that 404s. It needs the worker's cache and a real MapLibre load, so
it lives here rather than in jsdom (tests/js/test_map_sprite_notice.js
holds the decision itself). The 404 is served by the live server, so the
test does not lean on which sprite versions swisstopo still keeps.

Scenario: none — a resilience check on the map's own load, not a journey.
"""

from __future__ import annotations

import pytest
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from tests.offline.conftest import OfflineMapPage

# The swisstopo winter style, as config/settings/base.py BASEMAP_STYLES
# names it.
_WINTER_STYLE = (
    "https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json"
)

# The fraction of the canvas that is drawn basemap; the same floor
# test_downloaded_area_renders_offline.py measured for "it drew".
_DREW = 0.15


def test_a_sprite_that_will_not_load_keeps_the_map_and_says_so(
    offline_map_page: OfflineMapPage,
) -> None:
    """A cached style whose sprite 404s draws the map and shows the toast."""
    surface = offline_map_page
    page = surface.page
    surface.choose_basemap("swisstopo_winter")

    dead_sprite = surface.live_server_url + "/static/snow-1531-missing/sprite"
    page.evaluate(
        """async ([styleUrl, sprite]) => {
            const style = await (await fetch(styleUrl)).json();
            style.sprite = sprite;
            const cache = await caches.open('snowdesk-basemap-v1');
            await cache.put(styleUrl, new Response(JSON.stringify(style), {
                headers: { 'content-type': 'application/json' },
            }));
        }""",
        [_WINTER_STYLE, dead_sprite],
    )

    mark = surface.network.mark()
    page.reload()
    page.wait_for_load_state("load")
    try:
        page.wait_for_selector("#map-sprite-toast:not(.hidden)", timeout=30_000)
    except PlaywrightTimeoutError:
        # Red three times on 30 Nov 2026 in CI and never locally, with
        # nothing to say why: name what the map was doing instead.
        state = page.evaluate(
            """() => {
                const map = window.snowdeskMap;
                const style = map && map.style;
                return {
                    map: !!map,
                    styleName: style && style.stylesheet && style.stylesheet.name,
                    sprite: style && style.stylesheet && style.stylesheet.sprite,
                    styleLoaded: !!(map && map.isStyleLoaded()),
                    controller: navigator.serviceWorker.controller
                        && navigator.serviceWorker.controller.scriptURL,
                    online: window.pwaConnectivity
                        && window.pwaConnectivity.isOnline
                        && window.pwaConnectivity.isOnline(),
                };
            }"""
        )
        pytest.fail(
            f"no sprite toast within 30 s; map {state}\n  {surface.diagnostics()}\n"
            f"{surface.network.report(mark)}"
        )
    surface.wait_for_map_idle(timeout=30_000)

    name = page.evaluate("() => window.snowdeskMap.getStyle().name")
    assert name != "snowdesk-offline-fallback", surface.diagnostics()
    assert page.evaluate("() => window.snowdeskMap.getStyle().sprite") == dead_sprite, (
        "the reload did not read the cached style under test"
    )
    ink = surface.basemap_ink()
    assert ink >= _DREW, f"basemap ink {ink:.3f} < {_DREW}\n{surface.diagnostics()}"
    assert page.is_visible('#map-sprite-toast [data-action="reload"]')
