/*
 * tests/js/test_map_intro_core.js — when the first-launch intro opens by
 * itself (SNOW-1729). Which card its carousel is on moved to
 * tests/js/test_intro_carousel.js with SNOW-1730.
 *
 * shouldAutoOpen is pinned as a truth table: the installed app × a coarse
 * pointer × a phone-or-tablet short side × seen, with ?intro forcing it on
 * any device. Every arrival parameter in DEEP_LINK_PARAMS, and a region
 * hash, keeps it shut: each is a link that opens something specific.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_intro_core.js';

const core = self.pwaMapIntroCore;

/** The installed app on a phone, never shown the intro, on a plain link. */
const phone = {
  standalone: true,
  coarse: true,
  shortSide: 390,
  seen: false,
  params: '',
  hash: '',
};

describe('shouldAutoOpen', () => {
  const cases = [];
  for (const standalone of [true, false]) {
    for (const coarse of [true, false]) {
      for (const shortSide of [390, 1024, 1440]) {
        for (const seen of [false, true]) {
          const expected = standalone && coarse && shortSide <= 1024 && !seen;
          cases.push([standalone, coarse, shortSide, seen, expected]);
        }
      }
    }
  }

  it.each(cases)(
    'standalone %s, coarse %s, short side %i, seen %s → %s',
    (standalone, coarse, shortSide, seen, expected) => {
      const input = { ...phone, standalone, coarse, shortSide, seen };
      expect(core.shouldAutoOpen(input)).toBe(expected);
    },
  );

  it.each(cases)(
    '?intro opens it whatever the device (standalone %s, coarse %s, %i, seen %s)',
    (standalone, coarse, shortSide, seen) => {
      const input = { ...phone, standalone, coarse, shortSide, seen, params: '?intro' };
      expect(core.shouldAutoOpen(input)).toBe(true);
    },
  );

  it('opens on a tablet held sideways: the short side is what counts', () => {
    expect(core.shouldAutoOpen({ ...phone, shortSide: 834 })).toBe(true);
  });

  it('stays shut with no screen size to read', () => {
    expect(core.shouldAutoOpen({ ...phone, shortSide: 0 })).toBe(false);
  });

  it.each(core.DEEP_LINK_PARAMS)('stays shut over a ?%s link', (name) => {
    expect(core.shouldAutoOpen({ ...phone, params: `?${name}=x` })).toBe(false);
  });

  it.each([
    ['?downloads=open', 'map_downloads_manager.js opens Downloads'],
    ['?fly=CH-4115', 'map_3d_flight.js flies over a region'],
  ])('stays shut over %s (%s)', (params) => {
    expect(core.shouldAutoOpen({ ...phone, params })).toBe(false);
  });

  it('stays shut over a region hash', () => {
    expect(core.shouldAutoOpen({ ...phone, hash: '#CH-4115' })).toBe(false);
  });

  it('opens over a stray hash that names no region', () => {
    expect(core.shouldAutoOpen({ ...phone, hash: '#' })).toBe(true);
    expect(core.shouldAutoOpen({ ...phone, hash: '#help' })).toBe(true);
  });

  it('opens over a link that only names a day', () => {
    expect(core.shouldAutoOpen({ ...phone, params: '?d=2026-12-23' })).toBe(true);
  });

  it('?intro wins over a deep link', () => {
    expect(core.shouldAutoOpen({ ...phone, params: '?intro&route_share=abc' })).toBe(true);
  });
});

describe('DEEP_LINK_PARAMS', () => {
  it("lists every arrival map.js acts on", () => {
    expect([...core.DEEP_LINK_PARAMS].sort()).toEqual([
      'country', 'downloads', 'example', 'favourite', 'fly', 'layers', 'line', 'panel',
      'resort', 'route', 'route_share', 'route_upload', 'tab', 'trip',
      'trip_share', 'weather',
    ]);
  });

  it('is frozen', () => {
    expect(Object.isFrozen(core.DEEP_LINK_PARAMS)).toBe(true);
  });
});

describe('isForced', () => {
  it.each([
    ['?intro', true],
    ['?intro=1', true],
    ['intro', true],
    ['?d=2026-12-23&intro', true],
    ['', false],
    ['?introduction=1', false],
  ])('%s → %s', (search, expected) => {
    expect(core.isForced(search)).toBe(expected);
  });
});

describe('ARRIVAL', () => {
  it('keeps the address bar the page arrived with', () => {
    expect(core.ARRIVAL).toEqual({ search: location.search, hash: location.hash });
    expect(Object.isFrozen(core.ARRIVAL)).toBe(true);
  });
});

describe('the seen key', () => {
  it('is the device key the scope names', () => {
    expect(core.SEEN_KEY).toBe('snowdesk.map.intro-seen');
  });
});
