/*
 * tests/js/test_map_problem_terrain_bridge.js — window.pwaBulletinTerrain
 * and the layers menu's "Highlight problem terrain" row (SNOW-1769; "Sync with
 * map terrain" from SNOW-1377, its own row since 2026-10-23).
 *
 * SNOW-1377 made the layer on by default for everyone and gave Steep
 * terrain precedence over it. What is pinned, because each is the way this
 * goes wrong:
 *   - a device that never touched the switch gets the layer on; one that
 *     switched it off keeps it off;
 *   - while Steep terrain (the terrain filter) is on, the bulletin's raster
 *     is hidden WITHOUT the stored switch being rewritten, so turning Steep
 *     terrain off brings it back;
 *   - it highlights the bulletin (SNOW-1769): bulletins off takes it off,
 *     disables its row and writes nothing, and bulletins back on restores
 *     the reader's last choice; the opacity step never moves its strength;
 *   - switching "Highlight problem terrain" on turns Steep terrain off — but
 *     not with the map_modes flag (SNOW-1421), where a Steep terrain
 *     setting is never written from it, and the row carries a z11 zoom
 *     gate;
 *   - with the flag (SNOW-1586) the map is always the terrain: problem
 *     terrain draws WITH Steep terrain on, and its raster sits above the
 *     terrain filter's whichever order the two install in, at boot and
 *     after a style reload;
 *   - a device that left the filter on in the retired "By bulletin" colour
 *     comes back with problem terrain on and the filter off, its own
 *     settings kept, and the carry-over runs once.
 *
 * Each case boots the bundle afresh from its own stored state. The MapLibre
 * stub has addProtocol, a regions source and a z12 camera, so the layer is
 * installed and the day's one region is painted, and it records layouts and
 * feature state for the assertions.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const FILTER_SWITCH_KEY = 'snowdesk.map.overlay.terrain_filter';
const FILTER_KEY = 'snowdesk.map.terrain_filter';
const SWITCH_KEY = 'snowdesk.map.overlay.problem_terrain';
const TILE_URL = 'https://tiles.example.invalid/terrain-class/v1/{z}/{x}/{y}.png';
const DAY = '2026-03-15';
const RASTER = 'bulletin-terrain-raster';
const BULLETINS_KEY = 'snowdesk.map.overlay.bulletins';
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [{
    type: 'Feature',
    properties: { id: 'CH-4115', name: 'CH-4115', covered: true },
    geometry: { type: 'Polygon', coordinates: [[[7, 46], [7, 47], [8, 47], [7, 46]]] },
  }],
};
// The day's one region, painted by a bulletin that describes no ground.
const PROBLEM_TERRAIN = { date: DAY, bulletins: { b1: [] }, regions: { 'CH-4115': 'b1' } };

/** The day's payload the feed answers with; a case may set it before booting. */
let dayPayload = PROBLEM_TERRAIN;

/** The protocol handlers map.js registers, and the layer's last tile URL. */
const protocols = {};
let tileUrl = '';

/** The stub camera's zoom; z12 unless a case sets it before booting. */
let cameraZoom = 12;

/**
 * MapLibre stub recording layouts and feature state, with the sources the
 * layer reads and a camera at `cameraZoom`.
 *
 * @returns {object} The stub map.
 */
