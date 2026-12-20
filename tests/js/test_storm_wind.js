/*
 * tests/js/test_storm_wind.js — the weather map's wind as moving particles
 * (static/js/storm_wind.js, SNOW-1695), run in jsdom against the markup
 * templates/weather_site/_weather_map.html renders, with storm_map.js on the
 * MapLibre stub, storm_days.js and storm_timeline.js loaded, and fetch,
 * requestAnimationFrame and the canvas's 2D context stubbed (jsdom has none).
 *
 *   - buildWeights and fillField on a hand-made grid; mixed valid and null
 *     neighbours renormalise; an all-null hour leaves the field empty;
 *   - sampleField off the lattice; stepParticle's move, faster in stronger
 *     wind, and its respawn at the edge, with no wind and when aged out;
 *     alphaFor brighter in stronger wind;
 *   - the switch fetches once when first turned on, draws the shown day's
 *     noon, and off stops and clears; an all-null hour keeps it on and
 *     draws nothing until the next hour with wind;
 *   - switching on after a scrub draws the scrubbed hour; an hour change
 *     during a delayed fetch draws the latest hour;
 *   - day tabs give noon before hourly mode and 23:00 after;
 *   - drawing pauses between movestart and moveend; a hidden tab stops it;
 *   - reduced motion draws still streaks once, starts no loop, and redraws
 *     them on moveend and resize with no hour change;
 *   - a 404 or a failed fetch turns the switch off and disables it, with
 *     the unavailable string;
 *   - SNOW-1698: a past day ends hourly mode and clears the wind, a
 *     forecast day after it draws its noon until the timeline's next hour.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import '../../static/js/storm_timeline.js';
import '../../static/js/storm_wind.js';
import { fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const wind = self.pwaStormWind;
const DAYS = ['2026-12-10', '2026-12-11', '2026-12-12'];
const LAST = DAYS.length * 24 - 1;
const EMPTY_HOUR = 40;
/** A day before the run (SNOW-1698): no hours, so no wind. */
const PAST = '2026-12-09';

/** Every hour of the three days, as the payloads give them. */
const TIMES = Array.from({ length: LAST + 1 }, (_, n) =>
  new Date(Date.UTC(2026, 11, 10, n)).toISOString().replace('.000Z', '+00:00'),
);

/** A 4 × 3 grid over BOUNDS. */
const POINTS = [];
for (const lat of [46.1, 46.65, 47.2]) {
  for (const lon of [7.5, 8.4, 9.3, 10.2]) POINTS.push([lon, lat]);
}

/** A west wind, 30 to 50 km/h; EMPTY_HOUR has none anywhere. */
const WIND = {
  run: '2026-12-10',
  times: TIMES,
  points: POINTS,
  u: POINTS.map((_, p) => TIMES.map((__, h) => (h === EMPTY_HOUR ? null : 30 + (p % 3) * 10))),
  v: POINTS.map(() => TIMES.map((__, h) => (h === EMPTY_HOUR ? null : 10))),
};

const HOURS = {
  run: '2026-12-10',
  times: TIMES,
  points: POINTS,
  snow: POINTS.map(() => TIMES.map(() => 0)),
};

const STRINGS = { on: 'Particles follow the wind', off: 'Wind off', unavailable: 'Wind not available' };

