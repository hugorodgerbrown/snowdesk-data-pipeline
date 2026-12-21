// @ts-check
/*
 * static/js/suunto_older_route.js — wires "Import old trips"' chevrons to
 * their maps (SNOW-1717).
 *
 * suunto_older_route_core.js holds the one open row; this feeds it the
 * page's events, all delegated from the form so the rows "Show older"
 * swaps in work without being wired one by one:
 *
 *   click on a chevron                  → toggle
 *   htmx:beforeSwap into a slot         → dropped when its row has closed
 *   htmx:afterSwap into a slot          → draw the map
 *   htmx:responseError, htmx:sendError,
 *   htmx:timeout from a chevron         → the error line
 *
 * The strings are #suunto-older-route-strings-template's, and the default
 * basemap's key is on the form.
 */

(function () {
  'use strict';

  const FORM_SELECTOR = '[data-testid="suunto-older-form"]';
  const CHEVRON_SELECTOR = '[data-suunto-older-chevron]';
  const SLOT_SELECTOR = '[data-suunto-older-route]';

  /**
   * An htmx event's target, when it is one of the rows' slots.
   *
   * @param {Event} event
   * @returns {HTMLElement | null}
   */
  function slotOf(event) {
    const target = /** @type {CustomEvent} */ (event).detail.target;
    return target instanceof HTMLElement && target.matches(SLOT_SELECTOR) ? target : null;
  }

  /** Wire the page, when it has the list. */
  function init() {
    const form = /** @type {HTMLElement | null} */ (document.querySelector(FORM_SELECTOR));
    if (!form) return;
    const rows = self.pwaSuuntoOlderRouteCore.create({
      strings: self.pwaStrings.read('suunto-older-route-strings-template', {
        routeLoading: 'Loading route…',
        routeFailed: "Suunto didn't answer. Try again in a minute.",
        mapFailed: "The map couldn't be loaded.",
      }),
      defaultBasemapKey: form.dataset.defaultBasemapKey || '',
    });

    form.addEventListener('click', (event) => {
      const target = /** @type {Element} */ (event.target);
      const button = /** @type {HTMLElement | null} */ (target.closest(CHEVRON_SELECTOR));
      if (button) rows.toggle(button);
    });
    form.addEventListener('htmx:beforeSwap', (event) => {
      const slot = slotOf(event);
      if (slot && !rows.accepts(slot)) {
        /** @type {CustomEvent} */ (event).detail.shouldSwap = false;
      }
    });
    form.addEventListener('htmx:afterSwap', (event) => {
      const slot = slotOf(event);
      if (slot) rows.swapped(slot);
    });
    for (const name of ['htmx:responseError', 'htmx:sendError', 'htmx:timeout']) {
      form.addEventListener(name, (event) => rows.failed(event.target));
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
