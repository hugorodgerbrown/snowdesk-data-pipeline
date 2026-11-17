/*
 * tests/js/test_map_help_chapters.js — Vitest unit tests for the SNOW-1118
 * tour shape in static/js/map_help.js.
 *
 * SNOW-1118 rebuilt the tour as steps in four chapters, about the map and
 * not only its buttons (nine since SNOW-1525). That needed four things the
 * step engine could not do, and each is pinned here against the template's
 * own markup shape:
 *
 *   - a progress bar of segments grouped under chapter names;
 *   - a step with no target (the colours), and a step's [data-help-extra]
 *     (the danger scale, the four lists) cloned into the card;
 *   - a step with several targets (search, locate, zoom: a ring each) and
 *     one with alternatives ("#region-sheet | #region-readout");
 *   - an action step: "Tap a region" asks map.js to select a region, holds
 *     the tour open while the region sheet it opens announces itself to
 *     window.pwaMapOverlays, and lets the region go again on leaving.
 *
 * SNOW-1525 added the rest: the actions are a table, so "show-saved" asks
 * for the Saved star's row of five and lets it go on leaving; the Saved
 * step's "row | star | tab" target falls through to the app's Saved tab
 * where the rail is not drawn; the chapter is "Saved"; and on a phone the
 * card sits clear of the region sheet open at mid height.
 *
 * test_map_help.js keeps the sequencing, persistence and keyboard cases on
 * the older plain-<li> shape, which map_help.js still reads.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const SHOW_REGION = 'snowdesk:map-help-show-region';
const RELEASE_REGION = 'snowdesk:map-help-release-region';

/**
 * The tour's markup in the template's shape, cut to one step of each kind.
 *
 * @param {{readout?: boolean}} [opts] Render #region-readout, the action
 *   step's desktop alternative. Off to model a phone, where it is hidden.
 */
function buildFixture({ readout = true } = {}) {
  document.body.innerHTML = `
    <button id="search-toggle"></button>
    <button id="locate-toggle"></button>
    <button id="map-zoom-toggle"></button>
    ${readout ? '<div id="region-readout"></div>' : ''}
    <div id="region-sheet" hidden></div>
    <ol id="map-help-chapters" hidden>
      <li data-chapter="read">Read the map</li>
      <li data-chapter="move">Move</li>
      <li data-chapter="help">Help</li>
    </ol>
    <ul id="map-help-steps" hidden>
      <li data-help-target="" data-help-chapter="read" data-help-title="Colour is the day's danger">
        <p data-help-body>Every region is painted with its danger level.</p>
        <div data-help-extra><span class="danger-tile" data-level="low">1</span></div>
      </li>
      <li data-help-target="#region-sheet | #region-readout" data-help-chapter="read"
          data-help-action="show-region" data-help-title="Tap a region">
        <p data-help-body>Its name and danger level open here.</p>
      </li>
      <li data-help-target="#search-toggle, #locate-toggle, #map-zoom-toggle"
          data-help-chapter="move" data-help-title="Find your way">
        <p data-help-body>Search, locate and zoom.</p>
      </li>
      <li data-help-target="#map-help-toggle" data-help-chapter="help" data-help-title="Help is always here">
        <p data-help-body>Tap ? to take this tour again.</p>
      </li>
    </ul>
    <button id="map-help-toggle" type="button">?</button>
    <div id="map-help-overlay" hidden data-overlay data-overlay-persist="snowdesk.map.help=seen" data-map-help-no-autostart>
      <div id="map-help-ring" class="map-help-ring" aria-hidden="true"></div>
      <div id="map-help-tooltip" tabindex="-1">
        <button type="button" id="map-help-close" data-action="dismiss">×</button>
        <div id="map-help-progress" aria-hidden="true" hidden></div>
        <p id="map-help-step-count" aria-live="polite"></p>
        <span id="map-help-step-template" hidden>Step {n} of {total}</span>
        <h3 id="map-help-tooltip-title"></h3>
        <p id="map-help-tooltip-body"></p>
        <div id="map-help-tooltip-extra" hidden></div>
        <button type="button" id="map-help-back">Back</button>
        <button type="button" id="map-help-next" data-label-next="Next" data-label-done="Done">Next</button>
      </div>
    </div>
  `;
}

