// @ts-check
/*
 * static/js/terrain_sync_core.js — the pure half of the phone's "Sync with
 * bulletin" (SNOW-1749).
 *
 * Sync is the steep terrain filter with its aspects and heights set by the
 * bulletin instead of the reader: the same class tiles, layer and palettes
 * (terrain_filter_core.js), a different classifier. Each region follows its
 * own bulletin for the map's day, from the rules the problem-terrain layer
 * already reads (bulletin_terrain_core.js). The slope is fixed at 30° and
 * over.
 *
 *   MATCH   — ground of 30° or more that ONE rule takes in by both its
 *             aspect and its height. Rules are never merged into one aspect
 *             list and one height range: a bulletin that says north above
 *             2,400 m and south below 2,000 m says nothing about north at
 *             1,900 m.
 *   NODATA  — steep ground the bulletin cannot answer for, in the filter's
 *             own hatch: only an undecided rule takes it in, or no region
 *             with a bulletin for the day holds it, or the day failed to
 *             load. Never blank, so it is never read as safe.
 *   NONE    — ground under 30°, level ground, and steep ground the region's
 *             bulletin does not name: what the filter leaves clear.
 *
 * While the day loads nothing is painted: a hatch would claim there is no
 * bulletin before anyone knows.
 *
 * Not the SLABS model. That is Problem terrain's, and rating the ground by
 * it here would make two layers into one.
 * docs/decisions/sync-with-bulletin-is-the-filter-set-by-the-bulletin.md
 *
 * Reads `self.pwaTerrainFilterCore` and `self.pwaBulletinTerrainCore` at
 * parse time, so both load first. Every function is pure.
 *
 * Exports (frozen `self.pwaTerrainSyncCore`):
 *
 *   MIN_SLOPE                             the fixed slope, in degrees
 *   regionClassifier(rules, mode)         (cell) => palette index
 *   tileClassifier(classifiers, index, mode)  for paintTile
 *   emptyClassifier()                     paints nothing: the day is loading
 *   regionAt(regions, lng, lat)           the region holding a point, or null
 *   syncHash(state, day, mode)            the tile URL's cache-buster
 */
(function terrainSyncCoreInit() {
  'use strict';

  const TERRAIN = self.pwaTerrainFilterCore;
  const BULLETIN = self.pwaBulletinTerrainCore;

  /** @typedef {{ mask: number, lower: number, upper: number, decided: boolean }} Rule */
  /** @typedef {{ kind: 'data'|'level'|'nodata', height: number, octant: number, band: number }} Cell */
  /** @typedef {'match'|'slope'} Mode */
  /** @typedef {(cell: Cell) => number} Classify */
  /** @typedef {{ rings: number[][][], bbox: number[] }} Outline */

  const MIN_SLOPE = 30;

  /**
   * What a mode's palette calls the three answers. One tint has one colour
   * for a match; By slope has one a class, read from the filter's own
   * classifier.
   *
   * @param {Mode} mode
   * @returns {{ none: number, nodata: number, match: Classify }}
   */
  function answers(mode) {
    const index = mode === 'slope' ? TERRAIN.SLOPE_PALETTE_INDEX : TERRAIN.PALETTE_INDEX;
    return {
      none: index.NONE,
      nodata: index.NODATA,
      match: TERRAIN.createClassifier({ mode: mode, minSlope: MIN_SLOPE }),
    };
  }

  /**
   * @param {Rule} rule
   * @param {Cell} cell
   * @returns {boolean} Whether the rule takes the ground in, by both its
   *   aspect and its height.
   */
  function admits(rule, cell) {
    return (rule.mask & (1 << cell.octant)) !== 0
      && cell.height >= rule.lower
      && cell.height < rule.upper;
  }

  /**
   * One region's answer for a pixel, by its own bulletin.
   *
   * @param {ReadonlyArray<Rule>} rules From bulletin_terrain_core.js's
   *   normaliseRules.
   * @param {Mode} mode The filter's colour.
   * @returns {Classify}
   */
  function regionClassifier(rules, mode) {
    const answer = answers(mode);
    const decided = rules.filter((rule) => rule.decided);
    const undecided = rules.filter((rule) => !rule.decided);
    return function classify(cell) {
      if (cell.kind === 'nodata') return answer.nodata;
      if (cell.kind === 'level' || cell.band < BULLETIN.STEEP_BAND) return answer.none;
      if (decided.some((rule) => admits(rule, cell))) return answer.match(cell);
      return undecided.some((rule) => admits(rule, cell)) ? answer.nodata : answer.none;
    };
  }

  /**
   * A tile's classifier: each pixel by the region that holds it, and steep
   * ground in no region with a bulletin hatched.
   *
   * @param {ReadonlyArray<Classify>} classifiers Slot k + 1's is classifiers[k].
   * @param {Uint8Array|null} index From bulletin_terrain_core.js's
   *   regionIndex; null where no region with a bulletin touches the tile.
   * @param {Mode} mode
   * @returns {(cell: Cell, px: number, py: number) => number}
   */
  function tileClassifier(classifiers, index, mode) {
    const outside = unansweredClassifier(mode);
    const size = TERRAIN.TILE_SIZE;
    return function byRegion(cell, px, py) {
      const slot = index ? index[py * size + px] : 0;
      return slot ? classifiers[slot - 1](cell) : outside(cell);
    };
  }

  /**
   * Ground with no bulletin to answer for it.
   *
   * @param {Mode} mode
   * @returns {Classify}
   */
  function unansweredClassifier(mode) {
    const answer = answers(mode);
    return function classify(cell) {
      if (cell.kind === 'nodata') return answer.nodata;
      return cell.kind === 'level' || cell.band < BULLETIN.STEEP_BAND ? answer.none : answer.nodata;
    };
  }

  /** @returns {() => number} Paints nothing: the day is still loading. */
  function emptyClassifier() {
    return () => TERRAIN.PALETTE_INDEX.NONE;
  }

  /**
   * Whether a point is inside an outline, by the even-odd rule, so a hole
   * is a hole and an island an island.
   *
   * @param {Outline} outline
   * @param {number} lng
   * @param {number} lat
   * @returns {boolean}
   */
  function holds(outline, lng, lat) {
    const [west, south, east, north] = outline.bbox;
    if (lng < west || lng > east || lat < south || lat > north) return false;
    let inside = false;
    for (const ring of outline.rings) {
      for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
        const [xi, yi] = ring[i];
        const [xj, yj] = ring[j];
        if ((yi > lat) !== (yj > lat) && lng < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) {
          inside = !inside;
        }
      }
    }
    return inside;
  }

  /**
   * The region of the day's that holds a point.
   *
   * @template {Outline} T
   * @param {ReadonlyArray<T>} regions
   * @param {number} lng
   * @param {number} lat
   * @returns {T|null}
   */
  function regionAt(regions, lng, lat) {
    return regions.find((region) => holds(region, lng, lat)) || null;
  }

  /**
   * What the tiles are painted from, for their URL: another day, another
   * issue of it, another colour or another state is another picture.
   *
   * @param {'loading'|'ready'|'failed'} state
   * @param {{ hash: string }|null} day
   * @param {Mode} mode
   * @returns {string}
   */
  function syncHash(state, day, mode) {
    const drawn = state === 'ready' && day ? day.hash : state;
    return `sync-${drawn}-${mode === 'slope' ? 's' : 'm'}`;
  }

  self.pwaTerrainSyncCore = Object.freeze({
    MIN_SLOPE,
    regionClassifier,
    tileClassifier,
    emptyClassifier,
    regionAt,
    syncHash,
  });
}());
