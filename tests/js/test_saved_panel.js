/*
 * tests/js/test_saved_panel.js — Saved, the one panel of the five sheets,
 * on every screen (static/js/saved_panel.js, SNOW-1481; Downloads the
 * fifth since SNOW-1518).
 *
 * The module against the Saved rail's five roundels and the five sheets,
 * with each sheet's controller stubbed — the sheets' own behaviour is
 * tested beside each one, and the tab bar's use of this module in
 * tests/js/test_app_tabbar.js. Pinned here:
 *   - each rail roundel opens Saved at its own tab (`openAt`, SNOW-1520),
 *     in place from another tab, and a tap on the inverted one closes it;
 *     the binoculars instead start a new observation
 *     (`pwaReportSheet.openForm()`, SNOW-1578), closing Saved first, and
 *     the Observations tab still shows the list;
 *     `aria-expanded` follows whichever of the five sheets is open, however
 *     it opened or closed, its × included (SNOW-1517);
 *   - Saved opens on the tab last chosen, Places at first, signed in or
 *     out (SNOW-1518);
 *   - `switchTo('downloads')` opens Saved › Downloads from outside Saved,
 *     and switches to it in place from another tab, with no request;
 *   - a Saved tab (`saved-tab` radios) and `data-saved-go` close one sheet
 *     as they open its sibling, with no entrance mark, at the same detent
 *     on a phone (SNOW-1486); a first open rises;
 *   - the report sheet holding a directly opened report form is not Saved;
 *   - the roundel for the Saved tab on show is the one `aria-expanded`, and
 *     a switch moves it: one roundel per tab (SNOW-1520), the binoculars
 *     for a direct report form too (SNOW-1516);
 *   - a tab switch never shrinks the sheet: the tallest height reached is
 *     the next tab's min-height until Saved closes or the reader moves it
 *     (Hugo, 18 Nov 2026).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const MARKUP = `
  <div id="map-saved-rail">
    <button id="favourite-add-btn" data-saved-choice="places" data-favourites-eligible="true" aria-expanded="false"></button>
    <button id="route-add-btn" data-saved-choice="routes" aria-expanded="false"></button>
    <button id="trips-btn" data-saved-choice="trips" aria-expanded="false"></button>
    <button id="report-btn" data-saved-choice="observations" aria-expanded="false"></button>
    <button id="map-custom-download-control" data-saved-choice="downloads" aria-expanded="false"></button>
  </div>
  <div id="favourite-sheet" hidden></div>
  <div id="route-sheet" hidden></div>
  <div id="trips-sheet" hidden></div>
  <div id="report-sheet" hidden></div>
  <div id="map-downloads-sheet" hidden></div>`;

const $ = (id) => document.getElementById(id);
/** The Places roundel, which carries the favourites configuration. */
const star = () => $('favourite-add-btn');
/** The rail roundel for one Saved choice. */
const roundel = (choice) => document.querySelector(`[data-saved-choice="${choice}"]`);
/** Open Saved on the remembered tab, as the tab bar's Saved does. */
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
 *
 * @param {{signedIn?: boolean}} opts
 */
async function load({ signedIn = true } = {}) {
  star().setAttribute('data-favourites-eligible', String(signedIn));
  window.pwaFavouritesSheet = panel('favourite-sheet');
  window.pwaRoutesSheet = panel('route-sheet');
  window.pwaReportSheet = reportPanel();
  // SNOW-1518: the trips sheet renders for every reader.
  window.pwaTripsSheet = panel('trips-sheet');
  window.pwaDownloadsSheet = panel('map-downloads-sheet');
  vi.resetModules();
  await import('../../static/js/saved_panel.js');
}

