/*
 * tests/js/test_today_panel.js — the map's Today card (SNOW-1507; the Today
 * panel behind the date row's sun, SNOW-1366, before it).
 *
 * static/js/today_panel.js against a reduced copy of the sun, the card and
 * its template, with fetch, localStorage, navigator.serviceWorker and
 * ``window.MapSheet`` stubbed — the card's own drag and detent are
 * map_sheet.js's, tested there; what is pinned here is this module's:
 *   - the sun toggles the card, and each open asks public:today_sheet_partial
 *     for the cards, with no ``?d`` so the server picks the alert's day;
 *   - the day the server names in HX-Trigger moves the map's date row
 *     (``snowdesk:scrub-to``), once, and not when the map is there already;
 *   - ``snowdesk:date-changed`` while open asks again with ``?d=``, keeping
 *     the last cards up, dimmed, until the answer lands;
 *   - the title is the body's, naming the cards' day and changing with
 *     them; its dropdown's items move the date row; a new day since the
 *     cards landed reloads them;
 *   - a failed load says so;
 *   - closing, by Map, the × or a drag, never moves the map, and an answer
 *     landing after a close is dropped;
 *   - a back pill (``followMap``) reopens on the map's day without moving it;
 *   - a tapped alert's ``open-today`` message opens the card;
 *   - opening marks the alerts seen (window.pwaTodaySeen), and the sun's dot
 *     shows while an alert is newer than that;
 *   - the calendar spares the card (an object sheet to pwaMapOverlays) but
 *     the layers menu and legend card do not (a roundel's panel), and
 *     on a phone the card stands just under the date row.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const SHEET_URL = '/partials/today/';
const ALERTS_URL = '/account/alerts/recent/';
const SEEN_KEY = 'snowdesk:alerts-seen';

const MARKUP = `
  <div id="map-utility-cluster"></div>
  <button id="map-today-panel-toggle" type="button" aria-expanded="false"
          data-alerts-url="${ALERTS_URL}">
    <span data-today-dot hidden></span>
  </button>
  <div id="today-sheet" hidden></div>
  <div id="season-scrubber" data-today="2026-11-02"></div>
  <template id="today-sheet-template">
    <span data-sheet-title-slot><span data-title>Today</span></span>
    <button data-action="dismiss">×</button>
    <div data-today-rows data-today-url="${SHEET_URL}"><p data-today-loading>Loading today…</p></div>
  </template>
  <template id="today-strings-template">
    <span data-string="error">Today could not be loaded.</span>
  </template>`;

let added = [];
let controller;
let teardown;
let scrubs;
let swListeners;
let alertsBody;
/** The partial answers still to land, in order: each {url, resolve, reject}. */
let asks;

const $ = (id) => document.getElementById(id);
const dot = () => document.querySelector('[data-today-dot]');
const rows = () => document.querySelector('#today-sheet [data-today-rows]');
const slot = () => document.querySelector('#today-sheet [data-sheet-title-slot]');
const tick = () => new Promise((r) => setTimeout(r, 0));

/** The fragment for a day, as public:today_sheet_partial renders it. */
function fragment(day, text = `Cards for ${day}`, tabs = true) {
  const head = tabs
    ? `<template data-today-head><div data-overflow-menu>
        <button data-overflow-trigger>Title ${day}</button>
        <ul role="menu" hidden>
          <li><button role="menuitemradio" data-today-day="2026-11-02">Today</button></li>
          <li><button role="menuitemradio" data-today-day="2026-11-03">Tomorrow</button></li>
        </ul>
      </div></template>`
    : '';
  return `<div data-panel-key="today:${day}" data-panel-label="Today" data-today-date="${day}">
    ${head}
    <p data-card>${text}</p>
    <a href="/map/?d=${day}#CH-4115" data-panel-open="region" data-panel-id="CH-4115">Martigny-Verbier</a>
  </div>`;
}

/**
 * Land the oldest pending partial request.
 *
 * @param {string} day The day the answer is for.
 * @param {{ chosen?: boolean, status?: number, text?: string }} [opts]
 */
