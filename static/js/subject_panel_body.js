// @ts-check
/*
 * static/js/subject_panel_body.js — what fills a phone subject panel for the
 * map's day (SNOW-1750 for Weather, shared since SNOW-1751's Avalanche).
 *
 * phone_tabs.js opens the panel and owns its switches. A panel with content
 * of the server's marks where it goes:
 *
 *   <div data-subject-body data-subject-url="…" data-subject-error="…">
 *
 * and this module fills it with the fragment at that address. One subject
 * panel is open at a time, so there is one state here, for that panel.
 *
 *   - THE DAY IS THE MAP'S. It loads the day the date row shows when the
 *     panel opens (`snowdesk:subject-open`), and follows
 *     `snowdesk:date-changed` while it is open. `[data-panel-go-to]` moves
 *     the date row (`snowdesk:scrub-to`), and the panel follows it like any
 *     move.
 *   - OPENED BY AN ALERT (`today` in the event's detail) it asks with no
 *     day. The server answers today and names it in HX-Trigger
 *     (`snowdesk:today-shown`), and the date row goes there: right on a map
 *     left open overnight, whose own "today" is yesterday. The panel is
 *     scrolled past its switches to the answer, what the alert was about.
 *   - THE LAST ANSWER STAYS WHILE THE NEXT LOADS, dimmed (`aria-busy`). Each
 *     day's answer is kept in memory, shown at once the next time, and
 *     checked again behind it. The kept answers go when the device's day
 *     turns or a place is followed or dropped. Nothing is written to the
 *     device: the answer names the reader's places.
 *   - TWO VIEWS. `[data-panel-show-all]` swaps the panel's first view for
 *     the whole list, header and all, and the header's back arrow swaps it
 *     back. A `[data-panel-view]` element is in one of them; the rest are in
 *     both.
 *
 * A panel's own script (weather_panel.js) hears `snowdesk:subject-painted`
 * {tab, body, opened} each time an answer goes in; `opened` is true for the
 * first since the panel opened.
 */