function stubMapLibre(basemap = []) {
  const handlers = {};
  const layers = new Map();
  const layouts = new Map();
  const sources = new Map();
  const featureState = new Map();
  const paints = [];
  // The draw order, bottom first, as MapLibre keeps it: `beforeId` inserts
  // under that layer, and moveLayer moves one under another (or to the top).
  const order = [];
  const place = (id, beforeId) => {
    const at = order.indexOf(id);
    if (at !== -1) order.splice(at, 1);
    const before = beforeId ? order.indexOf(beforeId) : -1;
    if (before === -1) order.push(id);
    else order.splice(before, 0, id);
  };
  for (const layer of basemap) {
    layers.set(layer.id, layer);
    order.push(layer.id);
  }
  const map = {
    on: (ev, a, b) => { (handlers[ev] ||= []).push(typeof a === 'function' ? a : b); },
    once: (ev, cb) => { (handlers[ev] ||= []).push(cb); },
    off: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (layers.has(id) ? { id } : null),
    layerDef: (id) => layers.get(id) || null,
    getFilter: () => null,
    getLayoutProperty: (id, prop) => (layouts.get(id) || {})[prop],
    getPaintProperty: () => undefined,
    getFeatureState: (target) => featureState.get(target.id) || {},
    isSourceLoaded: () => true,
    // Only the two sources this layer reads: every other overlay stays
    // uninstalled, as in the sibling bridge suites.
    getSource: (id) => sources.get(id) || null,
    addSource: (id) => {
      if (id === 'regions' || id === 'bulletin-terrain') {
        sources.set(id, { setData: () => {}, setTiles: ([url]) => { tileUrl = url; } });
      }
    },
    addLayer: (def, beforeId) => {
      layers.set(def.id, def);
      layouts.set(def.id, { ...(def.layout || {}) });
      place(def.id, beforeId);
    },
    removeLayer: (id) => {
      layers.delete(id);
      layouts.delete(id);
      if (order.includes(id)) order.splice(order.indexOf(id), 1);
    },
    moveLayer: (id, beforeId) => { if (layers.has(id)) place(id, beforeId); },
    getLayersOrder: () => [...order],
    /** Empty the style, as setStyle does, keeping the handlers. */
    wipeStyle: () => {
      layers.clear();
      layouts.clear();
      sources.clear();
      order.length = 0;
    },
    removeSource: (id) => { sources.delete(id); },
    setLayoutProperty: (id, prop, value) => {
      const layout = layouts.get(id) || {};
      layout[prop] = value;
      layouts.set(id, layout);
    },
    setPaintProperty: (id, prop, value) => { paints.push([id, prop, value]); },
    paints,
    setFilter: () => {},
    setFeatureState: (target, state) => {
      if (target.source !== 'regions') return;
      featureState.set(target.id, { ...(featureState.get(target.id) || {}), ...state });
    },
    removeFeatureState: () => {},
    setStyle: () => {},
    isStyleLoaded: () => true,
    getStyle: () => ({ layers: basemap, sources: { base: { type: 'vector' }, routes: { type: 'geojson' } } }),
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
    getZoom: () => cameraZoom,
    getCenter: () => ({ lng: 7.5, lat: 46.5 }),
    getBounds: () => ({
      getWest: () => 7, getSouth: () => 46, getEast: () => 8, getNorth: () => 47,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 7.5, lat: 46.5 }),
    queryRenderedFeatures: () => [],
    resize: () => {},
    handlers,
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      return { setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }), remove: () => {} };
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
    addProtocol: (name, handler) => { protocols[name] = handler; },
  };
  return map;
}

/**
 * The DOM map.js's boot reads, carrying the two rows under test.
 *
 * @param {boolean} [modes] Render the map_modes flag's attribute.
 * @param {string} [msaUrl] The 40 m tiles' template, where it is set.
 */
function buildFixture(modes = false, msaUrl = '') {
  document.body.innerHTML = `
    <div id="map"
         data-map-modes-enabled="${modes ? 'true' : 'false'}"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
         data-resorts-url="/api/resorts.json"
         data-default-basemap-key="swisstopo_winter"
         data-terrain-filter-eligible="true"
         data-problem-terrain-enabled="true"
         data-terrain-class-tile-url="${TILE_URL}"
         ${msaUrl ? `data-terrain-msa-tile-url="${msaUrl}"` : ''}
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    <div id="basemap-pill"><button id="basemap-toggle"></button></div>
    <div id="basemap-menu" hidden>
      <ul role="menu">
        <li role="none">
          <button
            type="button"
            role="menuitemcheckbox"
            class="basemap-menu-item basemap-menu-item--overlay basemap-menu-layer-row group"
            data-overlay-key="problem_terrain"
            aria-checked="false"
          ><span data-row-label>Highlight problem terrain</span></button>
          <span data-row-reason hidden>Needs the bulletin</span>
        </li>
        <li role="none" class="map-fill-steps">
          ${[0, 0.25, 0.5, 0.75, 1].map((step) => `
            <button type="button" role="menuitemradio" data-bulletins-step="${step}" aria-checked="false"></button>`).join('')}
        </li>
        <li role="none">
          <button
            type="button"
            class="basemap-menu-item"
            data-basemap-key="swisstopo_winter"
            data-basemap-url="https://tiles.example.invalid/liberty.json"
            aria-checked="true"
          >Winter map</button>
        </li>
        <li role="none" class="basemap-menu-row">
          <button
            type="button"
            role="menuitemcheckbox"
            class="basemap-menu-item basemap-menu-item--overlay"
            data-overlay-key="terrain"
            aria-checked="false"
          ><span data-row-label>Steep terrain</span></button>
        </li>
      </ul>
    </div>`;
}

