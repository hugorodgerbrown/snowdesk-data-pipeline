/*
 * tests/js/test_report_panel.js — Vitest DOM tests for SNOW-658's
 * field-observation panel (static/js/report.js).
 *
 * The roundel used to ask the map for a GPS fix on the first tap, and the
 * "Community reports" map layer was toggled from a row in the layers menu.
 * This ticket collapses the two: the roundel opens a PANEL listing the
 * user's own reports, filing one is an action inside it, and the panel owns
 * the overlay switch. SNOW-1481 moved the panel to Saved › Observations
 * (window.pwaReportSheet.open()) and gave the binoculars roundel its one
 * tap back: it started a report, in a sheet marked `data-report-direct`.
 * SNOW-1515 reversed that: the binoculars open Saved › Observations, and
 * the direct form is the hold bar's Report and a region's "Report what you
 * see". tests/js/test_report_location_flow.js still covers the
 * location state machine that CTA starts; this file covers the panel around
 * it, and mirrors tests/js/test_favourites_panel.js, which is the same
 * treatment applied to the other roundel in the same ticket.
 *
 * SNOW-886 adds the create's own share of the same behaviour: filing a
 * report switches the community-reports layer on and puts the camera on
 * it, the two steps pressing an existing row already took. The case worth
 * the extra test is the one a browser click cannot easily reach — a MANUAL
 * report carries NO coordinates, and that create must still switch the
 * layer on while moving nothing, rather than flying the map to NaN.
 *
 * SNOW-1516: the binoculars are `aria-expanded` while their sheet is open,
 * as Saved › Observations or as a direct form, and map.css inverts them
 * then. static/js/saved_panel.js paints it, so the last block loads it
 * beside this module.
 *
 * `IS_ELIGIBLE` is captured once when the IIFE runs, so the two ineligible
 * states keep their own files (test_report_gate_anonymous.js,
 * test_report_gate_unverified.js).
 */

import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/row_focus.js';
import '../../static/js/row_removed.js';
import '../../static/js/map_sheet.js';

const LIST_URL = '/partials/report/list/';
const FORM_URL = '/partials/report/form/';

document.body.innerHTML = `
  <button id="report-btn" data-saved-choice="observations"
          data-report-eligible="true"
          data-report-unverified="false"
          data-signin-url="/sign-in/"
          data-report-list-url="${LIST_URL}"
          data-report-form-url="${FORM_URL}"></button>
  <div id="report-sheet" hidden></div>
  <div id="map-sheet-toast" class="hidden"><span data-toast-body></span></div>
  <template id="report-list-template">
    <div>
      <button type="button" data-panel-add data-testid="saved-add-roundel">+</button>
      <div data-report-gate></div>
      <div data-report-rows><p>Loading your reports…</p></div>
      <button type="button" data-panel-add>New observation</button>
    </div>
  </template>
`;

// `process` is stubbed alongside `ajax` because SNOW-661's repaint from cache
// binds the rows it paints — nothing else in this file reaches it.
globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/report.js');
// SNOW-1520: the roundel's tap is Saved's (window.pwaSavedPanel.openAt).
await import('../../static/js/saved_panel.js');

const btn = document.getElementById('report-btn');
const sheet = document.getElementById('report-sheet');

/**
 * Open the panel, as Saved › Observations and the binoculars roundel do
 * (SNOW-1515 — the roundel has its own block below).
 *
 * @returns {void}
 */
function openPanel() {
  window.pwaReportSheet.open();
}

/**
 * Close the panel and open it again.
 *
 * @returns {void}
 */
function reopen() {
  window.pwaReportSheet.close();
  openPanel();
}

/** The rows container inside the currently-rendered panel body. */
function rows() {
  return sheet.querySelector('[data-report-rows]');
}

/**
 * Let a failed list load's cache read settle (SNOW-661).
 *
 * The failure handler asks static/js/observations_offline.js before it draws
 * anything, so what the panel shows is one turn of the event loop behind the
 * event that failed it.
 *
 * @returns {Promise<void>}
 */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 0));
}

/**
 * Stand in for the offline row store, which is its own module and its own
 * test file (test_observations_offline.js) — what is asserted here is what
 * this panel does with the answer.
 *
 * @param {?object} record The cached row, or null for a cold device.
 * @returns {void}
 */
