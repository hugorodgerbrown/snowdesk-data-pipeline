/*
 * tests/js/test_trips_panel.js — Vitest DOM tests for the installed phone
 * app's Saved → Trips sheet (static/js/trips_panel.js, SNOW-1479).
 *
 * What is worth asserting, and why:
 *
 *   - the rows come from trips:panel_list over HTMX, on EVERY open, into a
 *     body re-cloned from #trips-sheet-template, so a closed sheet keeps no
 *     stale row; what the rows contain (order, the organiser's menu, the
 *     participant's bare row) is asserted server-side, in
 *     tests/trips/test_panel_views.py;
 *   - a failed load says so, never "no trips yet", which would be a wrong
 *     statement about the reader's own data;
 *   - Share mints the trip's link at the uuid on the control, from the URL
 *     template on the rows container, and only the clipboard and failure
 *     outcomes speak;
 *   - Rename hands row_rename_commit.js the trips:rename template with
 *     ``__UUID__`` in it, and the row's own uuid attribute;
 *   - a Delete that swapped its row out re-reads the list, whose empty state
 *     only a fresh response carries;
 *   - a row's name is a plain link to the trip's page, which this module
 *     leaves alone (SNOW-1570);
 *   - a plain click on a row's View on the map opens the trip ON THE MAP
 *     through window.pwaTripOpener with the item's uuid, closes the sheet
 *     and does not navigate; a modified click, or no opener, is the link's
 *     own; a trip that cannot be read says so (SNOW-1570);
 *   - a row's Add observation (a menu item) closes the sheet, opens the trip on the map with its panel and
 *     starts the panel's Add observation (window.pwaRouteRail
 *     .addObservation); a trip that cannot be read says so and starts
 *     nothing (Hugo, 2026-11-26);
 *   - the bridge, window.pwaTripsSheet, is frozen and opens and closes;
 *   - the header's + opens a picker of the reader's own routes, read from
 *     routes:geojson on every open: one link per route to
 *     trips:new?route=<uuid> with its name and meta line (pending shares,
 *     which carry no uuid, skipped); no routes, one item to the Routes tab
 *     (data-saved-go="routes"); a failed read, one line saying so.
 *   - SNOW-1563, Trip notes: the menu's Upload GPX opens its form's file
 *     picker; Add trip notes opens the Trip notes sheet on trips:notes; the
 *     Notes draft is kept in sessionStorage by the trip's uuid and put back
 *     on the next open, and Cancel and Save forget it; + Add observation
 *     opens the report flow for the trip, framed on the trip's box
 *     (data-trip-bounds), cancelling the placing comes back to the notes,
 *     and the report sheet closing
 *     opens the Trip notes sheet again, its draft restored; a queued report
 *     replaying later (snowdesk:reports-changed) reads the open sheet again,
 *     draft kept, and asks the map to read the trip again, and with the
 *     sheet closed leaves the sheet alone.
 *   - SNOW-1569: nothing closes a plan, so the open list is read again on
 *     each of trip-notes-saved, snowdesk:trip-observations-changed and
 *     trip-line-changed, the events that may turn a plan into a trip or
 *     back; a closed sheet reads nothing.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/row_removed.js';
import '../../static/js/map_sheet.js';
import '../../static/js/i18n_strings.js';
import '../../static/js/route_rail_core.js';
import '../../static/js/overflow_menu.js';

const ZERO = '00000000-0000-0000-0000-000000000000';
const UUID = '11111111-2222-3333-4444-555555555555';
const LIST_URL = '/trips/partials/list/';
const ROUTES_URL = '/routes/routes.geojson';
const NEW_URL = '/trips/new/';

document.body.innerHTML = `
  <div id="trips-sheet" hidden></div>
  <div id="trip-notes-sheet" hidden></div>
  <div id="report-sheet" hidden></div>
  <div id="map-sheet-toast" class="hidden"><span data-toast-body></span></div>
  <input type="hidden" name="csrfmiddlewaretoken" value="tok">
  <template id="trips-strings-template">
    <span data-string="picker-empty">Add a route first</span>
    <span data-string="picker-error">Your routes couldn't be loaded.</span>
  </template>
  <template id="trips-route-picker-item-template">
    <a role="menuitem" data-trip-route-picker-item>
      <span data-trip-route-picker-name></span>
      <span data-trip-route-picker-meta></span>
    </a>
  </template>
  <template id="trips-sheet-template">
    <div>
      <div data-overflow-menu>
        <button type="button" data-overflow-trigger aria-label="Plan a trip"></button>
        <ul role="menu" hidden>
          <li role="none"><p>Plan a trip from</p></li>
          <li role="none" data-trip-route-picker-items
              data-routes-url="${ROUTES_URL}"
              data-trip-new-url="${NEW_URL}"></li>
        </ul>
      </div>
      <div data-trips-rows
           data-trips-url="${LIST_URL}"
           data-trips-share-url-template="/trips/${ZERO}/share/"
           data-trips-track-share-url-template="/trips/${ZERO}/track-share/"
           data-trips-rename-url-template="/trips/partials/${ZERO}/rename/">
        <p>Loading your trips…</p>
      </div>
    </div>
  </template>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/trips_panel.js');

const sheet = document.getElementById('trips-sheet');
const rows = () => sheet.querySelector('[data-trips-rows]');
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  globalThis.htmx.ajax.mockClear();
});

afterEach(() => {
  if (window.pwaTripsSheet.isOpen()) window.pwaTripsSheet.close();
  delete window.pwaShare;
  delete window.pwaRowRenameCommit;
  vi.restoreAllMocks();
});

describe('opening the sheet', () => {
  it('loads the rows from trips:panel_list into the rows container', () => {
    window.pwaTripsSheet.open();

    expect(sheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    const [method, url, opts] = globalThis.htmx.ajax.mock.calls[0];
    expect(method).toBe('GET');
    expect(url).toBe(LIST_URL);
    expect(opts.target).toBe(rows());
    expect(opts.swap).toBe('innerHTML');
  });

  it('re-clones the body and re-reads the list on every open', () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = '<div id="stale-row"></div>';
    window.pwaTripsSheet.close();

    window.pwaTripsSheet.open();

    expect(document.getElementById('stale-row')).toBeNull();
    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(2);
  });
});

describe('a list load that fails', () => {
  it('says so, rather than claiming there are no trips', () => {
    window.pwaTripsSheet.open();

    document.dispatchEvent(
      new CustomEvent('htmx:responseError', { detail: { target: rows() } }),
    );

    expect(rows().textContent).toContain("Your trips couldn't be loaded");
  });

  it('ignores a failure aimed at some other target', () => {
    window.pwaTripsSheet.open();

    document.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { target: document.body } }),
    );

    expect(rows().textContent).toContain('Loading your trips');
  });
});

describe("an organiser's Share", () => {
  it("mints the link at the row's uuid and hands it to the share sheet", async () => {
    const createShare = vi.fn(() => Promise.resolve('https://x.test/t/abc'));
    const shareOrCopy = vi.fn(() => Promise.resolve('shared'));
    window.pwaShare = { createShare, shareOrCopy };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button data-trip-panel-share="${UUID}">Share</button>`;

    rows().querySelector('[data-trip-panel-share]').click();
    await settle();

    expect(createShare).toHaveBeenCalledWith(`/trips/${UUID}/share/`, 'tok');
    expect(shareOrCopy).toHaveBeenCalledWith('https://x.test/t/abc');
  });

  it('says so when the link was copied instead', async () => {
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaShare = {
      createShare: () => Promise.resolve('https://x.test/t/abc'),
      shareOrCopy: () => Promise.resolve('copied'),
    };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button data-trip-panel-share="${UUID}">Share</button>`;

    rows().querySelector('[data-trip-panel-share]').click();
    await settle();

    expect(toast).toHaveBeenCalledWith('Link copied.');
  });

  it('says so when minting the link fails', async () => {
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaShare = {
      createShare: () => Promise.reject(new Error('offline')),
      shareOrCopy: vi.fn(),
    };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button data-trip-panel-share="${UUID}">Share</button>`;

    rows().querySelector('[data-trip-panel-share]').click();
    await settle();

    expect(window.pwaShare.shareOrCopy).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith("That couldn't be shared. Try again.");
  });
});

describe("a recorded trip's Share track (SNOW-1572)", () => {
  /** A recorded trip's two share items, as the row menu renders them. */
  const ITEMS = `
    <button data-trip-panel-share="${UUID}">Share trip</button>
    <button data-trip-panel-track-share="${UUID}">Share track</button>`;

  it("mints the track's link at the row's uuid and hands it to the sheet", async () => {
    const createShare = vi.fn(() => Promise.resolve('https://gpx.test/t/abc/'));
    const shareOrCopy = vi.fn(() => Promise.resolve('shared'));
    window.pwaShare = { createShare, shareOrCopy };
    window.pwaTripsSheet.open();
    rows().innerHTML = ITEMS;

    rows().querySelector('[data-trip-panel-track-share]').click();
    await settle();

    expect(createShare).toHaveBeenCalledWith(`/trips/${UUID}/track-share/`, 'tok');
    expect(shareOrCopy).toHaveBeenCalledWith('https://gpx.test/t/abc/');
  });

  it("leaves Share trip on the trip's own link", async () => {
    const createShare = vi.fn(() => Promise.resolve('https://x.test/trips/s/abc/'));
    window.pwaShare = { createShare, shareOrCopy: () => Promise.resolve('shared') };
    window.pwaTripsSheet.open();
    rows().innerHTML = ITEMS;

    rows().querySelector('[data-trip-panel-share]').click();
    await settle();

    expect(createShare).toHaveBeenCalledTimes(1);
    expect(createShare).toHaveBeenCalledWith(`/trips/${UUID}/share/`, 'tok');
  });

  it('says so when the track link was copied, or could not be made', async () => {
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaShare = {
      createShare: () => Promise.resolve('https://gpx.test/t/abc/'),
      shareOrCopy: () => Promise.resolve('copied'),
    };
    window.pwaTripsSheet.open();
    rows().innerHTML = ITEMS;
    rows().querySelector('[data-trip-panel-track-share]').click();
    await settle();
    expect(toast).toHaveBeenCalledWith('Link copied.');

    window.pwaShare = {
      createShare: () => Promise.reject(new Error('offline')),
      shareOrCopy: vi.fn(),
    };
    rows().querySelector('[data-trip-panel-track-share]').click();
    await settle();
    expect(toast).toHaveBeenCalledWith("That couldn't be shared. Try again.");
  });
});

