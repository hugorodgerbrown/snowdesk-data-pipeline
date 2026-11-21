/*
 * tests/js/test_contour_core.js — contour lines traced from the elevation
 * tiles past the Swiss border (SNOW-1533, static/js/contour_core.js).
 *
 * What is pinned:
 *   - the protocol's URL, the elevation tile a contour tile reads, the
 *     3×3 block, and the Alpine gate test;
 *   - Terrarium decoding, and the grid averaged down with transparent
 *     pixels left out;
 *   - marching squares on a slope (one open line per level), a ridge (two),
 *     a cone (one closed ring) and the flat (none), every line with the
 *     higher ground on the same side;
 *   - the interval: a z11 tile carries the 100 m lines only, z12 and z13
 *     every 20 m line;
 *   - two adjacent tiles' lines cross their shared edge at the same points,
 *     traced and after thinning;
 *   - contour_line features carry a whole-metre `ele` and class "land";
 *   - contour_line_pt points sit only on 100 m lines, LABEL_SPACING apart,
 *     none on a short line, with `ele`, class "land" and an upright
 *     `direction`.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/contour_core.js';

const core = window.pwaContourCore;

/** A grid from a function of (column, row). */
function grid(width, height, f) {
  const values = new Float32Array(width * height);
  for (let r = 0; r < height; r += 1) {
    for (let c = 0; c < width; c += 1) values[r * width + c] = f(c, r);
  }
  return { values, width, height };
}

/** Terrarium RGBA for a height, opaque. */
function encode(height) {
  const v = height + 32768;
  const r = Math.floor(v / 256);
  const g = Math.floor(v - r * 256);
  const b = Math.round((v - Math.floor(v)) * 256);
  return [r, g, b, 255];
}

/**
 * The 3×3 block of grids around a tile, `size` cells a side, from one
 * height function over the whole world's cells.
 */
function block(tile, size, f) {
  return core.neighbours(tile).map((t) => (t
    ? grid(size, size, (c, r) => f(t.x * size + c, t.y * size + r))
    : null));
}

/** Rolling ground, in metres, of a world cell. */
const rolling = (X, Y) => 1500 + 250 * Math.sin(X / 9) + 180 * Math.cos(Y / 7);

/** The signed area of a closed ring (positive clockwise on screen). */
function area(ring) {
  let sum = 0;
  for (let i = 1; i < ring.length; i += 1) {
    sum += ring[i - 1][0] * ring[i][1] - ring[i][0] * ring[i - 1][1];
  }
  return sum / 2;
}

describe('the tile', () => {
  it('reads dem-contours://{z}/{x}/{y}', () => {
    expect(core.PROTOCOL).toBe('dem-contours');
    expect(core.parseUrl('dem-contours://12/2130/1455')).toEqual({ z: 12, x: 2130, y: 1455 });
    expect(core.parseUrl('dem-contours://12/2130/1455?v=1')).toEqual({ z: 12, x: 2130, y: 1455 });
    expect(core.parseUrl('osmclip://12/2130/1455')).toBeNull();
    expect(core.parseUrl('')).toBeNull();
  });

  it('reads the same elevation tile up to z14, its z14 ancestor past it', () => {
    expect(core.demTile({ z: 12, x: 2130, y: 1455 })).toEqual({ tile: { z: 12, x: 2130, y: 1455 }, scale: 1, dx: 0, dy: 0 });
    expect(core.demTile({ z: 15, x: 17041, y: 11643 })).toEqual({ tile: { z: 14, x: 8520, y: 5821 }, scale: 2, dx: 1, dy: 1 });
  });

  it('names the 3×3 block from the north-west, wrapping east and west, none past the poles', () => {
    const block3 = core.neighbours({ z: 2, x: 0, y: 0 });
    expect(block3).toHaveLength(9);
    expect(block3.slice(0, 3)).toEqual([null, null, null]);
    expect(block3[3]).toEqual({ z: 2, x: 3, y: 0 });
    expect(block3[4]).toEqual({ z: 2, x: 0, y: 0 });
    expect(block3[8]).toEqual({ z: 2, x: 1, y: 1 });
  });

  it('tells a tile in the Alpine gate from one outside it', () => {
    const gate = [[5.0, 43.7], [16.6, 43.7], [16.6, 48.3], [5.0, 48.3], [5.0, 43.7]];
    // Over St Anton, and over the Pyrenees.
    expect(core.intersectsGate({ z: 12, x: 2165, y: 1435 }, gate)).toBe(true);
    expect(core.intersectsGate({ z: 12, x: 2048, y: 1500 }, gate)).toBe(false);
    expect(core.intersectsGate({ z: 12, x: 2165, y: 1435 }, [])).toBe(false);
  });

  it('traces a z11 tile at 100 m and deeper ones at 20 m', () => {
    expect(core.interval(11)).toBe(100);
    expect(core.interval(12)).toBe(20);
    expect(core.interval(13)).toBe(20);
    expect(core.interval(14)).toBe(20);
  });
});

