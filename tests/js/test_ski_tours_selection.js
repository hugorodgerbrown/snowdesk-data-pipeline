/*
 * tests/js/test_ski_tours_selection.js — an SAC tour is selected the way a
 * saved route is (Hugo, 2026-11-29).
 *
 * A tap on a tour's line used to open it in the route panel AND frame it,
 * so every pick zoomed the map in. Saved routes stopped doing that on
 * 2026-11-26: a tap lights the route, dims the rest and leaves the camera
 * alone, with Zoom to route in the panel's "…" menu for the zoom. These
 * tests hold the tours to the same rule:
 *
 *   - a tap opens the tour with no `frame`, and the camera does not move;
 *   - while the route panel has a route open, every tour on the network
 *     layer is faded to the GPX Explorer's 0.3 (route_drawing_core.js
 *     `selectionPaint`), and closing the panel puts them back;
 *   - a basemap swap, which re-installs the layers at full strength,
 *     paints the fade again;
 *   - SNOW-1651: a signed-in reader's own time, asked for apart from the
 *     shared feature, joins the tour's properties, and its failure
 *     leaves the tour opening without it;
 *   - SNOW-1761: a guest's Save keeps the tour on their device.
 *
 * ski_tours.js is booted alone against stubs: the map, the ski-touring
 * switches (window.pwaSkiRoutes), the route panel (window.pwaRouteRail)
 * and map.js's tour opener (window.pwaSkiTourRoute).
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_drawing_core.js';

const GEOJSON_URL = '/api/ski-tours.geojson';
const FEATURE_URL = '/routes/ski-tours/00000000-0000-0000-0000-000000000000/feature/';
const YOUR_TIME_URL = '/routes/ski-tours/00000000-0000-0000-0000-000000000000/your-time.json';
const TOUR_UUID = '11111111-1111-1111-1111-111111111111';
const LINES = ['ski-tours-line', 'ski-tours-line-down'];
const TOUR = {
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: [[7.0, 46.0], [7.01, 46.01]] },
  properties: { kind: 'tour', uuid: TOUR_UUID },
};

/** A MapLibre stub that records paint writes and every camera move. */
function stubMap() {
  const handlers = {};
  const layers = new Set();
  const sources = new Map();
  const map = {
    paint: {},
    cameraMoves: 0,
    on: (ev, cb) => {
      (handlers[ev] ||= []).push(cb);
    },
    fire: (ev) => (handlers[ev] || []).forEach((cb) => cb()),
    isStyleLoaded: () => true,
    getSource: (id) => sources.get(id) || null,
    addSource: (id) => sources.set(id, { setData: () => {} }),
    removeSource: (id) => sources.delete(id),
    getLayer: (id) => (layers.has(id) ? { id } : null),
    addLayer: (def) => layers.add(def.id),
    removeLayer: (id) => layers.delete(id),
    setLayoutProperty: () => {},
    setPaintProperty: (id, property, value) => {
      map.paint[`${id} ${property}`] = value;
    },
    getContainer: () => document.body,
    getZoom: () => 13,
    getBounds: () => ({
      getWest: () => 6.95,
      getSouth: () => 45.95,
      getEast: () => 7.05,
      getNorth: () => 46.05,
    }),
    queryRenderedFeatures: () => [TOUR],
    project: ([lng, lat]) => ({ x: (lng - 7.0) * 10000, y: (lat - 46.0) * 10000 }),
    fitBounds: () => {
      map.cameraMoves += 1;
    },
    flyTo: () => {
      map.cameraMoves += 1;
    },
    easeTo: () => {
      map.cameraMoves += 1;
    },
  };
  return map;
}

/** Poll `predicate` until it holds or the budget runs out. */
async function waitFor(predicate, timeoutMs = 2000) {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (predicate()) return true;
    await new Promise((resolve) => setTimeout(resolve, 10));
  }
  return predicate();
}

let railOpen;
let opened;

/** Tell ski_tours.js the route panel opened or closed. */
function setRail(open) {
  railOpen = open;
  document.dispatchEvent(new CustomEvent('snowdesk:route-rail-changed', { detail: null }));
}

/**
 * Boot ski_tours.js with the tours on and the panel closed.
 *
 * @param {{yourTime?: ?Object}} [options] SNOW-1651: the own-time answer,
 *   null for a failed request; with none, no own-time url (signed out).
 * @returns {Promise<any>} The map stub.
 */
async function boot(options = {}) {
  const yourTimeAttr = 'yourTime' in options ? ` data-your-time-url="${YOUR_TIME_URL}"` : '';
  document.body.innerHTML = `
    <div id="ski-tours-config" data-geojson-url="${GEOJSON_URL}" data-feature-url="${FEATURE_URL}"${yourTimeAttr}></div>
    <div id="ski-tours-hint" hidden><span data-ski-tours-hint-text></span></div>
    <template id="ski-tour-claim-template"><div><div data-ski-tour-actions><button data-ski-tour-save>Save</button><a data-ski-tour-guide href="#">SAC guide</a></div><p data-credit></p></div></template>`;
  window.MapSheet = { toast: vi.fn() };
  const map = stubMap();
  window.snowdeskMapState = { map };
  window.pwaSkiRoutes = { isShown: () => true, isPartShown: () => true, show: () => {} };
  railOpen = false;
  window.pwaRouteRail = { isOpen: () => railOpen };
  opened = [];
  window.pwaSkiTourRoute = {
    open: (feature, options) => {
      opened.push({ feature, options });
      setRail(true);
      return true;
    },
    openUuid: () => TOUR_UUID,
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url) => {
      if (String(url).includes('/your-time.json')) {
        return options.yourTime
          ? Promise.resolve({ ok: true, json: () => Promise.resolve(options.yourTime) })
          : Promise.reject(new TypeError('Failed to fetch'));
      }
      const body = String(url).startsWith(GEOJSON_URL)
        ? { type: 'FeatureCollection', features: [TOUR] }
        : { feature: { ...TOUR, properties: { tour_uuid: TOUR_UUID } } };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(body) });
    }),
  );
  vi.resetModules();
  // nearestTour measures with map_lines_core.js (SNOW-1735).
  await import('../../static/js/map_lines_core.js');
  await import('../../static/js/ski_tours_core.js');
  await import('../../static/js/ski_tours.js');
  return map;
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.MapSheet;
  delete window.snowdeskMapState;
  delete window.pwaSkiRoutes;
  delete window.pwaSkiTours;
  delete window.pwaRouteRail;
  delete window.pwaSkiTourRoute;
});

