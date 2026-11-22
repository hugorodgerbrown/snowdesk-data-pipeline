// @ts-check
/*
 * static/js/map_3d_flight.js — a 3D fly-past on /map/ (SNOW-1466).
 *
 * Loaded after map_view_3d.js, for a reader in the map_3d flag
 * (public/map.html). It flies the camera along a route through /map/'s own
 * 3D view, one frame at a time, so the promo video's recorder
 * (bin/record-3d-flyby) can screenshot each frame once its tiles are in
 * (docs/decisions/a-fly-past-is-rendered-frame-by-frame.md). The path
 * itself is map_3d_flight_core.js; this is only the part that needs a map.
 *
 * Publishes window.pwaMap3dFlight:
 *
 *   load(geojson, options = {}) — builds the flight from the first
 *     LineString or MultiLineString in a Feature, FeatureCollection or
 *     bare geometry, with options.flight merged over the feature's
 *     properties.flight as the core's options. Enters 3D through
 *     window.pwaMapView.beginTest(), which saves the camera and the view and
 *     rests the watchdog, and throws if 3D cannot be entered here, naming
 *     canTest()'s reason. Adds the `map-3d-flight` source and its casing,
 *     line and head layers on top, in the route colours
 *     window.pwaRouteDrawingCore publishes. options.chrome = false sets
 *     body.map-recording, which lays the map over the whole page with no
 *     controls (src/css/main.css); the default leaves the page alone.
 *   frame(t) — draws the frame t of the way through (0..1) and resolves
 *     with its phase once the map is idle with every tile loaded (or every
 *     tile has stayed loaded for QUIET_MS, for a camera where MapLibre
 *     never goes idle), jumping
 *     a second time if MapLibre moved the camera to keep it out of ground
 *     whose height had not loaded yet. If that
 *     has not happened within FRAME_CAP_MS (or load's options.capMs, which
 *     the recorder raises for software rendering) it rejects, so a half-loaded
 *     frame cannot reach a video. A reveal frame fits the route's bounds
 *     with map.cameraForBounds at the core's pitch and bearing, and blends
 *     the centre and zoom towards that by the frame's fit weight.
 *   unload() — removes the layers and the source, clears map-recording
 *     and puts the view and camera back (pwaMapView.endTest()).
 *
 * SNOW-1549 adds a live flight beside the recorder's, to measure how well a
 * device keeps up with one (docs/research/live-3d-flight/README.md). The
 * recorder's load / frame / unload are unchanged.
 *
 *   play({seconds, preload}) — plays the loaded flight in real time: each
 *     animation frame takes its t from map_3d_flight_play_core.js's clock
 *     (seconds defaults to the flight's own), draws the line every
 *     LINE_EVERY_N frames and jumps the camera to cameraFor(frame), with
 *     thawElevation first. It never waits for tiles and never jumps twice:
 *     a frame drawn with tiles missing is what it measures. Re-enters 3D
 *     through pwaMapView.beginTest() after a stop. With preload it first
 *     eases the camera over the route at the follow zoom and pitch, one
 *     stop per vector tile the line crosses, waiting at each for its tiles,
 *     so MapLibre's own cache holds them before the flight starts. The
 *     whole preload gives up after PRELOAD_DEADLINE_MS and the flight
 *     starts anyway, with preloadTimedOut in its stats; a preload that
 *     throws ends the flight with reason `failed` and the error.
 *     Resolves with stats() once the flight stops.
 *   stop({reason}) — ends a playing flight: the loop and its listeners go,
 *     and pwaMapView.endTest({keepCamera: true}) leaves the camera where it
 *     is. Only a mousedown, touchstart or wheel on the map's canvas
 *     container, or Escape, stops it early (reason `user`); the end stops
 *     it with reason `end`. Each stop records one `map 3d.flight` line in
 *     window.pwaDebugLog with stats().
 *   stats() — the flight's figures so far: frames drawn; the median and
 *     p95 frame time, by map_3d_core.frameStats over every animation-frame
 *     interval of the flight, all four phases; the share of follow-phase
 *     frames only drawn while !map.areTilesLoaded(); whether it preloaded,
 *     the preload's tile count and time, and whether it timed out.
 *
 * THE LINK. `/map/?fly=verbier` (and `&preload=1`) plays one lift and one
 * run from the Verbier lift-served day (static/flyby/verbier-one-run.geojson,
 * 8.2 km) once the map has loaded, for as long as
 * pwaMap3dFlightPlayCore.secondsFromLength gives its length (about 30 s). It needs the debug log (the debug_log flag),
 * where the figures land: without window.pwaDebugLog it warns in the
 * console and does not fly; with recording off it turns it on and records
 * a `3d.flight.recording` line saying so. A device canTest() refuses gets a
 * `3d.flight.refused` line with the reason, and no flight. The script loads
 * only for the map_3d flag, so outside it the link does nothing. It plays
 * under prefers-reduced-motion too: it is a staff measurement.
 *
 * The page shows no words of its own, so nothing here is translated.
 */
