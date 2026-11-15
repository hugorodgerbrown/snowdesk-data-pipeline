// @ts-check
/**
 * static/js/today_seen.js — the Today page marks this device's alerts seen.
 *
 * The alert dot (the sun roundel's on the map, and the installed app's
 * Today tab, mirrored from it by static/js/app_tabbar.js) shows while the
 * newest alert was sent after this device last opened Today. Since the
 * Today page (/today/, SNOW-1497) is where every alert lands and the app's
 * Today tab leads there, opening the page counts as seeing them: it writes
 * the time now under the key static/js/today_panel.js reads and writes
 * (`snowdesk:alerts-seen`, the bell's from SNOW-1333). Alert times are ISO
 * strings in UTC, compared as strings, so now as an ISO string in UTC sorts
 * after every alert sent before it.
 *
 * Loaded by public/today.html for a signed-in reader only. Storage refused
 * (a private window) leaves the dot as it was.
 */

(function todaySeenInit() {
  'use strict';

  try {
    window.localStorage.setItem('snowdesk:alerts-seen', new Date().toISOString());
  } catch {
    // Storage refused: the dot simply stays.
  }
}());
