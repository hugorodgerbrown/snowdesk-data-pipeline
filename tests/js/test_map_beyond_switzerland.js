/*
 * tests/js/test_map_beyond_switzerland.js — the winter map past the Swiss
 * border on /map/ (SNOW-1460, static/js/map_beyond_switzerland.js).
 *
 * A stub MapLibre records `addProtocol` and holds a style the splice can
 * read and add to; a stub Worker records what the page posts and lets each
 * case answer it. The handlers are called directly, the way MapLibre calls
 * them (the test_map_terrain_filter_protocol.js pattern).
 *
 * What is pinned:
 *   - the three protocols (osmclip, alpinerelief and SNOW-1533's
 *     dem-contours) are registered once per namespace, and only where the
 *     element names the OSM style (data-osm-style-url, SNOW-1615);
 *   - a contour worker starts on the first contour tile, with its init, and
 *     contour tiles alternate between a pool of two workers;
 *   - the splice adds the OSM and relief sources and layers once, re-runs
 *     after a second style.load (a basemap swap), and adds nothing twice
 *     however many styledata events follow;
 *   - a handler starts its worker with an init, posts {id, url} and
 *     resolves with the bytes of the matching reply;
 *   - an error reply, or the worker failing, rejects;
 *   - an abort posts a cancel and rejects with an AbortError;
 *   - the 3D view is handed the Alpine gate;
 *   - the relief tuning: tune keys the relief tiles (setTiles), posts to a
 *     started worker or rides in an unstarted one's init, survives a
 *     basemap swap, and a saved tuning is read only with data-relief-tuning;
 *   - attach (the GPX Explorer, SNOW-1540): a map drawn after the file has
 *     run is spliced, a second map reuses the first one's workers and
 *     protocols, and an element with no OSM style gets nothing;
 *   - with the map bundle booted, the attribution panel names
 *     OpenStreetMap once the splice has added its source (map.js's id cache
 *     is cleared by a sourcedata for an id it does not hold).
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/swisstopo_extent.js';
import '../../static/js/beyond_switzerland_core.js';
import '../../static/js/osm_clip_core.js';
import '../../static/js/alpine_relief_core.js';
import { loadMapBundle } from './_load_map_bundle.js';

const core = window.pwaBeyondSwitzerlandCore;
const BASE_URL = 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json';
const RELIEF_URL = 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.relief.vt/v1.0.0/tiles.json';
const SWISSTOPO_CREDIT = '© swisstopo';

/** A cut of the winter style: enough for a plan. */
function winterStyle() {
  return {
    version: 8,
    name: 'basemap-winter_v1.19.0',
    sprite: 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/v1.26.0/sprite/sprite',
    sources: {
      relief_v1: { type: 'vector', url: RELIEF_URL },
      base_v1: { type: 'vector', url: BASE_URL },
    },
    layers: [
      { id: 'background', type: 'background' },
      { id: 'hillshade_grey', type: 'fill', source: 'relief_v1', 'source-layer': 'hillshade' },
      { id: 'landcover', type: 'fill', source: 'base_v1', 'source-layer': 'landcover' },
      { id: 'road_fill', type: 'line', source: 'base_v1', 'source-layer': 'transportation' },
    ],
  };
}

/** Every Worker the page started, newest last. */
const workers = [];

/** A Worker stub: records posts, and lets a case send it replies. */
class StubWorker {
  /** @param {string} url */
  constructor(url) {
    this.url = url;
    this.posted = [];
    this.listeners = {};
    this.terminated = false;
    workers.push(this);
  }

  postMessage(message) {
    this.posted.push(message);
  }

  addEventListener(type, listener) {
    (this.listeners[type] ||= []).push(listener);
  }

  terminate() {
    this.terminated = true;
  }

  /** Answer as the worker would. */
  reply(data) {
    for (const listener of this.listeners.message || []) listener({ data });
  }

  /** Fail as a worker whose script throws would. */
  fail() {
    for (const listener of this.listeners.error || []) listener(new Event('error'));
  }

