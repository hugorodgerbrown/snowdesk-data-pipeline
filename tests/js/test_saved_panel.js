/*
 * tests/js/test_saved_panel.js — Saved, the one panel of the five sheets,
 * on every screen (static/js/saved_panel.js, SNOW-1481; Downloads the
 * fifth since SNOW-1518).
 *
 * The module against the five sheets, with each sheet's controller stubbed —
 * the sheets' own behaviour is tested beside each one, and the tab bar's use
 * of this module in tests/js/test_phone_tabs.js. Pinned here:
 *   - `openAt` opens a list, rising, or switches to it in place; `open`
 *     opens the list last chosen, Places at first;
 *   - `switchTo('downloads')` opens Saved › Downloads from outside Saved,
 *     and switches to it in place from another list, with no request;
 *   - a switch, from `switchTo` or `data-saved-go`, closes one sheet as it
 *     opens its sibling, with no entrance mark, at the same detent on a
 *     phone (SNOW-1486); a first open rises;
 *   - the report sheet holding a directly opened report form is not Saved;
 *   - a switch never shrinks the sheet: the tallest height reached is the
 *     next list's min-height until Saved closes or the reader moves it
 *     (Hugo, 18 Nov 2026).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const MARKUP = `
  <div id="favourite-sheet" hidden></div>
  <div id="route-sheet" hidden></div>
  <div id="trips-sheet" hidden></div>
  <div id="report-sheet" hidden></div>
  <div id="map-downloads-sheet" hidden></div>`;

const $ = (id) => document.getElementById(id);
/** Open Saved on Places. */
const openPlaces = () => window.pwaSavedPanel.openAt('places');
/** Open Saved on the remembered tab, as the tab bar's Saved can. */
const openRemembered = () => window.pwaSavedPanel.open();
const tick = () => new Promise((r) => setTimeout(r, 0));

let added = [];

/** A sheet controller that shows and hides its element. */
function panel(id) {
  const el = $(id);
  return {
    open: vi.fn(() => el.removeAttribute('hidden')),
    close: vi.fn(() => {
      el.setAttribute('hidden', '');
      el.replaceChildren();
    }),
    isOpen: () => !el.hasAttribute('hidden'),
  };
}

/**
 * The report sheet's controller: a panel, plus `openForm`, which opens the
 * sheet on a direct form as report.js does once the pin is placed.
 */
function reportPanel() {
  const el = $('report-sheet');
  return {
    ...panel('report-sheet'),
    openForm: vi.fn(() => {
      el.setAttribute('data-report-direct', '');
      el.removeAttribute('hidden');
    }),
  };
}

/**
 * Load a fresh copy of the module.
 */
async function load() {
  window.pwaFavouritesSheet = panel('favourite-sheet');
  window.pwaRoutesSheet = panel('route-sheet');
  window.pwaReportSheet = reportPanel();
  // SNOW-1518: the trips sheet renders for every reader.
  window.pwaTripsSheet = panel('trips-sheet');
  window.pwaDownloadsSheet = panel('map-downloads-sheet');
  vi.resetModules();
  await import('../../static/js/saved_panel.js');
}

beforeEach(() => {
  document.body.innerHTML = MARKUP;
  window.sessionStorage.clear();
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
    'pwaDownloadsSheet', 'pwaSavedPanel', 'htmx',
  ]) delete window[key];
  vi.restoreAllMocks();
});