describe('the heights', () => {
  it('decodes Terrarium', () => {
    expect(core.terrarium(128, 0, 0)).toBe(0);
    expect(core.terrarium(...encode(2345).slice(0, 3))).toBe(2345);
    expect(core.terrarium(...encode(812.5).slice(0, 3))).toBeCloseTo(812.5, 5);
  });

  it('averages a tile down to the grid, leaving out transparent pixels', () => {
    const size = 4;
    const rgba = new Uint8ClampedArray(size * size * 4);
    for (let r = 0; r < size; r += 1) {
      for (let c = 0; c < size; c += 1) rgba.set(encode(100 * (r * size + c)), (r * size + c) * 4);
    }
    // The bottom-right 2×2 block has no data.
    for (const [c, r] of [[2, 2], [3, 2], [2, 3], [3, 3]]) rgba[(r * size + c) * 4 + 3] = 0;
    // One transparent pixel in the top-left block is left out of its mean.
    rgba[3] = 0;
    const g = core.heights(rgba, size, 2);
    expect(g.width).toBe(2);
    expect(g.values[0]).toBeCloseTo((100 + 400 + 500) / 3, 3);
    expect(g.values[1]).toBeCloseTo((200 + 300 + 600 + 700) / 4, 3);
    expect(Number.isNaN(g.values[3])).toBe(true);
    // Full size when the tile is no larger than the grid.
    expect(core.heights(rgba, size).width).toBe(4);
  });

  it('stitches one cell from each neighbour around the tile, NaN where one is missing', () => {
    const size = 3;
    const grids = block({ z: 4, x: 5, y: 5 }, size, (X, Y) => X * 1000 + Y);
    grids[2] = null; // no north-east tile
    const s = core.stitch(grids, size);
    expect(s.width).toBe(5);
    const at = (c, r) => s.values[r * 5 + c];
    expect(at(1, 1)).toBe(15 * 1000 + 15); // the tile's first cell
    expect(at(0, 0)).toBe(14 * 1000 + 14); // the north-west's last
    expect(at(4, 2)).toBe(18 * 1000 + 16); // the east's first column
    expect(Number.isNaN(at(4, 0))).toBe(true);
  });
});

describe('marching squares', () => {
  it('traces one open line per level on a slope, higher ground on the same side', () => {
    const g = grid(6, 5, (c) => c * 10);
    const lines = core.isolines(g, [15, 25]);
    expect([...lines.keys()]).toEqual([15, 25]);
    for (const [level, paths] of lines) {
      expect(paths).toHaveLength(1);
      const [path] = paths;
      expect(path).toHaveLength(5);
      for (const [x] of path) expect(x).toBeCloseTo(level / 10, 9);
      const ys = path.map(([, y]) => y);
      // Both lines run the same way: the slope rises east, so the high
      // ground is on the same side of each.
      expect(ys[ys.length - 1] - ys[0]).toBe(lines.get(15)[0].at(-1)[1] - lines.get(15)[0][0][1]);
    }
  });

  it('traces two lines over a ridge, one closed ring round a cone, none on the flat', () => {
    const ridge = core.isolines(grid(11, 4, (c) => 100 - Math.abs(c - 5) * 10), [75]);
    expect(ridge.get(75)).toHaveLength(2);

    const cone = core.isolines(grid(9, 9, (c, r) => 100 - Math.hypot(c - 4, r - 4) * 10), [70, 80]);
    for (const level of [70, 80]) {
      const [ring, ...rest] = cone.get(level);
      expect(rest).toEqual([]);
      expect(ring[0]).toEqual(ring.at(-1));
    }
    // Wound the same way at both levels: the summit is on the same side.
    expect(Math.sign(area(cone.get(70)[0]))).toBe(Math.sign(area(cone.get(80)[0])));

    const flat = grid(5, 5, () => 50);
    expect(core.levelsFor(flat, 20)).toEqual([]);
    expect(core.isolines(flat, [40, 50, 60]).size).toBe(0);
  });

  it('splits a saddle by its centre\'s average, the high corners joined when it is high', () => {
    // Corners tl, tr / bl, br: 10, 0 / 0, 10. The centre (5) is on the
    // level, so counts as high: the two low corners are cut off.
    const falling = core.isolines({ values: Float32Array.from([10, 0, 0, 10]), width: 2, height: 2 }, [5]);
    expect(falling.get(5)).toEqual([
      [[1, 0.5], [0.5, 0]],
      [[0, 0.5], [0.5, 1]],
    ]);
    // The mirror: 0, 10 / 10, 0.
    const rising = core.isolines({ values: Float32Array.from([0, 10, 10, 0]), width: 2, height: 2 }, [5]);
    expect(rising.get(5)).toEqual([
      [[0.5, 0], [0, 0.5]],
      [[0.5, 1], [1, 0.5]],
    ]);
  });

  it('cuts off the high corners of a saddle whose centre is low', () => {
    const low = core.isolines({ values: Float32Array.from([10, 0, 0, 10]), width: 2, height: 2 }, [6]);
    expect(low.get(6)).toEqual([
      [[0, 0.4], [0.4, 0]],
      [[1, 0.6], [0.6, 1]],
    ]);
  });

  it('crosses no cell with a missing corner', () => {
    const g = grid(6, 3, (c) => (c >= 4 ? NaN : c * 10));
    const [path] = core.isolines(g, [25]).get(25);
    expect(path.every(([x]) => x === 2.5)).toBe(true);
    expect(core.isolines(g, [35]).size).toBe(0);
  });

  it('lists the levels a grid crosses, above 0 m', () => {
    expect(core.levelsFor(grid(3, 1, (c) => -30 + c * 40), 20)).toEqual([20, 40]);
    expect(core.levelsFor(grid(3, 1, (c) => 1010 + c * 100), 100)).toEqual([1100, 1200]);
  });
});

