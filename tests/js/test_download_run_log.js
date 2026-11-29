/*
 * tests/js/test_download_run_log.js — Vitest tests for
 * static/js/download_run_log.js (SNOW-1582).
 *
 * The real db.js over fake-indexeddb: a run is written whether or not the
 * debug log's Record is on, an area keeps its newest five, a Sync's inner
 * repairs join its entry, a closed page's running entry is marked stopped
 * and reported once, and a failed run sends one critical telemetry event
 * with at most five failures and no query strings.
 */

import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/db.js';
import '../../static/js/download_run_log_core.js';
import '../../static/js/download_run_log.js';

const log = window.pwaDownloadRunLog;
const STORE = 'log:download_runs';

async function stored() {
  await log.flush();
  return window.pwaDb.getAll(STORE);
}

const emitted = [];

beforeAll(() => {
  // A recording stand-in for telemetry.js, whose CRITICAL_EVENTS entry is
  // covered in test_telemetry.js; the run log reads the channel at call
  // time.
  window.pwaTelemetry = { emit: (event, props) => emitted.push({ event, props }) };
});

beforeEach(async () => {
  emitted.length = 0;
  await window.pwaDb.clear(STORE);
});

afterEach(() => {
  vi.useRealTimers();
});

describe('a run is written with Record off', () => {
  it('writes the entry and its stages with no debug log on the page', async () => {
    expect(window.pwaDebugLog).toBeUndefined();
    expect(log.begin('area-1', 'custom', { name: 'Box' })).toBe(true);
    await log.stage('area-1', 'plan', { planned: 1, ok: 1 });
    await log.stage('area-1', 'warm', { planned: 2, ok: 2, failed: 0, failures: [] });
    await log.end('area-1', 'ok');
    const rows = await stored();
    expect(rows).toHaveLength(1);
    expect(rows[0]).toMatchObject({ areaId: 'area-1', kind: 'custom', name: 'Box', outcome: 'ok' });
    expect(rows[0].stages.map((s) => s.stage)).toEqual(['plan', 'warm']);
    expect(emitted).toEqual([]);
  });
});

describe('five runs per area', () => {
  it('keeps the newest five and leaves other areas alone', async () => {
    log.begin('other', 'region');
    await log.end('other', 'ok');
    log.release('other');
    for (let i = 0; i < 7; i += 1) {
      log.begin('area-5', 'region', { name: `run ${i}` });
      await log.end('area-5', 'ok');
      log.release('area-5');
    }
    const rows = await stored();
    const mine = rows.filter((r) => r.areaId === 'area-5').map((r) => r.name);
    expect(mine).toEqual(['run 2', 'run 3', 'run 4', 'run 5', 'run 6']);
    expect(rows.filter((r) => r.areaId === 'other')).toHaveLength(1);
    const read = await log.runs('area-5');
    expect(read[0].name).toBe('run 6');
  });
});

describe('a Sync is one entry', () => {
  it('a repair begun inside a Sync joins it rather than starting its own', async () => {
    expect(log.begin('area-s', 'sync')).toBe(true);
    expect(log.begin('area-s', 'sync')).toBe(false);
    await log.stage('area-s', 'warm', { planned: 1, ok: 1 });
    log.leave('area-s');
    await log.end('area-s', 'ok');
    const rows = await stored();
    expect(rows).toHaveLength(1);
    expect(rows[0].kind).toBe('sync');
  });
});

describe('fetchFailed', () => {
  it('records a request made outside the worker on the newest run', async () => {
    log.begin('area-f', 'region');
    log.fetchFailed('content-plan', '/api/area-items/?bbox=1,2,3,4', { status: 503 });
    log.fetchFailed('content-plan', '/api/area-content/', { error: new TypeError('Failed to fetch') });
    await log.stage('area-f', 'content-plan', { planned: 3, ok: 1 });
    await log.end('area-f', 'ok');
    const [row] = await stored();
    expect(row.failures).toEqual([
      { stage: 'content-plan', path: '/api/area-items/', status: 503, kind: 'server', detail: 'other' },
      { stage: 'content-plan', path: '/api/area-content/', status: null, kind: 'connection', detail: 'Failed to fetch' },
    ]);
  });
});

