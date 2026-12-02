/*
 * tests/js/test_map_layer_tuning_core.js — the pure half of the staff panel
 * that tunes the map's overlays (static/js/map_layer_tuning_core.js).
 *
 * What is pinned: a scale reaches numbers, zoom curves (inside their
 * outputs) and other expressions; an opacity is an absolute level at every
 * zoom that keeps the map's own steps inside it, and the panel reads the
 * map's own level for a field left as drawn; a stored tuning is clamped to
 * its fields; Route line holds the casing, halo and lifts to it;
 * each target matches the layers it names and no other; reconcile writes
 * only what differs, re-bases when the map moves a value itself, and puts
 * the map's own value back at the default; a "from zoom" moves a layer
 * group by its distance from the default and moves the zoom control's
 * gates; the fade sits under the lowest tuned overlay.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_layer_tuning_core.js';

const core = window.pwaMapLayerTuningCore;

/** A fake map's paint: `"id|property"` → value. */
function paintOf(entries) {
  const paint = new Map(Object.entries(entries));
  return {
    read: (id, property) => paint.get(`${id}|${property}`),
    write: (writes) => {
      for (const [id, property, value] of writes) paint.set(`${id}|${property}`, value);
    },
  };
}

const tuned = (values) => core.normaliseTuning({ ...core.TUNING_DEFAULTS, ...values });

describe('scale', () => {
  it('multiplies a number, treating unset as 1', () => {
    expect(core.scale(0.55, 2)).toBe(1.1);
    expect(core.scale(undefined, 0.5)).toBe(0.5);
  });

  it('scales a zoom interpolate inside its outputs', () => {
    const width = ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 7];
    expect(core.scale(width, 2)).toEqual(['interpolate', ['linear'], ['zoom'], 6, 6, 12, 14]);
  });

  it('scales a zoom step inside its outputs', () => {
    expect(core.scale(['step', ['zoom'], 1, 14, 0.5], 0.5)).toEqual(['step', ['zoom'], 0.5, 14, 0.25]);
  });

  it('holds a number at its limit, inside a zoom curve too', () => {
    expect(core.scale(0.8, 2, 1)).toBe(1);
    expect(core.scale(['step', ['zoom'], 0.8, 14, 0.4], 2, 1)).toEqual(['step', ['zoom'], 1, 14, 0.8]);
  });

  it('wraps any other expression in a product', () => {
    const dimmed = ['case', ['==', ['get', 'uuid'], 'a'], 1, 0.3];
    expect(core.scale(dimmed, 1.5)).toEqual(['*', 1.5, dimmed]);
  });
});

describe('level', () => {
  const dimmed = ['case', ['==', ['get', 'uuid'], 'a'], 1, 0.3];
  const fade = ['interpolate', ['linear'], ['zoom'], 8.5, ['case', ['get', 't'], 0, ['get', 's'], 0.773, 0.5], 10, ['case', ['get', 't'], 0, ['get', 's'], 0.124, 0.08]];

  it('reads a number, unset as 1, and a case at its strongest output', () => {
    expect(core.level(0.4)).toBe(0.4);
    expect(core.level(undefined)).toBe(1);
    expect(core.level(dimmed)).toBe(1);
    expect(core.level(['match', ['get', 'k'], 'a', 0.2, 'b', 0.6, 0.1])).toBe(0.6);
    expect(core.level(['*', 0.5, dimmed])).toBe(0.5);
  });

  it('reads a zoom curve at a zoom, or at its strongest output without one', () => {
    expect(core.level(fade)).toBe(0.773);
    expect(core.level(fade, 8)).toBe(0.773);
    expect(core.level(fade, 12)).toBe(0.124);
    expect(core.level(fade, 9.25)).toBeCloseTo((0.773 + 0.124) / 2, 4);
    expect(core.level(['step', ['zoom'], 1, 14, 0.4], 15)).toBe(0.4);
  });
});

