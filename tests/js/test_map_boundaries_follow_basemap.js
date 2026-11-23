/*
 * tests/js/test_map_boundaries_follow_basemap.js — the EAWS boundary outlines
 * are scoped by the ACTIVE BASEMAP, the bulletin data by the provider rows
 * (SNOW-891).
 *
 * `applyCountryFilters` composed one country filter from `countryState` onto
 * all seven region layers, so unticking every Bulletins provider fed the
 * deliberate always-false expression to the boundary lines and labels as well
 * as to the choropleth — Major / Minor / Micro stayed ticked and the map drew
 * nothing at all. That is the bug pinned first below.
 *
 * The two questions are now answered separately: a provider row says whose
 * bulletins to paint, and the basemap says which ground is drawn — a national
 * style renders blank past its own border, so an outline beyond it would
 * delineate ground no tile covers.
 *
 * Asserted through the live bundle rather than against a lifted copy of the
 * expression, because the split only holds if the DOM read
 * (`data-basemap-countries` on the checked picker row) and the filter
 * composition agree — see tests/js/test_map_country_group_toggle.js's header
 * for the general rationale of booting map.js in jsdom.
 */

import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

/** Every code the map carries, in map.js's own COUNTRY_KEYS order. */
const ALL_CODES = ['CH', 'FR', 'AT', 'IT'];

const BOUNDARY_LAYERS = [
  'regions-line', 'regions-label',
  'sub-regions-line', 'sub-regions-label',
  'major-regions-line', 'major-regions-label',
];

/** The day the toggle tests commit and expect Austria painted for. */
const PAINT_DAY = '2026-01-05';
/** The day after, on which Austria is rated Moderate (SNOW-1375's label test). */
const NEXT_DAY = '2026-01-06';

/**
 * Commit `PAINT_DAY` the way the scrubber does, so a paint has a day.
 */
const commitPaintDay = () => {
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', {
    detail: { date: PAINT_DAY, source: 'scrubber' },
  }));
};

/**
 * The rating painted onto a region, or 'no_rating' if none was written.
 *
 * @param {Object} mapStub
 * @param {string} regionID
 * @returns {string|null}
 */
const paintedRating = (mapStub, regionID) => {
  const feature = window.snowdeskMapState.featureByRegionId[regionID];
  if (!feature) return null;
  return mapStub.getFeatureState({ id: feature.id }).rating || 'no_rating';
};

/** One region per country, so a filter can be read as a set of codes. */
const featureCollection = () => ({
  type: 'FeatureCollection',
  features: ['CH', 'FR', 'AT', 'IT'].map((country, i) => ({
    type: 'Feature',
    // SNOW-1375: `label` is where the level label sits.
    properties: {
      id: `${country}-${i}`, prefix: `${country}-${i}`, name: country, country, label: [7.5, 46.5],
    },
    geometry: { type: 'Polygon', coordinates: [[[7, 46], [7, 47], [8, 47], [7, 46]]] },
  })),
});

/**
 * What the server would answer for one URL: the tier endpoints are
 * per-country and carry only that country's features, which is what makes a
 * country loaded twice visible as a duplicate rather than hidden in a payload
 * that always held all four.
 *
 * @param {string} url
 * @returns {Object} A FeatureCollection.
 */
const responseFor = (url) => {
  const code = (String(url).match(/country=([a-z]+)/) || [])[1];
  // A season payload: Austria's one region is rated High on the painted day.
  if (String(url).includes('/api/ratings.json')) {
    // SNOW-1375: and Moderate the day after, so a date change repaints it.
    return code === 'at' ? { [PAINT_DAY]: { 'AT-2': 4 }, [NEXT_DAY]: { 'AT-2': 2 } } : {};
  }
  const all = featureCollection();
  if (!code) return all;
  const country = code.toUpperCase();
  return {
    type: 'FeatureCollection',
    features: all.features.filter((f) => f.properties.country === country),
  };
};

