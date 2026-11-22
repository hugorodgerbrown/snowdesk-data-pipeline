/*
 * tests/js/test_map_3d_flight.js — a 3D fly-past on /map/ (SNOW-1466).
 *
 * static/js/map_3d_flight.js against a MapLibre double, with
 * window.pwaMapView and window.pwaRouteDrawingCore stubbed. The camera path
 * is pinned in test_map_3d_flight_core.js. What is pinned here:
 *   - load enters 3D through pwaMapView.beginTest, adds the source and its
 *     three layers in the shared route colours, and throws naming the
 *     reason when 3D cannot be entered;
 *   - load(geojson) leaves the page alone; {chrome: false} sets
 *     body.map-recording and unload clears it;
 *   - frame sets the data and the camera and resolves once idle with every
 *     tile loaded, waits through an idle with tiles still loading, settles
 *     without an idle once every tile has stayed in for QUIET_MS (a map
 *     that never goes idle), jumps
 *     again when MapLibre lowered the camera before the heights were in,
 *     and rejects when the cap passes first;
 *   - a reveal frame blends towards cameraForBounds by the fit's weight;
 *   - the line is drawn again on the style a basemap swap brings;
 *   - unload removes the layers and source and hands back to endTest.
 *
 * SNOW-1549's live flight, with requestAnimationFrame queued by hand:
 *   - play drives jumpTo from each animation frame, never waiting for tiles,
 *     and the reveal still blends towards cameraForBounds;
 *   - a mousedown, touchstart or wheel on the canvas container, or Escape,
 *     stops it with reason `user` and keepCamera, and no frame follows;
 *     another key does not; the listeners go with the stop;
 *   - the end stops it once; stats() has the frame times and the share of
 *     follow frames drawn with tiles missing; each stop records one
 *     `3d.flight` line; preload eases over the route before the flight,
 *     starts it anyway past its 30 s deadline (preloadTimedOut), and a
 *     preload that throws ends it with reason `failed`, listeners gone;
 *   - ?fly=verbier fetches the route and plays it; it needs the debug log,
 *     turns recording on, and records why when canTest() refuses.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/map_3d_core.js';
import '../../static/js/map_3d_flight_core.js';
import '../../static/js/map_3d_flight_play_core.js';

const core = window.pwaMap3dFlightCore;

const ROUTE = {
  type: 'Feature',
  properties: { name: 'Breithorn' },
  geometry: {
    type: 'MultiLineString',
    coordinates: [[[7.729238, 45.93749], [7.735196, 45.931446], [7.744714, 45.933907], [7.74775, 45.940993]]],
  },
};

/** A MapLibre double: listeners, sources, layers, a camera. */
function fakeMap() {
  const handlers = {};
  const sources = {};
  const layers = [];
  const map = {
    tilesLoaded: true,
    sources,
    layers,
    on: (type, fn) => { (handlers[type] = handlers[type] || []).push(fn); },
    once: (type, fn) => {
      const wrapped = (e) => {
        handlers[type] = handlers[type].filter((h) => h !== wrapped);
        fn(e);
      };
      map.on(type, wrapped);
    },
    off: (type, fn) => { handlers[type] = (handlers[type] || []).filter((h) => h !== fn); },
    fire: (type, event = {}) => { for (const fn of [...(handlers[type] || [])]) fn(event); },
    listeners: (type) => (handlers[type] || []).length,
    addSource: vi.fn((id, spec) => { sources[id] = { spec, setData: vi.fn() }; }),
    getSource: (id) => sources[id],
    removeSource: vi.fn((id) => { delete sources[id]; }),
    addLayer: vi.fn((layer) => { layers.push(layer); }),
    getLayer: (id) => layers.find((l) => l.id === id),
    removeLayer: vi.fn((id) => { layers.splice(layers.findIndex((l) => l.id === id), 1); }),
    camera: { pitch: 0, zoom: 0 },
    // MapLibre's camera: where the last jump sent it, unless a test moves it.
    jumpTo: vi.fn((c) => { map.camera = { pitch: c.pitch, zoom: c.zoom }; }),
    getPitch: () => map.camera.pitch,
    getZoom: () => map.camera.zoom,
    triggerRepaint: vi.fn(),
    resize: vi.fn(),
    areTilesLoaded: vi.fn(() => map.tilesLoaded),
    loaded: () => map.tilesLoaded,
    getStyle: () => ({ sources: { base: {}, dem: {} } }),
    isSourceLoaded: (id) => map.tilesLoaded || id !== 'dem',
    isMoving: () => false,
    cameraForBounds: vi.fn(() => ({ center: { lng: 7.74, lat: 45.94 }, zoom: 13, bearing: 0 })),
    container: document.createElement('div'),
    getCanvasContainer: () => map.container,
    // An ease lands at once, as a zero-length one would, unless a test holds
    // it in flight with ``holdEases``.
    holdEases: false,
    easing: false,
    easeTo: vi.fn((c) => {
      if (map.holdEases) { map.easing = true; return; }
      map.camera = { pitch: c.pitch, zoom: c.zoom };
      map.fire('moveend');
    }),
    // MapLibre's stop(): ends any camera animation where it is.
    stop: vi.fn(() => { map.easing = false; }),
  };
  return map;
}

