/*
 * tests/js/test_route_cursor_map_core.js — the route cursor placed on the
 * map (static/js/route_cursor_map_core.js, SNOW-1019).
 *
 * The cursor dot on its segment's middle, the nearest sample on screen
 * with its distance cap, and null for everything a route with no slope
 * record cannot answer. SNOW-1052 removed `selectionLine`, and gave the
 * dot its segment's slope-class colour. SNOW-1145 added the cursor's
 * segment as a line, which the map draws in the dot's place from z14.
 */

import { afterEach, describe, expect, it } from 'vitest';

import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_cursor_map_core.js';

const core = self.pwaRouteCursorMapCore;
const slopeCore = self.pwaRouteSlopeCore;

/** Four points bounding three segments along a meridian. */
const SLOPE = {
  points: [[7.0, 46.0], [7.0, 46.002], [7.0, 46.004], [7.0, 46.006]],
  angles: [20, 35, null],
};

describe('cursorPoint', () => {
  it('sits at the middle of the index\'s segment', () => {
    const point = core.cursorPoint(SLOPE, 1);

    expect(point.geometry.type).toBe('Point');
    expect(point.geometry.coordinates[0]).toBeCloseTo(7.0);
    expect(point.geometry.coordinates[1]).toBeCloseTo(46.003);
    expect(point.properties.index).toBe(1);
  });

  it('carries the colour of its segment\'s slope class (SNOW-1052)', () => {
    expect(core.cursorPoint(SLOPE, 0).properties.colour).toBe(slopeCore.CLASSES[0].hex);
    expect(core.cursorPoint(SLOPE, 1).properties.colour).toBe(slopeCore.CLASSES[2].hex);
  });

  it('carries the unknown grey for a segment with no angle', () => {
    expect(core.cursorPoint(SLOPE, 2).properties.colour).toBe(slopeCore.UNKNOWN_COLOUR);
  });

  it('answers null for a null index, an index off the route, or no record', () => {
    expect(core.cursorPoint(SLOPE, null)).toBeNull();
    expect(core.cursorPoint(SLOPE, 3)).toBeNull();
    expect(core.cursorPoint(SLOPE, -1)).toBeNull();
    expect(core.cursorPoint(SLOPE, 1.5)).toBeNull();
    expect(core.cursorPoint(null, 0)).toBeNull();
  });
});

describe('the cursor on a lift ride', () => {
  /** A ride over segment 1 alone, as `pwaRouteLiftsCore.ranges` keeps it. */
  const LIFTS = self.pwaRouteLiftsCore.ranges({
    lift_ranges: [{ i: 1, from: 1, to: 1, point_from: 1, point_to: 2, kind: 'gondola' }],
  });

  it('is the lift teal, not the slope class under the cabin', () => {
    const teal = self.pwaRouteLiftsCore.LIFT_COLOUR;

    expect(core.cursorPoint(SLOPE, 1, undefined, LIFTS).properties.colour).toBe(teal);
    expect(core.cursorSegment(SLOPE, 1, undefined, LIFTS).properties.colour).toBe(teal);
  });

  it('keeps its slope class off the ride', () => {
    expect(core.cursorPoint(SLOPE, 0, undefined, LIFTS).properties.colour)
      .toBe(slopeCore.CLASSES[0].hex);
    expect(core.cursorSegment(SLOPE, 2, undefined, LIFTS).properties.colour)
      .toBe(slopeCore.UNKNOWN_COLOUR);
  });
});

describe('cursorPoint with no slope core', () => {
  const saved = self.pwaRouteSlopeCore;
  afterEach(() => {
    self.pwaRouteSlopeCore = saved;
  });

  it('carries no colour, so the map falls back to the route colour', () => {
    delete self.pwaRouteSlopeCore;
    const point = core.cursorPoint(SLOPE, 1);

    expect(point.properties.index).toBe(1);
    expect(point.properties).not.toHaveProperty('colour');
  });
});

