/*
 * tests/js/test_report_place_flow.js — placing a report by hand, end to end
 * (static/js/report.js through static/js/map_hold.js's placing step and
 * static/js/place_picker.js; Hugo, 25 Nov 2026).
 *
 * Replaces test_report_location_flow.js, which pinned the GPS / MANUAL
 * state machine this flow removed: a report is never placed at the
 * device's position any more. What is pinned, with the real modules:
 *
 *   - starting a report opens the placing step and asks for no fix: no
 *     ``snowdesk:locate-request``, no pin on the map, no form yet;
 *   - Place pin shows the pin and the Add observation CTA and loads
 *     nothing; the CTA loads the form placed — MANUAL, ``placed=1`` — at
 *     the point under the pin, and the pin stays shown with the picker
 *     armed while the form loads and once it is in, so a pan still
 *     updates the form's lat/lon;
 *   - Cancel loads nothing and puts the camera back;
 *   - the binoculars roundel starts the same step in one tap (SNOW-1578,
 *     through static/js/saved_panel.js): the bar stays open past the
 *     roundel's own click, Place pin drops the pin at the map's centre,
 *     and Add observation opens the form there, filed for no trip;
 *   - from the Trip notes sheet, openForm({trip, frame}) frames the trip's
 *     box before the step, carries the trip on the form's GET, and keeps
 *     the trip's line drawn (``keepTripLine``) while placing and with the
 *     form open; a report with no trip clears it away.
 *
 * The fake map is a flat north-up projection, as test_map_hold.js's.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';

const FORM_URL = '/partials/report/form/';
const TRIP = '11111111-2222-3333-4444-555555555555';
const SCALE = 100;
const WIDTH = 400;
const HEIGHT = 800;

document.body.innerHTML = `
  <div id="map"></div>
  <div id="map-place-pin" hidden></div>
  <div id="map-hold-bar" hidden tabindex="-1" data-overlay></div>
  <template id="map-hold-bar-template"><div></div></template>
  <template id="map-place-bar-template">
    <div>
      <div data-place-stage="drop">
        <button type="button" data-action="dismiss">Cancel</button>
        <button type="button" data-action="place-pin">Place pin</button>
      </div>
      <div data-place-stage="observation" hidden>
        <button type="button" data-action="dismiss">Cancel</button>
        <button type="button" data-action="place-confirm">Add observation</button>
      </div>
      <div data-place-stage="favourite" hidden>
        <button type="button" data-action="dismiss">Cancel</button>
        <button type="button" data-action="place-confirm">Save pin</button>
      </div>
    </div>
  </template>
  <button id="report-btn" data-saved-choice="observations"
          data-report-eligible="true"
          data-report-unverified="false"
          data-signin-url="/sign-in/"
          data-report-list-url="/partials/report/list/"
          data-report-form-url="${FORM_URL}"></button>
  <div id="report-sheet" hidden></div>
  <template id="report-list-template">
    <div><div data-report-rows></div><button type="button" data-panel-add>New observation</button></div>
  </template>
  <div id="map-sheet-toast" class="hidden"><span data-toast-body></span></div>
`;

const container = document.getElementById('map');
Object.defineProperty(container, 'clientWidth', { configurable: true, value: WIDTH });
Object.defineProperty(container, 'clientHeight', { configurable: true, value: HEIGHT });

const map = {
  camera: { center: { lng: 7, lat: 46 }, zoom: 12, bearing: 0, pitch: 0 },
  padding: { top: 0, right: 0, bottom: 0, left: 0 },
  listeners: {},
  jumpTo: vi.fn((options) => {
    if (options.center) map.camera.center = { lng: options.center[0], lat: options.center[1] };
  }),
  getContainer: () => container,
  getCenter: () => ({ ...map.camera.center }),
  setCenter: (coord) => {
    map.camera.center = { lng: coord[0], lat: coord[1] };
    map.emit('moveend');
  },
  panBy: vi.fn(),
  getZoom: () => map.camera.zoom,
  getBearing: () => map.camera.bearing,
  getPitch: () => map.camera.pitch,
  getPadding: () => ({ ...map.padding }),
  setPadding: (padding) => {
    map.padding = { ...padding };
  },
  unproject: ([x, y]) => ({
    lng: map.camera.center.lng + (x - WIDTH / 2) / SCALE,
    lat: map.camera.center.lat - (y - HEIGHT / 2) / SCALE,
  }),
  pan: (dLng, dLat) => {
    map.camera.center = {
      lng: map.camera.center.lng + dLng,
      lat: map.camera.center.lat + dLat,
    };
    map.emit('moveend');
  },
  on: (event, handler) => {
    (map.listeners[event] = map.listeners[event] || []).push(handler);
  },
  off: (event, handler) => {
    const handlers = map.listeners[event] || [];
    const index = handlers.indexOf(handler);
    if (index !== -1) handlers.splice(index, 1);
  },
  emit: (event, payload) => {
    (map.listeners[event] || []).slice().forEach((handler) => handler(payload));
  },
};
globalThis.MAP = map;
window.snowdeskMapState = { map };
window.PlacementFocus = { enter: vi.fn(), exit: vi.fn(), isActive: () => false };

const sheet = document.getElementById('report-sheet');
const bar = document.getElementById('map-hold-bar');
const pin = document.getElementById('map-place-pin');

// The form GET answers the form report_form renders, its lat/lon from the query.
globalThis.htmx = {
  ajax: vi.fn((method, url) => {
    const query = new URL(url, 'http://test').searchParams;
    if (url.startsWith(FORM_URL)) {
      sheet.innerHTML = `<form id="report-form">
        <input type="hidden" name="lat" value="${query.get('lat')}">
        <input type="hidden" name="lon" value="${query.get('lon')}">
      </form>`;
    }
    return Promise.resolve();
  }),
  process: vi.fn(),
};

await import('../../static/js/overlays.js');
await import('../../static/js/map_overlay_exclusivity.js');
await import('../../static/js/map_sheet.js');
await import('../../static/js/place_picker.js');
await import('../../static/js/map_hold_core.js');
await import('../../static/js/map_hold.js');
await import('../../static/js/report.js');
// SNOW-1578: the binoculars roundel's tap, which asks for openForm().
await import('../../static/js/saved_panel.js');

const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

/** The placing bar's row of buttons in view. */
const shownStage = () => bar.querySelector('[data-place-stage]:not([hidden])');
/** Place pin. */
const dropPin = () => bar.querySelector('[data-action="place-pin"]').click();
/** The bar's CTA, once the pin is down. */
const confirm = () => shownStage().querySelector('[data-action="place-confirm"]').click();

