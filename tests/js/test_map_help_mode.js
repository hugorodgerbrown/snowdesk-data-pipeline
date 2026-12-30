/*
 * tests/js/test_map_help_mode.js — Vitest unit tests for
 * static/js/map_help_mode.js (SNOW-1119).
 *
 * Help mode is the "?" roundel's job now: it names every control on the
 * map, turns a tap on a control into a card saying what it does, and
 * numbers the parts of a sheet opened while it is on. These cases pin the
 * behaviour a reader depends on — that a control tapped in help mode does
 * NOT act, that "Open" leaves help mode and then does act, that a tap on
 * the map still goes through, and that a guide follows its sheet.
 * SNOW-1471 added data-also (a tap on a day arrow opens the Day shown
 * card) and keeps a name from being placed off the screen. SNOW-1525
 * added the installed app's tabs (named there, explained on a tap, never
 * pressed) and moved the region key's second row onto the "…" menu.
 *
 * Positions are re-read every animation frame; fake timers drive the
 * frames. jsdom has no layout, so the geometry is not asserted — what is
 * drawn, and for what, is.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * @param {{sheetOpen?: boolean, app?: boolean}} [opts] Open the region
 *   sheet; draw the tab bar, as only the installed app on a phone does.
 */
function buildFixture({ sheetOpen = false, app = false } = {}) {
  document.body.innerHTML = `
    <div id="map">
      <button id="basemap-toggle" type="button">Layers</button>
      <button id="route-add-btn" data-saved-choice="routes" type="button" hidden>Routes</button>
      <button id="map-day-prev" type="button">‹</button>
      <button id="map-calendar-toggle" type="button">Today</button>
      <div id="map-canvas"></div>
    </div>
    <button id="map-help-toggle" type="button">?</button>
    <div data-app-tabbar style="${app ? '' : 'display: none'}">
      <button id="app-tab-saved" class="app-tab" data-app-tab="saved" type="button"
              style="${app ? '' : 'display: none'}">Saved</button>
      <button id="app-tab-help" class="app-tab" data-app-tab="help" type="button"
              style="${app ? '' : 'display: none'}">Help</button>
    </div>
    <div id="region-sheet" data-detents="peek,half,full" data-detent="peek" ${sheetOpen ? '' : 'hidden'}>
      <div data-sheet-handle></div>
      <span data-region-sheet-slot="rating">2</span>
      <button id="region-sheet-actions" type="button" aria-label="Region actions">…</button>
      <p data-testid="region-sheet-breadcrumb">Switzerland › Valais</p>
    </div>
    <div id="route-rail" hidden>
      <p data-route-rail-meta>12 km · 900 m</p>
    </div>
    <div id="map-help-mode" hidden data-help-url="/help/">
      <div id="map-help-mode-bar">
        <button id="map-help-mode-tour" type="button">Walkthrough</button>
        <button id="map-help-mode-done" type="button">Done</button>
      </div>
      <div id="map-help-mode-labels"></div>
      <div id="map-help-mode-ring" hidden></div>
      <div id="map-help-mode-card" hidden tabindex="-1">
        <button id="map-help-mode-card-close" type="button">×</button>
        <h3 id="map-help-mode-card-title"></h3>
        <p id="map-help-mode-card-body"></p>
        <a id="map-help-mode-card-more" href="/help/">More in Help</a>
        <button id="map-help-mode-card-open" type="button"></button>
      </div>
      <div id="map-help-mode-badges"></div>
      <div id="map-help-mode-guide" hidden tabindex="-1">
        <button id="map-help-mode-guide-close" type="button">×</button>
        <p id="map-help-mode-guide-eyebrow"></p>
        <ol id="map-help-mode-guide-key"></ol>
        <a id="map-help-mode-guide-more" href="/help/"></a>
        <button id="map-help-mode-guide-done" type="button">Got it</button>
      </div>
    </div>
    <ul id="map-help-controls" hidden>
      <li data-control="#basemap-toggle" data-label="Layers" data-topic="help-topic-layers" data-open="Open layers">
        Pick the base map.
      </li>
      <li data-control="#route-add-btn" data-label="Routes" data-topic="help-topic-routes" data-open="Open routes">
        Upload a GPX track.
      </li>
      <li data-control="#map-calendar-toggle" data-also="#map-day-prev" data-label="Day shown"
          data-topic="help-topic-timeline" data-open="Open the calendar">
        One day at a time.
      </li>
      <li data-control="#app-tab-saved" data-label="Saved" data-topic="help-topic-favourites" data-open="Open Saved">
        Your places, routes, trips, observations and downloads.
      </li>
      <li data-control="#app-tab-help" data-label="Help" data-topic="help-topic-map" data-open="Open Help">
        Name every control on the map.
      </li>
    </ul>
    <div id="map-help-guides" hidden>
      <div data-sheet-guide="region" data-sheet="#region-sheet" data-eyebrow="Region sheet"
           data-topic="help-topic-bulletins" data-more="Reading a bulletin">
        <ol>
          <li data-anchor="[data-region-sheet-slot='rating']"><b>Danger level</b> for the region</li>
          <li data-anchor="#region-sheet-actions"><b>Save, Download or Share</b> it, in the “…” menu</li>
          <li data-anchor="[data-testid='region-sheet-breadcrumb']"><b>Where it sits</b></li>
          <li data-anchor="[data-testid='panel-title']"><b>Each problem</b></li>
        </ol>
      </div>
      <div data-sheet-guide="route" data-sheet="#route-rail" data-eyebrow="Route"
           data-topic="help-topic-routes" data-more="More about routes">
        <ol><li data-anchor="[data-route-rail-meta]"><b>Length and climb</b></li></ol>
      </div>
    </div>
  `;
}

