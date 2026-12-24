/*
 * static/js/map_address_core.js — the map's address names the one thing
 * open on it (SNOW-1744).
 *
 * THE RULE. The address bar carries at most one selection: a resort
 * (`?resort=<slug>`), a weather point (`?weather=<short_id>`) or a region
 * (`#<region_id>`). Opening one replaces whichever of the others was there,
 * and closing it removes it, so a reload or a shared link opens what the
 * reader was looking at. Before this, a region selection wrote its hash
 * but a resort or weather point wrote nothing, so the address kept the
 * last region and a reload reopened it (the December 2026 usability
 * walkthrough, SD-01).
 *
 * Every other query parameter (`?d=`, `?mode=`, `?view=` and the rest) is
 * left exactly as it was. This module only works out the address; map.js
 * writes it with the History API.
 *
 * Exports (frozen `self.pwaMapAddressCore`):
 *
 *   SELECTION_PARAMS            — the query keys a selection owns
 *   addressFor(location, sel)   — the path, query and hash for `sel`
 */

// @ts-check

(function () {
  'use strict';

  /**
   * The query parameter each point kind is written under. A region is the
   * hash, not a parameter.
   *
   * @type {Readonly<Object<string, string>>}
   */
  const SELECTION_PARAMS = Object.freeze({
    resort: 'resort',
    weather: 'weather',
  });

  /**
   * The address that names `selection`, keeping the rest of `location`.
   *
   * @param {{pathname: string, search?: string, hash?: string}} location
   *   The address now, as `window.location` gives it.
   * @param {?{kind: string, id: string}} selection What is open: a
   *   `resort`, a `weather` point or a `region`, or null for nothing.
   *   A kind not listed here, or an empty id, counts as nothing.
   * @returns {string} The path and query and hash to write.
   */
  function addressFor(location, selection) {
    const params = new URLSearchParams(location.search || '');
    for (const key of Object.values(SELECTION_PARAMS)) params.delete(key);
    let hash = '';
    const id = selection && selection.id != null ? String(selection.id) : '';
    if (id && selection) {
      if (selection.kind === 'region') {
        hash = '#' + id;
      } else if (Object.prototype.hasOwnProperty.call(SELECTION_PARAMS, selection.kind)) {
        params.set(SELECTION_PARAMS[selection.kind], id);
      }
    }
    const query = params.toString();
    return location.pathname + (query ? '?' + query : '') + hash;
  }

  self.pwaMapAddressCore = Object.freeze({
    SELECTION_PARAMS: SELECTION_PARAMS,
    addressFor: addressFor,
  });
})();
