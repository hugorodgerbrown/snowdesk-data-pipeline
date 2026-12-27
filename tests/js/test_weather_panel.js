/*
 * tests/js/test_weather_panel.js — the phone's Weather panel (SNOW-1750):
 * static/js/weather_panel.js against a stand-in for the panel phone_tabs.js
 * opens and for the server's fragment.
 *
 * Pinned here:
 *   - it loads the map's day as the panel opens, follows the date row while
 *     it is open, and asks for nothing while it is shut;
 *   - a day's answer is kept and shown at once, and dropped when the
 *     followed places change;
 *   - a failed load says so, and never replaces an answer in hand;
 *   - Show all and the back arrow swap the two views and take the keyboard;
 *   - the reader's reveal holds over a change of day, until the panel shuts;
 *   - Go to today moves the date row, and a pin's row opens the pin's sheet.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const URL_ = '/partials/weather-panel/';

/** The server's fragment for a day, with `places` followed. */
const answer = (day, { places = 4, extra = '' } = {}) => `
  <div data-weather-day="${day}">
    <div data-panel-view="first">
      <details data-weather-alps><summary><span>Across the Alps</span></summary></details>
      ${extra}
    </div>
    <ul>${Array.from({ length: places }, (_, i) => `
      <li ${i >= 3 ? 'data-panel-view="all" hidden' : ''}>Place ${i}</li>`).join('')}</ul>
    ${places > 3 ? '<div data-panel-view="first"><button data-weather-show-all>Show all</button></div>' : ''}
  </div>`;

const PANEL = `
  <div data-panel-view="first" id="first-header">Weather</div>
  <div data-panel-view="all" id="all-header" hidden>
    <button data-sheet-view-back>back</button></div>
  <div data-panel-scroll>
    <div data-weather-panel-body data-weather-panel-url="${URL_}"><p data-sheet-loading>Loading…</p></div>
  </div>`;

