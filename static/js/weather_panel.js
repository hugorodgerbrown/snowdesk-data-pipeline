// @ts-check
/*
 * static/js/weather_panel.js — what only the phone's Weather panel does
 * (SNOW-1750). subject_panel_body.js fills it for the map's day.
 *
 *   - THE READER'S REVEAL HOLDS. Across the Alps opens or stays shut by the
 *     server's rule until the reader taps it; their choice then holds over a
 *     change of day, until the panel opens again.
 *   - A PLACE OPENS IN PLACE. map_panel_trail.js opens a resort or a
 *     village from its link. A dropped pin has no page to link to, so this
 *     module opens its sheet, as a tap on the pin does, without moving the
 *     map or switching a layer on.
 */
(function weatherPanelInit() {
  'use strict';

  const sheet = document.getElementById('subject-weather-sheet');
  if (!sheet) return;

  /** @type {boolean|null} Whether the reader has Across the Alps open; null until they say. */
  let alpsOpen = null;

  document.addEventListener('snowdesk:subject-painted', function (event) {
    const detail = /** @type {CustomEvent} */ (event).detail;
    if (detail.opened) alpsOpen = null;
    const alps = /** @type {HTMLDetailsElement|null} */ (
      detail.body.querySelector('[data-weather-alps]')
    );
    if (alps && alpsOpen !== null) alps.open = alpsOpen;
  });

  /**
   * Open a dropped pin's sheet from its row.
   *
   * @param {HTMLElement} row
   * @returns {void}
   */
  function openPin(row) {
    const lat = Number.parseFloat(row.dataset.lat || '');
    const lon = Number.parseFloat(row.dataset.lon || '');
    window.MapSheet?.handOff?.();
    window.pwaPlaceSheet?.open({
      kind: 'favourite',
      id: row.dataset.weatherPin,
      name: row.dataset.pinName || '',
      lngLat: Number.isFinite(lat) && Number.isFinite(lon) ? [lon, lat] : null,
    });
  }

  sheet.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    const summary = target.closest('[data-weather-alps] > summary');
    if (summary) {
      // The click has not toggled it yet.
      alpsOpen = !(/** @type {HTMLDetailsElement} */ (summary.parentElement).open);
      return;
    }
    const pin = /** @type {HTMLElement|null} */ (target.closest('[data-weather-pin]'));
    // After this click has finished, or the sheet it opens would take it
    // for one outside itself and close.
    if (pin) window.setTimeout(() => openPin(pin), 0);
  });
}());
