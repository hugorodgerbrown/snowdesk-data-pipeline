/*
 * tests/js/test_map_help.js — Vitest unit tests for static/js/map_help.js
 * (SNOW-457, SNOW-496).
 *
 * Ports the behaviour/persistence/keyboard subset of
 * tests/e2e/test_map_help.py's 9 cases onto the Vitest + jsdom harness.
 * None of the retired Playwright assertions actually checked pixel
 * positioning (ring/tooltip placement is computed internally via
 * `getBoundingClientRect`, but never asserted on) — jsdom returns a
 * zero-rect from `getBoundingClientRect` regardless, so `render()`'s
 * internal `positionRing`/`positionTooltip` calls run without error and
 * produce zeroed inline styles that this file doesn't assert against.
 * `Element.prototype.scrollIntoView` (called on every step render) is
 * stubbed globally in tests/js/setup.js.
 *
 * map_help.js's own dismiss ("×" close button) is handled by
 * overlays.js's shared delegated handler (SNOW-486), so both modules load
 * here, matching production order. Both are dynamically re-imported per
 * test (`vi.resetModules()` + `await import(...)`) so each test gets a
 * fresh IIFE run against its own fixture/localStorage state.
 *
 * The generic cases walk a list of plain steps in the walkthrough's place,
 * to hold the sequencing and keyboard behaviour on their own.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// Plain steps: a step without a [data-help-body] uses its own text, and steps
// without chapters show the "Step n of m" line instead of the progress bar.
//
// The DOM fixture below deliberately omits two targets, for the filter that
// drops a step whose target is not on screen — 9 of the 11 stay active.
const STEP_DEFS = [
  { target: '#region-readout', title: 'Status ribbon', body: 'Names the region selected and its danger for the day.' },
  { target: '#search-toggle', title: 'Find a region or resort', body: 'Search regions and resorts by name.' },
  { target: '#basemap-toggle', title: 'Basemap and layers', body: 'Switch base maps and toggle country outlines, region overlays and resorts.' },
  { target: '#locate-toggle', title: 'Locate me', body: 'Centre the map on your current position.' },
  { target: '#map-download-control', title: 'Download region', body: "Download the selected region's basemap for offline access." },
  { target: '#absent-a', title: 'Absent A', body: 'Pin a spot to your favourites for quick access later.' },
  { target: '#absent-b', title: 'Absent B', body: 'Share a quick field observation with other visitors.' },
  { target: '#map-help-toggle', title: 'Map help', body: 'Reopen this tour whenever you need it.' },
  { target: '#season-scrubber', title: 'Timeline scrubber', body: 'Step through the days.' },
  { target: '#map-legend-toggle', title: 'Map information', body: 'View attribution and EAWS danger level key.' },
  { target: '#map-date-ribbon', title: 'Map display date', body: 'The date currently shown on the map.' },
];
// Held out of the DOM fixture purely to exercise the absent-target filter.
const ABSENT_TARGETS = new Set(['#absent-a', '#absent-b']);
const ACTIVE_STEP_COUNT = STEP_DEFS.filter((s) => !ABSENT_TARGETS.has(s.target)).length;

// buildFixture renders #map-help-toggle itself: a placeholder for it too
// would put a duplicate id in the document.
const SELF_RENDERED_TARGETS = new Set(['#map-help-toggle']);

function stepsMarkup() {
  return STEP_DEFS.map(
    (s) => `<li data-help-target="${s.target}" data-help-title="${s.title}">${s.body}</li>`,
  ).join('\n');
}

function targetsMarkup() {
  return STEP_DEFS.filter(
    (s) => !ABSENT_TARGETS.has(s.target) && !SELF_RENDERED_TARGETS.has(s.target),
  )
    .map((s) => `<div id="${s.target.slice(1)}"></div>`)
    .join('\n');
}

/**
 * Build the #map-help-overlay fixture (mirroring
 * apps/map/templates/public/partials/_map_embed.html) plus its step targets.
 */
