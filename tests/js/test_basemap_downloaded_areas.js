/*
 * tests/js/test_basemap_downloaded_areas.js — Vitest unit tests for
 * static/js/basemap_downloaded_areas.js.
 *
 * SNOW-1417: the one reader of what the device downloaded carries each
 * area's saved SAC tours boxes, which the tours layer reads offline.
 */

import { beforeAll, describe, expect, it } from 'vitest';

import '../../static/js/basemap_download_core.js';

const BOX = '/api/ski-tours.geojson?bbox=7,46,7.2,46.2';

/** A `pwaDb` stub over `meta:app` rows. */
function installDb(rows) {
  window.pwaDb = {
    get: async (_store, key) => (key in rows ? { key, value: rows[key] } : undefined),
    put: async () => {},
  };
}

beforeAll(async () => {
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
  });
  await import('../../static/js/basemap_downloaded_areas.js');
});

describe('downloadedAreas (SNOW-1417)', () => {
  it("carries each area's saved tours boxes, region and custom alike", async () => {
    installDb({
      'basemap.regions': [{ region_id: 'CH-4115', name: 'Martigny', items: { tourBoxes: [BOX] } }],
      'basemap.customAreas': [{ id: 'custom-a1', name: 'Mine', bbox: [7, 46, 7.2, 46.2] }],
    });

    const areas = await window.pwaBasemapAreas.downloadedAreas();

    expect(areas.map((a) => [a.id, a.tourBoxes])).toEqual([
      [window.pwaBasemapDownloadCore.areaIdForRegion('CH-4115'), [BOX]],
      ['custom-a1', []],
    ]);
  });
});

describe('downloadedAreas (SNOW-1453)', () => {
  const DEM = 'https://tiles.example/dem/{z}/{x}/{y}.webp';

  beforeAll(async () => {
    await import('../../static/js/basemap_manage_core.js');
  });

  it("carries each area's elevation stamp through the reconciliation, '' for none", async () => {
    installDb({
      'basemap.regions': [{ region_id: 'CH-4115', name: 'Martigny', terrain: true, elevation: DEM }],
      'basemap.customAreas': [{ id: 'custom-a1', name: 'Mine', bbox: [7, 46, 7.2, 46.2] }],
    });
    window.pwaDownloadsSync = { accountAreas: async () => [] };

    const areas = await window.pwaBasemapAreas.downloadedAreas();

    expect(areas.map((a) => [a.id, a.elevation])).toEqual([
      [window.pwaBasemapDownloadCore.areaIdForRegion('CH-4115'), DEM],
      ['custom-a1', ''],
    ]);
  });

  it('asks the account for nothing with deviceOnly', async () => {
    installDb({ 'basemap.regions': [], 'basemap.customAreas': [] });
    let asked = 0;
    window.pwaDownloadsSync = {
      accountAreas: async () => {
        asked += 1;
        return [{ area_id: 'custom-elsewhere', name: 'Elsewhere' }];
      },
    };

    const held = await window.pwaBasemapAreas.downloadedAreas({ deviceOnly: true });
    expect(asked).toBe(0);
    expect(held.map((a) => a.id)).not.toContain('custom-elsewhere');

    await window.pwaBasemapAreas.downloadedAreas();
    expect(asked).toBe(1);
  });
});

describe('downloadedAreas (SNOW-1478)', () => {
  const MAPS = [
    { key: 'swisstopo_winter', template: [['s']], deps: ['https://s/style.json'] },
    { key: 'openfreemap_liberty', template: [['o']], deps: ['https://o/style.json'] },
  ];

  beforeAll(async () => {
    await import('../../static/js/basemap_manage_core.js');
  });

  it('carries every map an area holds, region and custom alike, and none for a record before it', async () => {
    installDb({
      'basemap.regions': [
        { region_id: 'CH-4115', name: 'Martigny', basemapKey: 'swisstopo_winter', basemaps: MAPS },
        { region_id: 'CH-1000', name: 'Valais', basemapKey: 'openfreemap_liberty' },
      ],
      'basemap.customAreas': [{ id: 'custom-a1', name: 'Mine', bbox: [7, 46, 7.2, 46.2], basemaps: MAPS }],
    });
    window.pwaDownloadsSync = { accountAreas: async () => [] };

    const areas = await window.pwaBasemapAreas.downloadedAreas();
    const byId = Object.fromEntries(areas.map((a) => [a.id, a]));
    const core = window.pwaBasemapDownloadCore;

    expect(byId[core.areaIdForRegion('CH-4115')].basemaps).toEqual(MAPS);
    expect(byId['custom-a1'].basemaps).toEqual(MAPS);
    expect(byId[core.areaIdForRegion('CH-1000')].basemaps).toBeFalsy();
    // The legacy record still reads as one map, through the core.
    expect(core.recordBasemaps(byId[core.areaIdForRegion('CH-1000')]).map((m) => m.key)).toEqual([
      'openfreemap_liberty',
    ]);
  });
});

/*
 * SNOW-1583: a record's outcome, parts and retry flag, written by a first
 * download however it ended, and a later run laid over it.
 */
