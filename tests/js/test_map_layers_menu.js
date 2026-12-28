/*
 * tests/js/test_map_layers_menu.js — the layers menu's pages, its master
 * switches and its derived readout (SNOW-904,
 * SNOW-1266).
 *
 * SNOW-904 made the menu the sole control for every layer; SNOW-1266 made
 * it on/off first with options one level down. The behaviours covered
 * below are all owned by static/js/map_basemap_picker.js:
 *
 *   - level one is one row per layer; a row with options opens them on a
 *     page of its own, with a back button, and every open starts at level
 *     one;
 *   - bulletins and boundaries have MASTER switches derived from the rows
 *     on their pages, which remember what they turned off;
 *   - a row with options names what is on in them, and the header, the
 *     shared panel header since SNOW-1523, carries no count;
 *   - every row toggles for a guest: their places and routes are kept on
 *     the device (SNOW-1760, SNOW-1761), and observations are public;
 *   - the opacity steps dispatch ``snowdesk:bulletins-step`` and leave the
 *     menu open;
 *   - with the map_modes flag, the first-level problem-terrain row dims
 *     while the bulletins are off and its tick stays live (SNOW-1421);
 *   - with the flag (SNOW-1586) there are no Conditions | Terrain tabs:
 *     level one opens on the Conditions group (its switch, then ticks for
 *     Avalanche bulletins, Problem terrain, Weather and Observations), then
 *     Steep terrain, Regions and Basemap, then User data without
 *     Observations, and each tick writes the preference its row always
 *     has;
 *   - the header's × (the shared header's ``data-action="layers-close"``)
 *     closes the menu and hands focus back to the roundel.
 *
 * The picker is a classic script reading bare identifiers from the shared
 * script scope (`writeStorage`, `OVERLAY_STORAGE_KEY`, …), which under
 * Vitest have to be globals. That is the same harness
 * tests/js/test_map_layers_menu_position.js uses; see its header for why
 * `map_state.js` cannot simply be imported.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const BULLETINS_LAST_STEP_KEY = 'snowdesk.map.bulletins.last-on-step';
const BOUNDARIES_LAST_ON_KEY = 'snowdesk.map.boundaries.last-on';

/** Every write the picker makes, in order, so a boot-time write is visible. */
let writes;

/**
 * Build the menu in the shape _map_embed.html renders it: a positioned
 * wrapper carrying the header, a level-one `role="menu"` of layer rows, and
 * one hidden `role="menu"` page per layer with options.
 *
 * @param {{routesEligible?: boolean, step?: string, tier?: string, modes?: boolean}} [options]
 *   `modes`: the map_modes flag's shape (SNOW-1586) — the Conditions group
 *   first, its rows ticks, then Steep terrain, Regions, Basemap and User
 *   data, with no tabs.
 */
