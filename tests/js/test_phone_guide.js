/*
 * tests/js/test_phone_guide.js — how to use the map with the phone's bar
 * (SNOW-1756, SNOW-1771): static/js/phone_guide.js with the real sheet
 * controller (map_sheet.js), × handler (overlays.js) and cores, and a stand-in
 * for map_help.js's window.pwaMapHelp.
 *
 * Pinned here:
 *   - a new reader gets the walkthrough of the menus once, after the intro,
 *     and so does one who knew the first bar; it is asked for once
 *     DOMContentLoaded has fired, and recorded only once it has opened;
 *   - after "Where to start" Get started is followed by it every time; a
 *     Show me and a link are not;
 *   - a guide, a link or something over the map puts it off to the next
 *     load; storage that throws opens nothing;
 *   - the controls card opens from the "?" and records nothing; ×, Back and
 *     leaving the gate close it.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearSubjectNav, placeSubjectNav } from './_subject_nav.js';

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
  <template id="phone-guide-controls-template">
    <div data-sheet-drag><span role="heading" tabindex="-1">controls</span>
      <button data-action="dismiss">×</button></div>
  </template>`;

const $ = (id) => document.getElementById(id);
const sheet = () => $('phone-guide-sheet');
const shown = () => (sheet().hidden ? null : sheet().querySelector('[role="heading"]').textContent);
const emitted = (name) => window.pwaTelemetry.emit.mock.calls.filter(([n]) => n === name).map(([, p]) => p);
// What the walkthrough was asked to open with, in order.
const tours = () => window.pwaMapHelp.open.mock.calls.map(([trigger]) => trigger);

let added;
let watchers;
let gate;

/** @param {{ bar?: string|null, narrow?: boolean, sideNav?: boolean, url?: string, prepare?: () => void }} [options] */
async function load({ bar = 'installed', narrow = true, sideNav = false, url = '/map/', prepare } = {}) {
  window.history.replaceState(null, '', url);
  document.body.innerHTML = MARKUP;
  document.documentElement.toggleAttribute('data-app-bar', bar !== null);
  if (bar) document.documentElement.setAttribute('data-app-bar', bar);
  document.documentElement.toggleAttribute('data-side-nav', sideNav);
  placeSubjectNav(narrow);
  // The head script's own listener is the first.
  const heard = [({ matches }) => placeSubjectNav(matches)];
  gate = {
    matches: narrow,
    addEventListener: (_type, fn) => heard.push(fn),
    changed: (event) => heard.forEach((fn) => fn(event)),
  };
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
function answer(choice, trigger = 'auto') {
  localStorage.setItem(SEEN, '1');
  $('map-intro').hidden = true;
  document.dispatchEvent(new CustomEvent('snowdesk:map-intro-closed', { detail: { choice, trigger } }));
}

/** A stand-in for map_help.js: open() says whether the tour opened. */
const tourStub = (opens = true) => ({ open: vi.fn(() => opens), isOpen: () => false });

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
  window.pwaMapHelp = tourStub();
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  vi.restoreAllMocks();
  for (const key of [
    'MapSheet', 'pwaMapOverlays', 'pwaPhoneTabs', 'pwaPhoneTabsCore', 'pwaPhoneGuide', 'pwaMapHelp',
    'pwaPhoneGuideCore', 'pwaMapIntroCore', 'pwaTelemetry', 'CloseWatcher', 'matchMedia',
  ]) delete window[key];
  clearSubjectNav();
  document.documentElement.removeAttribute('data-map-tour-pending');
  delete document.readyState;
  window.history.replaceState(null, '', '/');
});

describe('a new reader', () => {
  it.each(['start', 'close'])('gets the walkthrough once the intro is answered with %s', async (choice) => {
    await load({ prepare: intro });
    expect(tours()).toEqual([]);
    expect(localStorage.getItem(KEY)).toBe('due');
    answer(choice);
    await settle();
    expect(tours()).toEqual(['auto']);
    expect(localStorage.getItem(KEY)).toBe('shown');
    await load();
    expect(tours()).toEqual(['auto']);
  });

  it('keeps the walkthrough when Escape closed the intro', async () => {
    await load({
      // As map_intro.js does, from a listener that runs before the tour's own.
      prepare: () => {
        intro();
        document.addEventListener('keydown', () => answer('close'), { once: true });
      },
    });
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    expect(tours()).toEqual([]);
    await settle();
    expect(tours()).toEqual(['auto']);
  });

  it('who took a Show me gets it on the next load', async () => {
    await load({ prepare: intro });
    answer('routes');
    await settle();
    expect(tours()).toEqual([]);
    expect(localStorage.getItem(KEY)).toBe('due');
    await load();
    expect(tours()).toEqual(['auto']);
  });

  it('is still owed it when the walkthrough could not open', async () => {
    window.pwaMapHelp = tourStub(false);
    await load({ prepare: intro });
    answer('start');
    await settle();
    expect(tours()).toEqual(['auto']);
    expect(localStorage.getItem(KEY)).toBe('due');
  });
});

