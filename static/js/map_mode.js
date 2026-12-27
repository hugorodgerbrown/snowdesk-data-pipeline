/*
 * static/js/map_mode.js — the map's Conditions switch (SNOW-1394,
 * SNOW-1421, SNOW-1586). Conditions on is the `dated` mode in code, off is
 * `terrain`.
 *
 * The map is always the terrain; Conditions lays the day over it. Two
 * controls for one setting, both drawn from one `mode`, so they stay in
 * step:
 *
 *   - THE DATE ROW. #map-conditions-switch, a role="switch" button with no
 *     visible label, right of the day steps and the date (#map-day-prev,
 *     #map-calendar-toggle, #map-day-next stay map_day_nav.js's and
 *     map_calendar.js's). On, the stepper says the day; off, it stays in
 *     place, dimmed by map.css under <html data-map-mode="terrain"> and
 *     made `inert` here, and map.css hides the timeline. `inert` rather
 *     than `disabled`, which map_day_nav.js owns for a step at the end of
 *     its range.
 *   - THE LAYERS MENU. The Conditions group's header row
 *     (`[data-map-conditions-switch]`, a menuitemcheckbox) is the same
 *     switch, and names the day the map shows (`[data-map-conditions-day]`,
 *     copied from #map-date-ribbon on every snowdesk:date-changed). Its
 *     ticks are the layers' own rows, which map_basemap_picker.js drives as
 *     ever; with Conditions off, map.css dims them and they keep their
 *     values.
 *
 * What the setting does is the pure module's (map_mode_core.js); this one
 * applies it:
 *
 *   - SUPPRESSION, NEVER PREFERENCE. It calls the setSuppressed hook of
 *     every layer with SUPPRESSION.MAP_MODE: Conditions' own
 *     (window.pwaBulletinsLayer, pwaWeatherLayer, pwaBulletinTerrain and,
 *     since SNOW-1586, pwaCommunityReportsOverlay) are held while it is
 *     off; the terrain's (pwaTerrainFilter, pwaSkiTours, pwaRestZones) are
 *     never held now, and are only ever released. Never a show() or
 *     hide(), so no stored choice moves. map.js read the boot setting
 *     itself before installing a layer, so the first paint never flashes a
 *     held layer; this module calls the hooks only on a change.
 *   - THE URL AND THIS DEVICE. ?mode=terrain is written with every other
 *     parameter kept, and the setting is stored, so a link and a reload
 *     both reproduce it. A date write keeps it (map_shared.js
 *     writeUrlDateParam).
 *   - THE PAGE. <html data-map-mode> is what map.css reads — the hidden
 *     stepper and timeline, the dimmed ticks — and
 *     snowdesk:map-mode-changed is what map.js and the legend hear. The
 *     switch is the map, not the data (Hugo, 30 Nov 2026): no sheet
 *     changes with it.
 *   - CONDITIONS ON TODAY (SNOW-1422). `toConditionsToday()` switches
 *     Conditions on and moves the map to today, not the day the reader
 *     left. The calendar's Today calls it.
 *
 * WHERE THE PHONE'S BAR BY SUBJECT IS DRAWN (SNOW-1754, phone_tabs_core.js)
 * map.css hides both switches, because Avalanche and Weather carry the
 * day's layers. Conditions is then always on, at boot and when a phone is
 * turned upright, so nothing stays held with no switch to bring it back.
 *
 * The Today panel's sun is a panel, not a map surface, and stays in both.
 *
 * Loaded after map.js, map_season_ribbon.js, map_day_nav.js,
 * map_calendar.js and map_today.js.
 */

