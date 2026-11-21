/*
 * tests/js/test_route_point_card_core.js — the point card's pure half
 * (static/js/route_point_card_core.js, SNOW-1064).
 *
 * The track word's edges at 5/15/25/35° and the ground word's at
 * 5/30/35/40°; the track scale agreeing with the wheel's inner-ring
 * steps; every headline family and its edges at 45° and 135° from
 * downhill; the "turning" case; flat, unsampled and pre-SNOW-976 ground;
 * the gradient read off the profile and stopped at a leg's ends, checked
 * against the Backside track's real figures; a turn's two ends, which
 * line it crossed, and the kind it makes (SNOW-1069; never turn or
 * switchback since SNOW-1094), checked against the Col de la Chaux
 * zig-zag; a turn's side read from its ends, not its chord (SNOW-1094);
 * and `reading` building both lines and the wheel's accessible name from
 * a strings object.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/elevation_profile_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/aspect_wheel_core.js';
import '../../static/js/route_point_card_core.js';

import backside from './fixtures/mont-fort-backside.json';
import zigzag from './fixtures/col-de-la-chaux-zigzag.json';

const core = self.pwaRoutePointCardCore;
const { readProfile } = self.pwaElevationProfileCore;

/** The English strings the partial's template renders. */
const STRINGS = {
  label: "Skier's track: %(headline)s; Terrain slope: %(ground)s",
  join: '%(before)s · %(after)s',
  'label-join': '%(before)s, %(after)s',
  'compass-0': 'N',
  'compass-1': 'NE',
  'compass-2': 'E',
  'compass-3': 'SE',
  'compass-4': 'S',
  'compass-5': 'SW',
  'compass-6': 'W',
  'compass-7': 'NW',
  'heading-pair': '%(first)s → %(second)s',
  'label-heading-pair': '%(first)s to %(second)s',
  'kind-ascent': 'Ascent',
  'kind-descent': 'Descent',
  'kind-traverse': 'Traverse',
  'kind-fall-line': 'Fall line',
  'headline-level': 'Level',
  'headline-no-height': 'No height data',
  'with-band': '%(text)s · %(band)s',
  'label-with-band': '%(text)s, %(band)s',
  'band-under': 'under %(high)s°',
  'band-range': '%(low)s–%(high)s°',
  'band-over': '%(low)s°+',
  'label-band-under': 'under %(high)s degrees',
  'label-band-range': '%(low)s to %(high)s degrees',
  'label-band-over': '%(low)s degrees or more',
  'ground-flat': 'Flat',
  'ground-moderate': 'Moderate',
  'ground-steep': 'Steep',
  'ground-very-steep': 'Very steep',
  'ground-extremely-steep': 'Extremely steep',
  'ground-unknown': 'No terrain data',
  'ground-falling-left': "%(ground)s, falling skier's left",
  'ground-falling-right': "%(ground)s, falling skier's right",
  'ground-falling-left-then-right': "%(ground)s, falling skier's left, then right",
  'ground-falling-right-then-left': "%(ground)s, falling skier's right, then left",
};

/**
 * A straight 25 m path heading `deg`, near Verbier.
 *
 * @param {number} deg The compass bearing.
 * @returns {Array<Array<number>>} Two points.
 */
function pathHeading(deg) {
  const rad = (deg * Math.PI) / 180;
  const start = [7.2, 46];
  const dLat = (25 * Math.cos(rad)) / 111320;
  const dLon = (25 * Math.sin(rad)) / (111320 * Math.cos((46 * Math.PI) / 180));
  return [start, [start[0] + dLon, start[1] + dLat]];
}

/**
 * A two-step path that heads `first`, then `last`, 12.5 m each, near
 * Verbier.
 *
 * @param {number} first The first step's bearing.
 * @param {number} last The last step's bearing.
 * @returns {Array<Array<number>>} Three points.
 */
function pathTurning(first, last) {
  const [a, b] = pathHeading(first);
  const mid = [a[0] + (b[0] - a[0]) / 2, a[1] + (b[1] - a[1]) / 2];
  const [c, d] = pathHeading(last);
  return [a, mid, [mid[0] + (d[0] - c[0]) / 2, mid[1] + (d[1] - c[1]) / 2]];
}

/**
 * A rising-then-falling track: `count` points, 5 m of height apart.
 *
 * @param {number} count How many points.
 * @returns {Array<Array<number>>} `[lon, lat, ele]` points.
 */
