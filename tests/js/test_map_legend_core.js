/*
 * tests/js/test_map_legend_core.js — which keys the legend's first tier
 * shows for a view (static/js/map_legend_core.js).
 *
 * What is pinned, because each is the way this goes wrong:
 *   - a key needs its layer on AND something of it in view — the danger
 *     key in particular reads the bulletins' own switch, because the
 *     regions' fill is in the style (and queryable) whenever a boundary
 *     tier is drawn;
 *   - a row inside a key follows the marks in view, and a cluster stands
 *     for every row, since it hides which pins it holds;
 *   - the rest zones' three rows split on `binding` and `in_force`, and a
 *     pinned resort's row on the reader's pins;
 *   - `on` (the second tier's mark) ignores the view, `keys` does not;
 *   - the credit line names each provider once.
 */

import { beforeAll, describe, expect, it } from 'vitest';

let core;

beforeAll(async () => {
  await import('../../static/js/map_legend_core.js');
  core = self.pwaMapLegendCore;
});

const feature = (properties) => ({ properties });

describe('KEYS and LAYERS', () => {
  it('lists the day\'s keys first, then every day\'s', () => {
    expect(core.KEYS).toEqual([
      'danger', 'problem_terrain', 'community_reports', 'weather',
      'terrain_filter', 'ski_tours', 'rest_zones', 'routes', 'pins',
      'boundaries', 'location', 'downloads',
    ]);
  });

  it('reads the danger key from the edge band and labels as well as the fill', () => {
    expect(core.LAYERS.danger).toEqual(['regions-fill', 'regions-edge', 'regions-level-label']);
    // SNOW-1529: the sub-level row reads the dotted regions.
    expect(core.LAYERS.danger_sublevels).toEqual(['regions-subgrade']);
  });
});

