/*
 * tests/js/test_suunto_older_route_core.js — one workout's map at a time in
 * "Import old trips" (SNOW-1717).
 *
 * The core is driven directly, with MapLibre faked and every other module
 * the page loads (the trip page's helpers, the shared drawing, the basemap
 * choice) real:
 *
 *   - opening says "Loading route…", expands the chevron and asks once;
 *     a second tap closes and asks for nothing; opening another closes the
 *     first; a request in flight is aborted and its answer refused;
 *   - an error closes on the next tap and asks again on the one after;
 *   - the map takes the route's bounds and two-finger gestures, and the
 *     route is drawn on style.load with its start dot;
 *   - a row closed while the basemap style loads mounts nothing;
 *   - a basemap that painted nothing reveals the notice, whose button sets
 *     the standard map;
 *   - no MapLibre shows the map's own failure line.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/route_markers_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_legs_core.js';
import '../../static/js/route_drawing_core.js';
import '../../static/js/basemap_style_core.js';
import '../../static/js/trip_map.js';
import '../../static/js/suunto_older_route_core.js';

const core = self.pwaSuuntoOlderRouteCore;

const STRINGS = {
  routeLoading: 'Loading route…',
  routeFailed: "Suunto didn't answer.",
  mapFailed: "The map couldn't be loaded.",
};

const PAYLOAD = {
  route: {
    type: 'Feature',
    geometry: {
      type: 'LineString',
      coordinates: [
        [7.4, 46.1, 1500],
        [7.41, 46.11, 1700],
        [7.42, 46.12, 1600],
      ],
    },
    properties: {
      legs: [
        { i: 0, climbing: true, point_from: 0, point_to: 1 },
        { i: 1, climbing: false, point_from: 1, point_to: 2 },
      ],
    },
  },
  bounds: [7.4, 46.1, 7.42, 46.12],
};

const FRAGMENT = `
  <script type="application/json">${JSON.stringify(PAYLOAD)}</script>
  <div data-suunto-older-map></div>
  <div id="suunto-older-route-blank" role="status" hidden>
    <span>Your chosen map has no detail for this area.</span>
    <button type="button" data-blank-switch>Switch</button>
  </div>`;

/** Every fake map built, in order. */
let maps = [];

/** As much of a MapLibre map as the core and the shared drawing touch. */
class FakeMap {
  constructor(options) {
    this.options = options;
    this.handlers = {};
    this.sources = {};
    this.layers = [];
    this.images = {};
    this.rendered = [];
    this.remove = vi.fn();
    this.setStyle = vi.fn();
    this.addControl = vi.fn();
    maps.push(this);
  }
  on(name, fn) { (this.handlers[name] ||= []).push(fn); }
  once(name, fn) { this.on(name, fn); }
  fire(name) { (this.handlers[name] || []).forEach((fn) => fn()); }
  getSource(id) { return this.sources[id]; }
  addSource(id, source) { this.sources[id] = source; }
  addLayer(layer) { this.layers.push(layer); }
  hasImage(id) { return id in this.images; }
  addImage(id, image) { this.images[id] = image; }
  getStyle() { return { layers: [] }; }
  queryRenderedFeatures() { return this.rendered; }
}

const $ = (id) => document.getElementById(id);

/** The core's open row, and every event its chevrons dispatched. */
let rows;
let events;