/** The form GETs htmx was asked for. */
function formLoads() {
  return globalThis.htmx.ajax.mock.calls.filter((call) => String(call[1]).startsWith(FORM_URL));
}

let locateRequests;
const onLocate = () => locateRequests.push(true);

beforeEach(() => {
  map.camera.center = { lng: 7, lat: 46 };
  map.jumpTo.mockClear();
  globalThis.htmx.ajax.mockClear();
  locateRequests = [];
  document.addEventListener('snowdesk:locate-request', onLocate);
});

afterEach(() => {
  document.removeEventListener('snowdesk:locate-request', onLocate);
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  window.pwaReportSheet.close();
  delete window.pwaMapFocus;
});

describe('starting a report', () => {
  it('opens the placing step, with no fix asked for and no pin yet', () => {
    window.pwaReportSheet.open();
    sheet.querySelector('[data-panel-add]').click();

    expect(bar.hidden).toBe(false);
    expect(pin.hidden).toBe(true);
    expect(sheet.hidden).toBe(true);
    expect(formLoads()).toHaveLength(0);
    expect(locateRequests).toHaveLength(0);
  });

  it('Place pin shows the pin and the Add observation CTA, and loads no form yet', () => {
    window.pwaReportSheet.openForm();

    bar.querySelector('[data-action="place-pin"]').click();

    expect(pin.hidden).toBe(false);
    expect(window.PlacePicker.isActive()).toBe(true);
    expect(bar.hidden).toBe(false);
    expect(shownStage().getAttribute('data-place-stage')).toBe('observation');
    expect(sheet.hidden).toBe(true);
    expect(formLoads()).toHaveLength(0);
  });

  it('Add observation opens the form placed, MANUAL, at the point under the pin', async () => {
    window.pwaReportSheet.openForm();
    dropPin();
    map.pan(0.5, -0.25);

    confirm();
    await settle();

    expect(bar.hidden).toBe(true);
    expect(sheet.hidden).toBe(false);
    const query = new URL(formLoads()[0][1], 'http://test').searchParams;
    expect(query.get('location_source')).toBe('MANUAL');
    expect(query.get('placed')).toBe('1');
    expect(query.get('lat')).toBe('45.75');
    expect(query.get('lon')).toBe('7.5');
    expect(query.has('gps_lat')).toBe(false);
    expect(locateRequests).toHaveLength(0);
  });

  it('keeps the pin shown while the form loads and once it is in', async () => {
    window.pwaReportSheet.openForm();
    dropPin();

    confirm();
    expect(pin.hidden).toBe(false);
    expect(window.PlacePicker.isActive()).toBe(true);
    await settle();

    expect(pin.hidden).toBe(false);
    expect(window.PlacePicker.isActive()).toBe(true);
    expect(sheet.hasAttribute('data-place-pin-over')).toBe(true);
    map.pan(0.1, 0.2);
    expect(sheet.querySelector('input[name="lat"]').value).toBe(String(46 + 0.2));
    expect(sheet.querySelector('input[name="lon"]').value).toBe(String(7 + 0.1));
  });

  it('a pan made while the form loads is the point the form carries', async () => {
    // The form lands a tick after the GET, as a real round trip's does.
    const answer = globalThis.htmx.ajax.getMockImplementation();
    globalThis.htmx.ajax.mockImplementationOnce((method, url) =>
      new Promise((resolve) => setTimeout(resolve, 0)).then(() => answer(method, url)),
    );
    window.pwaReportSheet.openForm();
    dropPin();
    confirm();
    expect(sheet.querySelector('#report-form')).toBeNull();

    map.pan(0.1, 0.2);
    await settle();

    expect(sheet.querySelector('input[name="lat"]').value).toBe(String(46 + 0.2));
    expect(sheet.querySelector('input[name="lon"]').value).toBe(String(7 + 0.1));
  });

  it('Cancel once the pin is down loads no form and puts the map back', () => {
    window.pwaReportSheet.openForm();
    dropPin();
    map.pan(0.5, -0.25);

    shownStage().querySelector('[data-action="dismiss"]').click();

    expect(bar.hidden).toBe(true);
    expect(pin.hidden).toBe(true);
    expect(formLoads()).toHaveLength(0);
    expect(map.camera.center).toEqual({ lng: 7, lat: 46 });
  });

  it('Cancel loads no form and puts the map back', () => {
    window.pwaReportSheet.openForm();
    map.pan(0.5, -0.25);

    bar.querySelector('[data-action="dismiss"]').click();

    expect(bar.hidden).toBe(true);
    expect(formLoads()).toHaveLength(0);
    expect(map.camera.center).toEqual({ lng: 7, lat: 46 });
  });
});

