/*
 * tests/js/test_routes_panel.js — Vitest DOM tests for SNOW-686's routes
 * panel (static/js/routes.js).
 *
 * The fourth UGC panel, built to the shape SNOW-634 set for downloads and
 * SNOW-658 generalised: the roundel opens a panel listing the user's own
 * imported routes, and adding one is an action inside it.
 *
 * What is worth asserting, and why:
 *
 *   - the rows come from routes:list over HTMX, so each arrives with its own
 *     delete wiring rather than a JS-built copy of it;
 *   - the request goes to the URL the surface handed the module VERBATIM,
 *     query string and all. The server appends ``?variant=map`` so the sheet
 *     gets the lean row template; a module that rebuilt the path from the URL
 *     name would silently drop it and render the default variant's markup.
 *     What each template contains is asserted server-side, in
 *     tests/routes/test_views.py;
 *   - the add CTA opens the FILE PICKER — the panel's one real difference
 *     from favourites, which arms a place-picker on the map instead;
 *   - the upload posts multipart to routes:create and never sets a
 *     Content-Type, because the boundary is the browser's to generate;
 *   - upload is ONLINE-ONLY (it does not go through window.pwaMutationQueue —
 *     see routes.js's header), so an offline tap is refused with a line that
 *     says so rather than silently queued and dropped;
 *   - each status route_create distinguishes gets its own message, because
 *     "it didn't work" does not tell the user whether to pick another file,
 *     delete a route, or wait;
 *   - the add CTA is DELEGATED on the sheet, because the body is re-cloned on
 *     every open — a per-element listener would be bound to an element the
 *     next open throws away;
 *   - SNOW-830: Delete is one item inside the row's "…" menu now, so it
 *     asks first. The dialogue itself is `hx-confirm` on the form and is
 *     asserted server-side (tests/routes/test_views.py) — the delegated
 *     `submit` listener it replaced could not work, htmx binding its own
 *     submit handling to the form. What this file's block proves is that
 *     Share and Rename still resolve from inside a menu, which is the
 *     premise the markup change rests on;
 *
 *   - SNOW-886: a successful upload SAYS SO. It used to render nothing at
 *     all — the row landed in a list behind the panel body and the line
 *     reached the map only for a user who already had the routes layer
 *     switched on, so success and silent failure looked identical. The
 *     three moves are the confirmation card, the overlay, and the camera
 *     fitted to the bbox read out of route_create's own response; each is
 *     asserted separately because each has to degrade on its own.
 *
 *   - a failed list load says so. This panel opens offline and its list does
 *     not load offline, and falling through to the server partial's own "You
 *     have no saved routes yet." would be a wrong statement about the user's
 *     own data.
 *
 *   - the switch reflects window.pwaRoutesOverlay.isEnabled() on open,
 *     rather than a flag of this module's own that could drift from it.
 *     isEnabled(), NOT isVisible(): the switch states what the user asked
 *     for, and the roundel's ring states whether it reached the map. Painting
 *     the switch from paint would show the user's own setting flipping itself
 *     off whenever an enable found nothing to draw (SNOW-687, following the
 *     SNOW-658 review).
 *
 * SNOW-686 shipped this panel before its map layer existed, so this file
 * asserted the INVERSE — that no switch was rendered at all, a switch wired
 * to nothing being a worse lie than an absent one. SNOW-687 added the layer
 * and the bridge; the assertions below are that inversion.
 *
 * `IS_ELIGIBLE` is captured once when the IIFE runs, so the anonymous branch
 * needs its own file (test_routes_panel_anonymous.js) — the same
 * per-module-instance-state reason the favourites panel's suites are split.
 */

import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/inline_rename.js';
import '../../static/js/row_rename_commit.js';
import '../../static/js/row_focus.js';
import '../../static/js/row_removed.js';
import '../../static/js/map_sheet.js';
import '../../static/js/share.js';

// As apps.map.views._routes_context builds it — the map sheet asks for the
// lean row variant.
const LIST_URL = '/routes/partials/list/?variant=map';
const CREATE_URL = '/routes/partials/create/';

