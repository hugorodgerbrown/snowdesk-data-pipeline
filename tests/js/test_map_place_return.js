/*
 * tests/js/test_map_place_return.js — a place comes back once the phone
 * panel that covered it closes (SNOW-1759, static/js/map.js).
 *
 * phone_tabs.js sends `snowdesk:place-return` with what the place sheet was
 * showing. Pinned here: each kind opens by the path that marks it on the
 * map, and the camera does not move.
 *
 * The MapLibre stub is the one the address suite boots with
 * (test_map_address_sync.js), recording every camera move.
 */

import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

/** A square region feature in the regions feed's shape. */
const region = (id, lng, lat) => ({
  type: 'Feature',
  geometry: {
    type: 'Polygon',
    coordinates: [[[lng, lat], [lng + 0.2, lat], [lng + 0.2, lat + 0.2], [lng, lat + 0.2], [lng, lat]]],
  },
  properties: { id, name: id },
});
const fc = (...features) => ({ type: 'FeatureCollection', features });
const CH_REGIONS = fc(region('CH-4115', 7.2, 46.0), region('CH-4116', 7.5, 46.0));
const EMPTY_FC = fc();
const TODAY = '2026-12-24';

/**
 * MapLibre stub recording camera moves.
 *
 * @param {object} record - Collector for every camera move.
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
    removeLayer: (id) => { layouts.delete(id); },
    removeSource: () => {},
    moveLayer: () => {},
    setLayoutProperty: (id, prop, value) => {
      const layout = layouts.get(id) || {};
      layout[prop] = value;
      layouts.set(id, layout);
    },
    setPaintProperty: () => {},
    setFilter: (id, filter) => { filters.set(id, filter); },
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
    fitBounds: (bounds) => { record.moves.push(bounds); },
    easeTo: () => { record.moves.push('ease'); },
    flyTo: () => { record.moves.push('fly'); },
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
        setLngLat() { return popup; },
        setHTML() { return popup; },
        setDOMContent() { return popup; },
        addTo() { return popup; },
        on() { return popup; },
        remove() {},
      };
      return popup;
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    Marker: function () {
      const marker = { setLngLat() { return marker; }, addTo() { return marker; }, remove() {} };
      return marker;
    },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

/** The DOM map.js's boot reads. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2027-05-31"></div>
    <div id="season-scrubber"
         data-today="${TODAY}"
         data-today-pct="50"
         data-season-start="2026-11-01"
         data-season-end="2027-05-31"
         data-state="loading">
      <div class="season-scrubber-track"><div class="season-scrubber-thumb"></div></div>
      <div class="season-scrubber-loading"></div>
    </div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

/*
 * Each test boots a fresh bundle, and a booted bundle's document and
 * window listeners outlive its test: the last boot's map would answer this
 * boot's events too. Every listener added while a test runs is recorded
 * and taken off after it.
 */
const added = [];
for (const target of [document, window]) {
  const add = target.addEventListener.bind(target);
  target.addEventListener = (type, fn, opts) => {
    added.push([target, type, fn, opts]);
    return add(type, fn, opts);
  };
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

/** Boot the map bundle at `url` with Switzerland's regions. */
async function bootAt(url) {
  window.history.replaceState({}, '', url);
  buildFixture();
  const record = { moves: [], announced: [] };
  const mapStub = stubMapLibre(record);
  const answer = (body) => ({ ok: true, json: () => Promise.resolve(body) });
  vi.stubGlobal('fetch', vi.fn((input) => {
    const href = String(input);
    if (href.startsWith('/api/ratings/')) return Promise.resolve(answer({ [TODAY]: { 'CH-4115': 2 } }));
    if (href.startsWith('/api/regions.geojson') && !/country=(fr|at|it)/.test(href)) {
      return Promise.resolve(answer(CH_REGIONS));
    }
    return Promise.resolve(answer(EMPTY_FC));
  }));
  document.addEventListener('snowdesk:region-selected', (ev) => {
    record.announced.push(ev.detail.region_id);
  });
  vi.resetModules();
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/country_load_core.js');
  await import('../../static/js/scrubber_core.js');
  await import('../../static/js/calendar_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  await waitFor(() => record.announced.includes('CH-4115') || !location.hash, 1000);
  await new Promise((resolve) => setTimeout(resolve, 30));
  return { map: mapStub, record };
}

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  for (const [target, type, fn, opts] of added.splice(0)) target.removeEventListener(type, fn, opts);
});

afterAll(() => {
  delete globalThis.maplibregl;
  window.history.replaceState({}, '', '/');
});

describe('a place coming back', () => {
  const back = (detail) => document.dispatchEvent(new CustomEvent('snowdesk:place-return', { detail }));

  it.each([
    [
      'a resort',
      { kind: 'resort', id: 'verbier', name: 'Verbier', lngLat: [7.2, 46.1] },
      { kind: 'resort', id: 'verbier', name: 'Verbier', lngLat: [7.2, 46.1] },
    ],
    [
      'a listed place',
      { kind: 'place', id: 'Br5sN', name: 'Bruson', lngLat: [7.22, 46.06] },
      { kind: 'place', id: 'Br5sN', name: 'Bruson', lngLat: [7.22, 46.06] },
    ],
    [
      'a saved pin, with all it was opened with',
      { kind: 'favourite', id: 'abc', name: 'Lac', createdAt: '2026-10-19', lngLat: [7.3, 46.2] },
      { kind: 'favourite', id: 'abc', name: 'Lac', createdAt: '2026-10-19', lngLat: [7.3, 46.2] },
    ],
    [
      'your location',
      { kind: 'location', id: 'me', lat: 46.1, lon: 7.2, altitude: 1500, lngLat: [7.2, 46.1] },
      { kind: 'location', id: 'me', lat: 46.1, lon: 7.2, altitude: 1500, lngLat: [7.2, 46.1] },
    ],
  ])('opens %s, and the map stays put', async (_name, place, opened) => {
    const { record } = await bootAt('/map/');
    window.pwaPlaceSheet = { open: vi.fn(() => true), close: vi.fn(), isOpen: () => false };
    record.moves.length = 0;
    back(place);
    expect(window.pwaPlaceSheet.open.mock.calls).toEqual([[opened]]);
    expect(record.moves).toEqual([]);
    delete window.pwaPlaceSheet;
  });

  it('draws the resort it brings back', async () => {
    const { map } = await bootAt('/map/');
    window.pwaPlaceSheet = { open: vi.fn(() => true), close: vi.fn(), isOpen: () => false };
    const filtered = vi.spyOn(map, 'setFilter');
    map.addLayer({ id: 'resorts-pin' });
    back({ kind: 'resort', id: 'verbier', name: 'Verbier', lngLat: [7.2, 46.1] });
    expect(JSON.stringify(filtered.mock.calls)).toContain('verbier');
    delete window.pwaPlaceSheet;
  });
});
