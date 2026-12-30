/*
 * tests/js/test_phone_tabs.js — the phone's bar by subject on the map
 * (SNOW-1754): static/js/phone_tabs.js and its core, against the real sheet
 * controller (map_sheet.js), the real one-overlay-at-a-time registry
 * (map_overlay_exclusivity.js) and the real × handler (overlays.js).
 *
 * Pinned here:
 *   - a tab opens its panel, closes it on a second tap, and gives way to
 *     another tab, one panel at a time, handing the card's height on; only
 *     a first open rises;
 *   - a panel and an object sheet replace each other;
 *   - opening and closing a panel switch no layer; a switch in a panel
 *     presses its Layers row and shows that row's state;
 *   - the black bar (aria-expanded) and the blue strokes (data-layers-on)
 *     are independent, a secondary switch counts, Saved's is its places, and
 *     a screen reader hears both;
 *   - ?tab= opens its panel once; ?panel= still works;
 *   - an alert opens Avalanche on today, whether tapped, linked or sent by the
 *     service worker, and its dot is on that tab until the panel opens;
 *   - closing a panel brings back what it covered, however the reader closes
 *     it, Android's Back button included, and only then (SNOW-1759);
 *   - the bar is inert under the intro.
 */

import { readFileSync } from 'node:fs';

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { clearSubjectNav, placeSubjectNav } from './_subject_nav.js';

const TABS = ['avalanche', 'weather', 'terrain', 'routes', 'saved'];

/** The bar's own modules, in the order map_surfaces.txt loads them. */
const BAR_SCRIPTS = readFileSync('static/js/bundles/map_surfaces.txt', 'utf8')
  .split('\n')
  .filter((line) => /^(phone_tabs|subject_panel_body)/.test(line))
  .map((line) => line.trim().replace('.js', ''));

/** Each subject panel's switches, as _subject_surfaces.html renders them. */
const PANELS = {
  avalanche: ['danger', 'problem_terrain', 'community_reports'],
  weather: ['weather'],
  terrain: ['terrain', 'rest_zones'],
  routes: ['ski_tours', 'ski_summits', 'routes', 'your_season'],
};

const MASTERS = { danger: 'bulletins' };

const layersRow = (key) => {
  const attr = MASTERS[key] ? `data-layer-master="${MASTERS[key]}"` : `data-overlay-key="${key}"`;
  return `<li data-zoom-gate="${key}">
    <span data-zoom-hint hidden></span>
    ${key === 'problem_terrain' ? '<span data-row-reason hidden>Needs the bulletin</span>' : ''}
    <button ${attr} role="menuitemcheckbox" aria-checked="false"></button></li>`;
};

const panelMarkup = (tab) => `
  <div id="subject-${tab}-sheet" tabindex="-1" data-overlay data-sheet-card
       data-detents="peek,half,full" data-detent-initial="half" hidden></div>
  <template id="subject-${tab}-sheet-template">
    <div data-sheet-drag><button data-action="dismiss">×</button></div>
    ${PANELS[tab].map((key) => `<button role="switch" aria-checked="false" data-panel-switch="${key}">
      <span data-panel-detail>From zoom 11</span>
      <span data-panel-switch-hint hidden></span></button>`).join('')}
    ${tab === 'avalanche' ? '<div data-subject-body data-subject-url="/avalanche/"></div>' : ''}
    ${tab === 'avalanche' ? '<button data-panel-lead="new-observation"></button><button data-panel-lead="avalanche-settings"></button>' : ''}
    ${tab === 'terrain' ? '<button role="switch" aria-checked="true" data-panel-toggle="terrain-sync"></button><button data-panel-lead="terrain-settings"></button>' : ''}
    ${tab === 'routes' ? '<button data-panel-lead="draw-route"></button><button data-panel-lead="upload-route"></button>' : ''}
  </template>`;

const MARKUP = `
  <div id="map-intro" hidden></div>
  <div data-app-tabbar data-phone-tabbar data-phone-tabbar-on-map data-alerts-url="/account/alerts/recent/">
    ${TABS.map((tab) => `<button data-app-tab="${tab}" aria-expanded="false">${tab}
      ${tab === 'avalanche' ? '<span data-app-tab-dot hidden></span>' : ''}
      <span data-app-tab-layers-on hidden>layers on</span></button>`).join('')}
  </div>
  <div id="basemap-menu" hidden><span data-zoom-gate="ski_routes"><i data-zoom-hint hidden></i></span><ul>${Object.values(PANELS).flat().map(layersRow).join('')}</ul></div>
  ${Object.keys(PANELS).map(panelMarkup).join('')}
  <div id="subject-saved-sheet" tabindex="-1" data-overlay data-sheet-card
       data-detents="peek,half,full" data-detent-initial="half" hidden></div>
  <template id="subject-saved-sheet-template">
    <div data-sheet-drag><button data-action="dismiss">×</button></div>
    <div data-panel-key="saved-panel:now"><button data-panel-open="saved-places" data-panel-id="list"></button>
      <button data-panel-switch="places" role="switch"></button></div>
  </template>
  <div id="region-sheet" tabindex="-1" data-overlay data-detents="peek,half,full" hidden></div>`;

