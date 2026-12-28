/*
 * tests/js/test_map_mode.js — the Conditions switch (SNOW-1394, SNOW-1421,
 * SNOW-1586): the date row's #map-conditions-switch and the layers menu's
 * Conditions group, one setting. Conditions on is `dated`, off `terrain`.
 *
 * static/js/map_mode.js against stub suppression hooks, so what it ASKS of
 * map.js is the assertion; tests/js/test_map_mode_suppression.js boots
 * map.js and pins what the hooks then paint. What is pinned here:
 *
 *   - the switch's two states, on <html data-map-mode> and aria-checked;
 *     off leaves the date stepper in place but `inert` (map.css dims it
 *     under data-map-mode="terrain", which jsdom cannot compute, so that
 *     rule is pinned in tests/map/test_map_page.py and `inert` here);
 *   - a change holds Conditions' own layers, the field observations among
 *     them, and releases the rest, through every hook's setSuppressed with
 *     MAP_MODE (holds first), and calls no show() or hide(); a boot calls
 *     none (map.js applied it);
 *   - the URL keeps ?d= and every other parameter, and the setting is
 *     stored;
 *   - the layers menu's group switch and the date row's stay in step, and
 *     the group names the map's day at first render and after
 *     snowdesk:date-changed;
 *   - a tap on the date opens the calendar, and nothing in this module
 *     stands in its way;
 *   - toConditionsToday() switches Conditions on, on today (SNOW-1422), and
 *     a change announces snowdesk:map-mode-changed, which map.js and the
 *     place sheet act on;
 *   - the Today panel's sun is left alone.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/layer_visibility_core.js';
import '../../static/js/map_mode_core.js';

const STORAGE_KEY = 'snowdesk.map.mode';

const FIXTURE = `
  <div id="map-date-row">
    <button id="map-day-prev" type="button"></button>
    <button id="map-calendar-toggle" type="button" aria-label="Jump to a date" aria-controls="map-calendar">
      <span id="map-date-ribbon">Tue 10 Feb</span>
    </button>
    <button id="map-day-next" type="button"></button>
    <button id="map-conditions-switch" type="button" role="switch" aria-checked="true"
            aria-label="Conditions"></button>
    <button id="map-today-panel-toggle" type="button"></button>
  </div>
  <div id="basemap-menu">
    <ul data-layers-page="main">
      <li role="none" data-map-conditions-group>
        <button type="button" role="menuitemcheckbox" data-map-conditions-switch
                aria-checked="true" aria-label="Conditions">
          <span>Conditions</span><span data-map-conditions-day></span>
        </button>
        <ul role="group">
          <li role="none"><button data-layer-master="bulletins">Avalanche bulletins</button></li>
          <li role="none"><button data-overlay-key="weather">Weather</button></li>
          <li role="none"><button data-overlay-key="community_reports">Observations</button></li>
        </ul>
      </li>
      <li role="none"><button data-overlay-key="terrain">Steep terrain</button></li>
      <li role="none"><button data-overlay-key="favourites">Places</button></li>
    </ul>
  </div>
  <div id="season-scrubber" data-today="2026-02-12"></div>`;

const ALL_HOOKS = [
  'bulletins', 'weather', 'problem_terrain', 'community_reports', 'your_season',
  'terrain_filter', 'ski_tours', 'rest_zones',
];

let calls;
let menuClicks;
let calendarOpens;
let modeEvents;
let added;

/** A suppression hook that records its calls. */
const hook = (name) => ({
  setSuppressed: (reason, active) => calls.push([name, reason, active]),
  show: () => calls.push([name, 'show']),
  hide: () => calls.push([name, 'hide']),
});

/** Load a fresh copy of the IIFE. */
async function load() {
  vi.resetModules();
  await import('../../static/js/map_mode.js');
}

