/*
 * static/js/route_edit_core.js — the route edit panel's pure half
 * (SNOW-1536): where the cut sits, what it snaps to, and what it removes.
 *
 * An owner removes a route's start or its end from the route panel's
 * "…" menu (templates/includes/_route_edit_panel.html). This module is the
 * arithmetic of that panel and nothing else — no DOM, no globals read at
 * parse time — so every rule is covered in tests/js/test_route_edit_core.js.
 * static/js/route_edit.js is the DOM half.
 *
 * ## The cut is a segment boundary
 *
 * The profile is drawn in the slope record's segments, one 25 m stride of
 * the terrain walk each, placed BY SHARE (route_rail_core.js `legSpan`):
 * segment i owns the i-th of N equal shares of the lane. So the cut is a
 * BOUNDARY between two segments, b in 1 … N − 1, drawn at b / N of the
 * lane. Removing the start drops segments 0 … b − 1; removing the end drops
 * b … N − 1. A boundary is where the walk put one, `b × STRIDE_M` along the
 * stored line — the walk's own rule (track/slope_samples.py
 * `stride_distances`), exact for every boundary but the last, which a cut
 * never is — and that is the `cut_m` the server is sent (`cutMetres`).
 *
 * ## Changeovers and the snap
 *
 * A changeover is where one leg ends and the next begins (each leg's
 * `from`, past the first): the top of a climb, where the skins come off,
 * or the bottom of a descent, where they go on. Those are where a recording
 * is usually cut, so within SNAP_M of one the cut locks onto it (`snap`).
 * Distances for the snap are the route's own (`spanM`, its stored
 * full-resolution length), placed by share as the profile places them.
 *
 * ## The figures
 *
 * Removing and Keeping each carry a distance, a climb and a descent
 * (`split`). The distance is the route's length by share; the climb and the
 * descent are summed over the profile's own heights — the terrain model's,
 * where the route has them — between the two ends, with the rule
 * track/terrain_heights.py `climb_totals` applies on the server: every
 * rise and every drop, never netted, a gap skipped. A part with no height
 * at all has an unknown climb, not a flat one.
 *
 * A lift ride adds nothing to either figure (SNOW-1736), as the server
 * leaves it out of the route's own climb (track/terrain_heights.py
 * `climb_totals`, SNOW-994): each ride's stretch, `from_m`/`to_m` on the
 * profile's axis (route_profile.js `read`), is taken out of a part before
 * it is summed, so a cut inside a ride gives none of it to either side and
 * Removing plus Keeping is the climb the route's sheet shows. The server
 * takes a ride out by the same metres: a terrain pair straddling a station
 * counts only its share off the ride, which is this sum over the render
 * geometry, whose stations are vertices (track/lift_wire.py
 * `with_ride_stations`).
 *
 * Exports (frozen `self.pwaRouteEditCore`):
 *
 *   SNAP_M, STRIDE_M, MIN_KEPT_M
 *   initialSide(boundary, sampleCount)  → 'start' or 'end'
 *   initialBoundary(index, sampleCount) → where the cut opens
 *   changeovers(legs)                   → [{boundary, kind}]
 *   canEdit(sampleCount, lineM)         → whether any cut keeps MIN_KEPT_M
 *   clampBoundary(boundary, sampleCount, side, lineM) → a boundary that
 *                                          removes a segment and keeps
 *                                          MIN_KEPT_M, or null if none can
 *   boundaryDistance(boundary, sampleCount, spanM) → metres, by share
 *   snap(boundary, changeovers, sampleCount, spanM, side, lineM)
 *                                       → {boundary, snapped}
 *   boundaryAt(fraction, sampleCount)   → the boundary nearest a share
 *   cutMetres(boundary, lineM)          → `cut_m` for routes:edit
 *   climbBetween(profile, fromM, toM, lifts?) → {ascentM, descentM}
 *   split(profile, boundary, sampleCount, spanM, side, lifts?)
 *                                       → {removing, keeping}
 *   sliceLine(coordinates, fromM, toM)  → the line between two distances
 */