document.body.innerHTML = `
  <button id="route-add-btn" data-saved-choice="routes"
          data-routes-eligible="true"
          data-routes-upload-eligible="true"
          data-signin-url="/sign-in/"
          data-route-create-url="${CREATE_URL}"
          data-route-list-url="${LIST_URL}"
          data-route-rename-url-template="/routes/partials/__UUID__/rename/"
          data-trip-rename-url-template="/trips/partials/00000000-0000-0000-0000-000000000000/rename/"></button>
  <div id="route-sheet" hidden></div>
  <template id="route-tour-confirmation-template">
    <div>
      <p>Trip saved!</p>
      <input type="text" data-card-name-input aria-label="Trip name">
      <p data-route-tour-notice>Your file has times.</p>
      <p data-card-switch-line hidden></p>
      <div data-tour-actions-slot></div>
      <button type="button" data-action="dismiss">Close</button>
    </div>
  </template>
  <template id="route-confirmation-template">
    <div>
      <p>Route saved!</p>
      <input type="text" data-card-name-input aria-label="Route name">
      <p data-card-switch-line>Your route has been added to the map.</p>
      <p data-route-confirmation-notice hidden></p>
      <div data-route-confirmation-tools hidden>
        <div data-open-tool="edit" data-open-route=""><button type="button">Edit recording</button></div>
      </div>
      <button type="button" data-action="dismiss">Close</button>
    </div>
  </template>
  <template id="route-list-template">
    <div>
      <div data-routes-rows><p>Loading your routes…</p></div>
      <button type="button" data-panel-add>Add a route</button>
    </div>
  </template>
  <form id="route-upload-form" hidden>
    <input type="hidden" name="csrfmiddlewaretoken" value="tok">
    <input type="file" id="route-upload-input" name="file" accept=".gpx,application/gpx+xml">
  </form>
  <div id="map-sheet-toast" role="alert" data-overlay data-overlay-hide="class"
       class="hidden">
    <span data-toast-body></span>
  </div>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/routes.js');
// SNOW-1520: the roundel's tap is Saved's (window.pwaSavedPanel.openAt).
await import('../../static/js/saved_panel.js');

const btn = document.getElementById('route-add-btn');
const sheet = document.getElementById('route-sheet');
const uploadInput = document.getElementById('route-upload-input');

/** The panel's add CTA, inside the currently-rendered body. */
function addCta() {
  return sheet.querySelector('[data-panel-add]');
}

/** Put one File on the hidden input and fire the change the user's pick fires.
 *
 * jsdom's FileList is read-only, so the property is redefined rather than
 * assigned — the module reads `files[0]` and clears `value`, both of which
 * this satisfies.
 *
 * @param {File|null} file The chosen file, or null for "picker dismissed".
 * @returns {void}
 */
function choose(file) {
  Object.defineProperty(uploadInput, 'files', {
    configurable: true,
    value: file ? [file] : [],
  });
  uploadInput.dispatchEvent(new Event('change', { bubbles: true }));
}

/** route_create's response: one rendered row, carrying the new bbox.
 *
 * ``map_focus=True`` (SNOW-886) is what puts `data-row-focus` on the name
 * control — four ordinates in [west, south, east, north] order — and
 * reading it back out of this response is how the upload knows where to
 * put the camera without racing the list re-read.
 *
 * @param {string} focus The attribute's value, or '' for a row without one.
 * @returns {string} The response body.
 */
function uploadedRow(focus) {
  const attribute = focus ? ` data-row-focus="${focus}"` : '';
  return `<li id="route-1"><button type="button"${attribute}>Haute Route</button></li>`;
}

/** Settle the upload's promise chain.
 *
 * Three links deep since SNOW-886 — the fetch, the `resp.text()` read, and
 * the then that renders the card, announces and reveals — so a test that
 * awaited two microtasks would assert against a chain that has not
 * finished.
 *
 * @returns {Promise<void>}
 */
async function settleUpload() {
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
  await Promise.resolve();
}

/** A minimal .gpx File. */
function gpxFile() {
  return new File(['<gpx></gpx>'], 'haute-route.gpx', {
    type: 'application/gpx+xml',
  });
}

/** The toast's current text. */
function toastText() {
  return document.getElementById('map-sheet-toast').textContent;
}

/** A recorded trip's actions, as trips/partials/_tour_uploaded.html renders
 * them (SNOW-1568): Open trip and one Add to. SNOW-1738 took Save to my
 * routes off the card. */
const TOUR_ACTIONS =
  '<div data-tour-actions>' +
  '<a href="/map/?trip=t-1">Open trip</a>' +
  '<div data-tour-action="add-to"><form data-tour-action-form method="post" ' +
  'action="/trips/partials/p-1/attach-recording/">' +
  '<input type="hidden" name="source" value="t-1">' +
  '<button type="submit">Add to Mont Fort · Sat 28 Nov</button></form></div>' +
  '</div>';

/**
 * Upload a timed file whose answer is a trip with TOUR_ACTIONS, then point
 * fetch at `answer` for the action that follows (SNOW-1568).
 *
 * @param {{ok: boolean, status: number, body: string}} answer
 * @returns {Promise<void>}
 */
async function uploadTripThenAnswer(answer) {
  globalThis.fetch = vi.fn(() =>
    Promise.resolve({
      ok: true,
      status: 200,
      text: () => Promise.resolve('<ul data-upload-tour="t-1"><li></li></ul>' + TOUR_ACTIONS),
    }),
  );
  btn.click();
  choose(gpxFile());
  await settleUpload();
  globalThis.fetch = vi.fn(() =>
    Promise.resolve({
      ok: answer.ok,
      status: answer.status,
      text: () => Promise.resolve(answer.body),
    }),
  );
}

/** Submit one of the card's action forms, as a tap on its button does. */
function submitAction(kind) {
  const form = sheet.querySelector(`[data-tour-action="${kind}"] form`);
  form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
}

/**
 * Let a failed list load's cache read settle (SNOW-950).
 *
 * The failure handler asks static/js/routes_offline.js before it draws
 * anything, so what the panel shows is one turn of the event loop behind
 * the event that failed it.
 *
 * @returns {Promise<void>}
 */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/**
 * Stand in for the offline row store, which is its own module and its own
 * test file (test_routes_offline.js) — what is asserted here is what this
 * panel does with the answer.
 *
 * @param {?object} record The cached row, or null for a cold device.
 * @returns {void}
 */
function stubCache(record) {
  window.pwaRoutesOffline = {
    read: () => Promise.resolve(record),
    write: () => Promise.resolve(),
  };
}

beforeEach(() => {
  globalThis.htmx.ajax.mockClear();
  globalThis.fetch = vi.fn(() =>
    Promise.resolve({
      ok: true,
      status: 200,
      // SNOW-886: the upload reads the response body for the new route's
      // bbox, so the stub answers with the row route_create renders.
      text: () => Promise.resolve(uploadedRow('6.10,45.90,6.30,46.10')),
    }),
  );
  window.pwaTelemetry = { emit: vi.fn() };
  // The map.js bridge, stubbed: routes.js reaches the overlay only through
  // this frozen shape, so the panel's whole contract with the layer is the
  // four methods below. isEnabled answers false here, a user who switched
  // the overlay off (it defaults ON since SNOW-1731).
  window.pwaRoutesOverlay = {
    show: vi.fn(),
    hide: vi.fn(),
    isEnabled: vi.fn(() => false),
    isVisible: vi.fn(() => false),
  };
  // Online by default; the offline tests override it.
  vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true);
});

afterEach(() => {
  vi.restoreAllMocks();
  delete window.pwaTelemetry;
  delete window.pwaRoutesOverlay;
  sheet.hidden = true;
  sheet.replaceChildren();
});

describe('opening and closing the panel', () => {
  it('opens the sheet on the list panel', () => {
    btn.click();

    expect(sheet.hidden).toBe(false);
    expect(sheet.querySelector('[data-routes-rows]')).not.toBeNull();
    expect(addCta()).not.toBeNull();
  });

  it('closes on a second tap of the roundel', () => {
    btn.click();
    btn.click();

    expect(sheet.hidden).toBe(true);
  });

  it('re-clones the body on every open, so no stale row survives', () => {
    btn.click();
    sheet.querySelector('[data-routes-rows]').innerHTML = '<p>stale</p>';
    btn.click();
    btn.click();

    expect(sheet.querySelector('[data-routes-rows]').textContent).not.toContain(
      'stale',
    );
  });

});

// SNOW-904 removed this file's "the overlay switch" block with the panel's
// switch. The two-capsule control column put a "Show on the map" switch
// back, bound to the layers-menu row that drives the same
// window.pwaRoutesOverlay bridge; one module owns all four panels'
// switches, so their coverage lives in
// tests/js/test_map_panel_overlay_switch.js.

describe('loading the rows', () => {
  it('fetches routes:list over HTMX into the rows container', () => {
    btn.click();

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    const [method, url, opts] = globalThis.htmx.ajax.mock.calls[0];
    expect(method).toBe('GET');
    expect(opts.target).toBe(sheet.querySelector('[data-routes-rows]'));
    expect(opts.swap).toBe('innerHTML');
    // Verbatim, ?variant=map included — see this file's header.
    expect(url).toBe(LIST_URL);
  });

  it('says so when the list does not load, rather than looking empty', async () => {
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');

    document.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { target: rows } }),
    );

    // SNOW-950: the handler asks the offline row store first, so the line
    // arrives a turn of the event loop later than it used to.
    await settle();
    expect(rows.textContent).toContain("couldn't be loaded");
  });

  it('ignores a failure aimed at somebody else’s target', async () => {
    // Every HTMX request on the map page runs through this document-level
    // listener — the other three panels share the page.
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');

    document.dispatchEvent(
      new CustomEvent('htmx:responseError', {
        detail: { target: document.createElement('div') },
      }),
    );

    await settle();
    expect(rows.textContent).not.toContain("couldn't be loaded");
  });
});

describe('a failed list load with rows cached on the device (SNOW-950)', () => {
  // static/js/routes_offline.js holds the last good response body; this
  // module decides what to do with it. The panel used to say "check your
  // connection" for routes the map was already drawing as lines beside it.

  const CACHED_ROWS =
    '<ul>' +
    '<li id="route-1">' +
    '<button data-row-label data-row-focus="6.1,45.9,6.3,46.1">Haute Route</button>' +
    '<div data-overflow-menu><button type="button">…</button></div>' +
    '</li>' +
    '<li id="route-pending">' +
    '<form data-row-claimed><button type="submit">Save</button></form>' +
    '</li></ul>';

  /**
   * Fail the list request and settle the cache read behind it.
   *
   * @returns {Promise<Element>} The rows container, after the handler ran.
   */
  async function failListLoad() {
    btn.click();
    const container = sheet.querySelector('[data-routes-rows]');
    document.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { target: container } }),
    );
    await settle();
    return container;
  }

  beforeEach(() => {
    stubCache({
      body: CACHED_ROWS,
      cached_at: '2026-09-13T09:00:00+00:00',
    });
  });

  afterEach(() => {
    delete window.pwaRoutesOffline;
  });

  it('repaints the rows instead of the failure line', async () => {
    const container = await failListLoad();

    expect(container.textContent).toContain('Haute Route');
    expect(container.textContent).not.toContain("couldn't be loaded");
  });

  it('says the rows came from the cache', async () => {
    const container = await failListLoad();

    expect(container.textContent).toContain('Showing your saved routes');
  });

  it("dates yesterday's cache, so it cannot read as today's (SNOW-1139)", async () => {
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    yesterday.setHours(9, 0, 0, 0);
    const iso = yesterday.toISOString();
    stubCache({ body: CACHED_ROWS, cached_at: iso });
    const container = await failListLoad();

    const line = container.querySelector('[data-testid="route-list-cached"]');
    const day = window.pwaCachedStampCore.formatDay(iso);
    expect(day).not.toBe('');
    expect(line.textContent).toBe(
      `Showing your saved routes — last updated ${day} 09:00.`,
    );
  });

  it("stamps today's cache with the time alone (SNOW-1139)", async () => {
    stubCache({ body: CACHED_ROWS, cached_at: new Date().toISOString() });
    const container = await failListLoad();

    const line = container.querySelector('[data-testid="route-list-cached"]');
    expect(line.textContent).toMatch(
      /^Showing your saved routes — last updated \d{2}:\d{2}\.$/,
    );
  });

  it('carries no row menu, whose every item is online-only', async () => {
    // Plan a trip, Share, Rename and Delete all need the network, and a
    // control that silently does nothing is worse than one that is not
    // there.
    const container = await failListLoad();

    expect(container.querySelector('[data-overflow-menu]')).toBeNull();
    expect(container.textContent).toContain('Haute Route');
  });

  it("carries no pending share's Save, which is an hx-post", async () => {
    const container = await failListLoad();

    expect(container.querySelector('[data-row-claimed]')).toBeNull();
  });

  it('is still pressable, because the click handler is on the sheet', async () => {
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    const container = await failListLoad();

    container.querySelector('[data-row-focus]').click();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalled();
    delete window.pwaMapFocus;
  });

  it('falls back to the failure line when the cache is empty', async () => {
    stubCache(null);

    const container = await failListLoad();

    expect(container.textContent).toContain("couldn't be loaded");
  });
});

describe('the add CTA opens the file picker', () => {
  it('clicks the hidden file input', () => {
    const picker = vi.spyOn(uploadInput, 'click');
    btn.click();

    addCta().click();

    expect(picker).toHaveBeenCalledTimes(1);
  });

  it('is delegated on the sheet, so it survives a re-clone', () => {
    const picker = vi.spyOn(uploadInput, 'click');
    btn.click();
    btn.click();
    btn.click();

    addCta().click();

    expect(picker).toHaveBeenCalledTimes(1);
  });

  it('refuses offline before opening the picker, not after the choice', () => {
    // Making somebody find a file and THEN telling them it cannot be sent
    // wastes the one action they took. Upload is online-only by design —
    // see routes.js's header on why the mutation queue is not used.
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    const picker = vi.spyOn(uploadInput, 'click');
    btn.click();

    addCta().click();

    expect(picker).not.toHaveBeenCalled();
    expect(toastText()).toContain('online');
  });
});

describe('uploading a chosen file', () => {
  it('posts it as multipart to routes:create', async () => {
    btn.click();

    choose(gpxFile());
    await Promise.resolve();

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    const [url, opts] = globalThis.fetch.mock.calls[0];
    expect(url).toBe(CREATE_URL);
    expect(opts.method).toBe('POST');
    expect(opts.body).toBeInstanceOf(FormData);
    expect(opts.body.get('file').name).toBe('haute-route.gpx');
    // route_create is @require_htmx, and this is a plain fetch.
    expect(opts.headers['HX-Request']).toBe('true');
    expect(opts.headers['X-CSRFToken']).toBe('tok');
  });

  it('never sets Content-Type — the boundary is the browser’s to generate', async () => {
    btn.click();

    choose(gpxFile());
    await Promise.resolve();

    const [, opts] = globalThis.fetch.mock.calls[0];
    expect(opts.headers['Content-Type']).toBeUndefined();
  });

  it('does not go through the mutation queue', async () => {
    // Deliberately online-only: the queue persists JSON bodies in IndexedDB
    // and a multipart file is a different shape. SNOW-504's resort toggle is
    // the precedent.
    const enqueue = vi.fn();
    window.pwaMutationQueue = { enqueue: enqueue };
    btn.click();

    choose(gpxFile());
    await Promise.resolve();

    expect(enqueue).not.toHaveBeenCalled();
    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    delete window.pwaMutationQueue;
  });

  it('never reports a failure for an upload the server accepted', async () => {
    // SNOW-886: the failure catch sits BETWEEN the two steps of the chain
    // rather than at its end, so a throw from the CONFIRMATION step can
    // never be reported as a failed upload. Forcing that throw is the only
    // way to assert the placement — with one trailing catch the route is on
    // the server, the panel says "that route couldn't be uploaded", and the
    // user re-uploads a file they have already saved. The tail catch that
    // does exist says nothing, which is also what keeps this from becoming
    // an unhandled rejection.
    const template = document.getElementById('route-confirmation-template');
    Object.defineProperty(template, 'content', {
      configurable: true,
      get() {
        throw new Error('confirmation blew up');
      },
    });

    try {
      btn.click();
      choose(gpxFile());
      await settleUpload();

      expect(toastText()).not.toContain('Try again');
    } finally {
      // Drop the own property so HTMLTemplateElement's own getter takes
      // over again — without this every later test in this block clones a
      // template whose content throws.
      delete template.content;
    }
  });

  it('never swaps the response row into the panel', async () => {
    // route_create's row is READ for its bbox (SNOW-886) and used for
    // nothing else: the authoritative list is refetched rather than
    // patched with what we think was just created, the same reason rename
    // re-reads. The re-read is the panel's next open — the confirmation
    // card has replaced the rows container by the time
    // `snowdesk:routes-changed` is raised, so the listener finds nothing
    // to load into and `showListPanel` fetches the list afresh. That is
    // the shape the favourites create has always had.
    btn.click();
    globalThis.htmx.ajax.mockClear();

    choose(gpxFile());
    await settleUpload();

    expect(sheet.textContent).not.toContain('Haute Route');
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();

    // …and the next open reads it, so the new row is there when the user
    // comes back to the list.
    btn.click();
    btn.click();

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });

  it('tells the map, so the new route is drawn without a reload', async () => {
    // The overlay's source is already installed for anybody with the layer
    // switched on, so nothing else would ever put the uploaded line on it.
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(changed).toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', changed);
  });

  it('renders the confirmation card, so a successful upload says so', async () => {
    // SNOW-886: the upload used to render NOTHING. The row landed in a list
    // behind the panel body and the line reached the map only for a user
    // who already had the layer on, so a success and a silent failure
    // looked identical.
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(sheet.textContent).toContain('Route saved!');
  });

  it('says a file with times became a trip, with its actions (SNOW-1568)', async () => {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () =>
          Promise.resolve(
            '<ul data-upload-tour="t-1"><li><button type="button" ' +
              'data-row-focus="6.1,45.9,6.3,46.1">Pigne</button>' +
              '<span data-row-notice>It is a trip on the day you skied.</span></li></ul>' +
              TOUR_ACTIONS,
          ),
      }),
    );
    const changed = vi.fn();
    const tripsChanged = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    document.addEventListener('snowdesk:trips-changed', tripsChanged);
    btn.click();

    choose(gpxFile());
    await settleUpload();
    document.removeEventListener('snowdesk:trips-changed', tripsChanged);

    expect(sheet.textContent).toContain('Trip saved!');
    // SNOW-1731: the trip's line is a Recorded line on the map, so map.js
    // is told to read the trips' lines again.
    expect(tripsChanged).toHaveBeenCalledOnce();
    expect(sheet.querySelector('[data-route-tour-notice]').textContent).toBe(
      'It is a trip on the day you skied.',
    );
    const slot = sheet.querySelector('[data-tour-actions-slot]');
    expect(slot.querySelector('a[href="/map/?trip=t-1"]')).not.toBeNull();
    expect(slot.querySelector('[data-tour-action="add-to"] form')).not.toBeNull();
    // The routes feed has nothing new: no routes announcement, no reveal.
    expect(changed).not.toHaveBeenCalled();
    expect(window.pwaRoutesOverlay.show).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', changed);
  });

  it('says which track a multi-track file imported (SNOW-996)', async () => {
    // The row is never swapped in, so the card is the only place its
    // import line can reach the user.
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () =>
          Promise.resolve(
            '<li id="route-1"><button type="button">Haute Route</button>' +
              '<span data-row-notice> Imported track 2 of 2 </span></li>',
          ),
      }),
    );
    btn.click();

    choose(gpxFile());
    await settleUpload();

    const slot = sheet.querySelector('[data-route-confirmation-notice]');
    expect(slot.hidden).toBe(false);
    expect(slot.textContent).toBe('Imported track 2 of 2');
  });

  it('keeps the track line hidden for a one-track file', async () => {
    btn.click();

    choose(gpxFile());
    await settleUpload();

    const slot = sheet.querySelector('[data-route-confirmation-notice]');
    expect(slot.hidden).toBe(true);
    expect(slot.textContent).toBe('');
  });

  it('fits the camera to the route it just uploaded', async () => {
    // The bbox comes out of route_create's own response rather than from a
    // re-read of the list, which would mean waiting for it and then
    // guessing which row is the new one.
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([6.1, 45.9, 6.3, 46.1]);
    expect(window.pwaMapFocus.point).not.toHaveBeenCalled();
    delete window.pwaMapFocus;
  });

  it('switches the routes layer on, so the new line is visible', async () => {
    // isEnabled() is stubbed false in beforeEach, matching this overlay's
    // opt-in default — which is exactly the user this matters for: their
    // upload landed on a map drawing no routes at all.
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(window.pwaRoutesOverlay.show).toHaveBeenCalled();
    delete window.pwaMapFocus;
  });

  it('still shows the card and the layer when the response carries no bbox', async () => {
    // Every step degrades on its own. A row without `data-row-focus` — an
    // older response, or a route with no geometry to bound — costs the
    // camera move and nothing else.
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(uploadedRow('')),
      }),
    );
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(sheet.textContent).toContain('Route saved!');
    expect(window.pwaRoutesOverlay.show).toHaveBeenCalled();
    expect(window.pwaMapFocus.bounds).not.toHaveBeenCalled();
    delete window.pwaMapFocus;
  });

  it('emits telemetry for the upload', async () => {
    btn.click();

    choose(gpxFile());
    await settleUpload();

    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.route.created', {});
  });

  it('clears the input, so re-picking the same file fires again', async () => {
    btn.click();

    choose(gpxFile());
    await Promise.resolve();

    // A `change` event only fires when the value actually changes, so a
    // stale value left here would make a retry of the same file a no-op.
    expect(uploadInput.value).toBe('');
  });

  it('does nothing when the picker is dismissed without a file', () => {
    btn.click();

    choose(null);

    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});

describe("an upload from the phone's Routes panel (SNOW-1753)", () => {
  const TRIP =
    '<ul data-upload-tour="t-1" data-upload-date="2026-02-21"><li><button type="button" ' +
    'data-row-focus="6.1,45.9,6.3,46.1">Pigne</button></li></ul>' + TOUR_ACTIONS;
  const answer = (body) => {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(body) }),
    );
  };
  const line = () => sheet.querySelector('[data-card-switch-line]');
  let scrubbed;
  let moves;
  const onScrub = (event) => {
    scrubbed.push(event.detail.date);
    moves.push('day');
  };

  beforeEach(() => {
    scrubbed = [];
    moves = [];
    document.addEventListener('snowdesk:scrub-to', onScrub);
    vi.stubGlobal('formatDateWeekday', (day) => `<${day}>`);
    vi.stubGlobal('readTodayDateParam', () => '2026-12-27');
    window.pwaPhoneTabsCore = { inGate: () => true, onPhone: () => true };
    window.pwaYourSeasonLayer = { show: vi.fn(() => moves.push('layer')) };
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn(() => moves.push('camera')) };
  });

  afterEach(() => {
    document.removeEventListener('snowdesk:scrub-to', onScrub);
    vi.unstubAllGlobals();
    delete window.pwaPhoneTabsCore;
    delete window.pwaYourSeasonLayer;
    delete window.pwaMapFocus;
  });

  it('asks for the file with the list shut, and refuses offline', () => {
    const picker = vi.spyOn(uploadInput, 'click').mockImplementation(() => {});
    window.pwaRoutesSheet.upload();
    expect(picker).toHaveBeenCalledOnce();
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    window.pwaRoutesSheet.upload();
    expect(picker).toHaveBeenCalledOnce();
    expect(sheet.hidden).toBe(true);
  });

  it('opens the card and says a route is under Your routes', async () => {
    choose(gpxFile());
    await settleUpload();
    expect(sheet.hidden).toBe(false);
    expect(sheet.textContent).toContain('Route saved!');
    expect(line().textContent).toBe('On the map under Your routes.');
    expect(window.pwaRoutesOverlay.show).toHaveBeenCalled();
    expect(scrubbed).toEqual([]);
  });

  it('shows a trip on its own day, and says it is under Your recordings', async () => {
    answer(TRIP);
    choose(gpxFile());
    await settleUpload();
    expect(sheet.hidden).toBe(false);
    expect(line().hidden).toBe(false);
    expect(line().textContent).toBe('On the map under Your recordings, on <2026-02-21>.');
    expect(window.pwaYourSeasonLayer.show).toHaveBeenCalledOnce();
    expect(scrubbed).toEqual(['2026-02-21']);
    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([6.1, 45.9, 6.3, 46.1]);
    expect(window.pwaRoutesOverlay.show).not.toHaveBeenCalled();
    // The layer, then its day, then the camera: Your recordings draws the
    // date row's day only, so framing first would frame an empty map.
    expect(moves).toEqual(['layer', 'day', 'camera']);
  });

  it('leaves the day and the words alone without the bar', async () => {
    window.pwaPhoneTabsCore = { inGate: () => false, onPhone: () => false };
    answer(TRIP);
    btn.click();
    choose(gpxFile());
    await settleUpload();
    expect(line().hidden).toBe(true);
    expect(scrubbed).toEqual([]);
    expect(window.pwaYourSeasonLayer.show).not.toHaveBeenCalled();
  });
});

describe('an upload the server refuses', () => {
  /**
   * Choose a file against a stubbed failure status and settle the promises.
   *
   * @param {number} status The status route_create answers with.
   * @returns {Promise<void>}
   */
  async function uploadFailing(status, body = '') {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({ ok: false, status: status, text: () => Promise.resolve(body) }),
    );
    btn.click();
    choose(gpxFile());
    await settleUpload();
  }

  it('never names a trip limit on a 409, whatever the body (SNOW-1737)', async () => {
    await uploadFailing(409, '<div data-tour-actions><div data-tour-action="add-to"></div></div>');
    expect(toastText()).toContain('saved-route limit');
    expect(toastText()).not.toContain('trip limit');
    expect(sheet.querySelector('[data-tour-actions-slot]')).toBeNull();
  });

  it('tells the user to pick another file on 400', async () => {
    await uploadFailing(400);
    expect(toastText()).toContain('GPX');
  });

  it('tells the user to delete a route on 409', async () => {
    await uploadFailing(409);
    expect(toastText()).toContain('limit');
  });

  it('names the size problem on 413', async () => {
    await uploadFailing(413);
    expect(toastText()).toContain('too large');
  });

  it('falls back to a generic retry line on anything else', async () => {
    await uploadFailing(429);
    expect(toastText()).toContain('Try again');
  });

  it('toasts when the request itself fails', async () => {
    globalThis.fetch = vi.fn(() => Promise.reject(new Error('network')));
    btn.click();

    choose(gpxFile());
    await Promise.resolve();
    await Promise.resolve();

    expect(toastText()).toContain('Try again');
  });

  it('does not re-read the list when the upload failed', async () => {
    await uploadFailing(400);

    // One call for the open, and no second one — a refetch here would
    // suggest something had changed.
    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
  });
});

describe('a row removed from the panel', () => {
  it('emits telemetry when the row’s own Remove form succeeds', () => {
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = '<ul><li><form id="rm" data-row-remove></form></li></ul>';
    const xhr = {};

    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr: xhr, elt: rows.querySelector('#rm') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { xhr: xhr, successful: true },
      }),
    );

    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.route.deleted', {});
  });

  it('re-reads the list, so the empty state arrives with the last row', () => {
    // The row's own hx-swap empties one <li> and nothing else, so a panel
    // that has just lost its last route keeps rendering as a list of none:
    // routes:list's empty state is a server-side clause and only a fresh
    // response can carry it. Hugo, deleting the last row: it "doesn't show
    // until you refresh the page".
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = '<ul><li><form id="rm" data-row-remove></form></li></ul>';
    globalThis.htmx.ajax.mockClear();
    const xhr = {};

    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr: xhr, elt: rows.querySelector('#rm') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { xhr: xhr, successful: true },
      }),
    );

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });

  it('tells the map, so the deleted route’s line goes with the row', () => {
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = '<ul><li><form id="rm" data-row-remove></form></li></ul>';
    const xhr = {};

    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr: xhr, elt: rows.querySelector('#rm') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { xhr: xhr, successful: true },
      }),
    );

    expect(changed).toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', changed);
  });

  it('ignores an HTMX request from outside the panel’s rows', () => {
    // The mark rides the request's own xhr, so a request from one of the
    // other three panels on this page cannot be mistaken for this one's.
    btn.click();
    const xhr = {};

    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr: xhr, elt: document.createElement('form') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', {
        detail: { xhr: xhr, successful: true },
      }),
    );

    expect(window.pwaTelemetry.emit).not.toHaveBeenCalled();
  });
});

describe('framing a route from its row', () => {
  // The panel's share of window.pwaRowFocus (covered on its own in
  // test_row_focus.js) is three lines: which overlay is ours, how this
  // sheet closes, and that the delegated handler asks about the name
  // before anything else. A missing wire is invisible from either side, so
  // it is asserted here.

  /** Put one row carrying `target` into the open panel. */
  function renderRow(target) {
    btn.click();
    sheet.querySelector('[data-routes-rows]').innerHTML = `
      <ul><li data-row-renameable>
        <button data-row-label data-row-focus="${target}">Haute Route</button>
      </li></ul>`;
    return sheet.querySelector('[data-row-focus]');
  }

  beforeEach(() => {
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
  });

  afterEach(() => {
    delete window.pwaMapFocus;
  });

  it('fits the route’s bbox and closes the panel', () => {
    // Closing matters most on a phone, where the sheet is a full-width
    // bottom dock covering the map it just flew.
    renderRow('7.1,46.0,7.3,46.2').click();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
    expect(sheet.hidden).toBe(true);
  });

  it('switches the routes overlay on first', () => {
    // A user who switched the overlay off would otherwise fly to an empty
    // map (it defaults ON since SNOW-1731).
    renderRow('7.1,46.0,7.3,46.2').click();

    expect(window.pwaRoutesOverlay.show).toHaveBeenCalledOnce();
  });

  it('does not treat the name as a rename', () => {
    // The two controls are the name and the pencil, and SNOW-658 settled
    // that they stay different controls.
    const row = renderRow('7.1,46.0,7.3,46.2');
    row.click();

    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});

describe('opening a line from its row (SNOW-1731)', () => {
  // Every row is a line on the map now, and a press opens its sheet as a
  // tap on the line does: a trip's through window.pwaTripOpener without
  // moving the day, a route's through window.pwaRouteOpener, framed.

  /** Put one row with `attrs` on its name into the open panel. */
  function renderRow(attrs) {
    btn.click();
    sheet.querySelector('[data-routes-rows]').innerHTML = `
      <ul><li data-row-renameable>
        <button data-row-label data-row-focus="7.1,46.0,7.3,46.2" ${attrs}>Haute Route</button>
      </li></ul>`;
    return sheet.querySelector('[data-row-label]');
  }

  beforeEach(() => {
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    window.pwaTripOpener = { open: vi.fn(() => Promise.resolve(true)) };
    window.pwaRouteOpener = { open: vi.fn(() => true) };
  });

  afterEach(() => {
    delete window.pwaMapFocus;
    delete window.pwaTripOpener;
    delete window.pwaRouteOpener;
  });

  it("opens a trip's sheet on its line, leaving the day, and closes the panel", () => {
    renderRow('data-trip-open="t-1"').click();

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('t-1', { moveDate: false });
    expect(window.pwaMapFocus.bounds).not.toHaveBeenCalled();
    expect(window.pwaRoutesOverlay.show).toHaveBeenCalledOnce();
    expect(sheet.hidden).toBe(true);
  });

  it("opens a route's sheet, framed, and closes the panel", () => {
    renderRow('data-route-open="r-1"').click();

    expect(window.pwaRouteOpener.open).toHaveBeenCalledWith('r-1', { frame: true });
    expect(window.pwaMapFocus.bounds).not.toHaveBeenCalled();
    expect(sheet.hidden).toBe(true);
  });

  it("frames a trip's line when its sheet cannot be read (offline)", async () => {
    window.pwaTripOpener.open = vi.fn(() => Promise.resolve(false));

    renderRow('data-trip-open="t-1"').click();
    await settle();

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('t-1', { moveDate: false });
    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
  });

  it("frames a trip's line when opening it throws", async () => {
    window.pwaTripOpener.open = vi.fn(() => Promise.reject(new Error('offline')));

    renderRow('data-trip-open="t-1"').click();
    await settle();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
  });

  it("does not frame a trip's line once its sheet opened", async () => {
    renderRow('data-trip-open="t-1"').click();
    await settle();

    expect(window.pwaMapFocus.bounds).not.toHaveBeenCalled();
  });

  it("opens a planned trip's row as before: the day left, Routes on", () => {
    renderRow('data-trip-open="t-1" data-trip-kind="planned"').click();

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('t-1', { moveDate: false });
    expect(window.pwaRoutesOverlay.show).toHaveBeenCalledOnce();
  });

  it("opens a recorded day's row on its day, leaving Routes alone (SNOW-1742)", () => {
    renderRow('data-trip-open="t-1" data-trip-kind="recorded"').click();

    expect(window.pwaTripOpener.open).toHaveBeenCalledWith('t-1', { moveDate: true });
    expect(window.pwaRoutesOverlay.show).not.toHaveBeenCalled();
    expect(sheet.hidden).toBe(true);
  });

  it("frames a recorded day offline without switching Routes on (SNOW-1742)", async () => {
    window.pwaTripOpener.open = vi.fn(() => Promise.resolve(false));

    renderRow('data-trip-open="t-1" data-trip-kind="recorded"').click();
    await settle();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
    expect(window.pwaRoutesOverlay.show).not.toHaveBeenCalled();
  });

  it("moves a recorded day offline to its day before framing it (SNOW-1742)", async () => {
    const order = [];
    window.pwaTripOpener.open = vi.fn(() => Promise.resolve(false));
    window.pwaTripOpener.revealRecordedDay = vi.fn(() => {
      order.push('day');
      return Promise.resolve(true);
    });
    window.pwaMapFocus.bounds = vi.fn(() => { order.push('frame'); });

    renderRow('data-trip-open="t-1" data-trip-kind="recorded"').click();
    await settle();

    expect(window.pwaTripOpener.revealRecordedDay).toHaveBeenCalledWith('t-1');
    expect(order).toEqual(['day', 'frame']);
    expect(window.pwaRoutesOverlay.show).not.toHaveBeenCalled();
  });

  it("still frames a recorded day offline when its day is not held (SNOW-1742)", async () => {
    window.pwaTripOpener.open = vi.fn(() => Promise.resolve(false));
    window.pwaTripOpener.revealRecordedDay = vi.fn(() => Promise.reject(new Error('no cache')));

    renderRow('data-trip-open="t-1" data-trip-kind="recorded"').click();
    await settle();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
  });

  it("moves no day for a planned trip's row offline (SNOW-1742)", async () => {
    window.pwaTripOpener.open = vi.fn(() => Promise.resolve(false));
    window.pwaTripOpener.revealRecordedDay = vi.fn(() => Promise.resolve(true));

    renderRow('data-trip-open="t-1" data-trip-kind="planned"').click();
    await settle();

    expect(window.pwaTripOpener.revealRecordedDay).not.toHaveBeenCalled();
    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
  });

  it('frames a route the map does not hold yet, as a press did before', () => {
    window.pwaRouteOpener.open = vi.fn(() => false);

    renderRow('data-route-open="r-1"').click();

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith([7.1, 46.0, 7.3, 46.2]);
  });

  it.each(['snowdesk:trips-changed', 'trip-line-changed'])(
    'reads the rows again on %s, while open',
    (name) => {
      btn.click();
      globalThis.htmx.ajax.mockClear();

      document.dispatchEvent(new CustomEvent(name));

      expect(globalThis.htmx.ajax).toHaveBeenCalledOnce();
      expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
    },
  );
});

// ---------------------------------------------------------------------------
// Forced-offline gating (SNOW-748) — the account menu's offline-mode toggle
// can put the
// app in an offline mode while the interface stays up. An upload is
// online-only, and "online" has to mean the mode the user chose, not the
// state of the radio: `navigator.onLine` is true throughout the first two
// cases below. The `auto` case is the regression guard — a swap that refused
// every upload would satisfy the forced ones on its own.
// ---------------------------------------------------------------------------

describe('forced-offline gating (SNOW-748)', () => {
  afterEach(() => {
    delete window.pwaConnectivity;
  });

  it('refuses the picker under a forced mode, with the interface up', () => {
    window.pwaConnectivity = { isOnline: () => false };
    expect(navigator.onLine).toBe(true);
    const picker = vi.spyOn(uploadInput, 'click');
    btn.click();

    addCta().click();

    expect(picker).not.toHaveBeenCalled();
    expect(toastText()).toContain('online');
  });

  it('refuses the upload itself under a forced mode', () => {
    // The second gate, in `upload()` — the picker may already have been open
    // when the toggle was pressed, so the choice has to be refused too rather
    // than posted over a connection the user asked the app not to spend.
    btn.click();
    window.pwaConnectivity = { isOnline: () => false };

    choose(gpxFile());

    expect(globalThis.fetch).not.toHaveBeenCalled();
    expect(toastText()).toContain('online');
  });

  it('still opens the picker and posts under the auto mode', async () => {
    window.pwaConnectivity = { isOnline: () => true };
    const picker = vi.spyOn(uploadInput, 'click');
    btn.click();

    addCta().click();
    expect(picker).toHaveBeenCalledTimes(1);

    choose(gpxFile());
    await Promise.resolve();

    expect(globalThis.fetch).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch.mock.calls[0][0]).toBe(CREATE_URL);
  });
});

// ---------------------------------------------------------------------------
// A refused claim, and a claim made somewhere else.
//
// Both are gaps between the panel and the two things it does not own: HTMX's
// own default response handling, and the map popup's Save.
// ---------------------------------------------------------------------------

describe('a claim the server refused', () => {
  /** Put one pending (unclaimed) row into the open panel.
   *
   * The shape routes:list renders for a followed-but-unclaimed share: the
   * row's DOM id is `route-share-<token>`, which is also the `hx-target`
   * its own Save form posts to.
   *
   * @param {string} token The share token, as the server writes it.
   * @returns {HTMLElement} The row element.
   */
  function renderPendingRow(token) {
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-share-${token}">
      <form data-row-claimed hx-post="/routes/partials/share/${token}/claim/"
            hx-target="#route-share-${token}" hx-swap="outerHTML"></form>
    </li></ul>`;
    return rows.querySelector(`#route-share-${token}`);
  }

  /** Fire htmx's own beforeSwap for a response aimed at `target`.
   *
   * `shouldSwap: false` is what htmx 2 puts in the detail for the whole
   * 4xx/5xx range, which is the behaviour under test.
   *
   * @param {HTMLElement} target The element htmx would swap into.
   * @param {number} status The response status.
   * @returns {object} The detail, after every listener has seen it.
   */
  function beforeSwap(target, status) {
    const detail = {
      xhr: { status: status },
      target: target,
      shouldSwap: false,
      isError: true,
    };
    document.dispatchEvent(new CustomEvent('htmx:beforeSwap', { detail: detail }));
    return detail;
  }

  it('swaps the 409 limit body htmx would have discarded', () => {
    // route_share_claim renders _route_limit.html on a 409 and htmx throws
    // it away, so a user at their saved-route cap pressed Save and saw
    // nothing happen at all.
    const row = renderPendingRow('tok');

    expect(beforeSwap(row, 409).shouldSwap).toBe(true);
  });

  it('does the same for every other status the endpoint explains', () => {
    const row = renderPendingRow('tok');

    for (const status of [403, 404, 429]) {
      expect(beforeSwap(row, status).shouldSwap).toBe(true);
    }
  });

  it('leaves a status the endpoint does not author alone', () => {
    // A 5xx body is a proxy's error page, which explains less in a route
    // row than the row the user was already looking at.
    const row = renderPendingRow('tok');

    expect(beforeSwap(row, 500).shouldSwap).toBe(false);
  });

  it('leaves another surface’s target alone', () => {
    // Four panels share this document, and forcing the whole 4xx range to
    // swap globally would push every one of their error bodies onto the
    // page.
    renderPendingRow('tok');
    const other = document.createElement('div');
    other.id = 'favourite-abc';
    sheet.appendChild(other);

    expect(beforeSwap(other, 409).shouldSwap).toBe(false);
  });

  it('leaves a row outside this panel alone', () => {
    // The same id, rendered by the account page's own list — which has no
    // claim form and no handler for one.
    renderPendingRow('tok');
    const elsewhere = document.createElement('li');
    elsewhere.id = 'route-share-tok';

    expect(beforeSwap(elsewhere, 409).shouldSwap).toBe(false);
  });

  it('swaps the same bodies for a pending upload\'s row (SNOW-1542)', () => {
    // A route carried over from the GPX Explorer: one fixed row id, its
    // Save posting to routes:upload_claim, which answers the same 409.
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-upload-pending">
      <form data-row-claimed hx-post="/routes/partials/upload/claim/"
            hx-target="#route-upload-pending" hx-swap="outerHTML"></form>
    </li></ul>`;
    const row = rows.querySelector('#route-upload-pending');

    expect(beforeSwap(row, 409).shouldSwap).toBe(true);
    expect(beforeSwap(row, 500).shouldSwap).toBe(false);
  });

  it('keeps isError true, so the failure does not re-read the list', () => {
    // htmx derives detail.successful from it, and window.pwaRowRemoved's
    // claim watcher fires on a successful request — clearing it would
    // refetch the list straight over the message just swapped in, leaving
    // the user with no explanation again.
    const row = renderPendingRow('tok');

    expect(beforeSwap(row, 409).isError).toBe(true);
  });
});

describe('a carried-over track saved as a tour (SNOW-1562)', () => {
  /**
   * Save the pending upload's row, the server answering with `body`.
   *
   * @param {string} body The claim's answer.
   */
  function claimAnswering(body) {
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-upload-pending">
      <form data-row-claimed hx-post="/routes/partials/upload/claim/"
            hx-target="#route-upload-pending" hx-swap="outerHTML"></form>
    </li></ul>`;
    const xhr = { responseText: body };
    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr: xhr, elt: rows.querySelector('[data-row-claimed]') },
      }),
    );
    // The swap takes the form out of the page before the request ends.
    rows.querySelector('#route-upload-pending').remove();
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr: xhr, successful: true } }),
    );
  }

  it('shows the tour card, which offers Trips, and still tells the map', () => {
    const changed = vi.fn();
    const tripsChanged = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    document.addEventListener('snowdesk:trips-changed', tripsChanged);

    claimAnswering('<ul data-upload-tour="abc"><li></li></ul>' + TOUR_ACTIONS);

    expect(sheet.textContent).toContain('Trip saved!');
    expect(sheet.querySelector('[data-tour-actions-slot] [data-tour-action="add-to"]')).not.toBeNull();
    expect(changed).toHaveBeenCalled();
    // SNOW-1731: and the new Recorded line is drawn.
    expect(tripsChanged).toHaveBeenCalledOnce();
    document.removeEventListener('snowdesk:routes-changed', changed);
    document.removeEventListener('snowdesk:trips-changed', tripsChanged);
  });

  it('leaves a route\'s Save to the list', () => {
    const tripsChanged = vi.fn();
    document.addEventListener('snowdesk:trips-changed', tripsChanged);

    claimAnswering('<li id="route-abc"></li>');
    document.removeEventListener('snowdesk:trips-changed', tripsChanged);

    expect(sheet.textContent).not.toContain('Trip saved!');
    expect(tripsChanged).not.toHaveBeenCalled();
  });
});

