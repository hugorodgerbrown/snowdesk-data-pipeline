/*
 * tests/js/test_route_drawing_core.js — the one drawing every map draws a
 * saved route with (SNOW-1212).
 *
 * The map page, the trip page and the meeting picker all build their route
 * layers from this module, so what is asserted here holds on all three:
 * the legs below ROUTE_SLOPE_MINZOOM and the slope classes from it, the
 * flat line only for a route with no drawable legs, and the markers. The
 * map page's wiring of it — its cursor between the two
 * groups — stays in tests/js/test_map_route_leg_layers.js.
 */

import { readFileSync } from 'node:fs';

import { describe, expect, it } from 'vitest';

import '../../static/js/route_markers_core.js';
import '../../static/js/slope_classes_core.js';
import '../../static/js/route_slope_core.js';
import '../../static/js/route_legs_core.js';
import '../../static/js/route_lifts_core.js';
import '../../static/js/route_drawing_core.js';

const core = self.pwaRouteDrawingCore;

/** A legged, sampled route: up one segment, down the next. */
const ROUTE = {
  type: 'Feature',
  geometry: {
    type: 'LineString',
    coordinates: [[7.0, 46.0, 1500], [7.0, 46.005, 2100], [7.0, 46.01, 1900]],
  },
  properties: {
    slope: { points: [[7.0, 46.0], [7.0, 46.005], [7.0, 46.01]], angles: [12, 34] },
    legs: [
      { i: 1, from: 0, to: 0, climbing: true, point_from: 0, point_to: 1 },
      { i: 2, from: 1, to: 1, climbing: false, point_from: 1, point_to: 2 },
    ],
  },
};

const COLLECTION = { type: 'FeatureCollection', features: [ROUTE] };

/** The options a trip page passes. */
function options(extra) {
  return Object.assign({ prefix: 'p', sources: core.sourceIds('p') }, extra || {});
}

/**
 * A MapLibre stand-in that records what it is given.
 *
 * @param {Array<object>} [styleLayers] The style's own layers.
 * @returns {object}
 */
function recordingMap(styleLayers) {
  const sources = {};
  const layers = [];
  const images = [];
  return {
    sources,
    layers,
    images,
    getSource: (id) => sources[id] || null,
    addSource: (id, def) => { sources[id] = def; },
    addLayer: (def) => layers.push(def),
    hasImage: (id) => images.some((image) => image.id === id),
    addImage: (id, data, ratio) => images.push({ id, data, ratio }),
    getStyle: () => ({ layers: styleLayers || [] }),
  };
}