async function loadModules() {
  vi.resetModules();
  delete window.pwaMapOverlays;
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/map_help_mode.js');
}

const $ = (id) => document.getElementById(id);
const helpModeOn = () => document.documentElement.hasAttribute('data-map-help-mode');
const frame = () => vi.advanceTimersByTime(32);
const labels = () => Array.from($('map-help-mode-labels').children).filter((n) => !n.hidden);

let layersPressed;
// Each case re-imports the module against a fresh page; the listeners an
// earlier import put on `document` and `window` would otherwise answer first.
let added = [];
const realAdd = {
  document: document.addEventListener.bind(document),
  window: window.addEventListener.bind(window),
};

beforeEach(async () => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'requestAnimationFrame', 'cancelAnimationFrame'] });
  document.documentElement.removeAttribute('data-map-help-mode');
});

afterEach(() => {
  // Leave help mode so this case's frame loop and listeners go quiet.
  $('map-help-mode-done')?.click();
  added.forEach(([target, args]) => target.removeEventListener(...args));
  added = [];
  vi.useRealTimers();
});

async function setUp(opts) {
  buildFixture(opts);
  document.addEventListener = (...args) => {
    added.push([document, args]);
    realAdd.document(...args);
  };
  window.addEventListener = (...args) => {
    added.push([window, args]);
    realAdd.window(...args);
  };
  await loadModules();
  document.addEventListener = realAdd.document;
  window.addEventListener = realAdd.window;
  layersPressed = vi.fn();
  $('basemap-toggle').addEventListener('click', layersPressed);
}

