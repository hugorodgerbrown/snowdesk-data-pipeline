/*
 * tests/js/test_device_saves_core.js — the rules for a guest's saved places
 * (static/js/device_saves_core.js, SNOW-1760): what a favourites request asks
 * for, what it does to the rows, and what is drawn or sent from them.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/device_saves_core.js';

const core = window.pwaDeviceSavesCore;

const URLS = {
  create: '/f/create/',
  resortCreate: '/f/resort-create/',
  placeSave: '/f/place/',
  regionToggle: '/f/region/XX-0000/toggle/',
  rename: '/f/__UUID__/rename/',
  remove: '/f/__UUID__/delete/',
};

/** A row as the store holds it. */
const row = (values = {}) => ({
  id: 'id-1', kind: 'pin', ref: '', name: 'Hut', lat: 46, lon: 7, saved_at: 1, claimed_by: null,
  region_id: '', region_name: '', height_m: null, resolved: false, ...values,
});
const context = (values = {}) => ({ about: {}, id: 'new', now: 50, limit: 3, ...values });
const read = (path, fields = {}) => core.readWrite(URLS, path, new URLSearchParams(fields));

describe('readWrite', () => {
  it('reads each write a control makes', () => {
    expect(read(URLS.create, { name: 'Hut', lat: '46.5', lon: '7.25' })).toEqual({
      act: 'save', kind: 'pin', ref: '', name: 'Hut', lat: 46.5, lon: 7.25,
    });
    expect(read(URLS.resortCreate, { resort_slug: 'verbier' })).toMatchObject({ kind: 'resort', ref: 'verbier' });
    expect(read(URLS.placeSave, { short_id: 'abc' })).toMatchObject({ kind: 'place', ref: 'abc' });
    expect(read('/f/region/CH-4115/toggle/')).toEqual({ act: 'toggle', kind: 'region', ref: 'CH-4115' });
    expect(read('/f/id-1/rename/', { name: 'New' })).toEqual({ act: 'rename', id: 'id-1', name: 'New' });
    expect(read('/f/id-1/delete/')).toEqual({ act: 'remove', id: 'id-1' });
  });

  it('leaves every other address to the server', () => {
    expect(read('/routes/create/')).toBeNull();
    expect(read('/f/a/b/delete/')).toBeNull();
    expect(read('/f//delete/')).toBeNull();
    expect(read('/f/%E0%A4%A/delete/')).toBeNull();
    expect(core.readWrite({ ...URLS, rename: '', remove: '' }, '/f/id-1/delete/', new URLSearchParams())).toBeNull();
  });
});

describe('apply', () => {
  it('saves a pin where it was put, under its own name', () => {
    const outcome = core.apply([], read(URLS.create, { name: '  Hut ', lat: '46.5', lon: '7' }), context());
    expect(outcome.status).toBe(200);
    expect(outcome.body).toEqual({ uuid: 'new' });
    expect(outcome.put).toMatchObject({ id: 'new', name: 'Hut', lat: 46.5, lon: 7, saved_at: 50, claimed_by: null });
  });

  it('keeps what the control knew of a resort, for a list with no signal', () => {
    const write = read(URLS.resortCreate, { resort_slug: 'verbier' });
    const about = { name: 'Verbier', lat: 46.1, lon: NaN };
    expect(core.apply([], write, context({ about })).put).toMatchObject({ name: 'Verbier', lat: 46.1, lon: null });
  });

  it('answers the row it has for the same thing saved twice', () => {
    const held = [row(), row({ id: 'id-2', kind: 'resort', ref: 'verbier' })];
    const pin = core.apply(held, read(URLS.create, { lat: '46.0000001', lon: '7' }), context());
    expect([pin.status, pin.body, pin.put]).toEqual([200, { uuid: 'id-1' }, null]);
    const resort = core.apply(held, read(URLS.resortCreate, { resort_slug: 'verbier' }), context());
    expect([resort.body, resort.put]).toEqual([{ uuid: 'id-2' }, null]);
  });

  it('refuses a place that is not one', () => {
    for (const fields of [{}, { lat: '91', lon: '7' }, { lat: '46', lon: '181' }, { lat: 'x', lon: '7' }]) {
      expect(core.apply([], read(URLS.create, fields), context()).status).toBe(400);
    }
    expect(core.apply([], read(URLS.resortCreate), context()).status).toBe(400);
  });

  it('stops at the limit, except for what is already saved', () => {
    const full = [row(), row({ id: 'b', lat: 45 }), row({ id: 'c', lat: 44 })];
    expect(core.apply(full, read(URLS.create, { lat: '40', lon: '7' }), context()).status).toBe(409);
    expect(core.apply(full, read('/f/region/CH-1/toggle/'), context())).toMatchObject({ status: 409, put: null });
    expect(core.apply(full, read(URLS.create, { lat: '46', lon: '7' }), context()).status).toBe(200);
  });

  it('pins a region, and unpins it', () => {
    const write = read('/f/region/CH-1/toggle/');
    const pinned = core.apply([], write, context({ about: { name: 'Bas-Valais' } }));
    expect(pinned.body).toEqual({ pinned: true });
    const again = core.apply([pinned.put], write, context());
    expect([again.body, again.drop]).toEqual([{ pinned: false }, pinned.put]);
  });

  it('renames and removes a row, and says when it has gone', () => {
    const held = [row()];
    expect(core.apply(held, read('/f/id-1/rename/', { name: ' Cabane ' }), context()).put.name).toBe('Cabane');
    expect(core.apply(held, read('/f/id-1/rename/', { name: 'x'.repeat(101) }), context()).status).toBe(400);
    expect(core.apply(held, read('/f/id-1/delete/'), context()).drop).toBe(held[0]);
    expect(core.apply(held, read('/f/id-9/delete/'), context()).status).toBe(404);
  });
});