async function answer(day, { chosen = false, status = 200, text, tabs = true } = {}) {
  const ask = asks.shift();
  const headers = chosen
    ? { 'HX-Trigger': JSON.stringify({ 'snowdesk:today-shown': { date: day } }) }
    : {};
  ask.resolve(new Response(fragment(day, text, tabs), { status, headers }));
  await tick();
  await tick();
}

/** A stand-in for MapSheet.attach: shows and hides, runs the teardown. */
function stubMapSheet() {
  window.MapSheet = {
    attach: vi.fn((el, opts) => {
      teardown = () => opts.onTeardown?.();
      controller = {
        open: vi.fn(() => el.removeAttribute('hidden')),
        close: vi.fn(() => {
          el.setAttribute('hidden', '');
          teardown();
        }),
        isOpen: () => !el.hasAttribute('hidden'),
      };
      return controller;
    }),
  };
}

/** Load a fresh copy of the modules. */
async function load() {
  vi.resetModules();
  await import('../../static/js/today_seen.js');
  await import('../../static/js/today_panel.js');
  await tick();
}

beforeEach(() => {
  document.body.innerHTML = MARKUP;
  window.localStorage.clear();
  window.history.replaceState(null, '', '/map/');
  stubMapSheet();
  scrubs = [];
  asks = [];
  alertsBody = { alerts: [] };
  swListeners = {};
  Object.defineProperty(navigator, 'serviceWorker', {
    configurable: true,
    value: { addEventListener: (type, fn) => { swListeners[type] = fn; } },
  });
  window.pwaMapOverlays = { register: vi.fn(), opening: vi.fn() };
  globalThis.fetch = vi.fn((url, init) => {
    if (url === ALERTS_URL) {
      return alertsBody === null
        ? Promise.reject(new Error('offline'))
        : Promise.resolve({ ok: true, json: () => Promise.resolve(alertsBody) });
    }
    return new Promise((resolve, reject) => {
      asks.push({ url, init, resolve, reject });
      init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
    });
  });
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn]);
    return original(type, fn, opts);
  });
  const onScrub = (event) => scrubs.push(event.detail);
  document.addEventListener('snowdesk:scrub-to', onScrub);
});

afterEach(() => {
  for (const [type, fn] of added) document.removeEventListener(type, fn);
  added = [];
  delete window.MapSheet;
  delete window.pwaTodayPanel;
  delete window.pwaTodaySeen;
  delete window.pwaMapOverlays;
  delete navigator.serviceWorker;
  vi.restoreAllMocks();
});

/** The partial URLs asked for, in order. */
const asked = () => fetch.mock.calls.map((c) => c[0]).filter((u) => u.startsWith(SHEET_URL));

describe('opening', () => {
  it('opens on the sun, asking for the cards with no day', async () => {
    await load();
    $('map-today-panel-toggle').click();
    expect($('today-sheet').hidden).toBe(false);
    expect($('map-today-panel-toggle').getAttribute('aria-expanded')).toBe('true');
    expect(asked()).toEqual([SHEET_URL]);
    expect(asks[0].init.headers['HX-Request']).toBe('true');
    await answer('2026-11-02', { chosen: true });
    expect(rows().textContent).toContain('Cards for 2026-11-02');
  });

  it('closes on a second tap of the sun', async () => {
    await load();
    $('map-today-panel-toggle').click();
    $('map-today-panel-toggle').click();
    expect($('today-sheet').hidden).toBe(true);
    expect($('today-sheet').children.length).toBe(0);
    expect($('map-today-panel-toggle').getAttribute('aria-expanded')).toBe('false');
  });

  it('is window.pwaTodayPanel, with no toToday', async () => {
    await load();
    window.pwaTodayPanel.open();
    expect(window.pwaTodayPanel.isOpen()).toBe(true);
    expect(Object.keys(window.pwaTodayPanel).sort()).toEqual(['close', 'isOpen', 'open']);
  });

  it('works without the sun, for a visitor', async () => {
    $('map-today-panel-toggle').remove();
    await load();
    window.pwaTodayPanel.open();
    expect($('today-sheet').hidden).toBe(false);
    expect(asked()).toEqual([SHEET_URL]);
  });
});

