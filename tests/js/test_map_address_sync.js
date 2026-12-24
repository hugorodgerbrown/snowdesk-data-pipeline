/*
 * tests/js/test_map_address_sync.js — the map's address follows what is
 * open on it (SNOW-1744, static/js/map.js with map_address_core.js).
 *
 * A region selection writes its hash; a resort's place sheet or a weather
 * point's sheet opening now writes ?resort= or ?weather= in its place,
 * unselects the region and adds no history step, and a close takes its
 * parameter out again. Cases:
 *
 *   - a resort opening over a selected region names the resort, drops the
 *     hash and announces no region;
 *   - a weather sheet opening does the same with ?weather=;
 *   - a region selection after a resort drops ?resort=;
 *   - each close drops only its own parameter, and keeps ?d=;
 *   - neither point adds a history entry.
 *
 * The MapLibre stub is the one the region deep-link suite boots with.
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
 * MapLibre stub recording fits.
 *
 * @param {object} record - Collector for `fitBounds` calls.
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
    fitBounds: (bounds) => { record.fits.push(bounds); },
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
  const record = { fits: [], announced: [] };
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

/** Say that the place sheet now shows `detail`, as map_place_sheet.js does. */
const placeSheet = (detail) => document.dispatchEvent(
  new CustomEvent('snowdesk:place-sheet-changed', { detail }),
);
/** Say that the weather sheet now shows `detail`, as map_weather_detail.js does. */
const weatherSheet = (detail) => document.dispatchEvent(
  new CustomEvent('snowdesk:weather-sheet-changed', { detail }),
);
/** The address as the bar shows it, minus the origin. */
const address = () => location.pathname + location.search + location.hash;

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

describe('the map address', () => {
  it('names a resort that opens over a selected region, and unselects the region', async () => {
    const { record } = await bootAt('/map/?d=2026-12-24#CH-4115');
    expect(record.announced).toContain('CH-4115');
    const pushes = vi.spyOn(window.history, 'pushState');
    placeSheet({ kind: 'resort', id: 'verbier' });
    expect(address()).toBe('/map/?d=2026-12-24&resort=verbier');
    expect(record.announced.at(-1)).toBeNull();
    expect(pushes).not.toHaveBeenCalled();
  });

  it('names a weather point that opens, and drops a resort the address named', async () => {
    await bootAt('/map/');
    placeSheet({ kind: 'resort', id: 'verbier' });
    const pushes = vi.spyOn(window.history, 'pushState');
    weatherSheet({ shortId: 'vtPEc23P-_0' });
    placeSheet(null);
    expect(address()).toBe('/map/?weather=vtPEc23P-_0');
    expect(pushes).not.toHaveBeenCalled();
  });

  it('keeps a resort when the weather sheet it replaced closes after it opens', async () => {
    await bootAt('/map/');
    weatherSheet({ shortId: 'vtPEc23P-_0' });
    placeSheet({ kind: 'resort', id: 'verbier' });
    weatherSheet(null);
    expect(address()).toBe('/map/?resort=verbier');
  });

  it('drops a resort when a region is selected after it', async () => {
    await bootAt('/map/?d=2026-12-24');
    placeSheet({ kind: 'resort', id: 'verbier' });
    placeSheet(null);
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', { detail: { region_id: 'CH-4116' } }));
    await waitFor(() => location.hash === '#CH-4116');
    expect(address()).toBe('/map/?d=2026-12-24#CH-4116');
  });

  // Codex's PR review: the entry a region is pushed over is the one Back
  // returns to, and nothing reopens a point there, so it must not name one.
  it('leaves no point in the entry Back returns to when a region opens over it', async () => {
    await bootAt('/map/?d=2026-12-24');
    weatherSheet({ shortId: 'vtPEc23P-_0' });
    const before = [];
    const push = window.history.pushState.bind(window.history);
    vi.spyOn(window.history, 'pushState').mockImplementation((...args) => {
      before.push(address());
      return push(...args);
    });
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', { detail: { region_id: 'CH-4116' } }));
    await waitFor(() => location.hash === '#CH-4116');
    expect(before).toEqual(['/map/?d=2026-12-24']);
    expect(address()).toBe('/map/?d=2026-12-24#CH-4116');
  });

  it('takes a closed sheet out of the address and keeps the day', async () => {
    await bootAt('/map/?d=2026-12-24');
    placeSheet({ kind: 'resort', id: 'verbier' });
    placeSheet(null);
    expect(address()).toBe('/map/?d=2026-12-24');
    weatherSheet({ shortId: 'abc' });
    weatherSheet(null);
    expect(address()).toBe('/map/?d=2026-12-24');
  });

  it('leaves a selected region alone when a sheet that named nothing closes', async () => {
    await bootAt('/map/#CH-4115');
    placeSheet(null);
    weatherSheet(null);
    expect(address()).toBe('/map/#CH-4115');
  });

  it('names a saved pin by nothing: a pin sheet drops the resort and writes no point', async () => {
    await bootAt('/map/');
    placeSheet({ kind: 'resort', id: 'verbier' });
    placeSheet({ kind: 'favourite', id: 'a-uuid' });
    expect(address()).toBe('/map/');
  });
});
