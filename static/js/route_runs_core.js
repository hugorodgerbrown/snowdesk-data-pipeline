/*
 * static/js/route_runs_core.js — Choose runs' pure half (SNOW-1732): what
 * the ticked runs keep, what they add up to, and how each is written.
 *
 * The owner ticks the climbs and descents of a recorded day to keep, in
 * the chooser (templates/includes/_route_runs_panel.html). The server lists
 * the runs (routes:runs / trips:runs, apps/routes/services/edits.py
 * `recording_runs`), each in metres along the ORIGINAL; this module turns
 * the ticks into the `kept` windows the edit endpoint takes, sums the
 * footer's totals and writes each row's figures. No DOM, no globals read
 * at parse time, so every rule is covered in tests/js/test_route_runs_core.js.
 * static/js/route_runs.js is the DOM half.
 *
 * ## Windows
 *
 * One window per ticked run, in order along the day. Two ticked runs that
 * meet (a descent straight into a climb) are one window, not two with a
 * gap of nothing between them: the line only breaks where something was
 * left out.
 *
 * ## Exports (frozen `self.pwaRouteRunsCore`)
 *
 *   JOIN_M                         — how near two runs' ends meet, metres
 *   windowsFor(runs, ticked)       → [[from_m, to_m], …] for `kept`
 *   initialTicks(runs)             → the runs the server marked `kept`
 *   totals(runs, ticked)           → {count, distanceM, ascentM, descentM, durationS}
 *   duration(seconds, strings)     → "1h14", "45min"
 *   figures(run, strings)          → "923m · 6.1km · 12:36"
 *   totalsLine(sum, timed, strings)→ "12.7km · 23m ↑ · 2118m ↓ · 1h14"
 *   runLabel(run, strings)         → "Descent 3"
 *   tag(run)                       → "↓3", the run's tag on the map
 *   keepLabel(n, strings)          → "Keep 2 runs"
 *   keptLabel(n, strings)          → "2 runs kept"
 *   arrivalUrl(path, spec)         → "/map/?route=<uuid>&tool=runs"
 */

// @ts-check

