/*
 * tests/js/test_report_gate_anonymous.js — Vitest unit tests for
 * static/js/report.js's anonymous branch (SNOW-649).
 *
 * An anonymous tap on Report must open the sheet with a sign-in CTA and —
 * the part worth a test — must NOT ask the map for a location fix. Firing
 * `snowdesk:locate-request` for a user who cannot submit anything would put
 * a geolocation permission prompt in front of someone who has not asked for
 * one, which is both a privacy question and the kind of prompt that gets a
 * site permanently denied.
 *
 * `IS_ELIGIBLE` / `IS_UNVERIFIED` are read once when the IIFE runs, so each
 * eligibility state needs its own file — see test_report_location_flow.js
 * for the eligible path and test_report_gate_unverified.js for the third
 * state.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

const SIGNIN_URL = '/accounts/sign-in/';

document.body.innerHTML = `
  <button id="report-btn" data-saved-choice="observations"
          data-report-eligible="false"
          data-report-unverified="false"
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
      <button type="button" data-panel-add data-testid="saved-add-roundel">+</button>
      <button type="button" data-panel-add>Add observation</button>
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

describe('anonymous tap on Report', () => {
  it('never asks the map for a location fix', () => {
    expect(locateRequests).toEqual([]);
  });

  it('never loads the report form', () => {
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });

  it('opens the sheet', () => {
    expect(sheet.hidden).toBe(false);
  });

  it('explains why, rather than showing an empty sheet', () => {
    expect(sheet.textContent).toContain('Observations are shared with other skiers, so they need an account.');
  });

  it('offers a link to the configured sign-in page', () => {
    const link = sheet.querySelector(`a[href^="${SIGNIN_URL}"]`);
    expect(link).not.toBeNull();
    expect(link.textContent.trim()).toBe('Sign in');
  });

  it('returns the visitor to the map url they tapped it from (SNOW-903)', () => {
    window.history.replaceState(null, '', '/map/?d=2026-01-07&panel=reports');
    const link = sheet.querySelector(`a[href^="${SIGNIN_URL}"]`);
    link.addEventListener('click', (event) => event.preventDefault());

    link.click();

    const next = new URL(link.getAttribute('href'), window.location.origin).searchParams.get('next');
    expect(next).toBe('/map/?d=2026-01-07&panel=reports');
    window.history.replaceState(null, '', '/');
  });

  it('carries a dismiss control, so the sheet is not a dead end (SNOW-474)', () => {
    expect(sheet.querySelector('[data-action="dismiss"]')).not.toBeNull();
  });

  it("removes every add control, the header's + too (SNOW-1479)", () => {
    expect(sheet.querySelector('[data-panel-add]')).toBeNull();
  });
});

describe("anonymous Report from the hold bar (SNOW-1485)", () => {
  it('gets the same sign-in gate, and loads no form', () => {
    window.pwaReportSheet.close();
    globalThis.htmx.ajax.mockClear();

    window.pwaReportSheet.reportAt(46.25, 7.5);

    expect(sheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(sheet.textContent).toContain('Observations are shared with other skiers, so they need an account.');
    expect(sheet.querySelector(`a[href^="${SIGNIN_URL}"]`)).not.toBeNull();
    expect(Object.isFrozen(window.pwaReportSheet)).toBe(true);
  });
});

describe('anonymous openForm (SNOW-1578)', () => {
  it('shows the gate, with its ×, and loads no form', () => {
    window.pwaReportSheet.close();
    globalThis.htmx.ajax.mockClear();

    window.pwaReportSheet.openForm();

    expect(sheet.hidden).toBe(false);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(sheet.textContent).toContain('Observations are shared with other skiers, so they need an account.');
    expect(sheet.querySelector('[data-action="dismiss"]')).not.toBeNull();
    expect(sheet.querySelector('[data-panel-add]')).toBeNull();
  });
});