describe('setLevel', () => {
  it('sets a number, and leaves it as drawn for null', () => {
    expect(core.setLevel(0.5, 0.8)).toBe(0.8);
    expect(core.setLevel(undefined, 0.3)).toBe(0.3);
    expect(core.setLevel(0.5, null)).toBe(0.5);
  });

  it('brings every output of a zoom curve to the level, keeping each case\'s steps', () => {
    const fade = ['interpolate', ['linear'], ['zoom'], 8.5, ['case', ['get', 's'], 0.8, 0.5], 10, ['case', ['get', 's'], 0.1, 0.05]];
    const set = core.setLevel(fade, 1);
    expect(core.level(set, 8)).toBe(1);
    expect(core.level(set, 12)).toBe(1);
    expect(set[6]).toEqual(['*', 10, ['case', ['get', 's'], 0.1, 0.05]]);
  });

  it('leaves what the map draws at 0 at 0', () => {
    expect(core.setLevel(0, 0.6)).toBe(0);
    expect(core.setLevel(['step', ['zoom'], 0.5, 11, 0], 1)).toEqual(['step', ['zoom'], 1, 11, 0]);
  });
});

describe('normaliseTuning', () => {
  it('is the defaults for nothing stored', () => {
    expect(core.normaliseTuning(null)).toEqual(core.TUNING_DEFAULTS);
  });

  it('clamps and rounds each value to its field, and reads the switch strictly', () => {
    const tuning = core.normaliseTuning({
      basemapFade: 200, routeWidth: 10, problemTerrain: '49.6', steepTerrain: 300, pins: 'loud', smoothTerrain: 'yes',
    });
    expect(tuning.basemapFade).toBe(90);
    expect(tuning.routeWidth).toBe(50);
    expect(tuning.problemTerrain).toBe(50);
    expect(tuning.steepTerrain).toBe(100);
    expect(tuning.pins).toBeNull();
    expect(tuning.smoothTerrain).toBe(false);
  });
});

describe('TARGETS', () => {
  const layerIds = [
    'bulletin-terrain-raster', 'terrain-filter-raster', 'regions-fill', 'regions-subgrade',
    'regions-line', 'regions-edge', 'sub-regions-line', 'routes-line', 'routes-line-casing',
    'routes-leg-halo', 'trip-route-leg-climb', 'ski-tour-route-line-halo', 'resorts-pin',
    'resorts-label', 'regions-label', 'water', 'contour_line', 'routes-transitions',
  ];
  const fieldsOf = (id) => core.TARGETS.filter((t) => t.match.test(id)).map((t) => t.field).sort();

  it('matches each overlay to its slider', () => {
    expect(fieldsOf('regions-line')).toEqual(['regionLines']);
    expect(fieldsOf('routes-line')).toEqual(['routeLine', 'routeWidth']);
    expect(fieldsOf('routes-line-casing')).toEqual(['routeCasing', 'routeWidth']);
    expect(fieldsOf('ski-tour-route-line-halo')).toEqual(['routeHalo', 'routeWidth']);
    expect(fieldsOf('trip-route-leg-climb')).toEqual(['routeLine', 'routeWidth']);
    expect(fieldsOf('bulletin-terrain-raster')).toEqual(['problemTerrain', 'smoothTerrain']);
    expect(fieldsOf('resorts-label')).toEqual(['labels']);
    expect(fieldsOf('routes-lift')).toEqual(['routeLine']);
  });

  it('leaves the base map and the route marks alone', () => {
    for (const id of ['water', 'contour_line', 'routes-transitions']) expect(fieldsOf(id)).toEqual([]);
  });

  it('never writes one layer property from two sliders', () => {
    const owners = new Map();
    const types = ['raster', 'fill', 'line', 'circle', 'symbol'];
    for (const id of layerIds) {
      for (const type of types) {
        for (const target of core.TARGETS.filter((t) => t.match.test(id))) {
          for (const property of target.properties(type)) {
            const key = `${id}|${type}|${property}`;
            expect(owners.get(key), key).toBeUndefined();
            owners.set(key, target.field);
          }
        }
      }
    }
  });

  it('has a field for every target', () => {
    const names = core.FIELDS.map((field) => field.name);
    for (const target of core.TARGETS) expect(names).toContain(target.field);
  });
});

