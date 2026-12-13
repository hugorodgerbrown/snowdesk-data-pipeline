"""
tests/offline/conftest.py — fixtures for the offline-maps assurance
suite.

This directory is deliberately NOT ``tests/e2e/``. That suite is a capped,
per-PR smoke alarm (``bin/e2e-lint``, ``docs/client-side-tests.md``) and
these tests are the opposite of every rule it enforces: they are long, they
download several hundred real tiles from a live origin, and they take
minutes rather than seconds. Putting them there would either blow the cap
or force the assertions to shrink until they proved nothing. They run on release PRs
instead — ``tox -e offline``.

The three things that make this suite different from every other browser
test in the repo:

1. **The network boundary is real.** Every context is built on
   ``RecordingProxy`` (``tests/offline/proxy.py``), so the suite can both
   see and control traffic a service worker generates — which
   ``page.route`` never sees and ``page.context.set_offline`` does not
   reliably stop.

2. **Going offline is done through the product.** The suite presses
   ``#nav-offline-mode``, the switch a user presses, and then asserts at
   the proxy that nothing left the device. A test that reaches for a
   Playwright API instead is testing Playwright.

3. **The subject is drawn from a seed** (``tests/offline/fuzz.py``), so the
   suite walks the region/basemap/zoom space over the weeks instead of
   re-proving one tile set.

One journey also runs under WebKit (SNOW-1582): Safari is where the
product's owner downloads, and a test marked ``webkit`` runs on each
browser ``--browser`` names, where every other test runs on Chromium
alone (``pytest_collection_modifyitems`` below). ``tox -e offline`` names
both.
"""

from __future__ import annotations

import io
import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client
from PIL import Image
from playwright.sync_api import (
    Browser,
    Page,
    Request,
    TimeoutError as PlaywrightTimeoutError,
)
from pytest_django.live_server_helper import LiveServer

from apps.accounts.models import Account
from apps.regions.services.basemap_tiles import MICRO_BAND, lon_lat_to_tile
from tests.factories import AccountFactory
from tests.offline.fuzz import OfflineSubject, default_seed, draw_subject
from tests.offline.page_errors import file_page_error
from tests.offline.proxy import NetworkRecorder, RecordingProxy
from tests.seeding import seed_test_dataset

logger = logging.getLogger(__name__)

# The browsers a test runs on unless it is marked ``webkit`` (SNOW-1582).
_DEFAULT_BROWSERS = frozenset({"chromium"})


def pytest_configure(config: pytest.Config) -> None:
    """Register the ``webkit`` marker this suite selects on."""
    config.addinivalue_line(
        "markers",
        "webkit: also run this offline journey under WebKit (tests/offline only)",
    )


def pytest_collection_modifyitems(
    config: pytest.Config, items: list[pytest.Item]
) -> None:
    """Run each test on Chromium only, unless it is marked ``webkit``.

    pytest-playwright parametrises ``browser_name`` over every
    ``--browser`` given, so ``tox -e offline``'s ``--browser webkit`` would
    otherwise run the whole suite twice. The suite's downloads are real
    requests to someone else's tile server, and one WebKit journey is what
    SNOW-1582 asked for.
    """
    kept: list[pytest.Item] = []
    dropped: list[pytest.Item] = []
    for item in items:
        callspec = getattr(item, "callspec", None)
        browser = callspec.params.get("browser_name") if callspec else None
        if (
            browser is not None
            and browser not in _DEFAULT_BROWSERS
            and item.get_closest_marker("webkit") is None
        ):
            dropped.append(item)
        else:
            kept.append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


# Session backend used for magic-link / passkey logins (apps/accounts/backends.py).
_TOKEN_BACKEND = "apps.accounts.backends.TokenBackend"

# How long the SW gets to install, activate and claim the page. Generous
# compared with tests/e2e (5s): every request in this suite crosses the
# proxy, and on a cold CI runner the first load also pulls a real basemap
# style over TLS.
_SW_CONTROL_TIMEOUT_MS = 20_000

# A deploy's new worker activates only once the old one has no fetch left
# to answer: Chromium holds a SKIP_WAITING worker at ``installed`` until the
# incumbent's in-flight events settle, and a live tile can take minutes.
# ``apply_worker_update`` waits this long for the page's requests to drain
# first, and this quiet spell counts as drained.
_UPDATE_DRAIN_TIMEOUT_S = 180.0
_UPDATE_QUIET_S = 1.5
# How long teardown waits for the page's in-flight work (`settle_before_close`).
_TEARDOWN_DRAIN_TIMEOUT_S = 30.0
# `map_basemap_downloads.js`'s own `BACKGROUND_SYNC_DELAY_MS`: how long
# after the load event the map page starts its background sync.
_BACKGROUND_SYNC_DELAY_MS = 3000
# A request open this long is named in a failure message.
_SLOW_REQUEST_S = 5.0

# Ask for the update, post SKIP_WAITING (the message sw_register.js posts
# when it applies a routine update) and wait for the new worker to finish
# activating, its ``waitUntil`` included.
# Ask the worker controlling the page whether it holds a warm-cache run of
# its own (``activation-check``, the question ``sw_register.js`` asks before
# it posts SKIP_WAITING). The page-side tracker above counts only the runs
# this page posted; the worker counts every run it holds open, and any one
# of them stops a new worker activating. So does its own settle after an
# activation (``settling``, SNOW-1558): the carry and re-warm hold every
# fetch and message open until they end. Answers what it holds open,
# ``'warming'`` or ``'settling'``, or ``''`` for nothing; ``null`` when
# nothing answers in 2 s (no controller, or a worker too old to know the
# message).
_WORKER_WARMING_JS = """async () => {
    const controller = navigator.serviceWorker.controller;
    if (!controller) return null;
    const channel = new MessageChannel();
    const answer = new Promise((resolve) => {
        channel.port1.onmessage = (event) =>
            resolve(
                event.data?.warming ? 'warming' : event.data?.settling ? 'settling' : '',
            );
    });
    controller.postMessage({ type: 'activation-check' }, [channel.port2]);
    return Promise.race([answer, new Promise((r) => setTimeout(() => r(null), 2000))]);
}"""


_APPLY_UPDATE_JS = """async (timeoutMs) => {
    const registration = await navigator.serviceWorker.getRegistration();
    await registration.update();
    const next = registration.installing || registration.waiting;
    if (!next) return 'no new worker';
    const deadline = Date.now() + timeoutMs;
    while (next.state !== 'activated' && Date.now() < deadline) {
        if (next.state === 'installed') next.postMessage({ type: 'SKIP_WAITING' });
        if (next.state === 'redundant') return 'redundant';
        await new Promise((resolve) => setTimeout(resolve, 200));
    }
    return next.state;
}"""