describe('lineLayers', () => {
  it('stacks the flat line, the legs and the slope classes, bottom first', () => {
    expect(core.lineLayers(options()).map((layer) => layer.id)).toEqual([
      'p-line-casing',
      'p-line',
      'p-leg-casing',
      'p-leg-climb',
      'p-leg-descent',
      'p-slope-line',
      'p-slope-unknown',
    ]);
  });

  it('draws the lift rides last, a line, its pylons and its stations, when asked (SNOW-994)', () => {
    const sources = { ...core.sourceIds('p'), lifts: 'p-lifts' };
    const layers = core.lineLayers(options({ sources }));
    const ids = layers.map((layer) => layer.id);
    const lift = layers.find((layer) => layer.id === 'p-lift');
    const stations = layers.find((layer) => layer.id === 'p-lift-stations');
    const leg = layers.find((layer) => layer.id === 'p-leg-climb');

    expect(ids.slice(-5)).toEqual([
      'p-slope-line', 'p-slope-unknown', 'p-lift', 'p-lift-pylons', 'p-lift-stations',
    ]);
    const pylons = layers.find((layer) => layer.id === 'p-lift-pylons');
    expect(pylons.filter).toEqual(['==', ['get', 'role'], 'pylon']);
    expect(pylons.minzoom).toBe(13);
    expect(pylons.paint['circle-stroke-color']).toBe('#0d9488');
    expect(lift.source).toBe('p-lifts');
    expect(lift.filter).toEqual(['==', ['get', 'role'], 'line']);
    expect(lift.paint['line-color']).toBe('#0d9488');
    // Thinner than the route's legs at every stop.
    expect(lift.paint['line-width'][4]).toBeLessThan(leg.paint['line-width'][4]);
    expect(stations.type).toBe('circle');
    expect(stations.filter).toEqual(['==', ['get', 'role'], 'station']);
    expect(stations.paint['circle-stroke-color']).toBe('#0d9488');
    expect(layers.some((layer) => layer.type === 'symbol')).toBe(false);
  });

  it('draws the risk marks first, under every casing, when asked (SNOW-1723)', () => {
    const opts = options();
    opts.sources = { ...opts.sources, risk: 'p-risk' };
    const layers = core.lineLayers(opts);
    expect(layers.map((layer) => layer.id).slice(0, 2)).toEqual(['p-risk', 'p-line-casing']);
    expect(layers.slice(1)).toEqual(core.lineLayers(options()));
    const css = readFileSync('src/css/main.css', 'utf-8');
    const token = (name) => css.match(new RegExp(`--color-slabs-${name}: (#[0-9a-f]{6})`))[1];
    expect(layers[0].paint['line-color'])
      .toEqual(['case', ['==', ['get', 'risk'], 'high'], token('high'), token('elevated')]);
    // High is wider at every stop, so the pair does not rest on hue alone.
    const width = layers[0].paint['line-width'];
    for (let i = 4; i < width.length; i += 2) expect(width[i][2]).toBeGreaterThan(width[i][3]);
  });

  it('adds no risk layer for a map without a risk source', () => {
    expect(core.lineLayers(options()).some((layer) => layer.id === 'p-risk')).toBe(false);
  });

  it('keeps the selected route\'s marks and dims every other\'s (SNOW-1723)', () => {
    const opts = options();
    opts.sources = { ...opts.sources, risk: 'p-risk' };
    const [mark] = core.lineLayers(opts);
    expect(core.selectionPaint([mark], { uuid: 'r-1' })).toEqual([[
      'p-risk', 'line-opacity', ['case', ['==', ['get', 'uuid'], 'r-1'], 1, core.SELECTION_FADE],
    ]]);
  });

  it('adds no lift layer for a map without a lifts source', () => {
    const ids = core.lineLayers(options()).map((layer) => layer.id);
    expect(ids.some((id) => id.includes('lift'))).toBe(false);
  });

  it('switches to the slope classes at ROUTE_SLOPE_MINZOOM', () => {
    const layers = core.lineLayers(options());
    const slope = layers.filter((layer) => layer.id.startsWith('p-slope'));

    expect(core.ROUTE_SLOPE_MINZOOM).toBe(14);
    for (const layer of slope) expect(layer.minzoom).toBe(14);
    const climb = layers.find((layer) => layer.id === 'p-leg-climb');
    expect(climb.paint['line-opacity']).toEqual(core.legCoreOpacity(1));
  });

  it('fades a sampled leg at z14 and keeps an unsampled one', () => {
    expect(core.legCoreOpacity(1)).toEqual([
      'step', ['zoom'], 1,
      14, ['case', ['==', ['get', 'sampled'], true], 0, 1],
    ]);
  });

  it('dashes the climb and not the descent', () => {
    const layers = core.lineLayers(options());
    const climb = layers.find((layer) => layer.id === 'p-leg-climb');
    const descent = layers.find((layer) => layer.id === 'p-leg-descent');

    expect(climb.paint['line-dasharray']).toEqual([2, 1.5]);
    expect(descent.paint).not.toHaveProperty('line-dasharray');
  });

  it('draws an SAC tour in the colours it is given, the climb solid (SNOW-1307)', () => {
    const colours = { climb: '#1d4ed8', descent: '#38bdf8' };
    const layers = core.lineLayers(options({ colours, solidClimb: true }));
    const climb = layers.find((layer) => layer.id === 'p-leg-climb');
    const descent = layers.find((layer) => layer.id === 'p-leg-descent');
    const marks = core.markLayers(options({ colours }));

    expect(climb.paint['line-color']).toBe('#1d4ed8');
    expect(climb.paint).not.toHaveProperty('line-dasharray');
    expect(climb.layout['line-cap']).toBe('round');
    expect(descent.paint['line-color']).toBe('#38bdf8');
    expect(marks[0].paint['circle-color']).toEqual(['case', ['get', 'climbing'], '#1d4ed8', '#38bdf8']);
  });

  it('haloes the open tour slimly below z14, its line a route\'s own (SNOW-1354)', () => {
    const plain = core.lineLayers(options());
    const layers = core.lineLayers(options({ halo: true }));
    const ids = layers.map((layer) => layer.id);
    const byId = (list, id) => list.find((layer) => layer.id === id);

    expect(ids).toEqual([
      'p-line-halo',
      'p-line-casing',
      'p-line',
      'p-leg-halo',
      'p-leg-casing',
      'p-leg-climb',
      'p-leg-descent',
      'p-slope-line',
      'p-slope-unknown',
    ]);
    for (const id of ['p-line-halo', 'p-leg-halo']) {
      const layer = byId(layers, id);
      expect(layer.paint['line-color']).toBe('#ffffff');
      // Gone from z14, where the slope classes set the line apart.
      expect(layer.maxzoom).toBe(core.ROUTE_SLOPE_MINZOOM);
    }
    // 1.25 px clear of the leg casing either side at z12 (5.5 → 8).
    expect(byId(layers, 'p-leg-halo').paint['line-width'][6]).toBe(8);
    // The flat halo keeps the flat casing's filter; the legs' has none.
    expect(byId(layers, 'p-line-halo').filter).toEqual(byId(layers, 'p-line-casing').filter);
    expect(byId(layers, 'p-leg-halo').filter).toBeUndefined();
    // Every other layer is exactly a saved route's.
    for (const layer of plain) expect(byId(layers, layer.id)).toEqual(layer);
  });

  it('draws a legless tour\'s flat line in the colour it is given (SNOW-1310)', () => {
    const layers = core.lineLayers(options({ colours: { climb: '#1d4ed8', descent: '#38bdf8', line: '#1d4ed8' } }));
    const plain = core.lineLayers(options());

    expect(layers.find((layer) => layer.id === 'p-line').paint['line-color']).toBe('#1d4ed8');
    expect(plain.find((layer) => layer.id === 'p-line').paint['line-color']).toBe(core.ROUTE_LINE_COLOUR);
  });

  it('keeps a route\'s own colours when given none', () => {
    const layers = core.lineLayers(options());
    const legs = self.pwaRouteLegsCore;

    expect(layers.find((layer) => layer.id === 'p-leg-climb').paint['line-color'])
      .toBe(legs.LEG_CLIMB_COLOUR);
    expect(layers.find((layer) => layer.id === 'p-leg-descent').paint['line-color'])
      .toBe(legs.LEG_DESCENT_COLOUR);
  });

  it('keeps a legged route off the flat line by default', () => {
    const [casing, line] = core.lineLayers(options());

    expect(casing.filter).toEqual(['!', ['has', 'legs']]);
    expect(line.filter).toEqual(['!', ['has', 'legs']]);
  });

  it('takes the caller\'s flat filters, and none at all when given null', () => {
    const [casing, line] = core.lineLayers(options({
      casingFilter: ['==', 1, 1],
      lineFilter: null,
    }));

    expect(casing.filter).toEqual(['==', 1, 1]);
    expect(line).not.toHaveProperty('filter');
  });

  it('adds every layer hidden when asked to', () => {
    const layers = core.lineLayers(options({ visible: false }))
      .concat(core.markLayers(options({ visible: false })));

    for (const layer of layers) expect(layer.layout.visibility).toBe('none');
  });
});

