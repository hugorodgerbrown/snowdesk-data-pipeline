/*
 * tests/js/test_route_legs_core.js — a saved route as its legs and its
 * transitions (static/js/route_legs_core.js, SNOW-1017).
 *
 * The facts worth holding here: each leg is sliced from the route's OWN
 * coordinates by its point indices, so an unsampled route still draws as
 * legs; a pending share draws like any other, named by its token
 * (SNOW-1218); a route of n legs has n − 1
 * numbered markers in track order; a slope segment takes the number of the
 * leg it lies in; and the selection's opacity expression matches one leg
 * of one route, falling back to a plain number when nothing is open.
 *
 * map.js's wiring of these — the layers, the filters, the dimming — is
 * tests/js/test_map_route_leg_layers.js.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { beforeAll, describe, expect, it } from 'vitest';

const MAIN_CSS = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)), '../../src/css/main.css',
);

let core;

beforeAll(async () => {
  await import('../../static/js/slope_classes_core.js');
  await import('../../static/js/route_slope_core.js');
  await import('../../static/js/route_lifts_core.js');
  await import('../../static/js/route_legs_core.js');
  core = globalThis.pwaRouteLegsCore;
});

/** Seven coordinates up and down: 0-3 climb, 3-6 descend. */
const COORDINATES = [
  [7.0, 46.0, 1500],
  [7.0, 46.001, 1550],
  [7.0, 46.002, 1600],
  [7.0, 46.003, 1650],
  [7.0, 46.004, 1600],
  [7.0, 46.005, 1550],
  [7.0, 46.006, 1500],
];

/** Two legs, in both index spaces. */
const LEGS = [
  { i: 1, from: 0, to: 1, climbing: true, point_from: 0, point_to: 3 },
  { i: 2, from: 2, to: 3, climbing: false, point_from: 3, point_to: 6 },
];

/**
 * A routes FeatureCollection holding one route.
 *
 * @param {object} [properties] Properties merged over an owned route's.
 * @returns {object}
 */
function routes(properties = {}) {
  return {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: COORDINATES },
        properties: { uuid: 'r-1', legs: LEGS, ...properties },
      },
    ],
  };
}

describe('legCollection', () => {
  it('draws one line per leg, sliced from the route with the seam shared', () => {
    const features = core.legCollection(routes()).features;

    expect(features).toHaveLength(2);
    expect(features[0].geometry.coordinates).toEqual(COORDINATES.slice(0, 4));
    expect(features[1].geometry.coordinates).toEqual(COORDINATES.slice(3, 7));
    expect(features.map((f) => f.properties)).toEqual([
      { uuid: 'r-1', i: 1, climbing: true },
      { uuid: 'r-1', i: 2, climbing: false },
    ]);
  });

  it('draws an unsampled route from its point indices alone', () => {
    // No `slope` at all: a leg is a fact about the geometry.
    const fc = routes();
    delete fc.features[0].properties.slope;

    expect(core.legCollection(fc).features).toHaveLength(2);
  });

  it('marks the legs of a route with slope segments as sampled', () => {
    // The map hides a sampled leg's core from z14, where its segments
    // take over; an unsampled leg (above) carries no flag and keeps it.
    const slope = {
      points: [[7.0, 46.0], [7.0, 46.002], [7.0, 46.004], [7.0, 46.005], [7.0, 46.006]],
      angles: [20.0, 20.0, 20.0, 20.0],
    };
    const features = core.legCollection(routes({ slope })).features;

    expect(features.map((f) => f.properties.sampled)).toEqual([true, true]);
  });

  it('draws a pending share like any route, named by its token (SNOW-1218)', () => {
    const fc = routes({ pending: true, uuid: undefined, token: 'tok' });
    const features = core.legCollection(fc).features;

    expect(features).toHaveLength(2);
    expect(features.map((f) => f.properties.token)).toEqual(['tok', 'tok']);
    expect(features.every((f) => !('uuid' in f.properties))).toBe(true);
  });

  it('skips a leg without point indices, as an older payload sends', () => {
    const fc = routes({
      legs: [{ i: 1, from: 0, to: 3, climbing: true }],
    });

    expect(core.legCollection(fc).features).toEqual([]);
  });

  it('skips a leg whose indices run past the geometry', () => {
    const fc = routes({
      legs: [{ i: 1, from: 0, to: 3, climbing: true, point_from: 0, point_to: 40 }],
    });

    expect(core.legCollection(fc).features).toEqual([]);
  });

  it('is an empty collection for no payload at all', () => {
    expect(core.legCollection(null)).toEqual({ type: 'FeatureCollection', features: [] });
  });
});

