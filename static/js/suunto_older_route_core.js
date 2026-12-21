// @ts-check
/*
 * static/js/suunto_older_route_core.js — one workout's map at a time in
 * "Import old trips" (SNOW-1717).
 *
 * Each row (suunto/partials/_older_row.html) has a chevron, and an empty
 * slot its `aria-controls` names. This holds which row is open and what
 * stands in its slot; suunto_older_route.js feeds it the page's events.
 *
 *   closed → toggle → loading → swapped → the map, or the fragment's line
 *                             → failed  → the error line
 *   any open state → toggle, or another row's toggle → closed
 *
 * The request is htmx's: opening dispatches `older-route:open` on the
 * chevron, its `hx-trigger`, so a tap that closes sends nothing. Closing
 * during the request dispatches `htmx:abort`.
 *
 * Two things finish late and must find the row still open: the response
 * (`accepts`) and the basemap style, which is awaited. Both compare
 * against the one open row's own record, so a row closed and opened again
 * is not mistaken for the first opening.
 *
 * The map is the trip page's (trip_map.js): the reader's basemap, the
 * route's bounds, two-finger gestures, +/− and the shared drawing
 * (route_drawing_core.js). Its payload carries no slope, so the legs keep
 * their colours at every zoom.
 *
 * ## Exports (frozen `self.pwaSuuntoOlderRouteCore`)
 *
 *   OPEN_EVENT      — the chevron's htmx trigger
 *   create(options) → {toggle, accepts, swapped, failed}
 */

