/*
 * tests/js/test_map_layers_menu_position.js — where the layers menu opens,
 * and how much of the viewport it is allowed to use (SNOW-511, SNOW-656,
 * SNOW-664).
 *
 * The menu is absolutely positioned inside the bottom-right roundel column.
 * SNOW-511 capped its height so its top rows could not slide behind the nav
 * and the conditional off-season banner; SNOW-656 then dropped its lower edge
 * to just above the map's bottom row, because the CSS baseline it inherited
 * left a third of the map unused.
 *
 * SNOW-664 changed the box those offsets are measured from. The menu used to
 * be a child of #basemap-pill; that pill moved into #map-controls-collapsible,
 * which is `overflow: hidden` for its height animation and would clip a menu
 * opening leftward out of it, so the menu is a child of #map-controls-br now.
 * (The pill sits in the always-visible "map" capsule since the column became
 * two groups, which clips its children to its outline just the same.)
 * The floor and the cap are unchanged — the arithmetic simply starts from the
 * stack's own lower edge, which (unlike the pill's) does not move when the
 * column changes height. That last property is asserted below: it is the
 * SNOW-656 bug's root cause, gone rather than compensated for.
 *
 * jsdom reports zero for every `getBoundingClientRect`, so the elements here
 * are given explicit rects. That is the whole mechanism under test — the two
 * numbers written onto `style` — and it is exactly the arithmetic that was
 * wrong, so stubbing the geometry is the point rather than a limitation.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// SNOW-904: the picker reads its own copy — the header count and the section
// summaries are assembled in JS, so their words come from a strings
// <template> through window.pwaStrings.
import '../../static/js/i18n_strings.js';

/** Give an element a fixed rect, the way a real layout would. */
function setRect(el, { top, bottom, left = 0, right = 375 }) {
  el.getBoundingClientRect = () => ({
    top, bottom, height: bottom - top, left, right, width: right - left, x: left, y: top,
  });
}

/**
 * The geometry of a 375x812 phone: the nav and the off-season banner push
 * `#map` down to y=114, the bottom row owns the foot at y=707, and the roundel
 * column is bottom-anchored 60px above the viewport foot, so its lower edge
 * sits at y=752 whatever height the collapsible group is standing at.
 *
 * `stackTop` is what varies with that height — the column grows upward.
 */
function buildFixture({ stackTop = 319, bottomRow = true, topRow = null } = {}) {
  document.body.innerHTML = `
    <div id="map"></div>
    ${topRow ? '<div id="map-utility-cluster"></div>' : ''}
    <div class="map-controls-br" id="map-controls-br" data-expanded="true">
      <div class="map-control-group" id="map-control-group-map">
        <div id="basemap-pill" data-state="collapsed">
          <button id="basemap-toggle" aria-expanded="false"></button>
        </div>
      </div>
      <div id="map-controls-collapsible">
        <div class="map-controls-collapsible-inner map-control-group"></div>
      </div>
      <div id="basemap-menu" hidden>
        <div class="basemap-menu-header">
          <div>
            <span>Layers</span>
            <button type="button" data-action="layers-close" aria-label="Close"></button>
          </div>
        </div>
        <ul class="basemap-menu-list" role="menu" data-layers-page="main">
          <li role="none">
            <button type="button" role="menuitem" data-layers-open="basemap"></button>
          </li>
        </ul>
        <ul class="basemap-menu-list" role="menu" data-layers-page="basemap" hidden>
          <li role="none"><ul id="basemap-menu-group-basemap" class="basemap-menu-group" role="group">
            <li><button class="basemap-menu-item" data-basemap-key="a"></button></li>
          </ul></li>
        </ul>
      </div>
    </div>
    ${bottomRow ? '<div id="map-date-row"></div>' : ''}`;

  setRect(document.getElementById('map'), { top: 114, bottom: 812 });
  setRect(document.getElementById('map-controls-br'), { top: stackTop, bottom: 752 });
  if (bottomRow) setRect(document.getElementById('map-date-row'), { top: 707, bottom: 739 });
  if (topRow) {
    setRect(document.getElementById('map-utility-cluster'), topRow);
    setRect(document.getElementById('basemap-menu'), { top: 200, bottom: 699, left: 12, right: 363 });
  }
}