const $ = (id) => document.getElementById(id);
const tab = (name) => document.querySelector(`[data-app-tab="${name}"]`);
const sheet = (name) => $(`subject-${name}-sheet`);
const row = (key) => document.querySelector(window.pwaPhoneTabsCore.sourceSelector(key));
const control = (key) => document.querySelector(`[data-overlay] [data-panel-switch="${key}"]`);
const expanded = () => TABS.filter((name) => tab(name).getAttribute('aria-expanded') === 'true');
const blue = () => TABS.filter((name) => tab(name).hasAttribute('data-layers-on'));
const openSheets = () => Object.keys(PANELS).filter((name) => !sheet(name).hidden);
const tick = () => new Promise((r) => setTimeout(r, 0));

let added;
let gate;
let presses;
let newest;
let region;

/** What /account/alerts/recent/ answers: the newest alert first. */
const alertsAnswer = () => ({ alerts: newest ? [{ sent_at: newest }] : [] });
/** The panels' own fetches, the alerts' left out. */
const panelFetches = () => fetch.mock.calls.filter(([url]) => !String(url).startsWith('/account/alerts/'));

/**
 * Load fresh copies of the modules.
 *
 * @param {{url?: string, phone?: boolean, bar?: string}} [options]
 *   `phone`: the screen is a phone's, or else the map has its sidebar; `bar`:
 *   what base.html's head script set.
 */
async function load({ url = '/map/', phone = true, bar = 'installed' } = {}) {
  window.history.replaceState(null, '', url);
  document.documentElement.setAttribute('data-app-bar', bar);
  document.documentElement.setAttribute('data-side-nav', 'names');
  placeSubjectNav(phone);
  // The head script's own listener is the first.
  gate = {
    matches: phone,
    listeners: [({ matches }) => placeSubjectNav(matches)],
    addEventListener: (_t, fn) => gate.listeners.push(fn),
  };
  window.matchMedia = vi.fn((query) => (
    query === '(max-width: 639.98px)'
      ? gate
      : { matches: false, addEventListener: vi.fn(), addListener: vi.fn() }
  ));
  vi.resetModules();
  await import('../../static/js/overlays.js');
  await import('../../static/js/sheet_detents_core.js');
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/map_sheet.js');
  vi.spyOn(window.MapSheet, 'handOff');
  region = window.MapSheet.attach($('region-sheet'), {});
  // In the page's own order: an address opens its panel as phone_tabs.js
  // runs, and what fills the panel has to be listening by then.
  for (const name of BAR_SCRIPTS) await import(`../../static/js/${name}.js`);
  await tick();
}