describe('in Terrain', () => {
  it('switches the map to Conditions before it opens', async () => {
    let mode = 'terrain';
    window.pwaMapMode = { isTerrain: () => mode === 'terrain', set: vi.fn((m) => { mode = m; }) };
    await load();
    window.pwaTodayPanel.open();
    expect(window.pwaMapMode.set).toHaveBeenCalledWith('dated');
    delete window.pwaMapMode;
  });

  it('leaves Conditions alone', async () => {
    window.pwaMapMode = { isTerrain: () => false, set: vi.fn() };
    await load();
    window.pwaTodayPanel.open();
    expect(window.pwaMapMode.set).not.toHaveBeenCalled();
    delete window.pwaMapMode;
  });
});

describe("the alert's day", () => {
  it('moves the date row to the day the server chose', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-03', { chosen: true });
    expect(scrubs).toEqual([{ date: '2026-11-03', source: 'today-panel' }]);
  });

  it('leaves a date row already on that day', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    expect(scrubs).toEqual([]);
  });

  it('does not ask again for the day it moved the map to', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-03', { chosen: true });
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-03' } }));
    expect(asked()).toEqual([SHEET_URL]);
  });
});

describe('following the date row', () => {
  it('asks again with ?d= when the map moves', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    expect(asked()).toEqual([SHEET_URL, `${SHEET_URL}?d=2026-10-30`]);
    await answer('2026-10-30');
    expect(rows().textContent).toContain('Cards for 2026-10-30');
    expect(scrubs).toEqual([]);
  });

  it('keeps the last cards up, dimmed, while the next load', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    expect(rows().textContent).toContain('Cards for 2026-11-02');
    expect(rows().getAttribute('aria-busy')).toBe('true');
    await answer('2026-10-30');
    expect(rows().hasAttribute('aria-busy')).toBe(false);
  });

  it('drops a load for a day the date row has already left', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    const change = (date) => document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date } }));
    change('2026-11-03');
    const late = asks[0];
    change('2026-11-02');
    expect(late.init.signal.aborted).toBe(true);
    expect(rows().hasAttribute('aria-busy')).toBe(false);
    asks.shift();
    late.resolve(new Response(fragment('2026-11-03'), { status: 200 }));
    await tick();
    await tick();
    expect(rows().textContent).toContain('Cards for 2026-11-02');
    expect(rows().textContent).not.toContain('Cards for 2026-11-03');
  });

  it('asks nothing while shut', async () => {
    await load();
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    expect(asked()).toEqual([]);
  });

  it('reopens on the map day for a back pill, without moving it', async () => {
    await load();
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-10-30' } }));
    window.pwaTodayPanel.open({ followMap: true });
    expect(asked()).toEqual([`${SHEET_URL}?d=2026-10-30`]);
    await answer('2026-10-30');
    expect(scrubs).toEqual([]);
  });
});

describe('the title', () => {
  it('reads Today until the cards land', async () => {
    await load();
    window.pwaTodayPanel.open();
    expect(slot().textContent.trim()).toBe('Today');
  });

  it("takes the body's title, naming the cards' day", async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    expect(slot().textContent).toContain('Title 2026-11-02');
    expect(slot().querySelector('[data-title]')).toBeNull();
  });

  it('keeps the shown day while the next loads, then follows it', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-05' } }));
    await tick();
    expect(slot().textContent).toContain('Title 2026-11-02');
    await answer('2026-11-05');
    expect(slot().textContent).toContain('Title 2026-11-05');
  });

  it('is plain Today again for a body without a title', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-05' } }));
    await tick();
    await answer('2026-11-05', { tabs: false });
    expect(slot().textContent.trim()).toBe('Today');
  });

  it('is plain Today again when the cards cannot be loaded', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-05' } }));
    await tick();
    await answer('2026-11-05', { status: 500 });
    expect(slot().textContent.trim()).toBe('Today');
  });

  it('moves the date row when a day is picked from the dropdown', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    slot().querySelector('[data-today-day="2026-11-03"]').click();
    expect(scrubs).toContainEqual({ date: '2026-11-03', source: 'today-panel' });
  });

  it('does not move the date row for the day it is on', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    const before = scrubs.length;
    slot().querySelector('[data-today-day="2026-11-02"]').click();
    expect(scrubs.length).toBe(before);
  });
});

