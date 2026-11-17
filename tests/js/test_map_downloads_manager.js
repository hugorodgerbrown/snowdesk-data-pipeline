/*
 * tests/js/test_map_downloads_manager.js — Vitest DOM tests for
 * static/js/map_downloads_manager.js (SNOW-588; the way in rewritten by
 * SNOW-634; SNOW-635 adds Rename and lets more than one custom area be
 * listed).
 *
 * The "Manage downloads" sheet: what it lists, what delete actually
 * removes, what the budget control persists, (SNOW-634) the "Download a
 * custom area" add-trigger now inside the sheet, and (SNOW-635) renaming a
 * custom area plus more than one of them coexisting. Follows the
 * established fixture convention (test_map_help.js, test_overlays.js) —
 * write the real template's markup into ``document.body``, then
 * ``vi.resetModules()`` + ``await import()`` so each test runs the
 * module's IIFE fresh against its own DOM and its own IndexedDB state.
 *
 * SNOW-1518: the sheet is Saved › Downloads, attached through the real
 * MapSheet controller (static/js/map_sheet.js, loaded by ``loadModule``);
 * with no window.pwaSavedPanel on this fixture the openers fall back to the
 * sheet's own open, and the cases that load or stub it pin the hand-off to
 * ``switchTo('downloads')``.
 *
 * The sheet itself is opened via ``window.pwaDownloadsManager.open()``
 * directly, not a DOM click — SNOW-634 moved the trigger
 * (``#map-custom-download-control``) into map.js, a module this file does
 * not load, so there is no DOM element here for a click to reach any more.
 *
 * The fixture below mirrors
 * apps/map/templates/public/partials/_map_downloads_sheet.html. It is a
 * hand-copy, which is the standing trade-off for this harness: Vitest
 * cannot render a Django template, so the alternative is not a better
 * fixture but no DOM coverage at all. The row and strings templates are
 * asserted against the REAL rendered page in
 * tests/map/test_map_page.py, which is what catches those two drifting
 * apart; SNOW-649 retired tests/e2e/test_manage_downloads.py, which used to
 * cover the rest of the sheet's markup the same way.
 *
 * SNOW-844 adds a row state the sheet did not have: an area that is on
 * this device, holds every tile, and still cannot render, because the
 * style/sprite/TileJSON documents are not in its bucket. Its fixture is
 * the bridge stub's members — the pinned-cache URL union, the active
 * basemap key and the three-row resolution rule (reimplemented verbatim
 * rather than stubbed away, for the same reason ``areas()`` is).
 *
 * SNOW-951 folds the two controls that mended those states — Repair
 * (tiles) and Refresh (content) — into ONE unconditional "Sync now" on
 * every row this device holds, so the bridge stub carries `syncArea` in
 * place of `repair`/`refreshAreaContent`. It is reimplemented over the
 * seeded records for the same reason they were: what the sheet promises
 * is that a sync leaves the row saying something different, which a stub
 * resolving a constant could not show.
 *
 * ``caches`` does not exist in jsdom, so a minimal stub stands in. It is
 * the surface this module actually uses (``delete``), and asserting on it
 * is the point: the load-bearing behaviour of delete is that it removes
 * the AREA'S CACHE BUCKET, not merely its row.
 *
 * The lazy migration from the legacy single-row ``basemap.customArea`` to
 * the array-shaped ``basemap.customAreas`` lives in map.js and is covered
 * directly there (tests/js/test_basemap_custom_areas.js) — this file's own
 * ``installDownloadsBridge`` seeds the ALREADY-migrated array shape, same
 * as every other record here mirrors what the real writer produces.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const MB = 1024 * 1024;

// Mirrors map.js's MAP_STRINGS['default-custom-name'] English fallback
// (_map_embed.html's map-strings-template) — this fixture has no template
// of its own to read it from, so the literal is duplicated here the same
// way the other seeded records mirror the real writer's shape.
const DEFAULT_CUSTOM_NAME = 'Custom area %(n)s';

/**
 * Markup mirroring _map_downloads_sheet.html (SNOW-634: no menu row;
 * SNOW-635: Rename; SNOW-645 review: budget folded into the header, the
 * toggle moved to the foot; SNOW-658: Hugo's map-panel design — the "…"
 * menu is gone from every panel, so a row's actions are visible icon
 * controls and its rename is an inline edit on its own label; SNOW-832:
 * grouped by BASEMAP rather than by kind, so the two fixed group wrappers
 * became one `<template>` render() clones per group, the row lost its
 * left-edge rule and its size column, and "Free up space" is gone).
 *
 * The group template is a SIBLING of the row template here, as it is in
 * the real markup: it belongs to the rows partial by subject, but nesting
 * a `<template>` inside the body `<template>` makes the body unreadable
 * to anything that finds its end at the next `</template>` — which
 * `document.getElementById` and tests/map/test_ugc_panels.py both
 * effectively do.
 *
 * The node ORDER here is kept in step with the real template even though
 * nothing in this file depends on it — the module addresses every element
 * by data-attribute, never by index or sibling relationship, which is
 * exactly what let SNOW-641/645 reorder the sheet without touching the
 * JS. A fixture that drifted out of order would still pass while quietly
 * ceasing to be a description of the thing under test.
 *
 * The row template is a hand-copy of includes/_ugc_panel_row.html +
 * includes/_map_downloads_row_actions.html rather than the partials
 * themselves — Vitest cannot render a Django template (see the file
 * header) — carrying every hook buildRow fills or strips, including the
 * hidden `[data-row-rename-input]` the inline editor reveals.
 */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map-downloads-sheet" hidden tabindex="-1" data-overlay
         aria-label="Downloads on this device"></div>
    <template id="map-downloads-body-template">
      <div>
        <div>
          <div data-sheet-drag><span>Saved</span>
            <button type="button" data-action="dismiss">×</button>
            <!-- SNOW-1518: the Saved tabs, the + and the "…" beside it. -->
            <div data-saved-tab-row>
              <fieldset data-saved-tabs></fieldset>
              <button type="button" data-panel-add data-testid="saved-add-roundel"
                      aria-label="Download an area">+</button>
              <button type="button" role="menuitem" data-downloads-copy-report>Copy report</button>
            </div></div>
          <div>
            <div>
              <div data-downloads-track role="img"
                   class="h-2 flex-1 overflow-hidden rounded-pill bg-chip">
                <div data-downloads-bar class="h-full rounded-pill bg-text-1" style="width: 0%"></div>
              </div>
              <p data-downloads-summary>
                <span data-downloads-summary-value></span>
                <span>of</span>
              </p>
              <select id="map-downloads-budget" data-downloads-budget></select>
            </div>
            <p>Your areas follow your account. The map data and the budget stay on this device.</p>
          </div>
        </div>
        <p data-downloads-over hidden>You're over your budget.</p>
        <div>
          <div data-downloads-groups></div>
          <p data-downloads-empty hidden>No areas downloaded yet.</p>
        </div>
        <div data-panel-foot>
          <button type="button" data-downloads-sync-all hidden
            ><span data-sync-all-state="idle">Sync all</span
            ><span data-sync-all-state="running" class="hidden">Syncing…</span></button>
          <button type="button" data-downloads-sync-stop hidden>Stop</button>
          <p data-downloads-sync-foot hidden></p>
          <button type="button" data-panel-add-region>Download a region</button>
          <button type="button" data-panel-add>Download an area</button>
        </div>
      </div>
    </template>
    <template id="map-downloads-group-template">
      <div data-panel-group>
        <div>
          <span data-group-swatch class="basemap-identity-fill" aria-hidden="true"></span>
          <p data-hook="group-label" class="uppercase"></p>
          <span data-group-total></span>
          <button type="button" data-hook="group-action">Download all</button>
        </div>
        <span data-group-rule class="basemap-identity-fill" aria-hidden="true"></span>
        <ul data-group-rows></ul>
      </div>
    </template>
    <template id="map-downloads-row-template">
      <li>
        <span data-row-status aria-hidden="true" class="size-2.5 rounded-full bg-sync-off"></span>
        <span>
          <button type="button" data-row-label data-row-focus=""
                  class="hover-affordance text-text-1"></button>
          <input type="text" data-row-rename-input hidden aria-label="Area name">
          <span data-row-meta class="text-text-3"></span>
          <span data-row-notice class="hidden text-caption text-text-2"></span>
        </span>
        <span>
          <button type="button" data-downloads-here aria-label="Download here">⤓</button>
          <button type="button" data-row-rename data-downloads-rename aria-label="Rename">✎</button>
          <button type="button" data-downloads-delete aria-label="Remove">🗑</button>
          <button type="button" data-downloads-forget aria-label="Forget">🗑</button>
          <!-- SNOW-XXX: the "…" shape, mirroring includes/_overflow_menu.html
               as the row actions partial renders it. buildRow keeps this OR
               the inline controls above, never both. -->
          <div data-overflow-menu>
            <button type="button" id="downloads-row-actions" aria-haspopup="menu"
                    aria-expanded="false" aria-controls="downloads-row-actions-menu"
                    aria-label="More actions">…</button>
            <ul id="downloads-row-actions-menu" role="menu" hidden>
              <li role="none"><button type="button" role="menuitem" data-downloads-here
                                      aria-label="Download here">Download here</button></li>
              <li role="none"><button type="button" role="menuitem" data-downloads-complete
                                      aria-label="Retry">Retry</button></li>
              <li role="none"><button type="button" role="menuitem" data-downloads-sync
                                      aria-label="Sync now">Sync now</button></li>
              <li role="none"><button type="button" role="menuitem" data-row-rename
                                      data-downloads-rename aria-label="Rename">Rename</button></li>
              <li role="none"><button type="button" role="menuitem" data-downloads-delete
                                      aria-label="Remove">Remove</button></li>
              <li role="none"><button type="button" role="menuitem" data-downloads-forget
                                      aria-label="Forget">Forget</button></li>
            </ul>
          </div>
        </span>
        <!-- SNOW-1418: includes/_row_disclosure.html and the row's panel. -->
        <a role="button" tabindex="0" data-row-disclosure aria-controls="downloads-row-inventory"
           aria-expanded="false" aria-label="What's in this area"
           data-testid="downloads-row-inventory-toggle">⌄</a>
        <div id="downloads-row-inventory" data-row-panel data-testid="downloads-row-inventory"></div>
      </li>
    </template>
    <template id="map-downloads-row-progress-template">
      <span data-row-progress>
        <span><span data-row-progress-step></span><span data-row-progress-counts></span></span>
        <span data-row-progress-track role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0">
          <span data-row-progress-bar></span>
        </span>
      </span>
    </template>
    <template id="map-downloads-incomplete-template">
      <span data-incomplete-kind></span> · <span class="text-status-warning-text"><button
        type="button" popovertarget="" aria-haspopup="dialog" class="glossary-term"
        data-incomplete-term>Incomplete</button></span>
      <span popover class="glossary-def" data-incomplete-def>
        <strong data-incomplete-title></strong> <span data-incomplete-body></span>
      </span>
    </template>
    <template id="map-downloads-step-notice-template">
      <span data-row-step-notice>
        <span data-row-step-notice-text></span>
        <button type="button" data-row-step-remedy></button>
      </span>
    </template>
    <template id="map-downloads-inventory-template">
      <ul data-inventory-list data-testid="downloads-inventory">
        <li data-inventory-item>
          <span data-inventory-dot aria-hidden="true" class="bg-sync-off"></span>
          <span data-inventory-label></span>
          <span data-inventory-value></span>
          <span data-inventory-status class="sr-only"></span>
        </li>
      </ul>
    </template>
    <ul id="basemap-menu" hidden>
      <li role="none">
        <button type="button" data-basemap-key="openfreemap_liberty" aria-checked="true">OpenFreeMap</button>
      </li>
      <li role="none">
        <button type="button" data-basemap-key="swisstopo_winter" aria-checked="false">Swisstopo (CH)</button>
      </li>
    </ul>
    <template id="map-downloads-strings-template">
      <span data-string="kind-incomplete">Incomplete</span>
      <span data-string="inventory-toggle-label">What's in %(name)s</span>
      <span data-string="inventory-map">Map</span>
      <span data-string="inventory-terrain">Terrain</span>
      <span data-string="inventory-bulletin">Avalanche bulletin</span>
      <span data-string="inventory-weather">Weather</span>
      <span data-string="inventory-routes">Your routes</span>
      <span data-string="inventory-trips">Trips</span>
      <span data-string="inventory-places">Saved places</span>
      <span data-string="inventory-tours">SAC tours</span>
      <span data-string="inventory-resorts">Ski resorts</span>
      <span data-string="inventory-reports">Community reports</span>
      <span data-string="inventory-today">Today</span>
      <span data-string="inventory-never">Not saved</span>
      <span data-string="inventory-at">%(day)s %(time)s</span>
      <span data-string="inventory-status-yes">Works offline</span>
      <span data-string="inventory-status-partial">Needs a sync</span>
      <span data-string="inventory-status-missing">Missing</span>
      <span data-string="inventory-status-unknown">Not checked yet</span>
      <span data-string="sync-row-label">Sync %(name)s now</span>
      <span data-string="sync-done-ready">%(name)s: up to date</span>
      <span data-string="sync-done-unfinished">%(name)s: didn't finish</span>
      <span data-string="sync-done-stopped">%(name)s: stopped</span>
      <span data-string="sync-done-absent">%(name)s: download it again</span>
      <span data-string="sync-foot">Last synced %(when)s</span>
      <span data-string="sync-foot-unfinished-one">Last synced %(when)s · 1 area didn't finish</span>
      <span data-string="sync-foot-unfinished">Last synced %(when)s · %(count)s areas didn't finish</span>
      <span data-string="row-step-map">Saving the map</span>
      <span data-string="row-step-terrain">Saving terrain</span>
      <span data-string="row-step-bulletins">Saving bulletins</span>
      <span data-string="row-step-weather">Saving weather</span>
      <span data-string="row-step-things">Saving your trips and pins</span>
      <span data-string="row-step-counts">%(done)s of %(total)s</span>
      <span data-string="row-waiting">Waiting</span>
      <span data-string="step-part-basemap">The Swiss map</span>
      <span data-string="step-part-terrain">Terrain</span>
      <span data-string="step-notice-network">%(part)s didn't finish: the connection dropped.</span>
      <span data-string="step-notice-interrupted">%(part)s stopped part way.</span>
      <span data-string="step-notice-budget">%(part)s would take you over your download limit.</span>
      <span data-string="step-notice-quota">%(part)s won't fit: this phone is nearly full.</span>
      <span data-string="step-notice-plan">%(part)s couldn't be reached.</span>
      <span data-string="step-remedy-network">Try again</span>
      <span data-string="step-remedy-interrupted">Carry on</span>
      <span data-string="step-remedy-plan">Try again</span>
      <span data-string="step-remedy-budget">Change limit</span>
      <span data-string="inventory-swiss">Swiss map</span>
      <span data-string="inventory-not-added">Not added yet</span>
      <span data-string="kind-content-incomplete">Bulletins not saved</span>
      <span data-string="kind-content-saved">Bulletins saved %(date)s</span>
      <span data-string="kind-region">Region</span>
      <span data-string="kind-custom">Custom area</span>
      <span data-string="row-meta">%(kind)s · %(basemap)s</span>
      <span data-string="group-unknown">Unknown basemap</span>
      <span data-string="group-device">On this device</span>
      <span data-string="group-account">Not on this device</span>
      <span data-string="row-actions-label">Actions for %(name)s</span>
      <span data-string="kind-dropzone">Drop zone</span>
      <span data-string="budget-bar-label">Space used, by basemap: %(segments)s</span>
      <span data-string="budget-bar-empty">Nothing downloaded on this device</span>
      <span data-string="budget-segment">%(basemap)s %(size)s</span>
      <span data-string="confirm-remove">Remove the offline map for %(name)s? This
            frees %(size)s on this device. You can download it again whenever you like.</span>
      <span data-string="confirm-remove-kept">Remove the offline map for %(name)s from this
            device? This frees %(size)s. It stays in your list under "Not on this device",
            so you can download it again.</span>
      <span data-string="remove-failed">That download couldn't be removed. Try again.</span>
      <span data-string="confirm-forget">Forget %(name)s? It is removed from your account.
            A device that still has it downloaded will add it back.</span>
      <span data-string="forget-row-label">Forget %(name)s</span>
      <span data-string="forget-failed">That area couldn't be forgotten. Try again.</span>
      <span data-string="add-offline">You're offline — connect to download a new area.</span>
      <span data-string="sync-offline">Syncing needs a connection.</span>
      <span data-string="add-disabled">Downloading needs a connection</span>
      <span data-string="add-signin">Sign in to download a new area.</span>
      <span data-string="add-signin-disabled">Downloading needs an account</span>
      <span data-string="focus-row-label">Zoom to %(name)s</span>
      <span data-string="download-here-row-label">Download %(name)s to this device</span>
      <span data-string="download-here-failed">That download couldn't be started here. Try again.</span>
      <span data-string="rename-prompt">Name this area</span>
      <span data-string="rename-failed">That name couldn't be saved. Try again.</span>
      <span data-string="row-menu-label">More actions for %(name)s</span>
      <span data-string="confirm-download-all">Download %(count)s areas to this device? They download one at a time.</span>
      <span data-string="confirm-download-all-other">Download %(count)s areas to this device? They download one at a time. %(other)s of them were saved for another basemap and will download with %(active)s.</span>
      <span data-string="restore-notice">%(count)s of your downloads aren't on this device</span>
      <span data-string="area-status-ready">Works offline</span>
      <span data-string="area-reason-conditions">Bulletins out of date</span>
      <span data-string="area-reason-things">Some trips or pins missing</span>
      <span data-string="area-reason-terrain">Terrain not saved</span>
      <span data-string="area-status-open-map">Map data missing</span>
      <span data-string="area-status-unknown">Not checked yet</span>
      <span data-string="area-status-running">Syncing…</span>
      <span data-string="restore-notice-one">%(count)s of your downloads isn't on this device</span>
    </template>
    <div id="map-downloads-restore-notice" class="hidden" data-overlay data-overlay-hide="class">
      <p id="map-downloads-restore-notice-title"> </p>
      <p id="map-downloads-restore-notice-body">Download them again from Downloads while you have a connection.</p>
      <button type="button" id="map-downloads-restore-notice-open">Show downloads</button>
      <button type="button" data-action="dismiss">×</button>
    </div>
  `;
}

/**
 * In-memory stand-in for `meta:app`, seeded with the records main
 * ACTUALLY writes.
 *
 * `basemap.regions` (an array, one entry per downloaded region, keyed by
 * `region_id`) and (SNOW-635) `basemap.customAreas` (an array, one entry
 * per user-framed area) are the real shapes written by map.js's two
 * download controls — see `_recordRegionDownload` / `_appendCustomArea`
 * there. Seeding anything else would make these tests assert that the
 * sheet renders a synthetic record correctly, which is exactly how an
 * earlier version of this file stayed green while the sheet was reading a
 * key nothing wrote.
 */
function installDbStub(initial) {
  const rows = new Map(Object.entries(initial || {}));
  window.pwaDb = {
    get: vi.fn(async (_store, key) =>
      rows.has(key) ? { key, value: rows.get(key) } : undefined,
    ),
    put: vi.fn(async (_store, row) => {
      rows.set(row.key, row.value);
      return row.key;
    }),
    // SNOW-959: the stub's stand-in for db.js's one-transaction
    // read-modify-write. The serialisation that helper exists for is
    // IndexedDB's, and a Map cannot show it — so this reproduces only the
    // CONTRACT its callers depend on: the mutator is handed the current
    // row, and an `undefined` return writes nothing. The serialisation
    // itself is proved against fake-indexeddb in tests/js/test_db.js.
    readModifyWrite: vi.fn(async (_store, key, mutate) => {
      const current = rows.has(key) ? { key, value: rows.get(key) } : undefined;
      const next = mutate(current);
      if (next === undefined) return current;
      rows.set(next.key, next.value);
      return next;
    }),
    delete: vi.fn(async (_store, key) => {
      rows.delete(key);
    }),
  };
  return rows;
}

/**
 * The real `window.pwaBasemapDownloads` bridge, reimplemented over the db
 * stub exactly as map.js implements it (`basemapDownloadedAreas` /
 * `evictBasemapAreas` / `renameCustomArea`).
 *
 * This mirrors production rather than stubbing it away, so these tests
 * still exercise the two-records-into-one-list normalisation and the
 * id-to-bucket mapping that the sheet depends on and does not itself own.
 */
function installDownloadsBridge(rows, cachesStub) {
  // Resolved per call, not at install time: tests seed before they import
  // the modules, so at this point pwaBasemapDownloadCore does not exist yet.
  const getCore = () => self.pwaBasemapDownloadCore;
  const areas = async () => {
    const core = getCore();
    const out = [];
    for (const entry of rows.get('basemap.regions') || []) {
      if (!entry || !entry.region_id) continue;
      out.push({
        id: core.areaIdForRegion(entry.region_id),
        name: entry.name || entry.region_id,
        bytes: Number(entry.bytes) || 0,
        savedAt: entry.savedAt,
        // SNOW-645: mirrors map.js's own basemapDownloadedAreas — absent
        // on a record written before this ticket shipped.
        basemapKey: entry.basemapKey || null,
        // SNOW-749: the region id travels with the area, so reconcileAreas
        // can compare and downloads_sync.js can describe it to the account
        // without reverse-engineering the bucket id. SNOW-811 reads it back
        // off the row to frame the region on the map.
        regionId: entry.region_id,
        // SNOW-844: the render dependencies the download recorded — the
        // style/sprite/TileJSON documents the area needs to draw at all.
        // Absent on a record written before that ticket, and normalised to
        // [] here exactly as map.js's own reader does.
        deps: Array.isArray(entry.deps) ? entry.deps : [],
        // SNOW-1478: every map the area holds, as the real reader carries it.
        basemaps: Array.isArray(entry.basemaps) ? entry.basemaps : null,
        // SNOW-932: whether the run that fetched this area fell short of
        // its CONTENT half. A stored fact, unlike SNOW-844's `deps` check
        // above — no cache read can answer it — so the reader carries it
        // through exactly as map.js's own does.
        contentIncomplete: !!entry.contentIncomplete,
        // SNOW-1139: when the run last fetched this area's content, as
        // the real reader carries it.
        contentAt: entry.contentAt || '',
        // SNOW-1072: the ground and the terrain-data flag the class tiles
        // are derived from, as the real reader carries them.
        z: entry.z || null,
        band: Array.isArray(entry.band) ? entry.band : null,
        terrain: !!entry.terrain,
        // SNOW-1142: whose download it is, null for a legacy record — as
        // the real reader carries it.
        principal: typeof entry.principal === 'string' ? entry.principal : null,
      });
    }
    for (const entry of rows.get('basemap.customAreas') || []) {
      if (!entry || !entry.id || !Array.isArray(entry.bbox)) continue;
      out.push({
        id: entry.id,
        // SNOW-635 review: a rename's stored name wins; an unrenamed
        // area's numbered default is filled in HERE, from `ordinal`, in
        // memory only — mirroring map.js's own basemapDownloadedAreas so
        // every downstream reader (the sheet, the eviction banner, the
        // rename prompt's pre-fill) can read `name` uniformly.
        name: entry.name || self.pwaStrings.interpolate(DEFAULT_CUSTOM_NAME, { n: entry.ordinal }),
        bytes: Number(entry.bytes) || 0,
        savedAt: entry.savedAt,
        basemapKey: entry.basemapKey || null,
        // SNOW-XXX: 'custom' or 'dropzone', mirroring map.js's own
        // normalisation — the sheet names the kind in words per row.
        type: entry.type === 'dropzone' ? 'dropzone' : 'custom',
        // SNOW-749: a custom area IS its box — the only thing that lets
        // another device fetch the same ground. SNOW-811 frames the map
        // with it.
        bbox: entry.bbox,
        // SNOW-844: see the region branch above.
        deps: Array.isArray(entry.deps) ? entry.deps : [],
        // SNOW-1478: every map the area holds, as the real reader carries it.
        basemaps: Array.isArray(entry.basemaps) ? entry.basemaps : null,
        // SNOW-932: see the region branch above.
        contentIncomplete: !!entry.contentIncomplete,
        // SNOW-1139: see the region branch above.
        contentAt: entry.contentAt || '',
        // SNOW-1142: see the region branch above.
        principal: typeof entry.principal === 'string' ? entry.principal : null,
      });
    }
    return out;
  };
  // map_basemap_downloads.js's own three-row resolution rule, verbatim —
  // reimplemented here rather than stubbed away for the same reason
  // `areas()` above is: the sheet depends on the rule and does not own it,
  // and a stub that answered differently would test nothing. SNOW-951
  // reads it from two places (the exported member and `syncArea`), which
  // is why it is a function rather than an inline arrow.
  const renderDependencyUrls = (recordedDeps, basemapIsActive) => {
    if (Array.isArray(recordedDeps) && recordedDeps.length > 0) return recordedDeps;
    if (basemapIsActive) return cachesStub.liveDeps || [];
    return [];
  };
  /** The seeded record one area id names, whichever store it lives in. */
  const areaRecord = (areaId) => {
    const core = getCore();
    if (core.isCustomAreaId(areaId)) {
      return (rows.get('basemap.customAreas') || []).find(
        (entry) => entry && entry.id === areaId,
      );
    }
    return (rows.get('basemap.regions') || []).find(
      (entry) => entry && core.areaIdForRegion(entry.region_id) === areaId,
    );
  };
  // SNOW-932's content refetch, which SNOW-951 folded into `syncArea` as
  // its second half. The write rule is the real writer's: DELETE the flag
  // on success, never set it false, because absence is the only
  // representation of "nothing wrong".
  const refreshContent = async (areaId) => {
    const core = getCore();
    if (cachesStub.refreshFails) return false;
    const key = core.isCustomAreaId(areaId) ? 'basemap.customAreas' : 'basemap.regions';
    const existing = rows.get(key) || [];
    const matches = (entry) =>
      entry &&
      (key === 'basemap.customAreas'
        ? entry.id === areaId
        : core.areaIdForRegion(entry.region_id) === areaId);
    if (!existing.some(matches)) return false;
    rows.set(
      key,
      existing.map((entry) => {
        if (!matches(entry)) return entry;
        const { contentIncomplete: _cleared, ...rest } = entry;
        // SNOW-1139: stamped NOW, as the real writer stamps it — a fixed
        // past day would date the row the sync has just brought current.
        return { ...rest, contentAt: new Date().toISOString() };
      }),
    );
    return true;
  };
  window.pwaBasemapDownloads = {
    areas: vi.fn(areas),
    evict: vi.fn(async (ids) => {
      const core = getCore();
      for (const areaId of ids) {
        await cachesStub.delete(core.pinnedCacheName(areaId));
        if (core.isCustomAreaId(areaId)) {
          const existing = rows.get('basemap.customAreas') || [];
          rows.set(
            'basemap.customAreas',
            existing.filter((e) => !(e && e.id === areaId)),
          );
        } else {
          const existing = rows.get('basemap.regions') || [];
          rows.set(
            'basemap.regions',
            existing.filter(
              (e) => !(e && core.areaIdForRegion(e.region_id) === areaId),
            ),
          );
        }
      }
      // map.js's evictBasemapAreas does this itself (SNOW-570), which is
      // why map_downloads_manager.js no longer calls it.
      window.pwaDownloadedOverlay?.refresh();
    }),
    rename: vi.fn(async (areaId, name) => {
      const core = getCore();
      if (!core.isCustomAreaId(areaId)) return false;
      const existing = rows.get('basemap.customAreas') || [];
      if (!existing.some((e) => e && e.id === areaId)) return false;
      rows.set(
        'basemap.customAreas',
        existing.map((e) => (e && e.id === areaId ? { ...e, name } : e)),
      );
      return true;
    }),
    // SNOW-645: mirrors map_basemap_downloads.js's basemapLabel — this
    // bridge is what map_downloads_manager.js reaches it through, since
    // that module is deliberately outside the map bundle's load-order
    // contract (see buildRow's own comment). Reads the SAME picker markup
    // buildFixture() renders, never interpolating the key into a selector.
    basemapLabel: vi.fn((key) => {
      const menu = document.getElementById('basemap-menu');
      if (!menu) return '';
      let label = '';
      menu.querySelectorAll('[data-basemap-key]').forEach((btn) => {
        if (btn.dataset.basemapKey === key) label = btn.textContent.trim();
      });
      return label;
    }),
    // SNOW-832: the same picker markup again, read for its ORDER — which
    // is what puts the sheet's group headings in the order the picker
    // offers the basemaps rather than the order they were downloaded in.
    basemapOrder: vi.fn(() => {
      const menu = document.getElementById('basemap-menu');
      if (!menu) return [];
      const keys = [];
      menu.querySelectorAll('[data-basemap-key]').forEach((btn) => {
        if (btn.dataset.basemapKey) keys.push(btn.dataset.basemapKey);
      });
      return keys;
    }),
    // SNOW-844: the four members the render-dependency check reads. Same
    // picker markup again for the active key, mirroring map.js's
    // `activeBasemapKey`.
    activeBasemapKey: vi.fn(() => {
      const menu = document.getElementById('basemap-menu');
      if (!menu) return null;
      const checked = menu.querySelector('[data-basemap-key][aria-checked="true"]');
      return checked ? checked.getAttribute('data-basemap-key') : null;
    }),
    // The union across every pinned bucket, which is the honest set: the
    // service worker answers a basemap request from ANY of them.
    pinnedCacheUrls: vi.fn(async () => new Set(cachesStub.urls || [])),
    // map_basemap_downloads.js's own three-row resolution rule, verbatim —
    // reimplemented here rather than stubbed away for the same reason
    // `areas()` above is: the sheet depends on the rule and does not own
    // it, and a stub that answered differently would test nothing.
    areaRenderDependencyUrls: vi.fn(renderDependencyUrls),
    // SNOW-1478: the same rule over every map a row holds, reimplemented on
    // the real core's `recordBasemaps` for `areaRenderDependencyUrls`'
    // reason.
    areaAllRenderDependencyUrls: vi.fn((row) => {
      const activeKey = window.pwaBasemapDownloads.activeBasemapKey();
      const entries = getCore().recordBasemaps(row);
      const urls = entries.flatMap((entry) =>
        renderDependencyUrls(entry.deps, !!activeKey && entry.key === activeKey),
      );
      return [...new Set(urls)];
    }),
    // SNOW-1487: the bucket, measured by URL class. Unless a test says
    // otherwise (`cachesStub.measured`), the bucket holds what its record
    // says: the whole total is map, and an opted-in area's terrain is all
    // there.
    measureAreaInventory: vi.fn(async (areaId) => {
      if (cachesStub.measured !== undefined) return cachesStub.measured;
      const record = areaRecord(areaId);
      if (!record) return null;
      return { mapBytes: Number(record.bytes) || 0, terrainBytes: 0, terrainHeld: record.terrain ? true : null };
    }),
    swissMapMissing: vi.fn(() => false),
    // SNOW-951: the one control the sheet offers on every row it holds,
    // replacing SNOW-844's `repair` and SNOW-932's `refreshAreaContent`.
    // Reimplemented over the seeded records rather than stubbed to a
    // constant, for `areas()`'s reason: what the sheet promises is that a
    // sync leaves the row saying something DIFFERENT — the missing
    // dependency is on disk, the content shortfall is cleared — and a stub
    // that only resolved a shape would let a writer that did neither pass.
    //
    // The two halves fail independently, through `cachesStub.repairFails`
    // and `cachesStub.refreshFails`, because the real one runs the content
    // half whatever became of the tiles.
    syncArea: vi.fn(async (areaId) => {
      const core = getCore();
      const record = areaRecord(areaId);
      if (!record) return { tiles: 'none', content: false };
      // SNOW-951 review: a record whose bucket is gone is refused, not
      // half-mended — neither half of a sync fetches a tile grid.
      if (cachesStub.bucketAbsent) return { tiles: 'absent', content: false };
      const activeKey = window.pwaBasemapDownloads.activeBasemapKey();
      const isActive = !!activeKey && record.basemapKey === activeKey;
      const resolved = renderDependencyUrls(record.deps, isActive);
      // And an empty resolution is the rule's UNKNOWN row, which is a
      // different answer from "nothing was missing" — the sheet must not
      // report it as a success.
      if (resolved.length === 0) {
        return { tiles: 'unknown', content: await refreshContent(areaId) };
      }
      const missing = core.missingRenderDependencies(resolved, new Set(cachesStub.urls || []));
      let tiles = 'none';
      if (missing.length > 0) {
        if (cachesStub.repairFails) {
          tiles = 'failed';
        } else {
          const set = new Set(cachesStub.urls || []);
          for (const url of missing) set.add(url);
          cachesStub.urls = [...set];
          tiles = 'ok';
        }
      }
      return { tiles, content: await refreshContent(areaId) };
    }),
  };
}

/** Minimal Cache Storage stub — only `delete` is used by this module. */
function installCachesStub(existing) {
  const names = new Set(existing || []);
  const stub = {
    names,
    // SNOW-844: the URLs held across the pinned buckets, and the live
    // style's own dependency list. Not a Cache Storage API surface — the
    // module reaches both through `window.pwaBasemapDownloads` — but this
    // object is what the bridge stub above closes over, so the two stay
    // together and a test can move a URL in or out of "on disk" in one
    // place. Both default to empty, which is the pre-SNOW-844 behaviour of
    // every test in this file: no live deps means no row is judged.
    urls: [],
    liveDeps: [],
    // SNOW-951 review: whether the area's pinned bucket is on this device
    // at all. `syncArea` resolves it for real (`pinnedBucketAreaIds`);
    // here it is one flag, because what the SHEET owns is only what it
    // does with the answer.
    bucketAbsent: false,
    delete: vi.fn(async (name) => names.delete(name)),
  };
  // jsdom has no `caches`; define it rather than stubGlobal so the
  // module's `'caches' in window` guard sees it.
  Object.defineProperty(window, 'caches', {
    value: stub,
    configurable: true,
    writable: true,
  });
  return stub;
}

async function loadModule() {
  vi.resetModules();
  // SNOW-1518: the sheet is a Saved tab, attached through the real
  // MapSheet controller (detents, Escape, a tap outside, the registry). The
  // toast stays the spy each test reads, and a test that removed MapSheet
  // gets none.
  if (window.MapSheet) {
    const toast = window.MapSheet.toast;
    await import('../../static/js/sheet_detents_core.js');
    await import('../../static/js/map_sheet.js');
    if (toast) window.MapSheet.toast = toast;
  }
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/basemap_manage_core.js');
  // SNOW-658: renaming a row is an inline edit on its label, and the
  // interaction lives in its own module shared with the favourites panel.
  // home.html loads it ahead of this one; so does this fixture.
  await import('../../static/js/inline_rename.js');
  // SNOW-1140: the "Download all" queue's rules, loaded ahead of the
  // manager as the sheet partial loads it.
  await import('../../static/js/downloads_restore_queue_core.js');
  // SNOW-1414: the refusal wording's rule, shared with "Download a region".
  await import('../../static/js/map_region_pick_core.js');
  await import('../../static/js/map_downloads_manager.js');
}

// The two records main actually writes. `basemap.regions` entries carry
// `region_id` (NOT the bucket id — that is `areaIdForRegion(region_id)`),
// plus the `name` and `bytes` the download itself recorded.
const REGIONS = [
  { region_id: 'CH-2101', name: 'Aletsch', band: [10, 14], bytes: 40 * MB, savedAt: '2026-08-01T10:00:00.000Z' },
];
// SNOW-635: `basemap.customAreas` is an array; this default fixture holds
// one UNRENAMED area (`name` absent, `ordinal: 1`), so its sheet label is
// the numbered default "Custom area 1" — the same as a real never-renamed
// download would show.
const CUSTOM_AREAS = [
  {
    id: 'custom-a1',
    ordinal: 1,
    bbox: [7.9, 46.4, 8.1, 46.6],
    band: [10, 14],
    centre_tile: { z: 14, x: 8580, y: 5810 },
    bytes: 120 * MB,
    savedAt: '2026-08-02T10:00:00.000Z',
  },
];

/**
 * Seed `meta:app` and wire the bridge over it, in one step — the two are
 * never useful apart, and forgetting the bridge would silently give the
 * sheet an empty device.
 */
function seed(initial) {
  const rows = installDbStub(initial);
  installDownloadsBridge(rows, window.caches);
  return rows;
}

/** @returns {HTMLElement} The foot's labelled "Download an area" button. */
function footAdd() {
  return document.querySelector('#map-downloads-sheet [data-panel-foot] [data-panel-add]');
}

/** @returns {HTMLElement} The + beside the Saved tabs (SNOW-1518). */
function headerAdd() {
  return document.querySelector('#map-downloads-sheet [data-saved-tab-row] [data-panel-add]');
}

function openSheet() {
  // SNOW-634: the trigger that used to live in this module's own DOM
  // fixture is now #map-custom-download-control in map.js, which this
  // file does not load — its click handler is nothing but
  // `window.pwaDownloadsManager?.open()`, so calling the bridge directly
  // is the equivalent entry point.
  window.pwaDownloadsManager.open();
}

function setOnline(value) {
  Object.defineProperty(window.navigator, 'onLine', { value, configurable: true });
}

const SIGNIN_URL = '/accounts/sign-in/';

/**
 * SNOW-749: add the element the sign-in gate reads its configuration off.
 *
 * ``#map-custom-download-control`` is the roundel that opens this sheet,
 * and the config carrier for every download surface (see its own template
 * comment). It is deliberately ABSENT from the default fixture — a page
 * without it carries no downloads surface, applies no gate and does not
 * sync, which is what every other test in this file exercises — so a gate
 * test adds it, and has to do so BEFORE ``loadModule()``: the session is
 * fixed for the life of a document, so the module reads it once at parse
 * time.
 *
 * @param {{eligible: boolean}} options
 */
function installDownloadsGate(options) {
  const el = document.createElement('button');
  el.id = 'map-custom-download-control';
  // SNOW-1520: the Saved rail's Downloads, painted by saved_panel.js.
  el.dataset.savedChoice = 'downloads';
  el.dataset.downloadsEligible = String(options.eligible);
  el.dataset.signinUrl = SIGNIN_URL;
  document.body.appendChild(el);
}

/** Let the module's async render settle. */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

function rowLabels() {
  return Array.from(
    document.querySelectorAll('#map-downloads-sheet [data-row-label]'),
  ).map((el) => el.textContent);
}

/** Every row's meta line, in render order (SNOW-832: "Region"). */
function rowMetas() {
  return Array.from(
    document.querySelectorAll('#map-downloads-sheet [data-row-meta]'),
  ).map((el) => el.textContent);
}

/** Every group heading's label, in render order (SNOW-832). */
function groupLabels() {
  return Array.from(
    document.querySelectorAll('#map-downloads-sheet [data-hook="group-label"]'),
  ).map((el) => el.textContent);
}

/** The first (or only) rendered row's own `<li>`. */
/**
 * The meta line of an incomplete row as it reads — its kind and the
 * "Incomplete" term, without the closed popover's words.
 */
function incompleteMeta(row) {
  const kind = row.querySelector('[data-incomplete-kind]');
  const term = row.querySelector('[data-incomplete-term]');
  return kind && term ? `${kind.textContent} · ${term.textContent}` : null;
}

function firstRowElement() {
  return document.querySelector('#map-downloads-sheet [data-group-rows] > li');
}

beforeEach(() => {
  buildFixture();
  installCachesStub([
    'snowdesk-basemap-pinned-region-CH-2101',
    'snowdesk-basemap-pinned-custom-a1',
  ]);
  // SNOW-658: the sheet takes part in the shared "one overlay at a time"
  // registry (static/js/map_overlay_exclusivity.js) instead of closing the
  // one sibling it used to know about by name. A stub stands in for the
  // module so this suite can assert the announcement without loading it;
  // the registry's own behaviour is covered in
  // tests/js/test_map_overlay_exclusivity.js.
  window.pwaMapOverlays = { register: vi.fn(), opening: vi.fn() };
  // SNOW-645 review: open() calls show() unconditionally before render(),
  // and the "Available offline" toggle calls show()/hide() directly (see
  // that block's own describe below) — a stub missing either used to fail
  // EVERY test that opens the sheet with "show is not a function", not
  // just the ones this bridge is actually the point of.
  window.pwaDownloadedOverlay = {
    refresh: vi.fn(),
    show: vi.fn(),
    hide: vi.fn(),
    isEnabled: vi.fn(() => false),
  };
  window.pwaLayerSyncStatus = { refresh: vi.fn() };
  // SNOW-634: window.pwaCustomAreaDownload — map.js's own bridge, the
  // add-trigger's online path calls it. window.MapSheet.toast — its
  // offline path calls that instead.
  window.pwaCustomAreaDownload = { openFraming: vi.fn(), refresh: vi.fn() };
  window.MapSheet = { toast: vi.fn() };
  vi.stubGlobal('confirm', vi.fn(() => true));
  setOnline(true);
});

afterEach(() => {
  vi.unstubAllGlobals();
  setOnline(true);
  delete window.pwaDb;
  delete window.pwaDownloadsManager;
  delete window.pwaBasemapDownloads;
  delete window.pwaCustomAreaDownload;
  delete window.pwaOverlayBounds;
  delete window.MapSheet;
  delete window.pwaConnectivity;
});

describe('opening the sheet', () => {
  it('renders one row per stored area, grouped, with names and kinds', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    openSheet();
    await settle();

    const sheet = document.getElementById('map-downloads-sheet');
    expect(sheet.hidden).toBe(false);
    // SNOW-832: regions before custom areas, alphabetical within each —
    // not largest-first (custom-a1 is 120 MB against Aletsch's 40 MB).
    // SNOW-635: an unrenamed custom area's default label is numbered.
    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
    // The meta line names the kind and the basemap. The size lives in the
    // inventory under the row (Hugo, 4 Nov 2026), and the trailing mono
    // column is gone.
    expect(rowMetas()).toEqual(['Region · Unknown basemap', 'Custom area · Unknown basemap']);
    expect(sheet.querySelector('[data-row-value]')).toBeNull();
  });

  it('states the running total against the budget', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    openSheet();
    await settle();

    // SNOW-645 review: the used figure and the budget are two separate
    // elements now — the numeral (data-downloads-summary-value) plus a
    // static "of" node in the header, and the budget itself in its own
    // <select> right after — not one interpolated "X of Y used" string.
    expect(
      document.querySelector('[data-downloads-summary-value]').textContent,
    ).toBe('160 MB');
    expect(
      document.querySelector('[data-downloads-budget]').value,
    ).toBe('500');
  });

  it('places itself inside the map area (SNOW-658)', async () => {
    // The geometry belongs to static/js/map_overlay_bounds.js and is covered
    // in tests/js/test_map_overlay_sheet_position.js. SNOW-1518: the sheet
    // goes through MapSheet.attach() now, as every Saved sheet does, whose
    // open makes the call.
    window.pwaOverlayBounds = { positionSheet: vi.fn() };
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaOverlayBounds.positionSheet).toHaveBeenCalledWith(
      document.getElementById('map-downloads-sheet'),
    );
  });

  it('announces its open so every other map overlay closes', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaMapOverlays.opening).toHaveBeenCalledWith(
      'map-downloads-sheet',
    );
  });

  it('registers itself so every other map overlay can close it', async () => {
    seed({});
    await loadModule();

    expect(window.pwaMapOverlays.register).toHaveBeenCalledWith(
      'map-downloads-sheet',
      expect.objectContaining({
        isOpen: expect.any(Function),
        close: expect.any(Function),
      }),
    );
  });

  it("opens from the layers menu's Downloads row", async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    const opener = document.createElement('button');
    opener.setAttribute('data-downloads-open', '');
    opener.innerHTML = '<span>Downloads</span>';
    document.body.append(opener);

    opener.querySelector('span').click();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    opener.remove();
  });

  it("opens in place from the account menu's Downloads link", async () => {
    // includes/_account_menu_items.html: an anchor to /map/?downloads=open,
    // inside the account menu's <details>. On the map it must not navigate.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    const menu = document.createElement('details');
    menu.open = true;
    menu.innerHTML = '<a href="/map/?downloads=open" data-downloads-open>Downloads</a>';
    document.body.append(menu);

    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    menu.querySelector('a').dispatchEvent(event);
    await settle();

    expect(event.defaultPrevented).toBe(true);
    expect(menu.open).toBe(false);
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    menu.remove();
  });

  it('opens and syncs one area for the region control (Hugo, 12 Nov 2026)', async () => {
    // The "Sync it to add the Swiss map?" confirm's Sync button.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();

    await window.pwaDownloadsManager.sync('region-CH-2101');
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledWith('region-CH-2101', expect.any(Function));
  });

  it('opens on load from ?downloads=open and drops the parameter', async () => {
    // The account menu's link from any page other than the map.
    window.history.replaceState(null, '', '/map/?downloads=open#here');
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(window.location.search).toBe('');
    expect(window.location.hash).toBe('#here');
    window.history.replaceState(null, '', '/');
  });

  it('stays shut on load without the parameter', async () => {
    window.history.replaceState(null, '', '/map/?edit=resorts');
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(window.location.search).toBe('?edit=resorts');
    window.history.replaceState(null, '', '/');
  });

  it('toggles shut when the roundel is tapped a second time', async () => {
    // The roundel's own handler is one line — `pwaDownloadsManager.toggle()`
    // — in map_custom_download.js, which this suite does not load; the
    // bridge it calls is the equivalent entry point (see openSheet).
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await window.pwaDownloadsManager.toggle();
    await settle();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);

    await window.pwaDownloadsManager.toggle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
  });

  it('closes on its ×, and opens again on the next tap (SNOW-1517)', async () => {
    // On a phone the sheet is the bottom card over the roundel that opened
    // it, so × is the way out: overlays.js's shared dismiss, which the
    // page loads ahead of this module.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await import('../../static/js/overlays.js');
    await window.pwaDownloadsManager.toggle();
    await settle();
    const sheet = document.getElementById('map-downloads-sheet');
    expect(sheet.hidden).toBe(false);

    sheet.querySelector('[data-action="dismiss"]').click();

    expect(sheet.hidden).toBe(true);
    await window.pwaDownloadsManager.toggle();
    await settle();
    expect(sheet.hidden).toBe(false);
  });

  it('shows the empty state, and no rows, on a device with no downloads', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    expect(rowLabels()).toEqual([]);
    expect(document.querySelector('[data-downloads-empty]').hidden).toBe(false);
  });

  it('hides the empty state once there is something to list', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-empty]').hidden).toBe(true);
  });

  it('falls back to the region id when the record stored no name', async () => {
    // A download recorded before names were stored, or one whose region
    // was retired upstream. The row must still be listed — a download the
    // user cannot see is the bug this ticket exists to fix.
    seed({ 'basemap.regions': [{ ...REGIONS[0], name: undefined }] });
    await loadModule();
    openSheet();
    await settle();

    expect(rowLabels()).toEqual(['CH-2101']);
  });

  it('reports an empty device when the downloads bridge is absent', async () => {
    // map.js owns the records; without it there is genuinely nothing this
    // surface can see, and saying so beats throwing on open.
    installDbStub({ 'basemap.budgetMb': 500 });
    delete window.pwaBasemapDownloads;
    await loadModule();
    openSheet();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(document.querySelector('[data-downloads-empty]').hidden).toBe(false);
  });

  it('re-reads the record on every open rather than caching the DOM', async () => {
    // Downloads and evictions both happen while this sheet is closed, so a
    // second open must reflect them.
    const rows = seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();
    expect(rowLabels()).toEqual(['Aletsch']);

    rows.set('basemap.customAreas', CUSTOM_AREAS);
    openSheet();
    await settle();
    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
  });

  it('lists more than one custom area at once', async () => {
    // SNOW-635: the whole point — a second download used to silently
    // replace the first.
    const second = {
      id: 'custom-b2',
      ordinal: 2,
      bbox: [7.0, 46.0, 7.2, 46.2],
      band: [10, 14],
      centre_tile: { z: 14, x: 8500, y: 5800 },
      bytes: 30 * MB,
      savedAt: '2026-08-03T10:00:00.000Z',
    };
    seed({ 'basemap.customAreas': [...CUSTOM_AREAS, second] });
    await loadModule();
    openSheet();
    await settle();

    expect(rowLabels()).toEqual(['Custom area 1', 'Custom area 2']);
  });
});

describe("the roundel's open state (SNOW-1516)", () => {
  // SNOW-1518: Downloads is a Saved tab, so saved_panel.js paints the frame
  // roundel with the other Saved roundels. Loaded after the manager, as the
  // map's bundle loads it.
  /** @returns {string|null} The frame roundel's aria-expanded. */
  const expanded = () =>
    document.getElementById('map-custom-download-control').getAttribute('aria-expanded');

  async function loadWithSaved() {
    await loadModule();
    await import('../../static/js/saved_panel.js');
  }

  afterEach(() => {
    delete window.pwaSavedPanel;
    delete window.pwaDownloadsSheet;
  });

  it('is false while the sheet is shut', async () => {
    installDownloadsGate({ eligible: true });
    seed({ 'basemap.regions': REGIONS, 'basemap.budgetMb': 500 });
    await loadWithSaved();
    expect(expanded()).toBe('false');
  });

  it('is true once the roundel opens Saved › Downloads, and false once it closes', async () => {
    installDownloadsGate({ eligible: true });
    seed({ 'basemap.regions': REGIONS, 'basemap.budgetMb': 500 });
    await loadWithSaved();
    window.pwaDownloadsManager.toggle();
    await settle();
    await settle();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(expanded()).toBe('true');

    window.pwaDownloadsManager.toggle();
    await settle();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(expanded()).toBe('false');
  });

  it('follows the sheet however it is hidden', async () => {
    installDownloadsGate({ eligible: true });
    seed({ 'basemap.regions': REGIONS, 'basemap.budgetMb': 500 });
    await loadWithSaved();
    window.pwaSavedPanel.switchTo('downloads');
    await settle();
    await settle();
    expect(expanded()).toBe('true');

    // Framing and the sign-in hand-off close the sheet.
    window.pwaDownloadsSheet.close();
    await settle();
    expect(expanded()).toBe('false');
  });
});

describe('Saved › Downloads (SNOW-1518)', () => {
  afterEach(() => {
    delete window.pwaSavedPanel;
    delete window.pwaDownloadsSheet;
  });

  it('publishes the sheet controller saved_panel.js switches to', async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();

    expect(Object.isFrozen(window.pwaDownloadsSheet)).toBe(true);
    expect(window.pwaDownloadsSheet.isOpen()).toBe(false);
    await window.pwaDownloadsSheet.open();
    expect(window.pwaDownloadsSheet.isOpen()).toBe(true);
    expect(rowLabels()).toEqual(['Aletsch']);
    window.pwaDownloadsSheet.close();
    expect(window.pwaDownloadsSheet.isOpen()).toBe(false);
  });

  it('a refresh while hidden leaves the open Saved tab checked (review)', async () => {
    // All five Saved sheets share the saved-tab radio group; the body's
    // checked Downloads option must not uncheck Places from a hidden render.
    const template = /** @type {HTMLTemplateElement} */ (
      document.getElementById('map-downloads-body-template')
    );
    template.content.querySelector('[data-saved-tabs]').innerHTML =
      '<input type="radio" name="saved-tab" value="downloads" checked>';
    const places = document.createElement('input');
    places.type = 'radio';
    places.name = 'saved-tab';
    places.value = 'places';
    places.checked = true;
    document.body.append(places);
    seed({ 'basemap.regions': REGIONS });
    await loadModule();

    const downloads = () => /** @type {HTMLInputElement} */ (
      document.querySelector('#map-downloads-sheet input[value="downloads"]')
    );

    // A browser unchecks the rest of a group when a checked radio is put in
    // the document (jsdom does not), so the hidden copy must arrive unchecked.
    await window.pwaDownloadsManager.refresh();
    expect(downloads().checked).toBe(false);
    expect(places.checked).toBe(true);

    await window.pwaDownloadsSheet.open();
    expect(downloads().checked).toBe(true);
    places.remove();
  });

  it('attaches the sheet through MapSheet, registered as no object sheet', async () => {
    seed({});
    await loadModule();

    expect(window.pwaMapOverlays.register).toHaveBeenCalledWith(
      'map-downloads-sheet',
      expect.objectContaining({ objectSheet: false }),
    );
  });

  it.each([
    ['the frame roundel', () => window.pwaDownloadsManager.toggle()],
    ['the bridge', () => window.pwaDownloadsManager.open()],
    ['the layers row', () => {
      const opener = document.createElement('button');
      opener.setAttribute('data-downloads-open', '');
      document.body.append(opener);
      opener.click();
    }],
    ['the account menu link', () => {
      const menu = document.createElement('details');
      menu.open = true;
      menu.innerHTML = '<a href="/map/?downloads=open" data-downloads-open>Downloads</a>';
      document.body.append(menu);
      menu.querySelector('a').click();
    }],
    ['the restore notice', () => document.getElementById('map-downloads-restore-notice-open').click()],
  ])('%s opens Saved on Downloads', async (_name, act) => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    window.pwaSavedPanel = { switchTo: vi.fn() };

    act();
    await settle();

    expect(window.pwaSavedPanel.switchTo).toHaveBeenCalledWith('downloads');
  });

  it('opens on load from ?downloads=open as Saved › Downloads', async () => {
    window.history.replaceState(null, '', '/map/?downloads=open');
    seed({ 'basemap.regions': REGIONS });
    window.pwaSavedPanel = { switchTo: vi.fn() };
    await loadModule();
    await settle();

    expect(window.pwaSavedPanel.switchTo).toHaveBeenCalledWith('downloads');
    window.history.replaceState(null, '', '/');
  });

  it('the roundel closes it when it is open, without asking Saved', async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await window.pwaDownloadsSheet.open();
    window.pwaSavedPanel = { switchTo: vi.fn() };

    window.pwaDownloadsManager.toggle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(window.pwaSavedPanel.switchTo).not.toHaveBeenCalled();
  });

  it('is on screen in the same task as Places hides, the rows after', async () => {
    // A switch from Places closes Places and opens Downloads in one task
    // (saved_panel.js's switchTo); the device is read after.
    seed({ 'basemap.regions': REGIONS });
    const places = document.createElement('div');
    places.id = 'favourite-sheet';
    document.body.append(places);
    window.pwaFavouritesSheet = {
      open: vi.fn(() => places.removeAttribute('hidden')),
      close: vi.fn(() => places.setAttribute('hidden', '')),
      isOpen: () => !places.hasAttribute('hidden'),
    };
    await loadModule();
    await import('../../static/js/saved_panel.js');
    const sheet = document.getElementById('map-downloads-sheet');

    vi.useFakeTimers({ toFake: ['setTimeout'] });
    try {
      window.pwaSavedPanel.switchTo('downloads');
      expect(places.hidden).toBe(false);
      vi.runOnlyPendingTimers();
      // The same task: Places shut, Downloads shown with its header.
      expect(places.hidden).toBe(true);
      expect(sheet.hidden).toBe(false);
      expect(sheet.querySelector('[data-saved-tab-row]')).not.toBeNull();
      expect(rowLabels()).toEqual([]);
    } finally {
      vi.useRealTimers();
    }
    await settle();
    await settle();
    expect(rowLabels()).toEqual(['Aletsch']);
    delete window.pwaFavouritesSheet;
  });

  it('paints nothing into a sheet closed while the device is read', async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    const sheet = document.getElementById('map-downloads-sheet');

    const pending = window.pwaDownloadsSheet.open();
    expect(sheet.hidden).toBe(false);
    window.pwaDownloadsSheet.close();
    await pending;
    await settle();

    expect(sheet.hidden).toBe(true);
    expect(sheet.children.length).toBe(0);
  });

  it('paints nothing after an Escape lands during the read', async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    const sheet = document.getElementById('map-downloads-sheet');

    const pending = window.pwaDownloadsSheet.open();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await pending;
    await settle();

    expect(sheet.hidden).toBe(true);
    expect(rowLabels()).toEqual([]);
  });

  it('paints the latest open only when it is reopened during the read', async () => {
    const rows = seed({ 'basemap.regions': REGIONS });
    await loadModule();

    const first = window.pwaDownloadsSheet.open();
    window.pwaDownloadsSheet.close();
    rows.set('basemap.customAreas', CUSTOM_AREAS);
    const second = window.pwaDownloadsSheet.open();
    await Promise.all([first, second]);
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
  });

  it("the region control's Sync opens Saved on Downloads", async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    window.pwaSavedPanel = { switchTo: vi.fn() };

    window.pwaDownloadsManager.sync('region-CH-2101');
    await settle();

    expect(window.pwaSavedPanel.switchTo).toHaveBeenCalledWith('downloads');
    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledWith('region-CH-2101', expect.any(Function));
  });

  it("the region control's Sync leaves Saved to reopen on Downloads", async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    await import('../../static/js/saved_panel.js');

    window.pwaDownloadsManager.sync('region-CH-2101');
    await settle();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('downloads');
  });

  it('renders the list offline from the device, with no request', async () => {
    const fetchSpy = vi.fn();
    vi.stubGlobal('fetch', fetchSpy);
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    setOnline(false);
    await loadModule();
    await window.pwaDownloadsSheet.open();

    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
    expect(document.querySelector('[data-downloads-summary-value]').textContent).toBe('160 MB');
    expect(footAdd().hasAttribute('disabled')).toBe(true);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('the downloaded-areas overlay bridge (SNOW-645 review)', () => {
  it('does NOT turn the overlay on just because the sheet opened (SNOW-656)', async () => {
    // SNOW-645 called show() unconditionally here, for discoverability. That
    // was cheap while the squares were all it changed — but they are now
    // mutually exclusive with the danger choropleth, so opening this sheet
    // took the choropleth off the map and dropped the fill control to 0,
    // neither of which the user asked for. The overlay is the switch's
    // business now.
    seed({});
    await loadModule();
    openSheet();

    expect(window.pwaDownloadedOverlay.show).not.toHaveBeenCalled();
    await settle();
  });

  it('seeds its "Show on the map" switch and otherwise leaves the overlay alone', async () => {
    // The sheet's foot carries a "Show on the map" switch again, bound to
    // the layers menu's "Display downloaded areas" row by
    // static/js/map_panel_overlay_switch.js (covered in
    // tests/js/test_map_panel_overlay_switch.js). All this sheet does is ask
    // that module to seed the freshly cloned switch; it never drives the
    // overlay itself, so opening it must not show or hide anything.
    const sync = vi.fn();
    window.pwaPanelOverlaySwitch = { sync };
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    expect(sync).toHaveBeenCalled();
    expect(window.pwaDownloadedOverlay.show).not.toHaveBeenCalled();
    expect(window.pwaDownloadedOverlay.hide).not.toHaveBeenCalled();
    delete window.pwaPanelOverlaySwitch;
  });
});

describe('one action is an icon, more than one is a menu (SNOW-XXX)', () => {
  // Hugo reversed SNOW-658's ruling on 2026-09-07, for every panel: a row
  // with one thing to offer shows it, a row with two hides them behind a
  // "…". SNOW-830 had already made the routes row the single exception;
  // it is the rule now.

  function rowNamed(name) {
    return [...document.querySelectorAll('#map-downloads-sheet [data-group-rows] > li')].find(
      (li) => li.querySelector('[data-row-label]')?.textContent.trim() === name,
    );
  }

  it('gives a region the menu, since Sync now joined Remove on it', async () => {
    // A region cannot be renamed — its name is its real name — so Remove
    // was the whole of what it offered and it was a bare trash. SNOW-951
    // put "Sync now" on every row this device holds, and two actions are a
    // "…". The rule applying, not an exception to it.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-overflow-menu]')).not.toBeNull();
    expect(row.querySelector('[data-downloads-delete]').getAttribute('data-downloads-delete')).toBe(
      'region-CH-2101',
    );
  });

  it('gives a custom area the menu, and exactly one of each action', async () => {
    // The regression this is really for: the actions partial renders BOTH
    // shapes, so a row that takes the menu must lose its inline copies —
    // or it carries a stamped inline trash AND an unstamped menu item,
    // which is what shipped for one render.
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    const row = rowNamed('Custom area 1');
    expect(row.querySelector('[data-overflow-menu]')).not.toBeNull();
    expect(row.querySelectorAll('[data-downloads-delete]')).toHaveLength(1);
    expect(row.querySelectorAll('[data-downloads-rename]')).toHaveLength(1);
    // And both are inside the menu, stamped with the area id.
    for (const control of row.querySelectorAll('[data-downloads-delete], [data-downloads-rename]')) {
      expect(control.closest('[data-overflow-menu]')).not.toBeNull();
      const hook = control.getAttributeNames().find((name) => name.startsWith('data-downloads-'));
      expect(control.getAttribute(hook)).toBe('custom-a1');
    }
  });

  it('gives every row its own menu ids, so aria-controls cannot cross rows', async () => {
    // The partial's ids are fixed in the template it is rendered from
    // once; a clone that kept them would point every trigger at the first
    // row's menu.
    seed({
      'basemap.customAreas': [CUSTOM_AREAS[0], { ...CUSTOM_AREAS[0], id: 'custom-a2', ordinal: 2 }],
    });
    await loadModule();
    openSheet();
    await settle();

    const triggers = [
      ...document.querySelectorAll('#map-downloads-sheet [aria-haspopup="menu"]'),
    ];
    expect(triggers).toHaveLength(2);
    const targets = triggers.map((t) => t.getAttribute('aria-controls'));
    expect(new Set(targets).size).toBe(2);
    for (const trigger of triggers) {
      const menu = document.getElementById(trigger.getAttribute('aria-controls'));
      expect(menu).not.toBeNull();
      expect(menu.closest('li')).toBe(trigger.closest('li'));
    }
  });

  it('gives an account-only row a menu of Download here then Forget (SNOW-1135)', async () => {
    // Two actions, so rule 5 collapses them into the "…"; constructive
    // first, destructive last, as on every list (rule 4).
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'region-CH-2000', name: 'Pays d\'Enhaut', bytes: 0, onDevice: false, synced: true, regionId: 'CH-2000' },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    const menu = row.querySelector('[data-overflow-menu]');
    expect(menu).not.toBeNull();
    const items = [...menu.querySelectorAll('[role="menuitem"]')];
    expect(items.map((item) => item.textContent.trim())).toEqual(['Download here', 'Forget']);
    expect(items[0].getAttribute('data-downloads-here')).toBe('region-CH-2000');
    expect(items[1].getAttribute('data-downloads-forget')).toBe('region-CH-2000');
    expect(items[1].getAttribute('aria-label')).toBe("Forget Pays d'Enhaut");
    // Exactly one of each — no inline copy survives beside the menu.
    expect(row.querySelectorAll('[data-downloads-here]')).toHaveLength(1);
    expect(row.querySelectorAll('[data-downloads-forget]')).toHaveLength(1);
    expect(row.querySelector('[data-downloads-delete]')).toBeNull();
    expect(row.querySelector('[data-downloads-sync]')).toBeNull();
  });

  it('gives an account-only row it cannot re-download the bare Forget alone', async () => {
    // One action, one bare icon: a custom area with no box records too
    // little to fetch here, but it can still be taken off the account.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'custom-zz', name: 'Boxless', bytes: 0, onDevice: false, synced: true },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-overflow-menu]')).toBeNull();
    expect(row.querySelector('[data-downloads-here]')).toBeNull();
    const forget = row.querySelectorAll('[data-downloads-forget]');
    expect(forget).toHaveLength(1);
    expect(forget[0].getAttribute('data-downloads-forget')).toBe('custom-zz');
  });

  it('never offers Forget on a row this device holds (SNOW-1135)', async () => {
    seed({ 'basemap.customAreas': [CUSTOM_AREAS[0]] });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-downloads-forget]')).toBeNull();
  });
});

describe('the two lists (SNOW-XXX — grouped by what is here)', () => {
  it('heads them "On this device" and "Not on this device"', async () => {
    seed({
      'basemap.regions': [{ ...REGIONS[0], basemapKey: 'openfreemap_liberty' }],
    });
    await loadModule();
    // One area here, one only on the account.
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'region-CH-1000', name: 'Aletsch', bytes: 40 * MB, basemapKey: 'openfreemap_liberty' },
      { id: 'region-CH-2000', name: 'Pays d\'Enhaut', bytes: 0, onDevice: false, synced: true },
    ]);
    openSheet();
    await settle();

    expect(groupLabels()).toEqual(['On this device', 'Not on this device']);
  });

  it('names the basemap on the ROW in words, with no dot', async () => {
    // SNOW-832 said it once per group in a coloured heading. The groups
    // sort by presence now, so the basemap lives on the row it describes —
    // as a word only, because a dot in the offline surfaces means status.
    seed({
      'basemap.regions': [{ ...REGIONS[0], basemapKey: 'openfreemap_liberty' }],
    });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet .basemap-identity-fill')).toBeNull();
    expect(document.querySelector('#map-downloads-sheet [data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  it('gives an account-only row no size', async () => {
    // Nothing of it is stored here, so no basemap has been chosen for it
    // and a size would imply bytes.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'region-CH-2000', name: 'Pays d\'Enhaut', bytes: 0, onDevice: false, synced: true },
    ]);
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-row-meta]').textContent).toBe(
      'Region',
    );
  });

  it('names a drop zone as its own kind', async () => {
    // Not "Custom area 2 · Custom area". A drop zone is a circle around
    // where the user was standing; a custom area is a box they framed.
    seed({
      'basemap.customAreas': [
        { ...CUSTOM_AREAS[0], name: 'Drop zone 1', type: 'dropzone', basemapKey: 'swisstopo_winter' },
      ],
    });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-row-meta]').textContent).toBe(
      'Drop zone · Swisstopo (CH)',
    );
  });

  it('renders no group at all on a device with no downloads', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    expect(groupLabels()).toEqual([]);
    expect(document.querySelector('#map-downloads-sheet [data-panel-group]')).toBeNull();
  });

  it('drops the heading swatch, rule and total the basemap groups carried', async () => {
    // All three said "this basemap", which is the row's claim now. The
    // total went with them: the panel states what this device holds once,
    // at the top, and a second figure per group invited adding them up.
    seed({
      'basemap.regions': [{ ...REGIONS[0], basemapKey: 'openfreemap_liberty' }],
    });
    await loadModule();
    openSheet();
    await settle();

    const sheet = document.getElementById('map-downloads-sheet');
    expect(sheet.querySelector('[data-group-swatch]')).toBeNull();
    expect(sheet.querySelector('[data-group-rule]')).toBeNull();
    expect(sheet.querySelector('[data-group-total]')).toBeNull();
  });
});

describe("a row's name frames its area (SNOW-811)", () => {
  // Hugo's rule for every map panel: "clicking on the name of an item
  // should zoom in to it". The downloads panel was the one sheet that
  // opted out, on the grounds that a basemap area is not a place. What
  // buildRow stamps is asserted here; that the stamp then MOVES the map is
  // tests/js/test_row_focus.js's, which owns the shared click.
  function firstRow() {
    return firstRowElement();
  }

  it('stamps a custom area with its own bbox', async () => {
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    // Six decimals, matching the `%f` the server's {% focus_target %}
    // writes for the other three panels — one attribute format for
    // row_focus.js to parse whichever end built it.
    expect(label.getAttribute('data-row-focus')).toBe(
      '7.900000,46.400000,8.100000,46.600000',
    );
    expect(label.hasAttribute('data-row-focus-region')).toBe(false);
    expect(label.getAttribute('aria-label')).toBe('Zoom to Custom area 1');
  });

  it('stamps a region with its id, never a bbox', async () => {
    // reconcileAreas leaves a region's bbox null on purpose: its tiles come
    // from the real boundary server-side, so a stored box would be a
    // second, coarser answer. The polygon is already on the map, so the row
    // names the region and pwaMapFocus.region resolves it.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.getAttribute('data-row-focus-region')).toBe('CH-2101');
    expect(label.hasAttribute('data-row-focus')).toBe(false);
    expect(label.getAttribute('aria-label')).toBe('Zoom to Aletsch');
  });

  it('leaves an orphaned bucket inert, and not looking pressable', async () => {
    // An orphan has no record left — no region to name, no box to frame.
    // Remove stays its only action, which was true before this ticket and
    // is still true after it.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'orphan-1', orphaned: true, bytes: 5 * MB, savedAt: undefined },
    ]);
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.hasAttribute('data-row-focus')).toBe(false);
    expect(label.hasAttribute('data-row-focus-region')).toBe(false);
    expect(label.hasAttribute('aria-label')).toBe(false);
    expect(label.classList.contains('hover-affordance')).toBe(false);
  });

  it('frames an account-only row, which is still somewhere on the map', async () => {
    // SNOW-749's "on your account — not downloaded here". Nothing of it is
    // on this device, but the ground it names is still ground.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      {
        id: 'region-CH-4242',
        name: 'Binntal',
        bytes: 0,
        onDevice: false,
        synced: true,
        regionId: 'CH-4242',
        savedAt: '2026-08-30T10:00:00.000Z',
      },
    ]);
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.getAttribute('data-row-focus-region')).toBe('CH-4242');
    expect(label.getAttribute('aria-label')).toBe('Zoom to Binntal');
  });

  it('stamps the basemap the area was downloaded against (SNOW-835)', async () => {
    // Which is what makes the press switch to it before framing: the
    // downloaded-squares overlay draws only the ACTIVE basemap's tiles, so
    // a Swisstopo area framed while the map is on OpenFreeMap arrives at
    // ground with nothing on it. What the attribute then DOES is
    // tests/js/test_row_focus.js's, which owns the shared click.
    seed({
      'basemap.customAreas': [
        { ...CUSTOM_AREAS[0], basemapKey: 'swisstopo_winter' },
      ],
    });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.getAttribute('data-row-focus-basemap')).toBe('swisstopo_winter');
  });

  it('withholds the basemap from a row that names none', async () => {
    // A record written before SNOW-645 reads "downloaded, basemap
    // unknown" — there is nothing to switch to, and an EMPTY attribute
    // would be a key of "" for row_focus.js to look up.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.hasAttribute('data-row-focus-basemap')).toBe(false);
  });

  it('withholds the basemap from an account-only row (SNOW-835)', async () => {
    // Its `basemapKey` is a fact about a device the reader is not
    // holding. The tiles are not here either way, so switching THIS
    // device's persisted preference would be a side effect with nothing
    // to show for it — the row still frames, it just does not swap.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      {
        id: 'region-CH-4242',
        name: 'Binntal',
        bytes: 0,
        onDevice: false,
        synced: true,
        basemapKey: 'swisstopo_winter',
        regionId: 'CH-4242',
        savedAt: '2026-08-30T10:00:00.000Z',
      },
    ]);
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.getAttribute('data-row-focus-region')).toBe('CH-4242');
    expect(label.hasAttribute('data-row-focus-basemap')).toBe(false);
  });

  it('withholds the basemap from an orphaned bucket', async () => {
    // An orphan is inert: no region, no box, and therefore no basemap to
    // take the camera to either.
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      {
        id: 'orphan-1',
        orphaned: true,
        basemapKey: 'swisstopo_winter',
        bytes: 5 * MB,
        savedAt: undefined,
      },
    ]);
    openSheet();
    await settle();

    const label = firstRow().querySelector('[data-row-label]');
    expect(label.hasAttribute('data-row-focus-basemap')).toBe(false);
  });
});

describe('orphan and account-only dimming (SNOW-645 review; SNOW-832)', () => {
  it('dims the title of an orphaned row', async () => {
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'orphan-1', orphaned: true, bytes: 5 * MB, savedAt: undefined },
    ]);
    openSheet();
    await settle();

    const label = firstRowElement().querySelector('[data-row-label]');
    expect(label.classList.contains('text-text-2')).toBe(true);
    expect(label.classList.contains('text-text-1')).toBe(false);
  });

  it('leaves a normal (non-orphaned) row at full strength', async () => {
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRowElement().querySelector('[data-row-label]');
    expect(label.classList.contains('text-text-1')).toBe(true);
    expect(label.classList.contains('text-text-2')).toBe(false);
  });

  it('has no size column left to dim (SNOW-832)', async () => {
    // SNOW-645 dimmed the trailing mono size alongside the title and the
    // rule. Both are gone: the size is on the meta line, whose own default
    // is already `text-text-3`, so the title's drop is what carries "this
    // row is not available offline".
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'orphan-1', orphaned: true, bytes: 5 * MB, savedAt: undefined },
    ]);
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-value]')).toBeNull();
    expect(
      firstRowElement().querySelector('[data-row-meta]').classList.contains('text-text-3'),
    ).toBe(true);
  });
});

describe('an area that cannot render (SNOW-844)', () => {
  const STYLE_URL = 'https://tiles.example.invalid/liberty.json';
  const TILEJSON_URL = 'https://tiles.example.invalid/base/tiles.json';
  const SPRITE_URL = 'https://tiles.example.invalid/sprites/liberty.json';

  /** A region record naming its render dependencies, on the active basemap. */
  function regionWithDeps(deps) {
    return [
      {
        region_id: 'CH-2101',
        name: 'Aletsch',
        band: [10, 14],
        bytes: 40 * MB,
        savedAt: '2026-08-01T10:00:00.000Z',
        basemapKey: 'openfreemap_liberty',
        deps: deps,
      },
    ];
  }

  it('says "Incomplete" when a dependency is not on disk', async () => {
    // The tiles are pinned and the TileJSON is not, which is the exact
    // shape of an area downloaded before SNOW-843: MapLibre cannot learn a
    // single tile URL from it, so the map comes up blank over a full
    // bucket. Before this ticket the row read "Region".
    window.caches.urls = [STYLE_URL, SPRITE_URL];
    seed({ 'basemap.regions': regionWithDeps([STYLE_URL, TILEJSON_URL, SPRITE_URL]) });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(incompleteMeta(row)).toBe('Region · Incomplete');
    // 12 Nov 2026: its popover says a file is missing, and that Sync fetches it.
    expect(row.querySelector('[data-incomplete-title]').textContent).toBe('Part of the map is missing');
    expect(row.querySelector('[data-incomplete-body]').textContent).toContain('Sync now');
  });

  it('leaves a complete area alone', async () => {
    window.caches.urls = [STYLE_URL, TILEJSON_URL, SPRITE_URL];
    seed({ 'basemap.regions': regionWithDeps([STYLE_URL, TILEJSON_URL, SPRITE_URL]) });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-row-meta]').textContent).toBe('Region · OpenFreeMap');
  });

  it('mends it from the same one control every other row carries', async () => {
    // SNOW-951: Repair is gone as a separate item. The row that cannot
    // render is not offered a different control from a healthy one — it is
    // offered the same "Sync now", which finds the missing dependency for
    // itself and fetches only that. The download path is still never
    // touched: its eviction confirm could destroy another area to make
    // room for a sprite.
    window.caches.urls = [STYLE_URL, SPRITE_URL];
    seed({ 'basemap.regions': regionWithDeps([STYLE_URL, TILEJSON_URL, SPRITE_URL]) });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledWith('region-CH-2101', expect.any(Function));
    expect(window.pwaBasemapDownloads.evict).not.toHaveBeenCalled();
    // And the sheet re-reads real cache state rather than assuming: the
    // row is a normal download again.
    await settle();
    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  it('never accuses a legacy record on a basemap that is not loaded', async () => {
    // The third row of the resolution rule. This record names no
    // dependencies, and its basemap is not the active one — so its sprite
    // and TileJSON URLs are unknowable, and reporting "Incomplete" would
    // be the same class of lie as the false "done" this ticket removes.
    window.caches.urls = [];
    window.caches.liveDeps = [STYLE_URL, TILEJSON_URL];
    seed({
      'basemap.regions': [
        {
          region_id: 'CH-2101',
          name: 'Aletsch',
          band: [10, 14],
          bytes: 40 * MB,
          savedAt: '2026-08-01T10:00:00.000Z',
          basemapKey: 'swisstopo_winter',
        },
      ],
    });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-row-meta]').textContent).toBe('Region · Swisstopo (CH)');
  });

  it('checks a legacy record against the live style when its basemap IS loaded', async () => {
    // The second row of the same rule, and the case that heals itself: the
    // user switches to that basemap and the sheet can finally answer.
    window.caches.urls = [STYLE_URL];
    window.caches.liveDeps = [STYLE_URL, TILEJSON_URL];
    seed({
      'basemap.regions': [
        {
          region_id: 'CH-2101',
          name: 'Aletsch',
          band: [10, 14],
          bytes: 40 * MB,
          savedAt: '2026-08-01T10:00:00.000Z',
          basemapKey: 'openfreemap_liberty',
        },
      ],
    });
    await loadModule();
    openSheet();
    await settle();

    expect(incompleteMeta(firstRowElement())).toBe('Region · Incomplete');
  });

  it('leaves an orphan remove-only', async () => {
    // SNOW-612's reasoning is untouched, and SNOW-951 inherits it: an
    // orphan has no record, so there is neither a dependency list to check
    // its tiles against nor a boundary to resolve its content from.
    window.caches.urls = [];
    window.caches.liveDeps = [STYLE_URL];
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'orphan-1', orphaned: true, bytes: 5 * MB, savedAt: undefined },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(incompleteMeta(row)).toBe('Region · Incomplete');
    expect(row.querySelector('[data-downloads-sync]')).toBeNull();
    expect(row.querySelector('[data-downloads-delete]')).not.toBeNull();
  });
});

describe('a download that did not finish (Hugo, 12 Nov 2026)', () => {
  // A failed run leaves its pinned bucket and no record. The row used to
  // read as the bucket id ("region-CH-4115") with Remove alone.
  const ORPHAN_REGION = { id: 'region-CH-4115', orphaned: true, bytes: 5 * MB, savedAt: undefined };
  const ORPHAN_CUSTOM = { id: 'custom-x9', orphaned: true, bytes: 2 * MB, savedAt: undefined };

  afterEach(() => {
    delete window.pwaRegionDownload;
  });

  async function render(areas) {
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce(areas);
    openSheet();
    await settle();
    return firstRowElement();
  }

  it('names a region by the region, not the bucket id', async () => {
    window.pwaRegionDownload = {
      name: vi.fn((id) => (id === 'CH-4115' ? 'Martigny-Verbier' : '')),
      start: vi.fn(async () => ({ started: true, reason: '' })),
    };
    const row = await render([ORPHAN_REGION]);

    expect(row.querySelector('[data-row-label]').textContent).toBe('Martigny-Verbier');
    expect(incompleteMeta(row)).toBe('Region · Incomplete');
  });

  it('makes "Incomplete" open a popover saying it failed and how to finish it', async () => {
    window.pwaRegionDownload = { name: vi.fn(() => 'Martigny-Verbier') };
    const row = await render([ORPHAN_REGION]);

    const term = row.querySelector('[data-incomplete-term]');
    const def = row.querySelector('[data-incomplete-def]');
    expect(def.id).toBe('downloads-incomplete-region-CH-4115');
    expect(term.getAttribute('popovertarget')).toBe(def.id);
    expect(term.closest('.text-status-warning-text')).not.toBeNull();
    expect(def.querySelector('[data-incomplete-title]').textContent).toBe('Download failed');
    expect(def.querySelector('[data-incomplete-body]').textContent).toContain('Retry');
  });

  it('names it again once the map has loaded its regions', async () => {
    // A page opened at /map/?downloads=open renders before the regions.
    let loaded = false;
    let markReady;
    window.pwaRegionDownload = {
      name: vi.fn(() => (loaded ? 'Martigny-Verbier' : '')),
      ready: vi.fn(() => new Promise((resolve) => (markReady = resolve))),
    };
    const row = await render([ORPHAN_REGION]);
    expect(row.querySelector('[data-row-label]').textContent).toBe('Region');

    loaded = true;
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([ORPHAN_REGION]);
    markReady();
    await settle();
    expect(firstRowElement().querySelector('[data-row-label]').textContent).toBe('Martigny-Verbier');
  });

  it('names it again when a later country loads', async () => {
    let loaded = false;
    window.pwaRegionDownload = {
      name: vi.fn(() => (loaded ? 'Martigny-Verbier' : '')),
      ready: vi.fn(() => new Promise(() => {})),
    };
    await render([ORPHAN_REGION]);

    loaded = true;
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([ORPHAN_REGION]);
    document.dispatchEvent(new CustomEvent('snowdesk:regions-loaded', { detail: { regionIDs: ['CH-4115'] } }));
    await settle();
    expect(firstRowElement().querySelector('[data-row-label]').textContent).toBe('Martigny-Verbier');
  });

  it('names a region the map does not hold by its kind', async () => {
    window.pwaRegionDownload = { name: vi.fn(() => '') };
    const row = await render([ORPHAN_REGION]);

    expect(row.querySelector('[data-row-label]').textContent).toBe('Region');
  });

  it('offers Retry, then Remove, on a region', async () => {
    window.pwaRegionDownload = {
      name: vi.fn(() => 'Martigny-Verbier'),
      start: vi.fn(async () => ({ started: true, reason: '' })),
    };
    const row = await render([ORPHAN_REGION]);

    const items = [...row.querySelectorAll('[data-overflow-menu] [role="menuitem"]')];
    expect(items.map((item) => item.textContent.trim())).toEqual(['Retry', 'Remove']);
    expect(items[0].getAttribute('aria-label')).toBe('Retry downloading Martigny-Verbier');
    expect(row.querySelector('[data-downloads-sync]')).toBeNull();
    expect(row.querySelector('[data-downloads-here]')).toBeNull();
  });

  it('runs the region download on Retry', async () => {
    window.pwaRegionDownload = {
      name: vi.fn(() => 'Martigny-Verbier'),
      start: vi.fn(async () => ({ started: true, reason: '' })),
    };
    const row = await render([ORPHAN_REGION]);

    row.querySelector('[data-downloads-complete]').click();
    await settle();

    expect(window.pwaRegionDownload.start).toHaveBeenCalledWith('CH-4115', { terrain: false });
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
  });

  it('names a custom area by its kind and leaves it remove-only', async () => {
    const row = await render([ORPHAN_CUSTOM]);

    expect(row.querySelector('[data-row-label]').textContent).toBe('Custom area');
    expect(incompleteMeta(row)).toBe('Custom area · Incomplete');
    expect(row.querySelector('[data-incomplete-body]').textContent).toContain('frame the area again');
    // Its box was never recorded, so there is nothing to complete: one
    // action, the bare Remove.
    expect(row.querySelector('[data-downloads-complete]')).toBeNull();
    expect(row.querySelector('[data-overflow-menu]')).toBeNull();
    expect(row.querySelector('[data-downloads-delete]')).not.toBeNull();
  });
});

describe('an area holding more than one map (SNOW-1478)', () => {
  const OFM_STYLE = 'https://tiles.example.invalid/liberty.json';
  const SWISS_STYLE = 'https://swiss.example.invalid/winter.json';

  /** A custom area across the border, saved on Swisstopo and OpenFreeMap. */
  function crossBorder() {
    return [
      {
        id: 'custom-x1',
        ordinal: 1,
        bbox: [6.0, 46.1, 6.3, 46.3],
        band: [10, 14],
        bytes: 40 * MB,
        savedAt: '2026-08-01T10:00:00.000Z',
        basemapKey: 'swisstopo_winter',
        deps: [SWISS_STYLE],
        basemaps: [
          { key: 'swisstopo_winter', template: [['s']], deps: [SWISS_STYLE] },
          { key: 'openfreemap_liberty', template: [['o']], deps: [OFM_STYLE] },
        ],
      },
    ];
  }

  it('says "Incomplete" when the second map lacks a document', async () => {
    window.caches.urls = [SWISS_STYLE];
    seed({ 'basemap.customAreas': crossBorder() });
    await loadModule();
    openSheet();
    await settle();

    expect(incompleteMeta(firstRowElement())).toBe('Custom area · Incomplete');
  });

  it('leaves it alone once both maps are on disk', async () => {
    window.caches.urls = [SWISS_STYLE, OFM_STYLE];
    seed({ 'basemap.customAreas': crossBorder() });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).not.toContain('Incomplete');
  });
});

describe('an area whose bulletins are behind (SNOW-932)', () => {
  /** A custom area on the active basemap whose content half fell short. */
  function customAreaWithStaleContent(extra) {
    return [
      Object.assign(
        {
          id: 'custom-a1',
          ordinal: 1,
          bbox: [7, 46, 7.2, 46.2],
          band: [10, 14],
          bytes: 12 * MB,
          savedAt: '2026-08-01T10:00:00.000Z',
          basemapKey: 'openfreemap_liberty',
          contentIncomplete: true,
        },
        extra || {},
      ),
    ];
  }

  it('adds its shortfall as a clause, keeping the kind and basemap', async () => {
    // Two different conditions, and the sheet must not conflate them. An
    // "Incomplete" row REPLACES its meta line because it has nothing
    // useful to say about itself — it cannot be used offline at all. This
    // one can: its tiles are whole and its map draws. So the ordinary
    // line survives and the shortfall is appended to it, which is the
    // same caveat-on-a-Yes shape as the row not being dimmed.
    seed({ 'basemap.customAreas': customAreaWithStaleContent() });
    await loadModule();
    openSheet();
    await settle();

    const meta = firstRowElement().querySelector('[data-row-meta]').textContent;
    expect(meta).toContain('Custom area');
    expect(meta).not.toContain('MB');
    expect(meta.endsWith('· Bulletins not saved')).toBe(true);
    expect(meta).not.toBe('Bulletins not saved');
  });

  it('does not dim the row, because the area IS available offline', async () => {
    // The dimming on this sheet has one meaning — "listed, but not
    // available offline" — and it would be the wrong thing to say here.
    // Dimming this row would report a failed download over a working one.
    seed({ 'basemap.customAreas': customAreaWithStaleContent() });
    await loadModule();
    openSheet();
    await settle();

    const label = firstRowElement().querySelector('[data-row-label]');
    expect(label.classList.contains('text-text-2')).toBe(false);
    expect(label.classList.contains('text-text-1')).toBe(true);
  });

  it('drops the row back to normal once a sync lands', async () => {
    // The flag is DELETED on success, never set false, so the re-render
    // reads a record indistinguishable from one that never fell short.
    seed({ 'basemap.customAreas': customAreaWithStaleContent() });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-row-meta]').textContent).toBe(
      'Custom area · OpenFreeMap',
    );
  });
});

describe('how fresh an area\'s bulletins are (SNOW-1139)', () => {
  /** A custom area on the active basemap, with `extra` merged in. */
  function customArea(extra) {
    return [
      Object.assign(
        {
          id: 'custom-a1',
          ordinal: 1,
          bbox: [7, 46, 7.2, 46.2],
          band: [10, 14],
          bytes: 12 * MB,
          savedAt: '2026-08-01T10:00:00.000Z',
          basemapKey: 'openfreemap_liberty',
        },
        extra || {},
      ),
    ];
  }

  /** An ISO instant `days` local days ago, at 09:00. */
  function daysAgo(days) {
    const d = new Date();
    d.setDate(d.getDate() - days);
    d.setHours(9, 0, 0, 0);
    return d.toISOString();
  }

  it('dates a row whose bulletins were saved on an earlier day', async () => {
    const contentAt = daysAgo(3);
    seed({ 'basemap.customAreas': customArea({ contentAt }) });
    await loadModule();
    openSheet();
    await settle();

    const day = window.pwaCachedStampCore.formatDay(contentAt);
    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      `Custom area · OpenFreeMap · Bulletins saved ${day}`,
    );
  });

  it("says nothing for today's bulletins", async () => {
    seed({ 'basemap.customAreas': customArea({ contentAt: new Date().toISOString() }) });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Custom area · OpenFreeMap',
    );
  });

  it('keeps the shortfall message for a row whose content fell short', async () => {
    seed({
      'basemap.customAreas': customArea({ contentAt: daysAgo(3), contentIncomplete: true }),
    });
    await loadModule();
    openSheet();
    await settle();

    const meta = firstRowElement().querySelector('[data-row-meta]').textContent;
    expect(meta.endsWith('· Bulletins not saved')).toBe(true);
    expect(meta).not.toContain('Bulletins saved');
  });
});

describe('"Sync now" (SNOW-951)', () => {
  /** A custom area on the active basemap, whole and current. */
  function healthyCustomArea(extra) {
    return [
      Object.assign(
        {
          id: 'custom-a1',
          ordinal: 1,
          bbox: [7, 46, 7.2, 46.2],
          band: [10, 14],
          bytes: 12 * MB,
          savedAt: '2026-08-01T10:00:00.000Z',
          basemapKey: 'openfreemap_liberty',
        },
        extra || {},
      ),
    ];
  }

  /** A region record on the active basemap, whole and current. */
  function healthyRegion() {
    return [
      {
        region_id: 'CH-2101',
        name: 'Aletsch',
        band: [10, 14],
        bytes: 40 * MB,
        savedAt: '2026-08-01T10:00:00.000Z',
        basemapKey: 'openfreemap_liberty',
      },
    ];
  }

  it('is on a row with nothing wrong with it', async () => {
    // The whole point of the ticket. SNOW-844's Repair and SNOW-932's
    // Refresh were both remedies, so neither was on the row at the moment
    // a user wants one — before they leave the signal, when nothing is
    // wrong yet and everything is about to be needed.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    const sync = firstRowElement().querySelector('[data-downloads-sync]');
    expect(sync).not.toBeNull();
    expect(sync.getAttribute('aria-label')).toBe('Sync Custom area 1 now');
  });

  it('makes a REGION row a menu, because two actions are a "…"', async () => {
    // Remove was a region row's only action, so it was a bare trash. A
    // second action changes its shape: design-system rule 5 applying
    // rather than an exception to it.
    seed({ 'basemap.regions': healthyRegion() });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-overflow-menu]')).not.toBeNull();
    expect(row.querySelector('[data-downloads-sync]')).not.toBeNull();
    // And no Rename: a region's name is its real name.
    expect(row.querySelector('[data-downloads-rename]')).toBeNull();
  });

  it('orders the menu Sync → Rename → Remove', async () => {
    // Design-system rule 4: the restorative action leads, the rename
    // follows, and the destructive item is last wherever a user meets it.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    // The visible words, not the accessible names — buildRow interpolates
    // the row's own name into every one of those, and what this asserts is
    // the reading ORDER a user meets.
    const items = Array.from(
      firstRowElement().querySelectorAll('[role="menu"] [role="menuitem"]'),
    ).map((el) => el.textContent.trim());

    expect(items).toEqual(['Sync now', 'Rename', 'Remove']);
  });

  it('syncs by area id, and starts no download', async () => {
    // Both halves resolve from the area's own record when the press lands,
    // so the id is the whole payload — nothing is stamped onto the element
    // that a later eviction could make wrong. And never the download path:
    // its eviction confirm can destroy another area to make room.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledWith('custom-a1', expect.any(Function));
    expect(window.pwaBasemapDownloads.evict).not.toHaveBeenCalled();
  });

  it('takes the one content run as the user, and gives it back (SNOW-1416)', async () => {
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    const order = [];
    window.pwaBasemapDownloads.contentRun = {
      take: vi.fn(async () => {
        order.push('take');
        return true;
      }),
      release: vi.fn((owner) => order.push(`release:${owner}`)),
      current: () => '',
      area: () => '',
    };
    const sync = window.pwaBasemapDownloads.syncArea;
    window.pwaBasemapDownloads.syncArea = vi.fn(async (id) => {
      order.push('sync');
      return sync(id);
    });
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();
    await settle();

    expect(order).toEqual(['take', 'sync', 'release:user']);
  });

  it('refuses while offline', async () => {
    // Listing and deleting what is stored needs no connection; this is not
    // that. SNOW-748: the MODE, not `navigator.onLine`.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.pwaBasemapDownloads.syncArea).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalled();
  });

  it('toasts when the content half falls short, naming the area', async () => {
    seed({ 'basemap.customAreas': healthyCustomArea() });
    window.caches.refreshFails = true;
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith("Custom area 1: didn't finish");
  });

  it('toasts when the tile half falls short', async () => {
    // Either half missing means the area is not current, which is the only
    // thing the user asked for — so one message serves both.
    window.caches.urls = ['https://tiles.example.invalid/liberty.json'];
    window.caches.repairFails = true;
    seed({
      'basemap.customAreas': healthyCustomArea({
        deps: [
          'https://tiles.example.invalid/liberty.json',
          'https://tiles.example.invalid/base/tiles.json',
        ],
      }),
    });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalled();
  });

  it('toasts when the tile half was never established', async () => {
    // SNOW-951 review: `'unknown'` (a record naming no dependencies, on a
    // basemap that is not loaded) and `'absent'` (no pinned bucket on this
    // device) are not failures of a fetch — they are the absence of one.
    // Reporting either as "Synced" is the false all-clear the whole
    // control exists to rule out, so both take the same message as a
    // fetch that fell short.
    seed({ 'basemap.customAreas': healthyCustomArea({ deps: [], basemapKey: 'swisstopo_winter' }) });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalled();
  });

  it('toasts when the area has no bucket left to sync into', async () => {
    seed({ 'basemap.customAreas': healthyCustomArea() });
    window.caches.bucketAbsent = true;
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalled();
  });

  it('says nothing when both halves land', async () => {
    // The live style resolves to a dependency list and every URL in it is
    // on disk. Both halves are needed: SNOW-951 review made an EMPTY
    // resolution `'unknown'` rather than `'nothing missing'` — which is
    // what `activeBasemapRenderDependencyURLs`'s own docstring has always
    // said it means — so a fixture with no deps and no live style is an
    // area nobody has judged, not a healthy one.
    window.caches.liveDeps = ['https://tiles.example.invalid/liberty.json'];
    window.caches.urls = ['https://tiles.example.invalid/liberty.json'];
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('repaints the map views of the cache it just wrote into', async () => {
    // The layers menu is a live cache-state dashboard, and the region
    // roundel behind this sheet reads the same record — SNOW-932 review's
    // finding, which a sync inherits because it writes both halves.
    const refreshState = vi.fn();
    window.pwaRegionDownload = { refreshState };
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();

    expect(window.pwaLayerSyncStatus.refresh).toHaveBeenCalled();
    expect(refreshState).toHaveBeenCalled();
    delete window.pwaRegionDownload;
  });

  it('leaves the row pressable when the sync THROWS', async () => {
    // The failure mode the in-flight Set introduced. `syncArea` reaches
    // Cache Storage, IndexedDB, the country loader and several fetches,
    // any of which can reject rather than resolve false — and an entry
    // never deleted from `syncing` leaves `buildRow` re-applying
    // `disabled` on every render for the rest of the page's life. Before
    // this ticket the disabled state was per element, and the next render
    // healed it; the Set must not be a worse bargain than that.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();
    window.pwaBasemapDownloads.syncArea.mockRejectedValueOnce(new Error('storage gone'));

    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalled();
    const sync = firstRowElement().querySelector('[data-downloads-sync]');
    expect(sync.disabled).toBe(false);
    // And pressing it again really does start another run, rather than
    // being refused by a Set that still holds the area.
    sync.click();
    await settle();
    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledTimes(2);
  });

  it('keeps the control disabled across the re-render a sync triggers', async () => {
    // The sheet re-clones every row on each render, so a run still going
    // when one lands used to come back with a live control — and a second
    // press would dispatch a second fetch of the documents the first is
    // still pulling. The in-flight set is module state for exactly that.
    seed({ 'basemap.customAreas': healthyCustomArea() });
    await loadModule();
    openSheet();
    await settle();

    let release;
    window.pwaBasemapDownloads.syncArea.mockImplementationOnce(
      () => new Promise((resolve) => {
        release = () => resolve({ tiles: 'none', content: true });
      }),
    );
    firstRowElement().querySelector('[data-downloads-sync]').click();
    await settle();
    // A render from somewhere else entirely — a connectivity flip, another
    // area finishing — while the run is still going.
    window.pwaDownloadsManager.refresh();
    await settle();

    expect(firstRowElement().querySelector('[data-downloads-sync]').disabled).toBe(true);

    release();
    await settle();
    await settle();
    expect(firstRowElement().querySelector('[data-downloads-sync]').disabled).toBe(false);
  });

  it('is not offered to a row this device does not hold', async () => {
    // An account-only row (SNOW-749) holds nothing here to bring up to
    // date; its one action is "Download here".
    seed({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      {
        id: 'region-CH-2101',
        name: 'Aletsch',
        bytes: 0,
        onDevice: false,
        synced: true,
        regionId: 'CH-2101',
      },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-downloads-sync]')).toBeNull();
    expect(row.querySelector('[data-downloads-here]')).not.toBeNull();
  });
});

describe('the budget readout', () => {
  it('offers every choice the core defines, with the stored one selected', async () => {
    seed({ 'basemap.budgetMb': 1000 });
    await loadModule();
    openSheet();
    await settle();

    const select = document.querySelector('[data-downloads-budget]');
    expect(Array.from(select.options).map((o) => o.value)).toEqual([
      '200', '500', '1000', '2000',
    ]);
    expect(select.value).toBe('1000');
  });

  it('defaults to 500 MB when no budget has been stored', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-budget]').value).toBe('500');
  });

  it('persists a change to meta:app and restates the total against it', async () => {
    const rows = seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    openSheet();
    await settle();

    const select = document.querySelector('[data-downloads-budget]');
    select.value = '1000';
    select.dispatchEvent(new Event('change', { bubbles: true }));
    await settle();

    expect(rows.get('basemap.budgetMb')).toBe(1000);
    expect(
      document.querySelector('[data-downloads-summary-value]').textContent,
    ).toBe('160 MB');
    expect(document.querySelector('[data-downloads-budget]').value).toBe('1000');
  });

  it('says so when stored downloads exceed the budget', async () => {
    // Reachable by lowering the budget under what is already held —
    // allowed deliberately, so the surface has to be able to state it.
    // 190 + 40 MB against the smallest offered budget (200 MB), which is
    // an ordinary pair of downloads: the per-run ceiling is 200 MB, so two
    // real regions can exceed the floor budget between them.
    seed({
      'basemap.regions': REGIONS,
      'basemap.customAreas': [{ ...CUSTOM_AREAS[0], bytes: 190 * MB }],
      'basemap.budgetMb': 200,
    });
    await loadModule();
    openSheet();
    await settle();

    // SNOW-645 review: the bar itself now carries real basemap colours
    // (one segment per basemap_manage_core.js's budgetSegments), so the
    // over-budget signal moved to the TRACK that holds it — a ring, not a
    // solid-red fill.
    const track = document.querySelector('[data-downloads-track]');
    expect(document.querySelector('[data-downloads-over]').hidden).toBe(false);
    expect(track.classList.contains('ring-2')).toBe(true);
    expect(track.classList.contains('ring-status-error-text')).toBe(true);
  });

  it('keeps the over-budget line hidden while under budget', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-over]').hidden).toBe(true);
    const track = document.querySelector('[data-downloads-track]');
    expect(track.classList.contains('ring-2')).toBe(false);
    expect(track.classList.contains('ring-status-error-text')).toBe(false);
  });

  it('names every basemap and its share on the bar (SNOW-646)', async () => {
    // The bar was aria-hidden while it was one flat fill saying nothing
    // the sentence beside it did not. Segmented, it encodes a composition
    // stated nowhere else on the panel — so it is a real image with a real
    // description, built from the same segments it paints.
    seed({
      'basemap.regions': [{ ...REGIONS[0], basemapKey: 'openfreemap_liberty' }],
      'basemap.customAreas': [{ ...CUSTOM_AREAS[0], basemapKey: 'swisstopo_winter' }],
      'basemap.budgetMb': 500,
    });
    await loadModule();
    openSheet();
    await settle();

    const track = document.querySelector('[data-downloads-track]');
    expect(track.getAttribute('role')).toBe('img');
    expect(track.hasAttribute('aria-hidden')).toBe(false);
    // Largest first, matching the paint order — Swisstopo's 120 MB before
    // OpenFreeMap's 40 MB, which is budgetSegments' own ordering and NOT
    // the group headings' picker order.
    expect(track.getAttribute('aria-label')).toBe(
      'Space used, by basemap: Swisstopo (CH) 120 MB, OpenFreeMap 40.0 MB',
    );
  });

  it('paints the bar as one neutral fill, not a segment per basemap', async () => {
    // The rows carry no basemap dot (a dot in the offline surfaces means
    // status), so per-basemap colours in the bar would have no key.
    seed({
      'basemap.regions': [{ ...REGIONS[0], basemapKey: 'openfreemap_liberty' }],
      'basemap.customAreas': [{ ...CUSTOM_AREAS[0], basemapKey: 'swisstopo_winter' }],
      'basemap.budgetMb': 500,
    });
    await loadModule();
    openSheet();
    await settle();

    const bar = document.querySelector('[data-downloads-bar]');
    expect(bar.children.length).toBe(0);
    expect(bar.classList.contains('bg-text-1')).toBe(true);
    expect(bar.style.width).not.toBe('0%');
  });

  it('names the keyless segment rather than leaving a gap in the description', async () => {
    seed({ 'basemap.regions': [REGIONS[0]], 'basemap.budgetMb': 500 });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-track]').getAttribute('aria-label')).toBe(
      'Space used, by basemap: Unknown basemap 40.0 MB',
    );
  });

  it('says so, rather than nothing, when there is nothing to describe', async () => {
    // A `role="img"` with an empty name is worse than no image.
    seed({});
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-track]').getAttribute('aria-label')).toBe(
      'Nothing downloaded on this device',
    );
  });
});

// SNOW-904 removed SNOW-832's empty-list guard and the block that covered
// it. That guard hid the "Display on the map" strip while this panel had
// nothing to display. The strip is back (bound to the layers-menu row), but
// the guard is not: the row it mirrors shows whatever is downloaded, and
// two controls over one setting should not disagree about whether it exists.

describe('account-only rows (SNOW-749)', () => {
  // An area on the user's ACCOUNT that this device does not hold — saved
  // on another device, or evicted here to make room. The whole point of
  // this block is that it must NOT read as available offline: this sheet
  // is a live cache-state surface, and "in your account" is a different
  // claim from "on this device".

  /**
   * Replace the areas bridge with one that returns exactly `areas`.
   *
   * The real bridge reconciles three sources; what this block is about is
   * how the sheet PAINTS the result, so the result is supplied directly
   * rather than assembled from records, buckets and a stubbed fetch. The
   * reconciliation itself is covered in test_basemap_manage_core.js.
   */
  function installAreas(areas) {
    window.pwaBasemapDownloads = {
      areas: vi.fn(async () => areas),
      evict: vi.fn(async () => {}),
      rename: vi.fn(async () => true),
      basemapLabel: vi.fn(() => 'OpenFreeMap'),
      basemapOrder: vi.fn(() => ['openfreemap_liberty']),
    };
  }

  const ACCOUNT_ONLY_REGION = {
    id: 'region-CH-1000',
    name: 'Aletsch',
    bytes: 0,
    onDevice: false,
    synced: true,
    regionId: 'CH-1000',
    basemapKey: 'openfreemap_liberty',
  };

  const HERE_AND_SYNCED = {
    id: 'region-CH-2101',
    name: 'Verbier',
    bytes: 40 * MB,
    savedAt: '2026-08-01T10:00:00.000Z',
    onDevice: true,
    synced: true,
    basemapKey: 'openfreemap_liberty',
  };

  beforeEach(() => {
    installDbStub({});
    window.pwaDownloadsSync = {
      isEnabled: vi.fn(() => true),
      forget: vi.fn(async () => true),
      push: vi.fn(async () => true),
      // SNOW-1142: the held-area half of the ownership rule, which the
      // re-assert hands each candidate to. The rule itself is covered in
      // test_downloads_sync.js and, end to end, in the shared-browser block
      // below.
      recordHeld: vi.fn(async () => true),
    };
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
  });

  function row() {
    return firstRowElement();
  }

  it('says it is not downloaded here, in place of a basemap name', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    await loadModule();
    openSheet();
    await settle();

    // SNOW-XXX: the KIND alone. The group heading above it says these are
    // not here, and repeating that per row was the panel saying one thing
    // twice — a row's own line is for what the row is.
    expect(row().querySelector('[data-row-meta]').textContent).toBe('Region');
    expect(groupLabels()).toContain('Not on this device');
  });

  it('shows no size, rather than a misleading zero', async () => {
    // The value column is for a measured quantity. "0.0 MB" would read as
    // a download that somehow takes no space rather than one not here.
    installAreas([ACCOUNT_ONLY_REGION]);
    await loadModule();
    openSheet();
    await settle();

    expect(row().querySelector('[data-row-value]')).toBeNull();
  });

  it('never paints anything that reads as cached', async () => {
    // The load-bearing assertion of SNOW-749's client half, restated for
    // SNOW-832: the row's own rule is gone, so what could now read as
    // cached is its GROUP heading. It is a real basemap group — the
    // account row records which basemap the area was fetched under
    // elsewhere — and the group's TOTAL is what has to tell the truth:
    // nothing of this row is here, so it costs this device nothing.
    installAreas([ACCOUNT_ONLY_REGION]);
    await loadModule();
    openSheet();
    await settle();

    expect(row().querySelector('[data-row-rule]')).toBeNull();
    expect(groupLabels()).toEqual(['Not on this device']);
  });

  it('offers Download here and Forget, and neither rename nor remove', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    await loadModule();
    openSheet();
    await settle();

    expect(row().querySelector('[data-downloads-here]')).not.toBeNull();
    // Nothing local to rename — the rename writes to a local record this
    // device does not have.
    expect(row().querySelector('[data-downloads-rename]')).toBeNull();
    // Nor to remove: Remove means this device, and nothing of this area
    // is here. Taking it off the account is Forget (SNOW-1135).
    expect(row().querySelector('[data-downloads-delete]')).toBeNull();
    expect(row().querySelector('[data-downloads-forget]')).not.toBeNull();
  });

  it('starts the region download and hides the sheet on Download here', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = { start: vi.fn(async () => ({ started: true, reason: '' })) };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    // SNOW-1072: with the account row's terrain-data choice (none here).
    expect(window.pwaRegionDownload.start).toHaveBeenCalledWith('CH-1000', { terrain: false });
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    delete window.pwaRegionDownload;
  });

  it('repeats the account row\'s terrain-data choice on Download here (SNOW-1072)', async () => {
    installAreas([{ ...ACCOUNT_ONLY_REGION, terrain: true }]);
    window.pwaRegionDownload = { start: vi.fn(async () => ({ started: true, reason: '' })) };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.pwaRegionDownload.start).toHaveBeenCalledWith('CH-1000', { terrain: true });
    delete window.pwaRegionDownload;
  });

  it('says nothing on a successful Download here', async () => {
    // The success path must be silent: the roundel is already reporting
    // the run, and a toast on top of it would be the app narrating itself.
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = { start: vi.fn(async () => ({ started: true, reason: '' })) };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).not.toHaveBeenCalled();
    delete window.pwaRegionDownload;
  });

  it('says a download is already running, not "try again" (SNOW-863)', async () => {
    // The refusal a user actually reaches. One roundel drives every region
    // download, so a second Download here while the first is going is
    // refused — and "Try again" was false, because it fails identically
    // until that run finishes. Reported from staging as a bare failure
    // toast with no way to tell what to do about it.
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = {
      start: vi.fn(async () => ({ started: false, reason: 'busy' })),
    };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      'Another download is still running — try again when it finishes.',
    );
    delete window.pwaRegionDownload;
  });

  it('says an area is already here when the account row lags the device', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = {
      start: vi.fn(async () => ({ started: false, reason: 'done' })),
    };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      'That area is already downloaded on this device.',
    );
    delete window.pwaRegionDownload;
  });

  it('stays silent when the visitor was sent to sign in', async () => {
    // They are looking at another page by now; a toast would be talking to
    // nobody.
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = {
      start: vi.fn(async () => ({ started: false, reason: 'signin' })),
    };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).not.toHaveBeenCalled();
    delete window.pwaRegionDownload;
  });

  it('keeps the generic message for a reason with no sentence of its own', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = {
      start: vi.fn(async () => ({ started: false, reason: 'unknown-region' })),
    };
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      "That download couldn't be started here. Try again.",
    );
    delete window.pwaRegionDownload;
  });

  const ACCOUNT_ONLY_DROP_ZONE = {
    id: 'custom-d1',
    name: 'Drop zone 3',
    storedName: 'Drop zone 3',
    type: 'dropzone',
    bytes: 0,
    onDevice: false,
    synced: true,
    bbox: [7.9, 46.4, 8.1, 46.6],
    basemapKey: 'openfreemap_liberty',
  };

  it('restores a custom area as the same area, not a new framing (SNOW-1136)', async () => {
    // Framing minted a fresh id, so the account kept the old row as "Not
    // on this device" beside the new one, and the name was lost.
    installAreas([
      {
        id: 'custom-a1',
        name: 'Ridge',
        storedName: 'Ridge',
        bytes: 0,
        onDevice: false,
        synced: true,
        bbox: [7.9, 46.4, 8.1, 46.6],
        terrain: true,
      },
    ]);
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async () => ({ started: true, reason: '' }));
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.pwaCustomAreaDownload.restoreArea).toHaveBeenCalledWith({
      areaId: 'custom-a1',
      bbox: [7.9, 46.4, 8.1, 46.6],
      name: 'Ridge',
      type: 'custom',
      terrain: true,
    });
    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('restores a drop zone as a drop zone (SNOW-1136)', async () => {
    installAreas([ACCOUNT_ONLY_DROP_ZONE]);
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async () => ({ started: true, reason: '' }));
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.pwaCustomAreaDownload.restoreArea).toHaveBeenCalledWith(
      expect.objectContaining({ areaId: 'custom-d1', name: 'Drop zone 3', type: 'dropzone' }),
    );
  });

  it('restores an unnamed area with no name, never its localised label (SNOW-1136)', async () => {
    installAreas([{ ...ACCOUNT_ONLY_DROP_ZONE, type: undefined, name: undefined, storedName: '' }]);
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async () => ({ started: true, reason: '' }));
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.pwaCustomAreaDownload.restoreArea).toHaveBeenCalledWith(
      expect.objectContaining({ name: '', type: 'custom' }),
    );
  });

  it('says why a restore was refused (SNOW-1136)', async () => {
    installAreas([ACCOUNT_ONLY_DROP_ZONE]);
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async () => ({
      started: false,
      reason: 'over-ceiling',
    }));
    await loadModule();
    openSheet();
    await settle();

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      'That area is larger than this device can hold.',
    );
  });

  describe('a region on a basemap that is not the active one (SNOW-1136)', () => {
    function installWithActive(activeKey) {
      installAreas([{ ...ACCOUNT_ONLY_REGION, basemapKey: 'swisstopo_winter' }]);
      window.pwaBasemapDownloads.activeBasemapKey = vi.fn(() => activeKey);
      window.pwaBasemapDownloads.basemapLabel = vi.fn((key) =>
        key === 'swisstopo_winter' ? 'Swisstopo (CH)' : 'OpenFreeMap',
      );
      window.pwaRegionDownload = { start: vi.fn(async () => ({ started: true, reason: '' })) };
    }

    afterEach(() => {
      delete window.pwaRegionDownload;
      vi.restoreAllMocks();
    });

    it('asks first, naming both basemaps', async () => {
      installWithActive('openfreemap_liberty');
      const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
      await loadModule();
      openSheet();
      await settle();

      row().querySelector('[data-downloads-here]').click();
      await settle();

      expect(confirmSpy).toHaveBeenCalledWith(
        'Aletsch was downloaded for Swisstopo (CH). Download it for OpenFreeMap on this device?',
      );
      expect(window.pwaRegionDownload.start).toHaveBeenCalledWith('CH-1000', { terrain: false });
    });

    it('does nothing when the answer is no', async () => {
      installWithActive('openfreemap_liberty');
      vi.spyOn(window, 'confirm').mockReturnValue(false);
      await loadModule();
      openSheet();
      await settle();

      row().querySelector('[data-downloads-here]').click();
      await settle();

      expect(window.pwaRegionDownload.start).not.toHaveBeenCalled();
      expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
      expect(window.MapSheet.toast).not.toHaveBeenCalled();
    });

    it('does not ask when the basemaps match', async () => {
      installWithActive('swisstopo_winter');
      const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(false);
      await loadModule();
      openSheet();
      await settle();

      row().querySelector('[data-downloads-here]').click();
      await settle();

      expect(confirmSpy).not.toHaveBeenCalled();
      expect(window.pwaRegionDownload.start).toHaveBeenCalled();
    });
  });

  it('refuses Download here while offline', async () => {
    installAreas([ACCOUNT_ONLY_REGION]);
    window.pwaRegionDownload = { start: vi.fn(async () => ({ started: true, reason: '' })) };
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    row().querySelector('[data-downloads-here]').click();
    await settle();

    expect(window.pwaRegionDownload.start).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalledWith("You're offline — connect to download a new area.");
    delete window.pwaRegionDownload;
  });

  it('re-asserts an area this device holds that the account has lost', async () => {
    // A repair (SNOW-1135): removing never touches the account, so the
    // row is lost only by a Forget on another device (or some other way).
    // This device still has the area, so the account is told again — what
    // the Forget confirmation promises. SNOW-1142: through `recordHeld`,
    // which decides whether this account may be told.
    installAreas([
      { ...HERE_AND_SYNCED, synced: false },
      ACCOUNT_ONLY_REGION,
    ]);
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaDownloadsSync.recordHeld).toHaveBeenCalledTimes(1);
    expect(window.pwaDownloadsSync.recordHeld).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'region-CH-2101' }),
    );
    // Never the bare push, which has no ownership rule of its own.
    expect(window.pwaDownloadsSync.push).not.toHaveBeenCalled();
  });

  it('re-asserts nothing through a bridge that predates recordHeld (SNOW-1142)', async () => {
    // An older cached bridge has no ownership rule; falling back to its
    // bare push is the shared-browser bug.
    delete window.pwaDownloadsSync.recordHeld;
    installAreas([{ ...HERE_AND_SYNCED, synced: false }]);
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaDownloadsSync.push).not.toHaveBeenCalled();
  });

  it('names two unnamed account areas saved on one day apart (SNOW-1133)', async () => {
    // Review: the date alone gave both the same label, so neither row, nor
    // its action names, said which area it was.
    const box = [7.1, 46.1, 7.2, 46.2];
    installAreas([
      { id: 'custom-u1', bytes: 0, bbox: box, onDevice: false, synced: true,
        savedAt: '2026-10-20T08:15:00Z' },
      { id: 'custom-u2', bytes: 0, bbox: box, onDevice: false, synced: true,
        savedAt: '2026-10-20T14:40:00Z' },
    ]);
    await loadModule();
    openSheet();
    await settle();

    const labels = rowLabels().filter((label) => label.startsWith('Area saved'));
    expect(labels).toHaveLength(2);
    expect(new Set(labels).size).toBe(2);
    expect(rowLabels().some((label) => label.startsWith('custom-'))).toBe(false);
  });

  it('never re-asserts a row it does not hold', async () => {
    // An account-only row is the account telling THIS device something,
    // not the other way about. Pushing it back would make every device
    // that has ever seen the row a reason for it to exist.
    installAreas([{ ...ACCOUNT_ONLY_REGION, synced: false }]);
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaDownloadsSync.recordHeld).not.toHaveBeenCalled();
  });

  it('re-asserts nothing while offline', async () => {
    // `synced` is false for every row when the account list could not be
    // read at all, and offline is exactly that case — pushing on that
    // reading would queue a mutation per area on every open.
    window.pwaConnectivity = { isOnline: () => false };
    installAreas([{ ...HERE_AND_SYNCED, synced: false }]);
    await loadModule();
    openSheet();
    await settle();

    expect(window.pwaDownloadsSync.recordHeld).not.toHaveBeenCalled();
    delete window.pwaConnectivity;
  });
});

describe('a shared browser (SNOW-1142)', () => {
  // Two people, one browser. The device holds both accounts' areas — the
  // bytes are device-wide on purpose — and the sheet lists all of them,
  // but opening it as one account must never record the other's areas,
  // names included, to it. End to end through the REAL downloads_sync.js,
  // so the re-assert and `adopt` are shown to share one rule.
  const ME = '42';
  const OTHER = '99';
  const BOX = [7.9, 46.4, 8.1, 46.6];

  function setAccount(id) {
    document.head.querySelectorAll('meta[name="pwa-user-id"]').forEach((el) => el.remove());
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = id;
    document.head.appendChild(meta);
  }

  /** The sync wiring `downloads_sync.js` reads, on the gate element. */
  function wireSync() {
    const el = document.createElement('button');
    el.id = 'map-custom-download-control';
    el.dataset.downloadsEligible = 'true';
    el.dataset.downloadSyncUrl = '/downloads/partials/sync/';
    document.body.appendChild(el);
    document.body.insertAdjacentHTML(
      'beforeend',
      '<form><input type="hidden" name="csrfmiddlewaretoken" value="t"></form>',
    );
  }

  let enqueue;

  beforeEach(() => {
    enqueue = vi.fn(async () => {});
    window.pwaMutationQueue = { enqueue: enqueue };
    setAccount(ME);
  });

  afterEach(() => {
    delete window.pwaMutationQueue;
    delete window.pwaDownloadsSync;
    document.head.querySelectorAll('meta[name="pwa-user-id"]').forEach((el) => el.remove());
  });

  /** Seed, wire, load the sheet and then the real sync bridge, open it. */
  async function open(initial) {
    const rows = seed(initial);
    await loadModule();
    // After the sheet: its boot-time `adopt` finds no bridge and does
    // nothing, so what is enqueued below is the re-assert's alone.
    wireSync();
    await import('../../static/js/downloads_sync.js');
    openSheet();
    await settle();
    await settle();
    return rows;
  }

  function postedIds() {
    return enqueue.mock.calls.map(([op]) => new URLSearchParams(op.body).get('area_id'));
  }

  it('re-asserts only this account\'s own area, and claims a legacy one', async () => {
    installCachesStub([
      'snowdesk-basemap-pinned-region-CH-2101',
      'snowdesk-basemap-pinned-region-CH-1000',
      'snowdesk-basemap-pinned-custom-mine',
      'snowdesk-basemap-pinned-custom-theirs',
    ]);
    const rows = await open({
      'basemap.regions': [
        { region_id: 'CH-2101', name: 'Aletsch', bytes: MB, principal: OTHER },
        { region_id: 'CH-1000', name: 'Verbier', bytes: MB },
      ],
      'basemap.customAreas': [
        { id: 'custom-mine', name: 'Mine', bbox: BOX, ordinal: 1, bytes: MB, principal: ME },
        { id: 'custom-theirs', name: 'Their secret line', bbox: BOX, ordinal: 2, bytes: MB,
          principal: OTHER },
      ],
    });

    expect(postedIds().sort()).toEqual(['custom-mine', 'region-CH-1000']);
    const bodies = enqueue.mock.calls.map(([op]) => op.body).join('&');
    expect(bodies).not.toContain('secret');
    // The legacy record is now this account's, so no later one claims it.
    const verbier = rows.get('basemap.regions').find((r) => r.region_id === 'CH-1000');
    expect(verbier.principal).toBe(ME);
    // The other account's records are untouched.
    expect(rows.get('basemap.regions').find((r) => r.region_id === 'CH-2101').principal).toBe(
      OTHER,
    );
  });

  it('never claims an area a first account already claimed', async () => {
    installCachesStub(['snowdesk-basemap-pinned-custom-anon']);
    const rows = await open({
      'basemap.customAreas': [
        { id: 'custom-anon', bbox: BOX, ordinal: 1, bytes: MB, principal: OTHER },
      ],
    });
    expect(enqueue).not.toHaveBeenCalled();
    expect(rows.get('basemap.customAreas')[0].principal).toBe(OTHER);
  });

  it('still lists another account\'s area on this device, removable and never forgettable', async () => {
    installCachesStub(['snowdesk-basemap-pinned-custom-theirs']);
    await open({
      'basemap.customAreas': [
        { id: 'custom-theirs', name: 'Theirs', bbox: BOX, ordinal: 1, bytes: MB,
          principal: OTHER },
      ],
    });

    expect(groupLabels()).toEqual(['On this device']);
    expect(rowLabels()).toEqual(['Theirs']);
    const row = firstRowElement();
    expect(row.querySelector('[data-downloads-forget]')).toBeNull();
    const remove = row.querySelector('[data-downloads-delete]');
    expect(remove.getAttribute('data-downloads-delete')).toBe('custom-theirs');

    remove.click();
    await settle();
    expect(window.pwaBasemapDownloads.evict).toHaveBeenCalledWith(['custom-theirs']);
    expect(enqueue).not.toHaveBeenCalled();
  });
});

describe('the trash means this device (SNOW-749; SNOW-832; SNOW-1135)', () => {
  // The stub tracks what is held here, so an eviction leaves what the real
  // reader would: a synced area the account still has, listed as
  // account-only, and an unsynced one gone.
  function installAreas(areas) {
    let current = areas.map((area) => ({ ...area }));
    window.pwaBasemapDownloads = {
      areas: vi.fn(async () => current.map((area) => ({ ...area }))),
      evict: vi.fn(async (ids) => {
        current = current
          .filter((area) => !(ids.includes(area.id) && !area.synced))
          .map((area) =>
            ids.includes(area.id) ? { ...area, onDevice: false, bytes: 0, regionId: 'CH-2101' } : area,
          );
      }),
      rename: vi.fn(async () => true),
      basemapLabel: vi.fn(() => 'OpenFreeMap'),
      basemapOrder: vi.fn(() => ['openfreemap_liberty']),
    };
  }

  const SYNCED_HERE = {
    id: 'region-CH-2101',
    name: 'Verbier',
    bytes: 40 * MB,
    savedAt: '2026-08-01T10:00:00.000Z',
    onDevice: true,
    synced: true,
    basemapKey: 'openfreemap_liberty',
  };

  beforeEach(() => {
    installDbStub({});
    window.pwaDownloadsSync = {
      isEnabled: vi.fn(() => true),
      forget: vi.fn(async () => true),
      push: vi.fn(async () => true),
    };
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
  });

  it('offers the trash alone, on a row that is here AND on the account', async () => {
    // SNOW-749 put a second destructive control beside it here — "Free up
    // space", which removed this device's tiles and kept the account row.
    // SNOW-832 removes it: the difference between the two lived in a
    // confirm dialogue neither glyph could show, so it cost a decision on
    // every row to offer a gentler outcome on some of them.
    installAreas([SYNCED_HERE]);
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('[data-downloads-evict]')).toBeNull();
    expect(document.querySelector('[data-downloads-delete]')).not.toBeNull();
  });

  it('removes the area from this device and leaves the account alone', async () => {
    // SNOW-1135: the trash used to forget the account row too, which took
    // the area off every other device's list. Remove means this device.
    installAreas([SYNCED_HERE]);
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('[data-downloads-delete]').click();
    await settle();

    expect(window.pwaBasemapDownloads.evict).toHaveBeenCalledWith(['region-CH-2101']);
    expect(window.pwaDownloadsSync.forget).not.toHaveBeenCalled();
  });

  it('lists a removed synced area under "Not on this device"', async () => {
    // The account still has it, so after the re-render it is one tap from
    // coming back — the row the confirmation promised.
    installAreas([SYNCED_HERE]);
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('[data-downloads-delete]').click();
    await settle();

    expect(groupLabels()).toEqual(['Not on this device']);
    const row = firstRowElement();
    expect(row.querySelector('[data-row-label]').textContent).toBe('Verbier');
    expect(row.querySelector('[data-downloads-here]').getAttribute('data-downloads-here')).toBe(
      'region-CH-2101',
    );
    expect(row.querySelector('[data-downloads-delete]')).toBeNull();
  });

  it('says what removing actually does — this device, and this device only', async () => {
    // SNOW-1135: a synced row's confirmation also says where it goes —
    // "Not on this device" — because that is where it will be.
    installAreas([SYNCED_HERE]);
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('[data-downloads-delete]').click();
    await settle();

    const message = window.confirm.mock.calls[0][0];
    expect(message).toContain('this device');
    expect(message).toContain('Not on this device');
    expect(message).not.toContain('other devices');
  });

  it('promises a "Not on this device" row only to an area the account knows', async () => {
    // Keyed off the ROW's `synced`, not the global: an unsynced area has
    // no account row to fall back to, so it is told the old sentence.
    installAreas([
      SYNCED_HERE,
      { ...SYNCED_HERE, id: 'region-CH-9999', name: 'Anzère', synced: false },
    ]);
    await loadModule();
    openSheet();
    await settle();

    // SNOW-832 sorts by name, so Anzère (unsynced) leads Verbier. The
    // list is re-queried between clicks: removing a row re-renders the
    // sheet, so the second element of the first NodeList is detached by
    // then and its click would never reach the delegated handler.
    document.querySelectorAll('[data-downloads-delete]')[0].click();
    await settle();
    const remaining = document.querySelectorAll('[data-downloads-delete]');
    remaining[remaining.length - 1].click();
    await settle();

    const messages = window.confirm.mock.calls.map((call) => call[0]);
    expect(messages[0]).toContain('this device');
    expect(messages[0]).not.toContain('Not on this device');
    expect(messages[1]).toContain('this device');
    expect(messages[1]).toContain('Not on this device');
    expect(messages.join(' ')).not.toContain('other devices');
    expect(window.pwaDownloadsSync.forget).not.toHaveBeenCalled();
  });
});

describe('Forget, on an account-only row (SNOW-1135)', () => {
  const ACCOUNT_ONLY = {
    id: 'region-CH-1000',
    name: 'Aletsch',
    bytes: 0,
    onDevice: false,
    synced: true,
    regionId: 'CH-1000',
    basemapKey: 'openfreemap_liberty',
  };

  beforeEach(() => {
    installDbStub({});
    window.pwaBasemapDownloads = {
      areas: vi.fn(async () => [{ ...ACCOUNT_ONLY }]),
      evict: vi.fn(async () => {}),
      rename: vi.fn(async () => true),
      basemapLabel: vi.fn(() => 'OpenFreeMap'),
      basemapOrder: vi.fn(() => ['openfreemap_liberty']),
    };
    window.pwaDownloadsSync = {
      isEnabled: vi.fn(() => true),
      forget: vi.fn(async () => true),
      push: vi.fn(async () => true),
    };
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
  });

  function forgetButton() {
    return document.querySelector('#map-downloads-sheet [data-downloads-forget]');
  }

  it('confirms, forgets the account row and takes the row off the sheet', async () => {
    await loadModule();
    openSheet();
    await settle();

    forgetButton().click();
    await settle();

    const message = window.confirm.mock.calls[0][0];
    expect(message).toContain('Forget Aletsch?');
    expect(message).toContain('removed from your account');
    expect(message).toContain('will add it back');
    expect(window.pwaDownloadsSync.forget).toHaveBeenCalledWith('region-CH-1000');
    // Nothing here to evict.
    expect(window.pwaBasemapDownloads.evict).not.toHaveBeenCalled();
    // The queued forget has not drained, so the reader still returns the
    // row — and the sheet does not show it.
    expect(document.querySelector('#map-downloads-sheet [data-row-label]')).toBeNull();
  });

  it('does nothing when the confirmation is declined', async () => {
    window.confirm.mockReturnValue(false);
    await loadModule();
    openSheet();
    await settle();

    forgetButton().click();
    await settle();

    expect(window.pwaDownloadsSync.forget).not.toHaveBeenCalled();
    expect(document.querySelector('#map-downloads-sheet [data-row-label]').textContent).toBe(
      'Aletsch',
    );
  });

  it('keeps the row and says so when the forget could not be queued', async () => {
    window.pwaDownloadsSync.forget = vi.fn(async () => false);
    await loadModule();
    openSheet();
    await settle();

    forgetButton().click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith("That area couldn't be forgotten. Try again.");
    expect(document.querySelector('#map-downloads-sheet [data-row-label]').textContent).toBe(
      'Aletsch',
    );
  });
});

describe('adopting existing local areas (SNOW-749)', () => {
  // The migration path, and the only one there is. push() fires from the
  // two places a download is RECORDED, so it covers downloads made from
  // here on and nothing else — while every existing user's areas predate
  // this ticket entirely, the product having had no account gate at all.
  // Without this call they sign in and their areas never reach the
  // account, never appear on a second device, and are never retried.

  beforeEach(() => {
    installDbStub({});
    window.pwaDownloadsSync = { isEnabled: vi.fn(() => true), adopt: vi.fn(async () => 0) };
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
  });

  it('adopts on load when the flag is on and the visitor is signed in', async () => {
    seed({});
    installDownloadsGate({ eligible: true });
    await loadModule();
    await settle();

    expect(window.pwaDownloadsSync.adopt).toHaveBeenCalledTimes(1);
  });

  it('does not adopt for a signed-out visitor', async () => {
    // Every endpoint would 403, and there is no account to adopt onto.
    seed({});
    installDownloadsGate({ eligible: false });
    await loadModule();
    await settle();

    expect(window.pwaDownloadsSync.adopt).not.toHaveBeenCalled();
  });

  it('does not adopt on a page with no downloads surface at all', async () => {
    // No config element means no downloads surface at all: nothing to
    // gate, and no eligibility to read, so nothing to sync either.
    seed({});
    await loadModule();
    await settle();

    expect(window.pwaDownloadsSync.adopt).not.toHaveBeenCalled();
  });

  it('waits for DOMContentLoaded rather than firing mid-parse', async () => {
    // The load-order assertion. A deferred script runs with readyState
    // already 'interactive', not 'loading' — the parser sets it BEFORE
    // running deferred scripts — so the usual `readyState === 'loading'`
    // idiom would fire this immediately, before map_basemap_downloads.js
    // (a later deferred script) has published the bridge adopt() reads the
    // local areas through. It would find nothing, mark nothing, and never
    // run again: a permanent no-op that looks exactly like a working call.
    seed({});
    installDownloadsGate({ eligible: true });
    Object.defineProperty(document, 'readyState', {
      value: 'interactive',
      configurable: true,
    });

    await loadModule();
    await settle();
    expect(window.pwaDownloadsSync.adopt).not.toHaveBeenCalled();

    document.dispatchEvent(new Event('DOMContentLoaded'));
    await settle();
    expect(window.pwaDownloadsSync.adopt).toHaveBeenCalledTimes(1);

    Object.defineProperty(document, 'readyState', {
      value: 'complete',
      configurable: true,
    });
  });

  it('does not throw when the sync module is absent', async () => {
    // It loads from a different <script> tag; a page that ships the sheet
    // without it must still get a working sheet.
    seed({});
    installDownloadsGate({ eligible: true });
    delete window.pwaDownloadsSync;

    await expect(loadModule()).resolves.toBeUndefined();
  });
});

describe('the sign-in gate (SNOW-749)', () => {
  // Starting a download needs an account. What the gate must NOT do is
  // take anything away from a signed-out
  // visitor: the list is what THIS device holds, reading it needs no
  // connection and no account, and it stays exactly as it was. Only the
  // add-trigger changes.

  let realLocation;
  let assign;

  beforeEach(() => {
    realLocation = window.location;
    assign = vi.fn();
    // jsdom refuses a real navigation and will not let a spy take over
    // `assign` alone, so the whole object is replaced for these tests.
    Object.defineProperty(window, 'location', {
      value: {
        assign: assign,
        href: realLocation.href,
        origin: realLocation.origin,
        // SNOW-903: the sign-in url's `next` is read off these.
        pathname: '/map/',
        search: '?d=2026-01-07&panel=downloads',
      },
      configurable: true,
      writable: true,
    });
  });

  afterEach(() => {
    Object.defineProperty(window, 'location', {
      value: realLocation,
      configurable: true,
      writable: true,
    });
  });

  it('relabels the trigger but leaves it live for a signed-out visitor', async () => {
    // Live, not disabled: the visitor CAN act on this — one tap to sign in
    // — so disabling it would be the same mistake as hiding it. That is
    // the difference from the offline branch, which is genuinely inert.
    seed({});
    installDownloadsGate({ eligible: false });
    await loadModule();
    openSheet();
    await settle();

    const add = footAdd();
    expect(add.textContent).toBe('Downloading needs an account');
    expect(add.hasAttribute('disabled')).toBe(false);
  });

  it('toasts and goes to sign-in instead of opening framing', async () => {
    seed({});
    installDownloadsGate({ eligible: false });
    await loadModule();
    openSheet();
    await settle();

    footAdd().click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith('Sign in to download a new area.');
    // SNOW-903: and back to the map url as it is now.
    expect(assign).toHaveBeenCalledWith(
      `${SIGNIN_URL}?next=${encodeURIComponent('/map/?d=2026-01-07&panel=downloads')}`,
    );
    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
  });

  it('still lists what this device holds, signed out', async () => {
    // The gate is on STARTING a download. Everything already on the
    // device is still there, still sized, still deletable — reading it
    // needs no signal, which is the whole point of having downloaded it.
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    installDownloadsGate({ eligible: false });
    await loadModule();
    openSheet();
    await settle();

    // Grouped by kind — regions first, then custom areas — exactly as an
    // eligible visitor sees them.
    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
  });

  it('leaves a signed-in visitor exactly as before', async () => {
    seed({});
    installDownloadsGate({ eligible: true });
    await loadModule();
    openSheet();
    await settle();

    footAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });

  it('applies no gate on a page carrying no downloads surface', async () => {
    // No config element means no roundel, no sheet trigger and nothing to
    // gate. Not a flag-off state — SNOW-749's `download_sync` flag was
    // dropped before merge — but a real one: this module is loaded from
    // its own partial, and a page could include that partial's script
    // without the map.
    seed({});
    await loadModule();
    openSheet();
    await settle();

    const add = footAdd();
    expect(add.textContent).toBe('Download an area');

    add.click();
    await settle();
    expect(window.pwaCustomAreaDownload.openFraming).toHaveBeenCalled();
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('the "Download a region" trigger (SNOW-1414)', () => {
  beforeEach(() => {
    window.pwaRegionPick = { open: vi.fn(() => true) };
  });
  afterEach(() => {
    delete window.pwaRegionPick;
  });

  it('hides the sheet and opens the pick task when online', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('[data-panel-add-region]').click();
    await settle();

    expect(window.pwaRegionPick.open).toHaveBeenCalled();
    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('renders disabled, still visible and still named, when offline', async () => {
    seed({});
    setOnline(false);
    await loadModule();
    openSheet();
    await settle();

    const region = document.querySelector('[data-panel-add-region]');
    expect(region.hasAttribute('disabled')).toBe(true);
    expect(region.getAttribute('aria-disabled')).toBe('true');
    expect(region.hidden).toBe(false);
    expect(region.textContent).toBe('Download a region');
  });

  it('toasts and leaves the sheet open when the connection drops before the tap', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    document.querySelector('[data-panel-add-region]').click();
    await settle();

    expect(window.pwaRegionPick.open).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalledWith("You're offline — connect to download a new area.");
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
  });
});

describe('the add-trigger', () => {
  // SNOW-634: "Download an area" moved from the roundel's own click
  // into this sheet, as [data-panel-add] above the list.

  it("starts framing from the + beside the Saved tabs too (SNOW-1518)", async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    headerAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).toHaveBeenCalled();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
  });

  it('disables the + offline and keeps its glyph (SNOW-1518)', async () => {
    seed({ 'basemap.regions': REGIONS });
    setOnline(false);
    await loadModule();
    openSheet();
    await settle();

    // The list still reads from the device with no connection.
    expect(rowLabels()).toEqual(['Aletsch']);
    expect(headerAdd().hasAttribute('disabled')).toBe(true);
    expect(headerAdd().getAttribute('aria-disabled')).toBe('true');
    expect(headerAdd().textContent).toBe('+');
    expect(document.querySelector('[data-panel-add-region]').hasAttribute('disabled')).toBe(true);
  });

  it('hides the sheet and opens framing when online', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    footAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).toHaveBeenCalled();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('toasts and leaves the sheet open when offline', async () => {
    // The connection is lost AFTER the sheet painted, so the trigger is
    // still enabled — this is SNOW-637's race guard, not its main path.
    seed({});
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    footAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalledWith("You're offline — connect to download a new area.");
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
  });

  // SNOW-637: rendering while offline disables the trigger outright, so the
  // toast above is only ever reached by a connection lost mid-sheet.

  it('renders the trigger disabled and relabelled when already offline', async () => {
    seed({});
    setOnline(false);
    await loadModule();
    openSheet();
    await settle();

    const add = footAdd();
    expect(add.hasAttribute('disabled')).toBe(true);
    expect(add.getAttribute('aria-disabled')).toBe('true');
    expect(add.textContent).toBe('Downloading needs a connection');
  });

  it('renders the trigger enabled and unlabelled when online', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();

    const add = footAdd();
    expect(add.hasAttribute('disabled')).toBe(false);
    expect(add.hasAttribute('aria-disabled')).toBe(false);
    expect(add.textContent).toBe('Download an area');
  });

  it('cannot reach framing while offline, even if the click lands', async () => {
    seed({});
    setOnline(false);
    await loadModule();
    openSheet();
    await settle();

    footAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
  });

  it('disables an open sheet the moment the connection drops', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();
    expect(
      footAdd().hasAttribute('disabled'),
    ).toBe(false);

    setOnline(false);
    document.dispatchEvent(
      new CustomEvent('snowdesk:connectivity-changed', { detail: { online: false } }),
    );
    await settle();

    expect(
      footAdd().hasAttribute('disabled'),
    ).toBe(true);
  });

  it('re-enables it again when the connection comes back', async () => {
    seed({});
    setOnline(false);
    await loadModule();
    openSheet();
    await settle();

    setOnline(true);
    document.dispatchEvent(
      new CustomEvent('snowdesk:connectivity-changed', { detail: { online: true } }),
    );
    await settle();

    const add = footAdd();
    expect(add.hasAttribute('disabled')).toBe(false);
    expect(add.textContent).toBe('Download an area');
  });

  it('does not re-render a closed sheet on a connectivity change', async () => {
    seed({});
    await loadModule();

    document.dispatchEvent(
      new CustomEvent('snowdesk:connectivity-changed', { detail: { online: false } }),
    );
    await settle();

    // Never opened, so the listener has nothing to refresh: the sheet is
    // still the empty container buildFixture made, with no cloned body in
    // it. Asserted on the sheet rather than by counting pwaDb reads —
    // vi.resetModules() leaves each earlier test's module instance still
    // listening on `document`, and those render into their own detached
    // sheets against whatever db stub is current.
    const sheet = document.getElementById('map-downloads-sheet');
    expect(sheet.hidden).toBe(true);
    expect(sheet.children.length).toBe(0);
  });

  // SNOW-748: the interface being up is only half of "can this download
  // happen". The other half is the network mode — the user can force offline
  // mode from the account menu while the radio is up, and the service worker
  // then refuses the run outright (sw.js's _warmCache guard). A trigger that
  // reads navigator.onLine alone stays enabled and dispatches into that
  // refusal, which is the bug these two pin.

  it('disables the trigger under a forced offline mode, with the radio up', async () => {
    seed({});
    setOnline(true);
    window.pwaConnectivity = { isOnline: () => false };
    await loadModule();
    openSheet();
    await settle();

    const add = footAdd();
    expect(window.navigator.onLine).toBe(true);
    expect(add.hasAttribute('disabled')).toBe(true);
    // Disabled and explained, never hidden — a missing control reads as a
    // bug, a disabled one reads as "not right now".
    expect(add.textContent).toBe('Downloading needs a connection');
  });

  it('cannot reach framing under a forced offline mode, even if the click lands', async () => {
    seed({});
    setOnline(true);
    await loadModule();
    openSheet();
    await settle();
    // The mode is forced AFTER the paint, so the trigger is still enabled —
    // the click handler's own guard is what has to catch this one.
    window.pwaConnectivity = { isOnline: () => false };

    footAdd().click();
    await settle();

    expect(window.pwaCustomAreaDownload.openFraming).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalled();
  });

  it('does nothing when the custom-area bridge has not loaded', async () => {
    seed({});
    await loadModule();
    openSheet();
    await settle();
    delete window.pwaCustomAreaDownload;

    footAdd().click();
    await settle();

    // Optional chaining swallows the missing bridge; the sheet still
    // hides, same as the online path above — nothing here throws.
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
  });
});

describe('renaming an area (SNOW-635; inline since SNOW-658)', () => {
  /** The row for a custom area — the LAST row, since SNOW-832 sorts
   * regions before custom areas.
   *
   * @returns {HTMLElement}
   */
  function customRow() {
    const rows = document.querySelectorAll('#map-downloads-sheet [data-group-rows] > li');
    return rows[rows.length - 1];
  }

  /** Type into an open editor and finish the edit.
   *
   * @param {HTMLElement} row The row being edited.
   * @param {string} value What the user typed.
   * @param {string} key 'Enter' or 'Escape'; anything else blurs instead.
   * @returns {void}
   */
  function finishEdit(row, value, key) {
    const input = row.querySelector('[data-row-rename-input]');
    input.value = value;
    if (key === 'Enter' || key === 'Escape') {
      input.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
      return;
    }
    input.dispatchEvent(new FocusEvent('blur'));
  }

  it('shows Rename only on a renameable (custom) row, never on a region', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    const rows = Array.from(document.querySelectorAll('#map-downloads-sheet li'));
    const custom = rows.find((li) => li.textContent.includes('Custom area'));
    const region = rows.find((li) => li.textContent.includes('Aletsch'));
    expect(custom.querySelector('[data-downloads-rename]')).toBeTruthy();
    expect(custom.hasAttribute('data-row-renameable')).toBe(true);
    expect(region.querySelector('[data-downloads-rename]')).toBeNull();
  });

  it('strips the whole inline-edit affordance from a region row', async () => {
    // Not just the pencil: the editor and the row marker go too, or
    // inline_rename.js still recognises the row and a region reads as
    // editable. SNOW-658: the label itself is no longer part of this — it
    // stopped being a rename trigger on every row, so there is nothing on
    // it to strip.
    seed({ 'basemap.regions': REGIONS });
    await loadModule();
    openSheet();
    await settle();

    const region = firstRowElement();
    expect(region.hasAttribute('data-row-renameable')).toBe(false);
    expect(region.querySelector('[data-row-rename-input]')).toBeNull();
  });

  it('opens the editor seeded with the current (numbered default) label', async () => {
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    customRow().querySelector('[data-downloads-rename]').click();

    const input = customRow().querySelector('[data-row-rename-input]');
    expect(input.hidden).toBe(false);
    expect(input.value).toBe('Custom area 1');
    // The label steps aside for it rather than sitting above it.
    expect(customRow().querySelector('[data-row-label]').hidden).toBe(true);
  });

  it('does not open the editor from a click on the label (SNOW-658)', async () => {
    // The label was a second trigger for a day. Hugo: "We have inline
    // editing & the pencil - choose one." Both renameable panels dropped
    // it in the same change, since both go through inline_rename.js.
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    customRow().querySelector('[data-row-label]').click();

    expect(customRow().querySelector('[data-row-rename-input]').hidden).toBe(true);
    expect(customRow().querySelector('[data-row-label]').hidden).toBe(false);
  });

  it('writes the trimmed name back on Enter and re-renders showing it', async () => {
    const rows = seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    customRow().querySelector('[data-downloads-rename]').click();
    finishEdit(customRow(), '  Home run  ', 'Enter');
    await settle();

    expect(rows.get('basemap.customAreas')[0].name).toBe('Home run');
    expect(rowLabels()).toEqual(['Home run']);
  });

  it('commits on blur too — leaving the field is not a cancel', async () => {
    const rows = seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    customRow().querySelector('[data-downloads-rename]').click();
    finishEdit(customRow(), 'Home run', 'blur');
    await settle();

    expect(rows.get('basemap.customAreas')[0].name).toBe('Home run');
  });

  it('writes nothing on Escape, and does not then commit on the blur', async () => {
    // The regression this guards: hiding a focused input fires blur, and
    // blur commits — so a cancel that unbinds too late saves the very
    // edit the user just refused.
    const rows = seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    const row = customRow();
    row.querySelector('[data-downloads-rename]').click();
    finishEdit(row, 'Home run', 'Escape');
    row.querySelector('[data-row-rename-input]').dispatchEvent(new FocusEvent('blur'));
    await settle();

    expect(rows.get('basemap.customAreas')[0].name).toBeUndefined();
    expect(rowLabels()).toEqual(['Custom area 1']);
    // SNOW-1518: the Escape is the rename's; MapSheet's own Escape, which
    // closes the sheet, never hears it.
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
  });

  it('still closes the sheet on an Escape with nothing to cancel (SNOW-1518)', async () => {
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    document.getElementById('map-downloads-sheet').dispatchEvent(
      new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }),
    );

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
  });

  it('writes nothing when the field is emptied', async () => {
    // The design's own commit(): a trimmed-empty input leaves the title
    // unchanged. An area with no name at all has none to fall back on.
    const rows = seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();

    customRow().querySelector('[data-downloads-rename]').click();
    finishEdit(customRow(), '   ', 'Enter');
    await settle();

    expect(rows.get('basemap.customAreas')[0].name).toBeUndefined();
  });

  it('renames only its own area, leaving a second one untouched', async () => {
    const second = {
      id: 'custom-b2',
      ordinal: 2,
      bbox: [7.0, 46.0, 7.2, 46.2],
      band: [10, 14],
      centre_tile: { z: 14, x: 8500, y: 5800 },
      bytes: 30 * MB,
      savedAt: '2026-08-03T10:00:00.000Z',
    };
    const rows = seed({ 'basemap.customAreas': [...CUSTOM_AREAS, second] });
    await loadModule();
    openSheet();
    await settle();

    // SNOW-832 sorts by name, so "Custom area 1" leads "Custom area 2"
    // and customRow() — the last row — is the SECOND one. Renaming it to
    // "Home run" then re-sorts it below "Custom area 1".
    customRow().querySelector('[data-downloads-rename]').click();
    finishEdit(customRow(), 'Home run', 'Enter');
    await settle();

    const stored = rows.get('basemap.customAreas');
    expect(stored.find((a) => a.id === 'custom-b2').name).toBe('Home run');
    expect(stored.find((a) => a.id === 'custom-a1').name).toBeUndefined();
    expect(rowLabels()).toEqual(['Custom area 1', 'Home run']);
  });

  it('toasts, and keeps the old label, when the write does not land', async () => {
    seed({ 'basemap.customAreas': CUSTOM_AREAS });
    await loadModule();
    openSheet();
    await settle();
    window.pwaBasemapDownloads.rename = vi.fn(async () => false);

    customRow().querySelector('[data-downloads-rename]').click();
    finishEdit(customRow(), 'Home run', 'Enter');
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledTimes(1);
    expect(window.MapSheet.toast.mock.calls[0][0]).toContain("couldn't be saved");
    expect(rowLabels()).toEqual(['Custom area 1']);
  });
});

describe('deleting an area', () => {
  // Rows sort regions before custom areas (SNOW-832), so a bare "first
  // [data-downloads-delete] in the document" would land on Aletsch (the
  // region), not custom-a1 — a silent change of which area every test
  // below actually deletes. Scoped to the LAST row, which is the custom
  // area these assertions were written against (120 MB).
  async function openAndDeleteFirst() {
    openSheet();
    await settle();
    const trashes = document.querySelectorAll(
      '#map-downloads-sheet [data-group-rows] [data-downloads-delete]',
    );
    trashes[trashes.length - 1].click();
    await settle();
  }

  it("deletes the area's whole cache bucket, not just its row", async () => {
    // The load-bearing assertion. Per-area buckets (SNOW-586) are what make
    // removal atomic — the alternative it replaced re-derived a URL list and
    // deleted entry by entry, which could leave an area perforated.
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    expect(window.caches.delete).toHaveBeenCalledWith(
      'snowdesk-basemap-pinned-custom-a1',
    );
    expect(window.caches.names.has('snowdesk-basemap-pinned-custom-a1')).toBe(false);
    // The other area is untouched.
    expect(window.caches.names.has('snowdesk-basemap-pinned-region-CH-2101')).toBe(true);
  });

  it('drops only that area from the record', async () => {
    const rows = seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    expect(rows.get('basemap.regions').map((e) => e.region_id)).toEqual(['CH-2101']);
    expect(rows.get('basemap.customAreas')).toEqual([]);
  });

  it('re-renders, and restates the total without the removed area', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    expect(rowLabels()).toEqual(['Aletsch']);
    expect(
      document.querySelector('[data-downloads-summary-value]').textContent,
    ).toBe('40.0 MB');
  });

  it('deletes only its own custom area, leaving a second one intact', async () => {
    // SNOW-635: the multi-area case — deleting one must not touch another.
    const second = {
      id: 'custom-b2',
      ordinal: 2,
      bbox: [7.0, 46.0, 7.2, 46.2],
      band: [10, 14],
      centre_tile: { z: 14, x: 8500, y: 5800 },
      bytes: 30 * MB,
      savedAt: '2026-08-03T10:00:00.000Z',
    };
    installCachesStub([
      'snowdesk-basemap-pinned-custom-a1',
      'snowdesk-basemap-pinned-custom-b2',
    ]);
    const rows = seed({ 'basemap.customAreas': [...CUSTOM_AREAS, second] });
    await loadModule();
    // SNOW-832 sorts by name, so the LAST row — the one this helper
    // deletes — is "Custom area 2".
    await openAndDeleteFirst();

    expect(rows.get('basemap.customAreas').map((a) => a.id)).toEqual(['custom-a1']);
    expect(window.caches.names.has('snowdesk-basemap-pinned-custom-a1')).toBe(true);
    expect(rowLabels()).toEqual(['Custom area 1']);
  });

  it("refreshes the map's own views of the cache it just changed", async () => {
    // Otherwise the downloaded-areas overlay keeps ringing an area with no
    // tiles behind it, and the layers-menu dots keep claiming it's offline-ready.
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    expect(window.pwaDownloadedOverlay.refresh).toHaveBeenCalled();
    expect(window.pwaLayerSyncStatus.refresh).toHaveBeenCalled();
    // SNOW-658: the roundel that opens this sheet is deliberately NOT
    // refreshed. SNOW-634 refreshed it because a delete could take it from
    // "done" back to "idle"; it carries no downloads state at all now (it
    // says whether ITS overlay is on the map), so a delete is not its
    // business — asserted rather than dropped, because re-adding the call
    // would be re-adding the state.
    expect(window.pwaCustomAreaDownload.refresh).not.toHaveBeenCalled();
  });

  it('names the area and the space freed in its confirmation', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    const message = window.confirm.mock.calls[0][0];
    expect(message).toContain('Custom area');
    expect(message).toContain('120 MB');
    // The template's blocktrans is reflowed across lines by djangofmt;
    // the module collapses that whitespace, so no source indentation
    // reaches the dialog.
    expect(message).not.toMatch(/\s{2,}/);
  });

  it('removes nothing when the confirmation is declined', async () => {
    window.confirm.mockReturnValue(false);
    const rows = seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    await openAndDeleteFirst();

    expect(window.caches.delete).not.toHaveBeenCalled();
    expect(rows.get('basemap.regions')).toHaveLength(1);
    expect(rows.get('basemap.customAreas')).toHaveLength(1);
    expect(rowLabels()).toEqual(['Aletsch', 'Custom area 1']);
  });

  it('keeps the record intact when the bucket delete throws', async () => {
    // The record is what still points at those bytes. Dropping it on a
    // failed delete would strand tiles on disk that no surface could then
    // account for or remove.
    const rows = seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    window.caches.delete.mockRejectedValue(new Error('storage error'));
    await openAndDeleteFirst();

    expect(rows.get('basemap.regions')).toHaveLength(1);
    expect(rows.get('basemap.customAreas')).toHaveLength(1);
    // The failure mutates the SAME button that was clicked (the custom
    // area's — see openAndDeleteFirst), not a fresh re-render, so the
    // assertion has to stay scoped to it too.
    const trashes = document.querySelectorAll(
      '#map-downloads-sheet [data-group-rows] [data-downloads-delete]',
    );
    const button = trashes[trashes.length - 1];
    expect(button.textContent).toBe("That download couldn't be removed. Try again.");
    expect(button.hasAttribute('disabled')).toBe(true);
  });

  it('still drops the record entry when the bucket was already gone', async () => {
    // `caches.delete` resolving false means the bucket wasn't there — the
    // tiles are gone either way, so the record must not keep listing it.
    const rows = seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS, 'basemap.budgetMb': 500 });
    await loadModule();
    window.caches.delete.mockResolvedValue(false);
    await openAndDeleteFirst();

    expect(rows.get('basemap.regions').map((e) => e.region_id)).toEqual(['CH-2101']);
    expect(rows.get('basemap.customAreas')).toEqual([]);
  });
});

describe('resilience', () => {
  it('opens and reports an empty device when IndexedDB is unreadable', async () => {
    // db.js rejects with reset_required / indexeddb_unavailable in private
    // mode or after a blocked upgrade. A manage surface that throws on open
    // is worse than one that says it can see nothing.
    window.pwaDb = { get: vi.fn(async () => { throw new Error('reset_required'); }) };
    await loadModule();
    openSheet();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(document.querySelector('[data-downloads-empty]').hidden).toBe(false);
  });

  it('does nothing at all when the sheet markup is absent', async () => {
    // Every page but the map: the module is only loaded there today, but
    // it must not throw if that ever changes.
    document.body.innerHTML = '';
    seed({});
    await expect(loadModule()).resolves.not.toThrow();
    expect(window.pwaDownloadsManager).toBeUndefined();
  });
});

describe('terrain data (SNOW-1072)', () => {
  const STYLE_URL = 'https://tiles.example.invalid/liberty.json';
  const CLASS_URLS = [
    'https://terrain.example.invalid/terrain-class/v2/12/2130/1455.png',
    'https://terrain.example.invalid/terrain-class/v2/12/2131/1455.png',
  ];

  /** One region on the active basemap, with or without the terrain flag. */
  function region(extra) {
    return [
      {
        region_id: 'CH-2101',
        name: 'Aletsch',
        band: [10, 14],
        z: { 12: { 1455: [2130, 2131] } },
        bytes: 40 * MB,
        savedAt: '2026-08-01T10:00:00.000Z',
        basemapKey: 'openfreemap_liberty',
        deps: [STYLE_URL],
        ...(extra || {}),
      },
    ];
  }

  /** Wire the terrain members onto the bridge `seed` installed. */
  function terrainBridge(options) {
    const bridge = window.pwaBasemapDownloads;
    bridge.areaTerrainClassTileUrls = vi.fn((row) => (row && row.terrain ? CLASS_URLS : []));
    bridge.terrainDataAvailable = vi.fn(() => options.available);
    bridge.terrainDataPreferred = vi.fn(() => options.preferred);
    return bridge;
  }

  it('reads an opted-in area missing a class tile as Incomplete', async () => {
    window.caches.urls = [STYLE_URL, CLASS_URLS[0]];
    seed({ 'basemap.regions': region({ terrain: true }) });
    terrainBridge({ available: true, preferred: false });
    await loadModule();
    openSheet();
    await settle();

    expect(incompleteMeta(firstRowElement())).toBe('Region · Incomplete');
  });

  it('reads an opted-in area holding every class tile as complete', async () => {
    window.caches.urls = [STYLE_URL, ...CLASS_URLS];
    seed({ 'basemap.regions': region({ terrain: true }) });
    terrainBridge({ available: true, preferred: false });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  it('ignores class tiles for an area downloaded without terrain data', async () => {
    window.caches.urls = [STYLE_URL];
    seed({ 'basemap.regions': region() });
    terrainBridge({ available: true, preferred: true });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  // SNOW-1453: the elevation tiles ride on the same flag, on the same terms.
  const ELEVATION_URLS = ['https://dem.example.invalid/dem/2026-11/12/2130/1455.webp'];

  it('reads an opted-in area missing an elevation tile as Incomplete (SNOW-1453)', async () => {
    window.caches.urls = [STYLE_URL, ...CLASS_URLS];
    seed({ 'basemap.regions': region({ terrain: true }) });
    const bridge = terrainBridge({ available: true, preferred: false });
    bridge.areaElevationTileUrls = vi.fn((row) => (row && row.terrain ? ELEVATION_URLS : []));
    await loadModule();
    openSheet();
    await settle();

    expect(incompleteMeta(firstRowElement())).toBe('Region · Incomplete');
  });

  it('reads an opted-in area holding its elevation tiles as complete (SNOW-1453)', async () => {
    window.caches.urls = [STYLE_URL, ...CLASS_URLS, ...ELEVATION_URLS];
    seed({ 'basemap.regions': region({ terrain: true }) });
    const bridge = terrainBridge({ available: true, preferred: false });
    bridge.areaElevationTileUrls = vi.fn((row) => (row && row.terrain ? ELEVATION_URLS : []));
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  it('reads an opted-in area on another basemap as complete without elevation tiles (SNOW-1453 review)', async () => {
    // The real rule: the region is on OpenFreeMap, where 3D cannot draw,
    // so it holds no elevation tiles and is never judged on them.
    window.caches.urls = [STYLE_URL, ...CLASS_URLS];
    seed({ 'basemap.regions': region({ terrain: true }) });
    const bridge = terrainBridge({ available: true, preferred: false });
    const DEM = 'https://dem.example.invalid/dem/2026-11/{z}/{x}/{y}.webp';
    bridge.areaElevationTileUrls = vi.fn((row) =>
      window.pwaBasemapDownloadCore.areaElevationTileURLs(row, DEM, [5, 45, 11, 48]),
    );
    await loadModule();
    openSheet();
    await settle();

    expect(bridge.areaElevationTileUrls).toHaveBeenCalled();
    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toBe(
      'Region · OpenFreeMap',
    );
  });

  it('offers no terrain switch: every download includes terrain', async () => {
    seed({ 'basemap.regions': region() });
    terrainBridge({ available: true, preferred: true });
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-downloads-terrain]')).toBeNull();
  });
});

describe('"Download all" (SNOW-1140)', () => {
  // A new device sees the account's other areas under "Not on this
  // device". One tap restores them all, one at a time, through the same
  // per-row paths "Download here" uses.

  const ACCOUNT_REGION = {
    id: 'region-CH-1000',
    name: 'Aletsch',
    bytes: 0,
    onDevice: false,
    synced: true,
    regionId: 'CH-1000',
    basemapKey: 'openfreemap_liberty',
  };
  const ACCOUNT_CUSTOM = {
    id: 'custom-a9',
    name: 'Ridge',
    storedName: 'Ridge',
    bytes: 0,
    onDevice: false,
    synced: true,
    bbox: [7.9, 46.4, 8.1, 46.6],
    basemapKey: 'openfreemap_liberty',
  };
  const HERE = {
    id: 'region-CH-2101',
    name: 'Verbier',
    bytes: 40 * MB,
    savedAt: '2026-08-01T10:00:00.000Z',
    onDevice: true,
    synced: true,
    basemapKey: 'openfreemap_liberty',
  };

  /**
   * A page with one download lock: each start takes it, and `finish()`
   * records the running area on this device and frees it, broadcasting as
   * the real recorder does.
   */
  function installPage(areas, activeKey = 'openfreemap_liberty') {
    const page = { areas: areas.map((a) => ({ ...a })), busy: false, running: null };
    window.pwaBasemapDownloads = {
      areas: vi.fn(async () => page.areas.map((a) => ({ ...a }))),
      evict: vi.fn(async () => {}),
      rename: vi.fn(async () => true),
      basemapLabel: vi.fn((key) => (key === 'swisstopo_winter' ? 'Swisstopo (CH)' : 'OpenFreeMap')),
      basemapOrder: vi.fn(() => ['openfreemap_liberty', 'swisstopo_winter']),
      activeBasemapKey: vi.fn(() => activeKey),
      isBusy: vi.fn(() => page.busy),
    };
    const begin = (areaId) => {
      page.busy = true;
      page.running = areaId;
      return { started: true, reason: '' };
    };
    window.pwaRegionDownload = {
      start: vi.fn(async (regionId) => begin('region-' + regionId)),
    };
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async (opts) => begin(opts.areaId));
    page.finish = () => {
      const area = page.areas.find((a) => a.id === page.running);
      if (area) area.onDevice = true;
      page.running = null;
      page.busy = false;
      document.dispatchEvent(new CustomEvent('snowdesk:downloads-changed'));
    };
    return page;
  }

  beforeEach(() => {
    installDbStub({});
    window.pwaDownloadsSync = {
      isEnabled: vi.fn(() => true),
      forget: vi.fn(async () => true),
      push: vi.fn(async () => true),
    };
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
    delete window.pwaRegionDownload;
    vi.restoreAllMocks();
  });

  /** The "Download all" control in the open sheet, or null. */
  function downloadAll() {
    return document.querySelector('#map-downloads-sheet [data-hook="group-action"]');
  }

  it('heads the "Not on this device" group when two rows can be restored', async () => {
    installPage([HERE, ACCOUNT_REGION, ACCOUNT_CUSTOM]);
    await loadModule();
    openSheet();
    await settle();

    const actions = document.querySelectorAll('#map-downloads-sheet [data-hook="group-action"]');
    expect(actions).toHaveLength(1);
    const group = actions[0].closest('[data-panel-group]');
    expect(group.querySelector('[data-hook="group-label"]').textContent).toBe('Not on this device');
  });

  it('is not offered for a single restorable row', async () => {
    // That row's own "Download here" is the action.
    installPage([HERE, ACCOUNT_REGION]);
    await loadModule();
    openSheet();
    await settle();

    expect(downloadAll()).toBeNull();
  });

  it('does not count a row too thin to restore', async () => {
    installPage([ACCOUNT_REGION, { ...ACCOUNT_CUSTOM, bbox: null }]);
    await loadModule();
    openSheet();
    await settle();

    expect(downloadAll()).toBeNull();
  });

  it('asks once, then restores the rows in order, one at a time', async () => {
    const page = installPage([ACCOUNT_REGION, ACCOUNT_CUSTOM]);
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await loadModule();
    openSheet();
    await settle();

    downloadAll().click();
    await settle();

    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(confirmSpy).toHaveBeenCalledWith(
      'Download 2 areas to this device? They download one at a time.',
    );
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(true);
    expect(window.pwaRegionDownload.start).toHaveBeenCalledWith('CH-1000', { terrain: false });
    // The first still holds the lock: the second waits.
    expect(window.pwaCustomAreaDownload.restoreArea).not.toHaveBeenCalled();

    page.finish();
    await settle();
    expect(window.pwaCustomAreaDownload.restoreArea).toHaveBeenCalledWith({
      areaId: 'custom-a9',
      bbox: [7.9, 46.4, 8.1, 46.6],
      name: 'Ridge',
      type: 'custom',
      terrain: false,
    });
    page.finish();
    await settle();
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('says once that areas saved for another basemap download with this one', async () => {
    const page = installPage([{ ...ACCOUNT_REGION, basemapKey: 'swisstopo_winter' }, ACCOUNT_CUSTOM]);
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    await loadModule();
    openSheet();
    await settle();

    downloadAll().click();
    await settle();

    // One question, not the per-row one as well.
    expect(confirmSpy).toHaveBeenCalledTimes(1);
    expect(confirmSpy).toHaveBeenCalledWith(
      'Download 2 areas to this device? They download one at a time. 1 of them were saved ' +
        'for another basemap and will download with OpenFreeMap.',
    );
    expect(window.pwaRegionDownload.start).toHaveBeenCalled();
    // Run the queue out, so no listener outlives the test.
    page.finish();
    await settle();
    page.finish();
    await settle();
  });

  it('does nothing when the answer is no', async () => {
    installPage([ACCOUNT_REGION, ACCOUNT_CUSTOM]);
    vi.spyOn(window, 'confirm').mockReturnValue(false);
    await loadModule();
    openSheet();
    await settle();

    downloadAll().click();
    await settle();

    expect(window.pwaRegionDownload.start).not.toHaveBeenCalled();
    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
  });

  it("stops at the first refusal with that refusal's own toast", async () => {
    const page = installPage([ACCOUNT_REGION, ACCOUNT_CUSTOM, { ...ACCOUNT_CUSTOM, id: 'custom-b2' }]);
    window.pwaCustomAreaDownload.restoreArea = vi.fn(async () => ({
      started: false,
      reason: 'over-ceiling',
    }));
    await loadModule();
    openSheet();
    await settle();

    downloadAll().click();
    await settle();
    page.finish();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      'That area is larger than this device can hold.',
    );
    // The third is left as a row.
    expect(window.pwaCustomAreaDownload.restoreArea).toHaveBeenCalledTimes(1);
  });

  it('refuses while offline', async () => {
    installPage([ACCOUNT_REGION, ACCOUNT_CUSTOM]);
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    downloadAll().click();
    await settle();

    expect(window.pwaRegionDownload.start).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      "You're offline — connect to download a new area.",
    );
  });

  it('is disabled on a sheet reopened while the queue runs', async () => {
    const page = installPage([ACCOUNT_REGION, ACCOUNT_CUSTOM, { ...ACCOUNT_CUSTOM, id: 'custom-b2' }]);
    await loadModule();
    openSheet();
    await settle();

    downloadAll().click();
    await settle();
    openSheet();
    await settle();

    expect(downloadAll().hasAttribute('disabled')).toBe(true);
    page.finish();
    await settle();
    page.finish();
    await settle();
    page.finish();
    await settle();
    expect(downloadAll()).toBeNull();
  });
});

describe('the restore notice (SNOW-1140)', () => {
  // Once per account per device: a signed-in user whose account holds
  // areas this device does not is told so on the map, and the notice
  // opens the sheet. Never offline, never anonymous.

  const ACCOUNT_AREAS = [
    { id: 'region-CH-1000', name: 'Aletsch', bytes: 0, onDevice: false, synced: true, regionId: 'CH-1000' },
    {
      id: 'custom-a9',
      name: 'Ridge',
      bytes: 0,
      onDevice: false,
      synced: true,
      bbox: [7.9, 46.4, 8.1, 46.6],
    },
  ];

  function installAreas(areas) {
    window.pwaBasemapDownloads = {
      areas: vi.fn(async () => areas.map((a) => ({ ...a }))),
      basemapLabel: vi.fn(() => 'OpenFreeMap'),
      basemapOrder: vi.fn(() => ['openfreemap_liberty']),
    };
  }

  function setAccount(id) {
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = id;
    document.head.appendChild(meta);
  }

  function notice() {
    return document.getElementById('map-downloads-restore-notice');
  }

  async function boot({ eligible = true, account = '42', areas = ACCOUNT_AREAS } = {}) {
    installDbStub({});
    installAreas(areas);
    if (account) setAccount(account);
    installDownloadsGate({ eligible });
    await loadModule();
    await settle();
  }

  beforeEach(() => {
    window.pwaDownloadsSync = { isEnabled: vi.fn(() => true), adopt: vi.fn(async () => 0) };
    window.localStorage.clear();
    window.sessionStorage.clear();
  });

  afterEach(() => {
    delete window.pwaDownloadsSync;
    document.head.querySelectorAll('meta[name="pwa-user-id"]').forEach((el) => el.remove());
    window.localStorage.clear();
    window.sessionStorage.clear();
    vi.restoreAllMocks();
  });

  it('says how many of the account\'s downloads are not here', async () => {
    await boot();

    expect(notice().classList.contains('hidden')).toBe(false);
    expect(document.getElementById('map-downloads-restore-notice-title').textContent).toBe(
      "2 of your downloads aren't on this device",
    );
  });

  it('reads the list once for itself and adopt', async () => {
    await boot();

    expect(window.pwaBasemapDownloads.areas).toHaveBeenCalledTimes(1);
    expect(window.pwaDownloadsSync.adopt).toHaveBeenCalledWith(expect.any(Array));
  });

  it('says it of one area in the singular', async () => {
    await boot({ areas: ACCOUNT_AREAS.slice(0, 1) });

    expect(document.getElementById('map-downloads-restore-notice-title').textContent).toBe(
      "1 of your downloads isn't on this device",
    );
  });

  it('is shown once per account on this device', async () => {
    await boot();
    expect(notice().classList.contains('hidden')).toBe(false);

    // The next load, same account.
    buildFixture();
    await boot();
    expect(notice().classList.contains('hidden')).toBe(true);

    // Another account on the same device has not seen it.
    buildFixture();
    document.head.querySelectorAll('meta[name="pwa-user-id"]').forEach((el) => el.remove());
    await boot({ account: '43' });
    expect(notice().classList.contains('hidden')).toBe(false);
  });

  it('does not repeat in the session when localStorage is unreadable', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(function (key) {
      if (this === window.localStorage) throw new Error('SecurityError');
      return Object.prototype.hasOwnProperty.call(this, key) ? this[key] : null;
    });
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (key, value) {
      if (this === window.localStorage) throw new Error('SecurityError');
      this[key] = String(value);
    });
    await boot();
    expect(notice().classList.contains('hidden')).toBe(false);

    buildFixture();
    await boot();
    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('is never shown offline', async () => {
    setOnline(false);
    await boot();

    expect(notice().classList.contains('hidden')).toBe(true);
    // And not remembered as shown, so the next online load can show it.
    expect(window.localStorage.length).toBe(0);
  });

  it('is never shown to a signed-out visitor', async () => {
    await boot({ eligible: false, account: '' });

    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('is not shown when everything on the account is already here', async () => {
    await boot({ areas: [{ ...ACCOUNT_AREAS[0], onDevice: true, bytes: 40 * MB }] });

    expect(notice().classList.contains('hidden')).toBe(true);
  });

  it('opens the sheet when tapped, and gets out of the way', async () => {
    await boot();

    document.getElementById('map-downloads-restore-notice-open').click();
    await settle();

    expect(document.getElementById('map-downloads-sheet').hidden).toBe(false);
    expect(notice().classList.contains('hidden')).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// SNOW-1420 — the sheet answers "will this work offline?"
// ---------------------------------------------------------------------------
//
// Each row this device holds carries its verdict as a traffic-light dot and,
// when it is not a yes, one reason line; the foot carries one Sync all. The
// verdict and the run are map_downloads_sync_all.js's (covered in its own
// file), so a stub stands in for it here and these tests cover the painting.

describe('the offline answer on each row, and Sync all (SNOW-1420)', () => {
  const REGION_ID = 'region-CH-2101';

  /**
   * A stand-in for window.pwaDownloadsSyncAll: a fixed verdict per bucket
   * id, a run state the test sets, and a press it can settle.
   */
  function installSyncAll(verdicts, options) {
    const opts = options || {};
    const records = opts.records || {};
    const stub = {
      runState: { running: false, current: '', label: '', index: 0, count: 0, step: null, pending: [] },
      records: vi.fn(
        async () =>
          new Map(
            [...new Set([...Object.keys(verdicts), ...Object.keys(records)])].map((id) => [
              id,
              { id, ...(records[id] || {}) },
            ]),
          ),
      ),
      verdict: vi.fn((record) => (record && verdicts[record.id]) || { verdict: 'unknown', reason: '' }),
      state: vi.fn(() => stub.runState),
      press: vi.fn(async (ids, onChange) => {
        stub.pressedWith = ids;
        onChange();
        return opts.result || { total: ids.length, ready: ids.length, waiting: 0, outcomes: [] };
      }),
      stop: vi.fn(),
      outcomeOf: vi.fn(() => 'ready'),
      closing: vi.fn((_result, ids) => ({
        areas: ids.map((id) => ({ id, outcome: (opts.outcomes || {})[id] || 'ready' })),
        queue: opts.queue || '',
      })),
    };
    window.pwaDownloadsSyncAll = stub;
    return stub;
  }

  function rowDot() {
    return firstRowElement().querySelector('[data-row-status]');
  }

  function rowNotice() {
    return firstRowElement().querySelector('[data-row-notice]');
  }

  function syncAllButton() {
    return document.querySelector('#map-downloads-sheet [data-downloads-sync-all]');
  }

  afterEach(() => {
    delete window.pwaDownloadsSyncAll;
  });

  it('paints a yes green and says it only to a screen reader', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({ [REGION_ID]: { verdict: 'ready', reason: '' } });
    await loadModule();
    openSheet();
    await settle();

    expect(rowDot().classList.contains('bg-sync-ok')).toBe(true);
    expect(rowDot().getAttribute('data-area-verdict')).toBe('ready');
    expect(rowNotice().textContent).toBe('Works offline');
    expect(rowNotice().classList.contains('sr-only')).toBe(true);
  });

  it('paints stale bulletins amber, with the reason on its own line', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({ [REGION_ID]: { verdict: 'refresh', reason: 'conditions' } });
    await loadModule();
    openSheet();
    await settle();

    expect(rowDot().classList.contains('bg-sync-partial')).toBe(true);
    expect(rowNotice().textContent).toBe('Bulletins out of date');
    expect(rowNotice().classList.contains('hidden')).toBe(false);
    expect(rowNotice().classList.contains('sr-only')).toBe(false);
  });

  it('paints an area missing its terrain amber, with its reason (SNOW-1483)', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({ [REGION_ID]: { verdict: 'refresh', reason: 'terrain' } });
    await loadModule();
    openSheet();
    await settle();

    expect(rowDot().classList.contains('bg-sync-partial')).toBe(true);
    expect(rowNotice().textContent).toBe('Terrain not saved');
    expect(rowNotice().classList.contains('hidden')).toBe(false);
  });

  it('paints missing map data red, and an unchecked area grey', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    installSyncAll({
      [REGION_ID]: { verdict: 'open-map', reason: '' },
      'custom-a1': { verdict: 'unknown', reason: '' },
    });
    await loadModule();
    openSheet();
    await settle();

    const byVerdict = Object.fromEntries(
      Array.from(document.querySelectorAll('#map-downloads-sheet [data-row-status]')).map((dot) => [
        dot.getAttribute('data-area-verdict'),
        dot.closest('li').querySelector('[data-row-notice]').textContent,
      ]),
    );
    expect(byVerdict).toEqual({ 'open-map': 'Map data missing', unknown: 'Not checked yet' });
  });

  it('shows the row a Sync all is on as syncing', async () => {
    seed({ 'basemap.regions': REGIONS });
    const stub = installSyncAll({ [REGION_ID]: { verdict: 'ready', reason: '' } });
    stub.runState = { running: true, current: REGION_ID, label: 'Syncing… (1 of 1)' };
    await loadModule();
    openSheet();
    await settle();

    expect(rowDot().getAttribute('data-area-verdict')).toBe('running');
    expect(rowDot().classList.contains('animate-pulse')).toBe(true);
    expect(rowNotice().textContent).toBe('Syncing…');
  });

  it('drops the bulletins clause from the meta when the reason line shows', async () => {
    // Hugo, 2026-11-04: "Bulletins out of date" under the meta is the one
    // caveat; "· Bulletins saved 3 Nov" beside it would say it twice.
    const earlier = new Date();
    earlier.setDate(earlier.getDate() - 3);
    seed({
      'basemap.customAreas': [{ ...CUSTOM_AREAS[0], contentAt: earlier.toISOString() }],
    });
    installSyncAll({ 'custom-a1': { verdict: 'refresh', reason: 'conditions' } });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-meta]').textContent).not.toContain(
      'Bulletins saved',
    );
    expect(rowNotice().textContent).toBe('Bulletins out of date');
  });

  it('paints nothing on a page with no verdict module, and keeps the meta clause', async () => {
    // A shell cached before SNOW-1420 has no map_downloads_sync_all.js.
    const earlier = new Date();
    earlier.setDate(earlier.getDate() - 3);
    seed({
      'basemap.customAreas': [{ ...CUSTOM_AREAS[0], contentAt: earlier.toISOString() }],
    });
    await loadModule();
    openSheet();
    await settle();

    expect(rowDot()).toBeNull();
    expect(rowNotice()).toBeNull();
    expect(firstRowElement().querySelector('[data-row-meta]').textContent).toContain(
      'Bulletins saved',
    );
  });

  it('gives a row this device does not hold no dot and no reason', async () => {
    seed({});
    installSyncAll({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'region-CH-2000', name: "Pays d'Enhaut", bytes: 0, onDevice: false, synced: true },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-row-status]')).toBeNull();
    expect(row.querySelector('[data-row-notice]')).toBeNull();
    // And Sync all has nothing to run over.
    expect(syncAllButton().hidden).toBe(true);
  });

  it('gives an orphan an amber dot and no reason line (Hugo, 12 Nov 2026)', async () => {
    seed({});
    installSyncAll({});
    await loadModule();
    window.pwaBasemapDownloads.areas.mockResolvedValueOnce([
      { id: 'orphan-1', orphaned: true, bytes: 5 * MB, savedAt: undefined },
    ]);
    openSheet();
    await settle();

    const row = firstRowElement();
    const dot = row.querySelector('[data-row-status]');
    expect(dot.getAttribute('data-area-verdict')).toBe('incomplete');
    expect(dot.classList.contains('bg-sync-partial')).toBe(true);
    const notice = row.querySelector('[data-row-notice]');
    expect(notice.textContent).toBe('');
    expect(notice.classList.contains('hidden')).toBe(true);
    // An orphan is not synced, so Sync all still has nothing to run over.
    expect(syncAllButton().hidden).toBe(true);
  });

  it('shows Sync all once there is something on this device to sync', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({});
    await loadModule();
    openSheet();
    await settle();

    expect(syncAllButton().hidden).toBe(false);
    expect(syncAllButton().disabled).toBe(false);
  });

  it('hides Sync all on a device with no downloads', async () => {
    seed({});
    installSyncAll({});
    await loadModule();
    openSheet();
    await settle();

    expect(syncAllButton().hidden).toBe(true);
  });

  it('disables Sync all, with the progress as its label, while it runs', async () => {
    seed({ 'basemap.regions': REGIONS });
    const stub = installSyncAll({});
    stub.runState = { running: true, current: REGION_ID, label: 'Syncing… (1 of 1)' };
    await loadModule();
    openSheet();
    await settle();

    expect(syncAllButton().disabled).toBe(true);
    const running = syncAllButton().querySelector('[data-sync-all-state="running"]');
    expect(running.classList.contains('hidden')).toBe(false);
    expect(running.textContent).toBe('Syncing… (1 of 1)');
    expect(
      syncAllButton().querySelector('[data-sync-all-state="idle"]').classList.contains('hidden'),
    ).toBe(true);
  });

  it('runs over every area on this device, in the sheet order', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    const stub = installSyncAll({});
    await loadModule();
    openSheet();
    await settle();

    syncAllButton().click();
    await settle();

    const listed = Array.from(
      document.querySelectorAll('#map-downloads-sheet [data-group-rows] > li [data-row-label]'),
    ).length;
    expect(stub.press).toHaveBeenCalledTimes(1);
    expect(stub.pressedWith).toHaveLength(listed);
    expect(stub.pressedWith).toEqual(expect.arrayContaining([REGION_ID, 'custom-a1']));
    expect(window.pwaLayerSyncStatus.refresh).toHaveBeenCalled();
  });

  it('refuses while offline, with the toast Sync now gives', async () => {
    seed({ 'basemap.regions': REGIONS });
    const stub = installSyncAll({});
    await loadModule();
    openSheet();
    await settle();
    setOnline(false);

    syncAllButton().click();
    await settle();

    expect(stub.press).not.toHaveBeenCalled();
    expect(window.MapSheet.toast).toHaveBeenCalledWith('Syncing needs a connection.');
  });

  // SNOW-1487: the toast a run ends on names every area with its outcome.
  it('names every area with how it went once the run settles', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    installSyncAll(
      {},
      { outcomes: { 'custom-a1': 'unfinished' }, queue: '1 change still waiting to send' },
    );
    await loadModule();
    openSheet();
    await settle();

    syncAllButton().click();
    await settle();

    const text = window.MapSheet.toast.mock.calls.at(-1)[0];
    expect(text).toContain('Aletsch: up to date');
    expect(text).toContain("Custom area 1: didn't finish");
    expect(text).toContain('1 change still waiting to send');
  });

  it('names each area even when every one came up to date', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({});
    await loadModule();
    openSheet();
    await settle();

    syncAllButton().click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith('Aletsch: up to date');
  });
});

// SNOW-1487: Sync all says what it is doing, and a failed addition has a
// notice of its own under the row, which never changes the row's dot.
describe('what a sync is doing, and what it could not add (SNOW-1487)', () => {
  const REGION_ID = 'region-CH-2101';
  const STEP = { done: 0, total: 40, neededMb: 12, freeMb: null };

  function installSyncAll(verdicts, options) {
    const opts = options || {};
    const records = opts.records || {};
    const stub = {
      runState: { running: false, current: '', label: '', index: 0, count: 0, step: null, pending: [] },
      records: vi.fn(async () => new Map(Object.entries(records).map(([id, record]) => [id, { id, ...record }]))),
      verdict: vi.fn((record) => (record && verdicts[record.id]) || { verdict: 'ready', reason: '' }),
      state: vi.fn(() => stub.runState),
      press: vi.fn(async (_ids, onChange) => {
        if (opts.during) await opts.during(stub, onChange);
        onChange();
        return { total: 1, ready: 1, waiting: 0, outcomes: [] };
      }),
      stop: vi.fn(),
      outcomeOf: vi.fn(() => 'ready'),
      closing: vi.fn((_result, ids) => ({ areas: ids.map((id) => ({ id, outcome: 'ready' })), queue: '' })),
    };
    window.pwaDownloadsSyncAll = stub;
    return stub;
  }

  /** A record whose last sync left `steps` unfinished. */
  const withSteps = (steps, at) => ({ verified: { at: at || new Date().toISOString(), map: 'yes', steps } });

  const rowsById = () =>
    Object.fromEntries(
      Array.from(document.querySelectorAll('#map-downloads-sheet li[data-row-area]')).map((li) => [
        li.getAttribute('data-row-area'),
        li,
      ]),
    );

  afterEach(() => {
    delete window.pwaDownloadsSyncAll;
    delete window.pwaCachedStampCore;
  });

  it.each([
    ['basemap', 'network', "The Swiss map didn't finish: the connection dropped.", 'Try again'],
    ['terrain', 'interrupted', 'Terrain stopped part way.', 'Carry on'],
    ['basemap', 'budget', 'The Swiss map would take you over your download limit.', 'Change limit'],
    ['terrain', 'quota', "Terrain won't fit: this phone is nearly full.", null],
    ['basemap', 'plan', "The Swiss map couldn't be reached.", 'Try again'],
  ])('says why a %s addition failed (%s), with its remedy, under a green dot', async (step, reason, words, remedy) => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({}, { records: { [REGION_ID]: withSteps([{ step, reason, ...STEP }]) } });
    await loadModule();
    openSheet();
    await settle();

    const row = firstRowElement();
    expect(row.querySelector('[data-row-status]').getAttribute('data-area-verdict')).toBe('ready');
    const notices = row.querySelectorAll('[data-row-step-notice]');
    expect(notices).toHaveLength(1);
    expect(notices[0].querySelector('[data-row-step-notice-text]').textContent).toBe(words);
    const button = notices[0].querySelector('[data-row-step-remedy]');
    if (remedy === null) expect(button).toBeNull();
    else expect(button.textContent).toBe(remedy);
  });

  it('shows no notice for a step that is not an addition', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({}, {
      records: { [REGION_ID]: withSteps([{ step: 'content', reason: 'network', ...STEP }]) },
    });
    await loadModule();
    openSheet();
    await settle();

    expect(firstRowElement().querySelector('[data-row-step-notice]')).toBeNull();
  });

  it('syncs that row again on Try again and on Carry on', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({}, {
      records: {
        [REGION_ID]: withSteps([
          { step: 'basemap', reason: 'network', ...STEP },
          { step: 'terrain', reason: 'interrupted', ...STEP },
        ]),
      },
    });
    await loadModule();
    openSheet();
    await settle();

    const buttons = firstRowElement().querySelectorAll('[data-row-step-remedy]');
    expect([...buttons].map((button) => button.textContent)).toEqual(['Try again', 'Carry on']);
    buttons[0].click();
    await settle();
    await settle();
    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledWith(REGION_ID, expect.any(Function));
    firstRowElement().querySelectorAll('[data-row-step-remedy]')[1].click();
    await settle();
    expect(window.pwaBasemapDownloads.syncArea).toHaveBeenCalledTimes(2);
  });

  it('takes the reader to the download limit on Change limit', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({}, { records: { [REGION_ID]: withSteps([{ step: 'basemap', reason: 'budget', ...STEP }]) } });
    await loadModule();
    openSheet();
    await settle();

    firstRowElement().querySelector('[data-row-step-remedy]').click();

    expect(document.activeElement).toBe(document.getElementById('map-downloads-budget'));
    expect(window.pwaBasemapDownloads.syncArea).not.toHaveBeenCalled();
  });

  it('paints the row a run is on with its step, its counts and a bar, and the rest as waiting', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    const stub = installSyncAll({});
    stub.runState = {
      running: true,
      current: REGION_ID,
      label: 'Syncing 1 of 2 areas',
      index: 1,
      count: 2,
      step: { name: 'map', done: 212, total: 528 },
      pending: ['custom-a1'],
    };
    await loadModule();
    openSheet();
    await settle();

    const rows = rowsById();
    const progress = rows[REGION_ID].querySelector('[data-row-progress]');
    expect(progress.querySelector('[data-row-progress-step]').textContent).toBe('Saving the map');
    expect(progress.querySelector('[data-row-progress-counts]').textContent).toBe('212 of 528');
    expect(progress.querySelector('[data-row-progress-bar]').style.width).toBe('40%');
    expect(progress.querySelector('[data-row-progress-track]').getAttribute('aria-valuenow')).toBe('40');
    expect(rows['custom-a1'].querySelector('[data-row-progress]')).toBeNull();
    expect(rows['custom-a1'].querySelector('[data-row-notice]').textContent).toBe('Waiting');
    expect(
      document.querySelector('#map-downloads-sheet [data-sync-all-state="running"]').textContent,
    ).toBe('Syncing 1 of 2 areas');
  });

  it('moves the counts in place as they change', async () => {
    seed({ 'basemap.regions': REGIONS });
    const stub = installSyncAll({}, {
      during: async (self, onChange) => {
        self.runState = {
          running: true,
          current: REGION_ID,
          label: 'Syncing 1 of 1 areas',
          index: 1,
          count: 1,
          step: { name: 'terrain', done: 1, total: 4 },
          pending: [],
        };
        onChange();
        await settle();
        self.runState = { ...self.runState, step: { name: 'terrain', done: 3, total: 4 } };
        onChange({ progress: true });
        self.seen = firstRowElement().querySelector('[data-row-progress-counts]').textContent;
        self.runState = { running: false, current: '', label: '', index: 0, count: 0, step: null, pending: [] };
      },
    });
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('#map-downloads-sheet [data-downloads-sync-all]').click();
    await settle();
    await settle();

    expect(stub.seen).toBe('3 of 4');
  });

  it('offers Stop while a run goes, and stops it', async () => {
    seed({ 'basemap.regions': REGIONS });
    const stub = installSyncAll({});
    stub.runState = { running: true, current: REGION_ID, label: 'Syncing 1 of 1 areas', index: 1, count: 1, step: null, pending: [] };
    await loadModule();
    openSheet();
    await settle();

    const stop = document.querySelector('#map-downloads-sheet [data-downloads-sync-stop]');
    expect(stop.hidden).toBe(false);
    stop.click();
    expect(stub.stop).toHaveBeenCalledTimes(1);
  });

  it('hides Stop with no run going', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({});
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-downloads-sync-stop]').hidden).toBe(true);
  });

  it('says when the areas were last synced and how many did not finish, read from the records', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    const earlier = new Date(Date.now() - 60 * 60 * 1000).toISOString();
    const newest = new Date().toISOString();
    // A fresh page over what the last sync stamped: nothing in memory.
    installSyncAll({}, {
      records: {
        [REGION_ID]: withSteps([{ step: 'basemap', reason: 'network', ...STEP }], earlier),
        'custom-a1': withSteps([], newest),
      },
    });
    await import('../../static/js/cached_stamp_core.js');
    await loadModule();
    openSheet();
    await settle();

    const foot = document.querySelector('#map-downloads-sheet [data-downloads-sync-foot]');
    expect(foot.hidden).toBe(false);
    const when = window.pwaCachedStampCore.formatStamp(newest);
    expect(foot.textContent).toBe(`Last synced ${when} · 1 area didn't finish`);
  });

  it('says nothing under Sync all for areas never synced', async () => {
    seed({ 'basemap.regions': REGIONS });
    installSyncAll({});
    await import('../../static/js/cached_stamp_core.js');
    await loadModule();
    openSheet();
    await settle();

    expect(document.querySelector('#map-downloads-sheet [data-downloads-sync-foot]').hidden).toBe(true);
  });
});