(function () {
  'use strict';

  /** The event the chevron's `hx-trigger` waits for. */
  const OPEN_EVENT = 'older-route:open';

  /** The prefix the shared drawing names this map's sources and layers with. */
  const ROUTE_PREFIX = 'suunto-older-route';

  /** Padding, in pixels, around the fitted route, as on a trip page. */
  const FIT_PADDING = 40;

  /**
   * @typedef {{routeLoading: string, routeFailed: string, mapFailed: string}} RouteStrings
   *
   * @typedef {object} OpenRow
   * @property {HTMLElement} button The row's chevron.
   * @property {HTMLElement} slot Where the map or a line goes.
   * @property {boolean} loading Whether its request is in flight.
   * @property {any} map The MapLibre map, or null.
   */

  /**
   * Read the drawing the fragment carries.
   *
   * @param {Element} slot
   * @returns {any} The payload, or null when there is none to read.
   */
  function readPayload(slot) {
    const el = slot.querySelector('script[type="application/json"]');
    try {
      return JSON.parse((el && el.textContent) || 'null');
    } catch {
      return null;
    }
  }

  /**
   * Reveal the blank-basemap notice and wire its switch to the standard map.
   *
   * @param {any} map
   * @param {Element} slot
   * @param {HTMLElement} container
   */
  function revealBlankNotice(map, slot, container) {
    const button = /** @type {HTMLElement | null} */ (slot.querySelector('[data-blank-switch]'));
    const notice = /** @type {HTMLElement | null} */ (button && button.closest('[role="status"]'));
    if (!button || !notice) return;
    const standard = self.pwaBasemapStyleCore.resolveBasemap(
      null,
      self.pwaTripMapCore.readBasemaps(),
      container.dataset.defaultBasemapKey || '',
    );
    // With nothing to switch to, the notice still says what happened.
    button.hidden = !standard;
    if (standard) {
      button.addEventListener('click', () => {
        notice.hidden = true;
        // `diff: false`: a diffed swap drops the route's layers and fires no
        // `style.load`, which is what draws them again.
        map.setStyle(standard.url, { diff: false });
      });
    }
    notice.hidden = false;
  }

  /**
   * Once the map first settles, reveal the notice if only the route drew.
   *
   * Skipped on the standard map, which covers the world: nothing drawn
   * there is a network failure, and there is no other map to offer.
   *
   * @param {any} map
   * @param {Element} slot
   * @param {HTMLElement} container
   * @param {{key: string, url: string} | null} basemap
   */
  function watchForBlankBasemap(map, slot, container, basemap) {
    if (!basemap || basemap.key === container.dataset.defaultBasemapKey) return;
    map.once('idle', () => {
      const ours = Object.values(self.pwaRouteDrawingCore.sourceIds(ROUTE_PREFIX));
      if (self.pwaBasemapStyleCore.drewNothing(map.queryRenderedFeatures(), ours)) {
        revealBlankNotice(map, slot, container);
      }
    });
  }

  /**
   * Resolve the reader's basemap into a style the map takes.
   *
   * @param {{key: string, url: string} | null} basemap
   * @returns {Promise<any>} A style URL or object.
   */
  async function styleFor(basemap) {
    if (!basemap) return '';
    try {
      return await self.pwaBasemapStyleCore.resolveStyle(basemap.key, basemap.url);
    } catch {
      return basemap.url;
    }
  }

  /**
   * Build the map in its container.
   *
   * @param {Element} slot
   * @param {HTMLElement} container
   * @param {any} payload
   * @param {{key: string, url: string} | null} basemap
   * @param {any} style
   * @returns {any} The map.
   */
  function buildMap(slot, container, payload, basemap, style) {
    const trip = self.pwaTripMapCore;
    const map = new maplibregl.Map({
      container: container,
      style: style,
      bounds: trip.fitBoundsFor(payload && payload.bounds) || undefined,
      fitBoundsOptions: { padding: FIT_PADDING },
      attributionControl: { compact: true },
      // One finger scrolls the list past the map; two move the map.
      cooperativeGestures: true,
    });
    map.addControl(new maplibregl.NavigationControl({ showCompass: false }), 'top-right');
    // `style.load`, not `load`: it fires again for a style swapped in
    // later, and `install` adds nothing twice.
    map.on('style.load', () => {
      self.pwaRouteDrawingCore.install(map, trip.routeSourceData(payload), {
        prefix: ROUTE_PREFIX,
      });
    });
    watchForBlankBasemap(map, slot, container, basemap);
    return map;
  }

  /**
   * Hold the page's one open row.
   *
   * @param {{strings: RouteStrings, defaultBasemapKey: string}} options
   */
  function create(options) {
    /** @type {OpenRow | null} */
    let open = null;

    /**
     * Put one line of text in a slot, in place of whatever it held.
     *
     * @param {HTMLElement} slot
     * @param {string} text
     * @param {string} classes
     */
    function say(slot, text, classes) {
      const line = document.createElement('p');
      line.className = `px-4 pb-3 ${classes}`;
      line.setAttribute('role', 'status');
      line.textContent = text;
      slot.replaceChildren(line);
    }

    /** Close the open row: its request, its map and its slot. */
    function close() {
      const row = open;
      if (!row) return;
      // First, so whatever the abort below sets off finds the row closed.
      open = null;
      if (row.loading) {
        row.button.dispatchEvent(new CustomEvent('htmx:abort', { bubbles: true }));
      }
      if (row.map) row.map.remove();
      row.slot.replaceChildren();
      row.button.setAttribute('aria-expanded', 'false');
    }

    /**
     * Answer a tap on a chevron: close its row, or open it alone.
     *
     * @param {HTMLElement} button
     */
    function toggle(button) {
      const wasOpen = open !== null && open.button === button;
      close();
      if (wasOpen) return;
      const slot = document.getElementById(button.getAttribute('aria-controls') || '');
      if (!slot) return;
      open = { button: button, slot: slot, loading: true, map: null };
      button.setAttribute('aria-expanded', 'true');
      say(slot, options.strings.routeLoading, 'font-mono text-meta text-text-3');
      button.dispatchEvent(new CustomEvent(OPEN_EVENT));
    }

    /**
     * Whether a response for a slot is still wanted.
     *
     * @param {unknown} slot
     * @returns {boolean}
     */
    function accepts(slot) {
      return open !== null && open.slot === slot;
    }

    /**
     * Draw the map the fragment brought, if it brought one.
     *
     * @param {unknown} slot The slot the fragment was swapped into.
     * @returns {Promise<void>}
     */
    async function swapped(slot) {
      const row = open;
      // htmx announces a swap once per element it brought in, so only the
      // first call of an opening draws.
      if (!row || row.slot !== slot || !row.loading) return;
      row.loading = false;
      const container = /** @type {HTMLElement | null} */ (
        row.slot.querySelector('[data-suunto-older-map]')
      );
      if (!container) return;
      container.dataset.defaultBasemapKey = options.defaultBasemapKey;
      const payload = readPayload(row.slot);
      const basemap = self.pwaTripMapCore.resolveBasemapFor(container);
      const style = await styleFor(basemap);
      if (open !== row) return;
      try {
        row.map = buildMap(row.slot, container, payload, basemap, style);
      } catch {
        // MapLibre did not load, or this browser has no WebGL.
        say(row.slot, options.strings.mapFailed, 'text-sm text-status-error-text');
      }
    }

    /**
     * Show the error line for a request that got no fragment.
     *
     * @param {unknown} button The chevron that asked.
     */
    function failed(button) {
      if (!open || open.button !== button) return;
      open.loading = false;
      say(open.slot, options.strings.routeFailed, 'text-sm text-status-error-text');
    }

    return { toggle: toggle, accepts: accepts, swapped: swapped, failed: failed };
  }

  self.pwaSuuntoOlderRouteCore = Object.freeze({
    OPEN_EVENT: OPEN_EVENT,
    create: create,
  });
})();