describe('legendState', () => {
  it('shows nothing for an empty view', () => {
    const { keys } = core.legendState({});
    expect(Object.values(keys).some(Boolean)).toBe(false);
  });

  it('needs the bulletins on for the danger key, whatever the regions answer', () => {
    const rendered = { danger: [feature({})] };
    expect(core.legendState({ bulletins: false, rendered }).keys.danger).toBe(false);
    expect(core.legendState({ bulletins: true, rendered }).keys.danger).toBe(true);
    expect(core.legendState({ bulletins: true, rendered: {} }).keys.danger).toBe(false);
  });

  it('shows the sub-level row only while a dotted region is in view (SNOW-1529)', () => {
    const dotted = { danger: [feature({})], danger_sublevels: [feature({ pattern: 'subgrade-4' })] };
    expect(core.legendState({ bulletins: true, rendered: dotted }).items['danger-sublevels']).toBe(true);
    // Only flat regions in view — an ALBINA day, or every SLF region "=".
    expect(core.legendState({ bulletins: true, rendered: { danger: [feature({})] } })
      .items['danger-sublevels']).toBe(false);
    expect(core.legendState({ bulletins: false, rendered: dotted }).items['danger-sublevels']).toBe(false);
  });

  it('marks a layer on in the second tier even with nothing of it in view', () => {
    const state = core.legendState({ bulletins: true, routeLegsOn: true, rendered: {} });
    expect(state.on.danger).toBe(true);
    expect(state.on.routes).toBe(true);
    expect(state.keys.danger).toBe(false);
    expect(state.keys.routes).toBe(false);
  });

  it('leaves the danger scale to the bulletin: problem slopes have their own colours', () => {
    const state = core.legendState({ bulletins: false, problemTerrain: true });
    expect(state.keys.danger).toBe(false);
    expect(state.keys.problem_terrain).toBe(true);
  });

  it('marks a switched-on layer On with nothing of it in view or at this zoom', () => {
    const { on, keys } = core.legendState({
      switchedOn: { rest_zones: true, community_reports: true, favourites: true },
      problemTerrainOn: true,
      terrainFilterOn: true,
      rendered: {},
    });
    expect(on).toMatchObject({
      rest_zones: true, community_reports: true, pins: true,
      problem_terrain: true, terrain_filter: true,
    });
    expect(keys.rest_zones).toBe(false);
    expect(keys.problem_terrain).toBe(false);
  });

  it('shows a field report family and state only when one is in view', () => {
    const { keys, items } = core.legendState({
      rendered: { community_reports: [feature({ family: 'SURFACE', _state: 'recent' })] },
    });
    expect(keys.community_reports).toBe(true);
    expect(items['report-SURFACE']).toBe(true);
    expect(items['report-WARNING']).toBe(false);
    expect(items['report-TRAIL']).toBe(false);
    expect(items['report-recent']).toBe(true);
    expect(items['report-live']).toBe(false);
  });

  it('treats a report with no family as a warning sign, as the layer does', () => {
    const { items } = core.legendState({
      rendered: { community_reports: [feature({ _state: 'live' })] },
    });
    expect(items['report-WARNING']).toBe(true);
  });

  it('shows every report row for a cluster, which hides its pins', () => {
    const { items } = core.legendState({
      rendered: { community_reports: [feature({ point_count: 4 })] },
    });
    for (const row of ['WARNING', 'SURFACE', 'TRAIL', 'live', 'recent']) {
      expect(items['report-' + row]).toBe(true);
    }
  });

  it('splits the rest zones by kind, in season and out', () => {
    const view = (zones) => core.legendState({ rendered: { rest_zones: zones } }).items;
    const none = {
      'rest-binding': false,
      'rest-recommended': false,
      'rest-binding-out-of-season': false,
      'rest-recommended-out-of-season': false,
    };
    expect(view([feature({ binding: true, in_force: true })])).toEqual(expect.objectContaining({
      ...none, 'rest-binding': true,
    }));
    expect(view([feature({ binding: false, in_force: true })])).toEqual(expect.objectContaining({
      ...none, 'rest-recommended': true,
    }));
    expect(view([feature({ binding: true, in_force: false })])).toEqual(expect.objectContaining({
      ...none, 'rest-binding-out-of-season': true,
    }));
    // Out of season, both kinds in view: both keyed (Hugo, 3 Nov 2026).
    expect(view([
      feature({ binding: true, in_force: false }),
      feature({ binding: false, in_force: false }),
    ])).toEqual(expect.objectContaining({
      ...none, 'rest-binding-out-of-season': true, 'rest-recommended-out-of-season': true,
    }));
  });

  it('keys a pinned resort only when one is in view, favourites on their own', () => {
    const pinnedOnly = core.legendState({
      isPinnedResort: (slug) => slug === 'verbier',
      rendered: { resorts: [feature({ id: 'verbier' })] },
    });
    expect(pinnedOnly.keys.pins).toBe(true);
    expect(pinnedOnly.on.pins).toBe(true);
    expect(pinnedOnly.items).toMatchObject({ 'pin-pinned': true, 'pin-favourite': false });
    const pins = core.legendState({ rendered: { favourites: [feature({})] } });
    expect(pins.items).toMatchObject({ 'pin-pinned': false, 'pin-favourite': true });
  });

  it('has no plain resort row, and the one resort asked for keys nothing (SNOW-1504)', () => {
    // The resort the reader picked is drawn, unsaved: no row describes it,
    // and on its own it shows no pins key, whatever is switched on.
    const picked = core.legendState({
      isPinnedResort: () => false,
      switchedOn: { resorts: true },
      rendered: { resorts: [feature({ id: 'zermatt' })] },
    });
    expect(picked.keys.pins).toBe(false);
    expect(picked.on.pins).toBe(false);
    expect(picked.items['pin-pinned']).toBe(false);
    for (const view of [picked, core.legendState({}), core.legendState({
      isPinnedResort: () => true,
      rendered: { resorts: [feature({ id: 'verbier' })], favourites: [feature({})] },
    })]) {
      expect(view.items).not.toHaveProperty('pin-resort');
    }
  });

  it('keys a ski tour\'s way up and down, and summits apart from huts', () => {
    const { keys, items } = core.legendState({
      rendered: {
        ski_tours: [feature({ climbing: null })],
        ski_marks: [feature({ kind: 'hut' })],
      },
    });
    expect(keys.ski_tours).toBe(true);
    // A tour with no terrain yet is drawn as the way up.
    expect(items).toMatchObject({
      'tour-up': true, 'tour-down': false, 'tour-summit': false, 'tour-hut': true,
    });
  });

  it('keys the weather symbols and the position dot when in view', () => {
    expect(core.legendState({ rendered: { weather: [feature({})] } }).keys.weather).toBe(true);
    expect(core.legendState({ location: true }).keys.location).toBe(true);
    expect(core.legendState({}).keys.location).toBe(false);
  });

  it('shows a boundary row per tier in view, and the key with any', () => {
    const { keys, items } = core.legendState({
      rendered: { boundary_minor: [feature({})], boundary_grouping: [feature({})] },
    });
    expect(keys.boundaries).toBe(true);
    expect(items).toMatchObject({
      'boundary-major': false, 'boundary-minor': true, 'boundary-micro': false,
      'boundary-unsupported': false, 'boundary-grouping': true,
    });
  });

  it('does not mark boundaries On for the bulletins\' grouping outline alone', () => {
    const { on } = core.legendState({ switchedOn: { boundary_grouping: true } });
    expect(on.boundaries).toBe(false);
    expect(core.legendState({ switchedOn: { boundary_micro: true } }).on.boundaries).toBe(true);
  });

  it('keys the selected line by its legs, its slope colours and its marks', () => {
    // SNOW-1731: a line at rest is drawn flat by kind and keyed on the map,
    // so its ends alone do not bring the key up, and there is no flat row.
    const { keys, items } = core.legendState({
      routeLegsOn: true,
      rendered: { route_ends: [feature({})] },
    });
    expect(keys.routes).toBe(false);
    expect(items).toMatchObject({
      'route-climb': false, 'route-descent': false,
      'route-slope': false, 'route-transition': false, 'route-ends': true,
    });
    expect(items).not.toHaveProperty('route-flat');
    const legs = core.legendState({
      routeLegsOn: true,
      rendered: { routes: [feature({ climbing: true })], route_slope: [feature({})] },
    }).items;
    expect(legs).toMatchObject({ 'route-climb': true, 'route-descent': false, 'route-slope': true });
  });

  it('reads the selected trip\'s line as it reads a route\'s (SNOW-1731)', () => {
    expect(core.LAYERS.routes).toContain('trip-route-leg-climb');
    expect(core.LAYERS.route_slope).toContain('trip-route-slope-line');
    expect(core.LAYERS.route_ends).toContain('trip-route-endpoints');
    expect(core.LAYERS).not.toHaveProperty('route_line');
  });

  it('shows the lift row only while a ride is in view (SNOW-994)', () => {
    const ridden = core.legendState({
      routeLegsOn: true,
      rendered: { routes: [feature({ climbing: true })], route_lifts: [feature({ role: 'line' })] },
    });
    expect(ridden.items['route-lift']).toBe(true);
    const plain = core.legendState({
      routeLegsOn: true,
      rendered: { routes: [feature({ climbing: true })] },
    });
    expect(plain.items['route-lift']).toBe(false);
    expect(core.LAYERS.route_lifts).toEqual(['routes-lift']);
  });

  it('shows each risk row only while a stretch of its class is in view (SNOW-1723)', () => {
    const view = (...risks) => core.legendState({
      routeLegsOn: true,
      rendered: { routes: [feature({})], route_risk: risks.map((risk) => feature({ risk })) },
    }).items;
    expect(view('high')['route-risk-high']).toBe(true);
    expect(view('high')['route-risk-elevated']).toBe(false);
    expect(view('elevated')['route-risk-elevated']).toBe(true);
    expect(view()['route-risk-elevated']).toBe(false);
    expect(core.LAYERS.route_risk).toEqual(['routes-risk']);
  });

  it('needs a leg in view as well as the routes key on', () => {
    const legs = { routes: [feature({})] };
    expect(core.legendState({ routeLegsOn: false, rendered: legs }).keys.routes).toBe(false);
    expect(core.legendState({ routeLegsOn: true, rendered: legs }).keys.routes).toBe(true);
  });

  it('passes the terrain and download keys through as their modules decide', () => {
    const { keys } = core.legendState({ problemTerrain: true, terrainFilter: true, downloads: true });
    expect(keys.problem_terrain).toBe(true);
    expect(keys.terrain_filter).toBe(true);
    expect(keys.downloads).toBe(true);
  });
});