const $ = (selector) => document.querySelector(selector);
const sheet = () => document.getElementById('subject-weather-sheet');
const body = () => $('[data-weather-panel-body]');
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
    <div id="subject-weather-sheet" hidden></div>
    <template id="weather-panel-strings-template"><span data-string="error">No luck.</span></template>`;
  answers = (day) => ({ ok: true, text: async () => answer(day) });
  vi.stubGlobal('fetch', vi.fn(async (url) => answers(url.split('?d=')[1])));
  vi.resetModules();
  await import('../../static/js/i18n_strings.js');
  await import('../../static/js/weather_panel.js');
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  delete window.pwaPlaceSheet;
  delete window.MapSheet;
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('the day', () => {
  it("loads the map's day as the panel opens, as a fragment", async () => {
    await open();
    expect(asked()).toEqual(['2026-12-27']);
    expect(fetch.mock.calls[0][1].headers).toEqual({ 'HX-Request': 'true' });
    expect(shownDay()).toBe('2026-12-27');
  });

  it('asks for nothing for another panel, or while it is shut', async () => {
    await open('avalanche');
    await moveTo('2026-12-28');
    expect(fetch).not.toHaveBeenCalled();
    await open();
    expect(asked()).toEqual(['2026-12-28']);
    await shut();
    await moveTo('2026-12-29');
    expect(asked()).toEqual(['2026-12-28']);
  });

  it('follows the date row, dimmed over the last day until the next is in', async () => {
    await open();
    let arrive;
    answers = (day) => new Promise((resolve) => {
      arrive = () => resolve({ ok: true, text: async () => answer(day) });
    });
    await moveTo('2026-12-28');
    expect(shownDay()).toBe('2026-12-27');
    expect(body().getAttribute('aria-busy')).toBe('true');
    arrive();
    await settle();
    expect(shownDay()).toBe('2026-12-28');
    expect(body().hasAttribute('aria-busy')).toBe(false);
  });

  it('keeps to the last day asked for when an earlier one answers late', async () => {
    await open();
    const arrivals = {};
    answers = (day) => new Promise((resolve) => {
      arrivals[day] = () => resolve({ ok: true, text: async () => answer(day) });
    });
    await moveTo('2026-12-28');
    await moveTo('2026-12-29');
    arrivals['2026-12-29']();
    await settle();
    arrivals['2026-12-28']();
    await settle();
    expect(shownDay()).toBe('2026-12-29');
  });
});

describe('the kept answers', () => {
  it('show at once the next time, and are checked again', async () => {
    await open();
    await shut();
    answers = () => new Promise(() => {});
    await open();
    expect(shownDay()).toBe('2026-12-27');
    expect(body().hasAttribute('aria-busy')).toBe(false);
    expect(asked()).toEqual(['2026-12-27', '2026-12-27']);
  });

  it.each(['snowdesk:favourites-changed', 'snowdesk:favourited-resorts-changed'])(
    'go on %s, and an open panel asks again',
    async (name) => {
      await open();
      answers = () => new Promise(() => {});
      document.dispatchEvent(new CustomEvent(name));
      await settle();
      expect(asked()).toEqual(['2026-12-27', '2026-12-27']);
      await shut();
      await open();
      expect(shownDay()).toBeUndefined();
      expect(body().getAttribute('aria-busy')).toBe('true');
    }
  );

  it("go when the device's day turns", async () => {
    vi.useFakeTimers({ toFake: ['Date'], now: new Date(2026, 11, 27, 23, 50) });
    try {
      await open();
      await shut();
      vi.setSystemTime(new Date(2026, 11, 28, 0, 10));
      answers = () => new Promise(() => {});
      await open();
      expect(shownDay()).toBeUndefined();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('a failed load', () => {
  it.each([
    ['refused', () => ({ ok: false })],
    ['offline', () => Promise.reject(new TypeError('offline'))],
  ])('says so when %s, and the next day can still load', async (_name, fail) => {
    answers = fail;
    await open();
    expect($('[data-weather-panel-error]').textContent).toBe('No luck.');
    expect($('[data-weather-panel-error]').getAttribute('role')).toBe('status');
    expect(body().hasAttribute('aria-busy')).toBe(false);
    answers = (day) => ({ ok: true, text: async () => answer(day) });
    await moveTo('2026-12-28');
    expect($('[data-weather-panel-error]')).toBeNull();
    expect(shownDay()).toBe('2026-12-28');
  });

  it('leaves a kept answer where it is', async () => {
    await open();
    await shut();
    answers = () => ({ ok: false });
    await open();
    expect(shownDay()).toBe('2026-12-27');
    expect($('[data-weather-panel-error]')).toBeNull();
  });
});

describe('the two views', () => {
  const visible = () => [...body().querySelectorAll('li')].filter((li) => !li.hidden).length;

  it('swap on Show all and on the back arrow, with the keyboard', async () => {
    await open();
    expect(visible()).toBe(3);
    $('[data-weather-show-all]').click();
    expect(visible()).toBe(4);
    expect($('#first-header').hidden).toBe(true);
    expect($('#all-header').hidden).toBe(false);
    expect($('[data-weather-alps]').parentElement.hidden).toBe(true);
    expect(document.activeElement).toBe($('[data-sheet-view-back]'));
    $('[data-sheet-view-back]').click();
    expect(visible()).toBe(3);
    expect($('#first-header').hidden).toBe(false);
    expect(document.activeElement).toBe($('[data-weather-show-all]'));
  });

  it('hold over a change of day, and start again when the panel does', async () => {
    await open();
    $('[data-weather-show-all]').click();
    await moveTo('2026-12-28');
    expect(visible()).toBe(4);
    await shut();
    await open();
    expect(visible()).toBe(3);
  });

  it('go back to the first when there is no longer more to show', async () => {
    await open();
    $('[data-weather-show-all]').click();
    answers = (day) => ({ ok: true, text: async () => answer(day, { places: 2 }) });
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    await settle();
    expect($('#first-header').hidden).toBe(false);
    expect($('#all-header').hidden).toBe(true);
  });
});

describe('Across the Alps', () => {
  it("stays as the reader set it over a change of day, until the panel shuts", async () => {
    await open();
    expect($('[data-weather-alps]').open).toBe(false);
    $('[data-weather-alps] summary span').click();
    await settle();
    expect($('[data-weather-alps]').open).toBe(true);
    await moveTo('2026-12-28');
    expect($('[data-weather-alps]').open).toBe(true);
    await shut();
    await open();
    expect($('[data-weather-alps]').open).toBe(false);
  });
});

describe('the ways out', () => {
  it('Go to today moves the date row', async () => {
    answers = (day) => ({
      ok: true,
      text: async () => answer(day, { extra: '<button data-weather-go-to="2026-12-27">Go</button>' }),
    });
    await moveTo('2027-03-01');
    await open();
    const scrub = vi.fn();
    document.addEventListener('snowdesk:scrub-to', scrub);
    $('[data-weather-go-to]').click();
    expect(scrub.mock.calls[0][0].detail).toEqual({ date: '2026-12-27', source: 'weather-panel' });
  });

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
