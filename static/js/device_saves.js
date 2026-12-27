// @ts-check
/*
 * static/js/device_saves.js — a guest's saved places, on their device
 * (SNOW-1760, docs/decisions/a-guests-saves-live-on-the-device.md).
 *
 * Publishes `window.pwaSavedPlaces`, which every control that saves, lists
 * or draws a saved place goes through:
 *
 *   request(url, init, about)  in place of `fetch` for a favourites URL
 *   enqueue(op, about)         in place of `pwaMutationQueue.enqueue`
 *   load(target, url)          in place of `htmx.ajax('GET', url, …)`
 *
 * and, for the stars the server cannot paint, `list()`, the guest's rows.
 *
 * FOR AN ACCOUNT each is exactly what it stands in for. FOR A GUEST the
 * same URL and body are answered from the `data:device_saves` store, with a
 * real `Response` of the status and body the server gives an account
 * (device_saves_core.js), so a caller has one path and not two.
 *
 *   - A WRITE needs no signal: it is done when the store has it.
 *   - A READ posts the rows to the server, which draws the list, the feed,
 *     the panel or the pin's sheet from them and stores nothing. With no
 *     signal the map feed and the pinned regions are built here, and a list
 *     is the names and a line saying the rest needs a connection
 *     (`#device-saves-offline-template`).
 *   - A row menu's Delete is an htmx form, taken here before it is sent.
 *
 * `about` is what the control knows of the place ({name, lat, lon}), for a
 * list drawn before the server has been asked. It never leaves the device
 * and is not part of an operation, whose fields go into telemetry.
 *
 * SIGNING IN moves the rows into the account. On a page load by an account,
 * and when the connection returns, each row is stamped with that account
 * and posted by itself; it leaves the device once the server has it or has
 * refused it for good. A row stamped by one account is never sent for
 * another, and a guest does not see it: its owner's next sign-in finishes it.
 *
 * Loaded on every page: in the map_surfaces bundle on the map, by
 * public/base.html elsewhere, ahead of every module that calls it. It reads
 * `window.pwaDb` and `window.MapSheet` when called, never as it loads.
 *
 * The addresses and words come from the `{% device_saves %}` tag, on every page
 * of the site. `data-on-device` there is the server's word on whether the
 * reader has an account to save to; without the template this module is out
 * of the way and every call goes to the server.
 */
