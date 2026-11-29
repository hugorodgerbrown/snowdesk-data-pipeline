/*
 * tests/js/test_basemap_custom_areas.js — Vitest DOM tests for SNOW-635's
 * storage layer in static/js/map.js: the lazy migration of the legacy
 * single-row `basemap.customArea` into the array-shaped
 * `basemap.customAreas`, the array's own read/evict/rename operations, and
 * (review fixes) batched multi-id eviction plus the default display name
 * an unrenamed custom area is given.
 *
 * Booting map.js in jsdom follows the same pattern as
 * test_map_download_eviction.js (see its header for why: one script of
 * top-level IIFEs, module-private top-level bindings reachable only
 * through the frozen globals map.js exposes). `window.pwaBasemapDownloads`
 * — the surface under test here — is assigned unconditionally at the top
 * level, so unlike FEATURE_BY_REGION_ID none of this needs the stubbed
 * `map.on('load')` handler to fire.
 *
 * The migration runs inside `basemapDownloadedAreas()`, which every reader
 * of the downloaded-area records goes through (the downloads sheet, the
 * eviction planner, the budget banner) — so it must be best-effort: a
 * failed write degrades to reading the legacy row, never throws. That is
 * asserted directly here by making `pwaDb.put` reject. It was on the BOOT
 * path too until SNOW-658 removed the roundel's own probe.
 *
 * Review fix (blocker): `evictBasemapAreas` used to run a per-id
 * read-filter-write inside `Promise.all`, a read-modify-write race the
 * moment two ids of the SAME record type were evicted in one call — only
 * reachable since this ticket let more than one custom area exist. The
 * "evicts TWO … in one call" tests below are the regression coverage; see
 * `evictBasemapAreas`'s own comment for the fix.
 *
 * Review fix (minor, user-facing): an unrenamed custom area used to reach
 * the whole-area-eviction confirm banner with no `name` at all, so a
 * destructive confirmation read a raw `custom-<uuid>` id.
 * `basemapDownloadedAreas()` now fills the numbered "Custom area N"
 * default into `name` itself (from `default-custom-name` in
 * `_map_embed.html`'s `map-strings-template`, in memory only, never
 * persisted), so every downstream reader — this banner included — can
 * read `area.name` uniformly. See the "default display name" describe
 * block below.
 *
 * SNOW-868 added the last describe block, which is about a different
 * thing but needs this suite's harness: the base-layer plan reads the
 * picker DOM and the rendered style separately, and those two disagree
 * for as long as a basemap switch is in flight. The fixture below already
 * carries both a two-row picker and a stubbed style, so the disagreement
 * can be staged directly.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadMapBundle } from './_load_map_bundle.js';

// SNOW-863: the active style's tile template, so the base-layer plan has
// urls to compare a bucket's contents against.
const BASE_TEMPLATE = 'https://tiles.example.invalid/{z}/{x}/{y}.pbf';

const MB = 1024 * 1024;

/** Minimal MapLibre stub — see test_map_download_eviction.js for the full rationale. */
function stubMapLibre() {
  const handlers = {};
  const map = {
    on: (ev, a, b) => {
      (handlers[ev] ||= []).push(typeof a === 'function' ? a : b);
    },
    once: () => {},
    off: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: () => null,
    getFilter: () => null,
    getLayoutProperty: () => null,
    getPaintProperty: () => null,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    // SNOW-863: a vector source and a camera box, so
    // `resolveBaseLayerPlan` can resolve at all — it needs the active
    // style's tile urls and MAX_BOUNDS to know what the band asks for.
    // Additive: nothing else in this suite reads either.
    getSource: (id) => (id === 'basemap' ? { tiles: [BASE_TEMPLATE], bounds: null } : null),
    getMaxBounds: () => ({ toArray: () => [[0.9482, 41.9952], [19.6674, 49.9983]] }),
    addSource: () => {},
    addLayer: () => {},
    removeLayer: () => {},
    removeSource: () => {},
    setLayoutProperty: () => {},
    setPaintProperty: () => {},
    setFilter: () => {},
    setFeatureState: () => {},
    removeFeatureState: () => {},
    setStyle: () => {},
    isStyleLoaded: () => true,
    getStyle: () => ({ layers: [], sources: { basemap: { type: 'vector' } } }),
    getCanvas: () => ({ style: {} }),
    getContainer: () => document.getElementById('map'),
    loaded: () => true,
    areTilesLoaded: () => true,
    listImages: () => [],
    hasImage: () => true,
    addImage: () => {},
    triggerRepaint: () => {},
    fitBounds: () => {},
    easeTo: () => {},
    flyTo: () => {},
    getZoom: () => 8,
    getCenter: () => ({ lng: 8, lat: 46.5 }),
    getBounds: () => ({
      getWest: () => 5,
      getSouth: () => 45,
      getEast: () => 10,
      getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 8, lat: 46.5 }),
    queryRenderedFeatures: () => [],
    resize: () => {},
    handlers,
  };
  globalThis.maplibregl = {
    Map: function () {
      return map;
    },
    Popup: function () {
      return {
        setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }),
        remove: () => {},
      };
    },
    GeolocateControl: function () {
      return { on: () => {} };
    },
    AttributionControl: function () {
      return {};
    },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

