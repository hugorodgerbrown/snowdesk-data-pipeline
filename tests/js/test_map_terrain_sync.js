/*
 * tests/js/test_map_terrain_sync.js — "Sync with bulletin" on the map
 * (static/js/map.js, SNOW-1749): the terrain filter's layer painted by the
 * day's bulletins. The painting rules are test_terrain_sync_core.js's; this
 * is the state round them, and what each way of getting it wrong would show:
 *
 *   - another day's paint, or a hatch before the day is known;
 *   - the reader's own filter lost;
 *   - a choice made in the app holding where no switch can undo it;
 *   - a region hatched as having no bulletin because it loaded late.
 *
 * The bundle boots afresh for each case, on a MapLibre stub that records
 * the protocol handlers and the tile addresses.
 */

import { afterAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { clearSubjectNav, placeSubjectNav } from './_subject_nav.js';

const FILTER_SWITCH = 'snowdesk.map.overlay.terrain_filter';
const PROBLEM_SWITCH = 'snowdesk.map.overlay.problem_terrain';
const FILTER = 'snowdesk.map.terrain_filter';
const SYNC = 'snowdesk.map.terrain_filter.sync';
const TILE_URL = 'https://tiles.example.invalid/terrain-class/v1/{z}/{x}/{y}.png';
const DAY = '2026-03-15';
const NEXT = '2026-03-16';
// Inside CH-1 (lng 7, lat 46.5), and inside AT-1, a degree to the east.
const TILE = '14/8512/5820';
const EAST = '14/8557/5820';
const NORTH = [0];

const region = (id, west) => ({
  type: 'Feature',
  properties: { id, name: id, covered: true },
  geometry: {
    type: 'Polygon',
    coordinates: [[[west, 46], [west + 0.9, 46], [west + 0.9, 47], [west, 47], [west, 46]]],
  },
});
const rule = (over) => ({ rating: 3, aspects: NORTH, lower: 2000, upper: null, decided: true, ...over });
const payload = (date, rules, regions = { 'CH-1': 'b1' }) => ({ date, bulletins: { b1: rules }, regions });

const protocols = {};
/** The filter layer's last tile address. */
let address = '';
/** What the feed answers for a day: a payload, 'fail', or a promise of one. */
let days = {};
let asked = [];
/** Austria's regions: a list, or a promise of one. */
let abroad = [];
const abroadOf = (country) => (country === 'at' ? abroad : []);
let centre = { lng: 7.5, lat: 46.5 };
/** Whether the phone's bar is drawn, and who hears it come and go. */
let inBar = true;
let gateListeners = [];

function stubMapLibre() {
  const handlers = {};
  const layers = new Map();
  const sources = new Map();
  const map = {
    on: (ev, a, b) => { (handlers[ev] ||= []).push(typeof a === 'function' ? a : b); },
    once: (ev, cb) => { (handlers[ev] ||= []).push(cb); },
    getLayer: (id) => (layers.has(id) ? { id } : null),
    getSource: (id) => sources.get(id) || null,
    addSource: (id, def) => {
      if (!['regions', 'bulletin-terrain', 'terrain-filter'].includes(id)) return;
      if (id === 'terrain-filter') [address] = def.tiles;
      sources.set(id, {
        setData: () => {},
        setTiles: ([url]) => { if (id === 'terrain-filter') address = url; },
      });
    },
    addLayer: (def) => layers.set(def.id, def),
    getFeatureState: () => ({}),
    isStyleLoaded: () => true,
    isSourceLoaded: () => true,
    getStyle: () => ({ layers: [], sources: {} }),
    getCanvas: () => ({ style: {} }),
    getContainer: () => document.getElementById('map'),
    loaded: () => true,
    areTilesLoaded: () => true,
    listImages: () => [],
    hasImage: () => true,
    getZoom: () => 12,
    getBearing: () => 0,
    getPitch: () => 0,
    getCenter: () => centre,
    getBounds: () => ({ getWest: () => 7, getSouth: () => 46, getEast: () => 8, getNorth: () => 47 }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => centre,
    queryRenderedFeatures: () => [],
    getFilter: () => null,
    getLayoutProperty: () => undefined,
    getPaintProperty: () => undefined,
    handlers,
  };
  for (const name of [
    'off', 'addControl', 'removeControl', 'removeLayer', 'moveLayer', 'removeSource',
    'setLayoutProperty', 'setPaintProperty', 'setFilter', 'setFeatureState', 'removeFeatureState',
    'setStyle', 'addImage', 'triggerRepaint', 'fitBounds', 'easeTo', 'flyTo', 'resize',
  ]) map[name] = () => {};
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      return { setLngLat: () => ({ setHTML: () => ({ addTo: () => {} }) }), remove: () => {} };
    },
    GeolocateControl: function () { return { on: () => {} }; },
    AttributionControl: function () { return {}; },
    MercatorCoordinate: { fromLngLat: () => ({ x: 0, y: 0 }) },
    addProtocol: (name, handler) => { protocols[name] = handler; },
  };
  return map;
}

