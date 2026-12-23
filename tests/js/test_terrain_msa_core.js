/*
 * tests/js/test_terrain_msa_core.js — the "steepest ground within 40 m"
 * tiles on the device (SNOW-1728).
 *
 * tests/track/test_terrain_msa.py holds the server's twin to the same
 * tests/fixtures/terrain_msa/cases.json, and checks each case's grey against
 * the published tile beside it.
 */

import { readFileSync } from 'node:fs';
import { beforeAll, describe, expect, it } from 'vitest';

/** @type {any} */
let msa;
/** @type {any} */
let slabs;
const FIXTURE = JSON.parse(readFileSync('tests/fixtures/terrain_msa/cases.json', 'utf8'));

beforeAll(async () => {
  await import('../../static/js/terrain_msa_core.js');
  await import('../../static/js/slabs_core.js');
  msa = self.pwaTerrainMsaCore;
  slabs = self.pwaSlabsCore;
});

/** RGBA bytes of a tile whose every pixel is `grey`, `odd` first. */
function rgba(grey, odd = grey) {
  const out = new Uint8ClampedArray(256 * 256 * 4).fill(grey);
  out.fill(odd, 0, 3);
  for (let i = 3; i < out.length; i += 4) out[i] = 255;
  return out;
}

describe('the shared fixture', () => {
  it('reads the same degrees and class as the server', () => {
    for (const c of FIXTURE.cases) {
      const degrees = msa.degreesOf(c.grey);
      expect(degrees, c.why).toBe(c.degrees);
      expect(slabs.raterFor(c.zone)(c.height, c.octant, c.band, degrees).cls, c.why).toBe(c.cls);
    }
  });
});

describe('degreesOf', () => {
  it('halves the published greys and has no figure for the rest', () => {
    expect([0, 61, 180].map(msa.degreesOf)).toEqual([0, 30.5, 90]);
    expect([181, 254, 255, undefined].map(msa.degreesOf)).toEqual([null, null, null, null]);
  });
});

describe('greysFrom', () => {
  it('takes one byte a pixel', () => {
    const greys = msa.greysFrom(rgba(60, 255));
    expect(greys).toHaveLength(65536);
    expect([greys[0], greys[1], greys[65535]]).toEqual([255, 60, 60]);
  });

  it('refuses a broken tile whole', () => {
    expect(msa.greysFrom(rgba(60, 181))).toBeNull();
    expect(msa.greysFrom(rgba(60, 254))).toBeNull();
    expect(msa.greysFrom(new Uint8ClampedArray(12))).toBeNull();
  });

  it('refuses a tile the image does not fill, whose bare canvas would read as 0°', () => {
    const short = rgba(60);
    short.fill(0, short.length - 4);
    expect(msa.greysFrom(short)).toBeNull();
    expect(msa.greysFrom(null)).toBeNull();
  });
});

describe('tileInBounds', () => {
  it('holds the corner tiles its tiles.json lists, and nothing past them', () => {
    // tile_x and tile_y, first and last, from terrain-msa/v1/tiles.json.
    const levels = [[12, 2115, 2167, 1427, 1460], [13, 4231, 4334, 2854, 2920], [14, 8463, 8669, 5708, 5840]];
    for (const [z, x0, x1, y0, y1] of levels) {
      expect(msa.tileInBounds(z, x0, y0)).toBe(true);
      expect(msa.tileInBounds(z, x1, y1)).toBe(true);
      expect(msa.tileInBounds(z, x0 - 1, y0)).toBe(false);
      expect(msa.tileInBounds(z, x1 + 1, y1)).toBe(false);
      expect(msa.tileInBounds(z, x0, y0 - 1)).toBe(false);
      expect(msa.tileInBounds(z, x1, y1 + 1)).toBe(false);
    }
  });

  it('holds no zoom the tileset does not publish', () => {
    expect(msa.tileInBounds(11, 1066, 720)).toBe(false);
    expect(msa.tileInBounds(15, 17022, 11658)).toBe(false);
  });
});

describe('tileUrl', () => {
  it('fills the template', () => {
    expect(msa.tileUrl('https://t.test/{z}/{x}/{y}.png', 14, 8511, 5829)).toBe('https://t.test/14/8511/5829.png');
  });
});