describe('the hand-off to map_help.js', () => {
  /**
   * The deferred scripts running, as they do: readyState is already
   * 'interactive', and the map bundle's map_help.js has not run yet.
   */
  const running = () => {
    Object.defineProperty(document, 'readyState', { configurable: true, get: () => 'interactive' });
    delete window.pwaMapHelp;
  };
  /** map_help.js runs, then DOMContentLoaded. */
  const loaded = (tour = tourStub()) => {
    window.pwaMapHelp = tour;
    document.dispatchEvent(new Event('DOMContentLoaded'));
    delete document.readyState;
  };

  it('opens the walkthrough once on a first load with no state, and records it', async () => {
    await load({ bar: 'browser', prepare: running });
    expect(localStorage.getItem(KEY)).toBeNull();
    loaded();
    expect(tours()).toEqual(['auto']);
    expect(localStorage.getItem(KEY)).toBe('shown');
    document.dispatchEvent(new Event('DOMContentLoaded'));
    expect(tours()).toEqual(['auto']);
  });

  it('waits for DOMContentLoaded, then asks once', async () => {
    localStorage.setItem(SEEN, '1');
    await load({ prepare: running });
    expect(localStorage.getItem(KEY)).toBeNull();
    loaded();
    expect(tours()).toEqual(['auto']);
    expect(localStorage.getItem(KEY)).toBe('shown');
  });

  it('asks at once once map_help.js is on the page', async () => {
    localStorage.setItem(SEEN, '1');
    await load({
      prepare: () => {
        running();
        window.pwaMapHelp = tourStub();
      },
    });
    expect(tours()).toEqual(['auto']);
  });

  it('holds the install prompts while the walkthrough is owed, and lets go once it opens', async () => {
    const pending = () => document.documentElement.hasAttribute('data-map-tour-pending');
    await load({ bar: 'browser', prepare: running });
    expect(pending()).toBe(true);
    loaded();
    expect(tours()).toEqual(['auto']);
    expect(pending()).toBe(false);
  });

  it('lets go of the install prompts where map_help.js never came', async () => {
    localStorage.setItem(SEEN, '1');
    await load({ prepare: running });
    document.dispatchEvent(new Event('DOMContentLoaded'));
    delete document.readyState;
    expect(document.documentElement.hasAttribute('data-map-tour-pending')).toBe(false);
  });

  it('holds nothing where no walkthrough is owed', async () => {
    localStorage.setItem(KEY, 'shown');
    await load({ prepare: running });
    expect(document.documentElement.hasAttribute('data-map-tour-pending')).toBe(false);
    loaded();
    expect(tours()).toEqual([]);
  });

  it('records nothing where map_help.js never came', async () => {
    localStorage.setItem(SEEN, '1');
    await load({ prepare: running });
    document.dispatchEvent(new Event('DOMContentLoaded'));
    delete document.readyState;
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});

describe('after "Where to start" (SNOW-1771)', () => {
  beforeEach(() => {
    localStorage.setItem(SEEN, '1');
    localStorage.setItem(KEY, 'shown');
  });

  it.each(['start', 'close'])('%s is followed by the walkthrough, every time', async (choice) => {
    await load();
    intro();
    answer(choice, 'replay');
    await settle();
    expect(tours()).toEqual(['replay']);
    intro();
    answer(choice, 'replay');
    await settle();
    expect(tours()).toEqual(['replay', 'replay']);
  });

  it('a Show me is not', async () => {
    await load();
    intro();
    answer('region', 'replay');
    await settle();
    expect(tours()).toEqual([]);
  });

  it('an intro opened by a link is not', async () => {
    await load();
    intro();
    answer('start', 'link');
    await settle();
    expect(tours()).toEqual([]);
  });

  it('nothing follows where the bar is not drawn', async () => {
    await load({ narrow: false });
    intro();
    answer('start', 'replay');
    await settle();
    expect(tours()).toEqual([]);
  });
});

describe('a reader in a phone browser (SNOW-1768)', () => {
  it.each([
    ['came straight to the map', () => {}],
    ['has seen the intro on the homepage', () => localStorage.setItem(SEEN, '1')],
  ])('who %s gets the walkthrough, once', async (_label, arrive) => {
    arrive();
    await load({ bar: 'browser' });
    expect(tours()).toEqual(['auto']);
    await load({ bar: 'browser' });
    expect(tours()).toEqual(['auto']);
  });

  it('gets nothing where the browser has no bar', async () => {
    await load({ bar: null });
    expect(tours()).toEqual([]);
    expect(localStorage.getItem(KEY)).toBeNull();
  });
});

describe('a reader who knew the first bar', () => {
  beforeEach(() => localStorage.setItem(SEEN, '1'));

  it('gets the walkthrough in place of "The bar has changed", once', async () => {
    await load();
    expect(tours()).toEqual(['auto']);
    await load();
    expect(tours()).toEqual(['auto']);
  });

  it.each([
    ['a link that opens a region', { url: '/map/#CH-4115' }],
    ['a link that opens a tab', { url: '/map/?tab=weather' }],
    ['a sheet already open', { prepare: () => window.MapSheet.attach($('region-sheet'), {}).open() }],
    ['a walkthrough under way', { prepare: () => { $('map-example-guide').hidden = false; } }],
  ])('waits for the next load after %s', async (_label, options) => {
    await load(options);
    expect(tours()).toEqual([]);
    expect(localStorage.getItem(KEY)).toBeNull();
    document.documentElement.removeAttribute('data-map-sheet');
    await load();
    expect(tours()).toEqual(['auto']);
  });

  it('gets nothing where the bar is not drawn', async () => {
    await load({ narrow: false });
    expect(tours()).toEqual([]);
    expect(window.pwaPhoneGuide.open('controls', 'menu')).toBe(false);
    expect(localStorage.getItem(KEY)).toBeNull();
  });

  it('gets nothing where storage throws, rather than a walkthrough on every load', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('no'); });
    await load();
    expect(tours()).toEqual([]);
  });
});

