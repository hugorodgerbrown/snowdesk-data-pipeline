"""
tests/e2e/conftest.py — Playwright fixtures for end-to-end browser tests.

Fixtures defined here:

``browser_context_args``
    Overrides the default Playwright browser-context arguments to grant
    ``clipboard-read``, ``clipboard-write`` and ``notifications``
    permissions. Without the clipboard grants,
    ``navigator.clipboard.writeText()`` throws ``NotAllowedError`` in
    headless Chromium and the share-button fallback path appears broken.
    Without the ``notifications`` grant (SNOW-389),
    ``Notification.permission`` stays ``'default'`` and
    ``self.registration.showNotification()`` inside ``sw.js``'s ``push``
    handler rejects.

``_load_test_data``
    Function-scoped fixture that puts the navigable test dataset (built by
    ``seed_test_dataset`` — ``loaddata`` of the EAWS fixtures +
    ``import_resorts --commit`` + ``seed_test_data --all --commit``) in the
    database before each e2e test that asks for it. The canonical bulletin
    URL ``/ch-4115/martigny-verbier/2026-04-08/`` is present in the seeded
    data and is used by the share-button smoke test.

    Why function-scoped rather than session-scoped: pytest-django's
    ``transactional_db`` fixture (which ``live_server`` implicitly requests
    via ``_live_server_helper``) flushes the DB around every test, so data
    loaded at session start would be washed away.

    The seed takes ~7 s and used to run for every test. Now the first test
    on each worker seeds and copies the result into an in-memory SQLite
    snapshot; every later test restores that copy with SQLite's backup API
    in milliseconds. It only restores into an empty database: a test whose
    other fixtures wrote rows first (``favourites_page`` makes its account
    before this runs) gets a real seed on top of them, as before.

``pwa_page`` (SNOW-389)
    The real-service-worker lifecycle fixture — see its docstring below.
    Before SNOW-389 every test here disabled or stripped
    ``navigator.serviceWorker``, on the belief that a real SW's own
    lifecycle timing could not be asserted on reliably. That spike found
    the opposite, provided the SW is driven correctly: poll
    ``navigator.serviceWorker.controller?.state`` rather than relying on
    Playwright's page/context network-interception hooks, which do not see
    a service worker's own script fetches at all. (SNOW-649 removed the
    suites that used the stripped-``serviceWorker`` pattern, and
    ``signed_in_page`` with them.)

``favourites_page`` (SNOW-414)
    A plain ``page`` + ``live_server`` combination (no ``pwa_page`` — the
    favourites map-surface tests don't drive the SW lifecycle) with a
    session cookie for a regular ``Account``.

``map_3d_page`` (SNOW-1449)
    A signed-in page whose every request off the live server is answered
    from ``tests/e2e/fixtures/map_3d/``: the reader's default basemap and
    the swisstopo winter map as two one-layer styles told apart by
    ``name``, every elevation tile (Mapterhorn's and AWS's) as one
    Terrarium PNG, and anything else refused. No service worker, so no
    request slips past the routes.

``_offline_basemap`` (autouse)
    For any test using ``page``, answers the basemap's style with a
    one-layer fixture and refuses every other request off the live
    server, so no journey downloads or draws third-party tiles.

``no_script_page`` (SNOW-616)
    The same, with ``java_script_enabled=False``. The project position is
    that JavaScript is progressive enhancement and core functionality must
    work without it; nothing tested that until this fixture, so a control
    that only appeared once a script had run was indistinguishable from one
    that worked without. It builds its own context because
    ``java_script_enabled`` is a context-creation argument and cannot be
    flipped on an existing one.
"""

from __future__ import annotations

import re
import sqlite3
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.db import connection
from django.test import Client
from playwright.sync_api import Browser, BrowserContext, Error, Page, Route
from pytest_django.live_server_helper import LiveServer

from apps.accounts.models import Account
from tests.factories import AccountFactory
from tests.seeding import seed_test_dataset

# Kept local (not imported from a test file) so this conftest has no
# dependency on any single test module's internals. Matches the DB name
# constant duplicated across test_offline_favourite_submit.py /
# test_offline_observation_submit.py.
_PWA_DB_NAME = "snowdesk-pwa-v1"

# Session backend used for magic-link / passkey logins — see
# apps/accounts/backends.py. Matches the pattern in
# tests/accounts/test_passkey_views.py's _make_session_client.
_TOKEN_BACKEND = "apps.accounts.backends.TokenBackend"

