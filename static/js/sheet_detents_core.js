// @ts-check
/*
 * static/js/sheet_detents_core.js — where a phone map sheet settles after a
 * drag (SNOW-1097).
 *
 * Below the `sm` breakpoint a sheet that declares detents
 * (includes/_overlay_sheet.html's `detents`) rests at one of up to three
 * heights: PEEK (a short summary, the map left clear), HALF (the detail
 * beside the ground) and FULL (the map covered, the body scrolls). A drag on
 * the handle moves the sheet freely; when the finger lifts, the sheet has to
 * pick one of them. This module is that choice, and nothing else: pure
 * functions of numbers and detent names, no DOM, so the rules are tested in
 * Vitest (tests/js/test_sheet_detents_core.js) and map_sheet.js only binds
 * them to pointer events.
 *
 * THE RULE (SNOW-1524). A drag moves the sheet ONE detent in the direction
 * it went, from the detent it started at: up a level for a drag up, down a
 * level for a drag down, whatever height the finger let go at (Hugo,
 * 16 Nov 2026: dragging moves up or down). The direction is the sign of
 * the release height less the start detent's height, unless the release
 * is a flick — faster than `FLICK_VELOCITY` — whose own direction wins, so
 * a quick flick back against a long drag goes the way the finger last
 * went. A release where it began, with no flick, stays put. Down from the
 * lowest detent closes the sheet, but only when the release, projected
 * forward by its velocity over `PROJECTION_MS`, falls below
 * `CLOSE_FRACTION` of that detent: a short tug down snaps back. Detents a
 * sheet cannot reach by a drag (the caller passes only the reachable ones)
 * are stepped over.
 *
 * Until SNOW-1524 the sheet settled at the detent nearest the projected
 * release, so a drag that stopped short landed back where it began; a
 * caller that passes no `start` still gets that rule.
 *
 * Heights are in CSS pixels measured from the bottom of the sheet, so a
 * larger number is a taller sheet. Velocity is in pixels per millisecond and
 * positive while the sheet GROWS (the finger moving up).
 */

