/*
 * static/js/map_mode_core.js — the map's Conditions overlay, on or off
 * (SNOW-1394, SNOW-1421, SNOW-1586).
 *
 * The map is always the terrain. Conditions is the day laid over it: the
 * bulletins, the problem-terrain sync, the weather and the field
 * observations. Since SNOW-1586 there is one switch for it, not a choice
 * between two maps: Conditions on is the `dated` mode in code, and
 * Conditions off is `terrain`. Off holds Conditions' own layers off the
 * map; everything else (Steep terrain, SAC's ski tours and summits, the
 * wildlife rest zones, the region boundaries, the basemap and the
 * reader's own data) is drawn as its switch says whatever Conditions is
 * set to. Until SNOW-1586 Terrain had layers of its own that Conditions
 * held (SNOW-1421); `ONLY_IN.terrain` is empty now. Neither setting
 * switches anything on (Hugo, 2 Nov 2026).
 *
 * The rule this module exists to keep: SUPPRESSION, NEVER PREFERENCE.
 * Conditions off never rewrites a reader's stored choice. What is drawn is
 * the stored preference AND-ed with "not held", so switching Conditions
 * back on brings each of its layers back exactly as the reader had it.
 *
 * Pure: map.js reads it at boot, before the first paint, so `?mode=terrain`
 * never flashes the Conditions layers; static/js/map_mode.js reads it to
 * draw the switches and write the URL. See
 * docs/decisions/the-map-has-a-dated-mode-and-a-terrain-mode.md.
 *
 * Exports (frozen `self.pwaMapModeCore`):
 *
 *   MODES / STORAGE_KEY / URL_PARAM / ONLY_IN
 *   parseMode(value)
 *   readMode(search, stored, forced)
 *   withMode(search, mode)
 *   withDate(search, dateKey)
 *   modeOf(key)
 *   isSuppressed(key, mode)
 *   suppressedIn(mode)
 *   effective(key, preference, mode)
 *   problemTerrainShown(input)
 *   toggled(mode)
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The two settings of the Conditions switch: Dated is Conditions on, the
   * default and what an unknown value means; Terrain is Conditions off.
   */
  const MODES = Object.freeze({ DATED: 'dated', TERRAIN: 'terrain' });

  /** Where the reader's last mode is kept on this device. */
  const STORAGE_KEY = 'snowdesk.map.mode';

  /** The query parameter a link carries the mode in. */
  const URL_PARAM = 'mode';

  /**
   * The view's parameter and its 3-D value (map_view_core.URL_PARAM and
   * VIEWS.THREE_D), which a date write carries in either mode. Spelt here
   * rather than read from that core: map_shared.js calls withDate from
   * pages that do not load it.
   */
  const VIEW_PARAM = 'view';
  const VIEW_3D = '3d';

  /**
   * The layers each setting has to itself — map.js's `overlayState` keys,
   * plus `l3`, the bulletin grouping outline, which has no row of its own.
   * A key in one list is held off the map in the other setting; a key in
   * neither is drawn as its switch says.
   *
   * Conditions' own are the day: the bulletins, their grouping, the
   * problem-terrain sync, the weather and (SNOW-1586) the field
   * observations, and (SNOW-1742) the reader's recordings, Your recordings,
   * so switching Conditions off hides them too. The region
   * tiers (`l1`, `l2`, `l4`) are not the day's: a region is fixed, and
   * exists beyond the day's bulletin (Hugo, 4 Nov 2026).
   *
   * Terrain (Conditions off) has nothing of its own since SNOW-1586: the
   * map is always the terrain, so Steep terrain, SAC's tours and summits
   * and the rest zones draw with Conditions on too. Kept as an empty list
   * so every function below reads one table.
   */
  const ONLY_IN = Object.freeze({
    [MODES.DATED]: /** @type {ReadonlyArray<string>} */ (Object.freeze([
      'bulletins', 'l3', 'problem_terrain', 'weather', 'community_reports',
      // SNOW-1742: the reader's recordings, which draw on the date row's day.
      'your_season',
    ])),
    [MODES.TERRAIN]: /** @type {ReadonlyArray<string>} */ (Object.freeze([])),
  });

  /**
   * Read one stored or linked value as a mode.
   *
   * @param {unknown} value
   * @returns {string} A member of `MODES`; `dated` for anything unknown.
   */
  function parseMode(value) {
    return value === MODES.TERRAIN ? MODES.TERRAIN : MODES.DATED;
  }

  /**
   * The mode the map opens in. A link's `?mode=` wins, so a shared link
   * reproduces what its sender saw; a bare URL takes this device's last
   * mode.
   *
   * @param {string} search `location.search`, with or without the `?`.
   * @param {?string} stored The raw stored value, or null.
   * @param {boolean} [forced] The page has no Conditions switch to turn the
   *   day back on (the phone's bar by subject, SNOW-1754), so Conditions is
   *   on whatever the link or the device says.
   * @returns {string}
   */
  function readMode(search, stored, forced) {
    if (forced) return MODES.DATED;
    const linked = new URLSearchParams(search || '').get(URL_PARAM);
    return parseMode(linked !== null ? linked : stored);
  }

  /**
   * The query string with the mode written in, every other parameter kept.
   * Dated is the default, so it is spelt by leaving the parameter out.
   *
   * @param {string} search `location.search`.
   * @param {string} mode
   * @returns {string} `''` or `'?…'`.
   */
  function withMode(search, mode) {
    const params = new URLSearchParams(search || '');
    if (parseMode(mode) === MODES.TERRAIN) params.set(URL_PARAM, MODES.TERRAIN);
    else params.delete(URL_PARAM);
    const query = params.toString();
    return query ? '?' + query : '';
  }

  /**
   * The query string a date commit writes: `?d=`, the mode and the view,
   * if any.
   *
   * map_shared.js's `writeUrlDateParam` has always written `?d=` alone; the
   * mode is the one parameter a date write must carry through, because a
   * reader in Terrain who moves the day is still in Terrain. SNOW-1449: and
   * the view with it (`?view=3d`, map_view_core.js), in either mode since
   * SNOW-1452, so a reader in 3-D who moves the day is still in 3-D.
   *
   * @param {string} search `location.search`.
   * @param {string} dateKey `YYYY-MM-DD`.
   * @returns {string}
   */
  function withDate(search, dateKey) {
    const current = new URLSearchParams(search || '');
    const params = new URLSearchParams();
    params.set('d', dateKey);
    if (parseMode(current.get(URL_PARAM)) === MODES.TERRAIN) params.set(URL_PARAM, MODES.TERRAIN);
    if (current.get(VIEW_PARAM) === VIEW_3D) params.set(VIEW_PARAM, VIEW_3D);
    return '?' + params.toString();
  }

  /**
   * The mode an overlay key belongs to, or null for a shared one.
   *
   * @param {string} key
   * @returns {?string} A member of `MODES`, or null.
   */
  function modeOf(key) {
    if (ONLY_IN[MODES.DATED].includes(key)) return MODES.DATED;
    if (ONLY_IN[MODES.TERRAIN].includes(key)) return MODES.TERRAIN;
    return null;
  }

  /**
   * Whether the mode is holding an overlay off the map: the key belongs to
   * the other mode.
   *
   * @param {string} key
   * @param {string} mode
   * @returns {boolean}
   */
  function isSuppressed(key, mode) {
    const own = modeOf(key);
    return own !== null && own !== parseMode(mode);
  }

  /**
   * Every key a mode holds off the map: the other mode's own.
   *
   * @param {string} mode
   * @returns {ReadonlyArray<string>}
   */
  function suppressedIn(mode) {
    return toggled(mode) === MODES.TERRAIN ? ONLY_IN[MODES.TERRAIN] : ONLY_IN[MODES.DATED];
  }

  /**
   * What is drawn: the reader's preference, unless the mode suppresses it.
   * The preference is an input, never an output.
   *
   * @param {string} key
   * @param {unknown} preference Truthy for "the reader has it on".
   * @param {string} mode
   * @returns {boolean}
   */
  function effective(key, preference, mode) {
    return !!preference && !isSuppressed(key, mode);
  }

  /**
   * @typedef {Object} ProblemTerrainInput
   * @property {boolean} available The page carries the layer at all.
   * @property {boolean} problemTerrain The reader's "Highlight problem terrain".
   * @property {boolean} [steepTerrain] The reader's Steep terrain switch,
   *   which no longer decides anything (SNOW-1586).
   * @property {string} mode
   */

  /**
   * Whether the problem-terrain sync is drawn: the page has it, the reader
   * has it on and Conditions is on. Since SNOW-1586 Steep terrain no longer
   * hides it (SNOW-1377's precedence, which applied only off the map_modes
   * flag once SNOW-1421 split the two): problem terrain is the day's subset
   * of steep terrain, drawn above it. `steepTerrain` is still accepted and
   * read by no rule, so a caller passing it needs no change.
   *
   * @param {ProblemTerrainInput} input
   * @returns {boolean}
   */
  function problemTerrainShown(input) {
    return !!input.available && effective('problem_terrain', input.problemTerrain, input.mode);
  }

  /**
   * The other mode.
   *
   * @param {string} mode
   * @returns {string}
   */
  function toggled(mode) {
    return parseMode(mode) === MODES.TERRAIN ? MODES.DATED : MODES.TERRAIN;
  }

  self.pwaMapModeCore = Object.freeze({
    MODES,
    STORAGE_KEY,
    URL_PARAM,
    ONLY_IN,
    parseMode,
    readMode,
    withMode,
    withDate,
    modeOf,
    isSuppressed,
    suppressedIn,
    effective,
    problemTerrainShown,
    toggled,
  });
})();