describe('a tile\'s layers', () => {
  const SIZE = 64;
  const tileAt = (z) => ({ z, x: 2 ** (z - 4) * 8, y: 2 ** (z - 4) * 5 });

  it('carries the 100 m lines only at z11, every 20 m line at z12 and z13', () => {
    for (const [z, step, any20] of [[11, 100, false], [12, 20, true], [13, 20, true]]) {
      const tile = tileAt(z);
      const out = core.layers(block(tile, SIZE, rolling), SIZE, tile);
      const eles = out.contour_line.features.map((f) => f.tags.ele);
      expect(eles.every((e) => e % step === 0)).toBe(true);
      expect(eles.some((e) => e % 100 !== 0)).toBe(any20);
      expect(eles.some((e) => e % 100 === 0)).toBe(true);
    }
  });

  it('gives every line a whole-metre ele and class "land", in whole tile units', () => {
    const tile = tileAt(12);
    const { contour_line: lines } = core.layers(block(tile, SIZE, rolling), SIZE, tile);
    expect(lines.extent).toBe(4096);
    for (const f of lines.features) {
      expect(f.type).toBe(2);
      expect(Number.isInteger(f.tags.ele)).toBe(true);
      expect(f.tags.class).toBe('land');
      for (const [x, y] of f.geometry[0]) {
        expect(Number.isInteger(x) && Number.isInteger(y)).toBe(true);
      }
    }
  });

  it('meets the next tile\'s lines where they cross the shared edge', () => {
    const size = 32;
    const west = { z: 12, x: 2160, y: 1440 };
    const east = { z: 12, x: 2161, y: 1440 };
    /** Every level's crossings of global column `edge`, from one tile's trace. */
    const crossings = (tile, edge) => {
      const traced = core.isolines(core.stitch(block(tile, size, rolling), size), [1400, 1500, 1600]);
      const out = [];
      for (const [level, paths] of traced) {
        for (const path of paths) {
          const pts = path.map(([c, r]) => [c - 0.5 + tile.x * size, r - 0.5]);
          for (let i = 1; i < pts.length; i += 1) {
            const [ax, ay] = pts[i - 1];
            const [bx, by] = pts[i];
            if ((ax - edge) * (bx - edge) < 0) out.push([level, ay + ((by - ay) * (edge - ax)) / (bx - ax)]);
          }
        }
      }
      return out.sort((p, q) => p[0] - q[0] || p[1] - q[1]);
    };
    const edge = east.x * size;
    const fromWest = crossings(west, edge);
    const fromEast = crossings(east, edge);
    expect(fromWest.length).toBeGreaterThan(0);
    expect(fromEast).toHaveLength(fromWest.length);
    fromWest.forEach(([level, y], i) => {
      expect(fromEast[i][0]).toBe(level);
      expect(fromEast[i][1]).toBeCloseTo(y, 6);
    });

    // And the encoded lines reach half a cell past the edge on both sides.
    const unitHalf = 4096 / size / 2;
    const westLines = core.layers(block(west, size, rolling), size, west).contour_line.features;
    const eastLines = core.layers(block(east, size, rolling), size, east).contour_line.features;
    expect(westLines.some((f) => f.geometry[0].some(([x]) => x === 4096 + unitHalf))).toBe(true);
    expect(eastLines.some((f) => f.geometry[0].some(([x]) => x === -unitHalf))).toBe(true);
  });

  it('keeps the thinned lines meeting at the shared edge (Codex, PR #1657)', () => {
    // Two adjacent z14 tiles on 256-cell grids: thinned on its own, each
    // tile moved the 1420 m line's crossing differently (y 211.2 against 232).
    const size = 256;
    const west = { z: 14, x: 8640, y: 5760 };
    const east = { z: 14, x: 8641, y: 5760 };
    /** Where each line passes x = edge, by ele: on a vertex or between two. */
    const crossings = (features, edge) => {
      const out = new Map();
      for (const f of features) {
        const pts = f.geometry[0];
        const ys = [];
        pts.forEach(([x, y], i) => {
          if (x === edge) ys.push(y);
          if (i > 0) {
            const [ax, ay] = pts[i - 1];
            if ((ax - edge) * (x - edge) < 0) ys.push(ay + ((y - ay) * (edge - ax)) / (x - ax));
          }
        });
        if (!out.has(f.tags.ele)) out.set(f.tags.ele, []);
        out.get(f.tags.ele).push(...ys);
      }
      for (const ys of out.values()) ys.sort((a, b) => a - b);
      return out;
    };
    const fromWest = crossings(core.layers(block(west, size, rolling), size, west).contour_line.features, 4096);
    const fromEast = crossings(core.layers(block(east, size, rolling), size, east).contour_line.features, 0);
    expect(fromWest.get(1420).length).toBeGreaterThan(0);
    expect([...fromEast.keys()].sort()).toEqual([...fromWest.keys()].sort());
    for (const [ele, ys] of fromWest) {
      const other = fromEast.get(ele);
      expect(other).toHaveLength(ys.length);
      ys.forEach((y, i) => expect(Math.abs(other[i] - y)).toBeLessThanOrEqual(1));
    }
  });

  it('still traces the centre with a neighbour missing, stopping at its last cell', () => {
    const tile = tileAt(12);
    const grids = block(tile, SIZE, rolling);
    grids[5] = null; // no east tile
    const { contour_line: lines } = core.layers(grids, SIZE, tile);
    expect(lines.features.length).toBeGreaterThan(0);
    const maxX = Math.max(...lines.features.flatMap((f) => f.geometry[0].map(([x]) => x)));
    expect(maxX).toBe(4096 - 4096 / SIZE / 2);
  });

  it('labels only the 100 m lines, with ele, class and an upright direction', () => {
    const tile = tileAt(13);
    const out = core.layers(block(tile, SIZE, rolling), SIZE, tile);
    const points = out.contour_line_pt.features;
    expect(points.length).toBeGreaterThan(0);
    for (const p of points) {
      expect(p.type).toBe(1);
      expect(p.tags.ele % 100).toBe(0);
      expect(p.tags.class).toBe('land');
      expect(p.tags.direction).toBeGreaterThanOrEqual(-90);
      expect(p.tags.direction).toBeLessThanOrEqual(90);
      const [[x, y]] = p.geometry;
      expect(x >= 0 && x < 4096 && y >= 0 && y < 4096).toBe(true);
    }
  });
});