describe('reconcile', () => {
  const layers = [
    { id: 'bulletin-terrain-raster', type: 'raster' },
    { id: 'routes-line-casing', type: 'line' },
  ];

  it('writes nothing for the defaults', () => {
    const paint = paintOf({ 'bulletin-terrain-raster|raster-opacity': 0.5 });
    expect(core.reconcile(layers, paint.read, core.TUNING_DEFAULTS, new Map())).toEqual([]);
  });

  it('sets each opacity absolutely, scales the width, and writes them once', () => {
    const paint = paintOf({
      'bulletin-terrain-raster|raster-opacity': 0.5,
      'routes-line-casing|line-opacity': 0.55,
      'routes-line-casing|line-width': ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 7],
    });
    const memory = new Map();
    const tuning = tuned({ problemTerrain: 90, routeCasing: 0, routeWidth: 200, smoothTerrain: true });
    const writes = core.reconcile(layers, paint.read, tuning, memory);
    expect(writes).toEqual([
      ['bulletin-terrain-raster', 'raster-opacity', 0.9],
      ['routes-line-casing', 'line-opacity', 0],
      ['routes-line-casing', 'line-width', ['interpolate', ['linear'], ['zoom'], 6, 6, 12, 14]],
      ['bulletin-terrain-raster', 'raster-resampling', 'linear'],
    ]);
    paint.write(writes);
    expect(core.reconcile(layers, paint.read, tuning, memory)).toEqual([]);
  });

  it('holds the casing, the halo and the lifts to the route line', () => {
    const routeLayers = [
      { id: 'routes-line', type: 'line' },
      { id: 'routes-line-casing', type: 'line' },
      { id: 'routes-lift', type: 'line' },
    ];
    const paint = paintOf({
      'routes-line|line-opacity': 1,
      'routes-line-casing|line-opacity': 0.6,
      'routes-lift|line-opacity': 0.9,
    });
    const memory = new Map();
    paint.write(core.reconcile(routeLayers, paint.read, tuned({ routeLine: 0 }), memory));
    expect(routeLayers.map((l) => paint.read(l.id, 'line-opacity'))).toEqual([0, 0, 0]);
    paint.write(core.reconcile(routeLayers, paint.read, tuned({ routeLine: 50, routeCasing: 80 }), memory));
    expect(routeLayers.map((l) => paint.read(l.id, 'line-opacity'))).toEqual([0.5, 0.4, 0.45]);
  });

  it('moves the leg colours\' hand-over to the slope classes with Route slope angle', () => {
    const leg = [{ id: 'routes-leg-climb', type: 'line' }];
    const core14 = ['step', ['zoom'], 1, 14, ['case', ['==', ['get', 'sampled'], true], 0, 1]];
    const paint = paintOf({ 'routes-leg-climb|line-opacity': core14 });
    const writes = core.reconcile(leg, paint.read, tuned({ routeSlopesFrom: 12 }), new Map());
    expect(writes).toEqual([['routes-leg-climb', 'line-opacity', ['step', ['zoom'], 1, 12, core14[4]]]]);
  });

  it('keeps an absolute opacity when the map moves its own value', () => {
    const paint = paintOf({ 'bulletin-terrain-raster|raster-opacity': 0.5 });
    const memory = new Map();
    const tuning = tuned({ problemTerrain: 80 });
    paint.write(core.reconcile(layers, paint.read, tuning, memory));
    expect(paint.read('bulletin-terrain-raster', 'raster-opacity')).toBe(0.8);
    // The Bulletin step moves to 0.25: still 80 %. Switched off: off.
    paint.write([['bulletin-terrain-raster', 'raster-opacity', 0.25]]);
    paint.write(core.reconcile(layers, paint.read, tuning, memory));
    expect(paint.read('bulletin-terrain-raster', 'raster-opacity')).toBe(0.8);
    paint.write([['bulletin-terrain-raster', 'raster-opacity', 0]]);
    expect(core.reconcile(layers, paint.read, tuning, memory)).toEqual([]);
  });

  it('puts the map\'s own value back as drawn and forgets it', () => {
    const paint = paintOf({ 'routes-line-casing|line-opacity': 0.55 });
    const memory = new Map();
    paint.write(core.reconcile(layers, paint.read, tuned({ routeCasing: 100 }), memory));
    expect(paint.read('routes-line-casing', 'line-opacity')).toBe(1);
    const writes = core.reconcile(layers, paint.read, core.TUNING_DEFAULTS, memory);
    expect(writes).toEqual([['routes-line-casing', 'line-opacity', 0.55]]);
    expect(memory.has('routes-line-casing|line-opacity')).toBe(false);
  });

  it('keeps the map\'s dimming of a route while another is open', () => {
    const line = [{ id: 'routes-line', type: 'line' }];
    const paint = paintOf({ 'routes-line|line-opacity': 1 });
    const memory = new Map();
    const tuning = tuned({ routeLine: 80 });
    paint.write(core.reconcile(line, paint.read, tuning, memory));
    expect(paint.read('routes-line', 'line-opacity')).toBe(0.8);
    // A trip opens: the map dims every saved route to 30 % of its own.
    core.forget(memory, 'routes-line', 'line-opacity');
    paint.write([['routes-line', 'line-opacity', 0.3]]);
    paint.write(core.reconcile(line, paint.read, tuning, memory));
    expect(paint.read('routes-line', 'line-opacity')).toBe(0.24);
    // It closes: the map writes 1 again.
    core.forget(memory, 'routes-line', 'line-opacity');
    paint.write([['routes-line', 'line-opacity', 1]]);
    paint.write(core.reconcile(line, paint.read, tuning, memory));
    expect(paint.read('routes-line', 'line-opacity')).toBe(0.8);
  });

  it('drops what it knew of a layer no longer on the map', () => {
    const paint = paintOf({ 'routes-line-casing|line-opacity': 0.55 });
    const memory = new Map();
    core.reconcile(layers, paint.read, tuned({ routeCasing: 50 }), memory);
    expect(memory.has('routes-line-casing|line-opacity')).toBe(true);
    core.reconcile([], paint.read, tuned({ routeCasing: 50 }), memory);
    expect(memory.size).toBe(0);
  });
});

