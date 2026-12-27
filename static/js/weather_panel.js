// @ts-check
/*
 * static/js/weather_panel.js — the phone's Weather panel (SNOW-1750).
 *
 * The panel is one of the bar's four subject panels: phone_tabs.js opens it
 * and owns its switch. This module fills the rest of it, from
 * public:weather_panel_partial (public/partials/_weather_panel_body.html).
 *
 *   - THE DAY IS THE MAP'S. It loads the day the date row shows when the
 *     panel opens (`snowdesk:subject-open`), and follows
 *     `snowdesk:date-changed` while it is open. "Go to today" moves the date
 *     row (`snowdesk:scrub-to`), and the panel follows it like any move.
 *   - THE LAST ANSWER STAYS WHILE THE NEXT LOADS, dimmed (`aria-busy`). Each
 *     day's answer is kept in memory, shown at once the next time, and
 *     checked again behind it. The kept answers go when the device's day
 *     turns or a place is followed or dropped. Nothing is written to the
 *     device: the answer names the reader's places.
 *   - TWO VIEWS. "Show all" swaps the panel's first view for every followed
 *     place, header and all, and the header's back arrow swaps it back. A
 *     `[data-panel-view]` element is in one of them; the rest are in both.
 *   - THE READER'S REVEAL HOLDS. Across the Alps opens or stays shut by the
 *     server's rule until the reader taps it; their choice then holds over a
 *     change of day, until the panel closes.
 *   - A PLACE OPENS IN PLACE. map_panel_trail.js opens a resort or a
 *     village from its link. A dropped pin has no page to link to, so this
 *     module opens its sheet, as a tap on the pin does, without moving the
 *     map or switching a layer on.
 */