(function () {
  'use strict';

  /** Two runs whose ends are this near, in metres, are one window. */
  var JOIN_M = 1;

  /** A window this near both ends of the original is the whole of it, as
   * apps/routes/services/edits.py `_WHOLE_TOLERANCE_M` reads it. */
  var WHOLE_TOLERANCE_M = 1;

  /**
   * One run, as the server lists it.
   *
   * @typedef {Object} Run
   * @property {string} kind 'climb' or 'descent'.
   * @property {number} number Its place among its kind, from 1.
   * @property {number} from_m Metres along the original where it starts.
   * @property {number} to_m Where it ends.
   * @property {number} distance_m Its distance.
   * @property {number} ascent_m Its climb.
   * @property {number} descent_m Its drop.
   * @property {number} vertical_m A climb's ascent, a descent's drop.
   * @property {?string} start Its start, "HH:MM", or null untimed.
   * @property {?number} duration_s How long it took, or null untimed.
   * @property {boolean} kept Whether what is kept now overlaps it.
   */

  /**
   * Interpolate `%(name)s` placeholders.
   *
   * @param {string} template
   * @param {Object<string, string|number>} values
   * @returns {string}
   */
  function fill(template, values) {
    return String(template).replace(/%\((\w+)\)s/g, function (_m, key) {
      return Object.prototype.hasOwnProperty.call(values, key) ? String(values[key]) : '';
    });
  }

  /**
   * The `kept` windows for a set of ticks, touching runs joined.
   *
   * @param {Array<Run>} runs In order along the day.
   * @param {Array<boolean>} ticked One per run.
   * @returns {Array<Array<number>>}
   */
  function windowsFor(runs, ticked) {
    /** @type {Array<Array<number>>} */
    var windows = [];
    runs.forEach(function (run, index) {
      if (!ticked[index]) return;
      var last = windows[windows.length - 1];
      if (last && run.from_m - last[1] <= JOIN_M) {
        last[1] = Math.max(last[1], run.to_m);
      } else {
        windows.push([run.from_m, run.to_m]);
      }
    });
    return windows;
  }

  /**
   * Whether keeping these windows would change nothing: the whole of an
   * original that has never been edited (the edit endpoint refuses it).
   * Tolerance as the server's (`_WHOLE_TOLERANCE_M`, a metre).
   *
   * @param {Array<Array<number>>} windows `windowsFor`'s answer.
   * @param {{edited?: boolean, length_m?: number}} payload The runs answer.
   * @returns {boolean}
   */
  function changesNothing(windows, payload) {
    if (!payload || payload.edited !== false || typeof payload.length_m !== 'number') return false;
    return windows.length === 1
      && windows[0][0] <= WHOLE_TOLERANCE_M
      && windows[0][1] >= payload.length_m - WHOLE_TOLERANCE_M;
  }

  /**
   * The ticks the chooser opens with: the runs kept now.
   *
   * @param {Array<Run>} runs
   * @returns {Array<boolean>}
   */
  function initialTicks(runs) {
    return runs.map(function (run) { return run.kept === true; });
  }

  /**
   * The ticked runs' totals.
   *
   * @param {Array<Run>} runs
   * @param {Array<boolean>} ticked
   * @returns {{count: number, distanceM: number, ascentM: number, descentM: number, durationS: ?number}}
   *   `durationS` is null when any ticked run has no time.
   */
  function totals(runs, ticked) {
    var sum = { count: 0, distanceM: 0, ascentM: 0, descentM: 0, durationS: /** @type {?number} */ (0) };
    runs.forEach(function (run, index) {
      if (!ticked[index]) return;
      sum.count += 1;
      sum.distanceM += run.distance_m || 0;
      sum.ascentM += run.ascent_m || 0;
      sum.descentM += run.descent_m || 0;
      if (sum.durationS !== null && typeof run.duration_s === 'number') {
        sum.durationS += run.duration_s;
      } else {
        sum.durationS = null;
      }
    });
    return sum;
  }

  /**
   * A duration as the foot writes it: "1h14" past the hour, "45min" below.
   *
   * @param {number} seconds
   * @param {Object<string, string>} strings `hours` and `minutes`.
   * @returns {string}
   */
  function duration(seconds, strings) {
    var minutes = Math.round(Math.max(seconds, 0) / 60);
    if (minutes < 60) return fill(strings.minutes, { m: minutes });
    var mm = minutes % 60;
    return fill(strings.hours, { h: Math.floor(minutes / 60), mm: mm < 10 ? '0' + mm : String(mm) });
  }

  /**
   * @param {number} metres
   * @param {Object<string, string>} strings
   * @returns {string} "6.1km"
   */
  function km(metres, strings) {
    return fill(strings['figure-km'], { value: (metres / 1000).toFixed(1) });
  }

  /**
   * A row's figures: vertical, distance and, on a timed day, its start.
   *
   * @param {Run} run
   * @param {Object<string, string>} strings
   * @returns {string}
   */
  function figures(run, strings) {
    var parts = [
      fill(strings['figure-m'], { value: Math.round(run.vertical_m) }),
      km(run.distance_m, strings),
    ];
    if (run.start) parts.push(run.start);
    return parts.join(' · ');
  }

  /**
   * The foot's totals: distance, climb, drop and, on a timed day, time.
   *
   * @param {{distanceM: number, ascentM: number, descentM: number, durationS: ?number}} sum
   * @param {boolean} timed
   * @param {Object<string, string>} strings
   * @returns {string}
   */
  function totalsLine(sum, timed, strings) {
    var parts = [
      km(sum.distanceM, strings),
      fill(strings['figure-up'], { value: Math.round(sum.ascentM) }),
      fill(strings['figure-down'], { value: Math.round(sum.descentM) }),
    ];
    if (timed && typeof sum.durationS === 'number') parts.push(duration(sum.durationS, strings));
    return parts.join(' · ');
  }

  /**
   * @param {Run} run
   * @param {Object<string, string>} strings `climb` and `descent`.
   * @returns {string} "Descent 3"
   */
  function runLabel(run, strings) {
    return fill(strings[run.kind === 'climb' ? 'climb' : 'descent'], { n: run.number });
  }

  /**
   * The run's tag on the map: its direction and its number.
   *
   * @param {Run} run
   * @returns {string}
   */
  function tag(run) {
    return (run.kind === 'climb' ? '↑' : '↓') + String(run.number);
  }

  /**
   * @param {number} n
   * @param {Object<string, string>} strings
   * @returns {string} "Keep 2 runs"
   */
  function keepLabel(n, strings) {
    return n === 1 ? strings['keep-one'] : fill(strings['keep-many'], { n: n });
  }

  /**
   * @param {number} n
   * @param {Object<string, string>} strings
   * @returns {string} "2 runs kept"
   */
  function keptLabel(n, strings) {
    return n === 1 ? strings['kept-one'] : fill(strings['kept-many'], { n: n });
  }

  /**
   * The map arrival that opens a tool on a line: where an entry point
   * falls back to when the line is not on this map yet.
   *
   * @param {string} path The map's path.
   * @param {{tool: string, route?: ?string, trip?: ?string}} spec
   * @returns {string}
   */
  function arrivalUrl(path, spec) {
    var params = new URLSearchParams();
    if (spec.trip) params.set('trip', spec.trip);
    else if (spec.route) params.set('route', spec.route);
    params.set('tool', spec.tool);
    return path + '?' + params.toString();
  }

  self.pwaRouteRunsCore = Object.freeze({
    JOIN_M: JOIN_M,
    windowsFor: windowsFor,
    changesNothing: changesNothing,
    initialTicks: initialTicks,
    totals: totals,
    duration: duration,
    figures: figures,
    totalsLine: totalsLine,
    runLabel: runLabel,
    tag: tag,
    keepLabel: keepLabel,
    keptLabel: keptLabel,
    arrivalUrl: arrivalUrl,
  });
})();
