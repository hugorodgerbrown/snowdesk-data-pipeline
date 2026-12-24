/*
 * tests/js/test_map_trip_route.js — the trip a `?trip=` arrival draws on
 * the map, and what a tap on it opens (SNOW-1213).
 *
 * SNOW-828 drew the trip as a flat line nothing could tap, so the route
 * panel and its point card were out of reach for anyone who followed a
 * trip to the map. Now the line is the shared route drawing under the
 * trip's own prefix, and a tap opens the panel read-only. Three things
 * here fail silently if they regress:
 *
 *   - THE DRAWING. The trip's layers are the shared drawing's, kept out
 *     of the routes overlay (no `routes-*` ids, no overlay switch).
 *   - THE TAP. The trip's line layers are in the tap set, and a tap opens
 *     the panel on the trip's whole feature with no uuid — which is what
 *     keeps the panel's "…" menu and terrain fetch, both owner-only, off.
 *   - THE POINT. The first tap places the point where it landed, as on a
 *     saved route, though the routes overlay is off.
 *
 * SNOW-1562: an edited tour's answered Feature replaces the drawn line and
 * reopens the panel on it.
 *
 * SNOW-1579: viewing a trip moves the date row to its day
 * (`snowdesk:scrub-to` with `trip_date`, silently), a day before the data
 * included; the first trip records the day before it, which losing the
 * trip restores — its panel closing, or another route taking it — but not
 * the Add observation round trip, nor a day picked while it is open. A
 * route tapped on the map moves no day.
 *
 * SNOW-1731: every trip's line is on the map at rest (`trip-lines-*`).
 * A tap on one opens the trip's sheet without moving the day or the
 * camera, and its line at rest gives way to the drawn layers until the
 * sheet closes. The trip's own line is always the one selected: the
 * viewer's saved route no longer takes its place.
 *
 * SNOW-1733: a line's own link, `?line=<token>`, draws the line from
 * lines:geojson through the same arrival, moves the day only for a trip's
 * line, and opens the panel with Save a copy in its claim slot.
 *
 * SNOW-1742: a recorded day draws on its own day alone, with Conditions on
 * and Your season ticked, driven by real date and mode events; the key
 * names the day's figures; an open recording stays drawn until its sheet
 * closes, and closing keeps a day the reader moved to; Routes and Your
 * season never write each other's stored choice, through a fresh boot,
 * their toggles, a trip change and a basemap swap.
 *
 * Booting map.js in jsdom follows tests/js/test_map_route_leg_layers.js's
 * pattern — see its header.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_overlay_exclusivity.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { installRouteRailStub } from './_route_rail_stub.js';

const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/** The trips endpoint's answer: the route, sampled and legged, and the meeting point. */
const TRIP_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: {
        type: 'LineString',
        coordinates: [[7.0, 46.0, 1500], [7.0, 46.005, 2100], [7.0, 46.01, 1900]],
      },
      properties: {
        kind: 'route',
        name: 'Saturday tour',
        page_url: '/trips/abc/',
        bounds: [7.0, 46.0, 7.0, 46.01],
        distance_m: 1100,
        ascent_m: 600,
        descent_m: 200,
        trip_date: '2026-03-13',
        slope: { points: [[7.0, 46.0], [7.0, 46.005], [7.0, 46.01]], angles: [12, 34] },
        legs: [
          { i: 1, from: 0, to: 0, climbing: true, point_from: 0, point_to: 1 },
          { i: 2, from: 1, to: 1, climbing: false, point_from: 1, point_to: 2 },
        ],
      },
    },
    {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [7.0, 46.0] },
      properties: { kind: 'meeting' },
    },
  ],
};

/** The trip lines endpoint's answer: one planned line (SNOW-1731). */
const LINE_TRIP = '44444444-4444-4444-8444-444444444444';
const TRIP_LINES_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: { type: 'MultiLineString', coordinates: [[[7.0, 46.0], [7.0, 46.01]]] },
      properties: { trip_uuid: LINE_TRIP, kind: 'planned', role: 'line' },
    },
  ],
};

const layers = new Map();
const sources = new Map();
let queryAnswer = () => [];
let projectLngLat = () => ({ x: 0, y: 0 });
let mapStub;
let rail;
// SNOW-1579: every `snowdesk:scrub-to` the map dispatched, in order.
const scrubs = [];
// What the routes overlay's endpoint answers.
let routesAnswer = EMPTY_FC;
// What the trip lines endpoint answers (SNOW-1742 swaps in a season).
let tripLinesAnswer = TRIP_LINES_FC;

/**
 * MapLibre stub that records what map.js builds.
 *
 * @returns {object}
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
    panBy: () => {},
    getLayer: (id) => (layers.has(id) ? { id } : null),
    getFilter: (id) => (layers.get(id) || {}).filter || null,
    getLayoutProperty: (id, prop) => ((layers.get(id) || {}).layout || {})[prop],
    getPaintProperty: (id, prop) => ((layers.get(id) || {}).paint || {})[prop],
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => {
      sources.set(id, { ...def, setData: (data) => { sources.get(id).data = data; } });
    },
    addLayer: (def) => { layers.set(def.id, def); },
    removeLayer: (id) => layers.delete(id),
    removeSource: (id) => sources.delete(id),
    moveLayer: () => {},
    setLayoutProperty: (id, prop, value) => {
      const layer = layers.get(id);
      if (layer) (layer.layout ||= {})[prop] = value;
    },
    setPaintProperty: (id, prop, value) => {
      const layer = layers.get(id);
      if (layer) (layer.paint ||= {})[prop] = value;
    },
    setFilter: (id, filter) => {
      const layer = layers.get(id);
      if (layer) layer.filter = filter;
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
    fitBounds: vi.fn(),
    easeTo: () => {},
    flyTo: () => {},
    getZoom: () => 12,
    getCenter: () => ({ lng: 7, lat: 46 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: (lngLat) => projectLngLat(lngLat),
    unproject: () => ({ lng: 7, lat: 46 }),
    queryRenderedFeatures: (point, options) => queryAnswer(options),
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

/**
 * Fire the map's click dispatcher with one layer answering the hit test.
 *
 * @param {string} layerId
 * @param {object} properties
 * @param {{x: number, y: number}} [point]
 */
function tapLayer(layerId, properties, point = { x: 10, y: 10 }) {
  queryAnswer = (options) => (
    (options.layers || []).includes(layerId) ? [{ layer: { id: layerId }, properties }] : []
  );
  for (const handler of mapStub.handlers.click || []) {
    handler({ point, lngLat: { lng: 7, lat: 46.005 } });
  }
  queryAnswer = () => [];
}

