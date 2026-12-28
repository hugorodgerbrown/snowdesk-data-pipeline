/*
 * tests/js/test_device_routes.js — window.pwaSavedRoutes (static/js/
 * device_routes.js, SNOW-1761): a guest's routes kept, listed, renamed and
 * removed on the device, described again when they have fallen behind, and
 * moved into the account on signing in.
 *
 * Loaded afresh for each test, over one real db.js, as test_device_saves.js
 * does and for its reasons.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
import '../../static/js/db.js';
import '../../static/js/device_routes_core.js';

const STORE = 'data:device_routes';
const URLS = {
  rename: '/r/__UUID__/rename/',
  remove: '/r/__UUID__/delete/',
  preview: '/r/preview/',
  tour: '/r/tours/__UUID__/',
  'tour-terrain': '/r/tours/__UUID__/terrain/',
  file: '/r/device/file/',
  import: '/r/device/import/',
};
const FEED = '/r/routes.geojson';
const POINTS = [[7, 46], [7.01, 46.01]];

/** @param {string} uuid */
const tour = (uuid, extra = {}) => ({
  type: 'Feature',
  geometry: { type: 'LineString', coordinates: POINTS },
  properties: { tour: true, tour_uuid: uuid, name: `Tour ${uuid}`, distance_m: 900, bounds: [7, 46, 7.01, 46.01], ...extra },
});
/** What `routes:device_file` answers. */
const read = (track, extra = {}) => ({
  feature: { type: 'Feature', geometry: { type: 'LineString', coordinates: POINTS }, properties: { draft: true, name: 'Morning', distance_m: 900 } },
  track,
  notice: '',
  ...extra,
});
const gpx = new File(['<gpx/>'], 'm.gpx');
const fields = (call) => Object.fromEntries(call[1].body.entries());
const line = (extra = {}) => ({ points: POINTS, name: 'Mine', feature: null, distance_m: 1300, bounds: [7, 46, 7.01, 46.01], ...extra });

/** @type {[EventTarget, string, any][]} What the module bound, to unbind. */
let bound = [];

/**
 * Load the module for a guest, or for an account.
 *
 * @param {{user?: string, limit?: number, followed?: boolean}} [options]
 */
async function load({ user = '', limit = 3, followed = false } = {}) {
  const attributes = Object.entries(URLS).map(([name, url]) => `data-${name}="${url}"`).join(' ');
  document.body.innerHTML = `
    <div id="map" data-routes-eligible="${!!user || followed}"></div>
    <template id="device-routes-template" data-on-device="${!user}" data-limit="${limit}" ${attributes}></template>`;
  const bind = (target) => {
    const real = target.addEventListener.bind(target);
    return vi.spyOn(target, 'addEventListener').mockImplementation((type, fn, options) => {
      bound.push([target, type, fn]);
      real(type, fn, options);
    });
  };
  const spies = [bind(document), bind(window)];
  vi.resetModules();
  await import('../../static/js/device_store.js');
  await import('../../static/js/device_routes.js');
  spies.forEach((spy) => spy.mockRestore());
  return window.pwaSavedRoutes;
}