describe('telemetry', () => {
  it('a failed run sends one critical event, at most five failures and no query strings', async () => {
    const failures = Array.from({ length: 8 }, (_, i) => ({
      url: `https://tiles.test/${i}.pbf?token=abc`,
      status: 404,
      why: 'other',
      detail: 'status',
    }));
    log.begin('area-t', 'region');
    await log.stage('area-t', 'warm', { planned: 8, ok: 0, failed: 8, failures });
    await log.end('area-t', 'failed');
    await log.end('area-t', 'failed');
    expect(emitted).toHaveLength(1);
    const { event, props } = emitted[0];
    expect(event).toBe('pwa.download.failed');
    expect(props.failures).toHaveLength(5);
    expect(JSON.stringify(props)).not.toContain('?');
    expect(props).toMatchObject({ run_kind: 'region', stage: 'warm', kind: 'not-found' });
    // The stored entry keeps all eight.
    const [row] = await stored();
    expect(row.failures).toHaveLength(8);
  });

  it('a pre-warm exit is reported and ends the run', async () => {
    log.begin('area-x', 'region');
    await log.exit('area-x', 'plan', 'blob-failed', new Error('region-basemap-tiles 500'));
    expect(log.isActive('area-x')).toBe(false);
    expect(emitted.map((e) => e.props.reason)).toEqual(['blob-failed']);
    const [row] = await stored();
    expect(row.stages[0].reason).toBe('blob-failed: region-basemap-tiles 500');
  });
});

function runningEntry(areaId, updatedAt) {
  return {
    areaId,
    kind: 'region',
    name: '',
    startedAt: '2000-01-01T00:00:00.000Z',
    updatedAt,
    endedAt: null,
    outcome: 'running',
    stages: [{ stage: 'warm', startedAt: '2000-01-01T00:00:00.000Z', endedAt: null, planned: 9, ok: 3, failed: 0, reason: null, failures: [] }],
    failures: [],
  };
}

describe('a closed page’s run', () => {
  it('reads as stopped once its heartbeat is stale, and is reported once', async () => {
    await window.pwaDb.put(STORE, runningEntry('area-c', '2000-01-01T00:00:00.000Z'));
    expect((await log.runs('area-c'))[0].outcome).toBe('stopped');
    expect(await log.sweep()).toBe(1);
    expect(await log.sweep()).toBe(0);
    expect(emitted).toHaveLength(1);
    expect(emitted[0].props).toMatchObject({ outcome: 'stopped', kind: 'stopped', stage: 'warm' });
    const [row] = await stored();
    expect(row).toMatchObject({ outcome: 'stopped', reported: true });
  });
});

describe('a run another tab is still writing', () => {
  it('reads as running and is neither swept nor reported', async () => {
    // Begun long ago, but its page stamped a heartbeat just now.
    await window.pwaDb.put(STORE, runningEntry('area-o', new Date().toISOString()));
    expect((await log.runs('area-o'))[0].outcome).toBe('running');
    expect(await log.sweep()).toBe(0);
    expect(emitted).toEqual([]);
    const [row] = await stored();
    expect(row.outcome).toBe('running');
    expect(row.reported).toBeUndefined();
  });
});

describe('the heartbeat', () => {
  it('stamps updatedAt on every write and on a timer while running, then stops', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval', 'Date'] });
    vi.setSystemTime(new Date('2026-11-29T10:00:00.000Z'));
    log.begin('area-h', 'region');
    await log.flush();
    expect((await window.pwaDb.getAll(STORE))[0].updatedAt).toBe('2026-11-29T10:00:00.000Z');
    vi.advanceTimersByTime(window.pwaDownloadRunLogCore.HEARTBEAT_MS);
    await log.flush();
    expect((await window.pwaDb.getAll(STORE))[0].updatedAt).toBe('2026-11-29T10:00:15.000Z');
    await log.end('area-h', 'ok');
    const ended = (await window.pwaDb.getAll(STORE))[0].updatedAt;
    vi.setSystemTime(new Date('2026-11-29T10:05:00.000Z'));
    vi.advanceTimersByTime(window.pwaDownloadRunLogCore.HEARTBEAT_MS * 3);
    await log.flush();
    expect((await window.pwaDb.getAll(STORE))[0].updatedAt).toBe(ended);
  });
});

