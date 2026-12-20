/*
 * tests/js/test_storm_timeline.js — the weather map's hour-by-hour timeline
 * (static/js/storm_timeline.js, SNOW-1693), run in jsdom against the markup
 * templates/weather_site/_weather_map.html renders, with storm_map.js on the
 * MapLibre stub, storm_days.js loaded, and fetch and requestAnimationFrame
 * stubbed.
 *
 *   - Play advances one hour per HOUR_MS tick and stops on the last hour;
 *     Pause stops where it is; the scrubber sets the hour;
 *   - the first use fetches the hours and switches the map to hourly mode;
 *   - crossing midnight shows the next day through pwaStormDays.show, once;
 *   - a day tab, a snowfall table heading and Back each jump to that day's
 *     23:00 and update the heading, tabs, table and address bar;
 *   - reduced motion hides Play and cancels the loop; a hidden tab pauses;
 *   - an arrow key steps a whole day (Home and End go to the ends);
 *   - latestSnapshotAt, including before the first snapshot, and an empty
 *     detector snapshot clearing the front; a scrub waiting on the fetch
 *     dropped once the reader picks a day; the first
 *     day's "since 00:00 UTC" label; the hour's dots snowier last, in the
 *     bands map_layers.band_for gives;
 *   - a 404 or a failed fetch disables the controls, and the day tabs
 *     still work;
 *   - SNOW-1696: washFeatures (sign, the half-threshold start, the scale to
 *     the threshold, empty without data); each hour hands showHour its
 *     wash; the wash key row is hidden at start and after a failed fetch,
 *     and shown once hourly; with reduced motion Play leaves the wash as it
 *     is and a scrub updates it;
 *   - SNOW-1697: hourFeatures carries each point's `rain` ("1" true, "0"
 *     or none false) through the snow sort;
 *   - SNOW-1698: the page holds a past day before the run's; picking it
 *     disables Play and the scrubber with the not-kept note, drops a
 *     pending Play or scrub, and leaves hourly mode; a run day turns them
 *     back on, unless the fetch failed; a page opened on a past day starts
 *     off; playback never leaves the run's days.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import '../../static/js/storm_timeline.js';
import { BOUNDS, fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const timeline = self.pwaStormTimeline;
const DAYS = ['2026-12-10', '2026-12-11', '2026-12-12'];
/** A day before the run, told by its own last forecast (SNOW-1698). */
const PAST = '2026-12-09';
const PAST_NOTE = 'Hours are not kept for past days.';
const LAST = DAYS.length * 24 - 1;
const SNAPSHOTS = ['2026-12-10T06:00:00+00:00', '2026-12-11T12:00:00+00:00'];

const SCALE = {
  dry_below: 1,
  dry: 'snow-dry',
  bands: [
    { high: 5, key: 'snow-1' },
    { high: 10, key: 'snow-2' },
    { high: 20, key: 'snow-3' },
    { high: 30, key: 'snow-4' },
    { high: null, key: 'snow-5' },
  ],
};

const LABELS = { '2026-12-10': 'Thu 10 Dec', '2026-12-11': 'Fri 11 Dec', '2026-12-12': 'Sat 12 Dec' };

const STRINGS = {
  play: 'Play',
  pause: 'Pause',
  hour: '%(day)s, %(hour)s UTC',
  since: '%(day)s, %(hour)s UTC, since 00:00 UTC',
  wholeDay: '%(day)s, whole day',
  unavailable: 'Hours not available',
};

/** Every hour of the three days, as hours.json gives them. */
const TIMES = Array.from({ length: LAST + 1 }, (_, n) =>
  new Date(Date.UTC(2026, 11, 10, n)).toISOString().replace('.000Z', '+00:00'),
);

/** Two points: the first gains 0.1 cm an hour, the second holds 3 cm. */
const HOURS = {
  run: '2026-12-10',
  times: TIMES,
  points: [
    [8, 46.5],
    [9, 46.8],
  ],
  snow: [TIMES.map((_, n) => n * 10), TIMES.map(() => 300)],
  // The first warms 1.6 °C from 06:00; the second cools 1.2 °C from 06:00 on day 2.
  warming: [TIMES.map((_, n) => (n < 6 ? 0 : 16)), TIMES.map((_, n) => (n < 30 ? 0 : -12))],
  delta_tenths: 16,
};

