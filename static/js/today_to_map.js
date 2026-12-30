// @ts-check
/*
 * static/js/today_to_map.js — in the phone's bar by subject, the Today page
 * is the map's Avalanche panel (SNOW-1751).
 *
 * Every alert opens /today/. With the map already open, sw.js brings it
 * forward and the panel opens there; with nothing open the page itself
 * loads, and this sends it on. public/today.html loads it, after
 * phone_tabs_core.js, only while the phone_tabs flag is on, and it acts only
 * on a phone that draws that bar, so a phone without it, a tablet and a
 * desktop keep the page, the map's sidebar or not (SNOW-1774).
 *
 *   /today/          → /map/?panel=today, which opens the panel on today
 *   /today/<date>/   → /map/?tab=avalanche&d=<date>
 *
 * `replace`, so Back does not return to a page that sends you on.
 */
(function todayToMap() {
  'use strict';

  if (!self.pwaPhoneTabsCore?.onPhone()) return;
  const marker = /** @type {HTMLElement|null} */ (document.querySelector('[data-today-map-url]'));
  if (marker?.dataset.todayMapUrl) window.location.replace(marker.dataset.todayMapUrl);
}());