(function mapModeInit() {
  'use strict';

  const core = self.pwaMapModeCore;
  const dateRowSwitch = document.getElementById('map-conditions-switch');
  if (!core || !dateRowSwitch) return;

  // The date stepper: shown in both states, inert with Conditions off.
  const stepper = ['map-day-prev', 'map-calendar-toggle', 'map-day-next']
    .map((id) => document.getElementById(id))
    .filter(Boolean);

  const SUPPRESSION = self.pwaLayerVisibilityCore
    ? self.pwaLayerVisibilityCore.SUPPRESSION.MAP_MODE
    : 'map-mode';

  /**
   * Read the stored mode; private mode can throw.
   *
   * @returns {?string}
   */
  const readStored = () => {
    try {
      return localStorage.getItem(core.STORAGE_KEY);
    } catch (_err) {
      return null;
    }
  };

  /**
   * Store the mode; a refused write still applies for this page.
   *
   * @param {string} mode
   * @returns {void}
   */
  const writeStored = (mode) => {
    try {
      localStorage.setItem(core.STORAGE_KEY, mode);
    } catch (_err) {
      // Private mode — the mode still holds until the page goes.
    }
  };

  // SNOW-1754: where the phone's bar by subject is drawn there is no
  // Conditions switch, so Conditions is always on. The write-through below
  // then stores that and takes ?mode= off the URL.
  const phoneTabs = self.pwaPhoneTabsCore;
  let mode = core.readMode(location.search, readStored(), !!phoneTabs?.inGate());

  /** Both Conditions switches: the date row's and the layers menu's. */
  const switches = /** @type {HTMLElement[]} */ ([
    dateRowSwitch,
    ...Array.from(document.querySelectorAll('[data-map-conditions-switch]')),
  ]);
  /** Where the layers menu's Conditions group names the day. */
  const groupDays = /** @type {HTMLElement[]} */ (
    Array.from(document.querySelectorAll('[data-map-conditions-day]'))
  );
  const dateRibbon = document.getElementById('map-date-ribbon');

  /**
   * Every layer with a suppression hook, and the hook. The bulletins' hook
   * holds their grouping outline (`l3`) too, and the ski tours' both of
   * SAC's parts. Read lazily: map.js, ski_tours.js and rest_zones.js
   * publish them, and the last two load after this file. The terrain's
   * three are never held since SNOW-1586; they stay listed so a change
   * releases them whatever an older boot held.
   */
  const HOOKS = Object.freeze([
    ['bulletins', () => window.pwaBulletinsLayer],
    ['weather', () => window.pwaWeatherLayer],
    ['problem_terrain', () => window.pwaBulletinTerrain],
    // SNOW-1586: the field observations are the day's too.
    ['community_reports', () => window.pwaCommunityReportsOverlay],
    // SNOW-1742: and the reader's recordings, which draw on the day.
    ['your_season', () => window.pwaYourSeasonLayer],
    ['terrain_filter', () => window.pwaTerrainFilter],
    ['ski_tours', () => window.pwaSkiTours],
    ['rest_zones', () => window.pwaRestZones],
  ]);

  /**
   * Draw both switches and the stepper's `inert` for the current setting.
   * Touches no layer and no row: the group's ticks fold under
   * <html data-map-mode="terrain"> (map.css).
   *
   * @returns {void}
   */
  const render = () => {
    const on = mode === core.MODES.DATED;
    document.documentElement.dataset.mapMode = mode;
    for (const control of switches) control.setAttribute('aria-checked', on ? 'true' : 'false');
    for (const control of stepper) control.inert = !on;
  };

  /**
   * Name the map's day in the layers menu's Conditions group: the date
   * row's own words (map_season_ribbon.js writes them), so the two never
   * disagree.
   *
   * @returns {void}
   */
  const renderDay = () => {
    const day = dateRibbon && !dateRibbon.hidden ? (dateRibbon.textContent || '').trim() : '';
    for (const el of groupDays) {
      el.textContent = day;
      el.hidden = !day;
    }
  };

  /**
   * Hold the other mode's own layers and release this one's, each through
   * its suppression hook. The holds go first, so the map never draws both
   * modes' layers at once on the way over.
   *
   * @param {string} target The mode now in force.
   * @returns {void}
   */
  const suppressFor = (target) => {
    const held = HOOKS.filter(([key]) => core.isSuppressed(key, target));
    const released = HOOKS.filter(([key]) => !core.isSuppressed(key, target));
    for (const [key, resolve] of held.concat(released)) {
      resolve()?.setSuppressed?.(SUPPRESSION, core.isSuppressed(key, target));
    }
  };

  /**
   * Move the map to today, through the request the "Today" control makes,
   * so the scrubber commits it where every day change is committed. Today
   * is the page's (`#season-scrubber[data-today]`), never the browser's.
   *
   * @returns {void}
   */
  const goToToday = () => {
    const scrubber = document.getElementById('season-scrubber');
    const today = scrubber ? scrubber.dataset.today || '' : '';
    if (!today) return;
    if (new URLSearchParams(location.search).get('d') === today) return;
    document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', {
      detail: { date: today, source: 'today' },
    }));
  };

  /**
   * Change mode: the layers, the control, the URL and this device.
   *
   * @param {string} next
   * @returns {void}
   */
  const setMode = (next) => {
    const target = core.parseMode(next);
    if (target === mode) return;
    mode = target;
    // An open calendar closes on its own: the tap that got here was outside
    // it (map_calendar.js's outside-tap dismiss).
    suppressFor(mode);
    render();
    writeStored(mode);
    history.replaceState(history.state, '', location.pathname + core.withMode(location.search, mode) + location.hash);
    document.dispatchEvent(new CustomEvent('snowdesk:map-mode-changed', { detail: { mode } }));
  };

  /**
   * Flip Conditions, from either switch.
   *
   * @returns {void}
   */
  const flip = () => setMode(core.toggled(mode));

  dateRowSwitch.addEventListener('click', flip);
  for (const control of switches) {
    if (control === dateRowSwitch) continue;
    control.addEventListener('click', (e) => {
      // Inside the layers menu: its outside-tap dismiss must not hear this.
      e.stopPropagation();
      flip();
    });
  }

  // The day the group names follows the map's. map_season_ribbon.js loads
  // first, so its listener has written the ribbon by the time this runs.
  document.addEventListener('snowdesk:date-changed', renderDay);

  /**
   * Switch to Conditions on TODAY, not the day the reader left (Hugo,
   * 4 Nov 2026: what Terrain offers of the day is current conditions).
   * Whatever is open stays open and repaints with the day.
   *
   * @returns {void}
   */
  const toConditionsToday = () => {
    setMode(core.MODES.DATED);
    goToToday();
  };

  // A boot ?mode= is written through to this device, so the next bare
  // visit opens where the link left the reader. And the other way: a bare
  // URL opened in a stored Terrain gets ?mode=terrain written into it, so a
  // link copied from the address bar reproduces what the reader sees.
  writeStored(mode);
  const bootSearch = core.withMode(location.search, mode);
  if (bootSearch !== location.search) {
    history.replaceState(history.state, '', location.pathname + bootSearch + location.hash);
  }
  render();
  renderDay();

  // The bar can appear after boot: a phone turned upright. Release what
  // Conditions off was holding, since its switch has just gone.
  phoneTabs?.onGateChange((inGate) => {
    if (inGate) setMode(core.MODES.DATED);
  });

  window.pwaMapMode = Object.freeze({
    get: () => mode,
    set: setMode,
    isTerrain: () => mode === core.MODES.TERRAIN,
    toConditionsToday,
  });
})();
