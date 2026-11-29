/*
 * tests/js/test_map_downloads_sync_all.js — Vitest tests for
 * static/js/map_downloads_sync_all.js (SNOW-1420).
 *
 * The Downloads sheet's answer to "will this work offline?": one verdict
 * per stored area, read from the record alone. Its Sync all went on
 * 19 Nov 2026; each row's own Sync now is the manager's. The sheet's
 * painting is covered in
 * tests/js/test_map_downloads_manager.js; this file covers the module's
 * own contract with real cores (offline_journey_core.js,
 * offline_ready_core.js, basemap_download_core.js) and stubs only what
 * jsdom has no copy of: IndexedDB (`window.pwaDb`) and the map's sync
 * bridge (`window.pwaBasemapDownloads`).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const TODAY = new Date('2026-11-04T09:00:00.000Z');
const YESTERDAY = '2026-11-03T09:00:00.000Z';
const PRINCIPAL = 'user-7';

/**
 * Stand-in for `window.pwaDb`, holding the two stored area lists.
 *
 * @param {{regions?: Array<Object>, customAreas?: Array<Object>}} seed
 */
function installDb(seed) {
  const meta = new Map([
    ['basemap.regions', seed.regions || []],
    ['basemap.customAreas', seed.customAreas || []],
  ]);
  window.pwaDb = {
    get: vi.fn(async (_store, key) => (meta.has(key) ? { key, value: meta.get(key) } : undefined)),
  };
}

/** The page's account, as base.html renders it. */
function setPrincipal(value) {
  document.head.innerHTML = `<meta name="pwa-user-id" content="${value}">`;
}

async function loadModule() {
  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/offline_journey_core.js');
  await import('../../static/js/offline_ready_core.js');
  await import('../../static/js/map_downloads_sync_all.js');
  return window.pwaDownloadsSyncAll;
}

/** A record every stage of which says yes, for the signed-in principal. */
function readyRecord(extra) {
  return {
    contentAt: TODAY.toISOString(),
    verified: { map: 'yes', content: 'yes', principal: PRINCIPAL, at: TODAY.toISOString() },
    ...extra,
  };
}

beforeEach(() => {
  setPrincipal(PRINCIPAL);
});

afterEach(() => {
  delete window.pwaDb;
  delete window.pwaBasemapDownloads;
  delete window.pwaDownloadsSyncAll;
  document.head.innerHTML = '';
});

describe('records', () => {
  it('keys regions by their bucket id and custom areas by their own id', async () => {
    installDb({
      regions: [{ region_id: 'CH-2101', name: 'Aletsch' }],
      customAreas: [{ id: 'custom-a1', name: 'Home' }],
    });
    const syncAll = await loadModule();

    const byId = await syncAll.records();

    const regionId = self.pwaBasemapDownloadCore.areaIdForRegion('CH-2101');
    expect([...byId.keys()]).toEqual([regionId, 'custom-a1']);
    expect(byId.get(regionId).name).toBe('Aletsch');
  });

  it('answers an empty map when IndexedDB will not', async () => {
    window.pwaDb = { get: vi.fn(async () => Promise.reject(new Error('blocked'))) };
    const syncAll = await loadModule();

    expect((await syncAll.records()).size).toBe(0);
  });
});

describe('verdict', () => {
  it('says ready when every stage is yes for this account', async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord(), TODAY)).toEqual({ verdict: 'ready', reason: '' });
  });

  // SNOW-1583: the dot is what the area holds, not how old it is. The
  // date the bulletins were saved is on the row's meta line.
  it('stays green when the bulletins it holds are from another day', async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord({ contentAt: YESTERDAY }), TODAY)).toEqual({
      verdict: 'ready',
      reason: '',
    });
  });

  it.each([
    ['complete', 'ready'],
    ['usable', 'refresh'],
    ['unusable', 'open-map'],
  ])('reads a %s record as %s, with no reason', async (outcome, expected) => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord({ outcome: outcome }), TODAY)).toEqual({ verdict: expected, reason: '' });
  });

  it('reads a legacy area missing what it draws with as red', async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord(), TODAY, { depsMissing: true }).verdict).toBe('open-map');
  });

  it("reads a part's missing documents as amber, not red (SNOW-1583 review)", async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord({ outcome: 'complete' }), TODAY, { partsMissing: true }).verdict).toBe(
      'refresh',
    );
    expect(syncAll.verdict(readyRecord({ outcome: 'usable' }), TODAY, { partsMissing: true }).verdict).toBe(
      'refresh',
    );
  });

  it('reads a legacy shortfall as amber', async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(readyRecord({ contentIncomplete: true }), TODAY).verdict).toBe('refresh');
  });

  it('reads an area still to gain its Swiss map as amber', async () => {
    const syncAll = await loadModule();
    window.pwaBasemapDownloads = { swissMapMissing: vi.fn(() => true) };

    expect(syncAll.verdict(readyRecord(), TODAY).verdict).toBe('refresh');
  });

  it('says the map is missing when the last check found it short', async () => {
    const syncAll = await loadModule();
    const record = readyRecord();
    record.verified = { map: 'no', reason: 'tiles', at: TODAY.toISOString() };

    expect(syncAll.verdict(record, TODAY).verdict).toBe('open-map');
  });

  it('says "not checked" for an unchecked map, even with stale bulletins', async () => {
    // verdictFor alone would rank the stale bulletins first and say
    // "refresh", which claims the map is there when nothing has looked.
    const syncAll = await loadModule();

    expect(syncAll.verdict({ contentAt: YESTERDAY }, TODAY)).toEqual({
      verdict: 'unknown',
      reason: '',
    });
  });

  it('says "not checked" for an area with no record', async () => {
    const syncAll = await loadModule();

    expect(syncAll.verdict(undefined, TODAY).verdict).toBe('unknown');
  });

  // SNOW-1483: the dot reads terrain, as the inventory's Terrain row does.
  it('reads an area saved without the terrain it should hold as amber', async () => {
    const syncAll = await loadModule();
    window.pwaBasemapDownloads = { terrainExpected: vi.fn(() => true) };
    const record = readyRecord();

    expect(syncAll.verdict(record, TODAY)).toEqual({ verdict: 'refresh', reason: '' });
    expect(window.pwaBasemapDownloads.terrainExpected).toHaveBeenCalledWith(record);
    // The row's inventory says the same thing, from the same flag.
    const rows = window.pwaOfflineJourneyCore.inventoryFor(record, TODAY, {
      terrainAvailable: true,
      signedIn: true,
      principal: PRINCIPAL,
    });
    expect(rows.find((row) => row.key === 'terrain').status).toBe('missing');
    expect(rows.find((row) => row.key === 'map').status).toBe('yes');
  });

  it('says ready for an area with its terrain, or one that should hold none', async () => {
    const syncAll = await loadModule();
    window.pwaBasemapDownloads = { terrainExpected: () => true };
    expect(syncAll.verdict(readyRecord({ terrain: true }), TODAY).verdict).toBe('ready');

    window.pwaBasemapDownloads = { terrainExpected: () => false };
    expect(syncAll.verdict(readyRecord(), TODAY).verdict).toBe('ready');
  });

  it('keeps a missing map red whatever its terrain', async () => {
    const syncAll = await loadModule();
    window.pwaBasemapDownloads = { terrainExpected: () => true };
    const record = readyRecord();
    record.verified = { map: 'no', reason: 'tiles', at: TODAY.toISOString() };

    expect(syncAll.verdict(record, TODAY).verdict).toBe('open-map');
  });
});
