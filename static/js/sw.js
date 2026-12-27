/*
 * static/js/sw.js — PWA shell service worker for Snowdesk.
 *
 * Replaces the SNOW-9 precache controller (~190 lines, opt-in "Save
 * offline" button + chunked manifest fetch + version dance) with a
 * minimal runtime cache that makes the second load of any page
 * instant without the user having to opt in. Removes the source of
 * the "stuck on stale data" reports that motivated SNOW-79.
 *
 * Strategies:
 *
 *   - Same-origin static shell  (CSS, JS, fonts, images, manifest,
 *                                /sw.js itself, the region/resort
 *                                GeoJSON feeds which don't change
 *                                between deploys — see STATIC_PATHS
 *                                below for the full list and the
 *                                per-entry safety argument)
 *     → stale-while-revalidate. Cache-served responses get an added
 *       ``X-SW-Cache: hit`` header (SNOW-482) so the page can tell a
 *       replay apart from a real network round-trip.
 *
 *   - HTML navigations          → network-first with a per-page cache
 *                                fallback so an offline reload still
 *                                surfaces the last-seen version, and a
 *                                pre-cached /static/offline.html if the
 *                                requested URL has never been visited
 *                                (SNOW-118). Every cache-fallback branch
 *                                also gets ``X-SW-Cache: hit`` (SNOW-482).
 *
 *   - A trip's own route        (SNOW-965: /trips/<uuid>/route.geojson)
 *     → network-first, kept stamped with the signed-in principal and
 *     served offline to that principal only (_privateJsonNetworkFirst).
 *
 *   - The danger ratings        (SNOW-1704: /api/ratings/ and
 *                                /api/rating-subdivisions/, dated and
 *                                season) — STATIC_PATHS members, so a
 *                                download and the shell warm still keep
 *                                them, but read network-first with a
 *                                cache fallback (_ratingsNetworkFirst).
 *                                A dated ratings answer with nothing for
 *                                its day is never stored.
 *
 *   - A weather sheet           (SNOW-965: /api/weather/<id>/detail/)
 *     and the problem-terrain feed (SNOW-1379: /api/problem-terrain/?d=)
 *     → network-first, kept unstamped, served offline on an exact url
 *     match only (_publicJsonNetworkFirst).
 *
 *   - The map's region sheet    (SNOW-1312: /partials/region-sheet/<id>/)
 *     → network-first, kept unstamped under path + ``d`` alone, served
 *     offline on that key; a miss is a 504 carrying
 *     ``X-SW-Offline-Miss: 1`` (_publicPartialNetworkFirst).
 *
 *   - A saved pin's place sheet (SNOW-1313:
 *     /partials/place-sheet/favourite/<uuid>/)
 *     → network-first, kept under the region sheet's path + ``d`` key,
 *     stamped with the principal the answer names, served offline to that
 *     principal only; a miss is the same offline-miss 504
 *     (_privatePartialNetworkFirst).
 *
 *   - Everything else          (most /api/* endpoints, and third-party
 *                                origins not registered as the active
 *                                basemap)
 *     → network-only. Bulletin JSON, calendar partials, and map tiles
 *     must always reflect server-side freshness; cached avalanche
 *     ratings are dangerous, which is why the ratings feeds above are
 *     network-first and fall back to the cache only offline.
 *
 *   - Active basemap origins    (SNOW-484: vector tiles, sprites, glyphs
 *                                from whichever basemap(s) map.js has
 *                                registered via postMessage — see
 *                                _basemapOrigins below)
 *     → stale-while-revalidate against a dedicated BASEMAP_CACHE, so a
 *     previously-browsed map area still renders offline. Only readable
 *     (``cors``) successful responses are cached — never ``opaque``
 *     no-cors responses, which are unreadable by design.
 *
 * Update contract (the important part)
 * -------------------------------------
 * The contract a non-technical user can rely on (SNOW-1025): *a deploy
 * asks nothing of you.* Updates land on their own, out of sight. The only
 * message you ever see is "Snowdesk needs a refresh", and it appears only
 * when this worker is stuck and cannot update without help.
 *
 * The worker does NOT call ``skipWaiting()`` on install. A freshly
 * installed worker sits in the "waiting" state until a page posts
 * ``{ type: 'SKIP_WAITING' }``. ``sw_register.js`` posts it the next time
 * the page is hidden (tab switch, app switch, screen lock), unless a
 * basemap download is in flight. Activation therefore never swaps the
 * worker under a page someone is looking at, and never cuts off a
 * download. On ``activate`` the worker calls ``clients.claim()``. That
 * fires ``controllerchange`` in the page, which reloads only when the user
 * pressed Reload on the stuck-worker banner. A silent activation leaves
 * the open page alone, and its next navigation lands on the new shell.
 *
 * This replaced the SNOW-331 contract ("if there is an update, you see one
 * Reload message"). That contract meant every deploy that touched a shell
 * source interrupted everyone, which taught people to dismiss the one
 * banner that exists for a worker that really is stuck. See
 * docs/decisions/service-worker-updates-apply-silently.md.
 *
 * Claiming here cannot reproduce the dev reload-loop the SNOW-79 design
 * hit. That loop required auto-skipWaiting on install, which we still
 * never do.
 *
 * Dev shell-cache bypass (SNOW-585)
 * ----------------------------------
 * The contract above still leaves one gap in local development: right
 * after a ``git pull`` the OLD worker is still in control (it never
 * skipped waiting), and it is the old worker's ``fetch`` handler that
 * decides what ``static``-classified requests get served — out of ITS
 * ``CACHE_VERSION`` cache, carrying the previous ``map.js`` and friends.
 * The page looks current; the code running it is not. Rejected fix:
 * ``skipWaiting()`` in dev — the page that triggered the install already
 * ran with the old assets, so that trades one stale reload for a second
 * unnecessary one.
 *
 * ``DEV_SHELL_BYPASS`` (declared just below ``CACHE_VERSION``) is a
 * literal ``false`` on disk, rewritten to ``true`` at request time by
 * ``apps.public.views.serve_sw`` when ``settings.SW_DEV_SHELL_BYPASS`` is
 * on (development default; always off in production, enforced by
 * ``apps.core.checks``). When true, ``_staleWhileRevalidate`` skips the
 * cache read AND the cache write and calls ``fetch(request)`` directly —
 * so even a still-in-control old worker serves current bytes on the very
 * next reload, no second reload required. An opt-in escape hatch (a
 * checkbox on ``/_sw-version/``, `static/js/pwa_dev_shell_toggle.js`)
 * restores ordinary stale-while-revalidate behaviour for anyone who
 * deliberately wants to exercise the production cache path locally — see
 * the ``dev-shell-cache`` ``message`` handler below. Production never sets
 * ``SW_DEV_SHELL_BYPASS``, so none of this changes production behaviour.
 * Full rationale: ``docs/decisions/dev-bypasses-the-shell-cache.md``.
 *
 * Cache version
 * -------------
 * ``CACHE_VERSION`` is **derived, not committed** (SNOW-590). The literal
 * below is a placeholder: ``apps.public.views.serve_sw`` rewrites it on
 * every response with ``snowdesk-shell-<shell content hash>``, so any
 * change to a shell source automatically produces a new cache name. There
 * is nothing to bump by hand — the old ``bin/sw-version`` ritual and its
 * committed hash file are gone, along with the merge conflict they caused
 * on every concurrent branch touching ``static/js/``.
 *
 * A new version string changes the bytes of this script, which is what
 * makes the browser detect the update and surface the banner. On
 * ``activate``, every cache key not matching the current version is
 * deleted so old SW deploys leave nothing behind — except the old
 * ``snowdesk-shell-*`` caches, which ``_settleShell`` reaps after the
 * activation, once ``_carryShellContent`` (SNOW-1311) has copied the
 * user's downloaded content (bulletin pages, weather sheets, trip routes,
 * feeds) into the new one. An old shell cache is kept whole whenever that
 * carry did not complete, and the read paths keep finding its entries
 * (``_openShellCache``). The version is also
 * surfaced via a ``message`` handler so devtools can confirm which SW
 * version is in control.
 *
 * Keep the assignment in its exact single-quoted form. The substitution
 * is a regex, and ``apps.core.checks.check_sw_cache_version_substitutable``
 * fails ``manage.py check`` if it stops matching — without that guard an
 * unmatched line would freeze every client on one cache name and stop
 * shell updates reaching anyone (SNOW-457).
 *
 * X-SW-Cache header (SNOW-482, SNOW-490)
 * ----------------------------------------
 * Every same-origin response served from Cache Storage — the
 * stale-while-revalidate cache hit and all three ``_networkFirst``
 * cache-fallback branches — is rebuilt via ``_stampCacheHit()`` with an
 * added ``X-SW-Cache: hit`` header before it reaches the page.
 * (``_basemapStaleWhileRevalidate`` serves its cache hits un-rebuilt:
 * those responses are cross-origin, so ``pwa_offline.js``'s same-origin
 * check already excludes them from the sync clock without a stamp.)
 * ``static/js/pwa_offline.js`` reads this header to distinguish a
 * Cache-Storage replay from a genuine server round-trip: only 2xx,
 * un-stamped same-origin responses advance the persisted "last synced"
 * clock and append a ``log:sync`` row.
 *
 * The synthesized 504 fallbacks in ``_staleWhileRevalidate`` and
 * ``_basemapStaleWhileRevalidate`` (an offline cache miss with no network
 * to fall back to) carry ``X-SW-Cache: miss`` instead. They also have
 * ``url === ''`` (a synthesized ``Response`` has no URL), which
 * ``pwa_offline.js`` treats as un-resolvable rather than resolving it
 * against the page's own URL — belt and braces against a synthesized
 * fallback ever being counted as a successful sync (SNOW-490).
 *
 * X-SW-Principal header (C1, docs/code-reviews/2026-08-03-js-review.md)
 * ---------------------------------------------------------------------
 * The shell cache is the one persistent store in the PWA that held page
 * HTML with no record of who it was rendered for, so an offline
 * navigation after a sign-out replayed the previous user's
 * ``/account/`` hub page. ``_networkFirst`` now refuses to cache a
 * ``Cache-Control: no-store`` response at all, and stamps every other
 * navigation with ``X-SW-Principal`` — the account its HTML was rendered
 * for, read from the response's own ``<meta name="pwa-user-id">``. The
 * offline read serves an entry only to that same principal. Full
 * rationale, and why the stamp comes from the body rather than IndexedDB,
 * sits above ``_networkFirst`` below.
 *
 * Scope
 * -----
 * Registered from /sw.js (root path) so the SW controls the whole
 * site. The Service-Worker-Allowed header on the response from
 * ``public.views.serve_sw`` makes that scope explicit.
 *
 * Background Sync (SNOW-376)
 * ---------------------------
 * The ``sync`` event listener below is keyed on the single shared tag
 * ``static/js/mutation_queue_core.js`` exports as ``SYNC_TAG``
 * (``'mutation-queue'``), registered by ``static/js/mutation_queue.js`` at
 * enqueue-time via ``registration.sync.register(...)`` (feature-detected —
 * a no-op on browsers without ``SyncManager``, e.g. iOS Safari). Two
 * cases:
 *
 *   - A tab is still open → post ``{type: 'drain-mutations'}`` to it;
 *     ``sw_register.js``'s message bridge calls the REAL
 *     ``window.pwaMutationQueue.drain()``, which already has ``window.pwaDb``
 *     / ``window.pwaTelemetry`` wired up, rather than duplicating that
 *     logic here. This path resolves ``waitUntil`` immediately, before the
 *     page's own drain has even run — it deliberately does NOT throw to
 *     get a Background Sync reschedule if that drain leaves retryable
 *     rows; the page's own 30s timer / ``visibilitychange`` / ``online``
 *     triggers carry it forward instead (see ``_handleMutationSync``'s
 *     own docstring for the full rationale).
 *   - No tab is open (the actual Background-Sync case this API exists
 *     for) → self-drain directly against IndexedDB using the shared
 *     ``mutation_queue_core.js`` helpers, since a worker has no
 *     ``window.pwaDb``. If any row still needs a further retry after this
 *     pass, the handler THROWS so ``event.waitUntil`` rejects — that's
 *     what tells the browser to reschedule the sync per its own backoff.
 *
 * Account-change guard (SNOW-462)
 * --------------------------------
 * ``_selfDrainMutations()`` only fires with no tab open, so it cannot read
 * ``<meta name="pwa-user-id">`` — there is no page. Instead it best-effort
 * reads the last-seen principal persisted by the page in ``meta:app``
 * (key ``mutations.principal``, written by
 * ``static/js/mutation_queue.js``'s ``_reconcilePrincipal()``) and
 * discards (deletes, does not replay) any row whose stamped ``principal``
 * doesn't match it. This is a best-effort backstop, not the airtight
 * guarantee — the page-side drain-guard in ``mutation_queue.js``'s
 * ``_processRow()`` is what makes the property hold whenever a tab is
 * open; SNOW-463 is the server-side backstop that makes it hold
 * regardless.
 *
 * SNOW-1262 adds three records to the same pass, so a route drawn offline
 * resolves whether or not a tab sees it replay: a row with a ``kind`` that
 * succeeds leaves an acknowledgement in ``meta:app``
 * (``mutations.ack:<key>``) before it is deleted; every failed or
 * rescheduled row keeps the response's ``last_status`` / ``last_error``;
 * and a ``kind`` row the guard above discards leaves
 * ``mutations.discard-notice`` for the next page load to show.
 *
 * i18n: this worker never renders UI, so there are no translatable
 * strings.
 */

'use strict';

// SNOW-376: pure backoff/classification helpers shared with the page
// (static/js/mutation_queue.js). A worker has no <script> tags, hence
// importScripts rather than a second <script src> tag. Wrapped in
// try/catch so a transient 404 / network hiccup on this one script can't
// take down SW startup — the ``sync`` handler below falls back to a
// literal tag string when the global didn't load.
try {
  importScripts('/static/js/mutation_queue_core.js');
} catch (_importErr) {
  // Non-fatal — see fallback in the 'sync' listener below.
}

// SNOW-496: pure fetch-classification/cache-eviction helpers, extracted so
// they can be unit-tested directly (tests/js/test_basemap_cache_core.js)
// rather than only via a real, slow-to-drive service worker. Same guarded
// importScripts idiom as above — a transient 404 can't take down SW
// startup; _classifySync/_classifyCrossOriginGet/_trimCache below fall back
// to an inline literal when the global didn't load.
try {
  importScripts('/static/js/basemap_cache_core.js');
} catch (_importErr) {
  // Non-fatal — see the inline fallbacks in _classifySync,
  // _classifyCrossOriginGet and _trimCache below.
}

// SNOW-615: a ~180-line change-log lived here, one entry per shell change
// naming the CACHE_VERSION it bumped ("v13", "v14", … "v67") and which
// files it touched. Every line of it described a ritual that no longer
// exists: SNOW-590 made CACHE_VERSION derived, so nothing is bumped by
// hand and no change "gets" a version. The block had drifted to naming
// bin/sw-version — a script deleted by that same ticket — as the thing
// that stamps the value.
//
// git log over this file records the same history, accurately and without
// implying a step a contributor has to perform.

// Placeholder — substituted per-response by apps.public.views.serve_sw with
// the derived `snowdesk-shell-<hash>` name (SNOW-590). The value here is
// never what a browser sees; it is deliberately not a plausible version
// string so that a substitution failure is obvious in devtools rather than
// looking like a legitimate cache name.
const CACHE_VERSION = 'snowdesk-shell-UNSUBSTITUTED';

// SNOW-585: literal placeholder substituted by apps.public.views.serve_sw
// (never serve_sw_kill) on its own response, when settings.SW_DEV_SHELL_BYPASS
// is on — the exact string 'const DEV_SHELL_BYPASS = false;' is replaced with
// '... = true;' before the response is returned. The on-disk default stays
// 'false', so a failed substitution (a typo in either copy of the literal)
// fails safe: production semantics, not an accidental bypass. See "Dev
// shell-cache bypass" below and docs/decisions/dev-bypasses-the-shell-cache.md.
const DEV_SHELL_BYPASS = false;

// SNOW-484: a dedicated cache for the active basemap's cross-origin
// responses (vector tiles, sprites, glyphs) — deliberately NOT the shell
// cache (CACHE_VERSION), so a shell-only change (new CSS, new JS) never
// evicts a previously-browsed area's offline basemap coverage. See
// activate's cleanup sweep below for how stale versions of this cache are
// reaped without touching the current one.
const BASEMAP_CACHE = 'snowdesk-basemap-v1';

// A single map browsing session at typical zoom levels issues a few
// hundred vector-tile + sprite + glyph requests across a handful of zoom
// levels (a manual trace panning/zooming one region logged ~150-300
// distinct URLs). 600 gives headroom for a longer session while still
// bounding on-disk growth from origins whose response sizes we don't
// control — this is a count-based cap, not a byte budget (out of scope
// for SNOW-484).
//
// SNOW-1060: the cap counts TILES only. The style JSON, TileJSON, sprite
// and glyph ranges are fetched once per map load, so they are the oldest
// entries — under a whole-cache FIFO a long session trimmed them away and
// the next offline load was blank. See ``_trimPassiveBasemap``.
const BASEMAP_CACHE_MAX_ENTRIES = 600;

// SNOW-1060: the backstop for the entries the tile-only cap exempts. Every
// tile format counts as a tile (``isTileShapedURL`` reads the numeric
// ``/{z}/{x}/{y}`` tail, whatever the extension), so what sits under this is
// the documents themselves: a few dozen per basemap (one style, one to three
// TileJSON, four sprite files, the glyph ranges the style uses). 200 is well
// clear of them across every style; it exists only so that nothing the tile
// test rejects can grow without bound.
const BASEMAP_CACHE_MAX_DOCUMENTS = 200;

// SNOW-614: how many passive basemap puts may land between two trims.
//
// The trim was run after EVERY put, and each run is a full `cache.keys()`
// walk over up to 600 entries — so browsing (and, before SNOW-586 split
// downloads into their own untrimmed buckets, a download) paid an
// enumeration per tile. Amortising over a batch makes it one walk per 32
// tiles instead.
//
// The cap is a soft one already — an insertion-order approximation of LRU,
// not a byte budget — so the cost of batching is that the cache can sit at
// most BASEMAP_CACHE_TRIM_INTERVAL entries over its limit between trims.
// 32 of 600 is ~5% overshoot, small against a bound whose own value is a
// judgement call, and the next trim always brings it back to exactly the
// limit rather than to the limit minus a batch.
const BASEMAP_CACHE_TRIM_INTERVAL = 32;

// Puts into BASEMAP_CACHE since the last trim. Worker-global rather than
// per-cache: there is exactly one passively-trimmed basemap cache (the
// pinned buckets are never trimmed — see `_warmCache`).
let _basemapPutsSinceTrim = 0;

// ---------------------------------------------------------------------------
// Read-path budgets and the offline latch (SNOW-742)
// ---------------------------------------------------------------------------
//
// Every offline fallback below this line used to be a ``catch`` branch, which
// assumes a dead network REJECTS. On a radio that is attached but has no route
// — the Underground, a valley with no coverage, a captive portal that black-
// holes rather than refuses — ``fetch`` does not reject. It hangs on TCP
// retries for tens of seconds to minutes. The catch never ran, so the fallback
// never engaged, and the app sat blank on top of data already on disk.
//
// Two mechanisms, and the distinction between them is the whole design:
//
//   The BUDGETS below are the DETECTOR. They convert a hang into a rejection
//   so the existing fallback paths fire on time. They are not the fix on their
//   own: a budget alone turns one multi-minute hang into a 3-5 second hang per
//   request, indefinitely, which for a day in the backcountry means paying the
//   tax on every navigation and every uncached tile.
//
//   The LATCH is the fix. Once the app has established there is no route it
//   stops asking: read paths skip the network entirely, a cache hit serves and
//   a miss 504s immediately, with no waiting at all, until something says
//   otherwise. That steady state is what the ticket is actually about.
//
// Both apply to READ paths only. ``_warmCache`` keeps unbounded fetches and
// ignores the LATCH — a download is a long operation the user explicitly asked
// for, on a connection they believe they have, and its failures already reach
// them (SNOW-568).
//
// SNOW-748 added a THIRD way into the same steady state: the user asking for
// it from the "Offline mode" row in the network menu, with no failure
// involved at all. See
// ``_networkMode`` below — that mode is not probed, because there is nothing
// to discover.
//
// And it is the one offline mode ``_warmCache`` does NOT ignore. The bypass
// above reasons from a connection the user believes they have; under a forced
// mode the user has told the app not to use the connection they know they
// have, so downloading tiles down it is the app contradicting its own offline
// symbol.
// So a forced mode refuses a new run (``_warmCache``'s first guard) and
// cancels one in flight (``_forceOffline``), while an auto-latch does neither.

// How long a navigation's network attempt gets before it is aborted. Generous
// relative to the tile budget because a navigation is one request whose whole
// page depends on it, and because the fallback it unlocks (the cached shell)
// is a strictly worse answer than the live page when the live page is merely
// slow rather than absent.
const NAVIGATION_FETCH_BUDGET_MS = 5000;

// The navigation budget when this worker already holds a page it could serve
// instead. Shorter, because the wait is spent on the launch screen, which
// cannot show progress (it is the fixed iOS startup image, SNOW-878): on one
// bar with no data, a 5s budget left the logo up for 5s, and 10s for `/`.
// Two seconds is longer than a healthy launch needs (under one second on
// staging), so a working connection still gets the live page.
const NAVIGATION_SAVED_COPY_BUDGET_MS = 2000;

// How long after a navigation fails that the next one skips the network and
// answers from the cache. A launch at `/` that times out is answered with a
// redirect to `/map/` (``_networkFirstFallback``), and that second
// navigation used to pay its own full budget: one dead route, proved twice.
// One timeout is not enough to latch (``OFFLINE_LATCH_THRESHOLD``), so this
// is the narrow memory that stops the second wait without taking the whole
// app offline on a single slow request.
const NAVIGATION_FAILURE_GRACE_MS = 15000;

// The same, for a same-origin shell asset or SWR-cached feed. Equal to the
// navigation budget rather than derived from it: they are independently
// tunable, and a stylesheet the page is blocked on is as load-bearing as the
// document that references it.
const SHELL_FETCH_BUDGET_MS = 5000;

// The same, for a basemap-origin request (tile, sprite, glyph, style JSON).
// Shorter: a map view issues these by the hundred, MapLibre retries and
// overzooms on a failed tile on its own (see the SNOW-492 note on map.js's
// error handler), and three of these timing out is what trips the latch — so
// this number also sets how fast a genuinely dead radio is recognised.
const BASEMAP_FETCH_BUDGET_MS = 3000;

// Consecutive read-path timeouts before the worker latches offline. Any
// successful read-path response resets the count, so a single slow request can
// never latch on its own — but a map page fires many tile requests at once, so
// a genuinely dead radio trips this in one burst (~9s).
const OFFLINE_LATCH_THRESHOLD = 3;

// How long the ``/livez`` probe gets. Shorter than any read budget: its only
// job is to answer "is there a route at all", and a route that cannot manage a
// no-op 200 in two seconds is not one the read paths want back yet.
const OFFLINE_PROBE_BUDGET_MS = 2000;

// Backoff schedule for the unlatch probe, in ms — 30s, then 60s, then 5 min
// for every attempt after that. The last entry repeats rather than growing, so
// a device left latched overnight still notices signal within five minutes.
// One 2s probe per five minutes is a rounding error against the per-request
// tax the latch removes.
const OFFLINE_PROBE_BACKOFF_MS = [30000, 60000, 300000];

// The same-origin endpoint the unlatch probe hits. ``/livez``
// (apps/core/views.py) does no work at all: it never reads request.user, never
// touches the database, and nothing in the middleware stack reads it — so it
// measures the route and nothing else. A worker's own fetches do not re-enter
// its ``fetch`` handler, so this can never be intercepted, cached, or counted
// as one of the timeouts that trips the latch.
const OFFLINE_PROBE_URL = '/livez';

// Three modes, not two (SNOW-748):
//
//   ``'auto'``           — normal operation: read paths use the network,
//                          bounded.
//   ``'offline'``        — LATCHED by the worker itself, after
//                          ``OFFLINE_LATCH_THRESHOLD`` consecutive read-path
//                          timeouts. Read paths do not touch the network at
//                          all, and a probe on a backoff schedule looks for a
//                          route so the app can come back on its own.
//   ``'offline-forced'`` — the USER asked for offline mode, from the "Offline
//                          mode" row in the network menu
//                          (templates/includes/_connection_panel.html). Read paths behave
//                          exactly as they do while latched, but nothing
//                          probes: a mode the user chose is left alone until
//                          the user changes it back.
//
// The distinction is the SNOW-748 fix. SNOW-742 had two values, so a user's
// request was routed into ``_latchOffline()``, which schedules the unlatch
// probe. Pressed while there was a live connection, the probe then succeeded
// — being online is the premise — and put the user back in ``'auto'`` within
// thirty seconds. That was invisible while the control lived in the offline
// banner (which only reveals once the network is already failing, so the probe
// failed too); it cannot survive a toggle reachable from every page.
//
// So the comparisons below are NOT interchangeable. Some mean "any offline
// mode" (``!== 'auto'``) and some mean "auto-latched only" (``=== 'offline'``);
// each site says which it means and why.
let _networkMode = 'auto';

// The ``meta:app`` key ``static/js/pwa_offline.js`` persists the mode under.
// Same string on both sides; see ``_hydrateNetworkMode`` for why the worker
// reads it for itself rather than only being told it.
const NETWORK_MODE_KEY = 'network.mode';

// Memo for that read (SNOW-748), and the flag that makes a live page's
// ``network-mode`` message authoritative over it.
//
// ``_networkMode`` is module scope, so it dies with the worker — and Chrome
// terminates an idle worker after about thirty seconds. A user-forced offline
// mode was therefore silently lost: the restarted worker came back in
// ``'auto'`` and quietly resumed using the network while the header symbol
// still said "offline", with no event fired and nothing to correct it until
// the next page load. ``_hydrateNetworkMode`` is the worker recovering the
// user's standing choice by itself.
let _networkModeHydration = null;
let _networkModePushed = false;
// SNOW-852: has ``_hydrateNetworkMode`` finished? The fetch handler needs a
// SYNCHRONOUS answer to "is it safe to pass this request through untouched",
// because ``event.respondWith`` cannot be called after an await. Before
// hydration settles the worker's ``_networkMode`` is a default, not a fact,
// so this flag is what separates "we know it is auto" from "we have not
// looked yet" — and only the first is safe to pass through.
let _networkModeHydrated = false;

// Did ``_hydrateNetworkMode`` read back a persisted auto-latch and decline
// it? Kept so that a worker which read it while still installing can say so
// once it activates, rather than while another worker controls the page.
let _latchDeclined = false;

// Consecutive read-path timeouts seen while in ``'auto'``. Reset to 0 by any
// successful read-path response, and by an unlatch.
let _consecutiveTimeouts = 0;

// When the last navigation's network attempt failed (``Date.now()``), or 0.
// Read by ``_networkFirst`` against ``NAVIGATION_FAILURE_GRACE_MS``; reset by
// any navigation the network answers.
let _navigationFailedAt = 0;

// Index into OFFLINE_PROBE_BACKOFF_MS for the next probe, and the handle of
// the pending probe timer (null when none is scheduled). The timer is the only
// thing that runs while latched, and ``_unlatch`` clears it.
let _probeBackoffIndex = 0;
let _probeTimer = null;

// True while a probe's fetch is in flight, so a burst of ``online`` events
// (browsers fire several as an interface comes up) cannot stack probes.
let _probeInFlight = false;

/**
 * Trim BASEMAP_CACHE, but only once per ``BASEMAP_CACHE_TRIM_INTERVAL``
 * puts (SNOW-614).
 *
 * @param {Cache} cache
 * @returns {Promise<void>}
 */
async function _trimBasemapCacheEvery(cache) {
  _basemapPutsSinceTrim += 1;
  if (_basemapPutsSinceTrim < BASEMAP_CACHE_TRIM_INTERVAL) return;
  _basemapPutsSinceTrim = 0;
  await _trimPassiveBasemap(cache).catch(() => {});
}

/**
 * SNOW-1060: trim the passive BASEMAP_CACHE by its TILES, keeping the
 * style documents every tile depends on.
 *
 * Tiles are trimmed oldest first to ``BASEMAP_CACHE_MAX_ENTRIES``; every
 * other entry (style JSON, TileJSON, sprite, glyph ranges) is exempt from
 * that count and bounded only by ``BASEMAP_CACHE_MAX_DOCUMENTS``. Without
 * the core this falls back to the plain whole-cache FIFO — a worker that
 * failed to import its core is already degraded, and a third copy of the
 * tile test is not worth carrying for that case.
 *
 * @param {Cache} cache
 * @returns {Promise<void>}
 */
async function _trimPassiveBasemap(cache) {
  const core = self.pwaBasemapCacheCore;
  if (core && core.isTileShapedURL) {
    return core.trimCache(cache, BASEMAP_CACHE_MAX_ENTRIES, {
      isEvictable: core.isTileShapedURL,
      maxOther: BASEMAP_CACHE_MAX_DOCUMENTS,
    });
  }
  return _trimCache(cache, BASEMAP_CACHE_MAX_ENTRIES);
}

// SNOW-586: ONE Cache Storage bucket PER DOWNLOADED AREA
// (``BASEMAP_PINNED_CACHE_PREFIX + areaId``), replacing the single shared
// ``BASEMAP_PINNED_CACHE`` every pinned download used to write into. The
// old design's own entry-count FIFO trim (``BASEMAP_PINNED_CACHE_MAX_ENTRIES``
// below, now gone) deleted the oldest-INSERTED cache entries with no
// record of which download they belonged to — so a new download's trim
// could delete tiles from the MIDDLE of an earlier, unrelated area,
// perforating it rather than removing it. A bucket per area makes
// ``caches.delete(name)`` remove exactly one area, atomically, and
// nothing else — see
// docs/decisions/per-area-pinned-basemap-caches.md for the full
// rationale, including why overlapping areas duplicating tiles on disk is
// an accepted consequence, not a defect.
//
// Still prefixed identically to ``BASEMAP_CACHE`` (``snowdesk-basemap-*``)
// so activate's stale-cache sweep and map_layer_sync_status.js's
// cache-presence probe — both of which discover basemap caches by prefix,
// not a hardcoded name — cover it without further change. Only
// ``_warmCache``'s pinned path ever writes to a pinned bucket; the
// passive ``_basemapStaleWhileRevalidate`` path (ordinary browsing) only
// ever reads/writes/trims ``BASEMAP_CACHE``.
const BASEMAP_PINNED_CACHE_PREFIX = 'snowdesk-basemap-pinned-';

// SNOW-586: the SNOW-521/522 single shared pinned cache's exact name.
// Named explicitly (rather than left to fall out of the prefix filter) so
// activate's cleanup sweep can single it out for deletion even though it
// also matches ``BASEMAP_PINNED_CACHE_PREFIX`` — the scoping comment
// settled "no migration": nobody has a completed per-area download yet,
// so the old undifferentiated blob is simply dropped on upgrade rather
// than split up.
const LEGACY_BASEMAP_PINNED_CACHE = 'snowdesk-basemap-pinned-v1';

// SNOW-613: the memoised pinned-bucket name list, and the promise for an
// enumeration currently in flight.
//
// This used to be re-derived from ``caches.keys()`` on every call, and the
// comment explaining why said a memo "would go stale with no invalidation
// path". There is one now, and the cost of not having it was real: every
// offline tile read paid a full ``caches.keys()``, so a single map pan on a
// device with several downloaded areas issued one enumeration per tile.
//
// Two events invalidate it explicitly:
//
//   1. This worker warms a pinned bucket it has not seen before
//      (``_warmCache`` below).
//   2. The page deletes one — ``evictBasemapAreas`` in static/js/map.js,
//      which posts ``pinned-buckets-changed`` after every eviction (see
//      the message handler).
//
// Those two are not a closed set, and relying on them being one would be
// the same class of trap this review is clearing out: anything that calls
// ``caches.open(BASEMAP_PINNED_CACHE_PREFIX + id)`` outside ``_warmCache``
// creates a bucket the memo cannot see, and the symptom is a downloaded
// tile silently failing to serve offline.
//
// So a MISS re-enumerates unconditionally, and that costs nothing worth
// saving: reaching a pinned miss means the passive basemap cache missed
// too, so this request is already on its way to the network. One
// ``caches.keys()`` is noise beside a network round trip. The memo earns
// its keep on the HIT path — a device panning offline over ground it has
// downloaded, which is thousands of reads that now share one enumeration.
//
// Staleness in either direction is a real fault, not just a slow path: a
// name left in the list would be handed to ``caches.open``, which CREATES
// an empty cache under that name — resurrecting a bucket the user just
// deleted, and one that ``pinnedBucketAreaIds()`` (SNOW-612) would then
// report back to them as an orphaned download.
/** @type {string[]|null} */
let _pinnedNames = null;
/** @type {Promise<string[]>|null} */
let _pinnedNamesInFlight = null;

/**
 * Drop the memoised pinned-bucket list (SNOW-613).
 *
 * @returns {void}
 */
function _invalidatePinnedCacheNames() {
  _pinnedNames = null;
  _pinnedNamesInFlight = null;
}

/**
 * SNOW-586: every live per-area pinned bucket currently in Cache Storage
 * — i.e. every ``caches.keys()`` entry under ``BASEMAP_PINNED_CACHE_PREFIX``
 * EXCLUDING the legacy shared name, which activate's sweep deletes rather
 * than treats as a bucket.
 *
 * SNOW-613: memoised, with the invalidation contract documented above.
 * Concurrent callers share one enumeration rather than each starting their
 * own — a burst of tile requests on a cold memo is the exact case this
 * exists for.
 *
 * @returns {Promise<string[]>}
 */
async function _pinnedCacheNames() {
  if (_pinnedNames) return _pinnedNames;
  if (_pinnedNamesInFlight) return _pinnedNamesInFlight;
  _pinnedNamesInFlight = (async () => {
    const names = await caches.keys();
    const pinned = names.filter(
      (name) =>
        name.startsWith(BASEMAP_PINNED_CACHE_PREFIX) && name !== LEGACY_BASEMAP_PINNED_CACHE,
    );
    // SNOW-812: the bucket names themselves, because "the region says it
    // is downloaded" and "a bucket exists for that region's areaId" are
    // different claims, and the gap between them is only visible here.
    // Enumeration is memoised, so this records once per worker lifetime.
    _debugLog('pinned.buckets', { count: pinned.length, names: pinned });
    return pinned;
  })();
  try {
    const resolved = await _pinnedNamesInFlight;
    // Only memoise a settled result — an invalidation that landed WHILE
    // this enumeration was in flight has already cleared the in-flight
    // handle, and writing the now-stale answer into the memo would undo it.
    if (_pinnedNamesInFlight) _pinnedNames = resolved;
    return resolved;
  } finally {
    _pinnedNamesInFlight = null;
  }
}

/**
 * The pinned-bucket list, re-enumerated after a lookup the memoised one
 * failed to answer (SNOW-613).
 *
 * The memo can only ever be wrong in one direction that costs anything: a
 * bucket that exists but is not in the list, whose tiles then fail to
 * serve offline. That shows up as a miss, so a miss is where it is worth
 * paying to re-check — see the section comment above for why the walk is
 * effectively free on that path.
 *
 * @param {string[]} tried The list the miss was computed against.
 * @returns {Promise<string[]|null>} A fresh list when it differs from
 *   ``tried``; ``null`` when there is nothing new to search.
 */
async function _pinnedCacheNamesAfterMiss(tried) {
  _invalidatePinnedCacheNames();
  const fresh = await _pinnedCacheNames();
  if (fresh.length === tried.length && fresh.every((n, i) => n === tried[i])) {
    return null;
  }
  return fresh;
}

/**
 * Search every live pinned basemap bucket for ``request``, READ-ONLY.
 *
 * SNOW-586: a tile from ANY deliberate download should serve offline
 * regardless of which area's bucket holds it. Stops at the first hit; a
 * tile shared by two overlapping areas is identical bytes in either, so
 * which one answers first makes no difference to what is served.
 *
 * SNOW-613: the buckets are searched in parallel rather than walked in
 * order. A device with several downloaded areas paid one round trip per
 * bucket per tile, serially, on every offline pan. ``Promise.all`` turns N
 * sequential waits into one. A miss then re-enumerates the bucket list and
 * searches again, in case the memoised list was the stale half of the
 * story.
 *
 * SNOW-722: extracted from ``_basemapStaleWhileRevalidate`` unchanged, so
 * the fetch listener's read-only fallback for an UNCLASSIFIED cross-origin
 * GET can reach the same search. Never writes to or trims a pinned bucket
 * (that stays ``_warmCache``'s pinned path's job alone), so ordinary
 * browsing can neither grow nor evict a deliberate download. Never throws:
 * a lookup failure must not break a caller's miss -> network chain.
 *
 * @param {Request} request
 * @returns {Promise<Response|undefined>} The first bucket hit, or
 *   ``undefined`` when no bucket holds it.
 */