describe('the binoculars roundel (SNOW-1578)', () => {
  const roundel = () => document.getElementById('report-btn');

  it('opens the placing step, which survives the tap that opened it', async () => {
    roundel().click();
    await settle();

    expect(bar.hidden).toBe(false);
    expect(shownStage().getAttribute('data-place-stage')).toBe('drop');
    expect(pin.hidden).toBe(true);
    expect(sheet.hidden).toBe(true);
    expect(formLoads()).toHaveLength(0);
    expect(locateRequests).toHaveLength(0);
  });

  it('Place pin drops the pin at the centre; Add observation opens the form there', async () => {
    map.camera.center = { lng: 7.3, lat: 46.2 };
    roundel().click();
    await settle();

    dropPin();
    expect(pin.hidden).toBe(false);
    confirm();
    await settle();

    expect(bar.hidden).toBe(true);
    expect(sheet.hidden).toBe(false);
    expect(sheet.hasAttribute('data-report-direct')).toBe(true);
    const query = new URL(formLoads()[0][1], 'http://test').searchParams;
    expect(query.get('placed')).toBe('1');
    expect(query.get('lat')).toBe('46.2');
    expect(query.get('lon')).toBe('7.3');
    expect(query.has('trip')).toBe(false);
    expect(roundel().getAttribute('aria-expanded')).toBe('true');
  });
});

