/*
 * tests/js/test_map_compass.js — the map's compass (SNOW-1449, SNOW-1543).
 *
 * Pinned: shown at all times, north-up or turned, the needle turned
 * against the bearing on every rotate, and a press easing back to north
 * without touching the pitch, flat and in 3-D alike.
 *
 * SNOW-1543: pwaMapCompass.attach(map, button) binds a compass to any map
 * (the GPX Explorer's), with no window.snowdeskMapState, and its detach
 * removes both listeners.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

/** A map that turns and tilts, and calls its rotate listeners on a turn. */
function fakeMap(bearing = 0, pitch = 0) {
  const listeners = {};
  const map = {
    bearing,
    pitch,
    on: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); },
    off: (type, fn) => {
      listeners[type] = (listeners[type] || []).filter((each) => each !== fn);
    },
    listenerCount: (type) => (listeners[type] || []).length,
    getBearing: () => map.bearing,
    getPitch: () => map.pitch,
    easeTo: vi.fn((options) => {
      if ('bearing' in options) map.turn(options.bearing);
      if ('pitch' in options) map.pitch = options.pitch;
    }),
    turn: (to) => {
      map.bearing = to;
      for (const fn of listeners.rotate || []) fn();
    },
  };
  return map;
}

async function boot(map) {
  document.body.innerHTML = `
    <button id="map-compass" type="button">
      <svg data-compass-needle></svg>
    </button>`;
  window.snowdeskMapState = { map };
  vi.resetModules();
  await import('../../static/js/map_compass.js');
  return {
    button: document.getElementById('map-compass'),
    needle: document.querySelector('[data-compass-needle]'),
  };
}

describe('map_compass', () => {
  beforeEach(() => {
    document.body.innerHTML = '';
    delete window.snowdeskMapState;
  });

  it('is shown while the map is north-up, its needle up', async () => {
    const { button, needle } = await boot(fakeMap(0));
    expect(button.hidden).toBe(false);
    expect(needle.style.transform).toBe('rotate(0deg)');
  });

  it('stays shown as the map turns, its needle against the bearing', async () => {
    const map = fakeMap(0);
    const { button, needle } = await boot(map);
    map.turn(40);
    expect(button.hidden).toBe(false);
    expect(needle.style.transform).toBe('rotate(-40deg)');
    map.turn(-120);
    expect(needle.style.transform).toBe('rotate(120deg)');
  });

  it('shows at boot on a map the stored camera turned', async () => {
    const { button } = await boot(fakeMap(215));
    expect(button.hidden).toBe(false);
  });

  it('eases back to north on a press and stays shown, flat', async () => {
    const map = fakeMap(30, 0);
    const { button } = await boot(map);
    button.click();
    expect(map.easeTo).toHaveBeenCalledWith(expect.objectContaining({ bearing: 0 }));
    expect(map.easeTo.mock.calls[0][0]).not.toHaveProperty('pitch');
    expect(button.hidden).toBe(false);
  });

  it('keeps the tilt in 3-D', async () => {
    const map = fakeMap(215, 64);
    const { button, needle } = await boot(map);
    expect(needle.style.transform).toBe('rotate(-215deg)');
    button.click();
    expect(map.bearing).toBe(0);
    expect(map.pitch).toBe(64);
  });

  describe('attach (SNOW-1543)', () => {
    /** Load the module on a page with no compass at parse time. */
    async function load() {
      vi.resetModules();
      await import('../../static/js/map_compass.js');
      document.body.innerHTML = `
        <button id="map-compass" type="button">
          <svg data-compass-needle></svg>
        </button>`;
      return {
        button: document.getElementById('map-compass'),
        needle: document.querySelector('[data-compass-needle]'),
      };
    }

    it('reads no snowdeskMapState and binds nothing at parse time without a compass', async () => {
      const read = vi.fn(() => undefined);
      Object.defineProperty(window, 'snowdeskMapState', { get: read, configurable: true });
      vi.resetModules();
      await import('../../static/js/map_compass.js');
      expect(read).not.toHaveBeenCalled();
      expect(typeof window.pwaMapCompass.attach).toBe('function');
      delete window.snowdeskMapState;
    });

    it('turns the needle on rotate and eases north on a press, pitch untouched', async () => {
      const { button, needle } = await load();
      const map = fakeMap(70, 55);
      window.pwaMapCompass.attach(map, button);
      expect(needle.style.transform).toBe('rotate(-70deg)');
      map.turn(10);
      expect(needle.style.transform).toBe('rotate(-10deg)');
      button.click();
      expect(map.easeTo).toHaveBeenCalledTimes(1);
      expect(map.easeTo.mock.calls[0][0]).toEqual(expect.objectContaining({ bearing: 0 }));
      expect(map.easeTo.mock.calls[0][0]).not.toHaveProperty('pitch');
      expect(map.pitch).toBe(55);
    });

    it('removes both listeners on detach', async () => {
      const { button, needle } = await load();
      const map = fakeMap(0);
      const detach = window.pwaMapCompass.attach(map, button);
      expect(map.listenerCount('rotate')).toBe(1);
      detach();
      expect(map.listenerCount('rotate')).toBe(0);
      map.turn(90);
      expect(needle.style.transform).toBe('rotate(0deg)');
      button.click();
      expect(map.easeTo).not.toHaveBeenCalled();
    });
  });
});