const stored = async () => (await window.pwaDb.getAll(STORE)) || [];
const json = (body, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const calls = (path) => fetchMock.mock.calls.filter(([url]) => String(url).startsWith(path));
const settle = () => new Promise((resolve) => setTimeout(resolve, 30));

/** @type {import('vitest').Mock} */
let fetchMock;
/** @type {import('vitest').Mock} */
let changed;

document.head.innerHTML = `
  <meta name="pwa-user-id" content="user-a">
  <meta name="pwa-app-version" content="b2">`;

beforeEach(async () => {
  await window.pwaDb.clear(STORE);
  fetchMock = vi.fn(async () => json({}, 500));
  vi.stubGlobal('fetch', fetchMock);
  window.pwaTelemetry = { emit: vi.fn() };
  window.MapSheet = { toast: vi.fn() };
  window.pwaSavedPlaces = { tellOnce: vi.fn(async () => true), request: vi.fn(async () => new Response('places')) };
  changed = vi.fn();
  document.addEventListener('snowdesk:routes-changed', changed);
});

afterEach(() => {
  document.removeEventListener('snowdesk:routes-changed', changed);
  bound.forEach(([target, type, fn]) => target.removeEventListener(type, fn));
  bound = [];
  vi.unstubAllGlobals();
  for (const name of ['pwaSavedRoutes', 'pwaSavedPlaces', 'pwaMapOverlayCache', 'pwaMutationQueue', 'pwaTelemetry', 'MapSheet']) {
    delete window[name];
  }
});

describe('a guest keeps', () => {
  it('a tour, with no request, and is told where it is', async () => {
    const routes = await load();
    expect(routes.onDevice()).toBe(true);
    const saved = await routes.saveTour(tour('sac-1'));
    expect(saved).toMatchObject({ status: 'saved', told: true, row: { kind: 'tour', ref: 'sac-1', build: 'b2' } });
    expect(await stored()).toHaveLength(1);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('the same tour once', async () => {
    const routes = await load();
    await routes.saveTour(tour('sac-1'));
    await routes.saveTour(tour('sac-1'));
    expect(await stored()).toHaveLength(1);
  });

  it('a line, and two of them saved at once', async () => {
    const routes = await load();
    await Promise.all([routes.saveLine(line()), routes.saveLine(line({ name: 'Other' }))]);
    expect((await routes.list()).map((row) => row.name).sort()).toEqual(['Mine', 'Other']);
  });

  it('no more than the limit, saved together or not', async () => {
    const routes = await load({ limit: 2 });
    const all = await Promise.all(['a', 'b', 'c'].map((uuid) => routes.saveTour(tour(uuid))));
    expect(all.map((saved) => saved.status)).toEqual(['saved', 'saved', 'full']);
    expect(await stored()).toHaveLength(2);
  });
});

describe('a GPX file (SNOW-1762)', () => {
  it('is read by the server and kept here, once', async () => {
    const routes = await load();
    fetchMock.mockImplementation(async () => json(read('t1', { notice: 'Becomes a trip.' })));
    const saved = await routes.saveFile(gpx);
    expect(saved).toMatchObject({ status: 'saved', notice: 'Becomes a trip.', row: { kind: 'file', name: 'Morning', track: 't1', build: 'b2' } });
    expect(fetchMock.mock.calls[0][0]).toBe(URLS.file);
    expect(fields(fetchMock.mock.calls[0]).file).toBeInstanceOf(File);
    expect((await routes.saveFile(gpx)).row.id).toBe(saved.row.id);
    expect(await stored()).toHaveLength(1);
  });

  it('the server refuses keeps nothing, and says which refusal', async () => {
    const routes = await load();
    fetchMock.mockImplementation(async () => json({}, 413));
    expect(await routes.saveFile(gpx)).toMatchObject({ status: 'refused', http: 413, row: null });
    expect(await stored()).toEqual([]);
  });

  it('past the limit is not kept', async () => {
    const routes = await load({ limit: 1 });
    await routes.saveLine(line());
    fetchMock.mockImplementation(async () => json(read('t1')));
    expect((await routes.saveFile(gpx)).status).toBe('full');
  });

  it('from the Explorer leaves the session once it is here', async () => {
    const routes = await load({ followed: true });
    fetchMock.mockImplementation(async (_url, init) => {
      const dropped = init.body.has('drop');
      if (dropped) expect(await stored()).toHaveLength(1);
      return json(dropped ? {} : read('t1', { entry: 'e1' }));
    });
    await routes.savePending();
    expect(fetchMock.mock.calls.map(fields)).toEqual([{ pending: '1' }, { drop: 'e1' }]);
    expect(changed).toHaveBeenCalledTimes(1);
    expect(window.MapSheet.toast).not.toHaveBeenCalled();
  });

  it('from the Explorer is one route when the session could not let go of it', async () => {
    const routes = await load({ followed: true });
    window.pwaSavedPlaces.tellOnce.mockResolvedValue(false);
    fetchMock.mockImplementation(async (_url, init) => {
      if (init.body.has('drop')) throw new TypeError('no signal');
      return json(read('t1'));
    });
    const first = await routes.savePending();
    const again = await routes.savePending();
    expect(again.row.id).toBe(first.row.id);
    expect(await stored()).toHaveLength(1);
    expect(window.MapSheet.toast).toHaveBeenLastCalledWith('Route saved.');
  });

  it('from the Explorer stays in the session when it is not kept', async () => {
    const routes = await load({ limit: 0 });
    fetchMock.mockImplementation(async () => json(read('t1')));
    expect((await routes.savePending()).row).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(changed).not.toHaveBeenCalled();
  });
});

describe('a guest changes', () => {
  it('a name, through the account\'s own address', async () => {
    const routes = await load();
    const { row } = await routes.saveTour(tour('sac-1'));
    const response = await routes.request(`/r/${row.id}/rename/`, { method: 'POST', body: 'name=Sunday' });
    expect(response.status).toBe(200);
    expect((await routes.list())[0].name).toBe('Sunday');
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('their mind', async () => {
    const routes = await load();
    const { row } = await routes.saveTour(tour('sac-1'));
    expect((await routes.request(`/r/${row.id}/delete/`, { method: 'POST' })).status).toBe(200);
    expect((await routes.request(`/r/${row.id}/delete/`, { method: 'POST' })).status).toBe(404);
    expect(await stored()).toHaveLength(0);
  });

  it('a place through window.pwaSavedPlaces', async () => {
    const routes = await load();
    await routes.request('/f/abc/rename/', { method: 'POST' });
    expect(window.pwaSavedPlaces.request).toHaveBeenCalledWith('/f/abc/rename/', { method: 'POST' });
  });
});

describe('the map\'s feed', () => {
  it('is the guest\'s own rows, with no request', async () => {
    const routes = await load();
    const { row } = await routes.saveTour(tour('sac-1'));
    const body = await (await routes.feed(FEED)).json();
    expect(body.features.map((feature) => feature.properties.uuid)).toEqual([row.id]);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('holds a followed link too', async () => {
    const routes = await load({ followed: true });
    await routes.saveTour(tour('sac-1'));
    fetchMock.mockImplementation(async () => json({ features: [{ properties: { token: 'sent' } }] }));
    const body = await (await routes.feed(FEED)).json();
    expect(body.features).toHaveLength(2);
    expect(body.features[1].properties.token).toBe('sent');
  });

  it('with no signal, holds the followed link as it was last drawn', async () => {
    const routes = await load({ followed: true });
    fetchMock.mockRejectedValue(new TypeError('Failed to fetch'));
    window.pwaMapOverlayCache = {
      getOverlay: async () => ({ features: [{ properties: { token: 'sent' } }, { properties: { uuid: 'gone', on_device: true } }] }),
    };
    const body = await (await routes.feed(FEED)).json();
    expect(body.features.map((feature) => feature.properties.token)).toEqual(['sent']);
  });

  it('drops a link the session no longer holds', async () => {
    const routes = await load({ followed: true });
    fetchMock.mockResolvedValue(json({}, 403));
    expect((await (await routes.feed(FEED)).json()).features).toEqual([]);
  });

  it('is the server\'s for an account', async () => {
    const routes = await load({ user: 'user-a' });
    fetchMock.mockResolvedValue(json({ features: [] }));
    await routes.feed(FEED);
    expect(calls(FEED)).toHaveLength(1);
  });
});

describe('a row behind this version of the app', () => {
  const put = (id, extra) => window.pwaDb.put(STORE, {
    id, kind: 'tour', ref: id, name: 'Kept', points: [], feature: tour(id), build: 'b1', saved_at: 1, claimed_by: null, ...extra,
  });

  it('is described again, and keeps its name', async () => {
    await put('sac-1');
    await put('mine', { kind: 'line', ref: '', points: POINTS, build: '' });
    fetchMock.mockImplementation(async (url) => json({
      feature: String(url) === URLS.preview ? { type: 'Feature', geometry: null, properties: { ascent_m: 400 } } : tour('sac-1', { distance_m: 950 }),
    }));
    const routes = await load();
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
    const rows = Object.fromEntries((await routes.list()).map((row) => [row.id, row]));
    expect(rows['sac-1']).toMatchObject({ name: 'Kept', build: 'b2' });
    expect(rows['sac-1'].feature.properties.distance_m).toBe(950);
    expect(rows.mine.feature.properties.ascent_m).toBe(400);
    expect(calls('/r/tours/sac-1/')[0][0]).toBe('/r/tours/sac-1/?sample=1');
    expect(JSON.parse(calls(URLS.preview)[0][1].body)).toEqual({ points: POINTS });
  });

  it('whose tour has gone keeps what it has, and is not asked about again', async () => {
    await put('sac-1');
    fetchMock.mockResolvedValue(json({}, 404));
    const routes = await load();
    await vi.waitFor(async () => expect((await routes.list())[0].build).toBe('b2'));
    expect((await routes.list())[0].feature).toEqual(tour('sac-1'));
    expect(changed).not.toHaveBeenCalled();
  });

  it('from a file is asked about by its track', async () => {
    await window.pwaDb.put(STORE, { ...window.pwaDeviceRoutesCore.fileRow(read('t1'), { id: 'f', now: 1, build: 'b1' }), name: 'Mine' });
    const again = read('t1');
    again.feature.properties.ascent_m = 700;
    fetchMock.mockImplementation(async () => json(again));
    await load();
    await settle();
    expect(fields(fetchMock.mock.calls[0])).toEqual({ track: 't1' });
    expect((await stored())[0]).toMatchObject({ name: 'Mine', build: 'b2', feature: { properties: { ascent_m: 700 } } });
  });

  it('waits when the server refuses, and the rest wait with it', async () => {
    await put('sac-1');
    await put('sac-2');
    fetchMock.mockResolvedValue(json({}, 429));
    const routes = await load();
    await settle();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect((await routes.list()).map((row) => row.build)).toEqual(['b1', 'b1']);
  });
});

describe('the point card\'s rows', () => {
  it('come from the tour, or from the line\'s own points', async () => {
    const routes = await load();
    const held = await routes.saveTour(tour('sac-1'));
    const drawn = await routes.saveLine(line());
    fetchMock.mockImplementation(async () => json({ rows: [{ i: 0 }] }));
    expect(await routes.terrain(held.row.id)).toEqual([{ i: 0 }]);
    expect(await routes.terrain(drawn.row.id)).toEqual([{ i: 0 }]);
    expect(fetchMock.mock.calls[0][0]).toBe('/r/tours/sac-1/terrain/');
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ points: POINTS, rows: true });
    expect(await routes.terrain('nobody')).toEqual([]);

    fetchMock.mockImplementation(async () => json(read('t1', { rows: [{ i: 1 }] })));
    const file = await routes.saveFile(gpx);
    expect(await routes.terrain(file.row.id)).toEqual([{ i: 1 }]);
    expect(fields(fetchMock.mock.calls.at(-1))).toEqual({ track: 't1', rows: '1' });
  });
});

describe('signing in', () => {
  const put = (id, savedAt, claimedBy = null) => window.pwaDb.put(STORE, {
    id, kind: 'line', ref: '', name: id, points: POINTS, feature: {}, build: 'b2', saved_at: savedAt, claimed_by: claimedBy,
  });
  const ids = async () => (await stored()).map((row) => row.id).sort();

  it('moves each route once, oldest first, and says so', async () => {
    await put('second', 2);
    await put('first', 1);
    fetchMock.mockImplementation(async () => json({ uuid: 'x' }));
    await load({ user: 'user-a' });
    await vi.waitFor(async () => expect(await ids()).toEqual([]));
    await vi.waitFor(() => expect(changed).toHaveBeenCalledTimes(1));
    const posts = calls(URLS.import);
    expect(posts.map(([, init]) => init.headers['Idempotency-Key'])).toEqual(['first', 'second']);
    expect(JSON.parse(posts[0][1].body)).toEqual({ kind: 'line', points: POINTS, name: 'first', account: 'user-a' });
    expect(changed.mock.calls[0][0].detail).toEqual({ uploaded: true });
    expect(window.pwaTelemetry.emit).toHaveBeenCalledWith('map.route.device_routes_moved', { count: 2 });
  });

  it('drops what the account has no room for, and says so once', async () => {
    await put('first', 1);
    await put('second', 2);
    fetchMock.mockImplementation(async () => json({ error: 'route_limit_reached' }, 409));
    await load({ user: 'user-a' });
    await vi.waitFor(() => expect(window.MapSheet.toast).toHaveBeenCalledTimes(1));
    expect(await ids()).toEqual([]);
    expect(changed).not.toHaveBeenCalled();
  });

  it('says it on a page with no map too', async () => {
    delete window.MapSheet;
    window.pwaMutationQueue = { announce: vi.fn() };
    await put('first', 1);
    fetchMock.mockImplementation(async () => json({ error: 'route_limit_reached' }, 409));
    await load({ user: 'user-a' });
    await vi.waitFor(() => expect(window.pwaMutationQueue.announce).toHaveBeenCalledTimes(1));
  });

  it('keeps them, stamped, when the answer is not one, and tries again', async () => {
    await put('first', 1);
    fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'));
    await load({ user: 'user-a' });
    await vi.waitFor(async () => expect((await stored())[0].claimed_by).toBe('user-a'));
    await settle();
    fetchMock.mockImplementation(async () => json({ uuid: 'x' }));
    window.dispatchEvent(new Event('online'));
    await vi.waitFor(async () => expect(await ids()).toEqual([]));
  });

  it('says so when a file became a trip', async () => {
    const trips = vi.fn();
    document.addEventListener('snowdesk:trips-changed', trips);
    await window.pwaDb.put(STORE, { ...window.pwaDeviceRoutesCore.fileRow(read('t1'), { id: 'f', now: 1, build: 'b2' }) });
    fetchMock.mockImplementation(async () => json({ uuid: 'x', trip: true }));
    await load({ user: 'user-a' });
    await vi.waitFor(() => expect(trips).toHaveBeenCalledTimes(1));
    expect(JSON.parse(calls(URLS.import)[0][1].body)).toEqual({ kind: 'file', track: 't1', name: 'Morning', account: 'user-a' });
    document.removeEventListener('snowdesk:trips-changed', trips);
  });

  it('never sends a route another account has claimed', async () => {
    await put('theirs', 1, 'user-b');
    const routes = await load({ user: 'user-a' });
    await routes.move();
    expect(fetchMock).not.toHaveBeenCalled();
    expect(await ids()).toEqual(['theirs']);
  });
});

it('without the tag, every call goes to the server', async () => {
  document.body.innerHTML = '';
  vi.resetModules();
  await import('../../static/js/device_store.js');
  await import('../../static/js/device_routes.js');
  await window.pwaSavedRoutes.feed(FEED);
  expect(calls(FEED)).toHaveLength(1);
  expect((await window.pwaSavedRoutes.saveTour(tour('sac-1'))).status).toBe('failed');
  expect(await stored()).toHaveLength(0);
});