function track(count) {
  const half = Math.floor(count / 2);
  return Array.from({ length: count }, (_, i) => [
    7.4 + i / 10000,
    46.1,
    i <= half ? 1500 + i * 5 : 1500 + half * 5 - (i - half) * 5,
  ]);
}

describe('trackWord', () => {
  it.each([
    [0, 'level'],
    [-4.9, 'level'],
    [-5, 'gentle'],
    [-14.9, 'gentle'],
    [-15, 'steady'],
    [-24.9, 'steady'],
    [-25, 'stiff'],
    [-34.9, 'stiff'],
    [-35, 'very-stiff'],
    [-62, 'very-stiff'],
  ])('reads a %s° descent as %s', (gradient, word) => {
    expect(core.trackWord(gradient)).toBe(word);
  });

  // Skin tracks live under 20°, so a climb has bounds of its own.
  it.each([
    [4.9, 'level'],
    [5, 'gentle'],
    [9.9, 'gentle'],
    [10, 'steady'],
    [14.9, 'steady'],
    [15, 'stiff'],
    [19.9, 'stiff'],
    [20, 'very-stiff'],
    [36, 'very-stiff'],
  ])('reads a %s° climb as %s', (gradient, word) => {
    expect(core.trackWord(gradient)).toBe(word);
  });

  it('has no word for an unknown gradient', () => {
    expect(core.trackWord(null)).toBeNull();
    expect(core.trackWord(Number.NaN)).toBeNull();
  });

  it('shares its bounds with the wheel’s inner ring', () => {
    expect(core.TRACK_BOUNDS).toEqual(self.pwaAspectWheelCore.TRACK_BOUNDS);
  });

  it('names the same step as the wheel', () => {
    [-40, -30, -20, -10, -2, 0, 3, 7, 12, 17, 22].forEach((gradient) => {
      const words = ['level', 'gentle', 'steady', 'stiff', 'very-stiff'];
      expect(core.trackWord(gradient)).toBe(words[self.pwaAspectWheelCore.trackStep(gradient)]);
    });
  });
});

describe('trackBand', () => {
  it.each([
    [2, { low: null, high: 5 }],
    [-2, { low: null, high: 5 }],
    [12, { low: 10, high: 15 }],
    [-12, { low: 5, high: 15 }],
    [22, { low: 20, high: null }],
    [-22, { low: 15, high: 25 }],
    [-40, { low: 35, high: null }],
  ])('bands a %s° track as %o', (gradient, band) => {
    expect(core.trackBand(gradient)).toEqual(band);
  });

  it('has no band for an unknown gradient', () => {
    expect(core.trackBand(null)).toBeNull();
  });
});

describe('groundBand', () => {
  it.each([
    [3, { low: null, high: 5 }],
    [29.9, { low: 5, high: 30 }],
    [30, { low: 30, high: 35 }],
    [37, { low: 35, high: 40 }],
    [52, { low: 40, high: null }],
  ])('bands %s° ground as %o', (angle, band) => {
    expect(core.groundBand(angle)).toEqual(band);
  });

  it('has no band for an unknown angle', () => {
    expect(core.groundBand(undefined)).toBeNull();
  });
});

describe('groundWord', () => {
  it.each([
    [0, 'flat'],
    [4.9, 'flat'],
    [5, 'moderate'],
    [29.9, 'moderate'],
    [30, 'steep'],
    [34.9, 'steep'],
    [35, 'very-steep'],
    [39.9, 'very-steep'],
    [40, 'extremely-steep'],
  ])('reads %s° ground as %s', (angle, word) => {
    expect(core.groundWord(angle)).toBe(word);
  });

  it('has no word for unknown ground', () => {
    expect(core.groundWord(null)).toBeNull();
  });
});

describe('angleBetween', () => {
  it('measures the short way round', () => {
    expect(core.angleBetween(10, 350)).toBe(20);
    expect(core.angleBetween(90, 270)).toBe(180);
    expect(core.angleBetween(45, 45)).toBe(0);
  });
});

describe('headingDeg', () => {
  it('reads the chord from first point to last', () => {
    expect(core.headingDeg(pathHeading(102))).toBeCloseTo(102, 0);
  });

  it('has no heading for a path with no length', () => {
    expect(core.headingDeg([[7, 46], [7, 46]])).toBeNull();
    expect(core.headingDeg(null)).toBeNull();
  });
});

