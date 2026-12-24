/*
 * tests/js/test_map_lines_core.js — what each line layer shows, at rest
 * and with one line selected (SNOW-1731).
 *
 * static/js/map_lines_core.js answers a filter per layer; map.js applies
 * them. Asserted here: a route planned from is hidden at rest, the flat
 * line draws every other route at rest, the detail layers (legs, slope
 * classes, lifts, ends) draw the selected route alone, the risk marks keep
 * their own filter, a selected trip's line at rest gives way to its drawn
 * layers, and the key's kinds follow what is drawn. Every filter is one
 * MapLibre reads as an expression: a legacy-shaped one fails validation at
 * `setFilter`, which swapped the map to its offline fallback style.
 *
 * SNOW-1735: which line a tap opens where several run together
 * (`pickLine`), and the segment distance it measures with.
 *
 * SNOW-1742: a recorded day draws on its own day only (`recordedDay`,
 * `tripLineFilters` with a day), the key counts it on that day alone, and
 * sums the day's figures (`recordedDayFigures`).
 */

import { describe, expect, it, vi } from 'vitest';

import '../../static/js/map_lines_core.js';

const core = self.pwaMapLinesCore;

const LAYERS = [
  { id: 'routes-line-casing' },
  { id: 'routes-line' },
  { id: 'routes-risk', filter: ['has', 'risk'] },
  { id: 'routes-leg-climb', filter: ['==', ['get', 'climbing'], true] },
  { id: 'routes-slope-line' },
  { id: 'routes-lift' },
  { id: 'routes-endpoints' },
];

/** The filter answered for one layer id. */
function filterOf(pairs, id) {
  return pairs.find(([layerId]) => layerId === id)[1];
}

const route = (properties) => ({ type: 'Feature', geometry: null, properties });

describe('the routes at rest, with nothing selected', () => {
  const pairs = core.routeFilters(LAYERS, 'routes', null);

  it('draws the flat line for every route not planned from', () => {
    expect(filterOf(pairs, 'routes-line')).toEqual(['!=', ['get', 'planned'], true]);
    expect(filterOf(pairs, 'routes-line-casing')).toEqual(['!=', ['get', 'planned'], true]);
  });

  it('draws no legs, slope classes, lifts or ends', () => {
    for (const id of ['routes-leg-climb', 'routes-slope-line', 'routes-lift', 'routes-endpoints']) {
      expect(filterOf(pairs, id)).toEqual(core.NEVER);
    }
  });

  it('leaves the risk marks their own filter', () => {
    expect(filterOf(pairs, 'routes-risk')).toEqual(['has', 'risk']);
  });

  it('answers a filter for every layer it was given', () => {
    expect(pairs.map(([id]) => id)).toEqual(LAYERS.map((layer) => layer.id));
  });
});

describe('one route selected', () => {
  const match = ['==', ['get', 'uuid'], 'r-1'];
  const pairs = core.routeFilters(LAYERS, 'routes', { uuid: 'r-1' });

  it('draws its detail alone, on top of each layer\'s own filter', () => {
    expect(filterOf(pairs, 'routes-leg-climb'))
      .toEqual(['all', ['==', ['get', 'climbing'], true], match]);
    expect(filterOf(pairs, 'routes-slope-line')).toEqual(match);
    expect(filterOf(pairs, 'routes-lift')).toEqual(match);
    expect(filterOf(pairs, 'routes-endpoints')).toEqual(match);
  });

  it('keeps every other route flat, and itself flat only without legs', () => {
    expect(filterOf(pairs, 'routes-line')).toEqual([
      'any',
      ['all', ['!=', ['get', 'planned'], true], ['!', match]],
      ['all', match, ['!', ['has', 'legs']]],
    ]);
  });

  it('selects a pending share by its token', () => {
    expect(core.identityMatch({ token: 'tok' })).toEqual(['==', ['get', 'token'], 'tok']);
  });

  it('treats a trip or tour selection as no route selected', () => {
    expect(core.identityMatch({})).toBeNull();
    expect(core.routeFilters(LAYERS, 'routes', {})).toEqual(core.routeFilters(LAYERS, 'routes', null));
  });
});