describe('a tap on a tour', () => {
  it('opens it without framing it, and the camera stays put', async () => {
    const map = await boot();

    expect(window.pwaSkiTours.tap({ x: 50, y: 50 })).toBe(true);
    await waitFor(() => opened.length > 0);

    expect(opened).toHaveLength(1);
    expect(opened[0].options).not.toHaveProperty('frame');
    expect(map.cameraMoves).toBe(0);
  });
});

describe('the tours while a route is open', () => {
  it('fade to the GPX Explorer\'s 0.3, and come back when the panel closes', async () => {
    const map = await boot();
    const fade = self.pwaRouteDrawingCore.SELECTION_FADE;

    setRail(true);
    for (const id of LINES) expect(map.paint[`${id} line-opacity`]).toBe(fade);

    setRail(false);
    for (const id of LINES) expect(map.paint[`${id} line-opacity`]).toBeUndefined();
  });

  it('fade again when a basemap swap re-installs them', async () => {
    const map = await boot();
    setRail(true);
    for (const id of LINES) map.removeLayer(id);
    map.removeSource('ski-tours');
    map.paint = {};

    map.fire('styledata');

    for (const id of LINES) {
      expect(map.paint[`${id} line-opacity`]).toBe(self.pwaRouteDrawingCore.SELECTION_FADE);
    }
  });
});

describe('the reader\'s own time (SNOW-1651)', () => {
  it('joins the tour\'s properties from its own request', async () => {
    await boot({ yourTime: { your_time_s: 18000, your_munter: 4.2 } });

    window.pwaSkiTours.tap({ x: 50, y: 50 });
    await waitFor(() => opened.length > 0);

    const props = opened[0].feature.properties;
    expect(props.your_time_s).toBe(18000);
    expect(props.your_munter).toBe(4.2);
    expect(props.tour_uuid).toBe(TOUR_UUID);
    const asked = fetch.mock.calls.map((call) => String(call[0]));
    expect(asked).toContain(YOUR_TIME_URL.replace('00000000-0000-0000-0000-000000000000', TOUR_UUID));
  });

  it('leaves the tour opening without it when the request fails', async () => {
    await boot({ yourTime: null });

    window.pwaSkiTours.tap({ x: 50, y: 50 });
    await waitFor(() => opened.length > 0);

    expect(opened[0].feature.properties).not.toHaveProperty('your_time_s');
  });

  it('is not asked for signed out', async () => {
    await boot();

    window.pwaSkiTours.tap({ x: 50, y: 50 });
    await waitFor(() => opened.length > 0);

    expect(fetch.mock.calls.some((call) => String(call[0]).includes('your-time'))).toBe(false);
  });
});

describe('a guest\'s Save (SNOW-1761)', () => {
  const changed = vi.fn();

  /** Open the tour, press its Save, and hand the button back. */
  async function save(answer) {
    await boot();
    window.pwaRouteRail.close = vi.fn();
    window.pwaSavedRoutes = { onDevice: () => true, saveTour: vi.fn(answer) };
    window.pwaRowFocus = { reveal: vi.fn() };
    document.addEventListener('snowdesk:routes-changed', changed);
    window.pwaSkiTours.tap({ x: 50, y: 50 });
    await waitFor(() => opened.length > 0);
    const button = opened[0].options.claim.querySelector('[data-ski-tour-save]');
    fetch.mockClear();
    button.click();
    await waitFor(() => window.pwaSavedRoutes.saveTour.mock.calls.length > 0);
    await new Promise((resolve) => setTimeout(resolve, 20));
    return button;
  }

  afterEach(() => {
    document.removeEventListener('snowdesk:routes-changed', changed);
    changed.mockClear();
    delete window.pwaSavedRoutes;
    delete window.pwaRowFocus;
  });

  it('keeps the tour on the device, and shows it', async () => {
    await save(async () => ({ status: 'saved', row: { id: 'r' }, told: true }));

    expect(window.pwaSavedRoutes.saveTour.mock.calls[0][0].properties.tour_uuid).toBe(TOUR_UUID);
    expect(fetch.mock.calls.map(([, init]) => init.method)).toEqual([undefined]);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(window.pwaRowFocus.reveal).toHaveBeenCalledTimes(1);
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('says so when the device is full, and can be pressed again', async () => {
    const button = await save(async () => ({ status: 'full', row: null, told: false }));

    expect(window.MapSheet.toast).toHaveBeenCalledWith(expect.stringMatching(/limit/));
    expect(button.disabled).toBe(false);
    expect(changed).not.toHaveBeenCalled();
  });
});