describe('markLayers', () => {
  it('stacks the transitions, their numbers and the end markers', () => {
    const layers = core.markLayers(options({ textFont: ['Inter Regular'] }));

    expect(layers.map((layer) => layer.id))
      .toEqual(['p-transitions', 'p-transition-labels', 'p-endpoints']);
    expect(layers[0].minzoom).toBe(core.TRANSITION_MINZOOM);
    expect(layers[1].layout['text-font']).toEqual(['Inter Regular']);
    expect(layers[2].minzoom).toBe(core.ENDPOINT_MINZOOM);
  });
});

describe('sourceData', () => {
  it('cuts the route into its legs, transitions and ends', () => {
    const data = core.sourceData(COLLECTION);

    expect(data.legs.features).toHaveLength(2);
    expect(data.transitions.features).toHaveLength(1);
    expect(data.endpoints.features).toHaveLength(2);
    expect(data.slopes.features).toHaveLength(2);
    expect(data.route.features[0].properties).toHaveProperty('legs');
  });

  it('strips legs it cannot draw, so the flat line keeps the route', () => {
    const broken = structuredClone(ROUTE);
    delete broken.properties.legs[1].point_to;

    const data = core.sourceData({ type: 'FeatureCollection', features: [broken] });

    expect(data.legs.features).toEqual([]);
    expect(data.route.features[0].properties).not.toHaveProperty('legs');
  });

  it('answers empty collections for nothing at all', () => {
    const data = core.sourceData(null);

    for (const key of Object.keys(data)) expect(data[key].features).toEqual([]);
  });
});