describe('the record shape (SNOW-1583)', () => {
  const PLAN = { region_id: 'CH-4115', z: { 12: [[1, 2]] }, template: [['https://t/{z}/{x}/{y}']] };

  it('writes a failed first download as an unusable record, with retryable', () => {
    const run = { parts: { map: { ok: 300, failed: 40 }, bulletin: { ok: 9, failed: 0 } }, retryable: true };

    const record = window.pwaBasemapAreas.withRun(PLAN, run);

    expect(record).toMatchObject({ region_id: 'CH-4115', z: PLAN.z, outcome: 'unusable', retryable: true });
    expect(record.parts).toEqual(run.parts);
  });

  it('keeps what failed for good, absolute (SNOW-1583 review)', () => {
    const run = { parts: { map: { ok: 3, failed: 0 }, tours: { ok: 0, failed: 1 } }, gone: ['/tours/t1.json'] };

    const record = window.pwaBasemapAreas.withRun(PLAN, run);

    expect(record.gone).toEqual([new URL('/tours/t1.json', window.location.origin).href]);
    expect(window.pwaBasemapAreas.withRun(PLAN, { parts: {} }).gone).toBeUndefined();
  });

  it('keeps what failed for good through a sync that did not try it, and drops what one did', () => {
    const t1 = new URL('/tours/t1.json', window.location.origin).href;
    const t2 = new URL('/tours/t2.json', window.location.origin).href;
    const prior = { ...PLAN, outcome: 'usable', parts: { map: { ok: 3, failed: 0 } }, gone: [t1, t2] };

    // A background sync skipped both: they stay.
    expect(window.pwaBasemapAreas.mergeRun(prior, { parts: {}, tried: [] }).gone).toEqual([t1, t2]);
    // A Sync now tried t1, which landed, and t2, which is still gone.
    expect(window.pwaBasemapAreas.mergeRun(prior, { parts: {}, tried: [t1, '/tours/t2.json'], gone: [t2] }).gone).toEqual([
      t2,
    ]);
    // A download says it afresh.
    expect(window.pwaBasemapAreas.mergeRun(prior, { parts: {}, goneReplaces: true }).gone).toBeUndefined();
  });

  it('never marks a complete record retryable', () => {
    const record = window.pwaBasemapAreas.withRun(PLAN, { parts: { map: { ok: 3, failed: 0 } }, retryable: true });

    expect(record).toMatchObject({ outcome: 'complete', retryable: false });
  });

  it("keeps a usable record's geometry, basemap and other parts through a failed sync", () => {
    const prior = {
      ...PLAN,
      basemapKey: 'swisstopo_winter',
      outcome: 'usable',
      parts: { map: { ok: 400, failed: 0 }, tours: { ok: 2, failed: 1 }, weather: { ok: 4, failed: 0 } },
      retryable: true,
    };
    // The sync fetched the weather and fell short; the tours it never reached.
    const run = { parts: { weather: { ok: 1, failed: 3 } }, retryable: false };

    const merged = window.pwaBasemapAreas.mergeRun(prior, run);

    expect(merged).toMatchObject({ region_id: 'CH-4115', z: PLAN.z, template: PLAN.template });
    expect(merged.basemapKey).toBe('swisstopo_winter');
    expect(merged.parts.map).toEqual({ ok: 400, failed: 0 });
    expect(merged.parts.tours).toEqual({ ok: 2, failed: 1 });
    expect(merged.parts.weather).toEqual({ ok: 5, failed: 3 });
    expect(merged.outcome).toBe('usable');
    // The tours it did not reach are still worth a retry.
    expect(merged.retryable).toBe(true);
  });

  it('turns a record green once a sync fetches what was missing', () => {
    const prior = {
      ...PLAN,
      outcome: 'unusable',
      parts: { map: { ok: 390, failed: 10 } },
      retryable: true,
    };

    const merged = window.pwaBasemapAreas.mergeRun(prior, { parts: { map: { ok: 10, failed: 0 } }, retryable: false });

    expect(merged).toMatchObject({ outcome: 'complete', retryable: false });
  });

  it('keeps the old record whole through a failed replacement, and sets lastRun', () => {
    const prior = { ...PLAN, basemapKey: 'openfreemap_liberty', outcome: 'complete', parts: { map: { ok: 9, failed: 0 } } };
    const run = { parts: { map: { ok: 2, failed: 7 } }, retryable: true };

    const merged = window.pwaBasemapAreas.mergeRun(prior, run, { replaced: true, at: '2026-11-29T10:00:00Z' });

    expect(merged).toMatchObject({ basemapKey: 'openfreemap_liberty', outcome: 'complete' });
    expect(merged.parts).toEqual(prior.parts);
    expect(merged.lastRun).toEqual({ outcome: 'unusable', parts: run.parts, at: '2026-11-29T10:00:00Z' });
  });

  it('stands a legacy record on a whole map, so a content sync keeps it usable', () => {
    const legacy = { ...PLAN, verified: { map: 'yes' } };

    const merged = window.pwaBasemapAreas.mergeRun(legacy, { parts: { bulletin: { ok: 2, failed: 1 } }, retryable: true });

    expect(merged.outcome).toBe('usable');
  });
});
