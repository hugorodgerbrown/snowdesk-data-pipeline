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
 * surfaces that still read the same core (/offline/'s own journey). One
 * rule is this surface's own: an area no tile-capable page has checked
 * (an unknown map) reads "Not checked yet" whatever its content age,
 * because `verdictFor` would let a stale bulletin outrank the unknown map
 * and say "Mostly", which claims the map is there when nothing has looked.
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
   * One area's answer, from its record alone.
   *
   * @param {Object|undefined} record
   * @param {Date} [now]
   * SNOW-1483: an area that should hold terrain data and was saved
   * without it (`pwaBasemapDownloads.terrainExpected`) reads "refresh"
   * with reason `terrain`, the same flag the inventory's Terrain row reads.
   *
   * @returns {{verdict: 'ready'|'refresh'|'open-map'|'unknown', reason: ''|'conditions'|'things'|'terrain'}}
   */
  function verdict(record, now) {
    const journey = /** @type {any} */ (window).pwaOfflineJourneyCore;
    if (!journey || !record) return { verdict: 'unknown', reason: '' };
    const principal = currentPrincipal();
    const bridge = /** @type {any} */ (window).pwaBasemapDownloads;
    const stages = journey.stagesFromRecord(record, now || new Date(), {
      signedIn: !!principal,
      principal: principal,
      terrainExpected: !!(bridge && typeof bridge.terrainExpected === 'function' && bridge.terrainExpected(record)),
    });
    if (stages.map.status === 'unknown') return { verdict: 'unknown', reason: '' };
    const answer = journey.verdictFor(stages);
    /** @type {''|'conditions'|'things'|'terrain'} */
    let reason = '';
    if (answer === 'refresh') {
      if (stages.map.status === 'no') reason = 'terrain';
      else reason = stages.conditions.status === 'no' ? 'conditions' : 'things';
    }
    return { verdict: answer, reason: reason };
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

  /**
   * SNOW-1487: one area's outcome, in the toast a row's Sync now ends on —
   * up to date, did not finish (a failed fetch or addition), stopped, or
   * no longer on this device.
   *
   * @param {any} answer `syncArea`'s answer, or undefined for none.
   * @returns {'ready'|'unfinished'|'stopped'|'absent'}
   */
  function outcomeOf(answer) {
    const core = /** @type {any} */ (window).pwaOfflineReadyCore;
    if (!answer) return 'stopped';
    if (answer.cancelled) return 'stopped';
    const outcome = core ? core.areaOutcome(answer) : 'partial';
    if (outcome === 'absent') return 'absent';
    const steps = Array.isArray(answer.steps) ? answer.steps : [];
    return outcome === 'ready' && steps.length === 0 ? 'ready' : 'unfinished';
  }

  window.pwaDownloadsSyncAll = Object.freeze({
    records: records,
    verdict: verdict,
    state: state,
    outcomeOf: outcomeOf,
  });
})();