beforeEach(() => {
  maps = [];
  events = [];
  localStorage.clear();
  vi.stubGlobal('maplibregl', { Map: FakeMap, NavigationControl: class {} });
  document.body.innerHTML = `
    <script id="trip-basemaps" type="application/json">
      {"standard": "https://maps.test/standard.json", "swiss": "https://maps.test/swiss.json",
       "basemap_at": "https://maps.test/at.json"}
    </script>
    <button id="a" aria-expanded="false" aria-controls="slot-a"></button><div id="slot-a"></div>
    <button id="b" aria-expanded="false" aria-controls="slot-b"></button><div id="slot-b"></div>`;
  for (const id of ['a', 'b']) {
    for (const name of [core.OPEN_EVENT, 'htmx:abort']) {
      $(id).addEventListener(name, () => events.push(`${id} ${name}`));
    }
  }
  rows = core.create({ strings: STRINGS, defaultBasemapKey: 'standard' });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

/** Open a row and answer its request with `html`. */
async function openWith(id, html = FRAGMENT) {
  rows.toggle($(id));
  $(`slot-${id}`).innerHTML = html;
  await rows.swapped($(`slot-${id}`));
}

describe('opening and closing', () => {
  it('says it is loading, expands the chevron and asks once', () => {
    rows.toggle($('a'));

    expect($('slot-a').textContent).toBe('Loading route…');
    expect($('a').getAttribute('aria-expanded')).toBe('true');
    expect(events).toEqual(['a older-route:open']);
  });

  it('closes on the second tap: no request, the map removed, the slot empty', async () => {
    await openWith('a');
    rows.toggle($('a'));

    expect(events).toEqual(['a older-route:open']);
    expect(maps[0].remove).toHaveBeenCalledOnce();
    expect($('slot-a').childNodes).toHaveLength(0);
    expect($('a').getAttribute('aria-expanded')).toBe('false');
  });

  it('closes the open row when another opens', async () => {
    await openWith('a');
    await openWith('b');

    expect(maps).toHaveLength(2);
    expect(maps[0].remove).toHaveBeenCalledOnce();
    expect(maps[1].remove).not.toHaveBeenCalled();
    expect($('slot-a').childNodes).toHaveLength(0);
    expect($('a').getAttribute('aria-expanded')).toBe('false');
    expect($('b').getAttribute('aria-expanded')).toBe('true');
  });

  it('aborts the request of a row closed while it loads, and refuses its answer', async () => {
    rows.toggle($('a'));
    expect(rows.accepts($('slot-a'))).toBe(true);
    rows.toggle($('a'));

    expect(events).toEqual(['a older-route:open', 'a htmx:abort']);
    expect(rows.accepts($('slot-a'))).toBe(false);
    $('slot-a').innerHTML = FRAGMENT;
    await rows.swapped($('slot-a'));
    expect(maps).toHaveLength(0);
  });

  it('builds one map however many times the swap is announced', async () => {
    rows.toggle($('a'));
    $('slot-a').innerHTML = FRAGMENT;
    await Promise.all([rows.swapped($('slot-a')), rows.swapped($('slot-a'))]);

    expect(maps).toHaveLength(1);
  });

  it('leaves a line with no map alone', async () => {
    await openWith('a', '<p>No route recorded</p>');

    expect(maps).toHaveLength(0);
    expect($('slot-a').textContent).toBe('No route recorded');
  });

  it('shows the error line, closes it on a tap, and asks again on the next', () => {
    rows.toggle($('a'));
    rows.failed($('a'));
    expect($('slot-a').textContent).toBe("Suunto didn't answer.");

    rows.toggle($('a'));
    expect($('slot-a').childNodes).toHaveLength(0);
    expect(events).toEqual(['a older-route:open']);

    rows.toggle($('a'));
    expect(events).toEqual(['a older-route:open', 'a older-route:open']);
    expect($('slot-a').textContent).toBe('Loading route…');
  });

  it("ignores another row's late failure", () => {
    rows.toggle($('a'));
    rows.toggle($('b'));
    rows.failed($('a'));

    expect($('slot-a').childNodes).toHaveLength(0);
    expect($('slot-b').textContent).toBe('Loading route…');
  });
});

describe('the map', () => {
  it("is fitted to the route, with a trip page's gestures and basemap", async () => {
    await openWith('a');

    expect(maps[0].options).toMatchObject({
      container: $('slot-a').querySelector('[data-suunto-older-map]'),
      style: 'https://maps.test/standard.json',
      bounds: [[7.4, 46.1], [7.42, 46.12]],
      fitBoundsOptions: { padding: 40 },
      cooperativeGestures: true,
      attributionControl: { compact: true },
    });
    expect(maps[0].addControl).toHaveBeenCalledOnce();
  });

  it("draws the route's legs and its start dot on style.load, once", async () => {
    await openWith('a');
    const map = maps[0];
    map.fire('style.load');
    map.fire('style.load');

    const ids = self.pwaRouteDrawingCore.sourceIds('suunto-older-route');
    expect(map.sources[ids.legs].data.features).toHaveLength(2);
    expect(map.sources[ids.slopes].data.features).toHaveLength(0);
    const roles = map.sources[ids.endpoints].data.features.map((f) => f.properties.role);
    expect(roles).toEqual(['start', 'end']);
    expect(map.images).toHaveProperty(self.pwaRouteDrawingCore.START_ICON);
    expect(map.layers.filter((l) => l.id === 'suunto-older-route-endpoints')).toHaveLength(1);
  });

  it('is not built when the row closes while the basemap style loads', async () => {
    localStorage.setItem('snowdesk.map.basemap', 'basemap_at');
    let answer;
    vi.stubGlobal('fetch', vi.fn(() => new Promise((resolve) => { answer = resolve; })));
    rows.toggle($('a'));
    $('slot-a').innerHTML = FRAGMENT;
    const drawn = rows.swapped($('slot-a'));

    rows.toggle($('a'));
    rows.toggle($('a'));
    answer({ json: () => Promise.resolve({ sources: {} }) });
    await drawn;

    expect(maps).toHaveLength(0);
    expect($('slot-a').textContent).toBe('Loading route…');
  });

  it('says so when MapLibre is not there', async () => {
    vi.stubGlobal('maplibregl', undefined);
    await openWith('a');

    expect($('slot-a').textContent).toBe("The map couldn't be loaded.");
  });
});

describe('a basemap with no detail here', () => {
  const notice = () => $('suunto-older-route-blank');

  it('reveals the notice, whose button sets the standard map', async () => {
    localStorage.setItem('snowdesk.map.basemap', 'swiss');
    await openWith('a');
    const map = maps[0];
    expect(map.options.style).toBe('https://maps.test/swiss.json');
    map.rendered = [{ source: 'suunto-older-route-legs' }, { source: 'suunto-older-route-endpoints' }];
    map.fire('idle');
    expect(notice().hidden).toBe(false);

    notice().querySelector('button').click();

    expect(map.setStyle).toHaveBeenCalledExactlyOnceWith(
      'https://maps.test/standard.json',
      // A diffed swap would lose the route: it never fires `style.load`.
      { diff: false },
    );
    expect(notice().hidden).toBe(true);
  });

  it('stays quiet when the basemap drew', async () => {
    localStorage.setItem('snowdesk.map.basemap', 'swiss');
    await openWith('a');
    maps[0].rendered = [{ source: 'suunto-older-route-legs' }, { source: 'swisstopo' }];
    maps[0].fire('idle');

    expect(notice().hidden).toBe(true);
  });

  it('is not asked on the standard map', async () => {
    await openWith('a');
    maps[0].rendered = [{ source: 'suunto-older-route-legs' }];
    maps[0].fire('idle');

    expect(notice().hidden).toBe(true);
  });
});