describe('cursorSegment (SNOW-1145)', () => {
  it('runs from the index\'s boundary point to the next, in its colour', () => {
    const segment = core.cursorSegment(SLOPE, 1);

    expect(segment.geometry.type).toBe('LineString');
    expect(segment.geometry.coordinates).toEqual([[7.0, 46.002], [7.0, 46.004]]);
    expect(segment.properties.index).toBe(1);
    expect(segment.properties.colour).toBe(slopeCore.CLASSES[2].hex);
  });

  it('meets the next index\'s segment end to end', () => {
    const here = core.cursorSegment(SLOPE, 0).geometry.coordinates;
    const next = core.cursorSegment(SLOPE, 1).geometry.coordinates;

    expect(here[here.length - 1]).toEqual(next[0]);
  });

  it('follows the track\'s own path where the record carries seams', () => {
    const coords = [[7.0, 46.0, 2000], [7.002, 46.0, 2010], [7.002, 46.001, 2020]];
    const slope = { points: [[7.0, 46.0], [7.002, 46.001]], angles: [31], seams: [0, 2] };

    expect(core.cursorSegment(slope, 0, coords).geometry.coordinates).toEqual([
      [7.0, 46.0], [7.002, 46.0], [7.002, 46.001],
    ]);
  });

  it('answers null wherever cursorPoint does', () => {
    expect(core.cursorSegment(SLOPE, null)).toBeNull();
    expect(core.cursorSegment(SLOPE, 3)).toBeNull();
    expect(core.cursorSegment(SLOPE, -1)).toBeNull();
    expect(core.cursorSegment(SLOPE, 1.5)).toBeNull();
    expect(core.cursorSegment(null, 0)).toBeNull();
    expect(core.cursorSegment({ points: [[7, 46], null], angles: [20] }, 0)).toBeNull();
  });
});

describe('segmentMidpoints', () => {
  it('gives one middle per segment', () => {
    const middles = core.segmentMidpoints(SLOPE);

    expect(middles).toHaveLength(3);
    expect(middles[2][1]).toBeCloseTo(46.005);
  });

  it('gives none without a record', () => {
    expect(core.segmentMidpoints(undefined)).toEqual([]);
    expect(core.sampleCount({ points: [[7, 46]] })).toBe(0);
  });
});

describe('the middle of a segment that follows the track (SNOW-1053)', () => {
  // One L-shaped segment: east 0.002° of longitude at 46°N (about 154 m),
  // then north 0.001° of latitude (about 111 m). Its chord's average lies
  // off the line; half its length lies on the eastward leg.
  const COORDS = [[7.0, 46.0, 2000], [7.002, 46.0, 2010], [7.002, 46.001, 2020]];
  const L_SLOPE = {
    points: [[7.0, 46.0], [7.002, 46.001]],
    angles: [31],
    seams: [0, 2],
  };

  it('is half way along the path, not the average of the ends', () => {
    const [lon, lat] = core.segmentMidpoints(L_SLOPE, COORDS)[0];
    const scale = Math.cos((46 * Math.PI) / 180);
    const half = (0.002 * scale + 0.001) / 2;

    expect(lat).toBeCloseTo(46.0, 9);
    expect(lon).toBeCloseTo(7.0 + half / scale, 9);
  });

  it('puts the cursor dot at the same place', () => {
    const point = core.cursorPoint(L_SLOPE, 0, COORDS);

    expect(point.geometry.coordinates).toEqual(core.segmentMidpoints(L_SLOPE, COORDS)[0]);
  });

  /** Assert a [lon, lat] is the chord's middle, (7.001, 46.0005). */
  const expectChordMiddle = ([lon, lat]) => {
    expect(lon).toBeCloseTo(7.001, 9);
    expect(lat).toBeCloseTo(46.0005, 9);
  };

  it('is the chord\'s middle without seams', () => {
    const { seams: _seams, ...chord } = L_SLOPE;

    expectChordMiddle(core.segmentMidpoints(chord, COORDS)[0]);
    expectChordMiddle(core.cursorPoint(chord, 0, COORDS).geometry.coordinates);
  });

  it('is the chord\'s middle with no coordinates', () => {
    expectChordMiddle(core.segmentMidpoints(L_SLOPE)[0]);
  });
});

describe('shareMidpoints (2026-10-02)', () => {
  const { shareMidpoints } = core;

  it('places each segment at the middle of its equal share of the line', () => {
    // A straight line north, 0.04° long, in four shares.
    const line = [[7.0, 46.0, 1500], [7.0, 46.01, 1600], [7.0, 46.04, 1900]];
    const middles = shareMidpoints(line, 4);

    expect(middles).toHaveLength(4);
    expect(middles.map((m) => m[1])).toEqual([
      expect.closeTo(46.005), expect.closeTo(46.015),
      expect.closeTo(46.025), expect.closeTo(46.035),
    ]);
    expect(middles.every((m) => m[0] === 7.0)).toBe(true);
  });

  it.each([
    ['no line', null, 3],
    ['one point', [[7.0, 46.0]], 3],
    ['no count', [[7.0, 46.0], [7.0, 46.01]], 0],
    ['a fractional count', [[7.0, 46.0], [7.0, 46.01]], 1.5],
  ])('answers nothing for %s', (_label, line, count) => {
    expect(shareMidpoints(line, count)).toEqual([]);
  });
});

