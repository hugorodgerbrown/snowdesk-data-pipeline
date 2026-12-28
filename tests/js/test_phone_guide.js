/*
 * tests/js/test_phone_guide.js — the cards about the phone's bar (SNOW-1756):
 * static/js/phone_guide.js with the real sheet controller (map_sheet.js),
 * × handler (overlays.js) and cores.
 *
 * Pinned here:
 *   - a new reader gets the five panels once, after the intro; one who knew
 *     the first bar gets where things went, once;
 *   - a guide, a link or something over the map puts the card off to the next
 *     load; storage that throws opens nothing;
 *   - a line opens its tab and the card goes; ×, Back and leaving the gate
 *     close it;
 *   - opened from the "?" it records nothing.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const KEY = 'snowdesk.phone-tabs.introduced';
const SEEN = 'snowdesk.map.intro-seen';

const MARKUP = `
  <button id="map-help-toggle">?</button>
  <div id="map"></div>
  <div id="map-intro" hidden></div>
  <div id="map-example-guide" hidden></div>
  <div id="region-sheet" tabindex="-1" data-overlay hidden></div>
  <div id="phone-guide-sheet" tabindex="-1" data-overlay data-sheet-card data-detents="full"
       data-detent-initial="full" hidden></div>
  ${['panels', 'controls', 'moved'].map((card) => `
    <template id="phone-guide-${card}-template">
      <div data-sheet-drag><span role="heading" tabindex="-1">${card}</span>
        <button data-action="dismiss">×</button></div>
      <button data-phone-guide-tab="routes">Routes</button>
      <button data-phone-guide-tab="nowhere">?</button>
    </template>`).join('')}`;

const $ = (id) => document.getElementById(id);
const sheet = () => $('phone-guide-sheet');
const shown = () => (sheet().hidden ? null : sheet().querySelector('[role="heading"]').textContent);
const emitted = (name) => window.pwaTelemetry.emit.mock.calls.filter(([n]) => n === name).map(([, p]) => p);

let added;
let watchers;
let gate;

/** @param {{ bar?: string|null, narrow?: boolean, url?: string, prepare?: () => void }} [options] */
async function load({ bar = 'installed', narrow = true, url = '/map/', prepare } = {}) {
  window.history.replaceState(null, '', url);
  document.body.innerHTML = MARKUP;
  document.documentElement.toggleAttribute('data-app-bar', bar !== null);
  if (bar) document.documentElement.setAttribute('data-app-bar', bar);
  gate = { matches: narrow, addEventListener: (_type, fn) => { gate.changed = fn; } };
  window.matchMedia = vi.fn((query) => (query === '(max-width: 639.98px)'
    ? gate : { matches: false, addEventListener: vi.fn(), addListener: vi.fn() }));
  vi.resetModules();
  for (const name of [
    'overlays', 'sheet_detents_core', 'map_overlay_exclusivity', 'map_sheet',
    'map_intro_core', 'phone_tabs_core', 'phone_guide_core',
  ]) await import(`../../static/js/${name}.js`);
  prepare?.();
  await import('../../static/js/phone_guide.js');
}

/** The intro up as it is for a new reader, then answered. */
const intro = () => { $('map-intro').hidden = false; };
const settle = () => new Promise((resolve) => { setTimeout(resolve, 0); });
function answer(choice) {
  localStorage.setItem(SEEN, '1');
  $('map-intro').hidden = true;
  document.dispatchEvent(new CustomEvent('snowdesk:map-intro-closed', { detail: { choice } }));
}

beforeEach(() => {
  added = [];
  watchers = [];
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn, opts]);
    return original(type, fn, opts);
  });
  window.CloseWatcher = class extends EventTarget {
    constructor() {
      super();
      this.live = true;
      watchers.push(this);
    }

    destroy() { this.live = false; }
  };
  localStorage.clear();
  document.documentElement.setAttribute('data-phone-tabs', '');
  window.pwaTelemetry = { emit: vi.fn() };
  window.pwaPhoneTabs = { select: vi.fn() };
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  vi.restoreAllMocks();
  for (const key of [
    'MapSheet', 'pwaMapOverlays', 'pwaPhoneTabs', 'pwaPhoneTabsCore', 'pwaPhoneGuide',
    'pwaPhoneGuideCore', 'pwaMapIntroCore', 'pwaTelemetry', 'CloseWatcher', 'matchMedia',
  ]) delete window[key];
  document.documentElement.removeAttribute('data-phone-tabs');
  document.documentElement.removeAttribute('data-app-bar');
  window.history.replaceState(null, '', '/');
});