/** Minimal Cache Storage stub — only what evictBasemapAreas touches. */
function installCachesStub() {
  const buckets = new Map();
  const stub = {
    buckets,
    keys: vi.fn(async () => [...buckets.keys()]),
    open: vi.fn(async (name) => {
      if (!buckets.has(name)) buckets.set(name, new Set());
      return {
        keys: async () => [...buckets.get(name)].map((url) => ({ url })),
        put: async () => {},
        match: async () => undefined,
      };
    }),
    delete: vi.fn(async (name) => buckets.delete(name)),
  };
  Object.defineProperty(window, 'caches', {
    value: stub,
    configurable: true,
    writable: true,
  });
  return stub;
}

/** In-memory `meta:app`, seeded with whatever a test wants already on disk. */
function installDbStub(initial) {
  const rows = new Map(Object.entries(initial || {}));
  window.pwaDb = {
    rows,
    get: vi.fn(async (_store, key) =>
      rows.has(key) ? { key, value: rows.get(key) } : undefined,
    ),
    put: vi.fn(async (_store, row) => {
      rows.set(row.key, row.value);
      return row.key;
    }),
    delete: vi.fn(async (_store, key) => {
      rows.delete(key);
    }),
  };
  return rows;
}

/** The DOM map.js's boot reads: just the map div, nothing this suite exercises. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-default-basemap-key="openfreemap_liberty"
         data-season-end="2026-05-31"></div>
    <!-- SNOW-645: mapCustomDownloadControlInit's own guard clause requires
         every one of these to bind at all (map_custom_download.js:150) —
         without them the roundel below (the "the custom roundel stays
         monochrome" describe block) has nothing to render onto. -->
    <button id="map-custom-download-control" data-saved-choice="downloads" type="button"></button>
    <div id="map-frame-overlay" hidden>
      <div id="map-frame-instruction"></div>
      <div id="map-frame-area">
        <div id="map-frame-rect"></div>
      </div>
      <span id="map-frame-readout"></span>
      <button id="map-frame-cancel" type="button">Cancel</button>
      <button id="map-frame-confirm" type="button">Download</button>
    </div>
    <!-- The basemap picker markup switchBasemap() (below) flips. -->
    <ul id="basemap-menu">
      <li role="none">
        <button
          type="button"
          class="basemap-menu-item"
          data-basemap-key="openfreemap_liberty"
          data-basemap-url="https://tiles.example.invalid/liberty.json"
          aria-checked="false"
        >OpenFreeMap</button>
      </li>
      <li role="none">
        <button
          type="button"
          class="basemap-menu-item"
          data-basemap-key="swisstopo_winter"
          data-basemap-url="https://tiles.example.invalid/swisstopo.json"
          aria-checked="false"
        >Swisstopo (CH)</button>
      </li>
    </ul>`;
}

/**
 * Flip the picker's checked radio to `key` and dispatch the same event a
 * real basemap switch fires once it has settled (map.js:4012's
 * `snowdesk:basemap-changed`) — the signal map_custom_download.js's own
 * listener re-renders the roundel on.
 *
 * @param {string} key
 * @returns {void}
 */
function switchBasemap(key) {
  for (const btn of document.querySelectorAll('#basemap-menu [data-basemap-key]')) {
    btn.setAttribute('aria-checked', btn.dataset.basemapKey === key ? 'true' : 'false');
  }
  document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));
}

let cachesStub;
let mapStub;

beforeEach(async () => {
  buildFixture();
  mapStub = stubMapLibre();
  cachesStub = installCachesStub();
  Object.defineProperty(navigator, 'storage', {
    value: { estimate: async () => ({ quota: 10 * 1024 * MB, usage: 0 }) },
    configurable: true,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) })),
  );

  vi.resetModules();
  await import('../../static/js/i18n_strings.js');
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.pwaDb;
  delete globalThis.maplibregl;
  Reflect.deleteProperty(window, 'caches');
});

const LEGACY_AREA = {
  bbox: [7.9, 46.4, 8.1, 46.6],
  band: [10, 14],
  centre_tile: { z: 14, x: 8580, y: 5810 },
  template: 'https://tiles.example.invalid/{z}/{x}/{y}.pbf',
  bytes: 62 * MB,
  savedAt: '2026-08-01T10:00:00.000Z',
};