// @ts-check

(function () {
  'use strict';

  /**
   * @typedef {{i: number, from: number, to: number, climbing: boolean}} Leg
   * @typedef {{d: number, e: number}} ProfilePoint
   * @typedef {{runs: Array<Array<ProfilePoint>>, distanceM: number,
   *   hasElevation: boolean}} Profile
   * @typedef {{boundary: number, kind: 'top'|'bottom'}} Changeover
   * @typedef {{distanceM: number, ascentM: ?number, descentM: ?number}} Figures
   * @typedef {{from_m?: number, to_m?: number}} LiftMetres
   */

  /** How near a changeover, in metres along the route, the cut locks on. */
  var SNAP_M = 150;

  /** The terrain walk's stride, metres (track/slope_samples.py SAMPLE_STRIDE_M). */
  var STRIDE_M = 25;

  /**
   * The least an edit keeps, metres: the server's MIN_KEPT_M
   * (apps/routes/services/edits.py). Checked in the metres `cutMetres`
   * sends, against the line's real length, not in segments: the walk's
   * last segment may be short (track/slope_samples.py `stride_distances`),
   * so a count of segments can keep less than it seems — a 1,017 m route
   * has 41, and keeping four of them from boundary 37 keeps 92 m.
   */
  var MIN_KEPT_M = 100;

  /**
   * A metre more than MIN_KEPT_M is kept, because the profile's length
   * (the drawn geometry's) and the server's (the stored points') agree to
   * well under a metre but not exactly: a cut that keeps 100.0 m here must
   * not keep 99.9 m there and be refused.
   */
  var KEPT_SLACK_M = 1;

  /** Earth's mean radius, metres — track/geo.py EARTH_RADIUS_M. */
  var EARTH_RADIUS_M = 6371008.8;

  /**
   * Which end the panel offers to remove first: the one nearer the point.
   *
   * @param {?number} boundary The cut, or null with no point placed.
   * @param {number} sampleCount N.
   * @returns {'start'|'end'}
   */
  function initialSide(boundary, sampleCount) {
    if (boundary === null || !(sampleCount > 0)) return 'start';
    return boundary < sampleCount - boundary ? 'start' : 'end';
  }

  /**
   * Where the cut opens: at the placed point (the boundary before its
   * segment), or 15% of the way along with none, as the prototype does.
   *
   * @param {?number} index The placed point's segment, or null.
   * @param {number} sampleCount N.
   * @returns {number}
   */
  function initialBoundary(index, sampleCount) {
    if (typeof index === 'number' && Number.isFinite(index)) return Math.round(index);
    return Math.round(sampleCount * 0.15);
  }

  /**
   * Every changeover between two legs, in boundaries.
   *
   * @param {Array<Leg>} legs The route's wire legs.
   * @returns {Array<Changeover>} `kind` is 'top' where a climb ends and
   *   'bottom' where a descent does.
   */
  function changeovers(legs) {
    /** @type {Array<Changeover>} */
    var out = [];
    for (var i = 1; i < (legs || []).length; i += 1) {
      var previous = legs[i - 1];
      if (!Number.isInteger(legs[i].from) || !!previous.climbing === !!legs[i].climbing) continue;
      out.push({ boundary: legs[i].from, kind: previous.climbing ? 'top' : 'bottom' });
    }
    return out;
  }

  /**
   * The boundaries a side may cut at: removing at least one segment and
   * keeping at least MIN_KEPT_M (plus KEPT_SLACK_M), in the metres
   * `cutMetres` sends.
   *
   * @param {number} sampleCount N.
   * @param {'start'|'end'} side
   * @param {number} lineM The stored line's length (the profile's own).
   * @returns {?{low: number, high: number}} Null when no cut keeps enough.
   */
  function allowedRange(sampleCount, side, lineM) {
    var least = MIN_KEPT_M + KEPT_SLACK_M;
    var low = 1;
    var high = sampleCount - 1;
    if (side === 'start') {
      // Removing the start keeps lineM − cut: the last boundary leaving enough.
      while (high >= low && lineM - cutMetres(high, lineM) < least) high -= 1;
    } else {
      // Removing the end keeps the cut itself: the first boundary that is enough.
      while (low <= high && cutMetres(low, lineM) < least) low += 1;
    }
    return high >= low ? { low: low, high: high } : null;
  }

  /**
   * Whether the route is long enough for an edit from either end.
   *
   * @param {number} sampleCount N.
   * @param {number} lineM
   * @returns {boolean}
   */
  function canEdit(sampleCount, lineM) {
    return !!allowedRange(sampleCount, 'start', lineM) && !!allowedRange(sampleCount, 'end', lineM);
  }

  /**
   * The boundary nearest `boundary` that the side may cut at.
   *
   * @param {number} boundary
   * @param {number} sampleCount N.
   * @param {'start'|'end'} side
   * @param {number} lineM The stored line's length (the profile's own).
   * @returns {?number} Null when no cut keeps MIN_KEPT_M.
   */
  function clampBoundary(boundary, sampleCount, side, lineM) {
    var range = allowedRange(sampleCount, side, lineM);
    if (!range) return null;
    return Math.min(range.high, Math.max(range.low, Math.round(boundary)));
  }

  /**
   * How far along the route a boundary is, by share of its length.
   *
   * @param {number} boundary
   * @param {number} sampleCount N.
   * @param {number} spanM The route's length.
   * @returns {number}
   */
  function boundaryDistance(boundary, sampleCount, spanM) {
    return sampleCount > 0 ? (boundary / sampleCount) * spanM : 0;
  }

  /**
   * The nearest changeover within SNAP_M, else the boundary itself.
   *
   * Only a changeover the side can cut at counts (`clampBoundary`): a snap
   * never breaks MIN_KEPT_M.
   *
   * @param {number} boundary The cut, already clamped.
   * @param {Array<Changeover>} points The route's changeovers.
   * @param {number} sampleCount N.
   * @param {number} spanM The route's length.
   * @param {'start'|'end'} side
   * @param {number} lineM The stored line's length (the profile's own).
   * @returns {{boundary: number, snapped: ?Changeover}}
   */
  function snap(boundary, points, sampleCount, spanM, side, lineM) {
    var at = boundaryDistance(boundary, sampleCount, spanM);
    /** @type {?Changeover} */
    var best = null;
    var bestM = SNAP_M;
    // A for loop, not forEach: tsc does not see a closure's assignment to
    // `best` and narrows it to never.
    var list = points || [];
    for (var i = 0; i < list.length; i += 1) {
      var point = list[i];
      if (clampBoundary(point.boundary, sampleCount, side, lineM) !== point.boundary) continue;
      var away = Math.abs(boundaryDistance(point.boundary, sampleCount, spanM) - at);
      if (away <= bestM) {
        bestM = away;
        best = point;
      }
    }
    return best ? { boundary: best.boundary, snapped: best } : { boundary: boundary, snapped: null };
  }

  /**
   * The boundary nearest a share of the lane.
   *
   * @param {number} fraction 0 to 1 along the lane.
   * @param {number} sampleCount N.
   * @returns {number}
   */
  function boundaryAt(fraction, sampleCount) {
    var clamped = Math.min(1, Math.max(0, fraction));
    return Math.round(clamped * sampleCount);
  }

  /**
   * The `cut_m` routes:edit takes: the boundary's metres along the stored
   * line, the walk's own stride, kept inside the line.
   *
   * @param {number} boundary
   * @param {number} lineM The stored line's length (the profile's own).
   * @returns {number}
   */
  function cutMetres(boundary, lineM) {
    return Math.min(lineM, Math.max(0, boundary * STRIDE_M));
  }

  /**
   * Linear interpolation of a profile point at `d`.
   *
   * @param {ProfilePoint} a
   * @param {ProfilePoint} b
   * @param {number} d
   * @returns {number}
   */
  function heightAt(a, b, d) {
    if (b.d === a.d) return a.e;
    return a.e + ((b.e - a.e) * (d - a.d)) / (b.d - a.d);
  }

  /**
   * The climb and the descent between two distances on the profile,
   * every ride included.
   *
   * @param {Profile} profile A `readProfile` result.
   * @param {number} fromM On the profile's own axis.
   * @param {number} toM
   * @returns {{ascentM: ?number, descentM: ?number}} Both null where the
   *   stretch has no height at all.
   */
  function climbOver(profile, fromM, toM) {
    var ascent = 0;
    var descent = 0;
    var seen = false;
    ((profile && profile.runs) || []).forEach(function (run) {
      /** @type {?number} */
      var previous = null;
      for (var i = 0; i < run.length; i += 1) {
        var point = run[i];
        var before = i > 0 ? run[i - 1] : null;
        /** @type {Array<number>} */
        var heights = [];
        if (before && before.d < fromM && point.d > fromM) heights.push(heightAt(before, point, fromM));
        if (point.d >= fromM && point.d <= toM) heights.push(point.e);
        if (before && before.d < toM && point.d > toM) heights.push(heightAt(before, point, toM));
        heights.forEach(function (e) {
          seen = true;
          if (previous !== null) {
            var delta = e - previous;
            if (delta > 0) ascent += delta;
            else descent -= delta;
          }
          previous = e;
        });
        if (point.d > toM) break;
      }
    });
    return seen ? { ascentM: ascent, descentM: descent } : { ascentM: null, descentM: null };
  }

  /**
   * The stretches of `[fromM, toM]` that lie on no lift ride.
   *
   * @param {number} fromM
   * @param {number} toM
   * @param {Array<LiftMetres>} lifts Rides on the profile's axis; one
   *   without both ends in metres is ignored.
   * @returns {Array<Array<number>>} `[from, to]` pairs, in order.
   */
  function offLifts(fromM, toM, lifts) {
    var rides = (lifts || [])
      .filter(function (ride) {
        return ride && typeof ride.from_m === 'number' && typeof ride.to_m === 'number'
          && ride.to_m > ride.from_m;
      })
      .map(function (ride) { return [/** @type {number} */ (ride.from_m), /** @type {number} */ (ride.to_m)]; })
      .sort(function (a, b) { return a[0] - b[0]; });
    /** @type {Array<Array<number>>} */
    var pieces = [];
    var cursor = fromM;
    rides.forEach(function (ride) {
      if (ride[1] <= cursor || ride[0] >= toM) return;
      if (ride[0] > cursor) pieces.push([cursor, ride[0]]);
      cursor = Math.max(cursor, ride[1]);
    });
    if (cursor < toM) pieces.push([cursor, toM]);
    return pieces;
  }

  /**
   * The climb and the descent between two distances on the profile, with
   * every lift ride's stretch left out (SNOW-1736).
   *
   * @param {Profile} profile A `readProfile` result.
   * @param {number} fromM On the profile's own axis.
   * @param {number} toM
   * @param {Array<LiftMetres>} [lifts] The route's rides on the same axis.
   * @returns {{ascentM: ?number, descentM: ?number}} Both null where the
   *   stretch has no height at all; both 0 for a stretch wholly on a ride.
   */
  function climbBetween(profile, fromM, toM, lifts) {
    var pieces = offLifts(fromM, toM, lifts || []);
    if (!pieces.length) {
      var ridden = climbOver(profile, fromM, toM);
      return ridden.ascentM === null ? ridden : { ascentM: 0, descentM: 0 };
    }
    /** @type {?number} */
    var ascent = null;
    /** @type {?number} */
    var descent = null;
    pieces.forEach(function (piece) {
      var climb = climbOver(profile, piece[0], piece[1]);
      if (climb.ascentM === null || climb.descentM === null) return;
      ascent = (ascent || 0) + climb.ascentM;
      descent = (descent || 0) + climb.descentM;
    });
    return { ascentM: ascent, descentM: descent };
  }

  /**
   * What a cut removes and what it keeps.
   *
   * @param {Profile} profile A `readProfile` result.
   * @param {number} boundary The cut.
   * @param {number} sampleCount N.
   * @param {number} spanM The route's length, for the distances.
   * @param {'start'|'end'} side
   * @param {Array<LiftMetres>} [lifts] The route's rides on the profile's
   *   axis (route_profile.js `read`), whose climb neither part counts.
   * @returns {{removing: Figures, keeping: Figures}}
   */
  function split(profile, boundary, sampleCount, spanM, side, lifts) {
    var lineM = (profile && profile.distanceM) || 0;
    var cutShare = sampleCount > 0 ? boundary / sampleCount : 0;
    /**
     * @param {number} fromShare
     * @param {number} toShare
     * @returns {Figures}
     */
    function part(fromShare, toShare) {
      var climb = climbBetween(profile, fromShare * lineM, toShare * lineM, lifts);
      return {
        distanceM: (toShare - fromShare) * spanM,
        ascentM: climb.ascentM,
        descentM: climb.descentM,
      };
    }
    var front = part(0, cutShare);
    var back = part(cutShare, 1);
    return side === 'start'
      ? { removing: front, keeping: back }
      : { removing: back, keeping: front };
  }

  /**
   * Great-circle distance between two [lon, lat] points, metres.
   *
   * @param {Array<number>} a
   * @param {Array<number>} b
   * @returns {number}
   */
  function haversineM(a, b) {
    var rad = Math.PI / 180;
    var dLat = (b[1] - a[1]) * rad;
    var dLon = (b[0] - a[0]) * rad;
    var h = Math.sin(dLat / 2) ** 2
      + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dLon / 2) ** 2;
    return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(h)));
  }

  /**
   * The part of a line between two distances along it, ends interpolated:
   * the removed part the map draws dashed.
   *
   * @param {Array<Array<number>>} coordinates [lon, lat, …] points.
   * @param {number} fromM
   * @param {number} toM
   * @returns {Array<Array<number>>} [lon, lat] pairs; empty for nothing.
   */
  function sliceLine(coordinates, fromM, toM) {
    /** @type {Array<Array<number>>} */
    var out = [];
    if (!Array.isArray(coordinates) || coordinates.length < 2 || !(toM > fromM)) return out;
    var travelled = 0;
    for (var i = 1; i < coordinates.length; i += 1) {
      var a = coordinates[i - 1];
      var b = coordinates[i];
      var leg = haversineM(a, b);
      var start = travelled;
      var end = travelled + leg;
      travelled = end;
      if (end < fromM) continue;
      if (start > toM) break;
      /** @param {number} d */
      var at = function (d) {
        var f = leg > 0 ? (d - start) / leg : 0;
        return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f];
      };
      if (!out.length) out.push(start >= fromM ? [a[0], a[1]] : at(fromM));
      out.push(end <= toM ? [b[0], b[1]] : at(toM));
    }
    return out.length >= 2 ? out : [];
  }

  self.pwaRouteEditCore = Object.freeze({
    SNAP_M: SNAP_M,
    STRIDE_M: STRIDE_M,
    MIN_KEPT_M: MIN_KEPT_M,
    initialSide: initialSide,
    initialBoundary: initialBoundary,
    changeovers: changeovers,
    canEdit: canEdit,
    clampBoundary: clampBoundary,
    boundaryDistance: boundaryDistance,
    snap: snap,
    boundaryAt: boundaryAt,
    cutMetres: cutMetres,
    climbBetween: climbBetween,
    split: split,
    sliceLine: sliceLine,
  });
})();
