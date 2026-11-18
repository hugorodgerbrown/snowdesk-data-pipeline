/*
 * tests/js/test_dot_core.js — the sub-level dot tile (SNOW-1529).
 *
 * MapLibre repeats the image across every region rated "-" or "+", so a dot
 * that crosses the tile edge shows as a grid of half-dots ruled over the
 * map. The tests assert that property, then the arithmetic that keeps the
 * mark readable over the flat fill: binary alpha, two dots a cell on a
 * diagonal, and coverage low enough that the level's own colour still reads.
 */

import { beforeAll, describe, expect, it } from 'vitest';

let core;

/** The alpha channel of the pixel at (x, y). */
function alphaAt(image, x, y) {
  return image.data[(y * image.width + x) * 4 + 3];
}

beforeAll(async () => {
  await import('../../static/js/dot_core.js');
  core = globalThis.pwaDotCore;
});

describe('dotPixels', () => {
  it('returns a square MapLibre StyleImage of the declared size', () => {
    const image = core.dotPixels(1, 2, 3);

    expect(image.width).toBe(core.SIZE);
    expect(image.height).toBe(core.SIZE);
    expect(image.data).toBeInstanceOf(Uint8ClampedArray);
    expect(image.data.length).toBe(core.SIZE * core.SIZE * 4);
  });

  it('carries the caller\'s colour in every pixel, transparent ones included', () => {
    const image = core.dotPixels(10, 20, 30);

    for (let i = 0; i < image.data.length; i += 4) {
      expect([image.data[i], image.data[i + 1], image.data[i + 2]]).toEqual([10, 20, 30]);
    }
  });

  it('draws opaque dots on a transparent ground — binary alpha', () => {
    const image = core.dotPixels(0, 0, 0);

    for (let i = 3; i < image.data.length; i += 4) {
      expect([0, 255]).toContain(image.data[i]);
    }
  });

  it('puts a dot a quarter period in from opposite corners of each cell', () => {
    const image = core.dotPixels(0, 0, 0);
    const near = core.PERIOD / 4;
    const far = (3 * core.PERIOD) / 4;

    expect(alphaAt(image, near, near)).toBe(255);
    expect(alphaAt(image, far, far)).toBe(255);
    // The other diagonal is ground: the lattice is offset, not a grid.
    expect(alphaAt(image, near, far)).toBe(0);
    expect(alphaAt(image, far, near)).toBe(0);
  });

  it('leaves most of the area showing the level colour underneath', () => {
    const image = core.dotPixels(0, 0, 0);

    let opaque = 0;
    for (let i = 3; i < image.data.length; i += 4) {
      if (image.data[i] === 255) opaque += 1;
    }
    const covered = opaque / (image.width * image.height);

    expect(covered).toBeGreaterThan(0);
    expect(covered).toBeLessThanOrEqual(0.25);
  });

  it('keeps every dot clear of the tile edge, so the repeat has no seam', () => {
    const image = core.dotPixels(0, 0, 0);
    const last = core.SIZE - 1;

    for (let i = 0; i < core.SIZE; i += 1) {
      expect(alphaAt(image, i, 0)).toBe(0);
      expect(alphaAt(image, i, last)).toBe(0);
      expect(alphaAt(image, 0, i)).toBe(0);
      expect(alphaAt(image, last, i)).toBe(0);
    }
  });
});

describe('tilesSeamlessly', () => {
  it('holds for the shipped constants', () => {
    expect(core.tilesSeamlessly(core.SIZE, core.PERIOD)).toBe(true);
    // A dot under a quarter period never reaches its cell's edge.
    expect(core.RADIUS).toBeLessThan(core.PERIOD / 4);
  });

  it('fails a period that does not divide the edge', () => {
    expect(core.tilesSeamlessly(16, 6)).toBe(false);
  });

  it('fails a period of zero rather than dividing by it', () => {
    expect(core.tilesSeamlessly(16, 0)).toBe(false);
  });
});