describe('lazy migration of basemap.customArea -> basemap.customAreas', () => {
  it('wraps a legacy row into a one-entry array on first read', async () => {
    const rows = installDbStub({ 'basemap.customArea': LEGACY_AREA });

    const areas = await window.pwaBasemapDownloads.areas();

    const custom = areas.find((a) => a.id === 'custom');
    expect(custom).toBeTruthy();
    expect(custom.bytes).toBe(62 * MB);
    expect(rows.get('basemap.customAreas')).toEqual([{ ...LEGACY_AREA, id: 'custom', ordinal: 1 }]);
  });

  it('keeps the legacy id so the existing pinned bucket still resolves', async () => {
    installDbStub({ 'basemap.customArea': LEGACY_AREA });

    const areas = await window.pwaBasemapDownloads.areas();

    // The bucket 'snowdesk-basemap-pinned-custom' has no rename — the id
    // has to survive unchanged for it to keep resolving.
    expect(areas.find((a) => a.id === 'custom')).toBeTruthy();
  });

  it('deletes the old key once migrated', async () => {
    const rows = installDbStub({ 'basemap.customArea': LEGACY_AREA });

    await window.pwaBasemapDownloads.areas();

    expect(rows.has('basemap.customArea')).toBe(false);
    expect(rows.has('basemap.customAreas')).toBe(true);
  });

  it('does not re-migrate (or duplicate) on a second read', async () => {
    const rows = installDbStub({ 'basemap.customArea': LEGACY_AREA });

    await window.pwaBasemapDownloads.areas();
    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas.filter((a) => a.id === 'custom')).toHaveLength(1);
    expect(rows.get('basemap.customAreas')).toHaveLength(1);
  });

  it('degrades to reading the legacy row when the migration write fails', async () => {
    // SNOW-635: this runs inside basemapDownloadedAreas(), the boot-path
    // probe the roundel calls on every load — a device that cannot write
    // must still see its own area, not have the roundel/sheet break.
    installDbStub({ 'basemap.customArea': LEGACY_AREA });
    window.pwaDb.put = vi.fn(async () => {
      throw new Error('write failed');
    });

    const areas = await window.pwaBasemapDownloads.areas();

    const custom = areas.find((a) => a.id === 'custom');
    expect(custom).toBeTruthy();
    expect(custom.bytes).toBe(62 * MB);
  });

  it('never throws when the legacy read itself fails', async () => {
    installDbStub({});
    window.pwaDb.get = vi.fn(async () => {
      throw new Error('read failed');
    });

    await expect(window.pwaBasemapDownloads.areas()).resolves.toEqual([]);
  });

  it('has nothing to migrate on a fresh device', async () => {
    installDbStub({});

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas).toEqual([]);
  });

  it('leaves an already-array-shaped record untouched', async () => {
    const existing = [
      { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
    ];
    const rows = installDbStub({ 'basemap.customAreas': existing });

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas.map((a) => a.id)).toEqual(['custom-a1']);
    expect(rows.get('basemap.customAreas')).toBe(existing);
  });
});