describe("a row's name opens the trip's page (SNOW-1570)", () => {
  afterEach(() => {
    delete window.pwaTripOpener;
  });

  it('is left to the link, even with an opener', () => {
    const open = vi.fn(() => Promise.resolve(true));
    window.pwaTripOpener = { open };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<a href="/trips/${UUID}/" data-row-label>Mont Fort</a>`;
    let taken = null;
    document.addEventListener('click', (e) => {
      taken = e.defaultPrevented;
      e.preventDefault();
    }, { once: true });

    rows().querySelector('a[data-row-label]').dispatchEvent(
      new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }),
    );

    expect(taken).toBe(false);
    expect(open).not.toHaveBeenCalled();
    expect(window.pwaTripsSheet.isOpen()).toBe(true);
  });
});

describe("a row's View on the map opens the trip on the map (SNOW-1570)", () => {
  const rowLink = () => {
    rows().innerHTML = `<ul role="menu"><li role="none"><a role="menuitem" href="/map/?trip=${UUID}" data-trip-panel-view="${UUID}">View on the map</a></li></ul>`;
    return rows().querySelector('a[data-trip-panel-view]');
  };
  // Whether the module took the click, read once it has bubbled past the
  // sheet; the default is then stopped, because jsdom cannot navigate.
  const press = (link, init = {}) => {
    const event = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0, ...init });
    let taken = null;
    document.addEventListener('click', (e) => {
      taken = e.defaultPrevented;
      e.preventDefault();
    }, { once: true });
    link.dispatchEvent(event);
    return { defaultPrevented: taken };
  };

  afterEach(() => {
    delete window.pwaTripOpener;
  });

  it("asks the map for the trip at the item's uuid, with no navigation", async () => {
    const open = vi.fn(() => Promise.resolve(true));
    window.pwaTripOpener = { open };
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaTripsSheet.open();

    const event = press(rowLink());
    await settle();

    expect(event.defaultPrevented).toBe(true);
    expect(open).toHaveBeenCalledWith(UUID);
    // Closed, so the line is not drawn behind the sheet on a phone.
    expect(window.pwaTripsSheet.isOpen()).toBe(false);
    expect(toast).not.toHaveBeenCalled();
  });

  it('says so when the trip could not be read', async () => {
    window.pwaTripOpener = { open: () => Promise.resolve(false) };
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaTripsSheet.open();

    press(rowLink());
    await settle();

    expect(toast).toHaveBeenCalledWith("That trip couldn't be opened — check your connection.");
  });

  it('leaves a modified click to the link: a new tab or window', () => {
    const open = vi.fn(() => Promise.resolve(true));
    window.pwaTripOpener = { open };
    window.pwaTripsSheet.open();

    for (const init of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { button: 1 }]) {
      expect(press(rowLink(), init).defaultPrevented).toBe(false);
    }
    expect(open).not.toHaveBeenCalled();
  });

  it('follows the link while the map has no opener', () => {
    window.pwaTripsSheet.open();

    expect(press(rowLink()).defaultPrevented).toBe(false);
    expect(window.pwaTripsSheet.isOpen()).toBe(true);
  });
});

describe("a row's Add observation (Hugo, 2026-11-26)", () => {
  const control = () => {
    rows().innerHTML = `<ul role="menu"><li role="none"><button type="button" role="menuitem" data-trip-panel-observe="${UUID}">Add observation</button></li></ul>`;
    return rows().querySelector('[data-trip-panel-observe]');
  };

  afterEach(() => {
    delete window.pwaTripOpener;
    delete window.pwaRouteRail;
  });

  it("opens the trip on the map, then its panel's Add observation", async () => {
    const open = vi.fn(() => Promise.resolve(true));
    const addObservation = vi.fn(() => true);
    window.pwaTripOpener = { open };
    window.pwaRouteRail = { addObservation };
    window.pwaTripsSheet.open();

    control().click();
    await settle();

    expect(window.pwaTripsSheet.isOpen()).toBe(false);
    expect(open).toHaveBeenCalledWith(UUID);
    expect(addObservation).toHaveBeenCalledTimes(1);
  });

  it('says so, and starts nothing, when the trip could not be read', async () => {
    const addObservation = vi.fn();
    window.pwaTripOpener = { open: () => Promise.resolve(false) };
    window.pwaRouteRail = { addObservation };
    const toast = vi.spyOn(window.MapSheet, 'toast');
    window.pwaTripsSheet.open();

    control().click();
    await settle();

    expect(addObservation).not.toHaveBeenCalled();
    expect(toast).toHaveBeenCalledWith("That trip couldn't be opened — check your connection.");
  });
});

describe("an organiser's Rename", () => {
  it('hands the inline editor the trips:rename template and the uuid hook', () => {
    const handleClick = vi.fn(() => true);
    window.pwaRowRenameCommit = { handleClick };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button data-row-rename data-trip-rename="${UUID}">Rename</button>`;

    rows().querySelector('[data-trip-rename]').click();

    expect(handleClick).toHaveBeenCalledTimes(1);
    const options = handleClick.mock.calls[0][1];
    expect(options.uuidAttribute).toBe('data-trip-rename');
    expect(options.urlTemplate).toBe('/trips/partials/__UUID__/rename/');
    expect(options.csrfToken()).toBe('tok');
  });

  it('re-reads the list once the new name is saved', () => {
    const handleClick = vi.fn((_event, options) => {
      options.onCommitted();
      return true;
    });
    window.pwaRowRenameCommit = { handleClick };
    window.pwaTripsSheet.open();
    globalThis.htmx.ajax.mockClear();
    rows().innerHTML = `<button data-row-rename data-trip-rename="${UUID}">Rename</button>`;

    rows().querySelector('[data-trip-rename]').click();

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });
});