describe('a new day', () => {
  afterEach(() => vi.useRealTimers());

  it('reloads on today when the tab comes back after midnight', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 2, 18, 0));
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-03');
    vi.setSystemTime(new Date(2026, 10, 3, 9, 0));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(asked()).toEqual([SHEET_URL, SHEET_URL]);
  });

  it('does not reload on the same day', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 2, 9, 0));
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02');
    vi.setSystemTime(new Date(2026, 10, 2, 23, 0));
    document.dispatchEvent(new Event('visibilitychange'));
    expect(asked()).toEqual([SHEET_URL]);
  });
});

describe('a failed load', () => {
  it('says so when offline', async () => {
    await load();
    window.pwaTodayPanel.open();
    asks.shift().reject(new TypeError('Failed to fetch'));
    await tick();
    expect(rows().textContent).toContain('Today could not be loaded.');
    expect(rows().querySelector('[data-today-loading]')).toBeNull();
  });

  it('says so on a refusal', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { status: 500 });
    expect(rows().textContent).toContain('Today could not be loaded.');
  });
});

describe('closing', () => {
  it('never moves the map, by Map, the × or a drag', async () => {
    await load();
    for (const shut of [
      () => window.pwaTodayPanel.close(), // the Map tab
      () => { $('today-sheet').setAttribute('hidden', ''); teardown(); }, // the ×, through overlays.js
      () => controller.close(), // a drag below the detent (map_sheet.js's onClose)
    ]) {
      window.pwaTodayPanel.open();
      await answer('2026-11-03', { chosen: true });
      const before = scrubs.length;
      shut();
      await tick();
      expect($('today-sheet').hidden).toBe(true);
      expect(scrubs.length).toBe(before);
    }
  });

  it('drops an answer that lands after it closed', async () => {
    await load();
    window.pwaTodayPanel.open();
    window.pwaTodayPanel.close();
    await tick();
    expect(scrubs).toEqual([]);
    expect($('today-sheet').children.length).toBe(0);
  });

  it('steps out of the way of a followed card', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    const link = rows().querySelector('a[data-panel-open]');
    link.addEventListener('click', (e) => e.preventDefault());
    link.click();
    expect($('today-sheet').hidden).toBe(true);
  });
});

describe('a tapped alert', () => {
  it('opens the card on the open-today message', async () => {
    await load();
    swListeners.message({ data: { type: 'open-today' } });
    expect($('today-sheet').hidden).toBe(false);
    expect(asked()).toEqual([SHEET_URL]);
  });

  it('asks again for the alert day when already open', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    swListeners.message({ data: { type: 'open-today' } });
    expect(asked()).toEqual([SHEET_URL, SHEET_URL]);
  });

  it('ignores any other message', async () => {
    await load();
    swListeners.message({ data: { type: 'pwa-telemetry' } });
    expect($('today-sheet').hidden).toBe(true);
  });
});

describe('the alert dot', () => {
  it('shows while an alert is newer than the last opening', async () => {
    window.localStorage.setItem(SEEN_KEY, '2026-11-01T08:00:00+00:00');
    alertsBody = { alerts: [{ sent_at: '2026-11-02T07:05:00+01:00' }] };
    await load();
    expect(dot().hidden).toBe(false);
  });

  it('opening marks the alerts seen and clears it', async () => {
    alertsBody = { alerts: [{ sent_at: '2026-11-02T07:05:00+01:00' }] };
    await load();
    expect(dot().hidden).toBe(false);
    window.pwaTodayPanel.open();
    expect(window.localStorage.getItem(SEEN_KEY)).toBeTruthy();
    expect(dot().hidden).toBe(true);
  });

  it('stays hidden when the alerts cannot be read', async () => {
    alertsBody = null;
    await load();
    expect(dot().hidden).toBe(true);
  });
});