/**
 * Stand in for map.js and the region sheet: a show-region request opens
 * #region-sheet the way MapSheet does, announcing itself to the overlay
 * registry first — which is what would close the tour if it did not hold.
 * A release records itself; the registry's close hides the sheet.
 */
function fakeRegionSheet() {
  const sheet = document.getElementById('region-sheet');
  const released = vi.fn();
  window.pwaMapOverlays.register('region-sheet', {
    isOpen: () => !sheet.hidden,
    close: () => { sheet.hidden = true; },
  });
  document.addEventListener(SHOW_REGION, () => {
    window.pwaMapOverlays.opening('region-sheet');
    sheet.hidden = false;
  });
  document.addEventListener(RELEASE_REGION, released);
  return { sheet, released };
}

async function loadModules() {
  vi.resetModules();
  delete window.pwaMapOverlays;
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/overlays.js');
  await import('../../static/js/map_help.js');
}

const $ = (id) => document.getElementById(id);
const title = () => $('map-help-tooltip-title').textContent;
const tourOpen = () => !$('map-help-overlay').hasAttribute('hidden');
const next = () => $('map-help-next').click();
const visibleRings = () =>
  Array.from(document.querySelectorAll('.map-help-ring')).filter((el) => !el.hidden);

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
});

describe('the progress bar', () => {
  it('groups a segment per step under its chapter, filled up to this step', async () => {
    buildFixture();
    await loadModules();
    fakeRegionSheet();
    $('map-help-toggle').click();
    next();

    const progress = $('map-help-progress');
    expect(progress.hidden).toBe(false);
    const chapters = Array.from(progress.querySelectorAll('.map-help-progress-chapter'));
    expect(chapters.map((c) => c.textContent)).toEqual(['Read the map', 'Move', 'Help']);
    expect(chapters.map((c) => c.dataset.state)).toEqual(['current', 'other', 'other']);
    const segments = Array.from(progress.querySelectorAll('.map-help-progress-segment'));
    expect(segments.map((s) => s.dataset.state)).toEqual(['done', 'done', 'todo', 'todo']);
  });

  it('leaves the step count to screen readers once the bar says it', async () => {
    buildFixture();
    await loadModules();
    $('map-help-toggle').click();

    const count = $('map-help-step-count');
    expect(count.textContent).toBe('Step 1 of 4');
    expect(count.classList.contains('map-help-visually-hidden')).toBe(true);
  });
});

describe('a step about the map itself', () => {
  it('draws no ring, and puts its extra under the copy', async () => {
    buildFixture();
    await loadModules();
    $('map-help-toggle').click();

    expect(title()).toBe("Colour is the day's danger");
    expect($('map-help-tooltip-body').textContent).toBe('Every region is painted with its danger level.');
    expect(visibleRings()).toHaveLength(0);
    expect($('map-help-tooltip-extra').hidden).toBe(false);
    expect($('map-help-tooltip-extra').querySelector('.danger-tile')).not.toBeNull();
  });

  it('clears the extra from a step that has none', async () => {
    buildFixture();
    await loadModules();
    fakeRegionSheet();
    $('map-help-toggle').click();
    next();

    expect($('map-help-tooltip-extra').hidden).toBe(true);
    expect($('map-help-tooltip-extra').childNodes).toHaveLength(0);
  });
});

describe('a step with several targets', () => {
  it('rings each one, and drops the extra rings on the next step', async () => {
    buildFixture();
    await loadModules();
    fakeRegionSheet();
    $('map-help-toggle').click();
    next();
    next();

    expect(title()).toBe('Find your way');
    expect(visibleRings()).toHaveLength(3);

    next();
    expect(visibleRings()).toHaveLength(1);
  });
});

