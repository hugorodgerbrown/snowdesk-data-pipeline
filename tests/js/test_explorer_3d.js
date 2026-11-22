/*
 * tests/js/test_explorer_3d.js — the GPX Explorer's 3D view against a fake
 * map (SNOW-1543).
 *
 * Pinned: attach shows the switch flat; a tap or a visitor's own tilt
 * enters 3D (the relief, the opening pitch, the z9 floor, the pixel-ratio
 * cap) with no style swap, and the flat face leaves it (pitch 0, bearing,
 * floor and ratio back); below z9 the switch is disabled and a tap says
 * why; at the floor a zoom-out says where 3D stops once per attempt; the
 * sunlight stays under every route layer after an install and after a
 * styledata reinstall, with the legs' paint untouched; the device gate and
 * a lost WebGL context disable the switch; slow frames ask, and Switch to
 * 2D and Keep 3D answer; the lines come from the page's strings template;
 * the detach removes every listener; and neither MapSheet nor
 * snowdeskMapState is ever read.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_view_core.js';
import '../../static/js/map_3d_core.js';
import '../../static/js/map_3d_terrain.js';
import '../../static/js/explorer_3d.js';

const core3d = window.pwaMap3dCore;
const terrain = window.pwaMap3dTerrain;
const DEM_URL = 'https://dem.example/{z}/{x}/{y}.webp';
const LEG_COLOUR = ['get', 'colour'];

/** The route's layers, as explorer_core.installRoute adds them. */
const routeLayers = () => [
  { id: 'explorer-route-line', type: 'line', paint: { 'line-color': LEG_COLOUR } },
  { id: 'explorer-route-leg-climb', type: 'line', paint: { 'line-color': LEG_COLOUR } },
  { id: 'explorer-route-endpoints', type: 'symbol' },
];

/**
 * A MapLibre double that keeps its camera, layers (bottom first, as
 * getStyle lists them), sources and listeners.
 */
function fakeMap({ webgl = true, basemap = [{ id: 'relief', type: 'raster' }] } = {}) {
  const handlers = {};
  let sources = {};
  let layers = [...basemap, ...routeLayers()];
  let terrainSpec = null;
  const container = document.createElement('div');
  const canvas = { getContext: vi.fn(() => (webgl ? {} : null)) };
  const map = {
    zoom: 12,
    centre: { lng: 7.75, lat: 46.02 },
    pitch: 0,
    bearing: 30,
    minZoom: 0,
    maxPitch: 60,
    pixelRatio: 3,
    on: (type, fn) => { (handlers[type] = handlers[type] || []).push(fn); },
    off: (type, fn) => { handlers[type] = (handlers[type] || []).filter((h) => h !== fn); },
    fire: (type, event = {}) => { for (const fn of [...(handlers[type] || [])]) fn(event); },
    listenerCount: () => Object.values(handlers).reduce((n, list) => n + list.length, 0),
    getZoom: () => map.zoom,
    getCenter: () => map.centre,
    getPitch: () => map.pitch,
    getBearing: () => map.bearing,
    getMinZoom: () => map.minZoom,
    setMinZoom: vi.fn((z) => { map.minZoom = z; map.zoom = Math.max(map.zoom, z); }),
    getMaxPitch: () => map.maxPitch,
    setMaxPitch: vi.fn((p) => { map.maxPitch = p; map.pitch = Math.min(map.pitch, p); }),
    getMaxBounds: () => ({ getWest: () => 4, getSouth: () => 43, getEast: () => 17, getNorth: () => 49 }),
    getPixelRatio: () => map.pixelRatio,
    setPixelRatio: vi.fn((r) => { map.pixelRatio = r; }),
    easeTo: vi.fn((o) => { if ('pitch' in o) map.pitch = Math.min(o.pitch, map.maxPitch); }),
    jumpTo: vi.fn((o) => { if ('pitch' in o) map.pitch = Math.min(o.pitch, map.maxPitch); }),
    setStyle: vi.fn(),
    addSource: (id, s) => { sources[id] = s; },
    getSource: (id) => sources[id],
    addLayer: (layer, beforeId) => {
      const at = beforeId ? layers.findIndex((l) => l.id === beforeId) : -1;
      if (at === -1) layers.push(layer);
      else layers.splice(at, 0, layer);
    },
    moveLayer: vi.fn((id, beforeId) => {
      const layer = layers.find((l) => l.id === id);
      layers = layers.filter((l) => l.id !== id);
      const at = layers.findIndex((l) => l.id === beforeId);
      layers.splice(at === -1 ? layers.length : at, 0, layer);
    }),
    getLayer: (id) => layers.find((l) => l.id === id),
    removeLayer: (id) => { layers = layers.filter((l) => l.id !== id); },
    getStyle: () => ({ layers }),
    setTerrain: (t) => { terrainSpec = t; },
    getTerrain: () => terrainSpec,
    setSky: vi.fn(),
    getContainer: () => container,
    getCanvas: () => canvas,
    areTilesLoaded: () => true,
    /** What a style reload leaves: the basemap and the route, re-added. */
    reloadStyle: () => {
      sources = {};
      terrainSpec = null;
      layers = [...basemap, ...routeLayers()];
      map.fire('styledata');
    },
    layerIds: () => layers.map((l) => l.id),
  };
  return map;
}

