/*
 * tests/js/test_terrain_panel.js — the phone's Terrain panel
 * (static/js/terrain_panel.js, SNOW-1749): the three settings, Sync with
 * bulletin and the map's day after its name. The filter's bridge (map.js) and its sheet
 * are stubbed.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const ROW = (key) => `
  <button data-panel-setting="${key}" aria-disabled="false">${key}
    <span data-panel-setting-value></span>
    <span data-panel-setting-lock hidden>Set by the bulletin</span></button>`;

const PANEL = `
  ${['slope', 'aspect', 'elevation'].map(ROW).join('')}
  <button role="switch" aria-checked="false" data-panel-toggle="terrain-sync">
    Sync with bulletin <span data-panel-switch-hint hidden></span></button>`;

const sheet = () => document.getElementById('subject-terrain-sheet');
const row = (key) => sheet().querySelector(`[data-panel-setting="${key}"]`);
const toggle = () => sheet().querySelector('[data-panel-toggle]');
const line = () => {
  const hint = sheet().querySelector('[data-panel-switch-hint]');
  return hint.hidden ? null : hint.textContent;
};
const tick = () => new Promise((r) => setTimeout(r, 0));
const shown = (key) => {
  const value = row(key).querySelector('[data-panel-setting-value]');
  if (!value.hidden) return value.textContent;
  return row(key).querySelector('[data-panel-setting-lock]').hidden ? null : 'lock';
};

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
    getFilter: () => ({}),
    watchDay: vi.fn(),
  };
  window.pwaTerrainFilterSheet = {
    open: vi.fn(),
    lines: () => ({ slope: '35–45°', aspect: 'N, NE', elevation: 'Above 2,000 m' }),
  };
  window.MapSheet = { handOff: vi.fn() };
  vi.resetModules();
  await import('../../static/js/terrain_panel.js');
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.pwaTerrainFilter;
  delete window.pwaTerrainFilterSheet;
  delete window.MapSheet;
});

describe('the settings', () => {
  it('say what the filter is set to, and open its sheet there once the tap is over', async () => {
    open();
    expect(['slope', 'aspect', 'elevation'].map(shown)).toEqual(['35–45°', 'N, NE', 'Above 2,000 m']);
    row('aspect').click();
    expect(window.pwaTerrainFilterSheet.open).not.toHaveBeenCalled();
    await tick();
    expect(window.MapSheet.handOff).toHaveBeenCalled();
    expect(window.pwaTerrainFilterSheet.open).toHaveBeenCalledWith({ section: 'aspect' });
  });

  it('lock while the bulletin sets them, and come back after', async () => {
    open();
    toggle().click();
    expect(window.pwaTerrainFilter.setSynced).toHaveBeenCalledWith(true);
    expect(toggle().getAttribute('aria-checked')).toBe('true');
    expect(['slope', 'aspect', 'elevation'].map(shown)).toEqual(['30° and above', 'lock', 'lock']);
    expect(row('slope').getAttribute('aria-disabled')).toBe('true');
    row('slope').click();
    await tick();
    expect(window.pwaTerrainFilterSheet.open).not.toHaveBeenCalled();
    toggle().click();
    expect(['slope', 'aspect', 'elevation'].map(shown)).toEqual(['35–45°', 'N, NE', 'Above 2,000 m']);
    expect(row('aspect').getAttribute('aria-disabled')).toBe('false');
  });
});

it('opened by the address before the map has booted, it fills in once it has', () => {
  const bridge = window.pwaTerrainFilter;
  delete window.pwaTerrainFilter;
  open();
  expect(shown('slope')).toBe('');
  window.pwaTerrainFilter = bridge;
  document.dispatchEvent(new Event('DOMContentLoaded'));
  expect(shown('slope')).toBe('35–45°');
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
