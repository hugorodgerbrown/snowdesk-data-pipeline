/*
 * static/js/route_cursor_map_core.js — the route cursor, placed on the map
 * (SNOW-1019).
 *
 * The route cursor (route_cursor_core.js) is one sample index, shared by
 * the map, the route panel and the point card. The panel draws
 * it by share along its own x-axis; the map draws it in GEOGRAPHY, from
 * the boundary points the slope record already carries:
 *
 *     properties.slope = { points: [[lon, lat], …],   // N + 1
 *                          angles: [ … ] }             // N
 *
 * Segment i runs from points[i] to points[i + 1], and the cursor index i
 * is drawn at the middle of its segment. Since SNOW-1053 a segment follows
 * the route's own coordinates between the two (`seams`, and
 * `pwaRouteSlopeCore.segmentPaths`), so its middle is the point HALF WAY
 * ALONG that path rather than the average of its ends — which, on a bend,
 * is off the line the dot is meant to sit on. Without `seams`, or with no
 * slope core loaded, it is the average of the ends, as before. Going the other way, a pointer on the map is
 * converted to the sample whose segment middle is nearest on SCREEN,
 * which is the question a reader's pointer asks: "which bit of line am I
 * on", in the pixels they can see.
 *
 * A route with no slope record — never sampled — has no sample axis of
 * its own, and every slope function here answers null for it rather than
 * guessing a position. `shareMidpoints` is the one exception: the panel
 * still gives such a route a cursor, sized from its legs and drawn by
 * share of the distance, and the map matches it by share of the line.
 *
 * Pure: no DOM, no map, and one global read — `cursorPoint` looks the
 * segment's colour, and both it and `segmentMidpoints` the segment's path,
 * up in `self.pwaRouteSlopeCore` when called, never at parse time. map.js projects the midpoints (`map.project`) and hands
 * the pixels in.
 *
 * ## The dot is the colour of the ground under it (SNOW-1052)
 *
 * The cursor's feature carries `colour`: the hex of its segment's slope
 * class, `pwaRouteSlopeCore.CLASSES[classify(angle)].hex`, which mirrors
 * the `--color-slope-*` token the map's z14 slope line draws that segment
 * in — so the dot and the line under it are one colour. A
 * segment the terrain had no answer for takes `UNKNOWN_COLOUR`, as the
 * line does. With no slope core loaded it carries no `colour`, and map.js
 * falls back to the route's own colour.
 *
 * On a lift ride the line is not drawn in slope classes at all
 * (route_legs_core.js `slopeSegmentCollection`), so neither is the cursor:
 * given the route's lift ranges, a segment on a ride takes
 * `pwaRouteLiftsCore.LIFT_COLOUR`, the teal of the lift line it sits on.
 *
 * ## From z14 the cursor IS its segment (SNOW-1145)
 *
 * The point card describes one segment, 25 m of track, and from
 * ROUTE_SLOPE_MINZOOM the map draws the cursor as exactly that segment:
 * `cursorSegment` is the segment's own path, the one the slope line draws
 * it along, in its class colour. Two consecutive indices share a boundary
 * point, so their segments meet end to end with neither gap nor overlap,
 * and the reader can see where the segment the card is about starts and
 * stops. Below z14 the line is drawn in legs, a segment is a few pixels,
 * and the dot stays. This is not the highlighted run SNOW-1052
 * removed (`selectionLine`, a rail selection of many segments): it is the
 * one segment the cursor is on.
 *
 * Exports (frozen `self.pwaRouteCursorMapCore`):
 *
 *   sampleCount(slope)                   → N, or 0 with no usable record
 *   cursorPoint(slope, index, coords, lifts)
 *                                        → Point Feature, or null; its
 *                                          `colour` is the segment's class,
 *                                          or the lift teal on a ride
 *   cursorSegment(slope, index, coords, lifts)
 *                                        → LineString Feature along the
 *                                          segment's path, or null
 *   segmentMidpoints(slope, coords)      → [[lon, lat]] per segment; null
 *                                          for a gap (SNOW-1732)
 *   shareMidpoints(coords, count, breaks) → [[lon, lat]] per equal share
 *                                          of the kept length
 *   lineBounds(coords)                   → [w, s, e, n]; the bullseye's frame
 *   centreTarget(point, coords)          → where "Zoom to point" aims
 *   columnRect(canvas, column, topInset) → the map a desktop column leaves
 *   centreOffset(canvas, rect, padding)  → the easeTo offset to rect's middle
 *                                          of the line, for a route with
 *                                          no slope record
 *   nearestSample(midpointsPx, px, maxPx) → the nearest index, or null
 *   legAt(legs, index)                   → the leg holding an index, or null
 *   visibleRect(canvas, railTop, topInset) → the map the rails leave visible
 *   isInside(point, rect)                → whether a point is in a rect
 *   isVisible(point, rect, covers)       → in rect and under none of covers
 *   panOffset(point, rect, margin)       → the pan that brings it in, or null
 *
 * ## A kept line with gaps (SNOW-1732)
 *
 * A trimmed line can keep several windows of one track. Its slope record
 * carries a `gap` segment between each two stretches, listed in `gaps`;
 * the cursor has no place on one (null midpoint, no dot, no line), so the
 * map never draws or picks a point across a gap.
 *
 * ## The visible map (SNOW-1019)
 *
 * On a phone, with a leg open, the rails cover the bottom two-thirds of
 * the map, and the cursor's dot can land behind them. The map that is
 * actually visible is the canvas above the rail's top edge and below the
 * top chrome. `panOffset` answers how far to pan so the dot is back
 * inside it, `margin` px in from every edge — in `panBy`'s own sign: a
 * dot below the rail's top gives a POSITIVE y, which moves the view down
 * the map and the dot up the screen.
 */

