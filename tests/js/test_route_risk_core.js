/*
 * tests/js/test_route_risk_core.js — which stretches of a saved route cross
 * elevated or high-risk ground (static/js/route_risk_core.js, SNOW-1723).
 *
 * The core has no model of its own, so its classes are held to the shared
 * fixture (tests/fixtures/slabs_cases.json) through slabs_core.js: a route
 * and the ground under it cannot disagree. The rest pins every way a segment
 * has no answer, which must read as no mark rather than as a guess.
 */

import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/slabs_core.js';
import '../../static/js/route_risk_core.js';

const core = self.pwaRouteRiskCore;
const { ground } = JSON.parse(
  readFileSync('tests/fixtures/slabs_cases.json', 'utf-8'),
);

/** A north-facing critical zone above 2000 m, at considerable. */
const ZONE = { level: 3, aspects: [7, 0, 1], elevation: 2000, above: true };
const box = (west, east) => [[[west, 46], [west, 47], [east, 47], [east, 46], [west, 46]]];

/** A region over a longitude span, rated by `zone`. */
const region = (west, east, zone) => ({
  rings: box(west, east),
  bbox: [west, 46, east, 47],
  rate: self.pwaSlabsCore.raterFor(zone),
});

/**
 * A route east along 46.5° N, one coordinate per boundary.
 *
 * @param {object} [options]
 * @returns {object} A routes feed Feature.
 */
function route({ angles, aspects, heights, seams, lons, steepest, uuid = 'r-1' }) {
  const n = angles.length;
  const points = (lons || Array.from({ length: n + 1 }, (_, i) => 7.1 + i / 1000)).map((lon) => [lon, 46.5]);
  const hs = heights || new Array(n + 1).fill(2600);
  return {
    type: 'Feature',
    geometry: { type: 'LineString', coordinates: points.map((p, i) => [...p, hs[i]]) },
    properties: {
      uuid,
      slope: {
        points,
        angles,
        aspects: aspects || new Array(n).fill(0),
        seams: seams === undefined ? points.map((_p, i) => i) : seams,
        ...(steepest === undefined ? {} : { steepest }),
      },
    },
  };
}

const at = core.regionIndex([region(7, 8, ZONE)]);

describe('classesOf', () => {
  it('gives the ground its fixture class, and no mark to slight ground', () => {
    expect(ground.length).toBeGreaterThan(100);
    const seen = new Set();
    for (const c of ground) {
      if (c.octant === null || c.band === null || c.height === null) continue;
      const raterAt = core.regionIndex([region(7, 8, c.zone)]);
      const [cls] = core.classesOf(
        route({
          angles: [c.band * 5 + 2.5],
          aspects: [c.octant],
          heights: [c.height - 10, c.height + 10],
          steepest: [c.steepest ?? null],
        }),
        raterAt,
      );
      const want = c.cls === 'elevated' || c.cls === 'high' ? c.cls : null;
      expect(cls, JSON.stringify(c)).toBe(want);
      seen.add(cls);
    }
    expect(seen).toEqual(new Set([null, 'elevated', 'high']));
  });

  it('leaves a segment it cannot rate unmarked', () => {
    const steep = { angles: [42], aspects: [0] };
    expect(core.classesOf(route(steep), at)).toEqual(['high']);
    expect(core.classesOf(route({ angles: [null] }), at)).toEqual([null]);
    expect(core.classesOf(route({ ...steep, aspects: [null] }), at)).toEqual([null]);
    expect(core.classesOf(route({ ...steep, heights: [2600, undefined] }), at)).toEqual([null]);
    expect(core.classesOf(route({ ...steep, seams: null }), at)).toEqual([null]);
    expect(core.classesOf(route({ angles: [29.9] }), at)).toEqual([null]);
  });

  describe('the steepest ground within 40 m (SNOW-1728)', () => {
    const bench = { angles: [12, 42, 42], steepest: [41, 20, null] };

    it('rates by it, and by the segment\'s own slope where there is none', () => {
      expect(core.classesOf(route(bench), at)).toEqual(['high', null, 'high']);
    });

    it('rates every segment by its own slope without the list, or with one that does not pair up', () => {
      const own = [null, 'high', 'high'];
      expect(core.classesOf(route({ ...bench, steepest: undefined }), at)).toEqual(own);
      expect(core.classesOf(route({ ...bench, steepest: null }), at)).toEqual(own);
      expect(core.classesOf(route({ ...bench, steepest: [41] }), at)).toEqual(own);
    });

    it('is not read when the reader rates at the point', () => {
      expect(core.classesOf(route(bench), at, { within40m: false, gentle: true })).toEqual([null, 'high', 'high']);
    });

    it('leaves only ground that is itself under 30° unmarked with that switched off', () => {
      const line = route({ angles: [12, 29.9, 30, 42], steepest: [41, 41, 41, 41] });
      expect(core.classesOf(line, at)).toEqual(['high', 'high', 'high', 'high']);
      expect(core.classesOf(line, at, { within40m: true, gentle: false })).toEqual([null, null, 'high', 'high']);
    });
  });

  it('marks nothing in a region on today\'s paint: no zone, or level 4 and up', () => {
    for (const zone of [null, { ...ZONE, level: 3.667 }, { ...ZONE, level: 5 }]) {
      expect(core.classesOf(route({ angles: [42] }), core.regionIndex([region(7, 8, zone)]))).toEqual([null]);
    }
  });

  it('marks only the Swiss segments of a route across the border', () => {
    const lons = [7.8, 7.9, 8.05, 8.2, 8.3];
    // Its second region is ALBINA's or Météo-France's: on the map, no zone.
    const raterAt = core.regionIndex([region(7, 8, ZONE), region(8, 9, null)]);
    expect(core.classesOf(route({ angles: [42, 42, 42, 42], lons }), raterAt))
      .toEqual(['high', 'high', null, null]);
    expect(core.classesOf(route({ angles: [42], lons: [11, 11.1] }), raterAt)).toEqual([null]);
  });

  it('has no classes for a route never sampled', () => {
    expect(core.classesOf({ geometry: { coordinates: [] }, properties: { uuid: 'x' } }, at)).toEqual([]);
    expect(core.classesOf(null, at)).toEqual([]);
  });
});