describe('shortSources', () => {
  it('names each provider once, without the product', () => {
    expect(core.shortSources(['© swisstopo · swisstopo — swissALTI3D · © BAFU']))
      .toBe('© swisstopo · BAFU');
  });

  it('reads separate strings alike', () => {
    expect(core.shortSources(['© OpenStreetMap', 'OpenFreeMap · © OpenMapTiles']))
      .toBe('© OpenStreetMap · OpenFreeMap · OpenMapTiles');
  });

  it('is empty when nothing is credited', () => {
    expect(core.shortSources([])).toBe('');
    expect(core.shortSources([''])).toBe('');
  });
});

describe('joinCredits (SNOW-1605)', () => {
  it('names a part two sources share once, in first-seen order', () => {
    expect(core.joinCredits([
      '© Mapterhorn · Terrain Tiles',
      'swisstopo — swissALTI3D · © Mapterhorn',
    ])).toBe('© Mapterhorn &middot; Terrain Tiles &middot; swisstopo — swissALTI3D');
  });

  it('splits on an &middot; separator too', () => {
    expect(core.joinCredits(['© swisstopo &middot; © BAFU', '© BAFU']))
      .toBe('© swisstopo &middot; © BAFU');
  });

  it('treats a linked credit and a bare one as the same, keeping the first', () => {
    const linked = '<a href="https://mapterhorn.com/attribution">© Mapterhorn</a>';
    expect(core.joinCredits([`${linked} · Terrain Tiles`, '© Mapterhorn · BAFU']))
      .toBe(`${linked} &middot; Terrain Tiles &middot; BAFU`);
  });

  it('keeps a lone credit, links and all', () => {
    const credit = '<a href="https://www.swisstopo.admin.ch/">© swisstopo</a>';
    expect(core.joinCredits([credit])).toBe(credit);
  });

  it('is empty when nothing is credited', () => {
    expect(core.joinCredits([])).toBe('');
    expect(core.joinCredits(['', null])).toBe('');
  });
});
