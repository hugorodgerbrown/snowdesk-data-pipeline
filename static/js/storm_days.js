// @ts-check
/*
 * static/js/storm_days.js — switch the storm page's map between days at once
 * (SNOW-1661).
 *
 * The storm page (templates/weather_site/_weather_map.html) holds every day of
 * the run: each day's heading, wind line and wind arrows in its own [data-map-day]
 * element, all but the shown one ``hidden``, and every day's dots in the
 * map's one dots layer (SNOW-1665). A click on any [data-day-link] — a day
 * tab or a day heading in the snowfall table — shows that day's wind, moves
 * aria-current="date" to its tab, shades the day's column (or, on a phone,
 * row) of the snowfall table, points the forecast arrows at the same
 * day, sets the map's label from the day's arrow layer, sets the map root's
 * data-shown-day and dispatches DAY_EVENT on it, so storm_map.js filters
 * the dots to the day, and pushes the link's URL, so the address bar, Back
 * and a shared link all name the day. Nothing is fetched, and the camera is
 * left where the reader put it.
 *
 * The timeline (static/js/storm_timeline.js, SNOW-1693) moves the day as its
 * hour crosses midnight through the same path: `self.pwaStormDays.show(day,
 * {replace: true})` shows the day and names its tab's URL in the current
 * history entry, so playback never fills Back with one entry a day. A click on a day
 * link, or Back, shows its day and then dispatches SHOWN_EVENT on the
 * document, `detail.day` the day, so the timeline can jump to that day's
 * 23:00; a day the timeline shows itself dispatches nothing.
 *
 * Without this script each link is a plain link to the full page for its day.
 * A modified click (new tab, new window) is left to the browser.
 *
 * Markup contract:
 *   [data-storm-map]          the map's root; its data-shown-day names the
 *                             shown day, and it hears DAY_EVENT.
 *   [data-map-day="YYYY-MM-DD"]  a day's heading and wind; the arrow layer inside the
 *                             map root also carries data-label. One that also
 *                             carries data-keep-space is never ``hidden``: an
 *                             off day's gets data-off (drawn invisible), inert
 *                             and aria-hidden, so its stack keeps its height.
 *   [data-day-link="YYYY-MM-DD"]  a link that shows that day; the day tabs
 *                             also carry data-testid="day-tab". A past
 *                             day's tab (SNOW-1698) also carries data-past,
 *                             which only styles it: it switches like any
 *                             other, and storm_map.js and
 *                             storm_timeline.js tell a past day from the
 *                             day the events name.
 *   [data-day-cell="YYYY-MM-DD"]  a snowfall table cell or heading of that
 *                             day; the shown day's carry data-shown, which
 *                             shades them.
 *   [data-run-link]           an earlier or later forecast's arrow; its
 *                             ?day= follows the shown day, so stepping
 *                             between forecasts keeps the day (Hugo,
 *                             12 Dec 2026: compare one day across runs).
 */

(function () {
  'use strict';

  /** The event storm_map.js hears on the map root: `detail.day` is shown. */
  var DAY_EVENT = 'storm-map:day';

  /** The event dispatched on the document after a reader picks a day, or Back. */
  var SHOWN_EVENT = 'storm-days:shown';

  /**
   * Push a day's history entry, unless it is the entry already current.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   * @param {?string} href The URL that names it.
   */
  function pushDay(day, href) {
    if (href && day !== (window.history.state && window.history.state.stormDay)) {
      window.history.pushState({ stormDay: day }, '', href);
    }
  }

  /**
   * Tell the timeline a reader showed a day.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   */
  function announce(day) {
    document.dispatchEvent(new CustomEvent(SHOWN_EVENT, { detail: { day: day } }));
  }

  /**
   * Show one day: its wind, its tab, its table cells, its label and its dots.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   * @param {{push?: boolean, replace?: boolean}} [options] `push`: also
   *     push the day's tab URL, so the address bar and Back name it;
   *     `replace`: name it in the current entry instead (the timeline's
   *     midnight, so playback adds no entries to Back).
   * @returns {boolean} Whether the page holds that day.
   */
  function show(day, options) {
    var root = document.querySelector('[data-storm-map]');
    if (!root) return false;
    var layer = root.querySelector('[data-map-day="' + day + '"]');
    if (!layer) return false;
    document.querySelectorAll('[data-map-day]').forEach(function (each) {
      var off = each.getAttribute('data-map-day') !== day;
      if (each.hasAttribute('data-keep-space')) {
        // Kept in the layout but invisible and out of reach, so the block
        // keeps the height of its tallest day and nothing below it moves.
        each.toggleAttribute('data-off', off);
        each.toggleAttribute('inert', off);
        if (off) each.setAttribute('aria-hidden', 'true');
        else each.removeAttribute('aria-hidden');
      } else {
        each.toggleAttribute('hidden', off);
      }
    });
    document.querySelectorAll('[data-testid="day-tab"]').forEach(function (tab) {
      if (tab.getAttribute('data-day-link') === day) {
        tab.setAttribute('aria-current', 'date');
      } else {
        tab.removeAttribute('aria-current');
      }
    });
    document.querySelectorAll('[data-day-cell]').forEach(function (cell) {
      cell.toggleAttribute('data-shown', cell.getAttribute('data-day-cell') === day);
    });
    document.querySelectorAll('[data-run-link]').forEach(function (link) {
      var href = link.getAttribute('href');
      if (!href) return;
      var url = new URL(href, window.location.href);
      url.searchParams.set('day', day);
      link.setAttribute('href', url.pathname + url.search);
    });
    var label = layer.getAttribute('data-label');
    if (label) root.setAttribute('aria-label', label);
    root.setAttribute('data-shown-day', day);
    root.dispatchEvent(new CustomEvent(DAY_EVENT, { detail: { day: day } }));
    if (options && (options.push || options.replace)) {
      var tab = document.querySelector('[data-testid="day-tab"][data-day-link="' + day + '"]');
      var href = tab ? tab.getAttribute('href') : null;
      if (options.replace) {
        if (href) window.history.replaceState({ stormDay: day }, '', href);
      } else {
        pushDay(day, href);
      }
    }
    return true;
  }

  /**
   * @returns {string | null} the day the page opened on: the map's
   * data-shown-day, which a past day (no marker for now) carries too.
   */
  function openingDay() {
    var root = document.querySelector('[data-storm-map]');
    return root ? root.getAttribute('data-shown-day') : null;
  }

  var opening = openingDay();
  if (opening) {
    window.history.replaceState({ stormDay: opening }, '', window.location.href);
  }

  document.addEventListener('click', function (event) {
    var mouse = /** @type {MouseEvent} */ (event);
    if (mouse.defaultPrevented || mouse.button !== 0) return;
    if (mouse.metaKey || mouse.ctrlKey || mouse.shiftKey || mouse.altKey) return;
    var target = /** @type {Element | null} */ (event.target);
    var link = target && target.closest ? target.closest('[data-day-link]') : null;
    if (!link) return;
    var day = link.getAttribute('data-day-link') || '';
    if (!show(day)) return;
    event.preventDefault();
    pushDay(day, link.getAttribute('href'));
    announce(day);
  });

  window.addEventListener('popstate', function (event) {
    var state = /** @type {PopStateEvent} */ (event).state;
    var day = state && state.stormDay ? state.stormDay : opening;
    if (day && show(day)) announce(day);
  });

  self.pwaStormDays = Object.freeze({ SHOWN_EVENT: SHOWN_EVENT, show: show });
})();