function buildFixture() {
  document.body.innerHTML = `
    ${targetsMarkup()}
    <ul id="map-help-steps-phone" hidden>${stepsMarkup()}</ul>
    <button id="map-help-toggle" type="button">?</button>
    <div id="map-help-overlay" hidden role="dialog" data-overlay>
      <div id="map-help-ring" aria-hidden="true"></div>
      <div id="map-help-tooltip" class="map-help-tooltip" tabindex="-1">
        <button type="button" id="map-help-close" data-action="dismiss" aria-label="Close">×</button>
        <p id="map-help-step-count" aria-live="polite"></p>
        <span id="map-help-step-template" hidden>Step {n} of {total}</span>
        <h3 id="map-help-tooltip-title"></h3>
        <p id="map-help-tooltip-body"></p>
        <div class="map-help-tooltip-actions">
          <button type="button" id="map-help-back">Back</button>
          <button type="button" id="map-help-next" data-label-next="Next" data-label-done="Done">Next</button>
        </div>
      </div>
    </div>
  `;
}

async function loadModules() {
  vi.resetModules();
  await import('../../static/js/overlays.js');
  await import('../../static/js/map_help.js');
}

function overlayHidden() {
  return document.getElementById('map-help-overlay').hasAttribute('hidden');
}

function stepCountText() {
  return document.getElementById('map-help-step-count').textContent;
}

function currentStepAndTotal() {
  const match = /(\d+)\D+(\d+)/.exec(stepCountText());
  if (!match) throw new Error(`unexpected step-count text: ${stepCountText()}`);
  return [Number(match[1]), Number(match[2])];
}

function tooltipTitle() {
  return document.getElementById('map-help-tooltip-title').textContent;
}

const openTour = () => window.pwaMapHelp.open('menu');

beforeEach(() => {
  try {
    localStorage.clear();
  } catch (_e) {
    // Ignore.
  }
});

describe('opening the walkthrough', () => {
  it('stays shut until it is asked for', async () => {
    buildFixture();
    await loadModules();
    expect(overlayHidden()).toBe(true);
    document.getElementById('map-help-toggle').click();
    expect(overlayHidden()).toBe(true);
  });

  it('opens on step 1, and there again after it was closed further on', async () => {
    buildFixture();
    await loadModules();
    openTour();
    expect(overlayHidden()).toBe(false);
    expect(currentStepAndTotal()[0]).toBe(1);
    expect(tooltipTitle()).toBe('Status ribbon');
    document.getElementById('map-help-next').click();
    document.getElementById('map-help-close').click();
    openTour();
    expect(currentStepAndTotal()[0]).toBe(1);
  });

  it('opens on the snowdesk:map-help-requested event too', async () => {
    buildFixture();
    await loadModules();
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-requested'));
    expect(overlayHidden()).toBe(false);
    expect(currentStepAndTotal()[0]).toBe(1);
  });
});

describe('Next / Back', () => {
  it('Next advances to a different step; Back returns to the first', async () => {
    buildFixture();
    await loadModules();
    openTour();
    const firstTitle = tooltipTitle();

    document.getElementById('map-help-next').click();
    const secondTitle = tooltipTitle();
    expect(secondTitle).not.toBe(firstTitle);
    expect(overlayHidden()).toBe(false);

    document.getElementById('map-help-back').click();
    expect(tooltipTitle()).toBe(firstTitle);
  });
});

describe('close', () => {
  it('hides the overlay on the ×', async () => {
    buildFixture();
    await loadModules();
    openTour();
    document.getElementById('map-help-close').click();
    expect(overlayHidden()).toBe(true);
  });

  it('hides the overlay on Escape', async () => {
    buildFixture();
    await loadModules();
    openTour();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(overlayHidden()).toBe(true);
  });
});

describe('steps whose target is missing from the DOM', () => {
  it('skips targets absent from the DOM, walking exactly the present ones', async () => {
    buildFixture();
    await loadModules();
    openTour();
    const [, total] = currentStepAndTotal();
    expect(total).toBe(ACTIVE_STEP_COUNT);

    const titles = [];
    for (let i = 0; i < total; i++) {
      titles.push(tooltipTitle());
      document.getElementById('map-help-next').click();
    }

    expect(titles).not.toContain('Absent A');
    expect(titles).not.toContain('Absent B');
    expect(overlayHidden()).toBe(true);
  });
});