const dateRowSwitch = () => document.getElementById('map-conditions-switch');
const menuSwitch = () => document.querySelector('[data-map-conditions-switch]');
const groupDay = () => document.querySelector('[data-map-conditions-day]');
const checked = () => [dateRowSwitch(), menuSwitch()].map((el) => el.getAttribute('aria-checked'));

beforeEach(() => {
  document.body.innerHTML = FIXTURE;
  delete document.documentElement.dataset.mapMode;
  localStorage.clear();
  history.replaceState(null, '', '/map/?d=2026-02-10&panel=routes');
  calls = [];
  menuClicks = [];
  calendarOpens = 0;
  modeEvents = [];
  added = [];
  window.pwaBulletinsLayer = hook('bulletins');
  window.pwaWeatherLayer = hook('weather');
  window.pwaBulletinTerrain = hook('problem_terrain');
  window.pwaCommunityReportsOverlay = hook('community_reports');
  window.pwaYourSeasonLayer = hook('your_season');
  window.pwaTerrainFilter = hook('terrain_filter');
  window.pwaSkiTours = hook('ski_tours');
  window.pwaRestZones = hook('rest_zones');
  // Stand-ins for the handlers the switch sits beside: the layers picker's
  // outside-tap dismiss and map_calendar.js's toggle.
  document.getElementById('basemap-menu').addEventListener('click', (e) => {
    menuClicks.push(e.target.textContent);
  });
  document.getElementById('map-calendar-toggle').addEventListener('click', () => {
    calendarOpens += 1;
  });
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn, opts]);
    return original(type, fn, opts);
  });
  document.addEventListener('snowdesk:map-mode-changed', (e) => modeEvents.push(e.detail.mode));
});

afterEach(() => {
  for (const [type, fn, opts] of added) document.removeEventListener(type, fn, opts);
  vi.restoreAllMocks();
  for (const name of [
    'pwaBulletinsLayer', 'pwaWeatherLayer', 'pwaCommunityReportsOverlay', 'pwaBulletinTerrain',
    'pwaTerrainFilter', 'pwaSkiTours', 'pwaRestZones', 'pwaMapMode', 'pwaPhoneTabsCore',
  ]) {
    delete window[name];
  }
});

describe('without the flag', () => {
  // SNOW-1412: map_mode.js is in the map bundle, so it loads for everyone;
  // only the flagged template renders the switch it needs.
  it('does nothing when the page renders no Conditions switch', async () => {
    dateRowSwitch().remove();
    const before = added.length;
    await load();
    expect(window.pwaMapMode).toBeUndefined();
    expect(document.documentElement.dataset.mapMode).toBeUndefined();
    expect(added.length).toBe(before);
  });
});

