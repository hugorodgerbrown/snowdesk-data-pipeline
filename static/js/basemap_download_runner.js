/*
 * static/js/basemap_download_runner.js — the one ordered pinned-basemap
 * download run, shared by both map download controls (SNOW-611).
 *
 * `mapDownloadControlInit` (a focused region) and
 * `mapCustomDownloadControlInit` (a user-framed area) in `static/js/map.js`
 * are two front ends onto one operation, and they ran it twice — roughly
 * 600 and 1,000 lines with five matching members each. Finding D5 in
 * `docs/code-reviews/2026-08-03-js-review.md` has the correspondence.
 *
 * Why the ordering lives here
 * ---------------------------
 * `evictBasemapAreas` destroys ANOTHER area's pinned bucket and its
 * `meta:app` record for good, so it has to be the LAST step before the run
 * — every check that can abort (quota, tile sources, budget ceiling, blob
 * fetch) must have passed by the time the user is asked. A user who
 * answers "yes, evict X" and then watches the run fail is left with
 * neither X nor the download they asked for. SNOW-607 (D1) fixed exactly
 * that ordering in one of the two copies while the other already had it;
 * splitting the sequence across call sites is how it drifted, so it is
 * encoded once, here, and covered by `tests/js/test_basemap_download_runner.js`.
 *
 * Why dependencies are injected
 * -----------------------------
 * The run touches ten of `map.js`'s module-level helpers, all of which
 * reach for the live map, Cache Storage, `navigator.storage` or the
 * service worker. Passing them in as a `deps` bundle — built once in
 * `map.js` — is what lets the ordering be tested against fakes rather than
 * a real MapLibre instance. Same thin-delegator shape `sw.js` uses for
 * `basemap_cache_core.js`.
 *
 * Loaded from `public/map.html` before `map.js` (both `defer`, so
 * document order is execution order).
 *
 * SNOW-844 adds a SECOND entry point, `repair`, which deliberately does
 * NOT go through `run`. See its docstring: the ordering above exists to
 * protect a several-hundred-tile download, and running a four-document
 * repair through it could ask the user to evict a whole region to make
 * room for a sprite.
 */

