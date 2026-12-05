/*
 * tests/js/test_map_boot_watchdog_core.js — the map boot watchdog's pure
 * half (static/js/map_boot_watchdog_core.js, SNOW-1624).
 *
 * Pinned: no stall while the map starts inside 10 s; a stall at 10 s; an
 * automatic reload due at 20 s, but never once tapped, started or marked;
 * a late start restoring the rendered roundel and clearing the mark; a
 * storage that throws costing nothing; and an envelope the receiver
 * (apps/analytics/schema.py) accepts, naming nobody.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_boot_watchdog_core.js';

const core = self.pwaMapBootWatchdogCore;

/** A Storage that keeps its items in a Map. */
function memoryStorage() {
  const items = new Map();
  return {
    getItem: (key) => (items.has(key) ? items.get(key) : null),
    setItem: (key, value) => { items.set(key, String(value)); },
    removeItem: (key) => { items.delete(key); },
    items,
  };
}

/** A Storage whose every call throws, as Safari's private browsing does. */
const throwing = {
  getItem: () => { throw new Error('SecurityError'); },
  setItem: () => { throw new Error('QuotaExceededError'); },
  removeItem: () => { throw new Error('SecurityError'); },
};

describe('the deadlines', () => {
  it('are 10 s to the stall and 10 s more to the reload', () => {
    expect(core.STALL_MS).toBe(10000);
    expect(core.RELOAD_MS).toBe(10000);
    expect(core.ATTRIBUTE).toBe('data-map-started');
  });

  it('see no stall when the map started before 10 s', () => {
    expect(core.isStalled(9999, false)).toBe(false);
    expect(core.isStalled(12000, true)).toBe(false);
  });

  it('see a stall at 10 s with no start', () => {
    expect(core.isStalled(10000, false)).toBe(true);
  });
});

describe('the automatic reload', () => {
  const base = { elapsedMs: 20000, started: false, tapped: false, marked: false };

  it('is due at 20 s', () => {
    expect(core.autoReloadDue({ ...base, elapsedMs: 19999 })).toBe(false);
    expect(core.autoReloadDue(base)).toBe(true);
  });

  it('is not due while the session mark is set', () => {
    expect(core.autoReloadDue({ ...base, marked: true })).toBe(false);
  });

  it('is not due once tapped or started', () => {
    expect(core.autoReloadDue({ ...base, tapped: true })).toBe(false);
    expect(core.autoReloadDue({ ...base, started: true })).toBe(false);
  });
});

describe('the roundel', () => {
  it('pulses while stalled', () => {
    expect(core.roundelState({ stalled: true, started: false, always: false }))
      .toEqual({ hidden: false, pulsing: true });
  });

  it('stays hidden before a stall unless the switch keeps it on show', () => {
    expect(core.roundelState({ stalled: false, started: false, always: false }))
      .toEqual({ hidden: true, pulsing: false });
    expect(core.roundelState({ stalled: false, started: false, always: true }))
      .toEqual({ hidden: false, pulsing: false });
  });

  it('goes back to its rendered state on a late start', () => {
    expect(core.roundelState({ stalled: true, started: true, always: false }))
      .toEqual({ hidden: true, pulsing: false });
    expect(core.roundelState({ stalled: true, started: true, always: true }))
      .toEqual({ hidden: false, pulsing: false });
  });
});

describe('the session mark', () => {
  it('is set, read and cleared per path', () => {
    const storage = memoryStorage();
    expect(core.hasMark(storage, '/map/')).toBe(false);
    expect(core.setMark(storage, '/map/')).toBe(true);
    expect(core.hasMark(storage, '/map/')).toBe(true);
    expect(core.hasMark(storage, '/other/')).toBe(false);
    core.clearMark(storage, '/map/');
    expect(core.hasMark(storage, '/map/')).toBe(false);
  });

  it('cannot be kept where storage throws or is missing', () => {
    expect(core.hasMark(throwing, '/map/')).toBe(false);
    expect(core.setMark(throwing, '/map/')).toBe(false);
    expect(() => core.clearMark(throwing, '/map/')).not.toThrow();
    expect(core.setMark(null, '/map/')).toBe(false);
    expect(core.hasMark(null, '/map/')).toBe(false);
  });
});

describe('telemetry', () => {
  it('is off only for a literal "0", as telemetry.js reads it', () => {
    expect(core.telemetryEnabled('0')).toBe(false);
    expect(core.telemetryEnabled('1')).toBe(true);
    expect(core.telemetryEnabled(null)).toBe(true);
  });

  it('builds a valid envelope with only the path and elapsed time', () => {
    const envelope = core.buildEnvelope({
      path: '/map/',
      elapsedMs: 10003.4,
      clientVersion: 'abc123',
      now: new Date('2026-12-05T08:00:00Z'),
    });
    expect(envelope).toEqual({
      event: 'map.boot_stalled',
      timestamp: '2026-12-05T08:00:00.000Z',
      client_version: 'abc123',
      session_id: null,
      user_id: null,
      platform: null,
      install_state: null,
      sw_state: null,
      connection: null,
      properties: { path: '/map/', elapsed_ms: 10003 },
    });
  });
});