beforeAll(async () => {
  localStorage.clear();
  const original = HTMLCanvasElement.prototype.getContext;
  HTMLCanvasElement.prototype.getContext = function getContext(type) {
    if (type !== '2d') return original ? original.call(this, type) : null;
    return {
      fillStyle: '#000000',
      fillRect: () => {},
      getImageData: () => ({ data: Uint8ClampedArray.from([0, 0, 0, 255]) }),
    };
  };
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-resorts-geojson-url="/api/resorts.geojson"
         data-community-reports-url="/api/community-reports.geojson"
         data-trip-route-url-template="/trips/__UUID__/route.geojson"
         data-line-route-url-template="/l/__TOKEN__/line.geojson"
         data-trip-lines-url="/trips/lines.geojson"
         data-routes-url="/api/routes.geojson"
         data-routes-eligible="true"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2026-05-31"></div>
    <div id="map-line-key" hidden>
      <span data-line-key-item="season" hidden><span data-line-key-season></span></span>
      <span data-line-key-item="planned" hidden>Planned</span>
      <span data-line-key-item="other" hidden>Other</span>
      <template id="map-line-key-strings-template">
        <span data-string="season">Your season · %(day)s · %(km)s km · %(m)s m ↓</span>
        <span data-string="season-no-descent">Your season · %(day)s · %(km)s km</span>
      </template>
    </div>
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
  history.replaceState(null, '', '/map/?trip=0b6c6a3e-4f43-4a0e-9a54-5d7d2f6b1c11');
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => Promise.resolve({
      ok: true,
      json: () => Promise.resolve(
        String(url).includes('/trips/lines.geojson')
          ? tripLinesAnswer
          : String(url).includes('/trips/')
          ? TRIP_FC
          : String(url).includes('/api/routes.geojson') ? routesAnswer : EMPTY_FC,
      ),
    })),
  );
  document.addEventListener('snowdesk:scrub-to', (e) => { scrubs.push(e.detail); });

  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/route_markers_core.js');
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/route_slope_core.js');
  await import('../../static/js/route_legs_core.js');
  await import('../../static/js/route_cursor_core.js');
  await import('../../static/js/route_cursor_map_core.js');
  await import('../../static/js/trip_deeplink_core.js');
  await import('../../static/js/map_sheet.js');
  rail = installRouteRailStub();
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  // The arrival fetches without being awaited; let it settle.
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setTimeout(resolve, 0));
  // Today, as the server renders it on the date row (readTodayDateParam).
  // Added after the boot: the scrubber itself is not under test here.
  document.body.insertAdjacentHTML(
    'beforeend', '<div id="season-scrubber" data-today="2026-11-28"></div>',
  );
});

describe('the trip an arrival draws', () => {
  it('is the shared route drawing, under the trip\'s own prefix', () => {
    for (const id of [
      'trip-route-leg-climb',
      'trip-route-leg-descent',
      'trip-route-slope-line',
      'trip-route-transitions',
      'trip-route-endpoints',
      'trip-route-meeting',
    ]) {
      expect(layers.has(id)).toBe(true);
    }
    expect(sources.get('trip-route-legs').data.features).toHaveLength(2);
  });

  it('is framed as a route is, clear of the search pill (frameRouteLine)', () => {
    const [box, opts] = mapStub.fitBounds.mock.calls[0];
    expect(box).toEqual([[7.0, 46.0], [7.0, 46.01]]);
    expect(opts.duration).toBe(400);
    expect(opts.padding.top).toBeGreaterThanOrEqual(60);
  });

  it("moves the date row to the trip's day, silently (SNOW-1579)", () => {
    expect(scrubs[0]).toEqual({ date: '2026-03-13', silent: true });
  });

  it("opens the trip's panel, as Saved › Trips does, with no banner (SNOW-1579)", () => {
    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(document.getElementById('trip-arrival-banner')).toBeNull();
  });

  it('stays out of the routes overlay, under its own ids', () => {
    // Routes are ON by default since SNOW-1731, so `routes-*` layers exist;
    // none of them draws from the trip's sources.
    const tripDrawn = [...layers.values()].filter(
      (def) => typeof def.source === 'string' && def.source.startsWith('trip-route'),
    );
    expect(tripDrawn.length).toBeGreaterThan(0);
    expect(tripDrawn.every((def) => def.id.startsWith('trip-route-'))).toBe(true);
  });

  it('keeps the meeting point in a source of its own', () => {
    expect(sources.get('trip-meeting').data.features.map((f) => f.properties.kind))
      .toEqual(['meeting']);
    expect(sources.get('trip-route').data.features.map((f) => f.properties.kind))
      .toEqual(['route']);
  });
});

describe('a tap on the trip\'s line', () => {
  it('opens the route panel on the whole trip feature, with no uuid', () => {
    rail.reset();

    tapLayer('trip-route-leg-descent', { i: 2, climbing: false });

    const call = rail.last();
    expect(call.feature.properties.name).toBe('Saturday tour');
    expect(call.feature.properties.legs).toHaveLength(2);
    // No uuid is what keeps the panel's owner-only menu and terrain off.
    expect(call.feature.properties).not.toHaveProperty('uuid');
  });

  it('places the point where the tap landed, with the routes overlay off', () => {
    projectLngLat = ([, lat]) => ({ x: 0, y: (46.01 - lat) * 10000 });
    rail.reset();
    const cursor = globalThis.pwaRouteCursorCore.createRouteCursor(2);
    rail.state.cursor = cursor;

    // y = 70 is nearest the first segment's middle (y = 75); the second's is 25.
    tapLayer('trip-route-leg-climb', { i: 1, climbing: true }, { x: 0, y: 70 });

    expect(rail.state.calls).toHaveLength(1);
    expect(cursor.state().index).toBe(0);

    // A second tap on the open trip moves the point without reopening.
    tapLayer('trip-route-leg-descent', { i: 2, climbing: false }, { x: 0, y: 30 });

    expect(rail.state.calls).toHaveLength(1);
    expect(cursor.state().index).toBe(1);
  });

  it('draws the point in the trip\'s own cursor source', () => {
    expect(sources.get('trip-route-cursor-point').data.features.length).toBeGreaterThan(0);
  });

  it('gives the leader line a screen point with the routes overlay off', () => {
    expect(window.pwaRouteCursorMap.point()).not.toBeNull();
  });
});

describe('Edit recording open over the trip (SNOW-1741)', () => {
  it("fades the trip's own layers while open, and puts their paint back on close", () => {
    const realStyle = mapStub.getStyle;
    mapStub.getStyle = () => ({ layers: [...layers.values()], sources: {} });
    const id = 'trip-route-leg-descent';
    const own = (layers.get(id).paint || {})['line-opacity'];
    const fade = globalThis.pwaRouteDrawingCore.SELECTION_FADE;

    document.dispatchEvent(
      new CustomEvent('snowdesk:recording-edit-changed', { detail: { active: true } }),
    );
    const faded = layers.get(id).paint['line-opacity'];

    document.dispatchEvent(
      new CustomEvent('snowdesk:recording-edit-changed', { detail: { active: false } }),
    );
    const restored = layers.get(id).paint['line-opacity'];
    mapStub.getStyle = realStyle;

    expect(JSON.stringify(faded)).toContain(String(fade));
    expect(faded).not.toEqual(own);
    expect(restored).toEqual(own);
  });
});

