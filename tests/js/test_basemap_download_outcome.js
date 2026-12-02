/*
 * tests/js/test_basemap_download_outcome.js — Vitest unit tests for
 * `areaOutcome` and the part rules beside it in
 * static/js/basemap_download_core.js (SNOW-1583).
 *
 * `areaOutcome` decides the Downloads sheet's dot: green when everything
 * is on the device, amber when the map is and something else is not, red
 * when the map is not. It replaced SNOW-649's `downloadSucceeded`, and
 * SNOW-932's `contentOutcome` no longer paints the dot (it still sets the
 * content stamps). Both judged a run as one, so one missing tour marked a
 * fully saved map Incomplete.
 *
 * Getting it wrong is not cosmetic. A green or amber dot is a promise that
 * the area draws offline — a promise redeemed on a mountain with no
 * signal. The runner's own counting (which url lands in which part) is
 * tested in test_basemap_download_runner.js; this file holds the rules
 * over the counts.
 *
 * `basemap_download_core.js` is a browser IIFE with no exports — importing
 * it for side effects publishes a frozen `self.pwaBasemapDownloadCore`.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/basemap_download_core.js';

const { AREA_PARTS, areaOutcome, fetchLanded, retryableFrom, mergeParts, recordOutcome } =
  self.pwaBasemapDownloadCore;

/**
 * A run's parts with everything landed, and `overrides` laid over it.
 *
 * @param {Object} [overrides]
 * @returns {Object}
 */
function parts(overrides) {
  return Object.assign(
    {
      map: { ok: 400, failed: 0 },
      boundaries: { ok: 6, failed: 0 },
      bulletin: { ok: 12, failed: 0 },
      weather: { ok: 4, failed: 0 },
      tours: { ok: 3, failed: 0 },
    },
    overrides || {},
  );
}

describe('areaOutcome — the dot', () => {
  it('reads a run where everything landed as complete', () => {
    expect(areaOutcome(parts())).toBe('complete');
  });

  it('reads one failed tour as usable: the map is on the device', () => {
    expect(areaOutcome(parts({ tours: { ok: 2, failed: 1 } }))).toBe('usable');
  });

  it('reads one failed area tile as unusable', () => {
    expect(areaOutcome(parts({ map: { ok: 399, failed: 1 } }))).toBe('unusable');
  });

  it('reads a base layer that half-landed as unusable: it is the map', () => {
    expect(areaOutcome(parts({ base: { ok: 10, failed: 1 } }))).toBe('unusable');
    expect(areaOutcome(parts({ base: { ok: 11, failed: 0 } }))).toBe('complete');
  });

  it('reads a missing Swiss map as usable: it is not the map', () => {
    expect(areaOutcome(parts({ swiss: { ok: 10, failed: 90 } }))).toBe('usable');
  });

  it('reads a failed boundaries feed as usable', () => {
    expect(areaOutcome(parts({ boundaries: { ok: 5, failed: 1 } }))).toBe('usable');
  });

  it('reads a failed overlay feed as usable', () => {
    expect(areaOutcome(parts({ reports: { ok: 0, failed: 1 } }))).toBe('usable');
  });

  it('never reads a map with nothing landed as downloaded', () => {
    // A vacuous run — no tile sources, no worker — fetched no map at all.
    expect(areaOutcome(parts({ map: { ok: 0, failed: 0 } }))).toBe('unusable');
    expect(areaOutcome({ bulletin: { ok: 3, failed: 0 } })).toBe('unusable');
  });

  it.each([null, undefined, 'nope', 42])('reads %p as unusable', (input) => {
    expect(areaOutcome(input)).toBe('unusable');
  });

  it('ignores hostile counts rather than reading them as failures', () => {
    expect(areaOutcome(parts({ tours: { ok: 1, failed: -3 } }))).toBe('complete');
    expect(areaOutcome(parts({ tours: { ok: 1, failed: '2' } }))).toBe('complete');
  });

  it('lists the map first among the parts', () => {
    expect(AREA_PARTS[0]).toBe('map');
    expect(AREA_PARTS).toContain('base');
    expect(AREA_PARTS).toContain('boundaries');
  });
});

describe('fetchLanded — a repair or delta judged whole', () => {
  it('is true when something landed and nothing failed', () => {
    expect(fetchLanded({ bulletin: { ok: 3, failed: 0 } })).toBe(true);
  });

  it('is false when anything failed', () => {
    expect(fetchLanded({ map: { ok: 3, failed: 0 }, weather: { ok: 0, failed: 1 } })).toBe(false);
  });

  it('is false when nothing landed', () => {
    expect(fetchLanded({ map: { ok: 0, failed: 0 } })).toBe(false);
    expect(fetchLanded(null)).toBe(false);
  });
});

