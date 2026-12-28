/*
 * tests/js/test_panel_help.js — turning a phone subject panel over to its
 * help (SNOW-1757): static/js/panel_help.js with the real bar
 * (phone_tabs.js), sheet controller (map_sheet.js) and × handler
 * (overlays.js).
 *
 * Pinned here:
 *   - the "?" turns a panel over and back; one side is `hidden` at a time;
 *   - the front comes back as it was: its detent, its place in the list, its
 *     switches, and the view it was in;
 *   - the keyboard goes to the back's title, and to the front's "?" after;
 *   - the turn needs no animationend, and with less motion there is no turn;
 *   - Back turns the panel to its front, then closes it; another tab opens
 *     at the front's detent; an alert shows the front; × and the panel's own
 *     tab close it from the back and bring back what it covered.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const TURN = '<button data-panel-turn aria-label="How this panel works">?</button>';
const CLOSE = '<button data-action="dismiss">×</button>';

const panelMarkup = (tab) => `
  <div id="subject-${tab}-sheet" tabindex="-1" data-overlay data-sheet-card
       data-detents="peek,half,full" data-detent-initial="half" hidden></div>
  <template id="subject-${tab}-sheet-template">
    <div data-sheet-drag data-panel-side="front">
      <div data-panel-view="first" class="first">${TURN}${CLOSE}</div>
      <div data-panel-view="all" class="all" hidden>${TURN}${CLOSE}</div>
    </div>
    <div class="front-scroll" data-panel-side="front">
      <button role="switch" aria-checked="false" data-panel-switch="${tab}"></button>
    </div>
    <div data-sheet-drag data-panel-side="back" hidden>
      <span id="subject-${tab}-help-title" role="heading" tabindex="-1">How it works</span>${TURN}${CLOSE}
    </div>
    <div class="back-scroll" data-panel-side="back" hidden><a href="/help/">Read more</a></div>
  </template>`;

const MARKUP = `
  <div data-app-tabbar data-phone-tabbar data-phone-tabbar-on-map>
    ${['avalanche', 'weather'].map((t) => `<button data-app-tab="${t}" aria-expanded="false">${t}</button>`).join('')}
  </div>
  <div id="basemap-menu" hidden>
    <button data-overlay-key="weather" aria-checked="true"></button>
  </div>
  ${['avalanche', 'weather'].map(panelMarkup).join('')}
  <div id="region-sheet" tabindex="-1" data-overlay data-detents="peek,half,full" hidden></div>`;

const $ = (selector) => document.querySelector(selector);
const tab = (name) => $(`[data-app-tab="${name}"]`);
const sheet = (name = 'weather') => $(`#subject-${name}-sheet`);
const parts = (side, name) => [...sheet(name).querySelectorAll(`[data-panel-side="${side}"]`)];
const side = (name) => {
  const shown = ['front', 'back'].filter((each) => parts(each, name).every((part) => !part.hidden));
  const gone = ['front', 'back'].filter((each) => parts(each, name).every((part) => part.hidden));
  return shown.length === 1 && gone.length === 1 ? shown[0] : `mixed: ${shown} / ${gone}`;
};
const turnButton = (name) => [...sheet(name).querySelectorAll('[data-panel-turn]')]
  .find((button) => !button.closest('[hidden]'));

/** Long enough for both quarters of the turn. */
const settle = () => vi.advanceTimersByTime(400);

let added;
let watchers;
let region;

/** @param {{ reduced?: boolean }} [options] */
async function load({ reduced = false } = {}) {
  window.matchMedia = vi.fn((query) => ({
    matches: query.includes('standalone') || (reduced && query.includes('reduce')),
    addEventListener: vi.fn(),
    addListener: vi.fn(),
  }));
  vi.resetModules();
  for (const name of [
    'overlays', 'sheet_detents_core', 'map_overlay_exclusivity', 'map_sheet',
    'phone_tabs_core', 'panel_help', 'phone_tabs',
  ]) await import(`../../static/js/${name}.js`);
  region = window.MapSheet.attach($('#region-sheet'), {});
  window.pwaRegionSheet = { reopen: vi.fn(() => region.open()) };
}