// SNOW-1418: what an area holds, revealed under its row by the row's
// chevron. The rows themselves are `inventoryFor`'s (covered in
// test_offline_journey_core.js); these cover the disclosure and the
// painting, over the real core and a stubbed record map.
describe('the inventory under a row (SNOW-1418)', () => {
  const REGION_ID = 'region-CH-2101';
  const TODAY = new Date().toISOString();
  const TOUR_URL = '/routes/ski-tours/t1/feature.json';

  const record = (fields) => ({
    contentAt: TODAY,
    verified: { at: TODAY, map: 'yes', content: 'yes', principal: '42' },
    items: {
      trips: [{ uuid: 'trip', name: 'Saturday', urls: ['/trips/trip/'] }],
      pins: [],
      routes: [{ uuid: 'route' }],
      principal: '42',
      tours: [{ uuid: 't1', name: 'Tour', urls: [TOUR_URL] }],
      reports: [{ id: 'r1' }],
    },
    ...(fields || {}),
  });

  /** The verdict stub, over records the test names, and the real core. */
  async function boot(records, options) {
    const opts = options || {};
    window.pwaDownloadsSyncAll = {
      records: vi.fn(async () => new Map(Object.entries(records))),
      verdict: vi.fn(() => ({ verdict: 'ready', reason: '' })),
      state: vi.fn(() => ({ running: false, current: '', label: '' })),
      press: vi.fn(),
      shortfall: vi.fn(() => ''),
    };
    window.pwaMapOverlayCache = {
      readOverlay: vi.fn(async (resource) =>
        opts.overlay !== undefined
          ? opts.overlay
          : resource === 'routes'
            ? { geojson: { features: [{ properties: { uuid: 'route' } }] } }
            : { geojson: { features: [{ properties: { submission: 'r1' } }] } },
      ),
    };
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = '42';
    document.head.appendChild(meta);
    await import('../../static/js/cached_stamp_core.js');
    await import('../../static/js/offline_journey_core.js');
    await loadModule();
    if (opts.held !== undefined) {
      window.pwaBasemapDownloads.heldContent = vi.fn(async () => opts.held);
    }
    openSheet();
    await settle();
  }

  afterEach(() => {
    delete window.pwaDownloadsSyncAll;
    delete window.pwaMapOverlayCache;
    delete window.pwaOfflineJourneyCore;
    document.head.querySelectorAll('meta[name="pwa-user-id"]').forEach((el) => el.remove());
  });

  const toggleOf = (li) => li.querySelector('[data-row-disclosure]');
  const rowsByLabel = () =>
    Object.fromEntries(
      Array.from(document.querySelectorAll('#map-downloads-sheet [data-group-rows] > li')).map(
        (li) => [li.querySelector('[data-row-label]').textContent, li],
      ),
    );
  const items = (li) =>
    Object.fromEntries(
      Array.from(li.querySelectorAll('[data-inventory-item]')).map((item) => [
        item.querySelector('[data-inventory-label]').textContent,
        {
          value: item.querySelector('[data-inventory-value]').textContent,
          state: item.getAttribute('data-inventory-state'),
        },
      ]),
    );

  it('opens the inventory under the row and says so to a screen reader', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    const li = firstRowElement();
    const toggle = toggleOf(li);

    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(toggle.getAttribute('aria-label')).toBe("What's in Aletsch");
    expect(toggle.getAttribute('aria-controls')).toBe('downloads-row-inventory-' + REGION_ID);
    expect(li.querySelector('[data-row-panel]').id).toBe('downloads-row-inventory-' + REGION_ID);

    toggle.click();
    await settle();

    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const listed = items(li);
    expect(Object.keys(listed)).toEqual([
      'Map',
      'Avalanche bulletin',
      'Weather',
      'Your routes',
      'Trips',
      'SAC tours',
      'Community reports',
    ]);
    expect(listed['Map'].value).toBe('40.0 MB');
    expect(listed['Avalanche bulletin'].value).toBe('Today');
    expect(listed['Weather'].value).toMatch(/^Today \d\d:\d\d$/);
    expect(listed['Your routes']).toEqual({ value: '1', state: 'yes' });
    expect(listed['Community reports']).toEqual({ value: '1', state: 'yes' });
    expect(li.querySelector('[data-inventory-status]').textContent).toBe('Works offline');
  });

  // SNOW-1487: the sizes are measured from the bucket by URL class.
  it('shows the map and terrain sizes the bucket was measured to hold', async () => {
    seed({ 'basemap.regions': REGIONS });
    window.caches.measured = { mapBytes: 35 * MB, terrainBytes: 5 * MB, terrainHeld: true };
    await boot({ [REGION_ID]: record({ terrain: true, bytes: 40 * MB }) });
    window.pwaBasemapDownloads.terrainExpected = () => true;
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(window.pwaBasemapDownloads.measureAreaInventory).toHaveBeenCalledWith(
      REGION_ID,
      expect.objectContaining({ terrain: true }),
    );
    expect(Object.keys(listed).slice(0, 2)).toEqual(['Map', 'Terrain']);
    expect(listed['Map'].value).toBe('35.0 MB');
    expect(listed['Terrain']).toEqual({ value: '5.0 MB', state: 'yes' });
  });

  it('never says 0 MB: a class with nothing measured in it shows no size', async () => {
    seed({ 'basemap.regions': REGIONS });
    window.caches.measured = { mapBytes: 0, terrainBytes: 0, terrainHeld: true };
    await boot({ [REGION_ID]: record({ terrain: true, bytes: 40 * MB }) });
    window.pwaBasemapDownloads.terrainExpected = () => true;
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(listed['Map'].value).toBe('');
    expect(listed['Terrain'].value).toBe('');
    for (const item of Object.values(listed)) expect(item.value).not.toMatch(/^0(\.0)? MB$/);
  });

  it('paints the other readings without waiting for the bucket to be measured', async () => {
    seed({ 'basemap.regions': REGIONS });
    // Nothing cached: only a reading of the overlay store says so.
    await boot({ [REGION_ID]: record({ bytes: 40 * MB }) }, { overlay: { geojson: null } });
    let measuredNow = () => {};
    window.pwaBasemapDownloads.measureAreaInventory.mockImplementationOnce(
      () => new Promise((resolve) => (measuredNow = resolve)),
    );
    toggleOf(firstRowElement()).click();
    await settle();

    expect(items(firstRowElement())['Your routes'].state).not.toBe('yes');
    expect(items(firstRowElement())['Map'].value).toBe('');

    measuredNow({ mapBytes: 35 * MB, terrainBytes: 0, terrainHeld: null });
    await settle();
    expect(items(firstRowElement())['Map'].value).toBe('35.0 MB');
  });

  it('shows no size until the bucket has been measured', async () => {
    seed({ 'basemap.regions': REGIONS });
    window.caches.measured = null;
    await boot({ [REGION_ID]: record({ bytes: 40 * MB }) });
    toggleOf(firstRowElement()).click();
    await settle();

    expect(items(firstRowElement())['Map'].value).toBe('');
  });

  it('reads the terrain row from its own tiles, not from the map', async () => {
    seed({ 'basemap.regions': REGIONS });
    window.caches.measured = { mapBytes: 35 * MB, terrainBytes: 4 * MB, terrainHeld: false };
    await boot({ [REGION_ID]: record({ terrain: true, bytes: 40 * MB }) });
    window.pwaBasemapDownloads.terrainExpected = () => true;
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(listed['Map'].state).toBe('yes');
    expect(listed['Terrain'].state).toBe('partial');
  });

  it('says the Swiss map is not added yet for an area still to gain it', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    window.pwaBasemapDownloads.swissMapMissing = vi.fn(() => true);
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(Object.keys(listed).slice(0, 2)).toEqual(['Map', 'Swiss map']);
    expect(listed['Swiss map']).toEqual({ value: 'Not added yet', state: 'partial' });
  });

  it('says terrain is not saved for an area downloaded without it', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    window.pwaBasemapDownloads.terrainExpected = () => true;
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(listed['Terrain']).toEqual({ value: 'Not saved', state: 'missing' });
    expect(listed['Map'].value).toBe('40.0 MB');
  });

  it('lists no Terrain row for an area that should hold none (SNOW-1483)', async () => {
    // Outside the terrain tiles' coverage, or on a page that fetches none:
    // a row saying "Not saved" would be one no Sync could ever fill.
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    window.pwaBasemapDownloads.terrainDataAvailable = () => true;
    window.pwaBasemapDownloads.terrainExpected = vi.fn(() => false);
    toggleOf(firstRowElement()).click();
    await settle();

    const listed = items(firstRowElement());
    expect(window.pwaBasemapDownloads.terrainExpected).toHaveBeenCalled();
    expect(listed['Terrain']).toBeUndefined();
    expect(listed['Map'].value).toBe('40.0 MB');
  });

  it('closes again on a second press', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    const toggle = toggleOf(firstRowElement());

    toggle.click();
    toggle.click();
    await settle();

    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(firstRowElement().querySelector('[data-inventory-item]')).toBeNull();
  });

  it('opens one row at a time', async () => {
    seed({ 'basemap.regions': REGIONS, 'basemap.customAreas': CUSTOM_AREAS });
    await boot({ [REGION_ID]: record(), 'custom-a1': record() });
    const rows = rowsByLabel();

    toggleOf(rows['Aletsch']).click();
    toggleOf(rows['Custom area 1']).click();
    await settle();

    expect(toggleOf(rows['Aletsch']).getAttribute('aria-expanded')).toBe('false');
    expect(rows['Aletsch'].querySelector('[data-inventory-item]')).toBeNull();
    expect(rows['Custom area 1'].querySelector('[data-inventory-item]')).not.toBeNull();
  });

  it('keeps the open row open across a render', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    toggleOf(firstRowElement()).click();
    await settle();

    window.pwaDownloadsManager.open();
    await settle();

    expect(toggleOf(firstRowElement()).getAttribute('aria-expanded')).toBe('true');
    expect(firstRowElement().querySelector('[data-inventory-item]')).not.toBeNull();
  });

  it('repaints a row the worker says is not held', async () => {
    seed({ 'basemap.regions': REGIONS });
    // The trip's page is held; the tour's Feature is not.
    await boot({ [REGION_ID]: record() }, { held: new Set([window.location.origin + '/trips/trip/']) });
    toggleOf(firstRowElement()).click();
    await settle();
    await settle();

    const listed = items(firstRowElement());
    expect(window.pwaBasemapDownloads.heldContent).toHaveBeenCalledWith(
      expect.arrayContaining([window.location.origin + TOUR_URL]),
    );
    expect(listed['SAC tours'].state).toBe('partial');
    expect(listed['Trips'].state).toBe('yes');
    const tours = firstRowElement().querySelector('[data-inventory-item="tours"] [data-inventory-dot]');
    expect(tours.classList.contains('bg-sync-partial')).toBe(true);
  });

  it('keeps the stage reading when the overlay store cannot be read', async () => {
    seed({ 'basemap.regions': REGIONS });
    // readOverlay's null: no pwaDb, Reset Required, or a throw.
    await boot({ [REGION_ID]: record() }, { overlay: null });
    toggleOf(firstRowElement()).click();
    await settle();
    await settle();

    const listed = items(firstRowElement());
    expect(listed['Your routes'].state).toBe('yes');
    expect(listed['Community reports'].state).toBe('yes');
  });

  it('marks stamped routes and reports missing when nothing is cached', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() }, { overlay: { geojson: null } });
    toggleOf(firstRowElement()).click();
    await settle();
    await settle();

    const listed = items(firstRowElement());
    expect(listed['Your routes'].state).not.toBe('yes');
    expect(listed['Community reports'].state).not.toBe('yes');
  });

  it('opens from the keyboard', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({ [REGION_ID]: record() });
    const toggle = toggleOf(firstRowElement());

    toggle.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle();

    expect(toggle.getAttribute('aria-expanded')).toBe('true');
  });

  it('gives no chevron to a row this device does not hold', async () => {
    seed({ 'basemap.regions': REGIONS });
    await boot({});
    // The base layer and an account-only row have nothing here to list;
    // an area on this device does.
    const toggles = document.querySelectorAll('#map-downloads-sheet [data-row-disclosure]');
    const panels = document.querySelectorAll('#map-downloads-sheet [data-row-panel]');
    expect(toggles.length).toBe(panels.length);
    for (const toggle of toggles) {
      expect(toggle.getAttribute('data-row-disclosure')).not.toBe('');
    }
  });
});