beforeEach(() => {
  added = [];
  presses = [];
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn, opts]);
    return original(type, fn, opts);
  });
  document.body.innerHTML = MARKUP;
  // The Layers rows toggle themselves and keep the click to themselves, as
  // map_basemap_picker.js has them.
  $('basemap-menu').addEventListener('click', (event) => {
    event.stopPropagation();
    const pressed = event.target.closest('[role="menuitemcheckbox"]');
    presses.push(pressed);
    pressed.setAttribute('aria-checked', String(pressed.getAttribute('aria-checked') !== 'true'));
  });
  let saved = false;
  window.pwaSavedPanel = {
    open: vi.fn(() => { saved = true; }),
    openAt: vi.fn(() => { saved = true; }),
    close: vi.fn(() => { saved = false; }),
    isOpen: () => saved,
  };
  newest = null;
  window.pwaTodaySeen = { read: vi.fn(() => ''), markSeen: vi.fn() };
  vi.stubGlobal('fetch', vi.fn(async (url) => (
    String(url).startsWith('/account/alerts/')
      ? { ok: true, json: async () => alertsAnswer() }
      : { ok: true, headers: new Headers(), text: async () => '<p>Your regions</p>' }
  )));
  window.pwaMapHelpMenu = { open: vi.fn() };
  window.pwaLayersMenu = { openAt: vi.fn() };
  window.pwaTerrainFilterSheet = { open: vi.fn() };
  window.pwaReportSheet = { openForm: vi.fn() };
  window.pwaRouteDraw = { start: vi.fn() };
  window.pwaRoutesSheet = { upload: vi.fn() };
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  for (const key of [
    'MapSheet', 'pwaMapOverlays', 'pwaPhoneTabs', 'pwaPhoneTabsCore', 'pwaSavedPanel',
    'pwaTodaySeen', 'pwaMapHelpMenu', 'pwaLayersMenu', 'pwaTerrainFilterSheet', 'pwaReportSheet', 'pwaRouteDraw',
    'pwaRoutesSheet', 'pwaRegionSheet', 'pwaPlaceSheet', 'pwaWeatherDetail', 'CloseWatcher', 'matchMedia',
  ]) delete window[key];
  clearSubjectNav();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('one panel at a time', () => {
  it.each(Object.keys(PANELS))('opens and closes %s', async (name) => {
    await load();
    tab(name).click();
    expect(openSheets()).toEqual([name]);
    expect(expanded()).toEqual([name]);
    expect(sheet(name).hasAttribute('data-tab-open')).toBe(true);
    tab(name).click();
    expect(openSheets()).toEqual([]);
    expect(expanded()).toEqual([]);
  });

  it('says which panel opened, once it is mounted and shown (SNOW-1750)', async () => {
    await load();
    const opened = [];
    document.addEventListener('snowdesk:subject-open', ({ detail }) => {
      opened.push([detail.tab, detail.sheet.hidden, Boolean(detail.sheet.querySelector('[data-panel-switch]'))]);
    });
    tab('weather').click();
    tab('weather').click();
    tab('terrain').click();
    expect(opened).toEqual([['weather', false, true], ['terrain', false, true]]);
  });

  it('swaps in place: the height is handed on and the next does not rise', async () => {
    await load();
    tab('avalanche').click();
    expect(window.MapSheet.handOff).not.toHaveBeenCalled();
    window.MapSheet.handOff.mockImplementation(() => {
      // Before the card going has closed, or there is no height to read.
      expect(sheet('avalanche').hidden).toBe(false);
      return true;
    });
    tab('terrain').click();
    expect(window.MapSheet.handOff).toHaveBeenCalledOnce();
    expect(openSheets()).toEqual(['terrain']);
    expect(sheet('terrain').hasAttribute('data-tab-open')).toBe(false);
  });

  it('swaps with Saved both ways', async () => {
    await load();
    tab('weather').click();
    tab('saved').click();
    expect(openSheets()).toEqual([]);
    expect(sheet('saved').hidden).toBe(false);
    expect(expanded()).toEqual(['saved']);
    tab('routes').click();
    expect(sheet('saved').hidden).toBe(true);
    expect(expanded()).toEqual(['routes']);
  });

  it('closes on ×, and gives the keyboard back to the tab', async () => {
    await load();
    tab('avalanche').click();
    sheet('avalanche').querySelector('[data-action="dismiss"]').click();
    await tick();
    expect(openSheets()).toEqual([]);
    expect(expanded()).toEqual([]);
    expect(document.activeElement).toBe(tab('avalanche'));
  });

  it('closes an open object sheet, and is closed by one', async () => {
    await load();
    region.open();
    tab('avalanche').click();
    expect($('region-sheet').hidden).toBe(true);
    region.open();
    await tick();
    expect(openSheets()).toEqual([]);
    expect(expanded()).toEqual([]);
  });
});

describe('Saved (SNOW-1752)', () => {
  it('opens on its rows, not on the list last used', async () => {
    await load();
    tab('saved').click();
    expect(sheet('saved').querySelector('[data-panel-open="saved-places"]')).not.toBeNull();
    expect(window.pwaSavedPanel.open).not.toHaveBeenCalled();
    tab('saved').click();
    expect(sheet('saved').hidden).toBe(true);
    expect(expanded()).toEqual([]);
  });

  it('is the open tab over a list too, and a tap there closes the list', async () => {
    await load();
    window.pwaSavedPanel.openAt('trips');
    document.dispatchEvent(new CustomEvent('snowdesk:saved-panel-change'));
    expect(expanded()).toEqual(['saved']);
    tab('saved').click();
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
    expect(sheet('saved').hidden).toBe(true);
    expect(expanded()).toEqual([]);
  });

  it('goes back from a list to the rows, in place', async () => {
    await load();
    window.pwaSavedPanel.openAt('trips');
    window.pwaPhoneTabs.openSaved();
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
    expect(sheet('saved').hidden).toBe(false);
    expect(sheet('saved').hasAttribute('data-tab-open')).toBe(false);
    expect(window.MapSheet.handOff).toHaveBeenCalledOnce();
    expect(expanded()).toEqual(['saved']);
  });
});

