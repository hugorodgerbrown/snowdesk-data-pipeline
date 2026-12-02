/*
 * tests/js/test_map_edit_places_core.js — Vitest tests for
 * static/js/map_edit_places_core.js (SNOW-1616).
 *
 * The pure half of the map's place review: the queue becomes dots and
 * leader lines (none for a candidate whose resort has no pin), each band
 * takes its status colour, a decision takes a dot off and an undo puts it
 * back in the server's order, and the counter reads
 * "2,412 to review · 312 approved · 307 dropped".
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_edit_places_core.js';

const core = window.pwaEditPlacesCore;

const STRINGS = {
  none: 'None',
  'no-match': 'No resort matched',
  match: '%(resort)s, score %(score)s',
};

/** One queue feature, as GET edit_places_queue serves it. */
function feature(uuid, overrides = {}) {
  return {
    type: 'Feature',
    geometry: { type: 'Point', coordinates: [7.2, 46.2] },
    properties: {
      uuid,
      osm_id: `node/${uuid}`,
      name: `Village ${uuid}`,
      band: 'NEW',
      band_label: 'New',
      settlement: 'VILLAGE',
      settlement_label: 'Village',
      region_id: 'CH-4115',
      region_name: 'Martigny-Verbier',
      nearest_lift: 'Télécabine, 300 m',
      alt_names: [],
      match_score: 0,
      matched_resort: null,
      ...overrides,
    },
  };
}

describe('dots and leaders', () => {
  it('draws a dot for every candidate in the queue', () => {
    const queue = [feature('a'), feature('b')];
    const dots = core.dots(queue);
    expect(dots.type).toBe('FeatureCollection');
    expect(dots.features.map((f) => f.properties.uuid)).toEqual(['a', 'b']);
  });

  it('draws a leader line from the dot to a pinned resort only', () => {
    const queue = [
      feature('pinned', { band: 'LIKELY', matched_resort: { name: 'Verbier', slug: 'verbier', pin: [7.22, 46.1] } }),
      feature('pinless', { matched_resort: { name: 'Bruson', slug: 'bruson', pin: null } }),
      feature('new'),
    ];
    const lines = core.leaders(queue).features;
    expect(lines).toHaveLength(1);
    expect(lines[0].geometry).toEqual({ type: 'LineString', coordinates: [[7.2, 46.2], [7.22, 46.1]] });
    expect(lines[0].properties).toEqual({ uuid: 'pinned', band: 'LIKELY' });
  });

  it('rings each pinned resort once, where its leader lines meet', () => {
    const verbier = { name: 'Verbier', slug: 'verbier', pin: [7.22, 46.1] };
    const queue = [
      feature('a', { matched_resort: verbier }),
      feature('b', { matched_resort: verbier }),
      feature('pinless', { matched_resort: { name: 'Bruson', slug: 'bruson', pin: null } }),
      feature('new'),
    ];
    const rings = core.resortPins(queue).features;
    expect(rings).toHaveLength(1);
    expect(rings[0].geometry).toEqual({ type: 'Point', coordinates: [7.22, 46.1] });
    expect(rings[0].properties).toEqual({ slug: 'verbier', name: 'Verbier' });
  });
});

describe('band colours', () => {
  it('reads each band\'s status token off the root style', () => {
    const tokens = {
      '--color-status-success-text': ' #065f46',
      '--color-status-warning-text': '#92400e',
      '--color-status-error-text': '#991b1b',
    };
    const colours = core.bandColours((token) => tokens[token]);
    expect(colours).toEqual({ NEW: '#065f46', POSSIBLE: '#92400e', LIKELY: '#991b1b' });
    expect(core.dotColour(colours)).toEqual([
      'match', ['get', 'band'],
      'NEW', '#065f46',
      'POSSIBLE', '#92400e',
      'LIKELY', '#991b1b',
      '#065f46',
    ]);
  });

  it('falls back to a colour where a token is unset', () => {
    const colours = core.bandColours(() => '');
    for (const band of core.BANDS) expect(colours[band]).toMatch(/^#[0-9a-f]{6}$/);
  });
});

describe('a decision and its undo', () => {
  it('takes the decided dot off and puts it back in the server\'s order', () => {
    const queue = [feature('a', { name: 'Arolla' }), feature('b', { name: 'Bruson' }), feature('c', { name: 'Champex' })];
    const decided = core.withoutFeature(queue, 'b');
    expect(decided.map((f) => f.properties.uuid)).toEqual(['a', 'c']);
    expect(core.findFeature(decided, 'b')).toBeNull();
    const restored = core.withFeature(decided, queue[1]);
    expect(restored.map((f) => f.properties.uuid)).toEqual(['a', 'b', 'c']);
    // An undo of a dot already back does not draw it twice.
    expect(core.withFeature(restored, queue[1])).toHaveLength(3);
  });
});

describe('the sheet\'s text', () => {
  it('names the settlement, region, lift, alternates and match', () => {
    const text = core.detail(
      feature('a', {
        name: 'St. Anton',
        alt_names: ['Sankt Anton'],
        match_score: 72,
        band_label: 'Likely already Verbier',
        matched_resort: { name: 'Verbier', slug: 'verbier', pin: [7.22, 46.1] },
      }).properties,
      STRINGS,
    );
    expect(text).toEqual({
      name: 'St. Anton',
      band: 'Likely already Verbier',
      settlement: 'Village',
      region: 'Martigny-Verbier (CH-4115)',
      lift: 'Télécabine, 300 m',
      altNames: 'Sankt Anton',
      match: 'Verbier, score 72',
      noPin: false,
    });
  });

  it('says a matched resort has no pin, and when nothing matched', () => {
    const pinless = core.detail(
      feature('a', { matched_resort: { name: 'Bruson', slug: 'bruson', pin: null }, match_score: 40 }).properties,
      STRINGS,
    );
    expect(pinless.noPin).toBe(true);
    const unmatched = core.detail(feature('b').properties, STRINGS);
    expect([unmatched.match, unmatched.altNames, unmatched.noPin]).toEqual(['No resort matched', 'None', false]);
  });
});

describe('the counter', () => {
  it('reads the three counts, grouped', () => {
    const template = '%(to_review)s to review · %(approved)s approved · %(dropped)s dropped';
    expect(core.counterText(template, { to_review: 2412, approved: 312, dropped: 307 }, 'en-GB')).toBe(
      '2,412 to review · 312 approved · 307 dropped',
    );
  });

  it('leaves an unknown placeholder as it is', () => {
    expect(core.fill('%(name)s and %(other)s', { name: 'Bruson' })).toBe('Bruson and %(other)s');
  });
});