const settle = (ms = 200) => new Promise((r) => setTimeout(r, ms));

/** The tile origin: every pixel 35–40°, facing north, at 2,500 m. */
const classTile = () => {
  const pixels = new Uint8ClampedArray(256 * 256 * 4);
  for (let i = 0; i < pixels.length; i += 4) pixels.set([2500 >> 8, 2500 & 255, 7, 255], i);
  return Promise.resolve({ ok: true, status: 200, blob: async () => ({ pixels }) });
};

/** Boot the bundle from `stored`, and run the load handlers. */
async function boot(stored = {}, { waitForLoad = true } = {}) {
  localStorage.clear();
  const from = { [PROBLEM_SWITCH]: 'false', [FILTER_SWITCH]: 'true', ...stored };
  for (const [key, value] of Object.entries(from)) localStorage.setItem(key, value);
  window.history.replaceState({}, '', `/?d=${DAY}`);
  document.documentElement.setAttribute('data-phone-tabs', '');
  document.documentElement.setAttribute('data-app-bar', 'installed');
  placeSubjectNav(inBar);
  document.body.innerHTML = `
    <div id="map" data-regions-url="/api/regions.geojson" data-ratings-url="/api/ratings/"
         data-resorts-url="/api/resorts.json" data-default-basemap-key="swisstopo_winter"
         data-map-modes-enabled="true" data-terrain-filter-eligible="true"
         data-problem-terrain-enabled="true" data-terrain-class-tile-url="${TILE_URL}"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button><input id="search-input"></div>
    <ul id="search-results" hidden></ul>
    <div id="basemap-pill"><button id="basemap-toggle"></button></div>
    <div id="basemap-menu" hidden><ul role="menu"><li role="none">
      <button type="button" class="basemap-menu-item" data-basemap-key="swisstopo_winter"
              data-basemap-url="https://tiles.example.invalid/liberty.json" aria-checked="true">Winter</button>
    </li></ul></div>`;
  window.pwaDb = { get: vi.fn(async () => undefined), put: vi.fn(async () => {}), delete: vi.fn(async () => {}) };
  const map = stubMapLibre();
  vi.stubGlobal('matchMedia', (query) => {
    const bar = query === '(max-width: 639.98px)';
    return {
      get matches() { return bar && inBar; },
      addEventListener: (_type, fn) => { if (bar) gateListeners.push(fn); },
      removeEventListener: () => {},
      addListener: () => {},
      removeListener: () => {},
    };
  });
  vi.stubGlobal('ImageData', class { constructor(data) { this.data = data; } });
  vi.stubGlobal('createImageBitmap', async (source) => source);
  vi.stubGlobal('OffscreenCanvas', class {
    getContext() {
      let drawn;
      return {
        drawImage: (bitmap) => { drawn = bitmap; },
        getImageData: () => ({ data: drawn.pixels }),
      };
    }
  });
  vi.stubGlobal('fetch', vi.fn(async (url) => {
    const href = String(url);
    if (href.startsWith('https://tiles.example.invalid/')) return classTile();
    const ok = (body) => ({ ok: true, status: 200, json: async () => body });
    if (href.startsWith('/api/problem-terrain/')) {
      const day = new URL(href, 'http://x').searchParams.get('d');
      asked.push(day);
      const answer = await days[day];
      return answer === 'fail' ? { ok: false, status: 503 } : ok(answer);
    }
    if (href.includes('regions.geojson')) {
      const country = (href.match(/[?&]country=([a-z]+)/) || [])[1];
      return ok({
        type: 'FeatureCollection',
        features: !country || country === 'ch' ? [region('CH-1', 7)] : await abroadOf(country),
      });
    }
    return ok({});
  }));
  vi.resetModules();
  for (const name of [
    'basemap_download_core', 'search_core', 'choropleth_core', 'slope_classes_core',
    'terrain_coverage', 'terrain_filter_core', 'terrain_msa_core', 'slabs_core',
    'bulletin_terrain_core', 'terrain_sync_core', 'layer_visibility_core', 'map_mode_core',
    'phone_tabs_core',
  ]) await import(`../../static/js/${name}.js`);
  loadMapBundle();
  for (const handler of map.handlers.load || []) {
    const done = handler();
    if (waitForLoad) await done;
  }
  await settle(waitForLoad ? 200 : 600);
  return map;
}