const row = () => document.querySelector('[data-overlay-key="problem_terrain"]');
const filterRow = () => document.querySelector('[data-overlay-key="terrain"]');
const settle = () => new Promise((r) => setTimeout(r, 50));

/**
 * Boot the bundle from `stored`, run the load handlers and let the day's
 * problem-terrain fetch land.
 *
 * @param {Object<string, string>} stored localStorage to start from.
 * @param {{modes?: boolean, msaUrl?: string}} [options] `modes`: boot with
 *   the map_modes flag, in Conditions (the bare URL's mode). `msaUrl`: with
 *   the 40 m tiles set (SNOW-1728).
 * @returns {Promise<object>} The stub map.
 */
async function boot(stored, options = {}) {
  localStorage.clear();
  for (const [key, value] of Object.entries(stored)) localStorage.setItem(key, value);
  window.history.replaceState({}, '', `/?d=${DAY}`);
  buildFixture(!!options.modes, options.msaUrl);
  delete window.pwaRiskSlope;
  window.pwaDb = {
    get: vi.fn(async () => undefined),
    put: vi.fn(async () => {}),
    delete: vi.fn(async () => {}),
  };
  const map = stubMapLibre(options.basemap);
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const href = String(url);
      if (href.startsWith('https://tiles.example.invalid/')) return tileAnswer(href);
      let body = {};
      if (href.includes('regions.geojson')) {
        const country = (href.match(/[?&]country=([a-z]+)/) || [])[1];
        body = !country || country === 'ch' ? REGIONS_GEOJSON : { type: 'FeatureCollection', features: [] };
      } else if (href.startsWith('/api/problem-terrain/')) {
        body = dayPayload;
      }
      return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
    }),
  );
  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/terrain_coverage.js');
  await import('../../static/js/terrain_filter_core.js');
  await import('../../static/js/terrain_msa_core.js');
  await import('../../static/js/slabs_core.js');
  await import('../../static/js/bulletin_terrain_core.js');
  await import('../../static/js/layer_visibility_core.js');
  await import('../../static/js/map_mode_core.js');
  if (options.bulletinTerrainCore) self.pwaBulletinTerrainCore = options.bulletinTerrainCore;
  loadMapBundle();
  for (const handler of map.handlers.load || []) await handler();
  await settle();
  return map;
}

/** Whether the day's payload was asked for, which only a drawn layer does. */
const dayAsked = () => fetch.mock.calls.some(([url]) => String(url).startsWith('/api/problem-terrain/'));
const rasterVisibility = (map) => map.getLayoutProperty(RASTER, 'visibility');

// ---- the tiles (SNOW-1728) ----

const MSA_URL = 'https://tiles.example.invalid/terrain-msa/v1/{z}/{x}/{y}.png';
const SLOPE_KEY = 'snowdesk.map.risk_slope';
const GENTLE_KEY = 'snowdesk.map.risk_gentle';
const ZONE = { level: 3, aspects: [], elevation: 2000, above: true, source: 'bulletin' };
// Two z14 tiles inside the day's region.
const TILE = 'bulletinterrain://14/8512/5820';
const OTHER = 'bulletinterrain://14/8513/5820';

/** What the 40 m tiles answer: a grey, a status, or 'reject'. */
let msaOutcome = { grey: 82 };
let msaAsked = [];

/** A 256 px tile of one colour, as the canvas reads it back. */
function solid(r, g, b) {
  const pixels = new Uint8ClampedArray(256 * 256 * 4);
  for (let i = 0; i < pixels.length; i += 4) pixels.set([r, g, b, 255], i);
  return pixels;
}

/** The tile origin: every class pixel is 15–20°, north, at 3,000 m. */
function tileAnswer(href) {
  const png = (pixels) => Promise.resolve({ ok: true, status: 200, blob: async () => ({ pixels }) });
  if (!href.includes('/terrain-msa/')) return png(solid(3000 >> 8, 3000 & 255, 3));
  msaAsked.push(href);
  if (msaOutcome === 'reject') return Promise.reject(new TypeError('network down'));
  if (msaOutcome.status) return Promise.resolve({ ok: msaOutcome.status < 300, status: msaOutcome.status });
  return png(solid(msaOutcome.grey, msaOutcome.grey, msaOutcome.grey));
}

