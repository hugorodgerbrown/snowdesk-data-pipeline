/*
 * tests/js/test_map_route_tap.js — can you actually tap a saved route?
 *
 * For its whole life the answer was no. `routes-line` was in
 * MARKER_EXCLUSION_LAYERS and `activateRoute` was fully written, but
 * `markerUnderPoint` hit-tested with an EXACT POINT — correct for a pin,
 * whose glyph is ~18px across, and hopeless for a line the layer draws
 * 1.5px wide at z6 and 4px at z12. The tap missed, fell through to
 * `regions-fill`, and selected the region the track crosses. The popup
 * existed and never opened.
 *
 * So these tests are about the hit test, not the detail's contents (those
 * are tests/js/test_elevation_profile_core.js's job). The stub below
 * models a thin line honestly: it answers an exact-point query the way a
 * 1.5px line really would — with nothing — and only reports the route
 * when the query geometry is a box that actually covers it.
 *
 * SNOW-973 made what the tap OPENS a docked route detail sheet, and
 * SNOW-1018 made it rail one (SNOW-1095 removed the sheet) — a recording stub here
 * (tests/js/_route_rail_stub.js) — so `tapAt` reads what map.js handed
 * the rail. The hit test is the subject, and the surface it feeds is
 * incidental to it. What the rail then shows (the name, the figures, the
 * profile) is tests/js/test_route_rail.js's.
 *
 * SNOW-1735: where lines overlap, the tap opens the nearest one, and keeps
 * the open one unless another is clearly nearer (map_lines_core.js
 * `pickLine`); the last suite drives that through a real click.
 *
 * Booting map.js in jsdom follows tests/js/test_map_marker_tap_exclusivity.js's
 * pattern — see its header for the rationale.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_overlay_exclusivity.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { installRouteRailStub } from './_route_rail_stub.js';

const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/**
 * The routes feed, whose geometry the rail's profile is drawn from.
 *
 * THE CACHE, NOT THE TAPPED FEATURE. A click feature is the tile's
 * clipped, zoom-simplified copy of the line; this is the whole track as
 * the server sent it, and the uuid is what ties one to the other.
 */
const ROUTES_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: [[7.0, 46.0, 1500], [7.0, 46.015, 2100], [7.0, 46.03, 1800]],
      },
      properties: { uuid: '11111111-2222-3333-4444-555555555555' },
    },
    // SNOW-1735: a sampled route, so a tap on it once open places the
    // point. It runs up the screen column x = 0 under OVERLAP_PROJECT,
    // its three segments' middles at y = 125, 75 and 25.
    {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: [[7.0, 46.0, 1500], [7.0, 46.005, 2100], [7.0, 46.01, 1900], [7.0, 46.015, 1700]],
      },
      properties: {
        uuid: 'open-route',
        name: 'Open',
        slope: {
          points: [[7.0, 46.0], [7.0, 46.005], [7.0, 46.01], [7.0, 46.015]],
          angles: [12.0, 20.0, 25.0],
        },
      },
    },
  ],
};

/** The screen row the route's line is drawn across, in pixels. */
const LINE_Y = 16;

/** The route the tap is meant to find. */
const ROUTE_FEATURE = {
  layer: { id: 'routes-line' },
  geometry: { type: 'LineString', coordinates: [[7.0, 46.0], [7.0, 46.03]] },
  properties: {
    uuid: '11111111-2222-3333-4444-555555555555',
    name: 'Haute Route',
    distance_m: 12400,
    ascent_m: 850,
    descent_m: 1100,
    duration_s: 17997,
    bounds: JSON.stringify([7.0, 46.0, 7.0, 46.03]),
  },
};

/** A favourite pin, for the priority test. */
const FAVOURITE_FEATURE = {
  layer: { id: 'favourites-pin' },
  geometry: { type: 'Point', coordinates: [7.0, 46.01] },
  properties: { uuid: 'fav', name: 'Hut' },
};

/** Layers the stub pretends are installed; a test may narrow this. */
let installedLayers = new Set(['routes-line', 'routes-line-casing']);

/** Whether a favourite pin sits under the exact tap point. */
let favouriteUnderPoint = false;

/** Whether a weather symbol sits under the exact tap point. */
let weatherUnderPoint = false;

/** Whether the region fill sits under the exact tap point. */
let regionUnderPoint = false;

/** The camera zoom the stub reports. */
let cameraZoom = 8;

/**
 * SNOW-1735: the line features a box query answers, topmost first, in
 * place of the one ROUTE_FEATURE across LINE_Y. Null keeps the default.
 */
let boxLines = null;

