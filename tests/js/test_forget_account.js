/*
 * tests/js/test_forget_account.js — what leaves the device with an account
 * (static/js/forget_account.js, SNOW-1760).
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/db.js';
import '../../static/js/forget_account.js';

const keysOf = async (store) => (await window.pwaDb.getAll(store)).map((row) => row.key ?? row.id ?? row.uuid);
const postMessage = vi.fn();

beforeEach(async () => {
  postMessage.mockClear();
  Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: { controller: { postMessage } } });
  await window.pwaDb.put('data:map_overlays', { key: 'favourites:a', principal: 'user-a' });
  await window.pwaDb.put('data:map_overlays', { key: 'resorts', principal: 'user-b' });
  await window.pwaDb.put('data:panel_rows', { key: 'trips:a', principal: 'user-a' });
  await window.pwaDb.put('data:favourites', { uuid: 'fav-1' });
  await window.pwaDb.put('data:device_saves', { id: 'save-1', claimed_by: 'user-a' });
});

afterEach(() => {
  delete (/** @type {any} */ (navigator).serviceWorker);
});

describe('pwaForgetAccount', () => {
  it("drops the account's rows and leaves everyone else's", async () => {
    await window.pwaForgetAccount('user-a');
    expect(await keysOf('data:map_overlays')).toEqual(['resorts']);
    expect(await keysOf('data:panel_rows')).toEqual([]);
    expect(await keysOf('data:favourites')).toEqual([]);
    // Its owner's next sign-in finishes moving it.
    expect(await keysOf('data:device_saves')).toEqual(['save-1']);
    expect(postMessage).toHaveBeenCalledWith({ type: 'forget-principal', principal: 'user-a' });
  });

  it('does nothing for a guest', async () => {
    await window.pwaForgetAccount('');
    expect(await keysOf('data:panel_rows')).toEqual(['trips:a']);
    expect(postMessage).not.toHaveBeenCalled();
  });

  it('works with no service worker', async () => {
    delete (/** @type {any} */ (navigator).serviceWorker);
    await window.pwaForgetAccount('user-a');
    expect(await keysOf('data:panel_rows')).toEqual([]);
  });
});
