// @ts-check
/*
 * static/js/map_intro_core.js — when the first-launch intro opens by itself
 * (SNOW-1729). Which card the carousel has snapped to moved to
 * static/js/intro_carousel.js with SNOW-1730.
 *
 * The intro (#map-intro, public/partials/_map_intro.html) says what
 * Snowdesk does. It opens by itself once per device, on the installed app's
 * first open on a phone or tablet, and never over a link that opens
 * something specific. ?intro opens it on any device, every time. The DOM
 * half, static/js/map_intro.js, reads the page and shows it. Hugo's call:
 * docs/decisions/a-first-launch-shows-what-snowdesk-does.md.
 *
 * THE ARRIVAL IS READ AT PARSE TIME. Other scripts take their parameters
 * off the address bar as they boot (app_tabbar.js's ?panel=, map.js's
 * ?favourite= and ?route_share=, the region hash map.js writes), so this
 * module keeps the URL the page arrived on, before any of them run. It
 * loads first among the map's scripts (static/js/bundles/map_surfaces.txt)
 * for that reason.
 *
 * Exports (frozen `self.pwaMapIntroCore`):
 *
 *   SEEN_KEY / FORCE_PARAM / DEEP_LINK_PARAMS / TABLET_MAX_SHORT_SIDE
 *   ARRIVAL                      {search, hash} the page arrived with
 *   isForced(search)             whether ?intro asks for it
 *   isDeepLink(search, hash)     whether the link opens something specific
 *   isPhoneOrTablet(input)       installed, touch, short side ≤ 1024px
 *   shouldAutoOpen(input)        all of the above, and not yet seen
 */

(function () {
  'use strict';

  /** The device's record that the intro has been seen (localStorage). */
  const SEEN_KEY = 'snowdesk.map.intro-seen';
  /** The parameter that opens it on any device: snowdesk.info/map/?intro. */
  const FORCE_PARAM = 'intro';
  /**
   * The arrival parameters static/js/map.js (and the modules it hands
   * them to) act on. Any of them means the link opens something specific,
   * and the intro does not cover it. ?downloads=open is
   * map_downloads_manager.js's and ?fly= map_3d_flight.js's.
   */
  const DEEP_LINK_PARAMS = Object.freeze([
    'route',
    'route_share',
    'route_upload',
    'trip',
    'trip_share',
    // SNOW-1733: a line's own link.
    'line',
    'favourite',
    'resort',
    'panel',
    // SNOW-1754: the phone bar's links from the other pages.
    'tab',
    'weather',
    // SNOW-1745: the homepage's "Open today's map" for one country.
    'country',
    'example',
    'layers',
    'downloads',
    'fly',
  ]);
  /** A region hash, as map.js's REGION_ID_RE matches it (#CH-4115). */
  const REGION_HASH_RE = /^#[A-Za-z]{2}(-[A-Za-z0-9]+)+$/;
  /**
   * The largest short side, in CSS pixels, that counts as a phone or
   * tablet: a 12.9" iPad is 1024 wide upright, so a tablet in landscape
   * still counts and a desktop's installed app (short side well past it on
   * any monitor it is likely to be on) does not.
   */
  const TABLET_MAX_SHORT_SIDE = 1024;

  /** The address bar as the page arrived, before any script changed it. */
  const ARRIVAL = Object.freeze({
    search: typeof location === 'undefined' ? '' : location.search,
    hash: typeof location === 'undefined' ? '' : location.hash,
  });

  /**
   * Parse a query string, tolerating one with or without its `?`.
   *
   * @param {string} search
   * @returns {URLSearchParams}
   */
  function paramsOf(search) {
    return new URLSearchParams(search || '');
  }

  /**
   * Whether ?intro asks for the intro, whatever its value.
   *
   * @param {string} search The query string.
   * @returns {boolean}
   */
  function isForced(search) {
    return paramsOf(search).has(FORCE_PARAM);
  }

  /**
   * Whether the link opens something specific: a region hash or one of
   * DEEP_LINK_PARAMS.
   *
   * @param {string} search The query string.
   * @param {string} hash The fragment, with its `#`.
   * @returns {boolean}
   */
  function isDeepLink(search, hash) {
    if (REGION_HASH_RE.test(hash || '')) return true;
    const params = paramsOf(search);
    return DEEP_LINK_PARAMS.some((name) => params.has(name));
  }

  /**
   * @typedef {Object} DeviceInput
   * @property {boolean} standalone Running as the installed app.
   * @property {boolean} coarse The primary pointer is a finger.
   * @property {number} shortSide The screen's short side, in CSS pixels.
   */

  /**
   * Whether this is the installed app on a phone or tablet.
   *
   * @param {DeviceInput} input
   * @returns {boolean}
   */
  function isPhoneOrTablet(input) {
    return Boolean(input.standalone)
      && Boolean(input.coarse)
      && input.shortSide > 0
      && input.shortSide <= TABLET_MAX_SHORT_SIDE;
  }

  /**
   * @typedef {Object} OpenInput
   * @property {boolean} standalone
   * @property {boolean} coarse
   * @property {number} shortSide
   * @property {boolean} seen The device has seen the intro.
   * @property {string} params The arrival's query string.
   * @property {string} hash The arrival's fragment.
   */

  /**
   * Whether the intro opens as the page loads: ?intro on any device; else
   * the installed app on a phone or tablet, not yet seen, on no deep link.
   *
   * @param {OpenInput} input
   * @returns {boolean}
   */
  function shouldAutoOpen(input) {
    if (isForced(input.params)) return true;
    if (input.seen) return false;
    if (!isPhoneOrTablet(input)) return false;
    return !isDeepLink(input.params, input.hash);
  }

  self.pwaMapIntroCore = Object.freeze({
    SEEN_KEY,
    FORCE_PARAM,
    DEEP_LINK_PARAMS,
    TABLET_MAX_SHORT_SIDE,
    ARRIVAL,
    isForced,
    isDeepLink,
    isPhoneOrTablet,
    shouldAutoOpen,
  });
})();
