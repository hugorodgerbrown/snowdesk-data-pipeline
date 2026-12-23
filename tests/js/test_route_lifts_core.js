/*
 * tests/js/test_route_lifts_core.js — a recorded route's lift rides as the
 * map, the profile and the point card read them (static/js/
 * route_lifts_core.js, SNOW-994).
 *
 * The lift line is sliced from the feature's own coordinates at the wire
 * range's point indexes, with a station point at each end; a range whose
 * indexes do not hold together is left out; the cursor test is inclusive
 * at both ends; and a kind outside the four reads as unknown.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/route_lifts_core.js';

const core = self.pwaRouteLiftsCore;

const coordinates = [
  [7.0, 46.0, 1500],
  [7.0, 46.001, 1600],
  [7.0, 46.002, 1700],
  [7.0, 46.003, 1800],
  [7.0, 46.004, 1750],
];

/**
 * A routes payload holding one route with the given ranges.
 *
 * @param {Array<object>} ranges The route's `lift_ranges`.
 * @returns {{type: string, features: Array<object>}}
 */
function payload(ranges) {
  return {
    type: 'FeatureCollection',
    features: [{
      type: 'Feature',
      geometry: { type: 'LineString', coordinates },
      properties: { uuid: 'abc', lift_ranges: ranges },
    }],
  };
}

const GONDOLA = { i: 1, from: 2, to: 9, point_from: 1, point_to: 3, kind: 'gondola', duration_s: 360 };

describe('route_lifts_core.js', () => {
  it('slices a lift line and a station at each end', () => {
    const fc = core.liftCollection(payload([GONDOLA]));
    const line = fc.features.filter((f) => f.properties.role === 'line');
    const stations = fc.features.filter((f) => f.properties.role === 'station');
    expect(line).toHaveLength(1);
    expect(line[0].geometry.coordinates).toEqual(coordinates.slice(1, 4));
    expect(line[0].properties).toMatchObject({ uuid: 'abc', i: 1, kind: 'gondola' });
    expect(stations.map((f) => f.geometry.coordinates)).toEqual([[7.0, 46.001], [7.0, 46.003]]);
  });

  it('rings a ride every PYLON_SPACING_M, clear of both stations', () => {
    // A 1 km ride straight up a meridian, in two pieces: a ring at 150,
    // 300 … 900 m, and none within half a spacing of the top station.
    const long = {
      type: 'FeatureCollection',
      features: [{
        type: 'Feature',
        geometry: {
          type: 'LineString',
          coordinates: [[7.0, 46.0, 1500], [7.0, 46.0045, 1800], [7.0, 46.00898, 2100]],
        },
        properties: { uuid: 'abc', lift_ranges: [{ ...GONDOLA, point_from: 0, point_to: 2 }] },
      }],
    };
    const pylons = core.liftCollection(long).features.filter((f) => f.properties.role === 'pylon');
    const metres = pylons.map((f) => Math.round((f.geometry.coordinates[1] - 46.0) * 111320));

    expect(core.PYLON_SPACING_M).toBe(150);
    expect(metres).toEqual([150, 300, 450, 600, 750, 900]);
    expect(pylons[0].properties).toMatchObject({ uuid: 'abc', i: 1, kind: 'gondola' });
  });

  it('rings no pylon on a ride shorter than a spacing and a half', () => {
    const fc = core.liftCollection(payload([GONDOLA]));
    expect(fc.features.some((f) => f.properties.role === 'pylon')).toBe(false);
  });

  it('leaves out a range that does not slice the geometry', () => {
    const past = { ...GONDOLA, point_to: 9 };
    const inverted = { ...GONDOLA, point_from: 3, point_to: 1 };
    expect(core.liftCollection(payload([past, inverted])).features).toEqual([]);
  });

  it('reads no rides from a route without them', () => {
    expect(core.liftCollection(payload(undefined)).features).toEqual([]);
    expect(core.hasLifts(payload(undefined))).toBe(false);
    expect(core.hasLifts(payload([GONDOLA]))).toBe(true);
  });

  it('finds the ride a segment is on, both ends inclusive', () => {
    const lifts = core.ranges({ lift_ranges: [GONDOLA] });
    expect(core.rangeAt(lifts, 1)).toBeNull();
    expect(core.rangeAt(lifts, 2)).toMatchObject({ i: 1 });
    expect(core.rangeAt(lifts, 9)).toMatchObject({ i: 1 });
    expect(core.rangeAt(lifts, 10)).toBeNull();
  });

  it('reads a kind it does not know as unknown', () => {
    const lifts = core.ranges({ lift_ranges: [{ ...GONDOLA, kind: 'zip_line' }] });
    expect(lifts[0].kind).toBeNull();
  });

  it('drops a range whose segments are out of order', () => {
    expect(core.ranges({ lift_ranges: [{ ...GONDOLA, from: 9, to: 2 }] })).toEqual([]);
  });
});
