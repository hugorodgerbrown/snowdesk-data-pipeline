/*
 * tests/js/test_map_marker_tap_exclusivity.js — what a tap on a map marker
 * opens, and that it takes part in "one open map overlay at a time"
 * (SNOW-658). Was test_map_detail_popup_exclusivity.js.
 *
 * A FAVOURITE PIN opens the place sheet on every width (SNOW-1519). Until
 * then a desktop click anchored a MapLibre "detail popup" to the pin,
 * registered with the shared registry as `map-detail-popup`; that popup
 * and its registry entry are gone. The place sheet is the real module here
 * (static/js/map_place_sheet.js), attached through map_sheet.js, so the
 * exclusivity it gets is the shared overlay controller's own: opening it
 * closes whatever else is open. The viewport is a desktop's, the width the
 * popup used to answer on.
 *
 * SNOW-973 TOOK THE ROUTE OUT OF THAT POPUP, into a docked route detail
 * sheet; SNOW-1018 moved the sheet behind rail one's "Terrain" menu item,
 * and SNOW-1095 removed both. A tap on a saved route opens rail one and
 * only the rail — a recording stub here (tests/js/_route_rail_stub.js) —
 * so the route half of this file checks the tap opens the rail and no
 * popup. It stays here rather than in the matrix because reaching it needs
 * the whole bundle booted against a MapLibre stub. The routes PANEL
 * (`route-sheet`, SNOW-686) is another surface, and stays in the matrix.
 *
 * Booting map.js in jsdom follows tests/js/test_map_favourites_overlay_bridge.js's
 * pattern — see its header for the general rationale. favourites.js is NOT
 * loaded: nothing it does is on a pin tap's path any more.
 */

import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_overlay_exclusivity.js';
import '../../static/js/route_cursor_map_core.js';
import { loadMapBundle } from './_load_map_bundle.js';
import { installRouteRailStub } from './_route_rail_stub.js';

const EMPTY_FC = { type: 'FeatureCollection', features: [] };

/** The favourite pin the tap below lands on. */
const FAVOURITE_FEATURE = {
  layer: { id: 'favourites-pin' },
  geometry: { type: 'Point', coordinates: [7.5, 46.1] },
  properties: { uuid: 'f-1', name: 'Verbier', created_at: '2026-02-01T08:00:00+00:00' },
};

/** The saved route the route-tap below lands on. */
const ROUTE_FEATURE = {
  layer: { id: 'routes-line' },
  geometry: {
    type: 'LineString',
    coordinates: [[7.5, 46.1, 1500], [7.54, 46.14, 2100]],
  },
  properties: {
    uuid: 'r-1',
    name: 'Rosablanche',
    distance_m: 12400.0,
    ascent_m: 850.0,
    bounds: [7.5, 46.1, 7.54, 46.14],
  },
};

/** Every popup this suite's stub has built, newest last. */
const popups = [];

/**
 * What the next hit-test returns. Defaults to the favourite pin, which is
 * what most of this file taps; the route cases swap it for one tap.
 */
let hitFeatures = [];

/** Every fitBounds call the stub has taken, newest last. */
const fits = [];

/**
 * Minimal MapLibre stub: enough for map.js to boot, plus a hit-test that
 * always finds the favourite pin and a Popup that records its own life.
 */
