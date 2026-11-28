/*
 * tests/js/test_report_gate_unverified.js — Vitest unit tests for
 * static/js/report.js's authenticated-but-unverified branch (SNOW-477,
 * covered under SNOW-649).
 *
 * This is the third eligibility state, and the one most likely to be lost
 * in a refactor: it is neither "signed in" nor "anonymous", and the only
 * thing distinguishing it in the DOM is a second data attribute. Collapsing
 * it back into the anonymous branch would show a signed-in user a "Sign in"
 * button — an instruction they have already followed, with no hint that the
 * real blocker is an unread verification email.
 *
 * Separate file because `IS_UNVERIFIED` is captured once when the IIFE runs;
 * see test_report_location_flow.js for the eligible path.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

const SIGNIN_URL = '/accounts/sign-in/';

document.body.innerHTML = `
  <button id="report-btn" data-saved-choice="observations"
          data-report-eligible="false"
          data-report-unverified="true"
          data-signin-url="${SIGNIN_URL}"
          data-report-form-url="/partials/report/form/"></button>
  <div id="report-sheet" hidden></div>
  <template id="report-list-template">
    <div>
      <div class="flex items-center justify-between px-2 pt-1 pb-3">
        <span>Observations</span>
        <button type="button" data-action="dismiss" aria-label="Close">×</button>
      </div>
      <div data-report-gate></div>
      <div data-report-rows><p>Loading your reports…</p></div>
      <button type="button" data-panel-add>New observation</button>
    </div>
  </template>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()) };

await import('../../static/js/report.js');
// SNOW-1520: the roundel's tap is Saved's (static/js/saved_panel.js),
// which since SNOW-1578 asks for window.pwaReportSheet.openForm().
await import('../../static/js/saved_panel.js');

const btn = document.getElementById('report-btn');
const sheet = document.getElementById('report-sheet');

let locateRequests;

beforeEach(async () => {
  globalThis.htmx.ajax.mockClear();
  locateRequests = [];
  document.addEventListener('snowdesk:locate-request', () => locateRequests.push(true));
  // SNOW-658: the roundel toggles, so each test has to start from a closed
  // sheet — otherwise every second tap in this beforeEach would close the
  // panel the test is about to read.
  sheet.hidden = true;
  btn.click();
  // The roundel asks for the form after its click's own dispatch.
  await new Promise((resolve) => setTimeout(resolve, 0));
});

describe('unverified tap on Report', () => {
  it('never asks the map for a location fix', () => {
    expect(locateRequests).toEqual([]);
  });

  it('never loads the report form', () => {
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });

  it('opens the sheet', () => {
    expect(sheet.hidden).toBe(false);
  });

  it('names the real blocker — verification, not sign-in', () => {
    expect(sheet.textContent).toContain('Verify your email');
  });

  it('does NOT offer a sign-in link, which this user has already used', () => {
    // The bug this guards: unverified falling through to the anonymous
    // branch, telling a signed-in user to sign in.
    expect(sheet.querySelector(`a[href="${SIGNIN_URL}"]`)).toBeNull();
  });

  it('carries a dismiss control, so the sheet is not a dead end (SNOW-474)', () => {
    expect(sheet.querySelector('[data-action="dismiss"]')).not.toBeNull();
  });
});

describe('unverified Report from the hold bar (SNOW-1485)', () => {
  it('gets the same verify-email gate, and loads no form', () => {
    window.pwaReportSheet.close();
    globalThis.htmx.ajax.mockClear();

    window.pwaReportSheet.reportAt(46.25, 7.5);

    expect(sheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(sheet.textContent).toContain('Verify your email');
    expect(sheet.querySelector(`a[href="${SIGNIN_URL}"]`)).toBeNull();
  });
});

describe('unverified openForm (SNOW-1578)', () => {
  it('shows the gate, with its ×, and loads no form', () => {
    window.pwaReportSheet.close();
    globalThis.htmx.ajax.mockClear();

    window.pwaReportSheet.openForm();

    expect(sheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(sheet.textContent).toContain('Verify your email');
    expect(sheet.querySelector('[data-action="dismiss"]')).not.toBeNull();
    expect(sheet.querySelector('[data-panel-add]')).toBeNull();
  });
});
