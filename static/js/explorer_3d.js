// @ts-check
/*
 * static/js/explorer_3d.js — the GPX Explorer's 3D view (SNOW-1543).
 *
 * The explorer's map (static/js/explorer.js) tilts into relief from the
 * 3D | 2D switch it shares with /map/ (public/partials/_map_view_toggle.html),
 * for every visitor, with no flag. It behaves as /map/'s 3D view does
 * (static/js/map_view_3d.js) and reuses the same shared cores, unchanged:
 * map_view_core.js for the rules that need no map (the zoom floor, why 3D
 * is unavailable, the device gate), map_3d_core.js for the specs, the pitch
 * and pixel-ratio ceilings and the frame watch, and map_3d_terrain.js for
 * the elevation protocol and the idempotent install. See
 * docs/decisions/a-3d-map-is-maplibre-terrain.md.
 *
 * What differs from /map/:
 *   - NO STYLE SWAP. The relief goes on whatever basemap the explorer drew;
 *     nothing here calls setStyle. A styledata (the beyond-Switzerland
 *     splice, or MapLibre's own) puts back whatever of the relief it wiped.
 *   - THE ROUTE STAYS ON TOP. installTerrain puts the sunlight under the
 *     style's first label; on a basemap with no labels that could be one of
 *     the route's own symbol layers, so after every install the sunlight is
 *     moved under the first `explorer-route*` layer if it is above it. The
 *     legs' paint is never touched.
 *   - THE COVERAGE is the map's own maxBounds, so inside the explorer 3D is
 *     never refused for where the map is.
 *   - ONLINE ALWAYS. The explorer has no downloaded areas and no offline
 *     mode; a page with no connection has no map to tilt.
 *   - ITS OWN TOAST. Lines go to the toast the result renders
 *     (includes/_toast.html, #explorer-3d-toast), never to /map/'s MapSheet,
 *     and nothing here reads window.snowdeskMapState.
 *
 * What is the same: a tap on the switch, or a visitor's own tilt (it
 * carries an originalEvent; an ease does not), enters 3D at the opening
 * pitch with the pitch ceiling opened, the zoom floored at z9 and the pixel
 * ratio capped; leaving lays it flat, puts the floor and the ratio back and
 * keeps the bearing. Below z9 the switch is aria-disabled and a tap says
 * "Zoom in to see 3D". At the floor in 3D a zoom-out says where 3D stops,
 * once per attempt. A device kept out by the gate, or a lost WebGL context
 * until it is restored, disables the switch with a line; frames over budget
 * ask "3D is running slowly here" with Switch to 2D and Keep 3D.
 *
 * Publishes `self.pwaExplorer3d.attach(map, options)`, which returns the
 * detach explorer.js pushes onto its teardown: every map and DOM listener
 * goes, the frame loop and the toast's timer stop.
 */
