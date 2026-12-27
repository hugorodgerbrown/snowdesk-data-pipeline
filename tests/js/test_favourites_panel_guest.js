/*
 * tests/js/test_favourites_panel_guest.js — a guest's Places panel
 * (static/js/favourites.js, SNOW-1760).
 *
 * Until SNOW-1760 a signed-out visitor got a sign-in prompt here in place of
 * the list and the add button. Now the panel is the same one, its list read
 * and its pin saved through window.pwaSavedPlaces. See
 * tests/js/test_favourites_panel.js for the signed-in path.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/map_sheet.js';

const PLACES_URL = '/favourites/partials/places/';

document.body.innerHTML = `
  <button id="favourite-add-btn" data-saved-choice="places"
          data-favourite-create-url="/favourites/partials/create/"
          data-favourite-places-url="${PLACES_URL}"></button>
  <div id="favourite-sheet" hidden></div>
  <template id="favourite-list-template">
    <div>
      <div data-favourites-rows><p>Loading your favourites…</p></div>
      <button type="button" data-panel-add>Add a favourite</button>
    </div>
  </template>
  <template id="favourite-create-template">
    <form id="favourite-create-form">
      <input name="name"><input type="hidden" name="lat"><input type="hidden" name="lon">
      <button type="submit">Save</button>
    </form>
  </template>
`;

globalThis.htmx = { ajax: vi.fn(() => Promise.resolve()), process: vi.fn() };
window.pwaSavedPlaces = {
  load: vi.fn(async () => {}),
  enqueue: vi.fn(async () => null),
  onDevice: () => true,
};

await import('../../static/js/favourites.js');
await import('../../static/js/saved_panel.js');

const sheet = /** @type {HTMLElement} */ (document.getElementById('favourite-sheet'));

beforeEach(() => {
  window.pwaFavouritesSheet.close();
  window.pwaSavedPlaces.load.mockClear();
  window.PlacePicker = { activate: vi.fn(), deactivate: vi.fn() };
});

describe("a guest's Places", () => {
  it('lists what is on the device, with the add button', () => {
    document.getElementById('favourite-add-btn').click();
    const rows = sheet.querySelector('[data-favourites-rows]');
    expect(sheet.hidden).toBe(false);
    expect(window.pwaSavedPlaces.load).toHaveBeenCalledWith(rows, PLACES_URL);
    expect(globalThis.htmx.ajax).not.toHaveBeenCalled();
    expect(sheet.querySelector('[data-panel-add]')).not.toBeNull();
    expect(sheet.textContent).not.toContain('Sign in');
  });

  it('opens the form on the spot from the hold bar (SNOW-1485)', () => {
    window.pwaFavouritesSheet.createAt(46.25, 7.5);
    expect(sheet.querySelector('#favourite-create-form')).not.toBeNull();
    expect(window.PlacePicker.activate).toHaveBeenCalled();
  });

  it('saves the pin on the device, not through the queue', async () => {
    window.pwaMutationQueue = { enqueue: vi.fn() };
    vi.stubGlobal('pwaDb', {});
    window.pwaFavouritesSheet.createAt(46.25, 7.5);
    const form = /** @type {HTMLFormElement} */ (sheet.querySelector('#favourite-create-form'));
    form.elements.namedItem('name').value = 'Hut';
    form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await vi.waitFor(() => expect(window.pwaSavedPlaces.enqueue).toHaveBeenCalled());
    const [operation] = window.pwaSavedPlaces.enqueue.mock.calls[0];
    expect(new URLSearchParams(operation.body).get('name')).toBe('Hut');
    expect(window.pwaMutationQueue.enqueue).not.toHaveBeenCalled();
  });
});