describe('a route planned from', () => {
  it('is hidden at rest, and left out of what the risk marks are built from', () => {
    const planned = route({ uuid: 'r-1', planned: true });
    const other = route({ uuid: 'r-2', planned: false });
    expect(core.hiddenAtRest(planned)).toBe(true);
    expect(core.hiddenAtRest(other)).toBe(false);
    expect(core.hiddenAtRest(null)).toBe(false);
    const rest = core.restCollection({ type: 'FeatureCollection', features: [planned, other] });
    expect(rest.features).toEqual([other]);
    expect(core.restCollection(null)).toEqual(core.emptyCollection());
  });

  it('is kept in what the risk marks are built from while it is selected', () => {
    const planned = route({ uuid: 'r-1', planned: true });
    const other = route({ uuid: 'r-2', planned: false });
    const all = { type: 'FeatureCollection', features: [planned, other] };
    expect(core.restCollection(all, { uuid: 'r-1' }).features).toEqual([planned, other]);
    expect(core.restCollection(all, { uuid: 'r-2' }).features).toEqual([other]);
    expect(core.restCollection(all, {}).features).toEqual([other]);
  });
});

describe('the trip lines at rest', () => {
  const LINE = ['==', ['get', 'role'], 'line'];
  const LIFT = ['==', ['get', 'role'], 'lift'];
  const tripLayers = [
    { id: 'trip-lines-planned-casing', filter: LINE },
    { id: 'trip-lines-recorded-casing', filter: LINE },
    { id: 'trip-lines-planned', filter: LINE },
    { id: 'trip-lines-recorded', filter: LINE },
    { id: 'trip-lines-lift', filter: LIFT },
  ];
  const ON_DAY = ['==', ['get', 'date'], '2026-12-21'];

  it('keep the planned filters, and draw no recording, with no day', () => {
    expect(core.tripLineFilters(tripLayers, null, null)).toEqual([
      ['trip-lines-planned-casing', LINE],
      ['trip-lines-recorded-casing', core.NEVER],
      ['trip-lines-planned', LINE],
      ['trip-lines-recorded', core.NEVER],
      ['trip-lines-lift', core.NEVER],
    ]);
    // No day passed at all reads as none.
    expect(filterOf(core.tripLineFilters(tripLayers, null), 'trip-lines-recorded'))
      .toEqual(core.NEVER);
  });

  it('draw the recording, its casing and its lift rides of the day alone (SNOW-1742)', () => {
    const pairs = core.tripLineFilters(tripLayers, null, '2026-12-21');
    expect(filterOf(pairs, 'trip-lines-recorded')).toEqual(['all', LINE, ON_DAY]);
    expect(filterOf(pairs, 'trip-lines-recorded-casing')).toEqual(['all', LINE, ON_DAY]);
    expect(filterOf(pairs, 'trip-lines-lift')).toEqual(['all', LIFT, ON_DAY]);
    // Planned lines draw whatever the day.
    expect(filterOf(pairs, 'trip-lines-planned')).toEqual(LINE);
    expect(filterOf(pairs, 'trip-lines-planned-casing')).toEqual(LINE);
  });

  it('replace the day each call, so no earlier day is left in a filter', () => {
    core.tripLineFilters(tripLayers, null, '2026-12-20');
    const pairs = core.tripLineFilters(tripLayers, null, '2026-12-21');
    expect(JSON.stringify(pairs)).not.toContain('2026-12-20');
  });

  it('leave out the selected trip, whose own layers draw it', () => {
    const notTrip = ['!=', ['get', 'trip_uuid'], 't-1'];
    const pairs = core.tripLineFilters(tripLayers, 't-1', '2026-12-21');
    expect(filterOf(pairs, 'trip-lines-lift')).toEqual(['all', ['all', LIFT, ON_DAY], notTrip]);
    expect(filterOf(pairs, 'trip-lines-planned')).toEqual(['all', LINE, notTrip]);
    expect(filterOf(core.tripLineFilters(tripLayers, 't-1', null), 'trip-lines-recorded'))
      .toEqual(core.NEVER);
  });

  it('are an empty collection for an answer that is not one', () => {
    expect(core.tripLinesData(null)).toEqual(core.emptyCollection());
    expect(core.tripLinesData({ detail: 'Forbidden' })).toEqual(core.emptyCollection());
    const fc = { type: 'FeatureCollection', features: [route({ kind: 'planned' })] };
    expect(core.tripLinesData(fc).features).toEqual(fc.features);
  });
});

