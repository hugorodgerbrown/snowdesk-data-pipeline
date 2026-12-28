/*
 * tests/js/test_routes_panel_pending_share.js — the routes panel for a
 * signed-out visitor holding a followed share link (SNOW-764).
 *
 * The third combination of the panel's two eligibility attributes, and its
 * own module instance for the reason test_routes_panel_anonymous.js gives:
 * routes.js captures both once, when its IIFE runs.
 *
 *   eligible + upload-eligible  → the ordinary signed-in panel
 *                                 (test_routes_panel.js)
 *   neither                     → the guest's own rows, from the device
 *                                 (test_routes_panel_anonymous.js)
 *   eligible, no account        → HERE. They were sent a route, so there
 *                                 ARE rows; saving one still needs an
 *                                 account. One carried over from the GPX
 *                                 Explorer is theirs to keep (SNOW-1762).
 *
 * What this file pins is that the server's rows load and stay: a guest's own
 * routes are painted from the device beside them (SNOW-1761), never in their
 * place, and an empty device does not say "no routes" over the sent one.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';
import '../../static/js/share.js';

document.body.innerHTML = `
  <button id="route-add-btn" data-saved-choice="routes"
          data-routes-eligible="true"
          data-routes-upload-eligible="false"
          data-signin-url="/sign-in/"
          data-route-create-url="/routes/partials/create/"
          data-route-list-url="/routes/partials/list/?variant=map"
          data-route-rename-url-template="/routes/partials/__UUID__/rename/"></button>
  <div id="route-sheet" hidden></div>
  <div id="map-sheet-toast" class="hidden"><span data-toast-body></span></div>
  <template id="route-list-template">
    <div>
      <div data-routes-rows><p>Loading your routes…</p></div>
      <ul data-routes-device hidden></ul>
      <div data-routes-device-note hidden><a data-signin-url="/sign-in/">Sign in</a></div>
      <div data-panel-foot>
        <button type="button" data-panel-add>Add a route</button>
      </div>
    </div>
  </template>
  <template id="route-device-row-template"><li><button data-row-label></button></li></template>
  <template id="route-device-empty-template"><p>No routes yet</p></template>
  <form id="route-upload-form" hidden>
    <input type="hidden" name="csrfmiddlewaretoken" value="tok">
    <input type="file" id="route-upload-input" name="file">
  </form>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/device_routes_core.js');
let kept = [];
window.pwaSavedRoutes = { onDevice: () => true, list: async () => kept, remove: async () => true, savePending: vi.fn() };
await import('../../static/js/routes.js');
// SNOW-1520: the roundel's tap is Saved's (window.pwaSavedPanel.openAt).
await import('../../static/js/saved_panel.js');

const btn = document.getElementById('route-add-btn');
const sheet = document.getElementById('route-sheet');

beforeEach(() => {
  globalThis.htmx.ajax.mockClear();
  globalThis.fetch = vi.fn(() => Promise.resolve({ ok: true, status: 200 }));
  sheet.hidden = true;
  sheet.replaceChildren();
});

describe('a signed-out visitor holding a pending share', () => {
  it('loads the rows — the shared route is what they came for', () => {
    btn.click();

    expect(globalThis.htmx.ajax).toHaveBeenCalledTimes(1);
    // The URL is used VERBATIM — the server puts ?variant=map on it, and
    // rebuilding the path here would silently render the wrong row shape.
    expect(globalThis.htmx.ajax.mock.calls[0][1]).toBe(
      '/routes/partials/list/?variant=map',
    );
  });

  it('leaves the rows container alone, with nothing kept on the device', async () => {
    kept = [];
    btn.click();
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(sheet.querySelector('[data-routes-rows]').textContent).toBe('Loading your routes…');
    expect(sheet.querySelector('[data-routes-device-note]').hidden).toBe(true);
  });

  it('lists the device\'s routes beside them, and the note that says so', async () => {
    kept = [{ id: 'mine', name: 'Mine', feature: { properties: {} } }];
    btn.click();
    await vi.waitFor(() => expect(sheet.querySelector('[data-route-device-key="mine"]')).not.toBeNull());

    expect(sheet.querySelector('[data-routes-rows]').textContent).toBe('Loading your routes…');
    expect(sheet.querySelector('[data-routes-device-note]').hidden).toBe(false);
  });
});

describe('a route carried over from the GPX Explorer (SNOW-1762)', () => {
  /** Open the panel on the row routes:list answers, and press its Save. */
  async function press(answer) {
    window.pwaSavedRoutes.savePending.mockImplementation(answer);
    btn.click();
    sheet.querySelector('[data-routes-rows]').innerHTML =
      '<div data-route-keep-pending><button type="button">Save route</button></div>';
    const button = sheet.querySelector('[data-route-keep-pending] button');
    button.click();
    expect(button.disabled).toBe(true);
    await new Promise((resolve) => setTimeout(resolve, 0));
    return button;
  }

  it('is kept on the device by its Save', async () => {
    await press(async () => ({ status: 'saved', row: { id: 'r' } }));
    expect(window.pwaSavedRoutes.savePending).toHaveBeenCalledTimes(1);
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it.each([
    ['the device is full', async () => ({ status: 'full', row: null }), /limit/],
    ['there is no answer', async () => { throw new TypeError('no signal'); }, /Try again/],
  ])('says so and can be pressed again when %s', async (_when, answer, words) => {
    const button = await press(answer);
    expect(button.disabled).toBe(false);
    expect(document.getElementById('map-sheet-toast').textContent).toMatch(words);
  });

  // Last: from here on the session holds nothing.
  it('leaves the device\'s own list once the session holds none', async () => {
    kept = [{ id: 'mine', name: 'Mine', feature: { properties: {} } }];
    btn.click();
    const rows = sheet.querySelector('[data-routes-rows]');
    document.dispatchEvent(new CustomEvent('htmx:responseError', { detail: { target: rows, xhr: { status: 403 } } }));
    await vi.waitFor(() => expect(sheet.querySelector('[data-route-device-key="mine"]')).not.toBeNull());

    expect(rows.textContent).toBe('');
    globalThis.htmx.ajax.mockClear();
    document.dispatchEvent(new CustomEvent('snowdesk:routes-changed'));
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });
});
