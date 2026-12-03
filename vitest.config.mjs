// vitest.config.mjs — Vitest configuration for the JS unit-test harness (SNOW-495).
//
// Sub-issue 1 of the SNOW-494 epic. Runner is pinned to Vitest (jsdom
// environment, fake-indexeddb) by the ticket — see docs/client-side-tests.md
// for when to reach for this harness vs Playwright (tests/e2e/).
//
// `include` overrides Vitest's default glob (which requires a `.test.` or
// `.spec.` infix) so tests can use the project's Python-style `test_*.js`
// naming, mirroring `tests/e2e/test_*.py`. No coverage config — JS coverage
// isn't a ticket requirement (the 90% target in CLAUDE.md is Python-only).
//
// `clearMocks: false` keeps the behaviour the suite was written against.
// Vitest 5 turned it on by default, which empties every mock's call history
// before each test. Many files load a worker or module once in `beforeAll`
// and then assert, in separate tests, on what it called while loading (for
// example `importScripts` in test_osm_clip_worker.js); clearing would make
// each of those see zero calls. A test that needs a clean mock clears it
// itself (`vi.clearAllMocks()` / `mockClear()`).

//
// Two projects, one suite. Most files run on the `vmThreads` pool, which
// keeps one worker per thread and gives each file a fresh VM context instead
// of a fresh process. Starting jsdom in a new process per file was 57% of
// the suite's time on CI; on vmThreads the suite ran in 40 s locally against
// 114 s. The files in NEEDS_FORKS fail there, because they reach state a VM
// context does not reset (a service-worker registration's globals, module
// mocks shared across `import()` calls), so they stay on the default
// `forks` pool. A new file that fails only under vmThreads goes in that list.

import { defineConfig } from 'vitest/config';

const NEEDS_FORKS = [
  'tests/js/test_map_custom_area_restore.js',
  'tests/js/test_map_downloads_manager.js',
  'tests/js/test_map_region_download_signin.js',
  'tests/js/test_map_sprite_notice.js',
  'tests/js/test_offline_page_network_mode.js',
  'tests/js/test_sw_register_silent_update.js',
];

const shared = {
  environment: 'jsdom',
  setupFiles: ['./tests/js/setup.js'],
  clearMocks: false,
};

export default defineConfig({
  test: {
    projects: [
      {
        test: {
          ...shared,
          name: 'vm',
          pool: 'vmThreads',
          include: ['tests/js/**/test_*.js'],
          exclude: NEEDS_FORKS,
        },
      },
      {
        test: {
          ...shared,
          name: 'forks',
          pool: 'forks',
          include: NEEDS_FORKS,
        },
      },
    ],
  },
});
