// @ts-check
/*
 * static/js/forget_account.js — what leaves the device when an account does
 * (SNOW-1760).
 *
 * The phone may be shared. Everything here is safe in the account, and comes
 * back the next time it is online and signed in. mutation_queue.js calls
 * `window.pwaForgetAccount(previous)` on the first page after the account
 * changed, the same moment it empties the queue.
 *
 *   - the account's rows of the overlays the map keeps (favourites, routes,
 *     trip lines) and of the panels' rendered lists;
 *   - every kept favourite card: those rows name no account, and only an
 *     account ever writes one;
 *   - every answer the service worker kept for that account (sw.js
 *     `forget-principal`).
 *
 * What stays: map areas downloaded for offline use, which are public tiles
 * (docs/decisions/a-download-carries-its-principal.md), and the saves in
 * `data:device_saves`, whose rows say themselves whose they are.
 */
(function forgetAccountInit() {
  'use strict';

  const OWNED_STORES = ['data:map_overlays', 'data:panel_rows'];

  /**
   * @param {string} principal The account that has gone.
   * @returns {Promise<void>} Settles once the page's own rows are gone;
   *   never rejects.
   */
  async function forgetAccount(principal) {
    if (!principal) return;
    navigator.serviceWorker?.controller?.postMessage({
      type: 'forget-principal',
      principal: principal,
    });
    for (const store of OWNED_STORES) {
      try {
        const rows = (await window.pwaDb.getAll(store)) || [];
        for (const row of rows) {
          if (row.principal === principal) await window.pwaDb.delete(store, row.key);
        }
      } catch (_err) {
        // The next store may still answer.
      }
    }
    try {
      await window.pwaDb.clear('data:favourites');
    } catch (_err) {
      // Nothing there to clear.
    }
  }

  window.pwaForgetAccount = forgetAccount;
})();
