// @ts-check
/*
 * static/js/device_routes.js — a guest's saved routes, on their device
 * (SNOW-1761, docs/decisions/a-guests-saves-live-on-the-device.md).
 *
 * Publishes `window.pwaSavedRoutes`:
 *
 *   onDevice()              whether this reader's routes are kept here
 *   saveTour(feature)       keep an SAC tour, once
 *   saveLine(line)          keep a line drawn on the map
 *   saveFile(file)          keep a GPX file, once (SNOW-1762)
 *   savePending()           keep the route carried over from the GPX Explorer
 *   list()                  the guest's rows, newest first
 *   remove(id)              drop one
 *   feed(url)               in place of `fetch` for `routes:geojson`
 *   request(url, init)      in place of `fetch` for a rename or a delete
 *   terrain(id)             the point card's rows for one of them
 *
 * FOR AN ACCOUNT `feed` and `request` are `fetch`, and nothing is kept.
 * FOR A GUEST a row holds the whole route as the server described it
 * (device_routes_core.js), so the map, the panel and the list read it with
 * or without a signal. A rename and a delete are answered here with the
 * status the server gives, so their callers have one path.
 *
 * A followed link, and a file carried over from the GPX Explorer, are the
 * session's and not the device's: `#map`'s `data-routes-eligible` says there
 * is one, and `feed` then asks the server too. Saving the Explorer's takes it
 * out of the session once the device has it.
 *
 * A GPX FILE is read by the server, so saving one needs a signal. The device
 * keeps the server's signed reading and not the file.
 *
 * DESCRIBED AGAIN. The Feature is what the server drew on the day, for the
 * script of the day. A row described for another version of the app, or not
 * at all (a line saved with no signal), is asked about again on the next
 * page load with a signal, one at a time.
 *
 * SIGNING IN moves the rows into the account, as device_store.js says.
 *
 * Loaded on every page after device_saves.js, because signing in can land on
 * any of them. The addresses and words come from the `{% device_routes %}`
 * tag; without it every call goes to the server.
 */
