/*
 * static/js/route_risk_core.js — where a saved route crosses elevated or
 * high-risk ground on one day (SNOW-1723).
 *
 * The route's slope record gives each 25 m segment the angle and the aspect
 * of the ground under it, and the route's own coordinates give the height.
 * This module puts each segment to the rater of the region it lies in
 * (slabs_core.js `raterFor`, the rule the map paints with) and keeps the
 * answer when it is elevated or high. It holds no model of its own, so a
 * route and the ground under it cannot disagree.
 *
 * ONLY MARKS, NEVER A TOTAL. The answer is a class per segment. How much of a
 * route is elevated or high is not worked out here or anywhere (Hugo, 21 Dec
 * 2026; docs/decisions/legs-not-slope-classes-on-the-map.md).
 *
 * The slope a segment is rated by is the steepest ground within 40 m of it
 * (`slope.steepest`, SNOW-1728) where the record holds that figure and the
 * reader has not chosen the slope under the point, else its own angle.
 *
 * A segment is unmarked — null — on slight ground, and wherever there is no
 * answer: an unknown angle or aspect, no height, or no rated region under it,
 * which is every region outside Switzerland and every one that keeps the
 * bulletin's own paint for the day.
 *
 * Every function here is pure.
 *
 * Exports (frozen `self.pwaRouteRiskCore`):
 *
 *   regionIndex(regions)          → (lon, lat) => rater | null
 *   classesOf(feature, raterAt, options?) → one 'elevated' | 'high' | null per segment
 *   ranges(classes)               → [{from, to, risk}], consecutive runs
 *   riskCollection(fc, classesFor) → one LineString per run,
 *                                   `{uuid, risk}`, for the map's source
 */

// @ts-check