# Count the warm-cache runs the page has asked its worker for and not yet
# had answered. The worker holds each run in ``event.waitUntil``, so a new
# worker cannot activate while one is open: the map's boot-time top-up of
# the shared base layer (``warmBaseLayerWideBand``) is one, and it runs
# inside the worker, where ``page.on("request")`` cannot see it.
_TRACK_WARMS_JS = """(() => {
    window.__offlineWarms = new Map();
    if (!('serviceWorker' in navigator)) return;
    const post = ServiceWorker.prototype.postMessage;
    ServiceWorker.prototype.postMessage = function (message, ...rest) {
      if (message && message.type === 'warm-cache') {
        window.__offlineWarms.set(message.requestId, Date.now());
      }
      return post.call(this, message, ...rest);
    };
    navigator.serviceWorker.addEventListener('message', (event) => {
      const data = event.data;
      if (data && data.type === 'warm-cache-done') {
        window.__offlineWarms.delete(data.requestId);
      }
    });
  })();"""
_OPEN_WARMS_JS = "() => window.__offlineWarms ? window.__offlineWarms.size : 0"
# One more read of the area list, run to its end (bounded at 10 s). It
# queues behind any read in flight, on the same IndexedDB and Cache
# Storage, so when it resolves those have finished too.
_ONE_MORE_AREAS_READ_JS = """async () => {
    const read = window.pwaBasemapDownloads?.areas?.();
    if (read) await Promise.race([read, new Promise((r) => setTimeout(r, 10000))]);
}"""
# Resolves once a map page's background sync has read the account's
# area list: a `downloads/areas.json` fetch that started after the sync's
# timer (`BACKGROUND_SYNC_DELAY_MS` past the load event) and has finished.
_BACKGROUND_AREAS_READ_JS = """(delay) => {
    const nav = performance.getEntriesByType('navigation')[0];
    if (!nav || !nav.loadEventEnd) return false;
    const after = nav.loadEventEnd + delay;
    return performance.getEntriesByType('resource').some(
      (entry) => entry.name.endsWith('/downloads/areas.json')
        && entry.startTime >= after && entry.responseEnd > 0,
    );
}"""
# How long `wait_for_boot` gives a page for that read and its other boot
# fetches, and how long the network must then sit idle.
_BOOT_TIMEOUT_MS = 15_000
_BOOT_QUIET_S = 1.0


@pytest.fixture(scope="session")
def offline_seed() -> str:
    """Return this run's seed, and log it once.

    Logged rather than printed so it lands in the CI job output and the
    pytest report header without a ``-s``.
    """
    seed = default_seed()
    logger.warning("offline-assurance seed: %s", seed)
    return seed


@pytest.fixture()
def _load_offline_dataset(django_db_blocker: Any) -> None:
    """Seed the navigable dataset, function-scoped, after the flush.

    Same constraint as ``tests/e2e/conftest.py``: ``live_server`` pulls in
    ``transactional_db``, which flushes at the start of every test, so a
    session-scoped load would be washed away before the test body ran.
    """
    with django_db_blocker.unblock():
        seed_test_dataset()
    cache.clear()


def _load_foreign_regions() -> None:
    """Load France's, Austria's and Italy's regions, each with its download blob.

    The caller holds the database unblocked.
    """
    from django.core.management import call_command

    from apps.regions.models import MicroRegion
    from apps.regions.services.basemap_tiles import build_region_blob

    for country in ("FR", "AT", "IT"):
        call_command("loaddata", f"eaws_{country}", verbosity=0)
    for region in MicroRegion.objects.filter(basemap_download__isnull=True).exclude(
        region_id__startswith="CH-"
    ):
        if not region.boundary:
            continue
        region.basemap_download = build_region_blob(region.boundary, *MICRO_BAND)
        region.save(update_fields=["basemap_download"])


@pytest.fixture()
def subject(
    offline_seed: str, django_db_blocker: Any, _load_offline_dataset: None
) -> OfflineSubject:
    """Draw this run's region, basemap and zooms from the seed.

    Reads the candidate regions out of the seeded database rather than the
    fixture file, so the draw can only ever name a region the running app
    actually has.
    """
    from apps.regions.models import MicroRegion

    with django_db_blocker.unblock():
        # SNOW-1473: with the Winter map drawing past the border (always,
        # since SNOW-1615), the neighbours' regions join the pool. Their
        # fixtures carry no download blob, so each gets the one
        # compute_basemap_download would store.
        _load_foreign_regions()
        candidates = []
        for region in MicroRegion.objects.exclude(
            basemap_download__isnull=True
        ).select_related("centroid_location"):
            blob = region.basemap_download
            centre = region.centre_point()
            if not blob or not blob.get("count") or centre is None:
                continue
            candidates.append(
                (region.region_id, region.name, int(blob["count"]), *centre)
            )
    # The picker's basemaps, not every BASEMAP_STYLES key: a style kept only
    # as a BASEMAP= override (swisstopo_light) has no button to press, and
    # the suite picks a basemap the way a user does.
    from apps.map.views import _basemaps_for_picker

    picker_keys = sorted(basemap["key"] for basemap in _basemaps_for_picker())
    drawn = draw_subject(
        candidates,
        picker_keys,
        seed=offline_seed,
    )
    logger.warning("offline-assurance subject: %s", drawn.to_string())
    return drawn


# The fixed subject: Martigny-Verbier on the Swisstopo winter map. A test
# whose assertion needs something the fuzzed draw does not guarantee (every
# feature flag's surface, a weather sheet inside the area) uses this instead
# of ``subject``.
MARTIGNY_VERBIER_REGION_ID = "CH-4115"


def martigny_verbier_subject(django_db_blocker: Any) -> OfflineSubject:
    """Return the fixed Martigny-Verbier subject, read from the seeded data.

    Args:
        django_db_blocker: pytest-django's blocker, to read the region.

    Returns:
        The subject, with ``seed`` set to ``fixed:martigny-verbier``.

    """
    from apps.regions.models import MicroRegion

    with django_db_blocker.unblock():
        region = MicroRegion.objects.get(region_id=MARTIGNY_VERBIER_REGION_ID)
        blob = region.basemap_download or {}
        centre = region.centre_point()
    assert centre is not None and blob.get("count"), (
        f"{MARTIGNY_VERBIER_REGION_ID} has no centre or no download blob in "
        "the seeded data."
    )
    latitude, longitude = centre
    return OfflineSubject(
        seed="fixed:martigny-verbier",
        region_id=region.region_id,
        region_name=region.name,
        tile_count=int(blob["count"]),
        centre=(latitude, longitude),
        outside=(latitude + 0.5, longitude + 0.5),
        basemap_key="swisstopo_winter",
        inside_zoom=12,
        above_band_zoom=16,
        below_band_zoom=9,
    )


@pytest.fixture()
def network() -> Iterator[RecordingProxy]:
    """Start the recording proxy for the duration of one test."""
    with RecordingProxy() as proxy:
        yield proxy


