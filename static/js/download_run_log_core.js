// @ts-check
/*
 * static/js/download_run_log_core.js — the shape of one download's own log
 * (SNOW-1582).
 *
 * Every pinned run — a region, a custom area, a Sync, a Retry ("complete")
 * — writes one entry to IndexedDB's `log:download_runs` store, whether or
 * not the debug log's Record is on. This module is that entry's rules and
 * nothing else: no DOM, no storage, no clock it does not take as an
 * argument. `download_run_log.js` holds the entry and writes it;
 * `offline_audit.js`, `offline_journey.js` and the telemetry event read it
 * through the helpers here, so the three can never disagree about what a
 * run said.
 *
 * ## The entry
 *
 *   {id, areaId, kind, name, startedAt, endedAt, outcome, stages, failures}
 *
 *   kind      'region' | 'custom' | 'sync' | 'complete'
 *   outcome   'running' | 'ok' | 'failed' | 'cancelled' — and, only as READ,
 *             'stopped': an entry still running whose heartbeat
 *             (`updatedAt`) has been quiet for `STALE_AFTER_MS` — its page
 *             closed, or the phone slept and the tab was discarded. A run
 *             another tab is still writing keeps a fresh heartbeat and
 *             reads as running (`readEntry`).
 *   stages    the stages reached, in order: plan, documents, content-plan,
 *             warm, base-layer, verify, record. Each is {stage, startedAt,
 *             endedAt, planned, ok, failed, reason, failures}.
 *   failures  every failed request, in the order seen, with no cap — each
 *             {stage, path, status, kind, detail}.
 *
 * ## Paths, never URLs
 *
 * A stored, copied or sent URL is reduced to its path. A query string can
 * carry a share token or a viewer's bounding box, and the path is what
 * says which item failed.
 *
 * ## Failure kinds
 *
 * `failureKind` names what a reader can act on: `connection` (no
 * connection, a timeout, no response), `server` (5xx and 429), `not-found`
 * (403, 404, 410), `storage` (the device is full) and `other`, with the
 * status beside it. SNOW-1583's retry rule reads the same function.
 */

