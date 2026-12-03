/*
 * tests/js/test_map_download_beyond.js — a region past the Swiss border
 * downloaded on the Winter map saves the map that draws there (SNOW-1473).
 *
 * Online, past the border the Winter style draws OpenStreetMap through
 * `osmclip://`, our relief through `alpinerelief://` and contours through
 * `dem-contours://`, each a worker fetching real URLs. Pinned here, through
 * the real region roundel, runner and record writer, with the Winter map
 * on screen (it draws past the border for every reader since SNOW-1615):
 *
 *   - a French region's download saves the Winter map alone and posts the
 *     OSM style, its TileJSON and tiles, our relief tiles (AWS's named as
 *     each one's second source, never fetched first) and the contour
 *     tiles;
 *   - the record's Winter entry stores that part, with the build id the
 *     OSM template had today;
 *   - the overview past the border is topped up into its own bucket;
 *   - the size the roundel shows includes the part;
 *   - with a map on screen that does not cover the region (basemap.at
 *     over France), the download falls back to the Winter map, part
 *     included (SNOW-1615; OpenFreeMap until then).
 *
 * Harness: test_map_download_basemap_choice.js's, with a French region.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const REGION_ID = 'FR-7401';
const TEMPLATE_A = 'https://tiles-a.example.invalid/{z}/{x}/{y}.pbf';
const TEMPLATE_B = 'https://tiles-b.example.invalid/{z}/{x}/{y}.pbf';
const PINNED_PREFIX = 'snowdesk-basemap-pinned-';
const TILE_BYTES = 4096;

// The Winter map, on screen: its live template is the stub map's.
const SWISS_STYLE_URL = 'https://swiss.example.invalid/styles/winter.json';
const SWISS_TILEJSON_URL = 'https://swiss.example.invalid/tiles/base/tiles.json';
const SWISS_TILES = ['https://vt.swiss.example.invalid/base/{z}/{x}/{y}.pbf'];
const SWISS_STYLE = {
  version: 8,
  sources: { base: { type: 'vector', url: SWISS_TILEJSON_URL } },
  layers: [],
};
const SWISS_TILEJSON = { tiles: SWISS_TILES };

// SNOW-1473: the OSM style the Winter map draws past the border from, and
// our elevation tiles and AWS's.
const OSM_STYLE = 'https://osm.example.invalid/styles/liberty';
const OSM_TILEJSON = 'https://osm.example.invalid/planet';
const OSM_TEMPLATE = 'https://osm.example.invalid/planet/build-a/{z}/{x}/{y}.pbf';
const DEM = 'https://dem.example.invalid/dem/{z}/{x}/{y}.png';
const AWS = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';
// One z14 tile over Chamonix.
const TILE = { z: 14, x: 8504, y: 5858 };

/** One region carrying a precomputed download summary, as /api/regions.geojson emits. */
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      properties: {
        id: REGION_ID,
        name: 'Chamonix',
        country: 'FR',
        // Priced on 400 cells, so the part past the border shows in the
        // figure; the tile spec below is still the one cell fetched.
        download: {
          count: 400,
          mb: 1,
          over_ceiling: false,
          centre_tile: TILE,
        },
      },
      geometry: {
        type: 'Polygon',
        coordinates: [[[6.86, 45.91], [6.87, 45.91], [6.87, 45.92], [6.86, 45.92], [6.86, 45.91]]],
      },
    },
  ],
};

/** The blob /api/region-basemap-tiles/ would answer with for REGION_ID — one tile. */
const REGION_BLOB = {
  band: [10, 14],
  count: 1,
  mb: 1,
  over_ceiling: false,
  centre_tile: TILE,
  z: { 14: [TILE.x, TILE.x, TILE.y, TILE.y] },
};

/**
 * Minimal MapLibre stub, as ``test_map_download_eviction.js``'s, but with a
 * MUTABLE vector source — ``setActiveTemplate`` lets a test switch which
 * template ``activeBasemapTileTemplate`` resolves, to exercise the
 * template-change eviction between two downloads of the same region.
 */