/** Stand in for the canvas and the bitmaps: the pixels pass straight through. */
function stubPixels() {
  vi.stubGlobal('ImageData', class { constructor(data) { this.data = data; } });
  vi.stubGlobal('createImageBitmap', async (source) => source);
  vi.stubGlobal('OffscreenCanvas', class {
    getContext() {
      let drawn;
      return {
        drawImage: (bitmap) => { drawn = bitmap; },
        getImageData: () => ({ data: drawn.pixels }),
      };
    }
  });
}

/** Paint a tile as MapLibre would, and name what its middle pixel is. */
async function paint(url) {
  const { data } = await protocols.bulletinterrain({ url }, new AbortController());
  const at = (128 * 256 + 128) * 4;
  const rgba = [...data.data.slice(at, at + 4)];
  const entry = self.pwaBulletinTerrainCore.PALETTE.find((p) => String(p.rgba) === String(rgba));
  // The described levels share the high class's purple; these cases paint by
  // the model, so the class is the one meant.
  const slabs = self.pwaBulletinTerrainCore.PALETTE.find((p) => p.id === 'slabs-high');
  if (rgba[3] && String(slabs.rgba) === String(rgba)) return slabs.id;
  return entry && rgba[3] ? entry.id : 'clear';
}

/**
 * Count the writes to the stored switch from here on.
 *
 * @returns {Array<string>} The values written, appended as they happen.
 */
function watchSwitchWrites() {
  const writes = [];
  const original = Storage.prototype.setItem;
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(function (key, value) {
    if (key === SWITCH_KEY) writes.push(value);
    return original.call(this, key, value);
  });
  return writes;
}

beforeEach(() => {
  vi.restoreAllMocks();
  cameraZoom = 12;
  dayPayload = PROBLEM_TERRAIN;
  msaOutcome = { grey: 82 };
  msaAsked = [];
});

afterAll(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState({}, '', '/');
  delete globalThis.maplibregl;
  delete window.pwaDb;
});

