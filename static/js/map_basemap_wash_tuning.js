// @ts-check
/*
 * static/js/map_basemap_wash_tuning.js — the staff panel that tunes how much
 * Conditions quietens the basemap, on /map/.
 *
 * Loaded only for a staff reader in the map_modes flag (public/map.html,
 * `basemap_wash_tuning`), after map_basemap_wash.js. It does nothing unless
 * `#map` carries data-basemap-wash-tuning and the panel
 * (public/partials/_map_basemap_wash_tuning_panel.html) is on the page.
 *
 * ASKED FOR by snowdesk:map-basemap-wash-tuning-requested, the "?" menu's
 * "Tune the map" (map_help_menu.js). MapSheet.attach empties the sheet on
 * every close, so each open clones #map-basemap-wash-tuning-template and
 * sets its slider from window.pwaBasemapWash.strength().
 *
 * THE SLIDER APPLIES LIVE: a fill-opacity change is cheap, so every move
 * goes to pwaBasemapWash.tune and is saved on this device under
 * pwaBasemapWashCore.STORAGE_KEY, which map_basemap_wash.js reads back on
 * the next visit. Reset tunes to DEFAULT_STRENGTH and forgets the value.
 * The slider is 0–90 (%) and the wash takes 0..0.9.
 */
(function mapBasemapWashTuningInit() {
  'use strict';

  const mapEl = document.getElementById('map');
  const sheetEl = document.getElementById('map-basemap-wash-tuning-sheet');
  const template = document.getElementById('map-basemap-wash-tuning-template');
  const core = self.pwaBasemapWashCore;
  const win = /** @type {any} */ (window);
  if (!mapEl || mapEl.dataset.basemapWashTuning === undefined) return;
  if (!sheetEl || !(template instanceof HTMLTemplateElement) || !core || !win.MapSheet) return;

  /** @returns {?HTMLInputElement} */
  const input = () => /** @type {?HTMLInputElement} */ (sheetEl.querySelector('[data-basemap-wash-input]'));

  /**
   * Set the slider and its readout to a strength.
   *
   * @param {number} strength 0..MAX_STRENGTH.
   */
  const fill = (strength) => {
    const el = input();
    const readout = sheetEl.querySelector('[data-basemap-wash-readout]');
    const percent = String(Math.round(strength * 100));
    if (el) el.value = percent;
    if (readout instanceof HTMLOutputElement) readout.value = percent;
  };

  /** @returns {number} The wash in use, or the default before it boots. */
  const current = () => (window.pwaBasemapWash ? window.pwaBasemapWash.strength() : core.DEFAULT_STRENGTH);

  /**
   * Hand a strength to the wash and keep it on this device.
   *
   * @param {number} strength
   */
  const apply = (strength) => {
    const owner = window.pwaBasemapWash;
    const used = owner ? owner.tune(strength) : core.normaliseStrength(strength);
    try {
      window.localStorage.setItem(core.STORAGE_KEY, String(used));
    } catch (_err) {
      // No storage: the strength holds for this visit only.
    }
  };

  /** Back to the default, and forget the saved strength. */
  const reset = () => {
    const owner = window.pwaBasemapWash;
    if (owner) owner.tune(core.DEFAULT_STRENGTH);
    try {
      window.localStorage.removeItem(core.STORAGE_KEY);
    } catch (_err) {
      // Nothing saved to forget.
    }
    fill(core.DEFAULT_STRENGTH);
  };

  const sheet = win.MapSheet.attach(sheetEl, {
    // What opens it is not a click outside it.
    triggerSelector: '[data-help-menu="basemap-wash-tuning"]',
  });

  /** Open the panel on a fresh body, showing the strength in use. */
  const open = () => {
    sheetEl.replaceChildren(template.content.cloneNode(true));
    fill(current());
    if (!sheet.isOpen()) sheet.open();
  };

  sheetEl.addEventListener('input', (event) => {
    const target = event.target;
    if (!(target instanceof HTMLInputElement) || !target.matches('[data-basemap-wash-input]')) return;
    const strength = Number(target.value) / 100;
    fill(strength);
    apply(strength);
  });

  sheetEl.addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (target && target.closest('[data-action="basemap-wash-reset"]')) reset();
  });

  document.addEventListener('snowdesk:map-basemap-wash-tuning-requested', open);
})();