  /** The tile requests posted, without the init. */
  requests() {
    return this.posted.filter((message) => message.type !== 'init');
  }
}

/** The #map element map_beyond_switzerland.js reads its URLs from. */
function mapElement(withStyle = true, tuning = false, contours = true) {
  const contourAttrs = contours
    ? `data-contour-worker-url="/static/js/contour_worker.js"
       data-contour-core-url="/static/js/contour_core.js"`
    : '';
  const attrs = withStyle
    ? `data-osm-clip-worker-url="/static/js/osm_clip_worker.js"
       data-alpine-relief-worker-url="/static/js/alpine_relief_worker.js"
       ${contourAttrs}
       data-vector-tile-kit-url="/static/js/vector_tile_kit.min.js"
       data-osm-clip-core-url="/static/js/osm_clip_core.js"
       data-alpine-relief-core-url="/static/js/alpine_relief_core.js"
       data-osm-style-url="https://tiles.openfreemap.org/styles/liberty"
       data-dem-tile-url="https://tiles.mapterhorn.com/{z}/{x}/{y}.webp"
       ${tuning ? 'data-relief-tuning' : ''}`
    : '';
  return `<div id="map" ${attrs}></div>`;
}

/**
 * A map holding a style, with sources and layers the splice adds to.
 *
 * @returns {object} The stub, with `handlers`, `fire` and `swapStyle`.
 */
function stubMap() {
  const handlers = {};
  let style = winterStyle();
  const sources = new Map();
  const layers = [];
  const map = {
    handlers,
    addSource: vi.fn((id, def) => {
      // MapLibre's raster and vector sources take new tiles in place.
      const source = { ...def, setTiles: vi.fn((tiles) => { source.tiles = tiles; }) };
      sources.set(id, source);
    }),
    addLayer: vi.fn((layer, beforeId) => {
      const at = beforeId ? layers.findIndex((l) => l.id === beforeId) : -1;
      if (at >= 0) layers.splice(at, 0, layer);
      else layers.push(layer);
    }),
    getSource: (id) => sources.get(id) || null,
    getLayer: (id) => layers.find((l) => l.id === id) || null,
    isStyleLoaded: () => true,
    getStyle: () => ({ ...style, sources: Object.fromEntries(sources), layers: [...layers] }),
    on: (ev, cb) => { (handlers[ev] ||= []).push(cb); },
    fire: (ev, e) => { for (const cb of handlers[ev] || []) cb(e); },
    /** What a setStyle does: the old style's sources and layers go. */
    swapStyle() {
      style = winterStyle();
      sources.clear();
      layers.length = 0;
      for (const [id, def] of Object.entries(style.sources)) sources.set(id, def);
      layers.push(...style.layers);
    },
    layerIds: () => layers.map((l) => l.id),
  };
  map.swapStyle();
  return map;
}

/**
 * Load the runtime over a stub map.
 *
 * @param {{withStyle?: boolean, tuning?: boolean}} [options]
 * @returns {Promise<{map: object, maplibre: object, setCoverage: Function}>}
 */
async function boot({ withStyle = true, tuning = false, contours = true } = {}) {
  document.body.innerHTML = mapElement(withStyle, tuning, contours);
  const map = stubMap();
  const maplibre = { addProtocol: vi.fn() };
  const setCoverage = vi.fn();
  window.snowdeskMap = map;
  window.maplibregl = maplibre;
  window.pwaMapView = { setCoverage };
  vi.stubGlobal('Worker', StubWorker);
  vi.resetModules();
  await import('../../static/js/map_beyond_switzerland.js');
  return { map, maplibre, setCoverage };
}

/** The handler registered for a protocol. */
function handlerFor(maplibre, protocol) {
  const call = maplibre.addProtocol.mock.calls.find(([name]) => name === protocol);
  return call ? call[1] : null;
}

afterEach(() => {
  vi.unstubAllGlobals();
  workers.length = 0;
  delete window.snowdeskMap;
  delete window.maplibregl;
  delete window.pwaMapView;
  delete window.pwaBeyondSwitzerland;
  delete window.pwaBeyondSwitzerlandAttach;
  delete window.pwaConnectivity;
  window.localStorage.clear();
});

