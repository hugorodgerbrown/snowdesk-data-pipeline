// @ts-check
/*
 * static/js/resort_page_save.js — the resort page's Save button for a guest
 * (SNOW-1760).
 *
 * An account's button is htmx's (favourites:resort_toggle). A guest's saves
 * are on their device, so the button carries no htmx: this module paints it
 * from `window.pwaSavedPlaces` (device_saves.js, loaded by base.html) and
 * saves or removes through the same call the map's star makes.
 *
 * The words are the page's: the button's own labels, and the note
 * device_saves.js sends in `snowdesk:device-save-note` where there is no map
 * to toast on, shown in `[data-device-save-note]`.
 */
(function resortPageSaveInit() {
  'use strict';

  /** How long the note stays up, in ms: it is two sentences. */
  const NOTE_MS = 10000;

  const button = /** @type {HTMLButtonElement|null} */ (
    document.querySelector('[data-resort-page-save]')
  );
  const saved = window.pwaSavedPlaces;
  if (!button || !saved) return;

  const slug = button.dataset.resortPageSave || '';
  const config = document.getElementById('device-saves-template')?.dataset || {};

  /** @returns {Promise<any>} This resort's row on the device, or undefined. */
  async function heldRow() {
    const rows = await saved.list();
    return rows.find((/** @type {any} */ row) => row.kind === 'resort' && row.ref === slug);
  }

  /**
   * Draw the button saved or not.
   *
   * @param {boolean} on
   * @returns {void}
   */
  function paint(on) {
    if (!button) return;
    const label = (on ? button.dataset.labelSaved : button.dataset.labelSave) || '';
    button.dataset.favourited = String(on);
    button.setAttribute('aria-pressed', String(on));
    button.querySelector('svg')?.setAttribute('fill', on ? 'currentColor' : 'none');
    const word = button.querySelector('[data-save-word]');
    if (word) {
      word.textContent = label;
      return;
    }
    button.setAttribute('aria-label', label);
    button.setAttribute('title', label);
  }

  /** @returns {Promise<void>} */
  async function toggle() {
    if (!button) return;
    const row = await heldRow();
    const url = row ? saved.removeUrl(row.id) : config.resortCreate || '';
    const body = new URLSearchParams({ resort_slug: slug }).toString();
    const about = {
      name: button.dataset.resortName || '',
      lat: parseFloat(button.dataset.resortLat || ''),
      lon: parseFloat(button.dataset.resortLon || ''),
    };
    const response = await saved.request(url, { method: 'POST', body: body }, about);
    if (response.ok) paint(!row);
  }

  button.addEventListener('click', function () {
    button.disabled = true;
    toggle()
      .catch(function () {})
      .finally(function () {
        button.disabled = false;
      });
  });

  document.addEventListener('snowdesk:device-save-note', function (event) {
    const line = /** @type {HTMLElement|null} */ (
      document.querySelector('[data-device-save-note]')
    );
    if (!line) return;
    line.textContent = /** @type {CustomEvent} */ (event).detail?.text || '';
    line.hidden = false;
    setTimeout(function () {
      line.hidden = true;
    }, NOTE_MS);
  });

  heldRow()
    .then((row) => paint(!!row))
    .catch(function () {});
})();
