// @ts-check
/*
 * static/js/today_panel.js — the map's Today card (SNOW-1507; SNOW-1366's
 * Today panel before it).
 *
 * The Today page's own cards over the map
 * (public/partials/_today_surface.html, one body in two containers:
 * docs/decisions/today-is-one-body-in-two-shells.md), so moving between
 * Map, Today and Saved never loads a page.
 *
 *   - WHO OPENS IT. The installed app's Today tab (static/js/app_tabbar.js),
 *     a tab panel beside Saved and Help; the date row's sun on the web
 *     (#map-today-panel-toggle, signed in only), which toggles it; a back
 *     pill from a region opened from it (static/js/map_panel_trail.js);
 *     `?panel=today` (app_tabbar.js); and a tapped alert while the map is
 *     open (static/js/sw.js posts `{type: 'open-today'}`).
 *   - THE DAY IS THE DATE ROW'S. The card has no day switch: it shows the
 *     day the map's date row shows. On open it asks public:today_sheet_partial
 *     with no `?d`, and the server applies the alert's rule (today, or
 *     tomorrow once any followed place has tomorrow's bulletin) and names
 *     the day it chose in HX-Trigger (`snowdesk:today-shown`); this module
 *     then moves the date row there (`snowdesk:scrub-to`). While open it
 *     follows `snowdesk:date-changed`, asking again with `?d=`. A back pill
 *     reopens it on the map's day as it stands, without moving it.
 *   - CLOSING NEVER MOVES THE MAP. Map, the ×, Escape or a drag below the
 *     card's one detent close it, and the date row stays on the day the
 *     cards were showing.
 *   - THE TITLE NAMES THE CARDS' DAY. "Today" and then the day the cards
 *     are for ("Today Tue 1 Dec"), from the body's `data-today-day-label`
 *     as each day lands; it changes with the cards, never before them, so
 *     a card left open overnight says which day it is showing.
 *   - THE LAST RENDER STAYS WHILE THE NEXT LOADS. A change of day dims the
 *     cards (`aria-busy`) rather than emptying them; a failed load (offline,
 *     or a refusal) says so, never "you follow nothing".
 *   - A CARD OPENS ITS REGION IN PLACE. The card's header link carries
 *     `data-panel-open="region"`; map_panel_trail.js opens the region's
 *     sheet with a back pill naming Today, and this card steps out of the
 *     way: one panel at a time. A trip's card still opens the trip page.
 *   - THE CALENDAR DOES NOT CLOSE IT. The calendar spares the object sheets
 *     as it opens, because picking a day reloads them (SNOW-1195); this card
 *     follows the day too, so it is registered with window.pwaMapOverlays as
 *     one of them.
 *   - THE DOT. For an account with alerts on, the sun carries
 *     `data-alerts-url` (/account/alerts/recent/), and its red dot shows
 *     while the newest alert was sent after this device last opened Today
 *     (window.pwaTodaySeen, static/js/today_seen.js, shared with the Today
 *     page). Opening the card marks them seen. The app's Today tab mirrors
 *     the dot (app_tabbar.js). Offline or refused, the dot stays hidden.
 *   - ON A PHONE the card stands from just under the date row, which sits
 *     at the top of the screen there, down to the tab bar: the shared
 *     card's FULL, whose top map_sheet.js measures (static/css/map.css,
 *     "One sheet design on a phone" and "The Today card").
 *
 * Rendered for every reader: a visitor's card is the page's sign-in prompt.
 */