function stubCache(record) {
  window.pwaObservationsOffline = {
    read: () => Promise.resolve(record),
    write: () => Promise.resolve(),
  };
}

let overlay;

beforeEach(() => {
  globalThis.htmx.ajax.mockClear();
  overlay = { show: vi.fn(), hide: vi.fn(), isEnabled: vi.fn(() => false) };
  window.pwaCommunityReportsOverlay = overlay;
  window.PlacePicker = { activate: vi.fn(), deactivate: vi.fn() };
});

afterEach(() => {
  // `locating` is module-private and one-way until the control answers —
  // settle any pending fix so a later test is not wedged. Harmless when
  // nothing is pending: no listener is attached.
  document.dispatchEvent(
    new CustomEvent('snowdesk:geolocate', { detail: { lat: 0, lon: 0 } }),
  );
  delete window.pwaCommunityReportsOverlay;
  delete window.PlacePicker;
  sheet.hidden = true;
  sheet.replaceChildren();
});

describe('Saved › Observations opens the panel, not the location flow', () => {
  it('opens the sheet on the list body', () => {
    openPanel();

    expect(sheet.hidden).toBe(false);
    expect(rows()).not.toBeNull();
    expect(sheet.textContent).not.toContain('Finding your location');
  });

  it('asks the map for no fix at all until the CTA is tapped', () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);

    openPanel();
    expect(seen).toHaveLength(0);

    sheet.querySelector('[data-panel-add]').click();
    expect(seen).toHaveLength(1);

    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it("starts a report from the app header's + too (SNOW-1479)", () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);

    openPanel();
    sheet.querySelector('[data-testid="saved-add-roundel"]').click();
    expect(seen).toHaveLength(1);

    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it('loads the rows from observations:list, into the rows container', () => {
    openPanel();

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    const [method, url, opts] = globalThis.htmx.ajax.mock.calls[0];
    expect(method).toBe('GET');
    expect(url).toBe(LIST_URL);
    expect(opts.target).toBe(rows());
    expect(opts.swap).toBe('innerHTML');
  });

  it('drops the gate slot for an eligible user', () => {
    openPanel();
    expect(sheet.querySelector('[data-report-gate]')).toBeNull();
  });

  it('re-clones the body on every open, so a stale row cannot survive', () => {
    openPanel();
    rows().innerHTML = '<div id="stale-row"></div>';

    reopen();

    expect(document.getElementById('stale-row')).toBeNull();
    expect(rows()).not.toBeNull();
  });
});

// SNOW-904 removed this file's "the overlay switch" block with the panel's
// switch. The two-capsule control column put a "Show on the map" switch
// back, bound to the layers-menu row that drives the same
// window.pwaCommunityReportsOverlay bridge; one module owns all four panels'
// switches, so their coverage lives in
// tests/js/test_map_panel_overlay_switch.js.

describe('a list load that fails', () => {
  it.each(['htmx:responseError', 'htmx:sendError'])(
    'replaces the loading line with a failure line on %s',
    async (eventName) => {
      openPanel();
      const container = rows();

      document.dispatchEvent(
        new CustomEvent(eventName, { detail: { target: container } }),
      );
      await settle();

      // Never observations:list's "You haven't reported any field observations
      // yet." — the request failed, which says nothing about how many exist.
      expect(container.textContent).toContain("couldn't be loaded");
      expect(container.textContent).not.toContain('Loading your reports');
    },
  );

  it('leaves the form-load error path alone', () => {
    // report.js's own htmx:responseError handler keys off `target === sheet`
    // (the form load) and closes the sheet. The two must not both fire for
    // one request, and this one must not swallow that one.
    openPanel();
    document.dispatchEvent(
      new CustomEvent('htmx:responseError', { detail: { target: sheet } }),
    );

    expect(sheet.hidden).toBe(true);
  });
});