(function deviceRoutesInit() {
  'use strict';

  const STORE = 'data:device_routes';
  const CHANGED = 'snowdesk:routes-changed';

  const core = window.pwaDeviceRoutesCore;
  const device = window.pwaDeviceStore;
  const config = document.getElementById('device-routes-template')?.dataset || {};
  const guest = config.onDevice === 'true';
  const limit = Number(config.limit) || 0;

  const STRINGS = self.pwaStrings.read('device-routes-strings-template', {
    full: "You've reached your saved-route limit. Delete one to save another.",
    saved: 'Route saved.',
  });

  /** @returns {string} The app version a row is described for. */
  function build() {
    return window.pwaDb.context().client_version || 'unknown';
  }

  /** @returns {Promise<any[]>} Every row, a guest's and a claimed one. */
  async function allRows() {
    return (await window.pwaDb.getAll(STORE)) || [];
  }

  /** @returns {Promise<any[]>} The guest's rows, newest first. */
  async function list() {
    if (!guest) return [];
    await device.loaded();
    if (!device.ready()) return [];
    return core.guestRows(await allRows());
  }

  /**
   * Keep a row, unless one stands for it or the limit is reached.
   *
   * @param {(stamp: {id: string, now: number, build: string}) => any} make
   * @param {(rows: any[]) => any} [held]
   * @returns {Promise<{status: 'saved'|'full'|'failed', row: any, told: boolean}>}
   *   `told`: the reader has just read where a guest's saves are kept, so
   *   the caller says nothing over it.
   */
  async function save(make, held) {
    if (!guest || !device.ready()) return { status: 'failed', row: null, told: false };
    const result = await device.inTurn(async function () {
      const rows = core.guestRows(await allRows());
      const already = held ? held(rows) : null;
      if (already) return { status: 'saved', row: already };
      if (rows.length >= limit) return { status: 'full', row: null };
      const row = make({ id: crypto.randomUUID(), now: Date.now(), build: build() });
      await window.pwaDb.put(STORE, row);
      return { status: 'saved', row: row };
    });
    const told = !!result.row && !!(await window.pwaSavedPlaces?.tellOnce());
    return /** @type {any} */ ({ ...result, told: told });
  }

  /** @param {any} feature An unsaved tour's. */
  function saveTour(feature) {
    return save(
      (stamp) => core.tourRow(feature, stamp),
      (rows) => core.heldTour(rows, String(feature.properties.tour_uuid || ''))
    );
  }

  /** @param {any} line `device_routes_core.js` lineRow's. */
  function saveLine(line) {
    return save((stamp) => core.lineRow(line, stamp));
  }

  /**
   * Have the server read a file, or something it has read before.
   *
   * @param {Record<string, string|File>} fields `routes:device_file`'s.
   * @returns {Promise<Response>}
   */
  function postFile(fields) {
    const body = new FormData();
    for (const [name, value] of Object.entries(fields)) body.append(name, value);
    return fetch(config.file || '', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'X-CSRFToken': device.csrfToken() },
      body: body,
    });
  }

  /**
   * @param {Record<string, string|File>} fields
   * @returns {Promise<{status: 'saved'|'full'|'failed'|'refused', row: any,
   *   told: boolean, http: number, notice: string, entry: string}>} `http`: the server's
   *   status, for a file it refused. `notice`: what it says of this one.
   *   `entry`: the session's name for a pending one.
   */
  async function read(fields) {
    const response = await postFile(fields);
    if (!response.ok) {
      return { status: 'refused', row: null, told: false, http: response.status, notice: '', entry: '' };
    }
    const answer = await response.json();
    const saved = await save(
      (stamp) => core.fileRow(answer, stamp),
      (rows) => core.heldTrack(rows, answer.track)
    );
    return {
      ...saved,
      http: response.status,
      notice: answer.notice || '',
      entry: answer.entry || '',
    };
  }

  /** @param {File} file The chosen .gpx file. */
  function saveFile(file) {
    return read({ file: file });
  }

  /**
   * Keep the GPX Explorer's route, then say so and let the session's go: that
   * one by name, since another tab may have carried a second over. One left
   * behind by a lost request goes by itself within the hour.
   */
  async function savePending() {
    const saved = await read({ pending: '1' });
    if (!saved.row) return saved;
    await postFile({ drop: saved.entry }).catch(function () {});
    window.pwaTelemetry?.emit('map.route.claimed', {});
    document.dispatchEvent(new CustomEvent(CHANGED, { detail: null }));
    if (saved.notice || !saved.told) window.MapSheet?.toast(saved.notice || STRINGS.saved);
    return saved;
  }

  // -------------------------------------------------------------------
  // In place of fetch
  // -------------------------------------------------------------------

  /** @returns {boolean} Whether the session holds a route the server draws. */
  function followed() {
    return document.getElementById('map')?.dataset.routesEligible === 'true';
  }

  /**
   * The routes the session holds, or with no signal those it last drew.
   *
   * @param {string} url
   * @returns {Promise<any[]>}
   */
  async function sessionFeatures(url) {
    if (!followed()) return [];
    const response = await device.orOffline(fetch(url));
    // 403 is the server's word for "none any more".
    if (response) return response.ok ? (await response.json()).features || [] : [];
    const held = await window.pwaMapOverlayCache?.getOverlay('routes');
    return (held?.features || []).filter(
      (/** @type {any} */ feature) => feature?.properties && !feature.properties.on_device
    );
  }

  /**
   * @param {string} url
   * @returns {Promise<Response>}
   */
  async function feed(url) {
    if (!guest) return fetch(url);
    const [rows, others] = await Promise.all([list(), sessionFeatures(url)]);
    return new Response(JSON.stringify(core.feedOf(rows, others)), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }

  /**
   * @param {string} id
   * @param {(row: any) => Promise<void>} work
   * @returns {Promise<boolean>} Whether the row was there.
   */
  function change(id, work) {
    return device.inTurn(async function () {
      const row = core.guestRows(await allRows()).find((/** @type {any} */ each) => each.id === id);
      if (row) await work(row);
      return !!row;
    });
  }

  /**
   * @param {string} id
   * @returns {Promise<boolean>} Whether it was there.
   */
  function remove(id) {
    return change(id, (row) => window.pwaDb.delete(STORE, row.id));
  }

  /**
   * @param {string} url
   * @param {RequestInit} [init]
   * @returns {Promise<Response>}
   */
  async function request(url, init) {
    const path = new URL(url, window.location.origin).pathname;
    const rename = guest && core.idIn(config.rename || '', path);
    if (rename) {
      const name = new URLSearchParams(String(init?.body || '')).get('name') || '';
      const done = await change(rename, (row) => window.pwaDb.put(STORE, core.renamed(row, name)));
      return new Response('', { status: done ? 200 : 404 });
    }
    const gone = guest && core.idIn(config.remove || '', path);
    if (gone) return new Response('', { status: (await remove(gone)) ? 200 : 404 });
    return window.pwaSavedPlaces ? window.pwaSavedPlaces.request(url, init) : fetch(url, init);
  }

  // -------------------------------------------------------------------
  // What the server says of a route
  // -------------------------------------------------------------------

  /**
   * @param {string} url
   * @param {object} body
   * @param {string} [key] An Idempotency-Key.
   * @returns {Promise<Response>}
   */
  function postJson(url, body, key) {
    /** @type {Record<string, string>} */
    const headers = { 'Content-Type': 'application/json', 'X-CSRFToken': device.csrfToken() };
    if (key) headers['Idempotency-Key'] = key;
    return fetch(url, {
      method: 'POST',
      credentials: 'same-origin',
      headers: headers,
      body: JSON.stringify(body),
    });
  }

  /**
   * @param {any} row
   * @returns {Promise<Response>}
   */
  function ask(row) {
    if (row.kind === 'file') return postFile({ track: row.track });
    if (row.kind === 'line') return postJson(config.preview || '', { points: row.points });
    const url = (config.tour || '').replace('__UUID__', encodeURIComponent(row.ref));
    return fetch(url + '?sample=1', { credentials: 'same-origin' });
  }

  /** Describe again every row whose Feature is not this build's. */
  async function describe() {
    if (!guest || !device.ready()) return;
    const now = build();
    let changed = false;
    for (const row of (await list()).filter((each) => each.build !== now)) {
      const response = await device.orOffline(ask(row));
      // A tour that has gone, or a line or track no longer accepted: what is held
      // is all there will be, so it is not asked about again.
      const gone = response && (response.status === 404 || response.status === 400);
      if (!response || (!response.ok && !gone)) break;
      const feature = gone ? null : (await response.json()).feature;
      await change(row.id, (held) => window.pwaDb.put(STORE, core.described(held, feature, now)));
      changed = changed || !!feature;
    }
    if (changed) document.dispatchEvent(new CustomEvent(CHANGED, { detail: null }));
  }

  /**
   * @param {any} row
   * @returns {Promise<Response>}
   */
  function askTerrain(row) {
    if (row.kind === 'file') return postFile({ track: row.track, rows: '1' });
    if (row.kind === 'line') {
      return postJson(config.preview || '', { points: row.points, rows: true });
    }
    return fetch((config.tourTerrain || '').replace('__UUID__', encodeURIComponent(row.ref)));
  }

  /**
   * The terrain rows behind the point card, for a route kept here.
   *
   * @param {string} id
   * @returns {Promise<any[]>} Empty when they cannot be read.
   */
  async function terrain(id) {
    const row = (await list()).find((each) => each.id === id);
    if (!row) return [];
    const response = await askTerrain(row);
    if (!response.ok) return [];
    const body = await response.json();
    return Array.isArray(body.rows) ? body.rows : [];
  }

  // -------------------------------------------------------------------
  // Moving into the account
  // -------------------------------------------------------------------

  /** Whether this move made a trip: a file with times is one (SNOW-1762). */
  let madeTrip = false;

  /**
   * @param {Response} response
   * @returns {Promise<string>}
   */
  async function outcome(response) {
    let error = '';
    if (response.ok) {
      const body = await response.clone().json().catch(() => null);
      madeTrip = madeTrip || body?.trip === true;
    } else if (response.status === 409) {
      const body = await response.json().catch(() => null);
      error = String(body?.error || '');
    }
    return core.moveOutcome(response.status, error);
  }

  const move = guest || !config.import
    ? () => Promise.resolve()
    : device.mover({
      store: STORE,
      send: (row, account) => postJson(config.import || '', core.payload(row, account), row.id),
      outcome: outcome,
      settled: function (result) {
        if (result.moved) {
          window.pwaTelemetry?.emit('map.route.device_routes_moved', { count: result.moved });
          document.dispatchEvent(new CustomEvent(CHANGED, { detail: { uploaded: true } }));
        }
        if (madeTrip) document.dispatchEvent(new CustomEvent('snowdesk:trips-changed'));
        madeTrip = false;
        if (result.full) device.refused(STRINGS.full);
      },
    });

  window.pwaSavedRoutes = Object.freeze({
    onDevice: () => guest,
    saveTour: saveTour,
    saveLine: saveLine,
    saveFile: saveFile,
    savePending: savePending,
    list: list,
    remove: remove,
    feed: feed,
    request: request,
    terrain: terrain,
    describe: describe,
    move: move,
  });

  if (guest) {
    const start = function () {
      describe().catch(function () {});
    };
    window.addEventListener('online', start);
    if (document.readyState === 'complete') start();
    else window.addEventListener('load', start);
  }
})();
