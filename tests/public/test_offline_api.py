"""tests/public/test_offline_api.py — Tests for the service-worker endpoint.

Originally covered the SNOW-9 ``/api/offline-manifest/map/`` precache
endpoint as well, but that endpoint was retired in SNOW-79 (PWA shell
rewrite). The remaining surface is ``/sw.js`` itself — served by
``apps.public.views.serve_sw`` and consumed by ``static/js/sw_register.js``.
SNOW-118 added a pre-cached offline fallback page and asserts that the
SW source references it so the network-first navigation strategy can
return it on a both-fail miss.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.test import Client, override_settings

from apps.core import sw_shell


def test_serve_sw_returns_200_with_correct_headers() -> None:
    """``/sw.js`` returns 200 with the required service-worker headers."""
    client = Client()
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/javascript")
    assert response["Service-Worker-Allowed"] == "/"
    assert response["Cache-Control"] == "no-cache"


def test_serve_sw_contains_service_worker_code() -> None:
    """The SW script body contains ``addEventListener`` (proves it is not empty)."""
    client = Client()
    response = client.get("/sw.js")
    assert b"addEventListener" in response.content


def test_serve_sw_references_offline_fallback() -> None:
    """The SW source references the offline fallback URL (SNOW-118).

    Asserts the contract that ``_networkFirst`` falls through to a
    cached offline page when both network and per-page cache miss. A
    runtime test isn't possible in pytest — the SW only executes inside
    a browser context — so we verify the static contract instead.
    """
    client = Client()
    response = client.get("/sw.js")
    assert b"/static/offline.html" in response.content
    assert b"OFFLINE_FALLBACK" in response.content


def test_serve_sw_contains_push_event_handler() -> None:
    """The SW source contains a 'push' event listener (SNOW-228 Web Push spike).

    Asserts the static contract that ``addEventListener('push', ...)`` is
    present in the SW source — a runtime test isn't possible in pytest since
    the SW only executes inside a browser context.
    """
    client = Client()
    response = client.get("/sw.js")
    assert b"addEventListener('push'" in response.content


def test_serve_sw_contains_notificationclick_handler() -> None:
    """The SW source contains a 'notificationclick' event listener (SNOW-228).

    Asserts that the handler that focuses or opens the target URL on
    notification click is present in the SW source.
    """
    client = Client()
    response = client.get("/sw.js")
    assert b"addEventListener('notificationclick'" in response.content


def _offline_page_source() -> str:
    """Return ``static/offline.html`` with its HTML comments stripped.

    The file's own rationale comment quotes the markup it forbids (``no
    <link rel=stylesheet>``), so every content assertion below matches
    against the comment-free source rather than the raw bytes.
    """
    path = Path(settings.BASE_DIR) / "static" / "offline.html"
    assert path.exists()
    content = path.read_text(encoding="utf-8")
    return re.sub(r"<!--.*?-->", "", content, flags=re.DOTALL)


def test_offline_fallback_page_exists_on_disk() -> None:
    """``static/offline.html`` ships and contains the expected heading (SNOW-118)."""
    stripped = _offline_page_source()
    assert "This page isn't available offline" in stripped
    # The page must not pull external CSS — its job is to render with zero
    # network access.
    assert '<link rel="stylesheet"' not in stripped


def test_offline_fallback_page_loads_only_precached_scripts() -> None:
    """Every subresource is one the worker warms onto the device.

    The page originally carried no external asset at all. Each one since
    has been admitted on the same ground: it carries a control that has to
    reach a user whose only reachable page is this one, and restating its
    mechanism inline would be a second implementation to keep in step with
    the first. ``pwa_reset.js`` is §12.7's escape hatch (SNOW-378 /
    SNOW-607); the two audit modules are SNOW-907's offline-content report;
    ``pwa_network_mode.js`` is SNOW-922's Offline mode switch, admitted on
    the strongest version of that ground — the state it recovers from is
    one the worker itself creates, since under ``'offline-forced'`` every
    navigation is answered from cache and a device with no cached shell
    page reaches this page and nothing else, across restarts. SNOW-1308's
    three are the per-area panels that replaced the report's Map downloads
    section, which must not vanish from this page.

    The list is asserted exhaustively, because the rule is not "few
    scripts" but "no script this page cannot fetch when it is doing its
    job". Anything added here must also be added to ``PRECACHE_URLS`` or
    ``AUDIT_SCRIPTS`` in static/js/sw.js — which the next assertion is
    what actually holds.
    """
    stripped = _offline_page_source()
    sources = re.findall(r'<script[^>]+src="([^"]+)"', stripped)
    assert sources == [
        "/static/js/pwa_reset.js",
        "/static/js/pwa_network_mode.js",
        "/static/js/offline_audit_core.js",
        "/static/js/offline_audit.js",
        # SNOW-1308: the per-area panels above the report, and the
        # removal they offer, so downloaded areas never vanish from here.
        "/static/js/basemap_area_removal.js",
        # SNOW-1483: the tile arithmetic, so each area's map reads Yes or
        # No here rather than "Can't tell".
        "/static/js/basemap_download_core.js",
        # SNOW-1473: the swisstopo extent, so a Winter area past the border
        # reads Yes or No here too.
        "/static/js/swisstopo_extent.js",
        "/static/js/offline_journey_core.js",
        "/static/js/offline_journey.js",
    ]

    worker = (Path(settings.BASE_DIR) / "static" / "js" / "sw.js").read_text()
    for source in sources:
        assert f"'{source}'" in worker, (
            f"{source} is loaded by the offline page but never precached — "
            f"offline it answers with the worker's synthesized 504."
        )


def test_offline_fallback_page_carries_the_reset_trigger() -> None:
    """The escape hatch ships on the offline page, hidden until it is wired.

    ``data-pwa-reset-trigger`` is ``pwa_reset.js``'s binding contract — the
    same one the manage page uses (which since SNOW-607 is ``@never_cache``
    and so never loads offline). The panel ships ``hidden``: the reset
    itself needs no network, but the script that runs it is a subresource,
    and a trigger bound to nothing is worse than no trigger on a recovery
    page. See the header comment in ``static/offline.html``.
    """
    stripped = _offline_page_source()
    assert "data-pwa-reset-trigger" in stripped
    assert re.search(r'<div[^>]+id="pwa-reset-panel"[^>]+hidden', stripped)
    # The wipe belongs to pwa_reset.js alone.
    assert "deleteDatabase" not in stripped


def test_offline_fallback_page_carries_the_offline_mode_switch() -> None:
    """The way out of a forced offline mode ships on the page it strands you on.

    Under ``'offline-forced'`` ``sw.js`` refuses the network on every read
    path, navigations included, and answers from cache instead — so a
    device with no shell page cached for the account signed in reaches
    this page and nothing else. The mode is persisted to ``meta:app`` and
    re-hydrated by the worker on every boot, so it survives the tab, the
    worker and the device restarting, and a live signal changes nothing:
    it is the worker refusing, not the radio.

    Before SNOW-922 the only control that ended that state was the switch
    in the app's own chrome, inside the app that would not open, leaving a
    full local-data wipe (which also destroys every downloaded region) as
    the only escape. The switch is here now.

    Hidden until proven, exactly as the reset and audit panels are: the
    module that works it is a subresource, and a switch bound to nothing
    is worse than no switch on a recovery page.
    """
    stripped = _offline_page_source()
    assert re.search(r'<div[^>]+id="network-mode-panel"[^>]+hidden', stripped)
    # A real checkbox with the switch role, matching includes/_switch.html:
    # Tab reaches it and Space toggles it, none of which has to be written.
    assert re.search(
        r'<input[^>]+type="checkbox"[^>]+role="switch"[^>]+id="offline-mode-switch"',
        stripped,
    )
    # The mode itself belongs to pwa_network_mode.js — the page must not
    # restate the persist-then-announce rule, which is the pair that must
    # not drift between here and the nav switch.
    assert "network.mode" not in stripped


# ---------------------------------------------------------------------------
# Kill-switch SW (SNOW-373, spec §6.3 Mechanism B)
# ---------------------------------------------------------------------------


def test_serve_sw_kill_returns_200_with_correct_headers() -> None:
    """``/sw-kill.js`` returns 200 with the same headers as the real SW.

    Root scope + no-cache: once a client is on the kill-switch, we still
    need every subsequent visit to re-fetch so a config flip back to
    ``/sw.js`` picks up promptly (spec §6.4).
    """
    client = Client()
    response = client.get("/sw-kill.js")
    assert response.status_code == 200
    assert response["Content-Type"].startswith("application/javascript")
    assert response["Service-Worker-Allowed"] == "/"
    assert response["Cache-Control"] == "no-cache"


def test_sw_kill_wipes_caches_and_indexeddb() -> None:
    """The kill-switch SW source contains the wipe + unregister contract.

    A runtime test isn't possible in pytest (SW only runs in a browser).
    Instead we verify the static contract that spec §6.3 requires: the
    activate handler references ``caches.delete``, ``indexedDB.deleteDatabase``,
    and ``registration.unregister``. Missing any of the three would let a
    poisoned cache or DB survive a kill-switch activation.
    """
    client = Client()
    response = client.get("/sw-kill.js")
    body = response.content
    assert b"activate" in body
    assert b"caches.delete" in body
    assert b"deleteDatabase" in body
    assert b"registration.unregister" in body


def test_sw_kill_has_no_fetch_handler() -> None:
    """The kill-switch SW deliberately has no ``fetch`` listener.

    Absence of a fetch handler makes the browser bypass the SW for all
    network requests — so the moment this SW activates, the user's page
    traffic goes straight to the network. Adding a fetch listener would
    defeat the point of the kill switch.
    """
    client = Client()
    response = client.get("/sw-kill.js")
    body = response.content.decode("utf-8")
    assert "addEventListener('fetch'" not in body
    assert 'addEventListener("fetch"' not in body


def test_sw_kill_file_exists_on_disk() -> None:
    """``static/js/sw-kill.js`` ships in the repo (not templated at request-time)."""
    path = Path(settings.BASE_DIR) / "static" / "js" / "sw-kill.js"
    assert path.exists()


# ---------------------------------------------------------------------------
# No build identity in the worker (SNOW-1025)
# ---------------------------------------------------------------------------


def test_serve_sw_bytes_do_not_depend_on_the_deploy() -> None:
    """Two deploys with the same shell and release serve byte-identical workers.

    SNOW-933 baked the git SHA into ``/sw.js`` so the update banner could
    name builds. That made the worker's bytes differ on every deploy, so the
    browser installed a replacement even when no shell source had changed.
    SNOW-1025 removed it. The release label is part of the cache name since
    SNOW-1029, so the release is held fixed here: this is the staging case,
    every merge deployed under one label.
    """
    client = Client()
    with override_settings(APP_VERSION="073ee8c68d7465e9", APP_RELEASE="34"):
        first = client.get("/sw.js")
    with override_settings(APP_VERSION="9f21ab4c0de1f2a3", APP_RELEASE="34"):
        second = client.get("/sw.js")

    assert first.content == second.content
    assert first["ETag"] == second["ETag"]
    assert b"BUILD_IDENTITY" not in first.content


def test_sw_js_answers_the_shell_identity_message() -> None:
    """The worker names its ``CACHE_VERSION`` when the page asks.

    ``sw_register.js`` compares it with the ``shell`` field on
    ``/api/version`` before it will even consider showing the banner
    (SNOW-952). A worker that never replies reads as "cannot confirm",
    which fails toward the banner, so a handler deleted by a refactor would
    not fail loudly; it would only make the second gate do all the work.
    """
    path = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"
    content = path.read_text(encoding="utf-8")
    assert "event.data.type === 'shell-identity'" in content
    assert "{ type: 'shell-identity', cache: CACHE_VERSION }" in content


def test_sw_js_answers_the_activation_check() -> None:
    """The worker reports other windows and running downloads (SNOW-1027).

    Activation is origin-wide, so ``sw_register.js`` asks the controlling
    worker whether any other window is on screen or downloading before it
    posts SKIP_WAITING. A worker that cannot answer is treated as "safe", so
    a handler deleted by a refactor would fail silently, putting back the
    bug where one window retires another's download.
    """
    path = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"
    content = path.read_text(encoding="utf-8")
    assert "event.data.type === 'activation-check'" in content
    assert "warming: _warmCacheActiveIds.size > 0" in content
    assert "client.visibilityState === 'visible'" in content


# ---------------------------------------------------------------------------
# Dev shell-cache bypass (SNOW-585)
# ---------------------------------------------------------------------------


@override_settings(SW_DEV_SHELL_BYPASS=True)
def test_serve_sw_flips_dev_shell_bypass_to_true_when_setting_is_on() -> None:
    """``/sw.js`` carries ``DEV_SHELL_BYPASS = true`` when the setting is on."""
    client = Client()
    response = client.get("/sw.js")
    assert b"const DEV_SHELL_BYPASS = true;" in response.content
    assert b"const DEV_SHELL_BYPASS = false;" not in response.content


@override_settings(SW_DEV_SHELL_BYPASS=False)
def test_serve_sw_keeps_dev_shell_bypass_false_when_setting_is_off() -> None:
    """``/sw.js`` carries ``DEV_SHELL_BYPASS = false`` when the setting is off."""
    client = Client()
    response = client.get("/sw.js")
    assert b"const DEV_SHELL_BYPASS = false;" in response.content
    assert b"const DEV_SHELL_BYPASS = true;" not in response.content


@override_settings(SW_DEV_SHELL_BYPASS=True)
def test_serve_sw_kill_is_never_rewritten() -> None:
    """``/sw-kill.js`` is never substituted, even when the setting is on.

    ``serve_sw`` performs the ``DEV_SHELL_BYPASS`` substitution on its own
    response, after calling the shared ``_serve_sw_file`` helper —
    ``serve_sw_kill`` calls that same helper but never runs the
    substitution, so ``/sw-kill.js`` must keep serving the file
    byte-for-byte.
    """
    client = Client()
    response = client.get("/sw-kill.js")
    assert b"DEV_SHELL_BYPASS" not in response.content


def test_sw_js_on_disk_still_carries_the_false_placeholder() -> None:
    """The on-disk ``sw.js`` literal stays ``false`` so a failed substitution fails safe.

    ``apps.public.views.serve_sw`` looks for the exact literal
    ``const DEV_SHELL_BYPASS = false;`` and replaces it — if this literal
    ever drifts (e.g. reformatted to different spacing), the substitution
    silently no-ops rather than raising, which is the intended fail-safe
    behaviour, but only as long as the on-disk default really is ``false``.
    """
    path = Path(settings.BASE_DIR) / "static" / "js" / "sw.js"
    content = path.read_text(encoding="utf-8")
    assert "const DEV_SHELL_BYPASS = false;" in content


# ---------------------------------------------------------------------------
# Derived CACHE_VERSION substitution (SNOW-590)
# ---------------------------------------------------------------------------


def test_serve_sw_substitutes_the_derived_cache_version() -> None:
    """``/sw.js`` ships the hash-derived cache name, never the placeholder.

    The committed literal is inert; ``serve_sw`` rewrites it per response.
    If this regressed, every client would share one frozen cache name and
    stop picking up shell changes — the SNOW-457 regression.
    """
    response = Client().get("/sw.js")
    body = response.content.decode("utf-8")

    assert f"const CACHE_VERSION = '{sw_shell.cache_version()}';" in body
    assert "UNSUBSTITUTED" not in body


@override_settings(DEBUG=True, APP_RELEASE="")
def test_serve_sw_recomputes_the_cache_version_under_debug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Under DEBUG the version is recomputed per request.

    The autoreloader only restarts on ``.py`` edits, so a cached value
    would keep serving a stale cache name after every ``.js`` / ``.css`` /
    template change — exactly the edits that matter here.
    """
    monkeypatch.setattr(sw_shell, "compute_shell_hash", lambda: "0" * 64)
    first = Client().get("/sw.js").content.decode("utf-8")

    monkeypatch.setattr(sw_shell, "compute_shell_hash", lambda: "1" * 64)
    second = Client().get("/sw.js").content.decode("utf-8")

    assert "const CACHE_VERSION = 'snowdesk-shell-000000000000';" in first
    assert "const CACHE_VERSION = 'snowdesk-shell-111111111111';" in second


