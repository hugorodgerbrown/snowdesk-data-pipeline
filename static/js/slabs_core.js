/*
 * static/js/slabs_core.js — the SLABS avalanche-risk model, reconstructed
 * (SNOW-1720).
 *
 * Rates one slope on one day from its steepness, the region's danger level
 * as a continuous number, how far it lies inside the bulletin's critical
 * height, and whether it faces a critical direction. The answer is a risk
 * relative to the average ski-touring point (1.0) and a class: slight,
 * elevated or high.
 *
 * Source: Degraeuwe, Schmudlach, Winkler and Köhler, "SLABS", Cold Regions
 * Science and Technology 221, 2024,
 * https://doi.org/10.1016/j.coldregions.2024.104169. The paper does not
 * publish its coefficients; this is a RECONSTRUCTION from its risk ratios
 * (Table 1) and class boundaries (Fig. 3).
 *
 *   ln risk = S(slope) − S(28) + H(dce) − H(960)
 *             + ln(4.3)·(level − 3) + ln(3.4)·(inAspect − 1)
 *
 * S and H are cumulative ln(multiplier) at the knots, linear between them
 * and flat past both ends. S below 20° and H below −500 m are our
 * extrapolation.
 *
 * track/slabs.py is the server's twin; both are held to
 * tests/fixtures/slabs_cases.json. Every surface calls `groundClass`, so the
 * map, the location sheet and a route cannot disagree about one slope. The
 * slope it rates is the steepest ground within 40 m where that figure is
 * known (terrain_msa_core.js, SNOW-1728), else the slope under the point. A
 * class is a planning starting point, not a verdict
 * (docs/decisions/swiss-problem-terrain-is-the-slabs-model.md).
 *
 * Every function here is pure.
 *
 * Exports (frozen `self.pwaSlabsCore`):
 *
 *   ELEVATED_FROM / HIGH_FROM / MAX_LEVEL / STEEP_BAND
 *   riskClass(risk)                          → 'slight' | 'elevated' | 'high'
 *   classify(slope, level, dce, inAspect)    → {risk, cls} | null
 *   normaliseZone(raw)                       → Zone | null
 *   raterFor(zone)                           → (height, octant, band, steepest?) => … | null
 *   modelApplies(zone)                       → boolean
 *   groundClass(zone, height, octant, band, steepest?) → {risk, cls} | null
 */

// @ts-check

