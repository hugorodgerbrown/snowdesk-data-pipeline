/*
 * tests/js/test_map_boot_on_style_load.js — static/js/map.js installs the
 * choropleth at the first `style.load`, not at MapLibre's `load`.
 *
 * `load` fires only once every basemap tile in view has loaded and the first
 * complete frame has drawn, so a boot hung off it put the danger colours on
 * the map last, after the whole basemap: they popped in a beat after it
 * finished. `style.load` is the first moment `addSource` / `addLayer` work,
 * and the regions and ratings feeds are preloaded from the page head, so the
 * choropleth can tile alongside the basemap instead.
 *
 * The suite fires `style.load` alone and expects the regions source and its
 * fill layer; then fires `load` and a second `style.load` (a basemap swap)
 * and expects the boot not to run again.
 *
 * SNOW-1624: the same first `style.load` marks <html> `data-map-started`,
 * which stands down the boot watchdog (static/js/map_boot_watchdog.js).
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const ONE_REGION = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'Polygon',
        coordinates: [[[7.5, 46.1], [7.6, 46.1], [7.6, 46.2], [7.5, 46.1]]],
      },
      properties: { id: 'CH-4115', name: 'Martigny-Verbier' },
    },
  ],
};

/** MapLibre stub whose `off` really unbinds, so a once-only boot shows. */
function stubMapLibre() {
  const handlers = {};
  const layers = new Map();
  const sources = new Map();
  const map = {
    on: (ev, a, b) => {
      (handlers[ev] ||= []).push(typeof a === 'function' ? a : b);
    },
    once: () => {},
    off: (ev, fn) => {
      handlers[ev] = (handlers[ev] || []).filter((h) => h !== fn);
    },
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (layers.has(id) ? { id } : null),
    getFilter: () => null,
    getLayoutProperty: (id, prop) => ((layers.get(id) || {}).layout || {})[prop],
    getPaintProperty: () => undefined,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: (id) => sources.get(id) || null,
    addSource: vi.fn((id, def) => {
      sources.set(id, { ...def, setData: vi.fn() });
    }),
    addLayer: (def) => {
      layers.set(def.id, { layout: { ...(def.layout || {}) } });
    },
    removeLayer: (id) => layers.delete(id),
    removeSource: (id) => sources.delete(id),
    moveLayer: () => {},
    setLayoutProperty: () => {},
    setPaintProperty: () => {},
    setFilter: () => {},
    setFeatureState: () => {},
    removeFeatureState: () => {},
    setStyle: () => {},
    // A style document that has parsed but whose tiles are still loading:
    // `isStyleLoaded()` and `loaded()` both stay false until they land.
    isStyleLoaded: () => false,
    loaded: () => false,
    getStyle: () => ({ layers: [], sources: {} }),
    getCanvas: () => ({ style: {} }),
    getContainer: () => document.getElementById('map'),
    areTilesLoaded: () => false,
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
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 8, lat: 46.5 }),
    queryRenderedFeatures: () => [],
    resize: () => {},
    handlers,
    layers,
    sources,
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      return { setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }), remove: () => {} };
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

/**
 * Fire every handler bound to `event`, awaiting each, as a style would.
 *
 * @param {object} map The stub.
 * @param {string} event The MapLibre event name.
 */
async function fire(map, event) {
  for (const handler of [...(map.handlers[event] || [])]) await handler();
}

/** How many times the stub was asked to add the regions source. */
const regionsInstalls = (map) =>
  map.addSource.mock.calls.filter(([id]) => id === 'regions').length;

let mapStub;

beforeAll(async () => {
  localStorage.clear();
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
  Object.defineProperty(navigator, 'storage', {
    value: { estimate: async () => ({ quota: 1e10, usage: 0 }) },
    configurable: true,
  });
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const body = String(url).includes('regions.geojson')
        ? structuredClone(ONE_REGION)
        : { type: 'FeatureCollection', features: [] };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );

  mapStub = stubMapLibre();

  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
});

afterAll(() => {
  document.documentElement.removeAttribute('data-map-started');
  vi.unstubAllGlobals();
  localStorage.clear();
  delete globalThis.maplibregl;
});

describe('the map boot', () => {
  it('installs the choropleth at style.load, before the basemap has loaded', async () => {
    expect(mapStub.getLayer('regions-fill')).toBeNull();
    expect(document.documentElement.hasAttribute('data-map-started')).toBe(false);

    await fire(mapStub, 'style.load');

    expect(mapStub.loaded()).toBe(false);
    expect(mapStub.getSource('regions')).not.toBeNull();
    expect(mapStub.getLayer('regions-fill')).not.toBeNull();
  });

  it('marks <html> data-map-started for the boot watchdog', () => {
    expect(document.documentElement.hasAttribute('data-map-started')).toBe(true);
  });

  it('does not run again when load fires', async () => {
    await fire(mapStub, 'load');

    expect(regionsInstalls(mapStub)).toBe(1);
  });

  it('leaves a later style.load to the basemap-swap re-install', async () => {
    const fetchesBefore = globalThis.fetch.mock.calls.length;

    await fire(mapStub, 'style.load');

    const regionFetches = globalThis.fetch.mock.calls
      .slice(fetchesBefore)
      .filter(([url]) => String(url).includes('regions.geojson'));
    expect(regionFetches).toHaveLength(0);
    expect(regionsInstalls(mapStub)).toBe(1);
  });
});
