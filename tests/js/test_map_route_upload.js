/*
 * tests/js/test_map_route_upload.js — a route carried over from the GPX
 * Explorer, on the map (SNOW-1542).
 *
 * The explorer's hand-off lands on `/map/?route_upload=1` with the parsed
 * track in the session; the routes feed then holds a pending feature for it
 * (`token: "upload"`, `pending`, `upload`, no `uuid`). map.js's half of
 * that, asserted here on a signed-in viewer:
 *
 *   - the arrival is consumed: `route_upload` leaves the address bar and
 *     every other parameter stays;
 *   - the route is framed and opened on the rail, as a share link's is;
 *   - the rail's Save posts to routes:upload_claim, not the share claim;
 *   - a Save answered with a tour (SNOW-1562) opens Saved at Trips.
 *
 * The pure halves (the strip, the URL choice) are
 * tests/js/test_route_upload_core.js's. Booting map.js follows
 * tests/js/test_map_route_share.js, whose MapLibre stub this copies.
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
         data-routes-upload-eligible="true"
         data-routes-signin-url="/account/sign-in/"
         data-route-claim-url-template="/routes/partials/share/__TOKEN__/claim/"
         data-route-upload-claim-url="/routes/partials/upload/claim/"
         data-route-upload-signin-url="/account/sign-in/?next=%2Fmap%2F%3Froute_upload%3D1"
         data-default-basemap-key="openfreemap_liberty"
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

describe('arriving on ?route_upload=1', () => {
  it('strips the parameter and keeps the rest', () => {
    expect(window.location.search).not.toContain('route_upload');
    expect(window.location.search).toContain('keep=1');
  });

  it('frames the carried-over route and opens it on the rail', () => {
    expect(mapStub.fitBounds).toHaveBeenCalled();
    expect(mapStub.fitBounds.mock.calls[0][0]).toEqual([[7.3, 46.08], [7.32, 46.1]]);
    expect(arrivalOpens).toHaveLength(1);
    expect(arrivalOpens[0].feature.properties.upload).toBe(true);
  });
});

describe('the carried-over route on the rail', () => {
  it('offers Save, posting to the upload claim', async () => {
    const button = arrivalOpens[0].options.claim;
    expect(button.tagName).toBe('BUTTON');
    expect(button.textContent).toContain('Save route');

    button.click();
    await vi.waitFor(() =>
      expect(globalThis.fetch).toHaveBeenCalledWith(
        '/routes/partials/upload/claim/',
        expect.objectContaining({ method: 'POST' }),
      ),
    );
    expect(globalThis.fetch).not.toHaveBeenCalledWith(
      '/routes/partials/share/upload/claim/',
      expect.anything(),
    );
  });
});

describe('a Save that made a tour (SNOW-1562)', () => {
  it('lands the reader on Trips', async () => {
    const openAt = vi.fn();
    window.pwaSavedPanel = { openAt };
    globalThis.fetch.mockImplementation(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve(EMPTY_FC),
      text: () => Promise.resolve('<ul data-upload-tour="abc"><li></li></ul>'),
    }));
    const button = arrivalOpens[0].options.claim;
    button.disabled = false;

    button.click();

    await vi.waitFor(() => expect(openAt).toHaveBeenCalledWith('trips'));
    delete window.pwaSavedPanel;
  });
});
