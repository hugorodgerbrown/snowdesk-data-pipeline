/*
 * static/js/download_run_log.js — every pinned download keeps its own log
 * (SNOW-1582).
 *
 * "Download failed. Check your connection" used to show for almost every
 * cause, and nothing on the device could say which. This module holds the
 * log of each run while it runs and writes it to IndexedDB's
 * `log:download_runs` store (db.js v9) as each stage ends, whether or not
 * the debug log's Record is on. The entry's shape and every rule about it
 * are `download_run_log_core.js`'s; this file is the state and the I/O.
 *
 * ## Who writes
 *
 * `runPinnedDownload` and `repairPinnedDownload` (map_basemap_downloads.js)
 * begin a run for their area; `syncArea` begins one for a Sync, and the
 * repairs it makes inside join it rather than starting their own — one
 * press, one entry. The runner (basemap_download_runner.js) writes the
 * stages; the fetches outside the worker (the tile list, the basemap
 * documents, the content plan) report through `fetchFailed`.
 *
 * Every call names its area, except `fetchFailed`'s, which may not know
 * it: the content plan is assembled from a blob, not an id. Only one
 * pinned run holds the page at a time (`pinnedDownloadBusy`), so a report
 * with no area goes to the run begun most recently.
 *
 * ## Five per area, trimmed atomically
 *
 * The first write of a run adds it and deletes all but the area's newest
 * five in the same transaction, so a reader never sees six or a gap.
 *
 * ## Failed and stopped runs reach Sentry
 *
 * A run that ends failed sends one critical `pwa.download.failed` event
 * (`window.pwaTelemetry`).
 *
 * ## Stopped runs, and the heartbeat
 *
 * The page writing a run stamps `updatedAt` on every write and, while the
 * run is in progress, every `HEARTBEAT_MS` (15 s). A reader calls a
 * `running` entry `stopped` only once that heartbeat has been quiet for
 * `STALE_AFTER_MS` (two minutes; `readEntry` in the core): the page closed
 * or the device suspended it. A run another tab is still writing has a
 * fresh heartbeat and reads as running. The first page to find a stale one
 * marks it `stopped` and sends the same event once (`sweep`).
 *
 * Published as `window.pwaDownloadRunLog`. Needs db.js's `window.pwaDb`
 * at call time, never at parse time.
 */

