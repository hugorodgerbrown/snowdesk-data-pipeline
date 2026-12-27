// @ts-check
/*
 * static/js/offline_audit_core.js — answer "what will work offline?" from
 * one set of raw storage readings (SNOW-907).
 *
 * ## The question, and the shape that follows from it
 *
 * The readout is a FIXED list of capabilities, each answered Yes or No.
 * Not an inventory: how many program files are cached, how many reports
 * are stored, how many saved places there are — none of that is a
 * question anyone has. "Will the bulletins I have opened still open?" is.
 *
 * So ``ROWS`` below is a constant, declared in full before anything is
 * read, and every run resolves exactly those rows in exactly that order.
 * A device with nothing stored produces the same thirteen rows as a
 * device with everything, all reading No. That is what makes the table
 * scannable, comparable between runs, and paintable before the first
 * reading has landed — the panel draws the whole list as waiting, then
 * fills each answer in.
 *
 * Several rows are answered from more than one reading. "The app opens"
 * is the map page's HTML being in the shell cache AND its
 * ``X-SW-Principal`` stamp matching the account signed in now — the two
 * halves of the failure that produced this ticket. The user does not care
 * which half; the summary tells them, the row does not.
 *
 * ## Why the principal half matters
 *
 * A region downloaded before a journey is irrelevant if the map page's
 * own HTML was never cached, or was cached under a different account:
 * ``sw.js``'s ``_networkFirstFallback`` refuses an entry whose stamp does
 * not match and falls through to ``offline.html`` without saying so
 * anywhere. Nothing on the device reported either condition before this
 * module.
 *
 * ## The log and the summary do different jobs
 *
 * **The log is evidence.** One line per capability, and strictly one:
 * label, answer. Its job is to show that thirteen separate things were
 * looked at, which is what makes the conclusion believable — nobody
 * trusts a single green tick from the app that just failed them.
 *
 * **The summary is the answer.** A verdict sentence plus one paragraph of
 * ordinary prose saying what to expect and what fixes it. It is where
 * detail a row cannot hold goes: which area is incomplete, which account
 * the saved page belongs to.
 *
 * A row NEVER carries its own explanation. Per-row helper text made the
 * panel three times taller, turned scanning into reading, and printed one
 * shared remedy once per row — ``composeSummary`` says it once instead.
 *
 * ## Two rules the whole report follows
 *
 * **A reading that could not be taken is ``unknown``, never ``yes``.** The
 * report is read by someone already let down once by a surface that said
 * everything was fine, so the absence of evidence takes its own state and
 * counts towards nothing in either direction.
 *
 * **A No is not always a fault.** A row marked ``critical`` blocks the
 * headline verdict when it answers No — there is no point telling someone
 * their bulletins are saved if the app will not open. Every other No is
 * simply something this device cannot do offline, which is worth knowing
 * and is not an error.
 *
 * Pure: no DOM, no fetch, no storage. Every reading arrives as an
 * argument, collected by ``offline_audit.js``, which is also the only
 * caller.
 */