describe('a failed list load with rows cached on the device (SNOW-661)', () => {
  // static/js/observations_offline.js holds the last good response body; this
  // module decides what to do with it. The panel used to say "check your
  // connection" for reports the map was already drawing as pins beside it.

  const CACHED_ROWS =
    '<ul>' +
    '<li id="observation-a1b2">' +
    '<button data-row-label data-row-focus="7.5,46.1">Whumpfing</button>' +
    '<time datetime="2026-09-09T06:00:00+00:00" data-relative-time>3 hours ago</time>' +
    '<form data-row-remove><button type="submit">Delete</button></form>' +
    '</li></ul>';

  /**
   * Fail the list request and settle the cache read behind it.
   *
   * @returns {Promise<Element>} The rows container, after the handler ran.
   */
  async function failListLoad() {
    openPanel();
    const container = rows();
    document.dispatchEvent(
      new CustomEvent('htmx:sendError', { detail: { target: container } }),
    );
    await settle();
    return container;
  }

  beforeEach(() => {
    window.pwaRelativeTime = { refresh: vi.fn(), format: vi.fn() };
    stubCache({
      body: CACHED_ROWS,
      cached_at: '2026-09-09T09:00:00+00:00',
    });
  });

  afterEach(() => {
    delete window.pwaRelativeTime;
    stubCache(null);
  });

  it('repaints the rows instead of the failure line', async () => {
    const container = await failListLoad();

    expect(container.textContent).toContain('Whumpfing');
    expect(container.textContent).not.toContain("couldn't be loaded");
  });

  it('says the rows came from the cache', async () => {
    const container = await failListLoad();

    expect(container.textContent).toContain('Showing your saved reports');
  });

  it("dates yesterday's cache, so it cannot read as today's (SNOW-1139)", async () => {
    const yesterday = new Date();
    yesterday.setDate(yesterday.getDate() - 1);
    yesterday.setHours(9, 0, 0, 0);
    const iso = yesterday.toISOString();
    stubCache({ body: CACHED_ROWS, cached_at: iso });
    const container = await failListLoad();

    const line = container.querySelector('[data-testid="report-list-cached"]');
    const day = window.pwaCachedStampCore.formatDay(iso);
    expect(day).not.toBe('');
    expect(line.textContent).toBe(
      `Showing your saved reports — last updated ${day} 09:00.`,
    );
  });

  it("stamps today's cache with the time alone (SNOW-1139)", async () => {
    stubCache({ body: CACHED_ROWS, cached_at: new Date().toISOString() });
    const container = await failListLoad();

    const line = container.querySelector('[data-testid="report-list-cached"]');
    expect(line.textContent).toMatch(
      /^Showing your saved reports — last updated \d{2}:\d{2}\.$/,
    );
  });

  it('carries no Delete form, which offline would do nothing', async () => {
    // Deleting a report is an online-only hx-post — only SUBMISSION goes
    // through the mutation queue — and a control that silently does nothing
    // is worse than one that is not there.
    const container = await failListLoad();

    expect(container.querySelector('[data-row-remove]')).toBeNull();
    expect(container.textContent).toContain('Whumpfing');
  });

  it('refreshes every row age, which no swap event would', async () => {
    // Painting from cache fires no htmx:afterSwap, so relative_time.js's own
    // listener never runs — a row cached at dawn would still read "3 hours
    // ago" at dusk.
    const container = await failListLoad();

    expect(window.pwaRelativeTime.refresh).toHaveBeenCalledWith(container);
  });

  it('is still pressable, because the click handler is on the sheet', async () => {
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
    const container = await failListLoad();

    container.querySelector('[data-row-focus]').click();

    expect(window.pwaMapFocus.point).toHaveBeenCalledWith(7.5, 46.1);
    delete window.pwaMapFocus;
  });

  it('falls back to the failure line when the cache is empty', async () => {
    stubCache(null);

    const container = await failListLoad();

    expect(container.textContent).toContain("couldn't be loaded");
  });
});