/** Load the picker fresh and open the menu through its own toggle. */
async function openMenu() {
  vi.resetModules();
  await import('../../static/js/map_state.js').catch(() => {});
  // SNOW-658: the floor/cap arithmetic itself now lives in
  // map_overlay_bounds.js (window.pwaOverlayBounds), shared with the three
  // UGC sheets, which need the same answer in their own coordinate base.
  // map.html loads it ahead of the map bundle; here it is imported
  // explicitly, the way every other suite loads a module the file under test
  // reads off `window`.
  await import('../../static/js/map_overlay_bounds.js');
  await import('../../static/js/map_basemap_picker.js');
  document.getElementById('basemap-toggle').click();
  return document.getElementById('basemap-menu');
}

beforeEach(() => {
  buildFixture();
  // The picker reads these bare identifiers from the shared classic-script
  // scope; under Vitest each file is a module, so they have to be globals.
  globalThis.BASEMAP_STORAGE_KEY = 'snowdesk.map.basemap';
  globalThis.MAP = null;
  globalThis.writeStorage = () => {};
  globalThis.OVERLAY_STORAGE_KEY = {};
  globalThis.resolveBasemapStyle = () => Promise.resolve({});
  globalThis.readBoolStorage = (_key, dflt) => dflt;
  globalThis.readStorage = () => null;
});

afterEach(() => {
  document.body.innerHTML = '';
});

describe('where the layers menu opens', () => {
  it('drops its baseline to just above the bottom row', async () => {
    const menu = await openMenu();

    // `bottom` is measured from the stack. Its lower edge is at 752 and the
    // floor is 707 - 8, so the menu's own lower edge sits 53px above it.
    expect(menu.style.bottom).toBe('53px');
  });

  it('caps the height to the room that baseline leaves', async () => {
    const menu = await openMenu();

    // floor (699) - #map top (114) - the 8px top gap.
    expect(menu.style.maxHeight).toBe('577px');
  });

  it('holds the baseline still when the roundel column changes height', async () => {
    // SNOW-664: the column is bottom-anchored, so opening or collapsing the
    // group moves only its TOP edge. Measuring from the stack rather than
    // from the pill is what makes the baseline independent of that — the
    // pill-relative version had to chase it, and lost (SNOW-656).
    buildFixture({ stackTop: 500 });
    const menu = await openMenu();

    expect(menu.style.bottom).toBe('53px');
    expect(menu.style.maxHeight).toBe('577px');
  });

  it('falls back to the map\'s own bottom edge when there is no bottom row', async () => {
    // The map partial is embedded without the bottom row on some surfaces; the
    // menu must still be placed rather than left at the CSS default.
    buildFixture({ bottomRow: false });
    const menu = await openMenu();

    // map bottom (812) - 8 = 804 floor, which is BELOW the stack's own foot,
    // so the offset goes negative and the menu hangs past it.
    expect(menu.style.bottom).toBe('-52px');
    expect(menu.style.maxHeight).toBe('682px');
  });
});

describe('the menu stays below the top row of controls', () => {
  // SNOW-1389. #map-utility-cluster (the date row and search) floats over
  // the top of #map, so a cap measured from #map's top let a menu that had
  // grown — a switch adding "Zoom in to view" under its row — climb behind
  // that row and hide its own header.

  it('stops one gap below the row where the row covers the menu', async () => {
    // On a phone the row spans the width, as the menu does.
    buildFixture({ topRow: { top: 126, bottom: 166, left: 12, right: 363 } });
    const menu = await openMenu();

    // floor (699) - the row's foot (166) - the 8px gap, tighter than the
    // 577px #map's top would allow.
    expect(menu.style.maxHeight).toBe('525px');
  });

  it('keeps the full cap where the row sits beside the menu', async () => {
    // On a desktop the row stays on the left and the menu opens on the right.
    buildFixture({ topRow: { top: 126, bottom: 166, left: -400, right: 0 } });
    const menu = await openMenu();

    expect(menu.style.maxHeight).toBe('577px');
  });
});