describe('the date row\'s switch', () => {
  it('opens on, with Conditions on, on a bare URL', async () => {
    await load();
    expect(document.documentElement.dataset.mapMode).toBe('dated');
    expect(dateRowSwitch().getAttribute('role')).toBe('switch');
    expect(dateRowSwitch().getAttribute('aria-checked')).toBe('true');
    expect(window.pwaMapMode.isTerrain()).toBe(false);
  });

  it('switches Conditions off on a tap', async () => {
    await load();
    dateRowSwitch().click();

    expect(dateRowSwitch().getAttribute('aria-checked')).toBe('false');
    // map.css dims the steps and the date under this attribute.
    expect(document.documentElement.dataset.mapMode).toBe('terrain');
    expect(window.pwaMapMode.isTerrain()).toBe(true);
    expect(modeEvents).toEqual(['terrain']);
  });

  it('keeps the date stepper shown but inert while Conditions is off', async () => {
    await load();
    const stepper = ['map-day-prev', 'map-calendar-toggle', 'map-day-next'].map((id) =>
      document.getElementById(id)
    );
    expect(stepper.map((el) => el.inert)).toEqual([false, false, false]);

    dateRowSwitch().click();
    expect(stepper.map((el) => el.inert)).toEqual([true, true, true]);
    expect(stepper.map((el) => el.hidden)).toEqual([false, false, false]);

    dateRowSwitch().click();
    expect(stepper.map((el) => el.inert)).toEqual([false, false, false]);
  });

  it('opens with the stepper inert on ?mode=terrain', async () => {
    history.replaceState(null, '', '/map/?mode=terrain');
    await load();
    expect(document.getElementById('map-calendar-toggle').inert).toBe(true);
  });

  it('switches Conditions back on on a second tap', async () => {
    await load();
    dateRowSwitch().click();
    dateRowSwitch().click();

    expect(dateRowSwitch().getAttribute('aria-checked')).toBe('true');
    expect(document.documentElement.dataset.mapMode).toBe('dated');
    expect(modeEvents).toEqual(['terrain', 'dated']);
  });

  it('keeps its accessible name, "Conditions", in both states', async () => {
    await load();
    expect(dateRowSwitch().getAttribute('aria-label')).toBe('Conditions');
    dateRowSwitch().click();
    expect(dateRowSwitch().getAttribute('aria-label')).toBe('Conditions');
  });

  it('opens off on ?mode=terrain', async () => {
    history.replaceState(null, '', '/map/?mode=terrain');
    await load();
    expect(checked()).toEqual(['false', 'false']);
  });

  it('leaves the Today panel sun alone in both states', async () => {
    await load();
    const sun = document.getElementById('map-today-panel-toggle');
    dateRowSwitch().click();
    expect(sun.hidden).toBe(false);
    expect(sun.hasAttribute('aria-disabled')).toBe(false);
  });
});

describe('suppression, never preference', () => {
  it('holds Conditions\' own, observations and Your recordings included, and releases the rest, holds first', async () => {
    await load();
    dateRowSwitch().click();

    expect(calls).toEqual([
      ['bulletins', 'map-mode', true],
      ['weather', 'map-mode', true],
      ['problem_terrain', 'map-mode', true],
      ['community_reports', 'map-mode', true],
      ['your_season', 'map-mode', true],
      ['terrain_filter', 'map-mode', false],
      ['ski_tours', 'map-mode', false],
      ['rest_zones', 'map-mode', false],
    ]);
  });

  it('releases everything on the way back, holding nothing (SNOW-1586)', async () => {
    await load();
    dateRowSwitch().click();
    calls = [];
    dateRowSwitch().click();

    expect(calls).toEqual(ALL_HOOKS.map((name) => [name, 'map-mode', false]));
  });

  it('never holds the terrain layers', async () => {
    await load();
    dateRowSwitch().click();
    dateRowSwitch().click();
    for (const name of ['terrain_filter', 'ski_tours', 'rest_zones']) {
      expect(calls.filter(([key, , active]) => key === name && active === true)).toEqual([]);
    }
    expect(calls.some(([, what]) => what === 'show' || what === 'hide')).toBe(false);
  });

  it('calls no hook at boot, which map.js has already applied', async () => {
    history.replaceState(null, '', '/map/?mode=terrain');
    await load();

    expect(document.documentElement.dataset.mapMode).toBe('terrain');
    expect(calls).toEqual([]);
  });

  it('does nothing for a set() to the setting already in force', async () => {
    await load();
    window.pwaMapMode.set('dated');

    expect(calls).toEqual([]);
    expect(modeEvents).toEqual([]);
  });
});

