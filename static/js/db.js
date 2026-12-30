/*
 * static/js/db.js — Minimal IndexedDB wrapper for the Snowdesk PWA (SNOW-375).
 *
 * Spec §3.8, §7.2. The base layer every subsequent client-side spec
 * item builds on (mutation queue SNOW-376, event buffer SNOW-385, cached
 * favourites SNOW-418). One IndexedDB database per app; five object
 * stores declared up front so a schema bump only fires when the store
 * namespace itself changes.
 *
 * Object stores (spec §7.2)
 * -------------------------
 *   queue:mutations  pending mutations for SNOW-376 (autoIncrement id)
 *   queue:events     telemetry buffer for SNOW-385 (autoIncrement id)
 *   meta:sync        last-sync timestamps per resource (keyPath: 'resource')
 *   meta:app         install timestamps, first-launch flags, opt-in/out,
 *                    and (SNOW-482) the persisted sync/freshness clocks
 *                    (keyPath: 'key')
 *   data:favourites  cached favourites + region rating,
 *                     for offline reads (SNOW-418; keyPath: 'uuid')
 *   log:sync         rolling record of recent real (un-cached) server
 *                     round-trips, trimmed to the newest 100 rows
 *                     (SNOW-482; autoIncrement id)
 *   data:map_overlays cached favourites / community-reports GeoJSON for
 *                     the map's offline overlay toggles (SNOW-492;
 *                     keyPath: 'key', one row per resource)
 *   log:debug        rolling diagnostic trace of the page-side and
 *                     service-worker decisions the map's silent
 *                     fallbacks would otherwise swallow, trimmed to the
 *                     newest 500 rows (SNOW-812; autoIncrement id)
 *   data:panel_rows  the rendered rows of a map UGC panel, kept so the
 *                     panel can repaint itself offline (SNOW-661;
 *                     keyPath: 'key', one row per panel)
 *   log:download_runs one entry per pinned download run — its stages and
 *                     every request that failed — kept whether or not the
 *                     debug log is recording, newest five per area
 *                     (SNOW-1582; autoIncrement id, index 'areaId')
 *   data:*           reserved namespace for further cached server-data
 *                     copies; added on demand by consumers.
 *
 * Reset Required
 * --------------
 * A migration that throws or times out puts the app in the terminal
 * "Reset Required" state: pwaDb.open() returns a rejected promise for
 * the rest of the session, pwaDb.isResetRequired() flips to true, and
 * the full-screen #pwa-reset-required overlay is revealed. That overlay
 * carries data-pwa-reset-trigger (and skip-confirm) so the existing
 * SNOW-378 pwa_reset.js wipe runs when the user taps "Reset now".
 *
 * Deliberately NOT idb / dexie / similar
 * --------------------------------------
 * The whole file is ~250 lines including copy-pasted comments; a
 * third-party wrapper would triple the bundle for zero functional gain.
 * The Promise-wrapping pattern is well-worn — every IDBRequest is
 * lifted into a Promise in the private ``_req`` helper.
 */

