/*
 * tests/js/test_osm_clip_core.js — OSM features clipped to outside the
 * swisstopo extent (SNOW-1460, static/js/osm_clip_core.js).
 *
 * What is pinned:
 *   - the tile: wholly inside the extent, wholly outside, or on its border,
 *     against the real extent (static/js/swisstopo_extent.js);
 *   - a polygon straddling the border keeps only its outside part, and its
 *     holes;
 *   - a line crossing from outside in keeps only the outside piece, likewise
 *     inside-out; a line crossing twice becomes two pieces; a line wholly
 *     inside is dropped;
 *   - points inside are dropped;
 *   - clipLayers: an inside tile has no layers, an outside one is passed
 *     through as it was.
 *   - SNOW-1712, the edge index: inLocal answers as pointInPolygons does;
 *     cutLine gives the pieces a cut against every edge gives; a polygon
 *     with no extent edge near it is kept or dropped whole, and one across
 *     the border keeps the area of a difference with the whole extent;
 *     clipToBox; and a border tile of long lines and many polygons clips
 *     in well under the seconds it took before.
 *
 * The geometry tests use a hand-made extent in tile coordinates, so each
 * expected answer can be read off the numbers.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/vector_tile_kit.min.js';
import '../../static/js/swisstopo_extent.js';
import '../../static/js/osm_clip_core.js';

const core = window.pwaOsmClipCore;
const clipping = window.VectorTileKit.polygonClipping;
const { EXTENT } = window.pwaSwisstopoExtent;

/** The tile at zoom z holding a point. */
function tileAt(lng, lat, z) {
  const n = 2 ** z;
  const sin = Math.sin((lat * Math.PI) / 180);
  return {
    z,
    x: Math.floor(((lng + 180) / 360) * n),
    y: Math.floor((0.5 - Math.log((1 + sin) / (1 - sin)) / (4 * Math.PI)) * n),
  };
}

/** A closed rectangle ring, wound as a vector tile's exterior. */
function rect(x0, y0, x1, y1) {
  return [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]];
}

/** The signed area (surveyor's formula), positive for an exterior. */
function area(ring) {
  let sum = 0;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i, i += 1) {
    sum += ring[j][0] * ring[i][1] - ring[i][0] * ring[j][1];
  }
  return sum / 2;
}

// The extent is the tile's left half: x 0..2048.
const LEFT_HALF = [[rect(-2048, -2048, 2048, 6144)]];
// The extent is a band down the middle: x 1500..2500.
const BAND = [[rect(1500, -2048, 2500, 6144)]];

describe('parseUrl and tileUrl', () => {
  it('read and write a tile', () => {
    expect(core.parseUrl('osmclip://12/2130/1455')).toEqual({ z: 12, x: 2130, y: 1455 });
    expect(core.parseUrl('https://example.test/1/2/3')).toBeNull();
    expect(core.tileUrl('https://t.example/{z}/{x}/{y}.pbf', { z: 1, x: 2, y: 3 }))
      .toBe('https://t.example/1/2/3.pbf');
  });
});

describe('classifyTile, against the swisstopo extent', () => {
  it.each([
    ['Interlaken', [7.86, 46.68], 12],
    ['Bern', [7.45, 46.95], 11],
  ])('a tile over %s is inside', (_place, [lng, lat], z) => {
    expect(core.classifyTile(EXTENT, tileAt(lng, lat, z), 4096, clipping)).toBe(core.INSIDE);
  });

  it.each([
    ['Innsbruck', [11.39, 47.27], 12],
    ['Grenoble', [5.72, 45.19], 10],
  ])('a tile over %s is outside', (_place, [lng, lat], z) => {
    expect(core.classifyTile(EXTENT, tileAt(lng, lat, z), 4096, clipping)).toBe(core.OUTSIDE);
  });

  it.each([
    ['Basel', [7.59, 47.56], 12],
    ['the Swiss Alps from far out', [8.2, 46.8], 6],
  ])('a tile over %s is on the border', (_place, [lng, lat], z) => {
    expect(core.classifyTile(EXTENT, tileAt(lng, lat, z), 4096, clipping)).toBe(core.BORDER);
  });
});