describe('fallSide', () => {
  it('reads a clockwise fall as the skier’s right', () => {
    expect(core.fallSide(0, 90)).toBe('right');
    expect(core.fallSide(0, 270)).toBe('left');
    expect(core.fallSide(350, 20)).toBe('right');
    expect(core.fallSide(10, 300)).toBe('left');
  });
});

describe('headline', () => {
  // The ground falls to the east (90°) at 33°.
  const ASPECT = 90;
  const ANGLE = 33;

  it('reads within 45° of downhill as a fall line descent', () => {
    expect(core.headline(90, ASPECT, -37, 42)).toEqual({ key: 'fall-descent', steepness: 'very-stiff', side: null });
    expect(core.headline(134.9, ASPECT, -20, ANGLE)).toEqual({ key: 'fall-descent', steepness: 'steady', side: null });
  });

  it('reads within 45° of uphill as a fall line climb', () => {
    expect(core.headline(270, ASPECT, 22, ANGLE)).toEqual({ key: 'fall-climb', steepness: 'very-stiff', side: null });
    expect(core.headline(225.1, ASPECT, 8, ANGLE)).toEqual({ key: 'fall-climb', steepness: 'gentle', side: null });
  });

  it('reads 45° and 135° themselves as traverses', () => {
    expect(core.headline(135, ASPECT, -10, ANGLE).key).toBe('descending-traverse');
    expect(core.headline(225, ASPECT, 10, ANGLE).key).toBe('rising-traverse');
  });

  it('picks a traverse’s direction from the gradient', () => {
    // The mockup's point B: heading 113° across ground falling north.
    expect(core.headline(113, 0, 13.3, 32.7)).toEqual({ key: 'rising-traverse', steepness: 'steady', side: 'left' });
    expect(core.headline(0, ASPECT, -6, ANGLE)).toEqual({ key: 'descending-traverse', steepness: 'gentle', side: 'right' });
    expect(core.headline(0, ASPECT, 2, ANGLE)).toEqual({ key: 'level-traverse', steepness: null, side: 'right' });
  });

  it('says turning when the gradient disagrees with the heading', () => {
    expect(core.headline(90, ASPECT, 6, ANGLE)).toEqual({ key: 'climb-turning', steepness: 'gentle', side: null });
    expect(core.headline(270, ASPECT, -12, ANGLE)).toEqual({ key: 'descent-turning', steepness: 'gentle', side: null });
  });

  it('reads the track alone on flat or unsampled ground', () => {
    expect(core.headline(90, null, -8, 3)).toEqual({ key: 'descent', steepness: 'gentle', side: null });
    expect(core.headline(90, null, 18, null)).toEqual({ key: 'climb', steepness: 'stiff', side: null });
    expect(core.headline(90, null, 1, null)).toEqual({ key: 'level', steepness: null, side: null });
    // An aspect on ground under 5° is ignored: flat ground faces nowhere.
    expect(core.headline(90, ASPECT, -8, 4)).toEqual({ key: 'descent', steepness: 'gentle', side: null });
    // No heading, nothing to cross with.
    expect(core.headline(null, ASPECT, -8, ANGLE)).toEqual({ key: 'descent', steepness: 'gentle', side: null });
  });

  it('says so when the track has no height', () => {
    expect(core.headline(90, ASPECT, null, ANGLE)).toEqual({ key: 'no-height', steepness: null, side: null });
  });
});

describe('turnOf', () => {
  // The ground falls north (0°): uphill is south.
  it('reads one side for a segment that stays on it', () => {
    expect(core.turnOf(pathTurning(80, 100), 0)).toEqual({ firstSide: 'left', lastSide: 'left' });
  });

  it('reads both sides for a segment that crosses the fall line', () => {
    expect(core.turnOf(pathTurning(100, 250), 0)).toEqual({ firstSide: 'left', lastSide: 'right' });
    expect(core.turnOf(pathTurning(60, 300), 0)).toEqual({ firstSide: 'left', lastSide: 'right' });
  });

  it('has no reading without an aspect or a step with length', () => {
    expect(core.turnOf(pathTurning(100, 250), null)).toBeNull();
    expect(core.turnOf([[7, 46], [7, 46]], 0)).toBeNull();
    expect(core.turnOf(null, 0)).toBeNull();
  });
});

