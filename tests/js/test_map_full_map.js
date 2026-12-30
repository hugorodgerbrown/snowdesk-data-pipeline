/*
 * tests/js/test_map_full_map.js — full map's wiring on /map/
 * (static/js/map_full_map.js, SNOW-1597).
 *
 * Pinned: a press on the toggle flips data-full-map on <html>, its
 * aria-pressed (its name staying "Full map"), keeps the choice and has the
 * map measure its container again; the state map.html restored at boot is
 * pressed;
 * the header's Locate me presses the map's own; the header's compass turns
 * the map north and is marked data-rotated only while the map is turned.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** A map that turns, and calls its rotate listeners on a turn. */
function fakeMap(bearing = 0) {
  const listeners = {};
  const map = {
    bearing,
    on: (type, fn) => { (listeners[type] = listeners[type] || []).push(fn); },
    off: (type, fn) => {
      listeners[type] = (listeners[type] || []).filter((each) => each !== fn);
    },
    getBearing: () => map.bearing,
    move: (originalEvent) => {
      for (const fn of listeners.movestart || []) fn({ originalEvent });
    },
    easeTo: vi.fn((options) => { if ('bearing' in options) map.turn(options.bearing); }),
    resize: vi.fn(),
    turn: (to) => {
      map.bearing = to;
      for (const fn of listeners.rotate || []) fn();
    },
  };
  return map;
}

async function boot(map) {
  document.body.innerHTML = `
    <div>
      <button id="map-full-compass" type="button"><svg data-compass-needle></svg></button>
      <button id="map-full-locate" type="button"></button>
      <button id="map-full-toggle" type="button" aria-pressed="false" aria-label="Full map"></button>
    </div>
    <button id="locate-toggle" type="button"></button>
    <button id="map-full-credits-toggle" type="button" aria-expanded="false"></button>`;
  window.snowdeskMapState = { map };
  vi.resetModules();
  await import('../../static/js/map_compass.js');
  await import('../../static/js/map_full_map_core.js');
  await import('../../static/js/map_full_map.js');
  return {
    toggle: document.getElementById('map-full-toggle'),
    locate: document.getElementById('map-full-locate'),
    compass: document.getElementById('map-full-compass'),
    credits: document.getElementById('map-full-credits-toggle'),
  };
}

const root = document.documentElement;

describe('map_full_map', () => {
  beforeEach(() => {
    root.removeAttribute('data-full-map');
    localStorage.clear();
    vi.stubGlobal('requestAnimationFrame', (fn) => { fn(); return 0; });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.snowdeskMapState;
  });

  it('turns full map on and off, keeping the choice', async () => {
    const map = fakeMap();
    const { toggle } = await boot(map);

    toggle.click();
    expect(root.hasAttribute('data-full-map')).toBe(true);
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(toggle.getAttribute('aria-label')).toBe('Full map');
    expect(localStorage.getItem('snowdesk.map.full_map')).toBe('1');
    expect(map.resize).toHaveBeenCalledTimes(1);
    expect(window.pwaMapFullMap.isOn()).toBe(true);

    toggle.click();
    expect(root.hasAttribute('data-full-map')).toBe(false);
    expect(toggle.getAttribute('aria-pressed')).toBe('false');
    expect(toggle.getAttribute('aria-label')).toBe('Full map');
    expect(localStorage.getItem('snowdesk.map.full_map')).toBeNull();
    expect(map.resize).toHaveBeenCalledTimes(2);
  });

  it('presses the toggle for the state the head script restored', async () => {
    root.setAttribute('data-full-map', '');
    const { toggle } = await boot(fakeMap());
    expect(toggle.getAttribute('aria-pressed')).toBe('true');
    expect(toggle.getAttribute('aria-label')).toBe('Full map');
  });

  it('keeps working when storage throws', async () => {
    const { toggle } = await boot(fakeMap());
    const spy = vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('QuotaExceededError');
    });
    toggle.click();
    expect(root.hasAttribute('data-full-map')).toBe(true);
    spy.mockRestore();
  });

  it("presses the map's own Locate me", async () => {
    const { locate } = await boot(fakeMap());
    const own = vi.fn();
    document.getElementById('locate-toggle').addEventListener('click', own);
    locate.click();
    expect(own).toHaveBeenCalledTimes(1);
  });

  it('marks the header compass only while the map is turned', async () => {
    const map = fakeMap(0);
    const { compass } = await boot(map);
    expect(compass.hasAttribute('data-rotated')).toBe(false);
    map.turn(40);
    expect(compass.hasAttribute('data-rotated')).toBe(true);
    expect(compass.querySelector('[data-compass-needle]').style.transform).toBe('rotate(-40deg)');

    compass.click();
    expect(map.easeTo).toHaveBeenCalledWith(expect.objectContaining({ bearing: 0 }));
    expect(compass.hasAttribute('data-rotated')).toBe(false);
  });

  it('boots turned when the stored camera is', async () => {
    const { compass } = await boot(fakeMap(215));
    expect(compass.hasAttribute('data-rotated')).toBe(true);
  });

  it('opens the credits as full map turns on, and folds them as it turns off', async () => {
    const { toggle, credits } = await boot(fakeMap());
    expect(credits.getAttribute('aria-expanded')).toBe('false');
    toggle.click();
    expect(credits.getAttribute('aria-expanded')).toBe('true');
    toggle.click();
    expect(credits.getAttribute('aria-expanded')).toBe('false');
  });

  it('opens the credits when the page boots in full map', async () => {
    root.setAttribute('data-full-map', '');
    const { credits } = await boot(fakeMap());
    expect(credits.getAttribute('aria-expanded')).toBe('true');
  });

  it("folds the credits at the reader's own move, not the map's", async () => {
    const map = fakeMap();
    const { toggle, credits } = await boot(map);
    toggle.click();
    map.move(undefined);
    expect(credits.getAttribute('aria-expanded')).toBe('true');
    map.move(new Event('mousedown'));
    expect(credits.getAttribute('aria-expanded')).toBe('false');
  });

  it('flips the credits on a tap of the (i)', async () => {
    const { toggle, credits } = await boot(fakeMap());
    toggle.click();
    credits.click();
    expect(credits.getAttribute('aria-expanded')).toBe('false');
    credits.click();
    expect(credits.getAttribute('aria-expanded')).toBe('true');
  });

  it('does nothing on a page without the toggle', async () => {
    document.body.innerHTML = '';
    vi.resetModules();
    await import('../../static/js/map_full_map_core.js');
    delete window.pwaMapFullMap;
    await import('../../static/js/map_full_map.js');
    expect(window.pwaMapFullMap).toBeUndefined();
  });
});

describe('beside the sidebar (SNOW-1774)', () => {
  it.each(['names', 'icons'])('hides it and brings it back showing %s', async (nav) => {
    root.setAttribute('data-side-nav', nav);
    const { toggle } = await boot(fakeMap());
    toggle.click();
    // CSS hides the sidebar on these two together (src/css/main.css).
    expect(root.matches('[data-side-nav][data-full-map]')).toBe(true);
    toggle.click();
    expect(root.hasAttribute('data-full-map')).toBe(false);
    expect(root.getAttribute('data-side-nav')).toBe(nav);
    root.removeAttribute('data-side-nav');
  });
});