// First in the file: every boot leaves its bundle listening on the document,
// and each of them answers a step, so these cases slow down with every boot
// before them.
describe('it highlights the bulletin (SNOW-1769)', () => {
  const step = (value) => document.querySelector(`[data-bulletins-step="${value}"]`);
  const disabled = () => row().getAttribute('aria-disabled') === 'true';
  const reason = () => document.querySelector('[data-row-reason]');

  it('goes off with the bulletin and comes back with it, writing nothing', async () => {
    const map = await boot({}, { modes: true });
    const writes = watchSwitchWrites();
    expect(window.pwaBulletinTerrain.needsBulletin()).toBe(false);
    expect(disabled()).toBe(false);

    step(0).click();
    expect(rasterVisibility(map)).toBe('none');
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(window.pwaBulletinTerrain.needsBulletin()).toBe(true);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(disabled()).toBe(true);
    expect(reason().hidden).toBe(false);

    step(0.5).click();
    expect(rasterVisibility(map)).toBe('visible');
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(disabled()).toBe(false);
    expect(reason().hidden).toBe(true);
    expect(writes).toEqual([]);
  });

  it('stays off when the bulletin comes back, on a device that had it off', async () => {
    const map = await boot({ [SWITCH_KEY]: 'false' }, { modes: true });
    step(0).click();
    step(1).click();
    expect(rasterVisibility(map)).toBe('none');
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(disabled()).toBe(false);
  });

  it('opens off, disabled and unwritten on a device that left the bulletin off', async () => {
    const map = await boot({ [BULLETINS_KEY]: '0' }, { modes: true });
    expect(rasterVisibility(map)).toBe('none');
    expect(row().getAttribute('aria-checked')).toBe('false');
    row().click();
    expect(localStorage.getItem(SWITCH_KEY)).toBe(null);
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
  });

  it('is told apart from the opacity step, which fades the region colour alone', async () => {
    const map = await boot({}, { modes: true });
    const strength = self.pwaBulletinTerrainCore.RASTER_OPACITY;
    expect(map.layerDef(RASTER).paint['raster-opacity']).toBe(strength);
    map.paints.length = 0;
    for (const value of [0.25, 1, 0, 0.75]) step(value).click();
    expect(map.paints.some(([id]) => id === 'regions-fill')).toBe(true);
    expect(map.paints.filter(([id]) => id === RASTER)).toEqual([]);
  });

  it('draws over the region colour, its dots and its band, and under the outlines', async () => {
    const map = await boot({}, { modes: true });
    const order = map.getLayersOrder();
    const at = order.indexOf(RASTER);
    for (const under of ['regions-fill', 'regions-subgrade', 'regions-edge']) {
      expect(order.indexOf(under), under).toBeGreaterThan(-1);
      expect(order.indexOf(under), under).toBeLessThan(at);
    }
    expect(order.indexOf('regions-line')).toBeGreaterThan(at);
  });

  /** A basemap's scree dots, a path over them, its peaks and its towns. */
  const NAMED_BASEMAP = [
    { id: 'scree', type: 'symbol', source: 'base', layout: { 'icon-image': 'dot' } },
    { id: 'path', type: 'line', source: 'base' },
    { id: 'peaks', type: 'symbol', source: 'base', layout: { 'text-field': '{name}' } },
    { id: 'towns', type: 'symbol', source: 'base', layout: { 'text-field': '{name}' } },
  ];
  const COLOURS = ['regions-fill', 'regions-subgrade', 'regions-edge', RASTER];

  it("draws under the basemap's names, with the region colour, and over its paths", async () => {
    const map = await boot({}, { modes: true, basemap: NAMED_BASEMAP });
    const order = map.getLayersOrder();
    const at = order.indexOf('path');
    expect(order.filter((id) => ['path', ...COLOURS, 'peaks', 'towns', 'regions-line'].includes(id)))
      .toEqual(['path', ...COLOURS, 'peaks', 'towns', 'regions-line']);
    expect(at).toBeGreaterThan(order.indexOf('scree'));
  });

  it('stays over a basemap fill drawn after its first numbers, as in IGN', async () => {
    const basemap = [
      { id: 'contour-heights', type: 'symbol', source: 'base', layout: { 'text-field': '{height}' } },
      { id: 'water', type: 'fill', source: 'base' },
      ...NAMED_BASEMAP,
    ];
    const map = await boot({}, { modes: true, basemap });
    const order = map.getLayersOrder();
    expect(order.filter((id) => ['water', ...COLOURS, 'peaks'].includes(id)))
      .toEqual(['water', ...COLOURS, 'peaks']);
  });

  it('keeps the names on top with a fill drawn between them, as in swisstopo', async () => {
    const basemap = [
      ...NAMED_BASEMAP,
      { id: 'hazard', type: 'fill', source: 'base' },
      { id: 'countries', type: 'symbol', source: 'base', layout: { 'text-field': '{name}' } },
    ];
    const map = await boot({}, { modes: true, basemap });
    const order = map.getLayersOrder();
    expect(order.filter((id) => ['path', ...COLOURS, 'peaks', 'towns', 'countries'].includes(id)))
      .toEqual(['path', ...COLOURS, 'peaks', 'towns', 'countries']);
  });

  it("does not take one of the map's own labels for the basemap's", async () => {
    const own = { id: 'route-name', type: 'symbol', source: 'routes', layout: { 'text-field': '{name}' } };
    const map = await boot({}, { modes: true, basemap: [own] });
    const order = map.getLayersOrder();
    expect(order.indexOf('regions-fill')).toBeGreaterThan(order.indexOf('route-name'));
    expect(order.indexOf('regions-line')).toBeGreaterThan(order.indexOf(RASTER));
  });

  it('is lifted back over the region colour when the regions are added again', async () => {
    const map = await boot({}, { modes: true, basemap: NAMED_BASEMAP });
    for (const id of COLOURS.slice(0, 3)) map.removeLayer(id);
    document.dispatchEvent(new CustomEvent('snowdesk:regions-reinstall'));
    const order = map.getLayersOrder();
    expect(order.filter((id) => [...COLOURS, 'peaks'].includes(id))).toEqual([...COLOURS, 'peaks']);
  });
});

describe('on by default', () => {
  it('is on with nothing stored, and paints the day', async () => {
    const map = await boot({});
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(rasterVisibility(map)).toBe('visible');
    expect(dayAsked()).toBe(true);
  });

  it('stays off on a device that switched it off', async () => {
    const map = await boot({ [SWITCH_KEY]: 'false' });
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(rasterVisibility(map)).toBe('none');
    expect(dayAsked()).toBe(false);
  });
});