async function _searchPinnedBuckets(request) {
  // SNOW-846: the bucket NAME travels with the response, so the trace can
  // say which downloaded area answered rather than only that one did —
  // "which of my downloads is covering this ground" is a question the old
  // hit line could not answer. Unwrapped before returning: this function's
  // contract is still a Response or undefined.
  const searchPinned = async (names) => {
    const hits = await Promise.all(
      names.map(async (name) => {
        try {
          const pinnedCache = await caches.open(name);
          const response = await pinnedCache.match(request);
          return response ? { name: name, response: response } : null;
        } catch (_e) {
          // One bucket failing must not lose the others.
          return null;
        }
      }),
    );
    return hits.find(Boolean) || null;
  };

  try {
    const pinnedNames = await _pinnedCacheNames();
    const pinnedHit = await searchPinned(pinnedNames);
    if (pinnedHit) {
      _debugLog('pinned.search', {
        url: _debugUrlOf(request),
        result: 'hit',
        bucket: pinnedHit.name,
        searched: pinnedNames.length,
      });
      return pinnedHit.response;
    }

    // Missed. The list may be the stale half of the story — re-enumerate
    // and search again if anything has appeared since.
    const freshNames = await _pinnedCacheNamesAfterMiss(pinnedNames);
    if (freshNames) {
      const freshHit = await searchPinned(freshNames);
      if (freshHit) {
        _debugLog('pinned.search', {
          url: _debugUrlOf(request),
          result: 'hit-after-reenumerate',
          bucket: freshHit.name,
          searched: freshNames.length,
        });
        return freshHit.response;
      }
    }
    // The line that answers "the region is downloaded, why is the map
    // blank": every bucket on the device was searched and none of them
    // holds this tile. Either the download never covered it, or the key
    // it was stored under is not the key being asked for.
    _debugLog('pinned.search', {
      url: _debugUrlOf(request),
      result: 'miss',
      searched: (freshNames || pinnedNames).length,
    });
  } catch (_err) {
    // Defensive: the caller falls through to the network.
  }
  return undefined;
}

/**
 * SNOW-722: the read-only cache probe for a cross-origin GET that
 * classification did NOT recognise as a basemap request.
 *
 * ``_classifyCrossOriginGet`` answers ``'basemap'`` only for an origin in
 * the in-memory ``_basemapOrigins`` allowlist, and that Set does not
 * survive the browser terminating an idle worker (Android Chrome does this
 * aggressively). Its recovery path — ``_hydrateBasemapOrigins()`` — can
 * itself fail, and the reported symptom was exactly that: a blank basemap
 * inside an area the app had marked as downloaded, with the pinned buckets
 * sitting full underneath. The allowlist decides what may be WRITTEN; it
 * has no business deciding what may be READ back from a cache this device
 * already holds.
 *
 * So: never writes. An unregistered origin may serve from cache but must
 * never populate one. ``BASEMAP_CACHE`` is searched as well as the pinned
 * buckets, because it can hold tiles written in an earlier session when
 * the allowlist WAS populated.
 *
 * Cost, stated exactly, because every unclassified cross-origin GET on the
 * page reaches this function:
 *
 *   - ONE ``caches.open(BASEMAP_CACHE)`` + ``cache.match(request)``,
 *     unconditionally. No enumeration; a keyed lookup in one bucket.
 *   - The pinned-bucket walk ONLY when at least one pinned bucket exists.
 *     ``_pinnedCacheNames()`` is memoised, so establishing that costs one
 *     ``caches.keys()`` per worker lifetime; with nothing pinned the walk —
 *     and the per-miss ``_pinnedCacheNamesAfterMiss`` re-enumeration behind
 *     it — is skipped entirely.
 *
 * The ``BASEMAP_CACHE`` match is deliberately NOT behind the
 * pinned-emptiness check, and moving it there would reintroduce the bug
 * this function exists to kill. ``BASEMAP_CACHE`` is the PASSIVE cache
 * ordinary online browsing fills, so a user who has panned around a
 * basemap but never run an explicit "Download basemap" has tiles in it and
 * ZERO pinned buckets. Gating the match on a pinned bucket existing would
 * hand exactly that user a blank map over a full cache.
 *
 * @param {Request} request
 * @returns {Promise<Response|undefined>} A cached response, or
 *   ``undefined`` when no partition holds it. SNOW-854: that is not the
 *   same as "go to the network" — the caller checks the offline mode
 *   before it does, and this function is deliberately reached first
 *   either way, because a cache the device holds should be read in every
 *   mode.
 */
async function _readOnlyBasemapCacheProbe(request) {
  try {
    // Unconditional, and it must stay that way — see the docstring's note
    // on the browsed-but-never-downloaded case.
    const cache = await caches.open(BASEMAP_CACHE);
    const cached = await cache.match(request);
    if (cached) {
      _debugLog('probe.passive', { url: _debugUrlOf(request), result: 'hit' });
      return cached;
    }
    // Nothing pinned: skip the walk, and the re-enumeration behind it.
    const pinnedNames = await _pinnedCacheNames();
    if (pinnedNames.length === 0) {
      _debugLog('probe.passive', {
        url: _debugUrlOf(request),
        result: 'miss',
        pinned: 0,
      });
      return undefined;
    }
  } catch (_err) {
    return undefined;
  }
  return _searchPinnedBuckets(request);
}

// SNOW-484: the allowlist of cross-origin basemap origins it is safe to
// cache. A service worker has no DOM, so it cannot itself read the
// basemap picker's data-basemap-url attributes — map.js posts them here
// via a 'register-basemap-origins' message (see the message handler
// below). Populated fresh (replaced, not merged) on every registration
// so a stale allowlist from an earlier page load can't linger. Entries
// are exact ``scheme://host[:port]`` strings.
//
// SNOW-487: this in-memory Set does not survive the browser terminating
// an idle worker — a later ``fetch`` event runs in a fresh global with
// an empty Set even though the durable BASEMAP_CACHE still holds
// previously-cached tiles/sprites/glyphs. ``_hydrateBasemapOrigins()``
// below lazily repopulates it from the durable ``meta:app`` mirror
// ``static/js/map.js`` writes alongside the postMessage.
let _basemapOrigins = new Set();

// SNOW-487: memoises the in-flight (or completed) hydration read so a
// burst of cross-origin requests on a freshly (re)started worker
// triggers one IndexedDB read, not one per request. Reset to null by
// the ``register-basemap-origins`` message handler whenever it replaces
// ``_basemapOrigins``, so a later explicit registration is never
// shadowed by a stale memoised promise.
let _basemapHydration = null;

// SNOW-722: how many times a FAILED hydration read may be retried before
// the empty result is memoised for the rest of the worker's lifetime.
//
// The memo above used to hold a failure just as firmly as a success, so one
// transient IndexedDB error (a concurrent version upgrade, lock contention)
// froze an empty allowlist until the next live page re-registered — every
// tile classified ``network`` and died offline. But an unbounded retry is
// not the answer either: the same ``catch`` covers the PERMANENT case of a
// worker-created DB with no ``meta:app`` store (see ``_openMutationsDb()``'s
// docstring), which would then cost a DB open on every cross-origin request
// forever. A small cap is enough for the transient case, and the read-only
// cache probe in the fetch listener is the actual guarantee behind it.
const BASEMAP_HYDRATION_MAX_ATTEMPTS = 3;

// Failed hydration reads so far, this worker lifetime. Reset alongside
// ``_basemapHydration`` by the ``register-basemap-origins`` handler.
let _basemapHydrationFailures = 0;

// SNOW-585: whether the page has opted BACK IN to ordinary
// stale-while-revalidate behaviour while DEV_SHELL_BYPASS is on (the
// checkbox on /_sw-version/, static/js/pwa_dev_shell_toggle.js). Ignored
// entirely when DEV_SHELL_BYPASS is false (production). Defaults to
// opted-out (false) — the whole point of the bypass is "off means off"
// until a developer deliberately asks for the cache back.
let _devShellCacheOptIn = false;

// Memoises the in-flight (or completed) opt-in hydration read, mirroring
// ``_basemapHydration`` exactly — see ``_hydrateDevShellCacheOptIn()``.
// Reset to null by the ``dev-shell-cache`` message handler whenever it
// replaces ``_devShellCacheOptIn``, so a later toggle is never shadowed by
// a stale memoised promise.
let _devShellCacheHydration = null;

// SNOW-812: whether the page has switched the on-device debug trace on
// (window.pwaDebugLog, static/js/debug_log.js). Off by default and, like
// _devShellCacheOptIn, lost whenever the browser terminates an idle
// worker — so it is rehydrated from the durable 'debug.enabled' meta:app
// row by _hydrateDebugLogEnabled(), and re-asserted by the page's
// 'debug-log-enabled' message on every load.
//
// Everything the worker records is gated on this. A worker that cannot
// tell whether the trace is on records nothing, which is the right
// default: the cost of a missing line is one more reload with the toggle
// confirmed on, and the cost of recording unconditionally is paid by
// every user on every request.
let _debugLogEnabled = false;

// Memoises the in-flight (or completed) debug-flag hydration read,
// mirroring _devShellCacheHydration. Cleared by the 'debug-log-enabled'
// handler so a toggle is never shadowed by a stale memoised promise.
let _debugLogHydration = null;

// Lines recorded since the last broadcast, and the timer that ships them.
// Batched for the same reason the page side batches its IndexedDB writes:
// a single offline pan can emit a line per tile, and one postMessage per
// tile would make the instrumentation the most expensive thing in the
// fetch handler.
let _debugLogPending = [];
let _debugLogTimer = null;

// How long a line may sit unsent, and the cap on the burst held in
// memory. The cap matters more here than on the page: a worker with no
// live client (a background sync, a push) has nothing to flush TO, and an
// uncapped buffer would grow for as long as that worker lives.
const DEBUG_LOG_FLUSH_MS = 250;
const DEBUG_LOG_MAX_PENDING = 200;

// Pre-cached on install so the offline fallback is reliably available
// the moment the network drops, even on the very first navigation that
// loses connectivity. Keep this list short — stale-while-revalidate
// already handles the shell on the second visit.
//
// Both entries are unhashed paths, and that is deliberate rather than an
// oversight. ``collectstatic`` under ``CompressedManifestStaticFilesStorage``
// writes the original filename alongside the hashed one, so the stable URL
// resolves in production. What a stable URL cannot do is serve a page that
// references its assets through ``{% static %}`` — those request the hashed
// name, so a precached unhashed entry would never be matched. Neither entry
// here is reached that way: the worker asks for ``OFFLINE_FALLBACK`` by this
// exact constant, and ``offline.html`` is a plain static file that hardcodes
// ``RESET_SCRIPT`` in its own markup. Precache and request agree, so both
// are hits.
//
// RESET_SCRIPT carries spec §12.7's "Reset local data" escape hatch onto the
// offline page (SNOW-607). The hatch exists for the state where the app is
// broken and the network is gone, so the script that binds it has to survive
// exactly that — without it the control renders bound to nothing, which is
// worse than absent.
//
// SNOW-922: NETWORK_MODE_SCRIPT is in this atomic list for exactly the same
// argument, and it is the stronger case of the two. It carries the Offline
// mode switch onto the recovery page, and the state it exists for is one this
// worker CREATES: under ``'offline-forced'`` every navigation is refused here
// and answered from cache, so a device with no cached shell page for the
// current principal reaches ``offline.html`` and nothing else, for as long as
// the mode persists — which is across restarts, because ``_hydrateNetworkMode``
// restores it. Without this script the one control that ends that state renders
// bound to nothing, and the only exits left are a full local-data wipe or the
// browser's own site-data settings.
const OFFLINE_FALLBACK = '/static/offline.html';
const RESET_SCRIPT = '/static/js/pwa_reset.js';
const NETWORK_MODE_SCRIPT = '/static/js/pwa_network_mode.js';
const PRECACHE_URLS = [OFFLINE_FALLBACK, RESET_SCRIPT, NETWORK_MODE_SCRIPT];

// SNOW-907: the offline-content audit, carried onto the offline page for
// the same reason RESET_SCRIPT is — the moment a user most needs to know
// what this device has stored is the moment the only page they can open
// is the one telling them nothing is.
//
// Deliberately NOT in PRECACHE_URLS. That list goes through one atomic
// ``cache.addAll``, where a single failed entry rejects the whole call,
// fails ``install``, and leaves the device with no worker at all — so
// everything in it has to be load-bearing enough to be worth that. These
// two are not: without them the audit panel stays hidden (the same
// self-guard the reset panel uses) and every other offline path is
// untouched. They are warmed individually below, failures and all.
//
// SNOW-1308: and the per-area panels painted above the report, with the
// shared removal they offer — so a device's downloaded areas never vanish
// from the fallback page. The removal stays inert there (it needs the
// IndexedDB layer, which that page does not load), and offers no control
// rather than a dead one.
const AUDIT_SCRIPTS = [
  '/static/js/offline_audit_core.js',
  '/static/js/offline_audit.js',
  '/static/js/basemap_area_removal.js',
  // SNOW-1483: the tile arithmetic `offline_journey_core.js`'s
  // `tileReading` needs, so the fallback page answers each area's map.
  '/static/js/basemap_download_core.js',
  // SNOW-1473: the swisstopo extent, so `tileReading` can rebuild the urls
  // a Winter area holds past the border.
  '/static/js/swisstopo_extent.js',
  '/static/js/offline_journey_core.js',
  '/static/js/offline_journey.js',
];

// SNOW-912: the page the app IS, re-warmed by ``activate``.
//
// ``activate`` deletes every shell cache that is not the version now
// live, which is the whole point of it — stale HTML pointing at hashed
// assets that no longer exist is worse than no HTML at all. What nothing
// did afterwards was put the map page BACK, so from the moment a deploy
// activated until the user next opened the map while connected, the app
// could not open offline at all. It was silent, it happened on every
// deploy, and the only surface that ever said so was SNOW-907's report —
// which is how it was found: a device nine minutes past a deploy, on a
// train, reporting that the app it was running would not open.
//
// Re-warmed rather than precached on install for two reasons. Install
// runs against the OLD worker's cache generation, so a page fetched there
// would have to be re-fetched here anyway; and ``_warmCache`` already
// knows how to stamp a same-origin HTML response with the principal its
// body declares (SNOW-624), which is what makes the entry servable at all.
const SHELL_PAGE = '/map/';

// SNOW-930: every page the activation re-warms, of which SHELL_PAGE is the
// first and the one ``_canOpenOffline`` asks about. ``/offline/`` joins it
// because it is the page a reader reaches for when the app is not
// behaving, and a page that cannot itself be opened offline is a poor
// place to explain why nothing else can. It was only ever gated behind an
// account by accident (SNOW-930's own reason for existing), and a
// login-gated page can never usefully be warmed at all — the warm would
// fetch a redirect to sign-in.
//
// A list rather than a bespoke second path: the next page that needs this
// should be an entry here, not a third mechanism. ``SHELL_PAGE`` stays a
// single string because ``_canOpenOffline`` asks one question — "will the
// app open" — and the app is the map.
const SHELL_PAGES = [SHELL_PAGE, '/offline/'];

// SNOW-1047: the map lived at `/` until the homepage took the root, so
// bookmarks, shared links and home-screen shortcuts carry map state there
// (`/?d=…`, `/?panel=…`, `/?route_share=…`). Online, `views.home` 301s them
// to `/map/`; offline that request never reaches it, and the fallback below
// matches on pathname, so `/` could never find the cached `/map/` shell. The
// worker answers the same 301 itself, on both paths.
//
// The rule mirrors `apps/public/views.py` `_carries_map_state`: any
// parameter that is not attribution is map state. Keep the two lists equal.
const ATTRIBUTION_PARAM_PREFIXES = ['utm_'];
const ATTRIBUTION_PARAMS = new Set(['ref', 'fbclid', 'gclid', 'mc_cid', 'mc_eid']);

// SNOW-1235: navigations the worker leaves to the browser. A followed route
// share (`/routes/s/<token>/`) and the example route (`/routes/example/`)
// write the share token into the session, but only on a request that
// carries `Sec-Fetch-Dest: document` (apps/core/http.py
// `is_top_level_navigation`, the guard against an `<img>` pointed at the
// link). Any navigation this worker forwards reaches the server as
// `Sec-Fetch-Dest: empty`, so the token was never recorded and the shared
// route never drew for anyone with the app installed. Both are bare
// redirects with nothing to serve offline, so passing them through costs
// nothing. Online only: offline, they still get the shell fallback.
// SNOW-1469: a route share's 3D follow (`/routes/s/<token>/3d/`) seats the
// share token and the session's 3D grant the same way, and the retired
// `/map/3d/` 302s an old `?route_share=` link on to it, so both pass too.
const SESSION_REDIRECT_PATTERNS = [
  /^\/routes\/s\/[^/]+\/$/,
  /^\/routes\/s\/[^/]+\/3d\/$/,
  /^\/routes\/example\/$/,
  /^\/map\/3d\/$/,
];

/**
 * True for a navigation the browser must make itself (SNOW-1235).
 *
 * @param {URL} url The navigation's URL.
 * @returns {boolean}
 */
function _isSessionRedirect(url) {
  return SESSION_REDIRECT_PATTERNS.some((pattern) => pattern.test(url.pathname));
}

/**
 * True when a session redirect may go to the browser (SNOW-1235).
 *
 * Looser than ``_mayPassThrough`` in one case: a worker woken BY the link
 * has not yet read its network mode, and ``respondWith`` must be decided
 * now. Intercepting there would forward the navigation and lose the share
 * once more, and a worker idle long enough to be stopped is the usual
 * state when a link arrives from another app. So an unread mode counts as
 * 'auto'. The cost is narrow: a user who forced Offline mode, then opens a
 * share link the moment the worker wakes, sends that one request, which
 * needs the server to mean anything anyway.
 *
 * @returns {boolean}
 */
function _mayPassThroughSessionRedirect() {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return false;
  return !_networkModeHydrated || _networkMode === 'auto';
}

/**
 * The `/map/` URL a legacy root navigation should be redirected to.
 *
 * @param {URL} url The navigation's URL.
 * @returns {string|null} The absolute redirect target, or null when the
 *     request is not a root navigation carrying map state.
 */
function _legacyRootMapUrl(url) {
  if (url.origin !== self.location.origin || url.pathname !== '/') return null;
  for (const key of url.searchParams.keys()) {
    const attribution =
      ATTRIBUTION_PARAMS.has(key) ||
      ATTRIBUTION_PARAM_PREFIXES.some((prefix) => key.startsWith(prefix));
    if (!attribution) return new URL(SHELL_PAGE + url.search, url.origin).toString();
  }
  return null;
}

// The subresources of a warmed page: same-origin scripts and stylesheets,
// by attribute. A page whose HTML is saved and whose JavaScript is not
// does not open — it paints a blank frame — so warming one without the
// other would move the audit's "The app opens" row to Yes while leaving
// the user with exactly the failure the row exists to catch. See
// ``_warmShellSubresources``.
//
// Matched on the URL's own extension rather than on the tag, because a
// regex over HTML cannot reliably pair an attribute with its element and
// does not need to: a same-origin ``.js`` or ``.css`` in a ``src`` or
// ``href`` is shell either way, and anything else on the page (a preload,
// an icon, the manifest, a canonical link) is not something the map needs
// to boot.
//
// And the scripts a page names in a ``data-*-url`` attribute, which is how
// the map hands its background workers (and the cores and kit they import)
// to map_beyond_switzerland.js: a ``new Worker(url)`` the page starts later.
// Without them a deploy dropped every worker script from the shell, and the
// border map, its relief and its contours failed offline until the reader
// next panned there online — asked for again on every tile batch.
const SHELL_SUBRESOURCE_PATTERN = /(?:src|href|data-[a-z-]+-url)=["']([^"'\s]+\.(?:js|css))(?:\?[^"']*)?["']/gi;

// The ceiling on that list, which bounds what a malformed or hostile page
// could make the worker fetch. It must stay well clear of what the map page
// really names: the carry keeps only the assets this list returns, so
// everything past the ceiling is dropped on every deploy. At 120 that was
// the map's last seventeen modules (help, zoom control, today, stale-day),
// and the offline report rightly read "The app opens: No" after each
// release. tests/public/test_offline_audit_panel.py fails when the map page
// passes half of this.
const SHELL_SUBRESOURCE_LIMIT = 600;

// The images a warmed sheet draws: same-origin ``<img src>`` artwork, which
// today means the weather icons in a resort's place sheet, a region sheet
// and a weather sheet. ``SHELL_SUBRESOURCE_PATTERN`` names only scripts and
// stylesheets, because it answers "will the page boot" and the offline
// report holds it to exactly that — so the icons were never warmed with the
// sheet that draws them, and the carry left each one behind on every deploy
// as an "asset no carried page names". A sheet then opened offline with a
// broken image in every forecast cell.
//
// ``src`` only, never ``href``: a ``<link rel="icon">`` is browser chrome,
// not something a sheet draws. A separate list rather than a wider
// ``SHELL_SUBRESOURCE_PATTERN``, so the boot contract the report verifies is
// unchanged and a missing icon is never mistaken for an app that won't open.
//
// SNOW-1729: and a ``<video poster>``. The map page's first-launch intro
// (public/partials/_map_intro.html) draws its card pictures and hero as
// ``<img src>`` and the weather card's still as its loop's poster, so the
// shell warm keeps every still and a first launch with no signal draws
// every card. The loop itself (``.mp4``) is no image here and no
// STATIC_SHELL_EXTENSIONS member, so it is never cached: offline the card
// shows its poster.
const PAGE_IMAGE_PATTERN = /(?:src|poster)=["']([^"'\s]+\.(?:svg|png|webp|jpe?g|gif))(?:\?[^"']*)?["']/gi;

// A sheet draws at most a week of days at three elevations from fourteen
// icons, so this is a bound on a malformed page, not a working limit.
const PAGE_IMAGE_LIMIT = 100;

// How long ``activate`` waits for the re-warm before it stops waiting.
//
// ``_warmCache``'s own fetches are deliberately unbounded — a basemap
// download of several thousand tiles must not start failing at the read
// paths' five-second budget — so the bound belongs here, on the one caller
// that runs inside a lifecycle handler. It is a stop-WAITING, not a
// cancel: whatever is in flight still writes if it lands. Without it a
// radio that hangs rather than rejecting (SNOW-742's whole subject) holds
// the activation's ``waitUntil`` open for as long as the browser allows.
const SHELL_REWARM_BUDGET_MS = 30000;

// SNOW-1311: how long ``activate`` waits for ``_carryShellContent`` to copy
// the user's content out of the old shell caches. Same shape and reasoning
// as ``SHELL_REWARM_BUDGET_MS``: a stop-WAITING bound on the one caller that
// runs inside a lifecycle handler. A carry that runs out of budget is
// ``incomplete``, so every old shell cache is kept and the next activation
// carries the rest — nothing is reaped on a timeout.
const SHELL_CARRY_BUDGET_MS = 30000;

// SNOW-912: the country both of ``map.js``'s boot fetches hard-code. Named
// here so a grep finds the worker's copy alongside the report's own
// ``BOOT_COUNTRY`` (offline_audit_core.js) the day that changes.
const BOOT_FEED_COUNTRY = 'ch';

// File extensions that count as same-origin static shell. Anything
// not in this set, and not a same-origin GeoJSON feed, falls through
// to network-only. The list deliberately excludes ``.json`` —
// generic JSON paths under /api/ may be region summaries / bulletins,
// which must stay fresh.
const STATIC_SHELL_EXTENSIONS = new Set([
  '.css',
  '.js',
  '.svg',
  '.png',
  '.jpg',
  '.jpeg',
  '.webp',
  '.ico',
  '.woff',
  '.woff2',
  '.webmanifest',
]);

// Same-origin URL paths that are safe to serve stale-while-revalidate.
// Three classes of entry:
//
//   Geo feeds — versioned-by-deploy. Polygon and resort geometry
//   changes only on deploy, so a stale polygon never misleads the user
//   about danger (unlike a stale rating, which would).
//
//   /api/ratings/ and /api/rating-subdivisions/ (SNOW-1529) — members so
//   a download and the shell warm keep them for an offline map, but NOT
//   read stale-while-revalidate: the fetch listener sends them to
//   ``_ratingsNetworkFirst`` (RATINGS_PATHS below). Until SNOW-1704 they
//   were, on the argument that the URL's ?d= names the day so a stale
//   entry could never answer for the wrong one. That missed two cases: a
//   dated URL cached before its day's bulletin existed holds ``{}``, and
//   the season URL (?country= alone) names no day at all. A device holding
//   both drew today with no danger colours until a hard refresh (Hugo,
//   20 Dec 2026). A cache-first read also shows the previous issue of
//   today's ratings, which is the staleness this file calls dangerous.
//
//   /api/bulletin-groupings.geojson (SNOW-526) — safe only for the subset
//   of ``?d=`` values the server has declared settled (no future ingest
//   run can still change that day's geometry). Unlike the two classes
//   above, the URL alone doesn't establish that — today's date and the
//   settled past share the same path/param shape. IMMUTABLE_ONLY_PATHS
//   below gates this entry so only a response the server marked
//   ``immutable`` is actually written to the cache; see
//   ``_staleWhileRevalidate`` and ``shouldPersist`` in
//   basemap_cache_core.js.
//
// Note on Vary: the ratings view emits ``Vary: Accept-Encoding`` and
// the Cache API honours Vary on match. In practice every request from
// a given browser session carries the same Accept-Encoding header (the
// UA sets it, not page JS), so cached entries hit reliably. A UA that
// somehow rotated Accept-Encoding mid-session would just cache-miss
// and re-fetch — not a correctness risk.
//
//   /api/resorts-by-region/ (SNOW-879) — the region_id -> resort names
//   lookup the region panel lists. Curated reference data from the resort
//   sheet, changed only by an import, and identical for every visitor and
//   every date; it already declares itself publicly cacheable. Cached here
//   so the panel's resort section survives an offline boot, which it did
//   not: the response carries no date and no account, so nothing about it
//   can go stale WITHIN a session.
//
// Any new entry must be similarly safe to cache across a session.
const STATIC_PATHS = new Set([
  '/api/ratings/',
  '/api/rating-subdivisions/',
  '/api/regions.geojson',
  '/api/major-regions.geojson',
  '/api/sub-regions.geojson',
  '/api/resorts.geojson',
  '/api/resorts-by-region/',
  '/api/bulletin-groupings.geojson',
]);

// SNOW-965: the two JSON classes, for ``_classifySync``'s inline fallback.
// basemap_cache_core.js holds the same two literals and the reasoning;
// changing one copy means changing the other (tests/js/test_sw.js runs
// both paths over the same urls). SNOW-1379 added the problem-terrain
// feed to the public class; SNOW-1417 SAC's ski tours.
const PRIVATE_JSON_PATH = /^\/trips\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/route\.geojson$/i;
const PUBLIC_JSON_PATH =
  /^(?:\/api\/(?:weather\/(?!\d+\/)[A-Za-z0-9_-]+\/detail|problem-terrain)\/|\/api\/ski-tours\.geojson|\/routes\/ski-tours\/[0-9a-f-]{36}\/(?:feature|terrain)\.json)$/;
// The weather sheet alone, out of that class: the one JSON body that carries
// rendered HTML, and so draws icons (``_drawnHtml``).
const WEATHER_DETAIL_PATH = /^\/api\/weather\/(?!\d+\/)[A-Za-z0-9_-]+\/detail\/$/;
// SNOW-1312: the map's region sheet — the third copy-pair, held to the
// core's by the same tests. SNOW-1318: and a resort's place sheet.
const PUBLIC_PARTIAL_PATH = /^\/partials\/(?:region-sheet\/[a-z]{2}-(?=[a-z0-9-]*\d)[a-z0-9]+(?:-[a-z0-9]+)*|place-sheet\/resort\/[a-z0-9_-]+)\/$/i;
// SNOW-1313: a saved pin's place sheet — the fourth copy-pair, held to the
// core's by the same tests. The resort place sheet is public (above).
const PRIVATE_PARTIAL_PATH = /^\/partials\/place-sheet\/favourite\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/$/i;

// SNOW-1312: the header a region-sheet miss carries, so the sheet can say
// "this day isn't downloaded" rather than "unavailable". Read by
// map_region_sheet.js; the other copy of this literal.
const OFFLINE_MISS_HEADER = 'X-SW-Offline-Miss';

// SNOW-965: what `_warmCache` hands `_classifySync` to ask a url's class.
// A plain same-origin GET — not a navigation, whatever the url is.
const WARM_CLASSIFY_REQUEST = Object.freeze({ method: 'GET', mode: 'cors', destination: '' });

// SNOW-1628: sent on every sheet a download warms, so the server can tell a
// warm from a reader opening the sheet. A warmed listed resort must not get
// weather of its own (``apps.map.place_sheet.WARM_REQUEST_HEADER``).
const WARM_REQUEST_HEADER = 'X-Snowdesk-Warm';
// SNOW-1416: what `_heldForOffline` classifies a page url as, the way the
// reader will open it.
const HELD_NAVIGATE_REQUEST = Object.freeze({
  method: 'GET',
  mode: 'navigate',
  destination: 'document',
});

// SNOW-526: STATIC_PATHS entries that must only be persisted to the shell
// cache when the response declares itself ``immutable`` via Cache-Control
// — see the STATIC_PATHS comment above and shouldPersist() in
// basemap_cache_core.js.
const IMMUTABLE_ONLY_PATHS = new Set(['/api/bulletin-groupings.geojson']);

// SNOW-902: STATIC_PATHS entries whose EMPTY answer must never be written to
// the shell cache.
//
// An empty FeatureCollection from these three does not mean "this country has
// no regions"; it means this deployment has no geometry for it yet — a fixture
// not loaded, an import not run. The server already refuses to give such an
// answer a long life (``_geojson_response`` sends no
// ``stale-while-revalidate``, and ``_cached_region_payload`` will not memo it
// for a day), but neither of those reaches HERE: this strategy serves the
// cached entry first and stores every ok response whatever its headers say, so
// an empty one, once written, was replayed on every load and the map went on
// drawing nothing. Refusing to write it is what makes the server-side rule
// mean anything on a device that has already been here.
//
// One load's lag survives deliberately: an entry written BEFORE this rule
// existed is still served once, and is overwritten by the populated answer the
// same request revalidates with. Refusing to SERVE a stale-empty entry would
// mean parsing the cached body on every boot-path request to find out whether
// it is one, which is a real cost on every load to fix one.
const EMPTY_SENSITIVE_PATHS = new Set([
  '/api/regions.geojson',
  '/api/major-regions.geojson',
  '/api/sub-regions.geojson',
]);

// SNOW-1704: the STATIC_PATHS feeds that carry danger ratings. Read
// network-first (``_ratingsNetworkFirst``): online they always show what
// the server holds now, offline what a download or a visit stored.
const RATINGS_PATHS = new Set(['/api/ratings/', '/api/rating-subdivisions/']);

/**
 * Whether a ratings answer holds nothing for the day it was asked for
 * (SNOW-1704), and so must not be stored.
 *
 * Only a dated ``/api/ratings/`` answer can say so: one valid ``d`` whose
 * body has no non-empty object under that day. That is what the server
 * sends for a day whose bulletin is not out yet, and stored it would later
 * stand in for the real one. ``/api/rating-subdivisions/`` is exempt: a day
 * with no SLF sub-levels is a true empty. The season feed is exempt too,
 * as it names no day. Reads a clone; an unreadable body answers false.
 *
 * @param {URL} url The request URL.
 * @param {Response} response An unread response (or clone) to inspect.
 * @returns {Promise<boolean>}
 */
async function _ratingsAnswerLacksItsDay(url, response) {
  if (url.pathname !== '/api/ratings/') return false;
  const days = url.searchParams.getAll('d');
  if (days.length !== 1 || !/^\d{4}-\d{2}-\d{2}$/.test(days[0])) return false;
  try {
    const body = JSON.parse(await response.text());
    const day = body && body[days[0]];
    return !day || typeof day !== 'object' || Object.keys(day).length === 0;
  } catch (_e) {
    return false;
  }
}

/**
 * Whether this response is an empty FeatureCollection from a path where that
 * means "not loaded yet" (see EMPTY_SENSITIVE_PATHS).
 *
 * Reads a clone, so the caller's own copy is untouched. An unreadable or
 * unparseable body answers false — the ordinary path, and the behaviour
 * everything had before this check existed.
 *
 * @param {URL} url The request URL.
 * @param {Response} response An unread response (or clone) to inspect.
 * @returns {Promise<boolean>}
 */
async function _isUnpopulatedCollection(url, response) {
  if (!EMPTY_SENSITIVE_PATHS.has(url.pathname)) return false;
  try {
    // ``text()`` then parse rather than ``json()``: the two are equivalent
    // here, and this is the method every Response-alike in the tests already
    // implements.
    const body = JSON.parse(await response.text());
    return Array.isArray(body.features) && body.features.length === 0;
  } catch (_e) {
    return false;
  }
}

// ---------------------------------------------------------------------------
// Telemetry bridge (SNOW-384)
// ---------------------------------------------------------------------------
//
// A service worker has no ``window`` — ``window.pwaTelemetry`` (SNOW-385,
// static/js/telemetry.js) is unreachable from here. Instead we post a
// ``{type: 'pwa-telemetry', event, properties}`` message to the client(s)
// this worker controls; ``sw_register.js`` carries a matching
// ``navigator.serviceWorker.addEventListener('message', ...)`` listener
// that forwards it to ``window.pwaTelemetry.emit(event, properties)``. The
// envelope-level context fields (platform, install_state, sw_state,
// client_version, …) are attached by ``telemetry.js`` on the page side from
// ``window.pwaDb.context()`` — this helper only needs to supply the event
// name and any event-specific properties.
//
// Best-effort throughout: telemetry must never affect SW lifecycle
// behaviour, so every step here is wrapped and swallows its own errors.
//
// @param {string} eventName
// @param {object} [properties]
// @param {string} [clientId] Target a single client (e.g. the ``fetch``
//   event's originating client) rather than broadcasting to every open tab.
function _postTelemetry(eventName, properties, clientId) {
  const message = { type: 'pwa-telemetry', event: eventName, properties: properties || {} };
  const send = (client) => {
    try {
      client.postMessage(message);
    } catch (_err) {
      // Ignore — a torn-down client is not worth retrying for telemetry.
    }
  };
  try {
    if (clientId) {
      self.clients
        .get(clientId)
        .then((client) => {
          if (client) send(client);
        })
        .catch(() => {});
      return;
    }
    self.clients
      .matchAll({ includeUncontrolled: true, type: 'window' })
      .then((all) => all.forEach(send))
      .catch(() => {});
  } catch (_err) {
    // Non-fatal — telemetry must never break the SW lifecycle.
  }
}

// ---------------------------------------------------------------------------
// Lifecycle — install
// ---------------------------------------------------------------------------

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      // Pre-cache the offline fallback so the network-first strategy
      // can return it from cache when both network and per-page cache
      // miss (e.g. user opens a never-visited page while offline).
      const cache = await caches.open(CACHE_VERSION);
      await cache.addAll(PRECACHE_URLS);
      // SNOW-907: the audit scripts, one at a time and tolerantly — see
      // AUDIT_SCRIPTS for why they are not in the atomic list above. An
      // install must not fail over a diagnostic.
      await Promise.allSettled(AUDIT_SCRIPTS.map((url) => cache.add(url)));
      // SNOW-384: the browser fires 'install' once per successful
      // install cycle (a failed install can retry). Emitting after
      // cache.addAll() resolves means we only record successful
      // installs, so no extra idempotency guard is needed.
      _postTelemetry('pwa.sw.installed', { cache_version: CACHE_VERSION });
    })(),
  );
  // Deliberately NOT calling self.skipWaiting() here. The new worker
  // stays "waiting" until the page posts SKIP_WAITING, which
  // sw_register.js does the next time the page is hidden (SNOW-1025) —
  // never in front of the user, and never mid-download. See the update
  // contract at the top of this file.
});

// ---------------------------------------------------------------------------
// Lifecycle — activate
// ---------------------------------------------------------------------------

