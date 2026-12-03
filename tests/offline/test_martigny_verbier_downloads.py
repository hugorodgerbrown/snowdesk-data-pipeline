"""
tests/offline/test_martigny_verbier_downloads.py — every way into a download
works on one real Swiss region, with every map feature switched on.

The rest of this suite draws its region and basemap from the week's seed and
signs in a plain account. That walks the space, but it never once ran a
download the way the product's owner does: on Martigny-Verbier, on the
Swisstopo map, with the rollout flags on. On 12 Nov 2026 that broke in
production in two ways no test saw:

  - the winter map beyond the border (SNOW-1460; behind the
    ``map_beyond_switzerland`` flag until SNOW-1615)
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

SNOW-1582: a failed download says "Download failed · View log", and the
log says why. One journey has the proxy answer one SAC tour with a 404:
the run ends on that toast, the row reads the same, the area's log on
/offline/ names the tour's path as not found, and Copy report carries it.
The Sync now from a failed row (SNOW-1583 renamed its Retry) is run by an
account with trips and pins, under Chromium and WebKit.

SNOW-1583: the map decides whether an area works offline. One SAC tour
answering 503 leaves the area amber, and it draws offline; one of
swisstopo's tile hosts answering 503 leaves it red. Once the proxy
recovers, the next reconnect turns both green with no tap (the red one
under WebKit too), and the 404 tour is never retried.

Scenario: D1, P4
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from playwright.sync_api import expect
from waffle.models import Flag

from apps.accounts.models import Account
from apps.core.sw_shell import served_cache_version
from tests.factories import FavouriteFactory, SkiTourFactory, TripFactory
from tests.offline.conftest import (
    DOWNLOAD_PROXY,
    REGION_MENU_TRIGGER,
    OfflineMapPage,
    martigny_verbier_subject,
)
from tests.offline.fuzz import OfflineSubject

# Every rollout flag that changes the map page, on for everyone.
_FLAGS = ("map_3d", "map_modes", "route_drawing")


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


@pytest.fixture()
def trips_and_pins(
    subject: OfflineSubject, offline_account: Account, django_db_blocker: Any
) -> None:
    """Give the signed-in account a trip and a pin inside the region.

    So the area's own things (``/api/area-items/``) are part of what a
    Retry fetches, as they are for anyone who has planned a day there.
    """
    latitude, longitude = subject.centre
    with django_db_blocker.unblock():
        TripFactory.create(
            created_by=offline_account.user,
            bounds=[
                longitude - 0.01,
                latitude - 0.01,
                longitude + 0.01,
                latitude + 0.01,
            ],
        )
        FavouriteFactory.create(
            user=offline_account.user, latitude=latitude, longitude=longitude
        )


@pytest.fixture()
def one_tour(
    subject: OfflineSubject, django_db_blocker: Any, _load_offline_dataset: None
) -> str:
    """One SAC tour at the region's centre; return its Feature's path.

    A test has the proxy answer that path with a 404 or a 503, so the
    download fails on one request and every other one lands.
    """
    latitude, longitude = subject.centre
    with django_db_blocker.unblock():
        tour = SkiTourFactory.create(
            geometry={
                "type": "MultiLineString",
                "coordinates": [
                    [[longitude, latitude], [longitude + 0.002, latitude + 0.001]]
                ],
            },
            west=longitude,
            south=latitude,
            east=longitude + 0.002,
            north=latitude + 0.001,
        )
    return f"/routes/ski-tours/{tour.source_uuid}/feature.json"


# Keep what the page copies, in Chromium and WebKit alike: neither lets a
# test read the real clipboard without a grant WebKit does not have.
_RECORD_CLIPBOARD_JS = """(() => {
    window.__copied = [];
    const clipboard = {
      writeText: (text) => { window.__copied.push(String(text)); return Promise.resolve(); },
    };
    try {
      Object.defineProperty(Navigator.prototype, 'clipboard', {
        configurable: true, get: () => clipboard,
      });
    } catch (_err) {}
  })();"""


def _said(text: str) -> str:
    """Collapse a rendered line's whitespace, as a reader sees it."""
    return re.sub(r"\s+", " ", text).strip()