describe('"Tap a region"', () => {
  it('asks for a region, and stays open while the sheet it opens announces itself', async () => {
    buildFixture({ readout: false });
    await loadModules();
    const { sheet } = fakeRegionSheet();
    const asked = vi.fn();
    document.addEventListener(SHOW_REGION, asked);
    $('map-help-toggle').click();

    next();

    expect(asked).toHaveBeenCalledTimes(1);
    expect(sheet.hidden).toBe(false);
    expect(tourOpen()).toBe(true);
    expect(title()).toBe('Tap a region');
    expect(visibleRings()).toHaveLength(1);
  });

  it('lets the region go, and closes its sheet, on leaving the step', async () => {
    buildFixture({ readout: false });
    await loadModules();
    const { sheet, released } = fakeRegionSheet();
    $('map-help-toggle').click();
    next();

    next();

    expect(released).toHaveBeenCalledTimes(1);
    expect(sheet.hidden).toBe(true);
    expect(tourOpen()).toBe(true);
    expect(title()).toBe('Find your way');
  });

  it('lets the region go when the tour is closed on that step', async () => {
    buildFixture({ readout: false });
    await loadModules();
    const { released } = fakeRegionSheet();
    $('map-help-toggle').click();
    next();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

    expect(tourOpen()).toBe(false);
    // At least once, not exactly: Escape is heard on document, and the
    // tours earlier cases imported still listen there (each import is a
    // fresh IIFE; none of them can be unloaded).
    expect(released).toHaveBeenCalled();
  });

  it('points at the readout where no sheet opens (a desktop)', async () => {
    buildFixture({ readout: true });
    await loadModules();
    $('map-help-toggle').click();

    next();

    expect(title()).toBe('Tap a region');
    expect(visibleRings()).toHaveLength(1);
  });

  it('is skipped the way the visitor was going when there is nothing to show', async () => {
    // A phone, before the regions have loaded: nothing answers the request,
    // so no sheet opens and the readout is not on screen either.
    buildFixture({ readout: false });
    await loadModules();
    $('map-help-toggle').click();

    next();
    expect(title()).toBe('Find your way');

    $('map-help-back').click();
    expect(title()).toBe("Colour is the day's danger");
  });

  it('is still closed by another overlay opening', async () => {
    buildFixture();
    await loadModules();
    $('map-help-toggle').click();

    window.pwaMapOverlays.opening('basemap-menu');

    expect(tourOpen()).toBe(false);
  });
});

const SHOW_SAVED = 'snowdesk:map-help-show-saved';
const RELEASE_SAVED = 'snowdesk:map-help-release-saved';

/**
 * The tour's Read and Saved steps in the template's shape: "Tap a region",
 * then the Saved step with its three alternatives, then Help with its tab.
 *
 * @param {{rail?: boolean}} [opts] Draw the Saved rail. Off to model the
 *   installed app, whose CSS hides the rail and the "?".
 */
function buildSavedFixture({ rail = true } = {}) {
  // On the rail alone, as the app's CSS does: jsdom has no checkVisibility,
  // so this holds map_help.js's fallback to its ancestor walk (Codex review).
  const hide = rail ? '' : 'display: none';
  document.body.innerHTML = `
    <div id="region-sheet" hidden></div>
    <div id="map-saved-rail" style="${hide}">
      <button id="map-saved-star" type="button"></button>
      <div id="map-saved-row" hidden></div>
    </div>
    <div data-app-tabbar>
      <button type="button" id="app-tab-saved" data-app-tab="saved">Saved</button>
      <button type="button" id="app-tab-help" data-app-tab="help">Help</button>
    </div>
    <ol id="map-help-chapters" hidden>
      <li data-chapter="read">Read the map</li>
      <li data-chapter="move">Move</li>
      <li data-chapter="saved">Saved</li>
      <li data-chapter="help">Help</li>
    </ol>
    <ul id="map-help-steps" hidden>
      <li data-help-target="#region-sheet" data-help-chapter="read"
          data-help-action="show-region" data-help-title="Tap a region">
        <p data-help-body>Its name and danger level open here.</p>
      </li>
      <li data-help-target="#map-saved-row | #map-saved-star | [data-app-tab=&quot;saved&quot;]"
          data-help-chapter="saved" data-help-action="show-saved" data-help-title="Saved">
        <p data-help-body>Five lists of what you have saved.</p>
      </li>
      <li data-help-target="#map-help-toggle | [data-app-tab=&quot;help&quot;]"
          data-help-chapter="help" data-help-title="Help is always here">
        <p data-help-body>Open Help any time.</p>
      </li>
    </ul>
    <button id="map-help-toggle" type="button" style="${hide}">?</button>
    <div id="map-help-overlay" hidden data-overlay data-overlay-persist="snowdesk.map.help=seen" data-map-help-no-autostart>
      <div id="map-help-ring" class="map-help-ring" aria-hidden="true"></div>
      <div id="map-help-tooltip" tabindex="-1">
        <button type="button" id="map-help-close" data-action="dismiss">×</button>
        <div id="map-help-progress" aria-hidden="true" hidden></div>
        <p id="map-help-step-count" aria-live="polite"></p>
        <span id="map-help-step-template" hidden>Step {n} of {total}</span>
        <h3 id="map-help-tooltip-title"></h3>
        <p id="map-help-tooltip-body"></p>
        <div id="map-help-tooltip-extra" hidden></div>
        <button type="button" id="map-help-back">Back</button>
        <button type="button" id="map-help-next" data-label-next="Next" data-label-done="Done">Next</button>
      </div>
    </div>
  `;
}

