/*
 * tests/js/test_mcp_alps_week.js — the Alps' week MCP App view (SNOW-1795).
 *
 * Drives apps/mcp_server/ui/alps_week.html through tests/js/helpers/mcp_app_host.js,
 * which plays the host's side of the postMessage dialect. jsdom loads no
 * external script, so maplibregl is undefined and the view keeps its SVG map;
 * that path covers: the handshake and the opening day; one circle per row of
 * the shown day, at its projected point, in its band's colour, a ring where it
 * rains, and the view fitted to the bounds; the dot key; the snow-by-day grid;
 * a day tap; past and alert marking; the Open link; a refused or failed
 * dots call, a refused week and a week with no run; and a message from
 * anyone but the host, ignored.
 */

import { afterEach, describe, expect, it } from 'vitest';

import { loadMcpApp } from './helpers/mcp_app_host.js';

const VIEW = 'apps/mcp_server/ui/alps_week.html';
const WEATHER_URL = 'https://snowdesk.info/weather/';

// src/css/main.css's light --color-snow-* and --color-rain values.
const COLOURS = {
  'snow-dry': '#9c978d',
  'snow-1': '#93c5fd',
  'snow-2': '#60a5fa',
  'snow-3': '#2563eb',
  'snow-4': '#1e3a8a',
  'snow-5': '#7c3aed',
  rain: '#0891b2',
};

/** One band's level and amount. */
const lv = (level, amount) => ({ level, amount });

/** A day of the week, as get_alps_week returns it. */
function day(date, heading, levels, extra = {}) {
  const [north, inner, south] = levels;
  return {
    date,
    past: false,
    snow_alert: false,
    heading,
    wind_line: null,
    levels: { north, inner, south },
    ...extra,
  };
}

const NONE = lv('none', 'dry');
const WEEK = {
  run: '2027-01-01',
  opening_day: '2027-01-01',
  weather_url: WEATHER_URL,
  summary: "The Alps' week, from the 2027-01-01 forecast run: …",
  days: [
    day('2026-12-29', 'Dry and clear', [NONE, NONE, NONE], { past: true }),
    day('2026-12-30', 'Light snow in the north', [lv('light', 'up to 3 cm'), NONE, lv('light', 'up to 2 cm')], { past: true }),
    day('2026-12-31', 'Snow arrives from the west', [lv('heavy', '20–30 cm'), lv('moderate', '5–10 cm'), lv('moderate', '5–12 cm')], { past: true }),
    day(
      '2027-01-01',
      'Snow from the west: 9–30 cm in the Northern Alps',
      [lv('heavy', '9–30 cm'), lv('moderate', '5–15 cm'), lv('rain', 'rain')],
      { snow_alert: true, wind_line: 'W wind 62 km/h at 3,000 m, where it snows' },
    ),
    day(
      '2027-01-02',
      'More snow in the north, easing south',
      [lv('heavy', '20–35 cm'), lv('moderate', '5–10 cm'), lv('heavy', '20–25 cm')],
      { snow_alert: true, wind_line: 'NW wind 45 km/h at 3,000 m, where it snows' },
    ),
    day('2027-01-03', 'Showers fading', [lv('moderate', '5–8 cm'), lv('moderate', '5–7 cm'), lv('light', 'up to 4 cm')]),
    day('2027-01-04', 'Mostly dry', [lv('moderate', '5–6 cm'), lv('light', 'up to 3 cm'), NONE]),
    day('2027-01-05', 'Dry and sunny', [NONE, NONE, lv('no_data', 'no data')]),
    day('2027-01-06', 'Cloud building from the west', [lv('moderate', '5–9 cm'), lv('moderate', '5–8 cm'), lv('light', 'up to 3 cm')]),
    day(
      '2027-01-07',
      'A second storm: 20–40 cm in the Northern Alps',
      [lv('heavy', '20–40 cm'), lv('heavy', '20–30 cm'), lv('moderate', '5–15 cm')],
      { snow_alert: true, wind_line: 'SW wind 70 km/h at 3,000 m, where it snows' },
    ),
  ],
};

