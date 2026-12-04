/*
 * tests/js/test_download_run_log_core.js — Vitest tests for
 * static/js/download_run_log_core.js (SNOW-1582).
 *
 * The rules of one download's log: how an entry and its stages are
 * written, what a pre-warm exit and a closed page's running entry read as,
 * how each failure is classified, that no query string survives and that
 * every failure is kept.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/download_run_log_core.js';
import '../../static/js/offline_audit_core.js';

const core = window.pwaDownloadRunLogCore;
const T0 = '2026-11-29T10:00:00.000Z';
const T1 = '2026-11-29T10:00:05.000Z';
const T2 = '2026-11-29T10:01:00.000Z';

describe('entry and stage writes', () => {
  it('a new entry is running, with no stages or failures', () => {
    const entry = core.newEntry('region-CH-4115', 'region', T0, 'Martigny-Verbier');
    expect(entry).toEqual({
      areaId: 'region-CH-4115',
      kind: 'region',
      name: 'Martigny-Verbier',
      startedAt: T0,
      endedAt: null,
      outcome: 'running',
      stages: [],
      failures: [],
    });
  });

  it('a stage opens, takes its counts and failures, and ends in order', () => {
    const entry = core.newEntry('a', 'custom', T0);
    core.openStage(entry, 'plan', T0);
    core.closeStage(entry, 'plan', { planned: 1, ok: 1 }, T1);
    core.closeStage(
      entry,
      'warm',
      {
        planned: 3,
        ok: 2,
        failed: 1,
        failures: [{ url: 'https://x.test/t/1.pbf?k=1', status: 503, why: 'other', detail: 'status' }],
      },
      T2,
    );
    expect(entry.stages.map((s) => s.stage)).toEqual(['plan', 'warm']);
    expect(entry.stages[0]).toMatchObject({ startedAt: T0, endedAt: T1, planned: 1, ok: 1, failed: 0 });
    expect(entry.stages[1]).toMatchObject({ planned: 3, ok: 2, failed: 1 });
    expect(entry.failures).toEqual([
      { stage: 'warm', path: '/t/1.pbf', status: 503, kind: 'server', detail: 'status' },
    ]);
    core.endEntry(entry, 'failed', T2);
    expect(entry).toMatchObject({ outcome: 'failed', endedAt: T2 });
  });

  it('a failure reported before its stage ends is kept on that stage', () => {
    const entry = core.newEntry('a', 'region', T0);
    core.addFailure(entry, 'content-plan', { url: '/api/area-items/?bbox=1,2,3,4', status: 404 }, T0);
    core.closeStage(entry, 'content-plan', { planned: 3, ok: 2 }, T1);
    expect(entry.stages).toHaveLength(1);
    expect(entry.stages[0].failures).toEqual([
      { stage: 'content-plan', path: '/api/area-items/', status: 404, kind: 'not-found', detail: '' },
    ]);
    expect(entry.stages[0].failed).toBe(1);
  });

  it('a pre-warm exit ends its stage with the reason and fails the run', () => {
    const entry = core.newEntry('a', 'region', T0);
    core.openStage(entry, 'plan', T0);
    core.exitEntry(entry, 'plan', 'blob-failed', T1, 'region-basemap-tiles 500');
    expect(entry.outcome).toBe('failed');
    expect(entry.stages[0]).toMatchObject({ reason: 'blob-failed: region-basemap-tiles 500', endedAt: T1 });
    expect(core.failedStage(entry).stage).toBe('plan');
  });
});

describe('a failed record', () => {
  it('fails a run whose tiles all landed', () => {
    const entry = core.newEntry('a', 'region', T0);
    core.closeStage(entry, 'warm', { planned: 2, ok: 2 }, T0);
    core.closeStage(entry, 'record', { planned: 1, ok: 0, failed: 1, reason: 'write-failed' }, T1);
    core.endEntry(entry, 'ok', T1);
    expect(entry.outcome).toBe('failed');
    expect(core.failedStage(entry).stage).toBe('record');
  });
});

describe('five runs kept per area', () => {
  it('trims the oldest beyond five', () => {
    const entries = [1, 2, 3, 4, 5, 6, 7].map((id) => ({ id, areaId: 'a' }));
    expect(core.trimIds(entries)).toEqual([2, 1]);
    expect(core.trimIds(entries.slice(0, 5))).toEqual([]);
  });

  it('groups each area newest first, so a pre-warm exit is the latest run', () => {
    const ok = { id: 1, areaId: 'a', outcome: 'ok' };
    const exit = { id: 2, areaId: 'a', outcome: 'failed' };
    const other = { id: 3, areaId: 'b', outcome: 'ok' };
    const byArea = core.runsByArea([ok, other, exit]);
    expect(byArea.a.map((e) => e.id)).toEqual([2, 1]);
    expect(byArea.b.map((e) => e.id)).toEqual([3]);
  });
});

describe('readEntry', () => {
  const START = '2026-11-29T10:00:00.000Z';
  const later = (ms) => new Date(Date.parse(START) + ms).toISOString();

  it('reads a running entry whose heartbeat has gone quiet as stopped', () => {
    const entry = { ...core.newEntry('a', 'region', START), updatedAt: START };
    expect(core.readEntry(entry, later(core.STALE_AFTER_MS + 1)).outcome).toBe('stopped');
    expect(entry.outcome).toBe('running');
  });

  it('reads one with a fresh heartbeat from another page as running', () => {
    // Begun long before this page loaded, but its writer stamped it just now.
    const entry = { ...core.newEntry('a', 'region', START), updatedAt: later(10 * 60000) };
    expect(core.readEntry(entry, later(10 * 60000 + 30000)).outcome).toBe('running');
  });

  it('falls back to startedAt for an entry with no heartbeat', () => {
    const entry = core.newEntry('a', 'region', START);
    expect(core.readEntry(entry, later(5000)).outcome).toBe('running');
    expect(core.readEntry(entry, later(core.STALE_AFTER_MS + 1)).outcome).toBe('stopped');
  });

  it('leaves every ended entry alone', () => {
    const ended = core.endEntry(core.newEntry('a', 'region', T0), 'ok', T1);
    expect(core.readEntry(ended, later(60 * 60000)).outcome).toBe('ok');
  });

  it('beats well inside the stale threshold', () => {
    expect(core.HEARTBEAT_MS * 4).toBeLessThanOrEqual(core.STALE_AFTER_MS);
    expect(core.isStale({ startedAt: 'nonsense' }, START)).toBe(false);
  });
});

describe('failureKind', () => {
  it.each([
    ['a TypeError', { why: core.whyOf(new TypeError('Failed to fetch')) }, 'connection'],
    ['a timeout', { why: core.whyOf(Object.assign(new Error('t'), { name: 'TimeoutError' })) }, 'connection'],
    ['an abort', { why: core.whyOf(Object.assign(new Error('a'), { name: 'AbortError' })) }, 'connection'],
    ['no response', { status: null, why: 'other', detail: 'status' }, 'connection'],
    ['500', { status: 500, why: 'other' }, 'server'],
    ['503', { status: 503, why: 'other' }, 'server'],
    ['429', { status: 429, why: 'other' }, 'server'],
    ['403', { status: 403, why: 'other' }, 'not-found'],
    ['404', { status: 404, why: 'other' }, 'not-found'],
    ['410', { status: 410, why: 'other' }, 'not-found'],
    ['quota', { status: 200, why: 'quota', detail: 'write' }, 'storage'],
    ['a parse failure', { status: 200, why: 'parse' }, 'other'],
    ['an unknown status', { status: 418, why: 'other' }, 'other'],
    ['nothing at all', {}, 'other'],
  ])('%s is %s', (_label, failure, kind) => {
    expect(core.failureKind(failure)).toBe(kind);
  });

  it('names a QuotaExceededError as quota', () => {
    expect(core.whyOf(Object.assign(new Error('full'), { name: 'QuotaExceededError' }))).toBe('quota');
  });
});

describe('paths, never URLs', () => {
  it('drops the query string and fragment of every stored, copied and sent URL', () => {
    const entry = core.newEntry('a', 'region', T0, 'A');
    core.addFailure(entry, 'content-plan', { url: '/api/area-tours/?bbox=1,2&trip_share=tok#x', status: 404 }, T0);
    core.closeStage(
      entry,
      'warm',
      { failures: [{ url: 'https://h.test/tile/1/2/3.pbf?key=secret', status: 500 }] },
      T1,
    );
    core.endEntry(entry, 'failed', T1);
    const stored = JSON.stringify(entry);
    const copied = window.pwaOfflineAuditCore.runLines(entry).join('\n');
    const sent = JSON.stringify(core.telemetryProperties(entry));
    for (const text of [stored, copied, sent]) {
      expect(text).not.toContain('?');
      expect(text).not.toContain('secret');
      expect(text).not.toContain('tok');
    }
    expect(copied).toContain('/api/area-tours/');
    expect(copied).toContain('/tile/1/2/3.pbf');
  });
});

describe('every failure is kept', () => {
  it('keeps all 120 of a warm stage’s failures', () => {
    const failures = Array.from({ length: 120 }, (_, i) => ({ url: `/t/${i}.pbf`, status: 404 }));
    const entry = core.newEntry('a', 'region', T0);
    core.closeStage(entry, 'warm', { planned: 200, ok: 80, failed: 120, failures }, T1);
    expect(entry.failures).toHaveLength(120);
    expect(entry.stages[0].failures).toHaveLength(120);
    expect(window.pwaOfflineAuditCore.runLines(entry).filter((line) => line.includes('/t/'))).toHaveLength(120);
  });
});

describe('telemetryProperties', () => {
  it('carries the stage, reason, counts and at most five failures as paths', () => {
    const failures = Array.from({ length: 9 }, (_, i) => ({ url: `/t/${i}.pbf?x=1`, status: 404 }));
    const entry = core.newEntry('a', 'sync', T0);
    core.closeStage(entry, 'plan', { planned: 1, ok: 1 }, T0);
    core.closeStage(entry, 'warm', { planned: 10, ok: 1, failed: 9, failures }, T1);
    core.endEntry(entry, 'failed', T1);
    const props = core.telemetryProperties(entry);
    expect(props).toMatchObject({
      run_kind: 'sync',
      outcome: 'failed',
      stage: 'warm',
      kind: 'not-found',
      planned: 11,
      ok: 2,
      failed: 9,
    });
    expect(props.failures).toHaveLength(5);
    expect(props.failures[0]).toEqual({ path: '/t/0.pbf', status: 404, kind: 'not-found' });
  });

  it('sends only what the server accepts: a slug reason and short paths', () => {
    // apps/analytics/schema.py refuses anything else, and a refused batch
    // is dropped whole.
    const entry = core.newEntry('a', 'region', T0);
    core.closeStage(
      entry,
      'warm',
      { reason: 'Blob Failed: region-basemap-tiles 500', failures: [{ url: '/t/' + 'x'.repeat(400) + '.pbf?k=1', status: 404 }] },
      T1,
    );
    core.endEntry(entry, 'failed', T1);
    const props = core.telemetryProperties(entry);
    expect(props.reason).toBe('blob-failed');
    expect(props.reason).toMatch(/^[a-z0-9-]{0,40}$/);
    expect(props.failures[0].path).toHaveLength(300);
    expect(props.failures[0].path.startsWith('/t/')).toBe(true);
    expect(props.failures[0].path).not.toMatch(/[?#]/);
  });

  it('counts every failure the server answered, not only the five sent', () => {
    // apps/core/sentry.py::is_device_side reads it: five lost connections
    // and then a 503 is not a device that went quiet.
    const lost = Array.from({ length: 5 }, (_, i) => ({ url: `/t/${i}.pbf`, status: null, why: 'other', detail: 'status' }));
    const entry = core.newEntry('a', 'sync', T0);
    core.closeStage(entry, 'warm', { planned: 9, ok: 3, failed: 6, failures: [...lost, { url: '/t/9.pbf', status: 503 }] }, T1);
    core.endEntry(entry, 'failed', T1);
    const props = core.telemetryProperties(entry);
    expect(props.failures).toHaveLength(5);
    expect(props.failures.every((f) => f.status === null)).toBe(true);
    expect(props.answered).toBe(1);
  });

  it('names a stopped run’s kind as stopped', () => {
    const late = new Date(Date.parse(T0) + core.STALE_AFTER_MS + 1).toISOString();
    const entry = core.readEntry(core.newEntry('a', 'region', T0), late);
    expect(core.telemetryProperties(entry)).toMatchObject({ outcome: 'stopped', kind: 'stopped' });
  });
});