describe('legCollection on a lift-served day', () => {
  /** A ride from coordinate 1 to 2, inside the climbing leg (0-3). */
  const RIDE = { i: 1, from: 0, to: 0, point_from: 1, point_to: 2, kind: 'gondola' };

  it('stops a leg at the bottom station and starts it again at the top', () => {
    const features = core.legCollection(routes({ lift_ranges: [RIDE] })).features;

    expect(features).toHaveLength(2);
    expect(features[0].geometry).toEqual({
      type: 'MultiLineString',
      coordinates: [COORDINATES.slice(0, 2), COORDINATES.slice(2, 4)],
    });
    expect(features[0].properties).toMatchObject({ i: 1, climbing: true });
    // The descending leg rides nothing and is drawn whole.
    expect(features[1].geometry).toEqual({ type: 'LineString', coordinates: COORDINATES.slice(3) });
  });

  it('draws no line for a leg that is one ride from end to end', () => {
    const whole = { ...RIDE, point_from: 0, point_to: 3 };
    const features = core.legCollection(routes({ lift_ranges: [whole] })).features;

    expect(features.map((f) => f.properties.i)).toEqual([2]);
  });

  it('keeps a leg whole when the lifts core is not loaded', () => {
    const saved = self.pwaRouteLiftsCore;
    delete self.pwaRouteLiftsCore;
    try {
      const features = core.legCollection(routes({ lift_ranges: [RIDE] })).features;

      expect(features[0].geometry.type).toBe('LineString');
    } finally {
      self.pwaRouteLiftsCore = saved;
    }
  });
});

describe('transitionCollection', () => {
  it('marks legs − 1 transitions, numbered in track order', () => {
    const three = [
      { i: 1, from: 0, to: 0, climbing: true, point_from: 0, point_to: 2 },
      { i: 2, from: 1, to: 1, climbing: false, point_from: 2, point_to: 4 },
      { i: 3, from: 2, to: 2, climbing: true, point_from: 4, point_to: 6 },
    ];

    const features = core.transitionCollection(routes({ legs: three })).features;

    expect(features.map((f) => f.properties.n)).toEqual([1, 2]);
    expect(features.map((f) => f.geometry.coordinates)).toEqual([
      [7.0, 46.002],
      [7.0, 46.004],
    ]);
    expect(features.every((f) => f.properties.uuid === 'r-1')).toBe(true);
  });

  it('carries the direction of the leg each transition opens', () => {
    const features = core.transitionCollection(routes()).features;

    expect(features.map((f) => f.properties.climbing)).toEqual([false]);
  });

  it('marks nothing on a single-leg route', () => {
    const one = [{ i: 1, from: 0, to: 3, climbing: true, point_from: 0, point_to: 6 }];

    expect(core.transitionCollection(routes({ legs: one })).features).toEqual([]);
  });

  it('marks a pending share like any route, named by its token', () => {
    const fc = routes({ pending: true, uuid: undefined, token: 'tok' });
    const features = core.transitionCollection(fc).features;

    expect(features).toHaveLength(1);
    expect(features[0].properties).toEqual({ n: 1, climbing: false, token: 'tok' });
  });
});