/** How the stub projects a [lon, lat] to screen px; a test may replace it. */
let projectLngLat = () => ({ x: 0, y: 0 });

/** 0.0001° of longitude or latitude is 1px; latitude grows downwards. */
const OVERLAP_PROJECT = ([lng, lat]) => ({
  x: Math.round((lng - 7.0) * 10000 * 1e6) / 1e6,
  y: Math.round((46.015 - lat) * 10000 * 1e6) / 1e6,
});

/** A line up the screen column `x`, from y = 0 to y = 150, OVERLAP_PROJECT. */
const columnLine = (uuid, x) => ({
  layer: { id: 'routes-line' },
  geometry: {
    type: 'LineString',
    coordinates: [[7.0 + x / 10000, 46.0], [7.0 + x / 10000, 46.015]],
  },
  properties: { uuid, name: uuid },
});

/** The one region the regions feed carries; map.js numbers it 0. */
const REGIONS_FC = {
  type: 'FeatureCollection',
  features: [{
    type: 'Feature',
    geometry: { type: 'Polygon', coordinates: [[[7, 46], [7.2, 46], [7.2, 46.2], [7, 46]]] },
    properties: { id: 'CH-4115', name: 'Martigny' },
  }],
};

/** A weather symbol, which owns its tap the way a marker does (SNOW-761). */
const WEATHER_FEATURE = {
  layer: { id: 'weather-point' },
  geometry: { type: 'Point', coordinates: [7.0, 46.01] },
  properties: { short_id: 'wx1' },
};

/**
 * Minimal MapLibre stub whose hit test behaves like a 1.5px line.
 *
 * `queryRenderedFeatures` answers honestly for both geometries MapLibre
 * accepts: a single point hits only what is exactly under it, and a
 * bounding box hits whatever it covers. That asymmetry IS the bug under
 * test — a stub that returned the route for any query would pass against
 * the broken code.
 *
 * @returns {object} The map stub.
 */