/** Put a tab row in `sheetId` and choose `value`. */
function choose(sheetId, value) {
  const input = document.createElement('input');
  input.type = 'radio';
  input.name = 'saved-tab';
  input.value = value;
  $(sheetId).append(input);
  input.checked = true;
  input.dispatchEvent(new Event('change', { bubbles: true }));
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

describe('a rail roundel (SNOW-1520)', () => {
  it('opens Saved on Places and is expanded', async () => {
    await load();
    star().click();
    expect($('favourite-sheet').hidden).toBe(false);
    await tick();
    expect(star().getAttribute('aria-expanded')).toBe('true');
    expect(window.pwaSavedPanel.isOpen()).toBe(true);
  });

  it('closes Saved on a second tap', async () => {
    await load();
    star().click();
    star().click();
    expect($('favourite-sheet').hidden).toBe(true);
    await tick();
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });

  it('closes on the sheet\'s ×, whichever tab is showing (SNOW-1517)', async () => {
    // On a phone Saved is the bottom card over the star, so × is the way
    // out: each sheet's header × is overlays.js's shared dismiss.
    await load();
    await import('../../static/js/overlays.js');
    for (const id of ['favourite-sheet', 'route-sheet', 'trips-sheet', 'report-sheet']) {
      $(id).setAttribute('data-overlay', '');
    }
    star().click();
    choose('favourite-sheet', 'routes');
    await tick();
    expect($('route-sheet').hidden).toBe(false);
    $('route-sheet').insertAdjacentHTML(
      'beforeend',
      '<button type="button" data-action="dismiss" aria-label="Close">×</button>',
    );

    $('route-sheet').querySelector('[data-action="dismiss"]').click();
    await tick();

    expect($('route-sheet').hidden).toBe(true);
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
    expect($('route-add-btn').getAttribute('aria-expanded')).toBe('false');
  });

  it('follows a sheet closed from elsewhere', async () => {
    await load();
    star().click();
    await tick();
    window.pwaFavouritesSheet.close();
    await tick();
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });

  it('closes whichever Saved tab is showing, from that tab\'s roundel', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'routes');
    await tick();
    roundel('routes').click();
    expect($('route-sheet').hidden).toBe(true);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it.each([
    ['places', 'favourite-sheet'],
    ['routes', 'route-sheet'],
    ['trips', 'trips-sheet'],
    ['downloads', 'map-downloads-sheet'],
  ])('opens Saved at %s, rising, and remembers it', async (choice, sheetId) => {
    await load();
    roundel(choice).click();
    expect($(sheetId).hidden).toBe(false);
    expect($(sheetId).hasAttribute('data-tab-open')).toBe(true);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe(choice);
    await tick();
    expect(expanded()).toEqual([roundel(choice).id]);
  });

  it('switches in place from another tab, with no entrance', async () => {
    await load();
    window.MapSheet = { handOff: vi.fn() };
    try {
      star().click();
      roundel('trips').click();
      expect($('favourite-sheet').hidden).toBe(false);
      await tick();
      expect(window.MapSheet.handOff).toHaveBeenCalled();
      expect($('favourite-sheet').hidden).toBe(true);
      expect($('trips-sheet').hidden).toBe(false);
      expect($('trips-sheet').hasAttribute('data-tab-open')).toBe(false);
      await tick();
      expect(expanded()).toEqual(['trips-btn']);
    } finally {
      delete window.MapSheet;
    }
  });

  it('opens on its own tab whatever was remembered', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load();
    roundel('routes').click();
    expect($('route-sheet').hidden).toBe(false);
    expect($('map-downloads-sheet').hidden).toBe(true);
  });

  it('closes a direct report form from the lit binoculars', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    await tick();
    expect(expanded()).toEqual(['report-btn']);
    roundel('observations').click();
    expect($('report-sheet').hidden).toBe(true);
    expect(window.pwaReportSheet.close).toHaveBeenCalled();
  });

  it('rises in on a first open', async () => {
    await load();
    star().click();
    expect($('favourite-sheet').hasAttribute('data-tab-open')).toBe(true);
  });

  it('does not rise when told it is a switch from another panel', async () => {
    await load();
    window.pwaSavedPanel.open({ rise: false });
    expect($('favourite-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hasAttribute('data-tab-open')).toBe(false);
  });
});

describe('the binoculars (SNOW-1578)', () => {
  it('start a new observation, not Saved › Observations', async () => {
    await load();
    roundel('observations').click();
    await tick();
    expect(window.pwaReportSheet.openForm).toHaveBeenCalledOnce();
    expect(window.pwaReportSheet.openForm).toHaveBeenCalledWith();
    expect(window.pwaReportSheet.open).not.toHaveBeenCalled();
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBeNull();
  });

  it('ask for the form after the click, so no overlay reads it as outside', async () => {
    await load();
    roundel('observations').click();
    expect(window.pwaReportSheet.openForm).not.toHaveBeenCalled();
    await tick();
    expect(window.pwaReportSheet.openForm).toHaveBeenCalledOnce();
  });

  it('close Saved on Places as they open the form', async () => {
    await load();
    star().click();
    expect($('favourite-sheet').hidden).toBe(false);
    roundel('observations').click();
    expect($('favourite-sheet').hidden).toBe(true);
    await tick();
    expect(window.pwaReportSheet.openForm).toHaveBeenCalledOnce();
    expect($('report-sheet').hidden).toBe(false);
    await tick();
    expect(expanded()).toEqual(['report-btn']);
  });

  it('are lit over the form, and a second tap closes it', async () => {
    await load();
    roundel('observations').click();
    await tick();
    await tick();
    expect(roundel('observations').getAttribute('aria-expanded')).toBe('true');
    roundel('observations').click();
    await tick();
    expect($('report-sheet').hidden).toBe(true);
    expect(window.pwaReportSheet.close).toHaveBeenCalled();
    expect(window.pwaReportSheet.openForm).toHaveBeenCalledOnce();
    await tick();
    expect(roundel('observations').getAttribute('aria-expanded')).toBe('false');
  });

  it('close Saved › Observations when it is the tab on show', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'observations');
    await tick();
    expect($('report-sheet').hidden).toBe(false);
    roundel('observations').click();
    await tick();
    expect($('report-sheet').hidden).toBe(true);
    expect(window.pwaReportSheet.openForm).not.toHaveBeenCalled();
  });

  it('leave the Observations tab showing the list', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'observations');
    await tick();
    expect($('report-sheet').hidden).toBe(false);
    expect($('report-sheet').hasAttribute('data-report-direct')).toBe(false);
    expect(window.pwaReportSheet.open).toHaveBeenCalledOnce();
    expect(window.pwaReportSheet.openForm).not.toHaveBeenCalled();
  });
});

