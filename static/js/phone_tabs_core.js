// @ts-check
/*
 * static/js/phone_tabs_core.js — the phone's bar by subject: where it is
 * drawn, and what its tabs mean (SNOW-1754).
 *
 * THE GATE IS HERE AND NOWHERE ELSE IN JS. The bar is drawn when three
 * things hold: the page was rendered with the phone_tabs flag on
 * (<html data-phone-tabs>); this reader gets a bar (<html data-app-bar>,
 * "installed" or "browser", set in base.html's head before first paint);
 * and the screen matches GATE. The stylesheets spell the same attribute and
 * query (src/css/main.css, static/css/map.css);
 * tests/public/test_app_tabbar.py holds them together (SNOW-1768).
 *
 * Pure but for reading the page and the screen: no listener is added until
 * a caller asks for one. Loads before map.js, which reads the gate before
 * it installs a layer.
 *
 * Exports (frozen `self.pwaPhoneTabsCore`):
 *
 *   GATE / TABS
 *   isTab(value)
 *   enabled()          the page carries the flag
 *   inGate()           the bar is drawn now
 *   installed()        this is the installed app, not a browser
 *   onGateChange(fn)   fn(inGate) whenever that changes
 *   sourceSelector(key) the Layers row behind one panel switch
 *   hintFor(key)       that layer's "zoom in" hint, wherever it stands
 *   askedTab(search)   the tab `?tab=` names, or null
 */
(function phoneTabsCoreInit() {
  'use strict';

  const GATE = '(max-width: 639.98px)';
  const BAR_ATTR = 'data-app-bar';

  /** @typedef {'avalanche'|'weather'|'terrain'|'routes'|'saved'} PhoneTab */

  /** The bar's tabs, in the order they stand. */
  const TABS = Object.freeze(/** @type {PhoneTab[]} */ ([
    'avalanche', 'weather', 'terrain', 'routes', 'saved',
  ]));

  const TAB_PARAM = 'tab';

  /**
   * The layer whose switch is a master over several rows, so has no
   * `data-overlay-key` of its own (map_basemap_picker.js).
   *
   * @type {Readonly<Record<string, string>>}
   */
  const MASTERS = Object.freeze({
    danger: 'bulletins',
  });

  /**
   * The zoom gate of a layer whose own Layers row does not say it. SAC's
   * routes and its summits are two ticks on the SAC ski touring page
   * (SNOW-1753), and the row that opens it carries the "zoom in" hint.
   *
   * @type {Readonly<Record<string, string>>}
   */
  const HINT_GATES = Object.freeze({
    ski_tours: 'ski_routes',
    ski_summits: 'ski_routes',
  });

  /**
   * @param {unknown} value
   * @returns {value is PhoneTab}
   */
  function isTab(value) {
    return TABS.indexOf(/** @type {PhoneTab} */ (value)) !== -1;
  }

  /** @returns {boolean} Whether the page was rendered with the flag on. */
  function enabled() {
    return document.documentElement.hasAttribute('data-phone-tabs');
  }

  /** @returns {boolean} Whether this reader gets a bar on a narrow screen. */
  function hasBar() {
    return enabled() && document.documentElement.hasAttribute(BAR_ATTR);
  }

  /** @returns {boolean} Whether this is the installed app, not a browser. */
  function installed() {
    return document.documentElement.getAttribute(BAR_ATTR) === 'installed';
  }

  /** @returns {MediaQueryList|null} */
  function gateQuery() {
    return typeof window.matchMedia === 'function' ? window.matchMedia(GATE) : null;
  }

  /** @returns {boolean} Whether the bar is drawn now. */
  function inGate() {
    return hasBar() && !!gateQuery()?.matches;
  }

  /**
   * Hear the bar appear and go: a phone turned on its side is wider than
   * the gate.
   *
   * @param {(inGate: boolean) => void} fn
   * @returns {void}
   */
  function onGateChange(fn) {
    if (!hasBar()) return;
    gateQuery()?.addEventListener?.('change', function (event) {
      fn(event.matches);
    });
  }

  /**
   * The Layers control that owns a panel switch's setting.
   *
   * @param {string} key The switch's `data-panel-switch`.
   * @returns {string}
   */
  function sourceSelector(key) {
    return Object.prototype.hasOwnProperty.call(MASTERS, key)
      ? '#basemap-menu [data-layer-master="' + MASTERS[key] + '"]'
      : '#basemap-menu [data-overlay-key="' + key + '"]';
  }

  /**
   * The "zoom in" hint of the Layers row a panel switch stands for.
   *
   * @param {string} key The switch's `data-panel-switch`.
   * @returns {HTMLElement|null}
   */
  function hintFor(key) {
    const row = Object.prototype.hasOwnProperty.call(HINT_GATES, key)
      ? document.querySelector('#basemap-menu [data-zoom-gate="' + HINT_GATES[key] + '"]')
      : document.querySelector(sourceSelector(key))?.closest('[data-zoom-gate]');
    return row?.querySelector('[data-zoom-hint]') || null;
  }

  /**
   * @param {string} search `location.search`.
   * @returns {PhoneTab|null}
   */
  function askedTab(search) {
    const asked = new URLSearchParams(search || '').get(TAB_PARAM);
    return isTab(asked) ? asked : null;
  }

  self.pwaPhoneTabsCore = Object.freeze({
    GATE,
    TABS,
    TAB_PARAM,
    isTab,
    enabled,
    inGate,
    installed,
    onGateChange,
    sourceSelector,
    hintFor,
    askedTab,
  });
})();