describe('the URL and this device', () => {
  it('writes ?mode=terrain and keeps ?d= and the other parameters', async () => {
    await load();
    dateRowSwitch().click();

    expect(location.search).toBe('?d=2026-02-10&panel=routes&mode=terrain');
    expect(localStorage.getItem(STORAGE_KEY)).toBe('terrain');
  });

  it('drops ?mode= when Conditions goes back on, and keeps the day', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-10&mode=terrain');
    await load();
    dateRowSwitch().click();

    expect(location.search).toBe('?d=2026-02-10');
    expect(localStorage.getItem(STORAGE_KEY)).toBe('dated');
  });

  it("opens as the device last left it on a bare URL, and writes it into the URL", async () => {
    // So a link copied from the address bar reproduces it on a device
    // that has nothing stored.
    localStorage.setItem(STORAGE_KEY, 'terrain');
    history.replaceState(null, '', '/map/?d=2026-02-10');
    await load();

    expect(window.pwaMapMode.get()).toBe('terrain');
    expect(location.search).toBe('?d=2026-02-10&mode=terrain');
    expect(calls).toEqual([]);
  });

  it('leaves a Conditions-on URL as it is at boot', async () => {
    await load();

    expect(location.search).toBe('?d=2026-02-10&panel=routes');
  });

  it('stores the setting a link opened with', async () => {
    history.replaceState(null, '', '/map/?mode=terrain');
    await load();

    expect(localStorage.getItem(STORAGE_KEY)).toBe('terrain');
  });
});

describe('the layers menu\'s Conditions group', () => {
  it('opens in step with the date row', async () => {
    await load();
    expect(checked()).toEqual(['true', 'true']);
  });

  it('switches Conditions live from the menu, as the date row does', async () => {
    await load();
    menuSwitch().click();

    expect(window.pwaMapMode.get()).toBe('terrain');
    expect(checked()).toEqual(['false', 'false']);
    expect(location.search).toBe('?d=2026-02-10&panel=routes&mode=terrain');
    expect(calls).toHaveLength(ALL_HOOKS.length);
    expect(modeEvents).toEqual(['terrain']);
  });

  it('follows the date row, and the date row follows it', async () => {
    await load();
    dateRowSwitch().click();
    expect(checked()).toEqual(['false', 'false']);

    menuSwitch().click();
    expect(checked()).toEqual(['true', 'true']);
    expect(modeEvents).toEqual(['terrain', 'dated']);
  });

  it('keeps its taps from reaching the page', async () => {
    const outside = [];
    const listen = () => outside.push('click');
    document.addEventListener('click', listen);
    await load();
    menuSwitch().click();
    document.removeEventListener('click', listen);

    expect(outside).toEqual([]);
    expect(menuClicks).toEqual([]);
  });

  it('names the map\'s day on its first render', async () => {
    await load();
    expect(groupDay().textContent).toBe('Tue 10 Feb');
    expect(groupDay().hidden).toBe(false);
  });

  it('follows the day after snowdesk:date-changed', async () => {
    await load();
    document.getElementById('map-date-ribbon').textContent = 'Wed 11 Feb';
    document.dispatchEvent(new CustomEvent('snowdesk:date-changed', { detail: { date: '2026-02-11' } }));

    expect(groupDay().textContent).toBe('Wed 11 Feb');
  });

  it('names no day while the date row has none', async () => {
    document.getElementById('map-date-ribbon').hidden = true;
    await load();
    expect(groupDay().hidden).toBe(true);
  });

  it('leaves the ticks to the layers picker, and disables none in either state', async () => {
    await load();
    for (const _ of [0, 1]) {
      menuSwitch().click();
      for (const button of document.querySelectorAll('#basemap-menu ul ul button')) {
        expect(button.hasAttribute('aria-disabled')).toBe(false);
        expect(button.hasAttribute('aria-checked')).toBe(false);
      }
    }
    document.querySelector('[data-overlay-key="weather"]').click();
    expect(menuClicks).toEqual(['Weather']);
  });
});

describe('the date', () => {
  it('opens the calendar as ever, with nothing in front of it', async () => {
    await load();
    document.getElementById('map-calendar-toggle').click();

    expect(calendarOpens).toBe(1);
    expect(window.pwaMapMode.get()).toBe('dated');
  });

  it('adds no capture-phase click handler of its own', async () => {
    await load();
    const capture = added.filter(([type, , opts]) => type === 'click' && opts === true);
    expect(capture).toEqual([]);
  });
});

