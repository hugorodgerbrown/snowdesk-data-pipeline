// @ts-check
/*
 * static/js/phone_tabs_core.js — the five subjects: whether their panels are
 * in use, and what their tabs mean (SNOW-1754).
 *
 * THE GATE IS ONE ATTRIBUTE, <html data-subject-nav> (SNOW-1774). The panels
 * are in use on a phone that has the bar by subject, and on the map from
 * 640px with the sidebar, which is the same bar stood on end. base.html's
 * head script works that out, before the first paint and whenever the width
 * crosses GATE; the stylesheets and inGate() only read it. onPhone() is for
 * the few things that are about the bar itself, not the panels.
 *
 * Pure but for reading the page and the screen: no listener is added until
 * a caller asks for one. Loads before map.js, which reads the gate before
 * it installs a layer.
 *
 * Exports (frozen `self.pwaPhoneTabsCore`):
 *
 *   GATE / TABS
 *   isTab(value)
 *   inGate()           the panels are in use now, on any screen
 *   onPhone()          they are, and the screen is a phone's
 *   installed()        this is the installed app, not a browser
 *   onGateChange(fn)   fn(inGate) whenever that changes
 *   onPhoneWidth(fn)   fn(phone) when the screen starts or stops being a phone's
 *   onLeavePhone(fn)   fn() when it stops
 *   sourceSelector(key) the Layers row behind one panel switch
 *   hintFor(key)       that layer's "zoom in" hint, wherever it stands
 *   askedTab(search)   the tab `?tab=` names, or null
 */
(function phoneTabsCoreInit() {
  'use strict';

  const GATE = '(max-width: 639.98px)';
  const BAR_ATTR = 'data-app-bar';
  const IN_USE_ATTR = 'data-subject-nav';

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

  /** @returns {boolean} Whether this is the installed app, not a browser. */
  function installed() {
    return document.documentElement.getAttribute(BAR_ATTR) === 'installed';
  }

  /** @returns {MediaQueryList|null} */
  function gateQuery() {
    return typeof window.matchMedia === 'function' ? window.matchMedia(GATE) : null;
  }

  /** @returns {boolean} Whether the subject panels are in use now. */
  function inGate() {
    return document.documentElement.hasAttribute(IN_USE_ATTR);
  }

  /** @returns {boolean} Whether they are in use on a phone's screen. */
  function onPhone() {
    return inGate() && !!gateQuery()?.matches;
  }

  /**
   * Hear the panels come into use and go out of it: a phone turned on its
   * side is wider than the gate. A window with the bar on one side of the
   * gate and the sidebar on the other hears nothing, since nothing changes.
   * base.html's own listener is added first, so the attribute is right here.
   *
   * @param {(inGate: boolean) => void} fn
   * @returns {void}
   */
  function onGateChange(fn) {
    let was = inGate();
    gateQuery()?.addEventListener?.('change', function () {
      if (inGate() === was) return;
      was = !was;
      fn(was);
    });
  }

  /**
   * Hear the screen become a phone's, or stop being one: turned on its side,
   * or resized. By width, not by the panels, which stay in use beside the
   * sidebar.
   *
   * @param {(phone: boolean) => void} fn
   * @returns {void}
   */
  function onPhoneWidth(fn) {
    gateQuery()?.addEventListener?.('change', (event) => fn(event.matches));
  }

  /**
   * @param {() => void} fn
   * @returns {void}
   */
  function onLeavePhone(fn) {
    onPhoneWidth(function (phone) {
      if (!phone) fn();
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
    inGate,
    onPhone,
    installed,
    onGateChange,
    onPhoneWidth,
    onLeavePhone,
    sourceSelector,
    hintFor,
    askedTab,
  });
})();