describe('deleting a custom area', () => {
  it('leaves basemap.customAreas as an empty array, not a deleted key', async () => {
    // SNOW-635: an empty ARRAY reads as "already migrated, nothing left" —
    // a deleted KEY would instead make the next read try to re-migrate
    // from a legacy row that, by then, no longer exists.
    const rows = installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });
    await cachesStub.open('snowdesk-basemap-pinned-custom-a1');

    await window.pwaBasemapDownloads.evict(['custom-a1']);

    expect(rows.has('basemap.customAreas')).toBe(true);
    expect(rows.get('basemap.customAreas')).toEqual([]);
    expect(await window.pwaBasemapDownloads.areas()).toEqual([]);
  });

  it('removes only the targeted area, leaving the others untouched', async () => {
    const rows = installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
        { id: 'custom-b2', ordinal: 2, bbox: [1, 2, 3, 4], bytes: 9 * MB, savedAt: '2026-08-02T00:00:00.000Z' },
      ],
    });

    await window.pwaBasemapDownloads.evict(['custom-a1']);

    expect(rows.get('basemap.customAreas').map((a) => a.id)).toEqual(['custom-b2']);
  });

  it("deletes the area's own pinned bucket, not the whole prefix", async () => {
    installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });
    await cachesStub.open('snowdesk-basemap-pinned-custom-a1');
    await cachesStub.open('snowdesk-basemap-pinned-region-CH-9999');

    await window.pwaBasemapDownloads.evict(['custom-a1']);

    expect(cachesStub.delete).toHaveBeenCalledWith('snowdesk-basemap-pinned-custom-a1');
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-region-CH-9999')).toBe(true);
  });

  it('evicts TWO custom areas in one call without a read-modify-write race', async () => {
    // SNOW-635 review (blocker): a per-id read-filter-write inside
    // Promise.all is a race the moment two ids of the SAME record type
    // are evicted together — both read the identical snapshot, each
    // writes back a record missing only its own id, and the last write
    // wins, leaving the OTHER "evicted" id's entry alive with no bucket
    // behind it. Reachable only since this ticket: before SNOW-635 there
    // was never more than one custom area, so planEviction could never
    // return two custom ids in one plan.
    const rows = installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
        { id: 'custom-b2', ordinal: 2, bbox: [1, 2, 3, 4], bytes: 9 * MB, savedAt: '2026-08-02T00:00:00.000Z' },
        { id: 'custom-c3', ordinal: 3, bbox: [1, 2, 3, 4], bytes: 3 * MB, savedAt: '2026-08-03T00:00:00.000Z' },
      ],
    });
    await cachesStub.open('snowdesk-basemap-pinned-custom-a1');
    await cachesStub.open('snowdesk-basemap-pinned-custom-b2');
    await cachesStub.open('snowdesk-basemap-pinned-custom-c3');

    await window.pwaBasemapDownloads.evict(['custom-a1', 'custom-b2']);

    // Both targeted ids gone; the third, untouched one survives.
    expect(rows.get('basemap.customAreas').map((a) => a.id)).toEqual(['custom-c3']);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-custom-a1')).toBe(false);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-custom-b2')).toBe(false);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-custom-c3')).toBe(true);
  });

  it('evicts TWO regions in one call without the same race', async () => {
    // The region branch has the identical read-filter-write shape, so it
    // carries the same latent race — fixed the same way.
    const rows = installDbStub({
      'basemap.regions': [
        { region_id: 'CH-1000', bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
        { region_id: 'CH-2000', bytes: 9 * MB, savedAt: '2026-08-02T00:00:00.000Z' },
        { region_id: 'CH-3000', bytes: 3 * MB, savedAt: '2026-08-03T00:00:00.000Z' },
      ],
    });
    await cachesStub.open('snowdesk-basemap-pinned-region-CH-1000');
    await cachesStub.open('snowdesk-basemap-pinned-region-CH-2000');
    await cachesStub.open('snowdesk-basemap-pinned-region-CH-3000');

    await window.pwaBasemapDownloads.evict(['region-CH-1000', 'region-CH-2000']);

    expect(rows.get('basemap.regions').map((r) => r.region_id)).toEqual(['CH-3000']);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-region-CH-1000')).toBe(false);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-region-CH-2000')).toBe(false);
    expect(cachesStub.buckets.has('snowdesk-basemap-pinned-region-CH-3000')).toBe(true);
  });

  it('evicts a mix of region and custom ids in one call, each from its own record', async () => {
    const rows = installDbStub({
      'basemap.regions': [
        { region_id: 'CH-1000', bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });
    await cachesStub.open('snowdesk-basemap-pinned-region-CH-1000');
    await cachesStub.open('snowdesk-basemap-pinned-custom-a1');

    await window.pwaBasemapDownloads.evict(['region-CH-1000', 'custom-a1']);

    expect(rows.get('basemap.regions')).toEqual([]);
    expect(rows.get('basemap.customAreas')).toEqual([]);
  });
});

describe("an unrenamed custom area's default display name (SNOW-635 review)", () => {
  it('fills "Custom area N" from ordinal, in the returned area — never persisted', async () => {
    const rows = installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
        { id: 'custom-b2', ordinal: 2, bbox: [1, 2, 3, 4], bytes: 9 * MB, savedAt: '2026-08-02T00:00:00.000Z' },
      ],
    });

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas.find((a) => a.id === 'custom-a1').name).toBe('Custom area 1');
    expect(areas.find((a) => a.id === 'custom-b2').name).toBe('Custom area 2');
    // Never written back — the stored record itself carries no `name`.
    expect(rows.get('basemap.customAreas').every((a) => !('name' in a))).toBe(true);
  });

  it("does not override a real rename with the numbered default", async () => {
    installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, name: 'Home run', bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas[0].name).toBe('Home run');
  });

  it('is what the eviction confirm banner would read, never a raw id', async () => {
    // SNOW-635 review (minor, user-facing): confirmBasemapEviction labels
    // areas `a.name || a.id` — this is the regression test for the report
    // that an unnamed custom area used to have no `name` at all, so a
    // destructive confirmation read "delete custom-<uuid>…". `.areas()`
    // is exactly what feeds that banner (via basemapDownloadedAreas), so
    // asserting `.name` is a legible string here is the load-bearing check.
    installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas[0].name).not.toContain('custom-');
    expect(areas[0].name).toBe('Custom area 1');
  });
});

