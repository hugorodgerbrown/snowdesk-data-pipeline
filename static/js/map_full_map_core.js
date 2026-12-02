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
 * THE CREDITS (SNOW-1605). In full map the map data credits fold behind a
 * small (i) in the corner. creditsOpen says whether they show after each
 * event: they open when full map turns on or the page boots in it, a tap
 * flips them, the reader's own pan or zoom folds them, and a move the map
 * makes itself (Locate me, the compass, a search result) leaves them be.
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

  /**
   * Whether full map's credits show after an event.
   *
   * @param {'enter'|'tap'|'move'|'exit'} event What happened: full map
   *   turned on (or booted on), a tap on the (i), a map move, or full map
   *   turned off.
   * @param {boolean} open Whether the credits show now.
   * @param {{user?: boolean}} [detail] For a move, whether the reader made
   *   it.
   * @returns {boolean} Whether the credits show next.
   */
  function creditsOpen(event, open, detail) {
    if (event === 'enter') return true;
    if (event === 'exit') return false;
    if (event === 'tap') return !open;
    if (event === 'move') return detail && detail.user ? false : open;
    return open;
  }

  self.pwaMapFullMapCore = Object.freeze({
    KEY: KEY,
    ATTRIBUTE: ATTRIBUTE,
    ROTATED_DEGREES: ROTATED_DEGREES,
    read: read,
    write: write,
    next: next,
    isRotated: isRotated,
    creditsOpen: creditsOpen,
  });
})();