(function () {
  'use strict';

  const DB_NAME = 'snowdesk-pwa-v1';
  // Schema version. Bump when you add / rename / remove an object store,
  // AND add the corresponding upgrade branch in _runMigrations below.
  //
  // v2 (SNOW-418): added 'data:favourites' — the first consumer of the
  // reserved data:* namespace, caching each favourite's roster/card
  // record so the favourites surface can repaint offline.
  // v3 (SNOW-482): added 'log:sync' — a rolling record of real server
  // round-trips backing the manage-page sync-log panel.
  // v4 (SNOW-492): added 'data:map_overlays' — cached favourites /
  // community-reports GeoJSON so the map's overlay toggles keep working
  // offline (map_overlay_offline_cache.js).
  // v5 (SNOW-812): added 'log:debug' — the on-device diagnostic trace
  // backing the debug-log panel (debug_log.js). Created for every client
  // at v5 regardless of the debug_log waffle flag: the store is a schema
  // fact, and gating its CREATION on a per-user flag would mean two
  // populations running the same DB_VERSION with different schemas, which
  // no later migration could tell apart. Empty costs nothing.
  // v6 (SNOW-661): added 'data:panel_rows' — the rendered rows of a map UGC
  // panel, so the field-observation panel can repaint itself from its last
  // good response instead of reporting a failure the user can do nothing
  // about. See observations_offline.js.
  // v7 (SNOW-973): added 'data:route_bulletins' — one saved route's reading
  // of one day's bulletin, so the map's route detail panel can repaint it
  // off signal. A store of its own rather than another key in
  // 'data:panel_rows', whose rows are one body per PANEL: this is one body
  // per (route, day), and the day in the key is what stops a cached reading
  // being repainted under a date it does not belong to. Its rows carry the
  // response's freshness envelope, which no other data:* row does — a
  // bulletin reading expires where a cached track does not.
  // v8 (SNOW-1062): REMOVED 'data:route_bulletins'. The route detail panel
  // no longer reads the day's bulletin — the day's danger is a map layer
  // (SNOW-979) — so nothing writes or reads the store, and a device that
  // holds rows drops them on upgrade. See RETIRED_STORES.
  // v9 (SNOW-1582): added 'log:download_runs' — each pinned download's own
  // log (download_run_log.js), indexed by 'areaId' so an area's runs are
  // read, and trimmed to the newest five, without walking every area's.
  // The first store with an index, which is why STORES entries may now
  // carry `indexes` and _runMigrations creates a missing one.
  // v10 (SNOW-1760): added 'data:device_saves' — what a guest saves, which
  // lives on the device alone until they sign in (device_saves.js). Not
  // 'queue:mutations': that is cleared when the account changes, and
  // signing in is exactly when these rows must still be here.
  // v11 (SNOW-1761): added 'data:device_routes' — a guest's saved routes, on
  // the same terms. A store of its own: a row carries a whole line.
  const DB_VERSION = 11;

  // Static store definitions (name → createObjectStore options). Any
  // store present here is created by _runMigrations when it is missing.
  // Additions bump DB_VERSION; removals bump it and move the name to
  // RETIRED_STORES below.
  const STORES = Object.freeze({
    'queue:mutations': { keyPath: 'id', autoIncrement: true },
    'queue:events': { keyPath: 'id', autoIncrement: true },
    'meta:sync': { keyPath: 'resource' },
    'meta:app': { keyPath: 'key' },
    // SNOW-418 (v2) — cached favourite roster/card records, keyed by the
    // favourite's uuid so a card update can upsert a single record.
    'data:favourites': { keyPath: 'uuid' },
    // SNOW-482 (v3) — rolling log of real (un-cached) server round-trips,
    // read by the manage-page sync-log panel. Trimmed to newest 100 rows
    // by appendSyncLog below.
    'log:sync': { keyPath: 'id', autoIncrement: true },
    // SNOW-492 (v4) — cached favourites / community-reports GeoJSON for
    // the map's overlay toggles, keyed by resource name ('favourites' /
    // 'community_reports'). See map_overlay_offline_cache.js.
    'data:map_overlays': { keyPath: 'key' },
    // SNOW-812 (v5) — rolling diagnostic trace written by debug_log.js
    // (page) and relayed from sw.js (worker). Trimmed to the newest 500
    // rows by appendDebugLogBatch below.
    'log:debug': { keyPath: 'id', autoIncrement: true },
    // SNOW-661 (v6) — the rendered rows of a map UGC panel, keyed by that
    // panel's key ('observations'). Named for the PANEL rather than for the
    // thing it lists because a row here is a response body, not a record:
    // see observations_offline.js for why the markup is what is kept.
    'data:panel_rows': { keyPath: 'key' },
    // SNOW-1760 (v10) — a guest's saved places, keyed by the device's own
    // uuid. The row's shape is device_saves_core.js's.
    'data:device_saves': { keyPath: 'id' },
    // SNOW-1761 (v11) — a guest's saved routes, likewise. The row's shape is
    // device_routes_core.js's.
    'data:device_routes': { keyPath: 'id' },
    // SNOW-1582 (v9) — one entry per pinned download run, written by
    // download_run_log.js whether or not Record (log:debug) is on. Indexed
    // by the area the run was for; download_run_log.js keeps an area's
    // newest five in the same transaction that writes a sixth.
    'log:download_runs': {
      keyPath: 'id',
      autoIncrement: true,
      indexes: { areaId: { keyPath: 'areaId', unique: false } },
    },
  });

  // Stores a past version created and this one deletes on upgrade. A name
  // stays here for good: a device can skip versions, and whichever version
  // it upgrades from, the store must not survive.
  //
  // SNOW-1062 (v8) — 'data:route_bulletins', SNOW-973's per-(route, day)
  // copy of a route's bulletin reading. The reading is gone, and a stale
  // copy of a forecast is the one kind of row that must not linger.
  const RETIRED_STORES = Object.freeze(['data:route_bulletins']);

  // Session state — single-page-load lifetime.
  let _dbPromise = null;
  // The connection _dbPromise gave, so a lost one is dropped once and a
  // newer one is never dropped in its place.
  let _db = null;
  let _resetRequired = false;
  let _contextCache = null;

  /**
   * Reveal the full-screen Reset Required overlay and flip the internal
   * flag so every subsequent open() is a hard error. Called on
   * migration failure only.
   *
   * Also binds the overlay's CTA to ``window.pwaResetLocalData`` (the
   * SNOW-378 six-step wipe) if it's available. Binding here rather than
   * on page load keeps the reset code path completely inert until the
   * overlay actually needs to fire.
   */
  function _enterResetRequired(reason) {
    _resetRequired = true;
    try {
      console.error('pwa.db.reset_required', reason);
    } catch (_e) {
      // Ignore.
    }
    try {
      const el = document.getElementById('pwa-reset-required');
      if (el) el.classList.remove('hidden');
      const cta = document.getElementById('pwa-reset-required-cta');
      if (cta && typeof window.pwaResetLocalData === 'function') {
        cta.addEventListener('click', (evt) => {
          evt.preventDefault();
          // SNOW-384: forced=true — the user didn't elect to reset, the
          // app forced their hand by entering an unrecoverable state.
          // Reports pwa.reset.forced instead of pwa.reset.user_initiated.
          window.pwaResetLocalData(true).catch(() => window.location.reload());
        });
      }
    } catch (_e) {
      // Overlay markup missing (unlikely in production, but a stale
      // template shouldn't crash the whole page).
    }
  }

  /**
   * Wrap an IDBRequest in a Promise.
   * @param {IDBRequest} req
   * @returns {Promise<any>}
   */
  function _req(req) {
    return new Promise((resolve, reject) => {
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('IDBRequest failed'));
    });
  }

  /**
   * Apply the schema for the requested version. Idempotent — re-running
   * against a DB already at the target version is a no-op because both
   * createObjectStore and deleteObjectStore are guarded by
   * objectStoreNames.contains().
   *
   * SNOW-1582: a store's `indexes` (name → {keyPath, unique}) are created
   * with it, and added to a store that already exists without one — which
   * needs the upgrade transaction, since an index can only be created
   * inside a versionchange transaction on the store it belongs to.
   *
   * @param {IDBDatabase} db
   * @param {IDBTransaction|null} [upgradeTx] The versionchange transaction.
   */
  function _runMigrations(db, upgradeTx) {
    for (const [name, opts] of Object.entries(STORES)) {
      const { indexes, ...storeOpts } = opts;
      let store = null;
      if (!db.objectStoreNames.contains(name)) {
        store = db.createObjectStore(name, storeOpts);
      } else if (indexes && upgradeTx) {
        store = upgradeTx.objectStore(name);
      }
      if (!store || !indexes) continue;
      for (const [indexName, index] of Object.entries(indexes)) {
        if (!store.indexNames.contains(indexName)) {
          store.createIndex(indexName, index.keyPath, { unique: !!index.unique });
        }
      }
    }
    for (const name of RETIRED_STORES) {
      if (db.objectStoreNames.contains(name)) {
        db.deleteObjectStore(name);
      }
    }
  }

  /**
   * SNOW-384: cold-start storage-pressure check. Fire-and-forget — never
   * awaited by ``open()`` callers, since it's diagnostic only and must
   * not add latency to every consumer of the DB.
   *
   * TODO: tighten the heuristic once real eviction cases surface (no
   * ticket filed yet). Today it is deliberately conservative to avoid false
   * positives on ordinary first-ever visits (where zero usage and a
   * modest quota are both completely normal):
   *
   *   - ``quota`` implausibly small for any browser to hand out under
   *     normal conditions (< 5 MB) — most browsers grant a meaningful
   *     fraction of free disk space; a value this low suggests the OS
   *     / browser is under real storage pressure.
   *   - ``usage`` is exactly 0 AND this device has an independent
   *     localStorage marker (``pwa.install.installed_at``, written by
   *     ``pwa_install.js``) proving the PWA was previously installed —
   *     i.e. writes were expected to exist. localStorage and IndexedDB
   *     are evicted somewhat independently, so a surviving localStorage
   *     marker alongside a wiped IndexedDB is a plausible eviction
   *     signal rather than "first visit, nothing written yet".
   */
  function _checkStorageEstimate() {
    try {
      if (!('storage' in navigator) || typeof navigator.storage.estimate !== 'function') {
        return;
      }
      navigator.storage
        .estimate()
        .then((estimate) => {
          const quota = estimate && estimate.quota;
          const usage = estimate && estimate.usage;
          const MIN_PLAUSIBLE_QUOTA_BYTES = 5 * 1024 * 1024;
          const quotaSuspiciouslyLow =
            typeof quota === 'number' && quota > 0 && quota < MIN_PLAUSIBLE_QUOTA_BYTES;
          let hadPriorInstall = false;
          try {
            hadPriorInstall = !!localStorage.getItem('pwa.install.installed_at');
          } catch (_e) {
            // Storage unavailable — treat as no prior-install evidence.
          }
          const usageZeroAfterInstall = hadPriorInstall && usage === 0;
          if (quotaSuspiciouslyLow || usageZeroAfterInstall) {
            try {
              window.pwaTelemetry?.emit('pwa.storage.evicted_probable', {
                quota,
                usage,
              });
            } catch (_e) {
              // Ignore — telemetry must never affect DB open.
            }
          }
        })
        .catch(() => {
          // storage.estimate() rejected — nothing to report.
        });
    } catch (_e) {
      // Non-fatal — this check is diagnostic only.
    }
  }

  /**
   * Open the DB (memoised for the page's lifetime). Rejects immediately
   * if a prior open() failed and put the app in Reset Required state.
   *
   * @returns {Promise<IDBDatabase>}
   */
  function open() {
    if (_resetRequired) {
      return Promise.reject(new Error('reset_required'));
    }
    if (_dbPromise) return _dbPromise;
    if (typeof indexedDB === 'undefined') {
      return Promise.reject(new Error('indexeddb_unavailable'));
    }

    _dbPromise = new Promise((resolve, reject) => {
      let req;
      try {
        req = indexedDB.open(DB_NAME, DB_VERSION);
      } catch (err) {
        _enterResetRequired(err);
        reject(err);
        return;
      }
      req.onupgradeneeded = (evt) => {
        try {
          _runMigrations(evt.target.result, evt.target.transaction);
        } catch (err) {
          // Migration failure — abort the upgrade transaction and put
          // the app in Reset Required state. The onerror below fires
          // once the aborted transaction settles.
          try {
            evt.target.transaction.abort();
          } catch (_e) {
            // Already aborted — ignore.
          }
          _enterResetRequired(err);
        }
      };
      req.onsuccess = () => {
        if (_resetRequired) {
          try {
            req.result.close();
          } catch (_e) {
            // Ignore.
          }
          reject(new Error('reset_required'));
          return;
        }
        // Yield the connection when another connection needs to change the
        // schema version or delete the DB — a real second tab bumping
        // DB_VERSION, or a delete/upgrade elsewhere. Without this, the
        // memoised connection (held open for the whole page lifetime as
        // soon as any consumer reads on load, e.g. the SNOW-376 mutation
        // badge) blocks that other connection's open() indefinitely — it
        // sits on `onblocked` forever. Close and drop the cached promise so
        // the next consumer re-opens cleanly (re-open surfaces a genuine
        // VersionError as Reset Required via onerror, as before).
        req.result.onversionchange = () => {
          try {
            req.result.close();
          } catch (_e) {
            // Already closed — ignore.
          }
          _dbPromise = null;
          _db = null;
        };
        // iOS closes a page's connection when the page has been in the
        // background, and says so here or not at all (see _begin).
        req.result.onclose = () => _drop(req.result);
        _db = req.result;
        // SNOW-384: cold-start storage-pressure check — fire-and-forget,
        // runs once per successful open() (this handler fires exactly
        // once per indexedDB.open() call; _dbPromise memoisation means
        // open() itself is only actually invoked once per page load).
        _checkStorageEstimate();
        resolve(req.result);
      };
      req.onerror = () => {
        // Any open error — corrupt DB, quota exceeded, private-mode
        // blocked — is fatal for this session.
        _enterResetRequired(req.error);
        reject(req.error || new Error('idb_open_failed'));
      };
      req.onblocked = () => {
        // Another tab is holding the DB open at an older version. Do
        // NOT enter Reset Required — the block clears once the other
        // tab closes. Reject with a distinct code so callers can retry.
        reject(new Error('idb_blocked'));
      };
    }).catch((err) => {
      // Ensure a failed open doesn't sit cached — a caller can retry
      // once the block clears (e.g. after the user closes the other tab).
      _dbPromise = null;
      throw err;
    });

    return _dbPromise;
  }

  /**
   * Forget a connection that has gone, so the next open() makes another.
   *
   * @param {IDBDatabase} db
   */
  function _drop(db) {
    if (db !== _db) return;
    _db = null;
    _dbPromise = null;
    try {
      db.close();
    } catch (_e) {
      // Already closed — ignore.
    }
  }

  /**
   * Run `work` on a new transaction, on a new connection if this one has
   * gone.
   *
   * The connection is kept for as long as the page is open, and Safari on
   * iOS can drop it without firing `close`. Every read and write after that
   * failed until a reload, which is what a guest's Weather and Avalanche
   * panels saying "could not be loaded" with a full signal looks like
   * (Hugo's iPhone, 30 Dec 2026). Two signs:
   *
   *   InvalidStateError from transaction()  nothing has started, so read or
   *                                         write, it is safe to do again.
   *   UnknownError from the work            "Connection to Indexed Database
   *                                         server lost". A read is done
   *                                         again; a write may have landed,
   *                                         so its caller is told.
   *
   * @param {string} storeName
   * @param {'readonly'|'readwrite'} mode
   * @param {(tx: IDBTransaction) => Promise<any>} work Uses `tx` at once: a
   *   transaction commits when nothing is asked of it.
   * @returns {Promise<any>}
   */
  async function _begin(storeName, mode, work) {
    const db = await open();
    let tx;
    try {
      tx = db.transaction(storeName, mode);
    } catch (err) {
      if (!err || err.name !== 'InvalidStateError') throw err;
      _drop(db);
      return work((await open()).transaction(storeName, mode));
    }
    try {
      return await work(tx);
    } catch (err) {
      if (!err || err.name !== 'UnknownError') throw err;
      _drop(db);
      if (mode !== 'readonly') throw err;
      return work((await open()).transaction(storeName, mode));
    }
  }

  /**
   * Run one store operation inside a fresh transaction and return the
   * request's result as a Promise.
   *
   * @param {string} storeName
   * @param {'readonly'|'readwrite'} mode
   * @param {(store: IDBObjectStore) => IDBRequest} op
   */
  async function _tx(storeName, mode, op) {
    return _begin(storeName, mode, (tx) => new Promise((resolve, reject) => {
      const store = tx.objectStore(storeName);
      const req = op(store);
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => reject(req.error || new Error('IDBRequest failed'));
      tx.onabort = () =>
        reject(tx.error || new Error('IDBTransaction aborted'));
    }));
  }

  async function get(store, key) {
    return _tx(store, 'readonly', (s) => s.get(key));
  }

  async function put(store, value) {
    return _tx(store, 'readwrite', (s) => s.put(value));
  }

  /**
   * Read one row, transform it, and write the result back — all inside a
   * SINGLE `readwrite` transaction (SNOW-959).
   *
   * ## Why this exists
   *
   * `get()` then `put()` is two transactions with a gap between them, and
   * a row holding an ARRAY turns that gap into lost writes. Three
   * independent functions each read the whole of `meta:app`'s
   * `basemap.regions` / `basemap.customAreas`, change one entry in a copy,
   * and write the copy back: `offline_audit.js`'s `stampAreaContent`,
   * `map_basemap_downloads.js`'s `_stampAreaContent`, and
   * `map_region_download.js`'s `_stampRegionContent`. Until SNOW-950/953
   * only the map page ever wrote those rows; now `/offline/` writes them
   * too, and both pages are `SHELL_PAGES` a user can have open at once. A
   * region refreshed from the map's roundel while another tab taps Update
   * on a different area meant both reads saw the same array and the second
   * `put()` silently discarded the first area's change.
   *
   * IndexedDB already has the fix: transactions with overlapping scope and
   * at least one `readwrite` are serialised by the browser, across every
   * connection to the database — other tabs included. Reading and writing
   * on the SAME transaction therefore makes the pair atomic with no lock,
   * no version column and no retry loop. Two concurrent stamps queue
   * instead of interleaving.
   *
   * ## `mutate` MUST be synchronous
   *
   * Not a style preference — the correctness condition. An IndexedDB
   * transaction commits as soon as control returns to the event loop with
   * no request outstanding on it, so a `mutate` that awaits anything hands
   * back a transaction that has already closed, and the `put` throws
   * `TransactionInactiveError`. Every caller's transform is a pure
   * rearrangement of what it just read, which is the only shape this
   * helper supports and the only shape it needs to.
   *
   * @param {string} storeName
   * @param {IDBValidKey} key
   * @param {(current: any) => any} mutate Receives the stored row, or
   *   `undefined` when the key is absent. Return the row to write, or
   *   `undefined` to leave the row untouched and commit nothing — the
   *   "nothing here matched, don't rewrite the array" case all three
   *   stampers have. A throw aborts the transaction and rejects.
   * @returns {Promise<any>} The written row, or the unchanged current row
   *   when `mutate` returned `undefined`.
   */
  async function readModifyWrite(storeName, key, mutate) {
    return _begin(storeName, 'readwrite', (tx) => new Promise((resolve, reject) => {
      const store = tx.objectStore(storeName);
      const readReq = store.get(key);
      readReq.onerror = () =>
        reject(readReq.error || new Error('IDBRequest failed'));
      readReq.onsuccess = () => {
        let next;
        try {
          next = mutate(readReq.result);
        } catch (err) {
          // The read has already happened on this transaction; aborting
          // is what keeps a half-applied change from committing.
          try {
            tx.abort();
          } catch (_e) {
            // Already settling — `tx.onabort` below still rejects.
          }
          reject(err);
          return;
        }
        if (next === undefined) {
          resolve(readReq.result);
          return;
        }
        const writeReq = store.put(next);
        writeReq.onerror = () =>
          reject(writeReq.error || new Error('IDBRequest failed'));
        writeReq.onsuccess = () => resolve(next);
      };
      tx.onabort = () => reject(tx.error || new Error('IDBTransaction aborted'));
    }));
  }

  async function del(store, key) {
    return _tx(store, 'readwrite', (s) => s.delete(key));
  }

  async function count(store) {
    return _tx(store, 'readonly', (s) => s.count());
  }

  async function clear(store) {
    return _tx(store, 'readwrite', (s) => s.clear());
  }

  /**
   * Read up to ``limit`` entries from a store (all if limit is unset).
   * IDBObjectStore.getAll accepts null for "no query", and a numeric
   * count as the second argument.
   */
  async function getAll(storeName, limit) {
    return _begin(storeName, 'readonly', (tx) => new Promise((resolve, reject) => {
      const req = tx.objectStore(storeName).getAll(null, limit || undefined);
      req.onsuccess = () => resolve(req.result || []);
      req.onerror = () => reject(req.error || new Error('getAll failed'));
    }));
  }

  // -------------------------------------------------------------------
  // log:* ring-buffer helpers — SNOW-482 (log:sync), SNOW-812 (log:debug)
  //
  // Both stores are autoIncrement ring buffers: append a row, trim the
  // oldest away, read the newest back. IDBObjectStore.getAll(query, count)
  // returns the LOWEST keys first, which is the wrong end for both of
  // those — trimming and reading both walk a cursor instead.
  //
  // SNOW-812 generalised the pair over a store name rather than copying
  // forty lines of cursor plumbing for a second, identically-shaped log.
  // ``appendSyncLog``/``getSyncLog`` stay as the named SNOW-482 surface;
  // the debug log adds a batched appender because it writes in bursts.
  // -------------------------------------------------------------------

  const SYNC_LOG_MAX_ROWS = 100;
  // Deliberately larger than log:sync's 100. A debug session is a burst —
  // one map load with the trace on emits well over a hundred lines — and a
  // buffer that has already discarded the boot sequence by the time the
  // user opens the panel would answer none of the questions it exists for.
  const DEBUG_LOG_MAX_ROWS = 500;

  /**
   * Delete the oldest rows in ``storeName`` until at most ``maxRows``
   * remain. Ascending cursor order visits the lowest (oldest)
   * autoIncrement ids first.
   *
   * @param {string} storeName
   * @param {number} maxRows
   * @returns {Promise<void>}
   */
  async function _trimLog(storeName, maxRows) {
    return _begin(storeName, 'readwrite', (tx) => new Promise((resolve, reject) => {
      const store = tx.objectStore(storeName);
      const countReq = store.count();
      countReq.onsuccess = () => {
        const excess = countReq.result - maxRows;
        if (excess <= 0) {
          resolve();
          return;
        }
        let deleted = 0;
        const cursorReq = store.openCursor();
        cursorReq.onsuccess = (evt) => {
          const cursor = evt.target.result;
          if (!cursor || deleted >= excess) {
            resolve();
            return;
          }
          cursor.delete();
          deleted += 1;
          cursor.continue();
        };
        cursorReq.onerror = () => reject(cursorReq.error || new Error('trim cursor failed'));
      };
      countReq.onerror = () => reject(countReq.error || new Error('count failed'));
      tx.onabort = () => reject(tx.error || new Error('IDBTransaction aborted'));
    }));
  }

  /**
   * Append one row to the ``log:sync`` store, then trim to the newest
   * ``SYNC_LOG_MAX_ROWS``.
   *
   * @param {object} entry - row to store; must not set ``id`` (autoIncrement).
   * @returns {Promise<void>}
   */
  async function appendSyncLog(entry) {
    await put('log:sync', entry);
    await _trimLog('log:sync', SYNC_LOG_MAX_ROWS);
  }

  /**
   * Append many rows to the ``log:debug`` store in ONE transaction, then
   * trim to the newest ``DEBUG_LOG_MAX_ROWS`` (SNOW-812).
   *
   * Batched because the debug log's whole point is to record the bursts a
   * single map load emits. A per-row ``put()`` + trim, the shape
   * ``appendSyncLog`` uses for its handful of round-trips a session, would
   * open two transactions per line and make the instrumentation itself the
   * slowest thing on the page — which would change the behaviour being
   * traced. One transaction per flush, one trim after it.
   *
   * @param {Array<object>} entries - rows to store; none may set ``id``.
   * @returns {Promise<void>}
   */
  async function appendDebugLogBatch(entries) {
    if (!entries || entries.length === 0) return;
    await _begin('log:debug', 'readwrite', (tx) => new Promise((resolve, reject) => {
      const store = tx.objectStore('log:debug');
      for (const entry of entries) store.add(entry);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error || new Error('appendDebugLogBatch failed'));
      tx.onabort = () => reject(tx.error || new Error('IDBTransaction aborted'));
    }));
    await _trimLog('log:debug', DEBUG_LOG_MAX_ROWS);
  }

  /**
   * Read up to ``limit`` rows from ``log:debug``, newest first.
   *
   * @param {number} [limit]
   * @returns {Promise<Array<object>>}
   */
  function getDebugLog(limit) {
    return _readLogNewestFirst('log:debug', limit || DEBUG_LOG_MAX_ROWS);
  }

  /**
   * Empty the ``log:debug`` store outright (SNOW-812) — the panel's
   * "Clear" control, and what switching recording off calls so a device
   * doesn't carry a stale trace around indefinitely.
   *
   * @returns {Promise<void>}
   */
  async function clearDebugLog() {
    return _begin('log:debug', 'readwrite', (tx) => new Promise((resolve, reject) => {
      tx.objectStore('log:debug').clear();
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error || new Error('clearDebugLog failed'));
      tx.onabort = () => reject(tx.error || new Error('IDBTransaction aborted'));
    }));
  }

  /**
   * Read up to ``limit`` rows from ``log:sync``, newest first.
   *
   * @param {number} [limit]
   * @returns {Promise<Array<object>>}
   */
  function getSyncLog(limit) {
    return _readLogNewestFirst('log:sync', limit || SYNC_LOG_MAX_ROWS);
  }

  /**
   * Read up to ``max`` rows from ``storeName``, newest first. A
   * descending cursor visits the highest (newest) autoIncrement ids
   * first.
   *
   * @param {string} storeName
   * @param {number} max
   * @returns {Promise<Array<object>>}
   */
  async function _readLogNewestFirst(storeName, max) {
    return _begin(storeName, 'readonly', (tx) => new Promise((resolve, reject) => {
      const store = tx.objectStore(storeName);
      const results = [];
      const cursorReq = store.openCursor(null, 'prev');
      cursorReq.onsuccess = (evt) => {
        const cursor = evt.target.result;
        if (!cursor || results.length >= max) {
          resolve(results);
          return;
        }
        results.push(cursor.value);
        cursor.continue();
      };
      cursorReq.onerror = () =>
        reject(cursorReq.error || new Error(`read ${storeName} failed`));
    }));
  }

  // -------------------------------------------------------------------
  // 8-field envelope context helper (spec §16.1)
  //
  // Consumers (telemetry, mutation queue) call ``context()`` to build
  // the fixed context every event / mutation carries. Cached for the
  // page's lifetime — the values are immutable within a page load.
  // -------------------------------------------------------------------

  function _readMeta(name) {
    try {
      const el = document.querySelector(`meta[name="${name}"]`);
      return el ? el.getAttribute('content') || null : null;
    } catch (_e) {
      return null;
    }
  }

  /**
   * Draw 16 bytes of CSPRNG entropy and hex-encode them. Used as a
   * fallback session_id generator on runtimes without
   * ``crypto.randomUUID`` (older mobile Safari). Deliberately avoids
   * ``Math.random`` — CodeQL flags it as insecure in identity-adjacent
   * contexts and there's no legitimate use of it here.
   */
  function _randomHex() {
    const bytes = new Uint8Array(16);
    crypto.getRandomValues(bytes);
    let out = '';
    for (let i = 0; i < bytes.length; i++) {
      out += bytes[i].toString(16).padStart(2, '0');
    }
    return out;
  }

  function _sessionId() {
    // Tab-scoped random identifier; regenerates on tab close.
    try {
      const KEY = 'pwa.telemetry.session_id';
      const existing = sessionStorage.getItem(KEY);
      if (existing) return existing;
      const uuid =
        typeof crypto !== 'undefined' && crypto.randomUUID
          ? crypto.randomUUID()
          : _randomHex();
      sessionStorage.setItem(KEY, uuid);
      return uuid;
    } catch (_e) {
      // Safari private-mode: sessionStorage throws on set. Fall back
      // to a per-page-load random value — telemetry still groups by
      // this key within a single page but not across reloads.
      try {
        return 'anon-' + _randomHex();
      } catch (_e2) {
        // No crypto either — return a fixed sentinel so telemetry
        // doesn't crash. Distinct per-tab identity is lost; the shared
        // sentinel is caught by the "unknown user_id" branch downstream.
        return 'anon-unavailable';
      }
    }
  }

  function _platform() {
    try {
      const ua = navigator.userAgent || '';
      if (/iPad|iPhone|iPod/.test(ua)) return 'ios';
      if (/Android/.test(ua)) return 'android';
      return 'web';
    } catch (_e) {
      return 'web';
    }
  }

  function _installState() {
    try {
      if (
        window.matchMedia &&
        window.matchMedia('(display-mode: standalone)').matches
      ) {
        return 'standalone';
      }
      // iOS Safari legacy affordance.
      if (typeof navigator !== 'undefined' && navigator.standalone === true) {
        return 'standalone';
      }
      return 'browser';
    } catch (_e) {
      return 'browser';
    }
  }

  function _swState() {
    try {
      if (!('serviceWorker' in navigator)) return 'none';
      const ctrl = navigator.serviceWorker.controller;
      if (ctrl) return 'activated';
      // Registration exists but no controller yet → installing.
      return 'none';
    } catch (_e) {
      return 'none';
    }
  }

  function _connection() {
    try {
      const c =
        navigator.connection ||
        navigator.mozConnection ||
        navigator.webkitConnection;
      if (c && c.effectiveType) return c.effectiveType;
      return 'unknown';
    } catch (_e) {
      return 'unknown';
    }
  }

  function context() {
    if (_contextCache) return _contextCache;
    _contextCache = Object.freeze({
      session_id: _sessionId(),
      user_id: _readMeta('pwa-user-id'),
      client_version: _readMeta('pwa-app-version') || '',
      platform: _platform(),
      install_state: _installState(),
      sw_state: _swState(),
      connection: _connection(),
    });
    return _contextCache;
  }

  function isResetRequired() {
    return _resetRequired;
  }

  // -------------------------------------------------------------------
  // Public surface
  // -------------------------------------------------------------------
  Object.defineProperty(window, 'pwaDb', {
    value: Object.freeze({
      open,
      get,
      put,
      readModifyWrite,
      delete: del,
      getAll,
      count,
      clear,
      appendSyncLog,
      getSyncLog,
      appendDebugLogBatch,
      getDebugLog,
      clearDebugLog,
      context,
      isResetRequired,
      // Exposed for tests + doc reference. Do not mutate.
      DB_NAME,
      DB_VERSION,
      STORE_NAMES: Object.freeze(Object.keys(STORES)),
    }),
    writable: false,
    configurable: false,
  });
})();
