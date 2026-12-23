/*
 * tests/js/test_map_route_risk.js — a saved route's risk marks on the map
 * (static/js/map.js, SNOW-1723).
 *
 * tests/js/test_route_risk_core.js covers which stretches are marked. This is
 * the wiring, each part a way it goes wrong in silence:
 *   - the marks do not follow the "Sync with map terrain" row, so with that
 *     off the day is still fetched, and the slopes stay unpainted;
 *   - with it on, one fetch serves both;
 *   - a change of day takes the old marks down at once, then draws the new
 *     ones, and says so for the open profile — and the slopes' old day goes
 *     with them;
 *   - a failed fetch leaves no marks;
 *   - Conditions off holds the day, so it takes the marks off too;
 *   - a route hidden at rest (planned from, SNOW-1731) has none on the map
 *     until its sheet is opened, but is rated all the same, so the sheet's
 *     profile has its bands.
 *
 * The MapLibre stub is test_map_problem_terrain_bridge.js's, keeping the data
 * of every source.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const SWITCH_KEY = 'snowdesk.map.overlay.problem_terrain';
const DAY = '2026-03-15';
const NEXT_DAY = '2026-03-16';
const RASTER = 'bulletin-terrain-raster';
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [{
    type: 'Feature',
    properties: { id: 'CH-4115', name: 'CH-4115', covered: true },
    geometry: { type: 'Polygon', coordinates: [[[7, 46], [7, 47], [8, 47], [8, 46], [7, 46]]] },
  }],
};
const POINTS = [[7.1, 46.5], [7.101, 46.5], [7.102, 46.5], [7.103, 46.5]];
const ROUTES = {
  type: 'FeatureCollection',
  features: [{
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: POINTS.map((p) => [...p, 2600]) },
    properties: {
      uuid: 'r-1',
      name: 'Rosablanche',
      slope: { points: POINTS, angles: [42, 42, 10], aspects: [0, 0, 0], seams: [0, 1, 2, 3] },
    },
  }],
};
const ZONE = { level: 3, aspects: [7, 0, 1], elevation: 2000, above: true, source: 'bulletin' };

/** The payload for one day, its one region rated at `level`. */
const dayAt = (date, level) => ({
  date,
  bulletins: { b1: [] },
  regions: { 'CH-4115': 'b1' },
  core_zones: { b1: { ...ZONE, level } },
});