describe('the "?" roundel', () => {
  it('turns help mode on, and not the tour', async () => {
    await setUp();
    const tour = vi.fn();
    document.addEventListener('snowdesk:map-help-requested', tour);

    $('map-help-toggle').click();

    expect(helpModeOn()).toBe(true);
    expect($('map-help-mode').hidden).toBe(false);
    expect($('map-help-toggle').getAttribute('aria-pressed')).toBe('true');
    expect(tour).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:map-help-requested', tour);
  });

  it('is not started with the phone\'s bar by subject (SNOW-1756)', async () => {
    await setUp();
    window.pwaPhoneTabsCore = { inGate: () => true, onPhone: () => true };
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-requested'));
    expect(helpModeOn()).toBe(false);
    delete window.pwaPhoneTabsCore;
  });

  it('sets aria-pressed only, never aria-expanded, which would invert it (SNOW-1516)', async () => {
    await setUp();
    $('map-help-toggle').click();
    expect($('map-help-toggle').getAttribute('aria-pressed')).toBe('true');
    expect($('map-help-toggle').getAttribute('aria-expanded')).not.toBe('true');

    $('map-help-toggle').click();
    expect($('map-help-toggle').getAttribute('aria-pressed')).toBe('false');
    expect($('map-help-toggle').getAttribute('aria-expanded')).not.toBe('true');
  });

  it('turns it off again', async () => {
    await setUp();
    $('map-help-toggle').click();

    $('map-help-toggle').click();

    expect(helpModeOn()).toBe(false);
    expect($('map-help-mode').hidden).toBe(true);
  });

  it('says when it has ended, once', async () => {
    await setUp();
    const ended = vi.fn();
    document.addEventListener('snowdesk:map-help-mode-ended', ended);

    $('map-help-toggle').click();
    expect(ended).not.toHaveBeenCalled();
    $('map-help-toggle').click();
    $('map-help-toggle').click();
    $('map-help-toggle').click();

    expect(ended).toHaveBeenCalledTimes(2);
    document.removeEventListener('snowdesk:map-help-mode-ended', ended);
  });

  it('asks for the "?" menu instead when the page has one (SNOW-1230)', async () => {
    await setUp();
    const menu = document.createElement('div');
    menu.id = 'map-help-menu';
    menu.hidden = true;
    document.body.appendChild(menu);
    const requested = vi.fn();
    document.addEventListener('snowdesk:map-help-menu-requested', requested);

    $('map-help-toggle').click();

    expect(requested).toHaveBeenCalledTimes(1);
    expect(helpModeOn()).toBe(false);
    document.removeEventListener('snowdesk:map-help-menu-requested', requested);
  });

  it('starts when the menu asks for it (SNOW-1230)', async () => {
    await setUp();

    document.dispatchEvent(new CustomEvent('snowdesk:map-help-mode-requested'));

    expect(helpModeOn()).toBe(true);
  });
});

