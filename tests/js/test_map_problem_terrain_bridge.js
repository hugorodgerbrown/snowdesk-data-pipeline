/*
 * tests/js/test_map_problem_terrain_bridge.js — window.pwaBulletinTerrain
 * and the layers menu's "Sync with map terrain" row (SNOW-1377; it was
 * "Highlight problem terrain", its own row since 2026-10-23).
 *
 * SNOW-1377 made the layer on by default for everyone and gave Steep
 * terrain precedence over it. What is pinned, because each is the way this
 * goes wrong:
 *   - a device that never touched the switch gets the layer on; one that
 *     switched it off keeps it off;
 *   - while Steep terrain (the terrain filter) is on, the bulletin's raster
 *     is hidden and no region's `terrain` feature state is set, so the
 *     choropleth's edge band shows — WITHOUT the stored switch being
 *     rewritten, so turning Steep terrain off brings both back;
 *   - switching "Sync with map terrain" on turns Steep terrain off — but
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

/** The stub camera's zoom; z12 unless a case sets it before booting. */
let cameraZoom = 12;

/**
 * MapLibre stub recording layouts and feature state, with the sources the
 * layer reads and a camera at `cameraZoom`.
 *
 * @returns {object} The stub map.
 */
function stubMapLibre() {
  const handlers = {};
  const layers = new Map();
  const layouts = new Map();
  const sources = new Map();
  const featureState = new Map();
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
        sources.set(id, { setData: () => {}, setTiles: () => {} });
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
    setPaintProperty: () => {},
    setFilter: () => {},
    setFeatureState: (target, state) => {
      if (target.source !== 'regions') return;
      featureState.set(target.id, { ...(featureState.get(target.id) || {}), ...state });
    },
    removeFeatureState: () => {},
    setStyle: () => {},
    isStyleLoaded: () => true,
    getStyle: () => ({ layers: [], sources: {} }),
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
    addProtocol: () => {},
  };
  return map;
}

/**
 * The DOM map.js's boot reads, carrying the two rows under test.
 *
 * @param {boolean} [modes] Render the map_modes flag's attribute.
 */
function buildFixture(modes = false) {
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
          ><span data-row-label>Sync with map terrain</span></button>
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
 * @param {{modes?: boolean}} [options] `modes`: boot with the map_modes
 *   flag, in Conditions (the bare URL's mode).
 * @returns {Promise<object>} The stub map.
 */
async function boot(stored, options = {}) {
  localStorage.clear();
  for (const [key, value] of Object.entries(stored)) localStorage.setItem(key, value);
  window.history.replaceState({}, '', `/?d=${DAY}`);
  buildFixture(!!options.modes);
  window.pwaDb = {
    get: vi.fn(async () => undefined),
    put: vi.fn(async () => {}),
    delete: vi.fn(async () => {}),
  };
  const map = stubMapLibre();
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const href = String(url);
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

/** Whether the day's region has its danger fill dropped for the slopes. */
const regionPainted = (map) => !!map.getFeatureState({ source: 'regions', id: 0 }).terrain;
const rasterVisibility = (map) => map.getLayoutProperty(RASTER, 'visibility');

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
});

afterAll(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState({}, '', '/');
  delete globalThis.maplibregl;
  delete window.pwaDb;
});

describe('on by default', () => {
  it('is on with nothing stored, and paints the day', async () => {
    const map = await boot({});
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(true);
    expect(row().getAttribute('aria-checked')).toBe('true');
    expect(rasterVisibility(map)).toBe('visible');
    expect(regionPainted(map)).toBe(true);
  });

  it('stays off on a device that switched it off', async () => {
    const map = await boot({ [SWITCH_KEY]: 'false' });
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(rasterVisibility(map)).toBe('none');
    expect(regionPainted(map)).toBe(false);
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
    expect(regionPainted(map)).toBe(true);
    expect(asked).toEqual([{ level: 3, aspects: [], elevation: 2000, above: true }]);
  });
});

describe('Steep terrain takes precedence', () => {
  it('hides the slopes while it is on, and brings them back, never rewriting the switch', async () => {
    const map = await boot({});
    const writes = watchSwitchWrites();

    window.pwaTerrainFilter.show();
    expect(rasterVisibility(map)).toBe('none');
    expect(regionPainted(map)).toBe(false);
    expect(window.pwaBulletinTerrain.isEnabled()).toBe(false);
    expect(row().getAttribute('aria-checked')).toBe('false');
    expect(localStorage.getItem(SWITCH_KEY)).toBe(null);

    window.pwaTerrainFilter.hide();
    expect(rasterVisibility(map)).toBe('visible');
    expect(regionPainted(map)).toBe(true);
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
    expect(regionPainted(map)).toBe(false);
  });

  it('turns Steep terrain off when "Sync with map terrain" is switched on', async () => {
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
    expect(regionPainted(map)).toBe(true);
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
    expect(regionPainted(map)).toBe(true);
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

  it('leaves Steep terrain switched on when "Problem terrain" is switched on', async () => {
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

  it('drops the painted region\'s fill from z11, where the slopes start', async () => {
    cameraZoom = 11;
    const map = await boot({});
    expect(regionPainted(map)).toBe(true);
  });

  it('keeps the region\'s fill below z11, where nothing paints', async () => {
    cameraZoom = 10.9;
    const map = await boot({});
    expect(regionPainted(map)).toBe(false);
  });

  it('moves the gate and the fill\'s drop-out with the staff tuning, and back', async () => {
    cameraZoom = 12;
    const map = await boot({}, { modes: true });
    const changed = vi.fn();
    document.addEventListener('snowdesk:zoom-gates-changed', changed);
    window.pwaZoomGates.tune({ problem_terrain: 13, region_select: 8 });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'problem_terrain', zoom: 13, upTo: false });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'region_select', zoom: 8, upTo: true });
    expect(regionPainted(map)).toBe(false);
    expect(changed).toHaveBeenCalledTimes(1);
    window.pwaZoomGates.tune({ problem_terrain: null, region_select: null });
    expect(window.pwaZoomGates.list()).toContainEqual({ key: 'problem_terrain', zoom: 11, upTo: false });
    expect(regionPainted(map)).toBe(true);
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
