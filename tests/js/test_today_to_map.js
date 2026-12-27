/*
 * tests/js/test_today_to_map.js — the Today page inside the phone's bar by
 * subject (static/js/today_to_map.js, SNOW-1751), with the real gate
 * (phone_tabs_core.js).
 *
 * Pinned here: the page goes on to the map only in the installed app on a
 * phone with the flag on. A tablet, a desktop, a phone's browser and a page
 * without the flag keep it.
 */

import { afterEach, expect, it, vi } from 'vitest';

// jsdom can follow a fragment and no other address, so the map is one here.
const TO = '#the-map';

/** Load the page's two scripts on a screen of this kind. */
async function load({ flag = true, standalone = true, width = 390, marker = true } = {}) {
  document.documentElement.toggleAttribute('data-phone-tabs', flag);
  document.body.innerHTML = marker ? `<div data-today-map-url="${TO}"></div>` : '';
  window.history.replaceState(null, '', '/today/');
  vi.stubGlobal('matchMedia', (query) => ({
    // The gate asks for both, so both are answered from the query itself.
    matches: (!query.includes('display-mode: standalone') || standalone)
      && width <= Number(/max-width: ([\d.]+)px/.exec(query)?.[1] ?? Infinity),
    addEventListener: () => {},
  }));
  vi.resetModules();
  await import('../../static/js/phone_tabs_core.js');
  await import('../../static/js/today_to_map.js');
  return window.location.hash;
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.pwaPhoneTabsCore;
  document.documentElement.removeAttribute('data-phone-tabs');
});

it('goes on to the map in the installed app on a phone', async () => {
  const before = window.history.length;
  expect(await load()).toBe(TO);
  // In place of the page, so Back does not return to it.
  expect(window.history.length).toBe(before);
});

it.each([
  ["a phone's browser", { standalone: false }],
  ['an installed tablet', { width: 820 }],
  ['a desktop', { standalone: false, width: 1440 }],
  ['a page without the flag', { flag: false }],
  ['a page that names no map', { marker: false }],
])('stays on %s', async (_name, screen) => {
  expect(await load(screen)).toBe('');
});