(function () {
  'use strict';

  /** How many runs an area keeps; writing one more deletes the oldest. */
  var MAX_RUNS_PER_AREA = 5;

  /** How many failures the telemetry event carries. */
  var TELEMETRY_FAILURES = 5;

  /**
   * How often a page stamps `updatedAt` on a run it is still writing.
   * Every stage write stamps it too.
   */
  var HEARTBEAT_MS = 15000;

  /**
   * How long a running entry's heartbeat may be silent before a reader
   * calls it stopped. Generous against the heartbeat: a hidden tab's timers
   * are throttled to about once a minute, and another tab (or an iPad
   * Split View window) still running its download must not read as
   * stopped from this one.
   */
  var STALE_AFTER_MS = 120000;

  /** The stage names, in the order a run reaches them. */
  var STAGES = Object.freeze([
    'plan',
    'documents',
    'content-plan',
    'warm',
    'base-layer',
    'verify',
    'record',
  ]);

  /**
   * @typedef {Object} RunFailure
   * @property {string} stage
   * @property {string} path
   * @property {number|null} status
   * @property {string} kind
   * @property {string} detail
   */

  /**
   * @typedef {Object} RunStage
   * @property {string} stage
   * @property {string} startedAt
   * @property {string|null} endedAt
   * @property {number} planned
   * @property {number} ok
   * @property {number} failed
   * @property {string|null} reason
   * @property {RunFailure[]} failures
   */

  /**
   * @typedef {Object} RunEntry
   * @property {number} [id]
   * @property {string} areaId
   * @property {string} kind
   * @property {string} name
   * @property {string} startedAt
   * @property {string|null} endedAt
   * @property {string} [updatedAt] The writing page's last heartbeat.
   * @property {string} outcome
   * @property {RunStage[]} stages
   * @property {RunFailure[]} failures
   * @property {boolean} [reported]
   */

  /**
   * A URL reduced to its path: the query string and fragment dropped, and
   * the origin with them.
   *
   * @param {*} url
   * @returns {string}
   */
  function pathOf(url) {
    var raw = String(url == null ? '' : url);
    if (!raw) return '';
    try {
      return new URL(raw, 'https://snowdesk.invalid').pathname;
    } catch (_err) {
      return raw.split('#')[0].split('?')[0];
    }
  }

  /**
   * What an exception says about the request that threw it, in the
   * worker's own vocabulary (`why`).
   *
   * @param {*} err
   * @returns {string} 'network' for a fetch that could not reach anyone,
   *   'timeout' for one cut off, 'quota' for a full device, else 'other'.
   */
  function whyOf(err) {
    var name = err && typeof err === 'object' ? String(err.name || '') : '';
    if (name === 'TypeError') return 'network';
    if (name === 'AbortError' || name === 'TimeoutError') return 'timeout';
    if (name === 'QuotaExceededError') return 'quota';
    return 'other';
  }

  /**
   * The kind of one failure.
   *
   * @param {{status?: (number|null), why?: string, detail?: string}} failure
   * @returns {'connection'|'server'|'not-found'|'storage'|'other'}
   */
  function failureKind(failure) {
    var f = failure || {};
    var why = String(f.why || '');
    var detail = String(f.detail || '');
    var status = typeof f.status === 'number' ? f.status : null;
    if (why === 'quota') return 'storage';
    if (why === 'network' || why === 'timeout' || detail === 'timeout') return 'connection';
    if (status !== null && status > 0) {
      if (status >= 500 || status === 429) return 'server';
      if (status === 403 || status === 404 || status === 410) return 'not-found';
      return 'other';
    }
    // No response at all, from a fetch that was made: the worker reports
    // that as `status: null` with the `status` branch.
    if (status === null && why === 'other' && detail === 'status') return 'connection';
    return 'other';
  }

  /**
   * One failure, as a run stores it.
   *
   * @param {string} stage
   * @param {{url?: string, path?: string, status?: (number|null), why?: string,
   *   detail?: string}} raw The worker's `{url, status, why, detail}`, or a
   *   page-side report of the same shape.
   * @returns {RunFailure}
   */
  function toFailure(stage, raw) {
    var r = raw || {};
    var status = typeof r.status === 'number' ? r.status : null;
    return {
      stage: stage,
      path: pathOf(r.url != null ? r.url : r.path),
      status: status,
      kind: failureKind(r),
      detail: String(r.detail || r.why || ''),
    };
  }

  /**
   * A new run.
   *
   * @param {string} areaId
   * @param {string} kind
   * @param {string} now ISO timestamp.
   * @param {string} [name]
   * @returns {RunEntry}
   */
  function newEntry(areaId, kind, now, name) {
    return {
      areaId: String(areaId || ''),
      kind: String(kind || 'region'),
      name: String(name || ''),
      startedAt: now,
      endedAt: null,
      outcome: 'running',
      stages: [],
      failures: [],
    };
  }

  /**
   * The open stage of that name, opened now if there is none.
   *
   * @param {RunEntry} entry
   * @param {string} name
   * @param {string} now
   * @returns {RunStage}
   */
  function openStage(entry, name, now) {
    for (var i = entry.stages.length - 1; i >= 0; i -= 1) {
      var stage = entry.stages[i];
      if (stage.stage === name && stage.endedAt === null) return stage;
    }
    /** @type {RunStage} */
    var fresh = {
      stage: name,
      startedAt: now,
      endedAt: null,
      planned: 0,
      ok: 0,
      failed: 0,
      reason: null,
      failures: [],
    };
    entry.stages.push(fresh);
    return fresh;
  }

  /**
   * Record one failed request against a stage, and against the run.
   *
   * @param {RunEntry} entry
   * @param {string} stageName
   * @param {Object} raw `{url, status, why, detail}`.
   * @param {string} now
   * @returns {RunEntry}
   */
  function addFailure(entry, stageName, raw, now) {
    var stage = openStage(entry, stageName, now);
    var failure = toFailure(stageName, raw);
    stage.failures.push(failure);
    entry.failures.push(failure);
    return entry;
  }

  /**
   * End a stage with what it planned and how it went. A stage never
   * opened is opened and ended at once. `failures` are the stage's own
   * failed requests — the worker's whole list for `warm` — added to any
   * the stage already holds.
   *
   * @param {RunEntry} entry
   * @param {string} stageName
   * @param {{planned?: number, ok?: number, failed?: number,
   *   reason?: (string|null), failures?: Array<Object>|null}} fields
   * @param {string} now
   * @returns {RunEntry}
   */
  function closeStage(entry, stageName, fields, now) {
    var f = fields || {};
    var stage = openStage(entry, stageName, now);
    (Array.isArray(f.failures) ? f.failures : []).forEach(function (raw) {
      var failure = toFailure(stageName, raw);
      stage.failures.push(failure);
      entry.failures.push(failure);
    });
    stage.planned = Number(f.planned) || 0;
    stage.ok = Number(f.ok) || 0;
    stage.failed = Number.isFinite(f.failed) ? Number(f.failed) : stage.failures.length;
    stage.reason = f.reason ? String(f.reason) : null;
    stage.endedAt = now;
    return entry;
  }

  /**
   * End the run.
   *
   * @param {RunEntry} entry
   * @param {string} outcome 'ok' | 'failed' | 'cancelled'.
   * @param {string} now
   * @returns {RunEntry}
   */
  function endEntry(entry, outcome, now) {
    entry.stages.forEach(function (stage) {
      if (stage.endedAt === null) stage.endedAt = now;
    });
    // The caller's verdict, as the roundel shows it: a run whose content
    // plan lost a request can still be a download that worked. One whose
    // record could not be written did not: the area reads as unfinished.
    var recordFailed = entry.stages.some(function (stage) {
      return stage.stage === 'record' && !!stage.reason;
    });
    entry.outcome = outcome === 'ok' && recordFailed ? 'failed' : String(outcome || 'failed');
    entry.endedAt = now;
    return entry;
  }

  /**
   * A run that stopped before it began to fetch: the stage it reached,
   * ended with `reason`, and the run failed.
   *
   * @param {RunEntry} entry
   * @param {string} stageName
   * @param {string} reason 'no-sources' | 'blob-failed' | 'quota' |
   *   'no-basemap' | 'no-worker' | 'budget' | a caller's own.
   * @param {string} now
   * @param {string} [detail] What the error said.
   * @returns {RunEntry}
   */
  function exitEntry(entry, stageName, reason, now, detail) {
    var stage = openStage(entry, stageName, now);
    closeStage(
      entry,
      stageName,
      {
        planned: stage.planned,
        ok: stage.ok,
        failed: stage.failures.length,
        reason: detail ? reason + ': ' + detail : reason,
      },
      now,
    );
    return endEntry(entry, 'failed', now);
  }

  /**
   * The stage a run failed at: the first with a reason or a failure.
   *
   * @param {RunEntry} entry
   * @returns {RunStage|null}
   */
  function failedStage(entry) {
    var stages = entry && Array.isArray(entry.stages) ? entry.stages : [];
    for (var i = 0; i < stages.length; i += 1) {
      if (stages[i].reason || stages[i].failed > 0 || stages[i].failures.length > 0) {
        return stages[i];
      }
    }
    return null;
  }

  /**
   * Whether a running entry's writer has gone quiet: its last heartbeat
   * (`updatedAt`, or `startedAt` for an entry that never had one) is more
   * than `STALE_AFTER_MS` before `nowIso`.
   *
   * @param {RunEntry} entry
   * @param {string} nowIso The reader's clock, as an ISO timestamp.
   * @param {number} [staleAfterMs]
   * @returns {boolean}
   */
  function isStale(entry, nowIso, staleAfterMs) {
    var limit = Number.isFinite(staleAfterMs) ? Number(staleAfterMs) : STALE_AFTER_MS;
    var beat = Date.parse(String(entry.updatedAt || entry.startedAt || ''));
    var at = Date.parse(String(nowIso || ''));
    if (!Number.isFinite(beat) || !Number.isFinite(at)) return false;
    return at - beat > limit;
  }

  /**
   * An entry as a reader sees it: one still `running` whose heartbeat has
   * gone quiet reads as `stopped` — its page closed, or the device
   * suspended it, mid-download. One whose heartbeat is fresh is being
   * written now, by this page or another tab, and reads as running.
   *
   * @param {RunEntry} entry
   * @param {string} nowIso The reader's clock, as an ISO timestamp.
   * @returns {RunEntry}
   */
  function readEntry(entry, nowIso) {
    if (!entry || entry.outcome !== 'running') return entry;
    if (!isStale(entry, nowIso)) return entry;
    return Object.assign({}, entry, { outcome: 'stopped' });
  }

  /**
   * The ids to delete so each area keeps its newest `keep` runs. Newest is
   * the highest id, which is the order they were written.
   *
   * @param {RunEntry[]} entries One area's entries.
   * @param {number} [keep]
   * @returns {number[]}
   */
  function trimIds(entries, keep) {
    var limit = Number.isFinite(keep) ? Number(keep) : MAX_RUNS_PER_AREA;
    var ids = (entries || [])
      .map(function (entry) {
        return Number(entry && entry.id);
      })
      .filter(function (id) {
        return Number.isFinite(id);
      })
      .sort(function (a, b) {
        return b - a;
      });
    return ids.slice(limit);
  }

  /**
   * Every area's runs, newest first.
   *
   * @param {RunEntry[]} entries
   * @returns {Record<string, RunEntry[]>}
   */
  function runsByArea(entries) {
    /** @type {Record<string, RunEntry[]>} */
    var out = {};
    (entries || []).forEach(function (entry) {
      if (!entry || !entry.areaId) return;
      (out[entry.areaId] = out[entry.areaId] || []).push(entry);
    });
    Object.keys(out).forEach(function (areaId) {
      out[areaId].sort(function (a, b) {
        return (Number(b.id) || 0) - (Number(a.id) || 0);
      });
    });
    return out;
  }

  /**
   * A reason as the server accepts it: a lowercase slug of at most 40
   * characters (`DOWNLOAD_REASON_RE` in apps/analytics/schema.py).
   *
   * @param {*} reason
   * @returns {string}
   */
  function telemetryReason(reason) {
    return String(reason || '')
      .toLowerCase()
      .replace(/[^a-z0-9-]+/g, '-')
      .slice(0, 40);
  }

  /**
   * A failed request's path as the server accepts it: starting with `/`,
   * with no query or fragment, and at most 300 characters
   * (`DOWNLOAD_PATH_MAX`). A batch the server refuses is dropped whole, so
   * the event must never carry one it would refuse.
   *
   * @param {*} path
   * @returns {string}
   */
  function telemetryPath(path) {
    var clean = pathOf(path).replace(/[?#]/g, '');
    if (clean.charAt(0) !== '/') clean = '/' + clean;
    return clean.slice(0, 300);
  }

  /**
   * The telemetry event's properties for a failed or stopped run: the run
   * kind, the stage and reason it failed with, the counts, how many of
   * all its failures the server answered (`answered`: an HTTP status came
   * back), and up to five failures as `{path, status, kind}` — paths only.
   *
   * @param {RunEntry} entry
   * @returns {Record<string, any>}
   */
  function telemetryProperties(entry) {
    var stage = failedStage(entry);
    var totals = { planned: 0, ok: 0, failed: 0 };
    entry.stages.forEach(function (s) {
      totals.planned += s.planned;
      totals.ok += s.ok;
      totals.failed += s.failed;
    });
    var first = entry.failures[0];
    return {
      run_kind: entry.kind,
      outcome: entry.outcome,
      stage: stage ? stage.stage : entry.stages.length ? entry.stages[entry.stages.length - 1].stage : '',
      reason: telemetryReason(stage && stage.reason ? String(stage.reason).split(':')[0] : entry.outcome),
      kind: first ? first.kind : entry.outcome === 'stopped' ? 'stopped' : '',
      planned: totals.planned,
      ok: totals.ok,
      failed: totals.failed,
      answered: entry.failures.filter(function (f) {
        return typeof f.status === 'number' && f.status > 0;
      }).length,
      failures: entry.failures.slice(0, TELEMETRY_FAILURES).map(function (f) {
        return { path: telemetryPath(f.path), status: f.status, kind: f.kind };
      }),
    };
  }

  self.pwaDownloadRunLogCore = Object.freeze({
    MAX_RUNS_PER_AREA: MAX_RUNS_PER_AREA,
    TELEMETRY_FAILURES: TELEMETRY_FAILURES,
    HEARTBEAT_MS: HEARTBEAT_MS,
    STALE_AFTER_MS: STALE_AFTER_MS,
    isStale: isStale,
    STAGES: STAGES,
    pathOf: pathOf,
    whyOf: whyOf,
    failureKind: failureKind,
    toFailure: toFailure,
    newEntry: newEntry,
    openStage: openStage,
    addFailure: addFailure,
    closeStage: closeStage,
    endEntry: endEntry,
    exitEntry: exitEntry,
    failedStage: failedStage,
    readEntry: readEntry,
    trimIds: trimIds,
    runsByArea: runsByArea,
    telemetryProperties: telemetryProperties,
  });
})();