# The region sheet's Download: an item of its header's "…" menu (SNOW-1524)
# that presses the ribbon's #map-download-control (map_region_sheet.js).
REGION_MENU_TRIGGER = "#region-sheet #region-sheet-actions"
DOWNLOAD_PROXY = '#region-sheet [data-region-sheet-proxy="map-download-control"]'


@dataclass
class OfflineMapPage:
    """A signed-in map page whose every byte crosses the recording proxy.

    Args:
        page: The Playwright page.
        live_server_url: Origin of the live server.
        network: The proxy's recorder — the switch for the simulated
            network condition, and the log every traffic assertion in
            this suite reads.
        subject: This run's fuzzed draw.
        page_errors: Named JavaScript errors collected for the life of the
            page; asserted empty in teardown, so a silently broken script
            cannot pass as a successful offline render.
        console_errors: Console error/warning lines, with their source
            location. Not asserted on — they are the CONTEXT attached to
            every other failure in this suite, which is what turns "the map
            was blank" into a line number.
        in_flight: The page's requests that have started and not yet
            finished or failed, with the monotonic time each started — what
            the worker is still answering. ``apply_worker_update`` waits on
            it and names what it holds when an update stalls.

    """

    page: Page
    live_server_url: str
    network: NetworkRecorder
    subject: OfflineSubject
    page_errors: list[str]
    console_errors: list[str]
    in_flight: dict[Any, float]

    # -- A deploy ------------------------------------------------------------

    def _slow_requests(self) -> list[str]:
        """Return the open requests older than ``_SLOW_REQUEST_S``, oldest first."""
        now = time.monotonic()
        slow = sorted(
            (started, request.url)
            for request, started in list(self.in_flight.items())
            if now - started >= _SLOW_REQUEST_S
        )
        return [f"{url} (open {now - started:.0f}s)" for started, url in slow]

    def wait_until(
        self,
        expression: str,
        arg: Any = None,
        timeout: float = 30_000,
        polling: float = 250,
    ) -> Any:
        """Poll ``expression`` until it resolves truthy, and return its value.

        For an ``async`` predicate. ``page.wait_for_function`` does not
        await a returned Promise: it reads the Promise itself as truthy and
        returns at once, so an async predicate passed to it never waits
        (SNOW-1583). ``page.evaluate`` does await, so this polls with it.

        Args:
            expression: A JavaScript function, async or not, taking ``arg``.
            arg: The argument it is called with.
            timeout: Milliseconds to wait before failing.
            polling: Milliseconds between reads.

        Returns:
            The first truthy value the expression resolved to.

        Raises:
            TimeoutError: It never resolved truthy within ``timeout``.

        """
        deadline = time.monotonic() + timeout / 1000
        while True:
            value = self.page.evaluate(expression, arg)
            if value:
                return value
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Waited {timeout:.0f}ms for: {expression[:120]}")
            self.page.wait_for_timeout(polling)

    def wait_for_requests_to_drain(
        self, timeout_s: float = _UPDATE_DRAIN_TIMEOUT_S
    ) -> None:
        """Wait until the page has had nothing open for ``_UPDATE_QUIET_S``.

        Nothing open means no page request and no warm-cache run the
        worker has yet to answer.

        Args:
            timeout_s: Seconds to wait before failing.

        Raises:
            AssertionError: The page still had requests open after
                ``timeout_s``; the message names them.

        """
        deadline = time.monotonic() + timeout_s
        quiet_since: float | None = None
        while time.monotonic() < deadline:
            if self.in_flight or self._open_warms():
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= _UPDATE_QUIET_S:
                return
            self.page.wait_for_timeout(250)
        open_requests = self._slow_requests() or [r.url for r in self.in_flight]
        raise AssertionError(
            f"The page still had {len(self.in_flight)} request(s) and "
            f"{self._open_warms()} warm-cache run(s) open after "
            f"{timeout_s:.0f}s, so the old worker could not hand "
            "over:\n  " + "\n  ".join(open_requests[:10])
        )

    def wait_for_boot(self) -> None:
        """Wait until a freshly loaded map page has finished booting.

        Booting is the map's own fetches (region outlines, favourites,
        community reports, groupings, the account's area list), the area
        list re-reads the worker's connectivity broadcast sets off, and the
        background sync's read of the area list, which starts
        ``BACKGROUND_SYNC_DELAY_MS`` after the load event
        (``map_basemap_downloads.js``). Until then the page can still
        repaint the downloads sheet under a test, and unloading it cuts
        those fetches, which WebKit reports as page errors.

        So: the background sync's area read finished, one more area read
        run to its end (it queues behind any other), and a second with no
        page request open. Not the worker's warm-cache runs: the overview
        band a first visit warms is the worker's own fetch, cuts no page
        fetch when the page goes, and on a live tile origin can take over a
        minute.

        Best-effort: if the page never gets there, this logs and returns,
        and whatever it then cuts or repaints still fails the test that
        meets it.
        """
        try:
            self.page.wait_for_function(
                _BACKGROUND_AREAS_READ_JS,
                arg=_BACKGROUND_SYNC_DELAY_MS,
                timeout=_BOOT_TIMEOUT_MS,
                polling=100,
            )
        except PlaywrightTimeoutError:
            logger.warning("the page's background sync never read the area list")
        self.page.evaluate(_ONE_MORE_AREAS_READ_JS)
        deadline = time.monotonic() + _BOOT_TIMEOUT_MS / 1000
        quiet_since: float | None = None
        while time.monotonic() < deadline:
            if self.in_flight:
                quiet_since = None
            elif quiet_since is None:
                quiet_since = time.monotonic()
            elif time.monotonic() - quiet_since >= _BOOT_QUIET_S:
                return
            self.page.wait_for_timeout(100)
        logger.warning(
            "the page still had %d request(s) open after booting", len(self.in_flight)
        )

    def settle_before_close(self) -> None:
        """Let the page finish the work it has in flight, before teardown closes it.

        A test ends the moment its last assertion holds, and the page may
        still be busy: MapLibre fetching the glyphs a repaint needs, the area
        list re-read after a sync's stamp (``pwaBasemapAreas.downloadedAreas``,
        which walks Cache Storage before it fetches the account's areas), or
        the refreshes teardown's own ``switch_offline_mode(False)`` sets off.
        Closing the context cuts that work, and WebKit logs each cut fetch
        and cache read as a console error, which Playwright reports as a page
        error. So the page is drained first: the network, the map, one more
        area read run to its end (it queues behind any in flight, on the same
        IndexedDB and Cache Storage), and the network again.

        This does not weaken the ``page_errors`` guard. Every error the page
        raises, before or during this wait, is still recorded and still
        fails the test; the wait only stops the close from manufacturing
        errors of its own out of work it interrupted.

        Only on a network in ``pass`` mode: under ``reject`` or ``blackhole``
        nothing in flight can finish, which is what those tests are about.
        """
        if self.network.current_mode() != "pass":
            return
        self.wait_for_requests_to_drain(timeout_s=_TEARDOWN_DRAIN_TIMEOUT_S)
        if self.page.evaluate("() => !!window.snowdeskMap"):
            self.wait_for_map_idle(timeout=int(_TEARDOWN_DRAIN_TIMEOUT_S * 1000))
        self.page.evaluate(_ONE_MORE_AREAS_READ_JS)
        self.wait_for_requests_to_drain(timeout_s=_TEARDOWN_DRAIN_TIMEOUT_S)

    def _open_warms(self) -> int:
        """Return how many warm-cache runs the worker has not yet answered."""
        return int(self.page.evaluate(_OPEN_WARMS_JS))

    def apply_worker_update(self, new: str, timeout_ms: int = 60_000) -> None:
        """Install the worker the server now serves and wait for it to activate.

        Waits for the page's requests and warm-cache runs to drain first:
        until the old worker has settled every fetch and message it holds
        open, Chromium will not activate the new one,
        and a test that races the map's first tiles is timing a live tile
        origin rather than the update.

        Args:
            new: The ``CACHE_VERSION`` the server now serves, for messages.
            timeout_ms: How long the new worker gets to activate.

        Raises:
            AssertionError: The new worker did not activate; the message
                names any request still open.

        """
        self.wait_for_requests_to_drain()
        self.wait_for_worker_warms_to_drain()
        state = self.page.evaluate(_APPLY_UPDATE_JS, timeout_ms)
        if state == "activated":
            return
        open_requests = self._slow_requests()
        warming = self.page.evaluate(_WORKER_WARMING_JS)
        raise AssertionError(
            f"The {new} worker ended {state!r}, not activated. "
            f"The old worker reports it is holding open: {warming!r} "
            "('warming' is a warm-cache run, 'settling' its post-update settle, "
            "'' nothing, None no answer). "
            + (
                "Page requests still open:\n  " + "\n  ".join(open_requests[:10])
                if open_requests
                else "No page request was open."
            )
        )

    def wait_for_worker_warms_to_drain(
        self, timeout_s: float = _UPDATE_DRAIN_TIMEOUT_S
    ) -> None:
        """Wait until the controlling worker holds no warm-cache run or settle.

        ``wait_for_requests_to_drain`` sees the runs this page posted. This
        asks the worker, which counts every run it holds open, since any of
        them keeps a waiting worker from activating (twice on release runs,
        v83 and v84: "ended 'installed', not activated" with no page
        request open). The worker's settle after its own activation does
        the same (SNOW-1558), so it waits for that too. A worker that does
        not answer counts as drained.

        Args:
            timeout_s: Seconds to wait before failing.

        Raises:
            AssertionError: The worker still held a warm-cache run or a
                settle after ``timeout_s``.

        """
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if not self.page.evaluate(_WORKER_WARMING_JS):
                return
            self.page.wait_for_timeout(500)
        raise AssertionError(
            f"The worker still held a {self.page.evaluate(_WORKER_WARMING_JS)!r} "
            f"run open after {timeout_s:.0f}s, "
            "so it could not hand over to the new one."
        )

    # -- Going offline the way a user does ----------------------------------

    def switch_offline_mode(self, on: bool) -> None:
        """Press the network menu's "Offline mode" switch and wait for it.

        This is the product's own control (``#nav-offline-mode``,
        ``includes/_connection_panel.html``), not a Playwright API — the
        distinction is the point of the suite. The wait is on the header
        connectivity symbol, which ``pwa_offline.js`` repaints only after the
        service worker has acknowledged the mode change, so returning from
        here means the WORKER is in the new mode rather than merely that a
        checkbox was ticked.

        SNOW-921 moved the switch out of the account dropdown and into the
        menu the connectivity symbol itself opens, which is why this walks
        one disclosure rather than the other — and why it no longer needs a
        signed-in page to reach the control at all.

        Args:
            on: Whether offline mode should end up switched on.

        """
        self.open_network_menu()
        row = self.page.locator("[data-network-toggle]")
        row.wait_for(state="visible", timeout=10_000)
        if self.page.locator("#nav-offline-mode").is_checked() != on:
            # Two labels point at this input: the row's text label and the
            # switch's own wrapper (includes/_switch.html). The switch is
            # the LAST of them, and it is the thing a user presses — its
            # track and thumb are pointer-events-none, so the click has to
            # land on the label itself (SNOW-645).
            row.locator('label[for="nav-offline-mode"]').last.click()
        expected = "offline" if on else "online"
        self.page.wait_for_selector(
            f'[data-network-indicator][data-network-state="{expected}"]',
            timeout=10_000,
        )
        self.close_network_menu()

    def forget_basemap_origins(self) -> None:
        """Empty the worker's basemap-origin allowlist, durably and in memory.

        Stands in for the one worker state this suite has no other way to
        reach: Chrome terminating an idle service worker. ``_basemapOrigins``
        (``static/js/sw.js``) is an in-memory ``Set``, so a recycled worker
        wakes with it empty, and its durable ``meta:app`` mirror can be
        missing too — a reset takes it, and SNOW-722 exists because the
        rehydration read can simply fail.

        There is no user gesture for "recycle the worker", and Playwright has
        no API for it, so the state is established rather than provoked: the
        mirror row is deleted and an empty ``register-basemap-origins`` is
        posted through the worker's own message contract — the same message
        ``map.js`` sends, with the list a restarted worker actually holds.
        Nothing private is reached into and no behaviour is stubbed.

        This matters because an empty allowlist routes every cross-origin
        tile down ``sw.js``'s unclassified branch instead of its basemap
        strategy, and those are two different code paths with two different
        network guards (SNOW-854). A test that never empties the allowlist
        exercises only the first, which is how the leak survived both
        SNOW-852 and this suite's own camera-move phase.

        The ``version`` round-trip afterwards is the acknowledgement: a
        worker processes messages in order, so its reply to a message sent
        second proves it has already handled the registration sent first.
        """
        self.page.evaluate(
            """async () => {
                await window.pwaDb?.delete('meta:app', 'basemap.origins');
                const worker = navigator.serviceWorker.controller;
                worker.postMessage({ type: 'register-basemap-origins', origins: [] });
                await new Promise((resolve) => {
                    navigator.serviceWorker.addEventListener(
                        'message',
                        (event) => {
                            if (event.data?.type === 'version') resolve();
                        },
                        { once: true },
                    );
                    worker.postMessage('version');
                });
            }"""
        )

    def stored_basemap_origins(self) -> list[str]:
        """Return the durable ``basemap.origins`` mirror, or an empty list.

        ``map.js`` writes this row in the same function that posts
        ``register-basemap-origins`` (``registerBasemapOrigins``), so it is
        a faithful read-back of whether the page has re-registered — including
        from the ``style.load`` hook, which adds the style's own resolved
        tile hosts after the map settles (SNOW-843).

        Its use is to stop ``forget_basemap_origins`` from silently expiring.
        A re-registration mid-test would refill the allowlist, send the tiles
        back down the classified path, and leave the test passing while
        proving nothing about the branch it was written for.
        """
        origins: list[str] = self.page.evaluate(
            """async () => {
                const row = await window.pwaDb?.get('meta:app', 'basemap.origins');
                return row?.value ?? [];
            }"""
        )
        return origins

    def discard_passive_basemap_cache(self) -> list[str]:
        """Delete every basemap cache that is not a pinned download bucket.

        Snowdesk caches basemap tiles twice, for two different reasons.
        ``snowdesk-basemap-v1`` is a passive stale-while-revalidate cache
        holding whatever the user happened to look at; the
        ``snowdesk-basemap-pinned-*`` buckets hold what they deliberately
        downloaded. Only the second is a promise the product makes.

        The suite's coverage-edge assertions are about the pinned bucket,
        and they cannot be made at all while the passive cache is warm:
        merely opening the map caches a country-level view, and MapLibre
        renders a scaled-up parent tile wherever an exact tile is missing,
        so a viewport hundreds of kilometres outside any downloaded area
        still draws — from the passive cache, at a zoom nothing was stored
        at. That is correct behaviour and a nice touch for the user; it is
        simply not the thing under test, and leaving it in place means
        "where does the stored map stop" has no observable answer.

        So the passive cache is discarded and the pinned buckets are left
        exactly as the download left them. What remains on disk afterwards
        is precisely what the user asked for, which is what the coverage
        assertions are entitled to assume.

        Returns:
            The names of the caches deleted, for the failure message.

        """
        deleted: list[str] = self.page.evaluate(
            """async () => {
                const names = await caches.keys();
                const passive = names.filter(
                  (name) =>
                    name.startsWith('snowdesk-basemap-') &&
                    !name.startsWith('snowdesk-basemap-pinned-'),
                );
                await Promise.all(passive.map((name) => caches.delete(name)));
                return passive;
            }"""
        )
        return deleted

    def go_offline(self) -> None:
        """Switch on Offline mode AND physically remove the network.

        Both, deliberately, and the order matters.

        The switch is what a user presses, so it is what the suite drives.
        But a render test whose only guarantee is the switch is measuring
        the switch: if the switch leaks — and
        ``test_offline_toggle_is_watertight.py`` exists because it does —
        then a map that "rendered offline" may simply have fetched what it
        needed over a connection the user asked it not to use, and the test
        passes while proving nothing.

        So the proxy is cut too. After this call the network is not merely
        unwanted, it is gone: anything that draws came off the disk. That
        makes every render assertion in this suite unambiguous, and leaves
        the watertightness of the switch to the one test whose subject it
        is.

        ``reject`` rather than ``blackhole`` is the default condition
        because it is the common one — a radio that is off — and because a
        hang would add each read path's full timeout budget to every probe.
        ``blackhole`` has its own test.
        """
        self.switch_offline_mode(True)
        self.network.set_mode("reject")

    def open_network_menu(self) -> None:
        """Open the network menu, which is a native ``<details>``.

        SNOW-921: was ``open_account_menu``, and pressed the avatar. The
        "Offline mode" switch — this suite's only reason to open a menu at
        all — now lives behind the connectivity symbol instead.
        """
        menu = self.page.locator("details[data-network-panel]")
        if not menu.evaluate("(el) => el.open"):
            menu.locator("summary").click()
        self.page.wait_for_function(
            "() => document.querySelector('details[data-network-panel]')?.open === true",
            timeout=5_000,
        )

    def close_network_menu(self) -> None:
        """Close the network menu if it is open."""
        menu = self.page.locator("details[data-network-panel]")
        if menu.evaluate("(el) => el.open"):
            menu.locator("summary").click()

    # -- Camera ---------------------------------------------------------------

    def jump_to(
        self,
        longitude: float,
        latitude: float,
        zoom: float,
        idle_timeout: int = 60_000,
    ) -> None:
        """Move the camera and wait for MapLibre to settle.

        ``jumpTo`` rather than ``flyTo``: an animated move fires a stream of
        tile requests along the flight path, which would pollute the
        proxy's log with traffic no user gesture asked for and make a
        "nothing left the device" assertion meaningless.

        Args:
            longitude: Target longitude.
            latitude: Target latitude.
            zoom: Target zoom.
            idle_timeout: How long the map may take to settle, in ms. The
                Winter map draws past the border through three workers, and the first view of a place
                reads every tile cold: 20 s timed out on CI (2 Dec 2026) for
                a view that settled in time on the next journey. 60 s still
                catches a hang.

        """
        self.page.evaluate(
            """([lng, lat, zoom]) => {
                window.snowdeskMap.jumpTo({ center: [lng, lat], zoom });
            }""",
            [longitude, latitude, zoom],
        )
        self.wait_for_map_idle(timeout=idle_timeout)

    def wait_for_map_idle(self, timeout: int = 20_000) -> None:
        """Wait until MapLibre reports it has finished what it can.

        ``idle`` is the only event that means "no further rendering is
        expected without new input". Offline it still fires — tiles that
        cannot be fetched resolve as errored rather than staying pending,
        which is precisely the behaviour the bounded read paths in
        ``sw.js`` exist to guarantee, so a hang here is itself a finding.
        """
        self.page.wait_for_function(
            """() => {
                const map = window.snowdeskMap;
                if (!map) return false;
                return map.loaded() && map.areTilesLoaded();
            }""",
            timeout=timeout,
        )

    # -- Driving the product's own controls ----------------------------------

    def choose_basemap(self, key: str, idle_timeout: int = 60_000) -> None:
        """Pick a basemap from the map's own picker.

        Coverage is per basemap — an area stored under OpenFreeMap is not
        coverage for swisstopo — so which one is active when the download
        runs is part of what the fuzzer varies, and it has to be chosen the
        way a user chooses it rather than written straight into
        localStorage.

        Args:
            key: A basemap the picker offers, e.g. ``"swisstopo_winter"``.
            idle_timeout: How long the new style may take to settle, in ms
                (see ``jump_to``).

        """
        self.page.click("#basemap-toggle")
        self.page.wait_for_selector("#basemap-menu", state="visible")
        # The basemaps are one level down the layers menu, behind its
        # Basemap row (the-layers-menu-is-on-off-then-options.md); level
        # one holds only the per-layer switches.
        self.page.click('#basemap-menu [data-layers-open="basemap"]')
        self.page.wait_for_selector(
            '#basemap-menu [data-layers-page="basemap"]', state="visible"
        )
        self.page.click(f'#basemap-menu button[data-basemap-key="{key}"]')
        # `aria-checked`, not the localStorage key. Picking the basemap
        # that is ALREADY active is a deliberate no-op in
        # map_basemap_picker.js — it closes the menu and writes nothing —
        # so a wait on the storage key hangs for exactly the draw where
        # the fuzzer happens to pick the default. `aria-checked` is true
        # in both cases, which is what "this basemap is the active one"
        # actually means.
        self.page.wait_for_selector(
            f'#basemap-menu button[data-basemap-key="{key}"][aria-checked="true"]',
            state="attached",
            timeout=20_000,
        )
        # The picker swaps the whole MapLibre style. Wait for the new one
        # to settle before returning: a download started mid-swap would
        # fetch against the outgoing style's sources.
        self.wait_for_map_idle(timeout=idle_timeout)

    def select_region(self, name: str) -> None:
        """Find a region through the map's search and select it.

        Search rather than a synthetic click on the canvas: a click needs
        the region's pixel position, which changes with every camera move,
        and search is what a user actually does to reach a named place.

        Args:
            name: The region's display name.

        """
        self.page.wait_for_function(
            "() => typeof MAP !== 'undefined' && MAP !== null && MAP.loaded()",
            timeout=30_000,
        )
        self.page.click("#search-toggle")
        self.page.wait_for_selector("#search-input", state="visible")
        self.page.fill("#search-input", name)
        result = self.page.locator("#search-results .search-result").first
        result.wait_for(state="visible", timeout=10_000)
        result.click()
        # The region sheet opening with its "…" menu is the signal that the
        # selection landed. The ribbon's own roundel is not drawn at any
        # width since SNOW-1173; the menu's Download proxies it (SNOW-1524).
        self.page.wait_for_selector(
            REGION_MENU_TRIGGER, state="visible", timeout=15_000
        )

    def download_selected_region(self, timeout_ms: int = 240_000) -> None:
        """Press the download roundel and wait for it to report ``done``.

        ``done`` is not a stored flag: ``map_region_download.js`` recomputes
        it as a live cache read of BOTH halves — every tile, and every
        render dependency (``a-downloaded-area-is-verified-by-what-it-renders.md``).
        So waiting for it is waiting for the area to be genuinely
        renderable, which is the precondition every offline assertion in
        this suite then rests on.

        Args:
            timeout_ms: How long the download may take. Generous by
                default: this is several hundred real tiles from a live
                origin, and a slow origin is not a test failure.

        Raises:
            AssertionError: If the roundel ends in ``error`` rather than
                ``done``.

        """
        # Open the sheet's menu and press Download, as a user does. The
        # state is read from the hidden roundel it proxies, which
        # map_region_download.js owns.
        self.page.locator(REGION_MENU_TRIGGER).click()
        self.page.locator(DOWNLOAD_PROXY).click()
        roundel = self.page.locator("#map-download-control")
        self.page.wait_for_function(
            """() => {
                const state = document.getElementById('map-download-control')
                    ?.dataset.downloadState;
                return state === 'done' || state === 'error'
                    || state === 'incomplete';
            }""",
            timeout=timeout_ms,
        )
        state = roundel.get_attribute("data-download-state")
        assert state == "done", (
            f"The download of {self.subject.region_id} "
            f"({self.subject.region_name}, {self.subject.tile_count} tiles) "
            f"finished in state {state!r} rather than 'done'. "
            "'incomplete' means the tiles arrived but a render dependency "
            "— the style, a TileJSON or the sprite — did not, so the area "
            "cannot draw offline however complete its tile set looks.\n  "
            + self.diagnostics()
        )

    def wait_for_base_layer(self, timeout_ms: int = 240_000) -> int:
        """Wait for the shared base layer to finish landing (SNOW-856).

        Needed because the top-up is deliberately NOT part of the download
        the roundel reports on. ``basemap_download_runner.js``'s
        ``topUpBaseLayer`` runs after ``settle``, so ``done`` means the AREA
        is complete — which is the truth the roundel should tell — and the
        shared layer is still arriving behind it. A test that measured ink
        below z10 without waiting here would be racing several hundred
        tiles and would fail intermittently for a reason that has nothing
        to do with what it is asserting.

        Settles on the bucket's entry count holding steady rather than on a
        target number: the count depends on the fuzzed basemap (a
        two-source style stores twice as many) and on how much of the layer
        the passive cache had already supplied.

        Args:
            timeout_ms: How long the top-up may take. As generous as the
                download's own default, and for the same reason — these are
                real tiles from a live origin.

        Returns:
            How many entries the base-layer bucket ended up holding.

        Raises:
            AssertionError: If no base-layer bucket ever appears.

        """
        self.wait_until(
            """async () => {
                const names = await caches.keys();
                const name = names.find(
                    (n) => n.startsWith('snowdesk-basemap-pinned-base-'),
                );
                if (!name) return false;
                const count = (await (await caches.open(name)).keys()).length;
                if (count === 0) return false;
                const settled = window.__baseLayerCount === count;
                window.__baseLayerCount = count;
                return settled;
            }""",
            timeout=timeout_ms,
            polling=1000,
        )
        count: int = self.page.evaluate("() => window.__baseLayerCount || 0")
        assert count > 0, (
            "No shared base layer was stored after downloading "
            f"{self.subject.region_id} under {self.subject.basemap_key}. "
            "Without it the map is blank below z10 — the whole of SNOW-856."
        )
        return count

    def stored_band_tiles_at(self, longitude: float, latitude: float) -> list[str]:
        """Return the download-band tiles stored for one point, if any.

        The cache-level replacement for "the canvas is blank outside
        coverage" (SNOW-856). Once a shared base layer exists,
        MapLibre's ``findLoadedParent`` stretches an ancestor over
        undownloaded ground, so pixels can no longer answer "is there
        detail stored here?". This asks it directly.

        Searches EVERY pinned bucket, not just the region's own: a tile is
        available offline whichever bucket holds it, and the question is
        what the device can draw, not who fetched it. Deliberately scoped
        to ``MICRO_BAND`` — shallower hits are the base layer doing its job and
        are not detail.

        Matching is on the ``/{z}/{x}/{y}`` path segment rather than a
        rebuilt url, so it holds across every basemap's url shape and does
        not need to know the host rotation.

        Args:
            longitude: Degrees east.
            latitude: Degrees north.

        Returns:
            The matching urls, empty when nothing in the band is stored.

        """
        segments = []
        for zoom in range(MICRO_BAND[0], MICRO_BAND[1] + 1):
            x, y = lon_lat_to_tile(longitude, latitude, zoom)
            segments.append(f"/{zoom}/{x}/{y}")
        found: list[str] = self.page.evaluate(
            """async (segments) => {
                const names = (await caches.keys()).filter(
                    (n) => n.startsWith('snowdesk-basemap-pinned-'),
                );
                const hits = [];
                for (const name of names) {
                    const cache = await caches.open(name);
                    for (const request of await cache.keys()) {
                        const url = new URL(request.url).pathname;
                        if (segments.some((s) => url.includes(s))) {
                            hits.push(name + ' :: ' + request.url);
                        }
                    }
                }
                return hits;
            }""",
            segments,
        )
        return found

    # -- What actually drew ---------------------------------------------------

    def basemap_ink(self) -> float:
        """Return how much of the map canvas is drawn basemap, 0.0–1.0.

        The suite's central measurement, and the reason it is a measurement
        rather than a screenshot comparison: the question
        ``a-downloaded-area-is-verified-by-what-it-renders.md`` poses is
        "did the basemap draw", and every fuzzed subject draws something
        different. A golden image would have to be regenerated for each of
        149 regions and would fail on a font-rendering change; a coverage
        ratio holds across all of them.

        MapLibre is constructed without ``preserveDrawingBuffer``, so
        ``canvas.toDataURL()`` reads back blank — the drawing buffer is
        gone by the time script runs. Playwright's element screenshot goes
        through the compositor instead and captures what is genuinely on
        screen, which is also the thing a user would be looking at.

        "Ink" is the fraction of sampled pixels that differ from the
        style's background colour. An area with stored tiles has roads,
        contours and labels over that background and scores well above
        zero; a viewport outside coverage is the background alone and
        scores at zero.

        Returns:
            Fraction of sampled pixels that are not the background colour.

        """
        with self._overlays_hidden():
            shot = self.page.locator("#map canvas").screenshot(type="png")
        image = Image.open(io.BytesIO(shot)).convert("RGB")
        # Downsample before counting: a 1280x720 canvas is a million
        # pixels, the answer needs two significant figures, and the sample
        # must be cheap enough to take at every probe point.
        image = image.resize((160, 90))
        pixels = list(image.getdata())
        # The modal colour IS the background: with the overlays hidden, an
        # uncovered viewport is the style's background layer and nothing
        # else, and deriving the colour beats hard-coding a hex that
        # differs per basemap and per theme.
        background: tuple[int, int, int] = max(set(pixels), key=pixels.count)

        def differs(pixel: tuple[int, int, int]) -> bool:
            # A tolerance, not equality — the compositor's colour
            # management shifts flat fills by a unit or two, and counting
            # that as ink would score an empty viewport as fully covered.
            return sum(abs(a - b) for a, b in zip(pixel, background)) > 12

        return sum(1 for pixel in pixels if differs(pixel)) / len(pixels)

    @contextmanager
    def _overlays_hidden(self) -> Iterator[None]:
        """Hide Snowdesk's own map layers for the duration of the block.

        Without this the measurement is not about the basemap at all. The
        danger choropleth, the region outlines and the downloaded-tiles
        squares are drawn onto the SAME canvas, they cover most of
        Switzerland, and they keep painting perfectly well when the
        basemap does not — which is the behaviour the product wants and
        the reason a naive pixel count reported ~10% "coverage" over
        ground with no stored tiles at all.

        The split is structural rather than a list of layer ids: every
        Snowdesk overlay is fed by a ``geojson`` source, and every basemap
        layer by the style's own ``vector``/``raster`` sources. So a new
        overlay added later is excluded automatically, and no id here can
        go stale. The style's ``background`` layer has no source at all and
        deliberately stays visible — it is what "blank" is supposed to look
        like.
        """
        hidden: list[str] = self.page.evaluate(
            """() => {
                const map = window.snowdeskMap;
                const style = map.getStyle();
                const overlaySources = new Set(
                  Object.entries(style.sources)
                    .filter(([, source]) => source.type === 'geojson')
                    .map(([id]) => id),
                );
                const ids = style.layers
                  .filter((layer) => overlaySources.has(layer.source))
                  .map((layer) => layer.id)
                  .filter((id) => map.getLayoutProperty(id, 'visibility') !== 'none');
                for (const id of ids) map.setLayoutProperty(id, 'visibility', 'none');
                return ids;
            }"""
        )
        try:
            self.wait_for_map_idle()
            yield
        finally:
            self.page.evaluate(
                """(ids) => {
                    const map = window.snowdeskMap;
                    for (const id of ids) {
                      if (map.getLayer(id)) {
                        map.setLayoutProperty(id, 'visibility', 'visible');
                      }
                    }
                }""",
                hidden,
            )

    def diagnostics(self) -> str:
        """Return the console context to attach to a failing assertion.

        Every failure in this suite is "the map did not look right", and on
        its own that is not actionable. The console is where the reason is
        — a CSP refusal, a 504 from the worker, a source that never
        loaded — so it is attached to the failure rather than left in a
        log nobody opens.
        """
        rejections = self.page.evaluate("() => window.__offlineRejections || []")
        lines = [
            *(f"console  {line}" for line in self.console_errors[-15:]),
            *(f"rejected {line}" for line in rejections[-5:]),
            *(f"maplibre {line}" for line in self.tile_errors()[-10:]),
            *(f"fonts    {line}" for line in self.style_fonts()),
            *(f"toast    {line}" for line in self.download_toasts()),
        ]
        return "\n  ".join(lines) if lines else "(console clean)"

    def download_toasts(self) -> list[str]:
        """Return the download-failure toast the app is showing, if any.

        ``revealBasemapDownloadError`` shows the quota, budget and busy
        toasts by their own ids, and every other failure as
        ``#map-download-failed-toast`` (SNOW-1582), so the visible one's id
        names why a download ended in ``error`` where the roundel's state
        cannot.

        SNOW-1331: and the worker's sample of what failed — up to five
        ``{url, status, why, detail}`` the toast carries as
        ``data-failures`` — so a failing assertion names the URLs and
        statuses rather than only a count.
        """
        toasts: list[str] = self.page.evaluate(
            """() => [...document.querySelectorAll(
                    '[id^="map-download-error-toast"], #map-download-failed-toast')]
                .filter((el) => !el.classList.contains('hidden'))
                .map((el) => {
                    const line = `${el.id}: ${el.textContent.trim().replace(/\\s+/g, ' ')}`;
                    const failures = el.getAttribute('data-failures');
                    return failures ? `${line} failures=${failures}` : line;
                })"""
        )
        return toasts

    def style_fonts(self) -> list[str]:
        """Return each fontstack in the live style, with the layers using it.

        A download pins the glyphs of every ``text-font`` in the live style
        against the basemap's own glyph server (``glyphURLs``), so a layer
        carrying a font that server does not host fails the download. This
        names the layers, which the 404 in the console does not.
        """
        fonts: list[str] = self.page.evaluate(
            """() => {
                if (typeof MAP === 'undefined' || !MAP) return [];
                const style = MAP.getStyle();
                const byFont = new Map();
                for (const layer of (style && style.layers) || []) {
                    const font = layer.layout && layer.layout['text-font'];
                    if (!font) continue;
                    const key = JSON.stringify(font).slice(0, 80);
                    if (!byFont.has(key)) byFont.set(key, []);
                    byFont.get(key).push(layer.id);
                }
                return [`glyphs ${style && style.glyphs}`].concat(
                    [...byFont].map(([f, ids]) =>
                        `${f} <- ${ids.length} layers: ${ids.slice(0, 6).join(', ')}`));
            }"""
        )
        return fonts

    def tile_errors(self) -> list[str]:
        """Return basemap tile errors MapLibre has reported since page load.

        Collected by an init script (see the fixture below) rather than
        polled, because ``map.on('error')`` fires and is gone. Offline,
        outside coverage, these are EXPECTED — a blank basemap is the
        correct behaviour, and MapLibre says so by erroring on each missing
        tile. They are a fault only when they appear INSIDE coverage.
        """
        errors: list[str] = self.page.evaluate("() => window.__offlineTileErrors || []")
        return errors