self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      try {
        // 1 Dec 2026: nothing slow runs in here. Every fetch a page makes
        // while this worker is ``activating`` is held until this promise
        // settles, a launch's navigation included, so the carry and the
        // re-warm that used to be awaited here (up to 30 s each) kept the
        // iOS launch screen up for as long as they took. They run after
        // the activation now, in ``_settleShell``, and every read path
        // finds what the carry has not reached yet in the old shell cache
        // that still holds it (``_openShellCache``). An old shell cache is
        // never reaped here: ``_settleShell`` reaps it once the carry is
        // complete. See
        // docs/decisions/an-update-carries-your-downloaded-content-across.md.
        //
        // Reap caches from earlier SW versions so disk doesn't grow.
        // Use ``startsWith('snowdesk-shell-')`` rather than a strict
        // equality check so legacy ``map-shell-*`` caches from the
        // SNOW-9 precache controller also get cleared on first install
        // of the SNOW-79 SW (see the catch-all sweep below). SNOW-484:
        // also reaps stale ``snowdesk-basemap-*`` versions the same way,
        // but the second filter below excludes current caches
        // (CACHE_VERSION, BASEMAP_CACHE, and — SNOW-586 — every LIVE
        // per-area pinned bucket) from deletion — the shell and basemap
        // caches are versioned independently, so a shell-only
        // CACHE_VERSION bump must never wipe either, and a live pinned
        // bucket must never be swept just because it isn't a name this
        // worker recognises up front (there is no fixed list of area ids
        // to check against).
        //
        // SNOW-586: this is also what implements the "no migration"
        // decision — LEGACY_BASEMAP_PINNED_CACHE (the old single shared
        // pinned cache, SNOW-521/522) matches the ``snowdesk-basemap-``
        // prefix but is deliberately NOT treated as a live pinned bucket,
        // so it is swept and dropped outright on upgrade rather than
        // migrated into per-area buckets.
        const cacheNames = await caches.keys();
        const deletions = cacheNames
          .filter(
            (name) =>
              name.startsWith('snowdesk-shell-') ||
              name.startsWith('map-shell-') ||
              name.startsWith('snowdesk-basemap-'),
          )
          .filter((name) => {
            if (name === CACHE_VERSION || name === BASEMAP_CACHE) return false;
            // SNOW-1311: complete-or-keep. An old shell cache is the only
            // copy of whatever the carry has not reached, so it is left to
            // ``_settleShell``, which reaps it once the carry completes;
            // legacy ``map-shell-*`` caches, old basemap versions and the
            // legacy pinned cache are reaped here as before.
            if (name.startsWith('snowdesk-shell-')) return false;
            if (name.startsWith(BASEMAP_PINNED_CACHE_PREFIX) && name !== LEGACY_BASEMAP_PINNED_CACHE) {
              return false; // a live per-area pinned bucket — keep it.
            }
            return true;
          })
          .map((name) => caches.delete(name));
        await Promise.all(deletions);
        // Take control of every open client the moment we activate. This is
        // safe because we never auto-skipWaiting on install: activation only
        // happens when a page posts SKIP_WAITING (while hidden, or from the
        // stuck-worker banner) or after every tab has closed, so claiming
        // can't drive the dev reload-loop the old design avoided. Claiming
        // fires ``controllerchange`` in the page; sw_register.js reloads on
        // it only when the user pressed Reload. A silent activation leaves
        // the open page as it is, and its next navigation lands on the new
        // shell.
        await self.clients.claim();
        // Now this worker answers the page: say so if it declined a latch
        // the page may still be showing. NOT awaited: it waits on an
        // IndexedDB read, and a wedged one must never hold up activation.
        _announceDeclinedLatch().catch(() => {});
        // SNOW-384: the browser fires 'activate' exactly once per SW
        // instance — no extra gating needed for idempotency here.
        _postTelemetry('pwa.sw.activated', { cache_version: CACHE_VERSION });
        // SNOW-1311 and SNOW-912: carry the user's content across, reap the
        // old shell caches once that is complete, and put the map page back
        // — started here and NOT awaited, for the reason at the top of this
        // handler. ``_settleShell`` keeps the worker alive through the
        // fetches and messages that arrive meanwhile, and resumes on the
        // next start of a worker that was recycled part way.
        _settleShell({ rewarm: true });
      } catch (err) {
        // SNOW-384: pwa.sw.activation_failed is a critical event
        // (telemetry.js CRITICAL_EVENTS) — fires sendBeacon immediately
        // once forwarded by sw_register.js.
        _postTelemetry('pwa.sw.activation_failed', {
          cache_version: CACHE_VERSION,
          message: String((err && err.message) || err || 'unknown'),
        });
        throw err;
      }
    })(),
  );
});

// ---------------------------------------------------------------------------
// Fetch — strategy router
// ---------------------------------------------------------------------------

/**
 * SNOW-812: record one diagnostic line, if the debug trace is switched on.
 *
 * The service worker is the half of the map that nobody can see. It has
 * no console reachable from a phone, and its decisions — which origins are
 * allowlisted, which pinned buckets exist, whether a tile hit any of them
 * — are exactly the ones that decide whether a downloaded region draws.
 * Every one of those sites swallows its own errors by design, so without
 * this the failure and the success look identical from the outside.
 *
 * Lines are buffered and broadcast to every client by ``_flushDebugLog``;
 * ``static/js/debug_log.js`` folds them into the same ring buffer the page
 * writes to, so the panel shows one ordered trace rather than two.
 *
 * Never throws, and returns on its first statement when the trace is off.
 *
 * @param {string} evt Dotted event name, e.g. 'pinned.search'.
 * @param {object} [detail] Small, JSON-serialisable facts — identifiers,
 *   cache names, hit/miss. Never a response body.
 */
function _debugLog(evt, detail) {
  _debugLogAs('sw', evt, detail);
}

/**
 * SNOW-846: the same line, under a caller-chosen source.
 *
 * The panel's only filter axis is the ``src`` column, so a channel that
 * needs to be read on its own — or kept out of the way while reading
 * another — has to BE a source. The request ledger is exactly that: same
 * producer as every other ``sw`` line, but one line per request rather
 * than one per interesting decision, which is a different order of volume
 * against a 500-row ring.
 *
 * @param {string} src Producer channel: 'sw' for the decision trace,
 *   'req' for the per-request ledger (``_debugServe``).
 * @param {string} evt Dotted event name.
 * @param {object} [detail]
 */
function _debugLogAs(src, evt, detail) {
  if (!_debugLogEnabled) return;
  try {
    _debugLogPending.push({ at: Date.now(), src: src, evt, detail: detail || null });
    // Drop the OLDEST on overflow. A worker running without a client is
    // usually mid-burst, and the newest lines are the ones describing
    // whatever it is doing now.
    if (_debugLogPending.length > DEBUG_LOG_MAX_PENDING) {
      _debugLogPending.splice(0, _debugLogPending.length - DEBUG_LOG_MAX_PENDING);
    }
    if (_debugLogTimer === null) {
      _debugLogTimer = setTimeout(_flushDebugLog, DEBUG_LOG_FLUSH_MS);
    }
  } catch (_err) {
    // Recording must never affect the behaviour being recorded.
  }
}

/**
 * SNOW-846: record one SERVED request — what was asked for, which strategy
 * ran, and **which partition answered**.
 *
 * The SNOW-812 trace records decisions: which origins are allowlisted,
 * which buckets exist, whether a tile hit one. It was built for one
 * question ("the region says downloaded, why is the map blank") and it
 * answers that well. It could not answer the more general one — *content
 * did not appear; where was it trying to get it from?* — because:
 *
 *   - ``classify`` fires for cross-origin GETs only, so a page, an
 *     ``/api/`` feed or a shell asset left no line at all;
 *   - a passive ``BASEMAP_CACHE`` hit on the classified path was silent,
 *     so a cache-served tile and a network-served one looked the same;
 *   - no network attempt, status or budget expiry was recorded anywhere;
 *   - both synthesized 504s returned a response nothing mentioned.
 *
 * So every branch that returns a Response says what it did. Deliberately
 * NOT a wrapper around ``_guardedRespond``: that is the one choke point
 * every ``respondWith`` funnels through, but it sees only the final
 * Response and not which branch produced it — and provenance is the entire
 * point of this line.
 *
 * @param {Request} request
 * @param {string} strategy Which router branch ran: 'static' | 'navigate' |
 *   'private-json' | 'public-json' (SNOW-965's two network-first JSON
 *   classes) | 'public-partial' (SNOW-1312's region sheet) | 'basemap' | 'probe' (the SNOW-722 read-only cache probe for an
 *   unclassified cross-origin GET) | 'network' (not intercepted at all) |
 *   'guard' (``_guardedRespond``'s re-fetch, after a strategy resolved to
 *   something that was not a Response).
 * @param {string} source Which partition answered:
 *   - 'shell'       — the versioned shell cache (``CACHE_VERSION``)
 *   - 'passive'     — ``BASEMAP_CACHE``, filled by ordinary browsing
 *   - 'pinned'      — a deliberate download's bucket; the adjacent
 *                     ``pinned.search`` line names which one
 *   - 'network'     — a real round trip; ``status`` is its own
 *   - 'offline-html' — the pre-cached offline fallback page
 *   - 'timeout-504' — a synthesized gateway timeout: every partition
 *                     missed and there was no route, or the budget expired
 *   - 'passthrough' — the worker issued no ``respondWith``; the browser
 *                     fetched it natively and the outcome is not ours to
 *                     report (see the ``network`` branch of the fetch
 *                     listener for why that must stay true)
 *   - 'cache'       — the read-only probe answered from one of the basemap
 *                     caches; the adjacent ``probe.passive`` /
 *                     ``pinned.search`` line says which
 *   - 'network-error' — the fetch rejected and nothing was cached to fall
 *                     back to; the rejection still reaches the page
 *   - 'dev-bypass'  — ``DEV_SHELL_BYPASS`` with the opt-in off
 * @param {Response|null} [response] The response being returned, for its
 *   status. Null where there is none to read.
 * @param {number} [startedAt] ``Date.now()`` at the top of the strategy.
 * @returns {void}
 */
function _debugServe(request, strategy, source, response, startedAt) {
  // Guarded here as well as inside _debugLogAs: this runs on every served
  // request, and _debugUrlOf parses a URL to build its detail.
  if (!_debugLogEnabled) return;
  _debugLogAs('req', 'serve', {
    url: _debugUrlOf(request),
    strategy: strategy,
    source: source,
    status: response && typeof response.status === 'number' ? response.status : null,
    ms: typeof startedAt === 'number' ? Date.now() - startedAt : null,
  });
}

/**
 * SNOW-812: the short, readable form of a request's URL for a trace line
 * — origin plus path, query string dropped.
 *
 * Tile URLs carry cache-busting and style parameters that make a raw URL
 * unreadable at the width a phone panel has, and the part that matters
 * for a cache lookup is the path. Query strings ARE part of the cache
 * key, so a mismatch that lives purely in the query would not show here;
 * that is a deliberate trade for a trace that can be read on the device
 * it was recorded on.
 *
 * @param {Request} request
 * @returns {string}
 */
function _debugUrlOf(request) {
  try {
    const u = new URL(request.url);
    return u.origin + u.pathname;
  } catch (_err) {
    return String((request && request.url) || 'unknown');
  }
}

/**
 * Broadcast the buffered debug lines to every client and clear the
 * buffer.
 *
 * Cleared even when there is no client to receive them. Holding lines
 * back for a client that may never appear is how the buffer becomes a
 * leak in a worker woken for a background sync, and a trace nobody was
 * watching for is not worth that.
 */
function _flushDebugLog() {
  _debugLogTimer = null;
  if (_debugLogPending.length === 0) return;
  const entries = _debugLogPending;
  _debugLogPending = [];
  try {
    if (!self.clients || typeof self.clients.matchAll !== 'function') return;
    self.clients
      .matchAll({ includeUncontrolled: true, type: 'window' })
      .then((clients) => {
        for (const client of clients) {
          try {
            client.postMessage({ type: 'debug-log', entries });
          } catch (_err) {
            // A torn-down client is not worth retrying for.
          }
        }
      })
      .catch(() => {});
  } catch (_err) {
    // Ignore.
  }
}

/**
 * SNOW-812: lazily rehydrate ``_debugLogEnabled`` from the durable
 * ``meta:app`` IndexedDB row (key ``debug.enabled``) that
 * ``static/js/debug_log.js``'s ``persistEnabled()`` writes alongside its
 * ``debug-log-enabled`` postMessage.
 *
 * Mirrors ``_hydrateDevShellCacheOptIn()`` exactly, including tolerating a
 * missing ``meta:app`` store (a worker-created DB only has
 * ``queue:mutations`` — see ``_openMutationsDb()``'s docstring): a read
 * failure leaves the default (off), which is the safe direction.
 *
 * Called from the fetch router's basemap paths only, and only after
 * ``_hydrateBasemapOrigins()`` has already established there is a DB open
 * to read — so it adds no round trip to a request that was not going to
 * touch IndexedDB anyway.
 *
 * @returns {Promise<void>}
 */
function _hydrateDebugLogEnabled() {
  if (_debugLogHydration) return _debugLogHydration;
  _debugLogHydration = (async () => {
    let db;
    try {
      db = await _openMutationsDb();
      const meta = await _idbGetAll(db, 'meta:app');
      const row = meta.find((r) => r.key === 'debug.enabled');
      if (row) _debugLogEnabled = !!row.value;
    } catch (_err) {
      // meta:app missing, or a transient open/read failure — leave the
      // trace off. Recovery comes from the next live page's
      // debug-log-enabled message, which resets _debugLogHydration.
    } finally {
      if (db) {
        try {
          db.close();
        } catch (_e) {
          // Non-fatal.
        }
      }
    }
  })();
  return _debugLogHydration;
}

/**
 * SNOW-487: lazily rehydrate ``_basemapOrigins`` from the durable
 * ``meta:app`` IndexedDB row (key ``basemap.origins``) that
 * ``static/js/map.js``'s ``registerBasemapOrigins()`` writes alongside
 * its ``register-basemap-origins`` postMessage. The in-memory Set is
 * lost whenever the browser terminates an idle worker — a later
 * ``fetch`` event runs in a fresh global with an empty Set even though
 * the durable ``BASEMAP_CACHE`` still holds previously-cached
 * tiles/sprites/glyphs; without this, ``_classify()`` would route those
 * cross-origin requests to network-only and offline basemap rendering
 * would silently break after any idle period.
 *
 * Only replaces ``_basemapOrigins`` while it is still empty — an
 * explicit ``register-basemap-origins`` message (a live page, freshly
 * parsed ``BASEMAP_OPTIONS``) is always authoritative and must never be
 * shadowed by a stale IndexedDB read. Memoises the read in
 * ``_basemapHydration`` so a burst of cross-origin requests on a
 * freshly (re)started worker triggers one DB read, not one per
 * request. Tolerates a missing ``meta:app`` store — a worker-created
 * DB only has ``queue:mutations`` (see ``_openMutationsDb()``'s
 * docstring) — by leaving the Set empty rather than throwing.
 *
 * SNOW-722: a FAILED read is no longer memoised for the worker's whole
 * lifetime. It drops the memo so the next request retries, up to
 * ``BASEMAP_HYDRATION_MAX_ATTEMPTS`` — see that constant for why the retry
 * is bounded rather than unconditional. A SUCCESSFUL read is still
 * memoised exactly as before, failures or not.
 *
 * @returns {Promise<void>}
 */
function _hydrateBasemapOrigins() {
  if (_basemapHydration) return _basemapHydration;
  let failed = false;
  const attempt = (async () => {
    if (_basemapOrigins.size > 0) return;
    let db;
    try {
      db = await _openMutationsDb();
      const meta = await _idbGetAll(db, 'meta:app');
      const row = meta.find((r) => r.key === 'basemap.origins');
      if (row && Array.isArray(row.value) && _basemapOrigins.size === 0) {
        _basemapOrigins = new Set(row.value);
      }
      // SNOW-812: says which of the three outcomes happened — the row was
      // there and restored the allowlist, the row was there but something
      // had already populated it, or there was no row at all. Reading
      // 'no-row' here is the difference between "the worker forgot" and
      // "the page never registered them in the first place".
      _debugLog('origins.hydrate', {
        found: !!row,
        restored: row && Array.isArray(row.value) ? row.value.length : 0,
        size: _basemapOrigins.size,
      });
    } catch (_err) {
      // meta:app missing (fresh worker-created DB), or a transient DB
      // open/read failure (blocked by a concurrent version upgrade, lock
      // contention) — leave _basemapOrigins empty; the cross-origin
      // request falls through to the read-only cache probe and then to the
      // network, as before SNOW-487.
      //
      // SNOW-722: flagged for the memo-drop below, so the next request
      // re-reads rather than reusing this empty result.
      failed = true;
      _debugLog('origins.hydrate', { found: false, error: true, size: _basemapOrigins.size });
    } finally {
      if (db) {
        try {
          db.close();
        } catch (_e) {
          // Non-fatal.
        }
      }
    }
  })();
  _basemapHydration = attempt;
  // SNOW-722: drop the memo on failure so the next request retries, but
  // only while under the attempt cap — the permanent missing-store case
  // lands in that catch too and must not buy a DB open per request forever.
  // Registered before the caller's own await, so a retrying caller sees the
  // cleared memo.
  //
  // The identity guard comes FIRST, before the counter bump: a
  // register-basemap-origins message that landed while this read was in
  // flight has already replaced the memo AND reset the retry budget, so a
  // superseded attempt must neither clear the fresh memo nor spend the
  // fresh budget. Its failure is news about a worker state that no longer
  // applies.
  attempt.then(() => {
    if (!failed) return;
    if (_basemapHydration !== attempt) return;
    _basemapHydrationFailures += 1;
    if (_basemapHydrationFailures >= BASEMAP_HYDRATION_MAX_ATTEMPTS) return;
    _basemapHydration = null;
  });
  return attempt;
}

/**
 * SNOW-585: lazily rehydrate ``_devShellCacheOptIn`` from the durable
 * ``meta:app`` IndexedDB row (key ``sw.devShellCache``) that
 * ``static/js/pwa_dev_shell_toggle.js`` writes alongside its
 * ``dev-shell-cache`` postMessage. Mirrors ``_hydrateBasemapOrigins()``
 * exactly, including tolerating a missing ``meta:app`` store (a
 * worker-created DB only has ``queue:mutations`` — see
 * ``_openMutationsDb()``'s docstring): a read failure just leaves the
 * default (opted-out), which is the safe direction for a bypass whose
 * whole point is "off means off" unless a developer deliberately asks for
 * the cache back. Memoised in ``_devShellCacheHydration`` so a burst of
 * ``static``-classified requests on a freshly (re)started worker triggers
 * one DB read, not one per request. Only called when ``DEV_SHELL_BYPASS``
 * is true — this never runs in production.
 *
 * @returns {Promise<void>}
 */
function _hydrateDevShellCacheOptIn() {
  if (_devShellCacheHydration) return _devShellCacheHydration;
  _devShellCacheHydration = (async () => {
    let db;
    try {
      db = await _openMutationsDb();
      const meta = await _idbGetAll(db, 'meta:app');
      const row = meta.find((r) => r.key === 'sw.devShellCache');
      if (row) _devShellCacheOptIn = !!row.value;
    } catch (_err) {
      // meta:app missing (fresh worker-created DB), or a transient DB
      // open/read failure — leave _devShellCacheOptIn at its default
      // (opted-out). Recovery comes from the next live page's
      // dev-shell-cache message, which resets _devShellCacheHydration.
    } finally {
      if (db) {
        try {
          db.close();
        } catch (_e) {
          // Non-fatal.
        }
      }
    }
  })();
  return _devShellCacheHydration;
}

/**
 * Synchronous portion of strategy classification: the ``method !== GET``
 * short-circuit, and every same-origin case. Returns ``null`` for a
 * cross-origin GET request because deciding that case may require the
 * async ``_basemapOrigins`` rehydration (SNOW-487) — see ``_classify()``.
 *
 * SNOW-965: two JSON classes join it — ``'private-json'`` (a trip's
 * uuid-addressed route) and ``'public-json'`` (a weather sheet). Both are
 * network-first with a cache fallback; see ``_privateJsonNetworkFirst``
 * and ``_publicJsonNetworkFirst``.
 *
 * @param {Request} request
 * @param {URL} url
 * SNOW-1312: and ``'public-partial'`` — the map's region sheet, read by
 * ``_publicPartialNetworkFirst``. SNOW-1313: and ``'private-partial'`` — a
 * saved pin's place sheet, read by ``_privatePartialNetworkFirst``.
 *
 * @returns {'static' | 'navigate' | 'private-json' | 'public-json' | 'public-partial' | 'private-partial' | 'network' | null}
 */