describe('nearestSample', () => {
  const px = [{ x: 0, y: 0 }, { x: 30, y: 0 }, null, { x: 90, y: 0 }];

  it('picks the segment middle nearest on screen', () => {
    expect(core.nearestSample(px, { x: 34, y: 5 }, 24)).toBe(1);
  });

  it('skips a segment with no position', () => {
    expect(core.nearestSample(px, { x: 62, y: 0 })).toBe(3);
  });

  it('answers null beyond the distance cap', () => {
    expect(core.nearestSample(px, { x: 30, y: 40 }, 24)).toBeNull();
  });

  it('answers null with no midpoints at all', () => {
    expect(core.nearestSample([], { x: 0, y: 0 }, 24)).toBeNull();
  });
});

describe('legAt', () => {
  const legs = [
    { i: 1, from: 0, to: 4, climbing: true },
    { i: 2, from: 5, to: 9, climbing: false },
  ];

  it('finds the leg holding an index, ends inclusive', () => {
    expect(core.legAt(legs, 4).i).toBe(1);
    expect(core.legAt(legs, 5).i).toBe(2);
  });

  it('answers null outside every leg or with no legs', () => {
    expect(core.legAt(legs, 10)).toBeNull();
    expect(core.legAt(null, 1)).toBeNull();
    expect(core.legAt(legs, null)).toBeNull();
  });
});

describe('visibleRect (SNOW-1019)', () => {
  const canvas = { left: 0, top: 0, right: 375, bottom: 812 };

  it('is the canvas below the top chrome and above the rail', () => {
    expect(core.visibleRect(canvas, 300, 60)).toEqual({ left: 0, top: 60, right: 375, bottom: 300 });
  });

  it('is the canvas down to its foot with no rail open', () => {
    expect(core.visibleRect(canvas, null, 60).bottom).toBe(812);
  });

  it('is unknown for a canvas with no size', () => {
    expect(core.visibleRect({ left: 0, top: 0, right: 0, bottom: 0 }, 300, 60)).toBeNull();
  });
});

describe('panOffset (SNOW-1019)', () => {
  const rect = { left: 0, top: 60, right: 375, bottom: 300 };

  it('answers null for a point already inside', () => {
    expect(core.panOffset({ x: 100, y: 150 }, rect, 24)).toBeNull();
  });

  it('pans down the map for a point behind the rail', () => {
    // 500 is below the rail's top at 300: bring it to 300 − 24.
    expect(core.panOffset({ x: 100, y: 500 }, rect, 24)).toEqual({ x: 0, y: 224 });
  });

  it('pans the other way for a point above the top chrome', () => {
    expect(core.panOffset({ x: 100, y: 10 }, rect, 24)).toEqual({ x: 0, y: -74 });
  });

  it('pans sideways off either edge', () => {
    expect(core.panOffset({ x: -30, y: 150 }, rect, 24)).toEqual({ x: -54, y: 0 });
    expect(core.panOffset({ x: 400, y: 150 }, rect, 24)).toEqual({ x: 49, y: 0 });
  });

  it('centres on an axis too short for two margins', () => {
    expect(core.panOffset({ x: 100, y: 90 }, { left: 0, top: 60, right: 375, bottom: 100 }, 24))
      .toEqual({ x: 0, y: 10 });
  });

  it('answers null with no point or no rect', () => {
    expect(core.panOffset(null, rect, 24)).toBeNull();
    expect(core.panOffset({ x: 0, y: 0 }, null, 24)).toBeNull();
  });
});

describe('isInside', () => {
  it('includes the edges', () => {
    const rect = { left: 0, top: 0, right: 10, bottom: 10 };
    expect(core.isInside({ x: 10, y: 0 }, rect)).toBe(true);
    expect(core.isInside({ x: 11, y: 0 }, rect)).toBe(false);
    expect(core.isInside(null, rect)).toBe(false);
  });
});

describe('isVisible (SNOW-1354)', () => {
  const map = { left: 0, top: 60, right: 800, bottom: 600 };
  const panel = { left: 12, top: 12, right: 412, bottom: 400 };

  it('sees a dot beside the panel, above its bottom edge', () => {
    expect(core.isVisible({ x: 600, y: 200 }, map, [panel])).toBe(true);
  });

  it('hides a dot under the panel, or outside the map', () => {
    expect(core.isVisible({ x: 200, y: 200 }, map, [panel])).toBe(false);
    expect(core.isVisible({ x: 600, y: 30 }, map, [panel])).toBe(false);
    expect(core.isVisible(null, map, [panel])).toBe(false);
  });

  it('takes no covers, or a missing one, as nothing covering', () => {
    expect(core.isVisible({ x: 200, y: 200 }, map)).toBe(true);
    expect(core.isVisible({ x: 200, y: 200 }, map, [null])).toBe(true);
  });
});

