/*
 * tests/js/test_map_tap_cursor.js — the desktop pointer shows exactly
 * where a click on the map would open something (SNOW-1585,
 * static/js/map.js).
 *
 * The pointer used to be twelve per-layer mouseenter/mouseleave handlers
 * on six layers, which had drifted from the one click dispatcher: a route
 * line is hit with an 8px box, and tours and rest zones decide their own
 * taps, so none of them ever showed a pointer. Now a mousemove asks
 * resolveMapTap — the click's own question — once per animation frame.
 *
 * One case per row of the table Hugo approved
 * (project files: map-pointer-cursor/1-who-gets-the-pointer.png), then the
 * suppression an open route and playback apply per target, then the
 * mechanics: mouseout, route draw, overlay controls, one resolve a frame.
 *
 * map.js is booted on the tests/js/test_map_terrain_taps.js harness: a
 * MapLibre stub whose hit-test answers with whatever `hitFeatures` holds
 * for the layers asked about, and a canvas whose style persists.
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

/**
 * A feature on a layer, as queryRenderedFeatures returns it.
 *
 * @param {string} layer The layer id.
 * @param {Object} [properties] Its properties.
 * @returns {Object}
 */
const on = (layer, properties = {}) => ({
  layer: { id: layer },
  geometry: { type: 'Point', coordinates: [7.005, 46.005] },
  properties,
});

const RESORT = on('resorts-pin', { id: 'verbier', name: 'Verbier' });
const WEATHER = on('weather-point', { short_id: 'wx1' });
const FAVOURITE = on('favourites-pin', { uuid: 'fav-1', name: 'Hut' });
const REPORT = on('community-reports-point', { submission: 'sub-1' });
const CLUSTER = on('community-reports-clusters', { cluster_id: 1 });
const ROUTE = on('routes-line', { uuid: 'route-1' });
const ROUTE_CLIMB = on('routes-leg-climb', { uuid: 'route-1' });
const ROUTE_SLOPE = on('routes-slope-line', { uuid: 'route-1' });
const ROUTE_LIFT = on('routes-lift', { uuid: 'route-1', role: 'line' });
const QUEUED_ROUTE = on('routes-line', { queued: true });
const TRIP = on('trip-route-line', { uuid: 'trip-1' });
const TOUR = on('ski-tour-route-line', { uuid: 'tour-1' });

/** Every layer the stub says is installed. */
const PRESENT = new Set([
  'resorts-pin', 'regions-fill', 'weather-point', 'favourites-pin',
  'community-reports-point', 'community-reports-clusters',
  'routes-line', 'routes-leg-climb', 'routes-leg-descent',
  'routes-slope-line', 'routes-slope-unknown', 'routes-lift',
  'trip-route-line', 'ski-tour-route-line',
]);

/** What the pointer is over, every layer at once. */
let hitFeatures = [];
/** The camera zoom the stub reports. */
let zoom = 8;
/** How many hit-tests ran, this test. */
let queries = 0;

