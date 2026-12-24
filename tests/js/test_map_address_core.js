/*
 * tests/js/test_map_address_core.js — the map's address names the one
 * thing open on it (static/js/map_address_core.js, SNOW-1744).
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_address_core.js';

const core = self.pwaMapAddressCore;
const at = (search = '', hash = '') => ({ pathname: '/map/', search, hash });

describe('addressFor', () => {
  it('names a resort as ?resort= and drops a region hash', () => {
    expect(core.addressFor(at('', '#FR-03'), { kind: 'resort', id: 'verbier' }))
      .toBe('/map/?resort=verbier');
  });

  it('names a weather point as ?weather= and drops a resort', () => {
    expect(core.addressFor(at('?resort=verbier'), { kind: 'weather', id: 'vtPEc23P-_0' }))
      .toBe('/map/?weather=vtPEc23P-_0');
  });

  it('names a region as its hash and drops both point parameters', () => {
    expect(core.addressFor(at('?resort=verbier&weather=abc'), { kind: 'region', id: 'CH-4115' }))
      .toBe('/map/#CH-4115');
  });

  it('keeps every other parameter, the day included, in its order', () => {
    expect(core.addressFor(at('?d=2026-12-24&mode=terrain', '#CH-4115'), { kind: 'resort', id: 'zermatt' }))
      .toBe('/map/?d=2026-12-24&mode=terrain&resort=zermatt');
  });

  it('replaces a resort with another rather than adding a second', () => {
    expect(core.addressFor(at('?resort=verbier'), { kind: 'resort', id: 'zermatt' }))
      .toBe('/map/?resort=zermatt');
  });

  it('names nothing for null, an unknown kind or an empty id', () => {
    const busy = at('?d=2026-12-24&resort=verbier', '#CH-4115');
    expect(core.addressFor(busy, null)).toBe('/map/?d=2026-12-24');
    expect(core.addressFor(busy, { kind: 'route', id: 'abc' })).toBe('/map/?d=2026-12-24');
    expect(core.addressFor(busy, { kind: 'resort', id: '' })).toBe('/map/?d=2026-12-24');
  });

  it('encodes an id the query cannot carry raw', () => {
    expect(core.addressFor(at(), { kind: 'resort', id: 'a&b' })).toBe('/map/?resort=a%26b');
  });

  it('reads a location with no search or hash', () => {
    expect(core.addressFor({ pathname: '/map/' }, { kind: 'region', id: 'AT-07' }))
      .toBe('/map/#AT-07');
  });

  it('lists the query keys a selection owns', () => {
    expect(Object.values(core.SELECTION_PARAMS).sort()).toEqual(['resort', 'weather']);
  });
});