// @ts-check

(function () {
  'use strict';

  /**
   * @typedef {{points?: Array<Array<number>>, angles?: Array<?number>,
   *   seams?: Array<number>, gaps?: Array<number>}} Slope
   *   The slope record off a route feature, already parsed. `seams`
   *   (SNOW-1053) index each boundary into the feature's coordinates;
   *   `gaps` (SNOW-1732) list the segments that join two stretches of a
   *   kept line with gaps.
   */

  /**
   * @typedef {{type: 'Feature', geometry: {type: string,
   *   coordinates: Array<*>}, properties: Object<string, *>}} Feature
   */

  /**
   * Whether a value is a usable [lon, lat] pair.
   *
   * @param {*} point
   * @returns {boolean}
   */
  function isPoint(point) {
    return Array.isArray(point)
      && point.length >= 2
      && Number.isFinite(point[0])
      && Number.isFinite(point[1]);
  }

  /**
   * How many segments a slope record draws: one fewer than its points.
   *
   * @param {?Slope} slope
   * @returns {number} 0 when there is no record or it has under two points.
   */
  function sampleCount(slope) {
    if (!slope || !Array.isArray(slope.points)) return 0;
    return Math.max(0, slope.points.length - 1);
  }

  /**
   * The point a given share of the way along a path, by length.
   *
   * Planar, with longitude scaled by the cosine of the latitude so a
   * degree east and a degree north weigh what they measure on the ground:
   * a segment is about 25 m, far too short for the curve of a meridian to
   * matter. A path with no length answers its first point.
   *
   * @param {Array<Array<number>>} path Usable [lon, lat] points, two or more.
   * @param {number} share How far along, 0 (the start) to 1 (the end).
   * @param {Array<number>} [breaks] Indices into `path` of the first point
   *   after each gap (SNOW-1732); the step into one counts no length.
   * @returns {Array<number>} The [lon, lat] that far along it.
   */
  function along(path, share, breaks) {
    const scale = Math.cos((path[0][1] * Math.PI) / 180);
    const gaps = new Set(Array.isArray(breaks) ? breaks : []);
    /** @type {Array<number>} */
    const lengths = [];
    let total = 0;
    for (let i = 1; i < path.length; i += 1) {
      const dx = (path[i][0] - path[i - 1][0]) * scale;
      const dy = path[i][1] - path[i - 1][1];
      // A gap (SNOW-1732) measures nothing: no share of the line lies in it.
      const length = gaps.has(i) ? 0 : Math.hypot(dx, dy);
      lengths.push(length);
      total += length;
    }
    if (!(total > 0)) return [path[0][0], path[0][1]];
    let remaining = total * share;
    for (let i = 0; i < lengths.length; i += 1) {
      if (remaining <= lengths[i] && lengths[i] > 0) {
        const t = remaining / lengths[i];
        const a = path[i];
        const b = path[i + 1];
        return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      }
      remaining -= lengths[i];
    }
    const last = path[path.length - 1];
    return [last[0], last[1]];
  }

  /**
   * The point half way along a path, by length.
   *
   * @param {Array<Array<number>>} path Usable [lon, lat] points, two or more.
   * @returns {Array<number>} The [lon, lat] half way along it.
   */
  function halfway(path) {
    return along(path, 0.5);
  }

  /**
   * The middle of each of `count` equal shares of a line, in [lon, lat].
   *
   * For a route with no slope record (never sampled, 2026-10-02): its
   * cursor still runs over `count` segments, sized from its legs, and the
   * panel places segment i at (i + 0.5) / count of the profile's width —
   * a share of the distance. Placing the same share along the line is the
   * map's matching guess, so a tap on the line lands on the index the
   * panel draws at that place.
   *
   * @param {*} coordinates The feature's `geometry.coordinates`.
   * A kept line with gaps (SNOW-1732) passes its `breaks`, vertex
   * indices into `coordinates`: the shares are then of the kept length
   * alone, so no middle lands in a gap. Breaks are honoured only when
   * every coordinate is usable, as dropping one would shift them.
   *
   * @param {number} count How many segments the cursor runs over.
   * @param {Array<number>} [breaks] The feature's `breaks`, if any.
   * @returns {Array<Array<number>>} One per segment; empty with no usable
   *   line or no count.
   */
  function shareMidpoints(coordinates, count, breaks) {
    if (!Array.isArray(coordinates) || !Number.isInteger(count) || count < 1) return [];
    const path = coordinates.filter(isPoint);
    if (path.length < 2) return [];
    const gaps = path.length === coordinates.length && Array.isArray(breaks) ? breaks : [];
    /** @type {Array<Array<number>>} */
    const out = [];
    for (let i = 0; i < count; i += 1) out.push(along(path, (i + 0.5) / count, gaps));
    return out;
  }

  /**
   * Whether a segment is a gap in a kept line (SNOW-1732).
   *
   * The render joins a line's stretches with one `gap` segment between
   * each two and lists their indices in the record's `gaps`; such a
   * segment is not ground anyone covered, so it has no middle, no cursor
   * dot and no cursor line.
   *
   * @param {?Slope} slope
   * @param {number} index
   * @returns {boolean}
   */
  function isGap(slope, index) {
    return !!slope && Array.isArray(slope.gaps) && slope.gaps.indexOf(index) !== -1;
  }

  /**
   * The path each segment is drawn along, or null to use the chord.
   *
   * @param {?Slope} slope
   * @param {*} coordinates The feature's `geometry.coordinates`, if any.
   * @returns {?Array<Array<Array<number>>>} One path per segment from
   *   `pwaRouteSlopeCore.segmentPaths`, or null with no core loaded.
   */
  function segmentPathsOf(slope, coordinates) {
    const slopeCore = self.pwaRouteSlopeCore;
    if (!slopeCore || typeof slopeCore.segmentPaths !== 'function') return null;
    return slopeCore.segmentPaths(slope, coordinates);
  }

  /**
   * The middle of one segment, in [lon, lat].
   *
   * Half way along its path where there is one, every point of it
   * usable; the average of its two ends otherwise.
   *
   * @param {Array<*>} points The record's boundary points.
   * @param {number} index The segment.
   * @param {?Array<Array<Array<number>>>} paths Every segment's path, or
   *   null for the chord.
   * @returns {?Array<number>} Null where either end is not a usable point.
   */
  function midpointOf(points, index, paths) {
    const a = points[index];
    const b = points[index + 1];
    if (!isPoint(a) || !isPoint(b)) return null;
    const path = paths ? paths[index] : null;
    if (Array.isArray(path) && path.length >= 2 && path.every(isPoint)) {
      return halfway(path);
    }
    return [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
  }

  /**
   * The middle of each segment, in [lon, lat].
   *
   * Half way along the segment's path when `coordinates` and the record's
   * `seams` place it on the track (SNOW-1053); the average of its two ends
   * otherwise — the chord the segment is then drawn as.
   *
   * @param {?Slope} slope
   * @param {*} [coordinates] The feature's `geometry.coordinates`.
   * @returns {Array<?Array<number>>} One per segment; null where either end
   *   is not a usable point.
   */
  function segmentMidpoints(slope, coordinates) {
    const count = sampleCount(slope);
    if (!count || !slope || !slope.points) return [];
    const points = slope.points;
    const paths = segmentPathsOf(slope, coordinates);
    /** @type {Array<?Array<number>>} */
    const out = [];
    for (let i = 0; i < count; i += 1) {
      out.push(isGap(slope, i) ? null : midpointOf(points, i, paths));
    }
    return out;
  }

  /**
   * The hex a segment is drawn in: the lift teal on a ride, else its slope
   * class's, or the unknown grey.
   *
   * @param {?Slope} slope
   * @param {number} index
   * @param {Array<any>} [lifts] The route's lift ranges
   *   (`pwaRouteLiftsCore.ranges`); none when omitted.
   * @returns {?string} Null when no slope core is loaded.
   */
  function segmentColour(slope, index, lifts) {
    const liftsCore = self.pwaRouteLiftsCore;
    if (Array.isArray(lifts) && lifts.length && liftsCore && liftsCore.rangeAt(lifts, index)) {
      return liftsCore.LIFT_COLOUR;
    }
    const slopeCore = self.pwaRouteSlopeCore;
    if (!slopeCore || !Array.isArray(slopeCore.CLASSES)) return null;
    const angle = slope && Array.isArray(slope.angles) ? slope.angles[index] : null;
    const classIndex = slopeCore.classify(angle);
    if (classIndex === null) return slopeCore.UNKNOWN_COLOUR || null;
    const entry = slopeCore.CLASSES[classIndex];
    return entry && typeof entry.hex === 'string' ? entry.hex : null;
  }

  /**
   * Where the cursor index sits: the middle of its segment, in its colour.
   *
   * @param {?Slope} slope
   * @param {?number} index
   * @param {*} [coordinates] The feature's `geometry.coordinates`, so the
   *   dot sits on the path the segment is drawn along (SNOW-1053).
   * @param {Array<any>} [lifts] The route's lift ranges, so a dot on a
   *   ride is in the lift's teal rather than a slope class.
   * @returns {?Feature} Null for a null index, no record, or an index
   *   outside the route.
   */
  function cursorPoint(slope, index, coordinates, lifts) {
    const count = sampleCount(slope);
    if (index === null || !Number.isInteger(index) || !count) return null;
    if (index < 0 || index >= count || !slope || !slope.points) return null;
    if (isGap(slope, index)) return null;
    const middle = midpointOf(slope.points, index, segmentPathsOf(slope, coordinates));
    if (!middle) return null;
    /** @type {Object<string, *>} */
    const properties = { index: index };
    const colour = segmentColour(slope, index, lifts);
    if (colour) properties.colour = colour;
    return {
      type: 'Feature',
      geometry: { type: 'Point', coordinates: middle },
      properties: properties,
    };
  }

  /**
   * The cursor's segment as a line: its own path, in its colour (SNOW-1145).
   *
   * The path the slope line draws the segment along where the record's
   * `seams` place it on the track, every point of it usable; the chord
   * between its two ends otherwise, as the line is then drawn. Segment i
   * ends on `points[i + 1]` and segment i + 1 starts on it, so the
   * features for two consecutive indices meet end to end.
   *
   * @param {?Slope} slope
   * @param {?number} index
   * @param {*} [coordinates] The feature's `geometry.coordinates`.
   * @param {Array<any>} [lifts] The route's lift ranges, as `cursorPoint`.
   * @returns {?Feature} Null for a null index, no record, an index outside
   *   the route, or an end that is not a usable point.
   */
  function cursorSegment(slope, index, coordinates, lifts) {
    const count = sampleCount(slope);
    if (index === null || !Number.isInteger(index) || !count) return null;
    if (index < 0 || index >= count || !slope || !slope.points) return null;
    if (isGap(slope, index)) return null;
    const a = slope.points[index];
    const b = slope.points[index + 1];
    if (!isPoint(a) || !isPoint(b)) return null;
    const paths = segmentPathsOf(slope, coordinates);
    const path = paths ? paths[index] : null;
    const line = Array.isArray(path) && path.length >= 2 && path.every(isPoint)
      ? path.map((p) => [p[0], p[1]])
      : [[a[0], a[1]], [b[0], b[1]]];
    /** @type {Object<string, *>} */
    const properties = { index: index };
    const colour = segmentColour(slope, index, lifts);
    if (colour) properties.colour = colour;
    return {
      type: 'Feature',
      geometry: { type: 'LineString', coordinates: line },
      properties: properties,
    };
  }

  /**
   * The sample whose segment middle is nearest a screen point.
   *
   * @param {Array<?{x: number, y: number}>} midpointsPx Each segment's
   *   middle, projected to screen pixels; null for one with no position.
   * @param {{x: number, y: number}} px The pointer.
   * @param {number} [maxPx] Beyond this distance nothing is near. Defaults
   *   to no limit.
   * @returns {?number} The index, or null when nothing is within `maxPx`.
   */
  function nearestSample(midpointsPx, px, maxPx) {
    if (!Array.isArray(midpointsPx) || !px) return null;
    const limit = maxPx === undefined ? Infinity : maxPx;
    let best = null;
    let bestDistance = Infinity;
    for (let i = 0; i < midpointsPx.length; i += 1) {
      const m = midpointsPx[i];
      if (!m || !Number.isFinite(m.x) || !Number.isFinite(m.y)) continue;
      const distance = Math.hypot(m.x - px.x, m.y - px.y);
      if (distance < bestDistance) {
        best = i;
        bestDistance = distance;
      }
    }
    return best !== null && bestDistance <= limit ? best : null;
  }

  /**
   * The leg holding a sample index.
   *
   * @template {{from: number, to: number}} L
   * @param {?Array<L>} legs A route's legs, in sample indices.
   * @param {?number} index
   * @returns {?L}
   */
  function legAt(legs, index) {
    if (!Array.isArray(legs) || index === null || !Number.isInteger(index)) return null;
    return legs.find((leg) => leg && index >= leg.from && index <= leg.to) || null;
  }

  /**
   * @typedef {{left: number, top: number, right: number, bottom: number}} Rect
   */

  /**
   * The part of the map canvas the rail and the top chrome leave visible.
   *
   * @param {?Rect} canvas The map container's rect, viewport px.
   * @param {?number} railTop The rail's top edge, viewport px; null when
   *   no rail is open.
   * @param {number} topInset The top chrome's height, px.
   * @returns {?Rect} Null for a canvas with no size (not laid out yet).
   */
  function visibleRect(canvas, railTop, topInset) {
    if (!canvas || !(canvas.right > canvas.left) || !(canvas.bottom > canvas.top)) return null;
    const bottom = typeof railTop === 'number' && Number.isFinite(railTop)
      ? Math.min(canvas.bottom, railTop)
      : canvas.bottom;
    return {
      left: canvas.left,
      top: Math.min(bottom, canvas.top + (topInset || 0)),
      right: canvas.right,
      bottom: bottom,
    };
  }

  /**
   * Whether a point lies inside a rect, edges included.
   *
   * @param {?{x: number, y: number}} point
   * @param {?Rect} rect
   * @returns {boolean}
   */
  function isInside(point, rect) {
    if (!point || !rect) return false;
    return point.x >= rect.left && point.x <= rect.right
      && point.y >= rect.top && point.y <= rect.bottom;
  }

  /**
   * Whether a point is in the visible map and under none of the boxes
   * covering it (SNOW-1354).
   *
   * The leader line asks this of the cursor dot: a dot BESIDE the route
   * panel is in plain view, though it is above the panel's bottom edge,
   * so only the panel's own box hides it — not the band across the map's
   * width that `visibleRect` keeps clear for a pan.
   *
   * @param {?{x: number, y: number}} point
   * @param {?Rect} rect The visible map.
   * @param {Array<?Rect>} [covers] What lies over it, the route panel.
   * @returns {boolean}
   */
  function isVisible(point, rect, covers) {
    if (!isInside(point, rect)) return false;
    return !(covers || []).some((box) => box && isInside(point, box));
  }

  /**
   * One axis of `panOffset`.
   *
   * @param {number} value The point's coordinate.
   * @param {number} low The rect's low edge.
   * @param {number} high The rect's high edge.
   * @param {number} margin
   * @returns {number}
   */
  function axisOffset(value, low, high, margin) {
    if (high - low <= margin * 2) return value - (low + high) / 2;
    if (value < low + margin) return value - (low + margin);
    if (value > high - margin) return value - (high - margin);
    return 0;
  }

  /**
   * The pan that brings a point `margin` px inside a rect.
   *
   * @param {?{x: number, y: number}} point The point, viewport px.
   * @param {?Rect} rect The visible map, viewport px.
   * @param {number} margin How far inside the edges to bring it.
   * @returns {?{x: number, y: number}} `panBy`'s offset, or null when the
   *   point is already inside (or either is unknown).
   */
  function panOffset(point, rect, margin) {
    if (!point || !rect || !Number.isFinite(point.x) || !Number.isFinite(point.y)) return null;
    const m = margin || 0;
    const x = axisOffset(point.x, rect.left, rect.right, m);
    const y = axisOffset(point.y, rect.top, rect.bottom, m);
    if (Math.abs(x) < 0.5 && Math.abs(y) < 0.5) return null;
    return { x: x, y: y };
  }

  /**
   * Where "Zoom to point" aims (Hugo, 2026-10-31; one half of "Centre on
   * route" until 2026-11-27): the placed point, or half way along the line by distance, not its middle vertex, which on
   * an unevenly sampled GPX can sit near either end.
   *
   * @param {?Array<number>} point The placed point's [lon, lat], if any.
   * @param {*} coordinates The route's `geometry.coordinates`.
   * @returns {?Array<number>} [lon, lat], or null with nothing usable.
   */
  function centreTarget(point, coordinates) {
    if (point && isPoint(point)) return [point[0], point[1]];
    const half = shareMidpoints(coordinates, 1);
    if (half.length) return half[0];
    const only = Array.isArray(coordinates) ? coordinates.find(isPoint) : null;
    return only ? [only[0], only[1]] : null;
  }

  /**
   * The map a desktop route column leaves visible: right of the column and
   * under the top chrome, viewport px. (On a phone the sheet covers the
   * foot instead, and `visibleRect` answers.)
   *
   * @param {Rect} canvas The map container's rect.
   * @param {?{right: number, width: number}} column The panel's rect.
   * @param {number} topInset The top chrome's height, px.
   * @returns {Rect}
   */
  function columnRect(canvas, column, topInset) {
    const left = column && column.width > 0 ? Math.min(canvas.right, column.right) : canvas.left;
    return {
      left: left,
      top: Math.min(canvas.bottom, canvas.top + (topInset || 0)),
      right: canvas.right,
      bottom: canvas.bottom,
    };
  }

  /**
   * The `easeTo` offset that lands the target mid-way across `rect`.
   *
   * MapLibre aims at the centre of the PADDED viewport (the padding
   * map_sheet.js writes), so the offset is measured from there.
   *
   * @param {Rect} canvas The map container's rect, viewport px.
   * @param {?Rect} rect The visible map, viewport px.
   * @param {?{top?: number, right?: number, bottom?: number, left?: number}} padding
   *   The map's camera padding.
   * @returns {[number, number]} [x, y]; [0, 0] with no rect.
   */
  function centreOffset(canvas, rect, padding) {
    if (!canvas || !rect) return [0, 0];
    const p = { top: 0, right: 0, bottom: 0, left: 0, ...(padding || {}) };
    const width = canvas.right - canvas.left;
    const height = canvas.bottom - canvas.top;
    const cameraX = p.left + (width - p.left - p.right) / 2;
    const cameraY = p.top + (height - p.top - p.bottom) / 2;
    const targetX = (rect.left + rect.right) / 2 - canvas.left;
    const targetY = (rect.top + rect.bottom) / 2 - canvas.top;
    return [Math.round(targetX - cameraX), Math.round(targetY - cameraY)];
  }

  /**
   * A line's bounding box, [west, south, east, north]: what the panel's
   * bullseye frames with no point placed (2026-10-31).
   *
   * @param {*} coordinates The route's `geometry.coordinates`.
   * @returns {?Array<number>} Null with no usable point.
   */
  function lineBounds(coordinates) {
    const path = Array.isArray(coordinates) ? coordinates.filter(isPoint) : [];
    if (!path.length) return null;
    let west = Infinity;
    let south = Infinity;
    let east = -Infinity;
    let north = -Infinity;
    for (const [lon, lat] of path) {
      if (lon < west) west = lon;
      if (lon > east) east = lon;
      if (lat < south) south = lat;
      if (lat > north) north = lat;
    }
    return [west, south, east, north];
  }

  self.pwaRouteCursorMapCore = Object.freeze({
    lineBounds: lineBounds,
    centreTarget: centreTarget,
    columnRect: columnRect,
    centreOffset: centreOffset,
    visibleRect: visibleRect,
    isInside: isInside,
    isVisible: isVisible,
    panOffset: panOffset,
    sampleCount: sampleCount,
    cursorPoint: cursorPoint,
    cursorSegment: cursorSegment,
    segmentMidpoints: segmentMidpoints,
    shareMidpoints: shareMidpoints,
    nearestSample: nearestSample,
    legAt: legAt,
  });
})();
