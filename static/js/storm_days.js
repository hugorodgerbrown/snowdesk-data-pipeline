// @ts-check
/*
 * static/js/storm_days.js — switch the storm page's map between days at once
 * (SNOW-1661).
 *
 * The storm page (templates/weather_site/_storm_map.html) draws every day of
 * the run into the map, each day's dots, wind arrows and wind line in its own
 * [data-map-day] layer, all but the shown one ``hidden``. A click on any
 * [data-day-link] — a day tab or a country card's day line — shows that day's
 * layers, moves aria-current="date" to its tab, points the forecast arrows
 * at the same day, sets the map's viewBox and label from the day's layer,
 * and pushes the link's URL, so the address bar, Back and a shared link all
 * name the day. Nothing is fetched.
 *
 * Without this script each link is a plain link to the full page for its day.
 * A modified click (new tab, new window) is left to the browser.
 *
 * Markup contract:
 *   [data-storm-map]          the map's <svg>.
 *   [data-map-day="YYYY-MM-DD"]  a day's layers; the one inside the svg also
 *                             carries data-view-box and data-label.
 *   [data-day-link="YYYY-MM-DD"]  a link that shows that day; the day tabs
 *                             also carry data-testid="day-tab".
 *   [data-run-link]           an earlier or later forecast's arrow; its
 *                             ?day= follows the shown day, so stepping
 *                             between forecasts keeps the day (Hugo,
 *                             12 Dec 2026: compare one day across runs).
 */

(function () {
  'use strict';

  /**
   * Show one day: its layers, its tab, its viewBox and label.
   *
   * @param {string} day The day, as YYYY-MM-DD.
   * @returns {boolean} Whether the page holds that day.
   */
  function show(day) {
    var svg = document.querySelector('[data-storm-map]');
    if (!svg) return false;
    var layer = svg.querySelector('[data-map-day="' + day + '"]');
    if (!layer) return false;
    document.querySelectorAll('[data-map-day]').forEach(function (each) {
      each.toggleAttribute('hidden', each.getAttribute('data-map-day') !== day);
    });
    document.querySelectorAll('[data-testid="day-tab"]').forEach(function (tab) {
      if (tab.getAttribute('data-day-link') === day) {
        tab.setAttribute('aria-current', 'date');
      } else {
        tab.removeAttribute('aria-current');
      }
    });
    document.querySelectorAll('[data-run-link]').forEach(function (link) {
      var href = link.getAttribute('href');
      if (!href) return;
      var url = new URL(href, window.location.href);
      url.searchParams.set('day', day);
      link.setAttribute('href', url.pathname + url.search);
    });
    var box = layer.getAttribute('data-view-box');
    if (box) svg.setAttribute('viewBox', box);
    var label = layer.getAttribute('data-label');
    if (label) svg.setAttribute('aria-label', label);
    return true;
  }

  /** @returns {string | null} the day the tabs mark as shown. */
  function shownDay() {
    var tab = document.querySelector('[data-testid="day-tab"][aria-current="date"]');
    return tab ? tab.getAttribute('data-day-link') : null;
  }

  var opening = shownDay();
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
    var href = link.getAttribute('href');
    if (href && day !== (window.history.state && window.history.state.stormDay)) {
      window.history.pushState({ stormDay: day }, '', href);
    }
  });

  window.addEventListener('popstate', function (event) {
    var state = /** @type {PopStateEvent} */ (event).state;
    var day = state && state.stormDay ? state.stormDay : opening;
    if (day) show(day);
  });
})();
