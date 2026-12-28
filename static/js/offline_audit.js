/*
 * static/js/offline_audit.js — read what this device actually holds, and
 * paint the offline-content report (SNOW-907).
 *
 * The collector and the DOM half. ``offline_audit_core.js`` turns the
 * readings into the report; everything that touches Cache Storage,
 * IndexedDB, the service worker or the page is here.
 *
 * ## Two hosts, one module
 *
 * This runs on ``/offline/`` (SNOW-930 moved it off ``/account/settings/``)
 * and on ``static/offline.html`` (the branded fallback page). The second
 * is the point: ``/offline/`` is a normal Django page, and a device that
 * cannot reach the network cannot be relied on to have it cached — the
 * moment a user most needs to know what is stored is the moment the only
 * page they can open is the one telling them nothing is. So this file and
 * its core are warmed into the shell cache on install (``AUDIT_SCRIPTS``,
 * static/js/sw.js), and the offline page loads them by their unhashed
 * ``/static/`` path.
 *
 * Both hosts provide the same markup contract and style it themselves —
 * this module writes classless semantic HTML carrying
 * ``data-audit-status`` and nothing else. A Tailwind class string would
 * be inert on the offline page, whose stylesheet is inline and whose
 * whole design rule is "no external assets".
 *
 * ## The log is one line per check
 *
 * Strictly one, and nothing under it. A row is label and answer, and
 * everything a failing row would want to explain is composed into the
 * summary instead (``composeSummary``). The rule is not stylistic:
 * per-row helper text made this panel three times taller, turned
 * scanning into reading, and repeated one remedy across three rows
 * rather than saying it once. The renderer enforces it by having nowhere
 * to put a second line, and ``tests/js/test_offline_audit.js`` asserts a
 * row never grows one.
 *
 * ## The build is an animation, and says nothing about timing
 *
 * Every reading is taken before a single answer is painted. The rows then
 * fill in on a fixed ``ROW_INTERVAL_MS`` cadence — a reveal, not a
 * measurement, and deliberately carrying no numbers that could be read as
 * one. An earlier cut printed each row's real elapsed time; on any
 * ordinary device that was fifteen rows of ``0.00s``, which looked like
 * precision and conveyed nothing.
 *
 * What the build IS for: the list of questions is on screen in full,
 * unanswered, from the first frame, and the reader watches each one get
 * answered. That is the whole confidence argument — thirteen separate
 * things were asked, and here is each of them being settled — and it is
 * why the skeleton is painted before the answers rather than the rows
 * appearing one at a time out of nothing.
 *
 * ``prefers-reduced-motion`` skips the cadence and paints the answered
 * report in one go. Nothing is lost: the reveal is decoration over a
 * report that is complete before it starts.
 *
 * ## It reads storage, it does not ask another module
 *
 * `pwaBasemapAreas`, `pwaBasemapDownloadCore` and `pwaDb` all expose
 * readers for most of this, and none of them is used here. A report whose
 * job is to catch storage and the app disagreeing must not take the app's
 * word for what storage holds — SNOW-843 was three separate surfaces
 * agreeing an area was downloaded while the map drew nothing. Reading the
 * buckets and the object stores directly is the only way the report can
 * contradict them.
 *
 * It also has to run where those modules are absent. The offline page
 * loads two files; `basemap_download_core.js` alone is 116 KB of tile
 * arithmetic this has no use for.
 *
 * SNOW-1138 is the one place it asks another module anything, and it
 * asks for arithmetic, not for what is stored: which terrain-class tiles
 * an opted-in area's ground implies (`expectedTerrainTiles`), from the
 * same pure function the Manage downloads sheet uses. Optional — where
 * those cores are absent the report makes no claim about class tiles.
 * The same ticket made the report list the pinned buckets no record
 * accounts for (`unrecordedBuckets`), as the sheet does, so the two
 * surfaces no longer disagree about what is downloaded.
 *
 * ## Never writes
 *
 * Every read is opened read-only and the one action — warming the map
 * page into the shell cache — goes through the worker's existing
 * ``warm-cache`` message rather than writing a cache entry from here.
 * A diagnostic that changes what it is diagnosing is worse than none.
 *
 * SNOW-912: that message now warms the page's own same-origin scripts and
 * stylesheets alongside its HTML, because a page whose JavaScript is
 * missing does not open — so saving the HTML alone would have moved this
 * report's own "The app opens" row to Yes while leaving the user with
 * exactly the failure the row exists to catch.
 */

