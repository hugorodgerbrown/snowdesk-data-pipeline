/*
 * tests/js/test_map_overlay_exclusivity_surfaces.js — every map overlay
 * closes every other one (SNOW-658).
 *
 * The registry's own behaviour is covered in
 * tests/js/test_map_overlay_exclusivity.js against fakes. THIS file loads
 * the real surfaces — the layers menu, the favourites panel, the field-
 * observations panel, the downloads panel, the routes panel, the legend
 * card, the help tour's coachmark and the zoom control's flyout — into
 * one document, the way public/map.html does, and runs the full ordered
 * matrix over them: open A, open B, A must be shut.
 *
 * The welcome panel (#home-intro) was a ninth surface until SNOW-1117
 * removed it. The tour offer that replaced it (#map-tour-offer) registers
 * too, but no control opens it — it appears by itself once the map settles
 * — so it sits outside the matrix; tests/js/test_map_tour_offer.js covers
 * both of its directions through the registry. SNOW-1378's slopes notice
 * (#map-slopes-notice) is the same kind of card, shown by the map rather
 * than by a control, so it is registered and outside the matrix too, with
 * its one direction — another overlay opening closes it — asserted below.
 *
 * SNOW-686 added the eighth (the routes panel) and is exactly the case this
 * shape was built for: registering it took no edit to any other surface,
 * and its whole matrix row and column came for free from
 * window.MapSheet.attach's registration.
 *
 * Why a matrix rather than the pairs a bug report would name: the wiring
 * this ticket replaced WAS the named pairs, three of the fifteen
 * relationships between six surfaces, each added by whichever ticket
 * introduced the newest overlay. The report sheet had none at all. A
 * matrix is the only shape in which a surface that forgets to register is
 * a failing test rather than a surface nobody thought about — which is
 * why ``names()`` is asserted first, so the failure says which one.
 *
 * The place sheet a marker tap opens is registered too, and is covered in
 * tests/js/test_map_marker_tap_exclusivity.js — reaching it needs the
 * whole map bundle booted against a MapLibre stub, which is a fixture of
 * its own rather than an eighth entry in this one. SNOW-973's route detail
 * sheet was absent from this matrix for the same reason until SNOW-1095
 * removed it.
 *
 * The fixture is a hand-copy of the seven surfaces' markup, reduced to what
 * the modules bind to — the standing trade-off for this harness (Vitest
 * cannot render a Django template). Each panel's own contents are asserted
 * in its own suite; what matters here is only which of them is on screen.
 *
 * SNOW-1516 runs the same ordered matrix over the roundels: after each
 * open, exactly the roundel whose panel is up is `aria-expanded` (what
 * static/css/map.css inverts), and the tour and the zoom flyout light none.
 *
 * One of the eight hides itself differently, which is the point of asking
 * each surface how to read its own state rather than assuming: the five
 * panels, the coachmark and the zoom flyout use the `hidden` attribute (the
 * coachmark's overlay is additionally `pointer-events: none`), while the
 * legend uses `data-state` on its CLUSTER (#map-legend, the card's parent —
 * the (i) toggle and the date ribbon are siblings of the card and stay up
 * when it collapses).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

/**
 * Whether an element hidden by the HTML5 `hidden` attribute is on screen.
 *
 * @param {string} id A DOM id.
 * @returns {boolean}
 */
function shownByAttribute(id) {
  return !document.getElementById(id).hidden;
}

/**
 * The eight surfaces, by their registered name: how to open each one the way
 * a user does — through its own roundel or pill — and how to read whether
 * it is on screen. The tour is opened by its request event, the one the
 * "?" roundel's click and the tour offer's "Start the tour" both lead to.
 *
 * The registered name is the element's own DOM id in every case. The read
 * is per-surface because the idiom is: `hidden` for the four panels, the
 * coachmark and the zoom flyout, `data-state` on the legend card's parent
 * cluster.
 *
 * The downloads sheet is driven through its bridge rather than a DOM
 * click: its roundel (#map-custom-download-control) belongs to
 * map_custom_download.js, a map-bundle module this fixture does not boot,
 * and that roundel's whole handler is `pwaDownloadsManager.toggle()` —
 * asserted in tests/js/test_map_downloads_manager.js. Since SNOW-1518 it
 * opens Saved › Downloads (window.pwaSavedPanel.switchTo), so the sheet is
 * a Saved tab here as Routes and Observations are. The other roundels are
 * bound by the modules loaded here, so they are clicked.
 */
