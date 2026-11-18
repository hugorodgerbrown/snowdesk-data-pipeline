// @ts-check
/*
 * static/js/map_sprite_notice.js — a map symbol sheet that won't load keeps
 * the map and says so (SNOW-1531).
 *
 * Owns the map's one `error` handler, which map.js attaches at boot
 * (`pwaMapSpriteNotice.attach(map, …)`). Before this module the handler
 * lived inline in map.js (SNOW-483/492) and read every style-level error
 * that arrived before the style had loaded as "there is no usable style",
 * swapping in the blank fallback (map_state.js `buildFallbackStyle`).
 *
 * A failed sprite fetch is one of those errors. MapLibre 4.7.1's
 * `Style._loadSprite` reports it from its catch as an ErrorEvent on the
 * Style, carrying the fetch's AJAXError (whose `url` is the sprite's
 * `…/sprite@2x.json` or `.png`) and no `sourceId` or `tile`, and it fires
 * before the image manager is marked loaded, so `isStyleLoaded()` is
 * false. On 18 Nov 2026 that blanked Hugo's map on staging over a full
 * tile cache: a cached swisstopo style pointing at a retired sprite
 * version (v1.19.0 now 404s) gave plain grey with region outlines only.
 * The style itself had loaded; only its icons were missing.
 *
 * So the handler tells a sprite failure apart and keeps the map: the
 * style finishes loading without its icons (MapLibre's `finally` marks
 * the images loaded either way) and the map toast `#map-sprite-toast`
 * says so — with Reload online, since a reload fetches the style the
 * service worker has meanwhile revalidated, and without it offline.
 * Once per style load: the flag resets on `styledataloading`, which fires
 * on every `setStyle`, the basemap picker's included. Every other
 * style-level failure installs the fallback exactly as before.
 *
 * The sprite is read from the live stylesheet at error time, never kept
 * from boot, because a `setStyle` replaces it.
 */
(function mapSpriteNoticeInit() {
  'use strict';

  const win = /** @type {any} */ (window);
  const TOAST_ID = 'map-sprite-toast';

  /**
   * The sprite base URLs a style declares, resolved against the page.
   *
   * @param {unknown} sprite A style's `sprite`: a URL, or `[{id, url}]`.
   * @returns {string[]}
   */
  function spriteBases(sprite) {
    /** @type {unknown[]} */
    let raw = [];
    if (typeof sprite === 'string') raw = [sprite];
    else if (Array.isArray(sprite)) {
      raw = sprite.map((entry) => (entry && typeof entry === 'object' ? entry.url : null));
    }
    /** @type {string[]} */
    const bases = [];
    for (const value of raw) {
      if (typeof value !== 'string' || !value) continue;
      try {
        bases.push(new URL(value, window.location.href).href);
      } catch (_err) {
        // An unparseable base can match nothing; skip it.
      }
    }
    return bases;
  }

  /**
   * Whether `error` is the fetch of one of `sprite`'s files failing.
   *
   * MapLibre requests `<base>.json`, `<base>.png` and their `@2x` forms,
   * so a match is the error's URL, without its query, being one of those
   * for a declared base.
   *
   * @param {unknown} error The ErrorEvent's `error`.
   * @param {unknown} sprite The active style's `sprite`.
   * @returns {boolean}
   */
  function isSpriteLoadError(error, sprite) {
    const url = error && typeof error === 'object' ? /** @type {any} */ (error).url : null;
    if (typeof url !== 'string' || !url) return false;
    let target = '';
    try {
      const parsed = new URL(url, window.location.href);
      target = parsed.origin + parsed.pathname;
    } catch (_err) {
      return false;
    }
    return spriteBases(sprite).some((base) => {
      let stem = base;
      try {
        const parsed = new URL(base);
        stem = parsed.origin + parsed.pathname;
      } catch (_err) {
        return false;
      }
      return ['.json', '.png', '@2x.json', '@2x.png'].some((suffix) => target === stem + suffix);
    });
  }

  /**
   * The toast's two sentences, from the page's strings template.
   *
   * @returns {{online: string, offline: string}}
   */
  function strings() {
    return self.pwaStrings.read('map-sprite-strings-template', {
      online: "Some map symbols didn't load.",
      offline: "Some map symbols didn't load. They'll come back when you're online.",
    });
  }

  /**
   * Reveal `#map-sprite-toast`: with Reload online, without it offline.
   *
   * Sticky — nothing times it out; the "×" (overlays.js) or a reload ends
   * it. A no-op when the toast is not on the page.
   *
   * @param {boolean} online
   */
  function show(online) {
    const el = document.getElementById(TOAST_ID);
    if (!el) return;
    const words = strings();
    const body = el.querySelector('[data-toast-body]');
    if (body) body.textContent = online ? words.online : words.offline;
    const reload = /** @type {?HTMLElement} */ (el.querySelector('[data-action="reload"]'));
    if (reload) reload.hidden = !online;
    el.classList.remove('hidden');
  }

  // The Reload button: one delegated listener, so a re-rendered toast
  // still answers.
  document.addEventListener('click', (event) => {
    const target = /** @type {?Element} */ (event.target instanceof Element ? event.target : null);
    const button = target && target.closest(`#${TOAST_ID} [data-action="reload"]`);
    if (!button) return;
    event.preventDefault();
    window.location.reload();
  });

  /**
   * The active style's `sprite`, read now.
   *
   * @param {any} map
   * @returns {unknown}
   */
  function activeSprite(map) {
    const sheet = map && map.style && map.style.stylesheet;
    return sheet ? sheet.sprite : undefined;
  }

  /**
   * Register the map's `error` handler.
   *
   * @param {any} map The MapLibre map.
   * @param {{installFallback: () => void, isOnline?: () => boolean}} deps
   *   `installFallback` swaps in the blank fallback style (map.js);
   *   `isOnline` defaults to `pwaConnectivity.isOnline`, then
   *   `navigator.onLine`.
   */
  function attach(map, deps) {
    const isOnline =
      deps && typeof deps.isOnline === 'function'
        ? deps.isOnline
        : () => {
            if (win.pwaConnectivity && typeof win.pwaConnectivity.isOnline === 'function') {
              return win.pwaConnectivity.isOnline() !== false;
            }
            return navigator.onLine !== false;
          };
    let shown = false;
    map.on('styledataloading', () => {
      shown = false;
    });
    map.on('error', (/** @type {any} */ e) => {
      // SNOW-492: a source or tile error is benign; MapLibre retries.
      if (e && (e.sourceId || e.tile)) return;
      // SNOW-1531: a sprite that won't load costs the icons, not the map.
      if (e && isSpriteLoadError(e.error, activeSprite(map))) {
        if (!shown) {
          shown = true;
          show(isOnline());
        }
        return;
      }
      // SNOW-483: a loaded style had a benign hiccup.
      if (map.isStyleLoaded()) return;
      deps.installFallback();
    });
  }

  window.pwaMapSpriteNotice = Object.freeze({ isSpriteLoadError, show, attach });
})();
