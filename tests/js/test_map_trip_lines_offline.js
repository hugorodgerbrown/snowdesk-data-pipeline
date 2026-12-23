/*
 * tests/js/test_map_trip_lines_offline.js — the trips' lines drawn when the
 * routes feed cannot be read (SNOW-1731).
 *
 * The trip lines draw into the layers installRoutesLayer adds, so a routes
 * load that failed with nothing cached, and so installed nothing, left the
 * lines it had read (or held offline) undrawn. The failure branch now
 * installs the routes layers empty when a trip's line is held, as it does
 * for a route drawn offline and waiting to sync (SNOW-1262); the toast
 * still says the saved routes could not be read.
 *
 * Its own file: map.js reads the routes and trip lines URLs once, at boot,
 * and every other suite boots with a routes feed that answers.
 */

import { beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

const LINES_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: { type: 'MultiLineString', coordinates: [[[7.0, 46.0], [7.0, 46.01]]] },
      properties: { trip_uuid: 't-1', kind: 'recorded', role: 'line' },
    },
  ],
};
const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/**
 * Minimal MapLibre stub, test_map_route_share_offline.js's.
 *
 * @returns {object} The map stub.
 */
function stubMapLibre() {
  const handlers = {};
  const sources = {};
  const installedLayers = new Set();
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
    addLayer: (spec) => { installedLayers.add(spec.id); },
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
    fitBounds: () => {},
    easeTo: () => {},
    flyTo: () => {},
    getZoom: () => 8,
    getBearing: () => 0,
    getPitch: () => 0,
    getCenter: () => ({ lng: 7, lat: 46 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 7, lat: 46 }),
    queryRenderedFeatures: () => [],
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

/** The DOM map.js's boot reads, with the trip lines URL and the toast. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-routes-url="/routes/routes.geojson"
         data-trip-lines-url="/trips/lines.geojson"
         data-routes-eligible="true"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="map-offline-toast-routes" class="hidden"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

let mapStub;

beforeAll(async () => {
  localStorage.clear();
  buildFixture();
  window.history.replaceState(null, '', '/');
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  // The routes feed alone fails, and window.pwaMapOverlayCache is never
  // defined: offline with no routes cached. The trip lines answer.
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      const href = String(url);
      if (href.includes('routes.geojson')) return Promise.reject(new Error('offline'));
      return Promise.resolve({
        ok: true,
        json: () => Promise.resolve(href.includes('/trips/lines.geojson') ? LINES_FC : EMPTY_FC),
        text: () => Promise.resolve(''),
      });
    }),
  );

  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  for (let round = 0; round < 40; round += 1) await Promise.resolve();
  await new Promise((r) => setTimeout(r, 20));
});

describe('the trips\' lines, with the routes feed unread', () => {
  it('says the routes could not be read', () => {
    expect(
      document.getElementById('map-offline-toast-routes').classList.contains('hidden'),
    ).toBe(false);
  });

  it('draws them all the same, over empty routes layers', () => {
    expect(mapStub.getSource('routes').data.features).toEqual([]);
    expect(mapStub.getSource('trip-lines').data.features.map((f) => f.properties.trip_uuid))
      .toEqual(['t-1']);
    expect(mapStub.getLayer('trip-lines-recorded')).not.toBeNull();
  });
});