describe('an edited tour (SNOW-1562)', () => {
  it('redraws the line from the answered Feature and reopens the panel on it', () => {
    // The real map lists what it holds; the stub's empty style would leave
    // the old layers up and the install guarded off.
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    rail.reset();
    const edited = {
      ...TRIP_FC.features[0],
      geometry: {
        type: 'LineString',
        coordinates: [[7.0, 46.005, 2100], [7.0, 46.01, 1900]],
      },
      properties: {
        ...TRIP_FC.features[0].properties,
        name: 'Saturday tour, cut',
        trip_kind: 'tour',
        edited: true,
      },
    };

    fetch.mockClear();
    document.dispatchEvent(new CustomEvent('snowdesk:route-edited', { detail: { feature: edited } }));

    const drawn = sources.get('trip-route').data.features;
    expect(drawn.map((f) => f.properties.name)).toEqual(['Saturday tour, cut']);
    expect(sources.get('trip-meeting').data.features).toHaveLength(1);
    expect(layers.has('trip-route-meeting')).toBe(true);
    expect(rail.last().feature.properties.name).toBe('Saturday tour, cut');
    // SNOW-1731: the line at rest, shown again on close, is read afresh,
    // so the untrimmed line does not come back.
    expect(fetch).toHaveBeenCalledWith('/trips/lines.geojson', { credentials: 'same-origin' });
  });
});

describe('an edited plan line (SNOW-1732)', () => {
  it('redraws the trip line from an answer with no trip_kind but trip_line', () => {
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    rail.reset();
    const { trip_kind: _dropped, ...planProps } = TRIP_FC.features[0].properties;
    const edited = {
      ...TRIP_FC.features[0],
      properties: { ...planProps, name: 'Plan, runs kept', trip_line: true, edited: true },
    };

    document.dispatchEvent(new CustomEvent('snowdesk:route-edited', { detail: { feature: edited } }));

    const drawn = sources.get('trip-route').data.features;
    expect(drawn.map((f) => f.properties.name)).toEqual(['Plan, runs kept']);
    expect(rail.last().feature.properties.name).toBe('Plan, runs kept');
  });
});

describe('a trip opened from Saved › Trips (window.pwaTripOpener)', () => {
  const OTHER = '7539ca52-2138-4119-87d3-2ba5d1a7f677';

  it('draws and frames the trip and opens its panel, with no page load', async () => {
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    const other = {
      ...TRIP_FC,
      features: [
        {
          ...TRIP_FC.features[0],
          properties: {
            ...TRIP_FC.features[0].properties,
            name: 'Dawn patrol',
            page_url: `/trips/${OTHER}/`,
            bounds: [7.1, 46.1, 7.2, 46.2],
            trip_date: '2026-02-14',
          },
        },
        TRIP_FC.features[1],
      ],
    };
    fetch.mockImplementationOnce(() => Promise.resolve({ ok: true, json: () => Promise.resolve(other) }));
    const fitBounds = vi.spyOn(mapStub, 'fitBounds');
    rail.reset();
    const path = location.pathname + location.search;

    const drawn = await window.pwaTripOpener.open(OTHER);

    expect(drawn).toBe(true);
    expect(fetch).toHaveBeenLastCalledWith(`/trips/${OTHER}/route.geojson`, { credentials: 'same-origin' });
    // The first trip's line is replaced, not drawn over.
    const names = sources.get('trip-route').data.features.map((f) => f.properties.name);
    expect(names).toEqual(['Dawn patrol']);
    // The trip's own panel, as a tap on its line opens it, page_url and all.
    expect(rail.last().feature.properties.name).toBe('Dawn patrol');
    expect(rail.last().feature.properties.page_url).toBe(`/trips/${OTHER}/`);
    // Framed as a route is: clear of the search pill, animated.
    const [box, opts] = fitBounds.mock.calls.at(-1);
    expect(box).toEqual([[7.1, 46.1], [7.2, 46.2]]);
    expect(opts.duration).toBe(400);
    expect(opts.padding.top).toBeGreaterThanOrEqual(60);
    // SNOW-1579: on its own day, not written to the address bar.
    expect(scrubs.at(-1)).toEqual({ date: '2026-02-14', silent: true });
    expect(location.pathname + location.search).toBe(path);
  });

  it('answers false for a trip it cannot read, and draws nothing new', async () => {
    fetch.mockImplementationOnce(() => Promise.resolve({ ok: false, json: () => Promise.resolve({}) }));

    expect(await window.pwaTripOpener.open(OTHER)).toBe(false);
    expect(await window.pwaTripOpener.open('')).toBe(false);
    expect(sources.get('trip-route').data.features[0].properties.name).toBe('Dawn patrol');
  });

  it('lets only the latest pick draw when an earlier answer lands last', async () => {
    const named = (name) => ({
      ...TRIP_FC,
      features: [
        { ...TRIP_FC.features[0], properties: { ...TRIP_FC.features[0].properties, name } },
        TRIP_FC.features[1],
      ],
    });
    let releaseSlow;
    fetch.mockImplementationOnce(() => new Promise((resolve) => {
      releaseSlow = () => resolve({ ok: true, json: () => Promise.resolve(named('Slow A')) });
    }));
    fetch.mockImplementationOnce(() => Promise.resolve({ ok: true, json: () => Promise.resolve(named('Fast B')) }));

    const first = window.pwaTripOpener.open(OTHER);
    expect(await window.pwaTripOpener.open(OTHER)).toBe(true);
    releaseSlow();
    // Superseded, not failed: no toast for A, and B stays drawn.
    expect(await first).toBe(true);
    const names = sources.get('trip-route').data.features.map((f) => f.properties.name);
    expect(names).toEqual(['Fast B']);
    expect(rail.last().feature.properties.name).toBe('Fast B');
  });
});

/**
 * A copy of the trip's collection with its route Feature's properties
 * changed.
 *
 * @param {object} properties Merged over the route's.
 * @returns {object}
 */
function tripWith(properties) {
  return {
    ...TRIP_FC,
    features: [
      {
        ...TRIP_FC.features[0],
        properties: { ...TRIP_FC.features[0].properties, ...properties },
      },
      TRIP_FC.features[1],
    ],
  };
}

/** Let promises and microtasks settle. */
async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 0));
  await new Promise((resolve) => setTimeout(resolve, 0));
}

/**
 * Open a trip through window.pwaTripOpener, answering its read with `fc`.
 *
 * @param {string} uuid
 * @param {object} fc
 * @returns {Promise<boolean>}
 */
async function openTrip(uuid, fc) {
  fetch.mockImplementationOnce(() => Promise.resolve({ ok: true, json: () => Promise.resolve(fc) }));
  const drawn = await window.pwaTripOpener.open(uuid);
  await settle();
  return drawn;
}

const TRIP_A = '11111111-1111-4111-8111-111111111111';
const TRIP_B = '22222222-2222-4222-8222-222222222222';
const SAVED = '33333333-3333-4333-8333-333333333333';

/** The routes overlay's answer, holding the route saved from a trip. */
const ROUTES_FC = {
  type: 'FeatureCollection',
  features: [
    {
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: [[7.3, 46.3, 1500], [7.3, 46.31, 1900]] },
      properties: {
        uuid: SAVED,
        name: 'Saved from Saturday',
        bounds: [7.3, 46.3, 7.3, 46.31],
        distance_m: 1100,
        ascent_m: 400,
        descent_m: 0,
      },
    },
  ],
};

