// @ts-check
/*
 * static/js/terrain_panel.js — what only the phone's Terrain panel does
 * (SNOW-1749). phone_tabs.js opens it and drives its two layer switches.
 *
 *   - THREE ROWS SAY WHAT THE FILTER IS SET TO, in the filter sheet's own
 *     words, and each opens that sheet at its setting. Looking changes
 *     nothing: a filter that is off stays off.
 *   - SYNC WITH BULLETIN is a setting of the filter, not a layer, so its
 *     switch is this file's and never turns the tab blue. On, the bulletin
 *     sets the aspects and heights: the rows lock, Slope says the fixed
 *     slope, and the other two show a padlock, since each region has its
 *     own. The reader's settings come back as it goes off.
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
    'slope-synced': '30° and above',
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
    const synced = filter().isSynced();
    toggle.setAttribute('aria-checked', synced ? 'true' : 'false');
    const hint = /** @type {HTMLElement|null} */ (toggle.querySelector('[data-panel-switch-hint]'));
    if (hint) {
      hint.textContent = `· ${dayHint()}`;
      hint.hidden = false;
    }

    /** @type {Record<string, string>} */
    const lines = synced
      ? { slope: STRINGS['slope-synced'] }
      : window.pwaTerrainFilterSheet?.lines(filter().getFilter()) || {};
    sheet.querySelectorAll('[data-panel-setting]').forEach(function (row) {
      const words = lines[row.getAttribute('data-panel-setting') || ''] || '';
      row.setAttribute('aria-disabled', synced ? 'true' : 'false');
      const value = /** @type {HTMLElement|null} */ (row.querySelector('[data-panel-setting-value]'));
      const lock = /** @type {HTMLElement|null} */ (row.querySelector('[data-panel-setting-lock]'));
      if (value) {
        value.textContent = words;
        value.hidden = !words;
      }
      if (lock) lock.hidden = !synced || !!words;
    });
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
    if (target.closest('[data-panel-toggle="terrain-sync"]')) {
      filter().setSynced(!filter().isSynced());
      return;
    }
    const row = target.closest('[data-panel-setting]');
    if (!row || row.getAttribute('aria-disabled') === 'true') return;
    const section = row.getAttribute('data-panel-setting');
    // After this click has finished, or the sheet it opens would take it
    // for one outside itself and close.
    window.setTimeout(function () {
      window.MapSheet?.handOff?.();
      window.pwaTerrainFilterSheet?.open({ section: section });
    }, 0);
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
