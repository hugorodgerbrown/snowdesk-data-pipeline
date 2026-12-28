// @ts-check
/*
 * static/js/weather_panel.js — what only the phone's Weather panel does
 * (SNOW-1750). subject_panel_body.js fills it for the map's day.
 *
 * A PLACE OPENS IN PLACE. map_panel_trail.js opens a resort or a village
 * from its link. A dropped pin has no page to link to, so this module opens
 * its sheet, as a tap on the pin does, without moving the map or switching a
 * layer on.
 */
(function weatherPanelInit() {
  'use strict';

  const sheet = document.getElementById('subject-weather-sheet');
  if (!sheet) return;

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
    const pin = /** @type {HTMLElement|null} */ (target.closest('[data-weather-pin]'));
    // After this click has finished, or the sheet it opens would take it
    // for one outside itself and close.
    if (pin) window.setTimeout(() => openPin(pin), 0);
  });
}());