function _classifySync(request, url) {
  // SNOW-496: thin delegator — see basemap_cache_core.js's module header.
  // Inline fallback mirrors the ``self.pwaMutationQueueCore ||`` idiom
  // already used for the sync-event handler below, so a transient
  // importScripts 404 can't break the fetch path.
  if (self.pwaBasemapCacheCore) {
    return self.pwaBasemapCacheCore.classifySync(
      request,
      url,
      self.location.origin,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
  }
  if (request.method !== 'GET') return 'network';
  if (url.origin !== self.location.origin) return null;

  if (request.mode === 'navigate' || request.destination === 'document') {
    return 'navigate';
  }

  // SNOW-965: the same two patterns basemap_cache_core.js holds, ahead of
  // the extension checks as there.
  if (PRIVATE_JSON_PATH.test(url.pathname)) return 'private-json';
  if (PUBLIC_JSON_PATH.test(url.pathname)) return 'public-json';
  if (PUBLIC_PARTIAL_PATH.test(url.pathname)) return 'public-partial';
  if (PRIVATE_PARTIAL_PATH.test(url.pathname)) return 'private-partial';

  if (STATIC_PATHS.has(url.pathname)) return 'static';

  const dot = url.pathname.lastIndexOf('.');
  if (dot !== -1) {
    const ext = url.pathname.slice(dot).toLowerCase();
    if (STATIC_SHELL_EXTENSIONS.has(ext)) return 'static';
  }

  return 'network';
}

/**
 * Async portion of classification: the cross-origin GET case, split out
 * so the ``fetch`` listener can call it with the ``URL`` it has already
 * parsed rather than re-parsing and re-running ``_classifySync()``.
 * SNOW-484 opportunistic basemap caching — any other cross-origin request
 * (an unregistered CDN, etc.) stays network-only, unchanged from before
 * SNOW-484. ``_hydrateBasemapOrigins()`` (SNOW-487) may need to rehydrate
 * ``_basemapOrigins`` from IndexedDB before the allowlist check can run.
 *
 * @param {URL} url
 * @returns {Promise<'basemap' | 'network'>}
 */
async function _classifyCrossOriginGet(url) {
  await _hydrateBasemapOrigins();
  // SNOW-812: piggy-backs on the hydration above rather than adding its
  // own DB round trip — by here a read has already happened (or failed),
  // so establishing whether the trace is on is nearly free. Awaited
  // before the _debugLog call below so a worker restarted mid-session
  // records this request rather than the one after it.
  await _hydrateDebugLogEnabled();
  // SNOW-496: thin delegator — see basemap_cache_core.js's module header.
  const isBasemap = self.pwaBasemapCacheCore
    ? self.pwaBasemapCacheCore.isBasemapOrigin(url, _basemapOrigins)
    : _basemapOrigins.has(url.origin);
  // The single most useful line in the trace. 'unclassified' with a
  // non-empty allowlist means the origin genuinely is not a basemap;
  // 'unclassified' with origins=0 means the allowlist was lost to an idle
  // worker restart and hydration did not get it back — which is the
  // SNOW-722 blank-basemap-over-a-full-cache bug, and is otherwise
  // completely invisible from the outside.
  _debugLog('classify', {
    url: url.origin + url.pathname,
    result: isBasemap ? 'basemap' : 'unclassified',
    origins: _basemapOrigins.size,
  });
  if (isBasemap) return 'basemap';
  return 'network';
}

/**
 * Decide which strategy applies to a given request.
 *
 * Returns one of: ``'static'`` | ``'navigate'`` | ``'basemap'`` | ``'network'``.
 *
 * Delegates the cheap, synchronous cases to ``_classifySync()``; only
 * awaits anything for a cross-origin GET, via ``_classifyCrossOriginGet()``.
 * Retained as the single full-classification entry point (referenced by the
 * e2e tests' narrative); the ``fetch`` listener below skips it and calls the
 * two halves directly to avoid re-parsing the ``URL``.
 *
 * @param {Request} request
 * @returns {Promise<'static' | 'navigate' | 'basemap' | 'network'>}
 */
async function _classify(request) {
  const url = new URL(request.url);
  const sync = _classifySync(request, url);
  if (sync !== null) return sync;
  return _classifyCrossOriginGet(url);
}

/**
 * SNOW-482: reconstruct a cached ``Response`` with ``X-SW-Cache: hit``
 * added, so the page can tell a Cache-Storage replay apart from a real
 * server round-trip (``static/js/pwa_offline.js`` only advances the
 * persisted sync clock / appends a sync-log row when this header is
 * absent). Cached ``Response`` objects have immutable headers, so the
 * only way to add one is to build a new ``Response`` around the same
 * body/status/headers.
 *
 * @param {Response} response
 * @returns {Response}
 */
function _stampCacheHit(response) {
  const headers = new Headers(response.headers);
  headers.set('X-SW-Cache', 'hit');
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

/**
 * Stale-while-revalidate: serve the cached response immediately if
 * present, kick off a background re-fetch to refresh the cache for
 * the next call. Falls through to network-only on cache miss.
 *
 * SNOW-585: when ``DEV_SHELL_BYPASS`` is on and the page hasn't opted
 * back in (see ``_hydrateDevShellCacheOptIn()``), this bypasses the
 * cache entirely — no read, no write — and goes straight to
 * ``fetch(request)``. That decision has to run before any cache
 * interaction, which is why it sits first, ahead of ``caches.open()``.
 */
async function _staleWhileRevalidate(request) {
  // SNOW-846: one `req serve` line per return point below — see _debugServe.
  const startedAt = Date.now();
  if (DEV_SHELL_BYPASS) {
    await _hydrateDevShellCacheOptIn();
    if (!_devShellCacheOptIn) {
      const bypassed = await fetch(request);
      _debugServe(request, 'static', 'dev-bypass', bypassed, startedAt);
      return bypassed;
    }
  }
  const cache = await _openShellCache();
  const cached = await cache.match(request);
  const url = new URL(request.url);
  // SNOW-742: with no route to try, answer from what is on disk and stop.
  // Without this an offline reload still paid a stalled fetch per CSS file, JS
  // module and font — a request each, all of them doomed, all of them holding
  // a connection slot for the OS TCP timeout.
  if (!(await _shouldUseNetwork())) {
    const offline = cached ? _stampCacheHit(cached) : _synthesizedGatewayTimeout();
    _debugServe(request, 'static', cached ? 'shell' : 'timeout-504', offline, startedAt);
    return offline;
  }
  const fetchPromise = _boundedFetch(request, SHELL_FETCH_BUDGET_MS)
    .then((response) => {
      // Only cache successful, basic (same-origin) responses. ``opaque``
      // responses from cross-origin no-cors requests are unreadable, and
      // 4xx/5xx would poison the cache.
      if (response && response.ok && response.type === 'basic') {
        // SNOW-526/SNOW-496: thin delegator — see basemap_cache_core.js's
        // module header. Gates IMMUTABLE_ONLY_PATHS entries (currently just
        // /api/bulletin-groupings.geojson) on the response's own
        // Cache-Control: immutable declaration so an unsettled date is
        // never written to the shell cache. The inline fallback mirrors
        // shouldPersist()'s exact token-split/trim/includes match (not a
        // bare substring test) so the two implementations can't disagree.
        const persist = self.pwaBasemapCacheCore
          ? self.pwaBasemapCacheCore.shouldPersist(url, response, IMMUTABLE_ONLY_PATHS)
          : !IMMUTABLE_ONLY_PATHS.has(url.pathname) ||
            (response.headers.get('Cache-Control') || '')
              .toLowerCase()
              .split(',')
              .map((token) => token.trim())
              .includes('immutable');
        if (persist) {
          // SNOW-902: both clones are taken now, while the body is still
          // unread — the page consumes the original as soon as this handler
          // returns, and a clone after that throws.
          const toStore = response.clone();
          _isUnpopulatedCollection(url, toStore.clone()).then((unpopulated) => {
            if (!unpopulated) cache.put(request, toStore).catch(() => {});
          }).catch(() => {});
        }
      }
      return response;
    })
    .catch(() => null);
  if (cached) {
    const hit = _stampCacheHit(cached);
    _debugServe(request, 'static', 'shell', hit, startedAt);
    return hit;
  }
  const network = await fetchPromise;
  if (network) {
    _debugServe(request, 'static', 'network', network, startedAt);
    return network;
  }
  const timedOut = _synthesizedGatewayTimeout();
  _debugServe(request, 'static', 'timeout-504', timedOut, startedAt);
  return timedOut;
}

/**
 * SNOW-484: trim ``cache`` down to at most ``max`` entries, oldest first.
 * ``Cache.keys()`` returns entries in insertion order, so deleting the
 * earliest ``length - max`` keys is an LRU-by-insertion-order approximation
 * — no per-entry timestamp bookkeeping needed, which keeps the basemap
 * cache path cheap on every put.
 *
 * @param {Cache} cache
 * @param {number} max
 */
async function _trimCache(cache, max) {
  // SNOW-496: thin delegator — see basemap_cache_core.js's module header.
  if (self.pwaBasemapCacheCore) {
    return self.pwaBasemapCacheCore.trimCache(cache, max);
  }
  const keys = await cache.keys();
  const excess = keys.length - max;
  if (excess <= 0) return;
  await Promise.all(keys.slice(0, excess).map((key) => cache.delete(key)));
}

// SNOW-568: how many warm-cache fetches may be in flight at once. Six
// matches the per-host connection limit every major browser applies to
// HTTP/1.1, so the pool keeps the pipe full without queueing work the
// network stack would only stall on. The previous unbounded fan-out
// issued the whole list in one tick — up to 4096 fetches for a
// full-ceiling area download — and Chrome answered with
// ERR_INSUFFICIENT_RESOURCES on every one of them.
const WARM_CACHE_CONCURRENCY = 6;

// SNOW-1331: how many failed URLs a warm run names in the DEBUG TRACE.
// Enough to see a pattern (one host, one status); few enough that a run
// failing every tile writes a handful of lines, not four thousand.
//
// SNOW-1582: the trace only. The ``warm-cache-done`` reply carries every
// failure, because the run's own log (download_run_log.js) keeps them all
// — one row per download, not one per request, so its size is the page's
// to bound.
const WARM_FAILURE_SAMPLE = 5;

// Tile-grid rework: shortest gap between two 'warm-cache-progress' messages. The
// on-map grid wants to know about each tile as it lands, but a
// full-ceiling run settles thousands of them and one postMessage each
// would flood the page with structured clones for no visible gain. ~8
// reports a second is under a frame's worth of work and still faster than
// the eye resolves individual squares appearing.
const PROGRESS_FLUSH_MS = 120;

// SNOW-632: requestIds the page has asked to cancel. Module-level rather
// than closed over by one 'message' handler invocation, because the
// 'warm-cache' and its later 'warm-cache-cancel' arrive as two independent
// `message` events — the handler runs fresh each time, with no shared
// closure between them — so this Set is the only channel connecting a
// cancel request to the run it names. Cleared of an id the moment that
// run's own promise settles (see the 'warm-cache' handler below), so the
// common case never grows it past one entry.
//
// A cap on top of that prompt cleanup: a cancel can arrive for a
// requestId whose run has already settled (a duplicate click, a message
// racing the done reply) or that never existed (a typo, a stale page).
// Neither is ever cleaned up by the settle path above, so an append-only
// Set would grow one entry per stray message for the life of the worker.
// Oldest-first eviction bounds it instead — the same trade-off
// `_trimCache` makes for the basemap cache itself.
//
// That eviction order has an ordering dependency worth naming: it assumes
// a live run's id is always among the newest ``WARM_CACHE_CANCEL_SET_MAX``
// entries. In normal operation that holds — one slot, one cancel per slot
// — but if ``WARM_CACHE_CANCEL_SET_MAX`` stray entries (duplicate clicks,
// cancels for ids that never existed) arrived after a live run's id was
// inserted, the live id would be the oldest and get evicted, silently
// un-cancelling that run. Not reachable today; flagged so a future change
// to how/when cancels are recorded doesn't reintroduce it unnoticed.
const WARM_CACHE_CANCEL_SET_MAX = 32;
const _warmCacheCancelledIds = new Set();

/**
 * Record a cancellation request for ``requestId``, evicting the oldest
 * entry first if that would push the set past ``WARM_CACHE_CANCEL_SET_MAX``
 * — see the constants' own comment for why the set needs a cap at all.
 *
 * @param {*} requestId
 */
function _markWarmCacheCancelled(requestId) {
  if (requestId === undefined || requestId === null) return;
  _warmCacheCancelledIds.add(requestId);
  if (_warmCacheCancelledIds.size > WARM_CACHE_CANCEL_SET_MAX) {
    const oldest = _warmCacheCancelledIds.values().next().value;
    _warmCacheCancelledIds.delete(oldest);
  }
}

/**
 * Drop ``requestId`` from the cancelled set — called once a run's promise
 * settles (or, for the ``pinned`` guard path, once it is refused outright)
 * so a finished run's id doesn't sit in the set for the rest of the
 * worker's life.
 *
 * @param {*} requestId
 */
function _clearWarmCacheCancelled(requestId) {
  _warmCacheCancelledIds.delete(requestId);
}

// SNOW-748: requestIds of warm-cache runs currently in flight. The cancelled
// set above records what the PAGE asked to stop; this one records what there
// is to stop, which is the half the worker never had. ``_forceOffline`` needs
// it: the user switching on "Offline mode" mid-download is a cancel request
// for whatever is running, and the worker is the only side that knows what
// that is
// (the page posts a cancel for one control's own run, not for anyone else's).
//
// Entries are added as a run is dispatched and removed as its promise settles,
// so in normal operation the set holds at most one — but it is capped the same
// way as the cancelled set, for the same reason: an entry that somehow escapes
// the settle path must not accumulate for the life of the worker.
const _warmCacheActiveIds = new Set();

/**
 * Record that a warm-cache run is in flight under ``requestId``, evicting the
 * oldest entry first past ``WARM_CACHE_CANCEL_SET_MAX`` — the same discipline
 * (and the same cap) as ``_markWarmCacheCancelled``.
 *
 * @param {*} requestId
 */
function _markWarmCacheActive(requestId) {
  if (requestId === undefined || requestId === null) return;
  _warmCacheActiveIds.add(requestId);
  if (_warmCacheActiveIds.size > WARM_CACHE_CANCEL_SET_MAX) {
    const oldest = _warmCacheActiveIds.values().next().value;
    _warmCacheActiveIds.delete(oldest);
  }
}

/**
 * Drop ``requestId`` from the in-flight set — called once its run settles,
 * cancelled or not.
 *
 * @param {*} requestId
 */
function _clearWarmCacheActive(requestId) {
  _warmCacheActiveIds.delete(requestId);
}

/**
 * SNOW-748: cancel every warm-cache run currently in flight, through the
 * ordinary cancellation protocol rather than a second abort mechanism — each
 * run's pool polls ``shouldCancel`` against the cancelled set and stops
 * dispatching, and the summary it returns carries ``cancelled: true`` with
 * ``failed: 0``, which is the shape ``basemap_download_runner.js``'s callers
 * already know how to finish on.
 *
 * Called only from ``_forceOffline``. An auto-latch deliberately does NOT call
 * it — see that function's own note.
 */
function _cancelActiveWarmCacheRuns() {
  _warmCacheActiveIds.forEach((requestId) => _markWarmCacheCancelled(requestId));
}

/**
 * Handle a ``'warm-cache-cancel'`` message's ``data`` payload — factored
 * out of the ``message`` listener below so it is callable on its own, not
 * just wired to ``addEventListener``. Vitest's sandbox stubs
 * ``addEventListener`` as a no-op (see tests/js/test_sw.js), so a body left
 * inline in the listener would never run under the unit suite; extracting
 * it here lets a test exercise the exact field name (``requestId``) the
 * listener reads off the message, not just _markWarmCacheCancelled in
 * isolation.
 *
 * @param {*} data - the message event's ``data`` payload.
 */
function _handleWarmCacheCancelMessage(data) {
  _markWarmCacheCancelled(data.requestId);
}

/**
 * SNOW-568: thin delegator — see basemap_cache_core.js's module header.
 * The inline fallback (used only if that importScripts 404s) runs the
 * list sequentially: slower than the pool, but never the unbounded
 * fan-out this ticket exists to remove.
 *
 * @param {Array<*>} items
 * @param {number} limit
 * @param {(item: *, index: number) => Promise<*>} worker
 * @returns {Promise<void>}
 */
async function _warmCacheRunPool(items, limit, worker) {
  if (self.pwaBasemapCacheCore && self.pwaBasemapCacheCore.runPool) {
    return self.pwaBasemapCacheCore.runPool(items, limit, worker);
  }
  for (let i = 0; i < items.length; i++) {
    await worker(items[i], i);
  }
}

/**
 * SNOW-568: thin delegator — see basemap_cache_core.js's module header.
 *
 * @param {*} err
 * @returns {'quota'|'network'|'other'}
 */
function _warmCacheClassifyFailure(err) {
  if (self.pwaBasemapCacheCore && self.pwaBasemapCacheCore.classifyFailure) {
    return self.pwaBasemapCacheCore.classifyFailure(err);
  }
  if (err && err.name === 'QuotaExceededError') return 'quota';
  if (err && err.name === 'TypeError') return 'network';
  return 'other';
}

// D3 (docs/code-reviews/2026-08-03-js-review.md): the precedence order the
// inline fallback below ranks by. A hand-copy of
// ``basemap_cache_core.js``'s own ``REASON_PRECEDENCE`` — most actionable
// first — kept in step with it by tests/js/test_sw.js, which runs both
// implementations over one shared input table. The previous fallback was
// ``a || b || null``, which returns whichever reason arrived first; a run
// that hit one storage-quota failure among a thousand network failures
// reported "network error" on the degraded-startup path, hiding the one
// reason with a distinct remedy and the only one a retry cannot clear.
const WARM_CACHE_REASON_PRECEDENCE = ['quota', 'network', 'other'];

/**
 * SNOW-568: thin delegator — see basemap_cache_core.js's module header.
 * The inline fallback mirrors ``worseReason``'s ranking, not just its
 * signature — see ``WARM_CACHE_REASON_PRECEDENCE`` above.
 *
 * @param {string|null} a
 * @param {string|null} b
 * @returns {string|null}
 */
function _warmCacheWorseReason(a, b) {
  if (self.pwaBasemapCacheCore && self.pwaBasemapCacheCore.worseReason) {
    return self.pwaBasemapCacheCore.worseReason(a, b);
  }
  const rankA = WARM_CACHE_REASON_PRECEDENCE.indexOf(a);
  const rankB = WARM_CACHE_REASON_PRECEDENCE.indexOf(b);
  if (rankA === -1 && rankB === -1) return null;
  if (rankA === -1) return b;
  if (rankB === -1) return a;
  return rankA <= rankB ? a : b;
}

/**
 * SNOW-586: thin delegator — see basemap_cache_core.js's module header.
 * The inline fallback mirrors ``responseBytes``'s own Content-Length-then-
 * blob-then-zero fallback chain, so a transient importScripts 404 still
 * gets a usable (if less exact on very old header-stripping proxies)
 * answer rather than losing byte accounting for the whole run.
 *
 * @param {Response} response
 * @returns {Promise<number>}
 */
async function _warmCacheResponseBytes(response) {
  if (self.pwaBasemapCacheCore && self.pwaBasemapCacheCore.responseBytes) {
    return self.pwaBasemapCacheCore.responseBytes(response);
  }
  if (!response) return 0;
  try {
    const header = response.headers && response.headers.get('Content-Length');
    if (header !== null && header !== undefined) {
      const n = Number(header);
      if (Number.isFinite(n) && n >= 0) return n;
    }
  } catch (_e) {
    // Fall through to the blob fallback below.
  }
  try {
    const blob = await response.clone().blob();
    return blob.size;
  } catch (_e) {
    return 0;
  }
}

/**
 * SNOW-492: eagerly fetch + cache a caller-supplied list of URLs — the
 * "Download basemap" control map.js wires into the map's Options menu.
 * Splits by origin into the same two cache *families* the fetch handler
 * above already reads from, so a subsequent offline reload of the current
 * view is served from a warm cache rather than depending on
 * stale-while-revalidate having already run for every one of these URLs:
 * same-origin data feeds → the shell cache (``CACHE_VERSION``);
 * basemap-origin tiles/sprites/glyphs/style JSON → ``BASEMAP_CACHE`` (SNOW-521:
 * or, when ``options.pinned`` is true, SNOW-586's per-area pinned bucket
 * — ``BASEMAP_PINNED_CACHE_PREFIX + options.areaId`` — a deliberate
 * download uses instead, exempt from the passive-browsing LRU trim and
 * from every OTHER area's own eviction). Only caches an ``ok`` response of
 * the expected ``type`` — ``'basic'`` same-origin, ``'cors'`` cross-origin
 * — mirroring the exact checks ``_staleWhileRevalidate`` /
 * ``_basemapStaleWhileRevalidate`` already apply, so a warmed entry is
 * guaranteed servable by those same read paths. Every URL is fetched
 * independently — one failure doesn't abort the rest — and (SNOW-586: only
 * for the non-pinned ``BASEMAP_CACHE`` path) the basemap cache used is
 * trimmed afterwards since a single run can add hundreds of tile entries
 * in one burst. A pinned run is never trimmed here — SNOW-586 replaced
 * that entry-count cap with the page's own byte-budget/whole-area-eviction
 * plan (map.js, basemap_download_core.js's ``planEviction``), which runs
 * BEFORE this call rather than after it.
 *
 * SNOW-521: ``options.onProgress(done, total, settled)``, if supplied, is
 * called once per settled URL, throttled to roughly every 5% of ``total``
 * (plus always on the final URL) so a caller can drive a live n/total
 * readout without a flood of calls for a large run.
 *
 * Tile-grid rework: ``settled`` carries the INDICES into ``urls`` that succeeded
 * since the previous report, so a caller that built the list knows which
 * tiles are now cached rather than just how many — that is what lets the
 * map fill its progress grid square by square. Failed URLs are omitted
 * (they count toward ``done``, but nothing was cached). Because the
 * indices are what makes it useful, reports also go out on a
 * ``PROGRESS_FLUSH_MS`` timer, not on the 5% buckets alone.
 *
 * SNOW-568: the fan-out is bounded to ``WARM_CACHE_CONCURRENCY`` in-flight
 * fetches (see that constant), and the returned summary carries a
 * ``reason`` — the most actionable failure classification seen across the
 * run, or ``null`` when nothing failed. Previously every error was
 * collapsed into the ``failed`` count with the error object discarded, so
 * a caller could not tell a full disk from a flaky network and had
 * nothing to tell the user.
 *
 * SNOW-586: the summary also carries ``bytes`` — the sum of every
 * successfully-cached response's size (``_warmCacheResponseBytes``),
 * accumulated regardless of ``pinned`` (a caller only reading it for a
 * pinned run costs a non-pinned caller nothing). The page records this
 * against the area's standing budget entry once the run settles.
 *
 * SNOW-632: ``onProgress`` is also handed the running ``bytes`` total as a
 * fourth argument, so a caller can show live on-disk MB rather than only a
 * fraction of ``total``. And ``options.shouldCancel``, if supplied, is
 * polled once at the START of every pool worker — before that URL's fetch
 * is dispatched — and a truthy answer skips the fetch entirely rather than
 * aborting one already under way. That is a deliberate half-measure, not
 * an oversight: up to ``WARM_CACHE_CONCURRENCY`` fetches can already be
 * in flight when cancellation lands, and letting them finish and write is
 * simpler and cheaper than tearing a partial cache write back out, at the
 * cost of a handful of tiles the user technically asked to stop. The
 * returned summary's ``cancelled`` flag is true the moment ``shouldCancel``
 * is first seen to return true, so a caller can tell a cancelled run apart
 * from one that simply finished — a cancelled run is never treated as a
 * failure (``failed`` only counts URLs that were actually attempted and
 * did not succeed).
 *
 * SNOW-912: a same-origin HTML response also pulls in the scripts and
 * stylesheets its body references (``_warmShellSubresources``) — warming a
 * page without them saves something that opens to a blank frame. Only the
 * HTML branch does this, so the feed and tile callers are unchanged, and a
 * subresource that fails is not a failure of the page.
 *
 * @param {string[]} urls
 * @param {{pinned?: boolean, areaId?: string, onProgress?: (done: number,
 *   total: number, settled: number[], bytes: number) => void,
 *   shouldCancel?: () => boolean, glyphPrefix?: string,
 *   fallbacks?: Object<string, string>, storeEmpty?: string[]}} [options] ``areaId`` is REQUIRED when
 *   ``pinned`` is true — the caller (the ``message`` handler below)
 *   refuses the run rather than calling this with ``pinned`` and no
 *   ``areaId``, so this function can assume the pair is already valid.
 * SNOW-748: refused outright while the user has forced offline mode, with the
 * shape of a cancelled run — ``cancelled: true``, ``failed: 0``, nothing
 * fetched — because that is what it is: the user has said not to use this
 * connection, and a run that never starts has no failures to report. The
 * distinct ``reason`` (``'offline-forced'``) is for a caller that wants to say
 * why; the callers that only ask "did it succeed" already read ``cancelled``
 * first (see ``basemap_download_runner.js``). An auto-LATCH is deliberately
 * not refused here — see the "Both apply to READ paths only" note at the head
 * of this file for why the two offline modes part company at exactly this
 * point.
 *
 * SNOW-1331: ``failures`` is what failed — SNOW-1582: every URL counted in
 * ``failed``, no longer the first ``WARM_FAILURE_SAMPLE`` — each as
 * ``{url, status, why, detail}`` from its final attempt, and is empty when
 * nothing failed.
 *
 * SNOW-1473: two optional fields for the Winter map's part past the
 * Swiss border. ``options.fallbacks`` (``{[url]: fallbackUrl}``) names a
 * url's second source: where the first answers 204, 404, another non-OK
 * status or nothing, the second is fetched and stored under ITS url, and
 * the first url is listed in the summary's ``fellBack``. A 204 from either
 * is never stored for such a url. ``options.storeEmpty`` lists urls whose
 * 204 or 404 is itself the answer to keep (stored as answered, counted
 * landed). ``Cache.put`` takes a 204 or 404 (it refuses only a 206), and
 * the pinned read paths return a match as stored. A url may carry both.
 * See ``warmEntry``.
 *
 * @returns {Promise<{ok: number, failed: number, reason: string|null,
 *   bytes: number, cancelled: boolean,
 *   failures: Array<{url: string, status: number|null, why: string,
 *   detail: string}>, fellBack: string[]}>}
 */
async function _warmCache(urls, options) {
  // SNOW-748: the user's own offline mode, refused before a cache is even
  // opened. Not ``!== 'auto'``: an auto-latch must still let a download
  // through.
  //
  // Hydrated first, for the same reason ``_shouldUseNetwork`` awaits it: on a
  // restarted worker the mode is not in memory yet, and a run started against
  // the startup default would pull tiles down a connection the user has told
  // the app not to spend.
  await _hydrateNetworkMode();
  if (_networkMode === 'offline-forced') {
    return {
      ok: 0,
      failed: 0,
      reason: 'offline-forced',
      bytes: 0,
      cancelled: true,
      failures: [],
      fellBack: [],
    };
  }
  const opts = options || {};
  // SNOW-1473: a url's second source, and the urls whose 204 or 404 is
  // itself the answer to keep — see the docstring.
  const fallbacks = opts.fallbacks && typeof opts.fallbacks === 'object' ? opts.fallbacks : null;
  const storeEmpty = new Set(Array.isArray(opts.storeEmpty) ? opts.storeEmpty.map(String) : []);
  const fellBack = [];
  const fellBackSeen = new Set();
  const pinned = !!opts.pinned;
  const areaId = opts.areaId;
  const onProgress = typeof opts.onProgress === 'function' ? opts.onProgress : null;
  // SNOW-632: see the docstring's cancellation note — polled once per pool
  // worker, before that URL's fetch.
  const shouldCancel = typeof opts.shouldCancel === 'function' ? opts.shouldCancel : null;
  const shellCache = await caches.open(CACHE_VERSION);
  // SNOW-613: `caches.open` CREATES a pinned bucket that did not exist, so
  // a pinned run can add a name the memoised list below has not seen. Drop
  // it rather than test for membership — a run happens once, an offline
  // tile read happens thousands of times, and the next read repopulates.
  if (pinned) _invalidatePinnedCacheNames();
  const basemapCache = await caches.open(
    pinned ? BASEMAP_PINNED_CACHE_PREFIX + areaId : BASEMAP_CACHE,
  );
  const list = Array.isArray(urls) ? urls : [];
  const total = list.length;
  let ok = 0;
  let failed = 0;
  let done = 0;
  // SNOW-586: summed across every successful write — see the docstring's
  // ``bytes`` note.
  let bytes = 0;
  let lastReportedBucket = -1;
  let lastReportedAt = 0;
  // Tile-grid rework: which list indices have settled since the last report. The
  // caller pairs these against the URL list it built, so it knows which
  // TILES landed rather than only how many — see the ``settled`` note on
  // ``onProgress`` in this function's docstring.
  let settledSince = [];
  // SNOW-632: true from the moment ``shouldCancel`` is first seen to
  // return true — see the docstring's cancellation note.
  let cancelled = false;
  const reportProgress = () => {
    if (!onProgress || total === 0) return;
    const final = done === total;
    const bucket = Math.floor((done / total) * 20); // 20 buckets ≈ every 5%
    // Tile-grid rework: the 5% buckets alone are too coarse to drive a per-tile
    // grid — a big run would light up a whole row of squares at once — so
    // a report also goes out whenever PROGRESS_FLUSH_MS has passed. That
    // bounds the message rate rather than the message count: a slow
    // download reports roughly per tile, a fast one batches whatever
    // settled inside the window.
    const elapsed = Date.now() - lastReportedAt;
    if (bucket === lastReportedBucket && elapsed < PROGRESS_FLUSH_MS && !final) return;
    lastReportedBucket = bucket;
    lastReportedAt = Date.now();
    const settled = settledSince;
    settledSince = [];
    // SNOW-632: the running byte total rides along as a fourth argument so
    // a caller can show live on-disk MB, not just a done/total fraction.
    onProgress(done, total, settled, bytes);
  };
  // SNOW-568: the most actionable failure seen so far, or null.
  let reason = null;
  // SNOW-1331: the failed URLs, each as its final attempt left it, so a
  // "Download failed" can say WHAT failed — the counts alone never could,
  // and the weekly offline suite's swisstopo weeks sat red for want of one
  // URL and one status. SNOW-1582: every one of them; the debug trace
  // below takes the first WARM_FAILURE_SAMPLE.
  const failures = [];
  const noteFailure = (rawUrl, failure) => {
    reason = _warmCacheWorseReason(reason, failure.why);
    failures.push({
      url: String(rawUrl),
      status: failure.status,
      why: failure.why,
      detail: failure.detail,
    });
  };
  /**
   * SNOW-1331: one failure as ``warmOne`` reports it. ``status`` is the
   * HTTP status when a response came back (0 for an opaque one) and null
   * when none did — a throw, or a URL that never reached a fetch.
   *
   * @param {string} why
   * @param {string} detail
   * @param {number|null} status
   * @returns {{why: string, detail: string, status: number|null}}
   */
  const fail = (why, detail, status) => ({ why, detail, status });

  /**
   * Fetch one URL and write it to the cache its origin belongs to.
   * Returns the failure (SNOW-1331: its reason, the branch that failed and
   * the status), or null on success. Never throws — a rejection here would
   * abandon every URL still queued behind it in the pool.
   *
   * SNOW-1473: ``how.keepEmpty`` stores a 204 or 404 as answered and counts
   * it landed; ``how.skipEmpty`` stores neither and fails them (``empty``
   * for a 204). Either sets ``how.seen.empty`` when the answer was one.
   *
   * @param {string} rawUrl
   * @param {{keepEmpty?: boolean, skipEmpty?: boolean, seen?: {empty: boolean}}} [how]
   * @returns {Promise<{why: string, detail: string, status: number|null}|null>}
   */
  const warmOne = async (rawUrl, how) => {
    const mode = how || {};
    let url;
    try {
      url = new URL(rawUrl, self.location.origin);
    } catch (_err) {
      // A malformed entry in the caller's list, not a runtime condition
      // the user can act on — classified directly rather than through
      // _warmCacheClassifyFailure, whose TypeError branch means "the
      // network was unreachable", which this is not.
      return fail('other', 'url', null);
    }
    const sameOrigin = url.origin === self.location.origin;
    const warmClass = sameOrigin ? _classifySync(WARM_CLASSIFY_REQUEST, url) : null;
    // SNOW-1312: the region sheet is an HTMX fragment, and `require_htmx`
    // answers a request without `HX-Request` with a 400 — so this family,
    // and only this one, is fetched with the header the sheet sends.
    const partial = warmClass === 'public-partial';
    // SNOW-1313: and a saved pin's place sheet, the same kind of fragment.
    const privatePartial = warmClass === 'private-partial';
    // SNOW-1331: set once a response is in hand, so the catch below can
    // tell a fetch that threw from a write that did.
    let status = null;
    try {
      const response = partial || privatePartial
        ? await fetch(url.toString(), {
          headers: { 'HX-Request': 'true', [WARM_REQUEST_HEADER]: '1' },
        })
        : await fetch(url.toString());
      if (!response) return fail('other', 'status', null);
      status = response.status;
      const validType = sameOrigin ? response.type === 'basic' : response.type === 'cors';
      // A reachable server that answered with the wrong thing (404,
      // 5xx, an opaque redirect). Retrying is pointless, but it is
      // also not a quota problem — 'other' keeps it out of the
      // "free up space" message. SNOW-1331: the type is checked first,
      // because an opaque answer is also not ``ok`` and its 0 status
      // says nothing about the server.
      if (!validType) return fail('other', 'type', status);
      // SNOW-1473: "no tile here" from a tile host — kept, or refused, as
      // the caller asked (see `warmEntry`).
      const empty = status === 204 || status === 404;
      if (empty && mode.seen) mode.seen.empty = true;
      if (empty && mode.skipEmpty) return fail('other', status === 204 ? 'empty' : 'status', status);
      if (!response.ok && !(empty && mode.keepEmpty)) return fail('other', 'status', status);
      const cache = sameOrigin ? shellCache : basemapCache;
      // SNOW-1312: a region sheet (SNOW-1318: or a resort's place sheet)
      // is public — no principal stamp — and is
      // kept under its path and `d` alone (`_publicPartialKey`), the key
      // the offline read looks up whatever `r` the sheet sends. A url with
      // no readable day has no key, and a sheet that cannot be found
      // offline is a failure rather than a write. Not the HTML branch
      // below: a fragment names no viewer and boots no scripts.
      if (partial) {
        const key = _publicPartialKey(url);
        if (!key) return fail('other', 'key', status);
        if (_isNoStore(response)) return fail('other', 'no-store', status);
        await cache.put(key, response.clone());
        bytes += await _warmCacheResponseBytes(response);
        // And the weather icons the sheet draws, or it opens offline with a
        // broken image in every forecast cell.
        bytes += await _warmPageImages(await _drawnHtml(url, response), cache);
        return null;
      }
      // SNOW-1313: a saved pin's place sheet is the owner's HTML, kept
      // under the region sheet's path + `d` key and stamped as a trip's
      // route is, from the principal the answer itself names. Ahead of
      // the HTML branch below, which would stamp it from a `pwa-user-id`
      // meta a fragment does not carry. An undated url, a `no-store`
      // answer, a missing attestation or one that disagrees with who is
      // signed in is a failure, so the run's tally comes up short.
      if (privatePartial) {
        const key = _publicPartialKey(url);
        if (!key) return fail('other', 'key', status);
        if (_isNoStore(response)) return fail('other', 'no-store', status);
        const principal = await _attestedPrincipal(response);
        if (!principal) return fail('other', 'principal', status);
        await cache.put(key, _stampPrincipal(response.clone(), principal));
        bytes += await _warmCacheResponseBytes(response);
        bytes += await _warmPageImages(await _drawnHtml(url, response), cache);
        return null;
      }
      // SNOW-965: a trip's route is the reader's own JSON, and its offline
      // read (`_privateJsonNetworkFirst`) refuses an entry without their
      // principal stamp — so it is stamped here as it is there, from the
      // principal the response itself names (`_attestedPrincipal`). A
      // `no-store` answer, a missing attestation, or one that disagrees
      // with who is signed in is a failure rather than a silent unservable
      // write, so the run's tally comes up short and the area is never
      // painted complete over it.
      if (sameOrigin && _classifySync(WARM_CLASSIFY_REQUEST, url) === 'private-json') {
        if (_isNoStore(response)) return fail('other', 'no-store', status);
        // Read per url, not once per run: an account swap mid-run must not
        // stamp a later route with a principal that has since changed.
        const principal = await _attestedPrincipal(response);
        if (!principal) return fail('other', 'principal', status);
        await cache.put(url.toString(), _stampPrincipal(response.clone(), principal));
        bytes += await _warmCacheResponseBytes(response);
        return null;
      }
      // SNOW-624: a same-origin response that is page HTML goes into the
      // shell cache alongside the ones `_networkFirst` writes, and the
      // offline read refuses any shell entry without a matching
      // `X-SW-Principal` stamp (C1). Writing one unstamped would put it in
      // the cache and make it permanently unservable — the user would see
      // `offline.html` for a page the device demonstrably holds, with no
      // error anywhere.
      //
      // Latent until now: both callers pass feeds and basemap tiles, so no
      // HTML has ever reached here. But warming a page URL ahead of time is
      // an obvious thing to want, and the trap would have sprung silently
      // months later. Stamping rather than refusing, because that makes the
      // obvious thing work instead of merely failing loudly.
      //
      // Scoped by content type so the feed path is untouched: reading the
      // principal means buffering the body, and `/api/*` responses carry no
      // `pwa-user-id` meta tag and are read back by `_staleWhileRevalidate`,
      // which does not check a principal at all.
      if (sameOrigin && _isHtmlResponse(response)) {
        const html = await response.clone().text();
        await cache.put(
          url.toString(),
          _stampPrincipal(response.clone(), _principalFromHtml(html)),
        );
        // SNOW-912: and what that page needs in order to be more than a
        // blank frame. Only the HTML branch does this, so the feed and
        // tile callers are untouched — see _warmShellSubresources.
        bytes += await _warmShellSubresources(html, cache);
        bytes += await _warmPageImages(html, cache);
        // SNOW-912: and the feeds its own boot will ask the cache for. The
        // page names the day and the day names the feed, so the two are
        // warmed as one unit or the map opens grey.
        bytes += await _warmShellFeeds(html, cache);
      } else {
        await cache.put(url.toString(), response.clone());
        // A weather sheet's JSON carries its HTML, icons and all; any other
        // body here draws nothing and ``_drawnHtml`` does not read it.
        if (sameOrigin) bytes += await _warmPageImages(await _drawnHtml(url, response), cache);
      }
      // SNOW-586: measured off the same (unconsumed) response the clone
      // above was taken from — responseBytes clones again internally for
      // its blob fallback, so this never races the cache.put write.
      bytes += await _warmCacheResponseBytes(response);
      return null;
    } catch (err) {
      // SNOW-1331: with no response yet the fetch itself threw; with one,
      // the write (or reading the body for it) did — quota lands here.
      return fail(_warmCacheClassifyFailure(err), status === null ? 'threw' : 'write', status);
    }
  };

  /**
   * SNOW-1473: one url of the list, with its second source where the
   * caller named one (``fallbacks``), as the relief worker reads an
   * elevation tile: ours first, and AWS where ours answers 204, 404, a
   * non-OK status or nothing at all. The fallback's answer is stored under
   * the FALLBACK url, which is the one the worker asks for, and the primary
   * url goes on ``fellBack``. A url in ``storeEmpty`` keeps its own 204 or
   * 404 as well — the contour worker reads ours alone and draws nothing
   * there. A failure is reported against the primary url, so the caller's
   * count by url lines up; a ``storeEmpty`` primary that failed outright
   * stays a failure even when its fallback landed, since what the contour
   * worker reads is still missing.
   *
   * @param {string} rawUrl
   * @returns {Promise<{why: string, detail: string, status: number|null}|null>}
   */
  const warmEntry = async (rawUrl) => {
    const key = String(rawUrl);
    const keepEmpty = storeEmpty.has(key);
    const fallback = fallbacks && typeof fallbacks[key] === 'string' && fallbacks[key] ? fallbacks[key] : null;
    if (!fallback) return warmOne(rawUrl, keepEmpty ? { keepEmpty: true } : undefined);
    const seen = { empty: false };
    const primary = await warmOne(rawUrl, keepEmpty ? { keepEmpty: true, seen } : { skipEmpty: true, seen });
    if (!primary && !seen.empty) return null;
    if (primary && primary.why === 'quota') return primary;
    const second = await warmOne(fallback, { skipEmpty: true });
    if (second) return second;
    if (!fellBackSeen.has(key)) {
      fellBackSeen.add(key);
      fellBack.push(key);
    }
    return keepEmpty && primary ? primary : null;
  };

  await _warmCacheRunPool(list, WARM_CACHE_CONCURRENCY, async (rawUrl, index) => {
    // SNOW-632: the cancellation point — checked before this URL's fetch
    // is dispatched, never after. `runPool`'s shared cursor (see
    // basemap_cache_core.js) keeps advancing through the rest of the list
    // regardless — each remaining worker call lands here, sees the same
    // answer, and returns immediately, so the pool still drains normally
    // and quickly rather than needing its own abort path.
    if (shouldCancel && shouldCancel()) {
      cancelled = true;
      return;
    }
    let failure = await warmEntry(rawUrl);
    // One retry for a transient failure. A quota failure is never
    // retried — the disk will not have grown between the two attempts,
    // and a second full run of retries against a full disk just doubles
    // the time the user waits for the same answer.
    if (failure && failure.why !== 'quota') {
      failure = await warmEntry(rawUrl);
    }
    if (failure) {
      failed += 1;
      // SNOW-1331: the retry's outcome, which is the failure counted.
      noteFailure(rawUrl, failure);
    } else {
      ok += 1;
      // Successes only. A failed tile must not light up its square — the
      // grid's job is to show what is actually cached. Skipped entirely
      // when there is no onProgress: nothing would ever drain the array.
      if (onProgress) settledSince.push(index);
    }
    done += 1;
    reportProgress();
  });
  // SNOW-586: a pinned run is never trimmed — its own bucket IS the unit
  // of eviction now, decided by the page before this call ever runs (see
  // the docstring). Only the passive BASEMAP_CACHE still gets the
  // entry-count trim.
  if (!pinned) {
    // Once per run, not per tile, so this stays an unbatched trim — and it
    // resets the batch counter, since the cache is at its limit right after.
    _basemapPutsSinceTrim = 0;
    await _trimPassiveBasemap(basemapCache).catch(() => {});
  }
  // SNOW-742: make this area's labels as durable as its tiles.
  if (pinned && opts.glyphPrefix) {
    bytes += await _promoteGlyphs(opts.glyphPrefix, basemapCache);
  }
  return { ok, failed, reason, bytes, cancelled, failures, fellBack };
}

/**
 * SNOW-742: copy the glyph entries already in ``BASEMAP_CACHE`` into a pinned
 * bucket, so a downloaded area stops losing its labels.
 *
 * The bug this fixes is not "glyphs are never downloaded". They ARE fetched,
 * by ordinary browsing, via ``_basemapStaleWhileRevalidate`` — but they land
 * in ``BASEMAP_CACHE``, which is FIFO-trimmed to ``BASEMAP_CACHE_MAX_ENTRIES``
 * (600), while pinned buckets are never trimmed at all. A single browsing
 * session logs 150-300 distinct URLs (see that constant's note), so within a
 * couple of sessions the glyphs an area needs are evicted while its tiles sit
 * safe in the pinned bucket. The area quietly decays into geometry with no
 * labels — which is what "the map only partially loaded" looked like.
 *
 * SNOW-1060 narrowed that: the passive trim now counts and evicts tiles only,
 * so glyphs no longer fall to the 600-entry cap. They can still fall to the
 * ``BASEMAP_CACHE_MAX_DOCUMENTS`` backstop, and the passive cache is never a
 * durable home for anything, so promoting them into the pinned bucket still
 * earns its place.
 *
 * SNOW-847 makes this a SECOND line rather than the only one. The download
 * now fetches a fixed range set outright (``glyphURLs``,
 * basemap_download_core.js), so the case this function was written for — an
 * area losing labels it had already cached — is covered deterministically
 * and is checked by the render-dependency probe.
 *
 * It is kept, not deleted, because the fixed set is Latin-script by
 * measurement and design: a user browsing a style with CJK or Cyrillic
 * labels caches ranges the download does not fetch, and promoting those
 * still costs nothing and still helps. What it must never do again is stand
 * alone — a promoted set is whatever browsing happened to touch, which is
 * why the ranges the download DOES fetch are enumerated rather than left to
 * this.
 *
 * Idempotent: ``cache.put`` overwrites, so re-downloading an area re-promotes
 * the same entries rather than duplicating them. The byte total is returned so
 * the caller can add it to the run's own — a promoted glyph occupies real disk
 * in the pinned bucket, and the page's budget has to see it. A re-download
 * REPLACES the area's recorded size rather than adding to it (SNOW-632), so
 * counting these cannot inflate the budget across runs.
 *
 * @param {string} prefix The active style's glyph URL prefix — everything
 *   before the first ``{`` in its ``glyphs`` template.
 * @param {Cache} pinnedCache The open pinned bucket for this area.
 * @returns {Promise<number>} Bytes promoted; 0 if nothing matched or the
 *   passive cache could not be read.
 */
async function _promoteGlyphs(prefix, pinnedCache) {
  let promoted = 0;
  try {
    const passive = await caches.open(BASEMAP_CACHE);
    const requests = await passive.keys();
    for (const request of requests) {
      if (!request.url.startsWith(prefix)) continue;
      const response = await passive.match(request);
      if (!response || !response.ok) continue;
      await pinnedCache.put(request, response.clone());
      promoted += await _warmCacheResponseBytes(response);
    }
  } catch (_err) {
    // Best-effort, and deliberately silent. A download whose tiles all landed
    // has succeeded; failing it over the labels would be a worse answer than
    // the labels that browsing will re-cache anyway.
  }
  return promoted;
}

/**
 * SNOW-742: ``fetch`` with a deadline, for read paths only.
 *
 * Resolves exactly as ``fetch`` does, and rejects on a timeout the same way it
 * rejects on a refusal — that equivalence is the point. Every fallback in this
 * worker was written against a rejection, so converting a hang into one makes
 * all of them fire on time without restating any of their logic.
 *
 * A timeout also feeds the latch: it increments ``_consecutiveTimeouts`` and
 * trips ``_latchOffline()`` on the third in a row, while any success resets the
 * count. A REFUSAL deliberately does not count. A refusal is a fast, honest
 * answer the existing fallbacks already handle well, and it is what a browser
 * gives for a blocked request, a CORS failure or a DNS miss on an otherwise
 * live connection — latching on those would take the app offline while the
 * network is fine.
 *
 * @param {Request|string} request
 * @param {number} ms Budget in milliseconds.
 * @returns {Promise<Response>}
 */
async function _boundedFetch(request, ms) {
  // An explicit AbortController rather than ``AbortSignal.timeout(ms)``, for
  // two reasons. It is controllable by a test's fake clock — ``timeout``'s
  // internal timer is not driven by ``setTimeout``, so a suite could only
  // exercise a real multi-second wait — and it works on every browser that
  // has a service worker at all, where ``timeout`` needs Safari 16.
  const controller = new AbortController();
  let timedOut = false;
  const timer = setTimeout(() => {
    timedOut = true;
    controller.abort();
  }, ms);
  let response;
  try {
    response = await fetch(request, { signal: controller.signal });
  } catch (err) {
    // Only OUR abort is evidence about the route. A refusal is a fast, honest
    // answer the existing fallbacks handle well, and it is also what a browser
    // gives for a blocked request, a CORS failure or a DNS miss on an
    // otherwise live connection — latching on those would take the app offline
    // while the network is fine.
    if (timedOut) {
      _recordReadPathTimeout();
      // Marked so a caller with nothing saved can tell "the network was
      // tried and ran out of time" from "there is no network" (a refusal).
      if (err && typeof err === 'object') err.budgetExpired = true;
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
  _recordReadPathSuccess();
  return response;
}

/**
 * True when a read path should attempt the network at all.
 *
 * False under either offline mode — latched or user-forced (SNOW-748) — and
 * false when the platform already knows the interface
 * is down (``navigator.onLine === false``) — that second case never needed a
 * budget to discover, and checking it costs nothing. The Underground case is
 * precisely the one where ``onLine`` stays TRUE, which is why the latch has to
 * exist alongside it rather than instead of it.
 *
 * SNOW-748: ASYNC, because it awaits ``_hydrateNetworkMode()`` first. A
 * restarted worker holds no mode at all until that read lands, so answering
 * from ``_networkMode``'s startup default would use the network for every
 * request that raced the read — which is the bug, merely narrowed. The await
 * is a settled promise for every call after the first.
 *
 * @returns {Promise<boolean>}
 */
async function _shouldUseNetwork() {
  await _hydrateNetworkMode();
  // ANY offline mode blocks the network — latched or forced, the promise to
  // the user is the same one: this app is not calling the server.
  if (_networkMode !== 'auto') return false;
  return !(typeof navigator !== 'undefined' && navigator.onLine === false);
}

/**
 * SNOW-852: may this request be passed through to the browser untouched?
 *
 * The synchronous counterpart to ``_shouldUseNetwork``, and it exists for one
 * structural reason: ``event.respondWith`` must be called synchronously, so
 * the fetch handler cannot await the mode before deciding whether to
 * intercept. This answers the only question it can answer without awaiting —
 * "do we already KNOW the worker is in 'auto'?" — and answers ``false``
 * whenever it does not know, which sends the request down the awaiting path
 * rather than out of the device.
 *
 * Deliberately conservative in one direction only. A ``true`` here means the
 * hydration read has landed AND it left the worker in ``'auto'``: no offline
 * mode is in force, so passing through is exactly what the app should do and
 * costs nothing. Everything else — a forced or latched mode, or a worker that
 * has not read its persisted mode yet — returns ``false`` and pays one await.
 *
 * SNOW-862: ``navigator.onLine === false`` blocks a passthrough too, so this
 * and ``_shouldUseNetwork`` answer the same question. They used to disagree,
 * and the gap was the whole of "the radio is off": every read path refused
 * correctly while API GETs, HTMX fragments and mutation POSTs were handed to
 * the browser anyway. SNOW-852 left it there on the reasoning that such a
 * request fails natively and the browser reports it — true, and a fair scope
 * call for that ticket, but not a reason for two predicates that mean the
 * same thing to keep giving different answers.
 *
 * Nothing else covers it. The latch is evidence from three read-path
 * TIMEOUTS, and a dead radio rejects rather than hangs (see
 * ``_boundedFetch``), so it never fires; ``onLine`` is the only signal there
 * is. Note the asymmetry, which is deliberate: ``false`` is trustworthy —
 * there is no interface — while ``true`` means nothing, which is exactly why
 * the latch has to exist alongside this rather than instead of it.
 *
 * The cost SNOW-852's passthrough protected is not a real one here. There is
 * no throughput to preserve on a dead radio, and answering from memory beats
 * a doomed trip through the network stack.
 *
 * @returns {boolean}
 */
function _mayPassThrough() {
  if (typeof navigator !== 'undefined' && navigator.onLine === false) return false;
  return _networkModeHydrated && _networkMode === 'auto';
}

/**
 * SNOW-490: the synthesized offline-miss response, stamped so
 * ``pwa_offline.js`` cannot mistake it for a successful sync.
 *
 * SNOW-742 factored this out of the two stale-while-revalidate paths that had
 * a copy each, and gave it a third caller: a latched read path answers with it
 * the moment every cache partition has missed, without touching the network.
 *
 * @returns {Response}
 */
function _synthesizedGatewayTimeout() {
  return new Response('', {
    status: 504,
    statusText: 'Gateway Timeout',
    headers: { 'X-SW-Cache': 'miss' },
  });
}

/**
 * Refresh one basemap entry in the background, writing only ``BASEMAP_CACHE``.
 *
 * Fire-and-forget by design: the caller has already answered from cache, so
 * nothing waits on this and a failure is not an error — it is the ordinary
 * outcome on a weak connection. Never writes a pinned bucket (see the SNOW-521
 * note on ``_basemapStaleWhileRevalidate``).
 *
 * @param {Request} request
 * @param {Cache} cache The open ``BASEMAP_CACHE``.
 */
function _revalidateBasemap(request, cache) {
  _boundedFetch(request, BASEMAP_FETCH_BUDGET_MS)
    .then(async (response) => {
      if (response && response.ok && response.type === 'cors') {
        await cache.put(request, response.clone()).catch(() => {});
        await _trimBasemapCacheEvery(cache);
      }
    })
    .catch(() => {});
}

/**
 * Note that a read-path request answered within its budget, so the route is
 * alive. Clears the timeout run; does NOT unlatch, because while latched no
 * read path calls the network at all and so nothing can reach here — an
 * unlatch is the probe's job alone.
 */
function _recordReadPathSuccess() {
  _consecutiveTimeouts = 0;
}

/**
 * Note that a read-path request burned its whole budget, and latch once
 * ``OFFLINE_LATCH_THRESHOLD`` of them have happened in a row.
 */
function _recordReadPathTimeout() {
  _consecutiveTimeouts += 1;
  if (_consecutiveTimeouts >= OFFLINE_LATCH_THRESHOLD) _latchOffline();
}

/**
 * Enter offline mode: read paths stop touching the network entirely until a
 * probe (or the user) says otherwise.
 *
 * Idempotent — a second call while already latched neither restarts the
 * backoff nor re-notifies the page, so a burst of timeouts arriving after the
 * third does not reset the probe schedule it just set.
 *
 * SNOW-748: the guard is ``!== 'auto'``, not ``=== 'offline'``. Timeouts keep
 * arriving under ``'offline-forced'`` (an in-flight read can still time out
 * just after the user forces the mode), and latching there would DOWNGRADE the
 * user's choice to an auto-latch — which schedules the probe that then
 * unlatches it. Only a mode nothing has claimed yet can be latched.
 *
 * SNOW-748: it deliberately does NOT cancel a warm-cache run in flight, where
 * ``_forceOffline`` does. The latch is a guess drawn from three read timeouts,
 * and a download is a long operation the user explicitly asked for on a
 * connection they believe they have; killing it on a guess would be the
 * worker overruling the user. See ``_warmCache``'s own guard for the other
 * half of that distinction.
 */
function _latchOffline() {
  if (_networkMode !== 'auto') return;
  _networkMode = 'offline';
  _consecutiveTimeouts = 0;
  _probeBackoffIndex = 0;
  _scheduleProbe();
  _publishNetworkMode();
}

/**
 * SNOW-748: enter offline mode because the USER asked for it, from the
 * "Offline mode" row in the network menu
 * (templates/includes/_connection_panel.html).
 *
 * Sibling to ``_latchOffline`` and identical to it in every way but one: it
 * deliberately does NOT call ``_scheduleProbe()``. That omission IS the fix.
 * A probe exists to notice that a dead route came back; a forced mode is not
 * waiting for a route, it is a user who has one and has chosen not to spend it
 * (a metered roam, a battery to nurse, a tunnel they are about to enter). The
 * probe would succeed on the first attempt and ``_unlatchOffline`` would undo
 * the user's choice within thirty seconds.
 *
 * Any pending probe from a previous auto-latch is cancelled for the same
 * reason: it would fire under the forced mode and unlatch it.
 *
 * So is any basemap download in flight, and that one is NOT shared with the
 * latch. ``_warmCache`` bypasses the latch on purpose — a latch is the
 * worker's guess that there is no route, and a download the user explicitly
 * asked for should still be attempted in case the guess is wrong. A forced
 * mode is the opposite kind of fact: the user has said not to spend this
 * connection, and continuing to pull tiles down it would be the app doing the
 * one thing its own header says it has stopped doing. Cancelled through the
 * ordinary protocol (``_cancelActiveWarmCacheRuns``), so a run stops with
 * ``cancelled: true`` and ``failed: 0`` rather than being written up as a
 * failed download.
 *
 * Idempotent, like its sibling.
 */
function _forceOffline() {
  if (_probeTimer !== null) {
    clearTimeout(_probeTimer);
    _probeTimer = null;
  }
  if (_networkMode === 'offline-forced') return;
  _networkMode = 'offline-forced';
  _consecutiveTimeouts = 0;
  _probeBackoffIndex = 0;
  _cancelActiveWarmCacheRuns();
  _publishNetworkMode();
}

/**
 * Leave offline mode and resume ordinary bounded network reads.
 *
 * Also idempotent, and always cancels a pending probe — a probe firing after
 * an unlatch would be a wasted request whose failure could re-enter the
 * backoff for a mode nothing is in any more.
 *
 * SNOW-748: the guard stays ``=== 'auto'``, which already clears EITHER
 * offline value. Returning to ``'auto'`` is the one transition both offline
 * modes share, and its only callers are the user and an ``online`` event —
 * both of which mean the same thing whichever mode they interrupt.
 */
function _unlatchOffline() {
  if (_probeTimer !== null) {
    clearTimeout(_probeTimer);
    _probeTimer = null;
  }
  if (_networkMode === 'auto') return;
  _networkMode = 'auto';
  _consecutiveTimeouts = 0;
  _probeBackoffIndex = 0;
  _publishNetworkMode();
}

/**
 * Schedule the next unlatch probe, advancing the backoff.
 *
 * The last entry in ``OFFLINE_PROBE_BACKOFF_MS`` repeats forever rather than
 * growing without bound: a device left latched overnight should still notice
 * signal within five minutes of getting it, not hours later.
 */
function _scheduleProbe() {
  if (_probeTimer !== null) clearTimeout(_probeTimer);
  const index = Math.min(_probeBackoffIndex, OFFLINE_PROBE_BACKOFF_MS.length - 1);
  _probeBackoffIndex += 1;
  _probeTimer = setTimeout(() => {
    _probeTimer = null;
    _probeNetwork();
  }, OFFLINE_PROBE_BACKOFF_MS[index]);
}

/**
 * One bounded request to ``OFFLINE_PROBE_URL``. Unlatches on any response at
 * all — even a 5xx, which still proves a route exists, which is the only
 * question being asked. Reschedules on failure.
 *
 * ``cache: 'no-store'`` so an HTTP-cached 200 can never answer for a route
 * that is no longer there.
 *
 * SNOW-748: both mode comparisons in here stay ``'offline'`` exactly, and that
 * is load-bearing rather than incidental. ``'offline-forced'`` is therefore
 * never probed and never rescheduled — a mode the user chose is theirs to
 * leave. Widening either to ``!== 'auto'`` would reinstate the bug this ticket
 * fixed.
 */
async function _probeNetwork() {
  if (_networkMode !== 'offline' || _probeInFlight) return;
  _probeInFlight = true;
  try {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), OFFLINE_PROBE_BUDGET_MS);
    try {
      await fetch(OFFLINE_PROBE_URL, { cache: 'no-store', signal: controller.signal });
    } finally {
      clearTimeout(timer);
    }
    _unlatchOffline();
  } catch (_err) {
    // Still no route. Back off and try again later; the mode is unchanged.
    if (_networkMode === 'offline') _scheduleProbe();
  } finally {
    _probeInFlight = false;
  }
}

/**
 * SNOW-922: would a navigation to the app open, right now, with no network?
 *
 * Answered HERE rather than on the page, because this worker is the thing
 * that will or will not serve that navigation. The question is precisely
 * "would ``_networkFirstFallback`` find a page for it", and every input —
 * the live shell cache, the entry, its ``X-SW-Principal`` stamp, the account
 * signed in now — is already in this file. A page-side copy would be a second
 * answer to a question that has one, and the two would drift the first time
 * either side of the principal rule changed.
 *
 * Its caller is ``pwa_network_mode.js``'s ``canOpenOffline``, which uses it to
 * decide whether switching ON Offline mode would strand the user — the state
 * SNOW-922 exists to stop anyone else reaching. Both matches below mirror
 * ``_networkFirstFallback``'s own: the exact request first, then the
 * searchless one, because ``/?d=2026-01-23`` and ``/`` share a cached shell.
 *
 * Answers false on anything it cannot establish. A false here costs one extra
 * confirmation press; a wrong true costs the app.
 *
 * @returns {Promise<boolean>}
 */
async function _canOpenOffline() {
  try {
    const cache = await _openShellCache();
    const current = await _currentPrincipal();
    const request = new Request(new URL(SHELL_PAGE, self.location.origin).toString());
    // The offline fallback is deliberately not a hit: it is precached,
    // carries no principal, and is the page whose appearance means the app
    // did NOT open. Counting it would answer yes to every device. The
    // lookups are `_networkFirstFallback`'s own, so the answer is the one
    // an offline launch would get.
    const cached = await cache.match(request);
    if (cached && _principalMatches(cached, current)) return true;
    return (await _searchlessMatch(cache, request, current)) !== null;
  } catch (_err) {
    // No Cache Storage, an unreadable entry, a DB that would not open for the
    // principal: all of them mean the same thing to the caller.
    return false;
  }
}

/**
 * SNOW-1416: which of ``hrefs`` this worker would serve offline right now.
 *
 * Asked by ``map_basemap_downloads.js``'s ``_heldContentUrls`` before a
 * sync, so the sync fetches only what the device lacks. Answered HERE, for
 * the reason ``_canOpenOffline`` gives: the offline read is this file's, and
 * a page-side copy of it would drift. Each url is read the way its class's
 * offline branch reads it: from the live shell cache (``CACHE_VERSION``)
 * alone, never a cache an update kept behind, under the same key, and with
 * the same principal check. An entry for another account, or one a retired
 * cache still holds, is not held, so the sync fetches it again.
 *
 * A class this function does not know (a cross-origin tile, a static feed)
 * is never held: the sync then fetches it, the safe direction.
 *
 * @param {string[]} hrefs Absolute same-origin urls.
 * @returns {Promise<string[]>} The held ones, in the order given.
 */
async function _heldForOffline(hrefs) {
  // CACHE_VERSION alone, not ``_openShellCache``: an entry only an old shell
  // cache holds is served, but reading it as not held has the next sync
  // fetch it into this cache, which is where it has to end up anyway.
  const cache = await caches.open(CACHE_VERSION);
  const current = await _currentPrincipal();
  const signedIn = await _signedInPrincipal();
  const held = await Promise.all(
    hrefs.map(async (href) => {
      let url;
      try {
        url = new URL(href);
      } catch (_err) {
        return false;
      }
      if (url.origin !== self.location.origin) return false;
      // A page (a bulletin, a trip) is a fetch to the warm and a navigation
      // to the reader, so it is read as the navigation it will be.
      let cls = _classifySync(WARM_CLASSIFY_REQUEST, url);
      if (cls === 'network') cls = _classifySync(HELD_NAVIGATE_REQUEST, url);
      if (cls === 'public-partial' || cls === 'private-partial') {
        const key = _publicPartialKey(url);
        const cached = key ? await cache.match(key, { ignoreVary: true }) : null;
        if (!cached) return false;
        return cls === 'public-partial' || (!!signedIn && _principalMatches(cached, signedIn));
      }
      if (cls === 'public-json') return !!(await cache.match(url.toString()));
      if (cls === 'private-json') {
        const cached = signedIn ? await cache.match(url.toString()) : null;
        return !!cached && _principalMatches(cached, signedIn);
      }
      if (cls === 'navigate') {
        // The exact url only: the fallback's searchless match is more
        // generous, so this can only under-count, and an under-count is one
        // extra fetch.
        const cached = await cache.match(url.toString());
        return !!cached && _principalMatches(cached, current);
      }
      return false;
    }),
  );
  return hrefs.filter((_href, index) => held[index]);
}

/**
 * Tell every client which mode the worker is in, so ``pwa_offline.js`` can
 * render the banner and persist the mode to ``meta:app``.
 *
 * Called on every transition, and once more by ``_hydrateNetworkMode()`` when
 * a restarted worker reads that row back: to say it recovered a forced mode,
 * or that it declined a persisted latch and is in ``'auto'``. A page holding a
 * stale toggle has no other way to learn which mode the worker came back in.
 */
function _publishNetworkMode() {
  const mode = _networkMode;
  // Every mode the worker announces, in the debug trace. Without it a trace
  // shows requests going to the network but not why the worker thought it
  // could, which is the one question an "it used the network in Offline mode"
  // report needs answered.
  _debugLogAs('sw', 'network.mode', { mode });
  // Guarded rather than assumed: a worker with no clients attached is normal
  // (every tab closed while it finishes a background sync), and the mode is
  // worker state that stays correct whether or not anyone is listening.
  if (!self.clients || typeof self.clients.matchAll !== 'function') return;
  self.clients
    .matchAll({ includeUncontrolled: true })
    .then((clients) => {
      for (const client of clients) {
        client.postMessage({ type: 'network-mode', mode });
      }
    })
    .catch(() => {});
}

/**
 * Is this worker the one answering the page — activating or activated?
 *
 * False while it is installing or waiting beside an active worker, which is
 * when announcing a mode would speak for a worker that controls nothing.
 * Read from ``self.serviceWorker`` where the engine has it; elsewhere a
 * registration with a worker installing or waiting counts as "not sure",
 * and ``activate`` covers the announcement either way.
 *
 * @returns {boolean}
 */
function _isActiveWorker() {
  const me = self.serviceWorker;
  if (me && typeof me.state === 'string') {
    return me.state === 'activating' || me.state === 'activated';
  }
  const registration = self.registration;
  return !(registration && (registration.installing || registration.waiting));
}

/**
 * Tell every client the worker is in ``'auto'`` after it declined a persisted
 * latch, from ``activate``.
 *
 * The other half of the announcement in ``_hydrateNetworkMode``: a worker
 * that read the latch while installing kept quiet then, and becomes the
 * page's controller here. A page that heard the old worker's latch is still
 * showing Offline mode, and nothing else would clear it. Skipped when a page
 * has since pushed a mode of its own, which the worker is now in.
 *
 * @returns {Promise<void>}
 */
async function _announceDeclinedLatch() {
  await _hydrateNetworkMode();
  if (_latchDeclined && _networkMode === 'auto') _publishNetworkMode();
}

/**
 * SNOW-748: recover the USER's offline mode from the durable ``meta:app`` row
 * (key ``network.mode``) that ``pwa_offline.js`` writes on every mode change.
 *
 * ``_networkMode`` is module scope, so it lives exactly as long as the worker
 * does — and Chrome terminates an idle worker after about thirty seconds. The
 * restarted worker came back in ``'auto'``, resumed using the network, and
 * fired no event at all: the page's toggle went on reading "offline" while the
 * app was back on the wire, and nothing corrected either until the next page
 * load re-asserted the mode. Recovery cannot depend on a page being there to
 * push it, so the worker reads the row itself.
 *
 * Only ``'offline-forced'`` is restored. A persisted ``'offline'`` is an
 * auto-LATCH — the worker's own inference, drawn from three read-path timeouts
 * against a radio that may well have come back since. Restoring it would strand
 * the user offline on evidence that has already expired, with nothing to clear
 * it but a probe on a backoff that reaches five minutes; declining to restore
 * it costs a re-latch within about nine seconds if the radio really is still
 * dead, which is the cheap direction to be wrong in. A forced mode has no
 * evidence to expire: it is the user's standing instruction, and only the user
 * ends it. (A page that is open still re-asserts a persisted latch on boot, as
 * it always has — that path is unchanged.) Declining is announced, though: an
 * open page that heard the latch is told the worker is in ``'auto'`` now, or
 * it goes on showing Offline mode over a worker using the network.
 *
 * Memoised in ``_networkModeHydration`` so a burst of requests on a freshly
 * restarted worker costs one DB read rather than one per request, failures
 * included: a mode that could not be read is a mode this worker will not learn
 * by asking again, and the live page's boot re-assert is the recovery path.
 *
 * Fails safe to ``'auto'`` on any error — a missing ``meta:app`` store (a
 * worker-created DB has only ``queue:mutations``; see ``_openMutationsDb()``),
 * an absent row, a blocked open. Same defensive posture as
 * ``_currentPrincipal()``: the worker must never wedge itself offline over a
 * DB it could not read.
 *
 * @returns {Promise<void>}
 */
function _hydrateNetworkMode() {
  if (_networkModeHydration) return _networkModeHydration;
  _networkModeHydration = (async () => {
    let db;
    try {
      db = await _openMutationsDb();
      const meta = await _idbGetAll(db, 'meta:app');
      const row = meta.find((r) => r.key === NETWORK_MODE_KEY);
      // A live page's ``network-mode`` message is always authoritative over
      // this read, exactly as an explicit ``register-basemap-origins`` message
      // is over ``_hydrateBasemapOrigins``. The row is only as fresh as the
      // last write, so a user who pressed the toggle back to online while this
      // read was in flight must not be forced offline again by it.
      if (_networkModePushed) return;
      // ``_forceOffline`` rather than a bare assignment: recovering the mode
      // has to recover everything the mode means — no probe scheduled, no
      // download running down a connection the user has said not to spend —
      // and it publishes to every client, which is how an open page resyncs a
      // toggle still showing the pre-restart state.
      if (row && row.value === 'offline-forced') _forceOffline();
      // A persisted auto-latch is declined (see the docstring), and the
      // worker is in 'auto' from here on. An open page that heard the latch
      // still holds 'offline': its symbol struck through, its Offline mode
      // switch on, and its success path unable to clear either, because that
      // path only repaints a page that believes it is in 'auto'. Declining
      // silently left the page saying offline while the worker used the
      // network for every read. So the worker says what it is now, and the
      // page drops the latch it no longer has.
      //
      // Only on a row read back as 'offline'. A failed read lands in the
      // catch below and announces nothing: 'auto' there is a default, not a
      // finding, and announcing it would switch off a forced mode the worker
      // simply could not see.
      //
      // Only from the ACTIVE worker. A new worker installing beside it runs
      // this same read at evaluation, but it controls nothing yet, and the
      // worker that does may still be latched for good reason. Announcing
      // 'auto' from there tells the page the opposite of what its
      // controller is doing. ``activate`` announces it instead, once this
      // worker is the one answering the page (``_announceDeclinedLatch``).
      else if (row && row.value === 'offline') {
        _latchDeclined = true;
        if (_isActiveWorker()) _publishNetworkMode();
      }
    } catch (_err) {
      // Unreadable row, missing store, or a transient open failure: stay in
      // ``'auto'``. Read paths behave as they did before this ticket, and the
      // next page load re-asserts the persisted mode.
    } finally {
      // SNOW-852: set on EVERY exit, including the catch above. A failed
      // read leaves the worker in 'auto' by design (see the catch), and
      // that is a settled answer — leaving this false would put the fetch
      // handler on the intercepting path for the rest of the worker's life
      // over a DB it could not open once.
      _networkModeHydrated = true;
      if (db) {
        try {
          db.close();
        } catch (_e) {
          // Non-fatal.
        }
      }
    }
  })();
  return _networkModeHydration;
}

/**
 * Apply a ``network-mode`` message from a page, and answer the sender with the
 * mode the worker is actually in.
 *
 * Three sources send one: the user's own control (the network menu's
 * "Offline mode" row — the account menu's from SNOW-748 until SNOW-921), the mode persisted in ``meta:app`` being
 * re-asserted on boot, and
 * the page's ``online`` listener asking for an immediate probe rather than
 * waiting out the backoff. A page can also send no mode at all, which is a
 * pure query.
 *
 * ``'auto'`` unlatches directly instead of probing first: the caller is either
 * a user who can see they have signal or an ``online`` event, and in both
 * cases the next real read is a better probe than a synthetic one — it is
 * bounded, and if the route is still dead three of them re-latch within about
 * nine seconds.
 *
 * SNOW-748: three modes rather than two. ``'offline-forced'`` is the user's own
 * choice and goes to ``_forceOffline()``, which schedules no probe;
 * ``'offline'`` remains the auto-latch, and is only ever sent back by a page
 * re-asserting a persisted auto-latch on boot.
 *
 * SNOW-748: the reply AWAITS hydration, and that is not a tidiness point. A
 * message is one of the four reasons a worker wakes, and it touches no read
 * path — so a recycled worker asked for its mode answered from the unhydrated
 * ``'auto'`` default while the user's forced mode sat unread on disk. That
 * answer is acted on: ``pwa_offline.js`` treats any ``network-mode``
 * announcement as authoritative and repainted the toggle OFF, which is the
 * original bug arriving down a second route. Answering ``'auto'`` while a
 * forced mode is persisted and unread is the thing this must never do.
 *
 * The transition above still runs SYNCHRONOUSLY, before that await: a mode a
 * page actively pushed outranks a row read still in flight (see
 * ``_hydrateNetworkMode``), and the flag has to be set before anything yields
 * for that precedence to hold.
 *
 * @param {string} mode The mode asked for; anything unrecognised is a query.
 * @param {object|null} source The sending client, when there is one.
 * @returns {Promise<void>}
 */
async function _handleNetworkModeMessage(mode, source) {
  // Set only for the three known modes: an unrecognised value changes nothing
  // here, and must not suppress a hydration that would.
  if (['auto', 'offline', 'offline-forced'].includes(mode)) _networkModePushed = true;
  if (mode === 'offline') _latchOffline();
  if (mode === 'offline-forced') _forceOffline();
  if (mode === 'auto') _unlatchOffline();
  await _hydrateNetworkMode();
  // Answer the sender directly as well as broadcasting, so a page that has just
  // booted learns the mode even when nothing has changed and
  // ``_publishNetworkMode`` therefore had nothing to announce.
  source?.postMessage({ type: 'network-mode', mode: _networkMode });
}

// Started at script evaluation, deliberately, and deliberately NOT awaited
// here — a top-level await would delay the worker's own listeners registering.
//
// SNOW-748: kicking this off lazily from the first read path was not enough,
// and the gap it left reproduced the original bug exactly. A worker is woken
// for four reasons — ``fetch``, ``message``, ``push``, ``sync`` — and only the
// first consults a read path. A recycled worker asked for its mode by a page
// (a bare ``postMessage({type: 'network-mode'})``) therefore answered from the
// unhydrated ``'auto'`` default, and that answer is not inert: ``pwa_offline.js``
// acts on any ``network-mode`` announcement, so the worker's wrong answer
// repainted the user's toggle OFF. Starting the read at evaluation means every
// wake reason finds the memo already in flight, and every consumer awaits the
// same promise.
//
// ``activate`` is NOT the hook for this: it fires on install and update, not on
// the ordinary idle restart — which is the only case that loses the mode.
_hydrateNetworkMode();

/**
 * SNOW-484: stale-while-revalidate for the active basemap's cross-origin
 * requests (vector tiles, sprites, glyphs), against the dedicated
 * ``BASEMAP_CACHE`` rather than the shell's ``CACHE_VERSION`` cache.
 * Serves a cache hit immediately while refreshing it in the background;
 * on a cache miss it awaits the network so the very first fetch of a
 * tile still resolves.
 *
 * Only ``ok``, ``cors`` responses are cached. ``opaque`` responses (from
 * a ``no-cors`` request) are unreadable by design and would poison the
 * cache with content that can't be verified; a non-2xx response would
 * cache an error body as if it were a tile. Every origin here comes from
 * ``_basemapOrigins``, itself sourced from URLs MapLibre already fetches
 * cross-origin in default (``cors``) mode, so ``opaque`` is not expected
 * in practice — the type check is defence-in-depth, not a workaround for
 * an observed MapLibre behaviour.
 *
 * SNOW-521: on a ``BASEMAP_CACHE`` miss, also checks the pinned buckets
 * before falling to the network — a deliberate "Download basemap" run may
 * have already written this exact tile there. This path is READ-ONLY
 * against every pinned bucket: it never writes to or trims any of them
 * (that stays ``_warmCache``'s pinned path's job alone), so ordinary
 * browsing can neither grow nor evict a deliberate download. The
 * background revalidation fetch (``fetchPromise`` below) still only ever
 * writes/trims ``BASEMAP_CACHE``, even when the response actually served
 * came from a pinned bucket — an online revisit of a pinned tile
 * opportunistically promotes it into the passive cache too, which is the
 * existing SNOW-484 behaviour, unchanged.
 *
 * SNOW-586/613/722: the pinned search itself lives in
 * ``_searchPinnedBuckets()`` — every LIVE pinned bucket, in parallel, with
 * a re-enumeration retry on a miss. Extracted so the fetch listener's
 * read-only fallback can reach the same search; behaviour here is
 * unchanged.
 */
async function _basemapStaleWhileRevalidate(request) {
  // SNOW-846: one `req serve` line per return point below — see _debugServe.
  const startedAt = Date.now();
  const cache = await caches.open(BASEMAP_CACHE);
  const cached = await cache.match(request);
  if (cached) {
    // SNOW-742: revalidate AFTER the hit is in hand, not before it is looked
    // up. This call used to start its fetch on the function's first line, so
    // every tile — hits included — launched a request. Offline that meant
    // several hundred hanging revalidations holding connection slots, and the
    // requests that genuinely needed the network queued behind them; the
    // "sporadic" half of the reported failure was that queue draining as
    // sockets timed out one by one. Unawaited, so a hit still returns at cache
    // speed, and skipped entirely when there is nothing to revalidate against.
    if (await _shouldUseNetwork()) _revalidateBasemap(request, cache);
    _debugServe(request, 'basemap', 'passive', cached, startedAt);
    return cached;
  }
  // SNOW-586: BASEMAP_CACHE miss — check every live pinned bucket before
  // falling through to the network.
  const pinnedHit = await _searchPinnedBuckets(request);
  if (pinnedHit) {
    if (await _shouldUseNetwork()) _revalidateBasemap(request, cache);
    // The adjacent `pinned.search` line names WHICH bucket answered.
    _debugServe(request, 'basemap', 'pinned', pinnedHit, startedAt);
    return pinnedHit;
  }
  // SNOW-742: latched offline — every cache partition has missed and there is
  // no route to try, so answer now rather than burning a budget proving it.
  if (!(await _shouldUseNetwork())) {
    const latched = _synthesizedGatewayTimeout();
    _debugServe(request, 'basemap', 'timeout-504', latched, startedAt);
    return latched;
  }
  const fetchPromise = _boundedFetch(request, BASEMAP_FETCH_BUDGET_MS)
    .then(async (response) => {
      if (response && response.ok && response.type === 'cors') {
        await cache.put(request, response.clone()).catch(() => {});
        // SNOW-614: batched — this used to be a full keys() walk per tile.
        await _trimBasemapCacheEvery(cache);
      }
      return response;
    })
    .catch(() => null);
  // Cache miss (both partitions): fall through to the network. If that
  // also fails (e.g. offline and never previously cached), this
  // deliberately does NOT throw — the caller (_guardedRespond via the
  // fetch handler) still needs a Response, and a 504 here is more
  // informative than an unhandled rejection reaching the page as a raw
  // network error.
  const network = await fetchPromise;
  if (network) {
    _debugServe(request, 'basemap', 'network', network, startedAt);
    return network;
  }
  const timedOut = _synthesizedGatewayTimeout();
  _debugServe(request, 'basemap', 'timeout-504', timedOut, startedAt);
  return timedOut;
}

// ---------------------------------------------------------------------------
// Navigation principal partitioning (C1, docs/code-reviews/2026-08-03-js-review.md)
// ---------------------------------------------------------------------------
//
// ``_networkFirst`` used to write every 2xx same-origin navigation into the
// shell cache with nothing recording who it was rendered for. Sign-out
// purges neither the cache nor the session's trace in it, so the next
// offline navigation to the ``/account/`` hub replayed the previous user's
// rendered page — their email address included. ``Vary: Cookie`` cannot
// help: ``Cookie`` is a forbidden header name, invisible to the Cache
// API's Vary comparison, so the match succeeds whoever is signed in.
//
// Two independent guards, in the order they apply:
//
//   1. A response declaring ``Cache-Control: no-store`` is never written.
//      Cache Storage is not the HTTP cache and ``cache.put`` ignores the
//      header on its own, so this is an explicit check. It is what honours
//      a view that has opted out entirely — ``change_email_view``'s
//      ``@never_cache`` (apps/accounts/views.py), and
//      ``AdminSite.admin_view``, which already applies ``never_cache`` to
//      every Django admin view and which templates/admin/base_site.html
//      registers this same worker on. ``manage_view`` is not in that set
//      and relies on guard 2 instead.
//
//   2. Every cached navigation carries an ``X-SW-Principal`` header naming
//      the account its HTML was rendered for, and the offline read serves
//      an entry only when that stamp equals the principal signed in now.
//      This is the primary mechanism, not the backstop — guard 1 only
//      covers pages nothing needs offline.
//      Mirrors SNOW-493's partitioning of the overlay cache
//      (static/js/map_overlay_offline_cache.js) and SNOW-462's mutation-row
//      principal guard (``_selfDrainMutations`` below).
//
// The stamp is read out of the response's own
// ``<meta name="pwa-user-id">`` (public/base.html, populated by
// apps/accounts/context_processors.py) rather than out of IndexedDB. A
// worker has no ``window.pwaDb``, and the durable ``mutations.principal``
// row lags by one page load — it is written by the page's own
// ``_reconcilePrincipal()`` AFTER the navigation that carried the HTML has
// already been cached, so stamping from it would stamp a signed-in page
// with the previous session's principal. The response body is the only
// source that is right at write time.
//
// The read side has no such choice: ``mutations.principal`` is the one
// signal a worker has for "who is signed in now", and by read time it has
// settled. An entry whose stamp is missing (written before this fix, or a
// page with no meta tag at all, e.g. Django admin) never matches, so it is
// never served — the same fail-closed direction SNOW-493 takes for a
// principal-less favourites row.

const PRINCIPAL_HEADER = 'X-SW-Principal';

// Stamped for a response rendered for an anonymous visitor — the meta tag
// is present with an empty ``content``. A distinct literal rather than the
// empty string so the stamp is legible in devtools and can't be confused
// with an absent header.
const PRINCIPAL_ANONYMOUS = 'anonymous';

// Stamped when the response carries no ``pwa-user-id`` meta tag at all, so
// the worker cannot tell whose page it is. Never equal to any principal
// the read side can produce, which is what keeps such an entry out of the
// offline path.
const PRINCIPAL_UNKNOWN = 'unknown';

// Matches base.html's ``<meta name="pwa-user-id" content="…">``. Both
// quote styles are accepted so a djangofmt reflow of the attribute cannot
// silently turn every navigation into PRINCIPAL_UNKNOWN.
const PWA_USER_ID_META = /<meta\s+name=["']pwa-user-id["']\s+content=["']([^"']*)["']/i;

// SNOW-930: /offline/ is a PUBLIC page and is still principal-partitioned,
// which is deliberate and was not the first answer.
//
// The first cut exempted its path from `_principalMatches`, so one cached
// copy would serve every reader. That is wrong, and the review of #909
// caught why: `base.html` renders `pwa-user-id` on every page, so the
// cached document carries the principal it was rendered for, and page-side
// code reads it. `mutation_queue.js` runs on every public page and
// `_reconcilePrincipal()` trusts that meta — so serving account A's copy to
// account B on a shared browser would clear B's queued mutations AND
// rewrite `mutations.principal` to A, after which every mutation B made
// was stamped A and discarded at the next drain. Silent data loss, offline,
// on the one page a stuck reader is told to open.
//
// Removing the meta from that page does not fix it: an absent tag makes
// `_currentPrincipal()` answer `null`, which is a real value meaning
// ANONYMOUS, so the page would then clear a signed-in reader's queue
// instead. Making the copy genuinely identity-neutral means giving the
// page a way to say "do not reconcile against me" and teaching every
// reader of `pwa-user-id` to honour it — a wider change than the property
// it buys, and one that widens a surface built to protect queued writes.
//
// So the check is retained and the page is partitioned like any other. It
// costs a SECOND reader of the same browser their cached copy, and they
// fall through to `static/offline.html`, which carries its own inlined
// audit and reset for exactly that case. Everything else SNOW-930 exists
// for is unaffected: the page is public, it needs no login, and it is
// warmed into the shell for whoever is signed in when the worker
// activates.

/**
 * True when ``response`` declares ``Cache-Control: no-store``. Uses the
 * same token-split/trim/includes match as ``shouldPersist``'s
 * ``immutable`` check rather than a bare substring test, so a directive
 * that merely contains the word (``no-store-foo``) cannot match.
 *
 * @param {Response} response
 * @returns {boolean}
 */
function _isNoStore(response) {
  const header = (response.headers && response.headers.get('Cache-Control')) || '';
  return header
    .toLowerCase()
    .split(',')
    .map((token) => token.trim())
    .includes('no-store');
}

/**
 * The principal a navigation response was rendered for, read out of its
 * own ``pwa-user-id`` meta tag.
 *
 * @param {string} html
 * @returns {string} An account uuid, ``PRINCIPAL_ANONYMOUS``, or
 *   ``PRINCIPAL_UNKNOWN`` when the tag is absent.
 */
function _principalFromHtml(html) {
  const match = PWA_USER_ID_META.exec(html || '');
  if (!match) return PRINCIPAL_UNKNOWN;
  return match[1] === '' ? PRINCIPAL_ANONYMOUS : match[1];
}

/**
 * The principal signed in right now, read from the durable ``meta:app``
 * row (key ``mutations.principal``) the page maintains in
 * ``static/js/mutation_queue.js``'s ``_reconcilePrincipal()``. Same row
 * ``_selfDrainMutations()`` reads for its own SNOW-462 guard.
 *
 * Falls back to ``PRINCIPAL_ANONYMOUS`` whenever the row cannot be read —
 * a fresh worker-created DB has no ``meta:app`` store, and a browser with
 * IndexedDB unavailable has no row at all. That keeps the ordinary
 * anonymous offline experience intact (public pages stamp
 * ``PRINCIPAL_ANONYMOUS`` too, so they still match) while refusing to
 * serve any page rendered for a named account.
 *
 * @returns {Promise<string>}
 */
async function _currentPrincipal() {
  let db;
  try {
    db = await _openMutationsDb();
    const meta = await _idbGetAll(db, 'meta:app');
    const row = meta.find((r) => r.key === 'mutations.principal');
    if (!row || row.value === null || row.value === undefined || row.value === '') {
      return PRINCIPAL_ANONYMOUS;
    }
    return String(row.value);
  } catch (_err) {
    return PRINCIPAL_ANONYMOUS;
  } finally {
    if (db) {
      try {
        db.close();
      } catch (_e) {
        // Non-fatal.
      }
    }
  }
}

/**
 * SNOW-1760: delete every answer kept for one account, once it has gone from
 * the device. The read side already refuses them to anyone else; a shared
 * phone should not hold them at all.
 *
 * The basemap caches are left alone: they hold public tiles, unstamped, by
 * the thousand.
 *
 * @param {string} principal
 * @returns {Promise<void>}
 */
async function _forgetPrincipal(principal) {
  // The two that are not an account name everyone.
  if (principal === PRINCIPAL_ANONYMOUS || principal === PRINCIPAL_UNKNOWN) return;
  for (const name of await caches.keys()) {
    if (name === BASEMAP_CACHE || name.startsWith(BASEMAP_PINNED_CACHE_PREFIX)) continue;
    const cache = await caches.open(name);
    for (const request of await cache.keys()) {
      const held = await cache.match(request, { ignoreVary: true });
      if (held && _principalMatches(held, principal)) {
        await cache.delete(request, { ignoreVary: true });
      }
    }
  }
}

/**
 * Rebuild ``response`` with its ``X-SW-Principal`` stamp, ready for
 * ``cache.put``. Cached ``Response`` objects have immutable headers, so
 * the only way to add one is to build a new ``Response`` around the same
 * body/status/headers — the same construction ``_stampCacheHit()`` uses.
 *
 * @param {Response} response
 * @param {string} principal
 * @returns {Response}
 */
function _stampPrincipal(response, principal) {
  const headers = new Headers(response.headers);
  headers.set(PRINCIPAL_HEADER, principal);
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers,
  });
}

/**
 * True when a cached navigation may be served to ``current``. An entry
 * with no stamp, or one stamped ``PRINCIPAL_UNKNOWN``, never matches.
 *
 * @param {Response} cached
 * @param {string} current
 * @returns {boolean}
 */
function _principalMatches(cached, current) {
  const stamped = cached.headers.get(PRINCIPAL_HEADER);
  if (!stamped || stamped === PRINCIPAL_UNKNOWN) return false;
  return stamped === current;
}

/**
 * The principal signed in now, or ``null`` when nobody is (SNOW-965).
 *
 * ``_currentPrincipal`` answers ``PRINCIPAL_ANONYMOUS`` for a signed-out
 * reader AND for a row it cannot read, which is right for a navigation —
 * a public page is stamped anonymous too, so it still matches. Private
 * JSON has no anonymous form: a trip's route answers a signed-out request
 * with a 403, so an anonymous stamp could only ever be a misattribution.
 * Both "nobody" answers become ``null`` here, and a ``null`` principal
 * neither writes nor reads a private entry.
 *
 * @returns {Promise<string|null>}
 */
async function _signedInPrincipal() {
  const current = await _currentPrincipal();
  if (!current || current === PRINCIPAL_ANONYMOUS || current === PRINCIPAL_UNKNOWN) {
    return null;
  }
  return current;
}

// SNOW-965: the header a private JSON answer names its viewer in —
// ``apps.accounts.identity.PRINCIPAL_RESPONSE_HEADER``, the same value the
// page's ``pwa-user-id`` meta carries. The other copy of this literal.
const RESPONSE_PRINCIPAL_HEADER = 'X-Snowdesk-Principal';

/**
 * The principal a private JSON answer may be kept for, or ``null``
 * (SNOW-965).
 *
 * The response names the viewer it was rendered for
 * (``RESPONSE_PRINCIPAL_HEADER``), exactly as a page names its viewer in
 * its ``pwa-user-id`` meta — so the stamp comes from the answer itself,
 * never from a principal read asynchronously that an account swap could
 * have left behind. It is kept only when that name ALSO equals the
 * principal signed in on this device now: a missing header, an empty one,
 * or one that disagrees means nobody can be sure whose copy it is, and the
 * answer is not kept at all.
 *
 * @param {Response} response
 * @returns {Promise<string|null>}
 */
async function _attestedPrincipal(response) {
  const attested = (response.headers && response.headers.get(RESPONSE_PRINCIPAL_HEADER)) || '';
  if (!attested) return null;
  const current = await _signedInPrincipal();
  return current && current === attested ? attested : null;
}

/**
 * Network-first for a participant's own JSON — a trip's route (SNOW-965).
 *
 * The route is what a downloaded area carries for a trip inside it, and
 * it is per-person: ``/trips/<uuid>/route.geojson`` answers only someone
 * on the trip. So it is cached the way a navigation is — stamped with the
 * principal it was rendered for, served offline only to that principal.
 * A navigation names its viewer in its ``pwa-user-id`` meta; this JSON
 * names it in a response header, from the same server-side identity
 * (``_attestedPrincipal``). The copy is kept only when that header is
 * present AND agrees with ``mutations.principal``, so an account swap the
 * page has not reconciled yet can never stamp one account's route with
 * another's name — it simply is not kept.
 *
 * Online, a ``basic``, ok, non-``no-store``, attested answer is kept; a 403 or 404
 * DROPS any copy, because it is the server saying this reader is no
 * longer on the trip, and an offline read must not keep drawing a route
 * they have left. Offline — or when the fetch fails or runs out of budget
 * — the cached copy is served only when its stamp matches; anything else
 * is the synthesized 504 every read path answers with.
 *
 * @param {Request} request
 * @returns {Promise<Response>}
 */
async function _privateJsonNetworkFirst(request) {
  const startedAt = Date.now();
  const cache = await _openShellCache();
  const fromCache = async () => {
    const principal = await _signedInPrincipal();
    const cached = principal ? await cache.match(request) : null;
    if (cached && _principalMatches(cached, principal)) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'private-json', 'shell', hit, startedAt);
      return hit;
    }
    const miss = _synthesizedGatewayTimeout();
    _debugServe(request, 'private-json', 'timeout-504', miss, startedAt);
    return miss;
  };
  if (!(await _shouldUseNetwork())) return fromCache();
  let response;
  try {
    response = await _boundedFetch(request, SHELL_FETCH_BUDGET_MS);
  } catch (_err) {
    return fromCache();
  }
  if (response && response.ok && response.type === 'basic' && !_isNoStore(response)) {
    // Cloned now, while the body is unread: the page consumes the
    // original as soon as this returns.
    const toStore = response.clone();
    _attestedPrincipal(toStore)
      .then((principal) => {
        if (principal) return cache.put(request, _stampPrincipal(toStore, principal));
        return undefined;
      })
      .catch(() => {});
  } else if (response && (response.status === 403 || response.status === 404)) {
    cache.delete(request).catch(() => {});
  }
  _debugServe(request, 'private-json', 'network', response, startedAt);
  return response;
}