describe('the remembered tab', () => {
  it('reopens Saved on the tab last chosen', async () => {
    await load();
    openRemembered();
    choose('favourite-sheet', 'observations');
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

  it('is Downloads for a signed-out visitor who left it there (SNOW-1518)', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'downloads');
    await load({ signedIn: false });
    openRemembered();
    expect($('map-downloads-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it('is Trips for a signed-out visitor who left it there (SNOW-1518)', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'trips');
    await load({ signedIn: false });
    openRemembered();
    expect($('trips-sheet').hidden).toBe(false);
    expect($('favourite-sheet').hidden).toBe(true);
  });

  it('is Places with nothing stored, or a value that is not a tab', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'nonsense');
    await load({ signedIn: false });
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
    star().click();
    window.MapSheet = { handOff: vi.fn() };
    choose('favourite-sheet', 'downloads');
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
    choose('map-downloads-sheet', 'trips');
    await tick();
    expect($('map-downloads-sheet').hidden).toBe(true);
    expect($('trips-sheet').hidden).toBe(false);
  });

  it('the frame closes Saved over Downloads', async () => {
    await load();
    window.pwaSavedPanel.switchTo('downloads');
    await tick();
    roundel('downloads').click();
    expect($('map-downloads-sheet').hidden).toBe(true);
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
  });
});

describe('a Saved tab', () => {
  it('closes one sheet as it opens its sibling, with no entrance', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'trips');
    await tick();
    expect($('favourite-sheet').hidden).toBe(true);
    expect($('trips-sheet').hidden).toBe(false);
    expect($('trips-sheet').hasAttribute('data-tab-open')).toBe(false);
    expect(roundel('trips').getAttribute('aria-expanded')).toBe('true');
    expect(window.sessionStorage.getItem('snowdesk:app-tab-saved')).toBe('trips');
  });

  it('switches from a data-saved-go control too', async () => {
    await load();
    roundel('trips').click();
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
      star().click();
      choose('favourite-sheet', 'routes');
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
    // The star opens Saved itself, so its click is not one outside to close on.
    const places = window.MapSheet.attach($('favourite-sheet'), { triggerSelector: '#favourite-add-btn' });
    const routes = window.MapSheet.attach($('route-sheet'), { triggerSelector: '#favourite-add-btn' });
    try {
      await load();
      window.pwaFavouritesSheet = places;
      window.pwaRoutesSheet = routes;
      star().click();
      expect($('favourite-sheet').getAttribute('data-detent')).toBe('half');
      $('favourite-sheet').querySelector('[data-sheet-handle]').click();
      expect($('favourite-sheet').getAttribute('data-detent')).toBe('full');
      choose('favourite-sheet', 'routes');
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

  it('ignores a value that is not a Saved tab', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'settings');
    await tick();
    expect($('favourite-sheet').hidden).toBe(false);
  });
});

describe('a directly opened report form', () => {
  it('is not Saved, so Places stays unlit over it', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    await tick();
    expect(window.pwaSavedPanel.isOpen()).toBe(false);
    expect(star().getAttribute('aria-expanded')).toBe('false');
  });

  it('lights the binoculars, whose sheet it is (SNOW-1516)', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    await tick();
    expect(expanded()).toEqual(['report-btn']);
    window.pwaReportSheet.close();
    await tick();
    expect(expanded()).toEqual([]);
  });

  it('gives way to Saved when Places is tapped', async () => {
    await load();
    $('report-sheet').setAttribute('data-report-direct', '');
    $('report-sheet').removeAttribute('hidden');
    star().click();
    expect($('favourite-sheet').hidden).toBe(false);
  });
});

