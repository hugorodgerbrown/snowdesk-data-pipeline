/*
 * tests/js/test_map_download_run_log.js — the failures a download's log
 * hears from outside the worker (SNOW-1582).
 *
 * The content plan's requests (`fetchAreaJson`, `fetchAreaTours`) and the
 * region's tile list (`loadBlob`, through the runner) used to swallow every
 * exception and status. Each now reports to the run's log: a rejected
 * fetch, a 404 and a 503 are each recorded with their path, status and
 * kind under `content-plan`, and a failing `loadBlob` ends the run as
 * `blob-failed` with its error.
 *
 * Boots map_state.js and map_basemap_downloads.js in one shared scope (see
 * _load_map_bundle.js for why a plain import cannot) beside the real run
 * log over fake-indexeddb, and the real runner with fake deps.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/db.js';
import '../../static/js/download_run_log_core.js';
import '../../static/js/download_run_log.js';
import '../../static/js/basemap_download_runner.js';

const STATIC_JS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../static/js');
const log = window.pwaDownloadRunLog;
let api;

beforeAll(() => {
  window.pwaTelemetry = { emit: () => {} };
  const source = ['map_state.js', 'map_basemap_downloads.js']
    .map((name) => readFileSync(path.join(STATIC_JS, name), 'utf8'))
    .join('\n;\n');
  // eslint-disable-next-line no-new-func
  new Function(
    `${source}\n;window.__runLogApi = { fetchAreaJson: fetchAreaJson, fetchAreaTours: fetchAreaTours };`,
  )();
  api = window.__runLogApi;
});

let areaSeq = 0;
let areaId;

beforeEach(async () => {
  await window.pwaDb.clear('log:download_runs');
  areaSeq += 1;
  areaId = `area-${areaSeq}`;
  log.begin(areaId, 'custom');
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function failures() {
  await log.stage(areaId, 'content-plan', {});
  await log.end(areaId, 'failed');
  await log.flush();
  const [row] = await log.runs(areaId);
  return row.failures;
}

const answer = (status, body = {}) => ({
  ok: status >= 200 && status < 300,
  status,
  headers: { get: () => '' },
  json: async () => body,
});

describe('fetchAreaJson', () => {
  const valid = () => true;

  it('records a rejected fetch as no connection', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Failed to fetch')));
    expect(await api.fetchAreaJson('/api/area-content/', [6, 45, 7, 46], valid)).toBeNull();
    expect(await failures()).toEqual([
      { stage: 'content-plan', path: '/api/area-content/', status: null, kind: 'connection', detail: 'Failed to fetch' },
    ]);
  });

  it.each([
    [404, 'not-found'],
    [503, 'server'],
  ])('records a %s with its status and kind', async (status, kind) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(answer(status)));
    expect(await api.fetchAreaJson('/api/area-items/', [6, 45, 7, 46], valid)).toBeNull();
    expect(await failures()).toEqual([
      { stage: 'content-plan', path: '/api/area-items/', status, kind, detail: 'status' },
    ]);
  });

  it('records a body that is not the endpoint’s shape', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(answer(200, { nope: true })));
    expect(await api.fetchAreaJson('/api/area-content/', [6, 45, 7, 46], () => false)).toBeNull();
    expect(await failures()).toEqual([
      { stage: 'content-plan', path: '/api/area-content/', status: 200, kind: 'other', detail: 'shape' },
    ]);
  });

  it('records nothing for an answer that is fine', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(answer(200, { ok: 1 })));
    expect(await api.fetchAreaJson('/api/area-content/', [6, 45, 7, 46], valid)).toEqual({ ok: 1 });
    expect(await failures()).toEqual([]);
  });
});

describe('fetchAreaTours', () => {
  let mapEl;

  beforeEach(() => {
    self.pwaBasemapDownloadCore = {
      tourBoxes: () => [[6, 45, 7, 46]],
      tourBoxURL: (base, box) => `${base}?bbox=${box.join(',')}`,
      tourPlan: () => ({ tours: [], short: true }),
    };
    mapEl = document.createElement('div');
    mapEl.dataset.skiToursUrl = '/api/ski-tours/';
  });

  afterEach(() => {
    delete self.pwaBasemapDownloadCore;
  });

  it('records a rejected fetch', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('Load failed')));
    await api.fetchAreaTours(mapEl, [6, 45, 7, 46]);
    expect(await failures()).toEqual([
      { stage: 'content-plan', path: '/api/ski-tours/', status: null, kind: 'connection', detail: 'Load failed' },
    ]);
  });

  it.each([
    [404, 'not-found'],
    [503, 'server'],
  ])('records a %s with its status and kind', async (status, kind) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(answer(status)));
    await api.fetchAreaTours(mapEl, [6, 45, 7, 46]);
    expect(await failures()).toEqual([
      { stage: 'content-plan', path: '/api/ski-tours/', status, kind, detail: 'status' },
    ]);
  });
});

describe('a failing loadBlob', () => {
  it('ends the run as blob-failed with its error', async () => {
    const revealed = [];
    const paints = [];
    const finish = vi.fn();
    await window.pwaBasemapDownloadRunner.run(
      {
        clearError: () => {},
        revealError: (reason) => revealed.push(reason),
        fitsQuota: async () => true,
        core: () => ({ sourceScaledMb: (mb) => mb }),
        tileSources: () => [['https://tiles.test/{z}/{x}/{y}.pbf']],
        basemapKey: () => 'swisstopo',
        planBudget: async () => null,
        confirmEviction: async () => true,
        evict: async () => {},
        feedUrls: () => [],
        progressGrid: () => ({ update: () => {}, finish: async () => {} }),
        warmCache: () => null,
        isOnline: () => true,
      },
      {
        areaId,
        mb: 1,
        loadBlob: async () => {
          throw new Error('region-basemap-tiles 503');
        },
        paint: (state) => paints.push(state),
        finish,
      },
    );
    await log.flush();
    const [row] = await log.runs(areaId);
    expect(row.outcome).toBe('failed');
    expect(row.stages).toHaveLength(1);
    expect(row.stages[0]).toMatchObject({
      stage: 'plan',
      reason: 'blob-failed: region-basemap-tiles 503',
    });
    expect(paints).toEqual(['busy', 'error']);
    expect(revealed).toEqual([null]);
    expect(finish).not.toHaveBeenCalled();
  });
});