let env;

/** Load a fresh copy of the module over a fresh map and view. */
async function load({ beginTest = true, reason = null, search = '' } = {}) {
  vi.resetModules();
  document.body.className = '';
  window.history.replaceState({}, '', `/map/${search}`);
  env = { map: fakeMap() };
  window.snowdeskMapState = { map: env.map };
  window.pwaMapView = {
    canTest: vi.fn(() => ({ ok: beginTest, reason })),
    beginTest: vi.fn(() => beginTest),
    endTest: vi.fn(),
  };
  window.pwaRouteDrawingCore = { ROUTE_LINE_COLOUR: '#c0ffee', ROUTE_CASING_COLOUR: '#123456' };
  await import('../../static/js/map_3d_flight.js?t=' + Math.random());
  return window.pwaMap3dFlight;
}

beforeEach(() => {
  vi.useRealTimers();
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete window.pwaMap3dFlight;
  delete window.pwaDebugLog;
  window.history.replaceState({}, '', '/');
});

describe('load', () => {
  it('enters 3D and adds the source and three layers in the route colours', async () => {
    const flight = await load();
    const result = flight.load(ROUTE);
    expect(window.pwaMapView.beginTest).toHaveBeenCalledTimes(1);
    expect(env.map.sources['map-3d-flight']).toBeTruthy();
    expect(env.map.layers.map((l) => l.id)).toEqual([
      'map-3d-flight-casing', 'map-3d-flight-line', 'map-3d-flight-head',
    ]);
    // Added with no beforeId, so on top of the routes and everything else.
    for (const call of env.map.addLayer.mock.calls) expect(call[1]).toBeUndefined();
    expect(env.map.layers[0].paint['line-color']).toBe('#123456');
    expect(env.map.layers[1].paint['line-color']).toBe('#c0ffee');
    expect(env.map.layers[2].paint['circle-color']).toBe('#c0ffee');
    expect(result.length).toBeGreaterThan(1000);
    expect(result.phases).toEqual(core.PHASES);
  });

  it('leaves the page alone by default and lays the map bare with chrome: false', async () => {
    const flight = await load();
    flight.load(ROUTE);
    expect(document.body.classList.contains('map-recording')).toBe(false);
    expect(env.map.resize).not.toHaveBeenCalled();
    flight.load(ROUTE, { chrome: false });
    expect(document.body.classList.contains('map-recording')).toBe(true);
    expect(env.map.resize).toHaveBeenCalledTimes(1);
    // A second load replaces the layers rather than doubling them, and
    // enters 3D only once.
    expect(env.map.layers).toHaveLength(3);
    expect(window.pwaMapView.beginTest).toHaveBeenCalledTimes(1);
    flight.unload();
    expect(document.body.classList.contains('map-recording')).toBe(false);
  });

  it('throws, naming the reason, when 3D cannot be entered', async () => {
    const flight = await load({ beginTest: false, reason: 'offline' });
    expect(() => flight.load(ROUTE)).toThrow('3D is not available here: offline');
    expect(env.map.addSource).not.toHaveBeenCalled();
  });

  it('throws on GeoJSON with no line', async () => {
    const flight = await load();
    expect(() => flight.load({ type: 'Point', coordinates: [7.7, 45.9] })).toThrow(/No LineString/);
  });

  it('takes the core options from options.flight over the feature’s properties', async () => {
    const spy = vi.fn(core.buildFlight);
    window.pwaMap3dFlightCore = { ...core, buildFlight: spy };
    try {
      const flight = await load();
      flight.load({ ...ROUTE, properties: { flight: { seconds: 12 } } });
      expect(spy.mock.calls.at(-1)[1]).toEqual({ seconds: 12 });
      flight.load(ROUTE, { flight: { seconds: 8 } });
      expect(spy.mock.calls.at(-1)[1]).toEqual({ seconds: 8 });
      // The caller's options go over the route's, keeping the rest of them,
      // and a FeatureCollection's line feature carries its own.
      const breithorn = { ...ROUTE, properties: { flight: { seconds: 12, reveal: { bearingDeg: 15 } } } };
      flight.load({ type: 'FeatureCollection', features: [breithorn] }, { flight: { seconds: 20 } });
      expect(spy.mock.calls.at(-1)[1]).toEqual({ seconds: 20, reveal: { bearingDeg: 15 } });
    } finally {
      window.pwaMap3dFlightCore = core;
    }
  });
});