describe('the reader carries each area\'s principal (SNOW-1142)', () => {
  it('passes the stamp through, null for a legacy record', async () => {
    installDbStub({
      'basemap.regions': [
        { region_id: 'CH-4115', name: 'Aletsch', bytes: MB, principal: 'u-2' },
        { region_id: 'CH-2101', name: 'Verbier', bytes: MB },
      ],
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: MB, principal: '' },
      ],
    });

    const areas = await window.pwaBasemapDownloads.areas();
    const byId = Object.fromEntries(areas.map((area) => [area.id, area.principal]));

    expect(byId['region-CH-4115']).toBe('u-2');
    expect(byId['region-CH-2101']).toBeNull();
    expect(byId['custom-a1']).toBe('');
  });
});

describe('renaming a custom area', () => {
  it('writes the name back onto the matching entry', async () => {
    const rows = installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });

    const ok = await window.pwaBasemapDownloads.rename('custom-a1', 'Home run');

    expect(ok).toBe(true);
    expect(rows.get('basemap.customAreas')[0].name).toBe('Home run');
  });

  it('survives being read back through basemapDownloadedAreas', async () => {
    installDbStub({
      'basemap.customAreas': [
        { id: 'custom-a1', ordinal: 1, bbox: [1, 2, 3, 4], bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });

    await window.pwaBasemapDownloads.rename('custom-a1', 'Home run');
    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas.find((a) => a.id === 'custom-a1').name).toBe('Home run');
  });

  it('is a no-op for a region id — regions are never renameable', async () => {
    const rows = installDbStub({
      'basemap.regions': [
        { region_id: 'CH-4115', name: 'Aletsch', bytes: 5 * MB, savedAt: '2026-08-01T00:00:00.000Z' },
      ],
    });

    const ok = await window.pwaBasemapDownloads.rename('region-CH-4115', 'Nope');

    expect(ok).toBe(false);
    expect(rows.get('basemap.regions')[0].name).toBe('Aletsch');
  });

  it('is a no-op for an id with no matching record', async () => {
    installDbStub({ 'basemap.customAreas': [] });

    const ok = await window.pwaBasemapDownloads.rename('custom-ghost', 'Nope');

    expect(ok).toBe(false);
  });

  describe('on a shared browser (SNOW-1142)', () => {
    // A rename lands on this device whoever owns the area; it reaches the
    // ACCOUNT only for the signed-in account's own.
    const box = [1, 2, 3, 4];

    beforeEach(() => {
      window.pwaDownloadsSync = {
        ownership: (recordPrincipal, signedIn) =>
          recordPrincipal === signedIn ? 'own' : recordPrincipal ? 'foreign' : 'claim',
        principal: () => 'u-1',
        rename: vi.fn(async () => true),
      };
    });

    afterEach(() => {
      delete window.pwaDownloadsSync;
    });

    it('renames the account row of this account\'s own area', async () => {
      installDbStub({
        'basemap.customAreas': [{ id: 'custom-a1', ordinal: 1, bbox: box, principal: 'u-1' }],
      });

      await window.pwaBasemapDownloads.rename('custom-a1', 'Home run');

      expect(window.pwaDownloadsSync.rename).toHaveBeenCalledWith('custom-a1', 'Home run');
    });

    it('renames another account\'s area here only', async () => {
      const rows = installDbStub({
        'basemap.customAreas': [{ id: 'custom-a1', ordinal: 1, bbox: box, principal: 'u-2' }],
      });

      await expect(window.pwaBasemapDownloads.rename('custom-a1', 'Mine now')).resolves.toBe(true);

      expect(rows.get('basemap.customAreas')[0].name).toBe('Mine now');
      expect(window.pwaDownloadsSync.rename).not.toHaveBeenCalled();
    });
  });
});

describe('the custom roundel describes nothing about what is downloaded', () => {
  // This roundel has twice been given a state derived from storage, and
  // both are gone. SNOW-645 removed the PAINT: three attempts at a fill (an
  // active-basemap colour, a flat neutral, a theme-inverting neutral) each
  // fixed the previous complaint and re-created it in a new shape, because
  // a panel opener describing its own contents was the problem, not which
  // colour it used. SNOW-658 removed the remaining ATTRIBUTE,
  // `data-download-state="idle|done"` ("this device holds at least one
  // downloaded area") — the roundel now carries `data-overlay-shown`, which
  // means what it means on the other two overlay roundels, and one roundel
  // cannot carry two states and still be readable.
  //
  // So this block asserts the ABSENCE, in the presence of real records and
  // across a basemap switch: no probe, no key, no download state.

  function customControl() {
    return document.getElementById('map-custom-download-control');
  }

  it('carries no download state and no basemap key, with an area on disk', async () => {
    installDbStub({
      'basemap.customAreas': [
        {
          id: 'custom-a1',
          ordinal: 1,
          bbox: [1, 2, 3, 4],
          bytes: 5 * MB,
          basemapKey: 'swisstopo_winter',
          savedAt: '2026-08-01T00:00:00.000Z',
        },
      ],
    });
    // Whatever a boot probe would have settled by now, it has had the time.
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(customControl().dataset.basemapKey).toBeUndefined();
    expect(customControl().dataset.downloadState).toBeUndefined();
  });

  it('does not react to a basemap switch — the regression test for the reported bug', async () => {
    // SNOW-634 dropped this control's snowdesk:basemap-changed listener; a
    // later SNOW-645 pass reinstated it to track the colour; it is gone for
    // good, and so is everything it kept in sync. A switch fires the same
    // event; the roundel's dataset must simply not react to it.
    installDbStub({});
    switchBasemap('swisstopo_winter');
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(customControl().dataset.basemapKey).toBeUndefined();
    expect(customControl().dataset.downloadState).toBeUndefined();
  });

  it('exposes framing only — no refresh for a state it no longer has', () => {
    // SNOW-658 removed `refresh`, which existed to settle a roundel state
    // this control no longer carries. SNOW-749 added `openFramingAt`, the
    // Manage downloads sheet's "Download here" entry point for an area on
    // the account that this device does not hold; SNOW-1136 replaced it
    // with `restoreArea`, which restores the stored area instead of
    // framing a new one. `refresh` staying absent is the assertion.
    expect(Object.keys(window.pwaCustomAreaDownload)).toEqual([
      'openFraming',
      'restoreArea',
    ]);
  });
});