/** The animation frames asked for and not yet run. */
const rafQueue = new Map();
let rafNow = 0;
let rafNext = 1;

/** Run `n` animation frames, `ms` apart. */
const frames = (ms, n) => {
  for (let i = 0; i < n; i += 1) {
    rafNow += ms;
    const due = [...rafQueue.values()];
    rafQueue.clear();
    for (const fn of due) fn(rafNow);
  }
};

const setDevice = ({ deviceMemory = 8, userAgent = 'Mozilla/5.0 (X11; Linux x86_64) Chrome/131.0' } = {}) => {
  Object.defineProperty(navigator, 'deviceMemory', { value: deviceMemory, configurable: true });
  Object.defineProperty(navigator, 'userAgent', { value: userAgent, configurable: true });
};

let env;

/** Render the switch, the toast and the strings, and attach to a fake map. */
function boot({ zoom = 12, webgl = true, basemap, strings = true } = {}) {
  document.body.innerHTML = `
    <button id="map-view-toggle" data-dem-tile-url="${DEM_URL}" aria-pressed="false">
      <span data-view-face="3d">3D</span><span data-view-face="flat">2D</span>
    </button>
    <div id="explorer-3d-toast" class="hidden">
      <span data-toast-body></span><button type="button" data-action="dismiss">×</button>
    </div>
    ${strings ? `<template id="explorer-3d-strings-template">
      <span data-string="why-zoom">Zoomez pour voir la 3D</span>
      <span data-string="zoom-floor">La 3D s'arrête ici.</span>
    </template>` : ''}`;
  delete document.documentElement.dataset.mapView;
  Object.defineProperty(window, 'devicePixelRatio', { value: 3, configurable: true });
  setDevice();
  rafQueue.clear();
  window.requestAnimationFrame = vi.fn((fn) => {
    const id = rafNext;
    rafNext += 1;
    rafQueue.set(id, fn);
    return id;
  });
  window.cancelAnimationFrame = vi.fn((id) => { rafQueue.delete(id); });
  window.fetch = vi.fn(() => Promise.resolve({ ok: true }));
  const map = fakeMap({ webgl, basemap });
  map.zoom = zoom;
  const maplibre = { addProtocol: vi.fn() };
  const toggle = document.getElementById('map-view-toggle');
  const toast = document.getElementById('explorer-3d-toast');
  const detach = window.pwaExplorer3d.attach(map, { toggle, toast, maplibre });
  env = { map, toggle, toast, maplibre, detach };
  return env;
}

const face = (name) => env.toggle.querySelector(`[data-view-face="${name}"]`);
const inThreeD = (map) => terrain.hasTerrain(map) && !!map.getLayer(terrain.SUNLIGHT_LAYER);
const toastText = () => env.toast.querySelector('[data-toast-body]').textContent;
const toastShown = () => !env.toast.classList.contains('hidden');

/** Every route layer is above the sunlight. */
const sunlightUnderRoute = (map) => {
  const ids = map.layerIds();
  const sun = ids.indexOf(terrain.SUNLIGHT_LAYER);
  return sun !== -1 && ids.every((id, i) => !id.startsWith('explorer-route') || i > sun);
};

afterEach(() => {
  if (env) env.detach();
  vi.restoreAllMocks();
});

describe('attaching', () => {
  it('shows the switch flat, enabled, with the tilt open', () => {
    const { map, toggle } = boot();
    expect(document.documentElement.dataset.mapView).toBe('flat');
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(toggle.hasAttribute('aria-disabled')).toBe(false);
    expect(map.maxPitch).toBe(core3d.MAX_PITCH);
  });

  it('never reads MapSheet or snowdeskMapState', () => {
    const read = vi.fn(() => undefined);
    Object.defineProperty(window, 'MapSheet', { get: read, configurable: true });
    Object.defineProperty(window, 'snowdeskMapState', { get: read, configurable: true });
    const { toggle, map } = boot({ zoom: 7 });
    face('3d').click();
    map.zoom = 12;
    map.fire('moveend');
    face('3d').click();
    face('flat').click();
    expect(read).not.toHaveBeenCalled();
    delete window.MapSheet;
    delete window.snowdeskMapState;
    expect(toggle).toBeTruthy();
  });
});

