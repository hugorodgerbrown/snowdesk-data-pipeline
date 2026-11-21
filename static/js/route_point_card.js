/*
 * static/js/route_point_card.js — the point header's DOM half: fills
 * templates/includes/_route_point_card.html for the open route's cursor
 * (SNOW-1064; a header of the route panel since SNOW-1068).
 *
 * The rail attaches the header when a route opens (route_rail.js's `open`)
 * and detaches it when the route closes. While attached it follows the
 * route cursor (route_cursor_core.js): with no index it shows UNLIT — the
 * wheel with nothing lit, a dash on each line, the clear button disabled —
 * and with one it shows that segment's wheel and words (2026-10-18: it
 * sits under the profile now, the route sheet's HALF state on a phone,
 * rather than in the route title's place). Every surface that places a point
 * already writes the cursor: a tap on the route's line (map.js) and a tap
 * on the profile (route_rail.js). Nothing here is placement.
 *
 * The per-route arrays — each segment's path and gradient — are worked out
 * once on attach, so a cursor move is one lookup and one redraw. All the
 * arithmetic and the words are route_point_card_core.js's; all the copy is
 * the partial's strings template.
 *
 * CLEARING THE POINT is a press on the wheel (2026-10-02): the wheel sits
 * in a button (`[data-route-point-card-clear]`) that sets the cursor's
 * index to null, which takes this header back to unlit.
 * Escape does the same (route_rail.js). The panel's × closes the route.
 *
 * ONE SLOT, FOUR STATES (SNOW-1537). The card's
 * `data-route-point-card-state` says which it shows: `unlit`, `terrain`,
 * `lift` or `stop`. The lift and stop cards sit over the terrain parts,
 * which go invisible, so the slot keeps one height. A selected stop wins
 * over the lift or terrain at its segment.
 *
 * Depends on i18n_strings.js, route_slope_core.js, aspect_wheel_core.js
 * and route_point_card_core.js, loaded before it.
 *
 * Publishes (frozen `window.pwaRoutePointCard`):
 *
 *   attach({cursor, slope, coordinates, profile, sampleCount, lifts})
 *              — follow one route's cursor, showing the header for a point;
 *                inside one of `lifts` (route_lifts_core.js's `ranges`)
 *                the lift card instead (SNOW-994)
 *   selectStop(stop, index) / selectStop(null)
 *              — show the stop card for a stop the profile's pause mark
 *                selected, moving the cursor to its segment `index`; null
 *                gives the slot back to the point (SNOW-1537). Any later
 *                move of the cursor elsewhere clears the stop too
 *   detach()   — stop following and show the header unlit
 *   element    — the header itself
 */