function buildFixture({
  routesEligible = true, step = 'none', tier = 'none', modes = false,
} = {}) {
  const switchRow = (key, label, tick = false) => `
    <li role="none">
      <button type="button" role="menuitemcheckbox"
              class="basemap-menu-item basemap-menu-item--overlay basemap-menu-layer-row${tick ? ' basemap-menu-layer-row--tick' : ''} group"
              data-overlay-key="${key}" data-layer-switch aria-checked="false">
        <span data-row-label>${label}</span>
      </button>
    </li>`;
  const row = (key, label, checked = false) => `
    <li role="none">
      <button type="button" role="menuitemcheckbox"
              class="basemap-menu-item basemap-menu-item--overlay"
              data-overlay-key="${key}" aria-checked="${checked}">${label}</button>
    </li>`;
  const optionsRow = (slug, label, tick = false) => {
    const masterSwitch = `
      <button type="button" role="menuitemcheckbox"
              class="basemap-menu-switch${tick ? ' basemap-menu-switch--tick' : ''} group"
              data-layer-master="${slug}" data-layer-switch aria-checked="false"
              aria-label="${label}"></button>`;
    return `
    <li role="none" class="basemap-menu-layer${tick ? ' basemap-menu-layer--tick' : ''}">
      ${tick ? masterSwitch : ''}
      <button type="button" role="menuitem" class="basemap-menu-layer-options"
              data-layers-open="${slug}">
        <span data-row-label>${label}</span>
        <span data-page-summary="${slug}"></span>
      </button>
      ${tick ? '' : masterSwitch}
    </li>`;
  };
  const basemap = (key, label, checked) => `
    <li role="none">
      <button type="button" role="menuitemradio" class="basemap-menu-item"
              data-basemap-key="${key}"
              data-basemap-url="https://tiles.example.invalid/${key}.json"
              aria-checked="${checked ? 'true' : 'false'}">${label}</button>
    </li>`;
  const page = (slug, body) => `
    <ul id="basemap-menu-page-${slug}" class="basemap-menu-list" role="menu"
        data-layers-page="${slug}"${slug === 'bulletins' ? ' data-layers-panel-title="Display settings" data-layers-panel-back="Back to Avalanche"' : ''} hidden>
      <li role="none" class="basemap-menu-page-header">
        <button type="button" role="menuitem" class="basemap-menu-back" data-layers-back></button>
      </li>
      ${body}
    </ul>`;
  // SNOW-1586: the Conditions group, as _map_embed.html renders it behind
  // the flag — its own switch (map_mode.js's, not the picker's), then a
  // tick per layer of the day's.
  const conditionsGroup = `
    <li role="none" class="basemap-menu-conditions" data-map-conditions-group>
      <button type="button" role="menuitemcheckbox" class="basemap-menu-conditions-switch group"
              data-map-conditions-switch aria-checked="true" aria-label="Conditions">
        <span>Conditions</span><span data-map-conditions-day></span>
      </button>
      <ul class="basemap-menu-group basemap-menu-conditions-items" role="group" aria-label="Conditions">
        ${optionsRow('bulletins', 'Avalanche bulletins', true)}
        ${switchRow('problem_terrain', 'Highlight problem terrain', true)}
        ${switchRow('weather', 'Weather', true)}
        ${switchRow('community_reports', 'Observations', true)}
      </ul>
    </li>`;
  const opacity = `
    <li role="none" class="basemap-menu-opacity">
      <div class="map-fill-steps" id="map-bulletin-opacity" role="radiogroup">
        ${['0.25', '0.5', '0.75', '1'].map((value) => `
          <button type="button" role="radio" class="map-fill-step"
                  aria-checked="${value === step ? 'true' : 'false'}"
                  data-bulletins-step="${value}">
            <span class="map-fill-step-swatch" data-step="${value}"></span>
          </button>`).join('')}
      </div>
    </li>`;

  document.body.innerHTML = `
    <div id="map"
         data-routes-eligible="${routesEligible}"></div>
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
          <div data-testid="layers-header-row">
            <span id="layers-menu-title">Layers</span>
            <button type="button" data-action="layers-close" aria-label="Close"></button>
          </div>
        </div>
        <ul class="basemap-menu-list" role="menu" data-layers-page="main">
          ${modes ? conditionsGroup : ''}
          ${modes ? '' : '<li role="presentation" class="basemap-menu-group-label">Reference data</li>'}
          ${modes ? '' : optionsRow('bulletins', 'Avalanche bulletins')}
          ${modes ? '' : switchRow('weather', 'Weather')}
          ${modes ? switchRow('terrain', 'Steep terrain') : ''}
          ${optionsRow('boundaries', modes ? 'Regions' : 'Boundaries')}
          <li role="none" class="basemap-menu-layer">
            <button type="button" role="menuitem" class="basemap-menu-layer-options"
                    data-layers-open="basemap">
              <span data-row-label>Basemap</span>
              <span data-page-summary="basemap"></span>
            </button>
          </li>
          <li role="presentation" class="basemap-menu-group-label">${modes ? 'User data' : 'Your data'}</li>
          ${switchRow('favourites', 'Favourites')}
          ${switchRow('routes', 'Routes')}
          ${modes ? '' : switchRow('community_reports', 'Observations')}
          ${switchRow('downloads', 'Downloads')}
        </ul>
        ${page('bulletins', `
          <li role="none"><ul id="basemap-menu-group-bulletins" class="basemap-menu-group" role="group">
            ${row('country.ch', 'SLF bulletins (CH)', true)}
            ${row('country.fr', 'MétéoFrance (FR)')}
          </ul></li>
          ${opacity}`)}
        ${page('boundaries', `
          <li role="none"><ul id="basemap-menu-group-boundaries" class="basemap-menu-group" role="group">
            ${row('l1', 'Major regions (EAWS L1)', tier === 'l1')}
            ${row('l2', 'Minor regions (EAWS L2)', tier === 'l2')}
            ${row('l4', 'Micro regions (EAWS L4)', tier === 'l4')}
          </ul></li>
          ${row('unsupported', 'Show unsupported regions')}`)}
        ${page('basemap', `
          <li role="none"><ul id="basemap-menu-group-basemap" class="basemap-menu-group" role="group">
            ${basemap('ign_plan', 'IGN (FR)', true)}
            ${basemap('swisstopo_winter', 'Swisstopo (CH)', false)}
          </ul></li>`)}
      </div>
    </div>`;
}

/** Load the picker fresh against the current fixture. */
async function loadPicker() {
  vi.resetModules();
  await import('../../static/js/map_overlay_bounds.js');
  await import('../../static/js/map_sheet.js');
  await import('../../static/js/map_basemap_picker.js');
}

/** Open the menu through its own toggle, as a tap would. */
function openMenu() {
  document.getElementById('basemap-toggle').click();
}

function page(slug) {
  return document.querySelector(`[data-layers-page="${slug}"]`);
}

function opener(slug) {
  return document.querySelector(`[data-layers-open="${slug}"]`);
}

function master(slug) {
  return document.querySelector(`[data-layer-master="${slug}"]`);
}