describe('a reader beside the sidebar (SNOW-1775)', () => {
  it.each([
    ['came straight to the map', () => {}],
    ['knew the desktop map as it was', () => localStorage.setItem(SEEN, '1')],
  ])('who %s gets the walkthrough, once', async (_label, arrive) => {
    arrive();
    await load({ bar: null, narrow: false, sideNav: true });
    await settle();
    expect(tours()).toEqual(['auto']);
    expect(localStorage.getItem(KEY)).toBe('shown');
    await load({ bar: null, narrow: false, sideNav: true });
    await settle();
    expect(tours()).toEqual(['auto']);
  });

  it('keeps the controls card open from the sidebar to the bar', async () => {
    await load({ narrow: false, sideNav: true });
    expect(window.pwaPhoneGuide.open('controls', 'menu')).toBe(true);
    gate.matches = true;
    gate.changed({ matches: true });
    expect(shown()).toBe('controls');
  });
});

describe('the controls card', () => {
  it('opens from the "?" and records nothing', async () => {
    localStorage.setItem(KEY, 'shown');
    await load();
    expect(window.pwaPhoneGuide.open('controls')).toBe(true);
    expect(shown()).toBe('controls');
    expect(document.activeElement).toBe(sheet().querySelector('[role="heading"]'));
    expect(localStorage.getItem(KEY)).toBe('shown');
    expect(emitted('map.phone_guide.shown')).toEqual([{ card: 'controls', trigger: 'menu' }]);
  });

  it('closes on ×, and hands the keyboard to the "?"', async () => {
    await load();
    window.pwaPhoneGuide.open('controls');
    sheet().querySelector('[data-action="dismiss"]').click();
    expect(shown()).toBeNull();
    expect(document.activeElement).toBe($('map-help-toggle'));
  });

  it('closes on Back, and lets go of Back once closed', async () => {
    await load();
    window.pwaPhoneGuide.open('controls');
    await Promise.resolve();
    expect(watchers).toHaveLength(1);
    watchers[0].dispatchEvent(new Event('close'));
    expect(shown()).toBeNull();
    window.pwaPhoneGuide.open('controls');
    await Promise.resolve();
    sheet().querySelector('[data-action="dismiss"]').click();
    await Promise.resolve();
    expect(watchers).toHaveLength(2);
    expect(watchers[1].live).toBe(false);
  });

  it('closes when the phone is turned and the bar goes', async () => {
    await load();
    window.pwaPhoneGuide.open('controls');
    gate.matches = false;
    gate.changed({ matches: false });
    expect(shown()).toBeNull();
  });
});