describe('the key\'s kinds', () => {
  const DAY = '2026-12-21';
  const lines = (...kinds) => ({
    type: 'FeatureCollection',
    features: kinds.map((kind) => route({ kind, role: 'line', date: DAY })),
  });
  const routes = (...features) => ({ type: 'FeatureCollection', features });

  it('follow what is drawn at rest', () => {
    expect(core.kindsDrawn(routes(route({ uuid: 'r' })), lines('recorded'), DAY))
      .toEqual({ planned: false, recorded: true, other: true });
    expect(core.kindsDrawn(null, lines('planned')))
      .toEqual({ planned: true, recorded: false, other: false });
  });

  it('count a recording only on the day drawn (SNOW-1742)', () => {
    expect(core.kindsDrawn(null, lines('recorded', 'planned')).recorded).toBe(false);
    expect(core.kindsDrawn(null, lines('recorded'), null).recorded).toBe(false);
    expect(core.kindsDrawn(null, lines('recorded'), '2026-12-20').recorded).toBe(false);
    expect(core.kindsDrawn(null, lines('recorded', 'planned'), DAY))
      .toEqual({ planned: true, recorded: true, other: false });
  });

  it('count no Other for a route only planned from', () => {
    expect(core.kindsDrawn(routes(route({ uuid: 'r', planned: true })), null).other).toBe(false);
  });

  it('is frozen, like every core', () => {
    expect(Object.isFrozen(core)).toBe(true);
  });
});

describe('the day whose recordings draw (SNOW-1742)', () => {
  const DAY = '2026-12-21';

  it('is the date row\'s day with Conditions on and the row ticked', () => {
    expect(core.recordedDay({ dated: true, enabled: true, date: DAY })).toBe(DAY);
  });

  it('is none with Conditions off, the row unticked, or no day known', () => {
    expect(core.recordedDay({ dated: false, enabled: true, date: DAY })).toBeNull();
    expect(core.recordedDay({ dated: true, enabled: false, date: DAY })).toBeNull();
    expect(core.recordedDay({ dated: true, enabled: true, date: null })).toBeNull();
    expect(core.recordedDay({ dated: true, enabled: true, date: '' })).toBeNull();
    expect(core.recordedDay(null)).toBeNull();
  });
});

