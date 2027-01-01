/*
 * tests/js/test_mcp_place_snow.js — the place's snow MCP App view (SNOW-1796).
 *
 * Drives apps/mcp_server/ui/place_snow.html through tests/js/helpers/mcp_app_host.js,
 * which plays the host's side of the postMessage dialect, with a
 * show_place_snow result shaped as apps/mcp_server/place_snow_tools.py
 * returns it (Verbier on 1 Jan 2027, the mockup's week). Covers: the title
 * and 14 columns; the encodings (measured bars and 3-days-before dashes on
 * the past days, forecast bars on the coming ones, the today line between
 * columns 7 and 8, the legend); the three figures; the IMIS footnote; a gap
 * drawing no bar; the Base, Mid and Top switches and what a switch redraws
 * and leaves; the change strip; no station; the Open link; the theme; and a
 * message from anyone but the host, ignored.
 */

import { afterEach, describe, expect, it } from 'vitest';

import { loadMcpApp } from './helpers/mcp_app_host.js';

const VIEW = 'apps/mcp_server/ui/place_snow.html';
const PLACE_URL = 'https://snowdesk.info/resorts/verbier/';

const PAST = ['2026-12-25', '2026-12-26', '2026-12-27', '2026-12-28', '2026-12-29', '2026-12-30', '2026-12-31'];
const COMING = ['2027-01-01', '2027-01-02', '2027-01-03', '2027-01-04', '2027-01-05', '2027-01-06', '2027-01-07'];
const MEASURED = [0, 0, 4, 0, 0, 5, 14];

const days = (dates, values) => dates.map((date, i) => ({ date, snowfall_cm: values[i] }));

/** One point, as show_place_snow returns it. */
function point(role, label, name, height, extra) {
  return {
    id: `${role}-id`,
    role,
    label,
    name,
    elevation_m: height,
    borrowed_from: null,
    shift: null,
    ...extra,
  };
}

const SATURDAY = {
  date: '2027-01-02',
  weekday: 'Saturday',
  forecasts: [
    { lead_days: 5, snowfall_cm: 35 },
    { lead_days: 3, snowfall_cm: 26 },
    { lead_days: 1, snowfall_cm: 10.4 },
  ],
  change_cm: -24.6,
  direction: 'fell',
  text: 'Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out',
};

const BASE = point('base', 'Base', 'Verbier', 1500, {
  title: { cm: 21, days: 6, text: '21 cm forecast over 6 of the next 7 days' },
  forecast: days(COMING, [5, 4, null, 0, 0, 3, 9]),
  forecast_3_days_before: days(PAST, [0, 0, 2, 0, 0, 0, 8]),
  paired: { measured_cm: 23, forecast_cm: 10, days: 7 },
  gust: { kmh: 50, wind_direction_deg: 180, compass: 'S', text: '50 km/h gusts, S wind' },
});
const MID = point('mid', 'Mid', 'Ruinettes', 2177, {
  title: { cm: 53, days: 7, text: '53 cm forecast over the next 7 days' },
  forecast: days(COMING, [10.4, 10.4, 1.6, 0, 0.4, 8.2, 21.6]),
  forecast_3_days_before: days(PAST, [0.1, 0, 6.9, 0.2, 0, 0, 15.3]),
  paired: { measured_cm: 23, forecast_cm: 23, days: 7 },
  gust: { kmh: 92, wind_direction_deg: 270, compass: 'W', text: '92 km/h gusts, W wind' },
  shift: SATURDAY,
});
const TOP = point('top', 'Top', 'Mont Fort', 3300, {
  title: { cm: 70, days: 7, text: '70 cm forecast over the next 7 days' },
  forecast: days(COMING, [20, 12, 2, 0, 1, 10, 25]),
  forecast_3_days_before: days(PAST, [1, 0, 9, 1, 0, 2, 20]),
  paired: { measured_cm: 23, forecast_cm: 33, days: 7 },
  gust: { kmh: 120, wind_direction_deg: 225, compass: 'SW', text: '120 km/h gusts, SW wind' },
});

const STATION = {
  name: 'Ruinettes',
  network: 'IMIS',
  code: 'VBI2',
  elevation_m: 2200,
  distance_km: 1.1,
  new_snow: 'modelled',
};

function card(extra = {}) {
  return {
    place: { name: 'Verbier', country: 'CH', short_id: null, url: PLACE_URL },
    today: '2027-01-01',
    past_dates: PAST,
    measured: {
      station: STATION,
      reason: null,
      message: null,
      days: PAST.map((date, i) => ({ date, new_snow_cm: MEASURED[i], snow_depth_cm: 60 + i })),
      total: { cm: 23, days: 7 },
      depth: { cm: 80, date: '2026-12-31' },
    },
    points: [BASE, MID, TOP],
    default_point: 1,
    summary: 'Verbier, Mid: Ruinettes, 2,177 m: 53 cm forecast over the next 7 days.',
    ...extra,
  };
}