def _assert_failed_row(row: Any, area_id: str) -> None:
    """Fail unless a Downloads row reads "Download failed · View log"."""
    meta = row.locator("[data-row-meta]")
    expect(meta).to_contain_text("Download failed", timeout=20_000)
    assert _said(meta.inner_text()) == "Download failed · View log"
    link = row.locator("[data-row-log-link]")
    assert link.get_attribute("href") == f"/offline/#area-{area_id}"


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
    offline_map_page.apply_worker_update(new)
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
    # The sheet repaints its rows while the page boots, which closes a menu
    # opened on the old ones.
    offline_map_page.wait_for_boot()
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
    offline_map_page.wait_until(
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


@pytest.mark.webkit
def test_a_failed_region_is_named_and_completes_from_its_row(
    every_flag_on: None, trips_and_pins: None, offline_map_page: OfflineMapPage
) -> None:
    """A region a failed run left behind reads by name and completes.

    Hugo, 12 Nov 2026: the row read "region-CH-4115", and Remove was all
    it offered. SNOW-1582: it reads "Download failed · View log", and its
    Sync now (SNOW-1583: it was Retry; the row is red, holding no map) is
    logged as one run, by an account with trips and pins, under Chromium
    and WebKit.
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
    # The sheet repaints its rows while the page boots, which closes a menu
    # opened on the old ones.
    offline_map_page.wait_for_boot()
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
    _assert_failed_row(row, f"region-{subject.region_id}")
    assert (
        row.locator("[data-row-status]").get_attribute("data-area-verdict")
        == "open-map"
    )

    row.locator('[data-overflow-menu] [aria-haspopup="menu"]').click()
    sync = row.locator("[data-downloads-complete]")
    expect(sync).to_have_text("Sync now")
    sync.click()
    offline_map_page.wait_until(
        """async ([regionId, url]) => {
            const row = await window.pwaDb.get('meta:app', 'basemap.regions');
            const recorded = ((row && row.value) || []).some((e) => e.region_id === regionId);
            const name = self.pwaBasemapDownloadCore.pinnedCacheName('region-' + regionId);
            return recorded && !!(await (await caches.open(name)).match(url));
        }""",
        arg=[subject.region_id, lost],
        timeout=240_000,
    )
    # The Sync now is one run in the area's log, of its own kind, and it
    # ended well.
    offline_map_page.wait_until(
        """async (areaId) => {
            const runs = await window.pwaDownloadRunLog.runs(areaId);
            return runs.length > 0 && runs[0].kind === 'complete'
                && runs[0].outcome !== 'running';
        }""",
        arg=f"region-{subject.region_id}",
        timeout=60_000,
    )
    latest = page.evaluate(
        "async (areaId) => (await window.pwaDownloadRunLog.runs(areaId))[0]",
        f"region-{subject.region_id}",
    )
    assert latest["outcome"] == "ok", (
        f"The Sync now of {subject.region_name} ended {latest['outcome']!r}: "
        f"{latest['failures']!r}\n  " + offline_map_page.diagnostics()
    )
    _assert_clean(offline_map_page)


# A region's stored record, or null.
_REGION_RECORD_JS = """async (regionId) => {
    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    return ((row && row.value) || []).find((e) => e.region_id === regionId) || null;
}"""

# One of swisstopo's five tile hosts (config/settings/base.py
# SWISSTOPO_TILE_SHARDS): MapLibre spreads the area's tiles across them, so
# refusing one fails about a fifth of the map.
_TILE_SHARD = "vectortiles2.geo.admin.ch"


def _start_download(page: Any) -> str:
    """Press the region sheet's Download and return the roundel's last state."""
    page.locator(REGION_MENU_TRIGGER).click()
    page.locator(DOWNLOAD_PROXY).click()
    page.wait_for_function(
        """() => {
            const state = document.getElementById('map-download-control')
                ?.dataset.downloadState;
            return state === 'done' || state === 'error' || state === 'partial'
                || state === 'incomplete';
        }""",
        timeout=240_000,
    )
    return str(page.get_attribute("#map-download-control", "data-download-state"))


def _mends_with_no_tap(surface: OfflineMapPage, region_id: str) -> dict[str, Any]:
    """Lift the proxy's 503s, reconnect, and wait for the area to turn green.

    No tap: the ``online`` event is the background sync's own trigger
    (SNOW-1416), which SNOW-1583 runs as a whole Sync for an amber or red
    area a retry can mend.
    """
    page = surface.page
    surface.network.recover()
    page.evaluate("() => window.dispatchEvent(new Event('online'))")
    surface.wait_until(
        f"async (regionId) => (({_REGION_RECORD_JS})(regionId))"
        " .then((r) => !!r && r.outcome === 'complete')",
        arg=region_id,
        timeout=240_000,
        polling=1_000,
    )
    _quiesce_background_sync(surface)
    record: dict[str, Any] = page.evaluate(_REGION_RECORD_JS, region_id)
    return record


def _quiesce_background_sync(surface: OfflineMapPage) -> None:
    """Wait until the background sync, and the reads it sets off, are done.

    The record reads ``complete`` before the sync has finished: it still
    stamps the area, gives back the content run and re-reads the area list
    for the sheet and the layer menu. That re-read
    (``pwaBasemapAreas.downloadedAreas``) walks Cache Storage before it
    fetches the account's areas, so the network can sit quiet for longer
    than ``wait_for_requests_to_drain`` waits while it is still under way.
    Closing the context then cuts it, and WebKit logs the cut fetch and cache
    read as console errors, which Playwright reports as page errors.

    So: wait for the content run to be free, run one more area read to its
    end (it queues behind the ones in flight, on the same IndexedDB and
    Cache Storage), and then for the network to drain.
    """
    surface.wait_until(
        "() => window.pwaBasemapDownloads.contentRun.current() === ''",
        timeout=120_000,
    )
    surface.page.evaluate("async () => { await window.pwaBasemapDownloads.areas(); }")
    surface.wait_for_requests_to_drain()


def test_a_tour_that_503s_leaves_the_area_amber_and_it_mends_itself(
    every_flag_on: None, one_tour: str, offline_map_page: OfflineMapPage
) -> None:
    """One SAC tour 503s: amber, it draws offline, and it turns green itself.

    SNOW-1583: a tour is not the map, so the area works offline; a 503 is
    a temporary server error, so the next reconnect fetches it.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    latitude, longitude = subject.centre
    offline_map_page.network.answer_unavailable(one_tour)
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    state = _start_download(page)
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert state == "partial" and record["outcome"] == "usable", (
        f"A download with {one_tour} answering 503 ended {state!r}, "
        f"{record and record.get('outcome')!r}.\n  " + offline_map_page.diagnostics()
    )
    assert record["retryable"] is True

    # Amber is a promise that the area draws offline.
    offline_map_page.go_offline()
    page.reload()
    page.wait_for_load_state("load")
    offline_map_page.jump_to(longitude, latitude, subject.inside_zoom)
    assert offline_map_page.basemap_ink() >= 0.15, offline_map_page.diagnostics()

    offline_map_page.network.set_mode("pass")
    offline_map_page.switch_offline_mode(False)
    mended = _mends_with_no_tap(offline_map_page, subject.region_id)
    assert mended["parts"]["tours"]["failed"] == 0


@pytest.mark.webkit
def test_a_tile_host_that_503s_leaves_the_area_red_and_it_mends_itself(
    every_flag_on: None, offline_map_page: OfflineMapPage
) -> None:
    """One tile host 503s: red, and once it answers again it turns green.

    SNOW-1583: the map is every one of the area's tiles, so a missing fifth
    of them is a map that does not work offline. The sync that mends it is
    the pinned run's delta path, tiles included.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    offline_map_page.network.refuse_host(_TILE_SHARD)
    state = _start_download(page)
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert state == "error" and record and record["outcome"] == "unusable", (
        f"A download with {_TILE_SHARD} answering 503 ended {state!r}, "
        f"{record and record.get('outcome')!r}.\n  " + offline_map_page.diagnostics()
    )
    assert record["retryable"] is True

    mended = _mends_with_no_tap(offline_map_page, subject.region_id)
    assert mended["parts"]["map"]["failed"] == 0
    assert mended["retryable"] is False
    _assert_clean(offline_map_page)


def test_a_tour_that_404s_fails_the_download_and_the_log_names_it(
    every_flag_on: None, one_tour: str, offline_map_page: OfflineMapPage
) -> None:
    """One SAC tour 404s: "Download failed · View log", and the log says so.

    SNOW-1582: the toast, the row, the area's log on /offline/ and Copy
    report all name the one request that failed, by path and as not found.
    SNOW-1583: the map is whole, so the area is amber; and a 404 is never
    retried.
    """
    page = offline_map_page.page
    subject = offline_map_page.subject
    area_id = f"region-{subject.region_id}"
    page.add_init_script(_RECORD_CLIPBOARD_JS)
    offline_map_page.network.answer_not_found(one_tour)
    offline_map_page.choose_basemap("swisstopo_winter")
    offline_map_page.select_region(subject.region_name)
    state = _start_download(page)
    assert state == "partial", (
        f"A download with {one_tour} answering 404 ended {state!r}.\n  "
        + offline_map_page.diagnostics()
    )
    record = page.evaluate(_REGION_RECORD_JS, subject.region_id)
    assert record["outcome"] == "usable" and record["retryable"] is False

    # The run ends on the one failed toast, whose link opens this area's log.
    toast = page.locator("#map-download-failed-toast")
    expect(toast).to_be_visible(timeout=10_000)
    assert _said(toast.inner_text()).startswith("Download failed · View log")
    assert (
        toast.locator("[data-toast-link]").get_attribute("href")
        == f"/offline/#area-{area_id}"
    )

    # The row says the same.
    page.goto(offline_map_page.live_server_url + "/map/?downloads=open")
    page.wait_for_load_state("load")
    # The sheet repaints its rows while the page boots, which closes a menu
    # opened on the old ones.
    offline_map_page.wait_for_boot()
    row = page.locator(f'#map-downloads-sheet li[data-row-area="{area_id}"]')
    row.wait_for(state="visible", timeout=20_000)
    _assert_failed_row(row, area_id)
    assert (
        row.locator("[data-row-status]").get_attribute("data-area-verdict") == "refresh"
    )

    # A reconnect does not retry it: the server said it does not exist.
    watermark = offline_map_page.network.mark()
    attempted = page.evaluate("() => window.pwaBasemapDownloads.backgroundSync()")
    assert attempted == []
    assert not [
        x for x in offline_map_page.network.since(watermark) if one_tour in x.url
    ]

    # Copy report carries the failure, by stage, kind, status and path.
    page.click("#downloads-header-menu-trigger")
    page.click("[data-downloads-copy-report]")
    page.wait_for_function("() => window.__copied.length > 0", timeout=20_000)
    report = page.evaluate("() => window.__copied[window.__copied.length - 1]")
    assert "## last download of each area" in report
    assert f"warm not-found 404 {one_tour}" in report, report

    # View log opens the area's panel on /offline/, which names the path.
    row.locator("[data-row-log-link]").click()
    page.wait_for_url(f"**/offline/#area-{area_id}")
    panel = page.locator(f"[id='area-{area_id}']")
    expect(panel).to_be_visible(timeout=20_000)
    failure = panel.locator(
        '[data-journey-log-line="failure"][data-journey-log-kind="not-found"]'
    )
    expect(failure).to_contain_text(one_tour, timeout=20_000)
    expect(failure).to_contain_text("Not found on the server")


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
    offline_map_page.wait_until(
        """async (regionId) => {
            const name = self.pwaBasemapDownloadCore.pinnedCacheName('region-' + regionId);
            return !(await caches.has(name));
        }""",
        arg=subject.region_id,
        timeout=20_000,
    )