describe('the ring follows its target\'s shape (18 Nov 2026)', () => {
  /**
   * Give the first step's target a box and corners, then open the tour.
   *
   * @param {{width: number, height: number}} box
   * @param {string} radius The target's CSS border-radius.
   * @returns {Promise<string>} The ring's border-radius.
   */
  async function ringFor(box, radius) {
    buildFixture();
    const target = document.getElementById('region-readout');
    target.style.borderRadius = radius;
    target.getBoundingClientRect = () => ({
      top: 100, left: 20, width: box.width, height: box.height,
      right: 20 + box.width, bottom: 100 + box.height, x: 20, y: 100,
      toJSON: () => ({}),
    });
    await loadModules();
    openTour();
    return document.getElementById('map-help-ring').style.borderRadius;
  }

  it('a tall panel keeps its own corners, not an oval', async () => {
    // The region sheet: 14px corners on a box far taller than it is wide,
    // which the ratio rule it replaced drew as a 999px oval.
    expect(await ringFor({ width: 380, height: 800 }, '14px')).toBe('18px');
  });

  it('a roundel is ringed round', async () => {
    expect(await ringFor({ width: 40, height: 40 }, '999px')).toBe('999px');
  });

  it('a pill is ringed as a pill', async () => {
    expect(await ringFor({ width: 300, height: 44 }, '22px')).toBe('999px');
  });

  it('a square-cornered target gets a small radius', async () => {
    expect(await ringFor({ width: 200, height: 60 }, '0px')).toBe('8px');
  });

  it('a control made of three parts gets one ring round all of them', async () => {
    // The date and its arrows (Hugo, 30 Dec 2026): a pill cut in three,
    // whose first part alone is round at its left.
    buildFixture();
    const parts = [
      { id: 'part-day', left: 60, width: 130, radius: '0px' },
      { id: 'part-prev', left: 26, width: 34, radius: '999px' },
      { id: 'part-next', left: 190, width: 34, radius: '0px' },
    ];
    parts.forEach(({ id, left, width, radius }) => {
      const el = document.createElement('button');
      el.id = id;
      el.style.borderRadius = radius;
      el.getBoundingClientRect = () => ({
        top: 20, left, width, height: 40, right: left + width, bottom: 60, x: left, y: 20,
        toJSON: () => ({}),
      });
      document.body.appendChild(el);
    });
    document.querySelector('#map-help-steps-phone > li').dataset.helpTarget = '#part-day, #part-prev, #part-next';
    await loadModules();
    openTour();
    expect(document.querySelectorAll('.map-help-ring, #map-help-ring')).toHaveLength(1);
    const { top, left, width, height, borderRadius } = document.getElementById('map-help-ring').style;
    expect({ top, left, width, height, borderRadius }).toEqual({
      top: '16px', left: '22px', width: '206px', height: '48px', borderRadius: '999px',
    });
  });
});

// ---------------------------------------------------------------------------
// SNOW-1771: the walkthrough of the menus.
// ---------------------------------------------------------------------------

// The eight steps of #map-help-steps-phone (_map_embed.html), in its order.
const PHONE_STEPS = [
  { target: '[data-phone-tabbar][data-phone-tabbar-on-map]', title: 'Five panels' },
  { target: "#subject-avalanche-sheet [data-help-hook='switches']", title: 'Switches', action: 'show-panel' },
  { target: "#subject-avalanche-sheet [data-help-hook='panel-help']", title: 'How it works', action: 'show-panel' },
  { target: "#subject-avalanche-sheet [data-help-hook='display']", title: 'Display settings', action: 'show-panel' },
  { target: '#map-calendar-toggle, #map-day-prev, #map-day-next', title: 'The day' },
  { target: '#search-toggle', title: 'Search' },
  { target: '#basemap-toggle', title: 'Layers' },
  { target: "#map-help-toggle | [data-app-tab='help']", title: 'Help' },
];

/**
 * The map page with the phone's bar: the step list, the bar, the date row,
 * search, Layers and the Avalanche panel's empty sheet.
 *
 * @param {{ phoneSteps?: Array<{target: string, title: string, action?: string}> }} [options]
 */
function buildPhoneFixture({ phoneSteps = PHONE_STEPS } = {}) {
  buildFixture();
  document.getElementById('map-help-steps-phone').remove();
  const phone = phoneSteps.map(
    (step) => `<li data-help-target="${step.target}" data-help-title="${step.title}"${
      step.action ? ` data-help-action="${step.action}"` : ''
    }><p data-help-body>${step.title} body</p></li>`,
  ).join('');
  document.body.insertAdjacentHTML('afterbegin', `
    <nav data-phone-tabbar data-phone-tabbar-on-map></nav>
    <div id="subject-avalanche-sheet" hidden></div>
    <button id="map-calendar-toggle"></button>
    <button id="map-day-prev"></button>
    <button id="map-day-next"></button>
    <ul id="map-help-steps-phone" hidden>${phone}</ul>
  `);
}