/**
 * Network-first for a public weather sheet (SNOW-965).
 *
 * Every area download has warmed the weather sheets inside it since
 * SNOW-924, and none was ever served offline: the sheet was classified
 * ``'network'``, a branch that never reads a cache. This is the read.
 *
 * Public, so unstamped. Online, an ok answer is kept under its own url.
 * Offline, the EXACT url only — never the query-less entry. The sheet's
 * body names its day relatively ("Today", from its dated eyebrow) and
 * carries no date of its own on the day it was rendered, so a sheet
 * warmed yesterday served for today would claim to be today's forecast.
 * The download warms the url the map asks for on the day it runs
 * (``?date=<today>``, ``weatherDetailURL`` in basemap_download_core.js),
 * which is what makes the exact match land.
 *
 * @param {Request} request
 * @returns {Promise<Response>}
 */
async function _publicJsonNetworkFirst(request) {
  const startedAt = Date.now();
  const cache = await _openShellCache();
  const fromCache = async () => {
    const cached = await cache.match(request);
    if (cached) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'public-json', 'shell', hit, startedAt);
      return hit;
    }
    const miss = _synthesizedGatewayTimeout();
    _debugServe(request, 'public-json', 'timeout-504', miss, startedAt);
    return miss;
  };
  if (!(await _shouldUseNetwork())) return fromCache();
  let response;
  try {
    response = await _boundedFetch(request, SHELL_FETCH_BUDGET_MS);
  } catch (_err) {
    return fromCache();
  }
  if (response && response.ok && response.type === 'basic' && !_isNoStore(response)) {
    cache.put(request, response.clone()).catch(() => {});
  }
  _debugServe(request, 'public-json', 'network', response, startedAt);
  return response;
}

