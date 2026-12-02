/*
 * tests/js/test_map_weather_deep_link.js — /map/?weather=<short_id> opens a
 * weather point on the map (SNOW-1603, static/js/map.js).
 *
 * The view resolves the short id to the point's coordinates and renders them
 * as #map-weather-deep-link (apps.map.views._weather_deep_link); map.js reads
 * that through pwaWeatherCore.readWeatherDeepLink, flies there and opens the
 * weather sheet with the call a tap on the symbol makes. Cases:
 *
 *   - a payload flies to its coordinates and opens the sheet on the shown
 *     day, with no weather layer installed;
 *   - the parameter is consumed, and ?d= and the hash survive;
 *   - no payload (an id the server did not resolve) flies nowhere and opens
 *     nothing, but still leaves the address bar clean.
 *
 * The MapLibre stub is the one test_map_resort_deep_link.js boots with.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_weather_core.js';
import { loadMapBundle } from './_load_map_bundle.js';

const MONT_FORT = [7.31855, 46.08009];
const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/**
 * MapLibre stub recording camera moves.
 *
 * @param {object} record - Collector for `flyTo` calls and mounted popups.
 * @returns {object} The stub map.
 */
function stubMapLibre(record) {
  const handlers = {};
  const layouts = new Map();
  const filters = new Map();
  const map = {
    on: (ev, a, b) => {
      (handlers[ev] ||= []).push(typeof a === 'function' ? a : b);
    },
    // Load-bearing for this suite: the deep link unbinds its own
    // 'sourcedata' listener, and a no-op off() would let a second event run
    // it again — the exact defect the once-only case is written against.
    off: (ev, fn) => {
      handlers[ev] = (handlers[ev] || []).filter((h) => h !== fn);
    },
    once: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (layouts.has(id) ? { id } : null),
    getFilter: (id) => filters.get(id) ?? null,
    getLayoutProperty: (id, prop) => (layouts.get(id) || {})[prop],
    getPaintProperty: () => undefined,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: () => null,
    addSource: () => {},
    addLayer: (def) => {
      layouts.set(def.id, { ...(def.layout || {}) });
      if (def.filter !== undefined) filters.set(def.id, def.filter);
    },
    removeLayer: (id) => {
      layouts.delete(id);
    },
    removeSource: () => {},
    // installFavouritesLayer raises its pin layer above the choropleth on
    // every install; without this the throw lands inside the lazy-load
    // promise, which map.js swallows, and the layer silently never appears.
    moveLayer: () => {},
    setLayoutProperty: (id, prop, value) => {
      const layout = layouts.get(id) || {};
      layout[prop] = value;
      layouts.set(id, layout);
    },
    setPaintProperty: () => {},
    setFilter: (id, filter) => {
      filters.set(id, filter);
    },
    setFeatureState: () => {},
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
    flyTo: (options) => {
      record.flights.push(options);
    },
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
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      const popup = {
        setLngLat(lngLat) { popup.lngLat = lngLat; return popup; },
        setHTML(html) { popup.html = html; return popup; },
        setDOMContent(node) { popup.node = node; return popup; },
        addTo() { record.popups.push(popup); return popup; },
        on() { return popup; },
        remove() {},
      };
      return popup;
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

/**
 * The DOM map.js's boot reads.
 *
 * @param {boolean} eligible - Value for `data-favourites-eligible`.
 * @returns {void}
 */
function buildFixture(eligible) {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
         data-resorts-url="/api/resorts.json"
         data-favourites-url="/favourites/favourites.geojson"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-favourites-eligible="${eligible}"
         data-default-basemap-key="openfreemap_liberty"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

/** Poll `predicate` until it holds or the budget runs out. */
async function waitFor(predicate, timeoutMs = 1000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return predicate();
}

/**
 * Boot the map bundle at `url`, with or without the server's payload.
 *
 * @param {string} url - The address the map boots at.
 * @param {?object} payload - The #map-weather-deep-link JSON, or null.
 * @returns {Promise<object>} The stub map and what it recorded.
 */
async function bootAt(url, payload) {
  window.history.replaceState({}, '', url);
  buildFixture(true);
  if (payload) {
    const el = document.createElement('script');
    el.id = 'map-weather-deep-link';
    el.type = 'application/json';
    el.textContent = JSON.stringify(payload);
    document.body.appendChild(el);
  }
  const record = { flights: [], popups: [] };
  const mapStub = stubMapLibre(record);
  vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
    ok: true, json: () => Promise.resolve(EMPTY_FC),
  })));
  window.pwaWeatherDetail = { open: vi.fn(), close: () => {}, isOpen: () => true, point: () => null };
  vi.resetModules();
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  await new Promise((resolve) => setTimeout(resolve, 30));
  return { map: mapStub, ...record };
}

afterAll(() => {
  vi.unstubAllGlobals();
  delete window.pwaWeatherDetail;
  delete globalThis.maplibregl;
  window.history.replaceState({}, '', '/');
});

beforeEach(() => {
  localStorage.clear();
});

describe('?weather=<short_id>', () => {
  it('flies to the point and opens its sheet, with no weather layer', async () => {
    const { map, flights } = await bootAt(
      '/map/?weather=vtPEc23P-_0',
      { short_id: 'vtPEc23P-_0', lng: MONT_FORT[0], lat: MONT_FORT[1] },
    );
    expect(map.getLayer('weather-point')).toBeNull();
    expect(flights[flights.length - 1].center).toEqual(MONT_FORT);
    expect(window.pwaWeatherDetail.open).toHaveBeenCalledTimes(1);
    const [shortId, , lngLat] = window.pwaWeatherDetail.open.mock.calls[0];
    expect(shortId).toBe('vtPEc23P-_0');
    expect(lngLat).toEqual(MONT_FORT);
  });

  it('opens the sheet on the day the map shows', async () => {
    await bootAt(
      '/map/?weather=vtPEc23P-_0&d=2026-02-16',
      { short_id: 'vtPEc23P-_0', lng: MONT_FORT[0], lat: MONT_FORT[1] },
    );
    expect(window.pwaWeatherDetail.open.mock.calls[0][1]).toBe('2026-02-16');
  });

  it('consumes the parameter and keeps the rest of the address', async () => {
    await bootAt(
      '/map/?weather=vtPEc23P-_0&d=2026-02-16#CH-4115',
      { short_id: 'vtPEc23P-_0', lng: MONT_FORT[0], lat: MONT_FORT[1] },
    );
    expect(window.location.search).toBe('?d=2026-02-16');
    expect(window.location.hash).toBe('#CH-4115');
  });

  it('opens nothing for an id the server did not resolve', async () => {
    const { flights } = await bootAt('/map/?weather=nowhere', null);
    expect(window.pwaWeatherDetail.open).not.toHaveBeenCalled();
    expect(flights.filter((f) => f.center && f.center[0] === MONT_FORT[0])).toEqual([]);
    expect(window.location.search).toBe('');
  });
});