/** What the day feed answers, by date; a missing one fails. */
let days = {};
/** The dates asked for. */
let asked = [];
/** What the routes feed answers. */
let routes = ROUTES;
const cameraZoom = 12;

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
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => {
      const source = { data: def.data, setTiles: () => {} };
      source.setData = (data) => { source.data = data; };
      sources.set(id, source);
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

/** The DOM map.js's boot reads, with the routes overlay. */
function buildFixture(msaUrl) {
  document.body.innerHTML = `
    <div id="map"
         data-map-modes-enabled="false"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
         data-resorts-url="/api/resorts.json"
         data-routes-url="/routes.geojson"
         data-routes-eligible="true"
         data-default-basemap-key="swisstopo_winter"
         data-terrain-filter-eligible="true"
         data-problem-terrain-enabled="true"
         data-terrain-class-tile-url="https://tiles.example.invalid/{z}/{x}/{y}.png"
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
        <li role="none"><button type="button" role="menuitemcheckbox"
          class="basemap-menu-item basemap-menu-item--overlay" data-overlay-key="routes"
          aria-checked="false">Routes</button></li>
        <li role="none"><button type="button" class="basemap-menu-item"
          data-basemap-key="swisstopo_winter"
          data-basemap-url="https://tiles.example.invalid/liberty.json"
          aria-checked="true">Winter map</button></li>
      </ul>
    </div>`;
}

// Every boot binds the bundle to the one jsdom document, so the last boot's
// listeners come off first: two maps would each fetch the day.
let bound = [];
const addListener = document.addEventListener.bind(document);

const settle = (ms = 50) => new Promise((r) => setTimeout(r, ms));

/**
 * Boot the bundle with the routes overlay on and let its fetches land.
 *
 * @param {Object<string, string>} [stored] More localStorage to start from.
 * @param {string} [msaUrl] The 40 m tiles' template, where it is set.
 * @returns {Promise<object>} The stub map.
 */
async function boot(stored = {}, msaUrl = '') {
  for (const args of bound) document.removeEventListener(...args);
  bound = [];
  vi.spyOn(document, 'addEventListener').mockImplementation((...args) => {
    bound.push(args);
    addListener(...args);
  });
  localStorage.clear();
  localStorage.setItem('snowdesk.map.overlay.routes', 'true');
  for (const [key, value] of Object.entries(stored)) localStorage.setItem(key, value);
  window.history.replaceState({}, '', `/?d=${DAY}`);
  buildFixture(msaUrl);
  delete window.pwaRiskSlope;
  window.pwaDb = {
    get: vi.fn(async () => undefined), put: vi.fn(async () => {}), delete: vi.fn(async () => {}),
  };
  const map = stubMapLibre();
  vi.stubGlobal('fetch', vi.fn((url) => {
    const href = String(url);
    let body = {};
    if (href.includes('regions.geojson')) {
      const country = (href.match(/[?&]country=([a-z]+)/) || [])[1];
      body = !country || country === 'ch' ? REGIONS_GEOJSON : { type: 'FeatureCollection', features: [] };
    } else if (href.startsWith('/routes.geojson')) {
      body = routes;
    } else if (href.startsWith('/api/problem-terrain/')) {
      const date = href.split('d=')[1];
      asked.push(date);
      if (!days[date]) return Promise.resolve({ ok: false, status: 503, json: async () => ({}) });
      body = days[date];
    }
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(body) });
  }));
  vi.resetModules();
  for (const name of [
    'basemap_download_core', 'search_core', 'choropleth_core', 'slope_classes_core',
    'terrain_coverage', 'terrain_filter_core', 'terrain_msa_core', 'slabs_core', 'bulletin_terrain_core',
    'layer_visibility_core', 'map_mode_core', 'route_slope_core', 'route_legs_core',
    'route_risk_core',
  ]) await import(`../../static/js/${name}.js`);
  loadMapBundle();
  for (const handler of map.handlers.load || []) await handler();
  await settle();
  return map;
}

/** Move the map to another day, as the date row does. */
function changeDay(date) {
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date } }));
}

const marks = (map) => map.getSource('routes-risk').data.features.map((f) => f.properties.risk);

beforeEach(() => {
  vi.restoreAllMocks();
  asked = [];
  routes = ROUTES;
  days = { [DAY]: dayAt(DAY, 3), [NEXT_DAY]: dayAt(NEXT_DAY, 2) };
});

afterAll(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  localStorage.clear();
  window.history.replaceState({}, '', '/');
  delete globalThis.maplibregl;
  delete window.pwaDb;
});

