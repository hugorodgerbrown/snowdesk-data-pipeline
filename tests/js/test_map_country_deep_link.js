/*
 * tests/js/test_map_country_deep_link.js — a link to a country opens the
 * map on it (SNOW-1745, static/js/map.js `openCountryDeepLink`).
 *
 * The homepage's "Open today's map" under each country is
 * /map/?country=<code>. Only Switzerland's bulletins are on by default, so
 * a French link must switch France on, as a Layers tap would, and frame
 * France once its regions AND its ratings have landed. Cases:
 *
 *   - France off: its row is ticked, its regions and ratings are fetched,
 *     and the map frames France only after both arrive;
 *   - France already on: nothing is toggled, the map still frames it;
 *   - Austria: the ALBINA row switches Austria and Italy together;
 *   - no Layers menu: the toggle events go out directly, one per code;
 *   - ratings that land before the regions still colour them;
 *   - an unknown code is ignored and nothing is framed;
 *   - every case strips ?country= from the address.
 *
 * The MapLibre stub and listener bookkeeping are the region deep-link
 * suite's (test_map_region_deep_link.js).
 */

import { afterAll, afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import { loadMapBundle } from './_load_map_bundle.js';

/** A square region feature in the regions feed's shape. */
const region = (id, lng, lat) => ({
  type: 'Feature',
  geometry: {
    type: 'Polygon',
    coordinates: [[[lng, lat], [lng + 0.2, lat], [lng + 0.2, lat + 0.2], [lng, lat + 0.2], [lng, lat]]],
  },
  properties: { id, name: id },
});
const fc = (...features) => ({ type: 'FeatureCollection', features });
const REGIONS = {
  ch: fc(region('CH-4115', 7.2, 46.0)),
  // Two regions, so the frame is the country's and not one region's.
  fr: fc(region('FR-10', 6.5, 45.3), region('FR-01', 6.0, 46.0)),
  at: fc(region('AT-07', 11.0, 47.1)),
  it: fc(region('IT-32-BZ', 11.4, 46.6)),
};
const EMPTY_FC = fc();
const TODAY = '2026-12-24';
const ratingsFor = (code) => ({
  [TODAY]: Object.fromEntries(REGIONS[code].features.map((f) => [f.properties.id, 2])),
});

/**
 * MapLibre stub recording fits.
 *
 * @param {object} record - Collector for `fitBounds` calls.
 * @returns {object} The stub map.
 */
function stubMapLibre(record) {
  const handlers = {};
  const layouts = new Map();
  const filters = new Map();
  const map = {
    on: (ev, a, b) => {
      (handlers[ev] ||= []).push(typeof a === 'function' ? a : b);
    },
    off: (ev, fn) => {
      handlers[ev] = (handlers[ev] || []).filter((h) => h !== fn);
    },
    once: () => {},
    addControl: () => {},
    removeControl: () => {},
    getLayer: (id) => (layouts.has(id) ? { id } : null),
    getFilter: (id) => filters.get(id) ?? null,
    getLayoutProperty: (id, prop) => (layouts.get(id) || {})[prop],
    getPaintProperty: () => undefined,
    getFeatureState: () => ({}),
    isSourceLoaded: () => true,
    getSource: () => null,
    addSource: () => {},
    addLayer: (def) => {
      layouts.set(def.id, { ...(def.layout || {}) });
      if (def.filter !== undefined) filters.set(def.id, def.filter);
    },
    removeLayer: (id) => { layouts.delete(id); },
    removeSource: () => {},
    moveLayer: () => {},
    setLayoutProperty: (id, prop, value) => {
      const layout = layouts.get(id) || {};
      layout[prop] = value;
      layouts.set(id, layout);
    },
    setPaintProperty: () => {},
    setFilter: (id, filter) => { filters.set(id, filter); },
    setFeatureState: (target, state) => {
      if (state && state.rating && state.rating !== 'no_rating') record.coloured.add(target.id);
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
    fitBounds: (bounds) => { record.fits.push(bounds); },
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
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      const popup = {
        setLngLat() { return popup; },
        setHTML() { return popup; },
        setDOMContent() { return popup; },
        addTo() { return popup; },
        on() { return popup; },
        remove() {},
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
 * The DOM map.js's boot reads.
 *
 * @param {boolean} withMenu - Draw the Layers menu's three provider rows.
 */
function buildFixture(withMenu) {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
         data-rating-subdivisions-url="/api/subdivisions/"
         data-default-basemap-key="swisstopo_winter"
         data-season-end="2027-05-31"></div>
    <div id="season-scrubber"
         data-today="${TODAY}"
         data-today-pct="50"
         data-season-start="2026-11-01"
         data-season-end="2027-05-31"
         data-state="loading">
      <div class="season-scrubber-track"><div class="season-scrubber-thumb"></div></div>
      <div class="season-scrubber-loading"></div>
    </div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    ${withMenu ? `
    <div id="basemap-pill">
      <button id="basemap-toggle" aria-expanded="false"></button>
      <div id="basemap-menu" hidden>
        ${[['country.ch', 'ch', 'true'], ['country.fr', 'fr', 'false'], ['country.albina', 'at it', 'false']]
    .map(([key, codes, checked]) => `<button type="button" role="menuitemcheckbox"
          class="basemap-menu-item basemap-menu-item--overlay"
          data-overlay-key="${key}" data-country-codes="${codes}"
          aria-checked="${checked}"><span class="sync-dot"></span></button>`).join('')}
      </div>
    </div>` : ''}`;
}

/*
 * Each test boots a fresh bundle, and a booted bundle's document and
 * window listeners outlive its test: the last boot's map would answer this
 * boot's events too. Every listener added while a test runs is recorded
 * and taken off after it.
 */
const added = [];
for (const target of [document, window]) {
  const add = target.addEventListener.bind(target);
  target.addEventListener = (type, fn, opts) => {
    added.push([target, type, fn, opts]);
    return add(type, fn, opts);
  };
}

/** Poll `predicate` until it holds or the budget runs out. */
async function waitFor(predicate, timeoutMs = 1000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return predicate();
}

/**
 * Boot the map bundle at `url`. The foreign countries' regions and
 * ratings answer only when `release` is called, as a slower fetch would,
 * and each half can be released alone.
 *
 * @param {string} url - The address to boot at.
 * @param {object} [opts]
 * @param {boolean} [opts.withMenu=true] - Draw the provider rows.
 */
async function bootAt(url, { withMenu = true } = {}) {
  window.history.replaceState({}, '', url);
  buildFixture(withMenu);
  const record = { fits: [], requests: [], toggles: [], coloured: new Set() };
  const mapStub = stubMapLibre(record);
  const gate = () => {
    let open;
    const promise = new Promise((resolve) => { open = resolve; });
    return { promise, open };
  };
  const regionsGate = gate();
  // A country's sub-level feed rides with its ratings; it answers only
  // after the regions have, holding a ratings load open across them.
  const subdivisionsGate = gate();
  const ratingsGate = gate();
  const answer = (body) => ({ ok: true, json: () => Promise.resolve(body) });
  vi.stubGlobal('fetch', vi.fn((input) => {
    const href = String(input);
    record.requests.push(href);
    const code = (href.match(/country=([a-z]{2})/) || [])[1] || 'ch';
    if (href.startsWith('/api/ratings/')) {
      if (code === 'ch') return Promise.resolve(answer(ratingsFor(code)));
      return ratingsGate.promise.then(() => answer(ratingsFor(code)));
    }
    if (href.startsWith('/api/subdivisions/')) {
      if (code === 'ch') return Promise.resolve(answer({}));
      return subdivisionsGate.promise.then(() => answer({}));
    }
    if (href.startsWith('/api/regions.geojson')) {
      if (code === 'ch') return Promise.resolve(answer(REGIONS.ch));
      return regionsGate.promise.then(() => answer(REGIONS[code]));
    }
    return Promise.resolve(answer(EMPTY_FC));
  }));
  document.addEventListener('snowdesk:country-toggle', (ev) => {
    record.toggles.push(`${ev.detail.code}:${ev.detail.next}`);
  });
  vi.resetModules();
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  await import('../../static/js/country_load_core.js');
  await import('../../static/js/scrubber_core.js');
  await import('../../static/js/calendar_core.js');
  loadMapBundle();
  for (const handler of mapStub.handlers.load || []) await handler();
  await new Promise((resolve) => setTimeout(resolve, 50));
  return {
    record,
    releaseRegions: () => {
      regionsGate.open();
      setTimeout(subdivisionsGate.open, 30);
    },
    releaseRatings: ratingsGate.open,
  };
}

/** Let pending fetches and their handlers run. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 50));

/** The provider row for `key` in the Layers menu. */
const row = (key) => document.querySelector(`[data-overlay-key="${key}"]`);

/**
 * True when some fit covers the box [w, s, e, n].
 *
 * @param {Array} fits - The recorded `fitBounds` calls.
 * @param {Array<number>} box - The box to look for.
 */
const framed = (fits, [w, s, e, n]) => fits.some((bounds) => {
  const [[fw, fs], [fe, fn]] = bounds;
  return Math.abs(fw - w) < 1e-6 && Math.abs(fs - s) < 1e-6
    && Math.abs(fe - e) < 1e-6 && Math.abs(fn - n) < 1e-6;
});

// France's two regions span 6.0–6.7 E, 45.3–46.2 N.
const FRANCE = [6.0, 45.3, 6.7, 46.2];
const AUSTRIA = [11.0, 47.1, 11.2, 47.3];

beforeEach(() => {
  localStorage.clear();
});

afterEach(() => {
  vi.unstubAllGlobals();
  for (const [target, type, fn, opts] of added.splice(0)) target.removeEventListener(type, fn, opts);
});

afterAll(() => {
  delete globalThis.maplibregl;
  window.history.replaceState({}, '', '/');
});

describe('a link to a country', () => {
  it('switches France on and frames it once regions and ratings land', async () => {
    const { record, releaseRegions, releaseRatings } = await bootAt('/map/?country=fr');
    expect(row('country.fr').getAttribute('aria-checked')).toBe('true');
    expect(record.toggles).toContain('fr:true');
    expect(window.location.search).toBe('');
    releaseRegions();
    await settle();
    expect(framed(record.fits, FRANCE)).toBe(false);
    releaseRatings();
    expect(await waitFor(() => framed(record.fits, FRANCE))).toBe(true);
    expect(record.requests.filter((r) => r === '/api/ratings/?country=fr')).toHaveLength(1);
  });

  // Codex's PR review: ratings that land before the regions must still
  // colour them once they arrive; sharing one fetch must not share away
  // the paint that follows the geometry.
  it('colours France when its ratings land before its regions', async () => {
    const { record, releaseRegions, releaseRatings } = await bootAt('/map/?country=fr');
    releaseRatings();
    await settle();
    const before = record.coloured.size;
    releaseRegions();
    expect(await waitFor(() => framed(record.fits, FRANCE))).toBe(true);
    expect(record.coloured.size).toBeGreaterThan(before);
  });

  it('frames France without toggling it when it is already on', async () => {
    localStorage.setItem('snowdesk.map.overlay.country.fr', 'true');
    const { record, releaseRegions, releaseRatings } = await bootAt('/map/?country=fr');
    releaseRegions();
    releaseRatings();
    expect(await waitFor(() => framed(record.fits, FRANCE))).toBe(true);
    expect(record.toggles).not.toContain('fr:false');
    expect(row('country.fr').getAttribute('aria-checked')).toBe('true');
  });

  it('switches Austria and Italy together for Austria', async () => {
    const { record, releaseRegions, releaseRatings } = await bootAt('/map/?country=at');
    expect(row('country.albina').getAttribute('aria-checked')).toBe('true');
    expect(record.toggles).toEqual(expect.arrayContaining(['at:true', 'it:true']));
    releaseRegions();
    releaseRatings();
    expect(await waitFor(() => framed(record.fits, AUSTRIA))).toBe(true);
  });

  it('sends the toggle itself on a page with no Layers menu', async () => {
    const { record, releaseRegions, releaseRatings } = await bootAt(
      '/map/?country=fr', { withMenu: false },
    );
    expect(record.toggles).toEqual(['fr:true']);
    releaseRegions();
    releaseRatings();
    expect(await waitFor(() => framed(record.fits, FRANCE))).toBe(true);
  });

  it('ignores a country the map does not draw', async () => {
    const { record } = await bootAt('/map/?country=xx&d=2026-12-24');
    expect(record.toggles).toEqual([]);
    expect(new URL(window.location.href).searchParams.has('country')).toBe(false);
    expect(new URL(window.location.href).searchParams.get('d')).toBe('2026-12-24');
  });
});