describe('a base-layer bucket with no record (SNOW-863)', () => {
  // The bug this suite exists for, reported from staging as a row reading
  // "base-swisstopo_winter" under "Unknown basemap", carrying a delete
  // button for the shared overview map.
  //
  // How it happens: a base layer's `meta:app` record is written by the
  // PAGE once the service worker's warm resolves, and that warm is the
  // tail of a download the roundel has already reported as finished. Close
  // the tab in between and the bucket is complete with no record. Before
  // this fix, `basemapDownloadedAreas()` built base-layer rows from the
  // records alone, so the bucket fell through to the orphan reconciliation
  // with nothing able to name it.
  const BASE_BUCKET = 'snowdesk-basemap-pinned-base-swisstopo_winter';

  it('still names it, under the right basemap, with no record at all', async () => {
    installDbStub({});
    cachesStub.buckets.set(BASE_BUCKET, new Set(['https://tiles.example.invalid/9/266/181.pbf']));

    const areas = await window.pwaBasemapDownloads.areas();
    const base = areas.find((a) => a.id === 'base-swisstopo_winter');

    expect(base).toBeTruthy();
    // Not the raw bucket id, and not "unknown basemap".
    expect(base.name).not.toBe('base-swisstopo_winter');
    expect(base.basemapKey).toBe('swisstopo_winter');
    // The record is what carries the size, so an unsized row is the
    // honest cost of it being missing — and it is a small lie beside an
    // unnamed, deletable one.
    expect(base.bytes).toBe(0);
  });

  it('is not reported as an orphan', async () => {
    // The orphan path is what put the raw id on screen. A base layer named
    // by its own bucket is in `areas` before reconciliation runs, so it
    // can never be picked up as one.
    installDbStub({});
    cachesStub.buckets.set(BASE_BUCKET, new Set(['https://tiles.example.invalid/9/266/181.pbf']));

    const areas = await window.pwaBasemapDownloads.areas();
    const base = areas.find((a) => a.id === 'base-swisstopo_winter');

    expect(base.orphaned).toBeFalsy();
  });

  it('takes the size from the record when there is one', async () => {
    installDbStub({
      'basemap.baseLayers': [{
        basemapKey: 'swisstopo_winter',
        band: [0, 9],
        bbox: [3.57, 44.18, 13.66, 48.88],
        bytes: 15 * MB,
        savedAt: '2026-09-07T10:00:00.000Z',
      }],
    });
    cachesStub.buckets.set(BASE_BUCKET, new Set(['https://tiles.example.invalid/9/266/181.pbf']));

    const areas = await window.pwaBasemapDownloads.areas();
    const base = areas.find((a) => a.id === 'base-swisstopo_winter');

    expect(base.bytes).toBe(15 * MB);
    expect(base.savedAt).toBe('2026-09-07T10:00:00.000Z');
  });

  it('lists nothing for a record whose bucket is gone', async () => {
    // The other direction: the BUCKET is the evidence now, so a stale
    // record with nothing behind it must not put a row on the budget.
    installDbStub({
      'basemap.baseLayers': [{ basemapKey: 'swisstopo_winter', bytes: 15 * MB }],
    });

    const areas = await window.pwaBasemapDownloads.areas();

    expect(areas.find((a) => a.id === 'base-swisstopo_winter')).toBeUndefined();
  });
});