describe('frame', () => {
  it('sets the data and the camera, and resolves once idle with tiles loaded', async () => {
    const flight = await load();
    flight.load(ROUTE);
    const pending = flight.frame(0.6);
    const source = env.map.sources['map-3d-flight'];
    const data = source.setData.mock.calls[0][0];
    expect(data.features.map((f) => f.geometry.type)).toEqual(['LineString', 'Point']);
    const expected = core.flightFrame(core.buildFlight(ROUTE.geometry.coordinates), 0.6);
    expect(env.map.jumpTo).toHaveBeenCalledWith(expected.camera);
    expect(env.map.triggerRepaint).toHaveBeenCalled();
    env.map.fire('idle');
    await expect(pending).resolves.toEqual({ phase: 'follow' });
  });

  it('draws no line before follow, only the head', async () => {
    const flight = await load();
    flight.load(ROUTE);
    const pending = flight.frame(0);
    const data = env.map.sources['map-3d-flight'].setData.mock.calls[0][0];
    expect(data.features.map((f) => f.geometry.type)).toEqual(['Point']);
    env.map.fire('idle');
    await expect(pending).resolves.toEqual({ phase: 'establish' });
  });

  it('waits through an idle that still has tiles loading', async () => {
    const flight = await load();
    flight.load(ROUTE);
    env.map.tilesLoaded = false;
    let done = false;
    const pending = flight.frame(0.5).then(() => { done = true; });
    env.map.fire('idle');
    await Promise.resolve();
    expect(done).toBe(false);
    env.map.tilesLoaded = true;
    env.map.fire('idle');
    await pending;
    expect(done).toBe(true);
  });

  it('settles without an idle once every tile has stayed in for QUIET_MS after a render', async () => {
    // At some cameras over terrain MapLibre never goes idle; the frame
    // settles on its tiles alone, counted from the first render after the
    // jump, which is when the new camera's tiles are asked for.
    const flight = await load();
    flight.load(ROUTE);
    vi.useFakeTimers();
    let done = false;
    const pending = flight.frame(0.58).then(() => { done = true; });
    vi.advanceTimersByTime(flight.QUIET_MS * 2);
    await Promise.resolve();
    expect(done).toBe(false);
    env.map.fire('render');
    vi.advanceTimersByTime(flight.QUIET_MS);
    await Promise.resolve();
    expect(done).toBe(false);
    vi.advanceTimersByTime(500);
    await pending;
    expect(done).toBe(true);
    expect(env.map.listeners('render')).toBe(0);
    expect(env.map.listeners('idle')).toBe(0);
  });

  it('starts the quiet wait again when a tile goes back to loading', async () => {
    const flight = await load();
    flight.load(ROUTE);
    vi.useFakeTimers();
    const q = flight.QUIET_MS;
    let done = false;
    flight.frame(0.58).then(() => { done = true; });
    env.map.fire('render');
    vi.advanceTimersByTime(q * 0.6);
    env.map.tilesLoaded = false;
    vi.advanceTimersByTime(500);
    env.map.tilesLoaded = true;
    vi.advanceTimersByTime(q * 0.6);
    await Promise.resolve();
    expect(done).toBe(false);
    vi.advanceTimersByTime(q + 500);
    for (let i = 0; i < 5; i += 1) await Promise.resolve();
    expect(done).toBe(true);
  });

  it('jumps again once settled if MapLibre lowered the camera out of the ground', async () => {
    // Before the centre's elevation tile is in, MapLibre reads its height
    // as 0 and drops the pitch and zoom to keep the camera above ground.
    const flight = await load();
    flight.load(ROUTE);
    env.map.jumpTo.mockImplementationOnce((c) => { env.map.camera = { pitch: c.pitch / 2, zoom: c.zoom - 0.8 }; });
    let done = false;
    const pending = flight.frame(0.6).then((r) => { done = true; return r; });
    env.map.fire('idle');
    await Promise.resolve();
    await Promise.resolve();
    expect(done).toBe(false);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(2);
    expect(env.map.jumpTo.mock.calls[1][0]).toEqual(env.map.jumpTo.mock.calls[0][0]);
    env.map.fire('idle');
    await expect(pending).resolves.toEqual({ phase: 'follow' });
  });

  it('jumps once when the camera landed where it was sent', async () => {
    const flight = await load();
    flight.load(ROUTE);
    const pending = flight.frame(0.6);
    env.map.fire('idle');
    await pending;
    expect(env.map.jumpTo).toHaveBeenCalledTimes(1);
  });

  it('rejects when the cap passes before the map settles', async () => {
    const flight = await load();
    flight.load(ROUTE);
    vi.useFakeTimers();
    env.map.tilesLoaded = false;
    const pending = flight.frame(0.5);
    const assertion = expect(pending).rejects.toThrow('frame t=0.5 not settled after 60 s');
    vi.advanceTimersByTime(flight.FRAME_CAP_MS);
    await assertion;
  });

  it('names the sources still loading when the cap passes', async () => {
    const flight = await load();
    flight.load(ROUTE);
    vi.useFakeTimers();
    env.map.tilesLoaded = false;
    const pending = flight.frame(0.5);
    env.map.fire('render');
    const assertion = expect(pending).rejects.toThrow(
      '(tiles still loading: dem; loaded=false moving=false tiles=false renders=1 idles=0)',
    );
    vi.advanceTimersByTime(flight.FRAME_CAP_MS);
    await assertion;
  });

  it('waits as long as load\'s capMs says, for a slow renderer', async () => {
    const flight = await load();
    flight.load(ROUTE, { capMs: 300000 });
    vi.useFakeTimers();
    env.map.tilesLoaded = false;
    let failed = null;
    flight.frame(0.5).catch((e) => { failed = e; });
    vi.advanceTimersByTime(flight.FRAME_CAP_MS);
    await Promise.resolve();
    expect(failed).toBeNull();
    vi.advanceTimersByTime(300000 - flight.FRAME_CAP_MS);
    await Promise.resolve();
    await Promise.resolve();
    expect(String(failed)).toContain('not settled after 300 s');
  });

  it('blends a reveal frame towards cameraForBounds by the fit’s weight', async () => {
    const flight = await load();
    flight.load(ROUTE);
    const built = core.buildFlight(ROUTE.geometry.coordinates);
    const t = (built.cuts[3] + 1) / 2;
    const expected = core.flightFrame(built, t);
    const pending = flight.frame(t);
    const [bounds, opts] = env.map.cameraForBounds.mock.calls[0];
    expect(bounds).toEqual(expected.fit.bounds);
    expect(opts.pitch).toBe(expected.camera.pitch);
    expect(opts.bearing).toBe(expected.camera.bearing);
    const camera = env.map.jumpTo.mock.calls[0][0];
    const w = expected.fit.weight;
    expect(w).toBeGreaterThan(0);
    expect(w).toBeLessThan(1);
    expect(camera.zoom).toBeCloseTo(expected.camera.zoom + (13 - expected.camera.zoom) * w, 9);
    expect(camera.center[0]).toBeCloseTo(expected.camera.center[0] + (7.74 - expected.camera.center[0]) * w, 9);
    expect(camera.pitch).toBe(expected.camera.pitch);
    expect(camera.bearing).toBe(expected.camera.bearing);
    env.map.fire('idle');
    await expect(pending).resolves.toEqual({ phase: 'reveal' });
  });

  it('draws the line again on the style a basemap swap brings', async () => {
    // Entering 3D from another basemap swaps the style after load().
    const flight = await load();
    flight.load(ROUTE);
    const first = flight.frame(0.6);
    env.map.fire('idle');
    await first;
    for (const id of ['map-3d-flight-head', 'map-3d-flight-line', 'map-3d-flight-casing']) env.map.removeLayer(id);
    env.map.removeSource('map-3d-flight');
    env.map.fire('style.load');
    expect(env.map.layers.map((l) => l.id)).toEqual([
      'map-3d-flight-casing', 'map-3d-flight-line', 'map-3d-flight-head',
    ]);
    const data = env.map.sources['map-3d-flight'].setData.mock.calls[0][0];
    expect(data.features.map((f) => f.geometry.type)).toEqual(['LineString', 'Point']);
  });

  it('draws again before resolving when a swap lands while a frame settles', async () => {
    const flight = await load();
    flight.load(ROUTE);
    let done = false;
    const pending = flight.frame(0.6).then(() => { done = true; });
    env.map.removeSource('map-3d-flight');
    env.map.fire('idle');
    await Promise.resolve();
    await Promise.resolve();
    expect(done).toBe(false);
    expect(env.map.sources['map-3d-flight']).toBeTruthy();
    env.map.fire('idle');
    await pending;
    expect(done).toBe(true);
  });

  it('refuses a frame with no flight loaded', async () => {
    const flight = await load();
    await expect(flight.frame(0)).rejects.toThrow('No flight loaded');
  });
});

