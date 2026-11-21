"""
tests/offline/test_martigny_verbier_downloads.py — every way into a download
works on one real Swiss region, with every map feature switched on.

The rest of this suite draws its region and basemap from the week's seed and
signs in a plain account. That walks the space, but it never once ran a
download the way the product's owner does: on Martigny-Verbier, on the
Swisstopo map, with the rollout flags on. On 12 Nov 2026 that broke in
production in two ways no test saw:

  - the winter map beyond the border (``map_beyond_switzerland``, SNOW-1460)
    adds an ``osmclip://`` source the service worker cannot fetch, and the
    download listed it, so the area ended Incomplete after hundreds of
    failed fetches;
  - a tap made while any tile was still loading found no basemap at all
    (``map.isStyleLoaded()`` is false until every source is idle) and
    failed with "Check your connection".

So this file fixes the subject, switches every flag on, and runs each entry
point Hugo uses: a region download from a fresh worker, the same after a
worker update, a framed custom area, and a row's Sync now over a downloaded
region (the sheet's Sync all went on 19 Nov 2026).
Each asserts the download finished and that no request the worker cannot
make was attempted.

SNOW-1518: Downloads is Saved's fifth tab, so every way in here opens
Saved › Downloads (``?downloads=open`` included), the custom area starts
from the + beside the Saved tabs, and one journey reaches the list from the
star and the Downloads tab with no connection at all: the list, an area's
details, Remove and Sync read what the device holds.

Scenario: D1, P4
"""

from __future__ import annotations

from typing import Any

import pytest
from playwright.sync_api import expect
from waffle.models import Flag

from apps.core.sw_shell import served_cache_version
from tests.offline.conftest import OfflineMapPage, martigny_verbier_subject
from tests.offline.fuzz import OfflineSubject

# Every rollout flag that changes the map page, on for everyone.
_FLAGS = ("map_beyond_switzerland", "map_3d", "map_modes", "route_drawing")

# Ask for the update, apply it, and wait until the new worker is active —
# the same steps test_update_keeps_downloaded_content.py takes. The deadline
# is longer here: the map tops up its shared base layer as it boots, and the
# old worker finishes that warm before the new one can take over.
_APPLY_UPDATE_JS = """async () => {
    const registration = await navigator.serviceWorker.getRegistration();
    await registration.update();
    const next = registration.installing || registration.waiting;
    if (!next) return 'no new worker';
    const deadline = Date.now() + 180000;
    while (next.state !== 'activated' && Date.now() < deadline) {
        if (next.state === 'installed') next.postMessage({ type: 'SKIP_WAITING' });
        if (next.state === 'redundant') return 'redundant';
        await new Promise((resolve) => setTimeout(resolve, 200));
    }
    return next.state;
}"""


@pytest.fixture()
def subject(django_db_blocker: Any, _load_offline_dataset: None) -> OfflineSubject:
    """Martigny-Verbier on the Swisstopo map, not the week's draw.

    Overrides the conftest's seeded ``subject`` for this module only.
    """
    return martigny_verbier_subject(django_db_blocker)


@pytest.fixture()
def every_flag_on(django_db_blocker: Any, _load_offline_dataset: None) -> None:
    """Switch every map rollout flag on, before the page renders."""
    with django_db_blocker.unblock():
        for name in _FLAGS:
            Flag.objects.update_or_create(name=name, defaults={"everyone": True})


def _unfetchable_requests(page: OfflineMapPage) -> list[str]:
    """Return console errors from a fetch of a scheme the worker cannot use."""
    return [line for line in page.console_errors if "URL scheme" in line]


def _assert_beyond_switzerland_drawn(page: OfflineMapPage) -> None:
    """Fail unless the map carries the ``osmclip://`` source this file guards."""
    spliced = page.page.evaluate(
        "() => !!(window.snowdeskMap && window.snowdeskMap.getSource('beyond-osm'))"
    )
    assert spliced, (
        "The map has no beyond-osm source, so this run did not exercise the "
        "beyond-Switzerland map the flag turns on."
    )


def _assert_clean(page: OfflineMapPage) -> None:
    """Fail if the download asked the worker for anything it cannot fetch."""
    bad = _unfetchable_requests(page)
    assert not bad, (
        f"The download attempted {len(bad)} request(s) the service worker "
        f"cannot make, first: {bad[0]}"
    )


