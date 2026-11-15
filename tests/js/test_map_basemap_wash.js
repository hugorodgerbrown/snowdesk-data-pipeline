/*
 * tests/js/test_map_basemap_wash.js — the wash over the basemap on /map/
 * (static/js/map_basemap_wash.js), on a stub map.
 *
 * The stub keeps a paint order and fires its style listeners on demand; the
 * core is the real one. What is pinned: nothing runs off map_modes; the wash
 * is installed under the region fill once the style loads, shown in
 * Conditions and hidden in Terrain; it is moved back under the fill when a
 * lazy install leaves it above; a mode change shows or hides it; only a
 * staff reader's saved strength is read back; tune repaints it.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/basemap_wash_core.js';

const core = window.pwaBasemapWashCore;

/** A stub MapLibre map with a paint order and style listeners. */
function stubMap(order = ['background', 'regions-fill']) {
  const layers = new Map(order.map((id) => [id, { id, layout: {}, paint: {} }]));
  const listeners = { 'style.load': [], styledata: [] };
  const paint = [...order];
  return {
    paint,
    listeners,
    getLayersOrder: () => [...paint],
    getStyle: () => ({ layers: paint.map((id) => ({ id })) }),
    getSource: vi.fn(() => null),
    addSource: vi.fn(),
    getLayer: (id) => layers.get(id),
    addLayer: vi.fn((layer, beforeId) => {
      layers.set(layer.id, { ...layer });
      const at = beforeId ? paint.indexOf(beforeId) : paint.length;
      paint.splice(at, 0, layer.id);
    }),
    moveLayer: vi.fn((id, beforeId) => {
      paint.splice(paint.indexOf(id), 1);
      const at = beforeId ? paint.indexOf(beforeId) : paint.length;
      paint.splice(at, 0, id);
    }),
    getLayoutProperty: (id, name) => layers.get(id).layout[name],
    setLayoutProperty: vi.fn((id, name, value) => { layers.get(id).layout[name] = value; }),
    setPaintProperty: vi.fn((id, name, value) => { layers.get(id).paint[name] = value; }),
    on: (event, fn) => listeners[event].push(fn),
    fire: (event) => listeners[event].forEach((fn) => fn()),
  };
}

/**
 * Load a fresh copy of the runtime.
 *
 * @param {{modes?: boolean, tuning?: boolean, mode?: string, map?: object}} [options]
 */
async function boot({ modes = true, tuning = false, mode = 'dated', map = stubMap() } = {}) {
  document.body.innerHTML = `<div id="map" data-map-modes-enabled="${modes}" ${tuning ? 'data-basemap-wash-tuning' : ''}></div>`;
  document.documentElement.dataset.mapMode = mode;
  window.snowdeskMap = map;
  delete window.pwaBasemapWash;
  vi.resetModules();
  await import('../../static/js/map_basemap_wash.js');
  return map;
}

afterEach(() => {
  document.body.innerHTML = '';
  delete document.documentElement.dataset.mapMode;
  delete window.snowdeskMap;
  delete window.pwaBasemapWash;
  delete window.pwaMapMode;
  window.localStorage.clear();
});

describe('map_basemap_wash', () => {
  it('does nothing off the map_modes flag', async () => {
    const map = await boot({ modes: false });
    expect(map.addLayer).not.toHaveBeenCalled();
    expect(window.pwaBasemapWash).toBeUndefined();
  });

  it('installs the wash under the region fill, shown in Conditions', async () => {
    const map = await boot();
    expect(map.paint).toEqual(['background', core.LAYER_ID, 'regions-fill']);
    const layer = map.getLayer(core.LAYER_ID);
    expect(layer.layout.visibility).toBe('visible');
    expect(layer.paint['fill-opacity']).toBe(core.DEFAULT_STRENGTH);
  });

  it('waits for a style that is still parsing, then installs', async () => {
    const map = stubMap();
    const add = map.addSource;
    map.addSource = vi.fn(() => { throw new Error('Style is not done loading'); });
    await boot({ map });
    expect(map.getLayer(core.LAYER_ID)).toBeUndefined();
    map.addSource = add;
    map.fire('style.load');
    expect(map.paint).toEqual(['background', core.LAYER_ID, 'regions-fill']);
  });

  it('installs it hidden in Terrain', async () => {
    const map = await boot({ mode: 'terrain' });
    expect(map.getLayer(core.LAYER_ID).layout.visibility).toBe('none');
  });

  it('moves it back under the fill when a style event finds it above', async () => {
    const map = await boot({ map: stubMap(['background']) });
    expect(map.paint).toEqual(['background', core.LAYER_ID]);
    // The regions install later, on top of everything.
    map.addLayer({ id: 'regions-fill' });
    map.fire('styledata');
    expect(map.paint).toEqual(['background', core.LAYER_ID, 'regions-fill']);
    map.moveLayer.mockClear();
    map.fire('styledata');
    expect(map.moveLayer).not.toHaveBeenCalled();
  });

  it('follows the mode as the toggle changes it', async () => {
    const map = await boot();
    let mode = 'terrain';
    window.pwaMapMode = { get: () => mode };
    document.dispatchEvent(new CustomEvent('snowdesk:map-mode-changed', { detail: { mode } }));
    expect(map.getLayer(core.LAYER_ID).layout.visibility).toBe('none');
    mode = 'dated';
    document.dispatchEvent(new CustomEvent('snowdesk:map-mode-changed', { detail: { mode } }));
    expect(map.getLayer(core.LAYER_ID).layout.visibility).toBe('visible');
  });

  it("reads a staff reader's saved strength back", async () => {
    window.localStorage.setItem(core.STORAGE_KEY, '0.3');
    const map = await boot({ tuning: true });
    expect(map.getLayer(core.LAYER_ID).paint['fill-opacity']).toBe(0.3);
    expect(window.pwaBasemapWash.strength()).toBe(0.3);
  });

  it('ignores a saved strength for anyone else', async () => {
    window.localStorage.setItem(core.STORAGE_KEY, '0.3');
    const map = await boot();
    expect(map.getLayer(core.LAYER_ID).paint['fill-opacity']).toBe(core.DEFAULT_STRENGTH);
  });

  it('repaints on tune, clamped', async () => {
    const map = await boot();
    expect(window.pwaBasemapWash.tune(2)).toBe(core.MAX_STRENGTH);
    expect(map.setPaintProperty).toHaveBeenCalledWith(core.LAYER_ID, 'fill-opacity', core.MAX_STRENGTH);
  });
});
