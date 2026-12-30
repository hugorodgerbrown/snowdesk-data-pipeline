/*
 * tests/js/test_device_saves.js — window.pwaSavedPlaces (static/js/
 * device_saves.js, SNOW-1760): a guest's places saved, listed, renamed and
 * removed on the device, and moved into the account on signing in.
 *
 * db.js is the real one over fake-indexeddb and is loaded once: its global
 * cannot be redefined. device_saves.js reads who is reading as it loads, so
 * each test loads it afresh through `load`.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/db.js';
import '../../static/js/device_saves_core.js';

const STORE = 'data:device_saves';
const FIRST_SAVE = 'Saved in this browser. Sign in to ensure';
const URLS = {
  create: '/f/create/',
  'resort-create': '/f/resort-create/',
  'place-save': '/f/place/',
  'region-toggle': '/f/region/XX-0000/toggle/',
  rename: '/f/__UUID__/rename/',
  remove: '/f/__UUID__/delete/',
  feed: '/f/favourites.geojson',
  places: '/f/places/',
  'region-list': '/f/regions/',
  'weather-panel': '/p/weather/',
  'avalanche-panel': '/p/avalanche/',
  'pin-sheet': '/p/favourite/__UUID__/',
  'device-feed': '/f/device/feed/',
  'device-places': '/f/device/places/',
  'device-pin-sheet': '/p/device-pin/',
  import: '/f/device/import/',
};

/** @type {[EventTarget, string, any][]} What the module bound, to unbind. */
let bound = [];

/**
 * Load the module for a guest, or for the account named.
 *
 * @param {{user?: string, limit?: number}} [options]
 */
async function load({ user = '', limit = 3 } = {}) {
  const attributes = Object.entries(URLS).map(([name, url]) => `data-${name}="${url}"`).join(' ');
  // db.js reads who is signed in once a page, so it is the same all through;
  // whether this page is a guest's is the template's to say.
  document.head.innerHTML = '<meta name="pwa-user-id" content="user-a">';
  document.body.innerHTML = `
    <template id="device-saves-template" data-on-device="${!user}" data-limit="${limit}" ${attributes}></template>
    <template id="device-saves-offline-template"><div>
      <ul><li data-device-name></li></ul><p>Needs a connection.</p></div></template>
    <div id="rows"><p>Loading…</p></div>`;
  const bind = (target) => {
    const real = target.addEventListener.bind(target);
    return vi.spyOn(target, 'addEventListener').mockImplementation((type, fn, options) => {
      bound.push([target, type, fn]);
      real(type, fn, options);
    });
  };
  const spies = [bind(document), bind(window)];
  vi.resetModules();
  delete window.pwaSavedPlaces;
  await import('../../static/js/device_store.js');
  await import('../../static/js/device_saves.js');
  spies.forEach((spy) => spy.mockRestore());
  return window.pwaSavedPlaces;
}

const post = (fields) => ({ method: 'POST', body: new URLSearchParams(fields).toString() });
const rowsEl = () => /** @type {HTMLElement} */ (document.getElementById('rows'));
const stored = async () => (await window.pwaDb.getAll(STORE)) || [];
const answer = (body, status = 200, type = 'text/html') =>
  new Response(body, { status, headers: { 'Content-Type': type } });
/** The rows a POST carried. */
const sent = (call) => JSON.parse(new URLSearchParams(call[1].body).get('saves'));

/** @type {import('vitest').Mock} */
let fetchMock;
/** @type {import('vitest').Mock} */
let changed;

beforeEach(async () => {
  await window.pwaDb.clear(STORE);
  await window.pwaDb.clear('meta:app');
  fetchMock = vi.fn(async () => answer('<p>From the server</p>'));
  vi.stubGlobal('fetch', fetchMock);
  globalThis.htmx = { ajax: vi.fn(async () => {}), process: vi.fn() };
  window.pwaMutationQueue = { enqueue: vi.fn(async () => 'key-1') };
  window.pwaTelemetry = { emit: vi.fn() };
  window.MapSheet = { toast: vi.fn() };
  changed = vi.fn();
  document.addEventListener('snowdesk:favourites-changed', changed);
});