(function () {
  'use strict';

  /**
   * @typedef {'yes'|'no'|'blocked'|'unknown'|'pending'|'info'} AuditStatus
   *   ``blocked`` is a No on a critical row — the same answer, but the
   *   reason the verdict is a failure rather than a limitation. ``info``
   *   (SNOW-1483) is a setting or a state, not a capability: Offline mode,
   *   or the app noticing there is no signal. It is said, never counted,
   *   and never makes the verdict less than the all-clear.
   */

  /**
   * One line of the log.
   *
   * @typedef {Object} AuditCheck
   * @property {string} id
   * @property {string} label The capability, phrased as the thing the
   *   user wants ("Bulletins you have opened").
   * @property {string} value The answer. Yes / No / — and nothing longer:
   *   the row is one line and detail belongs in the summary.
   * @property {AuditStatus} status
   * @property {string} [reason] An untranslated discriminator, where the
   *   verdict has to tell two failures of the same row apart.
   * @property {string[]} [missing] The same-origin urls a No is missing,
   *   for the copied report and the debug log (app-opens: its scripts).
   * @property {string} [stamped] For a ``principal`` No: whom the saved
   *   copy was rendered for, shortened.
   * @property {string} [current] For a ``principal`` No: who this device
   *   records as signed in, shortened.
   * @property {string} [group] Which remedy this row's No shares with
   *   others, for ``composeSummary``.
   * @property {string} [effect] What the user will notice, as a verb
   *   phrase completing the group's lead ("will look plain"). It names
   *   its own subject, so the lead needs no separate list of them.
   * @property {string} [note] A standalone summary clause, for a No that
   *   shares its remedy with nothing else.
   */

  /**
   * @typedef {Object} AuditSection
   * @property {string} id
   * @property {string} title
   * @property {AuditCheck[]} checks
   */

  /**
   * @typedef {Object} AuditReport
   * @property {{status: 'ok'|'warn'|'fail'|'pending', text: string}} verdict
   * @property {string} summary The paragraph under the verdict. Empty
   *   when the verdict is the whole truth.
   * @property {AuditSection[]} sections
   * @property {{total: number, yes: number, no: number}} counts
   * @property {string} generatedAt ISO 8601.
   * @property {{timedOut: string[], latched?: boolean}|null} [degraded]
   *   Which readings did not answer, where some did not. Carried for
   *   ``reportText``: on a phone with no devtools, a copied report is the
   *   only place this ever exists.
   * @property {string|null} [failure] Set where the collection threw
   *   rather than returning readings.
   * @property {boolean} pending True for the skeleton painted before any
   *   reading has landed.
   * @property {Array<{name: string, steps: Array<any>}>} [areaSteps]
   *   SNOW-1487: what each area's last sync did not finish.
   * @property {Array<{name: string, run: any}>} [lastDownloads]
   *   SNOW-1582: the latest run of each area's download log.
   */

  /**
   * @typedef {Object} ShellEntry
   * @property {string} url
   * @property {boolean} [isPage] Whether the entry is page HTML rather
   *   than an asset — decided by the collector, which is the half that
   *   can afford to look.
   * @property {string|null} [principal] The ``X-SW-Principal`` stamp, on
   *   pages and (SNOW-1308) the principal-scoped families
   *   ``isPrincipalScoped`` names. Null where there is none, which is
   *   never servable.
   * @property {boolean} [stampUnread] SNOW-1308: the stamp's read did not
   *   come back — unknown, never "another account's".
   */

  /**
   * @typedef {Object} AreaReading
   * @property {string} id
   * @property {'region'|'custom'|'base'} [kind]
   * @property {string} [type] 'dropzone' on a drop-zone download — see
   *   ``areaKind``.
   * @property {string} [name]
   * @property {number} [ordinal] A custom area's number, for its default
   *   name when it has no stored one (SNOW-1133).
   * @property {string|null} [basemapKey]
   * @property {number} [bytes]
   * @property {string[]} [deps]
   * @property {Array<{key: (string|null), template: *, deps: string[]}>|null} [basemaps]
   *   SNOW-1478: every map the area holds, when its download wrote the list.
   * @property {boolean} [bucketPresent]
   * @property {boolean} [bucketReadable] False where the bucket read did
   *   not answer. Distinct from ``bucketPresent: false``, which is a
   *   bucket that WAS read and is not there — the difference between "this
   *   download is gone" and "we could not look", and the report may only
   *   say the first of those.
   * @property {string|null} [contentAt] SNOW-926: when the bulletins and
   *   weather inside this area's boundary were last fetched in full
   *   (SNOW-924 records it). Absent means never — which is every area on
   *   every device on the day that ticket shipped, and is a caveat rather
   *   than a fault: the tiles are the half that decides whether a map
   *   draws, and they are here.
   * @property {string[]} [entries]
   * @property {boolean} [orphaned] SNOW-1138: a pinned bucket no record
   *   accounts for — a download that never finished. The Manage downloads
   *   sheet lists it as "Incomplete" with Remove as its only action, and
   *   this report now lists it too.
   * @property {string[]|null} [terrainTiles] SNOW-1138: the terrain-class
   *   tiles an area downloaded WITH terrain data should hold, derived by
   *   the same rule the sheet applies. Null or absent makes no claim — an
   *   area without the opt-in, or a page that cannot derive them.
   * @property {string[]|null} [elevationTiles] SNOW-1453: the elevation
   *   tiles the same area should hold, on the same flag and terms. Null or
   *   absent makes no claim — a page with no 3D view renders no template.
   */

  /**
   * Everything ``offline_audit.js`` managed to read. Every field is
   * optional: a device broken enough to fail these reads is exactly the
   * device whose user is reading this.
   *
   * @typedef {Object} AuditReadings
   * @property {string} [now]
   * @property {boolean} [online]
   * @property {{supported?: boolean, registered?: boolean,
   *   controlled?: boolean}} [serviceWorker]
   * @property {{usage?: number, quota?: number, persisted?: boolean}|null}
   *   [storage]
   * @property {ShellEntry[]} [shellEntries]
   * @property {string|null} [currentPrincipal]
   * @property {string} [mapPath]
   * @property {string[]|null} [mapDependencies] SNOW-912: the same-origin
   *   modules the cached map page's HTML boots from. Null when there is no
   *   page to read, or its body could not be read — answered No, not Yes.
   * @property {string|null} [mapDay] SNOW-914: the day the cached map page
   *   will open on — its own ``data-today``, which is the date its boot
   *   fetch puts in the ratings URL. Null where no page carries one.
   * @property {string|null} [selectedBasemap] SNOW-913: the basemap key the
   *   reader is looking at — their stored choice, or the deployed default
   *   where a server could say. Null only where neither is knowable
   *   (static/offline.html, nothing chosen), in which case no row claims to
   *   be the current one.
   * @property {AreaReading[]} [areas]
   * @property {Record<string, 'tiles'|'style-only'|'none'|null>} [browsed]
   *   SNOW-1058: what the PASSIVE browsing cache (``snowdesk-basemap-v1``)
   *   holds for each basemap the report asks about — see ``browsedState``.
   *   ``null`` is a read that did not come back, which answers unknown
   *   rather than No; a key absent altogether is one nobody could look up
   *   (no style URL to look under), and reads as nothing browsed.
   * @property {Record<string, number|null>} [stores] Row counts by store.
   * @property {Record<string, {features: number|null,
   *   principal?: string|null}>} [overlays] SNOW-914: each
   *   ``data:map_overlays`` row — how many features it holds, and the
   *   principal it was stamped with. Presence alone is not an answer: a row
   *   stamped for another account is refused by the reader, and an empty
   *   FeatureCollection draws nothing.
   * @property {Record<string, {principal?: string|null, rows?: number|null}>} [panelRows]
   *   SNOW-950: each ``data:panel_rows`` row — which panel it belongs to,
   *   the principal it was stamped with, and how many rows its body holds.
   *   Presence alone is not an answer here either: the panel refuses a row
   *   from another session, and a warm for a user with nothing to list
   *   stores a body holding only the empty clause.
   * @property {{count?: number|null}} [mutations]
   * @property {string|null} [networkMode] SNOW-922: the ``meta:app``
   *   ``network.mode`` row — ``'auto'``, ``'offline'`` (the worker's own
   *   latch) or ``'offline-forced'`` (the user's switch). Collected since
   *   SNOW-907 and read by nothing until SNOW-922, which is why a device
   *   the forced mode had stranded got a report that never mentioned it.
   *   ``null`` is genuinely "never set" only when ``dbAvailable`` is true.
   * @property {boolean} [dbAvailable]
   * @property {boolean} [cachesReadable] False where Cache Storage could
   *   not be LISTED. Every row read out of it then answers unknown: an
   *   empty ``shellEntries`` is indistinguishable from an unread one, and
   *   the No it would otherwise produce is this panel's loudest claim.
   * @property {boolean} [shellPartial] True where the listing came back
   *   but opening a page in it did not — a narrower failure costing only
   *   the rows that need a page's stamp or its body.
   * @property {{timedOut: string[], latched?: boolean}|null} [degraded]
   *   Which readings overran their budget. See ``bounded`` in
   *   offline_audit.js and
   *   docs/decisions/bounded-offline-read-paths.md.
   * @property {string|null} [failure] Set where the collection threw. Every
   *   row then answers unknown — a check that did not run diagnoses
   *   nothing.
   * @property {Array<any>|null} [downloadRuns] SNOW-1582: every entry of
   *   ``log:download_runs`` — each download's own log — as read (a closed
   *   page's running entry reads as stopped). Null where it could not be
   *   read.
   */

  // The fixed list. Its order is the order it paints, and it is the order
  // the questions depend on each other: nothing below "The app opens" is
  // reachable if that answers No.
  //
  // `critical` marks a row whose No means the app is not usable offline at
  // all, as opposed to one capability being unavailable. Only four rows
  // are: everything else is a limitation worth knowing, not a fault.
  var ROWS = [
    // SNOW-922: was `offline-mode`, labelled "Offline mode is on". It has
    // only ever answered from `serviceWorker.controlled` — "the offline
    // machinery is installed and running" — and that name collided head-on
    // with the network menu's "Offline mode" switch, which is a different
    // thing entirely. A user stranded BY that switch read this row's green
    // Yes as confirmation of it and the report never corrected them, because
    // the mode had no row at all. It has one now, immediately below.
    { id: 'offline-support', section: 'access', critical: true },
    // The user's own switch, and the first row in this list whose No is not
    // necessarily a fault: someone who deliberately turned Offline mode on,
    // on a device whose app is saved, is getting exactly what they asked for.
    // It is a fault only in combination — no network AND no saved page — and
    // `verdictFor` is where those two meet, which is why this row is not
    // `critical` despite being the reason the app will not open.
    { id: 'network-use', section: 'access', critical: false },
    { id: 'app-opens', section: 'access', critical: true },
    { id: 'app-looks-right', section: 'access', critical: false },
    { id: 'danger-ratings', section: 'map', critical: false },
    { id: 'region-shapes', section: 'map', critical: false },
    { id: 'bulletins', section: 'content', critical: false },
    // SNOW-1312: the map's region sheets an area download saves for its
    // regions on today and each forward day — what a downloaded region
    // shows when it is tapped offline.
    { id: 'region-sheets', section: 'content', critical: false },
    { id: 'saved-places', section: 'content', critical: false },
    { id: 'routes', section: 'content', critical: false },
    { id: 'reports', section: 'content', critical: false },
    { id: 'weather', section: 'content', critical: false },
  ];

  // SNOW-1308: there were download rows here too — one named row per area
  // under "Map downloads". They moved to the `/offline/` panels
  // (`offline_journey_core.js`), one panel per area above this report,
  // which read the same collected readings; the report keeps the rows
  // about the app and the map as a whole.
  var SECTIONS = [
    { id: 'access', key: 'section-access' },
    { id: 'map', key: 'section-map' },
    { id: 'content', key: 'section-content' },
  ];

  /**
   * A human byte figure, in the units the rest of the app uses.
   *
   * Zero is treated as absent, not as a measurement. A download record
   * whose byte figure has not landed carries ``bytes: 0`` (SNOW-863) —
   * the tiles are on the device either way — and "0 MB" beside an area
   * that demonstrably holds four hundred tiles is a worse answer than
   * declining to give one.
   *
   * @param {*} bytes
   * @returns {string} ``'—'`` for zero, a negative, or a non-number.
   */
  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined) return '—';
    var n = Number(bytes);
    if (!Number.isFinite(n) || n <= 0) return '—';
    if (n < 1024) return n + ' B';
    if (n < 1024 * 1024) return Math.round(n / 1024) + ' KB';
    var mb = n / (1024 * 1024);
    return (mb < 10 ? mb.toFixed(1) : Math.round(mb)) + ' MB';
  }

  /**
   * Which of ``wanted`` is absent from ``present``.
   *
   * Deliberately the same contract as
   * ``pwaBasemapDownloadCore.missingRenderDependencies`` — subset in the
   * order given, deduplicated, and ``[]`` for an empty ``wanted``, which
   * means "nothing was claimed" and must be read as UNKNOWN rather than
   * as a pass (the three-row resolution rule in
   * docs/decisions/a-downloaded-area-is-verified-by-what-it-renders.md).
   *
   * Restated here rather than imported. That module is 116 KB of tile
   * arithmetic this report has no use for, and it would have to be
   * precached for ``offline.html`` to run the same check — which is the
   * one surface where this check matters most.
   *
   * @param {string[]} wanted
   * @param {Set<string>|string[]} present
   * @returns {string[]}
   */
  function missingFrom(wanted, present) {
    if (!Array.isArray(wanted) || wanted.length === 0) return [];
    var have = present instanceof Set ? present : new Set(present || []);
    var missing = [];
    var seen = new Set();
    for (var i = 0; i < wanted.length; i += 1) {
      var url = wanted[i];
      if (typeof url !== 'string' || !url) continue;
      if (seen.has(url)) continue;
      seen.add(url);
      if (!have.has(url)) missing.push(url);
    }
    return missing;
  }

  /**
   * Which kind of shell-cache entry a URL is.
   *
   * Classified by path rather than by the response's content type: the
   * reading is taken from ``cache.keys()``, which returns Requests, and
   * asking each one for its Response would turn a cheap listing into one
   * round trip per entry on a device that may hold hundreds.
   *
   * @param {string} url
   * SNOW-1312: an HTMX fragment under ``/partials/`` is a ``'partial'``,
   * not a page — the region sheets a download saves are fragments with no
   * principal stamp and no scripts, so reading each one's response the way
   * a page is read would cost a round trip apiece and answer nothing.
   *
   * @returns {'page'|'partial'|'script'|'style'|'font'|'image'|'feed'|'other'}
   */
  function classifyEntry(url) {
    var path = pathOf(url);
    if (path.startsWith('/api/')) return 'feed';
    if (path.startsWith('/partials/')) return 'partial';
    if (/\.m?js$/.test(path)) return 'script';
    if (/\.css$/.test(path)) return 'style';
    if (/\.(woff2?|ttf|otf)$/.test(path)) return 'font';
    if (/\.(png|jpe?g|svg|webp|ico|avif)$/.test(path)) return 'image';
    if (/\.[a-z0-9]{2,5}$/i.test(path)) return 'other';
    return 'page';
  }

  // SNOW-1308: the two non-page families the worker serves offline only
  // under a matching `X-SW-Principal` — a trip's route (`'private-json'`)
  // and a saved pin's place sheet (`'private-partial'`). Restated from
  // sw.js's PRIVATE_JSON_PATH / PRIVATE_PARTIAL_PATH, for the reason this
  // module restates `missingRenderDependencies`: it runs on
  // static/offline.html, where nothing else is loaded. Changing one copy
  // means changing the other.
  var PRIVATE_JSON_PATH =
    /^\/trips\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/route\.geojson$/i;
  var PRIVATE_PARTIAL_PATH =
    /^\/partials\/place-sheet\/favourite\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\/$/i;

  /**
   * Whether a cached url is served offline only to the account it was
   * stamped for (SNOW-1308): any page, a trip's route, a pin's sheet.
   * Public feeds and weather sheets are not.
   *
   * @param {string} url
   * @returns {boolean}
   */
  function isPrincipalScoped(url) {
    var path = pathOf(url);
    return (
      classifyEntry(url) === 'page' ||
      PRIVATE_JSON_PATH.test(path) ||
      PRIVATE_PARTIAL_PATH.test(path)
    );
  }

  /**
   * The same-origin scripts and stylesheets a cached page's HTML asks for
   * (SNOW-912).
   *
   * This is what makes "The app opens" an answer about the page rather
   * than about the cache in general. The row used to pass on
   * ``fileCounts(r).script > 0`` — is there ANY JavaScript here — which is
   * true on every device with a worker, because ``AUDIT_SCRIPTS``
   * precaches two scripts on install. A page saved without the modules it
   * boots from would have read Yes and opened to a blank frame, and a row
   * that says Yes to someone looking at a blank frame costs more than the
   * row is worth.
   *
   * The same rule the download rows already answer to:
   * docs/decisions/a-downloaded-area-is-verified-by-what-it-renders.md. An
   * empty list means the page named nothing, which ``missingFrom`` treats
   * as unknown rather than as a pass.
   *
   * Matched on the URL's extension rather than on the tag, for the reason
   * ``sw.js``'s ``_shellSubresources`` is — a regex over HTML cannot pair
   * an attribute with its element reliably and does not need to. The two
   * implementations are held together by a shared fixture table in
   * tests/js/test_sw.js; they cannot be one function, because the worker
   * is a classic script that would have to importScripts this whole module
   * to reach it.
   *
   * @param {string} html
   * @param {string} origin The page's own origin — same-origin is what the
   *   shell cache holds, and a cross-origin CDN entry is somebody else's
   *   cache policy.
   * @returns {string[]} Absolute URLs, deduplicated, in document order.
   */
  function pageDependencies(html, origin) {
    if (typeof html !== 'string' || !html) return [];
    var urls = /** @type {string[]} */ ([]);
    var seen = new Set();
    var pattern = /(?:src|href|data-[a-z-]+-url)=["']([^"'\s]+\.(?:js|css))(?:\?[^"']*)?["']/gi;
    var match = pattern.exec(html);
    while (match) {
      var absolute = /** @type {string|null} */ (null);
      try {
        var url = new URL(match[1], origin);
        if (url.origin === new URL(origin).origin) absolute = url.toString();
      } catch (_err) {
        absolute = null;
      }
      if (absolute && !seen.has(absolute)) {
        seen.add(absolute);
        urls.push(absolute);
      }
      match = pattern.exec(html);
    }
    return urls;
  }

  /**
   * The basemap catalogue a cached map page carries (SNOW-913).
   *
   * Both halves of what ``map.js`` resolves the visitor's choice against:
   * every ``data-basemap-key`` the picker renders, and the deployed default
   * on ``#map``'s ``data-default-basemap-key``.
   *
   * Read out of the page the device actually holds, for the reason
   * ``pageDay`` is: that page is the one that will boot, and its catalogue
   * is the one the resolution will run against — not whatever the server
   * is serving now.
   *
   * SNOW-1058: and each key's style URL, off the same picker button
   * (``data-basemap-url`` sits beside ``data-basemap-key`` in one tag,
   * ``_map_embed.html``). It is the URL the map fetches its style from,
   * so it is the key the passive browsing cache holds that style under —
   * and without it the report cannot look there at all. Only a tag that
   * carries BOTH counts: the downloads sheet's colour swatches carry a key
   * and no URL, and a swatch is not a catalogue entry.
   *
   * @param {string} html
   * @returns {{keys: string[], fallback: string|null,
   *   urls: Record<string, string>}}
   */
  function pageBasemaps(html) {
    var keys = /** @type {string[]} */ ([]);
    var urls = /** @type {Record<string, string>} */ ({});
    if (typeof html !== 'string' || !html) return { keys: keys, fallback: null, urls: urls };
    var pattern = /data-basemap-key=["']([A-Za-z0-9_-]+)["']/gi;
    var match = pattern.exec(html);
    while (match) {
      if (keys.indexOf(match[1]) === -1) keys.push(match[1]);
      match = pattern.exec(html);
    }
    var tags = /<[^<>]*\bdata-basemap-key=["']([A-Za-z0-9_-]+)["'][^<>]*>/gi;
    var tag = tags.exec(html);
    while (tag) {
      var url = /\bdata-basemap-url=["']([^"']+)["']/i.exec(tag[0]);
      // The template escapes the attribute, so a style URL with a query
      // string arrives as `&amp;` — which is not the URL the map fetched.
      if (url && !urls[tag[1]]) urls[tag[1]] = url[1].replace(/&amp;/g, '&');
      tag = tags.exec(html);
    }
    var fallback = /data-default-basemap-key=["']([A-Za-z0-9_-]+)["']/i.exec(html);
    return { keys: keys, fallback: fallback ? fallback[1] : null, urls: urls };
  }

  // SNOW-1058: a tile is a URL with a numeric `/{z}/{x}/{y}` tail, any
  // extension or none — the rule SNOW-1060 trims the passive cache by
  // (`basemap_cache_core.js`'s `isTileShapedURL`). Restated here rather
  // than imported because this module shares no code with the basemap
  // modules: it also runs on static/offline.html, which loads neither.
  // Read off the PATH, so a tile carrying a `?key=` query still counts.
  var TILE_SHAPED_PATH = /\/\d+\/\d+\/\d+(?:\.[A-Za-z0-9]+)?$/;

  /**
   * Whether a URL has a tile's shape (SNOW-1058) — see ``TILE_SHAPED_PATH``.
   *
   * @param {string} url
   * @returns {boolean}
   */
  function isTileShaped(url) {
    if (typeof url !== 'string' || !url) return false;
    try {
      return TILE_SHAPED_PATH.test(new URL(url, 'https://snowdesk.info').pathname);
    } catch (_err) {
      return false;
    }
  }

  /**
   * Where a source URL's tiles are expected, as a ``site:<domain><dir>``
   * marker, or null where the URL has none to give (SNOW-1058).
   *
   * The DOMAIN is the source's hostname with its first label dropped, once
   * it has three or more: ``vectortiles.geo.admin.ch`` → ``geo.admin.ch``.
   * Not the exact origin, because a TileJSON routinely names tile hosts
   * that are siblings of its own — Swisstopo's sits on
   * ``vectortiles.geo.admin.ch`` and serves its tiles from
   * ``vectortiles0``–``vectortiles4`` — and an origin fallback would read
   * every one of them as another basemap's: a confident No over a map that
   * draws.
   *
   * The DIRECTORY is the source URL's path up to its last ``/``, kept
   * because the domain alone is far too wide: ``geo.admin.ch`` also served
   * the slope overlay (``wmts.geo.admin.ch/…/{z}/{x}/{y}.png``, removed by
   * SNOW-1073), whose tiles sat in the same passive cache — and still may on
   * a device that viewed them — and a domain-only match read one of them as
   * this basemap's ground: a false Yes. SNOW-1072: the same
   * holds on ``tiles.snowdesk-data.info``, which serves the self-hosted
   * OpenFreeMap basemap AND the terrain filter's class tiles
   * (``/terrain-class/v2/{z}/{x}/{y}.png``) — tile-shaped, cached passively
   * when viewed and pinned by a download that includes terrain data; the
   * directory is what keeps them from reading as basemap ground. The tiles of every
   * style shipped share their source's directory: Swisstopo's TileJSON is
   * ``…/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json`` and its tiles
   * ``…/tiles/ch.swisstopo.base.vt/v1.0.0/{z}/{x}/{y}.pbf``; basemap.at's
   * ESRI service root is the directory its ``tile/{z}/{y}/{x}.pbf`` hangs
   * off.
   *
   * @param {string} url
   * @param {string} [base]
   * @returns {string|null}
   */
  function sitePrefix(url, base) {
    try {
      var parsed = base ? new URL(url, base) : new URL(url);
      if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') return null;
      var labels = parsed.hostname.split('.');
      var ip = /^\d+$/.test(labels[labels.length - 1]);
      var site = !ip && labels.length >= 3 ? labels.slice(1).join('.') : parsed.hostname;
      var dir = parsed.pathname.slice(0, parsed.pathname.lastIndexOf('/') + 1) || '/';
      return 'site:' + site + dir;
    } catch (_err) {
      return null;
    }
  }

  /**
   * Whether ``url`` falls under one of ``tileTemplatesForStyle``'s
   * prefixes — a literal URL prefix, or a ``site:<domain><dir>`` marker
   * matching that domain or any subdomain of it, under that directory.
   *
   * @param {string} url
   * @param {string} prefix
   * @returns {boolean}
   */
  function underPrefix(url, prefix) {
    if (prefix.indexOf('site:') !== 0) return url.indexOf(prefix) === 0;
    var marker = prefix.slice(5);
    var slash = marker.indexOf('/');
    var site = slash < 0 ? marker : marker.slice(0, slash);
    var dir = slash < 0 ? '/' : marker.slice(slash);
    try {
      var parsed = new URL(url);
      var host = parsed.hostname;
      var onSite = host === site || host.slice(-(site.length + 1)) === '.' + site;
      return onSite && parsed.pathname.indexOf(dir) === 0;
    } catch (_err) {
      return false;
    }
  }

  /**
   * The URL prefixes a style's tiles are fetched under (SNOW-1058).
   *
   * MapLibre learns a tile URL in one of two ways: a source's own
   * ``tiles`` templates, or the ``tiles`` of the TileJSON its ``url``
   * names. Each template is cut at its first ``{`` — everything before the
   * ``{z}`` is fixed, so any cached tile of that source starts with it.
   * Every host of a multi-host source is its own prefix.
   *
   * A source whose templates cannot be resolved falls back to its URL's
   * SITE (``sitePrefix``) rather than to nothing. Two real cases: an ESRI ``root.json``
   * (basemap.at), whose source ``url`` is not a TileJSON at all — ``map.js``
   * builds the tile path itself (``resolveBasemapStyle``) — and a TileJSON
   * this device does not hold. Neither can be read here, and a tile on
   * that site is still very likely this basemap's; counting it makes the
   * answer more generous only for basemaps that share a site, which the
   * two Swisstopo styles do and genuinely draw for each other. The site,
   * not the exact origin, because the tile hosts are routinely siblings of
   * the source's (``vectortiles0``–``4`` under ``vectortiles``), and an
   * origin fallback read them as absent — a false No.
   *
   * @param {*} style A parsed style document.
   * @param {Record<string, *>} [tileJsonByUrl] Parsed TileJSON documents,
   *   keyed by the source's ``url`` exactly as the style writes it.
   * @param {string} [styleUrl] Where the style came from — the base a
   *   relative source ``url`` resolves against.
   * @returns {string[]}
   */
  function tileTemplatesForStyle(style, tileJsonByUrl, styleUrl) {
    var prefixes = /** @type {string[]} */ ([]);
    var add = /** @param {string|null} prefix */ function (prefix) {
      if (prefix && prefixes.indexOf(prefix) < 0) prefixes.push(prefix);
    };
    var sources = style && typeof style === 'object' ? style.sources : null;
    if (!sources || typeof sources !== 'object') return prefixes;
    var tileJsons = tileJsonByUrl || {};
    Object.keys(sources).forEach(function (id) {
      var source = sources[id];
      if (!source || typeof source !== 'object') return;
      // GeoJSON, image and video sources are not tiles; only these three
      // put anything in the basemap cache the map draws from.
      if (['vector', 'raster', 'raster-dem'].indexOf(source.type) < 0) return;
      var templates = Array.isArray(source.tiles) ? source.tiles : null;
      if (!templates && typeof source.url === 'string') {
        var tileJson = tileJsons[source.url];
        if (tileJson && Array.isArray(tileJson.tiles)) templates = tileJson.tiles;
      }
      var resolved = 0;
      (templates || []).forEach(/** @param {*} template */ function (template) {
        if (typeof template !== 'string') return;
        var cut = template.indexOf('{');
        var prefix = cut >= 0 ? template.slice(0, cut) : template;
        // A template whose host is itself a placeholder (`{s}`) fixes
        // nothing worth matching on — every URL on the web would pass.
        if (!/^https?:\/\/[^/{]+\//.test(prefix)) return;
        add(prefix);
        resolved += 1;
      });
      if (resolved === 0 && typeof source.url === 'string') {
        add(sitePrefix(source.url, styleUrl));
      }
    });
    return prefixes;
  }

  /**
   * What the passive browsing cache holds for one basemap (SNOW-1058).
   *
   * ``'tiles'`` is the style AND at least one tile of it: the map draws
   * whatever ground the user has looked at. ``'style-only'`` is the style
   * with none of its tiles — MapLibre loads, and draws a background and
   * nothing else, which is what SNOW-722 found behind the picker's green
   * dot. ``'none'`` is no style, and nothing draws.
   *
   * A tile from ANOTHER basemap's host does not count: the cache is shared
   * between every style the user has previewed, and a cached OpenFreeMap
   * tile is not a Swisstopo map.
   *
   * @param {*} style The parsed style document, or null where the cache
   *   does not hold one.
   * @param {Record<string, *>} tileJsonByUrl See ``tileTemplatesForStyle``.
   * @param {string[]} passiveUrls Every URL in the passive cache.
   * @param {string} [styleUrl]
   * @returns {'tiles'|'style-only'|'none'}
   */
  function browsedState(style, tileJsonByUrl, passiveUrls, styleUrl) {
    if (!style || typeof style !== 'object') return 'none';
    var prefixes = tileTemplatesForStyle(style, tileJsonByUrl, styleUrl);
    var urls = Array.isArray(passiveUrls) ? passiveUrls : [];
    var drawn = urls.some(function (url) {
      if (!isTileShaped(url)) return false;
      return prefixes.some(function (prefix) {
        return underPrefix(url, prefix);
      });
    });
    return drawn ? 'tiles' : 'style-only';
  }

  /**
   * The basemap the reader is looking at, resolved the way the map resolves
   * it (SNOW-913).
   *
   * ``map.js``:
   *
   *     const preferred = (stored && BASEMAP_OPTIONS[stored])
   *       ? stored
   *       : DEFAULT_BASEMAP_KEY;
   *
   * A stored key the catalogue no longer offers is NOT what the map will
   * show — a style removed from the picker leaves the preference behind in
   * ``localStorage``, and the map quietly falls back to the deployed
   * default. Naming the stale key would be this report doing exactly what
   * this ticket exists to stop: labelling a basemap "on screen" that is
   * not.
   *
   * With no cached page there is no catalogue to check against, and the
   * stored key is the best available answer — the page being absent is
   * already the blocking row above.
   *
   * @param {{keys: string[], fallback: string|null}|null} catalogue
   * @param {string|null} stored The visitor's ``localStorage`` choice.
   * @param {string|null} serverDefault The host page's own
   *   ``data-default-basemap-key``, where a server rendered one.
   * @returns {string|null}
   */
  function resolveBasemap(catalogue, stored, serverDefault) {
    var keys = catalogue && Array.isArray(catalogue.keys) ? catalogue.keys : [];
    if (keys.length > 0) {
      if (stored && keys.indexOf(stored) >= 0) return stored;
      return (catalogue && catalogue.fallback) || serverDefault || null;
    }
    return stored || serverDefault || null;
  }

  /**
   * The day a cached map page will open on (SNOW-914).
   *
   * ``#season-scrubber``'s ``data-today``, read out of the HTML the device
   * actually holds. That is deliberately NOT the device's clock: the map
   * reads the same attribute (``readTodayDateParam`` in map_shared.js), so
   * a page cached on Tuesday boots on Tuesday's date however long it sits
   * there, and the feed it asks for is Tuesday's.
   *
   * This is what makes "Danger ratings" answerable at all. The row used to
   * prefix-match ``/api/ratings/`` and say Yes for ANY day's cached feed,
   * while the boot fetch asks for one specific day and
   * ``_staleWhileRevalidate`` matches exact URLs — so a device holding last
   * week's ratings opened to a blank choropleth under a green row.
   *
   * @param {string} html
   * @returns {string|null} ``YYYY-MM-DD``, or null where the page carries
   *   no readable attribute — answered unknown rather than guessed at.
   */
  function pageDay(html) {
    if (typeof html !== 'string' || !html) return null;
    var match = /id=["']season-scrubber["'][^>]*?data-today=["'](\d{4}-\d{2}-\d{2})["']/i.exec(
      html,
    );
    if (match) return match[1];
    // Attribute order is not guaranteed — djangofmt may put `data-today`
    // ahead of `id`, and a future template edit certainly may.
    match = /data-today=["'](\d{4}-\d{2}-\d{2})["'][^>]*?id=["']season-scrubber["']/i.exec(
      html,
    );
    return match ? match[1] : null;
  }

  /**
   * The query part of a URL, ``''`` when it has none.
   *
   * @param {string} url
   * @returns {string}
   */
  function searchOf(url) {
    try {
      return new URL(url, 'https://snowdesk.info').search;
    } catch (_err) {
      return '';
    }
  }

  /**
   * The path part of a URL, query dropped.
   *
   * @param {string} url
   * @returns {string}
   */
  function pathOf(url) {
    try {
      return new URL(url, 'https://snowdesk.info').pathname;
    } catch (_err) {
      return String(url || '');
    }
  }

  /**
   * Look up one string, falling back to its key so a missing entry is
   * visible rather than ``undefined``.
   *
   * @param {Record<string, string>} strings
   * @param {string} key
   * @returns {string}
   */
  function s(strings, key) {
    var value = strings && strings[key];
    return typeof value === 'string' && value ? value : key;
  }

  /**
   * Substitute ``%(name)s`` placeholders, by name.
   *
   * By name and never positionally, for the reason ``i18n_strings.js``
   * gives at length: a locale is free to reorder Django's placeholders.
   *
   * @param {string} template
   * @param {Record<string, string|number>} values
   * @returns {string}
   */
  function fill(template, values) {
    return String(template).replace(/%\(([a-z_]+)\)s/g, function (whole, name) {
      return Object.prototype.hasOwnProperty.call(values, name)
        ? String(values[name])
        : whole;
    });
  }

  /**
   * Join a list into readable prose — "a", "a and b", "a, b and c".
   *
   * Both joins are TEMPLATES rather than a separator string, and that is
   * not over-engineering: ``pwaStrings.read`` collapses and trims the
   * whitespace of every value it reads back, so a separator of ``", "``
   * arrives as ``","`` and the list runs together with no spaces. A space
   * in the middle of a template survives, because it is not at either
   * end. (A locale is also free to reorder or drop the comma, which a
   * bare separator could not express either.)
   *
   * @param {string[]} items
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function joinList(items, t) {
    var list = (items || []).filter(Boolean);
    if (list.length === 0) return '';
    if (list.length === 1) return list[0];
    var last = list[list.length - 1];
    var rest = list.slice(0, -1);
    var joined = rest.reduce(function (acc, item) {
      return acc ? fill(s(t, 'list-join'), { first: acc, rest: item }) : item;
    }, '');
    return fill(s(t, 'list-pair'), { first: joined, last: last });
  }

  /**
   * "it" / "both" / "all of them" — the object of a remedy sentence that
   * fixes more than one thing at once.
   *
   * The many case carries no digit on purpose: "fixes all 3 of them" puts
   * a numeral in the middle of a sentence of prose, and the number is not
   * the point — the reader can see how many rows said No.
   *
   * @param {number} count
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function quantify(count, t) {
    if (count <= 1) return s(t, 'count-one');
    if (count === 2) return s(t, 'count-two');
    return fill(s(t, 'count-many'), { n: count });
  }

  /**
   * Whether a cached page's stamp lets it be served to the principal
   * signed in now.
   *
   * Mirrors ``sw.js``'s ``_principalMatches``, including its fail-closed
   * treatment of an absent or ``'unknown'`` stamp: an entry the worker
   * will never serve must never be reported as saved.
   *
   * @param {string|null|undefined} stamped
   * @param {string|null|undefined} current
   * @returns {boolean}
   */
  function principalMatches(stamped, current) {
    if (!stamped || stamped === 'unknown') return false;
    return stamped === (current || 'anonymous');
  }

  /**
   * A principal short enough to paste: an account uuid's first segment,
   * or the sentinel itself.
   *
   * @param {string|null|undefined} principal
   * @returns {string}
   */
  function shortPrincipal(principal) {
    if (!principal) return 'none';
    if (principal === 'anonymous' || principal === 'unknown') return principal;
    return String(principal).slice(0, 8);
  }

  /**
   * A stamp in words. The account uuid is never shown whole — it names an
   * account to anyone reading over a shoulder and means nothing to the
   * person holding the phone; the first segment tells two apart.
   *
   * @param {string|null|undefined} principal
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function describePrincipal(principal, t) {
    if (!principal || principal === 'unknown') return s(t, 'principal-unknown');
    if (principal === 'anonymous') return s(t, 'principal-anonymous');
    return fill(s(t, 'principal-account'), { id: String(principal).slice(0, 8) });
  }

  /**
   * The cached pages, split into those this account can be served and the
   * map page's own entry whatever its stamp.
   *
   * @param {AuditReadings} r
   * @returns {{usable: ShellEntry[], mapEntry: ShellEntry|null}}
   */
  function pages(r) {
    var entries = (Array.isArray(r.shellEntries) ? r.shellEntries : []).filter(
      function (entry) {
        return entry && entry.isPage;
      },
    );
    // Matched on pathname alone: the map writes ``?d=YYYY-MM-DD`` with
    // ``history.replaceState`` while the user scrubs, those URLs are never
    // fetched and never cached, and ``_networkFirstFallback`` does the same
    // ``ignoreSearch`` lookup before giving up.
    //
    // Several entries can share the path (``/map/`` and a ``/map/?…`` link
    // that was navigated to), each with its own stamp. The worker serves
    // any of them that was rendered for this account (``_searchlessMatch``
    // in sw.js), so the one judged is the one that would be served — the
    // searchless page first, as there — and only when none would is it the
    // searchless page, or else the first.
    // Taking the first in cache order judged the oldest, and a page cached
    // signed out stood in front of a fresh ``/map/`` for good.
    var wanted = r.mapPath || '/map/';
    var usable = entries.filter(function (entry) {
      return principalMatches(entry.principal, r.currentPrincipal);
    });
    var atPath = entries.filter(function (entry) {
      return pathOf(entry.url) === wanted;
    });
    var served = atPath.filter(function (entry) {
      return usable.indexOf(entry) >= 0;
    });
    var bare = atPath.filter(function (entry) {
      return !searchOf(entry.url);
    });
    // The order `_searchlessMatch` asks in: the bare page when it was
    // rendered for this account, then any copy that was. Taking the first
    // servable copy in cache order judged an old `/map/?…` copy ahead of
    // the `/map/` the app opens (30 Nov 2026).
    var bareServed = served.filter(function (entry) {
      return !searchOf(entry.url);
    });
    var mapEntry = /** @type {ShellEntry|null} */ (
      bareServed[0] || served[0] || bare[0] || atPath[0] || null
    );
    return { usable: usable, mapEntry: mapEntry };
  }

  /**
   * The copy of the map page the report judges, out of a list of shell
   * entries (30 Nov 2026).
   *
   * ``pages``'s own choice, exported so the collector reads the scripts,
   * day and picker off the same copy the "The app opens" row names. It
   * used to read the first copy in cache order, which is the oldest.
   *
   * @param {ShellEntry[]} entries
   * @param {string} mapPath
   * @param {string|null} currentPrincipal
   * @returns {ShellEntry|null}
   */
  function mapPageEntry(entries, mapPath, currentPrincipal) {
    return pages(
      /** @type {AuditReadings} */ ({
        shellEntries: entries,
        mapPath: mapPath,
        currentPrincipal: currentPrincipal,
      }),
    ).mapEntry;
  }

  /**
   * Every URL the shell cache holds, as a Set.
   *
   * @param {AuditReadings} r
   * @returns {Set<string>}
   */
  /**
   * The dependencies of one kind, by file extension (SNOW-914).
   *
   * ``pageDependencies`` returns one flat list so it can be held to the
   * same answers as ``sw.js``'s ``_shellSubresources`` — the warm fetches
   * both kinds and has no reason to tell them apart. The report does: the
   * scripts decide whether the app opens and the stylesheets decide whether
   * it looks right, which are two rows with two different consequences.
   *
   * @param {string[]} deps
   * @param {'js'|'css'} kind
   * @returns {string[]}
   */
  function dependenciesOfKind(deps, kind) {
    var suffix = '.' + kind;
    return (Array.isArray(deps) ? deps : []).filter(function (url) {
      return pathOf(url).slice(-suffix.length).toLowerCase() === suffix;
    });
  }

  // SNOW-915: the region-id shape Django routes bulletins on —
  // ``RegionIdConverter.regex`` in apps/regions/converters.py, which is
  // deliberately tight enough to reject ``wp-login`` and every other
  // alphabetic probe. Restated rather than shared: there is no way to hand
  // a Python converter's regex to a module that also runs on a static page
  // with no server behind it.
  var REGION_ID = /^[a-z]{2}-(?=[a-z0-9-]*\d)[a-z0-9]+(-[a-z0-9]+)*$/i;

  /**
   * Whether a cached page's path is a bulletin (SNOW-915).
   *
   * Three forms, all served by ``bulletin_detail``: ``/<region_id>/``,
   * ``/<region_id>/<slug>/`` and ``/<region_id>/<slug>/<date>/``. Only the
   * first segment decides it — the region id is the discriminator, and the
   * legal pages registered ahead of those patterns (``/help/``,
   * ``/privacy/``, ``/compare/``) cannot match it.
   *
   * @param {string} path
   * @returns {boolean}
   */
  function isBulletinPath(path) {
    var segments = String(path || '')
      .split('/')
      .filter(Boolean);
    if (segments.length === 0 || segments.length > 3) return false;
    return REGION_ID.test(segments[0]);
  }

  // SNOW-1312: the map's region sheet, as the worker keys it.
  var REGION_SHEET_PATH = /^\/partials\/region-sheet\/[^/]+\/$/;

  /**
   * How many region sheets the shell cache holds (SNOW-1312) — one per
   * region and day, as the worker keys them.
   *
   * @param {AuditReadings} r
   * @returns {number}
   */
  function regionSheets(r) {
    return (Array.isArray(r.shellEntries) ? r.shellEntries : []).filter(function (entry) {
      return !!entry && !!entry.url && REGION_SHEET_PATH.test(pathOf(entry.url));
    }).length;
  }

  // SNOW-914: the overlays ``map_overlay_offline_cache.js`` stamps with a
  // principal and refuses to read back for anyone else. Restated here for
  // the reason everything in this module is restated — the report must not
  // take the app's word for what the app will manage to read.
  var PRINCIPAL_SCOPED_OVERLAYS = ['favourites', 'routes'];

  /**
   * What one cached overlay will actually give the user (SNOW-914).
   *
   * Three answers, where the row used to have one. ``getOverlay`` returns
   * null for a row whose ``principal`` does not match the account signed in
   * now, so an account-scoped row from another session is on the device and
   * invisible — the row said Yes and the map drew nothing. A row holding an
   * empty FeatureCollection is readable and equally empty; that is not a
   * fault and not a capability, so it is neither Yes nor No.
   *
   * @param {AuditReadings} r
   * @param {string} key
   * @returns {{status: 'yes'|'no'|'empty', reason?: string,
   *   principal?: string|null}}
   */
  function overlayState(r, key) {
    var row = (r.overlays || {})[key];
    if (!row) return { status: 'no', reason: 'absent' };
    if (PRINCIPAL_SCOPED_OVERLAYS.indexOf(key) >= 0) {
      var stamped = row.principal === undefined ? null : row.principal;
      if (stamped !== (r.currentPrincipal || null)) {
        return { status: 'no', reason: 'principal', principal: stamped };
      }
    }
    if (row.features === null || row.features === undefined) {
      return { status: 'no', reason: 'unreadable' };
    }
    return row.features > 0 ? { status: 'yes' } : { status: 'empty' };
  }

  /**
   * Whether one cached panel's rows will read back for THIS account
   * (SNOW-950).
   *
   * The test ``overlayState`` applies to an account-scoped overlay, and
   * for the same reason — every row in this store is one user's own list,
   * so there is no public resource to exempt and the key alone would call
   * another session's row a Yes.
   *
   * One difference from ``overlayState``, and it is the panels' rule
   * rather than a choice made here: ``observations_offline.js`` and
   * ``routes_offline.js`` compare the stored principal UNTOUCHED, so a row
   * carrying no stamp at all — written before SNOW-661 — matches nobody,
   * including an anonymous reader whose own principal is null. Normalising
   * an absent stamp to null here would have this report promise rows the
   * panel will refuse to paint.
   *
   * The answer has the overlay's three states, for the overlay's reason: a
   * row this account can read may still hold nothing. The idle warm stores
   * a successful list response for a user with no routes, and that body is
   * the panel's empty clause — readable, and not something to read.
   * Reporting it as Yes would count a device towards "available offline"
   * for content it does not have.
   *
   * @param {AuditReadings} r
   * @param {string} key The panel's key — 'observations' | 'routes'.
   * @returns {{status: 'yes'|'empty'|'no'}}
   */
  function panelRowState(r, key) {
    var row = (r.panelRows || {})[key];
    if (!row) return { status: 'no' };
    if (row.principal !== (r.currentPrincipal || null)) return { status: 'no' };
    if (typeof row.rows !== 'number') return { status: 'no' };
    return row.rows > 0 ? { status: 'yes' } : { status: 'empty' };
  }

  /**
   * One overlay row's answer, with the note that explains a No.
   *
   * @param {{status: string, reason?: string, principal?: string|null}} state
   * @param {Record<string, string>} t
   * @param {string} noteKey Which ``note-no-*`` / ``note-empty-*`` pair
   *   this row uses.
   * @returns {{status: AuditStatus, reason?: string, note?: string}}
   */
  function overlayAnswer(state, t, noteKey) {
    if (state.status === 'yes') return { status: 'yes' };
    if (state.status === 'empty') {
      // Nothing stored because there is nothing to store. Unknown rather
      // than Yes (nothing will appear) or No (nothing is broken), and it
      // counts towards neither side of the tally.
      return { status: 'unknown', reason: 'empty', note: s(t, 'note-empty-' + noteKey) };
    }
    if (state.reason === 'principal') {
      return {
        status: 'no',
        reason: 'principal',
        note: fill(s(t, 'note-other-account'), {
          stamped: describePrincipal(state.principal, t),
        }),
      };
    }
    return { status: 'no', reason: state.reason, note: s(t, 'note-no-' + noteKey) };
  }

  /**
   * Every URL the shell cache holds, as a Set.
   *
   * @param {AuditReadings} r
   * @returns {Set<string>}
   */
  function urlsIn(r) {
    var urls = new Set();
    (Array.isArray(r.shellEntries) ? r.shellEntries : []).forEach(function (entry) {
      if (entry && entry.url) urls.add(entry.url);
    });
    return urls;
  }

  // SNOW-914: the two feeds the map's COLD OPEN asks for, exactly as
  // map.js builds them:
  //
  //     fetch(REGIONS_URL + '?country=ch')
  //     fetch(RATINGS_URL + '?d=' + readDisplayDate() + '&country=ch')
  //
  // ``_staleWhileRevalidate`` matches exact URLs — no ``ignoreSearch`` —
  // so any other day's ratings, or any other country's outlines, are a
  // miss and the map paints nothing. The country is hard-coded there and
  // so it is here; a grep for this constant finds both sides the day that
  // changes.
  var BOOT_COUNTRY = 'ch';

  /**
   * Whether the shell cache holds a feed the boot will actually ask for.
   *
   * @param {AuditReadings} r
   * @param {string} path The feed's pathname.
   * @param {Record<string, string>} params Query parameters that must
   *   match. Order-independent, because a URL's parameters are.
   * @returns {boolean}
   */
  function hasBootFeed(r, path, params) {
    return (Array.isArray(r.shellEntries) ? r.shellEntries : []).some(function (entry) {
      if (!entry || !entry.url || pathOf(entry.url) !== path) return false;
      var query = /** @type {URLSearchParams|null} */ (null);
      try {
        query = new URL(entry.url, 'https://snowdesk.info').searchParams;
      } catch (_err) {
        return false;
      }
      if (!query) return false;
      var found = query;
      return Object.keys(params).every(function (key) {
        return found.get(key) === params[key];
      });
    });
  }

  /**
   * The state of one downloaded area, from its record and its bucket.
   *
   * Three questions, in the order a failure is worth knowing about: is the
   * bucket there at all, does it hold anything, and does it hold the four
   * documents MapLibre needs before a single tile is reachable. The third
   * is SNOW-843's whole bug class — a perfect tile set with no TileJSON
   * renders a blank map, and every surface called it "done".
   *
   * A SHARED BASE LAYER is verified on exactly the same terms since
   * SNOW-929, which pins its style, TileJSON, sprite pair and glyph
   * ranges into its own bucket beside its band. Before that it held tiles
   * alone, on the reasoning that the area downloads reading it carried
   * the documents between them — which had the sharing backwards: a user
   * who never downloaded an area had those documents only in the
   * evictable passive cache, or (on a first visit) not at all, so the
   * bucket was a band nothing could read and this function called it
   * ready.
   *
   * What SNOW-929 does NOT change is the legacy branch below — see its
   * own comment.
   *
   * SNOW-1138 adds two readings the Manage downloads sheet already made.
   * An ORPHAN — a bucket with no record — is `orphaned` whatever it holds:
   * nothing says what it should hold, and the sheet's only action for it
   * is Remove. And an area downloaded with terrain data is `incomplete`
   * while any of its terrain-class tiles (`terrainTiles`) is missing, as
   * `markIncompleteRows` judges it — including where the record names no
   * dependencies, because the class tiles are derived from the ground,
   * not read off `deps`. SNOW-1453 judges its elevation tiles
   * (`elevationTiles`) the same way.
   *
   * @param {AreaReading} area
   * @returns {{status: 'ready'|'incomplete'|'missing'|'unverifiable'|'unreadable'|'orphaned',
   *   missingDeps: string[], tiles: number}}
   */
  function areaState(area) {
    var entries = Array.isArray(area.entries) ? area.entries : [];
    var deps = areaDeps(area);
    var missingDeps = missingFrom(deps, entries);
    var terrainTiles = Array.isArray(area.terrainTiles) ? area.terrainTiles : [];
    var missingTerrain = missingFrom(terrainTiles, entries);
    var elevationTiles = Array.isArray(area.elevationTiles) ? area.elevationTiles : [];
    var missingElevation = missingFrom(elevationTiles, entries);
    var declared = new Set(deps);
    var supporting = 0;
    for (var i = 0; i < entries.length; i += 1) {
      if (declared.has(entries[i])) supporting += 1;
    }
    var status = 'ready';
    if (area.orphaned) {
      status = 'orphaned';
    } else if (area.bucketReadable === false) {
      // The bucket read did not come back. "Nothing is stored, download it
      // again" is a serious thing to say about a 200 MB area the user
      // chose on purpose, and a read that overran its budget is not
      // evidence for it — the tiles may be sitting there untouched.
      status = 'unreadable';
    } else if (area.bucketPresent === false || entries.length === 0) {
      status = 'missing';
    } else if (missingDeps.length > 0 || missingTerrain.length > 0 || missingElevation.length > 0) {
      status = 'incomplete';
    } else if (deps.length === 0 && area.kind !== 'base') {
      // Downloaded before SNOW-844, so nothing on the record says what
      // that run fetched. The tiles are demonstrably there; whether the
      // style, TileJSON and sprite are cannot be answered from here.
      //
      // The `!== 'base'` carve-out STAYS after SNOW-929, and its reason
      // has changed rather than gone. A base layer does declare
      // dependencies now, so a current record takes the `missingDeps`
      // branch above like any other area. An EMPTY one is a record
      // written before SNOW-929, and the layer it describes is re-warmed
      // on the very next switch to that basemap — unprompted, with no
      // user action, which is not true of an area. Reading it as
      // `unverifiable` would put a warning on the report that clears
      // itself, for a bucket nobody chose and nobody can repair.
      status = 'unverifiable';
    }
    return {
      status:
        /** @type {'ready'|'incomplete'|'missing'|'unverifiable'|'unreadable'|'orphaned'} */ (
          status
        ),
      missingDeps: missingDeps,
      tiles: entries.length - supporting,
    };
  }

  /**
   * Every render dependency an area recorded, over every map it holds
   * (SNOW-1478): its `basemaps` entries' lists where the download wrote
   * them, otherwise its one `deps`.
   *
   * @param {AreaReading} area
   * @returns {string[]}
   */
  function areaDeps(area) {
    var maps = /** @type {any} */ (area).basemaps;
    if (Array.isArray(maps) && maps.length > 0) {
      var out = /** @type {string[]} */ ([]);
      maps.forEach(function (/** @type {any} */ entry) {
        if (entry && Array.isArray(entry.deps)) {
          entry.deps.forEach(function (/** @type {string} */ url) {
            if (out.indexOf(url) < 0) out.push(url);
          });
        }
      });
      return out;
    }
    return Array.isArray(area.deps) ? area.deps : [];
  }

  /**
   * The state of one area's CONTENT — the perishable half (SNOW-926).
   *
   * The tiles are a fixed grid over fixed ground and never go stale. The
   * bulletins, weather and ratings inside the same boundary are new every
   * day, which introduces a state this panel has never had to express: an
   * area can go from complete to incomplete overnight with **nothing
   * deleted and nothing broken**. That must not read as a fault, and it is
   * why this is a separate reading rather than a fifth ``areaState``
   * status — a row whose answer flips at midnight over a download the user
   * made once, and that still draws perfectly, is not a No.
   *
   * Calendar days, not elapsed hours, and in the reader's own zone. What
   * the question actually asks is "does this device hold TODAY's
   * bulletin", and a bulletin belongs to a date rather than to a
   * twenty-four-hour window — content fetched at 23:00 last night is a day
   * behind by 07:00, and content fetched at 06:00 this morning is not.
   *
   * ``'none'`` for anything with no content half to speak of: the shared
   * base layer, which is the world's zoomed-out ground rather than a
   * place, and any area whose tiles do not verify, which is already saying
   * something stronger.
   *
   * @param {AreaReading} area
   * @param {string} [now] The report's own clock, as an ISO string.
   * @returns {'fresh'|'stale'|'never'|'none'}
   */
  function areaContentState(area, now) {
    if (!area || area.kind === 'base') return 'none';
    if (areaState(area).status !== 'ready') return 'none';
    if (!area.contentAt) return 'never';
    var fetched = new Date(area.contentAt);
    var today = now ? new Date(now) : new Date();
    if (Number.isNaN(fetched.getTime()) || Number.isNaN(today.getTime())) {
      // An unparseable stamp is not evidence of anything. Reading it as
      // stale would put a caveat on a row over a corrupt field.
      return 'none';
    }
    return fetched.toDateString() === today.toDateString() ? 'fresh' : 'stale';
  }

  /**
   * Whether one area has content this device could go and fetch
   * (SNOW-925; widened by SNOW-951).
   *
   * SNOW-925 excluded a `fresh` area, arguing that re-fetching content
   * already here spends a connection on nothing and that "download
   * everything for offline" must not mean "download it all again".
   * SNOW-951 REVERSES that, and the reason is who is asking. The
   * exclusion was written for a report — a passive reading of what this
   * device holds, where offering an action with nothing to do is noise.
   * The control is now also reached by a user who has explicitly pressed
   * "sync now" for this area before losing signal, and to them "fresh"
   * is an inference from a stamp while the thing they are about to rely
   * on is the data. A press that silently does nothing because the app
   * believes it already has today's bulletins is exactly the failure
   * they took the action to rule out. See
   * docs/decisions/a-pre-departure-sync-is-unconditional.md.
   *
   * The TILES exclusion stays, and it is the boundary of what this page
   * can honestly offer: the tile half needs the loaded basemap style,
   * which exists only on the map, so a row in that state keeps the remedy
   * the report already points it at (`note-area-incomplete`, the Manage
   * downloads sheet's Sync now).
   *
   * @param {AreaReading} area
   * @param {string} [now]
   * @returns {boolean} True for every area whose tiles verify — `'none'`
   *   is the only excluded state, and it covers both the shared base
   *   layer (not a place, so no content) and an area that does not draw.
   */
  function completableArea(area, now) {
    return areaContentState(area, now) !== 'none';
  }

  /**
   * The areas the user chose, excluding the shared base layer.
   *
   * The base layer is stored, takes space and is real, but it is not a
   * place: it is the zoomed-out tiles every download reads, fetched by the
   * app for itself. "The map draws" is a question about the ground the
   * user asked for.
   *
   * @param {AuditReadings} r
   * @returns {AreaReading[]}
   */
  function chosenAreas(r) {
    return (Array.isArray(r.areas) ? r.areas : []).filter(function (area) {
      return area && area.kind !== 'base';
    });
  }

  /**
   * Answer one row.
   *
   * Every branch returns the same small shape: a status, and whatever the
   * summary needs in order to say something about a No. Nothing here is a
   * sentence — sentences are composed once, in ``composeSummary``.
   *
   * @param {string} id
   * @param {AuditReadings} r
   * @param {Record<string, string>} t
   * @returns {{status: AuditStatus, reason?: string, group?: string,
   *   effect?: string, note?: string, missing?: string[], stamped?: string,
   *   current?: string}}
   */
  function answer(id, r, t) {
    var sw = r.serviceWorker || {};

    // A run that could not be taken answers nothing. Every row here reads
    // a field off `r`, and an absent field is indistinguishable from a
    // field read as empty — so a crashed collection would otherwise have
    // produced a confident "offline mode has not been set up on this
    // device" about a device whose worker is running perfectly. The panel
    // may say it does not know; it may not make something up.
    if (r.failure) return { status: 'unknown' };

    // The same rule one level down, for the four rows read out of Cache
    // Storage. `shellEntries` comes back `[]` both for a device holding
    // nothing and for one whose caches did not answer, and telling
    // somebody "The app will not open" over an app that opens is the one
    // failure this panel cannot survive.
    var CACHE_ROWS = [
      'app-opens',
      'app-looks-right',
      'danger-ratings',
      'region-shapes',
      'bulletins',
      'region-sheets',
    ];
    if (r.cachesReadable === false && CACHE_ROWS.indexOf(id) >= 0) {
      return { status: 'unknown' };
    }

    // The narrower case: the LISTING came back, but opening a page in it
    // did not. The rows answered from URLs alone (the boot feeds) are
    // still answerable; the ones needing a page's principal stamp or its
    // body are not. Kept apart from the flag above so one unread body
    // does not blank five rows.
    var PAGE_ROWS = ['app-opens', 'app-looks-right', 'bulletins'];
    if (r.shellPartial === true && PAGE_ROWS.indexOf(id) >= 0) {
      return { status: 'unknown' };
    }

    if (id === 'offline-support') {
      if (!sw.supported) return { status: 'unknown', note: s(t, 'note-sw-unsupported') };
      if (sw.controlled) return { status: 'yes' };
      return {
        status: 'no',
        reason: sw.registered ? 'starting' : 'absent',
        note: s(t, sw.registered ? 'note-sw-starting' : 'note-sw-absent'),
      };
    }

    // SNOW-922: the mode the worker is actually in, read from the same
    // ``meta:app`` row it hydrates itself from on every boot. The reading was
    // collected from the day the report shipped and consumed by nothing, so
    // the one state that makes every other row's remedy unreachable — "the
    // app is set never to call the server" — was invisible here.
    if (id === 'network-use') {
      // Unreadable, not absent. A missing row genuinely means 'auto' (nobody
      // has ever changed the mode on this device), but a DB that would not
      // open cannot tell the two apart, and this report's standing rule is
      // that a reading it could not take is `unknown` rather than a Yes.
      if (r.dbAvailable === false) return { status: 'unknown' };
      var mode = typeof r.networkMode === 'string' ? r.networkMode : 'auto';
      // SNOW-1483: both are `info`. Being offline on purpose, or with no
      // signal, is the state this page exists to check readiness FOR, so
      // it is never a fault against it. The forced-lockout verdict reads
      // the reason, not the status, so that trap is still named.
      if (mode === 'offline-forced') {
        return { status: 'info', reason: 'forced', note: s(t, 'note-network-forced') };
      }
      if (mode === 'offline') {
        // The worker's own latch, from three read-path timeouts. Told apart
        // from the forced mode because the remedies differ completely: this
        // one lifts itself when a probe finds a route, so there is nothing
        // for the reader to press.
        return { status: 'info', reason: 'latched', note: s(t, 'note-network-latched') };
      }
      return { status: 'yes' };
    }

    if (id === 'app-opens') {
      // The HTML and the scripts together, because separating them was a
      // row nobody could read: "the app is complete" meant "the shell's
      // JavaScript is cached", and a page whose HTML is saved and whose
      // scripts are not does not open — it paints a blank frame, which to
      // the person holding the phone is indistinguishable from the page
      // never having been saved.
      var page = pages(r);
      if (!page.mapEntry) return { status: 'no', reason: 'absent' };
      if (!principalMatches(page.mapEntry.principal, r.currentPrincipal)) {
        return {
          status: 'no',
          reason: 'principal',
          // Both sides, shortened, for the copied report and the debug log:
          // the note alone could not say which of the two was wrong.
          stamped: shortPrincipal(page.mapEntry.principal),
          current: shortPrincipal(r.currentPrincipal || 'anonymous'),
          note: fill(s(t, 'note-other-account'), {
            stamped: describePrincipal(page.mapEntry.principal, t),
          }),
        };
      }
      // The page's OWN modules, not "some JavaScript is cached". See
      // pageDependencies. A null reading is an entry whose body could not
      // be read at all, which answers No rather than Yes: warming
      // overwrites it, so the remedy this report offers still applies.
      if (r.mapDependencies === null || r.mapDependencies === undefined) {
        return { status: 'no', reason: 'unreadable' };
      }
      // Scripts only. The stylesheets are the next row's question, and an
      // app that opens unstyled is ugly and usable where one that does not
      // open is neither — folding them together would block the verdict
      // over a missing stylesheet.
      var scripts = dependenciesOfKind(r.mapDependencies, 'js');
      var missingScripts = missingFrom(scripts, urlsIn(r));
      if (missingScripts.length > 0) {
        // Which ones, for the copied report and the debug log: "No" alone
        // could not say whether the page or a script was the gap.
        return { status: 'no', reason: 'scripts', missing: missingScripts };
      }
      if (scripts.length === 0) {
        // A page that names no JavaScript at all. Unknown, not Yes — the
        // same reading `missingFrom` gives an area that claimed no render
        // dependencies.
        return { status: 'unknown' };
      }
      return { status: 'yes' };
    }

    if (id === 'app-looks-right') {
      // Styling on its own, and NOT critical: an unstyled app is ugly and
      // usable, where an app that will not open is neither. This is the
      // row that tells someone why the thing they opened looks wrong.
      //
      // SNOW-914: the map page's OWN stylesheets, for the same reason the
      // row above asks for its own scripts. `fileCounts(r).style > 0` was
      // "is any CSS cached", which the hosting page's own stylesheet makes
      // true on the very device reading this panel — so the row said the
      // app would look right while the map's stylesheet was absent.
      if (r.mapDependencies === null || r.mapDependencies === undefined) {
        return { status: 'unknown' };
      }
      var styles = dependenciesOfKind(r.mapDependencies, 'css');
      if (styles.length === 0) return { status: 'unknown' };
      return missingFrom(styles, urlsIn(r)).length === 0
        ? { status: 'yes' }
        : { status: 'no', group: 'open-map', effect: s(t, 'effect-styles') };
    }

    if (id === 'danger-ratings') {
      // The feed for the day the cached page will OPEN ON — its own
      // ``data-today``, which is the date its boot fetch will put in the
      // URL. Not this device's clock and not "any ratings at all": the row
      // prefix-matched ``/api/ratings/`` and said Yes for a feed from any
      // day, on a device whose map would open to a blank choropleth. Open
      // the app at home on Tuesday, open it on the mountain on Wednesday —
      // that is the journey this app is for, and the row was wrong in it.
      if (!r.mapDay) return { status: 'unknown' };
      return hasBootFeed(r, '/api/ratings/', { d: r.mapDay, country: BOOT_COUNTRY })
        ? { status: 'yes' }
        : {
            status: 'no',
            group: 'open-map',
            effect: s(t, 'effect-ratings'),
          };
    }

    if (id === 'region-shapes') {
      // The boot asks for one country's outlines. A device holding only
      // another country's would have read Yes and drawn nothing.
      return hasBootFeed(r, '/api/regions.geojson', { country: BOOT_COUNTRY })
        ? { status: 'yes' }
        : {
            status: 'no',
            group: 'open-map',
            effect: s(t, 'effect-shapes'),
          };
    }

    if (id === 'bulletins') {
      // SNOW-915: a bulletin URL, not "a cached page that is not the map".
      // The old test counted every other public page — /help/, /privacy/,
      // /colophon/, /compare/, /trips/, a shared trip — so reading Help
      // once told the user their bulletins were saved. The row says
      // "Bulletins you have opened", and a reader takes it at its word.
      var readable = pages(r).usable.filter(function (entry) {
        return isBulletinPath(pathOf(entry.url));
      });
      return readable.length > 0
        ? { status: 'yes' }
        : { status: 'no', note: s(t, 'note-no-bulletins') };
    }

    if (id === 'region-sheets') {
      // SNOW-1312: what a downloaded region shows when it is tapped
      // offline — the map's own sheet, saved per region and forward day.
      // Read off the urls alone: a sheet is public, so there is no stamp
      // to check, and the worker serves whatever it holds for that day.
      // A Yes carries no note: a note on a Yes is a caveat, and the
      // summary would repeat it.
      if (regionSheets(r) > 0) return { status: 'yes' };
      // Nothing downloaded means nothing to have saved — neither a
      // capability nor a fault, so it counts towards neither side, as an
      // empty overlay does.
      var downloaded = (Array.isArray(r.areas) ? r.areas : []).some(function (area) {
        return area && area.kind !== 'base';
      });
      return downloaded
        ? { status: 'no', note: s(t, 'note-no-region-sheets') }
        : { status: 'unknown', reason: 'empty', note: s(t, 'note-empty-region-sheets') };
    }

    if (id === 'saved-places') {
      if (!r.dbAvailable) return { status: 'unknown' };
      var stored = Number((r.stores || {})['data:favourites']);
      var favourites = overlayState(r, 'favourites');
      if (favourites.status === 'yes') return { status: 'yes' };
      // The dedicated favourites store is a second, independent copy: the
      // pins sheet reads it whether or not the map overlay was ever
      // fetched, so rows there are shown even when the overlay is absent.
      if (Number.isFinite(stored) && stored > 0) return { status: 'yes' };
      // SNOW-1760: a guest's places are on the device to begin with.
      if (Number((r.stores || {})['data:device_saves']) > 0) return { status: 'yes' };
      return overlayAnswer(favourites, t, 'favourites');
    }

    if (id === 'routes') {
      if (!r.dbAvailable) return { status: 'unknown' };
      var routes = overlayState(r, 'routes');
      if (routes.status === 'yes') return { status: 'yes' };
      // SNOW-1761: a guest's routes are on the device to begin with.
      if (Number((r.stores || {})['data:device_routes']) > 0) return { status: 'yes' };
      // SNOW-950: the routes panel is its own cached surface, and having
      // read one is having something to read offline whatever the map
      // overlay holds. The two must agree — this row answered from the
      // overlay alone and said Yes while the panel beside it said "couldn't
      // be loaded". Readable by THIS account: a row cached under another
      // one would make them disagree the other way.
      var routesPanel = panelRowState(r, 'routes');
      if (routesPanel.status === 'yes') return { status: 'yes' };
      // A panel row this account can read that lists nothing is the
      // user's own list saying it is empty — the overlay's ``features: 0``
      // — and outranks an overlay that is merely absent.
      if (routesPanel.status === 'empty') return overlayAnswer(routesPanel, t, 'routes');
      return overlayAnswer(routes, t, 'routes');
    }

    if (id === 'reports') {
      if (!r.dbAvailable) return { status: 'unknown' };
      var reports = overlayState(r, 'community_reports');
      if (reports.status === 'yes') return { status: 'yes' };
      // The observations panel is its own cached surface, and having read
      // one is having something to read offline whatever the map overlay
      // holds — as long as this account is the one it was cached for
      // (SNOW-950).
      var reportsPanel = panelRowState(r, 'observations');
      if (reportsPanel.status === 'yes') return { status: 'yes' };
      if (reportsPanel.status === 'empty') return overlayAnswer(reportsPanel, t, 'reports');
      return overlayAnswer(reports, t, 'reports');
    }

    if (id === 'weather') {
      if (!r.dbAvailable) return { status: 'unknown' };
      return overlayAnswer(overlayState(r, 'weather'), t, 'weather');
    }

    return { status: 'unknown' };
  }

  /**
   * The basemaps this device holds anything for, in a stable order.
   *
   * Every download is made UNDER a basemap and records which one, and the
   * shared low-zoom layer is stored per basemap too (SNOW-856). Rolling
   * them up is the answer to the question the per-area rows cannot
   * reach — *which map style will I actually see* — and that question had
   * no surface at all before this: a device could hold a complete
   * Swisstopo download and be sitting on OpenFreeMap, and nothing said so.
   *
   * @param {AuditReadings} r
   * @returns {string[]} Basemap keys.
   */
  function basemapsFor(r) {
    var areas = Array.isArray(r.areas) ? r.areas : [];
    var keys = /** @type {string[]} */ ([]);
    areas.forEach(function (area) {
      var key = area.basemapKey;
      if (!key || keys.indexOf(key) >= 0) return;
      // Only a style this device actually holds something for. A record
      // whose bucket is empty — a warm that was started and never
      // finished, an area since evicted — used to earn a row of its own,
      // reading "No" about a basemap the reader is not looking at and has
      // nothing stored for. Two Nos under THE MAP is how this panel came
      // to suggest there was no basemap at all, on a device whose map was
      // drawing perfectly (reported on staging, 2026-09-12).
      //
      // `missing` is the only state dropped: `incomplete` and
      // `unverifiable` are devices that hold real bytes, and `unreadable`
      // is a reading that did not come back, which is never grounds for
      // making a row disappear.
      var holdsSomething = areas.some(function (candidate) {
        return (
          candidate.basemapKey === key && areaState(candidate).status !== 'missing'
        );
      });
      if (!holdsSomething) return;
      keys.push(key);
    });
    keys.sort();
    // SNOW-913: the style ON SCREEN comes first, and is present whether or
    // not this device has stored a byte for it. Rolling up only what is
    // stored answered a question nobody asked: a reader who has switched to
    // Swisstopo was told about OpenFreeMap — a row naming a basemap they are
    // not looking at, and no row at all for the one they are. A report that
    // disagrees with what the reader can see is worth less than no report.
    var current = r.selectedBasemap;
    if (!current) return keys;
    return [current].concat(
      keys.filter(function (key) {
        return key !== current;
      }),
    );
  }

  /**
   * Answer one basemap: **will I see a map at all on this style?**
   *
   * That is the whole question, and narrowing it to that is a correction.
   * The row used to answer two things at once — the style half AND the
   * shared z0–7 base layer — and returned No if either was missing. On a
   * device holding a complete Martigny-Verbier download and no base
   * layer, it therefore printed "Swisstopo (CH) basemap: No" over a map
   * that was drawing Martigny, Sion and Gstaad on screen at that moment.
   * A reader shown that concludes the app has no map. This is the second
   * time this panel has been reported for contradicting what its reader
   * can see, and a No it cannot support is the one failure it does not
   * survive.
   *
   * So the STYLE half alone decides the row: the style document, each
   * source's TileJSON and the sprite, without which MapLibre cannot learn
   * a single tile URL and the map is blank however many tiles are pinned
   * (SNOW-843). Those travel with an area download, so a ready area is
   * what makes this Yes.
   *
   * The base layer has not stopped mattering — it is what fills the map
   * outside the boxes the user drew — but it is a CAVEAT on a Yes, not a
   * No, and it rides in the summary. It cannot be a row of its own: every
   * label for it either reaches for zoom jargon, or claims something
   * ("the complete map") that no device ever has, since a basemap is
   * never downloaded in full. A row whose answer can only ever be No is
   * not a question worth asking.
   *
   * What a reader actually asks is two things, and both already have a
   * home: *can I see anything at all* is this row, and *can I see detail
   * where I am going* is the per-download rows under Map downloads.
   *
   * @param {string} key
   * @param {AuditReadings} r
   * @param {Record<string, string>} t
   * @returns {{status: AuditStatus, reason?: string, note?: string}}
   */
  function answerBasemap(key, r, t) {
    var areas = (Array.isArray(r.areas) ? r.areas : []).filter(function (area) {
      return area.basemapKey === key;
    });
    var styled = areas.some(function (area) {
      return area.kind !== 'base' && areaState(area).status === 'ready';
    });
    var reaches = areas.some(function (area) {
      return area.kind === 'base' && areaState(area).status === 'ready';
    });
    var name = basemapName(key, t);
    if (!styled) {
      // A reading that did not come back is not an absence. Without this
      // a bucket the budget gave up on would answer "the style is not
      // saved" — a confident No drawn from nothing.
      var unreadable = areas.some(function (area) {
        return areaState(area).status === 'unreadable';
      });
      if (unreadable) return { status: 'unknown' };
      // SNOW-1058: nothing downloaded is not nothing on screen. The map
      // draws from the passive browsing cache too, and a report that only
      // looked in the download buckets said "No" over a Swisstopo map that
      // was drawing offline at that moment (staging, 2026-10-01).
      //
      // The style alone is not a Yes: with none of its tiles MapLibre
      // draws a background and nothing else (SNOW-722). And what IS drawn
      // is not saved — SNOW-1060's count cap trims the oldest tiles as the
      // user browses new ground — so the Yes carries that caveat.
      var browsed = r.browsed && Object.prototype.hasOwnProperty.call(r.browsed, key)
        ? r.browsed[key]
        : undefined;
      if (browsed === null) return { status: 'unknown' };
      if (browsed === 'tiles') {
        return {
          status: 'yes',
          reason: 'browsed-only',
          note: fill(s(t, 'note-basemap-browsed-only'), { name: name }),
        };
      }
      if (browsed === 'style-only') {
        return {
          status: 'no',
          reason: 'style-only',
          note: fill(s(t, 'note-basemap-style-only'), { name: name }),
        };
      }
      return {
        status: 'no',
        reason: 'style',
        note: fill(s(t, 'note-basemap-unstyled'), { name: name }),
      };
    }
    if (!reaches) {
      // Yes WITH a caveat, not a No. The map draws — over the areas the
      // user downloaded. Everywhere else it is drawing from the passive
      // browsing cache (`snowdesk-basemap-v1`), which is real, is on
      // screen, and is not saved. The note says exactly that, and
      // deliberately does not claim the screen will be blank — it very
      // often is not, which is what made the old No read as a lie.
      //
      // SNOW-1058: it used to say those tiles go "when the device needs
      // the space". They do not — Snowdesk trims them itself, oldest
      // first, by count as the user browses (SNOW-1060), so the note now
      // says that instead.
      return {
        status: 'yes',
        reason: 'downloads-only',
        note: fill(s(t, 'note-basemap-downloads-only'), { name: name }),
      };
    }
    return { status: 'yes' };
  }

  /**
   * A basemap's name, as the picker says it.
   *
   * The strings table carries one ``basemap-<key>`` entry per style, so
   * the report and the picker cannot drift; an unknown key falls back to
   * itself rather than being dropped, because a style this device has
   * tiles for is worth a row whatever it is called.
   *
   * @param {string} key
   * @param {Record<string, string>} t
   * @returns {string}
   */
  function basemapName(key, t) {
    var label = t && t['basemap-' + key];
    return typeof label === 'string' && label ? label : key;
  }

  /**
   * Every row of the report, in paint order — the fixed capabilities plus
   * one per basemap. SNOW-1308 took the per-area rows to the `/offline/`
   * panels.
   *
   * @param {AuditReadings|null} readings Null for the waiting skeleton,
   *   which cannot know the downloads yet.
   * @param {Record<string, string>} t
   * @returns {Array<{id: string, section: string, critical: boolean,
   *   label: string, basemap?: string}>}
   */
  function rowsFor(readings, t) {
    var rows = /** @type {Array<{id: string, section: string,
      critical: boolean, label: string, basemap?: string}>} */ (
      ROWS.map(function (row) {
        return {
          id: row.id,
          section: row.section,
          critical: row.critical,
          label: s(t, 'row-' + row.id),
        };
      })
    );
    if (readings) {
      // In THE MAP, after ratings and outlines: a basemap is what the map
      // is drawn ON, so it belongs with the other things the map needs
      // rather than in the list of places the user downloaded.
      basemapsFor(readings).forEach(function (key) {
        // SNOW-913: the row for the style on screen says so. Two rows
        // reading "X basemap" and "Y basemap" give a reader no way to tell
        // which one is theirs, and the whole point of naming the current
        // one is that it cannot be mistaken for the other.
        var current = key === readings.selectedBasemap;
        rows.push({
          id: 'basemap:' + key,
          section: 'map',
          critical: false,
          label: fill(s(t, current ? 'row-basemap-current' : 'row-basemap'), {
            name: basemapName(key, t),
          }),
          basemap: key,
        });
      });
    }
    return rows;
  }

  /**
   * Build the sections and their rows, either answered or waiting.
   *
   * One function for both, because they must produce the same list in the
   * same order: the panel paints the waiting version first and fills each
   * answer into the row already on screen.
   *
   * @param {AuditReadings|null} readings Null for the waiting skeleton.
   * @param {Record<string, string>} t
   * @returns {AuditSection[]}
   */
  function buildSections(readings, t) {
    var rows = rowsFor(readings, t);
    return SECTIONS.map(function (section) {
      return {
        id: section.id,
        title: s(t, section.key),
        checks: rows
          .filter(function (row) {
            return row.section === section.id;
          })
          .map(function (row) {
            if (!readings) {
              return /** @type {AuditCheck} */ ({
                id: row.id,
                label: row.label,
                value: s(t, 'answer-pending'),
                status: /** @type {AuditStatus} */ ('pending'),
              });
            }
            var resolved = row.basemap
              ? answerBasemap(row.basemap, readings, t)
              : answer(row.id, readings, t);
            var status = resolved.status;
            // A No on a critical row is the reason the whole thing fails,
            // not one capability being unavailable — the log says so with
            // a third colour rather than a fourth word.
            if (status === 'no' && row.critical) status = 'blocked';
            // An `info` answer names its state ("Offline mode on"), one
            // string per reason, rather than a Yes or a No.
            var valueKey =
              status === 'info'
                ? 'answer-info-' + resolved.reason
                : 'answer-' + (status === 'blocked' ? 'no' : status);
            return /** @type {AuditCheck} */ (
              Object.assign({}, resolved, {
                id: row.id,
                label: row.label,
                value: s(t, valueKey),
                status: status,
              })
            );
          }),
      };
    }).filter(function (section) {
      // A kind with no downloads renders nothing at all, rather than an
      // empty heading over a gap.
      return section.checks.length > 0;
    });
  }

  /**
   * The one-line answer, which is the worst true thing in the report.
   *
   * Ordered by what the user would do about it rather than by severity:
   * no worker at all comes first because nothing below it can be true,
   * and a missing map page comes before a missing download because the
   * download cannot be reached without the page.
   *
   * @param {AuditSection[]} sections
   * @param {Record<string, string>} t
   * @param {AuditReadings} [readings] For the one verdict that is not read
   *   off the rows: a collection that threw has no rows worth reading.
   * @returns {{status: 'ok'|'warn'|'fail', text: string, covers: string[]}}
   *   ``covers`` names the rows this sentence has accounted for, so
   *   ``composeSummary`` does not say them a second time.
   */
  function verdictFor(sections, t, readings) {
    var r = readings || {};
    // A collection that threw has no findings, so it gets no diagnosis.
    // This is `fail` rather than `warn` for the reason `verdict-no-worker`
    // is: the thing the reader came here to learn is not knowable, and a
    // warn-tinted verdict over sixteen dashes reads as "mostly fine".
    if (r.failure) {
      return { status: 'fail', text: s(t, 'verdict-failed'), covers: [] };
    }
    var byId = /** @type {Record<string, AuditCheck>} */ ({});
    sections.forEach(function (section) {
      section.checks.forEach(function (check) {
        byId[check.id] = check;
      });
    });
    var blocked = /** @param {string} id */ function (id) {
      return byId[id] && byId[id].status === 'blocked';
    };

    if (blocked('offline-support')) {
      return {
        status: 'fail',
        text: s(t, 'verdict-no-worker'),
        covers: ['offline-support'],
      };
    }
    // SNOW-922: the trap, and it has to be named BEFORE the plain
    // no-saved-page verdict below, because that one's remedy — "open the map
    // once while connected" — is the exact advice this state makes
    // impossible. Under 'offline-forced' the worker refuses every navigation
    // whatever the radio is doing, so reconnecting changes nothing; the user
    // reads a sentence telling them to do the one thing that cannot work,
    // which is how this ticket was reported.
    //
    // Both halves have to be true. A forced mode over a saved app is not a
    // fault at all (the app opens, which is what the mode is FOR), and a
    // missing page in 'auto' is the ordinary case the next branch handles.
    if (blocked('app-opens') && byId['network-use'] && byId['network-use'].reason === 'forced') {
      return {
        status: 'fail',
        text: s(t, 'verdict-forced-lockout'),
        covers: ['app-opens', 'network-use'],
      };
    }
    if (blocked('app-opens')) {
      return {
        status: 'fail',
        text: s(
          t,
          byId['app-opens'].reason === 'principal'
            ? 'verdict-other-account'
            : 'verdict-no-page',
        ),
        covers: ['app-opens'],
      };
    }
    // SNOW-1308: the downloads are panels above the report now, not rows
    // in it — but whether the map has any ground to draw is still the
    // report's to say, so these two verdicts read the areas directly.
    var areas = chosenAreas(r);
    if (areas.length === 0) {
      // SNOW-1058: nothing downloaded, but the map on screen draws from
      // what the user has browsed. "There is no map to show" was this
      // verdict over a map that was showing; what is true is that nothing
      // is SAVED, and the remedy is the download. The basemap row is
      // covered too, so the summary does not restate the same caveat one
      // line under the sentence that just said it.
      var current = r.selectedBasemap ? byId['basemap:' + r.selectedBasemap] : null;
      if (current && current.status === 'yes' && current.reason === 'browsed-only') {
        return {
          status: 'warn',
          text: s(t, 'verdict-browsed-only'),
          covers: [current.id],
        };
      }
      return { status: 'warn', text: s(t, 'verdict-no-map'), covers: [] };
    }
    // Every download failing is a different answer from some of them
    // failing: the first means there is nothing to look at, the second is
    // what each area's own panel says.
    var drawable = areas.filter(function (area) {
      var state = areaState(area).status;
      return state === 'ready' || state === 'unreadable' || state === 'unverifiable';
    });
    if (drawable.length === 0) {
      return { status: 'warn', text: s(t, 'verdict-downloads-broken'), covers: [] };
    }
    // Nothing critical is broken, but "everything you need is here" over
    // a table with six Nos in it is the exact species of reassurance this
    // whole feature exists to stop being given. The all-clear is the
    // all-clear, and anything less says so — including a row nothing
    // could read. An unknown is not a Yes, and a device whose IndexedDB
    // would not open has not been checked, whatever the rest of the table
    // says.
    var anyNo = false;
    var anyUnknown = false;
    sections.forEach(function (section) {
      section.checks.forEach(function (check) {
        if (check.status === 'no' || check.status === 'blocked') anyNo = true;
        if (check.status === 'unknown') anyUnknown = true;
      });
    });
    if (anyNo) return { status: 'warn', text: s(t, 'verdict-partial'), covers: [] };
    if (anyUnknown) {
      return { status: 'warn', text: s(t, 'verdict-unchecked'), covers: [] };
    }
    return { status: 'ok', text: s(t, 'verdict-ok'), covers: [] };
  }

  /**
   * The paragraph under the verdict — what to expect, and what fixes it.
   *
   * This is the half a non-technical reader actually reads, and the reason
   * no row carries an explanation of its own. It composes rather than
   * concatenates, in two tiers:
   *
   * **The grouped sentence.** Capabilities missing for one shared reason
   * are said once: their effects run together after a shared lead, and
   * one remedy sentence closes it. Three rows answering No for the same
   * reason produce one sentence naming one action, rather than three
   * sentences naming the same one.
   *
   * **The notes.** Everything else contributes one clause, joined into a
   * closing sentence — the Nos with nothing in common.
   *
   * Whatever the verdict already said is left out entirely (``covers``).
   *
   * @param {AuditSection[]} sections
   * @param {{status?: string, covers: string[]}} verdict
   * @param {Record<string, string>} t
   * @param {AuditReadings} [readings] For the leading clause naming why
   *   some rows are dashes.
   * @returns {string} ``''`` when nothing is left to say, and always for
   *   a ``fail`` verdict — see the first branch.
   */
  function composeSummary(sections, verdict, t, readings) {
    var r = readings || {};
    // Nothing below a blocked critical row is reachable, so nothing below
    // it is worth advising on. A device with no service worker was being
    // told to open the map once while connected to fix its styling — true
    // in the abstract, useless in the specific, and three sentences of it
    // under a verdict that had already named the one thing to do. The log
    // still shows every row; the paragraph stops pretending the rest is
    // actionable.
    if (verdict.status === 'fail') return '';
    var covered = new Set(verdict.covers || []);
    // Why some rows are dashes. It leads rather than joining the notes
    // sentence because it is the reason the rest of the paragraph is
    // shorter than it should be, and a reader who does not know that
    // reads a partial report as a complete one.
    var lead = /** @type {string[]} */ ([]);
    if (r.degraded) lead.push(s(t, 'note-storage-slow'));
    var groups = /** @type {Record<string, AuditCheck[]>} */ ({});
    var notes = /** @type {string[]} */ ([]);

    sections.forEach(function (section) {
      section.checks.forEach(function (check) {
        if (covered.has(check.id)) return;
        if (check.group) {
          if (!groups[check.group]) groups[check.group] = [];
          groups[check.group].push(check);
        } else if (check.note) {
          notes.push(check.note);
        }
      });
    });

    var sentences = /** @type {string[]} */ (lead.slice());
    Object.keys(groups).forEach(function (key) {
      var members = groups[key];
      var effects = /** @type {string[]} */ (
        members
          .map(function (check) {
            return check.effect;
          })
          .filter(Boolean)
      );
      sentences.push(
        fill(s(t, 'group-' + key + '-lead'), { effects: joinList(effects, t) }),
      );
      sentences.push(
        fill(s(t, 'group-' + key + '-remedy'), { count: quantify(members.length, t) }),
      );
    });

    if (notes.length > 0) {
      // Capped, and the cap is the point. Every No contributing a clause
      // produced a six-line run-on that read as an inventory — which is
      // what the table above already is, and what this paragraph exists
      // not to be. Notes arrive in row order, which is importance order,
      // so the three that survive are the three worth a sentence; the
      // rest are visible one line up, spelled out, in the log.
      sentences.push(
        fill(s(t, 'notes-sentence'), { notes: joinList(notes.slice(0, 3), t) }),
      );
    }

    return sentences.join(' ');
  }

  /**
   * How many capabilities were asked about, and how many answered Yes.
   *
   * ``unknown`` is in neither figure: a reading that could not be taken is
   * not a capability this device has or lacks, and counting it either way
   * would be a claim the report cannot support. Nor is ``pending`` — a row
   * not yet answered. ``total`` is the answered rows, so "9 of 12" is nine
   * Yes out of twelve answers, never a silent No for every "—" (SNOW-1059).
   *
   * @param {AuditSection[]} sections
   * @returns {{total: number, yes: number, no: number}}
   */
  function countChecks(sections) {
    var total = 0;
    var yes = 0;
    var no = 0;
    sections.forEach(function (section) {
      section.checks.forEach(function (check) {
        if (check.status === 'yes') yes += 1;
        else if (check.status === 'no' || check.status === 'blocked') no += 1;
        else return;
        total += 1;
      });
    });
    return { total: total, yes: yes, no: no };
  }

  /**
   * The waiting skeleton — every row, no answers.
   *
   * Painted before the first reading lands, so the panel shows the whole
   * list of questions from the moment it opens rather than growing out of
   * nothing one row at a time.
   *
   * @param {Record<string, string>} [strings]
   * @returns {AuditReport}
   */
  function pendingReport(strings) {
    var t = strings || {};
    var sections = buildSections(null, t);
    return {
      verdict: { status: 'pending', text: '' },
      summary: '',
      sections: sections,
      counts: countChecks(sections),
      generatedAt: new Date().toISOString(),
      pending: true,
    };
  }

  /**
   * Build the answered report.
   *
   * Every reading is optional. A device broken enough to fail these reads
   * is exactly the device whose user is reading this, so a missing input
   * degrades to a stated ``unknown`` rather than a thrown error.
   *
   * @param {AuditReadings} [readings]
   * @param {Record<string, string>} [strings]
   * @returns {AuditReport}
   */
  function buildReport(readings, strings) {
    var r = readings || {};
    var t = strings || {};
    var sections = buildSections(r, t);
    var verdict = verdictFor(sections, t, r);
    return {
      verdict: { status: verdict.status, text: verdict.text },
      summary: composeSummary(sections, verdict, t, r),
      // What the run could not read, carried through to `reportText` —
      // the only route this has off a phone with no devtools.
      degraded: r.degraded || null,
      failure: r.failure || null,
      sections: sections,
      counts: countChecks(sections),
      // SNOW-1487: what each area's last sync did not finish.
      areaSteps: areaSteps(r),
      // SNOW-1582: and the last download of each area, from its own log.
      lastDownloads: lastDownloads(r),
      generatedAt: typeof r.now === 'string' ? r.now : new Date().toISOString(),
      pending: false,
    };
  }

  /**
   * SNOW-1487: the steps each area's last sync did not finish
   * (`verified.steps`, stamped by `syncArea`), for the copied report: a
   * failed addition shows only as a notice under the row, so the report
   * is where whoever is sent it can see the cause.
   *
   * @param {AuditReadings} r
   * @returns {Array<{name: string, steps: Array<any>}>} Areas with steps only.
   */
  function areaSteps(r) {
    /** @type {Array<{name: string, steps: Array<any>}>} */
    var out = [];
    chosenAreas(r).forEach(function (/** @type {any} */ area) {
      var steps = area.verified && Array.isArray(area.verified.steps) ? area.verified.steps : [];
      steps = steps.filter(function (/** @type {any} */ step) {
        return !!step && typeof step.step === 'string';
      });
      if (steps.length) out.push({ name: String(area.name || area.id || ''), steps: steps });
    });
    return out;
  }

  /**
   * SNOW-1582: each area's runs from its download log, newest first.
   *
   * @param {Array<any>|null|undefined} runs `log:download_runs` entries.
   * @returns {Record<string, Array<any>>}
   */
  function runsByArea(runs) {
    /** @type {Record<string, Array<any>>} */
    var out = {};
    (Array.isArray(runs) ? runs : []).forEach(function (/** @type {any} */ run) {
      if (!run || typeof run.areaId !== 'string' || !run.areaId) return;
      (out[run.areaId] = out[run.areaId] || []).push(run);
    });
    Object.keys(out).forEach(function (areaId) {
      out[areaId].sort(function (/** @type {any} */ a, /** @type {any} */ b) {
        return (Number(b.id) || 0) - (Number(a.id) || 0);
      });
    });
    return out;
  }

  /**
   * SNOW-1582: the latest run of every area with a download log, for the
   * copied report — the areas this device holds first, in the panels'
   * order, then any whose download never left a record.
   *
   * @param {AuditReadings} r
   * @returns {Array<{name: string, run: any}>}
   */
  function lastDownloads(r) {
    var byArea = runsByArea(r.downloadRuns);
    /** @type {Array<{name: string, run: any}>} */
    var out = [];
    /** @type {Record<string, boolean>} */
    var seen = {};
    chosenAreas(r).forEach(function (/** @type {any} */ area) {
      var runs = byArea[area.id];
      seen[area.id] = true;
      if (runs && runs.length) out.push({ name: String(area.name || runs[0].name || area.id), run: runs[0] });
    });
    Object.keys(byArea).forEach(function (areaId) {
      if (seen[areaId]) return;
      var run = byArea[areaId][0];
      out.push({ name: String(run.name || areaId), run: run });
    });
    return out;
  }

  /**
   * SNOW-1582: one download's log as lines of plain text — the run, each
   * stage with its counts, then every failure on its own line: the step,
   * its kind, its status and its path. The copied report's downloads
   * section, and the /offline/ panel's Copy.
   *
   * @param {any} run A `log:download_runs` entry.
   * @returns {string[]}
   */
  function runLines(run) {
    var lines = [
      String(run.kind || '') +
        ' ' +
        String(run.outcome || '') +
        ', started ' +
        String(run.startedAt || '') +
        (run.endedAt ? ', ended ' + run.endedAt : ''),
    ];
    (Array.isArray(run.stages) ? run.stages : []).forEach(function (/** @type {any} */ stage) {
      var line = '  ' + stage.stage + ': ' + (Number(stage.ok) || 0) + ' of ' + (Number(stage.planned) || 0);
      if (Number(stage.failed) > 0) line += ', ' + stage.failed + ' failed';
      if (stage.reason) line += ' (' + stage.reason + ')';
      lines.push(line);
    });
    (Array.isArray(run.failures) ? run.failures : []).forEach(function (/** @type {any} */ f) {
      lines.push(
        '    ' +
          f.stage +
          ' ' +
          f.kind +
          (typeof f.status === 'number' ? ' ' + f.status : '') +
          ' ' +
          String(f.path || '').split('?')[0],
      );
    });
    return lines;
  }

  /**
   * SNOW-1487: one unfinished step as a line of the copied report — the
   * step, why, how far it got, and the space it needed against the space
   * there was, where those were read.
   *
   * @param {any} step
   * @returns {string}
   */
  function stepLine(step) {
    var line = step.step + ' ' + step.reason;
    if (Number(step.total) > 0) line += ' ' + (Number(step.done) || 0) + '/' + step.total;
    if (Number(step.neededMb) > 0) {
      line += ' (needs ' + step.neededMb + ' MB';
      if (Number.isFinite(step.freeMb)) line += ', ' + step.freeMb + ' MB free';
      line += ')';
    }
    return line;
  }

  /**
   * The report as plain text, for the Copy control.
   *
   * A phone with no devtools is the only place this data exists, so
   * getting it off the device is not a convenience. The summary comes
   * first, because whoever is pasted this reads it the same way round the
   * panel is read.
   *
   * @param {AuditReport} report
   * @param {{userAgent?: string, appVersion?: string, url?: string}} [context]
   * @returns {string}
   */
  function reportText(report, context) {
    var ctx = context || {};
    var lines = ['Snowdesk — what works offline', report.generatedAt];
    if (ctx.url) lines.push(ctx.url);
    if (ctx.appVersion) lines.push('app version: ' + ctx.appVersion);
    if (ctx.userAgent) lines.push(ctx.userAgent);
    lines.push('');
    lines.push(report.verdict.text);
    if (report.summary) lines.push(report.summary);
    lines.push('');
    lines.push(report.counts.yes + ' of ' + report.counts.total + ' available offline');
    // The diagnostic half, and the reason Copy is offered on a failed run
    // at all. Whoever is sent this needs to know that the report is
    // partial and which reads are the ones that did not come back —
    // "Checking… for ever" was a bug with no evidence anywhere on the
    // device, and this is the evidence.
    if (report.failure) {
      lines.push('');
      lines.push('the check did not run: ' + report.failure);
    }
    if (report.degraded) {
      lines.push('');
      lines.push(
        'readings that did not answer: ' + (report.degraded.timedOut || []).join(', '),
      );
      if (report.degraded.latched) {
        lines.push('the run stopped early: this device’s storage stopped answering');
      }
    }
    report.sections.forEach(function (section) {
      lines.push('');
      lines.push('## ' + section.title);
      section.checks.forEach(function (check) {
        var line = '  [' + check.status + '] ' + check.label + ': ' + check.value;
        // Why a row is not Yes, in the discriminator's own word. The
        // panel shows the note; whoever is sent the text needs the cause.
        if (check.reason && check.status !== 'yes') line += ' (' + check.reason + ')';
        lines.push(line);
        var missing = missingLine(check.missing);
        if (missing) lines.push('      missing: ' + missing);
        if (check.stamped) {
          lines.push('      saved for: ' + check.stamped + ', signed in: ' + check.current);
        }
      });
    });
    // SNOW-1582: the last download of each area — what it fetched, what
    // failed and at which step — from each download's own log.
    var downloads = Array.isArray(report.lastDownloads) ? report.lastDownloads : [];
    if (downloads.length) {
      lines.push('');
      lines.push('## last download of each area');
      downloads.forEach(function (item) {
        var runText = runLines(item.run);
        lines.push('  ' + item.name + ': ' + runText[0]);
        runText.slice(1).forEach(function (line) {
          lines.push('  ' + line);
        });
      });
    }
    // SNOW-1487: and what each area's last sync did not finish.
    var unfinished = Array.isArray(report.areaSteps) ? report.areaSteps : [];
    if (unfinished.length) {
      lines.push('');
      lines.push('## sync steps that did not finish');
      unfinished.forEach(function (area) {
        area.steps.forEach(function (/** @type {any} */ step) {
          lines.push('  ' + area.name + ': ' + stepLine(step));
        });
      });
    }
    return lines.join('\n');
  }

  /** How many missing urls a copied row names before it counts the rest. */
  var MISSING_LISTED = 10;

  /**
   * A row's missing urls as one line of paths, for the copied report.
   *
   * Paths rather than urls, because every one is same-origin and the
   * origin is already the report's third line. Capped, because a page
   * whose whole cache is gone would otherwise paste a hundred lines.
   *
   * @param {string[]|undefined} missing
   * @returns {string} Empty when there is nothing to name.
   */
  function missingLine(missing) {
    if (!Array.isArray(missing) || missing.length === 0) return '';
    var paths = missing.slice(0, MISSING_LISTED).map(function (url) {
      try {
        return new URL(url).pathname;
      } catch (_err) {
        return String(url);
      }
    });
    var rest = missing.length - paths.length;
    return paths.join(', ') + (rest > 0 ? ' and ' + rest + ' more' : '');
  }

  self.pwaOfflineAuditCore = Object.freeze({
    ROW_IDS: Object.freeze(
      ROWS.map(function (row) {
        return row.id;
      }),
    ),
    buildReport: buildReport,
    pendingReport: pendingReport,
    reportText: reportText,
    missingLine: missingLine,
    stepLine: stepLine,
    // SNOW-1582: each download's own log, for the report and the panels.
    runsByArea: runsByArea,
    lastDownloads: lastDownloads,
    runLines: runLines,
    shortPrincipal: shortPrincipal,
    composeSummary: composeSummary,
    countChecks: countChecks,
    missingFrom: missingFrom,
    classifyEntry: classifyEntry,
    // SNOW-1308: which cached urls need a matching stamp to be served.
    isPrincipalScoped: isPrincipalScoped,
    pageDependencies: pageDependencies,
    mapPageEntry: mapPageEntry,
    pageDay: pageDay,
    pageBasemaps: pageBasemaps,
    // SNOW-1058: the passive browsing cache's reading, for the collector.
    tileTemplatesForStyle: tileTemplatesForStyle,
    browsedState: browsedState,
    resolveBasemap: resolveBasemap,
    formatBytes: formatBytes,
    principalMatches: principalMatches,
    areaState: areaState,
    // SNOW-926: the perishable half's own reading, exported beside the
    // tile one because it answers a different question about the same
    // area and because SNOW-928's staleness line asks it too.
    areaContentState: areaContentState,
    // SNOW-925: the gate on the per-area Sync now control — on the
    // `/offline/` panels since SNOW-1308.
    completableArea: completableArea,
    // SNOW-1308: the areas the panels are drawn for.
    chosenAreas: chosenAreas,
    joinList: joinList,
    quantify: quantify,
  });
})();