@override_settings(DEBUG=False, APP_RELEASE="")
def test_serve_sw_caches_the_cache_version_when_not_debug(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With DEBUG off the version is computed once per process.

    ``/sw.js`` is served ``Cache-Control: no-cache``, so browsers
    revalidate it on every page load; re-hashing ~15 files per request
    would be pure waste. The tree is immutable between deploys, so the
    cached value cannot go stale in production.

    Note the test settings run with ``DEBUG=True``, so this branch is only
    reachable under an explicit override — without this test the
    production path would never be exercised at all.
    """
    sw_shell.cached_cache_version.cache_clear()
    monkeypatch.setattr(sw_shell, "compute_shell_hash", lambda: "0" * 64)
    first = Client().get("/sw.js").content.decode("utf-8")

    # A changed tree is deliberately NOT picked up until the process restarts.
    monkeypatch.setattr(sw_shell, "compute_shell_hash", lambda: "1" * 64)
    second = Client().get("/sw.js").content.decode("utf-8")

    assert "const CACHE_VERSION = 'snowdesk-shell-000000000000';" in first
    assert "const CACHE_VERSION = 'snowdesk-shell-000000000000';" in second

    sw_shell.cached_cache_version.cache_clear()


def test_serve_sw_kill_is_not_version_substituted() -> None:
    """``/sw-kill.js`` never runs the substitution — it has no shell cache.

    The kill switch must stay structurally immune to shell concerns, not
    merely immune by convention.
    """
    response = Client().get("/sw-kill.js")

    assert response.status_code == 200
    assert "snowdesk-shell-" not in response.content.decode("utf-8")


# ---------------------------------------------------------------------------
# Conditional requests (SNOW-622)
# ---------------------------------------------------------------------------
#
# ``Cache-Control: no-cache`` makes the browser revalidate on every page
# load, which is the contract these workers need. Without a validator there
# was nothing to revalidate against, so every load re-downloaded the whole
# script — ~2,000 lines for ``sw.js``.


def test_serve_sw_stamps_an_etag() -> None:
    """``/sw.js`` carries an ``ETag`` to revalidate against."""
    response = Client().get("/sw.js")

    assert response["ETag"]
    # Quoted, per RFC 9110 — an unquoted tag is not a valid entity-tag and
    # browsers ignore it, which would silently restore the old behaviour.
    assert response["ETag"].startswith('"')
    assert response["ETag"].endswith('"')


def test_serve_sw_answers_a_matching_if_none_match_with_304() -> None:
    """A client holding the current body gets a bodyless 304."""
    client = Client()
    first = client.get("/sw.js")

    second = client.get("/sw.js", headers={"if-none-match": first["ETag"]})

    assert second.status_code == 304
    assert second.content == b""


def test_the_304_repeats_the_headers_that_govern_the_cached_copy() -> None:
    """A 304 still carries the scope and revalidation rules.

    A worker re-served from the browser's cache needs its root scope and
    its revalidate-every-time rule as much as a freshly-downloaded one.
    """
    client = Client()
    first = client.get("/sw.js")

    second = client.get("/sw.js", headers={"if-none-match": first["ETag"]})

    assert second["Service-Worker-Allowed"] == "/"
    assert second["Cache-Control"] == "no-cache"
    assert second["ETag"] == first["ETag"]


def test_a_stale_if_none_match_gets_the_full_body() -> None:
    """A client holding an older body is served the new one."""
    response = Client().get("/sw.js", headers={"if-none-match": '"not-the-tag"'})

    assert response.status_code == 200
    assert b"addEventListener" in response.content


def test_the_etag_covers_the_substituted_body_not_the_file_on_disk() -> None:
    """The tag changes when the cache version does.

    ``serve_sw`` rewrites ``CACHE_VERSION`` into the body per response, and
    that substitution is exactly what makes a browser treat the worker as
    updated. An ``ETag`` computed over the on-disk file would be stable
    across a shell change and would serve a 304 for a worker the client
    ought to be replacing — the opposite of what SNOW-590 arranged.
    """
    client = Client()

    with override_settings(SW_DEV_SHELL_BYPASS=False):
        plain = client.get("/sw.js")
    with override_settings(SW_DEV_SHELL_BYPASS=True):
        bypassed = client.get("/sw.js")

    assert plain.content != bypassed.content, "fixture failed — bodies are identical"
    assert plain["ETag"] != bypassed["ETag"]


def test_serve_sw_kill_also_supports_conditional_requests() -> None:
    """The kill-switch worker gets the same treatment.

    It is served with the same no-cache contract, so it pays the same
    re-download on every visit without a validator.
    """
    client = Client()
    first = client.get("/sw-kill.js")
    assert first["ETag"]

    second = client.get("/sw-kill.js", headers={"if-none-match": first["ETag"]})
    assert second.status_code == 304