(function todayPanelInit() {
  'use strict';

  const found = document.getElementById('today-sheet');
  const foundTemplate = document.getElementById('today-sheet-template');
  if (!found || !(foundTemplate instanceof HTMLTemplateElement)) return;
  if (!window.MapSheet) return;
  // Consts, so the checks above hold inside the closures below.
  const sheet = found;
  const template = foundTemplate;

  const TOGGLE_SELECTOR = '#map-today-panel-toggle';
  const SHOWN_EVENT = 'snowdesk:today-shown';

  var FALLBACKS = {
    error: 'Today could not be loaded. Check your connection and try again.',
  };
  const STRINGS = window.pwaStrings
    ? window.pwaStrings.read('today-strings-template', FALLBACKS)
    : FALLBACKS;

  const toggle = document.getElementById('map-today-panel-toggle');

  // ---------------------------------------------------------------------
  // The alert dot.
  // ---------------------------------------------------------------------

  const dot = toggle ? /** @type {HTMLElement|null} */ (toggle.querySelector('[data-today-dot]')) : null;
  const alertsUrl = (toggle && toggle.dataset.alertsUrl) || '';
  // When the newest alert was sent, as an ISO string; "" for none.
  let newest = '';

  /** @returns {string} When this device last opened Today, or "". */
  function readSeen() {
    return window.pwaTodaySeen ? window.pwaTodaySeen.read() : '';
  }

  /** Show the dot while an alert is newer than the last opening. */
  function paintDot() {
    if (dot) dot.hidden = !newest || newest <= readSeen();
  }

  /** Read the newest alert's time; leave the dot hidden on any failure. */
  async function loadAlerts() {
    if (!alertsUrl) return;
    try {
      const res = await fetch(alertsUrl, {
        credentials: 'same-origin',
        headers: { Accept: 'application/json' },
      });
      if (!res.ok) return;
      const data = await res.json();
      const alerts = Array.isArray(data && data.alerts) ? data.alerts : [];
      newest = alerts.length ? alerts[0].sent_at || '' : '';
      paintDot();
    } catch {
      // Offline or refused: no dot.
    }
  }

  // A map restored from the back-forward cache (Back from the Today page,
  // which marks the alerts seen) keeps the dot it had: read it again.
  window.addEventListener('pageshow', function (event) {
    if (event.persisted) paintDot();
  });

  // ---------------------------------------------------------------------
  // The map's day.
  // ---------------------------------------------------------------------

  const scrubber = document.getElementById('season-scrubber');
  // The map's day: ``?d=``, else today, until the scrubber's first commit.
  let mapDate = (scrubber && scrubber.dataset.today) || '';
  try {
    mapDate = new URLSearchParams(location.search).get('d') || mapDate;
  } catch {
    // Keep today.
  }

  // ---------------------------------------------------------------------
  // The card.
  // ---------------------------------------------------------------------

  /** @type {AbortController|null} */
  let inFlight = null;
  /** The day the cards in the card are for, "" before any has landed. */
  let shownDate = '';

  const controller = window.MapSheet.attach(sheet, {
    triggerSelector: TOGGLE_SELECTOR,
    onTeardown: function () {
      if (inFlight) inFlight.abort();
      inFlight = null;
      shownDate = '';
      sheet.replaceChildren();
      if (toggle) toggle.setAttribute('aria-expanded', 'false');
    },
  });

  // Spared by the calendar as the object sheets are (map_overlay_exclusivity.js):
  // picking a day is how this card changes day. Replaces the entry attach made.
  // ``roundelPanel`` (SNOW-1516): the sun's own panel, so the layers menu and
  // legend card close it even on a wide screen — one inverted roundel at a time.
  window.pwaMapOverlays?.register(sheet.id, {
    isOpen: controller.isOpen,
    close: controller.close,
    objectSheet: true,
    roundelPanel: true,
  });

  /** @returns {HTMLElement|null} The cards' container now in the card. */
  function rowsEl() {
    return sheet.querySelector('[data-today-rows]');
  }

  /**
   * Show the day the cards are for after the title ("Today Tue 1 Dec"),
   * or nothing. The label is the server's (``data-today-day-label``), so a
   * card left open overnight names the day it shows, not the clock's.
   *
   * @param {string} label
   */
  function paintDay(label) {
    const slot = sheet.querySelector('[data-sheet-title-date]');
    if (slot) slot.textContent = label;
  }

  /**
   * Say the cards could not be loaded, in place of whatever is there.
   *
   * @param {HTMLElement} rows
   */
  function showError(rows) {
    const p = document.createElement('p');
    p.className = 'text-sm text-text-2';
    p.setAttribute('data-today-error', '');
    p.textContent = STRINGS.error;
    rows.replaceChildren(p);
    rows.removeAttribute('aria-busy');
    paintDay('');
  }

  /**
   * The day the server chose, from the response's HX-Trigger header.
   *
   * @param {Response} res
   * @returns {string}
   */
  function chosenDay(res) {
    const header = res.headers && res.headers.get('HX-Trigger');
    if (!header) return '';
    try {
      const parsed = JSON.parse(header);
      return (parsed && parsed[SHOWN_EVENT] && parsed[SHOWN_EVENT].date) || '';
    } catch {
      return '';
    }
  }

  /**
   * Load the cards for a day into the card, keeping the last ones up,
   * dimmed, until the answer lands. With no day the server picks the
   * alert's, and the map's date row is moved to it.
   *
   * @param {string} day ``YYYY-MM-DD``, or "" for the server's choice.
   * @returns {Promise<void>}
   */
  async function load(day) {
    const rows = rowsEl();
    const base = rows ? rows.dataset.todayUrl || '' : '';
    if (!rows || !base) return;
    if (inFlight) inFlight.abort();
    const ask = new AbortController();
    inFlight = ask;
    if (shownDate) rows.setAttribute('aria-busy', 'true');
    const url = day ? base + '?d=' + encodeURIComponent(day) : base;
    let res;
    let html;
    try {
      res = await fetch(url, {
        credentials: 'same-origin',
        headers: { 'HX-Request': 'true' },
        signal: ask.signal,
      });
      html = res.ok ? await res.text() : '';
    } catch {
      if (ask.signal.aborted) return;
      if (inFlight === ask) inFlight = null;
      showError(rows);
      return;
    }
    if (ask.signal.aborted || inFlight !== ask) return;
    inFlight = null;
    if (!res.ok) {
      showError(rows);
      return;
    }
    // The server's own fragment (public/partials/_today_sheet_body.html),
    // escaped there; nothing in it is built here.
    rows.innerHTML = html;
    rows.removeAttribute('aria-busy');
    rows.scrollTop = 0;
    const body = rows.querySelector('[data-today-date]');
    shownDate = day || chosenDay(res) || (body && body.getAttribute('data-today-date')) || '';
    paintDay((body && body.getAttribute('data-today-day-label')) || '');
    // The server chose the day: the date row goes there. Set first, so the
    // date-changed the commit announces is this day, not a new one.
    const picked = !day ? chosenDay(res) : '';
    if (picked && picked !== mapDate) {
      document.dispatchEvent(
        new CustomEvent('snowdesk:scrub-to', {
          detail: { date: picked, source: 'today-panel' },
        })
      );
    }
  }

  /**
   * Leave Terrain for Conditions, keeping the map's day. Terrain hides the
   * date row, the card's only day control, and a region opened from a card
   * in Terrain would go to Conditions on today, not the card's day.
   * window.pwaMapMode is map_mode.js's, there only behind the map_modes
   * flag, so it is read at the moment of use.
   *
   * @returns {void}
   */
  function toDated() {
    const mode = window.pwaMapMode;
    if (mode && mode.isTerrain()) mode.set('dated');
  }

  /**
   * Stop a load still under way and undim the cards: the date row is back
   * on the day they show, so its answer would be for a day nobody sees.
   *
   * @returns {void}
   */
  function cancelLoad() {
    if (!inFlight) return;
    inFlight.abort();
    inFlight = null;
    const rows = rowsEl();
    if (rows) rows.removeAttribute('aria-busy');
  }

  /**
   * Open the card. Shut, it rises with the cards for the alert's day and
   * moves the date row there; `followMap` (the back pill) keeps the map's
   * day instead. Open already, it only reloads the alert's day.
   *
   * @param {{ followMap?: boolean }} [options]
   * @returns {void}
   */
  function open(options) {
    const followMap = !!(options && options.followMap);
    toDated();
    if (window.pwaTodaySeen) window.pwaTodaySeen.markSeen();
    paintDot();
    if (controller.isOpen()) {
      load(followMap ? mapDate : '');
      return;
    }
    sheet.replaceChildren(template.content.cloneNode(true));
    controller.open();
    if (toggle) toggle.setAttribute('aria-expanded', 'true');
    load(followMap ? mapDate : '');
  }

  /** Close the card. The map stays on the day it shows. */
  function close() {
    controller.close();
  }

  if (toggle) {
    toggle.addEventListener('click', function () {
      if (controller.isOpen()) close();
      else open();
    });
  }

  // The date row moved: the cards follow it. Back on the day they show, a
  // load for the day it passed through is dropped.
  document.addEventListener('snowdesk:date-changed', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail;
    mapDate = (detail && detail.date) || mapDate;
    if (!controller.isOpen() || !mapDate) return;
    if (mapDate === shownDate) {
      cancelLoad();
      return;
    }
    load(mapDate);
  });

  // A followed card hands over to its region: map_panel_trail.js read the
  // link in the capture phase and opens the region in the bubble phase, so
  // stepping out of the way here loses nothing.
  sheet.addEventListener('click', function (event) {
    const target = /** @type {HTMLElement} */ (event.target);
    if (!target || !target.closest) return;
    if (target.closest('a[data-panel-open]')) close();
  });

  // A tapped alert while the map is open (static/js/sw.js).
  if (navigator.serviceWorker && typeof navigator.serviceWorker.addEventListener === 'function') {
    navigator.serviceWorker.addEventListener('message', function (event) {
      const data = /** @type {MessageEvent} */ (event).data;
      if (data && data.type === 'open-today') open();
    });
  }

  loadAlerts();

  window.pwaTodayPanel = Object.freeze({
    open: open,
    close: close,
    isOpen: controller.isOpen,
  });
}());
