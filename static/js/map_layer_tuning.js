// @ts-check
/*
 * static/js/map_layer_tuning.js — the staff panel that tunes the map's
 * overlays up and down, on /map/ ("?" menu → Tune the overlays).
 *
 * Loaded only for a staff reader (public/map.html, `layer_tuning`), after
 * the map bundle and its own core (map_layer_tuning_core.js). It does
 * nothing unless `#map` carries data-layer-tuning and the panel
 * (public/partials/_map_layer_tuning_panel.html) is on the page.
 *
 * THE TUNING HOLDS WHILE THE PANEL IS SHUT. Read back from this device's
 * storage (pwaMapLayerTuningCore.STORAGE_KEY) at boot, it is brought to the
 * map on every `styledata` and `idle`, so a basemap swap, a Bulletin step
 * or a route opened on the rail is tuned again as soon as the map has drawn
 * it. pwaMapLayerTuningCore.reconcile works out the writes and writes only
 * what differs, so a pass that changes nothing costs a few reads.
 *
 * ASKED FOR by snowdesk:map-layer-tuning-requested, the "?" menu's "Tune
 * the overlays" (map_help_menu.js). MapSheet.attach empties the sheet on
 * every close, so each open clones #map-layer-tuning-template and fills it
 * from the tuning in use; an opacity left as drawn starts at the map's own
 * level at the zoom in view. A slider applies at once and is saved
 * SAVE_DEBOUNCE_MS after the last move (a close mid-wait saves at once);
 * Reset puts the map back as drawn and forgets the saved tuning.
 */
