/*
 * tests/js/test_map_area_sync.js — one press makes one downloaded area
 * wholly current (SNOW-951).
 *
 * `window.pwaBasemapDownloads.syncArea` is the entry point every "sync
 * now" control reaches — the Manage downloads sheet's menu item and the
 * network menu's per-area button — and it owns a SEQUENCE rather than a
 * fetch of its own: mend the tiles if any are missing, then fetch the
 * content whatever happened to the tiles. SNOW-1416: only the content that
 * changed — what the bucket lacks, plus its held bulletins once the area
 * is more than an hour stale.
 *
 * That sequence is invisible to every unit test underneath it. `repair`
 * and `refreshAreaContent` both end in a warm-cache call, so only the
 * posted URL LISTS tell the two halves apart — which is why this suite
 * boots the real bundle over a stubbed Cache Storage and reads
 * `pwaWarmCache.mock.calls` rather than stubbing either half away. The
 * three things it exists to catch are all orderings: a sync that repairs
 * tiles that are already on disk (megabytes, over the connection the whole
 * feature exists for), a sync that skips the content half because the
 * record says it is fresh (the guarantee is the point — see `syncArea`'s
 * own docstring), and a tile failure taking the bulletins down with it.
 *
 * SNOW-1072 adds the terrain-class tiles to the tile half: an area whose
 * record carries `terrain` is judged on them, a sync refetches the missing
 * ones into its own bucket, and an area without the flag is never judged
 * on them at all. The fixture's `#map` carries a class-tile template on
 * its own host for that reason — every area here without the flag must
 * fetch nothing from it.
 *
 * Harness follows tests/js/test_map_download_content.js — see its header
 * for the jsdom-boot rationale, and for why the fixture's blob and
 * geometry have to describe the same ground.
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const REGION_ID = 'CH-4115';
const REGION_SLUG = 'martigny-verbier';
const TEMPLATE = 'https://tiles.example.invalid/{z}/{x}/{y}.pbf';
const PINNED_PREFIX = 'snowdesk-basemap-pinned-';
// The worker's shell cache, where a warm puts same-origin content.
const SHELL_CACHE = 'snowdesk-shell-test';

/** A url made absolute against the page, as the cache keys compare. */
function absolute(url) {
  return new URL(url, window.location.origin).href;
}
const TODAY = '2026-01-06';
const AREA_ID = 'custom-a1';

// The three render dependencies a record names. Whether each is on disk is
// what decides the tile half, so they are moved in and out of the stubbed
// bucket per test rather than being fixed here.
const STYLE_URL = 'https://tiles.example.invalid/liberty.json';
const TILEJSON_URL = 'https://tiles.example.invalid/base/tiles.json';
const SPRITE_URL = 'https://tiles.example.invalid/sprites/liberty.json';
const DEPS = [STYLE_URL, TILEJSON_URL, SPRITE_URL];

// SNOW-1072: the terrain-class tileset, on its own host so the assertions
// below can tell its tiles apart from everything else a run posts.
const TERRAIN_TEMPLATE = 'https://terrain.example.invalid/terrain-class/v2/{z}/{x}/{y}.png';
const isClassTile = (url) => url.startsWith('https://terrain.example.invalid/');

/**
 * What `/api/area-content/` answers for the seeded area.
 *
 * SNOW-953 moved the SELECTION of what a boundary contains to the server,
 * so this — not the client's own region features — is what decides the
 * content plan. A function so a test can make the endpoint fail, which is
 * the one state that separates an empty plan from a short one.
 */
let areaContentAnswer = () => ({
  regions: [{ id: REGION_ID, slug: REGION_SLUG }],
  weather: [],
  resorts: [],
});

/** One region, whose polygon is the ground the seeded area covers. */
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      properties: {
        id: REGION_ID,
        name: 'Martigny — Verbier',
        slug: REGION_SLUG,
        download: {
          count: 205,
          mb: 13,
          over_ceiling: false,
          centre_tile: { z: 14, x: 8515, y: 5822 },
        },
      },
      geometry: {
        type: 'Polygon',
        coordinates: [[[7.0, 46.0], [7.2, 46.0], [7.2, 46.2], [7.0, 46.2], [7.0, 46.0]]],
      },
    },
  ],
};

/** One weather location inside that ground, so the content plan is not empty. */
const WEATHER_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      properties: { short_id: 'INSIDEaaaaa', name: 'Mont Fort' },
      geometry: { type: 'Point', coordinates: [7.1, 46.1] },
    },
  ],
};

const EMPTY_GEOJSON = { type: 'FeatureCollection', features: [] };

// SNOW-1478: the Swisstopo map, as documents, for a sync that adds it to an
// area in Switzerland downloaded on basemap.at (AT). No sprite and no glyphs, so
// its render dependencies are the style and its one TileJSON.
const SWISS_STYLE_URL = 'https://swiss.example.invalid/styles/winter.json';
const SWISS_TILEJSON_URL = 'https://swiss.example.invalid/tiles/base/tiles.json';
const SWISS_TILES = ['https://vt.swiss.example.invalid/base/{z}/{x}/{y}.pbf'];
const SWISS_STYLE = {
  version: 8,
  sources: { base: { type: 'vector', url: SWISS_TILEJSON_URL } },
  layers: [],
};
const SWISS_TILEJSON = { tiles: SWISS_TILES };

/** Minimal MapLibre stub — as test_map_download_content.js's. */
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
    getSource: (id) => (id === 'basemap' ? { tiles: [TEMPLATE] } : null),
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

/** Cache Storage stub over `name -> Set<url>`. */
function installCachesStub() {
  const buckets = new Map();
  const openBucket = (name) => {
    if (!buckets.has(name)) buckets.set(name, new Set());
    return buckets.get(name);
  };
  const stub = {
    buckets,
    openBucket,
    keys: vi.fn(async () => [...buckets.keys()]),
    open: vi.fn(async (name) => {
      const store = openBucket(name);
      return {
        keys: async () => [...store].map((url) => ({ url })),
        put: vi.fn(async (url) => {
          store.add(url);
        }),
        match: async (request) => {
          const url = typeof request === 'string' ? request : request.url;
          return store.has(url) ? { headers: { get: () => null } } : undefined;
        },
        delete: async (request) => store.delete(typeof request === 'string' ? request : request.url),
      };
    }),
    delete: vi.fn(async (name) => buckets.delete(name)),
  };
  Object.defineProperty(window, 'caches', { value: stub, configurable: true, writable: true });
  return stub;
}

/**
 * The worker in control, answering the page's `held-content` question as
 * `sw.js`'s `_heldForOffline` does for public content: held means in the
 * live shell cache, and no other. `silent` makes it never answer.
 */
function installWorkerStub(cachesStub) {
  const worker = {
    silent: false,
    asked: [],
    postMessage: vi.fn((data, ports) => {
      if (!data || data.type !== 'held-content') return;
      worker.asked.push(data.urls);
      if (worker.silent) return;
      const live = cachesStub.openBucket(SHELL_CACHE);
      const hrefs = new Set([...live].map(absolute));
      const held = data.urls.filter((url) => hrefs.has(absolute(url)));
      queueMicrotask(() => ports[0].onmessage({ data: { type: 'held-content', held } }));
    }),
  };
  Object.defineProperty(navigator, 'serviceWorker', {
    value: {
      controller: worker,
      // Never settles: the boot's own worker waits are not this suite's.
      ready: new Promise(() => {}),
      addEventListener: () => {},
      removeEventListener: () => {},
    },
    configurable: true,
  });
  // jsdom has no MessageChannel the stub can answer through synchronously.
  vi.stubGlobal(
    'MessageChannel',
    class {
      constructor() {
        this.port1 = { onmessage: null, close: () => {} };
        this.port2 = this.port1;
      }
    },
  );
  return worker;
}