function stubMapLibre() {
  const handlers = {};
  const map = {
    on: (event, layerOrHandler, maybeHandler) => {
      // Layer-scoped handlers take three arguments; the generic click
      // dispatcher this suite fires takes two.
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
    // Both marker layers are 'installed' — markerUnderPoint filters the
    // exclusion set to layers actually present before hit-testing.
    getLayer: (id) => (['favourites-pin', 'routes-line'].includes(id) ? { id } : null),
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
    // `railOpen` records the rail's state AT THE MOMENT OF THE FIT, which
    // is the only way to observe the order: the rail has to be on screen
    // and measurable before the camera can frame the route into the map
    // it leaves.
    fitBounds: (bounds, opts) => {
      fits.push({
        bounds,
        opts,
        railOpen: !!window.pwaRouteRail && window.pwaRouteRail.isOpen(),
      });
    },
    easeTo: () => {},
    flyTo: () => {},
    getZoom: () => 8,
    getCenter: () => ({ lng: 8, lat: 46.5 }),
    getBounds: () => ({
      getWest: () => 5, getSouth: () => 45, getEast: () => 10, getNorth: () => 48,
    }),
    project: () => ({ x: 0, y: 0 }),
    unproject: () => ({ lng: 8, lat: 46.5 }),
    // What the tap lands on — the exclusion-zone hit-test and the
    // region/resort query both read this.
    queryRenderedFeatures: () => hitFeatures,
    resize: () => {},
    handlers,
  };
  globalThis.maplibregl = {
    Map: function () { return map; },
    Popup: function () {
      const popup = {
        open: true,
        closeHandlers: [],
        setHTML: () => popup,
        setDOMContent: (node) => { popup.node = node; return popup; },
        setLngLat: () => popup,
        addTo: () => popup,
        getElement: () => document.createElement('div'),
        on: (event, handler) => {
          if (event === 'close') popup.closeHandlers.push(handler);
        },
        remove: () => {
          popup.open = false;
          popup.closeHandlers.forEach((handler) => handler());
        },
      };
      popups.push(popup);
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
         data-favourites-url="/favourites/favourites.geojson"
         data-favourite-sheet-url="/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/"
         data-favourites-eligible="true"
         data-routes-url="/routes/routes.geojson"
         data-routes-eligible="true"
         data-default-basemap-key="openfreemap_liberty"
         data-season-end="2026-05-31"></div>
    <div id="search-pill" data-state="collapsed">
      <button id="search-toggle" aria-expanded="false"></button>
      <input id="search-input">
    </div>
    <ul id="search-results" hidden></ul>
    <div id="place-sheet" data-overlay hidden tabindex="-1"
         data-detents="peek,half,full" data-detent-initial="peek">
      <button type="button" data-sheet-handle aria-label="Resize panel"></button>
    </div>
    <template id="sheet-playback-band-template"><div role="status"><p>Playback in progress</p></div></template>
    <template id="place-sheet-strings-template">
      <span data-string="loading">Loading place details…</span>
    </template>`;
}

/** Tap the map at the given point, whatever the hit-test currently returns. */
function tapTheMap(mapStub) {
  for (const handler of mapStub.handlers.click || []) {
    handler({
      point: { x: 10, y: 10 },
      lngLat: { lng: 7.52, lat: 46.12 },
      originalEvent: { target: document.body },
    });
  }
}

/** Tap the map where the favourite pin is. */
function tapTheFavouritePin(mapStub) {
  hitFeatures = [FAVOURITE_FEATURE];
  tapTheMap(mapStub);
}

/** Tap the map where the saved route's line is. */
function tapTheRoute(mapStub) {
  hitFeatures = [ROUTE_FEATURE];
  tapTheMap(mapStub);
}

/** The popup currently on the map, if any. */
function openPopup() {
  return popups.filter((popup) => popup.open).at(-1) || null;
}

let mapStub;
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
    vi.fn(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve(EMPTY_FC),
      text: () => Promise.resolve('<h2 data-row-label>Verbier</h2>'),
    })),
  );
  // A desktop: the width the favourite's popup used to answer on.
  vi.stubGlobal('matchMedia', (query) => ({
    matches: /min-width/.test(String(query)),
    media: query,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
  }));

  // Assigned before the bundle boots — map.js constructs the map at parse
  // time, so the stub has to be in place first.
  mapStub = stubMapLibre();

  await import('../../static/js/basemap_download_core.js');
  await import('../../static/js/search_core.js');
  await import('../../static/js/choropleth_core.js');
  // The sheet controller and the place sheet, before the bundle, as the
  // page loads them.
  await import('../../static/js/sheet_detents_core.js');
  await import('../../static/js/map_sheet.js');
  await import('../../static/js/sheet_playback_core.js');
  window.snowdeskMapState = { isPlaying: false };
  await import('../../static/js/map_place_sheet.js');
  rail = installRouteRailStub();
  loadMapBundle();
  // MapLibre never fires 'load' in jsdom, and the marker taps hang off it.
  for (const handler of mapStub.handlers.load || []) await handler();
});

afterAll(() => {
  vi.unstubAllGlobals();
  localStorage.clear();
  delete globalThis.maplibregl;
});

beforeEach(() => {
  popups.length = 0;
  fits.length = 0;
  hitFeatures = [FAVOURITE_FEATURE];
  rail.reset();
  window.pwaPlaceSheet.close();
});

describe('a favourite pin opens the place sheet (SNOW-1519)', () => {
  /** @returns {HTMLElement} */
  const placeSheet = () => /** @type {HTMLElement} */ (document.getElementById('place-sheet'));

  it('opens the place sheet for the pin on a desktop, and mounts no popup', () => {
    // pwaPlaceSheet is frozen, so the open is read off the sheet's own
    // announcement rather than a spy.
    const seen = [];
    const record = (/** @type {Event} */ ev) => seen.push(/** @type {CustomEvent} */ (ev).detail);
    document.addEventListener('snowdesk:place-sheet-changed', record);
    try {
      tapTheFavouritePin(mapStub);
    } finally {
      document.removeEventListener('snowdesk:place-sheet-changed', record);
    }

    expect(seen).toContainEqual({ kind: 'favourite', id: 'f-1' });
    expect(placeSheet().hasAttribute('hidden')).toBe(false);
    expect(window.fetch).toHaveBeenCalledWith(
      '/partials/place-sheet/favourite/f-1/',
      expect.anything(),
    );
    expect(popups).toEqual([]);
  });

  it('replaces another open sheet through the shared overlay controller', () => {
    const sheet = { open: true };
    window.pwaMapOverlays.register('a-sheet', {
      isOpen: () => sheet.open,
      close: () => { sheet.open = false; },
    });

    tapTheFavouritePin(mapStub);

    expect(placeSheet().hasAttribute('hidden')).toBe(false);
    expect(sheet.open).toBe(false);
  });

  it('is closed when another overlay opens', () => {
    tapTheFavouritePin(mapStub);
    expect(placeSheet().hasAttribute('hidden')).toBe(false);

    window.pwaMapOverlays.opening('a-sheet');

    expect(placeSheet().hasAttribute('hidden')).toBe(true);
  });

  it('registers no anchored detail popup with the overlay registry', () => {
    expect(window.pwaMapOverlays.names()).not.toContain('map-detail-popup');
    expect(window.pwaMapOverlays.names()).toContain('place-sheet');
  });
});

describe('a saved route opens rail one (SNOW-1018)', () => {
  it('opens the rail on a route tap, with no anchored popup', () => {
    tapTheRoute(mapStub);

    expect(rail.last()).not.toBeNull();
    expect(rail.last().feature.properties.uuid).toBe('r-1');
    expect(openPopup()).toBeNull();
  });

  it('hands the rail no details callback, and no Save for an owned route', () => {
    tapTheRoute(mapStub);

    expect(rail.last().options).not.toHaveProperty('details');
    expect(rail.last().options.claim).toBeNull();
  });

  /** Press Centre on route with no point placed, as route_rail.js asks. */
  const centreOnRoute = () => {
    document.dispatchEvent(new CustomEvent('snowdesk:route-rail-centre', {
      detail: { coordinates: [[7.5, 46.1, 1500], [7.54, 46.14, 2100]] },
    }));
  };

  it('leaves the camera alone on a tap (2026-11-26)', () => {
    // Hugo: a tap lights the route and dims the rest, as the GPX Explorer
    // does, and does not zoom; zooming is the reader's to ask for.
    tapTheRoute(mapStub);

    expect(rail.last()).not.toBeNull();
    expect(fits).toEqual([]);
  });

  it('frames the route on Centre on route, with the rail already on screen', () => {
    // The fit runs with the rail open, so it can reserve the rail's room.
    tapTheRoute(mapStub);
    centreOnRoute();

    expect(fits).toHaveLength(1);
    expect(fits[0].bounds).toEqual([[7.5, 46.1], [7.54, 46.14]]);
    expect(fits[0].railOpen).toBe(true);
    expect(fits[0].opts).not.toHaveProperty('maxZoom');
  });

  it('does not reserve the phone sheet twice once the camera is padded for it', () => {
    // Hugo, 2026-10-31: the second route picked on a phone never framed.
    // map_sheet.js had padded the camera's foot by the resting sheet, and
    // the fit reserved the same sheet again, so MapLibre fitted into half
    // the room (or none). The fit's padding is the room beyond the camera's.
    const canvas = document.getElementById('map');
    canvas.getBoundingClientRect = () => ({
      top: 0, left: 0, right: 400, bottom: 800, width: 400, height: 800,
    });
    rail.element.getBoundingClientRect = () => ({
      top: 450, left: 0, right: 400, bottom: 800, width: 400, height: 350,
    });
    window.pwaRouteRail.isSheet = () => true;
    mapStub.getPadding = () => ({ top: 0, right: 0, bottom: 350, left: 0 });
    try {
      tapTheRoute(mapStub);
      centreOnRoute();
      expect(fits).toHaveLength(1);
      expect(fits[0].opts.padding).toEqual({ top: 60, right: 40, bottom: 40, left: 40 });
    } finally {
      delete canvas.getBoundingClientRect;
      delete rail.element.getBoundingClientRect;
      delete window.pwaRouteRail.isSheet;
      delete mapStub.getPadding;
    }
  });
});

describe('no route detail sheet (SNOW-1095)', () => {
  it('registers no route detail sheet with the overlay registry', () => {
    expect(window.pwaMapOverlays.names()).not.toContain('route-detail-sheet');
  });

  it('publishes no window.pwaRouteDetail', () => {
    expect(window.pwaRouteDetail).toBeUndefined();
  });
});
