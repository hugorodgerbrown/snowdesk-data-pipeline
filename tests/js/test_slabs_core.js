/*
 * tests/js/test_slabs_core.js — the SLABS model's twin on the device
 * (SNOW-1720).
 *
 * tests/track/test_slabs.py has the same cases for track/slabs.py. Both read
 * tests/fixtures/slabs_cases.json, which scripts/slabs_reference.py writes
 * from arithmetic of its own.
 */

import { readFileSync } from 'node:fs';
import { beforeAll, describe, expect, it } from 'vitest';

/** @type {any} */
let slabs;
const FIXTURE = JSON.parse(readFileSync('tests/fixtures/slabs_cases.json', 'utf8'));
const ZONE = { level: 3, aspects: [7, 0, 1], elevation: 2200, above: true, source: 'bulletin' };

beforeAll(async () => {
  await import('../../static/js/slabs_core.js');
  slabs = self.pwaSlabsCore;
});

describe('the shared fixture', () => {
  it('classify matches every case', () => {
    for (const c of FIXTURE.cases) {
      const rated = slabs.classify(c.slope, c.level, c.dce, c.in_aspect);
      expect(Math.log(rated.risk), JSON.stringify(c)).toBeCloseTo(c.ln_risk, 6);
      expect(rated.cls, JSON.stringify(c)).toBe(c.cls);
    }
  });

  it('groundClass matches every case, those with no answer included', () => {
    for (const c of FIXTURE.ground) {
      const rated = slabs.groundClass(c.zone, c.height, c.octant, c.band, c.steepest);
      expect(rated ? rated.cls : null, JSON.stringify(c)).toBe(c.cls);
      if (rated) expect(Math.log(rated.risk)).toBeCloseTo(c.ln_risk, 6);
    }
  });
});

describe('classify', () => {
  it('gives the average point exactly 1', () => {
    expect(slabs.classify(28, 3, 960, true).risk).toBeCloseTo(1, 12);
  });

  it('takes the higher class on a boundary', () => {
    expect(slabs.riskClass(slabs.ELEVATED_FROM)).toBe('elevated');
    expect(slabs.riskClass(slabs.ELEVATED_FROM - 1e-9)).toBe('slight');
    expect(slabs.riskClass(slabs.HIGH_FROM)).toBe('high');
    expect(slabs.riskClass(slabs.HIGH_FROM - 1e-9)).toBe('elevated');
  });

  it('is flat past both ends of each curve', () => {
    expect(slabs.classify(45, 3, 0, true)).toEqual(slabs.classify(70, 3, 0, true));
    expect(slabs.classify(35, 3, 960, true)).toEqual(slabs.classify(35, 3, 3000, true));
    expect(slabs.classify(35, 3, -1500, true)).toEqual(slabs.classify(35, 3, -3000, true));
  });

  it('gives null when an input is missing', () => {
    for (const args of [
      [null, 3, 0, true], [35, undefined, 0, true], [35, 3, NaN, true],
      [35, Infinity, 0, true], [35, 3, 0, null],
    ]) expect(slabs.classify(...args)).toBeNull();
  });
});

describe('groundClass', () => {
  it('rates a band at its midpoint', () => {
    expect(slabs.groundClass(ZONE, 3160, 0, 7)).toEqual(slabs.classify(37.5, 3, 960, true));
  });

  it('rates by the steepest ground within 40 m where it is known (SNOW-1728)', () => {
    expect(slabs.groundClass(ZONE, 3160, 0, 2, 37.5)).toEqual(slabs.classify(37.5, 3, 960, true));
    expect(slabs.groundClass(ZONE, 3160, 0, 8, 20)).toEqual(slabs.classify(20, 3, 960, true));
  });

  it('first rises above slight at 30.0°, so the figure needs no floor', () => {
    const top = { ...ZONE, level: 3.333 };
    expect(slabs.groundClass(top, 4000, 0, 5, 29.5).cls).toBe('slight');
    expect(slabs.groundClass(top, 4000, 0, 5, 30).cls).toBe('elevated');
  });

  it('falls back to the band, floor and all, without a 40 m figure', () => {
    for (const steepest of [null, undefined, NaN, -0.5, 90.5, '40']) {
      expect(slabs.groundClass(ZONE, 3160, 0, 7, steepest)).toEqual(slabs.groundClass(ZONE, 3160, 0, 7));
      expect(slabs.groundClass({ ...ZONE, level: 3.333 }, 4000, 0, 5, steepest).cls).toBe('slight');
    }
  });

  it('turns the distance round for a zone below its height', () => {
    const below = { ...ZONE, above: false };
    expect(slabs.groundClass(below, 1240, 0, 7)).toEqual(slabs.classify(37.5, 3, 960, true));
    expect(slabs.groundClass(below, 2300, 0, 7)).toEqual(slabs.classify(37.5, 3, -100, true));
  });

  it('reads no aspects as every aspect', () => {
    const every = { ...ZONE, aspects: [] };
    expect(slabs.groundClass(every, 2500, 4, 7)).toEqual(slabs.groundClass(ZONE, 2500, 0, 7));
    expect(slabs.groundClass(every, 2500, 4, 7)).not.toEqual(slabs.groundClass(ZONE, 2500, 4, 7));
  });

  it('rates with the level-1 default zone', () => {
    const zone = { level: 1, aspects: [0, 1, 2, 3, 6, 7], elevation: 2000, above: true };
    expect(slabs.groundClass(zone, 3000, 0, 8).cls).toBe('slight');
  });

  it('is slight under 30° at 3+, the highest level it is used at', () => {
    const zone = { ...ZONE, level: 3.333, aspects: [] };
    for (let band = 0; band < 6; band += 1) {
      const rated = slabs.groundClass(zone, 4000, 0, band);
      expect(rated.cls).toBe('slight');
      expect(rated.risk).toBeLessThan(slabs.ELEVATED_FROM);
    }
  });

  it('gives no answer with no zone, a malformed one, or from 4− up', () => {
    for (const zone of [
      null, undefined, {}, { ...ZONE, level: 3.667 }, { ...ZONE, level: 4 },
      { ...ZONE, level: '3' }, { ...ZONE, elevation: null }, { ...ZONE, above: 1 },
      { ...ZONE, aspects: null }, { ...ZONE, aspects: [9] },
    ]) {
      expect(slabs.modelApplies(zone)).toBe(false);
      expect(slabs.groundClass(zone, 2500, 0, 8)).toBeNull();
    }
  });

  it('gives no answer for ground it does not know', () => {
    for (const [height, octant, band] of [
      [null, 0, 7], [2500, null, 7], [2500, 0, null], [2500, 8, 7], [2500, 0, 18], [2500, 0, -1],
    ]) expect(slabs.groundClass(ZONE, height, octant, band)).toBeNull();
  });
});