describe('the SLABS paint (SNOW-1720)', () => {
  it('hands each bulletin its core zone, so the tiles are painted by the model', async () => {
    const zone = { level: 3, aspects: [], elevation: 2000, above: true, source: 'bulletin' };
    dayPayload = { ...PROBLEM_TERRAIN, core_zones: { b1: zone } };
    const asked = [];
    vi.resetModules();
    await import('../../static/js/slope_classes_core.js');
    await import('../../static/js/terrain_coverage.js');
    await import('../../static/js/terrain_filter_core.js');
    await import('../../static/js/slabs_core.js');
    await import('../../static/js/bulletin_terrain_core.js');
    const real = self.pwaBulletinTerrainCore;
    const spied = {
      ...real,
      createClassifier: (rules, given) => {
        asked.push(given);
        return real.createClassifier(rules, given);
      },
    };
    const map = await boot({}, { bulletinTerrainCore: spied });
    expect(dayAsked()).toBe(true);
    expect(asked).toEqual([{ level: 3, aspects: [], elevation: 2000, above: true }]);
  });
});

describe('the steepest ground within 40 m (SNOW-1728)', () => {
  beforeEach(() => {
    stubPixels();
    dayPayload = { ...PROBLEM_TERRAIN, core_zones: { b1: ZONE } };
  });

  it('paints gentle ground beside steep, asking for each tile once', async () => {
    await boot({}, { msaUrl: MSA_URL });
    expect(await paint(TILE)).toBe('slabs-high');
    expect(await paint(TILE)).toBe('slabs-high');
    expect(msaAsked).toEqual(['https://tiles.example.invalid/terrain-msa/v1/14/8512/5820.png']);
    await paint(OTHER);
    expect(msaAsked).toHaveLength(2);
  });

  it('asks for nothing, and offers no choice, while the tiles are not set', async () => {
    await boot({});
    expect(await paint(TILE)).toBe('clear');
    expect(msaAsked).toEqual([]);
    expect(window.pwaRiskSlope).toBeUndefined();
    expect(tileUrl).not.toContain('40m');
  });

  it('asks for nothing where no region is rated by the model', async () => {
    dayPayload = PROBLEM_TERRAIN;
    await boot({}, { msaUrl: MSA_URL });
    await paint(TILE);
    expect(msaAsked).toEqual([]);
  });

  it('rates by the slope under the point on a 204, and remembers it', async () => {
    msaOutcome = { status: 204 };
    await boot({}, { msaUrl: MSA_URL });
    expect(await paint(TILE)).toBe('clear');
    await paint(TILE);
    expect(msaAsked).toHaveLength(1);
  });

  it.each([['an outage', 'reject'], ['a 503', { status: 503 }], ['a broken tile', { grey: 200 }]])(
    'falls back the same way on %s, and asks again next time',
    async (_what, outcome) => {
      msaOutcome = outcome;
      await boot({}, { msaUrl: MSA_URL });
      expect(await paint(TILE)).toBe('clear');
      msaOutcome = { grey: 82 };
      expect(await paint(TILE)).toBe('slabs-high');
      expect(msaAsked).toHaveLength(2);
    },
  );

  it('"At the point" asks for no tile, repaints, and is remembered', async () => {
    await boot({}, { msaUrl: MSA_URL });
    const before = tileUrl;
    window.pwaRiskSlope.setWithin40m(false);
    expect(tileUrl).not.toBe(before);
    expect(await paint(TILE)).toBe('clear');
    expect(msaAsked).toEqual([]);
    expect(localStorage.getItem(SLOPE_KEY)).toBe('point');
    await boot({ [SLOPE_KEY]: 'point' }, { msaUrl: MSA_URL });
    expect(window.pwaRiskSlope.within40m()).toBe(false);
    window.pwaRiskSlope.setWithin40m(true);
    expect(await paint(TILE)).toBe('slabs-high');
  });

  it('reads a value it does not know as the default', async () => {
    await boot({ [SLOPE_KEY]: 'nearby', [GENTLE_KEY]: 'maybe' }, { msaUrl: MSA_URL });
    expect(window.pwaRiskSlope.within40m()).toBe(true);
    expect(window.pwaRiskSlope.gentle()).toBe(true);
  });

  it('leaves ground under 30° clear with that switched off, and repaints', async () => {
    await boot({}, { msaUrl: MSA_URL });
    const before = tileUrl;
    window.pwaRiskSlope.setGentle(false);
    expect(tileUrl).not.toBe(before);
    expect(await paint(TILE)).toBe('clear');
    expect(localStorage.getItem(GENTLE_KEY)).toBe('false');
  });
});