def test_a_region_downloads_with_every_flag_on(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """From a fresh worker, Martigny-Verbier downloads and draws offline."""
    offline_map_page.choose_basemap("swisstopo_winter")
    _assert_beyond_switzerland_drawn(offline_map_page)
    # Straight from the search fly-to, with tiles still loading: the tap a
    # hurried user makes, and the one that used to find no basemap.
    offline_map_page.select_region(offline_map_page.subject.region_name)
    offline_map_page.download_selected_region()
    _assert_clean(offline_map_page)


def test_a_region_downloads_after_a_worker_update(
    every_flag_on: None,
    offline_map_page: OfflineMapPage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a deploy's new worker takes over, the download still works."""
    page = offline_map_page.page
    new = f"{served_cache_version()}-next"
    for module in (
        "apps.public.views",
        "apps.public.api",
        "apps.public.context_processors",
    ):
        monkeypatch.setattr(f"{module}.served_cache_version", lambda: new)
    state = page.evaluate(_APPLY_UPDATE_JS)
    assert state == "activated", f"The {new} worker ended {state!r}, not activated."
    page.reload()
    page.wait_for_load_state("load")
    page.wait_for_function("() => !!navigator.serviceWorker.controller", timeout=20_000)

    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(offline_map_page.subject.region_name)
    offline_map_page.download_selected_region()
    _assert_clean(offline_map_page)


def test_a_custom_area_downloads(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """A small area framed over Verbier from the Downloads sheet downloads."""
    page = offline_map_page.page
    offline_map_page.choose_basemap("swisstopo_winter")
    latitude, longitude = offline_map_page.subject.centre
    offline_map_page.jump_to(longitude, latitude, 13)

    # SNOW-1518: Saved › Downloads, whose + beside the tabs frames an area.
    plus = '#map-downloads-sheet [data-saved-tab-row] [data-testid="saved-add-roundel"]'
    page.goto(offline_map_page.live_server_url + "/map/?downloads=open")
    page.wait_for_load_state("load")
    page.wait_for_selector(plus, state="visible")
    offline_map_page.jump_to(longitude, latitude, 13)
    page.click(plus)
    confirm = page.locator("#map-frame-confirm")
    confirm.wait_for(state="visible", timeout=15_000)
    page.wait_for_function(
        "() => !document.getElementById('map-frame-confirm').disabled", timeout=30_000
    )
    confirm.click()
    page.wait_for_function(
        """() => {
            const state = document.getElementById('map-frame-overlay')?.dataset.runState;
            return state === 'done' || state === 'error';
        }""",
        timeout=240_000,
    )
    state = page.get_attribute("#map-frame-overlay", "data-run-state")
    assert state == "done", (
        f"The custom area over {offline_map_page.subject.region_name} finished "
        f"{state!r}, not 'done'.\n  " + offline_map_page.diagnostics()
    )
    _assert_clean(offline_map_page)


# When a region's record was last stamped by a sync, '' before any.
_VERIFIED_AT_JS = """async (regionId) => {
    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    const entry = ((row && row.value) || []).find((e) => e.region_id === regionId);
    return (entry && entry.verified && entry.verified.at) || '';
}"""


def test_sync_now_finishes_over_a_downloaded_region(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """The row's own Sync now over a fresh download leaves it ready, no fault.

    Hugo, 19 Nov 2026: the sheet's Sync all went, so the row's "…" menu is
    the one way to sync from Saved › Downloads, and the one this covers.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    offline_map_page.download_selected_region()

    page.goto(offline_map_page.live_server_url + "/map/?downloads=open")
    page.wait_for_load_state("load")
    row = page.locator(
        f'#map-downloads-sheet li[data-row-area="region-{subject.region_id}"]'
    )
    row.wait_for(state="visible", timeout=20_000)
    expect(row.locator("[data-row-label]")).to_have_text(
        subject.region_name, timeout=20_000
    )
    assert page.locator('[data-testid="downloads-sync-all"]').count() == 0

    before = page.evaluate(_VERIFIED_AT_JS, subject.region_id)
    row.locator('[data-overflow-menu] [aria-haspopup="menu"]').click()
    sync = row.locator("[data-downloads-sync]")
    sync.wait_for(state="visible", timeout=5_000)
    sync.click()
    # Settled once the sync has stamped the area's record anew.
    page.wait_for_function(
        f"async ([regionId, before]) => ({_VERIFIED_AT_JS})(regionId)"
        " .then((at) => !!at && at !== before)",
        arg=[subject.region_id, before],
        timeout=240_000,
    )
    verdict = page.evaluate(
        """async (regionId) => {
            const records = await window.pwaDownloadsSyncAll.records();
            const key = [...records.keys()].find((id) => id.includes(regionId));
            return key ? window.pwaDownloadsSyncAll.verdict(records.get(key)) : null;
        }""",
        subject.region_id,
    )
    assert verdict and verdict["verdict"] == "ready", (
        f"After Sync now, {subject.region_name} reads {verdict!r}, "
        "not ready.\n  " + offline_map_page.diagnostics()
    )
    _assert_clean(offline_map_page)


# A failed run's leftovers: the tiles stay in the area's bucket and the
# record is never written. Remove the record and one map tile, as a run cut
# short leaves them, and say which tile went.
_LEAVE_AS_A_FAILED_RUN_JS = """async (regionId) => {
    const key = 'basemap.regions';
    const row = await window.pwaDb.get('meta:app', key);
    const kept = ((row && row.value) || []).filter((entry) => entry.region_id !== regionId);
    await window.pwaDb.put('meta:app', { key: key, value: kept });
    const name = self.pwaBasemapDownloadCore.pinnedCacheName('region-' + regionId);
    const bucket = await caches.open(name);
    const tile = (await bucket.keys()).find((request) => /\\/\\d+\\/\\d+\\/\\d+(\\.\\w+)?(\\?|$)/.test(request.url));
    if (!tile) return '';
    await bucket.delete(tile);
    return tile.url;
}"""


def test_a_failed_region_is_named_and_completes_from_its_row(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """A region a failed run left behind reads by name and completes.

    Hugo, 12 Nov 2026: the row read "region-CH-4115", and Remove was all
    it offered.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    offline_map_page.download_selected_region()
    lost = page.evaluate(_LEAVE_AS_A_FAILED_RUN_JS, subject.region_id)
    assert lost, "The download left no map tile to take away."

    page.goto(offline_map_page.live_server_url + "/map/?downloads=open")
    page.wait_for_load_state("load")
    row = page.locator(
        f'#map-downloads-sheet li[data-row-area="region-{subject.region_id}"]'
    )
    row.wait_for(state="visible", timeout=20_000)
    # The sheet can render before the map has loaded its regions, and then
    # names the row again once they arrive; wait for that, not the first
    # paint.
    expect(row.locator("[data-row-label]")).to_have_text(
        subject.region_name, timeout=20_000
    )
    assert row.locator("[data-row-meta]").inner_text() == "Region · Incomplete"
    assert (
        row.locator("[data-row-status]").get_attribute("data-area-verdict")
        == "incomplete"
    )

    # "Incomplete" is the exception on the row, and says why when tapped.
    row.locator("[data-incomplete-term]").click()
    popover = row.locator("[data-incomplete-def]")
    popover.wait_for(state="visible", timeout=5_000)
    assert "Download failed" in popover.inner_text()
    page.keyboard.press("Escape")
    popover.wait_for(state="hidden", timeout=5_000)

    row.locator('[data-overflow-menu] [aria-haspopup="menu"]').click()
    row.locator("[data-downloads-complete]").click()
    page.wait_for_function(
        """async ([regionId, url]) => {
            const row = await window.pwaDb.get('meta:app', 'basemap.regions');
            const recorded = ((row && row.value) || []).some((e) => e.region_id === regionId);
            const name = self.pwaBasemapDownloadCore.pinnedCacheName('region-' + regionId);
            return recorded && !!(await (await caches.open(name)).match(url));
        }""",
        arg=[subject.region_id, lost],
        timeout=240_000,
    )
    _assert_clean(offline_map_page)


def test_saved_downloads_reads_the_device_with_no_connection(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """Offline, Saved › Downloads lists, details, syncs and removes from disk.

    SNOW-1518: the star opens Saved and its fifth tab is Downloads. With the
    network gone, the tab still shows the area this device holds, what it
    holds, and its Sync and Remove; only starting a new download is refused.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    offline_map_page.download_selected_region()
    offline_map_page.go_offline()

    # Saved › Downloads from the star and the tab, as a reader reaches it.
    page.click("#favourite-add-btn")
    tab = page.locator(
        '[data-saved-tabs] label:has(input[name="saved-tab"][value="downloads"])'
    ).first
    tab.wait_for(state="visible", timeout=10_000)
    tab.click()
    sheet = page.locator("#map-downloads-sheet")
    row = sheet.locator(f'li[data-row-area="region-{subject.region_id}"]')
    row.wait_for(state="visible", timeout=20_000)
    expect(row.locator("[data-row-label]")).to_have_text(
        subject.region_name, timeout=20_000
    )
    assert sheet.locator('input[name="saved-tab"][value="downloads"]').is_checked()

    # Starting a new download needs a signal; the + says so.
    assert sheet.locator("[data-saved-tab-row] [data-panel-add]").is_disabled()

    # The area's details: what this device holds for it.
    row.locator("[data-row-disclosure]").click()
    details = row.locator("[data-row-panel]")
    details.wait_for(state="visible", timeout=10_000)
    assert details.locator("[data-inventory-item]").count() > 0

    # Sync is offered and says it needs a connection; nothing is fetched.
    row.locator('[data-overflow-menu] [aria-haspopup="menu"]').click()
    sync = row.locator("[data-downloads-sync]")
    sync.wait_for(state="visible", timeout=5_000)
    sync.click()
    page.wait_for_function(
        """() => (document.getElementById('map-sheet-toast')?.textContent || '')
            .includes('Syncing needs a connection')""",
        timeout=10_000,
    )

    # Remove frees the device's copy, offline.
    page.once("dialog", lambda dialog: dialog.accept())
    row.locator('[data-overflow-menu] [aria-haspopup="menu"]').click()
    row.locator("[data-downloads-delete]").click()
    page.wait_for_function(
        """async (regionId) => {
            const name = self.pwaBasemapDownloadCore.pinnedCacheName('region-' + regionId);
            return !(await caches.has(name));
        }""",
        arg=subject.region_id,
        timeout=20_000,
    )
