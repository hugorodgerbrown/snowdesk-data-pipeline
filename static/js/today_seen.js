// @ts-check
/**
 * static/js/today_seen.js — opening Today marks this device's alerts seen.
 *
 * The alert dot (the Avalanche tab's, static/js/phone_tabs.js) shows while the
 * newest alert was sent after this device last opened Today. Today is where
 * every alert lands, so opening it counts as seeing them: the time now is
 * written under `snowdesk:alerts-seen` (the bell's key, from SNOW-1333),
 * which static/js/phone_tabs.js compares the newest alert's time with.
 * Alert times are ISO strings in UTC, compared as strings, so now as an ISO
 * string in UTC sorts after every alert sent before it.
 *
 * One rule in one place (SNOW-1507): window.pwaTodaySeen is the read and the
 * write, for the two ways in.
 *
 *   - THE PAGE. public/today.html marks its signed-in body
 *     `data-today-mark-seen` and loads this file; on load it marks the
 *     alerts seen.
 *   - THE MAP'S AVALANCHE PANEL. phone_tabs.js reads the time through
 *     `read()` to paint the dot and calls `markSeen()` whenever the panel
 *     opens. The map has no `data-today-mark-seen`, so loading this file
 *     there marks nothing.
 *
 * Storage refused (a private window) leaves the dot as it was.
 */

(function todaySeenInit() {
  'use strict';

  var KEY = 'snowdesk:alerts-seen';

  /** @returns {string} When this device last opened Today, or "". */
  function read() {
    try {
      return window.localStorage.getItem(KEY) || '';
    } catch {
      return '';
    }
  }

  /** Mark this device's alerts seen, as of now. */
  function markSeen() {
    try {
      window.localStorage.setItem(KEY, new Date().toISOString());
    } catch {
      // Storage refused: the dot simply stays.
    }
  }

  window.pwaTodaySeen = Object.freeze({ KEY: KEY, read: read, markSeen: markSeen });

  if (document.querySelector('[data-today-mark-seen]')) markSeen();
}());