describe('styleTextFont', () => {
  it('takes the first literal stack a symbol layer names', () => {
    const font = core.styleTextFont({
      layers: [
        { type: 'line' },
        { type: 'symbol', layout: { 'text-font': ['get', 'font'] } },
        { type: 'symbol', layout: { 'text-font': ['Frutiger Regular'] } },
      ],
    });

    expect(font).toEqual(['Frutiger Regular']);
  });

  it('falls back to Noto Sans for a style with no labels', () => {
    expect(core.styleTextFont(null)).toEqual(['Noto Sans Regular']);
  });
});

describe('install', () => {
  it('adds the five sources and every layer under one prefix', () => {
    const map = recordingMap([{ type: 'symbol', layout: { 'text-font': ['Inter Regular'] } }]);

    const ids = core.install(map, COLLECTION, { prefix: 'trip-route' });

    expect(Object.keys(map.sources)).toEqual([
      'trip-route', 'trip-route-legs', 'trip-route-slopes',
      'trip-route-transitions', 'trip-route-endpoints',
    ]);
    expect(ids).toEqual(core.sourceIds('trip-route'));
    expect(map.layers).toHaveLength(10);
    const labels = map.layers.find((layer) => layer.id === 'trip-route-transition-labels');
    expect(labels.layout['text-font']).toEqual(['Inter Regular']);
  });

  it('registers the two end markers once, at the core pixel ratio', () => {
    const map = recordingMap();

    core.install(map, COLLECTION, { prefix: 'a' });
    core.install(map, COLLECTION, { prefix: 'b' });

    expect(map.images.map((image) => image.id)).toEqual([core.START_ICON, core.END_ICON]);
    expect(map.images[0].ratio).toEqual({ pixelRatio: self.pwaRouteMarkersCore.PIXEL_RATIO });
  });

  it('adds the lift rides and draws them, when asked', () => {
    // A recorded trip on the map: its slope classes leave a ride out, so
    // the ride is drawn in teal over the legs at every zoom.
    const map = recordingMap();
    const lifted = {
      type: 'FeatureCollection',
      features: [{
        ...ROUTE,
        properties: {
          ...ROUTE.properties,
          lift_ranges: [{ i: 1, from: 0, to: 0, point_from: 0, point_to: 1, kind: 'gondola' }],
        },
      }],
    };

    const ids = core.install(map, lifted, { prefix: 'trip-route', lifts: true });

    expect(ids.lifts).toBe('trip-route-lifts');
    expect(map.sources['trip-route-lifts'].data.features.map((f) => f.properties.role).slice(0, 3))
      .toEqual(['line', 'station', 'station']);
    expect(map.layers.map((layer) => layer.id)).toEqual(
      expect.arrayContaining(['trip-route-lift', 'trip-route-lift-pylons', 'trip-route-lift-stations']),
    );
  });

  it('adds no lift source unless asked', () => {
    const map = recordingMap();

    core.install(map, COLLECTION, { prefix: 'trip-route' });

    expect(map.sources).not.toHaveProperty('trip-route-lifts');
  });

  it('is free to call again on a style reload', () => {
    const map = recordingMap();

    core.install(map, COLLECTION, { prefix: 'trip-route' });
    core.install(map, COLLECTION, { prefix: 'trip-route' });

    expect(map.layers).toHaveLength(10);
  });
});

