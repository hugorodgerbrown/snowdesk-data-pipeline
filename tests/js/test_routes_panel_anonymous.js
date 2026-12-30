/*
 * tests/js/test_routes_panel_anonymous.js — the routes panel for a guest who
 * has followed no link: their own routes, kept on the device (SNOW-1761).
 *
 * Its own file because routes.js captures who is reading once, as its IIFE
 * runs, from #route-add-btn's data attributes. The guest who HAS followed a
 * link is a third module instance: test_routes_panel_pending_share.js.
 *
 * window.pwaSavedRoutes is a stub here; test_device_routes.js covers the
 * real one, over IndexedDB, a chosen file's reading among it (SNOW-1762).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

document.body.innerHTML = `
  <button id="route-add-btn" data-saved-choice="routes"
          data-routes-eligible="false"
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
      <div data-routes-device-note hidden>
        Saved on this device. <a data-signin-url="/sign-in/" href="/sign-in/">Sign in</a>
      </div>
      <button type="button" data-panel-add>Add a route</button>
    </div>
  </template>
  <template id="route-device-row-template">
    <li data-row-renameable>
      <button type="button" data-row-label></button>
      <input data-row-rename-input hidden>
      <span data-row-meta></span>
      <button type="button" data-overflow-trigger id="t" aria-controls="m"></button>
      <ul id="m" role="menu">
        <li><a role="menuitem" data-device-route-signin href="/sign-in/">Plan a trip</a></li>
        <li><button role="menuitem" data-row-rename data-route-rename="">Rename</button></li>
        <li><button role="menuitem" data-device-route-remove>Delete</button></li>
      </ul>
    </li>
  </template>
  <template id="route-confirmation-template">
    <p>Route saved!</p>
    <input data-card-name-input>
    <p data-route-confirmation-notice hidden></p>
    <div data-route-confirmation-tools hidden><div data-open-tool="edit"></div></div>
  </template>
  <template id="route-device-empty-template"><p>No routes yet</p></template>
  <form id="route-upload-form" hidden>
    <input type="hidden" name="csrfmiddlewaretoken" value="tok">
    <input type="file" id="route-upload-input" name="file">
  </form>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };

await import('../../static/js/signin_cta.js');
await import('../../static/js/inline_rename.js');
await import('../../static/js/row_rename_commit.js');
await import('../../static/js/device_routes_core.js');

/** @type {any[]} What the device holds, newest first. */
let kept = [];
window.pwaSavedRoutes = {
  onDevice: () => true,
  list: async () => kept,
  remove: vi.fn(async (id) => {
    kept = kept.filter((row) => row.id !== id);
    return true;
  }),
  request: vi.fn(async () => new Response(null, { status: 200 })),
  saveFile: vi.fn(),
  savePending: vi.fn(),
};
await import('../../static/js/routes.js');
// SNOW-1520: the roundel's tap is Saved's (window.pwaSavedPanel.openAt).
await import('../../static/js/saved_panel.js');

const btn = document.getElementById('route-add-btn');
const sheet = document.getElementById('route-sheet');
const uploadInput = document.getElementById('route-upload-input');

const row = (id, name) => ({
  id, name, feature: { properties: { distance_m: 12300, ascent_m: 850, descent_m: 840, bounds: [7, 46, 7.1, 46.1] } },
});
const deviceRow = (id) => sheet.querySelector(`[data-route-device-key="${id}"]`);

beforeEach(() => {
  kept = [row('r-1', 'Rosablanche'), row('r-2', '')];
  window.pwaSavedRoutes.remove.mockClear();
  window.pwaSavedRoutes.request.mockClear();
  globalThis.htmx.ajax.mockClear();
  globalThis.fetch = vi.fn(() => Promise.resolve({ ok: true, status: 200 }));
  sheet.hidden = true;
  sheet.replaceChildren();
});

