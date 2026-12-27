/*
 * tests/js/test_map_sheet_card_landing.js — every card sheet lets go of the
 * height it was handed when its body lands, never by the backstop.
 *
 * static/js/map_sheet.js holds a card opened by a switch at the height the
 * card going stood at until its body lands (docs/decisions/
 * one-sheet-design-on-a-phone.md, "A switch swaps in place"): until no HTMX
 * request from inside it is in flight and no `data-sheet-loading` line is
 * left in it. CARD_HOLD_MS (5s) only catches a body that never comes. A
 * sheet whose body never says it landed stands still for those 5s, which
 * is what a signed-out Saved did on staging (16 Nov 2026), so this file
 * opens each of the six card sheets — Saved's Places, Routes, Trips,
 * Observations and Downloads (SNOW-1518), and Today — the ways a reader
 * meets them: signed out, with an answer on its way, with an answer that
 * fails. Each has to let go
 * within a few frames of its body, and never warn that it hit the backstop.
 *
 * Each case loads a fresh map_sheet.js and the owner's own module against
 * a reduced copy of its surface, marked as a card the way
 * includes/_overlay_sheet.html marks it (`data-sheet-card`, detents). HTMX
 * is a stand-in that fires the two events htmx 2.0.4 fires around an
 * `htmx.ajax()` with a target and no source: on document.body, with the
 * target and the XHR in their detail, `htmx:beforeSend` as it goes and
 * `htmx:afterRequest` once the answer is swapped in (or has failed).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const CARD = 'data-overlay hidden tabindex="-1" data-detents="peek,half,full" data-detent-initial="half" data-sheet-card';
const HANDLE = '<button type="button" data-sheet-handle aria-label="Resize panel"></button>';

/** The requests the HTMX stand-in has sent and not yet answered. */
let requests;
/** @type {import('vitest').MockInstance} */
let warn;

const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
/** Long enough for a release on the next frame, far short of the backstop. */
const frames = () => new Promise((resolve) => setTimeout(resolve, 60));

/**
 * Pretend `el` is `height` px tall, docked at the viewport's foot.
 *
 * @param {HTMLElement} el
 * @param {number} height
 */
function stubHeight(el, height) {
  el.getBoundingClientRect = () =>
    /** @type {DOMRect} */ ({ top: 768 - height, bottom: 768, height, left: 0, right: 0, width: 0 });
}

/**
 * Load a fresh map_sheet.js, the owner's module and the surface it reads.
 *
 * @param {string} markup The surface, with the card sheet in it.
 * @param {string[]} modules static/js files, in map.html's order.
 */
async function boot(markup, modules) {
  document.body.innerHTML = `<div id="map"></div><div id="handoff-card" ${CARD}>${HANDLE}</div>${markup}`;
  vi.resetModules();
  await import('../../static/js/i18n_strings.js');
  await import('../../static/js/sheet_detents_core.js');
  await import('../../static/js/map_sheet.js');
  for (const name of modules) await import(`../../static/js/${name}`);
}

/**
 * Stand another card at 332px and hand its height on as it closes — the
 * switch that makes the next card hold.
 */
function handOffFromAnotherCard() {
  const other = /** @type {HTMLElement} */ (document.getElementById('handoff-card'));
  const controller = window.MapSheet.attach(other);
  controller.open();
  stubHeight(other, 332);
  window.MapSheet.handOff();
  controller.close();
}

/**
 * Answer the oldest request: swap `html` into its target, or fail it.
 *
 * @param {string|null} html Null for a failed request, which swaps nothing.
 */
async function answer(html) {
  const request = requests.shift();
  if (html !== null) request.target.innerHTML = html;
  document.body.dispatchEvent(
    new CustomEvent('htmx:afterRequest', { bubbles: true, detail: { target: request.target, xhr: request.xhr } }),
  );
  await tick();
}

/**
 * The card held the handed-over height, then let go on its own.
 *
 * @param {HTMLElement} sheet
 */
function expectLetGo(sheet) {
  expect(sheet.hidden).toBe(false);
  expect(sheet.style.height).toBe('');
  expect(warn).not.toHaveBeenCalled();
}

beforeEach(() => {
  requests = [];
  warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
  globalThis.htmx = {
    process: vi.fn(),
    ajax: vi.fn((_verb, _url, options) => {
      const target = typeof options.target === 'string'
        ? document.querySelector(options.target)
        : options.target;
      // As htmx 2.0.4 does for htmx.ajax() with a target and no source:
      // the events fire on document.body, the target in their detail.
      const xhr = {};
      document.body.dispatchEvent(new CustomEvent('htmx:beforeSend', { bubbles: true, detail: { target, xhr } }));
      requests.push({ target, xhr });
      return Promise.resolve();
    }),
  };
  window.pwaMapOverlays = undefined;
});