describe('kindOf', () => {
  const chord = (key) => ({ key, steepness: null, side: null });

  it('names a climb that turns an ascent, whatever its chord', () => {
    expect(core.kindOf(chord('fall-climb'), 13, [4, 1], 7)).toBe('ascent');
    expect(core.kindOf(chord('rising-traverse'), 13, [1, 2], 7)).toBe('ascent');
  });

  it('names a descent with either end down the fall line the fall line', () => {
    expect(core.kindOf(chord('descending-traverse'), -24, [0, 1], 0)).toBe('fall-line');
    expect(core.kindOf(chord('descending-traverse'), -25, [1, 0], 0)).toBe('fall-line');
  });

  it('names any other descent that turns a descent', () => {
    expect(core.kindOf(chord('descending-traverse'), -12, [2, 6], 0)).toBe('descent');
    expect(core.kindOf(chord('fall-descent'), -12, [7, 6], 0)).toBe('descent');
  });

  it('gives a level turn no kind, and names a turn on flat ground by its gradient', () => {
    expect(core.kindOf(chord('level-traverse'), 2, [1, 2], 7)).toBeNull();
    expect(core.kindOf(chord('climb'), 10, [1, 2], null)).toBe('ascent');
    expect(core.kindOf(chord('descent'), -10, [1, 2], null)).toBe('descent');
  });

  it('never says turn or switchback', () => {
    const kinds = new Set();
    for (const grade of [-30, -10, -2, 2, 10, 30]) {
      for (const fall of [null, 0, 4]) {
        kinds.add(core.kindOf(chord('rising-traverse'), grade, [3, 4], fall));
      }
    }
    expect([...kinds].sort()).toEqual(['ascent', 'descent', 'fall-line', null].sort());
  });

  it.each([
    ['fall-descent', -20, 'fall-line'],
    ['fall-climb', 20, 'fall-line'],
    ['rising-traverse', 10, 'traverse'],
    ['descending-traverse', -10, 'traverse'],
    ['level-traverse', 1, 'traverse'],
    ['climb', 10, 'ascent'],
    ['climb-turning', 10, 'ascent'],
    ['descent', -10, 'descent'],
    ['descent-turning', -10, 'descent'],
    ['level', 1, null],
  ])('names the chord’s %s at %s° as %s', (key, gradient, kind) => {
    expect(core.kindOf(chord(key), gradient, [2], 0)).toBe(kind);
  });

  it('has no kind without a height', () => {
    expect(core.kindOf(chord('no-height'), null, [4, 1], 7)).toBeNull();
  });
});

describe('a turn whose two ends fall the same way', () => {
  // The Les Tsamos bend (SNOW-1094): north-facing ground, a gentle climb
  // heading 10° then 40°. The chord points within 45° of downhill, so it
  // carries no side, but both ends have the ground falling to the left.
  it('takes the side from its ends, not its chord', () => {
    const words = core.reading({
      index: 0,
      paths: [pathTurning(10, 40)],
      gradients: [8],
      angles: [32],
      aspects: [0],
    }, STRINGS);
    expect(words.state.track).toEqual([0, 1]);
    expect(words.kind).toBe('ascent');
    expect(words.headline).toBe('N → NE · Ascent · 5–10°');
    expect(words.ground).toBe("Steep · 30–35°, falling skier's left");
  });

  it('reads the same side on a descending traverse that turns', () => {
    const words = core.reading({
      index: 0,
      paths: [pathTurning(80, 130)],
      gradients: [-9],
      angles: [27],
      aspects: [0],
    }, STRINGS);
    expect(words.state.track).toEqual([2, 3]);
    expect(words.headline).toBe('E → SE · Descent · 5–15°');
    expect(words.ground).toBe("Moderate · 5–30°, falling skier's left");
  });

  it('gives a level turn its steepness alone', () => {
    const words = core.reading({
      index: 0,
      paths: [pathTurning(80, 130)],
      gradients: [2],
      angles: [27],
      aspects: [0],
    }, STRINGS);
    expect(words.headline).toBe('E → SE · Level');
    expect(words.ground).toBe("Moderate · 5–30°, falling skier's left");
  });
});

describe('a descent that turns on the fall line', () => {
  it('names no side, even where the ends fall on different sides', () => {
    const words = core.reading({
      index: 0,
      paths: [pathTurning(40, 350)],
      gradients: [-25],
      angles: [27],
      aspects: [0],
    }, STRINGS);
    expect(words.state.track).toEqual([1, 0]);
    expect(words.kind).toBe('fall-line');
    expect(words.ground).toBe('Moderate · 5–30°');
  });
});