/**
 * Stand in for saved_flyout.js: a show unfolds the row, announcing itself
 * to the overlay registry as the real row does (which would close the
 * tour if it did not hold); a release folds it.
 */
function fakeSavedRow() {
  const row = document.getElementById('map-saved-row');
  const shown = vi.fn();
  const released = vi.fn();
  document.addEventListener(SHOW_SAVED, () => {
    shown();
    window.pwaMapOverlays.opening('saved-flyout');
    row.hidden = false;
  });
  document.addEventListener(RELEASE_SAVED, () => {
    released();
    row.hidden = true;
  });
  return { row, shown, released };
}

/** Give an element a fixed rect, as a real layout would. */
function setRect(el, { left, top, width, height }) {
  el.getBoundingClientRect = () => ({
    left, top, width, height, right: left + width, bottom: top + height, x: left, y: top,
  });
}

/**
 * Start the tour on its first step from the "?". Not by the
 * 'snowdesk:map-help-requested' event: every earlier case's tour still
 * listens for that on document, and would run its actions too.
 */
const startTour = () => $('map-help-toggle').click();

describe('the action table', () => {
  it('opens the Saved row on reaching the Saved step, and rings it', async () => {
    buildSavedFixture();
    await loadModules();
    fakeRegionSheet();
    const { row, shown } = fakeSavedRow();
    setRect(row, { left: 60, top: 60, width: 200, height: 40 });
    startTour();

    next();

    expect(title()).toBe('Saved');
    expect(shown).toHaveBeenCalledTimes(1);
    expect(row.hidden).toBe(false);
    expect(tourOpen()).toBe(true);
    expect($('map-help-ring').hidden).toBe(false);
    expect($('map-help-ring').style.width).toBe('208px');
  });

  it('releases the region on leaving its step, and not the Saved row', async () => {
    buildSavedFixture();
    await loadModules();
    const { released: regionReleased } = fakeRegionSheet();
    const { released: savedReleased } = fakeSavedRow();
    startTour();

    next();

    expect(regionReleased).toHaveBeenCalledTimes(1);
    expect(savedReleased).not.toHaveBeenCalled();
  });

  it('folds the Saved row again on leaving the step, either way', async () => {
    buildSavedFixture();
    await loadModules();
    fakeRegionSheet();
    const { row, released } = fakeSavedRow();
    startTour();
    next();

    next();
    expect(title()).toBe('Help is always here');
    expect(released).toHaveBeenCalledTimes(1);
    expect(row.hidden).toBe(true);

    $('map-help-back').click();
    expect(title()).toBe('Saved');
    expect(row.hidden).toBe(false);
    $('map-help-back').click();
    expect(title()).toBe('Tap a region');
    expect(released).toHaveBeenCalledTimes(2);
    expect(row.hidden).toBe(true);
  });

  it('folds the Saved row when the tour is closed on that step', async () => {
    buildSavedFixture();
    await loadModules();
    fakeRegionSheet();
    const { released } = fakeSavedRow();
    startTour();
    next();

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));

    expect(tourOpen()).toBe(false);
    expect(released).toHaveBeenCalled();
  });

  it('ignores an action it does not know, and shows the step', async () => {
    buildSavedFixture();
    document.querySelector('[data-help-action="show-saved"]').setAttribute('data-help-action', 'show-nothing');
    $('map-saved-row').hidden = false;
    await loadModules();
    fakeRegionSheet();
    const shown = vi.fn();
    document.addEventListener(SHOW_SAVED, shown);
    startTour();

    next();

    expect(title()).toBe('Saved');
    expect(shown).not.toHaveBeenCalled();
  });
});