describe("the trip's day (SNOW-1579)", () => {
  it('closing the panel takes the line off and puts a bare URL back on today', async () => {
    rail.state.open = true;
    scrubs.length = 0;

    window.pwaRouteRail.close();
    await settle();

    // The boot's ?trip= arrival named no day, so the day before it is today.
    expect(scrubs).toEqual([{ date: '2026-11-28', clear: true }]);
    expect(sources.has('trip-route')).toBe(false);
    expect(layers.has('trip-route-meeting')).toBe(false);
  });

  it("a second trip keeps the first trip's prior day, a day before the data included", async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    scrubs.length = 0;

    await openTrip(TRIP_A, tripWith({ name: 'A' }));
    // Before any data the map holds: the date row still moves to it.
    await openTrip(TRIP_B, tripWith({ name: 'B', trip_date: '2019-01-05' }));

    expect(scrubs).toEqual([
      { date: '2026-03-13', silent: true },
      { date: '2019-01-05', silent: true },
    ]);
    expect(rail.last().feature.properties.name).toBe('B');
    expect(rail.state.open).toBe(true);

    window.pwaRouteRail.close();
    await settle();

    // The day before A, chosen, so committed as any pick is.
    expect(scrubs.at(-1)).toEqual({ date: '2026-02-01' });
    expect(sources.has('trip-route')).toBe(false);
  });

  it('picking a day while it is open keeps it open; closing still restores the first day', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    // A planned trip (SNOW-1742 keeps the picked day for a recording only).
    await openTrip(TRIP_A, tripWith({ name: 'A', recorded: false }));
    scrubs.length = 0;

    // A pick from the date row: the calendar's dispatch, then the
    // scrubber's commit announcing it and writing ?d=.
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', { detail: { date: '2026-03-20' } }));
    history.replaceState(null, '', '/map/?d=2026-03-20');
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: '2026-03-20', source: 'scrubber' },
    }));
    await settle();

    expect(rail.state.open).toBe(true);
    expect(sources.has('trip-route')).toBe(true);
    expect(scrubs).toEqual([{ date: '2026-03-20' }]);

    window.pwaRouteRail.close();
    await settle();

    expect(scrubs.at(-1)).toEqual({ date: '2026-02-01' });
  });

  it('a recording keeps the day picked while it is open (SNOW-1742)', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    await openTrip(TRIP_A, tripWith({ name: 'A', recorded: true }));
    scrubs.length = 0;

    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', { detail: { date: '2026-03-20' } }));
    history.replaceState(null, '', '/map/?d=2026-03-20');
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: '2026-03-20', source: 'scrubber' },
    }));
    await settle();

    window.pwaRouteRail.close();
    await settle();

    // The reader moved the day while the recording was open: it stays.
    expect(scrubs).toEqual([{ date: '2026-03-20' }]);
    expect(sources.has('trip-route')).toBe(false);
  });

  it('a recording opened and closed without a pick still restores the first day (SNOW-1742)', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    await openTrip(TRIP_A, tripWith({ name: 'A', recorded: true }));
    // The scrubber's commit of the silent move is not the reader's pick.
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
      detail: { date: '2026-03-13', source: 'scrubber' },
    }));
    scrubs.length = 0;

    window.pwaRouteRail.close();
    await settle();

    expect(scrubs).toEqual([{ date: '2026-02-01' }]);
  });

  it('the Add observation round trip neither restores nor clears', async () => {
    history.replaceState(null, '', '/map/');
    await openTrip(TRIP_A, tripWith({ name: 'A' }));
    scrubs.length = 0;
    rail.reset();
    rail.state.open = true;

    // route_rail.js's addObservation closes the panel for the placing…
    window.pwaRouteRail.close({ returning: true });
    await settle();
    expect(sources.has('trip-route')).toBe(true);
    // …and its way back asks for the trip again, read afresh.
    document.dispatchEvent(new CustomEvent('snowdesk:trip-panel-return', { detail: { trip: TRIP_A } }));
    await settle();

    expect(scrubs).toEqual([]);
    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(sources.has('trip-route')).toBe(true);

    window.pwaRouteRail.close();
    await settle();
    expect(scrubs).toEqual([{ date: '2026-11-28', clear: true }]);
  });
});

describe('a trip planned from a saved route (SNOW-1731)', () => {
  it("draws the trip's own line, not the route saved from it", async () => {
    routesAnswer = ROUTES_FC;
    history.replaceState(null, '', '/map/');
    rail.reset();
    scrubs.length = 0;

    await openTrip(TRIP_A, tripWith({ saved_route_uuid: SAVED }));

    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(rail.last().feature.properties).not.toHaveProperty('uuid');
    expect(sources.has('trip-route')).toBe(true);
    expect(scrubs).toEqual([{ date: '2026-03-13', silent: true }]);
  });

  it('takes only its own line off on close, leaving the routes overlay drawn', async () => {
    window.pwaRouteRail.close();
    await settle();

    expect(sources.has('trip-route')).toBe(false);
    expect(sources.has('routes')).toBe(true);
    expect(layers.has('routes-line')).toBe(true);
    expect(scrubs.at(-1)).toEqual({ date: '2026-11-28', clear: true });
  });
});