describe('the protocols', () => {
  it('registers osmclip://, alpinerelief:// and dem-contours:// once where the page names the OSM style', async () => {
    const { maplibre } = await boot();
    const names = maplibre.addProtocol.mock.calls.map(([name]) => name);
    expect(names).toEqual(['osmclip', 'alpinerelief', 'dem-contours']);
  });

  it('leaves dem-contours:// and the contours out with the kill switch off', async () => {
    const { map, maplibre } = await boot({ contours: false });
    const names = maplibre.addProtocol.mock.calls.map(([name]) => name);
    expect(names).toEqual(['osmclip', 'alpinerelief']);
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
    expect(map.getSource(core.CONTOUR_SOURCE_ID)).toBeFalsy();
    expect(map.layerIds().filter((id) => id.startsWith(`${core.LAYER_PREFIX}contour`))).toEqual([]);
  });

  it('registers nothing, and splices nothing, without the OSM style', async () => {
    const { map, maplibre, setCoverage } = await boot({ withStyle: false });
    expect(maplibre.addProtocol).not.toHaveBeenCalled();
    expect(map.addSource.mock.calls.filter(([id]) => id.startsWith('beyond-'))).toEqual([]);
    expect(setCoverage).not.toHaveBeenCalled();
    expect(window.pwaBeyondSwitzerland).toBeUndefined();
  });
});

describe('the splice', () => {
  it('adds the OSM and relief sources and layers at once, when the style has loaded', async () => {
    const { map } = await boot();
    expect(map.getSource(core.OSM_SOURCE_ID).tiles).toEqual(['osmclip://{z}/{x}/{y}']);
    expect(map.getSource(core.RELIEF_SOURCE_ID)).toBeTruthy();
    expect(map.getSource(core.CONTOUR_SOURCE_ID).tiles).toEqual(['dem-contours://{z}/{x}/{y}']);
    const ids = map.layerIds();
    expect(ids.indexOf(core.RELIEF_LAYER_ID)).toBe(ids.indexOf('hillshade_grey') + 1);
    expect(ids).toContain(`${core.LAYER_PREFIX}road_fill`);
    expect(ids.indexOf(`${core.LAYER_PREFIX}road_fill`)).toBe(ids.indexOf('road_fill') + 1);
  });

  it('re-runs after a second style.load, adding nothing twice', async () => {
    const { map } = await boot();
    const added = map.addLayer.mock.calls.length;
    expect(added).toBeGreaterThan(0);
    // styledata fires many times on one style: nothing more is added.
    map.fire('styledata');
    map.fire('style.load');
    expect(map.addLayer.mock.calls.length).toBe(added);

    // A basemap swap drops the splice with the old style; it comes back once.
    map.swapStyle();
    map.fire('style.load');
    map.fire('styledata');
    map.fire('styledata');
    expect(map.addLayer.mock.calls.length).toBe(added * 2);
    const ids = map.layerIds();
    expect(new Set(ids).size).toBe(ids.length);
    expect(map.addSource.mock.calls.filter(([id]) => id === core.OSM_SOURCE_ID)).toHaveLength(2);
  });

  it('splices while isStyleLoaded() is still false, as it is at style.load in MapLibre 4.x', async () => {
    const { map } = await boot();
    map.swapStyle();
    // Tiles and the sprite are still loading: MapLibre says not loaded, and
    // may never fire another styledata once it goes idle.
    map.isStyleLoaded = () => false;
    map.fire('style.load');
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
    expect(map.layerIds()).toContain(`${core.LAYER_PREFIX}road_fill`);
  });

  it('finishes a splice that threw partway on the next style event', async () => {
    const { map } = await boot();
    map.swapStyle();
    const realAdd = map.addLayer.getMockImplementation();
    let calls = 0;
    map.addLayer.mockImplementation((layer, beforeId) => {
      calls += 1;
      if (calls === 3) throw new Error('mid-swap');
      realAdd(layer, beforeId);
    });
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    expect(() => map.fire('style.load')).not.toThrow();
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
    map.addLayer.mockImplementation(realAdd);
    map.fire('styledata');
    const ids = map.layerIds();
    expect(ids).toContain(`${core.LAYER_PREFIX}road_fill`);
    expect(new Set(ids).size).toBe(ids.length);
  });

  it('leaves a style that is not the winter one alone', async () => {
    const { map } = await boot();
    map.swapStyle();
    map.getStyle = () => ({ version: 8, name: 'OpenFreeMap Liberty', sources: {}, layers: [] });
    map.fire('style.load');
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeNull();
  });

  it('hands the 3D view the Alpine gate', async () => {
    const { setCoverage } = await boot();
    expect(setCoverage).toHaveBeenCalledWith(core.ALPINE_GATE);
  });
});

