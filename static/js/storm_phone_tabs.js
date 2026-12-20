// @ts-check
/**
 * static/js/storm_phone_tabs.js — the weather page's Map / Forecast tabs on
 * a phone (Hugo, 20 Dec 2026, mockup v14 option A).
 *
 * The tabs are a radio group (includes/_segmented_option.html) and CSS
 * alone switches the two panels, through :has() on the checked radio
 * (weather_site/weather_page.html). This script adds two things CSS cannot:
 *
 *   - a tap on a day in the Forecast tab ([data-day-link], which
 *     storm_days.js shows on the map) opens the Map tab, so the reader sees
 *     the day they picked;
 *   - opening the Map tab tells MapLibre to measure its canvas again (a
 *     window resize event), since the map may have been laid out while
 *     hidden.
 *
 * Markup contract:
 *   [data-storm-phone-tabs]                 the fieldset of the tabs.
 *   input[name="weather-tab"][value=map]    the Map tab's radio.
 *   [data-testid="phone-tab-forecast"]      the Forecast panel.
 *
 * Exports (frozen `self.pwaStormPhoneTabs`):
 *   init(doc)  → wire the page; false when it has no tabs
 *   showMap(doc) → check the Map tab and resize the map
 */
(function () {
  'use strict';

  /**
   * Check the Map tab, if it is not, and let the map measure itself.
   *
   * @param {Document} doc
   */
  function showMap(doc) {
    var radio = /** @type {?HTMLInputElement} */ (
      doc.querySelector('input[name="weather-tab"][value="map"]')
    );
    if (!radio || radio.checked) return;
    radio.checked = true;
    resize(doc);
  }

  /**
   * Fire a window resize, which MapLibre listens for.
   *
   * @param {Document} doc
   */
  function resize(doc) {
    var view = doc.defaultView;
    if (view) view.dispatchEvent(new Event('resize'));
  }

  /**
   * Wire the tabs.
   *
   * @param {Document} doc
   * @returns {boolean} whether the page has tabs
   */
  function init(doc) {
    var tabs = doc.querySelector('[data-storm-phone-tabs]');
    if (!tabs) return false;
    tabs.addEventListener('change', function (event) {
      var target = /** @type {?HTMLInputElement} */ (event.target);
      if (target && target.value === 'map' && target.checked) resize(doc);
    });
    doc.addEventListener('click', function (event) {
      var target = /** @type {?Element} */ (event.target);
      if (!target || !target.closest) return;
      if (!target.closest('[data-testid="phone-tab-forecast"] [data-day-link]')) return;
      showMap(doc);
    });
    return true;
  }

  self.pwaStormPhoneTabs = Object.freeze({ init: init, showMap: showMap });

  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', function () {
        init(document);
      });
    } else {
      init(document);
    }
  }
})();