describe('a row removed from the panel', () => {
  it('re-reads the list, so the empty state arrives with the last row', () => {
    // The row's own hx-swap empties one <li> and nothing else, so a panel
    // that has just lost its last report keeps rendering as a list of
    // none: observations:list's empty state is a server-side clause and
    // only a fresh response can carry it.
    openPanel();
    const container = rows();
    container.innerHTML =
      '<ul><li id="observation-a1b2"><form id="rm" data-row-remove></form></li></ul>';
    globalThis.htmx.ajax.mockClear();

    const xhr = {};
    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr, elt: container.querySelector('#rm') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr, successful: true } }),
    );

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });

  it('tells the map, so the flag goes with the row', () => {
    // The community-reports feed is anonymised and carries no uuid, so the
    // map cannot know which pin was this user's — only a refetch can tell
    // it, and nothing else asks for one.
    const changed = vi.fn();
    document.addEventListener('snowdesk:reports-changed', changed);
    openPanel();
    const container = rows();
    container.innerHTML =
      '<ul><li id="observation-a1b2"><form id="rm" data-row-remove></form></li></ul>';

    const xhr = {};
    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', {
        detail: { xhr, elt: container.querySelector('#rm') },
      }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr, successful: true } }),
    );

    expect(changed).toHaveBeenCalledTimes(1);
    document.removeEventListener('snowdesk:reports-changed', changed);
  });

  it('stays quiet for a request that came from outside the rows', () => {
    // The mark rides the request's own xhr, so this module's own form-load
    // htmx.ajax() — and the three sibling panels' requests — cannot be
    // mistaken for a row removal.
    const changed = vi.fn();
    document.addEventListener('snowdesk:reports-changed', changed);
    openPanel();

    const xhr = {};
    document.dispatchEvent(
      new CustomEvent('htmx:beforeRequest', { detail: { xhr, elt: document.body } }),
    );
    document.dispatchEvent(
      new CustomEvent('htmx:afterRequest', { detail: { xhr, successful: true } }),
    );

    expect(changed).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:reports-changed', changed);
  });
});

describe('framing a report from its row', () => {
  // This panel's rows are the only ones with nothing else to press — an
  // observation cannot be renamed and has no page of its own — so the
  // label going from inert text to a control is the biggest of the three
  // changes, and it is the same control. window.pwaRowFocus owns the
  // behaviour (test_row_focus.js); what is asserted here is the wire.

  /** Put one row carrying `target` into the open panel. */
  function renderRow(target) {
    openPanel();
    rows().innerHTML = `
      <ul><li>
        <button data-row-label data-row-focus="${target}">Whumpfing</button>
      </li></ul>`;
    return sheet.querySelector('[data-row-focus]');
  }

  beforeEach(() => {
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
  });

  afterEach(() => {
    delete window.pwaMapFocus;
  });

  it('flies to the report and closes the panel', () => {
    renderRow('7.5,46.1').click();

    expect(window.pwaMapFocus.point).toHaveBeenCalledWith(7.5, 46.1);
    expect(sheet.hidden).toBe(true);
  });

  it('switches the community-reports overlay on first', () => {
    renderRow('7.5,46.1').click();

    expect(overlay.show).toHaveBeenCalledOnce();
  });

  it('does not start the report flow', () => {
    // The label and the add CTA share one delegated handler, so the label
    // has to stop the click before the CTA test.
    renderRow('7.5,46.1').click();

    expect(window.PlacePicker.activate).not.toHaveBeenCalled();
  });
});


describe('the binoculars roundel (SNOW-1515)', () => {
  it('opens Saved › Observations, with no fix asked for and no mark', () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);

    btn.click();

    expect(sheet.hidden).toBe(false);
    expect(rows()).not.toBeNull();
    expect(seen).toHaveLength(0);
    expect(sheet.hasAttribute('data-report-direct')).toBe(false);
    expect(sheet.textContent).not.toContain('Finding your location');
    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it('loads the rows, as Saved › Observations does', () => {
    btn.click();

    expect(globalThis.htmx.ajax).toHaveBeenCalledOnce();
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(LIST_URL);
  });

  it("starts a report from the list's add button", () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);

    btn.click();
    sheet.querySelector('[data-panel-add]').click();

    expect(seen).toHaveLength(1);
    expect(sheet.textContent).toContain('Finding your location');
    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it('closes on a second tap', async () => {
    btn.click();
    btn.click();
    await settle();
    expect(sheet.hidden).toBe(true);
  });
});

describe('"Report what you see" in a region sheet (SNOW-1291)', () => {
  it('still opens the form directly, marked not Saved', () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);
    const trigger = document.createElement('button');
    trigger.setAttribute('data-action', 'open-report');
    document.body.appendChild(trigger);

    trigger.click();

    expect(sheet.hidden).toBe(false);
    expect(seen).toHaveLength(1);
    expect(rows()).toBeNull();
    expect(sheet.textContent).toContain('Finding your location');
    expect(sheet.hasAttribute('data-report-direct')).toBe(true);
    trigger.remove();
    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it('leaves the panel unmarked when Saved opens it after', () => {
    const trigger = document.createElement('button');
    trigger.setAttribute('data-action', 'open-report');
    document.body.appendChild(trigger);

    trigger.click();
    openPanel();

    expect(sheet.hasAttribute('data-report-direct')).toBe(false);
    expect(rows()).not.toBeNull();
    trigger.remove();
  });
});

