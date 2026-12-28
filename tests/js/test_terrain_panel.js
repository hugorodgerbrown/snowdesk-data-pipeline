/*
 * tests/js/test_terrain_panel.js — the phone's Terrain panel
 * (static/js/terrain_panel.js, SNOW-1749): Sync with bulletin
 * and the map's day after its name. The filter's bridge (map.js) is stubbed.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const PANEL = `
  <button role="switch" aria-checked="false" data-panel-toggle="terrain-sync">
    Sync with bulletin <span data-panel-switch-hint hidden></span></button>`;

const sheet = () => document.getElementById('subject-terrain-sheet');
const toggle = () => sheet().querySelector('[data-panel-toggle]');
const line = () => {
  const hint = sheet().querySelector('[data-panel-switch-hint]');
  return hint.hidden ? null : hint.textContent;
};
const tick = () => new Promise((r) => setTimeout(r, 0));

let state;

const say = () => document.dispatchEvent(new CustomEvent('snowdesk:terrain-filter-changed'));

function open(tab = 'terrain') {
  sheet().innerHTML = PANEL;
  sheet().hidden = false;
  document.dispatchEvent(
    new CustomEvent('snowdesk:subject-open', { detail: { tab, sheet: sheet() } }),
  );
}

beforeEach(async () => {
  document.body.innerHTML = '<div id="subject-terrain-sheet" hidden></div>';
  state = { synced: false, sync: { date: '2026-12-27', status: 'ready', here: true } };
  vi.stubGlobal('formatDateWeekday', (day) => `<${day}>`);
  vi.stubGlobal('readTodayDateParam', () => '2026-12-27');
  window.pwaTerrainFilter = {
    isSynced: () => state.synced,
    setSynced: vi.fn((on) => { state.synced = on; say(); }),
    syncState: () => state.sync,
    watchDay: vi.fn(),
  };
  vi.resetModules();
  await import('../../static/js/terrain_panel.js');
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.pwaTerrainFilter;
});

it('its switch lets the bulletin set the filter, and hands it back', () => {
  open();
  toggle().click();
  expect(window.pwaTerrainFilter.setSynced).toHaveBeenLastCalledWith(true);
  expect(toggle().getAttribute('aria-checked')).toBe('true');
  toggle().click();
  expect(window.pwaTerrainFilter.setSynced).toHaveBeenLastCalledWith(false);
  expect(toggle().getAttribute('aria-checked')).toBe('false');
});

it('opened by the address before the map has booted, it fills in once it has', () => {
  const bridge = window.pwaTerrainFilter;
  delete window.pwaTerrainFilter;
  open();
  expect(line()).toBeNull();
  window.pwaTerrainFilter = bridge;
  document.dispatchEvent(new Event('DOMContentLoaded'));
  expect(line()).toBe('· <2026-12-27>');
  expect(bridge.watchDay).toHaveBeenCalledWith(true);
});

describe('the day after the name', () => {
  it.each([
    ['loading', null, '· <2026-12-27>'],
    ['ready', true, '· <2026-12-27>'],
    ['ready', false, '· no bulletin here'],
    ['failed', null, '· bulletin not loaded'],
  ])('%s, here %s: "%s", with sync on or off', (status, here, words) => {
    state.sync = { date: '2026-12-27', status, here };
    open();
    expect(line()).toBe(words);
    toggle().click();
    expect(line()).toBe(words);
  });

  it('follows the map’s day while the panel is open', () => {
    open();
    state.sync = { date: '2026-12-28', status: 'loading', here: null };
    say();
    expect(line()).toBe('· <2026-12-28>');
  });

  it('holds the day only while this panel is open', async () => {
    open('weather');
    expect(window.pwaTerrainFilter.watchDay).not.toHaveBeenCalled();
    open();
    expect(window.pwaTerrainFilter.watchDay).toHaveBeenLastCalledWith(true);
    sheet().hidden = true;
    await tick();
    expect(window.pwaTerrainFilter.watchDay).toHaveBeenLastCalledWith(false);
  });
});