beforeEach(() => {
  vi.useFakeTimers();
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
  window.history.replaceState(null, '', '/map/');
  document.documentElement.setAttribute('data-phone-tabs', '');
  document.body.innerHTML = MARKUP;
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  for (const key of [
    'MapSheet', 'pwaMapOverlays', 'pwaPhoneTabs', 'pwaPhoneTabsCore', 'pwaPanelHelp',
    'pwaRegionSheet', 'CloseWatcher', 'matchMedia',
  ]) delete window[key];
  document.documentElement.removeAttribute('data-phone-tabs');
  vi.useRealTimers();
  vi.restoreAllMocks();
});

/** The phone's Back button. */
const back = () => watchers.filter((each) => each.live).pop().dispatchEvent(new Event('close'));

describe('the "?"', () => {
  it('turns the panel over, and back', async () => {
    await load();
    tab('weather').click();
    expect(side()).toBe('front');
    turnButton().click();
    settle();
    expect(side()).toBe('back');
    expect(sheet().hasAttribute('data-panel-turning')).toBe(false);
    turnButton().click();
    settle();
    expect(side()).toBe('front');
  });

  it('swaps edge-on, on a timer and with no animationend', async () => {
    await load();
    tab('weather').click();
    turnButton().click();
    expect(side()).toBe('front');
    expect(sheet().dataset.panelTurning).toBe('away');
    // A second tap during the turn is not a turn back.
    turnButton().click();
    vi.advanceTimersByTime(110);
    expect(side()).toBe('back');
    expect(sheet().dataset.panelTurning).toBe('back');
  });

  it('swaps at once for a reader who asked for less motion', async () => {
    await load({ reduced: true });
    tab('weather').click();
    turnButton().click();
    expect(side()).toBe('back');
    expect(sheet().hasAttribute('data-panel-turning')).toBe(false);
  });

  it('holds the front’s height on the back, and puts the front back as it was', async () => {
    await load({ reduced: true });
    tab('weather').click();
    for (const detent of ['half', 'full']) {
      window.pwaPhoneTabs.rest(detent);
      $('.front-scroll').scrollTop = 120;
      turnButton().click();
      expect(sheet().dataset.detent).toBe(detent);
      expect(sheet().dataset.sheetHeightHeld).toBe(detent);
      turnButton().click();
      expect(sheet().dataset.detent).toBe(detent);
      expect(sheet().hasAttribute('data-sheet-height-held')).toBe(false);
      expect($('.front-scroll').scrollTop).toBe(120);
    }
  });

  it('rises from the peek to half before it turns, and stays there', async () => {
    await load({ reduced: true });
    tab('weather').click();
    window.pwaPhoneTabs.rest('peek');
    turnButton().click();
    expect(sheet().dataset.detent).toBe('half');
    turnButton().click();
    expect(sheet().dataset.detent).toBe('half');
  });

  it('lets the height go when the panel closes on its back', async () => {
    await load({ reduced: true });
    tab('weather').click();
    turnButton().click();
    tab('weather').click();
    expect(sheet().hasAttribute('data-sheet-height-held')).toBe(false);
  });

  it('changes no switch', async () => {
    await load({ reduced: true });
    const pressed = vi.fn();
    $('#basemap-menu').addEventListener('click', pressed);
    tab('weather').click();
    const control = $('[data-overlay] [data-panel-switch]');
    expect(control.getAttribute('aria-checked')).toBe('true');
    turnButton().click();
    turnButton().click();
    expect($('[data-overlay] [data-panel-switch]')).toBe(control);
    expect(control.getAttribute('aria-checked')).toBe('true');
    expect(pressed).not.toHaveBeenCalled();
  });

  it('takes the keyboard to the title, and back to the "?"', async () => {
    await load({ reduced: true });
    tab('weather').click();
    turnButton().click();
    expect(document.activeElement.id).toBe('subject-weather-help-title');
    turnButton().click();
    expect(document.activeElement).toBe(sheet().querySelector('.first [data-panel-turn]'));
  });

  it('comes back to the whole list when that is what it left', async () => {
    await load({ reduced: true });
    tab('weather').click();
    sheet().querySelector('.first').hidden = true;
    sheet().querySelector('.all').hidden = false;
    turnButton().click();
    turnButton().click();
    expect(sheet().querySelector('.all').hidden).toBe(false);
    expect(document.activeElement).toBe(sheet().querySelector('.all [data-panel-turn]'));
  });

  it('leaves on its front a panel closed and opened again during the turn', async () => {
    await load();
    tab('weather').click();
    turnButton().click();
    tab('weather').click();
    tab('weather').click();
    settle();
    expect(side()).toBe('front');
    expect(document.activeElement.getAttribute('role')).not.toBe('heading');
    expect(sheet().hasAttribute('data-panel-turning')).toBe(false);
    turnButton().click();
    settle();
    expect(side()).toBe('back');
  });

  it('leaves alone a panel closed during the turn', async () => {
    await load();
    tab('weather').click();
    turnButton().click();
    tab('weather').click();
    settle();
    expect(sheet().hidden).toBe(true);
    tab('weather').click();
    expect(side()).toBe('front');
    expect(sheet().dataset.detent).toBe('half');
  });
});