describe('slopeSegmentCollection', () => {
  /** Four segments, two in each leg; the last has no terrain answer. */
  const SLOPE = {
    points: [[7.0, 46.0], [7.0, 46.002], [7.0, 46.004], [7.0, 46.005], [7.0, 46.006]],
    angles: [52.0, 20.0, 36.0, null],
  };

  it('holds every segment, each tagged with its leg', () => {
    const features = core.slopeSegmentCollection(routes({ slope: SLOPE })).features;

    expect(features).toHaveLength(4);
    expect(features.map((f) => f.properties.i)).toEqual([1, 1, 2, 2]);
    expect(features.map((f) => f.properties.climbing)).toEqual([true, true, false, false]);
    expect(features.map((f) => f.properties.slope_class)).toEqual([5, 0, 2, undefined]);
    expect(features[3].properties.unknown).toBe(true);
    expect(features[3].geometry.coordinates).toEqual([[7.0, 46.005], [7.0, 46.006]]);
  });

  it('leaves a segment on a legless route untagged', () => {
    // A sampled route `detect_legs` found no leg in (missing elevations)
    // is drawn flat, so no selection can dim it.
    const features = core.slopeSegmentCollection(routes({ slope: SLOPE, legs: undefined })).features;

    expect(features).toHaveLength(4);
    for (const feature of features) {
      expect(feature.properties).not.toHaveProperty('climbing');
      expect(feature.properties).not.toHaveProperty('i');
    }
  });

  it('leaves a segment untagged when the legs cannot be sliced', () => {
    // A pre-SNOW-1017 cached payload: legs without point indices, so the
    // route is drawn flat and its segments go with it.
    const stale = LEGS.map(({ point_from: _f, point_to: _t, ...rest }) => rest);
    const features = core.slopeSegmentCollection(routes({ slope: SLOPE, legs: stale })).features;

    expect(features.every((f) => !('i' in f.properties))).toBe(true);
  });

  it('holds nothing for an unsampled route', () => {
    expect(core.slopeSegmentCollection(routes()).features).toEqual([]);
  });

  it('leaves out every segment on a lift ride', () => {
    // A ride over segments 1-2: the steepness under a gondola is not the
    // ride's, so the lift keeps its leg line and teal lift line instead.
    const lift = { i: 1, from: 1, to: 2, point_from: 1, point_to: 5, kind: 'gondola' };
    const features = core.slopeSegmentCollection(
      routes({ slope: SLOPE, lift_ranges: [lift] }),
    ).features;

    expect(features).toHaveLength(2);
    expect(features.map((f) => f.properties.slope_class)).toEqual([5, undefined]);
    expect(features[1].properties.unknown).toBe(true);
  });

  it('keeps every segment when the lifts core is not loaded', () => {
    const saved = self.pwaRouteLiftsCore;
    delete self.pwaRouteLiftsCore;
    try {
      const lift = { i: 1, from: 1, to: 2, point_from: 1, point_to: 5 };
      const fc = routes({ slope: SLOPE, lift_ranges: [lift] });

      expect(core.slopeSegmentCollection(fc).features).toHaveLength(4);
    } finally {
      self.pwaRouteLiftsCore = saved;
    }
  });

  it('holds a pending share\'s segments, named by its token', () => {
    const fc = routes({ slope: SLOPE, pending: true, uuid: undefined, token: 'tok' });
    const features = core.slopeSegmentCollection(fc).features;

    expect(features).toHaveLength(4);
    expect(features.every((f) => f.properties.token === 'tok')).toBe(true);
  });
});

describe('hasDrawableLegs', () => {
  it('is true when every leg slices the geometry', () => {
    expect(core.hasDrawableLegs(routes().features[0])).toBe(true);
  });

  it('is false for legs without point indices, as an older payload sends', () => {
    const feature = routes({ legs: [{ i: 1, from: 0, to: 3, climbing: true }] }).features[0];

    expect(core.hasDrawableLegs(feature)).toBe(false);
  });

  it('is false when any one leg cannot be sliced — all or nothing', () => {
    const legs = [LEGS[0], { ...LEGS[1], point_to: 40 }];

    expect(core.hasDrawableLegs(routes({ legs }).features[0])).toBe(false);
  });

  it('is false for non-integer indices and for no legs at all', () => {
    const fractional = [{ ...LEGS[0], point_to: 2.5 }];

    expect(core.hasDrawableLegs(routes({ legs: fractional }).features[0])).toBe(false);
    expect(core.hasDrawableLegs(routes({ legs: [] }).features[0])).toBe(false);
    expect(core.hasDrawableLegs(null)).toBe(false);
  });
});

describe('withDrawableLegs', () => {
  it('removes undrawable legs from a copy and leaves the payload alone', () => {
    const fc = routes({ legs: [{ i: 1, from: 0, to: 3, climbing: true }] });

    const copy = core.withDrawableLegs(fc);

    expect(copy.features[0].properties).not.toHaveProperty('legs');
    expect(copy.features[0].properties.uuid).toBe('r-1');
    // The rail reads its legs from the original.
    expect(fc.features[0].properties.legs).toHaveLength(1);
  });

  it('hands a drawable route through as the same object', () => {
    const fc = routes();

    expect(core.withDrawableLegs(fc).features[0]).toBe(fc.features[0]);
  });

  it('hands a route with no legs through as the same object', () => {
    const fc = routes();
    delete fc.features[0].properties.legs;

    expect(core.withDrawableLegs(fc).features[0]).toBe(fc.features[0]);
  });

  it('passes a missing payload straight through', () => {
    expect(core.withDrawableLegs(null)).toBeNull();
  });
});