/**
 * Network-first for the danger ratings feeds (SNOW-1704).
 *
 * Online, the server's answer is returned and kept under its exact url,
 * unless it holds nothing for its day (``_ratingsAnswerLacksItsDay``), when
 * the page still gets it and the stored entry stays as it was. Offline,
 * on a 5xx, or when the fetch fails or runs past ``SHELL_FETCH_BUDGET_MS``,
 * the stored
 * entry, stamped ``X-SW-Cache: hit``, or the synthesised 504 — the same
 * offline answers ``_staleWhileRevalidate`` gave these feeds before.
 *
 * @param {Request} request
 * @returns {Promise<Response>}
 */
async function _ratingsNetworkFirst(request) {
  const startedAt = Date.now();
  const cache = await _openShellCache();
  const fromCache = async () => {
    const cached = await cache.match(request);
    if (cached) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'ratings', 'shell', hit, startedAt);
      return hit;
    }
    const miss = _synthesizedGatewayTimeout();
    _debugServe(request, 'ratings', 'timeout-504', miss, startedAt);
    return miss;
  };
  if (!(await _shouldUseNetwork())) return fromCache();
  let response;
  try {
    response = await _boundedFetch(request, SHELL_FETCH_BUDGET_MS);
  } catch (_err) {
    return fromCache();
  }
  if (!response) return fromCache();
  // A server error is an outage, not an answer: a stored copy beats it, as
  // it did under stale-while-revalidate. With none, the error goes through.
  if (response.status >= 500) {
    const cached = await cache.match(request);
    if (cached) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'ratings', 'shell', hit, startedAt);
      return hit;
    }
  }
  if (response.ok && response.type === 'basic' && !_isNoStore(response)) {
    // Both clones now, while the body is unread (SNOW-902's rule).
    const toStore = response.clone();
    const toRead = response.clone();
    const url = new URL(request.url);
    _ratingsAnswerLacksItsDay(url, toRead)
      .then((lacks) => {
        if (!lacks) return cache.put(request, toStore);
        return undefined;
      })
      .catch(() => {});
  }
  _debugServe(request, 'ratings', 'network', response, startedAt);
  return response;
}

/**
 * The key a region sheet is kept under: its path and ``d``, nothing else
 * (SNOW-1312).
 *
 * The sheet adds ``r=`` — the reports cache-buster SNOW-1295 stamps into
 * the url when the reader files or removes a report — so the url it asks
 * with changes after any report, while the body it wants (that region on
 * that day) does not. Keyed on the full url, a sheet warmed by a download
 * would never be found again by a reader who has filed a report. ``d`` is
 * REQUIRED: an undated sheet means "today", and the worker does not know
 * which day that was when the entry was written, so it is never kept or
 * answered offline.
 *
 * This normalisation is the region sheet's alone. The weather sheet keeps
 * its exact-url match (``_publicJsonNetworkFirst``), because its body
 * names its day relatively.
 *
 * @param {URL} url
 * @returns {string|null} ``origin + path + '?d=' + day``, or ``null``.
 */
function _publicPartialKey(url) {
  // Exactly one `d`: the worker would read the first and Django the last,
  // so a doubled one could store one day's body under another day's key.
  const days = url.searchParams.getAll('d');
  if (days.length !== 1) return null;
  const day = days[0];
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return null;
  return url.origin + url.pathname + '?d=' + day;
}

/**
 * The synthesized 504 for a region sheet the device does not hold
 * (SNOW-1312): ``_synthesizedGatewayTimeout`` plus ``X-SW-Offline-Miss``,
 * so the sheet can tell "this day was not downloaded" apart from any
 * other failure.
 *
 * @returns {Response}
 */
function _offlineMissResponse() {
  return new Response('', {
    status: 504,
    statusText: 'Gateway Timeout',
    headers: { 'X-SW-Cache': 'miss', [OFFLINE_MISS_HEADER]: '1' },
  });
}

/**
 * What a region or place sheet gets when no copy is saved for its key.
 *
 * ``expired`` is true when the network WAS tried and ran out of budget: the
 * device is online as far as anyone knows, and the server (or the route to
 * it) was slow. That is the plain ``_synthesizedGatewayTimeout``, with no
 * ``X-SW-Offline-Miss``, so the sheet says it could not load and offers a
 * retry rather than "this day isn't downloaded" (21 Dec 2026: a St. Moritz
 * sheet cut at 4,980 ms on a busy server said exactly that, online). Not
 * tried — an offline mode, or no interface — or refused, it is
 * ``_offlineMissResponse``.
 *
 * @param {boolean} expired
 * @returns {Response}
 */
function _partialMissResponse(expired) {
  return expired ? _synthesizedGatewayTimeout() : _offlineMissResponse();
}

/**
 * Network-first for the map's region sheet (SNOW-1312).
 *
 * The sheet a downloaded region opens offline. Every area download warms
 * it for the area's regions on today and each forward day
 * (``areaContentURLs`` in basemap_download_core.js); until this ticket it
 * was classified ``'network'``, so a region tapped offline said its
 * details were unavailable over a device that could have held them.
 *
 * SNOW-1318: a resort's place sheet takes this path too — warmed per
 * resort and forward day, keyed the same, and public because its body
 * reads no ``request.user`` at all (the Save star is painted on the
 * device). What follows about the reader is the region sheet's.
 *
 * Public, so unstamped: the body names nothing about the reader, and is
 * the same for every reader (SNOW-1317). "On the ground"'s call to report
 * carries both its forms, a report button and a sign-in link, and the
 * sheet's ``data-reader`` — rendered with the map page, which is the
 * reader's own — shows the matching one by a CSS rule, so a copy saved
 * under one account shows whoever opens it their own call.
 * ``tests/map/test_region_sheet.py``'s ``TestOfflineCopy`` holds the
 * body to being byte-identical across readers. It is rendered in the
 * reader's language and kept in the one it was saved in. Accepted limit: a
 * signed-in user with no Account (``pwa-user-id`` ``""``, an operator made
 * by ``createsuperuser``) shares the anonymous partition offline, so may be
 * served the signed-out map page and see "Sign in to report".
 *
 * Online, an ok, ``basic``, non-``no-store`` answer is kept under
 * ``_publicPartialKey`` — path and ``d`` — and anything else (a 400 for a
 * bad date, a 404 for an unknown region, a 5xx) is passed through and
 * never kept. Offline, or when the fetch fails or runs out of budget, the
 * kept entry for that key is served; a miss is ``_partialMissResponse``:
 * the offline-miss 504, except after a budget expiry online.
 *
 * @param {Request} request
 * @returns {Promise<Response>}
 */
async function _publicPartialNetworkFirst(request) {
  const startedAt = Date.now();
  const key = _publicPartialKey(new URL(request.url));
  const cache = await _openShellCache();
  const fromCache = async (expired) => {
    // `ignoreVary`: the entry is keyed on a bare url, and the sheet's own
    // request carries `HX-Request`, which a `Vary` on the answer could
    // otherwise hold against it.
    const cached = key ? await cache.match(key, { ignoreVary: true }) : null;
    if (cached) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'public-partial', 'shell', hit, startedAt);
      return hit;
    }
    const miss = _partialMissResponse(expired);
    _debugServe(request, 'public-partial', 'timeout-504', miss, startedAt);
    return miss;
  };
  if (!(await _shouldUseNetwork())) return fromCache(false);
  let response;
  try {
    response = await _boundedFetch(request, SHELL_FETCH_BUDGET_MS);
  } catch (err) {
    return fromCache(!!(err && err.budgetExpired));
  }
  if (key && response && response.ok && response.type === 'basic' && !_isNoStore(response)) {
    cache.put(key, response.clone()).catch(() => {});
  }
  _debugServe(request, 'public-partial', 'network', response, startedAt);
  return response;
}

/**
 * Delete every entry kept for ``url``'s path, whatever its day
 * (SNOW-1313).
 *
 * A pin's sheet is kept once per day it was read on. A 403 or 404 for one
 * day is the server saying the pin is no longer this reader's on any day,
 * so every day's copy goes, not just the one asked for.
 *
 * @param {Cache} cache
 * @param {URL} url
 * @returns {Promise<void>}
 */
async function _dropPathEntries(cache, url) {
  const requests = await cache.keys();
  for (const kept of requests) {
    let keptUrl = null;
    try {
      keptUrl = new URL(kept.url);
    } catch (_err) {
      keptUrl = null;
    }
    if (keptUrl && keptUrl.origin === url.origin && keptUrl.pathname === url.pathname) {
      await cache.delete(kept);
    }
  }
}

/**
 * Network-first for a saved pin's place sheet (SNOW-1313).
 *
 * The sheet a downloaded pin opens offline. Every area download warms it
 * for each pin inside the box on the download's day (``areaItemURLs`` in
 * basemap_download_core.js); until this ticket it was classified
 * ``'network'`` and answered ``no-store``, so a pin tapped offline showed
 * only its name and when it was saved.
 *
 * The region sheet's key — path and ``d`` (``_publicPartialKey``) — so an
 * undated or another day's request never finds it, and a trip route's
 * principal rule: the answer names its viewer (``X-Snowdesk-Principal``,
 * ``_attestedPrincipal``) and is kept, stamped, only when that is who is
 * signed in on the device now; offline it is served only when the stamp
 * matches. A 403 or 404 online DROPS the kept copy — the pin was deleted,
 * or is no longer this reader's — every day's copy of it
 * (``_dropPathEntries``). Anything else offline is the region
 * sheet's offline-miss 504, which the sheet answers with its name and
 * saved time and the "not downloaded" line.
 *
 * @param {Request} request
 * @returns {Promise<Response>}
 */
async function _privatePartialNetworkFirst(request) {
  const startedAt = Date.now();
  const key = _publicPartialKey(new URL(request.url));
  const cache = await _openShellCache();
  const fromCache = async (expired) => {
    const principal = await _signedInPrincipal();
    // `ignoreVary`, as for the region sheet: the entry is keyed on a bare
    // url and the sheet's request carries `HX-Request`.
    const cached = key && principal ? await cache.match(key, { ignoreVary: true }) : null;
    if (cached && _principalMatches(cached, principal)) {
      const hit = _stampCacheHit(cached);
      _debugServe(request, 'private-partial', 'shell', hit, startedAt);
      return hit;
    }
    const miss = _partialMissResponse(expired);
    _debugServe(request, 'private-partial', 'timeout-504', miss, startedAt);
    return miss;
  };
  if (!(await _shouldUseNetwork())) return fromCache(false);
  let response;
  try {
    response = await _boundedFetch(request, SHELL_FETCH_BUDGET_MS);
  } catch (err) {
    return fromCache(!!(err && err.budgetExpired));
  }
  if (key && response && response.ok && response.type === 'basic' && !_isNoStore(response)) {
    // Cloned now, while the body is unread: the sheet consumes the
    // original as soon as this returns.
    const toStore = response.clone();
    _attestedPrincipal(toStore)
      .then((principal) => {
        if (principal) return cache.put(key, _stampPrincipal(toStore, principal));
        return undefined;
      })
      .catch(() => {});
  } else if (response && (response.status === 403 || response.status === 404)) {
    _dropPathEntries(cache, new URL(request.url)).catch(() => {});
  }
  _debugServe(request, 'private-partial', 'network', response, startedAt);
  return response;
}

/**
 * True when ``response`` is page HTML rather than data (SNOW-624).
 *
 * The discriminator for "would `_networkFirst` have cached this, and so
 * does the offline read expect a principal stamp on it?". Matches on the
 * media type alone, ignoring any ``; charset=…`` parameter.
 *
 * @param {Response} response
 * @returns {boolean}
 */
function _isHtmlResponse(response) {
  const type = (response.headers && response.headers.get('Content-Type')) || '';
  return type.split(';')[0].trim().toLowerCase() === 'text/html';
}

/**
 * The same-origin scripts and stylesheets ``html`` asks for (SNOW-912).
 *
 * Deduplicated, absolute, and capped at ``SHELL_SUBRESOURCE_LIMIT``.
 * Cross-origin entries are dropped rather than fetched: they are somebody
 * else's cache policy, they answer opaquely, and the shell cache is
 * same-origin by contract.
 *
 * @param {string} html
 * @returns {string[]}
 */
function _shellSubresources(html) {
  return _sameOriginMatches(html, SHELL_SUBRESOURCE_PATTERN, SHELL_SUBRESOURCE_LIMIT);
}

/**
 * The same-origin images ``html`` draws with ``<img src>`` — a sheet's
 * weather icons. See ``PAGE_IMAGE_PATTERN``.
 *
 * Deduplicated, absolute and capped at ``PAGE_IMAGE_LIMIT``, on the same
 * terms as ``_shellSubresources``.
 *
 * @param {string} html
 * @returns {string[]}
 */
function _pageImages(html) {
  return _sameOriginMatches(html, PAGE_IMAGE_PATTERN, PAGE_IMAGE_LIMIT);
}

/**
 * The HTML a cached response renders, if it is one that can draw images:
 * an HTML page or fragment, or a weather sheet's ``{"html": …}`` JSON.
 *
 * Any other JSON is a feed (ratings, outlines, routes) and names no
 * artwork, so it is not read — some of those bodies run to megabytes, and
 * the carry walks every entry. Never throws; an unreadable body is ``''``.
 *
 * @param {URL} url
 * @param {Response} response
 * @returns {Promise<string>}
 */
async function _drawnHtml(url, response) {
  try {
    if (_isHtmlResponse(response)) return await response.clone().text();
    if (!WEATHER_DETAIL_PATH.test(url.pathname)) return '';
    const body = JSON.parse(await response.clone().text());
    return body && typeof body.html === 'string' ? body.html : '';
  } catch (_err) {
    return '';
  }
}

/**
 * Every same-origin url ``pattern``'s first group captures in ``html``.
 *
 * @param {string} html
 * @param {RegExp} pattern
 * @param {number} limit
 * @returns {string[]}
 */
function _sameOriginMatches(html, pattern, limit) {
  const urls = [];
  const seen = new Set();
  // A fresh RegExp rather than the shared literal: a /g regex carries
  // ``lastIndex`` between calls, so reusing the constant would make the
  // second page warmed in a worker's life start matching halfway down its
  // own HTML.
  const regex = new RegExp(pattern.source, 'gi');
  let match = regex.exec(html);
  while (match && urls.length < limit) {
    let url = null;
    try {
      url = new URL(match[1], self.location.origin);
    } catch (_err) {
      url = null;
    }
    if (url && url.origin === self.location.origin) {
      const absolute = url.toString();
      if (!seen.has(absolute)) {
        seen.add(absolute);
        urls.push(absolute);
      }
    }
    match = regex.exec(html);
  }
  return urls;
}

/**
 * The day a page will open on — its ``#season-scrubber``'s ``data-today``
 * (SNOW-912).
 *
 * Server-rendered per request, so a cached page carries the day it was
 * FETCHED on, for as long as it sits there. That is the day its boot will
 * put in the ratings URL, whatever today's date turns out to be when
 * somebody opens it.
 *
 * ``offline_audit_core.js``'s ``pageDay`` reads the same attribute the same
 * way, and ``tests/js/test_sw.js`` holds the two to identical answers — the
 * report must verify the feed the warm actually fetches.
 *
 * @param {string} html
 * @returns {string|null} ``YYYY-MM-DD``, or null where no readable
 *   attribute is present.
 */
function _shellPageDay(html) {
  if (typeof html !== 'string' || !html) return null;
  let match = /id=["']season-scrubber["'][^>]*?data-today=["'](\d{4}-\d{2}-\d{2})["']/i.exec(
    html,
  );
  if (match) return match[1];
  match = /data-today=["'](\d{4}-\d{2}-\d{2})["'][^>]*?id=["']season-scrubber["']/i.exec(
    html,
  );
  return match ? match[1] : null;
}

/**
 * The feeds a warmed map page's cold open will ask the cache for
 * (SNOW-912).
 *
 * The country is the one ``map.js`` hard-codes in both boot legs; a grep
 * for this constant finds every side of it.
 *
 *   fetch(REGIONS_URL + '?country=ch')
 *   fetch(RATINGS_URL + '?d=' + readDisplayDate() + '&country=ch')
 *   fetch(RATING_SUBDIVISIONS_URL + '?d=' + readDisplayDate() + '&country=ch')
 *
 * plus the undated season payload ``ensureRatingsCached`` fetches on the
 * same load, which is what the scrubber and the timelapse read — warming
 * the day and leaving the scrubber blank would fix a row the report can
 * see and leave the user tripping over one it cannot.
 *
 * Deliberately NOT the whole of ``COUNTRY_FEED_PATHS``: the boundary tiers
 * (major/sub-regions) and ``/api/resorts.geojson`` are loaded by paths this
 * warm is not standing in for, and widening a repair is how a repair
 * becomes a second thing to reason about.
 *
 * @param {string} html
 * @returns {string[]} Absolute URLs, most consequential first.
 */
function _shellBootFeeds(html) {
  const feeds = [
    `${self.location.origin}/api/regions.geojson?country=${BOOT_FEED_COUNTRY}`,
    `${self.location.origin}/api/ratings/?country=${BOOT_FEED_COUNTRY}`,
    // SNOW-1529: the sub-levels' season payload, which the scrubber's
    // repaint reads as the ratings' is.
    `${self.location.origin}/api/rating-subdivisions/?country=${BOOT_FEED_COUNTRY}`,
  ];
  const day = _shellPageDay(html);
  // No day means the boot has none either — `readDisplayDate()` returns
  // null and the map paints nothing whatever is cached, so there is no
  // dated feed worth fetching.
  if (day) {
    feeds.unshift(
      `${self.location.origin}/api/ratings/?d=${day}&country=${BOOT_FEED_COUNTRY}`,
      // SNOW-1529: the boot's own sub-level leg for that day.
      `${self.location.origin}/api/rating-subdivisions/?d=${day}&country=${BOOT_FEED_COUNTRY}`,
    );
  }
  return feeds;
}

/**
 * Warm the feeds that page will ask for, alongside the page itself
 * (SNOW-912).
 *
 * The invariant this exists to hold: **a cached page and the feeds its own
 * boot will ask for are cached together, or the map opens grey.**
 *
 * ``activate`` deletes every feed along with the rest of the old shell, and
 * the first cut of this re-warm put the PAGE back and nothing else — which
 * would have drawn a map with no danger ratings and no region outlines on
 * every deploy. The page and its feeds have to move as one unit, because
 * the page names the day and the day names the feed.
 *
 * The same hole opens without a deploy: a flaky connection can land the
 * navigation (``_networkFirst`` caches it) and lose the feed fetches that
 * follow, leaving a page dated ahead of anything stored. Warming here
 * closes that too, on the next activation or the next press of the audit
 * panel's Save control.
 *
 * Failures are swallowed, one at a time: a feed that does not land is a row
 * the report will show as No, which is the honest outcome and not a reason
 * to fail the page's own warm.
 *
 * @param {string} html
 * @param {Cache} cache The open shell cache.
 * @returns {Promise<number>} Bytes written.
 */
async function _warmShellFeeds(html, cache) {
  const feeds = _shellBootFeeds(html);
  let bytes = 0;
  let written = 0;
  await _warmCacheRunPool(feeds, WARM_CACHE_CONCURRENCY, async (url) => {
    try {
      // Skipped when already held, like the subresources — with one
      // difference worth naming: a feed's content CAN change under a URL a
      // hashed asset's cannot. That is `_staleWhileRevalidate`'s job on the
      // next online open, not this one's; this warm exists to put back what
      // an activation deleted, and there is nothing to skip on that path.
      if (await cache.match(url)) return;
      const response = await _boundedFetch(url, SHELL_FETCH_BUDGET_MS);
      if (!response || !response.ok || response.type !== 'basic') return;
      // SNOW-1704: a day's ratings fetched before its bulletin is out.
      if (await _ratingsAnswerLacksItsDay(new URL(url), response.clone())) return;
      await cache.put(url, response.clone());
      written += 1;
      bytes += await _warmCacheResponseBytes(response);
    } catch (_err) {
      // Best-effort, per the docstring.
    }
  });
  _debugLog('shell.feeds', { asked: feeds.length, written, bytes });
  return bytes;
}

/**
 * Fetch whatever ``html`` needs and this cache does not already hold
 * (SNOW-912), returning the bytes written.
 *
 * Cache-checked first, and that is the load-bearing half rather than an
 * optimisation: on any device that has simply opened the app, every one
 * of these is already there from ``_staleWhileRevalidate``, and the run
 * costs one ``match`` per entry and no network at all. The fetches happen
 * on the one occasion they are the point — the generation after a deploy,
 * where the cache is empty because ``activate`` emptied it.
 *
 * Every failure is swallowed. The page itself is the unit of work; a
 * missing stylesheet is a page that looks wrong, which the audit reports
 * as its own row, and neither is worth failing the warm over.
 *
 * @param {string} html
 * @param {Cache} cache The open shell cache.
 * @returns {Promise<number>} Bytes written.
 */
async function _warmShellSubresources(html, cache) {
  return _warmSameOrigin(_shellSubresources(html), cache, 'shell.subresources');
}

/**
 * Fetch the images a warmed sheet draws and this cache does not already
 * hold (``_pageImages``), returning the bytes written.
 *
 * Best-effort on the same terms as ``_warmShellSubresources``: the sheet is
 * the unit of work, and an icon that fails to land is a blank cell, not a
 * sheet that cannot open. Every sheet in an area names the same handful of
 * icons, so after the first sheet this is a ``match`` per icon and no
 * network.
 *
 * @param {string} html
 * @param {Cache} cache The open shell cache.
 * @returns {Promise<number>} Bytes written.
 */
async function _warmPageImages(html, cache) {
  return _warmSameOrigin(_pageImages(html), cache, 'page.images');
}

/**
 * Fetch each of ``urls`` this cache does not already hold, swallowing every
 * failure, and log one ``logKey`` line for the run.
 *
 * @param {string[]} urls Absolute same-origin urls.
 * @param {Cache} cache The open shell cache.
 * @param {string} logKey The debug-log event name.
 * @returns {Promise<number>} Bytes written.
 */
async function _warmSameOrigin(urls, cache, logKey) {
  if (urls.length === 0) return 0;
  let bytes = 0;
  let written = 0;
  await _warmCacheRunPool(urls, WARM_CACHE_CONCURRENCY, async (url) => {
    try {
      if (await cache.match(url)) return;
      const response = await _boundedFetch(url, SHELL_FETCH_BUDGET_MS);
      if (!response || !response.ok || response.type !== 'basic') return;
      // SNOW-1704: a day's ratings fetched before its bulletin is out.
      if (await _ratingsAnswerLacksItsDay(new URL(url), response.clone())) return;
      await cache.put(url, response.clone());
      written += 1;
      bytes += await _warmCacheResponseBytes(response);
    } catch (_err) {
      // Best-effort, per the docstring.
    }
  });
  _debugLog(logKey, { asked: urls.length, written, bytes });
  return bytes;
}

/**
 * Put the map page back in the shell cache after an activation emptied it
 * (SNOW-912).
 *
 * Runs inside ``activate``'s ``waitUntil``, after ``clients.claim()``, so
 * a tab reloading onto the new worker is never held up by it. Bounded by
 * the same offline mode every other network path in this file consults:
 * a device the user has switched to offline, or one that has latched
 * there, spends nothing here — the shell is re-warmed on the next
 * activation, or by the audit panel's own Save control, whichever comes
 * first.
 *
 * Never throws: an activation that fails leaves the device with no worker
 * at all, and this is a convenience, not a precondition. And it stops
 * waiting after ``SHELL_REWARM_BUDGET_MS`` — see that constant for why the
 * bound is here rather than on ``_warmCache``'s own fetches.
 *
 * @returns {Promise<void>}
 */
async function _rewarmShell() {
  try {
    if (!(await _shouldUseNetwork())) {
      _debugLog('shell.rewarm', { result: 'skipped-offline' });
      return;
    }
    // SNOW-930: every shell page, in one warm. `_warmCache` walks the list
    // and pulls each page's own subresources in behind it, deduplicating
    // against what it has already written — `/offline/` shares base.html
    // with the map page, so most of the second page's list is already
    // there by the time it is reached.
    const result = await Promise.race([
      _warmCache(SHELL_PAGES),
      new Promise((resolve) => setTimeout(() => resolve(null), SHELL_REWARM_BUDGET_MS)),
    ]);
    if (!result) {
      _debugLog('shell.rewarm', { result: 'still-running' });
      return;
    }
    _debugLog('shell.rewarm', {
      ok: result.ok,
      failed: result.failed,
      bytes: result.bytes,
    });
  } catch (_err) {
    // Best-effort, per the docstring.
  }
}

// ---------------------------------------------------------------------------
// SNOW-1311 — an update carries your downloaded content across
// ---------------------------------------------------------------------------
//
// Every deploy changes ``CACHE_VERSION``, and ``activate`` reaps every older
// ``snowdesk-shell-*`` cache. That cache is where ``_warmCache`` writes every
// same-origin url an area download saved — bulletin pages, weather sheets,
// trip routes, feeds — and every read path opens ``CACHE_VERSION`` only. So
// until this carry a silent update wiped a user's downloaded conditions,
// typically the night before they lost signal. Full rationale:
// docs/decisions/an-update-carries-your-downloaded-content-across.md.

/**
 * The time ``response`` says it was generated, from its ``Date`` header
 * (SNOW-1311).
 *
 * The carry's tie-breaker when more than one old shell cache holds a url:
 * the newest copy wins, never whichever cache ``caches.keys()`` happened to
 * list first. A missing or unparseable header is ``-Infinity``, so it loses
 * to any copy that names a time.
 *
 * @param {Response} response
 * @returns {number} Epoch milliseconds, or ``-Infinity``.
 */
function _carryResponseDate(response) {
  const header = (response && response.headers && response.headers.get('Date')) || '';
  const parsed = header ? Date.parse(header) : NaN;
  return Number.isFinite(parsed) ? parsed : -Infinity;
}

/**
 * Best-effort size of a carried response, from ``Content-Length`` alone
 * (SNOW-1311).
 *
 * Read before the ``put`` consumes the body, and deliberately never by
 * reading the body: the figure is a debug-log and telemetry nicety, not
 * worth a second copy of every carried page in memory. ``0`` when the
 * header is absent.
 *
 * @param {Response} response
 * @returns {number}
 */
function _carryResponseBytes(response) {
  try {
    const header = response.headers && response.headers.get('Content-Length');
    if (header === null || header === undefined || header === '') return 0;
    const n = Number(header);
    return Number.isFinite(n) && n >= 0 ? n : 0;
  } catch (_err) {
    return 0;
  }
}

/**
 * True for an old static asset — a url ``_classifySync`` calls ``'static'``
 * by its extension rather than by naming a ``STATIC_PATHS`` feed
 * (SNOW-1311).
 *
 * These are the only entries the carry leaves behind, and only when no
 * carried page references them: the new install's own assets have new
 * hashed names, so an unreferenced old ``map.<hash>.js`` is dead weight. A
 * feed such as ``/api/ratings/?d=…`` is content, and is always carried.
 *
 * @param {URL} url
 * @returns {boolean}
 */
function _carryIsShellAsset(url) {
  if (STATIC_PATHS.has(url.pathname)) return false;
  return _classifySync(WARM_CLASSIFY_REQUEST, url) === 'static';
}

/**
 * True for an old copy of a shell page saved under a query, such as
 * ``/map/?d=…`` (30 Nov 2026).
 *
 * The carry leaves these behind. A shell page is the app itself, not
 * downloaded content: ``activate`` re-warms it at its bare path, and
 * ``_searchlessMatch`` serves that copy for any query. An old query copy
 * only ever names the scripts of the release it was saved under, which
 * are gone after an update, so carrying it kept a page that opens blank —
 * served in preference to the current one, because an exact match wins.
 * One saved before 5 Nov survived every update to 30 Nov and made the
 * "The app opens" row read No.
 *
 * Only when a bare copy stamped for the SAME principal survives the update
 * — in the new cache, or carried from an old one. Otherwise the query copy
 * may be the account's last page to open (a shared ``/map/?…`` link opened
 * signed in, with ``/map/`` cached signed out), and an offline activation
 * re-warms nothing, so it is carried as before.
 *
 * @param {URL} url
 * @param {Response} response The query copy.
 * @param {Map<string, Set<string>>} bareStamps Per shell page path, the
 *   principals a surviving bare copy is stamped for.
 * @returns {boolean}
 */
function _carryIsOldShellPageCopy(url, response, bareStamps) {
  if (url.search === '' || !SHELL_PAGES.includes(url.pathname)) return false;
  const stamp = response.headers.get(PRINCIPAL_HEADER);
  const bare = bareStamps.get(url.pathname);
  return !!(stamp && stamp !== PRINCIPAL_UNKNOWN && bare && bare.has(stamp));
}

/**
 * Per shell page path, the principal the bare copy surviving this update is
 * stamped for (30 Nov 2026). What ``_carryIsOldShellPageCopy`` checks a
 * query copy against.
 *
 * The new cache's own copy when it holds one; otherwise the old bare copy
 * the carry will copy. Never both: the plan skips an old entry the new
 * cache already holds, so an old bare copy beside a new one does not
 * survive, and counting its principal would drop that principal's query
 * copy with nothing left to open.
 *
 * @param {Map<string, {url: URL, response: Response}>} chosen
 * @param {Cache} target
 * @returns {Promise<Map<string, Set<string>>>}
 */
async function _carryBareShellStamps(chosen, target) {
  const stamps = new Map();
  const add = (path, response) => {
    const stamp = response && response.headers.get(PRINCIPAL_HEADER);
    if (!stamp || stamp === PRINCIPAL_UNKNOWN) return;
    if (!stamps.has(path)) stamps.set(path, new Set());
    stamps.get(path).add(stamp);
  };
  const held = new Set();
  for (const path of SHELL_PAGES) {
    const response = await target.match(new URL(path, self.location.origin).toString(), {
      ignoreVary: true,
    });
    if (!response) continue;
    held.add(path);
    add(path, response);
  }
  for (const entry of chosen.values()) {
    const path = entry.url.pathname;
    if (entry.url.search === '' && SHELL_PAGES.includes(path) && !held.has(path)) {
      add(path, entry.response);
    }
  }
  return stamps;
}

/**
 * The carry itself, unbounded — ``_carryShellContent`` is its budget
 * (SNOW-1311).
 *
 * Three passes. **Gather**: every same-origin entry of every old
 * ``snowdesk-shell-*`` cache, keeping for each url the copy with the
 * newest ``Date`` (a tie keeps the first seen). **Plan**: drop every old
 * query copy of a shell page a bare copy replaces, and every url the new
 * cache already holds — what the new install wrote always wins —
 * and collect the scripts and stylesheets each remaining HTML page names
 * (``_shellSubresources``), and the images each page, sheet fragment or
 * weather sheet draws (``_pageImages``). **Copy**: ``put`` each entry into
 * ``CACHE_VERSION`` exactly as stored, so an ``X-SW-Principal`` stamp
 * survives and the read paths need no change; an old static asset no
 * carried page names is skipped.
 *
 * Sequential on purpose. Cache Storage is local disk, not network, so a
 * pool buys little, and one-at-a-time is what lets a quota error stop the
 * run at the entry that hit it. A failed ``put`` marks the run
 * ``incomplete`` and the rest are still tried; a ``QuotaExceededError``
 * stops it there, because every later write would fail the same way and
 * the old caches are being kept regardless. ``state.stopped`` is set by
 * the budget, so a run past its time stops starting new work.
 *
 * @param {{result: string, copied: number, skipped: number, failed: number, bytes: number, from: number}} tally
 *   Mutated in place, so the budget can report what a timed-out run did.
 * @param {{stopped: boolean}} state
 * @returns {Promise<void>}
 */
