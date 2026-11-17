/*
 * tests/js/test_saved_flyout.js — the Saved rail folds behind one star on a
 * short viewport (static/js/saved_flyout.js, SNOW-1520).
 *
 * The module against the rail's markup, with window.matchMedia answered
 * from a height set here (jsdom lays nothing out and its matchMedia never
 * matches) and the real saved_panel.js and overlay registry beside it, as
 * the map's bundle loads them. Pinned here:
 *   - the mode follows `(max-height: 600px)`: the column where the five
 *     fit, the star and a row at 600px high or less, 600 itself folding;
 *     a change of height re-modes and folds the row;
 *   - the star toggles the row, its `aria-expanded` saying so;
 *   - a choice opens its Saved tab and folds the row;
 *   - a tap outside, Escape and another overlay opening fold it;
 *   - unfolding the row over an open Saved closes nothing;
 *   - folded, the rail is told where the search pill row ends, for map.css
 *     to stand the star beside it from 640px wide;
 *   - the map tour's show and release events (SNOW-1525) open and fold the
 *     row when folded, hold it against the tour card's own taps, and do
 *     nothing as a column or with the rail not drawn (the installed app).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const MARKUP = `
  <div id="map"></div>
  <div id="map-utility-cluster"></div>
  <div id="map-saved-rail" data-saved-mode="rail">
    <button id="map-saved-star" type="button" aria-expanded="false" aria-controls="map-saved-row"></button>
    <div id="map-saved-row">
      <button id="favourite-add-btn" data-saved-choice="places" aria-expanded="false"></button>
      <button id="route-add-btn" data-saved-choice="routes" aria-expanded="false"></button>
      <button id="trips-btn" data-saved-choice="trips" aria-expanded="false"></button>
      <button id="report-btn" data-saved-choice="observations" aria-expanded="false"></button>
      <button id="map-custom-download-control" data-saved-choice="downloads" aria-expanded="false"></button>
    </div>
  </div>
  <button id="elsewhere" type="button"></button>
  <div id="favourite-sheet" hidden></div>
  <div id="route-sheet" hidden></div>
  <div id="trips-sheet" hidden></div>
  <div id="report-sheet" hidden></div>
  <div id="map-downloads-sheet" hidden></div>`;

const $ = (id) => document.getElementById(id);
const rail = () => $('map-saved-rail');
const star = () => $('map-saved-star');
const roundel = (choice) => document.querySelector(`[data-saved-choice="${choice}"]`);
const rowOpen = () => rail().hasAttribute('data-saved-open');

let added = [];
/** The change listeners the module put on the media query. */
let mediaListeners = [];
/** The viewport height the media query answers from. */
let height = 800;

/** A sheet controller that shows and hides its element. */
function panel(id) {
  const el = $(id);
  return {
    open: vi.fn(() => el.removeAttribute('hidden')),
    close: vi.fn(() => el.setAttribute('hidden', '')),
    isOpen: () => !el.hasAttribute('hidden'),
  };
}

/** Answer `(max-height: 600px)` from `height`, and keep its listeners. */
function stubMatchMedia() {
  window.matchMedia = vi.fn((query) => {
    const max = Number((/max-height:\s*(\d+)px/.exec(query) || [])[1]);
    return {
      matches: Number.isFinite(max) ? height <= max : false,
      media: query,
      addEventListener: (_type, fn) => mediaListeners.push(fn),
      removeEventListener: () => {},
      addListener: (fn) => mediaListeners.push(fn),
      removeListener: () => {},
    };
  });
}

/** Change the viewport's height and tell the module, as a resize does. */
function resizeTo(next) {
  height = next;
  mediaListeners.forEach((fn) => fn({ matches: height <= 600 }));
}

/**
 * Load the registry, Saved and the flyout at a viewport `h` pixels high.
 *
 * @param {number} h
 */
async function load(h) {
  height = h;
  stubMatchMedia();
  window.pwaFavouritesSheet = panel('favourite-sheet');
  window.pwaRoutesSheet = panel('route-sheet');
  window.pwaTripsSheet = panel('trips-sheet');
  window.pwaReportSheet = panel('report-sheet');
  window.pwaDownloadsSheet = panel('map-downloads-sheet');
  vi.resetModules();
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/saved_panel.js');
  await import('../../static/js/saved_flyout.js');
}

beforeEach(() => {
  document.body.innerHTML = MARKUP;
  window.sessionStorage.clear();
  mediaListeners = [];
  const original = document.addEventListener.bind(document);
  vi.spyOn(document, 'addEventListener').mockImplementation((type, fn, opts) => {
    added.push([type, fn]);
    return original(type, fn, opts);
  });
});

afterEach(() => {
  for (const [type, fn] of added) document.removeEventListener(type, fn);
  added = [];
  for (const key of [
    'pwaFavouritesSheet', 'pwaRoutesSheet', 'pwaTripsSheet', 'pwaReportSheet',
    'pwaDownloadsSheet', 'pwaSavedPanel', 'pwaMapOverlays',
  ]) delete window[key];
  vi.restoreAllMocks();
});