/**
 * A stand-in for phone_tabs.js's bar: select() opens the Avalanche panel's
 * sheet as the real one does — filling it and announcing it to the overlay
 * registry — and a second select() of the open tab closes it.
 */
function fakePhoneTabs() {
  const sheet = document.getElementById('subject-avalanche-sheet');
  let open = null;
  const close = () => {
    open = null;
    sheet.hidden = true;
    sheet.replaceChildren();
  };
  const tabs = {
    select: vi.fn((tab) => {
      if (open === tab) {
        close();
        return;
      }
      window.pwaMapOverlays.opening('subject-avalanche-sheet');
      sheet.innerHTML = '<div data-help-hook="switches"></div>'
        + '<button data-help-hook="panel-help"></button>'
        + '<div data-help-hook="display"></div>';
      sheet.hidden = false;
      open = tab;
    }),
    openTab: () => open,
  };
  window.pwaMapOverlays.register('subject-avalanche-sheet', { isOpen: () => open !== null, close: close });
  window.pwaPhoneTabs = tabs;
  return tabs;
}

/**
 * Load the registry, overlays.js and map_help.js on the phone fixture.
 */
async function loadPhone() {
  vi.resetModules();
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/overlays.js');
  await import('../../static/js/map_help.js');
  return fakePhoneTabs();
}

const next = () => document.getElementById('map-help-next').click();
const back = () => document.getElementById('map-help-back').click();

