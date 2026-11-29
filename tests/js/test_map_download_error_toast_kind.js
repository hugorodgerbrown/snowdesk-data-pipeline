/*
 * tests/js/test_map_download_error_toast_kind.js — a REGION run's
 * quota/budget refusal reads the region copy (SNOW-1137).
 *
 * The quota and budget toasts used to tell every user to "frame a smaller
 * area" — advice a region download cannot take, because a region's
 * outline is the provider's. _map_embed.html now carries a region variant
 * of each, and `revealBasemapDownloadError` picks it when the run's
 * `kind` is 'region'. `runPinnedDownload` carries that kind into the
 * runner's `revealError` dependency, which is the path a budget refusal
 * actually takes.
 *
 * Boots only the two declaration files the functions live in, in one
 * shared scope (see _load_map_bundle.js for why a plain import cannot),
 * and hands the two functions out through a test-only global.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';

const STATIC_JS = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../../static/js');

const FAILED = 'map-download-failed-toast';
const TOAST_IDS = [
  FAILED,
  'map-download-error-toast-quota',
  'map-download-error-toast-budget',
  'map-download-error-toast-quota-region',
  'map-download-error-toast-budget-region',
  'map-download-error-toast-busy',
];

/** The toast ids currently shown. */
function shown() {
  return TOAST_IDS.filter((id) => !document.getElementById(id).classList.contains('hidden'));
}

let api;

beforeEach(() => {
  // SNOW-1582: the failed toast as _toast.html renders it with a link —
  // "Download failed · View log", the link's href the /offline/ base.
  document.body.innerHTML = TOAST_IDS.map((id) =>
    id === FAILED
      ? `<div id="${id}" class="hidden"><span data-toast-body>Download failed</span>` +
        `<span aria-hidden="true">·</span><a href="/offline/" data-toast-link>View log</a></div>`
      : `<div id="${id}" class="hidden"></div>`,
  ).join('');
  const source = ['map_state.js', 'map_basemap_downloads.js']
    .map((name) => readFileSync(path.join(STATIC_JS, name), 'utf8'))
    .join('\n;\n');
  // eslint-disable-next-line no-new-func
  new Function(
    `${source}\n;window.__downloadErrorApi = { reveal: revealBasemapDownloadError, clear: clearBasemapDownloadError, run: runPinnedDownload };`,
  )();
  api = window.__downloadErrorApi;
});

describe('revealBasemapDownloadError', () => {
  it.each(['quota', 'budget'])('shows the region %s copy for a region run', (reason) => {
    api.reveal(reason, 'region');
    expect(shown()).toEqual([`map-download-error-toast-${reason}-region`]);
  });

  it.each(['quota', 'budget'])('keeps the frame-a-smaller-area %s copy otherwise', (reason) => {
    api.reveal(reason);
    expect(shown()).toEqual([`map-download-error-toast-${reason}`]);
  });

  it('falls back to the failed toast for a region run with no reason of its own', () => {
    api.reveal(null, 'region');
    expect(shown()).toEqual([FAILED]);
  });
});

describe('"Download failed · View log" (SNOW-1582)', () => {
  const link = () => document.getElementById(FAILED).querySelector('[data-toast-link]');

  it.each([null, 'network', 'other', 'no-worker', 'offline-forced', 'blob-failed'])(
    'shows Download failed with a View log link to the area for %s',
    (reason) => {
      api.reveal(reason, 'region', null, 'region-CH-4115');
      expect(shown()).toEqual([FAILED]);
      expect(document.getElementById(FAILED).textContent).toContain('Download failed');
      expect(link().textContent).toBe('View log');
      expect(link().getAttribute('href')).toBe('/offline/#area-region-CH-4115');
    },
  );

  it('points the link at the latest failure’s area', () => {
    api.reveal(null, undefined, null, 'custom-one');
    api.reveal('network', undefined, null, 'custom-two');
    expect(link().getAttribute('href')).toBe('/offline/#area-custom-two');
  });

  it('opens /offline/ itself when the area is not known', () => {
    api.reveal(null, undefined, null, 'custom-one');
    api.reveal(null);
    expect(link().getAttribute('href')).toBe('/offline/');
  });

  it.each(['quota', 'budget', 'busy'])('keeps the %s toast and its own message', (reason) => {
    api.reveal(reason, undefined, null, 'custom-one');
    expect(shown()).toEqual([`map-download-error-toast-${reason}`]);
  });

  it('keeps the region quota toast', () => {
    api.reveal('quota', 'region', null, 'region-CH-4115');
    expect(shown()).toEqual(['map-download-error-toast-quota-region']);
  });
});

describe('revealBasemapDownloadError carries the failed urls (SNOW-1331)', () => {
  const failures = [{ url: 'https://tiles.example/7/66/45.pbf', status: 429, why: 'other', detail: 'status' }];
  const carried = (id) => document.getElementById(id).getAttribute('data-failures');

  it('writes the sample to the shown toast, and to no other', () => {
    api.reveal(null, 'region', failures);

    expect(JSON.parse(carried(FAILED))).toEqual(failures);
    expect(TOAST_IDS.filter((id) => carried(id) !== null)).toEqual([FAILED]);
  });

  it('writes at most five, as paths (SNOW-1582)', () => {
    const many = Array.from({ length: 9 }, (_, i) => ({
      url: `https://tiles.example/7/66/${i}.pbf?key=secret`,
      status: 404,
      why: 'other',
      detail: 'status',
    }));
    api.reveal(null, 'region', many);

    const sample = JSON.parse(carried(FAILED));
    expect(sample).toHaveLength(5);
    expect(JSON.stringify(sample)).not.toContain('secret');
  });

  it('clears an earlier sample when a later failure carries none', () => {
    api.reveal(null, 'region', failures);
    api.reveal(null, 'region');

    expect(carried(FAILED)).toBeNull();
  });

  it('drops the sample when a new attempt clears the toasts', () => {
    api.reveal(null, 'region', failures);
    api.clear();

    expect(carried(FAILED)).toBeNull();
  });

  it('writes nothing for an empty sample', () => {
    api.reveal(null, undefined, []);

    expect(carried(FAILED)).toBeNull();
  });
});

describe('clearBasemapDownloadError', () => {
  it.each(['quota', 'budget'])('hides the region %s copy when a new attempt starts', (reason) => {
    api.reveal(reason, 'region');
    api.clear();
    expect(shown()).toEqual([]);
  });
});

describe('runPinnedDownload', () => {
  it("hands a region run's kind to the runner's revealError", async () => {
    self.pwaBasemapDownloadRunner = {
      run: async (deps) => deps.revealError('budget'),
    };
    await api.run({ areaId: 'region-CH-4115', kind: 'region', paint: () => {} });
    expect(shown()).toEqual(['map-download-error-toast-budget-region']);
  });

  it('leaves a custom-area run on the custom copy', async () => {
    self.pwaBasemapDownloadRunner = {
      run: async (deps) => deps.revealError('budget'),
    };
    await api.run({ areaId: 'custom-abc', paint: () => {} });
    expect(shown()).toEqual(['map-download-error-toast-budget']);
  });
});