describe('reconcileZoom', () => {
  const layers = [
    { id: 'routes-transitions', type: 'circle', minzoom: 11 },
    { id: 'routes-transition-labels', type: 'symbol', minzoom: 11, maxzoom: 18 },
    { id: 'routes-line', type: 'line' },
  ];

  it('writes nothing for the defaults', () => {
    expect(core.reconcileZoom(layers, core.TUNING_DEFAULTS, new Map())).toEqual([]);
  });

  it('moves a mark\'s first zoom, keeping its last', () => {
    const memory = new Map();
    expect(core.reconcileZoom(layers, tuned({ routeNumbersFrom: 8.5 }), memory)).toEqual([
      ['routes-transitions', 8.5, 24],
      ['routes-transition-labels', 8.5, 18],
    ]);
    const moved = layers.map((l) => (l.minzoom === 11 ? { ...l, minzoom: 8.5 } : l));
    expect(core.reconcileZoom(moved, tuned({ routeNumbersFrom: 8.5 }), memory)).toEqual([]);
    expect(core.reconcileZoom(moved, core.TUNING_DEFAULTS, memory)).toEqual([
      ['routes-transitions', 11, 24],
      ['routes-transition-labels', 11, 18],
    ]);
    expect(memory.size).toBe(0);
  });

  it('keeps its keys through a paint reconcile', () => {
    const memory = new Map();
    core.reconcileZoom(layers, tuned({ routeNumbersFrom: 13 }), memory);
    core.reconcile(layers, () => undefined, core.TUNING_DEFAULTS, memory);
    expect(memory.has('routes-transitions|minzoom')).toBe(true);
  });

  it('rounds a zoom to the half and holds the terrain at z11 or later', () => {
    expect(core.normaliseTuning({ routeEndsFrom: 9.3, terrainFrom: 9 })).toMatchObject({ routeEndsFrom: 9.5, terrainFrom: 11 });
  });
});

describe('drawnLevel', () => {
  const layers = [
    { id: 'regions-fill', type: 'fill' },
    { id: 'routes-line', type: 'line' },
  ];
  const fade = ['interpolate', ['linear'], ['zoom'], 8.5, ['case', ['get', 's'], 0.773, 0.5], 10, ['case', ['get', 's'], 0.124, 0.08]];

  it('is the map\'s own level at the zoom, in whole %', () => {
    const paint = paintOf({ 'regions-fill|fill-opacity': fade });
    expect(core.drawnLevel('dangerFill', layers, paint.read, 8, new Map())).toBe(77);
    expect(core.drawnLevel('dangerFill', layers, paint.read, 11, new Map())).toBe(12);
    expect(core.drawnLevel('routeLine', layers, paint.read, 11, new Map())).toBe(100);
  });

  it('reads what the map drew, not what the tuning wrote over it', () => {
    const paint = paintOf({ 'regions-fill|fill-opacity': 0.5 });
    const memory = new Map();
    paint.write(core.reconcile(layers, paint.read, tuned({ dangerFill: 90 }), memory));
    expect(core.drawnLevel('dangerFill', layers, paint.read, 8, memory)).toBe(50);
  });

  it('is null with none of the field\'s layers on the map', () => {
    expect(core.drawnLevel('problemTerrain', layers, () => undefined, 12, new Map())).toBeNull();
  });
});

