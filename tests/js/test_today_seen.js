/*
 * tests/js/test_today_seen.js — Vitest unit tests for static/js/today_seen.js.
 *
 * Opening the Today page marks this device's alerts seen: it writes now, as
 * an ISO string in UTC, under the key static/js/today_panel.js compares the
 * newest alert's time with, so an alert sent before the visit no longer
 * lights the dot, and one sent after does. Refused storage is harmless.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const KEY = 'snowdesk:alerts-seen';

async function load() {
  vi.resetModules();
  await import('../../static/js/today_seen.js');
}

beforeEach(() => {
  window.localStorage.clear();
  vi.useFakeTimers();
  vi.setSystemTime(new Date('2026-11-15T17:00:00Z'));
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('opening the Today page', () => {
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
