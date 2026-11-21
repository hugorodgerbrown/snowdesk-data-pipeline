/*
 * static/js/dot_core.js — the dot tile the danger map draws SLF's
 * sub-levels with (SNOW-1529).
 *
 * SLF refines a level with a suffix: "3-" leans towards 2, "3+" towards 4,
 * "3=" sits in the middle. The map paints a region's level as its flat
 * colour, and a region whose suffix is "-" or "+" gets a second fill on top
 * of that: dots in the NEIGHBOURING level's colour (3- dotted in level 2's
 * yellow, 3+ in level 4's red). "=" and a blank suffix draw no dots. See
 * docs/decisions/sub-levels-are-dots-on-the-map.md.
 *
 * Dots, not stripes, because the downloaded-areas overlay is already a 45°
 * hatch (`hatch_core.js`), and two hatches over one region would read as one
 * mark. Dots and stripes stay distinct where they overlap, so the hatch is
 * left exactly as it is.
 *
 * This module owns the PIXELS, as `hatch_core.js` does: `map.js` passes the
 * neighbouring level's channels in and registers one image per level. The
 * arithmetic is the half worth testing — the dots must not cross the tile
 * edge, or MapLibre's repeat shows a grid of half-dots.
 *
 * THE INVARIANT: `PERIOD` must divide `SIZE`, and every dot must sit wholly
 * inside its period cell. Each cell holds two dots, a quarter of the period
 * in from opposite corners, so the pattern is a diagonal lattice; a dot of
 * `RADIUS` under a quarter period never reaches the cell's edge.
 *
 * HOW THEY ARE DRAWN is server-configured (Hugo, 19 Nov 2026): the radius
 * and the dots' strength as a share of the fill's come from
 * MAP_SUBLEVEL_DOT_RADIUS / _FRACTION, rendered onto `#map` and read with
 * `readSettings`. The defaults are 1.25 CSS px and 0.25.
 *
 * Exports (frozen `self.pwaDotCore`):
 *
 *   SIZE / PERIOD / RADIUS / MAX_RADIUS
 *   DEFAULT_FRACTION / DEFAULT_RADIUS_CSS
 *   dotPixels(r, g, b, radius?) — a MapLibre StyleImage: {width, height, data}
 *   readSettings(dataset)       — {fraction, radius} from `#map`'s dataset
 *   tilesSeamlessly(size, period)
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The image edge, in device pixels. Added to the map at `pixelRatio: 2`,
   * so this is 8 CSS pixels on screen: the spacing of the reviewed mockup.
   */
  const SIZE = 16;

  /** Device pixels from one cell of two dots to the next. Must divide `SIZE`. */
  const PERIOD = 16;

  /** Default dot radius in device pixels: 1.25 CSS pixels at `pixelRatio: 2`. */
  const RADIUS = 2.5;

  /**
   * The largest radius, in device pixels, that keeps the invariant: a
   * quarter period, so a dot never reaches its cell's edge.
   */
  const MAX_RADIUS = PERIOD / 4;

  /** The dots' default strength, as a share of the fill's. */
  const DEFAULT_FRACTION = 0.25;

  /** The default radius in CSS pixels, as MAP_SUBLEVEL_DOT_RADIUS gives it. */
  const DEFAULT_RADIUS_CSS = RADIUS / 2;

  /**
   * Whether an image of `size` tiles seamlessly at `period`.
   *
   * @param {number} size Image edge in pixels.
   * @param {number} period Pixels between cells.
   * @returns {boolean}
   */
  function tilesSeamlessly(size, period) {
    return period > 0 && size % period === 0;
  }

  /**
   * Whether the pixel at (x, y) lies inside one of its cell's two dots.
   *
   * Measured from the pixel's centre, so the dot is symmetric about the
   * point it is drawn round.
   *
   * @param {number} x Column, 0-based.
   * @param {number} y Row, 0-based.
   * @param {number} radius Dot radius in device pixels.
   * @returns {boolean}
   */
  function inDot(x, y, radius) {
    const cx = (x % PERIOD) + 0.5;
    const cy = (y % PERIOD) + 0.5;
    const near = PERIOD / 4;
    const far = (3 * PERIOD) / 4;
    const r2 = radius * radius;
    return (
      (cx - near) ** 2 + (cy - near) ** 2 < r2
      || (cx - far) ** 2 + (cy - far) ** 2 < r2
    );
  }

  /**
   * The dots as raw RGBA, in one colour.
   *
   * Alpha is binary — a dot pixel is fully opaque, the ground fully
   * transparent — so the layer's `fill-opacity`, the same Bulletin opacity
   * step the flat fill uses, is the one knob for how strongly they read.
   * The colour is written into every pixel, transparent ones too, so no
   * filtering that samples a neighbour can bleed a stale colour in.
   *
   * @param {number} r Red, 0–255.
   * @param {number} g Green, 0–255.
   * @param {number} b Blue, 0–255.
   * @param {number} [radius] Dot radius in device pixels; `RADIUS` when
   *   left out, and held at or below `MAX_RADIUS` so the tile stays seamless.
   * @returns {{width: number, height: number, data: Uint8ClampedArray}}
   *   A MapLibre StyleImage.
   */
  function dotPixels(r, g, b, radius) {
    const size = Math.min(MAX_RADIUS, radius === undefined ? RADIUS : radius);
    const data = new Uint8ClampedArray(SIZE * SIZE * 4);
    for (let y = 0; y < SIZE; y += 1) {
      for (let x = 0; x < SIZE; x += 1) {
        const i = (y * SIZE + x) * 4;
        data[i] = r;
        data[i + 1] = g;
        data[i + 2] = b;
        data[i + 3] = inDot(x, y, size) ? 255 : 0;
      }
    }
    return { width: SIZE, height: SIZE, data: data };
  }

  /**
   * Read one number off a dataset value, held to a range, or fall back.
   * @param {string|undefined} value The attribute's text.
   * @param {number} fallback Used when the value is absent or not a number.
   * @param {number} min Lowest value kept.
   * @param {number} max Highest value kept.
   * @returns {number}
   */
  function numberIn(value, fallback, min, max) {
    const n = value === undefined || value === '' ? NaN : Number(value);
    if (!Number.isFinite(n)) return fallback;
    return Math.min(max, Math.max(min, n));
  }

  /**
   * How the dots are drawn, from `#map`'s data attributes. Every attribute
   * is optional: a test fixture or another map root has none, and gets the
   * defaults. The server validates the values; this clamps them again so a
   * hand-edited attribute cannot break the tile.
   * @param {{sublevelDotFraction?: string, sublevelDotRadius?: string}|undefined} dataset
   * @returns {{fraction: number, radius: number}} `fraction` 0–1, `radius`
   *   in device pixels (CSS pixels × 2, for `pixelRatio: 2`).
   */
  function readSettings(dataset) {
    const ds = dataset || {};
    return {
      fraction: numberIn(ds.sublevelDotFraction, DEFAULT_FRACTION, 0, 1),
      radius: 2 * numberIn(ds.sublevelDotRadius, DEFAULT_RADIUS_CSS, 0.25, MAX_RADIUS / 2),
    };
  }

  self.pwaDotCore = Object.freeze({
    SIZE: SIZE,
    PERIOD: PERIOD,
    RADIUS: RADIUS,
    MAX_RADIUS: MAX_RADIUS,
    DEFAULT_FRACTION: DEFAULT_FRACTION,
    DEFAULT_RADIUS_CSS: DEFAULT_RADIUS_CSS,
    dotPixels: dotPixels,
    readSettings: readSettings,
    tilesSeamlessly: tilesSeamlessly,
  });
})();