(function () {
  'use strict';

  var ROOT_SELECTOR = '[data-offline-audit]';
  var SHELL_CACHE_PREFIX = 'snowdesk-shell-';
  var PINNED_CACHE_PREFIX = 'snowdesk-basemap-pinned-';
  // SNOW-1058: the PASSIVE browsing cache — `sw.js`'s `BASEMAP_CACHE`,
  // which `_basemapStaleWhileRevalidate` fills as the user looks at the
  // map and SNOW-1060 trims by tile count. Named here rather than read
  // from the worker for the reason every other name in this block is:
  // this file reads storage directly, and must run without the worker.
  var PASSIVE_BASEMAP_CACHE = 'snowdesk-basemap-v1';
  var DB_NAME = 'snowdesk-pwa-v1';

  // The stores whose depth the report states. Not every store in db.js:
  // `queue:events` is the telemetry buffer and `log:*` are diagnostics,
  // neither of which is content the user would miss offline.
  var DATA_STORES = [
    'data:favourites',
    'data:device_saves',
    'data:device_routes',
    'data:map_overlays',
    'data:panel_rows',
  ];

  // How long to wait for the worker to name its own cache version before
  // falling back to reading every shell cache present. Short because the
  // reply is a postMessage round trip to a worker that is, by definition,
  // already running — and because the fallback is correct, just less
  // precise.
  var VERSION_PROBE_MS = 1500;

  // SNOW-925 review: the bound on the two manifest fetches the per-row
  // sync control derives its plan from. `pwaWarmCache` settles on the
  // worker's own budget; these do not go through it, and without a bound
  // a connection that stalls without rejecting leaves the operation
  // pending — the button disabled, the status line mid-sentence, and the
  // verification re-run never reached. Generous next to the read budgets
  // below because this is a deliberate press over a real network rather
  // than a storage probe, and it is a ceiling on a hang, not a target.
  var MANIFEST_FETCH_BUDGET_MS = 15000;

  // How long between one row's answer and the next. Thirteen rows plus
  // however many downloads, at 70ms, is about a second — long enough to
  // read as deliberate, short enough that nobody waits for it. It is an
  // animation over an already-finished report; see the header.
  var ROW_INTERVAL_MS = 70;

  // Every reading this module takes is time-bounded, for the reason
  // docs/decisions/bounded-offline-read-paths.md gives for bounding every
  // read path in sw.js: storage in trouble HANGS, it does not reject. An
  // IndexedDB request whose event never fires and a `caches.match` that
  // never settles have no catch branch — the `await` simply never returns
  // — so every `try`/`catch` below is written against a failure mode the
  // broken device does not have.
  //
  // That is not hypothetical. This panel was reported reading "Checking…"
  // for ever on an iPad whose owner had just had to reset local data
  // after an update left the app frozen and insisting it was offline —
  // and in the same screenshot the reset panel beside it, which reads the
  // same two stores through entirely different code, was stuck on
  // "Loading…". Two surfaces, one unbounded await each, both silent.
  //
  // A diagnostic that hangs on exactly the devices it exists for is worse
  // than no diagnostic. So this file may take longer than it likes, but
  // it always finishes, and it always says which readings it could not
  // take.
  var READ_BUDGET_MS = 4000;

  // The whole collection. A healthy device with four hundred cache
  // entries finishes well inside a second; this is the point past which
  // the answer is "this device's storage is not answering", which is
  // itself a finding and has to be painted rather than waited out.
  var COLLECT_BUDGET_MS = 20000;

  // Consecutive overruns after which the run stops asking, exactly as
  // sw.js's OFFLINE_LATCH_THRESHOLD stops it asking the network. Without
  // it a device with a wedged IndexedDB and twelve downloads pays
  // READ_BUDGET_MS per read and takes the full COLLECT_BUDGET_MS to say
  // so. Any reading that lands resets the count, so one slow read never
  // latches a run on its own.
  var READ_LATCH_THRESHOLD = 3;

  /**
   * One run's read budget: its deadline, the readings that overran it,
   * and the latch.
   *
   * @returns {{deadline: number, timedOut: string[], consecutive: number,
   *   latched: boolean}}
   */
  function createBudget() {
    return {
      deadline: Date.now() + COLLECT_BUDGET_MS,
      timedOut: [],
      consecutive: 0,
      latched: false,
    };
  }

  /**
   * Record one overrun, and latch the run after enough of them.
   *
   * @param {Object} budget
   * @param {string} label Which reading — it reaches the reader, in the
   *   copied report, as the list of what could not be checked.
   * @returns {void}
   */
  function recordOverrun(budget, label) {
    if (budget.timedOut.indexOf(label) < 0) budget.timedOut.push(label);
    budget.consecutive += 1;
    if (budget.consecutive >= READ_LATCH_THRESHOLD) budget.latched = true;
  }

  /**
   * Take one reading under the budget.
   *
   * Resolves with ``fallback`` rather than rejecting, on three paths: the
   * work threw, the work rejected, or the work never settled. Only the
   * third counts towards the latch — a device that answers "no" is
   * answering, and latching on a rejection would stop a run that is
   * working perfectly well.
   *
   * The fallback must mean "could not read", never "read, and there is
   * nothing there". The report's oldest rule is that an unknown is not a
   * No (see the module header of offline_audit_core.js), and a bound that
   * fell back to an absence would print "The app will not open" over an
   * app that opens perfectly.
   *
   * @param {Object} budget
   * @param {string} label
   * @param {function(): *} work
   * @param {*} fallback
   * @returns {Promise<*>}
   */
  function bounded(budget, label, work, fallback) {
    if (budget.latched || Date.now() >= budget.deadline) {
      recordOverrun(budget, label);
      return Promise.resolve(fallback);
    }
    var promise;
    try {
      promise = work();
    } catch (_err) {
      budget.consecutive = 0;
      return Promise.resolve(fallback);
    }
    if (!promise || typeof promise.then !== 'function') {
      budget.consecutive = 0;
      return Promise.resolve(promise === undefined ? fallback : promise);
    }
    var remaining = Math.max(
      0,
      Math.min(READ_BUDGET_MS, budget.deadline - Date.now()),
    );
    return new Promise(function (resolve) {
      var settled = false;
      var timer = setTimeout(function () {
        if (settled) return;
        settled = true;
        recordOverrun(budget, label);
        resolve(fallback);
      }, remaining);
      var finish = function (value) {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        budget.consecutive = 0;
        resolve(value);
      };
      promise.then(finish, function (_err) {
        finish(fallback);
      });
    });
  }

  // SNOW-620: server-translated copy where a template provides it, the
  // English literal everywhere else. `pwaStrings` is not loaded on the
  // offline page, so the fallbacks are not a safety net there — they are
  // the copy, exactly as every other string on that page is.
  //
  // Four families:
  //   section-* / label-*   the log's section rules and its left column
  //   the answers           what a row's right column says
  //   note-*                one standalone clause for the summary
  //   group-* / effect-*    the parts the summary composes into a single
  //                         sentence when several Nos share one remedy
  var FALLBACKS = {
    'section-access': 'Getting in',
    'section-map': 'The map',
    'section-content': 'Your content',

    'row-offline-support': 'Offline support is installed',
    'row-network-use': 'The app may use the network',
    'row-app-opens': 'The app opens',
    'row-app-looks-right': 'The app looks right',
    'row-danger-ratings': 'Danger ratings',
    'row-region-shapes': 'Region outlines',
    'row-basemap': '%(name)s',
    'row-basemap-current': '%(name)s (on screen)',
    'row-bulletins': 'Bulletins you have opened',
    'row-region-sheets': 'Region details for downloaded days',
    'row-saved-places': 'Your saved places',
    'row-routes': 'Your routes',
    'row-reports': 'Community observations',
    'row-weather': 'Weather',

    'basemap-openfreemap_liberty': 'OpenFreeMap',
    'basemap-swisstopo_winter': 'Winter map',
    'basemap-swisstopo_light': 'Swisstopo light (CH)',
    'basemap-ign_plan': 'IGN (FR)',
    'basemap-basemap_at': 'basemap.at (AT)',

    'answer-yes': 'Yes',
    'answer-no': 'No',
    'answer-unknown': '—',
    'answer-pending': '…',
    // SNOW-1483: the network row's `info` answers, one per state.
    'answer-info-forced': 'Offline mode on',
    'answer-info-latched': 'No signal',

    'note-sw-unsupported': 'this browser has no offline mode at all',
    'note-sw-starting': 'offline mode is starting up and will be ready on the next load',
    'note-sw-absent': 'offline mode has not been set up on this device',
    // SNOW-922: the user's own switch, and the worker's own latch. Two
    // different Nos with two different remedies — one is a control to
    // press, the other lifts itself — so they never share a clause.
    'note-network-forced':
      'Offline mode is switched on, so the app will not call the server even with a signal',
    'note-network-latched':
      'the app stopped calling the server after it went unanswered, and will try again on its own',
    'note-other-account': 'the saved copy belongs to %(stamped)s',
    'note-basemap-unstyled':
      'the %(name)s map style is not saved, so nothing drawn on it will appear',
    // SNOW-1058: the passive cache is trimmed by Snowdesk's own count cap
    // as the user browses (SNOW-1060), not by the device running short of
    // room — so none of these three says "when the device needs the space".
    'note-basemap-downloads-only':
      'outside your downloads the %(name)s map is only what you have browsed, and older areas drop out as you look at new ones',
    'note-basemap-browsed-only':
      'the %(name)s map is only what you have browsed — it is not saved, and older areas drop out as you look at new ones',
    'note-basemap-style-only':
      'only the %(name)s map style is saved, not the map itself — download the map to see it offline',
    'note-no-bulletins': 'no bulletin has been opened on this device yet',
    'note-no-region-sheets': 'no downloaded area has saved its region details yet',
    'note-empty-region-sheets': 'no area is downloaded, so there are no region details to save',
    'note-no-favourites': 'none of your saved places has been loaded here yet',
    'note-no-routes': 'none of your routes has been loaded on this device',
    'note-no-reports': 'community observations have not been loaded on this device',
    'note-no-weather': 'the weather overlay has not been opened on this device',
    // SNOW-914: the row is readable and there is simply nothing in it —
    // neither a capability nor a fault, so neither Yes nor No.
    'note-empty-favourites': 'you have not saved any places yet',
    'note-empty-routes': 'you have not uploaded any routes yet',
    'note-empty-reports': 'there are no community observations in what has been loaded here',
    'note-empty-weather': 'the weather that was loaded here holds nothing to draw',

    'effect-styles': 'will look plain',
    'effect-ratings': 'will show no danger ratings',
    'effect-shapes': 'will draw no region outlines',
    'group-open-map-lead': 'Without a signal the app %(effects)s.',
    'group-open-map-remedy': 'Opening the map once while connected fixes %(count)s.',
    // SNOW-1308: the area notes and the content-age group sentences
    // (SNOW-926/1138) moved with the download rows to the `/offline/`
    // panels, which say the same per area (offline_journey.js).

    'principal-anonymous': 'a signed-out visitor',
    'principal-account': 'account %(id)s…',
    'principal-unknown': 'an unknown account',

    'verdict-ok': 'Everything you need is on this device.',
    'verdict-partial': 'The app will open, but not everything will be there.',
    'verdict-unchecked':
      'The app will open, but some things could not be checked on this device.',
    'verdict-no-worker': 'This device is not set up for offline use yet.',
    'verdict-forced-lockout':
      'Offline mode is on and the app is not saved here, so it will not open. ' +
      'Switch Offline mode off to reconnect.',
    'verdict-no-page':
      'The app will not open without a signal. Open the map once while connected.',
    'verdict-other-account':
      'The saved app belongs to another account. Open the map once while connected.',
    'verdict-no-map': 'The app opens, but there is no map to show in it.',
    'verdict-browsed-only':
      'The map shows what you have looked at, but nothing is downloaded. ' +
      "Download the map to ensure it isn't overwritten or deleted.",
    'verdict-downloads-broken': 'The app opens, but none of your downloads will draw.',
    'verdict-failed': 'This check could not run on this device.',

    'note-storage-slow':
      'this device’s storage stopped answering part way through, so the rows marked — were not checked',

    'notes-sentence': 'Also worth knowing: %(notes)s.',
    'list-pair': '%(first)s and %(last)s',
    'list-join': '%(first)s, %(rest)s',
    'count-one': 'it',
    'count-two': 'both',
    'count-many': 'all of them',

    'counts-line': '%(yes)s of %(total)s available offline',
    'counts-line-blocked': '%(yes)s of %(total)s saved, none of it reachable yet',

    running: 'Checking…',
    copied: 'copied',
    'copy-failed': 'copy failed',
    saving: 'Saving the app…',
    saved: 'Saved. Re-checking…',
    'save-failed': 'That could not be saved. Try again while connected.',
    'check-failed': 'The check could not run. Copy the report and send it in.',
    // SNOW-925: Sync now's status line. The control itself is on the
    // `/offline/` panels since SNOW-1308, and carries its own label there.
    completing: 'Saving this area’s bulletins and weather…',
    completed: 'Saved. Re-checking…',
    'complete-failed':
      'Not everything could be saved. Re-checking what landed.',
    // SNOW-1141: `?sync=all`, the network menu's "Get ready for offline"
    // handed to this page. The same sentences as the menu's own (the same
    // msgids, rendered in this page's template), worded by
    // `offline_ready_core.js`'s `describe` / `progressText`.
    'ready-running': 'Getting ready…',
    'ready-progress': 'Getting ready… (%(n)s of %(total)s)',
    'ready-all': 'Ready — %(total)s areas up to date',
    'ready-all-one': 'Ready — 1 area up to date',
    'ready-some': '%(ready)s of %(total)s ready',
    'queue-waiting': '%(n)s changes still waiting to send',
    'queue-waiting-one': '1 change still waiting to send',
    // SNOW-1415: what one area's sync is fetching now (`progressText`).
    'sync-stage-bulletins': 'Saving bulletins… (%(n)s of %(total)s)',
    'sync-stage-weather': 'Saving weather… (%(n)s of %(total)s)',
    'sync-stage-things': 'Saving your trips and pins… (%(n)s of %(total)s)',
  };

  /**
   * The translated copy for this surface, or the English fallbacks.
   *
   * @returns {Record<string, string>}
   */
  function strings() {
    if (self.pwaStrings && typeof self.pwaStrings.read === 'function') {
      return self.pwaStrings.read('offline-audit-strings-template', FALLBACKS);
    }
    return FALLBACKS;
  }

  /**
   * Every Cache Storage bucket name.
   *
   * ``null`` — not ``[]`` — where the API is absent or the listing fails,
   * because the two are different findings and the report says so. A
   * device whose Cache Storage cannot be listed has not been checked; one
   * that lists no buckets has been checked and holds nothing. Returning
   * ``[]`` for both is how "we could not look" becomes "the app will not
   * open".
   *
   * @returns {Promise<string[]|null>}
   */
  async function cacheNames() {
    try {
      if (!self.caches || typeof self.caches.keys !== 'function') return null;
      return await self.caches.keys();
    } catch (_err) {
      return null;
    }
  }

  /**
   * Ask the controlling worker which shell cache it is using.
   *
   * ``sw.js`` answers the bare ``'version'`` message with its
   * ``CACHE_VERSION``, which IS the cache name. Worth the round trip
   * because ``activate`` deletes stale shell caches but a worker that has
   * installed and not yet activated leaves two on disk — and reading the
   * wrong one would report a page as saved that the live worker will
   * never serve.
   *
   * @returns {Promise<string|null>} Null on timeout, no controller, or no
   *   service-worker support at all.
   */
  function liveShellCacheName() {
    return new Promise(function (resolve) {
      var controller =
        'serviceWorker' in navigator ? navigator.serviceWorker.controller : null;
      if (!controller) {
        resolve(null);
        return;
      }
      var settled = false;
      var finish = function (value) {
        if (settled) return;
        settled = true;
        navigator.serviceWorker.removeEventListener('message', onMessage);
        resolve(value);
      };
      var onMessage = function (event) {
        if (event.data && event.data.type === 'version') {
          finish(event.data.version || null);
        }
      };
      navigator.serviceWorker.addEventListener('message', onMessage);
      setTimeout(function () {
        finish(null);
      }, VERSION_PROBE_MS);
      try {
        controller.postMessage('version');
      } catch (_err) {
        finish(null);
      }
    });
  }

  /**
   * Whether a cached URL is a page rather than a file, by path shape.
   *
   * The cheap half of the classification: anything the core calls a
   * ``page`` is worth opening to read its principal stamp, and nothing
   * else is. On a device holding hundreds of hashed asset entries, that
   * is the difference between a handful of ``cache.match`` calls and one
   * per entry.
   *
   * @param {string} url
   * @returns {boolean}
   */
  function looksLikePage(url) {
    var core = self.pwaOfflineAuditCore;
    return !!core && core.classifyEntry(url) === 'page';
  }

  // SNOW-913: where map_state.js keeps the visitor's basemap choice. Named
  // here rather than imported because this module runs on static/offline.html
  // too, where map_state.js is not loaded — the same reason every other
  // reading in this file is taken from storage directly.
  var BASEMAP_STORAGE_KEY = 'snowdesk.map.basemap';

  /**
   * The basemap the reader is looking at (SNOW-913).
   *
   * The stored choice, or the deployed default the host page was rendered
   * with when nobody has chosen. ``localStorage`` is written only when
   * someone opens the picker and picks, so an untouched device has no key
   * and is looking at ``settings.BASEMAP``.
   *
   * Null on ``offline.html``, which is a static file with no server to ask
   * for that default: the report then names no current basemap rather than
   * guessing at one, which is the same rule every other reading here
   * follows.
   *
   * @param {HTMLElement|null} root The panel element, which carries the
   *   deployed default as ``data-default-basemap-key`` where a server
   *   rendered it.
   * @param {{keys: string[], fallback: string|null}|null} catalogue The
   *   basemaps the CACHED map page offers, read out of its own markup — the
   *   set the map's own resolution will run against.
   * @returns {string|null}
   */
  function selectedBasemap(root, catalogue) {
    var stored = null;
    try {
      stored = self.localStorage ? self.localStorage.getItem(BASEMAP_STORAGE_KEY) : null;
    } catch (_err) {
      // A private window, or site data blocked outright. Falls through to
      // the default, which is still true for a device that cannot remember
      // a choice.
      stored = null;
    }
    var core = self.pwaOfflineAuditCore;
    var serverDefault = root ? root.getAttribute('data-default-basemap-key') : null;
    if (!core) return stored || serverDefault || null;
    // Resolved the way the map resolves it: a stored key the cached page's
    // picker no longer offers is not what the map will show — it falls back
    // to the deployed default and leaves the preference behind.
    return core.resolveBasemap(catalogue, stored, serverDefault);
  }

  /**
   * Whether a cached URL is the map page, by pathname.
   *
   * Query dropped, for the reason the core's ``pages()`` drops it: the map
   * writes ``?d=YYYY-MM-DD`` with ``history.replaceState`` while the user
   * scrubs, and those URLs are never fetched and never cached.
   *
   * @param {string} url
   * @param {string} mapPath
   * @returns {boolean}
   */
  function isMapPage(url, mapPath) {
    try {
      return new URL(url, self.location.origin).pathname === mapPath;
    } catch (_err) {
      return false;
    }
  }

  /**
   * Every entry in the shell cache, with a principal stamp on the pages,
   * and a handle on every copy of the map page (SNOW-912).
   *
   * The map page's body is read because "The app opens" has to be an
   * answer about THAT page. A device holding the HTML and none of its
   * JavaScript opens to a blank frame, and the row read Yes on a count of
   * any cached script at all — a count two precached audit modules make
   * true on every device.
   *
   * The body is NOT read here. Several entries can share the map's path —
   * ``/map/`` and any ``/map/?…`` link that was navigated to — and which
   * one the app would open depends on the account, which is read later.
   * Reading the first in cache order read the OLDEST copy: on 30 Nov 2026
   * a ``/map/?…`` page saved before 5 Nov, carried across every update
   * since, made the row say No over five scripts that no longer exist,
   * while the ``/map/`` the app opens had every script it needs.
   * ``readMapPage`` reads the copy the core judges instead.
   *
   * @param {string[]} names Which shell caches to read. More than one
   *   means the worker did not answer and every candidate is being read,
   *   which overstates rather than understates.
   * @param {string} mapPath
   * @returns {Promise<{entries: Array<{url: string, isPage: boolean,
   *   principal: string|null}>, mapCopies: Array<{entry: Object,
   *   cache: Cache, request: Request}>, complete: boolean,
   *   pagesComplete: boolean}>}
   */
  async function readShellEntries(names, mapPath, budget) {
    var entries = [];
    var mapCopies = [];
    // Two different kinds of incompleteness, because they cost different
    // rows and conflating them would send five rows to unknown over one
    // unread page body.
    //
    // `complete` is the LISTING: the buckets opened and their keys read.
    // A partial listing cannot answer anything at all — the entry that
    // would have answered it may be in the part that never arrived.
    var complete = true;
    // `pagesComplete` is the per-page reads inside an intact listing: a
    // `match` or a body that did not come back. The entry list is still
    // good, so the rows read off URLs alone are still answerable; what is
    // not is anything needing a page's stamp or its contents.
    var pagesComplete = true;
    for (var i = 0; i < names.length; i += 1) {
      var cache = await bounded(
        budget,
        'caches.open',
        (function (name) {
          return function () {
            return self.caches.open(name);
          };
        })(names[i]),
        null,
      );
      if (!cache) {
        complete = false;
        continue;
      }
      var requests = await bounded(
        budget,
        'shell.keys',
        (function (target) {
          return function () {
            return target.keys();
          };
        })(cache),
        null,
      );
      if (!requests) {
        complete = false;
        continue;
      }
      for (var j = 0; j < requests.length; j += 1) {
        var url = requests[j].url;
        var isPage = looksLikePage(url);
        var principal = null;
        // SNOW-1308: a trip's route.geojson and a pin's place sheet are
        // served offline only under the stamp of the account they were
        // cached for, as a page is — so the area panels need their stamp
        // too. Read in the same pass: one walk, one bounded `match` each.
        var scopedCore = self.pwaOfflineAuditCore;
        var scoped =
          isPage ||
          !!(scopedCore && typeof scopedCore.isPrincipalScoped === 'function' &&
            scopedCore.isPrincipalScoped(url));
        var stampUnread = false;
        if (scoped) {
          // One bounded `match` per page. This is the loop that made the
          // panel unusable on the reported device: a shell cache holds
          // every page the user has visited, and an unbounded `match`
          // anywhere in it stops the whole report for ever rather than
          // costing one row its answer.
          var response = await bounded(
            budget,
            'shell.match',
            (function (target, request) {
              return function () {
                return target.match(request);
              };
            })(cache, requests[j]),
            null,
          );
          // `null` is the bound's fallback and `undefined` is a genuine
          // miss, and the difference matters more here than anywhere: an
          // entry with no stamp is one the worker REFUSES to serve, so a
          // timed-out `match` read as an unstamped page would tell the
          // user "the saved copy belongs to another account" about a page
          // stamped for them all along.
          if (response === null) {
            stampUnread = true;
            // Only a PAGE's unread stamp costs the report's page rows; a
            // route's or a sheet's costs that one item its answer.
            if (isPage) pagesComplete = false;
          }
          // The same header ``sw.js``'s ``_principalMatches`` reads.
          try {
            principal = response ? response.headers.get('X-SW-Principal') : null;
          } catch (_err) {
            principal = null;
          }
        }
        entries.push(
          scoped && !isPage
            ? { url: url, isPage: false, principal: principal, scoped: true, stampUnread: stampUnread }
            : isPage
              ? { url: url, isPage: true, principal: principal, stampUnread: stampUnread }
              : { url: url, isPage: false, principal: principal },
        );
        if (isPage && isMapPage(url, mapPath)) {
          mapCopies.push({ entry: entries[entries.length - 1], cache: cache, request: requests[j] });
        }
        // The latch, checked inside the hot loop rather than only between
        // caches: a shell cache can hold hundreds of pages, and a device
        // whose Cache Storage has stopped answering must not pay
        // READ_BUDGET_MS for each of them.
        if (budget.latched) {
          complete = false;
          break;
        }
      }
      if (budget.latched) {
        complete = false;
        break;
      }
    }
    return {
      entries: entries,
      mapCopies: mapCopies,
      complete: complete,
      pagesComplete: pagesComplete,
    };
  }

  /**
   * What the copy of the map page the app would open asks for: its
   * scripts and stylesheets, the day it opens on and its basemap picker
   * (SNOW-912, SNOW-913, SNOW-914).
   *
   * The copy is the one the core's ``mapPageEntry`` judges — the first the
   * worker would serve this account, else the searchless page, else the
   * first — so the dependencies are read off the same page the row's
   * verdict names. See ``readShellEntries`` for what reading the first
   * copy in cache order got wrong.
   *
   * The body is fetched with a fresh bounded ``match`` rather than kept
   * from the listing pass: a ``Response`` body can be read once, and
   * holding every copy's response open to read one of them is a cost paid
   * for nothing.
   *
   * @param {Array<{entry: Object, cache: Cache, request: Request}>} copies
   * @param {Array<Object>} entries
   * @param {string} mapPath
   * @param {string|null} currentPrincipal
   * @param {Object} budget
   * @returns {Promise<{mapDependencies: string[]|null, mapDay: string|null,
   *   mapBasemaps: Object|null, bodyUnread: boolean}>}
   *   ``mapDependencies`` is null when there is no map page to read, or
   *   when its body could not be read — which the core answers No to
   *   rather than guessing.
   */
  async function readMapPage(copies, entries, mapPath, currentPrincipal, budget) {
    var none = { mapDependencies: null, mapDay: null, mapBasemaps: null, bodyUnread: false };
    var core = self.pwaOfflineAuditCore;
    if (!core || !copies.length) return none;
    var chosen = core.mapPageEntry(entries, mapPath, currentPrincipal);
    var copy = null;
    for (var i = 0; i < copies.length; i += 1) {
      if (copies[i].entry === chosen) copy = copies[i];
    }
    if (!copy) return none;
    var response = await bounded(
      budget,
      'shell.match',
      function () {
        return copy.cache.match(copy.request);
      },
      null,
    );
    if (!response) return Object.assign({}, none, { bodyUnread: response === null });
    // `.text()` on the response itself, NOT on a `clone()`: `clone()` tees
    // the stream, which is one of the few constructs in this file that can
    // leave a body pending indefinitely rather than failing.
    var html = await bounded(
      budget,
      'shell.body',
      function () {
        return response.text();
      },
      null,
    );
    // `text()` always resolves a string, so a null is the bound and nothing
    // else. Without this the core reads `mapDependencies: null` as "body
    // unreadable", which is a No — and warming, the remedy it then offers,
    // fixes nothing about a read that simply did not come back.
    if (typeof html !== 'string') return Object.assign({}, none, { bodyUnread: true });
    try {
      return {
        mapDependencies: core.pageDependencies(html, self.location.origin),
        // SNOW-914: and the day that page will open on, which is the day
        // whose ratings it will ask the cache for.
        mapDay: core.pageDay(html),
        // SNOW-913: and the basemaps its picker offers, which is the
        // catalogue the map's own choice-resolution runs against.
        mapBasemaps: core.pageBasemaps(html),
        bodyUnread: false,
      };
    } catch (_err) {
      return none;
    }
  }

  /**
   * Open the app database read-only, without ever creating or upgrading
   * it.
   *
   * Opening with no version means the request never triggers an upgrade,
   * so this cannot race ``db.js``'s own migrations or leave a
   * half-created schema behind. Where ``indexedDB.databases()`` exists the
   * open is skipped entirely for a device that has no database yet —
   * otherwise a bare open would CREATE an empty one, which is a write, and
   * this file does not write.
   *
   * @returns {Promise<IDBDatabase|null>}
   */
  async function openDb(budget) {
    if (!self.indexedDB) return null;
    // `databases()` is a read like any other, and on WebKit it is one of
    // the calls that hangs rather than rejecting when the store is
    // wedged. Bounded, and a bound that expires falls through to the open
    // — which is exactly what happens everywhere the method was never
    // implemented, so the degraded path is the pre-existing one.
    var present = await bounded(
      budget,
      'indexeddb.databases',
      function () {
        if (typeof self.indexedDB.databases !== 'function') return null;
        return self.indexedDB.databases();
      },
      null,
    );
    if (Array.isArray(present)) {
      var found = present.some(function (entry) {
        return entry && entry.name === DB_NAME;
      });
      if (!found) return null;
    }
    return await bounded(
      budget,
      'indexeddb.open',
      function () {
        return new Promise(function (resolve) {
          var request;
          try {
            request = self.indexedDB.open(DB_NAME);
          } catch (_err) {
            resolve(null);
            return;
          }
          request.onsuccess = function () {
            var db = request.result;
            // A versionless open joins the connection queue, so this
            // connection is now something another context's upgrade can
            // block on — db.js's own migration after an app update, or
            // the worker's. Holding it while a report animates would
            // wedge the very upgrade the user needs; letting go is free,
            // because every read here has already been taken by then.
            if (db) {
              db.onversionchange = function () {
                try {
                  db.close();
                } catch (_err2) {
                  // Non-fatal.
                }
              };
            }
            resolve(db);
          };
          request.onerror = function () {
            resolve(null);
          };
          // Fires only for an upgrade this open is holding up, which a
          // versionless open never is. Kept because the reverse — an open
          // queued BEHIND someone else's upgrade — fires nothing at all,
          // and is the case the bound above is really for.
          request.onblocked = function () {
            resolve(null);
          };
        });
      },
      null,
    );
  }

  /**
   * One record from ``meta:app``, by key.
   *
   * @param {IDBDatabase} db
   * @param {string} key
   * @returns {Promise<*>} The row's ``value``, or null for a missing row,
   *   a missing store, or any failure.
   */
  function readMeta(db, key) {
    return new Promise(function (resolve) {
      try {
        if (!db.objectStoreNames.contains('meta:app')) {
          resolve(null);
          return;
        }
        var request = db
          .transaction('meta:app', 'readonly')
          .objectStore('meta:app')
          .get(key);
        request.onsuccess = function () {
          resolve(request.result ? request.result.value : null);
        };
        request.onerror = function () {
          resolve(null);
        };
      } catch (_err) {
        resolve(null);
      }
    });
  }

  /**
   * How many rows a store holds.
   *
   * @param {IDBDatabase} db
   * @param {string} name
   * @returns {Promise<number|null>} Null where the store does not exist or
   *   cannot be read — which the report prints as unknown, never as zero.
   */
  function countStore(db, name) {
    return new Promise(function (resolve) {
      try {
        if (!db.objectStoreNames.contains(name)) {
          resolve(null);
          return;
        }
        var request = db.transaction(name, 'readonly').objectStore(name).count();
        request.onsuccess = function () {
          resolve(Number(request.result));
        };
        request.onerror = function () {
          resolve(null);
        };
      } catch (_err) {
        resolve(null);
      }
    });
  }

  /**
   * ``countStore``, under the budget.
   *
   * Its own helper only because the count is taken for four stores and
   * the closure-per-store is the part that is easy to get wrong in a
   * loop.
   *
   * @param {Object} budget
   * @param {IDBDatabase} db
   * @param {string} name
   * @returns {Promise<number|null>} Null for a store that does not exist,
   *   cannot be read, or did not answer — all three of which the report
   *   prints as unknown rather than as zero.
   */
  function boundedStore(budget, db, name) {
    return bounded(
      budget,
      'store:' + name,
      function () {
        return countStore(db, name);
      },
      null,
    );
  }

  /**
   * What each ``data:map_overlays`` row actually holds (SNOW-914/915).
   *
   * The key alone used to be the answer — 'weather' being present made
   * "will the weather show" a Yes. It does not: ``getOverlay`` in
   * map_overlay_offline_cache.js returns null for a row whose
   * ``principal`` does not match the account signed in now (favourites and
   * routes are account-scoped), and a row holding an empty
   * FeatureCollection draws nothing at all. Both read as Yes and showed
   * the user nothing.
   *
   * @param {IDBDatabase} db
   * @param {string} name
   * @returns {Promise<Record<string, {features: number|null,
   *   principal: string|null}>>} Empty where the store cannot be read.
   *   ``features`` is null when the row holds no readable
   *   FeatureCollection, which answers unknown rather than either way.
   */
  function readOverlayRows(db, name) {
    return new Promise(function (resolve) {
      try {
        if (!db.objectStoreNames.contains(name)) {
          resolve({});
          return;
        }
        var request = db.transaction(name, 'readonly').objectStore(name).getAll();
        request.onsuccess = function () {
          var rows = {};
          (request.result || []).forEach(function (row) {
            if (!row || !row.key) return;
            var features =
              row.geojson && Array.isArray(row.geojson.features)
                ? row.geojson.features.length
                : null;
            rows[String(row.key)] = {
              features: features,
              // Undefined on a public resource, which never carries one;
              // null on an account row written before SNOW-493. The core
              // tells the two apart — an absent stamp on an account-scoped
              // resource is one `getOverlay` refuses.
              principal: row.principal === undefined ? undefined : row.principal,
            };
          });
          resolve(rows);
        };
        request.onerror = function () {
          resolve({});
        };
      } catch (_err) {
        resolve({});
      }
    });
  }

  /**
   * What each ``data:panel_rows`` row holds, by panel (SNOW-950).
   *
   * The store holds one row per PANEL — 'observations', 'routes' — so the
   * key is a third of the answer: a row count would say two and mean
   * nothing. The second third is the principal, for the reason
   * ``readOverlayRows`` above reads one. Each panel's own module refuses a
   * row stamped for another account (``observations_offline.js`` /
   * ``routes_offline.js`` compare the stored value untouched), so a row
   * from another session is on the device and unreadable — and the key
   * alone would have called it a Yes.
   *
   * The last third is what the body HOLDS. The idle warm persists a
   * successful list response whether or not the user has anything to
   * list, so a user with no routes still carries a row — one whose body is
   * the panel's empty clause and nothing else. That row is the
   * ``features: 0`` of the overlays: readable, and not content. Every
   * panel row is a ``<li>`` (includes/_ugc_panel_row.html, the one shape
   * all four panels render), so the body is parsed and its ``<li>``
   * elements counted; the empty clause is a ``<p>`` and counts nothing.
   *
   * @param {IDBDatabase} db
   * @param {string} name
   * @returns {Promise<Record<string, {principal: string|null,
   *   rows: number|null}>>} ``{}`` where the store does not exist or
   *   cannot be read. ``principal`` is undefined on a row written before
   *   SNOW-661 stamped one — the same convention ``readOverlayRows`` uses,
   *   and the core reads an absent stamp the way the panels do. ``rows``
   *   is null when the body is not a string, which the core reads as
   *   unreadable rather than as empty.
   */
  /**
   * How many rows a panel's stored body renders.
   *
   * @param {unknown} body The row's ``body`` — the list response, verbatim.
   * @returns {number|null} The count of ``<li>`` elements, or null when
   *   the body is not a string or cannot be parsed.
   */
  function countPanelRows(body) {
    if (typeof body !== 'string') return null;
    try {
      var parsed = new DOMParser().parseFromString(body, 'text/html');
      return parsed.querySelectorAll('li').length;
    } catch (_err) {
      return null;
    }
  }

  // SNOW-1582: how long a running download's heartbeat may be quiet before
  // it reads as stopped — download_run_log_core.js's `STALE_AFTER_MS`, for
  // the page that does not load the core.
  var RUN_STALE_AFTER_MS = 120000;

  /**
   * SNOW-1582: every entry of ``log:download_runs`` — each download's own
   * log — read straight from the store, as every other reading here is. A
   * run still `running` whose heartbeat has been quiet for two minutes
   * reads as `stopped` (download_run_log_core.js's `readEntry`, where it is
   * loaded; the same rule inline on a page without it). One another tab is
   * still writing reads as running.
   *
   * @param {IDBDatabase} db
   * @returns {Promise<Array<Object>|null>} Null where the store is missing
   *   or cannot be read.
   */
  function readDownloadRuns(db) {
    var name = 'log:download_runs';
    var runCore = self.pwaDownloadRunLogCore;
    var nowIso = new Date().toISOString();
    var nowMs = Date.parse(nowIso);
    return new Promise(function (resolve) {
      try {
        if (!db.objectStoreNames.contains(name)) {
          resolve(null);
          return;
        }
        var request = db.transaction(name, 'readonly').objectStore(name).getAll();
        request.onsuccess = function () {
          resolve(
            (request.result || []).map(function (entry) {
              if (runCore) return runCore.readEntry(entry, nowIso);
              // The core's rule, inline for static/offline.html, which does
              // not load it: running, and its heartbeat quiet for two
              // minutes (`STALE_AFTER_MS`).
              var beat = entry ? Date.parse(String(entry.updatedAt || entry.startedAt || '')) : NaN;
              return entry && entry.outcome === 'running' && nowMs - beat > RUN_STALE_AFTER_MS
                ? Object.assign({}, entry, { outcome: 'stopped' })
                : entry;
            }),
          );
        };
        request.onerror = function () {
          resolve(null);
        };
      } catch (_err) {
        resolve(null);
      }
    });
  }

  function readPanelRows(db, name) {
    return new Promise(function (resolve) {
      try {
        if (!db.objectStoreNames.contains(name)) {
          resolve({});
          return;
        }
        var request = db.transaction(name, 'readonly').objectStore(name).getAll();
        request.onsuccess = function () {
          var rows = {};
          (request.result || []).forEach(function (row) {
            if (!row || !row.key) return;
            rows[String(row.key)] = {
              principal: row.principal === undefined ? undefined : row.principal,
              rows: countPanelRows(row.body),
            };
          });
          resolve(rows);
        };
        request.onerror = function () {
          resolve({});
        };
      } catch (_err) {
        resolve({});
      }
    });
  }

  /**
   * Every URL in one pinned bucket, and whether the bucket exists at all.
   *
   * ``caches.has`` first, deliberately: ``caches.open`` CREATES a bucket
   * that was not there, so probing with it would silently manufacture the
   * very thing being checked for and turn "this area is gone" into "this
   * area is empty" for every subsequent run.
   *
   * @param {string} areaId
   * @returns {Promise<{present: boolean, entries: string[]}>}
   */
  async function readBucket(areaId, budget) {
    var name = PINNED_CACHE_PREFIX + areaId;
    // `readable: false` is the important third state. "This area's tiles
    // are gone, download it again" is a serious thing to tell someone
    // about a 200 MB download they made on purpose, and a read that never
    // came back is not evidence for it.
    var unreadable = { present: false, entries: [], readable: false };
    var has = await bounded(
      budget,
      'bucket.has',
      function () {
        return self.caches.has(name);
      },
      null,
    );
    if (has === null) return unreadable;
    if (!has) return { present: false, entries: [], readable: true };
    var cache = await bounded(
      budget,
      'bucket.open',
      function () {
        return self.caches.open(name);
      },
      null,
    );
    if (!cache) return unreadable;
    var requests = await bounded(
      budget,
      'bucket.keys',
      function () {
        return cache.keys();
      },
      null,
    );
    if (!requests) return unreadable;
    return {
      present: true,
      readable: true,
      entries: requests.map(function (request) {
        return request.url;
      }),
    };
  }

  /**
   * What the passive browsing cache holds for each basemap asked about
   * (SNOW-1058).
   *
   * The report looked only in the download buckets, so a device with
   * nothing downloaded was told "there is no map to show" over a map that
   * was drawing from `snowdesk-basemap-v1` at that moment. This is the
   * missing half: per basemap, is its style here, and is at least one of
   * its tiles — the core's ``browsedState`` decides, from what is read
   * here.
   *
   * The same discipline as ``readBucket``: ``caches.has`` before
   * ``caches.open``, because ``open`` CREATES the cache it is asked for
   * and a diagnostic must not write. The listing is taken ONCE and shared
   * by every basemap; after it, one bounded ``match`` for each style and
   * one for each TileJSON its sources name. Every read is under the
   * budget, and every read that does not come back makes that basemap
   * ``null`` — unknown — never ``'none'``: "nothing browsed" is a claim,
   * and a timeout is not evidence for it.
   *
   * @param {string[]} keys The basemaps to answer for.
   * @param {Record<string, string>} styleUrls Each key's style URL, off
   *   the cached map page's picker. A key with no URL is skipped and
   *   absent from the result: there is nowhere to look it up.
   * @param {Object} budget
   * @returns {Promise<Record<string, 'tiles'|'style-only'|'none'|null>>}
   */
  async function readBrowsed(keys, styleUrls, budget) {
    var core = self.pwaOfflineAuditCore;
    var result = /** @type {Record<string, *>} */ ({});
    var asked = keys.filter(function (key, index) {
      return keys.indexOf(key) === index && styleUrls && styleUrls[key];
    });
    if (!asked.length || !core) return result;
    var all = function (value) {
      asked.forEach(function (key) {
        result[key] = value;
      });
      return result;
    };
    if (!self.caches || typeof self.caches.has !== 'function') return all(null);
    var has = await bounded(
      budget,
      'passive.has',
      function () {
        return self.caches.has(PASSIVE_BASEMAP_CACHE);
      },
      null,
    );
    if (has === null) return all(null);
    // Never browsed at all, and read as such — without opening it.
    if (!has) return all('none');
    var cache = await bounded(
      budget,
      'passive.open',
      function () {
        return self.caches.open(PASSIVE_BASEMAP_CACHE);
      },
      null,
    );
    if (!cache) return all(null);
    var requests = await bounded(
      budget,
      'passive.keys',
      function () {
        return cache.keys();
      },
      null,
    );
    if (!requests) return all(null);
    var passiveUrls = requests.map(function (request) {
      return request.url;
    });

    // `null` is the bound's fallback and `undefined` a genuine miss, the
    // distinction `readShellEntries` draws for the same reason: only the
    // second is evidence of absence. The match is EXACT, query included,
    // because that is how sw.js's `_basemapStaleWhileRevalidate` serves it
    // offline (`cache.match(request)`): an older style cached under a
    // different query is not one the worker would hand MapLibre, and
    // reading it would put a Yes over a style that does not load.
    //
    // `unparsedIsMiss` is for the TileJSON reads. A source `url` that is
    // not a TileJSON at all (basemap.at's ESRI service root) can still match
    // a cached response, and its body failing to parse is not a read that
    // did not come back: it is the absence of a TileJSON, which sends the
    // core to its site fallback instead of turning the whole row unknown.
    var readJson = function (url, unparsedIsMiss) {
      return bounded(
        budget,
        'passive.match',
        function () {
          return cache.match(url).then(function (response) {
            if (!response) return undefined;
            return unparsedIsMiss
              ? response.json().catch(function () {
                  return undefined;
                })
              : response.json();
          });
        },
        null,
      );
    };

    for (var i = 0; i < asked.length; i += 1) {
      var key = asked[i];
      var styleUrl = styleUrls[key];
      var style = await readJson(styleUrl);
      if (style === null) {
        result[key] = null;
        continue;
      }
      if (!style || typeof style !== 'object') {
        result[key] = 'none';
        continue;
      }
      var tileJsons = {};
      var unread = false;
      var sources = style.sources && typeof style.sources === 'object' ? style.sources : {};
      var ids = Object.keys(sources);
      for (var j = 0; j < ids.length; j += 1) {
        var source = sources[ids[j]];
        if (!source || typeof source.url !== 'string' || Array.isArray(source.tiles)) continue;
        var absolute = null;
        try {
          absolute = new URL(source.url, styleUrl).toString();
        } catch (_err) {
          absolute = null;
        }
        if (!absolute) continue;
        var tileJson = await readJson(absolute, true);
        if (tileJson === null) {
          unread = true;
          break;
        }
        // A miss is left out, and the core falls back to the source's
        // site — see `tileTemplatesForStyle`.
        if (tileJson) tileJsons[source.url] = tileJson;
      }
      result[key] = unread ? null : core.browsedState(style, tileJsons, passiveUrls, styleUrl);
      if (budget.latched) {
        // Whatever is left is unread, not absent.
        for (var k = i + 1; k < asked.length; k += 1) result[asked[k]] = null;
        break;
      }
    }
    return result;
  }

  /**
   * The downloaded areas this device has records for, normalised.
   *
   * Three record shapes become one: a region (keyed by ``region_id``, its
   * bucket named ``region-<id>``), a custom area (its own ``id``) and a
   * shared base layer (``base-<basemapKey>``, the zoomed-out tiles every
   * area reads). The base layers are included because they are stored,
   * they take space, and they are invisible everywhere else — a user
   * comparing this report against the Manage downloads sheet should not
   * find tiles the sheet never mentions and conclude the report is wrong.
   *
   * @param {IDBDatabase|null} db
   * @returns {Promise<Array<Object>>}
   */
  async function readAreaRecords(db, budget) {
    if (!db) return [];
    var areas = [];
    var meta = function (key) {
      return bounded(
        budget,
        'meta:' + key,
        function () {
          return readMeta(db, key);
        },
        null,
      );
    };
    var regions = (await meta('basemap.regions')) || [];
    if (Array.isArray(regions)) {
      regions.forEach(function (record) {
        if (!record || !record.region_id) return;
        areas.push({
          id: 'region-' + record.region_id,
          kind: 'region',
          name: record.name || record.region_id,
          basemapKey: record.basemapKey || null,
          bytes: record.bytes,
          savedAt: record.savedAt,
          deps: Array.isArray(record.deps) ? record.deps : [],
          // SNOW-926: when the bulletins and weather inside this area's
          // boundary were last fetched in full (SNOW-924 records it).
          // Separate from `savedAt` because the two halves age
          // differently: the tiles are a fixed grid over fixed ground and
          // never go stale, the bulletins are new every day. Absent means
          // never, which is every area downloaded before that ticket.
          contentAt: record.contentAt || null,
          // SNOW-1138: the terrain opt-in and the ground it is derived
          // from — the run's own `z` row spans — so the report can judge
          // the class tiles this area should hold (`terrainTiles`).
          terrain: !!record.terrain,
          z: record.z || null,
          // SNOW-1308: the tile template the run fetched under, so the
          // `/offline/` panels can check every basemap tile the ground
          // implies is in the bucket (`blobFullyCached`); the reader's
          // own things the last sync expected (`stampContentRecord`); and
          // the account the area was stamped for (SNOW-1142), so those
          // things are never named to another account.
          template: record.template || null,
          // SNOW-1478: every map the area holds, when its download saved
          // more than one or a sync added Swisstopo; null before that.
          basemaps: Array.isArray(record.basemaps) ? record.basemaps : null,
          items: record.items || null,
          principal: typeof record.principal === 'string' ? record.principal : null,
          // SNOW-1487: what the last sync learned, its unfinished steps
          // among it, for the copied report.
          verified: record.verified && typeof record.verified === 'object' ? record.verified : null,
        });
      });
    }
    var custom = (await meta('basemap.customAreas')) || [];
    if (Array.isArray(custom)) {
      custom.forEach(function (record) {
        if (!record || !record.id) return;
        areas.push({
          id: record.id,
          kind: 'custom',
          // SNOW-XXX: a drop zone is its own kind, not a custom area with
          // a particular name — `basemap_manage_core.js` reads the same
          // field for the same reason, and the report groups by it.
          type: record.type === 'dropzone' ? 'dropzone' : 'custom',
          // SNOW-1133: the stored name only. An unrenamed area's
          // "Custom area N" is built from `ordinal` where the report
          // speaks of it (offline_audit_core.js's `areaName`), as the
          // sheet does, rather than falling back to the raw id here.
          name: record.name || '',
          ordinal: Number.isFinite(record.ordinal) ? record.ordinal : undefined,
          basemapKey: record.basemapKey || null,
          bytes: record.bytes,
          savedAt: record.savedAt,
          deps: Array.isArray(record.deps) ? record.deps : [],
          // SNOW-926: see the region branch above.
          contentAt: record.contentAt || null,
          // SNOW-1138: see the region branch above. A custom area has no
          // `z`; its ground is `bbox` + `band`, rebuilt into a blob.
          terrain: !!record.terrain,
          bbox: Array.isArray(record.bbox) ? record.bbox : null,
          band: Array.isArray(record.band) ? record.band : null,
          // SNOW-1308: see the region branch above.
          template: record.template || null,
          // SNOW-1478: every map the area holds, when its download saved
          // more than one or a sync added Swisstopo; null before that.
          basemaps: Array.isArray(record.basemaps) ? record.basemaps : null,
          items: record.items || null,
          principal: typeof record.principal === 'string' ? record.principal : null,
          // SNOW-1487: what the last sync learned, its unfinished steps
          // among it, for the copied report.
          verified: record.verified && typeof record.verified === 'object' ? record.verified : null,
        });
      });
    }
    var baseLayers = (await meta('basemap.baseLayers')) || [];
    if (Array.isArray(baseLayers)) {
      baseLayers.forEach(function (record) {
        if (!record || !record.basemapKey) return;
        areas.push({
          id: 'base-' + record.basemapKey,
          kind: 'base',
          name: record.name || record.basemapKey,
          basemapKey: record.basemapKey,
          bytes: record.bytes,
          savedAt: record.savedAt,
          // SNOW-929: a base layer carries the documents that draw it —
          // its style, each source's TileJSON, the sprite pair and the
          // glyph ranges, pinned into its own bucket beside the band. So
          // it is verified by what it renders, exactly like a region or a
          // custom area.
          //
          // This read `deps: []` under a comment saying "a base layer is
          // tiles only ... the area downloads that share it carry those",
          // which was false in the way that mattered: the sharing ran the
          // other way, a user with no downloaded area had no documents at
          // all, and the report called that bucket ready.
          //
          // An empty list now means a record written before SNOW-929 —
          // `areaState` still reads that as ready rather than
          // unverifiable, deliberately; see its own comment.
          deps: Array.isArray(record.deps) ? record.deps : [],
        });
      });
    }
    return areas;
  }

  /**
   * The pinned buckets no record accounts for, as area readings
   * (SNOW-1138).
   *
   * The shared reader the Manage downloads sheet lists from
   * (`basemap_downloaded_areas.js`) treats two kinds of unrecorded bucket
   * differently, and so does this:
   *
   *   - a `base-<basemapKey>` bucket is a shared base layer whose record
   *     never landed (SNOW-863) — the bucket names its own basemap, so it
   *     is a base layer, not an orphan, with an empty dependency list
   *     read as `areaState`'s pre-SNOW-929 case;
   *   - anything else is an ORPHAN: a download that never finished, which
   *     the sheet lists as "Incomplete" with Remove as its only action.
   *     It used to be computed here and never shown, so a device holding
   *     one read clean on this report and not on the sheet.
   *
   * @param {string[]} names Every Cache Storage name.
   * @param {Array<Object>} records The recorded areas.
   * @returns {Array<Object>}
   */
  function unrecordedBuckets(names, records) {
    var recorded = new Set(
      records.map(function (area) {
        return area.id;
      }),
    );
    var out = [];
    names.forEach(function (name) {
      if (name.indexOf(PINNED_CACHE_PREFIX) !== 0) return;
      var id = name.slice(PINNED_CACHE_PREFIX.length);
      if (!id || recorded.has(id)) return;
      recorded.add(id);
      if (id.indexOf('base-') === 0) {
        out.push({
          id: id,
          kind: 'base',
          name: id.slice('base-'.length),
          basemapKey: id.slice('base-'.length),
          deps: [],
        });
        return;
      }
      out.push({
        id: id,
        // Still a region or a custom area — `orphaned` says the record is
        // missing, not that it is a third kind of thing (the same reading
        // `basemap_manage_core.js`'s `manageRows` makes).
        kind: id.indexOf('region-') === 0 ? 'region' : 'custom',
        type: 'custom',
        orphaned: true,
        // No record means no name, no basemap and no dependency list. The
        // id is the label, as it is on the sheet.
        name: '',
        basemapKey: null,
        deps: [],
      });
    });
    return out;
  }

  /**
   * The terrain-class tiles one recorded area should hold (SNOW-1138), or
   * null when this page cannot say.
   *
   * The same rule the Manage downloads sheet's `markIncompleteRows` and
   * the region roundel apply, through the same pure function
   * (`pwaBasemapDownloadCore.areaTerrainClassTileURLs`), fed the same
   * three inputs: the tile template (here off the panel, there off
   * `#map`) and the tileset's rectangle and zoom band from
   * `pwaTerrainFilterCore`. This asks those modules for ARITHMETIC — which
   * URLs an area's ground implies — and never for what storage holds, so
   * the header's rule stands.
   *
   * Null, not `[]`, wherever any input is absent: static/offline.html
   * loads neither core, and a deployment without the terrain filter has
   * no template. Null makes no claim, which is also what the sheet does
   * with no template.
   *
   * SNOW-1728: followed by the steepest-ground-within-40-m tiles, which
   * ride on the same flag, where the panel carries their template too.
   *
   * @param {Object} record
   * @param {HTMLElement|null} panel
   * @returns {string[]|null}
   */
  function expectedTerrainTiles(record, panel) {
    if (!record || !record.terrain || record.kind === 'base') return null;
    var core = self.pwaBasemapDownloadCore;
    var terrain = self.pwaTerrainFilterCore;
    var template = (panel && panel.getAttribute('data-terrain-class-tile-url')) || '';
    if (!template || !terrain || !core || typeof core.areaTerrainClassTileURLs !== 'function') {
      return null;
    }
    try {
      var tiles = core.areaTerrainClassTileURLs(
        record,
        template,
        terrain.COVERAGE_BOUNDS,
        terrain.MIN_ZOOM,
        terrain.MAX_ZOOM,
        terrain.tileInCoverage,
      );
      var msa = self.pwaTerrainMsaCore;
      var extent = self.pwaSwisstopoExtent;
      var msaTemplate = (panel && panel.getAttribute('data-terrain-msa-tile-url')) || '';
      if (!msaTemplate || !msa || !extent) return tiles;
      return tiles.concat(
        core.areaTerrainClassTileURLs(
          record,
          msaTemplate,
          msa.BOUNDS,
          msa.MIN_ZOOM,
          msa.MAX_ZOOM,
          core.swissTileTest(extent.EXTENT),
        ),
      );
    } catch (_err) {
      return null;
    }
  }

  /**
   * The elevation tiles one recorded area should hold (SNOW-1453), or null
   * when this page cannot say — `expectedTerrainTiles`' twin, through the
   * core's `areaElevationTileURLs`, with the template off the panel's
   * `data-dem-tile-url`. The view renders it only for a reader the map
   * shows the 3D view to, as the map pins elevation only where its 3D
   * toggle is, so the two surfaces judge the same areas.
   *
   * @param {Object} record
   * @param {HTMLElement|null} panel
   * @returns {string[]|null}
   */
  function expectedElevationTiles(record, panel) {
    if (!record || !record.terrain || record.kind === 'base') return null;
    var core = self.pwaBasemapDownloadCore;
    var terrain = self.pwaTerrainFilterCore;
    var template = (panel && panel.getAttribute('data-dem-tile-url')) || '';
    if (!template || !terrain || !core || typeof core.areaElevationTileURLs !== 'function') {
      return null;
    }
    try {
      // swissALTI3D's box: SNOW-1459 widened the class tiles, not 3D.
      return core.areaElevationTileURLs(record, template, terrain.SWISS_BOUNDS);
    } catch (_err) {
      return null;
    }
  }

  /**
   * Take every reading the report is built from, marking the clock as
   * each one lands.
   *
   * @param {HTMLElement|null} [root] The panel being painted, which carries
   *   the deployed default basemap where a server rendered it (SNOW-913).
   *   Defaults to the first panel on the page, so a bare ``collect()`` —
   *   the console, a test — still reads the same thing the panel does.
   * @returns {Promise<Object>} The readings object ``buildReport``
   *   documents.
   */
  /**
   * Fetch one area's shared feeds and boundary content into the cache
   * (SNOW-925).
   *
   * The payload behind the per-row "Sync now" control. Everything goes
   * through ``self.pwaWarmCache`` — the worker's own warm path — rather
   * than a ``fetch`` from here, for the reason the Save control already
   * documents: the worker stamps a same-origin HTML response with the
   * principal its body declares (SNOW-624), and that stamp is the whole
   * reason the entry will be servable offline. A ``cache.put`` from this
   * page writes an entry the worker refuses for ever.
   *
   * SNOW-953: the plan comes from ``/api/area-content/`` — one bbox-keyed
   * request answering which regions and which weather locations the
   * boundary contains. The four country region feeds are still WARMED,
   * because the map needs those outlines offline, but nothing here parses
   * them any more: a plan derived from four feeds is short of a country
   * whenever one of them fails, which is the under-fetch
   * ``inside-the-boundary-is-complete.md`` promises not to produce, and a
   * feed that fails to warm is already counted by ``warm``'s own tally.
   * An endpoint that cannot be read leaves the plan short, and the run
   * reports failure rather than stamping a completion over it.
   *
   * @param {HTMLElement} root The panel, carrying the endpoints.
   * @param {string} areaId
   * @param {Object|null} report The report the press was made against —
   *   its ``app-opens`` row is what decides whether the shell is warmed.
   * @returns {Promise<boolean>} Whether everything asked for landed.
   */
  /**
   * Ask the server what one rectangle contains (SNOW-953).
   *
   * Through ``fetchJson``, so it inherits that reader's bound: a
   * connection that stalls without rejecting reads as an endpoint that did
   * not answer, which makes the plan short and the run report failure —
   * rather than leaving the control disabled for the browser's full
   * network timeout (SNOW-918).
   *
   * @param {string|undefined} endpoint The panel's ``data-area-content-url``.
   * @param {number[]} bbox ``[west, south, east, north]``.
   * @param {string} [areaId] SNOW-1582: the area whose sync's log hears a
   *   failure.
   * @returns {Promise<{regions: Array<Object>, weather: Array<Object>,
   *   resorts: Array<Object>}|null>}
   *   ``null`` for a missing endpoint, a failed request, or an answer that
   *   is not the documented shape — all three are "cannot say". SNOW-1318:
   *   the shape includes ``resorts``, so an answer from before the field
   *   is a short plan rather than one without resort sheets.
   */
  async function fetchAreaContentPlan(endpoint, bbox, areaId) {
    if (!endpoint) return null;
    // SNOW-1582: a failure is logged on the sync's run, under content-plan.
    var url = endpoint + '?bbox=' + encodeURIComponent(bbox.join(','));
    var meta = { logStage: 'content-plan', areaId: areaId };
    var data = await fetchJson(url, meta);
    if (!data) return null;
    if (!Array.isArray(data.regions) || !Array.isArray(data.weather) || !Array.isArray(data.resorts)) {
      runFetchFailed(meta, url, { status: meta.status, detail: 'shape' });
      return null;
    }
    return data;
  }

  /**
   * Ask the server for the reader's own things in one rectangle (SNOW-965).
   *
   * Through ``fetchJson`` and its bound, as ``fetchAreaContentPlan`` is.
   *
   * @param {string|undefined} endpoint The panel's ``data-area-items-url``.
   * @param {number[]} bbox ``[west, south, east, north]``.
   * @param {string} [areaId] SNOW-1582: as ``fetchAreaContentPlan``.
   * @returns {Promise<{trips: Array<Object>, pins: Array<Object>}|null>}
   *   ``null`` for a failed request or an answer that is not the
   *   documented shape — "cannot say".
   */
  async function fetchAreaItems(endpoint, bbox, areaId) {
    // SNOW-1308: `meta` collects the answer's `X-Snowdesk-Principal` —
    // whose things these are, as the server answered — for the stamp.
    // SNOW-1582: and names the sync's run, for a failure's log line.
    var url = endpoint + '?bbox=' + encodeURIComponent(bbox.join(','));
    var meta = { logStage: 'content-plan', areaId: areaId };
    var data = await fetchJson(url, meta);
    if (!data) return null;
    if (!Array.isArray(data.trips) || !Array.isArray(data.pins)) {
      runFetchFailed(meta, url, { status: meta.status, detail: 'shape' });
      return null;
    }
    return Object.assign({}, data, { attestedPrincipal: meta.principal || '' });
  }

  /**
   * The days an area's content is taken for: today and forward only
   * (SNOW-1312).
   *
   * The map's own window, from the same two pieces: the last day the
   * season ratings carry (`pwaCalendarCore.latestKnownDate`, SNOW-927 —
   * calendar_core.js is loaded on `/offline/` for this) and the shared
   * `pwaBasemapDownloadCore.forwardContentDays`. So an area updated from
   * here holds the same days as one downloaded from the map: today's
   * bulletin, tomorrow's once issued, and nothing from before today. The
   * season feed is read through ``fetchJson``'s bound, and an answer that
   * does not come back is "today alone" — the window the map falls back
   * to as well.
   *
   * The ceiling is the latest day ANY content country has published —
   * the map merges every country into the season payload it reads
   * (`loadCountryRatings`), so a forward day France has issued and
   * Switzerland has not is still in its window, and must be here too.
   *
   * @param {Object} core ``pwaBasemapDownloadCore``.
   * @param {string} today An ISO date key.
   * @param {string} ratingsUrl The panel's ``data-ratings-url``.
   * @param {string[]} countries The panel's content countries.
   * @returns {Promise<string[]>} Date keys, oldest first.
   */
  async function contentDays(core, today, ratingsUrl, countries) {
    var ceiling = today;
    var calendar = self.pwaCalendarCore;
    if (ratingsUrl && calendar && typeof calendar.latestKnownDate === 'function') {
      var codes = countries && countries.length > 0 ? countries : ['ch'];
      var seasons = await Promise.all(
        codes.map(function (code) {
          return fetchJson(ratingsUrl + '?country=' + encodeURIComponent(code));
        }),
      );
      seasons.forEach(function (season) {
        var latest = calendar.latestKnownDate(season, today) || today;
        if (latest > ceiling) ceiling = latest;
      });
    }
    var days =
      typeof core.forwardContentDays === 'function'
        ? core.forwardContentDays(today, ceiling, null)
        : [];
    return days.length > 0 ? days : [today];
  }

  // SNOW-1141 review: `shell` is optional run-wide state, `{ok?: boolean}`.
  // `?sync=all` passes one object to every area so the map shell is warmed
  // at most ONCE per run: the report it holds was taken before the run and
  // keeps saying the app cannot open even after the first area warms it,
  // so without this every later area refetched `/map/` over the very
  // connection the reader is about to lose. The first attempt's outcome is
  // reused, failed or not.
  async function fetchAreaContent(root, areaId, report, shell, onStage) {
    // SNOW-1582: a Sync from this page keeps its own log, as one from the
    // map does — one entry, kind `sync`, with its content-plan and warm
    // stages and every failed request. An id nothing on this device
    // records was never downloaded, and is answered without a log.
    var log = self.pwaDownloadRunLog || null;
    var runLog = log && (await readAreaRecordById(areaId)) ? log : null;
    var owns = !!runLog && runLog.begin(areaId, 'sync');
    var complete = false;
    try {
      complete = await syncAreaContent(root, areaId, report, shell, onStage, runLog);
      return complete;
    } finally {
      if (runLog && owns) {
        try {
          await runLog.end(areaId, complete ? 'ok' : 'failed');
        } catch (_err) {
          // Diagnostic only: the log never fails a sync.
        }
      } else if (runLog) {
        runLog.leave(areaId);
      }
    }
  }

  /**
   * The body of `fetchAreaContent`: fetch the plan, warm it, stamp the
   * record. `runLog` is the run log when this sync keeps one, else null.
   *
   * @param {HTMLElement} root
   * @param {string} areaId
   * @param {Object|null} report
   * @param {{ok?: boolean}|undefined} shell
   * @param {Function|undefined} onStage
   * @param {Object|null} runLog
   * @returns {Promise<boolean>}
   */
  async function syncAreaContent(root, areaId, report, shell, onStage, runLog) {
    var tell = typeof onStage === 'function' ? onStage : function () {};
    // SNOW-1582: what the warm stage logs — every list this sync warms.
    var warmed = { planned: 0, ok: 0, failed: 0, failures: [] };
    function tally(urls, answer) {
      warmed.planned += urls.length;
      warmed.ok += (answer && answer.ok) || 0;
      warmed.failed += answer ? answer.failed || 0 : urls.length;
      if (answer && Array.isArray(answer.failures)) {
        warmed.failures = warmed.failures.concat(answer.failures);
      }
    }
    var core = self.pwaBasemapDownloadCore;
    var warm = self.pwaWarmCache;
    var data = (root && root.dataset) || {};
    if (!core || typeof core.areaContentURLs !== 'function') return false;
    if (typeof warm !== 'function' || !data.regionsUrl) return false;

    var record = await readAreaRecordById(areaId);
    var bbox = record ? core.areaBBox(record) : null;
    if (!bbox) return false;

    // The bulletin day, from the CLIENT's own clock. The rendered
    // `data-today` is the server's date at render time and is the
    // fallback for a clock that will not answer; where the two agree —
    // which is the ordinary case — nothing changes.
    var day = localDay() || data.today || '';
    if (!day) return false;
    // SNOW-965: a weather sheet is dated with the SERVER's day instead —
    // the map's sheet asks with its rendered `data-today`, and the worker
    // answers a sheet offline on an exact url only. Dated by this device's
    // clock, a reader in another timezone or near midnight would warm
    // sheets under a date the map never asks for.
    var weatherDay = data.today || day;

    // Step 1: the map shell, when the report just said it is not saved.
    // Not per-area and not this control's subject, but an area's content
    // is no use inside an app that will not open, and the reader pressing
    // this is asking for the area to work.
    var shellOk = true;
    if (!appOpens(report)) {
      if (shell && typeof shell.ok === 'boolean') {
        shellOk = shell.ok;
      } else {
        var shellAnswer = await warm(['/map/']);
        tally(['/map/'], shellAnswer);
        shellOk = !!(shellAnswer && shellAnswer.ok > 0 && shellAnswer.failed === 0);
        if (shell) shell.ok = shellOk;
      }
    }

    // Step 2: the four overlay feeds, whole and unfiltered — the boundary
    // decides what must VERIFY present, not what gets stored, and each is
    // one small request. A feed with no URL is one this reader is not
    // eligible for (favourites and routes need an account), which is not
    // a failure.
    var feedUrls = [
      data.weatherUrl,
      data.favouritesUrl,
      data.routesUrl,
      data.communityReportsUrl,
    ].filter(Boolean);

    // Step 3: the plan, from the one endpoint that answers for it.
    // The country region feeds below are warmed, not read: the map needs
    // those outlines offline, and a feed that fails to warm is already
    // counted by `warm`'s own tally.
    var countries = String(data.contentCountries || '')
      .split(/\s+/)
      .filter(Boolean);
    var regionUrls = countries.map(function (code) {
      return data.regionsUrl + '?country=' + encodeURIComponent(code);
    });
    // SNOW-1312: and each country's season ratings, which the scrubber
    // paints every day from — the map's download warms them with its
    // feeds (`assembleBasemapDownloadFeedURLs`), so an Update from here
    // warms them too. The dated per-day feeds come with the plan below.
    var seasonRatingsUrls = data.ratingsUrl
      ? countries.map(function (code) {
          return data.ratingsUrl + '?country=' + encodeURIComponent(code);
        })
      : [];
    // SNOW-1529: and each country's sub-levels, as the map's download warms
    // them beside the ratings.
    if (data.ratingSubdivisionsUrl) {
      seasonRatingsUrls = seasonRatingsUrls.concat(
        countries.map(function (code) {
          return data.ratingSubdivisionsUrl + '?country=' + encodeURIComponent(code);
        }),
      );
    }
    // SNOW-965: the reader's own trips and pins, asked alongside. Signed
    // out, the page renders no endpoint — nothing to ask, not a shortfall.
    var itemsUrl = data.areaItemsUrl || '';
    if (runLog) runLog.open(areaId, 'content-plan');
    var answers = await Promise.all([
      fetchAreaContentPlan(data.areaContentUrl, bbox, areaId),
      itemsUrl ? fetchAreaItems(itemsUrl, bbox, areaId) : Promise.resolve(null),
    ]);
    var content = answers[0];
    var items = answers[1];
    // An endpoint that cannot be read is a short plan, never a
    // confidently empty one: every url the warm does fetch can still
    // land, so no tally over the list could tell that the area's
    // bulletins — or the reader's trips — were never named.
    var short = !content || (!!itemsUrl && !items);
    if (runLog) {
      await runLog.stage(areaId, 'content-plan', {
        planned: itemsUrl ? 2 : 1,
        ok: (content ? 1 : 0) + (itemsUrl && items ? 1 : 0),
        reason: short ? 'short' : null,
      });
    }

    var plan = core.areaContentURLs({
      regions: (content && content.regions) || [],
      weather: (content && content.weather) || [],
      // SNOW-1318: each resort's place sheet per day, as the map's download.
      resorts: (content && content.resorts) || [],
      // SNOW-1312: today to the last published day, never before today
      // — the map's own window (`contentDays`).
      //
      // Today itself is resolved at PRESS time, not read off the rendered
      // attribute. `data-today` is the date the HTML was rendered on, and
      // this page is warmed into the shell and reopened from cache — so
      // on a tab left open across midnight, or a cached copy reconnecting
      // the next morning, it names yesterday. The first cut warmed
      // yesterday's bulletins and then stamped a completion with the
      // current timestamp, after which the report called the area fresh
      // with today's bulletins never saved.
      days: await contentDays(core, day, data.ratingsUrl || '', countries),
      weatherDetailTemplate: data.weatherDetailUrl || '',
      // SNOW-965: dated, the url the map's sheet asks for today and the
      // only one the worker answers offline — see `weatherDay` above.
      weatherDay: weatherDay,
      // SNOW-1312: the map's region sheet per region and day, and the
      // dated ratings feed per day — composed by the same core the map's
      // download uses, so the urls are the map's.
      regionSheetTemplate: data.regionSheetUrl || '',
      resortSheetTemplate: data.resortSheetUrl || '',
      ratingsUrl: data.ratingsUrl || '',
      // SNOW-1529: the dated sub-level feed per day, as the map's download.
      subdivisionsUrl: data.ratingSubdivisionsUrl || '',
      // SNOW-1379: the problem-terrain feed per day, for an area the map
      // downloaded with terrain tiles — the record's own opt-in.
      terrain: !!record.terrain,
    });
    var planned = plan.bulletinUrls
      .concat(plan.regionSheetUrls || [])
      .concat(plan.resortSheetUrls || [])
      .concat(plan.ratingsUrls || [])
      .concat(plan.subdivisionsUrls || [])
      .concat(plan.problemTerrainUrls || [])
      .concat(plan.weatherDetailUrls);
    // SNOW-965: each trip's page and route, and the sheet each pin
    // borrows — composed by the same core the map's download uses.
    var itemTemplates = {
      tripPage: data.tripPageUrlTemplate || '',
      tripRoute: data.tripRouteUrlTemplate || '',
      weatherDetail: data.weatherDetailUrl || '',
      weatherDay: weatherDay,
      // SNOW-1313: each pin's own place sheet, dated with the server's day
      // as the weather sheet is — the day the map's place sheet asks with
      // on boot.
      favouriteSheet: data.favouriteSheetUrl || '',
    };
    var itemUrls =
      items && typeof core.areaItemURLs === 'function'
        ? core.areaItemURLs(items, itemTemplates, planned)
        : [];
    // SNOW-1308: the same things by name, for the stamp — the composition
    // the map's own syncs stamp, so a panel names them whichever surface
    // synced the area.
    // SNOW-1308 review: stamped with the account the SERVER answered for
    // (`X-Snowdesk-Principal`), and only where that is the account this
    // page was rendered for — so another account's names are never shown
    // back as this one's (`attestedExpectation`, `thingsStage`).
    var expectation =
      items &&
      typeof core.areaItemExpectation === 'function' &&
      typeof core.attestedExpectation === 'function'
        ? core.attestedExpectation(
            core.areaItemExpectation(items, itemTemplates),
            items.attestedPrincipal,
            sessionPrincipal(),
          )
        : null;
    // SNOW-1379: and the problem-terrain days, every reader's, so the
    // panel's Conditions stage can count them after a signed-out sync too.
    if (typeof core.withProblemTerrain === 'function') {
      expectation = core.withProblemTerrain(expectation, plan.problemTerrainUrls);
    }

    // SNOW-1415: warmed one stage at a time — bulletins and the sheets
    // beside them, then the weather sheets, then the reader's own things —
    // so the connection panel can say which it is on. The three lists
    // together are exactly the one list this used to warm in a single call.
    var weatherUrls = plan.weatherDetailUrls || [];
    var batches = [
      {
        stage: 'bulletins',
        urls: regionUrls
          .concat(seasonRatingsUrls)
          .concat(feedUrls)
          .concat(planned.slice(0, planned.length - weatherUrls.length)),
      },
      { stage: 'weather', urls: weatherUrls },
      { stage: 'things', urls: itemUrls },
    ].filter(function (batch) {
      return batch.urls.length > 0;
    });
    if (batches.length === 0) return false;

    var ok = 0;
    var failed = 0;
    if (runLog) runLog.open(areaId, 'warm');
    for (var b = 0; b < batches.length; b += 1) {
      tell(batches[b].stage);
      var answer = await warm(batches[b].urls);
      tally(batches[b].urls, answer);
      ok += (answer && answer.ok) || 0;
      failed += answer ? answer.failed || 0 : batches[b].urls.length;
    }
    if (runLog) await runLog.stage(areaId, 'warm', warmed);
    var landed = ok > 0 && failed === 0;
    var complete = shellOk && landed && !short;
    await stampAreaContent(areaId, complete, expectation);
    return complete;
  }

  /**
   * The account this page was rendered for — base.html's `pwa-user-id`,
   * the value `db.js` and the area records stamp with. `''` signed out.
   *
   * @returns {string}
   */
  function sessionPrincipal() {
    try {
      var meta = document.querySelector('meta[name="pwa-user-id"]');
      return (meta && meta.getAttribute('content')) || '';
    } catch (_err) {
      return '';
    }
  }

  /**
   * Whether the report says the app opens without a signal.
   *
   * @param {Object|null} report
   * @returns {boolean}
   */
  function appOpens(report) {
    if (!report || !Array.isArray(report.sections)) return false;
    var found = false;
    report.sections.forEach(function (section) {
      section.checks.forEach(function (check) {
        if (check.id === 'app-opens' && check.status === 'yes') found = true;
      });
    });
    return found;
  }

  /**
   * Read one area's stored record by its bucket id.
   *
   * Through ``window.pwaDb``, NOT this module's own IndexedDB reader. That
   * reader is deliberately bounded, read-only and independent — a report
   * whose job is to catch storage and the app disagreeing must not take
   * the app's word for what storage holds. This is not a report read: it
   * is the operation behind a control, and an operation that writes back
   * has to read and write through the same surface the rest of the app
   * does or the two will drift.
   *
   * @param {string} areaId
   * @returns {Promise<Object|null>}
   */
  async function readAreaRecordById(areaId) {
    try {
      var db = self.pwaDb;
      if (!db) return null;
      var customRow = await db.get('meta:app', 'basemap.customAreas');
      var custom = (customRow && customRow.value) || [];
      if (Array.isArray(custom)) {
        for (var i = 0; i < custom.length; i += 1) {
          if (custom[i] && custom[i].id === areaId) return custom[i];
        }
      }
      var regionRow = await db.get('meta:app', 'basemap.regions');
      var regions = (regionRow && regionRow.value) || [];
      if (Array.isArray(regions)) {
        for (var j = 0; j < regions.length; j += 1) {
          var entry = regions[j];
          if (entry && 'region-' + entry.region_id === areaId) return entry;
        }
      }
      return null;
    } catch (_err) {
      return null;
    }
  }

  /**
   * Move one area's content stamp, in whichever store holds it.
   *
   * The same field SNOW-924 writes from the map and SNOW-926 reads back —
   * one meaning, written by both entry points, so a refresh from here and
   * a refresh from the map's roundel cannot leave the record saying
   * different things. ``contentIncomplete`` is the durable half of that
   * (SNOW-932), deleted on a completion rather than set false.
   *
   * @param {string} areaId
   * @param {boolean} complete
   * @param {Object|null} [expectation] SNOW-1308: the reader's own things
   *   the sync expected (`areaItemExpectation`), stamped on success.
   * @returns {Promise<void>} Best-effort: a failed stamp costs a stale
   *   verdict on one panel, never the fetch that just landed.
   */
  async function stampAreaContent(areaId, complete, expectation) {
    // SNOW-1308: the one stamping rule, shared with the map's region
    // roundel and Manage downloads sheet — `contentAt` /
    // `contentIncomplete`, and the reader's own things this sync expected.
    var downloadCore = self.pwaBasemapDownloadCore;
    await rewriteAreaRecord(areaId, function (entry) {
      return downloadCore.stampContentRecord(entry, complete, expectation || null);
    });
  }

  /**
   * SNOW-1415: write what this page's panels read about one area onto its
   * record (`verified`), so the connection panel on every other page can
   * answer for it. The shape and merge rule are `offline_journey_core.js`'s.
   *
   * @param {string} areaId
   * @param {Object|null} verified From `verifiedFromStages`.
   * @returns {Promise<void>}
   */
  async function stampAreaVerified(areaId, verified) {
    var journey = self.pwaOfflineJourneyCore;
    if (!verified || !journey || typeof journey.stampVerifiedRecord !== 'function') return;
    await rewriteAreaRecord(areaId, function (entry) {
      return journey.stampVerifiedRecord(entry, verified);
    });
  }

  /**
   * Rewrite one area's record in its array, on one transaction.
   *
   * @param {string} areaId The bucket id.
   * @param {function(Object): Object} apply Synchronous: it runs inside a
   *   `readModifyWrite` mutator.
   * @returns {Promise<void>} Best-effort.
   */
  async function rewriteAreaRecord(areaId, apply) {
    try {
      var db = self.pwaDb;
      if (!db) return;
      // SNOW-959: read and write on ONE transaction each. This page became
      // the SECOND writer of these two rows in SNOW-950/953 — the map page
      // was the first — and `/offline/` and the map are both SHELL_PAGES,
      // so a user can hold them open in separate tabs. Each row is a whole
      // ARRAY rewritten to change one entry, so a `get` followed later by a
      // `put` meant the tab that wrote second silently discarded the
      // other's stamp. IndexedDB serialises overlapping `readwrite`
      // transactions across every connection, tabs included, so doing both
      // halves on one transaction is the whole fix. `readModifyWrite`'s
      // docstring has the mechanism; its one constraint is that `apply`
      // and the mutators below stay synchronous.
      //
      // `undefined` from a mutator commits nothing, which is what each of
      // the old early returns did.
      var wroteCustom = false;
      await db.readModifyWrite('meta:app', 'basemap.customAreas', function (row) {
        var custom = (row && row.value) || [];
        if (!Array.isArray(custom)) return undefined;
        if (
          !custom.some(function (area) {
            return area && area.id === areaId;
          })
        ) {
          return undefined;
        }
        wroteCustom = true;
        return {
          key: 'basemap.customAreas',
          value: custom.map(function (area) {
            return area && area.id === areaId ? apply(area) : area;
          }),
        };
      });
      if (wroteCustom) return;
      await db.readModifyWrite('meta:app', 'basemap.regions', function (row) {
        var regions = (row && row.value) || [];
        if (!Array.isArray(regions)) return undefined;
        var touched = false;
        var next = regions.map(function (entry) {
          if (!entry || 'region-' + entry.region_id !== areaId) return entry;
          touched = true;
          return apply(entry);
        });
        if (!touched) return undefined;
        return { key: 'basemap.regions', value: next };
      });
    } catch (_err) {
      // Best-effort, per the docstring.
    }
  }

  /**
   * Today, as this device reckons it — ``YYYY-MM-DD`` in local time.
   *
   * SNOW-925 review: the bulletin day cannot be read off the rendered
   * ``data-today``. That is the date the HTML was rendered on, and this
   * page is warmed into the shell and reopened from cache — so on a tab
   * left open across midnight, or a cached copy reconnecting the next
   * morning, the attribute names yesterday. Warming yesterday's bulletins
   * and stamping a completion for it is the false green the whole report
   * exists to prevent, one layer down.
   *
   * Local rather than UTC, because a bulletin belongs to a calendar day in
   * the reader's own zone — the same rule ``areaContentState`` applies
   * when it decides whether that content is stale.
   *
   * @returns {string} ``''`` when the clock will not answer, which leaves
   *   the caller falling back to the rendered date.
   */
  function localDay() {
    try {
      var now = new Date();
      if (Number.isNaN(now.getTime())) return '';
      var month = String(now.getMonth() + 1).padStart(2, '0');
      var date = String(now.getDate()).padStart(2, '0');
      return now.getFullYear() + '-' + month + '-' + date;
    } catch (_err) {
      return '';
    }
  }

  /**
   * Fetch and parse one JSON document, or null.
   *
   * BOUNDED, and that is not decoration. Unlike `pwaWarmCache` — which the
   * worker settles on its own budget — these preliminary requests had no
   * timeout at all, so on a connection that stalls without rejecting (a
   * captive portal, a lift) any one of them could stay pending for the
   * browser's full network timeout. `completeArea` holds `running` true
   * and the button disabled for the whole of it, and never reaches its
   * failure message or the verification re-run: the panel simply sits
   * there. A bound that expires reads as a feed that did not answer, which
   * makes the plan short and the run report failure — the honest outcome,
   * and the one every other read on this page already degrades to
   * (SNOW-918).
   *
   * @param {string} url
   * @param {{principal?: string}} [meta] SNOW-1308: filled with the
   *   answer's `X-Snowdesk-Principal`, where the caller asks.
   * @returns {Promise<Object|null>}
   */
  async function fetchJson(url, meta) {
    var controller =
      typeof AbortController === 'function' ? new AbortController() : null;
    var timer = null;
    try {
      if (controller) {
        timer = setTimeout(function () {
          controller.abort();
        }, MANIFEST_FETCH_BUDGET_MS);
      }
      var response = await fetch(url, controller ? { signal: controller.signal } : {});
      if (meta) meta.status = response ? response.status : null;
      if (!response || !response.ok) {
        // SNOW-1582: a sync's plan requests name the run they belong to.
        if (meta && meta.logStage) {
          runFetchFailed(meta, url, { status: response ? response.status : null, detail: 'status' });
        }
        return null;
      }
      if (meta) {
        // SNOW-1308: the viewer a private answer names (`attest_principal`).
        try {
          meta.principal =
            (response.headers && response.headers.get('X-Snowdesk-Principal')) || '';
        } catch (_err) {
          meta.principal = '';
        }
      }
      return await response.json();
    } catch (err) {
      if (meta && meta.logStage) {
        var status = typeof meta.status === 'number' ? meta.status : null;
        runFetchFailed(
          meta,
          url,
          status === null ? { error: err } : { status: status, why: 'parse', detail: 'json' },
        );
      }
      return null;
    } finally {
      if (timer !== null) clearTimeout(timer);
    }
  }

  /**
   * SNOW-1582: report one failed request to the download run log, for the
   * run `meta.areaId` names. Diagnostic only: a page without the log
   * (`static/offline.html`) or a log that throws changes nothing.
   *
   * @param {{logStage?: string, areaId?: string}} meta
   * @param {string} url
   * @param {Object} info `{status, why, detail, error}`.
   * @returns {void}
   */
  function runFetchFailed(meta, url, info) {
    try {
      var log = self.pwaDownloadRunLog;
      if (log) log.fetchFailed(meta.logStage, url, info, meta.areaId);
    } catch (_err) {
      // Diagnostic only.
    }
  }

  async function collect(root) {
    var budget = createBudget();
    var panel = root || document.querySelector(ROOT_SELECTOR);
    var swSupported = 'serviceWorker' in navigator;
    var registration = null;
    if (swSupported) {
      registration = await bounded(
        budget,
        'serviceworker.registration',
        function () {
          return navigator.serviceWorker.getRegistration();
        },
        null,
      );
    }

    var live = await liveShellCacheName();
    var names = await bounded(budget, 'caches.keys', cacheNames, null);
    // Null is "could not be listed", which is not the same finding as an
    // empty Cache Storage and must not be reported as one — see
    // `cacheNames`. Everything downstream reads the flag, not the array.
    var cachesReadable = names !== null;
    names = names || [];
    var shellNames = live
      ? [live]
      : names.filter(function (name) {
          return name.indexOf(SHELL_CACHE_PREFIX) === 0;
        });
    // The map is /map/ (the site root is the marketing homepage). Hard-coded
    // rather than derived from the current location, because this panel is
    // reached from two pages and neither of them is the one being asked about.
    var mapPath = '/map/';
    var shell = shellNames.length
      ? await readShellEntries(shellNames, mapPath, budget)
      : {
          entries: [],
          mapCopies: [],
          complete: true,
          pagesComplete: true,
        };
    if (!shell.complete) cachesReadable = false;
    var shellEntries = shell.entries;

    var db = await openDb(budget);
    var currentPrincipal = db
      ? await bounded(
          budget,
          'meta:mutations.principal',
          function () {
            return readMeta(db, 'mutations.principal');
          },
          null,
        )
      : null;
    // The copy of the map page the app would open, chosen with the account
    // just read — see `readMapPage`.
    var mapPage = await readMapPage(
      shell.mapCopies,
      shellEntries,
      mapPath,
      typeof currentPrincipal === 'string' ? currentPrincipal : null,
      budget,
    );
    if (mapPage.bodyUnread) shell.pagesComplete = false;
    var areaRecords = await readAreaRecords(db, budget);
    // SNOW-1138: and every pinned bucket no record accounts for, as the
    // shared reader (`basemap_downloaded_areas.js`) lists them for the
    // Manage downloads sheet. Read straight off the bucket names, not
    // through that reader, for the reason the header gives.
    areaRecords = areaRecords.concat(unrecordedBuckets(names, areaRecords));
    var areas = [];
    for (var i = 0; i < areaRecords.length; i += 1) {
      var bucket = await readBucket(areaRecords[i].id, budget);
      areas.push(
        Object.assign({}, areaRecords[i], {
          bucketPresent: bucket.present,
          bucketReadable: bucket.readable,
          entries: bucket.entries,
          terrainTiles: expectedTerrainTiles(areaRecords[i], panel),
          elevationTiles: expectedElevationTiles(areaRecords[i], panel),
        }),
      );
    }

    // SNOW-913: the style on screen, resolved before the browsing-cache
    // read below needs it.
    var current = selectedBasemap(panel, mapPage.mapBasemaps);
    // SNOW-1058: and what the passive browsing cache holds for it, and for
    // every basemap a download names — the same set the core makes rows
    // for. The style URLs come off the cached map page's own picker.
    var browsedKeys = (current ? [current] : []).concat(
      areas
        .map(function (area) {
          return area.basemapKey;
        })
        .filter(Boolean),
    );
    var browsed = await readBrowsed(
      browsedKeys,
      mapPage.mapBasemaps && mapPage.mapBasemaps.urls ? mapPage.mapBasemaps.urls : {},
      budget,
    );

    // The orphans by id, for the copied report's context. They are rows in
    // `areas` too since SNOW-1138; this was computed and never shown.
    var orphanBuckets = areas
      .filter(function (area) {
        return area.orphaned;
      })
      .map(function (area) {
        return area.id;
      });

    var stores = {};
    if (db) {
      for (var j = 0; j < DATA_STORES.length; j += 1) {
        stores[DATA_STORES[j]] = await boundedStore(budget, db, DATA_STORES[j]);
      }
    }
    // SNOW-914/915: the ROWS, not their keys. "Is there a weather row" and
    // "will the weather show" turned out to be different questions — a row
    // stamped for another account is refused by the reader, and a row
    // holding an empty FeatureCollection draws nothing.
    var overlays = db
      ? await bounded(
          budget,
          'store:data:map_overlays',
          function () {
            return readOverlayRows(db, 'data:map_overlays');
          },
          {},
        )
      : {};
    var panelRows = db
      ? await bounded(
          budget,
          'store:data:panel_rows',
          function () {
            return readPanelRows(db, 'data:panel_rows');
          },
          {},
        )
      : {};
    var mutations = db ? await boundedStore(budget, db, 'queue:mutations') : null;
    // SNOW-1582: each download's own log, for the panels' Last download
    // and the copied report's downloads section.
    var downloadRuns = db
      ? await bounded(
          budget,
          'store:log:download_runs',
          function () {
            return readDownloadRuns(db);
          },
          null,
        )
      : null;
    var networkMode = db
      ? await bounded(
          budget,
          'meta:network.mode',
          function () {
            return readMeta(db, 'network.mode');
          },
          null,
        )
      : null;
    if (db) {
      try {
        db.close();
      } catch (_err) {
        // Non-fatal.
      }
    }

    // `storage.estimate()` walks every origin-scoped store to add up the
    // bytes, so on a device holding 200 MB of tiles it is the single
    // slowest reading here — and it answers no row, only the copied
    // report's context. Bounded like the rest, and the last thing read,
    // so an overrun costs nothing anyone is looking at.
    var storage = await bounded(
      budget,
      'storage.estimate',
      async function () {
        if (!navigator.storage || typeof navigator.storage.estimate !== 'function') {
          return null;
        }
        var estimate = await navigator.storage.estimate();
        if (typeof navigator.storage.persisted !== 'function') return estimate;
        return Object.assign({}, estimate, {
          persisted: await navigator.storage.persisted(),
        });
      },
      null,
    );

    return {
      now: new Date().toISOString(),
      online: navigator.onLine !== false,
      networkMode: typeof networkMode === 'string' ? networkMode : null,
      serviceWorker: {
        supported: swSupported,
        registered: !!registration,
        controlled: swSupported && !!navigator.serviceWorker.controller,
        waiting: !!(registration && registration.waiting),
      },
      storage: storage,
      shellCacheNames: shellNames,
      shellEntries: shellEntries,
      // SNOW-912: what the cached map page itself boots from, or null when
      // there is no page to read. The core verifies "The app opens"
      // against this rather than against a count of cached scripts.
      mapDependencies: mapPage.mapDependencies,
      // SNOW-914: the day the cached page will boot on — its own
      // ``data-today``, not this device's clock. The ratings it asks the
      // cache for are that day's.
      mapDay: mapPage.mapDay,
      // SNOW-913: the style on screen. The basemap rows are otherwise a
      // roll-up of what the device has STORED, which is a different
      // question from the one the reader is asking.
      selectedBasemap: current,
      currentPrincipal: typeof currentPrincipal === 'string' ? currentPrincipal : null,
      mapPath: mapPath,
      areas: areas,
      // SNOW-1058: what the map can draw from the passive browsing cache,
      // per basemap. `null` is a read that did not come back.
      browsed: browsed,
      // Whether Cache Storage answered at all. The rows about the saved
      // page, the bulletins and the boot feeds are all read out of it, and
      // a device that could not be asked has not been checked — see
      // `cacheNames`.
      cachesReadable: cachesReadable,
      // The narrower of the two: the listing is good, but a page's stamp
      // or its body did not come back. Costs the rows that need a page
      // opened, and leaves the ones answered from URLs alone.
      shellPartial: !shell.pagesComplete,
      orphanBuckets: orphanBuckets,
      stores: stores,
      // SNOW-914/915: the rows, not their keys — whether each overlay is
      // readable by this account and whether it has anything in it.
      overlays: overlays,
      panelRows: panelRows,
      mutations: { count: mutations },
      // SNOW-1582: every download's log, newest entries included.
      downloadRuns: downloadRuns,
      dbAvailable: !!db,
      // What could not be read, and whether the run gave up part way. The
      // report states this rather than quietly reporting a half-read
      // device as a whole one, and `reportText` carries the list off the
      // phone — which on a device with no devtools is the only place this
      // information will ever exist.
      degraded: budget.timedOut.length
        ? { timedOut: budget.timedOut.slice(), latched: budget.latched }
        : null,
    };
  }

  /**
   * Can the map page be opened offline, right now, by whoever is signed
   * in on this device?
   *
   * The narrow version of the report's ``app-opens`` row, for a caller
   * that needs one boolean and cannot afford a whole report.
   * ``static/offline.html`` is that caller: it is a dead end that tells
   * its reader "the interactive map is the one part of Snowdesk built to
   * work offline" and then offers no way to reach it. Someone whose map
   * IS saved — the exact person the sentence is addressed to — was being
   * shown a wall with a Retry button that cannot work without a signal.
   *
   * A handful of bounded reads rather than ``collect``'s twenty-odd: the
   * shell caches, the map entry in one of them, its principal stamp, and
   * the account signed in now. Same rule as everything else here — a
   * reading that does not come back means false, because offering a link
   * that lands the reader back on this page is worse than not offering
   * one.
   *
   * It deliberately does NOT check the page's scripts the way the report
   * does. This gates a LINK, not a claim: a page that half-loads is still
   * a better answer than a dead end, and the report is one press away for
   * anyone who wants the full picture.
   *
   * @returns {Promise<boolean>}
   */
  async function canOpenMap() {
    var core = self.pwaOfflineAuditCore;
    if (!core || !self.caches || typeof self.caches.open !== 'function') return false;
    var budget = createBudget();
    var live = await liveShellCacheName();
    var names = await bounded(budget, 'caches.keys', cacheNames, null);
    var shellNames = live
      ? [live]
      : (names || []).filter(function (name) {
          return name.indexOf(SHELL_CACHE_PREFIX) === 0;
        });
    if (!shellNames.length) return false;

    var db = await openDb(budget);
    var stored = db
      ? await bounded(
          budget,
          'meta:mutations.principal',
          function () {
            return readMeta(db, 'mutations.principal');
          },
          null,
        )
      : null;
    if (db) {
      try {
        db.close();
      } catch (_err) {
        // Non-fatal.
      }
    }
    var currentPrincipal = typeof stored === 'string' ? stored : null;

    var mapUrl = self.location.origin + '/map/';
    for (var i = 0; i < shellNames.length; i += 1) {
      var cache = await bounded(
        budget,
        'caches.open',
        (function (name) {
          return function () {
            return self.caches.open(name);
          };
        })(shellNames[i]),
        null,
      );
      if (!cache) continue;
      var response = await bounded(
        budget,
        'shell.match',
        (function (target) {
          return function () {
            return target.match(mapUrl);
          };
        })(cache),
        null,
      );
      if (!response) continue;
      var principal = null;
      try {
        principal = response.headers.get('X-SW-Principal');
      } catch (_err) {
        principal = null;
      }
      // The worker's own rule, borrowed rather than restated: an entry
      // stamped for another account is one `_networkFirstFallback`
      // refuses, so a link to it would land right back here.
      if (core.principalMatches(principal, currentPrincipal)) return true;
    }
    return false;
  }

  /**
   * One log row: label, answer. Never more.
   *
   * Two cells and no third, which is what stops per-row explanation
   * growing back. ``data-audit-row`` is the handle the reveal uses to
   * find this row again once its answer is known.
   *
   * SNOW-1308: the third cell SNOW-925 added — the per-area Sync now —
   * went with the download rows to the `/offline/` panels.
   *
   * @param {Object} check
   * @param {Document} doc
   * @returns {HTMLElement}
   */
  function renderRow(check, doc) {
    var row = doc.createElement('li');
    row.setAttribute('data-audit-check', '');
    row.setAttribute('data-audit-row', check.id);
    row.setAttribute('data-audit-status', check.status);

    var label = doc.createElement('span');
    label.setAttribute('data-audit-label', '');
    label.textContent = check.label;
    // The label is the one field with no length bound, and the row must
    // stay one line — so CSS truncates and the full text goes in the title.
    label.title = check.label;

    var value = doc.createElement('span');
    value.setAttribute('data-audit-value', '');
    value.textContent = check.value;

    row.appendChild(label);
    row.appendChild(value);
    return row;
  }

  /**
   * Paint the log — every section, every row — with whatever answers the
   * report carries.
   *
   * Called once with the answers blanked and once, implicitly, as each
   * one arrives: the DOM built here is what ``revealRow`` updates in
   * place, so the row list never changes shape mid-build.
   *
   * @param {HTMLElement} target
   * @param {Object} report
   */
  function renderLog(target, report) {
    var doc = target.ownerDocument;
    target.textContent = '';
    var log = doc.createElement('div');
    log.setAttribute('data-audit-log', '');
    report.sections.forEach(function (section) {
      if (section.checks.length === 0) return;
      var el = doc.createElement('section');
      el.setAttribute('data-audit-section', '');
      var heading = doc.createElement('h3');
      heading.textContent = section.title;
      el.appendChild(heading);
      var list = doc.createElement('ol');
      section.checks.forEach(function (check) {
        list.appendChild(renderRow(check, doc));
      });
      el.appendChild(list);
      log.appendChild(el);
    });
    target.appendChild(log);
  }

  /**
   * Fill one row's answer into the row already on screen.
   *
   * @param {HTMLElement} target
   * @param {Object} check
   */
  function revealRow(target, check) {
    var row = target.querySelector('[data-audit-row="' + cssEscape(check.id) + '"]');
    if (!row) return;
    row.setAttribute('data-audit-status', check.status);
    var value = row.querySelector('[data-audit-value]');
    if (value) value.textContent = check.value;
  }

  /**
   * Whether this panel's host can fetch anything at all (SNOW-925).
   *
   * The endpoints Sync now needs are rendered onto the panel root by a
   * Django view. ``static/offline.html`` has no server to render
   * them — and no connection either, which is the whole reason that page
   * exists — so a control there would offer a fetch that cannot arrive.
   * One endpoint stands for all of them: they are written together or not
   * at all.
   *
   * @param {HTMLElement} target The panel root, or anything inside it.
   * @returns {boolean}
   */
  function hostCanFetch(target) {
    var host = target && target.closest ? target.closest('[data-offline-audit]') : null;
    return !!(host && host.dataset && host.dataset.regionsUrl);
  }

  /**
   * Quote a row id for use inside an attribute selector.
   *
   * Area rows are keyed ``area:region-CH-4115``, and a colon in a
   * selector is a pseudo-class. ``CSS.escape`` where the browser has it,
   * a backslash before every non-word character otherwise — this runs on
   * the offline page, which is the one surface with no polyfills at all.
   *
   * @param {string} value
   * @returns {string}
   */
  function cssEscape(value) {
    if (typeof CSS !== 'undefined' && typeof CSS.escape === 'function') {
      return CSS.escape(value);
    }
    return String(value).replace(/[^\w-]/g, '\\$&');
  }

  /**
   * The summary and the count, appended under the finished log.
   *
   * @param {HTMLElement} target
   * @param {Object} report
   * @param {Record<string, string>} t
   */
  function renderSummary(target, report, t) {
    var doc = target.ownerDocument;
    var summary = doc.createElement('div');
    summary.setAttribute('data-audit-summary', '');
    summary.setAttribute('data-audit-status', report.verdict.status);
    var verdict = doc.createElement('p');
    verdict.setAttribute('data-audit-verdict', '');
    verdict.textContent = report.verdict.text;
    summary.appendChild(verdict);
    if (report.summary) {
      var detail = doc.createElement('p');
      detail.setAttribute('data-audit-detail', '');
      detail.textContent = report.summary;
      summary.appendChild(detail);
    }
    target.appendChild(summary);

    var counts = doc.createElement('p');
    counts.setAttribute('data-audit-counts', '');
    // "11 of 12 available offline" under "this device is not set up for
    // offline use" is the tally contradicting the verdict directly above
    // it. Every one of those eleven is CONDITIONAL on the thing that just
    // failed — the data is there and none of it is reachable — so a
    // blocked device gets a line that says exactly that instead.
    var key = report.verdict.status === 'fail' ? 'counts-line-blocked' : 'counts-line';
    counts.textContent = String(t[key] || FALLBACKS[key])
      .replace('%(yes)s', String(report.counts.yes))
      .replace('%(total)s', String(report.counts.total));
    target.appendChild(counts);
  }

  /**
   * Paint a finished report in one go, no build.
   *
   * The reduced-motion path, and the one the tests drive: the reveal is
   * decoration over a report that is complete before it starts, so
   * skipping it loses nothing.
   *
   * @param {HTMLElement} target
   * @param {Object} report
   * @param {Record<string, string>} t
   */
  function render(target, report, t) {
    renderLog(target, report);
    if (!report.pending) renderSummary(target, report, t);
  }

  /**
   * Whether this device has asked for less animation.
   *
   * @returns {boolean}
   */
  function prefersReducedMotion() {
    try {
      return !!(
        self.matchMedia && self.matchMedia('(prefers-reduced-motion: reduce)').matches
      );
    } catch (_err) {
      return false;
    }
  }

  /**
   * Wait, as a promise.
   *
   * @param {number} ms
   * @returns {Promise<void>}
   */
  function wait(ms) {
    return new Promise(function (resolve) {
      setTimeout(resolve, ms);
    });
  }

  /**
   * Paint the log unanswered, then fill each answer in on a fixed
   * cadence, then the summary.
   *
   * The order matters: the whole list of questions is on screen before
   * the first answer lands, so the reader sees what is being asked rather
   * than watching rows appear out of nothing. Every reading was taken
   * before this was called.
   *
   * @param {HTMLElement} target
   * @param {Object} report
   * @param {Record<string, string>} t
   * @returns {Promise<void>}
   */
  async function build(target, report, t) {
    if (prefersReducedMotion()) {
      render(target, report, t);
      return;
    }
    var blanked = {
      sections: report.sections.map(function (section) {
        return {
          id: section.id,
          title: section.title,
          checks: section.checks.map(function (check) {
            return {
              id: check.id,
              label: check.label,
              value: t['answer-pending'] || FALLBACKS['answer-pending'],
              status: 'pending',
            };
          }),
        };
      }),
    };
    renderLog(target, blanked);
    for (var i = 0; i < report.sections.length; i += 1) {
      var checks = report.sections[i].checks;
      for (var j = 0; j < checks.length; j += 1) {
        await wait(ROW_INTERVAL_MS);
        revealRow(target, checks[j]);
      }
    }
    renderSummary(target, report, t);
  }

  /**
   * SNOW-951: the area the URL asks this page to bring up to date, taken
   * once and removed from the address bar in the same breath.
   *
   * The network menu's "Get ready for offline" (SNOW-1141; per-area until
   * then) runs in place on the map page, where
   * `pwaBasemapDownloads.syncArea` exists, and NAVIGATES here with
   * `?sync=all` everywhere else — `basemap_download_core.js` is 140KB of map-and-this-
   * page-only code, there is no lazy-script precedent in the tree, and the
   * two content-fetch implementations genuinely differ (day range, which
   * feeds), so a third copy of the stamp rule is exactly what this avoids.
   * The param is the whole handover.
   *
   * The removal is `replaceState` rather than a flag, which buys two
   * things from one call: a reload does not re-run a fetch the user asked
   * for once, and a second bound host on the same page finds nothing left
   * to take.
   *
   * @returns {string} The requested id, `'all'`, or `''`. An id is either
   *   an area id as minted (`region-CH-4115`, `custom-a1`) or a bare region id — see
   *   `syncRequestedArea` for why both are accepted and why resolving
   *   between them happens here rather than in the menu.
   */
  function takeRequestedSyncArea() {
    var search = self.location ? self.location.search : '';
    if (!search) return '';
    var requested = '';
    try {
      requested = new URLSearchParams(search).get('sync') || '';
    } catch (_err) {
      // A URL this runtime will not parse is not an instruction.
      return '';
    }
    if (!requested) return '';
    try {
      var url = new URL(self.location.href);
      url.searchParams.delete('sync');
      self.history.replaceState(null, '', url.pathname + url.search + url.hash);
    } catch (_err) {
      // Best-effort: a browser that refuses the rewrite costs a repeated
      // fetch on reload, which is wasteful rather than wrong.
    }
    return requested;
  }

  /**
   * Bind one host's markup.
   *
   * Every control is optional. The offline page carries no Save button
   * (there is nothing to save without a connection) and a host that omits
   * Copy simply has no Copy.
   *
   * @param {HTMLElement} root
   */
  function bind(root) {
    var t = strings();
    var output = root.querySelector('[data-offline-audit-output]');
    var runButton = root.querySelector('[data-offline-audit-run]');
    var copyButton = root.querySelector('[data-offline-audit-copy]');
    var saveButton = root.querySelector('[data-offline-audit-save]');
    var statusEl = root.querySelector('[data-offline-audit-status]');
    if (!output) return;

    var lastReport = null;
    // SNOW-1308: the readings the last run or read collected, shared with
    // the `/offline/` panels (`offline_journey.js`) — one storage walk
    // answers both the report and the panels.
    var lastReadings = null;
    // SNOW-1308: whether this page was opened with `?sync=all`, so a
    // panel's "tap to fix" runs the whole "Get ready for offline" rather
    // than one area.
    var syncAllRequested = false;
    // One run at a time. Two interleaved collections paint the same
    // output element, and the loser's reveal finishes last — so a second
    // press part way through the first run could leave rows answered from
    // a report the summary underneath them did not come from.
    var running = false;

    var say = function (message) {
      if (statusEl) statusEl.textContent = message || '';
    };

    /**
     * SNOW-1308: hand the readings to whoever paints from them — the
     * panels — with what they need to offer controls. An event rather than
     * a call, because the panels are a separate module that may not be on
     * the page at all.
     */
    var publish = function () {
      var detail = latest();
      try {
        root.ownerDocument.dispatchEvent(
          new CustomEvent('snowdesk:offline-readings', { detail: detail }),
        );
      } catch (_err) {
        // A host with no CustomEvent has no panels to tell.
      }
    };

    var latest = function () {
      return {
        root: root,
        readings: lastReadings,
        report: lastReport,
        canFetch: hostCanFetch(root),
        syncAllRequested: syncAllRequested,
        running: running,
      };
    };

    var collectSafely = async function () {
      try {
        return await collect(root);
      } catch (err) {
        // A report that cannot be taken is itself a finding, and it gets
        // painted like any other.
        return { now: new Date().toISOString(), failure: describeError(err) };
      }
    };

    // SNOW-1308: the read `refresh` is taking, if one is. A press on Run
    // the check during it waits for it rather than being dropped.
    var reading = null;

    var run = async function () {
      if (reading) await reading;
      if (running) return;
      running = true;
      try {
        await runOnce();
      } finally {
        running = false;
      }
      publish();
      drainQueued();
    };

    // SNOW-1308 review: a refresh asked for while something else holds
    // `running` (a run, a Sync now, a read) is QUEUED, not dropped — a
    // Remove pressed mid-run must still end in a repaint from storage. At
    // most one is held; every caller asking meanwhile shares it.
    var queued = null;
    var resolveQueued = null;
    var drainQueued = function () {
      if (!queued || running) return;
      var resolve = resolveQueued;
      queued = null;
      resolveQueued = null;
      refreshNow().then(resolve, resolve);
    };

    /**
     * SNOW-1308: take the readings and hand them to the panels without
     * painting the report — what the page does on load, so every area's
     * panel is answered before anyone presses Run the check. A report
     * already on screen is re-run instead, so it never sits answering from
     * readings older than the panels above it.
     */
    var refresh = function () {
      if (running) {
        if (!queued) {
          queued = new Promise(function (resolve) {
            resolveQueued = resolve;
          });
        }
        return queued;
      }
      return refreshNow();
    };

    var refreshNow = async function () {
      if (!output.hidden) {
        await run();
        return;
      }
      running = true;
      reading = (async function () {
        try {
          lastReadings = await collectSafely();
        } finally {
          running = false;
          reading = null;
        }
      })();
      await reading;
      publish();
      drainQueued();
    };

    var runOnce = async function () {
      var core = self.pwaOfflineAuditCore;
      if (!core) {
        // The core is precached separately from this file (AUDIT_SCRIPTS,
        // sw.js) and either can be the one a device is missing. Say so
        // rather than throwing on the first property read and leaving the
        // button looking broken.
        say(t['check-failed'] || FALLBACKS['check-failed']);
        return;
      }
      say(t.running || FALLBACKS.running);
      // The fixed questions, unanswered, before anything is read.
      output.hidden = false;
      renderLog(output, core.pendingReport(t));

      // Nothing below this point may leave the status line reading
      // "Checking…". Every reading is already bounded, so a hang cannot
      // get here — but a THROW could, and did nothing visible when it
      // did: `run()` is called unawaited from a click handler, so a
      // rejection became an unhandled promise nobody on a phone can see,
      // and the panel sat on its skeleton for ever.
      var readings = await collectSafely();
      lastReadings = readings;

      try {
        lastReport = core.buildReport(readings, t);
        try {
          logReport(lastReport);
        } catch (_logErr) {
          // The trace must never cost the report.
        }
        output.hidden = false;
        await build(output, lastReport, t);
      } catch (err) {
        // The collector came back and the renderer did not. Fall back to
        // the report with no reveal — `render` is the same paint without
        // the animation — and if even that fails there is nothing left to
        // try but the status line.
        try {
          lastReport = core.buildReport(
            { now: new Date().toISOString(), failure: describeError(err) },
            t,
          );
          render(output, lastReport, t);
        } catch (_err2) {
          lastReport = null;
        }
      }

      // The status line carries only what the report itself cannot: that
      // it is a report about a failure.
      say(readings.failure ? t['check-failed'] || FALLBACKS['check-failed'] : '');

      // Copy is offered for any report at all, including a failed one.
      // That is the whole escape route from a phone with no devtools: the
      // run that went wrong is exactly the one worth sending in.
      if (copyButton) copyButton.hidden = !lastReport;
      if (saveButton) {
        // Offered only when it could actually work, and only when it is
        // the thing that would help: a controlled page, a connection, and
        // a map page that is not already saved for this account.
        //
        // The id and the status are the core's, not this module's
        // vocabulary. Both were once invented here — a row called
        // `map-page` and a status of `ok`, neither of which the core has
        // ever produced — so the lookup found nothing and the control was
        // hidden on every device. The real names are `app-opens` and the
        // AuditStatus union, whose pass value is `yes`.
        //
        // Every failing state, with no exceptions — SNOW-912 made the warm
        // repair every one of them.
        var pageCheck = null;
        if (lastReport) {
          lastReport.sections.forEach(function (section) {
            section.checks.forEach(function (check) {
              if (check.id === 'app-opens') pageCheck = check;
            });
          });
        }
        saveButton.hidden = !(
          readings.online &&
          readings.serviceWorker &&
          readings.serviceWorker.controlled &&
          pageCheck &&
          pageCheck.status !== 'yes'
        );
      }
    };

    if (runButton) {
      runButton.addEventListener('click', function () {
        run();
      });
    }

    if (copyButton) {
      copyButton.addEventListener('click', async function () {
        if (!lastReport) return;
        var text = reportTextFor(lastReport);
        try {
          await navigator.clipboard.writeText(text);
          say(t.copied || FALLBACKS.copied);
        } catch (_err) {
          say(t['copy-failed'] || FALLBACKS['copy-failed']);
        }
      });
    }

    /**
     * Whether this host can run Sync now for one area, by the readings it
     * last took (SNOW-925's gate, read here since SNOW-1308 moved the
     * control onto the panels).
     *
     * @param {string} areaId
     * @returns {boolean}
     */
    var syncable = function (areaId) {
      var core = self.pwaOfflineAuditCore;
      if (!core || !lastReadings || !hostCanFetch(root)) return false;
      return core.chosenAreas(lastReadings).some(function (area) {
        return area.id === areaId && core.completableArea(area, lastReadings.now);
      });
    };

    /**
     * Fetch everything this page can fetch for one area, then re-check it.
     *
     * The payload behind each panel's Sync now (SNOW-925; on the panels
     * since SNOW-1308). The order is cheapest first, and the last step is
     * the point: storage is re-read and the panels repainted from what is
     * there. Nothing else on the site claims a download succeeded without
     * verifying it, and this is not going to be the first thing that does.
     *
     *   1. the map shell, if the report just said it is not saved;
     *   2. the four overlay feeds, whole and unfiltered;
     *   3. the bulletins and weather sheets inside THIS area's boundary,
     *      and the reader's own things in it.
     *
     * What it deliberately does NOT do is fetch tiles. The tile half needs
     * the loaded basemap style, which exists only on the map — so an area
     * whose tiles do not verify is not offered this at all
     * (`completableArea`), and its panel names the map instead.
     *
     * @param {string} areaId
     * @returns {Promise<boolean>} Whether it ran and everything landed.
     */
    async function completeArea(areaId) {
      if (running || !syncable(areaId)) return false;
      running = true;
      publish();
      say(t.completing || FALLBACKS.completing);
      var ok = false;
      try {
        ok = await fetchAreaContent(root, areaId, lastReport || reportFor(lastReadings));
      } catch (_err) {
        ok = false;
      }
      say(
        ok
          ? t['completed'] || FALLBACKS['completed']
          : t['complete-failed'] || FALLBACKS['complete-failed'],
      );
      running = false;
      // Always, success or not: a run that half landed has still changed
      // what is on disk, and the panels must say what is true now rather
      // than what they said before the press.
      await refresh();
      return ok;
    }

    /**
     * The report for a set of readings, built without painting — what
     * `fetchAreaContent` reads its `app-opens` row from when Sync now is
     * pressed before anyone ran the check.
     *
     * @param {Object|null} readings
     * @returns {Object|null}
     */
    function reportFor(readings) {
      var core = self.pwaOfflineAuditCore;
      if (!core || !readings) return null;
      try {
        return core.buildReport(readings, t);
      } catch (_err) {
        return null;
      }
    }

    /**
     * SNOW-951: run the report, then update the area the URL named.
     *
     * The report FIRST: it is what the page answers with either way. If
     * the area can be updated, Sync now runs and the panels re-read
     * storage; if it cannot — its tiles do not verify — its panel names
     * the remedy instead of a press that silently did nothing.
     *
     * Both id forms resolve HERE: the bucket id as minted, or a bare region
     * id through `pwaBasemapDownloadCore.areaIdForRegion`, which owns the
     * bucket-id format. The value is a URL parameter, so it is compared,
     * never interpolated into a selector.
     *
     * @param {string} requested The `?sync=` value.
     * @returns {Promise<void>}
     */
    async function syncRequestedArea(requested) {
      if (requested === 'all') {
        await syncAllAreas();
        return;
      }
      await run();
      var core = self.pwaBasemapDownloadCore;
      var candidates = [requested];
      if (core && typeof core.areaIdForRegion === 'function') {
        candidates.push(core.areaIdForRegion(requested));
      }
      for (var i = 0; i < candidates.length; i += 1) {
        if (syncable(candidates[i])) {
          await completeArea(candidates[i]);
          return;
        }
      }
    }

    /**
     * SNOW-1141: `?sync=all` — the network menu's "Get ready for offline",
     * run here because this page is not the map.
     *
     * The SAME runner as the menu's (`offline_ready_core.js`): the queue
     * drains first, then every downloaded area in turn. What differs is
     * only what "one area" means on this page — its own content fetch
     * (`fetchAreaContent`, as Sync now uses), and nothing at all for an
     * area whose tiles do not verify: this page cannot mend tiles, so such
     * an area counts as not ready.
     *
     * The report runs FIRST, to learn which areas there are, and the
     * readings are taken AGAIN LAST, which is the proof. The outcome line
     * goes in the status line after that.
     *
     * @returns {Promise<void>}
     */
    async function syncAllAreas() {
      syncAllRequested = true;
      await run();
      var ready = self.pwaOfflineReadyCore;
      var core = self.pwaOfflineAuditCore;
      if (!ready || !core || !lastReadings || running) return;
      var areas = core.chosenAreas(lastReadings).map(function (area) {
        return area.id;
      });
      var fetchable = {};
      areas.forEach(function (id) {
        if (syncable(id)) fetchable[id] = true;
      });
      var report = lastReport || reportFor(lastReadings);
      var shell = {};
      running = true;
      publish();
      var result;
      try {
        result = await ready.run({
          drain: function () {
            var queue = self.pwaMutationQueue;
            return queue && typeof queue.drain === 'function' ? queue.drain() : undefined;
          },
          waiting: async function () {
            var db = self.pwaDb;
            if (!db || typeof db.getAll !== 'function') return 0;
            return ready.waitingCount(await db.getAll('queue:mutations'));
          },
          areas: areas,
          syncOne: async function (areaId, onStage) {
            if (!Object.prototype.hasOwnProperty.call(fetchable, areaId)) return 'partial';
            return (await fetchAreaContent(root, areaId, report, shell, onStage))
              ? 'ready'
              : 'partial';
          },
          onStep: function (step) {
            say(ready.progressText(step, t));
          },
        });
      } finally {
        running = false;
      }
      await refresh();
      var described = ready.describe(result, t);
      say([described.summary, described.queue].filter(Boolean).join(' · '));
    }

    if (saveButton) {
      saveButton.addEventListener('click', async function () {
        say(t.saving || FALLBACKS.saving);
        saveButton.disabled = true;
        try {
          // The worker's own warm path, not a `fetch` from here. SNOW-624
          // made it stamp a same-origin HTML response with the principal
          // its body declares — which is the whole reason the entry will
          // be servable offline.
          var result =
            typeof self.pwaWarmCache === 'function'
              ? await self.pwaWarmCache(['/map/'])
              : null;
          if (result && result.ok > 0 && result.failed === 0) {
            say(t.saved || FALLBACKS.saved);
            await run();
          } else {
            say(t['save-failed'] || FALLBACKS['save-failed']);
          }
        } catch (_err) {
          say(t['save-failed'] || FALLBACKS['save-failed']);
        } finally {
          saveButton.disabled = false;
        }
      });
    }

    controllers.push({
      root: root,
      latest: latest,
      refresh: refresh,
      syncArea: completeArea,
      syncAll: syncAllAreas,
    });

    // SNOW-951/1141: the handover from the network menu on a page that is
    // not the map — one area by id, or `all` for "Get ready for offline".
    // Last in `bind`, because it runs the report and everything above it
    // has to be listening by then.
    var requestedSync = takeRequestedSyncArea();
    if (requestedSync === 'all') syncAllRequested = true;
    if (requestedSync) syncRequestedArea(requestedSync);
  }

  // SNOW-1308: one controller per bound host, for the panels to ask.
  var controllers = [];

  /**
   * The controller for one host, or the first on the page.
   *
   * @param {HTMLElement} [root]
   * @returns {Object|null}
   */
  function controllerFor(root) {
    // The most recent binding first, and only one still in the document:
    // a host that was replaced (a re-render, a test) must not answer for
    // the one on the page now.
    for (var i = controllers.length - 1; i >= 0; i -= 1) {
      var c = controllers[i];
      if (root ? c.root === root : c.root.isConnected !== false) return c;
    }
    return null;
  }


  /**
   * The account this page was rendered for, from its ``pwa-user-id`` meta.
   *
   * @returns {string} The uuid, or ``''`` when signed out or absent.
   */
  function pageUser() {
    var meta = document.querySelector('meta[name="pwa-user-id"]');
    return (meta && meta.getAttribute('content')) || '';
  }

  /**
   * Write each row that is not Yes to the debug log, with its reason.
   *
   * The check used to leave no trace there, so a recorded session showed
   * the page loading and nothing about why "The app opens" said No. One
   * line per such row, and only while recording is on.
   *
   * @param {*} report
   * @returns {void}
   */
  function logReport(report) {
    var log = window.pwaDebugLog;
    var core = self.pwaOfflineAuditCore;
    if (!log || !log.on || !core || !report || !Array.isArray(report.sections)) return;
    report.sections.forEach(function (/** @type {*} */ section) {
      (section.checks || []).forEach(function (/** @type {*} */ check) {
        if (check.status === 'yes') return;
        log.record('cache', 'audit.row', {
          id: check.id,
          status: check.status,
          reason: check.reason || null,
          missing: core.missingLine(check.missing) || null,
          stamped: check.stamped || null,
          current: check.current || null,
          // What this page was rendered for, beside what the device has
          // recorded: a gap between them is a stale record, not a stale page.
          page: check.stamped ? core.shortPrincipal(pageUser() || 'anonymous') : null,
        });
      });
    });
  }

  /**
   * One line naming what went wrong, for the failure report.
   *
   * It reaches the reader only through Copy, so it is for whoever is sent
   * the report rather than for the person holding the phone — which is
   * why it is the raw message and not a translated sentence.
   *
   * @param {*} err
   * @returns {string}
   */
  function describeError(err) {
    if (!err) return 'unknown error';
    if (err.name && err.message) return err.name + ': ' + err.message;
    return String(err.message || err);
  }

  /**
   * The deployed app version, for a copied report.
   *
   * @returns {string} Empty where the meta tag is absent — the offline
   *   page carries none.
   */
  function appVersion() {
    var meta = document.querySelector('meta[name="pwa-app-version"]');
    return (meta && meta.getAttribute('content')) || '';
  }

  /**
   * The text a copied report carries: the report, and the page, browser and
   * build it was taken on. One helper for /offline/'s Copy button and for
   * `copyReport`, so the two copies cannot drift (SNOW-1488).
   *
   * @param {Object} report `pwaOfflineAuditCore.buildReport`'s answer.
   * @returns {string}
   */
  function reportTextFor(report) {
    return self.pwaOfflineAuditCore.reportText(report, {
      url: self.location ? self.location.href : '',
      userAgent: navigator.userAgent,
      appVersion: appVersion(),
    });
  }

  /**
   * SNOW-1488: take the report and put it on the clipboard, from a page
   * with no audit panel — the map's Downloads sheet, whose "…" menu is how
   * a reader of the installed app (no address bar) reaches the report.
   *
   * Collected against `host`, which carries the same inputs `/offline/`'s
   * `[data-offline-audit]` does (includes/_offline_audit_host_attrs.html),
   * so the copy holds the same checks. A collection that throws is copied
   * as the failure report /offline/ paints for it, since a report that
   * could not be taken is itself the finding.
   *
   * Its words come from `strings()`: the map renders no audit strings
   * template, so they are the English fallbacks there, and the copy is a
   * diagnostic for whoever it is sent to rather than a surface.
   *
   * The clipboard is asked before the report is taken. Collecting crosses
   * the service worker, Cache Storage and IndexedDB, and WebKit drops the
   * tap's user activation across those, refusing a write made afterwards
   * (https://bugs.webkit.org/show_bug.cgi?id=222262). So where
   * `ClipboardItem` exists, `clipboard.write` is called within the tap with
   * an item whose text is a promise the collection resolves. Elsewhere the
   * text is written once taken, as /offline/'s button does.
   *
   * Call it from the click handler, before any `await`.
   *
   * It answers once the report has been taken, even when the clipboard
   * refused it first, so no collection outlives the call (SNOW-1634).
   *
   * @param {HTMLElement|null} host
   * @returns {Promise<boolean>} Whether the clipboard took it.
   */
  function copyReport(host) {
    var core = self.pwaOfflineAuditCore;
    if (!core) return Promise.resolve(false);
    var text = collect(host)
      .catch(function (err) {
        return { now: new Date().toISOString(), failure: describeError(err) };
      })
      .then(function (readings) {
        return reportTextFor(core.buildReport(readings, strings()));
      });
    var clipboard = navigator.clipboard;
    var written;
    try {
      if (typeof ClipboardItem === 'function' && clipboard && typeof clipboard.write === 'function') {
        var item = new ClipboardItem({
          'text/plain': text.then(function (value) {
            return new Blob([value], { type: 'text/plain' });
          }),
        });
        written = clipboard.write([item]);
      } else {
        written = text.then(function (value) {
          return clipboard.writeText(value);
        });
      }
    } catch (err) {
      written = Promise.reject(err);
    }
    var answered = Promise.resolve(written).then(
      function () {
        return true;
      },
      function () {
        return false;
      },
    );
    // SNOW-1634: answer only once the report has been taken as well. A
    // clipboard that refuses at once would otherwise answer while the
    // collection is still running, and that work would outlive the caller:
    // in Vitest it ran on past its file's teardown and threw from there.
    var taken = text.then(
      function () {},
      function () {},
    );
    return Promise.all([answered, taken]).then(function (results) {
      return results[0];
    });
  }

  /**
   * Bind every host present on this page.
   *
   * @returns {void}
   */
  function init() {
    var roots = document.querySelectorAll(ROOT_SELECTOR);
    for (var i = 0; i < roots.length; i += 1) {
      bind(/** @type {HTMLElement} */ (roots[i]));
    }
  }

  self.pwaOfflineAudit = Object.freeze({
    canOpenMap: canOpenMap,
    collect: collect,
    render: render,
    build: build,
    init: init,
    // SNOW-1308: the `/offline/` panels read the same collection the
    // report does, and act through the same Sync now and re-read. Each
    // takes an optional host root and defaults to the first on the page.
    // `latest` answers `{root, readings, report, canFetch,
    // syncAllRequested, running}` (readings null until the first read);
    // every change is also announced as `snowdesk:offline-readings` on the
    // document, carrying the same object.
    // SNOW-1415: the panels stamp what they read on each record, so the
    // connection panel can answer on pages that cannot read tiles.
    stampVerified: stampAreaVerified,
    // SNOW-1488: the Downloads sheet's Copy report; see `copyReport`.
    copyReport: copyReport,
    latest: function (root) {
      var c = controllerFor(root);
      return c ? c.latest() : null;
    },
    refresh: function (root) {
      var c = controllerFor(root);
      return c ? c.refresh() : Promise.resolve();
    },
    syncArea: function (areaId, root) {
      var c = controllerFor(root);
      return c ? c.syncArea(areaId) : Promise.resolve(false);
    },
    syncAll: function (root) {
      var c = controllerFor(root);
      return c ? c.syncAll() : Promise.resolve();
    },
  });

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