/** Write the map, its wind canvas, the timeline and the Wind switch. */
function render() {
  renderStormMap(document, { days: [PAST, ...DAYS], shown: '2026-12-11', past: [PAST] });
  document
    .querySelector('[data-storm-map-canvas]')
    .insertAdjacentHTML(
      'afterend',
      '<canvas class="pointer-events-none" aria-hidden="true" data-storm-wind-canvas hidden></canvas>',
    );
  document.body.insertAdjacentHTML(
    'beforeend',
    `<div data-storm-timeline data-timeline-url="/hours.json?run=2026-12-10"
          data-string-play="Play" data-string-pause="Pause"
          data-string-hour="%(day)s, %(hour)s UTC" data-string-since="%(day)s, %(hour)s UTC"
          data-string-whole-day="%(day)s, whole day" data-string-unavailable="Hours not available">
       <button type="button" data-action="storm-timeline-play">Play</button>
       <input type="range" min="0" max="${LAST}" step="1" value="47" data-storm-timeline-range>
       <output data-storm-timeline-label></output>
       <span aria-live="polite" data-storm-timeline-status></span>
     </div>
     <div data-storm-wind data-wind-url="/wind.json?run=2026-12-10"
          data-string-on="${STRINGS.on}" data-string-off="${STRINGS.off}"
          data-string-unavailable="${STRINGS.unavailable}">
       <label for="storm-wind-switch"><input id="storm-wind-switch" type="checkbox" role="switch"></label>
       <label for="storm-wind-switch">Wind</label>
       <span data-storm-wind-note></span>
       <span aria-live="polite" data-storm-wind-status></span>
     </div>
     <input id="storm-wind-strength" type="range" min="10" max="100" step="5" value="50" disabled
            data-storm-wind-strength>
     <script id="storm-timeline-days" type="application/json">${JSON.stringify(
       Object.fromEntries(DAYS.map((day) => [day, day])),
     )}</script>`,
  );
}

/** A 2D context that counts what it is asked to draw. */
function fakeContext() {
  const calls = { clearRect: 0, fillRect: 0, stroke: 0, lineTo: 0 };
  const ctx = {
    calls,
    globalAlpha: 1,
    globalCompositeOperation: 'source-over',
    clearRect: () => (calls.clearRect += 1),
    fillRect: () => (calls.fillRect += 1),
    beginPath: () => {},
    moveTo: () => {},
    lineTo: () => (calls.lineTo += 1),
    stroke: () => (calls.stroke += 1),
  };
  return ctx;
}

/** @returns {HTMLInputElement} */
const toggle = () => document.getElementById('storm-wind-switch');
/** @returns {HTMLCanvasElement} */
const canvas = () => document.querySelector('[data-storm-wind-canvas]');
const note = () => document.querySelector('[data-storm-wind-note]').textContent;
const status = () => document.querySelector('[data-storm-wind-status]').textContent;
/** @param {string} day */
const tab = (day) => document.querySelector(`[data-testid="day-tab"][data-day-link="${day}"]`);

/** Let the fetches' promises settle. */
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

/** @param {boolean} on */
function flip(on) {
  toggle().checked = on;
  toggle().dispatchEvent(new Event('change'));
}

/** @param {Element} element */
function click(element) {
  element.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
}

/** @param {number} index */
function hourEvent(index) {
  document.dispatchEvent(
    new CustomEvent(wind.HOUR_EVENT, { detail: { index, hour: TIMES[index] } }),
  );
}

