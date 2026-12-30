/*
 * tests/js/test_trips_panel_anonymous.js — the Saved → Trips sheet for a
 * signed-out visitor (static/js/trips_panel.js, SNOW-1518).
 *
 * The sheet renders for every reader since SNOW-1518, so Saved shows all
 * five tabs signed out. A visitor has no trips, so what is pinned here is
 * that the body is the shared sign-in prompt (static/js/signin_cta.js, the
 * pattern Places and Routes use), the + route picker is gone, and no list
 * or routes request is made. Its own file because trips_panel.js reads the
 * rows container on each open but is loaded once per file, against one
 * fixture; the signed-in behaviour is tests/js/test_trips_panel.js.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/row_removed.js';
import '../../static/js/map_sheet.js';
import '../../static/js/i18n_strings.js';
import '../../static/js/signin_cta.js';

const SIGNIN_URL = '/accounts/sign-in/';

document.body.innerHTML = `
  <div id="trips-sheet" hidden></div>
  <template id="trips-strings-template">
    <span data-string="signin-prompt">A trip is a day you share with other people, so it needs an account.</span>
    <span data-string="signin-cta">Sign in</span>
  </template>
  <template id="trips-sheet-template">
    <div>
      <div data-sheet-drag>
        <div data-saved-tab-row>
          <span data-panel-back-slot></span>
          <span>
            <div data-overflow-menu>
              <button type="button" data-overflow-trigger aria-label="Plan a trip"></button>
              <ul role="menu" hidden>
                <li role="none" data-trip-route-picker-items
                    data-routes-url="/routes/routes.geojson"
                    data-trip-new-url="/trips/new/"></li>
              </ul>
            </div>
          </span>
        </div>
      </div>
      <div data-trips-rows
           data-trips-url="/trips/partials/list/"
           data-trips-eligible="false"
           data-signin-url="${SIGNIN_URL}">
        <p>Loading your trips…</p>
      </div>
    </div>
  </template>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };
const fetchSpy = vi.fn(() => Promise.resolve({ ok: true, json: () => Promise.resolve({}) }));
vi.stubGlobal('fetch', fetchSpy);

await import('../../static/js/trips_panel.js');

const sheet = document.getElementById('trips-sheet');

afterEach(() => {
  if (window.pwaTripsSheet.isOpen()) window.pwaTripsSheet.close();
  globalThis.htmx.ajax.mockClear();
  fetchSpy.mockClear();
});

describe('a signed-out visitor opening Trips', () => {
  it('shows the sign-in prompt in place of the rows', () => {
    window.pwaTripsSheet.open();

    expect(sheet.hidden).toBe(false);
    const rows = sheet.querySelector('[data-trips-rows]');
    expect(rows.textContent).toContain('A trip is a day you share with other people, so it needs an account.');
    expect(rows.textContent).not.toContain('Loading your trips');
    const link = rows.querySelector('a');
    expect(link).not.toBeNull();
    expect(link.textContent).toBe('Sign in');
    expect(link.getAttribute('href').startsWith(SIGNIN_URL)).toBe(true);
  });

  it('makes no request for trips or routes', () => {
    window.pwaTripsSheet.open();

    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('removes the + route picker, and keeps the way back', () => {
    window.pwaTripsSheet.open();

    expect(sheet.querySelector('[data-overflow-menu]')).toBeNull();
    expect(sheet.querySelector('[data-panel-back-slot]')).not.toBeNull();
  });
});