describe('a wobble inside one sector', () => {
  // Codex's case: north-facing ground, a fall-line track heading 359° then
  // 1°. The two ends sit either side of the aspect but light one sector.
  it('is neither a turn nor a crossing', () => {
    const words = core.reading({
      index: 0,
      paths: [pathTurning(359, 1)],
      gradients: [-12],
      angles: [32],
      aspects: [0],
    }, STRINGS);
    expect(words.state.track).toEqual([0]);
    expect(words.kind).toBe('fall-line');
    expect(words.ground).toBe('Steep · 30–35°');
  });
});

describe('the Col de la Chaux zig-zag', () => {
  /**
   * One zig-zag segment's reading, by its index on the route.
   *
   * @param {number} index The segment's index on the whole route.
   * @returns {object} `reading`'s result.
   */
  function at(index) {
    return core.reading({ ...zigzag, index: index - zigzag.first_index }, STRINGS);
  }

  it.each([
    [60, 'E → S · Ascent · 10–15°', "Moderate · 5–30°, falling skier's left, then right"],
    [61, 'S · Traverse · 10–15°', "Moderate · 5–30°, falling skier's right"],
    [62, 'S → NE · Ascent · 10–15°', "Very steep · 35–40°, falling skier's right, then left"],
    [63, 'NE → E · Ascent · 10–15°', "Steep · 30–35°, falling skier's left"],
    [64, 'E → S · Ascent · 10–15°', "Steep · 30–35°, falling skier's left, then right"],
    [65, 'S · Traverse · 15–20°', "Moderate · 5–30°, falling skier's right"],
    [66, 'S → NE · Ascent · 15–20°', "Moderate · 5–30°, falling skier's right, then left"],
    [67, 'NE · Traverse · 15–20°', "Very steep · 35–40°, falling skier's left"],
  ])('reads segment %s as "%s"', (index, headline, ground) => {
    const words = at(index);
    expect(words.headline).toBe(headline);
    expect(words.ground).toBe(ground);
  });

  it('names the sectors the wheel lights', () => {
    const words = at(62);
    expect(words.state.track).toEqual([4, 1]);
    expect(words.headline.startsWith('S → NE')).toBe(true);
  });

  it('reads the labels, the arrow as "to" and the dot as a comma aloud', () => {
    expect(at(62).label).toBe(
      "Skier's track: S to NE, Ascent, 10 to 15 degrees; Terrain slope: Very steep, 35 to 40 degrees, falling skier's right, then left",
    );
  });
});

describe('segmentGradients', () => {
  it('reads rise over run across each segment', () => {
    const profile = readProfile(track(81));
    const out = core.segmentGradients(profile, 24);
    expect(out).toHaveLength(24);
    expect(out[2]).toBeGreaterThan(0);
    expect(out[21]).toBeLessThan(0);
    expect(out[2]).toBeCloseTo(-out[21], 6);
  });

  it('is null throughout for a profile with no heights', () => {
    expect(core.segmentGradients(readProfile([]), 4)).toEqual([null, null, null, null]);
    expect(core.segmentGradients(null, 2)).toEqual([null, null]);
  });

  it('reads only its own 25 m, never its neighbours (SNOW-1145)', () => {
    // Flat but for one 6 m rise from point 17 to 19, inside segment 5
    // (points 16.7 to 20): segments 4 and 6, which a window one stride
    // either side of their middles used to reach into, read level, and
    // segment 5 alone climbs.
    const coordinates = Array.from({ length: 81 }, (_, i) => [
      7.4 + i / 10000,
      46.1,
      Math.min(6, Math.max(0, (i - 17) * 3)) + 1500,
    ]);
    const profile = readProfile(coordinates);
    const out = core.segmentGradients(profile, 24);
    expect(out[5]).toBeGreaterThan(1);
    expect(out[4]).toBeCloseTo(0, 6);
    expect(out[6]).toBeCloseTo(0, 6);
  });

  it('never averages a segment with the leg behind it', () => {
    // The summit sits on the boundary between segments 11 and 12, so each
    // reads its own side's full gradient rather than a blend across it.
    const profile = readProfile(track(81));
    const out = core.segmentGradients(profile, 24);
    expect(out[11]).toBeCloseTo(out[2], 6);
    expect(out[12]).toBeCloseTo(out[21], 6);
  });

  it('never measures across a gap in the heights', () => {
    const coordinates = track(81).map((p, i) => (i === 20 ? [p[0], p[1], null] : p));
    const out = core.segmentGradients(readProfile(coordinates), 24);
    expect(out[5]).toBeNull();
    expect(out[2]).not.toBeNull();
  });

  it('reads the Backside track’s two mockup points', () => {
    const profile = readProfile(backside.coordinates);
    const out = core.segmentGradients(profile, backside.angles.length);
    // Point A, a steep descent down the 42° face; point B, the gentle
    // climb. (The mockup read A at -37°; this fixture's heights put it a
    // step gentler, so the bound is the steep step's.)
    expect(out[27]).toBeLessThan(-25);
    // Point B is a climb; read across its own 25 m (SNOW-1145) it is
    // about 12°, in the steady step, where the old 50 m window blended it
    // down to about 9° with the gentler ground either side.
    expect(out[151]).toBeGreaterThan(0);
    expect(out[151]).toBeLessThan(15);
  });
});