/** In-memory `meta:app`. */
function installDbStub() {
  const rows = new Map();
  window.pwaDb = {
    rows,
    get: vi.fn(async (_store, key) => (rows.has(key) ? { key, value: rows.get(key) } : undefined)),
    put: vi.fn(async (_store, row) => {
      rows.set(row.key, row.value);
      return row.key;
    }),
    // SNOW-959: the content stamp rides ONE IndexedDB transaction rather
    // than a `get` and a later `put` — three functions across two
    // simultaneously-open pages rewrite these whole-array rows, and the
    // gap between the pair was a lost update. Stubbed to the CONTRACT its
    // callers depend on: the mutator is handed the current row, and an
    // `undefined` return writes nothing. That it actually serialises is
    // proved against fake-indexeddb in tests/js/test_db.js.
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

/** The overlay cache the content half writes its feeds through. */
function installOverlayCacheStub() {
  const stored = new Map();
  Object.defineProperty(window, 'pwaMapOverlayCache', {
    value: {
      stored,
      putOverlay: vi.fn(async (resource, geojson) => {
        stored.set(resource, geojson);
      }),
      getOverlay: vi.fn(async (resource) => stored.get(resource) || null),
    },
    configurable: true,
    writable: true,
  });
  return stored;
}

/**
 * The DOM the boot needs.
 *
 * `#season-scrubber`'s `data-today` is load-bearing rather than
 * decoration: without it there is no day to take a bulletin for and the
 * content plan comes back empty, which `syncArea` would then report as a
 * complete answer rather than a refetch.
 */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-area-content-url="/api/area-content/"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-weather-url="/api/weather.geojson"
         data-weather-detail-url="/api/weather/__SHORTID__/detail/"
         data-community-reports-url="/api/community-reports.geojson"
         data-community-reports-eligible="true"
         data-favourites-url="/api/favourites.geojson"
         data-favourites-eligible="true"
         data-routes-url="/api/routes.geojson"
         data-routes-eligible="true"
         data-default-basemap-key="basemap_at"
         data-terrain-class-tile-url="${TERRAIN_TEMPLATE}"
         data-season-end="2026-05-31"></div>
    <div id="season-scrubber" data-today="${TODAY}" data-today-pct="50"
         data-season-start="2025-11-01" data-season-end="2026-05-31" data-state="ready">
      <div class="season-scrubber-track"><div class="season-scrubber-thumb"></div></div>
      <div class="season-scrubber-loading"></div>
    </div>
    <button id="map-download-control" type="button"></button>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    <ul id="basemap-menu">
      <li role="none">
        <button
          type="button"
          class="basemap-menu-item"
          data-basemap-key="basemap_at"
          data-basemap-url="${STYLE_URL}"
          aria-checked="true"
        >basemap.at (AT)</button>
      </li>
    </ul>
    <div id="map-download-failed-toast" class="hidden"></div>`;
}

let cachesStub;
let workerStub;

/**
 * Seed one custom area over the fixture's ground.
 *
 * A CUSTOM area rather than a region for one reason: it is the kind with
 * no roundel of its own, so `syncArea` is the only way it has of becoming
 * current, and a bug here costs that kind everything. `contentAt` is
 * TODAY'S stamp by default — the fresh case — because the unconditional
 * refetch is the decision this ticket took and the one most likely to be
 * optimised back out by a later reader.
 */
async function seedArea(extra) {
  await window.pwaDb.put('meta:app', {
    key: 'basemap.customAreas',
    value: [
      Object.assign(
        {
          id: AREA_ID,
          ordinal: 1,
          bbox: [7.0, 46.0, 7.2, 46.2],
          band: [10, 14],
          template: TEMPLATE,
          basemapKey: 'basemap_at',
          deps: DEPS,
          bytes: 4096,
          savedAt: '2026-01-05T10:00:00.000Z',
          contentAt: `${TODAY}T06:00:00.000Z`,
        },
        extra || {},
      ),
    ],
  });
}

/**
 * Poll `predicate` until it holds or the budget runs out.
 *
 * Mirrors `tests/js/test_map_download_content.js`'s helper of the same
 * name — this suite follows that file's harness, and this is the part of
 * it that was missed.
 *
 * @param {() => boolean} predicate
 * @param {number} [timeoutMs]
 * @returns {Promise<boolean>}
 */
async function waitFor(predicate, timeoutMs = 5000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return predicate();
}

/** Put `urls` in the area's own pinned bucket, and nothing else. */
function holdDependencies(urls) {
  cachesStub.buckets.clear();
  const bucket = cachesStub.openBucket(PINNED_PREFIX + AREA_ID);
  for (const url of urls) bucket.add(url);
}

/** Every url posted to the warm-cache on the Nth run. */
function warmedUrls(callIndex) {
  return window.pwaWarmCache.mock.calls[callIndex][0];
}

/** The stored custom-area record, or undefined. */
async function storedArea() {
  const row = await window.pwaDb.get('meta:app', 'basemap.customAreas');
  const list = Array.isArray(row && row.value) ? row.value : [];
  return list.find((entry) => entry && entry.id === AREA_ID);
}

/** The bulletin URL for the one region inside the seeded area. */
const BULLETIN_URL = `/${REGION_ID.toLowerCase()}/${REGION_SLUG}/${TODAY}/`;

beforeAll(async () => {
  buildFixture();
  const mapStub = stubMapLibre();
  cachesStub = installCachesStub();
  workerStub = installWorkerStub(cachesStub);
  installDbStub();
  installOverlayCacheStub();
  window.pwaConnectivity = { isOnline: () => true };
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
      if (href.includes('area-content')) {
        const answer = areaContentAnswer();
        if (!answer) return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
        body = answer;
      }
      if (href.includes('weather.geojson')) body = WEATHER_GEOJSON;
      if (href.includes('favourites.geojson')) body = EMPTY_GEOJSON;
      if (href.includes('routes.geojson')) body = EMPTY_GEOJSON;
      if (href.includes('community-reports.geojson')) body = EMPTY_GEOJSON;
      // SNOW-1478: the Swisstopo map's documents, read when a sync adds it.
      if (href === SWISS_STYLE_URL) body = SWISS_STYLE;
      if (href === SWISS_TILEJSON_URL) body = SWISS_TILEJSON;
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );
  // As the worker does: same-origin content into the shell cache, and
  // only the cross-origin tiles into the area's pinned bucket.
  window.pwaWarmCache = vi.fn(async (urls, options) => {
    const pinned = await window.caches.open(PINNED_PREFIX + options.areaId);
    const shell = await window.caches.open(SHELL_CACHE);
    for (const url of urls) {
      const sameOrigin = new URL(url, window.location.origin).origin === window.location.origin;
      await (sameOrigin ? shell : pinned).put(url, {});
    }
    if (options.onProgress) {
      options.onProgress(urls.length, urls.length, urls.map((_u, i) => i), 4096);
    }
    return { ok: urls.length, failed: 0, bytes: 4096, cancelled: false };
  });

  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  // SNOW-1478: Switzerland's outline, which a sync places the area against.
  await import('../../static/js/swisstopo_extent.js');
  await import('../../static/js/basemap_download_runner.js');
  // SNOW-1072: the class tileset's coverage and band come from here.
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/terrain_coverage.js');
  await import('../../static/js/terrain_filter_core.js');
  await import('../../static/js/terrain_msa_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/calendar_core.js');
  // SNOW-1415: the `verified` stamp's shape, loaded globally by base.html.
  await import('../../static/js/offline_journey_core.js');
  // SNOW-1416: what a sync fetches — only what changed.
  await import('../../static/js/offline_autosync_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  // The load handler starts the country load and does not await it, so the
  // regions this area's boundary contains arrive on a floating promise.
  // Every content assertion below depends on them: an empty
  // `featureByRegionId` yields an empty content plan, which warms nothing
  // and stamps nothing — so without this the whole suite is a race the
  // machine wins on a fast box and loses on a two-core runner, which is
  // exactly how it went red on CI while passing locally.
  await waitFor(() => !!window.snowdeskMapState?.featureByRegionId?.[REGION_ID]);
});

afterAll(() => {
  vi.unstubAllGlobals();
  delete window.pwaDb;
  delete window.pwaWarmCache;
  delete window.pwaConnectivity;
  delete window.pwaMapOverlayCache;
  delete globalThis.maplibregl;
});

// SNOW-1415 review: the tile-grid reading `syncArea` takes before it may
// stamp a map Yes. The reading itself is `offline_journey_core.js`'s
// `tileReading`, tested there; here it is a seam, so each test says what
// the bucket's grid holds. A full grid unless a test says otherwise.
let realJourneyCore;
let tilesHeld;

/**
 * SNOW-1483: whether the page fetches terrain data. Off by default, so a
 * suite about another half of Sync is not also a terrain sync: with it on,
 * the seeded area (saved without terrain, on ground the tiles cover) gains
 * its terrain on every press. The terrain suites turn it on.
 *
 * @param {boolean} on
 */
function terrainData(on) {
  const mapEl = document.getElementById('map');
  if (on) mapEl.dataset.terrainClassTileUrl = TERRAIN_TEMPLATE;
  else delete mapEl.dataset.terrainClassTileUrl;
}

beforeEach(async () => {
  window.pwaWarmCache.mockClear();
  terrainData(false);
  await seedArea();
  holdDependencies(DEPS);
  realJourneyCore = realJourneyCore || window.pwaOfflineJourneyCore;
  tilesHeld = vi.fn(() => true);
  window.pwaOfflineJourneyCore = Object.assign({}, realJourneyCore, { tileReading: tilesHeld });
});

describe('the tile half', () => {
  it('fetches nothing when every dependency is already on disk', async () => {
    // The healthy case, and it is the common one: tiles are permanent, so
    // an area that drew yesterday draws today. Re-fetching them would cost
    // megabytes over the connection this feature exists for.
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
    expect(warmedUrls(0)).not.toContain(TILEJSON_URL);
  });

  it('fetches only what is missing, before the content', async () => {
    // Not the whole dependency list, and not a re-download: the same short
    // path Repair takes, whose eviction confirm could otherwise destroy
    // another area to make room for a sprite.
    holdDependencies([STYLE_URL, SPRITE_URL]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(2);
    expect(warmedUrls(0)).toEqual([TILEJSON_URL]);
    expect(warmedUrls(1)).toContain(BULLETIN_URL);
  });

  it('claims nothing for an area whose basemap is not the one on screen', async () => {
    // The third row of the resolution rule (`areaRenderDependencyURLs`): a
    // record naming no dependencies, on a style that is not loaded, cannot
    // be judged — so the tile half declines rather than accusing it, and
    // the content half still runs, which is everything this can honestly
    // do for such an area.
    //
    // It reports `'unknown'`, NOT `'none'`. The two used to be the same
    // answer, and that let a press report "Synced" for an area whose
    // drawing dependencies had never been looked at — the false all-clear
    // this control exists to rule out.
    holdDependencies([]);
    await seedArea({ deps: [], basemapKey: 'swisstopo_winter' });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('unknown');
    expect(result.content).toBe(true);
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
  });
});

describe('a record whose bucket this device no longer holds', () => {
  it('refuses both halves rather than half-mending it', async () => {
    // A record outliving its pinned bucket is a supported state — the
    // account keeps what you chose, the device keeps what it can. The
    // network menu's list is built from records alone (pwa_offline.js
    // does not load the download core), so such a row reaches here.
    //
    // Neither half of a sync fetches a tile grid, so running it would
    // write a handful of documents into a fresh bucket, satisfy a render
    // check that never inspected the tiles, and report an area as current
    // that cannot draw one. The remedy is a re-download.
    cachesStub.buckets.clear();

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result).toEqual({ tiles: 'absent', content: false });
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });

  it('leaves the content stamp exactly as it found it', async () => {
    // The stamp is what every other surface reads for the area's age. A
    // refusal must not move it, or the report would say the area was
    // brought up to date by the press that declined to touch it.
    await seedArea({ contentAt: '2026-01-02T10:00:00.000Z' });
    cachesStub.buckets.clear();

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.contentAt).toBe('2026-01-02T10:00:00.000Z');
  });
});

describe('the content half', () => {
  it('fetches what the bucket lacks, however fresh the record says it is', async () => {
    // SNOW-1416: freshness spares only what is HELD. A bulletin the
    // bucket does not have is fetched whatever the stamp says.
    const record = await storedArea();
    expect(record.contentAt.startsWith(TODAY)).toBe(true);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.content).toBe(true);
    expect(warmedUrls(0)).toContain(BULLETIN_URL);
  });

  it('runs even when the tile half failed', async () => {
    // They are independent remedies. A repair that fails leaves an area
    // whose map will not draw; refusing its bulletins on that account
    // would cost the user both halves for the sake of a tidy report.
    holdDependencies([STYLE_URL, SPRITE_URL]);
    window.pwaWarmCache.mockImplementationOnce(async () => ({
      ok: 0,
      failed: 1,
      bytes: 0,
      cancelled: false,
    }));

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('failed');
    expect(result.content).toBe(true);
    expect(warmedUrls(1)).toContain(BULLETIN_URL);
  });

  it('takes no tiles with it', async () => {
    // The promise the whole content path is built on — kilobytes of HTML,
    // never megabytes of tiles.
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.content).toBe(true);
    expect(warmedUrls(0).some((url) => url.includes('tiles.example.invalid'))).toBe(false);
  });

  it('stamps the record, so every other surface reads the new age', async () => {
    await seedArea({ contentAt: '2026-01-02T10:00:00.000Z', contentIncomplete: true });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.contentAt.startsWith(TODAY)).toBe(false);
    // The write rule is `refreshAreaContent`'s, unchanged: DELETE on
    // success, never set false.
    expect('contentIncomplete' in record).toBe(false);
    expect(typeof record.contentAt).toBe('string');
  });
});

describe('a sync is not a change of owner (SNOW-1142)', () => {
  // The record carries the principal it was downloaded under. A sync
  // rewrites the record to move its content stamp, and must carry that
  // principal through untouched — it never re-stamps another account's
  // area, and never adds a stamp to a legacy record, whose owner the
  // claim rule in downloads_sync.js decides.
  it('keeps another account\'s stamp', async () => {
    await seedArea({ principal: 'u-2' });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect((await storedArea()).principal).toBe('u-2');
  });

  it('keeps an anonymous download\'s empty stamp', async () => {
    await seedArea({ principal: '' });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect((await storedArea()).principal).toBe('');
  });

  it('adds no stamp to a legacy record', async () => {
    await seedArea();

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect('principal' in (await storedArea())).toBe(false);
  });
});

describe('an id nothing on this device carries', () => {
  it('fetches nothing and says so in both halves', async () => {
    // An orphaned bucket, or a row the account knows about and this device
    // has never held. There is no record to name what to fetch.
    const result = await window.pwaBasemapDownloads.syncArea('custom-nope');

    expect(result).toEqual({ tiles: 'none', content: false });
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });
});

/** The class tiles the seeded area's ground implies, derived as the probe does. */
function expectedClassTiles() {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  return core.terrainClassTileURLs(
    TERRAIN_TEMPLATE,
    core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14),
    terrain.COVERAGE_BOUNDS,
    terrain.MIN_ZOOM,
    terrain.MAX_ZOOM,
  );
}

describe('terrain data (SNOW-1072)', () => {
  beforeEach(() => terrainData(true));

  it('derives the class tiles from the record only when it carries the flag', () => {
    const bridge = window.pwaBasemapDownloads;
    const record = { bbox: [7.0, 46.0, 7.2, 46.2], band: [10, 14] };

    expect(bridge.areaTerrainClassTileUrls(record)).toEqual([]);
    const urls = bridge.areaTerrainClassTileUrls({ ...record, terrain: true });
    expect(urls).toEqual(expectedClassTiles());
    expect(urls.length).toBeGreaterThan(0);
    expect(urls.every(isClassTile)).toBe(true);
  });

  it('refetches the missing class tiles of an opted-in area into its own bucket', async () => {
    // A missing class tile leaves the area incomplete, and the sync's tile
    // half is what repairs it — the same short path a missing sprite takes.
    await seedArea({ terrain: true });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual(expectedClassTiles());
    for (const url of expectedClassTiles()) {
      expect(cachesStub.buckets.get(PINNED_PREFIX + AREA_ID).has(url)).toBe(true);
    }
  });

  it('fetches only the class tiles that are missing', async () => {
    await seedArea({ terrain: true });
    const all = expectedClassTiles();
    holdDependencies([...DEPS, ...all.slice(1)]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual([all[0]]);
  });

  it('reads an opted-in area holding every class tile as complete', async () => {
    await seedArea({ terrain: true });
    holdDependencies([...DEPS, ...expectedClassTiles()]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(warmedUrls(0).some(isClassTile)).toBe(false);
  });

  it('never judges an area without the flag on class tiles where the page has none', async () => {
    // An area downloaded without terrain, on a page that fetches none: no
    // class tiles on disk, nothing missing, nothing fetched. (Where the
    // page does fetch them, Sync adds them: SNOW-1483, below.)
    terrainData(false);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(warmedUrls(0).some(isClassTile)).toBe(false);
    expect((await storedArea()).terrain).toBeUndefined();
  });
});

// SNOW-1483: an area saved before terrain came with every download gains
// it on Sync, fetching only the terrain tiles, rather than reading "Terrain
// not saved" until it is downloaded again.
describe('terrain added by Sync (SNOW-1483)', () => {
  beforeEach(() => terrainData(true));

  it('says an area saved without terrain should hold it', async () => {
    const record = await storedArea();

    expect(record.terrain).toBeUndefined();
    expect(window.pwaBasemapDownloads.terrainExpected(record)).toBe(true);
  });

  it('fetches only the terrain tiles, then records the flag and the bytes', async () => {
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual(expectedClassTiles());
    expect(warmedUrls(0).every(isClassTile)).toBe(true);
    const record = await storedArea();
    expect(record.terrain).toBe(true);
    expect(record.bytes).toBe(4096 + 4096);
  });

  it('fetches only the terrain tiles the bucket lacks', async () => {
    const all = expectedClassTiles();
    holdDependencies([...DEPS, ...all.slice(1)]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual([all[0]]);
    expect((await storedArea()).terrain).toBe(true);
  });

  it('finishes with the map verified Yes, read with its terrain', async () => {
    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    const stages = window.pwaOfflineJourneyCore.stagesFromRecord(record, new Date(), {
      terrainExpected: window.pwaBasemapDownloads.terrainExpected(record),
    });
    expect(record.verified.map).toBe('yes');
    expect(stages.map.status).toBe('yes');
  });

  it('records the flag on the account row', async () => {
    const push = vi.fn(async () => true);
    window.pwaDownloadsSync = { push: push };
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      delete window.pwaDownloadsSync;
    }

    expect(push).toHaveBeenCalledTimes(1);
    expect(push.mock.calls[0][0]).toMatchObject({ areaId: AREA_ID, terrain: true });
  });

  it('adds nothing to an area that already has terrain', async () => {
    await seedArea({ terrain: true });
    holdDependencies([...DEPS, ...expectedClassTiles()]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(warmedUrls(0).some(isClassTile)).toBe(false);
  });

  it('adds nothing to an area outside the terrain tiles\' coverage', async () => {
    await seedArea({ bbox: [-120.2, 30.0, -120.0, 30.2] });
    const record = await storedArea();

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(window.pwaBasemapDownloads.terrainExpected(record)).toBe(false);
    expect(result.tiles).toBe('none');
    expect((await storedArea()).terrain).toBeUndefined();
  });

  it('leaves the record without terrain when the fetch fails', async () => {
    window.pwaWarmCache.mockImplementationOnce(async () => ({
      ok: 0,
      failed: 1,
      bytes: 0,
      cancelled: false,
    }));

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    // SNOW-1487: a failed addition is a step, not a map fault.
    expect(result.tiles).toBe('none');
    expect(result.steps).toEqual([expect.objectContaining({ step: 'terrain', reason: 'network' })]);
    const record = await storedArea();
    expect(record.terrain).toBeUndefined();
    expect(record.bytes).toBe(4096);
  });
});

// SNOW-1453: the elevation tiles ride on the terrain flag where the page has
// the 3D view, and a sync that leaves them all in the bucket stamps the
// record with their template, which is what the 3D view reads offline.
describe('elevation tiles (SNOW-1453)', () => {
  const DEM = 'https://dem.example.invalid/dem/2026-11/{z}/{x}/{y}.webp';
  // The basemap 3D is drawn on: only an area downloaded on it holds them.
  const ON_3D = 'swisstopo_winter';
  const isElevationTile = (url) => url.startsWith('https://dem.example.invalid/');

  /** The 3D toggle, which carries the template; absent, nothing is pinned. */
  function addToggle() {
    const toggle = document.createElement('button');
    toggle.id = 'map-view-toggle';
    toggle.dataset.demTileUrl = DEM;
    document.body.appendChild(toggle);
    return toggle;
  }

  function expectedElevationTiles() {
    const core = self.pwaBasemapDownloadCore;
    return core.elevationTileURLs(
      DEM,
      core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14),
      self.pwaTerrainFilterCore.SWISS_BOUNDS,
    );
  }

  it('refetches the missing elevation tiles of an opted-in area, and stamps it', async () => {
    const toggle = addToggle();
    try {
      await seedArea({ terrain: true, basemapKey: ON_3D });

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('ok');
      const elevation = warmedUrls(0).filter(isElevationTile);
      expect(elevation).toEqual(expectedElevationTiles());
      expect(elevation.length).toBeGreaterThan(0);
      expect((await storedArea()).elevation).toBe(DEM);
    } finally {
      toggle.remove();
    }
  });

  it('replaces a stamp from an older template once today\'s tiles are all there', async () => {
    const toggle = addToggle();
    try {
      await seedArea({ terrain: true, basemapKey: ON_3D, elevation: 'https://dem.example.invalid/dem/2025-11/{z}/{x}/{y}.webp' });
      const terrain = self.pwaTerrainFilterCore;
      const classTiles = self.pwaBasemapDownloadCore.terrainClassTileURLs(
        TERRAIN_TEMPLATE,
        self.pwaBasemapDownloadCore.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14),
        terrain.COVERAGE_BOUNDS,
        terrain.MIN_ZOOM,
        terrain.MAX_ZOOM,
      );
      holdDependencies([...DEPS, ...classTiles, ...expectedElevationTiles()]);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('none');
      expect((await storedArea()).elevation).toBe(DEM);
    } finally {
      toggle.remove();
    }
  });

  it('prunes the older template\'s tiles before restamping, sparing today\'s', async () => {
    const OLD = 'https://dem.example.invalid/dem/2025-11/{z}/{x}/{y}.webp';
    const toggle = addToggle();
    try {
      await seedArea({ terrain: true, basemapKey: ON_3D, elevation: OLD });
      const core = self.pwaBasemapDownloadCore;
      const terrain = self.pwaTerrainFilterCore;
      const blob = core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14);
      const classTiles = core.terrainClassTileURLs(
        TERRAIN_TEMPLATE,
        blob,
        terrain.COVERAGE_BOUNDS,
        terrain.MIN_ZOOM,
        terrain.MAX_ZOOM,
      );
      const oldTiles = core.elevationTileURLs(OLD, blob, terrain.SWISS_BOUNDS);
      expect(oldTiles.length).toBeGreaterThan(0);
      holdDependencies([...DEPS, ...classTiles, ...expectedElevationTiles(), ...oldTiles]);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('none');
      const bucket = cachesStub.openBucket(PINNED_PREFIX + AREA_ID);
      expect(oldTiles.some((url) => bucket.has(url))).toBe(false);
      expect(expectedElevationTiles().every((url) => bucket.has(url))).toBe(true);
      expect(classTiles.every((url) => bucket.has(url))).toBe(true);
      expect((await storedArea()).elevation).toBe(DEM);
    } finally {
      toggle.remove();
    }
  });

  it('expects and stamps none for an area on another basemap (SNOW-1453 review)', async () => {
    const toggle = addToggle();
    try {
      // The fixture's own basemap, basemap.at (AT): 3D could not draw on it.
      await seedArea({ terrain: true });

      await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(warmedUrls(0).some(isElevationTile)).toBe(false);
      expect((await storedArea()).elevation).toBeUndefined();
    } finally {
      toggle.remove();
    }
  });

  it('judges the tiles on the area\'s own bucket, not an overlapping one (SNOW-1453 review)', async () => {
    const toggle = addToggle();
    try {
      await seedArea({ terrain: true, basemapKey: ON_3D });
      const core = self.pwaBasemapDownloadCore;
      const terrain = self.pwaTerrainFilterCore;
      const classTiles = core.terrainClassTileURLs(
        TERRAIN_TEMPLATE,
        core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14),
        terrain.COVERAGE_BOUNDS,
        terrain.MIN_ZOOM,
        terrain.MAX_ZOOM,
      );
      holdDependencies([...DEPS, ...classTiles]);
      // Another area over the same ground holds every elevation tile.
      const other = cachesStub.openBucket(PINNED_PREFIX + 'custom-overlap');
      for (const url of expectedElevationTiles()) other.add(url);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('ok');
      expect(warmedUrls(0).filter(isElevationTile)).toEqual(expectedElevationTiles());
      expect(window.pwaWarmCache.mock.calls[0][1].areaId).toBe(AREA_ID);
      const own = cachesStub.openBucket(PINNED_PREFIX + AREA_ID);
      expect(expectedElevationTiles().every((url) => own.has(url))).toBe(true);
      expect((await storedArea()).elevation).toBe(DEM);
    } finally {
      toggle.remove();
    }
  });

  it('pins and stamps nothing where the page has no 3D view', async () => {
    await seedArea({ terrain: true, basemapKey: ON_3D });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(warmedUrls(0).some(isElevationTile)).toBe(false);
    expect((await storedArea()).elevation).toBeUndefined();
  });

  it('never judges an area without the terrain flag on elevation tiles', async () => {
    const toggle = addToggle();
    try {
      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('none');
      expect((await storedArea()).elevation).toBeUndefined();
    } finally {
      toggle.remove();
    }
  });
});

// SNOW-1728: the steepest ground within 40 m rides with the class tiles.
describe('the 40 m slope tiles in an area (SNOW-1728)', () => {
  const MSA_TEMPLATE = 'https://terrain.example.invalid/terrain-msa/v1/{z}/{x}/{y}.png';
  const VERBIER = { bbox: [7.0, 46.0, 7.2, 46.2], band: [10, 14], terrain: true };

  beforeEach(() => {
    terrainData(true);
    document.getElementById('map').dataset.terrainMsaTileUrl = MSA_TEMPLATE;
  });

  afterEach(() => {
    delete document.getElementById('map').dataset.terrainMsaTileUrl;
  });

  /** The 40 m tiles the seeded area holds: the class tiles, one for one. */
  const expectedMsaTiles = () =>
    expectedClassTiles().map((url) => url.replace('/terrain-class/v2/', '/terrain-msa/v1/'));

  it('expects one beside every class tile, for an area with terrain data only', () => {
    const bridge = window.pwaBasemapDownloads;
    expect(bridge.areaTerrainClassTileUrls(VERBIER)).toEqual([
      ...expectedClassTiles(),
      ...expectedMsaTiles(),
    ]);
    expect(bridge.areaTerrainClassTileUrls({ ...VERBIER, terrain: false })).toEqual([]);
  });

  it('expects none past the Swiss border', () => {
    // Chamonix: inside the tileset's box, outside Switzerland.
    const urls = window.pwaBasemapDownloads.areaTerrainClassTileUrls({
      ...VERBIER,
      bbox: [6.84, 45.88, 6.88, 45.92],
    });
    expect(urls.length).toBeGreaterThan(0);
    expect(urls.some((url) => url.includes('/terrain-msa/'))).toBe(false);
  });

  it('brings an area saved before them up to date, fetching only them', async () => {
    await seedArea({ terrain: true });
    holdDependencies([...DEPS, ...expectedClassTiles()]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual(expectedMsaTiles());
  });

  it('expects the class tiles alone with the setting empty', () => {
    delete document.getElementById('map').dataset.terrainMsaTileUrl;
    expect(window.pwaBasemapDownloads.areaTerrainClassTileUrls(VERBIER)).toEqual(expectedClassTiles());
  });
});

describe('terrain data in every download (SNOW-1072)', () => {
  beforeEach(() => terrainData(true));

  it('is available here, and on', () => {
    expect(window.pwaBasemapDownloads.terrainDataAvailable()).toBe(true);
    expect(window.pwaBasemapDownloads.terrainDataPreferred()).toBe(true);
  });

  it('reads as off on a page whose terrain filter is not configured', () => {
    const mapEl = document.getElementById('map');
    delete mapEl.dataset.terrainClassTileUrl;

    expect(window.pwaBasemapDownloads.terrainDataAvailable()).toBe(false);
    expect(window.pwaBasemapDownloads.terrainDataPreferred()).toBe(false);
    expect(
      window.pwaBasemapDownloads.areaTerrainClassTileUrls({
        bbox: [7.0, 46.0, 7.2, 46.2],
        band: [10, 14],
        terrain: true,
      }),
    ).toEqual([]);

    mapEl.dataset.terrainClassTileUrl = TERRAIN_TEMPLATE;
  });
});

describe('what a sync tells the connection panel (SNOW-1415)', () => {
  it('names each stage as it reaches it, in order', async () => {
    const stages = [];
    await window.pwaBasemapDownloads.syncArea(AREA_ID, (name) => stages.push(name));
    const order = [...new Set(stages)];
    expect(order[0]).toBe('map');
    expect(order).toContain('bulletins');
    expect(order.indexOf('map')).toBeLessThan(order.indexOf('bulletins'));
  });

  it('stamps the map and content answers it learned on the record', async () => {
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = '42';
    document.head.appendChild(meta);
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      meta.remove();
    }
    const record = await storedArea();
    expect(record.verified).toMatchObject({ map: 'yes', content: 'yes', principal: '42' });
    expect(typeof record.verified.at).toBe('string');
  });

  it('stamps no content answer for a signed-out sync', async () => {
    // A content answer is shown back only to the account it was read for,
    // and a signed-out sync has none.
    await window.pwaBasemapDownloads.syncArea(AREA_ID);
    const record = await storedArea();
    expect(record.verified).toMatchObject({ map: 'yes' });
    expect(record.verified.content).toBeUndefined();
  });

  it('reads the tile grid over this bucket before it says the map is here', async () => {
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result).toMatchObject({ tiles: 'none', tilesHeld: true });
    const [area, core] = tilesHeld.mock.calls[0];
    expect(area).toMatchObject({ template: TEMPLATE, bbox: [7.0, 46.0, 7.2, 46.2], band: [10, 14] });
    expect(area.entries).toEqual(expect.arrayContaining(DEPS));
    expect(core).toBe(window.pwaBasemapDownloadCore);
  });

  it('stamps a map No when the dependencies are here but the tile grid is short', async () => {
    // The Codex review case: a bucket holding its style, sprites and
    // glyphs but missing tiles passes the render check and still draws
    // nothing. The panel must not say "Works offline" for it.
    tilesHeld.mockReturnValue(false);
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('incomplete');
    const record = await storedArea();
    expect(record.verified).toMatchObject({ map: 'no', reason: 'tiles' });
  });

  // SNOW-1583: a sync mends a red area's tiles, rather than leaving it
  // to a re-download: the grid tiles the bucket lacks are fetched.
  it('fetches the tiles a short grid lacks, and then reads the map whole', async () => {
    await seedArea({ outcome: 'unusable', parts: { map: { ok: 3, failed: 1 } }, retryable: true });
    tilesHeld.mockReturnValueOnce(false);
    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const tiles = warmedUrls(0).filter((url) => url.startsWith('https://tiles.example.invalid/') && url.endsWith('.pbf'));
    expect(tiles.length).toBeGreaterThan(0);
    expect(result.tiles).toBe('ok');
    expect(result.outcome).toBe('complete');
    expect((await storedArea()).parts.map.failed).toBe(0);
  });

  it('leaves the map answer alone when the grid cannot be read', async () => {
    await seedArea({ verified: { map: 'no', reason: 'tiles', at: '2026-01-01T00:00:00.000Z' } });
    tilesHeld.mockReturnValue(null);
    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.verified).toMatchObject({ map: 'no', reason: 'tiles' });
  });

  it('stamps a map No for an area whose bucket is gone', async () => {
    await window.caches.delete(PINNED_PREFIX + AREA_ID);
    await window.pwaBasemapDownloads.syncArea(AREA_ID);
    const record = await storedArea();
    expect(record.verified).toMatchObject({ map: 'no', reason: 'absent' });
    expect(record.verified.content).toBeUndefined();
  });
});

describe('only what changed (SNOW-1416)', () => {

  /** Fill the bucket with a first sync's documents, then forget the call. */
  async function syncOnce() {
    await seedArea({ contentAt: undefined });
    await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);
    window.pwaWarmCache.mockClear();
  }

  it('fetches nothing for a fresh area that holds its whole plan, and keeps its stamp', async () => {
    await syncOnce();
    const justNow = new Date(Date.now() - 5 * 60 * 1000).toISOString();
    await seedArea({ contentAt: justNow });

    const ok = await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

    expect(ok).toBe(true);
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
    expect((await storedArea()).contentAt).toBe(justNow);
  });

  it('records a short plan on a fresh area that holds all it resolved, and keeps its stamp', async () => {
    // Codex review: the trips-and-pins endpoint fails, the bulletins are all
    // held, so the delta is empty; the shortfall must still reach the record.
    await syncOnce();
    const justNow = new Date(Date.now() - 5 * 60 * 1000).toISOString();
    await seedArea({ contentAt: justNow });
    const mapEl = document.getElementById('map');
    mapEl.dataset.areaItemsUrl = '/api/area-items/';
    const fetchStub = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn((url) =>
        String(url).includes('area-items')
          ? Promise.resolve({ ok: false, json: () => Promise.resolve({}) })
          : fetchStub(url),
      ),
    );
    try {
      const ok = await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

      expect(ok).toBe(false);
      expect(window.pwaWarmCache).not.toHaveBeenCalled();
      const stored = await storedArea();
      expect(stored.contentIncomplete).toBe(true);
      expect(stored.contentAt).toBe(justNow);
    } finally {
      delete mapEl.dataset.areaItemsUrl;
      vi.stubGlobal('fetch', fetchStub);
    }
  });

  it('refetches the held bulletins of an area more than an hour stale', async () => {
    await syncOnce();
    await seedArea({ contentAt: new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString() });

    await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

    expect(warmedUrls(0).map(absolute)).toContain(absolute(BULLETIN_URL));
  });

  it('refetches the held bulletins of an area whose last content run fell short', async () => {
    await syncOnce();
    await seedArea({ contentAt: new Date().toISOString(), contentIncomplete: true });

    await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

    expect(warmedUrls(0).map(absolute)).toContain(absolute(BULLETIN_URL));
  });

  it('sends only the missing url to a fresh area, and keeps its stamp', async () => {
    await syncOnce();
    // The worker keeps same-origin content in its shell cache.
    const bucket = cachesStub.openBucket(SHELL_CACHE);
    const held = [...bucket].find((url) => absolute(url) === absolute(BULLETIN_URL));
    bucket.delete(held);
    const justNow = new Date(Date.now() - 5 * 60 * 1000).toISOString();
    await seedArea({ contentAt: justNow });

    await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

    expect(warmedUrls(0).map(absolute)).toEqual([absolute(BULLETIN_URL)]);
    expect((await storedArea()).contentAt).toBe(justNow);
  });

  it('refetches what only a retired shell cache holds', async () => {
    // Codex review: after an update that could not carry every entry, the
    // old cache is kept, but the worker serves only from its own.
    await syncOnce();
    const live = cachesStub.openBucket(SHELL_CACHE);
    const retired = cachesStub.openBucket('snowdesk-shell-retired');
    for (const url of live) retired.add(url);
    live.clear();
    await seedArea({ contentAt: new Date(Date.now() - 5 * 60 * 1000).toISOString() });

    await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);

    expect(warmedUrls(0).map(absolute)).toContain(absolute(BULLETIN_URL));
  });

  it('asks the worker in control, and fetches the whole plan when it does not answer', async () => {
    await syncOnce();
    await seedArea({ contentAt: new Date(Date.now() - 5 * 60 * 1000).toISOString() });
    workerStub.silent = true;
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
    try {
      const run = window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);
      await vi.waitFor(() => expect(workerStub.asked.length).toBeGreaterThan(0));
      await vi.advanceTimersByTimeAsync(5000);
      await run;
    } finally {
      vi.useRealTimers();
      workerStub.silent = false;
    }

    expect(workerStub.asked.at(-1).map(absolute)).toContain(absolute(BULLETIN_URL));
    expect(warmedUrls(0).map(absolute)).toContain(absolute(BULLETIN_URL));
  });

  it('leaves the tile half as it was: a whole map fetches no tiles', async () => {
    await syncOnce();
    await seedArea({ contentAt: new Date().toISOString() });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });

  it('still mends a missing map, then fetches no held content', async () => {
    await syncOnce();
    const bucket = cachesStub.openBucket(PINNED_PREFIX + AREA_ID);
    bucket.delete(TILEJSON_URL);
    await seedArea({ contentAt: new Date().toISOString() });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
    expect(warmedUrls(0)).toEqual([TILEJSON_URL]);
  });
});

describe('SAC tours in an area (SNOW-1417)', () => {
  const TOURS_URL = '/api/ski-tours.geojson';
  const NIL = '00000000-0000-0000-0000-000000000000';
  const BOX_URL = `${TOURS_URL}?bbox=7,46,7.2,46.2`;
  const tour = (uuid) => ({ type: 'Feature', properties: { kind: 'tour', uuid, name: uuid } });

  /** Run one content sync with the tours endpoint answering `answer`. */
  async function syncWithTours(answer) {
    const mapEl = document.getElementById('map');
    mapEl.dataset.skiToursUrl = TOURS_URL;
    mapEl.dataset.skiTourFeatureUrl = `/routes/ski-tours/${NIL}/feature.json`;
    mapEl.dataset.skiTourTerrainUrl = `/routes/ski-tours/${NIL}/terrain.json`;
    const fetchStub = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn((url) =>
        String(url).startsWith(TOURS_URL)
          ? Promise.resolve({ ok: true, json: () => Promise.resolve(answer) })
          : fetchStub(url),
      ),
    );
    try {
      await seedArea({ contentAt: undefined });
      window.pwaWarmCache.mockClear();
      return await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);
    } finally {
      delete mapEl.dataset.skiToursUrl;
      delete mapEl.dataset.skiTourFeatureUrl;
      delete mapEl.dataset.skiTourTerrainUrl;
      vi.stubGlobal('fetch', fetchStub);
    }
  }

  it("warms the area's tours box, the overview and each tour's two files, and stamps them", async () => {
    const ok = await syncWithTours({ features: [tour('u1'), tour('u1'), tour('u2')] });

    expect(ok).toBe(true);
    const warmed = warmedUrls(0);
    expect(warmed).toEqual(
      expect.arrayContaining([
        `${TOURS_URL}?overview=1`,
        BOX_URL,
        '/routes/ski-tours/u1/feature.json',
        '/routes/ski-tours/u1/terrain.json',
        '/routes/ski-tours/u2/feature.json',
        '/routes/ski-tours/u2/terrain.json',
      ]),
    );
    const stored = await storedArea();
    expect(stored.items.tours.map((t) => t.uuid)).toEqual(['u1', 'u2']);
    expect(stored.items.tourBoxes).toEqual([`${TOURS_URL}?overview=1`, BOX_URL]);
    expect(stored.contentIncomplete).toBeUndefined();
  });

  it('records the run as short when the box came back truncated', async () => {
    const ok = await syncWithTours({ features: [tour('u1')], truncated: true });

    expect(ok).toBe(false);
    expect((await storedArea()).contentIncomplete).toBe(true);
  });
});

describe('resorts and routes in an area (SNOW-1418)', () => {
  const RESORT_SHEET = '/partials/place-sheet/resort/__SLUG__/';
  const ROUTE = (uuid, coords) => ({
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: coords },
    properties: { uuid },
  });

  /** One content sync, signed in as `principal`, with the routes feed `routes`. */
  async function syncSignedIn(principal, routes) {
    const mapEl = document.getElementById('map');
    mapEl.dataset.resortSheetUrl = RESORT_SHEET;
    mapEl.dataset.areaItemsUrl = '/api/area-items/';
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = principal;
    document.head.appendChild(meta);
    const previousAnswer = areaContentAnswer;
    areaContentAnswer = () => ({ ...previousAnswer(), resorts: [{ slug: 'verbier' }] });
    const fetchStub = globalThis.fetch;
    vi.stubGlobal(
      'fetch',
      vi.fn((url) => {
        const href = String(url);
        if (href.includes('area-items')) {
          return Promise.resolve({
            ok: true,
            headers: { get: (name) => (name === 'X-Snowdesk-Principal' ? principal : null) },
            json: () => Promise.resolve({ trips: [], pins: [] }),
          });
        }
        if (href.includes('routes.geojson')) {
          return Promise.resolve({ ok: true, json: () => Promise.resolve(routes) });
        }
        return fetchStub(url);
      }),
    );
    try {
      await seedArea({ contentAt: undefined });
      return await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);
    } finally {
      areaContentAnswer = previousAnswer;
      delete mapEl.dataset.resortSheetUrl;
      delete mapEl.dataset.areaItemsUrl;
      meta.remove();
      vi.stubGlobal('fetch', fetchStub);
    }
  }

  it("stamps the area's resorts with their sheets, and the reader's routes inside it", async () => {
    const ok = await syncSignedIn('42', {
      type: 'FeatureCollection',
      features: [
        ROUTE('inside', [[7.1, 46.1], [7.3, 46.3]]),
        ROUTE('elsewhere', [[8.0, 47.0], [8.1, 47.1]]),
      ],
    });

    expect(ok).toBe(true);
    const stored = await storedArea();
    expect(stored.items.principal).toBe('42');
    expect(stored.items.routes).toEqual([{ uuid: 'inside' }]);
    expect(stored.items.resorts.map((resort) => resort.slug)).toEqual(['verbier']);
    expect(stored.items.resorts[0].urls.length).toBeGreaterThan(0);
    expect(stored.items.resorts[0].urls[0]).toContain('/partials/place-sheet/resort/verbier/');
  });

  it('stamps resorts but no routes for a signed-out sync', async () => {
    const mapEl = document.getElementById('map');
    mapEl.dataset.resortSheetUrl = RESORT_SHEET;
    const previousAnswer = areaContentAnswer;
    areaContentAnswer = () => ({ ...previousAnswer(), resorts: [{ slug: 'verbier' }] });
    try {
      await seedArea({ contentAt: undefined });
      await window.pwaBasemapDownloads.refreshAreaContent(AREA_ID);
    } finally {
      areaContentAnswer = previousAnswer;
      delete mapEl.dataset.resortSheetUrl;
    }

    const stored = await storedArea();
    expect(stored.items.resorts.map((resort) => resort.slug)).toEqual(['verbier']);
    expect(stored.items.routes).toBeUndefined();
  });
});

describe('the background sync (SNOW-1416)', () => {
  const STALE = () => new Date(Date.now() - 2 * 60 * 60 * 1000).toISOString();

  beforeEach(async () => {
    window.pwaDb.rows.delete('autosync.attempts');
    window.pwaConnectivity = { isOnline: () => true };
    await seedArea({ contentAt: STALE() });
  });

  it('refreshes a stale area through the content half alone, never its tiles', async () => {
    holdDependencies([STYLE_URL, SPRITE_URL]);

    const attempted = await window.pwaBasemapDownloads.backgroundSync();

    expect(attempted).toEqual([AREA_ID]);
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
    expect(warmedUrls(0)).toContain(BULLETIN_URL);
    expect(warmedUrls(0)).not.toContain(TILEJSON_URL);
  });

  it('writes the attempt before it runs, and does not retry within the hour', async () => {
    let ledgerAtWarm = null;
    window.pwaWarmCache.mockImplementationOnce(async () => {
      ledgerAtWarm = window.pwaDb.rows.get('autosync.attempts');
      return { ok: 0, failed: 1, bytes: 0, cancelled: false };
    });

    await window.pwaBasemapDownloads.backgroundSync();
    expect(ledgerAtWarm).toHaveProperty(AREA_ID);

    window.pwaWarmCache.mockClear();
    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });

  it('leaves a fresh area alone', async () => {
    await seedArea({ contentAt: new Date().toISOString() });

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
  });

  it('does not run offline, latched or forced', async () => {
    window.pwaConnectivity = { isOnline: () => false };

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });

  it('does not run when the device asks to save data', async () => {
    Object.defineProperty(navigator, 'connection', { value: { saveData: true }, configurable: true });
    try {
      expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
    } finally {
      delete navigator.connection;
    }
  });

  it('does not start under a user run', async () => {
    const run = window.pwaBasemapDownloads.contentRun;
    expect(run.claim('user')).toBe(true);
    try {
      expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
    } finally {
      run.release('user');
    }
  });

  it('runs once for a burst of triggers', async () => {
    const [first, second] = await Promise.all([
      window.pwaBasemapDownloads.backgroundSync(),
      window.pwaBasemapDownloads.backgroundSync(),
    ]);

    expect([first, second]).toContainEqual([AREA_ID]);
    expect([first, second]).toContainEqual([]);
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
  });

  it('names its area while it runs, and makes a user press wait for it', async () => {
    let release;
    window.pwaWarmCache.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          release = () => resolve({ ok: 1, failed: 0, bytes: 1, cancelled: false });
        }),
    );
    const run = window.pwaBasemapDownloads.contentRun;

    const auto = window.pwaBasemapDownloads.backgroundSync();
    await waitFor(() => !!release);
    expect(run.current()).toBe('auto');
    expect(run.area()).toBe(AREA_ID);

    let took = false;
    const press = run.take().then((value) => {
      took = value;
    });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(took).toBe(false);

    release();
    await auto;
    await press;
    expect(took).toBe(true);
    expect(run.current()).toBe('user');
    run.release('user');
  });

  it('runs on the online event and when the page becomes visible', async () => {
    window.pwaBasemapDownloads.bindBackgroundSync();
    // Binding runs once at once; let it settle and clear the ledger.
    await waitFor(() => window.pwaWarmCache.mock.calls.length === 1);
    window.pwaWarmCache.mockClear();
    window.pwaDb.rows.delete('autosync.attempts');
    await seedArea({ contentAt: STALE() });

    window.dispatchEvent(new Event('online'));
    expect(await waitFor(() => window.pwaWarmCache.mock.calls.length === 1)).toBe(true);

    window.pwaWarmCache.mockClear();
    window.pwaDb.rows.delete('autosync.attempts');
    await seedArea({ contentAt: STALE() });
    Object.defineProperty(document, 'visibilityState', { value: 'visible', configurable: true });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(await waitFor(() => window.pwaWarmCache.mock.calls.length === 1)).toBe(true);
  });
});

// SNOW-1583: an amber or red area a retry can mend fetches what it is
// missing by itself — the whole sync, tiles included, under the same lock.
describe('the background sync mends amber and red areas (SNOW-1583)', () => {
  const RED = () => ({
    contentAt: new Date().toISOString(),
    outcome: 'unusable',
    parts: { map: { ok: 3, failed: 1 } },
    retryable: true,
  });

  beforeEach(() => {
    window.pwaDb.rows.delete('autosync.attempts');
    window.pwaConnectivity = { isOnline: () => true };
  });

  afterEach(() => {
    delete window.pwaDownloadsManager;
  });

  it('runs syncArea for a retryable red area, under the lock, and turns it green', async () => {
    holdDependencies([STYLE_URL, SPRITE_URL]);
    await seedArea(RED());
    const seen = [];
    window.pwaDownloadsManager = {
      refresh: vi.fn(),
      progress: vi.fn((areaId, name) => {
        seen.push([areaId, name, window.pwaBasemapDownloads.contentRun.current()]);
      }),
    };

    const attempted = await window.pwaBasemapDownloads.backgroundSync();

    expect(attempted).toEqual([AREA_ID]);
    // The tile half ran: the missing TileJSON was fetched.
    expect(warmedUrls(0)).toEqual([TILEJSON_URL]);
    // Its stages reached the sheet, while the run held the lock.
    expect(seen[0]).toEqual([AREA_ID, 'map', 'auto']);
    // SNOW-1583 review: and the run's end, which clears the row's stage.
    expect(window.pwaDownloadsManager.progress).toHaveBeenLastCalledWith(AREA_ID, null);
    expect(window.pwaBasemapDownloads.contentRun.current()).toBe('');
    const record = (await window.pwaDb.get('meta:app', 'basemap.customAreas')).value[0];
    expect(record.outcome).toBe('complete');
    expect(record.retryable).toBe(false);
  });

  it('runs a retryable amber area too', async () => {
    await seedArea({ ...RED(), outcome: 'usable', parts: { map: { ok: 4, failed: 0 }, tours: { ok: 0, failed: 1 } } });

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([AREA_ID]);
  });

  it('leaves an area alone that a retry cannot mend', async () => {
    await seedArea({ ...RED(), retryable: false });

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
    expect(window.pwaWarmCache).not.toHaveBeenCalled();
  });

  it('stops retrying a red area whose bucket is gone, and keeps it red', async () => {
    await seedArea(RED());
    await window.caches.delete(PINNED_PREFIX + AREA_ID);

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([AREA_ID]);

    const record = (await window.pwaDb.get('meta:app', 'basemap.customAreas')).value[0];
    expect(record.retryable).toBe(false);
    expect(record.outcome).toBe('unusable');
    // An hour on, nothing is due.
    window.pwaDb.rows.delete('autosync.attempts');
    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
  });

  it('never fetches what failed for good, and a Sync now still does (SNOW-1583 review)', async () => {
    // One bulletin 404'd for good; the weather 503'd, so a retry can help.
    const gone = absolute(BULLETIN_URL);
    await seedArea({
      ...RED(),
      outcome: 'usable',
      parts: { map: { ok: 4, failed: 0 }, bulletin: { ok: 0, failed: 1 }, weather: { ok: 0, failed: 1 } },
      gone: [gone],
    });

    expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([AREA_ID]);

    const fetched = window.pwaWarmCache.mock.calls.flatMap((call) => call[0]).map(absolute);
    expect(fetched).not.toContain(gone);
    let record = await storedArea();
    // Still missing, and no longer one a retry mends: it is not due again.
    expect(record.parts.bulletin.failed).toBe(1);
    expect(record.retryable).toBe(false);
    expect(record.gone).toEqual([gone]);

    // The reader's own Sync now fetches everything, and it landed.
    window.pwaWarmCache.mockClear();
    await window.pwaBasemapDownloads.syncArea(AREA_ID);
    expect(window.pwaWarmCache.mock.calls.flatMap((call) => call[0]).map(absolute)).toContain(gone);
    record = await storedArea();
    expect(record.gone).toBeUndefined();
    expect(record.parts.bulletin.failed).toBe(0);
  });

  it('keeps the hourly back-off', async () => {
    await seedArea(RED());
    const worker = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(async () => ({ ok: 0, failed: 1, bytes: 0, cancelled: false }));
    try {
      await window.pwaBasemapDownloads.backgroundSync();
      window.pwaWarmCache.mockClear();

      expect(await window.pwaBasemapDownloads.backgroundSync()).toEqual([]);
      expect(window.pwaWarmCache).not.toHaveBeenCalled();
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }
  });
});

describe('an area in Switzerland downloaded on another map (SNOW-1478)', () => {
  /** Offer Swisstopo on the picker, as /map/ does; the fixture offers only basemap.at (AT). */
  function offerSwisstopo() {
    const li = document.createElement('li');
    li.id = 'swiss-row';
    li.innerHTML = `<button type="button" class="basemap-menu-item"
      data-basemap-key="swisstopo_winter" data-basemap-url="${SWISS_STYLE_URL}"
      data-basemap-countries="ch" aria-checked="false">Swisstopo (CH)</button>`;
    document.getElementById('basemap-menu').appendChild(li);
  }

  /** Every Swisstopo tile the seeded area's ground implies. */
  function swissTileUrls() {
    const core = window.pwaBasemapDownloadCore;
    return core.rangesToTileURLs([SWISS_TILES], core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14));
  }

  beforeEach(() => offerSwisstopo());
  afterEach(() => document.getElementById('swiss-row')?.remove());

  it('adds the Swisstopo map, fetching only what the bucket lacks', async () => {
    const tiles = swissTileUrls();
    // Browsing on Swisstopo left a few of its tiles here already.
    holdDependencies([...DEPS, ...tiles.slice(0, 3)]);

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('ok');
    expect(warmedUrls(0)).toEqual([SWISS_STYLE_URL, SWISS_TILEJSON_URL, ...tiles.slice(3)]);
    // Then the content, as every sync.
    expect(warmedUrls(1)).toContain(BULLETIN_URL);
  });

  it('records the Swisstopo map first and moves the top-level fields to it', async () => {
    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.basemaps.map((entry) => entry.key)).toEqual([
      'swisstopo_winter',
      'basemap_at',
    ]);
    expect(record.basemapKey).toBe('swisstopo_winter');
    expect(record.template).toEqual([SWISS_TILES]);
    expect(record.deps).toEqual([SWISS_STYLE_URL, SWISS_TILEJSON_URL]);
    // The map it already held stays, as it was.
    expect(record.basemaps[1]).toEqual({ key: 'basemap_at', template: TEMPLATE, deps: DEPS });
    expect(record.bytes).toBe(4096 + 4096);
  });

  it('adds nothing to an area that already holds it', async () => {
    await seedArea({
      basemapKey: 'swisstopo_winter',
      template: [SWISS_TILES],
      deps: DEPS,
    });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(result.tiles).toBe('none');
    expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
  });

  it('adds nothing to an area outside Switzerland', async () => {
    await seedArea({ bbox: [6.82, 45.87, 6.92, 45.97] });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect((await storedArea()).basemaps).toBeUndefined();
    expect(warmedUrls(0)).not.toContain(SWISS_STYLE_URL);
  });
});

// SNOW-1487: a failed addition never hides a working map, the sync says
// what it is doing, and a stop stops it.
describe('what a sync says it is doing, and a failed addition (SNOW-1487)', () => {
  const MB = 1024 * 1024;

  /** Offer Swisstopo on the picker, as the SNOW-1478 suite does. */
  function offerSwisstopo() {
    const li = document.createElement('li');
    li.id = 'swiss-row';
    li.innerHTML = `<button type="button" class="basemap-menu-item"
      data-basemap-key="swisstopo_winter" data-basemap-url="${SWISS_STYLE_URL}"
      data-basemap-countries="ch" aria-checked="false">Swisstopo (CH)</button>`;
    document.getElementById('basemap-menu').appendChild(li);
  }

  /** Every Swisstopo tile the seeded area's ground implies. */
  function swissTileUrls() {
    const core = window.pwaBasemapDownloadCore;
    return core.rangesToTileURLs([SWISS_TILES], core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14));
  }

  /** The first warm-cache run fails outright, as a dropped connection does. */
  function failFirstFetch() {
    window.pwaWarmCache.mockImplementationOnce(async () => ({ ok: 0, failed: 1, bytes: 0, cancelled: false }));
  }

  /**
   * The first warm-cache run hangs until the worker is told to cancel it,
   * and the stop arrives while it is in flight, as Stop or a hidden page
   * does.
   *
   * @param {AbortController} controller
   */
  function stopDuringFirstFetch(controller) {
    let cancel = () => {};
    window.pwaWarmCacheCancel = vi.fn(() => cancel());
    window.pwaWarmCache.mockImplementationOnce(
      (urls, opts) =>
        new Promise((resolve) => {
          cancel = () => resolve({ ok: 0, failed: 0, bytes: 0, cancelled: true });
          // The run's own first reply, then the stop.
          opts?.onProgress?.(0, urls.length, 0, 0);
          queueMicrotask(() => controller.abort());
        }),
    );
  }

  /** @param {Object} estimate What `navigator.storage.estimate` answers. */
  function storage(estimate) {
    Object.defineProperty(navigator, 'storage', {
      value: { estimate: async () => estimate },
      configurable: true,
    });
  }

  beforeEach(() => offerSwisstopo());
  afterEach(() => {
    document.getElementById('swiss-row')?.remove();
    delete window.pwaWarmCacheCancel;
    storage({ quota: 10 * 1024 * MB, usage: 0 });
  });

  describe('a Swisstopo map that cannot be added to an basemap.at (AT) area', () => {
    it('keeps the map it holds, and says the connection dropped', async () => {
      failFirstFetch();

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result).toMatchObject({ tiles: 'none', tilesHeld: true, content: true });
      expect(result.steps).toEqual([
        expect.objectContaining({ step: 'basemap', reason: 'network', done: 0, total: 2 + swissTileUrls().length }),
      ]);
      const record = await storedArea();
      expect(record.basemapKey).toBe('basemap_at');
      expect(record.basemaps).toBeUndefined();
      expect(record.verified).toMatchObject({ map: 'yes' });
      expect(record.verified.steps).toEqual(result.steps);
    });

    it('says it would go over the download limit, and fetches nothing for it', async () => {
      await seedArea({ bytes: 600 * MB });

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('none');
      expect(result.steps).toEqual([expect.objectContaining({ step: 'basemap', reason: 'budget', freeMb: 0 })]);
      expect(result.steps[0].neededMb).toBeGreaterThan(0);
      // Only the content was fetched.
      expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
      expect(warmedUrls(0)).not.toContain(SWISS_STYLE_URL);
    });

    it('says the phone is nearly full', async () => {
      storage({ quota: 100 * MB, usage: 99 * MB });

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('none');
      expect(result.steps).toEqual([expect.objectContaining({ step: 'basemap', reason: 'quota', freeMb: 1 })]);
    });

    it("says the map's own documents could not be read", async () => {
      const real = window.fetch.getMockImplementation();
      window.fetch.mockImplementation((url) =>
        String(url) === SWISS_STYLE_URL ? Promise.resolve({ ok: false, json: async () => ({}) }) : real(url),
      );
      try {
        const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

        expect(result.tiles).toBe('none');
        expect(result.steps).toEqual([expect.objectContaining({ step: 'basemap', reason: 'plan' })]);
      } finally {
        window.fetch.mockImplementation(real);
      }
    });

    it('says it was stopped part way, and fetches nothing after', async () => {
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(window.pwaWarmCacheCancel).toHaveBeenCalled();
      expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
      expect(result.cancelled).toBe(true);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'basemap', reason: 'interrupted' })]);
      // Stopped is not a map fault, and no content answer was read.
      const record = await storedArea();
      expect(record.verified.map).toBeUndefined();
      expect(record.verified.content).toBeUndefined();
      expect(record.verified.steps).toEqual(result.steps);
    });

    it('keeps what landed before a failure, and the retry asks only for the rest', async () => {
      const all = [SWISS_STYLE_URL, SWISS_TILEJSON_URL, ...swissTileUrls()];
      const landed = all.slice(0, 5);
      window.pwaWarmCache.mockImplementationOnce(async (urls, options) => {
        const bucket = await window.caches.open(PINNED_PREFIX + options.areaId);
        for (const url of landed) await bucket.put(url, {});
        return { ok: landed.length, failed: urls.length - landed.length, bytes: 2048, cancelled: false };
      });

      const first = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(first.steps).toEqual([
        expect.objectContaining({ step: 'basemap', reason: 'network', done: landed.length, total: all.length }),
      ]);
      expect((await storedArea()).bytes).toBe(4096 + 2048);
      for (const url of landed) expect(cachesStub.openBucket(PINNED_PREFIX + AREA_ID).has(url)).toBe(true);
      window.pwaWarmCache.mockClear();

      const retry = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(warmedUrls(0)).toEqual(all.slice(5));
      expect(retry.steps).toEqual([]);
      const record = await storedArea();
      expect(record.basemapKey).toBe('swisstopo_winter');
      expect(record.verified.steps).toBeUndefined();
    });
  });

  it('tells each stage the files landed of the files it needs', async () => {
    const calls = [];
    await window.pwaBasemapDownloads.syncArea(AREA_ID, (name, counts) => calls.push([name, counts]));

    const total = 2 + swissTileUrls().length;
    expect(calls).toContainEqual(['map', { done: 0, total: total }]);
    expect(calls).toContainEqual(['map', { done: total, total: total }]);
    expect(calls.findIndex(([name]) => name === 'bulletins')).toBeGreaterThan(
      calls.findIndex(([, counts]) => counts && counts.done === total),
    );
  });

  it('tells the terrain stage its own counts', async () => {
    document.getElementById('swiss-row')?.remove();
    terrainData(true);
    const calls = [];
    await window.pwaBasemapDownloads.syncArea(AREA_ID, (name, counts) => calls.push([name, counts]));

    const terrain = calls.filter(([name]) => name === 'terrain');
    expect(terrain.length).toBeGreaterThan(0);
    expect(terrain.at(-1)[1].done).toBe(terrain.at(-1)[1].total);
    expect(terrain.at(-1)[1].total).toBeGreaterThan(0);
  });

  describe('a stop', () => {
    beforeEach(() => document.getElementById('swiss-row')?.remove());

    it('during the terrain tiles starts no later fetch', async () => {
      terrainData(true);
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(warmedUrls(0).every(isClassTile)).toBe(true);
      expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'terrain', reason: 'interrupted' })]);
      expect((await storedArea()).terrain).toBeUndefined();
    });

    it('during the render-dependency repair starts no later fetch, and is no map fault', async () => {
      await seedArea({ verified: { at: '2026-01-01T00:00:00.000Z', map: 'yes' } });
      holdDependencies([STYLE_URL, SPRITE_URL]);
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(warmedUrls(0)).toEqual([TILEJSON_URL]);
      expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'deps', reason: 'interrupted' })]);
      expect((await storedArea()).verified.map).toBe('yes');
    });

    it('during the content records the content step as stopped', async () => {
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(warmedUrls(0)).toContain(BULLETIN_URL);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'content', reason: 'interrupted' })]);
      expect((await storedArea()).verified).toMatchObject({ map: 'yes' });
    });

    it('during the map stage keeps the last sync\'s terrain step and its green map', async () => {
      offerSwisstopo();
      terrainData(true);
      const terrainStep = { step: 'terrain', reason: 'network', done: 3, total: 10 };
      await seedArea({ verified: { at: '2026-01-01T00:00:00.000Z', map: 'yes', steps: [terrainStep] } });
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(window.pwaWarmCache).toHaveBeenCalledTimes(1);
      expect(warmedUrls(0).some(isClassTile)).toBe(false);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'basemap', reason: 'interrupted' })]);
      const record = await storedArea();
      expect(record.verified.steps).toEqual([
        terrainStep,
        expect.objectContaining({ step: 'basemap', reason: 'interrupted' }),
      ]);
      const journey = window.pwaOfflineJourneyCore;
      const stages = journey.stagesFromRecord(record, new Date(), { terrainExpected: true });
      expect(stages.map.status).toBe('yes');
    });

    it('leaves the last finished time where it was', async () => {
      await seedArea({ verified: { at: '2026-01-01T00:00:00.000Z', map: 'yes' } });
      holdDependencies([STYLE_URL, SPRITE_URL]);
      const controller = new AbortController();
      stopDuringFirstFetch(controller);

      await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect((await storedArea()).verified.at).toBe('2026-01-01T00:00:00.000Z');
    });

    it('that lands after the last fetch settled keeps the finished fetch', async () => {
      const controller = new AbortController();
      window.pwaWarmCache.mockImplementationOnce(async (urls) => {
        controller.abort();
        return { ok: urls.length, failed: 0, bytes: 0, cancelled: false };
      });

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(warmedUrls(0)).toContain(BULLETIN_URL);
      expect(result).toMatchObject({ content: true, steps: [] });
      expect(result.cancelled).toBeUndefined();
      expect((await storedArea()).contentAt).toBeTruthy();
    });

    it('waits for the fetch\'s own first reply before cancelling, so a queued run cancels no other', async () => {
      const controller = new AbortController();
      let reply = () => {};
      let cancel = () => {};
      window.pwaWarmCacheCancel = vi.fn(() => cancel());
      window.pwaWarmCache.mockImplementationOnce(
        (urls, opts) =>
          new Promise((resolve) => {
            cancel = () => resolve({ ok: 0, failed: 0, bytes: 0, cancelled: true });
            reply = () => opts.onProgress(0, urls.length, 0, 0);
            queueMicrotask(() => controller.abort());
          }),
      );

      const syncing = window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);
      await vi.waitFor(() => expect(controller.signal.aborted).toBe(true));
      await new Promise((resolve) => setTimeout(resolve, 0));
      expect(window.pwaWarmCacheCancel).not.toHaveBeenCalled();
      reply();
      const result = await syncing;

      expect(window.pwaWarmCacheCancel).toHaveBeenCalledTimes(1);
      expect(result.steps).toEqual([expect.objectContaining({ step: 'content', reason: 'interrupted' })]);
    });

    it('while the content plan is read stamps nothing and keeps the content answer', async () => {
      const at = '2026-01-01T00:00:00.000Z';
      await seedArea({ verified: { at: at, map: 'yes', content: 'yes', principal: '' } });
      const before = await storedArea();
      const controller = new AbortController();
      const previousAnswer = areaContentAnswer;
      // The endpoint is cut off by the stop, so the plan comes back short.
      areaContentAnswer = () => {
        controller.abort();
        return null;
      };
      try {
        const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

        expect(result.steps).toEqual([expect.objectContaining({ step: 'content', reason: 'interrupted' })]);
        expect(result.cancelled).toBe(true);
        const after = await storedArea();
        expect(after.contentIncomplete).toBe(before.contentIncomplete);
        expect(after.contentAt).toBe(before.contentAt);
        expect(after.verified).toMatchObject({ at: at, content: 'yes' });
      } finally {
        areaContentAnswer = previousAnswer;
      }
    });

    it('before the sync begins fetches nothing and stamps nothing', async () => {
      const controller = new AbortController();
      controller.abort();

      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID, undefined, controller.signal);

      expect(result).toMatchObject({ cancelled: true, steps: [] });
      expect(window.pwaWarmCache).not.toHaveBeenCalled();
      expect((await storedArea()).verified).toBeUndefined();
    });
  });
});

// SNOW-1487: the inventory's sizes, measured from the bucket by URL class,
// and the Swiss map line, read by the rule Sync adds it by.
describe('what the inventory measures (SNOW-1487)', () => {
  /** A bucket whose entries carry the given lengths, or a body to read. */
  function bucketOf(entries) {
    const real = window.caches.open;
    window.caches.open = vi.fn(async () => ({
      keys: async () => Object.keys(entries).map((url) => ({ url })),
      match: async (request) => {
        const size = entries[request.url];
        return {
          headers: { get: () => (size.length ? String(size.length) : null) },
          clone: () => ({ blob: async () => ({ size: size.body || 0 }) }),
        };
      },
    }));
    return () => {
      window.caches.open = real;
    };
  }

  it('splits the bucket into map and terrain by URL class, reading a body with no length', async () => {
    terrainData(true);
    const record = await storedArea();
    const terrain = window.pwaBasemapDownloads.areaTerrainClassTileUrls({ ...record, terrain: true });
    const entries = { [STYLE_URL]: { length: 1000 }, [TEMPLATE.replace('{z}/{x}/{y}', '10/1/1')]: { body: 3000 } };
    for (const url of terrain) entries[url] = { length: 10 };
    const restore = bucketOf(entries);
    try {
      const measured = await window.pwaBasemapDownloads.measureAreaInventory('custom-measure', {
        ...record,
        terrain: true,
      });
      expect(measured).toEqual({ mapBytes: 4000, terrainBytes: 10 * terrain.length, terrainHeld: true });
    } finally {
      restore();
    }
  });

  it('reads a bounded sample of bodies on a large bucket with no lengths', async () => {
    const record = await storedArea();
    const entries = {};
    for (let i = 0; i < 1000; i += 1) entries[TEMPLATE.replace('{z}/{x}/{y}', `14/${i}/1`)] = { body: 50 };
    const real = window.caches.open;
    const reads = vi.fn(async () => ({ size: 50 }));
    window.caches.open = vi.fn(async () => ({
      keys: async () => Object.keys(entries).map((url) => ({ url })),
      match: async () => ({ headers: { get: () => null }, clone: () => ({ blob: reads }) }),
    }));
    try {
      const measured = await window.pwaBasemapDownloads.measureAreaInventory('custom-large', record);
      expect(reads.mock.calls.length).toBeLessThanOrEqual(200);
      expect(measured.mapBytes).toBe(50 * 1000);
    } finally {
      window.caches.open = real;
    }
  });

  it('caches no measurement that a sync wrote into the bucket under', async () => {
    terrainData(true);
    await seedArea({ terrain: true });
    const record = await storedArea();
    // The measurement reads the bucket's keys as they were before the
    // sync, and settles after it.
    const realOpen = cachesStub.open.getMockImplementation();
    let readKeys = () => {};
    cachesStub.open.mockImplementationOnce(async (name) => {
      const cache = await realOpen(name);
      const snapshot = await cache.keys();
      return { ...cache, keys: () => new Promise((resolve) => (readKeys = () => resolve(snapshot))) };
    });
    const measuring = window.pwaBasemapDownloads.measureAreaInventory(AREA_ID, record);
    await vi.waitFor(() => expect(cachesStub.open).toHaveBeenCalled());

    await window.pwaBasemapDownloads.syncArea(AREA_ID);
    expect(warmedUrls(0).some(isClassTile)).toBe(true);
    readKeys();
    expect((await measuring).terrainHeld).toBe(false);

    const after = await window.pwaBasemapDownloads.measureAreaInventory(AREA_ID, record);
    expect(after.terrainHeld).toBe(true);
  });

  it('caches no measurement taken while a sync writes into the bucket', async () => {
    terrainData(true);
    await seedArea({ terrain: true });
    const record = await storedArea();
    const bucket = cachesStub.openBucket(PINNED_PREFIX + AREA_ID);
    /** @type {Array<function(): void>} */
    const releases = [];
    const realWarm = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(
      (urls) =>
        new Promise((resolve) => {
          releases.push(() => {
            urls.forEach((url) => bucket.add(url));
            resolve({ ok: urls.length, failed: 0, bytes: 0, cancelled: false });
          });
        }),
    );
    try {
      const syncing = window.pwaBasemapDownloads.syncArea(AREA_ID);
      await vi.waitFor(() => expect(releases.length).toBe(1));
      releases[0]();
      // The content stage, the last write: measured while it runs, the
      // terrain the first write added is there, and the content is not.
      await vi.waitFor(() => expect(releases.length).toBe(2));
      bucket.delete(warmedUrls(0).find(isClassTile));
      expect((await window.pwaBasemapDownloads.measureAreaInventory(AREA_ID, record)).terrainHeld).toBe(false);
      bucket.add(warmedUrls(0).find(isClassTile));
      releases[1]();
      await syncing;

      expect((await window.pwaBasemapDownloads.measureAreaInventory(AREA_ID, record)).terrainHeld).toBe(true);
    } finally {
      window.pwaWarmCache.mockImplementation(realWarm);
    }
  });

  it('says the terrain is not all there when one tile is missing', async () => {
    terrainData(true);
    const record = await storedArea();
    const terrain = window.pwaBasemapDownloads.areaTerrainClassTileUrls({ ...record, terrain: true });
    const entries = {};
    for (const url of terrain.slice(1)) entries[url] = { length: 10 };
    const restore = bucketOf(entries);
    try {
      const measured = await window.pwaBasemapDownloads.measureAreaInventory('custom-short', {
        ...record,
        terrain: true,
      });
      expect(measured.terrainHeld).toBe(false);
    } finally {
      restore();
    }
  });

  it('says a Swiss area on another map is still to gain the Swiss map', async () => {
    const li = document.createElement('li');
    li.id = 'swiss-row';
    li.innerHTML = `<button type="button" class="basemap-menu-item"
      data-basemap-key="swisstopo_winter" data-basemap-url="${SWISS_STYLE_URL}"
      data-basemap-countries="ch" aria-checked="false">Swisstopo (CH)</button>`;
    document.getElementById('basemap-menu').appendChild(li);
    try {
      expect(window.pwaBasemapDownloads.swissMapMissing(await storedArea())).toBe(true);
      await seedArea({ bbox: [6.82, 45.87, 6.92, 45.97] });
      expect(window.pwaBasemapDownloads.swissMapMissing(await storedArea())).toBe(false);
      expect(window.pwaBasemapDownloads.swissMapMissing(null)).toBe(false);
    } finally {
      li.remove();
    }
  });
});

// SNOW-1583 review: a sync clears a part's old failures only on evidence —
// a top-up it ran, a tile grid it read — and counts each url to the part
// its download counted it to.
describe('what a sync may clear (SNOW-1583 review)', () => {
  const SWISS_DEPS = [SWISS_STYLE_URL, SWISS_TILEJSON_URL];

  /** Every Swisstopo tile the seeded area's ground implies. */
  function swissTileUrls() {
    const core = window.pwaBasemapDownloadCore;
    return core.rangesToTileURLs([SWISS_TILES], core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14));
  }

  /** An basemap.at (AT) area that also holds the Swisstopo map, as a download saves it. */
  const BOTH_MAPS = () => ({
    basemaps: [
      { key: 'basemap_at', template: TEMPLATE, deps: DEPS },
      { key: 'swisstopo_winter', template: [SWISS_TILES], deps: SWISS_DEPS },
    ],
  });

  it('fetches a region feed a download could not, before it clears the boundaries', async () => {
    await seedArea({
      outcome: 'usable',
      parts: { map: { ok: 4, failed: 0 }, boundaries: { ok: 2, failed: 1 } },
      retryable: true,
    });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const fetched = window.pwaWarmCache.mock.calls.flatMap((call) => call[0]);
    expect(fetched.some((url) => url.startsWith('/api/regions.geojson?country='))).toBe(true);
    const record = await storedArea();
    expect(record.parts.boundaries.failed).toBe(0);
  });

  it("splits an area's documents into the map's and the Swiss map's", () => {
    const record = { ...BOTH_MAPS(), basemapKey: 'basemap_at' };

    const split = window.pwaBasemapDownloads.areaRenderDependencyParts(record);

    expect(split.map).toEqual(expect.arrayContaining(DEPS));
    expect(split.swiss).toEqual(SWISS_DEPS);
    // One map alone is the map, whichever it is.
    const alone = window.pwaBasemapDownloads.areaRenderDependencyParts({
      basemaps: [{ key: 'swisstopo_winter', template: [SWISS_TILES], deps: SWISS_DEPS }],
    });
    expect(alone.swiss).toEqual([]);
    expect(alone.map).toEqual(SWISS_DEPS);
  });

  it('keeps a base-layer failure when the top-up could not be planned', async () => {
    // Another map is on screen: this page cannot plan the record's base
    // layer, so what the download's top-up left still stands.
    await seedArea({
      basemapKey: 'swisstopo_winter',
      outcome: 'unusable',
      parts: { map: { ok: 4, failed: 0 }, base: { ok: 1, failed: 1 } },
      retryable: true,
    });

    const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.parts.base).toEqual({ ok: 1, failed: 1 });
    expect(record.outcome).toBe('unusable');
    expect(result.outcome).toBe('unusable');
    expect(record.retryable).toBe(true);
  });

  it('clears it once a top-up on that map lands whole', async () => {
    await seedArea({
      outcome: 'unusable',
      parts: { map: { ok: 4, failed: 0 }, base: { ok: 1, failed: 1 } },
      retryable: true,
    });
    // The extent the base layer is planned over; the stub has none.
    const map = new globalThis.maplibregl.Map();
    map.getMaxBounds = () => ({ toArray: () => [[5, 45], [10, 48]] });
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      delete map.getMaxBounds;
    }

    expect(window.pwaWarmCache.mock.calls.some((call) => call[1].areaId.startsWith('base-'))).toBe(true);
    const record = await storedArea();
    expect(record.parts.base.failed).toBe(0);
    expect(record.outcome).toBe('complete');
  });

  it('leaves the map counts alone when the grid cannot be read', async () => {
    await seedArea({ outcome: 'unusable', parts: { map: { ok: 3, failed: 1 } }, retryable: true });
    tilesHeld.mockReturnValue(null);

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.parts.map).toEqual({ ok: 3, failed: 1 });
    expect(record.outcome).toBe('unusable');
  });

  it('reads a map that no run counted, and whose grid reads whole, as on the device', async () => {
    // A record whose first download landed nothing it could count, and
    // whose tiles came by later: the grid is the evidence.
    await seedArea({ outcome: 'unusable', parts: { map: { ok: 0, failed: 2 } }, retryable: true });

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const record = await storedArea();
    expect(record.parts.map.failed).toBe(0);
    expect(record.parts.map.ok).toBeGreaterThan(0);
    expect(record.outcome).toBe('complete');
  });

  it('counts a Swisstopo tile a sync could not mend to the Swiss map, not the map', async () => {
    const swiss = swissTileUrls();
    holdDependencies([...DEPS, ...SWISS_DEPS, ...swiss.slice(1)]);
    await seedArea({
      ...BOTH_MAPS(),
      outcome: 'complete',
      parts: { map: { ok: 4, failed: 0 }, swiss: { ok: swiss.length, failed: 0 } },
    });
    // Short before the mend, short after it.
    tilesHeld.mockReturnValue(false);
    const worker = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(async (urls) => {
      const failures = urls.filter((url) => swiss.includes(url)).map((url) => ({ url, status: 503 }));
      return { ok: urls.length - failures.length, failed: failures.length, bytes: 0, failures, cancelled: false };
    });
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }

    const record = await storedArea();
    expect(record.parts.swiss.failed).toBeGreaterThan(0);
    expect(record.parts.map.failed).toBe(0);
    expect(record.outcome).toBe('usable');
  });

  it('counts a Swiss grid still short after the mend to the Swiss map', async () => {
    const swiss = swissTileUrls();
    const core = window.pwaBasemapDownloadCore;
    const own = core.rangesToTileURLs(TEMPLATE, core.buildBlob([7.0, 46.0, 7.2, 46.2], 10, 14));
    // The area's own map whole; one Swisstopo tile short.
    holdDependencies([...DEPS, ...SWISS_DEPS, ...own, ...swiss.slice(1)]);
    await seedArea({ ...BOTH_MAPS(), outcome: 'complete', parts: { map: { ok: 4, failed: 0 } } });
    // The mend reports success, and the grid still reads short.
    tilesHeld.mockReturnValue(false);
    const worker = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(async (urls) => ({ ok: urls.length, failed: 0, bytes: 0, cancelled: false }));
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }

    const record = await storedArea();
    expect(record.parts.swiss.failed).toBe(1);
    expect(record.parts.map.failed).toBe(0);
    expect(record.outcome).toBe('usable');
  });

  it('keeps a Swiss failure when the Swiss tiles could not be read', async () => {
    await seedArea({
      ...BOTH_MAPS(),
      outcome: 'usable',
      parts: { map: { ok: 4, failed: 0 }, swiss: { ok: 10, failed: 5 } },
      retryable: true,
    });
    holdDependencies([...DEPS, ...SWISS_DEPS]);
    tilesHeld.mockReturnValue(null);

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect((await storedArea()).parts.swiss).toEqual({ ok: 10, failed: 5 });
  });
});

// SNOW-1473: a Winter area past the Swiss border saves the map that draws
// there — the OSM tiles, our relief and contour tiles — and its overview
// below z10. Sync adds the part to an area saved before the ticket, mends
// one from what it stored, and tops the overview up from the record
// whichever map is on screen (the fixture shows basemap.at).
describe('the Winter map past the border (SNOW-1473)', () => {
  const OSM_STYLE = 'https://osm.example.invalid/styles/liberty';
  const OSM_TILEJSON = 'https://osm.example.invalid/planet';
  const osmTemplate = (build) => `https://osm.example.invalid/planet/${build}/{z}/{x}/{y}.pbf`;
  const DEM = 'https://dem.example.invalid/dem/{z}/{x}/{y}.png';
  const AWS = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png';
  const CHAMONIX = [6.86, 45.91, 6.88, 45.93];
  const OVERVIEW_BUCKET = `${PINNED_PREFIX}base-swisstopo_winter-beyond`;
  let build = 'build-a';
  let real;

  /** A stored part past the border, as a download writes it. */
  const storedPart = (extra) => ({
    osm: { template: osmTemplate('build-a'), deps: [OSM_STYLE, OSM_TILEJSON] },
    relief: { primary: DEM, fallback: AWS, fallbackCells: [] },
    contours: true,
    overview: { osmBand: [0, 7], reliefBand: [6, 7] },
    ...(extra || {}),
  });

  /** A Winter custom area past the border, with or without its part. */
  const winterArea = (beyond) => ({
    bbox: CHAMONIX,
    basemapKey: 'swisstopo_winter',
    template: [SWISS_TILES],
    deps: DEPS,
    basemaps: [
      { key: 'swisstopo_winter', template: [SWISS_TILES], deps: DEPS, ...(beyond ? { beyond } : {}) },
    ],
  });

  /** Every url the stored part implies over the seeded ground. */
  function expectedUrls(part) {
    const core = window.pwaBasemapDownloadCore;
    return core.beyondExpectedUrls(
      part,
      core.buildBlob(CHAMONIX, 10, 14),
      window.pwaSwisstopoExtent.EXTENT,
      core.BEYOND_GATE,
    );
  }

  beforeEach(() => {
    const mapEl = document.getElementById('map');
    mapEl.dataset.osmStyleUrl = OSM_STYLE;
    mapEl.dataset.demTileUrl = DEM;
    mapEl.dataset.contourWorkerUrl = '/static/js/contour_worker.js';
    build = 'build-a';
    real = window.fetch.getMockImplementation();
    window.fetch.mockImplementation((url) => {
      const href = String(url);
      if (href === OSM_STYLE) {
        return Promise.resolve({
          ok: true,
          json: async () => ({ sources: { openmaptiles: { type: 'vector', url: OSM_TILEJSON } } }),
        });
      }
      if (href === OSM_TILEJSON) {
        return Promise.resolve({ ok: true, json: async () => ({ tiles: [osmTemplate(build)] }) });
      }
      return real(url);
    });
  });

  afterEach(() => {
    const mapEl = document.getElementById('map');
    delete mapEl.dataset.osmStyleUrl;
    delete mapEl.dataset.demTileUrl;
    delete mapEl.dataset.contourWorkerUrl;
    window.fetch.mockImplementation(real);
  });

  it('reads a Winter area past the border saved without the part as missing it', async () => {
    const bridge = window.pwaBasemapDownloads;
    expect(bridge.beyondMapMissing({ ...winterArea(null), id: AREA_ID })).toBe(true);
    expect(bridge.beyondMapMissing({ ...winterArea(storedPart()), id: AREA_ID })).toBe(false);
    // Beside IGN, the Winter map never drew the foreign half.
    const beside = winterArea(null);
    beside.basemaps.push({ key: 'ign_plan', template: [['https://ign/{z}/{x}/{y}']], deps: [] });
    expect(bridge.beyondMapMissing(beside)).toBe(false);
    // Inside Switzerland there is nothing past the border.
    expect(bridge.beyondMapMissing({ ...winterArea(null), bbox: [7.0, 46.0, 7.2, 46.2] })).toBe(false);
  });

  it('leaves a fresh download made with another map on screen whole, and Sync adds nothing past the border', async () => {
    // With the flag on and OpenFreeMap on screen, a download across the
    // border saves Swisstopo and OpenFreeMap, and no part: none applied.
    const fresh = winterArea(null);
    fresh.bbox = [6.95, 46.0, 7.05, 46.06];
    fresh.basemaps[0].beyondChecked = { flag: true, active: 'openfreemap_liberty' };
    fresh.basemaps.push({ key: 'openfreemap_liberty', template: [['https://ofm/{z}/{x}/{y}.pbf']], deps: [] });
    const bridge = window.pwaBasemapDownloads;
    expect(bridge.beyondMapMissing(fresh)).toBe(false);
    expect(bridge.beyondMissing(fresh, new Set())).toBe(false);

    await seedArea(fresh);
    await bridge.syncArea(AREA_ID);

    for (const [urls, opts] of window.pwaWarmCache.mock.calls) {
      expect(opts.areaId).not.toBe('base-swisstopo_winter-beyond');
      expect(urls.some((url) => url.includes('osm.example.invalid') || url.includes('dem.example.invalid'))).toBe(
        false,
      );
    }
    expect((await storedArea()).basemaps[0].beyond).toBeUndefined();
  });

  it('adds Swisstopo to an old OpenFreeMap download across the border, and nothing past it', async () => {
    const old = {
      bbox: [6.95, 46.0, 7.05, 46.06],
      basemapKey: 'openfreemap_liberty',
      template: [['https://ofm/{z}/{x}/{y}.pbf']],
      deps: [],
    };
    await seedArea(old);
    // Swisstopo on the picker, as /map/ offers it.
    const li = document.createElement('li');
    li.innerHTML = `<button type="button" class="basemap-menu-item"
      data-basemap-key="swisstopo_winter" data-basemap-url="${SWISS_STYLE_URL}"
      data-basemap-countries="ch" aria-checked="false">Swisstopo (CH)</button>`;
    document.getElementById('basemap-menu').appendChild(li);
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      li.remove();
    }

    const record = await storedArea();
    const [winter] = window.pwaBasemapDownloadCore.recordBasemaps(record);
    expect(winter.key).toBe('swisstopo_winter');
    expect(winter.beyondChecked).toEqual({ flag: true, active: 'openfreemap_liberty' });
    expect(winter.beyond).toBeUndefined();
    expect(window.pwaBasemapDownloads.beyondMapMissing(record)).toBe(false);
  });

  it('reads a stamped record by what its run knew', () => {
    const bridge = window.pwaBasemapDownloads;
    const stamped = (stamp) => {
      const area = { ...winterArea(null), id: AREA_ID };
      area.basemaps[0].beyondChecked = stamp;
      return area;
    };
    // Flag on and Winter on screen, yet no part: it did not apply.
    expect(bridge.beyondMapMissing(stamped({ flag: true, active: 'swisstopo_winter' }))).toBe(false);
    // Flag off with Winter on screen: today's run would have saved it.
    expect(bridge.beyondMapMissing(stamped({ flag: false, active: 'swisstopo_winter' }))).toBe(true);
    // Flag off with another map on screen: never the Winter map's to draw.
    expect(bridge.beyondMapMissing(stamped({ flag: false, active: 'openfreemap_liberty' }))).toBe(false);
    // Unstamped, saved before the part existed: missing until a Sync.
    expect(bridge.beyondMapMissing({ ...winterArea(null), id: AREA_ID })).toBe(true);
  });

  it('adds the part to an area saved without it, and records it with the cells that fell back', async () => {
    await seedArea(winterArea(null));
    const worker = window.pwaWarmCache.getMockImplementation();
    let fell = '';
    window.pwaWarmCache.mockImplementation(async (urls, options) => {
      const answer = await worker(urls, options);
      const relief = urls.find((url) => options.fallbacks && options.fallbacks[url]);
      if (relief && !fell) fell = relief;
      return relief ? { ...answer, fellBack: [relief] } : answer;
    });
    try {
      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.tiles).toBe('ok');
      const [urls, opts] = window.pwaWarmCache.mock.calls[0];
      expect(urls).toEqual(expect.arrayContaining([OSM_STYLE, OSM_TILEJSON]));
      expect(urls.some((url) => url.startsWith('https://osm.example.invalid/planet/build-a/'))).toBe(true);
      expect(urls.some((url) => url.startsWith('https://dem.example.invalid/dem/'))).toBe(true);
      expect(urls.some((url) => url.includes('amazonaws'))).toBe(false);
      expect(Object.values(opts.fallbacks).every((url) => url.startsWith('https://s3.amazonaws.com/'))).toBe(true);
      expect(opts.storeEmpty.length).toBeGreaterThan(0);
      const record = await storedArea();
      const [winter] = record.basemaps;
      expect(winter.beyond.osm).toEqual({ template: osmTemplate('build-a'), deps: [OSM_STYLE, OSM_TILEJSON] });
      expect(winter.beyond.relief.primary).toBe(DEM);
      expect(winter.beyond.relief.fallbackCells).toEqual([fell.split('/dem/')[1].replace('.png', '')]);
      expect(winter.beyond.contours).toBe(true);
      expect(window.pwaBasemapDownloads.beyondMapMissing(record)).toBe(false);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }
  });

  it('tops the overview up from the record with another map on screen, and it is then whole', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    const bridge = window.pwaBasemapDownloads;
    const record = await storedArea();
    expect(bridge.beyondMissing(record, await bridge.pinnedCacheUrls())).toBe(true);

    await bridge.syncArea(AREA_ID);

    const overview = window.pwaWarmCache.mock.calls.find(
      ([, opts]) => opts.areaId === 'base-swisstopo_winter-beyond',
    );
    expect(overview).toBeTruthy();
    const [urls, opts] = overview;
    expect(urls.some((url) => url.startsWith('https://osm.example.invalid/planet/build-a/0/'))).toBe(true);
    expect(urls.some((url) => url.startsWith('https://dem.example.invalid/dem/7/'))).toBe(true);
    expect(Object.keys(opts.fallbacks).length).toBeGreaterThan(0);
    expect(opts.glyphPrefix).toBeUndefined();
    expect(cachesStub.openBucket(OVERVIEW_BUCKET).size).toBe(urls.length);
    expect(bridge.beyondMissing(await storedArea(), await bridge.pinnedCacheUrls())).toBe(false);
    // The on-screen map's own base layer is planned as before: none of the
    // overview's tiles go into it, and no base bucket is thrown away as stale.
    for (const [warmed, warmOpts] of window.pwaWarmCache.mock.calls) {
      if (warmOpts.areaId === 'base-swisstopo_winter-beyond' || !String(warmOpts.areaId).startsWith('base-')) continue;
      expect(warmed.some((url) => url.includes('osm.example.invalid') || url.includes('dem.example.invalid'))).toBe(
        false,
      );
    }
    expect(window.caches.delete.mock.calls.filter(([name]) => String(name).includes('base-'))).toEqual([]);
  });

  it('reads a stored part red on the sheet once one of its tiles is gone', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    const bridge = window.pwaBasemapDownloads;
    await bridge.syncArea(AREA_ID);
    expect(bridge.beyondMissing(await storedArea(), await bridge.pinnedCacheUrls())).toBe(false);

    // One OSM tile of the area's own band leaves the bucket.
    const gone = expectedUrls(part).find((url) => url.startsWith('https://osm.example.invalid/planet/build-a/12/'));
    expect(gone).toBeTruthy();
    cachesStub.openBucket(PINNED_PREFIX + AREA_ID).delete(gone);
    expect(bridge.beyondMissing(await storedArea(), await bridge.pinnedCacheUrls())).toBe(true);
  });

  it('keeps the documents that planned the tiles when the warm reads a newer build', async () => {
    await seedArea(winterArea(null));
    const worker = window.pwaWarmCache.getMockImplementation();
    // OpenFreeMap rotates its build while the repair runs.
    window.pwaWarmCache.mockImplementation(async (urls, options) => {
      build = 'build-b';
      return worker(urls, options);
    });
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }

    const record = await storedArea();
    expect(record.basemaps[0].beyond.osm.template).toBe(osmTemplate('build-a'));
    const opened = await Promise.all(cachesStub.open.mock.results.map((result) => result.value));
    const puts = cachesStub.open.mock.calls
      .map(([name], index) => [name, opened[index]])
      .filter(([name]) => name === PINNED_PREFIX + AREA_ID)
      .flatMap(([, cache]) => cache.put.mock.calls)
      .filter(([url]) => url === OSM_TILEJSON);
    expect(puts.length).toBeGreaterThan(0);
    const [, response] = puts[puts.length - 1];
    expect(await response.json()).toEqual({ tiles: [osmTemplate('build-a')] });
  });

  /** The overview's base-layer record, or undefined. */
  const overviewRecord = () =>
    (window.pwaDb.rows.get('basemap.baseLayers') || []).find((entry) => entry.basemapKey === 'swisstopo_winter-beyond');

  it.each([
    ['cancelled', (urls) => ({ ok: urls.length - 1, failed: 0, bytes: 1024, cancelled: true })],
    ['short', (urls) => ({ ok: urls.length - 1, failed: 0, bytes: 1024 })],
  ])('never marks a %s overview top-up complete', async (_label, answer) => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    const worker = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(async (urls, opts) =>
      opts.areaId === 'base-swisstopo_winter-beyond' ? answer(urls) : worker(urls, opts),
    );
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }

    expect(overviewRecord()).toBeTruthy();
    expect(overviewRecord().complete).toBe(false);
    expect(window.pwaBasemapDownloads.beyondOverviewMb()).toBe(19);
  });

  it('marks the overview complete once a top-up finds nothing missing', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    const core = window.pwaBasemapDownloadCore;
    const plan = core.beyondOverviewPlan(part, core.BEYOND_GATE, window.pwaSwisstopoExtent.EXTENT);
    const bucket = cachesStub.openBucket(OVERVIEW_BUCKET);
    for (const url of [...plan.deps, ...plan.osm, ...plan.relief.map((entry) => entry.url)]) bucket.add(url);
    window.pwaDb.rows.set('basemap.baseLayers', [
      { basemapKey: 'swisstopo_winter-beyond', band: [0, 7], bytes: 1, savedAt: '', complete: false },
    ]);

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    expect(window.pwaWarmCache.mock.calls.some(([, opts]) => opts.areaId === 'base-swisstopo_winter-beyond')).toBe(
      false,
    );
    expect(overviewRecord().complete).toBe(true);
    expect(window.pwaBasemapDownloads.beyondOverviewMb()).toBe(0);
  });

  it('logs the overview top-ups of a sync as one base-layer stage', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    const staged = [];
    // Every other member of the log answers nothing: only the stages matter.
    const stage = (areaId, name, fields) => {
      staged.push([name, fields]);
      return Promise.resolve();
    };
    window.pwaDownloadRunLog = new Proxy({}, { get: (_t, key) => (key === 'stage' ? stage : () => undefined) });
    try {
      await window.pwaBasemapDownloads.syncArea(AREA_ID);
    } finally {
      delete window.pwaDownloadRunLog;
    }

    const base = staged.filter(([name]) => name === 'base-layer');
    expect(base).toHaveLength(1);
    const overview = window.pwaWarmCache.mock.calls
      .filter(([, opts]) => String(opts.areaId).startsWith('base-'))
      .reduce((sum, [urls]) => sum + urls.length, 0);
    expect(base[0][1].planned).toBe(overview);
  });

  it('fetches nothing past the border for a whole area, beyond its overview', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const area = window.pwaWarmCache.mock.calls.filter(([, opts]) => opts.areaId === AREA_ID);
    // Only the content: no OSM, relief or contour tile into the area.
    for (const [urls] of area) {
      expect(urls.some((url) => url.includes('osm.example.invalid') || url.includes('dem.example.invalid'))).toBe(
        false,
      );
    }
  });

  it("moves to today's OSM template once its tiles landed, and keeps the relief it holds", async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    build = 'build-b';

    await window.pwaBasemapDownloads.syncArea(AREA_ID);

    const [urls] = window.pwaWarmCache.mock.calls[0];
    expect(urls.length).toBeGreaterThan(0);
    expect(urls.every((url) => url.startsWith('https://osm.example.invalid/planet/build-b/'))).toBe(true);
    const [winter] = (await storedArea()).basemaps;
    expect(winter.beyond.osm.template).toBe(osmTemplate('build-b'));
  });

  it('keeps the stored template when the OSM tiles under the new one fail', async () => {
    const part = storedPart();
    await seedArea(winterArea(part));
    holdDependencies([...DEPS, ...expectedUrls(part)]);
    build = 'build-b';
    const worker = window.pwaWarmCache.getMockImplementation();
    window.pwaWarmCache.mockImplementation(async (urls, options) =>
      urls.some((url) => url.includes('/build-b/'))
        ? { ok: 0, failed: urls.length, bytes: 0, cancelled: false }
        : worker(urls, options),
    );
    try {
      const result = await window.pwaBasemapDownloads.syncArea(AREA_ID);

      expect(result.steps).toEqual(expect.arrayContaining([expect.objectContaining({ step: 'basemap' })]));
      const [winter] = (await storedArea()).basemaps;
      expect(winter.beyond.osm.template).toBe(osmTemplate('build-a'));
      expect((await storedArea()).parts.map.failed).toBeGreaterThan(0);
    } finally {
      window.pwaWarmCache.mockImplementation(worker);
    }
  });
});