describe('the labels', () => {
  // 512-px tile pixels are 8 tile units each.
  const px = (n) => n * 8;

  it('spaces them LABEL_SPACING apart along the line, centred', () => {
    expect(core.LABEL_SPACING).toBe(256);
    const line = [[px(10), px(100)], [px(10 + 600), px(100)]];
    const points = core.labels(line, 1500);
    expect(points.map((p) => p.geometry[0])).toEqual([
      [px(10 + 172), px(100)],
      [px(10 + 428), px(100)],
    ]);
    expect(points[0].tags).toEqual({ ele: 1500, class: 'land', direction: 0 });
  });

  it('puts one on a line just long enough, none on a shorter one', () => {
    expect(core.LABEL_MIN_LENGTH).toBe(96);
    expect(core.labels([[0, px(50)], [px(100), px(50)]], 1200)).toHaveLength(1);
    expect(core.labels([[0, px(50)], [px(90), px(50)]], 1200)).toEqual([]);
  });

  it('keeps the text upright whichever way the line runs', () => {
    const [westward] = core.labels([[px(300), px(50)], [px(100), px(50)]], 1200);
    expect(westward.tags.direction).toBe(0);
    const [down] = core.labels([[px(100), px(10)], [px(100), px(310)]], 1200);
    expect(down.tags.direction).toBe(90);
    const [upLeft] = core.labels([[px(300), px(300)], [px(100), px(100)]], 1200);
    expect(upLeft.tags.direction).toBe(45);
  });

  it('drops a label that falls outside the tile', () => {
    expect(core.labels([[-px(300), px(50)], [-px(100), px(50)]], 1200)).toEqual([]);
  });
});
