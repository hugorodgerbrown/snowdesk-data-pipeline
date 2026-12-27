/*
 * tests/js/test_app_tab_taps.js — static/js/app_tab_taps.js, which counts
 * taps on the installed app's tab bar as `map.tab.tapped` (SNOW-1758).
 *
 * Pinned here: the properties sent for a tab that opens, a lit tab that
 * closes, Map, and a link on another page; that the lit tab is read before
 * the bar's own handler moves it; and that nothing else on the page counts.
 */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

/** The bar as _app_tabbar.html renders it, reduced. */
function bar({ onMap, lit = 'map' }) {
  const tag = onMap ? 'button' : 'a';
  const tabs = ['map', 'today', 'saved', 'help']
    .map(
      (name) =>
        `<${tag} data-app-tab="${name}"${name === lit ? ' aria-current="page"' : ''}><svg></svg><span>${name}</span></${tag}>`,
    )
    .join('');
  document.body.innerHTML = `
    <div data-app-tabbar${onMap ? ' data-app-tabbar-on-map' : ''}>${tabs}</div>
    <button id="elsewhere" data-app-tab="today">Not in a bar</button>`;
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
  it.each(['today', 'saved', 'help'])('counts %s as opening', (name) => {
    bar({ onMap: true });
    tab(name).click();
    expect(emit.mock.calls).toEqual([
      ['map.tab.tapped', { tab: name, opens: true, on_map: true, bar: 'app' }],
    ]);
  });

  it('counts the lit tab as closing', () => {
    bar({ onMap: true, lit: 'saved' });
    tab('saved').click();
    expect(emit).toHaveBeenCalledWith('map.tab.tapped', {
      tab: 'saved', opens: false, on_map: true, bar: 'app',
    });
  });

  it('counts Map, which opens nothing', () => {
    bar({ onMap: true, lit: 'today' });
    tab('map').click();
    expect(emit).toHaveBeenCalledWith('map.tab.tapped', {
      tab: 'map', opens: false, on_map: true, bar: 'app',
    });
  });

  it('reads the lit tab before the bar moves it', () => {
    bar({ onMap: true });
    document.querySelector('[data-app-tabbar]').addEventListener('click', () => {
      tab('today').setAttribute('aria-current', 'page');
    });
    tab('today').click();
    expect(emit.mock.calls[0][1].opens).toBe(true);
  });

  it('counts a tap that lands on the icon', () => {
    bar({ onMap: true });
    tab('help').querySelector('svg').dispatchEvent(new MouseEvent('click', { bubbles: true }));
    expect(emit.mock.calls[0][1].tab).toBe('help');
  });
});

describe('taps off the map', () => {
  it('counts a lit tab as opening, since it is a link to the map', () => {
    bar({ onMap: false, lit: 'help' });
    tab('help').click();
    expect(emit).toHaveBeenCalledWith('map.tab.tapped', {
      tab: 'help', opens: true, on_map: false, bar: 'app',
    });
  });
});

describe('the bar by subject (SNOW-1754)', () => {
  /** The bar as _phone_tabbar.html renders it, reduced. */
  function subjectBar({ onMap, open = null }) {
    const tag = onMap ? 'button' : 'a';
    const tabs = ['avalanche', 'weather', 'terrain', 'routes', 'saved']
      .map((name) => `<${tag} data-app-tab="${name}" aria-expanded="${name === open}">${name}</${tag}>`)
      .join('');
    document.body.innerHTML = `
      <div data-app-tabbar data-phone-tabbar${onMap ? ' data-phone-tabbar-on-map' : ''}>${tabs}</div>`;
  }

  it.each(['avalanche', 'weather', 'terrain', 'routes', 'saved'])('counts %s as opening', (name) => {
    subjectBar({ onMap: true });
    tab(name).click();
    expect(emit.mock.calls).toEqual([
      ['map.tab.tapped', { tab: name, opens: true, on_map: true, bar: 'subject' }],
    ]);
  });

  it('counts the open tab as closing', () => {
    subjectBar({ onMap: true, open: 'terrain' });
    tab('terrain').click();
    expect(emit.mock.calls[0][1].opens).toBe(false);
  });

  it('counts a link on another page', () => {
    subjectBar({ onMap: false });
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
    expect(() => tab('today').click()).not.toThrow();
  });
});