afterEach(() => {
  document.removeEventListener('snowdesk:favourites-changed', changed);
  bound.forEach(([target, type, fn]) => target.removeEventListener(type, fn));
  bound = [];
  vi.unstubAllGlobals();
  for (const name of ['pwaSavedPlaces', 'pwaMutationQueue', 'pwaTelemetry', 'MapSheet']) delete window[name];
});

describe('a guest saves', () => {
  it('on the device, with no request', async () => {
    const saved = await load();
    expect(saved.onDevice()).toBe(true);
    const response = await saved.request(URLS.create, post({ name: 'Hut', lat: 46, lon: 7 }));
    const [row] = await stored();
    expect(await response.json()).toEqual({ uuid: row.id });
    expect(row).toMatchObject({ kind: 'pin', name: 'Hut', claimed_by: null });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('through the queue\'s own call, and the map hears of it', async () => {
    const saved = await load();
    const operation = { method: 'POST', url: URLS['resort-create'], body: 'resort_slug=verbier' };
    expect(await saved.enqueue(operation, { name: 'Verbier', lat: 46.1, lon: 7.2 })).toBeNull();
    expect(window.pwaMutationQueue.enqueue).not.toHaveBeenCalled();
    expect((await saved.list())[0]).toMatchObject({ kind: 'resort', ref: 'verbier', name: 'Verbier', lat: 46.1 });
    expect(changed).toHaveBeenCalledTimes(1);
  });

  it('two at once without passing the limit', async () => {
    const saved = await load({ limit: 1 });
    const answers = await Promise.all([1, 2].map((lat) => saved.request(URLS.create, post({ lat, lon: 7 }))));
    expect(answers.map((each) => each.status).sort()).toEqual([200, 409]);
    expect(await stored()).toHaveLength(1);
    expect(window.MapSheet.toast).toHaveBeenCalledWith(expect.stringContaining('saved-pin limit'));
  });

  it('from two tabs at once without passing the limit', async () => {
    // The browser's own lock, one holder at a time across tabs.
    let held = Promise.resolve();
    vi.stubGlobal('navigator', Object.create(navigator, {
      locks: { value: { request: (_name, work) => (held = held.then(() => work())) } },
    }));
    const tabs = [await load({ limit: 1 }), await load({ limit: 1 })];
    const answers = await Promise.all(tabs.map((tab, i) => tab.request(URLS.create, post({ lat: 45 + i, lon: 7 }))));
    expect(answers.map((each) => each.status).sort()).toEqual([200, 409]);
    expect(await stored()).toHaveLength(1);
  });

  it('and is told once where it is kept', async () => {
    const saved = await load();
    const said = () => window.MapSheet.toast.mock.calls.filter(([line]) => line.startsWith(FIRST_SAVE));
    await saved.request(URLS.create, post({ lat: 46, lon: 7 }));
    await vi.waitFor(() => expect(said()).toHaveLength(1));
    expect(said()[0][0]).toContain('available on all devices');
    await saved.request(URLS.create, post({ lat: 45, lon: 7 }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(said()).toHaveLength(1);
  });

  it('and a page with no map hears the note as an event', async () => {
    const saved = await load();
    delete window.MapSheet;
    const note = new Promise((resolve) => {
      document.addEventListener('snowdesk:device-save-note', resolve, { once: true });
    });
    await saved.request(URLS.create, post({ lat: 46, lon: 7 }));
    expect((await note).detail.text).toContain(FIRST_SAVE);
  });

  it('renames, and removes from a row menu without the form being sent', async () => {
    const saved = await load();
    await saved.request(URLS.create, post({ name: 'Hut', lat: 46, lon: 7 }));
    const [row] = await saved.list();
    await saved.request(URLS.rename.replace('__UUID__', row.id), post({ name: 'Cabane' }));
    expect((await saved.list())[0].name).toBe('Cabane');

    const xhr = {};
    const done = new Promise((resolve) => document.addEventListener('htmx:afterRequest', resolve, { once: true }));
    const before = new CustomEvent('htmx:beforeRequest', {
      bubbles: true, cancelable: true,
      detail: { requestConfig: { verb: 'post', path: saved.removeUrl(row.id) }, elt: rowsEl(), xhr },
    });
    rowsEl().dispatchEvent(before);
    expect(before.defaultPrevented).toBe(true);
    const { detail } = await done;
    expect([detail.xhr, detail.successful]).toEqual([xhr, true]);
    expect(await stored()).toHaveLength(0);
  });

  it('and other forms go to the server as they did', async () => {
    await load();
    const before = new CustomEvent('htmx:beforeRequest', {
      bubbles: true, cancelable: true, detail: { requestConfig: { verb: 'post', path: '/reports/create/' } },
    });
    document.body.dispatchEvent(before);
    expect(before.defaultPrevented).toBe(false);
  });
});

describe('a guest reads', () => {
  /** Load, with a resort and a region saved. */
  async function withSaves() {
    const saved = await load();
    await saved.request(URLS['resort-create'], post({ resort_slug: 'verbier' }), { name: 'Verbier', lat: 46.1, lon: 7.2 });
    await saved.request('/f/region/CH-1/toggle/', { method: 'POST' }, { name: 'Bas-Valais' });
    return saved;
  }

  it('Places drawn by the server from the rows it is sent', async () => {
    const saved = await withSaves();
    const seen = [];
    for (const name of ['htmx:beforeSend', 'htmx:afterRequest']) {
      rowsEl().addEventListener(name, (event) => seen.push([name, event.detail.successful]));
    }
    await saved.load(rowsEl(), URLS.places);
    expect(rowsEl().textContent).toBe('From the server');
    expect(globalThis.htmx.process).toHaveBeenCalledWith(rowsEl());
    const [url, init] = fetchMock.mock.calls[0];
    expect([url, init.method]).toEqual([URLS['device-places'], 'POST']);
    expect(sent(fetchMock.mock.calls[0]).map((row) => row.ref).sort()).toEqual(['CH-1', 'verbier']);
    expect(seen).toEqual([['htmx:beforeSend', false], ['htmx:afterRequest', true]]);
  });

  it('a failed list says so, then that the request is over', async () => {
    const saved = await withSaves();
    fetchMock.mockImplementation(async () => answer('', 500));
    const seen = [];
    for (const name of ['htmx:responseError', 'htmx:afterRequest']) {
      rowsEl().addEventListener(name, (event) => seen.push([name, event.detail.successful]));
    }
    await saved.load(rowsEl(), URLS.places);
    expect(rowsEl().textContent).toBe('Loading…');
    expect(seen).toEqual([['htmx:responseError', false], ['htmx:afterRequest', false]]);
  });

  it.each([
    ['Places', URLS.places, ['Bas-Valais', 'Verbier']],
    ['Weather', `${URLS['weather-panel']}?d=2026-01-02`, ['Verbier']],
    ['Avalanche', URLS['avalanche-panel'], ['Bas-Valais']],
  ])('%s with no signal: the names, and what needs a connection', async (_name, url, names) => {
    const saved = await withSaves();
    fetchMock.mockImplementation(async () => { throw new TypeError('Failed to fetch'); });
    const html = await (await saved.request(url)).text();
    const holder = document.createElement('div');
    holder.innerHTML = html;
    expect([...holder.querySelectorAll('li')].map((li) => li.textContent)).toEqual(names);
    expect(holder.textContent).toContain('Needs a connection.');
  });

  it('draws a name as text, never as markup', async () => {
    const saved = await load();
    await saved.request(URLS.create, post({ name: '<img src=x>', lat: 46, lon: 7 }));
    fetchMock.mockImplementation(async () => answer('', 504));
    await saved.load(rowsEl(), URLS.places);
    expect(rowsEl().querySelector('img')).toBeNull();
    expect(rowsEl().textContent).toContain('<img src=x>');
  });

  it('the panels with their own address, day and all; with nothing saved, the page everyone gets', async () => {
    const saved = await load();
    const url = `${URLS['weather-panel']}?d=2026-01-02`;
    await saved.request(url, { headers: { 'HX-Request': 'true' } });
    expect(fetchMock.mock.calls[0]).toEqual([url, { headers: { 'HX-Request': 'true' } }]);
    await saved.request(URLS.create, post({ lat: 46, lon: 7 }));
    await saved.request(url);
    expect(fetchMock.mock.calls[1][0]).toBe(url);
    expect(fetchMock.mock.calls[1][1].method).toBe('POST');
  });

  it('the map feed, and keeps what the server knows of each row', async () => {
    const saved = await withSaves();
    const [resort] = (await saved.list()).filter((row) => row.kind === 'resort');
    fetchMock.mockImplementation(async () => answer(JSON.stringify({
      type: 'FeatureCollection', features: [], facts: { [resort.id]: { name: 'Verbier', region_name: 'Martigny' } },
    }), 200, 'application/json'));
    await saved.request(URLS.feed);
    expect((await stored()).find((row) => row.id === resort.id)).toMatchObject({ region_name: 'Martigny', resolved: true });
    fetchMock.mockImplementation(async () => { throw new TypeError('Failed to fetch'); });
    const offline = await (await saved.request(URLS.feed)).json();
    expect(offline.features.map((each) => each.properties.resort_region_name)).toEqual(['Martigny']);
  });

  it('its pinned regions from the rows alone', async () => {
    const saved = await withSaves();
    await saved.load(rowsEl(), URLS['region-list']);
    expect(rowsEl().querySelector('[data-pinned-region]').dataset.pinnedRegion).toBe('CH-1');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('a pin\'s own sheet by posting that row, and says when it has gone', async () => {
    const saved = await withSaves();
    const [first] = await saved.list();
    await saved.request(`${URLS['pin-sheet'].replace('__UUID__', first.id)}?d=2026-01-02`);
    expect(fetchMock.mock.calls[0][0]).toBe(`${URLS['device-pin-sheet']}?d=2026-01-02`);
    expect(sent(fetchMock.mock.calls[0])).toHaveLength(1);
    expect((await saved.request(URLS['pin-sheet'].replace('__UUID__', 'gone'))).status).toBe(404);
  });

  it('passes a cancelled read on to its caller', async () => {
    const saved = await withSaves();
    fetchMock.mockImplementation(async () => { throw new DOMException('stop', 'AbortError'); });
    await expect(saved.request(URLS['weather-panel'])).rejects.toThrow('stop');
  });
});

describe('an account', () => {
  it('has the calls it always had', async () => {
    const saved = await load({ user: 'user-a' });
    expect(saved.onDevice()).toBe(false);
    await saved.request(URLS.create, post({ lat: 46, lon: 7 }));
    expect(fetchMock.mock.calls[0][0]).toBe(URLS.create);
    expect(await saved.enqueue({ url: URLS.create })).toBe('key-1');
    await saved.load(rowsEl(), URLS.places);
    expect(globalThis.htmx.ajax).toHaveBeenCalledWith('GET', URLS.places, { target: rowsEl(), swap: 'innerHTML' });
    expect(await stored()).toHaveLength(0);
    expect(await saved.list()).toEqual([]);
  });
});

describe('signing in', () => {
  /** A guest's row, as the store holds it. */
  const put = (id, savedAt, claimedBy = null) => window.pwaDb.put(STORE, {
    id, kind: 'pin', ref: '', name: id, lat: 46, lon: savedAt, saved_at: savedAt, claimed_by: claimedBy,
    region_id: '', region_name: '', height_m: null, resolved: false,
  });
  const ids = async () => (await stored()).map((row) => row.id).sort();

  it('moves each row once, oldest first, and empties the device', async () => {
    await put('b', 2);
    await put('a', 1);
    await load({ user: 'user-a' });
    await vi.waitFor(async () => expect(await stored()).toHaveLength(0));
    expect(fetchMock.mock.calls.map((call) => [call[0], sent(call)[0].id, call[1].headers['Idempotency-Key']]))
      .toEqual([[URLS.import, 'a', 'a'], [URLS.import, 'b', 'b']]);
    // Who the page was drawn for, so the server can refuse a stale tab's.
    expect(new URLSearchParams(fetchMock.mock.calls[0][1].body).get('account')).toBe('user-a');
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.favourite.device_saves_moved', { count: 2 });
  });

  it('waits for the page, whose store may load after this file', async () => {
    await put('a', 1);
    const state = vi.spyOn(document, 'readyState', 'get').mockReturnValue('interactive');
    await load({ user: 'user-a' });
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(fetchMock).not.toHaveBeenCalled();
    state.mockRestore();
    window.dispatchEvent(new Event('load'));
    await vi.waitFor(async () => expect(await stored()).toHaveLength(0));
  });

  it('leaves another account\'s rows where they are', async () => {
    await put('mine', 1);
    await put('theirs', 2, 'user-b');
    const saved = await load({ user: 'user-a' });
    await saved.move();
    expect(await ids()).toEqual(['theirs']);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('with no signal keeps them, claimed, for the connection to return', async () => {
    await put('a', 1);
    fetchMock.mockImplementation(async () => { throw new TypeError('Failed to fetch'); });
    const saved = await load({ user: 'user-a' });
    await saved.move();
    expect((await stored())[0].claimed_by).toBe('user-a');
    fetchMock.mockImplementation(async () => answer('{}', 201, 'application/json'));
    window.dispatchEvent(new Event('online'));
    await vi.waitFor(async () => expect(await stored()).toHaveLength(0));
  });

  it('drops what is refused for good, and says when the account is full', async () => {
    await put('gone', 1);
    await put('over', 2);
    fetchMock.mockImplementation(async (_url, init) => (
      answer('', sent([null, init])[0].id === 'gone' ? 404 : 409)
    ));
    const saved = await load({ user: 'user-a' });
    await saved.move();
    expect(await stored()).toHaveLength(0);
    expect(window.MapSheet.toast).toHaveBeenCalledWith(expect.stringContaining('saved-pin limit'));
    expect(changed).not.toHaveBeenCalled();
  });

  it('says so on a page with no map', async () => {
    await put('over', 1);
    delete window.MapSheet;
    window.pwaMutationQueue.announce = vi.fn();
    fetchMock.mockImplementation(async () => answer('', 409));
    await (await load({ user: 'user-a' })).move();
    expect(window.pwaMutationQueue.announce).toHaveBeenCalledWith(expect.stringContaining('saved-pin limit'));
  });

  it('stops at a passing fault, keeping the rest', async () => {
    await put('a', 1);
    await put('b', 2);
    fetchMock.mockImplementation(async () => answer('', 403));
    const saved = await load({ user: 'user-a' });
    await saved.move();
    expect(await ids()).toEqual(['a', 'b']);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('a claimed row is not a guest\'s to see', async () => {
    await put('theirs', 2, 'user-b');
    const saved = await load();
    expect(await saved.list()).toEqual([]);
    expect(await ids()).toEqual(['theirs']);
  });
});

it('without the tag, every call goes to the server', async () => {
  document.body.innerHTML = '';
  vi.resetModules();
  await import('../../static/js/device_store.js');
  await import('../../static/js/device_saves.js');
  await window.pwaSavedPlaces.request('/f/create/', { method: 'POST' });
  expect(fetchMock).toHaveBeenCalledTimes(1);
  expect(await stored()).toHaveLength(0);
});

describe('a device whose saves cannot be read', () => {
  afterEach(() => vi.restoreAllMocks());
  const breakReads = () => vi.spyOn(IDBObjectStore.prototype, 'getAll').mockImplementation(() => {
    throw new DOMException('Broken', 'DataError');
  });

  it('still shows the forecast every guest gets', async () => {
    const saved = await load();
    breakReads();
    const response = await saved.request('/p/weather/?d=2026-12-30', { headers: { 'HX-Request': 'true' } });
    expect(await response.text()).toContain('From the server');
    expect(fetchMock.mock.calls[0][0]).toBe('/p/weather/?d=2026-12-30');
  });

  it('does not say that nothing is saved', async () => {
    const saved = await load();
    breakReads();
    await expect(saved.request('/p/avalanche/')).rejects.toThrow('Broken');
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