describe('Centre on route (2026-10-31)', () => {
  it('frames the whole line with no point placed: its bounding box', () => {
    const line = [[7.2, 46.1], [7.0, 46.3], [7.5, 46.0, 2400]];
    expect(core.lineBounds(line)).toEqual([7.0, 46.0, 7.5, 46.3]);
    expect(core.lineBounds([[7, 46], ['x', 1]])).toEqual([7, 46, 7, 46]);
    expect(core.lineBounds([])).toBeNull();
    expect(core.lineBounds(null)).toBeNull();
  });

  it('aims at the placed point when there is one', () => {
    expect(core.centreTarget([7.1, 46.1], [[7, 46], [8, 46]])).toEqual([7.1, 46.1]);
  });

  it('aims half way along the line by distance, not at its middle vertex', () => {
    // Three of the four vertices bunch at the start; the middle vertex is
    // near it, the distance midpoint is half way to the far end.
    const line = [[7.0, 46.0], [7.001, 46.0], [7.002, 46.0], [8.0, 46.0]];
    const [lon, lat] = core.centreTarget(null, line);
    expect(lon).toBeCloseTo(7.5, 2);
    expect(lat).toBeCloseTo(46.0, 6);
    expect(core.centreTarget(null, [[7, 46], [8, 46]])[0]).toBeCloseTo(7.5, 6);
  });

  it('falls back to a lone point, and to nothing', () => {
    expect(core.centreTarget(null, [[7, 46]])).toEqual([7, 46]);
    expect(core.centreTarget(null, [])).toBeNull();
    expect(core.centreTarget(null, undefined)).toBeNull();
  });

  it('takes the desktop column off the left and the chrome off the top', () => {
    const canvas = { left: 0, top: 50, right: 1280, bottom: 760 };
    expect(core.columnRect(canvas, { right: 412, width: 400 }, 60)).toEqual({
      left: 412, top: 110, right: 1280, bottom: 760,
    });
    expect(core.columnRect(canvas, { right: 0, width: 0 }, 60).left).toBe(0);
  });

  it('offsets from the padded camera centre to the visible centre', () => {
    const canvas = { left: 0, top: 50, right: 1280, bottom: 760 };
    // Desktop: the column on the left, no camera padding.
    const desktop = { left: 412, top: 110, right: 1280, bottom: 760 };
    expect(core.centreOffset(canvas, desktop, null)).toEqual([206, 30]);
    // Phone: the sheet covers the foot, and the camera is already padded
    // for it, so only the difference is offset.
    const phone = { left: 0, top: 0, right: 390, bottom: 844 };
    const strip = { left: 0, top: 60, right: 390, bottom: 490 };
    expect(core.centreOffset(phone, strip, { bottom: 354 })).toEqual([0, 30]);
    expect(core.centreOffset(phone, null, null)).toEqual([0, 0]);
  });
});

describe('a kept line with gaps (SNOW-1732)', () => {
  /** Two stretches of one segment each, joined by a gap segment (1). */
  const GAPPED = {
    points: [[7.0, 46.0], [7.0, 46.002], [7.0, 46.01], [7.0, 46.012]],
    angles: [20, null, 35],
    gaps: [1],
  };

  it('puts no cursor dot or cursor line on a gap', () => {
    expect(core.cursorPoint(GAPPED, 1)).toBeNull();
    expect(core.cursorSegment(GAPPED, 1)).toBeNull();
    expect(core.cursorPoint(GAPPED, 0)).not.toBeNull();
    expect(core.cursorSegment(GAPPED, 2)).not.toBeNull();
  });

  it('gives a gap no middle, so a pointer never picks it', () => {
    const middles = core.segmentMidpoints(GAPPED);

    expect(middles[1]).toBeNull();
    expect(middles[0][1]).toBeCloseTo(46.001);
    expect(middles[2][1]).toBeCloseTo(46.011);
  });

  it('shares the kept length alone, none landing in the gap', () => {
    // Two 0.01° stretches with a 0.02° gap between them.
    const line = [[7.0, 46.0], [7.0, 46.01], [7.0, 46.03], [7.0, 46.04]];
    const middles = core.shareMidpoints(line, 2, [2]);

    expect(middles.map((m) => m[1])).toEqual([
      expect.closeTo(46.005), expect.closeTo(46.035),
    ]);
  });

  it('leaves a line with no breaks as it was', () => {
    const line = [[7.0, 46.0], [7.0, 46.04]];

    expect(core.shareMidpoints(line, 2, [])).toEqual(core.shareMidpoints(line, 2));
  });
});