const DOTS = {
  run: '2027-01-01',
  points: [
    [6.2, 45.9],
    [7.4, 46.1],
    [8.6, 46.6],
    [10.9, 46.8],
    [13.5, 47.2],
  ],
  days: {
    '2026-12-31': [[0, 24.0, 'snow-4', 0]],
    '2027-01-01': [
      [4, 0.0, 'snow-dry', 0],
      [3, 0.0, 'snow-dry', 1],
      [2, 7.5, 'snow-2', 1],
      [1, 18.0, 'snow-3', 0],
      [0, 31.2, 'snow-5', 0],
    ],
    '2027-01-02': [
      [0, 3.0, 'snow-1', 0],
      [1, 22.0, 'snow-4', 0],
    ],
  },
  bounds: [
    [6.2, 45.9],
    [13.5, 47.2],
  ],
  scale: {
    dry_below: 1.0,
    dry: 'snow-dry',
    bands: [
      { high: 5, key: 'snow-1' },
      { high: 10, key: 'snow-2' },
      { high: 20, key: 'snow-3' },
      { high: 30, key: 'snow-4' },
      { high: null, key: 'snow-5' },
    ],
  },
  key: [
    { key: 'snow-1', label: '1–5' },
    { key: 'snow-2', label: '5–10' },
    { key: 'snow-3', label: '10–20' },
    { key: 'snow-4', label: '20–30' },
    { key: 'snow-5', label: '30+ cm' },
  ],
  summary: 'Map dots for the 2027-01-01 run.',
};

let app = null;

afterEach(() => {
  if (app) app.close();
  app = null;
});

/**
 * Load the view, answer the handshake, send the week and let it draw.
 *
 * @param {object} [tools] The host's tool handlers.
 * @param {object} [week] The show_alps_week result's fields.
 */
async function open(tools = { get_alps_week_dots: () => ({ structuredContent: DOTS }) }, week = { structuredContent: WEEK }) {
  app = loadMcpApp(VIEW, { tools });
  await app.settle();
  app.toolResult(week);
  await app.settle();
  return app;
}