describe('selectionPaint — one route lit, the rest dimmed (2026-11-26)', () => {
  /** The layers the map page draws, with a lift source, in paint order. */
  const LAYERS = (() => {
    const options = {
      prefix: 'routes',
      sources: {
        route: 'routes', legs: 'route-legs', slopes: 'routes-slopes',
        transitions: 'route-transitions', endpoints: 'route-endpoints', lifts: 'route-lifts',
      },
    };
    return core.lineLayers(options).concat(core.markLayers(options));
  })();

  /** The value painted on one layer's property. */
  const paintOf = (paint, id, property) => {
    const entry = paint.find(([layer, prop]) => layer === id && prop === property);
    return entry ? entry[2] : 'missing';
  };

  const match = ['==', ['get', 'uuid'], 'r-1'];

  it('keeps the selected route\'s opacity and fades every other route\'s', () => {
    const paint = core.selectionPaint(LAYERS, { uuid: 'r-1' });

    expect(paintOf(paint, 'routes-line-casing', 'line-opacity'))
      .toEqual(['case', match, 0.55, 0.55 * core.SELECTION_FADE]);
    // Unset is MapLibre's 1.
    expect(paintOf(paint, 'routes-line', 'line-opacity'))
      .toEqual(['case', match, 1, core.SELECTION_FADE]);
    expect(paintOf(paint, 'routes-lift-stations', 'circle-stroke-opacity'))
      .toEqual(['case', match, 1, core.SELECTION_FADE]);
    expect(paintOf(paint, 'routes-endpoints', 'icon-opacity'))
      .toEqual(['case', match, 1, core.SELECTION_FADE]);
  });

  it('keeps a zoom step outermost, with the selection inside each output', () => {
    // MapLibre refuses a zoom expression nested in a `case`.
    const sampled = ['case', ['==', ['get', 'sampled'], true], 0, 1];

    expect(paintOf(core.selectionPaint(LAYERS, { uuid: 'r-1' }), 'routes-leg-climb', 'line-opacity'))
      .toEqual([
        'step', ['zoom'], ['case', match, 1, core.SELECTION_FADE],
        core.ROUTE_SLOPE_MINZOOM, ['case', match, sampled, ['*', core.SELECTION_FADE, sampled]],
      ]);
  });

  it('names a pending share by its token, which is all it carries', () => {
    expect(paintOf(core.selectionPaint(LAYERS, { token: 'tok' }), 'routes-line', 'line-opacity'))
      .toEqual(['case', ['==', ['get', 'token'], 'tok'], 1, core.SELECTION_FADE]);
  });

  it('dims every route while the panel shows a line drawn elsewhere', () => {
    // A trip's or a tour's line is not in these layers.
    const paint = core.selectionPaint(LAYERS, {});

    expect(paintOf(paint, 'routes-line', 'line-opacity')).toBe(core.SELECTION_FADE);
    expect(paintOf(paint, 'routes-line-casing', 'line-opacity')).toBe(0.55 * core.SELECTION_FADE);
  });

  it('puts the drawing\'s own opacities back with nothing selected', () => {
    const paint = core.selectionPaint(LAYERS, null);

    expect(paintOf(paint, 'routes-line-casing', 'line-opacity')).toBe(0.55);
    expect(paintOf(paint, 'routes-leg-climb', 'line-opacity')).toEqual(core.legCoreOpacity(1));
    // Unset again, so MapLibre's default comes back.
    expect(paintOf(paint, 'routes-line', 'line-opacity')).toBeUndefined();
  });

  it('touches only the opacities, on every route layer', () => {
    const paint = core.selectionPaint(LAYERS, { uuid: 'r-1' });

    expect(new Set(paint.map(([id]) => id))).toEqual(new Set(LAYERS.map((layer) => layer.id)));
    expect(paint.every(([, property]) => property.endsWith('-opacity'))).toBe(true);
  });
  it('selects by any property a `{key, value}` names (2026-12-04)', () => {
    const layers = [{ id: 'pins', type: 'circle', paint: { 'circle-opacity': 0.95 } }];
    const paint = core.selectionPaint(layers, { key: 'short_id', value: 'p-1' });
    expect(paintOf(paint, 'pins', 'circle-opacity'))
      .toEqual(['case', ['==', ['get', 'short_id'], 'p-1'], 0.95, 0.95 * core.SELECTION_FADE]);
    expect(core.SELECTION_PAINT.circle).toEqual(['circle-opacity', 'circle-stroke-opacity']);
  });

  it('fades a fill layer, and lights the selected feature as its layer\'s lit says (2026-12-04)', () => {
    const own = ['case', ['get', 'in_force'], 0.2, 0.06];
    const layers = [
      { id: 'zones-fill', type: 'fill', paint: { 'fill-opacity': own }, lit: { 'fill-opacity': 0.2 } },
    ];
    const paint = core.selectionPaint(layers, { uuid: 'z-1' });

    expect(paintOf(paint, 'zones-fill', 'fill-opacity')).toEqual(
      ['case', ['==', ['get', 'uuid'], 'z-1'], 0.2, ['*', core.SELECTION_FADE, own]],
    );
    // Nothing selected: the layer's own opacity, not its lit one.
    expect(paintOf(core.selectionPaint(layers, null), 'zones-fill', 'fill-opacity')).toBe(own);
  });
});

