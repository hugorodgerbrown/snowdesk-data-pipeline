// @ts-check
/*
 * static/js/device_store.js — what a guest's two stores share (SNOW-1761).
 *
 * A guest's places (device_saves.js) and routes (device_routes.js) are kept
 * on their device until they sign in
 * (docs/decisions/a-guests-saves-live-on-the-device.md). Publishes
 * `window.pwaDeviceStore`:
 *
 *   ready()          whether this device can keep a row at all
 *   loaded()         once db.js has had its turn, for a read made early
 *   inTurn(work)     one write at a time, across tabs too
 *   orOffline(ask)   the server's answer, or null when it can't be asked
 *   csrfToken()      for a post
 *   refused(line)    say that something was not saved, on any page
 *   mover(options)   the move into the account that signs in
 *
 * THE MOVE. On a page load by an account, and when the connection returns,
 * each row is stamped with that account (`claimed_by`), then posted by
 * itself, oldest first. It leaves the device once the server has it or has
 * refused it for good. A row stamped by one account is never sent for
 * another, and a guest does not see it: its owner's next sign-in finishes
 * it.
 *
 * Loaded ahead of both, on every page. It reads `window.pwaDb` when called,
 * never as it loads.
 */
(function deviceStoreInit() {
  'use strict';

  const WRITE_LOCK = 'snowdesk-device-saves-write';
  const MOVE_LOCK = 'snowdesk-device-move:';
  // The claim of a reader with a login and no Account (staff).
  const NO_ACCOUNT = 'no-account';

  /** @returns {boolean} Whether this device can keep a row at all. */
  function ready() {
    return typeof window.pwaDb === 'object' && !window.pwaDb.isResetRequired();
  }

  /**
   * Once db.js has run, or never will. A panel opened from a link is filled
   * while the page's scripts are still running, and db.js can come after:
   * read then, a guest's saves look as if they had gone.
   *
   * @returns {Promise<void>}
   */
  function loaded() {
    if (typeof window.pwaDb === 'object' || document.readyState === 'complete') {
      return Promise.resolve();
    }
    return new Promise(function (resolve) {
      document.addEventListener('DOMContentLoaded', () => resolve(), { once: true });
      // Asked between the two events, DOMContentLoaded has already gone.
      window.addEventListener('load', () => resolve(), { once: true });
    });
  }

  // One write at a time: the limit is counted before a row is put. Across
  // tabs too, where the browser has locks.
  /** @type {Promise<any>} */
  let writing = Promise.resolve();

  /**
   * @template T
   * @param {() => Promise<T>} work
   * @returns {Promise<T>}
   */
  function inTurn(work) {
    const locks = navigator.locks;
    const done = writing.then(() => (locks ? locks.request(WRITE_LOCK, work) : work()));
    writing = done.catch(function () {});
    return done;
  }

  /**
   * The server's answer, or null when it could not be asked.
   *
   * @param {Promise<Response>} asking
   * @returns {Promise<Response|null>}
   */
  async function orOffline(asking) {
    try {
      const response = await asking;
      // The service worker's own word for "no network".
      return response.status === 504 ? null : response;
    } catch (err) {
      if (/** @type {Error} */ (err)?.name === 'AbortError') throw err;
      return null;
    }
  }

  /** @returns {string} */
  function csrfToken() {
    const cookie = self.pwaCsrf?.token() || '';
    if (cookie) return cookie;
    const input = /** @type {HTMLInputElement|null} */ (
      document.querySelector('input[name="csrfmiddlewaretoken"]')
    );
    return input ? input.value : '';
  }

  /**
   * Say that something was not saved: on the map's own line, else on the
   * banner every page has, because a sign-in can land on one with no map.
   *
   * @param {string} line
   */
  function refused(line) {
    if (window.MapSheet?.toast) window.MapSheet.toast(line);
    else window.pwaMutationQueue?.announce(line);
  }

  /**
   * Make the move for one store, and start it.
   *
   * @param {{
   *   store: string,
   *   send: (row: any, account: string) => Promise<Response>,
   *   outcome: (response: Response) => Promise<string>|string,
   *   settled: (result: {moved: number, full: boolean}) => void,
   * }} options `send` posts one row for an account. `outcome` reads the
   *   answer: "moved", "full" (the account is at its limit), "refused" or
   *   "later". `settled` is called once if any row went or was refused.
   * @returns {() => Promise<void>} The move, to run again.
   */
  function mover(options) {
    /** Post this account's rows, one at a time, and drop what is settled. */
    async function moveRows() {
      const account = window.pwaDb.context().user_id || '';
      const mine = account || NO_ACCOUNT;
      const rows = ((await window.pwaDb.getAll(options.store)) || [])
        .filter((/** @type {any} */ row) => row.claimed_by === null || row.claimed_by === mine)
        .sort((/** @type {any} */ a, /** @type {any} */ b) => a.saved_at - b.saved_at);
      if (!rows.length) return;
      // All claimed before the first is sent, so a sign-out half way leaves
      // nothing of this reader's for the next.
      for (const row of rows) await window.pwaDb.put(options.store, { ...row, claimed_by: mine });
      let moved = 0;
      let full = false;
      for (const row of rows) {
        // `account` is this page's reader. Another tab may have signed in as
        // somebody else since, and the server refuses a row not theirs.
        const response = await orOffline(options.send(row, account));
        if (!response) break;
        const outcome = await options.outcome(response);
        if (outcome === 'later') break;
        await window.pwaDb.delete(options.store, row.id);
        if (outcome === 'moved') moved += 1;
        if (outcome === 'full') full = true;
      }
      if (moved || full) options.settled({ moved: moved, full: full });
    }

    /** @type {?Promise<void>} */
    let moving = null;

    /** @returns {Promise<void>} */
    function move() {
      if (!ready()) return Promise.resolve();
      if (moving) return moving;
      const locks = navigator.locks;
      const run = locks
        ? Promise.resolve(
          locks.request(MOVE_LOCK + options.store, { ifAvailable: true }, (lock) => (
            lock ? moveRows() : undefined
          ))
        )
        : moveRows();
      moving = run
        .catch(function () {})
        .then(function () {
          moving = null;
        });
      return moving;
    }

    window.addEventListener('online', move);
    // Once the page has loaded: on the map this file runs ahead of db.js.
    if (document.readyState === 'complete') move();
    else window.addEventListener('load', move);
    return move;
  }

  window.pwaDeviceStore = Object.freeze({
    ready: ready,
    loaded: loaded,
    inTurn: inTurn,
    orOffline: orOffline,
    csrfToken: csrfToken,
    refused: refused,
    mover: mover,
  });
})();