describe('the controls', () => {
  it('names each control on screen, and none that is hidden', async () => {
    await setUp();
    $('map-help-toggle').click();
    frame();

    expect(labels().map((n) => n.textContent)).toEqual(['Layers', 'Day shown']);
  });

  it('a tap on a data-also element opens its control\'s card, and gets no name (SNOW-1471)', async () => {
    await setUp();
    const stepped = vi.fn();
    $('map-day-prev').addEventListener('click', stepped);
    $('map-help-toggle').click();
    frame();

    $('map-day-prev').click();

    expect(stepped).not.toHaveBeenCalled();
    expect($('map-help-mode-card-title').textContent).toBe('Day shown');
    expect(labels().filter((n) => n.textContent === 'Day shown')).toHaveLength(1);
  });

  it('never places a name off the top of the screen (SNOW-1471)', async () => {
    await setUp();
    // jsdom has no layout: a control in the top right corner whose left
    // side is taken by its neighbour, so the old first free place was
    // above it, off the screen. Names are 0×0 here.
    const rect = (left, top, width, height) => () => ({
      left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
    });
    $('basemap-toggle').getBoundingClientRect = rect(900, 2, 30, 20);
    $('map-calendar-toggle').getBoundingClientRect = rect(860, 0, 36, 30);
    $('map-help-toggle').click();
    frame();

    const layers = labels().find((n) => n.textContent === 'Layers');
    expect(layers.style.top).toBe('30px');
  });

  it('draws no name for a control with no free place, but its card still opens (SNOW-1471)', async () => {
    await setUp();
    // Hemmed in on every side by its neighbour and the screen's top edge.
    const rect = (left, top, width, height) => () => ({
      left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
    });
    $('basemap-toggle').getBoundingClientRect = rect(900, 2, 30, 20);
    $('map-calendar-toggle').getBoundingClientRect = rect(800, 0, 200, 80);
    $('map-help-toggle').click();
    frame();

    expect(labels().map((n) => n.textContent)).not.toContain('Layers');
    $('basemap-toggle').click();
    expect($('map-help-mode-card-title').textContent).toBe('Layers');
  });

  it('moves the bar down clear of a control under it (SNOW-1471)', async () => {
    await setUp();
    const rect = (left, top, width, height) => () => ({
      left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
    });
    // jsdom's window is 1024 wide; the bar (0 wide here) sits at 512.
    $('basemap-toggle').getBoundingClientRect = rect(480, 60, 40, 40);
    $('map-help-toggle').click();
    frame();

    expect($('map-help-mode-bar').style.top).toBe('108px');
  });

  it('clears a control further down that the bar moves onto (SNOW-1471)', async () => {
    await setUp();
    const rect = (left, top, width, height) => () => ({
      left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
    });
    // Listed first but lower: the bar moves below the date control (108),
    // which lands it on Layers; it must go on below that too.
    $('map-calendar-toggle').getBoundingClientRect = rect(480, 60, 40, 40);
    $('basemap-toggle').getBoundingClientRect = rect(480, 100, 40, 40);
    $('map-help-toggle').click();
    frame();

    expect($('map-help-mode-bar').style.top).toBe('148px');
  });

  it('a tap shows what the control does instead of doing it', async () => {
    await setUp();
    $('map-help-toggle').click();

    $('basemap-toggle').click();

    expect(layersPressed).not.toHaveBeenCalled();
    expect($('map-help-mode-card').hidden).toBe(false);
    expect($('map-help-mode-card-title').textContent).toBe('Layers');
    expect($('map-help-mode-card-body').textContent).toBe('Pick the base map.');
    expect($('map-help-mode-card-more').getAttribute('href')).toBe('/help/#help-topic-layers');
    expect($('map-help-mode-card-open').textContent).toBe('Open layers');
  });

  it('a tap on a control\'s name does the same', async () => {
    await setUp();
    $('map-help-toggle').click();
    frame();

    labels()[0].click();

    expect(layersPressed).not.toHaveBeenCalled();
    expect($('map-help-mode-card-title').textContent).toBe('Layers');
  });

  it('"Open" leaves help mode and presses the control after all', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('basemap-toggle').click();

    $('map-help-mode-card-open').click();

    expect(helpModeOn()).toBe(false);
    expect(layersPressed).toHaveBeenCalledTimes(1);
  });

  it('a tap on the map itself goes through', async () => {
    await setUp();
    const mapTapped = vi.fn();
    $('map-canvas').addEventListener('click', mapTapped);
    $('map-help-toggle').click();

    $('map-canvas').click();

    expect(mapTapped).toHaveBeenCalledTimes(1);
    expect(helpModeOn()).toBe(true);
  });

  it('controls act as usual once help mode is off', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('map-help-mode-done').click();

    $('basemap-toggle').click();

    expect(layersPressed).toHaveBeenCalledTimes(1);
  });
});

describe('the bar', () => {
  it('"Walkthrough" leaves help mode and asks for the tour', async () => {
    await setUp();
    const tour = vi.fn();
    document.addEventListener('snowdesk:map-help-requested', tour);
    $('map-help-toggle').click();

    $('map-help-mode-tour').click();

    expect(helpModeOn()).toBe(false);
    expect(tour).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:map-help-requested', tour);
  });

  it('Escape closes the card first, then help mode', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('basemap-toggle').click();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect($('map-help-mode-card').hidden).toBe(true);
    expect(helpModeOn()).toBe(true);

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(helpModeOn()).toBe(false);
  });
});