describe('retryableFrom — only when retrying can help', () => {
  it.each(['connection', 'server', 'stopped'])('retries a %s failure', (kind) => {
    expect(retryableFrom([{ kind: kind }])).toBe(true);
  });

  it.each(['not-found', 'storage', 'other'])('never retries a %s failure alone', (kind) => {
    expect(retryableFrom([{ kind: kind }])).toBe(false);
  });

  it('retries when any one failure can be mended', () => {
    expect(retryableFrom(['not-found', 'server'])).toBe(true);
  });

  it('has nothing to retry with no failures', () => {
    expect(retryableFrom([])).toBe(false);
    expect(retryableFrom(null)).toBe(false);
  });
});

describe('mergeParts — a sync over a record', () => {
  it('updates only the parts the run fetched', () => {
    const prior = parts({ map: { ok: 390, failed: 10 }, tours: { ok: 2, failed: 1 } });
    const merged = mergeParts(prior, { map: { ok: 10, failed: 0 } });

    expect(merged.map).toEqual({ ok: 400, failed: 0 });
    expect(merged.tours).toEqual({ ok: 2, failed: 1 });
    expect(areaOutcome(merged)).toBe('usable');
  });

  it('keeps what a part still could not fetch', () => {
    const merged = mergeParts({ tours: { ok: 2, failed: 3 } }, { tours: { ok: 1, failed: 2 } });

    expect(merged.tours).toEqual({ ok: 3, failed: 2 });
  });

  it('adds a part the record did not have', () => {
    expect(mergeParts(null, { swiss: { ok: 5, failed: 0 } })).toEqual({ swiss: { ok: 5, failed: 0 } });
  });
});

describe('recordOutcome — a stored record, and a legacy one', () => {
  it('reads the outcome a record stores', () => {
    expect(recordOutcome({ outcome: 'usable' })).toBe('usable');
    expect(recordOutcome({ outcome: 'unusable' })).toBe('unusable');
  });

  it('reads an orphaned bucket, with no record, as unusable', () => {
    expect(recordOutcome(null)).toBe('unusable');
  });

  it('reads a legacy contentIncomplete record as usable', () => {
    expect(recordOutcome({ contentIncomplete: true, verified: { map: 'yes' } })).toBe('usable');
  });

  it('reads a legacy record missing a render dependency as unusable', () => {
    expect(recordOutcome({ verified: { map: 'yes' } }, { depsMissing: true })).toBe('unusable');
  });

  it('reads a legacy record whose tiles a probe found short as unusable', () => {
    expect(recordOutcome({}, { tilesHeld: false })).toBe('unusable');
    expect(recordOutcome({ verified: { map: 'no', reason: 'tiles' } })).toBe('unusable');
  });

  it('reads a legacy record missing its Swiss map as usable', () => {
    expect(recordOutcome({ verified: { map: 'yes' } }, { swissMissing: true })).toBe('usable');
  });

  it('reads a legacy record missing its terrain as usable', () => {
    expect(recordOutcome({ verified: { map: 'no', reason: 'terrain' } }, { terrainMissing: true })).toBe(
      'usable',
    );
  });

  it('reads a legacy record with everything present as complete', () => {
    expect(recordOutcome({ verified: { map: 'yes' } })).toBe('complete');
    expect(recordOutcome({}, { tilesHeld: true })).toBe('complete');
  });

  it('has no answer for a legacy record nothing has checked', () => {
    expect(recordOutcome({})).toBeNull();
  });

  it('lets a probe that finds the map short outrank a stored outcome', () => {
    expect(recordOutcome({ outcome: 'complete' }, { depsMissing: true })).toBe('unusable');
  });

  it('shows a complete record still to gain its Swiss map amber', () => {
    expect(recordOutcome({ outcome: 'complete' }, { swissMissing: true })).toBe('usable');
  });
});

describe('recordOutcome — the Winter map past the border (SNOW-1473)', () => {
  it('reads a Winter area short of its part past the border as unusable', () => {
    expect(recordOutcome({ outcome: 'complete' }, { beyondMissing: true })).toBe('unusable');
    expect(recordOutcome({ verified: { map: 'yes' } }, { beyondMissing: true })).toBe('unusable');
  });

  it('keeps a whole one green, and missing terrain or content amber', () => {
    expect(recordOutcome({ outcome: 'complete' }, { beyondMissing: false, tilesHeld: true })).toBe('complete');
    expect(recordOutcome({ outcome: 'complete' }, { terrainMissing: true })).toBe('usable');
    expect(recordOutcome({ outcome: 'usable' }, { beyondMissing: false })).toBe('usable');
  });
});
