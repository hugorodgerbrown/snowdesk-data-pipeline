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
 * Exports (frozen `self.pwaDotCore`):
 *
 *   SIZE / PERIOD / RADIUS
 *   dotPixels(r, g, b)   — a MapLibre StyleImage: {width, height, data}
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

  /** Dot radius in device pixels: 1.5 CSS pixels at `pixelRatio: 2`. */
  const RADIUS = 3;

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
   * @returns {boolean}
   */
  function inDot(x, y) {
    const cx = (x % PERIOD) + 0.5;
    const cy = (y % PERIOD) + 0.5;
    const near = PERIOD / 4;
    const far = (3 * PERIOD) / 4;
    const r2 = RADIUS * RADIUS;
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
   * @returns {{width: number, height: number, data: Uint8ClampedArray}}
   *   A MapLibre StyleImage.
   */
  function dotPixels(r, g, b) {
    const data = new Uint8ClampedArray(SIZE * SIZE * 4);
    for (let y = 0; y < SIZE; y += 1) {
      for (let x = 0; x < SIZE; x += 1) {
        const i = (y * SIZE + x) * 4;
        data[i] = r;
        data[i + 1] = g;
        data[i + 2] = b;
        data[i + 3] = inDot(x, y) ? 255 : 0;
      }
    }
    return { width: SIZE, height: SIZE, data: data };
  }

  self.pwaDotCore = Object.freeze({
    SIZE: SIZE,
    PERIOD: PERIOD,
    RADIUS: RADIUS,
    dotPixels: dotPixels,
    tilesSeamlessly: tilesSeamlessly,
  });
})();