describe('the sheet-level bridge (SNOW-803)', () => {
  it('exposes window.pwaReportSheet.open(), which opens the panel like a tap', () => {
    expect(Object.isFrozen(window.pwaReportSheet)).toBe(true);
    window.pwaReportSheet.open();
    expect(window.pwaReportSheet.isOpen()).toBe(true);
    expect(sheet.hidden).toBe(false);
    expect(rows()).not.toBeNull();
    window.pwaReportSheet.close();
    expect(window.pwaReportSheet.isOpen()).toBe(false);
  });
});

describe('filing a report shows it on the map (SNOW-886)', () => {
  /**
   * Submit the report form with one type tile ticked (SNOW-1289).
   *
   * @param {?string} lat The form's latitude, or '' for a MANUAL report
   *   filed before the place-picker wrote one.
   * @param {?string} lon The form's longitude.
   * @returns {void}
   */
  function fileReport(lat, lon) {
    sheet.innerHTML = `
      <form id="report-form" action="/partials/report/submit/">
        <input type="hidden" name="csrfmiddlewaretoken" value="tok">
        <input type="hidden" name="observed_at">
        <input type="hidden" name="lat" value="${lat}">
        <input type="hidden" name="lon" value="${lon}">
        <input type="checkbox" name="observation_type" value="WHUMPFING" checked>
        <button type="submit">Share</button>
      </form>
      <template id="report-confirmation-template">
        <div><p>Report filed!</p></div>
      </template>`;
    const form = sheet.querySelector('#report-form');
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  }

  beforeEach(() => {
    window.pwaMutationQueue = { enqueue: vi.fn(() => Promise.resolve()) };
    window.pwaDb = { isResetRequired: () => false };
    window.pwaTelemetry = { emit: vi.fn() };
    window.pwaMapFocus = { point: vi.fn(), bounds: vi.fn() };
  });

  afterEach(() => {
    delete window.pwaMutationQueue;
    delete window.pwaDb;
    delete window.pwaTelemetry;
    delete window.pwaMapFocus;
  });

  it('queues every ticked type as its own observation_type (SNOW-1289)', () => {
    // Two tiles ticked and a third left unticked: the body carries the two
    // that are true and not the third.
    sheet.innerHTML = `
      <form id="report-form" action="/partials/report/submit/">
        <input type="hidden" name="lat" value="46.1">
        <input type="hidden" name="lon" value="7.2">
        <input type="checkbox" name="observation_type" value="WHUMPFING" checked>
        <input type="checkbox" name="observation_type" value="BUSY" checked>
        <input type="checkbox" name="observation_type" value="ICY">
        <button type="submit">Share</button>
      </form>`;
    sheet
      .querySelector('#report-form')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    const body = new URLSearchParams(window.pwaMutationQueue.enqueue.mock.calls[0][0].body);
    expect(body.getAll('observation_type')).toEqual(['WHUMPFING', 'BUSY']);
  });

  it('queues nothing when no tile is ticked, and says why (SNOW-1289)', () => {
    sheet.innerHTML = `
      <form id="report-form" action="/partials/report/submit/">
        <input type="hidden" name="lat" value="46.1">
        <input type="hidden" name="lon" value="7.2">
        <input type="checkbox" name="observation_type" value="WHUMPFING">
        <button type="submit">Share</button>
      </form>`;
    sheet
      .querySelector('#report-form')
      .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));

    expect(window.pwaMutationQueue.enqueue).not.toHaveBeenCalled();
    // Share is never silently dead: the shared toast explains.
    const toast = document.getElementById('map-sheet-toast');
    expect(toast.classList.contains('hidden')).toBe(false);
    expect(toast.querySelector('[data-toast-body]').textContent).toBe(
      'Pick at least one thing you saw, then share.',
    );
  });

  it('flies to the report it just filed', () => {
    fileReport('46.1', '7.2');

    // [lon, lat] — the map's order, not the form's.
    expect(window.pwaMapFocus.point).toHaveBeenCalledWith(7.2, 46.1);
  });

  it('switches the community-reports layer on', () => {
    // isEnabled() is stubbed false in this file's own beforeEach, which is
    // this overlay's default — so this is the common case, not an edge:
    // the report landed on a map drawing no reports at all.
    fileReport('46.1', '7.2');

    expect(overlay.show).toHaveBeenCalled();
  });

  it('switches the layer on before it moves the camera', () => {
    const order = [];
    overlay.show = vi.fn(() => order.push('overlay'));
    window.pwaMapFocus.point = vi.fn(() => order.push('camera'));

    fileReport('46.1', '7.2');

    expect(order).toEqual(['overlay', 'camera']);
  });

  it('switches the layer on but moves nothing for a report with no coordinates', () => {
    // A MANUAL report filed before the place-picker's first onChange has
    // written anything. report_submit is what decides whether that is
    // acceptable; what this module must not do is fly the camera to NaN.
    fileReport('', '');

    expect(overlay.show).toHaveBeenCalled();
    expect(window.pwaMapFocus.point).not.toHaveBeenCalled();
    expect(window.pwaMapFocus.bounds).not.toHaveBeenCalled();
  });

  it('still renders the confirmation card', () => {
    // The card is the panel's answer to "did that work", and is why the
    // reveal deliberately does not close the sheet.
    fileReport('46.1', '7.2');

    expect(sheet.textContent).toContain('Report filed!');
  });
});

