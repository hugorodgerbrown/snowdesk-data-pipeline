/*
 * static/js/route_profile.js — the route profile: one drawing, three pages
 * (SNOW-1215).
 *
 * The lane the map's route panel draws — one fill per leg under one
 * outline, distance ticks along its foot, and, while a point is placed, a
 * vertical cursor line with a dot where it crosses the outline and the
 * point's elevation and distance beside it. Until SNOW-1215 the drawing
 * lived inside route_rail.js, and the trip pages drew a different profile
 * of their own (trip_map.js's single-colour area). The Plan page and the
 * trip page now draw THIS, from the same markup
 * (templates/includes/_route_profile.html), so a route reads the same on
 * the map, while planning, and on the page the group is sent.
 *
 * DRAWING ONLY. What places the point — a tap, a scrub, the map's line —
 * is the caller's; route_rail.js owns all of that for the map. A caller
 * hands `cursor(index)` the index it wants drawn, or null to clear it.
 * All the arithmetic is route_rail_core.js's.
 *
 * WHY THE FIGURES ARE HTML. The lane is stretched with
 * `preserveAspectRatio="none"`, which would squash a circle or a glyph, so
 * the tick labels, the dot and the readout are HTML placed by percentage
 * over and under it.
 *
 * Publishes (frozen `window.pwaRouteProfile`):
 *
 *   mount(root, strings) → view, or null when `root` holds no lane
 *     view.draw(profile, legs, sampleCount, spanM, name, lifts?, stops?, risk?)
 *                  — draw the lane for one route: a `readProfile` result,
 *                    its wire legs, N (the segments the legs index; 0 for
 *                    the outline alone), the route's length for the
 *                    ticks, its name for the lane's label, and its lift
 *                    rides (SNOW-994), a teal band each, with the
 *                    partial's "Lift" key shown only when there is one,
 *                    and its stops (SNOW-1537), a pause mark each on the
 *                    outline, cloned from the partial's template; and,
 *                    given `risk` (SNOW-1723), a band behind the outline
 *                    on each stretch over elevated or high-risk ground,
 *                    `{from, to, risk}` in segment indices, with its key
 *     view.stopAt(clientX, clientY, tolerancePx)
 *                  — the stop whose pause mark a press is within
 *                    `tolerancePx` of, or null (SNOW-1537)
 *     view.cursor(index)
 *                  — draw the cursor line and readout at a sample index,
 *                    or clear them with null
 *     view.indexAt(clientX)
 *                  — the sample under a viewport x on the lane, clamped
 *                    to the route; null before a draw with legs, or while
 *                    the lane has no width
 *     view.edit(state)
 *                  — draw an edit over the lane (SNOW-1536), or clear it
 *                    with null: `{side, boundary, snapped, changeovers}`,
 *                    the part `side` removes hatched in the cut's red
 *                    with its outline red, the cut line and its handle at
 *                    `boundary` (filled while `snapped`), and a dot on
 *                    the outline at each changeover. route_edit.js is the
 *                    caller; draw() clears it, so it draws again after
 *     view.highlight(target)
 *                  — SNOW-1545: mark one stretch of the lane, `{from, to}`
 *                    in segment indices (both inclusive), as a band over
 *                    the profile, or one stop, `{stop}` (a stop with its
 *                    `along_m`), by marking its pause mark active
 *                    (`data-active`; a line across the lane when no mark
 *                    was drawn for it); the GPX Explorer's breakdown is
 *                    the caller. draw() clears it
 *     view.clearHighlight()
 *                  — remove the mark
 *     view.lane    — the lane's <svg>, for the caller's pointer handlers
 *
 *   read(feature) → {profile, legs, slope, sampleCount, spanM, lifts, stops,
 *                    breaks, gaps, stretchEndsM}
 *                  — what `draw` takes, read off a route Feature whose
 *                    nested properties may arrive JSON-encoded. Each lift
 *                    ride also carries `from_m`/`to_m` (SNOW-1736): its
 *                    two stations in metres along the profile's own axis,
 *                    read off the coordinates at `point_from`/`point_to`,
 *                    so the edit panel can leave a ride's climb out. A
 *                    kept line with gaps (SNOW-1732) is read stretch by
 *                    stretch: no outline crosses a gap, the axis is the
 *                    kept length, and `breaks`, `gaps` and `stretchEndsM`
 *                    let the edit panel cut it in kept metres
 *   readJson(value) → a feature property, parsed when it arrived
 *                    JSON-encoded (null when it will not parse); the rail
 *                    reads its own properties through it (SNOW-1537)
 *   sampleCountOf(slope, legs) → N
 *                  — `slope.angles`' length when the route has one, else
 *                    the last leg's `to` plus one: legs ride on an
 *                    unsampled route too, in the segment indices its
 *                    record will have (apps/routes/services/leg_wire.py)
 *
 *   `strings` holds `unit-m`, `unit-km` and `lane-label`, the partial's
 *   strings template's keys.
 */