describe('boundaryDistances and the sampler\'s own boundaries (SNOW-1145)', () => {
  // A 110 m track due north, a coordinate every 5 m: level to 75 m, then
  // rising 1 m a metre. The sampler cuts it at 0, 25, 50, 75 and 110 m,
  // folding the 35 m remainder into the last segment, so equal shares
  // (27.5 m each) would put the third segment's end inside the rise.
  const M_PER_DEG = (6371008.8 * Math.PI) / 180;
  const at = (m) => [7.4, 46.1 + m / M_PER_DEG];
  const coordinates = Array.from({ length: 23 }, (_, k) => {
    const m = k * 5;
    return [...at(m), m <= 75 ? 2000 : 2000 + (m - 75)];
  });
  const slope = {
    points: [0, 25, 50, 75, 110].map(at),
    angles: [10, 10, 10, 40],
    seams: [0, 5, 10, 15, 22],
  };

  it('places each boundary where the sampler cut it', () => {
    const out = core.boundaryDistances(slope, coordinates);
    expect(out).toHaveLength(5);
    [0, 25, 50, 75, 110].forEach((m, i) => expect(out[i]).toBeCloseTo(m, 1));
  });

  it('reads the third segment level, where equal shares would not', () => {
    const profile = readProfile(coordinates);
    const placed = core.segmentGradients(profile, 4, core.boundaryDistances(slope, coordinates));
    const shared = core.segmentGradients(profile, 4);
    expect(placed[2]).toBeCloseTo(0, 3);
    expect(placed[3]).toBeCloseTo(45, 1);
    expect(shared[2]).toBeGreaterThan(5);
  });

  it('answers null without seams that place every boundary', () => {
    const { seams: _seams, ...noSeams } = slope;
    expect(core.boundaryDistances(noSeams, coordinates)).toBeNull();
    expect(core.boundaryDistances({ ...slope, seams: [0, 5, 10] }, coordinates)).toBeNull();
    expect(core.boundaryDistances({ ...slope, seams: [0, 5, 10, 15, 99] }, coordinates)).toBeNull();
    expect(core.boundaryDistances(slope, null)).toBeNull();
  });

  it('falls back to equal shares for boundaries of the wrong length', () => {
    const profile = readProfile(coordinates);
    expect(core.segmentGradients(profile, 4, [0, 50, 110])).toEqual(core.segmentGradients(profile, 4));
  });
});

