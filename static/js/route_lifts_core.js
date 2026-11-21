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
 *   liftCollection(fc)        — one LineString per ride and a Point at
 *                               each of its two stations,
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
   * stations carry `role: 'station'`, the line `role: 'line'`, so one
   * source feeds the line layer and the ring layer.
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
      }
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
    KINDS: KINDS,
    liftCollection: liftCollection,
    ranges: ranges,
    rangeAt: rangeAt,
    hasLifts: hasLifts,
  });
})();