describe('a route claimed from the map popup', () => {
  // The rail's Save (static/js/map.js's buildRouteClaimCta) claims with a
  // plain fetch, so none of the HTMX mark-pairs above ever see it. A panel
  // left open behind the popup went on listing the route as pending, with a
  // Save that would 404, until it was closed and reopened.

  it('re-reads the rows when the map announces the change', () => {
    btn.click();
    globalThis.htmx.ajax.mockClear();

    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed'));

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });

  it('costs nothing while the panel is shut', () => {
    // Closing hides the sheet without emptying it, so the rows container is
    // still findable — and the next open re-clones the body and re-reads the
    // list anyway.
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed'));

    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });
});

describe('sharing a row (SNOW-764; Share line since SNOW-1733)', () => {
  // window.pwaShare is frozen, so its functions cannot be spied on (the
  // same property every window.pwa* bridge has). The platform APIs
  // underneath it are stubbed instead, which has the better property of
  // exercising the real helper — the branch that must NOT copy after a
  // cancelled sheet is the one worth testing end to end. jsdom's
  // `navigator` is a getter-only accessor, so it is swapped with
  // vi.stubGlobal (undone by vi.unstubAllGlobals), never by assignment.

  /** Install a navigator with the given share/clipboard behaviour.
   *
   * @param {object} parts Partial navigator — `share` and/or `clipboard`.
   * @returns {void}
   */
  function stubNavigator(parts) {
    vi.stubGlobal('navigator', Object.assign({ onLine: true }, parts));
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  /** Put one owned row, carrying a Share line control, into the panel.
   *
   * The row is the shape routes:list renders for the map variant — only
   * the hooks the delegated handler reads matter here, since the button is
   * server-rendered and this module never builds one: the endpoint and
   * the share sheet's title.
   *
   * @param {string} uuid The route's uuid, as the server writes it.
   * @returns {HTMLElement} The Share line button.
   */
  function renderShareRow(uuid) {
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li><button type="button"
      data-line-share-url="/l/route/${uuid}/share/" data-share-title="Haute Route"
      aria-label="Share it"></button></li></ul>`;
    return rows.querySelector('[data-line-share-url]');
  }

  /** Answer the mint endpoint with a share URL.
   *
   * @returns {void}
   */
  function mintSucceeds() {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ url: 'https://snowdesk.info/l/tok/' }),
      }),
    );
  }

  it('asks the endpoint on the button for the link, then shares it titled', async () => {
    mintSucceeds();
    const share = vi.fn(() => Promise.resolve());
    stubNavigator({ share: share });
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(share).toHaveBeenCalled());

    expect(globalThis.fetch.mock.calls[0][0]).toBe('/l/route/abc-123/share/');
    expect(share.mock.calls[0][0].url).toBe('https://snowdesk.info/l/tok/');
    expect(share.mock.calls[0][0].title).toBe('Haute Route');
  });

  it("shares a trip's line from its row's bare icon the same way", async () => {
    mintSucceeds();
    const share = vi.fn(() => Promise.resolve());
    stubNavigator({ share: share });
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-trip-t1"><button type="button"
      data-line-share-url="/l/trip/t1/share/" data-share-title="Pigne"
      aria-label="Share the line of Pigne"></button></li></ul>`;

    rows.querySelector('[data-line-share-url]').click();
    await vi.waitFor(() => expect(share).toHaveBeenCalled());

    expect(globalThis.fetch.mock.calls[0][0]).toBe('/l/trip/t1/share/');
    expect(share.mock.calls[0][0].title).toBe('Pigne');
  });

  it('reads the routes feed again once a route row\'s link is live', async () => {
    mintSucceeds();
    stubNavigator({ share: vi.fn(() => Promise.resolve()) });
    const routes = vi.fn();
    const trips = vi.fn();
    document.addEventListener('snowdesk:routes-changed', routes);
    document.addEventListener('snowdesk:trips-changed', trips);
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(routes).toHaveBeenCalled());

    expect(trips).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', routes);
    document.removeEventListener('snowdesk:trips-changed', trips);
  });

  it('reads the trips feed again once a trip row\'s link is live', async () => {
    mintSucceeds();
    stubNavigator({ share: vi.fn(() => Promise.resolve()) });
    const trips = vi.fn();
    document.addEventListener('snowdesk:trips-changed', trips);
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-trip-t1"><button type="button"
      data-line-share-url="/l/trip/t1/share/" data-line-kind="trip"
      data-share-title="Pigne" aria-label="Share the line of Pigne"></button></li></ul>`;

    rows.querySelector('[data-line-share-url]').click();
    await vi.waitFor(() => expect(trips).toHaveBeenCalled());
    document.removeEventListener('snowdesk:trips-changed', trips);
  });

  it('reads no feed again when the link could not be made', async () => {
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: false, json: () => Promise.resolve({}) }));
    stubNavigator({ share: vi.fn(() => Promise.resolve()) });
    const routes = vi.fn();
    document.addEventListener('snowdesk:routes-changed', routes);
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(toastText()).not.toBe(''));

    expect(routes).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:routes-changed', routes);
  });

  it('says nothing when the native sheet took it', async () => {
    mintSucceeds();
    const share = vi.fn(() => Promise.resolve());
    stubNavigator({ share: share });
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(share).toHaveBeenCalled());

    expect(toastText()).not.toContain('Link copied');
  });

  it('neither copies nor announces when the user cancels the sheet', async () => {
    // Announcing a copy here would contradict the user's own decision, and
    // performing one would do the thing they just declined.
    mintSucceeds();
    const abort = new Error('cancelled');
    abort.name = 'AbortError';
    const writeText = vi.fn(() => Promise.resolve());
    const share = vi.fn(() => Promise.reject(abort));
    stubNavigator({ share: share, clipboard: { writeText: writeText } });
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(share).toHaveBeenCalled());

    expect(writeText).not.toHaveBeenCalled();
    expect(toastText()).not.toContain('Link copied');
  });

  it('confirms a clipboard copy, which has no other visible sign', async () => {
    mintSucceeds();
    stubNavigator({ clipboard: { writeText: vi.fn(() => Promise.resolve()) } });
    btn.click();

    renderShareRow('abc-123').click();

    await vi.waitFor(() => expect(toastText()).toContain('Link copied'));
  });

  it('reports a failed mint', async () => {
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: false, status: 404 }));
    stubNavigator({ share: vi.fn(() => Promise.resolve()) });
    btn.click();

    renderShareRow('abc-123').click();

    await vi.waitFor(() => expect(toastText()).toContain("couldn't be created"));
  });

  it('emits the share telemetry only once a link exists', async () => {
    // A tap that failed to mint has shared nothing.
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: false, status: 500 }));
    stubNavigator({ share: vi.fn(() => Promise.resolve()) });
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(toastText()).toContain("couldn't be created"));

    expect(window.pwaTelemetry.emit).not.toHaveBeenCalledWith(
      'map.route.shared',
      expect.anything(),
    );
  });

  it('emits it when the link is minted', async () => {
    mintSucceeds();
    const share = vi.fn(() => Promise.resolve());
    stubNavigator({ share: share });
    btn.click();

    renderShareRow('abc-123').click();
    await vi.waitFor(() => expect(share).toHaveBeenCalled());

    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.route.shared', {});
  });

});


describe('the sheet-level bridge (SNOW-803)', () => {
  it('exposes window.pwaRoutesSheet.open(), which opens the panel like a tap', () => {
    expect(Object.isFrozen(window.pwaRoutesSheet)).toBe(true);
    window.pwaRoutesSheet.open();
    expect(window.pwaRoutesSheet.isOpen()).toBe(true);
    expect(sheet.hidden).toBe(false);
    expect(sheet.querySelector('[data-routes-rows]')).not.toBeNull();
    window.pwaRoutesSheet.close();
    expect(window.pwaRoutesSheet.isOpen()).toBe(false);
  });
});


describe("removing a row from inside the row's menu (SNOW-830)", () => {
  // The trash used to be a 44x44 control a user aimed at directly; it is
  // now one item in the row's "…" menu, where a mis-tap costs a route
  // with no way back. The confirm is a delegated `submit` on the sheet
  // rather than `hx-confirm`, because the message is translated and names
  // the row — neither of which a template attribute literal can be.
  // THE CONFIRM IS NOT TESTED HERE, and the four tests that were are
  // gone. They dispatched a synthetic `submit` into a jsdom document with
  // no htmx in it, so the sheet's delegated listener was the only handler
  // on the event and `defaultPrevented` came back true. In a real browser
  // htmx binds to the FORM — a descendant — so its handler ran first and
  // the DELETE was already away; declining the dialogue removed the route
  // anyway. The tests passed for the whole of that bug's life.
  //
  // The confirm is now `hx-confirm` on the form, which htmx owns, and the
  // assertion that it is rendered lives where it can be made against real
  // markup: tests/routes/test_views.py's TestRouteRowMenu. Reproducing
  // htmx's own event ordering in jsdom would be testing htmx, not us.

  /** Put one owned row into the open panel, its controls inside a menu.
   *
   * The shape routes:list renders since SNOW-830 — the four controls
   * moved inside `[data-overflow-menu]` in the same `<li>`, which is what
   * these tests have to prove the delegated readers survived.
   *
   * @param {string} uuid The route's uuid, as the server writes it.
   * @returns {HTMLElement} The row's `<li>`.
   */
  function renderMenuRow(uuid) {
    const rows = sheet.querySelector('[data-routes-rows]');
    rows.innerHTML = `<ul><li id="route-${uuid}" data-row-renameable>
      <span data-row-label>Haute Route</span>
      <input type="text" data-row-rename-input hidden aria-label="Route name">
      <div data-overflow-menu>
        <button type="button" data-overflow-trigger aria-expanded="false"></button>
        <ul role="menu" hidden>
          <li role="none"><button type="button" role="menuitem"
            data-route-share="${uuid}" data-line-share-url="/l/route/${uuid}/share/"
            aria-label="Share the line of Haute Route"></button></li>
          <li role="none"><button type="button" role="menuitem" data-row-rename
            data-route-rename="${uuid}" aria-label="Rename Haute Route"></button></li>
          <li role="none"><form data-row-remove hx-post="/routes/partials/${uuid}/delete/"
            hx-target="#route-${uuid}" hx-swap="outerHTML">
            <button type="submit" role="menuitem" aria-label="Remove Haute Route"></button>
          </form></li>
        </ul>
      </div>
    </li></ul>`;
    return rows.querySelector('li');
  }

  it('still resolves Share from inside the menu, by closest() and not by depth', () => {
    // The whole premise of SNOW-830's markup change: every delegated
    // reader walks UP from the clicked element, so a control nested two
    // levels deeper is the same control.
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        json: () => Promise.resolve({ url: 'https://snowdesk.info/routes/s/tok/' }),
      }),
    );
    btn.click();
    const row = renderMenuRow('abc-123');

    row.querySelector('[data-route-share]').click();

    expect(globalThis.fetch.mock.calls[0][0]).toBe('/l/route/abc-123/share/');
  });

  it('still opens the inline editor from a Rename inside the menu', () => {
    btn.click();
    const row = renderMenuRow('abc-123');

    row.querySelector('[data-row-rename]').click();

    expect(row.querySelector('[data-row-rename-input]').hidden).toBe(false);
  });
});

// SNOW-1516: the roundel is `aria-expanded` while its sheet is open, and
// map.css inverts it then. The sheet is Saved › Routes, so
// static/js/saved_panel.js paints it, and this block loads it beside
// routes.js to pin the pair as the map runs them.
describe("the roundel's open state (SNOW-1516)", () => {
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

  beforeAll(async () => {
    await import('../../static/js/saved_panel.js');
  });

  afterAll(() => {
    delete window.pwaSavedPanel;
  });

  it('is expanded while the panel is open, and not once it closes', async () => {
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    btn.click();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    btn.click();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('follows the panel closed from elsewhere', async () => {
    btn.click();
    await settle();
    window.pwaRoutesSheet.close();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });
});


describe("a recorded trip's card actions (SNOW-1568)", () => {
  it('shows the joined trip\'s card after Add to', async () => {
    await uploadTripThenAnswer({
      ok: true,
      status: 200,
      body:
        '<ul data-upload-tour="p-1"><li><span data-row-notice>Added to Mont Fort.</span></li></ul>' +
        '<div data-tour-actions><a href="/map/?trip=p-1">Open trip</a></div>',
    });
    const changed = vi.fn();
    const tripsChanged = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    document.addEventListener('snowdesk:trips-changed', tripsChanged);

    submitAction('add-to');
    await settleUpload();
    document.removeEventListener('snowdesk:routes-changed', changed);
    document.removeEventListener('snowdesk:trips-changed', tripsChanged);

    // The upload's trip is gone, so the routes feed is read again (SNOW-1568).
    expect(changed).toHaveBeenCalled();
    // SNOW-1731: and the trips' lines, the plan now Recorded.
    expect(tripsChanged).toHaveBeenCalledOnce();

    const [url, init] = globalThis.fetch.mock.calls[0];
    expect(url).toContain('/trips/partials/p-1/attach-recording/');
    expect(init.method).toBe('POST');
    expect(init.headers['HX-Request']).toBe('true');
    expect(init.headers['X-CSRFToken']).toBe('tok');
    expect(init.body.get('source')).toBe('t-1');
    expect(sheet.querySelector('[data-route-tour-notice]').textContent).toBe('Added to Mont Fort.');
    expect(sheet.querySelector('a[href="/map/?trip=p-1"]')).not.toBeNull();
    expect(sheet.querySelector('[data-tour-action="add-to"]')).toBeNull();
  });

  it('toasts a refusal that carries markup, and swaps nothing in (SNOW-1738)', async () => {
    await uploadTripThenAnswer({
      ok: false,
      status: 409,
      body: '<div role="alert">Refused.</div>',
    });

    submitAction('add-to');
    await settleUpload();

    expect(toastText()).toContain('Try again');
    expect(sheet.querySelector('[role="alert"]')).toBeNull();
    expect(sheet.querySelector('[data-tour-action="add-to"] form')).not.toBeNull();
  });

  it('toasts a refusal with nothing to show', async () => {
    await uploadTripThenAnswer({ ok: false, status: 409, body: 'That trip already has one.' });

    submitAction('add-to');
    await settleUpload();

    expect(toastText()).toContain('Try again');
    expect(sheet.querySelector('[data-tour-action="add-to"] button').disabled).toBe(false);
  });
});

describe('the upload card stays open and names what was made (SNOW-1734)', () => {
  const ROUTE_UUID = '11111111-2222-3333-4444-555555555555';
  const TRIP_UUID = '66666666-7777-8888-9999-000000000000';
  const JOINED_UUID = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee';

  /** route_create's owned row, with its rename hook and label. */
  function ownedRow() {
    return (
      `<li id="route-${ROUTE_UUID}"><button type="button" data-row-label ` +
      `data-row-focus="6.1,45.9,6.3,46.1">Haute Route</button>` +
      `<button type="button" data-row-rename data-route-rename="${ROUTE_UUID}">Rename</button></li>`
    );
  }

  /** A trip answer, as trips/partials/_tour_uploaded.html renders it. */
  function tripAnswer(uuid, name) {
    return (
      `<ul data-upload-tour="${uuid}"><li><button type="button" data-row-label>${name}</button>` +
      '<span data-row-notice>It is a trip on the day you skied.</span></li></ul>' +
      TOUR_ACTIONS
    );
  }

  /**
   * Point fetch at one answer for the upload, then everything after it at a
   * 200 the rename reads as accepted.
   *
   * @param {string} body The upload's answer.
   */
  function answerUploadWith(body) {
    let first = true;
    globalThis.fetch = vi.fn(() => {
      const answer = first ? body : '';
      first = false;
      return Promise.resolve({ ok: true, status: 200, text: () => Promise.resolve(answer) });
    });
  }

  /** Open Saved › Routes, tap +, which really clicks the input, and pick. */
  async function uploadThroughThePicker() {
    btn.click();
    addCta().click();
    choose(gpxFile());
    await settleUpload();
  }

  /** The card's name field. */
  function nameField() {
    return sheet.querySelector('[data-card-name-input]');
  }

  /** Type into the field and press a key on it. */
  function typeAndPress(value, key) {
    const input = nameField();
    input.value = value;
    input.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
  }

  /** The rename POSTs, skipping the upload's own. */
  function renameCalls() {
    return globalThis.fetch.mock.calls.filter(([url]) => String(url).includes('/rename/'));
  }

  it('keeps the sheet open on a route card with the name filled in', async () => {
    answerUploadWith(ownedRow());

    await uploadThroughThePicker();

    expect(sheet.hidden).toBe(false);
    expect(sheet.textContent).toContain('Route saved!');
    expect(nameField().value).toBe('Haute Route');
    expect(nameField().hidden).toBe(false);
  });

  it('offers Edit recording on the new route (SNOW-1741)', async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();

    const tools = sheet.querySelector('[data-route-confirmation-tools]');
    expect(tools.hidden).toBe(false);
    expect(sheet.querySelectorAll('[data-open-tool]')).toHaveLength(1);
    const edit = sheet.querySelector('[data-open-tool="edit"]');
    expect(edit.getAttribute('data-open-route')).toBe(ROUTE_UUID);

    const handleToolClick = vi.fn(() => true);
    window.pwaRecordingEdit = { handleToolClick };
    edit.querySelector('button').click();
    expect(handleToolClick).toHaveBeenCalled();
    delete window.pwaRecordingEdit;
  });

  it('keeps the sheet open on a trip card with the name filled in and a Close', async () => {
    answerUploadWith(tripAnswer(TRIP_UUID, 'Verbier · Sat 28 Nov'));

    await uploadThroughThePicker();

    expect(sheet.hidden).toBe(false);
    expect(sheet.textContent).toContain('Trip saved!');
    expect(nameField().value).toBe('Verbier · Sat 28 Nov');
    expect(sheet.querySelector('[data-action="dismiss"]')).not.toBeNull();
  });

  it('leaves Saved open on the routes list when the picker is cancelled', () => {
    btn.click();
    addCta().click();
    uploadInput.dispatchEvent(new Event('cancel', { bubbles: true }));

    expect(sheet.hidden).toBe(false);
    expect(sheet.querySelector('[data-routes-rows]')).not.toBeNull();
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("posts a changed route name to the route's rename URL and announces it", async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);

    typeAndPress('Vallée Blanche', 'Enter');
    await settleUpload();
    document.removeEventListener('snowdesk:routes-changed', changed);

    const [[url, init]] = renameCalls();
    expect(url).toBe(`/routes/partials/${ROUTE_UUID}/rename/`);
    expect(init.body).toBe('name=Vall%C3%A9e+Blanche');
    expect(init.keepalive).toBe(true);
    expect(changed).toHaveBeenCalledOnce();
    expect(sheet.hidden).toBe(false);
  });

  it("posts a changed trip name on blur to the trip's rename URL and announces it", async () => {
    answerUploadWith(tripAnswer(TRIP_UUID, 'Verbier · Sat 28 Nov'));
    await uploadThroughThePicker();
    const tripsChanged = vi.fn();
    document.addEventListener('snowdesk:trips-changed', tripsChanged);

    nameField().value = 'Mont Fort loop';
    nameField().dispatchEvent(new FocusEvent('blur'));
    await settleUpload();
    document.removeEventListener('snowdesk:trips-changed', tripsChanged);

    const [[url, init]] = renameCalls();
    expect(url).toBe(`/trips/partials/${TRIP_UUID}/rename/`);
    expect(init.body).toBe('name=Mont+Fort+loop');
    expect(tripsChanged).toHaveBeenCalledOnce();
  });

  it('writes nothing for an unchanged or empty name, and restores the empty one', async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();

    typeAndPress('Haute Route', 'Enter');
    typeAndPress('   ', 'Enter');
    await settleUpload();

    expect(renameCalls()).toHaveLength(0);
    expect(nameField().value).toBe('Haute Route');
  });

  it('restores the name on Escape and keeps the sheet open', async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();

    typeAndPress('Something else', 'Escape');
    nameField().dispatchEvent(new FocusEvent('blur'));
    await settleUpload();

    expect(nameField().value).toBe('Haute Route');
    expect(sheet.hidden).toBe(false);
    expect(renameCalls()).toHaveLength(0);
  });

  it('toasts a refused save and puts the old name back', async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();
    globalThis.fetch = vi.fn(() => Promise.resolve({ ok: false, status: 400 }));

    typeAndPress('Vallée Blanche', 'Enter');
    await settleUpload();

    expect(toastText()).toContain("couldn't be saved");
    expect(nameField().value).toBe('Haute Route');
  });

  it('holds a second save until the first settles, then sends the latest name', async () => {
    answerUploadWith(ownedRow());
    await uploadThroughThePicker();
    let release;
    globalThis.fetch = vi.fn(
      () =>
        new Promise((resolve) => {
          release = () => resolve({ ok: true, status: 200, text: () => Promise.resolve('') });
        }),
    );

    typeAndPress('First name', 'Enter');
    typeAndPress('Second name', 'Enter');
    typeAndPress('Final name', 'Enter');
    expect(renameCalls()).toHaveLength(1);

    release();
    await settleUpload();
    release();
    await settleUpload();

    const bodies = renameCalls().map(([, init]) => init.body);
    expect(bodies).toEqual(['name=First+name', 'name=Final+name']);
    expect(nameField().value).toBe('Final name');
  });

  it("names the joined trip after Add to, and renames that trip", async () => {
    answerUploadWith(tripAnswer(TRIP_UUID, 'Verbier · Sat 28 Nov'));
    await uploadThroughThePicker();
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(tripAnswer(JOINED_UUID, 'Mont Fort')),
      }),
    );

    submitAction('add-to');
    await settleUpload();
    expect(nameField().value).toBe('Mont Fort');

    typeAndPress('Mont Fort traverse', 'Enter');
    await settleUpload();
    const [[url]] = renameCalls();
    expect(url).toBe(`/trips/partials/${JOINED_UUID}/rename/`);
  });
});