function summary(slug) {
  return document.querySelector(`[data-page-summary="${slug}"]`).textContent;
}

function rowFor(key) {
  return document.querySelector(`[data-overlay-key="${key}"]`);
}

beforeEach(() => {
  buildFixture();
  writes = [];
  // The picker reads these bare identifiers from the shared classic-script
  // scope; under Vitest each file is a module, so they have to be globals.
  globalThis.BASEMAP_STORAGE_KEY = 'snowdesk.map.basemap';
  globalThis.MAP = null;
  globalThis.OVERLAY_STORAGE_KEY = {};
  globalThis.OVERLAY_LAYERS = {};
  globalThis.resolveBasemapStyle = () => Promise.resolve({});
  globalThis.countryCodesFor = (key) => [key.slice('country.'.length)];
  globalThis.writeStorage = (key, value) => {
    writes.push([key, value]);
    window.localStorage.setItem(key, value);
  };
  globalThis.readBoolStorage = (key, dflt) => {
    const raw = window.localStorage.getItem(key);
    return raw === null ? dflt : raw === 'true';
  };
  globalThis.readStorage = (key) => window.localStorage.getItem(key);

  for (const name of [
    'pwaFavouritesOverlay',
    'pwaCommunityReportsOverlay',
    'pwaRoutesOverlay',
    'pwaDownloadedOverlay',
  ]) {
    window[name] = { show: vi.fn(), hide: vi.fn(), isEnabled: vi.fn(() => false) };
  }
});

afterEach(() => {
  window.localStorage.clear();
  document.body.innerHTML = '';
  for (const name of [
    'pwaFavouritesOverlay',
    'pwaCommunityReportsOverlay',
    'pwaRoutesOverlay',
    'pwaDownloadedOverlay',
  ]) {
    delete window[name];
  }
});

describe('pages', () => {
  it('opens at level one, with every options page hidden', async () => {
    await loadPicker();
    openMenu();

    expect(page('main').hidden).toBe(false);
    for (const slug of ['bulletins', 'boundaries', 'basemap']) {
      expect(page(slug).hidden).toBe(true);
    }
  });

  it('shows a layer\'s options in place of level one', async () => {
    await loadPicker();
    openMenu();

    opener('boundaries').click();

    expect(page('main').hidden).toBe(true);
    expect(page('boundaries').hidden).toBe(false);
    expect(page('bulletins').hidden).toBe(true);
    // Focus goes with the page, so a keyboard user is not left on a control
    // that has just disappeared.
    expect(document.activeElement).toBe(page('boundaries').querySelector('[data-layers-back]'));
    // And the tap was not read as one outside the menu.
    expect(document.getElementById('basemap-menu').hidden).toBe(false);
  });

  it('goes back to level one, focusing the row that opened the page', async () => {
    await loadPicker();
    openMenu();
    opener('bulletins').click();

    page('bulletins').querySelector('[data-layers-back]').click();

    expect(page('main').hidden).toBe(false);
    expect(page('bulletins').hidden).toBe(true);
    expect(document.activeElement).toBe(opener('bulletins'));
  });

  it('starts at level one on every open', async () => {
    await loadPicker();
    openMenu();
    opener('basemap').click();
    openMenu(); // closes
    openMenu(); // and opens again

    expect(page('main').hidden).toBe(false);
    expect(page('basemap').hidden).toBe(true);
  });

  it('re-measures the menu when the page changes', async () => {
    // positionMenu writes `max-height` inline from the room the viewport
    // leaves, and the content it bounds has just been swapped.
    await loadPicker();
    openMenu();
    const menu = document.getElementById('basemap-menu');
    menu.style.maxHeight = '';

    opener('boundaries').click();

    expect(menu.style.maxHeight).not.toBe('');
  });

  it('writes nothing at boot', async () => {
    await loadPicker();

    expect(writes).toEqual([]);
  });

  it('closes from its own close button', async () => {
    await loadPicker();
    openMenu();

    document.querySelector('[data-action="layers-close"]').click();

    expect(document.getElementById('basemap-menu').hidden).toBe(true);
    expect(document.activeElement).toBe(document.getElementById('basemap-toggle'));
  });
});