const SURFACES = {
  'basemap-menu': {
    open: () => document.getElementById('basemap-toggle').click(),
    isOpen: () => shownByAttribute('basemap-menu'),
  },
  'favourite-sheet': {
    open: () => document.getElementById('favourite-add-btn').click(),
    isOpen: () => shownByAttribute('favourite-sheet'),
  },
  'report-sheet': {
    open: () => document.getElementById('report-btn').click(),
    isOpen: () => shownByAttribute('report-sheet'),
  },
  'map-downloads-sheet': {
    open: () => window.pwaDownloadsManager.toggle(),
    isOpen: () => shownByAttribute('map-downloads-sheet'),
  },
  'route-sheet': {
    open: () => document.getElementById('route-add-btn').click(),
    isOpen: () => shownByAttribute('route-sheet'),
  },
  'map-legend-card': {
    open: () => document.getElementById('map-legend-toggle').click(),
    isOpen: () => document.getElementById('map-legend').dataset.state === 'expanded',
  },
  'map-help-overlay': {
    open: () => document.dispatchEvent(
      new CustomEvent('snowdesk:map-help-requested'),
    ),
    isOpen: () => shownByAttribute('map-help-overlay'),
  },
  // SNOW-1077: the zoom control's flyout. (The bulletin fill-strength
  // flyout that sat beside it here is gone: its steps are a row in the
  // layers menu now, which is already in this matrix as 'basemap-menu'.)
  'map-zoom-flyout': {
    open: () => document.getElementById('map-zoom-toggle').click(),
    isOpen: () => shownByAttribute('map-zoom-flyout'),
  },
};

const SURFACE_NAMES = Object.keys(SURFACES);

/** The other Saved tabs' sheets in the matrix: the star over one closes Saved. */
const SAVED_TABS = ['route-sheet', 'report-sheet', 'map-downloads-sheet'];

/**
 * The surfaces whose own control toggles — a second tap closes what the
 * first opened.
 *
 * The help "?" roundel is the exception, and deliberately so: it re-opens,
 * whatever the state of what it opens — the "show me again" affordance it
 * has carried since SNOW-457. The tour is therefore out.
 */
const TOGGLING_SURFACE_NAMES = SURFACE_NAMES.filter(
  (name) => name !== 'map-help-overlay',
);

