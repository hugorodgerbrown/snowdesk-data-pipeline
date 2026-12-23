/*
 * tests/js/test_route_edit_core.js — the route edit panel's pure half
 * (static/js/route_edit_core.js, SNOW-1536).
 *
 * Which end the panel opens on, where the cut opens, the changeovers read
 * off the legs, the clamp that always removes and keeps something, the
 * 150 m snap and what it refuses, the cut's metres for the server, the
 * Removing / Keeping figures (climb and descent summed, never netted, an
 * unknown for a stretch with no height), and the removed part of the line
 * the map draws dashed.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/elevation_profile_core.js';
import '../../static/js/route_edit_core.js';

const core = self.pwaRouteEditCore;
const { readProfile } = self.pwaElevationProfileCore;

/** Legs of a 40-segment route: climb 0–9, descend 10–29, climb 30–39. */
const LEGS = [
  { i: 1, from: 0, to: 9, climbing: true },
  { i: 2, from: 10, to: 29, climbing: false },
  { i: 3, from: 30, to: 39, climbing: true },
];

/**
 * A meridian track of `count` points 0.001° apart (~111 m), its heights
 * from `heights`.
 *
 * @param {Array<?number>} heights
 * @returns {Array<Array<?number>>}
 */
function meridian(heights) {
  return heights.map((e, i) => [7, 46 + i * 0.001, e]);
}

describe('initialSide', () => {
  it('offers the end nearer the point', () => {
    expect(core.initialSide(5, 40)).toBe('start');
    expect(core.initialSide(30, 40)).toBe('end');
  });

  it('offers the start with no point', () => {
    expect(core.initialSide(null, 40)).toBe('start');
  });
});

describe('initialBoundary', () => {
  it('opens at the placed point', () => {
    expect(core.initialBoundary(12, 40)).toBe(12);
  });

  it('opens 15% along with no point', () => {
    expect(core.initialBoundary(null, 40)).toBe(6);
  });
});

describe('changeovers', () => {
  it('names the top of each climb and the bottom of each descent', () => {
    expect(core.changeovers(LEGS)).toEqual([
      { boundary: 10, kind: 'top' },
      { boundary: 30, kind: 'bottom' },
    ]);
  });

  it('has none for one leg or none', () => {
    expect(core.changeovers([LEGS[0]])).toEqual([]);
    expect(core.changeovers([])).toEqual([]);
  });
});

describe('clampBoundary', () => {
  it('always removes a segment and keeps 100 m, a metre to spare', () => {
    // 40 segments over 1000 m: keeping 101 m means a cut at 875 m or less
    // from the start, or at 125 m or more from the end.
    expect(core.clampBoundary(0, 40, 'start', 1000)).toBe(1);
    expect(core.clampBoundary(40, 40, 'start', 1000)).toBe(35);
    expect(core.clampBoundary(0, 40, 'end', 1000)).toBe(5);
    expect(core.clampBoundary(40, 40, 'end', 1000)).toBe(39);
  });

  it('rounds a fractional boundary', () => {
    expect(core.clampBoundary(12.4, 40, 'start', 1000)).toBe(12);
  });

  it('measures the real length, not the segments, for a short last one', () => {
    // 1,017 m is 41 segments, the last 17 m. Four segments from boundary
    // 37 would keep only 92 m; the clamp stops at 36, which keeps 117 m.
    expect(core.clampBoundary(40, 41, 'start', 1017)).toBe(36);
    expect(1017 - core.cutMetres(36, 1017)).toBeGreaterThanOrEqual(core.MIN_KEPT_M);
    expect(core.clampBoundary(0, 41, 'end', 1017)).toBe(5);
    expect(core.cutMetres(5, 1017)).toBeGreaterThanOrEqual(core.MIN_KEPT_M);
    expect(core.clampBoundary(41, 41, 'end', 1017)).toBe(40);
  });

  it('has no cut for a route too short to keep 100 m', () => {
    expect(core.clampBoundary(2, 5, 'start', 110)).toBeNull();
    expect(core.canEdit(5, 110)).toBe(false);
    expect(core.canEdit(6, 130)).toBe(true);
  });
});