describe('the colours', () => {
  it('mirror the rail\'s two tokens', () => {
    // The map line and the rail below it are one drawing of one route; a
    // leg in two different fuchsias would read as two different things.
    const css = readFileSync(MAIN_CSS, 'utf8');

    expect(css).toMatch(new RegExp(`--color-route-rail-climb:\\s*${core.LEG_CLIMB_COLOUR}`));
    expect(css).toMatch(new RegExp(`--color-route-rail-descent:\\s*${core.LEG_DESCENT_COLOUR}`));
  });

  it('paint a climb slate and a descent in the route\'s fuchsia (SNOW-1019)', () => {
    // Swapped to match the rail mockup. The climb stays dashed on the map,
    // which is the cue for a reader who cannot tell the two apart.
    expect(core.LEG_CLIMB_COLOUR).toBe('#64748b');
    expect(core.LEG_DESCENT_COLOUR).toBe('#c026d3');
  });

  it('give an SAC tour its own blues, mirrored in main.css (SNOW-1307)', () => {
    // A tour's line and its profile are one drawing too, and neither may
    // share a colour with the reader's own routes, which they drowned out.
    const css = readFileSync(MAIN_CSS, 'utf8');

    expect(css).toMatch(new RegExp(`--color-sac-climb:\\s*${core.SAC_CLIMB_COLOUR}`));
    expect(css).toMatch(new RegExp(`--color-sac-descent:\\s*${core.SAC_DESCENT_COLOUR}`));
    const own = [core.LEG_CLIMB_COLOUR, core.LEG_DESCENT_COLOUR];
    expect(own).not.toContain(core.SAC_CLIMB_COLOUR);
    expect(own).not.toContain(core.SAC_DESCENT_COLOUR);
  });
});

describe('a kept line with gaps (SNOW-1732)', () => {
  /** Two stretches far apart: 0-2 and 3-5. */
  const GAPPED = [
    [7.0, 46.0, 1500],
    [7.0, 46.001, 1550],
    [7.0, 46.002, 1600],
    [7.1, 46.0, 2500],
    [7.1, 46.001, 2450],
    [7.1, 46.002, 2400],
  ];
  const GAPPED_LEGS = [
    { i: 1, from: 0, to: 1, climbing: true, point_from: 0, point_to: 2 },
    { i: 2, from: 3, to: 4, climbing: false, point_from: 3, point_to: 5 },
  ];
  /** Five segments: two, the gap, two. */
  const GAPPED_SLOPE = {
    points: [[7.0, 46.0], [7.0, 46.001], [7.0, 46.002], [7.1, 46.0], [7.1, 46.001], [7.1, 46.002]],
    angles: [20.0, 21.0, null, 30.0, 31.0],
    gaps: [2],
  };

  function gapped(properties = {}) {
    return {
      type: 'FeatureCollection',
      features: [{
        type: 'Feature',
        geometry: { type: 'LineString', coordinates: GAPPED },
        properties: { uuid: 'g-1', legs: GAPPED_LEGS, breaks: [3], ...properties },
      }],
    };
  }

  it('draws the flat line as one line per stretch, none across the gap', () => {
    const [feature] = core.withDrawableLegs(gapped()).features;

    expect(feature.geometry).toEqual({
      type: 'MultiLineString',
      coordinates: [GAPPED.slice(0, 3), GAPPED.slice(3)],
    });
  });

  it('reads breaks that MapLibre handed back JSON-encoded', () => {
    const [feature] = core.withDrawableLegs(gapped({ breaks: '[3]' })).features;

    expect(feature.geometry.type).toBe('MultiLineString');
    expect(core.breaksOf({ breaks: 'not json' })).toEqual([]);
  });

  it('leaves a line with no gap exactly as it was', () => {
    const fc = routes();
    expect(core.withDrawableLegs(fc).features[0]).toBe(fc.features[0]);
  });

  it('draws each leg on its own stretch', () => {
    const features = core.legCollection(gapped()).features;

    expect(features.map((f) => f.geometry.coordinates)).toEqual([
      GAPPED.slice(0, 3),
      GAPPED.slice(3),
    ]);
  });

  it('never draws the gap segment', () => {
    const features = core.slopeSegmentCollection(gapped({ slope: GAPPED_SLOPE })).features;

    expect(features).toHaveLength(4);
    expect(features.map((f) => f.properties.i)).toEqual([1, 1, 2, 2]);
  });

  it('splits coordinates at breaks, dropping a stretch too short to draw', () => {
    expect(core.splitAtBreaks(GAPPED, [3])).toEqual([GAPPED.slice(0, 3), GAPPED.slice(3)]);
    expect(core.splitAtBreaks(GAPPED, [])).toEqual([GAPPED]);
    expect(core.splitAtBreaks(GAPPED, [5])).toEqual([GAPPED.slice(0, 5)]);
    expect(core.gapsOf(JSON.stringify(GAPPED_SLOPE))).toEqual([2]);
    expect(core.gapsOf(null)).toEqual([]);
  });
});
