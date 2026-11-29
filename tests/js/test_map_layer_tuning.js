/*
 * tests/js/test_map_layer_tuning.js — the staff panel that tunes the map's
 * overlays up and down (static/js/map_layer_tuning.js).
 *
 * MapSheet.attach is stubbed (the test_map_relief_tuning.js shape: a close
 * empties the sheet, then tears down) and window.snowdeskMap is a small
 * fake map that keeps its layers and paint in plain objects; the core is
 * the real one.
 *
 * What is pinned: nothing runs without data-layer-tuning; a saved tuning is
 * brought to the map at boot and on every idle; the request event opens the
 * panel on the tuning in use, an opacity left as drawn on the map's own
 * level; a slider repaints at once, leaves the others as drawn and is saved
 * after the debounce; the base map fade is laid under the lowest overlay; a
 * zoom gate reaches window.pwaZoomGates.tune; the switch smooths the
 * terrain cells; Reset puts the map back as drawn.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/map_layer_tuning_core.js';

const core = window.pwaMapLayerTuningCore;

const MARKUP = (tuning) => `
  <div id="map" ${tuning ? 'data-layer-tuning' : ''}></div>
  <div id="map-layer-tuning-sheet" hidden></div>
  <template id="map-layer-tuning-template">
    <div data-map-layer-tuning>
      <output data-layer-readout="basemapFade">0 %</output>
      <input id="map-layer-tuning-basemapFade" type="range" min="0" max="90" step="5" value="0">
      <output data-layer-readout="problemTerrain">50 %</output>
      <input id="map-layer-tuning-problemTerrain" type="range" min="0" max="100" step="1" value="50">
      <output data-layer-readout="regionLines">100 %</output>
      <input id="map-layer-tuning-regionLines" type="range" min="0" max="100" step="1" value="100">
      <input id="map-layer-tuning-smoothTerrain" type="checkbox" role="switch">
      <output data-layer-readout="routeEndsFrom">≥z10</output>
      <input id="map-layer-tuning-routeEndsFrom" type="range" min="6" max="16" step="0.5" value="10">
      <output data-layer-readout="regionSelectUpTo" data-layer-up-to>≤z10</output>
      <input id="map-layer-tuning-regionSelectUpTo" type="range" min="6" max="16" step="0.5" value="10">
      <button type="button" data-action="layer-tuning-reset">Reset</button>
    </div>
  </template>`;

let controller = null;

/** A stand-in for MapSheet.attach: a close empties the sheet, then tears down. */
function stubMapSheet() {
  window.MapSheet = {
    attach: (el, opts) => {
      controller = {
        open: vi.fn(() => el.removeAttribute('hidden')),
        close: vi.fn(() => {
          el.setAttribute('hidden', '');
          el.innerHTML = '';
          opts.onTeardown?.();
        }),
        isOpen: () => !el.hasAttribute('hidden'),
      };
      return controller;
    },
  };
}

/** A fake MapLibre map: an ordered layer list, paint by layer, handlers by event. */
function fakeMap() {
  const layers = [
    { id: 'background', type: 'background', paint: {} },
    { id: 'bulletin-terrain-raster', type: 'raster', paint: { 'raster-opacity': 0.5, 'raster-resampling': 'nearest' } },
    { id: 'regions-line', type: 'line', paint: { 'line-opacity': 0.8 } },
    { id: 'routes-endpoints', type: 'symbol', minzoom: 10, paint: {} },
  ];
  const handlers = {};
  const find = (id) => layers.find((layer) => layer.id === id);
  return {
    layers,
    handlers,
    on: (event, fn) => {
      handlers[event] = fn;
    },
    isStyleLoaded: () => true,
    getZoom: () => 12,
    getLayersOrder: () => layers.map((layer) => layer.id),
    getLayer: (id) => find(id),
    getPaintProperty: (id, property) => find(id).paint[property],
    setPaintProperty: vi.fn((id, property, value) => {
      find(id).paint[property] = value;
    }),
    addLayer: (layer, before) => {
      layers.splice(layers.findIndex((l) => l.id === before), 0, { ...layer, paint: { ...layer.paint } });
    },
    moveLayer: (id, before) => {
      const layer = find(id);
      layers.splice(layers.indexOf(layer), 1);
      layers.splice(layers.findIndex((l) => l.id === before), 0, layer);
    },
    setLayerZoomRange: (id, min, max) => {
      find(id).minzoom = min;
      find(id).maxzoom = max;
    },
    removeLayer: (id) => {
      layers.splice(layers.indexOf(find(id)), 1);
    },
  };
}

