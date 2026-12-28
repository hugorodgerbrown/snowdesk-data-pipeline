/*
 * tests/js/test_device_store.js — window.pwaDeviceStore.loaded
 * (static/js/device_store.js, SNOW-1767).
 *
 * db.js is a stand-in here: what is tested is a read made before it has run,
 * as a panel opened from a link makes. The rest of the module is covered
 * through its two callers, test_device_saves.js and test_device_routes.js.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/device_saves_core.js';
import '../../static/js/device_routes_core.js';

const ROW = { id: 'a', claimed_by: null, saved_at: 1 };

/** @type {DocumentReadyState} */
let readyState;

beforeEach(async () => {
  readyState = 'interactive';
  vi.spyOn(document, 'readyState', 'get').mockImplementation(() => readyState);
  document.body.innerHTML = `
    <template id="device-saves-template" data-on-device="true"></template>
    <template id="device-routes-template" data-on-device="true"></template>`;
  vi.resetModules();
  await import('../../static/js/device_store.js');
});

afterEach(() => {
  delete window.pwaDb;
  delete window.pwaSavedPlaces;
  delete window.pwaSavedRoutes;
  document.body.innerHTML = '';
  vi.restoreAllMocks();
});

const runDb = () => {
  window.pwaDb = { isResetRequired: () => false, getAll: async () => [ROW] };
};

/** Whether a promise has settled, once the queue has been drained. */
async function settled(promise) {
  let done = false;
  promise.then(() => { done = true; });
  await new Promise((resolve) => { setTimeout(resolve, 0); });
  return done;
}

describe('a read made before db.js has run', () => {
  it.each([
    ['places', 'device_saves', 'pwaSavedPlaces'],
    ['routes', 'device_routes', 'pwaSavedRoutes'],
  ])('waits, so a guest\'s %s are not shown as gone', async (_name, file, global) => {
    await import(`../../static/js/${file}.js`);
    const listing = window[global].list();
    expect(await settled(listing)).toBe(false);
    runDb();
    document.dispatchEvent(new Event('DOMContentLoaded'));
    expect((await listing).map((row) => row.id)).toEqual(['a']);
  });

  it('ends with the page where db.js never runs', async () => {
    const waiting = window.pwaDeviceStore.loaded();
    expect(await settled(waiting)).toBe(false);
    window.dispatchEvent(new Event('load'));
    await waiting;
    expect(window.pwaDeviceStore.ready()).toBe(false);
  });
});

it('waits for nothing once db.js is there, or the page has loaded', async () => {
  runDb();
  expect(await settled(window.pwaDeviceStore.loaded())).toBe(true);
  delete window.pwaDb;
  readyState = 'complete';
  expect(await settled(window.pwaDeviceStore.loaded())).toBe(true);
});