(function mapLayerTuningInit() {
  'use strict';

  const mapEl = document.getElementById('map');
  const sheetEl = document.getElementById('map-layer-tuning-sheet');
  const template = document.getElementById('map-layer-tuning-template');
  const core = self.pwaMapLayerTuningCore;
  const win = /** @type {any} */ (window);
  if (!mapEl || mapEl.dataset.layerTuning === undefined) return;
  if (!sheetEl || !(template instanceof HTMLTemplateElement) || !core || !win.MapSheet) return;

  /** Each control's id is this and its field's name (the switch is
   * includes/_switch.html, which takes an id and no other hook). */
  const INPUT_ID_PREFIX = 'map-layer-tuning-';

  /** How long after the last move the tuning is saved on this device. */
  const SAVE_DEBOUNCE_MS = 300;

  /** @type {Map<string, {base: any, applied: any}>} */
  const memory = new Map();

  /** @returns {Record<string, number|boolean|null>} The saved tuning, or the defaults. */
  const load = () => {
    try {
      const raw = window.localStorage.getItem(core.STORAGE_KEY);
      return core.normaliseTuning(raw ? JSON.parse(raw) : null);
    } catch (_err) {
      return core.normaliseTuning(null);
    }
  };

  let tuning = load();
  let saveTimer = 0;

  /** @returns {any} The MapLibre map, once map.js has built it. */
  const liveMap = () => win.snowdeskMap || null;

  /** Lay, move or lift the base map's fade under the lowest tuned overlay. */
  const applyFade = (/** @type {any} */ map, /** @type {string[]} */ order) => {
    const id = core.FADE_LAYER_ID;
    const opacity = core.fadeOpacity(tuning);
    const anchor = core.fadeAnchor(order);
    if (!opacity || !anchor) {
      if (map.getLayer(id)) map.removeLayer(id);
      return;
    }
    if (!map.getLayer(id)) {
      map.addLayer(
        {
          id: id,
          type: 'background',
          paint: { 'background-color': core.FADE_COLOUR, 'background-opacity': opacity },
        },
        anchor,
      );
      return;
    }
    if (order[order.indexOf(anchor) - 1] !== id) map.moveLayer(id, anchor);
    if (map.getPaintProperty(id, 'background-opacity') !== opacity) {
      map.setPaintProperty(id, 'background-opacity', opacity);
    }
  };

  /** True while apply writes, so its own writes are not taken for the map's. */
  let writing = false;

  /** The gate zooms last handed to the zoom control, as JSON. */
  let gatesSent = JSON.stringify(core.gateZooms(core.TUNING_DEFAULTS));

  /**
   * Hand the zoom control's gates the tuned zooms (window.pwaZoomGates.tune,
   * map.js), so its scale, the region tap and the danger fill's drop-out
   * under problem terrain move with the layers. Only on a change.
   */
  const applyGates = () => {
    const gates = core.gateZooms(tuning);
    const sent = JSON.stringify(gates);
    if (sent === gatesSent || !win.pwaZoomGates || typeof win.pwaZoomGates.tune !== 'function') return;
    gatesSent = sent;
    win.pwaZoomGates.tune(gates);
  };

  /** @returns {Array<{id: string, type: string, minzoom?: number, maxzoom?: number}>} The map's layers. */
  const layersOf = (/** @type {any} */ map) => {
    const layers = [];
    for (const id of map.getLayersOrder()) {
      const layer = map.getLayer(id);
      if (layer) layers.push({ id: id, type: layer.type, minzoom: layer.minzoom, maxzoom: layer.maxzoom });
    }
    return layers;
  };

  /** Bring the map to the tuning. */
  const apply = () => {
    const map = liveMap();
    // Not map.isStyleLoaded(): that waits on every source and image too, and
    // a tile that never arrives would hold the tuning off for good.
    if (!map || typeof map.getLayersOrder !== 'function') return;
    try {
      const order = map.getLayersOrder();
      const layers = layersOf(map);
      const writes = core.reconcile(
        layers,
        (/** @type {string} */ id, /** @type {string} */ property) => map.getPaintProperty(id, property),
        tuning,
        memory,
      );
      writing = true;
      try {
        for (const [id, property, value] of writes) map.setPaintProperty(id, property, value);
        for (const [id, min, max] of core.reconcileZoom(layers, tuning, memory)) {
          map.setLayerZoomRange(id, min, max);
        }
      } finally {
        writing = false;
      }
      applyFade(map, order);
      applyGates();
    } catch (err) {
      // A style mid-swap: the next styledata or idle tunes it.
      console.warn('[layer-tuning]', err);
    }
  };

  /** Keep the tuning on this device. */
  const save = () => {
    clearTimeout(saveTimer);
    saveTimer = 0;
    try {
      window.localStorage.setItem(core.STORAGE_KEY, JSON.stringify(tuning));
    } catch (_err) {
      // No storage: the tuning holds for this visit only.
    }
  };

  /** Save a move still waiting on its debounce. */
  const flush = () => {
    if (saveTimer) save();
  };

  /**
   * @param {string} name
   * @returns {?HTMLInputElement}
   */
  const input = (name) => /** @type {?HTMLInputElement} */ (sheetEl.querySelector(`#${INPUT_ID_PREFIX}${name}`));

  /** Write each slider's readout from its value. */
  const showReadouts = () => {
    for (const field of core.FIELDS) {
      if (field.kind === 'switch') continue;
      const el = input(field.name);
      const readout = sheetEl.querySelector(`[data-layer-readout="${field.name}"]`);
      if (!el || !readout) continue;
      const bound = readout.hasAttribute('data-layer-up-to') ? '≤' : '≥';
      // i18n-allow: staff-only tuning panel
      readout.textContent = field.kind === 'zoom' ? `${bound}z${el.value}` : `${el.value} %`;
    }
  };

  /**
   * The level the map draws an opacity left as drawn at, at the zoom in
   * view; 100 when none of its layers is on the map.
   *
   * @param {string} name
   * @returns {number}
   */
  const drawn = (name) => {
    const map = liveMap();
    if (!map || typeof map.getLayersOrder !== 'function') return 100;
    try {
      const zoom = typeof map.getZoom === 'function' ? map.getZoom() : 0;
      const level = core.drawnLevel(
        name,
        layersOf(map),
        (/** @type {string} */ id, /** @type {string} */ property) => map.getPaintProperty(id, property),
        zoom,
        memory,
      );
      return level === null ? 100 : level;
    } catch (_err) {
      return 100;
    }
  };

  /**
   * Set the panel's controls to the tuning in use. An opacity left as drawn
   * shows the map's own level, so a slider starts where the map is.
   *
   * @param {boolean} [drawnOnly] Refresh only the opacities left as drawn.
   */
  const fill = (drawnOnly = false) => {
    for (const field of core.FIELDS) {
      const el = input(field.name);
      if (!el) continue;
      const value = tuning[field.name];
      if (field.kind === 'opacity' && value === null) el.value = String(drawn(field.name));
      else if (drawnOnly) continue;
      else if (field.kind === 'switch') el.checked = value === true;
      else el.value = String(value);
    }
    showReadouts();
  };

  /**
   * The tuning with one control's value read in; the others keep theirs,
   * so an opacity left as drawn stays as drawn.
   *
   * @param {HTMLInputElement} el
   * @returns {Record<string, number|boolean|null>}
   */
  const read = (el) => {
    const name = el.id.slice(INPUT_ID_PREFIX.length);
    return core.normaliseTuning({ ...tuning, [name]: el.type === 'checkbox' ? el.checked : Number(el.value) });
  };

  /** Back to the map as drawn, and forget the saved tuning. */
  const reset = () => {
    clearTimeout(saveTimer);
    saveTimer = 0;
    tuning = core.normaliseTuning(null);
    try {
      window.localStorage.removeItem(core.STORAGE_KEY);
    } catch (_err) {
      // Nothing saved to forget.
    }
    fill();
    apply();
  };

  const sheet = win.MapSheet.attach(sheetEl, {
    // What opens it is not a click outside it.
    triggerSelector: '[data-help-menu="layer-tuning"]',
    onTeardown: flush,
  });

  /** Open the panel on a fresh body, showing the tuning in use. */
  const open = () => {
    sheetEl.replaceChildren(template.content.cloneNode(true));
    fill();
    if (!sheet.isOpen()) sheet.open();
  };

  const onChange = (/** @type {Event} */ event) => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement) || !target.id.startsWith(INPUT_ID_PREFIX)) return;
    tuning = read(target);
    showReadouts();
    apply();
    clearTimeout(saveTimer);
    saveTimer = window.setTimeout(save, SAVE_DEBOUNCE_MS);
  };
  sheetEl.addEventListener('input', onChange);
  sheetEl.addEventListener('change', onChange);

  sheetEl.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (target && target.closest('[data-action="layer-tuning-reset"]')) reset();
  });

  document.addEventListener('snowdesk:map-layer-tuning-requested', open);

  const map = liveMap();
  if (map && typeof map.on === 'function') {
    // Every write the map makes itself re-bases that property, even one that
    // lands on the value this tuning last wrote (pwaMapLayerTuningCore.forget).
    // Wrapped on this instance only, for a staff reader only.
    const ownSetPaint = map.setPaintProperty.bind(map);
    map.setPaintProperty = (/** @type {string} */ id, /** @type {string} */ property, /** @type {any} */ value, /** @type {any} */ options) => {
      if (!writing) core.forget(memory, id, property);
      return ownSetPaint(id, property, value, options);
    };
    const ownZoomRange = map.setLayerZoomRange.bind(map);
    map.setLayerZoomRange = (/** @type {string} */ id, /** @type {number} */ min, /** @type {number} */ max) => {
      if (!writing) core.forget(memory, id, 'minzoom');
      return ownZoomRange(id, min, max);
    };
    const ownAddLayer = map.addLayer.bind(map);
    map.addLayer = (/** @type {any} */ layer, /** @type {any} */ beforeId) => {
      if (layer && typeof layer.id === 'string') core.forget(memory, layer.id);
      return ownAddLayer(layer, beforeId);
    };
    map.on('styledata', apply);
    map.on('idle', () => {
      apply();
      // An opacity left as drawn follows the map's own level as the zoom moves.
      if (sheet.isOpen()) fill(true);
    });
  }
  apply();
})();