async function _carryShellContentRun(tally, state) {
  const names = (await caches.keys()).filter(
    (name) => name.startsWith('snowdesk-shell-') && name !== CACHE_VERSION,
  );
  tally.from = names.length;
  if (names.length === 0) return;

  // Gather.
  const chosen = new Map();
  for (const name of names) {
    if (state.stopped) return;
    const source = await caches.open(name);
    const requests = await source.keys();
    for (const request of requests) {
      if (state.stopped) return;
      let url = null;
      try {
        url = new URL(request.url);
      } catch (_err) {
        url = null;
      }
      // The shell cache is same-origin by contract; anything else in it is
      // not ours to move.
      if (!url || url.origin !== self.location.origin) {
        tally.skipped += 1;
        continue;
      }
      const response = await source.match(request, { ignoreVary: true });
      if (!response) {
        tally.skipped += 1;
        continue;
      }
      const date = _carryResponseDate(response);
      const held = chosen.get(url.href);
      if (!held) {
        chosen.set(url.href, { request, response, url, date });
      } else if (date > held.date) {
        chosen.set(url.href, { request, response, url, date });
        tally.skipped += 1;
      } else {
        tally.skipped += 1;
      }
    }
  }

  // Plan.
  const target = await caches.open(CACHE_VERSION);
  const pending = [];
  const referenced = new Set();
  const bareStamps = await _carryBareShellStamps(chosen, target);
  for (const entry of chosen.values()) {
    if (state.stopped) return;
    if (_carryIsOldShellPageCopy(entry.url, entry.response, bareStamps)) {
      tally.skipped += 1;
      continue;
    }
    if (await target.match(entry.request, { ignoreVary: true })) {
      tally.skipped += 1;
      continue;
    }
    pending.push(entry);
    // A page vouches for the scripts and stylesheets it boots from; a page,
    // a sheet fragment or a weather sheet's JSON for the images it draws.
    // An unreadable body still carries; it just vouches for nothing.
    const html = await _drawnHtml(entry.url, entry.response);
    if (html) {
      if (_isHtmlResponse(entry.response)) {
        for (const asset of _shellSubresources(html)) referenced.add(asset);
      }
      for (const image of _pageImages(html)) referenced.add(image);
    }
  }

  // Copy.
  for (const entry of pending) {
    if (state.stopped) return;
    // `_shellSubresources` drops the query string, so compare on the path.
    const bare = entry.url.origin + entry.url.pathname;
    if (_carryIsShellAsset(entry.url) && !referenced.has(bare)) {
      tally.skipped += 1;
      continue;
    }
    // 1 Dec 2026: the carry runs beside the read paths now, so what was
    // missing at plan time may have been written, or revoked, since.
    if (
      _shellTouched.has(entry.url.href) ||
      (await target.match(entry.request, { ignoreVary: true }))
    ) {
      tally.skipped += 1;
      continue;
    }
    const bytes = _carryResponseBytes(entry.response);
    try {
      await target.put(entry.request, entry.response);
      tally.copied += 1;
      tally.bytes += bytes;
    } catch (err) {
      // A TypeError is ``put`` refusing the entry itself (a ``Vary: *``
      // answer, a non-GET key) — it would refuse it on every activation,
      // so counting it a failure would keep the old caches for ever and
      // let them pile up across deploys. It is skipped instead.
      if (err && err.name === 'TypeError') {
        tally.skipped += 1;
        continue;
      }
      tally.failed += 1;
      tally.result = 'incomplete';
      if (err && err.name === 'QuotaExceededError') return;
    }
  }
}

/**
 * Copy the user's content out of every old shell cache into
 * ``CACHE_VERSION`` before ``activate`` reaps them (SNOW-1311).
 *
 * Carries every same-origin entry — pages, weather sheets, trip routes,
 * ``STATIC_PATHS`` feeds, and the weather icons those sheets draw — except
 * an old static asset no carried page or sheet references and an old query
 * copy of a shell page (``_carryIsOldShellPageCopy``); never overwrites an
 * entry the new cache already holds; and
 * for a url held by several old caches carries the newest ``Date``. See
 * ``_carryShellContentRun`` for the passes.
 *
 * Resolves, never rejects, to ``{result, copied, skipped, failed, bytes}``.
 * ``result`` is ``'complete'`` only when every planned entry landed inside
 * ``SHELL_CARRY_BUDGET_MS``; a failed ``put``, a quota abort, a timeout or
 * any error of its own is ``'incomplete'``, and ``activate`` then keeps
 * every old shell cache for the next activation to finish the job — there
 * is no other copy of whatever was not carried.
 *
 * Silent when there was nothing to carry from: a first install, or an
 * activation after a complete carry already reaped everything, logs and
 * reports nothing, so ``pwa.sw.content_carried`` counts only activations
 * that had content to move. An error before the old caches could even be
 * listed is reported, as ``incomplete``.
 *
 * @returns {Promise<{result: 'complete'|'incomplete', copied: number, skipped: number, failed: number, bytes: number}>}
 */
async function _carryShellContent() {
  const tally = { result: 'complete', copied: 0, skipped: 0, failed: 0, bytes: 0, from: 0 };
  const state = { stopped: false };
  let timer = null;
  let outcome = 'done';
  try {
    outcome = await Promise.race([
      _carryShellContentRun(tally, state).then(() => 'done'),
      new Promise((resolve) => {
        timer = setTimeout(() => resolve('timeout'), SHELL_CARRY_BUDGET_MS);
      }),
    ]);
  } catch (_err) {
    outcome = 'error';
  } finally {
    clearTimeout(timer);
    // A run past its budget keeps going only as far as the put in hand.
    state.stopped = true;
  }
  const result = {
    result: outcome === 'done' ? tally.result : 'incomplete',
    copied: tally.copied,
    skipped: tally.skipped,
    failed: tally.failed,
    bytes: tally.bytes,
  };
  if (tally.from > 0 || outcome === 'error') {
    _debugLog('shell.carry', result);
    _postTelemetry('pwa.sw.content_carried', {
      cache_version: CACHE_VERSION,
      result: result.result,
      copied: result.copied,
      failed: result.failed,
    });
  }
  return result;
}

// ---------------------------------------------------------------------------
// 1 Dec 2026 — the carry runs after the activation, not inside it
// ---------------------------------------------------------------------------
//
// A fetch made while this worker is ``activating`` waits for the activation
// to finish, and that includes the navigation of an app launched in the
// meantime. With the carry and the re-warm awaited inside ``activate``, a
// launch just after an update sat on the iOS launch screen for as long as
// they took: one /map/ load on release 85 waited about 29 s for its first
// byte. So ``activate`` claims at once and ``_settleShell`` does the slow
// part afterwards, while ``_openShellCache`` answers every read from the
// old shell cache that still holds what the carry has not copied yet.

// The old ``snowdesk-shell-*`` caches still on disk, read once per worker
// lifetime, or ``null`` until the first read asks. Reset to ``[]`` by
// ``_reapOldShellCaches``.
let _oldShellNames = null;

// The settle in flight, or ``null``. One at a time.
let _shellSettling = null;

/**
 * The names of the old ``snowdesk-shell-*`` caches still on disk, newest
 * listed last, memoised for this worker's lifetime (1 Dec 2026).
 *
 * @returns {Promise<string[]>}
 */
async function _oldShellCacheNames() {
  if (!_oldShellNames) {
    _oldShellNames = caches
      .keys()
      .then((names) =>
        names.filter((name) => name.startsWith('snowdesk-shell-') && name !== CACHE_VERSION),
      )
      .catch(() => []);
  }
  return _oldShellNames;
}

/**
 * The absolute url a ``Request`` or url string names, or ``null``.
 *
 * @param {Request|string} request
 * @returns {URL|null}
 */
function _shellCacheUrl(request) {
  try {
    return new URL(typeof request === 'string' ? request : request.url, self.location.origin);
  } catch (_err) {
    return null;
  }
}

/**
 * Whether ``response``, an old query copy of a shell page (``/map/?…``),
 * has a bare copy stamped for the same principal in the new cache or an old
 * one (1 Dec 2026): the read-side form of ``_carryIsOldShellPageCopy``. Such
 * a copy names scripts an update has replaced, so it is not answered; one
 * with no bare copy for its principal may be that account's last page to
 * open, so it is.
 *
 * @param {URL} url
 * @param {Response} response
 * @param {Cache} target The new shell cache.
 * @param {string[]} names The old shell caches.
 * @returns {Promise<boolean>}
 */
async function _oldShellQueryCopyReplaced(url, response, target, names) {
  if (url.search === '' || !SHELL_PAGES.includes(url.pathname)) return false;
  const stamp = response.headers.get(PRINCIPAL_HEADER);
  if (!stamp || stamp === PRINCIPAL_UNKNOWN) return false;
  const bare = url.origin + url.pathname;
  const sameStamp = (copy) => !!copy && copy.headers.get(PRINCIPAL_HEADER) === stamp;
  if (sameStamp(await target.match(bare, { ignoreVary: true }))) return true;
  for (const name of names) {
    if (sameStamp(await (await caches.open(name)).match(bare, { ignoreVary: true }))) return true;
  }
  return false;
}

/**
 * Every copy of ``request`` the old shell caches hold that a read may be
 * answered with, newest ``Date`` first (1 Dec 2026).
 *
 * The read-side twin of the carry: the same entries, chosen the same way,
 * and never one a read path has written or deleted since this worker
 * activated (``_shellTouched``), nor an old query copy of a shell page a
 * bare copy replaces. Responses are returned as stored, so the caller's
 * principal check applies to them unchanged.
 *
 * @param {Request|string} request
 * @param {CacheQueryOptions|undefined} options
 * @param {Cache} target The new shell cache.
 * @param {string[]} names The old shell caches.
 * @returns {Promise<Response[]>}
 */
async function _matchAllOldShell(request, options, target, names) {
  const out = [];
  try {
    const url = _shellCacheUrl(request);
    if (!url || url.origin !== self.location.origin) return out;
    for (const name of names) {
      for (const hit of await (await caches.open(name)).matchAll(request, options)) {
        const hitUrl = _shellCacheUrl(hit.url || url.href) || url;
        if (_shellTouched.has(hitUrl.href) || _shellTouched.has(url.href)) continue;
        if (await _oldShellQueryCopyReplaced(hitUrl, hit, target, names)) continue;
        out.push(hit);
      }
    }
  } catch (_err) {
    return out;
  }
  return out.sort((a, b) => _carryResponseDate(b) - _carryResponseDate(a));
}

// Every url a read path has written to or deleted from the shell cache since
// this worker started (1 Dec 2026). Its old copy is never answered again and
// never carried over the newer state: a fresh trip route stays fresh, and a
// route the server revoked stays gone.
const _shellTouched = new Set();

/**
 * The shell cache every read path opens: ``CACHE_VERSION`` itself, or —
 * while an old shell cache is still on disk — a view of it that also reads
 * the old caches (1 Dec 2026).
 *
 * ``match`` and ``matchAll`` fall back to the old caches on a miss
 * (``_matchAllOldShell``) and ``keys`` lists their entries too. ``put``
 * writes to ``CACHE_VERSION`` only and ``delete`` deletes from every shell
 * cache; both mark the url in ``_shellTouched``, so neither the fallback nor
 * a carry in flight brings the old copy back.
 *
 * This is what lets ``activate`` stop waiting for the carry: whatever the
 * carry has not reached yet is still found where it was. It also covers a
 * carry that ran out of budget, whose old caches are kept until the next
 * activation finishes the job.
 *
 * @returns {Promise<Cache>}
 */
async function _openShellCache() {
  const cache = await caches.open(CACHE_VERSION);
  const names = await _oldShellCacheNames();
  if (names.length === 0) return cache;
  const touch = (request) => {
    const url = _shellCacheUrl(request);
    if (url) _shellTouched.add(url.href);
  };
  const overrides = {
    async match(request, options) {
      const hit = await cache.match(request, options);
      if (hit) return hit;
      return (await _matchAllOldShell(request, options, cache, names))[0];
    },
    async matchAll(request, options) {
      const own = await cache.matchAll(request, options);
      return own.concat(await _matchAllOldShell(request, options, cache, names));
    },
    async keys(request, options) {
      const own = await cache.keys(request, options);
      const seen = new Set(own.map((entry) => entry.url));
      const out = own.slice();
      for (const name of names) {
        for (const entry of await (await caches.open(name)).keys(request, options)) {
          if (seen.has(entry.url)) continue;
          seen.add(entry.url);
          out.push(entry);
        }
      }
      return out;
    },
    async put(request, response) {
      touch(request);
      return cache.put(request, response);
    },
    async delete(request, options) {
      touch(request);
      let deleted = await cache.delete(request, options);
      for (const name of names) {
        if (await (await caches.open(name)).delete(request, options)) deleted = true;
      }
      return deleted;
    },
  };
  return new Proxy(cache, {
    get(target, prop) {
      if (Object.prototype.hasOwnProperty.call(overrides, prop)) return overrides[prop];
      const value = Reflect.get(target, prop);
      return typeof value === 'function' ? value.bind(target) : value;
    },
  });
}

/**
 * Delete every old ``snowdesk-shell-*`` cache (1 Dec 2026). Called only
 * after a complete carry: an old shell cache is the only copy of what an
 * incomplete one did not reach.
 *
 * @returns {Promise<void>}
 */
async function _reapOldShellCaches() {
  const names = await caches.keys();
  await Promise.all(
    names
      .filter((name) => name.startsWith('snowdesk-shell-') && name !== CACHE_VERSION)
      .map((name) => caches.delete(name)),
  );
  _oldShellNames = Promise.resolve([]);
}

/**
 * What ``activate`` used to await (1 Dec 2026): carry the user's content
 * out of the old shell caches (``_carryShellContent``), reap them once that
 * is complete, then re-warm the shell pages (``_rewarmShell``).
 *
 * Never rejects. Returns the run in flight when one is, so a second caller
 * joins it. The fetch and message handlers pass the promise to their own
 * ``waitUntil`` while it runs, so the worker is not recycled under it.
 *
 * @param {{rewarm?: boolean}} [options]
 * @returns {Promise<void>}
 */
function _settleShell(options) {
  if (_shellSettling) return _shellSettling;
  const rewarm = !!(options && options.rewarm);
  _shellSettling = (async () => {
    try {
      const carry = await _carryShellContent();
      if (carry.result === 'complete') await _reapOldShellCaches();
    } catch (_err) {
      // The old caches stay, and the reads keep finding them.
    }
    if (rewarm) await _rewarmShell();
  })().finally(() => {
    _shellSettling = null;
  });
  return _shellSettling;
}

/**
 * Keep the worker alive through ``event`` while a settle runs (1 Dec 2026).
 *
 * @param {ExtendableEvent} event
 * @returns {void}
 */
function _extendForSettle(event) {
  if (_shellSettling && event && typeof event.waitUntil === 'function') {
    event.waitUntil(_shellSettling);
  }
}

/**
 * Stamp and write one navigation into the shell cache, off the response
 * path. Reading the principal out of the body means buffering it, which
 * must not delay the response the page is waiting on — so this is
 * deliberately not awaited, matching the fire-and-forget
 * ``cache.put(...).catch(() => {})`` the caller already used.
 *
 * ``forCache`` and ``forSniff`` are two clones of the same response: one
 * body for the cache write, one to read the meta tag from. Both must be
 * cloned by the caller before either is consumed.
 *
 * @param {Cache} cache
 * @param {Request} request
 * @param {Response} forCache
 * @param {Response} forSniff
 */
function _cacheNavigation(cache, request, forCache, forSniff) {
  forSniff
    .text()
    .then((html) => cache.put(request, _stampPrincipal(forCache, _principalFromHtml(html))))
    .catch(() => {});
}

/**
 * Network-first: try the network, fall back to cache on failure, then
 * to the offline fallback page if the request is a navigation. Use for
 * HTML navigations so the user sees fresh data normally, the last-seen
 * page when offline-but-cached, and a branded offline page when neither
 * network nor cache has the URL (a page they've never visited before).
 *
 * The offline-fallback branch does a second cache lookup with
 * ``ignoreSearch: true`` before giving up. Rationale: the map page adds
 * ``?d=YYYY-MM-DD`` client-side via ``history.replaceState`` while the
 * user scrubs the timeline (see ``static/js/map.js``), so those URLs are
 * never fetched from the server and never cached. An offline reload of
 * ``/map/?d=2026-01-23`` would otherwise miss the exact-URL cache lookup and
 * fall straight to ``offline.html`` even though the ``/map/`` shell HTML
 * (which is byte-identical for every ``?d`` value — the date is read
 * back off ``location.search`` by page-level JS) has been cached since
 * the first visit. Matching with ``ignoreSearch: true`` returns that
 * cached shell, and the page reinitialises to the requested date.
 *
 * C1 (docs/code-reviews/2026-08-03-js-review.md): the write skips a
 * ``no-store`` response and stamps everything else with the principal its
 * HTML was rendered for; the two request-matched reads serve an entry only
 * to that same principal. See the section comment above for the full
 * argument. ``OFFLINE_FALLBACK`` is deliberately outside the check — it is
 * precached by the ``install`` handler, carries no account identity, and
 * is the branded page whose whole purpose is to be shown when nothing else
 * can be.
 */
/**
 * The cached page this navigation can be served when its exact url is not
 * cached: one stored under the same path with any query, rendered for the
 * principal signed in now. ``null`` when there is none.
 *
 * Every entry under the path is asked, not only the first. A real Cache
 * keeps its entries in insertion order and a ``put`` over an existing key
 * moves that key to the end, so ``cache.match(request, {ignoreSearch:
 * true})`` answers with the OLDEST entry under the path. A ``/map/?…``
 * navigation cached while signed out, or for another account, would then
 * stand in front of a fresh ``/map/`` for good: re-saving ``/map/`` lands
 * behind it and the shell carry copies both, in order, into every new
 * cache. The searchless url itself, which "Save the map page" refreshes,
 * is preferred, then the rest in cache order.
 *
 * @param {Cache} cache The open shell cache.
 * @param {Request} request
 * @param {string} current The principal signed in now.
 * @returns {Promise<Response|null>}
 */
async function _searchlessMatch(cache, request, current) {
  const bare = new URL(request.url);
  bare.search = '';
  const exact = await cache.match(bare.toString());
  if (exact && _principalMatches(exact, current)) return exact;
  const all = await cache.matchAll(request, { ignoreSearch: true });
  return all.find((response) => _principalMatches(response, current)) || null;
}

/**
 * The cached answer for a navigation the network could not serve, or ``null``
 * when neither the cache nor the offline fallback page has one.
 *
 * SNOW-742 lifted this out of ``_networkFirst``'s ``catch`` block so the
 * latched path can reach it without a network attempt first. The logic is
 * unchanged from C1 (docs/code-reviews/2026-08-03-js-review.md): both
 * request-matched reads serve an entry only to the principal its HTML was
 * rendered for, while ``OFFLINE_FALLBACK`` is deliberately exempt — it is
 * precached, carries no account identity, and exists to be shown when nothing
 * else can be.
 *
 * Returning ``null`` rather than throwing keeps the decision with the caller:
 * the network branch rethrows the original error (so a genuine failure still
 * surfaces with its own cause), while the latched branch answers with a
 * synthesized 504.
 *
 * @param {Request} request
 * @param {Cache} cache The open shell cache.
 * @returns {Promise<Response|null>}
 */
async function _networkFirstFallback(request, cache, startedAt) {
  // SNOW-1047: offline, `/` is the homepage — nothing to use without a
  // connection, and not warmed — while every reason a device navigates
  // there offline is the map: an app installed before the move launches
  // `/`, and a legacy `/#CH-4115` bookmark requests `/` with the fragment
  // withheld from this worker. A 302 with no fragment of its own keeps the
  // request's (the browser carries it across the redirect), so the region
  // survives. Temporary, not 301: online, `/` is the homepage.
  if (
    (request.mode === 'navigate' || request.destination === 'document') &&
    new URL(request.url).pathname === '/'
  ) {
    const toMap = Response.redirect(new URL(SHELL_PAGE, self.location.origin).toString(), 302);
    _debugServe(request, 'navigate', 'root-to-map', toMap, startedAt);
    return toMap;
  }
  const current = await _currentPrincipal();
  const cached = await cache.match(request);
  // SNOW-846: this function, not its caller, is where the shell page and
  // the offline fallback are told apart — "you got the page you asked for
  // from cache" and "you got offline.html instead" are different answers
  // to "where did this come from", and _networkFirst cannot see which
  // happened. It logs only the branches it owns; between them, exactly one
  // `serve` line is emitted per navigation.
  if (cached && _principalMatches(cached, current)) {
    const hit = _stampCacheHit(cached);
    _debugServe(request, 'navigate', 'shell', hit, startedAt);
    return hit;
  }
  if (request.mode === 'navigate' || request.destination === 'document') {
    const searchless = await _searchlessMatch(cache, request, current);
    if (searchless) {
      const hit = _stampCacheHit(searchless);
      _debugServe(request, 'navigate', 'shell', hit, startedAt);
      return hit;
    }
    const fallback = await cache.match(OFFLINE_FALLBACK);
    if (fallback) {
      const hit = _stampCacheHit(fallback);
      _debugServe(request, 'navigate', 'offline-html', hit, startedAt);
      return hit;
    }
  }
  return null;
}

/**
 * Does this worker hold a page it could serve for ``request`` without the
 * network? The same lookups as ``_networkFirstFallback``, without its logging
 * or its redirect, and without counting ``OFFLINE_FALLBACK``, which is the
 * page that means the app did not open. A launch at `/` is answered by the
 * map shell, so for `/` the question is asked of ``SHELL_PAGE``.
 *
 * Answers false on anything it cannot establish: false only costs the
 * longer budget.
 *
 * @param {Request} request
 * @param {Cache} cache The open shell cache.
 * @returns {Promise<boolean>}
 */
async function _holdsSavedNavigation(request, cache) {
  try {
    const url = new URL(request.url);
    const target = url.pathname === '/'
      ? new Request(new URL(SHELL_PAGE, self.location.origin).toString())
      : request;
    const current = await _currentPrincipal();
    const cached = await cache.match(target);
    if (cached && _principalMatches(cached, current)) return true;
    return (await _searchlessMatch(cache, target, current)) !== null;
  } catch (_err) {
    return false;
  }
}

async function _networkFirst(request) {
  // SNOW-846: see _debugServe. The two cache branches log inside
  // _networkFirstFallback, which is the only place that knows whether the
  // page itself or offline.html answered.
  const startedAt = Date.now();
  const cache = await _openShellCache();
  // SNOW-742: latched offline — go straight to the cache branch rather than
  // spending a 5s budget re-proving there is no route. This is the difference
  // between a day in the backcountry costing five seconds per navigation and
  // costing nothing.
  if (!(await _shouldUseNetwork())) {
    const offline = await _networkFirstFallback(request, cache, startedAt);
    if (offline) return offline;
    const latched = _synthesizedGatewayTimeout();
    _debugServe(request, 'navigate', 'timeout-504', latched, startedAt);
    return latched;
  }
  const saved = await _holdsSavedNavigation(request, cache);
  // A navigation just failed (the `/` launch that redirected here, most
  // often): answer from the saved page rather than prove the dead route
  // again. Only a real saved page: with nothing saved the fallback would be
  // offline.html, so try the network after all.
  if (
    saved &&
    _navigationFailedAt &&
    Date.now() - _navigationFailedAt < NAVIGATION_FAILURE_GRACE_MS
  ) {
    const recent = await _networkFirstFallback(request, cache, startedAt);
    if (recent) return recent;
  }
  const budget = saved ? NAVIGATION_SAVED_COPY_BUDGET_MS : NAVIGATION_FETCH_BUDGET_MS;
  try {
    const response = await _boundedFetch(request, budget);
    _navigationFailedAt = 0;
    if (response && response.ok && response.type === 'basic' && !_isNoStore(response)) {
      _cacheNavigation(cache, request, response.clone(), response.clone());
    }
    _debugServe(request, 'navigate', 'network', response, startedAt);
    return response;
  } catch (err) {
    // SNOW-742: a budget expiry rejects exactly as a refusal does, so a hang
    // now reaches this branch — the whole point of bounding the fetch. Before,
    // the network held the request open for the OS TCP timeout and this code
    // simply never ran, which is why the app showed a blank page for minutes
    // with the cached shell sitting on disk the entire time.
    _navigationFailedAt = Date.now();
    const fallback = await _networkFirstFallback(request, cache, startedAt);
    if (fallback) return fallback;
    // Nothing cached and no route: the rejection reaches the page as it
    // always has, but the trace now says the request got that far.
    _debugServe(request, 'navigate', 'network-error', null, startedAt);
    throw err;
  }
}

/**
 * Wrap a strategy promise so an unexpected ``undefined`` / non-Response
 * resolution — which would otherwise surface to the page as a raw
 * network error with no diagnostic trail — is caught, reported via the
 * SNOW-384 telemetry bridge, and replaced with a same-request network
 * fetch so the navigation/asset load still has a chance to succeed.
 *
 * Both ``_staleWhileRevalidate`` and ``_networkFirst`` always resolve to
 * a ``Response`` today; this is a defensive guard against a future
 * regression in either function, not a documented current failure mode.
 *
 * SNOW-859: the re-fetch is nonetheless subject to ``_shouldUseNetwork()``,
 * so a defensive path cannot become the one that breaks the offline
 * promise. The telemetry fires either way.
 *
 * @param {Promise<Response>} responsePromise
 * @param {Request} request
 * @param {string} [clientId]
 * @returns {Promise<Response>}
 */
async function _guardedRespond(responsePromise, request, clientId) {
  const response = await responsePromise;
  if (!response || typeof response.status !== 'number') {
    // SNOW-384: pwa.sw.fetch_undefined is a critical event — sendBeacon
    // fires immediately once sw_register.js forwards it.
    _postTelemetry(
      'pwa.sw.fetch_undefined',
      { url: request.url, mode: request.mode },
      clientId,
    );
    // SNOW-859: the recovery is subject to the offline mode, like every
    // other network path in this file. Note the ordering — the telemetry
    // above fires either way, because the anomaly is worth reporting
    // whether or not the app is allowed to do anything about it.
    //
    // Unreachable today, and that is exactly why it is worth closing. All
    // three wrapped strategies return a real Response on every path under
    // an offline mode, the 504s included, so nothing gets here without a
    // regression in one of them. "It cannot happen" is the argument that
    // left SNOW-854's branch unguarded for two tickets, and this one is
    // worse if it ever does happen: a recovery path that spends the
    // network fires precisely when something has already gone wrong,
    // taking the user's offline promise down with it and blaming the
    // regression rather than itself.
    if (!(await _shouldUseNetwork())) {
      const offline = _synthesizedGatewayTimeout();
      _debugServe(request, 'guard', 'timeout-504', offline, null);
      return offline;
    }
    // SNOW-846: the one branch this wrapper owns. Every other `serve` line
    // comes from the strategy that produced the response, because only it
    // knows which partition answered — but a strategy that resolved to
    // something that is not a Response produced no line at all, and this
    // re-fetch is what the page actually gets.
    const refetched = await fetch(request);
    _debugServe(request, 'guard', 'network', refetched, null);
    return refetched;
  }
  return response;
}

// SNOW-487: same-origin (and non-GET) classification is fully
// synchronous — ``_classifySync()`` — so those branches keep calling
// (or deliberately not calling) ``event.respondWith()`` synchronously,
// exactly as before. Cross-origin GET requests are the one case that
// may need the async ``_basemapOrigins`` rehydration, and a decision
// about whether to call ``event.respondWith()`` at all must be made
// before any ``await`` — so that branch ALWAYS calls it, with a promise
// that resolves to a plain ``fetch(event.request)`` when the request
// turns out not to be a registered basemap origin. For the CORS GETs the
// app actually issues cross-origin (vector tiles, sprites, glyphs) that
// passthrough is behaviourally equivalent to never having intercepted the
// GET, which preserves the "unknown cross-origin stays network-only"
// contract. (Non-GET cross-origin requests never reach here — they exit
// synchronously at the ``'network'`` branch above.)
//
// SNOW-854: "network-only" is bounded by the offline mode, as every other
// path in this file is. It always was for a RECOGNISED basemap origin,
// because that branch runs a guarded strategy; the unrecognised branch
// below simply had no guard, and an unrecognised origin is exactly what a
// swisstopo tile becomes when the allowlist is lost. Both branches now
// answer 504 rather than spending a connection the user asked the app not
// to use.
self.addEventListener('fetch', (event) => {
  // 1 Dec 2026: a settle after an activation outlives the activation, so
  // the fetches that arrive meanwhile keep the worker alive under it.
  _extendForSettle(event);
  const request = event.request;
  const url = new URL(request.url);
  const sync = _classifySync(request, url);

  if (sync === 'static') {
    // SNOW-1704: the ratings feeds are static members read network-first.
    const strategy = RATINGS_PATHS.has(url.pathname)
      ? _ratingsNetworkFirst(request)
      : _staleWhileRevalidate(request);
    event.respondWith(_guardedRespond(strategy, request, event.clientId));
    return;
  }
  if (sync === 'private-json') {
    event.respondWith(
      _guardedRespond(_privateJsonNetworkFirst(request), request, event.clientId),
    );
    return;
  }
  if (sync === 'public-json') {
    event.respondWith(
      _guardedRespond(_publicJsonNetworkFirst(request), request, event.clientId),
    );
    return;
  }
  if (sync === 'public-partial') {
    event.respondWith(
      _guardedRespond(_publicPartialNetworkFirst(request), request, event.clientId),
    );
    return;
  }
  if (sync === 'private-partial') {
    event.respondWith(
      _guardedRespond(_privatePartialNetworkFirst(request), request, event.clientId),
    );
    return;
  }
  if (sync === 'navigate') {
    // SNOW-1047: answered before any network, so it works offline too.
    const legacyMapUrl = _legacyRootMapUrl(url);
    if (legacyMapUrl) {
      event.respondWith(Response.redirect(legacyMapUrl, 301));
      return;
    }
    if (_isSessionRedirect(url) && _mayPassThroughSessionRedirect()) {
      _debugServe(request, 'navigate', 'passthrough', null, null);
      return;
    }
    event.respondWith(_guardedRespond(_networkFirst(request), request, event.clientId));
    return;
  }
  if (sync === 'network') {
    // Network-only: a non-GET request (any origin) or a same-origin GET
    // that is neither a static-shell asset nor a navigation — every
    // `/api/` feed, every HTMX fragment, every mutation POST.
    //
    // SNOW-846: recorded either way, because "the worker never saw this;
    // it went straight to the network" IS the answer when an `/api/` feed
    // comes up empty offline — and it was the single biggest hole in the
    // trace, which said nothing at all about same-origin requests.
    //
    // SNOW-852: which of the two branches below runs is the whole fix.
    //
    // This used to return unconditionally, with no `respondWith` at all,
    // on the reasoning that intercepting to OBSERVE these would put the
    // worker on the path of every API call for a diagnostic. That
    // reasoning was right about the diagnostic and wrong about the
    // consequence, because `_networkMode` never got a say: a user who
    // switched on "Offline mode" had the read paths go quiet while every
    // API GET, HTMX fragment and POST carried on to the server. They press
    // that switch precisely when they have a connection and have decided
    // not to spend it, so it was spending the one thing it promised not
    // to.
    //
    // The cost the old comment was protecting is still protected. In
    // 'auto' — the overwhelmingly common case, and the only one where
    // passthrough is the right answer anyway — nothing changes: no
    // respondWith, no worker on the path, the browser fetches it
    // natively. The interception is paid for only when an offline mode is
    // actually in force, or in the brief window before the worker has
    // read its persisted mode, where paying it is the entire point.
    if (_mayPassThrough()) {
      // The outcome is deliberately not reported: the browser owns this
      // request and what happens to it is not ours to claim.
      _debugServe(request, 'network', 'passthrough', null, null);
      return;
    }
    event.respondWith(
      (async () => {
        const startedAt = Date.now();
        if (!(await _shouldUseNetwork())) {
          // No cache lookup: this classification is exactly the set of
          // requests the worker never caches, so there is nothing to
          // miss. The synthesized 504 is the same one every read path
          // answers with when there is no route — 5xx, so the mutation
          // queue treats a blocked POST as retryable and leaves the row
          // queued, which is the state it is built around.
          const offline = _synthesizedGatewayTimeout();
          _debugServe(request, 'network', 'timeout-504', offline, startedAt);
          return offline;
        }
        // Hydration landed on 'auto' after all — the race case. Fetch it
        // ourselves, since respondWith has already been called and the
        // browser is no longer going to.
        const network = await fetch(request).catch((err) => {
          _debugServe(request, 'network', 'network-error', null, startedAt);
          throw err;
        });
        _debugServe(request, 'network', 'network', network, startedAt);
        return network;
      })(),
    );
    return;
  }

  // sync === null: cross-origin GET — defer to the async cross-origin
  // classifier, which lazily rehydrates _basemapOrigins (SNOW-487) before
  // deciding. Pass the already-parsed url so we don't re-run _classifySync.
  event.respondWith(
    (async () => {
      const startedAt = Date.now();
      const strategy = await _classifyCrossOriginGet(url);
      if (strategy === 'basemap') {
        return _guardedRespond(_basemapStaleWhileRevalidate(request), request, event.clientId);
      }
      // SNOW-722: unrecognised cross-origin GET. Before going to the
      // network, probe the basemap caches READ-ONLY — the allowlist this
      // classification rests on is in-memory and does not survive an idle
      // worker being terminated, so "not a basemap origin" can simply mean
      // "this worker restarted and could not rehydrate". Nothing is written
      // on this path: the allowlist still governs caching, and a genuinely
      // unrelated origin misses and falls through unchanged.
      const cached = await _readOnlyBasemapCacheProbe(request);
      if (cached) {
        // Which partition answered is in the adjacent `probe.passive` /
        // `pinned.search` line — this one records that the probe is what
        // served the request at all, which is the SNOW-722 recovery path
        // doing its job.
        _debugServe(request, 'probe', 'cache', cached, startedAt);
        return cached;
      }
      // SNOW-854: the fourth network path, and the one that had no mode
      // check. Three paths consult `_shouldUseNetwork()` — the shell, the
      // basemap strategy and the network-only branch above — and this one
      // fell straight through to `fetch`, so a user in offline mode kept
      // paying for tiles as long as classification did not recognise the
      // origin. On staging that was every swisstopo tile: `_basemapOrigins`
      // is in-memory, an app-data reset had taken the `meta:app` mirror it
      // rehydrates from, and half-megabyte relief tiles went out over a
      // connection the user had asked the app not to spend. It looked like
      // the download working — the panned-to region drew — which is why it
      // survived SNOW-852.
      //
      // The guard goes HERE, below the probe, and moving it above would
      // undo SNOW-722. That probe exists precisely for a lost allowlist,
      // and a device holding the tile should serve it whatever mode it is
      // in: refusing to read a cache is not a saving, it is a blank map
      // over a full disk.
      if (!(await _shouldUseNetwork())) {
        const offline = _synthesizedGatewayTimeout();
        _debugServe(request, 'probe', 'timeout-504', offline, startedAt);
        return offline;
      }
      const network = await fetch(request).catch((err) => {
        _debugServe(request, 'probe', 'network-error', null, startedAt);
        throw err;
      });
      _debugServe(request, 'probe', 'network', network, startedAt);
      return network;
    })(),
  );
});

// ---------------------------------------------------------------------------
// Message — version probe (dev convenience)
// ---------------------------------------------------------------------------