describe('clipPolygon', () => {
  it('keeps only the outside part of a polygon across the border, and its hole', () => {
    const outer = rect(1024, 1024, 3072, 3072);
    const outsideHole = rect(2304, 1536, 2816, 2560).reverse();
    const insideHole = rect(1280, 1536, 1792, 2560).reverse();
    const rings = core.clipPolygon([outer, outsideHole, insideHole], LEFT_HALF, clipping);
    expect(rings).toHaveLength(2);
    const [exterior, hole] = rings;
    expect(area(exterior)).toBeGreaterThan(0);
    expect(area(hole)).toBeLessThan(0);
    const xs = exterior.map(([x]) => x);
    expect(Math.min(...xs)).toBe(2048);
    expect(Math.max(...xs)).toBe(3072);
    expect(Math.abs(area(exterior))).toBe(1024 * 2048);
    expect(Math.abs(area(hole))).toBe(512 * 1024);
  });

  it('drops a polygon wholly inside, and keeps one wholly outside', () => {
    expect(core.clipPolygon([rect(100, 100, 900, 900)], LEFT_HALF, clipping)).toEqual([]);
    const kept = core.clipPolygon([rect(3000, 100, 3900, 900)], LEFT_HALF, clipping);
    expect(kept).toHaveLength(1);
    expect(Math.abs(area(kept[0]))).toBe(900 * 800);
  });
});

describe('cutLine', () => {
  it('keeps the outside piece of a line crossing from outside in', () => {
    expect(core.cutLine([[3000, 100], [1000, 100]], LEFT_HALF)).toEqual([[[3000, 100], [2048, 100]]]);
  });

  it('keeps the outside piece of a line crossing from inside out', () => {
    expect(core.cutLine([[1000, 100], [3000, 100]], LEFT_HALF)).toEqual([[[2048, 100], [3000, 100]]]);
  });

  it('makes two pieces of a line crossing twice', () => {
    expect(core.cutLine([[1000, 2000], [2000, 2000], [3000, 2000]], BAND)).toEqual([
      [[1000, 2000], [1500, 2000]],
      [[2500, 2000], [3000, 2000]],
    ]);
  });

  it('drops a line wholly inside', () => {
    expect(core.cutLine([[100, 100], [900, 900]], LEFT_HALF)).toEqual([]);
  });

  it('keeps a line wholly outside as it is', () => {
    expect(core.cutLine([[3000, 100], [3500, 900], [3900, 100]], LEFT_HALF))
      .toEqual([[[3000, 100], [3500, 900], [3900, 100]]]);
  });
});

describe('clipFeature', () => {
  it('drops the points inside and keeps the rest', () => {
    const feature = { type: 1, geometry: [[[100, 100]], [[3000, 100]]], tags: { name: 'x' } };
    expect(core.clipFeature(feature, LEFT_HALF, clipping)).toEqual({
      type: 1, geometry: [[3000, 100]], tags: { name: 'x' },
    });
  });

  it('is null when nothing is outside', () => {
    expect(core.clipFeature({ type: 1, geometry: [[[100, 100]]] }, LEFT_HALF, clipping)).toBeNull();
    expect(core.clipFeature({ type: 2, geometry: [[[100, 100], [200, 200]]] }, LEFT_HALF, clipping)).toBeNull();
  });
});

describe('clipLayers', () => {
  const layers = {
    water: { extent: 4096, features: [{ type: 3, geometry: [rect(100, 100, 900, 900)], tags: {} }] },
  };

  it('answers an inside tile with no layers', () => {
    const result = core.clipLayers(layers, EXTENT, tileAt(7.86, 46.68, 12), clipping);
    expect(result).toEqual({ status: core.INSIDE, layers: {} });
  });

  it('passes an outside tile through as it was', () => {
    const result = core.clipLayers(layers, EXTENT, tileAt(11.39, 47.27, 12), clipping);
    expect(result.status).toBe(core.OUTSIDE);
    expect(result.layers).toBe(layers);
  });

  it('clips each layer of a border tile, and drops a layer left empty', () => {
    // A synthetic extent: the western hemisphere, so tile 1/0/0 is inside
    // and tile 0/0/0 has its left half inside.
    const west = [[[[-180, -85.06], [0, -85.06], [0, 85.06], [-180, 85.06], [-180, -85.06]]]];
    const tile = { z: 0, x: 0, y: 0 };
    const mixed = {
      water: { extent: 4096, features: [{ type: 3, geometry: [rect(1024, 1024, 3072, 3072)], tags: {} }] },
      place: { extent: 4096, features: [{ type: 1, geometry: [[[100, 100]]], tags: {} }] },
    };
    const result = core.clipLayers(mixed, west, tile, clipping);
    expect(result.status).toBe(core.BORDER);
    expect(Object.keys(result.layers)).toEqual(['water']);
    const [ring] = result.layers.water.features[0].geometry;
    expect(Math.min(...ring.map(([x]) => x))).toBe(2048);
  });
});

// SNOW-1712: the edge index gives the plain tests' answers, fast.

/** The real extent in a border tile's coordinates (Valais / Aosta, z8). */
const BORDER_TILE = tileAt(7.03, 45.95, 8);
const LOCAL = core.localExtent(EXTENT, BORDER_TILE, 4096, clipping);