let app = null;

afterEach(() => {
  if (app) app.close();
  app = null;
});

/**
 * Load the view, answer the handshake, send the card and let it draw.
 *
 * @param {object} [structuredContent] The show_place_snow result.
 * @param {object} [options] loadMcpApp's options.
 */
async function open(structuredContent = card(), options = {}) {
  app = loadMcpApp(VIEW, options);
  await app.settle();
  app.toolResult({ structuredContent });
  await app.settle();
}

const $ = (id) => app.document.getElementById(id);
const all = (selector) => [...app.document.querySelectorAll(selector)];
const cols = (selector) => all(selector).map((el) => Number(el.getAttribute('data-col')));
const fact = (id) => [$(id).querySelector('b').textContent, $(id).querySelector('span').textContent];

describe('the card', () => {
  it('initialises, then titles the default point with its week', async () => {
    await open();
    expect(app.requests[0].method).toBe('ui/initialize');
    expect(app.notifications.map((n) => n.method)).toContain('ui/notifications/initialized');
    expect($('where').textContent).toBe('Verbier · Ruinettes, 2,177 m');
    expect($('title').textContent).toBe('53 cm forecast over the next 7 days');
    expect(app.errors).toEqual([]);
  });

  it('has 14 columns, dated from 25 Dec to 7 Jan', async () => {
    await open();
    const dates = all('#dates text[data-col]');
    expect(dates).toHaveLength(14);
    expect(dates[0].textContent).toBe('25');
    expect(dates[7].textContent).toBe('1');
    expect(dates[13].textContent).toBe('7');
    const months = all('#dates text:not([data-col])').map((t) => t.textContent);
    expect(months).toEqual(['Dec', 'Jan']);
  });
});

describe('the encodings', () => {
  it('draws measured bars on past days and forecast bars on coming days', async () => {
    await open();
    // Measured: a bar per day with a value, zeros included, in the measured class.
    expect(cols('#measured-bars rect.bar.measured')).toEqual([0, 1, 2, 3, 4, 5, 6]);
    expect(all('#measured-bars rect')[6].getAttribute('data-cm')).toBe('14');
    const forecast = all('rect.bar.forecast');
    expect(forecast.map((r) => Number(r.getAttribute('data-col')))).toEqual([7, 8, 9, 10, 11, 12, 13]);
    expect(forecast[6].getAttribute('data-cm')).toBe('21.6');
    // A taller value draws a taller bar.
    const height = (r) => Number(r.getAttribute('height'));
    expect(height(forecast[6])).toBeGreaterThan(height(forecast[0]));
    expect(all('rect.bar.measured.forecast')).toHaveLength(0);
  });

  it('dashes the 3-days-before forecast on each past day, at its height', async () => {
    await open();
    const dashes = all('line.then');
    expect(dashes.map((d) => Number(d.getAttribute('data-col')))).toEqual([0, 1, 2, 3, 4, 5, 6]);
    expect(dashes[6].getAttribute('data-cm')).toBe('15.3');
    const bar = all('#measured-bars rect')[6];
    // 15.3 forecast sits above the 14 measured bar's top.
    expect(Number(dashes[6].getAttribute('y1'))).toBeLessThan(Number(bar.getAttribute('y')));
  });

  it('puts the today line between column 7 and 8', async () => {
    await open();
    const x = Number($('today').getAttribute('x1'));
    const right7 = all('#measured-bars rect')[6];
    const left8 = all('rect.bar.forecast')[0];
    expect(x).toBeGreaterThan(Number(right7.getAttribute('x')) + Number(right7.getAttribute('width')));
    expect(x).toBeLessThan(Number(left8.getAttribute('x')));
    expect(all('#chart-svg > text').map((t) => t.textContent)).toContain('Today');
  });

  it('sets a measured value on its bar, under a higher dash, with a halo', async () => {
    await open();
    // 27 Dec: 4 cm fell against 6.9 forecast 3 days before.
    const bar = all('#measured-bars rect')[2];
    const dash = all('line.then')[2];
    const value = all('#point-layer text.v').find((t) => t.getAttribute('data-col') === '2');
    expect(value.textContent).toBe('4');
    expect(Number(dash.getAttribute('y1'))).toBeLessThan(Number(bar.getAttribute('y')));
    expect(Number(value.getAttribute('y'))).toBeCloseTo(Number(bar.getAttribute('y')) - 4);
    // Painted after the dash, so on top of it.
    const layer = [...$('point-layer').children];
    expect(layer.indexOf(value)).toBeGreaterThan(layer.indexOf(dash));
    const css = app.document.querySelector('style').textContent;
    expect(css).toMatch(/\.chart text\.v \{[^}]*paint-order: stroke;[^}]*stroke: var\(--bg\)/);
  });

  it('names all three in the legend, the station in the measured one', async () => {
    await open();
    const legend = all('#legend li').filter((li) => !li.hidden).map((li) => li.textContent.trim());
    expect(legend).toEqual(['Measured (SLF Ruinettes)', 'Forecast 3 days before', 'Forecast']);
  });

  it('draws no bar for a gap, never a zero', async () => {
    const gappy = card();
    gappy.measured.days[3].new_snow_cm = null;
    gappy.default_point = 0;
    await open(gappy);
    expect(cols('#measured-bars rect')).toEqual([0, 1, 2, 4, 5, 6]);
    // The Base has no forecast for 3 Jan, column 9.
    expect(cols('rect.bar.forecast')).toEqual([7, 8, 10, 11, 12, 13]);
  });
});

