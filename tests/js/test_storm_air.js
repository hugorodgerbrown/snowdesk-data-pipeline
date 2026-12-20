/*
 * tests/js/test_storm_air.js — the weather map's air-change wash
 * (static/js/storm_air.js, SNOW-1708), run in jsdom against the switch
 * templates/weather_site/_layers_panel.html renders, with storm_map.js on
 * the MapLibre stub and fetch stubbed.
 *
 *   - strength: nothing at or under the start, a share between start and
 *     full, capped at 1, null is nothing; either sign;
 *   - features: only points over the start, red when warmer, blue colder;
 *   - on by default: fetches once and fills the wash with the shown day's
 *     noon; an hour from the timeline replaces it; a picked day goes back
 *     to its noon; a past day's noon, off the axis, clears it;
 *   - a kept "off" (storm_map.js's LAYERS_KEY) fetches nothing until the
 *     switch is turned on, and storm_map.js hides the layer;
 *   - a 404 unticks and disables the switch, hides the layer, says "not
 *     available" and keeps the reader's choice in storage.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import '../../static/js/storm_air.js';
import { fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const air = self.pwaStormAir;
const core = self.pwaStormMapCore;
const DAYS = ['2026-12-10', '2026-12-11', '2026-12-12'];
const PAST = '2026-12-09';
const LAST = DAYS.length * 24 - 1;

/** Every hour of the three days, as the payload gives them. */
const TIMES = Array.from({ length: LAST + 1 }, (_, n) =>
  new Date(Date.UTC(2026, 11, 10, n)).toISOString().replace('.000Z', '+00:00'),
);

/** Three points: one warming 6 °C, one cooling 4.5 °C, one steady. */
const POINTS = [
  [7.5, 46.1],
  [8.4, 46.65],
  [9.3, 47.2],
];

/** Each hour's change, in tenths: the noon of the 11th (hour 36) differs. */
const AIR = {
  run: '2026-12-10',
  times: TIMES,
  points: POINTS,
  change: [
    TIMES.map((_, h) => (h === 36 ? 60 : 0)),
    TIMES.map((_, h) => (h === 36 ? -45 : h === 50 ? -70 : 0)),
    TIMES.map(() => null),
  ],
  start_c: 3,
  full_c: 6,
};

const UNAVAILABLE = 'Warmer or colder air not available';

/** Write the map and the switch's row, as the Layers panel does. */
function render() {
  renderStormMap(document, { days: [PAST, ...DAYS], shown: '2026-12-11', past: [PAST] });
  document.body.insertAdjacentHTML(
    'beforeend',
    `<div data-storm-air data-air-url="/air.json?run=2026-12-10"
          data-string-unavailable="${UNAVAILABLE}">
       <input id="storm-layer-air" type="checkbox" role="switch" checked>
       <label for="storm-layer-air">Warmer or colder air</label>
       <span data-storm-air-note>Air at 1,500 m, against the same hour yesterday</span>
       <span aria-live="polite" data-storm-air-status></span>
     </div>`,
  );
}

const flush = () => new Promise((resolve) => setTimeout(resolve, 0));
/** @returns {HTMLInputElement} */
const toggle = () => document.getElementById('storm-layer-air');

/** @param {boolean} on */
function flip(on) {
  toggle().checked = on;
  toggle().dispatchEvent(new Event('change'));
}

describe('strength and features', () => {
  it('starts past the start, is full at full, either way', () => {
    expect(air.strength(30, 3, 6)).toBe(0);
    expect(air.strength(45, 3, 6)).toBeCloseTo(0.5);
    expect(air.strength(-45, 3, 6)).toBeCloseTo(0.5);
    expect(air.strength(60, 3, 6)).toBe(1);
    expect(air.strength(120, 3, 6)).toBe(1);
    expect(air.strength(null, 3, 6)).toBe(0);
  });

  it('keeps only the points over the start, warm or cold', () => {
    const noon = air.features(AIR, 36);
    expect(noon.features.map((f) => f.properties)).toEqual([
      { warm: true, strength: 1 },
      { warm: false, strength: 0.5 },
    ]);
    expect(noon.features[0].geometry.coordinates).toEqual(POINTS[0]);
    expect(air.features(AIR, 0).features).toEqual([]);
    expect(air.features(AIR, 9999).features).toEqual([]);
  });
});

