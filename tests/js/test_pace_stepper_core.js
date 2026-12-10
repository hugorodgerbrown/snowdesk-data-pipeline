/*
 * tests/js/test_pace_stepper_core.js — the pace editor's arithmetic
 * (SNOW-1650): steps of 0.1 kept in range, and the m/h a rate is near.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/pace_stepper_core.js';

const core = self.pwaPaceStepperCore;

describe('step', () => {
  it('steps by 0.1 without float drift', () => {
    expect(core.step(3.5, 1)).toBe(3.6);
    expect(core.step(3.5, -1)).toBe(3.4);
    expect(core.step(0.3, 1)).toBe(1);
  });

  it('stays within 1 and 20', () => {
    expect(core.step(1, -1)).toBe(1);
    expect(core.step(20, 1)).toBe(20);
  });

  it('starts from the bottom of the range when the input is empty', () => {
    expect(core.step(NaN, 1)).toBe(1);
  });
});

describe('metresPerHour', () => {
  it('matches the server: M4 is 270 m/h, M3.5 230, M10 670', () => {
    expect(core.metresPerHour(4)).toBe(270);
    expect(core.metresPerHour(3.5)).toBe(230);
    expect(core.metresPerHour(10)).toBe(670);
  });

  it('is null for a value that is no rate', () => {
    expect(core.metresPerHour(NaN)).toBeNull();
    expect(core.metresPerHour(0)).toBeNull();
  });
});