self.addEventListener('message', (event) => {
  // 1 Dec 2026: see the fetch handler.
  _extendForSettle(event);
  if (event.data === 'version') {
    event.source?.postMessage({ type: 'version', version: CACHE_VERSION });
  }
  // SNOW-742: the page setting the network mode, or asking what it is. Every
  // rule about which mode goes where — and why the reply waits for the
  // persisted row (SNOW-748) — lives in ``_handleNetworkModeMessage``.
  if (event.data && event.data.type === 'network-mode') {
    const answered = _handleNetworkModeMessage(event.data.mode, event.source);
    // The reply now lands after an await, so it needs the same keep-alive the
    // warm-cache handler below takes. Guarded because not every dispatcher is
    // an ExtendableMessageEvent.
    if (typeof event.waitUntil === 'function') event.waitUntil(answered);
  }
  // SNOW-922: "would the app open with no network?", asked by
  // pwa_network_mode.js before it lets anyone switch Offline mode ON. Replies
  // down the MessagePort the caller transferred rather than to every client:
  // this is one page's question about its own next action, not worker state
  // anybody else needs. A caller that sent no port gets no reply and falls
  // back to its own budget, which answers false — the safe direction.
  // SNOW-1025: "which shell do you hold?", asked by sw_register.js before
  // it offers the stuck-worker banner. The answer is this worker's
  // CACHE_VERSION, derived from the shell content hash, so comparing it with
  // the server's (`shell` on /api/version) says whether this device is
  // holding an out-of-date shell at all (SNOW-952). The page cannot read it
  // from anywhere else: it is the identity of the worker in control, not of
  // the response that served the page.
  //
  // Replies down the transferred MessagePort (the SNOW-922 pattern above)
  // rather than to every client: one page asked about its own banner. A
  // caller that sent no port gets no reply and treats the silence as stale.
  //
  // This replaced SNOW-933's `build-identity`, which also carried the git SHA
  // and release label the banner used to print. The banner no longer names
  // builds, and baking one into the worker made its bytes differ on every
  // deploy.
  if (event.data && event.data.type === 'shell-identity') {
    const port = event.ports && event.ports[0];
    port?.postMessage({ type: 'shell-identity', cache: CACHE_VERSION });
  }
  // SNOW-1027: "is it safe to replace you?", asked by sw_register.js before
  // it posts SKIP_WAITING to a waiting worker. Activation is origin-wide: it
  // claims every window and sweeps the old shell cache, so one page deciding
  // alone could pull the worker out from under another. Only this worker can
  // see the whole picture. It serves every window's basemap downloads
  // (_warmCacheActiveIds), and clients.matchAll sees every window, visible or
  // not. The asker's own window is left out: it already knows about itself.
  // Replies down the transferred port, like shell-identity above.
  if (event.data && event.data.type === 'activation-check') {
    const port = event.ports && event.ports[0];
    const askerId = event.source && event.source.id;
    const replied = self.clients
      .matchAll({ type: 'window', includeUncontrolled: true })
      .then((windows) => {
        const othersVisible = windows.some(
          (client) => client.id !== askerId && client.visibilityState === 'visible',
        );
        port?.postMessage({
          type: 'activation-check',
          othersVisible: othersVisible,
          warming: _warmCacheActiveIds.size > 0,
          // SNOW-1558: an update's carry and re-warm (``_settleShell``) is
          // running. ``_extendForSettle`` holds every fetch and message in
          // it meanwhile, and Chromium will not activate a waiting worker
          // while the active one holds an event open. Reported, not acted
          // on: the page's ``activationIsSafe`` does not read it, since the
          // browser simply waits for the settle. The offline suite reads it
          // so it applies an update only to an idle worker.
          settling: !!_shellSettling,
        });
      })
      .catch(() => {
        // Could not look: say so, and the page treats that as "not safe".
        port?.postMessage({
          type: 'activation-check',
          othersVisible: true,
          warming: false,
          settling: !!_shellSettling,
        });
      });
    if (typeof event.waitUntil === 'function') event.waitUntil(replied);
  }
  // SNOW-1416: "which of these would you serve offline?", asked before a
  // sync so it fetches only the delta. Replies down the transferred port;
  // a caller that hears nothing fetches the whole plan.
  if (event.data && event.data.type === 'held-content') {
    const port = event.ports && event.ports[0];
    const urls = Array.isArray(event.data.urls) ? event.data.urls.map(String) : [];
    const replied = _heldForOffline(urls)
      .then((held) => {
        port?.postMessage({ type: 'held-content', held: held });
      })
      .catch(() => {
        port?.postMessage({ type: 'held-content', held: null });
      });
    if (typeof event.waitUntil === 'function') event.waitUntil(replied);
  }
  if (event.data && event.data.type === 'can-open-offline') {
    const port = event.ports && event.ports[0];
    const replied = _canOpenOffline()
      .then((canOpen) => {
        port?.postMessage({ type: 'can-open-offline', canOpen: canOpen });
      })
      .catch(() => {
        port?.postMessage({ type: 'can-open-offline', canOpen: false });
      });
    if (typeof event.waitUntil === 'function') event.waitUntil(replied);
  }
  // The page sends this when the user clicks "Reload" on the update
  // banner. Activating the waiting worker triggers ``activate`` (and its
  // ``clients.claim()``), which hands control to this new shell.
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
  // SNOW-1760: an account has signed out of this device, or another has
  // signed in (static/js/forget_account.js): drop what was kept for it.
  if (event.data && event.data.type === 'forget-principal' && event.data.principal) {
    const forgotten = _forgetPrincipal(String(event.data.principal)).catch(() => {});
    if (typeof event.waitUntil === 'function') event.waitUntil(forgotten);
  }
  // SNOW-613: the page has deleted one or more pinned basemap buckets —
  // `evictBasemapAreas` in static/js/map.js posts this after every
  // eviction: a confirmed budget eviction, or a "Remove" from the
  // manage-downloads sheet. (SNOW-635: a custom-area download used to also
  // trigger this by replacing its own single bucket at a new bbox — that
  // scenario no longer exists, since every confirmed custom-area download
  // now mints a fresh id and bucket rather than replacing one.)
  //
  // The worker cannot see those deletions any other way, and a stale name
  // in its memoised list is not merely a slow path: it would be handed to
  // `caches.open`, which CREATES an empty cache under that name —
  // resurrecting the bucket the user just deleted, and one that
  // `pinnedBucketAreaIds()` (SNOW-612) would then report back to them as
  // an orphaned download.
  if (event.data && event.data.type === 'pinned-buckets-changed') {
    _invalidatePinnedCacheNames();
  }
  // SNOW-484: map.js posts this once BASEMAP_OPTIONS is parsed from the
  // basemap picker's data-basemap-url attributes (and again on
  // controllerchange, so a freshly-activated worker learns it promptly).
  // Replaces rather than merges _basemapOrigins — see its declaration
  // above for why. Origins for every basemap in the picker are included,
  // not just the active one, so switching basemap mid-session is covered.
  if (
    event.data &&
    event.data.type === 'register-basemap-origins' &&
    Array.isArray(event.data.origins)
  ) {
    _basemapOrigins = new Set(event.data.origins);
    // SNOW-487: an explicit registration is always authoritative — clear
    // any earlier memoised hydration read so a later cross-origin fetch
    // doesn't await a stale (already-resolved, pre-registration) promise
    // instead of using the Set we just replaced.
    _basemapHydration = null;
    // SNOW-722: and the retry budget with it — a live page has just proved
    // the allowlist is knowable, so a later idle-termination starts fresh.
    _basemapHydrationFailures = 0;
  }
  // SNOW-585: static/js/pwa_dev_shell_toggle.js posts this when the
  // dev-only "restore shell cache" checkbox on /_sw-version/ changes.
  // Mirrors 'register-basemap-origins' exactly: replaces the in-memory
  // value and clears the memoised hydration read, so the toggle takes
  // effect on the very next fetch rather than waiting for a worker
  // restart. Ignored (but harmless) if DEV_SHELL_BYPASS is false.
  if (event.data && event.data.type === 'dev-shell-cache') {
    _devShellCacheOptIn = !!event.data.enabled;
    _devShellCacheHydration = null;
  }
  // SNOW-812: static/js/debug_log.js posts this when the debug trace is
  // switched on or off, and re-asserts it on every page load. Mirrors
  // 'dev-shell-cache': replaces the in-memory flag and clears the
  // memoised hydration read, so a worker restarted since the last toggle
  // starts recording on the very next request rather than after its own
  // meta:app read happens to land.
  if (event.data && event.data.type === 'debug-log-enabled') {
    _debugLogEnabled = !!event.data.enabled;
    _debugLogHydration = null;
    if (!_debugLogEnabled) {
      _debugLogPending = [];
      if (_debugLogTimer !== null) {
        clearTimeout(_debugLogTimer);
        _debugLogTimer = null;
      }
    } else {
      _debugLog('recording.started', { cache_version: CACHE_VERSION });
    }
  }
  // SNOW-492: "Download basemap" — map.js posts this with the current
  // view's URL list (see its docstring for how that list is assembled).
  // Runs inside event.waitUntil (ExtendableMessageEvent supports it, same
  // as 'fetch'/'sync') so the fetch burst isn't cut short if the worker
  // would otherwise be judged idle mid-flight; posts the completion
  // summary back to the requesting client so map.js can show a toast.
  //
  // SNOW-493 finding 9: echoes back whatever ``requestId`` the page sent
  // (undefined if an older page script didn't send one) so
  // ``sw_register.js`` can tell a genuine reply for THIS call apart from a
  // stale reply for a call it already gave up on (timed out). This worker
  // has no other way to correlate — it's the only side that can echo an id
  // it never generated itself.
  //
  // SNOW-521: ``event.data.pinned`` (set when map.js's download controls
  // call ``pwaWarmCache(urls, {pinned: true, ...})``) is forwarded
  // straight into ``_warmCache`` so its basemap-origin writes land in a
  // pinned bucket rather than ``BASEMAP_CACHE``. ``onProgress`` posts a
  // ``warm-cache-progress`` message per throttled step so
  // ``sw_register.js`` can drive a live n/total readout on the page —
  // distinct from the final ``warm-cache-done`` reply, which is unchanged.
  //
  // SNOW-586: ``event.data.areaId`` (the id of the area being downloaded
  // — see ``basemap_download_core.js``'s ``areaIdForRegion`` for a region,
  // or (SNOW-635) ``generateCustomAreaId``/``CUSTOM_AREA_ID`` for a custom
  // area) selects WHICH pinned bucket a pinned run writes into. ``pinned``
  // with no ``areaId`` is a programming error, not a
  // runtime condition to route around silently: writing to some fallback
  // shared bucket would resurrect exactly the perforation bug this ticket
  // exists to fix, so the run is refused outright with the same shape
  // ``_warmCache`` itself would return for a total failure — ``_warmCache``
  // is never even called.
  if (
    event.data &&
    event.data.type === 'warm-cache' &&
    Array.isArray(event.data.urls)
  ) {
    const requestId = event.data.requestId;
    const pinned = !!event.data.pinned;
    const areaId = event.data.areaId;
    if (pinned && !areaId) {
      // SNOW-632: no run was ever dispatched under this requestId, but a
      // cancel for it can still have arrived (or arrive later) — clear it
      // from the same set the dispatched path settles below, so a stray
      // entry doesn't sit there for the rest of the worker's life.
      _clearWarmCacheCancelled(requestId);
      event.source?.postMessage({
        type: 'warm-cache-done',
        ok: 0,
        failed: event.data.urls.length,
        reason: 'other',
        bytes: 0,
        // SNOW-1331: no URL was tried, so there is nothing to name.
        failures: [],
        fellBack: [],
        requestId,
      });
    } else {
      // SNOW-632: polled once per pool worker inside _warmCache — see its
      // docstring and the 'warm-cache-cancel' handler below, which is the
      // only thing that ever adds to this set.
      const shouldCancel = () => _warmCacheCancelledIds.has(requestId);
      // SNOW-748: and the other half of that protocol — this run is now
      // something there is to cancel, which is what ``_forceOffline`` needs to
      // know when the user switches on "Offline mode" mid-download.
      _markWarmCacheActive(requestId);
      const onProgress = (done, total, settled, bytes) => {
        event.source?.postMessage({
          type: 'warm-cache-progress',
          done,
          total,
          // Tile-grid rework: indices into the posted URL list that succeeded since
          // the last message — the page turns them back into tiles.
          settled,
          // SNOW-632: the run's on-disk bytes so far, so the page can show
          // a live MB readout without waiting for the final summary.
          bytes,
          requestId,
        });
      };
      _debugLog('warm.start', {
        urls: event.data.urls.length,
        pinned,
        areaId: areaId || null,
        requestId,
      });
      const warm = _warmCache(event.data.urls, {
        pinned,
        areaId,
        onProgress,
        shouldCancel,
        // SNOW-742: the active style's glyph URL prefix, so a pinned run can
        // promote the labels this area needs out of the trimmable passive
        // cache and into its own bucket. Absent on a non-pinned run, and on
        // an older page still serving a cached shell — ``_warmCache`` skips
        // the promotion entirely when it is missing.
        glyphPrefix: event.data.glyphPrefix,
        // SNOW-1473: second sources, and the empty answers to keep. Absent
        // from an older page, and then every url is fetched as before.
        fallbacks: event.data.fallbacks,
        storeEmpty: event.data.storeEmpty,
      }).then((result) => {
        // SNOW-632: this requestId's run has settled one way or another —
        // drop it from the cancelled set now rather than waiting for the
        // cap in _markWarmCacheCancelled to age it out.
        _clearWarmCacheCancelled(requestId);
        // SNOW-748: and out of the in-flight set, so a later _forceOffline
        // does not mark a finished run cancelled (which would leave its id
        // sitting in the cancelled set with nothing to clear it).
        _clearWarmCacheActive(requestId);
        // SNOW-812: the download's own verdict. A run that reports
        // ok>0 alongside a later pinned.search miss is the signal that
        // the tiles were written under keys nothing asks for; a run
        // reporting failed>0 is a plainer story with the same symptom.
        _debugLog('warm.done', {
          ok: result.ok,
          failed: result.failed,
          reason: result.reason || null,
          bytes: result.bytes,
          cancelled: !!result.cancelled,
          // SNOW-1331: up to WARM_FAILURE_SAMPLE failed URLs with their
          // status and the branch that failed — the bug report's answer to
          // "what failed?". SNOW-1582: sampled here, and only here.
          failures: (result.failures || []).slice(0, WARM_FAILURE_SAMPLE),
          areaId: areaId || null,
          requestId,
        });
        event.source?.postMessage({
          type: 'warm-cache-done',
          ok: result.ok,
          failed: result.failed,
          // SNOW-568: the run's most actionable failure classification, or
          // null when nothing failed — map.js turns this into the message
          // the user actually reads.
          reason: result.reason,
          // SNOW-586: the run's total on-disk bytes, so the page can
          // record it against the area's standing budget entry.
          bytes: result.bytes,
          // SNOW-632: true when the run stopped early on a cancel request
          // rather than running every URL to completion — see
          // _warmCache's docstring for what this does and doesn't
          // guarantee.
          cancelled: result.cancelled,
          // SNOW-1331: the failed URLs, empty on success. SNOW-1582:
          // every one, for the run's log.
          failures: result.failures || [],
          // SNOW-1473: the urls answered from their second source.
          fellBack: result.fellBack || [],
          requestId,
        });
      });
      if (typeof event.waitUntil === 'function') event.waitUntil(warm);
    }
  }
  // SNOW-632: the page's Cancel control — static/js/sw_register.js's
  // cancelWarmCache() posts this for the in-flight warm-cache call's own
  // requestId. Only records the request; the run itself (if one is even
  // still in flight for this id — see the cleanup notes above) notices it
  // the next time its pool polls shouldCancel. Body lives in
  // _handleWarmCacheCancelMessage so tests/js/test_sw.js can call the real
  // glue directly — the message-event sandbox never invokes an
  // addEventListener callback, so anything left inline here would be
  // untested.
  if (event.data && event.data.type === 'warm-cache-cancel') {
    _handleWarmCacheCancelMessage(event.data);
  }
});

// ---------------------------------------------------------------------------
// Background Sync (SNOW-376) — mutation-queue replay
// ---------------------------------------------------------------------------

/**
 * Open (or lazily create) the shared PWA IndexedDB database directly —
 * a worker has no ``window.pwaDb``. Mirrors ``static/js/db.js``'s
 * ``DB_NAME`` exactly so it opens the SAME database a page already
 * created. It opens WITHOUT a version number so it attaches to whatever
 * schema version the page most recently migrated to (db.js owns
 * ``DB_VERSION`` — currently 4 — and bumps it as stores are added; a
 * hardcoded version here would throw ``VersionError`` the moment db.js
 * moved ahead). The ``onupgradeneeded`` branch below only fires in the
 * (rare) case a Background Sync fires before any page has ever opened the
 * DB, creating a fresh v1 DB with ONLY the one store this worker needs,
 * mirroring ``db.js::STORES['queue:mutations']``; the next page load
 * upgrades it to the full schema. The page-side ``db.js`` remains the
 * single source of truth for the full schema; see
 * docs/indexeddb-scaffolding.md.
 *
 * @returns {Promise<IDBDatabase>}
 */
function _openMutationsDb() {
  return new Promise((resolve, reject) => {
    let req;
    try {
      req = indexedDB.open('snowdesk-pwa-v1');
    } catch (err) {
      reject(err);
      return;
    }
    req.onupgradeneeded = (evt) => {
      const db = evt.target.result;
      if (!db.objectStoreNames.contains('queue:mutations')) {
        db.createObjectStore('queue:mutations', { keyPath: 'id', autoIncrement: true });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('idb_open_failed'));
    req.onblocked = () => reject(new Error('idb_blocked'));
  });
}

function _idbGetAll(db, storeName) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeName, 'readonly');
    const req = tx.objectStore(storeName).getAll();
    req.onsuccess = () => resolve(req.result || []);
    req.onerror = () => reject(req.error || new Error('getAll failed'));
  });
}

function _idbPut(db, storeName, value) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeName, 'readwrite');
    const req = tx.objectStore(storeName).put(value);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error('put failed'));
  });
}

function _idbDelete(db, storeName, key) {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(storeName, 'readwrite');
    const req = tx.objectStore(storeName).delete(key);
    req.onsuccess = () => resolve();
    req.onerror = () => reject(req.error || new Error('delete failed'));
  });
}

/**
 * One-pass replay of every eligible ``queue:mutations`` row, run directly
 * against IndexedDB (no open tab to delegate to — see the tag-handler
 * below for the has-a-tab fast path). Uses the SAME classification /
 * backoff rules as the page (``self.pwaMutationQueueCore``), and sends
 * the identical ``Idempotency-Key`` header per row.
 *
 * Throws if any row still needs a further retry once this pass completes,
 * so the caller's ``event.waitUntil`` rejects and the browser reschedules
 * the Background Sync per its own backoff — per spec, a fulfilled
 * ``waitUntil`` tells the browser the sync succeeded and it stops
 * retrying, which would silently strand a row still in backoff.
 *
 * @returns {Promise<void>}
 */
// Hand-rolled stand-ins for ``mutation_queue_core.js``, used only when the
// ``importScripts`` at startup failed — see the try/catch there. Kept so
// this path stays self-contained rather than a hard dependency on that
// call succeeding.
//
// SNOW-617: ``nextRowState`` is the transition the drain used to spell out
// inline, here and again in ``mutation_queue.js``. Both now call core's;
// this copy exists for the no-core case alone, and
// ``tests/js/test_sw.js`` runs it and core's over one shared input table
// so a future change to either fails there — the same treatment D3 gave
// ``worseReason`` after it drifted.
const _INLINE_MUTATION_QUEUE_CORE = {
  MAX_ATTEMPTS: 20,
  backoffDelayMs: (attempts) => Math.min(Math.pow(2, attempts), 300) * 1000,
  classifyStatus: (status, doneStatuses, error) => {
    // SNOW-1132: a status the mutation declared as "already applied".
    if (Array.isArray(doneStatuses) && doneStatuses.indexOf(status) !== -1) return 'success';
    if (status >= 200 && status < 300) return 'success';
    if (status === 408 || status === 429) return 'retry';
    // SNOW-1262: core/idempotency.py's in-flight 409 is transient.
    if (status === 409 && error === 'idempotency_in_flight') return 'retry';
    if (status >= 500) return 'retry';
    if (status >= 400) return 'permanent';
    return 'retry';
  },
  isRowEligible: (row, now) =>
    !!row && row.status !== 'failed' && (row.next_attempt_at || 0) <= now,
  nextRowState: (row, outcome, now, detail) => {
    if (outcome === 'success') return { action: 'delete' };
    const attempts = (row && row.attempts ? row.attempts : 0) + 1;
    // SNOW-1262: the response's status and error, when given.
    const recorded = {};
    if (detail) {
      recorded.last_status = detail.status == null ? null : detail.status;
      recorded.last_error = detail.error == null ? null : detail.error;
    }
    if (outcome === 'permanent') {
      return {
        action: 'fail',
        row: Object.assign({}, row, recorded, { attempts, status: 'failed' }),
        reason: 'permanent_4xx',
      };
    }
    if (attempts >= _INLINE_MUTATION_QUEUE_CORE.MAX_ATTEMPTS) {
      return {
        action: 'fail',
        row: Object.assign({}, row, recorded, { attempts, status: 'failed' }),
        reason: 'max_attempts',
      };
    }
    return {
      action: 'reschedule',
      row: Object.assign({}, row, recorded, {
        attempts,
        status: 'retry-scheduled',
        next_attempt_at: now + _INLINE_MUTATION_QUEUE_CORE.backoffDelayMs(attempts),
      }),
    };
  },
  // SNOW-1262: the acknowledgement and failure-detail helpers, mirrored for
  // the same no-core case. test_sw.js holds both copies to core's answers.
  ACK_KEY_PREFIX: 'mutations.ack:',
  DISCARD_NOTICE_KEY: 'mutations.discard-notice',
  failureDetail: (status, body) => ({
    status: typeof status === 'number' ? status : null,
    error: body && typeof body.error === 'string' ? body.error.slice(0, 200) : null,
  }),
  ackRecord: (row, body, now) => {
    if (!row || !row.kind || !row.idempotency_key) return null;
    return {
      key: 'mutations.ack:' + row.idempotency_key,
      value: { kind: row.kind, uuid: body && typeof body.uuid === 'string' ? body.uuid : null, at: now },
    };
  },
};

/**
 * The JSON body of a replay's response, or null (SNOW-1262). Read only to
 * record a route's uuid in its acknowledgement or a refusal's ``error`` on
 * its row; a body that is not JSON costs nothing but those two fields.
 *
 * @param {Response} response
 * @returns {Promise<*>}
 */
async function _replayBody(response) {
  try {
    return await response.json();
  } catch (_e) {
    return null;
  }
}

/**
 * Write a replayed row back unless it has gone meanwhile (SNOW-1262) — the
 * worker's half of ``mutation_queue.js``'s ``_writeBack``, for the same
 * race: a page drain that replayed and deleted this row while the worker
 * waited on its answer must not see it re-created by the worker's stale
 * ``put``. The acknowledgement is checked first (the winner writes it
 * before deleting); then the row is re-read and written in one readwrite
 * transaction, which the browser serialises against the page's.
 *
 * @param {IDBDatabase} db
 * @param {object} row
 * @returns {Promise<boolean>} Whether it was written.
 */
async function _writeBackMutation(db, row) {
  if (row.idempotency_key) {
    try {
      const ack = await new Promise((resolve, reject) => {
        const req = db
          .transaction('meta:app', 'readonly')
          .objectStore('meta:app')
          .get('mutations.ack:' + row.idempotency_key);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error);
      });
      if (ack) return false;
    } catch (_e) {
      // No meta:app on a worker-created DB: no acknowledgement either.
    }
  }
  return new Promise((resolve, reject) => {
    const tx = db.transaction('queue:mutations', 'readwrite');
    const store = tx.objectStore('queue:mutations');
    const read = store.get(row.id);
    read.onerror = () => reject(read.error || new Error('get failed'));
    read.onsuccess = () => {
      if (read.result === undefined) {
        resolve(false);
        return;
      }
      const write = store.put(row);
      write.onerror = () => reject(write.error || new Error('put failed'));
      write.onsuccess = () => resolve(true);
    };
  });
}

/**
 * Put one ``meta:app`` record, best effort (SNOW-1262). A worker-created DB
 * may have no ``meta:app`` store (see ``_openMutationsDb()``), and a write
 * that cannot land must never fail the drain around it.
 *
 * @param {IDBDatabase} db
 * @param {object} record
 * @returns {Promise<boolean>} Whether it was written.
 */
async function _putMetaRecord(db, record) {
  try {
    await _idbPut(db, 'meta:app', record);
    return true;
  } catch (_e) {
    return false;
  }
}

async function _selfDrainMutations() {
  // SNOW-852: not one row is replayed while an offline mode is in force.
  //
  // This needs its own guard and cannot inherit the fetch handler's,
  // because a service worker's own ``fetch()`` does not fire its own
  // ``fetch`` event — the requests below never pass the point where that
  // fix applies. So this path had the same defect for the same reason and
  // would have survived the fix that looked like it covered everything.
  //
  // It is also the harder half to notice: the page-side drain already
  // refuses under a forced mode (``mutation_queue.js``'s
  // ``_networkInUse``), and this runs only when Background Sync fires with
  // no window open at all — a user who closed the tab, on a connection
  // they had asked the app not to spend, with no surface left to show them
  // it was being spent.
  //
  // Returning early leaves every row queued and eligible, which is the
  // state the queue is built around; the next sync or the next page load
  // drains them once the user is back online.
  if (!(await _shouldUseNetwork())) return;

  // Fall back to a hand-rolled version of the shared helpers if
  // importScripts failed at startup — keeps this path self-contained
  // rather than a hard dependency on the earlier try/catch succeeding.
  const core = self.pwaMutationQueueCore || _INLINE_MUTATION_QUEUE_CORE;

  const db = await _openMutationsDb();
  let rows;
  try {
    rows = await _idbGetAll(db, 'queue:mutations');
  } catch (_e) {
    // Store may not exist yet on a brand-new DB — nothing to drain.
    rows = [];
  }

  // SNOW-462: best-effort tab-closed principal guard — see the header
  // comment's "Account-change guard" section. ``meta:app`` may not exist
  // on a worker-created DB (the onupgradeneeded branch above only
  // creates ``queue:mutations``); the try/catch below handles that by
  // leaving ``storedPrincipal`` undefined, which skips the guard entirely
  // rather than discarding every row.
  let storedPrincipal;
  try {
    const meta = await _idbGetAll(db, 'meta:app');
    const row = meta.find((r) => r.key === 'mutations.principal');
    storedPrincipal = row ? row.value : undefined;
  } catch (_e) {
    storedPrincipal = undefined;
  }

  const now = Date.now();
  let successCount = 0;
  let retryableRemaining = false;

  for (const row of rows) {
    // SNOW-462: discard (do not replay) a row stamped for a different
    // principal than the last one the page saw. Skipped entirely when
    // storedPrincipal is undefined (meta:app unavailable) rather than
    // guessing. The delete is wrapped — a rejection here must not
    // propagate to event.waitUntil, which would reschedule the
    // Background Sync and risk an indefinite discard-retry loop; mirrors
    // the page-side _processRow's own guarded delete.
    if (storedPrincipal !== undefined && row.principal !== storedPrincipal) {
      try {
        await _idbDelete(db, 'queue:mutations', row.id);
      } catch (_e) {
        // Non-fatal.
      }
      // SNOW-1262: a row with a ``kind`` is something the user is waiting
      // on (a route drawn offline), and this path has no page to tell. The
      // notice is what the next page load shows them.
      if (row.kind) {
        await _putMetaRecord(db, {
          key: core.DISCARD_NOTICE_KEY || _INLINE_MUTATION_QUEUE_CORE.DISCARD_NOTICE_KEY,
          value: { kinds: [row.kind], at: now },
        });
      }
      continue;
    }

    if (!core.isRowEligible(row, now)) {
      if (row.status !== 'failed') retryableRemaining = true;
      continue;
    }

    let outcome;
    let status = null;
    let body = null;
    try {
      const headers = Object.assign({}, row.headers || {}, {
        'Idempotency-Key': row.idempotency_key,
      });
      const response = await fetch(row.url, {
        method: row.method,
        headers,
        body: row.body != null ? row.body : undefined,
      });
      // SNOW-1132: with the row's declared done statuses, exactly as the
      // page drain does — a forget queued offline and replayed by
      // Background Sync after every tab has closed comes through here.
      status = response.status;
      body = await _replayBody(response);
      // SNOW-1262: with the body's error, so the idempotency middleware's
      // in-flight 409 is retried rather than failed.
      outcome = core.classifyStatus(
        response.status,
        row.done_statuses,
        body && typeof body.error === 'string' ? body.error : null,
      );
    } catch (_networkErr) {
      outcome = 'retry';
    }

    // SNOW-617: the transition is core's. This loop used to spell it out
    // by hand, in parallel with `mutation_queue.js`'s own copy — including
    // a `max_attempts` telemetry payload that, unlike the page's, omitted
    // `attempts` entirely. SNOW-1262: with the response's status and
    // error, so the page can say WHY a row was refused.
    const failureDetail = core.failureDetail || _INLINE_MUTATION_QUEUE_CORE.failureDetail;
    const transition = core.nextRowState(row, outcome, now, failureDetail(status, body));

    if (transition.action === 'delete') {
      // SNOW-1262: the acknowledgement goes down BEFORE the row comes out,
      // so there is no moment at which a reader finds neither — which it
      // would read as "never sent".
      const ackRecord = core.ackRecord || _INLINE_MUTATION_QUEUE_CORE.ackRecord;
      const ack = ackRecord(row, body, now);
      if (ack) await _putMetaRecord(db, ack);
      await _idbDelete(db, 'queue:mutations', row.id);
      successCount += 1;
      continue;
    }

    // SNOW-1262: not if a page drain landed (and deleted) it meanwhile.
    if (!(await _writeBackMutation(db, transition.row))) continue;

    if (transition.action === 'fail') {
      _postTelemetry('pwa.mutation.failed_permanent', {
        method: transition.row.method,
        url: transition.row.url,
        idempotency_key: transition.row.idempotency_key,
        attempts: transition.row.attempts,
        reason: transition.reason,
      });
      continue;
    }

    retryableRemaining = true;
  }

  try {
    db.close();
  } catch (_e) {
    // Non-fatal.
  }

  if (successCount > 0) {
    _postTelemetry('pwa.mutation.drained', { count: successCount, source: 'background_sync' });
  }

  if (retryableRemaining) {
    throw new Error('mutation_queue_retry_pending');
  }
}

/**
 * Dispatch one Background Sync firing for the mutation-queue tag: prefer
 * delegating to an open tab (cheaper, reuses the page's already-wired
 * ``window.pwaDb`` / ``window.pwaTelemetry``); self-drain directly against
 * IndexedDB only when no tab is open at all.
 *
 * Asymmetric retry-rescheduling by design: the no-tab path below (
 * ``_selfDrainMutations``) throws when retryable rows remain, so
 * ``event.waitUntil`` rejects and the browser reschedules the sync itself.
 * The has-open-tabs path here does NOT do that — it resolves as soon as
 * the message is posted, before the page's own ``drain()`` has even run,
 * so there's nothing yet to inspect for "does this need a Background Sync
 * reschedule?". If that drain leaves retryable rows (still-backing-off
 * 5xx/429s), the page's OWN lifecycle triggers — the 30s periodic timer,
 * ``visibilitychange``, and the next ``online`` event — are what carry it
 * forward, not another Background Sync firing. That's an acceptable gap
 * (a tab is open, so those triggers are live), not an oversight.
 *
 * @returns {Promise<void>}
 */
async function _handleMutationSync() {
  const clientsList = await self.clients.matchAll({
    includeUncontrolled: true,
    type: 'window',
  });
  if (clientsList.length > 0) {
    clientsList.forEach((client) => {
      try {
        client.postMessage({ type: 'drain-mutations' });
      } catch (_e) {
        // A torn-down client — not worth retrying for this one message.
      }
    });
    return;
  }
  await _selfDrainMutations();
}

self.addEventListener('sync', (event) => {
  const tag = self.pwaMutationQueueCore ? self.pwaMutationQueueCore.SYNC_TAG : 'mutation-queue';
  if (event.tag !== tag) return;
  event.waitUntil(_handleMutationSync());
});

// ---------------------------------------------------------------------------
// Web Push (spike) — receive + click
// ---------------------------------------------------------------------------
//
// The 'push' event fires when the OS push service delivers a payload to
// this SW. We parse the JSON body the server sent (title, body, url) and
// display a notification. On click we focus an existing tab on the
// payload URL if one is already open, otherwise open a new window.
//
// SNOW-1494: the payload also carries ``receipt``, a signed token the
// worker posts straight back so the server knows this device still shows
// its alerts. A device that stops answering is retired after a few
// unconfirmed alerts (apps/accounts/services/push_health.py).

// Where the delivery receipt goes (``accounts:push_receipt``).
const PUSH_RECEIPT_URL = '/account/push/receipt/';

/**
 * Post a push's delivery receipt, best effort. ``keepalive`` lets the
 * request outlive the worker once the push event settles; no cookies go,
 * since the signed token is the endpoint's only authority. A failure is
 * swallowed: a lost receipt costs one unconfirmed count, never the
 * notification.
 *
 * @param {unknown} receipt The token the push payload carried.
 * @returns {Promise<void>}
 */
function _postPushReceipt(receipt) {
  if (typeof receipt !== 'string' || !receipt) return Promise.resolve();
  try {
    return fetch(PUSH_RECEIPT_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ receipt }),
      credentials: 'omit',
      keepalive: true,
    }).then(
      () => {},
      () => {},
    );
  } catch (_err) {
    return Promise.resolve();
  }
}

/**
 * The body a bulletin push shows, its release time in the phone's own zone
 * (SNOW-1550; the template since SNOW-1622).
 *
 * The server writes the body with the time in the Alps' clock ("Verbier,
 * Val d'Hérens. Released 17:00.") and, when the body names a time, sends
 * the body with ``{time}`` where the time goes (``body_template``) and the
 * release instant (``issued_at``, ISO 8601). Here the time is written in the
 * device's zone, so a London reader sees 16:00. A payload queued before
 * SNOW-1622 carries ``body_lead`` instead, written as "<lead>, 16:00".
 * Anything missing or unparseable keeps the server's ``body``.
 *
 * @param {{body?: string, body_lead?: string, body_template?: string, issued_at?: string}} payload
 *   The push payload.
 * @param {string} [timeZone] The zone to write the time in; the device's
 *   own when omitted (tests pass one).
 * @returns {string} The body to show.
 */
function _pushBody(payload, timeZone) {
  const fallback = payload.body || '';
  const template = payload.body_template;
  if ((!template && !payload.body_lead) || !payload.issued_at) return fallback;
  const released = new Date(payload.issued_at);
  if (Number.isNaN(released.getTime())) return fallback;
  try {
    const time = new Intl.DateTimeFormat(undefined, {
      hour: '2-digit',
      minute: '2-digit',
      // The 24-hour clock the server writes ("17:00"), whatever the locale.
      hourCycle: 'h23',
      timeZone,
    }).format(released);
    if (template) return template.split('{time}').join(time);
    return `${payload.body_lead}, ${time}`;
  } catch (_err) {
    return fallback;
  }
}

// SNOW-1576 — the notification icon. The fallback is the app icon.
const PUSH_ICON = '/static/icons/pwa/icon-192.png';

/**
 * The notification icon for a push: a bulletin alert's tile in the EAWS
 * colour of the highest level it reports (SNOW-1576).
 *
 * The server sends ``level`` (1–5) on a bulletin alert; bin/build-pwa-icons
 * renders ``alert-level-<level>.png`` for each. A push with no level (a
 * test push, a message sent before the key existed), 0, or anything that is
 * not a whole number from 1 to 5 shows the app icon. The icons are not
 * precached: a notification icon is fetched by the browser when it shows
 * the notification, not by the offline shell.
 *
 * @param {unknown} level The payload's ``level``.
 * @returns {string} The icon's path.
 */
function _pushIcon(level) {
  if (typeof level !== 'number' || !Number.isInteger(level)) return PUSH_ICON;
  if (level < 1 || level > 5) return PUSH_ICON;
  return `/static/icons/pwa/alert-level-${level}.png`;
}

self.addEventListener('push', (event) => {
  let payload = { title: 'Snowdesk', body: '', url: '/map/' };
  if (event.data) {
    try {
      payload = { ...payload, ...event.data.json() };
    } catch (_err) {
      payload.body = event.data.text();
    }
  }
  // SNOW-384: pwa.push.received is the client half of the push funnel
  // (server half: pwa.push.sent / pwa.push.gone_410 in push_service.py).
  // One 'push' event = one occurrence, so this fires exactly once per
  // delivered message — naturally idempotent.
  _postTelemetry('pwa.push.received', { url: payload.url });
  const promise = self.registration
    .showNotification(payload.title, {
      body: _pushBody(payload),
      icon: _pushIcon(payload.level),
      // SNOW-874: the badge is NOT a small icon — Android keeps only its
      // alpha channel and tints the result for the status bar. icon-192 has
      // no transparency inside its rounded rect, so the silhouette Android
      // extracted was the whole square and the status bar showed a solid
      // white block. badge-96 is the mountain glyph on transparent.
      badge: '/static/icons/pwa/badge-96.png',
      data: { url: payload.url },
      // SNOW-1622: a bulletin alert's tag is its topic, one per country and
      // day, so a French alert never replaces the Swiss one on the lock
      // screen; anything else keeps the one shared tag.
      tag: payload.tag || 'snowdesk-push',
      // SNOW-874: the tag collapses repeat pushes into one entry, which is
      // what we want — but without renotify a replacement arrives silently,
      // so a second send to a device that already holds one looks like
      // nothing happened at all. On /_push-demo/, where the whole point is
      // to click Send and watch a notification arrive, that reads as a
      // broken pipeline rather than a working one.
      renotify: true,
    })
    .then(() => {
      // SNOW-384: emitted only after showNotification's promise
      // resolves, so a suppressed/failed notification (denied
      // permission, browser quirk) does not falsely report "shown".
      _postTelemetry('pwa.push.shown', { url: payload.url });
    });
  event.waitUntil(Promise.all([promise, _postPushReceipt(payload.receipt)]));
});

/**
 * Whether a notification's target is the Today page (``/today/`` or a dated
 * ``/today/<day>/``), which the map's Today card stands in for (SNOW-1507).
 *
 * @param {string} target The notification's URL.
 * @returns {boolean}
 */
function _opensToday(target) {
  try {
    return new URL(target, self.location.origin).pathname.startsWith('/today/');
  } catch (_err) {
    return false;
  }
}

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const target = event.notification.data?.url || '/map/';
  // SNOW-384: one click = one occurrence. Emitted unconditionally on
  // click, ahead of the focus/openWindow race below, so the signal
  // isn't lost if the focus/navigate branch throws.
  _postTelemetry('pwa.push.opened', { url: target });
  const promise = (async () => {
    const all = await self.clients.matchAll({
      type: 'window',
      includeUncontrolled: true,
    });
    // SNOW-1507: an alert opens Today. With the app already open on the map,
    // bring it forward and open its Today card there (static/js/today_panel.js
    // listens for the message) rather than loading the Today page over it.
    if (_opensToday(target)) {
      for (const client of all) {
        if (new URL(client.url).pathname === '/map/' && 'focus' in client) {
          const focused = await client.focus();
          (focused || client).postMessage({ type: 'open-today' });
          return focused;
        }
      }
    }
    for (const client of all) {
      if (new URL(client.url).pathname === target && 'focus' in client) {
        return client.focus();
      }
    }
    if (self.clients.openWindow) {
      return self.clients.openWindow(target);
    }
    return null;
  })();
  event.waitUntil(promise);
});