/** Minimal MapLibre stub — this suite reads filters, not paint. */
function stubMapLibre() {
  const featureState = new Map();
  const defs = new Map();
  const handlers = {};
  const layers = new Set();
  const filters = new Map();
  const sourceData = {};
  // SNOW-1375: recorded, so the edge band's opacity and visibility can be read.
  const layouts = new Map();
  const paints = new Map();
  const map = {
    on: (ev, a, b) => { (handlers[ev] ||= []).push(typeof a === 'function' ? a : b); },
    once: () => {},
    off: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (layers.has(id) ? { id } : null),
    getFilter: (id) => filters.get(id) ?? null,
    getLayoutProperty: () => 'visible',
    getPaintProperty: () => undefined,
    // Recorded, so a test can read back the rating a paint wrote.
    getFeatureState: (target) => featureState.get(target && target.id) || {},
    isSourceLoaded: () => true,
    // Sources are tracked (rather than the usual `() => null`) because the
    // dedupe test below reads what actually landed in the `regions` source:
    // a country loaded twice shows up there as duplicate features.
    getSource: (id) => (id in sourceData
      ? { setData: (data) => { sourceData[id] = data; } }
      : null),
    addSource: (id, def) => { sourceData[id] = (def && def.data) || null; },
    addLayer: (def) => {
      layers.add(def.id);
      if (def.filter !== undefined) filters.set(def.id, def.filter);
      layouts.set(def.id, { ...(def.layout || {}) });
      paints.set(def.id, { ...(def.paint || {}) });
      defs.set(def.id, def);
    },
    removeLayer: (id) => { layers.delete(id); filters.delete(id); },
    // SNOW-1375: what a real setStyle does — every source and layer the app
    // added goes — for the basemap-swap test, which then fires `styledata`.
    dropStyle: () => {
      layers.clear();
      filters.clear();
      for (const id of Object.keys(sourceData)) delete sourceData[id];
    },
    removeSource: () => {},
    moveLayer: () => {},
    setLayoutProperty: (id, prop, value) => {
      layouts.set(id, { ...(layouts.get(id) || {}), [prop]: value });
    },
    setPaintProperty: (id, prop, value) => {
      paints.set(id, { ...(paints.get(id) || {}), [prop]: value });
    },
    setFilter: (id, filter) => { filters.set(id, filter); },
    setFeatureState: (target, state) => {
      const id = target && target.id;
      featureState.set(id, { ...(featureState.get(id) || {}), ...state });
    },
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
    getCenter: () => ({ lng: 8, lat: 46.5 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 8, lat: 46.5 }),
    queryRenderedFeatures: () => [],
    resize: () => {},
    handlers,
    sourceData,
    layouts,
    paints,
    defs,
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

/**
 * The layers menu as the template renders it: two provider rows and two
 * basemap radios, the active one carrying its `data-basemap-countries`.
 *
 * @param {{providers: string, countries: (string|null), boundaryCountries?: (string|null)}} options
 *   `providers` is `#map`'s `data-default-overlays` (empty means no provider
 *   on); `countries` is the ACTIVE basemap row's declared coverage, or null
 *   to omit the attribute entirely; `boundaryCountries` the swisstopo row's
 *   `data-boundary-countries` (the ground drawn on screen), null to omit it.
 */
function buildFixture({
  providers, countries, boundaryCountries = null, activeBasemap = 'openfreemap_liberty', scrubber = false,
}) {
  const basemapRow = (key, coverage, boundary = null) => `
    <li role="none">
      <button class="basemap-menu-item" role="menuitemradio"
              data-basemap-key="${key}"
              data-basemap-url="https://tiles.example/${key}/style.json"
              ${coverage === null ? '' : `data-basemap-countries="${coverage}"`}
              ${boundary === null ? '' : `data-boundary-countries="${boundary}"`}
              aria-checked="${key === activeBasemap ? 'true' : 'false'}">${key}</button>
    </li>`;

  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-major-regions-url="/api/major-regions.geojson"
         data-sub-regions-url="/api/sub-regions.geojson"
         data-ratings-url="/api/ratings.json"
         data-resorts-url="/api/resorts.json"
         data-default-basemap-key="${activeBasemap}"
         data-default-overlays="${providers}"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    ${scrubber ? `
    <div id="season-scrubber" role="slider" data-season-start="2025-11-01" data-season-end="2026-05-31">
      <div class="season-scrubber-track"><div class="season-scrubber-thumb"></div></div>
      <span class="season-scrubber-loading" hidden></span>
    </div>` : ''}
    <div class="map-controls-br" id="map-controls-br" data-expanded="true">
      <div id="basemap-pill" data-state="collapsed">
        <button id="basemap-toggle" aria-expanded="false"></button>
        <ul id="basemap-menu" hidden>
          <li role="none">
            <button class="basemap-menu-item basemap-menu-item--overlay"
                    data-overlay-key="country.ch" data-country-codes="ch">SLF (CH)</button>
          </li>
          <li role="none">
            <button class="basemap-menu-item basemap-menu-item--overlay"
                    data-overlay-key="country.albina"
                    data-country-codes="at it">ALBINA (AT, IT)</button>
          </li>
          ${basemapRow('openfreemap_liberty', activeBasemap === 'openfreemap_liberty' ? countries : null)}
          ${basemapRow(
            'swisstopo_winter',
            activeBasemap === 'swisstopo_winter' ? countries : null,
            activeBasemap === 'swisstopo_winter' ? boundaryCountries : null,
          )}
        </ul>
      </div>
    </div>`;
}

/**
 * Boot the whole bundle against `options`' fixture, with both boundary tiers
 * enabled so their layers are installed and can be read below.
 *
 * A fresh boot per test: `loadedCountries`, `countryState` and the caches are
 * module state, so a second scenario in the same module would answer from the
 * first one's fetches.
 *
 * @returns {Promise<Object>} the MapLibre stub.
 */
async function boot(options) {
  localStorage.clear();
  localStorage.setItem('snowdesk.map.overlay.l1', 'true');
  localStorage.setItem('snowdesk.map.overlay.l2', 'true');
  buildFixture(options);
  const mapStub = stubMapLibre();
  vi.stubGlobal('fetch', vi.fn((url) => {
    const answer = () => ({ ok: true, json: () => Promise.resolve(responseFor(url)) });
    // `hold` keeps a matching request pending until the test releases it,
    // for a load the visitor overtakes.
    if (options.hold && options.hold.matches(String(url))) {
      return new Promise((resolve) => options.hold.pending.push(() => resolve(answer())));
    }
    return Promise.resolve(answer());
  }));

  vi.resetModules();
  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  // The boundary tiers load off the critical path, un-awaited by design.
  await new Promise((resolve) => setTimeout(resolve, 100));
  return mapStub;
}

/**
 * The country codes a layer's filter admits, uppercased, or `[]` for the
 * always-false expression every layer takes when nothing is selected.
 *
 * Unwraps the `['all', base, countryFilter]` composition, which is what a
 * layer carrying its own install-time filter would be given.
 *
 * @param {Object} mapStub
 * @param {string} layerId
 * @returns {string[]}
 */
function filterCodes(mapStub, layerId) {
  let filter = mapStub.getFilter(layerId);
  if (Array.isArray(filter) && filter[0] === 'all') filter = filter[filter.length - 1];
  if (!Array.isArray(filter)) return null;
  if (filter[0] === 'match') return filter[2];
  // ['in', ['get', 'country'], ['literal', []]] — the always-false form.
  return [];
}

beforeAll(() => {
  Object.defineProperty(navigator, 'storage', {
    value: { estimate: async () => ({ quota: 1e10, usage: 0 }) },
    configurable: true,
  });
  Object.defineProperty(window, 'caches', {
    value: { keys: async () => [], open: async () => ({ keys: async () => [] }), match: async () => null },
    configurable: true,
    writable: true,
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
});

afterAll(() => {
  delete globalThis.maplibregl;
});

describe('the boundary outlines and the bulletin fill are filtered separately', () => {
  it('keeps the outlines when every bulletin provider is off', async () => {
    // The reported bug: no provider ticked, so the choropleth empties — and
    // every boundary layer emptied with it, on a map whose Major / Minor /
    // Micro rows were all still ticked.
    const mapStub = await boot({ providers: '', countries: 'ch fr at it' });

    expect(filterCodes(mapStub, 'regions-fill')).toEqual([]);
    for (const layerId of BOUNDARY_LAYERS) {
      expect(filterCodes(mapStub, layerId)).toEqual(ALL_CODES);
    }
  });

  it("scopes the outlines to a national basemap's own country", async () => {
    // Swisstopo draws Switzerland and nothing else, so an outline past the
    // border would delineate ground no tile covers. ALBINA stays on, and its
    // choropleth is unaffected — the two questions are independent.
    const mapStub = await boot({
      providers: 'country.albina',
      countries: 'ch',
      activeBasemap: 'swisstopo_winter',
    });

    for (const layerId of BOUNDARY_LAYERS) {
      expect(filterCodes(mapStub, layerId)).toEqual(['CH']);
    }
    expect(filterCodes(mapStub, 'regions-fill')).toEqual(['AT', 'IT']);
  });

  it('draws every country on swisstopo when the winter map runs past the border', async () => {
    // Hugo, 23 Nov 2026: with map_beyond_switzerland the winter map draws
    // France and Italy, but the outlines stopped at the Swiss border while
    // their danger fill painted. The row's boundary coverage outgrows its
    // national one, and the outlines follow the ground on screen.
    const mapStub = await boot({
      providers: 'country.ch',
      countries: 'ch',
      boundaryCountries: 'ch fr at it',
      activeBasemap: 'swisstopo_winter',
    });

    for (const layerId of BOUNDARY_LAYERS) {
      expect(filterCodes(mapStub, layerId)).toEqual(ALL_CODES);
    }
    const fetched = new Set(
      globalThis.fetch.mock.calls
        .map((call) => String(call[0]))
        .filter((url) => url.includes('/api/regions.geojson'))
        .map((url) => new URL(url, 'https://example.test').searchParams.get('country')),
    );
    expect(fetched).toEqual(new Set(['ch', 'fr', 'at', 'it']));
  });

  it('does not move the boundary filter when a provider is toggled', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    expect(filterCodes(mapStub, 'regions-fill')).toEqual(['CH']);

    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'ch', next: false },
    }));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(filterCodes(mapStub, 'regions-fill')).toEqual([]);
    expect(filterCodes(mapStub, 'regions-line')).toEqual(ALL_CODES);
  });

  it('falls back to every country when the active row declares none', async () => {
    // The safe direction is drawing outlines nobody asked for; the unsafe one
    // is the blank map this ticket is about. A row with no attribute — an
    // older cached page, a fixture — must take the safe one.
    const mapStub = await boot({ providers: 'country.ch', countries: null });

    for (const layerId of BOUNDARY_LAYERS) {
      expect(filterCodes(mapStub, layerId)).toEqual(ALL_CODES);
    }
  });

  it('fetches a country\'s season ratings once however often its row is toggled', async () => {
    // Boot outlines every country the global basemap draws, so all four are
    // in `loadedCountries` before any provider row is switched on, and
    // `ensureCountryLoaded` short-circuits on the toggle that reveals one —
    // taking its choropleth paint with it. `loadCountryRatings` supplies that
    // paint, and memoises the payload, so the second switch-on costs nothing:
    // a row switched off and on repeatedly used to re-fetch the season every
    // time.
    await boot({ providers: '', countries: 'ch fr at it' });

    const atRatings = () => globalThis.fetch.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.includes('/api/ratings.json') && url.includes('country=at'))
      .length;

    const toggle = async (next) => {
      document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
        detail: { code: 'at', next },
      }));
      await new Promise((resolve) => setTimeout(resolve, 50));
    };

    await toggle(true);
    const afterFirst = atRatings();
    expect(afterFirst).toBeGreaterThan(0);

    await toggle(false);
    await toggle(true);

    expect(atRatings()).toBe(afterFirst);
  });

  it('skips the season ratings of a country no provider claims (SNOW-957)', async () => {
    // SLF alone on the global basemap: all four countries' outlines load, but
    // only Switzerland's season is asked for.
    await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    const ratingsFor = new Set(
      globalThis.fetch.mock.calls
        .map((call) => String(call[0]))
        .filter((url) => url.includes('/api/ratings.json'))
        .map((url) => new URL(url, 'https://example.test').searchParams.get('country')),
    );
    expect(ratingsFor.has('fr')).toBe(false);
    expect(ratingsFor.has('at')).toBe(false);
    expect(ratingsFor.has('it')).toBe(false);
  });

  it('fetches them when the row is switched on after a boundary-only boot', async () => {
    // The toggle's own `loadCountryRatings` is now the only fetch for such a
    // country, and the region it reveals is painted from it.
    // Counted as before-and-after rather than exactly once: an earlier
    // test's bundle leaves its own document listeners behind.
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    const atRatings = () => globalThis.fetch.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.includes('/api/ratings.json') && url.includes('country=at'))
      .length;
    expect(atRatings()).toBe(0);
    commitPaintDay();

    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(atRatings()).toBeGreaterThan(0);
    expect(filterCodes(mapStub, 'regions-fill')).toContain('AT');
    expect(paintedRating(mapStub, 'AT-2')).toBe('high');
  });

  it('fetches them when the row is switched on mid-way through that boot load', async () => {
    // The toggle joins the boundary-only load still in flight, which fetches
    // no ratings, so the toggle must fetch them itself once it settles.
    const hold = {
      matches: (url) => url.includes('/api/regions.geojson') && url.includes('country=at'),
      pending: [],
    };
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it', hold });
    const atRatings = () => globalThis.fetch.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.includes('/api/ratings.json') && url.includes('country=at'))
      .length;
    expect(hold.pending.length).toBeGreaterThan(0);
    commitPaintDay();

    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(atRatings()).toBe(0);
    for (const release of hold.pending.splice(0)) release();
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(atRatings()).toBeGreaterThan(0);
    expect(filterCodes(mapStub, 'regions-fill')).toContain('AT');
    expect(paintedRating(mapStub, 'AT-2')).toBe('high');
  });

  it("loads the basemap's countries, not just the enabled providers'", async () => {
    // The filter alone is not enough: a country whose geometry was never
    // fetched draws no outline however the filter reads. SLF alone on the
    // global basemap must still fetch all four countries' micro regions.
    await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    const fetched = new Set(
      globalThis.fetch.mock.calls
        .map((call) => String(call[0]))
        .filter((url) => url.includes('/api/regions.geojson'))
        .map((url) => new URL(url, 'https://example.test').searchParams.get('country')),
    );
    expect(fetched).toEqual(new Set(['ch', 'fr', 'at', 'it']));
  });
});

describe('a country is loaded at most once at a time', () => {
  it('does not start a second load when a swap arrives mid-flight', async () => {
    // `loadedCountries` only flips true once a load SETTLES, so it cannot
    // answer "is this already happening". Two overlapping calls would both
    // pass its guard and both concat their L4 answer into `geojsonCache` —
    // every polygon in that country drawn twice. Two quick basemap swaps is
    // the ordinary way to get there now that a swap loads countries.
    const mapStub = await boot({
      providers: '',
      countries: 'ch',
      activeBasemap: 'swisstopo_winter',
    });

    // Move to the global basemap the way the picker does: mark its row
    // checked (synchronously, before the style swap) and announce it.
    const menu = document.getElementById('basemap-menu');
    const global = menu.querySelector('[data-basemap-key="openfreemap_liberty"]');
    global.dataset.basemapCountries = 'ch fr at it';
    menu.querySelector('[data-basemap-key="swisstopo_winter"]')
      .setAttribute('aria-checked', 'false');
    global.setAttribute('aria-checked', 'true');

    globalThis.fetch.mockClear();
    document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));
    document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));
    await new Promise((resolve) => setTimeout(resolve, 100));

    const microFetches = globalThis.fetch.mock.calls
      .map((call) => String(call[0]))
      .filter((url) => url.includes('/api/regions.geojson') && url.includes('country=at'));
    expect(microFetches).toHaveLength(1);
    // And nothing arrived twice in the source the choropleth reads.
    const ids = mapStub.sourceData['regions'].features.map((f) => f.properties.id);
    expect(new Set(ids).size).toBe(ids.length);
  });
});

describe('regions no provider has ever rated (SNOW-1185)', () => {
  const MICRO_LAYERS = ['regions-fill', 'regions-line', 'regions-label'];

  /** The selection ring carries the term alone — it has no country filter. */
  const ringDropsUnsupported = (mapStub) => JSON.stringify(
    mapStub.getFilter('regions-line-selected'),
  ) === JSON.stringify(SUPPORTED_ONLY);
  const SUPPORTED_ONLY = ['!=', ['get', 'covered'], false];

  /** Whether a layer's composed filter carries the covered-only term. */
  const dropsUnsupported = (mapStub, layerId) => {
    const filter = mapStub.getFilter(layerId);
    return Array.isArray(filter) && filter[0] === 'all'
      && filter.some((term) => JSON.stringify(term) === JSON.stringify(SUPPORTED_ONLY));
  };

  /** SNOW-1196: whether the dashed ring draws uncovered regions at all. */
  const dashedRingShown = (mapStub) => {
    const filter = JSON.stringify(mapStub.getFilter('regions-line-unsupported'));
    return filter.includes(JSON.stringify(['==', ['get', 'covered'], false]))
      && !filter.includes(JSON.stringify(['==', ['literal', 1], ['literal', 0]]));
  };

  it('leaves them off the micro-region layers by default', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    for (const layerId of MICRO_LAYERS) {
      expect(dropsUnsupported(mapStub, layerId)).toBe(true);
    }
    // Nor does a region selected by search or hash keep its ring.
    expect(ringDropsUnsupported(mapStub)).toBe(true);
    expect(dashedRingShown(mapStub)).toBe(false);
    // The coarser tiers are unions of micro regions, so they are left alone.
    expect(dropsUnsupported(mapStub, 'sub-regions-line')).toBe(false);
    // And the country filter is still the last term, where it always was.
    expect(filterCodes(mapStub, 'regions-fill')).toEqual(['CH']);
    expect(filterCodes(mapStub, 'regions-line')).toEqual(ALL_CODES);
  });

  it('brings them back when the row is switched on, and remembers it', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    window.pwaUnsupportedRegions.show();
    // SNOW-1196: the solid ring stays covered-only; the dashed ring below
    // draws the unsupported regions instead.
    for (const layerId of ['regions-fill', 'regions-label']) {
      expect(dropsUnsupported(mapStub, layerId)).toBe(false);
    }
    expect(dropsUnsupported(mapStub, 'regions-line')).toBe(true);
    expect(dashedRingShown(mapStub)).toBe(true);
    expect(localStorage.getItem('snowdesk.map.overlay.unsupported')).toBe('true');
    expect(window.pwaUnsupportedRegions.isEnabled()).toBe(true);
    expect(mapStub.getFilter('regions-line-selected')).toBe(null);

    window.pwaUnsupportedRegions.hide();
    for (const layerId of MICRO_LAYERS) {
      expect(dropsUnsupported(mapStub, layerId)).toBe(true);
    }
    expect(dashedRingShown(mapStub)).toBe(false);
    expect(ringDropsUnsupported(mapStub)).toBe(true);
    expect(localStorage.getItem('snowdesk.map.overlay.unsupported')).toBe('false');
  });

  it('keeps a provider toggle from dropping the choice', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    window.pwaUnsupportedRegions.show();

    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(dropsUnsupported(mapStub, 'regions-fill')).toBe(false);
    expect(filterCodes(mapStub, 'regions-fill')).toEqual(['CH', 'AT']);
  });
});

describe('the edge band and level label (SNOW-1375)', () => {
  const SUPPORTED_ONLY = ['!=', ['get', 'covered'], false];
  const dropsUnsupported = (mapStub, layerId) => {
    const filter = mapStub.getFilter(layerId);
    return Array.isArray(filter) && filter[0] === 'all'
      && filter.some((term) => JSON.stringify(term) === JSON.stringify(SUPPORTED_ONLY));
  };

  it('installs both from z10 and filters them as bulletin data', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    for (const layerId of ['regions-edge', 'regions-level-label']) {
      expect(mapStub.defs.get(layerId).minzoom).toBe(10);
      // The provider filter, not the basemap's, and the unsupported rule.
      expect(filterCodes(mapStub, layerId)).toEqual(['CH']);
      expect(dropsUnsupported(mapStub, layerId)).toBe(true);
    }
    expect(mapStub.defs.get('regions-label').maxzoom).toBe(10);
    // A positive offset on a polygon is an inset (MapLibre's line-offset).
    expect(mapStub.defs.get('regions-edge').paint['line-offset']).toBeGreaterThan(0);
    // The level label hides where the region's slopes are painted.
    expect(JSON.stringify(mapStub.getFilter('regions-level-label')))
      .toContain(JSON.stringify(['!=', ['get', 'painted'], true]));
  });

  it('follows the provider rows', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(filterCodes(mapStub, 'regions-edge')).toEqual(['CH', 'AT']);
    expect(filterCodes(mapStub, 'regions-level-label')).toEqual(['CH', 'AT']);
  });

  it('follows the boundaries, not the providers, while Terrain holds the day', async () => {
    // SNOW-1394: in Terrain the label carries the bare name and the fill is
    // only the tap target, so a region whose outline is drawn is named and
    // tappable whichever providers are on.
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });

    window.pwaBulletinsLayer.setSuppressed('map-mode', true);
    for (const layerId of ['regions-fill', 'regions-level-label']) {
      expect(filterCodes(mapStub, layerId)).toEqual(ALL_CODES);
    }
    expect(filterCodes(mapStub, 'regions-edge')).toEqual(['CH']);

    window.pwaBulletinsLayer.setSuppressed('map-mode', false);
    for (const layerId of ['regions-fill', 'regions-level-label', 'regions-edge']) {
      expect(filterCodes(mapStub, layerId)).toEqual(['CH']);
    }
  });

  it('turns off with the bulletin layer and back on with it', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    expect(mapStub.layouts.get('regions-edge').visibility).toBe('visible');

    window.pwaBulletinsLayer.setSuppressed('edit-resorts', true);
    expect(mapStub.layouts.get('regions-edge').visibility).toBe('none');
    expect(mapStub.layouts.get('regions-level-label').visibility).toBe('none');
    expect(mapStub.paints.get('regions-edge')['line-opacity']).toBe(0);

    window.pwaBulletinsLayer.setSuppressed('edit-resorts', false);
    expect(mapStub.layouts.get('regions-edge').visibility).toBe('visible');
    expect(mapStub.paints.get('regions-edge')['line-opacity'][0]).toBe('case');
  });

  it('labels a region with its level once the day is painted', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    commitPaintDay();
    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(paintedRating(mapStub, 'AT-2')).toBe('high');
    const labels = mapStub.sourceData['region-labels'];
    const austria = labels.features.find((f) => f.properties.country === 'AT');
    expect(austria.properties.text).toBe('4 · AT');
    expect(austria.geometry.coordinates).toEqual([7.5, 46.5]);
  });

  const austriaText = (mapStub) => mapStub.sourceData['region-labels'].features
    .find((f) => f.properties.country === 'AT').properties.text;

  it('rebuilds the labels when the day changes', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it', scrubber: true });
    commitPaintDay();
    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(austriaText(mapStub)).toBe('4 · AT');
    // The scrubber's own commit path: it repaints the fill for the day.
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', { detail: { date: NEXT_DAY } }));
    await new Promise((resolve) => setTimeout(resolve, 100));
    expect(paintedRating(mapStub, 'AT-2')).toBe('moderate');
    expect(austriaText(mapStub)).toBe('2 · AT');
  });

  it('comes back, filtered and labelled as the fill is, after a basemap swap', async () => {
    const mapStub = await boot({ providers: 'country.ch', countries: 'ch fr at it' });
    commitPaintDay();
    document.dispatchEvent(new CustomEvent('snowdesk:country-toggle', {
      detail: { code: 'at', next: true },
    }));
    await new Promise((resolve) => setTimeout(resolve, 100));
    mapStub.dropStyle();
    expect(mapStub.getLayer('regions-edge')).toBe(null);
    for (const handler of mapStub.handlers.styledata || []) await handler();
    await new Promise((resolve) => setTimeout(resolve, 100));
    for (const layerId of ['regions-edge', 'regions-level-label']) {
      expect(mapStub.getLayer(layerId)).not.toBe(null);
      expect(filterCodes(mapStub, layerId)).toEqual(['CH', 'AT']);
      expect(dropsUnsupported(mapStub, layerId)).toBe(true);
    }
    // The label source is rebuilt with the reinstalled regions, and each
    // label says what that region's fill now paints.
    const labels = mapStub.sourceData['region-labels'].features;
    expect(labels).toHaveLength(4);
    const rating = paintedRating(mapStub, 'AT-2');
    expect(austriaText(mapStub)).toBe(rating === 'high' ? '4 · AT' : 'AT');
  });
});