describe('regionIndex', () => {
  it('leaves a hole out of the region round it', () => {
    const holed = region(7, 8, ZONE);
    holed.rings = [...holed.rings, [[7.4, 46.4], [7.4, 46.6], [7.6, 46.6], [7.6, 46.4], [7.4, 46.4]]];
    const raterAt = core.regionIndex([holed]);
    expect(raterAt(7.2, 46.5)).not.toBeNull();
    expect(raterAt(7.5, 46.5)).toBeNull();
  });
});

describe('ranges and riskCollection', () => {
  const CLASSES = ['high', 'high', null, 'elevated', 'high'];

  it('joins consecutive segments of one class', () => {
    expect(core.ranges(CLASSES)).toEqual([
      { from: 0, to: 1, risk: 'high' },
      { from: 3, to: 3, risk: 'elevated' },
      { from: 4, to: 4, risk: 'high' },
    ]);
    expect(core.ranges(null)).toEqual([]);
  });

  it('draws one line per stretch, along the route, with its uuid', () => {
    const feature = route({ angles: [42, 42, 20, 35, 42] });
    const { features } = core.riskCollection({ features: [feature] }, () => CLASSES);
    expect(features.map((f) => f.properties)).toEqual([
      { uuid: 'r-1', risk: 'high' }, { uuid: 'r-1', risk: 'elevated' }, { uuid: 'r-1', risk: 'high' },
    ]);
    expect(features[0].geometry.coordinates).toEqual(feature.properties.slope.points.slice(0, 3));
  });

  it('draws nothing from classes of an earlier, longer copy of the line', () => {
    const trimmed = route({ angles: [42, 42] });
    expect(core.riskCollection({ features: [trimmed] }, () => CLASSES).features).toEqual([]);
    trimmed.geometry = null;
    expect(core.riskCollection({ features: [trimmed] }, () => ['high', 'high']).features).toEqual([]);
  });

  it('draws nothing for a route shared with the reader, which has no uuid', () => {
    const shared = route({ angles: [42], uuid: null });
    shared.properties.token = 'tok';
    expect(core.riskCollection({ features: [shared] }, () => ['high']).features).toEqual([]);
    expect(core.riskCollection(null, () => ['high']).features).toEqual([]);
  });
});