describe('the bulletins switch', () => {
  /** Mirror map.js: a dispatched step lands as the checked segment. */
  function mirrorSteps() {
    const listener = (event) => {
      for (const seg of document.querySelectorAll('[data-bulletins-step]')) {
        const on = Number(seg.dataset.bulletinsStep) === event.detail.step;
        seg.setAttribute('aria-checked', on ? 'true' : 'false');
      }
    };
    document.addEventListener('snowdesk:bulletins-step', listener);
    return () => document.removeEventListener('snowdesk:bulletins-step', listener);
  }

  it('reads on while a step above 0 is checked', async () => {
    buildFixture({ step: '0.5' });
    await loadPicker();

    expect(master('bulletins').getAttribute('aria-checked')).toBe('true');
  });

  it('reads off when no step is checked', async () => {
    await loadPicker();

    expect(master('bulletins').getAttribute('aria-checked')).toBe('false');
  });

  it('switches off to step 0 and back on to the step it left', async () => {
    const stop = mirrorSteps();
    buildFixture({ step: '0.75' });
    await loadPicker();
    const seen = [];
    const record = (event) => seen.push(event.detail.step);
    document.addEventListener('snowdesk:bulletins-step', record);

    master('bulletins').click();
    expect(master('bulletins').getAttribute('aria-checked')).toBe('false');
    expect(window.localStorage.getItem(BULLETINS_LAST_STEP_KEY)).toBe('0.75');

    master('bulletins').click();
    expect(seen).toEqual([0, 0.75]);
    expect(master('bulletins').getAttribute('aria-checked')).toBe('true');
    document.removeEventListener('snowdesk:bulletins-step', record);
    stop();
  });

  it('switches on at 50% when nothing is remembered', async () => {
    await loadPicker();
    const seen = [];
    const record = (event) => seen.push(event.detail.step);
    document.addEventListener('snowdesk:bulletins-step', record);

    master('bulletins').click();

    expect(seen).toEqual([0.5]);
    document.removeEventListener('snowdesk:bulletins-step', record);
  });

});

describe('the boundaries switch', () => {
  it('reads on while any tier is on', async () => {
    buildFixture({ tier: 'l4' });
    await loadPicker();

    expect(master('boundaries').getAttribute('aria-checked')).toBe('true');
  });

  it('turns every tier off, and back on to the ones it turned off', async () => {
    const seen = [];
    const record = (event) => seen.push([event.detail.key, event.detail.visible]);
    document.addEventListener('snowdesk:overlays-changed', record);
    buildFixture({ tier: 'l4' });
    await loadPicker();
    rowFor('l1').click();

    master('boundaries').click();
    expect(rowFor('l1').getAttribute('aria-checked')).toBe('false');
    expect(rowFor('l4').getAttribute('aria-checked')).toBe('false');
    expect(master('boundaries').getAttribute('aria-checked')).toBe('false');
    expect(JSON.parse(window.localStorage.getItem(BOUNDARIES_LAST_ON_KEY)))
      .toEqual(['l1', 'l4']);

    master('boundaries').click();
    expect(rowFor('l1').getAttribute('aria-checked')).toBe('true');
    expect(rowFor('l2').getAttribute('aria-checked')).toBe('false');
    expect(rowFor('l4').getAttribute('aria-checked')).toBe('true');
    // Each tier went through its own row, so map.js heard about each one.
    expect(seen).toContainEqual(['l4', false]);
    expect(seen).toContainEqual(['l4', true]);
    document.removeEventListener('snowdesk:overlays-changed', record);
  });

  it('switches on Micro regions when nothing is remembered', async () => {
    await loadPicker();

    master('boundaries').click();

    expect(rowFor('l4').getAttribute('aria-checked')).toBe('true');
    expect(rowFor('l1').getAttribute('aria-checked')).toBe('false');
  });

  it('leaves "Show unsupported regions" alone', async () => {
    buildFixture({ tier: 'l4' });
    await loadPicker();

    master('boundaries').click();

    expect(rowFor('unsupported').getAttribute('aria-checked')).toBe('false');
  });
});

describe('opened by a phone panel on one layer', () => {
  const title = () => document.getElementById('layers-menu-title').textContent;
  const menu = () => document.getElementById('basemap-menu');
  const backButton = (page) => document.querySelector(`[data-layers-page="${page}"] [data-layers-back]`);

  it('takes the name of the row that led to it, and its arrow leads back to the panel', async () => {
    await loadPicker();
    const back = vi.fn();
    backButton('bulletins').setAttribute('aria-label', 'Back to map layers');
    window.pwaLayersMenu.openAt('bulletins', back);
    expect(menu().hidden).toBe(false);
    expect(title()).toBe('Display settings');
    expect(backButton('bulletins').getAttribute('aria-label')).toBe('Back to Avalanche');

    backButton('bulletins').click();
    expect(back).toHaveBeenCalledTimes(1);
    expect(menu().hidden).toBe(true);
    expect(title()).toBe('Layers');
    expect(backButton('bulletins').getAttribute('aria-label')).toBe('Back to map layers');
  });

  it('comes back to that layer from a page further in', async () => {
    await loadPicker();
    const back = vi.fn();
    window.pwaLayersMenu.openAt('bulletins', back);
    document.querySelector('[data-layers-open="boundaries"]').click();
    backButton('boundaries').click();
    expect(back).not.toHaveBeenCalled();
    expect(document.querySelector('[data-layers-page="bulletins"]').hidden).toBe(false);
    expect(title()).toBe('Display settings');
  });

  it('is Layers again the next time its own button opens it', async () => {
    await loadPicker();
    const back = vi.fn();
    window.pwaLayersMenu.openAt('bulletins', back);
    document.querySelector('[data-action="layers-close"]').click();
    openMenu();
    expect(title()).toBe('Layers');
    document.querySelector('[data-layers-open="bulletins"]').click();
    expect(title()).toBe('Layers');
    backButton('bulletins').click();
    expect(back).not.toHaveBeenCalled();
    expect(document.querySelector('[data-layers-page="main"]').hidden).toBe(false);
  });
});

