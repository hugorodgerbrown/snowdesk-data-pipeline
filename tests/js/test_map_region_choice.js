/*
 * tests/js/test_map_region_choice.js — the ways to choose a region
 * (static/js/map.js).
 *
 *   - a tap on a region selects it, with the pointer and the double-click
 *     zoom, and a resort over it still wins;
 *   - a search pick, `snowdesk:region-open`, a hash and a field-observation
 *     pin select the region too.
 *
 * map.js is booted on the tests/js/test_map_rest_zone_tap.js harness, with
 * one region in the regions feed so a selection has something to select.
 */

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_overlay_exclusivity.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { installRouteRailStub } from './_route_rail_stub.js';

const EMPTY_FC = { type: 'FeatureCollection', features: [] };
const REGION_ID = 'CH-4224';

/** One region, as /api/regions.geojson emits it. */
const REGIONS_GEOJSON = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      properties: { id: REGION_ID, name: 'Verbier' },
      geometry: {
        type: 'Polygon',
        coordinates: [[[7.0, 46.0], [7.01, 46.0], [7.01, 46.01], [7.0, 46.01], [7.0, 46.0]]],
      },
    },
  ],
};

/** A field-observation pin inside the region (SNOW-1291). */
const REPORT = {
  layer: { id: 'community-reports-point' },
  geometry: { type: 'Point', coordinates: [7.005, 46.005] },
  properties: {
    region_id: REGION_ID,
    submission: 'sub-1',
    types: '["whumpf"]',
    type_labels: '["Whumpf"]',
  },
};

const RESORT = {
  layer: { id: 'resorts-pin' },
  geometry: { type: 'Point', coordinates: [7.005, 46.005] },
  properties: { id: 'verbier', name: 'Verbier' },
};

/** What the next tap lands on, every layer at once. */
let hitFeatures = [];
/** The layers each hit-test asked about, this test. */
let asked = [];

/** A MapLibre stub whose hit-test answers only for the layers asked about. */
function stubMapLibre() {
  const handlers = {};
  const present = new Set(['resorts-pin', 'regions-fill', 'community-reports-point']);
  const canvas = { style: {}, clientWidth: 100, clientHeight: 100 };
  const map = {
    on: (event, layerOrHandler, maybeHandler) => {
      if (typeof layerOrHandler === 'function') {
        (handlers[event] ||= []).push(layerOrHandler);
      } else if (typeof maybeHandler === 'function') {
        (handlers[`${event}:${layerOrHandler}`] ||= []).push(maybeHandler);
      }
    },
    once: () => {},
    off: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (present.has(id) ? { id } : null),
    getFilter: () => null,
    getLayoutProperty: () => 'visible',
    getPaintProperty: () => undefined,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: () => null,
    addSource: () => {},
    addLayer: () => {},
    removeLayer: () => {},
    removeSource: () => {},
    moveLayer: () => {},
    setLayoutProperty: () => {},
    setPaintProperty: () => {},
    setFilter: () => {},
    setFeatureState: () => {},
    removeFeatureState: () => {},
    setStyle: () => {},
    isStyleLoaded: () => true,
    getStyle: () => ({ layers: [], sources: {} }),
    getCanvas: () => canvas,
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
    getCenter: () => ({ lng: 7.005, lat: 46.005 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 7.005, lat: 46.005 }),
    queryRenderedFeatures: (_point, options) => {
      const layers = (options && options.layers) || [];
      asked.push(...layers);
      return hitFeatures.filter((f) => layers.includes(f.layer.id));
    },
    resize: () => {},
    handlers,
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      const popup = {
        setHTML: () => popup,
        setDOMContent: () => popup,
        setLngLat: () => popup,
        addTo: () => popup,
        getElement: () => document.createElement('div'),
        on: () => {},
        remove: () => {},
      };
      return popup;
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
  };
  return map;
}

let mapStub;
/** The region feature map.js built from the feed. */
let regionHit;
/** Every snowdesk:region-selected map.js announced, this test. */
let regionEvents = [];
/** One log, in order: 'focus:<submission>' and each region id selected. */
let log = [];
document.addEventListener('snowdesk:region-selected', (event) => {
  regionEvents.push(event.detail);
  if (event.detail.region_id) log.push(event.detail.region_id);
});
document.addEventListener('snowdesk:observation-focus', (event) => {
  log.push(`focus:${event.detail.submission}`);
});

