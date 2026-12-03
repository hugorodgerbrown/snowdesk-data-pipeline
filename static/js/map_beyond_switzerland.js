// @ts-check
/*
 * static/js/map_beyond_switzerland.js — the winter map past the Swiss
 * border, on /map/ (SNOW-1460) and the GPX Explorer (SNOW-1540).
 *
 * Loaded for every reader since SNOW-1615 (public/map.html), after the
 * map bundle and the 3-D view, and after the
 * four files it reads at parse time: swisstopo_extent.js,
 * beyond_switzerland_core.js, osm_clip_core.js and alpine_relief_core.js.
 * contour_core.js is not one of them: only the contour worker imports it,
 * and the protocol's name comes from beyond_switzerland_core.
 * It does nothing unless `#map` carries data-osm-style-url, the
 * OpenStreetMap style the server renders it. What it owns:
 *
 *   - THE PROTOCOLS. `osmclip://`, `alpinerelief://` and `dem-contours://`
 *     (SNOW-1533), registered once per MapLibre namespace (the
 *     map_3d_terrain.registerDemProtocol pattern). Each handler posts
 *     {id, url} to its worker (osm_clip_worker.js, alpine_relief_worker.js,
 *     contour_worker.js) and resolves with the bytes of the matching reply.
 *     Contour tiles go to a pool of two contour workers in turn, each with
 *     its own elevation cache: tracing is the slow part, and one worker
 *     traces serially. With no `data-contour-worker-url` (the kill switch
 *     map_beyond_switzerland_contours is off) `dem-contours://` is not
 *     registered and the plan leaves the contours out. An abort posts {type: 'cancel', id} and
 *     rejects with an AbortError; a worker's error reply, or the worker
 *     failing, rejects. A worker that fails while the app is offline is not
 *     started again until the network is back, so a script the device does
 *     not hold is not asked for on every tile. The workers start on the first tile request, each
 *     sent an `init` with the scripts it imports and the polygons it needs.
 *   - THE SPLICE. On every style.load, and on styledata (MapLibre 4.x does
 *     not always fire style.load after a setStyle; map.js reinstalls its
 *     own layers on styledata for the same reason), the winter style gets
 *     beyond_switzerland_core's plan: the OSM, relief and contour sources
 *     and layers. At boot, after a basemap swap and after the 3-D view's swap.
 *     The plan is idempotent, and a style already holding the OSM source is
 *     skipped before the style is read, so the repeated events cost
 *     nothing. If the style has loaded already when this runs, it splices
 *     at once.
 *   - THE 3-D COVERAGE. With the 3-D view on the page, it is handed the
 *     Alpine ring (window.pwaMapView.setCoverage).
 *   - THE RELIEF'S TUNING. Every reader gets alpine_relief_core's
 *     TUNING_DEFAULTS. `tune(values)` normalises a new one, posts it to the
 *     relief worker as {type: 'tune'} if the worker has started (its init
 *     carries the current one otherwise), and gives the relief source's
 *     tiles a `?v=` of alpine_relief_core.tuningKey so MapLibre fetches
 *     them again; a later splice adds the source with the same key, so a
 *     basemap swap keeps the tuning. Only with data-relief-tuning on `#map`
 *     (a staff reader; map_relief_tuning.js is the panel) is a tuning saved
 *     on this device under TUNING_STORAGE_KEY read back at boot.
 *
 * Publishes `window.pwaBeyondSwitzerland` (splice, tune, tuning,
 * TUNING_STORAGE_KEY) for the tuning panel, the debugger and the tests.
 *
 * And `self.pwaBeyondSwitzerlandAttach(map, el)`, for a page whose map is
 * drawn after this file runs: the GPX Explorer (SNOW-1540) calls it on each
 * map it draws, with the element that carries the same data-* URLs as
 * /map/'s #map. The workers are started once per element, so a second map
 * reuses them.
 */