describe("an organiser's Delete", () => {
  it('re-reads the list once the row has swapped out', () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = '<form data-row-remove id="delete"></form>';
    globalThis.htmx.ajax.mockClear();
    const xhr = {};
    const form = document.getElementById('delete');

    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { detail: { xhr, elt: form } }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr, elt: form, successful: true } }),
    );

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });
});

describe('a change to the reader\'s trips is announced (SNOW-1731)', () => {
  // map.js redraws every trip's line on it, and Saved → Routes re-reads
  // its list: each trip is a line in both.
  let heard;
  const listen = () => { heard += 1; };

  beforeEach(() => {
    heard = 0;
    document.addEventListener('snowdesk:trips-changed', listen);
  });

  afterEach(() => {
    document.removeEventListener('snowdesk:trips-changed', listen);
  });

  /** Fire htmx's afterRequest for `elt`. */
  function answered(elt, successful) {
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr: {}, elt, successful } }),
    );
  }

  it('after a rename is saved', () => {
    window.pwaRowRenameCommit = {
      handleClick: vi.fn((_event, options) => {
        options.onCommitted();
        return true;
      }),
    };
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button data-row-rename data-trip-rename="${UUID}">Rename</button>`;

    rows().querySelector('[data-trip-rename]').click();

    expect(heard).toBe(1);
  });

  it('after a delete has swapped its row out', () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = '<form data-row-remove id="delete"></form>';
    const xhr = {};
    const form = document.getElementById('delete');
    document.dispatchEvent(new CustomEvent('htmx:beforeRequest', { detail: { xhr, elt: form } }));
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr, elt: form, successful: true } }),
    );

    expect(heard).toBe(1);
  });

  it('not after an upload, which trips:upload announces itself', () => {
    // trips:upload answers HX-Trigger: trip-line-changed, which map.js and
    // Saved → Routes read on; a second event would have each read twice.
    document.body.insertAdjacentHTML(
      'beforeend',
      '<form data-trip-upload-form id="upload-1731" hx-swap="none"></form>',
    );
    const form = document.getElementById('upload-1731');

    answered(form, false);
    answered(form, true);
    expect(heard).toBe(0);
    form.remove();
  });

  it('after Add to has added a recording to a plan', () => {
    document.body.insertAdjacentHTML(
      'beforeend',
      '<div data-trip-add-to><button id="add-to-1731"></button></div>',
    );
    const button = document.getElementById('add-to-1731');

    answered(button, true);

    expect(heard).toBe(1);
    button.parentElement.remove();
  });
});

describe('a plan becoming a trip, or back (SNOW-1569)', () => {
  it.each(['trip-notes-saved', 'snowdesk:trip-observations-changed', 'trip-line-changed'])(
    're-reads the open list on %s',
    (name) => {
      window.pwaTripsSheet.open();
      globalThis.htmx.ajax.mockClear();

      document.dispatchEvent(new CustomEvent(name, { detail: { trip: UUID } }));

      expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
      const [method, url, opts] = globalThis.htmx.ajax.mock.calls[0];
      expect(method).toBe('GET');
      expect(url).toBe(LIST_URL);
      expect(opts.target).toBe(rows());
    },
  );

  it('reads nothing while the sheet is closed', () => {
    globalThis.htmx.ajax.mockClear();

    document.dispatchEvent(new CustomEvent('trip-line-changed', { detail: { trip: UUID } }));

    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });
});

describe('the bridge', () => {
  it('is frozen, and opens and closes the sheet', () => {
    expect(Object.isFrozen(window.pwaTripsSheet)).toBe(true);
    window.pwaTripsSheet.open();
    expect(window.pwaTripsSheet.isOpen()).toBe(true);
    window.pwaTripsSheet.close();
    expect(window.pwaTripsSheet.isOpen()).toBe(false);
    expect(sheet.hidden).toBe(true);
  });
});

describe("the +, a picker of the reader's routes", () => {
  const picker = () => sheet.querySelector('[data-trip-route-picker-items]');
  const plus = () => sheet.querySelector('[data-overflow-trigger]');

  /** @param {object} body The geojson the fetch answers. */
  function answer(body) {
    return vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(JSON.stringify(body), { status: 200 }),
    );
  }

  it('reads routes:geojson and links each owned route to trips:new', async () => {
    const fetch = answer({
      type: 'FeatureCollection',
      features: [
        { properties: { uuid: UUID, name: 'Mont Fort', distance_m: 11300, ascent_m: 780 } },
        { properties: { uuid: ZERO, name: '', distance_m: 4000, ascent_m: null } },
        { properties: { token: 'abc', pending: true, name: 'Shared', distance_m: 1 } },
      ],
    });
    window.pwaTripsSheet.open();

    plus().click();
    await settle();

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe(ROUTES_URL);
    expect(fetch.mock.calls[0][1].credentials).toBe('same-origin');
    const links = picker().querySelectorAll('a[role="menuitem"]');
    expect(links).toHaveLength(2);
    expect(links[0].getAttribute('href')).toBe(`${NEW_URL}?route=${UUID}`);
    expect(links[0].querySelector('[data-trip-route-picker-name]').textContent).toBe('Mont Fort');
    expect(links[0].querySelector('[data-trip-route-picker-meta]').textContent).toBe(
      '11.3km · 780m ↑',
    );
    expect(links[1].getAttribute('href')).toBe(`${NEW_URL}?route=${ZERO}`);
    expect(links[1].querySelector('[data-trip-route-picker-name]').textContent).toBe(
      'Untitled route',
    );
    expect(links[1].querySelector('[data-trip-route-picker-meta]').textContent).toBe('4.0km');
    expect(picker().textContent).not.toContain('Shared');
  });

  it('reads again on every open, not on the close', async () => {
    const fetch = answer({ features: [] });
    window.pwaTripsSheet.open();

    plus().click();
    await settle();
    plus().click();
    plus().click();
    await settle();

    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('with no routes, offers one item that goes to the Routes tab', async () => {
    answer({ type: 'FeatureCollection', features: [] });
    window.pwaTripsSheet.open();

    plus().click();
    await settle();

    const items = picker().querySelectorAll('[role="menuitem"]');
    expect(items).toHaveLength(1);
    expect(items[0].tagName).toBe('BUTTON');
    expect(items[0].getAttribute('data-saved-go')).toBe('routes');
    expect(items[0].textContent).toBe('Add a route first');
  });

  it('says so when the routes cannot be read', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(new Response('', { status: 500 }));
    window.pwaTripsSheet.open();

    plus().click();
    await settle();

    expect(picker().querySelector('[role="menuitem"]')).toBeNull();
    expect(picker().textContent).toBe("Your routes couldn't be loaded.");
  });

  it('says so when the request itself fails', async () => {
    vi.spyOn(globalThis, 'fetch').mockRejectedValue(new TypeError('offline'));
    window.pwaTripsSheet.open();

    plus().click();
    await settle();

    expect(picker().textContent).toBe("Your routes couldn't be loaded.");
  });
});

describe('Trip notes (SNOW-1563)', () => {
  const NOTES_URL = `/trips/partials/${UUID}/notes/`;
  const notesSheet = document.getElementById('trip-notes-sheet');
  const reportSheet = document.getElementById('report-sheet');
  const BODY = `
    <div data-trip-notes-body="${UUID}" data-trip-bounds="7.4,46.1,7.5,46.2"></div>
    <form data-trip-notes-form="${UUID}"><textarea data-trip-notes-text>Saved text</textarea></form>
    <button type="button" data-action="trip-notes-add-observation">+ Add observation</button>
    <button type="button" data-action="trip-notes-cancel">Cancel</button>`;

  /** Answer every htmx GET into the Trip notes sheet with its body. */
  function answerNotes() {
    globalThis.htmx.ajax.mockImplementation((method, url, opts) => {
      if (opts && opts.target === notesSheet) opts.target.innerHTML = BODY;
      return Promise.resolve();
    });
  }

  /** @returns {HTMLTextAreaElement} The Notes box. */
  const box = () => notesSheet.querySelector('[data-trip-notes-text]');

  /** Type into the Notes box, as a reader does. */
  function type(text) {
    box().value = text;
    box().dispatchEvent(new Event('input', { bubbles: true }));
  }

  /** Open the sheet through the route panel's bridge and let it load. */
  async function openNotes() {
    window.pwaTripNotes.open(NOTES_URL, UUID);
    await settle();
    await settle();
  }

  beforeEach(() => {
    answerNotes();
    sessionStorage.clear();
  });

  afterEach(() => {
    window.pwaTripNotes.close();
    globalThis.htmx.ajax.mockImplementation(() => Promise.resolve());
    delete window.pwaReportSheet;
  });

  it("the menu's Upload GPX opens its file picker", () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = `
      <form data-trip-upload-form="${UUID}" hx-swap="none">
        <input type="file" name="file" hidden data-trip-upload-input>
        <button type="button" role="menuitem" data-action="trip-upload-pick">Upload GPX</button>
      </form>`;
    const input = rows().querySelector('[data-trip-upload-input]');
    const pick = vi.spyOn(input, 'click');

    rows().querySelector('[data-action="trip-upload-pick"]').click();

    expect(pick).toHaveBeenCalledTimes(1);
  });

  it("the menu's Save to my routes says so at the routes cap (SNOW-1568)", () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = `
      <li data-trip-save-to-routes="${UUID}"><form hx-post="/x/">
        <button type="submit" role="menuitem">Save to my routes</button>
      </form></li>`;
    const form = rows().querySelector('form');
    const toast = vi.spyOn(window.MapSheet, 'toast');

    document.dispatchEvent(
      new CustomEvent('htmx:responseError', { detail: { elt: form, xhr: { status: 409 } } }),
    );

    expect(toast).toHaveBeenCalledWith(
      "You've reached your saved-route limit. Delete one to save another.",
    );
  });

  it("the menu's Save to my routes says any other refusal failed", () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = `
      <li data-trip-save-to-routes="${UUID}"><form hx-post="/x/">
        <button type="submit" role="menuitem">Save to my routes</button>
      </form></li>`;
    const form = rows().querySelector('form');
    const toast = vi.spyOn(window.MapSheet, 'toast');

    document.dispatchEvent(
      new CustomEvent('htmx:responseError', { detail: { elt: form, xhr: { status: 500 } } }),
    );
    document.dispatchEvent(new CustomEvent('htmx:sendError', { detail: { elt: form } }));

    expect(toast).toHaveBeenNthCalledWith(1, "That route couldn't be saved. Try again.");
    expect(toast).toHaveBeenNthCalledWith(2, "That route couldn't be saved. Try again.");
  });

  it("the menu's Add trip notes opens the sheet on trips:notes", async () => {
    window.pwaTripsSheet.open();
    rows().innerHTML = `<button type="button" data-trip-panel-notes="${NOTES_URL}"
      data-trip-uuid="${UUID}">Add trip notes</button>`;

    rows().querySelector('[data-trip-panel-notes]').click();
    await settle();

    expect(notesSheet.hidden).toBe(false);
    const call = globalThis.htmx.ajax.mock.calls.at(-1);
    expect(call[0]).toBe('GET');
    expect(call[1]).toBe(NOTES_URL);
    expect(call[2].target).toBe(notesSheet);
  });

  it('keeps the draft and restores it on the next open', async () => {
    await openNotes();
    type('Deep powder below the col');
    window.pwaTripNotes.close();

    await openNotes();

    expect(box().value).toBe('Deep powder below the col');
    expect(sessionStorage.getItem(`snowdesk:trip-notes:${UUID}`)).toBe(
      'Deep powder below the col',
    );
  });

  it('opens on the saved notes when no draft is kept', async () => {
    await openNotes();
    expect(box().value).toBe('Saved text');
  });

  it('Cancel forgets the draft and closes the sheet', async () => {
    await openNotes();
    type('Not this');

    notesSheet.querySelector('[data-action="trip-notes-cancel"]').click();

    expect(notesSheet.hidden).toBe(true);
    expect(sessionStorage.getItem(`snowdesk:trip-notes:${UUID}`)).toBeNull();
  });

  it('Save, answered, forgets the draft and closes the sheet', async () => {
    await openNotes();
    type('Good day');

    notesSheet.querySelector('form').dispatchEvent(
      new CustomEvent('trip-notes-saved', { bubbles: true, detail: { trip: UUID } }),
    );

    expect(notesSheet.hidden).toBe(true);
    expect(sessionStorage.getItem(`snowdesk:trip-notes:${UUID}`)).toBeNull();
  });

  it('reads the open sheet again, draft kept, when a queued report replays', async () => {
    const seen = vi.fn();
    document.addEventListener('snowdesk:trip-observations-changed', seen);
    await openNotes();
    type('Typed before the replay');
    globalThis.htmx.ajax.mockClear();

    document.dispatchEvent(new CustomEvent('snowdesk:reports-changed'));
    await settle();

    document.removeEventListener('snowdesk:trip-observations-changed', seen);
    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    const call = globalThis.htmx.ajax.mock.calls[0];
    expect(call[1]).toBe(NOTES_URL);
    expect(call[2].target).toBe(notesSheet);
    expect(box().value).toBe('Typed before the replay');
    expect(seen.mock.calls[0][0].detail).toEqual({ trip: UUID });
  });

  it('leaves a closed sheet alone when a report replays', async () => {
    await openNotes();
    window.pwaTripNotes.close();
    globalThis.htmx.ajax.mockClear();

    document.dispatchEvent(new CustomEvent('snowdesk:reports-changed'));
    await settle();

    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(notesSheet.hidden).toBe(true);
    expect(notesSheet.childElementCount).toBe(0);
  });

  it("+ Add observation frames the trip's line for the placing step", async () => {
    const openForm = vi.fn();
    window.pwaReportSheet = { openForm: openForm };
    await openNotes();

    notesSheet.querySelector('[data-action="trip-notes-add-observation"]').click();
    await settle();

    expect(openForm).toHaveBeenCalledOnce();
    const options = openForm.mock.calls[0][0];
    expect(options.trip).toBe(UUID);
    expect(options.frame).toEqual([7.4, 46.1, 7.5, 46.2]);
  });

  it('comes back to the notes, draft kept, when the placing is cancelled', async () => {
    const openForm = vi.fn();
    window.pwaReportSheet = { openForm: openForm };
    await openNotes();
    type('Kept through a cancel');
    notesSheet.querySelector('[data-action="trip-notes-add-observation"]').click();
    await settle();
    window.pwaTripNotes.close();
    globalThis.htmx.ajax.mockClear();

    openForm.mock.calls[0][0].onCancel();
    await settle();
    await settle();

    expect(notesSheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax.mock.calls.at(-1)[1]).toBe(NOTES_URL);
    expect(box().value).toBe('Kept through a cancel');
  });

  it('reopens, draft restored, once a report for the trip closes', async () => {
    const openForm = vi.fn(() => {
      reportSheet.hidden = false;
    });
    window.pwaReportSheet = { openForm: openForm };
    await openNotes();
    type('Before the observation');

    notesSheet.querySelector('[data-action="trip-notes-add-observation"]').click();
    await settle();
    expect(openForm).toHaveBeenCalledWith(expect.objectContaining({ trip: UUID }));
    window.pwaTripNotes.close();
    document.dispatchEvent(
      new CustomEvent('snowdesk:report-submitted', { detail: { trip: UUID } }),
    );
    globalThis.htmx.ajax.mockClear();

    reportSheet.hidden = true;
    await settle();
    await settle();
    await settle();

    expect(notesSheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax.mock.calls.at(-1)[1]).toBe(NOTES_URL);
    expect(box().value).toBe('Before the observation');
  });
});
