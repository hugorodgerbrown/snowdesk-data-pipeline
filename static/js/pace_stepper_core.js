// @ts-check
/*
 * static/js/pace_stepper_core.js — the pace editor's arithmetic (SNOW-1650).
 *
 * Settings' "Your pace" editor shows each rate as an M stepper in steps of
 * 0.1, and the m/h beside it follows as it changes. Both are sums, kept
 * here so they are tested without a browser
 * (tests/js/test_pace_stepper_core.js); static/js/pace_stepper.js wires
 * them to the page.
 *
 * The m/h is the one apps.trips.services.pace shows for a rate set by
 * hand (track.pace.estimated_m_per_h): the height an hour at a typical
 * tour's gradient of 200 m per kilometre along, to the nearest ten.
 *
 * Exports (frozen `self.pwaPaceStepperCore`):
 *   MIN, MAX, STEP              the range and the step of a rate
 *   step(value, direction)      → the rate one step up (1) or down (-1),
 *                                 kept in range, to one decimal; MIN
 *                                 from an empty input
 *   metresPerHour(munter)       → whole metres an hour, to the nearest ten,
 *                                 or null for a value that is no rate
 */

(function () {
  'use strict';

  var MIN = 1;
  var MAX = 20;
  var STEP = 0.1;
  var HEIGHT_PER_KM = 200;

  /**
   * @param {number} value
   * @returns {number}
   */
  function tenths(value) {
    return Math.round(value * 10) / 10;
  }

  /**
   * @param {number} value  The rate shown, or NaN when the input is empty.
   * @param {number} direction  1 for faster, -1 for slower.
   * @returns {number}
   */
  function step(value, direction) {
    if (!isFinite(value)) return MIN;
    var next = tenths(value + direction * STEP);
    return Math.min(MAX, Math.max(MIN, next));
  }

  /**
   * @param {number} munter
   * @returns {number | null}
   */
  function metresPerHour(munter) {
    if (!isFinite(munter) || munter <= 0) return null;
    var unitsPerKm = 1 + HEIGHT_PER_KM / 100;
    return Math.floor((munter / unitsPerKm) * HEIGHT_PER_KM / 10 + 0.5) * 10;
  }

  self.pwaPaceStepperCore = Object.freeze({
    MIN: MIN,
    MAX: MAX,
    STEP: STEP,
    step: step,
    metresPerHour: metresPerHour,
  });
})();