describe('the phone\'s walkthrough of the menus (SNOW-1771)', () => {
  let camera;
  beforeEach(() => {
    camera = {
      flyTo: vi.fn(), easeTo: vi.fn(), jumpTo: vi.fn(), fitBounds: vi.fn(), panTo: vi.fn(),
      setCenter: vi.fn(), setZoom: vi.fn(),
    };
    window.snowdeskMap = camera;
    window.pwaTelemetry = { emit: vi.fn() };
  });

  afterEach(() => {
    delete window.pwaPhoneTabs;
    delete window.pwaTelemetry;
    delete window.snowdeskMap;
  });

  it('walks the list', async () => {
    buildPhoneFixture();
    await loadPhone();
    expect(window.pwaMapHelp.open('menu')).toBe(true);
    expect(tooltipTitle()).toBe('Five panels');
    const titles = [tooltipTitle()];
    for (let i = 1; i < PHONE_STEPS.length; i += 1) {
      next();
      titles.push(tooltipTitle());
    }
    expect(titles).toEqual(PHONE_STEPS.map((step) => step.title));
  });

  it('the help request opens it', async () => {
    buildPhoneFixture();
    await loadPhone();
    document.dispatchEvent(new CustomEvent('snowdesk:map-help-requested'));
    expect(overlayHidden()).toBe(false);
    expect(tooltipTitle()).toBe('Five panels');
  });

  it('opens Avalanche once across steps 2 to 4 and closes it on step 5', async () => {
    buildPhoneFixture();
    const tabs = await loadPhone();
    window.pwaMapHelp.open('menu');
    expect(tabs.select).not.toHaveBeenCalled();
    next();
    expect(tabs.select).toHaveBeenCalledTimes(1);
    expect(tabs.select).toHaveBeenCalledWith('avalanche');
    expect(tabs.openTab()).toBe('avalanche');
    next();
    next();
    expect(tooltipTitle()).toBe('Display settings');
    expect(tabs.select).toHaveBeenCalledTimes(1);
    next();
    expect(tooltipTitle()).toBe('The day');
    expect(tabs.select).toHaveBeenCalledTimes(2);
    expect(tabs.openTab()).toBeNull();
  });

  it('the panel opening does not end the tour', async () => {
    buildPhoneFixture();
    await loadPhone();
    window.pwaMapHelp.open('menu');
    next();
    expect(overlayHidden()).toBe(false);
    expect(tooltipTitle()).toBe('Switches');
  });

  it('closes the panel on Back from step 2', async () => {
    buildPhoneFixture();
    const tabs = await loadPhone();
    window.pwaMapHelp.open('menu');
    next();
    back();
    expect(tooltipTitle()).toBe('Five panels');
    expect(tabs.select).toHaveBeenCalledTimes(2);
    expect(tabs.openTab()).toBeNull();
  });

  it('closes the panel on the ×', async () => {
    buildPhoneFixture();
    const tabs = await loadPhone();
    window.pwaMapHelp.open('menu');
    next();
    next();
    document.getElementById('map-help-close').click();
    expect(overlayHidden()).toBe(true);
    expect(tabs.openTab()).toBeNull();
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'map.phone_guide.chosen', { choice: 'close', step: 3 },
    );
  });

  it('never moves the map', async () => {
    buildPhoneFixture();
    await loadPhone();
    window.pwaMapHelp.open('auto');
    for (let i = 0; i < PHONE_STEPS.length; i += 1) next();
    expect(overlayHidden()).toBe(true);
    Object.values(camera).forEach((fn) => expect(fn).not.toHaveBeenCalled());
  });

  it('reports what opened it and that it was finished', async () => {
    buildPhoneFixture();
    await loadPhone();
    window.pwaMapHelp.open('replay');
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'map.phone_guide.shown', { card: 'tour', trigger: 'replay' },
    );
    for (let i = 0; i < PHONE_STEPS.length; i += 1) next();
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'map.phone_guide.chosen', { choice: 'done', step: PHONE_STEPS.length },
    );
  });

  it('Escape reports a close on the step it was on', async () => {
    buildPhoneFixture();
    await loadPhone();
    window.pwaMapHelp.open('auto');
    next();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(overlayHidden()).toBe(true);
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith(
      'map.phone_guide.chosen', { choice: 'close', step: 2 },
    );
  });

  it('puts the card beside the sidebar where there is room, not over it (SNOW-1775)', async () => {
    buildPhoneFixture();
    await loadPhone();
    const rect = (left, top, width, height) => () => (
      { left, top, width, height, right: left + width, bottom: top + height });
    document.querySelector(PHONE_STEPS[0].target).getBoundingClientRect = rect(0, 60, 220, 250);
    document.getElementById('map-help-tooltip').getBoundingClientRect = rect(0, 0, 300, 100);
    window.pwaMapHelp.open('auto');
    const card = document.getElementById('map-help-tooltip');
    expect(card.dataset.side).toBe('right');
    // The phone's bar, across the foot of the screen.
    document.querySelector(PHONE_STEPS[0].target).getBoundingClientRect = rect(0, 700, window.innerWidth, 60);
    window.dispatchEvent(new Event('resize'));
    expect(card.dataset.side).toBe('top');
  });

  it('open() says false when no step could show', async () => {
    buildPhoneFixture({ phoneSteps: [{ target: '#nowhere', title: 'Gone' }] });
    await loadPhone();
    expect(window.pwaMapHelp.open('auto')).toBe(false);
    expect(overlayHidden()).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// SNOW-1771, found in a real browser: the walkthrough against the real sheet
// controller (map_sheet.js, its click-outside close included) and the real
// panel turn (panel_help.js). fakePhoneTabs() above hid what these catch.
// ---------------------------------------------------------------------------

/** The Avalanche panel's sides, as _subject_surfaces.html renders them. */
const PANEL_SIDES = `
  <div data-sheet-drag data-panel-side="front">
    <button data-action="dismiss">×</button>
    <button data-panel-turn data-help-hook="panel-help">?</button>
  </div>
  <div data-panel-side="front">
    <div data-help-hook="switches"><button role="switch">Danger</button></div>
    <div data-help-hook="display"><button>Display settings</button></div>
  </div>
  <div data-sheet-drag data-panel-side="back" hidden>
    <span role="heading" tabindex="-1">How it works</span>
    <button data-panel-turn>?</button>
  </div>
  <div data-panel-side="back" hidden><p>Words</p></div>`;

/**
 * Load the walkthrough with the real sheet controller on the Avalanche
 * panel, and a bar whose select() opens and closes it as phone_tabs.js does.
 *
 * @returns {Promise<{tabs: object, controller: object}>}
 */
async function loadPhoneWithSheet() {
  buildPhoneFixture();
  const sheet = document.getElementById('subject-avalanche-sheet');
  sheet.setAttribute('tabindex', '-1');
  sheet.setAttribute('data-overlay', '');
  sheet.setAttribute('data-sheet-card', '');
  sheet.setAttribute('data-detents', 'peek,half,full');
  sheet.setAttribute('data-detent-initial', 'half');
  vi.resetModules();
  for (const name of [
    'overlays', 'sheet_detents_core', 'map_overlay_exclusivity', 'map_sheet', 'panel_help',
    'phone_guide_core', 'map_help',
  ]) await import(`../../static/js/${name}.js`);
  const controller = window.MapSheet.attach(sheet, {});
  const tabs = {
    select: vi.fn((tab) => {
      if (controller.isOpen()) {
        window.pwaPanelHelp.turnToFront({ atOnce: true });
        controller.close();
        return;
      }
      sheet.innerHTML = PANEL_SIDES;
      controller.open();
      void tab;
    }),
    openTab: () => (controller.isOpen() ? 'avalanche' : null),
    rest: vi.fn(),
  };
  window.pwaPhoneTabs = tabs;
  return { tabs, controller };
}

const panelOpen = () => !document.getElementById('subject-avalanche-sheet').hidden;
const flush = () => new Promise((resolve) => { setTimeout(resolve, 0); });

describe('the phone\'s walkthrough with the real panel (SNOW-1771)', () => {
  beforeEach(() => {
    window.pwaTelemetry = { emit: vi.fn() };
  });

  afterEach(() => {
    for (const key of [
      'pwaPhoneTabs', 'pwaTelemetry', 'pwaPanelHelp', 'pwaPhoneGuideCore',
      'MapSheet', 'pwaMapOverlays', 'pwaMapHelp',
    ]) delete window[key];
  });

  it('Next from step 1 leaves the panel open on step 2, and on to step 3', async () => {
    await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    next();
    await flush();
    expect(panelOpen()).toBe(true);
    expect(tooltipTitle()).toBe('Switches');
    next();
    await flush();
    expect(panelOpen()).toBe(true);
    expect(tooltipTitle()).toBe('How it works');
  });

  it('Back from step 5 to 4 opens the panel again and keeps it', async () => {
    await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    for (let i = 0; i < 4; i += 1) next();
    expect(tooltipTitle()).toBe('The day');
    expect(panelOpen()).toBe(false);
    back();
    await flush();
    expect(panelOpen()).toBe(true);
    expect(tooltipTitle()).toBe('Display settings');
    expect(overlayHidden()).toBe(false);
  });

  it('turns the panel back to its front when the reader turned it on step 3', async () => {
    await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    next();
    next();
    expect(tooltipTitle()).toBe('How it works');
    document.querySelector('#subject-avalanche-sheet [data-help-hook="panel-help"]').click();
    // panel_help.js swaps the sides a quarter turn later.
    await new Promise((resolve) => { setTimeout(resolve, 150); });
    expect(document.querySelector('[data-help-hook="display"]').closest('[hidden]')).not.toBeNull();
    // A tap focuses the button it lands on, as a browser does.
    document.getElementById('map-help-next').focus();
    next();
    expect(tooltipTitle()).toBe('Display settings');
    expect(document.querySelector('[data-help-hook="display"]').closest('[hidden]')).toBeNull();
    expect(document.activeElement.id).toBe('map-help-next');
  });

  it('closes when the panel is closed under it', async () => {
    const { controller } = await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    next();
    next();
    // As the phone's Back button does (phone_tabs.js closeByReader).
    controller.close();
    await flush();
    expect(overlayHidden()).toBe(true);
  });

  it('stays up when its own release closes the panel', async () => {
    await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    next();
    back();
    await flush();
    expect(panelOpen()).toBe(false);
    expect(overlayHidden()).toBe(false);
    expect(tooltipTitle()).toBe('Five panels');
  });

  it('stays up when the window crosses from the bar to the sidebar', async () => {
    await loadPhoneWithSheet();
    window.pwaMapHelp.open('menu');
    next();
    window.dispatchEvent(new Event('resize'));
    expect(overlayHidden()).toBe(false);
  });

  it.each(['auto', 'replay', 'menu'])('records the walkthrough as shown when %s opens it', async (trigger) => {
    await loadPhoneWithSheet();
    expect(localStorage.getItem('snowdesk.phone-tabs.introduced')).toBeNull();
    window.pwaMapHelp.open(trigger);
    expect(localStorage.getItem('snowdesk.phone-tabs.introduced')).toBe('shown');
  });
});