describe('the derived readout', () => {
  it('writes no count into the header (SNOW-1523)', async () => {
    buildFixture({ step: '0.5', tier: 'l4' });
    await loadPicker();
    openMenu();

    rowFor('weather').click();
    rowFor('routes').click();

    const row = document.querySelector('[data-testid="layers-header-row"]');
    expect(row.textContent.trim()).toBe('Layers');
    expect(document.querySelector('.basemap-menu-header').textContent).not.toMatch(/layers? on/);
  });

  it('says "None selected" for a page with nothing on', async () => {
    await loadPicker();

    expect(summary('boundaries')).toBe('None selected');
  });

  it('names the rows that are on, shortened from their own labels', async () => {
    await loadPicker();

    rowFor('country.fr').click();

    // The trailing parenthetical is stripped; nothing else is.
    expect(summary('bulletins')).toBe('SLF bulletins, MétéoFrance');
  });

  it('names the basemap\'s own selection', async () => {
    await loadPicker();

    expect(summary('basemap')).toBe('IGN');
  });

  it('falls back to a count when the names would not fit', async () => {
    buildFixture({ tier: 'l4' });
    await loadPicker();

    rowFor('l1').click();
    rowFor('l2').click();

    // Three tier names are past the line, so the summary states the count
    // rather than clipping a name mid-word.
    expect(summary('boundaries')).toBe('3 of 3 on');
  });
});

describe('the four rows driven by a bridge', () => {
  it('shows and hides through the bridge rather than writing storage itself', async () => {
    await loadPicker();

    rowFor('community_reports').click();
    expect(window.pwaCommunityReportsOverlay.show).toHaveBeenCalledTimes(1);

    rowFor('community_reports').click();
    expect(window.pwaCommunityReportsOverlay.hide).toHaveBeenCalledTimes(1);
    // The bridge persists its own key; the picker must not write a second
    // copy of the same preference.
    expect(writes).toEqual([]);
  });

  it('never writes the downloads key on any path but a real click', async () => {
    // SNOW-857's tri-state, seen from this side: the picker's own storage
    // write is what would convert "untouched" into "explicitly off".
    await loadPicker();
    openMenu();

    expect(writes).toEqual([]);

    rowFor('downloads').click();

    expect(window.pwaDownloadedOverlay.show).toHaveBeenCalledTimes(1);
    expect(writes).toEqual([]);
  });

  it('follows the downloads overlay when something else moves it', async () => {
    // Untouched means "on while offline", so a connectivity flip repaints
    // the overlay with nobody having touched this row.
    await loadPicker();
    expect(rowFor('downloads').getAttribute('aria-checked')).toBe('false');

    document.dispatchEvent(
      new CustomEvent('snowdesk:downloaded-overlay-changed', {
        detail: { visible: true },
      }),
    );

    expect(rowFor('downloads').getAttribute('aria-checked')).toBe('true');
  });

  it('follows the other three when something outside the menu moves them', async () => {
    // SNOW-904 review: the menu is the only CONTROL, but not the only
    // CALLER. row_focus.js's reveal() turns a layer on when someone focuses
    // or creates a favourite, route or observation while it is off, and the
    // deep-link paths do the same. Without this the row's aria-checked went
    // stale, so the row read off and its next click called
    // show() on an already-shown layer — a wasted click for the user.
    await loadPicker();
    expect(rowFor('routes').getAttribute('aria-checked')).toBe('false');

    window.pwaRoutesOverlay.isEnabled = vi.fn(() => true);
    document.dispatchEvent(
      new CustomEvent('snowdesk:overlay-visibility-changed'),
    );

    expect(rowFor('routes').getAttribute('aria-checked')).toBe('true');
  });

  it('re-seeds every bridge-backed row, not just the one that moved', async () => {
    // The listener reads all four rather than trusting an event payload to
    // say which changed — the bridges are the state, so reading them all is
    // both simpler and correct whichever one moved.
    await loadPicker();

    window.pwaFavouritesOverlay.isEnabled = vi.fn(() => true);
    window.pwaCommunityReportsOverlay.isEnabled = vi.fn(() => true);
    document.dispatchEvent(
      new CustomEvent('snowdesk:overlay-visibility-changed'),
    );

    expect(rowFor('favourites').getAttribute('aria-checked')).toBe('true');
    expect(rowFor('community_reports').getAttribute('aria-checked')).toBe('true');
  });
});

