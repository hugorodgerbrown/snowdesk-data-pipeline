/*
 * tests/js/test_map_route_upload_guest.js — a route carried over from the GPX
 * Explorer, on a guest's map (SNOW-1762).
 *
 * test_map_route_upload.js's viewer has an account and saves it there. A
 * guest keeps it on their device: the rail's Save asks window.pwaSavedRoutes
 * (stubbed; test_device_routes.js covers the real one), and posts nothing.
 *
 * Its own file because map.js reads who is looking once, as it boots.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_overlay_exclusivity.js';
import '../../static/js/share.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { installRouteRailStub } from './_route_rail_stub.js';

const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/** The screen row the pending line is drawn across, in pixels. */
const LINE_Y = 16;

/** The pending upload as apps/routes/views.py `_upload_feature` sends it. */
const UPLOAD_PROPS = {
  token: 'upload',
  pending: true,
  upload: true,
  name: 'Mont Fort',
  distance_m: 6100,
  ascent_m: 800,
  descent_m: 0,
  duration_s: null,
  bounds: [7.3, 46.08, 7.32, 46.1],
};

const ROUTES_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: [[7.3, 46.08, 2200], [7.31, 46.09, 2600], [7.32, 46.1, 3000]],
      },
      properties: UPLOAD_PROPS,
    },
  ],
};

/** The pending upload as a tapped (tile-clipped) feature. */
const PENDING_FEATURE = {
  layer: { id: 'routes-line' },
  geometry: { type: 'LineString', coordinates: [[7.3, 46.08], [7.32, 46.1]] },
  properties: { ...UPLOAD_PROPS, bounds: JSON.stringify(UPLOAD_PROPS.bounds) },
};

/** Opened by the popup stub; unused here but read by the copied stub. */
const popupNodes = [];

/** Every addLayer spec map.js asked for, by id. */
const addedLayers = {};

/** Layers the stub pretends are installed. */
let installedLayers = new Set();

/**
 * Minimal MapLibre stub. See test_map_route_tap.js for the hit-test model.
 *
 * @returns {object} The map stub.
 */
function stubMapLibre() {
  const handlers = {};
  const sources = {};
  const map = {
    on: (event, layerOrHandler, maybeHandler) => {
      if (typeof layerOrHandler === 'function') {
        (handlers[event] ||= []).push(layerOrHandler);
      } else if (typeof maybeHandler === 'function') {
        (handlers[`${event}:${layerOrHandler}`] ||= []).push(maybeHandler);
      }
    },
    once: () => {},
    off: (event, handler) => {
      const list = handlers[event] || [];
      const at = list.indexOf(handler);
      if (at !== -1) list.splice(at, 1);
    },
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (installedLayers.has(id) ? { id } : null),
    getFilter: () => null,
    getLayoutProperty: () => 'visible',
    getPaintProperty: () => undefined,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: (id) => sources[id] || null,
    addSource: (id, spec) => { sources[id] = Object.assign({ setData: () => {} }, spec); },
    addLayer: (spec) => {
      addedLayers[spec.id] = spec;
      installedLayers.add(spec.id);
    },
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
    getCanvas: () => ({ style: {} }),
    getContainer: () => document.getElementById('map'),
    loaded: () => true,
    areTilesLoaded: () => true,
    listImages: () => [],
    hasImage: () => true,
    addImage: () => {},
    triggerRepaint: () => {},
    fitBounds: vi.fn(),
    easeTo: () => {},
    flyTo: () => {},
    getZoom: () => 8,
    getCenter: () => ({ lng: 7, lat: 46 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 7, lat: 46 }),
    queryRenderedFeatures: (geometry, options) => {
      const layers = (options && options.layers) || [];
      if (!layers.includes('routes-line')) return [];
      if (Array.isArray(geometry)) {
        const [[, y1], [, y2]] = geometry;
        const covers = Math.min(y1, y2) <= LINE_Y && LINE_Y <= Math.max(y1, y2);
        return covers ? [PENDING_FEATURE] : [];
      }
      return geometry.y === LINE_Y ? [PENDING_FEATURE] : [];
    },
    resize: () => {},
    handlers,
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      const popup = {
        setHTML: () => popup,
        setDOMContent: (node) => { popupNodes.push(node); return popup; },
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

/** The DOM map.js's boot reads. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-community-reports-url="/api/community-reports.geojson"
         data-routes-url="/routes/routes.geojson"
         data-routes-eligible="true"
         data-routes-upload-eligible="false"
         data-routes-signin-url="/account/sign-in/"
         data-route-claim-url-template="/routes/partials/share/__TOKEN__/claim/"
         data-route-upload-claim-url="/routes/partials/upload/claim/"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <form hidden><input type="hidden" name="csrfmiddlewaretoken" value="tok"></form>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

let mapStub;
let rail;

/** The rail's open calls made while the arrival was honoured at boot. */
let arrivalOpens = [];

beforeAll(async () => {
  localStorage.clear();
  buildFixture();
  window.history.replaceState(null, '', '/map/?route_upload=1&keep=1');
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => Promise.resolve({
      ok: true,
      json: () => Promise.resolve(
        String(url).includes('routes.geojson') ? ROUTES_FC : EMPTY_FC,
      ),
      text: () => Promise.resolve('<li>saved</li>'),
    })),
  );

  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/elevation_profile_core.js');
  await import('../../static/js/map_sheet.js');
  rail = installRouteRailStub();
  window.pwaSavedRoutes = {
    onDevice: () => true,
    feed: async () => new Response(JSON.stringify(ROUTES_FC)),
    savePending: vi.fn(),
  };
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();

  await window.pwaRoutesOverlay.show();
  await new Promise((resolve) => setTimeout(resolve, 0));
  for (const handler of [...(mapStub.handlers.sourcedata || [])]) {
    handler({ sourceId: 'routes' });
  }
  arrivalOpens = rail.state.calls.slice();
  window.pwaTelemetry = { emit: vi.fn() };
});

describe('the carried-over route on a guest\'s rail', () => {
  const button = () => arrivalOpens[0].options.claim;

  it('offers Save, not a sign-in', () => {
    expect(button().tagName).toBe('BUTTON');
    expect(button().textContent).toBe('Save route');
  });

  it.each([
    ['full', async () => ({ status: 'full', row: null }), /limit/],
    ['out of reach', async () => { throw new TypeError('no signal'); }, /./],
  ])('can be pressed again when the device is %s', async (_when, answer, words) => {
    window.pwaSavedRoutes.savePending.mockImplementation(answer);
    button().click();
    expect(button().disabled).toBe(true);
    await vi.waitFor(() => expect(button().disabled).toBe(false));
    expect(button().textContent).not.toBe('Save route');
    expect(button().textContent).toMatch(words);
  });

  it('is kept on the device, and the rail closes', async () => {
    window.pwaSavedRoutes.savePending.mockResolvedValue({ status: 'saved', row: { id: 'r' } });
    const close = vi.spyOn(window.pwaRouteRail, 'close').mockImplementation(() => {});
    globalThis.fetch.mockClear();
    button().click();
    await vi.waitFor(() => expect(close).toHaveBeenCalledTimes(1));
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