describe('a saved route\'s risk marks', () => {
  it('draws them under the line, from one fetch, with the slopes painted', async () => {
    const map = await boot();
    expect(marks(map)).toEqual(['high']);
    expect(asked).toEqual([DAY]);
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', null]);
    expect(window.pwaRouteRisk.classesFor('another')).toEqual([]);
    const order = map.getLayersOrder();
    expect(order.indexOf('routes-risk')).toBeGreaterThan(-1);
    expect(order.indexOf('routes-risk')).toBeLessThan(order.indexOf('routes-line-casing'));
    expect(map.getLayoutProperty(RASTER, 'visibility')).toBe('visible');
  });

  it('draws them with "Sync with map terrain" off, the slopes left unpainted', async () => {
    const map = await boot({ [SWITCH_KEY]: 'false' });
    expect(marks(map)).toEqual(['high']);
    expect(asked).toEqual([DAY]);
    expect(map.getLayoutProperty(RASTER, 'visibility')).toBe('none');
    expect(map.getFeatureState({ source: 'regions', id: 0 }).terrain).toBeFalsy();
  });

  it('clears the old day\'s at once, draws the new day\'s, and says so each time', async () => {
    const map = await boot();
    const heard = vi.fn(() => window.pwaRouteRisk.classesFor('r-1'));
    document.addEventListener('snowdesk:route-risk-changed', heard);
    expect(map.getFeatureState({ source: 'regions', id: 0 }).terrain).toBe(true);
    changeDay(NEXT_DAY);
    expect(marks(map)).toEqual([]);
    expect(map.getFeatureState({ source: 'regions', id: 0 }).terrain).toBe(false);
    expect(heard).toHaveBeenCalledTimes(1);
    await settle(400);
    document.removeEventListener('snowdesk:route-risk-changed', heard);
    expect(marks(map)).toEqual(['elevated']);
    expect(heard).toHaveBeenCalledTimes(2);
    expect(heard.mock.results[1].value).toEqual(['elevated', 'elevated', null]);
    expect(asked).toEqual([DAY, NEXT_DAY]);
  });

  it('rates an edited route again, and an unchanged one no more than once', async () => {
    const map = await boot();
    const source = map.getSource('routes-risk');
    const setData = vi.spyOn(source, 'setData');
    window.pwaBulletinTerrain.setEnabled?.(false);
    window.pwaBulletinTerrain.setEnabled?.(true);
    expect(setData).not.toHaveBeenCalled();
    const [feature] = ROUTES.features;
    const trimmed = {
      ...feature,
      geometry: { ...feature.geometry, coordinates: feature.geometry.coordinates.slice(0, 2) },
      properties: {
        ...feature.properties,
        slope: { points: POINTS.slice(0, 2), angles: [42], aspects: [0], seams: [0, 1] },
      },
    };
    routes = { ...ROUTES, features: [trimmed] };
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed'));
    await settle(100);
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high']);
    expect(source.data.features[0].geometry.coordinates).toHaveLength(2);
  });

  it('rates again when the reader changes the slope, from the day already held (SNOW-1728)', async () => {
    routes = JSON.parse(JSON.stringify(ROUTES));
    // A gentle last segment beside steep ground.
    routes.features[0].properties.slope.steepest = [42, 42, 42];
    const map = await boot({}, 'https://tiles.example.invalid/msa/{z}/{x}/{y}.png');
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', 'high']);
    window.pwaRiskSlope.setGentle(false);
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', null]);
    window.pwaRiskSlope.setGentle(true);
    window.pwaRiskSlope.setWithin40m(false);
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', null]);
    expect(marks(map)).toEqual(['high']);
    expect(asked).toEqual([DAY]);
  });

  it('rates by the slope under the point while the 40 m tiles are not set', async () => {
    routes = JSON.parse(JSON.stringify(ROUTES));
    routes.features[0].properties.slope.steepest = [42, 42, 42];
    await boot();
    expect(window.pwaRiskSlope).toBeUndefined();
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', null]);
  });

  it('marks no route a Planned trip was planned from, which is hidden at rest (SNOW-1731)', async () => {
    routes = JSON.parse(JSON.stringify(ROUTES));
    routes.features[0].properties.planned = true;
    const map = await boot();
    expect(marks(map)).toEqual([]);
  });

  it('rates a hidden route, and marks it while its sheet is open (SNOW-1731)', async () => {
    routes = JSON.parse(JSON.stringify(ROUTES));
    routes.features[0].properties.planned = true;
    const map = await boot();
    // The profile reads the classes whether or not the map draws them.
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual(['high', 'high', null]);

    // A ?route= arrival or the trip sheet's route link opens it.
    expect(window.pwaRouteOpener.open('r-1', { frame: false })).toBe(true);
    expect(marks(map)).toEqual(['high']);

    // Its sheet closing hides it again, marks and all.
    document.dispatchEvent(new CustomEvent('snowdesk:route-rail-changed'));
    expect(marks(map)).toEqual([]);
  });

  it('leaves none when the day cannot be fetched', async () => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    days = { [DAY]: dayAt(DAY, 3) };
    const map = await boot();
    changeDay(NEXT_DAY);
    await settle(400);
    expect(asked).toEqual([DAY, NEXT_DAY]);
    expect(marks(map)).toEqual([]);
    expect(window.pwaRouteRisk.classesFor('r-1')).toEqual([]);
  });

  it('takes them off while Conditions is off, and puts them back', async () => {
    const map = await boot();
    const reason = self.pwaLayerVisibilityCore.SUPPRESSION.MAP_MODE;
    window.pwaBulletinTerrain.setSuppressed(reason, true);
    expect(marks(map)).toEqual([]);
    window.pwaBulletinTerrain.setSuppressed(reason, false);
    expect(marks(map)).toEqual(['high']);
  });
});