describe('re-banding an old base-layer bucket (SNOW-863)', () => {
  // SNOW-856 shipped the base layer as z0-9; SNOW-863 trimmed it to z0-7
  // after measuring the cost (144.4 MB on the default basemap). The old
  // set is a SUPERSET of the new one, so the ordinary "fetch what is
  // missing" plan finds nothing to do and the extra z8/z9 tiles — 123 MB
  // of them — would sit there for the life of the install with no path out
  // short of a full reset. The bucket is dropped whole instead.
  const BASE_BUCKET = 'snowdesk-basemap-pinned-base-openfreemap_liberty';

  /** Drive the plan the way `topUpBaseLayer` does, via the deps bundle. */
  async function plan() {
    return window.pwaBasemapDownloads.baseLayerPlan();
  }

  it('drops a bucket holding tiles the current band does not want', async () => {
    installDbStub({
      'basemap.baseLayers': [{ basemapKey: 'openfreemap_liberty', bytes: 144 * MB }],
    });
    cachesStub.buckets.set(BASE_BUCKET, new Set([
      // A z9 url from the old band — not in any z0-7 set, whatever the
      // style, which is what marks the bucket as another band's.
      'https://tiles.example.invalid/9/266/181.pbf',
    ]));

    const result = await plan();

    expect(cachesStub.buckets.has(BASE_BUCKET)).toBe(false);
    // And it re-plans the whole band rather than the difference.
    expect(result.urls.length).toBeGreaterThan(0);
  });

  it('drops the stale record with it, so its bytes leave the budget', async () => {
    const rows = installDbStub({
      'basemap.baseLayers': [{ basemapKey: 'openfreemap_liberty', bytes: 144 * MB }],
    });
    cachesStub.buckets.set(BASE_BUCKET, new Set([
      'https://tiles.example.invalid/9/266/181.pbf',
    ]));

    await plan();

    expect(rows.get('basemap.baseLayers')).toEqual([]);
  });

  it('leaves an empty bucket alone — there is nothing to throw away', async () => {
    installDbStub({});
    cachesStub.buckets.set(BASE_BUCKET, new Set());

    await plan();

    expect(cachesStub.buckets.has(BASE_BUCKET)).toBe(true);
  });
});

describe('which key picks the base layer band (SNOW-868)', () => {
  // The race this exists for: `map_basemap_picker.js` flips the checked
  // radio row SYNCHRONOUSLY on click, so `activeBasemapKey()` reports the
  // INCOMING basemap while MapLibre's asynchronous `setStyle()` is still
  // in flight and `activeBasemapTileSources()` still returns the OUTGOING
  // style's templates. Tiles fetched in that window come from the
  // outgoing style, so the BAND has to be the outgoing style's too:
  // picking it off the picker asks an OpenFreeMap style for the national
  // z0-9 band — the 121 MB SNOW-868 exists to avoid — or asks a national
  // style for z0-7 and leaves the seam it was meant to close.
  //
  // Bucket IDENTITY is the other half and goes the other way: it stays on
  // the picker's key, because `basemapKeyForTileSources` matches on the
  // template's HOST and `swisstopo_winter` and `swisstopo_light` share
  // hosts — deriving identity from the template would collapse two
  // buckets into one. Both halves are asserted in the same test on
  // purpose, so the two keys cannot be tidied into one without a red one.

  /**
   * The zoom range a plan's TILE urls cover, read off the url paths.
   *
   * SNOW-929 put the documents that draw the band into the plan beside
   * the band itself, so the tiles have to be selected out before a zoom
   * can be read from a path — a style url's first path segment is not a
   * number, and `Number()` of it made every band `[NaN, NaN]`. The
   * selection goes through the same predicate the re-banding check uses,
   * so this helper cannot disagree with production about what a tile is.
   */
  function bandOf(urls) {
    const tiles = urls.filter((url) => self.pwaBasemapDownloadCore.isTileEntryURL(url));
    const zooms = tiles.map((url) => Number(new URL(url).pathname.split('/')[1]));
    return [Math.min(...zooms), Math.max(...zooms)];
  }

  /** Point the RENDERED style at `template`, leaving the picker alone. */
  function renderStyleWith(template) {
    mapStub.getSource = (id) => (id === 'basemap' ? { tiles: [template], bounds: null } : null);
  }

  // A swisstopo host, which is what `BASEMAP_HOST_KEYS` matches on — the
  // band that follows is z0-9.
  const SWISSTOPO_TEMPLATE = 'https://vectortiles0.geo.admin.ch/{z}/{x}/{y}.pbf';

  it('takes the default band mid-switch TO a national basemap', async () => {
    installDbStub({});
    // Picker already says swisstopo (z0-9); the style still renders the
    // default basemap's template, whose band is z0-7.
    switchBasemap('swisstopo_winter');
    renderStyleWith(BASE_TEMPLATE);

    const plan = await window.pwaBasemapDownloads.baseLayerPlan();

    expect(bandOf(plan.urls)).toEqual([0, 7]);
    // …and the bucket is still filed under the picker's key.
    expect(plan.basemapKey).toBe('swisstopo_winter');
    expect(plan.areaId).toBe('base-swisstopo_winter');
  });

  it('takes the national band mid-switch AWAY from one', async () => {
    installDbStub({});
    // The mirror image: picker says the default basemap (z0-7), the style
    // still renders swisstopo's hosts, whose band is z0-9.
    switchBasemap('openfreemap_liberty');
    renderStyleWith(SWISSTOPO_TEMPLATE);

    const plan = await window.pwaBasemapDownloads.baseLayerPlan();

    expect(bandOf(plan.urls)).toEqual([0, 9]);
    expect(plan.basemapKey).toBe('openfreemap_liberty');
    expect(plan.areaId).toBe('base-openfreemap_liberty');
  });

  it('hands back the band key the record is written from', async () => {
    // `recordBaseLayer` stores `baseLayerBand(plan.bandKey)`, so this is
    // the number that lands in `basemap.baseLayers` — and a record has to
    // state the band that was FETCHED, not the one the picker implies.
    installDbStub({});
    switchBasemap('openfreemap_liberty');
    renderStyleWith(SWISSTOPO_TEMPLATE);

    const plan = await window.pwaBasemapDownloads.baseLayerPlan();

    expect(plan.bandKey).toBe('swisstopo_winter');
    expect(self.pwaBasemapDownloadCore.baseLayerBand(plan.bandKey)).toEqual(bandOf(plan.urls));
  });

  it('agrees with the picker when the style has settled', async () => {
    // The ordinary case, so the two tests above read as the race they are
    // and not as a rule that the picker is always wrong.
    installDbStub({});
    switchBasemap('swisstopo_winter');
    renderStyleWith(SWISSTOPO_TEMPLATE);

    const plan = await window.pwaBasemapDownloads.baseLayerPlan();

    expect(plan.bandKey).toBe('swisstopo_winter');
    expect(bandOf(plan.urls)).toEqual([0, 9]);
  });
});