# SNOW-1669: how many console errors and warnings a page error carries.
_CONSOLE_TAIL = 10


@pytest.fixture()
def browser_context_args(browser_context_args: dict[str, Any]) -> dict[str, Any]:
    """Grant clipboard and notification permissions to the test context."""
    return {
        **browser_context_args,
        "permissions": ["clipboard-read", "clipboard-write", "notifications"],
    }


@pytest.fixture(autouse=True)
def _no_map_past_the_border(settings: Any) -> None:
    """Leave the OpenStreetMap part past the Swiss border off every e2e page.

    SNOW-1615 made the Winter map past the border unconditional: a page
    that renders ``data-osm-style-url`` splices OpenFreeMap's planet tiles
    and the extra swisstopo glyph ranges their French and Italian labels
    need into the boot. Before that, the e2e database never carried the
    ``map_beyond_switzerland`` flag, so no journey here drew it. Drawing it
    on CI pushed ``MAP.loaded()`` from about 7 s to 18–25 s, past the 30 s
    waits under parallel load, on three third-party hosts no journey here
    is about. An empty style URL is the off state the page already reads
    (``map_beyond_switzerland.js`` and ``map.js`` both gate on it), so every
    journey boots as it did before.

    Args:
        settings: pytest-django's settings fixture.

    """
    settings.OPENFREEMAP_STYLE_URL = ""


