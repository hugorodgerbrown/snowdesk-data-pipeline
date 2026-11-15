/*
 * tests/js/test_map_selected_resort.js — the one resort the reader asked
 * for is drawn as a single pin, and only while its sheet is open
 * (SNOW-1504, static/js/map.js).
 *
 * Resorts are not a map layer any more
 * (docs/decisions/resorts-are-not-a-map-layer.md): the resorts layers draw
 * the reader's saved resorts and the one they asked for, nothing else, and
 * no switch is stored. This suite picks a resort in search and checks:
 *
 *   - both resorts-pin and resorts-label are filtered to that slug and the
 *     saved ones, so an unrelated resort's dot and name stay off the map;
 *   - nothing writes the old `snowdesk.map.overlay.resorts` preference;
 *   - closing the place sheet, or opening a favourite or a location from
 *     the resort's sheet, drops the pin;
 *   - a saved resort stays drawn through all of it.
 *
 * The place sheet is a stub that says what the real one says
 * (`snowdesk:place-sheet-changed`, test_map_place_sheet.js covers that
 * side). Boots map.js in jsdom the way test_map_pinned_resorts.js does,
 * whose stub this copies.
 */

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const REGION_ID = 'CH-4115';

/** One region, whose resorts search lists by name. */
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'Polygon',
        coordinates: [[[7, 46], [7.5, 46], [7.5, 46.3], [7, 46.3], [7, 46]]],
      },
      properties: { id: REGION_ID, name: 'Val de Bagnes', country: 'CH' },
    },
  ],
};

/** /api/resorts.json — the resort names search indexes, per region. */
const RESORTS_BY_REGION = { [REGION_ID]: ['Zermatt', 'Saas-Fee'] };

const point = (id, name, coordinates) => ({
  type: 'Feature',
  geometry: { type: 'Point', coordinates },
  properties: { id, name, region_id: REGION_ID, tier: 'CORE' },
});

const RESORTS_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    point('verbier', 'Verbier', [7.22, 46.1]),
    point('zermatt', 'Zermatt', [7.75, 46.02]),
    point('saas-fee', 'Saas-Fee', [7.93, 46.11]),
  ],
};

/** Verbier is saved. */
const FAVOURITES_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [7.22, 46.1] },
      properties: { uuid: 'f-1', name: 'Verbier', resort_slug: 'verbier' },
    },
  ],
};

const EMPTY_FC = { type: 'FeatureCollection', features: [] };
const RESORTS_KEY = 'snowdesk.map.overlay.resorts';

/**
 * Minimal MapLibre stub tracking per-layer `layout` and `filter`.
 *
 * @returns {object} The stub map.
 */
function stubMapLibre() {
  const handlers = {};
  const layouts = new Map();
  const filters = new Map();
  const map = {
    on: (ev, a, b) => {
      (handlers[ev] ||= []).push(typeof a === 'function' ? a : b);
    },
    once: () => {},
    off: () => {},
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
      filters.delete(id);
    },
    removeSource: () => {},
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
    getCanvas: () => ({
      style: {},
      clientWidth: 800,
      clientHeight: 600,
      getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 600 }),
    }),
    getPadding: () => ({}),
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
      return { setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }), remove: () => {} };
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

/** The DOM map.js's boot reads, search included. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-favourites-url="/favourites/favourites.geojson"
         data-favourites-eligible="true"
         data-default-basemap-key="openfreemap_liberty"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

/**
 * The place sheet, saying what the real one says on every open and close.
 *
 * @returns {object} The stub, its `open` a spy.
 */