(function routePointCardInit() {
  'use strict';

  var card = document.getElementById('route-point-card');
  if (!card) return;

  /** The wheel's size in the header, CSS px: the mockup's. */
  var WHEEL_SIZE = 48;

  // Server-translated copy; the literals are the English fallback (see
  // static/js/i18n_strings.js).
  var STRINGS = self.pwaStrings.read('route-point-card-strings-template', {
    label: "Skier's track: %(headline)s; Terrain slope: %(ground)s",
    join: '%(before)s · %(after)s',
    'label-join': '%(before)s, %(after)s',
    'compass-0': 'N',
    'compass-1': 'NE',
    'compass-2': 'E',
    'compass-3': 'SE',
    'compass-4': 'S',
    'compass-5': 'SW',
    'compass-6': 'W',
    'compass-7': 'NW',
    'heading-pair': '%(first)s → %(second)s',
    'label-heading-pair': '%(first)s to %(second)s',
    'kind-ascent': 'Ascent',
    'kind-descent': 'Descent',
    'kind-traverse': 'Traverse',
    'kind-fall-line': 'Fall line',
    'headline-level': 'Level',
    'headline-no-height': 'No height data',
    'with-band': '%(text)s · %(band)s',
    'label-with-band': '%(text)s, %(band)s',
    'band-under': 'under %(high)s°',
    'band-range': '%(low)s–%(high)s°',
    'band-over': '%(low)s°+',
    'label-band-under': 'under %(high)s degrees',
    'label-band-range': '%(low)s to %(high)s degrees',
    'label-band-over': '%(low)s degrees or more',
    'ground-flat': 'Flat',
    'ground-moderate': 'Moderate',
    'ground-steep': 'Steep',
    'ground-very-steep': 'Very steep',
    'ground-extremely-steep': 'Extremely steep',
    empty: '–',
    'ground-unknown': 'No terrain data',
    'ground-falling-left': "%(ground)s, falling skier's left",
    'ground-falling-right': "%(ground)s, falling skier's right",
    'ground-falling-left-then-right': "%(ground)s, falling skier's left, then right",
    'ground-falling-right-then-left': "%(ground)s, falling skier's right, then left",
    lift: 'Lift',
    'lift-with-kind': '%(lift)s · %(kind)s',
    'lift-cable_car': 'Cable car',
    'lift-gondola': 'Gondola',
    'lift-chair_lift': 'Chairlift',
    'lift-drag_lift': 'Drag lift',
    'lift-metres': '%(value)s m',
    'lift-rise': '%(bottom)s → %(top)s',
    'lift-duration': '%(hours)sh%(minutes)sm',
    stop: 'Stop',
    'stop-duration': '%(hours)sh%(minutes)sm',
  });

  var wheelEl = card.querySelector('[data-route-point-card-wheel]');
  var clearEl = card.querySelector('[data-route-point-card-clear]');
  var headlineEl = card.querySelector('[data-route-point-card-headline]');
  var groundEl = card.querySelector('[data-route-point-card-ground]');
  // SNOW-994: the lift card, and the terrain parts it stands in for.
  var terrainEl = card.querySelector('[data-route-point-card-terrain]');
  var liftEl = /** @type {HTMLElement|null} */ (card.querySelector('[data-route-point-card-lift]'));
  var liftTitleEl = card.querySelector('[data-route-point-card-lift-title]');
  var liftDetailEl = card.querySelector('[data-route-point-card-lift-detail]');
  // SNOW-1537: the stop card, in the same slot.
  var stopEl = /** @type {HTMLElement|null} */ (card.querySelector('[data-route-point-card-stop]'));
  var stopTitleEl = card.querySelector('[data-route-point-card-stop-title]');
  var stopDetailEl = card.querySelector('[data-route-point-card-stop-detail]');
  /** The stop selected on the profile, with its segment, or null. */
  var selected = null;

  /** The open route's cursor, or null while detached. */
  var cursor = null;
  /** Removes the header's subscription to `cursor`. */
  var unsubscribe = null;
  /** The open route's arrays, worked out once on attach. */
  var route = null;

  /**
   * Draw the wheel into the header.
   *
   * @param {*} state The wheel's state.
   * @param {string} label Its accessible name.
   */
  function drawWheel(state, label) {
    var wheel = self.pwaAspectWheelCore;
    if (!wheel || !wheelEl) return;
    wheelEl.innerHTML = wheel.aspectWheelSvg({ size: WHEEL_SIZE, state: state, label: label });
  }

  /**
   * The wheel with nothing lit: no heading, flat ground, no gradient. Flat
   * rather than "none" because "none" fills the outer ring grey, which
   * reads as missing terrain data rather than no point.
   */
  var UNLIT_STATE = Object.freeze({ track: [], gradeDeg: null, prev: null, next: null, terrain: { kind: 'flat' } });

  /**
   * Show the lift or the stop card over the terrain parts, or put the
   * terrain back.
   *
   * The terrain parts go `invisible`, not hidden, so the slot keeps their
   * height and the sheet does not jump as the point crosses a station or
   * a stop is selected.
   *
   * @param {string} state `unlit`, `terrain`, `lift` or `stop`.
   * @param {?{title: string, detail: string}} [words] The lift or stop
   *   card's lines.
   */
  function showSlot(state, words) {
    var over = state === 'lift' || state === 'stop';
    card.setAttribute('data-route-point-card-state', state);
    [clearEl, terrainEl].forEach(function (el) {
      if (el) el.classList.toggle('invisible', over);
    });
    if (clearEl) clearEl.toggleAttribute('aria-hidden', over);
    fillOver(liftEl, liftTitleEl, liftDetailEl, state === 'lift' ? words : null);
    fillOver(stopEl, stopTitleEl, stopDetailEl, state === 'stop' ? words : null);
  }

  /**
   * Fill one card that stands over the terrain parts, or empty and hide it.
   *
   * @param {?HTMLElement} el The card.
   * @param {?Element} titleEl Its first line.
   * @param {?Element} detailEl Its second.
   * @param {?{title: string, detail: string}} [words] Its lines, or null.
   */
  function fillOver(el, titleEl, detailEl, words) {
    if (!el) return;
    el.hidden = !words;
    if (titleEl) titleEl.textContent = words ? words.title : '';
    if (detailEl) detailEl.textContent = words ? words.detail : '';
  }

  /**
   * The stop card's lines for one stop: "Stop", and how long it lasted in
   * the shared duration rule (SNOW-1537).
   *
   * @param {{duration_s?: number}} stop The stop.
   * @returns {{title: string, detail: string}}
   */
  function stopWords(stop) {
    var railCore = self.pwaRouteRailCore;
    var duration = railCore ? railCore.formatDuration(stop.duration_s) : null;
    return {
      title: STRINGS.stop,
      detail: duration ? self.pwaStrings.interpolate(STRINGS['stop-duration'], duration) : '',
    };
  }

  /** Show the header unlit: no point is placed. */
  function clear() {
    showSlot('unlit');
    drawWheel(UNLIT_STATE, '');
    headlineEl.textContent = STRINGS.empty;
    groundEl.textContent = STRINGS.empty;
    if (clearEl) /** @type {HTMLButtonElement} */ (clearEl).disabled = true;
  }

  /**
   * Bring the header in line with the cursor: shown and filled for a
   * point, hidden without one.
   *
   * @param {?{index: ?number}} state The cursor's state.
   */
  function paint(state) {
    var core = self.pwaRoutePointCardCore;
    var index = state ? state.index : null;
    if (!core || !route || typeof index !== 'number') {
      selected = null;
      clear();
      return;
    }
    // SNOW-1537: a stop selected on the profile holds the slot while the
    // cursor stays on its segment; a move anywhere else lets it go.
    if (selected && selected.index !== index) selected = null;
    if (selected) {
      showSlot('stop', stopWords(selected.stop));
      if (clearEl) /** @type {HTMLButtonElement} */ (clearEl).disabled = false;
      return;
    }
    // SNOW-994: on a lift ride the card says the lift, and nothing else.
    var liftsCore = self.pwaRouteLiftsCore;
    var lift = liftsCore ? liftsCore.rangeAt(route.lifts, index) : null;
    if (lift) {
      showSlot('lift', core.liftReading(
        lift, route.coordinates, STRINGS, document.documentElement.lang || undefined,
      ));
      if (clearEl) /** @type {HTMLButtonElement} */ (clearEl).disabled = false;
      return;
    }
    showSlot('terrain');
    var words = core.reading({
      index: index,
      paths: route.paths,
      gradients: route.gradients,
      angles: route.angles,
      aspects: route.aspects,
    }, STRINGS);
    if (words.state) drawWheel(words.state, words.label);
    headlineEl.textContent = words.headline;
    groundEl.textContent = words.ground;
    if (clearEl) /** @type {HTMLButtonElement} */ (clearEl).disabled = false;
  }

  /**
   * Follow one route's cursor.
   *
   * @param {{cursor: *, slope: *, coordinates: *, profile: *,
   *   sampleCount: number, lifts?: Array<any>}} options What the rail
   *   opened the route with.
   */
  function attach(options) {
    detach();
    if (!options || !options.cursor) return;
    var slopeCore = self.pwaRouteSlopeCore;
    var core = self.pwaRoutePointCardCore;
    var slope = options.slope && typeof options.slope === 'object' ? options.slope : null;
    route = {
      paths: slopeCore && slope ? slopeCore.segmentPaths(slope, options.coordinates) : [],
      gradients: core
        ? core.segmentGradients(
          options.profile,
          options.sampleCount,
          slope ? core.boundaryDistances(slope, options.coordinates) : null,
        )
        : [],
      angles: slope && Array.isArray(slope.angles) ? slope.angles : [],
      // Undefined, not [], when the payload predates SNOW-976: the wheel
      // and the words tell "no aspect data" from "flat" by its absence.
      aspects: slope ? slope.aspects : undefined,
      // SNOW-994: the route's lift rides, and the geometry the stations'
      // heights are read off.
      lifts: Array.isArray(options.lifts) ? options.lifts : [],
      coordinates: Array.isArray(options.coordinates) ? options.coordinates : [],
    };
    cursor = options.cursor;
    unsubscribe = cursor.subscribe(paint);
    paint(cursor.state());
  }

  /**
   * Select a stop the profile's pause mark was tapped on, or let one go
   * (SNOW-1537).
   *
   * @param {?Object} stop The stop off the route's `timing_summary`, or
   *   null to give the slot back to the point.
   * @param {number} [index] The segment it is in, which the cursor moves to.
   */
  function selectStop(stop, index) {
    if (!cursor) return;
    if (!stop || typeof index !== 'number') {
      if (!selected) return;
      selected = null;
      paint(cursor.state());
      return;
    }
    selected = { stop: stop, index: index };
    cursor.setIndex(index);
    // The cursor may already have stood there, and then tells nobody.
    paint(cursor.state());
  }

  /** Stop following the cursor and show the header unlit. */
  function detach() {
    if (unsubscribe) unsubscribe();
    unsubscribe = null;
    cursor = null;
    route = null;
    selected = null;
    clear();
  }

  if (clearEl) {
    clearEl.addEventListener('click', function () {
      if (cursor) cursor.setIndex(null);
    });
  }

  clear();

  window.pwaRoutePointCard = Object.freeze({
    attach: attach,
    detach: detach,
    selectStop: selectStop,
    element: card,
  });
}());