(function map3dFlightInit() {
  'use strict';

  const core = self.pwaMap3dFlightCore;
  const playCore = self.pwaMap3dFlightPlayCore;
  const mapState = window.snowdeskMapState;
  const map = mapState ? mapState.map : null;
  if (!core || !map) return;
  /** The script tag, for the fixture's URL the page stamps on it. */
  const script = /** @type {?HTMLScriptElement} */ (document.currentScript);

  /** The flight's source and its layers, bottom to top. */
  const SOURCE_ID = 'map-3d-flight';
  const LAYER_IDS = Object.freeze(['map-3d-flight-casing', 'map-3d-flight-line', 'map-3d-flight-head']);
  /** How long a frame may take to settle before it fails. */
  const FRAME_CAP_MS = 60000;
  /**
   * A frame whose tiles have all stayed in this long has settled, though
   * the map never goes idle (settled()); checked this often.
   */
  const QUIET_MS = 500;
  const QUIET_POLL_MS = 250;
  /** Room left round the route when the reveal fits it, in CSS pixels. */
  const REVEAL_PADDING = 120;
  /** The body class a recording sets. */
  const RECORDING_CLASS = 'map-recording';
  /** A live flight sets the drawn line's data every this many frames. */
  const LINE_EVERY_N = 1;
  /** The routes `?fly=` names, as the data attribute holding each URL. */
  const LINK_ROUTES = Object.freeze({ verbier: 'flyVerbier' });
  /** Where the Verbier route is when the page stamps no URL on the script. */
  const VERBIER_FALLBACK_URL = '/static/flyby/verbier-one-run.geojson';
  /** How long the preload waits at one stop for its tiles. */
  const PRELOAD_STOP_CAP_MS = 15000;
  /** How long the whole preload may take before the flight starts anyway. */
  const PRELOAD_DEADLINE_MS = 30000;
  /** How long one preload ease takes, and how often a stop checks its tiles. */
  const PRELOAD_EASE_MS = 300;
  const PRELOAD_POLL_MS = 100;

  /** @type {any} The flight loaded now, if one is. */
  let flight = null;
  /** @type {any} The source's data for the last frame drawn. */
  let lastData = null;
  /** How long a frame may take to settle for this flight. */
  let capMs = FRAME_CAP_MS;
  /** Whether the map is in pwaMapView's test for the flight now. */
  let inTest = false;
  /**
   * The live flight playing now, if one is.
   *
   * @type {?{
   *   clock: any, raf: number, lastNow: ?number, intervals: number[],
   *   frames: number, followFrames: number, followMissing: number,
   *   preloaded: boolean, preloadTiles: number, preloadMs: number,
   *   preloadTimedOut: boolean,
   *   seconds: number, playing: boolean, finish: (stats: any) => void,
   * }}
   */
  let live = null;
  /** The figures of the last live flight, once it has stopped. */
  let lastStats = /** @type {any} */ (null);

  /**
   * The first line in a GeoJSON object, as {coords, properties}.
   *
   * @param {any} geojson
   * @returns {{coords: any, properties: any} | null}
   */
  function firstLine(geojson) {
    if (!geojson || typeof geojson !== 'object') return null;
    if (geojson.type === 'FeatureCollection') {
      for (const feature of geojson.features || []) {
        const found = firstLine(feature);
        if (found) return found;
      }
      return null;
    }
    if (geojson.type === 'Feature') {
      const found = firstLine(geojson.geometry);
      return found ? { coords: found.coords, properties: geojson.properties || {} } : null;
    }
    if (geojson.type === 'LineString' || geojson.type === 'MultiLineString') {
      return { coords: geojson.coordinates, properties: {} };
    }
    return null;
  }

  /** The route colours, from the module that owns them. */
  function colours() {
    const routeCore = /** @type {any} */ (window).pwaRouteDrawingCore;
    if (!routeCore) throw new Error('pwaRouteDrawingCore is not loaded');
    return { line: routeCore.ROUTE_LINE_COLOUR, casing: routeCore.ROUTE_CASING_COLOUR };
  }

  /** Take the flight's layers and source off the map, if they are there. */
  function removeLayers() {
    for (const id of [...LAYER_IDS].reverse()) if (map.getLayer(id)) map.removeLayer(id);
    if (map.getSource(SOURCE_ID)) map.removeSource(SOURCE_ID);
  }

  /** Put the flight's source and layers on the map, on top. */
  function addLayers() {
    removeLayers();
    const { line, casing } = colours();
    map.addSource(SOURCE_ID, { type: 'geojson', data: { type: 'FeatureCollection', features: [] } });
    const isLine = ['==', ['geometry-type'], 'LineString'];
    map.addLayer({
      id: LAYER_IDS[0], type: 'line', source: SOURCE_ID, filter: isLine,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': casing, 'line-width': 9, 'line-opacity': 0.8 },
    });
    map.addLayer({
      id: LAYER_IDS[1], type: 'line', source: SOURCE_ID, filter: isLine,
      layout: { 'line-cap': 'round', 'line-join': 'round' },
      paint: { 'line-color': line, 'line-width': 5.5 },
    });
    map.addLayer({
      id: LAYER_IDS[2], type: 'circle', source: SOURCE_ID, filter: ['==', ['geometry-type'], 'Point'],
      paint: {
        'circle-radius': 7,
        'circle-color': line,
        'circle-stroke-color': '#ffffff',
        'circle-stroke-width': 3,
        'circle-pitch-alignment': 'map',
      },
    });
  }

  /**
   * Put the layers back if a setStyle took them, and draw the last frame's
   * data. Entering 3D from another basemap swaps the style after load()
   * has added the layers, and the swap wipes them (SNOW-1466).
   */
  function draw() {
    if (!flight) return;
    if (!map.getSource(SOURCE_ID)) {
      try {
        addLayers();
      } catch (_err) {
        // The new style is still loading; its style.load draws again.
        return;
      }
    }
    const source = map.getSource(SOURCE_ID);
    if (source && lastData) source.setData(lastData);
  }

  /**
   * The source's data for a frame: the drawn line, if there is one, and the head.
   *
   * @param {any} frame
   */
  function frameData(frame) {
    const features = [];
    if (frame.drawn.length >= 2) {
      features.push({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: frame.drawn } });
    }
    features.push({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: frame.head } });
    return { type: 'FeatureCollection', features };
  }

  /**
   * The camera to jump to for a frame: the core's, or in the reveal its
   * blend towards the fitted bounds.
   *
   * @param {any} frame
   * @returns {{center: [number, number], zoom: number, pitch: number, bearing: number}}
   */
  function cameraFor(frame) {
    const cam = frame.camera;
    if (!frame.fit || frame.fit.weight <= 0) return cam;
    const fitted = map.cameraForBounds(frame.fit.bounds, {
      padding: REVEAL_PADDING, pitch: cam.pitch, bearing: cam.bearing,
    });
    if (!fitted) return cam;
    const c = fitted.center;
    const centre = Array.isArray(c) ? c : [c.lng, c.lat];
    const w = frame.fit.weight;
    return {
      center: [cam.center[0] + (centre[0] - cam.center[0]) * w, cam.center[1] + (centre[1] - cam.center[1]) * w],
      zoom: cam.zoom + (fitted.zoom - cam.zoom) * w,
      pitch: cam.pitch,
      bearing: cam.bearing,
    };
  }

  /**
   * Let MapLibre read the centre's height again.
   *
   * MapLibre 4.7 sets `_elevationFreeze` when a camera ease starts over
   * terrain and clears it only at the end of an ease asked to freeze, or of a
   * gesture. After any other ease over terrain (the page's own camera
   * moves) it stays set, so the centre keeps the height it had then, and a
   * jump to the route draws the camera at that height: under the mountain,
   * the ground streaked and the sky missing. A reader's first drag clears
   * it; a recording makes none.
   * The property is MapLibre's own, so this is checked against the vendored
   * version (static/js/maplibre-gl.min.js) and does nothing if it is gone.
   */
  function thawElevation() {
    const internal = /** @type {any} */ (map);
    if (internal._elevationFreeze === true) internal._elevationFreeze = false;
  }

  /**
   * Whether the map's pitch or zoom is not the camera it was sent to.
   *
   * @param {{zoom: number, pitch: number}} camera
   * @returns {boolean}
   */
  function drifted(camera) {
    return Math.abs(map.getPitch() - camera.pitch) > 0.01 || Math.abs(map.getZoom() - camera.zoom) > 0.001;
  }

  /**
   * Whether every source in the style has all its tiles in.
   *
   * @returns {boolean}
   */
  function tilesIn() {
    const style = map.getStyle();
    const ids = Object.keys((style && style.sources) || {});
    return ids.every((id) => map.isSourceLoaded(id)) && map.areTilesLoaded();
  }

  /**
   * What a frame that has not settled is still waiting for, for its error:
   * the sources with tiles still loading, then the map's own state.
   *
   * @param {{renders: number, idles: number}} seen Events since the jump.
   * @returns {string}
   */
  function waitingOn(seen) {
    const style = map.getStyle();
    const loading = Object.keys((style && style.sources) || {}).filter((id) => !map.isSourceLoaded(id));
    const state = `loaded=${map.loaded()} moving=${map.isMoving()} tiles=${map.areTilesLoaded()}`
      + ` renders=${seen.renders} idles=${seen.idles}`;
    if (loading.length) return `tiles still loading: ${loading.join(', ')}; ${state}`;
    return `every source loaded; ${state}`;
  }

  /**
   * Resolve once the map has drawn the frame with every tile loaded; reject
   * after the cap.
   *
   * Settled means an idle with every tile loaded, or every tile staying
   * loaded for QUIET_MS, checked every QUIET_POLL_MS whatever the map is
   * doing. MapLibre fires idle only once a render leaves nothing to do, and
   * at some cameras over terrain it never gets there, so idle never comes
   * (frame 349 of the Breithorn, 7 Nov 2026, on a Mac GPU and under
   * SwiftShader alike). The tiles are what a frame waits for; a label still
   * fading is not worth failing the run. The wait starts only after a
   * render since the jump, the one that asks for the new camera's tiles,
   * and every tile load asks for another, so a frame whose tiles have been
   * in for QUIET_MS has been drawn with them.
   *
   * @param {number} t For the error.
   * @returns {Promise<void>}
   */
  function settled(t) {
    return new Promise((resolve, reject) => {
      let done = false;
      let quietSince = 0;
      const seen = { renders: 0, idles: 0 };
      /** @param {Error} [error] */
      const finish = (error) => {
        if (done) return;
        done = true;
        clearTimeout(timer);
        clearInterval(poll);
        map.off('idle', onIdle);
        map.off('render', onRender);
        if (error) reject(error);
        else resolve();
      };
      const timer = setTimeout(() => {
        finish(new Error(`frame t=${t} not settled after ${capMs / 1000} s (${waitingOn(seen)})`));
      }, capMs);
      const poll = setInterval(() => {
        // Until the map has drawn once since the jump it has not asked for
        // the new camera's tiles, so the old ones would count as in.
        if (!seen.renders || !tilesIn()) {
          quietSince = 0;
          return;
        }
        if (!quietSince) quietSince = Date.now();
        else if (Date.now() - quietSince >= QUIET_MS) finish();
      }, QUIET_POLL_MS);
      const onIdle = () => {
        seen.idles += 1;
        if (map.areTilesLoaded()) finish();
      };
      const onRender = () => {
        seen.renders += 1;
      };
      map.on('idle', onIdle);
      map.on('render', onRender);
      map.triggerRepaint();
    });
  }

  /**
   * Enter pwaMapView's test for the flight, unless the map is in it already.
   * Throws, naming canTest()'s reason, if 3D cannot be entered here.
   */
  function enterTest() {
    const view = /** @type {any} */ (window).pwaMapView;
    if (!view) throw new Error('3D is not available here: no 3D view on this page');
    if (inTest) return;
    if (!view.beginTest()) {
      const why = view.canTest();
      throw new Error(`3D is not available here: ${(why && why.reason) || 'the view would not enter 3D'}`);
    }
    inTest = true;
  }

  /**
   * Load a route to fly.
   *
   * @param {any} geojson
   * @param {{chrome?: boolean, flight?: any, capMs?: number}} [options]
   * @returns {{length: number, phases: readonly string[]}}
   */
  function load(geojson, options = {}) {
    const line = firstLine(geojson);
    if (!line) throw new Error('No LineString or MultiLineString to fly');
    // The caller's options go over the route's own, so a recorder's
    // seconds do not drop the route's camera settings.
    const built = core.buildFlight(line.coords, { ...(line.properties.flight || {}), ...(options.flight || {}) });
    enterTest();
    flight = built;
    capMs = options.capMs && options.capMs > 0 ? options.capMs : FRAME_CAP_MS;
    addLayers();
    if (options.chrome === false) {
      document.body.classList.add(RECORDING_CLASS);
      map.resize();
    } else if (document.body.classList.contains(RECORDING_CLASS)) {
      document.body.classList.remove(RECORDING_CLASS);
      map.resize();
    }
    return { length: built.length, phases: core.PHASES };
  }

  /**
   * Draw the frame t of the way through, once its tiles are in.
   *
   * @param {number} t
   * @returns {Promise<{phase: string}>}
   */
  async function frame(t) {
    if (!flight) throw new Error('No flight loaded');
    const f = core.flightFrame(flight, t);
    lastData = frameData(f);
    draw();
    const camera = cameraFor(f);
    thawElevation();
    map.jumpTo(camera);
    await settled(t);
    // A basemap swap that landed while this frame settled took the line
    // with it; draw it again on the new style before the screenshot.
    if (!map.getSource(SOURCE_ID)) {
      draw();
      await settled(t);
    }
    // MapLibre keeps the camera out of the ground by lowering its pitch and
    // zoom, judged against the centre's height at the jump. After a long
    // jump that height is the old centre's, or 0 before its tile is in, so
    // the camera can be pushed down. Once settled the height is right, and
    // the same jump lands where it should (SNOW-1466).
    if (drifted(camera)) {
      map.jumpTo(camera);
      await settled(t);
    }
    return { phase: f.phase };
  }

  /** Take the flight off the map and put the view and camera back. */
  function unload() {
    // A flight playing still is ended with the view and camera put back,
    // as unload always does.
    if (live) halt('unload', {});
    removeLayers();
    if (document.body.classList.contains(RECORDING_CLASS)) {
      document.body.classList.remove(RECORDING_CLASS);
      map.resize();
    }
    if (flight) {
      flight = null;
      lastData = null;
      const view = /** @type {any} */ (window).pwaMapView;
      if (view && inTest) view.endTest({});
      inTest = false;
    }
  }

  // ---- The live flight (SNOW-1549) ----------------------------------------

  /**
   * The XYZ tile holding a point at a zoom.
   *
   * @param {[number, number]} point
   * @param {number} z
   * @returns {{z: number, x: number, y: number}}
   */
  function tileOf(point, z) {
    const n = 2 ** z;
    const lat = Math.max(-85, Math.min(85, point[1])) * Math.PI / 180;
    const x = Math.min(n - 1, Math.max(0, Math.floor(((point[0] + 180) / 360) * n)));
    const y = Math.min(n - 1, Math.max(0, Math.floor(((1 - Math.asinh(Math.tan(lat)) / Math.PI) / 2) * n)));
    return { z, x, y };
  }

  /**
   * The preload's plan: one stop per vector tile the densified line crosses
   * at the follow zoom, in route order, and the vector and elevation tiles
   * the route needs there.
   *
   * @returns {{stops: Array<[number, number]>, tiles: number}}
   */
  function preloadPlan() {
    const zoom = Math.round(flight.options.follow.zoom);
    const core3d = /** @type {any} */ (self).pwaMap3dCore;
    const vector = new Set();
    const dem = new Set();
    /** @type {Array<[number, number]>} */
    const stops = [];
    for (const point of flight.points) {
      const tile = tileOf(point, zoom);
      const key = `${tile.z}/${tile.x}/${tile.y}`;
      if (vector.has(key)) continue;
      vector.add(key);
      stops.push(point);
      const demTiles = core3d && core3d.prefetchDemTiles
        ? core3d.prefetchDemTiles({ lng: point[0], lat: point[1] }, zoom)
        : [];
      for (const d of demTiles) dem.add(`${d.z}/${d.x}/${d.y}`);
    }
    return { stops, tiles: vector.size + dem.size };
  }

  /**
   * Resolve once the map has every tile in, or after the stop's cap or the
   * preload's deadline, whichever comes first.
   *
   * @param {() => boolean} cancelled
   * @param {number} deadline The preload's deadline, as Date.now().
   * @returns {Promise<void>}
   */
  function tilesSettled(cancelled, deadline) {
    return new Promise((resolve) => {
      const until = Math.min(Date.now() + PRELOAD_STOP_CAP_MS, deadline);
      const check = () => {
        if (cancelled() || map.areTilesLoaded() || Date.now() >= until) resolve();
        else setTimeout(check, PRELOAD_POLL_MS);
      };
      check();
    });
  }

  /**
   * Ease the camera to one preload stop and resolve when it gets there.
   *
   * @param {[number, number]} point
   * @returns {Promise<void>}
   */
  function easeToStop(point) {
    return new Promise((resolve) => {
      // An ease the map never finishes (one a gesture took over) still
      // moves the preload on.
      const timer = setTimeout(resolve, PRELOAD_EASE_MS * 4);
      map.once('moveend', () => {
        clearTimeout(timer);
        resolve();
      });
      // essential: MapLibre skips the ease under prefers-reduced-motion
      // otherwise; this is a staff measurement.
      map.easeTo({
        center: point,
        zoom: flight.options.follow.zoom,
        pitch: flight.options.follow.pitch,
        duration: PRELOAD_EASE_MS,
        essential: true,
      });
    });
  }

  /**
   * Warm MapLibre's tile cache along the route before the flight starts.
   *
   * @param {NonNullable<typeof live>} run
   * @returns {Promise<void>}
   */
  async function preloadRoute(run) {
    const started = Date.now();
    const deadline = started + PRELOAD_DEADLINE_MS;
    const plan = preloadPlan();
    run.preloadTiles = plan.tiles;
    const cancelled = () => !run.playing;
    for (const point of plan.stops) {
      if (cancelled()) return;
      if (Date.now() >= deadline) {
        run.preloadTimedOut = true;
        break;
      }
      thawElevation();
      await easeToStop(point);
      await tilesSettled(cancelled, deadline);
    }
    // Tiles still loading at the deadline count as a timeout too.
    if (!run.preloadTimedOut && Date.now() >= deadline && !map.areTilesLoaded()) run.preloadTimedOut = true;
    run.preloadMs = Date.now() - started;
  }

  /** @param {Event} _event A touch on the map. */
  function onTouch(_event) {
    stop({ reason: 'user' });
  }

  /** @param {KeyboardEvent} event */
  function onKey(event) {
    if (event.key === 'Escape') stop({ reason: 'user' });
  }

  /** The events on the map's canvas container that stop a live flight. */
  const STOP_EVENTS = Object.freeze(['mousedown', 'touchstart', 'wheel']);

  function addStopListeners() {
    const container = map.getCanvasContainer();
    for (const type of STOP_EVENTS) container.addEventListener(type, onTouch, { passive: true });
    document.addEventListener('keydown', onKey);
  }

  function removeStopListeners() {
    const container = map.getCanvasContainer();
    for (const type of STOP_EVENTS) container.removeEventListener(type, onTouch);
    document.removeEventListener('keydown', onKey);
  }

  /**
   * One animation frame of a live flight.
   *
   * @param {number} now
   */
  function tick(now) {
    const run = live;
    if (!run || !run.playing) return;
    if (run.lastNow !== null && now > run.lastNow) run.intervals.push(now - run.lastNow);
    run.lastNow = now;
    const t = run.clock.tick(now);
    const f = core.flightFrame(flight, t);
    const end = run.clock.done();
    if (run.frames % LINE_EVERY_N === 0 || end) {
      lastData = frameData(f);
      draw();
    }
    thawElevation();
    map.jumpTo(cameraFor(f));
    run.frames += 1;
    if (f.phase === 'follow') {
      run.followFrames += 1;
      if (!map.areTilesLoaded()) run.followMissing += 1;
    }
    if (end) {
      stop({ reason: 'end' });
      return;
    }
    run.raf = window.requestAnimationFrame(tick);
  }

  /**
   * The live flight's figures: the one playing, or else the last one.
   *
   * medianMs and p95Ms are map_3d_core.frameStats over every
   * animation-frame interval of the flight, in all four phases; popInShare
   * is over the follow-phase frames only, the share drawn while
   * !map.areTilesLoaded().
   *
   * @returns {any}
   */
  function stats() {
    const run = live;
    if (!run) return lastStats;
    const core3d = /** @type {any} */ (self).pwaMap3dCore;
    const timed = core3d && core3d.frameStats ? core3d.frameStats(run.intervals) : null;
    return {
      seconds: run.seconds,
      frames: run.frames,
      medianMs: timed ? timed.medianMs : null,
      p95Ms: timed ? timed.p95Ms : null,
      followFrames: run.followFrames,
      popInShare: run.followFrames ? Math.round((run.followMissing / run.followFrames) * 1000) / 1000 : 0,
      preloaded: run.preloaded,
      preloadTiles: run.preloadTiles,
      preloadMs: run.preloadMs,
      preloadTimedOut: run.preloadTimedOut,
    };
  }

  /**
   * Play the loaded flight in real time.
   *
   * @param {{seconds?: number, preload?: boolean}} [options]
   * @returns {Promise<any>} The flight's stats() once it stops.
   */
  function play(options = {}) {
    if (!flight) throw new Error('No flight loaded');
    if (live) throw new Error('A flight is playing already');
    if (!playCore) throw new Error('pwaMap3dFlightPlayCore is not loaded');
    enterTest();
    const seconds = options.seconds && options.seconds > 0 ? options.seconds : flight.options.seconds;
    return new Promise((resolve) => {
      const run = {
        clock: playCore.createClock({ seconds }),
        raf: 0,
        lastNow: /** @type {?number} */ (null),
        intervals: /** @type {number[]} */ ([]),
        frames: 0,
        followFrames: 0,
        followMissing: 0,
        preloaded: !!options.preload,
        preloadTiles: 0,
        preloadMs: 0,
        preloadTimedOut: false,
        seconds,
        playing: true,
        finish: resolve,
      };
      live = run;
      lastStats = null;
      addStopListeners();
      const start = () => {
        if (live === run && run.playing) run.raf = window.requestAnimationFrame(tick);
      };
      if (options.preload) {
        preloadRoute(run).then(start, (err) => {
          if (live === run) halt('failed', { keepCamera: true }, { error: String(err) });
        });
      }
      else start();
    });
  }

  /**
   * Stop the live flight, leaving the camera where it is.
   *
   * @param {{reason?: string}} [options]
   * @returns {any} The flight's stats(), or null when none was playing.
   */
  function stop(options = {}) {
    return halt(options.reason || 'stop', { keepCamera: true });
  }

  /**
   * End the live flight and the test it runs in, record its line and
   * resolve play()'s promise.
   *
   * @param {string} reason
   * @param {{keepCamera?: boolean}} ending What endTest is told.
   * @param {Record<string, unknown>} [extra] More for the line, such as an error.
   * @returns {any}
   */
  function halt(reason, ending, extra = {}) {
    const run = live;
    if (!run || !run.playing) return null;
    run.playing = false;
    window.cancelAnimationFrame(run.raf);
    removeStopListeners();
    // A preload ease is MapLibre's own animation, not the flight's frame:
    // stop it too, or the camera drifts on after the flight has stopped.
    if (map && typeof map.stop === 'function') map.stop();
    const result = { reason, ...stats(), ...extra };
    live = null;
    lastStats = result;
    if (inTest) {
      inTest = false;
      const view = /** @type {any} */ (window).pwaMapView;
      if (view) view.endTest(ending);
    }
    const log = /** @type {any} */ (window).pwaDebugLog;
    if (log) log.record('map', '3d.flight', result);
    run.finish(result);
    return result;
  }

  /**
   * Play the flight a `?fly=` link names, for the debug log to hold its
   * figures.
   *
   * @param {string} name
   * @param {boolean} preload
   * @returns {Promise<void>}
   */
  async function flyFromLink(name, preload) {
    const key = /** @type {Record<string, string>} */ (LINK_ROUTES)[name];
    if (!key) {
      console.warn(`3D flight: no route called ${name}`);
      return;
    }
    const log = /** @type {any} */ (window).pwaDebugLog;
    if (!log) {
      console.warn('3D flight: not flown, as its figures need the debug log (the debug_log flag)');
      return;
    }
    if (!log.on) {
      log.setEnabled(true);
      log.record('map', '3d.flight.recording', { turnedOn: true, by: 'fly link' });
    }
    const view = /** @type {any} */ (window).pwaMapView;
    const why = view ? view.canTest() : { ok: false, reason: 'no 3D view on this page' };
    if (!why.ok) {
      log.record('map', '3d.flight.refused', { route: name, reason: why.reason });
      return;
    }
    const url = (script && script.dataset[key]) || VERBIER_FALLBACK_URL;
    try {
      const response = await fetch(url, { credentials: 'same-origin' });
      if (!response.ok) throw new Error(`${url} answered ${response.status}`);
      const geojson = await response.json();
      const line = firstLine(geojson);
      // The length sets the duration, and the duration the bearing table,
      // so the line is measured before the flight is built for real.
      const seconds = playCore.secondsFromLength(line ? core.buildFlight(line.coords).length : 0);
      load(geojson, { flight: { seconds } });
      await play({ seconds, preload });
    } catch (err) {
      log.record('map', '3d.flight.failed', { route: name, error: String(err) });
      console.warn('3D flight: could not fly', err);
    }
  }

  map.on('style.load', draw);

  const params = new URLSearchParams(location.search);
  const fly = params.get('fly');
  if (fly) {
    const preload = params.get('preload') === '1';
    const loaded = typeof map.loaded !== 'function' || map.loaded();
    if (loaded) flyFromLink(fly, preload);
    else map.once('load', () => { flyFromLink(fly, preload); });
  }

  window.pwaMap3dFlight = Object.freeze({
    load, frame, unload, play, stop, stats, FRAME_CAP_MS, QUIET_MS, LINE_EVERY_N,
  });
})();
