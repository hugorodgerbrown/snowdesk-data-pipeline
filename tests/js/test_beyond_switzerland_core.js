/*
 * tests/js/test_beyond_switzerland_core.js — the winter style spliced to
 * draw past the Swiss border (SNOW-1460, static/js/beyond_switzerland_core.js).
 *
 * The style below is a cut of swisstopo's winter style (v1.26.0, 8 Nov
 * 2026): one layer of each kind the splice treats differently.
 *
 * What is pinned:
 *   - the plan adds the OSM and relief sources and every copy once, and a
 *     style already spliced gets no plan;
 *   - a style that is not the winter one (the light twin, OpenFreeMap) is
 *     left alone;
 *   - every OSM layer reads the `osmclip://` source, sits just above its
 *     original, and only base.vt layers on OpenMapTiles source-layers are
 *     copied;
 *   - the relief sits above the hillshade, under the scree;
 *   - OpenMapTiles' classes are fixed: peaks by height, roads' is_route,
 *     lifts' subclass, the glacier left to its own fill, the wood, glacier
 *     and rock fills, the scree pattern on rock that is not bare rock, and
 *     the Swiss border left out;
 *   - the Alpine gate;
 *   - the contours (SNOW-1533): the `dem-contours://` source, with its zoom
 *     range and the relief's credit, and copies of contour_line and
 *     contour_line_pt with paint, layout and filter verbatim, the source
 *     swapped, just above their originals; contour_line_blue is not copied.
 *     The three contour layers are swisstopo's live winter style's, as
 *     fetched on 19 Nov 2026.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/beyond_switzerland_core.js';

const core = window.pwaBeyondSwitzerlandCore;
const BASE = 'base_v1.0.0';
const RELIEF = 'relief_v1.0.0';

// swisstopo's winter style's contour layers, verbatim (19 Nov 2026).
const CONTOUR_LINE = {
  id: 'contour_line',
  type: 'line',
  source: BASE,
  'source-layer': 'contour_line',
  minzoom: 11,
  layout: {
    'visibility': 'visible',
  },
  paint: {
    'line-blur': 0.25,
    'line-color': ['match', ['get', 'class'], 'scree', 'rgba(0, 0, 0, 0.25)', 'rgba(187, 108, 68, 0.35)'],
    'line-width': ['interpolate', ['exponential', 1], ['zoom'], 11, ['match', ['%', ['get', 'ele'], 100], 0, 0.75, 0], 12, ['match', ['%', ['get', 'ele'], 100], 0, 1, 0], 14, ['match', ['%', ['get', 'ele'], 100], 0, 1.5, [20, 40, 60, 80], 0.75, 0], 15, ['match', ['%', ['get', 'ele'], 100], 0, 2, [20, 40, 60, 80], 1, 0], 18, ['match', ['%', ['get', 'ele'], 100], 0, 3, [20, 40, 60, 80], 1.5, 1.25]],
    'line-opacity': ['step', ['zoom'], ['match', ['%', ['get', 'ele'], 100], 0, 1, [20, 40, 60, 80], 1, 0], 16, 1],
  },
  filter: ['!in', 'class', 'rock', 'ice', 'water'],
};

const CONTOUR_LINE_BLUE = {
  id: 'contour_line_blue',
  type: 'line',
  source: BASE,
  'source-layer': 'contour_line',
  minzoom: 13,
  layout: {
    'visibility': 'visible',
  },
  paint: {
    'line-blur': 0.4,
    'line-color': 'rgb(92, 167, 214)',
    'line-width': ['interpolate', ['exponential', 1], ['zoom'], 12, ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 1, 0], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 1, 0]], 14, ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 1.5, [20, 40, 60, 80], 0.75, 0], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 1.5, [20, 40, 60, 80], 0.75, 0]], 15, ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 2, [20, 40, 60, 80], 1, 0], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 2, [20, 40, 60, 80], 1, 0]], 18, ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 3, [20, 40, 60, 80], 1.5, 1], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 3, [20, 40, 60, 80], 1.5, 1]]],
    'line-opacity': ['interpolate', ['linear'], ['zoom'], 13, 0, 14, 0.45],
  },
  metadata: {'maputnik:comment': 'color: rgb(191, 138, 64)'},
  filter: ['in', 'class', 'ice', 'water'],
};

const CONTOUR_LINE_PT = {
  id: 'contour_line_pt',
  type: 'symbol',
  source: BASE,
  'source-layer': 'contour_line_pt',
  minzoom: 13,
  layout: {
    'icon-size': ['interpolate', ['linear'], ['zoom'], 13, 0.6, 14, 0.7, 16, ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 0.9, 0.7]],
    'text-font': ['Frutiger Neue Italic'],
    'text-size': ['interpolate', ['exponential', 2], ['zoom'], 13, 10, 14, 10.5, 16, ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 14, 12], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 14, 12]]],
    'icon-image': ['case', ['has', 'lake_depth'], 'arrow_blue', ''],
    'text-field': ['case', ['has', 'lake_depth'], ['get', 'lake_depth'], ['get', 'ele']],
    'visibility': 'visible',
    'icon-anchor': 'center',
    'icon-offset': ['case', ['has', 'lake_depth'], ['match', ['length', ['to-string', ['get', 'lake_depth']]], 1, ['literal', [-12, 0]], 2, ['literal', [-16, 0]], 3, ['literal', [-20, 0]], 4, ['literal', [-24, 0]], ['literal', [0, 0]]], ['literal', [0, 0]]],
    'icon-rotate': ['get', 'direction'],
    'text-anchor': 'center',
    'text-rotate': ['get', 'direction'],
    'text-max-angle': 35,
    'symbol-avoid-edges': true,
    'text-letter-spacing': 0.1,
    'icon-pitch-alignment': 'map',
    'icon-rotation-alignment': 'map',
    'text-rotation-alignment': 'map',
    'text-padding': 10,
  },
  paint: {
    'text-color': ['match', ['get', 'class'], 'scree', 'rgb(70, 70, 70)', 'land', 'rgb(149, 117, 101)', ['water', 'ice'], 'rgb(44, 109, 150)', 'rgb(90, 90, 90)'],
    'icon-opacity': ['step', ['zoom'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 0.8, 0], 15, 0.8],
    'text-halo-blur': 0.25,
    'text-halo-color': ['match', ['get', 'class'], 'water', 'rgb(204, 232, 240)', 'rgba(238, 238, 238, 0.9)'],
    'text-halo-width': 1,
    'text-opacity': ['step', ['zoom'], ['case', ['has', 'lake_depth'], ['match', ['%', ['to-number', ['get', 'lake_depth']], 100], 0, 1, 0], ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 1, 0]], 15, ['match', ['get', 'class'], 'water', 1, ['match', ['%', ['to-number', ['get', 'ele']], 100], 0, 1, 0]], 16, 1],
  },
  filter: ['any', ['has', 'lake_depth'], ['==', ['%', ['to-number', ['get', 'ele']], 20], 0]],
};

/** A cut of the winter style. */
function winterStyle() {
  return {
    version: 8,
    name: 'basemap-winter_v1.19.0',
    sprite: 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/v1.26.0/sprite/sprite',
    sources: {
      [RELIEF]: { type: 'vector', url: 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.relief.vt/v1.0.0/tiles.json' },
      [BASE]: { type: 'vector', url: 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json' },
    },
    layers: [
      { id: 'background', type: 'background' },
      { id: 'hillshade_grey', type: 'fill', source: RELIEF, 'source-layer': 'hillshade' },
      { id: 'scree_z13', type: 'fill', source: RELIEF, 'source-layer': 'scree', paint: { 'fill-pattern': ['match', ['get', 'weight'], 15, 'scree_medium_1', 10, 'scree_medium_2', ''] } },
      CONTOUR_LINE,
      { id: 'landcover', type: 'fill', source: BASE, 'source-layer': 'landcover', filter: ['in', 'subclass', 'forest', 'glacier', 'park'] },
      { id: 'hachure', type: 'fill', source: RELIEF, 'source-layer': 'hachure' },
      { id: 'boundary', type: 'line', source: BASE, 'source-layer': 'boundary', filter: ['all', ['in', 'admin_level', 2, 4]] },
      CONTOUR_LINE_BLUE,
      {
        id: 'road_fill', type: 'line', source: BASE, 'source-layer': 'transportation',
        paint: { 'line-width': ['interpolate', ['linear'], ['zoom'], 9, ['match', ['get', 'is_route'], [99], 2, 0]] },
      },
      {
        id: 'aerialway', type: 'line', source: BASE, 'source-layer': 'transportation',
        filter: ['match', ['get', 'class'], ['gondola', 'chair_lift'], true, false],
        paint: { 'line-width': ['case', ['has', 'is_route'], 1, 0] },
      },
      {
        id: 'peak_rank1', type: 'symbol', source: BASE, 'source-layer': 'mountain_peak',
        layout: { 'icon-image': ['match', ['get', 'class'], ['alpine_peak', 'peak'], 'mountain', 'hill'] },
      },
      CONTOUR_LINE_PT,
      { id: 'place_city', type: 'symbol', source: BASE, 'source-layer': 'place', filter: ['==', 'class', 'city'] },
    ],
  };
}

const ids = (plan) => plan.layers.map(({ layer }) => layer.id);
const byId = (plan, id) => plan.layers.find(({ layer }) => layer.id === id);

describe('which styles are spliced', () => {
  it('splices the winter style once', () => {
    const style = winterStyle();
    const plan = core.plan(style);
    expect(Object.keys(plan.sources)).toEqual([core.OSM_SOURCE_ID, core.RELIEF_SOURCE_ID, core.CONTOUR_SOURCE_ID]);
    expect(new Set(ids(plan)).size).toBe(plan.layers.length);
    const spliced = { ...style, sources: { ...style.sources, ...plan.sources } };
    expect(core.isSpliced(spliced)).toBe(true);
    expect(core.plan(spliced)).toBeNull();
  });

  it('leaves the light twin and any other style alone', () => {
    const light = { ...winterStyle(), name: 'lightbasemap', sprite: 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.lightbasemap.vt/sprite/sprite' };
    expect(core.plan(light)).toBeNull();
    expect(core.plan({ version: 8, name: 'Liberty', sources: {}, layers: [] })).toBeNull();
    expect(core.plan(null)).toBeNull();
  });
});

describe('the OSM copies', () => {
  const plan = core.plan(winterStyle());

  it('copy only base.vt layers on OpenMapTiles source-layers, and the two contour layers', () => {
    expect(ids(plan)).toEqual([
      core.RELIEF_LAYER_ID,
      'beyond-scree_z13',
      'beyond-contour_line',
      'beyond-landcover', 'beyond-wood', 'beyond-glacier', 'beyond-rock',
      'beyond-boundary',
      'beyond-road_fill',
      'beyond-aerialway',
      'beyond-peak_rank1',
      'beyond-contour_line_pt',
      'beyond-place_city',
    ]);
  });

  it('point every OSM layer at the osmclip:// source', () => {
    expect(plan.sources[core.OSM_SOURCE_ID].tiles).toEqual(['osmclip://{z}/{x}/{y}']);
    expect(plan.sources[core.OSM_SOURCE_ID].attribution).toContain('OpenStreetMap contributors');
    for (const { layer } of plan.layers) {
      if (layer.id === core.RELIEF_LAYER_ID || layer.id.startsWith('beyond-contour')) continue;
      expect(layer.source).toBe(core.OSM_SOURCE_ID);
    }
  });

  it('sit just above their originals', () => {
    expect(byId(plan, 'beyond-landcover').beforeId).toBe('hachure');
    expect(byId(plan, 'beyond-road_fill').beforeId).toBe('aerialway');
    expect(byId(plan, 'beyond-place_city').beforeId).toBeNull();
  });

  it('put the relief above the hillshade, under the scree', () => {
    const relief = byId(plan, core.RELIEF_LAYER_ID);
    expect(relief.beforeId).toBe('scree_z13');
    expect(relief.layer).toMatchObject({ type: 'raster', source: core.RELIEF_SOURCE_ID });
    expect(plan.sources[core.RELIEF_SOURCE_ID].tiles).toEqual(['alpinerelief://{z}/{x}/{y}']);
  });
});

describe('the class fixes', () => {
  const plan = core.plan(winterStyle());
  const layer = (id) => byId(plan, id).layer;
  const text = (id) => JSON.stringify(layer(id));

  it('class peaks by height', () => {
    expect(text('beyond-peak_rank1')).toContain('"alpine_peak"');
    expect(text('beyond-peak_rank1')).toContain('3000');
  });

  it('read is_route from the road class, and lifts from their subclass', () => {
    expect(text('beyond-road_fill')).not.toContain('["get","is_route"]');
    expect(text('beyond-road_fill')).toContain('"motorway"');
    expect(text('beyond-aerialway')).not.toContain('["has","is_route"]');
    expect(JSON.stringify(layer('beyond-aerialway').filter)).toContain('"aerialway"');
    expect(JSON.stringify(layer('beyond-aerialway').filter)).toContain('["get","subclass"]');
  });

  it('leave glaciers to their own fill, and add wood and rock', () => {
    expect(layer('beyond-landcover').filter).toEqual(['in', 'subclass', 'forest', 'park']);
    expect(layer('beyond-glacier').filter).toEqual(['==', ['get', 'class'], 'ice']);
    expect(layer('beyond-wood').filter).toEqual(['all', ['==', ['get', 'class'], 'wood'], ['!=', ['get', 'subclass'], 'forest']]);
    expect(layer('beyond-rock').filter).toEqual(['==', ['get', 'class'], 'rock']);
  });

  it('draw swisstopo\'s scree pattern on rock that is not bare rock', () => {
    const scree = layer('beyond-scree_z13');
    expect(scree['source-layer']).toBe('landcover');
    expect(scree.filter).toEqual(['all', ['==', ['get', 'class'], 'rock'], ['!=', ['get', 'subclass'], 'bare_rock']]);
    expect(scree.paint['fill-pattern']).toEqual(['match', 10, 15, 'scree_medium_1', 10, 'scree_medium_2', '']);
  });

  it('leave out the Swiss and Liechtenstein border', () => {
    expect(layer('beyond-boundary').filter).toEqual([
      'all', ['all', ['in', 'admin_level', 2, 4]], ['!in', 'adm0_l', 'CHE', 'LIE'], ['!in', 'adm0_r', 'CHE', 'LIE'],
    ]);
  });

  it('leave the winter style\'s own layers untouched', () => {
    const style = winterStyle();
    const before = JSON.stringify(style);
    core.plan(style);
    expect(JSON.stringify(style)).toBe(before);
  });
});

describe('the contours', () => {
  const plan = core.plan(winterStyle());

  it('add the dem-contours:// source, z11 to z14, credited as the relief is', () => {
    const source = plan.sources[core.CONTOUR_SOURCE_ID];
    expect(core.CONTOUR_SOURCE_ID).toBe('beyond-contours');
    expect(source).toEqual({
      type: 'vector',
      tiles: ['dem-contours://{z}/{x}/{y}'],
      minzoom: 11,
      maxzoom: 14,
      attribution: core.RELIEF_ATTRIBUTION,
    });
    expect(source.tiles[0].startsWith(`${core.CONTOUR_PROTOCOL}://`)).toBe(true);
  });

  it('copy contour_line and contour_line_pt verbatim but for the id and source', () => {
    for (const original of [CONTOUR_LINE, CONTOUR_LINE_PT]) {
      const { layer } = byId(plan, `beyond-${original.id}`);
      expect(layer.source).toBe(core.CONTOUR_SOURCE_ID);
      expect(layer['source-layer']).toBe(original['source-layer']);
      expect(layer.paint).toEqual(original.paint);
      expect(layer.layout).toEqual(original.layout);
      expect(layer.filter).toEqual(original.filter);
      expect(layer.minzoom).toBe(original.minzoom);
      expect(layer.metadata).toEqual({ 'snowdesk:beyond': original.id });
    }
  });

  it('sit just above their originals', () => {
    expect(byId(plan, 'beyond-contour_line').beforeId).toBe('landcover');
    expect(byId(plan, 'beyond-contour_line_pt').beforeId).toBe('place_city');
  });

  it('are left out, source and layers, when the kill switch is off', () => {
    const off = core.plan(winterStyle(), { contours: false });
    expect(Object.keys(off.sources)).toEqual([core.OSM_SOURCE_ID, core.RELIEF_SOURCE_ID]);
    expect(off.layers.filter(({ layer }) => layer.source === core.CONTOUR_SOURCE_ID)).toEqual([]);
    expect(ids(off)).toEqual(ids(plan).filter((id) => !id.startsWith('beyond-contour_line')));
  });

  it('leave contour_line_blue uncopied, so every line past the border is brown', () => {
    expect(byId(plan, 'beyond-contour_line_blue')).toBeUndefined();
    expect(plan.layers.filter(({ layer }) => layer.source === core.CONTOUR_SOURCE_ID)).toHaveLength(2);
  });

  it('come once: a spliced style gets no second plan, and the light twin none', () => {
    const style = winterStyle();
    const spliced = { ...style, sources: { ...style.sources, ...plan.sources } };
    expect(core.plan(spliced)).toBeNull();
    const light = { ...winterStyle(), name: 'lightbasemap', sprite: 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.lightbasemap.vt/sprite/sprite' };
    expect(core.plan(light)).toBeNull();
  });
});

describe('the Alpine gate', () => {
  it('is a closed ring over the Alps, leaving out the Pyrenees and Corsica', () => {
    const gate = core.ALPINE_GATE;
    expect(gate[0]).toEqual(gate[gate.length - 1]);
    const lngs = gate.map(([lng]) => lng);
    const lats = gate.map(([, lat]) => lat);
    expect(Math.min(...lngs)).toBe(5.0);
    expect(Math.max(...lngs)).toBe(16.6);
    expect(Math.min(...lats)).toBe(43.7);
    expect(Math.max(...lats)).toBe(48.3);
    expect(Object.isFrozen(gate)).toBe(true);
  });
});
