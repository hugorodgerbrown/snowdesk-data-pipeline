/*
 * tests/js/test_weather_panel.js — what only the phone's Weather panel does
 * (static/js/weather_panel.js, SNOW-1750), with subject_panel_body.js, whose
 * own tests are test_subject_panel_body.js, filling it.
 *
 * Pinned here:
 *   - the reader's reveals hold over a change of day, until the panel shuts;
 *   - a pin's row opens the pin's sheet, once the tap is over.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const URL_ = '/partials/weather-panel/';

/** The server's fragment for a day, with `places` followed. */
const answer = (day, { places = 4, extra = '' } = {}) => `
  <div data-weather-day="${day}">
    <details data-panel-reveal="alps"><summary><span>Across the Alps</span></summary></details>
    ${extra}
    <details data-panel-reveal="places" open><summary><span>Your places</span></summary>
      <ul>${Array.from({ length: places }, (_, i) => `<li>Place ${i}</li>`).join('')}</ul></details>
  </div>`;

const PANEL = `
  <div>Weather</div>
  <div data-panel-scroll>
    <div data-subject-body data-subject-url="${URL_}" data-subject-error="No luck."><p data-sheet-loading>Loading…</p></div>
  </div>`;

const $ = (selector) => document.querySelector(selector);
const sheet = () => document.getElementById('subject-weather-sheet');
const body = () => $('[data-subject-body]');
const shownDay = () => $('[data-weather-day]')?.dataset.weatherDay;
const settle = async () => {
  for (let i = 0; i < 4; i += 1) await new Promise((r) => setTimeout(r, 0));
};
const asked = () => fetch.mock.calls.map(([url]) => url.replace(`${URL_}?d=`, ''));

/** Open the panel as phone_tabs.js does: mounted, shown, then announced. */
async function open(tab = 'weather') {
  sheet().innerHTML = PANEL;
  sheet().hidden = false;
  document.dispatchEvent(
    new CustomEvent('snowdesk:subject-open', { detail: { tab, sheet: sheet() } })
  );
  await settle();
}

async function shut() {
  sheet().hidden = true;
  sheet().innerHTML = '';
  await settle();
}

async function moveTo(date) {
  document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date } }));
  await settle();
}

let added;
/** What the server says next, by day. */
let answers;

beforeEach(async () => {
  added = [];
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn, opts]);
    return original(type, fn, opts);
  });
  document.body.innerHTML = `
    <div id="season-scrubber" data-today="2026-12-27"></div>
    <div id="subject-weather-sheet" hidden></div>`;
  answers = (day) => ({ ok: true, text: async () => answer(day) });
  vi.stubGlobal('fetch', vi.fn(async (url) => answers(url.split('?d=')[1])));
  vi.resetModules();
  await import('../../static/js/subject_panel_body.js');
  await import('../../static/js/weather_panel.js');
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  delete window.pwaPlaceSheet;
  delete window.MapSheet;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('Across the Alps', () => {
  it("stays as the reader set it over a change of day, until the panel shuts", async () => {
    await open();
    expect($('[data-panel-reveal="alps"]').open).toBe(false);
    $('[data-panel-reveal="alps"] summary span').click();
    await settle();
    expect($('[data-panel-reveal="alps"]').open).toBe(true);
    await moveTo('2026-12-28');
    expect($('[data-panel-reveal="alps"]').open).toBe(true);
    await shut();
    await open();
    expect($('[data-panel-reveal="alps"]').open).toBe(false);
  });
});

describe('Your places', () => {
  it('starts open, and stays as the reader set it until the panel shuts', async () => {
    await open();
    expect($('[data-panel-reveal="places"]').open).toBe(true);
    $('[data-panel-reveal="places"] summary span').click();
    await settle();
    await moveTo('2026-12-28');
    expect($('[data-panel-reveal="places"]').open).toBe(false);
    // Each reveal is its own.
    expect($('[data-panel-reveal="alps"]').open).toBe(false);
    await shut();
    await open();
    expect($('[data-panel-reveal="places"]').open).toBe(true);
  });
});

describe('the ways out', () => {
  it.each([
    ['at its point', 'data-lat="46.5" data-lon="7.9"', [7.9, 46.5]],
    ['with no point known', '', null],
  ])("a pin's row opens the pin's sheet %s, once the tap is over", async (_name, attrs, lngLat) => {
    window.pwaPlaceSheet = { open: vi.fn() };
    window.MapSheet = { handOff: vi.fn() };
    answers = (day) => ({
      ok: true,
      text: async () => answer(day, {
        extra: `<button data-weather-pin="ab-12" data-pin-name="Our hut" ${attrs}>Our hut</button>`,
      }),
    });
    await open();
    $('[data-weather-pin]').click();
    expect(window.pwaPlaceSheet.open).not.toHaveBeenCalled();
    await settle();
    expect(window.MapSheet.handOff).toHaveBeenCalledOnce();
    expect(window.pwaPlaceSheet.open).toHaveBeenCalledWith({
      kind: 'favourite', id: 'ab-12', name: 'Our hut', lngLat,
    });
  });
});