(function subjectPanelBodyInit() {
  'use strict';

  /** @typedef {{ html: string, on: string }} Kept `on`: the device's day it was fetched. */

  const SHOWN_EVENT = 'snowdesk:today-shown';

  const scrubber = document.getElementById('season-scrubber');
  // The map's day: `?d=`, else today, until the date row first moves.
  let mapDate =
    new URLSearchParams(window.location.search).get('d') || scrubber?.dataset.today || '';

  /** @type {HTMLElement|null} The open panel, null while there is none to fill. */
  let sheet = null;
  let tab = '';
  /** @type {AbortController|null} */
  let inFlight = null;
  let shownHtml = '';
  let view = 'first';
  /** Whether an answer has gone in since the panel opened. */
  let painted = false;

  /** @type {Map<string, Kept>} The last answer for each address and day. */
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
   * @param {string} address
   * @returns {Kept|null}
   */
  function keptFor(address) {
    const entry = kept.get(address);
    if (!entry) return null;
    if (entry.on === localDay()) return entry;
    forget();
    return null;
  }

  /**
   * @param {string} url
   * @param {string} day
   * @returns {string}
   */
  function addressOf(url, day) {
    return day ? url + '?d=' + encodeURIComponent(day) : url;
  }

  /** @returns {HTMLElement|null} Where the answer goes. */
  function bodyEl() {
    return sheet ? sheet.querySelector('[data-subject-body]') : null;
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
    const target = next === 'all' ? '[data-sheet-view-back]' : '[data-panel-show-all]';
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
    const signIn = /** @type {HTMLAnchorElement|null} */ (body.querySelector('a[data-signin-url]'));
    if (signIn) window.snowdeskSigninCta?.bindNext?.(signIn, signIn.dataset.signinUrl || '');
    // Fewer rows than the first view holds leave nothing to show all of.
    if (!body.querySelector('[data-panel-show-all]')) view = 'first';
    paintView();
    document.dispatchEvent(
      new CustomEvent('snowdesk:subject-painted', {
        detail: { tab: tab, body: body, opened: !painted },
      })
    );
    painted = true;
  }

  /**
   * Say the panel could not be loaded, in place of what is there.
   *
   * @param {HTMLElement} body
   * @returns {void}
   */
  function showError(body) {
    const line = document.createElement('p');
    line.className = 'px-2 py-3 text-sm text-text-2';
    line.setAttribute('role', 'status');
    line.setAttribute('data-subject-failed', '');
    line.textContent = body.dataset.subjectError || '';
    body.replaceChildren(line);
    body.removeAttribute('aria-busy');
    shownHtml = '';
    view = 'first';
    paintView();
  }

  /**
   * The day the server chose, from the response's HX-Trigger header.
   *
   * @param {Response} res
   * @returns {string}
   */
  function chosenDay(res) {
    try {
      return JSON.parse(res.headers.get('HX-Trigger') || '{}')[SHOWN_EVENT]?.date || '';
    } catch {
      return '';
    }
  }

  /**
   * Ask the server for a day.
   *
   * @param {string} url
   * @param {string} day `YYYY-MM-DD`, or "" for the server's today.
   * @param {AbortSignal} signal
   * @returns {Promise<{html: string, day: string}|null>} The body and the day
   *   it is for, or null for a refusal.
   */
  async function ask(url, day, signal) {
    const asked = generation;
    const res = await fetch(addressOf(url, day), {
      credentials: 'same-origin',
      headers: { 'HX-Request': 'true' },
      signal: signal,
    });
    if (!res.ok) return null;
    const html = await res.text();
    // The followed places changed while this was under way: ask again.
    if (asked !== generation) return ask(url, day, signal);
    const answered = day || chosenDay(res);
    if (answered) kept.set(addressOf(url, answered), { html: html, on: localDay() });
    return { html: html, day: answered };
  }

  /** @param {string} date Move the map's date row, which the panel follows. */
  function scrubTo(date) {
    document.dispatchEvent(
      new CustomEvent('snowdesk:scrub-to', {
        detail: { date: date, source: tab + '-panel' },
      })
    );
  }

  /**
   * Show a day: a kept answer at once, then the server's.
   *
   * @param {string} day `YYYY-MM-DD`, or "" for the server's today.
   * @returns {Promise<void>}
   */
  async function load(day) {
    const body = bodyEl();
    const url = body?.dataset.subjectUrl;
    if (!body || !url) return;
    inFlight?.abort();
    const control = new AbortController();
    inFlight = control;
    const hit = day ? keptFor(addressOf(url, day)) : null;
    if (hit) paint(body, hit.html);
    else body.setAttribute('aria-busy', 'true');
    /** @type {{html: string, day: string}|null} */
    let answer = null;
    try {
      answer = await ask(url, day, control.signal);
    } catch {
      // Offline, or superseded: told apart below.
    }
    if (control.signal.aborted) return;
    inFlight = null;
    if (!answer) {
      if (!hit) showError(body);
      return;
    }
    paint(body, answer.html);
    // An alert is about the reader's places, which start under the switches.
    const scroll = sheet?.querySelector('[data-panel-scroll]');
    if (!day && scroll) {
      scroll.scrollTop += body.getBoundingClientRect().top - scroll.getBoundingClientRect().top;
    }
    if (day || !answer.day || answer.day === mapDate) return;
    // Set first, so the move it announces is this day and not a new one.
    mapDate = answer.day;
    scrubTo(answer.day);
  }

  /** The panel shut: drop the load under way and the view it was in. */
  function close() {
    inFlight?.abort();
    inFlight = null;
    sheet = null;
    tab = '';
    shownHtml = '';
    view = 'first';
    painted = false;
  }

  const shut =
    typeof MutationObserver === 'function'
      ? new MutationObserver(function () {
          if (sheet?.hidden) close();
        })
      : null;

  document.addEventListener('snowdesk:subject-open', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail;
    close();
    shut?.disconnect();
    if (!detail?.sheet?.querySelector('[data-subject-body]')) return;
    sheet = detail.sheet;
    tab = detail.tab;
    shut?.observe(detail.sheet, { attributes: true, attributeFilter: ['hidden'] });
    load(detail.today ? '' : mapDate);
  });

  document.addEventListener('snowdesk:date-changed', function (event) {
    const date = /** @type {CustomEvent} */ (event).detail?.date;
    if (!date || date === mapDate) return;
    mapDate = date;
    if (sheet) load(mapDate);
  });

  for (const name of ['snowdesk:favourites-changed', 'snowdesk:favourited-resorts-changed']) {
    document.addEventListener(name, function () {
      forget();
      if (sheet) load(mapDate);
    });
  }

  document.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    if (!target || !sheet?.contains(target)) return;
    if (target.closest('[data-panel-show-all]')) {
      showView('all');
      return;
    }
    if (target.closest('[data-sheet-view-back]')) {
      showView('first');
      return;
    }
    const goTo = /** @type {HTMLElement|null} */ (target.closest('[data-panel-go-to]'));
    if (goTo?.dataset.panelGoTo) scrubTo(goTo.dataset.panelGoTo);
  });
}());