describe('a tap on a trip line at rest (SNOW-1731)', () => {
  it('is drawn from the trip lines feed, in the routes overlay', () => {
    expect(sources.get('trip-lines').data.features.map((f) => f.properties.trip_uuid))
      .toEqual([LINE_TRIP]);
    for (const id of ['trip-lines-planned', 'trip-lines-recorded', 'trip-lines-lift']) {
      expect(layers.has(id)).toBe(true);
    }
  });

  it('shows the key, keying only the kinds drawn', () => {
    const key = document.getElementById('map-line-key');
    const item = (kind) => key.querySelector(`[data-line-key-item="${kind}"]`);
    expect(key.hidden).toBe(false);
    expect(item('planned').hidden).toBe(false);
    expect(item('season').hidden).toBe(true);
  });

  it("opens the trip's sheet without moving the day or the camera", async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    rail.reset();
    scrubs.length = 0;
    mapStub.fitBounds.mockClear();
    fetch.mockClear();

    tapLayer('trip-lines-planned', { trip_uuid: LINE_TRIP, kind: 'planned', role: 'line' });
    await settle();

    expect(fetch).toHaveBeenCalledWith(
      `/trips/${LINE_TRIP}/route.geojson`, { credentials: 'same-origin' },
    );
    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(scrubs).toEqual([]);
    expect(mapStub.fitBounds).not.toHaveBeenCalled();
  });

  it("frames the line when the trip's sheet cannot be read (offline)", async () => {
    rail.reset();
    mapStub.fitBounds.mockClear();
    fetch.mockImplementationOnce(() => Promise.resolve({ ok: false, status: 503, json: () => Promise.resolve({}) }));

    tapLayer('trip-lines-planned', { trip_uuid: LINE_TRIP, kind: 'planned', role: 'line' });
    await settle();

    expect(rail.last()).toBeNull();
    expect(mapStub.fitBounds).toHaveBeenCalledTimes(1);
    expect(mapStub.fitBounds.mock.calls[0][0]).toEqual([[7.0, 46.0], [7.0, 46.01]]);
  });

  it('a press on its Routes row frames the line and fades every other line', async () => {
    // The tap above left its sheet open; start from nothing selected.
    window.pwaRouteRail.close();
    await settle();
    history.replaceState(null, '', '/map/?d=2026-02-01');
    rail.reset();
    scrubs.length = 0;
    mapStub.fitBounds.mockClear();
    const opacity = (id) => (layers.get(id).paint || {})['line-opacity'];
    const casing = opacity('trip-lines-planned-casing');
    fetch.mockImplementationOnce(() => Promise.resolve({
      ok: true, json: () => Promise.resolve(tripWith({ trip_uuid: LINE_TRIP })),
    }));

    // routes.js handleLineOpen: no date move, framed.
    await window.pwaTripOpener.open(LINE_TRIP, { moveDate: false });
    await settle();

    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(scrubs).toEqual([]);
    expect(mapStub.fitBounds).toHaveBeenCalledTimes(1);
    expect(mapStub.fitBounds.mock.calls[0][0]).toEqual([[7.0, 46.0], [7.0, 46.01]]);
    // Design rule 8: its kind dims, its own line at rest gives way to its
    // drawn layers.
    expect(opacity('trip-lines-planned')).toBe(0.3);
    expect(opacity('trip-lines-planned-casing')).toBeCloseTo(casing * 0.3);
    expect(JSON.stringify(layers.get('trip-lines-planned').filter)).toContain(LINE_TRIP);

    window.pwaRouteRail.close();
    await settle();

    expect(opacity('trip-lines-planned')).toBeUndefined();
    expect(opacity('trip-lines-planned-casing')).toBe(casing);
  });

  it('hides its line at rest while the sheet is open, and restores it on close', async () => {
    // The stub's route answer carries no trip_uuid; open one that does.
    await openTrip(LINE_TRIP, tripWith({ trip_uuid: LINE_TRIP }));
    expect(JSON.stringify(layers.get('trip-lines-planned').filter)).toContain(LINE_TRIP);

    window.pwaRouteRail.close();
    await settle();

    expect(JSON.stringify(layers.get('trip-lines-planned').filter || null))
      .not.toContain(LINE_TRIP);
  });
});


// ---- SNOW-1742: Your season ----

const SEASON_A = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const SEASON_B = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const SEASON_C = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const DAY = '2026-12-21';

/**
 * One Feature of the trip lines feed.
 *
 * @param {object} properties
 * @returns {object}
 */
function lineFeature(properties) {
  return {
    type: 'Feature',
    geometry: { type: 'MultiLineString', coordinates: [[[7.0, 46.0], [7.0, 46.01]]] },
    properties,
  };
}

/** Two recordings on DAY (one with a lift ride), one the day before, one plan. */
const SEASON_FC = {
  type: 'FeatureCollection',
  features: [
    lineFeature({
      trip_uuid: SEASON_A, kind: 'recorded', role: 'line', date: DAY,
      distance_m: 12000, descent_m: 1200,
    }),
    lineFeature({ trip_uuid: SEASON_A, kind: 'recorded', role: 'lift', date: DAY }),
    lineFeature({
      trip_uuid: SEASON_B, kind: 'recorded', role: 'line', date: DAY,
      distance_m: 10800, descent_m: 1122,
    }),
    lineFeature({
      trip_uuid: SEASON_C, kind: 'recorded', role: 'line', date: '2026-12-20',
      distance_m: 5000, descent_m: null,
    }),
    lineFeature({ trip_uuid: SEASON_C, kind: 'recorded', role: 'lift', date: '2026-12-20' }),
    lineFeature({ trip_uuid: LINE_TRIP, kind: 'planned', role: 'line', date: '2026-12-28' }),
  ],
};

/**
 * Whether a feature's properties pass a layer filter, for the expressions
 * map_lines_core.js answers (`all`, `any`, `!`, `==`, `!=`, `has`,
 * `boolean`).
 *
 * @param {any} filter
 * @param {object} props
 * @returns {boolean}
 */
function passes(filter, props) {
  if (filter === null || filter === undefined) return true;
  if (typeof filter === 'boolean') return filter;
  const [op, ...args] = filter;
  const value = (x) => (Array.isArray(x) && x[0] === 'get' ? props[x[1]] : x);
  switch (op) {
    case 'all': return args.every((f) => passes(f, props));
    case 'any': return args.some((f) => passes(f, props));
    case '!': return !passes(args[0], props);
    case '==': return value(args[0]) === value(args[1]);
    case '!=': return value(args[0]) !== value(args[1]);
    case 'has': return args[0] in props;
    case 'boolean': return !!args[0];
    default: throw new Error(`unknown filter op ${op}`);
  }
}

/**
 * What a trip-lines layer draws: `trip_uuid:role` of every feature in the
 * source its filter passes, none while it is hidden.
 *
 * @param {string} id
 * @returns {string[]}
 */
function drawnBy(id) {
  const layer = layers.get(id);
  if (!layer || (layer.layout || {}).visibility === 'none') return [];
  return sources.get('trip-lines').data.features
    .filter((f) => passes(layer.filter, f.properties))
    .map((f) => `${f.properties.trip_uuid}:${f.properties.role}`);
}

/** Every recorded layer's drawing, for "nothing of that day survives". */
const recordedDrawn = () => ['trip-lines-recorded', 'trip-lines-recorded-casing', 'trip-lines-lift']
  .flatMap((id) => drawnBy(id));

/** Commit a day, as the scrubber announces every pick, step and ▶ frame. */
function commitDay(date) {
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
    detail: { date, source: 'scrubber' },
  }));
}

/** Conditions on or off, as map_mode.js's suppression hooks drive it. */
function conditions(on) {
  window.pwaYourSeasonLayer.setSuppressed('map-mode', !on);
  document.dispatchEvent(new CustomEvent('snowdesk:map-mode-changed', {
    detail: { mode: on ? 'dated' : 'terrain' },
  }));
}

/** The date row's words for a day, as map_shared.js formats them. */
function weekday(dateKey) {
  const [y, m, d] = dateKey.split('-').map(Number);
  return new Intl.DateTimeFormat(undefined, {
    weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC',
  }).format(new Date(Date.UTC(y, m - 1, d)));
}

const YOUR_SEASON_KEY = 'snowdesk.map.overlay.your_season';
const ROUTES_KEY = 'snowdesk.map.overlay.routes';

