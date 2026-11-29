/*
 * tests/js/test_map_layer_tuning_core.js — the pure half of the staff panel
 * that tunes the map's overlays (static/js/map_layer_tuning_core.js).
 *
 * What is pinned: a strength scales numbers, zoom curves (inside their
 * outputs) and other expressions; a stored tuning is clamped to its fields;
 * each target matches the layers it names and no other; reconcile writes
 * only what differs, re-bases when the map moves a value itself, and puts
 * the map's own value back at the default; the fade sits under the lowest
 * tuned overlay.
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

describe('normaliseTuning', () => {
  it('is the defaults for nothing stored', () => {
    expect(core.normaliseTuning(null)).toEqual(core.TUNING_DEFAULTS);
  });

  it('clamps and rounds each value to its field, and reads the switch strictly', () => {
    const tuning = core.normaliseTuning({
      basemapFade: 200, routeWidth: 10, problemTerrain: '149.6', pins: 'loud', smoothTerrain: 'yes',
    });
    expect(tuning.basemapFade).toBe(90);
    expect(tuning.routeWidth).toBe(50);
    expect(tuning.problemTerrain).toBe(150);
    expect(tuning.pins).toBe(100);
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

  it('scales the map\'s own values and writes them once', () => {
    const paint = paintOf({
      'bulletin-terrain-raster|raster-opacity': 0.5,
      'routes-line-casing|line-opacity': 0.55,
      'routes-line-casing|line-width': ['interpolate', ['linear'], ['zoom'], 6, 3, 12, 7],
    });
    const memory = new Map();
    const tuning = tuned({ problemTerrain: 50, routeCasing: 0, routeWidth: 200, smoothTerrain: true });
    const writes = core.reconcile(layers, paint.read, tuning, memory);
    expect(writes).toEqual([
      ['bulletin-terrain-raster', 'raster-opacity', 0.25],
      ['routes-line-casing', 'line-opacity', 0],
      ['routes-line-casing', 'line-width', ['interpolate', ['linear'], ['zoom'], 6, 6, 12, 14]],
      ['bulletin-terrain-raster', 'raster-resampling', 'linear'],
    ]);
    paint.write(writes);
    expect(core.reconcile(layers, paint.read, tuning, memory)).toEqual([]);
  });

  it('re-bases on a value the map moved itself', () => {
    const paint = paintOf({ 'bulletin-terrain-raster|raster-opacity': 0.5 });
    const memory = new Map();
    const tuning = tuned({ problemTerrain: 200 });
    paint.write(core.reconcile(layers, paint.read, tuning, memory));
    expect(paint.read('bulletin-terrain-raster', 'raster-opacity')).toBe(1);
    // The Bulletin step moves to 0.25: the map writes its own value.
    paint.write([['bulletin-terrain-raster', 'raster-opacity', 0.25]]);
    paint.write(core.reconcile(layers, paint.read, tuning, memory));
    expect(paint.read('bulletin-terrain-raster', 'raster-opacity')).toBe(0.5);
  });

  it('puts the map\'s own value back at the default and forgets it', () => {
    const paint = paintOf({ 'routes-line-casing|line-opacity': 0.55 });
    const memory = new Map();
    paint.write(core.reconcile(layers, paint.read, tuned({ routeCasing: 200 }), memory));
    // An opacity is held at 1, which MapLibre's validation demands.
    expect(paint.read('routes-line-casing', 'line-opacity')).toBe(1);
    const writes = core.reconcile(layers, paint.read, core.TUNING_DEFAULTS, memory);
    expect(writes).toEqual([['routes-line-casing', 'line-opacity', 0.55]]);
    expect(memory.size).toBe(0);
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
