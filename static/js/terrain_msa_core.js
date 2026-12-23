/*
 * static/js/terrain_msa_core.js — the "steepest ground within 40 m" tiles,
 * read on the device (SNOW-1728).
 *
 * The figure is MSA40, the slope input of the SLABS model (slabs_core.js):
 * the 85th percentile of the slope within a 40 m disc. snowdesk-tiles
 * publishes it as a Swiss tileset
 * (docs/decisions/msa40-is-a-separate-swiss-tileset.md), and
 * `settings.TERRAIN_MSA_TILE_URL` is its template.
 *
 * THE PIXEL CONTRACT (256 px, 8-bit greyscale PNG, so a canvas reads
 * R = G = B):
 *
 *   0–180    degrees × 2.
 *   255      no data: outside Switzerland, or a disc with a hole in it.
 *   181–254  never published, so a tile holding one is broken.
 *
 * A tile with no Swiss value answers HTTP 204. No data, a 204, a failed
 * request and a broken tile all mean "no figure", and the rating falls back
 * to the slope under the point. None of them is gentle ground.
 *
 * track/terrain_msa.py is the server's twin; both are held to
 * tests/fixtures/terrain_msa/.
 *
 * Every function here is pure.
 *
 * Exports (frozen `self.pwaTerrainMsaCore`):
 *
 *   MIN_ZOOM / MAX_ZOOM / TILE_SIZE / BOUNDS
 *   degreesOf(grey)            → degrees | null
 *   greysFrom(rgba)            → Uint8Array | null (a broken tile)
 *   tileInBounds(z, x, y)      → boolean
 *   tileUrl(template, z, x, y) → string
 */

// @ts-check

(function () {
  'use strict';

  const MIN_ZOOM = 12;
  const MAX_ZOOM = 14;
  const TILE_SIZE = 256;

  const MAX_GREY = 180;
  const NODATA_GREY = 255;
  const STEPS_PER_DEGREE = 2;

  /** The tileset's own bounds (its tiles.json): west, south, east, north. */
  const BOUNDS = Object.freeze([5.955902, 45.817958, 10.492171, 47.808454]);

  /**
   * The figure one pixel holds.
   *
   * @param {number} grey
   * @returns {number|null} Degrees, or null where there is no figure.
   */
  function degreesOf(grey) {
    return grey >= 0 && grey <= MAX_GREY ? grey / STEPS_PER_DEGREE : null;
  }

  /**
   * One grey a pixel from a canvas's RGBA bytes, or null for a tile that is
   * not one of ours: the wrong size, or a value the tileset never publishes.
   * The tiles are opaque, so a clear pixel is canvas the image did not reach.
   *
   * @param {ArrayLike<number>} rgba
   * @returns {Uint8Array|null}
   */
  function greysFrom(rgba) {
    if (!rgba || rgba.length !== TILE_SIZE * TILE_SIZE * 4) return null;
    const greys = new Uint8Array(TILE_SIZE * TILE_SIZE);
    for (let i = 0; i < greys.length; i += 1) {
      const grey = rgba[i * 4];
      if (grey > MAX_GREY && grey !== NODATA_GREY) return null;
      if (rgba[i * 4 + 3] !== 255) return null;
      greys[i] = grey;
    }
    return greys;
  }

  /**
   * @param {number} lng
   * @param {number} z
   * @returns {number} The tile column, with its fraction.
   */
  function column(lng, z) {
    return ((lng + 180) / 360) * 2 ** z;
  }

  /**
   * @param {number} lat
   * @param {number} z
   * @returns {number} The tile row, with its fraction.
   */
  function row(lat, z) {
    return ((1 - Math.asinh(Math.tan((lat * Math.PI) / 180)) / Math.PI) / 2) * 2 ** z;
  }

  /**
   * Whether the tileset can hold this tile: a published zoom, touching its
   * bounds. Another tile is never asked for.
   *
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {boolean}
   */
  function tileInBounds(z, x, y) {
    if (z < MIN_ZOOM || z > MAX_ZOOM) return false;
    const [west, south, east, north] = BOUNDS;
    return x + 1 > column(west, z) && x < column(east, z)
      && y + 1 > row(north, z) && y < row(south, z);
  }

  /**
   * @param {string} template
   * @param {number} z
   * @param {number} x
   * @param {number} y
   * @returns {string}
   */
  function tileUrl(template, z, x, y) {
    return template
      .replace('{z}', String(z))
      .replace('{x}', String(x))
      .replace('{y}', String(y));
  }

  self.pwaTerrainMsaCore = Object.freeze({
    MIN_ZOOM,
    MAX_ZOOM,
    TILE_SIZE,
    BOUNDS,
    degreesOf,
    greysFrom,
    tileInBounds,
    tileUrl,
  });
})();
