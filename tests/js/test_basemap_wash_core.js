/*
 * tests/js/test_basemap_wash_core.js — the rules of the wash that quietens
 * the basemap in Conditions (static/js/basemap_wash_core.js).
 *
 * What is pinned: a strength from anywhere comes back in range, junk as the
 * default; only Conditions washes; the wash belongs directly under the
 * lowest of our anchor layers, or on top with none; the layer it builds
 * carries the strength and the mode's visibility.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/basemap_wash_core.js';

const core = window.pwaBasemapWashCore;

describe('normaliseStrength', () => {
  it('keeps a strength in range', () => {
    expect(core.normaliseStrength(0.35)).toBe(0.35);
  });

  it('reads a stored string', () => {
    expect(core.normaliseStrength('0.65')).toBe(0.65);
  });

  it('clamps to 0 and to the most a reader may wash', () => {
    expect(core.normaliseStrength(-1)).toBe(0);
    expect(core.normaliseStrength(1)).toBe(core.MAX_STRENGTH);
  });

  it('gives the default for junk', () => {
    expect(core.normaliseStrength('fog')).toBe(core.DEFAULT_STRENGTH);
    expect(core.normaliseStrength(undefined)).toBe(core.DEFAULT_STRENGTH);
  });

  it('defaults to the 50 % Hugo picked', () => {
    expect(core.DEFAULT_STRENGTH).toBe(0.5);
  });
});

describe('washedIn', () => {
  it('washes Conditions and leaves Terrain at full strength', () => {
    expect(core.washedIn('dated')).toBe(true);
    expect(core.washedIn('terrain')).toBe(false);
  });
});

describe('placement', () => {
  it('goes on top while none of our layers is installed', () => {
    expect(core.placement(['background', 'contour_line'])).toEqual({ beforeId: undefined, inPlace: false });
    expect(core.placement(['background', 'basemap-wash'])).toEqual({ beforeId: undefined, inPlace: true });
  });

  it('goes directly under the region fill', () => {
    const order = ['background', 'basemap-wash', 'regions-fill', 'regions-line'];
    expect(core.placement(order)).toEqual({ beforeId: 'regions-fill', inPlace: true });
  });

  it('is out of place above the region fill, as after a lazy install', () => {
    const order = ['background', 'regions-fill', 'basemap-wash'];
    expect(core.placement(order)).toEqual({ beforeId: 'regions-fill', inPlace: false });
  });

  it('goes under Steep terrain, which sits under the region fill', () => {
    const order = ['background', 'terrain-filter-raster', 'regions-fill', 'basemap-wash'];
    expect(core.placement(order)).toEqual({ beforeId: 'terrain-filter-raster', inPlace: false });
  });

  it('is out of place when a basemap layer sits between it and the anchor', () => {
    const order = ['background', 'basemap-wash', 'contour_line', 'regions-fill'];
    expect(core.placement(order).inPlace).toBe(false);
  });
});

describe('layer', () => {
  it('is a fill of the wash colour at the strength, shown when the mode washes', () => {
    const layer = core.layer(0.5, true);
    expect(layer).toMatchObject({
      id: core.LAYER_ID,
      type: 'fill',
      source: core.LAYER_ID,
      layout: { visibility: 'visible' },
      paint: { 'fill-color': core.WASH_COLOUR, 'fill-opacity': 0.5 },
    });
  });

  it('is hidden when the mode does not wash, and clamps its strength', () => {
    const layer = core.layer(5, false);
    expect(layer.layout.visibility).toBe('none');
    expect(layer.paint['fill-opacity']).toBe(core.MAX_STRENGTH);
  });
});

describe('source', () => {
  it('is one polygon over the world', () => {
    const src = core.source();
    expect(src.type).toBe('geojson');
    expect(src.data.geometry.type).toBe('Polygon');
    expect(src.data.geometry.coordinates[0]).toHaveLength(5);
  });
});