describe('Steep terrain takes precedence', () => {
  it('hides the slopes while it is on, and brings them back, never rewriting the switch', async () => {
    const map = await boot({});
    const writes = watchSwitchWrites();

    window.pwaTerrainFilter.show();
    expect(rasterVisibility(map)).toBe('none');
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(localStorage.getItem(SWITCH_KEY)).toBe(null);

    window.pwaTerrainFilter.hide();
    expect(rasterVisibility(map)).toBe('visible');
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(writes).toEqual([]);
  });

  it('opens with the slopes hidden on a device that left Steep terrain on', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' });
    expect(window.pwaTerrainFilter.isEnabled()).toBe(true);
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(rasterVisibility(map)).toBe('none');
    expect(dayAsked()).toBe(false);
  });

  it('turns Steep terrain off when "Highlight problem terrain" is switched on', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' });
    row().click();
    expect(window.pwaTerrainFilter.isEnabled()).toBe(false);
    expect(localStorage.getItem(FILTER_SWITCH_KEY)).toBe('false');
    expect(filterRow().getAttribute('aria-checked')).toBe('false');
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(localStorage.getItem(SWITCH_KEY)).toBe('true');
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(rasterVisibility(map)).toBe('visible');
    // The day was never fetched while the slopes were hidden; it is now.
    await settle();
    expect(dayAsked()).toBe(true);
  });

  it('leaves Steep terrain alone when the layer is switched off', async () => {
    await boot({});
    window.pwaBulletinTerrain.setEnabled(false);
    expect(localStorage.getItem(SWITCH_KEY)).toBe('false');
    window.pwaTerrainFilter.show();
    expect(window.pwaTerrainFilter.isEnabled()).toBe(true);
    expect(localStorage.getItem(SWITCH_KEY)).toBe('false');
  });
});

describe('with the map_modes flag, Conditions on (SNOW-1421, SNOW-1586)', () => {
  /** Whether problem terrain draws above Steep terrain. */
  const slopesOnTop = (map) => {
    const order = map.getLayersOrder();
    return order.indexOf(RASTER) > order.indexOf('terrain-filter-raster');
  };

  it('shows problem terrain with Steep terrain on, both drawn', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' }, { modes: true });
    expect(window.pwaTerrainFilter.isEnabled()).toBe(true);
    expect(map.getLayoutProperty('terrain-filter-raster', 'visibility')).toBe('visible');
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(rasterVisibility(map)).toBe('visible');
    expect(dayAsked()).toBe(true);
  });

  it('keeps problem terrain shown when Steep terrain is switched on, writing nothing', async () => {
    const map = await boot({}, { modes: true });
    const writes = watchSwitchWrites();
    window.pwaTerrainFilter.show();
    expect(map.getLayoutProperty('terrain-filter-raster', 'visibility')).toBe('visible');
    expect(rasterVisibility(map)).toBe('visible');
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(writes).toEqual([]);
  });

  it('draws problem terrain above the terrain filter on install', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' }, { modes: true });
    expect(slopesOnTop(map)).toBe(true);
  });

  it('puts problem terrain back above the terrain filter when they install the other way round', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' }, { modes: true });
    // A style reload before the regions are back: neither layer has its
    // `beforeId`, so the slopes land first and the filter on top of them.
    map.wipeStyle();
    map.addSource('bulletin-terrain');
    map.addLayer({ id: RASTER, type: 'raster', layout: { visibility: 'visible' } });
    expect(slopesOnTop(map)).toBe(true);
    for (const handler of map.handlers.styledata || []) handler();
    await settle();
    expect(map.getLayer('terrain-filter-raster')).not.toBeNull();
    expect(slopesOnTop(map)).toBe(true);
  });

  it('keeps problem terrain above the terrain filter after a style reinstall', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' }, { modes: true });
    map.wipeStyle();
    for (const handler of map.handlers['style.load'] || []) handler();
    for (const handler of map.handlers.styledata || []) handler();
    await settle();
    expect(map.getLayer(RASTER)).not.toBeNull();
    expect(map.getLayer('terrain-filter-raster')).not.toBeNull();
    expect(slopesOnTop(map)).toBe(true);
  });

  it('leaves Steep terrain switched on when "Highlight problem terrain" is switched on', async () => {
    await boot({ [FILTER_SWITCH_KEY]: 'true', [SWITCH_KEY]: 'false' }, { modes: true });
    row().click();
    expect(localStorage.getItem(SWITCH_KEY)).toBe('true');
    expect(localStorage.getItem(FILTER_SWITCH_KEY)).toBe('true');
    expect(window.pwaTerrainFilter.isEnabled()).toBe(true);
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
  });

  it('keeps Steep terrain and hides the slopes with Conditions off, writing neither', async () => {
    const map = await boot({ [FILTER_SWITCH_KEY]: 'true' }, { modes: true });
    window.pwaBulletinTerrain.setSuppressed('map-mode', true);
    window.pwaTerrainFilter.setSuppressed('map-mode', false);
    expect(map.getLayoutProperty('terrain-filter-raster', 'visibility')).toBe('visible');
    expect(rasterVisibility(map)).toBe('none');
    expect(localStorage.getItem(FILTER_SWITCH_KEY)).toBe('true');
    expect(localStorage.getItem(SWITCH_KEY)).toBe(null);
  });

  it('names the sync among the zoom gates, at z11 with Steep terrain', async () => {
    await boot({}, { modes: true });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'problem_terrain', zoom: 11, upTo: false });
  });
});