describe('entering and leaving 3D', () => {
  it('enters on a tap: the relief, the opening pitch, the floor and the ratio', () => {
    const { map, toggle, maplibre } = boot();
    face('3d').click();
    expect(maplibre.addProtocol).toHaveBeenCalledWith(core3d.DEM_PROTOCOL, expect.any(Function));
    expect(inThreeD(map)).toBe(true);
    expect(map.easeTo).toHaveBeenCalledWith(expect.objectContaining({ pitch: core3d.OPENING_CAMERA.pitch }));
    expect(map.minZoom).toBe(9);
    expect(map.maxPitch).toBe(core3d.MAX_PITCH);
    expect(map.pixelRatio).toBe(core3d.MAX_PIXEL_RATIO);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(document.documentElement.dataset.mapView).toBe('3d');
    expect(map.setStyle).not.toHaveBeenCalled();
  });

  it('ignores a tap on the face already raised, and leaves on the other', () => {
    const { map, toggle } = boot();
    map.minZoom = 3;
    face('3d').click();
    face('3d').click();
    expect(inThreeD(map)).toBe(true);
    face('flat').click();
    expect(inThreeD(map)).toBe(false);
    expect(map.pitch).toBe(0);
    expect(map.bearing).toBe(30);
    expect(map.minZoom).toBe(3);
    expect(map.pixelRatio).toBe(3);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(map.setStyle).not.toHaveBeenCalled();
  });

  it("enters on a visitor's own tilt, not on an ease", () => {
    const { map } = boot();
    map.pitch = 20;
    map.fire('pitch', {});
    expect(inThreeD(map)).toBe(false);
    map.fire('pitch', { originalEvent: {} });
    expect(inThreeD(map)).toBe(true);
    expect(map.easeTo).not.toHaveBeenCalled();
  });

  it('is disabled below z9, and a tap says why from the strings template', () => {
    const { map, toggle } = boot({ zoom: 7.5 });
    expect(toggle.getAttribute('aria-disabled')).toBe('true');
    expect(map.maxPitch).toBe(0);
    face('3d').click();
    expect(inThreeD(map)).toBe(false);
    expect(toastShown()).toBe(true);
    expect(toastText()).toBe('Zoomez pour voir la 3D');
    map.zoom = 10;
    map.fire('moveend');
    expect(toggle.hasAttribute('aria-disabled')).toBe(false);
  });

  it('falls back to English with no strings template', () => {
    boot({ zoom: 5, strings: false });
    face('3d').click();
    expect(toastText()).toBe('Zoom in to see 3D');
  });
});

describe('the zoom floor', () => {
  it('says where 3D stops once per attempt', () => {
    const { map } = boot();
    face('3d').click();
    map.zoom = 9;
    const now = vi.spyOn(Date, 'now').mockReturnValue(10000);
    const container = map.getContainer();
    container.dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    expect(toastText()).toBe("La 3D s'arrête ici.");
    env.toast.classList.add('hidden');
    now.mockReturnValue(10300);
    container.dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    expect(toastShown()).toBe(false);
    now.mockReturnValue(12000);
    container.dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    expect(toastShown()).toBe(true);
  });

  it('says nothing above the floor or flat', () => {
    const { map } = boot();
    map.getContainer().dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    face('3d').click();
    map.zoom = 11;
    map.getContainer().dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    expect(toastShown()).toBe(false);
  });
});

describe('the route stays on top', () => {
  it('puts the sunlight under every route layer on a basemap with no labels', () => {
    const { map } = boot();
    face('3d').click();
    expect(sunlightUnderRoute(map)).toBe(true);
    expect(map.moveLayer).toHaveBeenCalled();
    expect(map.getLayer('explorer-route-line').paint['line-color']).toBe(LEG_COLOUR);
  });

  it('leaves a labelled basemap order alone: the sunlight is already below', () => {
    const { map } = boot({ basemap: [{ id: 'relief', type: 'raster' }, { id: 'names', type: 'symbol' }] });
    face('3d').click();
    expect(sunlightUnderRoute(map)).toBe(true);
    expect(map.moveLayer).not.toHaveBeenCalled();
  });

  it('puts the relief back under the route after a styledata wipes it', () => {
    const { map } = boot();
    face('3d').click();
    map.reloadStyle();
    expect(inThreeD(map)).toBe(true);
    expect(sunlightUnderRoute(map)).toBe(true);
    expect(map.getLayer('explorer-route-leg-climb').paint['line-color']).toBe(LEG_COLOUR);
    expect(map.setStyle).not.toHaveBeenCalled();
  });

  it('does not reinstall while flat', () => {
    const { map } = boot();
    map.reloadStyle();
    expect(inThreeD(map)).toBe(false);
  });
});