describe('reading', () => {
  /**
   * One three-segment route around the segment under test.
   *
   * @param {object} over Overrides for the middle segment.
   * @returns {object} The `reading` input.
   */
  function input(over) {
    const o = { heading: 90, gradient: -37, angle: 42, aspect: 2, ...over };
    return {
      index: 1,
      paths: [pathHeading(80), pathHeading(o.heading), pathHeading(170)],
      gradients: [-36, o.gradient, -26],
      angles: [40, o.angle, 30],
      aspects: 'aspects' in o ? o.aspects : [2, o.aspect, 3],
    };
  }

  it('reads the mockup’s point A in words', () => {
    const words = core.reading(input({}), STRINGS);
    expect(words.headline).toBe('E · Fall line · 35°+');
    expect(words.ground).toBe('Extremely steep · 40°+');
    expect(words.label).toBe("Skier's track: E, Fall line, 35 degrees or more; Terrain slope: Extremely steep, 40 degrees or more");
    expect(words.kind).toBe('fall-line');
    expect(words.state.terrain).toEqual({ kind: 'faces', sector: 2, slopeDeg: 42 });
  });

  it('reads flat ground', () => {
    const words = core.reading(input({ angle: 3, aspect: null, gradient: -8 }), STRINGS);
    expect(words.headline).toBe('E · Descent · 5–15°');
    expect(words.ground).toBe('Flat · under 5°');
  });

  it('reads unsampled ground', () => {
    const words = core.reading(input({ angle: null, aspect: null, gradient: 2 }), STRINGS);
    expect(words.headline).toBe('E · Level');
    expect(words.ground).toBe('No terrain data');
    expect(words.kind).toBeNull();
  });

  it('reads a payload with no aspects as no terrain data, never flat', () => {
    const words = core.reading(input({ aspects: undefined, gradient: -20 }), STRINGS);
    expect(words.headline).toBe('E · Descent · 15–25°');
    expect(words.ground).toBe('No terrain data');
  });

  it('says so when the track has no height', () => {
    const words = core.reading(input({ gradient: null }), STRINGS);
    expect(words.headline).toBe('E · No height data');
  });

  it('says which side the slope falls on a traverse', () => {
    // Heading north across ground falling east, then west.
    const right = core.reading(input({ heading: 0, gradient: -20, aspect: 2 }), STRINGS);
    expect(right.headline).toBe('N · Traverse · 15–25°');
    expect(right.ground).toBe("Extremely steep · 40°+, falling skier's right");
    expect(right.label).toBe("Skier's track: N, Traverse, 15 to 25 degrees; Terrain slope: Extremely steep, 40 degrees or more, falling skier's right");
    const left = core.reading(input({ heading: 0, gradient: 2, aspect: 6, angle: 33 }), STRINGS);
    expect(left.headline).toBe('N · Traverse · under 5°');
    expect(left.ground).toBe("Steep · 30–35°, falling skier's left");
  });

  it('names no side on the fall line or against the heading', () => {
    expect(core.reading(input({}), STRINGS).ground).toBe('Extremely steep · 40°+');
    const against = core.reading(input({ gradient: 6 }), STRINGS);
    expect(against.headline).toBe('E · Ascent · 5–10°');
    expect(against.ground).toBe('Extremely steep · 40°+');
  });

  it('carries the steps’ bands, never the measured angles', () => {
    // A 37° fall line on 42° ground: the bands are 35°+ and 40°+.
    const words = core.reading(input({}), STRINGS);
    expect(`${words.headline} ${words.ground}`).not.toMatch(/37|42/);
    expect(words.headline).toMatch(/· 35°\+$/);
    expect(words.ground).toBe('Extremely steep · 40°+');
  });
});

describe('liftReading (SNOW-994)', () => {
  const strings = {
    lift: 'Lift',
    'lift-with-kind': '%(lift)s · %(kind)s',
    'lift-cable_car': 'Cable car',
    'lift-metres': '%(value)s m',
    'lift-rise': '%(bottom)s → %(top)s',
    'lift-duration': '%(hours)sh%(minutes)sm',
    join: '%(before)s · %(after)s',
    'label-join': '%(before)s, %(after)s',
  };
  const coordinates = [[7, 46, 1520.4], [7, 46.01, 2210]];

  it('names the kind, the stations and the time', async () => {
    await import('../../static/js/route_rail_core.js');
    const words = self.pwaRoutePointCardCore.liftReading(
      { kind: 'cable_car', point_from: 0, point_to: 1, duration_s: 3720 },
      coordinates,
      strings,
    );
    expect(words.title).toBe('Lift · Cable car');
    expect(words.detail).toBe('1,520 m → 2,210 m · 1h02m');
    expect(words.label).toBe('Lift · Cable car, 1,520 m → 2,210 m · 1h02m');
  });

  it('keeps the time when a station has no height', async () => {
    await import('../../static/js/route_rail_core.js');
    const words = self.pwaRoutePointCardCore.liftReading(
      { kind: null, point_from: 0, point_to: 1, duration_s: 300 },
      [[7, 46, null], [7, 46.01, 2210]],
      strings,
    );
    expect(words.title).toBe('Lift');
    expect(words.detail).toBe('0h05m');
  });
});