describe('a protocol handler', () => {
  const TILE = 'osmclip://10/533/358';

  it('starts its worker with an init, posts the tile and resolves with the bytes', async () => {
    const { maplibre } = await boot();
    expect(workers).toHaveLength(0);
    const pending = handlerFor(maplibre, 'osmclip')({ url: TILE }, new AbortController());
    const [worker] = workers;
    expect(worker.url).toBe('/static/js/osm_clip_worker.js');
    expect(worker.posted[0]).toMatchObject({
      type: 'init',
      kitUrl: '/static/js/vector_tile_kit.min.js',
      coreUrl: '/static/js/osm_clip_core.js',
      styleUrl: 'https://tiles.openfreemap.org/styles/liberty',
      extent: window.pwaSwisstopoExtent.EXTENT,
    });
    const [request] = worker.requests();
    expect(request).toEqual({ id: expect.any(Number), url: TILE });
    const bytes = new ArrayBuffer(8);
    worker.reply({ id: request.id, data: bytes });
    await expect(pending).resolves.toEqual({ data: bytes });
  });

  it('starts one worker per protocol, and reuses it', async () => {
    const { maplibre } = await boot();
    const osm = handlerFor(maplibre, 'osmclip');
    const relief = handlerFor(maplibre, 'alpinerelief');
    osm({ url: TILE }, new AbortController());
    osm({ url: 'osmclip://10/534/358' }, new AbortController());
    relief({ url: 'alpinerelief://10/533/358' }, new AbortController());
    expect(workers.map((w) => w.url)).toEqual([
      '/static/js/osm_clip_worker.js',
      '/static/js/alpine_relief_worker.js',
    ]);
    expect(workers[1].posted[0]).toMatchObject({
      type: 'init',
      coreUrl: '/static/js/alpine_relief_core.js',
      demTileUrl: 'https://tiles.mapterhorn.com/{z}/{x}/{y}.webp',
      relief: window.pwaSwisstopoExtent.DETAILED_RELIEF,
    });
    expect(workers[0].requests()).toHaveLength(2);
  });

  it('starts the contour worker on the first contour tile, with its init', async () => {
    const { maplibre } = await boot();
    const contours = handlerFor(maplibre, 'dem-contours');
    expect(workers).toHaveLength(0);
    const pending = contours({ url: 'dem-contours://12/2165/1435' }, new AbortController());
    expect(workers.map((w) => w.url)).toEqual(['/static/js/contour_worker.js']);
    expect(workers[0].posted[0]).toEqual({
      type: 'init',
      kitUrl: '/static/js/vector_tile_kit.min.js',
      clipCoreUrl: '/static/js/osm_clip_core.js',
      coreUrl: '/static/js/contour_core.js',
      demTileUrl: 'https://tiles.mapterhorn.com/{z}/{x}/{y}.webp',
      extent: window.pwaSwisstopoExtent.EXTENT,
      gate: core.ALPINE_GATE,
    });
    const [request] = workers[0].requests();
    expect(request).toEqual({ id: expect.any(Number), url: 'dem-contours://12/2165/1435' });
    const bytes = new ArrayBuffer(4);
    workers[0].reply({ id: request.id, data: bytes });
    await expect(pending).resolves.toEqual({ data: bytes });
  });

  it('alternates contour tiles between a pool of two workers, each with its own init', async () => {
    const { maplibre } = await boot();
    const contours = handlerFor(maplibre, 'dem-contours');
    const tiles = [2165, 2166, 2167, 2168, 2169].map((x) => `dem-contours://12/${x}/1435`);
    for (const tile of tiles) contours({ url: tile }, new AbortController());
    expect(workers.map((w) => w.url)).toEqual(['/static/js/contour_worker.js', '/static/js/contour_worker.js']);
    for (const worker of workers) {
      expect(worker.posted.filter((m) => m.type === 'init')).toHaveLength(1);
    }
    expect(workers[0].requests().map((r) => r.url)).toEqual([tiles[0], tiles[2], tiles[4]]);
    expect(workers[1].requests().map((r) => r.url)).toEqual([tiles[1], tiles[3]]);
    // Each answers its own: a reply on the second resolves its tile.
    const pending = contours({ url: 'dem-contours://12/2170/1435' }, new AbortController());
    const [request] = workers[1].requests().slice(-1);
    const bytes = new ArrayBuffer(2);
    workers[1].reply({ id: request.id, data: bytes });
    await expect(pending).resolves.toEqual({ data: bytes });
  });

  it('rejects on an error reply', async () => {
    const { maplibre } = await boot();
    const pending = handlerFor(maplibre, 'alpinerelief')({ url: 'alpinerelief://10/533/358' }, new AbortController());
    const [request] = workers[0].requests();
    workers[0].reply({ id: request.id, error: 'alpine_relief: elevation tile 503' });
    await expect(pending).rejects.toThrow('elevation tile 503');
  });

  it('rejects every request in flight when the worker fails, and starts a new one next', async () => {
    const { maplibre } = await boot();
    const osm = handlerFor(maplibre, 'osmclip');
    const first = osm({ url: TILE }, new AbortController());
    workers[0].fail();
    await expect(first).rejects.toThrow('failed');
    expect(workers[0].terminated).toBe(true);
    osm({ url: TILE }, new AbortController());
    expect(workers).toHaveLength(2);
  });

  it('does not start a worker that failed offline again until the network is back', async () => {
    // Hugo, 2 Dec 2026: in Offline mode, with contour_worker.js not on the
    // device, every contour tile batch asked the service worker for the
    // script again, twice (one per pool worker), for as long as he panned.
    window.pwaConnectivity = { isOnline: () => false };
    const { maplibre } = await boot();
    const contours = handlerFor(maplibre, 'dem-contours');
    const first = contours({ url: 'dem-contours://12/2165/1435' }, new AbortController());
    workers[0].fail();
    await expect(first).rejects.toThrow('failed');

    // The pool's next turn starts the second worker once; the third tile
    // returns to the held first and starts nothing.
    const second = contours({ url: 'dem-contours://12/2166/1435' }, new AbortController());
    workers[1].fail();
    await expect(second).rejects.toThrow('failed');
    await expect(contours({ url: 'dem-contours://12/2167/1435' }, new AbortController())).rejects.toThrow('unavailable offline');
    await expect(contours({ url: 'dem-contours://12/2168/1435' }, new AbortController())).rejects.toThrow('unavailable offline');
    expect(workers).toHaveLength(2);

    document.dispatchEvent(new CustomEvent('snowdesk:connectivity-changed', { detail: { online: true } }));
    contours({ url: 'dem-contours://12/2169/1435' }, new AbortController());
    expect(workers).toHaveLength(3);
  });

  it('posts a cancel on abort and rejects with an AbortError', async () => {
    const { maplibre } = await boot();
    const controller = new AbortController();
    const pending = handlerFor(maplibre, 'osmclip')({ url: TILE }, controller);
    const [request] = workers[0].requests();
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
    expect(workers[0].posted.at(-1)).toEqual({ type: 'cancel', id: request.id });
    // A late reply for the aborted tile is dropped.
    workers[0].reply({ id: request.id, data: new ArrayBuffer(1) });
  });
});