const $ = (id) => app.document.getElementById(id);
const circles = () => [...app.document.querySelectorAll('#svg g.dots circle')];
const rings = () => [...app.document.querySelectorAll('#svg g.rings circle')];
const mercatorX = (lon) => (lon + 180) / 360;
const mercatorY = (lat) => {
  const r = (lat * Math.PI) / 180;
  return (1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2;
};

/** The world size in SVG units the view drew at. */
function worldSize() {
  const z = Number(app.document.querySelector('#svg svg').dataset.zoom);
  return 256 * 2 ** z;
}

describe('handshake and opening day', () => {
  it('initialises, then opens on the week\'s opening day and fetches its run\'s dots', async () => {
    await open();
    expect(app.requests[0].method).toBe('ui/initialize');
    expect(app.notifications.map((n) => n.method)).toContain('ui/notifications/initialized');
    expect($('title').textContent).toBe('Weather forecast, 1–7 Jan');
    expect($('heading').textContent).toBe('Fri 1 · Snow from the west: 9–30 cm in the Northern Alps');
    expect($('wind').textContent).toBe('W wind 62 km/h at 3,000 m, where it snows');
    const pressed = app.document.querySelector('.day[aria-pressed="true"]');
    expect(pressed.dataset.day).toBe('2027-01-01');
    expect(app.toolCalls).toEqual([{ name: 'get_alps_week_dots', arguments: { run: '2027-01-01' } }]);
    expect(app.errors).toEqual([]);
    // No maplibregl in jsdom: the view says it keeps the SVG.
    expect(app.warnings).toEqual(['alps week: SVG map (MapLibre did not load)']);
  });
});

describe('the SVG map', () => {
  it('draws one circle per row of the shown day, at its point, in its band\'s colour', async () => {
    await open();
    const rows = DOTS.days['2027-01-01'];
    const drawn = circles();
    expect(drawn).toHaveLength(rows.length);
    const size = worldSize();
    rows.forEach(([i, cm, band], index) => {
      const circle = drawn[index];
      const [lon, lat] = DOTS.points[i];
      expect(Number(circle.getAttribute('cx'))).toBeCloseTo(mercatorX(lon) * size, 1);
      expect(Number(circle.getAttribute('cy'))).toBeCloseTo(mercatorY(lat) * size, 1);
      expect(circle.getAttribute('fill')).toBe(COLOURS[band]);
      expect(circle.dataset.cm).toBe(String(cm));
    });
    // A dry dot is smaller, muted and unringed; a snow dot has a white ring.
    expect(Number(drawn[0].getAttribute('r'))).toBeLessThan(Number(drawn[4].getAttribute('r')));
    expect(drawn[0].getAttribute('stroke')).toBeNull();
    expect(drawn[4].getAttribute('stroke')).toBe('#ffffff');
  });

  it('rings each raining row in the rain colour', async () => {
    await open();
    const size = worldSize();
    const raining = DOTS.days['2027-01-01'].filter((row) => row[3] === 1);
    const drawn = rings();
    expect(drawn).toHaveLength(raining.length);
    raining.forEach(([i], index) => {
      const [lon, lat] = DOTS.points[i];
      expect(Number(drawn[index].getAttribute('cx'))).toBeCloseTo(mercatorX(lon) * size, 1);
      expect(Number(drawn[index].getAttribute('cy'))).toBeCloseTo(mercatorY(lat) * size, 1);
      expect(drawn[index].getAttribute('stroke')).toBe(COLOURS.rain);
      expect(drawn[index].getAttribute('fill')).toBe('none');
    });
  });

  it('fits the bounds, on OpenStreetMap tiles under a white veil', async () => {
    await open();
    const svg = app.document.querySelector('#svg svg');
    const [bx, by, bw, bh] = svg.getAttribute('viewBox').split(' ').map(Number);
    const size = worldSize();
    const [[w, s], [e, n]] = DOTS.bounds;
    expect(bx).toBeLessThanOrEqual(mercatorX(w) * size);
    expect(bx + bw).toBeGreaterThanOrEqual(mercatorX(e) * size);
    expect(by).toBeLessThanOrEqual(mercatorY(n) * size);
    expect(by + bh).toBeGreaterThanOrEqual(mercatorY(s) * size);
    // Fitted, not merely inside: the bounds fill one axis to within its margin.
    const filled = Math.max(
      ((mercatorX(e) - mercatorX(w)) * size) / bw,
      ((mercatorY(s) - mercatorY(n)) * size) / bh,
    );
    expect(filled).toBeGreaterThan(0.9);
    const tiles = [...svg.querySelectorAll('image')];
    expect(tiles.length).toBeGreaterThan(0);
    for (const tile of tiles) expect(tile.getAttribute('href')).toMatch(/^https:\/\/tile\.openstreetmap\.org\//);
    expect(svg.querySelector('rect.veil').getAttribute('fill')).toBe('#ffffff');
    expect($('status').style.display).toBe('none');
  });

  it('keys every band label, with Dry and Rain', async () => {
    await open();
    const labels = [...$('dot-key').querySelectorAll('li:not(.caption)')].map((li) => li.textContent);
    expect(labels).toEqual(['Dry', ...DOTS.key.map((entry) => entry.label), 'Rain']);
    // Captioned as the page's key is: new snow, at 2,000–2,500 m.
    expect($('dot-key').querySelector('li.caption').textContent).toBe('New snow, cm · 2,000–2,500 m');
    expect($('dot-key').hidden).toBe(false);
  });

  it('credits OpenStreetMap, OpenFreeMap and Open-Meteo, opened through the host', async () => {
    await open();
    const links = [...$('credits').querySelectorAll('a')];
    expect(links.map((a) => a.textContent)).toEqual(['© OpenStreetMap', 'OpenFreeMap', 'Open-Meteo']);
    links[2].click();
    await app.settle();
    expect(app.openedLinks).toEqual(['https://open-meteo.com/']);
  });
});

describe('the snow-by-day grid', () => {
  it('has the three bands, one cell per day with its level and amount', async () => {
    await open();
    const rows = [...$('grid').querySelectorAll('tr')];
    expect(rows.map((tr) => tr.querySelector('th').textContent)).toEqual([
      'Northern Alps',
      'Inner Alps',
      'Southern Alps',
    ]);
    ['north', 'inner', 'south'].forEach((band, index) => {
      const cells = [...rows[index].querySelectorAll('td')];
      expect(cells).toHaveLength(WEEK.days.length);
      cells.forEach((td, i) => {
        const level = WEEK.days[i].levels[band];
        expect(td.classList.contains(`level-${level.level}`)).toBe(true);
        expect(td.title).toBe(level.amount);
      });
    });
    const key = [...$('grid-key').querySelectorAll('li')].map((li) => li.textContent);
    expect(key).toEqual(['no snow', 'Light 1–5 cm', 'Moderate 5–20 cm', 'Heavy 20+ cm', 'snow alert']);
  });
});

describe('tapping a day', () => {
  it('changes the heading, the dots, the grid highlight and the wind line', async () => {
    await open();
    app.document.querySelector('.day[data-day="2027-01-02"]').click();
    await app.settle(1);
    expect($('heading').textContent).toBe('Sat 2 · More snow in the north, easing south');
    expect($('wind').textContent).toBe('NW wind 45 km/h at 3,000 m, where it snows');
    expect(circles().map((c) => c.getAttribute('fill'))).toEqual([COLOURS['snow-1'], COLOURS['snow-4']]);
    expect(rings()).toHaveLength(0);
    const shown = [...$('grid').querySelectorAll('td.shown')].map((td) => td.dataset.day);
    expect(shown).toEqual(['2027-01-02', '2027-01-02', '2027-01-02']);
    expect(app.document.querySelector('.day[aria-pressed="true"]').dataset.day).toBe('2027-01-02');
    // A day with no wind line empties it; a day with no rows draws no dots.
    app.document.querySelector('.day[data-day="2027-01-03"]').click();
    expect($('wind').textContent).toBe('');
    expect(circles()).toHaveLength(0);
    // The dots were fetched once: a tap redraws, it does not call again.
    expect(app.toolCalls).toHaveLength(1);
  });
});

describe('past and alert days', () => {
  it('fades past days and marks snow alert days', async () => {
    await open();
    const buttons = [...app.document.querySelectorAll('.day')];
    expect(buttons.map((b) => b.textContent.slice(0, 3))).toEqual([
      'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun', 'Mon', 'Tue', 'Wed', 'Thu',
    ]);
    expect(buttons.filter((b) => b.classList.contains('past')).map((b) => b.dataset.day)).toEqual([
      '2026-12-29',
      '2026-12-30',
      '2026-12-31',
    ]);
    expect(buttons.filter((b) => b.querySelector('.al')).map((b) => b.dataset.day)).toEqual([
      '2027-01-01',
      '2027-01-02',
      '2027-01-07',
    ]);
    const pastCells = [...$('grid').querySelectorAll('tr[data-band="north"] td.past')];
    expect(pastCells).toHaveLength(3);
  });
});

describe('the Open link', () => {
  it('opens the weather page on the shown day through the host', async () => {
    await open();
    expect($('open').hidden).toBe(false);
    $('open').click();
    await app.settle();
    app.document.querySelector('.day[data-day="2027-01-07"]').click();
    $('open').click();
    await app.settle();
    expect(app.openedLinks).toEqual([`${WEATHER_URL}?day=2027-01-01`, `${WEATHER_URL}?day=2027-01-07`]);
    expect(app.requests.filter((r) => r.method === 'ui/open-link')).toHaveLength(2);
  });
});

describe('when the dots do not come', () => {
  it('keeps the headings and grid readable when the dots call is refused', async () => {
    await open({
      get_alps_week_dots: () => ({
        isError: true,
        content: [{ type: 'text', text: 'get_alps_week_dots is not available on this account.' }],
      }),
    });
    expect($('heading').textContent).toBe('Fri 1 · Snow from the west: 9–30 cm in the Northern Alps');
    expect($('grid').querySelectorAll('td')).toHaveLength(3 * WEEK.days.length);
    expect($('status').textContent).toContain('not available on this account');
    expect(circles()).toHaveLength(0);
    app.document.querySelector('.day[data-day="2027-01-02"]').click();
    expect($('heading').textContent).toBe('Sat 2 · More snow in the north, easing south');
    expect(app.errors).toEqual([]);
  });

  it('keeps the headings and grid readable when the dots call fails', async () => {
    await open({
      get_alps_week_dots: () => {
        throw new Error('Host refused the call');
      },
    });
    expect($('title').textContent).toBe('Weather forecast, 1–7 Jan');
    expect($('grid').querySelectorAll('tr')).toHaveLength(3);
    expect($('status').textContent).toContain('Host refused the call');
    // No empty key pill over the map.
    expect($('dot-key').hidden).toBe(true);
    expect(app.errors).toEqual([]);
  });
});

describe('messages from anyone but the host', () => {
  it('ignores a message whose source is not the parent', async () => {
    app = loadMcpApp(VIEW, { tools: { get_alps_week_dots: () => ({ structuredContent: DOTS }) } });
    await app.settle();
    // A tool result from another frame: right shape, wrong sender.
    const stranger = new app.window.MessageEvent('message', {
      data: {
        jsonrpc: '2.0',
        method: 'ui/notifications/tool-result',
        params: { content: [], isError: false, structuredContent: WEEK },
      },
    });
    Object.defineProperty(stranger, 'source', { value: app.window });
    app.window.dispatchEvent(stranger);
    await app.settle();
    expect($('heading').textContent).toBe('Loading…');
    expect(app.document.querySelectorAll('.day')).toHaveLength(0);
    expect(app.toolCalls).toEqual([]);
    // The same message from the host is read.
    app.toolResult({ structuredContent: WEEK });
    await app.settle();
    expect($('heading').textContent).toBe('Fri 1 · Snow from the west: 9–30 cm in the Northern Alps');
  });
});

describe('when the week does not come', () => {
  it('shows a refused week\'s message and asks for no dots', async () => {
    await open(undefined, {
      isError: true,
      content: [{ type: 'text', text: 'show_alps_week is not available on this account.' }],
    });
    expect($('heading').textContent).toBe('show_alps_week is not available on this account.');
    expect(app.toolCalls).toEqual([]);
  });

  it('says so when no run has landed yet', async () => {
    await open(undefined, {
      structuredContent: { run: null, opening_day: null, days: [], weather_url: WEATHER_URL, summary: 'No weather forecast run has landed yet.' },
    });
    expect($('heading').textContent).toBe('No weather forecast run has landed yet.');
    expect($('status').textContent).toBe('No forecast run yet.');
    expect(app.toolCalls).toEqual([]);
  });
});