describe('Your season (SNOW-1742)', () => {
  const keyItem = (kind) => document.querySelector(`[data-line-key-item="${kind}"]`);

  beforeAll(async () => {
    window.pwaRouteRail.close();
    await settle();
    tripLinesAnswer = SEASON_FC;
    document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
    await settle();
  });

  it('is ticked to start with, and nothing is stored until the reader chooses', () => {
    expect(window.pwaYourSeasonLayer.isEnabled()).toBe(true);
    expect(localStorage.getItem(YOUR_SEASON_KEY)).toBeNull();
  });

  it("draws the date row's day alone: its recordings, their casing and lift rides", () => {
    commitDay(DAY);

    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
    expect(drawnBy('trip-lines-recorded-casing')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
    expect(drawnBy('trip-lines-lift')).toEqual([`${SEASON_A}:lift`]);
    // Plans draw whatever the day.
    expect(drawnBy('trip-lines-planned')).toEqual([`${LINE_TRIP}:line`]);
    expect(drawnBy('trip-lines-planned-casing')).toEqual([`${LINE_TRIP}:line`]);
  });

  it('moves with the day, leaving no part of an earlier day drawn', () => {
    commitDay('2026-12-20');
    expect(recordedDrawn()).toEqual([`${SEASON_C}:line`, `${SEASON_C}:line`, `${SEASON_C}:lift`]);

    commitDay('2026-12-22');
    expect(recordedDrawn()).toEqual([]);
    expect(keyItem('season').hidden).toBe(true);
    expect(drawnBy('trip-lines-planned')).toEqual([`${LINE_TRIP}:line`]);
  });

  it("names the day's figures in the key, summed, beside Planned and Other", () => {
    commitDay(DAY);

    const key = document.getElementById('map-line-key');
    expect(key.hidden).toBe(false);
    expect(keyItem('season').hidden).toBe(false);
    // Each figure is kept whole: the line breaks only after a "·".
    const nb = (text) => text.replace(/ /g, '\u00a0');
    expect(keyItem('season').textContent.trim()).toBe(
      `${nb('Your season')}\u00a0· ${nb(weekday(DAY))}\u00a0· 22.8\u00a0km\u00a0· 2,322\u00a0m\u00a0↓`,
    );
    expect(keyItem('planned').hidden).toBe(false);
    expect(keyItem('other').hidden).toBe(false);
  });

  it('leaves the descent out of the key when it is unknown', () => {
    commitDay('2026-12-20');

    const day = weekday('2026-12-20').replace(/ /g, '\u00a0');
    expect(keyItem('season').textContent.trim())
      .toBe(`Your\u00a0season\u00a0· ${day}\u00a0· 5.0\u00a0km`);
    commitDay(DAY);
  });

  it('draws none with Conditions off, keeps the tick, and comes back with it', () => {
    conditions(false);

    expect(recordedDrawn()).toEqual([]);
    expect(keyItem('season').hidden).toBe(true);
    expect(window.pwaYourSeasonLayer.isEnabled()).toBe(true);
    expect(localStorage.getItem(YOUR_SEASON_KEY)).toBeNull();
    expect(drawnBy('trip-lines-planned')).toEqual([`${LINE_TRIP}:line`]);

    conditions(true);

    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
    expect(keyItem('season').hidden).toBe(false);
  });

  it('unticked, draws none and writes its own choice alone', async () => {
    const routesBefore = localStorage.getItem(ROUTES_KEY);

    window.pwaYourSeasonLayer.hide();
    await settle();

    expect(recordedDrawn()).toEqual([]);
    expect(keyItem('season').hidden).toBe(true);
    expect(localStorage.getItem(YOUR_SEASON_KEY)).toBe('false');
    expect(localStorage.getItem(ROUTES_KEY)).toBe(routesBefore);
    expect(drawnBy('trip-lines-planned')).toEqual([`${LINE_TRIP}:line`]);

    window.pwaYourSeasonLayer.show();
    await settle();

    expect(localStorage.getItem(YOUR_SEASON_KEY)).toBe('true');
    expect(localStorage.getItem(ROUTES_KEY)).toBe(routesBefore);
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
  });

  it("opens a recording's sheet on a tap, as a recorded line did", async () => {
    rail.reset();
    fetch.mockClear();

    tapLayer('trip-lines-recorded', { trip_uuid: SEASON_A, kind: 'recorded', role: 'line', date: DAY });
    await settle();

    expect(fetch).toHaveBeenCalledWith(
      `/trips/${SEASON_A}/route.geojson`, { credentials: 'same-origin' },
    );
    expect(rail.last().feature.properties.name).toBe('Saturday tour');

    window.pwaRouteRail.close();
    await settle();
  });

  it('keeps an open recording drawn until its sheet closes, and closing keeps the new day', async () => {
    history.replaceState(null, '', '/map/?d=2026-12-01');
    scrubs.length = 0;
    await openTrip(SEASON_A, tripWith({ trip_uuid: SEASON_A, trip_date: DAY, recorded: true }));
    // The scrubber commits the silent move.
    commitDay(DAY);
    expect(scrubs).toEqual([{ date: DAY, silent: true }]);
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_B}:line`]);

    // The reader moves the day, switches Conditions off and unticks the row.
    commitDay('2026-12-22');
    conditions(false);
    window.pwaYourSeasonLayer.hide();
    await settle();

    expect(rail.state.open).toBe(true);
    expect(sources.has('trip-route')).toBe(true);
    expect(recordedDrawn()).toEqual([]);

    window.pwaRouteRail.close();
    await settle();

    expect(sources.has('trip-route')).toBe(false);
    // No move back to 1 December: the day the reader moved to stays.
    expect(scrubs).toEqual([{ date: DAY, silent: true }]);

    conditions(true);
    window.pwaYourSeasonLayer.show();
    await settle();
  });

  it("closing a recording opened on its day, with the day left, returns to the day before", async () => {
    history.replaceState(null, '', '/map/?d=2026-12-01');
    scrubs.length = 0;
    await openTrip(SEASON_A, tripWith({ trip_uuid: SEASON_A, trip_date: DAY }));
    commitDay(DAY);

    window.pwaRouteRail.close();
    await settle();

    expect(scrubs.at(-1)).toEqual({ date: '2026-12-01' });
  });

  afterAll(() => {
    tripLinesAnswer = TRIP_LINES_FC;
    history.replaceState(null, '', '/map/');
  });
});

describe('another route taking the trip\'s place (SNOW-1579)', () => {
  it("takes an unsaved trip's line off and restores the day, without a close", async () => {
    history.replaceState(null, '', '/map/?d=2026-02-01');
    await openTrip(TRIP_A, tripWith({ name: 'A' }));
    expect(sources.has('trip-route')).toBe(true);
    scrubs.length = 0;

    tapLayer('routes-line', { uuid: SAVED });
    await settle();

    expect(rail.state.open).toBe(true);
    expect(rail.last().feature.properties.uuid).toBe(SAVED);
    expect(sources.has('trip-route')).toBe(false);
    expect(scrubs).toEqual([{ date: '2026-02-01' }]);
  });

  it('a route tapped on the map moves no day', async () => {
    window.pwaRouteRail.close();
    await settle();
    scrubs.length = 0;

    tapLayer('routes-line', { uuid: SAVED });
    await settle();
    window.pwaRouteRail.close();
    await settle();

    expect(rail.last().feature.properties.uuid).toBe(SAVED);
    expect(scrubs).toEqual([]);
  });

  afterAll(() => {
    // The suites below boot the bundle again, and the scrubber's own
    // markup is not this file's to build.
    document.getElementById('season-scrubber')?.remove();
    routesAnswer = EMPTY_FC;
    history.replaceState(null, '', '/map/');
  });
});

describe('an Add observation arrival, ?trip=<uuid>&observe=1 (SNOW-1570)', () => {
  // The trip page's Add observation. Booted again, last, with the
  // parameter on the address bar, as the page's link arrives.
  const OBSERVED = '3f0c9e2a-8d7b-4c1e-9a65-2b4d6e8f0a13';

  it("opens the trip's panel, starts its Add observation and strips both", async () => {
    const addObservation = vi.fn(() => true);
    window.pwaRouteRail.addObservation = addObservation;
    rail.reset();
    history.replaceState(null, '', `/map/?trip=${OBSERVED}&observe=1&keep=1`);

    mapStub = stubMapLibre();
    // The style lists what was added, which the panel's open reads.
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(fetch).toHaveBeenCalledWith(`/trips/${OBSERVED}/route.geojson`, { credentials: 'same-origin' });
    // The panel a tap on the line opens, then its Add observation.
    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(addObservation).toHaveBeenCalledTimes(1);
    expect(location.search).toBe('?keep=1');
  });
});

describe('an Add observation arrival the opener cannot draw (SNOW-1570)', () => {
  // The opener's read fails, so the arrival falls through to the plain
  // ?trip= arrival, as if observe=1 had not been there.
  const FALLBACK = '9a1d4c7e-2b3f-4e5a-8c6d-7f0e1a2b3c4d';

  it('draws the trip as a plain arrival, and starts no Add observation', async () => {
    const addObservation = vi.fn(() => true);
    window.pwaRouteRail.addObservation = addObservation;
    rail.reset();
    history.replaceState(null, '', `/map/?trip=${FALLBACK}&observe=1`);
    // The first read of this trip is refused; every other read answers.
    let refused = false;
    const answer = fetch.getMockImplementation();
    fetch.mockImplementation((url) => {
      if (!refused && String(url).includes(FALLBACK)) {
        refused = true;
        return Promise.resolve({ ok: false, json: () => Promise.resolve({}) });
      }
      return answer(url);
    });

    mapStub = stubMapLibre();
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));

    const calls = fetch.mock.calls.filter(([url]) => String(url).includes(FALLBACK));
    // Once by the opener, refused, then once by the plain arrival.
    expect(calls).toHaveLength(2);
    expect(sources.get('trip-route').data.features[0].properties.name).toBe('Saturday tour');
    expect(addObservation).not.toHaveBeenCalled();
    // SNOW-1579: the plain arrival opens the trip's panel too.
    expect(rail.last().feature.properties.name).toBe('Saturday tour');
    expect(location.search).toBe('');
  });
});

describe("a line's own link, ?line=<token> (SNOW-1733)", () => {
  // Booted again, last, as the link's redirect arrives.
  const TOKEN = 'line-tok-abc';

  /**
   * Boot the map on `?line=` with lines:geojson answering `properties`.
   *
   * @param {object} properties The line Feature's properties.
   * @returns {Promise<void>}
   */
  async function arrive(properties) {
    rail.reset();
    scrubs.length = 0;
    history.replaceState(null, '', `/map/?line=${TOKEN}&keep=1`);
    const answer = fetch.getMockImplementation();
    fetch.mockImplementation((url) => {
      if (String(url).startsWith('/l/')) {
        return Promise.resolve({
          ok: true,
          json: () => Promise.resolve({
            type: 'FeatureCollection',
            features: [{ ...TRIP_FC.features[0], properties }],
          }),
        });
      }
      return answer(url);
    });
    mapStub = stubMapLibre();
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await new Promise((resolve) => setTimeout(resolve, 0));
    await new Promise((resolve) => setTimeout(resolve, 0));
    fetch.mockImplementation(answer);
  }

  const ROUTE_PROPS = {
    kind: 'route',
    line_token: TOKEN,
    name: 'Haute Route',
    bounds: [7.0, 46.0, 7.0, 46.01],
    distance_m: 1100,
    urls: { terrain: `/l/${TOKEN}/terrain.json` },
    save_url: `/l/partials/${TOKEN}/save/`,
    signin_url: `/account/sign-in/?next=%2Fmap%2F%3Fline%3D${TOKEN}`,
  };

  it("draws a route's line from lines:geojson, strips ?line= and moves no day", async () => {
    await arrive(ROUTE_PROPS);

    expect(fetch).toHaveBeenCalledWith(`/l/${TOKEN}/line.geojson`, { credentials: 'same-origin' });
    expect(sources.get('trip-route').data.features[0].properties.name).toBe('Haute Route');
    expect(location.search).toBe('?keep=1');
    expect(scrubs).toEqual([]);
  });

  it('opens the panel with Save a copy, signed out a sign-in back to the line', async () => {
    await arrive(ROUTE_PROPS);

    const call = rail.last();
    expect(call.feature.properties.line_token).toBe(TOKEN);
    const claim = call.options.claim;
    expect(claim).toBeInstanceOf(HTMLAnchorElement);
    expect(claim.textContent).toBe('Sign in to save a copy');
    expect(claim.getAttribute('href')).toBe(ROUTE_PROPS.signin_url);
  });

  it("moves the date row to a trip's day", async () => {
    await arrive({ ...ROUTE_PROPS, name: 'Pigne', trip_date: '2026-12-20' });

    expect(scrubs[0]).toEqual({ date: '2026-12-20', silent: true });
  });
});

describe('Routes stored off, Your season on, at a fresh boot (SNOW-1742)', () => {
  /** What a layer's layout says, as map.js last wrote it. */
  const shownOf = (id) => ((layers.get(id) || {}).layout || {}).visibility;
  const stored = () => ({
    routes: localStorage.getItem(ROUTES_KEY),
    season: localStorage.getItem(YOUR_SEASON_KEY),
  });

  beforeAll(async () => {
    localStorage.clear();
    localStorage.setItem(ROUTES_KEY, 'false');
    layers.clear();
    sources.clear();
    rail.reset();
    tripLinesAnswer = SEASON_FC;
    history.replaceState(null, '', '/map/');
    mapStub = stubMapLibre();
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await settle();
    await settle();
    commitDay(DAY);
  });

  afterAll(() => {
    tripLinesAnswer = TRIP_LINES_FC;
  });

  it('draws the day\'s recordings with no routes drawn, and wrote neither choice', () => {
    expect(stored()).toEqual({ routes: 'false', season: null });
    expect(layers.has('routes-line')).toBe(false);
    expect(shownOf('trip-lines-recorded')).toBe('visible');
    expect(shownOf('trip-lines-planned')).toBe('none');
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
    expect(drawnBy('trip-lines-planned')).toEqual([]);
  });

  it('keys the day alone: Planned and Other are not drawn', () => {
    const key = document.getElementById('map-line-key');
    expect(key.hidden).toBe(false);
    expect(key.querySelector('[data-line-key-item="season"]').hidden).toBe(false);
    expect(key.querySelector('[data-line-key-item="planned"]').hidden).toBe(true);
    expect(key.querySelector('[data-line-key-item="other"]').hidden).toBe(true);
  });

  it('unticking Your season writes its choice alone', async () => {
    window.pwaYourSeasonLayer.hide();
    await settle();

    expect(stored()).toEqual({ routes: 'false', season: 'false' });
    expect(shownOf('trip-lines-recorded')).toBe('none');
    expect(document.getElementById('map-line-key').hidden).toBe(true);
  });

  it('switching Routes on writes its choice alone, and draws the plans', async () => {
    window.pwaRoutesOverlay.show();
    await settle();
    await settle();

    expect(stored()).toEqual({ routes: 'true', season: 'false' });
    expect(layers.has('routes-line')).toBe(true);
    expect(shownOf('trip-lines-planned')).toBe('visible');
    expect(shownOf('trip-lines-recorded')).toBe('none');
    expect(drawnBy('trip-lines-planned')).toEqual([`${LINE_TRIP}:line`]);
  });

  it('a trip change reads the lines again and writes neither choice', async () => {
    fetch.mockClear();

    document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
    await settle();

    expect(fetch).toHaveBeenCalledWith('/trips/lines.geojson', { credentials: 'same-origin' });
    expect(stored()).toEqual({ routes: 'true', season: 'false' });
  });

  it('a basemap swap draws each again as its own switch says, and writes neither', async () => {
    layers.clear();
    sources.clear();
    for (const handler of mapStub.handlers.styledata || []) handler();
    await settle();

    expect(sources.has('trip-lines')).toBe(true);
    expect(shownOf('trip-lines-planned')).toBe('visible');
    expect(shownOf('trip-lines-recorded')).toBe('none');
    expect(stored()).toEqual({ routes: 'true', season: 'false' });

    window.pwaYourSeasonLayer.show();
    await settle();

    expect(stored()).toEqual({ routes: 'true', season: 'true' });
    expect(shownOf('trip-lines-recorded')).toBe('visible');
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
  });

  it('a basemap swap with Routes off still draws the day\'s recordings', async () => {
    window.pwaRoutesOverlay.hide();
    layers.clear();
    sources.clear();
    for (const handler of mapStub.handlers.styledata || []) handler();
    await settle();

    expect(stored()).toEqual({ routes: 'false', season: 'true' });
    expect(shownOf('trip-lines-recorded')).toBe('visible');
    expect(shownOf('trip-lines-planned')).toBe('none');
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);
  });
});

describe('a first read superseded before anything is held (SNOW-1742)', () => {
  const shownOf = (id) => ((layers.get(id) || {}).layout || {}).visibility;
  // Every read of the trip lines while `holding`, answered by the test.
  // The earlier boots' maps read too on a trip change, before this one.
  const held = [];
  let holding = true;
  let answer;

  /**
   * Answer held reads of the trip lines.
   *
   * @param {number} count How many, oldest first.
   */
  const release = async (count) => {
    for (const resolve of held.splice(0, count)) {
      resolve({ ok: true, json: () => Promise.resolve(tripLinesAnswer) });
    }
    await settle();
    await settle();
  };

  beforeAll(async () => {
    localStorage.clear();
    localStorage.setItem(ROUTES_KEY, 'false');
    layers.clear();
    sources.clear();
    rail.reset();
    tripLinesAnswer = SEASON_FC;
    history.replaceState(null, '', '/map/');
    answer = fetch.getMockImplementation();
    fetch.mockImplementation((url) => (
      holding && String(url).includes('/trips/lines.geojson')
        ? new Promise((resolve) => { held.push(resolve); })
        : answer(url)
    ));
    mapStub = stubMapLibre();
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await settle();
    commitDay(DAY);
  });

  afterAll(() => {
    fetch.mockImplementation(answer);
    tripLinesAnswer = TRIP_LINES_FC;
  });

  it('still installs Your season with Routes off, once the later read lands', async () => {
    // Only this boot's first read waits so far.
    expect(held).toHaveLength(1);
    // Routes on and off again while it waits: its load is done, so a trip
    // change reads the lines a second time (this map's read is the last).
    window.pwaRoutesOverlay.show();
    await settle();
    window.pwaRoutesOverlay.hide();
    await settle();
    document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
    await settle();
    expect(held.length).toBeGreaterThan(1);
    holding = false;

    // The first read answers, superseded, before anything is held…
    await release(1);
    // …then the later ones land.
    await release(held.length);

    expect(shownOf('trip-lines-recorded')).toBe('visible');
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_A}:line`, `${SEASON_B}:line`]);

    // Your season's load finished on the later read: ticking it again
    // reads nothing, where a load left undone would start over.
    fetch.mockClear();
    window.pwaYourSeasonLayer.hide();
    window.pwaYourSeasonLayer.show();
    await settle();

    expect(fetch).not.toHaveBeenCalledWith('/trips/lines.geojson', { credentials: 'same-origin' });
    expect(shownOf('trip-lines-recorded')).toBe('visible');
  });
});