describe('opened from a panel beside the sidebar (SNOW-1774)', () => {
  it('hangs from the top row, where the panel stood, and goes home after', async () => {
    buildFixture({ topRow: { top: 126, bottom: 166, left: 236, right: 640 } });
    const menu = await openMenu();
    menu.insertAdjacentHTML('beforeend', '<div data-layers-page="bulletins" hidden></div>');
    window.pwaLayersMenu.openAt('bulletins', () => {});
    expect(menu.hasAttribute('data-from-panel')).toBe(true);
    expect([menu.style.top, menu.style.bottom, menu.style.maxHeight]).toEqual(['174px', 'auto', '525px']);

    const toggle = document.getElementById('basemap-toggle');
    toggle.click();
    toggle.click();
    expect(menu.hidden).toBe(false);
    expect(menu.hasAttribute('data-from-panel')).toBe(false);
    expect([menu.style.top, menu.style.bottom]).toEqual(['', '53px']);
  });
});

describe('the menu is not clipped by either group', () => {
  it('is a child of the stack, not of the capsule its pill sits in', async () => {
    // SNOW-664. #map-controls-collapsible is `overflow: hidden` for its
    // height animation, and the "map" capsule clips its children to its
    // rounded outline — a menu opening leftward from inside either would be
    // cut off with no other symptom.
    const menu = await openMenu();

    expect(menu.parentElement.id).toBe('map-controls-br');
    expect(document.getElementById('map-controls-collapsible').contains(menu)).toBe(false);
    expect(document.getElementById('map-control-group-map').contains(menu)).toBe(false);
  });

  it('stays open when the chevron folds the "yours" group away', async () => {
    // SNOW-664 closed the menu here, while #basemap-pill lived inside the
    // collapsible strip and a collapse left it an orphan. The pill is in the
    // always-visible "map" capsule now, so the collapse hides nothing the
    // menu belongs to.
    const menu = await openMenu();
    expect(menu.hidden).toBe(false);

    document.getElementById('map-controls-br').dataset.expanded = 'false';
    await Promise.resolve();

    expect(menu.hidden).toBe(false);
  });

  it('stays open when a click lands on the menu\'s own chrome', async () => {
    // The menu used to be a descendant of #basemap-pill, so the outside-click
    // guard's `pill.contains` covered it. It is a sibling now, and this menu
    // is mostly not clickable items — a tap on a section heading, a separator
    // or the padding must not read as "outside".
    const menu = await openMenu();

    menu.dispatchEvent(new MouseEvent('click', { bubbles: true }));

    expect(menu.hidden).toBe(false);
  });
});

describe('on a phone (SNOW-1517)', () => {
  // Below 640px the menu is the sheets' bottom card, which static/css/map.css
  // places alone: anything written inline would beat the card's insets.
  /** Answer the phone query (static/css/map.css's own) as a phone does. */
  function asPhone() {
    vi.spyOn(window, 'matchMedia').mockImplementation((query) => ({
      matches: query === '(max-width: 639.98px)',
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
  }

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('writes no bottom and no max-height', async () => {
    asPhone();
    const menu = await openMenu();

    expect(menu.style.bottom).toBe('');
    expect(menu.style.maxHeight).toBe('');
  });

  it('clears the values a wider window wrote', async () => {
    // Opened on a desktop width, then turned or resized down to a phone's.
    const menu = await openMenu();
    expect(menu.style.bottom).toBe('53px');

    asPhone();
    window.dispatchEvent(new Event('resize'));

    expect(menu.style.bottom).toBe('');
    expect(menu.style.maxHeight).toBe('');
  });

  it('clears them again after a page change inside the menu', async () => {
    const menu = await openMenu();
    asPhone();
    menu.style.bottom = '53px';
    menu.style.maxHeight = '577px';

    menu.querySelector('[data-layers-open="basemap"]').click();

    expect(menu.style.bottom).toBe('');
    expect(menu.style.maxHeight).toBe('');
  });

  it('still places the menu on a desktop', async () => {
    const menu = await openMenu();

    expect(menu.style.bottom).toBe('53px');
    expect(menu.style.maxHeight).toBe('577px');
  });
});

describe('the fixture itself', () => {
  it('reproduces the geometry the bug was measured in', async () => {
    // Guards the numbers above: if the fixture stops matching the phone that
    // was measured, the assertions stop meaning what they say.
    buildFixture();
    expect(document.getElementById('map').getBoundingClientRect().top).toBe(114);
    expect(document.getElementById('map-date-row').getBoundingClientRect().top).toBe(707);
    expect(document.getElementById('map-controls-br').getBoundingClientRect().bottom).toBe(752);
  });
});
