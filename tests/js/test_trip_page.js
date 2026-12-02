/*
 * tests/js/test_trip_page.js — the trip page's own module
 * (static/js/trip_page.js, SNOW-1570).
 *
 * What is worth asserting, and why:
 *
 *   - Rename, in the title row's "…" menu (SNOW-1584 moved it there, below
 *     Upload GPX), opens the details card's Edit in place and focuses the
 *     trip's name: without it the menu item does nothing at all;
 *   - a refused Upload GPX or Save to my routes says so in the status line,
 *     the routes cap (409) in its own words, because htmx swaps nothing on
 *     a 4xx and the press would otherwise look ignored;
 *   - a refusal of anything else on the page is not this module's to
 *     report;
 *   - the status line is hidden while empty and shown once anything,
 *     including Save to my routes' out-of-band fill, writes into it;
 *   - the strings come from the page's template, not the module.
 *
 * What the page renders, and in what order, is asserted server-side in
 * tests/trips/test_views.py.
 */

import { beforeAll, beforeEach, describe, expect, it } from 'vitest';

import '../../static/js/i18n_strings.js';

const PAGE = `
  <div data-testid="trip-title-row">
    <h1>Dawn patrol</h1>
    <div data-overflow-menu>
      <button type="button" data-overflow-trigger aria-expanded="true">…</button>
      <ul id="trip-page-actions-menu" role="menu">
        <li role="none"><a role="menuitem" href="#">Plan again</a></li>
        <li role="none">
          <form data-trip-page-upload>
            <label role="menuitem">Upload GPX<input type="file" name="file" data-upload></label>
          </form>
        </li>
        <li role="none" data-trip-save-to-routes="abc">
          <form><button type="submit" role="menuitem" data-save>Save to my routes</button></form>
        </li>
        <li role="none">
          <button type="button" role="menuitem" data-trip-page-rename>
            <svg aria-hidden="true"></svg><span data-rename-label>Rename</span>
          </button>
        </li>
      </ul>
    </div>
  </div>
  <p id="trip-page-status" role="status" hidden></p>
  <details data-trip-edit>
    <summary>Edit</summary>
    <form><input name="name" value="Dawn patrol"></form>
  </details>
  <form data-other><button type="submit" data-other-button>Other</button></form>
  <template id="trip-page-strings-template">
    <span data-string="upload-failed">Le fichier ne convient pas.</span>
    <span data-string="save-route-failed">Itinéraire non enregistré.</span>
    <span data-string="save-route-limit">Limite atteinte.</span>
  </template>`;

/**
 * Fire an htmx refusal from an element.
 *
 * @param {Element} elt
 * @param {string} name `htmx:responseError` or `htmx:sendError`.
 * @param {number} [status]
 */
function refuse(elt, name, status) {
  const detail = { elt, xhr: status === undefined ? null : { status } };
  elt.dispatchEvent(new CustomEvent(name, { bubbles: true, detail }));
}

const status = () => document.getElementById('trip-page-status').textContent;

beforeAll(async () => {
  document.body.innerHTML = PAGE;
  await import('../../static/js/trip_page.js');
});

beforeEach(() => {
  document.body.innerHTML = PAGE;
});

describe('Rename', () => {
  it("opens the details card's Edit in place and focuses the name", () => {
    document.querySelector('[data-trip-page-rename]').click();

    expect(document.querySelector('details[data-trip-edit]').open).toBe(true);
    expect(document.activeElement).toBe(document.querySelector('input[name="name"]'));
  });

  it('opens Edit from a press on the menu item\'s label', () => {
    // A press lands on the item's text, inside the button.
    document
      .querySelector('[data-rename-label]')
      .dispatchEvent(new MouseEvent('click', { bubbles: true }));

    expect(document.querySelector('details[data-trip-edit]').open).toBe(true);
  });

  it('answers false where there is no Edit in place', () => {
    document.body.innerHTML = '<p>Nothing to edit</p>';

    expect(self.pwaTripPage.openEdit()).toBe(false);
  });
});

describe('the status line', () => {
  it('says a refused upload was refused', () => {
    refuse(document.querySelector('[data-upload]'), 'htmx:responseError', 400);

    expect(status()).toBe('Le fichier ne convient pas.');
  });

  it('names the routes cap on a 409 from Save to my routes', () => {
    refuse(document.querySelector('[data-save]'), 'htmx:responseError', 409);

    expect(status()).toBe('Limite atteinte.');
  });

  it('says a Save to my routes that never arrived failed', () => {
    refuse(document.querySelector('[data-save]'), 'htmx:sendError');

    expect(status()).toBe('Itinéraire non enregistré.');
  });

  it("leaves anything else's refusal alone", () => {
    refuse(document.querySelector('[data-other-button]'), 'htmx:responseError', 400);

    expect(status()).toBe('');
  });
});

describe('the status line is hidden while empty', () => {
  const line = () => document.getElementById('trip-page-status');

  it('shows itself when a refusal is said', () => {
    expect(line().hidden).toBe(true);

    refuse(document.querySelector('[data-upload]'), 'htmx:responseError', 400);

    expect(line().hidden).toBe(false);
  });

  it("shows Save to my routes' out-of-band fill", () => {
    line().textContent = 'Saved to your routes.';
    // As htmx 2 fires it: on the request's swap target (another element),
    // naming the out-of-band element in its detail.
    document.querySelector('[data-other]').dispatchEvent(
      new CustomEvent('htmx:oobAfterSwap', { bubbles: true, detail: { target: line() } }),
    );

    expect(line().hidden).toBe(false);
  });

  it('stays hidden for an out-of-band swap elsewhere', () => {
    const other = document.querySelector('[data-other]');
    other.dispatchEvent(
      new CustomEvent('htmx:oobAfterSwap', { bubbles: true, detail: { target: other } }),
    );

    expect(line().hidden).toBe(true);
  });
});

describe('messageFor', () => {
  it('maps a refusal to its string', () => {
    expect(self.pwaTripPage.messageFor('upload', 413)).toBe('upload-failed');
    expect(self.pwaTripPage.messageFor('save-route', 409)).toBe('save-route-limit');
    expect(self.pwaTripPage.messageFor('save-route', 500)).toBe('save-route-failed');
  });
});
