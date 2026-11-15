// @ts-check
/*
 * static/js/map_basemap_wash.js — the wash that quietens the basemap in
 * Conditions, on /map/ (basemap_wash_core.js holds the rules).
 *
 * Loaded behind the map_modes flag only (public/map.html): without the
 * Conditions / Terrain toggle there is no mode for the wash to mark. It
 * does nothing unless `#map` carries data-map-modes-enabled="true".
 *
 * ENSURED ON EVERY STYLE EVENT. A basemap swap drops every layer, and our
 * own layers are installed later and lazily, so on `style.load` and every
 * `styledata` the wash is added if missing and moved under the lowest of
 * our layers if it is not there (pwaBasemapWashCore.placement). A move
 * fires `styledata` again, which then finds it in place.
 *
 * FOLLOWS THE MODE. Shown in Conditions, hidden in Terrain, on
 * snowdesk:map-mode-changed. It is not a reader's layer: it has no row in
 * the layers menu and stores nothing, so suppression is not in play.
 *
 * A STAFF READER may tune its strength (map_basemap_wash_tuning.js, with
 * `#map[data-basemap-wash-tuning]`); the strength is kept on that device
 * under STORAGE_KEY and read back here. Every other reader gets
 * DEFAULT_STRENGTH, whatever their storage holds.
 */
(function mapBasemapWashInit() {
  'use strict';

  const mapEl = document.getElementById('map');
  const core = self.pwaBasemapWashCore;
  const win = /** @type {any} */ (window);
  const map = win.snowdeskMap;
  if (!mapEl || mapEl.dataset.mapModesEnabled !== 'true' || !core || !map) return;

  /** @type {number} */
  let strength = core.DEFAULT_STRENGTH;
  if (mapEl.dataset.basemapWashTuning !== undefined) {
    try {
      const saved = window.localStorage.getItem(core.STORAGE_KEY);
      if (saved !== null) strength = core.normaliseStrength(saved);
    } catch (_err) {
      // No storage: the default.
    }
  }

  /** @returns {string} The map's mode, from the toggle or the page. */
  const currentMode = () => {
    const mode = window.pwaMapMode;
    if (mode) return mode.get();
    return document.documentElement.dataset.mapMode || 'dated';
  };

  /** @returns {string[]} Layer ids in paint order, lowest first. */
  const paintOrder = () => {
    if (typeof map.getLayersOrder === 'function') return map.getLayersOrder();
    const style = map.getStyle();
    return ((style && style.layers) || []).map((/** @type {any} */ l) => l.id);
  };

  /** Show or hide the wash for the mode. */
  const showForMode = () => {
    if (!map.getLayer(core.LAYER_ID)) return;
    const visibility = core.washedIn(currentMode()) ? 'visible' : 'none';
    if (map.getLayoutProperty(core.LAYER_ID, 'visibility') !== visibility) {
      map.setLayoutProperty(core.LAYER_ID, 'visibility', visibility);
    }
  };

  /** Put the wash on the map, in its place, if it is not already. */
  const ensure = () => {
    // Not map.isStyleLoaded(): that waits on every source's tiles too, so it
    // is false through most style events. A style still parsing throws on
    // the add instead, and the next event tries again.
    try {
      const { beforeId, inPlace } = core.placement(paintOrder());
      if (!map.getSource(core.LAYER_ID)) map.addSource(core.LAYER_ID, core.source());
      if (!map.getLayer(core.LAYER_ID)) {
        map.addLayer(core.layer(strength, core.washedIn(currentMode())), beforeId);
      } else if (!inPlace) {
        map.moveLayer(core.LAYER_ID, beforeId);
      }
    } catch (_err) {
      // The style is not ready yet: retried on the next style event.
    }
  };

  /**
   * Set the strength, as the staff panel does.
   *
   * @param {unknown} value 0..MAX_STRENGTH.
   * @returns {number} The strength in use.
   */
  const tune = (value) => {
    strength = core.normaliseStrength(value);
    if (map.getLayer(core.LAYER_ID)) map.setPaintProperty(core.LAYER_ID, 'fill-opacity', strength);
    return strength;
  };

  map.on('style.load', ensure);
  map.on('styledata', ensure);
  document.addEventListener('snowdesk:map-mode-changed', showForMode);
  ensure();

  window.pwaBasemapWash = Object.freeze({
    ensure,
    tune,
    strength: () => strength,
  });
})();