/** home.html's markup for the seven surfaces, cut to what the modules bind. */
function buildFixture() {
  document.body.innerHTML = `
    <div id="map"></div>
    <div id="basemap-pill" data-state="collapsed">
      <button id="basemap-toggle" aria-expanded="false"></button>
      <ul id="basemap-menu" hidden>
        <li><button class="basemap-menu-item" data-basemap-key="openfreemap_liberty"></button></li>
      </ul>
    </div>
    <button id="favourite-add-btn"
            data-favourites-eligible="true"
            data-favourite-create-url="/favourites/partials/create/"
            data-favourite-places-url="/favourites/partials/places/"
            data-favourite-rename-url-template="/favourites/partials/__UUID__/rename/"
            data-favourite-delete-url-template="/favourites/partials/__UUID__/delete/"></button>
    <div id="favourite-sheet" hidden tabindex="-1" data-overlay></div>
    <template id="favourite-list-template">
      <div><div data-favourites-rows></div>
        <button type="button" data-panel-add></button>
    </template>
    <template id="favourite-create-template">
      <form id="favourite-create-form">
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
        <input type="hidden" name="lat"><input type="hidden" name="lon">
      </form>
    </template>
    <button id="report-btn"
            data-report-eligible="true"
            data-report-form-url="/partials/report/form/"
            data-report-list-url="/partials/report/list/"></button>
    <div id="report-sheet" hidden tabindex="-1" data-overlay></div>
    <template id="report-list-template">
      <div><div data-report-rows></div>
        <button type="button" data-panel-add></button>
    </template>
    <button id="route-add-btn"
            data-routes-eligible="true"
            data-route-create-url="/routes/partials/create/"
            data-route-list-url="/routes/partials/list/?variant=map"
            data-route-rename-url-template="/routes/partials/__UUID__/rename/"></button>
    <div id="route-sheet" hidden tabindex="-1" data-overlay></div>
    <template id="route-list-template">
      <div><div data-routes-rows></div>
        <button type="button" data-panel-add></button></div>
    </template>
    <form id="route-upload-form" hidden>
      <input type="hidden" name="csrfmiddlewaretoken" value="tok">
      <input type="file" id="route-upload-input" name="file">
    </form>
    <button id="map-custom-download-control" type="button"
            data-downloads-eligible="true" aria-expanded="false"></button>
    <div id="map-downloads-sheet" hidden tabindex="-1" data-overlay></div>
    <template id="map-downloads-body-template">
      <div><div data-downloads-groups></div>
        <p data-downloads-empty hidden></p>
        <button type="button" data-panel-add></button></div>
    </template>
    <!-- SNOW-832: map_downloads_manager.js returns early without this
         template, so every downloads case below would silently stop
         exercising the registry rather than fail. -->
    <template id="map-downloads-group-template">
      <div data-panel-group><p data-hook="group-label"></p>
        <span data-group-total></span><ul data-group-rows></ul></div>
    </template>
    <template id="map-downloads-row-template">
      <li><span data-row-label></span><span data-row-meta></span></li>
    </template>
    <div class="map-controls-br" id="map-controls-br" data-expanded="true">
      <div id="map-controls-collapsible">
        <div class="map-controls-collapsible-inner map-control-group"></div>
      </div>
    </div>
    <div id="map-legend" data-state="collapsed">
      <div id="map-legend-card"></div>
      <button id="map-zoom-toggle" type="button" aria-expanded="false"
              aria-controls="map-zoom-flyout"><span data-zoom-face></span></button>
      <div id="map-zoom-flyout" role="group" hidden>
        <button type="button" data-zoom-step="out"></button>
        <button type="button" data-zoom-step="in"></button>
      </div>
      <button id="map-legend-toggle" type="button" aria-expanded="false"></button>
    </div>
    <ul id="map-help-steps" hidden>
      <li data-help-target="#basemap-toggle" data-help-title="Map detail">Switch base maps.</li>
      <li data-help-target="#map-legend-toggle" data-help-title="Map information">Attribution and the danger key.</li>
    </ul>
    <button id="map-help-toggle" type="button">?</button>
    <div id="map-tour-offer" hidden>
      <button id="map-tour-offer-close" type="button"></button>
      <button id="map-tour-offer-later" type="button"></button>
      <button id="map-tour-offer-start" type="button"></button>
    </div>
    <div id="map-slopes-notice" hidden data-key-url="/partials/slopes-notice-key/XX-0000/">
      <div data-slopes-notice-key></div>
      <button id="map-slopes-notice-ok" type="button"></button>
    </div>
    <div id="map-help-overlay" hidden role="dialog" data-overlay data-map-help-no-autostart>
      <div id="map-help-ring"></div>
      <div id="map-help-tooltip" tabindex="-1">
        <button type="button" id="map-help-close" data-action="dismiss"></button>
        <p id="map-help-step-count"></p>
        <span id="map-help-step-template" hidden>Step {n} of {total}</span>
        <h3 id="map-help-tooltip-title"></h3>
        <p id="map-help-tooltip-body"></p>
        <button type="button" id="map-help-back"></button>
        <button type="button" id="map-help-next" data-label-next="Next" data-label-done="Done"></button>
      </div>
    </div>`;
}