describe('unload', () => {
  it('removes the layers and source and puts the view back', async () => {
    const flight = await load();
    flight.load(ROUTE, { chrome: false });
    flight.unload();
    expect(env.map.layers).toEqual([]);
    expect(env.map.sources['map-3d-flight']).toBeUndefined();
    expect(window.pwaMapView.endTest).toHaveBeenCalledWith({});
    // A second unload does nothing more.
    flight.unload();
    expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
  });
});


// ---- The live flight (SNOW-1549) --------------------------------------------

/** requestAnimationFrame by hand: `step(ms)` runs the queued frames at a time. */
function stubFrames() {
  const queue = new Map();
  let next = 1;
  let now = 1000;
  vi.stubGlobal('requestAnimationFrame', vi.fn((fn) => { queue.set(next, fn); next += 1; return next - 1; }));
  vi.stubGlobal('cancelAnimationFrame', vi.fn((id) => { queue.delete(id); }));
  const step = (ms = 20) => {
    now += ms;
    const due = [...queue.entries()];
    queue.clear();
    for (const [, fn] of due) fn(now);
  };
  return { queue, step, run: (count, ms = 20) => { for (let i = 0; i < count; i += 1) step(ms); } };
}

/** A debug log double that records only while on, as debug_log.js does. */
function fakeDebugLog({ on = true } = {}) {
  const log = {
    on,
    lines: [],
    record: vi.fn((src, evt, detail) => { if (log.on) log.lines.push({ src, evt, detail }); }),
    setEnabled: vi.fn((value) => { log.on = !!value; }),
  };
  window.pwaDebugLog = log;
  return log;
}