/*
 * The attribution panel, with the real map bundle booted: map.js caches the
 * style's source ids at style.load, and the OSM source arrives after it.
 */
describe('the attribution, with the map bundle', () => {
  let bundleMap;

  /** A MapLibre stub the bundle boots over, with sources the splice adds to. */
  function bundleStub() {
    const handlers = {};
    const sources = new Map([
      ['base_v1', { type: 'vector', url: BASE_URL, attribution: SWISSTOPO_CREDIT }],
      ['relief_v1', { type: 'vector', url: RELIEF_URL, attribution: SWISSTOPO_CREDIT }],
    ]);
    const layers = [...winterStyle().layers];
    const map = {
      handlers,
      on: (ev, a, b) => { (handlers[ev] ||= []).push(typeof a === 'function' ? a : b); },
      once: () => {},
      off: () => {},
      addControl: () => {},
      removeControl: () => {},
      getLayer: (id) => layers.find((l) => l.id === id) || null,
      getFilter: () => null,
      getLayoutProperty: () => null,
      getPaintProperty: () => null,
      getFeatureState: () => ({}),
      isSourceLoaded: () => true,
      getSource: (id) => sources.get(id) || null,
      addSource: (id, def) => { sources.set(id, def); },
      addLayer: (layer) => { layers.push(layer); },
      removeLayer: () => {},
      removeSource: () => {},
      setLayoutProperty: () => {},
      setPaintProperty: () => {},
      setFilter: () => {},
      setFeatureState: () => {},
      removeFeatureState: () => {},
      setStyle: () => {},
      isStyleLoaded: () => true,
      getStyle: () => ({ ...winterStyle(), sources: Object.fromEntries(sources), layers: [...layers] }),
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
      getCenter: () => ({ lng: 10.3, lat: 47.1 }),
      getBounds: () => ({ getWest: () => 9, getSouth: () => 46.5, getEast: () => 11.5, getNorth: () => 47.6 }),
      project: () => ({ x: 0, y: 0 }),
      unproject: () => ({ lng: 10.3, lat: 47.1 }),
      queryRenderedFeatures: () => [],
      resize: () => {},
    };
    window.maplibregl = {
      Map: function () { return map; },
      Popup: function () {
        return { setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }), remove: () => {} };
      },
      GeolocateControl: function () { return { on: () => {} }; },
      AttributionControl: function () { return {}; },
      MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
      addProtocol: vi.fn(),
    };
    return map;
  }

  it('names OpenStreetMap once the splice has added its source', async () => {
    document.body.innerHTML = `
      ${mapElement(true).replace('<div id="map"', `<div id="map"
        data-regions-url="/api/regions.geojson"
        data-ratings-url="/api/ratings.json"
        data-resorts-url="/api/resorts.json"
        data-default-basemap-key="swisstopo_winter"
        data-season-end="2026-05-31"`)}
      <section id="map-attribution-section"><p id="map-attribution-text"></p></section>
      <p id="map-full-credits"></p>`;
    bundleMap = bundleStub();
    window.pwaDb = { get: async () => undefined, put: async () => undefined, delete: async () => undefined };
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) })));
    vi.stubGlobal('Worker', StubWorker);
    vi.resetModules();
    await import('../../static/js/basemap_download_core.js');
    await import('../../static/js/search_core.js');
    await import('../../static/js/choropleth_core.js');
    // SNOW-1605: the page loads it ahead of map.js, which joins the credits
    // through it.
    await import('../../static/js/map_legend_core.js');
    loadMapBundle();
    const text = () => document.getElementById('map-attribution-text').innerHTML;

    // The boot style: swisstopo alone, and its ids cached.
    for (const handler of bundleMap.handlers['style.load'] || []) handler();
    expect(text()).toBe(SWISSTOPO_CREDIT);

    // The splice adds the OSM source; its first sourcedata names it.
    await import('../../static/js/map_beyond_switzerland.js');
    expect(bundleMap.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
    for (const handler of bundleMap.handlers.sourcedata || []) {
      handler({ sourceId: core.OSM_SOURCE_ID, sourceDataType: 'metadata' });
    }
    expect(text()).toContain('OpenStreetMap');
    expect(text()).toContain(SWISSTOPO_CREDIT);
    // SNOW-1597: full map's corner credits carry the same string.
    expect(document.getElementById('map-full-credits').innerHTML).toBe(text());

    // SNOW-1605: two sources that both credit Mapterhorn name it once, in
    // the key's "Map data" and in full map's corner credits alike.
    bundleMap.addSource('dem-probe', { type: 'raster-dem', attribution: '© Mapterhorn · Terrain Tiles' });
    bundleMap.addSource('classes-probe', {
      type: 'raster', attribution: 'swisstopo — swissALTI3D · © Mapterhorn',
    });
    for (const id of ['dem-probe', 'classes-probe']) {
      for (const handler of bundleMap.handlers.sourcedata || []) handler({ sourceId: id });
    }
    const times = (html) => html.split('Mapterhorn').length - 1;
    expect(text()).toContain('Terrain Tiles');
    expect(text()).toContain('swissALTI3D');
    expect(times(text())).toBe(1);
    expect(times(document.getElementById('map-full-credits').innerHTML)).toBe(1);
    delete window.pwaDb;
  });
});

