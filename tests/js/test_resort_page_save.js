/*
 * tests/js/test_resort_page_save.js — a guest's Save on the resort page
 * (static/js/resort_page_save.js, SNOW-1760).
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

/** @type {any[]} */
let rows;
/** @type {import('vitest').Mock} */
let request;

/**
 * @param {{iconOnly?: boolean}} [options]
 */
async function load({ iconOnly = false } = {}) {
  document.body.innerHTML = `
    <template id="device-saves-template" data-resort-create="/f/resort-create/"></template>
    <button data-resort-page-save="verbier" data-resort-name="Verbier" data-resort-lat="46.1" data-resort-lon="7.2"
            data-label-save="Save resort" data-label-saved="Saved" data-favourited="false" aria-pressed="false">
      <svg fill="none"></svg>${iconOnly ? '' : '<span data-save-word>Save resort</span>'}</button>
    <p data-device-save-note hidden></p>`;
  vi.resetModules();
  await import('../../static/js/resort_page_save.js');
  await new Promise((resolve) => setTimeout(resolve, 0));
  return /** @type {HTMLButtonElement} */ (document.querySelector('[data-resort-page-save]'));
}

beforeEach(() => {
  rows = [];
  request = vi.fn(async (url) => {
    rows = url === '/f/resort-create/' ? [{ id: 'save-1', kind: 'resort', ref: 'verbier' }] : [];
    return { ok: true };
  });
  window.pwaSavedPlaces = { list: async () => rows, request, removeUrl: (id) => `/f/${id}/delete/` };
});

describe('the Save button', () => {
  it('saves the resort with what the page knows of it, then removes it', async () => {
    const button = await load();
    button.click();
    expect(button.disabled).toBe(true);
    await vi.waitFor(() => expect(button.disabled).toBe(false));
    expect(request).toHaveBeenCalledWith(
      '/f/resort-create/', { method: 'POST', body: 'resort_slug=verbier' }, { name: 'Verbier', lat: 46.1, lon: 7.2 },
    );
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect(button.textContent.trim()).toBe('Saved');
    expect(button.querySelector('svg').getAttribute('fill')).toBe('currentColor');

    button.click();
    await vi.waitFor(() => expect(button.getAttribute('aria-pressed')).toBe('false'));
    expect(request.mock.calls[1][0]).toBe('/f/save-1/delete/');
    expect(button.textContent.trim()).toBe('Save resort');
  });

  it('opens saved when the device has it, named in its label when it is an icon', async () => {
    rows = [{ id: 'save-1', kind: 'resort', ref: 'verbier' }];
    const button = await load({ iconOnly: true });
    expect(button.getAttribute('aria-label')).toBe('Saved');
    expect(button.dataset.favourited).toBe('true');
  });

  it('stays as it was when the save is refused', async () => {
    request.mockImplementation(async () => ({ ok: false }));
    const button = await load();
    button.click();
    await vi.waitFor(() => expect(button.disabled).toBe(false));
    expect(button.getAttribute('aria-pressed')).toBe('false');
  });

  it('shows the first-save note, which the page has no toast for', async () => {
    await load();
    document.dispatchEvent(new CustomEvent('snowdesk:device-save-note', { detail: { text: 'On this device only.' } }));
    const note = /** @type {HTMLElement} */ (document.querySelector('[data-device-save-note]'));
    expect([note.hidden, note.textContent]).toEqual([false, 'On this device only.']);
  });
});
