/*
 * tests/js/test_map_full_map_core.js — full map's pure half
 * (static/js/map_full_map_core.js, SNOW-1597).
 *
 * The stored choice ("1" while on, nothing while off), a storage that
 * throws costing nothing, the next state and when the map
 * counts as turned for the header's compass.
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/map_full_map_core.js';

const core = self.pwaMapFullMapCore;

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

describe('the key and the attribute', () => {
  it('match what map.html restores before the first paint', () => {
    expect(core.KEY).toBe('snowdesk.map.full_map');
    expect(core.ATTRIBUTE).toBe('data-full-map');
  });
});

describe('read and write', () => {
  it('reads off when nothing is stored', () => {
    expect(core.read(memoryStorage())).toBe(false);
  });

  it('keeps "1" while on and removes the key while off', () => {
    const storage = memoryStorage();
    expect(core.write(storage, true)).toBe(true);
    expect(storage.items.get(core.KEY)).toBe('1');
    expect(core.read(storage)).toBe(true);
    expect(core.write(storage, false)).toBe(true);
    expect(storage.items.has(core.KEY)).toBe(false);
    expect(core.read(storage)).toBe(false);
  });

  it('reads anything but "1" as off', () => {
    const storage = memoryStorage();
    storage.setItem(core.KEY, 'true');
    expect(core.read(storage)).toBe(false);
  });

  it('survives a storage that throws or is missing', () => {
    expect(core.read(throwing)).toBe(false);
    expect(core.write(throwing, true)).toBe(false);
    expect(core.read(null)).toBe(false);
    expect(core.write(null, true)).toBe(false);
  });
});

describe('next', () => {
  it('flips the state', () => {
    expect(core.next(false)).toBe(true);
    expect(core.next(true)).toBe(false);
  });
});

describe('isRotated', () => {
  it('is false at north and inside the half-degree band', () => {
    expect(core.isRotated(0)).toBe(false);
    expect(core.isRotated(0.5)).toBe(false);
    expect(core.isRotated(-0.4)).toBe(false);
    expect(core.isRotated(359.8)).toBe(false);
  });

  it('is true once the map is turned either way', () => {
    expect(core.isRotated(0.6)).toBe(true);
    expect(core.isRotated(-40)).toBe(true);
    expect(core.isRotated(180)).toBe(true);
    expect(core.isRotated(215)).toBe(true);
  });

  it('is false for a bearing that is not a number', () => {
    expect(core.isRotated(NaN)).toBe(false);
  });
});

describe('creditsOpen (SNOW-1605)', () => {
  it('opens on entry, from either state', () => {
    expect(core.creditsOpen('enter', false)).toBe(true);
    expect(core.creditsOpen('enter', true)).toBe(true);
  });

  it('flips on a tap', () => {
    expect(core.creditsOpen('tap', false)).toBe(true);
    expect(core.creditsOpen('tap', true)).toBe(false);
  });

  it("folds on the reader's own move only", () => {
    expect(core.creditsOpen('move', true, { user: true })).toBe(false);
    expect(core.creditsOpen('move', true, { user: false })).toBe(true);
    expect(core.creditsOpen('move', true)).toBe(true);
    expect(core.creditsOpen('move', false, { user: true })).toBe(false);
  });

  it('folds on exit', () => {
    expect(core.creditsOpen('exit', true)).toBe(false);
    expect(core.creditsOpen('exit', false)).toBe(false);
  });
});
