/*
 * static/js/route_lifts_core.js — a recorded route's lift rides, on the map,
 * the profile and the point card (SNOW-994).
 *
 * A route uploaded from a lift-served day carries `lift_ranges`: each ride
 * found at upload (track/lifts.py), in the two index spaces a leg is sent
 * in (track/lift_wire.py) — `from`/`to`, the first and last 25 m slope
 * segment, both inclusive, which the profile and the point card read; and
 * `point_from`/`point_to`, the feature's own coordinates, which the map
 * slices the lift line from. `kind` is the lift's kind when the map has
 * named it, or null; `duration_s` is the time on it.
 *
 * This module is the pure half: what to draw, and which ride a cursor is
 * on. The map's layers are route_drawing_core.js's, the profile's band
 * elevation_profile_core.js's, and the card route_point_card_core.js's.
 *
 * Hex literal for MapLibre, which cannot read a custom property: it mirrors
 * `--color-route-lift` in `src/css/main.css`.
 *
 * Exports (frozen `self.pwaRouteLiftsCore`):
 *
 *   LIFT_COLOUR               — the lift line and station ring
 *   KINDS                     — the four kinds a ride can be named
 *   PYLON_SPACING_M           — how far apart the pylon rings are drawn
 *   liftCollection(fc)        — one LineString per ride, a Point at each
 *                               of its two stations and one per pylon,
 *                               `{uuid | token, i, kind, role}`
 *   ranges(properties)        — a feature's usable lift ranges
 *   rangeAt(ranges, index)    — the ride a segment index is on, or null
 *   hasLifts(fc)              — whether any route in a payload has a ride
 */

// @ts-check