/** Tap the map once, on whatever `hitFeatures` holds. */
function tapTheMap() {
  asked = [];
  for (const handler of mapStub.handlers.click || []) {
    handler({
      point: { x: 10, y: 10 },
      lngLat: { lng: 7.005, lat: 46.005 },
      originalEvent: { target: document.body },
    });
  }
}

/** The region ids map.js selected, in order. */
const selected = () => regionEvents.map((d) => d.region_id);

/**
 * Drop whatever region is selected. A deselect
 * pops the history entry the selection pushed, and the selection clears
 * on the popstate that follows, so this waits for it.
 */
async function deselect() {
  hitFeatures = [];
  tapTheMap();
  await new Promise((resolve) => setTimeout(resolve, 20));
}

/** Pick the region from search, as a typed name and Enter do. */
function searchPick() {
  const input = document.getElementById('search-input');
  input.value = 'Verbier';
  input.dispatchEvent(new Event('input'));
  input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter' }));
}

beforeAll(async () => {
  localStorage.clear();
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-favourites-url="/favourites/favourites.geojson"
         data-routes-url="/routes/routes.geojson"
         data-routes-eligible="true"
         data-ski-routes-eligible="true"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  vi.stubGlobal('fetch', vi.fn((url) => {
    const body = String(url).includes('regions.geojson') ? REGIONS_GEOJSON : EMPTY_FC;
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  }));
  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/map_sheet.js');
  await import('../../static/js/community_reports_core.js');
  installRouteRailStub();
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  const feature = REGIONS_GEOJSON.features[0];
  regionHit = {
    layer: { id: 'regions-fill' },
    id: feature.id,
    geometry: feature.geometry,
    properties: feature.properties,
  };
});

afterAll(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  delete globalThis.maplibregl;
  delete window.pwaPlaceSheet;
});

beforeEach(async () => {
  await deselect();
  regionEvents = [];
  log = [];
  window.pwaPlaceSheet = { open: vi.fn(() => true), close: vi.fn(), isOpen: () => true };
});

describe('the boot', () => {
  it('reads the region from the feed', () => {
    expect(regionHit.id).not.toBeUndefined();
  });
});

describe('a tap', () => {
  it('selects the region', () => {
    hitFeatures = [regionHit];
    tapTheMap();
    expect(asked).toContain('regions-fill');
    expect(selected()).toEqual([REGION_ID]);
  });

  it('still opens a resort over a region', () => {
    hitFeatures = [RESORT, regionHit];
    tapTheMap();
    expect(window.pwaPlaceSheet.open).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'resort', id: 'verbier' }),
    );
    expect(selected()).toEqual([]);
  });

  it('gives the pointer and the double-click zoom over a region', () => {
    const canvas = mapStub.getCanvas();
    hitFeatures = [regionHit];
    canvas.style.cursor = '';
    hoverTheMap();
    expect(canvas.style.cursor).toBe('pointer');
    const dbl = { preventDefault: vi.fn(), features: [regionHit] };
    for (const fn of mapStub.handlers['dblclick:regions-fill']) fn(dbl);
    expect(dbl.preventDefault).toHaveBeenCalled();
  });
});

/**
 * Move the mouse over the map, and let the pointer's frame run now.
 *
 * SNOW-1585: the pointer asks the click's own resolver on mousemove, once
 * per animation frame, rather than on a per-layer mouseenter.
 */
function hoverTheMap() {
  const raf = vi.spyOn(window, 'requestAnimationFrame').mockImplementation((fn) => {
    fn(0);
    return 0;
  });
  try {
    for (const fn of mapStub.handlers.mousemove || []) {
      fn({ point: { x: 10, y: 10 }, originalEvent: { target: document.body } });
    }
  } finally {
    raf.mockRestore();
  }
}

describe('a region chosen another way', () => {
  it('selects from search', () => {
    searchPick();
    expect(log).toEqual([REGION_ID]);
  });

  it('selects from a region row', () => {
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', {
      detail: { region_id: REGION_ID },
    }));
    expect(log).toEqual([REGION_ID]);
  });

  it('selects from a hash', () => {
    // Pushed, as editing the fragment in the address bar does.
    history.pushState(null, '', `${location.pathname}#${REGION_ID}`);
    window.dispatchEvent(new HashChangeEvent('hashchange'));
    expect(log).toEqual([REGION_ID]);
  });

  it('focuses and selects from a field observation', () => {
    hitFeatures = [REPORT];
    tapTheMap();
    expect(log).toEqual(['focus:sub-1', REGION_ID]);
  });
});