/** Paint a tile as MapLibre would: 'match', 'hatch' or 'clear'. */
async function paint(tile = TILE) {
  const { data } = await protocols.terrainfilter(
    { url: `terrainfilter://${tile}?v=x` }, new AbortController(),
  );
  const { MATCH, NODATA } = self.pwaTerrainFilterCore.PALETTE_INDEX;
  const is = (index) => String([...data.data.slice(0, 4)])
    === String([...self.pwaTerrainFilterCore.PALETTE[index].rgba]);
  if (is(MATCH)) return 'match';
  return is(NODATA) ? 'hatch' : 'clear';
}

/** Move the map's day, as the date row does. */
async function moveTo(date, ms) {
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date } }));
  await settle(ms);
}

const filter = () => window.pwaTerrainFilter;

beforeEach(() => {
  address = '';
  asked = [];
  abroad = [];
  inBar = true;
  gateListeners = [({ matches }) => placeSubjectNav(matches)];
  centre = { lng: 7.5, lat: 46.5 };
  days = { [DAY]: payload(DAY, [rule()]), [NEXT]: payload(NEXT, [rule({ lower: 3000 })]) };
});

afterAll(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  clearSubjectNav();
  window.history.replaceState({}, '', '/');
  delete globalThis.maplibregl;
  delete window.pwaDb;
});

describe('switching sync', () => {
  it('paints by the bulletin, then by the reader’s own filter again', async () => {
    const own = JSON.stringify({
      mode: 'match', aspects: [4], minSlope: 30, maxSlope: null, minElevation: null, maxElevation: null,
    });
    await boot({ [FILTER]: own });
    const before = address;
    expect(await paint()).toBe('clear');
    expect(asked).toEqual([]);

    filter().setSynced(true);
    await settle();
    expect(asked).toEqual([DAY]);
    expect(address).toContain('sync-');
    expect(await paint()).toBe('match');
    expect(localStorage.getItem(FILTER)).toBe(own);
    expect(localStorage.getItem(SYNC)).toBe('true');

    filter().setSynced(false);
    await settle();
    expect(address).toBe(before);
    expect(await paint()).toBe('clear');
    expect(filter().getFilter().aspects).toEqual([4]);
  });

  it('shares one request with Problem terrain', async () => {
    await boot({ [PROBLEM_SWITCH]: 'true', [SYNC]: 'true' });
    expect(asked).toEqual([DAY]);
    expect(await paint()).toBe('match');
  });

  it('asks for nothing while Steep terrain is off', async () => {
    await boot({ [FILTER_SWITCH]: 'false', [SYNC]: 'true' });
    expect(asked).toEqual([]);
    filter().show();
    await settle();
    expect(asked).toEqual([DAY]);
  });
});