describe("in the phone's bar by subject (SNOW-1751)", () => {
  beforeEach(() => {
    window.pwaPhoneTabsCore = { inGate: () => true, onPhone: () => true };
    window.pwaPhoneTabs = { openToday: vi.fn() };
  });

  afterEach(() => {
    delete window.pwaPhoneTabsCore;
    delete window.pwaPhoneTabs;
    document.head.querySelector('meta[name="pwa-user-id"]')?.remove();
  });

  it('an alert opens the Avalanche panel, and not this card', async () => {
    await load();
    swListeners.message({ data: { type: 'open-today' } });
    expect(window.pwaPhoneTabs.openToday).toHaveBeenCalledOnce();
    expect($('today-sheet').hidden).toBe(true);
    expect(asked()).toEqual([]);
  });

  it('opens this card where that bar is not drawn', async () => {
    window.pwaPhoneTabsCore.inGate = () => false;
    await load();
    window.pwaTodayPanel.open();
    expect(window.pwaPhoneTabs.openToday).not.toHaveBeenCalled();
    expect($('today-sheet').hidden).toBe(false);
  });

  it('asks for no cards ahead, since none will be shown', async () => {
    document.head.insertAdjacentHTML('beforeend', '<meta name="pwa-user-id" content="42">');
    const timer = vi.spyOn(window, 'setTimeout');
    await load();
    expect(timer.mock.calls.filter(([, ms]) => ms === 2000)).toEqual([]);
  });

  it('opening Avalanche marks the alerts seen; another panel does not', async () => {
    alertsBody = { alerts: [{ sent_at: '2026-11-02T16:00:00Z' }] };
    await load();
    await tick();
    expect(dot().hidden).toBe(false);
    const open = (tab) => document.dispatchEvent(
      new CustomEvent('snowdesk:subject-open', { detail: { tab } })
    );
    open('weather');
    expect(dot().hidden).toBe(false);
    open('avalanche');
    expect(dot().hidden).toBe(true);
  });
});

describe('beside the map', () => {
  it('is spared by the calendar as an object sheet', async () => {
    await load();
    expect(window.pwaMapOverlays.register).toHaveBeenCalledWith(
      'today-sheet',
      expect.objectContaining({ objectSheet: true }),
    );
  });

  // SNOW-1516: the sun's own panel, so the layers menu and legend card
  // close it even on a desktop and only one roundel shows its panel open.
  it("registers as a roundel's panel, which 'wide' does not spare", async () => {
    await load();
    expect(window.pwaMapOverlays.register).toHaveBeenCalledWith(
      'today-sheet',
      expect.objectContaining({ roundelPanel: true }),
    );
  });
});

describe('opening from memory', () => {
  /** Open, land the alert's day, close: the card has kept an answer. */
  async function openedOnce(text) {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true, text });
    window.pwaTodayPanel.close();
  }

  it('shows the kept cards at once on the next open, and checks behind them', async () => {
    await openedOnce();
    window.pwaTodayPanel.open();
    expect(rows().textContent).toContain('Cards for 2026-11-02');
    expect(rows().querySelector('[data-today-loading]')).toBeNull();
    expect(rows().hasAttribute('aria-busy')).toBe(false);
    expect(asked()).toEqual([SHEET_URL, SHEET_URL]);
  });

  it('names the kept day in the title at once', async () => {
    await openedOnce();
    window.pwaTodayPanel.open();
    expect(slot().textContent).toContain('Title 2026-11-02');
  });

  it('leaves the card alone when the check answers the same', async () => {
    await openedOnce();
    window.pwaTodayPanel.open();
    const card = rows().querySelector('[data-card]');
    const title = slot().firstElementChild;
    await answer('2026-11-02', { chosen: true });
    expect(rows().querySelector('[data-card]')).toBe(card);
    expect(slot().firstElementChild).toBe(title);
  });

  it('swaps in a changed answer, keeping the reader’s place', async () => {
    await openedOnce();
    window.pwaTodayPanel.open();
    rows().scrollTop = 40;
    await answer('2026-11-02', { chosen: true, text: 'A new bulletin' });
    expect(rows().textContent).toContain('A new bulletin');
    expect(rows().scrollTop).toBe(40);
  });

  it('keeps the kept cards up when the check fails', async () => {
    await openedOnce();
    window.pwaTodayPanel.open();
    asks.shift().reject(new TypeError('Failed to fetch'));
    await tick();
    expect(rows().textContent).toContain('Cards for 2026-11-02');
    expect(rows().textContent).not.toContain('Today could not be loaded.');
  });

  it('shows a kept day at once when the date row comes back to it', async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    const change = (date) => document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date } }));
    change('2026-10-30');
    await answer('2026-10-30');
    change('2026-11-02');
    change('2026-10-30');
    expect(rows().textContent).toContain('Cards for 2026-10-30');
    expect(rows().hasAttribute('aria-busy')).toBe(false);
  });

  it('never shows a day kept before midnight as today', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date(2026, 10, 2, 23, 58));
    try {
      await openedOnce();
      vi.setSystemTime(new Date(2026, 10, 3, 0, 2));
      window.pwaTodayPanel.open();
      expect(rows().textContent).not.toContain('Cards for 2026-11-02');
      expect(rows().querySelector('[data-today-loading]')).not.toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('drops what it kept when the Saved list changes', async () => {
    await openedOnce();
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    window.pwaTodayPanel.open();
    expect(rows().querySelector('[data-today-loading]')).not.toBeNull();
  });
});