describe('the mode', () => {
  it('is the column where the five fit', async () => {
    await load(800);
    expect(rail().getAttribute('data-saved-mode')).toBe('rail');
  });

  it('is the star and a row at 600px high, and below', async () => {
    await load(600);
    expect(rail().getAttribute('data-saved-mode')).toBe('flyout');
    expect(window.matchMedia).toHaveBeenCalledWith('(max-height: 600px)');
  });

  it('follows the height, and a change folds the row', async () => {
    await load(500);
    star().click();
    expect(rowOpen()).toBe(true);

    resizeTo(700);
    expect(rail().getAttribute('data-saved-mode')).toBe('rail');
    expect(rowOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');

    resizeTo(601);
    expect(rail().getAttribute('data-saved-mode')).toBe('rail');
    resizeTo(600);
    expect(rail().getAttribute('data-saved-mode')).toBe('flyout');
  });

  it('never opens a row over the column', async () => {
    await load(800);
    star().click();
    expect(rowOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });
});

describe('the star', () => {
  it('toggles the row, expanded while it is out', async () => {
    await load(500);
    star().click();
    expect(rowOpen()).toBe(true);
    expect(star().getAttribute('aria-expanded')).toBe('true');

    star().click();
    expect(rowOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });

  it('closes another overlay as the row opens', async () => {
    await load(500);
    const other = { isOpen: () => true, close: vi.fn() };
    window.pwaMapOverlays.register('basemap-menu', other);
    star().click();
    expect(other.close).toHaveBeenCalled();
  });

  it('leaves an open Saved alone, so the row can switch its tab', async () => {
    await load(500);
    star().click();
    roundel('routes').click();
    expect($('route-sheet').hidden).toBe(false);

    star().click();
    expect(rowOpen()).toBe(true);
    expect($('route-sheet').hidden).toBe(false);
  });
});

describe('a choice in the row', () => {
  it.each([
    ['places', 'favourite-sheet'],
    ['trips', 'trips-sheet'],
    ['downloads', 'map-downloads-sheet'],
  ])('opens Saved at %s and folds the row', async (choice, sheetId) => {
    await load(500);
    star().click();
    roundel(choice).click();
    expect($(sheetId).hidden).toBe(false);
    expect(rowOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });
});

describe('the row folds', () => {
  it('on a tap outside the rail', async () => {
    await load(500);
    star().click();
    $('elsewhere').click();
    expect(rowOpen()).toBe(false);
  });

  it('on Escape, handing focus back to the star', async () => {
    await load(500);
    star().click();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(rowOpen()).toBe(false);
    expect(document.activeElement).toBe(star());
  });

  it('when another overlay opens', async () => {
    await load(500);
    star().click();
    expect(window.pwaMapOverlays.openNames()).toContain('saved-flyout');
    window.pwaMapOverlays.opening('basemap-menu');
    expect(rowOpen()).toBe(false);
  });
});

describe('the star beside search', () => {
  /** Give an element a fixed rect, as a real layout would. */
  function setRect(el, { left, right, top = 0, bottom = 40 }) {
    el.getBoundingClientRect = () => ({
      left, right, top, bottom, width: right - left, height: bottom - top, x: left, y: top,
    });
  }

  beforeEach(() => {
    setRect($('map'), { left: 0, right: 1280, top: 57, bottom: 600 });
    setRect($('map-utility-cluster'), { left: 12, right: 270, top: 69, bottom: 109 });
  });

  it('is told where the pill row ends, plus the gap, when folded', async () => {
    await load(560);
    expect(rail().style.getPropertyValue('--map-saved-star-left')).toBe('278px');
  });

  it('follows the pill as it grows', async () => {
    await load(560);
    setRect($('map-utility-cluster'), { left: 12, right: 332 });
    window.dispatchEvent(new Event('resize'));
    expect(rail().style.getPropertyValue('--map-saved-star-left')).toBe('340px');
  });

  it('is told nothing as a column, and loses it on the way back', async () => {
    await load(800);
    expect(rail().style.getPropertyValue('--map-saved-star-left')).toBe('');
    resizeTo(560);
    expect(rail().style.getPropertyValue('--map-saved-star-left')).toBe('278px');
    resizeTo(800);
    expect(rail().style.getPropertyValue('--map-saved-star-left')).toBe('');
  });
});

describe('the map tour', () => {
  const SHOW = 'snowdesk:map-help-show-saved';
  const RELEASE = 'snowdesk:map-help-release-saved';
  const show = () => document.dispatchEvent(new CustomEvent(SHOW));
  const release = () => document.dispatchEvent(new CustomEvent(RELEASE));

  it('opens the row on show, and folds it on release, when folded', async () => {
    await load(500);
    show();
    expect(rowOpen()).toBe(true);
    expect(star().getAttribute('aria-expanded')).toBe('true');

    release();
    expect(rowOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });

  it('keeps the row open through a tap outside while the tour holds it', async () => {
    await load(500);
    show();
    // The tour card's Next is outside the rail.
    $('elsewhere').click();
    expect(rowOpen()).toBe(true);

    release();
    $('elsewhere').click();
    expect(rowOpen()).toBe(false);
  });

  it('does nothing as a column', async () => {
    await load(800);
    show();
    expect(rowOpen()).toBe(false);
    expect(rail().getAttribute('data-saved-mode')).toBe('rail');
  });

  it('does nothing where the rail is not drawn (the installed app)', async () => {
    await load(500);
    rail().style.display = 'none';
    show();
    expect(rowOpen()).toBe(false);
  });

  it('leaves a row the visitor opened alone on release', async () => {
    await load(500);
    star().click();
    release();
    expect(rowOpen()).toBe(true);
  });
});