/** @param {string} day @param {string} hour */
const front = (day, at) => ({
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: [[8, 47], [8.4, 46.5]] },
  properties: { day, kind: 'cold', hour: at.slice(11, 16), at, order: 0, opacity: 1 },
});

/** Write the map, the snowfall table's day headings and the timeline. */
function render() {
  renderStormMap(document, {
    days: [PAST, ...DAYS],
    shown: '2026-12-11',
    past: [PAST],
    layers: {
      dots: { type: 'FeatureCollection', features: [] },
      fronts: {
        type: 'FeatureCollection',
        features: [front('2026-12-10', SNAPSHOTS[0]), front('2026-12-11', SNAPSHOTS[1])],
      },
      bounds: BOUNDS,
      past: [PAST],
    },
  });
  const headings = [PAST, ...DAYS].map(
    (day) =>
      `<th data-day-cell="${day}" ${day === '2026-12-11' ? 'data-shown' : ''}>
         <a href="/?run=2026-12-10&day=${day}" data-day-link="${day}"
            data-testid="snowfall-day">${day}</a></th>`,
  ).join('');
  document.body.insertAdjacentHTML(
    'beforeend',
    `<table><tr>${headings}</tr></table>
     <ul><li data-storm-wash-key data-testid="wash-key" hidden>Air at 1,500 m</li></ul>
     <div data-storm-timeline data-timeline-url="/hours.json?run=2026-12-10"
          data-string-play="Play" data-string-pause="Pause"
          data-string-hour="${STRINGS.hour}" data-string-since="${STRINGS.since}"
          data-string-whole-day="${STRINGS.wholeDay}"
          data-string-unavailable="${STRINGS.unavailable}"
          data-string-past="${PAST_NOTE}">
       <button type="button" aria-label="Play" title="Play" data-action="storm-timeline-play">
         <span data-storm-timeline-glyph="play"><svg></svg></span>
         <span data-storm-timeline-glyph="pause" hidden><svg></svg></span>
       </button>
       <input type="range" min="0" max="${LAST}" step="1" value="47" data-storm-timeline-range>
       <output data-storm-timeline-label>Fri 11 Dec, whole day</output>
       <span aria-live="polite" data-storm-timeline-status></span>
     </div>
     <script id="storm-timeline-bands" type="application/json">${JSON.stringify(SCALE)}</script>
     <script id="storm-timeline-days" type="application/json">${JSON.stringify(LABELS)}</script>`,
  );
}

/** @returns {HTMLButtonElement} */
const button = () => document.querySelector('[data-action="storm-timeline-play"]');
/** @param {string} name @returns {HTMLElement} the play or pause glyph */
const glyph = (name) => button().querySelector(`[data-storm-timeline-glyph="${name}"]`);
/** @returns {string} what the button says it does: its name and which glyph shows */
const shows = () => {
  const name = button().getAttribute('aria-label');
  expect(button().getAttribute('title')).toBe(name);
  expect(glyph('play').hidden).toBe(name !== 'Play');
  expect(glyph('pause').hidden).toBe(name !== 'Pause');
  expect(button().hasAttribute('data-playing')).toBe(name === 'Pause');
  return name;
};
/** @returns {HTMLInputElement} */
const range = () => document.querySelector('[data-storm-timeline-range]');
const label = () => document.querySelector('[data-storm-timeline-label]').textContent;
const status = () => document.querySelector('[data-storm-timeline-status]').textContent;
/** @returns {HTMLElement} */
const washKey = () => document.querySelector('[data-storm-wash-key]');
/** @returns {Array<any>} the wash's feature properties */
const washDrawn = () => self.pwaStormMap.sources['storm-wash'].data.features.map((f) => f.properties);
/** @param {string} day */
const tab = (day) => document.querySelector(`[data-testid="day-tab"][data-day-link="${day}"]`);
const current = () => document.querySelector('[aria-current="date"]').getAttribute('data-day-link');
const shaded = () =>
  Array.from(document.querySelectorAll('[data-day-cell][data-shown]')).map((cell) =>
    cell.getAttribute('data-day-cell'),
  );
const visibleWind = () =>
  Array.from(document.querySelectorAll('[data-testid="map-wind"]'))
    .filter((each) => !each.hasAttribute('hidden'))
    .map((each) => each.getAttribute('data-map-day'));

/** Let the fetch's promises settle. */
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