describe('kindLineLayers — every trip line at rest (SNOW-1731)', () => {
  const layers = core.kindLineLayers({ prefix: 't', source: 't-src', visible: true });
  const byId = (id) => layers.find((layer) => layer.id === id);
  const css = readFileSync('src/css/main.css', 'utf-8');
  const token = (name) => css.match(new RegExp(`--color-${name}:\\s*(#[0-9a-f]{6})`))[1];

  it('draws two casings, then Planned, Recorded and the lift rides, from one source', () => {
    expect(layers.map((layer) => layer.id)).toEqual([
      't-planned-casing', 't-recorded-casing', 't-planned', 't-recorded', 't-lift',
    ]);
    expect(layers.every((layer) => layer.source === 't-src')).toBe(true);
    expect(layers.every((layer) => layer.layout.visibility === 'visible')).toBe(true);
  });

  it('dashes a Planned line in blue and draws a Recorded one solid green, from the tokens', () => {
    expect(byId('t-planned').paint['line-color']).toBe(token('line-planned'));
    expect(byId('t-planned').paint['line-dasharray']).toBeDefined();
    expect(byId('t-planned').filter).toEqual(
      ['all', ['==', ['get', 'role'], 'line'], ['==', ['get', 'kind'], 'planned']],
    );
    expect(byId('t-recorded').paint['line-color']).toBe(token('line-recorded'));
    expect(byId('t-recorded').paint).not.toHaveProperty('line-dasharray');
  });

  it('draws a lift ride thin and dashed, thinner than the line at every zoom', () => {
    const lift = byId('t-lift');
    expect(lift.paint['line-color']).toBe(token('line-lift'));
    expect(lift.paint['line-dasharray']).toBeDefined();
    expect(lift.filter).toEqual(['==', ['get', 'role'], 'lift']);
    const thin = lift.paint['line-width'];
    const line = byId('t-recorded').paint['line-width'];
    for (let i = 4; i < thin.length; i += 2) expect(thin[i]).toBeLessThan(line[i]);
  });

  it('hides every layer when the overlay is off', () => {
    const hidden = core.kindLineLayers({ prefix: 't', source: 't-src', visible: false });
    expect(hidden.every((layer) => layer.layout.visibility === 'none')).toBe(true);
  });

  it('cases each kind under its own line, both casings under both lines (SNOW-1742)', () => {
    const line = ['==', ['get', 'role'], 'line'];
    expect(byId('t-planned-casing').filter).toEqual(byId('t-planned').filter);
    expect(byId('t-recorded-casing').filter).toEqual(byId('t-recorded').filter);
    expect(byId('t-recorded-casing').filter)
      .toEqual(['all', line, ['==', ['get', 'kind'], 'recorded']]);
    const ids = layers.map((layer) => layer.id);
    const lowestLine = Math.min(ids.indexOf('t-planned'), ids.indexOf('t-recorded'));
    expect(ids.indexOf('t-planned-casing')).toBeLessThan(lowestLine);
    expect(ids.indexOf('t-recorded-casing')).toBeLessThan(lowestLine);
  });

  it('shows the planned pair and the recorded three each by its own switch (SNOW-1742)', () => {
    const shown = (defs) => Object.fromEntries(
      defs.map((layer) => [layer.id, layer.layout.visibility === 'visible']),
    );
    expect(shown(core.kindLineLayers({
      prefix: 't', source: 't-src', plannedVisible: false, recordedVisible: true,
    }))).toEqual({
      't-planned-casing': false,
      't-recorded-casing': true,
      't-planned': false,
      't-recorded': true,
      't-lift': true,
    });
    expect(shown(core.kindLineLayers({
      prefix: 't', source: 't-src', plannedVisible: true, recordedVisible: false,
    }))).toEqual({
      't-planned-casing': true,
      't-recorded-casing': false,
      't-planned': true,
      't-recorded': false,
      't-lift': false,
    });
  });

  it('fades as a route does while another line is selected', () => {
    const paint = core.selectionPaint(layers, {});
    expect(paint.length).toBeGreaterThan(0);
    expect(paint.every(([, property]) => property.endsWith('-opacity'))).toBe(true);
  });
});