function stubMapLibre() {
  const handlers = {};
  let activeTemplate = SWISS_TILES[0];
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
    getSource: (id) => (id === 'basemap' ? { tiles: [activeTemplate] } : null),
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
    setActiveTemplate: (template) => {
      activeTemplate = template;
    },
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

/**
 * Cache Storage stub over ``name -> Map<url, byteSize|null>``. Unlike
 * ``test_map_download_eviction.js``'s (URLs only, no sizes), ``put``
 * records a real byte figure off the response's ``Content-Length`` header
 * and ``match`` hands it back the same way — so a test can inspect exactly
 * what a bucket holds after eviction, even though the fix under test no
 * longer reads these sizes itself.
 */
function installCachesStub() {
  const buckets = new Map();
  const openBucket = (name) => {
    if (!buckets.has(name)) buckets.set(name, new Map());
    return buckets.get(name);
  };
  const stub = {
    buckets,
    keys: vi.fn(async () => [...buckets.keys()]),
    open: vi.fn(async (name) => {
      const store = openBucket(name);
      return {
        keys: async () => [...store.keys()].map((url) => ({ url })),
        // SNOW-871: the per-entry delete the post-success prune uses. The
        // real Cache Storage API returns whether the entry was there.
        delete: vi.fn(async (url) => store.delete(url)),
        put: vi.fn(async (url, response) => {
          const raw = response && response.headers && response.headers.get('Content-Length');
          const length = Number(raw);
          store.set(url, Number.isFinite(length) ? length : null);
        }),
        match: async (request) => {
          const url = typeof request === 'string' ? request : request.url;
          if (!store.has(url)) return undefined;
          const size = store.get(url);
          return {
            headers: {
              get: (h) =>
                h.toLowerCase() === 'content-length' && size !== null ? String(size) : null,
            },
          };
        },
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

/** In-memory `meta:app`, seeded with the records the download controls write. */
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

/** The DOM map.js's boot and this control read: map, roundel, search pill. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-area-content-url="/api/area-content/"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-default-basemap-key="swisstopo_winter"
         data-osm-style-url="${OSM_STYLE}"
         data-dem-tile-url="${DEM}"
         data-contour-worker-url="/static/js/contour_worker.js"
         data-season-end="2026-05-31"></div>
    <button id="map-download-control" type="button"></button>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    <!-- SNOW-645: activeBasemapKey() reads the checked radio here. The
         boot IIFE (map.js:150-159) is what actually sets aria-checked on
         first paint, from data-default-basemap-key above matching this
         row's data-basemap-key — not this markup's own initial value. A
         second row lets the "other-basemap" tests below switch between
         two real keys via switchBasemap(). -->
    <ul id="basemap-menu">
      <li role="none">
        <button
          type="button"
          class="basemap-menu-item"
          data-basemap-key="basemap_at"
          data-basemap-url="https://tiles.example.invalid/basemap-at.json"
          data-basemap-countries="at"
          aria-checked="false"
        >basemap.at (AT)</button>
      </li>
      <li role="none">
        <button
          type="button"
          class="basemap-menu-item"
          data-basemap-key="swisstopo_winter"
          data-basemap-url="${SWISS_STYLE_URL}"
          data-basemap-countries="ch"
          aria-checked="false"
        >Swisstopo (CH)</button>
      </li>
    </ul>
    <div id="map-download-evict-confirm" class="hidden" data-overlay data-overlay-hide="class">
      <p id="map-download-evict-confirm-title">Free up space?</p>
      <p id="map-download-evict-confirm-body"></p>
      <button id="map-download-evict-confirm-cta" type="button">Delete and download</button>
      <button type="button" data-action="dismiss">&times;</button>
    </div>
    <!-- SNOW-871: the REPLACE confirm. A download of a region already held
         under another basemap now asks before replacing it, so every
         template-change run below has to answer this banner to get as far
         as a warm — see answerReplaceConfirm(). -->
    <div id="map-download-replace-confirm" class="hidden" data-overlay data-overlay-hide="class">
      <p id="map-download-replace-confirm-title">Replace your earlier download?</p>
      <p id="map-download-replace-confirm-body"></p>
      <button id="map-download-replace-confirm-cta" type="button">Replace and download</button>
      <button type="button" data-action="dismiss">&times;</button>
    </div>
    <!-- Hugo, 12 Nov 2026: the confirm a Swiss region held on another map
         raises instead of the replace one. -->
    <div id="map-download-sync-instead" class="hidden" data-overlay data-overlay-hide="class">
      <p id="map-download-sync-instead-title">You already have this area.</p>
      <p id="map-download-sync-instead-body"></p>
      <button id="map-download-sync-instead-cta" type="button">Sync</button>
      <button type="button" data-action="dismiss">&times;</button>
    </div>
    <template id="map-strings-template">
      <span data-string="download-idle">%(mb)s MB</span>
    </template>`;
}

/**
 * Answer SNOW-871's replace confirm with "yes", if it appears.
 *
 * Every run in this file that switches basemap is replacing a copy this
 * device already holds, which is exactly the case that now raises the
 * banner. The tests here are about what gets RECORDED and what is left in
 * the bucket, so they confirm and carry on; the confirm's own behaviour —
 * when it is raised, and what declining does — is
 * tests/js/test_map_download_replace.js.
 *
 * @returns {Promise<void>}
 */
async function answerReplaceConfirm() {
  const banner = document.getElementById('map-download-replace-confirm');
  await waitFor(() => !banner.classList.contains('hidden'), 500);
  if (!banner.classList.contains('hidden')) {
    document.getElementById('map-download-replace-confirm-cta').click();
  }
}

/** Poll `predicate` until it holds or the budget runs out. */
async function waitFor(predicate, timeoutMs = 2000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return predicate();
}

/**
 * Flip the picker's checked radio to `key` and switch the stub map's
 * active template, then dispatch the same event map.js's own `styledata`
 * handler fires once a real basemap switch has finished re-installing
 * everything (map.js:4012's `snowdesk:basemap-changed`) — the signal
 * map_region_download.js's `renderControl` listens for.
 *
 * @param {string} key
 * @param {string} template
 * @returns {void}
 */
function switchBasemap(key, template) {
  for (const btn of document.querySelectorAll('#basemap-menu [data-basemap-key]')) {
    btn.setAttribute('aria-checked', btn.dataset.basemapKey === key ? 'true' : 'false');
  }
  mapStub.setActiveTemplate(template);
  document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));
}

/** The recorded ``basemap.regions`` entry for REGION_ID, or undefined. */
async function recordedRegion() {
  const row = await window.pwaDb.get('meta:app', 'basemap.regions');
  const list = Array.isArray(row && row.value) ? row.value : [];
  return list.find((entry) => entry && entry.region_id === REGION_ID);
}

/** Every URL key currently held in the pinned bucket for `areaId`. */
function bucketKeys(cachesStub, areaId) {
  const store = cachesStub.buckets.get(PINNED_PREFIX + areaId) || new Map();
  return [...store.keys()];
}

let mapStub;
let cachesStub;
let core;
/** The `bytes` figure `pwaWarmCache`'s stub reports for the NEXT run. */
let nextReportedBytes;

beforeAll(async () => {
  buildFixture();
  mapStub = stubMapLibre();
  cachesStub = installCachesStub();
  installDbStub({});
  Object.defineProperty(navigator, 'storage', {
    value: { estimate: async () => ({ quota: 10 * 1024 * 1024 * 1024, usage: 0 }) },
    configurable: true,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const href = String(url);
      let body = {};
      if (href.includes('regions.geojson')) body = REGIONS_GEOJSON;
      // SNOW-953: a download asks the server what its boundary contains.
      // This fixture is about tiles and bytes, so the answer is empty —
      // but it has to BE an answer: an endpoint that cannot be read makes
      // the plan short, which is a failed run rather than a quiet one.
      if (href.includes('area-content')) body = { regions: [], weather: [], resorts: [] };
      if (href.includes('region-basemap-tiles')) body = REGION_BLOB;
      if (href === SWISS_STYLE_URL) body = SWISS_STYLE;
      if (href === SWISS_TILEJSON_URL) body = SWISS_TILEJSON;
      // SNOW-1473: the OSM documents the part past the border is read from.
      if (href === OSM_STYLE) body = { sources: { openmaptiles: { type: 'vector', url: OSM_TILEJSON } } };
      if (href === OSM_TILEJSON) body = { tiles: [OSM_TEMPLATE] };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );
  // The stub `_warmCache` a real page reaches via a postMessage round trip
  // to sw.js: writes every URL into the run's real pinned bucket (mirroring
  // what the SW's own warm-cache handler does) and reports whatever
  // `nextReportedBytes` currently holds, so each test controls exactly what
  // figure this run claims independently of what actually landed on disk.
  window.pwaWarmCache = vi.fn(async (urls, options) => {
    const cache = await window.caches.open(PINNED_PREFIX + options.areaId);
    for (const url of urls) {
      await cache.put(url, {
        headers: { get: (h) => (h.toLowerCase() === 'content-length' ? String(TILE_BYTES) : null) },
      });
    }
    return { ok: urls.length, failed: 0, bytes: nextReportedBytes, cancelled: false };
  });

  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/swisstopo_extent.js');
  await import('../../static/js/basemap_download_runner.js');
  // SNOW-618: map.js's search box delegates to this; map.html loads it
  // immediately before map.js, and map.js does not guard for its absence.
  await import('../../static/js/search_core.js');
  // SNOW-623: map.js's choropleth paint delegates to this.
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
  core = window.pwaBasemapDownloadCore;
  // MapLibre never fires 'load' in jsdom; the main IIFE's data load (and so
  // FEATURE_BY_REGION_ID) hangs off it.
  for (const handler of mapStub.handlers.load || []) await handler();
});

afterAll(() => {
  vi.unstubAllGlobals();
  delete window.pwaDb;
  delete window.pwaWarmCache;
  delete globalThis.maplibregl;
});

/** Select REGION_ID and click the download control through to a settled state. */
async function downloadRegion() {
  const btn = document.getElementById('map-download-control');
  document.dispatchEvent(
    new CustomEvent('snowdesk:region-selected', {
      detail: { region_id: REGION_ID, region_name: 'Chamonix' },
    }),
  );
  await waitFor(() => btn.dataset.downloadState === 'idle' || btn.dataset.downloadState === 'done');
  btn.click();
  await answerReplaceConfirm();
  await waitFor(() => btn.dataset.downloadState === 'done', 5000);
  expect(btn.dataset.downloadState).toBe('done');
}

/** The tile's url under a template. */
const at = (template, tile = TILE) =>
  template.replace('{z}', tile.z).replace('{x}', tile.x).replace('{y}', tile.y);

describe('a French region on the Winter map (SNOW-1473)', () => {
  it('prices the part past the border into the size the roundel shows', async () => {
    switchBasemap('swisstopo_winter', SWISS_TILES[0]);
    const btn = document.getElementById('map-download-control');
    document.dispatchEvent(
      new CustomEvent('snowdesk:region-selected', {
        detail: { region_id: REGION_ID, region_name: 'Chamonix' },
      }),
    );
    await waitFor(() => btn.dataset.downloadState === 'idle');
    // Per cell: two near-empty Swisstopo tiles, an OSM tile, a relief tile
    // and the contour ring; plus the documents allowance, and the overview
    // past the border this device does not hold yet.
    const perCell = core.beyondDownloadPerCell('outside', true);
    const expected =
      Math.ceil((400 * perCell) / (1024 * 1024)) + core.DOWNLOAD_DOCUMENTS_MB + core.BEYOND_OVERVIEW_MB;
    expect(btn.getAttribute('aria-label')).toBe(`${expected} MB`);
    expect(window.pwaBasemapDownloads.beyondOverviewMb()).toBe(19);
    // Not the Swiss tiles' price alone.
    const swissOnly = core.sourceScaledMb(1, [SWISS_TILES[0]], 400);
    expect(Number.isFinite(swissOnly)).toBe(true);
    expect(expected).toBeGreaterThan(swissOnly);
  });

  it('saves the Winter map alone, with the OSM, relief and contour tiles', async () => {
    nextReportedBytes = 2048;

    await downloadRegion();

    const [urls, opts] = window.pwaWarmCache.mock.calls.find(([, o]) => o.areaId === `region-${REGION_ID}`);
    expect(urls).toContain(at(SWISS_TILES[0]));
    expect(urls).toContain(OSM_STYLE);
    expect(urls).toContain(OSM_TILEJSON);
    expect(urls).toContain(at(OSM_TEMPLATE));
    expect(urls).toContain(at(DEM));
    expect(urls).toContain(at(DEM, { z: 14, x: TILE.x - 1, y: TILE.y - 1 }));
    expect(urls.some((url) => url.includes('amazonaws'))).toBe(false);
    expect(urls.some((url) => url.startsWith('https://tiles.example.invalid/'))).toBe(false);
    expect(new Set(urls).size).toBe(urls.length);
    expect(opts.fallbacks).toEqual({ [at(DEM)]: at(AWS) });
    expect(opts.storeEmpty).toHaveLength(9);
  });

  it("records the part on the Winter entry, with today's template", async () => {
    const record = await recordedRegion();
    expect(record.basemaps.map((entry) => entry.key)).toEqual(['swisstopo_winter']);
    expect(record.basemaps[0].beyondChecked).toEqual({ flag: true, active: 'swisstopo_winter' });
    expect(record.basemaps[0].beyond).toEqual({
      osm: { template: OSM_TEMPLATE, deps: [OSM_STYLE, OSM_TILEJSON] },
      relief: { primary: DEM, fallback: AWS, fallbackCells: [] },
      contours: true,
      overview: { osmBand: [0, 7], reliefBand: [6, 7] },
    });
    expect(window.pwaBasemapDownloads.beyondMapMissing(record)).toBe(false);
  });

  it('stores the documents the tiles were planned from, over the warm\'s copies', async () => {
    const opened = await Promise.all(cachesStub.open.mock.results.map((result) => result.value));
    const puts = cachesStub.open.mock.calls
      .map(([name], index) => [name, opened[index]])
      .filter(([name]) => name === `${PINNED_PREFIX}region-${REGION_ID}`)
      .flatMap(([, cache]) => cache.put.mock.calls)
      .filter(([url]) => url === OSM_TILEJSON);
    const [, response] = puts[puts.length - 1];
    expect(response).toBeInstanceOf(Response);
    expect(await response.json()).toEqual({ tiles: [OSM_TEMPLATE] });
  });

  it('tops up the overview past the border into its own bucket', async () => {
    const overview = window.pwaWarmCache.mock.calls.find(([, o]) => o.areaId === 'base-swisstopo_winter-beyond');
    expect(overview).toBeTruthy();
    expect(overview[0]).toContain(at(OSM_TEMPLATE, { z: 0, x: 0, y: 0 }));
    expect(overview[0].some((url) => url.startsWith('https://dem.example.invalid/dem/6/'))).toBe(true);
    const keys = bucketKeys(cachesStub, 'base-swisstopo_winter-beyond');
    expect(keys.length).toBe(overview[0].length);
  });

  it('prices the overview once: a device that holds it is not charged again', async () => {
    const layers = (await window.pwaDb.get('meta:app', 'basemap.baseLayers')).value;
    expect(layers.find((layer) => layer.basemapKey === 'swisstopo_winter-beyond').complete).toBe(true);
    await waitFor(() => window.pwaBasemapDownloads.beyondOverviewMb() === 0);
    // And its row is named as the Winter map's.
    expect(window.pwaBasemapDownloads.basemapLabel('swisstopo_winter-beyond')).toBe(
      window.pwaBasemapDownloads.basemapLabel('swisstopo_winter'),
    );
    expect(window.pwaBasemapDownloads.basemapLabel('swisstopo_winter')).not.toBe('');
    expect(window.pwaBasemapDownloads.beyondOverviewMb()).toBe(0);
  });

  it('reads incomplete with the part past the border short, and a tap mends it (the roundel)', async () => {
    const btn = document.getElementById('map-download-control');
    const reselect = async () => {
      document.dispatchEvent(new CustomEvent('snowdesk:region-selected', { detail: { region_id: null } }));
      document.dispatchEvent(
        new CustomEvent('snowdesk:region-selected', {
          detail: { region_id: REGION_ID, region_name: 'Chamonix' },
        }),
      );
      await waitFor(() => !!btn.dataset.downloadState && btn.dataset.downloadState !== 'checking', 2000);
      await new Promise((resolve) => setTimeout(resolve, 50));
    };
    await reselect();
    expect(btn.dataset.downloadState).toBe('done');

    // One OSM tile gone from the region's bucket: the map past the border
    // has a hole. Not a whole re-download: the SNOW-844 repair state.
    const bucket = cachesStub.buckets.get(PINNED_PREFIX + `region-${REGION_ID}`);
    const osm = at(OSM_TEMPLATE);
    expect(bucket.has(osm)).toBe(true);
    bucket.delete(osm);
    await reselect();
    expect(btn.dataset.downloadState).toBe('incomplete');

    // The tap fetches what the part lacks, Sync's delta, and nothing else.
    const before = window.pwaWarmCache.mock.calls.length;
    btn.click();
    await waitFor(() => btn.dataset.downloadState === 'done', 5000);
    expect(btn.dataset.downloadState).toBe('done');
    const repair = window.pwaWarmCache.mock.calls.slice(before);
    expect(repair).toHaveLength(1);
    expect(repair[0][0]).toEqual([osm]);
    expect(bucket.has(osm)).toBe(true);
  });

  it('falls back to the Winter map, part included, under a map that does not cover the region (SNOW-1615)', async () => {
    // A fresh copy of the region, downloaded with basemap.at on screen.
    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    await window.pwaDb.put('meta:app', {
      key: 'basemap.regions',
      value: row.value.filter((entry) => entry.region_id !== REGION_ID),
    });
    cachesStub.buckets.delete(PINNED_PREFIX + `region-${REGION_ID}`);
    document.dispatchEvent(new CustomEvent('snowdesk:region-selected', { detail: { region_id: null } }));
    switchBasemap('basemap_at', TEMPLATE_B);
    const before = window.pwaWarmCache.mock.calls.length;

    await downloadRegion();

    const [urls] = window.pwaWarmCache.mock.calls
      .slice(before)
      .find(([, o]) => o.areaId === `region-${REGION_ID}`);
    expect(urls).toContain(at(OSM_TEMPLATE));
    expect(urls).toContain(at(DEM));
    expect(urls.some((url) => url.startsWith('https://tiles-b.example.invalid/'))).toBe(false);
    expect(urls.some((url) => url.startsWith('https://tiles.example.invalid/'))).toBe(false);
    const record = await recordedRegion();
    expect(record.basemaps.map((entry) => entry.key)).toEqual(['swisstopo_winter']);
    expect(record.basemaps[0].beyondChecked).toEqual({ flag: true, active: 'basemap_at' });
    expect(record.basemaps[0].beyond.osm.template).toBe(OSM_TEMPLATE);
    switchBasemap('swisstopo_winter', SWISS_TILES[0]);
  });

  it('knows on its first price after a page load that the overview is held', async () => {
    // A fresh page over a device that holds the overview whole: the read
    // starts as the page does, so the first ask is already right.
    const layers = (await window.pwaDb.get('meta:app', 'basemap.baseLayers')).value;
    expect(layers.find((layer) => layer.basemapKey === 'swisstopo_winter-beyond').complete).toBe(true);
    mapStub = stubMapLibre();
    loadMapBundle();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(window.pwaBasemapDownloads.beyondOverviewMb()).toBe(0);
  });
});