/** @param {Element} element */
function click(element) {
  return element.dispatchEvent(
    new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }),
  );
}

describe('storm_timeline', () => {
  let map;
  let frames;
  let controller;
  let fetchMock;

  /** Run the waiting animation frames at `now` ms. */
  const tick = (now) => {
    for (const callback of frames.splice(0)) callback(now);
  };

  beforeEach(async () => {
    window.history.replaceState(null, '', '/?run=2026-12-10&day=2026-12-11');
    render();
    self.maplibregl = fakeMaplibre().ns;
    map = self.pwaStormMapCore.init(document);
    map.fire('style.load');
    vi.resetModules();
    await import('../../static/js/storm_days.js');
    frames = [];
    vi.stubGlobal('requestAnimationFrame', (callback) => frames.push(callback));
    vi.stubGlobal('cancelAnimationFrame', vi.fn());
    fetchMock = vi.fn(async () => ({ ok: true, status: 200, json: async () => HOURS }));
    vi.stubGlobal('fetch', fetchMock);
    controller = timeline.init(document);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete self.maplibregl;
    document.body.innerHTML = '';
  });

  it('opens in daily mode, fetching nothing', () => {
    expect(controller.state()).toEqual({
      mode: 'daily',
      index: 47,
      playing: false,
      failed: false,
      offAxis: false,
    });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
    expect(label()).toBe('Fri 11 Dec, whole day');
  });

  it('switches to hours on the first Play, from the shown day', async () => {
    click(button());
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/hours.json?run=2026-12-10');
    expect(controller.state()).toMatchObject({ mode: 'hourly', index: 24, playing: true });
    expect(self.pwaStormMapCore.isHourly(map)).toBe(true);
    expect(map.getLayoutProperty('storm-dots', 'visibility')).toBe('none');
    expect(shows()).toBe('Pause');
    expect(label()).toBe('Fri 11 Dec, 00:00 UTC');
  });

  it('advances one hour per tick', async () => {
    click(button());
    await flush();
    tick(0);
    expect(controller.state().index).toBe(24);
    tick(timeline.HOUR_MS - 1);
    expect(controller.state().index).toBe(24);
    tick(timeline.HOUR_MS);
    expect(controller.state().index).toBe(25);
    tick(2 * timeline.HOUR_MS);
    expect(controller.state().index).toBe(26);
    expect(range().value).toBe('26');
    expect(label()).toBe('Fri 11 Dec, 02:00 UTC');
  });

  it('stops on the last hour, and plays again from the first', async () => {
    await controller.scrub(LAST - 1);
    click(button());
    await flush();
    tick(0);
    tick(timeline.HOUR_MS);
    expect(controller.state()).toMatchObject({ index: LAST, playing: false });
    expect(frames).toHaveLength(0);
    expect(shows()).toBe('Play');
    expect(status()).toBe('Sat 12 Dec, 23:00 UTC');
    click(button());
    await flush();
    expect(controller.state()).toMatchObject({ index: 0, playing: true });
  });

  it('pauses where it is', async () => {
    click(button());
    await flush();
    tick(0);
    tick(timeline.HOUR_MS);
    click(button());
    expect(controller.state()).toMatchObject({ index: 25, playing: false });
    expect(shows()).toBe('Play');
    expect(self.cancelAnimationFrame).toHaveBeenCalled();
    tick(5 * timeline.HOUR_MS);
    expect(controller.state().index).toBe(25);
    expect(status()).toBe('Fri 11 Dec, 01:00 UTC');
  });

  it('sets the hour from scrub(), fetching once', async () => {
    await controller.scrub(40);
    await controller.scrub(41);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(controller.state()).toMatchObject({ mode: 'hourly', index: 41 });
    expect(label()).toBe('Fri 11 Dec, 17:00 UTC');
    expect(range().getAttribute('aria-valuetext')).toBe('Fri 11 Dec, 17:00 UTC');
    const features = map.sources['storm-dots-hour'].data.features;
    expect(features.map((f) => f.properties)).toEqual([
      { band: 'snow-1', cm: 3, rain: false },
      { band: 'snow-1', cm: 4.1, rain: false },
    ]);
  });

  it('snaps a drag to the middle of the day it is in, fetching nothing', () => {
    range().value = '53'; // Sat 05:00
    range().dispatchEvent(new Event('input'));
    expect(range().value).toBe('60');
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 60 });
    expect(label()).toBe('Sat 12 Dec, whole day');
    expect(current()).toBe('2026-12-12');
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('steps a day for each arrow key, and to the ends with Home and End', () => {
    /** @param {string} key */
    const press = (key) =>
      range().dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
    range().value = '36'; // Fri, mid-day
    press('ArrowRight');
    expect(range().value).toBe('60');
    expect(current()).toBe('2026-12-12');
    press('ArrowRight'); // Sat is the last day: it stays
    expect(range().value).toBe('60');
    press('ArrowLeft');
    expect(range().value).toBe('36');
    expect(current()).toBe('2026-12-11');
    press('Home');
    expect(range().value).toBe('12');
    expect(current()).toBe('2026-12-10');
    press('ArrowLeft'); // stays on the first day
    expect(range().value).toBe('12');
    press('End');
    expect(range().value).toBe('60');
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 60 });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('leaves the hours when a drag snaps, after Play', async () => {
    await controller.scrub(30);
    expect(self.pwaStormMapCore.isHourly(map)).toBe(true);
    range().value = '3';
    range().dispatchEvent(new Event('input'));
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 12, playing: false });
    expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
    expect(label()).toBe('Thu 10 Dec, whole day');
    expect(washKey().hidden).toBe(true);
    expect(current()).toBe('2026-12-10');
  });

  it('shows the latest front snapshot at or before the hour, none before the first', async () => {
    await controller.scrub(5);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], '']);
    await controller.scrub(6);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], SNAPSHOTS[0]]);
    await controller.scrub(40);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], SNAPSHOTS[1]]);
  });

  it("clears a front at a later snapshot the detector found empty", async () => {
    // The detector ended snapshots every 6 h; only 06:00 and next day's 12:00 found fronts.
    const cadence = TIMES.filter((at, n) => n >= 6 && n % 6 === 0);
    fetchMock.mockImplementation(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ ...HOURS, snapshots: cadence }),
    }));
    await controller.scrub(6);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], SNAPSHOTS[0]]);
    await controller.scrub(13);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], TIMES[12]]);
    expect(map.filters['storm-front']).not.toEqual(['==', ['get', 'at'], SNAPSHOTS[0]]);
    await controller.scrub(40);
    expect(map.filters['storm-front']).toEqual(['==', ['get', 'at'], SNAPSHOTS[1]]);
  });

  it('drops a scrub still waiting on the hours once the reader picks a day', async () => {
    let answer;
    fetchMock.mockImplementation(
      () => new Promise((resolve) => (answer = () => resolve({ ok: true, status: 200, json: async () => HOURS }))),
    );
    const waiting = controller.scrub(30);
    click(tab('2026-12-12'));
    answer();
    await waiting;
    await flush();
    await flush();
    expect(current()).toBe('2026-12-12');
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(controller.state().mode).toBe('daily');
  });

  it('shows the next day once when the hour crosses midnight', async () => {
    const real = self.pwaStormDays;
    const show = vi.fn(real.show);
    self.pwaStormDays = { SHOWN_EVENT: real.SHOWN_EVENT, show };
    await controller.scrub(46);
    expect(show).not.toHaveBeenCalled();
    click(button());
    await flush();
    tick(0);
    tick(timeline.HOUR_MS); // 47
    tick(2 * timeline.HOUR_MS); // 48: Sat 00:00
    tick(3 * timeline.HOUR_MS); // 49
    expect(show).toHaveBeenCalledTimes(1);
    expect(show).toHaveBeenCalledWith('2026-12-12', { replace: true });
    expect(current()).toBe('2026-12-12');
    expect(visibleWind()).toEqual(['2026-12-12']);
    expect(shaded()).toEqual(['2026-12-12']);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(controller.state()).toMatchObject({ index: 49, playing: true });
  });

  it('shows a tapped day whole in hourly mode, the cursor mid-day', async () => {
    await controller.scrub(5); // Thu, so the page shows Thu
    expect(current()).toBe('2026-12-10');
    click(tab('2026-12-12'));
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 60, playing: false });
    expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
    expect(label()).toBe('Sat 12 Dec, whole day');
    expect(current()).toBe('2026-12-12');
    expect(visibleWind()).toEqual(['2026-12-12']);
    expect(shaded()).toEqual(['2026-12-12']);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-12');
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
  });

  it("shows a snowfall table heading's day whole", async () => {
    await controller.scrub(5);
    click(document.querySelector('[data-testid="snowfall-day"][data-day-link="2026-12-11"]'));
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 36 });
    expect(label()).toBe('Fri 11 Dec, whole day');
    expect(current()).toBe('2026-12-11');
    expect(shaded()).toEqual(['2026-12-11']);
    expect(window.location.search).toBe('?run=2026-12-10&day=2026-12-11');
  });

  it('goes back to the previous day, whole', async () => {
    await controller.scrub(30);
    click(tab('2026-12-12'));
    window.dispatchEvent(new PopStateEvent('popstate', { state: { stormDay: '2026-12-11' } }));
    expect(controller.state().index).toBe(36);
    expect(label()).toBe('Fri 11 Dec, whole day');
    expect(current()).toBe('2026-12-11');
    expect(visibleWind()).toEqual(['2026-12-11']);
    expect(shaded()).toEqual(['2026-12-11']);
  });

  it('pauses on a day jump', async () => {
    click(button());
    await flush();
    click(tab('2026-12-10'));
    expect(controller.state()).toMatchObject({ index: 12, playing: false, mode: 'daily' });
  });

  it('keeps daily mode on a day tab before first use, the label whole day', () => {
    click(tab('2026-12-12'));
    expect(controller.state()).toMatchObject({ mode: 'daily', index: 60 });
    expect(range().value).toBe('60');
    expect(label()).toBe('Sat 12 Dec, whole day');
    expect(fetchMock).not.toHaveBeenCalled();
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
  });

  it('pauses when the tab is hidden', async () => {
    click(button());
    await flush();
    Object.defineProperty(document, 'visibilityState', { configurable: true, get: () => 'hidden' });
    document.dispatchEvent(new Event('visibilitychange'));
    expect(controller.state().playing).toBe(false);
    delete document.visibilityState;
  });

  it('labels the first day "since 00:00 UTC"', async () => {
    await controller.scrub(5);
    expect(label()).toBe('Thu 10 Dec, 05:00 UTC, since 00:00 UTC');
    await controller.scrub(24);
    expect(label()).toBe('Fri 11 Dec, 00:00 UTC');
  });

  it('disables the controls on a 404 and leaves the day tabs working', async () => {
    fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    click(button());
    await flush();
    expect(controller.state()).toMatchObject({ mode: 'daily', failed: true, playing: false });
    expect(button().disabled).toBe(true);
    expect(range().disabled).toBe(true);
    expect(label()).toBe('Hours not available');
    expect(frames).toHaveLength(0);
    click(tab('2026-12-12'));
    expect(current()).toBe('2026-12-12');
    expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
    expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
  });

  it('disables the controls when the fetch fails', async () => {
    fetchMock.mockImplementation(async () => {
      throw new TypeError('offline');
    });
    await controller.scrub(10);
    expect(controller.state().failed).toBe(true);
    expect(button().disabled).toBe(true);
    await controller.play();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('dispatches the hour event with its index and ISO hour', async () => {
    const heard = [];
    const listener = (event) => heard.push(event.detail);
    document.addEventListener(timeline.HOUR_EVENT, listener);
    await controller.scrub(30);
    click(tab('2026-12-12'));
    document.removeEventListener(timeline.HOUR_EVENT, listener);
    expect(timeline.HOUR_EVENT).toBe('storm-timeline:hour');
    // A day pick goes back to daily mode, which dispatches nothing.
    expect(heard).toEqual([{ index: 30, hour: TIMES[30] }]);
  });

  it('dispatches no hour event on a day change in daily mode', () => {
    const heard = [];
    const listener = (event) => heard.push(event.detail);
    document.addEventListener(timeline.HOUR_EVENT, listener);
    click(tab('2026-12-12'));
    document.removeEventListener(timeline.HOUR_EVENT, listener);
    expect(controller.state().mode).toBe('daily');
    expect(heard).toEqual([]);
  });

  it("hands each hour's wash to the map", async () => {
    await controller.scrub(5);
    expect(washDrawn()).toEqual([]);
    await controller.scrub(10);
    expect(washDrawn()).toEqual([{ sign: 1, strength: 1 }]);
    await controller.scrub(40);
    expect(washDrawn()).toEqual([
      { sign: 1, strength: 1 },
      { sign: -1, strength: 0.5 },
    ]);
    expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('visible');
  });

  it('shows the wash key only once the hours are in', async () => {
    expect(washKey().hidden).toBe(true);
    await controller.scrub(30);
    expect(washKey().hidden).toBe(false);
  });

  it('keeps the wash key hidden after a failed fetch', async () => {
    fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    await controller.scrub(30);
    expect(controller.state().failed).toBe(true);
    expect(washKey().hidden).toBe(true);
    expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('none');
  });

  describe('a past day (SNOW-1698)', () => {
    it('disables Play and the scrubber with the not-kept note', () => {
      click(tab(PAST));
      expect(current()).toBe(PAST);
      expect(controller.state()).toMatchObject({ mode: 'daily', offAxis: true, playing: false });
      expect(button().disabled).toBe(true);
      expect(range().disabled).toBe(true);
      expect(label()).toBe(PAST_NOTE);
      expect(status()).toBe(PAST_NOTE);
      expect(controller.state().failed).toBe(false);
    });

    it('leaves hourly mode: the map shows the past day whole', async () => {
      click(button());
      await flush();
      tick(0);
      expect(self.pwaStormMapCore.isHourly(map)).toBe(true);
      click(tab(PAST));
      expect(controller.state()).toMatchObject({ mode: 'daily', offAxis: true, playing: false });
      expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], PAST]);
      expect(self.cancelAnimationFrame).toHaveBeenCalled();
      tick(5 * timeline.HOUR_MS);
      expect(controller.state().playing).toBe(false);
      expect(current()).toBe(PAST);
    });

    it('keeps the past day when a Play or scrub was waiting on the hours', async () => {
      const answers = [];
      fetchMock.mockImplementation(
        () =>
          new Promise((resolve) =>
            answers.push(() => resolve({ ok: true, status: 200, json: async () => HOURS })),
          ),
      );
      click(button());
      range().value = '30';
      range().dispatchEvent(new Event('input'));
      click(tab(PAST));
      answers.forEach((answer) => answer());
      await flush();
      await flush();
      expect(current()).toBe(PAST);
      expect(controller.state()).toMatchObject({ mode: 'daily', playing: false, offAxis: true });
      expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
      expect(label()).toBe(PAST_NOTE);
    });

    it('refuses Play and a scrub while on a past day', async () => {
      click(tab(PAST));
      await controller.play();
      await controller.scrub(30);
      expect(fetchMock).not.toHaveBeenCalled();
      expect(controller.state()).toMatchObject({ mode: 'daily', playing: false });
    });

    it('turns back on for a run day, daily until the next scrub', async () => {
      await controller.scrub(30);
      click(tab(PAST));
      click(tab('2026-12-12'));
      expect(controller.state()).toMatchObject({ mode: 'daily', offAxis: false, index: 60 });
      expect(button().disabled).toBe(false);
      expect(range().disabled).toBe(false);
      expect(label()).toBe('Sat 12 Dec, whole day');
      expect(self.pwaStormMapCore.isHourly(map)).toBe(false);
      expect(map.filters['storm-dots']).toEqual(['==', ['get', 'day'], '2026-12-12']);
      await controller.scrub(40);
      expect(controller.state().mode).toBe('hourly');
      expect(self.pwaStormMapCore.isHourly(map)).toBe(true);
    });

    it('stays off for the failure after a 404, back on a run day', async () => {
      fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
      click(button());
      await flush();
      click(tab(PAST));
      expect(label()).toBe(PAST_NOTE);
      click(tab('2026-12-11'));
      expect(controller.state()).toMatchObject({ failed: true, offAxis: false });
      expect(button().disabled).toBe(true);
      expect(range().disabled).toBe(true);
      expect(label()).toBe('Hours not available');
    });

    it('keeps the past note when a fetch fails while on a past day', async () => {
      let fail;
      fetchMock.mockImplementation(
        () => new Promise((resolve) => (fail = () => resolve({ ok: false, status: 404 }))),
      );
      click(button());
      click(tab(PAST));
      fail();
      await flush();
      await flush();
      expect(controller.state()).toMatchObject({ failed: true, offAxis: true });
      expect(label()).toBe(PAST_NOTE);
    });

    it('starts off when the page opens on a past day', () => {
      document.querySelector('[data-storm-timeline]').setAttribute('data-timeline-past', '');
      const opened = timeline.init(document);
      expect(opened.state()).toMatchObject({ mode: 'daily', offAxis: true, failed: false });
      expect(button().disabled).toBe(true);
      expect(range().disabled).toBe(true);
      expect(label()).toBe(PAST_NOTE);
    });

    it('never plays into a past day', async () => {
      const shown = [];
      document
        .querySelector('[data-storm-map]')
        .addEventListener(self.pwaStormMapCore.DAY_EVENT, (event) => shown.push(event.detail.day));
      await controller.scrub(0);
      click(button());
      await flush();
      for (let n = 0; n <= LAST + 2; n += 1) tick(n * timeline.HOUR_MS);
      expect(controller.state()).toMatchObject({ index: LAST, playing: false });
      expect(shown).not.toContain(PAST);
      expect(current()).toBe('2026-12-12');
      await controller.scrub(-5);
      expect(controller.state().index).toBe(0);
      expect(current()).not.toBe(PAST);
    });
  });

  describe('with reduced motion', () => {
    let query;

    beforeEach(() => {
      query = { matches: true, listeners: [], addEventListener: (_n, fn) => query.listeners.push(fn) };
      vi.stubGlobal('matchMedia', () => query);
    });

    it('offers no Play, and the scrubber still works', async () => {
      controller = timeline.init(document);
      expect(button().hidden).toBe(true);
      await controller.play();
      expect(controller.state().playing).toBe(false);
      expect(frames).toHaveLength(0);
      await controller.scrub(30);
      expect(controller.state()).toMatchObject({ mode: 'hourly', index: 30 });
    });

    it('leaves the wash alone on Play, and a scrub updates it', async () => {
      controller = timeline.init(document);
      await controller.play();
      expect(washDrawn()).toEqual([]);
      expect(map.getLayoutProperty('storm-wash', 'visibility')).toBe('none');
      await controller.scrub(10);
      expect(washDrawn()).toEqual([{ sign: 1, strength: 1 }]);
      tick(10 * timeline.HOUR_MS);
      expect(frames).toHaveLength(0);
      expect(washDrawn()).toEqual([{ sign: 1, strength: 1 }]);
      await controller.scrub(40);
      expect(washDrawn()).toHaveLength(2);
    });

    it('cancels the loop when it is turned on mid-play', async () => {
      query.matches = false;
      controller = timeline.init(document);
      expect(button().hidden).toBe(false);
      await controller.play();
      expect(controller.state().playing).toBe(true);
      query.matches = true;
      query.listeners.forEach((fn) => fn());
      expect(controller.state().playing).toBe(false);
      expect(button().hidden).toBe(true);
      expect(self.cancelAnimationFrame).toHaveBeenCalled();
    });
  });
});

