/*
 * tests/js/test_map_region_deep_link.js — a link to a region opens it,
 * whichever country it is in (SNOW-1625, static/js/map.js `openRegion`).
 *
 * The Today page's "Open <place> on the map" is /map/?d=<day>#<region>.
 * Boot reads the hash while only Switzerland's regions are loaded; France,
 * Austria and Italy arrive a fetch later. A Swiss region opens at once; a
 * French one is held until France's regions land, then selected and
 * framed, and France's ratings are asked for so a held ?d= can reach the
 * card's day. Cases:
 *
 *   - a Swiss hash selects and frames the region at boot;
 *   - a French, Austrian or Italian hash selects and frames it once its
 *     country's regions land;
 *   - a link to tomorrow, which only France's ratings carry, lands on
 *     tomorrow whether or not a provider row claims France;
 *   - a region chosen another way while France loads is left alone, and
 *     so is the empty map left by dismissing it;
 *   - `snowdesk:region-open` for a French region not yet loaded waits,
 *     and one no country carries still goes to its page.
 *
 * The MapLibre stub is the one the other deep-link suites boot with.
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
const CH_REGIONS = fc(region('CH-4115', 7.2, 46.0));
// One region in each country the map loads after Switzerland.
const FOREIGN = {
  fr: { id: 'FR-10', regions: fc(region('FR-10', 6.5, 45.3)) },
  at: { id: 'AT-07', regions: fc(region('AT-07', 11.0, 47.1)) },
  it: { id: 'IT-32-BZ', regions: fc(region('IT-32-BZ', 11.4, 46.6)) },
};
const EMPTY_FC = fc();

// The Today card's day is tomorrow: Switzerland's ratings stop at today,
// the evening before SLF's next issue, and the foreign country's carry it.
const TODAY = '2026-12-05';
const TOMORROW = '2026-12-06';
const ratingsFor = (code) => (code === 'ch'
  ? { [TODAY]: { 'CH-4115': 2 } }
  : { [TODAY]: { [FOREIGN[code].id]: 2 }, [TOMORROW]: { [FOREIGN[code].id]: 1 } });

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

/** The DOM map.js's boot reads. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"
         data-regions-url="/api/regions.geojson"
         data-ratings-url="/api/ratings/"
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
    <ul id="search-results" hidden></ul>`;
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
 * Boot the map bundle at `url`. The foreign countries' regions answer
 * only when the returned `releaseFrance` is called, as a slower fetch
 * would.
 */
async function bootAt(url) {
  window.history.replaceState({}, '', url);
  buildFixture();
  const record = { fits: [], selected: [], requests: [], days: [] };
  const mapStub = stubMapLibre(record);
  let releaseFrance;
  const foreign = new Promise((resolve) => { releaseFrance = resolve; });
  const answer = (body) => ({ ok: true, json: () => Promise.resolve(body) });
  vi.stubGlobal('fetch', vi.fn((input) => {
    const href = String(input);
    record.requests.push(href);
    const code = (href.match(/country=([a-z]{2})/) || [])[1] || 'ch';
    if (href.startsWith('/api/ratings/')) return Promise.resolve(answer(ratingsFor(code)));
    if (href.startsWith('/api/regions.geojson')) {
      if (code === 'ch') return Promise.resolve(answer(CH_REGIONS));
      return foreign.then(() => answer(FOREIGN[code].regions));
    }
    return Promise.resolve(answer(EMPTY_FC));
  }));
  document.addEventListener('snowdesk:region-selected', (ev) => {
    if (ev.detail.region_id) record.selected.push(ev.detail.region_id);
  });
  document.addEventListener('snowdesk:date-changed', (ev) => {
    record.days.push(ev.detail.date);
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
  return { map: mapStub, record, releaseFrance };
}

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

describe('a link to a region', () => {
  it('opens and frames a Swiss region at boot', async () => {
    const { record } = await bootAt('/map/#CH-4115');
    expect(record.selected).toEqual(['CH-4115']);
    expect(record.fits.length).toBeGreaterThanOrEqual(1);
  });

  it.each(Object.entries(FOREIGN))(
    'holds a region in %s until its country loads, then opens and frames it',
    async (code, { id }) => {
      const { record, releaseFrance } = await bootAt(`/map/#${id}`);
      expect(record.selected).toEqual([]);
      const fitsBefore = record.fits.length;
      releaseFrance();
      expect(await waitFor(() => record.selected.includes(id))).toBe(true);
      expect(record.fits.length).toBeGreaterThan(fitsBefore);
      expect(window.location.hash).toBe(`#${id}`);
    },
  );

  // The day half: the link names tomorrow, which only the foreign
  // country's ratings carry. Unclaimed, its ratings are fetched for the
  // link; claimed, boot fetches them anyway. Either way the held ?d= is
  // released and the map — whose day the region sheet reads — lands on it.
  it.each([
    ['unclaimed', null],
    ['claimed', 'true'],
  ])("reaches the link's day with France %s", async (_label, stored) => {
    if (stored) localStorage.setItem('snowdesk.map.overlay.country.fr', stored);
    const { record, releaseFrance } = await bootAt(`/map/?d=${TOMORROW}#FR-10`);
    releaseFrance();
    expect(await waitFor(() => record.selected.includes('FR-10'))).toBe(true);
    expect(record.requests).toContain('/api/ratings/?country=fr');
    expect(await waitFor(() => record.days[record.days.length - 1] === TOMORROW)).toBe(true);
    expect(new URL(window.location.href).searchParams.get('d')).toBe(TOMORROW);
  });

  it('leaves a region chosen meanwhile alone', async () => {
    const { record, releaseFrance } = await bootAt('/map/#FR-10');
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', {
      detail: { region_id: 'CH-4115', href: '/map/#CH-4115' },
    }));
    releaseFrance();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(record.selected).toEqual(['CH-4115']);
  });

  it('stays closed when a region chosen meanwhile is dismissed', async () => {
    const { map, record, releaseFrance } = await bootAt('/map/#FR-10');
    // A region selected straight through selectFeature, as a tap is, then
    // dismissed: the help tour's show-and-release does both. Its hit is
    // the region under the middle of the map — Switzerland's, feature 0.
    map.queryRenderedFeatures = () => [{ id: 0 }];
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-show-region'));
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-release-region'));
    // The dismissal steps history back; let that land before France does.
    await new Promise((resolve) => setTimeout(resolve, 50));
    releaseFrance();
    await new Promise((resolve) => setTimeout(resolve, 50));
    expect(record.selected).toEqual(['CH-4115']);
  });
});

describe('snowdesk:region-open', () => {
  it('waits for a French region rather than leaving the map', async () => {
    // jsdom follows a same-page link by its hash alone, so a hash that
    // moved before France landed would be the page being left.
    const { record, releaseFrance } = await bootAt('/map/');
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', {
      detail: { region_id: 'FR-10', href: '/map/#FR-10' },
    }));
    expect(window.location.hash).toBe('');
    releaseFrance();
    expect(await waitFor(() => record.selected.includes('FR-10'))).toBe(true);
  });

  it('still goes to the page for a region no country carries', async () => {
    const { record } = await bootAt('/map/');
    document.dispatchEvent(new CustomEvent('snowdesk:region-open', {
      detail: { region_id: 'XX-1', href: '/map/#XX-1' },
    }));
    expect(window.location.hash).toBe('#XX-1');
    expect(record.selected).toEqual([]);
  });
});