(function () {
  'use strict';

  const EASE_MS = 600;
  /** Zoom-out input closer together than this is one attempt. */
  const ATTEMPT_GAP_MS = 700;
  /** How long a line stays on the toast, as /map/'s MapSheet toast. */
  const TOAST_TIMEOUT_MS = 6000;
  /** The explorer's route layers' prefix (explorer_core.ROUTE_PREFIX). */
  const DEFAULT_ROUTE_PREFIX = 'explorer-route';

  /**
   * @typedef {Object} AttachOptions
   * @property {HTMLElement} toggle The `#map-view-toggle` switch.
   * @property {HTMLElement|null} [toast] The toast the lines go to.
   * @property {Record<string, string>} [strings] The lines, translated;
   *   read from `explorer-3d-strings-template` when absent.
   * @property {string} [demTileUrl] The elevation tiles' template; the
   *   switch's `data-dem-tile-url` when absent.
   * @property {any} [maplibre] The `maplibregl` namespace.
   * @property {string} [routePrefix] The route layers' id prefix.
   * @property {boolean} [resume3d] Open in 3D once the style has loaded,
   *   without the tilt-in: the staff "Smallest leg" control redraws the
   *   same file and keeps the view it had.
   */

  /**
   * Read the lines from the page's strings template
   * (templates/explorer/_strings.html), English as the fallback.
   *
   * @returns {Record<string, string>}
   */
  function readStrings() {
    return self.pwaStrings.read('explorer-3d-strings-template', {
      'why-zoom': 'Zoom in to see 3D',
      'why-device': '3D is not available on this device',
      'why-slow': '3D is too slow on this device',
      'why-webgl': '3D comes back once the map\'s graphics have reset',
      'left-webgl': 'The map\'s graphics reset, so it is flat again.',
      'left-slow': 'Back in 2D: 3D is too slow on this device.',
      'zoom-floor': '3D stops here. Switch to 2D to zoom out.',
      'slow-prompt': '3D is running slowly here',
      'switch-2d': 'Switch to 2D',
      'keep-3d': 'Keep 3D',
    });
  }

  /**
   * Bind the 3D | 2D switch to one map.
   *
   * @param {any} map A MapLibre map.
   * @param {AttachOptions} options
   * @returns {() => void} The detach.
   */
  function attach(map, options) {
    const viewCore = self.pwaMapViewCore;
    const core = self.pwaMap3dCore;
    const terrain = self.pwaMap3dTerrain;
    const toggle = options && options.toggle;
    if (!map || !toggle || !viewCore || !core || !terrain) return () => {};

    const { FLAT, THREE_D } = viewCore.VIEWS;
    const STRINGS = options.strings || readStrings();
    const toast = options.toast || null;
    const toastBody = toast ? toast.querySelector('[data-toast-body]') : null;
    const demTileUrl = options.demTileUrl || toggle.dataset.demTileUrl || '';
    const maplibre = options.maplibre || /** @type {any} */ (self).maplibregl;
    const routePrefix = options.routePrefix || DEFAULT_ROUTE_PREFIX;
    const root = document.documentElement;

    /** @type {Array<() => void>} What the detach undoes. */
    const undo = [];
    /**
     * @param {string} type
     * @param {(event?: any) => void} fn
     */
    const onMap = (type, fn) => {
      map.on(type, fn);
      undo.push(() => map.off(type, fn));
    };
    /**
     * @param {EventTarget} target
     * @param {string} type
     * @param {(event: any) => void} fn
     * @param {AddEventListenerOptions} [opts]
     */
    const onTarget = (target, type, fn, opts) => {
      target.addEventListener(type, fn, opts);
      undo.push(() => target.removeEventListener(type, fn, opts));
    };

    /** @type {string} */
    let view = FLAT;
    let moving = false;
    /** @type {?number} */
    let savedMinZoom = null;
    /** @type {?number} */
    let savedPixelRatio = null;
    /** The ratio held back while the WebGL context is lost (map_view_3d.js). */
    /** @type {?number} */
    let pendingPixelRatio = null;
    let lastZoomOutAt = -Infinity;
    /** The visitor chose Switch to 2D on the slow prompt: no 3D this visit. */
    let tooSlow = false;
    /** The slow prompt was asked: the watch times nothing more this visit. */
    let silenced = false;
    let contextLost = false;
    /** @type {?HTMLElement} */
    let slowPrompt = null;
    /** @type {?ReturnType<typeof setTimeout>} */
    let toastTimer = null;

    // ---- The toast ---------------------------------------------------------

    const hideToast = () => {
      if (toastTimer !== null) clearTimeout(toastTimer);
      toastTimer = null;
      if (toast) toast.classList.add('hidden');
    };

    /**
     * Show one line on the toast. Another line taking the slow prompt's
     * place leaves the watch silenced, as on /map/.
     *
     * @param {string} text
     * @param {boolean} [sticky] No timer: a line that asks something.
     */
    const say = (text, sticky = false) => {
      if (!toast || !toastBody || !text) return;
      if (slowPrompt) {
        slowPrompt.remove();
        slowPrompt = null;
      }
      toastBody.textContent = text;
      if (toastTimer !== null) clearTimeout(toastTimer);
      toastTimer = null;
      toast.classList.remove('hidden');
      if (!sticky) toastTimer = setTimeout(hideToast, TOAST_TIMEOUT_MS);
    };

    /** Take the prompt away, if it is still on the toast. */
    const hideSlowPrompt = () => {
      const group = slowPrompt;
      slowPrompt = null;
      if (!group || !group.isConnected) return;
      hideToast();
      group.remove();
    };

    /**
     * A text button for the line the toast is showing.
     *
     * @param {string} label
     * @param {string} hook The data attribute that names it.
     * @param {() => void} onClick
     * @returns {HTMLButtonElement}
     */
    const toastAction = (label, hook, onClick) => {
      const action = document.createElement('button');
      action.type = 'button';
      action.className = 'ml-2 font-semibold underline underline-offset-2';
      action.setAttribute(hook, '');
      action.textContent = label;
      action.addEventListener('click', onClick);
      return action;
    };

    // The toast's own ×: overlays.js is not on the explorer's page.
    const dismiss = toast ? toast.querySelector('[data-action="dismiss"]') : null;
    if (dismiss) {
      onTarget(dismiss, 'click', () => {
        hideSlowPrompt();
        hideToast();
      });
    }

    // ---- What the map knows ------------------------------------------------

    /**
     * The coverage: the map's own maxBounds as `[west, south, east, north]`,
     * or null for none.
     *
     * @returns {?Array<number>}
     */
    const coverage = () => {
      const bounds = typeof map.getMaxBounds === 'function' ? map.getMaxBounds() : null;
      if (!bounds) return null;
      return [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()];
    };

    /** @returns {boolean} Whether WebGL can be read from the map's canvas. */
    const canvasHasWebgl = () => {
      try {
        const canvas = map.getCanvas();
        return !!(canvas && (canvas.getContext('webgl2') || canvas.getContext('webgl')));
      } catch (_err) {
        return false;
      }
    };
    // Only Chromium reports deviceMemory, so Android here means Android Chrome.
    const gated = viewCore.deviceGate({
      webgl: canvasHasWebgl(),
      deviceMemory: /** @type {any} */ (navigator).deviceMemory,
      android: /Android/i.test(navigator.userAgent || ''),
    });

    /** @returns {{enabled: boolean, reason: ?string}} */
    const available = () => viewCore.availability({
      online: true,
      zoom: map.getZoom(),
      gated: gated !== null,
      tooSlow,
      contextLost,
      centre: map.getCenter(),
      bounds: coverage(),
    });

    /** @type {Record<string, string>} */
    const WHY = {
      zoom: STRINGS['why-zoom'],
      device: STRINGS['why-device'],
      slow: STRINGS['why-slow'],
      webgl: STRINGS['why-webgl'],
    };

    /** @type {Record<string, string>} */
    const LEFT = {
      webgl: STRINGS['left-webgl'],
      slow: STRINGS['left-slow'],
    };

    // ---- The relief --------------------------------------------------------

    /**
     * Keep the sunlight under every route layer: installTerrain puts it
     * under the first label, which on an unlabelled basemap is the route's.
     */
    const keepRouteOnTop = () => {
      const style = map.getStyle();
      const layers = (style && style.layers) || [];
      const sunAt = layers.findIndex((/** @type {any} */ l) => l.id === terrain.SUNLIGHT_LAYER);
      if (sunAt === -1) return;
      const routeAt = layers.findIndex((/** @type {any} */ l) => String(l.id).startsWith(routePrefix));
      if (routeAt !== -1 && routeAt < sunAt) map.moveLayer(terrain.SUNLIGHT_LAYER, layers[routeAt].id);
    };

    /** Put the relief on; a style still loading is retried on its styledata. */
    const installNow = () => {
      try {
        terrain.installTerrain(map);
        keepRouteOnTop();
      } catch (_err) {
        // The style is not done loading; styledata comes again when it is.
      }
    };

    const reinstall = () => {
      if (view !== THREE_D) return;
      if (map.getSource(core.DEM_SOURCE_ID) && terrain.hasTerrain(map)) {
        // The route may have been drawn since the relief went on.
        try { keepRouteOnTop(); } catch (_err) { /* the style is loading */ }
        return;
      }
      installNow();
    };
    onMap('styledata', reinstall);
    onMap('style.load', reinstall);

    const removeNow = () => {
      try {
        terrain.removeTerrain(map);
      } catch (_err) {
        // Nothing of it survived; there is nothing to take away.
      }
    };

    // ---- The switch --------------------------------------------------------

    /** @returns {number} The pitch ceiling for where the map is now. */
    const pitchCeiling = () => {
      if (view === THREE_D) return core.MAX_PITCH;
      return available().enabled ? core.MAX_PITCH : 0;
    };

    /** The switch's face and state, and the pitch ceiling. */
    const sync = () => {
      const pressed = view === THREE_D;
      toggle.setAttribute('aria-pressed', pressed ? 'true' : 'false');
      if (!pressed && !available().enabled) toggle.setAttribute('aria-disabled', 'true');
      else toggle.removeAttribute('aria-disabled');
      const ceiling = pitchCeiling();
      if (map.getMaxPitch() !== ceiling) map.setMaxPitch(ceiling);
    };

    // ---- The frame watch ---------------------------------------------------

    const watch = core.createFrameWatch({});
    /** A move has ended since the last tilt in, so moves are timed now. */
    let timingArmed = false;
    /** @type {?number} */
    let frameRequest = null;
    /** @type {?number} */
    let lastFrameAt = null;
    let firstDropped = false;
    let lastFrameLoading = false;

    /** @returns {boolean} Whether a move now is one the watch times. */
    const timing = () => view === THREE_D && timingArmed && !silenced && !document.hidden;

    /** @returns {boolean} Whether the map is still fetching or draping tiles. */
    const tilesLoading = () => typeof map.areTilesLoaded === 'function' && !map.areTilesLoaded();

    const stopFrames = () => {
      if (frameRequest !== null) window.cancelAnimationFrame(frameRequest);
      frameRequest = null;
      lastFrameAt = null;
      firstDropped = false;
      lastFrameLoading = false;
    };

    /** @param {number} at The frame's timestamp. */
    const onFrame = (at) => {
      frameRequest = null;
      if (!timing() || !moving) {
        stopFrames();
        return;
      }
      const loading = tilesLoading();
      if (lastFrameAt !== null) {
        // The first interval of a run carries the gesture's own start-up.
        // An interval either end of which saw tiles loading is skipped.
        if (!firstDropped) firstDropped = true;
        else if (watch.push(at - lastFrameAt, loading || lastFrameLoading)) {
          silenced = true;
          stopFrames();
          askSlow();
          return;
        }
      }
      lastFrameAt = at;
      lastFrameLoading = loading;
      frameRequest = window.requestAnimationFrame(onFrame);
    };

    const startFrames = () => {
      if (frameRequest !== null || !timing()) return;
      lastFrameAt = null;
      firstDropped = false;
      frameRequest = window.requestAnimationFrame(onFrame);
    };

    // ---- Entering and leaving ----------------------------------------------

    /** Tilt the relief in, with the ceiling open. Its ease is not timed. */
    const tiltIn = () => {
      timingArmed = false;
      map.setMaxPitch(core.MAX_PITCH);
      // freezeElevation: the terrain may arrive mid-ease (map_view_3d.js).
      map.easeTo({ pitch: core.OPENING_CAMERA.pitch, duration: EASE_MS, freezeElevation: true });
    };

    /** Draw 3D at the ratio this canvas's size calls for (SNOW-1464). */
    const fitPixelRatio = () => {
      const container = map.getContainer();
      const ratio = core.pixelRatioFor(window.devicePixelRatio || 1, container.clientWidth, container.clientHeight);
      if (ratio !== map.getPixelRatio()) map.setPixelRatio(ratio);
    };

    /**
     * Enter 3D, if it is available; if not, say why.
     *
     * @param {{gesture?: boolean}} [opts]
     * @returns {boolean} Whether the map is in 3D now.
     */
    const enter = (opts = {}) => {
      if (view === THREE_D) return true;
      const why = available();
      if (!why.enabled) {
        if (why.reason) say(WHY[why.reason] || '');
        return false;
      }
      terrain.registerDemProtocol(maplibre, demTileUrl);
      view = THREE_D;
      timingArmed = false;
      savedMinZoom = map.getMinZoom();
      map.setMinZoom(viewCore.MIN_ZOOM);
      if (typeof map.setPixelRatio === 'function') {
        savedPixelRatio = map.getPixelRatio();
        fitPixelRatio();
      }
      installNow();
      if (opts.gesture) map.setMaxPitch(core.MAX_PITCH);
      else tiltIn();
      root.dataset.mapView = THREE_D;
      sync();
      return true;
    };

    /**
     * Leave 3D: flat, the floor and the ratio put back, the bearing kept.
     *
     * @param {{reason?: string}} [opts]
     */
    const exit = (opts = {}) => {
      if (view !== THREE_D) return;
      view = FLAT;
      hideSlowPrompt();
      stopFrames();
      watch.reset();
      timingArmed = false;
      removeNow();
      map.setMinZoom(savedMinZoom === null ? 0 : savedMinZoom);
      if (savedPixelRatio !== null && typeof map.setPixelRatio === 'function') {
        if (contextLost) pendingPixelRatio = savedPixelRatio;
        else map.setPixelRatio(savedPixelRatio);
      }
      savedPixelRatio = null;
      map.jumpTo({ pitch: 0 });
      root.dataset.mapView = FLAT;
      sync();
      if (opts.reason && LEFT[opts.reason]) say(LEFT[opts.reason]);
    };

    /** Ask whether to keep 3D (SNOW-1463): the line and its two buttons. */
    function askSlow() {
      say(STRINGS['slow-prompt'], true);
      if (!toastBody) return;
      const group = document.createElement('span');
      group.setAttribute('data-map-3d-slow-prompt', '');
      group.className = 'whitespace-nowrap';
      group.append(
        toastAction(STRINGS['switch-2d'], 'data-map-3d-switch-2d', () => {
          hideSlowPrompt();
          tooSlow = true;
          exit({ reason: viewCore.REASONS.SLOW });
        }),
        toastAction(STRINGS['keep-3d'], 'data-map-3d-keep', hideSlowPrompt),
      );
      toastBody.append(' ', group);
      slowPrompt = group;
    }

    // ---- What moves the view -----------------------------------------------

    onTarget(toggle, 'click', (/** @type {Event} */ e) => {
      // A tap on the face already raised changes nothing; a tap on the
      // other one, or Enter / Space on the switch, toggles.
      const face = e.target instanceof Element ? e.target.closest('[data-view-face]') : null;
      if (face && /** @type {HTMLElement} */ (face).dataset.viewFace === view) return;
      if (view === THREE_D) exit();
      else enter();
    });

    // The elevation tiles 3D asks for first, warmed when the visitor reaches
    // for the switch.
    const prefetch = terrain.createPrefetcher(demTileUrl);
    for (const type of ['pointerenter', 'focus', 'touchstart']) {
      onTarget(toggle, type, () => {
        if (view === FLAT && available().enabled) prefetch(map.getCenter(), map.getZoom());
      }, { passive: true });
    }

    // A visitor's own tilt enters 3D. An ease carries no originalEvent.
    onMap('pitch', (/** @type {any} */ e) => {
      if (view !== FLAT || !e || !e.originalEvent) return;
      if (map.getPitch() > 0) enter({ gesture: true });
    });

    onMap('movestart', () => {
      moving = true;
      startFrames();
    });

    onMap('moveend', () => {
      moving = false;
      stopFrames();
      // The first move to end after a tilt in is that ease; the next is timed.
      if (view === THREE_D) timingArmed = true;
      sync();
    });

    // A hidden tab draws nothing, and its gap is not a slow frame.
    onTarget(document, 'visibilitychange', () => {
      if (document.hidden) stopFrames();
    });

    // A rotated tablet or a resized window can cross the large-canvas line.
    onMap('resize', () => {
      if (view !== THREE_D || contextLost || typeof map.setPixelRatio !== 'function') return;
      fitPixelRatio();
    });

    // ---- WebGL lost and restored -------------------------------------------

    onMap('webglcontextlost', () => {
      contextLost = true;
      if (view === THREE_D) exit({ reason: viewCore.REASONS.WEBGL });
      else sync();
    });

    onMap('webglcontextrestored', () => {
      contextLost = false;
      if (view === THREE_D) exit();
      if (map.getPitch() > 0) map.jumpTo({ pitch: 0 });
      if (pendingPixelRatio !== null && typeof map.setPixelRatio === 'function') map.setPixelRatio(pendingPixelRatio);
      pendingPixelRatio = null;
      sync();
    });

    // ---- The zoom floor ----------------------------------------------------

    /** One zoom-out input; the first of an attempt says where 3D stops. */
    const zoomOutAtFloor = () => {
      if (view !== THREE_D) return;
      if (map.getZoom() > viewCore.MIN_ZOOM + 0.01) return;
      const now = Date.now();
      const fresh = now - lastZoomOutAt > ATTEMPT_GAP_MS;
      lastZoomOutAt = now;
      if (fresh) say(STRINGS['zoom-floor']);
    };

    const container = map.getContainer();
    onTarget(container, 'wheel', (/** @type {WheelEvent} */ e) => {
      if (e.deltaY > 0) zoomOutAtFloor();
    }, { passive: true });
    onTarget(container, 'keydown', (/** @type {KeyboardEvent} */ e) => {
      if (e.key === '-' || e.key === '_') zoomOutAtFloor();
    });
    /** The two fingers' last spread, while a pinch is on. */
    let spread = 0;
    /** @param {TouchEvent} e */
    const pinchSpread = (e) => {
      const [a, b] = [e.touches[0], e.touches[1]];
      return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
    };
    onTarget(container, 'touchstart', (/** @type {TouchEvent} */ e) => {
      spread = e.touches.length === 2 ? pinchSpread(e) : 0;
    }, { passive: true });
    onTarget(container, 'touchmove', (/** @type {TouchEvent} */ e) => {
      if (e.touches.length !== 2 || !spread) return;
      const now = pinchSpread(e);
      if (now < spread - 8) zoomOutAtFloor();
      spread = now;
    }, { passive: true });

    // ---- Boot ----------------------------------------------------------------

    // The switch shows once the view is set (map_view_controls.css).
    root.dataset.mapView = FLAT;
    sync();
    // Once, on the first style: the relief needs a style to go on.
    if (options.resume3d) map.once('style.load', () => enter({ gesture: true }));

    return () => {
      for (const fn of undo.splice(0)) fn();
      stopFrames();
      if (slowPrompt) slowPrompt.remove();
      slowPrompt = null;
      hideToast();
      delete root.dataset.mapView;
    };
  }

  self.pwaExplorer3d = Object.freeze({ attach });
})();