describe('a sheet opened in help mode', () => {
  it('is keyed in a guide, with a badge for each part', async () => {
    await setUp();
    $('map-help-toggle').click();
    frame();

    $('region-sheet').hidden = false;
    frame();

    expect($('map-help-mode-guide').hidden).toBe(false);
    expect($('map-help-mode-guide-eyebrow').textContent).toBe('Region sheet');
    const rows = Array.from($('map-help-mode-guide-key').children);
    expect(rows.map((r) => r.textContent)).toEqual([
      '1Danger level for the region',
      '2Save, Download or Share it, in the “…” menu',
      '3Where it sits',
      '4Each problem',
    ]);
    expect($('map-help-mode-guide-more').getAttribute('href')).toBe('/help/#help-topic-bulletins');
    expect($('map-help-mode-guide-more').textContent).toBe('Reading a bulletin');
    expect($('map-help-mode-badges').children).toHaveLength(4);
    // The bar steps aside for the guide; the names go too.
    expect($('map-help-mode-bar').hidden).toBe(true);
    expect($('map-help-mode-labels').hidden).toBe(true);
  });

  it('sets the key beside a sheet docked on the left, and in its place on a phone', async () => {
    await setUp();
    const sheet = $('region-sheet');
    const width = window.innerWidth;
    const rect = (right) => () => ({
      top: 80, left: 12, right, bottom: 700, width: right - 12, height: 620,
      x: 12, y: 80, toJSON: () => ({}),
    });
    $('map-help-mode-guide').getBoundingClientRect = () => ({
      top: 0, left: 0, right: 300, bottom: 200, width: 300, height: 200,
      x: 0, y: 0, toJSON: () => ({}),
    });
    Object.defineProperty(window, 'innerWidth', { value: 1280, configurable: true });
    try {
      sheet.getBoundingClientRect = rect(412);
      $('map-help-toggle').click();
      sheet.hidden = false;
      frame();
      expect($('map-help-mode-guide').style.left).toBe('424px');

      // A phone: the sheet spans the screen, so there is no room beside it.
      sheet.getBoundingClientRect = rect(1268);
      frame();
      expect($('map-help-mode-guide').style.left).toBe('');
    } finally {
      Object.defineProperty(window, 'innerWidth', { value: width, configurable: true });
    }
  });

  it('is raised off its peek, so the parts are in view', async () => {
    await setUp();
    const sheet = $('region-sheet');
    sheet.querySelector('[data-sheet-handle]').addEventListener('click', () => {
      sheet.dataset.detent = 'half';
    });
    $('map-help-toggle').click();

    sheet.hidden = false;
    frame();

    expect(sheet.dataset.detent).toBe('half');
  });

  it('"Got it" puts the guide away until the sheet closes', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('region-sheet').hidden = false;
    frame();

    $('map-help-mode-guide-done').click();
    frame();
    expect($('map-help-mode-guide').hidden).toBe(true);
    expect($('map-help-mode-bar').hidden).toBe(false);

    $('region-sheet').hidden = true;
    frame();
    $('region-sheet').hidden = false;
    frame();
    expect($('map-help-mode-guide').hidden).toBe(false);
  });

  it('goes with its sheet', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('region-sheet').hidden = false;
    frame();

    $('region-sheet').hidden = true;
    frame();

    expect($('map-help-mode-guide').hidden).toBe(true);
    expect($('map-help-mode-badges').children).toHaveLength(0);
  });

  it('a sheet already open when help mode starts is guided at once', async () => {
    await setUp({ sheetOpen: true });

    $('map-help-toggle').click();
    frame();

    expect($('map-help-mode-guide').hidden).toBe(false);
  });

  it('a sheet already open is kept when help mode starts; other overlays close', async () => {
    await setUp({ sheetOpen: true });
    const sheetClose = vi.fn();
    const layersClose = vi.fn();
    window.pwaMapOverlays.register('region-sheet', { isOpen: () => true, close: sheetClose });
    window.pwaMapOverlays.register('basemap-menu', { isOpen: () => true, close: layersClose });

    $('map-help-toggle').click();

    expect(sheetClose).not.toHaveBeenCalled();
    expect(layersClose).toHaveBeenCalledTimes(1);
  });

  it('Escape steps back through help mode and never reaches the sheet', async () => {
    await setUp();
    const sheetEscape = vi.fn();
    document.addEventListener('keydown', sheetEscape);
    $('map-help-toggle').click();
    $('region-sheet').hidden = false;
    frame();
    $('basemap-toggle').click();

    const esc = () => document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    esc();
    expect($('map-help-mode-card').hidden).toBe(true);
    expect($('map-help-mode-guide').hidden).toBe(false);
    esc();
    expect($('map-help-mode-guide').hidden).toBe(true);
    expect(helpModeOn()).toBe(true);
    esc();
    expect(helpModeOn()).toBe(false);

    expect(sheetEscape).not.toHaveBeenCalled();
    document.removeEventListener('keydown', sheetEscape);
  });

  it('a guide put away stays away while another sheet opens and closes beside it', async () => {
    await setUp();
    $('map-help-toggle').click();
    $('route-rail').hidden = false;
    frame();
    expect($('map-help-mode-guide-eyebrow').textContent).toBe('Route');
    $('map-help-mode-guide-done').click();

    $('region-sheet').hidden = false;
    frame();
    expect($('map-help-mode-guide-eyebrow').textContent).toBe('Region sheet');
    $('region-sheet').hidden = true;
    frame();

    expect($('map-help-mode-guide').hidden).toBe(true);
  });

  it('a sheet opened outside help mode gets no guide', async () => {
    await setUp();

    $('region-sheet').hidden = false;
    frame();

    expect($('map-help-mode-guide').hidden).toBe(true);
  });
});