describe('placing the pin before saying what it was (SNOW-1295)', () => {
  /** The rendered form's three blocks, in the shape _report_form.html gives them. */
  function renderForm(source = 'GPS', lat = '46.1', lon = '7.2') {
    sheet.hidden = false;
    sheet.innerHTML = `
      <form id="report-form" action="/partials/report/submit/">
        <input type="hidden" name="lat" value="${lat}">
        <input type="hidden" name="lon" value="${lon}">
        <input type="hidden" name="location_source" value="${source}">
        <div data-report-where>
          <span data-report-where-text data-placed-label="Placed where you put the pin.">Using current GPS location</span>
          <button type="button" data-action="refine-location">Move pin</button>
        </div>
        <div data-report-placing hidden><button type="button" data-action="place-done">Done</button></div>
        <div data-report-what>
          <input type="checkbox" name="observation_type" value="WHUMPFING" ${lat ? '' : 'disabled'}>
        </div>
      </form>`;
    return {
      where: sheet.querySelector('[data-report-where]'),
      placing: sheet.querySelector('[data-report-placing]'),
      what: sheet.querySelector('[data-report-what]'),
    };
  }

  it('Move pin swaps the tiles for the placing row, so the map shows', () => {
    const { where, placing, what } = renderForm();
    sheet.querySelector('[data-action="refine-location"]').click();

    expect(placing.hidden).toBe(false);
    expect(where.hidden).toBe(true);
    expect(what.hidden).toBe(true);
    const options = window.PlacePicker.activate.mock.calls[0][0];
    expect(options.recenterTo).toEqual([7.2, 46.1]);
    expect(options.occludedBy).toBe(sheet);
    // A pan from a GPS fix is a refinement of it.
    options.onChange(46.2, 7.3);
    expect(sheet.querySelector('input[name="lat"]').value).toBe('46.2');
    expect(sheet.querySelector('input[name="location_source"]').value).toBe('GPS_REFINED');
  });

  it('Done brings the tiles back, keeps the coords and gives the map its layers back', () => {
    const { where, placing, what } = renderForm('MANUAL', '', '');
    sheet.querySelector('[data-action="refine-location"]').click();
    window.PlacePicker.activate.mock.calls[0][0].onChange(46.3, 7.4);
    sheet.querySelector('[data-action="place-done"]').click();

    expect(placing.hidden).toBe(true);
    expect(where.hidden).toBe(false);
    expect(what.hidden).toBe(false);
    expect(window.PlacePicker.deactivate).toHaveBeenCalled();
    expect(sheet.querySelector('input[name="lat"]').value).toBe('46.3');
    // A report that never had a fix stays MANUAL, and can now be shared.
    expect(sheet.querySelector('input[name="location_source"]').value).toBe('MANUAL');
    expect(sheet.querySelector('input[name="observation_type"]').disabled).toBe(false);
  });

  it('Done after a move says the point is where the reader put the pin', () => {
    const { where } = renderForm();
    sheet.querySelector('[data-action="refine-location"]').click();
    window.PlacePicker.activate.mock.calls[0][0].onChange(46.2, 7.3);
    sheet.querySelector('[data-action="place-done"]').click();

    expect(where.querySelector('[data-report-where-text]').textContent).toBe(
      'Placed where you put the pin.',
    );
  });

  it('Done without a move keeps the GPS wording', () => {
    const { where } = renderForm();
    sheet.querySelector('[data-action="refine-location"]').click();
    // The picker's immediate call writes the centre, which is the fix itself.
    window.PlacePicker.activate.mock.calls[0][0].onChange(46.1, 7.2);
    sheet.querySelector('[data-action="place-done"]').click();

    expect(where.querySelector('[data-report-where-text]').textContent).toBe(
      'Using current GPS location',
    );
  });
});

