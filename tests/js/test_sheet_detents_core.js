/*
 * tests/js/test_sheet_detents_core.js — where a phone map sheet settles
 * (static/js/sheet_detents_core.js, SNOW-1097).
 *
 * Parsing the declared detents; the opening detent; the handle's cycle; the
 * dragged-height clamp; and the settle rule — one detent in the drag's
 * direction from where it began, a flick's direction over the drag's, the
 * reachable subset, and the drag down from the lowest detent that closes
 * (SNOW-1524) — with the nearest-detent rule a caller with no start keeps.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/sheet_detents_core.js';

const core = window.pwaSheetDetentsCore;

const ALL = ['peek', 'half', 'full'];
const HEIGHTS = { peek: 120, half: 400, full: 760 };

describe('parseDetents', () => {
  it('returns the declared detents in rising order', () => {
    expect(core.parseDetents('full, peek,half')).toEqual(ALL);
  });

  it('drops unknown names and duplicates', () => {
    expect(core.parseDetents('half,half,banana,full')).toEqual(['half', 'full']);
  });

  it('returns nothing for an absent declaration', () => {
    expect(core.parseDetents(null)).toEqual([]);
    expect(core.parseDetents('')).toEqual([]);
  });
});

describe('initialDetent', () => {
  it('honours a declared request', () => {
    expect(core.initialDetent(ALL, 'half')).toBe('half');
  });

  it('falls back to the lowest declared detent', () => {
    expect(core.initialDetent(['half', 'full'], 'peek')).toBe('half');
    expect(core.initialDetent(ALL, '')).toBe('peek');
  });

  it('is null with nothing declared', () => {
    expect(core.initialDetent([], 'peek')).toBeNull();
  });
});

describe('nextDetent', () => {
  it('steps up and wraps from the top back to the lowest', () => {
    expect(core.nextDetent(ALL, 'peek')).toBe('half');
    expect(core.nextDetent(ALL, 'half')).toBe('full');
    expect(core.nextDetent(ALL, 'full')).toBe('peek');
  });

  it('cycles within a subset', () => {
    expect(core.nextDetent(['half', 'full'], 'full')).toBe('half');
  });

  it('starts at the lowest from no detent', () => {
    expect(core.nextDetent(ALL, null)).toBe('peek');
  });
});

describe('clampHeight', () => {
  it('keeps a drag between nothing and the full height', () => {
    expect(core.clampHeight(-20, 760)).toBe(0);
    expect(core.clampHeight(900, 760)).toBe(760);
    expect(core.clampHeight(300, 760)).toBe(300);
  });

  it('reads a non-number as nothing', () => {
    expect(core.clampHeight(Number.NaN, 760)).toBe(0);
  });
});

describe('settle (SNOW-1524: one detent in the drag\'s direction)', () => {
  const at = (start, height, velocity = 0, detents = ALL) =>
    core.settle({ detents, heights: HEIGHTS, height, velocity, start });

  it('steps a slow drag up one detent from where it began', () => {
    // A little way up from peek still reaches half, not back to peek.
    expect(at('peek', 160)).toBe('half');
    // From half, even a short pull up reaches full.
    expect(at('half', 430)).toBe('full');
  });

  it('never steps two detents, however far the drag goes', () => {
    expect(at('peek', 740)).toBe('half');
    expect(at('full', 130)).toBe('half');
  });

  it('steps a slow drag down one detent from where it began', () => {
    expect(at('full', 720)).toBe('half');
    expect(at('half', 380)).toBe('peek');
  });

  it('stays at the top for a drag up from full', () => {
    expect(at('full', 760, 0.2)).toBe('full');
  });

  it('lets a flick decide the direction over the drag', () => {
    // Dragged up from half, then flicked down at the end: the flick wins.
    expect(at('half', 480, -1)).toBe('peek');
    // Dragged down from half, then flicked up.
    expect(at('half', 350, 1)).toBe('full');
  });

  it('flicks one detent in their direction', () => {
    expect(at('peek', 125, 2)).toBe('half');
    expect(at('full', 755, -2)).toBe('half');
  });

  it('keeps a slow drag\'s direction under the flick speed', () => {
    expect(at('half', 420, -(core.FLICK_VELOCITY / 2))).toBe('full');
  });

  it('stays at the start for a release with no displacement and no flick', () => {
    expect(at('half', 400)).toBe('half');
    expect(at('peek', 120)).toBe('peek');
  });

  it('steps over a detent a drag may not reach (the route\'s reserved full)', () => {
    // The caller passes the reachable detents only.
    expect(at('half', 600, 0, ['peek', 'half'])).toBe('half');
    expect(at('peek', 300, 0, ['peek', 'full'])).toBe('full');
    expect(at('full', 500, 0, ['peek', 'half'])).toBe('half');
  });

  it('closes only on a drag down from the lowest reachable detent', () => {
    expect(at('peek', 40)).toBe('close');
    expect(at('peek', 110, -1)).toBe('close');
    // From half, the same drop is one step down, never a close.
    expect(at('half', 40)).toBe('peek');
    expect(at('half', 40, 0, ['half', 'full'])).toBe('close');
  });

  it('snaps back from a short tug down at the lowest detent', () => {
    // Above the close threshold (half of peek's 120): the sheet stays.
    expect(at('peek', 100)).toBe('peek');
  });

  it('measures the direction from the height the drag began at', () => {
    // A half detent that grew since: the drag began at 420, not 400.
    expect(
      core.settle({
        detents: ALL, heights: HEIGHTS, height: 410, velocity: 0, start: 'half', startHeight: 420,
      }),
    ).toBe('peek');
  });

  it('is null with nothing declared', () => {
    expect(at('half', 300, 0, [])).toBeNull();
  });
});

describe('settle with no start detent (the rule before SNOW-1524)', () => {
  it('lands a slow drag on the nearest detent', () => {
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 230, velocity: 0 })).toBe('peek');
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 300, velocity: 0 })).toBe('half');
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 640, velocity: 0 })).toBe('full');
  });

  it('carries a quick flick past a detent it was short of', () => {
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 200, velocity: 2 })).toBe('half');
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 640, velocity: -1 })).toBe('half');
  });

  it('closes on a drag below half the lowest declared detent', () => {
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 50, velocity: 0 })).toBe('close');
    expect(
      core.settle({ detents: ['half', 'full'], heights: HEIGHTS, height: 150, velocity: 0 }),
    ).toBe('close');
  });

  it('treats a missing velocity as a slow release', () => {
    expect(core.settle({ detents: ALL, heights: HEIGHTS, height: 390 })).toBe('half');
  });

  it('is null with nothing declared', () => {
    expect(core.settle({ detents: [], heights: HEIGHTS, height: 300, velocity: 0 })).toBeNull();
  });
});