(function () {
  'use strict';

  /** Mirrors `--color-route-lift`. */
  const LIFT_COLOUR = '#0d9488';

  /**
   * How far apart a ride's pylon rings are drawn, in metres. Not where the
   * real pylons stand, which nothing here knows: a regular beat along the
   * line, so a ride reads as a lift the way the base map draws one.
   */
  const PYLON_SPACING_M = 150;

  /** Metres per degree of latitude, for the short distances along a ride. */
  const METRES_PER_DEGREE = 111320;

  /** The kinds the server names a ride (apps/routes/services/lift_kinds.py). */
  const KINDS = Object.freeze(['cable_car', 'gondola', 'chair_lift', 'drag_lift']);

  /**
   * One ride as it arrives on the wire, checked rather than trusted.
   *
   * @typedef {object} WireLift
   * @property {number} [i] Its 1-based number.
   * @property {number} [from] Its first slope segment, inclusive.
   * @property {number} [to] Its last slope segment, inclusive.
   * @property {number} [point_from] Its first coordinate index.
   * @property {number} [point_to] Its last coordinate index, inclusive.
   * @property {?string} [kind] One of KINDS, or null.
   * @property {number} [duration_s] Seconds on the lift.
   */

  /**
   * @typedef {{type: string, features: Array<object>}} FeatureCollection
   */

  /**
   * An empty FeatureCollection — `setData` throws on a null.
   *
   * @returns {FeatureCollection}
   */
  function empty() {
    return { type: 'FeatureCollection', features: [] };
  }

  /**
   * Whether a value is a usable, non-negative integer index.
   *
   * @param {*} value
   * @returns {boolean}
   */
  function isIndex(value) {
    return Number.isInteger(value) && value >= 0;
  }

  /**
   * A feature's lift ranges, keeping only those whose segment indexes
   * hold together. A kind outside KINDS reads as unknown.
   *
   * @param {any} properties A route feature's properties.
   * @returns {Array<WireLift>}
   */
  function ranges(properties) {
    const raw = properties && properties.lift_ranges;
    if (!Array.isArray(raw)) return [];
    return raw
      .filter((range) => range && isIndex(range.from) && isIndex(range.to)
        && range.from <= range.to)
      .map((range) => Object.assign({}, range, {
        kind: KINDS.includes(range.kind) ? range.kind : null,
      }));
  }

  /**
   * The ride a slope-segment index is on, both ends inclusive.
   *
   * @param {Array<WireLift>} lifts A feature's `ranges`.
   * @param {number} index A segment index.
   * @returns {?WireLift}
   */
  function rangeAt(lifts, index) {
    if (!Array.isArray(lifts) || !Number.isFinite(index)) return null;
    for (const lift of lifts) {
      if (/** @type {number} */ (lift.from) <= index
        && index <= /** @type {number} */ (lift.to)) {
        return lift;
      }
    }
    return null;
  }

  /**
   * What a route's drawn features carry to name it: its `uuid`, or a
   * pending share's `token`, as route_legs_core.js's legs do.
   *
   * @param {any} properties
   * @returns {{uuid?: string, token?: string}}
   */
  function routeIdentity(properties) {
    if (properties.uuid) return { uuid: String(properties.uuid) };
    if (properties.token) return { token: String(properties.token) };
    return {};
  }

  /**
   * One LineString per ride and a Point at each of its stations.
   *
   * The line is `coordinates[point_from..point_to]`, both inclusive; a
   * ride whose indexes do not slice the geometry is left out. The two
   * stations carry `role: 'station'`, the line `role: 'line'` and each
   * pylon `role: 'pylon'`, so one source feeds the line layer and the two
   * ring layers.
   *
   * @param {?{features?: Array<any>}} geojson The routes FeatureCollection.
   * @returns {FeatureCollection}
   */
  function liftCollection(geojson) {
    const out = empty();
    const features = (geojson && geojson.features) || [];
    for (const feature of features) {
      const properties = (feature && feature.properties) || {};
      const coordinates = feature && feature.geometry && feature.geometry.coordinates;
      if (!Array.isArray(coordinates)) continue;
      for (const lift of ranges(properties)) {
        const first = lift.point_from;
        const last = lift.point_to;
        if (!isIndex(first) || !isIndex(last)) continue;
        if (/** @type {number} */ (first) >= /** @type {number} */ (last)) continue;
        if (/** @type {number} */ (last) >= coordinates.length) continue;
        const line = coordinates.slice(first, /** @type {number} */ (last) + 1);
        const base = Object.assign({ i: lift.i, kind: lift.kind }, routeIdentity(properties));
        out.features.push({
          type: 'Feature',
          geometry: { type: 'LineString', coordinates: line },
          properties: Object.assign({ role: 'line' }, base),
        });
        for (const point of [line[0], line[line.length - 1]]) {
          out.features.push({
            type: 'Feature',
            geometry: { type: 'Point', coordinates: [point[0], point[1]] },
            properties: Object.assign({ role: 'station' }, base),
          });
        }
        for (const point of pylonPoints(line)) {
          out.features.push({
            type: 'Feature',
            geometry: { type: 'Point', coordinates: point },
            properties: Object.assign({ role: 'pylon' }, base),
          });
        }
      }
    }
    return out;
  }

  /**
   * The ground distance between two [lon, lat] points, in metres, on a
   * local flat projection: good to well under a metre over a lift's span.
   *
   * @param {Array<number>} a
   * @param {Array<number>} b
   * @returns {number}
   */
  function metresBetween(a, b) {
    const dx = (b[0] - a[0]) * METRES_PER_DEGREE * Math.cos((a[1] * Math.PI) / 180);
    const dy = (b[1] - a[1]) * METRES_PER_DEGREE;
    return Math.hypot(dx, dy);
  }

  /**
   * The pylon points along a ride: every PYLON_SPACING_M from the bottom
   * station, stopping half a spacing short of the top one so no ring
   * crowds a station.
   *
   * @param {Array<Array<number>>} line The ride's coordinates.
   * @returns {Array<Array<number>>} [lon, lat] points, possibly none.
   */
  function pylonPoints(line) {
    const steps = [];
    let total = 0;
    for (let i = 1; i < line.length; i += 1) {
      const d = metresBetween(line[i - 1], line[i]);
      steps.push(d);
      total += d;
    }
    const out = [];
    let walked = 0;
    let next = PYLON_SPACING_M;
    for (let i = 1; i < line.length && next <= total - PYLON_SPACING_M / 2; i += 1) {
      const d = steps[i - 1];
      while (d > 0 && walked + d >= next && next <= total - PYLON_SPACING_M / 2) {
        const f = (next - walked) / d;
        const a = line[i - 1];
        const b = line[i];
        out.push([a[0] + f * (b[0] - a[0]), a[1] + f * (b[1] - a[1])]);
        next += PYLON_SPACING_M;
      }
      walked += d;
    }
    return out;
  }

  /**
   * Whether any route in a payload carries a ride.
   *
   * @param {?{features?: Array<any>}} geojson
   * @returns {boolean}
   */
  function hasLifts(geojson) {
    const features = (geojson && geojson.features) || [];
    return features.some((feature) => ranges(feature && feature.properties).length > 0);
  }

  self.pwaRouteLiftsCore = Object.freeze({
    LIFT_COLOUR: LIFT_COLOUR,
    PYLON_SPACING_M: PYLON_SPACING_M,
    KINDS: KINDS,
    liftCollection: liftCollection,
    ranges: ranges,
    rangeAt: rangeAt,
    hasLifts: hasLifts,
  });
})();