describe('the zoom scale', () => {
  it('moves a layer group by the slider\'s distance from its default', () => {
    const tours = [
      { id: 'ski-tours-line', type: 'line', minzoom: 9 },
      { id: 'ski-tours-summit-label', type: 'symbol', minzoom: 10 },
    ];
    expect(core.reconcileZoom(tours, tuned({ skiToursFrom: 11 }), new Map())).toEqual([
      ['ski-tours-line', 11, 24],
      ['ski-tours-summit-label', 12, 24],
    ]);
  });

  it('moves the place review\'s dots and leader lines together (SNOW-1616)', () => {
    const places = [
      { id: 'edit_places_leaders', type: 'line', minzoom: 9 },
      { id: 'edit_places_resorts', type: 'circle', minzoom: 9 },
      { id: 'edit_places_dots', type: 'circle', minzoom: 9 },
    ];
    expect(core.TUNING_DEFAULTS.editPlacesFrom).toBe(9);
    expect(core.reconcileZoom(places, core.TUNING_DEFAULTS, new Map())).toEqual([]);
    expect(core.reconcileZoom(places, tuned({ editPlacesFrom: 6.5 }), new Map())).toEqual([
      ['edit_places_leaders', 6.5, 24],
      ['edit_places_resorts', 6.5, 24],
      ['edit_places_dots', 6.5, 24],
    ]);
  });

  it('gives the zoom control\'s gates the tuned zooms, and null at the default', () => {
    expect(core.gateZooms(core.TUNING_DEFAULTS)).toEqual({
      terrain_filter: null, problem_terrain: null, route_slopes: null,
      rest_zones: null, ski_routes: null, region_select: null,
    });
    expect(core.gateZooms(tuned({ terrainFrom: 13, regionSelectUpTo: 8 }))).toMatchObject({
      terrain_filter: 13, problem_terrain: 13, region_select: 8, route_slopes: null,
    });
  });

  it('moves a step\'s threshold, held short of its neighbours', () => {
    expect(core.retarget(['step', ['zoom'], 1, 14, 0], 14, 12)).toEqual(['step', ['zoom'], 1, 12, 0]);
    expect(core.retarget(['step', ['zoom'], 1, 10, 0.5, 14, 0], 14, 9)).toEqual(['step', ['zoom'], 1, 10, 0.5, 10.01, 0]);
    expect(core.retarget(0.5, 14, 12)).toBe(0.5);
  });
});

describe('forget', () => {
  it('drops one property, or every property of a layer', () => {
    const memory = new Map([
      ['a|line-opacity', {}], ['a|line-width', {}], ['ab|line-opacity', {}],
    ]);
    core.forget(memory, 'a', 'line-width');
    expect([...memory.keys()]).toEqual(['a|line-opacity', 'ab|line-opacity']);
    core.forget(memory, 'a');
    expect([...memory.keys()]).toEqual(['ab|line-opacity']);
  });
});

describe('the fade', () => {
  it('goes under the lowest tuned overlay', () => {
    const order = ['background', 'water', 'relief', 'terrain-filter-raster', 'regions-fill', 'routes-line'];
    expect(core.fadeAnchor(order)).toBe('terrain-filter-raster');
    expect(core.fadeAnchor([core.FADE_LAYER_ID, 'water', 'regions-fill'])).toBe('regions-fill');
  });

  it('has nowhere to go without an overlay', () => {
    expect(core.fadeAnchor(['background', 'water'])).toBeNull();
  });

  it('is the slider over 100, capped at 0.9', () => {
    expect(core.fadeOpacity(tuned({ basemapFade: 40 }))).toBe(0.4);
    expect(core.fadeOpacity({ basemapFade: 100 })).toBe(0.9);
    expect(core.fadeOpacity(core.TUNING_DEFAULTS)).toBe(0);
  });
});
