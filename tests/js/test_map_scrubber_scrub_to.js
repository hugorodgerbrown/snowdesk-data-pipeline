/*
 * tests/js/test_map_scrubber_scrub_to.js — the `snowdesk:scrub-to`
 * listener's `silent` and `clear` (SNOW-1579).
 *
 * Viewing a trip on the map moves the date row to the trip's day without
 * writing it to `?d=` (`silent`): it is the trip's day, not one the reader
 * chose to keep. Closing the trip, when the address bar named no day
 * before it, puts today back and takes `?d=` off again (`clear`), keeping
 * the mode and the view as every date write does
 * (`pwaMapModeCore.withDate`). Either way the day is committed, so the
 * date row and the map's dated layers move with it.
 *
 * `map_scrubber.js` is loaded on its own against a stubbed scope, the
 * idiom tests/js/test_map_scrubber_future_date.js established, with
 * map_shared.js's real `clearUrlDateParam` and `writeUrlDateParam`.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/scrubber_core.js';
import '../../static/js/calendar_core.js';
import '../../static/js/map_mode_core.js';

const here = path.dirname(fileURLToPath(import.meta.url));
const SHARED = readFileSync(path.join(here, '../../static/js/map_shared.js'), 'utf8');

const SEASON_START = '2026-01-01';
const SEASON_END = '2026-01-11';
const TODAY = '2026-01-06';
const RATINGS = { [TODAY]: { 'CH-4115': 2 } };

/** The scrubber, and #map behind the map_modes flag. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map" data-map-modes-enabled="true"></div>
    <div id="season-scrubber"
         data-today="${TODAY}"
         data-today-pct="50"
         data-season-start="${SEASON_START}"
         data-season-end="${SEASON_END}"
         data-state="loading">
      <div class="season-scrubber-track">
        <div class="season-scrubber-thumb"></div>
      </div>
      <div class="season-scrubber-loading"></div>
    </div>`;
}

/**
 * Load the scrubber with its ratings resolved, or resolving when told.
 *
 * @param {Promise<Object>} [ratings] What `getSeasonRatings` returns;
 *   resolved at once by default.
 * @returns {Promise<Array<Object>>} Every `snowdesk:date-changed` detail
 *   announced, oldest first.
 */
async function loadScrubber(ratings = Promise.resolve(RATINGS)) {
  const shared = new Function(
    `${SHARED}\nreturn { readUrlDateParam, writeUrlDateParam, clearUrlDateParam };`,
  )();
  globalThis.COUNTRY_STATE = { ch: true, fr: false, at: false, it: false };
  globalThis.MAP_READY_PROMISE = Promise.resolve();
  globalThis.MAP_STRINGS = { 'season-unavailable': 'Bulletins unavailable' };
  globalThis.getSeasonRatings = () => ratings;
  globalThis.repaintRegionsForDate = () => {};
  Object.assign(globalThis, shared);

  const commits = [];
  document.addEventListener('snowdesk:date-changed', (e) => { commits.push(e.detail); });

  vi.resetModules();
  await import('../../static/js/map_scrubber.js');
  await new Promise((r) => setTimeout(r, 20));
  return commits;
}

/**
 * Dispatch a scrub-to, as map.js's showTripRoute and clearTripRoute do.
 *
 * @param {Object} detail
 */
function scrubTo(detail) {
  document.dispatchEvent(new CustomEvent('snowdesk:scrub-to', { detail }));
}

beforeEach(() => {
  buildFixture();
});

afterEach(() => {
  document.body.innerHTML = '';
  history.replaceState(null, '', '/');
  for (const name of [
    'COUNTRY_STATE', 'MAP_READY_PROMISE', 'MAP_STRINGS', 'getSeasonRatings',
    'repaintRegionsForDate', 'readUrlDateParam', 'writeUrlDateParam', 'clearUrlDateParam',
  ]) {
    delete globalThis[name];
  }
});

describe('snowdesk:scrub-to', () => {
  it('silent commits the day and leaves the URL alone', async () => {
    history.replaceState(null, '', '/map/?d=2026-01-03&mode=terrain');
    const commits = await loadScrubber();

    scrubTo({ date: '2026-01-05', silent: true });

    expect(commits.at(-1)).toEqual({ date: '2026-01-05', source: 'scrubber' });
    expect(location.search).toBe('?d=2026-01-03&mode=terrain');
  });

  it('silent reaches a day before the data, as any scrub-to does', async () => {
    history.replaceState(null, '', '/map/');
    const commits = await loadScrubber();

    scrubTo({ date: '2019-03-13', silent: true });

    expect(commits.at(-1).date).toBe('2019-03-13');
    expect(location.search).toBe('');
  });

  it('clear commits the day and removes ?d=, keeping ?mode=terrain and ?view=3d', async () => {
    history.replaceState(null, '', '/map/?d=2026-01-03&mode=terrain&view=3d#CH-4115');
    const commits = await loadScrubber();

    scrubTo({ date: TODAY, clear: true });

    expect(commits.at(-1)).toEqual({ date: TODAY, source: 'scrubber' });
    expect(location.search).toBe('?mode=terrain&view=3d');
    expect(location.hash).toBe('#CH-4115');
  });

  it('clear leaves a bare URL bare', async () => {
    history.replaceState(null, '', '/map/?d=2026-01-03');
    await loadScrubber();

    scrubTo({ date: TODAY, clear: true });

    expect(location.pathname + location.search).toBe('/map/');
  });

  it('with neither, writes ?d= as a pick does', async () => {
    history.replaceState(null, '', '/map/?mode=terrain');
    await loadScrubber();

    scrubTo({ date: '2026-01-04' });

    expect(location.search).toBe('?d=2026-01-04&mode=terrain');
  });

  it('a trip opened before the ratings load keeps its day over a boot ?d=', async () => {
    history.replaceState(null, '', '/map/?d=2026-01-03');
    let resolveRatings = () => {};
    const ratings = new Promise((r) => { resolveRatings = () => r(RATINGS); });
    const commits = await loadScrubber(ratings);

    scrubTo({ date: '2026-01-05', silent: true });
    resolveRatings();
    await new Promise((r) => setTimeout(r, 20));

    expect(commits.at(-1).date).toBe('2026-01-05');
    expect(commits.some((c) => c.date === '2026-01-03')).toBe(false);
  });
});