(function routeProfileInit() {
  'use strict';

  var SVG_NS = 'http://www.w3.org/2000/svg';
  /** The space between the cursor line and its figures, px: clear of the dot. */
  var READOUT_GAP_PX = 9;
  /** Lanes mounted so far, which numbers each one's hatch pattern. */
  var mountCount = 0;

  /**
   * Create one SVG element with attributes.
   *
   * @param {string} tag
   * @param {Object<string, string>} attrs
   * @returns {SVGElement}
   */
  function svgEl(tag, attrs) {
    var el = document.createElementNS(SVG_NS, tag);
    Object.keys(attrs).forEach(function (key) {
      el.setAttribute(key, attrs[key]);
    });
    return el;
  }

  /**
   * Read a feature property that may arrive JSON-encoded.
   *
   * The routes cache holds real objects, but a feature MapLibre handed
   * back stringifies nested properties, and a caller may pass either.
   *
   * @param {*} value
   * @returns {*}
   */
  function readJson(value) {
    if (typeof value !== 'string') return value;
    try {
      return JSON.parse(value);
    } catch (_err) {
      return null;
    }
  }

  /**
   * N, the segments a route's legs index.
   *
   * @param {?{angles?: Array}} slope The route's slope record, or null.
   * @param {Array} legs The route's wire legs.
   * @returns {number} 0 with neither.
   */
  function sampleCountOf(slope, legs) {
    if (slope && Array.isArray(slope.angles) && slope.angles.length) {
      return slope.angles.length;
    }
    var last = legs.length ? legs[legs.length - 1] : null;
    return last && Number.isInteger(last.to) ? last.to + 1 : 0;
  }

  /**
   * The metres along a line at each of its coordinates, walked as
   * elevation_profile_core.js `readProfile` walks it: a coordinate with no
   * usable lon/lat adds nothing and reads the distance before it.
   *
   * A kept line with gaps (SNOW-1732) passes its `breaks`: the step into
   * a stretch's first coordinate adds nothing, so the metres are of the
   * kept line alone, the axis the profile draws.
   *
   * @param {Array} coordinates The feature's coordinates.
   * @param {Array<number>} [breaks] The feature's `breaks`, if any.
   * @returns {Array<number>} One distance per coordinate.
   */
  function coordinateMetres(coordinates, breaks) {
    var gaps = Array.isArray(breaks) ? breaks : [];
    var haversineM = self.pwaElevationProfileCore.haversineM;
    var out = [];
    var distance = 0;
    var previous = null;
    for (var i = 0; i < coordinates.length; i += 1) {
      var point = coordinates[i];
      var usable = Array.isArray(point) && typeof point[0] === 'number'
        && typeof point[1] === 'number';
      if (usable) {
        if (previous && gaps.indexOf(i) === -1) {
          distance += haversineM(previous[0], previous[1], point[0], point[1]);
        }
        previous = point;
      }
      out.push(distance);
    }
    return out;
  }

  /**
   * Each lift ride with `from_m`/`to_m`, its stations in metres along the
   * profile (SNOW-1736). A ride whose coordinate indexes do not hold
   * together is left without them, and so is never left out of a climb.
   *
   * @param {Array} lifts `pwaRouteLiftsCore.ranges`' rides.
   * @param {Array} coordinates The feature's coordinates.
   * @param {Array<number>} [breaks] The feature's `breaks`, if any.
   * @returns {Array} The rides, copied.
   */
  function withMetres(lifts, coordinates, breaks) {
    var metres = coordinateMetres(coordinates, breaks);
    return lifts.map(function (lift) {
      var first = lift.point_from;
      var last = lift.point_to;
      if (!Number.isInteger(first) || !Number.isInteger(last) || first < 0
        || last >= metres.length || last <= first) {
        return Object.assign({}, lift);
      }
      return Object.assign({}, lift, { from_m: metres[first], to_m: metres[last] });
    });
  }

  /**
   * A kept line's gaps (SNOW-1732): the index of each stretch's first
   * coordinate after a gap, ascending; empty for a line with none.
   *
   * @param {object} props A route feature's properties.
   * @returns {Array<number>}
   */
  function breaksOf(props) {
    var breaks = readJson(props.breaks);
    if (!Array.isArray(breaks)) return [];
    return breaks
      .filter(function (b) { return Number.isInteger(b) && b > 0; })
      .sort(function (a, b) { return a - b; });
  }

  /**
   * The profile of a line, stretch by stretch (SNOW-1732).
   *
   * Each stretch is read on its own and its runs moved along by the kept
   * metres before it, so the outline never joins two stretches across a
   * gap and the axis is the kept line's length, a gap adding none. A line
   * with no breaks is read whole, as before.
   *
   * @param {Array} coordinates The feature's coordinates.
   * @param {Array<number>} breaks Its gaps, from `breaksOf`.
   * @returns {{profile: object, stretchEndsM: Array<number>}} The profile,
   *   and the kept metres at the end of each stretch.
   */
  function stretchProfile(coordinates, breaks) {
    var readProfile = self.pwaElevationProfileCore.readProfile;
    if (!breaks.length) {
      var whole = readProfile(coordinates);
      return { profile: whole, stretchEndsM: [whole.distanceM] };
    }
    var edges = [0].concat(
      breaks.filter(function (b) { return b < coordinates.length; }),
      [coordinates.length],
    );
    var runs = [];
    var ends = [];
    var offset = 0;
    var minEle = Infinity;
    var maxEle = -Infinity;
    for (var i = 0; i + 1 < edges.length; i += 1) {
      var part = readProfile(coordinates.slice(edges[i], edges[i + 1]));
      var moved = offset;
      part.runs.forEach(function (run) {
        runs.push(run.map(function (p) { return { d: p.d + moved, e: p.e }; }));
      });
      if (part.hasElevation) {
        minEle = Math.min(minEle, part.minEle);
        maxEle = Math.max(maxEle, part.maxEle);
      }
      offset += part.distanceM;
      ends.push(offset);
    }
    var hasElevation = runs.length > 0;
    return {
      profile: {
        runs: runs,
        distanceM: offset,
        minEle: hasElevation ? minEle : null,
        maxEle: hasElevation ? maxEle : null,
        hasElevation: hasElevation,
      },
      stretchEndsM: ends,
    };
  }

  /**
   * Read what `draw` takes off one route Feature.
   *
   * A route with no legs at all — no elevation, or too short — reads as
   * N = 0 and no legs: the outline alone, with no point to place.
   *
   * @param {{geometry?: {coordinates?: Array}, properties?: object}} feature
   * A kept line with gaps (SNOW-1732) also reads as its `breaks`, the
   * slope record's `gaps` (the segments that join two stretches) and the
   * kept metres at each stretch's end, which the edit panel turns a cut
   * into kept metres with; a line with none reads `[]`, `[]` and one end.
   *
   * @returns {{profile: object, legs: Array, slope: *, sampleCount: number,
   *   spanM: number, lifts: Array, stops: Array, breaks: Array<number>,
   *   gaps: Array<number>, stretchEndsM: Array<number>}}
   */
  function read(feature) {
    var props = (feature && feature.properties) || {};
    var slope = readJson(props.slope);
    var wireLegs = readJson(props.legs);
    var legs = Array.isArray(wireLegs) ? wireLegs : [];
    var sampleCount = sampleCountOf(slope, legs);
    if (!(sampleCount > 0)) legs = [];
    // SNOW-994: the lift rides, in the legs' sample indices.
    var liftsCore = self.pwaRouteLiftsCore;
    var lifts = liftsCore && sampleCount > 0
      ? liftsCore.ranges({ lift_ranges: readJson(props.lift_ranges) })
      : [];
    var coordinates = feature && feature.geometry && feature.geometry.coordinates;
    var line = Array.isArray(coordinates) ? coordinates : [];
    var breaks = breaksOf(props);
    var read = stretchProfile(line, breaks);
    var profile = read.profile;
    var gaps = slope && Array.isArray(slope.gaps)
      ? slope.gaps.filter(function (g) { return Number.isInteger(g) && g >= 0; })
      : [];
    // SNOW-1736: each ride in the profile's metres too, for the edit panel.
    if (lifts.length) lifts = withMetres(lifts, line, breaks);
    var spanM = typeof props.distance_m === 'number' ? props.distance_m : profile.distanceM;
    // SNOW-1537: a recorded route's stops, at metres along the line.
    var summary = readJson(props.timing_summary);
    var stops = summary && Array.isArray(summary.stops) ? summary.stops : [];
    return {
      profile: profile,
      legs: legs,
      slope: slope,
      sampleCount: sampleCount,
      spanM: spanM,
      lifts: lifts,
      stops: stops,
      breaks: breaks,
      gaps: gaps,
      stretchEndsM: read.stretchEndsM,
    };
  }

  /**
   * Bind a view to one profile's markup.
   *
   * @param {ParentNode} root An element holding _route_profile.html.
   * @param {Object<string, string>} strings The partial's strings.
   * @returns {?{draw: Function, cursor: Function, indexAt: function(number): ?number, lane: Element}}
   */
  function mount(root, strings) {
    var lane = root && root.querySelector('[data-route-rail-lane]');
    var ticksEl = root && root.querySelector('[data-route-rail-ticks]');
    if (!lane || !ticksEl) return null;
    var readoutEl = /** @type {HTMLElement|null} */ (root.querySelector('[data-route-rail-readout]'));
    // SNOW-994: the "Lift" key, shown only while a ride is drawn.
    var liftKeyEl = /** @type {HTMLElement|null} */ (root.querySelector('[data-route-profile-lift-key]'));
    // SNOW-1723: one key per risk class, shown while a stretch of it is drawn.
    var riskKeyEls = /** @type {Array<HTMLElement>} */ (
      Array.from(root.querySelectorAll('[data-route-profile-risk-key]'))
    );
    var dotEl = /** @type {HTMLElement|null} */ (root.querySelector('[data-route-rail-dot]'));
    var elevationEl = /** @type {HTMLElement|null} */ (root.querySelector('[data-route-rail-elevation]'));
    var distanceEl = /** @type {HTMLElement|null} */ (root.querySelector('[data-route-rail-distance]'));
    // SNOW-1537: one pause mark, cloned per stop.
    var stopTemplate = /** @type {HTMLTemplateElement|null} */ (
      root.querySelector('template[data-route-profile-stop-template]')
    );
    var interpolate = self.pwaStrings.interpolate;
    var units = { m: strings['unit-m'], km: strings['unit-km'] };
    /** The drawn route's pause marks, with the element drawn for each. */
    var stopMarks = [];

    /** The drawn route's readProfile result, or null. */
    var profile = null;
    /** N, the segments the drawn route's legs index; 0 with no legs. */
    var sampleCount = 0;
    /** The route's length a point's distance is a share of. */
    var spanM = 0;
    /** This lane's own hatch pattern id: two lanes may share a page. */
    var hatchId = 'route-edit-hatch-' + (mountCount += 1);

    /**
     * Draw the lane: the leg fills, the outline, the tick marks, and the
     * tick labels under it.
     *
     * @param {object} nextProfile A readProfile result.
     * @param {Array} legs The route's wire legs.
     * @param {number} nextSampleCount N; 0 when the route has no legs.
     * @param {number} nextSpanM The route's length for the tick labels.
     * @param {string} name The route's name, for the lane's label.
     * @param {Array} [lifts] The route's lift rides (SNOW-994), drawn in
     *   teal over the leg fills; none when omitted.
     * @param {Array} [stops] The route's stops (SNOW-1537), a pause mark
     *   each; none when omitted.
     * @param {Array<{from: number, to: number, risk: string}>} [risk] The
     *   day's marked stretches (SNOW-1723); none when omitted.
     */
    function draw(nextProfile, legs, nextSampleCount, nextSpanM, name, lifts, stops, risk) {
      var core = self.pwaRouteRailCore;
      var box = core.BOX;
      profile = nextProfile;
      sampleCount = nextSampleCount;
      spanM = nextSpanM;
      lane.replaceChildren();
      ticksEl.replaceChildren();
      editMarks.forEach(function (el) { el.remove(); });
      editMarks = [];
      drawStops(stops || []);
      clearHighlight();
      lane.setAttribute('viewBox', '0 0 ' + box.width + ' ' + box.height);
      lane.setAttribute('aria-label', interpolate(strings['lane-label'], { name: name }));

      var paths = core.legPaths(profile, legs, sampleCount, box);

      paths.legs.forEach(function (fill) {
        lane.appendChild(svgEl('path', {
          d: fill.d,
          class: 'route-rail-leg',
          'data-climbing': fill.climbing ? 'true' : 'false',
        }));
      });

      drawRisk(risk || []);

      if (paths.outline) {
        lane.appendChild(svgEl('path', {
          d: paths.outline,
          fill: 'none',
          stroke: 'currentColor',
          'stroke-width': '1.5',
          'stroke-linejoin': 'round',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
        }));
      }

      // SNOW-994: each lift ride, its fill and its stretch of outline in
      // the lift's teal, over the legs and the route's own outline.
      var rides = core.liftPaths
        ? core.liftPaths(profile, lifts || [], sampleCount, box)
        : [];
      rides.forEach(function (ride) {
        lane.appendChild(svgEl('path', { d: ride.d, class: 'route-rail-lift', 'pointer-events': 'none' }));
        if (!ride.outline) return;
        lane.appendChild(svgEl('path', {
          d: ride.outline,
          fill: 'none',
          class: 'route-rail-lift-outline',
          'stroke-width': '2',
          'stroke-linejoin': 'round',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
        }));
      });
      if (liftKeyEl) liftKeyEl.hidden = rides.length === 0;

      if (!(spanM > 0)) return;
      core.ticks(spanM, units).forEach(function (tick) {
        var fraction = tick.d / spanM;
        var x = (fraction * box.width).toFixed(2);
        lane.appendChild(svgEl('line', {
          x1: x,
          x2: x,
          y1: String(box.height - (tick.major ? 8 : 4)),
          y2: String(box.height),
          stroke: 'currentColor',
          'stroke-opacity': tick.major ? '0.5' : '0.25',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
          class: 'text-text-3',
        }));
        if (!tick.label) return;
        var label = document.createElement('span');
        // The first label hangs right of its tick and the rest are centred
        // on theirs, so "0 km" is not cut off at the lane's left edge. None
        // wraps: an absolute box near the right edge shrinks to the space
        // left, which broke "15 km" over two lines on a phone.
        label.className = fraction === 0
          ? 'absolute top-0 whitespace-nowrap'
          : 'absolute top-0 -translate-x-1/2 whitespace-nowrap';
        label.style.left = (fraction * 100).toFixed(3) + '%';
        label.textContent = tick.label;
        ticksEl.appendChild(label);
      });
    }

    /**
     * Draw the day's risk marks (SNOW-1723): a band behind the outline on
     * each stretch, in the colour the map paints that ground, and the key to
     * each class drawn. Butt ends, so a band stops where its ground does.
     *
     * @param {Array<{from: number, to: number, risk: string}>} stretches
     */
    function drawRisk(stretches) {
      var core = self.pwaRouteRailCore;
      /** @type {Object<string, boolean>} */
      var drawn = {};
      stretches.forEach(function (stretch) {
        var line = core.liftPaths ? core.liftPaths(profile, [stretch], sampleCount, core.BOX)[0] : null;
        if (!line || !line.outline) return;
        drawn[stretch.risk] = true;
        lane.appendChild(svgEl('path', {
          d: line.outline,
          class: 'route-rail-risk',
          'data-risk': stretch.risk,
          'stroke-linejoin': 'round',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
        }));
      });
      riskKeyEls.forEach(function (el) {
        el.hidden = !drawn[el.getAttribute('data-route-profile-risk-key') || ''];
      });
    }

    /**
     * Draw a pause mark at each stop on the outline (SNOW-1537), replacing
     * the last route's. HTML over the lane, for the dot's reason: the lane
     * is stretched, which would squash a glyph.
     *
     * @param {Array} stops The route's stops.
     */
    function drawStops(stops) {
      stopMarks.forEach(function (mark) { mark.el.remove(); });
      stopMarks = [];
      var holder = lane.parentElement;
      var core = self.pwaRouteRailCore;
      if (!holder || !stopTemplate || !core.stopMarks) return;
      var box = core.BOX;
      core.stopMarks(profile, stops, box).forEach(function (mark) {
        var el = /** @type {HTMLElement} */ (
          stopTemplate.content.firstElementChild.cloneNode(true)
        );
        el.style.left = (mark.fraction * 100).toFixed(3) + '%';
        el.style.top = ((mark.y / box.height) * 100).toFixed(3) + '%';
        holder.appendChild(el);
        stopMarks.push({ stop: mark.stop, fraction: mark.fraction, y: mark.y, el: el });
      });
    }

    /**
     * The stop whose pause mark a press is on (SNOW-1537).
     *
     * @param {number} clientX The press's x.
     * @param {number} clientY The press's y.
     * @param {number} tolerancePx How far from a mark's centre counts.
     * @returns {?Object} The stop, or null.
     */
    function stopAt(clientX, clientY, tolerancePx) {
      if (!stopMarks.length) return null;
      var rect = lane.getBoundingClientRect();
      var mark = self.pwaRouteRailCore.stopAt(
        stopMarks,
        clientX - rect.left,
        clientY - rect.top,
        rect.width,
        rect.height,
        tolerancePx,
      );
      return mark ? mark.stop : null;
    }

    /**
     * Place the dot and the two figures for the cursor index, or hide them.
     *
     * The dot sits where the line crosses the outline (`profileY`); a point
     * on a stretch with no elevation gets no dot and no elevation, and
     * still its distance. The figures go right of the line, left-aligned,
     * unless they would not fit before the lane's right edge
     * (`readoutSide`).
     *
     * @param {?number} index The cursor index; null to hide.
     */
    function paintReadout(index) {
      if (!readoutEl || !dotEl || !elevationEl || !distanceEl) return;
      var core = self.pwaRouteRailCore;
      if (index === null || !(sampleCount > 0) || !profile) {
        readoutEl.hidden = true;
        return;
      }
      var fraction = (index + 0.5) / sampleCount;
      var percent = fraction * 100;
      var elevation = core.pointElevation(profile, index, sampleCount, units);
      var distance = core.pointDistance(index, sampleCount, spanM, units);
      var y = core.profileY(profile, fraction * profile.distanceM);

      elevationEl.textContent = elevation || '';
      elevationEl.hidden = !elevation;
      distanceEl.textContent = distance || '';
      distanceEl.hidden = !distance;
      dotEl.hidden = y === null;
      if (y !== null) {
        dotEl.style.left = percent.toFixed(3) + '%';
        dotEl.style.top = ((y / core.BOX.height) * 100).toFixed(3) + '%';
      }
      readoutEl.hidden = false;

      // Measured once shown, so the widths are the rendered ones.
      var laneWidth = lane.getBoundingClientRect().width;
      var widest = Math.max(
        elevationEl.getBoundingClientRect().width,
        distanceEl.getBoundingClientRect().width,
      );
      var side = core.readoutSide(fraction * laneWidth, laneWidth, widest, READOUT_GAP_PX);
      readoutEl.setAttribute('data-side', side);
      [elevationEl, distanceEl].forEach(function (label) {
        if (side === 'right') {
          label.style.left = 'calc(' + percent.toFixed(3) + '% + ' + READOUT_GAP_PX + 'px)';
          label.style.right = '';
        } else {
          label.style.right = 'calc(' + (100 - percent).toFixed(3) + '% + ' + READOUT_GAP_PX + 'px)';
          label.style.left = '';
        }
      });
    }

    /**
     * Draw the cursor index as a vertical line across the lane (SNOW-1019),
     * with its dot and its figures (2026-10-02).
     *
     * Placed by share, the rule the leg fills follow: sample i owns the
     * i-th of N shares, and the line sits at its middle. Removed while the
     * index is null.
     *
     * @param {?number} index The cursor index.
     */
    function cursor(index) {
      var line = lane.querySelector('[data-route-rail-cursor]');
      if (index === null || index === undefined || !(sampleCount > 0)) {
        if (line) line.remove();
        paintReadout(null);
        return;
      }
      var box = self.pwaRouteRailCore.BOX;
      if (!line) {
        line = svgEl('line', {
          'data-route-rail-cursor': '',
          y1: '0',
          y2: String(box.height),
          stroke: 'currentColor',
          'stroke-width': '1.5',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
          class: 'text-text-1',
        });
        lane.appendChild(line);
      }
      var x = (((index + 0.5) / sampleCount) * box.width).toFixed(2);
      line.setAttribute('x1', x);
      line.setAttribute('x2', x);
      paintReadout(index);
    }

    /**
     * The sample under a viewport x on the lane, clamped to the route.
     *
     * The inverse of `cursor`'s placement: sample i owns the i-th of N
     * equal shares of the lane's width.
     *
     * @param {number} clientX The pointer's x.
     * @returns {?number} Null with no legs drawn or no lane width.
     */
    function indexAt(clientX) {
      if (!(sampleCount > 0)) return null;
      var rect = lane.getBoundingClientRect();
      if (!(rect.width > 0)) return null;
      var at = Math.floor(((clientX - rect.left) / rect.width) * sampleCount);
      return Math.min(sampleCount - 1, Math.max(0, at));
    }

    /** The edit's HTML marks over the lane: the handle and the dots. */
    var editMarks = [];

    /**
     * Draw an edit over the lane (SNOW-1536), or clear it.
     *
     * The removed part is the profile's own fill and outline between the
     * cut and the end it removes, hatched and stroked in the cut's red
     * (static/css/map.css). The handle and the changeover dots are HTML
     * over the lane, for the readout's reason: the lane is stretched.
     *
     * @param {?{side: string, boundary: number, snapped: ?Object,
     *   changeovers: Array<{boundary: number}>}} state
     */
    function edit(state) {
      lane.querySelectorAll('[data-route-edit-mark]').forEach(function (el) { el.remove(); });
      editMarks.forEach(function (el) { el.remove(); });
      editMarks = [];
      if (!state || !(sampleCount > 0) || !profile || !profile.hasElevation) return;
      var core = self.pwaRouteRailCore;
      var box = core.BOX;
      var from = state.side === 'start' ? 0 : state.boundary;
      var to = state.side === 'start' ? state.boundary : sampleCount;
      var startD = (from / sampleCount) * profile.distanceM;
      var endD = (to / sampleCount) * profile.distanceM;

      if (!lane.querySelector('[data-route-edit-hatch]')) {
        var defs = svgEl('defs', { 'data-route-edit-hatch': '' });
        var pattern = svgEl('pattern', {
          id: hatchId,
          patternUnits: 'userSpaceOnUse',
          width: '8',
          height: '8',
          patternTransform: 'rotate(45)',
        });
        pattern.appendChild(svgEl('line', {
          x1: '0', y1: '0', x2: '0', y2: '8', class: 'route-edit-hatch-line',
        }));
        defs.appendChild(pattern);
        lane.insertBefore(defs, lane.firstChild);
      }

      var removed = core.legPaths(
        profile,
        [{ i: 0, from: from, to: to - 1, climbing: false }],
        sampleCount,
        box,
      );
      if (removed.legs.length) {
        lane.appendChild(svgEl('path', {
          d: removed.legs[0].d,
          'data-route-edit-mark': '',
          class: 'route-edit-removed',
          fill: 'url(#' + hatchId + ')',
          'pointer-events': 'none',
        }));
      }
      /** @param {number} d */
      var x = function (d) { return ((d / profile.distanceM) * box.width).toFixed(2); };
      profile.runs.forEach(function (run) {
        var piece = core.clipRun(run, startD, endD);
        if (piece.length < 2) return;
        var d = piece.map(function (p, i) {
          return (i === 0 ? 'M' : 'L') + x(p.d) + ' ' + core.profileY(profile, p.d, box).toFixed(2);
        }).join(' ');
        lane.appendChild(svgEl('path', {
          d: d,
          'data-route-edit-mark': '',
          class: 'route-edit-removed-line',
          fill: 'none',
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
        }));
      });
      var cutX = ((state.boundary / sampleCount) * box.width).toFixed(2);
      lane.appendChild(svgEl('line', {
        'data-route-edit-mark': '',
        class: 'route-edit-cut-line',
        x1: cutX,
        x2: cutX,
        y1: '0',
        y2: String(box.height),
        'vector-effect': 'non-scaling-stroke',
        'pointer-events': 'none',
      }));

      var holder = lane.parentElement;
      if (!holder) return;
      (state.changeovers || []).forEach(function (point) {
        var share = point.boundary / sampleCount;
        var y = core.profileY(profile, share * profile.distanceM, box);
        if (y === null) return;
        var dot = document.createElement('span');
        dot.className = 'route-edit-changeover';
        dot.setAttribute('data-route-edit-changeover', '');
        dot.style.left = (share * 100).toFixed(3) + '%';
        dot.style.top = ((y / box.height) * 100).toFixed(3) + '%';
        holder.appendChild(dot);
        editMarks.push(dot);
      });
      var handle = document.createElement('span');
      handle.className = 'route-edit-handle';
      handle.setAttribute('data-route-edit-handle', '');
      handle.toggleAttribute('data-snapped', !!state.snapped);
      handle.style.left = ((state.boundary / sampleCount) * 100).toFixed(3) + '%';
      holder.appendChild(handle);
      editMarks.push(handle);
    }

    /**
     * Mark one stretch, or one stop's place, on the lane (SNOW-1545).
     *
     * A stretch is a band over the profile's own fill between the two
     * segments, in the highlight's class (src/css/main.css); a stop is
     * its pause mark, marked active, or a line across the lane at its
     * metres when none was drawn. A second call replaces the first.
     *
     * A stretch with a `kind` (lift, climb or descent) is drawn in that
     * kind's colour, and the lane is marked `data-highlighting` so the
     * other fills fade (src/css/main.css; Hugo, 23 Nov 2026).
     *
     * @param {?{from?: number, to?: number, kind?: string, stop?: {along_m: number}}} target
     */
    function highlight(target) {
      clearHighlight();
      if (!target || !profile) return;
      var core = self.pwaRouteRailCore;
      var box = core.BOX;
      if (target.stop) {
        // The stop's own pause mark, marked active (src/css/main.css);
        // a line at its metres when the lane drew no mark for it.
        var drawnMark = stopMarks.find(function (mark) {
          return mark.stop && mark.stop.along_m === target.stop.along_m;
        });
        if (drawnMark) {
          drawnMark.el.setAttribute('data-active', '');
          return;
        }
        var marks = core.stopMarks ? core.stopMarks(profile, [target.stop], box) : [];
        if (!marks.length) return;
        var x = (marks[0].fraction * box.width).toFixed(2);
        lane.appendChild(svgEl('line', {
          'data-route-profile-highlight': '',
          class: 'route-profile-highlight-line',
          x1: x,
          x2: x,
          y1: '0',
          y2: String(box.height),
          'vector-effect': 'non-scaling-stroke',
          'pointer-events': 'none',
        }));
        return;
      }
      if (!(sampleCount > 0) || !Number.isInteger(target.from) || !Number.isInteger(target.to)) return;
      var band = core.legPaths(
        profile,
        [{ i: 0, from: target.from, to: target.to, climbing: false }],
        sampleCount,
        box,
      );
      if (!band.legs.length) return;
      /** @type {Object<string, string>} */
      var attrs = {
        d: band.legs[0].d,
        'data-route-profile-highlight': '',
        class: 'route-profile-highlight',
        'pointer-events': 'none',
      };
      if (target.kind) attrs['data-kind'] = target.kind;
      lane.appendChild(svgEl('path', attrs));
      lane.setAttribute('data-highlighting', '');
    }

    /** Remove the highlight's mark, if any (SNOW-1545). */
    function clearHighlight() {
      lane.querySelectorAll('[data-route-profile-highlight]').forEach(function (el) { el.remove(); });
      lane.removeAttribute('data-highlighting');
      stopMarks.forEach(function (mark) { mark.el.removeAttribute('data-active'); });
    }

    return Object.freeze({
      draw: draw,
      cursor: cursor,
      indexAt: indexAt,
      stopAt: stopAt,
      edit: edit,
      highlight: highlight,
      clearHighlight: clearHighlight,
      lane: lane,
    });
  }

  self.pwaRouteProfile = Object.freeze({
    mount: mount,
    read: read,
    readJson: readJson,
    sampleCountOf: sampleCountOf,
  });
})();