(function mapBeyondSwitzerlandInit() {
  'use strict';

  const core = self.pwaBeyondSwitzerlandCore;
  const clipCore = self.pwaOsmClipCore;
  const reliefCore = self.pwaAlpineReliefCore;
  const extent = self.pwaSwisstopoExtent;
  const win = /** @type {any} */ (window);
  if (!core || !clipCore || !reliefCore || !extent) return;

  /** Where the staff tuning panel keeps a tuning on this device. */
  const TUNING_STORAGE_KEY = 'snowdesk.map.reliefTuning';

  /**
   * The MapLibre namespaces the protocols are on. Page-wide: a namespace
   * holds one handler per protocol, so the first element's workers answer
   * every map on the page.
   *
   * @type {WeakSet<object>}
   */
  const registered = new WeakSet();

  /**
   * The workers, the protocols' handlers and the relief's tuning for one
   * element's URLs: made once per element, so a page that draws a new map
   * (the explorer, on each upload) reuses the workers it has started and
   * the handlers MapLibre already holds.
   *
   * @param {HTMLElement} el The element carrying the data-* URLs.
   * @returns {{bind: (map: any) => void, api: NonNullable<Window['pwaBeyondSwitzerland']>}}
   */
  function createEngine(el) {
    const data = el.dataset;
    /** @type {any} The map the tuning and `splice()` act on: the last bound. */
    let current = null;


    /** The relief's tuning now; the defaults until a staff reader sets one. */
    let tuning = reliefCore.TUNING_DEFAULTS;
    /** Whether `tuning` was set, so the relief tiles carry its key. */
    let tuned = false;

    /**
     * Whether the app is using the network: pwa_offline.js's effective read
     * (interface up and no Offline mode), else the interface alone.
     *
     * @returns {boolean}
     */
    function isOnline() {
      return win.pwaConnectivity ? win.pwaConnectivity.isOnline() : navigator.onLine !== false;
    }

    /**
     * One worker, started on the first request, answering {id, url} with
     * {id, data} or {id, error}.
     *
     * @param {string} workerUrl
     * @param {() => object} init The `init` message, built when it starts.
     * @returns {{request: (url: string, abortController?: AbortController) => Promise<ArrayBuffer>, post: (message: object) => boolean}}
     */
    function workerChannel(workerUrl, init) {
      /** @type {?Worker} */
      let worker = null;
      let nextId = 1;
      /** @type {Map<number, {resolve: (data: ArrayBuffer) => void, reject: (err: Error) => void}>} */
      const pending = new Map();

      /** @param {MessageEvent} event */
      const onMessage = (event) => {
        const reply = event.data || {};
        const entry = pending.get(reply.id);
        if (!entry) return;
        pending.delete(reply.id);
        if (reply.error) entry.reject(new Error(reply.error));
        else entry.resolve(reply.data);
      };

      /**
       * Whether the worker failed while the app was not using the network.
       * Offline, a worker that failed almost always failed to load its script
       * (the device does not hold it), and starting it again on the next tile
       * asks the service worker for the same missing script, twice per tile
       * batch, for as long as the reader pans. Held until the network is back.
       */
      let failedOffline = false;
      document.addEventListener('snowdesk:connectivity-changed', (event) => {
        if (/** @type {CustomEvent} */ (event).detail?.online) failedOffline = false;
      });

      /** The worker itself failed: every request in flight rejects. */
      const onError = () => {
        const failed = [...pending.values()];
        pending.clear();
        if (worker) worker.terminate();
        worker = null;
        if (!isOnline()) failedOffline = true;
        for (const entry of failed) entry.reject(new Error(`beyond_switzerland: ${workerUrl} failed`));
      };

      /** @returns {?Worker} null while a failed start is held (see `failedOffline`). */
      const ensure = () => {
        if (worker) return worker;
        if (failedOffline) return null;
        worker = new Worker(workerUrl);
        worker.addEventListener('message', onMessage);
        worker.addEventListener('error', onError);
        worker.postMessage(init());
        return worker;
      };

      return {
        /** Post to the worker if it has started; an unstarted one's init carries it. */
        post(message) {
          if (!worker) return false;
          worker.postMessage(message);
          return true;
        },
        request(url, abortController) {
          const signal = abortController ? abortController.signal : null;
          if (signal && signal.aborted) return Promise.reject(new DOMException('Aborted', 'AbortError'));
          const target = ensure();
          if (!target) return Promise.reject(new Error(`beyond_switzerland: ${workerUrl} unavailable offline`));
          const id = nextId;
          nextId += 1;
          return new Promise((resolve, reject) => {
            pending.set(id, { resolve, reject });
            if (signal) {
              signal.addEventListener('abort', () => {
                if (!pending.has(id)) return;
                pending.delete(id);
                target.postMessage({ type: 'cancel', id });
                reject(new DOMException('Aborted', 'AbortError'));
              }, { once: true });
            }
            target.postMessage({ id, url });
          });
        },
      };
    }

    const osm = workerChannel(data.osmClipWorkerUrl || '', () => ({
      type: 'init',
      kitUrl: data.vectorTileKitUrl || '',
      coreUrl: data.osmClipCoreUrl || '',
      styleUrl: data.osmStyleUrl || '',
      extent: extent.EXTENT,
    }));
    const relief = workerChannel(data.alpineReliefWorkerUrl || '', () => ({
      type: 'init',
      coreUrl: data.alpineReliefCoreUrl || '',
      demTileUrl: data.demTileUrl || '',
      relief: extent.DETAILED_RELIEF,
      tuning,
    }));
    /**
     * The contour workers: CONTOUR_WORKERS channels, each started on its first
     * request with its own init (and so its own elevation cache), taken in
     * turn, since one worker traces its tiles one after another.
     */
    const CONTOUR_WORKERS = 2;
    /**
     * SNOW-1533's kill switch: with map_beyond_switzerland_contours off the
     * page names no contour worker, and no contours are planned or fetched.
     */
    const contours = Boolean(data.contourWorkerUrl);
    const contourPool = Array.from({ length: CONTOUR_WORKERS }, () => workerChannel(data.contourWorkerUrl || '', () => ({
      type: 'init',
      kitUrl: data.vectorTileKitUrl || '',
      clipCoreUrl: data.osmClipCoreUrl || '',
      coreUrl: data.contourCoreUrl || '',
      demTileUrl: data.demTileUrl || '',
      extent: extent.EXTENT,
      gate: core.ALPINE_GATE,
    })));
    let nextContour = 0;

    /**
     * The next contour worker, round-robin.
     *
     * @returns {ReturnType<typeof workerChannel>}
     */
    function contourChannel() {
      const channel = contourPool[nextContour];
      nextContour = (nextContour + 1) % contourPool.length;
      return channel;
    }

    /**
     * The relief source's tiles with the current tuning's key.
     *
     * @returns {string[]}
     */
    function reliefTiles() {
      const key = reliefCore.tuningKey(tuning);
      return core.reliefSource().tiles.map((/** @type {string} */ url) => `${url}?v=${key}`);
    }

    /** Point the relief source on the map at the current tuning's tiles. */
    function applyTuning() {
      if (!current) return;
      const source = current.getSource(core.RELIEF_SOURCE_ID);
      if (source && typeof source.setTiles === 'function') source.setTiles(reliefTiles());
    }

    /**
     * Change the relief's tuning: what the worker paints with, and the tiles'
     * key, so MapLibre paints them again.
     *
     * @param {unknown} values Anything normaliseTuning reads.
     * @returns {Readonly<Record<string, number>>} The tuning now in use.
     */
    function tune(values) {
      tuning = reliefCore.normaliseTuning(values);
      tuned = true;
      relief.post({ type: 'tune', tuning });
      applyTuning();
      return tuning;
    }

    /**
     * Register the protocols on a MapLibre namespace, once: the contours'
     * only while the kill switch is on.
     *
     * @param {any} maplibre
     * @returns {boolean} Whether this call registered them.
     */
    function registerProtocols(maplibre) {
      if (!maplibre || typeof maplibre.addProtocol !== 'function' || registered.has(maplibre)) return false;
      registered.add(maplibre);
      maplibre.addProtocol(
        clipCore.PROTOCOL,
        (/** @type {{url: string}} */ params, /** @type {AbortController} */ abortController) =>
          osm.request(params.url, abortController).then((bytes) => ({ data: bytes })),
      );
      maplibre.addProtocol(
        reliefCore.PROTOCOL,
        (/** @type {{url: string}} */ params, /** @type {AbortController} */ abortController) =>
          relief.request(params.url, abortController).then((bytes) => ({ data: bytes })),
      );
      if (contours) maplibre.addProtocol(
        core.CONTOUR_PROTOCOL,
        (/** @type {{url: string}} */ params, /** @type {AbortController} */ abortController) =>
          contourChannel().request(params.url, abortController).then((bytes) => ({ data: bytes })),
      );
      return true;
    }

    /**
     * Add the plan to a map's style, if it is the winter style and not
     * spliced yet.
     *
     * @param {any} map The MapLibre map to splice into.
     * @returns {boolean} Whether anything was added.
     */
    function spliceInto(map) {
      // No isStyleLoaded() guard: in MapLibre 4.x it stays false until every
      // source's tiles and the sprite are in, and once the map goes idle no
      // further styledata is promised, so a guarded splice could never run.
      // map_view_3d's reinstall works the same way: try, and let a style
      // mid-swap throw into the catch; the next style.load splices.
      let style;
      try {
        style = map.getStyle();
      } catch (_err) {
        return false;
      }
      // plan() refuses a style that already has the OSM source, so it is
      // planned as if the source were absent; the adds below skip what exists.
      const sources = Object.assign({}, style && style.sources);
      delete sources[core.OSM_SOURCE_ID];
      const plan = core.plan(Object.assign({}, style, { sources }), { contours });
      if (!plan) return false;
      // A tuned relief keeps its key across a basemap swap.
      const reliefDef = plan.sources[core.RELIEF_SOURCE_ID];
      if (tuned && reliefDef) plan.sources[core.RELIEF_SOURCE_ID] = Object.assign({}, reliefDef, { tiles: reliefTiles() });
      const last = plan.layers.length ? plan.layers[plan.layers.length - 1].layer.id : null;
      // Done once the last planned layer is in, not once the source is: an
      // add that threw partway leaves the source but not the rest.
      if (map.getSource(core.OSM_SOURCE_ID) && (!last || map.getLayer(last))) return false;
      try {
        for (const [id, source] of Object.entries(plan.sources)) {
          if (!map.getSource(id)) map.addSource(id, source);
        }
        for (const { layer, beforeId } of plan.layers) {
          if (map.getLayer(layer.id)) continue;
          map.addLayer(layer, beforeId && map.getLayer(beforeId) ? beforeId : undefined);
        }
      } catch (err) {
        console.warn('[map] SNOW-1460: splice failed; retried on the next style event', err);
        return false;
      }
      return true;
    }

    // A staff reader's saved tuning, before the first splice adds the source.
    if (data.reliefTuning !== undefined) {
      try {
        const saved = window.localStorage.getItem(TUNING_STORAGE_KEY);
        if (saved) {
          tuning = reliefCore.normaliseTuning(JSON.parse(saved));
          tuned = true;
        }
      } catch (_err) {
        // No storage, or junk in it: the defaults.
      }
    }


    return {
      /** Splice this map now and after every style event; tune acts on it. */
      bind(map) {
        current = map;
        registerProtocols(win.maplibregl);
        const splice = () => spliceInto(map);
        map.on('style.load', splice);
        map.on('styledata', splice);
        splice();
      },
      api: Object.freeze({
        splice: () => (current ? spliceInto(current) : false),
        tune,
        tuning: () => tuning,
        TUNING_STORAGE_KEY,
      }),
    };
  }

  /** @type {WeakMap<HTMLElement, ReturnType<typeof createEngine>>} */
  const engines = new WeakMap();

  /**
   * Draw the winter map past the border on a map: the protocols, and the
   * splice on every style.load. Nothing unless `el` carries a
   * data-osm-style-url (SNOW-1615: the page supplies it, with no flag).
   *
   * @param {any} map The MapLibre map.
   * @param {?HTMLElement} el The element carrying the data-* URLs.
   * @returns {?NonNullable<Window['pwaBeyondSwitzerland']>} The splice/tune API, or null without the style URL.
   */
  function attach(map, el) {
    if (!map || !el || !el.dataset.osmStyleUrl) return null;
    let engine = engines.get(el);
    if (!engine) {
      engine = createEngine(el);
      engines.set(el, engine);
    }
    engine.bind(map);
    return engine.api;
  }

  // SNOW-1540: the explorer draws a map per upload, after this has run,
  // and calls attach itself (static/js/explorer.js).
  self.pwaBeyondSwitzerlandAttach = attach;

  // /map/: its one map, booted by the map bundle before this file runs.
  const api = attach(win.snowdeskMap, document.getElementById('map'));
  if (!api) return;

  if (win.pwaMapView && typeof win.pwaMapView.setCoverage === 'function') {
    win.pwaMapView.setCoverage(core.ALPINE_GATE);
  }

  window.pwaBeyondSwitzerland = api;
})();