(function () {
  'use strict';

  var STORE = 'log:download_runs';

  /**
   * @typedef {{entry: any, chain: Promise<void>, owners: number, done: boolean,
   *   addTried: boolean, heartbeat: any, holds: number}} ActiveRun
   */

  /** @type {Map<string, ActiveRun>} */
  var active = new Map();
  /** @type {string|null} */
  var lastAreaId = null;

  function core() {
    return self.pwaDownloadRunLogCore || null;
  }

  function now() {
    return new Date().toISOString();
  }

  /**
   * Write one entry: add it (and trim its area to the newest five) on its
   * first write, put it on every later one. Never throws.
   *
   * An entry with no id is added only once: if that `add` failed (`run`
   * says it was tried), a later write skips rather than adding a second
   * row for the same run.
   *
   * @param {Object} entry Mutated: gains `id` on its first write.
   * @param {{addTried: boolean}} [run] The active run, when it is one.
   * @returns {Promise<void>}
   */
  async function putEntry(entry, run) {
    if (entry.id === undefined && run && run.addTried) return;
    if (run) run.addTried = true;
    var db = window.pwaDb;
    var c = core();
    if (!db || typeof db.open !== 'function' || !c) return;
    var conn;
    try {
      conn = await db.open();
    } catch (_err) {
      return;
    }
    if (!conn.objectStoreNames.contains(STORE)) return;
    await new Promise(function (resolve) {
      try {
        var tx = conn.transaction(STORE, 'readwrite');
        var store = tx.objectStore(STORE);
        tx.oncomplete = function () {
          resolve(undefined);
        };
        tx.onerror = function () {
          resolve(undefined);
        };
        tx.onabort = function () {
          resolve(undefined);
        };
        if (entry.id !== undefined) {
          store.put(entry);
          return;
        }
        var add = store.add(entry);
        add.onsuccess = function () {
          entry.id = add.result;
          var read = store.index('areaId').getAll(entry.areaId);
          read.onsuccess = function () {
            c.trimIds(read.result || [], c.MAX_RUNS_PER_AREA).forEach(function (/** @type {number} */ id) {
              store.delete(id);
            });
          };
        };
      } catch (_err) {
        resolve(undefined);
      }
    });
  }

  /**
   * Queue a write of the run's current state behind its earlier writes, so
   * the first (which mints the id) lands before any other.
   *
   * @param {{entry: any, chain: Promise<void>}} run
   * @returns {Promise<void>}
   */
  function save(run) {
    run.chain = run.chain.then(function () {
      // The heartbeat: every write says this page is still writing it.
      run.entry.updatedAt = now();
      return putEntry(run.entry, run);
    });
    return run.chain;
  }

  /**
   * Keep a run's heartbeat while it is in progress, so another page reads
   * it as running rather than stopped.
   *
   * @param {ActiveRun} run
   * @returns {void}
   */
  function startHeartbeat(run) {
    var c = core();
    if (!c || run.heartbeat) return;
    run.heartbeat = setInterval(function () {
      if (run.entry.endedAt !== null) {
        stopHeartbeat(run);
        return;
      }
      save(run);
    }, c.HEARTBEAT_MS);
  }

  /**
   * @param {ActiveRun} run
   * @returns {void}
   */
  function stopHeartbeat(run) {
    if (run.heartbeat) clearInterval(run.heartbeat);
    run.heartbeat = null;
  }

  /**
   * The run a call names: its area's, or with no area the newest.
   *
   * @param {string|null|undefined} areaId
   */
  function runFor(areaId) {
    if (areaId) return active.get(String(areaId)) || null;
    // With no area, only a run still in progress: a report made between
    // runs belongs to none of them.
    var run = lastAreaId ? active.get(lastAreaId) || null : null;
    return run && run.entry.endedAt === null ? run : null;
  }

  /**
   * Begin a run for an area, or join the one already running there.
   *
   * @param {string} areaId
   * @param {string} kind 'region' | 'custom' | 'sync' | 'complete'.
   * @param {{name?: string}} [options]
   * @returns {boolean} True when this call began the run (and so ends it);
   *   false when it joined one, or when the log cannot run here.
   */
  function begin(areaId, kind, options) {
    var c = core();
    if (!c || !areaId) return false;
    var key = String(areaId);
    var existing = active.get(key);
    lastAreaId = key;
    if (existing && existing.entry.endedAt === null) {
      existing.owners += 1;
      return false;
    }
    var run = {
      entry: c.newEntry(key, kind, now(), options && options.name),
      chain: Promise.resolve(),
      owners: 1,
      done: false,
      addTried: false,
      heartbeat: null,
      holds: 0,
    };
    active.set(key, run);
    save(run);
    startHeartbeat(run);
    return true;
  }

  /**
   * Leave a run joined with `begin` without ending it.
   *
   * @param {string} areaId
   * @returns {void}
   */
  function leave(areaId) {
    var run = runFor(areaId);
    if (run && run.owners > 1) run.owners -= 1;
  }

  /**
   * Mark a stage begun, so its time is its own.
   *
   * @param {string} areaId
   * @param {string} stage
   * @returns {void}
   */
  function open(areaId, stage) {
    var run = runFor(areaId);
    var c = core();
    if (!run || !c) return;
    c.openStage(run.entry, stage, now());
  }

  /**
   * End a stage with its counts, reason and failed requests.
   *
   * @param {string} areaId
   * @param {string} stage
   * @param {Object} [fields] `{planned, ok, failed, reason, failures}`.
   * @returns {Promise<void>}
   */
  function stage(areaId, stage, fields) {
    var run = runFor(areaId);
    var c = core();
    if (!run || !c) return Promise.resolve();
    c.closeStage(run.entry, stage, fields || {}, now());
    return save(run);
  }

  /**
   * Record one failed request made outside the worker.
   *
   * @param {string} stage
   * @param {string} url
   * @param {{status?: (number|null), why?: string, detail?: string,
   *   error?: *}} [info] `why: 'network'` for a rejected fetch, `status`
   *   for a non-OK answer, `why: 'parse'` for a body that would not
   *   parse. `error`, when given, decides `why` and `detail`.
   * @param {string} [areaId] The run's area, where the caller knows it.
   * @returns {void}
   */
  function fetchFailed(stage, url, info, areaId) {
    var run = runFor(areaId);
    var c = core();
    if (!run || !c) return;
    var i = info || {};
    var why = i.why || (i.error ? c.whyOf(i.error) : 'other');
    var detail = i.detail || (i.error && i.error.message ? String(i.error.message) : why);
    c.addFailure(
      run.entry,
      stage,
      { url: url, status: typeof i.status === 'number' ? i.status : null, why: why, detail: detail },
      now(),
    );
    save(run);
  }

  /**
   * End a run that stopped before it fetched: the stage it reached, and
   * why.
   *
   * @param {string} areaId
   * @param {string} stage
   * @param {string} reason
   * @param {*} [error]
   * @returns {Promise<void>}
   */
  function exit(areaId, stage, reason, error) {
    var run = runFor(areaId);
    var c = core();
    if (!run || !c) return Promise.resolve();
    var detail = error ? String((error && error.message) || error) : '';
    c.exitEntry(run.entry, stage, reason, now(), detail);
    return finish(run);
  }

  /**
   * The downloaded-area record could not be written: a failed `record`
   * stage.
   *
   * @param {string} areaId
   * @param {*} [error]
   * @returns {Promise<void>}
   */
  function recordFailed(areaId, error) {
    return stage(areaId, 'record', {
      planned: 1,
      ok: 0,
      failed: 1,
      reason: 'write-failed' + (error ? ': ' + String((error && error.message) || error) : ''),
    });
  }

  /**
   * End a run.
   *
   * @param {string} areaId
   * @param {string} outcome 'ok' | 'failed' | 'cancelled'.
   * @returns {Promise<void>}
   */
  function end(areaId, outcome) {
    var run = runFor(areaId);
    var c = core();
    if (!run || !c) return Promise.resolve();
    if (run.entry.endedAt === null) c.endEntry(run.entry, outcome, now());
    return finish(run);
  }

  /**
   * Write a run's last state, send its event if it failed, and let it go.
   * A run can still gain a stage after this (the base layer tops up after
   * the area settles), through a `hold` taken before it ended; it stays
   * active until that hold is released, and no longer.
   *
   * @param {ActiveRun} run
   * @returns {Promise<void>}
   */
  function finish(run) {
    var entry = run.entry;
    stopHeartbeat(run);
    if (run.done) return save(run);
    run.done = true;
    // An ended run leaves the active set at once unless something holds it
    // for a late stage (the base layer, `hold`); then the last release
    // lets it go.
    settle(run);
    if (entry.outcome === 'failed') report(entry);
    return save(run);
  }

  /**
   * Drop an ended run from the active set once nothing holds it, so the
   * area's next `begin` starts a fresh one.
   *
   * @param {ActiveRun} run
   * @returns {void}
   */
  function settle(run) {
    if (run.entry.endedAt === null || run.holds > 0) return;
    if (active.get(run.entry.areaId) === run) active.delete(run.entry.areaId);
  }

  /** A hold on no run: every call does nothing. */
  var NO_HOLD = Object.freeze({
    open: function () {},
    stage: function () {
      return Promise.resolve();
    },
    release: function () {},
  });

  /**
   * Hold the area's current run for a stage written after the run may have
   * ended — the base layer tops up after the area settles, and can take
   * minutes. The handle is bound to THIS run: its writes land on it however
   * late they come, never on a later download of the same area, and the run
   * stays active until the handle is released.
   *
   * @param {string} areaId
   * @returns {{open: function(string): void,
   *   stage: function(string, Object=): Promise<void>,
   *   release: function(): void}} A no-op handle when there is no run.
   */
  function hold(areaId) {
    var run = areaId ? active.get(String(areaId)) || null : null;
    if (!run) return NO_HOLD;
    var held = run;
    held.holds += 1;
    var released = false;
    return Object.freeze({
      open: function (/** @type {string} */ name) {
        var c = core();
        if (c && !released) c.openStage(held.entry, name, now());
      },
      stage: function (/** @type {string} */ name, /** @type {Object=} */ fields) {
        var c = core();
        if (!c || released) return Promise.resolve();
        c.closeStage(held.entry, name, fields || {}, now());
        return save(held);
      },
      release: function () {
        if (released) return;
        released = true;
        held.holds -= 1;
        settle(held);
      },
    });
  }

  /**
   * Hand the area's run to whoever starts the next one: a run ended here
   * is dropped from the active set at once.
   *
   * @param {string} areaId
   * @returns {void}
   */
  function release(areaId) {
    var run = runFor(areaId);
    if (run && run.entry.endedAt !== null) active.delete(String(areaId));
  }

  /**
   * Send the critical telemetry event for a failed or stopped run.
   *
   * @param {Object} entry
   * @returns {void}
   */
  function report(entry) {
    var c = core();
    try {
      if (c && window.pwaTelemetry && typeof window.pwaTelemetry.emit === 'function') {
        window.pwaTelemetry.emit('pwa.download.failed', c.telemetryProperties(entry));
      }
    } catch (_err) {
      // Telemetry never fails a download.
    }
  }

  /**
   * Every stored run, as read now (`readEntry`: a stale running one reads
   * as stopped), newest first.
   *
   * @param {string} [areaId] Only that area's.
   * @returns {Promise<Array<Object>>}
   */
  async function runs(areaId) {
    var db = window.pwaDb;
    var c = core();
    if (!db || typeof db.open !== 'function' || !c) return [];
    try {
      var conn = await db.open();
      if (!conn.objectStoreNames.contains(STORE)) return [];
      var rows = await new Promise(function (resolve) {
        var tx = conn.transaction(STORE, 'readonly');
        var source = tx.objectStore(STORE);
        var req = areaId ? source.index('areaId').getAll(String(areaId)) : source.getAll();
        req.onsuccess = function () {
          resolve(req.result || []);
        };
        req.onerror = function () {
          resolve([]);
        };
      });
      return /** @type {Array<Object>} */ (rows)
        .map(function (entry) {
          return c.readEntry(entry, now());
        })
        .sort(function (a, b) {
          return (Number(b.id) || 0) - (Number(a.id) || 0);
        });
    } catch (_err) {
      return [];
    }
  }

  /**
   * Mark every run whose heartbeat has gone quiet as `stopped`, and report
   * each once. A run another tab is still writing is left alone.
   *
   * @returns {Promise<number>} How many were marked.
   */
  async function sweep() {
    var stale = (await runs()).filter(function (entry) {
      return entry.outcome === 'stopped' && !entry.reported;
    });
    for (var i = 0; i < stale.length; i += 1) {
      var entry = Object.assign({}, stale[i], { reported: true, endedAt: stale[i].endedAt || null });
      report(entry);
      await putEntry(entry);
    }
    return stale.length;
  }

  window.pwaDownloadRunLog = Object.freeze({
    begin: begin,
    hold: hold,
    leave: leave,
    open: open,
    stage: stage,
    fetchFailed: fetchFailed,
    exit: exit,
    recordFailed: recordFailed,
    end: end,
    release: release,
    runs: runs,
    sweep: sweep,
    /**
     * Whether an area has a run in progress on this page.
     *
     * @param {string} areaId
     * @returns {boolean}
     */
    isActive: function (areaId) {
      var run = active.get(String(areaId));
      return !!run && run.entry.endedAt === null;
    },
    /**
     * Resolves once every queued write has landed (for tests and for a
     * reader that has just ended a run).
     *
     * @returns {Promise<void>}
     */
    flush: function () {
      return Promise.all(
        Array.from(active.values()).map(function (run) {
          return run.chain;
        }),
      ).then(function () {});
    },
  });

  // Runs whose heartbeat went quiet are marked once this page has its
  // database.
  if (typeof document !== 'undefined') {
    var start = function () {
      setTimeout(function () {
        sweep().catch(function () {});
      }, 0);
    };
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
  }
})();