function stubPlaceSheet() {
  const announce = (detail) => document.dispatchEvent(
    new CustomEvent('snowdesk:place-sheet-changed', { detail }),
  );
  return {
    open: vi.fn((next) => {
      announce({ kind: next.kind, id: String(next.id) });
      return true;
    }),
    close: vi.fn(() => announce(null)),
    isOpen: () => true,
    point: () => null,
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

/** The slugs a resort layer's filter draws. */
function drawn(map, layer) {
  const filter = map.getFilter(layer);
  expect(filter.slice(0, 2)).toEqual(['in', ['get', 'id']]);
  return [...filter[2][1]].sort();
}

/** Type `query` into search and pick the top row, as Enter does. */
function pick(query) {
  const input = /** @type {HTMLInputElement} */ (document.getElementById('search-input'));
  input.value = query;
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
}

let mapStub;

beforeAll(async () => {
  localStorage.clear();
  // The favourites overlay off: a saved resort is drawn without it.
  localStorage.setItem('snowdesk.map.overlay.favourites', 'false');
  buildFixture();
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const href = String(url);
      let body = EMPTY_FC;
      if (href.includes('regions.geojson') && href.includes('country=ch')) body = REGIONS_GEOJSON;
      else if (href.includes('resorts.geojson')) body = RESORTS_GEOJSON;
      else if (href.includes('resorts.json')) body = RESORTS_BY_REGION;
      else if (href.includes('favourites')) body = FAVOURITES_GEOJSON;
      else if (href.includes('ratings')) body = {};
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );
  window.pwaPlaceSheet = stubPlaceSheet();

  mapStub = stubMapLibre();

  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  // The saved resort brings the resorts layers in by itself.
  await waitFor(() => !!mapStub.getLayer('resorts-label')
    && drawn(mapStub, 'resorts-pin').includes('verbier'));
});

beforeEach(() => {
  window.pwaPlaceSheet.close();
  window.pwaPlaceSheet.open.mockClear();
});

afterAll(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  delete window.pwaPlaceSheet;
  delete globalThis.maplibregl;
});

describe('a resort picked in search', () => {
  it('draws that resort and the saved ones, on both layers, and no other', async () => {
    expect(drawn(mapStub, 'resorts-pin')).toEqual(['verbier']);

    pick('Zermatt');
    expect(await waitFor(() => window.pwaPlaceSheet.open.mock.calls.length > 0)).toBe(true);

    expect(window.pwaPlaceSheet.open).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'resort', id: 'zermatt' }),
    );
    for (const layer of ['resorts-pin', 'resorts-label']) {
      expect(drawn(mapStub, layer)).toEqual(['verbier', 'zermatt']);
      expect(drawn(mapStub, layer)).not.toContain('saas-fee');
      expect(mapStub.getLayoutProperty(layer, 'visibility')).toBe('visible');
    }
  });

  it('never writes the old resorts switch', async () => {
    pick('Zermatt');
    expect(await waitFor(() => window.pwaPlaceSheet.open.mock.calls.length > 0)).toBe(true);

    expect(localStorage.getItem(RESORTS_KEY)).toBeNull();
  });

  it('drops the pin when the place sheet closes, and keeps the saved one', async () => {
    pick('Zermatt');
    expect(await waitFor(() => drawn(mapStub, 'resorts-pin').includes('zermatt'))).toBe(true);

    window.pwaPlaceSheet.close();

    for (const layer of ['resorts-pin', 'resorts-label']) {
      expect(drawn(mapStub, layer)).toEqual(['verbier']);
    }
  });

  it.each([
    ['a favourite', { kind: 'favourite', id: 'f-2' }],
    ['a location', { kind: 'location', id: 'here' }],
  ])('drops the pin when %s opens straight from its sheet', async (_label, next) => {
    pick('Zermatt');
    expect(await waitFor(() => drawn(mapStub, 'resorts-pin').includes('zermatt'))).toBe(true);

    window.pwaPlaceSheet.open(next);

    for (const layer of ['resorts-pin', 'resorts-label']) {
      expect(drawn(mapStub, layer)).toEqual(['verbier']);
    }
  });

  it('moves the one pin to the next resort picked', async () => {
    pick('Zermatt');
    expect(await waitFor(() => drawn(mapStub, 'resorts-pin').includes('zermatt'))).toBe(true);

    pick('Saas-Fee');
    expect(await waitFor(() => drawn(mapStub, 'resorts-pin').includes('saas-fee'))).toBe(true);

    expect(drawn(mapStub, 'resorts-pin')).toEqual(['saas-fee', 'verbier']);
    expect(drawn(mapStub, 'resorts-label')).toEqual(['saas-fee', 'verbier']);
  });

  it('keeps a saved resort drawn when it is the one picked and its sheet closes', async () => {
    document.dispatchEvent(new CustomEvent('snowdesk:resort-open', { detail: { slug: 'verbier' } }));
    expect(drawn(mapStub, 'resorts-pin')).toEqual(['verbier']);

    window.pwaPlaceSheet.close();

    expect(drawn(mapStub, 'resorts-pin')).toEqual(['verbier']);
    expect(drawn(mapStub, 'resorts-label')).toEqual(['verbier']);
  });
});