(function () {
  'use strict';

  /** @typedef {'elevated'|'high'} MarkedRisk */

  /**
   * @typedef {(height: *, octant: *, band: *, steepest?: *) => ({cls: string}|null)} Rater
   *
   * @typedef {object} RatedRegion
   * @property {number[][][]} rings Its lng/lat rings; a hole is one of them.
   * @property {number[]} bbox `[west, south, east, north]`.
   * @property {Rater|null} rate Its bulletin's rater; null where the model
   *   gives no answer that day.
   */

  /** The slope tiles' band width in degrees, and the last band's index. */
  const BAND_DEG = 5;
  const LAST_BAND = 17;

  /** Ground under 30° is under this band. */
  const STEEP_BAND = 6;

  /**
   * Whether a point is inside a region's rings, by the even-odd rule the
   * map's own region mask fills with.
   *
   * @param {number[][][]} rings
   * @param {number} lon
   * @param {number} lat
   * @returns {boolean}
   */
  function inRings(rings, lon, lat) {
    let inside = false;
    for (const ring of rings) {
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
        const [xi, yi] = ring[i];
        const [xj, yj] = ring[j];
        if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) {
          inside = !inside;
        }
      }
    }
    return inside;
  }

  /**
   * Build the lookup from a point to its region's rater.
   *
   * Consecutive segments are nearly always in one region, so the last hit is
   * tried first.
   *
   * @param {RatedRegion[]} regions The day's regions.
   * @returns {(lon: number, lat: number) => Rater|null}
   */
  function regionIndex(regions) {
    /** @type {RatedRegion|null} */
    let last = null;
    /**
     * @param {RatedRegion} region
     * @param {number} lon
     * @param {number} lat
     * @returns {boolean}
     */
    const holds = (region, lon, lat) => {
      const [west, south, east, north] = region.bbox;
      return lon >= west && lon <= east && lat >= south && lat <= north
        && inRings(region.rings, lon, lat);
    };
    return (lon, lat) => {
      if (last && holds(last, lon, lat)) return last.rate;
      last = regions.find((region) => holds(region, lon, lat)) || null;
      return last ? last.rate : null;
    };
  }

  /**
   * The class of every segment of one route.
   *
   * The segment is rated where its slope was sampled, at the middle of its
   * two boundary points, and at the mean of the heights at its two seams.
   *
   * @param {*} feature A route Feature from the routes feed.
   * @param {(lon: number, lat: number) => Rater|null} raterAt `regionIndex`'s.
   * @param {{within40m?: boolean, gentle?: boolean}} [options] The reader's
   *   two choices (SNOW-1728): `within40m` false rates by the slope under
   *   the point, `gentle` false leaves ground that is itself under 30°
   *   unmarked. Both are on by default.
   * @returns {Array<MarkedRisk|null>} One per segment; empty when the route
   *   has no usable slope record.
   */
  function classesOf(feature, raterAt, options) {
    const slope = feature && feature.properties && feature.properties.slope;
    const coordinates = feature && feature.geometry && feature.geometry.coordinates;
    if (!slope || !Array.isArray(coordinates)) return [];
    const { points, angles, aspects, seams } = slope;
    if (!Array.isArray(points) || !Array.isArray(angles)) return [];
    if (points.length !== angles.length + 1) return [];
    /** @type {Array<MarkedRisk|null>} */
    const unmarked = angles.map(() => null);
    // Without an aspect or a seam per segment no ground can be rated.
    if (!Array.isArray(aspects) || aspects.length !== angles.length) return unmarked;
    if (!Array.isArray(seams) || seams.length !== points.length) return unmarked;

    const { within40m = true, gentle = true } = options || {};
    // Absent on a route sampled before SNOW-1728, and on one whose figures
    // could not all be read.
    const steepest = within40m && Array.isArray(slope.steepest)
      && slope.steepest.length === angles.length ? slope.steepest : null;

    /** @param {number} boundary */
    const heightAt = (boundary) => {
      const coordinate = coordinates[seams[boundary]];
      return Array.isArray(coordinate) && Number.isFinite(coordinate[2]) ? coordinate[2] : null;
    };
    return unmarked.map((_none, i) => {
      const angle = angles[i];
      const start = heightAt(i);
      const end = heightAt(i + 1);
      if (!Number.isFinite(angle) || start === null || end === null) return null;
      const rate = raterAt(
        (points[i][0] + points[i + 1][0]) / 2,
        (points[i][1] + points[i + 1][1]) / 2,
      );
      if (!rate) return null;
      const band = Math.min(LAST_BAND, Math.floor(angle / BAND_DEG));
      // Its own slope alone never marks ground under 30°, so withholding the
      // figure leaves it unmarked.
      const asks = steepest && (gentle || band >= STEEP_BAND);
      const rated = rate((start + end) / 2, aspects[i], band, asks ? steepest[i] : null);
      return rated && (rated.cls === 'elevated' || rated.cls === 'high') ? rated.cls : null;
    });
  }

  /**
   * The marked stretches: consecutive segments of one class, both ends
   * inclusive.
   *
   * @param {Array<MarkedRisk|null>|null|undefined} classes
   * @returns {Array<{from: number, to: number, risk: MarkedRisk}>}
   */
  function ranges(classes) {
    /** @type {Array<{from: number, to: number, risk: MarkedRisk}>} */
    const out = [];
    (classes || []).forEach((risk, i) => {
      if (!risk) return;
      const run = out[out.length - 1];
      if (run && run.risk === risk && run.to === i - 1) run.to = i;
      else out.push({ from: i, to: i, risk });
    });
    return out;
  }

  /**
   * One line per marked stretch of every route, along the route's own path.
   *
   * @param {{features?: Array<any>}|null} geojson The routes feed.
   * @param {(uuid: string) => Array<MarkedRisk|null>} classesFor
   * @returns {{type: string, features: Array<object>}} Possibly empty, never
   *   null: MapLibre's `setData` throws on a null.
   */
  function riskCollection(geojson, classesFor) {
    /** @type {Array<object>} */
    const features = [];
    const slopeCore = self.pwaRouteSlopeCore;
    for (const feature of (slopeCore && geojson && geojson.features) || []) {
      const properties = (feature && feature.properties) || {};
      if (!properties.uuid) continue;
      const classes = classesFor(String(properties.uuid)) || [];
      const runs = ranges(classes);
      if (!runs.length || !feature.geometry) continue;
      const paths = slopeCore.segmentPaths(properties.slope, feature.geometry.coordinates);
      // Classes of another length were rated from an earlier copy of the
      // line: an edited route draws none until it is rated again.
      if (paths.length !== classes.length) continue;
      for (const run of runs) {
        /** @type {number[][]} */
        const line = [];
        for (let i = run.from; i <= run.to; i += 1) {
          // Each path starts on the point the one before it ended on.
          line.push(...(i === run.from ? paths[i] : paths[i].slice(1)));
        }
        features.push({
          type: 'Feature',
          geometry: { type: 'LineString', coordinates: line },
          properties: { uuid: String(properties.uuid), risk: run.risk },
        });
      }
    }
    return { type: 'FeatureCollection', features };
  }

  self.pwaRouteRiskCore = Object.freeze({ regionIndex, classesOf, ranges, riskCollection });
})();
