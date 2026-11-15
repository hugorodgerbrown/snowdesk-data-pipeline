/*
 * tests/js/test_today_seen.js — Vitest unit tests for static/js/today_seen.js.
 *
 * Opening Today marks this device's alerts seen: it writes now, as an ISO
 * string in UTC, under the key static/js/today_panel.js compares the newest
 * alert's time with, so an alert sent before the visit no longer lights the
 * dot, and one sent after does. Refused storage is harmless.
 *
 * SNOW-1507: the rule is shared as window.pwaTodaySeen, for the Today page
 * (which marks itself `data-today-mark-seen`, so loading the file marks the
 * alerts seen) and the map's Today card (which loads it in its bundle and
 * calls it on every open; loading it there marks nothing).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const KEY = 'snowdesk:alerts-seen';

async function load() {
  vi.resetModules();
  await import('../../static/js/today_seen.js');
}

beforeEach(() => {
  window.localStorage.clear();
  document.body.innerHTML = '';
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-11-15T17:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  delete window.pwaTodaySeen;
});

describe('opening the Today page', () => {
  beforeEach(() => {
    document.body.innerHTML = '<div data-today-mark-seen></div>';
  });

  it('writes now under the alert dot key', async () => {
    await load();
    expect(window.localStorage.getItem(KEY)).toBe('2026-11-15T17:00:00.000Z');
  });

  it('sorts after an alert sent before it and before one sent after', async () => {
    window.localStorage.setItem(KEY, '2026-11-14T08:00:00+00:00');
    await load();
    const seen = window.localStorage.getItem(KEY);
    // today_panel.js shows the dot while newest > seen, as strings.
    expect('2026-11-15T16:59:59.999999+00:00' > seen).toBe(false);
    expect('2026-11-15T17:00:01+00:00' > seen).toBe(true);
  });

  it('does nothing visible when storage is refused', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('refused');
    });
    await expect(load()).resolves.toBeUndefined();
  });
});

describe('the shared helper', () => {
  it('marks nothing when loaded on the map', async () => {
    await load();
    expect(window.localStorage.getItem(KEY)).toBeNull();
    expect(window.pwaTodaySeen.KEY).toBe(KEY);
  });

  it('reads the last opening, "" before any', async () => {
    await load();
    expect(window.pwaTodaySeen.read()).toBe('');
    window.localStorage.setItem(KEY, '2026-11-14T08:00:00+00:00');
    expect(window.pwaTodaySeen.read()).toBe('2026-11-14T08:00:00+00:00');
  });

  it('marks the alerts seen as of now when asked', async () => {
    await load();
    window.pwaTodaySeen.markSeen();
    expect(window.localStorage.getItem(KEY)).toBe('2026-11-15T17:00:00.000Z');
  });

  it('reads "" when storage is refused', async () => {
    await load();
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('refused');
    });
    expect(window.pwaTodaySeen.read()).toBe('');
    expect(() => window.pwaTodaySeen.markSeen()).not.toThrow();
  });
});