describe('ground with no answer', () => {
  it('is hatched outside every region with a bulletin', async () => {
    await boot({ [SYNC]: 'true' });
    expect(await paint(EAST)).toBe('hatch');
  });

  it('is hatched when the day could not be loaded, and the state says so', async () => {
    days[DAY] = 'fail';
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    await boot({ [SYNC]: 'true' });
    expect(filter().syncState()).toEqual({ date: DAY, status: 'failed', here: null });
    expect(await paint()).toBe('hatch');
  });

  it('stops being hatched as a late country’s regions land', async () => {
    days[DAY] = payload(DAY, [rule()], { 'CH-1': 'b1', 'AT-1': 'b1' });
    let landAbroad;
    abroad = new Promise((resolve) => { landAbroad = resolve; });
    // Boot waits on every country; this one is still on its way.
    await boot({ [SYNC]: 'true' }, { waitForLoad: false });
    expect(await paint(EAST)).toBe('hatch');
    const before = address;
    landAbroad([region('AT-1', 8)]);
    await settle();
    expect(await paint(EAST)).toBe('match');
    expect(address).not.toBe(before);
    expect(asked).toEqual([DAY]);
  });
});

describe('a change of day', () => {
  it('drops the old day at once, and paints nothing until the new one lands', async () => {
    let land;
    days[NEXT] = new Promise((resolve) => { land = resolve; });
    await boot({ [SYNC]: 'true' });
    const before = address;
    await moveTo(NEXT, 600);
    expect(filter().syncState().status).toBe('loading');
    expect(await paint()).toBe('clear');
    expect(await paint(EAST)).toBe('clear');
    land(payload(NEXT, [rule({ lower: 3000 }), rule({ lower: 2400 })]));
    await settle();
    expect(filter().syncState()).toEqual({ date: NEXT, status: 'ready', here: true });
    expect(await paint()).toBe('match');
    expect(address).not.toBe(before);
  });

  it('is another picture in another colour', async () => {
    await boot({ [SYNC]: 'true' });
    const before = address;
    filter().setFilter({ ...filter().getFilter(), mode: 'slope' });
    await settle();
    expect(address).not.toBe(before);
    expect(address).toContain('sync-');
  });
});

describe('where the bar is not drawn', () => {
  it('a stored sync has no effect, and none can be set', async () => {
    inBar = false;
    await boot({ [SYNC]: 'true' });
    expect(filter().isSynced()).toBe(false);
    expect(asked).toEqual([]);
    expect(address).not.toContain('sync-');
    filter().setSynced(false);
    expect(localStorage.getItem(SYNC)).toBe('true');
  });

  it('gives the reader’s filter back as the bar goes, and sync as it returns', async () => {
    await boot({ [SYNC]: 'true' });
    const synced = address;
    const turn = async (matches) => {
      inBar = matches;
      gateListeners.forEach((fn) => fn({ matches }));
      await settle();
    };
    await turn(false);
    expect(address).not.toContain('sync-');
    await turn(true);
    expect(address).toBe(synced);
  });
});

describe('the open panel', () => {
  it('holds the day for its date line, painting nothing by it', async () => {
    const map = await boot({ [FILTER_SWITCH]: 'false' });
    const before = address;
    filter().watchDay(true);
    await settle();
    expect(asked).toEqual([DAY]);
    expect(filter().syncState()).toEqual({ date: DAY, status: 'ready', here: true });
    expect(address).toBe(before);

    // A pan to ground with no bulletin is announced, once.
    const heard = vi.fn();
    document.addEventListener('snowdesk:terrain-filter-changed', heard);
    centre = { lng: 9.5, lat: 46.5 };
    map.handlers.moveend.forEach((fn) => fn({}));
    map.handlers.moveend.forEach((fn) => fn({}));
    document.removeEventListener('snowdesk:terrain-filter-changed', heard);
    expect(filter().syncState().here).toBe(false);
    expect(heard).toHaveBeenCalledTimes(1);

    filter().watchDay(false);
    // Closed, the next day is not fetched. (Read off this map's state: the
    // maps earlier cases booted still hear the document.)
    await moveTo(NEXT, 500);
    expect(filter().syncState()).toEqual({ date: NEXT, status: 'loading', here: null });
  });
});