describe('storm_air', () => {
  let map;
  let fetchMock;

  /** Start the page: the map, then the wash's controller. */
  function start() {
    render();
    self.maplibregl = fakeMaplibre().ns;
    map = core.init(document);
    map.fire('style.load');
    return air.init(document);
  }

  const drawn = () => map.sources[core.LAYERS.air].data.features;
  const airFetches = () => fetchMock.mock.calls.filter(([url]) => url.startsWith('/air.json'));

  beforeEach(() => {
    window.localStorage.clear();
    fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => AIR }));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete self.maplibregl;
    document.body.innerHTML = '';
    window.localStorage.clear();
  });

  it("is on by default and draws the shown day's noon", async () => {
    const controller = start();
    await flush();
    expect(airFetches()).toEqual([['/air.json?run=2026-12-10', expect.any(Object)]]);
    expect(controller.state()).toMatchObject({
      on: true,
      loaded: true,
      hour: '2026-12-11T12:00:00+00:00',
      points: 2,
    });
    expect(drawn()).toHaveLength(2);
    // Under the dots.
    const ids = map.layers.map((layer) => layer.id);
    expect(ids.indexOf(core.LAYERS.air)).toBeLessThan(ids.indexOf(core.LAYERS.dots));
  });

  it('follows the timeline, then a picked day, and clears on a past day', async () => {
    const controller = start();
    await flush();
    document.dispatchEvent(new CustomEvent(air.HOUR_EVENT, { detail: { index: 50, hour: TIMES[50] } }));
    expect(controller.state()).toMatchObject({ hourly: true, hour: TIMES[50] });
    expect(drawn().map((f) => f.properties)).toEqual([{ warm: false, strength: 1 }]);
    document.dispatchEvent(new CustomEvent(air.SHOWN_EVENT, { detail: { day: '2026-12-11' } }));
    expect(controller.state()).toMatchObject({ hourly: false, hour: TIMES[36] });
    expect(drawn()).toHaveLength(2);
    document.dispatchEvent(new CustomEvent(air.SHOWN_EVENT, { detail: { day: PAST } }));
    expect(drawn()).toEqual([]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('draws again after a style reload', async () => {
    start();
    await flush();
    map.reloadStyle();
    expect(drawn()).toHaveLength(2);
  });

  it('fetches nothing while kept off, and loads once turned on', async () => {
    window.localStorage.setItem(core.LAYERS_KEY, JSON.stringify({ air: false }));
    const controller = start();
    await flush();
    expect(toggle().checked).toBe(false);
    expect(map.getLayoutProperty(core.LAYERS.air, 'visibility')).toBe('none');
    expect(airFetches()).toHaveLength(0);
    flip(true);
    await flush();
    expect(airFetches()).toHaveLength(1);
    expect(controller.state()).toMatchObject({ on: true, points: 2 });
    expect(map.getLayoutProperty(core.LAYERS.air, 'visibility')).toBe('visible');
    expect(JSON.parse(window.localStorage.getItem(core.LAYERS_KEY))).toEqual({ air: true });
    flip(false);
    flip(true);
    await flush();
    expect(airFetches()).toHaveLength(1);
  });

  it('turns itself off and says so on a 404, keeping the choice', async () => {
    fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    const controller = start();
    await flush();
    expect(controller.state()).toMatchObject({ on: false, failed: true });
    expect(toggle().checked).toBe(false);
    expect(toggle().disabled).toBe(true);
    expect(map.getLayoutProperty(core.LAYERS.air, 'visibility')).toBe('none');
    expect(document.querySelector('[data-storm-air-note]').textContent).toBe(UNAVAILABLE);
    expect(document.querySelector('[data-storm-air-status]').textContent).toBe(UNAVAILABLE);
    expect(window.localStorage.getItem(core.LAYERS_KEY)).toBeNull();
  });
});