@pytest.fixture(autouse=True)
def _stub_elevation_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stub the Open-Meteo elevation lookup for every e2e test.

    Creating a ``Favourite`` runs ``apps.favourites.services.create_favourite``
    → ``fetch_elevation``, which makes a live ``requests.get`` to
    ``https://api.open-meteo.com/v1/elevation`` with a 30s timeout. The favourite-submit / drain tests replay that POST against
    the real ``live_server`` (deliberately un-mocked at the ``page.route``
    layer — ``page.route`` only intercepts *browser* requests, never the
    server's own outbound HTTP), so the round-trip is at the mercy of a
    third-party API: a slow or rate-limited Open-Meteo stalls the drain past
    the test's poll timeout, which is exactly the CI flake in SNOW-479 /
    test_favourites.

    ``live_server`` runs in-process, so patching the name in
    ``apps.favourites.services``'s namespace (where it's looked up at call
    time) is visible to the server thread — the same mechanism that makes
    ``override_flag`` work here. Patched autouse because no e2e test should
    depend on an external API; tests that never create a favourite are
    unaffected.
    """
    monkeypatch.setattr(
        "apps.favourites.services.fetch_elevation",
        lambda latitude, longitude, base_url=None: 1500.0,
    )


# The walkthrough opens by itself on a device's first visit to the map, and
# every context here is a new device: its card would lie over the journey.
# The key is static/js/phone_guide_core.js's KEY. The intro's test opens the
# walkthrough from Help instead.
_WALKTHROUGH_SHOWN = (
    "try { localStorage.setItem('snowdesk.phone-tabs.introduced', 'shown'); }"
    " catch (_e) { /* an opaque origin has no storage */ }"
)

_BASEMAP_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "basemap"


@pytest.fixture(autouse=True)
def _offline_basemap(request: pytest.FixtureRequest, settings: Any) -> None:
    """Answer every request off the live server for a test that uses ``page``.

    No journey here is about the basemap's own tiles, yet each one that
    opened the map downloaded swisstopo's and drew them in software WebGL:
    on a two-core CI runner that alone took a favourites journey from about
    20 s to 80 s. The basemap's style is answered with a one-layer style
    (with an attribution, for the credits the full-map journey reads),
    glyph ranges with an empty PBF (a refused one errors the label tiles
    and the map never reports itself loaded), and everything else off the
    server is refused. Snowdesk's own layers come from the live server and
    are untouched. Fixtures that build their own context
    (``map_3d_page``, ``no_script_page``) route it themselves or have no
    map. A service worker's own fetches are not routed; only
    ``pwa_page`` runs one, and its journey reads no tile.

    Args:
        request: pytest's fixture request, to see whether ``page`` is used.
        settings: pytest-django's settings fixture.

    """
    if "page" not in request.fixturenames:
        return
    page: Page = request.getfixturevalue("page")
    live_server: LiveServer = request.getfixturevalue("live_server")
    context = page.context
    context.add_init_script(_WALKTHROUGH_SHOWN)
    style = (_BASEMAP_FIXTURE / "style.json").read_text(encoding="utf-8")
    server = re.escape(live_server.url)
    # Routes match last-registered first: the refusal goes in first.
    context.route(re.compile(rf"^(?!{server})https?://"), lambda route: route.abort())
    context.route(
        settings.BASEMAP_STYLES[settings.BASEMAP],
        lambda route: route.fulfill(body=style, content_type="application/json"),
    )
    context.route(
        re.compile(r"^https://glyphs\.invalid/"),
        lambda route: route.fulfill(body=b"", content_type="application/x-protobuf"),
    )


def _raw_connection() -> sqlite3.Connection:
    """Return the test thread's open ``sqlite3`` connection to the test DB.

    Asked for afresh each time: a management command can close Django's
    connection, so one fetched before the seed may be closed after it.
    """
    connection.ensure_connection()
    raw = connection.connection
    assert isinstance(raw, sqlite3.Connection)
    return raw


# This worker's copy of the freshly seeded database, taken by the first
# ``_load_test_data`` that seeds an empty one (see the module docstring).
_seeded_snapshot: sqlite3.Connection | None = None


@pytest.fixture()
def _load_test_data(django_db_blocker: Any) -> None:
    """Put the navigable test dataset in the database before an e2e test.

    Restores this worker's snapshot of a fresh seed when the database is
    empty, and otherwise seeds for real (taking the snapshot the first time
    it seeds an empty database). The test DB is a file (``E2E_TEST_DB``), so
    the live-server thread's own connection sees the restored rows.
    """
    global _seeded_snapshot  # noqa: PLW0603 -- one snapshot per worker process, by design
    with django_db_blocker.unblock():
        empty = not User.objects.exists()
        if empty and _seeded_snapshot is not None:
            _seeded_snapshot.backup(_raw_connection())
        else:
            seed_test_dataset()
            if empty:
                _seeded_snapshot = sqlite3.connect(":memory:")
                _raw_connection().backup(_seeded_snapshot)
    # The restore swaps every table under Django's feet, content types
    # included, so drop the ids it has cached for them.
    ContentType.objects.clear_cache()
    # The ratings API caches its payload server-side (cache.get_or_set keyed on
    # country/date). LocMemCache persists across tests in one process, so a
    # prior test that hit /api/ratings/ against the empty (pre-load) DB would
    # otherwise leave an empty payload cached and starve this test's ribbon.
    cache.clear()


# ---------------------------------------------------------------------------
# SNOW-389 — real service-worker lifecycle fixtures
# ---------------------------------------------------------------------------


def _delete_pwa_db(page: Page) -> None:
    """Delete the PWA IndexedDB so the next test starts from a clean slate.

    Same pattern as ``_delete_db`` in ``test_pwa_client_signals.py`` —
    duplicated here (rather than imported) so this conftest has no
    dependency on a particular test module.
    """
    page.evaluate(
        """(name) => new Promise((resolve) => {
            try {
              const req = indexedDB.deleteDatabase(name);
              req.onsuccess = () => resolve();
              req.onerror = () => resolve();
              // No onblocked handler: it fires while the delete is still
              // pending (blocked by db.js's live, self-yielding connection),
              // not done — resolving there returns before the DB is gone. See
              // tests/js/test_db.js's deleteDb() for the full rationale.
            } catch (_e) { resolve(); }
          })""",
        _PWA_DB_NAME,
    )


def _describe_page_error(err: Error, url: str, console_tail: Iterable[str]) -> str:
    """Describe a page error with enough to find what raised it (SNOW-1669).

    Args:
        err: The error Playwright reported.
        url: The page's URL when it was raised.
        console_tail: The console's last errors and warnings before it.

    Returns:
        The message and page, then the stack, or a note that there was
        none, then the console tail.

    """
    lines = [f"{err.message or err.name or 'Error'} on {url}"]
    lines.append(err.stack or "(no stack: not raised by page script)")
    tail = list(console_tail)
    if tail:
        lines.append("Console before it:")
        lines.extend(f"  {line}" for line in tail)
    return "\n".join(lines)


def _unregister_service_workers(page: Page) -> None:
    """Unregister every SW registration for the current origin, best-effort."""
    page.evaluate(
        """async () => {
            if (!('serviceWorker' in navigator)) return;
            const regs = await navigator.serviceWorker.getRegistrations();
            await Promise.all(regs.map((r) => r.unregister().catch(() => {})));
          }"""
    )


def _wait_for_sw_control(page: Page, timeout: int = 5000) -> None:
    """Wait until ``navigator.serviceWorker.controller`` is activated.

    A registered service worker is not necessarily a *controlling* one —
    the controller reference only appears once the activated worker has
    actually claimed the page. Polling ``controller?.state`` (rather than
    Playwright's page/context network-interception hooks, which don't see
    a service worker's own fetches at all — see the module docstring)
    is the one reliable signal that the SW is ready to intercept fetches,
    so callers gate on this (SNOW-516) before doing anything that depends
    on the SW being in control, e.g. going offline.
    """
    page.wait_for_function(
        "() => navigator.serviceWorker.controller?.state === 'activated'",
        timeout=timeout,
    )


@dataclass
class PwaPage:
    """A ``Page`` with a real, activated service worker plus lifecycle helpers.

    Bundles the raw Playwright ``Page`` with two invariant-checking helpers
    every SNOW-389 lifecycle test needs:

    ``wait_for_event``
        Poll ``queue:events`` in IndexedDB for a telemetry emit and return
        its row once found.

    ``assert_sw_absent``
        The "never stuck / adrift / abandoned" check — no SW registration,
        no ``snowdesk-shell-*`` caches, no ``snowdesk-pwa-v1`` IndexedDB.
        This is the central invariant SNOW-389 exists to enforce after a
        kill switch, a forced reset, or a min-version update.

    ``page_errors``
        Populated by the ``pwa_page`` fixture's ``pageerror`` listener
        (same technique as ``tests/e2e/test_share_button.py``) so every
        lifecycle test gets the template-tag-in-JS-comment / script-parse
        regression guard for free, without repeating the boilerplate in
        each test file. Tests that care can assert ``pwa_page.page_errors
        == []`` explicitly; ``pwa_page``'s own teardown asserts it too.
    """

    page: Page
    live_server_url: str
    page_errors: list[str]


@pytest.fixture()
def pwa_page(live_server: LiveServer, page: Page) -> Iterator[PwaPage]:
    """A ``Page`` navigated to ``/`` with the real SW registered and activated.

    Unlike every other fixture in this file, this one does NOT disable or
    strip ``navigator.serviceWorker`` — it is what SNOW-389's lifecycle
    tests use specifically to drive the real ``/sw.js``. Waits for
    first-install activation, then reloads once more: a fresh
    registration has no prior controller, so ``sw.js`` activates
    automatically without needing ``skipWaiting()`` (see the header
    comment in ``static/js/sw.js``) and its ``activate`` handler calls
    ``clients.claim()``, which hands control of the page to the new
    worker — but the very first navigation that triggered registration in
    the first place was never itself intercepted (the SW didn't exist yet
    when it was requested), so the shell's own HTML is NOT cached until a
    second, SW-controlled load happens. Every scenario in
    ``docs/testing-scenarios.md`` §"PWA Shell" after P1 lists "Scenario P1
    completed" as a precondition — this reload is what makes that true for
    every consuming test, not just the install test itself.

    Teardown unregisters any SW registration and deletes the
    ``snowdesk-pwa-v1`` IndexedDB so the next test starts clean — fixtures
    that disable the real SW don't need this (there is nothing to clean up);
    this one drives it, so it owns cleaning up after it.

    Scales ``Math.random`` below 0.01 before the first navigation so ``telemetry.js``'s sample-rate gate
    (``pwa.sw.installed`` / ``.activated`` / ``.update_available`` /
    ``.update_applied`` are sampled at 25% on repeat launches) always
    passes — without it, a test asserting on more than one of those events
    in the same page-load session would be flaky, since only the first
    ``pwa.sw.*`` emit per session is forced to 100% by the
    first-launch bump. The values stay random, and are never a constant:
    MapLibre names each message to its worker with ``Math.random()``, and
    with every name the same, a message replaces the one still waiting in
    the worker's queue. A lost "set layers" message then failed the next
    "update layers" one (SNOW-1669).

    Two further guarantees make ``queue:events`` rows deterministic to
    assert on (SNOW-427 — the ``pwa.sw.installed`` CI flake):

    1. **The buffer never drains.** ``queue:events`` is a drain-by-design
       buffer: ``telemetry.js`` POSTs it to ``/api/telemetry`` on
       ``pagehide`` (every reload!), on a 30s interval, and past a depth
       threshold, deleting the rows on any 2xx — and the receiver returns
       204 whatever it does with the events. An init-script stub makes
       ``window.fetch`` resolve with a synthetic 503 for that endpoint on
       every page load of this fixture; ``telemetry.js``'s 5xx branch
       leaves the rows in place for the next (equally stubbed) retry. A
       resolved 503 rather than a rejection because ``pwa_offline.js``
       wraps ``window.fetch`` too and repaints the header connectivity
       symbol as OFFLINE whenever a fetch REJECTS — a rejecting stub would
       strike the symbol through the moment telemetry.js's ``online``-event
       flush fires, breaking the offline tests that wait on its state. The stub is JS-level, so it also covers the ``pagehide``
       flush's ``keepalive`` fetch, which Playwright's ``page.route``
       cannot see. ``navigator.sendBeacon`` (the critical-event fast
       path) is not ``fetch`` and is unaffected.

    2. **The SW lifecycle rows land before the reload.** ``pwa.sw.installed``
       and ``pwa.sw.activated`` reach ``queue:events`` via an async chain
       (SW ``postMessage`` → page message task → ``emit()``'s IndexedDB
       reads/writes) that is still settling when the controller's state
       first reads ``activated`` — reloading at that instant can tear the
       page down mid-chain, and since the browser fires ``install`` /
       ``activate`` once per SW instance the rows are then lost for good.
       The fixture polls for both rows before reloading, inside ONE
       ``evaluate`` call per the one-round-trip rule (see
       ``test_pwa_push_journey.py``'s module docstring).

    Yields:
        A ``PwaPage`` bundling the page with the lifecycle-assertion
        helpers.

    """
    page_errors: list[str] = []
    # SNOW-1669: an error with no message reads "Error" alone, which names
    # neither what threw nor where. So each one carries the page it was
    # raised on, its stack, and the console's last errors and warnings
    # before it (bar the GPU driver's WebGL notes, which are noise). An error
    # with no stack at all was not made by page script, and the console is
    # then the only trace of what failed just before it.
    console_tail: deque[str] = deque(maxlen=_CONSOLE_TAIL)
    page.on(
        "console",
        lambda message: (
            console_tail.append(
                f"{message.type}: {message.text} ({message.location.get('url', '')})"
            )
            if message.type in ("error", "warning")
            and not message.text.startswith("[.WebGL-")
            else None
        ),
    )
    page.on(
        "pageerror",
        lambda err: page_errors.append(
            _describe_page_error(err, page.url, console_tail)
        ),
    )
    page.add_init_script(
        """(() => {
            const realRandom = Math.random.bind(Math);
            Math.random = () => realRandom() * 0.01;
          })();"""
    )
    # SNOW-1669: MapLibre rebuilds an error its worker threw with
    # ``Object.create(Error.prototype)``, which has no stack, and Playwright
    # then reports the rejection as a bare "Error". The rejection's own
    # message is still on the object, so it is written to the console, which
    # ``console_tail`` prints with the failure.
    page.add_init_script(
        """window.addEventListener('unhandledrejection', (event) => {
            const reason = event.reason;
            console.error(
              'unhandled rejection:',
              (reason && reason.message) || String(reason),
              JSON.stringify(reason),
            );
          });"""
    )
    # Guarantee 1 above — answer the telemetry drain POST with a synthetic
    # 503 so queue:events rows stay observable for the whole test.
    page.add_init_script(
        """(() => {
            const realFetch = window.fetch.bind(window);
            window.fetch = (input, init) => {
              const url =
                typeof input === 'string' ? input : (input && input.url) || '';
              if (url.includes('/api/telemetry')) {
                return Promise.resolve(
                  new Response('', {
                    status: 503,
                    statusText: 'pwa_page fixture: telemetry drain blocked',
                  }),
                );
              }
              return realFetch(input, init);
            };
          })();"""
    )
    page.goto(live_server.url + "/map/")
    page.wait_for_load_state("load")
    _wait_for_sw_control(page)
    # Guarantee 2 above — both SW lifecycle rows must be in queue:events
    # before the reload can be allowed to happen.
    telemetry_state = page.evaluate(
        """async ({ timeoutMs }) => {
            const wanted = ['pwa.sw.installed', 'pwa.sw.activated'];
            const deadline = Date.now() + timeoutMs;
            let seen = [];
            while (Date.now() < deadline) {
              const rows = await window.pwaDb.getAll('queue:events');
              seen = rows.map((r) => r.event);
              if (wanted.every((w) => seen.includes(w))) {
                return { ok: true, seen };
              }
              await new Promise((r) => setTimeout(r, 100));
            }
            return { ok: false, seen };
          }""",
        {"timeoutMs": 15_000},
    )
    assert telemetry_state["ok"], (
        "pwa.sw.installed / pwa.sw.activated did not both reach queue:events "
        f"before the SW-controlled reload; events present: "
        f"{telemetry_state['seen']!r}"
    )
    # Second, SW-controlled load — see the docstring above for why this is
    # needed to make "Scenario P1 completed" actually true.
    page.reload()
    page.wait_for_load_state("load")
    # Re-confirm control after the reload (SNOW-516) rather than assuming
    # the first wait's guarantee still holds post-reload.
    _wait_for_sw_control(page)
    yield PwaPage(page=page, live_server_url=live_server.url, page_errors=page_errors)
    assert page_errors == [], "JS errors during the test:\n\n" + "\n\n".join(
        page_errors
    )
    _unregister_service_workers(page)
    _delete_pwa_db(page)


def _session_login(context: BrowserContext, live_server_url: str, user: User) -> None:
    """Add a valid Django session cookie for ``user`` to the browser context.

    Builds the session via Django's test ``Client.force_login()`` — the
    same mechanism ``tests/accounts/test_passkey_views.py``'s
    ``_make_session_client`` uses — rather than driving the magic-link
    email or WebAuthn passkey sign-in flow through the browser, which
    SNOW-389's lifecycle tests don't need to exercise. ``force_login()``
    writes the session key straight onto ``client.cookies``, which is then
    handed to Playwright as a real cookie for the live-server origin.

    Args:
        context: The Playwright browser context to add the cookie to.
        live_server_url: Origin the cookie is scoped to.
        user: The ``auth.User`` to authenticate as.

    """
    client = Client()
    client.force_login(user, backend=_TOKEN_BACKEND)
    session_cookie = client.cookies[settings.SESSION_COOKIE_NAME]
    context.add_cookies(
        [
            {
                "name": settings.SESSION_COOKIE_NAME,
                "value": session_cookie.value,
                "url": live_server_url,
            }
        ]
    )


@dataclass
class FavouritesPage:
    """A plain (no real-SW) ``Page`` authenticated as a regular Account.

    This does not go through ``pwa_page`` — the favourites map-surface
    tests don't need a real service-worker lifecycle, and skipping it keeps
    the fixture cheap.
    """

    page: Page
    live_server_url: str
    account: Account


@pytest.fixture()
def favourites_page(
    live_server: LiveServer, page: Page, django_db_blocker: Any
) -> FavouritesPage:
    """A live-server ``page``, navigated nowhere yet, with an account session.

    Tests using this fixture are responsible for their own ``page.goto()``:
    the session cookie must be added to the browser context before the first
    navigation to the live-server origin.

    Args:
        live_server: The live Django server.
        page: The Playwright page (real SW registration untouched — this
            fixture doesn't disable it, but favourites tests don't drive
            the SW lifecycle either way).
        django_db_blocker: pytest-django's DB-access guard, unblocked here
            to create the ``Account``.
        settings: pytest-django's settings fixture, to pin ``BASEMAP``.

    Returns:
        A ``FavouritesPage`` bundling the page, server URL, and account.

    """
    with django_db_blocker.unblock():
        account = AccountFactory.create()
    _session_login(page.context, live_server.url, account.user)
    return FavouritesPage(page=page, live_server_url=live_server.url, account=account)


@dataclass
class NoScriptPage:
    """A ``Page`` with JavaScript disabled, authenticated as a regular Account.

    SNOW-616: the project position is that JavaScript is progressive
    enhancement and core functionality must work without it. Nothing tested
    that until this fixture — every other e2e page runs with scripts on, so
    a control that only exists once a script has run looked identical to one
    that does not.

    The context is built by hand rather than through the ``page`` fixture,
    because ``java_script_enabled`` is a context-creation argument: it
    cannot be flipped on a context that already exists.
    """

    page: Page
    live_server_url: str
    account: Account


@pytest.fixture()
def no_script_page(
    browser: Browser,
    browser_context_args: dict[str, Any],
    live_server: LiveServer,
    django_db_blocker: Any,
) -> Iterator[NoScriptPage]:
    """A signed-in page with ``java_script_enabled=False``.

    Navigated nowhere yet — the session cookie has to be added to the
    context before the first navigation to the live-server origin, same
    convention as ``favourites_page``.

    Args:
        browser: The Playwright browser to open a fresh context on.
        browser_context_args: The project's own context defaults, so this
            page differs from every other one in exactly one respect.
        live_server: The live Django server.
        django_db_blocker: pytest-django's DB-access guard, unblocked here
            to create the ``Account``.

    Yields:
        A ``NoScriptPage`` bundling the page, server URL, and account.

    """
    context = browser.new_context(
        **{**browser_context_args, "java_script_enabled": False}
    )
    with django_db_blocker.unblock():
        account = AccountFactory.create()
    _session_login(context, live_server.url, account.user)
    page = context.new_page()
    try:
        yield NoScriptPage(page=page, live_server_url=live_server.url, account=account)
    finally:
        context.close()


_MAP_3D_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "map_3d"


@dataclass
class Map3dPage:
    """A signed-in ``Page`` whose off-server requests are all fixtures."""

    page: Page
    live_server_url: str
    account: Account


@pytest.fixture()
def map_3d_page(
    browser: Browser,
    browser_context_args: dict[str, Any],
    live_server: LiveServer,
    django_db_blocker: Any,
    settings: Any,
) -> Iterator[Map3dPage]:
    """A signed-in page for the 3-D view's journey, with every tile intercepted.

    The reader's default basemap is pinned to IGN (FR), any map but the
    winter one (OpenFreeMap until SNOW-1615 retired it as a choice; the
    ``reader_style.json`` fixture is generic). The deployed default is the
    swisstopo winter map, the one 3-D draws on, and with it the journey's
    swap to the winter map and back would have nothing to swap, so the test
    could not tell 2-D's basemap from 3-D's.

    Routes are matched last-registered first, so the catch-all refusal is
    registered before the fixtures it stands behind. Glyph ranges are
    answered with an empty PBF, as a real glyph server would answer a range
    with no characters in it: a refused glyph fetch errors the danger-map
    label tiles, and the map then never reports itself loaded. The context
    blocks service workers, whose own fetches ``page.route`` cannot see.

    Args:
        browser: The Playwright browser to open a fresh context on.
        browser_context_args: The project's own context defaults.
        live_server: The live Django server.
        django_db_blocker: pytest-django's DB-access guard, unblocked here
            to create the ``Account``.

    Yields:
        A ``Map3dPage`` bundling the page, server URL, and account.

    """
    settings.BASEMAP = "ign_plan"
    context = browser.new_context(
        **{**browser_context_args, "service_workers": "block"}
    )
    with django_db_blocker.unblock():
        account = AccountFactory.create()
    _session_login(context, live_server.url, account.user)
    winter = settings.BASEMAP_STYLES["swisstopo_winter"]
    reader = settings.BASEMAP_STYLES[settings.BASEMAP]
    tile = (_MAP_3D_FIXTURES / "terrarium_tile.png").read_bytes()

    def style(name: str) -> Any:
        """Answer a style request with the named fixture."""
        body = (_MAP_3D_FIXTURES / name).read_text(encoding="utf-8")
        return lambda route: route.fulfill(body=body, content_type="application/json")

    def elevation(route: Route) -> None:
        """Answer an elevation tile, Mapterhorn's or AWS's, with the fixture."""
        route.fulfill(body=tile, content_type="image/png")

    server = re.escape(live_server.url)
    context.route(re.compile(rf"^(?!{server})https?://"), lambda route: route.abort())
    context.route(winter, style("swisstopo_winter_style.json"))
    context.route(reader, style("reader_style.json"))
    dem = settings.MAP_3D_DEM_TILE_URL.split("{z}")[0]
    context.route(re.compile(rf"^{re.escape(dem)}\d+/\d+/\d+"), elevation)
    context.route(
        re.compile(r"^https://s3\.amazonaws\.com/elevation-tiles-prod/"), elevation
    )
    context.route(
        re.compile(r"^https://glyphs\.invalid/"),
        lambda route: route.fulfill(body=b"", content_type="application/x-protobuf"),
    )
    context.add_init_script(_WALKTHROUGH_SHOWN)
    page = context.new_page()
    try:
        yield Map3dPage(page=page, live_server_url=live_server.url, account=account)
    finally:
        context.close()