describe('the zoom the slopes draw from', () => {
  // A 256 px raster source with minzoom 12 still draws from about z10.5:
  // MapLibre asks for z12 tiles one map zoom early. Only a LAYER minzoom
  // sets where each layer starts.
  it('draws Steep terrain from the zoom the scale names, z11', async () => {
    const map = await boot({});
    window.pwaTerrainFilter.show();
    const gate = window.pwaZoomGates.list().find((g) => g.key === 'terrain_filter');
    expect(gate.zoom).toBe(11);
    expect(map.layerDef('terrain-filter-raster').minzoom).toBe(gate.zoom);
  });

  it('draws the problem-terrain slopes from z11, with Steep terrain: the same tiles', async () => {
    const map = await boot({});
    expect(map.layerDef(RASTER).minzoom).toBe(11);
  });

  it('moves the gate with the staff tuning, and back', async () => {
    await boot({}, { modes: true });
    const changed = vi.fn();
    document.addEventListener('snowdesk:zoom-gates-changed', changed);
    window.pwaZoomGates.tune({ problem_terrain: 13, region_select: 8 });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'problem_terrain', zoom: 13, upTo: false });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'region_select', zoom: 8, upTo: true });
    expect(changed).toHaveBeenCalledTimes(1);
    window.pwaZoomGates.tune({ problem_terrain: null, region_select: null });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'problem_terrain', zoom: 11, upTo: false });
    document.removeEventListener('snowdesk:zoom-gates-changed', changed);
  });
});

describe('carrying "By bulletin" over to its own row', () => {
  it('turns problem terrain on and the filter off, keeping the filter\'s settings in one tint', async () => {
    // The state SNOW-1194 left behind: the filter switched on, in "By
    // bulletin", and the problem-terrain switch stored off.
    await boot({
      [SWITCH_KEY]: 'false',
      [FILTER_SWITCH_KEY]: 'true',
      [FILTER_KEY]: JSON.stringify({ mode: 'bulletin', aspects: [0, 1], minSlope: 35 }),
    });
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(window.pwaTerrainFilter.isEnabled()).toBe(false);
    expect(localStorage.getItem(SWITCH_KEY)).toBe('true');
    expect(localStorage.getItem(FILTER_SWITCH_KEY)).toBe('false');
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(filterRow().getAttribute('aria-checked')).toBe('false');
    // Its own filter settings, in one tint, so the carry-over runs once.
    expect(JSON.parse(localStorage.getItem(FILTER_KEY)).mode).toBe('match');
    expect(window.pwaTerrainFilter.getFilter()).toMatchObject({
      mode: 'match', aspects: [0, 1], minSlope: 35,
    });
  });
});