describe('a trip opened before Your season lands, with Routes off (SNOW-1742)', () => {
  // The trip lines' read is held until the trip's sheet is open, as a slow
  // feed does behind a deep link: their install must fade the other
  // recordings for the open selection (design rule 8), as the routes'
  // install did before Your season could install them alone.
  const held = [];
  let answer;

  beforeAll(async () => {
    localStorage.clear();
    localStorage.setItem(ROUTES_KEY, 'false');
    layers.clear();
    sources.clear();
    rail.reset();
    tripLinesAnswer = SEASON_FC;
    history.replaceState(null, '', '/map/');
    answer = fetch.getMockImplementation();
    fetch.mockImplementation((url) => (
      String(url).includes('/trips/lines.geojson')
        ? new Promise((resolve) => { held.push(resolve); })
        : answer(url)
    ));
    mapStub = stubMapLibre();
    mapStub.getStyle = () => ({
      layers: [...layers.keys()].map((id) => ({ id })),
      sources: Object.fromEntries([...sources.keys()].map((id) => [id, {}])),
    });
    loadMapBundle();
    for (const handler of mapStub.handlers.load || []) await handler();
    await settle();
    commitDay(DAY);
  });

  afterAll(() => {
    fetch.mockImplementation(answer);
    tripLinesAnswer = TRIP_LINES_FC;
    window.pwaRouteRail.close();
  });

  it('fades the other recordings once the lines land under the open sheet', async () => {
    await openTrip(SEASON_A, tripWith({ trip_uuid: SEASON_A, trip_date: DAY, recorded: true }));
    expect(rail.state.open).toBe(true);
    expect(layers.has('trip-lines-recorded')).toBe(false);

    for (const resolve of held.splice(0)) {
      resolve({ ok: true, json: () => Promise.resolve(tripLinesAnswer) });
    }
    await settle();
    await settle();

    expect(layers.has('routes-line')).toBe(false);
    expect(drawnBy('trip-lines-recorded')).toEqual([`${SEASON_B}:line`]);
    const drawing = window.pwaRouteDrawingCore;
    const defs = drawing.kindLineLayers({
      prefix: 'trip-lines', source: 'trip-lines', plannedVisible: false, recordedVisible: true,
    });
    const faded = drawing.selectionPaint(defs, {});
    for (const id of ['trip-lines-recorded', 'trip-lines-recorded-casing']) {
      const [, property, value] = faded.find(([layer]) => layer === id);
      expect(mapStub.getPaintProperty(id, property)).toEqual(value);
      expect(value).not.toEqual(defs.find((layer) => layer.id === id).paint[property]);
    }
    expect(localStorage.getItem(ROUTES_KEY)).toBe('false');
  });
});
