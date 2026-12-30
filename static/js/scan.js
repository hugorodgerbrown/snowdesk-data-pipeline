// @ts-check
/*
 * static/js/scan.js — "Show me local conditions" on the sticker's scan page
 * (SNOW-1773).
 *
 * The page (public/scan.html) shows Verbier. Its second button asks the
 * phone for its position — only on that tap, never on load — and swaps the
 * page body (#scan-body) for the fragment apps.public.views.scan_local
 * returns: the resort nearest the phone, the region it is in, or Verbier
 * again with the map's off-map words.
 *
 * The position is rounded to two decimals (about a kilometre) and travels
 * only in that fragment request, never in the page's address, so the page
 * view fivebar records never carries it.
 *
 * Refused, timed out or not offered by the browser: the button reads
 * "Location is off" and is disabled, and the page stays on Verbier.
 *
 * Markup contract:
 *   #scan-body                     the swap target; data-local-url is the
 *                                  fragment's address
 *   [data-action="scan-locate"]    the button (delegated from #scan-body's
 *                                  parent, so a button that comes back in a
 *                                  swapped body still works)
 *   #scan-strings-template         data-string="location-off" and
 *                                  "locating", read through
 *                                  window.pwaStrings.read()
 */
(function scanPage() {
  'use strict';

  const STRINGS = self.pwaStrings.read('scan-strings-template', {
    'location-off': 'Location is off',
    locating: 'Finding you…',
  });

  /**
   * Round a coordinate to two decimals.
   *
   * @param {number} value
   * @returns {string}
   */
  function rounded(value) {
    return (Math.round(value * 100) / 100).toFixed(2);
  }

  /**
   * Mark the button as unable to locate.
   *
   * @param {HTMLButtonElement} button
   */
  function locationOff(button) {
    button.textContent = STRINGS['location-off'];
    button.disabled = true;
  }

  /**
   * Ask for the position and swap in the local body.
   *
   * @param {HTMLButtonElement} button
   */
  function locate(button) {
    const target = document.getElementById('scan-body');
    const url = target ? target.dataset.localUrl : '';
    if (!target || !url || !navigator.geolocation || typeof htmx === 'undefined') {
      locationOff(button);
      return;
    }
    button.textContent = STRINGS.locating;
    button.disabled = true;
    navigator.geolocation.getCurrentPosition(
      (position) => {
        const query = new URLSearchParams({
          lat: rounded(position.coords.latitude),
          lon: rounded(position.coords.longitude),
        });
        // A failed request (offline, an error page) swaps nothing, so the
        // button is still on the page: say so rather than wait for ever.
        // The tab names the place shown, so it follows the swapped body
        // (Codex on PR 2149).
        const settled = () => {
          const body = target.querySelector('[data-scan-title]');
          if (body instanceof HTMLElement && body.dataset.scanTitle) {
            document.title = body.dataset.scanTitle;
          }
          if (button.isConnected) locationOff(button);
        };
        Promise.resolve(
          htmx.ajax('GET', `${url}?${query.toString()}`, {
            target,
            swap: 'innerHTML',
          }),
        ).then(settled, settled);
      },
      () => locationOff(button),
      { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 },
    );
  }

  // On the body's parent, which a swap never replaces, so a button that comes
  // back in a swapped body is still heard.
  const root = document.getElementById('scan-body');
  if (!root || !root.parentElement) return;
  root.parentElement.addEventListener('click', (event) => {
    const el = /** @type {Element | null} */ (event.target);
    const button = el && el.closest('[data-action="scan-locate"]');
    if (button instanceof HTMLButtonElement) {
      locate(button);
    }
  });
})();