(function deviceSavesInit() {
  'use strict';

  /** @typedef {{name?: string, lat?: ?number, lon?: ?number}} About */

  const STORE = 'data:device_saves';
  const TOLD_KEY = 'device_saves.told';
  const LOCK = 'snowdesk-device-saves-move';
  const WRITE_LOCK = 'snowdesk-device-saves-write';
  // The claim of a reader with a login and no Account (staff).
  const NO_ACCOUNT = 'no-account';
  const CHANGED = 'snowdesk:favourites-changed';

  const core = window.pwaDeviceSavesCore;
  const config = document.getElementById('device-saves-template')?.dataset || {};
  const guest = config.onDevice === 'true';
  const limit = Number(config.limit) || 0;

  const STRINGS = self.pwaStrings.read('device-saves-strings-template', {
    'first-save': 'Saved on this device only. Sign in to keep it and see it on your other devices.',
    'may-go': 'Your browser may delete it.',
    full: "You've reached your saved-pin limit. Delete one to save another.",
    unnamed: 'Unnamed pin',
  });

  const writeUrls = {
    create: config.create || '',
    resortCreate: config.resortCreate || '',
    placeSave: config.placeSave || '',
    regionToggle: config.regionToggle || '',
    rename: config.rename || '',
    remove: config.remove || '',
  };

  /** The reads that draw a list, and what the list holds. */
  const LISTS = [
    { url: config.places || '', to: config.devicePlaces || '', list: 'saved' },
    { url: config.weatherPanel || '', to: config.weatherPanel || '', list: 'places' },
    { url: config.avalanchePanel || '', to: config.avalanchePanel || '', list: 'regions' },
  ];

  /** @returns {boolean} Whether this device can keep a row at all. */
  function storeReady() {
    return typeof window.pwaDb === 'object' && !window.pwaDb.isResetRequired();
  }

  /** @returns {Promise<any[]>} Every row, a guest's and a claimed one. */
  async function allRows() {
    return (await window.pwaDb.getAll(STORE)) || [];
  }

  /** @returns {Promise<any[]>} The guest's rows, newest first. */
  async function list() {
    if (!guest || !storeReady()) return [];
    return core.guestRows(await allRows());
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
   * @param {number} status
   * @param {?object} body
   * @returns {Response}
   */
  function jsonResponse(status, body) {
    return new Response(JSON.stringify(body || {}), {
      status: status,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  /**
   * @param {string} html
   * @returns {Response}
   */
  function htmlResponse(html) {
    return new Response(html, { status: 200, headers: { 'Content-Type': 'text/html' } });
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
   * Post rows to one of the addresses that take them.
   *
   * @param {string} url
   * @param {any[]} rows
   * @param {{signal?: AbortSignal, key?: string, account?: string}} [options]
   *   `key` is an Idempotency-Key; `account` is who the rows are moving to.
   * @returns {Promise<Response>}
   */
  function postRows(url, rows, options) {
    /** @type {Record<string, string>} */
    const headers = {
      'Content-Type': 'application/x-www-form-urlencoded',
      'HX-Request': 'true',
      'X-CSRFToken': csrfToken(),
    };
    if (options?.key) headers['Idempotency-Key'] = options.key;
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: headers,
      body: new URLSearchParams({
        saves: core.payload(rows),
        ...(options?.account === undefined ? {} : { account: options.account }),
      }).toString(),
      signal: options?.signal,
    });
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

  // -------------------------------------------------------------------
  // Reads
  // -------------------------------------------------------------------

  /**
   * A list as the device can draw it: the names, and one line.
   *
   * @param {any[]} rows
   * @param {'saved'|'places'|'regions'} which
   * @returns {string} HTML, every name set as text.
   */
  function offlineList(rows, which) {
    const template = /** @type {HTMLTemplateElement|null} */ (
      document.getElementById('device-saves-offline-template')
    );
    if (!template) return '';
    const holder = document.createElement('div');
    holder.appendChild(template.content.cloneNode(true));
    const row = holder.querySelector('[data-device-name]');
    const listEl = row?.parentElement;
    if (!row || !listEl) return '';
    row.remove();
    for (const name of core.namesFor(rows, which, STRINGS.unnamed)) {
      const item = /** @type {HTMLElement} */ (row.cloneNode(true));
      item.textContent = name;
      listEl.appendChild(item);
    }
    listEl.hidden = !listEl.children.length;
    return holder.innerHTML;
  }

  /**
   * The map feed, its answers about each save kept for next time.
   *
   * @param {any[]} rows
   * @param {AbortSignal} [signal]
   * @returns {Promise<Response>}
   */
  async function readFeed(rows, signal) {
    if (!rows.length) return jsonResponse(200, core.feedOf([]));
    const response = await orOffline(postRows(config.deviceFeed || '', rows, { signal: signal }));
    if (!response || !response.ok) return jsonResponse(200, core.feedOf(rows));
    const feed = await response.json();
    await inTurn(async function () {
      const now = core.guestRows(await allRows());
      for (const row of core.learn(now, feed)) await window.pwaDb.put(STORE, row);
    });
    return jsonResponse(200, feed);
  }

  /**
   * The pinned regions, as `favourites:region_list` lists them. Read from
   * the rows alone, so the star answers with no signal.
   *
   * @param {any[]} rows
   * @returns {Response}
   */
  function pinnedRegions(rows) {
    const listEl = document.createElement('ul');
    for (const row of rows) {
      if (row.kind !== 'region') continue;
      const item = document.createElement('li');
      item.setAttribute('data-pinned-region', row.ref);
      listEl.appendChild(item);
    }
    return htmlResponse(listEl.outerHTML);
  }

  /**
   * Answer a guest's read, or null when the address is not one of theirs.
   *
   * @param {URL} url
   * @param {AbortSignal} [signal]
   * @returns {Promise<Response|null>}
   */
  async function read(url, signal) {
    if (url.pathname === config.feed) return readFeed(await list(), signal);
    if (url.pathname === config.regionList) return pinnedRegions(await list());
    const which = LISTS.find((each) => each.url && each.url === url.pathname);
    if (which) {
      const rows = await list();
      // Nothing saved: the page every guest gets.
      if (!rows.length && which.to === which.url) return null;
      const response = await orOffline(postRows(which.to + url.search, rows, { signal: signal }));
      return response || htmlResponse(offlineList(rows, /** @type {any} */ (which.list)));
    }
    const pin = pinId(url.pathname);
    if (!pin) return null;
    const row = (await list()).find((each) => each.id === pin);
    if (!row) return new Response('', { status: 404 });
    return postRows((config.devicePinSheet || '') + url.search, [row], { signal: signal });
  }

  /**
   * @param {string} path
   * @returns {string} The save a pin's sheet address names, or "".
   */
  function pinId(path) {
    const [head, tail] = (config.pinSheet || '').split('__UUID__');
    if (!head || tail === undefined || !path.startsWith(head) || !path.endsWith(tail)) return '';
    return path.slice(head.length, path.length - tail.length);
  }

  // -------------------------------------------------------------------
  // Writes
  // -------------------------------------------------------------------

  /**
   * Say, once on this device, that a save is on this device.
   *
   * The caller has said "Saved" by now, on the same line of the map; this
   * takes its place, and says it too.
   *
   * @returns {Promise<void>}
   */
  async function tellOnce() {
    try {
      if (await window.pwaDb.get('meta:app', TOLD_KEY)) return;
      await window.pwaDb.put('meta:app', { key: TOLD_KEY, value: Date.now() });
    } catch (_err) {
      return;
    }
    const installed = window.pwaDb.context().install_state === 'standalone';
    const line = STRINGS['first-save'] + (installed ? '' : ' ' + STRINGS['may-go']);
    say(line);
  }

  /** @param {string} line */
  function say(line) {
    if (window.MapSheet?.toast) window.MapSheet.toast(line);
    else document.dispatchEvent(new CustomEvent('snowdesk:device-save-note', { detail: { text: line } }));
  }

  /**
   * Do a guest's write.
   *
   * @param {any} write
   * @param {About} [about]
   * @returns {Promise<Response>}
   */
  async function doWrite(write, about) {
    if (!storeReady()) return jsonResponse(503, null);
    const outcome = await inTurn(async function () {
      const rows = core.guestRows(await allRows());
      const result = core.apply(rows, write, {
        about: about || {},
        id: crypto.randomUUID(),
        now: Date.now(),
        limit: limit,
      });
      if (result.put) await window.pwaDb.put(STORE, result.put);
      if (result.drop) await window.pwaDb.delete(STORE, result.drop.id);
      return result;
    });
    if (outcome.status === 409) say(STRINGS.full);
    if (outcome.put && write.act !== 'rename') tellOnce();
    return jsonResponse(outcome.status, outcome.body);
  }

  // -------------------------------------------------------------------
  // The three calls
  // -------------------------------------------------------------------

  /**
   * @param {string} url
   * @param {RequestInit} [init]
   * @param {About} [about]
   * @returns {Promise<Response>}
   */
  async function request(url, init, about) {
    if (!guest) return fetch(url, init);
    const target = new URL(url, window.location.origin);
    if ((init?.method || 'GET').toUpperCase() === 'POST') {
      const fields = new URLSearchParams(typeof init?.body === 'string' ? init.body : '');
      const write = core.readWrite(writeUrls, target.pathname, fields);
      return write ? doWrite(write, about) : fetch(url, init);
    }
    return (await read(target, init?.signal || undefined)) || fetch(url, init);
  }

  /**
   * @param {{method?: string, url: string, headers?: object, body?: string}} operation
   * @param {About} [about]
   * @returns {Promise<?string>} As `pwaMutationQueue.enqueue`; null for a
   *   guest, whose save is done rather than queued.
   */
  async function enqueue(operation, about) {
    if (!guest) return window.pwaMutationQueue.enqueue(operation);
    try {
      await request(operation.url, { method: 'POST', body: operation.body }, about);
    } finally {
      // Refused or not: the map drops its pending mark for what is held.
      document.dispatchEvent(new CustomEvent(CHANGED));
    }
    return null;
  }

  /**
   * Fill an element from a favourites address.
   *
   * @param {HTMLElement} target
   * @param {string} url
   * @returns {Promise<void>}
   */
  async function load(target, url) {
    if (!guest) return htmx.ajax('GET', url, { target: target, swap: 'innerHTML' });
    // What htmx says of its own requests, for the listeners a list has.
    const detail = { target: target, elt: target, xhr: {}, successful: false };
    announce('htmx:beforeSend', detail);
    /** @type {Response|null} */
    let response = null;
    try {
      response = await request(url, { headers: { 'HX-Request': 'true' } });
    } catch (_err) {
      // Told as a failure below.
    }
    const ok = !!response?.ok;
    if (response && ok) {
      // The server's own fragment, or names set as text above.
      target.innerHTML = await response.text();
      htmx.process(target);
      const link = /** @type {HTMLAnchorElement|null} */ (target.querySelector('a[data-signin-url]'));
      if (link) window.snowdeskSigninCta?.bindNext(link, link.dataset.signinUrl || '');
    }
    detail.successful = ok;
    if (!ok) announce('htmx:responseError', detail);
    announce('htmx:afterRequest', detail);
  }

  /**
   * Fire one of htmx's own events: at the element, or at the page once the
   * element has gone from it, as htmx does.
   *
   * @param {string} name
   * @param {{target: HTMLElement}} detail
   * @returns {void}
   */
  function announce(name, detail) {
    const from = detail.target.isConnected ? detail.target : document.body;
    from.dispatchEvent(new CustomEvent(name, { bubbles: true, detail: detail }));
  }

  // A row menu's Delete: htmx has asked its question by now, and would send
  // the form. The device answers it, then says what htmx would have, which
  // is what row_removed.js re-reads the list on.
  if (guest) {
    document.addEventListener('htmx:beforeRequest', function (event) {
      const detail = /** @type {CustomEvent} */ (event).detail || {};
      const path = detail.requestConfig?.path || '';
      if (detail.requestConfig?.verb !== 'post' || !path) return;
      const target = new URL(path, window.location.origin);
      const write = core.readWrite(writeUrls, target.pathname, new URLSearchParams());
      if (!write || write.act !== 'remove') return;
      event.preventDefault();
      doWrite(write).then(function (response) {
        document.dispatchEvent(
          new CustomEvent('htmx:afterRequest', {
            detail: { elt: detail.elt, target: detail.target, xhr: detail.xhr, successful: response.ok },
          })
        );
      });
    });
  }

  // -------------------------------------------------------------------
  // Moving into the account
  // -------------------------------------------------------------------

  /** Post this account's rows, one at a time, and drop what is settled. */
  async function moveRows() {
    const account = window.pwaDb.context().user_id || '';
    const mine = account || NO_ACCOUNT;
    const rows = (await allRows())
      .filter((row) => row.claimed_by === null || row.claimed_by === mine)
      .sort((a, b) => a.saved_at - b.saved_at);
    if (!rows.length) return;
    // All claimed before the first is sent, so a sign-out half way leaves
    // nothing of this reader's for the next.
    for (const row of rows) await window.pwaDb.put(STORE, { ...row, claimed_by: mine });
    let moved = 0;
    let full = false;
    for (const row of rows) {
      // `account` is this page's reader. Another tab may have signed in as
      // somebody else since, and the server refuses a row that is not theirs.
      const response = await orOffline(
        postRows(config.import || '', [row], { key: row.id, account: account })
      );
      if (!response) break;
      const json = (response.headers.get('Content-Type') || '').includes('json');
      const outcome = core.moveOutcome(response.status, json);
      if (outcome === 'later') break;
      await window.pwaDb.delete(STORE, row.id);
      if (outcome === 'moved') moved += 1;
      if (outcome === 'full') full = true;
    }
    if (moved) {
      window.pwaTelemetry?.emit('map.favourite.device_saves_moved', { count: moved });
      document.dispatchEvent(new CustomEvent(CHANGED));
      document.body.dispatchEvent(new CustomEvent('region-pin-changed', { bubbles: true }));
    }
    // The banner every page has: a sign-in can land on one with no map.
    if (full && window.MapSheet?.toast) window.MapSheet.toast(STRINGS.full);
    else if (full) window.pwaMutationQueue?.announce(STRINGS.full);
  }

  /** @type {?Promise<void>} */
  let moving = null;

  /** @returns {Promise<void>} */
  function move() {
    if (guest || !config.import || !storeReady()) return Promise.resolve();
    if (moving) return moving;
    const locks = navigator.locks;
    const run = locks
      ? Promise.resolve(locks.request(LOCK, { ifAvailable: true }, (lock) => (lock ? moveRows() : undefined)))
      : moveRows();
    moving = run
      .catch(function () {})
      .then(function () {
        moving = null;
      });
    return moving;
  }

  window.pwaSavedPlaces = Object.freeze({
    onDevice: () => guest,
    request: request,
    enqueue: enqueue,
    load: load,
    list: list,
    removeUrl: (/** @type {string} */ id) => writeUrls.remove.replace('__UUID__', id),
    move: move,
  });

  if (!guest) {
    window.addEventListener('online', move);
    // Once the page has loaded: on the map this file runs ahead of db.js.
    if (document.readyState === 'complete') move();
    else window.addEventListener('load', move);
  }
})();