describe('the Saved step', () => {
  it('rings the star where nothing opens the row', async () => {
    buildSavedFixture();
    await loadModules();
    fakeRegionSheet();
    setRect($('map-saved-star'), { left: 12, top: 60, width: 40, height: 40 });
    startTour();

    next();

    expect(title()).toBe('Saved');
    expect($('map-help-ring').style.width).toBe('48px');
  });

  it('falls through to the Saved tab where the rail is not drawn (the app)', async () => {
    buildSavedFixture({ rail: false });
    await loadModules();
    fakeRegionSheet();
    setRect($('app-tab-saved'), { left: 195, top: 700, width: 97, height: 56 });
    startTour();

    next();

    expect(title()).toBe('Saved');
    expect($('map-help-ring').style.top).toBe('696px');
    expect($('map-help-ring').style.left).toBe('191px');
  });

  it('skips a Saved row that is unhidden inside a hidden rail (the app; Codex review)', async () => {
    buildSavedFixture({ rail: false });
    await loadModules();
    fakeRegionSheet();
    // The row's own hidden is off, as after a show; only its rail is hidden.
    fakeSavedRow();
    setRect($('map-saved-row'), { left: 0, top: 0, width: 0, height: 0 });
    setRect($('app-tab-saved'), { left: 195, top: 700, width: 97, height: 56 });
    startTour();

    next();

    expect($('map-saved-row').hidden).toBe(false);
    expect($('map-help-ring').style.left).toBe('191px');
  });

  it('is followed by Help on the Help tab where the "?" is not drawn', async () => {
    buildSavedFixture({ rail: false });
    await loadModules();
    fakeRegionSheet();
    setRect($('app-tab-help'), { left: 292, top: 700, width: 97, height: 56 });
    startTour();
    next();

    next();

    expect(title()).toBe('Help is always here');
    expect($('map-help-ring').style.left).toBe('288px');
    expect($('map-help-next').textContent).toBe('Done');
  });

  it('sits in its own chapter, "Saved"', async () => {
    buildSavedFixture();
    await loadModules();
    fakeRegionSheet();
    fakeSavedRow();
    startTour();
    next();

    const chapters = Array.from($('map-help-progress').querySelectorAll('.map-help-progress-chapter'));
    expect(chapters.map((c) => c.textContent)).toEqual(['Read the map', 'Saved', 'Help']);
    expect(chapters.map((c) => c.dataset.state)).toEqual(['other', 'current', 'other']);
  });
});

describe('"Tap a region" on a phone', () => {
  it('puts the card above the sheet open at mid height, clear of it', async () => {
    buildSavedFixture();
    await loadModules();
    const { sheet } = fakeRegionSheet();
    // jsdom's window is 1024 × 768: the sheet at mid fills the lower half.
    setRect(sheet, { left: 12, top: 384, width: 1000, height: 372 });
    const tooltip = $('map-help-tooltip');
    setRect(tooltip, { left: 0, top: 0, width: 320, height: 220 });
    startTour();

    const top = parseFloat(tooltip.style.top);
    expect(title()).toBe('Tap a region');
    expect(tooltip.dataset.side).toBe('top');
    expect(top + 220).toBeLessThanOrEqual(384);
  });
});