describe('leaving the back', () => {
  /** Open Weather over a region and turn it over. */
  async function onHelp() {
    await load({ reduced: true });
    region.open();
    tab('weather').click();
    turnButton().click();
    settle();
    expect(side()).toBe('back');
  }

  it('Back turns it to its front, then closes it', async () => {
    await onHelp();
    back();
    expect(side()).toBe('front');
    expect(sheet().hidden).toBe(false);
    back();
    settle();
    expect(sheet().hidden).toBe(true);
    expect($('#region-sheet').hidden).toBe(false);
  });

  it.each([
    ['×', () => parts('back')[0].querySelector('[data-action="dismiss"]').click()],
    ['its own tab', () => tab('weather').click()],
    ['Escape', () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))],
  ])('%s closes it and brings back what it covered', async (_way, close) => {
    await onHelp();
    close();
    settle();
    expect(sheet().hidden).toBe(true);
    expect($('#region-sheet').hidden).toBe(false);
    tab('weather').click();
    expect(side()).toBe('front');
  });

  it("another tab opens at the front's detent, on its own front", async () => {
    await onHelp();
    tab('avalanche').click();
    expect(sheet('avalanche').dataset.detent).toBe('half');
    expect(side('avalanche')).toBe('front');
  });

  it("another tab is handed the front's height, not one still gliding to it", async () => {
    await load();
    tab('weather').click();
    turnButton().click();
    settle();
    // A browser reports the old height until the transition ends, unless the
    // height was set, and laid out, with the transition off.
    const laidOut = [];
    Object.defineProperty(sheet(), 'offsetHeight', {
      configurable: true,
      get() {
        laidOut.push([sheet().style.transition, side()]);
        return 0;
      },
    });
    let handed = null;
    const handOff = window.MapSheet.handOff;
    window.MapSheet.handOff = () => {
      handed = [sheet().style.transition, laidOut.at(-1)];
      return handOff();
    };
    tab('avalanche').click();
    window.MapSheet.handOff = handOff;
    expect(handed).toEqual(['', ['none', 'front']]);
  });

  it('an alert shows the panel, not its help', async () => {
    await load({ reduced: true });
    tab('avalanche').click();
    turnButton('avalanche').click();
    window.pwaPhoneTabs.openToday();
    expect(side('avalanche')).toBe('front');
  });

  it('says whether there was a back to turn from', async () => {
    await onHelp();
    expect(window.pwaPanelHelp.turnToFront()).toBe(true);
    expect(window.pwaPanelHelp.turnToFront()).toBe(false);
  });
});