/** Let the promise chains in flight run. */
async function settle(rounds = 10) {
  for (let i = 0; i < rounds; i += 1) await Promise.resolve();
}

const STOPS = [
  ['mousedown', () => env.map.container.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))],
  ['touchstart', () => env.map.container.dispatchEvent(new Event('touchstart', { bubbles: true }))],
  ['wheel', () => env.map.container.dispatchEvent(new Event('wheel', { bubbles: true }))],
  ['Escape', () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))],
];

describe('play', () => {
  it('drives jumpTo from each animation frame and never waits for the map', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 10 } });
    env.map.tilesLoaded = false;
    flight.play({ seconds: 10 });
    expect(env.map.jumpTo).not.toHaveBeenCalled();
    frames.run(3);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(3);
    // Three frames 20 ms apart: the clock is at 40 ms of 10 s.
    const built = core.buildFlight(ROUTE.geometry.coordinates, { seconds: 10 });
    expect(env.map.jumpTo.mock.calls[2][0]).toEqual(core.flightFrame(built, 0.004).camera);
    // No wait for idle or render, and so no repaint asked for.
    expect(env.map.listeners('idle')).toBe(0);
    expect(env.map.triggerRepaint).not.toHaveBeenCalled();
    expect(frames.queue.size).toBe(1);
    flight.stop();
  });

  it('jumps a reveal frame to the camera cameraFor blends', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    const built = core.buildFlight(ROUTE.geometry.coordinates, { seconds: 1 });
    flight.play({ seconds: 1 });
    // Into the reveal: past cuts[3] of 1 s, at 20 ms a frame.
    const into = Math.ceil((built.cuts[3] * 1000) / 20) + 3;
    frames.run(into);
    const last = env.map.jumpTo.mock.calls.at(-1)[0];
    const t = ((into - 1) * 20) / 1000;
    const expected = core.flightFrame(built, t);
    expect(expected.phase).toBe('reveal');
    const w = expected.fit.weight;
    expect(last.zoom).toBeCloseTo(expected.camera.zoom + (13 - expected.camera.zoom) * w, 9);
    expect(last.center[0]).toBeCloseTo(expected.camera.center[0] + (7.74 - expected.camera.center[0]) * w, 9);
    flight.stop();
  });

  it('sets the line\'s data each frame and thaws the elevation first', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    expect(flight.LINE_EVERY_N).toBe(1);
    env.map._elevationFreeze = true;
    flight.play({ seconds: 1 });
    frames.run(4);
    expect(env.map._elevationFreeze).toBe(false);
    expect(env.map.sources['map-3d-flight'].setData).toHaveBeenCalledTimes(4);
    flight.stop();
  });

  it.each(STOPS)('stops on %s with reason user, keeping the camera', async (_name, fire) => {
    const frames = stubFrames();
    const log = fakeDebugLog();
    const flight = await load();
    flight.load(ROUTE);
    const playing = flight.play({ seconds: 10 });
    frames.run(5);
    fire();
    const result = await playing;
    expect(result.reason).toBe('user');
    expect(window.pwaMapView.endTest).toHaveBeenCalledWith({ keepCamera: true });
    const jumps = env.map.jumpTo.mock.calls.length;
    frames.run(5);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(jumps);
    expect(frames.queue.size).toBe(0);
    expect(log.lines.filter((l) => l.evt === '3d.flight')).toHaveLength(1);
  });

  it('does not stop on another key', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE);
    flight.play({ seconds: 10 });
    frames.run(2);
    for (const key of ['ArrowUp', 'a']) document.dispatchEvent(new KeyboardEvent('keydown', { key }));
    frames.run(2);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(4);
    expect(window.pwaMapView.endTest).not.toHaveBeenCalled();
    flight.stop();
  });

  it('takes its listeners off with the stop', async () => {
    stubFrames();
    const flight = await load();
    flight.load(ROUTE);
    const container = env.map.container;
    const addSpy = vi.spyOn(container, 'addEventListener');
    const removeSpy = vi.spyOn(container, 'removeEventListener');
    const docRemove = vi.spyOn(document, 'removeEventListener');
    flight.play({ seconds: 10 });
    expect(addSpy.mock.calls.map((c) => c[0]).sort()).toEqual(['mousedown', 'touchstart', 'wheel']);
    flight.stop({ reason: 'user' });
    expect(removeSpy.mock.calls.map((c) => c[0]).sort()).toEqual(['mousedown', 'touchstart', 'wheel']);
    expect(docRemove.mock.calls.some((c) => c[0] === 'keydown')).toBe(true);
    // A later touch stops nothing more.
    STOPS[0][1]();
    expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
    docRemove.mockRestore();
  });

  it('stops itself once at the end', async () => {
    const frames = stubFrames();
    const log = fakeDebugLog();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    const playing = flight.play({ seconds: 1 });
    frames.run(60);
    const result = await playing;
    expect(result.reason).toBe('end');
    expect(result.frames).toBe(51);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(51);
    expect(frames.queue.size).toBe(0);
    expect(flight.stop()).toBeNull();
    expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
    expect(window.pwaMapView.endTest).toHaveBeenCalledWith({ keepCamera: true });
    expect(log.lines.filter((l) => l.evt === '3d.flight')).toEqual([{ src: 'map', evt: '3d.flight', detail: result }]);
  });

  it('counts frame times and the follow frames drawn with tiles missing', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    // The driver asks after each follow frame; every third answer is no.
    const answers = [];
    env.map.areTilesLoaded.mockImplementation(() => {
      answers.push(answers.length % 3 !== 0);
      return answers.at(-1);
    });
    const playing = flight.play({ seconds: 1 });
    // Every tenth frame takes 40 ms (under the clock's 50 ms clamp).
    for (let i = 0; i < 60; i += 1) frames.step(i % 10 === 9 ? 40 : 20);
    const result = await playing;
    const missing = answers.filter((a) => !a).length;
    expect(result.followFrames).toBe(answers.length);
    expect(result.followFrames).toBeGreaterThan(10);
    expect(result.popInShare).toBe(Math.round((missing / answers.length) * 1000) / 1000);
    expect(result.medianMs).toBe(20);
    expect(result.p95Ms).toBe(40);
    expect(result.preloaded).toBe(false);
    expect(flight.stats()).toEqual(result);
  });

  it('reports a pop-in share of the follow frames it scripted', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    env.map.tilesLoaded = false;
    const playing = flight.play({ seconds: 1 });
    frames.run(60);
    const result = await playing;
    expect(result.popInShare).toBe(1);
    expect(result.frames).toBe(51);
    expect(result.followFrames).toBeGreaterThan(0);
    expect(result.followFrames).toBeLessThan(51);
  });

  it('preloads along the route before the flight starts', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    const playing = flight.play({ seconds: 1, preload: true });
    await settle(200);
    expect(env.map.easeTo).toHaveBeenCalled();
    const ease = env.map.easeTo.mock.calls[0][0];
    expect(ease.zoom).toBe(core.DEFAULTS.follow.zoom);
    expect(ease.pitch).toBe(core.DEFAULTS.follow.pitch);
    expect(ease.essential).toBe(true);
    expect(env.map.jumpTo).not.toHaveBeenCalled();
    frames.run(60);
    const result = await playing;
    expect(result.reason).toBe('end');
    expect(result.preloaded).toBe(true);
    expect(result.preloadTiles).toBeGreaterThan(env.map.easeTo.mock.calls.length);
  });

  it('starts no flight when stopped during the preload', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    env.map.tilesLoaded = false;
    vi.useFakeTimers();
    const playing = flight.play({ seconds: 1, preload: true });
    await settle();
    flight.stop({ reason: 'user' });
    await vi.runAllTimersAsync();
    const result = await playing;
    expect(result.reason).toBe('user');
    expect(frames.queue.size).toBe(0);
    expect(env.map.jumpTo).not.toHaveBeenCalled();
  });

  it('stops a preload ease that is still moving when the flight stops', async () => {
    stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    env.map.tilesLoaded = false;
    env.map.holdEases = true;
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    const playing = flight.play({ seconds: 1, preload: true });
    await vi.advanceTimersByTimeAsync(10);
    expect(env.map.easing).toBe(true);
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    const result = await playing;
    expect(result.reason).toBe('user');
    expect(env.map.stop).toHaveBeenCalled();
    expect(env.map.easing).toBe(false);
    expect(window.pwaMapView.endTest).toHaveBeenCalledWith({ keepCamera: true });
  });

  it('starts the flight anyway when the whole preload passes its deadline', async () => {
    const frames = stubFrames();
    const flight = await load();
    // A straight 23 km line crosses a dozen tiles at the follow zoom, more
    // than two stops' 15 s caps fit into the 30 s deadline.
    const long = { type: 'LineString', coordinates: [[7.0, 46.0], [7.3, 46.0]] };
    flight.load(long, { flight: { seconds: 1 } });
    env.map.tilesLoaded = false;
    // Timers and the clock only: the animation frames stay stubFrames'.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
    const playing = flight.play({ seconds: 1, preload: true });
    await vi.advanceTimersByTimeAsync(29000);
    expect(env.map.jumpTo).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2000);
    // Two stops' worth of eases, not one per tile.
    expect(env.map.easeTo.mock.calls.length).toBeLessThanOrEqual(3);
    expect(flight.stats().preloadTimedOut).toBe(true);
    expect(flight.stats().preloadTiles).toBeGreaterThan(10);
    expect(frames.queue.size).toBe(1);
    frames.run(60);
    const result = await playing;
    expect(result.reason).toBe('end');
    expect(result.preloadTimedOut).toBe(true);
    expect(result.preloadMs).toBeGreaterThanOrEqual(30000);
    expect(env.map.jumpTo).toHaveBeenCalled();
  });

  it('says the preload did not time out when its tiles came in', async () => {
    const frames = stubFrames();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    const playing = flight.play({ seconds: 1, preload: true });
    await settle(200);
    frames.run(60);
    expect((await playing).preloadTimedOut).toBe(false);
  });

  it('ends with reason failed when the preload throws, its listeners gone', async () => {
    const frames = stubFrames();
    const log = fakeDebugLog();
    const flight = await load();
    flight.load(ROUTE, { flight: { seconds: 1 } });
    const core3d = window.pwaMap3dCore;
    window.pwaMap3dCore = { ...core3d, prefetchDemTiles: () => { throw new Error('no tiles here'); } };
    try {
      const playing = flight.play({ seconds: 1, preload: true });
      const result = await playing;
      expect(result.reason).toBe('failed');
      expect(result.error).toContain('no tiles here');
      expect(log.lines).toEqual([{ src: 'map', evt: '3d.flight', detail: result }]);
      expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
      expect(window.pwaMapView.endTest).toHaveBeenCalledWith({ keepCamera: true });
      // The listeners went with it: a touch or Escape stops nothing more.
      for (const [, fire] of STOPS) fire();
      expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
      expect(log.lines).toHaveLength(1);
      expect(frames.queue.size).toBe(0);
      expect(env.map.jumpTo).not.toHaveBeenCalled();
    } finally {
      window.pwaMap3dCore = core3d;
    }
  });

  it('enters the test again to play after a stop, and refuses without a flight', async () => {
    stubFrames();
    const flight = await load();
    expect(() => flight.play()).toThrow('No flight loaded');
    flight.load(ROUTE);
    flight.play({ seconds: 10 });
    expect(() => flight.play()).toThrow(/playing already/);
    flight.stop();
    flight.play({ seconds: 10 });
    expect(window.pwaMapView.beginTest).toHaveBeenCalledTimes(2);
    flight.stop();
  });

  it('puts the view and camera back when unloaded mid-flight', async () => {
    const frames = stubFrames();
    const log = fakeDebugLog();
    const flight = await load();
    flight.load(ROUTE);
    flight.play({ seconds: 10 });
    frames.run(2);
    flight.unload();
    expect(window.pwaMapView.endTest).toHaveBeenCalledTimes(1);
    expect(window.pwaMapView.endTest).toHaveBeenCalledWith({});
    expect(frames.queue.size).toBe(0);
    expect(log.lines.map((l) => l.detail.reason)).toEqual(['unload']);
  });
});