describe('what is drawn and sent', () => {
  it('shows a guest only rows no account has claimed, newest first', () => {
    const rows = [row({ id: 'old' }), row({ id: 'new', saved_at: 9 }), row({ id: 'theirs', claimed_by: 'a' })];
    expect(core.guestRows(rows).map((each) => each.id)).toEqual(['new', 'old']);
  });

  it('never sends the account a row is moving to', () => {
    const [sent] = JSON.parse(core.payload([row({ claimed_by: 'user-a' })]));
    expect(sent).not.toHaveProperty('claimed_by');
    expect(sent).toMatchObject({ id: 'id-1', kind: 'pin', lat: 46, saved_at: 1 });
  });

  it('learns what the server knows, once, and leaves a pin its own name and spot', () => {
    const rows = [row(), row({ id: 'r', kind: 'resort', ref: 'verbier', name: '', lat: null, lon: null }),
      row({ id: 'done', resolved: true })];
    const facts = { region_id: 'CH-1', region_name: 'Bas-Valais', height_m: 1500, name: 'Verbier' };
    const feature = (uuid) => ({ properties: { uuid }, geometry: { coordinates: [7.2, 46.1] } });
    const learned = core.learn(rows, {
      facts: { 'id-1': facts, r: facts, done: facts }, features: [feature('id-1'), feature('r')],
    });
    expect(learned.map((each) => each.id)).toEqual(['id-1', 'r']);
    expect(learned[0]).toMatchObject({ name: 'Hut', lat: 46, region_name: 'Bas-Valais', height_m: 1500, resolved: true });
    expect(learned[1]).toMatchObject({ name: 'Verbier', lat: 46.1, lon: 7.2 });
    expect(core.learn(rows, null)).toEqual([]);
  });

  it('draws the map feed alone, without what has no place', () => {
    const feed = core.feedOf([row(), row({ id: 'x', kind: 'region', lat: null, lon: null }),
      row({ id: 'r', kind: 'resort', ref: 'verbier', name: 'Verbier', region_id: 'CH-1' })]);
    expect(feed.features.map((each) => each.properties.uuid)).toEqual(['id-1', 'r']);
    expect(feed.features[0].geometry.coordinates).toEqual([7, 46]);
    expect(feed.features[1].properties).toMatchObject({ resort_slug: 'verbier', resort_region_id: 'CH-1' });
  });

  it('names each list A to Z, once each', () => {
    const rows = [
      row({ name: '' }), row({ kind: 'place', ref: 'p', name: 'Trient' }),
      row({ kind: 'resort', ref: 'v', name: 'Verbier', region_name: 'Bas-Valais' }),
      row({ kind: 'region', ref: 'CH-1', name: 'Bas-Valais' }), row({ kind: 'region', ref: 'CH-2', name: '' }),
    ];
    expect(core.namesFor(rows, 'saved', 'Unnamed pin')).toEqual(['Bas-Valais', 'CH-2', 'Trient', 'Unnamed pin', 'Verbier']);
    expect(core.namesFor(rows, 'places', 'Unnamed pin')).toEqual(['Trient', 'Unnamed pin', 'Verbier']);
    expect(core.namesFor(rows, 'regions', 'Unnamed pin')).toEqual(['Bas-Valais', 'CH-2']);
  });
});

describe('moveOutcome', () => {
  it.each([
    [200, false, 'moved'], [201, true, 'moved'], [409, false, 'full'], [409, true, 'later'],
    [400, false, 'refused'], [404, false, 'refused'], [403, false, 'later'], [429, false, 'later'], [500, false, 'later'],
  ])('%i (json: %s) is %s', (status, json, outcome) => {
    expect(core.moveOutcome(status, json)).toBe(outcome);
  });
});
