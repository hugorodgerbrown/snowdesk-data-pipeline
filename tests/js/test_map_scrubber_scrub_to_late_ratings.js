/*
 * tests/js/test_map_scrubber_scrub_to_late_ratings.js — a `snowdesk:scrub-to`
 * that lands before the season's ratings (SNOW-1579).
 *
 * A trip opened while the map is still loading names its day in the date
 * row at once, but the danger colours cannot be painted until the ratings
 * arrive. They are painted then, for the day still shown, and never for a
 * day a later commit replaced. Its own file: every scrubber a test loads
 * stays listening on `document`, so one loaded earlier with its ratings
 * in would paint too.
 *
 * The rest of this header describes the shared fixture, as in
 * tests/js/test_map_scrubber_scrub_to.js:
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

describe('snowdesk:scrub-to before the ratings load', () => {
  it('paints the day still shown once they arrive, and never a replaced one', async () => {
    history.replaceState(null, '', '/map/');
    let resolveRatings = () => {};
    const ratings = new Promise((r) => { resolveRatings = () => r(RATINGS); });
    await loadScrubber(ratings);
    const painted = [];
    globalThis.repaintRegionsForDate = (date) => { painted.push(date); };

    scrubTo({ date: '2026-01-05', silent: true });
    expect(painted).toEqual([]);
    scrubTo({ date: '2026-01-04', silent: true });
    resolveRatings();
    await new Promise((r) => setTimeout(r, 20));

    expect(painted).not.toContain('2026-01-05');
    expect(painted.at(-1)).toBe('2026-01-04');
  });
});