describe("a recorded day's figures (SNOW-1742)", () => {
  const DAY = '2026-12-21';
  const feature = (properties) => route({ kind: 'recorded', role: 'line', date: DAY, ...properties });
  const fc = (...features) => ({ type: 'FeatureCollection', features });

  it('sum two recordings of the day, leaving out lifts, other days and plans', () => {
    const figures = core.recordedDayFigures(fc(
      feature({ trip_uuid: 'a', distance_m: 12000, descent_m: 1200 }),
      feature({ trip_uuid: 'b', distance_m: 10800, descent_m: 1122 }),
      feature({ trip_uuid: 'a', role: 'lift' }),
      feature({ trip_uuid: 'c', date: '2026-12-20', distance_m: 5000, descent_m: 500 }),
      feature({ trip_uuid: 'd', kind: 'planned', distance_m: 9000 }),
    ), DAY);
    expect(figures).toEqual({ date: DAY, distance_m: 22800, descent_m: 2322 });
  });

  it('leave the descent unknown when any recording has none', () => {
    const figures = core.recordedDayFigures(fc(
      feature({ trip_uuid: 'a', distance_m: 12000, descent_m: 1200 }),
      feature({ trip_uuid: 'b', distance_m: 10800, descent_m: null }),
    ), DAY);
    expect(figures).toEqual({ date: DAY, distance_m: 22800, descent_m: null });
  });

  it('are null on a day with no recording, or no day', () => {
    const held = fc(feature({ distance_m: 1000, descent_m: 10 }));
    expect(core.recordedDayFigures(held, '2026-12-22')).toBeNull();
    expect(core.recordedDayFigures(held, null)).toBeNull();
    expect(core.recordedDayFigures(fc(), DAY)).toBeNull();
    expect(core.recordedDayFigures(null, DAY)).toBeNull();
  });
});

describe("the key's figures kept whole (SNOW-1742)", () => {
  const NB = '\u00a0';

  it('break only after a separator', () => {
    expect(core.keepFiguresWhole('Your season · Sun 21 Dec · 22.8 km · 2,322 m ↓')).toBe(
      `Your${NB}season${NB}· Sun${NB}21${NB}Dec${NB}· 22.8${NB}km${NB}· 2,322${NB}m${NB}↓`,
    );
  });

  it('leave a line with no separator as it is', () => {
    expect(core.keepFiguresWhole('Saison 22,8 km')).toBe('Saison 22,8 km');
    expect(core.keepFiguresWhole('')).toBe('');
  });
});

describe("a trip's line bounds", () => {
  const LINES = {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        geometry: { type: 'MultiLineString', coordinates: [[[7.0, 46.0], [7.2, 46.1]]] },
        properties: { trip_uuid: 't-1', kind: 'recorded', role: 'line' },
      },
      {
        type: 'Feature',
        geometry: { type: 'MultiLineString', coordinates: [[[7.2, 46.1], [7.3, 45.9]]] },
        properties: { trip_uuid: 't-1', kind: 'recorded', role: 'lift' },
      },
      {
        type: 'Feature',
        geometry: { type: 'MultiLineString', coordinates: [[[9.0, 47.0], [9.1, 47.1]]] },
        properties: { trip_uuid: 't-2', kind: 'planned', role: 'line' },
      },
    ],
  };

  it('span its line and its lift rides, and no other trip', () => {
    expect(core.tripLineBounds(LINES, 't-1')).toEqual([7.0, 45.9, 7.3, 46.1]);
  });

  it('are null for a trip with no line held, or nothing held', () => {
    expect(core.tripLineBounds(LINES, 't-3')).toBeNull();
    expect(core.tripLineBounds(null, 't-1')).toBeNull();
    expect(core.tripLineBounds(LINES, null)).toBeNull();
  });
});

/**
 * Whether MapLibre reads a filter as an expression rather than the legacy
 * filter syntax: a copy of the style spec's `isExpressionFilter`
 * (@maplibre/maplibre-gl-style-spec, src/feature_filter). A legacy
 * comparison wants a string key second, so `['==', 1, 0]` fails style
 * validation at `setFilter`, and map.js's style-error handler then swaps in
 * the offline fallback style.
 *
 * @param {any} filter
 * @returns {boolean}
 */