describe('Copy report, in the header menu (SNOW-1488)', () => {
  afterEach(() => {
    delete window.pwaOfflineAudit;
    document.querySelector('[data-offline-audit-host]')?.remove();
  });

  /** The sheet's hidden report host, as _map_downloads_sheet.html renders it. */
  function mountHost() {
    const host = document.createElement('div');
    host.hidden = true;
    host.setAttribute('data-offline-audit-host', '');
    host.setAttribute('data-terrain-class-tile-url', 'https://terrain.example/{z}/{x}/{y}.png');
    document.body.appendChild(host);
    return host;
  }

  it('copies the report collected against the hidden host, and says so', async () => {
    const host = mountHost();
    const copyReport = vi.fn(async () => true);
    window.pwaOfflineAudit = { copyReport };
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('#map-downloads-sheet [data-downloads-copy-report]').click();
    await settle();

    expect(copyReport).toHaveBeenCalledWith(host);
    expect(window.MapSheet.toast).toHaveBeenCalledWith(
      'Report copied. Paste it into a message to send it.',
    );
  });

  it('says so when the copy fails', async () => {
    mountHost();
    window.pwaOfflineAudit = { copyReport: vi.fn(async () => false) };
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('#map-downloads-sheet [data-downloads-copy-report]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith("The report couldn't be copied.");
  });

  it('says so when the report module is missing', async () => {
    await loadModule();
    openSheet();
    await settle();

    document.querySelector('#map-downloads-sheet [data-downloads-copy-report]').click();
    await settle();

    expect(window.MapSheet.toast).toHaveBeenCalledWith("The report couldn't be copied.");
  });
});