describe('storm_timeline helpers', () => {
  it('rounds cm to tenths as Python round(cm, 1) does for the daily dots', () => {
    // Python: round(0.25, 1) == 0.2, round(0.75, 1) == 0.8, round(0.35, 1) == 0.3.
    const cases = [[25, 0.2], [75, 0.8], [125, 1.2], [5, 0.1], [15, 0.1], [35, 0.3], [449, 4.5], [995, 9.9], [0, 0]];
    for (const [hundredths, cm] of cases) {
      expect(timeline.tenthsLikePython(hundredths)).toBe(cm);
    }
  });

  it('finds the latest snapshot at or before an hour', () => {
    expect(timeline.latestSnapshotAt(SNAPSHOTS, '2026-12-10T05:00:00+00:00')).toBeNull();
    expect(timeline.latestSnapshotAt(SNAPSHOTS, '2026-12-10T06:00:00+00:00')).toBe(SNAPSHOTS[0]);
    expect(timeline.latestSnapshotAt(SNAPSHOTS, '2026-12-11T11:00:00+00:00')).toBe(SNAPSHOTS[0]);
    expect(timeline.latestSnapshotAt(SNAPSHOTS, '2026-12-12T23:00:00+00:00')).toBe(SNAPSHOTS[1]);
    expect(timeline.latestSnapshotAt([], '2026-12-12T23:00:00+00:00')).toBeNull();
  });

  it("reads the fronts' snapshot times once each, earliest first", () => {
    const fronts = {
      features: [front('2026-12-11', SNAPSHOTS[1]), front('2026-12-10', SNAPSHOTS[0]), front('2026-12-11', SNAPSHOTS[1])],
    };
    expect(timeline.snapshotTimes(fronts)).toEqual(SNAPSHOTS);
    expect(timeline.snapshotTimes(null)).toEqual([]);
  });

  it('labels the first day since 00:00 UTC and later days by the hour', () => {
    expect(timeline.rollingLabel(STRINGS, LABELS, TIMES[23], 23)).toBe(
      'Thu 10 Dec, 23:00 UTC, since 00:00 UTC',
    );
    expect(timeline.rollingLabel(STRINGS, LABELS, TIMES[38], 38)).toBe('Fri 11 Dec, 14:00 UTC');
  });

  it('colours by the bands map_layers.band_for gives', () => {
    const band = (hundredths) => timeline.bandFor(hundredths, SCALE);
    expect([99, 100, 499, 500, 999, 1000, 1999, 2000, 2999, 3000, 9000].map(band)).toEqual([
      'snow-dry',
      'snow-1',
      'snow-1',
      'snow-2',
      'snow-2',
      'snow-3',
      'snow-3',
      'snow-4',
      'snow-4',
      'snow-5',
      'snow-5',
    ]);
  });

  it('sorts the hour snowier last, equal ones in payload order', () => {
    const payload = {
      points: [[1, 1], [2, 2], [3, 3]],
      snow: [[500], [120], [500]],
    };
    const features = timeline.hourFeatures(payload, 0, SCALE).features;
    expect(features.map((f) => f.geometry.coordinates)).toEqual([[2, 2], [1, 1], [3, 3]]);
    expect(features.map((f) => f.properties)).toEqual([
      { band: 'snow-1', cm: 1.2, rain: false },
      { band: 'snow-2', cm: 5, rain: false },
      { band: 'snow-2', cm: 5, rain: false },
    ]);
  });

  it("keeps each point's rain through the snow sort", () => {
    // The snowiest point comes first in the payload and draws last.
    const payload = {
      points: [[1, 1], [2, 2], [3, 3]],
      snow: [[900, 900], [100, 0], [0, 0]],
      rain: ['01', '10', '00'],
    };
    const at = (hour) =>
      timeline.hourFeatures(payload, hour, SCALE).features.map((f) => [
        f.geometry.coordinates[0],
        f.properties.rain,
      ]);
    expect(at(0)).toEqual([[3, false], [2, true], [1, false]]);
    expect(at(1)).toEqual([[2, false], [3, false], [1, true]]);
  });

  it('draws no rain from a payload without it', () => {
    const payload = { points: [[1, 1]], snow: [[0]] };
    expect(timeline.hourFeatures(payload, 0, SCALE).features[0].properties.rain).toBe(false);
  });

  it('washes each point by its sign, from half the threshold to all of it', () => {
    const payload = {
      points: [[1, 1], [2, 2], [3, 3], [4, 4], [5, 5], [6, 6]],
      warming: [[8], [9], [12], [-16], [40], [-4]],
      delta_tenths: 16,
    };
    const { type, features } = timeline.washFeatures(payload, 0);
    expect(type).toBe('FeatureCollection');
    expect(features.map((f) => f.geometry.coordinates)).toEqual([[2, 2], [3, 3], [4, 4], [5, 5]]);
    expect(features.map((f) => f.properties)).toEqual([
      { sign: 1, strength: 0.13 },
      { sign: 1, strength: 0.5 },
      { sign: -1, strength: 1 },
      { sign: 1, strength: 1 },
    ]);
    expect(timeline.WASH_START).toBe(0.5);
  });

  it('washes nothing without warming, a threshold or a value', () => {
    const points = [[1, 1]];
    expect(timeline.washFeatures({ points }, 0).features).toEqual([]);
    expect(timeline.washFeatures({ points, warming: [[30]], delta_tenths: 0 }, 0).features).toEqual([]);
    expect(timeline.washFeatures({ points, warming: [[30]], delta_tenths: 16 }, 3).features).toEqual([]);
    expect(timeline.washFeatures({ points, warming: [], delta_tenths: 16 }, 0).features).toEqual([]);
  });

  it('fills placeholders by name and leaves unknown ones', () => {
    expect(timeline.interpolate('%(hour)s on %(day)s %(x)s', { day: 'Fri', hour: '06:00' })).toBe(
      '06:00 on Fri %(x)s',
    );
  });

  it('has no timeline to wire on a page without one', () => {
    document.body.innerHTML = '';
    expect(timeline.init(document)).toBeNull();
  });
});
