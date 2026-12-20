/*
 * tests/js/test_storm_point.js — tap a weather-map dot to see that point's
 * weather (static/js/storm_point.js, SNOW-1709), run in jsdom against the
 * markup templates/weather_site/_weather_map.html and _point_sheet.html
 * render, with storm_map.js on the MapLibre stub and fetch stubbed.
 *
 *   - compass, noonOf and rowValues: the 16 points, the formats, a
 *     missing value null;
 *   - a hand over either dots layer, and back off it;
 *   - a tap on a dot opens the sheet, fetches point.json once per point,
 *     and fills the heading and rows for 12:00 UTC of the shown day; after
 *     HOUR_EVENT, for that hour, the sheet still open and the dot still
 *     selected; a picked day goes back to its noon;
 *   - a row with no value for the time is hidden: a missing series, a past
 *     day's hours, a failed fetch;
 *   - an empty point URL opens with Location and Snowfall only and fetches
 *     nothing;
 *   - the × and a tap on empty map close it, restoring every dot; a tap on
 *     another dot moves the selection; a tap off a dot's exact place snaps
 *     to it;
 *   - on a phone it opens at full, a press on the handle steps to peek,
 *     and a drag down from peek closes it.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/explorer_core.js';
import '../../static/js/storm_map.js';
import '../../static/js/i18n_strings.js';
import '../../static/js/sheet_detents_core.js';
import '../../static/js/storm_point.js';
import { fakeMaplibre, renderStormMap } from './helpers/storm_map_stub.js';

const api = window.pwaStormPoint;
const core = self.pwaStormMapCore;
const PAST = '2026-12-09';
const DAYS = ['2026-12-10', '2026-12-11', '2026-12-12'];
const A = [8, 46.5];
const B = [9.25, 46.75];

/** Every hour of the three forecast days, as the payloads write them. */
const TIMES = Array.from({ length: DAYS.length * 24 }, (_, n) =>
  new Date(Date.UTC(2026, 11, 10, n)).toISOString().replace('.000Z', '+00:00'),
);
/** 15:00 UTC on 11 Dec. */
const HOUR = 24 + 15;

/** A dot of the day's layer. */
function dot(day, coords, cm, band = 'snow-3') {
  return { type: 'Feature', geometry: { type: 'Point', coordinates: coords }, properties: { day, band, cm } };
}

const LAYERS = {
  // The page's compact dots (SNOW-1711): A and B once, two rows a day.
  dots: {
    points: [A, B],
    days: Object.fromEntries(
      [PAST, ...DAYS].map((day, n) => [day, [[0, 10 + n, 'snow-3', 0], [1, 0.4, 'snow-dry', 0]]]),
    ),
  },
  bounds: [[7.5, 46.1], [10.2, 47.2]],
  past: [PAST],
};

/** Point A's payload: a WNW wind, −6 °C and 1,450 m at noon on the 11th. */
function payloadA() {
  const at = (noon, other) => TIMES.map((_, n) => (n === 24 + 12 ? noon : other));
  return {
    lon: A[0],
    lat: A[1],
    elevation_m: 2140,
    times: TIMES,
    temperature_c: at(-6.2, -9),
    freezing_level_m: at(1450, 900),
    wind_kmh: at(28.4, 40),
    wind_from_deg: at(292.5, 180),
  };
}

/** Point B's: no temperature at all, and no wind at 15:00 on the 11th. */
function payloadB() {
  const base = payloadA();
  return {
    ...base,
    lon: B[0],
    lat: B[1],
    elevation_m: 1980,
    temperature_c: null,
    wind_kmh: TIMES.map((_, n) => (n === HOUR ? null : 20)),
  };
}

const ROW_LABELS = [
  ['location', 'Location'],
  ['elevation', 'Elevation'],
  ['snowfall', 'Snowfall'],
  ['wind', 'Wind @ 3,000 m'],
  ['temperature', 'Temperature'],
  ['freezing', 'Freezing level'],
];