describe('the switches', () => {
  it('changes no layer when a panel opens, swaps or closes', async () => {
    await load();
    for (const name of [...TABS, 'saved']) tab(name).click();
    expect(presses).toEqual([]);
  });

  it('presses the Layers row and shows its state', async () => {
    await load();
    tab('avalanche').click();
    control('danger').click();
    expect(presses).toEqual([row('danger')]);
    expect(control('danger').getAttribute('aria-checked')).toBe('true');
    control('danger').click();
    expect(control('danger').getAttribute('aria-checked')).toBe('false');
  });

  it('opens on the state the rows already have', async () => {
    await load();
    row('problem_terrain').setAttribute('aria-checked', 'true');
    tab('avalanche').click();
    expect(control('problem_terrain').getAttribute('aria-checked')).toBe('true');
    expect(control('community_reports').getAttribute('aria-checked')).toBe('false');
  });

  it("follows a row moved elsewhere, its offline state and its zoom hint", async () => {
    await load();
    tab('terrain').click();
    const source = row('rest_zones');
    const hint = source.parentElement.querySelector('[data-zoom-hint]');
    hint.textContent = '· zoom in';
    hint.hidden = false;
    source.setAttribute('aria-disabled', 'true');
    source.setAttribute('aria-checked', 'true');
    await tick();
    expect(control('rest_zones').getAttribute('aria-checked')).toBe('true');
    expect(control('rest_zones').getAttribute('aria-disabled')).toBe('true');
    expect(control('rest_zones').querySelector('[data-panel-switch-hint]').textContent).toBe('· zoom in');
  });

  it('says what a disabled row needs in place of its detail, then puts it back (SNOW-1769)', async () => {
    await load();
    tab('avalanche').click();
    const source = row('problem_terrain');
    const item = source.closest('li');
    const detail = () => control('problem_terrain').querySelector('[data-panel-detail]').textContent;
    const hint = () => control('problem_terrain').querySelector('[data-panel-switch-hint]');
    expect(detail()).toBe('From zoom 11');

    item.querySelector('[data-zoom-hint]').textContent = '· zoom in';
    item.querySelector('[data-zoom-hint]').hidden = false;
    item.querySelector('[data-row-reason]').hidden = false;
    source.setAttribute('aria-disabled', 'true');
    await tick();
    expect(control('problem_terrain').getAttribute('aria-disabled')).toBe('true');
    expect(detail()).toBe('Needs the bulletin');
    expect(hint().hidden).toBe(true);

    item.querySelector('[data-row-reason]').hidden = true;
    source.removeAttribute('aria-disabled');
    await tick();
    expect(detail()).toBe('From zoom 11');
    expect(hint().textContent).toBe('· zoom in');
  });
});

describe('the two marks', () => {
  it('turns blue for a layer with every panel shut', async () => {
    await load();
    row('weather').setAttribute('aria-checked', 'true');
    await tick();
    expect(blue()).toEqual(['weather']);
    expect(expanded()).toEqual([]);
    expect(tab('weather').querySelector('[data-app-tab-layers-on]').hidden).toBe(false);
  });

  it('counts a secondary switch', async () => {
    await load();
    row('rest_zones').setAttribute('aria-checked', 'true');
    await tick();
    expect(blue()).toEqual(['terrain']);
  });

  it('keeps the black bar and the blue apart', async () => {
    await load();
    row('danger').setAttribute('aria-checked', 'true');
    tab('terrain').click();
    await tick();
    expect(blue()).toEqual(['avalanche']);
    expect(expanded()).toEqual(['terrain']);
    row('danger').setAttribute('aria-checked', 'false');
    await tick();
    expect(blue()).toEqual([]);
    expect(expanded()).toEqual(['terrain']);
    expect(tab('avalanche').querySelector('[data-app-tab-layers-on]').hidden).toBe(true);
  });

  it('turns Saved blue for its places on the map, as it does the rest', async () => {
    $('basemap-menu').querySelector('ul').insertAdjacentHTML('beforeend', layersRow('places'));
    await load();
    row('places').setAttribute('aria-checked', 'true');
    await tick();
    expect(blue()).toEqual(['saved']);
  });
});

describe('Sync with bulletin (SNOW-1749)', () => {
  it('is a setting, not a layer: it never turns the tab blue, and a tap here moves no layer', async () => {
    await load();
    tab('terrain').click();
    const pressed = vi.fn();
    document.getElementById('basemap-menu').addEventListener('click', pressed);
    sheet('terrain').querySelector('[data-panel-toggle]').click();
    await tick();
    expect(blue()).not.toContain('terrain');
    expect(pressed).not.toHaveBeenCalled();
  });
});

describe("SAC routes' zoom hint (SNOW-1753)", () => {
  it('is the one on the row that opens its Layers page', async () => {
    await load();
    const hint = document.querySelector('[data-zoom-gate="ski_routes"] [data-zoom-hint]');
    hint.textContent = '· zoom in';
    hint.hidden = false;
    tab('routes').click();
    await tick();
    for (const key of ['ski_tours', 'ski_summits']) {
      expect(control(key).querySelector('[data-panel-switch-hint]').textContent).toBe('· zoom in');
    }
    expect(control('routes').querySelector('[data-panel-switch-hint]').textContent).toBe('');
  });
});