describe('snap', () => {
  // 40 segments over 1000 m: 25 m a boundary, so 150 m is six of them.
  const points = core.changeovers(LEGS);

  it('locks onto a changeover within 150 m', () => {
    expect(core.snap(15, points, 40, 1000, 'start', 1000)).toEqual({
      boundary: 10,
      snapped: { boundary: 10, kind: 'top' },
    });
  });

  it('moves freely beyond 150 m', () => {
    expect(core.snap(20, points, 40, 1000, 'start', 1000)).toEqual({ boundary: 20, snapped: null });
  });

  it('takes the nearer of two', () => {
    expect(core.snap(26, points, 40, 1000, 'end', 1000).snapped).toEqual({
      boundary: 30,
      kind: 'bottom',
    });
  });

  it('never snaps to a changeover that would keep less than 100 m', () => {
    // A top at boundary 37 of the 1,017 m route keeps 92 m from the start.
    const top = [{ boundary: 37, kind: 'top' }];
    expect(core.snap(36, top, 41, 1017, 'start', 1017)).toEqual({ boundary: 36, snapped: null });
    // From the end it keeps 925 m, and the snap takes it.
    expect(core.snap(36, top, 41, 1017, 'end', 1017).snapped).toEqual(top[0]);
  });

  it('refuses a changeover the side cannot cut at', () => {
    const edge = [{ boundary: 39, kind: 'top' }];
    expect(core.snap(37, edge, 40, 1000, 'start', 1000).snapped).toBeNull();
  });
});

describe('boundaryAt and cutMetres', () => {
  it('reads the nearest boundary off a share of the lane', () => {
    expect(core.boundaryAt(0.26, 40)).toBe(10);
    expect(core.boundaryAt(-1, 40)).toBe(0);
    expect(core.boundaryAt(2, 40)).toBe(40);
  });

  it('places a boundary at the walk stride, inside the line', () => {
    expect(core.cutMetres(10, 1000)).toBe(250);
    expect(core.cutMetres(50, 1000)).toBe(1000);
  });
});

describe('climbBetween', () => {
  const profile = readProfile(meridian([1000, 1100, 1050, 1200]));
  const leg = profile.runs[0][1].d;

  it('sums every rise and every drop, never netted', () => {
    const climb = core.climbBetween(profile, 0, profile.distanceM);
    expect(climb.ascentM).toBeCloseTo(250);
    expect(climb.descentM).toBeCloseTo(50);
  });

  it('interpolates both ends', () => {
    const climb = core.climbBetween(profile, leg / 2, leg * 1.5);
    expect(climb.ascentM).toBeCloseTo(50);
    expect(climb.descentM).toBeCloseTo(25);
  });

  it('is unknown, not flat, where there is no height', () => {
    const flat = readProfile(meridian([null, null, null]));
    expect(core.climbBetween(flat, 0, flat.distanceM)).toEqual({ ascentM: null, descentM: null });
  });
});

describe('split', () => {
  const profile = readProfile(meridian([1000, 1100, 1050, 1200, 1150]));

  it('removes the front when removing the start', () => {
    const { removing, keeping } = core.split(profile, 2, 4, 2000, 'start');
    expect(removing.distanceM).toBeCloseTo(1000);
    expect(keeping.distanceM).toBeCloseTo(1000);
    expect(removing.ascentM).toBeCloseTo(100);
    expect(removing.descentM).toBeCloseTo(50);
    expect(keeping.ascentM).toBeCloseTo(150);
    expect(keeping.descentM).toBeCloseTo(50);
  });

  it('removes the back when removing the end', () => {
    const { removing, keeping } = core.split(profile, 1, 4, 2000, 'end');
    expect(removing.distanceM).toBeCloseTo(1500);
    expect(keeping.distanceM).toBeCloseTo(500);
  });
});