describe('signed out', () => {
  it.each([
    ['favourites', 'pwaFavouritesOverlay'], // On the device (SNOW-1760).
    ['routes', 'pwaRoutesOverlay'], // On the device (SNOW-1761).
    ['community_reports', 'pwaCommunityReportsOverlay'], // Public data.
  ])('the %s row toggles', async (key, bridge) => {
    buildFixture({ routesEligible: false });
    await loadPicker();
    openMenu();

    rowFor(key).click();

    expect(window[bridge].show).toHaveBeenCalledTimes(1);
    expect(rowFor(key).getAttribute('aria-checked')).toBe('true');
  });
});

describe('the Conditions group (SNOW-1586)', () => {
  beforeEach(() => {
    window.pwaBulletinTerrain = { show: vi.fn(), hide: vi.fn(), isEnabled: vi.fn(() => false) };
  });

  afterEach(() => {
    delete window.pwaBulletinTerrain;
  });

  const group = () => document.querySelector('[data-map-conditions-group]');

  it('has no Conditions | Terrain tabs', async () => {
    buildFixture({ modes: true });
    await loadPicker();
    openMenu();

    expect(document.querySelector('[data-map-mode-tab]')).toBeNull();
    expect(document.querySelector('[data-mode-only]')).toBeNull();
  });

  it('opens level one on the group, then the terrain, Regions, Basemap and User data', async () => {
    buildFixture({ modes: true });
    await loadPicker();
    openMenu();

    const main = page('main');
    const order = [
      main.querySelector('[data-map-conditions-switch]'),
      master('bulletins'),
      rowFor('problem_terrain'),
      rowFor('weather'),
      rowFor('community_reports'),
      rowFor('terrain'),
      opener('boundaries'),
      opener('basemap'),
      [...main.querySelectorAll('.basemap-menu-group-label')].find((el) => el.textContent === 'User data'),
      rowFor('favourites'),
      rowFor('routes'),
      rowFor('downloads'),
    ];
    for (const el of order) expect(el).not.toBeNull();
    for (let i = 1; i < order.length; i += 1) {
      // Each follows the one before it in document order.
      expect(order[i - 1].compareDocumentPosition(order[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    }
  });

  it('holds the observations, and User data does not', async () => {
    buildFixture({ modes: true });
    await loadPicker();

    expect(group().contains(rowFor('community_reports'))).toBe(true);
    expect(document.querySelectorAll('[data-overlay-key="community_reports"]')).toHaveLength(1);
    for (const key of ['favourites', 'routes', 'downloads', 'terrain']) {
      expect(group().contains(rowFor(key)), key).toBe(false);
    }
  });

  it('writes each tick\'s own preference, exactly as its row always has', async () => {
    buildFixture({ modes: true, step: '0.75' });
    await loadPicker();
    const steps = [];
    const record = (event) => steps.push(event.detail.step);
    document.addEventListener('snowdesk:bulletins-step', record);

    // Observations and problem terrain through their bridges.
    rowFor('community_reports').click();
    expect(window.pwaCommunityReportsOverlay.show).toHaveBeenCalledTimes(1);
    rowFor('problem_terrain').click();
    expect(window.pwaBulletinTerrain.show).toHaveBeenCalledTimes(1);
    // The bulletins' tick is their master: off sends step 0, remembering
    // the step it left.
    master('bulletins').click();
    expect(steps).toEqual([0]);
    expect(window.localStorage.getItem(BULLETINS_LAST_STEP_KEY)).toBe('0.75');
    // A tick is a menuitemcheckbox carrying aria-checked, as the rows were.
    for (const tick of [rowFor('weather'), rowFor('community_reports'), master('bulletins')]) {
      expect(tick.getAttribute('role')).toBe('menuitemcheckbox');
      expect(tick.hasAttribute('aria-checked')).toBe(true);
    }
    document.removeEventListener('snowdesk:bulletins-step', record);
  });

  it('leaves the group\'s own switch to map_mode.js', async () => {
    buildFixture({ modes: true });
    await loadPicker();
    const groupSwitch = document.querySelector('[data-map-conditions-switch]');
    groupSwitch.click();

    expect(groupSwitch.getAttribute('aria-checked')).toBe('true');
    expect(writes).toEqual([]);
  });
});

describe('problem terrain on level one (SNOW-1421)', () => {
  const syncItem = () => rowFor('problem_terrain').closest('li');
  /** Without the flag the row is on the bulletins' own page. */
  const onBulletinsPage = () => document.getElementById('basemap-menu-group-bulletins').insertAdjacentHTML(
    'afterend',
    '<li role="none"><button type="button" class="basemap-menu-item basemap-menu-item--overlay" '
      + 'data-overlay-key="problem_terrain" aria-checked="false">Highlight problem terrain</button></li>',
  );

  beforeEach(() => {
    window.pwaBulletinTerrain = { show: vi.fn(), hide: vi.fn(), isEnabled: vi.fn(() => true) };
  });

  afterEach(() => {
    delete window.pwaBulletinTerrain;
  });

  it('dims while the bulletins are off', async () => {
    buildFixture({ modes: true });
    await loadPicker();

    expect(syncItem().hasAttribute('data-bulletins-off')).toBe(true);
  });

  it('is plain while the bulletins are on', async () => {
    buildFixture({ modes: true, step: '0.5' });
    await loadPicker();

    expect(syncItem().hasAttribute('data-bulletins-off')).toBe(false);
  });

  it('is disabled and says why while the bulletin is off, on either page', async () => {
    for (const modes of [true, false]) {
      buildFixture({ modes, step: 'none' });
      if (!modes) onBulletinsPage();
      const item = syncItem();
      item.insertAdjacentHTML('beforeend', '<span data-row-reason hidden>Needs the bulletin</span>');
      await loadPicker();

      expect(item.hasAttribute('data-bulletins-off'), `modes ${modes}`).toBe(true);
      expect(rowFor('problem_terrain').getAttribute('aria-disabled')).toBe('true');
      expect(item.querySelector('[data-row-reason]').hidden).toBe(false);
      rowFor('problem_terrain').click();
      expect(window.pwaBulletinTerrain.show).not.toHaveBeenCalled();
      expect(window.pwaBulletinTerrain.hide).not.toHaveBeenCalled();
    }
  });

  it('is enabled, with no reason shown, once the bulletin is on', async () => {
    buildFixture({ modes: true });
    syncItem().insertAdjacentHTML('beforeend', '<span data-row-reason hidden>Needs the bulletin</span>');
    await loadPicker();
    document.querySelector('[data-bulletins-step="0.5"]').setAttribute('aria-checked', 'true');
    document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));

    expect(rowFor('problem_terrain').hasAttribute('aria-disabled')).toBe(false);
    expect(syncItem().querySelector('[data-row-reason]').hidden).toBe(true);
  });

  it('follows the bulletins switch', async () => {
    buildFixture({ modes: true, step: '0.5' });
    await loadPicker();
    // The step map.js mirrors back once the master switches the bulletins off.
    for (const seg of document.querySelectorAll('[data-bulletins-step]')) {
      seg.setAttribute('aria-checked', 'false');
    }
    document.dispatchEvent(new CustomEvent('snowdesk:overlay-visibility-changed'));

    expect(syncItem().hasAttribute('data-bulletins-off')).toBe(true);
  });
});

describe('the slope the risk colours are rated by (SNOW-1728)', () => {
  const choice = (held) => document.querySelector(`[data-risk-slope="${held}"]`);
  const gentle = () => document.querySelector('[data-risk-gentle]');
  const disabled = (el) => el.getAttribute('aria-disabled') === 'true';
  const checked = (el) => el.getAttribute('aria-checked') === 'true';

  /** window.pwaRiskSlope as map.js publishes it, announcing each change. */
  function bridge(within40m = true, colours = true) {
    const held = { within40m, colours };
    const announce = () => document.dispatchEvent(new CustomEvent('snowdesk:risk-slope-changed'));
    window.pwaRiskSlope = {
      within40m: () => held.within40m,
      gentle: () => held.colours,
      setWithin40m: (on) => { held.within40m = on; announce(); },
      setGentle: (on) => { held.colours = on; announce(); },
    };
    return held;
  }

  beforeEach(() => {
    // Problem terrain's own page, as the map_modes flag renders it.
    buildFixture({ modes: true });
    const row = rowFor('problem_terrain').closest('li');
    row.insertAdjacentHTML('beforeend', `
      <button type="button" role="menuitem" data-layers-open="problem_terrain">
        <span data-page-summary="problem_terrain"></span></button>`);
    document.getElementById('basemap-menu-page-bulletins').insertAdjacentHTML('afterend', `
      <ul id="basemap-menu-page-problem_terrain" role="menu" data-layers-page="problem_terrain" hidden>
      <li role="none"><button type="button" role="menuitem" data-layers-back></button></li>
      <li role="none"><ul id="basemap-menu-group-problem_terrain" role="group">
        <li role="none"><button type="button" role="menuitemradio" class="basemap-menu-item"
          data-risk-slope="radius" aria-checked="true">Within 40 m</button></li>
        <li role="none"><button type="button" role="menuitemradio" class="basemap-menu-item"
          data-risk-slope="point" aria-checked="false">At the point</button></li>
      </ul></li>
      <li role="none"><button type="button" role="menuitemcheckbox"
        class="basemap-menu-item basemap-menu-layer-row" data-risk-gentle
        aria-checked="true">Include ground under 30°</button></li></ul>`);
  });

  afterEach(() => { delete window.pwaRiskSlope; });

  it('opens on the choices held', async () => {
    bridge(true, false);
    await loadPicker();
    expect([checked(choice('radius')), checked(choice('point')), checked(gentle())]).toEqual([true, false, false]);
    expect(disabled(gentle())).toBe(false);
  });

  it('writes the choice, and disables the under-30° row at the point with its value kept', async () => {
    const held = bridge();
    await loadPicker();
    choice('point').click();
    expect(held).toEqual({ within40m: false, colours: true });
    expect([checked(choice('radius')), checked(choice('point'))]).toEqual([false, true]);
    expect([disabled(gentle()), checked(gentle())]).toEqual([true, false]);
    expect(gentle().closest('[hidden]')?.dataset.layersPage).toBe('problem_terrain');
    gentle().click();
    expect(held).toEqual({ within40m: false, colours: true });
    choice('radius').click();
    expect(held).toEqual({ within40m: true, colours: true });
    expect([disabled(gentle()), checked(gentle())]).toEqual([false, true]);
  });

  it('flips the under-30° switch, and leaves the menu open', async () => {
    const held = bridge();
    await loadPicker();
    openMenu();
    gentle().click();
    expect(held.colours).toBe(false);
    expect(checked(gentle())).toBe(false);
    gentle().click();
    expect(held.colours).toBe(true);
    expect(document.getElementById('basemap-menu').hidden).toBe(false);
  });

  it('names the choice on the problem terrain row, and not on the bulletins row', async () => {
    bridge();
    await loadPicker();
    openMenu();
    expect(summary('problem_terrain')).toBe('Within 40 m');
    expect(summary('bulletins')).not.toContain('40 m');
    choice('point').click();
    expect(summary('problem_terrain')).toBe('At the point');
  });
});

describe('the bulletin opacity row', () => {
  /** Every ``snowdesk:bulletins-step`` dispatched while ``fn`` runs. */
  function captureSteps(fn) {
    const seen = [];
    const listener = (event) => seen.push(event.detail.step);
    document.addEventListener('snowdesk:bulletins-step', listener);
    try {
      fn();
    } finally {
      document.removeEventListener('snowdesk:bulletins-step', listener);
    }
    return seen;
  }

  function step(value) {
    return document.querySelector(`#basemap-menu [data-bulletins-step="${value}"]`);
  }

  it('dispatches the chosen step and leaves the menu open', async () => {
    await loadPicker();
    openMenu();
    const menu = document.getElementById('basemap-menu');
    expect(menu.hidden).toBe(false);

    const seen = captureSteps(() => step('0.75').click());

    expect(seen).toEqual([0.75]);
    // A setting tuned against the map, not a choice that ends the visit:
    // neither the step's own click nor the document dismiss closes it.
    expect(menu.hidden).toBe(false);
    expect(document.getElementById('basemap-toggle').getAttribute('aria-expanded'))
      .toBe('true');
  });

  it('writes no aria-checked of its own', async () => {
    // map.js mirrors the EFFECTIVE step back onto every [data-bulletins-step];
    // an optimistic tick here could disagree with it.
    buildFixture({ step: '0.5' });
    await loadPicker();
    openMenu();

    step('1').click();

    expect(step('1').getAttribute('aria-checked')).toBe('false');
    expect(step('0.5').getAttribute('aria-checked')).toBe('true');
  });

  it('is not a menu row: no style swap, no storage write', async () => {
    const swap = vi.fn(() => Promise.resolve({}));
    globalThis.resolveBasemapStyle = swap;
    await loadPicker();
    openMenu();

    step('0.25').click();

    expect(swap).not.toHaveBeenCalled();
    expect(summary('bulletins')).toBe('SLF bulletins');
    expect(writes).toEqual([]);
  });

  it('asks for the regions layers back when a style swap dropped them', async () => {
    globalThis.MAP = { getLayer: () => null };
    const reinstall = vi.fn();
    document.addEventListener('snowdesk:regions-reinstall', reinstall);
    buildFixture({ step: '0.5' });
    await loadPicker();

    step('0.5').click();
    expect(reinstall).toHaveBeenCalledTimes(1);

    // Switching off paints nothing, so it needs nothing reinstalled.
    master('bulletins').click();
    expect(reinstall).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:regions-reinstall', reinstall);
  });

  it('stays open when the chevron folds the "yours" group away', async () => {
    // Layers sits in the always-visible "map" capsule now, so collapsing the
    // other group leaves the menu's roundel on screen — the menu has no
    // reason to close with it, as it did while layers was collapsible.
    await loadPicker();
    openMenu();

    document.getElementById('map-controls-br').dataset.expanded = 'false';
    await Promise.resolve();

    expect(document.getElementById('basemap-menu').hidden).toBe(false);
  });
});

// SNOW-1196: map_weather_window.js keeps "Forecast only" on the weather row
// while the layer is on. The off path hides the layers directly, with no
// bridge to announce it, so the picker has to.
describe('the weather row', () => {
  it('announces the layer going off', async () => {
    globalThis.MAP = { getLayer: () => null, setLayoutProperty: vi.fn() };
    globalThis.OVERLAY_LAYERS = { weather: ['weather-symbols'] };
    const announced = vi.fn();
    document.addEventListener('snowdesk:overlay-visibility-changed', announced);
    await loadPicker();

    rowFor('weather').click();
    expect(announced).not.toHaveBeenCalled();
    rowFor('weather').click();
    expect(announced).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:overlay-visibility-changed', announced);
  });
});
