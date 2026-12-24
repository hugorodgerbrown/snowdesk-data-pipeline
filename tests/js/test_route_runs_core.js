/*
 * tests/js/test_route_runs_core.js — Choose runs' pure half
 * (static/js/route_runs_core.js, SNOW-1732).
 *
 * The ticked runs become the `kept` windows, two touching runs one window;
 * the opening ticks are the runs kept now; the foot sums only the ticked
 * runs, and drops the time when one has none; each row and the foot are
 * written with the panel's strings; the button and the toast count runs;
 * and an entry point's fallback arrival names the line and its tool.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/route_runs_core.js';

const core = self.pwaRouteRunsCore;

const STRINGS = {
  climb: 'Climb %(n)s',
  descent: 'Descent %(n)s',
  'keep-one': 'Keep 1 run',
  'keep-many': 'Keep %(n)s runs',
  'kept-one': '1 run kept',
  'kept-many': '%(n)s runs kept',
  'figure-km': '%(value)skm',
  'figure-m': '%(value)sm',
  'figure-up': '%(value)sm ↑',
  'figure-down': '%(value)sm ↓',
  hours: '%(h)sh%(mm)s',
  minutes: '%(m)smin',
};

/**
 * One run as the server lists it.
 *
 * @param {object} overrides
 * @returns {object}
 */
function run(overrides) {
  return {
    kind: 'descent',
    number: 1,
    from_m: 0,
    to_m: 1000,
    distance_m: 1000,
    ascent_m: 10,
    descent_m: 400,
    vertical_m: 400,
    start: '09:05',
    duration_s: 600,
    kept: true,
    ...overrides,
  };
}

const DAY = [
  run({ from_m: 100, to_m: 1100 }),
  run({ kind: 'climb', number: 1, from_m: 1100, to_m: 1800, ascent_m: 300, descent_m: 5, vertical_m: 300 }),
  run({ number: 2, from_m: 2500, to_m: 4000, distance_m: 1500, duration_s: 900, start: '10:40' }),
];

describe('changesNothing', () => {
  it('is true only for the whole of an unedited original', () => {
    const unedited = { edited: false, length_m: 4000 };
    expect(core.changesNothing([[0, 4000]], unedited)).toBe(true);
    expect(core.changesNothing([[0.5, 3999.5]], unedited)).toBe(true);
    expect(core.changesNothing([[100, 4000]], unedited)).toBe(false);
    expect(core.changesNothing([[0, 1000], [2000, 4000]], unedited)).toBe(false);
    // Once edited, going back to the whole day is a real edit.
    expect(core.changesNothing([[0, 4000]], { edited: true, length_m: 4000 })).toBe(false);
    expect(core.changesNothing([[0, 4000]], null)).toBe(false);
  });
});

describe('windowsFor', () => {
  it('keeps one window per ticked run, in order', () => {
    expect(core.windowsFor(DAY, [true, false, true])).toEqual([[100, 1100], [2500, 4000]]);
  });

  it('joins runs that meet into one window', () => {
    expect(core.windowsFor(DAY, [true, true, false])).toEqual([[100, 1800]]);
  });

  it('keeps nothing with nothing ticked', () => {
    expect(core.windowsFor(DAY, [false, false, false])).toEqual([]);
  });
});

describe('initialTicks', () => {
  it('ticks the runs kept now', () => {
    const runs = [run({ kept: true }), run({ kept: false })];
    expect(core.initialTicks(runs)).toEqual([true, false]);
  });
});

describe('totals', () => {
  it('sums only the ticked runs', () => {
    expect(core.totals(DAY, [true, false, true])).toEqual({
      count: 2,
      distanceM: 2500,
      ascentM: 20,
      descentM: 800,
      durationS: 1500,
    });
  });

  it('has no time once a ticked run has none', () => {
    const untimed = [run({ duration_s: null, start: null })];
    expect(core.totals(untimed, [true]).durationS).toBeNull();
  });
});

describe('writing', () => {
  it('writes a row with its start on a timed day', () => {
    expect(core.figures(DAY[0], STRINGS)).toBe('400m · 1.0km · 09:05');
  });

  it('writes an untimed row without one', () => {
    expect(core.figures(run({ start: null }), STRINGS)).toBe('400m · 1.0km');
  });

  it('writes the foot, with the time on a timed day only', () => {
    const sum = core.totals(DAY, [true, false, true]);
    expect(core.totalsLine(sum, true, STRINGS)).toBe('2.5km · 20m ↑ · 800m ↓ · 25min');
    expect(core.totalsLine(sum, false, STRINGS)).toBe('2.5km · 20m ↑ · 800m ↓');
  });

  it('writes a duration past the hour as 1h14', () => {
    expect(core.duration(74 * 60, STRINGS)).toBe('1h14');
    expect(core.duration(61 * 60, STRINGS)).toBe('1h01');
  });

  it('names a run, and tags it for the map', () => {
    expect(core.runLabel(DAY[2], STRINGS)).toBe('Descent 2');
    expect(core.runLabel(DAY[1], STRINGS)).toBe('Climb 1');
    expect(core.tag(DAY[2])).toBe('↓2');
    expect(core.tag(DAY[1])).toBe('↑1');
  });

  it('counts the runs on the button and in the toast', () => {
    expect(core.keepLabel(1, STRINGS)).toBe('Keep 1 run');
    expect(core.keepLabel(2, STRINGS)).toBe('Keep 2 runs');
    expect(core.keptLabel(1, STRINGS)).toBe('1 run kept');
    expect(core.keptLabel(3, STRINGS)).toBe('3 runs kept');
  });
});

describe('arrivalUrl', () => {
  it('names the route or the trip, and the tool', () => {
    expect(core.arrivalUrl('/map/', { tool: 'runs', route: 'abc' })).toBe('/map/?route=abc&tool=runs');
    expect(core.arrivalUrl('/map/', { tool: 'edit', trip: 'xyz' })).toBe('/map/?trip=xyz&tool=edit');
  });
});
