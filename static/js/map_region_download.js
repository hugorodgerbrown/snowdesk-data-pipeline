/*
 * static/js/map_region_download.js — the per-region "Download basemap"
 * control in the season-ribbon header.
 *
 * SNOW-610, step 3: extracted verbatim from map.js. One of the two
 * download controls the SNOW-606 review found duplicating each other —
 * "two download-control IIFEs with five parallel members each". Their
 * shared run had already been lifted into `basemap_download_runner.js`
 * (SNOW-611); putting the two callers in separate files is what makes any
 * remaining parallel member visible as one, rather than as two paragraphs
 * 600 lines apart in the same file.
 *
 * The other caller is static/js/map_custom_download.js. Everything both
 * need — `runPinnedDownload`, the pinned-cache probes, the byte budget,
 * the failure toasts, the progress grid — lives in
 * static/js/map_basemap_downloads.js, which both load after.
 *
 * LOAD ORDER: this IIFE runs at parse time and binds to DOM that
 * _season_ribbon.html renders, so it loads AFTER map.js — preserving the
 * execution order it had when it was the sixth IIFE in that file.
 */

// SNOW-521 final shape: a single "Download basemap" control for the
// focused MICRO region — replaces the viewport-anchored cacheNowInit
// (SNOW-492/493). An earlier iteration of this rework also had
// major/minor crumb icons; they were dropped because their own
// shallower detail floors made the sizes non-monotonic with containment
// (an L1 region could read smaller than an L2 it contains), which read
// as a bug.
//
// The control has moved twice since. SNOW-521 moved it out of the
// #region-readout chip into the bottom-right stack, beside the layers
// pill — the layers menu is the cache-state dashboard and this is the
// other control that writes to that cache. SNOW-522 moved it BACK into
// the #region-readout chip (public/partials/_season_ribbon.html), and
// handed the bottom-right slot to a second, distinct control — a
// user-framed custom-area download (mapCustomDownloadControlInit,
// below) — that this one does not need to know about; this IIFE finds
// #map-download-control by id wherever it currently renders and is
// otherwise unchanged by either move.
//
// Data source — no client-side tile enumeration. Region tile coverage
// is precomputed server-side (regions/services/basemap_tiles.py) and
// already sits on FEATURE_BY_REGION_ID[regionId].properties.download
// once regions.geojson has loaded (the same payload the choropleth
// itself needs), so showing the size is a pure in-memory lookup — no
// extra fetch until the user actually clicks Download.
//
// Show/size — the control becomes actionable whenever a region is focused
// (snowdesk:region-selected moves it from 'no-region' to an actionable
// state), independent of which overlay tiers (L1/L2) are toggled on.
// SNOW-642: it is always VISIBLE, holding the inert 'no-region' state until
// then. It used to be hidden until focus by the same CSS sibling rule as its
// neighbour, the since-removed view-bulletin roundel, which
// meant those two and the readout all disappeared together and the ribbon
// header collapsed to an empty row. 'no-region' also covers the rarer case
// of a focused region with no computed download summary
// (properties.download is null).
//
// State (no-region/idle/busy/done/disabled/offline/other-basemap/signin,
// data-download-state) — idle/done/other-basemap are
// derived from a real pinned-cache probe (every per-area bucket, unioned
// — SNOW-586) every time the icon is (re)shown, never a stored flag (the
// "layers menu is a live cache-state dashboard" invariant — see
// docs/offline-map.md); disabled is the
// server-flagged over_ceiling backstop. That probe needs the active
// basemap's tile template, which isn't resolvable while the style is
// still settling (the boot case) — so a probe that can't tell yet is
// re-run on the next MapLibre 'idle' rather than left reading idle
// (see _retryWhenStyleSettles).
//
// SNOW-645: 'other-basemap' — the region IS downloaded, just for a
// DIFFERENT basemap than the one on screen. Before this, switching
// basemap silently reverted an already-downloaded region's roundel to
// plain 'idle', indistinguishable from never having downloaded it at all
// — nothing was actually lost (the tiles and record both survive the
// switch untouched; a same-region RE-download is the only thing that ever
// replaces them, never a basemap change alone), but the control gave no
// way to tell that from data loss. `_probeDone` now reads the record's own
// `template`/`basemapKey` to tell the two apart, and only claims
// 'other-basemap' once it has verified the OTHER basemap's tiles are
// still actually on disk (a stale, evicted record falls through to plain
// 'idle', same as never downloaded). It is actionable, like 'idle': a tap
// downloads the region under the ACTIVE basemap, REPLACING the copy held
// for the other one — the bucket is keyed on region id alone, so both
// cannot live in it. SNOW-871: that replacement is CONFIRMED first
// (`beforeWarm`, below) and carried out afterwards
// (`_pruneReplacedBasemap`, called from `finish`), so declining leaves the
// existing copy alone and a failed run keeps it whole.
//
// SNOW-749: 'signin' — the visitor is signed out, so no download can
// START. It replaces every ACTIONABLE state
// ('idle', and 'other-basemap' with its "replace it with this basemap"
// invitation) and no other: 'done' still paints its green circle, because
// reading a region already on this device is not gated and never will be —
// working with no signal is the whole point of having downloaded it. The
// control stays visible and tappable, and the tap goes to sign-in.
//
// Click (idle/error/other-basemap) — fetches the region's full blob (incl. z tile
// ranges) from /api/region-basemap-tiles/, assembles the URL list
// (rangesToTileURLs + same-origin data feeds + active basemap style +
// sprites — mirrors SNOW-492/493's assembly, minus tile enumeration) and
// hands it to the SW's warm-cache handler with `pinned: true`, updating
// the roundel's live fill from onProgress. On completion the icon
// itself carries the outcome (green offline circle on a clean success,
// idle otherwise) — no toast.
(function mapDownloadControlInit() {
  const btn = document.getElementById('map-download-control');
  if (!btn) return;

  // SNOW-749: the sign-in gate's configuration, read off
  // #map-custom-download-control — the downloads roundel in the
  // bottom-right stack, NOT this control's own button. The two controls
  // start the same kind of work under the same gate, so one element
  // carries the wiring for both rather than the same six attributes being
  // rendered twice; both partials live inside
  // public/partials/_map_embed.html, so it is on the page whenever this
  // button is. A page missing it leaves every constant below falsy, which
  // is the ungated pre-SNOW-749 behaviour — the safe direction for a
  // rollout gate that has not been wired up.
  const DOWNLOADS_CONFIG_EL = document.getElementById('map-custom-download-control');
  const DOWNLOADS_CONFIG = DOWNLOADS_CONFIG_EL ? DOWNLOADS_CONFIG_EL.dataset : {};
  // Authentication is the whole gate. SNOW-749 briefly paired this with a
  // `downloadsSync` rollout-flag attribute, so the client could tell "the
  // gate is switched off" from "this visitor passes it"; the flag was
  // dropped before merge on query cost, and with it the only state that
  // made those two distinguishable.
  const DOWNLOADS_ELIGIBLE = DOWNLOADS_CONFIG.downloadsEligible === 'true';
  const DOWNLOADS_SIGNIN_URL = DOWNLOADS_CONFIG.signinUrl || '';
  // A page with no downloads surface leaves this false, which reads as
  // eligible and applies no gate. That is the safe direction: the gate is
  // a product decision belonging to the map, and a page that does not
  // render the map has no download for it to stop.
  const NEEDS_SIGNIN = !!DOWNLOADS_CONFIG_EL && !DOWNLOADS_ELIGIBLE;

  /**
   * SNOW-749: the state to paint where the control would otherwise be
   * ACTIONABLE — 'signin' for a gated, signed-out visitor, and the state
   * itself for everybody else.
   *
   * Only the actionable states are substituted. 'done', 'no-region',
   * 'disabled' and 'offline' pass through untouched, because reading what
   * is already downloaded is never gated: a signed-out user on a device
   * holding this region's tiles must still see the green circle that says
   * so. The gate is on STARTING a download, and nothing else.
   *
   * @param {string} state The state the probe arrived at.
   * @returns {string}
   */
  function gateState(state) {
    return NEEDS_SIGNIN ? 'signin' : state;
  }

  /**
   * Send the visitor to sign in.
   *
   * A plain navigation rather than a modal or an in-place panel: this
   * control lives in the ribbon header with no surface of its own to put
   * a CTA in, and the sign-in page returns the user to where they were.
   * With no URL configured this does nothing, which leaves the tap inert
   * rather than sending the visitor somewhere wrong.
   *
   * @returns {void}
   */
  function goToSignIn() {
    // SNOW-903: back to the map url as it is now, not as it was at load.
    if (DOWNLOADS_SIGNIN_URL) {
      const cta = window.snowdeskSigninCta;
      window.location.assign(cta && cta.withNext ? cta.withNext(DOWNLOADS_SIGNIN_URL) : DOWNLOADS_SIGNIN_URL);
    }
  }

  // SNOW-570: the regions the user has downloaded, in meta:app under
  // 'basemap.regions' as [{region_id, band, z, savedAt}] — SNOW-632 added
  // `template`, SNOW-645 `basemapKey`.
  //
  // SNOW-583 repurposes this record. It used to carry the region's `bbox`
  // (derived from its boundary geometry) so both the "Downloaded areas"
  // overlay and this control's own done-probe could recompute the
  // download's tile set client-side, cheaply, with no per-region fetch.
  // That recomputation assumed a region's download WAS its bbox rectangle
  // — true before this ticket, false after: a region's tiles are now
  // CLIPPED to its real boundary server-side
  // (apps.regions.services.basemap_tiles.build_region_blob), and the clip
  // depends on the boundary polygon in a way `bbox` alone can't
  // reconstruct. So the record now carries the run's actual `z` (the
  // blob's own tile ranges, whichever shape — rectangle or clipped row
  // spans) instead of `bbox`, and `_probeDone` below reads it back
  // directly rather than recomputing anything. SNOW-587 removed the
  // "Downloaded areas" overlay's per-region ring, the other consumer of
  // the old bbox shape — this record's only reader now is this control's
  // own done-probe.
  //
  // This is the record half only — it says the user asked for this region,
  // never that the tiles are still there. The probe still checks real
  // cache contents before claiming `done`, so an evicted download reads
  // `idle` again. That is exactly the split the custom area has always
  // had, where 'basemap.customAreas' records WHERE each frame was and the
  // done state is probed; the region download simply never had the first
  // half.
  const DOWNLOADED_REGIONS_KEY = 'basemap.regions';

  /**
   * SNOW-748: true when the app is actually using the network — the interface
   * is up AND no offline mode is in force.
   *
   * Reading ``navigator.onLine`` alone is what let this control offer (and
   * start) a download while the header symbol said the app was offline: the
   * user forces that mode precisely when they have a connection and do not
   * want it spent, so ``onLine`` stays true throughout. ``pwa_offline.js``
   * owns the answer and broadcasts a change as
   * ``snowdesk:connectivity-changed``, which is what re-renders this control.
   *
   * ``navigator.onLine`` remains the fallback for a page where that module
   * has not run — the same value this control read before.
   *
   * @returns {boolean}
   */
  function networkInUse() {
    const connectivity = window.pwaConnectivity;
    return connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  }

  /**
   * Record `regionId` as downloaded, replacing any earlier entry for it.
   *
   * Best-effort throughout: this runs inside a download's finish handler,
   * where a failed IndexedDB write must never surface as an error. The
   * cost of losing it is a missing record, not a wrong one — a fallback
   * fetch in `_probeDone` below still answers correctly, just over the
   * network instead of from IndexedDB.
   *
   * SNOW-632: `bytes` is this run's OWN reported total — from
   * `_warmCache`'s ``warm-cache-done`` reply — recorded outright, never
   * accumulated onto the previous record and never re-measured from the
   * bucket. A same-bbox, same-basemap RETRY re-fetches identical URLs into
   * the same bucket (`cache.put` OVERWRITES each key rather than adding to
   * it, so the bucket doesn't grow), so replacing the record with this
   * run's own figure already lands on the right answer without reading
   * the bucket at all. Re-measuring the bucket after every run (an earlier
   * version of this fix) looked more exact, but a live tile response
   * carries no `Content-Length` under the gzip encoding every browser
   * requests, so it measured 0 in production and silently fell back to
   * this same figure anyway — see
   * docs/decisions/per-area-pinned-basemap-caches.md for the curl
   * evidence.
   *
   * A basemap SWITCH at the same region used to need accumulation,
   * because the bucket is keyed on region id alone and a switch adds
   * genuinely new tiles (different URLs, different origin) to it — but
   * that arithmetic couldn't tell a switch apart from a retry, doubling
   * the recorded total on every repeat. `mapDownloadControlInit`'s
   * `handleClick` sidesteps the ambiguity instead of resolving it
   * numerically: a switch REPLACES the previous basemap's copy rather than
   * adding to it, so this run's own total is the bucket's whole total
   * again.
   *
   * SNOW-871: that replacement happens AFTER this write, not before it —
   * `finish` calls `_pruneReplacedBasemap` once the warm has succeeded,
   * where `beforeWarm` used to delete the whole bucket before the warm had
   * fetched anything. The figure recorded here is unaffected either way:
   * it is this run's own reported total, which is what the bucket holds
   * once the prune that follows has taken the old basemap's urls out of
   * it. In the window between the two — and permanently, if the prune
   * fails — the bucket holds more than the record claims, which is the
   * same direction of error the pre-SNOW-843 multi-source bug had and is
   * why the prune is not conditional on anything the user does.
   *
   * @param {string} regionId
   * @param {string[][]} tileSources The tile sources this run fetched
   *   (`basemap_download_runner.js`'s `run` resolves them once and hands
   *   them to both `beforeWarm` and `finish`'s `extras`) — stored so a
   *   LATER run can tell whether the bucket still matches the active
   *   basemap. SNOW-843: persisted under the record's existing `template`
   *   key, which now carries the whole source spec; a record written before
   *   that ticket holds a bare string there and still normalises through
   *   `pwaBasemapDownloadCore.tileSources`.
   * @param {Object | null} z The downloaded blob's own tile ranges
   *   (`blob.z` — rectangle or clipped row spans), or null when the run's
   *   blob carried none — in which case nothing is recorded, since an
   *   entry with no `z` could never be verified against the cache.
   * @param {number[]} band The zoom band the run actually fetched.
   * @param {number} bytes This run's own on-disk size, from `_warmCache`'s
   *   ``warm-cache-done`` reply.
   * @param {string | null} basemapKey SNOW-645: the picker key captured
   *   alongside `tileSources` at run start (`basemap_download_runner.js`'s
   *   `run`), display-only — stored so the Manage downloads sheet and this
   *   control's own roundel can show which basemap the region was
   *   downloaded under. Null on an unresolved picker; never used for the
   *   template-replacement decision above, which stays `template`-only.
   * @param {string[]} renderDeps SNOW-844: the style/sprite/TileJSON URLs
   *   the run fetched, resolved by the runner at run start and handed back
   *   through `finish`'s `extras`. A record with none is UNKNOWN, never
   *   incomplete — see `_probeDone` for the three-row resolution rule.
   * @param {string} glyphPrefix SNOW-871: the prefix this run's glyph
   *   promotion used, from the same `extras` and resolved at the same
   *   moment as `renderDeps`, for the same mid-download-switch reason.
   *   Stored because glyph entries are the one thing in the bucket that
   *   no list names — `renderDeps` deliberately excludes them (see
   *   `missingRenderDependencies`), so without a recorded prefix a LATER
   *   run replacing this basemap has no handle on the entries this one
   *   promoted and orphans them in the bucket permanently. `''` for a
   *   style with no `glyphs`, which reads as UNKNOWN, never as "no
   *   glyphs" — the same rule `deps` follows.
   * @param {string | null} contentAt SNOW-924: an ISO stamp for a run that
   *   fetched this area's content IN FULL, null otherwise. See the field's
   *   own comment below for why it is separate from `savedAt`.
   * @param {boolean} [contentIncomplete] SNOW-932: whether this run HAD
   *   content to fetch and fell short of it. Written as `true` or not
   *   written at all — never `false` — because absence is the only
   *   representation of "nothing wrong", and that is what makes every
   *   record predating this ticket keep reading `done` rather than going
   *   amber on the deploy that introduces the field.
   * @param {boolean} [terrain] SNOW-1072: whether this run included terrain
   *   data. Stored as `terrain: true` or not at all, and synced to the
   *   account either way, so a record without it reads as an area with no
   *   class tiles to check — which every record before the ticket is.
   * @param {Object|null} [items] SNOW-1308: the reader's own things the
   *   run's content plan expected (`finish`'s `content.items`), recorded
   *   with a complete content run.
   * @param {Object|null} [verified] What the run learned about the area
   *   (`downloadVerified`), stamped so a new row reads as checked.
   * @param {string} [elevation] SNOW-1453: the template the run's elevation
   *   tiles were built from (`finish`'s `extras.elevation`), stored as the
   *   record's `elevation` stamp, or not at all for a run that pinned none.
   *   Local only, like `deps`: it is what this device's bucket holds, not
   *   something the account can know.
   * @param {Array<{key: (string|null), template: *, deps: string[]}>} [basemaps]
   *   SNOW-1478: every map the run saved (`finish`'s `extras.basemaps`).
   * @param {{parts?: Object, retryable?: boolean}} [run] SNOW-1583: the run
   *   counted part by part, stored as the record's `outcome`, `parts` and
   *   `retryable` (`withRun`). An `unusable` run is recorded on this device
   *   only: the account is told of an area once its map is whole.
   * @returns {Promise<void>}
   */
  async function _recordRegionDownload(
    regionId,
    tileSources,
    z,
    band,
    bytes,
    basemapKey,
    renderDeps,
    glyphPrefix,
    contentAt,
    contentIncomplete,
    terrain,
    items,
    verified,
    elevation,
    basemaps,
    run,
  ) {
    if (!z || !window.pwaDb) return;
    try {
      const feature = FEATURE_BY_REGION_ID[regionId];
      const name = (feature && feature.properties && feature.properties.name) || regionId;
      const built = {
        region_id: regionId,
        band: band,
        z: z,
        name: name,
        template: tileSources,
        basemapKey: basemapKey || null,
        // SNOW-844: the RENDER dependencies this run fetched — the style
        // document, the sprite and each vector source's TileJSON. Stored
        // rather than re-derived, because the Manage downloads sheet lists
        // areas downloaded under basemaps that are NOT the one on screen,
        // and a style that is not loaded cannot be asked what its sprite
        // is. Exactly the reason `template` and `basemapKey` are stored.
        deps: Array.isArray(renderDeps) ? renderDeps : [],
        // SNOW-1478: every map this run saved, primary first; the three
        // fields above are the primary entry's, for every reader that asks
        // only which map the area is on.
        ...(Array.isArray(basemaps) && basemaps.length > 0 ? { basemaps: basemaps } : {}),
        // SNOW-871: the glyph prefix this run promoted under. Not a url
        // and not a dependency — a HANDLE, and the only one there is on
        // entries MapLibre asked for by unicode range and sw.js copied in
        // without anything enumerating them. A later run replacing this
        // basemap sweeps it; see `_pruneReplacedBasemap`.
        glyphPrefix: typeof glyphPrefix === 'string' ? glyphPrefix : '',
        // SNOW-924: when this area's CONTENT — the bulletins and weather
        // inside its boundary — was last fetched in full. Absent means
        // never, which is every area downloaded before that ticket and is
        // read as "not yet" rather than as a fault: the tiles are the half
        // that decides whether a map draws, and they are here.
        //
        // Separate from `savedAt` because the two halves age differently.
        // Tiles are a fixed grid over fixed ground and never go stale;
        // bulletins are new every day, so this is the stamp a refresh moves
        // and `savedAt` is not.
        ...(contentAt ? { contentAt: contentAt } : {}),
        // SNOW-932: and the other half of the same fact — this run had
        // content to fetch and did not get all of it. The `partial`
        // roundel SNOW-924 introduced was painted and never stored, so the
        // next `renderControl` (which fires on
        // `snowdesk:connectivity-changed` — the very event a flapping
        // signal produces) repainted `done` from a probe that had no way
        // to know. This is what the probe reads back.
        //
        // Set or ABSENT, never `false`. Every reader treats absence as
        // fine, which is the whole compatibility story: an area downloaded
        // before this ticket carries neither field and still reads `done`.
        ...(contentIncomplete ? { contentIncomplete: true } : {}),
        // SNOW-1072: the terrain-data opt-in this run carried. The class
        // tiles it implies are derived from `z`, never stored here.
        ...(terrain ? { terrain: true } : {}),
        // SNOW-1453: the template this run's elevation tiles came from. The
        // 3D view reads it to know it may be drawn here offline
        // (`elevationAreaBoxes`); the tiles themselves are derived.
        ...(terrain && elevation ? { elevation: elevation } : {}),
        // SNOW-1308: what the reader's own things in this region are, by
        // name with their urls — written with a complete content run only,
        // the rule `stampContentRecord` applies to every later sync.
        ...(contentAt && items ? { items: items } : {}),
        bytes: Number(bytes) || 0,
        savedAt: new Date().toISOString(),
        // What this finished download learned, as a sync would stamp it
        // (`downloadVerified`), so the row starts checked.
        ...(verified ? { verified: verified } : {}),
      };
      // SNOW-1583: and what the run left, part by part.
      const areas = window.pwaBasemapAreas;
      const record = run && areas && typeof areas.withRun === 'function' ? areas.withRun(built, run) : built;
      // SNOW-1142: stamped with the account it was downloaded under ('' for
      // an anonymous download) — or, for a re-download, with whatever its
      // predecessor carried. See `pwaDownloadsSync.stampPrincipal`.
      //
      // SNOW-1142 review: read, stamp and write in ONE transaction. A
      // `get` here and a whole-array `put` later would erase a principal
      // another tab's `recordHeld` committed in between — on this region
      // or any other in the array — leaving it unstamped and claimable by
      // a second account.
      const sync = window.pwaDownloadsSync;
      /** @type {Object} */
      let stamped = record;
      const replace = (/** @type {any} */ row) => {
        const existing = Array.isArray(row && row.value) ? row.value : [];
        const next = existing.filter((entry) => entry && entry.region_id !== regionId);
        // The record this one replaces, if the region is already held: a
        // re-download keeps its predecessor's stamp.
        const previous = existing.find((entry) => entry && entry.region_id === regionId);
        stamped =
          sync && typeof sync.stampPrincipal === 'function'
            ? sync.stampPrincipal(record, previous)
            : record;
        next.push(stamped);
        return { key: DOWNLOADED_REGIONS_KEY, value: next };
      };
      if (typeof window.pwaDb.readModifyWrite === 'function') {
        await window.pwaDb.readModifyWrite('meta:app', DOWNLOADED_REGIONS_KEY, replace);
      } else {
        await window.pwaDb.put(
          'meta:app',
          replace(await window.pwaDb.get('meta:app', DOWNLOADED_REGIONS_KEY)),
        );
      }
      // SNOW-1582: the run's `record` stage.
      self.pwaDownloadRunLog?.stage(
        self.pwaBasemapDownloadCore ? self.pwaBasemapDownloadCore.areaIdForRegion(regionId) : '',
        'record',
        { planned: 1, ok: 1 },
      );
      // SNOW-1134: see `notifyDownloadsChanged`.
      notifyDownloadsChanged();
      // SNOW-749: and record the DEFINITION against the account, from the
      // same moment the device record is written so the two cannot
      // disagree about what was downloaded. Enqueued through the mutation
      // queue, so a region downloaded with no signal is recorded when the
      // device surfaces; a no-op for a signed-out visitor.
      //
      // No bbox: a region's tiles are computed server-side from its real
      // boundary (SNOW-583 clipped them to it), so a box would be a
      // second, coarser answer to a question already answered — the region
      // id is the whole definition.
      // The bucket id, minted by the core's own `areaIdForRegion` — the
      // `region-<id>` format is deliberately never assembled by hand
      // anywhere outside that function, and it is the key the account row
      // is stored under.
      const core = self.pwaBasemapDownloadCore;
      //
      // SNOW-1142: the stamp travels with it, and `push` declines unless
      // it is the signed-in account's own — so re-downloading a region
      // another account downloaded on this browser never records it here.
      // SNOW-1583: a download whose map did not land whole is recorded
      // here, for its dot and its retry, and told to the account once it is.
      if (record.outcome === 'unusable') return;
      await sync?.push({
        areaId: core ? core.areaIdForRegion(regionId) : '',
        regionId: regionId,
        basemapKey: basemapKey,
        name: name,
        terrain: !!terrain,
        principal: stamped.principal,
      });
    } catch (err) {
      // Still non-fatal — see the docstring — but no longer silent
      // (SNOW-612). This is the write whose absence leaves a completed
      // download with a pinned bucket and no record, and the bucket then
      // reads as an orphan: the reconciliation above makes that visible
      // and deletable, and this says why it happened.
      console.warn('basemap download record write failed', err);
      window.pwaTelemetry?.emit('map.basemap.record_write_failed', {
        region_id: regionId,
      });
      // SNOW-1582: and the run's log says so, as a failed `record` stage.
      const runCore = self.pwaBasemapDownloadCore;
      if (runCore) self.pwaDownloadRunLog?.recordFailed(runCore.areaIdForRegion(regionId), err);
    }
  }

  /**
   * SNOW-871: take the basemap this run REPLACED out of the area's pinned
   * bucket, now that the replacement is safely in it.
   *
   * Called from `finish`, and only on a run whose map landed whole
   * (SNOW-1583: `areaOutcome` is not `unusable`).
   * That ordering is the whole ticket: `beforeWarm` used to delete the
   * bucket outright before the warm began, so a replacement that then
   * failed — the offline-first case, on a device with a marginal
   * connection — left the user with neither copy. Warming first and
   * pruning after costs a transient overlap on disk (both basemaps' tiles,
   * for the length of one run) and buys the guarantee that a failed run
   * takes nothing.
   *
   * WHAT is pruned comes from the previous record itself, never from the
   * bucket: its own `template` and `z` expanded through the same
   * `rangesToTileURLs` the download used to fetch them with, plus the
   * `deps` it recorded. Reading the bucket instead and deleting whatever
   * "looks old" would be guesswork over urls nothing on the device
   * describes.
   *
   * GLYPHS are the one exception, and they are the exception because they
   * are the one thing in the bucket that no list names. A download does
   * not fetch glyph PBFs; sw.js's `_promoteGlyphs` copies whatever was
   * already in the passive cache under the style's glyph prefix
   * (SNOW-742), so the set is partial and unpredictable and
   * `missingRenderDependencies` excludes it outright — which means it can
   * never appear in `deps` and a url-list prune cannot reach it. On the
   * whole-bucket delete this ticket removed they went for free. So the
   * record stores the PREFIX its run promoted under, and this hands it to
   * `prunePinnedBasemapURLs` as a sweep. A previous record with no stored
   * prefix (written before SNOW-871) is UNKNOWN, not "no glyphs": nothing
   * is swept for it, because the active style's prefix belongs to a
   * DIFFERENT basemap and guessing with it would be a deletion nothing
   * proved — the same reasoning as `areaRenderDependencyURLs`'s third
   * resolution row.
   *
   * WHAT SURVIVES is anything this run also fetched or promoted. Tile urls
   * between two basemaps never collide — different origins entirely — but
   * the documents can: two styles served from one host can share a sprite
   * or a TileJSON, and each record's `deps` names its own copy of that
   * url. Deleting one the new copy needs would leave the area 'incomplete'
   * the moment it finished downloading — the state SNOW-844 added for
   * exactly this class of missing document. Glyphs collide the same way
   * and worse, since a shared host means a shared PREFIX: this run's own
   * prefix is passed as the sweep's `spare` so nothing under it is ever
   * taken, and two basemaps that share a glyph host therefore keep their
   * labels through the replacement.
   *
   * @param {string} areaId The area's pinned bucket.
   * @param {Object | null} previous The record being replaced, captured in
   *   `beforeWarm` before anything was written. Null (the common case)
   *   means this run replaced nothing identifiable, and nothing is pruned.
   * @param {Object} blob This run's own download blob — its `z` is what
   *   the new tile urls are built from.
   * @param {string[][]} tileSources The sources this run fetched.
   * @param {string[]} renderDeps The style/sprite/TileJSON urls it fetched.
   * @param {string} glyphPrefix The prefix THIS run promoted glyphs under,
   *   spared from the sweep.
   * @returns {Promise<void>} Always resolves; the prune is best-effort.
   */
  async function _pruneReplacedBasemap(
    areaId,
    previous,
    blob,
    tileSources,
    renderDeps,
    glyphPrefix,
  ) {
    const core = self.pwaBasemapDownloadCore;
    if (!core || !areaId || !previous || !previous.template) return;
    const stale = new Set([
      ...core.rangesToTileURLs(previous.template, { z: previous.z }),
      ...(Array.isArray(previous.deps) ? previous.deps : []),
    ]);
    for (const url of core.rangesToTileURLs(tileSources, blob)) stale.delete(url);
    for (const url of Array.isArray(renderDeps) ? renderDeps : []) stale.delete(url);
    // Absent (pre-SNOW-871 record) or `''` (a style with no `glyphs`) both
    // mean "sweep nothing" — see the docstring for why the second is not
    // worth distinguishing from the first: neither names entries this can
    // safely delete.
    const spare = typeof glyphPrefix === 'string' ? glyphPrefix : '';
    const glyphs = previous.glyphPrefix
      ? { prefix: previous.glyphPrefix, spare: spare }
      : null;
    if (!stale.size && !glyphs) return;
    await prunePinnedBasemapURLs(areaId, [...stale], glyphs);
  }

  /**
   * SNOW-1072: remove the class tiles a superseded record pinned that this
   * run no longer holds.
   *
   * The class tiles are derived from the record, never listed in it, so
   * `_pruneReplacedBasemap` (which reads `deps` and the tile template)
   * cannot see them. When the earlier run opted in and this one did not,
   * every class tile it pinned is now unrecorded bytes in the bucket —
   * the storage budget undercounts the area and nothing would ever evict
   * them. When both opted in, this run's own class tiles are spared, so
   * only ground the new blob no longer covers is removed.
   *
   * SNOW-1453: the elevation tiles too. The superseded record's are
   * derived under its own `elevation` stamp where it has one, so a
   * re-download after a seasonal `<version>` bump takes the old version's
   * tiles out; this run's own are spared.
   *
   * @param {string} areaId The area's pinned bucket.
   * @param {Object | null} previous The superseded record, when it carried
   *   `terrain`; null prunes nothing.
   * @param {Object} blob This run's own download blob.
   * @param {boolean} terrain Whether this run included terrain data.
   * @param {string|null} basemapKey This run's basemap: its elevation tiles
   *   are spared only where it pinned them (the 3D basemap), so a
   *   re-download on another basemap takes the old ones out.
   * @returns {Promise<void>} Always resolves; the prune is best-effort.
   */
  async function _pruneSupersededTerrain(areaId, previous, blob, terrain, basemapKey) {
    if (!areaId || !previous || !previous.terrain) return;
    const stale = new Set([
      ...areaTerrainClassTileUrls(previous),
      ...areaElevationTileUrls(previous, previous.elevation || ''),
    ]);
    if (terrain) {
      for (const url of activeTerrainClassTileURLs(blob)) stale.delete(url);
      for (const url of activeElevationTileURLs(blob, basemapKey)) stale.delete(url);
    }
    if (!stale.size) return;
    await prunePinnedBasemapURLs(areaId, [...stale], null);
  }

  /**
   * The stored ``basemap.regions`` record for `regionId`, or null.
   *
   * A PRE-SNOW-583 record carries `bbox` and no `z` — the shape this
   * region's own download last wrote before this ticket shipped. Treated
   * as "no record" rather than read literally: its `bbox` is the old
   * bounding-box rectangle, not the clipped tile set the server would
   * compute today, so trusting it would claim tiles the run never
   * fetched. `_probeDone` falls back to a fresh server fetch in that case
   * — the same path a region with no record at all takes.
   *
   * Best-effort: a failed read is "no record", never an error.
   *
   * @param {string} regionId
   * @returns {Promise<{region_id: string, band: number[], z: Object,
   *   template?: string | string[][], basemapKey?: string | null,
   *   glyphPrefix?: string, savedAt: string} |
   *   null>} `template` is absent on a record written before SNOW-632 —
   *   a record that names no urls at all, so SNOW-871's replacement path
   *   (`handleClick`'s `beforeWarm`) has nothing it could identify to
   *   prune and neither asks nor deletes; `_probeDone` reads the same
   *   absence as "the active basemap's". `basemapKey` is absent (or
   *   `null`) on a record written before SNOW-645 — `_probeDone` reads
   *   that the same way, as "another basemap, unnamed" rather than a
   *   wrong one. `glyphPrefix` is absent on a record written before
   *   SNOW-871, and that absence is UNKNOWN rather than "no glyphs":
   *   `_pruneReplacedBasemap` sweeps nothing for it, since the active
   *   style's prefix belongs to another basemap entirely. `_probeDone`
   *   heals it once this area's own bucket proves it.
   */
  async function _storedRegionRecord(regionId) {
    try {
      const row = await window.pwaDb?.get('meta:app', DOWNLOADED_REGIONS_KEY);
      const value = Array.isArray(row && row.value) ? row.value : [];
      const record = value.find((entry) => entry && entry.region_id === regionId);
      // SNOW-812: this function returns null for four different reasons —
      // no row at all, a row holding other regions, a pre-SNOW-583 record
      // without `z`, and a read that threw — and the caller cannot tell
      // them apart. `ids` is what makes the second case readable: a
      // region that looks downloaded in the UI but is not in this list is
      // a different bug from one that is in it with the wrong shape.
      window.pwaDebugLog?.record('idb', 'region.record', {
        key: DOWNLOADED_REGIONS_KEY,
        lookingFor: regionId,
        rows: value.length,
        ids: value.map((entry) => entry && entry.region_id).filter(Boolean),
        found: !!record,
        usable: !!(record && record.z),
      });
      return record && record.z ? record : null;
    } catch (_e) {
      window.pwaDebugLog?.record('idb', 'region.record', {
        key: DOWNLOADED_REGIONS_KEY,
        lookingFor: regionId,
        error: true,
      });
      return null;
    }
  }

  /**
   * Whether `value` is a real stored value rather than an absence.
   *
   * SNOW-844: `_healRegionRecord` used a bare truthiness test, which is
   * right for `template` and `basemapKey` (strings) and wrong for `deps`:
   * an EMPTY array is truthy, so a record written by a run whose style had
   * not settled — `deps: []` — would read as "already has a value" and
   * never be healed, for the life of the install. An empty list is exactly
   * the unknown this heal exists to resolve.
   *
   * @param {*} value
   * @returns {boolean}
   */
  function _isUsable(value) {
    if (Array.isArray(value)) return value.length > 0;
    return !!value;
  }

  /**
   * Backfill absent `template` / `basemapKey` / (SNOW-844) `deps` /
   * (SNOW-871) `glyphPrefix` on `regionId`'s stored record, from values the
   * caller has just PROVEN by probing real cache contents. Never overwrites
   * a value that is already there.
   *
   * A record written before SNOW-632 (no `template`) or SNOW-645 (no
   * `basemapKey`) is missing exactly the two fields every other surface
   * keys off, and nothing rewrites it: the record is only ever written by
   * a fresh download, so a region downloaded once and never re-downloaded
   * stays incomplete for the life of the install. That is what made the
   * roundel and the map disagree — see `basemapDownloadedTemplates()`
   * (map_basemap_downloads.js) for the other half.
   *
   * Called only from `_probeDone`'s same-template branch, and only when
   * the probe came back `done`: at that moment the region's whole tile set
   * has been found in the pinned cache UNDER THE ACTIVE TEMPLATE, so
   * writing the active template and key records something verified, not
   * assumed. A `false` probe proves nothing about which basemap the record
   * belongs to and heals nothing.
   *
   * Best-effort and non-fatal, like `_recordRegionDownload`: a failed heal
   * leaves the record as it was and the next probe tries again.
   *
   * @param {string} regionId
   * @param {{template?: string[][], basemapKey?: string | null,
   *   deps?: string[], glyphPrefix?: string}} fields SNOW-844 adds `deps` —
   *   the same backfill, one field further out. A record written before that
   *   ticket names no render dependencies at all, so the probe cannot tell
   *   an area that is missing its sprite from one that never listed it;
   *   healing from the ACTIVE style's list, at the moment the cache has just
   *   been found to hold every one of those URLs, records something
   *   verified. SNOW-871 adds `glyphPrefix` on the same terms — the caller
   *   passes it only once this area's own bucket has been found to hold an
   *   entry under it. An empty string never arrives (`_isUsable` rejects
   *   it), which is what keeps "the style has no glyphs" filed as unknown
   *   rather than frozen in as a fact. SNOW-1453 adds `elevation`, the
   *   3D view's stamp, on the same terms.
   * @returns {Promise<Set<string>>} The names of the fields written —
   *   empty when nothing changed or the write failed. SNOW-1453: the probe
   *   reads it to tell the 3D view an `elevation` stamp has landed.
   */
  async function _healRegionRecord(regionId, fields) {
    /** @type {Set<string>} */
    const written = new Set();
    if (!window.pwaDb) return written;
    try {
      const row = await window.pwaDb.get('meta:app', DOWNLOADED_REGIONS_KEY);
      const value = Array.isArray(row && row.value) ? row.value : [];
      for (const entry of value) {
        if (!entry || entry.region_id !== regionId) continue;
        for (const [name, next] of Object.entries(fields)) {
          if (!_isUsable(next) || _isUsable(entry[name])) continue;
          entry[name] = next;
          written.add(name);
        }
      }
      if (!written.size) return written;
      await window.pwaDb.put('meta:app', { key: DOWNLOADED_REGIONS_KEY, value: value });
    } catch (err) {
      console.warn('basemap download record heal failed', err);
      written.clear();
    }
    return written;
  }

  /**
   * The basemap key some OTHER recorded area already associates with
   * tile sources, or `''` when nothing on record names it.
   *
   * A pre-SNOW-645 record carries a template but no key, so the ring it
   * drives has no identity colour to take and falls back to the "basemap
   * unknown" green — which reads as a different, wronger thing than the
   * rust/blue/teal the same download shows once it IS named. Any other
   * record fetched under that same template answers the question, and
   * `basemapDownloadedTemplates()` already collects exactly those
   * (template, key) pairs and already prefers a named key over an unnamed
   * one for the same template. No new storage, and no guessing from URL
   * shape: a template on record under a named basemap IS that basemap.
   *
   * @param {string | string[][]} tileSources
   * @returns {Promise<string>} `''` when unresolvable — `setState` reads
   *   that as "another basemap, unnamed", the same as before.
   */
  async function _basemapKeyForTemplate(tileSources) {
    try {
      const pairs = await basemapDownloadedTemplates();
      const core = self.pwaBasemapDownloadCore;
      const wanted = core ? core.tileSourcesKey(tileSources) : '';
      const named = pairs.find(
        (pair) => pair.basemapKey && core && core.tileSourcesKey(pair.tileSources) === wanted,
      );
      return named ? named.basemapKey : '';
    } catch (_e) {
      return '';
    }
  }

  // Memoised full-blob fetches for `_probeDone`'s fallback path (no local
  // record, or a pre-SNOW-583 one) — keyed by region id, successes and
  // in-flight promises only. A region's blob never changes once computed
  // (region geometry is static reference data), so caching a settled
  // fetch for the rest of the session is exact, not just an optimisation.
  // Failures are deliberately NOT cached: a network hiccup or a
  // still-offline session must not poison every later probe for the
  // region — the next call retries the fetch instead of repeating the
  // same failure from memory.
  const _regionBlobCache = new Map();

  /**
   * The region's full ``basemap_download`` blob, fetched once and
   * memoised for the rest of the session.
   *
   * @param {string} regionId
   * @returns {Promise<Object>} Rejects on a network/HTTP failure — the
   *   caller decides what "can't tell" means for its own state machine.
   */
  function _fetchRegionBlob(regionId) {
    const cached = _regionBlobCache.get(regionId);
    if (cached) return cached;
    // Cache the in-flight promise immediately, so two probes racing the
    // same never-yet-fetched region share one request rather than firing
    // two. The .catch removes it again on failure — so the next call
    // starts a fresh fetch instead of replaying the rejection — while
    // still re-throwing, so THIS call's caller sees the failure.
    const promise = fetch('/api/region-basemap-tiles/?id=' + encodeURIComponent(regionId))
      .then((response) => {
        if (!response.ok) throw new Error(`region-basemap-tiles ${response.status}`);
        return response.json();
      })
      .catch((err) => {
        _regionBlobCache.delete(regionId);
        throw err;
      });
    _regionBlobCache.set(regionId, promise);
    return promise;
  }

  // { regionId, summary } for the currently-focused region, or null
  // when it has no computed data. `summary` is the small {count, mb,
  // over_ceiling, centre_tile} shape carried on regions.geojson's
  // properties.download.
  let regionData = null;

  // SNOW-656: starts EMPTY, like the ribbon's own focus. This used to seed
  // from ``data-default-region-id``, which armed the download roundel for
  // Martigny-Verbier on every first paint — offering to download a region
  // the visitor had not chosen and could not see was chosen. `setState`
  // renders the 'no-region' variant until a region-selected event arrives,
  // which is the honest reading of "nothing is focused yet".
  let currentRegionId = null;

  // SNOW-1072: a "Download here" for an account row carries that row's own
  // terrain-data choice, which wins over this device's preference for the
  // one run it starts. Null means no override — `handleClick` reads the
  // preference. Set and cleared around a single `handleClick` by
  // `startRegionDownload`.
  let terrainOverride = null;

  // SNOW-1582: what the run's log calls a run `startRegionDownload` starts —
  // 'complete' for the Downloads sheet's Retry, null for an ordinary
  // 'region' run. Set and cleared around one `handleClick`, as above.
  let runKindOverride = null;

  // SNOW-1134: the region the user last selected on the map. Usually the
  // same as `currentRegionId`; they differ only while `startRegionDownload`
  // has borrowed the control to probe a region nobody selected, which is
  // what lets it hand the control back afterwards.
  let selectedRegionId = null;

  // SNOW-1134: the region the one in-flight run — a download, a repair or
  // a refresh — belongs to, from the tap until its outcome is settled, and
  // the last progress it reported. Null when nothing is running.
  //
  // This, not a painted 'busy', is what says a run is going. The roundel
  // used to carry that fact in its own state, so selecting another region
  // mid-run left the first region's progress on screen, and the run's
  // outcome then painted over whichever region was showing by the time it
  // landed — one region's green 'done' on another.
  //
  // One run at a time, deliberately: a tap on another region while a run is
  // in flight is REFUSED, not queued. The worker would serialise two warm
  // runs (`pwaWarmCache` chains them), but the page would not: the progress
  // grid is one map source both runs would write, and the second run's
  // budget pre-flight would plan against a record the first has not
  // written yet. So the other region shows its own real state, announced
  // disabled (see `setState`), and is actionable again once this clears.
  let runRegionId = null;
  let runPct = 0;
  // Moves on every run's start and end, so a probe that straddled either
  // is discarded rather than painted over the run — see `_renderControl`.
  let runEpoch = 0;

  // SNOW-1134: how long a done-probe may take before the control stops
  // waiting for it. `_probeDone` awaits a walk of every pinned bucket and an
  // IndexedDB read, and either can hang rather than reject on a device under
  // storage pressure; an unbounded await there held the render coalescer for
  // good, so no later trigger repainted the control at all. The same budget
  // reasoning as docs/decisions/bounded-offline-read-paths.md.
  const PROBE_BUDGET_MS = 4000;
  const PROBE_TIMED_OUT = 'timed-out';

  /**
   * SNOW-1072: whether the run about to start includes terrain data.
   *
   * @returns {boolean}
   */
  function _runIncludesTerrain() {
    // Terrain comes with every download where it is available; an
    // account row's choice can only add it.
    return terrainOverride === true || terrainDataPreferred();
  }

  /**
   * SNOW-1072: what terrain data would add to this region's download, in
   * MB — the figure the idle label states and the runner adds to its
   * pre-flights. Priced from the region's own outline and tile count, since
   * the blob is fetched only once the run has started.
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {number}
   */
  function _regionTerrainMb(data) {
    const core = self.pwaBasemapDownloadCore;
    const feature = data ? FEATURE_BY_REGION_ID[data.regionId] : null;
    const bbox = core && feature ? core.featureBBox(feature) : null;
    return terrainClassMbForGround(
      bbox,
      data && data.summary ? data.summary.count : undefined,
      _regionKeys(data),
    );
  }

  /**
   * SNOW-1478: the maps a download of this region saves, primary first —
   * Swisstopo for a Swiss region, whatever is on screen.
   *
   * @param {{regionId: string}|null|undefined} data
   * @returns {string[]|null} Null with no region.
   */
  function _regionKeys(data) {
    return data && data.regionId ? downloadBasemapKeys(regionGround(data.regionId)) : null;
  }

  /**
   * SNOW-1473: the Winter map's part past the border a download of this
   * region saves, and what prices it (`downloadBeyond`); null for none.
   *
   * @param {{regionId: string}|null|undefined} data
   * @returns {{place: string, contours: boolean}|null}
   */
  function _regionBeyond(data) {
    return data && data.regionId ? downloadBeyond(regionGround(data.regionId), _regionKeys(data)) : null;
  }

  /**
   * True when EVERY tile of `data`'s region is present in the pinned
   * cache — "is this region actually available offline?".
   *
   * SNOW-583: a region's tile set is now CLIPPED to its real boundary
   * server-side (`build_region_blob`), which a client only has an
   * approximation of (`FEATURE_BY_REGION_ID`'s geometry, unbuffered) — so
   * this can no longer recompute the tile set from the region's own
   * boundary the way it (and the "Downloaded areas" overlay) briefly did
   * under SNOW-570. It instead checks the ACTUAL tile set: the run's own
   * stored `basemap.regions` record when there is one (works fully
   * offline — no network involved), falling back to a fresh fetch of the
   * region's blob when there is none (a region downloaded in an earlier
   * session before this record shape existed, or one this control has
   * simply never focused before). Either way `blobFullyCached` checks the
   * real blob's tiles against the real cache, never a recomputed
   * approximation of them.
   *
   * This used to be a centre-tile probe: one `cache.match` on the tile at
   * the region's centre, taken as a witness that the region's own
   * download had completed. That reasoning only holds for a region the
   * user downloaded AS A REGION, and the roundel does not get to assume
   * that — it probes whatever region is selected. Both download shapes
   * write to one pinned cache over the same band with the same URL
   * template, so a neighbouring region's download, or a custom area that
   * merely overlapped, caches this region's centre tile without covering
   * it. The roundel then painted `done` for a region holding a handful of
   * tiles, and because `handleClick` only acts on `idle`/`error`, the
   * region could no longer be downloaded at all. Full coverage is the
   * honest question, and — since the tile set now comes from a real blob
   * rather than a recomputed rectangle — it is exact rather than a bbox
   * approximation.
   *
   * Returns `null` for "can't tell yet": the active basemap's tile
   * template isn't resolvable (see `_retryWhenStyleSettles`), or there is
   * no stored record AND the fallback fetch failed (typically: offline,
   * with nothing recorded for this region yet — `renderControl` reads
   * `networkInUse()` to choose `idle` vs `offline` in that case). Both
   * are deliberately distinct from `false` ("looked, not there").
   *
   * SNOW-645: also distinguishes "never downloaded" from "downloaded, but
   * under a DIFFERENT basemap" — the record's own `template`/`basemapKey`
   * (both added by SNOW-632/SNOW-645) make that answerable. Returned as
   * `otherBasemapKey` alongside `done` rather than as a second probe: this
   * function already awaits `pinnedBasemapCacheURLs()`, a walk of
   * potentially several thousand cache entries, and a second independent
   * probe would walk it twice for one render. `otherBasemapKey` is:
   *   - `null` when not in that state — no record, no `record.template`
   *     (a pre-SNOW-632 record — "unknown, so treat as the active
   *     basemap", the same direction `handleClick`'s `beforeWarm` takes),
   *     `record.template` matching the active one, or a stale record whose
   *     bucket has since been evicted (never promise tiles that aren't
   *     there — falls through to `idle` exactly as "never downloaded"
   *     does);
   *   - the record's own `basemapKey` when it IS that state; for a
   *     pre-SNOW-645 record with no key, whatever `_basemapKeyForTemplate`
   *     can name from another record sharing the same template, and only
   *     `''` ("another basemap", unnamed) when nothing on record names it.
   *     The resolved key is used for DISPLAY only and never written back:
   *     it was inferred from a SIBLING record that happens to share this
   *     template, not read from this region's own, so persisting it would
   *     promote a guess to a stored fact. Only `_healRegionRecord` writes,
   *     and only from a value the cache itself has just proven.
   *
   * SNOW-844: `done` is no longer tiles alone. A pinned area renders
   * offline only if its bucket ALSO holds the style document, each vector
   * source's TileJSON and the sprite, and nothing ever checked those —
   * which is why an area downloaded before SNOW-843 (one that never
   * fetched its TileJSON at all) still read `done` while the map came up
   * blank. `missingDeps` names what is absent, so the roundel can paint
   * the distinct 'incomplete' state and the tap can repair exactly that
   * list. It is empty whenever the check was not applicable: the tiles are
   * incomplete (the area is not downloaded at all — offer a download, not
   * a repair), or the record belongs to another basemap and names no
   * dependencies of its own (the third row of `areaRenderDependencyURLs`'s
   * resolution rule — unknowable, so unaccused).
   *
   * SNOW-932: `contentIncomplete` joins them, and it is the one field here
   * that is READ rather than derived. Everything else this probe returns
   * it works out from the cache; content completeness cannot be worked out
   * from the cache at all — a bulletin absent because the area's boundary
   * contains none is indistinguishable from one absent because the fetch
   * fell over. So the run records the fact and the probe reports it, which
   * is the same move `deps` made in SNOW-844 and for the same reason:
   * verified by stored fact, not by probe alone.
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {Promise<{done: boolean, missingDeps: string[],
   *   otherBasemapKey: string | null, contentIncomplete: boolean,
   *   contentAt: string | null, outcome?: (string|null),
   *   beyondShort?: boolean} | null>}
   *   SNOW-1473: `beyondShort` — everything else is here and the Winter
   *   map's part past the border is not whole (`beyondPartWhole`), on the
   *   two branches that read a record of this area; the roundel paints
   *   'incomplete' and the tap mends it (`_repairBeyondPart`).
   *   SNOW-1583: `outcome` is the record's own (`complete`, `usable`,
   *   `unusable`), on the two branches that read a record of this area,
   *   null for a record written before it.
   *   SNOW-1139: `contentAt` is, like `contentIncomplete`, read off the
   *   record on the own-basemap branch only, and null on the other two.
   *   SNOW-932: `contentIncomplete` is false on every branch but the
   *   area's-own-basemap one — the other-basemap branch and the no-record
   *   fallback cannot know it, and neither paints a state that would use
   *   it. False is "unaccused", exactly as `missingDeps: []` is on those
   *   same two branches.
   */
  async function _probeDone(data) {
    const core = self.pwaBasemapDownloadCore;
    const tileSources = activeBasemapTileSources(MAP);
    if (!core || !tileSources) return null;
    // SNOW-843: the comparison is between SOURCE SETS now, not template
    // strings — a basemap is one or more vector sources, each with its own
    // list of hosts. `tileSourcesKey` is the canonical form of that, and a
    // record written before this ticket (a bare string) normalises into it,
    // so a single-source download made then still matches its own basemap
    // now.
    const activeKey = core.tileSourcesKey(tileSources);
    // SNOW-586: the cached set is unioned across every per-area pinned
    // bucket, not read from one shared cache. That is the ONLY thing this
    // ticket changes here — SNOW-583's stored-`z` strategy below is kept
    // whole, because it asks about the tile ranges the run actually
    // fetched. Deriving them from the region's bbox instead (as this
    // probe did before SNOW-583 clipped downloads to the region plus a
    // tile of margin) would demand tiles a clipped download never wrote,
    // so every region would read as permanently un-downloaded.
    const cached = await pinnedBasemapCacheURLs();

    const stored = await _storedRegionRecord(data.regionId);
    if (stored) {
      // SNOW-1478: a region saved on the maps its ground needs, none of
      // them the one on screen — a Swiss region saved on Swisstopo with
      // OpenFreeMap showing. It is downloaded; it is judged on its own
      // maps' tiles and recorded documents, and never offered as
      // 'other-basemap', whose tap would download it again.
      const runKeys = _regionKeys(data);
      const ownTemplate = !stored.template || core.tileSourcesKey(stored.template) === activeKey;
      if (
        !ownTemplate &&
        runKeys &&
        typeof core.recordHoldsBasemaps === 'function' &&
        core.recordHoldsBasemaps(stored, runKeys)
      ) {
        const entries = core
          .recordBasemaps(stored)
          .filter((entry) => runKeys.indexOf(entry.key) >= 0 && entry.template);
        const savedCached =
          entries.length > 0 &&
          entries.every((entry) => core.blobFullyCached(entry.template, { z: stored.z }, cached));
        const savedElevation = areaElevationTileUrls(stored);
        const savedMissing = savedCached
          ? [
              ...core.missingRenderDependencies(
                [...areaAllRenderDependencyURLs(stored), ...areaTerrainClassTileUrls(stored)],
                cached,
              ),
              ...((await missingFromAreaBucket(core.areaIdForRegion(data.regionId), savedElevation)) ||
                savedElevation),
            ]
          : [];
        // SNOW-1473: and the Winter map past the border, where it is owed.
        // Short with everything else here, it is a repair, as a missing
        // document is ('incomplete', `handleRepair`).
        const savedBeyondShort = savedCached && savedMissing.length === 0 && !beyondPartWhole(stored, cached);
        return {
          done: savedCached && savedMissing.length === 0 && !savedBeyondShort,
          beyondShort: savedBeyondShort,
          missingDeps: savedMissing,
          otherBasemapKey: null,
          contentIncomplete: !!stored.contentIncomplete,
          contentAt: stored.contentAt || null,
          // SNOW-1583: what the record's last run left — see `_renderControl`.
          outcome: stored.outcome || null,
        };
      }
      if (ownTemplate) {
        // SNOW-1478: a record holding more than one map (a Sync-upgraded
        // Swiss area keeps its old map second) is judged on every one, not
        // just the map on screen.
        const otherEntries = core
          .recordBasemaps(stored)
          .filter((entry) => entry.template && core.tileSourcesKey(entry.template) !== activeKey);
        const otherDeps = [...new Set(otherEntries.flatMap((entry) => entry.deps))];
        const tilesCached =
          core.blobFullyCached(tileSources, { z: stored.z }, cached) &&
          otherEntries.every((entry) => core.blobFullyCached(entry.template, { z: stored.z }, cached));
        // SNOW-844: tiles are half the answer. This branch is the area's
        // OWN basemap (or a pre-SNOW-632 record with no template, read the
        // same way `handleClick`'s `beforeWarm` reads it), so the live
        // style can stand in when the record names no dependencies — the
        // second row of the resolution rule in `areaRenderDependencyURLs`.
        const renderDeps = areaRenderDependencyURLs(stored.deps, true);
        // SNOW-1072: and the terrain-class tiles, for a record carrying the
        // opt-in — derived from `z` and the flag, never recorded. A missing
        // class tile leaves the area 'incomplete', and the tap's repair
        // fetches it. (SNOW-1073 removed SNOW-692's swisstopo slope tiles,
        // which this list also carried; the class tiles replace them.)
        const depURLs = [...renderDeps, ...areaTerrainClassTileUrls(stored)];
        // SNOW-1453: and the elevation tiles, on the same flag, judged
        // against this region's OWN bucket rather than the union: they earn
        // its stamp, and an overlapping area's copy would go with that
        // area. An unreadable bucket counts them all missing, so nothing
        // is stamped on no evidence; the tap's repair fetches them into it.
        const elevationURLs = areaElevationTileUrls(stored);
        // Only asked once the tiles are all present. An area still missing
        // tiles is not downloaded at all, and 'idle' — download it — is
        // the right thing to offer; 'incomplete' would send the user to a
        // repair that fetches four documents and leaves the map blank.
        const missingDeps = tilesCached
          ? [
              ...core.missingRenderDependencies([...new Set([...depURLs, ...otherDeps])], cached),
              ...((await missingFromAreaBucket(core.areaIdForRegion(data.regionId), elevationURLs)) ||
                elevationURLs),
            ]
          : [];
        // The tile set is verified present under the ACTIVE template, so
        // an incomplete record can be completed from what was just proven
        // rather than left for the overlay to trip over. Awaited, not
        // fire-and-forget: the caller's next paint (and the overlay
        // refresh that follows a render) should read the healed record,
        // not race the write.
        //
        // SNOW-844: `deps` is healed only when the cache has just been
        // found to hold every URL in the list — the same standard the
        // other two fields are held to. Healing an unverified list would
        // freeze a guess into the record and make the area permanently
        // 'incomplete' with nothing able to prove otherwise.
        //
        // SNOW-871: `glyphPrefix` is held to that same standard, and it
        // is the reason this heal exists at all for a field the record
        // has only carried since that ticket. Every region downloaded
        // before it names no prefix, so the prune that replaces its
        // basemap cannot reach the glyphs its run promoted and orphans
        // them. The active style's prefix is only written once this
        // area's OWN bucket has been found to hold an entry under it —
        // which is the fact the prune acts on, proven rather than
        // inferred. No hit means either the promotion never ran or the
        // entries have gone; both leave the field absent, and both mean
        // there is nothing for a later prune to take.
        if (tilesCached) {
          const fields = { template: tileSources, basemapKey: activeBasemapKey() };
          // SNOW-1072: healed WITHOUT the class tiles, which the record
          // must never carry — the flag is what names them.
          if (missingDeps.length === 0) fields.deps = renderDeps;
          // SNOW-1453: every elevation tile today's template implies is
          // in its own bucket too (in `missingDeps`), so the record takes the
          // stamp the 3D view reads; a tap's repair is how an area
          // downloaded before elevation joined terrain data gets it. The
          // heal fills a missing field only, so a stamp from an older
          // template is replaced by a sync (`syncArea`), not here.
          const dem = elevationTileTemplate();
          if (
            missingDeps.length === 0 &&
            dem &&
            stored.elevation !== dem &&
            areaElevationTileUrls(stored).length > 0
          ) {
            fields.elevation = dem;
          }
          if (!stored.glyphPrefix) {
            const prefix = activeBasemapGlyphPrefix(MAP);
            const areaId = core.areaIdForRegion(data.regionId);
            if (await pinnedAreaCacheHasPrefix(areaId, prefix)) fields.glyphPrefix = prefix;
          }
          const healed = await _healRegionRecord(data.regionId, fields);
          // SNOW-1453: the 3D view reads the stamp on this event, so an
          // area the heal has just made drawable in 3D offline says so.
          // Bounded: the next probe finds the stamp and writes nothing.
          if (healed.has('elevation')) notifyDownloadsChanged();
        }
        // SNOW-1473: and the Winter map past the border, where it is owed.
        // A part with tiles missing, or one never saved, with everything
        // else here is a repair ('incomplete'), which Sync's delta mends.
        const beyondShort = tilesCached && missingDeps.length === 0 && !beyondPartWhole(stored, cached);
        return {
          done: tilesCached && missingDeps.length === 0 && !beyondShort,
          beyondShort: beyondShort,
          missingDeps: missingDeps,
          otherBasemapKey: null,
          // SNOW-932: read straight off the record — the ONE thing here
          // the cache cannot answer. Coerced, because absence and `false`
          // must be indistinguishable to every reader.
          contentIncomplete: !!stored.contentIncomplete,
          // SNOW-1139: when the run last fetched this area's content, read
          // off the same record — the done/partial label dates bulletins
          // from an earlier day.
          contentAt: stored.contentAt || null,
          // SNOW-1583: and what its last run left, read off it too.
          outcome: stored.outcome || null,
        };
      }
      // SNOW-645: a record for a DIFFERENT basemap. Verify its tiles are
      // still actually on disk before promising them back — an evicted
      // bucket makes this a stale record, which must read exactly like
      // "never downloaded" rather than a lie the user can tap into.
      const otherStillCached = core.blobFullyCached(
        stored.template,
        { z: stored.z },
        cached,
      );
      if (!otherStillCached) {
        // SNOW-932: `contentIncomplete: false` here and below. A stale
        // record reads exactly like "never downloaded", and nothing that
        // was never downloaded can have fallen short of its content.
        return {
          done: false,
          missingDeps: [],
          otherBasemapKey: null,
          contentIncomplete: false,
          contentAt: null,
        };
      }
      // A keyless record's basemap can still be named, from any other
      // record sharing its template — so the ring takes that basemap's
      // identity colour rather than the "unknown" green, which is what
      // made one download read rust on its own basemap and green from
      // another. Only consulted when the record itself is silent.
      const key = stored.basemapKey || (await _basemapKeyForTemplate(stored.template));
      // SNOW-844: no dependency check on this branch — the record's own
      // basemap is not the one loaded, so its sprite and TileJSON URLs are
      // only knowable if the record itself named them, and this state does
      // not paint them either way. The third row of the resolution rule.
      // SNOW-932: this record's `contentIncomplete` is deliberately NOT
      // reported. It is a fact about a download held for ANOTHER basemap,
      // and this branch paints an invitation to start a fresh one — the
      // third row of the resolution rule, applied to the content half.
      return {
        done: false,
        missingDeps: [],
        otherBasemapKey: key || '',
        contentIncomplete: false,
        contentAt: null,
      };
    }

    try {
      const blob = await _fetchRegionBlob(data.regionId);
      const tilesCached = core.blobFullyCached(tileSources, blob, cached);
      // SNOW-844: no record at all, so nothing names this area's
      // dependencies — but the question is being asked about the ACTIVE
      // basemap's tiles, so the active style's own list is the right one
      // to check (second row of the resolution rule).
      const missingDeps = tilesCached
        ? core.missingRenderDependencies(areaRenderDependencyURLs(null, true), cached)
        : [];
      return {
        done: tilesCached && missingDeps.length === 0,
        missingDeps: missingDeps,
        otherBasemapKey: null,
        // SNOW-932: no record, so nothing has ever said this area's
        // content fell short — and nothing could. The fallback answers
        // about TILES alone, which is all it has.
        contentIncomplete: false,
        contentAt: null,
      };
    } catch (_e) {
      return null;
    }
  }

  /**
   * SNOW-1134: `_probeDone`, bounded by `PROBE_BUDGET_MS`.
   *
   * A probe still pending at the budget is abandoned, not cancelled — it
   * may still finish and heal the record, which is harmless — and the
   * caller reads `PROBE_TIMED_OUT`: "could not tell", which never paints
   * 'done'. A rejection reads as `null`, the probe's own "can't tell yet".
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {Promise<Object | null | string>}
   */
  function _boundedProbe(data) {
    /** @type {ReturnType<typeof setTimeout> | undefined} */
    let timer;
    const expiry = new Promise((resolve) => {
      timer = setTimeout(() => resolve(PROBE_TIMED_OUT), PROBE_BUDGET_MS);
    });
    return Promise.race([_probeDone(data).catch(() => null), expiry]).finally(() =>
      clearTimeout(timer),
    );
  }

  /**
   * SNOW-1134: whether `data` is the region the control is showing now.
   *
   * By region id, not object identity: `applyRegion` builds a fresh
   * `regionData` for the same region on every re-apply.
   *
   * @param {{regionId: string}} data
   * @returns {boolean}
   */
  function _isShowing(data) {
    return !!regionData && regionData.regionId === data.regionId;
  }

  /**
   * SNOW-1134: mark `data`'s run as over. Idempotent, and a no-op for a
   * region that is not the running one.
   *
   * @param {{regionId: string}} data
   * @returns {void}
   */
  function _endRun(data) {
    if (runRegionId !== data.regionId) return;
    runRegionId = null;
    runPct = 0;
    runEpoch += 1;
  }

  /**
   * SNOW-1134: claim the one run for `data`'s region — synchronously, before
   * the caller's first await, so a second tap finds it taken.
   *
   * @param {{regionId: string}} data
   * @returns {void}
   */
  function _beginRun(data) {
    runRegionId = data.regionId;
    runPct = 0;
    runEpoch += 1;
  }

  /**
   * SNOW-1134: paint a finished run's outcome — onto its own region only.
   *
   * When the user has moved to another region (or to none) meanwhile, the
   * outcome is not theirs to see: the control is re-rendered for what is
   * selected now instead, which also re-enables a start state `setState`
   * announced disabled while the run was going.
   *
   * @param {{regionId: string, summary: Object}} data
   * @param {string} state
   * @returns {void}
   */
  function _settleRun(data, state) {
    _endRun(data);
    if (_isShowing(data)) {
      setState(state, data.summary);
      return;
    }
    renderControl();
  }

  /**
   * SNOW-1134: the runner's `paint` for a run on `data`'s region.
   *
   * Progress is remembered whichever region is showing, so reselecting the
   * running region shows its fill where it is; it reaches the roundel only
   * while that region is the one on screen. Every state but 'busy' is the
   * runner settling the run (a refused pre-flight, a declined eviction), so
   * it ends the run too.
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {function(string, number=): void}
   */
  function _runPainter(data) {
    return (nextState, pct) => {
      if (nextState === 'busy') {
        runPct = pct || 0;
        if (_isShowing(data)) setState(nextState, data.summary, pct);
        return;
      }
      _settleRun(data, nextState);
    };
  }

  /**
   * Paint `state` onto the download icon: data-download-state, the
   * identity-colour attribute, the busy fill percentage, and an
   * aria-label/title carrying the region's size.
   *
   * @param {string} state - 'no-region' | 'idle' | 'busy' | 'done' |
   *   'error' | 'disabled' | 'offline' | 'other-basemap' | (SNOW-749)
   *   'signin' | (SNOW-844) 'incomplete' | (SNOW-924) 'partial'.
   *   SNOW-932 adds 'partial' to this list rather than the state itself:
   *   it has been painted since SNOW-924 and went unlisted because it was
   *   only ever transient — a paint the next render erased. It is now
   *   derived by `_probeDone` from the record, like every other state
   *   here, which is exactly what makes it worth naming.
   * @param {{mb: number, count: number}} [summary] The region's download
   *   summary, as the API computed it (`data.summary`) — omitted only by
   *   'no-region', which has no region to size. SNOW-843/SNOW-868: priced
   *   here, so the figure the user reads is the one the download will
   *   actually spend — a two-source basemap fetches two tiles per cell of
   *   ground, and a national basemap's tiles are fatter than the default
   *   one's. The whole summary rather than its `mb` because the tile
   *   COUNT is what the per-basemap price multiplies; `mb` alone has the
   *   documents allowance folded into it, and scaling that inflates the
   *   allowance too.
   * @param {number} [pct] - Only meaningful for state 'busy'.
   * @param {string} [basemapKeyOverride] - SNOW-645: overrides the
   *   colour `data-basemap-key` would otherwise take from
   *   `activeBasemapKey()`. Only 'other-basemap' passes this — its whole
   *   point is showing the OTHER basemap's colour, the one that actually
   *   holds the tiles, not the one currently on screen. An explicit
   *   override rather than `setState` inferring it from `state`, so state
   *   and "whose colour" can never silently drift apart. `''` (a
   *   pre-SNOW-645 record with no stored key) is deliberately falsy here,
   *   same as `activeBasemapKey()` returning `null` — both clear the
   *   attribute rather than write an empty one.
   * @param {string | null} [contentAt] - SNOW-1139: when the area's
   *   bulletins were last fetched. Only 'done' and 'partial' read it, and
   *   only to date the label when it is an earlier day than today —
   *   today's, or none, keeps the undated label.
   * @returns {void}
   */
  function setState(state, summary, pct, basemapKeyOverride, contentAt) {
    const core = self.pwaBasemapDownloadCore;
    // SNOW-843: one funnel for every caller's `data.summary`, so no surface
    // can show the unpriced figure. Unresolved sources (style still
    // settling) leave it untouched — see `sourceScaledMb`. 'no-region'
    // passes no summary at all and reads no size, so there is nothing to
    // price for it.
    const rawMb = summary ? summary.mb : undefined;
    // SNOW-1478: priced on the maps this region's download saves.
    const mb =
      core && summary
        ? downloadScaledMb(rawMb, _regionKeys(regionData), summary.count, _regionBeyond(regionData))
        : rawMb;
    btn.dataset.downloadState = state;
    // SNOW-645: paint the roundel with the ACTIVE basemap's identity colour
    // (map.css's data-basemap-key override) by default — `_probeDone`
    // builds its cached-tiles check from the active template, so 'done'
    // already means "downloaded under the basemap showing now", and the
    // two can never disagree. 'other-basemap' is the one exception: see
    // `basemapKeyOverride` above.
    const basemapKey =
      basemapKeyOverride !== undefined ? basemapKeyOverride : activeBasemapKey();
    if (basemapKey) {
      btn.dataset.basemapKey = basemapKey;
    } else {
      delete btn.dataset.basemapKey;
    }
    // Non-runnable states are announced as disabled rather than removed, so
    // the control keeps its place in the stack (see renderControl). 'idle',
    // (SNOW-568) 'error' and (SNOW-645) 'other-basemap' are the actionable
    // states — handleClick returns immediately for every other one,
    // including 'busy' (a run is already going), so those are announced as
    // disabled too.
    //
    // SNOW-1130: 'done' and 'partial' are actionable. SNOW-924 made a tap on
    // either refresh the area's bulletins and weather, but they stayed on
    // the disabled side of this list — and the region sheet's proxy, the
    // only download button a phone shows, drops every press while the
    // roundel says aria-disabled. A green or amber icon did nothing. Only
    // while the network is in use, though: offline the area stays painted
    // done/partial (it is still on the device) but a refresh cannot run,
    // so announcing a press would promise an action that is not there.
    //
    // SNOW-749: 'signin' is actionable too — the tap navigates to the
    // sign-in page. Announcing it as disabled would be the same mistake as
    // hiding the control: the visitor CAN act on it, they just get a
    // different outcome than a signed-in one does.
    const refreshable = (state === 'done' || state === 'partial') && networkInUse();
    // SNOW-1134: another region's run is in flight, and `handleClick`
    // refuses a second one — see `runRegionId`. 'signin' still navigates.
    const blocked = runRegionId !== null && state !== 'signin';
    btn.setAttribute(
      'aria-disabled',
      !blocked &&
        (state === 'idle' ||
        state === 'error' ||
        state === 'other-basemap' ||
        // SNOW-844: 'incomplete' is actionable — the tap repairs the
        // missing documents. A warning the user cannot act on is worse
        // than no warning, and this one has a one-tap remedy.
        state === 'incomplete' ||
        refreshable ||
        state === 'signin')
        ? 'false'
        : 'true',
    );
    // Busy progress renders as a bottom-up fill of the roundel (map.css),
    // driven by --download-progress rather than a numeric readout.
    if (state === 'busy') {
      btn.style.setProperty('--download-progress', `${pct || 0}%`);
    } else {
      btn.style.removeProperty('--download-progress');
    }
    // SNOW-620/SNOW-645: every label below is server-translated into
    // map-strings-template (_map_embed.html) and read back via MAP_STRINGS
    // (map_state.js) — makemessages cannot see a JS string literal, so
    // these used to ship as English to every locale regardless of the
    // visitor's own. See MAP_STRINGS' own module-header note, and
    // bin/i18n-lint's widened check for why nothing caught it here sooner.
    //
    // The control is permanently in the bottom-right stack rather than
    // appearing beside the region name, so it can be read with nothing
    // selected — and it no longer sits next to the name that told the user
    // which region it meant. Every label therefore has to say so itself.
    //
    // 'no-region' covers two distinct causes that the old hidden-icon
    // behaviour let us conflate: nothing is focused, or the focused region
    // has no precomputed download summary (properties.download is null —
    // compute_basemap_download hasn't run for it). The control is always
    // on screen now, so a single label would be wrong in one of the two
    // cases — hence two distinct strings, not one templated by a boolean.
    //
    // 'other-basemap': named when the OTHER basemap's picker label is
    // known (a real basemapKey), unnamed for a pre-SNOW-645 record (an
    // empty-string basemapKey, read off `_probeDone`) — never interpolates
    // an empty name into the named string.
    const otherBasemapName = state === 'other-basemap' ? basemapLabel(basemapKey) : '';
    // SNOW-1139: the day this area's bulletins were fetched, when it is not
    // today — '' otherwise, and then the undated label stands. A done area
    // from last week read exactly like one from this morning, and the
    // difference is the whole reason to tap it.
    const stamp = self.pwaCachedStampCore;
    const contentDay =
      stamp && contentAt && stamp.isBeforeToday(contentAt) ? stamp.formatDay(contentAt) : '';
    const text = {
      'no-region': currentRegionId
        ? MAP_STRINGS['download-no-region-unavailable']
        : MAP_STRINGS['download-no-region-select'],
      idle: _idleLabel(mb, summary),
      busy: self.pwaStrings.interpolate(MAP_STRINGS['download-busy'], { pct: `${pct || 0}%` }),
      // SNOW-924: the tap on a done area updates its content rather than
      // downloading it again, so the label has to say so. The refresh
      // glyph carries that to someone looking at the roundel; this carries
      // it to a screen reader, which sees no glyph at all.
      done: contentDay
        ? self.pwaStrings.interpolate(MAP_STRINGS['download-done-dated'], { date: contentDay })
        : MAP_STRINGS['download-done'],
      // SNOW-924: one half of the run landed. Names WHICH half, because
      // "partly downloaded" would leave a reader guessing whether the map
      // draws. It does — the bulletins are what is behind.
      partial: contentDay
        ? self.pwaStrings.interpolate(MAP_STRINGS['download-partial-dated'], { date: contentDay })
        : MAP_STRINGS['download-partial'],
      // SNOW-844: the tiles are all here; the style, sprite or TileJSON
      // that lets the map draw them is not. Says what is wrong AND what
      // the tap does, because the state is unfamiliar and the remedy is
      // cheap — this is not a re-download.
      incomplete: MAP_STRINGS['download-incomplete'],
      // SNOW-568: the toast carries the reason; the roundel just has to
      // say the run failed and is retryable.
      error: MAP_STRINGS['download-error'],
      disabled: MAP_STRINGS['download-disabled'],
      // Offline-integrity: no downloading of layers while offline.
      offline: MAP_STRINGS['download-offline'],
      'other-basemap': otherBasemapName
        ? self.pwaStrings.interpolate(MAP_STRINGS['download-other-basemap'], {
            basemap: otherBasemapName,
          })
        : MAP_STRINGS['download-other-basemap-unnamed'],
      // SNOW-749: carries no size. The figure answers "is this worth
      // downloading", which is not the question in front of a visitor who
      // cannot start a download at all yet.
      signin: MAP_STRINGS['download-signin'],
    }[state];
    btn.setAttribute('aria-label', text);
    btn.title = text;
  }

  /**
   * SNOW-1072: the idle label — the region's size, and on a device that
   * includes terrain data, what that adds, as its own clause.
   *
   * @param {number} mb The basemap download's priced size.
   * @param {Object|undefined} summary The region's download summary.
   * @returns {string}
   */
  function _idleLabel(mb, summary) {
    const terrainMb = summary && _runIncludesTerrain() ? _regionTerrainMb(regionData) : 0;
    // SNOW-1453: names 3D data only where the run would pin the elevation
    // tiles, the 3D basemap; the figure follows the same rule.
    const key = downloadPinsElevation(_regionKeys(regionData)) && MAP_STRINGS['download-idle-terrain-3d']
      ? 'download-idle-terrain-3d'
      : 'download-idle-terrain';
    if (terrainMb > 0 && MAP_STRINGS[key]) {
      return self.pwaStrings.interpolate(MAP_STRINGS[key], {
        mb: mb,
        terrain: terrainMb,
      });
    }
    return self.pwaStrings.interpolate(MAP_STRINGS['download-idle'], { mb: mb });
  }

  // SNOW-611: the shared retry-when-the-style-settles callback — see
  // `makeStyleSettleRetry`. SNOW-522's custom-area control carried a
  // byte-identical copy of this; SNOW-634 deleted its own use of it —
  // that control's "done" no longer depends on the active basemap's tile
  // template at all (see mapCustomDownloadControlInit's `_renderControl`).
  const _retryWhenStyleSettles = makeStyleSettleRetry(() => renderControl());

  /**
   * (Re)probe the control against the current regionData. A stale async
   * resolution (regionData changed, or a run started, while the probe was
   * in flight) is discarded rather than clobbering a newer state.
   *
   * With no region focused this used to set btn.hidden, which made the
   * bottom-right stack grow and shrink under the user as regions were
   * selected and deselected — and, once the control moved into that stack,
   * would have read as the feature disappearing rather than being
   * unavailable. It now paints the inert 'no-region' state instead and the
   * control keeps its slot.
   *
   * @returns {Promise<void>}
   */
  async function _renderControl() {
    const data = regionData;
    if (!data) {
      setState('no-region');
      return;
    }
    // SNOW-1134: the running region shows its run, at the progress it last
    // reported — and only that region. This used to be a bare return on a
    // painted 'busy', which left the running region's fill on every region
    // selected after it.
    if (runRegionId === data.regionId) {
      setState('busy', data.summary, runPct);
      return;
    }
    // SNOW-843: the ceiling applies to what the download would actually
    // spend, not to the server's per-tile figure — a region under it on a
    // single-source basemap can be over it on a two-source one, and the
    // runner's own budget pre-flight would refuse the run anyway. Better
    // the control says so before the tap than after it.
    const core = self.pwaBasemapDownloadCore;
    const scaledMb = core
      ? downloadScaledMb(data.summary.mb, _regionKeys(data), data.summary.count, _regionBeyond(data))
      : data.summary.mb;
    // The ceiling is the DEVICE's, so `data.summary.over_ceiling`
    // — computed server-side against a constant, because the server cannot
    // see a device — is no longer what disables this control. A region that
    // flag calls too large is downloaded anyway on a phone with the room
    // for it; the stored flag stays in the payload and the admin as the
    // sizing signal it always was.
    // SNOW-1072: terrain data, when this device includes it, is part of
    // what the download spends and so part of what the ceiling judges.
    const terrainMb = _runIncludesTerrain() ? _regionTerrainMb(data) : 0;
    if (core && scaledMb + terrainMb > basemapDeviceCeilingMb()) {
      setState('disabled', data.summary);
      return;
    }
    // SNOW-583: `_probeDone` can now be a network round trip (its fallback
    // fetch, when there's no stored record for this region), where it used
    // to be a single synchronous cache read wrapped in one await. Without
    // this, a slow probe would leave the PREVIOUSLY-focused region's
    // `done` painted on screen for the whole of that round trip — this
    // region hasn't been checked yet, so it must not borrow the last
    // region's answer.
    setState(networkInUse() ? gateState('idle') : 'offline', data.summary);
    const epoch = runEpoch;
    const probe = await _boundedProbe(data);
    // SNOW-1134: a run started or settled while this probe was out. Its
    // outcome is the newer paint, and a probe begun before it must not
    // land on top — whoever settled the run re-renders if it needs to.
    if (regionData !== data || epoch !== runEpoch) return;
    // SNOW-1134: the probe hung past its budget. The interim paint above
    // stands — this region's size, never 'done' — and no retry is queued:
    // the next trigger probes afresh, bounded again.
    if (probe === PROBE_TIMED_OUT) return;
    // "Can't tell yet" (null): paint the actionable idle state so the icon
    // still carries this region's size, but come back once the style has
    // settled — the region may well already be downloaded.
    if (probe === null || typeof probe !== 'object') {
      setState(networkInUse() ? gateState('idle') : 'offline', data.summary);
      _retryWhenStyleSettles();
      return;
    }
    const { done, missingDeps, otherBasemapKey, contentIncomplete, contentAt } = probe;
    // SNOW-1583: what the record's last run left. `usable` is amber — the
    // map is here, something else is not — and `unusable` red: the map is
    // not whole (a tile, the base layer below it), so the area does not
    // work offline yet, and the tap downloads it again.
    const outcome = probe.outcome || null;
    // Offline-integrity: a region already downloaded (done) still reads as
    // the green offline circle; one that isn't can't be fetched now, so it
    // shows the offline-disabled state instead of an actionable idle —
    // including SNOW-645's 'other-basemap', which is just as much "start a
    // new download" as 'idle' is, and so just as unavailable offline.
    //
    // SNOW-844: and 'incomplete' with them, for the same reason — a repair
    // is a download, of four documents rather than four hundred tiles, and
    // the worker refuses it exactly as it refuses any other. Information is
    // lost by saying 'offline' instead of 'incomplete' here, but nothing is
    // misstated: 'offline' does not claim the area is fine, which is what
    // the false 'done' this ticket removes did. The honest state arrives
    // with the signal that makes it actionable.
    if (!networkInUse() && !done) {
      setState('offline', data.summary);
      return;
    }
    // SNOW-932: the tiles and the render set are all here, and the run
    // that fetched them did NOT get the content — a stored fact on the
    // record, not a guess. Before the `done` branch, because it is the
    // same area seen more precisely: `done` would be true and would paint
    // over the shortfall, which is exactly the defect this ticket closes.
    // SNOW-924 painted 'partial' and stored nothing, so the next render —
    // and `renderControl` runs on `snowdesk:connectivity-changed`, the
    // very event a flapping signal fires — repainted it green.
    //
    // Deliberately AFTER the offline guard above, which does not fire for
    // a `done` area, so an amber area offline reads amber exactly as a
    // green one reads green. `handleClick` already repaints 'offline' when
    // a 'partial' tap has no network, so the tap is honest either way.
    // SNOW-1139: both pass the record's `contentAt`, which `setState`
    // dates in the label when it is from an earlier day.
    if (done && outcome === 'unusable') {
      setState('error', data.summary);
      return;
    }
    if (done && (contentIncomplete || outcome === 'usable')) {
      setState('partial', data.summary, undefined, undefined, contentAt);
      return;
    }
    if (done) {
      setState('done', data.summary, undefined, undefined, contentAt);
      return;
    }
    // SNOW-844: the tiles are all here and something the map needs to draw
    // them is not — the style document, a vector source's TileJSON, or the
    // sprite. Its own state, not 'error' (nothing failed; this is usually
    // an area downloaded before SNOW-843 ever fetched a TileJSON) and not
    // 'idle' (offering a whole re-download for four small documents wastes
    // the user's data and their time). The tap repairs.
    //
    // Deliberately NOT passed through `gateState`: this area is already on
    // this device, and finishing it is not starting a new download. Gating
    // it would leave a signed-out visitor holding a permanently blank map
    // with the one control that could fix it refusing to.
    // SNOW-1473: and the same for the Winter map's part past the border.
    if ((missingDeps && missingDeps.length > 0) || probe.beyondShort) {
      setState('incomplete', data.summary);
      return;
    }
    // SNOW-1583: a first download that failed now leaves a record, red.
    if (outcome === 'unusable') {
      setState('error', data.summary);
      return;
    }
    if (otherBasemapKey !== null) {
      // SNOW-749: 'other-basemap' is an INVITATION to start a
      // replacing download ("tap to replace it with this basemap"), so a gated
      // signed-out visitor gets 'signin' instead — the label would
      // otherwise promise an action the tap cannot perform. What is
      // already on disk for the other basemap is unaffected and still
      // reads offline; only the invitation goes.
      if (NEEDS_SIGNIN) {
        setState('signin', data.summary);
        return;
      }
      // SNOW-645: the whole point of this state is showing the OTHER
      // basemap's colour, not the active one — setState's 4th argument
      // overrides its usual activeBasemapKey() inference.
      setState('other-basemap', data.summary, undefined, otherBasemapKey);
      return;
    }
    setState(gateState('idle'), data.summary);
  }

  // SNOW-613: overlapping renders coalesce onto one trailing pass — see
  // `coalesceRenders`. Every trigger below calls this, not `_renderControl`.
  const renderControl = coalesceRenders(_renderControl);

  /**
   * Adopt `regionId` as the focused region: pull its download summary
   * straight off the already-loaded
   * FEATURE_BY_REGION_ID[regionId].properties.download (no fetch) and
   * re-render the icon.
   *
   * @param {string | null} regionId
   * @returns {Promise<void>} Settles once the render — including any
   *   trailing pass it joined — has painted.
   */
  function applyRegion(regionId) {
    currentRegionId = regionId;
    const feature = regionId ? FEATURE_BY_REGION_ID[regionId] : null;
    const summary = (feature && feature.properties && feature.properties.download) || null;
    regionData = summary ? { regionId: regionId, summary: summary } : null;
    // SNOW-1134: returned, so a caller can await the settled paint.
    return renderControl();
  }

  /**
   * SNOW-844: refetch the render dependencies this region is missing.
   *
   * What a tap on 'incomplete' does. The missing list is re-derived here
   * rather than stashed when the state was painted: the paint may be
   * minutes old, another area's download may have landed the sprite in
   * the meantime, and a repair that fetches a URL already on disk is a
   * request spent saying nothing. `_probeDone` is one pinned-cache walk,
   * which is what the roundel pays on every render anyway.
   *
   * The record's `deps` is healed by the re-probe that follows, not
   * written here: `_probeDone`'s heal only writes a list the cache has
   * just been found to hold, which after a successful repair it has.
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {Promise<void>}
   */
  async function handleRepair(data) {
    // SNOW-1134: claimed before the probe's await, so a second tap — or a
    // tap on another region — finds a run in flight.
    _beginRun(data);
    const probe = await _boundedProbe(data);
    const missing = (probe && typeof probe === 'object' && probe.missingDeps) || [];
    // SNOW-1473: everything else is here and the part past the border is
    // short: mended by the delta Sync runs (`_addBeyondPart`).
    if (missing.length === 0 && probe && typeof probe === 'object' && probe.beyondShort) {
      await _repairBeyondPart(data);
      return;
    }
    if (missing.length === 0) {
      // The fault fixed itself between the paint and the tap — another
      // area's download, or a browse that recached the document. Settle on
      // whatever the probe now says rather than dispatching a no-op run.
      // SNOW-1134: a probe that timed out lands here too, and nothing has
      // been fetched, so the same settle is the honest one.
      _endRun(data);
      renderControl();
      return;
    }
    const core = self.pwaBasemapDownloadCore;
    const areaId = core ? core.areaIdForRegion(data.regionId) : '';
    await repairPinnedDownload({
      areaId: areaId,
      urls: missing,
      // SNOW-1582: finishing an incomplete download is a Retry.
      runKind: 'complete',
      paint: _runPainter(data),
      finish: async (result, { core: runCore, parts, retryable }) => {
        // SNOW-1583: what the repair fetched is the map's, laid over the
        // record (`mergeRun`), so the area's dot follows it.
        await _stampAreaRun(areaId, data.regionId, { parts: parts, retryable: retryable });
        // A partial, vacuous or absent result must not claim the area now
        // renders.
        if (result && !result.cancelled && runCore && runCore.fetchLanded(parts)) {
          // End the run FIRST: `_renderControl` repaints the running
          // region as its run (that guard is what stops a basemap switch
          // or a connectivity flip clobbering a download's progress fill),
          // so a re-render dispatched before this would paint 'busy' again
          // and leave the roundel spinning for good.
          _endRun(data);
          // Re-probe rather than paint 'done' outright: the repair proves
          // the documents landed, and the probe is what confirms the whole
          // area — tiles included — and heals the record's `deps` from a
          // list it has just verified. SNOW-1134: and it paints whichever
          // region is showing now, which need not be this one.
          await renderControl();
        } else {
          _settleRun(data, 'error');
          revealBasemapDownloadError(
            result ? result.reason : null,
            'region',
            // SNOW-1331: the worker's failed urls, for diagnostics.
            result ? result.failures : null,
            // SNOW-1582: the area whose log View log opens.
            areaId,
          );
        }
        // The layers menu is a live cache-state dashboard, and this run
        // changed what is on disk — same post-run refresh a download does.
        window.pwaLayerSyncStatus?.refresh();
      },
    });
  }

  /**
   * SNOW-1473: a tap on 'incomplete' for a region whose part past the
   * border is short — the urls it lacks fetched, or the part added to one
   * saved before it, by `_addBeyondPart`, Sync's own delta, under its
   * budget checks. The roundel shows the run's progress; a refusal or a
   * failure says so as a failed repair does.
   *
   * @param {{regionId: string, summary: Object}} data
   * @returns {Promise<void>}
   */
  async function _repairBeyondPart(data) {
    const core = self.pwaBasemapDownloadCore;
    const areaId = core ? core.areaIdForRegion(data.regionId) : '';
    const paint = _runPainter(data);
    paint('busy', 0);
    let added = null;
    try {
      const record = await _storedRegionRecord(data.regionId);
      added = record
        ? await _addBeyondPart(
            areaId,
            { record: record, regionId: data.regionId },
            { onProgress: (done, total) => paint('busy', total > 0 ? Math.round((done / total) * 100) : 0) },
          )
        : null;
    } catch (_err) {
      added = null;
    }
    if (added && (added.status === 'ok' || added.status === 'none')) {
      // As `handleRepair`: end the run first, then re-probe, which
      // confirms the whole area and paints whichever region shows now.
      _endRun(data);
      await renderControl();
    } else {
      _settleRun(data, 'error');
      const reason = added && (added.reason === 'budget' || added.reason === 'quota') ? added.reason : null;
      revealBasemapDownloadError(reason, 'region', null, areaId);
    }
    window.pwaLayerSyncStatus?.refresh();
  }

  /**
   * SNOW-924: move a region's content stamp, and nothing else.
   *
   * A read-modify-write rather than a call to `_recordRegionDownload`,
   * because that function rebuilds the whole record from a run's own
   * outputs — the tile sources, the band, the byte total — and a refresh
   * has none of those. It fetched bulletins; the tiles it did not touch
   * must keep the figures the run that fetched them wrote.
   *
   * SNOW-932: the single writer for BOTH content outcomes on an existing
   * record, rather than a stamp-on-success with the failure left in the
   * DOM. One function because the two writes are exactly complementary and
   * must not be able to disagree — a record carrying both a fresh
   * `contentAt` and a live `contentIncomplete` would be saying two things
   * at once, and the roundel reads the second.
   *
   * @param {string} regionId
   * @param {boolean} complete Whether the content half landed in full.
   *   `true` sets `contentAt` and **deletes** `contentIncomplete` — deleted
   *   rather than set to `false`, because absence is the one
   *   representation of "nothing wrong" and a `false` here would make this
   *   record disagree with every record written before the field existed.
   *   `false` sets `contentIncomplete` and leaves `contentAt` ALONE: it
   *   records the last time this area's content was fetched in full, and a
   *   run that fell short did not change that.
   * @param {Object|null} [expectation] SNOW-1308: the reader's own things
   *   the sync expected, stamped on success.
   * @returns {Promise<void>} Best-effort, like every other write here: a
   *   failed stamp costs a stale timestamp, not a download.
   */
  async function _stampRegionContent(regionId, complete, expectation) {
    if (!window.pwaDb) return;
    // SNOW-1308: the one stamping rule every content sync shares — the
    // Manage downloads sheet's and `/offline/`'s too — which also stamps
    // the reader's own things this sync expected (`expectation`, from
    // `assembleAreaContentURLs`) so the `/offline/` panels can name them.
    const core = self.pwaBasemapDownloadCore;
    try {
      // SNOW-959: read and write on ONE transaction. This row is a whole
      // ARRAY rewritten to change one entry, and it now has three writers
      // across two pages a user can have open at once — so a `get` then a
      // `put` loses whichever change lands first. See `readModifyWrite`'s
      // docstring; its `mutate` must stay synchronous, which is why the
      // clock below is read inside it rather than awaited anywhere.
      await window.pwaDb.readModifyWrite('meta:app', DOWNLOADED_REGIONS_KEY, (row) => {
        const existing = Array.isArray(row && row.value) ? row.value : [];
        let touched = false;
        const next = existing.map((entry) => {
          if (!entry || entry.region_id !== regionId) return entry;
          touched = true;
          // `contentIncomplete` is deleted rather than assigned `undefined`
          // inside the helper: this record is serialised into IndexedDB,
          // and an explicit `undefined` would survive as a present key on
          // some paths.
          return core.stampContentRecord(entry, complete, expectation || null);
        });
        // `undefined` commits nothing, which is what the old early return
        // did — and now does it without having opened a write at all.
        if (!touched) return undefined;
        return { key: DOWNLOADED_REGIONS_KEY, value: next };
      });
    } catch (_e) {
      // See `_recordRegionDownload` — IndexedDB writes here never surface.
    }
  }

  /**
   * SNOW-1134: dispatch a run, ending it if the dispatch itself throws.
   *
   * A run is otherwise ended by its own outcome (`finish`, or a runner
   * paint that settles it). One whose setup threw — a rejected record
   * read, a content plan that blew up — reaches neither, and a run that
   * never ends refuses every tap on every region for the rest of the page.
   *
   * @param {{regionId: string}} data
   * @param {function(): Promise<void>} dispatch
   * @returns {Promise<void>}
   */
  async function _guardRun(data, dispatch) {
    try {
      await dispatch();
    } catch (err) {
      _endRun(data);
      renderControl();
      throw err;
    }
  }

  /**
   * SNOW-924: refresh a downloaded region's CONTENT — the perishable half.
   *
   * What a tap on a done roundel now does. The tiles are a fixed grid over
   * fixed ground and cannot have changed; the bulletins are new every day.
   * So this re-fetches the bulletins, the weather and the overlay feeds
   * inside the boundary, and leaves several megabytes of tiles alone.
   *
   * Goes through `repairPinnedDownload`, never `runPinnedDownload`, for
   * SNOW-844's reason and it applies here more strongly: `run`'s
   * pre-flight exists to guard a several-hundred-tile download, and its
   * eviction confirm can destroy ANOTHER area to make room. Asking someone
   * to delete Verbier so that Zermatt's bulletin can be updated would be
   * absurd. A handful of HTML pages needs none of that machinery.
   *
   * @param {Object} data The focused region's control data.
   * @returns {Promise<void>}
   */
  // SNOW-1130: true from a refresh tap until `handleRefresh` returns. The
  // run's own 'busy' paint guards the rest of it; this covers the awaits
  // before that paint lands.
  let refreshInFlight = false;

  async function handleRefresh(data) {
    // SNOW-1134: see `handleRepair` — claimed before the first await.
    _beginRun(data);
    const core = self.pwaBasemapDownloadCore;
    const areaId = core ? core.areaIdForRegion(data.regionId) : '';
    const record = await _storedRegionRecord(data.regionId);
    // SNOW-1582: a refresh is a `sync` in the area's log, and its entry
    // begins BEFORE the content plan is asked for, so a plan request that
    // fails (`fetchAreaJson`, the tours) lands on this run rather than on
    // none. The repair below joins it; this function ends it.
    const runLog = record && areaId ? self.pwaDownloadRunLog || null : null;
    const ownsLog =
      !!runLog && runLog.begin(areaId, 'sync', { name: regionName(data.regionId) || data.regionId });
    /** @param {'ok'|'failed'} outcome */
    const endLog = (outcome) => {
      if (runLog && ownsLog) return runLog.end(areaId, outcome);
      if (runLog) runLog.leave(areaId);
      return Promise.resolve();
    };
    if (runLog) runLog.open(areaId, 'content-plan');
    // The record is where the boundary comes from — a region stores `z`,
    // not a bbox (SNOW-583) — so without one there is nothing to resolve
    // the content against. Settle on whatever the probe says instead of
    // dispatching a run with an empty list, which `repair` treats as a
    // failure and would paint 'error' over a working area.
    // SNOW-932: the pair, not a bare list — `short` says the plan itself
    // was assembled against an incomplete country set, so a refresh that
    // fetches every url it was given still has not made this area whole.
    let content;
    try {
      content = record ? await assembleAreaContentURLs(record) : { urls: [], short: false };
    } catch (err) {
      await endLog('failed');
      throw err;
    }
    const urls = content.urls;
    if (runLog) {
      await runLog.stage(areaId, 'content-plan', {
        planned: urls.length,
        ok: urls.length,
        reason: content.short ? 'short' : null,
      });
    }
    if (urls.length === 0) {
      // SNOW-932 review: a WHOLE plan that resolves to no urls is a
      // complete answer about this boundary, not a failed refresh, so it
      // clears a flag an earlier short plan set. Without this the roundel
      // kept its 'partial' paint and the tap that is supposed to be its
      // remedy did nothing at all — a dead control, which is worse than
      // the stale amber it sits on.
      //
      // A SHORT plan cannot speak for the boundary either way, so it
      // clears nothing — and SNOW-953 makes it RECORD the shortfall here
      // rather than merely decline to clear one. A short plan used to
      // still name the countries that did load, so it went down the
      // repair path below and was stamped there; with the whole selection
      // behind one endpoint (`/api/area-content/`), an endpoint that
      // cannot be read yields an EMPTY plan, which lands here. Leaving
      // the record alone would let the `renderControl` below read whole
      // tiles off the probe and paint 'done' over a shortfall that is
      // still there — the exact repaint SNOW-932 closed.
      await _stampRegionContent(data.regionId, !content.short, content.items);
      // SNOW-1583: and what the plan counted itself — a failed planning
      // request is a failure of every part it would have fed.
      await _stampAreaRun(areaId, data.regionId, {
        parts: _withPlanCounts({}, content),
        retryable: _planRetryable(content),
      });
      await endLog(content.short ? 'failed' : 'ok');
      _endRun(data);
      await renderControl();
      return;
    }
    let logEnded = false;
    /** @param {'ok'|'failed'} outcome */
    const endOnce = (outcome) => {
      if (logEnded) return Promise.resolve();
      logEnded = true;
      return endLog(outcome);
    };
    try {
      await _dispatchRefresh(data, areaId, urls, content, endOnce);
    } catch (err) {
      await endOnce('failed');
      throw err;
    }
  }

  /**
   * SNOW-1582: the repair half of `handleRefresh`, split out so the
   * refresh's log can be ended once whichever way the run goes.
   *
   * @param {Object} data The focused region's control data.
   * @param {string} areaId
   * @param {string[]} urls
   * @param {{short?: boolean, items?: Object, entries?: Array<Object>,
   *   counts?: Object, kinds?: string[]}} content
   * @param {function('ok'|'failed'): Promise<void>} endLog
   * @returns {Promise<void>}
   */
  async function _dispatchRefresh(data, areaId, urls, content, endLog) {
    await repairPinnedDownload({
      areaId: areaId,
      // SNOW-1583: the plan's `{url, part}` pairs, so the refresh counts
      // each url to its part.
      urls: content.entries || urls,
      part: 'bulletin',
      paint: _runPainter(data),
      finish: async (result, { core: runCore, parts, retryable }) => {
        // SNOW-1583: the refresh's parts, with what the plan counted
        // itself (the overlay feeds, a failed planning request), laid over
        // the record — only the parts it fetched change.
        const counted = _withPlanCounts(parts, content);
        await _stampAreaRun(areaId, data.regionId, {
          parts: counted,
          retryable: !!retryable || _planRetryable(content),
        });
        // SNOW-932: a short plan is a failed refresh even when every url
        // in it landed. The tally cannot see it — it asks about the list
        // it was handed, and that list is the thing that was wrong.
        const refreshed = !!(
          result &&
          !result.cancelled &&
          runCore &&
          runCore.fetchLanded(parts) &&
          !content.short
        );
        await endLog(refreshed ? 'ok' : 'failed');
        if (refreshed) {
          await _stampRegionContent(data.regionId, true, content.items);
          // End the run before re-rendering, exactly as `handleRepair`
          // does and for the same reason — see its comment.
          _endRun(data);
          await renderControl();
        } else {
          // The tiles are untouched and the map still draws, so this is not
          // 'error': the area is downloaded, its content is behind. That is
          // what 'partial' says, and its remedy is this same tap.
          //
          // SNOW-932: and it is RECORDED before it is painted. Until this
          // ticket the paint was the whole of it, so the next render — on
          // a connectivity change, a region reselect, a style settle —
          // read the probe, saw whole tiles, and painted 'done' over a
          // shortfall that was still there.
          await _stampRegionContent(data.regionId, false);
          _settleRun(data, 'partial');
          revealBasemapDownloadError(
            result ? result.reason : null,
            'region',
            // SNOW-1331: the worker's failed urls, for diagnostics.
            result ? result.failures : null,
            // SNOW-1582: the area whose log View log opens.
            areaId,
          );
        }
        window.pwaLayerSyncStatus?.refresh();
      },
    });
  }

  /**
   * Run the download for the focused region.
   *
   * SNOW-611: the ordered pre-flight, the eviction and the warm-cache
   * dispatch all live in the shared `runPinnedDownload` — this supplies
   * only what is this control's own: how the roundel paints, where the
   * blob comes from, and what a successful run records.
   *
   * SNOW-844: a tap on 'incomplete' is handled first and separately — see
   * `handleRepair`.
   *
   * @returns {Promise<void>}
   */
  async function handleClick() {
    const data = regionData;
    // SNOW-568: 'error' is retryable, so it starts a run like 'idle'.
    // SNOW-645: so is 'other-basemap' — tapping it downloads the region
    // under the ACTIVE basemap, replacing the copy held for the other one.
    // SNOW-871: that is the same branch a same-basemap re-download takes
    // when the template it reads has changed, so this state needs no
    // replacement logic of its own — `beforeWarm` confirms it and
    // `finish` prunes it.
    const state = btn.dataset.downloadState;
    // SNOW-1134: one run at a time — see `runRegionId` for why a tap on
    // another region is refused rather than queued. The running region's
    // own roundel is 'busy', which no branch below acts on either.
    if (runRegionId !== null && state !== 'signin') return;
    // SNOW-844: a repair, before the sign-in gate rather than after it.
    // This region is ALREADY on this device; finishing it is not starting
    // a new download, and the gate is on starting one. Gating it would
    // leave a signed-out visitor holding a blank map with the one control
    // that could fix it sending them to a login page instead. Offline is
    // still refused, below and in `_renderControl` — a repair is a fetch.
    if (state === 'incomplete') {
      if (!data) return;
      if (!networkInUse()) {
        setState('offline', data.summary);
        return;
      }
      await _guardRun(data, () => handleRepair(data));
      return;
    }
    // SNOW-924: a tap on a downloaded area refreshes its content. Beside
    // the repair branch and before the sign-in gate for the same reason —
    // this area is already on the device, and updating it is not starting
    // a new download. 'partial' comes here too: it is a refresh that half
    // landed, and the way out of it is the same tap.
    if (state === 'done' || state === 'partial') {
      if (!data) return;
      if (!networkInUse()) {
        setState('offline', data.summary);
        return;
      }
      // SNOW-1130: one refresh at a time. `handleRefresh` awaits the
      // stored record and the content plan before the run paints 'busy',
      // and until then the control still reads done/partial — so a second
      // tap (two quick presses on the phone proxy) would start a second
      // refresh whose outcome could land over the first's.
      if (refreshInFlight) return;
      refreshInFlight = true;
      try {
        await _guardRun(data, () => handleRefresh(data));
      } finally {
        refreshInFlight = false;
      }
      return;
    }
    // SNOW-1589: in a phone browser a NEW download needs the installed app
    // (docs/decisions/downloads-live-in-the-app-on-phones.md), so the tap
    // opens the install card and starts nothing — signed in or not. After
    // the repair and refresh branches above, which act on an area already
    // on this device, and before the sign-in gate: signing in to Safari
    // first would be wasted on an iPhone, whose Home Screen app signs in
    // on its own.
    if (
      ['idle', 'error', 'other-basemap', 'signin'].includes(state) &&
      window.pwaInstall?.downloadsNeedApp()
    ) {
      window.pwaInstall.offer('download');
      return;
    }
    // SNOW-749: the gate, before anything else. Checked twice on purpose —
    // once on the painted state (the visitor tapped what the label said)
    // and once on NEEDS_SIGNIN itself, which covers a race where a repaint
    // has not landed yet. Neither starts a run; both send the visitor
    // somewhere they can do something about it.
    if (state === 'signin' || NEEDS_SIGNIN) {
      goToSignIn();
      return;
    }
    if (!data || (state !== 'idle' && state !== 'error' && state !== 'other-basemap')) return;
    // Offline-integrity: never start a download offline, even if a race left
    // the icon on 'idle' at the moment of the click. SNOW-748: "offline"
    // includes a mode the user forced while the radio was up — the worker
    // refuses such a run anyway, and a control that dispatches one and paints
    // busy until the refusal comes back is a worse way to say no.
    if (!networkInUse()) {
      setState('offline', data.summary);
      return;
    }

    const core = self.pwaBasemapDownloadCore;
    // `runPinnedDownload` re-reads the core itself and fails the run
    // properly if it is missing; this only needs it for the area id, so a
    // missing core simply yields none and the runner handles the rest.
    const areaId = core ? core.areaIdForRegion(data.regionId) : '';

    // SNOW-871: the two halves of a replacement, held across the run.
    //
    // `replacing` is the record this run is about to supersede — read in
    // `beforeWarm`, which is the last moment it is still the truth, and
    // consumed in `finish` AFTER a successful warm, which is the first
    // moment the old copy is safe to take. Null whenever this run replaces
    // nothing identifiable, which is the common case.
    //
    // `declinedReplace` records that the user said no, so the roundel can
    // be settled back onto the state it was showing. The runner repaints
    // it to a generic 'idle' on refusal, which for this control is a
    // small lie: the region IS downloaded, just for another basemap.
    let replacing = null;
    let declinedReplace = false;
    // SNOW-1072: the record this run supersedes when it carried terrain
    // data, whatever basemap it was for — read in `beforeWarm`, consumed
    // in `finish` after a success. `replacing` cannot stand in for it: it
    // is set only for a basemap change, and a re-download on the same
    // basemap with the opt-in switched off supersedes class tiles too.
    let priorTerrainRecord = null;

    // SNOW-1072: decided once, at the tap — the record stores what this
    // run actually did, whatever the preference says by the time it ends.
    const terrain = _runIncludesTerrain();
    // SNOW-1582: and what the log calls it, read at the same moment.
    const runKind = runKindOverride || 'region';

    // SNOW-1136 review: a framed area, drop zone or restore is running —
    // the shared lock every pinned download takes (`pinnedDownloadBusy`).
    // Refused with the busy toast rather than silently: the roundel shows
    // this region's own state, which is not busy.
    if (typeof pinnedDownloadBusy === 'function' && pinnedDownloadBusy()) {
      revealBasemapDownloadError('busy');
      return;
    }

    // SNOW-1134: claimed before the runner's first await, alongside the
    // synchronous 'busy' paint it makes.
    _beginRun(data);
    await _guardRun(data, () => runPinnedDownload({
      areaId: areaId,
      // SNOW-1137: a region cannot be framed smaller, so a quota/budget
      // refusal reads the region copy.
      kind: 'region',
      // SNOW-1582: the log's name for the run, and the area's.
      runKind: runKind,
      name: regionName(data.regionId) || data.regionId,
      // SNOW-1478: the maps this region's ground needs, which for a Swiss
      // region is Swisstopo whatever is on screen.
      basemapKeys: _regionKeys(data),
      // SNOW-1473: and, past the border on the Winter map, the map there.
      beyond: _regionBeyond(data),
      mb: data.summary.mb,
      terrain: terrain,
      terrainMb: terrain ? _regionTerrainMb(data) : 0,
      // SNOW-868: the tile count is what the per-basemap price multiplies —
      // see the runner's own `count` note.
      count: data.summary.count,
      // This control's roundel carries the region's size in every state,
      // so the shared runner's (state, pct) pair is widened here.
      paint: _runPainter(data),
      loadBlob: async () => {
        const url = '/api/region-basemap-tiles/?id=' + encodeURIComponent(data.regionId);
        // SNOW-1582: the tile list's request is the `plan` stage's, and its
        // failure — a rejected fetch, a status — is named on the log before
        // the runner ends the run as `blob-failed`.
        let response;
        try {
          response = await fetch(url);
        } catch (err) {
          self.pwaDownloadRunLog?.fetchFailed('plan', url, { error: err }, areaId);
          throw err;
        }
        if (!response.ok) {
          self.pwaDownloadRunLog?.fetchFailed(
            'plan',
            url,
            { status: response.status, why: 'other', detail: 'status' },
            areaId,
          );
          throw new Error(`region-basemap-tiles ${response.status}`);
        }
        return response.json();
      },
      // SNOW-632: a region's pinned bucket is keyed on the region id ALONE
      // (see `_recordRegionDownload`'s docstring), so downloading the same
      // region under a DIFFERENT basemap replaces the copy already there —
      // leave both and the bucket's real size stops matching what gets
      // recorded, and `planBasemapDownloadBudget` under-charges the area
      // for it. `tileSources` is what the runner is about to build THIS
      // run's URLs from, so the comparison and the fetch can never
      // disagree about which basemap is active.
      //
      // SNOW-871 rewrote both halves of how that replacement happens.
      //
      // This step used to DELETE the whole bucket here, before a single
      // tile of the replacement had been fetched, and without asking. Two
      // faults, and the second is the one the ticket is named for: a run
      // that then failed — no signal in the car park, the very moment this
      // matters — left the user with neither the old copy nor a new one.
      // The delete is gone from here; `finish` prunes the old basemap's
      // urls out from under the new ones once the run has actually
      // succeeded, and prunes NOTHING otherwise.
      //
      // What is left here is the question. It is asked only when there is
      // something real to lose (a record for another basemap whose tiles
      // are still on disk), and answering "no" refuses the run outright —
      // the runner treats a `false` from this hook exactly as it treats a
      // declined eviction.
      beforeWarm: async (_blob, _evictAreaId, tileSources) => {
        const previous = await _storedRegionRecord(data.regionId);
        priorTerrainRecord = previous && previous.terrain ? previous : null;
        // SNOW-843: compared as source SETS via `tileSourcesKey`, which is
        // also what makes a pre-SNOW-843 record (a bare template string)
        // still match a single-source basemap it was genuinely fetched
        // under — and correctly MISMATCH a multi-source one, whose bucket
        // holds only the fraction of the tiles that ticket's bug fetched.
        const runCore = self.pwaBasemapDownloadCore;
        const sameBasemap =
          previous &&
          previous.template &&
          runCore &&
          runCore.tileSourcesKey(previous.template) === runCore.tileSourcesKey(tileSources);
        // Nothing on record, or a record naming this very basemap: a plain
        // download or a retry, which replaces nothing the user would miss
        // (`cache.put` overwrites each key in place). A pre-SNOW-632
        // record with no `template` at all lands here too — it names no
        // urls, so there is nothing this run could identify to prune, and
        // `_probeDone` already reads such a record as belonging to the
        // ACTIVE basemap.
        if (!previous || !previous.template || sameBasemap) return true;

        // From here the bucket holds another basemap's copy of this area.
        // It is pruned after a success whether or not the user is asked —
        // a partial leftover is exactly the bloat SNOW-632 set out to
        // remove.
        replacing = previous;

        // Ask only if that copy is genuinely still there. This is the same
        // distinction `_probeDone` makes for the 'other-basemap' state,
        // and deliberately the same instrument: a record whose bucket has
        // since been evicted (browser storage pressure, a Clear Site Data
        // on that origin) is stale, replaces nothing, and must not be
        // dressed up as a loss the user has to weigh.
        const cached = await pinnedBasemapCacheURLs();
        const stillCached =
          !!runCore && runCore.blobFullyCached(previous.template, { z: previous.z }, cached);
        if (!stillCached) return true;

        // A keyless record's basemap can still be named from any other
        // record sharing its template — the same fallback the roundel's
        // own 'other-basemap' label uses, so the banner and the roundel
        // name the same basemap rather than one of them saying "another
        // basemap".
        // Hugo, 12 Nov 2026: a Swiss region held on another map is brought
        // up to date by a Sync, which adds the Swiss map and keeps the
        // copy there. Offer that instead of replacing it; this run starts
        // nothing either way, and the Sync runs in the Downloads sheet,
        // where its progress shows.
        const areaId = runCore.areaIdForRegion(data.regionId);
        const bridge = self.pwaBasemapDownloads;
        if (bridge && typeof bridge.syncAddsSwissMap === 'function' && (await bridge.syncAddsSwissMap(areaId))) {
          replacing = null;
          declinedReplace = true;
          if (await confirmSyncInstead(previous.name || data.regionId)) {
            window.pwaDownloadsManager?.sync(areaId);
          }
          return false;
        }

        const key = previous.basemapKey || (await _basemapKeyForTemplate(previous.template));
        const proceed = await confirmBasemapReplace({
          basemapKey: key || '',
          // `name` is stored on every record this control writes; the
          // region id is the last-resort fallback, for a record written
          // before it was (the same `|| regionId` default
          // `_recordRegionDownload` itself applies).
          name: previous.name || data.regionId,
          bytes: previous.bytes || 0,
        });
        if (!proceed) {
          // Declined: nothing has been CACHED, nothing has been deleted,
          // and nothing must be pruned by a `finish` that will now never
          // run. (One request has gone out — the runner calls `loadBlob`
          // before this hook, so `/api/region-basemap-tiles/` has been
          // read; that is a GET of the tile ranges this run WOULD fetch,
          // it writes nothing, and its ordering predates this ticket.)
          // `handleClick` re-renders once the runner has repainted.
          replacing = null;
          declinedReplace = true;
          return false;
        }
        return true;
      },
      finish: async (
        result,
        blob,
        {
          core: runCore,
          progressFill,
          tileSources,
          basemapKey,
          renderDeps,
          glyphPrefix,
          content,
          elevation,
          basemaps,
          parts,
          retryable,
          gone,
        },
      ) => {
        // "done" (the green offline circle) requires every part to have
        // landed; a run whose map did not land whole must not claim the
        // region is downloaded.
        //
        // SNOW-568: a run that didn't succeed paints 'error' and raises the
        // shared toast, rather than reverting to 'idle' — which was
        // indistinguishable from never having clicked.
        //
        // SNOW-632: `result.cancelled` is checked too — the shared runner's
        // contract permits a cancelled result from ANY caller
        // (basemap_download_runner.js's `finish` docstring), and a
        // cancelled run's `failed` is always 0.
        //
        // SNOW-649: the predicate itself lives in the core, so this control
        // and map_custom_download.js cannot drift apart on what "done"
        // means — since SNOW-1583, `areaOutcome`.
        const cancelled = !!(result && result.cancelled);
        // SNOW-1583: what the run left, part by part (`areaOutcome`):
        // `complete` (green), `usable` (amber — the map is whole, something
        // else is missing) or `unusable` (red — the map is not). It
        // replaced SNOW-649's `downloadSucceeded`, which read one missing
        // tour as a failed download, and SNOW-932's `contentOutcome`.
        //
        // SNOW-748: cancellation is reachable here — toggling the header
        // switch into a forced offline mode aborts an in-flight run — and
        // it is read first: the user asking a run to stop is neither a
        // success nor a failure.
        const run = { parts: parts || {}, retryable: !!retryable, gone: gone || [], goneReplaces: true };
        const outcome = runCore.areaOutcome(run.parts);
        const ok = !cancelled && outcome !== 'unusable';
        // SNOW-924/932: whether the CONTENT half landed in full, which
        // moves the record's `contentAt` — the stamp rule alone now
        // (`contentOutcome`), not what the roundel paints.
        const stamp = runCore.contentOutcome(content);
        const contentComplete = stamp.complete;
        const contentIncomplete = stamp.incomplete;
        // SNOW-570: record what was downloaded before anything is painted.
        // SNOW-583: records the blob's own `z` (the clipped tile set the run
        // actually fetched) rather than a bbox — `_probeDone` reads this
        // record back directly, with no recomputation, so it is exactly
        // right for whatever shape the blob was.
        if (ok) {
          const verified = await downloadVerified(
            areaId,
            { template: tileSources, z: blob.z, band: blob.band || runCore.MICRO_BAND },
            content,
          );
          await _recordRegionDownload(
            data.regionId,
            tileSources,
            blob.z,
            blob.band || runCore.MICRO_BAND,
            result.bytes,
            basemapKey,
            renderDeps,
            glyphPrefix,
            contentComplete ? new Date().toISOString() : null,
            contentIncomplete,
            terrain,
            content && content.items,
            verified,
            elevation,
            basemaps,
            run,
          );
          // SNOW-871: and only NOW is the copy this run replaced safe to
          // take. A failed or cancelled run reaches neither line, so the
          // old basemap's tiles and the record naming them both survive
          // whole — which is what lets `_probeDone` go on reading
          // 'other-basemap' for a region whose replacement never landed.
          //
          // This run's own `glyphPrefix` goes in as well as being recorded
          // above: it is what the prune SPARES, so a device switching
          // between two styles served from one glyph host keeps its
          // labels.
          await _pruneReplacedBasemap(
            areaId,
            replacing,
            blob,
            tileSources,
            renderDeps,
            glyphPrefix,
          );
          await _pruneSupersededTerrain(areaId, priorTerrainRecord, blob, terrain, basemapKey);
        } else if (!cancelled) {
          // SNOW-1583: a run whose map did not land whole. Over a record
          // already here (a re-download), only the parts this run fetched
          // change, and a replacement of a DIFFERENT basemap keeps the old
          // record whole with this run as its `lastRun`. A first download
          // writes a record of its own, `unusable`, in place of the orphaned
          // bucket it used to leave — which is what a background sync
          // retries, and what the row's dot and View log read.
          const previous = await _storedRegionRecord(data.regionId);
          if (previous) {
            await _stampAreaRun(areaId, data.regionId, run, { replaced: !!replacing });
          } else {
            await _recordRegionDownload(
              data.regionId,
              tileSources,
              blob.z,
              blob.band || runCore.MICRO_BAND,
              result ? result.bytes : 0,
              basemapKey,
              renderDeps,
              glyphPrefix,
              null,
              contentIncomplete,
              terrain,
              null,
              null,
              '',
              basemaps,
              run,
            );
          }
        }
        // SNOW-569: await the on-map pulse before flipping the roundel — the
        // two are one gesture, the region finishes filling, pulses, and only
        // then does the icon go green. The control stays 'busy' throughout,
        // which also keeps renderControl from repainting underneath the
        // pulse. A failed run clears the fill without pulsing, so the error
        // state and its toast arrive with no delay.
        await progressFill.finish(ok);
        if (cancelled) {
          // Back to rest, not to error. This can never paint 'done': tiles
          // may well have landed before the worker honoured the cancel, but
          // the region's tile set is incomplete by definition, and the
          // done-probe checks the whole of it. 'offline' is the resting
          // state when the abort came from the network menu's "Offline
          // mode" row — which is the only way to reach this branch today;
          // `renderControl`'s own
          // connectivity listener already ran while this control was still
          // 'busy' (and so early-returned), so the resting paint is this
          // callback's job.
          _settleRun(data, networkInUse() ? 'idle' : 'offline');
        } else if (outcome === 'usable') {
          // SNOW-924: the tiles landed and the content did not. Not 'done',
          // which would claim a completeness this area has not got, and not
          // 'error', which would raise a fault over a map that draws
          // perfectly. 'partial' says the true thing and its remedy — a
          // refresh tap — is the same control.
          //
          // Only reachable when this run HAD content to fetch. An area
          // whose boundary contains nothing, or a shell older than the
          // content phase, reports `total: 0` and settles on 'done' as it
          // always did.
          //
          // SNOW-932: `outcome.incomplete` also catches a run whose tally
          // was clean over a list that was never whole — a country the
          // client could not fetch, so its regions were never listed to be
          // counted (see `assembleAreaContentURLs`). And the record now
          // carries the fact, so this paint survives the next render
          // instead of being repainted green by a probe that could not
          // know.
          //
          // SNOW-1583: amber for anything but the map — a tour, a bulletin,
          // a boundaries feed, the Swiss map — and the toast says it failed,
          // with the log that names what.
          _settleRun(data, 'partial');
          if (Object.keys(run.parts).some((key) => run.parts[key].failed > 0)) {
            revealBasemapDownloadError(
              result ? result.reason : null,
              'region',
              result ? result.failures : null,
              areaId,
            );
          }
        } else if (ok) {
          _settleRun(data, 'done');
        } else {
          _settleRun(data, 'error');
          revealBasemapDownloadError(
            result ? result.reason : null,
            'region',
            // SNOW-1331: the worker's failed urls, for diagnostics.
            result ? result.failures : null,
            // SNOW-1582: the area whose log View log opens.
            areaId,
          );
        }
        // SNOW-505: the warm-cache run has just warmed the shell + pinned
        // basemap caches (the SW's warm-cache handler awaits its
        // cache.put calls before replying, so this re-probe races
        // nothing). Re-probe every sync dot against real cache state so
        // the layers popover reflects the newly-warmed feeds/tiles.
        window.pwaLayerSyncStatus?.refresh();
        // SNOW-570/SNOW-587: and the cached-tiles overlay, so tiles that
        // just finished downloading appear immediately rather than at the
        // next basemap swap or reload.
        window.pwaDownloadedOverlay?.refresh();
      },
    }));

    // SNOW-871: the user declined the replacement, so the run stopped
    // before caching anything (see `beforeWarm` for the one read-only
    // request that does precede the question) and the runner has just
    // repainted the roundel to a generic 'idle'. Settle it back on what it was actually
    // showing — 'other-basemap', in every case that can reach here, since
    // the confirm is only ever raised for a record whose tiles the probe
    // has just found on disk. Awaited rather than fired off, so a caller
    // reading the state after `handleClick` (`startRegionDownload`, and
    // the tests) sees the settled one.
    if (declinedReplace) await renderControl();
  }

  btn.addEventListener('click', () => handleClick());

  document.addEventListener('snowdesk:region-selected', (e) => {
    selectedRegionId = (e.detail && e.detail.region_id) || null;
    applyRegion(selectedRegionId);
  });

  // SNOW-1134: what this device holds changed under the control — an area
  // removed from the Manage downloads sheet, evicted for room, or written
  // by another control. Without this a removed region stayed green until
  // something unrelated repainted it. See `notifyDownloadsChanged`.
  document.addEventListener('snowdesk:downloads-changed', () => renderControl());

  // SNOW-1134: and re-probe when the page comes back. A page restored from
  // the back/forward cache, or a tab returning to the foreground, may have
  // missed every event above while another tab removed or downloaded the
  // area this roundel describes.
  window.addEventListener('pageshow', (e) => {
    if (e.persisted) renderControl();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') renderControl();
  });

  // Per-basemap download state: the "done" probe (_probeDone) keys off the
  // ACTIVE basemap's tile template, so switching basemap changes whether
  // this region reads as downloaded. Re-render on every basemap swap (the
  // main IIFE fires this once the new style's overlays are back) so the icon
  // flips done↔idle to match the basemap you're now on — e.g. download on
  // OpenFreeMap, switch to Swisstopo, and the icon reverts to "download".
  // The device's ceiling is what decides whether this region is offerable,
  // and it is resolved asynchronously — so ask for it once at boot and
  // repaint when it lands. Until then the control sizes against the core's
  // fallback constant, which is the old behaviour rather than a wrong one.
  refreshBasemapDeviceCeiling().then(() => renderControl());

  document.addEventListener('snowdesk:basemap-changed', () => renderControl());

  // Offline-integrity: re-render on every connectivity transition so the
  // icon greys out (offline, not yet downloaded) or becomes actionable
  // again (back online) without needing the region re-selected.
  document.addEventListener('snowdesk:connectivity-changed', () => renderControl());

  // Pick up the homepage's server-rendered default focus once its
  // geojson feature (and download data) has loaded. The initial CH
  // load populates FEATURE_BY_REGION_ID directly in the main IIFE's
  // boot handler (onFirstStyleLoad) WITHOUT dispatching snowdesk:regions-loaded
  // (that event is SNOW-172-lazy-country-load-only) — MAP_READY_PROMISE
  // resolves right after that handler's install step, by which point
  // FEATURE_BY_REGION_ID is populated, so it's the reliable signal for
  // the initial default-region case. snowdesk:regions-loaded is also
  // listened for as a safety net (a deep-linked/default region in a
  // country loaded lazily later), mirroring seasonRibbonInit's own
  // setHighlight listener for that event.
  MAP_READY_PROMISE.then(() => {
    if (currentRegionId) applyRegion(currentRegionId);
  });
  document.addEventListener('snowdesk:regions-loaded', () => {
    if (currentRegionId) applyRegion(currentRegionId);
  });

  if (currentRegionId) applyRegion(currentRegionId);

  /**
   * SNOW-749: focus `regionId` and start its download.
   *
   * The "Download here" path for a region that exists on the user's
   * ACCOUNT but not on this device — the Manage downloads sheet
   * (map_downloads_manager.js) has an area id and a region id, and this
   * control has everything else. Exposed as a bridge rather than
   * reimplemented there for the same reason `window.pwaBasemapDownloads`
   * exists: a second copy of the pre-flight, the eviction and the
   * recording would be free to drift from this one.
   *
   * Awaits a fresh probe before acting: the caller has just come from a
   * list, so this control is very likely still painted for whatever region
   * was last focused, and `handleClick` reads the painted state to decide
   * whether a run is allowed at all.
   *
   * @param {string} regionId
   * @param {{terrain?: boolean}} [options] SNOW-1072: `terrain` is the
   *   account row's own terrain-data choice, which this run repeats in
   *   place of the device's preference. Omitted, the preference decides.
   * @returns {Promise<{started: boolean, reason: string}>} SNOW-863: a
   *   REASON, not just a boolean. `reason` is `''` on success,
   *   `'signin'` when the visitor has been sent to sign in (so the caller
   *   should say nothing — they are already looking at a new page),
   *   `'app'` (SNOW-1589) when this is a phone browser and the install
   *   card has opened instead (say nothing either),
   *   `'unknown-region'` when this page has no geometry for it (a country
   *   that has not been lazily loaded), or the roundel's own settled
   *   state when that state cannot run — `'busy'`, `'done'`,
   *   `'incomplete'`, `'disabled'`, `'offline'`. The caller picks its
   *   message from that; see `map_downloads_manager.js`.
   */
  async function startRegionDownload(regionId, options) {
    if (NEEDS_SIGNIN) {
      goToSignIn();
      return { started: false, reason: 'signin' };
    }
    if (!regionId || !FEATURE_BY_REGION_ID[regionId]) {
      return { started: false, reason: 'unknown-region' };
    }
    // SNOW-1072: in force from the probe on, so the ceiling check that
    // decides whether this region can run prices the same tile families
    // the run will fetch.
    // SNOW-1134: refused BEFORE the control is moved — the one region run
    // in flight is all this page allows (see `runRegionId`), and probing
    // this region first would only repaint the roundel for nothing.
    if (runRegionId !== null) return { started: false, reason: 'busy' };
    // SNOW-1136 review: a framed area, drop zone or restore holds the same
    // shared lock (`pinnedDownloadBusy`).
    if (typeof pinnedDownloadBusy === 'function' && pinnedDownloadBusy()) {
      return { started: false, reason: 'busy' };
    }
    terrainOverride =
      options && typeof options.terrain === 'boolean' ? options.terrain : null;
    runKindOverride = options && options.runKind === 'complete' ? 'complete' : null;
    try {
      // SNOW-1134: awaited through to the settled probe. `renderControl`
      // used to resolve at once when it joined a pass already running, so
      // this read the interim 'idle' painted before any probe — and
      // started a second download of a region already on the device.
      //
      // Review: and re-asserted after it. A selection made while the probe
      // was awaited replaces the shared focus and queues its own trailing
      // pass, which this await now waits for — so without the check the
      // state read and the tap below would act on the region the user
      // just picked, not the one "Download here" asked for. Re-applying
      // is bounded: a user tapping regions faster than a probe settles
      // three times over gets the refusal rather than a loop.
      for (let attempt = 0; attempt < 3 && currentRegionId !== regionId; attempt += 1) {
        await applyRegion(regionId);
      }
      if (currentRegionId !== regionId) return { started: false, reason: 'busy' };
      const state = btn.dataset.downloadState;
      // 12 Nov 2026: 'incomplete' and 'partial' are taps too — the roundel
      // repairs or refreshes them (`handleClick`) — so "Download here" on an
      // area a failed run left behind finishes it rather than answering
      // "couldn't be started here".
      if (
        state !== 'idle' &&
        state !== 'error' &&
        state !== 'other-basemap' &&
        state !== 'incomplete' &&
        state !== 'partial'
      ) {
        // SNOW-863: the refused STATE travels back, because "it did not
        // start" and "here is why" are different facts and the caller
        // could only ever say the first. The state that actually reaches a
        // user here is 'busy' — this control is a single shared roundel, so
        // a second "Download here" while the first run is still going is
        // refused, and the sheet's only message was "Try again", which is
        // untrue: trying again fails identically until the run finishes.
        return { started: false, reason: state || 'unknown' };
      }
      // SNOW-1589: a NEW download on this device needs the installed app on
      // a phone, so in a phone browser it opens the install card instead.
      // Decided after the probe, so an 'incomplete' or 'partial' area the
      // device already holds is still repaired or refreshed ("Sync now").
      if (
        state !== 'incomplete' &&
        state !== 'partial' &&
        window.pwaInstall?.downloadsNeedApp()
      ) {
        window.pwaInstall.offer('download');
        return { started: false, reason: 'app' };
      }
      // `handleClick` reads the focus synchronously on entry, and nothing
      // has been awaited since the check above, so it starts THIS region.
      await handleClick();
      return { started: true, reason: '' };
    } finally {
      terrainOverride = null;
      runKindOverride = null;
      // SNOW-1134: hand the control back to the region the user actually
      // selected. This one was focused only to be probed and started; left
      // on it, the roundel described a region nobody chose — and, once a
      // run started, the selected region's own state never came back.
      // The run itself carries on, painting only while its region shows.
      if (currentRegionId !== selectedRegionId) await applyRegion(selectedRegionId);
    }
  }

  /**
   * A region's own name, from the region the map has loaded, or `''` when
   * the map does not hold it (yet).
   *
   * 12 Nov 2026: the Downloads sheet names a row a failed download left
   * behind by this, since nothing recorded its name.
   *
   * @param {string} regionId
   * @returns {string}
   */
  function regionName(regionId) {
    const feature = regionId ? FEATURE_BY_REGION_ID[regionId] : null;
    const name = feature && feature.properties && feature.properties.name;
    return typeof name === 'string' ? name : '';
  }

  window.pwaRegionDownload = Object.freeze({
    start: startRegionDownload,
    name: regionName,
    /**
     * Resolves once the map's first regions are loaded, so `name` can
     * answer for them. A region in a country loaded later arrives with
     * `snowdesk:regions-loaded` instead.
     *
     * @returns {Promise<void>}
     */
    ready() {
      return MAP_READY_PROMISE.then(() => undefined);
    },

    /**
     * SNOW-932 review: re-probe the focused region and repaint its roundel.
     *
     * The Manage downloads sheet can refresh a REGION's content
     * (`_handleContentRefreshClick`), and when that region is the one
     * focused on the map the roundel is stale the moment the write lands:
     * the record no longer says `contentIncomplete` and the control is
     * still painted 'partial'. Nothing listened for it — the sheet's own
     * re-render and the layers-menu refresh reach neither this control nor
     * its probe — so the amber survived until an unrelated region, basemap
     * or connectivity event happened by, and a tap meanwhile ran a second,
     * redundant refresh of content that had just been fetched.
     *
     * A bridge rather than a synthetic `snowdesk:region-selected`: nothing
     * has been selected, and dispatching a selection to force a repaint
     * would be a lie every other listener also hears. It carries no
     * answer — the control re-probes the record for itself — so the two
     * surfaces cannot be made to disagree by calling it. Coalesced like
     * every other trigger, so a call during a run is a no-op rather than
     * a race.
     *
     * @returns {Promise<void>}
     */
    refreshState: () => renderControl(),
  });
})();