function isExpressionFilter(filter) {
  if (filter === true || filter === false) return true;
  if (!Array.isArray(filter) || filter.length === 0) return false;
  switch (filter[0]) {
    case 'has':
      return filter.length >= 2 && filter[1] !== '$id' && filter[1] !== '$type';
    case 'in':
      return filter.length >= 3 && (typeof filter[1] !== 'string' || Array.isArray(filter[2]));
    case '!in':
    case '!has':
    case 'none':
      return false;
    case '==':
    case '!=':
    case '>':
    case '>=':
    case '<':
    case '<=':
      return filter.length !== 3 || Array.isArray(filter[1]) || Array.isArray(filter[2]);
    case 'any':
    case 'all':
      return filter.slice(1).every((f) => isExpressionFilter(f) || typeof f === 'boolean');
    default:
      return true;
  }
}

describe('every filter answered', () => {
  const TRIP_LAYERS = [
    { id: 'trip-lines-planned', filter: ['all', ['==', ['get', 'role'], 'line'], ['==', ['get', 'kind'], 'planned']] },
    { id: 'trip-lines-recorded', filter: ['all', ['==', ['get', 'role'], 'line'], ['==', ['get', 'kind'], 'recorded']] },
    { id: 'trip-lines-lift', filter: ['==', ['get', 'role'], 'lift'] },
  ];

  it('is an expression MapLibre accepts, at rest and with a line selected', () => {
    const pairs = [
      ...core.routeFilters(LAYERS, 'routes', null),
      ...core.routeFilters(LAYERS, 'routes', { uuid: 'r-1' }),
      ...core.routeFilters(LAYERS, 'routes', { token: 'tok' }),
      ...core.routeFilters(LAYERS, 'routes', {}),
      ...core.tripLineFilters(TRIP_LAYERS, 't-1'),
      ...core.tripLineFilters(TRIP_LAYERS, 't-1', '2026-12-21'),
      ...core.tripLineFilters(TRIP_LAYERS, null, '2026-12-21'),
    ];
    for (const [id, filter] of pairs) {
      if (filter === null) continue;
      expect(isExpressionFilter(filter), `${id}: ${JSON.stringify(filter)}`).toBe(true);
    }
  });

  it('includes NEVER, which no feature passes', () => {
    expect(isExpressionFilter(core.NEVER)).toBe(true);
  });
});

