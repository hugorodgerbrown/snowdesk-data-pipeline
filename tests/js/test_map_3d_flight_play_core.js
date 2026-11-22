/*
 * tests/js/test_map_3d_flight_play_core.js — a live flight's clock (SNOW-1549).
 *
 * static/js/map_3d_flight_play_core.js is pure, so this pins it directly:
 *   - the clock advances with the timestamps it is fed, from 0 on the first;
 *   - a pause holds t, and the resume adds no time for it;
 *   - a frame after a stall moves the clock by maxDeltaMs at most;
 *   - t reaches 1 at `seconds` of play, reports done, and stays at 1;
 *   - no seconds throws;
 *   - a slow frame (200 ms) moves the clock by its real time, not a clamp;
 *   - secondsFromLength: 20 s at 0 m, 90 s at a 25 km day and beyond, and
 *     in proportion between.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_3d_flight_play_core.js';

const playCore = window.pwaMap3dFlightPlayCore;

/** Feed a clock one tick every `stepMs` from `from` for `count` ticks. */
function feed(clock, from, stepMs, count) {
  let now = from;
  let t = 0;
  for (let i = 0; i < count; i += 1) {
    t = clock.tick(now);
    now += stepMs;
  }
  return { now: now - stepMs, t };
}

describe('createClock', () => {
  it('starts at 0 and advances with the timestamps', () => {
    const clock = playCore.createClock({ seconds: 10 });
    expect(clock.tick(5000)).toBe(0);
    expect(clock.tick(5016)).toBeCloseTo(0.0016, 9);
    expect(clock.tick(5048)).toBeCloseTo(0.0048, 9);
    expect(clock.t()).toBeCloseTo(0.0048, 9);
    expect(clock.done()).toBe(false);
  });

  it('holds t through a pause and resumes without a jump', () => {
    const clock = playCore.createClock({ seconds: 10 });
    const { now, t } = feed(clock, 0, 20, 51); // 1 s of play
    expect(t).toBeCloseTo(0.1, 9);
    clock.pause();
    expect(clock.paused()).toBe(true);
    expect(clock.tick(now + 20)).toBeCloseTo(0.1, 9);
    expect(clock.tick(now + 5000)).toBeCloseTo(0.1, 9);
    clock.resume();
    expect(clock.paused()).toBe(false);
    // The first tick after resuming only takes its timestamp.
    expect(clock.tick(now + 9000)).toBeCloseTo(0.1, 9);
    expect(clock.tick(now + 9020)).toBeCloseTo(0.102, 9);
  });

  it('clamps a frame after a stall to maxDeltaMs', () => {
    const clock = playCore.createClock({ seconds: 10, maxDeltaMs: 40 });
    clock.tick(0);
    clock.tick(20);
    // A 3 s stall moves the clock by 40 ms, not 3 s.
    expect(clock.tick(3020)).toBeCloseTo(0.006, 9);
    expect(clock.tick(3040)).toBeCloseTo(0.008, 9);
  });

  it('defaults maxDeltaMs to DEFAULT_MAX_DELTA_MS', () => {
    const clock = playCore.createClock({ seconds: 1 });
    clock.tick(0);
    expect(clock.tick(10000)).toBeCloseTo(playCore.DEFAULT_MAX_DELTA_MS / 1000, 9);
  });

  it('reaches 1 at `seconds` of play, reports done and stays there', () => {
    const clock = playCore.createClock({ seconds: 2 });
    let r = feed(clock, 0, 20, 100); // 99 intervals, 1.98 s
    expect(r.t).toBeCloseTo(0.99, 9);
    expect(clock.done()).toBe(false);
    expect(clock.tick(r.now + 20)).toBe(1);
    expect(clock.done()).toBe(true);
    r = feed(clock, r.now + 40, 20, 5);
    expect(r.t).toBe(1);
  });

  it('ignores a timestamp that goes backwards', () => {
    const clock = playCore.createClock({ seconds: 10 });
    clock.tick(100);
    clock.tick(120);
    expect(clock.tick(110)).toBeCloseTo(0.002, 9);
    expect(clock.tick(130)).toBeCloseTo(0.004, 9);
  });

  it('throws with no seconds', () => {
    expect(() => playCore.createClock({ seconds: 0 })).toThrow(/seconds/);
  });

  it('keeps its pace through slow frames, so loading tiles is not slow motion', () => {
    const clock = playCore.createClock({ seconds: 10 });
    const r = feed(clock, 0, 200, 6); // five 200 ms frames, 5 fps
    expect(r.t).toBeCloseTo(0.1, 9);
  });
});

describe('secondsFromLength', () => {
  it('flies a short route for the minimum', () => {
    expect(playCore.secondsFromLength(0)).toBe(20);
    expect(playCore.secondsFromLength(Number.NaN)).toBe(20);
    expect(playCore.secondsFromLength(2000)).toBe(20);
  });

  it('flies a full day for the maximum, and no longer for more', () => {
    expect(playCore.secondsFromLength(25000)).toBe(90);
    expect(playCore.secondsFromLength(50000)).toBe(90);
  });

  it('scales in between', () => {
    expect(playCore.secondsFromLength(12500)).toBeCloseTo(45, 9);
    expect(playCore.secondsFromLength(8186)).toBeCloseTo(29.47, 2);
  });
});