describe("reportAt, the hold bar's Report (SNOW-1485)", () => {
  it('requests the form at the point, MANUAL and placed=1, with lat then lon', () => {
    window.pwaReportSheet.reportAt(46.25, 7.5);

    expect(globalThis.htmx.ajax).toHaveBeenCalledOnce();
    const [method, url, opts] = globalThis.htmx.ajax.mock.calls[0];
    expect(method).toBe('GET');
    const query = new URL(url, 'http://test').searchParams;
    expect(url.startsWith(FORM_URL + '?')).toBe(true);
    expect(query.get('lat')).toBe('46.25');
    expect(query.get('lon')).toBe('7.5');
    expect(query.get('location_source')).toBe('MANUAL');
    expect(query.get('placed')).toBe('1');
    expect(query.has('gps_lat')).toBe(false);
    expect(opts).toEqual({ target: '#report-sheet', swap: 'innerHTML' });
  });

  it('opens the sheet on the form, not the list, and asks for no fix', () => {
    const seen = [];
    const handler = () => seen.push(true);
    document.addEventListener('snowdesk:locate-request', handler);

    window.pwaReportSheet.reportAt(46.25, 7.5);

    expect(sheet.hidden).toBe(false);
    expect(sheet.hasAttribute('data-report-direct')).toBe(true);
    expect(rows()).toBeNull();
    expect(seen).toHaveLength(0);
    // Straight to the tiles: no placing row is armed.
    expect(window.PlacePicker.activate).not.toHaveBeenCalled();
    document.removeEventListener('snowdesk:locate-request', handler);
  });

  it("the list's add button still sends no placed flag", () => {
    btn.click();
    sheet.querySelector('[data-panel-add]').click();
    globalThis.htmx.ajax.mockClear();
    document.dispatchEvent(
      new CustomEvent('snowdesk:geolocate', { detail: { lat: 46.1, lon: 7.2, accuracy: 5 } }),
    );
    const url = globalThis.htmx.ajax.mock.calls[0][1];
    expect(new URL(url, 'http://test').searchParams.has('placed')).toBe(false);
  });

  it('stays on the frozen bridge', () => {
    expect(Object.isFrozen(window.pwaReportSheet)).toBe(true);
    expect(typeof window.pwaReportSheet.reportAt).toBe('function');
  });
});

describe("the binoculars' open state (SNOW-1516)", () => {
  beforeAll(async () => {
    // The painter of the four Saved roundels; it reads this module's
    // bridge when the sheet changes.
    await import('../../static/js/saved_panel.js');
  });

  it('is expanded while Saved › Observations is open, and not once it closes', async () => {
    expect(btn.getAttribute('aria-expanded')).toBe('false');
    btn.click();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    btn.click();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });

  it('is expanded over a direct report form from a region sheet', async () => {
    const trigger = document.createElement('button');
    trigger.setAttribute('data-action', 'open-report');
    document.body.appendChild(trigger);

    trigger.click();
    await settle();

    expect(sheet.hasAttribute('data-report-direct')).toBe(true);
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    trigger.remove();
  });

  it("is expanded over the hold bar's direct report form", async () => {
    window.pwaReportSheet.reportAt(46.1, 7.2);
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('true');
    window.pwaReportSheet.close();
    await settle();
    expect(btn.getAttribute('aria-expanded')).toBe('false');
  });
});