describe('the figures', () => {
  it('shows measured against forecast, depth with its date and the gust with its wind', async () => {
    await open();
    expect(fact('fact-measured')).toEqual(['23 cm', 'measured last week; 23 forecast 3 days out']);
    expect(fact('fact-depth')).toEqual(['80 cm', 'snow depth at Ruinettes, 31 Dec']);
    expect(fact('fact-gust')).toEqual(['92 km/h', 'gusts today, W wind']);
  });

  it('says "no recent depth" rather than a number', async () => {
    const none = card();
    none.measured.depth = null;
    await open(none);
    expect(fact('fact-depth')).toEqual(['no recent depth', 'snow depth at Ruinettes']);
  });

  it('names how many days were paired when fewer than measured', async () => {
    const fewer = card();
    fewer.points[1] = { ...MID, paired: { measured_cm: 18, forecast_cm: 16, days: 5 } };
    await open(fewer);
    expect(fact('fact-measured')).toEqual([
      '23 cm',
      'measured last week; on the 5 day(s) with a 3-day-out forecast, 18 measured against 16 forecast',
    ]);
  });

  it('footnotes IMIS new snow, and not a study plot\'s', async () => {
    await open();
    expect($('imis-note').hidden).toBe(false);
    expect($('imis-note').textContent).toContain('modelled from the measured snow depth');
    app.close();
    const plot = card();
    plot.measured.station = { ...STATION, network: 'STUDY_PLOT', new_snow: 'observed' };
    await open(plot);
    expect($('imis-note').hidden).toBe(true);
  });
});

describe('the point switches', () => {
  it('are labelled Base, Mid and Top, the default pressed', async () => {
    await open();
    const buttons = all('#switches button');
    expect(buttons.map((b) => b.textContent)).toEqual(['Base', 'Mid', 'Top']);
    expect(buttons.map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'true', 'false']);
  });

  it('redraw the point\'s part and leave the station\'s', async () => {
    await open();
    const measuredBars = all('#measured-bars rect');
    const measuredAttrs = measuredBars.map((r) => [r.getAttribute('y'), r.getAttribute('height')]);
    const depth = fact('fact-depth');
    all('#switches button')[2].click();
    expect($('where').textContent).toBe('Verbier · Mont Fort, 3,300 m');
    expect($('title').textContent).toBe('70 cm forecast over the next 7 days');
    expect(all('rect.bar.forecast')[0].getAttribute('data-cm')).toBe('20');
    expect(all('line.then')[6].getAttribute('data-cm')).toBe('20');
    expect(fact('fact-gust')).toEqual(['120 km/h', 'gusts today, SW wind']);
    expect(fact('fact-measured')).toEqual(['23 cm', 'measured last week; 33 forecast 3 days out']);
    expect($('shift').hidden).toBe(true);
    // The station's part is the same nodes, unmoved.
    expect(all('#measured-bars rect')).toEqual(measuredBars);
    expect(measuredBars.map((r) => [r.getAttribute('y'), r.getAttribute('height')])).toEqual(measuredAttrs);
    expect(fact('fact-depth')).toEqual(depth);
    expect(all('#switches button').map((b) => b.getAttribute('aria-pressed'))).toEqual(['false', 'false', 'true']);
    // The Base names the place, not its pin's name twice.
    all('#switches button')[0].click();
    expect($('where').textContent).toBe('Verbier · Base, 1,500 m');
  });

  it('name no role for a point that is not a resort\'s', async () => {
    const lone = { ...MID, role: 'point', label: 'Point', name: 'Champex', elevation_m: 2540 };
    await open(card({ place: { name: 'Champex', country: 'CH', short_id: 'abc', url: PLACE_URL }, points: [lone], default_point: 0 }));
    expect($('where').textContent).toBe('Champex · 2,540 m');
  });

  it('are absent with one point', async () => {
    await open(card({ points: [MID], default_point: 0 }));
    expect(all('#switches button')).toHaveLength(0);
    expect($('title').textContent).toBe('53 cm forecast over the next 7 days');
  });
});