describe('storm_wind', () => {
  let map;
  let frames;
  let ctx;
  let fetchMock;
  let controller;
  let timeline;

  /** Run the waiting animation frames. */
  const tick = () => {
    const waiting = [...frames.values()];
    frames.clear();
    for (const callback of waiting) callback(0);
  };

  beforeEach(async () => {
    window.history.replaceState(null, '', '/?run=2026-12-10&day=2026-12-11');
    render();
    self.maplibregl = fakeMaplibre().ns;
    map = self.pwaStormMapCore.init(document);
    map.fire('style.load');
    vi.resetModules();
    await import('../../static/js/storm_days.js');
    frames = new Map();
    let next = 0;
    vi.stubGlobal('requestAnimationFrame', (callback) => {
      next += 1;
      frames.set(next, callback);
      return next;
    });
    vi.stubGlobal('cancelAnimationFrame', (id) => frames.delete(id));
    ctx = fakeContext();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => ctx);
    fetchMock = vi.fn(async (url) => ({
      ok: true,
      status: 200,
      json: async () => (url.startsWith('/wind.json') ? WIND : HOURS),
    }));
    vi.stubGlobal('fetch', fetchMock);
    timeline = self.pwaStormTimeline.init(document);
    controller = wind.init(document);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
    delete self.maplibregl;
    document.body.innerHTML = '';
  });

  const windFetches = () => fetchMock.mock.calls.filter(([url]) => url.startsWith('/wind.json'));

  it("opens off at the shown day's noon, fetching nothing", () => {
    expect(controller.state()).toMatchObject({
      on: false,
      failed: false,
      hour: '2026-12-11T12:00:00+00:00',
      hourly: false,
      looping: false,
    });
    expect(windFetches()).toHaveLength(0);
    expect(canvas().hidden).toBe(true);
  });

  it('starts on when the admin default renders the switch on (SNOW-1713)', async () => {
    toggle().checked = true;
    const started = wind.init(document);
    await flush();
    expect(started.state()).toMatchObject({ on: true, looping: true, any: true });
    expect(windFetches()).toHaveLength(1);
    expect(canvas().hidden).toBe(false);
  });

  it('fetches once when turned on and moves particles', async () => {
    flip(true);
    await flush();
    expect(windFetches()).toEqual([['/wind.json?run=2026-12-10', expect.any(Object)]]);
    expect(canvas().hidden).toBe(false);
    expect(note()).toBe(STRINGS.on);
    expect(status()).toBe(STRINGS.on);
    expect(controller.state()).toMatchObject({ on: true, looping: true, any: true });
    expect(controller.state().particles).toBeGreaterThan(0);
    tick();
    tick();
    expect(ctx.calls.stroke).toBeGreaterThan(0);
    expect(ctx.calls.fillRect).toBe(2);
    flip(false);
    flip(true);
    await flush();
    expect(windFetches()).toHaveLength(1);
  });

  it('stops and clears when turned off', async () => {
    flip(true);
    await flush();
    const cleared = ctx.calls.clearRect;
    flip(false);
    expect(controller.state()).toMatchObject({ on: false, looping: false });
    expect(ctx.calls.clearRect).toBe(cleared + 1);
    expect(canvas().hidden).toBe(true);
    expect(status()).toBe(STRINGS.off);
    tick();
    expect(frames.size).toBe(0);
  });

  it('draws the scrubbed hour when turned on after a scrub', async () => {
    await timeline.scrub(30);
    expect(windFetches()).toHaveLength(0);
    flip(true);
    await flush();
    expect(controller.state()).toMatchObject({ hour: TIMES[30], hourly: true, looping: true, any: true });
  });

  it('draws the latest hour after a delayed fetch', async () => {
    let answer;
    fetchMock.mockImplementation(
      () => new Promise((resolve) => (answer = () => resolve({ ok: true, status: 200, json: async () => WIND }))),
    );
    flip(true);
    hourEvent(30);
    hourEvent(EMPTY_HOUR + 1);
    expect(controller.state().looping).toBe(false);
    answer();
    await flush();
    expect(controller.state()).toMatchObject({ hour: TIMES[EMPTY_HOUR + 1], looping: true, any: true });
  });

  it('keeps the switch on and draws nothing for an hour with no wind, then draws again', async () => {
    flip(true);
    await flush();
    tick();
    const cleared = ctx.calls.clearRect;
    hourEvent(EMPTY_HOUR);
    expect(controller.state()).toMatchObject({ on: true, any: false, looping: false });
    expect(toggle().checked).toBe(true);
    expect(ctx.calls.clearRect).toBeGreaterThan(cleared);
    const strokes = ctx.calls.stroke;
    tick();
    expect(ctx.calls.stroke).toBe(strokes);
    hourEvent(EMPTY_HOUR + 1);
    expect(controller.state()).toMatchObject({ on: true, any: true, looping: true });
    tick();
    expect(ctx.calls.stroke).toBeGreaterThan(strokes);
  });

  it('follows a picked day at its noon, before and after hourly mode', async () => {
    click(tab('2026-12-12'));
    expect(controller.state()).toMatchObject({ hour: '2026-12-12T12:00:00+00:00', hourly: false });
    click(tab('2026-12-10'));
    expect(controller.state().hour).toBe('2026-12-10T12:00:00+00:00');
    await timeline.scrub(30);
    expect(controller.state()).toMatchObject({ hour: TIMES[30], hourly: true });
    click(tab('2026-12-12'));
    expect(controller.state()).toMatchObject({ hour: '2026-12-12T12:00:00+00:00', hourly: false });
  });

  it('clears on a past day, mid-timeline, and draws a forecast day\'s noon after', async () => {
    await timeline.scrub(30);
    flip(true);
    await flush();
    expect(controller.state()).toMatchObject({ hourly: true, looping: true, any: true });
    const cleared = ctx.calls.clearRect;
    click(tab(PAST));
    expect(controller.state()).toMatchObject({
      on: true,
      hour: `${PAST}T12:00:00+00:00`,
      hourly: false,
      any: false,
      looping: false,
    });
    expect(ctx.calls.clearRect).toBeGreaterThan(cleared);
    const strokes = ctx.calls.stroke;
    tick();
    expect(ctx.calls.stroke).toBe(strokes);
    click(tab('2026-12-12'));
    expect(controller.state()).toMatchObject({
      hour: '2026-12-12T12:00:00+00:00',
      hourly: false,
      any: true,
      looping: true,
    });
  });

  it('pauses between movestart and moveend, then reseeds', async () => {
    flip(true);
    await flush();
    tick();
    const cleared = ctx.calls.clearRect;
    map.fire('movestart');
    expect(controller.state()).toMatchObject({ moving: true, looping: false });
    expect(ctx.calls.clearRect).toBe(cleared + 1);
    const drawn = controller.state().drawn;
    tick();
    expect(controller.state().drawn).toBe(drawn);
    map.view = { west: 8, south: 46.3, east: 9, north: 47 };
    map.fire('moveend');
    expect(controller.state()).toMatchObject({ moving: false, looping: true });
    tick();
    expect(controller.state().drawn).toBe(drawn + 1);
  });

  it('draws nothing while a pan that began during the fetch is still under way', async () => {
    let answer;
    fetchMock.mockImplementation(
      () => new Promise((resolve) => (answer = () => resolve({ ok: true, status: 200, json: async () => WIND }))),
    );
    flip(true);
    map.fire('movestart');
    answer();
    await flush();
    expect(controller.state()).toMatchObject({ moving: true, looping: false });
    map.fire('moveend');
    expect(controller.state()).toMatchObject({ moving: false, looping: true });
  });

  it('starts paused when the map is already moving as it attaches', async () => {
    map.isMoving = () => true;
    flip(true);
    await flush();
    expect(controller.state()).toMatchObject({ moving: true, looping: false });
    map.isMoving = () => false;
    map.fire('moveend');
    expect(controller.state()).toMatchObject({ moving: false, looping: true });
  });

  it('stops on a hidden tab and resumes when shown', async () => {
    flip(true);
    await flush();
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(controller.state().looping).toBe(false);
    delete document.visibilityState;
    document.dispatchEvent(new Event('visibilitychange'));
    expect(controller.state().looping).toBe(true);
  });

  it('hides the edge arrows while the switch is on', async () => {
    const arrows = document.querySelector('[data-storm-wind-arrows]');
    expect(arrows.hasAttribute('hidden')).toBe(false);
    flip(true);
    await flush();
    expect(arrows.hasAttribute('hidden')).toBe(true);
    flip(false);
    await flush();
    expect(arrows.hasAttribute('hidden')).toBe(false);
  });

  it('turns off, disabled, on a 404', async () => {
    fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    flip(true);
    await flush();
    expect(controller.state()).toMatchObject({ on: false, failed: true, looping: false });
    expect(toggle().checked).toBe(false);
    expect(toggle().disabled).toBe(true);
    expect(note()).toBe(STRINGS.unavailable);
    expect(status()).toBe(STRINGS.unavailable);
    expect(canvas().hidden).toBe(true);
    expect(document.querySelector('[data-storm-wind-arrows]').hasAttribute('hidden')).toBe(false);
  });

  it('turns off, disabled, when the fetch fails, and never fetches again', async () => {
    fetchMock.mockImplementation(async () => {
      throw new TypeError('offline');
    });
    flip(true);
    await flush();
    expect(controller.state().failed).toBe(true);
    expect(toggle().disabled).toBe(true);
    await controller.setOn(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(controller.state().on).toBe(false);
  });

  describe('the Wind slider', () => {
    /** @returns {HTMLInputElement} */
    const slider = () => document.querySelector('[data-storm-wind-strength]');

    afterEach(() => self.localStorage.removeItem(wind.STRENGTH_KEY));

    it('draws the particles at half strength, and is disabled while Wind is off', () => {
      expect(canvas().style.opacity).toBe('0.5');
      expect(slider().disabled).toBe(true);
    });

    it('is enabled with the switch, and disabled again when it goes off', async () => {
      flip(true);
      await flush();
      expect(slider().disabled).toBe(false);
      flip(false);
      expect(slider().disabled).toBe(true);
    });

    it('fades the particles as it moves and keeps the strength for the next visit', () => {
      slider().value = '20';
      slider().dispatchEvent(new Event('input'));
      expect(canvas().style.opacity).toBe('0.2');
      expect(self.localStorage.getItem(wind.STRENGTH_KEY)).toBe('20');
    });

    it('opens at the kept strength', () => {
      self.localStorage.setItem(wind.STRENGTH_KEY, '80');
      render();
      wind.init(document);
      expect(slider().value).toBe('80');
      expect(canvas().style.opacity).toBe('0.8');
    });

    it('is disabled for good when the wind fails to load', async () => {
      fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
      flip(true);
      await flush();
      expect(slider().disabled).toBe(true);
    });
  });

  describe('with reduced motion', () => {
    let query;

    beforeEach(() => {
      query = { matches: true, listeners: [], addEventListener: (_n, fn) => query.listeners.push(fn) };
      vi.stubGlobal('matchMedia', () => query);
      controller = wind.init(document);
    });

    it('draws still streaks once and starts no loop', async () => {
      await controller.setOn(true);
      expect(controller.state()).toMatchObject({ on: true, looping: false, drawn: 1 });
      expect(frames.size).toBe(0);
      expect(ctx.calls.stroke).toBeGreaterThan(0);
      expect(ctx.calls.lineTo).toBeGreaterThan(0);
    });

    it('redraws the streaks on moveend and resize, with no hour change', async () => {
      await controller.setOn(true);
      const hour = controller.state().hour;
      map.fire('movestart');
      map.fire('moveend');
      expect(controller.state().drawn).toBe(2);
      map.fire('resize');
      expect(controller.state().drawn).toBe(3);
      expect(controller.state().hour).toBe(hour);
      expect(frames.size).toBe(0);
    });

    it('redraws once per hour', async () => {
      await controller.setOn(true);
      hourEvent(30);
      expect(controller.state().drawn).toBe(2);
      expect(frames.size).toBe(0);
    });

    it('starts the loop when reduced motion is turned off, and stops it when on', async () => {
      await controller.setOn(true);
      query.matches = false;
      query.listeners.forEach((fn) => fn());
      expect(controller.state().looping).toBe(true);
      query.matches = true;
      query.listeners.forEach((fn) => fn());
      expect(controller.state().looping).toBe(false);
    });
  });
});