describe('a new reader', () => {
  it.each(['start', 'close'])('gets the five panels once the intro is answered with %s', async (choice) => {
    await load({ prepare: intro });
    expect(shown()).toBeNull();
    expect(localStorage.getItem(KEY)).toBe('due');
    answer(choice);
    await settle();
    expect(shown()).toBe('panels');
    expect(localStorage.getItem(KEY)).toBe('shown');
    expect(emitted('map.phone_guide.shown')).toEqual([{ card: 'panels', trigger: 'auto' }]);
    await load();
    expect(shown()).toBeNull();
  });

  it('keeps the card when Escape closed the intro', async () => {
    await load({
      // As map_intro.js does, from a listener that runs before the sheet's own.
      prepare: () => {
        intro();
        document.addEventListener('keydown', () => answer('close'), { once: true });
      },
    });
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    await settle();
    expect(shown()).toBe('panels');
  });

  it('who took a Show me gets it on the next load', async () => {
    await load({ prepare: intro });
    answer('routes');
    await settle();
    expect(shown()).toBeNull();
    expect(localStorage.getItem(KEY)).toBe('due');
    await load();
    expect(shown()).toBe('panels');
  });
});

describe('a reader in a phone browser (SNOW-1768)', () => {
  it.each([
    ['came straight to the map', () => {}],
    ['has seen the intro on the homepage', () => localStorage.setItem(SEEN, '1')],
  ])('who %s gets the five panels, once', async (_label, arrive) => {
    arrive();
    await load({ bar: 'browser' });
    expect(shown()).toBe('panels');
    await load({ bar: 'browser' });
    expect(shown()).toBeNull();
  });

  it('gets no card where the browser has no bar', async () => {
    await load({ bar: null });
    expect(shown()).toBeNull();
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});

describe('a reader who knew the first bar', () => {
  beforeEach(() => localStorage.setItem(SEEN, '1'));

  it('is told where things went, once', async () => {
    await load();
    expect(shown()).toBe('moved');
    await load();
    expect(shown()).toBeNull();
  });

  it('gets nothing for asking for the intro again', async () => {
    localStorage.setItem(KEY, 'shown');
    await load({ url: '/map/?intro', prepare: intro });
    answer('close');
    await settle();
    expect(shown()).toBeNull();
  });

  it.each([
    ['a link that opens a region', { url: '/map/#CH-4115' }],
    ['a link that opens a tab', { url: '/map/?tab=weather' }],
    ['a sheet already open', { prepare: () => window.MapSheet.attach($('region-sheet'), {}).open() }],
    ['a walkthrough under way', { prepare: () => { $('map-example-guide').hidden = false; } }],
  ])('waits for the next load after %s', async (_label, options) => {
    await load(options);
    expect(shown()).toBeNull();
    expect(localStorage.getItem(KEY)).toBeNull();
    document.documentElement.removeAttribute('data-map-sheet');
    await load();
    expect(shown()).toBe('moved');
  });

  it('gets nothing where the bar is not drawn', async () => {
    await load({ narrow: false });
    expect(shown()).toBeNull();
    expect(window.pwaPhoneGuide.open('panels', 'menu')).toBe(false);
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it('gets nothing where storage throws, rather than a card on every load', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('no'); });
    await load();
    expect(shown()).toBeNull();
  });
});

describe('the card', () => {
  it('opens from the "?" and records nothing', async () => {
    await load();
    expect(window.pwaPhoneGuide.open('controls')).toBe(true);
    expect(shown()).toBe('controls');
    expect(document.activeElement).toBe(sheet().querySelector('[role="heading"]'));
    expect(localStorage.getItem(KEY)).toBeNull();
    expect(emitted('map.phone_guide.shown')).toEqual([{ card: 'controls', trigger: 'menu' }]);
  });

  it('opens a line\'s tab once the tap has finished', async () => {
    await load();
    window.pwaPhoneGuide.open('panels');
    sheet().querySelector('[data-phone-guide-tab="routes"]').click();
    expect(shown()).toBeNull();
    expect(window.pwaPhoneTabs.select).not.toHaveBeenCalled();
    await new Promise((r) => setTimeout(r, 0));
    expect(window.pwaPhoneTabs.select).toHaveBeenCalledWith('routes');
    expect(emitted('map.phone_guide.chosen')).toEqual([{ choice: 'routes' }]);
  });

  it('does nothing for a line that names no tab', async () => {
    await load();
    window.pwaPhoneGuide.open('panels');
    sheet().querySelector('[data-phone-guide-tab="nowhere"]').click();
    expect(shown()).toBe('panels');
  });

  it('closes on ×, and hands the keyboard to the "?"', async () => {
    await load();
    window.pwaPhoneGuide.open('panels');
    sheet().querySelector('[data-action="dismiss"]').click();
    expect(shown()).toBeNull();
    expect(document.activeElement).toBe($('map-help-toggle'));
  });

  it('closes on Back, and lets go of Back once closed', async () => {
    await load();
    window.pwaPhoneGuide.open('panels');
    await Promise.resolve();
    expect(watchers).toHaveLength(1);
    watchers[0].dispatchEvent(new Event('close'));
    expect(shown()).toBeNull();
    window.pwaPhoneGuide.open('panels');
    await Promise.resolve();
    sheet().querySelector('[data-action="dismiss"]').click();
    await Promise.resolve();
    expect(watchers).toHaveLength(2);
    expect(watchers[1].live).toBe(false);
  });

  it('closes when the phone is turned and the bar goes', async () => {
    await load();
    window.pwaPhoneGuide.open('panels');
    gate.matches = false;
    gate.changed({ matches: false });
    expect(shown()).toBeNull();
  });
});