describe('the relief tuning', () => {
  const reliefCore = window.pwaAlpineReliefCore;
  const STORAGE_KEY = 'snowdesk.map.reliefTuning';
  const LIGHT = { rockSlope: 45, rockStrength: 0.2, shadowStrength: 0.2, highlightStrength: 0.1 };
  const keyed = (tuning) => [`alpinerelief://{z}/{x}/{y}?v=${reliefCore.tuningKey(tuning)}`];

  it('boots on the defaults, the relief tiles unkeyed', async () => {
    const { map } = await boot();
    expect(window.pwaBeyondSwitzerland.tuning()).toEqual(reliefCore.TUNING_DEFAULTS);
    expect(window.pwaBeyondSwitzerland.TUNING_STORAGE_KEY).toBe(STORAGE_KEY);
    expect(map.getSource(core.RELIEF_SOURCE_ID).tiles).toEqual(['alpinerelief://{z}/{x}/{y}']);
  });

  it('keys the tiles, and hands an unstarted worker the tuning in its init', async () => {
    const { map, maplibre } = await boot();
    const source = map.getSource(core.RELIEF_SOURCE_ID);
    const tuning = window.pwaBeyondSwitzerland.tune(LIGHT);
    expect(tuning).toEqual(LIGHT);
    expect(source.setTiles).toHaveBeenCalledWith(keyed(LIGHT));
    expect(workers).toHaveLength(0);
    handlerFor(maplibre, 'alpinerelief')({ url: 'alpinerelief://10/533/358?v=x' }, new AbortController());
    expect(workers[0].posted[0]).toMatchObject({ type: 'init', tuning: LIGHT });
    expect(workers[0].posted.filter((m) => m.type === 'tune')).toEqual([]);
  });

  it('posts a tune to a started worker, normalised', async () => {
    const { map, maplibre } = await boot();
    handlerFor(maplibre, 'alpinerelief')({ url: 'alpinerelief://10/533/358' }, new AbortController());
    window.pwaBeyondSwitzerland.tune({ rockStrength: 3 });
    const expected = { ...reliefCore.TUNING_DEFAULTS, rockStrength: 1 };
    expect(workers[0].posted.at(-1)).toEqual({ type: 'tune', tuning: expected });
    expect(map.getSource(core.RELIEF_SOURCE_ID).setTiles).toHaveBeenLastCalledWith(keyed(expected));
  });

  it('keeps the key across a basemap swap', async () => {
    const { map } = await boot();
    window.pwaBeyondSwitzerland.tune(LIGHT);
    map.swapStyle();
    map.fire('style.load');
    expect(map.getSource(core.RELIEF_SOURCE_ID).tiles).toEqual(keyed(LIGHT));
  });

  it('reads a saved tuning back only with data-relief-tuning', async () => {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(LIGHT));
    const reader = await boot();
    expect(window.pwaBeyondSwitzerland.tuning()).toEqual(reliefCore.TUNING_DEFAULTS);
    expect(reader.map.getSource(core.RELIEF_SOURCE_ID).tiles).toEqual(['alpinerelief://{z}/{x}/{y}']);

    const staff = await boot({ tuning: true });
    expect(window.pwaBeyondSwitzerland.tuning()).toEqual(LIGHT);
    expect(staff.map.getSource(core.RELIEF_SOURCE_ID).tiles).toEqual(keyed(LIGHT));
  });

  it('falls back to the defaults on junk in storage', async () => {
    window.localStorage.setItem(STORAGE_KEY, '{not json');
    await boot({ tuning: true });
    expect(window.pwaBeyondSwitzerland.tuning()).toEqual(reliefCore.TUNING_DEFAULTS);
  });
});