describe('a placing step that will not open', () => {
  it("hands back to the caller's onCancel rather than leave nothing open", () => {
    const busy = vi.spyOn(window.PlacePicker, 'isActive').mockReturnValue(true);
    const onCancel = vi.fn();

    window.pwaReportSheet.openForm({ trip: TRIP, onCancel });

    expect(bar.hidden).toBe(true);
    expect(onCancel).toHaveBeenCalledOnce();
    expect(formLoads()).toHaveLength(0);
    busy.mockRestore();
  });
});

describe('from the Trip notes sheet', () => {
  it("keeps the trip's line drawn while placing and once the form is open", async () => {
    window.PlacementFocus.enter.mockClear();
    const activate = vi.spyOn(window.PlacePicker, 'activate');
    window.pwaReportSheet.openForm({ trip: TRIP, frame: [7.4, 46.1, 7.5, 46.2] });

    expect(window.PlacementFocus.enter).toHaveBeenCalledWith({ keepTripLine: true });
    dropPin();
    confirm();
    await settle();

    expect(activate.mock.calls.length).toBeGreaterThanOrEqual(2);
    for (const [options] of activate.mock.calls) expect(options.keepTripLine).toBe(true);
    activate.mockRestore();
  });

  it("clears the trip's line away for a report with no trip", async () => {
    window.PlacementFocus.enter.mockClear();
    const activate = vi.spyOn(window.PlacePicker, 'activate');
    window.pwaReportSheet.openForm();

    expect(window.PlacementFocus.enter).toHaveBeenCalledWith({ keepTripLine: false });
    dropPin();
    confirm();
    await settle();

    for (const [options] of activate.mock.calls) expect(options.keepTripLine).toBe(false);
    activate.mockRestore();
  });

  it("frames the trip's line before the placing step, and files for the trip", async () => {
    const frame = [7.4, 46.1, 7.5, 46.2];
    window.pwaMapFocus = {
      bounds: vi.fn(() => {
        map.camera.center = { lng: 7.45, lat: 46.15 };
      }),
    };

    window.pwaReportSheet.openForm({ trip: TRIP, frame });

    expect(window.pwaMapFocus.bounds).toHaveBeenCalledWith(frame);
    expect(bar.hidden).toBe(false);
    dropPin();
    expect(pin.hidden).toBe(false);
    expect(formLoads()).toHaveLength(0);
    confirm();
    await settle();
    expect(pin.hidden).toBe(false);
    const query = new URL(formLoads()[0][1], 'http://test').searchParams;
    expect(query.get('trip')).toBe(TRIP);
    expect(query.get('lat')).toBe('46.15');
    expect(query.get('lon')).toBe('7.45');
  });

  it('calls back when the placing is cancelled', () => {
    const onCancel = vi.fn();
    window.pwaReportSheet.openForm({ trip: TRIP, onCancel });

    bar.querySelector('[data-action="dismiss"]').click();

    expect(onCancel).toHaveBeenCalledOnce();
    expect(formLoads()).toHaveLength(0);
  });
});