(function () {
  'use strict';

  /** @typedef {'slight'|'elevated'|'high'} RiskClass */

  /** @typedef {{risk: number, cls: RiskClass}} GroundRisk */

  /**
   * @typedef {object} Zone A bulletin's core zone (SNOW-1719).
   * @property {number} level The danger level; SLF 2+ is 2.333.
   * @property {number[]} aspects Critical octants N=0 … NW=7; empty is every one.
   * @property {number} elevation The critical height, metres.
   * @property {boolean} above Whether the danger lies above that height.
   */

  const ELEVATED_FROM = 2.52;
  const HIGH_FROM = 6.73;

  /** Above this level the model is not used: SLF 4− (3.667) and up. */
  const MAX_LEVEL = 3.5;

  /**
   * Rated by the slope under the point, only ground of 30° and over can be
   * above slight. A 40 m figure needs no such floor.
   */
  const STEEP_BAND = 6;
  const BAND_DEG = 5;
  const BANDS = 18;
  const MAX_DEG = 90;

  const LN_LEVEL = Math.log(4.3);
  const LN_ASPECT = Math.log(3.4);

  /**
   * @param {ReadonlyArray<readonly [number, number]>} steps `[knot, multiplier]`.
   * @returns {Array<[number, number]>} `[knot, cumulative ln multiplier]`.
   */
  function curve(steps) {
    let total = 0;
    return steps.map(([knot, multiplier]) => {
      total += Math.log(multiplier);
      return [knot, total];
    });
  }

  const SLOPE_CURVE = curve([
    [0, 1], [5, 1.5], [10, 1.5], [15, 2.0], [20, 2.5],
    [25, 2.9], [30, 3.3], [35, 4.9], [40, 3.2], [45, 1.4],
  ]);
  const HEIGHT_CURVE = curve([
    [-1500, 1], [-1000, 2.5], [-500, 3.0], [0, 5.3], [500, 2.7], [960, 1.1],
  ]);

  /**
   * Read a curve: linear between knots, flat past both ends.
   *
   * @param {ReadonlyArray<readonly [number, number]>} knots
   * @param {number} x
   * @returns {number}
   */
  function at(knots, x) {
    if (x <= knots[0][0]) return knots[0][1];
    for (let i = 1; i < knots.length; i += 1) {
      const [x1, y1] = knots[i];
      if (x <= x1) {
        const [x0, y0] = knots[i - 1];
        return y0 + ((y1 - y0) * (x - x0)) / (x1 - x0);
      }
    }
    return knots[knots.length - 1][1];
  }

  const BASE = at(SLOPE_CURVE, 28) + at(HEIGHT_CURVE, 960);

  /**
   * The class of a risk; each lower bound is inclusive.
   *
   * @param {number} risk
   * @returns {RiskClass}
   */
  function riskClass(risk) {
    if (risk >= HIGH_FROM) return 'high';
    return risk >= ELEVATED_FROM ? 'elevated' : 'slight';
  }

  /**
   * Rate one point with the model.
   *
   * @param {*} slope Degrees.
   * @param {*} level The danger level as a continuous number.
   * @param {*} dce Metres inside the critical height; negative is outside.
   * @param {*} inAspect Whether it faces a critical direction.
   * @returns {GroundRisk|null} null when any input is missing.
   */
  function classify(slope, level, dce, inAspect) {
    if (!Number.isFinite(slope) || !Number.isFinite(level) || !Number.isFinite(dce)) return null;
    if (typeof inAspect !== 'boolean') return null;
    const risk = Math.exp(
      at(SLOPE_CURVE, slope) + at(HEIGHT_CURVE, dce) - BASE
        + LN_LEVEL * (level - 3) + (inAspect ? 0 : -LN_ASPECT),
    );
    return { risk, cls: riskClass(risk) };
  }

  /**
   * Read a core zone off the wire, or null when it is missing or malformed.
   *
   * @param {*} raw
   * @returns {Zone|null}
   */
  function normaliseZone(raw) {
    if (!raw || typeof raw !== 'object') return null;
    if (!Number.isFinite(raw.level) || !Number.isFinite(raw.elevation)) return null;
    if (typeof raw.above !== 'boolean' || !Array.isArray(raw.aspects)) return null;
    if (!raw.aspects.every((/** @type {*} */ a) => Number.isInteger(a) && a >= 0 && a <= 7)) return null;
    return { level: raw.level, aspects: [...raw.aspects], elevation: raw.elevation, above: raw.above };
  }

  /**
   * Build one zone's rater — the rule every surface shares. The zone is read
   * once, so a tile's 65,536 pixels do not each check it again.
   *
   * The slope is `steepest`, the steepest ground within 40 m in degrees,
   * where it is known. Without it, the slope is the band's midpoint, the only
   * steepness the class tiles hold, and ground under 30° is always slight.
   *
   * @param {*} raw A core zone, or null.
   * @returns {((height: *, octant: *, band: *, steepest?: *) => GroundRisk|null)|null} null
   *   where the model is not used; see `modelApplies`.
   */
  function raterFor(raw) {
    const zone = normaliseZone(raw);
    if (!zone || zone.level > MAX_LEVEL) return null;
    const { level, elevation, above, aspects } = zone;
    const critical = [0, 1, 2, 3, 4, 5, 6, 7].map((o) => aspects.length === 0 || aspects.includes(o));
    return function rate(height, octant, band, steepest) {
      if (!Number.isFinite(height)) return null;
      if (!Number.isInteger(octant) || octant < 0 || octant > 7) return null;
      if (!Number.isInteger(band) || band < 0 || band >= BANDS) return null;
      const dce = above ? height - elevation : elevation - height;
      const known = Number.isFinite(steepest) && steepest >= 0 && steepest <= MAX_DEG;
      const slope = known ? steepest : band * BAND_DEG + BAND_DEG / 2;
      const rated = classify(slope, level, dce, critical[octant]);
      if (rated && !known && band < STEEP_BAND) rated.cls = 'slight';
      return rated;
    };
  }

  /**
   * Whether the model rates ground with this zone: there is one, and the
   * danger level is under 4. Elsewhere the map keeps the bulletin's rules.
   *
   * @param {*} zone
   * @returns {boolean}
   */
  function modelApplies(zone) {
    return raterFor(zone) !== null;
  }

  /**
   * Rate one piece of ground on one day.
   *
   * @param {*} zone A core zone, or null.
   * @param {*} height Metres.
   * @param {*} octant N=0 … NW=7; null on level ground.
   * @param {*} band The 5° slope band, 0–17.
   * @param {*} [steepest] The steepest ground within 40 m, degrees, if known.
   * @returns {GroundRisk|null} null where the model gives no answer.
   */
  function groundClass(zone, height, octant, band, steepest) {
    const rate = raterFor(zone);
    return rate ? rate(height, octant, band, steepest) : null;
  }

  self.pwaSlabsCore = Object.freeze({
    ELEVATED_FROM,
    HIGH_FROM,
    MAX_LEVEL,
    STEEP_BAND,
    riskClass,
    classify,
    normaliseZone,
    raterFor,
    modelApplies,
    groundClass,
  });
})();