describe('storm_wind helpers', () => {
  // A unit square's corners and one far point, on a 3 × 3 lattice.
  const points = [[0, 0], [1, 0], [0, 1], [1, 1], [5, 5]];
  const box = { west: 0, south: 0, east: 1, north: 1 };
  const node = (weights, col, row) => row * weights.cols + col;

  it("weights each node from its nearest four grid points", () => {
    const weights = wind.buildWeights(points, box, 0.5);
    expect([weights.cols, weights.rows]).toEqual([3, 3]);
    const centre = node(weights, 1, 1) * 4;
    expect(Array.from(weights.index.slice(centre, centre + 4)).sort()).toEqual([0, 1, 2, 3]);
    const corner = node(weights, 0, 0) * 4;
    expect(weights.index[corner]).toBe(0);
  });

  it('fills the field from the weights', () => {
    const weights = wind.buildWeights(points, box, 0.5);
    const u = [[10], [20], [30], [40], [1000]];
    const v = [[0], [0], [0], [0], [0]];
    const field = wind.fillField(weights, u, v, 0);
    expect(field.any).toBe(true);
    expect(field.u[node(weights, 1, 1)]).toBeCloseTo(25);
    expect(field.u[node(weights, 0, 0)]).toBeCloseTo(10);
    expect(field.u[node(weights, 2, 2)]).toBeCloseTo(40);
  });

  it('renormalises over the neighbours that have wind', () => {
    const weights = wind.buildWeights(points, box, 0.5);
    const u = [[null], [20], [30], [40], [1000]];
    const v = [[null], [0], [0], [0], [0]];
    const field = wind.fillField(weights, u, v, 0);
    expect(field.u[node(weights, 1, 1)]).toBeCloseTo(30);
    expect(field.valid[node(weights, 1, 1)]).toBe(1);
  });

  it('leaves the field empty for an hour with no wind anywhere', () => {
    const weights = wind.buildWeights(points, box, 0.5);
    const none = points.map(() => [null]);
    const field = wind.fillField(weights, none, none, 0);
    expect(field.any).toBe(false);
    expect(Array.from(field.valid)).toEqual(new Array(9).fill(0));
    expect(wind.sampleField(field, 0.5, 0.5)).toBeNull();
  });

  /** A uniform east wind of `kmh` over the unit square. */
  const uniform = (kmh) => {
    const weights = wind.buildWeights(points, box, 0.5);
    const u = points.map(() => [kmh]);
    const v = points.map(() => [0]);
    return wind.fillField(weights, u, v, 0);
  };

  it('samples between nodes, and nothing off the lattice', () => {
    const field = uniform(36);
    expect(wind.sampleField(field, 0.3, 0.7)).toEqual({ u: 36, v: 0, speed: 36 });
    expect(wind.sampleField(field, -0.1, 0.5)).toBeNull();
    expect(wind.sampleField(field, 0.5, 1.1)).toBeNull();
  });

  it('steps a particle with the wind, further in stronger wind', () => {
    const slow = { lon: 0.5, lat: 0.5, prevLon: 0, prevLat: 0, age: 0, speed: 0 };
    const fast = { ...slow };
    expect(wind.stepParticle(slow, uniform(20), 0.001, box, 10)).toBe(true);
    expect(wind.stepParticle(fast, uniform(60), 0.001, box, 10)).toBe(true);
    expect(slow).toMatchObject({ prevLon: 0.5, prevLat: 0.5, age: 1, speed: 20 });
    expect(slow.lon).toBeCloseTo(0.52);
    expect(slow.lat).toBeCloseTo(0.5);
    expect(fast.lon - 0.5).toBeCloseTo(3 * (slow.lon - 0.5));
    expect(wind.alphaFor(60)).toBeGreaterThan(wind.alphaFor(20));
    expect(wind.alphaFor(500)).toBe(1);
  });

  it('respawns a particle at the edge, with no wind, or aged out', () => {
    const field = uniform(60);
    const edge = { lon: 0.99, lat: 0.5, prevLon: 0, prevLat: 0, age: 0, speed: 0 };
    expect(wind.stepParticle(edge, field, 0.001, box, 10)).toBe(false);
    const old = { lon: 0.5, lat: 0.5, prevLon: 0, prevLat: 0, age: 10, speed: 0 };
    expect(wind.stepParticle(old, field, 0.001, box, 10)).toBe(false);
    const view = { west: 0, south: 0, east: 0.505, north: 1 };
    const leaving = { lon: 0.5, lat: 0.5, prevLon: 0, prevLat: 0, age: 0, speed: 0 };
    expect(wind.stepParticle(leaving, field, 0.001, view, 10)).toBe(false);
    const weights = wind.buildWeights(points, box, 0.5);
    const none = points.map(() => [null]);
    const calm = { lon: 0.5, lat: 0.5, prevLon: 0, prevLat: 0, age: 0, speed: 0 };
    expect(wind.stepParticle(calm, wind.fillField(weights, none, none, 0), 0.001, box, 10)).toBe(false);
  });

  it("gives a day's noon in UTC", () => {
    expect(wind.noonOf('2026-12-11')).toBe('2026-12-11T12:00:00+00:00');
  });

  it('has no switch to wire on a page without one', () => {
    document.body.innerHTML = '';
    expect(wind.init(document)).toBeNull();
  });
});