afterEach(() => {
  warn.mockRestore();
  delete globalThis.htmx;
  delete window.pwaPanelRows;
});

describe('Saved › Places', () => {
  const surface = `
    <button id="favourite-add-btn" data-saved-choice="places"
            data-signin-url="/sign-in/"
            data-favourite-places-url="/favourites/partials/places/"></button>
    <div id="favourite-sheet" ${CARD}>${HANDLE}</div>
    <template id="favourite-list-template">
      <div>
        <div data-favourites-rows><p>Loading your favourites…</p></div>
        <button type="button" data-panel-add>Add a favourite</button>
      </div>
    </template>
    <template id="favourite-create-template"></template>`;

  it('signed in, holds while the rows are on their way and lets go when they land', async () => {
    await boot(surface, ['favourites.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('favourite-sheet'));
    handOffFromAnotherCard();
    window.pwaFavouritesSheet.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    await answer('<ul><li>Verbier</li></ul>');
    await frames();
    expectLetGo(sheet);
  });

  it("a guest's holds until the device's list has landed (SNOW-1760)", async () => {
    document.body.innerHTML = '';
    await boot(
      surface +
        `<template id="device-saves-template" data-on-device="true" data-limit="25"
                   data-places="/favourites/partials/places/"
                   data-device-places="/favourites/partials/device-places/"></template>`,
      ['device_store.js', 'device_saves_core.js', 'device_saves.js', 'favourites.js'],
    );
    /** @type {(response: Response) => void} */
    let land = () => {};
    vi.stubGlobal('fetch', () => new Promise((resolve) => { land = resolve; }));
    const sheet = /** @type {HTMLElement} */ (document.getElementById('favourite-sheet'));
    handOffFromAnotherCard();
    window.pwaFavouritesSheet.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    land(new Response('<p>Nothing saved yet</p>', { status: 200 }));
    await frames();
    expectLetGo(sheet);
    expect(sheet.textContent).toContain('Nothing saved yet');
    vi.unstubAllGlobals();
    delete window.pwaSavedPlaces;
  });

  it('signed in, lets go when the rows fail to load', async () => {
    await boot(surface, ['favourites.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('favourite-sheet'));
    handOffFromAnotherCard();
    window.pwaFavouritesSheet.open();
    await frames();
    await answer(null);
    await frames();
    expectLetGo(sheet);
  });
});

describe('Saved › Routes', () => {
  const surface = (eligible) => `
    <button id="route-add-btn" data-saved-choice="routes" data-routes-eligible="${eligible}"
            data-routes-upload-eligible="false"
            data-signin-url="/sign-in/"
            data-route-create-url="/routes/partials/create/"
            data-route-list-url="/routes/partials/list/?variant=map"
            data-route-rename-url-template="/routes/partials/__UUID__/rename/"></button>
    <div id="route-sheet" ${CARD}>${HANDLE}</div>
    <template id="route-list-template">
      <div>
        <div data-routes-rows><p>Loading your routes…</p></div>
        <button type="button" data-panel-add>Add a route</button>
      </div>
    </template>`;

  it('signed out, lets go as the sign-in prompt is painted', async () => {
    await boot(surface(false), ['routes.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('route-sheet'));
    handOffFromAnotherCard();
    window.pwaRoutesSheet.open();
    await frames();
    expectLetGo(sheet);
  });

  it('signed in, holds while the routes are on their way and lets go when they land', async () => {
    await boot(surface(true), ['routes.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('route-sheet'));
    handOffFromAnotherCard();
    window.pwaRoutesSheet.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    await answer('<ul><li>Mont Fort</li></ul>');
    await frames();
    expectLetGo(sheet);
  });
});

describe('Saved › Trips', () => {
  const surface = `
    <div id="trips-sheet" ${CARD}>${HANDLE}</div>
    <template id="trips-sheet-template">
      <div>
        <div data-trips-rows data-trips-url="/trips/partials/list/"><p>Loading your trips…</p></div>
      </div>
    </template>`;

  it('holds while the trips are on their way and lets go when they land, even empty', async () => {
    await boot(surface, ['row_removed.js', 'route_rail_core.js', 'overflow_menu.js', 'trips_panel.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('trips-sheet'));
    handOffFromAnotherCard();
    window.pwaTripsSheet.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    await answer('<p>No trips yet.</p>');
    await frames();
    expectLetGo(sheet);
  });
});

describe('Saved › Trips, signed out (SNOW-1518)', () => {
  const surface = `
    <div id="trips-sheet" ${CARD}>${HANDLE}</div>
    <template id="trips-sheet-template">
      <div>
        <div data-trips-rows data-trips-url="/trips/partials/list/"
             data-trips-eligible="false" data-signin-url="/sign-in/"><p>Loading your trips…</p></div>
      </div>
    </template>`;

  it('lets go as the sign-in prompt is painted', async () => {
    await boot(surface, ['row_removed.js', 'signin_cta.js', 'trips_panel.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('trips-sheet'));
    handOffFromAnotherCard();
    window.pwaTripsSheet.open();
    await frames();
    expect(requests).toEqual([]);
    expectLetGo(sheet);
  });
});

describe('Saved › Downloads (SNOW-1518)', () => {
  const surface = `
    <div id="map-downloads-sheet" ${CARD}>${HANDLE}</div>
    <template id="map-downloads-body-template">
      <div>
        <div data-downloads-groups></div>
        <p data-downloads-empty hidden>No areas downloaded yet. Download one with + to use its map with no signal.</p>
        <div data-panel-foot><button type="button" data-panel-add>Download an area</button></div>
      </div>
    </template>
    <template id="map-downloads-group-template">
      <div data-panel-group><p data-hook="group-label"></p><ul data-group-rows></ul></div>
    </template>
    <template id="map-downloads-row-template"><li><span data-row-label></span></li></template>`;

  it('lets go at once: its list is read from the device, with no request', async () => {
    await boot(surface, ['basemap_manage_core.js', 'map_downloads_manager.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('map-downloads-sheet'));
    handOffFromAnotherCard();
    await window.pwaDownloadsSheet.open();
    await frames();
    expect(requests).toEqual([]);
    expect(sheet.querySelector('[data-downloads-empty]')).not.toBeNull();
    expectLetGo(sheet);
  });
});

describe('Saved › Observations', () => {
  const surface = (eligible) => `
    <button id="report-btn" data-saved-choice="observations" data-report-eligible="${eligible}" data-report-unverified="false"
            data-signin-url="/sign-in/"
            data-report-list-url="/observations/partials/list/"
            data-report-form-url="/partials/report/form/"></button>
    <div id="report-sheet" ${CARD}>${HANDLE}</div>
    <template id="report-list-template">
      <div>
        <div data-report-gate></div>
        <div data-report-rows><p>Loading your reports…</p></div>
        <button type="button" data-panel-add>New observation</button>
      </div>
    </template>`;

  it('signed out, lets go as the sign-in prompt is painted', async () => {
    await boot(surface(false), ['report.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('report-sheet'));
    handOffFromAnotherCard();
    window.pwaReportSheet.open();
    await frames();
    expectLetGo(sheet);
  });

  it('signed in, holds while the reports are on their way and lets go when they land', async () => {
    await boot(surface(true), ['report.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('report-sheet'));
    handOffFromAnotherCard();
    window.pwaReportSheet.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    await answer('<ul><li>Whumpf at 2400m</li></ul>');
    await frames();
    expectLetGo(sheet);
  });
});

describe('Today', () => {
  const surface = `
    <button id="map-today-panel-toggle" type="button" aria-expanded="false"><span data-today-dot hidden></span></button>
    <div id="today-sheet" ${CARD}>${HANDLE}</div>
    <div id="season-scrubber" data-today="2026-11-16"></div>
    <template id="today-sheet-template">
      <div data-today-rows data-today-url="/partials/today/">
        <p data-today-loading data-sheet-loading>Loading today…</p>
      </div>
    </template>`;

  /** @type {Array<{ resolve: Function, reject: Function }>} */
  let asks;

  beforeEach(() => {
    asks = [];
    globalThis.fetch = vi.fn(() => new Promise((resolve, reject) => asks.push({ resolve, reject })));
  });

  afterEach(() => {
    delete globalThis.fetch;
  });

  it('holds while the cards are on their way and lets go when they land', async () => {
    await boot(surface, ['today_seen.js', 'today_panel.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('today-sheet'));
    handOffFromAnotherCard();
    window.pwaTodayPanel.open();
    await frames();
    expect(sheet.style.height).toBe('332px');
    asks.shift().resolve(new Response('<div data-today-date="2026-11-16"><p>Cards</p></div>'));
    await frames();
    expectLetGo(sheet);
  });

  it('lets go when the cards fail to load', async () => {
    await boot(surface, ['today_seen.js', 'today_panel.js']);
    const sheet = /** @type {HTMLElement} */ (document.getElementById('today-sheet'));
    handOffFromAnotherCard();
    window.pwaTodayPanel.open();
    await frames();
    asks.shift().reject(new TypeError('offline'));
    await frames();
    expectLetGo(sheet);
  });
});