/** cutLine's answer when every segment is tested against every edge. */
function cutLinePlain(line, local) {
  const edges = [];
  for (const polygon of local) {
    for (const ring of polygon) {
      for (let i = 1; i < ring.length; i += 1) edges.push([ring[i - 1], ring[i]]);
    }
  }
  const crossing = (a, b, c, d) => {
    const rx = b[0] - a[0]; const ry = b[1] - a[1];
    const sx = d[0] - c[0]; const sy = d[1] - c[1];
    const denom = rx * sy - ry * sx;
    if (!denom) return null;
    const qx = c[0] - a[0]; const qy = c[1] - a[1];
    const t = (qx * sy - qy * sx) / denom; const u = (qx * ry - qy * rx) / denom;
    return t <= 0 || t >= 1 || u < 0 || u > 1 ? null : t;
  };
  const round = (points) => {
    const out = [];
    for (const [px, py] of points) {
      const p = [Math.round(px), Math.round(py)];
      const last = out[out.length - 1];
      if (!last || last[0] !== p[0] || last[1] !== p[1]) out.push(p);
    }
    return out;
  };
  const pieces = [];
  let current = null;
  for (let i = 1; i < line.length; i += 1) {
    const a = line[i - 1]; const b = line[i];
    const cuts = [0, 1];
    for (const [c, d] of edges) { const t = crossing(a, b, c, d); if (t !== null) cuts.push(t); }
    cuts.sort((p, q) => p - q);
    for (let k = 1; k < cuts.length; k += 1) {
      const t0 = cuts[k - 1]; const t1 = cuts[k];
      if (t1 - t0 <= 1e-12) continue;
      const at = (t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (core.pointInPolygons(local, at((t0 + t1) / 2))) { if (current) pieces.push(current); current = null; continue; }
      if (!current) current = [at(t0)];
      current.push(at(t1));
    }
  }
  if (current) pieces.push(current);
  return pieces.map(round).filter((piece) => piece.length >= 2);
}

/** A seeded pseudo-random number in 0..1 (mulberry32). */
function random(seed) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

describe('inLocal', () => {
  it('answers as pointInPolygons does over a border tile of the real extent', () => {
    expect(LOCAL.length).toBeGreaterThan(0);
    for (let y = -2000; y <= 6000; y += 97) {
      for (let x = -2000; x <= 6000; x += 97) {
        expect(core.inLocal(LOCAL, [x, y])).toBe(core.pointInPolygons(LOCAL, [x, y]));
      }
    }
  });

  it('counts a hole as outside, and nothing is inside an empty extent', () => {
    const holed = [[rect(0, 0, 4096, 4096), rect(1000, 1000, 2000, 2000).reverse()]];
    expect(core.inLocal(holed, [500, 500])).toBe(true);
    expect(core.inLocal(holed, [1500, 1500])).toBe(false);
    expect(core.inLocal(holed, [5000, 500])).toBe(false);
    expect(core.inLocal([], [500, 500])).toBe(false);
  });
});

describe('cutLine with the edge index', () => {
  it('cuts long lines across the real border into the pieces a cut against every edge gives', () => {
    const next = random(1712);
    for (let n = 0; n < 40; n += 1) {
      const line = [];
      for (let i = 0; i < 30; i += 1) line.push([next() * 8000 - 2000, next() * 8000 - 2000]);
      expect(core.cutLine(line, LOCAL)).toEqual(cutLinePlain(line, LOCAL));
    }
  });

  it('keeps a line far from the extent whole', () => {
    const far = [[50000, 50000], [52000, 51000], [53000, 50000]];
    expect(core.cutLine(far, LOCAL)).toEqual([far]);
  });
});

describe('clipPolygon with the edge index', () => {
  it('drops a polygon inside the extent with no edge near it', () => {
    // A small square deep inside the hand-made left half.
    expect(core.clipPolygon([rect(-1500, 100, -1400, 200)], LEFT_HALF, clipping)).toEqual([]);
  });

  it('keeps a polygon near the extent but outside it whole', () => {
    const kept = core.clipPolygon([rect(2100, 100, 2200, 200)], LEFT_HALF, clipping);
    expect(kept).toHaveLength(1);
    expect(Math.abs(area(kept[0]))).toBe(100 * 100);
  });

  it('gives the same shape as a difference with the whole real extent, holes included', () => {
    // Canonical comparison: the symmetric difference of the two answers
    // has no area, so the cut line and the holes match, not only the sums.
    const next = random(1460);
    const shapeArea = (multi) => multi.reduce(
      (s, polygon) => s + polygon.reduce((t, r, i) => t + (i ? -1 : 1) * Math.abs(area(r)), 0),
      0,
    );
    for (let n = 0; n < 20; n += 1) {
      const x = Math.round(next() * 6000 - 1000);
      const y = Math.round(next() * 6000 - 1000);
      const w = Math.round(200 + next() * 1500);
      const h = Math.round(200 + next() * 1500);
      const outer = rect(x, y, x + w, y + h);
      const hole = rect(x + Math.round(w / 4), y + Math.round(h / 4), x + Math.round(w / 2), y + Math.round(h / 2)).reverse();
      const fast = core.clipPolygon([outer, hole], LOCAL, clipping);
      const plain = clipping.difference(core.classifyRings([outer, hole]), LOCAL);
      const fastMulti = core.classifyRings(fast);
      const xor = fastMulti.length || plain.length ? clipping.xor(fastMulti.length ? fastMulti : [], plain) : [];
      // Rounding to whole tile units moves an edge by at most half a unit.
      const perimeter = 2 * (w + h) + (w + h);
      expect(shapeArea(xor)).toBeLessThanOrEqual(perimeter);
    }
  });

  it('keeps the area a difference with the whole real extent keeps', () => {
    const next = random(42);
    for (let n = 0; n < 20; n += 1) {
      const x = next() * 6000 - 1000; const y = next() * 6000 - 1000;
      const w = 50 + next() * 1500; const h = 50 + next() * 1500;
      const ring = rect(Math.round(x), Math.round(y), Math.round(x + w), Math.round(y + h));
      const fast = core.clipPolygon([ring], LOCAL, clipping);
      const plain = clipping.difference([[ring]], LOCAL);
      const sum = (rings) => rings.reduce((s, r) => s + area(r), 0);
      const plainArea = plain.reduce((s, polygon) => s + polygon.reduce((t, r, i) => t + (i ? -1 : 1) * Math.abs(area(r)), 0), 0);
      expect(Math.abs(sum(fast) - plainArea)).toBeLessThan(Math.max(4, plainArea * 1e-3));
    }
  });
});

describe('clipToBox', () => {
  it('cuts an extent to a box one unit wider', () => {
    const cut = core.clipToBox(LEFT_HALF, [1000, 1000, 3000, 3000]);
    expect(cut).toHaveLength(1);
    const xs = cut[0][0].map(([x]) => x);
    const ys = cut[0][0].map(([, y]) => y);
    expect([Math.min(...xs), Math.max(...xs)]).toEqual([999, 2048]);
    expect([Math.min(...ys), Math.max(...ys)]).toEqual([999, 3001]);
  });

  it('gives the box when the box is wholly inside, and nothing when wholly outside', () => {
    const inside = core.clipToBox(LEFT_HALF, [100, 100, 200, 200]);
    expect(Math.abs(area(inside[0][0]))).toBe(102 * 102);
    expect(core.clipToBox(LEFT_HALF, [3000, 100, 3100, 200])).toEqual([]);
  });
});

describe('clipLayers speed (SNOW-1712)', () => {
  it('clips a z5 border tile of long lines and many polygons in seconds less than before', () => {
    // The whole extent sits in one z5 tile, as on the map's opening view.
    const tile = tileAt(8.2, 46.8, 5);
    const local = core.localExtent(EXTENT, tile, 4096, clipping);
    const [[x0, y0], [x1, y1]] = [
      [Math.min(...local[0][0].map(([x]) => x)), Math.min(...local[0][0].map(([, y]) => y))],
      [Math.max(...local[0][0].map(([x]) => x)), Math.max(...local[0][0].map(([, y]) => y))],
    ];
    const next = random(7);
    const near = () => [Math.round(x0 - 50 + next() * (x1 - x0 + 100)), Math.round(y0 - 50 + next() * (y1 - y0 + 100))];
    const lines = [];
    for (let n = 0; n < 10; n += 1) {
      const geometry = [[]];
      for (let i = 0; i < 1000; i += 1) geometry[0].push(near());
      lines.push({ type: 2, geometry, tags: {} });
    }
    const polygons = [];
    for (let n = 0; n < 1000; n += 1) {
      const [x, y] = near();
      polygons.push({ type: 3, geometry: [rect(x, y, x + 8, y + 8)], tags: {} });
    }
    const layers = {
      transportation: { extent: 4096, features: lines },
      landcover: { extent: 4096, features: polygons },
    };
    const started = performance.now();
    const result = core.clipLayers(layers, EXTENT, tile, clipping);
    expect(result.status).toBe(core.BORDER);
    // Before SNOW-1712 this took about 7 s on a desktop; now about 0.5 s.
    expect(performance.now() - started).toBeLessThan(2500);
  });
});