/** @returns {string[]} The ids of the Saved roundels marked expanded. */
function expanded() {
  return ['favourite-add-btn', 'route-add-btn', 'trips-btn', 'report-btn', 'map-custom-download-control'].filter(
    (id) => $(id).getAttribute('aria-expanded') === 'true',
  );
}

describe('the roundel for the tab on show (SNOW-1516)', () => {
  it('is none while Saved is shut', async () => {
    await load();
    expect(expanded()).toEqual([]);
  });

  it('is Places for Places', async () => {
    await load();
    star().click();
    await tick();
    expect(expanded()).toEqual(['favourite-add-btn']);
  });

  it('is Trips for Trips', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'trips');
    await load();
    openRemembered();
    await tick();
    expect(expanded()).toEqual(['trips-btn']);
  });

  it('moves to Routes, Trips, the binoculars and the frame as the tab switches', async () => {
    await load();
    star().click();
    choose('favourite-sheet', 'routes');
    await tick();
    await tick();
    expect(expanded()).toEqual(['route-add-btn']);

    choose('route-sheet', 'trips');
    await tick();
    await tick();
    expect(expanded()).toEqual(['trips-btn']);

    choose('trips-sheet', 'observations');
    await tick();
    await tick();
    expect(expanded()).toEqual(['report-btn']);

    choose('report-sheet', 'downloads');
    await tick();
    await tick();
    expect(expanded()).toEqual(['map-custom-download-control']);

    choose('map-downloads-sheet', 'places');
    await tick();
    await tick();
    expect(expanded()).toEqual(['favourite-add-btn']);
  });

  it('is the frame for Downloads, and only it (SNOW-1518)', async () => {
    await load();
    window.pwaSavedPanel.switchTo('downloads');
    await tick();
    await tick();
    expect(expanded()).toEqual(['map-custom-download-control']);
    window.pwaSavedPanel.close();
    await tick();
    expect(expanded()).toEqual([]);
  });

  it('goes out when Saved closes', async () => {
    window.sessionStorage.setItem('snowdesk:app-tab-saved', 'routes');
    await load();
    openRemembered();
    await tick();
    expect(expanded()).toEqual(['route-add-btn']);
    roundel('routes').click();
    await tick();
    expect(expanded()).toEqual([]);
  });
});

describe('the change event', () => {
  it('tells the tab bar when Saved opens and shuts', async () => {
    await load();
    const seen = [];
    const listener = (event) => seen.push(event.detail.open);
    document.addEventListener('snowdesk:saved-panel-change', listener);
    star().click();
    await tick();
    star().click();
    await tick();
    expect(seen).toEqual([true, false]);
  });
});

describe('a tab switch never shrinks the sheet (Hugo, 18 Nov 2026)', () => {
  /** Give a sheet a standing height, as layout would. */
  function stand(id, height) {
    vi.spyOn($(id), 'getBoundingClientRect').mockReturnValue({ height });
  }
  const floorOf = (id) => $(id).style.minHeight;

  it('holds the next tab at the height the last one stood at', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    choose('favourite-sheet', 'trips');
    await tick();
    expect($('trips-sheet').hidden).toBe(false);
    expect(floorOf('trips-sheet')).toBe('420px');
  });

  it('keeps the tallest height reached across several switches', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 420);
    choose('favourite-sheet', 'routes');
    await tick();
    stand('route-sheet', 300);
    choose('route-sheet', 'trips');
    await tick();
    expect(floorOf('trips-sheet')).toBe('420px');
  });

  it('never holds a tab past its own max-height', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 900);
    $('trips-sheet').style.maxHeight = '600px';
    choose('favourite-sheet', 'trips');
    await tick();
    expect(floorOf('trips-sheet')).toBe('600px');
  });

  it('caps the height again when only the viewport height shrinks', async () => {
    await load();
    openRemembered();
    stand('favourite-sheet', 500);
    choose('favourite-sheet', 'trips');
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
    choose('favourite-sheet', 'trips');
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
    choose('favourite-sheet', 'trips');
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
    choose('favourite-sheet', 'trips');
    await tick();
    await tick();
    expect(floorOf('trips-sheet')).toBe('420px');
    $('trips-sheet').setAttribute('data-detent', 'peek');
    await tick();
    expect(floorOf('trips-sheet')).toBe('');
  });
});