describe("SAC's summits and huts", () => {
  it('have a switch of their own', async () => {
    await load();
    tab('routes').click();
    control('ski_summits').click();
    expect(presses).toEqual([row('ski_summits')]);
    await tick();
    expect(control('ski_tours').getAttribute('aria-checked')).toBe('false');
    expect(blue()).toContain('routes');
  });
});

describe('the rows that lead on', () => {
  it.each([
    ['avalanche', 'new-observation', () => window.pwaReportSheet.openForm, []],
    ['avalanche', 'avalanche-settings', () => window.pwaLayersMenu.openAt, ['bulletins', expect.any(Function)]],
    ['terrain', 'terrain-settings', () => window.pwaTerrainFilterSheet.open, [{ fromPanel: true }]],
    ['routes', 'draw-route', () => window.pwaRouteDraw.start, []],
    ['routes', 'upload-route', () => window.pwaRoutesSheet.upload, []],
  ])('%s leads to %s once the tap is over', async (name, lead, opener, args) => {
    await load();
    tab(name).click();
    sheet(name).querySelector(`[data-panel-lead="${lead}"]`).click();
    expect(opener()).not.toHaveBeenCalled();
    await tick();
    expect(opener()).toHaveBeenCalledWith(...args);
  });
});

describe('back from the settings a panel led to', () => {
  it.each([['avalanche', 'avalanche-settings']])(
    'opens %s again', async (name, lead) => {
      await load();
      tab(name).click();
      sheet(name).querySelector(`[data-panel-lead="${lead}"]`).click();
      await tick();
      const [, back] = window.pwaLayersMenu.openAt.mock.calls[0];
      tab(name).click();
      expect(openSheets()).toEqual([]);
      back();
      expect(openSheets()).toEqual([name]);
      back();
      expect(openSheets()).toEqual([name]);
    },
  );
});

describe('an alert (SNOW-1751)', () => {
  let opened;
  beforeEach(() => {
    opened = [];
    document.addEventListener('snowdesk:subject-open', ({ detail }) => {
      opened.push([detail.tab, detail.today]);
    });
  });

  it('opens Avalanche on today', async () => {
    await load();
    tab('terrain').click();
    window.pwaPhoneTabs.openToday();
    expect(openSheets()).toEqual(['avalanche']);
    expect(opened).toEqual([['terrain', false], ['avalanche', true]]);
  });

  it('leaves the panel up when it is open already, and goes to today', async () => {
    await load();
    tab('avalanche').click();
    window.pwaPhoneTabs.openToday();
    expect(openSheets()).toEqual(['avalanche']);
    expect(opened).toEqual([['avalanche', false], ['avalanche', true]]);
  });

  it('is what ?panel=today opens', async () => {
    await load({ url: '/map/?panel=today' });
    expect(opened).toEqual([['avalanche', true]]);
    expect(window.location.search).toBe('');
  });

  it('goes to today when a tapped alert reaches the open map', async () => {
    const worker = new EventTarget();
    vi.stubGlobal('navigator', Object.create(navigator, { serviceWorker: { value: worker } }));
    await load();
    worker.dispatchEvent(new MessageEvent('message', { data: { type: 'something-else' } }));
    expect(openSheets()).toEqual([]);
    worker.dispatchEvent(new MessageEvent('message', { data: { type: 'open-today' } }));
    expect(openSheets()).toEqual(['avalanche']);
    expect(opened).toEqual([['avalanche', true]]);
  });
});

describe("the Avalanche tab's dot (SNOW-1751)", () => {
  const dot = () => tab('avalanche').querySelector('[data-app-tab-dot]');
  const SENT = '2026-12-29T16:05:00+00:00';

  it('shows for an alert sent since this device last looked', async () => {
    newest = SENT;
    await load();
    await tick();
    expect(dot().hidden).toBe(false);
  });

  it('stays away with none sent, or with the newest seen', async () => {
    await load();
    await tick();
    expect(dot().hidden).toBe(true);
    newest = SENT;
    window.pwaTodaySeen.read.mockReturnValue(SENT);
    await load();
    await tick();
    expect(dot().hidden).toBe(true);
  });

  it('goes as the panel opens, which marks the alerts seen', async () => {
    newest = SENT;
    window.pwaTodaySeen.markSeen.mockImplementation(() => window.pwaTodaySeen.read.mockReturnValue(SENT));
    await load();
    await tick();
    tab('weather').click();
    expect(window.pwaTodaySeen.markSeen).not.toHaveBeenCalled();
    expect(dot().hidden).toBe(false);
    tab('avalanche').click();
    expect(window.pwaTodaySeen.markSeen).toHaveBeenCalledOnce();
    expect(dot().hidden).toBe(true);
  });

  it('is read again on a page brought back from the cache', async () => {
    newest = SENT;
    await load();
    await tick();
    window.pwaTodaySeen.read.mockReturnValue(SENT);
    window.dispatchEvent(new PageTransitionEvent('pageshow', { persisted: true }));
    expect(dot().hidden).toBe(true);
  });

  it('asks for nothing without alerts on the account, and stays hidden offline', async () => {
    document.querySelector('[data-phone-tabbar]').removeAttribute('data-alerts-url');
    await load();
    expect(fetch).not.toHaveBeenCalled();
    document.querySelector('[data-phone-tabbar]').setAttribute('data-alerts-url', '/account/alerts/recent/');
    fetch.mockRejectedValue(new TypeError('offline'));
    await load();
    await tick();
    expect(dot().hidden).toBe(true);
  });
});