/**
 * Load a fresh copy of the panel over a fake map.
 *
 * @param {{tuning?: boolean, saved?: object}} [options]
 */
async function boot({ tuning = true, saved = null } = {}) {
  document.body.innerHTML = MARKUP(tuning);
  window.localStorage.clear();
  if (saved) window.localStorage.setItem(core.STORAGE_KEY, JSON.stringify(saved));
  stubMapSheet();
  const map = fakeMap();
  window.snowdeskMap = map;
  vi.resetModules();
  await import('../../static/js/map_layer_tuning.js');
  return map;
}

const paint = (map, id, property) => map.getPaintProperty(id, property);
const sheet = () => document.getElementById('map-layer-tuning-sheet');
const control = (name) => sheet().querySelector(`#map-layer-tuning-${name}`);

/** Move a slider (or flip the switch) as a reader would. */
function set(name, value) {
  const el = control(name);
  if (el.type === 'checkbox') el.checked = value;
  else el.value = String(value);
  el.dispatchEvent(new Event('input', { bubbles: true }));
}

afterEach(() => {
  vi.useRealTimers();
  delete window.snowdeskMap;
  delete window.MapSheet;
  controller = null;
});

describe('map_layer_tuning.js', () => {
  it('does nothing without data-layer-tuning', async () => {
    const map = await boot({ tuning: false, saved: { problemTerrain: 90 } });
    expect(map.handlers.idle).toBeUndefined();
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.5);
  });

  it('brings a saved tuning to the map at boot, and again when the map moves it', async () => {
    const map = await boot({ saved: { problemTerrain: 90 } });
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.9);
    // The Bulletin step repaints the layer; the next idle tunes it again.
    map.setPaintProperty('bulletin-terrain-raster', 'raster-opacity', 0.25);
    map.handlers.idle();
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.9);
  });

  it('re-bases on a map write that lands on the tuned value itself', async () => {
    const map = await boot({ saved: { problemTerrain: 25 } });
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.25);
    // The Bulletin step moves to 25 %, the tuned value, and the tuning is
    // then reset: the map's own 0.25 is what comes back, not the old 0.5.
    map.setPaintProperty('bulletin-terrain-raster', 'raster-opacity', 0.25);
    map.handlers.idle();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    sheet().querySelector('[data-action="layer-tuning-reset"]').click();
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.25);
  });

  it('opens on the tuning in use, and an opacity left as drawn on the map\'s level', async () => {
    await boot({ saved: { problemTerrain: 70 } });
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    expect(controller.open).toHaveBeenCalled();
    expect(control('problemTerrain').value).toBe('70');
    expect(sheet().querySelector('[data-layer-readout="problemTerrain"]').textContent).toBe('70 %');
    expect(control('regionLines').value).toBe('80');
    expect(sheet().querySelector('[data-layer-readout="regionLines"]').textContent).toBe('80 %');
  });

  it('leaves the other opacities as drawn when one slider moves', async () => {
    const map = await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('problemTerrain', 100);
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(1);
    // The map draws the outlines fainter: the untouched slider follows it.
    map.setPaintProperty('regions-line', 'line-opacity', 0.4);
    map.handlers.idle();
    expect(paint(map, 'regions-line', 'line-opacity')).toBe(0.4);
    expect(control('regionLines').value).toBe('40');
  });

  it('repaints as a slider moves and saves after the debounce', async () => {
    vi.useFakeTimers();
    const map = await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('problemTerrain', 20);
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.2);
    expect(sheet().querySelector('[data-layer-readout="problemTerrain"]').textContent).toBe('20 %');
    expect(window.localStorage.getItem(core.STORAGE_KEY)).toBeNull();
    vi.advanceTimersByTime(300);
    const saved = JSON.parse(window.localStorage.getItem(core.STORAGE_KEY));
    expect(saved.problemTerrain).toBe(20);
    expect(saved.regionLines).toBeNull();
  });

  it('saves at once on a close mid-wait', async () => {
    vi.useFakeTimers();
    await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('problemTerrain', 85);
    controller.close();
    expect(JSON.parse(window.localStorage.getItem(core.STORAGE_KEY)).problemTerrain).toBe(85);
  });

  it('fades the base map under the lowest overlay, and lifts the fade at 0', async () => {
    const map = await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('basemapFade', 40);
    expect(map.getLayersOrder()).toEqual([
      'background', core.FADE_LAYER_ID, 'bulletin-terrain-raster', 'regions-line', 'routes-endpoints',
    ]);
    expect(paint(map, core.FADE_LAYER_ID, 'background-opacity')).toBe(0.4);
    set('basemapFade', 0);
    expect(map.getLayer(core.FADE_LAYER_ID)).toBeUndefined();
  });

  it('moves the zoom a mark first shows at, and re-bases on the map\'s own move', async () => {
    const map = await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('routeEndsFrom', 7.5);
    expect(map.getLayer('routes-endpoints').minzoom).toBe(7.5);
    expect(sheet().querySelector('[data-layer-readout="routeEndsFrom"]').textContent).toBe('≥z7.5');
    // The map moves it itself, then the tuning goes back to its default.
    map.setLayerZoomRange('routes-endpoints', 12, 24);
    set('routeEndsFrom', 10);
    expect(map.getLayer('routes-endpoints').minzoom).toBe(12);
  });

  it('moves the zoom control\'s gate, and gives it back at the default', async () => {
    await boot();
    window.pwaZoomGates = { tune: vi.fn() };
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('regionSelectUpTo', 8);
    expect(sheet().querySelector('[data-layer-readout="regionSelectUpTo"]').textContent).toBe('≤z8');
    expect(window.pwaZoomGates.tune).toHaveBeenLastCalledWith(expect.objectContaining({ region_select: 8 }));
    set('regionSelectUpTo', 10);
    expect(window.pwaZoomGates.tune).toHaveBeenLastCalledWith(expect.objectContaining({ region_select: null }));
    // A move that leaves every gate where it was sends nothing.
    set('problemTerrain', 30);
    expect(window.pwaZoomGates.tune).toHaveBeenCalledTimes(2);
    delete window.pwaZoomGates;
  });

  it('smooths the terrain cells on the switch', async () => {
    const map = await boot();
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    set('smoothTerrain', true);
    expect(paint(map, 'bulletin-terrain-raster', 'raster-resampling')).toBe('linear');
    set('smoothTerrain', false);
    expect(paint(map, 'bulletin-terrain-raster', 'raster-resampling')).toBe('nearest');
  });

  it('puts the map back as drawn on Reset, and forgets the saved tuning', async () => {
    const map = await boot({ saved: { problemTerrain: 90, basemapFade: 30 } });
    document.dispatchEvent(new CustomEvent('snowdesk:map-layer-tuning-requested'));
    sheet().querySelector('[data-action="layer-tuning-reset"]').click();
    expect(paint(map, 'bulletin-terrain-raster', 'raster-opacity')).toBe(0.5);
    expect(map.getLayer(core.FADE_LAYER_ID)).toBeUndefined();
    expect(window.localStorage.getItem(core.STORAGE_KEY)).toBeNull();
    expect(control('problemTerrain').value).toBe('50');
  });
});