(function sheetDetentsCoreInit() {
  'use strict';

  /** The order detents rise in. A sheet declares a subset of these. */
  var ORDER = Object.freeze(['peek', 'half', 'full']);

  /**
   * How far ahead a release velocity is projected, in milliseconds. Long
   * enough that a deliberate flick from peek reaches half, short enough
   * that a slow drag that stops between two detents is not thrown on.
   */
  var PROJECTION_MS = 150;

  /**
   * A release projected below this fraction of the lowest detent closes the
   * sheet. Half the lowest detent: the reader has visibly pulled most of it
   * away, so settling back up would fight them.
   */
  var CLOSE_FRACTION = 0.5;

  /**
   * A release faster than this, in px/ms, is a flick: its own direction
   * decides where the sheet goes, over the drag's. About a screen a
   * second — a deliberate throw, not the tail of a slow drag.
   */
  var FLICK_VELOCITY = 0.5;

  /**
   * The detents a sheet declares, in rising order, with unknown names and
   * duplicates dropped.
   *
   * @param {string|null|undefined} declared Comma-separated detent names, as
   *   the template's `data-detents` attribute carries them.
   * @returns {Array<string>} Never contains a name outside ORDER.
   */
  function parseDetents(declared) {
    if (!declared) return [];
    var names = String(declared)
      .split(',')
      .map(function (name) {
        return name.trim();
      });
    return ORDER.filter(function (name) {
      return names.indexOf(name) !== -1;
    });
  }

  /**
   * The detent a sheet opens at: the requested one when it is declared,
   * otherwise the lowest declared detent.
   *
   * @param {Array<string>} detents Declared detents, rising.
   * @param {string|null|undefined} requested
   * @returns {string|null} Null when nothing is declared.
   */
  function initialDetent(detents, requested) {
    if (!detents.length) return null;
    if (requested && detents.indexOf(requested) !== -1) return requested;
    return detents[0];
  }

  /**
   * The detent the handle button moves to: the next one up, and back to the
   * lowest from the top. A press on the handle is the keyboard and switch
   * user's way through the three states, so it cycles rather than toggling
   * between two.
   *
   * @param {Array<string>} detents Declared detents, rising.
   * @param {string|null|undefined} current
   * @returns {string|null} Null when nothing is declared.
   */
  function nextDetent(detents, current) {
    if (!detents.length) return null;
    var at = current ? detents.indexOf(current) : -1;
    if (at === -1) return detents[0];
    return detents[(at + 1) % detents.length];
  }

  /**
   * Keep a dragged height between nothing and the full detent: the sheet
   * may be pulled down to its close, but never up past the screen.
   *
   * @param {number} height The height the finger would make.
   * @param {number} max The full detent's height (or the tallest declared).
   * @returns {number}
   */
  function clampHeight(height, max) {
    if (!Number.isFinite(height)) return 0;
    if (height < 0) return 0;
    if (Number.isFinite(max) && height > max) return max;
    return height;
  }

  /**
   * Where a released sheet settles.
   *
   * @param {{
   *   detents: Array<string>,
   *   heights: Record<string, number>,
   *   height: number,
   *   velocity?: number,
   *   start?: string|null,
   *   startHeight?: number,
   * }} release
   *   `detents` — the detents a drag may reach, rising.
   *   `heights` — each detent's height in px (the start's too, when it is
   *     not one of `detents`).
   *   `height` — the sheet's height at release.
   *   `velocity` — px/ms at release, positive while growing; 0 if unknown.
   *   `start` — the detent the drag began at. Without it the sheet settles
   *     at the detent nearest the projected release (the rule before
   *     SNOW-1524).
   *   `startHeight` — the sheet's height when the drag began, which the
   *     direction is measured from; the start detent's height without it.
   * @returns {string|null} A detent name from `detents`, `'close'`, or null
   *   when nothing is declared.
   */
  function settle(release) {
    var detents = release.detents;
    if (!detents.length) return null;
    var velocity = Number.isFinite(release.velocity) ? Number(release.velocity) : 0;
    var projected = release.height + velocity * PROJECTION_MS;
    var lowest = release.heights[detents[0]];
    var start = release.start || '';
    var startAt = start ? ORDER.indexOf(start) : -1;
    var startHeight = Number.isFinite(release.startHeight)
      ? Number(release.startHeight)
      : start ? release.heights[start] : NaN;
    if (startAt === -1 || !Number.isFinite(startHeight)) return nearest(release, projected, lowest);

    var direction = Math.sign(release.height - startHeight);
    if (Math.abs(velocity) >= FLICK_VELOCITY) direction = Math.sign(velocity);
    if (direction === 0) {
      return detents.indexOf(start) !== -1 ? start : nearest(release, release.height, lowest);
    }

    var above = detents.filter(function (name) {
      return ORDER.indexOf(name) > startAt;
    });
    var below = detents.filter(function (name) {
      return ORDER.indexOf(name) < startAt;
    });
    if (direction > 0) {
      if (above.length) return above[0];
      return detents.indexOf(start) !== -1 ? start : detents[detents.length - 1];
    }
    if (below.length) return below[below.length - 1];
    // Down from the lowest detent: a close, unless the sheet was only tugged.
    return projected < lowest * CLOSE_FRACTION ? 'close' : detents[0];
  }

  /**
   * The detent nearest a height, or `'close'` below the close threshold —
   * the settle rule for a release with no start detent.
   *
   * @param {{detents: Array<string>, heights: Record<string, number>}} release
   * @param {number} projected
   * @param {number} lowest The lowest detent's height.
   * @returns {string}
   */
  function nearest(release, projected, lowest) {
    if (projected < lowest * CLOSE_FRACTION) return 'close';
    var best = release.detents[0];
    var bestDistance = Infinity;
    release.detents.forEach(function (name) {
      var distance = Math.abs(release.heights[name] - projected);
      if (distance < bestDistance) {
        best = name;
        bestDistance = distance;
      }
    });
    return best;
  }

  window.pwaSheetDetentsCore = Object.freeze({
    ORDER: ORDER,
    PROJECTION_MS: PROJECTION_MS,
    CLOSE_FRACTION: CLOSE_FRACTION,
    FLICK_VELOCITY: FLICK_VELOCITY,
    parseDetents: parseDetents,
    initialDetent: initialDetent,
    nextDetent: nextDetent,
    clampHeight: clampHeight,
    settle: settle,
  });
})();