describe('the ?fly= link', () => {
  const geojson = () => JSON.parse(JSON.stringify(ROUTE));

  /** A fetch double answering the route. */
  const stubFetch = () => {
    const fetchSpy = vi.fn(async () => ({ ok: true, status: 200, json: async () => geojson() }));
    vi.stubGlobal('fetch', fetchSpy);
    return fetchSpy;
  };

  it('fetches the Verbier route and plays it for as long as its length gives', async () => {
    const frames = stubFrames();
    const fetchSpy = stubFetch();
    const log = fakeDebugLog();
    const flight = await load({ search: '?fly=verbier' });
    await settle();
    expect(fetchSpy).toHaveBeenCalledWith('/static/flyby/verbier-one-run.geojson', expect.anything());
    expect(window.pwaMapView.beginTest).toHaveBeenCalledTimes(1);
    frames.run(3);
    expect(env.map.jumpTo).toHaveBeenCalledTimes(3);
    // The test route is a few hundred metres, so it flies the minimum.
    expect(flight.stats().seconds).toBe(window.pwaMap3dFlightPlayCore.MIN_SECONDS);
    expect(flight.stats().preloaded).toBe(false);
    STOPS[3][1]();
    await settle();
    expect(log.lines.filter((l) => l.evt === '3d.flight')).toHaveLength(1);
    expect(log.setEnabled).not.toHaveBeenCalled();
  });

  it('preloads with &preload=1', async () => {
    stubFrames();
    stubFetch();
    fakeDebugLog();
    const flight = await load({ search: '?fly=verbier&preload=1' });
    await settle(200);
    expect(env.map.easeTo).toHaveBeenCalled();
    expect(flight.stats().preloaded).toBe(true);
    flight.stop();
  });

  it('waits for the map to load first', async () => {
    stubFrames();
    const fetchSpy = stubFetch();
    fakeDebugLog();
    vi.resetModules();
    window.history.replaceState({}, '', '/map/?fly=verbier');
    env = { map: fakeMap() };
    env.map.tilesLoaded = false;
    window.snowdeskMapState = { map: env.map };
    window.pwaMapView = { canTest: vi.fn(() => ({ ok: true, reason: null })), beginTest: vi.fn(() => true), endTest: vi.fn() };
    window.pwaRouteDrawingCore = { ROUTE_LINE_COLOUR: '#c0ffee', ROUTE_CASING_COLOUR: '#123456' };
    await import('../../static/js/map_3d_flight.js?t=' + Math.random());
    await settle();
    expect(fetchSpy).not.toHaveBeenCalled();
    env.map.tilesLoaded = true;
    env.map.fire('load');
    await settle();
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    window.pwaMap3dFlight.stop();
  });

  it('warns and does not fly without the debug log', async () => {
    stubFrames();
    const fetchSpy = stubFetch();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await load({ search: '?fly=verbier' });
    await settle();
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('debug log'));
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(window.pwaMapView.beginTest).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('turns recording on before it plays, so the stop\'s line is kept', async () => {
    const frames = stubFrames();
    stubFetch();
    const log = fakeDebugLog({ on: false });
    const flight = await load({ search: '?fly=verbier' });
    expect(log.setEnabled).toHaveBeenCalledWith(true);
    await settle();
    expect(window.pwaMapView.beginTest).toHaveBeenCalledTimes(1);
    expect(log.setEnabled.mock.invocationCallOrder[0]).toBeLessThan(window.pwaMapView.beginTest.mock.invocationCallOrder[0]);
    frames.run(2);
    flight.stop({ reason: 'user' });
    expect(log.lines.map((l) => l.evt)).toEqual(['3d.flight.recording', '3d.flight']);
  });

  it('records why and does not fly when canTest refuses', async () => {
    stubFrames();
    const fetchSpy = stubFetch();
    const log = fakeDebugLog();
    await load({ search: '?fly=verbier', beginTest: false, reason: 'device' });
    await settle();
    expect(log.lines).toEqual([
      { src: 'map', evt: '3d.flight.refused', detail: { route: 'verbier', reason: 'device' } },
    ]);
    expect(fetchSpy).not.toHaveBeenCalled();
    expect(window.pwaMapView.beginTest).not.toHaveBeenCalled();
  });

  it('does nothing with no ?fly=, and warns on a route it does not know', async () => {
    stubFrames();
    const fetchSpy = stubFetch();
    fakeDebugLog();
    await load();
    await settle();
    expect(fetchSpy).not.toHaveBeenCalled();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await load({ search: '?fly=zermatt' });
    await settle();
    expect(warn).toHaveBeenCalledWith(expect.stringContaining('zermatt'));
    expect(fetchSpy).not.toHaveBeenCalled();
    warn.mockRestore();
  });

  it('records a failed fetch', async () => {
    stubFrames();
    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: false, status: 404 })));
    const log = fakeDebugLog();
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await load({ search: '?fly=verbier' });
    await settle();
    expect(log.lines.map((l) => l.evt)).toEqual(['3d.flight.failed']);
    expect(log.lines[0].detail.error).toContain('404');
    warn.mockRestore();
  });
});
