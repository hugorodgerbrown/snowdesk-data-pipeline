/*
 * tests/js/test_terrain_sync_core.js — how the bulletin sets the steep
 * terrain filter (static/js/terrain_sync_core.js, SNOW-1749).
 *
 * Pinned, because each is a way this could mislead:
 *   - a bulletin's aspect and height stay the pair it wrote;
 *   - ground with no answer is hatched, never blank;
 *   - while the day loads there is no hatch either.
 */

import { beforeAll, describe, expect, it } from 'vitest';

const N = 0;
const S = 4;
const ALL = 255;
const steep = { kind: 'data', height: 2500, octant: N, band: 7 };
const cell = (over) => ({ ...steep, ...over });
const rule = (over) => ({
  rating: 3, mask: ALL, lower: -Infinity, upper: Infinity, decided: true, ...over,
});

let core;
let palette;
let slope;

beforeAll(async () => {
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/terrain_coverage.js');
  await import('../../static/js/terrain_filter_core.js');
  await import('../../static/js/slabs_core.js');
  await import('../../static/js/bulletin_terrain_core.js');
  await import('../../static/js/terrain_sync_core.js');
  core = self.pwaTerrainSyncCore;
  palette = self.pwaTerrainFilterCore.PALETTE_INDEX;
  slope = self.pwaTerrainFilterCore.SLOPE_PALETTE_INDEX;
});

describe('a region by its own bulletin', () => {
  it('keeps each rule its own pair of aspect and height', () => {
    const classify = core.regionClassifier([
      rule({ mask: 1 << N, lower: 2400 }),
      rule({ mask: 1 << S, upper: 2000 }),
    ], 'match');
    expect(classify(cell({ octant: N, height: 2500 }))).toBe(palette.MATCH);
    expect(classify(cell({ octant: S, height: 1900 }))).toBe(palette.MATCH);
    expect(classify(cell({ octant: N, height: 1900 }))).toBe(palette.NONE);
    expect(classify(cell({ octant: S, height: 2500 }))).toBe(palette.NONE);
  });

  it('reads a bulletin with no aspects as every aspect', () => {
    const rules = self.pwaBulletinTerrainCore.normaliseRules(
      [{ rating: 2, aspects: [], lower: 2000, upper: null, decided: true }],
    );
    const classify = core.regionClassifier(rules, 'match');
    for (let octant = 0; octant < 8; octant += 1) {
      expect(classify(cell({ octant }))).toBe(palette.MATCH);
    }
    expect(classify(cell({ height: 1999 }))).toBe(palette.NONE);
  });

  it('matches only ground of 30° and over, and never level ground', () => {
    const classify = core.regionClassifier([rule()], 'match');
    expect(classify(cell({ band: 5 }))).toBe(palette.NONE);
    expect(classify(cell({ band: 6 }))).toBe(palette.MATCH);
    expect(classify(cell({ kind: 'level' }))).toBe(palette.NONE);
  });

  it('hatches ground only an undecided rule takes in, unless a decided one does', () => {
    const vague = rule({ decided: false });
    const high = rule({ lower: 2400 });
    const classify = core.regionClassifier([vague, high], 'match');
    expect(classify(cell({ height: 2500 }))).toBe(palette.MATCH);
    expect(classify(cell({ height: 2300 }))).toBe(palette.NODATA);
    expect(classify(cell({ height: 2300, band: 3 }))).toBe(palette.NONE);
  });

  it('leaves ground clear where the bulletin names none, and hatches missing terrain', () => {
    const classify = core.regionClassifier([], 'match');
    expect(classify(steep)).toBe(palette.NONE);
    expect(classify(cell({ kind: 'nodata' }))).toBe(palette.NODATA);
  });

  it('paints the reader’s own colours: a class a slope in By slope', () => {
    const classify = core.regionClassifier([rule({ lower: 2400 })], 'slope');
    expect(classify(cell({ band: 6 }))).toBe(slope.FIRST_CLASS);
    expect(classify(cell({ band: 7 }))).toBe(slope.FIRST_CLASS + 1);
    expect(classify(cell({ height: 2000 }))).toBe(slope.NONE);
    expect(classify(cell({ kind: 'nodata' }))).toBe(slope.NODATA);
  });
});

describe('a tile', () => {
  it('asks each pixel’s own region, and hatches steep ground in none', () => {
    const index = new Uint8Array(256 * 256);
    index[0] = 1;
    index[1] = 2;
    const classify = core.tileClassifier([
      core.regionClassifier([rule()], 'match'),
      core.regionClassifier([], 'match'),
    ], index, 'match');
    expect(classify(steep, 0, 0)).toBe(palette.MATCH);
    expect(classify(steep, 1, 0)).toBe(palette.NONE);
    expect(classify(steep, 2, 0)).toBe(palette.NODATA);
    expect(classify(cell({ band: 2 }), 2, 0)).toBe(palette.NONE);
  });

  it('hatches all its steep ground with no bulletin at all', () => {
    expect(core.tileClassifier([], null, 'match')(steep, 9, 9)).toBe(palette.NODATA);
    expect(core.tileClassifier([], null, 'slope')(steep, 9, 9)).toBe(slope.NODATA);
  });

  it('paints nothing while the day loads', () => {
    expect(core.emptyClassifier()(steep)).toBe(palette.NONE);
    expect(core.emptyClassifier()(cell({ kind: 'nodata' }))).toBe(palette.NONE);
  });
});

describe('the region in the middle of the map', () => {
  const square = (id, west, south) => ({
    id,
    bbox: [west, south, west + 1, south + 1],
    rings: [[[west, south], [west + 1, south], [west + 1, south + 1], [west, south + 1], [west, south]]],
  });

  it('is the one that holds the point, holes left out', () => {
    const a = square('a', 7, 46);
    a.rings.push([[7.4, 46.4], [7.6, 46.4], [7.6, 46.6], [7.4, 46.6], [7.4, 46.4]]);
    const regions = [a, square('b', 8, 46)];
    expect(core.regionAt(regions, 7.2, 46.2).id).toBe('a');
    expect(core.regionAt(regions, 8.5, 46.5).id).toBe('b');
    expect(core.regionAt(regions, 7.5, 46.5)).toBeNull();
    expect(core.regionAt(regions, 9.5, 46.5)).toBeNull();
  });
});

describe('the tiles’ address', () => {
  it('differs by day, state and colour', () => {
    const hashes = [
      core.syncHash('ready', { hash: 'd1' }, 'match'),
      core.syncHash('ready', { hash: 'd2' }, 'match'),
      core.syncHash('ready', { hash: 'd1' }, 'slope'),
      core.syncHash('loading', null, 'match'),
      core.syncHash('failed', null, 'match'),
    ];
    expect(new Set(hashes).size).toBe(hashes.length);
  });
});