describe('the address', () => {
  it('opens ?tab= once and takes it off, the rest kept', async () => {
    await load({ url: '/map/?tab=weather&d=2026-02-10' });
    expect(openSheets()).toEqual(['weather']);
    expect(window.location.search).toBe('?d=2026-02-10');
  });

  it.each(['tab=avalanche', 'panel=today'])('fills the panel ?%s opens', async (query) => {
    await load({ url: `/map/?${query}` });
    await tick();
    expect(panelFetches()).toHaveLength(1);
    expect(sheet('avalanche').textContent).toContain('Your regions');
  });

  it.each(['tab', 'panel'])('opens ?%s=saved on the rows', async (param) => {
    await load({ url: `/map/?${param}=saved` });
    expect(sheet('saved').hidden).toBe(false);
    expect(window.pwaSavedPanel.open).not.toHaveBeenCalled();
  });

  it('ignores a tab it does not know', async () => {
    await load({ url: '/map/?tab=today' });
    expect(openSheets()).toEqual([]);
    expect(expanded()).toEqual([]);
  });

  it.each([
    ['today', () => expect(openSheets()).toEqual(['avalanche'])],
    ['saved', () => expect(sheet('saved').hidden).toBe(false)],
    ['help', () => expect(window.pwaMapHelpMenu.open).toHaveBeenCalledOnce()],
  ])('opens ?panel=%s beside the sidebar too', async (name, opened) => {
    await load({ url: `/map/?panel=${name}`, phone: false });
    opened();
    expect(window.location.search).toBe('');
  });

  it("leaves map.js's own ?panel= values alone", async () => {
    await load({ url: '/map/?panel=routes' });
    expect(window.location.search).toBe('?panel=routes');
    expect(expanded()).toEqual([]);
  });
});

describe('around the bar', () => {
  it('is inert while the intro covers it', async () => {
    $('map-intro').hidden = false;
    await load();
    const bar = document.querySelector('[data-phone-tabbar]');
    expect(bar.hasAttribute('inert')).toBe(true);
    $('map-intro').hidden = true;
    await tick();
    expect(bar.hasAttribute('inert')).toBe(false);
  });

  it('is a phone\'s below 640px, and not beside the sidebar (SNOW-1774)', async () => {
    await load({ phone: false });
    expect(window.pwaPhoneTabsCore.onPhone()).toBe(false);
    await load();
    expect(window.pwaPhoneTabsCore.onPhone()).toBe(true);
  });

  it('keeps a panel open from the bar to the sidebar and back (SNOW-1774)', async () => {
    await load();
    const width = vi.fn();
    window.pwaPhoneTabsCore.onPhoneWidth(width);
    tab('terrain').click();
    for (const matches of [false, true]) {
      gate.matches = matches;
      for (const fn of gate.listeners) fn({ matches });
    }
    expect(openSheets()).toEqual(['terrain']);
    expect(width.mock.calls).toEqual([[false], [true]]);
  });

  it('tells a phone\'s browser from the installed app (SNOW-1768)', async () => {
    await load({ bar: 'browser' });
    expect(window.pwaPhoneTabsCore.installed()).toBe(false);
    await load({ bar: 'installed' });
    expect(window.pwaPhoneTabsCore.installed()).toBe(true);
  });
});