/** The sheet as _weather_map.html renders it, closed, inside the map root. */
function sheetMarkup() {
  const rows = ROW_LABELS.map(
    ([key, label]) => `<div class="contents" data-storm-point-row="${key}" hidden>
       <dt>${label}</dt><dd data-storm-point-value></dd></div>`,
  ).join('');
  const days = [PAST, ...DAYS]
    .map((day) => `<span data-string="day-${day}">${new Date(day).toUTCString().slice(0, 3)} ${Number(day.slice(8))} Dec</span>`)
    .join('');
  return `<div id="storm-point-sheet" hidden data-overlay data-detents="peek,full" data-detent-initial="full">
      <button type="button" data-sheet-handle aria-label="Resize panel"></button>
      <div data-storm-point-heading><span id="storm-point-title"></span>
        <button type="button" data-action="storm-point-close" aria-label="Close point"></button></div>
      <dl>${rows}</dl>
      <template id="storm-point-strings">
        <span data-string="hour">%(day)s, %(hour)s UTC</span>
        <span data-string="wind">%(direction)s %(kmh)s km/h</span>
        <span data-string="compass-13">WNW</span>
        ${days}
      </template>
    </div>`;
}

/** @param {string} pointUrl */
function render(pointUrl = '/point.json?run=2026-12-10') {
  renderStormMap(document, { days: [PAST, ...DAYS], shown: '2026-12-11', past: [PAST], layers: LAYERS });
  const root = document.querySelector('[data-storm-map]');
  root.setAttribute('data-point-url', pointUrl);
  root.insertAdjacentHTML('beforeend', sheetMarkup());
}

const sheet = () => document.getElementById('storm-point-sheet');
const title = () => document.getElementById('storm-point-title').textContent;
/** @returns {Object<string, string>} Each shown row's value, in order. */
function shownRows() {
  const out = {};
  for (const row of sheet().querySelectorAll('[data-storm-point-row]')) {
    if (!row.hidden) out[row.getAttribute('data-storm-point-row')] = row.querySelector('dd').textContent;
  }
  return out;
}

/** Let the fetches' promises settle. */
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