describe('the region key\'s "…" row (SNOW-1525)', () => {
  it('numbers the "…" menu, where Save, Download and Share are', async () => {
    await setUp();
    const rect = (left, top, width, height) => () => ({
      left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
    });
    $('region-sheet').getBoundingClientRect = rect(12, 400, 360, 360);
    $('region-sheet-actions').getBoundingClientRect = rect(300, 420, 40, 40);
    $('map-help-toggle').click();

    $('region-sheet').hidden = false;
    frame();

    const badge = $('map-help-mode-badges').children[1];
    expect(badge.textContent).toBe('2');
    expect(badge.hidden).toBe(false);
    // A button wears its number on its top-left corner.
    expect(badge.style.left).toBe('290px');
    expect(badge.style.top).toBe('410px');
  });
});

describe('the tab bar (SNOW-1525)', () => {
  it('gets no names off the installed app, where it is not drawn', async () => {
    await setUp();
    $('map-help-toggle').click();
    frame();

    expect(labels().map((n) => n.textContent)).not.toContain('Saved');
    expect(labels().map((n) => n.textContent)).not.toContain('Help');
  });

  it('names each tab in the installed app', async () => {
    await setUp({ app: true });
    $('map-help-toggle').click();
    frame();

    expect(labels().map((n) => n.textContent)).toEqual(['Layers', 'Day shown', 'Saved', 'Help']);
  });

  it('a tap on a tab explains it instead of opening it', async () => {
    await setUp({ app: true });
    const opened = vi.fn();
    $('app-tab-saved').addEventListener('click', opened);
    $('map-help-toggle').click();
    frame();

    $('app-tab-saved').click();

    expect(opened).not.toHaveBeenCalled();
    expect(helpModeOn()).toBe(true);
    expect($('map-help-mode-card').hidden).toBe(false);
    expect($('map-help-mode-card-title').textContent).toBe('Saved');
    expect($('map-help-mode-card-body').textContent).toBe(
      'Your places, routes, trips, observations and downloads.',
    );
    expect($('map-help-mode-card-open').textContent).toBe('Open Saved');
  });

  it('"Open Saved" leaves help mode and presses the tab after all', async () => {
    await setUp({ app: true });
    const opened = vi.fn();
    $('app-tab-saved').addEventListener('click', opened);
    $('map-help-toggle').click();
    frame();
    $('app-tab-saved').click();

    $('map-help-mode-card-open').click();

    expect(helpModeOn()).toBe(false);
    expect(opened).toHaveBeenCalledTimes(1);
  });
});
