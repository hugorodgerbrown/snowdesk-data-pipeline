/*
 * tests/js/test_device_routes_core.js — the rules for a guest's saved routes
 * (static/js/device_routes_core.js, SNOW-1761).
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/device_routes_core.js';

const core = self.pwaDeviceRoutesCore;
const STAMP = { id: 'row-1', now: 5, build: 'b1' };
const LINE = { type: 'LineString', coordinates: [[7, 46, 2000], [7.01, 46.01, 2400]] };
const TOUR = {
  type: 'Feature',
  geometry: LINE,
  properties: {
    name: 'Rosablanche', distance_m: 9000, bounds: [7, 46, 7.01, 46.01],
    tour: true, tour_uuid: 'sac-1', tour_name: 'Rosablanche', grade: 'WS', sac_url: 'https://sac.example/1',
  },
};
const POINTS = [[7, 46], [7.01, 46.01]];

describe('a row', () => {
  it('of a tour keeps its Feature and what it was made from', () => {
    expect(core.tourRow(TOUR, STAMP)).toEqual({
      id: 'row-1', kind: 'tour', ref: 'sac-1', name: 'Rosablanche', points: [],
      feature: TOUR, build: 'b1', saved_at: 5, claimed_by: null,
    });
  });

  it('of a tour whose terrain is still to come is asked about again', () => {
    const pending = { ...TOUR, properties: { ...TOUR.properties, terrain_pending: true } };
    expect(core.tourRow(pending, STAMP).build).toBe('');
  });

  it('of a line the server has not seen is the bare line', () => {
    const row = core.lineRow({ points: POINTS, name: 'Mine', feature: null, distance_m: 1300, bounds: [7, 46, 7.01, 46.01] }, STAMP);
    expect(row.build).toBe('');
    expect(row.feature.geometry.coordinates).toEqual(POINTS);
    expect(row.feature.properties).toMatchObject({ distance_m: 1300, ascent_m: null, descent_m: null });
  });

  it('of a file keeps the server\'s reading of it', () => {
    const feature = { ...TOUR, properties: { name: 'Morning', draft: true } };
    const row = core.fileRow({ feature, track: 'signed', notice: 'x' }, STAMP);
    expect(row).toEqual({
      id: 'row-1', kind: 'file', ref: '', name: 'Morning', points: [], track: 'signed',
      feature, build: 'b1', saved_at: 5, claimed_by: null,
    });
    expect(core.heldTrack([row], 'signed')).toBe(row);
    expect(core.heldTrack([row], 'other')).toBeNull();
    expect(core.payload(row, 'me')).toEqual({ kind: 'file', track: 'signed', name: 'Morning', account: 'me' });
    expect(core.mapFeature(row).properties).toMatchObject({ uuid: 'row-1', on_device: true });
    expect(core.mapFeature(row).properties).not.toHaveProperty('draft');
  });

  it('is found again by its tour', () => {
    const row = core.tourRow(TOUR, STAMP);
    expect(core.heldTour([row], 'sac-1')).toBe(row);
    expect(core.heldTour([row], 'sac-2')).toBeNull();
  });
});

it('a guest sees their own rows, newest first', () => {
  const rows = [
    { id: 'old', claimed_by: null, saved_at: 1 },
    { id: 'theirs', claimed_by: 'user-b', saved_at: 9 },
    { id: 'new', claimed_by: null, saved_at: 2 },
  ];
  expect(core.guestRows(rows).map((row) => row.id)).toEqual(['new', 'old']);
});

describe('the map', () => {
  it('gets a saved route: a uuid, and a tour as its `sac`', () => {
    const row = core.renamed(core.tourRow(TOUR, STAMP), 'Sunday');
    const { geometry, properties } = core.mapFeature(row);
    expect(geometry).toBe(LINE);
    expect(properties).toEqual({
      uuid: 'row-1', on_device: true, planned: false, name: 'Sunday',
      distance_m: 9000, bounds: [7, 46, 7.01, 46.01],
      sac: { tour_uuid: 'sac-1', tour_name: 'Rosablanche', grade: 'WS', sac_url: 'https://sac.example/1' },
    });
  });

  it('gets a line without the draft mark, and no `sac`', () => {
    const feature = { type: 'Feature', geometry: LINE, properties: { draft: true, distance_m: 1 } };
    const row = core.lineRow({ points: POINTS, name: 'Mine', feature, distance_m: 1, bounds: null }, STAMP);
    const props = core.mapFeature(row).properties;
    expect(props).not.toHaveProperty('draft');
    expect(props).not.toHaveProperty('sac');
    expect(row.build).toBe('b1');
  });

  it('draws what the session holds as well', () => {
    const other = { type: 'Feature', geometry: LINE, properties: { token: 't' } };
    const feed = core.feedOf([core.tourRow(TOUR, STAMP)], [other]);
    expect(feed.features).toHaveLength(2);
    expect(feed.features[1]).toBe(other);
  });
});

it('describing a row again keeps the reader\'s name, and what is held when there is no answer', () => {
  const row = core.renamed(core.tourRow(TOUR, STAMP), 'Sunday');
  const fresh = { ...TOUR, properties: { ...TOUR.properties, distance_m: 9100 } };
  expect(core.described(row, fresh, 'b2')).toMatchObject({ name: 'Sunday', build: 'b2', feature: fresh });
  expect(core.described(row, null, 'b2')).toMatchObject({ build: 'b2', feature: TOUR });
});

it('a name is trimmed and cut to what an account holds', () => {
  expect(core.renamed(core.tourRow(TOUR, STAMP), `  ${'x'.repeat(120)} `).name).toBe('x'.repeat(100));
});

it('the import is told what the route was made from, and by whom', () => {
  const tour = core.tourRow(TOUR, STAMP);
  const line = core.lineRow({ points: POINTS, name: 'Mine', feature: null, distance_m: 1, bounds: null }, STAMP);
  expect(core.payload(tour, 'user-a')).toEqual({ kind: 'tour', ref: 'sac-1', name: 'Rosablanche', account: 'user-a' });
  expect(core.payload(line, 'user-a')).toEqual({ kind: 'line', points: POINTS, name: 'Mine', account: 'user-a' });
});

it.each([
  [200, '', 'moved'],
  [201, '', 'moved'],
  [409, 'route_limit_reached', 'full'],
  [409, 'idempotency_key_in_flight', 'later'],
  [400, 'invalid_route', 'refused'],
  [404, 'not_found', 'refused'],
  [403, 'another_account', 'later'],
  [429, 'rate_limit_exceeded', 'later'],
  [500, '', 'later'],
])('an answer of %i %s is "%s"', (status, error, outcome) => {
  expect(core.moveOutcome(status, error)).toBe(outcome);
});

it('reads which row an address names', () => {
  expect(core.idIn('/r/__UUID__/delete/', '/r/abc/delete/')).toBe('abc');
  expect(core.idIn('/r/__UUID__/delete/', '/r/abc/rename/')).toBe('');
  expect(core.idIn('/r/__UUID__/delete/', '/r/a/b/delete/')).toBe('');
  expect(core.idIn('', '/r/abc/delete/')).toBe('');
});

it('says only the figures it knows', () => {
  const words = { km: '%(value)skm', up: '%(value)sm ↑', down: '%(value)sm ↓' };
  expect(core.figures({ distance_m: 12345, ascent_m: 849.6, descent_m: 0 }, words)).toBe('12.3km · 850m ↑ · 0m ↓');
  expect(core.figures({ distance_m: 1300, ascent_m: null, descent_m: null }, words)).toBe('1.3km');
});