describe('storm_point', () => {
  let map;
  let fetchMock;

  /** Tap the map: on a dot of `layer` at `coords`, or on nothing. */
  function tap(coords, layer = 'storm-dots', properties = {}) {
    map.rendered = coords
      ? [{ layer: { id: layer }, geometry: { type: 'Point', coordinates: coords }, properties }]
      : [];
    map.fire('click', { point: { x: 1, y: 1 } });
  }

  /** @param {number} index */
  function hourEvent(index) {
    document.dispatchEvent(
      new CustomEvent('storm-timeline:hour', { detail: { index, hour: TIMES[index] } }),
    );
  }

  beforeEach(() => {
    document.documentElement.lang = 'en';
    window.matchMedia = () => ({ matches: true }); // a desktop
    self.maplibregl = fakeMaplibre().ns;
    fetchMock = vi.fn(async (url) => ({
      ok: true,
      status: 200,
      json: async () => (url.includes('lon=8&') ? payloadA() : payloadB()),
    }));
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  /** Draw the map and wire the sheet. */
  function start(pointUrl) {
    render(pointUrl);
    map = core.init(document);
    map.fire('style.load');
    return api.init(document);
  }

  describe('the pure parts', () => {
    it('names the sixteen compass points, wind from', () => {
      expect([0, 11, 12, 292.5, 315, 340, 360, -22.5].map(api.compass)).toEqual([
        0, 0, 1, 13, 14, 15, 0, 15,
      ]);
    });

    it('rests on noon of a day', () => {
      expect(api.noonOf('2026-12-11')).toBe('2026-12-11T12:00:00+00:00');
    });

    it('formats every row, and null for what is missing', () => {
      const facts = { coords: [-1.5, 46.5], cm: 0.4, payload: null, hour: TIMES[0] };
      expect(api.rowValues(api.FALLBACK, facts, 'en')).toEqual({
        location: '46.50° N, 1.50° W',
        elevation: null,
        snowfall: '0.4 cm / 24 h',
        wind: null,
        temperature: null,
        freezing: null,
      });
    });
  });

  it('shows a hand over either dots layer, and not off them', () => {
    start();
    for (const layer of ['storm-dots', 'storm-dots-hour']) {
      map.fire(`mouseenter:${layer}`);
      expect(map.getCanvas().style.cursor).toBe('pointer');
      map.fire(`mouseleave:${layer}`);
      expect(map.getCanvas().style.cursor).toBe('');
    }
  });

  it('opens on a tap, fetches once and fills the rows for noon of the shown day', async () => {
    start();
    expect(sheet().hidden).toBe(true);
    tap(A);
    expect(sheet().hidden).toBe(false);
    expect(api.point()).toEqual(A);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock.mock.calls[0][0]).toBe('/point.json?run=2026-12-10&lon=8&lat=46.5');
    await flush();
    expect(title()).toBe('Fri 11 Dec, 12:00 UTC');
    const rows = shownRows();
    expect(Object.keys(rows)).toEqual(ROW_LABELS.map(([key]) => key));
    expect(rows).toEqual({
      location: '46.50° N, 8.00° E',
      elevation: '2,140 m',
      snowfall: '12 cm / 24 h',
      wind: 'WNW 28 km/h',
      temperature: '\u22126 °C',
      freezing: '1,450 m',
    });
    tap(A);
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('follows the timeline hour and stays open, then a picked day noon', async () => {
    start();
    tap(A);
    await flush();
    const hourDots = {
      type: 'FeatureCollection',
      features: [dot(undefined, A, 31, 'snow-5'), dot(undefined, B, 2)],
    };
    hourEvent(HOUR);
    core.showHour(map, hourDots);
    await flush();
    expect(sheet().hidden).toBe(false);
    expect(title()).toBe('Fri 11 Dec, 15:00 UTC');
    expect(shownRows()).toMatchObject({
      snowfall: '31 cm / 24 h',
      wind: 'S 40 km/h',
      temperature: '\u22129 °C',
      freezing: '900 m',
    });
    expect(map.sources['storm-point-selected'].data.features[0].properties.band).toBe('snow-5');
    // Midnight's day change during Play leaves the hour in charge.
    document.querySelector('[data-storm-map]').dispatchEvent(
      new CustomEvent(core.DAY_EVENT, { detail: { day: '2026-12-12' } }),
    );
    expect(title()).toBe('Fri 11 Dec, 15:00 UTC');
    // The timeline leaves hourly mode in its own listener, after this one.
    const leave = () => core.leaveHours(map, '2026-12-12');
    document.addEventListener('storm-days:shown', leave);
    document.dispatchEvent(new CustomEvent('storm-days:shown', { detail: { day: '2026-12-12' } }));
    document.removeEventListener('storm-days:shown', leave);
    await flush();
    expect(title()).toBe('Sat 12 Dec, 12:00 UTC');
    expect(shownRows().snowfall).toBe('13 cm / 24 h');
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('steps day by day on a run with no hours', async () => {
    start();
    tap(A);
    await flush();
    document.querySelector('[data-storm-map]').dispatchEvent(
      new CustomEvent(core.DAY_EVENT, { detail: { day: '2026-12-12' } }),
    );
    expect(title()).toBe('Sat 12 Dec, 12:00 UTC');
  });

  it('hides a row with no value for the time', async () => {
    start();
    tap(B);
    await flush();
    let rows = shownRows();
    expect(rows.temperature).toBeUndefined();
    expect(rows.wind).toBe('WNW 20 km/h');
    expect(rows.snowfall).toBe('0.4 cm / 24 h');
    hourEvent(HOUR);
    await flush();
    expect(shownRows().wind).toBeUndefined();
    // A past day has no hours: what the dot and the point carry, no more.
    core.leaveHours(map, PAST);
    document.dispatchEvent(new CustomEvent('storm-days:shown', { detail: { day: PAST } }));
    await flush();
    rows = shownRows();
    expect(Object.keys(rows)).toEqual(['location', 'elevation', 'snowfall']);
    expect(title()).toBe('Wed 9 Dec, 12:00 UTC');
  });

  it('leaves the fetched rows hidden when the fetch fails', async () => {
    fetchMock.mockImplementation(async () => ({ ok: false, status: 404, json: async () => ({}) }));
    start();
    tap(A);
    await flush();
    expect(Object.keys(shownRows())).toEqual(['location', 'snowfall']);
    tap(A);
    await flush();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('shows only what the dot carries on an older run, fetching nothing', async () => {
    start('');
    tap(A);
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(shownRows()).toEqual({ location: '46.50° N, 8.00° E', snowfall: '12 cm / 24 h' });
  });

  it('lights the tapped dot and fades the rest, and the × restores them', () => {
    start();
    tap(A);
    expect(map.sources['storm-point-selected'].data.features[0].geometry.coordinates).toEqual(A);
    const dots = map.getLayer('storm-dots');
    expect(dots.paint['circle-stroke-opacity']).toBe(core.SELECTION_FADE);
    sheet().querySelector('[data-action="storm-point-close"]').click();
    expect(sheet().hidden).toBe(true);
    expect(api.point()).toBeNull();
    expect(map.sources['storm-point-selected'].data.features).toEqual([]);
    expect(dots.paint['circle-stroke-opacity']).toBe(1);
    expect(map.camera).toEqual([]);
  });

  it('closes on a tap on empty map', () => {
    start();
    tap(A);
    tap(null);
    expect(sheet().hidden).toBe(true);
    expect(map.getLayer('storm-dots').paint['circle-stroke-opacity']).toBe(1);
  });

  it('moves the selection to another dot, snapped to its drawn place', async () => {
    start();
    tap(A);
    tap([9.25004, 46.74997]);
    expect(sheet().hidden).toBe(false);
    expect(api.point()).toEqual(B);
    expect(map.sources['storm-point-selected'].data.features[0].geometry.coordinates).toEqual(B);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await flush();
    expect(shownRows().elevation).toBe('1,980 m');
  });

  it('closes on Escape', () => {
    start();
    tap(A);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(sheet().hidden).toBe(true);
  });

  it('stays open beside a panel on a desktop', () => {
    start();
    tap(A);
    const roundel = document.createElement('button');
    roundel.setAttribute('data-storm-panel-toggle', '');
    document.body.appendChild(roundel);
    roundel.click();
    expect(sheet().hidden).toBe(false);
  });

  it('closes from the outside, for the leader and the console', () => {
    start();
    tap(A);
    api.close();
    expect(sheet().hidden).toBe(true);
  });

  describe('on a phone', () => {
    beforeEach(() => {
      window.matchMedia = () => ({ matches: false });
    });

    /** @param {string} type @param {number} y */
    function pointer(type, y, timeStamp) {
      const event = new MouseEvent(type, { bubbles: true, clientY: y });
      Object.defineProperty(event, 'pointerId', { value: 1 });
      Object.defineProperty(event, 'timeStamp', { value: timeStamp });
      document.querySelector('[data-sheet-handle]').dispatchEvent(event);
    }

    it('closes when a panel roundel is pressed', () => {
      start();
      tap(A);
      const roundel = document.createElement('button');
      roundel.setAttribute('data-storm-panel-toggle', '');
      document.body.appendChild(roundel);
      roundel.click();
      expect(sheet().hidden).toBe(true);
    });

    it('closes an open panel when it opens', () => {
      start();
      const closeAll = vi.fn();
      self.pwaStormPanels = { closeAll };
      tap(A);
      expect(closeAll).toHaveBeenCalledWith(document, false);
      delete self.pwaStormPanels;
    });

    it('opens at full, a press steps to peek and back', () => {
      start();
      tap(A);
      expect(document.querySelector('[data-sheet-handle]').style.touchAction).toBe('none');
      expect(sheet().getAttribute('data-detent')).toBe('full');
      const handle = document.querySelector('[data-sheet-handle]');
      handle.click();
      expect(sheet().getAttribute('data-detent')).toBe('peek');
      expect(sheet().style.height).toBe('92px');
      handle.click();
      expect(sheet().getAttribute('data-detent')).toBe('full');
      expect(sheet().style.height).toBe('');
    });

    it('closes on a drag down from peek', () => {
      start();
      tap(A);
      document.querySelector('[data-sheet-handle]').click();
      let height = 92;
      sheet().getBoundingClientRect = () => ({ height });
      pointer('pointerdown', 500, 0);
      height = 10;
      pointer('pointermove', 582, 100);
      pointer('pointerup', 582, 120);
      expect(sheet().hidden).toBe(true);
      expect(sheet().hasAttribute('data-detent')).toBe(false);
    });
  });
});