describe('a signed-in map keeps the alert’s day ready', () => {
  let later;

  beforeEach(() => {
    later = [];
    const original = window.setTimeout;
    vi.spyOn(window, 'setTimeout').mockImplementation((fn, ms, ...rest) => {
      if (ms === 2000) {
        later.push(fn);
        return 0;
      }
      return original(fn, ms, ...rest);
    });
  });

  /** Sign the page in, as base.html's pwa-user-id meta does. */
  function signIn() {
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = '42';
    document.head.append(meta);
  }

  afterEach(() => {
    document.head.querySelector('meta[name="pwa-user-id"]')?.remove();
  });

  it('asks once, soon after the map loads, and the first open is instant', async () => {
    signIn();
    await load();
    expect(asked()).toEqual([]);
    later.forEach((fn) => fn());
    expect(asked()).toEqual([SHEET_URL]);
    await answer('2026-11-02', { chosen: true });
    window.pwaTodayPanel.open();
    expect(rows().textContent).toContain('Cards for 2026-11-02');
  });

  it('does not ask twice when opened while that ask is under way', async () => {
    signIn();
    await load();
    later.forEach((fn) => fn());
    window.pwaTodayPanel.open();
    await answer('2026-11-02', { chosen: true });
    expect(asked()).toEqual([SHEET_URL]);
    expect(rows().textContent).toContain('Cards for 2026-11-02');
  });

  it('asks nothing ahead for a visitor', async () => {
    await load();
    expect(later).toEqual([]);
  });
});

describe('kept answers stay true', () => {
  it('asks again, rather than keep, an answer begun before a Saved change', async () => {
    await load();
    window.pwaTodayPanel.open();
    document.dispatchEvent(new CustomEvent('snowdesk:favourites-changed'));
    await answer('2026-11-02', { chosen: true, text: 'The old places' });
    expect(asked()).toEqual([SHEET_URL, SHEET_URL]);
    await answer('2026-11-02', { chosen: true, text: 'The new places' });
    expect(rows().textContent).toContain('The new places');
    window.pwaTodayPanel.close();
    window.pwaTodayPanel.open();
    expect(rows().textContent).toContain('The new places');
  });

  it("moves the date row back to the kept day even when its cards are already up", async () => {
    await load();
    window.pwaTodayPanel.open();
    await answer('2026-11-03', { chosen: true });
    // The date row commits the day the card asked for.
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-03' } }));
    // The reader picks another day; before it lands, a tapped alert reopens the alert's day.
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-11-05' } }));
    scrubs.length = 0;
    swListeners.message({ data: { type: 'open-today' } });
    expect(rows().hasAttribute('aria-busy')).toBe(false);
    expect(scrubs).toEqual([{ date: '2026-11-03', source: 'today-panel' }]);
  });
});