describe('back to what the panel covered (SNOW-1759)', () => {
  const RESORT = { kind: 'resort', id: 'verbier', name: 'Verbier', lngLat: [7.2, 46.1] };
  const PIN = { kind: 'favourite', id: 'abc', name: 'Lac des Vaux', lngLat: [7.3, 46.2] };
  let watchers;
  let returned;
  let objects;
  let list;
  let layers;

  /**
   * Boot with the three object sheets, one Saved list and Layers on the real
   * controller, so each open closes the others as it does on the page.
   *
   * @param {{closeWatcher?: boolean, phone?: boolean}} [options]
   */
  async function boot({ closeWatcher = true, phone = true } = {}) {
    watchers = [];
    returned = [];
    if (closeWatcher) {
      window.CloseWatcher = class extends EventTarget {
        constructor() {
          super();
          this.live = true;
          watchers.push(this);
        }

        destroy() { this.live = false; }
      };
    }
    for (const id of ['place-sheet', 'weather-sheet', 'favourite-sheet', 'layers']) {
      document.body.insertAdjacentHTML('beforeend', `<div id="${id}" tabindex="-1" data-overlay hidden
        ${id === 'favourite-sheet' ? 'data-sheet-card data-detents="peek,half,full" data-detent-initial="half"' : ''}></div>`);
    }
    const listener = (event) => {
      returned.push(event.detail);
      objects.place.open();
    };
    document.addEventListener('snowdesk:place-return', listener);
    await load({ phone });
    const attach = (id) => window.MapSheet.attach($(id), {});
    objects = { region, place: attach('place-sheet'), weather: attach('weather-sheet') };
    list = attach('favourite-sheet');
    layers = attach('layers');
    let shown = RESORT;
    window.pwaPlaceSheet = {
      show: (place) => { shown = place; objects.place.open(); },
      current: () => (objects.place.isOpen() ? { ...shown } : null),
    };
    window.pwaWeatherDetail = { isOpen: objects.weather.isOpen, reopen: vi.fn(() => objects.weather.open()) };
    window.pwaRegionSheet = { reopen: vi.fn(() => region.open()) };
    window.pwaSavedPanel = { open: vi.fn(() => list.open()), close: list.close, isOpen: list.isOpen };
  }

  const OBJECTS = {
    region: () => region.open(),
    weather: () => objects.weather.open(),
    place: () => window.pwaPlaceSheet.show(RESORT),
  };
  const shownObjects = () => Object.keys(OBJECTS).filter((name) => objects[name].isOpen());
  const cross = (el) => {
    if (!el.querySelector('[data-action="dismiss"]')) el.innerHTML = '<button data-action="dismiss">×</button>';
    el.querySelector('[data-action="dismiss"]').click();
  };
  /** Pull a sheet down by its header until it closes, a detent at a time. */
  const dragClosed = (el) => {
    if (!el.querySelector('[data-sheet-drag]')) el.innerHTML = '<div data-sheet-drag>Places</div>';
    el.getBoundingClientRect = () => ({ top: 368, bottom: 768, height: 400, left: 0, right: 0, width: 0 });
    const send = (type, clientY, timeStamp) => {
      const event = new Event(type, { bubbles: true, cancelable: true });
      Object.defineProperties(event, {
        clientY: { value: clientY }, pointerId: { value: 1 }, timeStamp: { value: timeStamp },
      });
      el.querySelector('[data-sheet-drag]').dispatchEvent(event);
    };
    for (let pull = 0; pull < 3 && !el.hidden; pull += 1) {
      send('pointerdown', 400, 0);
      send('pointermove', 790, 1000);
      send('pointerup', 790, 1000);
    }
  };
  const WAYS = {
    tab: (name) => tab(name).click(),
    '×': (name) => cross(sheet(name)),
    Escape: () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true })),
    Back: () => watchers.at(-1).dispatchEvent(new Event('close')),
  };

  for (const object of Object.keys(OBJECTS)) {
    it.each(Object.keys(WAYS))(`brings the ${object} back after %s`, async (way) => {
      await boot();
      OBJECTS[object]();
      tab('weather').click();
      expect(shownObjects()).toEqual([]);
      WAYS[way]('weather');
      await tick();
      expect(openSheets()).toEqual([]);
      expect(expanded()).toEqual([]);
      expect(shownObjects()).toEqual([object]);
    });
  }

  it('says which place it was', async () => {
    await boot();
    for (const place of [RESORT, PIN]) {
      window.pwaPlaceSheet.show(place);
      tab('routes').click();
      tab('routes').click();
      await tick();
    }
    expect(returned).toEqual([RESORT, PIN]);
  });

  it('keeps the first object through a swap of tabs', async () => {
    await boot();
    region.open();
    tab('weather').click();
    tab('terrain').click();
    await tick();
    tab('terrain').click();
    await tick();
    expect(shownObjects()).toEqual(['region']);
  });

  it.each(['×', 'Escape', 'Back', 'tab'])('comes back from a Saved list, and from the rows, on %s', async (way) => {
    await boot();
    for (const inList of [false, true]) {
      region.open();
      tab('saved').click();
      if (inList) list.open();
      await tick();
      expect(expanded()).toEqual(['saved']);
      if (way === '×') cross(inList ? $('favourite-sheet') : sheet('saved'));
      else WAYS[way]('saved');
      await tick();
      expect(expanded()).toEqual([]);
      expect(shownObjects()).toEqual(['region']);
    }
  });

  it('brings nothing back when another surface takes over, then or later', async () => {
    await boot();
    region.open();
    tab('saved').click();
    layers.open();
    await tick();
    expect(shownObjects()).toEqual([]);
    list.open();
    await tick();
    cross($('favourite-sheet'));
    await tick();
    expect(shownObjects()).toEqual([]);
  });

  it('brings back no place once the map has been tapped, and leaves a region to answer for itself', async () => {
    await boot();
    for (const object of ['place', 'weather', 'region']) {
      OBJECTS[object]();
      tab('terrain').click();
      document.dispatchEvent(new CustomEvent('snowdesk:region-selected', { detail: { region_id: null } }));
      tab('terrain').click();
      await tick();
    }
    expect(returned).toEqual([]);
    expect(window.pwaWeatherDetail.reopen).not.toHaveBeenCalled();
    expect(window.pwaRegionSheet.reopen).toHaveBeenCalledOnce();
  });

  it('brings nothing back over a route opened from the map meanwhile', async () => {
    await boot();
    const map = document.body.appendChild(Object.assign(document.createElement('div'), { id: 'map' }));
    const railChanged = () => document.dispatchEvent(new CustomEvent('snowdesk:route-rail-changed', { detail: null }));
    for (const object of Object.keys(OBJECTS)) {
      OBJECTS[object]();
      tab('terrain').click();
      map.setAttribute('data-route-rail-open', '');
      railChanged();
      tab('terrain').click();
      await tick();
      expect(shownObjects()).toEqual([]);
      map.removeAttribute('data-route-rail-open');
      railChanged();
    }
    // A route that closes under the panel is not one opened over it.
    region.open();
    tab('terrain').click();
    railChanged();
    tab('terrain').click();
    await tick();
    expect(shownObjects()).toEqual(['region']);
  });

  it('comes back when Saved is dragged closed, from its rows and from a list', async () => {
    await boot();
    for (const inList of [false, true]) {
      region.open();
      tab('saved').click();
      if (inList) list.open();
      await tick();
      const open = inList ? $('favourite-sheet') : sheet('saved');
      dragClosed(open);
      expect(open.hidden).toBe(true);
      await tick();
      expect(expanded()).toEqual([]);
      expect(shownObjects()).toEqual(['region']);
    }
  });

  it('opens nothing over what was opened since', async () => {
    await boot();
    region.open();
    tab('terrain').click();
    tab('terrain').click();
    tab('routes').click();
    await tick();
    expect(openSheets()).toEqual(['routes']);
    expect(shownObjects()).toEqual([]);
  });

  it('does not bring back a sheet its own back pill left', async () => {
    await boot();
    region.open();
    window.pwaPhoneTabs.select('avalanche', { back: true });
    tab('avalanche').click();
    await tick();
    expect(shownObjects()).toEqual([]);
  });

  it('listens for Back once per opening, and adds nothing to the history', async () => {
    const push = vi.spyOn(window.history, 'pushState');
    await boot();
    expect(watchers).toEqual([]);
    tab('weather').click();
    tab('terrain').click();
    await tick();
    expect(watchers.map((w) => w.live)).toEqual([true]);
    cross(sheet('terrain'));
    await tick();
    expect(watchers.map((w) => w.live)).toEqual([false]);
    tab('weather').click();
    expect(watchers.map((w) => w.live)).toEqual([false, true]);
    expect(push).not.toHaveBeenCalled();
  });

  it('works without CloseWatcher', async () => {
    await boot({ closeWatcher: false });
    region.open();
    tab('weather').click();
    tab('weather').click();
    await tick();
    expect(shownObjects()).toEqual(['region']);
  });

  it('listens for Back as an open panel comes to a phone\'s width, and stops as it leaves (SNOW-1774)', async () => {
    await boot({ phone: false });
    tab('avalanche').click();
    await tick();
    expect(watchers).toEqual([]);
    const cross640 = (matches) => {
      gate.matches = matches;
      for (const fn of gate.listeners) fn({ matches });
    };
    cross640(true);
    expect(watchers.map(({ live }) => live)).toEqual([true]);
    cross640(false);
    expect(watchers.map(({ live }) => live)).toEqual([false]);
    expect(openSheets()).toEqual(['avalanche']);
  });

  it('opens the same panels beside the sidebar, and leaves Back alone (SNOW-1774)', async () => {
    await boot({ phone: false });
    region.open();
    tab('avalanche').click();
    await tick();
    expect(openSheets()).toEqual(['avalanche']);
    expect(watchers).toEqual([]);
    tab('avalanche').click();
    await tick();
    expect(shownObjects()).toEqual(['region']);
  });
  it('leaves an open route\'s card open, for CSS to cover and uncover', async () => {
    document.body.insertAdjacentHTML('beforeend', '<div id="route-rail"></div>');
    await boot({ phone: false });
    for (const name of ['weather', 'saved', 'saved']) {
      tab(name).click();
      await tick();
      expect($('route-rail').hidden).toBe(false);
    }
  });
});