describe('the signed-out branch', () => {
  it('still opens the panel — the roundel is not a dead control', () => {
    btn.click();

    expect(sheet.hidden).toBe(false);
  });

  it('lists the routes on the device, with their figures and the note', async () => {
    btn.click();
    await vi.waitFor(() => expect(deviceRow('r-1')).not.toBeNull());

    const label = deviceRow('r-1').querySelector('[data-row-label]');
    expect(label.textContent).toBe('Rosablanche');
    expect(label.getAttribute('data-route-open')).toBe('r-1');
    expect(label.getAttribute('data-row-focus')).toBe('7,46,7.1,46.1');
    expect(deviceRow('r-1').querySelector('[data-row-meta]').textContent).toBe('12.3km · 850m ↑ · 840m ↓');
    expect(deviceRow('r-2').querySelector('[data-row-label]').textContent).toBe('Untitled route');
    expect(sheet.querySelector('[data-routes-rows]').textContent.trim()).toBe('');
    const note = sheet.querySelector('[data-routes-device-note]');
    expect(note.hidden).toBe(false);
    // SNOW-903: with a `next` back to the page it was tapped on.
    expect(note.querySelector('a').getAttribute('href')).toMatch(/^\/sign-in\/\?next=/);
  });

  it('gives each row its own menu, whose trips go to sign-in', async () => {
    btn.click();
    await vi.waitFor(() => expect(deviceRow('r-2')).not.toBeNull());

    const triggers = [...sheet.querySelectorAll('[data-overflow-trigger]')];
    expect(new Set(triggers.map((el) => el.id)).size).toBe(2);
    triggers.forEach((el) => expect(document.getElementById(el.getAttribute('aria-controls'))).not.toBeNull());
    expect(deviceRow('r-1').querySelector('[data-device-route-signin]').getAttribute('href')).toMatch(/\?next=/);
  });

  it('says there is nothing yet when the device holds none', async () => {
    kept = [];
    btn.click();
    await vi.waitFor(() => expect(sheet.querySelector('[data-routes-rows]').textContent).toBe('No routes yet'));

    expect(sheet.querySelector('[data-routes-device-note]').hidden).toBe(true);
  });

  it('says so when the device cannot be read, rather than nothing at all', async () => {
    const list = vi.spyOn(window.pwaSavedRoutes, 'list').mockRejectedValue(new Error('lost'));
    btn.click();
    await vi.waitFor(() => (
      expect(sheet.querySelector('[data-routes-rows]').textContent).toContain("couldn't be read")
    ));
    list.mockRestore();
  });

  it('deletes one once confirmed, and lists what is left', async () => {
    btn.click();
    await vi.waitFor(() => expect(deviceRow('r-1')).not.toBeNull());
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false);

    deviceRow('r-1').querySelector('[data-device-route-remove]').click();
    expect(confirm.mock.calls[0][0]).toContain('Delete Rosablanche?');
    expect(window.pwaSavedRoutes.remove).not.toHaveBeenCalled();

    confirm.mockReturnValue(true);
    deviceRow('r-1').querySelector('[data-device-route-remove]').click();
    await vi.waitFor(() => expect(deviceRow('r-1')).toBeNull());
    expect(deviceRow('r-2')).not.toBeNull();
    confirm.mockRestore();
  });

  it('renames one on the device', async () => {
    btn.click();
    await vi.waitFor(() => expect(deviceRow('r-1')).not.toBeNull());

    deviceRow('r-1').querySelector('[data-route-rename]').click();
    const input = deviceRow('r-1').querySelector('[data-row-rename-input]');
    input.value = 'Sunday';
    input.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));

    await vi.waitFor(() => expect(window.pwaSavedRoutes.request).toHaveBeenCalledTimes(1));
    expect(window.pwaSavedRoutes.request.mock.calls[0][0]).toBe('/routes/partials/r-1/rename/');
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it('offers the upload, and opens the picker', () => {
    btn.click();
    const picker = vi.spyOn(uploadInput, 'click').mockImplementation(() => {});

    sheet.querySelector('[data-panel-add]').click();

    expect(picker).toHaveBeenCalledTimes(1);
    picker.mockRestore();
  });

  it('never requests the list', () => {
    // routes:list answers 403 for a guest who has followed no link, and the
    // failure would paint the panel's error line over their own rows.
    btn.click();

    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
  });
});

describe('a guest\'s file (SNOW-1762)', () => {
  const kept1 = { ...row('f-1', 'Morning'), kind: 'file' };

  /** Choose a file, as the picker's `change` does. */
  async function choose() {
    Object.defineProperty(uploadInput, 'files', {
      configurable: true,
      value: [new File(['<gpx></gpx>'], 'x.gpx')],
    });
    uploadInput.dispatchEvent(new Event('change', { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 0));
  }

  beforeEach(() => {
    window.pwaRowFocus = { reveal: vi.fn() };
  });

  it('is kept on the device, named, and shown on the map', async () => {
    window.pwaSavedRoutes.saveFile.mockResolvedValue({ status: 'saved', row: kept1, http: 200, notice: 'It becomes your trip.' });
    const changed = vi.fn();
    document.addEventListener('snowdesk:routes-changed', changed);
    btn.click();
    await choose();
    document.removeEventListener('snowdesk:routes-changed', changed);

    expect(globalThis.fetch).not.toHaveBeenCalled();
    expect(sheet.textContent).toContain('Route saved!');
    expect(sheet.querySelector('[data-card-name-input]').value).toBe('Morning');
    const notice = sheet.querySelector('[data-route-confirmation-notice]');
    expect([notice.hidden, notice.textContent]).toEqual([false, 'It becomes your trip.']);
    // Edit recording is an account's.
    expect(sheet.querySelector('[data-route-confirmation-tools]').hidden).toBe(true);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(window.pwaRowFocus.reveal).toHaveBeenCalledWith(
      expect.objectContaining({ coordinates: [7, 46, 7.1, 46.1] }),
    );
  });

  it.each([
    ['is not a GPX', async () => ({ status: 'refused', http: 400, row: null }), /GPX/],
    ['is too large', async () => ({ status: 'refused', http: 413, row: null }), /too large/],
    ['is one too many', async () => ({ status: 'full', http: 200, row: null }), /limit/],
    ['got no answer', async () => { throw new TypeError('no signal'); }, /Try again/],
  ])('that %s is a toast, and the list stays', async (_when, answer, words) => {
    window.pwaSavedRoutes.saveFile.mockImplementation(answer);
    btn.click();
    await choose();

    expect(sheet.textContent).not.toContain('Route saved!');
    expect(document.getElementById('map-sheet-toast').textContent).toMatch(words);
    expect(sheet.querySelector('[data-routes-rows]')).not.toBeNull();
  });
});