def _session_login(context: Any, live_server_url: str, user: User) -> None:
    """Add a valid Django session cookie for ``user`` to ``context``.

    Builds the session with the test ``Client.force_login()`` rather than
    driving the magic-link email through the browser: this suite is about
    the offline map, and a sign-in journey it does not assert on would just
    be more surface to flake. Same mechanism as ``tests/e2e/conftest.py``.

    Args:
        context: The Playwright browser context.
        live_server_url: Origin the cookie is scoped to.
        user: The ``auth.User`` to authenticate as.

    """
    client = Client()
    client.force_login(user, backend=_TOKEN_BACKEND)
    cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    context.add_cookies(
        [
            {
                "name": settings.SESSION_COOKIE_NAME,
                "value": cookie.value,
                "url": live_server_url,
            }
        ]
    )


@pytest.fixture()
def offline_account(django_db_blocker: Any) -> Account:
    """The account ``offline_map_page`` signs in.

    Its own fixture so a test can give it trips and pins before the page
    loads (SNOW-1582).
    """
    with django_db_blocker.unblock():
        return AccountFactory.create()


@pytest.fixture()
def offline_map_page(
    browser: Browser,
    browser_context_args: dict[str, Any],
    live_server: LiveServer,
    network: RecordingProxy,
    subject: OfflineSubject,
    offline_account: Account,
) -> Iterator[OfflineMapPage]:
    """A signed-in, SW-controlled map page behind the recording proxy.

    The context is built by hand rather than taken from pytest-playwright's
    ``page`` fixture because ``proxy`` is a context-creation argument and
    cannot be applied afterwards — the same constraint that made
    ``no_script_page`` build its own in ``tests/e2e/conftest.py``.

    Two loads, not one, for the reason ``tests/e2e/conftest.py``'s
    ``pwa_page`` documents at length: the navigation that REGISTERS the
    worker was itself never intercepted by it, so the shell is not cached
    until a second, worker-controlled load happens. Every offline
    assertion in this suite depends on that having happened.

    Yields:
        The assembled page.

    """
    account = offline_account

    context = browser.new_context(
        **{**browser_context_args, "proxy": network.playwright_proxy()}
    )
    page_errors: list[str] = []
    # Set once teardown begins closing the context (``file_page_error``).
    phase = {"closing": False}
    page = context.new_page()
    console_errors: list[str] = []

    def _record_page_error(err: Any) -> None:
        """Record a page error the way ``file_page_error`` says."""
        file_page_error(err, page_errors, phase)

    page.on("pageerror", _record_page_error)
    in_flight: dict[Any, float] = {}

    def _request_started(request: Request) -> None:
        """Note a page request as open, with when it started."""
        in_flight[request] = time.monotonic()

    def _request_ended(request: Request) -> None:
        """Forget a page request once it has finished or failed."""
        in_flight.pop(request, None)

    page.on("request", _request_started)
    page.on("requestfinished", _request_ended)
    page.on("requestfailed", _request_ended)
    page.add_init_script(_TRACK_WARMS_JS)
    page.on(
        "console",
        lambda message: (
            console_errors.append(
                f"{message.type}: {message.text} "
                f"({message.location.get('url')}:{message.location.get('lineNumber')})"
            )
            if message.type in {"error", "warning"}
            else None
        ),
    )

    # An unhandled rejection carrying a non-Error value reaches Playwright
    # as a `pageerror` that stringifies to nothing at all — no name, no
    # message, no stack — which names neither what broke nor where. Catch
    # it in the page, where the reason is still intact.
    page.add_init_script(
        """(() => {
            window.__offlineRejections = [];
            addEventListener('unhandledrejection', (event) => {
              const reason = event.reason;
              window.__offlineRejections.push(
                reason && reason.stack
                  ? String(reason.stack)
                  : 'unhandled rejection: ' + String(reason),
              );
            });
          })();"""
    )
    # Collect MapLibre's tile errors as they happen. `map.on('error')` is
    # fire-and-forget, so there is nothing to poll for afterwards unless
    # something is listening from the start.
    page.add_init_script(
        """(() => {
            window.__offlineTileErrors = [];
            const attach = () => {
              if (!window.snowdeskMap) return false;
              window.snowdeskMap.on('error', (event) => {
                const url = event?.sourceId || event?.error?.url || '';
                window.__offlineTileErrors.push(String(event?.error?.message || event) + ' ' + url);
              });
              return true;
            };
            if (!attach()) {
              const timer = setInterval(() => { if (attach()) clearInterval(timer); }, 100);
              setTimeout(() => clearInterval(timer), 30000);
            }
          })();"""
    )
    _session_login(context, live_server.url, account.user)

    surface = OfflineMapPage(
        page=page,
        live_server_url=live_server.url,
        network=network.recorder,
        subject=subject,
        page_errors=page_errors,
        console_errors=console_errors,
        in_flight=in_flight,
    )
    page.goto(live_server.url + "/map/")
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => navigator.serviceWorker.controller?.state === 'activated'",
        timeout=_SW_CONTROL_TIMEOUT_MS,
    )
    if browser.browser_type.name == "webkit":
        # The reload unloads this first visit, and WebKit logs every fetch
        # an unload cuts as a console error, which Playwright's WebKit
        # driver alone raises as a page error. Chromium cancels them
        # silently, so it reloads at once.
        surface.wait_for_boot()
    page.reload()
    page.wait_for_load_state("load")
    page.wait_for_function(
        "() => navigator.serviceWorker.controller?.state === 'activated'",
        timeout=_SW_CONTROL_TIMEOUT_MS,
    )

    try:
        yield surface
    finally:
        # Leave the app online before teardown: a context closed under a
        # forced offline mode persists that mode in IndexedDB, and the
        # deletion below can then race the worker still holding it.
        try:
            surface.switch_offline_mode(False)
        except Exception:  # pragma: no cover - teardown is best-effort
            logger.debug("could not restore online mode during teardown")
        # And let what the page has in flight finish, so the close does not
        # cut it (see `settle_before_close`). After the switch, which can
        # itself set refreshes off.
        try:
            surface.settle_before_close()
        except Exception:  # pragma: no cover - teardown is best-effort
            logger.debug("the page was still busy when teardown closed it")
        # From here on, a fetch or cache read WebKit reports as cut was cut
        # by this close, not by the app (see `is_cut_by_close`). Every
        # other error, and every error raised before this line, still fails.
        phase["closing"] = True
        context.close()
    assert page_errors == [], (
        "JavaScript errors were raised during the test. An offline render "
        "that only 'worked' because a script died halfway is not a passing "
        "offline render:\n  " + "\n  ".join(page_errors)
    )