/**
 * Load the registry and the surface modules in home.html's order.
 *
 * map_basemap_picker.js carries the layers menu (it also carried the
 * bulletin fill-strength flyout until those steps became a menu row),
 * overlays.js carries no
 * surface of its own — it is the shared dismiss handler the tour's "×"
 * routes through — and zoom_control_core.js is the pure
 * half map_zoom_control.js reads.
 *
 * @returns {Promise<void>}
 */
async function loadSurfaces() {
  vi.resetModules();
  delete window.pwaMapOverlays;
  delete window.MapSheet;
  delete window.pwaDownloadsManager;
  await import('../../static/js/map_overlay_exclusivity.js');
  await import('../../static/js/map_sheet.js');
  await import('../../static/js/favourites.js');
  await import('../../static/js/report.js');
  await import('../../static/js/routes.js');
  // SNOW-1481: the star is Saved's (window.pwaSavedPanel), after the sheets.
  await import('../../static/js/saved_panel.js');
  await import('../../static/js/map_downloads_manager.js');
  await import('../../static/js/map_legend.js');
  await import('../../static/js/map_basemap_picker.js');
  // SNOW-1077: the zoom control binds MAP at parse time and holds it, so
  // it gets a stub for its own import and the null every other module here
  // expects is put back after.
  await import('../../static/js/zoom_control_core.js');
  globalThis.MAP = {
    on: () => {}, getZoom: () => 10, getMinZoom: () => 4, getMaxZoom: () => 18,
  };
  await import('../../static/js/map_zoom_control.js');
  globalThis.MAP = null;
  await import('../../static/js/overlays.js');
  await import('../../static/js/map_tour_offer.js');
  await import('../../static/js/map_slopes_notice_core.js');
  await import('../../static/js/map_slopes_notice.js');
  await import('../../static/js/map_help.js');
}

/**
 * Whether a surface is on screen, asked in that surface's own terms.
 *
 * @param {string} name A registered overlay name (also its DOM id).
 * @returns {boolean}
 */
function isOpen(name) {
  return SURFACES[name].isOpen();
}

/**
 * Open a surface the way a user does.
 *
 * @param {string} name A registered overlay name.
 * @returns {void}
 */
function openSurface(name) {
  SURFACES[name].open();
}

/** Let the downloads sheet's async render settle. */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

beforeEach(async () => {
  buildFixture();
  // Saved reopens on the tab last chosen (SNOW-1518: signed out too), so
  // each cell starts from Places, as a fresh session does.
  sessionStorage.clear();
  // The tour offer shows itself once the map settles, which could leave a
  // surface open that no cell asked for. An answered offer never appears.
  localStorage.setItem('snowdesk.map.tour-offer', 'dismissed');
  // The picker reads these from the shared classic-script scope; under
  // Vitest each file is a module, so they have to be globals.
  globalThis.BASEMAP_STORAGE_KEY = 'snowdesk.map.basemap';
  globalThis.MAP = null;
  globalThis.writeStorage = () => {};
  // map_legend.js reads its persisted state through the same shared trio;
  // null means "collapsed", matching a first visit.
  globalThis.readStorage = () => null;
  globalThis.OVERLAY_STORAGE_KEY = {};
  globalThis.resolveBasemapStyle = () => Promise.resolve({});
  globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };
  window.snowdeskMapState = { map: { getCenter: () => ({ lat: 46.1, lng: 7.2 }) } };
  await loadSurfaces();
});

describe('the registered set', () => {
  it('is every surface the matrix below runs over', () => {
    // A new overlay that forgets to register fails HERE, naming itself,
    // rather than opening over whatever happens to be up. The place sheet
    // is not loaded by this fixture.
    // The tour offer and the slopes notice register but open themselves
    // (see the header), so they are the registered names outside the
    // matrix.
    expect(window.pwaMapOverlays.names()).toEqual(
      [...SURFACE_NAMES, 'map-slopes-notice', 'map-tour-offer'].sort(),
    );
  });

  for (const name of SURFACE_NAMES) {
    it(`the slopes notice closes when ${name} opens`, async () => {
      // The map shows it by itself; here it is put on screen directly.
      document.getElementById('map-slopes-notice').hidden = false;
      expect(window.pwaMapOverlays.openNames()).toContain('map-slopes-notice');

      openSurface(name);
      await settle();

      expect(document.getElementById('map-slopes-notice').hidden).toBe(true);
      expect(isOpen(name)).toBe(true);
    });
  }
});