describe('toConditionsToday (SNOW-1422)', () => {
  /** Record the day requests a call makes. */
  const recordScrubs = () => {
    const scrubs = [];
    const listen = (e) => scrubs.push(e.detail);
    document.addEventListener('snowdesk:scrub-to', listen);
    return { scrubs, stop: () => document.removeEventListener('snowdesk:scrub-to', listen) };
  };

  it('switches Conditions on, on today, not the day the reader left', async () => {
    await load();
    dateRowSwitch().click();
    const { scrubs, stop } = recordScrubs();
    window.pwaMapMode.toConditionsToday();
    stop();

    expect(window.pwaMapMode.get()).toBe('dated');
    expect(checked()).toEqual(['true', 'true']);
    expect(modeEvents).toEqual(['terrain', 'dated']);
    expect(new URLSearchParams(location.search).has('mode')).toBe(false);
    // Today, not the 10th the reader left.
    expect(scrubs).toEqual([{ date: '2026-02-12', source: 'today' }]);
    expect(document.documentElement.dataset.mapMode).toBe('dated');
  });

  it('asks for no day change when the map is already on today', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-12');
    await load();
    dateRowSwitch().click();
    const { scrubs, stop } = recordScrubs();
    window.pwaMapMode.toConditionsToday();
    stop();

    expect(window.pwaMapMode.get()).toBe('dated');
    expect(scrubs).toEqual([]);
  });

  it('moves to today with Conditions on too, with no mode event', async () => {
    await load();
    const { scrubs, stop } = recordScrubs();
    window.pwaMapMode.toConditionsToday();
    stop();

    expect(modeEvents).toEqual([]);
    expect(scrubs).toEqual([{ date: '2026-02-12', source: 'today' }]);
  });
});

describe("where the phone's bar by subject is drawn (SNOW-1754)", () => {
  /** Stub phone_tabs_core.js's two questions; returns a way to turn the phone. */
  const stubGate = (inGate) => {
    const heard = [];
    window.pwaPhoneTabsCore = { inGate: () => inGate, onGateChange: (fn) => heard.push(fn) };
    return (now) => heard.forEach((fn) => fn(now));
  };

  it('boots with Conditions on over a stored terrain, and forgets it', async () => {
    localStorage.setItem(STORAGE_KEY, 'terrain');
    stubGate(true);
    await load();
    expect(window.pwaMapMode.get()).toBe('dated');
    expect(localStorage.getItem(STORAGE_KEY)).toBe('dated');
    expect(location.search).toBe('?d=2026-02-10&panel=routes');
    // map.js read the same answer at boot, so there is nothing to release.
    expect(calls).toEqual([]);
  });

  it('boots with Conditions on over a linked ?mode=terrain, and cleans the link', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-10&mode=terrain&panel=routes');
    stubGate(true);
    await load();
    expect(window.pwaMapMode.get()).toBe('dated');
    expect(localStorage.getItem(STORAGE_KEY)).toBe('dated');
    expect(location.search).toBe('?d=2026-02-10&panel=routes');
  });

  it('releases every held layer when the bar appears after a terrain boot', async () => {
    history.replaceState(null, '', '/map/?d=2026-02-10&mode=terrain');
    const turn = stubGate(false);
    await load();
    expect(window.pwaMapMode.get()).toBe('terrain');
    calls = [];
    turn(true);
    expect(window.pwaMapMode.get()).toBe('dated');
    expect(calls.map(([name]) => name).sort()).toEqual([...ALL_HOOKS].sort());
    expect(calls.every(([, , active]) => active === false)).toBe(true);
    expect(localStorage.getItem(STORAGE_KEY)).toBe('dated');
    expect(location.search).toBe('?d=2026-02-10');
  });

  it('changes nothing as the bar goes, or outside the gate', async () => {
    localStorage.setItem(STORAGE_KEY, 'terrain');
    const turn = stubGate(false);
    await load();
    turn(false);
    expect(window.pwaMapMode.get()).toBe('terrain');
    expect(location.search).toContain('mode=terrain');
  });
});