/** A MapLibre stub whose hit-test answers only for the layers asked about. */
function stubMapLibre() {
  const handlers = {};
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
    getLayer: (id) => (PRESENT.has(id) ? { id } : null),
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
    getZoom: () => zoom,
    getCenter: () => ({ lng: 7.005, lat: 46.005 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 7.005, lat: 46.005 }),
    queryRenderedFeatures: (_point, options) => {
      queries += 1;
      const layers = (options && options.layers) || [];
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
let rail;
/** The region feature map.js built from the feed. */
let regionHit;
/** Frames requested and not yet run. */
let frames = [];

/** The canvas cursor now. */
const cursor = () => mapStub.getCanvas().style.cursor || '';

/**
 * Move the mouse over the map and let the pointer's frame run.
 *
 * @param {Object} [target] The DOM node under the mouse.
 */
function hover(target = document.body) {
  move(target);
  runFrames();
}

/**
 * Move the mouse without running the frame.
 *
 * @param {Object} [target] The DOM node under the mouse.
 */
function move(target = document.body) {
  for (const fn of mapStub.handlers.mousemove || []) {
    fn({ point: { x: 10, y: 10 }, originalEvent: { target } });
  }
}

/** Run every requested animation frame. */
function runFrames() {
  const pending = frames;
  frames = [];
  for (const fn of pending) fn(0);
}

/** Click the map on whatever `hitFeatures` holds. */
function click() {
  for (const fn of mapStub.handlers.click || []) {
    fn({
      point: { x: 10, y: 10 },
      lngLat: { lng: 7.005, lat: 46.005 },
      originalEvent: { target: document.body },
    });
  }
}

/** Set timelapse playback on or off, as the scrubber does. */
function playing(on) {
  window.snowdeskMapState.isPlaying = on;
}

beforeAll(async () => {
  localStorage.clear();
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    <div class="season-scrubber"><button id="scrub">Scrub</button></div>`;
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }) },
    configurable: true,
    writable: true,
  });
  vi.stubGlobal('fetch', vi.fn((url) => {
    const body = String(url).includes('regions.geojson') ? REGIONS_GEOJSON : EMPTY_FC;
    return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
  }));
  vi.stubGlobal('requestAnimationFrame', (fn) => {
    frames.push(fn);
    return frames.length;
  });
  vi.stubGlobal('cancelAnimationFrame', () => {
    frames = [];
  });
  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/map_sheet.js');
  await import('../../static/js/community_reports_core.js');
  rail = installRouteRailStub();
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
  delete window.pwaSkiTours;
  delete window.pwaRestZones;
  delete window.pwaRegionSheet;
  delete window.pwaRouteDraw;
  delete window.pwaPlaceSheet;
});

beforeEach(async () => {
  // Off whatever the last test left: nothing under the mouse, nothing
  // selected, nothing open.
  playing(false);
  zoom = 8;
  rail.reset();
  window.pwaSkiTours = { hit: vi.fn(() => false), tap: vi.fn(() => false) };
  window.pwaRestZones = { hit: vi.fn(() => false), tap: vi.fn(() => false) };
  window.pwaRegionSheet = { canReopen: vi.fn(() => false), reopen: vi.fn(() => false) };
  window.pwaPlaceSheet = { open: vi.fn(() => true), close: vi.fn(), isOpen: () => false };
  delete window.pwaRouteDraw;
  hitFeatures = [];
  click();
  await new Promise((resolve) => setTimeout(resolve, 20));
  hover();
  queries = 0;
});

describe('gets the pointer', () => {
  // The Conditions switch is the map, not the data (30 Nov 2026): a region
  // is tapped with Conditions off too.
  it('over a region with Conditions off', () => {
    window.pwaMapMode = { isTerrain: () => true, toConditionsToday: () => {} };
    try {
      hitFeatures = [regionHit];
      hover();
      expect(cursor()).toBe('pointer');
    } finally {
      delete window.pwaMapMode;
    }
  });

  it.each([
    ['a region, zoom 10 and out', () => [regionHit]],
    ['a resort pin', () => [RESORT, regionHit]],
    ['a weather symbol', () => [WEATHER, regionHit]],
    ['a favourite pin', () => [FAVOURITE]],
    ['a community report pin', () => [REPORT]],
    ['a community report cluster', () => [CLUSTER]],
    ['a saved route line', () => [ROUTE, regionHit]],
    ['a saved route\'s climb leg', () => [ROUTE_CLIMB]],
    ['a saved route\'s slope colouring', () => [ROUTE_SLOPE]],
    ['a saved route\'s lift ride', () => [ROUTE_LIFT]],
    ['a trip route line', () => [TRIP]],
    ['the open ski tour', () => [TOUR]],
  ])('over %s', (_label, hits) => {
    hitFeatures = hits();
    hover();
    expect(cursor()).toBe('pointer');
  });

  it('over a ski tour line in Find a route', () => {
    window.pwaSkiTours.hit = vi.fn(() => true);
    hover();
    expect(cursor()).toBe('pointer');
    expect(window.pwaSkiTours.tap).not.toHaveBeenCalled();
  });

  it('over a wildlife rest zone', () => {
    window.pwaRestZones.hit = vi.fn(() => true);
    hitFeatures = [regionHit];
    hover();
    expect(cursor()).toBe('pointer');
    expect(window.pwaRestZones.tap).not.toHaveBeenCalled();
  });

  it('over the selected region with its sheet closed, past zoom 10', () => {
    hitFeatures = [regionHit];
    click();
    zoom = 13;
    window.pwaRegionSheet.canReopen = vi.fn(() => true);
    hover();
    expect(cursor()).toBe('pointer');
    // Asked, and nothing opened.
    expect(window.pwaRegionSheet.reopen).not.toHaveBeenCalled();
  });
});

describe('stays the normal hand', () => {
  it('over empty map', () => {
    hitFeatures = [regionHit];
    hover();
    hitFeatures = [];
    hover();
    expect(cursor()).toBe('');
  });

  it('over a region past zoom 10', () => {
    zoom = 13;
    hitFeatures = [regionHit];
    hover();
    expect(cursor()).toBe('');
  });

  it('over a route still waiting to sync', () => {
    hitFeatures = [QUEUED_ROUTE];
    hover();
    expect(cursor()).toBe('');
  });

  it('over a rest zone while a pin is placed (its hit says no)', () => {
    window.pwaRestZones.hit = vi.fn(() => false);
    hover();
    expect(window.pwaRestZones.hit).toHaveBeenCalled();
    expect(cursor()).toBe('');
  });

  it('over an overlay control on the map, which asks nothing', () => {
    hitFeatures = [regionHit];
    hover(document.getElementById('scrub'));
    expect(cursor()).toBe('');
    expect(queries).toBe(0);
  });
});

describe('with a route open, a click closes it', () => {
  beforeEach(() => {
    rail.state.open = true;
  });

  it.each([
    ['a region', () => [regionHit], () => {}],
    ['a rest zone', () => [], () => { window.pwaRestZones.hit = vi.fn(() => true); }],
  ])('so %s gets no pointer', (_label, hits, arrange) => {
    arrange();
    hitFeatures = hits();
    hover();
    expect(cursor()).toBe('');
  });

  it.each([
    ['a resort pin', () => [RESORT, regionHit], () => {}],
    ['a favourite pin', () => [FAVOURITE], () => {}],
    ['a weather symbol', () => [WEATHER], () => {}],
    ['a ski tour line', () => [], () => { window.pwaSkiTours.hit = vi.fn(() => true); }],
  ])('but %s keeps it', (_label, hits, arrange) => {
    arrange();
    hitFeatures = hits();
    hover();
    expect(cursor()).toBe('pointer');
  });
});

describe('during timelapse playback', () => {
  afterAll(() => playing(false));

  it.each([
    ['a region', () => [regionHit], () => {}],
    ['a resort pin', () => [RESORT, regionHit], () => {}],
    ['a rest zone', () => [], () => { window.pwaRestZones.hit = vi.fn(() => true); }],
  ])('%s gets no pointer', (_label, hits, arrange) => {
    arrange();
    playing(true);
    hitFeatures = hits();
    hover();
    expect(cursor()).toBe('');
  });

  it('a favourite pin keeps it', () => {
    playing(true);
    hitFeatures = [FAVOURITE];
    hover();
    expect(cursor()).toBe('pointer');
  });

  it('the selected region with its sheet closed gets none, and a click reopens nothing', () => {
    // Hugo, 29 Nov 2026: during playback no region answers a click.
    hitFeatures = [regionHit];
    click();
    playing(true);
    window.pwaRegionSheet.canReopen = vi.fn(() => true);
    hover();
    expect(cursor()).toBe('');
    click();
    expect(window.pwaRegionSheet.reopen).not.toHaveBeenCalled();
  });
});

describe('the mechanics', () => {
  it('clears the pointer when the mouse leaves the map', () => {
    hitFeatures = [regionHit];
    hover();
    expect(cursor()).toBe('pointer');
    for (const fn of mapStub.handlers.mouseout || []) fn({});
    expect(cursor()).toBe('');
  });

  it('resolves once a frame, however many moves arrive', () => {
    hitFeatures = [FAVOURITE];
    for (let i = 0; i < 10; i += 1) move();
    expect(frames).toHaveLength(1);
    runFrames();
    expect(cursor()).toBe('pointer');
  });

  it('leaves the cursor alone while a route is drawn', () => {
    window.pwaRouteDraw = { isActive: () => true };
    mapStub.getCanvas().style.cursor = 'crosshair';
    hitFeatures = [regionHit];
    hover();
    expect(cursor()).toBe('crosshair');
    for (const fn of mapStub.handlers.mouseout || []) fn({});
    expect(cursor()).toBe('crosshair');
    delete window.pwaRouteDraw;
    mapStub.getCanvas().style.cursor = '';
  });

  it('never clears a cursor it did not set', () => {
    // A staff editor's own layer cursor (map_edit_resorts.js).
    mapStub.getCanvas().style.cursor = 'pointer';
    hitFeatures = [];
    hover();
    expect(cursor()).toBe('pointer');
    mapStub.getCanvas().style.cursor = '';
  });

  it('agrees with the click: a pointer over a tour, and the click opens it', () => {
    window.pwaSkiTours.hit = vi.fn(() => true);
    window.pwaSkiTours.tap = vi.fn(() => true);
    hover();
    expect(cursor()).toBe('pointer');
    click();
    expect(window.pwaSkiTours.tap).toHaveBeenCalledWith({ x: 10, y: 10 });
  });
});