(function () {
  'use strict';

  // SNOW-1582: what a run tells its log when the deps bundle carries none
  // and the page has no `pwaDownloadRunLog` — nothing, safely.
  const NO_HOLD = Object.freeze({
    open: () => {},
    stage: () => Promise.resolve(),
    release: () => {},
  });

  const NO_LOG = Object.freeze({
    open: () => {},
    stage: () => Promise.resolve(),
    exit: () => Promise.resolve(),
    end: () => Promise.resolve(),
    hold: () => NO_HOLD,
  });

  /**
   * SNOW-1582: hold the area's run for the base layer's late stage, from a
   * log that may predate `hold` (a test fake): such a log gets no
   * base-layer stage rather than one written by area id, which could land
   * on the area's NEXT run.
   *
   * @param {Object} log
   * @param {string} areaId
   * @returns {{open: function(string): void,
   *   stage: function(string, Object=): Promise<void>, release: function(): void}}
   */
  function holdRun(log, areaId) {
    return log && typeof log.hold === 'function' && areaId ? log.hold(areaId) : NO_HOLD;
  }

  /**
   * SNOW-1582: the download's own log — `deps.runLog`, or the page's
   * `window.pwaDownloadRunLog`. Every stage this runner reaches is written
   * to it, and every exit before the warm names its reason: `quota`,
   * `no-sources`, `budget`, `blob-failed` (with the error the tile list's
   * request threw) and `no-worker`. The caller (`runPinnedDownload`) begins
   * and ends the run; the runner only writes inside it.
   *
   * @param {Object} deps
   * @returns {{open: function(string, string): void,
   *   stage: function(string, string, Object=): Promise<void>,
   *   exit: function(string, string, string, *=): Promise<void>,
   *   end: function(string, string): Promise<void>}}
   */
  function runLogFor(deps) {
    const log = (deps && deps.runLog) || self.pwaDownloadRunLog;
    return log && typeof log.stage === 'function' ? log : NO_LOG;
  }

  /**
   * SNOW-1583: a url list as `{url, part}` pairs. A bare string takes
   * `fallback` — the part an older deps bundle's list is counted to.
   *
   * @param {Array<string|{url: string, part?: string}>|null|undefined} list
   * @param {string} fallback
   * @returns {Array<{url: string, part: string}>}
   */
  function entriesOf(list, fallback) {
    const out = [];
    for (const item of Array.isArray(list) ? list : []) {
      if (typeof item === 'string') {
        if (item) out.push({ url: item, part: fallback });
      } else if (item && typeof item.url === 'string' && item.url) {
        out.push({ url: item.url, part: typeof item.part === 'string' && item.part ? item.part : fallback });
      }
    }
    return out;
  }

  /**
   * SNOW-1583: the kind of one failure, through SNOW-1582's
   * `failureKind` where the page has it. Without it a failure counts as a
   * connection failure, which a retry may mend: an older shell is retried
   * on the hourly back-off rather than never.
   *
   * @param {Object} failure The worker's `{url, status, why, detail}`.
   * @returns {string}
   */
  function kindOf(failure) {
    const logCore = self.pwaDownloadRunLogCore;
    return logCore && typeof logCore.failureKind === 'function'
      ? logCore.failureKind(failure)
      : 'connection';
  }

  /**
   * SNOW-1583: count one warm's urls to their parts.
   *
   * A run the worker finished (not cancelled, and answering for at least
   * one url, landed or failed) is counted from its failures: each failed
   * url to its part, and anything the worker counted failed without naming
   * (its failures are a sample) to the map when the warm posted map urls,
   * since nothing says the map is whole, and otherwise to the warm's own
   * part (`fallback`). Every other url landed. A run
   * that stopped part way — cancelled, or with no worker at all — is
   * counted from what the worker said landed (`okByIndex`), and every url
   * it never reached is a `stopped` failure, which a retry can mend.
   *
   * @param {Array<{url: string, part: string}>} entries What was posted.
   * @param {Set<number>} landed Indices `onProgress` reported landed.
   * @param {Object|null} result The worker's reply.
   * @param {string} [fallback] The part an unnamed failure counts to when
   *   the warm posted no map url; the first entry's part by default.
   * SNOW-1583 review: `gone` lists each named failure a retry cannot
   * mend (403, 404, 410), which a background sync then leaves alone.
   *
   * @returns {{parts: Object<string, {ok: number, failed: number}>, kinds: string[], gone: string[]}}
   */
  function countParts(entries, landed, result, fallback) {
    const parts = {};
    const kinds = [];
    const gone = [];
    // Every part a url was posted under: a document two parts share
    // (a sprite, a glyph range) fails for each of them.
    const partsByUrl = new Map();
    entries.forEach((entry) => {
      if (!parts[entry.part]) parts[entry.part] = { ok: 0, failed: 0 };
      const owners = partsByUrl.get(entry.url) || [];
      if (!owners.includes(entry.part)) owners.push(entry.part);
      partsByUrl.set(entry.url, owners);
    });
    const finished =
      !!result && !result.cancelled && (Number(result.ok) || 0) + (Number(result.failed) || 0) > 0;
    if (finished) {
      const failures = Array.isArray(result.failures) ? result.failures : [];
      const failedBy = {};
      failures.forEach((failure) => {
        const owners = partsByUrl.get(String(failure && failure.url)) || ['map'];
        owners.forEach((part) => {
          failedBy[part] = (failedBy[part] || 0) + 1;
        });
        const kind = kindOf(failure);
        kinds.push(kind);
        if (kind === 'not-found' && failure && failure.url) gone.push(String(failure.url));
      });
      const unnamed = Math.max(0, (Number(result.failed) || 0) - failures.length);
      if (unnamed > 0) {
        const part = parts.map ? 'map' : fallback || (entries[0] && entries[0].part) || 'map';
        failedBy[part] = (failedBy[part] || 0) + unnamed;
        if (!parts[part]) parts[part] = { ok: 0, failed: 0 };
        kinds.push('connection');
      }
      const planned = {};
      entries.forEach((entry) => {
        planned[entry.part] = (planned[entry.part] || 0) + 1;
      });
      Object.keys(parts).forEach((part) => {
        const failed = Math.min(failedBy[part] || 0, planned[part] || failedBy[part] || 0);
        parts[part] = { ok: Math.max(0, (planned[part] || 0) - failed), failed: failed };
      });
      return { parts, kinds, gone };
    }
    let stopped = 0;
    entries.forEach((entry, index) => {
      if (landed.has(index)) parts[entry.part].ok += 1;
      else {
        parts[entry.part].failed += 1;
        stopped += 1;
      }
    });
    if (stopped > 0) kinds.push('stopped');
    return { parts, kinds, gone };
  }

  /**
   * SNOW-1583: add counts the run took before the warm — the overlay
   * feeds the content plan fetched itself, and a planning request that
   * failed, counted as one failure to every part it would have fed.
   *
   * @param {Object<string, {ok: number, failed: number}>} parts Mutated.
   * @param {Object<string, {ok?: number, failed?: number}>|null|undefined} counts
   * @returns {void}
   */
  function addCounts(parts, counts) {
    if (!counts || typeof counts !== 'object') return;
    Object.keys(counts).forEach((part) => {
      const add = counts[part] || {};
      if (!parts[part]) parts[part] = { ok: 0, failed: 0 };
      parts[part].ok += Number(add.ok) > 0 ? Number(add.ok) : 0;
      parts[part].failed += Number(add.failed) > 0 ? Number(add.failed) : 0;
    });
  }

  /**
   * Run one pinned basemap download end to end: pre-flight, evict, warm.
   *
   * The caller owns everything that differs between the two controls — how
   * its roundel paints, where its blob comes from, and what it records on
   * success — and passes them in. Everything between belongs to this
   * function.
   *
   * `loadBlob` is a callback rather than an already-fetched blob because
   * WHEN the blob is fetched is part of the ordering: the region control
   * fetches it from the network, and that fetch must not happen until the
   * quota, tile-source and budget checks have all passed. The custom-area
   * control has already built its blob and simply hands it back.
   *
   * @param {{
   *   clearError: function(): void,
   *   revealError: function(string|null): void,
   *   fitsQuota: function(number): Promise<boolean>,
   *   core: function(): (Object|null|undefined),
   *   tileSources: function(): (string[][]|null|undefined),
   *   basemapKey: function(): (string|null|undefined),
   *   planBudget: function(string, number): Promise<Object|null>,
   *   confirmEviction: function(Array<Object>): Promise<boolean>,
   *   evict: function(string[]): Promise<void>,
   *   feedUrls: function(): Array<string|{url: string, part: string}>,
   *   terrainClassUrls?: function(Object): string[],
   *   elevationUrls?: function(Object, (string|null|undefined)): string[],
   *   elevationTemplate?: function(): string,
   *   contentUrls?: function(Object, {terrain: boolean}): Promise<string[]|{urls: string[],
   *     entries?: Array<{url: string, part: string}>, short?: boolean,
   *     counts?: Object<string, {ok: number, failed: number}>, kinds?: string[]}>,
   *   renderDeps?: function(): string[],
   *   glyphPrefix?: function(): string,
   *   extraBasemaps?: function(): Array<{key: (string|null), tileSources: string[][],
   *     renderDeps: string[]}>,
   *   progressGrid: function(Object|null, number): Object,
   *   warmCache: function(string[], Object): (Promise<Object>|null),
   *   isOnline: function(): boolean,
   *   baseLayer?: function(): Promise<{areaId: string, urls: string[],
   *     basemapKey: string|null, bbox: number[]}|null>,
   *   finishBaseLayer?: function(Object|null, Object): Promise<void>,
   *   beyond?: function(): (Object|null),
   *   beyondExtent?: function(): (Array|null),
   *   beyondPlace?: function(): (string|null),
   *   beyondBaseLayer?: function(Object): Promise<{areaId: string, urls: string[],
   *     fallbacks?: Object<string, string>, basemapKey: string, bbox: number[]}|null>,
   *   beyondOverviewMb?: function(): number,
   *   beyondStamp?: function(): ({flag: boolean, active: (string|null)}|null),
   * }} deps `map.js`'s helpers, bound once at its module level.
   *   SNOW-856: `baseLayer` resolves the shared base layer's bucket
   *   id and the subset of its urls NOT already cached — so a second
   *   download finds nothing to do — and `finishBaseLayer` records what
   *   the top-up fetched. Both optional; see `topUpBaseLayer`.
   *   SNOW-924 listed the members this block had drifted past —
   *   `glyphPrefix` (SNOW-847) was read by `run` while documented nowhere —
   *   alongside its own `contentUrls`, the only async one: it caches the
   *   overlay feeds before it can say which weather sheets the area
   *   contains. All optional, each yielding its pre-ticket behaviour when a
   *   deps bundle predates it. SNOW-1073 removed `slopeUrls` (SNOW-692),
   *   the swisstopo slope raster's tiles, with the layer; a deps bundle
   *   that still carries it is simply not asked.
   *   SNOW-1072: `terrainClassUrls` is the terrain-class tiles over the
   *   blob's ground — read only when `options.terrain` is set.
   *   SNOW-1453: `elevationUrls` is the elevation tiles over the same
   *   ground, read on the same gate, and `elevationTemplate` the template
   *   they were built from, which `finish` is handed as the record's
   *   `elevation` stamp.
   *   SNOW-1379: `contentUrls` is handed the run's `terrain` too, which
   *   decides whether the problem-terrain feed is in the content plan.
   *   SNOW-1583: `feedUrls` and `contentUrls` name each url's part
   *   (`{url, part}`), and `contentUrls` the counts it took itself
   *   (`counts`, `kinds`); `finish` is handed the run counted part by part.
   *   SNOW-1478: `extraBasemaps` is the maps a run saves beside its primary
   *   one (`tileSources` / `basemapKey` / `renderDeps`): an area across the
   *   Swiss border saves Swisstopo and a second map. Each one's tiles over
   *   the same blob and its render dependencies join the URL list, its
   *   price joins the pre-flights, and `finish` is handed every map as
   *   `extras.basemaps`, primary first. Absent, a run saves one map.
   *   SNOW-1473: `beyond` is the Winter map's part past the Swiss border
   *   (`resolveBeyondPart` in map_basemap_downloads.js: the OSM template and
   *   documents, the relief's two templates, whether contours are on, the
   *   overview's bands), null or absent for a run without one. With it the
   *   run prices the part, posts its urls (`core.beyondAreaUrls` over the
   *   blob and `beyondExtent()`, counted to the map) after the other maps',
   *   with each relief tile's second source (`fallbacks`) and the contour
   *   tiles' empty answers kept (`storeEmpty`), and stores the part on the
   *   primary map's entry with the cells answered from the second source
   *   (`relief.fallbackCells`). `beyondPlace` says whether the ground is
   *   wholly past the border (`'outside'`) or across it, which prices the
   *   Swisstopo tiles (`core.beyondDownloadPerCell`). `beyondBaseLayer`
   *   plans the overview past the border, topped up beside the base layer.
   *   `beyondOverviewMb` is what that overview costs on a device that does
   *   not hold it yet (0 once held), added to the pre-flights' estimate.
   *   `beyondStamp` is what the run knew of the part past the border — the
   *   flag and the map on screen — stored on the primary entry as
   *   `beyondChecked`, so a record written by this shell is never read as
   *   one saved before the part existed (`beyondMapMissing`).
   * @param {{
   *   areaId: string,
   *   mb: number,
   *   count?: number,
   *   loadBlob: function(): (Object|Promise<Object>),
   *   paint: function(string, number=, number=): void,
   *   beforeWarm?: function(Object, string, string[][]): Promise<boolean|void>,
   *   finish: function(Object|null, Object, Object): Promise<void>,
   *   terrain?: boolean,
   *   terrainMb?: number,
   * }} options
   *   `areaId` — the pinned bucket this run writes into.
   *   `terrain` — SNOW-1072: whether this download includes terrain data,
   *     the terrain-class tiles the terrain filter paints from. An opt-in:
   *     absent or false, the run pins none, exactly as before the ticket.
   *   `terrainMb` — what those tiles cost, added to the quota and budget
   *     pre-flights when `terrain` is set. The caller prices it because
   *     only the caller knows its ground before the blob loads (a region's
   *     blob is fetched after the pre-flights, by design).
   *   `mb` — worst-case size estimate PER TILE, for the quota and budget
   *     pre-flights. SNOW-843: scaled here by the number of vector sources
   *     the active style fetches, because the blob that produced it — a
   *     server-computed region summary or a locally built custom-area one —
   *     counts ground, not requests, and a two-source style downloads two
   *     tiles for every cell of it.
   *   `count` — SNOW-868: that blob's tile COUNT. The per-basemap byte
   *     figure multiplies tiles, and `mb` already carries
   *     `DOWNLOAD_DOCUMENTS_MB` folded in, so pricing from `mb` alone
   *     would inflate the documents allowance too. Optional: a caller
   *     without one falls back to scaling `mb`'s tile half, which is what
   *     `sourceScaledMb` does with no count.
   *   `loadBlob` — resolves the tile blob; a rejection is a failed download.
   *   `paint` — paints one roundel state, optionally with a busy
   *     percentage and, SNOW-632, the run's on-disk bytes so far
   *     (`paint(state, pct?, bytes?)`). The two controls' own `setState`
   *     differ in arity, so they adapt.
   *   `beforeWarm` — optional last step after eviction, before the warm
   *     run. Called as `(blob, areaId, tileSources)` — the same sources
   *     this run itself resolved and is about to build tile URLs from, so
   *     a caller's decision here and the URLs that follow it can never
   *     disagree about which basemap is active.
   *
   *     Historically this is where a caller CLEARED the area's bucket: the
   *     custom-area control did so when the frame moved (gone with
   *     SNOW-635 — every confirmed custom download mints its own id now)
   *     and SNOW-632 gave the region control the same shape for a bucket
   *     whose tiles belong to a DIFFERENT basemap. SNOW-871 moved that
   *     out: destroying the user's existing copy BEFORE fetching its
   *     replacement means a run that then fails leaves them with neither,
   *     so the region control now prunes in its `finish`, after a success.
   *     What is left here is the question rather than the deletion — which
   *     is why it may now refuse.
   *
   *     Resolving exactly `false` ABORTS the run before anything is
   *     WRITTEN: no tile, document or glyph is fetched or cached, the
   *     roundel is repainted to rest and `finish` is never called, the
   *     same treatment a declined eviction gets. `loadBlob` has already
   *     run by this point — the hook is handed the blob — so one
   *     read-only GET for the area's tile ranges has been issued; that
   *     ordering is what lets the hook see what the run would fetch, and
   *     it caches nothing. Any other value (including the `undefined` a
   *     void implementation returns) carries on.
   *   `finish` — the run's tail, called as `(result, blob, extras)` where
   *     `extras` carries `core`, `progressFill`, SNOW-632's `tileSources`
   *     (the same value handed to `beforeWarm`, so a caller recording what
   *     was downloaded records the basemap that was actually fetched, not
   *     whatever happens to be active when `finish` runs) and, SNOW-645,
   *     `basemapKey` — the picker key captured alongside `tileSources` at run
   *     start, display-only and possibly null. SNOW-844 adds `renderDeps` —
   *     the style/sprite/TileJSON URLs this run fetched, resolved at run
   *     start for the same reason `tileSources` is, and recorded so a later
   *     probe can check an area whose basemap is not the one on screen.
   *     SNOW-871 adds `glyphPrefix` — the prefix this run's glyph
   *     promotion used (`''` for a style with no `glyphs`), resolved at
   *     the same moment and for the same reason. Glyph URLs are the one
   *     thing a run writes that no list can name (see
   *     `missingRenderDependencies`), so the prefix is the only handle a
   *     later run has on the entries this one promoted.
   *     `result` is the
   *     worker's report, or `null` when there was no worker at all. SNOW-632:
   *     `result` can now carry `cancelled: true` — the run stopped early on
   *     a `pwaWarmCacheCancel()` request rather than exhausting the URL
   *     list. A cancelled run always has `result.failed === 0` (nothing
   *     skipped by the cancel was ever attempted, so it can't have failed),
   *     so `finish` MUST check `cancelled` before reading a short `ok`
   *     count as a failed download — the two `finish` implementations
   *     (`map.js`) are the next pass's job, not this one.
   * @returns {Promise<void>} Resolves once the run has been DISPATCHED, not
   *   once it has completed — `finish` is called from the warm-cache
   *   promise, matching what both controls did before this extraction.
   */
  async function run(deps, options) {
    const { areaId, mb, count, loadBlob, paint, beforeWarm, finish } = options;
    // SNOW-1072: the opt-in, read once. Everything below that touches the
    // class tiles is gated on this one boolean.
    const terrain = !!options.terrain;
    // SNOW-1582: this run's log. The pre-flights, the tile list and the
    // eviction question are its `plan` stage.
    const log = runLogFor(deps);
    log.open(areaId, 'plan');

    // A new attempt clears the previous one's message before it can raise
    // its own (SNOW-568).
    deps.clearError();
    // 'busy' is claimed SYNCHRONOUSLY, before the first await — both
    // controls' re-entrancy guards read this state, so an await ahead of it
    // leaves a window in which a second click starts a second run. It also
    // means the roundel acknowledges the click immediately rather than
    // after the quota round trip.
    paint('busy', 0);

    const core = deps.core();
    const tileSources = deps.tileSources();
    // SNOW-843/SNOW-868: what this run will actually spend — one tile per
    // vector source in the active style, at that basemap's own per-tile
    // figure. Read before the quota check so no pre-flight ever runs
    // against the unpriced figure — the checks themselves keep their
    // order, and an unresolved style leaves the estimate at `mb` (see
    // `sourceScaledMb`) and is refused outright a few lines below.
    const basemapMb =
      core && core.sourceScaledMb ? core.sourceScaledMb(mb, tileSources, count) : mb;
    // SNOW-1478: the maps saved beside the primary one, each priced at its
    // own per-tile figure over the same ground.
    const extraBasemaps = (
      typeof deps.extraBasemaps === 'function' ? deps.extraBasemaps() || [] : []
    ).filter((entry) => entry && entry.tileSources);
    const extraMb = extraBasemaps.reduce(
      (sum, entry) =>
        sum + (core && core.sourceScaledMb ? core.sourceScaledMb(mb, entry.tileSources, count) : mb),
      0,
    );
    // SNOW-1072: terrain data is its own tile family on its own host, so
    // it is not scaled by the basemap's sources — it is added on top.
    const terrainMb =
      terrain && Number.isFinite(options.terrainMb) && options.terrainMb > 0
        ? options.terrainMb
        : 0;
    // SNOW-1473: the Winter map's part past the border, priced with the
    // primary map: over ground wholly past the border Swisstopo's own
    // tiles are near-empty, so the primary is priced per cell
    // (`beyondDownloadPerCell`) where the run knows its count.
    const beyond = typeof deps.beyond === 'function' ? deps.beyond() || null : null;
    const beyondPlace = beyond && typeof deps.beyondPlace === 'function' ? deps.beyondPlace() : null;
    const priced = beyond && core && typeof core.beyondDownloadPerCell === 'function';
    const primaryMb = !priced
      ? basemapMb
      : Number.isFinite(count) && count >= 0
        ? Math.ceil((count * core.beyondDownloadPerCell(beyondPlace, !!beyond.contours)) / (1024 * 1024)) +
          (core.DOWNLOAD_DOCUMENTS_MB || 0)
        : basemapMb +
          core.beyondScaledMb(
            (Math.max(0, mb - (core.DOWNLOAD_DOCUMENTS_MB || 0)) * 1024 * 1024) /
              (core.WORST_CASE_BYTES_PER_TILE || 50 * 1024),
            !!beyond.contours,
          );
    // SNOW-1473: and the overview past the border, once per device.
    const overviewMb =
      beyond && typeof deps.beyondOverviewMb === 'function' ? Number(deps.beyondOverviewMb()) || 0 : 0;
    const estimateMb = primaryMb + extraMb + terrainMb + overviewMb;

    // Refuse a download that cannot fit in the origin's storage quota
    // before spending a single fetch on it (SNOW-568). Without this the run
    // gets most of the way through, starts collecting QuotaExceededErrors
    // from cache.put, and the user waits out a long download to be told it
    // failed.
    if (!(await deps.fitsQuota(estimateMb))) {
      await log.exit(areaId, 'plan', 'quota');
      paint('error');
      deps.revealError('quota');
      return;
    }

    // SNOW-645: the picker's basemap key, captured at run start so a
    // mid-download basemap switch still records the basemap that was
    // actually fetched. Display-only — see activeBasemapKey's header
    // comment — so an unresolved key (null) never aborts the run the way a
    // missing source list does; it just means the record below stays keyless.
    const basemapKey = deps.basemapKey();
    // No tile sources (style still settling) means no tiles to warm, and a
    // feeds-only run must never paint 'done' — the area would not in fact
    // be available offline. SNOW-568: reads as a failed download so the
    // user knows to retry (by which point the style will have settled),
    // rather than silently reverting.
    if (!core || !tileSources) {
      await log.exit(areaId, 'plan', 'no-sources');
      paint('error');
      deps.revealError(null);
      return;
    }

    // SNOW-586: refuse a run that no eviction could ever make fit BEFORE
    // spending a fetch on the blob — same "cost a click, not a whole run"
    // reasoning as the quota pre-flight above. The plan's eviction half is
    // acted on below, once nothing is left that can abort the run.
    const budgetPlan = await deps.planBudget(areaId, estimateMb);
    if (budgetPlan && budgetPlan.impossible) {
      await log.exit(areaId, 'plan', 'budget');
      paint('error');
      deps.revealError('budget');
      return;
    }

    let blob;
    try {
      blob = await loadBlob();
    } catch (err) {
      // This never got as far as a warm-cache attempt, but from the user's
      // side a click that quietly returns to idle is the same silent
      // failure SNOW-568 exists to remove — the download they asked for did
      // not happen.
      //
      // SNOW-1582: and the error is kept, on the run's log, rather than
      // dropped here — "region-basemap-tiles 503" or a TypeError is the
      // whole answer to why this download failed.
      await log.exit(areaId, 'plan', 'blob-failed', err);
      paint('error');
      deps.revealError(null);
      return;
    }

    // Last step that can abort, and the only destructive one — see the
    // ordering note in the module header.
    if (budgetPlan && budgetPlan.evict.length > 0) {
      const evictAreas = budgetPlan.evict
        .map((id) => budgetPlan.areasById.get(id))
        .filter(Boolean);
      const proceed = await deps.confirmEviction(evictAreas);
      if (!proceed) {
        // SNOW-1582: the user said no — a cancel, not a failure.
        await log.stage(areaId, 'plan', { planned: 1, ok: 1, reason: 'eviction-declined' });
        await log.end(areaId, 'cancelled');
        paint(deps.isOnline() ? 'idle' : 'offline');
        return;
      }
      await deps.evict(budgetPlan.evict);
    }

    // SNOW-871: `beforeWarm` can now REFUSE the run, by resolving exactly
    // `false`. The region control asks the user before replacing the copy
    // of this area they already hold under a different basemap, and a "no"
    // there has to stop the run rather than merely skip a step. Handled
    // identically to a declined eviction above — repaint to rest and
    // return, writing nothing.
    //
    // `=== false`, not falsy: `beforeWarm` has always been a void hook and
    // the custom-area control's implementations return `undefined`, which
    // must keep meaning "carry on".
    if (beforeWarm) {
      const proceed = await beforeWarm(blob, areaId, tileSources);
      if (proceed === false) {
        await log.stage(areaId, 'plan', { planned: 1, ok: 1, reason: 'replace-declined' });
        await log.end(areaId, 'cancelled');
        paint(deps.isOnline() ? 'idle' : 'offline');
        return;
      }
    }
    // SNOW-1582: the pre-flights passed and the tile list is in hand.
    await log.stage(areaId, 'plan', { planned: 1, ok: 1 });

    // Tile-grid rework: the tile list comes from the grid plan, not
    // `rangesToTileURLs` — same URLs, but ordered cell by cell so the
    // on-map grid fills in one square at a time rather than sweeping the
    // whole area once per zoom level. A plan is only ever null for a blob
    // with no ranges, which `rangesToTileURLs` would answer with an empty
    // list anyway.
    const gridPlan = core.tileGridPlan(tileSources, blob);
    // SNOW-1583: `{url, part}` pairs from `assembleBasemapDownloadFeedURLs`;
    // a bare list (an older deps bundle) is counted to the map.
    const feedEntries = entriesOf(deps.feedUrls(), 'map');
    const feedUrls = feedEntries.map((entry) => entry.url);

    // SNOW-1072: the terrain-class tiles the terrain filter — and since
    // SNOW-1073 the slope layer — paints from, over the same ground as the
    // basemap tiles. Derived from the BLOB, so unlike `feedUrls` they cannot
    // be resolved before the blob has loaded — hence a dep taking it as an
    // argument. SNOW-1728: the steepest-ground-within-40-m tiles come in
    // the same list.
    //
    // Appended AFTER the grid plan's own URLs, never before: `progressGrid`
    // is given the offset at which tile URLs start, so anything inserted
    // between the two would shift every tile off its cell. Landing them at
    // the end costs only that the on-map grid finishes filling slightly
    // before the run itself settles.
    //
    // Never stored in the record: the probe derives them again from the
    // area's ground and its `terrain` flag (`areaTerrainClassTileUrls`).
    // An OPT-IN, so nothing is asked of the deps bundle unless the run
    // carries `terrain`.
    const terrainUrls =
      terrain && typeof deps.terrainClassUrls === 'function' ? deps.terrainClassUrls(blob) : [];

    // SNOW-1453: the elevation tiles the 3D map draws its terrain from,
    // after the class tiles and on the same opt-in. Never stored in the
    // record either; what is stored is the template they came from
    // (`elevation`, below), which is how the 3D view knows, without
    // probing the cache, that it may be drawn here offline. Empty where
    // the page has no 3D view, and then nothing is stamped.
    // SNOW-1453 review: on the run's own basemap, which must be the one 3D
    // is drawn on; an area on any other pins none and stamps nothing.
    const elevationUrls =
      terrain && typeof deps.elevationUrls === 'function'
        ? deps.elevationUrls(blob, basemapKey)
        : [];
    const elevation =
      elevationUrls.length > 0 && typeof deps.elevationTemplate === 'function'
        ? deps.elevationTemplate() || ''
        : '';

    // SNOW-924: the bulletin pages and weather sheets inside the area's
    // boundary — the perishable half of a download, where everything above
    // is the permanent half. Takes the blob for the same reason
    // `terrainClassUrls` does: the area's ground is what it resolves against.
    //
    // AWAITED, unlike every other url source here, because its first act is
    // to cache the four overlay feeds and the weather sheets it returns are
    // derived from the feed it just fetched. That ordering is the whole
    // reason it is one member rather than two.
    //
    // FIRST in the list, not last like the class tiles. SNOW-692 put its
    // slope tiles at the end because the grid's offset was `feedUrls.length` and
    // anything inserted ahead of the tiles would shift every one of them
    // off its cell — but the offset is a PARAMETER, so the fix is to widen
    // it rather than to reorder around it. Content going first is worth
    // that: it is the cheap half, and on the connection this feature exists
    // for the run may not reach the end of the list.
    //
    // A deps bundle without the member (an older shell mid-rollout) yields
    // `[]` — the pre-ticket behaviour, tiles and nothing else.
    //
    // SNOW-932: `contentUrls` may answer with a bare array or with
    // `{urls, short}` — the pair, which carries the one fact a tally over
    // the list cannot hold: that the list itself was assembled short (see
    // `assembleAreaContentURLs`). Both shapes are accepted rather than the
    // new one alone, because this runner is loaded from the cached shell
    // and a device mid-rollout can be pairing a NEW runner with an OLD
    // deps bundle. An array normalises to `short: false`, which is exactly
    // the pre-ticket behaviour.
    // SNOW-1582: the content plan's own stage. Its requests (the area's
    // content, items and tours) report each failure to the log themselves.
    if (typeof deps.contentUrls === 'function') log.open(areaId, 'content-plan');
    const contentReply =
      typeof deps.contentUrls === 'function'
        ? (await deps.contentUrls(blob, { terrain: terrain })) || []
        : [];
    // SNOW-1583: the plan's `{url, part}` pairs where it names them; a bare
    // list (an older deps bundle) is counted to the bulletin.
    const contentEntries = Array.isArray(contentReply)
      ? entriesOf(contentReply, 'bulletin')
      : entriesOf(contentReply.entries || contentReply.urls, 'bulletin');
    const contentUrls = contentEntries.map((entry) => entry.url);
    const contentShort = Array.isArray(contentReply) ? false : !!contentReply.short;
    // SNOW-1583: what the plan counted itself — the overlay feeds it
    // fetched, and one failure for each part a failed planning request
    // would have fed — with the kinds of those failures.
    const contentCounts = Array.isArray(contentReply) ? null : contentReply.counts || null;
    const contentKinds =
      !Array.isArray(contentReply) && Array.isArray(contentReply.kinds) ? contentReply.kinds : [];
    // SNOW-1308: the reader's own things the plan expected, by name, for
    // the caller to stamp onto the record it writes — so an area fresh
    // from its first download names them on `/offline/` as one synced
    // later does. Null from a bare array or a signed-out plan.
    const contentItems = Array.isArray(contentReply) ? null : contentReply.items || null;
    if (typeof deps.contentUrls === 'function') {
      await log.stage(areaId, 'content-plan', {
        planned: contentUrls.length,
        ok: contentUrls.length,
        reason: contentShort ? 'short' : null,
      });
    }
    // SNOW-1583: the Swisstopo map, saved beside another map that draws
    // the area, is its own part (`swiss`): a missing Swiss map is not the
    // map. Any other extra map draws part of the area, so it is the map.
    const swissKey = core.ELEVATION_BASEMAP_KEY || 'swisstopo_winter';
    const extraEntries = extraBasemaps.flatMap((entry) =>
      entriesOf(
        [
          ...(Array.isArray(entry.renderDeps) ? entry.renderDeps : []),
          ...core.rangesToTileURLs(entry.tileSources, blob),
        ],
        entry.key === swissKey ? 'swiss' : 'map',
      ),
    );
    // SNOW-1473: the Winter map's part past the border — the OSM
    // documents and tiles, the relief tiles and the contour tiles — is the
    // map, after the other maps' so the grid's offset still holds.
    // SNOW-1473: what this run knew of the part past the border.
    const beyondStamp = typeof deps.beyondStamp === 'function' ? deps.beyondStamp() || null : null;
    const beyondUrls =
      beyond && typeof core.beyondAreaUrls === 'function'
        ? core.beyondAreaUrls(
            beyond,
            blob,
            typeof deps.beyondExtent === 'function' ? deps.beyondExtent() : null,
            core.BEYOND_GATE,
          )
        : null;
    const beyondEntries = beyondUrls
      ? entriesOf(
          [
            ...beyondUrls.deps,
            ...beyondUrls.osm,
            ...beyondUrls.relief.map((entry) => entry.url),
            ...beyondUrls.contours,
          ],
          'map',
        )
      : [];
    // SNOW-1583: what each posted url is part of, in the order posted —
    // the part array `settled` indices and the worker's failures are
    // counted against.
    const head = [
      ...contentEntries,
      ...feedEntries,
      ...entriesOf(gridPlan ? gridPlan.urls : [], 'map'),
    ];
    const tail = [
      // SNOW-1478: the other maps' tiles and documents, after the grid's
      // own tiles so the grid's offset still holds.
      ...extraEntries,
      ...beyondEntries,
      ...entriesOf(terrainUrls, 'terrain'),
      ...entriesOf(elevationUrls, 'terrain'),
    ];
    // SNOW-1473: a relief tile is often a contour tile too, and a 3D
    // elevation tile, so the tail is posted once per url, the first part
    // kept. Only the tail: the grid's offset is counted over the head.
    const posted = new Set(beyond ? head.map((entry) => entry.url) : []);
    const entries = [
      ...head,
      ...(beyond
        ? tail.filter((entry) => {
            if (posted.has(entry.url)) return false;
            posted.add(entry.url);
            return true;
          })
        : tail),
    ];
    const urls = entries.map((entry) => entry.url);
    // SNOW-1473: each relief tile's second source, and the contour tiles
    // whose 204 or 404 is the answer the contour worker reads.
    const fallbacks = {};
    if (beyondUrls) beyondUrls.relief.forEach((entry) => (fallbacks[entry.url] = entry.fallback));

    // SNOW-569: the area's tiles are drawn as an empty grid that fills in
    // as they land. SNOW-924 widened the offset to cover the content that
    // now precedes the feeds; the grid only ever needed to know where the
    // TILES start.
    const progressFill = deps.progressGrid(gridPlan, contentUrls.length + feedUrls.length);

    // SNOW-632: `bytes` — the run's on-disk total so far — rides along as
    // a fourth argument from `deps.warmCache`'s `onProgress` and is passed
    // straight through to `paint` as ITS third argument, so a caller can
    // show a live MB readout alongside the percentage. `progressFill`
    // stays on the original three-argument shape — it fills tiles, which
    // have nothing to do with bytes.
    // SNOW-924: how much of the CONTENT half landed, tallied here because
    // this is the only place it can be known. `warm-cache-done` reports one
    // `ok`/`failed` pair for the whole posted list, so a caller reading it
    // cannot tell a missing bulletin from a missing tile — and both
    // `contentAt` and the `partial` roundel state turn on exactly that
    // distinction. `settled` carries indices into the list, and content
    // occupies its first `contentUrls.length` slots, so the split is a
    // comparison rather than a second source of truth.
    let contentOk = 0;
    // SNOW-1583: every index the worker said landed, for a run that stops
    // part way, whose failures alone cannot say what landed.
    const landed = new Set();
    const onProgress = (done, total, settled, bytes) => {
      const pct = total > 0 ? Math.round((done / total) * 100) : 0;
      paint('busy', pct, bytes);
      for (const index of settled || []) {
        if (index < contentUrls.length) contentOk += 1;
        landed.add(index);
      }
      progressFill.update(done, total, settled);
    };

    // SNOW-844: the render dependencies this run is fetching — the style
    // document, the sprite and each vector source's TileJSON, all of them
    // already inside `feedUrls` above. Resolved HERE, once, and handed to
    // `finish` for the record, for the same reason `tileSources` is: a
    // basemap switched mid-download would otherwise have the record name
    // documents this run never fetched. A `deps` bundle without the member
    // (an older shell mid-rollout) yields `[]`, which every reader treats
    // as "unknown" rather than "complete".
    //
    // SNOW-1072: the terrain-class tiles are deliberately NOT recorded here,
    // though they ARE checked. They are derivable from what the record
    // already holds — a region's own `z`, or a custom area's `bbox` + `band`,
    // and the `terrain` flag (passed to `finish` below) — plus page-level
    // constants (the template, the tileset's rectangle and its zoom band),
    // so storing them would be record carrying no information the probe
    // cannot recompute. `areaTerrainClassTileUrls` in
    // map_basemap_downloads.js derives the list instead, as SNOW-692's
    // `areaSlopeTileUrls` did for the swisstopo raster SNOW-1073 removed.
    const renderDeps = typeof deps.renderDeps === 'function' ? deps.renderDeps() : [];

    // SNOW-742: `glyphPrefix` lets the worker promote this style's
    // already-cached glyph entries into the pinned bucket once the tiles are
    // down, so the area keeps its labels when the passive cache trims its own
    // copies. Optional — a deps object without it (or a style with no
    // `glyphs`) simply skips the promotion.
    //
    // SNOW-871: resolved HERE rather than at the `warmCache` call below,
    // alongside `renderDeps` and for the same reason — it now goes to
    // `finish` too, so a caller can RECORD which glyph prefix the run
    // promoted under, and a basemap switched mid-download must not make
    // the recorded prefix disagree with the entries actually promoted.
    const glyphPrefix = typeof deps.glyphPrefix === 'function' ? deps.glyphPrefix() : '';

    const settle = (result, counted) =>
      finish(result, blob, {
        core,
        // SNOW-1583: the run counted part by part (`map`, `swiss`,
        // `terrain`, `boundaries`, `bulletin`, …), the base layer's top-up
        // in `base`, and whether a retry can mend what failed. A caller
        // reads them through `core.areaOutcome`.
        parts: counted.parts,
        retryable: counted.retryable,
        // SNOW-1583 review: the urls that failed for good (`countParts`).
        gone: counted.gone || [],
        progressFill,
        tileSources,
        basemapKey,
        renderDeps,
        glyphPrefix,
        // SNOW-1478: every map this run saved, primary first, as a record's
        // `basemaps` list stores them. SNOW-1473: the primary carries the
        // part past the border this run saved.
        basemaps: [
          {
            key: basemapKey || null,
            template: tileSources,
            deps: renderDeps,
            ...(beyondUrls ? { beyond: storedBeyond(beyond, beyondUrls, result) } : {}),
            ...(beyondStamp ? { beyondChecked: beyondStamp } : {}),
          },
          ...extraBasemaps.map((entry) => ({
            key: entry.key || null,
            template: entry.tileSources,
            deps: Array.isArray(entry.renderDeps) ? entry.renderDeps : [],
          })),
        ],
        // SNOW-1072: whether this run included terrain data — the flag a
        // caller records, never the URLs it implied.
        terrain,
        // SNOW-1453: the template this run's elevation tiles were built
        // from, `''` when it pinned none. A caller stamps it on the record
        // of a run that succeeded, and only then: a success means every
        // url in the list landed, the elevation tiles among them.
        elevation,
        // SNOW-924: `{ok, total}` for the content half alone. `total === 0`
        // means this run had no content to fetch — an older deps bundle, or
        // an area whose boundary contains nothing — which a caller must read
        // as "nothing to say" rather than as a failure to record.
        //
        // SNOW-932: plus `short`, which says the LIST was incomplete rather
        // than that fetching it was. A run can post every url it was given
        // and still have fallen short, because a country's regions never
        // arrived to be listed; `ok === total` cannot see that, so it
        // travels beside the tally. SNOW-1583: what a caller decides
        // from is `parts`; the tally stays for the record's content stamp.
        content: {
          ok: contentOk,
          total: contentUrls.length,
          short: contentShort,
          items: contentItems,
        },
      });

    // SNOW-521: `pinned: true` routes the basemap-origin writes into a
    // dedicated pinned bucket, exempt from the passive browsing LRU trim —
    // a deliberate download can't be evicted by casual panning elsewhere.
    // SNOW-586: `areaId` selects WHICH bucket, so one area can never
    // perforate (or be perforated by) another.
    /**
     * SNOW-1583: the run's parts — the warm's, the plan's own counts and,
     * once the map has landed whole, the base layer's top-up in `base` —
     * then `finish`.
     *
     * @param {Object|null} result
     * @param {Object} held The run's hold, for the base layer's stage.
     * @returns {Promise<void>}
     */
    const countAndSettle = async (result, held) => {
      const counted = countParts(entries, landed, result);
      addCounts(counted.parts, contentCounts);
      const kinds = [...counted.kinds, ...contentKinds];
      const mapWhole =
        !!result && !result.cancelled && !!counted.parts.map && counted.parts.map.failed === 0;
      const base = mapWhole
        ? await topUpBaseLayer(deps, held, beyondUrls ? storedBeyond(beyond, beyondUrls, result) : null)
        : null;
      held.release();
      if (base) {
        addCounts(counted.parts, { base: base });
        kinds.push(...base.kinds);
      } else if (!mapWhole && typeof deps.baseLayer === 'function') {
        // SNOW-1583 review: a map that did not land skips the top-up, so
        // the base layer is unchecked, not whole. One failure says so,
        // and stays until a top-up is actually run (a sync on this map).
        addCounts(counted.parts, { base: { ok: 0, failed: 1 } });
      }
      const retryable =
        core && typeof core.retryableFrom === 'function'
          ? core.retryableFrom(kinds)
          : kinds.some((kind) => kind === 'connection' || kind === 'server' || kind === 'stopped');
      return settle(result, { parts: counted.parts, retryable: retryable, gone: counted.gone });
    };

    log.open(areaId, 'warm');
    const warming = deps.warmCache(urls, {
      pinned: true,
      areaId,
      onProgress,
      glyphPrefix,
      ...(beyondUrls ? { fallbacks: fallbacks, storeEmpty: beyondUrls.contours } : {}),
    });
    // SNOW-1582: held before `settle` can end the run, so the base
    // layer's stage lands on this run and no other. SNOW-1583: the top-up
    // now runs before `finish`, so its stage lands inside the run anyway;
    // the hold stays the one writer of it.
    const held = holdRun(log, areaId);
    if (warming) {
      warming
        .then(
          async (result) => {
            await warmStage(log, areaId, urls.length, result);
            return result;
          },
          async () => {
            await log.exit(areaId, 'warm', 'no-worker');
            return null;
          },
        )
        .then((result) => countAndSettle(result, held))
        .catch(() => {
          // A throw while counting or inside `finish` must still settle
          // the run, or its control stays painted busy.
          held.release();
          return settle(null, { parts: {}, retryable: false, gone: [] });
        });
    } else {
      // No active worker at all — nothing ran and nothing was cached.
      log.exit(areaId, 'warm', 'no-worker');
      countAndSettle(null, held);
    }
  }

  /**
   * SNOW-1473: the part past the border as a record stores it — the
   * resolved part, with the cells whose relief came from the second source
   * (`result.fellBack`, by primary url).
   *
   * @param {Object} beyond The resolved part.
   * @param {{relief: Array<{url: string, cell: string}>}} planned
   *   `core.beyondAreaUrls`'s answer for the run.
   * @param {Object|null} result The worker's report.
   * @returns {Object}
   */
  function storedBeyond(beyond, planned, result) {
    const fell = new Set(result && Array.isArray(result.fellBack) ? result.fellBack : []);
    const relief = beyond.relief || {};
    const overview = beyond.overview || {};
    return {
      osm: {
        template: beyond.osm.template,
        deps: Array.isArray(beyond.osm.deps) ? beyond.osm.deps : [],
      },
      relief: {
        primary: relief.primary,
        fallback: relief.fallback,
        fallbackCells: planned.relief.filter((entry) => fell.has(entry.url)).map((entry) => entry.cell),
      },
      contours: !!beyond.contours,
      overview: { osmBand: overview.osmBand, reliefBand: overview.reliefBand },
    };
  }

  /**
   * SNOW-1582: end a run's `warm` stage with the worker's report — its
   * counts and its WHOLE failure list (`warm.done` carries every failure;
   * only the debug trace is sampled). A null report is a worker that never
   * answered, which ends the run.
   *
   * @param {Object} log
   * @param {string} areaId
   * @param {number} planned
   * @param {Object|null} result
   * @returns {Promise<void>}
   */
  async function warmStage(log, areaId, planned, result) {
    if (!result) {
      await log.exit(areaId, 'warm', 'no-worker');
      return;
    }
    await log.stage(areaId, 'warm', {
      planned: planned,
      ok: Number(result.ok) || 0,
      failed: Number(result.failed) || 0,
      reason: result.cancelled ? 'cancelled' : result.reason || null,
      failures: Array.isArray(result.failures) ? result.failures : [],
    });
  }

  /**
   * Warm this basemap's shared base layer, after the area it accompanies
   * (SNOW-856).
   *
   * The base layer is the shallow-zoom tiles every area on the device reads once
   * the camera is zoomed out past a download's z10 floor. It belongs to
   * the BASEMAP, not to any area, so it lives in its own pinned bucket and
   * is topped up by whichever download happens to run — the first one pays
   * for it and every one after finds it already there.
   *
   * After the area, not before: ahead of it, the first download on a device
   * would spend several megabytes before the region the user actually
   * clicked started arriving.
   *
   * SNOW-1583: and before `finish`, its result counted in the area's `map`.
   * The map is zoom 4 to 18, and below z10 it is this layer, so an area
   * whose base layer half-landed does not draw offline at every zoom and is
   * not a whole download. It used to run after `finish`, best-effort and
   * uncounted, so such an area read green. A top-up that throws, or a
   * bundle without the members, still counts nothing: there is no reading
   * to count, and the next download or sync tops up what is missing
   * (`baseLayer()` resolves only the MISSING urls).
   *
   * The caller runs it only once the area's own map landed whole: a run
   * that fell short almost always means offline, cancelled or out of
   * quota, and none of those is improved by asking for eight more
   * megabytes.
   *
   * @param {Object} deps The same bundle ``run`` takes. ``baseLayer`` and
   *   ``finishBaseLayer`` are both OPTIONAL — a bundle without them (an
   *   older shell mid-rollout, or a test fake) simply does nothing here.
   * @param {{open: function(string): void,
   *   stage: function(string, Object=): Promise<void>, release: function(): void}} [held]
   *   SNOW-1582: the area run's hold (`holdRun`), which takes the
   *   `base-layer` stage. The caller releases it.
   * SNOW-1473: `beyond`, the part past the border the run just stored,
   * tops up its overview too (`deps.beyondBaseLayer`) into its own bucket,
   * counted with the base layer: below z10 past the border, it is the map.
   * The two are one `base-layer` stage on the run log, their counts summed,
   * since the log names a stage by its kind and the overview is one.
   *
   * @returns {Promise<{ok: number, failed: number, kinds: string[]}|null>}
   *   What the top-up fetched, or null when it fetched nothing.
   */
  async function topUpBaseLayer(deps, held, beyond) {
    const log = held || NO_HOLD;
    const stage = { opened: false, ran: false, planned: 0, ok: 0, failed: 0, reason: null, failures: [] };
    const openOnce = () => {
      if (stage.opened) return;
      stage.opened = true;
      log.open('base-layer');
    };
    const swiss =
      typeof deps.baseLayer === 'function'
        ? await topUpOneBaseLayer(deps, () => deps.baseLayer(), openOnce, stage)
        : null;
    const past =
      beyond && typeof deps.beyondBaseLayer === 'function'
        ? await topUpOneBaseLayer(deps, () => deps.beyondBaseLayer(beyond), openOnce, stage)
        : null;
    if (stage.ran) {
      await log.stage('base-layer', {
        planned: stage.planned,
        ok: stage.ok,
        failed: stage.failed,
        reason: stage.reason,
        failures: stage.failures,
      });
    }
    if (!past) return swiss;
    if (!swiss) return past;
    return { ok: swiss.ok + past.ok, failed: swiss.failed + past.failed, kinds: [...swiss.kinds, ...past.kinds] };
  }

  /**
   * One base layer's top-up — `topUpBaseLayer`'s body, for the base layer
   * `plan()` resolves.
   *
   * @param {Object} deps
   * @param {function(): Promise<Object|null>} plan
   * @param {function(): void} openStage Opens the run log's `base-layer`
   *   stage, once for every top-up of the run.
   * @param {{ran: boolean, planned: number, ok: number, failed: number,
   *   reason: (string|null), failures: Object[]}} stage The stage's counts,
   *   summed here and written by `topUpBaseLayer`.
   * @returns {Promise<{ok: number, failed: number, kinds: string[]}|null>}
   */
  async function topUpOneBaseLayer(deps, plan, openStage, stage) {
    try {
      const layer = await plan();
      // No plan is a style whose bounds do not meet the map's own extent;
      // no urls is the common case — the base layer is already complete.
      if (!layer || !Array.isArray(layer.urls)) return null;
      if (layer.urls.length === 0) {
        // SNOW-1473: which its record is told, so a complete overview is
        // never priced again.
        if (typeof deps.finishBaseLayer === 'function') await deps.finishBaseLayer(null, layer);
        return null;
      }
      // SNOW-929: `glyphPrefix`, resolved exactly as `run` resolves it
      // above. There are TWO paths that warm a base-layer bucket — this
      // one, after an area download, and `warmBaseLayerWideBand` when a
      // basemap is first shown — and they must leave the same contents
      // behind. Without this the bucket's glyphs depended on which path
      // happened to fill it: the plan enumerates the fixed `GLYPH_RANGES`,
      // and only the prefix lets the worker also PROMOTE the ranges
      // ordinary browsing already cached (`sw.js`'s `_promoteGlyphs`).
      // SNOW-929 is where the two paths were made to agree; a third one
      // has to pass it too.
      const glyphPrefix = typeof deps.glyphPrefix === 'function' ? deps.glyphPrefix() : '';
      openStage();
      const warming = deps.warmCache(layer.urls, {
        pinned: true,
        areaId: layer.areaId,
        glyphPrefix,
        // SNOW-1473: the overview past the border's relief tiles.
        ...(layer.fallbacks ? { fallbacks: layer.fallbacks } : {}),
      });
      if (!warming) return null;
      const baseResult = await warming;
      if (baseResult) {
        stage.ran = true;
        stage.planned += layer.urls.length;
        stage.ok += Number(baseResult.ok) || 0;
        stage.failed += Number(baseResult.failed) || 0;
        stage.reason = stage.reason || baseResult.reason || null;
        if (Array.isArray(baseResult.failures)) stage.failures.push(...baseResult.failures);
      }
      if (typeof deps.finishBaseLayer === 'function') {
        await deps.finishBaseLayer(baseResult, layer);
      }
      // A cancelled top-up (the run's Cancel, or going offline) has not
      // checked the base layer, which is not the same as it failing:
      // counting every url as failed would mark a whole map unusable.
      if (!baseResult || baseResult.cancelled) return null;
      const counted = countParts(entriesOf(layer.urls, 'map'), new Set(), baseResult);
      const map = counted.parts.map || { ok: 0, failed: 0 };
      return { ok: map.ok, failed: map.failed, kinds: counted.kinds };
    } catch (_err) {
      // No reading to count — see the docstring. The next download or
      // sync retries whatever this attempt left missing.
      return null;
    }
  }

  /**
   * Refetch an already-downloaded area's MISSING render dependencies into
   * its own pinned bucket (SNOW-844).
   *
   * Deliberately not a call to `run` above, and this is the whole design
   * of it. `run`'s pre-flight — quota estimate, budget plan, and above all
   * the eviction confirm that DESTROYS another area's bucket — exists to
   * guard a download of several hundred tiles priced in megabytes. A
   * repair is a handful of small JSON and PNG documents; putting it
   * through that sequence could ask the user to delete a whole downloaded
   * region to make room for a sprite, which is a worse outcome than the
   * fault being repaired. So this is the short path: paint busy, warm the
   * missing URLs into the area's own bucket, hand the result back.
   *
   * It is also why `beforeWarm` has no counterpart here. Nothing about a
   * repair invalidates the bucket's existing contents — the tiles it is
   * completing are the ones already in it.
   *
   * @param {{
   *   clearError: function(): void,
   *   revealError: function(string|null): void,
   *   warmCache: function(string[], Object): (Promise<Object>|null),
   * }} deps The same `map.js` bundle `run` takes; a repair needs three of
   *   its members and reads no others.
   * @param {{
   *   areaId: string,
   *   urls: string[],
   *   paint: function(string, number=, number=, {done: number, total: number}=): void,
   *   finish: function(Object|null, Object): Promise<void>,
   * }} options
   *   `areaId` — the pinned bucket to write into. The area's OWN bucket,
   *     never a new one: a repair completes a download, it does not make a
   *     second copy of it.
   *   `urls` — the missing documents, and only those
   *     (`pwaBasemapDownloadCore.missingRenderDependencies`). Warming the
   *     whole dependency list instead would refetch what is already there.
   *   `paint` — the caller's roundel/row painter, same contract as `run`'s,
   *     plus (SNOW-1487) a fourth argument while busy: `{done, total}`,
   *     the urls settled and the urls posted.
   *   `finish` — called as `(result, {core, parts, retryable})` once the
   *     warm settles, and on every early return too, with a `null` result.
   *     SNOW-1583: `parts` counts the urls to `options.part` (the map by
   *     default), or to each pair's own part.
   *   `fallbacks` / `storeEmpty` — SNOW-1473: optional, passed to the
   *     worker as `run` passes them; `finish`'s extras carry `fellBack`.
   * @returns {Promise<void>} Resolves once the repair has been DISPATCHED,
   *   matching `run`.
   */
  async function repair(deps, options) {
    const { areaId, urls, paint, finish } = options;
    // SNOW-1583: `{url, part}` pairs or bare urls, counted to `options.part`
    // (the map by default: a repair's documents are what the map draws
    // with).
    const repairEntries = entriesOf(urls, options.part || 'map');
    const list = repairEntries.map((entry) => entry.url);
    // SNOW-1582: a repair's log is one `warm` stage, in the run its caller
    // began (a Retry, or the Sync this repair is part of).
    const log = runLogFor(deps);

    deps.clearError();
    // Claimed synchronously, before any await, for the same re-entrancy
    // reason `run` claims it: a second tap must find the control busy.
    paint('busy', 0);

    const core = deps.core ? deps.core() : self.pwaBasemapDownloadCore;

    // Nothing to fetch is not a success. It means the caller asked for a
    // repair it could not describe, and painting 'done' would claim the
    // area renders when nothing was done about it.
    if (list.length === 0) {
      await log.exit(areaId, 'plan', 'no-sources');
      paint('error');
      deps.revealError(null);
      // `finish` is called on EVERY path, including this one — a caller
      // that awaits the outcome (the Manage downloads sheet) must never be
      // left holding a promise nothing resolves.
      await finish(null, { core: core, parts: {}, retryable: false });
      return;
    }

    // SNOW-1487: the counts ride along as a fourth argument, so a caller
    // can say "212 of 528" where a percentage alone says nothing about
    // how much is left. Callers that read three arguments are unaffected.
    const landed = new Set();
    const onProgress = (done, total, settled, bytes) => {
      const pct = total > 0 ? Math.round((done / total) * 100) : 0;
      for (const index of settled || []) landed.add(index);
      paint('busy', pct, bytes, { done: done, total: total });
    };

    // `pinned: true` + `areaId` put the documents in the SAME bucket the
    // area's tiles live in, so an eviction of that area still takes the
    // whole of it and a repair can never strand documents behind.
    //
    // No `glyphPrefix`: glyph promotion is not a render dependency this
    // ticket checks or repairs — see `missingRenderDependencies`'s
    // docstring and SNOW-847.
    log.open(areaId, 'warm');
    // SNOW-1473: a second source per url, and the empty answers to keep,
    // as a run passes them for the part past the border.
    const warming = deps.warmCache(list, {
      pinned: true,
      areaId,
      onProgress,
      ...(options.fallbacks ? { fallbacks: options.fallbacks } : {}),
      ...(options.storeEmpty ? { storeEmpty: options.storeEmpty } : {}),
    });
    // SNOW-1583: and the repair counted part by part, as a run is.
    const settle = (result) => {
      const counted = countParts(repairEntries, landed, result, options.part || 'map');
      const retryable =
        core && typeof core.retryableFrom === 'function'
          ? core.retryableFrom(counted.kinds)
          : counted.kinds.length > 0;
      return finish(result, {
        core,
        parts: counted.parts,
        retryable: retryable,
        gone: counted.gone,
        // SNOW-1473: the urls answered from their second source.
        fellBack: result && Array.isArray(result.fellBack) ? result.fellBack : [],
      });
    };
    // A repair may run inside another run's log entry (a Sync's), which
    // it does not own: a missing worker is a failed `warm` stage here,
    // never an exit, which would end the owner's run part-way.
    const noWorker = () =>
      log.stage(areaId, 'warm', {
        planned: list.length,
        ok: 0,
        failed: list.length,
        reason: 'no-worker',
      });
    if (warming) {
      warming
        .then(
          async (result) => {
            if (result) await warmStage(log, areaId, list.length, result);
            else await noWorker();
            return result;
          },
          async () => {
            await noWorker();
            return null;
          },
        )
        .then(settle);
    } else {
      // No active worker at all — nothing ran and nothing was cached.
      noWorker();
      settle(null);
    }
  }

  self.pwaBasemapDownloadRunner = { run: run, repair: repair };
}());
