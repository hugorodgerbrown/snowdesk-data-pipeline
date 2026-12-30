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

import { clearSubjectNav, placeSubjectNav } from './_subject_nav.js';

// jsdom can follow a fragment and no other address, so the map is one here.
const TO = '#the-map';

/** Load the page's two scripts on a screen of this kind. */
async function load({ flag = true, bar = 'installed', width = 390, marker = true, sideNav = false } = {}) {
  document.documentElement.toggleAttribute('data-phone-tabs', flag);
  document.documentElement.toggleAttribute('data-app-bar', bar !== null);
  if (bar) document.documentElement.setAttribute('data-app-bar', bar);
  document.documentElement.toggleAttribute('data-side-nav', sideNav);
  placeSubjectNav(width < 640);
  document.body.innerHTML = marker ? `<div data-today-map-url="${TO}"></div>` : '';
  window.history.replaceState(null, '', '/today/');
  vi.stubGlobal('matchMedia', (query) => ({
    matches: width <= Number(/max-width: ([\d.]+)px/.exec(query)?.[1] ?? Infinity),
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
  clearSubjectNav();
});

it('goes on to the map in the installed app on a phone', async () => {
  const before = window.history.length;
  expect(await load()).toBe(TO);
  // In place of the page, so Back does not return to it.
  expect(window.history.length).toBe(before);
});

it('goes on to the map in a phone browser with the bar (SNOW-1768)', async () => {
  expect(await load({ bar: 'browser' })).toBe(TO);
});

it.each([
  ["a phone's browser", { bar: null }],
  ['an installed tablet', { width: 820 }],
  ['a desktop', { bar: null, width: 1440 }],
  ['a page without the flag', { flag: false }],
  ['a page that names no map', { marker: false }],
])('stays on %s', async (_name, screen) => {
  expect(await load(screen)).toBe('');
});

it('stays on the page on a desktop, the sidebar in use or not (SNOW-1774)', async () => {
  expect(await load({ width: 1440, sideNav: true })).toBe('');
  expect(await load({ width: 1440 })).toBe('');
});
