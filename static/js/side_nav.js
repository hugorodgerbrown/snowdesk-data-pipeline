// @ts-check
/*
 * static/js/side_nav.js — the map's sidebar on a wide screen (SNOW-1774).
 *
 * The sidebar is the header and the phone's bar by subject, placed by CSS
 * (src/css/main.css). phone_tabs.js opens its panels and knows nothing of
 * the shape. This does only what a phone has no use for:
 *
 *   - FOLD. #side-nav-toggle folds the names away and brings them back:
 *     <html data-side-nav="icons|names">, kept on this device and restored
 *     by map.html's head script before the first paint. Below 1024px CSS
 *     draws icons whatever the choice, and no button. The button's name,
 *     "Hide names" or "Show names", is CSS's as well.
 *   - HELP. #side-nav-help presses the map's own "?" (#map-help-toggle),
 *     which the sidebar hides, and says what that says about its menu.
 *   - THE MAP'S TOP. The full map button stands on the map's corner but
 *     lives in the header, so it is told where the map starts: a site banner
 *     pushes the map down.
 *
 * LOAD ORDER: after map.js and map_help_menu.js, outside the map bundle's
 * contiguous run (no bundle module reads it).
 */
(function sideNavInit() {
  'use strict';

  const KEY = 'snowdesk.side_nav';
  const ATTR = 'data-side-nav';
  const root = document.documentElement;
  const toggle = document.getElementById('side-nav-toggle');
  if (!toggle || !root.hasAttribute(ATTR)) return;

  toggle.addEventListener('click', function (event) {
    // An open panel closes on a click outside itself, and this is one.
    event.stopPropagation();
    const next = root.getAttribute(ATTR) === 'icons' ? 'names' : 'icons';
    root.setAttribute(ATTR, next);
    try {
      localStorage.setItem(KEY, next);
    } catch {
      // Nowhere to keep it: it holds until the page goes.
    }
    // The panels measure themselves against the map, which has just moved.
    window.dispatchEvent(new Event('resize'));
  });

  // The column slides (src/css/main.css), so what stands beside it measures
  // again once it has stopped.
  toggle.closest('.site-nav')?.addEventListener('transitionend', function (event) {
    if (event.target === event.currentTarget) window.dispatchEvent(new Event('resize'));
  });

  const help = document.getElementById('side-nav-help');
  const roundel = document.getElementById('map-help-toggle');
  if (help && roundel) {
    help.addEventListener('click', function (event) {
      // The menu closes on a click outside itself, and this is one.
      event.stopPropagation();
      roundel.click();
    });
    const mirror = function () {
      help.setAttribute('aria-expanded', roundel.getAttribute('aria-expanded') || 'false');
    };
    mirror();
    if (typeof MutationObserver === 'function') {
      new MutationObserver(mirror).observe(roundel, { attributes: true, attributeFilter: ['aria-expanded'] });
    }
  }

  const map = document.getElementById('map');
  if (map && typeof ResizeObserver === 'function') {
    new ResizeObserver(function () {
      root.style.setProperty('--map-top', Math.round(map.getBoundingClientRect().top) + 'px');
    }).observe(map);
  }
}());
