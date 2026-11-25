/*
 * tests/js/test_report_trip.js — a report filed for a trip
 * (static/js/report.js, SNOW-1563).
 *
 * The Trip notes sheet's + Add observation opens the ordinary report form
 * through window.pwaReportSheet.openForm({trip}). What is worth asserting:
 *
 *   - the form's GET (once the placing step's Place pin is pressed, the
 *     step stubbed) carries the trip's uuid as ``trip``, so report_form
 *     renders the hidden input the queued body then carries (asserted
 *     server-side, in tests/observations/test_views.py);
 *   - a form opened any other way carries none, even after one that did;
 *   - every submit dispatches ``snowdesk:report-submitted`` with the trip
 *     it was filed for, read off the body being queued, or null.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

const FORM_URL = '/partials/report/form/';
const SUBMIT_URL = '/partials/report/submit/';
const TRIP = '11111111-2222-3333-4444-555555555555';

document.body.innerHTML = `
  <button id="report-btn" data-saved-choice="observations"
          data-report-eligible="true"
          data-report-unverified="false"
          data-signin-url="/sign-in/"
          data-report-list-url="/partials/report/list/"
          data-report-form-url="${FORM_URL}"></button>
  <div id="report-sheet" hidden></div>
  <template id="report-confirmation-template"><p>Thank you for your report!</p></template>
  <div id="map-sheet-toast" class="hidden"><span data-toast-body></span></div>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/report.js');

const sheet = document.getElementById('report-sheet');

/** @returns {URLSearchParams} The query of the last form GET. */
function lastFormParams() {
  const url = globalThis.htmx.ajax.mock.calls.at(-1)[1];
  return new URLSearchParams(url.slice(url.indexOf('?') + 1));
}

/** Press Place pin on the stubbed placing step, so the form loads. */
function emitFix() {
  window.pwaMapHold.place.mock.calls.at(-1)[0].onPlaced(46.1, 7.2);
}

/**
 * Submit a report form, with a trip input when given one.
 *
 * @param {?string} trip
 */
function fileReport(trip) {
  sheet.innerHTML = `
    <form id="report-form" action="${SUBMIT_URL}">
      <input type="hidden" name="lat" value="46.1">
      <input type="hidden" name="lon" value="7.2">
      <input type="hidden" name="observed_at" value="">
      ${trip ? `<input type="hidden" name="trip" value="${trip}">` : ''}
      <input type="checkbox" name="observation_type" value="WHUMPFING" checked>
    </form>`;
  sheet
    .querySelector('#report-form')
    .dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
}

beforeEach(() => {
  globalThis.htmx.ajax.mockClear();
  // The placing step (static/js/map_hold.js), its own file's to test.
  window.pwaMapHold = { place: vi.fn(() => true), isActive: () => false };
  window.pwaMutationQueue = { enqueue: vi.fn(() => Promise.resolve()) };
  window.pwaDb = { isResetRequired: () => false };
});

afterEach(() => {
  window.pwaReportSheet.close();
  delete window.pwaMutationQueue;
  delete window.pwaDb;
  delete window.pwaMapHold;
  sheet.replaceChildren();
});

describe('openForm({trip})', () => {
  it('sends the trip on the form GET', () => {
    window.pwaReportSheet.openForm({ trip: TRIP });
    emitFix();

    expect(lastFormParams().get('trip')).toBe(TRIP);
    expect(lastFormParams().get('location_source')).toBe('MANUAL');
  });

  it('sends none without one, even after a form that had one', () => {
    window.pwaReportSheet.openForm({ trip: TRIP });
    emitFix();
    window.pwaReportSheet.close();

    window.pwaReportSheet.openForm();
    emitFix();

    expect(lastFormParams().has('trip')).toBe(false);
  });

  it('sends none from the hold bar', () => {
    window.pwaReportSheet.openForm({ trip: TRIP });
    emitFix();

    window.pwaReportSheet.reportAt(46.2, 7.3);

    expect(lastFormParams().has('trip')).toBe(false);
  });
});

describe('snowdesk:report-submitted', () => {
  it('names the trip the report was filed for', () => {
    const seen = vi.fn();
    document.addEventListener('snowdesk:report-submitted', seen);

    fileReport(TRIP);

    document.removeEventListener('snowdesk:report-submitted', seen);
    expect(window.pwaMutationQueue.enqueue).toHaveBeenCalledTimes(1);
    expect(seen).toHaveBeenCalledTimes(1);
    expect(seen.mock.calls[0][0].detail).toEqual({ trip: TRIP });
  });

  it('names none for an ordinary report', () => {
    const seen = vi.fn();
    document.addEventListener('snowdesk:report-submitted', seen);

    fileReport(null);

    document.removeEventListener('snowdesk:report-submitted', seen);
    expect(seen.mock.calls[0][0].detail).toEqual({ trip: null });
  });
});