describe('confirming a framed area in a phone browser (SNOW-1589)', () => {
  // In a phone browser a new area download needs the installed app
  // (docs/decisions/downloads-live-in-the-app-on-phones.md): Download on
  // the framing overlay opens the install card and starts nothing. The
  // frame needs a measurable gutter and a camera that maps pixels to
  // ground, so the selection exists and the click reaches the gate.

  /**
   * Give the frame a 100px gutter and the map a linear camera, open
   * framing, and wait for the readout to settle.
   *
   * @returns {Promise<void>}
   */
  async function openFramedArea() {
    installDbStub({});
    const zero = { left: 0, top: 0, right: 400, bottom: 400, width: 400, height: 400 };
    document.getElementById('map').getBoundingClientRect = () => zero;
    document.getElementById('map-frame-area').getBoundingClientRect = () => ({
      left: 150, top: 150, right: 250, bottom: 250, width: 100, height: 100,
    });
    mapStub.unproject = ([x, y]) => ({ lng: 7.9 + x * 0.0002, lat: 46.5 - y * 0.0002 });
    mapStub.project = ([lng, lat]) => ({ x: (lng - 7.9) / 0.0002, y: (46.5 - lat) / 0.0002 });
    mapStub.setPadding = () => {};
    mapStub.getPadding = () => ({ top: 0, right: 0, bottom: 0, left: 0 });
    const handler = () => ({ enable: () => {}, disable: () => {}, isEnabled: () => true });
    for (const name of ['scrollZoom', 'doubleClickZoom', 'dragPan', 'touchZoomRotate', 'keyboard', 'boxZoom', 'dragRotate', 'touchPitch']) {
      mapStub[name] = handler();
    }
    window.pwaCustomAreaDownload.openFraming();
    await new Promise((resolve) => setTimeout(resolve, 0));
  }

  /**
   * Stub the install module's download gate.
   *
   * @param {boolean} needsApp
   * @returns {{offer: Function, downloadsNeedApp: Function}}
   */
  function stubInstall(needsApp) {
    window.pwaInstall = { offer: vi.fn(() => true), downloadsNeedApp: vi.fn(() => needsApp) };
    return window.pwaInstall;
  }

  afterEach(() => {
    delete window.pwaInstall;
  });

  it('opens the install card and starts no download', async () => {
    await openFramedArea();
    const install = stubInstall(true);
    const opened = cachesStub.open.mock.calls.length;

    document.getElementById('map-frame-confirm').click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(install.offer).toHaveBeenCalledWith('download');
    expect(cachesStub.open.mock.calls.length).toBe(opened);
  });

  it('downloads as before on a desktop or in the installed app', async () => {
    await openFramedArea();
    const install = stubInstall(false);

    document.getElementById('map-frame-confirm').click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(install.downloadsNeedApp).toHaveBeenCalled();
    expect(install.offer).not.toHaveBeenCalled();
  });
});
