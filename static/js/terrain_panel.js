// @ts-check
/*
 * static/js/terrain_panel.js — what only the phone's Terrain panel does
 * (SNOW-1749). phone_tabs.js opens it, drives its two layer switches and
 * leads on to its Display settings.
 *
 *   - SYNC WITH BULLETIN is a setting of the filter, not a layer, so its
 *     switch is this file's and never turns the tab blue. On, the bulletin
 *     sets the aspects and heights, and Display settings (the filter's
 *     sheet) says so. The reader's settings come back as it goes off.
 *   - THE MAP'S DAY STANDS AFTER ITS NAME, sync on or off: "· Mon 28 Dec".
 *     Where the ground in the middle of the map has no bulletin that day, or
 *     it could not be loaded, those words stand there instead, since a date
 *     alone would claim one. The day is held while the panel is open so that
 *     it can say so.
 *
 * It talks to window.pwaTerrainFilter (map.js), which owns the state, and
 * repaints on its snowdesk:terrain-filter-changed.
 */
(function terrainPanelInit() {
  'use strict';

  const found = document.getElementById('subject-terrain-sheet');
  if (!found) return;
  const sheet = found;

  const STRINGS = self.pwaStrings.read('terrain-panel-strings-template', {
    'bulletin-none': 'no bulletin here',
    'bulletin-failed': 'bulletin not loaded',
  });

  /** The bridge, read when used: map.js publishes it after this runs. */
  const filter = () => window.pwaTerrainFilter;

  /**
   * What stands after Sync with bulletin's name.
   *
   * @returns {string}
   */
  function dayHint() {
    const { date, status, here } = filter().syncState();
    if (status === 'failed' || !date) return STRINGS['bulletin-failed'];
    if (here === false) return STRINGS['bulletin-none'];
    return formatDateWeekday(date, readTodayDateParam());
  }

  /**
   * Show the filter as it stands.
   *
   * @returns {void}
   */
  function paint() {
    const toggle = sheet.querySelector('[data-panel-toggle="terrain-sync"]');
    if (!toggle || !filter()) return;
    toggle.setAttribute('aria-checked', filter().isSynced() ? 'true' : 'false');
    const hint = /** @type {HTMLElement|null} */ (toggle.querySelector('[data-panel-switch-hint]'));
    if (hint) {
      hint.textContent = `· ${dayHint()}`;
      hint.hidden = false;
    }
  }

  /** Hold the map's day for the row to name, while the panel is open. */
  function follow() {
    if (sheet.hidden) return;
    filter()?.watchDay(true);
    paint();
  }

  sheet.addEventListener('click', function (event) {
    const target = event.target instanceof Element ? event.target : null;
    if (!target || !filter()) return;
    if (!target.closest('[data-panel-toggle="terrain-sync"]')) return;
    filter().setSynced(!filter().isSynced());
  });

  document.addEventListener('snowdesk:subject-open', function (event) {
    if (/** @type {CustomEvent} */ (event).detail.tab !== 'terrain') return;
    if (filter()) follow();
    // Opened by the page's address (?tab=terrain), before map.js has run.
    else document.addEventListener('DOMContentLoaded', follow, { once: true });
  });

  document.addEventListener('snowdesk:terrain-filter-changed', paint);

  // However it closes.
  if (typeof MutationObserver === 'function') {
    new MutationObserver(function () {
      if (sheet.hidden) filter()?.watchDay(false);
    }).observe(sheet, { attributes: true, attributeFilter: ['hidden'] });
  }
}());