describe('attach, for a map drawn later (SNOW-1540)', () => {
  /**
   * Load the runtime with no /map/ map, as the explorer's page does, and
   * give its data-* URLs to an element of its own.
   */
  async function bootLater(withStyle = true) {
    document.body.innerHTML = mapElement(withStyle).replace('id="map"', 'data-explorer');
    const maplibre = { addProtocol: vi.fn() };
    window.maplibregl = maplibre;
    vi.stubGlobal('Worker', StubWorker);
    vi.resetModules();
    await import('../../static/js/map_beyond_switzerland.js');
    return { maplibre, el: document.querySelector('[data-explorer]') };
  }

  it('publishes attach, and nothing for /map/, when the page has no /map/ map', async () => {
    const { maplibre } = await bootLater();
    expect(typeof window.pwaBeyondSwitzerlandAttach).toBe('function');
    expect(window.pwaBeyondSwitzerland).toBeUndefined();
    expect(maplibre.addProtocol).not.toHaveBeenCalled();
  });

  it('splices a map it is given, and again after its style reloads', async () => {
    const { maplibre, el } = await bootLater();
    const map = stubMap();
    const api = window.pwaBeyondSwitzerlandAttach(map, el);
    expect(api).toBeTruthy();
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
    expect(map.getSource(core.RELIEF_SOURCE_ID)).toBeTruthy();
    expect(maplibre.addProtocol.mock.calls.map(([name]) => name))
      .toEqual(['osmclip', 'alpinerelief', 'dem-contours']);
    map.swapStyle();
    map.fire('style.load');
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
  });

  it('reuses the first map\'s workers and protocols for a second map', async () => {
    const { maplibre, el } = await bootLater();
    const first = stubMap();
    window.pwaBeyondSwitzerlandAttach(first, el);
    // A tile request starts the OSM worker; it is never answered here.
    handlerFor(maplibre, 'osmclip')({ url: 'osmclip://1/2/3' }, new AbortController());
    const started = workers.length;
    expect(started).toBe(1);
    const second = stubMap();
    const api = window.pwaBeyondSwitzerlandAttach(second, el);
    expect(second.getSource(core.OSM_SOURCE_ID)).toBeTruthy();
    expect(maplibre.addProtocol).toHaveBeenCalledTimes(3);
    expect(workers.length).toBe(started);
    // The tuning acts on the map bound last.
    api.tune({});
    expect(second.getSource(core.RELIEF_SOURCE_ID).setTiles).toHaveBeenCalled();
    expect(first.getSource(core.RELIEF_SOURCE_ID).setTiles).not.toHaveBeenCalled();
  });

  it('gives an element with no OSM style nothing', async () => {
    const { maplibre, el } = await bootLater(false);
    const map = stubMap();
    expect(window.pwaBeyondSwitzerlandAttach(map, el)).toBeNull();
    expect(maplibre.addProtocol).not.toHaveBeenCalled();
    expect(map.getSource(core.OSM_SOURCE_ID)).toBeFalsy();
  });
});