// SNOW-1735: which line a tap opens where lines run together. Coordinates
// are screen px already: the tests project with the identity.
describe('pickLine', () => {
  const project = (c) => ({ x: c[0], y: c[1] });
  const notOpen = () => false;
  /** A horizontal route line at screen row `y`, from x = 0 to x = 100. */
  const routeAt = (uuid, y, extra = {}) => ({
    layer: { id: 'routes-line' },
    geometry: { type: 'LineString', coordinates: [[0, y], [100, y]] },
    properties: { uuid, ...extra },
  });
  const openIs = (uuid) => (f) => (f.properties || {}).uuid === uuid;

  it('answers null when nothing was hit', () => {
    expect(core.pickLine([], { x: 50, y: 0 }, project, notOpen)).toBeNull();
  });

  it('answers the one line hit without projecting anything', () => {
    const projectSpy = vi.fn(project);
    const only = routeAt('a', 0);

    expect(core.pickLine([only, routeAt('a', 0)], { x: 50, y: 6 }, projectSpy, notOpen)).toBe(only);
    expect(projectSpy).not.toHaveBeenCalled();
  });

  it('opens the nearest line, not the one drawn on top', () => {
    const top = routeAt('top', 6);
    const under = routeAt('under', 0);

    expect(core.pickLine([top, under], { x: 50, y: 0 }, project, notOpen)).toBe(under);
  });

  it('keeps the open line within the margin', () => {
    const open = routeAt('open', 4);
    const other = routeAt('other', 0);

    // The other line is 4px nearer: not more than the margin.
    expect(core.pickLine([other, open], { x: 50, y: 0 }, project, openIs('open'))).toBe(open);
  });

  it('gives the tap to a line more than the margin nearer than the open one', () => {
    const open = routeAt('open', 5);
    const other = routeAt('other', 0);

    expect(core.pickLine([open, other], { x: 50, y: 0 }, project, openIs('open'))).toBe(other);
  });

  it('gives a tie to the line drawn on top', () => {
    const top = routeAt('top', 2);
    const under = routeAt('under', 0);

    // Within 2px of each other: paint order decides.
    expect(core.pickLine([top, under], { x: 50, y: 0 }, project, notOpen)).toBe(top);
    // Exactly on top of each other, likewise.
    expect(core.pickLine([under, routeAt('same', 0)], { x: 50, y: 0 }, project, notOpen)).toBe(under);
  });

  it('counts several pieces of one line once, measuring the nearest', () => {
    // Route a's far piece is drawn on top, and its near piece is nearer than
    // b: a's pieces are one line, measured at its nearest.
    const farPiece = routeAt('a', 7);
    const nearPiece = routeAt('a', 0);
    const b = routeAt('b', 4);

    expect(core.pickLine([farPiece, b, nearPiece], { x: 50, y: 0 }, project, notOpen)).toBe(farPiece);
  });

  it('measures every part of a multi-part line', () => {
    const multi = {
      layer: { id: 'routes-line' },
      geometry: {
        type: 'MultiLineString',
        coordinates: [[[0, 20], [100, 20]], [[0, 0], [100, 0]]],
      },
      properties: { uuid: 'multi' },
    };
    const single = routeAt('single', 6);

    expect(core.pickLine([single, multi], { x: 50, y: 0 }, project, notOpen)).toBe(multi);
  });

  it('passes through a queued route', () => {
    const queued = routeAt('queued', 0, { queued: true });
    const other = routeAt('other', 6);

    expect(core.pickLine([queued, other], { x: 50, y: 0 }, project, notOpen)).toBe(other);
    expect(core.pickLine([queued], { x: 50, y: 0 }, project, notOpen)).toBeNull();
  });

  it('opens the line the tap is nearer where two run together then part', () => {
    // Both share x 0–50 at y = 0; from x = 50 a heads down and b up.
    const a = {
      layer: { id: 'routes-line' },
      geometry: { type: 'LineString', coordinates: [[0, 0], [50, 0], [100, 40]] },
      properties: { uuid: 'a' },
    };
    const b = {
      layer: { id: 'routes-line' },
      geometry: { type: 'LineString', coordinates: [[0, 0], [50, 0], [100, -40]] },
      properties: { uuid: 'b' },
    };

    expect(core.pickLine([a, b], { x: 90, y: -30 }, project, notOpen)).toBe(b);
    expect(core.pickLine([b, a], { x: 90, y: 30 }, project, notOpen)).toBe(a);
    // Where they run together, the one on top.
    expect(core.pickLine([b, a], { x: 20, y: 0 }, project, notOpen)).toBe(b);
  });

  it('tells routes, trips at rest, the open trip and the open tour apart', () => {
    expect(core.lineKey(routeAt('r', 0))).toBe('route:r');
    expect(core.lineKey({ layer: { id: 'routes-line' }, properties: { token: 't' } })).toBe('token:t');
    expect(core.lineKey({ layer: { id: 'trip-lines-lift' }, properties: { trip_uuid: 'u' } })).toBe('trip:u');
    expect(core.lineKey({ layer: { id: 'trip-route-leg-climb' }, properties: {} })).toBe('trip-route');
    expect(core.lineKey({ layer: { id: 'ski-tour-route-line' }, properties: {} })).toBe('tour-route');
  });
});

describe('segmentDistance2', () => {
  it('is the squared distance to the nearest point of the segment', () => {
    const a = { x: 0, y: 0 };
    const b = { x: 10, y: 0 };
    expect(core.segmentDistance2({ x: 5, y: 3 }, a, b)).toBe(9);
    expect(core.segmentDistance2({ x: 13, y: 4 }, a, b)).toBe(25);
    expect(core.segmentDistance2({ x: 3, y: 4 }, a, a)).toBe(25);
  });
});