function stubMapLibre() {
  const handlers = {};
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
    getLayer: (id) => (installedLayers.has(id) ? { id } : null),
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
    getZoom: () => cameraZoom,
    getCenter: () => ({ lng: 7, lat: 46 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: (lngLat) => projectLngLat(lngLat),
    unproject: () => ({ lng: 7, lat: 46 }),
    queryRenderedFeatures: (geometry, options) => {
      const layers = (options && options.layers) || [];
      const wants = (id) => layers.includes(id);

      // A bounding box: [[x1, y1], [x2, y2]].
      if (Array.isArray(geometry) && boxLines) {
        return wants('routes-line') ? boxLines : [];
      }
      if (Array.isArray(geometry)) {
        const [[, y1], [, y2]] = geometry;
        const covers = Math.min(y1, y2) <= LINE_Y && LINE_Y <= Math.max(y1, y2);
        return wants('routes-line') && covers ? [ROUTE_FEATURE] : [];
      }

      // An exact point. A 1.5px line is not under it unless the tap landed
      // on the very row the line occupies — which is the case the old code
      // needed and almost never got.
      const hits = [];
      if (favouriteUnderPoint && wants('favourites-pin')) hits.push(FAVOURITE_FEATURE);
      if (weatherUnderPoint && wants('weather-point')) hits.push(WEATHER_FEATURE);
      if (regionUnderPoint && wants('regions-fill')) {
        hits.push({ layer: { id: 'regions-fill' }, id: 0, properties: {} });
      }
      if (wants('routes-line') && geometry.y === LINE_Y) hits.push(ROUTE_FEATURE);
      return hits;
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
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>`;
}

let mapStub;

/**
 * Tap the map at a screen position, and return what it handed the rail.
 *
 * The rail's record is cleared first, so "did this tap open it" is
 * answered by this tap rather than by a previous one.
 *
 * @param {number} y The tap's y in pixels.
 * @returns {{feature: object, options: object}|undefined} The rail's open
 *   call, if the tap opened it.
 */
function tapAt(y) {
  rail.reset();
  for (const handler of mapStub.handlers.click || []) {
    handler({
      point: { x: 10, y },
      lngLat: { lng: 7.0, lat: 46.01 },
      originalEvent: { target: document.body },
    });
  }
  return rail.last() || undefined;
}

let rail;

beforeAll(async () => {
  localStorage.clear();
  buildFixture();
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
        String(url).includes('routes.geojson') ? ROUTES_FC
          : String(url).includes('regions.geojson') ? REGIONS_FC : EMPTY_FC,
      ),
    })),
  );

  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/elevation_profile_core.js');
  // The open route's point (SNOW-1735's tap on the open line).
  await import('../../static/js/route_cursor_core.js');
  await import('../../static/js/route_cursor_map_core.js');
  // The sheet controller, before the bundle, as the page loads it.
  await import('../../static/js/map_sheet.js');
  rail = installRouteRailStub();
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();

  // Populates routesGeojsonCache, which is where the rail's feature comes
  // from.
  await window.pwaRoutesOverlay.show();
});

beforeEach(() => {
  installedLayers = new Set(['routes-line', 'routes-line-casing']);
  favouriteUnderPoint = false;
  weatherUnderPoint = false;
  regionUnderPoint = false;
  cameraZoom = 8;
  boxLines = null;
  projectLngLat = () => ({ x: 0, y: 0 });
  ROUTE_FEATURE.properties.uuid = '11111111-2222-3333-4444-555555555555';
});

describe('tapping a saved route', () => {
  it('opens the rail from a tap NEAR the line, not exactly on it', () => {
    // 6px above the line: a normal, accurate tap by any human standard, and
    // a dead miss for an exact-point hit test. This is the regression.
    const opened = tapAt(LINE_Y - 6);

    expect(opened).toBeDefined();
    expect(opened.feature.properties.uuid).toBe(ROUTE_FEATURE.properties.uuid);
  });

  it('hands the rail the CACHED track, not the tile\'s clipped copy', () => {
    // The tapped feature has two points and no elevations; the cache has
    // the whole track with its third ordinate, which the profile needs.
    const opened = tapAt(LINE_Y - 6);

    expect(opened.feature.geometry.coordinates).toEqual(
      ROUTES_FC.features[0].geometry.coordinates,
    );
  });

  it('falls back to the tapped feature when the cache has no entry', () => {
    // A deletion landing between the paint and the tap: the rail still
    // names the route and frames it, over a partial profile.
    ROUTE_FEATURE.properties.uuid = 'not-in-the-cache';

    const opened = tapAt(LINE_Y - 6);

    expect(opened.feature.properties.name).toBe('Haute Route');
  });

  it('hands the rail no details callback (SNOW-1095)', () => {
    const opened = tapAt(LINE_Y - 6);

    expect(opened.options).not.toHaveProperty('details');
  });

  it('still opens for a tap exactly on the line', () => {
    expect(tapAt(LINE_Y)).toBeDefined();
  });

  it('does not claim a tap well away from any route', () => {
    // Far outside the tolerance: this tap belongs to the region underneath,
    // and the slop must not have turned the whole map into a route target.
    expect(tapAt(LINE_Y + 60)).toBeUndefined();
  });

  it('yields to a favourite pin sitting on the route', () => {
    // The priority MARKER_EXCLUSION_LAYERS encodes: a pin under the tap wins
    // outright, and the line's wider tolerance must not overturn that. The
    // tap here is exactly ON the line, so both layers genuinely have a hit
    // and the priority is what decides.
    installedLayers.add('favourites-pin');
    favouriteUnderPoint = true;

    // The rail does not open. The favourite's own surface is the place sheet
    // (activateFavourite, SNOW-1519), which this suite does not load — so
    // "nothing mounted" is exactly the favourite winning.
    expect(tapAt(LINE_Y)).toBeUndefined();
  });

  it('claims the tap again once the pin is gone', () => {
    // The other half of the pair: without the favourite the same tap is the
    // route's, so the test above is measuring priority rather than a tap
    // that never reached the route at all.
    installedLayers.add('favourites-pin');
    favouriteUnderPoint = false;

    expect(tapAt(LINE_Y)).toBeDefined();
  });

  it('closes an open rail on a tap on empty map, and does nothing else (SNOW-1065)', () => {
    rail.reset();
    rail.state.open = true;
    for (const handler of mapStub.handlers.click || []) {
      handler({
        point: { x: 10, y: LINE_Y + 60 },
        lngLat: { lng: 7.0, lat: 46.01 },
        originalEvent: { target: document.body },
      });
    }

    expect(rail.state.open).toBe(false);
    expect(rail.last()).toBeNull();
  });

  it('leaves an open rail alone when the tap lands on a weather symbol', () => {
    installedLayers = new Set(['routes-line', 'routes-line-casing', 'weather-point']);
    weatherUnderPoint = true;
    const open = vi.fn();
    window.pwaWeatherDetail = { open };
    rail.reset();
    rail.state.open = true;
    for (const handler of mapStub.handlers.click || []) {
      handler({
        point: { x: 10, y: LINE_Y + 60 },
        lngLat: { lng: 7.0, lat: 46.01 },
        originalEvent: { target: document.body },
      });
    }

    expect(open).toHaveBeenCalledOnce();
    expect(open.mock.calls[0][0]).toBe('wx1');
    expect(rail.state.open).toBe(true);
    delete window.pwaWeatherDetail;
  });

  it('does nothing when the routes layer is not installed', () => {
    // The overlay is lazy-installed and defaults off; querying a layer that
    // does not exist throws in MapLibre, so it must be filtered out first.
    installedLayers = new Set();

    expect(() => tapAt(LINE_Y)).not.toThrow();
    expect(tapAt(LINE_Y)).toBeUndefined();
  });
});

describe('tapping a region, by zoom', () => {
  it('selects at z10 and below; past it selects nothing, deselects nothing, and closes the place sheet', () => {
    installedLayers = new Set(['routes-line', 'routes-line-casing', 'regions-fill']);
    regionUnderPoint = true;
    const selections = [];
    const record = (e) => selections.push(e.detail);
    document.addEventListener('snowdesk:region-selected', record);
    window.pwaPlaceSheet = { close: vi.fn() };
    try {
      // Judged on the whole zoom the roundel shows: 10.6 is still 10.
      cameraZoom = 10.6;
      tapAt(200);
      expect(selections.map((d) => d.region_id)).toEqual(['CH-4115']);

      // Zoomed in, the same tap leaves the selection in hand.
      cameraZoom = 13;
      tapAt(200);
      expect(selections).toHaveLength(1);
      expect(window.pwaPlaceSheet.close).toHaveBeenCalled();
    } finally {
      document.removeEventListener('snowdesk:region-selected', record);
      delete window.pwaPlaceSheet;
    }
  });
});

describe('tapping where lines overlap (SNOW-1735)', () => {
  /** Click at a screen point, leaving the rail as it is. */
  const click = (x, y) => {
    for (const handler of mapStub.handlers.click || []) {
      handler({
        point: { x, y },
        lngLat: { lng: 7.0, lat: 46.01 },
        originalEvent: { target: document.body },
      });
    }
  };

  it('opens the line nearest the tap, not the one drawn on top', () => {
    projectLngLat = OVERLAP_PROJECT;
    // `top` is drawn over `under`, 6px to the right of it; the tap is on
    // `under`. The first hit used to win, which opened `top`.
    boxLines = [columnLine('top', 6), columnLine('under', 0)];

    rail.reset();
    click(0, 70);

    expect(rail.last().feature.properties.uuid).toBe('under');
  });

  it('keeps the open line and places its point when another runs beside it', () => {
    projectLngLat = OVERLAP_PROJECT;
    rail.reset();
    const cursor = globalThis.pwaRouteCursorCore.createRouteCursor(3);
    rail.state.cursor = cursor;
    // Open the sampled route, alone under the tap.
    boxLines = [columnLine('open-route', 0)];
    click(0, 70);
    expect(rail.last().feature.properties.uuid).toBe('open-route');
    cursor.setIndex(null);
    const opened = rail.state.calls.length;

    // Another line drawn on top, 1px nearer the tap than the open one:
    // inside the margin, so the open line keeps the tap.
    boxLines = [columnLine('beside', 3), columnLine('open-route', 0)];
    click(2, 70);

    expect(rail.state.calls).toHaveLength(opened);
    // y = 70 is nearest the second segment's middle (y = 75).
    expect(cursor.state().index).toBe(1);
  });

  it('keeps an open line with no height profile, which has no cursor', () => {
    projectLngLat = OVERLAP_PROJECT;
    rail.reset();
    boxLines = [columnLine('open-route', 0)];
    click(0, 70);
    expect(rail.last().feature.properties.uuid).toBe('open-route');
    expect(rail.state.cursor).toBeNull();

    // As above: the line on top is 1px nearer, inside the margin.
    boxLines = [columnLine('beside', 3), columnLine('open-route', 0)];
    click(2, 70);

    expect(rail.last().feature.properties.uuid).toBe('open-route');
  });

  it('gives the tap to a line clearly nearer than the open one', () => {
    projectLngLat = OVERLAP_PROJECT;
    rail.reset();
    rail.state.cursor = globalThis.pwaRouteCursorCore.createRouteCursor(3);
    boxLines = [columnLine('open-route', 0)];
    click(0, 70);
    expect(rail.last().feature.properties.uuid).toBe('open-route');

    // The other line is under the tap, the open one 7px off.
    boxLines = [columnLine('open-route', 0), columnLine('other', 7)];
    click(7, 70);

    expect(rail.last().feature.properties.uuid).toBe('other');
  });
});
