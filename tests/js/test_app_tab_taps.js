/*
 * tests/js/test_app_tab_taps.js — static/js/app_tab_taps.js, which counts
 * taps on the bar by subject as `map.tab.tapped` (SNOW-1758).
 *
 * Pinned here: the properties sent for a tab that opens, an open tab that
 * closes, and a link on another page; that the open tab is read before the
 * bar's own handler moves it; and that nothing else on the page counts.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

const TABS = ['avalanche', 'weather', 'terrain', 'routes', 'saved'];

/** The bar as _phone_tabbar.html renders it, reduced. */
function bar({ onMap, open = null }) {
  const tabs = TABS
    .map((name) => (onMap
      ? `<button data-app-tab="${name}" aria-expanded="${name === open}"><svg></svg>${name}</button>`
      : `<a data-app-tab="${name}"><svg></svg>${name}</a>`))
    .join('');
  document.body.innerHTML = `
    <div data-app-tabbar data-phone-tabbar${onMap ? ' data-phone-tabbar-on-map' : ''}>${tabs}</div>
    <button id="elsewhere" data-app-tab="weather">Not in a bar</button>`;
}

const tab = (name) => document.querySelector(`[data-app-tabbar] [data-app-tab="${name}"]`);

let emit;

beforeAll(async () => {
  await import('../../static/js/app_tab_taps.js');
});

beforeEach(() => {
  emit = vi.fn();
  window.pwaTelemetry = { emit };
});

describe('taps on the map', () => {
  it.each(TABS)('counts %s as opening', (name) => {
    bar({ onMap: true });
    tab(name).click();
    expect(emit.mock.calls).toEqual([
      ['map.tab.tapped', { tab: name, opens: true, on_map: true, bar: 'subject' }],
    ]);
  });

  it('counts the open tab as closing', () => {
    bar({ onMap: true, open: 'terrain' });
    tab('terrain').click();
    expect(emit).toHaveBeenCalledWith('map.tab.tapped', {
      tab: 'terrain', opens: false, on_map: true, bar: 'subject',
    });
  });

  it('reads the open tab before the bar moves it', () => {
    bar({ onMap: true });
    document.querySelector('[data-phone-tabbar]').addEventListener('click', () => {
      tab('weather').setAttribute('aria-expanded', 'true');
    });
    tab('weather').click();
    expect(emit.mock.calls[0][1].opens).toBe(true);
  });

  it('counts a tap that lands on the icon', () => {
    bar({ onMap: true });
    tab('saved').querySelector('svg').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(emit.mock.calls[0][1].tab).toBe('saved');
  });
});

describe('taps off the map', () => {
  it('counts a link on another page as opening', () => {
    bar({ onMap: false });
    tab('routes').click();
    expect(emit).toHaveBeenCalledWith('map.tab.tapped', {
      tab: 'routes', opens: true, on_map: false, bar: 'subject',
    });
  });
});

describe('what is not counted', () => {
  it('ignores a click outside the bar', () => {
    bar({ onMap: true });
    document.getElementById('elsewhere').click();
    document.body.click();
    expect(emit).not.toHaveBeenCalled();
  });

  it('does nothing without telemetry', () => {
    delete window.pwaTelemetry;
    bar({ onMap: true });
    expect(() => tab('weather').click()).not.toThrow();
  });
});