describe('opening one overlay closes every other', () => {
  for (const opened of SURFACE_NAMES) {
    for (const already of SURFACE_NAMES) {
      if (opened === already) continue;
      // SNOW-1481: the routes sheet is a Saved tab, so the star over it
      // closes Saved rather than opening Places — the cell below. SNOW-1515:
      // so is the report sheet the binoculars open, Saved › Observations,
      // and SNOW-1518 the downloads sheet, Saved › Downloads.
      if (opened === 'favourite-sheet' && SAVED_TABS.includes(already)) continue;

      it(`${opened} closes ${already}`, async () => {
        openSurface(already);
        await settle();
        expect(isOpen(already)).toBe(true);

        openSurface(opened);
        await settle();

        expect(isOpen(already)).toBe(false);
        expect(isOpen(opened)).toBe(true);
      });
    }
  }
});

describe('the star over the routes sheet (SNOW-1481)', () => {
  it('closes it, the routes sheet being a Saved tab', async () => {
    openSurface('route-sheet');
    await settle();
    expect(isOpen('route-sheet')).toBe(true);

    openSurface('favourite-sheet');
    await settle();

    expect(isOpen('route-sheet')).toBe(false);
    expect(isOpen('favourite-sheet')).toBe(false);
  });
});

describe('the star over Saved › Downloads (SNOW-1518)', () => {
  it('closes it, Downloads being a Saved tab', async () => {
    openSurface('map-downloads-sheet');
    await settle();
    expect(isOpen('map-downloads-sheet')).toBe(true);
    expect(expandedRoundels()).toEqual(['map-custom-download-control']);

    openSurface('favourite-sheet');
    await settle();

    expect(isOpen('map-downloads-sheet')).toBe(false);
    expect(isOpen('favourite-sheet')).toBe(false);
    expect(expandedRoundels()).toEqual([]);
  });

  it('reopens Saved on Downloads, the tab it was left on', async () => {
    openSurface('map-downloads-sheet');
    await settle();
    openSurface('favourite-sheet');
    await settle();

    openSurface('favourite-sheet');
    await settle();

    expect(isOpen('map-downloads-sheet')).toBe(true);
  });
});