describe('lift rides (SNOW-1736)', () => {
  // Four legs of one segment each: up 100, a ride up 300, down 200, up 50.
  const profile = readProfile(meridian([1000, 1100, 1400, 1200, 1250]));
  const leg = profile.runs[0][1].d;
  const up = [{ from_m: leg, to_m: 2 * leg }];
  const down = [{ from_m: 2 * leg, to_m: 3 * leg }];
  const total = (parts) => ({
    ascentM: parts.removing.ascentM + parts.keeping.ascentM,
    descentM: parts.removing.descentM + parts.keeping.descentM,
  });

  it('leaves a ride up out of the climb', () => {
    const climb = core.climbBetween(profile, 0, profile.distanceM, up);
    expect(climb.ascentM).toBeCloseTo(150);
    expect(climb.descentM).toBeCloseTo(200);
  });

  it('leaves a ride down out of the descent', () => {
    const climb = core.climbBetween(profile, 0, profile.distanceM, down);
    expect(climb.ascentM).toBeCloseTo(450);
    expect(climb.descentM).toBeCloseTo(0);
  });

  it('reads a stretch wholly on a ride as flat, not unknown', () => {
    expect(core.climbBetween(profile, leg * 1.2, leg * 1.8, up)).toEqual({
      ascentM: 0,
      descentM: 0,
    });
  });

  it.each([
    ['before the ride', 1],
    ['inside the ride', 1.5],
    ['after the ride', 3],
  ])('adds up to the climb without the ride, cut %s', (_label, at) => {
    ['start', 'end'].forEach((side) => {
      // Four segments, a boundary each leg: `at` legs along is at / 4 of N = 4.
      const parts = core.split(profile, at, 4, 2000, side, up);
      const sum = total(parts);
      expect(sum.ascentM).toBeCloseTo(150);
      expect(sum.descentM).toBeCloseTo(200);
    });
  });

  it('gives neither side any of a ride a cut falls inside', () => {
    const { removing, keeping } = core.split(profile, 1.5, 4, 2000, 'start', up);
    expect(removing.ascentM).toBeCloseTo(100);
    expect(keeping.ascentM).toBeCloseTo(50);
    expect(keeping.descentM).toBeCloseTo(200);
  });

  it('ignores a ride with no metres, and splits as before with none', () => {
    const plain = core.split(profile, 2, 4, 2000, 'start');
    const ignored = core.split(profile, 2, 4, 2000, 'start', [{ from: 1, to: 2 }]);
    expect(ignored).toEqual(plain);
    expect(total(plain).ascentM).toBeCloseTo(450);
  });
});

describe('a ride whose stations fall between terrain samples (SNOW-1736)', () => {
  // track/render.py `build_track_render` for four ascending points
  // ~111 m apart (2000, 2050, 2150, 2200 m) on 25 m terrain samples and a
  // ride from 60 m to 270 m: the render geometry, with the two stations
  // inserted as vertices 3 and 14 (track/lift_wire.py `with_ride_stations`).
  // tests/routes/test_track_render.py pins the same render and its sheet
  // climb, 51.6 m.
  const GEOMETRY = [
    [7.0, 46.0, 2000.0], [7.0, 46.000225, 2011.2], [7.0, 46.00045, 2022.5],
    [7.0, 46.00054, 2027.0], [7.0, 46.000674, 2033.7], [7.0, 46.000899, 2045.0],
    [7.0, 46.001, 2052.8], [7.0, 46.001124, 2062.4], [7.0, 46.001349, 2084.9],
    [7.0, 46.001574, 2107.4], [7.0, 46.001799, 2129.9], [7.0, 46.002, 2148.9],
    [7.0, 46.002023, 2151.2], [7.0, 46.002248, 2162.4], [7.0, 46.002428, 2171.4],
    [7.0, 46.002473, 2173.7], [7.0, 46.002698, 2184.9], [7.0, 46.003, 2196.1],
  ];
  const SHEET_ASCENT_M = 51.6;
  const profile = readProfile(GEOMETRY);
  // route_profile.js `read`: a ride's metres are its station vertices'.
  const ride = [{ from_m: profile.runs[0][3].d, to_m: profile.runs[0][14].d }];
  const N = 100;

  it('adds up to the sheet climb within 1 m wherever the cut falls', () => {
    for (let boundary = 1; boundary < N; boundary += 1) {
      ['start', 'end'].forEach((side) => {
        const { removing, keeping } = core.split(profile, boundary, N, 333.6, side, ride);
        expect(Math.abs(removing.ascentM + keeping.ascentM - SHEET_ASCENT_M)).toBeLessThan(1);
        expect(removing.descentM + keeping.descentM).toBeCloseTo(0);
      });
    }
  });

  it('gives neither side any of the ride a cut falls inside', () => {
    // Boundary 45 of 100 is ~150 m along, mid-ride.
    const { removing, keeping } = core.split(profile, 45, N, 333.6, 'start', ride);
    expect(removing.ascentM).toBeCloseTo(2027.0 - 2000.0);
    expect(keeping.ascentM).toBeCloseTo(2196.1 - 2171.4);
  });
});

