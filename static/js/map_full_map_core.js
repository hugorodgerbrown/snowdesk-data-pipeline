// @ts-check
/*
 * static/js/map_full_map_core.js — the pure half of full map (SNOW-1597).
 *
 * Full map is one roundel in the map's header (#map-full-toggle,
 * public/partials/_map_header_controls.html) that hides every map control
 * and gives the screen below the header to the map. It is `data-full-map`
 * on <html>, and static/css/map.css does the hiding.
 *
 * This file holds the rules; static/js/map_full_map.js holds the DOM and
 * MapLibre. It is its own module for the reason every `*_core.js` is: the
 * wiring reads the map at parse time, so jsdom cannot test it alone, and a
 * storage that throws (private browsing, blocked site data) must never
 * cost the reader the toggle.
 *
 * THE KEY AND THE ATTRIBUTE are restated in map.html's inline head script,
 * which sets the attribute before the first paint and cannot import this
 * file. Keep the two in step.
 *
 * TURNED. The header's compass is drawn only while full map is on and the
 * map is turned: further than half a degree either way from north, so a
 * bearing left a hair off north by an ease does not keep it on screen.
 *
 * Publishes `self.pwaMapFullMapCore`.
 */
(function mapFullMapCoreInit() {
  'use strict';

  const KEY = 'snowdesk.map.full_map';
  const ATTRIBUTE = 'data-full-map';
  const ROTATED_DEGREES = 0.5;

  /**
   * Whether the reader left full map on.
   *
   * @param {?Storage} storage Where the choice is kept, or null.
   * @returns {boolean} True only for a stored "1".
   */
  function read(storage) {
    if (!storage) return false;
    try {
      return storage.getItem(KEY) === '1';
    } catch (_e) {
      return false;
    }
  }

  /**
   * Keep the reader's choice: "1" while on, nothing while off.
   *
   * @param {?Storage} storage Where the choice is kept, or null.
   * @param {boolean} on Whether full map is on.
   * @returns {boolean} Whether the choice was kept.
   */
  function write(storage, on) {
    if (!storage) return false;
    try {
      if (on) storage.setItem(KEY, '1');
      else storage.removeItem(KEY);
      return true;
    } catch (_e) {
      return false;
    }
  }

  /**
   * The state a press on the toggle leads to.
   *
   * @param {boolean} on Whether full map is on now.
   * @returns {boolean} The other state.
   */
  function next(on) {
    return !on;
  }

  /**
   * The toggle's accessible name in a state.
   *
   * @param {boolean} on Whether full map is on.
   * @param {{enter: string, exit: string}} strings The two names.
   * @returns {string} "Show controls" while on, "Full map" while off.
   */
  function label(on, strings) {
    return on ? strings.exit : strings.enter;
  }

  /**
   * Whether the map is turned away from north, past the dead band.
   *
   * @param {number} bearing The map's bearing in degrees, any range.
   * @returns {boolean} True further than half a degree from north.
   */
  function isRotated(bearing) {
    if (!Number.isFinite(bearing)) return false;
    const signed = ((((bearing + 180) % 360) + 360) % 360) - 180;
    return Math.abs(signed) > ROTATED_DEGREES;
  }

  self.pwaMapFullMapCore = Object.freeze({
    KEY: KEY,
    ATTRIBUTE: ATTRIBUTE,
    ROTATED_DEGREES: ROTATED_DEGREES,
    read: read,
    write: write,
    next: next,
    label: label,
    isRotated: isRotated,
  });
})();