describe('a Saved roundel is no tap outside a Saved sheet (SNOW-1518)', () => {
  /**
   * Bind the frame roundel as map_custom_download.js does: its whole
   * handler is `pwaDownloadsManager.toggle()`.
   */
  function bindFrame() {
    document.getElementById('map-custom-download-control').addEventListener('click', () => {
      window.pwaDownloadsManager.toggle();
    });
  }

  it('the frame switches Places to Downloads, handing the detent off', async () => {
    bindFrame();
    openSurface('favourite-sheet');
    await settle();
    expect(isOpen('favourite-sheet')).toBe(true);
    // MapSheet.handOff reads the height of the sheet still open: Places.
    const real = window.MapSheet.handOff;
    const handOff = vi.fn(() => {
      expect(isOpen('favourite-sheet')).toBe(true);
      return real();
    });
    window.MapSheet.handOff = handOff;

    document.getElementById('map-custom-download-control').click();
    // Places' own tap-outside did not close it under the switch.
    expect(isOpen('favourite-sheet')).toBe(true);
    await settle();

    expect(handOff).toHaveBeenCalledTimes(1);
    expect(isOpen('favourite-sheet')).toBe(false);
    expect(isOpen('map-downloads-sheet')).toBe(true);
    expect(sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('downloads');
  });

  it.each([
    ['routes', 'route-sheet'],
    ['observations', 'report-sheet'],
    ['downloads', 'map-downloads-sheet'],
  ])('the star opens Saved on a remembered %s and it stays open', async (tab, id) => {
    sessionStorage.setItem('snowdesk:app-tab-saved', tab);

    openSurface('favourite-sheet');
    await settle();

    expect(isOpen(id)).toBe(true);
    expect(isOpen('favourite-sheet')).toBe(false);
  });
});

describe('the star over the sheet the binoculars open (SNOW-1515)', () => {
  it('closes it, Saved › Observations being a Saved tab', async () => {
    openSurface('report-sheet');
    await settle();
    expect(isOpen('report-sheet')).toBe(true);

    openSurface('favourite-sheet');
    await settle();

    expect(isOpen('report-sheet')).toBe(false);
    expect(isOpen('favourite-sheet')).toBe(false);
  });
});

/**
 * SNOW-1516: the roundel each surface inverts while it is open, by its
 * `aria-expanded`; null for a surface that inverts none (the tour is an
 * overlay, not the "?"'s panel, and the zoom control is not a panel
 * roundel).
 */
const OWNING_ROUNDEL = {
  'basemap-menu': 'basemap-toggle',
  'favourite-sheet': 'favourite-add-btn',
  'report-sheet': 'report-btn',
  'map-downloads-sheet': 'map-custom-download-control',
  'route-sheet': 'route-add-btn',
  'map-legend-card': 'map-legend-toggle',
  'map-help-overlay': null,
  'map-zoom-flyout': null,
};

/** The panel roundels the open-state block in map.css names. */
const PANEL_ROUNDELS = [
  'favourite-add-btn', 'route-add-btn', 'report-btn',
  'map-custom-download-control', 'basemap-toggle', 'map-help-toggle',
  'map-legend-toggle',
];

/** @returns {string[]} The panel roundels marked expanded now. */
function expandedRoundels() {
  return PANEL_ROUNDELS.filter(
    (id) => document.getElementById(id)?.getAttribute('aria-expanded') === 'true',
  );
}

describe('one roundel is inverted at a time (SNOW-1516)', () => {
  it('covers every surface in the matrix', () => {
    expect(Object.keys(OWNING_ROUNDEL).sort()).toEqual([...SURFACE_NAMES].sort());
  });

  it('none while nothing is open', () => {
    expect(expandedRoundels()).toEqual([]);
  });

  for (const opened of SURFACE_NAMES) {
    for (const already of SURFACE_NAMES) {
      if (opened === already) continue;
      // The star over a Saved tab closes Saved (the cells above).
      if (opened === 'favourite-sheet' && SAVED_TABS.includes(already)) continue;
      const owner = OWNING_ROUNDEL[opened];

      it(`only ${owner || 'none'} after ${opened} opens over ${already}`, async () => {
        openSurface(already);
        await settle();
        openSurface(opened);
        await settle();

        expect(expandedRoundels()).toEqual(owner ? [owner] : []);
      });
    }
  }
});

describe('the registry alone closes a surface', () => {
  // The matrix above goes through each surface's own control, and most of
  // the seven ALSO carry an outside-click dismiss that a click on another
  // control happens to satisfy — so a cell could pass with the registration
  // missing. This asks the registry directly, with no click in play, which
  // only a registered controller whose close() drives the real DOM can
  // answer.
  for (const name of SURFACE_NAMES) {
    it(`${name} closes when another surface announces its open`, async () => {
      openSurface(name);
      await settle();
      expect(isOpen(name)).toBe(true);

      window.pwaMapOverlays.opening('some-other-surface');
      await settle();

      expect(isOpen(name)).toBe(false);
    });
  }
});

describe('the roundel that opened a surface closes it', () => {
  for (const name of TOGGLING_SURFACE_NAMES) {
    it(`${name} closes on a second tap of its own control`, async () => {
      openSurface(name);
      await settle();
      expect(isOpen(name)).toBe(true);

      openSurface(name);
      await settle();

      expect(isOpen(name)).toBe(false);
    });
  }

  it('a second map-help request restarts the tour instead of closing it', async () => {
    // Same affordance, one step further in: the CTA's event restarts the
    // walkthrough from step 1 whatever its state.
    openSurface('map-help-overlay');
    await settle();

    openSurface('map-help-overlay');
    await settle();

    expect(isOpen('map-help-overlay')).toBe(true);
  });
});