describe('the change strip', () => {
  it('shows a day whose forecast changed a lot, lead by lead', async () => {
    await open();
    expect($('shift').hidden).toBe(false);
    expect($('shift-head').textContent).toBe("Saturday's forecast has shrunk");
    expect($('shift-text').textContent).toBe('Saturday: 35, 26, then 10 cm at 5, 3 and 1 days out');
    const bars = all('#shift-bars > div').map((d) => d.textContent);
    expect(bars).toEqual(['35 cm5 days out', '26 cm3 days out', '10 cm1 day out']);
  });

  it('says a rise has grown, and hides with no change', async () => {
    const rising = card();
    rising.points[1] = { ...MID, shift: { ...SATURDAY, direction: 'rose' } };
    await open(rising);
    expect($('shift-head').textContent).toBe("Saturday's forecast has grown");
    all('#switches button')[0].click();
    expect($('shift').hidden).toBe(true);
  });
});

describe('no measurement', () => {
  it('draws no measured bars and says why', async () => {
    const message = "Snowdesk holds measured snow only in Switzerland, from SLF's stations; Verbier is not in Switzerland.";
    const abroad = card({
      measured: { station: null, reason: 'outside_switzerland', message, days: [], total: null, depth: null },
    });
    await open(abroad);
    expect(all('rect.bar.measured')).toHaveLength(0);
    expect(all('line.then')).toHaveLength(0);
    expect($('no-measure').hidden).toBe(false);
    expect($('no-measure').textContent).toBe(message);
    expect($('fact-measured').hidden).toBe(true);
    expect($('fact-depth').hidden).toBe(true);
    expect($('key-measured').hidden).toBe(true);
    expect(fact('fact-gust')).toEqual(['92 km/h', 'gusts today, W wind']);
    expect(all('rect.bar.forecast')).toHaveLength(7);
    expect(app.errors).toEqual([]);
  });

  it('says no nearby station differently', async () => {
    const message = 'No SLF station that measures snow on the ground is near Verbier (within 12 km and its heights), so no measured snow is held.';
    await open(card({ measured: { station: null, reason: 'no_station', message, days: [], total: null, depth: null } }));
    expect($('no-measure').textContent).toBe(message);
  });
});

describe('links, theme and errors', () => {
  it('opens the place\'s page and the credits through the host', async () => {
    await open();
    expect($('open').hidden).toBe(false);
    $('open').click();
    all('#credits a')[0].click();
    await app.settle();
    expect(app.openedLinks).toEqual([PLACE_URL, 'https://www.slf.ch/']);
  });

  it('hides Open when the host cannot open links', async () => {
    await open(card(), { hostCapabilities: {} });
    expect($('open').hidden).toBe(true);
  });

  it('follows the host\'s dark theme', async () => {
    await open(card(), { hostContext: { theme: 'dark' } });
    const style = app.document.documentElement.style;
    expect(app.document.documentElement.dataset.theme).toBe('dark');
    expect(style.getPropertyValue('--measured')).toBe('#edece8');
    expect(style.getPropertyValue('--forecast')).toBe('#93c5fd');
    app.notify('ui/notifications/host-context-changed', { theme: 'light' });
    await app.settle();
    expect(style.getPropertyValue('--measured')).toBe('#1a1916');
  });

  it('shows a refused call\'s words', async () => {
    app = loadMcpApp(VIEW);
    await app.settle();
    app.toolResult({ isError: true, content: [{ type: 'text', text: "No resort or location matches 'Nowhere'." }] });
    await app.settle();
    expect($('title').textContent).toBe("No resort or location matches 'Nowhere'.");
  });

  it('ignores a message whose source is not the parent', async () => {
    app = loadMcpApp(VIEW);
    await app.settle();
    const stranger = new app.window.MessageEvent('message', {
      data: {
        jsonrpc: '2.0',
        method: 'ui/notifications/tool-result',
        params: { content: [], isError: false, structuredContent: card() },
      },
    });
    Object.defineProperty(stranger, 'source', { value: app.window });
    app.window.dispatchEvent(stranger);
    await app.settle();
    expect($('title').textContent).toBe('Loading…');
    app.toolResult({ structuredContent: card() });
    await app.settle();
    expect($('title').textContent).toBe('53 cm forecast over the next 7 days');
  });
});