describe('sliceLine', () => {
  const line = meridian([0, 0, 0, 0]);
  const leg = readProfile(line).runs[0][1].d;

  it('cuts between two distances, ends interpolated', () => {
    const part = core.sliceLine(line, leg / 2, leg * 2);
    expect(part).toHaveLength(3);
    expect(part[0][1]).toBeCloseTo(46.0005, 6);
    expect(part[2][1]).toBeCloseTo(46.002, 6);
  });

  it('answers nothing for an empty window or a short line', () => {
    expect(core.sliceLine(line, 50, 50)).toEqual([]);
    expect(core.sliceLine([[7, 46]], 0, 10)).toEqual([]);
  });
});

describe('a kept line with gaps (SNOW-1732)', () => {
  // Two stretches: segments 0–3 (90 m), the gap segment 4, then 5–8 (80 m).
  const layout = { gaps: [4], endsM: [90, 170] };

  it('counts a cut in kept metres from the stretch it sits in', () => {
    expect(core.cutMetres(2, 170, layout)).toBe(50);
    // The stretch's last segment is short: kept inside its 90 m.
    expect(core.cutMetres(4, 170, layout)).toBe(90);
    // Either side of the gap segment is the same place.
    expect(core.cutMetres(5, 170, layout)).toBe(90);
    expect(core.cutMetres(7, 170, layout)).toBe(140);
    expect(core.cutMetres(9, 170, layout)).toBe(170);
  });

  it('cuts a line with no gaps as before', () => {
    expect(core.cutMetres(10, 1000, { gaps: [], endsM: [1000] })).toBe(250);
    expect(core.cutMetres(10, 1000)).toBe(250);
  });

  it('previews the metres Apply sends, not the share of segments', () => {
    // Boundary 7 is 7/9 of the segments (~132 m), but Apply sends 140 m.
    expect(core.previewMetres(7, 9, 170, layout)).toBe(140);
    expect(core.previewMetres(7, 9, 170, layout)).toBe(core.cutMetres(7, 170, layout));
    // A line with no gap keeps its share-of-segments reading.
    expect(core.previewMetres(2, 4, 2000)).toBe(1000);
    expect(core.previewMetres(2, 4, 2000, { gaps: [], endsM: [2000] })).toBe(1000);
  });

  it('sizes Removing and Keeping from the metres Apply sends', () => {
    const flat = readProfile([[7, 46, 0], [7, 46.001, 0], [7, 46.002, 0]]);
    const lineM = flat.distanceM;
    const gapped = { gaps: [4], endsM: [lineM * 0.6, lineM] };
    const cutM = core.cutMetres(2, lineM, gapped);
    const { removing, keeping } = core.split(flat, 2, 9, lineM, 'start', [], gapped);
    expect(removing.distanceM).toBeCloseTo(cutM);
    expect(keeping.distanceM).toBeCloseTo(lineM - cutM);
  });

  it('clamps to the kept metres the server will see', () => {
    // Removing the end keeps the cut itself: by strides alone boundary 5
    // would read 125 m, but it keeps the first stretch's 90 m; 6 keeps 115.
    expect(core.clampBoundary(0, 9, 'end', 170, layout)).toBe(6);
    expect(core.clampBoundary(0, 9, 'end', 170)).toBe(5);
  });

  it('never slices the removed part across a gap', () => {
    // Two stretches of two points each, ~111 m long, far apart.
    const line = [[7, 46, 0], [7, 46.001, 0], [7, 46.01, 0], [7, 46.011, 0]];
    const leg = readProfile(line.slice(0, 2)).distanceM;
    const lines = core.sliceLines(line, leg / 2, leg * 1.5, [2]);

    expect(lines).toHaveLength(2);
    expect(lines[0][0][1]).toBeCloseTo(46.0005, 6);
    expect(lines[0][1][1]).toBeCloseTo(46.001, 6);
    expect(lines[1][0][1]).toBeCloseTo(46.01, 6);
    expect(lines[1][1][1]).toBeCloseTo(46.0105, 6);
  });

  it('slices a line with no breaks as sliceLine does', () => {
    const line = meridian([0, 0, 0, 0]);

    expect(core.sliceLines(line, 50, 200)).toEqual([core.sliceLine(line, 50, 200)]);
  });
});