describe('the device', () => {
  it('keeps 3D off with no WebGL, and a tap says why', () => {
    const { map, toggle } = boot({ webgl: false });
    expect(toggle.getAttribute('aria-disabled')).toBe('true');
    face('3d').click();
    expect(inThreeD(map)).toBe(false);
    expect(toastText()).toBe('3D is not available on this device');
  });

  it('keeps 3D off on a 2 GB Android phone', () => {
    setDevice({ deviceMemory: 2, userAgent: 'Mozilla/5.0 (Linux; Android 14) Chrome/131.0 Mobile' });
    document.body.innerHTML = '<button id="t"></button>';
    const map = fakeMap();
    const toggle = document.getElementById('t');
    const detach = window.pwaExplorer3d.attach(map, { toggle, maplibre: { addProtocol: vi.fn() } });
    expect(toggle.getAttribute('aria-disabled')).toBe('true');
    detach();
  });

  it('goes flat on a lost context with one line, and comes back on its restore', () => {
    const { map, toggle } = boot();
    face('3d').click();
    map.fire('webglcontextlost');
    expect(inThreeD(map)).toBe(false);
    expect(map.pitch).toBe(0);
    expect(toastText()).toBe("The map's graphics reset, so it is flat again.");
    expect(toggle.getAttribute('aria-disabled')).toBe('true');
    // The ratio waits for the restore.
    expect(map.pixelRatio).toBe(core3d.MAX_PIXEL_RATIO);
    map.fire('webglcontextrestored');
    expect(toggle.hasAttribute('aria-disabled')).toBe(false);
    expect(map.pixelRatio).toBe(3);
  });
});

describe('slow frames', () => {
  /** Enter 3D, end the entering ease, and drag slowly until the watch trips. */
  const dragSlowly = (map) => {
    face('3d').click();
    map.fire('moveend');
    map.fire('movestart');
    const windows = core3d.FRAME_WINDOWS_TO_TRIP + 1;
    frames(100, Math.ceil((core3d.FRAME_WINDOW_MS / 100) * windows) + 2);
  };

  it('asks, and Switch to 2D lays the map flat for the visit', () => {
    const { map, toggle } = boot();
    dragSlowly(map);
    expect(inThreeD(map)).toBe(true);
    expect(toastText()).toContain('3D is running slowly here');
    env.toast.querySelector('[data-map-3d-switch-2d]').click();
    expect(inThreeD(map)).toBe(false);
    expect(toggle.getAttribute('aria-disabled')).toBe('true');
    face('3d').click();
    expect(toastText()).toBe('3D is too slow on this device');
  });

  it('asks, and Keep 3D stays in 3D with nothing more timed', () => {
    const { map } = boot();
    dragSlowly(map);
    env.toast.querySelector('[data-map-3d-keep]').click();
    expect(inThreeD(map)).toBe(true);
    expect(toastShown()).toBe(false);
    expect(env.toast.querySelector('[data-map-3d-slow-prompt]')).toBeNull();
    map.fire('movestart');
    expect(rafQueue.size).toBe(0);
  });

  it('times nothing while flat or before the entering ease ends', () => {
    const { map } = boot();
    map.fire('movestart');
    expect(rafQueue.size).toBe(0);
    map.fire('moveend');
    face('3d').click();
    map.fire('movestart');
    expect(rafQueue.size).toBe(0);
  });

  it('the toast × takes the prompt away', () => {
    const { map } = boot();
    dragSlowly(map);
    env.toast.querySelector('[data-action="dismiss"]').click();
    expect(toastShown()).toBe(false);
    expect(env.toast.querySelector('[data-map-3d-slow-prompt]')).toBeNull();
    expect(inThreeD(map)).toBe(true);
  });
});

describe('detach', () => {
  beforeEach(() => { env = null; });

  it('removes every listener and clears the view', () => {
    const { map, toggle, detach } = boot();
    expect(map.listenerCount()).toBeGreaterThan(0);
    detach();
    expect(map.listenerCount()).toBe(0);
    expect(document.documentElement.dataset.mapView).toBeUndefined();
    face('3d').click();
    expect(inThreeD(map)).toBe(false);
    map.zoom = 9;
    map.getContainer().dispatchEvent(new WheelEvent('wheel', { deltaY: 40 }));
    expect(toastShown()).toBe(false);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    env = null;
  });
});
