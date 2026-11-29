/*
 * tests/js/test_offline_autosync_core.js — Vitest tests for
 * static/js/offline_autosync_core.js (SNOW-1416): what a sync fetches,
 * and which areas a background sync refreshes.
 */

import { beforeAll, describe, expect, it } from 'vitest';

let core;

beforeAll(async () => {
  await import('../../static/js/offline_autosync_core.js');
  core = self.pwaOfflineAutosyncCore;
});

const NOW = new Date('2026-11-04T12:00:00.000Z');
const MINUTES = 60 * 1000;

function ago(minutes) {
  return new Date(NOW.getTime() - minutes * MINUTES).toISOString();
}

const BULLETIN = '/bulletin/CH-1/?date=2026-11-04';
const TOMORROW = '/bulletin/CH-1/?date=2026-11-05';
const TRIP = '/trips/abc/';
const ROUTE = '/trips/abc/route.geojson';
const PLAN = [BULLETIN, TOMORROW, TRIP, ROUTE];
const PERMANENT = new Set([TRIP, ROUTE]);

describe('contentDelta', () => {
  it('fetches only what a fresh area lacks', () => {
    const held = new Set([BULLETIN, TRIP, ROUTE]);

    expect(core.contentDelta(PLAN, held, PERMANENT, { contentAt: ago(10) }, NOW)).toEqual([
      TOMORROW,
    ]);
  });

  it('fetches nothing for a fresh area that holds everything', () => {
    const held = new Set(PLAN);

    expect(core.contentDelta(PLAN, held, PERMANENT, { contentAt: ago(59) }, NOW)).toEqual([]);
  });

  it('refetches the held bulletins of a stale area, and never its held trip', () => {
    const held = new Set(PLAN);

    expect(core.contentDelta(PLAN, held, PERMANENT, { contentAt: ago(61) }, NOW)).toEqual([
      BULLETIN,
      TOMORROW,
    ]);
  });

  it('treats a never-synced or incomplete area as stale', () => {
    const held = new Set(PLAN);

    expect(core.contentDelta(PLAN, held, PERMANENT, {}, NOW)).toEqual([BULLETIN, TOMORROW]);
    expect(
      core.contentDelta(PLAN, held, PERMANENT, { contentAt: ago(5), contentIncomplete: true }, NOW),
    ).toEqual([BULLETIN, TOMORROW]);
  });

  it('fetches a missing trip whatever the age', () => {
    expect(core.contentDelta(PLAN, new Set([BULLETIN, TOMORROW]), PERMANENT, { contentAt: ago(1) }, NOW)).toEqual([
      TRIP,
      ROUTE,
    ]);
  });
});

describe('dueAreas', () => {
  it('is due when content is old or missing', () => {
    const areas = [
      { id: 'old', record: { contentAt: ago(90) } },
      { id: 'never', record: {} },
      { id: 'fresh', record: { contentAt: ago(30) } },
    ];

    expect(core.dueAreas(areas, {}, NOW)).toEqual(['old', 'never']);
  });

  it('does not retry an area attempted within the hour, even when its content is old', () => {
    const areas = [{ id: 'failing', record: { contentAt: ago(600) } }];

    expect(core.dueAreas(areas, { failing: ago(20) }, NOW)).toEqual([]);
    expect(core.dueAreas(areas, { failing: ago(61) }, NOW)).toEqual(['failing']);
  });

  it('answers nothing for no areas', () => {
    expect(core.dueAreas([], {}, NOW)).toEqual([]);
    expect(core.dueAreas(undefined, undefined, NOW)).toEqual([]);
  });

  it('reads an unreadable stamp as stale and an unreadable attempt as long ago', () => {
    const areas = [{ id: 'a', record: { contentAt: 'not a date' } }];

    expect(core.dueAreas(areas, { a: 'nope' }, NOW)).toEqual(['a']);
  });
});

/*
 * SNOW-1583: an amber or red area fetches what is missing by itself, but
 * only when a retry can help — no connection, a server error, a download
 * stopped part way. A 404 or a full phone is never retried.
 */
describe('dueAreas (SNOW-1583)', () => {
  it('picks retryable amber and red areas, however fresh their content', () => {
    const areas = [
      { id: 'amber', record: { outcome: 'usable', retryable: true, contentAt: ago(5) } },
      { id: 'red', record: { outcome: 'unusable', retryable: true, contentAt: ago(5) } },
    ];

    expect(core.dueAreas(areas, {}, NOW)).toEqual(['amber', 'red']);
  });

  it('skips amber and red areas whose only failures are not-found or storage', () => {
    // Neither has `contentAt`: its content fell short, which used to make
    // it stale, and so retried every hour.
    const areas = [
      { id: 'tour-404', record: { outcome: 'usable', retryable: false, contentIncomplete: true } },
      { id: 'full', record: { outcome: 'unusable', retryable: false } },
    ];

    expect(core.dueAreas(areas, {}, NOW)).toEqual([]);
  });

  it('skips a green area whose content is fresh', () => {
    const areas = [{ id: 'green', record: { outcome: 'complete', retryable: false, contentAt: ago(10) } }];

    expect(core.dueAreas(areas, {}, NOW)).toEqual([]);
  });

  it('keeps the hour between attempts for a retry', () => {
    const areas = [{ id: 'red', record: { outcome: 'unusable', retryable: true } }];

    expect(core.dueAreas(areas, { red: ago(20) }, NOW)).toEqual([]);
    expect(core.dueAreas(areas, { red: ago(61) }, NOW)).toEqual(['red']);
  });

  it('says which areas are a retry, which a sync runs whole', () => {
    expect(core.retryDue({ outcome: 'unusable', retryable: true })).toBe(true);
    expect(core.retryDue({ outcome: 'usable', retryable: false })).toBe(false);
    expect(core.retryDue({ outcome: 'complete', retryable: true })).toBe(false);
    expect(core.retryDue({ contentIncomplete: true })).toBe(false);
    expect(core.retryDue(null)).toBe(false);
  });
});
