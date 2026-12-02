// @ts-check
/*
 * static/js/map_downloads_sync_all.js — the Downloads sheet's answer to
 * "will this work offline?" (SNOW-1420).
 *
 * The Downloads sheet is the one home for offline
 * (docs/decisions/downloads-is-the-home-for-offline.md). Each of its rows
 * carries one area's verdict as a traffic-light dot. This module owns that
 * answer and nothing else; `map_downloads_manager.js` paints it on every
 * render.
 *
 * The verdict
 * -----------
 * Read from the stored record alone, through `offline_journey_core.js`'s
 * `stagesFromRecord` and `verdictFor` — the reading SNOW-1415's connection
 * panel used, moved here with it, so a verdict cannot differ between the
 * surfaces that still read the same core (/offline/'s own journey).
 *
 * SNOW-1583: the record's `outcome` decides it — green when everything
 * is on the device, amber when the map is and something else is not, red
 * when the map is not (docs/decisions/the-map-decides-whether-an-area-works-offline.md).
 * A record from before the outcome reads through the legacy table in
 * `basemap_download_core.js`'s `recordOutcome`, with the probes the sheet
 * took (a missing render dependency, a missing Swiss map). One rule is
 * this surface's own: a legacy area no tile-capable page has checked (an
 * unknown map, and no outcome) reads "Not checked yet".
 *
 * No Sync all
 * -----------
 * The sheet's foot carried a Sync all (SNOW-1420, SNOW-1487) until Hugo
 * took it out on 19 Nov 2026: it took the room the list needed. Each row's
 * "…" menu keeps its own Sync now, the one way to sync from this sheet.
 * The module keeps its name, and `window.pwaDownloadsSyncAll` its, because
 * the service-worker shell and every cached page load it by that name.
 */

(function () {
  'use strict';

  /**
   * The account this page was rendered for — base.html's `pwa-user-id`,
   * '' when signed out. A stamped things answer is read back only to the
   * account it was stamped for.
   *
   * @returns {string}
   */
  function currentPrincipal() {
    const meta = document.querySelector('meta[name="pwa-user-id"]');
    return (meta && meta.getAttribute('content')) || '';
  }

  /**
   * The pinned bucket id a stored record names: a custom area's own `id`,
   * or a region's id through `basemap_download_core.js`'s
   * `areaIdForRegion`, which owns that format.
   *
   * @param {any} entry A `basemap.regions` or `basemap.customAreas` row.
   * @param {boolean} isRegion Which store it came out of.
   * @returns {string}
   */
  function bucketIdFor(entry, isRegion) {
    if (!isRegion) return entry && entry.id ? String(entry.id) : '';
    if (!entry || !entry.region_id) return '';
    const core = /** @type {any} */ (self).pwaBasemapDownloadCore;
    if (!core || typeof core.areaIdForRegion !== 'function') return '';
    return core.areaIdForRegion(entry.region_id);
  }

  /**
   * Every stored area record, keyed by its bucket id — the id the sheet's
   * rows carry. Never throws: an IndexedDB that will not answer yields an
   * empty map, and every row then reads "Not checked yet".
   *
   * @returns {Promise<Map<string, Object>>}
   */
  async function records() {
    /** @type {Map<string, Object>} */
    const byId = new Map();
    const db = /** @type {any} */ (window).pwaDb;
    if (!db || typeof db.get !== 'function') return byId;
    try {
      const rows = await Promise.all([
        db.get('meta:app', 'basemap.regions'),
        db.get('meta:app', 'basemap.customAreas'),
      ]);
      rows.forEach((row, index) => {
        const list = row && row.value;
        if (!Array.isArray(list)) return;
        list.forEach((entry) => {
          const id = bucketIdFor(entry, index === 0);
          if (id) byId.set(id, entry);
        });
      });
    } catch (_err) {
      // Best-effort, per the docstring.
    }
    return byId;
  }

  /**
   * One area's answer, from its record and the probes the sheet took.
   *
   * SNOW-1483: an area that should hold terrain data and was saved
   * without it (`pwaBasemapDownloads.terrainExpected`) reads amber, as
   * one still to gain its Swiss map does (SNOW-1583). SNOW-1583 dropped
   * the reason: the dot carries the state, and `reason` is always ''.
   *
   * @param {Object|undefined} record
   * @param {Date} [now]
   * @param {{depsMissing?: boolean, partsMissing?: boolean}} [probes]
   *   SNOW-844's render-dependency probe: `depsMissing` when the area's
   *   bucket lacks what its map draws with, `partsMissing` when it lacks
   *   another part's (the Swiss map's, the terrain's) — amber, not red.
   * @returns {{verdict: 'ready'|'refresh'|'open-map'|'unknown', reason: ''}}
   */
  function verdict(record, now, probes) {
    const journey = /** @type {any} */ (window).pwaOfflineJourneyCore;
    if (!journey || !record) return { verdict: 'unknown', reason: '' };
    const principal = currentPrincipal();
    const bridge = /** @type {any} */ (window).pwaBasemapDownloads;
    const stages = journey.stagesFromRecord(record, now || new Date(), {
      signedIn: !!principal,
      principal: principal,
      terrainExpected: !!(bridge && typeof bridge.terrainExpected === 'function' && bridge.terrainExpected(record)),
      swissMissing: !!(bridge && typeof bridge.swissMapMissing === 'function' && bridge.swissMapMissing(record)),
      // SNOW-1473: a Winter area past the border saved without the map
      // that draws there reads red until a Sync adds it.
      beyondMissing: !!(bridge && typeof bridge.beyondMapMissing === 'function' && bridge.beyondMapMissing(record)),
      depsMissing: !!(probes && probes.depsMissing),
      partsMissing: !!(probes && probes.partsMissing),
    });
    if (!stages.outcome && stages.map.status === 'unknown') return { verdict: 'unknown', reason: '' };
    return { verdict: journey.verdictFor(stages), reason: '' };
  }

  /**
   * The area a background sync is on, for the row painter: '' when none
   * is (SNOW-1416). Each row's own Sync now is the manager's to track.
   *
   * @returns {{current: string}}
   */
  function state() {
    const contentRun = /** @type {any} */ (window).pwaBasemapDownloads?.contentRun;
    const auto = contentRun && contentRun.current() === 'auto' ? contentRun.area() : '';
    return { current: auto || '' };
  }

  window.pwaDownloadsSyncAll = Object.freeze({
    records: records,
    verdict: verdict,
    state: state,
  });
})();