(function weatherPanelInit() {
  'use strict';

  const SHEET_ID = 'subject-weather-sheet';
  if (!document.getElementById(SHEET_ID)) return;

  /** @typedef {{ html: string, on: string }} Kept `on`: the device's day it was fetched. */

  const STRINGS = window.pwaStrings.read('weather-panel-strings-template', {
    error: 'The forecast could not be loaded. Check your connection and try again.',
  });

  const scrubber = document.getElementById('season-scrubber');
  // The map's day: `?d=`, else today, until the date row first moves.
  let mapDate =
    new URLSearchParams(window.location.search).get('d') || scrubber?.dataset.today || '';

  /** @type {HTMLElement|null} The open panel, null while it is shut. */
  let sheet = null;
  /** @type {AbortController|null} */
  let inFlight = null;
  let shownHtml = '';
  /** @type {boolean|null} Whether the reader has Across the Alps open; null until they say. */
  let alpsOpen = null;
  let view = 'first';

  /** @type {Map<string, Kept>} The last answer for each day. */
  const kept = new Map();
  /** Bumped when the kept answers are dropped, so one asked for before is not kept. */
  let generation = 0;

  /** Drop every kept answer. */
  function forget() {
    kept.clear();
    generation += 1;
  }

  /** @returns {string} The device's own date, as `YYYY-MM-DD`. */
  function localDay() {
    const now = new Date();
    const pad = (/** @type {number} */ n) => String(n).padStart(2, '0');
    return now.getFullYear() + '-' + pad(now.getMonth() + 1) + '-' + pad(now.getDate());
  }

  /**
   * @param {string} day
   * @returns {Kept|null}
   */
  function keptFor(day) {
    const entry = kept.get(day);
    if (!entry) return null;
    if (entry.on === localDay()) return entry;
    forget();
    return null;
  }

  /** @returns {HTMLElement|null} Where the answer goes. */
  function bodyEl() {
    return sheet ? sheet.querySelector('[data-weather-panel-body]') : null;
  }

  /** Show the elements of the view in force, and hide the other's. */
  function paintView() {
    sheet?.querySelectorAll('[data-panel-view]').forEach(function (el) {
      /** @type {HTMLElement} */ (el).hidden = el.getAttribute('data-panel-view') !== view;
    });
  }

  /**
   * Swap the panel's view, and take the keyboard to it.
   *
   * @param {'first'|'all'} next
   * @returns {void}
   */
  function showView(next) {
    view = next;
    paintView();
    const scroll = sheet?.querySelector('[data-panel-scroll]');
    if (scroll) scroll.scrollTop = 0;
    const target = next === 'all' ? '[data-sheet-view-back]' : '[data-weather-show-all]';
    /** @type {HTMLElement|null|undefined} */ (sheet?.querySelector(target))?.focus();
  }

  /**
   * Put an answer in the panel, unless it is what is there.
   *
   * @param {HTMLElement} body
   * @param {string} html
   * @returns {void}
   */
  function paint(body, html) {
    body.removeAttribute('aria-busy');
    if (html === shownHtml) return;
    // The server's own fragment, escaped there; nothing in it is built here.
    body.innerHTML = html;
    shownHtml = html;
    const alps = /** @type {HTMLDetailsElement|null} */ (body.querySelector('[data-weather-alps]'));
    if (alps && alpsOpen !== null) alps.open = alpsOpen;
    const signIn = /** @type {HTMLAnchorElement|null} */ (body.querySelector('a[data-signin-url]'));
    if (signIn) window.snowdeskSigninCta?.bindNext?.(signIn, signIn.dataset.signinUrl || '');
    // Fewer places than the first view holds leave nothing to show all of.
    if (!body.querySelector('[data-weather-show-all]')) view = 'first';
    paintView();
  }

  /**
   * Say the forecast could not be loaded, in place of what is there.
   *
   * @param {HTMLElement} body
   * @returns {void}
   */
  function showError(body) {
    const line = document.createElement('p');
    line.className = 'px-2 py-3 text-sm text-text-2';
    line.setAttribute('role', 'status');
    line.setAttribute('data-weather-panel-error', '');
    line.textContent = STRINGS.error;
    body.replaceChildren(line);
    body.removeAttribute('aria-busy');
    shownHtml = '';
    view = 'first';
    paintView();
  }

  /**
   * Ask the server for a day.
   *
   * @param {string} url
   * @param {string} day
   * @param {AbortSignal} signal
   * @returns {Promise<string|null>} The body, or null for a refusal.
   */
  async function ask(url, day, signal) {
    const asked = generation;
    const res = await fetch(url + '?d=' + encodeURIComponent(day), {
      credentials: 'same-origin',
      headers: { 'HX-Request': 'true' },
      signal: signal,
    });
    if (!res.ok) return null;
    const html = await res.text();
    // The followed places changed while this was under way: ask again.
    if (asked !== generation) return ask(url, day, signal);
    kept.set(day, { html: html, on: localDay() });
    return html;
  }

  /**
   * Show the map's day: a kept answer at once, then the server's.
   *
   * @returns {Promise<void>}
   */
  async function load() {
    const body = bodyEl();
    const url = body?.dataset.weatherPanelUrl;
    if (!body || !url || !mapDate) return;
    inFlight?.abort();
    const control = new AbortController();
    inFlight = control;
    const hit = keptFor(mapDate);
    if (hit) paint(body, hit.html);
    else body.setAttribute('aria-busy', 'true');
    /** @type {string|null} */
    let html = null;
    try {
      html = await ask(url, mapDate, control.signal);
    } catch {
      // Offline, or superseded: told apart below.
    }
    if (control.signal.aborted) return;
    inFlight = null;
    if (html !== null) paint(body, html);
    else if (!hit) showError(body);
  }

  /** The panel shut: drop the load under way and what the reader had set. */
  function close() {
    inFlight?.abort();
    inFlight = null;
    sheet = null;
    shownHtml = '';
    alpsOpen = null;
    view = 'first';
  }

  document.addEventListener('snowdesk:subject-open', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail;
    if (detail?.tab !== 'weather') return;
    close();
    sheet = detail.sheet;
    load();
  });

  const found = /** @type {HTMLElement} */ (document.getElementById(SHEET_ID));
  if (typeof MutationObserver === 'function') {
    new MutationObserver(function () {
      if (found.hidden) close();
    }).observe(found, { attributes: true, attributeFilter: ['hidden'] });
  }

  document.addEventListener('snowdesk:date-changed', function (event) {
    const date = /** @type {CustomEvent} */ (event).detail?.date;
    if (!date || date === mapDate) return;
    mapDate = date;
    if (sheet) load();
  });

  for (const name of ['snowdesk:favourites-changed', 'snowdesk:favourited-resorts-changed']) {
    document.addEventListener(name, function () {
      forget();
      if (sheet) load();
    });
  }

  /**
   * Open a dropped pin's sheet from its row.
   *
   * @param {HTMLElement} row
   * @returns {void}
   */
  function openPin(row) {
    const lat = Number.parseFloat(row.dataset.lat || '');
    const lon = Number.parseFloat(row.dataset.lon || '');
    window.MapSheet?.handOff?.();
    window.pwaPlaceSheet?.open({
      kind: 'favourite',
      id: row.dataset.weatherPin,
      name: row.dataset.pinName || '',
      lngLat: Number.isFinite(lat) && Number.isFinite(lon) ? [lon, lat] : null,
    });
  }

  found.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const summary = target.closest('[data-weather-alps] > summary');
    if (summary) {
      // The click has not toggled it yet.
      alpsOpen = !(/** @type {HTMLDetailsElement} */ (summary.parentElement).open);
      return;
    }
    if (target.closest('[data-weather-show-all]')) {
      showView('all');
      return;
    }
    if (target.closest('[data-sheet-view-back]')) {
      showView('first');
      return;
    }
    const goTo = /** @type {HTMLElement|null} */ (target.closest('[data-weather-go-to]'));
    if (goTo) {
      document.dispatchEvent(
        new CustomEvent('snowdesk:scrub-to', {
          detail: { date: goTo.dataset.weatherGoTo, source: 'weather-panel' },
        })
      );
      return;
    }
    const pin = /** @type {HTMLElement|null} */ (target.closest('[data-weather-pin]'));
    // After this click has finished, or the sheet it opens would take it
    // for one outside itself and close.
    if (pin) window.setTimeout(() => openPin(pin), 0);
  });
}());