describe('opening a list', () => {
  it.each([
    ['places', 'favourite-sheet'],
    ['routes', 'route-sheet'],
    ['trips', 'trips-sheet'],
    ['observations', 'report-sheet'],
    ['downloads', 'map-downloads-sheet'],
  ])('opens Saved at %s, rising, and remembers it', async (choice, sheetId) => {
    await load();
    window.pwaSavedPanel.openAt(choice);
    expect($(sheetId).hidden).toBe(false);
    expect($(sheetId).hasAttribute('data-tab-open')).toBe(true);
    expect(window.pwaSavedPanel.isOpen()).toBe(true);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe(choice);
  });

  it('is shut once its sheet closes itself, by its × (SNOW-1517)', async () => {
    // Each sheet's header × is overlays.js's shared dismiss.
    await load();
    await import('../../static/js/overlays.js');
    $('route-sheet').setAttribute('data-overlay', '');
    window.pwaSavedPanel.openAt('routes');
    $('route-sheet').insertAdjacentHTML(
      'beforeend',
      '<button type="button" data-action="dismiss" aria-label="Close">×</button>',
    );
    $('route-sheet').querySelector('[data-action="dismiss"]').click();
    expect($('route-sheet').hidden).toBe(true);
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
  });

  it('switches in place from another list, with no entrance', async () => {
    await load();
    window.MapSheet = { handOff: vi.fn() };
    try {
      openPlaces();
      window.pwaSavedPanel.openAt('trips');
      expect($('favourite-sheet').hidden).toBe(false);
      await tick();
      expect(window.MapSheet.handOff).toHaveBeenCalled();
      expect($('favourite-sheet').hidden).toBe(true);
      expect($('trips-sheet').hidden).toBe(false);
      expect($('trips-sheet').hasAttribute('data-tab-open')).toBe(false);
    } finally {
      delete window.MapSheet;
    }
  });

  it('opens where it is asked whatever was remembered', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load();
    window.pwaSavedPanel.openAt('routes');
    expect($('route-sheet').hidden).toBe(false);
    expect($('map-downloads-sheet').hidden).toBe(true);
  });

  it('does not rise when told it is a switch from another panel', async () => {
    await load();
    window.pwaSavedPanel.open({ rise: false });
    expect($('favourite-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hasAttribute('data-tab-open')).toBe(false);
  });
});

describe('the remembered list', () => {
  it('reopens Saved on the list last chosen', async () => {
    await load();
    openRemembered();
    window.pwaSavedPanel.switchTo('observations');
    await tick();
    window.pwaSavedPanel.close();
    openRemembered();
    expect($('report-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it('remembers Trips', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'trips');
    await load();
    openRemembered();
    expect($('trips-sheet').hidden).toBe(false);
  });

  it('remembers Downloads', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load();
    openRemembered();
    expect($('map-downloads-sheet').hidden).toBe(false);
  });

  it('is Downloads for a visitor who left it there (SNOW-1518)', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load();
    openRemembered();
    expect($('map-downloads-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it('is Trips for a visitor who left it there (SNOW-1518)', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'trips');
    await load();
    openRemembered();
    expect($('trips-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it('is Places with nothing stored, or a value that is not a tab', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'nonsense');
    await load();
    openRemembered();
    expect($('favourite-sheet').hidden).toBe(false);
  });
});

describe('Saved › Downloads (SNOW-1518)', () => {
  it('opens from outside Saved on Downloads, rising, after the click', async () => {
    await load();
    window.pwaSavedPanel.switchTo('downloads');
    expect($('map-downloads-sheet').hidden).toBe(true);
    await tick();
    expect($('map-downloads-sheet').hidden).toBe(false);
    expect($('map-downloads-sheet').hasAttribute('data-tab-open')).toBe(true);
    expect($('favourite-sheet').hidden).toBe(true);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('downloads');
  });

  it('closes the sibling and opens Downloads in place, with no request', async () => {
    window.htmx = { ajax: vi.fn() };
    await load();
    openPlaces();
    window.MapSheet = { handOff: vi.fn() };
    window.pwaSavedPanel.switchTo('downloads');
    await tick();
    expect(window.MapSheet.handOff).toHaveBeenCalled();
    expect(window.pwaFavouritesSheet.close).toHaveBeenCalled();
    expect($('favourite-sheet').hidden).toBe(true);
    expect($('map-downloads-sheet').hidden).toBe(false);
    expect($('map-downloads-sheet').hasAttribute('data-tab-open')).toBe(false);
    expect(window.htmx.ajax).not.toHaveBeenCalled();
    delete window.MapSheet;
  });

  it('switches from Downloads to another tab', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load();
    openRemembered();
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect($('map-downloads-sheet').hidden).toBe(true);
    expect($('trips-sheet').hidden).toBe(false);
  });
});

describe('a switch of list', () => {
  it('closes one sheet as it opens its sibling, with no entrance', async () => {
    await load();
    openPlaces();
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect($('favourite-sheet').hidden).toBe(true);
    expect($('trips-sheet').hidden).toBe(false);
    expect($('trips-sheet').hasAttribute('data-tab-open')).toBe(false);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('trips');
  });

  it('switches from a data-saved-go control too', async () => {
    await load();
    window.pwaSavedPanel.openAt('trips');
    const item = document.createElement('button');
    item.setAttribute('data-saved-go', 'routes');
    $('trips-sheet').append(item);
    item.click();
    await tick();
    expect($('trips-sheet').hidden).toBe(true);
    expect($('route-sheet').hidden).toBe(false);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('routes');
  });

  it('hands the detent off before the old sheet closes (SNOW-1486)', async () => {
    const order = [];
    window.MapSheet = { handOff: vi.fn(() => order.push('handOff')) };
    try {
      await load();
      window.pwaFavouritesSheet.close.mockImplementation(() => {
        order.push('close');
        $('favourite-sheet').setAttribute('hidden', '');
      });
      openPlaces();
      window.pwaSavedPanel.switchTo('routes');
      await tick();
      expect(order).toEqual(['handOff', 'close']);
    } finally {
      delete window.MapSheet;
    }
  });

  it('keeps the detent across a switch with the real sheets (SNOW-1486)', async () => {
    vi.resetModules();
    await import('../../static/js/sheet_detents_core.js');
    await import('../../static/js/map_sheet.js');
    const handle = '<button type="button" data-sheet-handle aria-label="Resize panel"></button>';
    for (const id of ['favourite-sheet', 'route-sheet']) {
      const el = $(id);
      el.setAttribute('data-detents', 'half,full');
      el.setAttribute('data-detent-initial', 'half');
      el.setAttribute('data-sheet-card', '');
      el.setAttribute('data-overlay', '');
      el.innerHTML = handle;
    }
    const places = window.MapSheet.attach($('favourite-sheet'));
    const routes = window.MapSheet.attach($('route-sheet'));
    try {
      await load();
      window.pwaFavouritesSheet = places;
      window.pwaRoutesSheet = routes;
      openPlaces();
      expect($('favourite-sheet').getAttribute('data-detent')).toBe('half');
      $('favourite-sheet').querySelector('[data-sheet-handle]').click();
      expect($('favourite-sheet').getAttribute('data-detent')).toBe('full');
      window.pwaSavedPanel.switchTo('routes');
      await tick();
      expect($('favourite-sheet').hidden).toBe(true);
      expect($('route-sheet').getAttribute('data-detent')).toBe('full');
    } finally {
      places.close();
      routes.close();
      delete window.MapSheet;
      delete window.pwaSheetDetentsCore;
    }
  });

  it('ignores a value that is not a Saved list', async () => {
    await load();
    openPlaces();
    window.pwaSavedPanel.switchTo('settings');
    await tick();
    expect($('favourite-sheet').hidden).toBe(false);
  });
});

describe('a directly opened report form', () => {
  it('is not Saved', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    await tick();
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
  });

  it('gives way to Saved when Places opens', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    openPlaces();
    expect($('favourite-sheet').hidden).toBe(false);
  });
});

describe('the change event', () => {
  it('tells the tab bar when Saved opens and shuts', async () => {
    await load();
    const seen = [];
    const listener = (event) => seen.push(event.detail.open);
    document.addEventListener('snowdesk:saved-panel-change', listener);
    openPlaces();
    await tick();
    window.pwaSavedPanel.close();
    await tick();
    expect(seen).toEqual([true, false]);
  });
});

describe('a switch never shrinks the sheet (Hugo, 18 Nov 2026)', () => {
  /** Give a sheet a standing height, as layout would. */
  function stand(id, height) {
    vi.spyOn($(id), 'getBoundingClientRect').mockReturnValue({ height });
  }
  const floorOf = (id) => $(id).style.minHeight;

  it('holds the next tab at the height the last one stood at', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect($('trips-sheet').hidden).toBe(false);
    expect(floorOf('trips-sheet')).toBe('420px');
  });

  it('keeps the tallest height reached across several switches', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    window.pwaSavedPanel.switchTo('routes');
    await tick();
    stand('route-sheet', 300);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect(floorOf('trips-sheet')).toBe('420px');
  });

  it('never holds a tab past its own max-height', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 900);
    $('trips-sheet').style.maxHeight = '600px';
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect(floorOf('trips-sheet')).toBe('600px');
  });

  it('caps the height again when only the viewport height shrinks', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 500);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    expect(floorOf('trips-sheet')).toBe('500px');
    $('trips-sheet').style.maxHeight = '400px';
    window.dispatchEvent(new Event('resize'));
    expect(floorOf('trips-sheet')).toBe('400px');
  });

  it('lets the height go when Saved closes', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    window.pwaSavedPanel.close();
    await tick();
    expect(floorOf('trips-sheet')).toBe('');
    window.pwaSavedPanel.openAt('routes');
    await tick();
    expect(floorOf('route-sheet')).toBe('');
  });

  it('lets the height go when the reader drags the sheet', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    $('trips-sheet').setAttribute('data-sheet-dragging', '');
    await tick();
    expect(floorOf('trips-sheet')).toBe('');
  });

  it('lets the height go when the handle steps the detent', async () => {
    await load();
    // As map_sheet.js does: the detent is written inside the open.
    const opening = window.pwaTripsSheet.open;
    window.pwaTripsSheet.open = vi.fn(() => {
      opening();
      $('trips-sheet').setAttribute('data-detent', 'half');
    });
    openRemembered();
    $('favourite-sheet').setAttribute('data-detent', 'half');
    stand('favourite-sheet', 420);
    window.pwaSavedPanel.switchTo('trips');
    await tick();
    await tick();
    expect(floorOf('trips-sheet')).toBe('420px');
    $('trips-sheet').setAttribute('data-detent', 'peek');
    await tick();
    expect(floorOf('trips-sheet')).toBe('');
  });
});