describe('a first write that fails', () => {
  it('does not add a second row for the same run', async () => {
    // The add that would mint the id fails once (a full disk, say); a
    // later write must not add the run again as a new row.
    const add = vi.spyOn(IDBObjectStore.prototype, 'add').mockImplementationOnce(() => {
      throw new DOMException('full', 'QuotaExceededError');
    });
    try {
      log.begin('area-d', 'region');
      await log.flush();
      await log.stage('area-d', 'plan', { planned: 1, ok: 1 });
      await log.end('area-d', 'ok');
    } finally {
      add.mockRestore();
    }
    expect((await stored()).filter((row) => row.areaId === 'area-d')).toHaveLength(0);
  });
});

describe('a late base-layer stage', () => {
  it('lands on the run it was held for, minutes after it ended, and on no other', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'setInterval', 'clearInterval', 'Date'] });
    vi.setSystemTime(new Date('2026-11-29T10:00:00.000Z'));
    log.begin('area-b', 'region', { name: 'first' });
    // Held before the area settles, as the runner holds it for its top-up.
    const held = log.hold('area-b');
    await log.stage('area-b', 'warm', { planned: 2, ok: 2 });
    await log.end('area-b', 'ok');
    // Still held: the run stays the area's, though it has ended.
    expect(log.isActive('area-b')).toBe(false);

    // Five minutes on, past any fixed timeout.
    vi.advanceTimersByTime(5 * 60000);
    vi.setSystemTime(new Date('2026-11-29T10:05:00.000Z'));
    await held.stage('base-layer', {
      planned: 3,
      ok: 2,
      failed: 1,
      failures: [{ url: '/base/7/66/45.pbf', status: 404, why: 'other', detail: 'status' }],
    });
    held.release();

    // A new run of the same area, begun after the release, is its own.
    expect(log.begin('area-b', 'region', { name: 'second' })).toBe(true);
    await log.stage('area-b', 'warm', { planned: 1, ok: 1 });
    await log.end('area-b', 'ok');
    await log.flush();
    vi.useRealTimers();

    const rows = (await stored()).filter((row) => row.areaId === 'area-b');
    const first = rows.find((row) => row.name === 'first');
    const second = rows.find((row) => row.name === 'second');
    expect(first.stages.map((s) => s.stage)).toEqual(['warm', 'base-layer']);
    expect(first.failures).toEqual([
      { stage: 'base-layer', path: '/base/7/66/45.pbf', status: 404, kind: 'not-found', detail: 'status' },
    ]);
    expect(second.stages.map((s) => s.stage)).toEqual(['warm']);
  });

  it('keeps a held run from a new begin, and lets it go on release', async () => {
    log.begin('area-r', 'region', { name: 'first' });
    const held = log.hold('area-r');
    await log.end('area-r', 'ok');
    // The ended run is held: a new begin starts a fresh entry, and the
    // held writes still go to the first.
    expect(log.begin('area-r', 'region', { name: 'second' })).toBe(true);
    await held.stage('base-layer', { planned: 1, ok: 1 });
    held.release();
    held.release();
    await log.end('area-r', 'ok');
    await log.flush();
    const rows = (await stored()).filter((row) => row.areaId === 'area-r');
    expect(rows.find((r) => r.name === 'first').stages.map((s) => s.stage)).toEqual(['base-layer']);
    expect(rows.find((r) => r.name === 'second').stages).toEqual([]);
    // Ended and released: the area has no run left to write to.
    await log.stage('area-r', 'verify', { planned: 1, ok: 1 });
    await log.flush();
    const again = (await stored()).filter((row) => row.areaId === 'area-r');
    expect(again.every((r) => r.stages.every((s) => s.stage !== 'verify'))).toBe(true);
  });

  it('an ended run with no hold leaves at once', async () => {
    log.begin('area-n', 'region');
    await log.end('area-n', 'ok');
    expect(log.begin('area-n', 'region')).toBe(true);
    await log.end('area-n', 'ok');
    expect(log.hold('nobody')).toBeTruthy();
  });
});
