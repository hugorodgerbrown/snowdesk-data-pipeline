/*
 * tests/js/test_map_basemap_wash_tuning.js — the staff panel that tunes the
 * Conditions wash over the basemap (static/js/map_basemap_wash_tuning.js).
 *
 * MapSheet.attach is stubbed (a close empties the sheet) and
 * window.pwaBasemapWash is a stub whose tune records what it is handed; the
 * core is the real one. What is pinned: nothing runs without
 * data-basemap-wash-tuning; the request event opens the panel on the
 * strength in use; a move tunes the wash and saves it at once; Reset tunes
 * to the default and forgets the saved value.
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/basemap_wash_core.js';

const core = window.pwaBasemapWashCore;

const MARKUP = (tuning) => `
  <div id="map" ${tuning ? 'data-basemap-wash-tuning' : ''}></div>
  <div id="map-basemap-wash-tuning-sheet" hidden></div>
  <template id="map-basemap-wash-tuning-template">
    <div data-map-basemap-wash-tuning>
      <output data-basemap-wash-readout>50</output>
      <input type="range" min="0" max="90" step="1" value="50" data-basemap-wash-input>
      <button type="button" data-action="basemap-wash-reset">Reset</button>
    </div>
  </template>`;

let controller = null;

/** A stand-in for MapSheet.attach. */
function stubMapSheet() {
  window.MapSheet = {
    attach: (el) => {
      controller = {
        open: vi.fn(() => el.removeAttribute('hidden')),
        isOpen: () => !el.hasAttribute('hidden'),
      };
      return controller;
    },
  };
}

/**
 * Load a fresh copy of the panel over a stub wash.
 *
 * @param {{tuning?: boolean, current?: number}} [options]
 */
async function boot({ tuning = true, current = core.DEFAULT_STRENGTH } = {}) {
  document.body.innerHTML = MARKUP(tuning);
  stubMapSheet();
  let now = current;
  window.pwaBasemapWash = {
    strength: () => now,
    tune: vi.fn((value) => {
      now = core.normaliseStrength(value);
      return now;
    }),
  };
  controller = null;
  vi.resetModules();
  await import('../../static/js/map_basemap_wash_tuning.js');
}

/** Open the panel the way the "?" menu does. */
function openPanel() {
  document.dispatchEvent(new CustomEvent('snowdesk:map-basemap-wash-tuning-requested'));
}

/** @returns {HTMLInputElement} */
const slider = () => document.querySelector('[data-basemap-wash-input]');

afterEach(() => {
  document.body.innerHTML = '';
  delete window.MapSheet;
  delete window.pwaBasemapWash;
  window.localStorage.clear();
});

describe('map_basemap_wash_tuning', () => {
  it('does nothing without data-basemap-wash-tuning', async () => {
    await boot({ tuning: false });
    expect(controller).toBeNull();
  });

  it('opens on the strength in use', async () => {
    await boot({ current: 0.35 });
    openPanel();
    expect(controller.open).toHaveBeenCalled();
    expect(slider().value).toBe('35');
    expect(document.querySelector('[data-basemap-wash-readout]').value).toBe('35');
  });

  it('tunes the wash and saves it on a move', async () => {
    await boot();
    openPanel();
    slider().value = '65';
    slider().dispatchEvent(new Event('input', { bubbles: true }));
    expect(window.pwaBasemapWash.tune).toHaveBeenCalledWith(0.65);
    expect(window.localStorage.getItem(core.STORAGE_KEY)).toBe('0.65');
    expect(document.querySelector('[data-basemap-wash-readout]').value).toBe('65');
  });

  it('resets to the default and forgets the saved strength', async () => {
    window.localStorage.setItem(core.STORAGE_KEY, '0.2');
    await boot({ current: 0.2 });
    openPanel();
    document.querySelector('[data-action="basemap-wash-reset"]').click();
    expect(window.pwaBasemapWash.tune).toHaveBeenCalledWith(core.DEFAULT_STRENGTH);
    expect(window.localStorage.getItem(core.STORAGE_KEY)).toBeNull();
    expect(slider().value).toBe('50');
  });
});
