/*
 * tests/js/test_db.js — Vitest unit tests for static/js/db.js (SNOW-375, SNOW-495).
 *
 * Ports 9 of the 10 cases from the retired `tests/e2e/test_pwa_db.py`
 * (Playwright) onto the Vitest + jsdom + fake-indexeddb harness added in
 * SNOW-495 — the tenth (Reset Required) lives in its own file,
 * `test_db_reset_required.js`, because db.js's `_resetRequired` flag is a
 * one-way latch for the module's lifetime and Vitest only guarantees a
 * fresh module per test FILE, not per test.
 *
 * `db.js` is a browser IIFE that assigns a frozen, non-configurable
 * `window.pwaDb` — importing it for side effects runs the IIFE once per
 * file. `beforeEach` deletes the underlying IndexedDB database for a clean
 * slate; this fires db.js's own `onversionchange` handler (which drops its
 * memoised connection), the in-process equivalent of the Playwright
 * `_delete_db` helper. The Playwright-only page-navigation and
 * background-`/api`-feed-blocking scaffolding is dropped — there is no page
 * or map.js here, so the sync-log tests call the API directly.
 */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/db.js';

const DB_NAME = 'snowdesk-pwa-v1';
const STATIC_STORES = ['queue:mutations', 'queue:events', 'meta:sync', 'meta:app'];
// SNOW-418 (schema v2) — added alongside the four version-1 stores above.
const V2_STORES = [...STATIC_STORES, 'data:favourites'];
// SNOW-482 (schema v3) — added alongside the five version-2 stores above.
const V3_STORES = [...V2_STORES, 'log:sync'];
// SNOW-492 (schema v4) — added alongside the six version-3 stores above.
const V4_STORES = [...V3_STORES, 'data:map_overlays'];
// SNOW-812 (schema v5) — added alongside the seven version-4 stores above.
const V5_STORES = [...V4_STORES, 'log:debug'];
// SNOW-661 (schema v6) — added alongside the eight version-5 stores above.
const V6_STORES = [...V5_STORES, 'data:panel_rows'];
// SNOW-973 (schema v7) — added alongside the nine version-6 stores above.
const V7_STORES = [...V6_STORES, 'data:route_bulletins'];
// SNOW-1062 (schema v8) — removed data:route_bulletins, leaving the nine
// version-6 stores.
const V8_STORES = [...V6_STORES];
// SNOW-1582 (schema v9) — added log:download_runs, indexed by areaId.
const V9_STORES = [...V8_STORES, 'log:download_runs'];
// SNOW-1760 (schema v10) — added data:device_saves, a guest's saved places.
const V10_STORES = [...V9_STORES, 'data:device_saves'];
// SNOW-1761 (schema v11) — added data:device_routes, a guest's saved routes.
const V11_STORES = [...V10_STORES, 'data:device_routes'];

/**
 * Delete the PWA database and wait for the deletion to actually complete.
 *
 * Mirrors the retired `tests/e2e/test_pwa_db.py::_delete_db` — deliberately does not
 * resolve on `onblocked` (a pending, not yet completed, delete): db.js
 * yields its memoised connection on `versionchange`, so a blocked delete
 * unblocks itself and `onsuccess` still fires.
 */
function deleteDb() {
  return new Promise((resolve) => {
    try {
      const req = indexedDB.deleteDatabase(DB_NAME);
      req.onsuccess = () => resolve();
      req.onerror = () => resolve();
    } catch (_e) {
      resolve();
    }
  });
}

beforeEach(async () => {
  await deleteDb();
});

// ---------------------------------------------------------------------------
// 1. Fresh open creates every static store at the current version.
// ---------------------------------------------------------------------------

describe('fresh open', () => {
  it('creates all twelve stores at version 11', async () => {
    const db = await window.pwaDb.open();
    expect(db.version).toBe(11);
    expect(Array.from(db.objectStoreNames).sort()).toEqual([...V11_STORES].sort());
  });

  it('indexes log:download_runs by areaId (SNOW-1582)', async () => {
    const db = await window.pwaDb.open();
    const store = db.transaction('log:download_runs', 'readonly').objectStore('log:download_runs');
    expect(Array.from(store.indexNames)).toEqual(['areaId']);
    expect(store.autoIncrement).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// 2. put / get / delete / getAll / count / clear round-trip on queue:events.
// ---------------------------------------------------------------------------

describe('round trip on queue:events', () => {
  it('put returns a key, get / getAll return the row, delete removes it', async () => {
    const db = window.pwaDb;
    const store = 'queue:events';
    const key1 = await db.put(store, { event: 'pwa.sw.installed', ts: 1 });
    const key2 = await db.put(store, { event: 'pwa.sw.activated', ts: 2 });
    const one = await db.get(store, key1);
    const all = await db.getAll(store);
    const before = await db.count(store);
    await db.delete(store, key1);
    const after = await db.count(store);
    await db.clear(store);
    const cleared = await db.count(store);

    expect(key1).toBe(1);
    expect(key2).toBe(2);
    expect(one).toEqual({ event: 'pwa.sw.installed', ts: 1, id: 1 });
    expect(all.length).toBe(2);
    expect(before).toBe(2);
    expect(after).toBe(1);
    expect(cleared).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// 3. context() shape.
// ---------------------------------------------------------------------------

describe('context()', () => {
  it('returns the seven envelope-context keys with sane defaults', () => {
    const ctx = window.pwaDb.context();

    expect(Object.keys(ctx).sort()).toEqual(
      [
        'session_id',
        'user_id',
        'client_version',
        'platform',
        'install_state',
        'sw_state',
        'connection',
      ].sort(),
    );
    // session_id is generated (random-ish string, non-empty).
    expect(typeof ctx.session_id).toBe('string');
    expect(ctx.session_id).not.toBe('');
    // user_id: anonymous by default in the test env.
    expect([null, '']).toContain(ctx.user_id);
    // client_version comes from <meta name="pwa-app-version">.
    expect(typeof ctx.client_version).toBe('string');
    // platform: web / ios / android — jsdom's default UA reads as web.
    expect(['web', 'ios', 'android']).toContain(ctx.platform);
    // install_state: standalone / browser — jsdom is browser.
    expect(ctx.install_state).toBe('browser');
    // sw_state: activated / none. jsdom has no serviceWorker, so 'none'.
    expect(['activated', 'none']).toContain(ctx.sw_state);
    // connection: unknown in jsdom (no NetworkInformation API).
    expect(typeof ctx.connection).toBe('string');
  });

  it('is stable within a page (module) lifetime', () => {
    const a = window.pwaDb.context();
    const b = window.pwaDb.context();

    expect(a).toBe(b);
    expect(a.session_id).toBe(b.session_id);
  });
});

// ---------------------------------------------------------------------------
// 4. Schema upgrade — a pre-existing v1 DB gains data:favourites (SNOW-418).
// ---------------------------------------------------------------------------

/**
 * Open a raw (not-via-db.js) connection at ``version`` with exactly
 * ``storeNames`` created, seed one row into `queue:events`, then close the
 * connection. Mirrors the manual `indexedDB.open` seeding blocks in the
 * retired Playwright tests.
 */
function seedLegacyDb(version, storeNames) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, version);
    req.onupgradeneeded = (evt) => {
      const d = evt.target.result;
      for (const name of storeNames) {
        if (name === 'data:favourites') {
          d.createObjectStore(name, { keyPath: 'uuid' });
        } else {
          d.createObjectStore(name, { keyPath: 'id', autoIncrement: true });
        }
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  }).then(
    (db) =>
      new Promise((resolve, reject) => {
        const tx = db.transaction('queue:events', 'readwrite');
        const putReq = tx.objectStore('queue:events').put({ event: 'pre-existing' });
        putReq.onsuccess = () => {
          db.close();
          resolve(putReq.result);
        };
        putReq.onerror = () => reject(putReq.error);
      }),
  );
}

/**
 * Open the DB through db.js and read back row 1 of `queue:events`.
 *
 * A raw connection opened by `seedLegacyDb` above may still be settling its
 * `close()` when db.js's upgrade transaction starts — db.js surfaces that as
 * a distinct `idb_blocked` rejection precisely so callers can retry (the
 * same contract a real second-tab consumer relies on), so retry until the
 * block clears rather than treating it as a genuine failure.
 */
async function openViaDbJsAndRead() {
  let db = null;
  for (let attempt = 0; attempt < 40; attempt++) {
    try {
      db = await window.pwaDb.open();
      break;
    } catch (err) {
      if (String(err && err.message) !== 'idb_blocked') throw err;
      await new Promise((resolve) => setTimeout(resolve, 10));
    }
  }
  if (!db) throw new Error('idb_blocked did not clear within retry budget');
  const row = await window.pwaDb.get('queue:events', 1);
  return { version: db.version, names: Array.from(db.objectStoreNames).sort(), row };
}

describe('schema upgrades', () => {
  it('a pre-existing v1 DB (four stores) gains every missing store', async () => {
    const seeded = await seedLegacyDb(1, STATIC_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v2 DB (five stores) gains every store added since', async () => {
    const seeded = await seedLegacyDb(2, V2_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v3 DB (six stores) gains every store added since', async () => {
    const seeded = await seedLegacyDb(3, V3_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v4 DB (seven stores) gains every store added since', async () => {
    // SNOW-812: log:debug is created for EVERY client at v5, not only for
    // those holding the debug_log waffle flag. The store is a schema fact —
    // gating its creation on a per-user flag would leave two populations on
    // the same DB_VERSION with different schemas, which no later migration
    // could tell apart. An empty store costs nothing.
    const seeded = await seedLegacyDb(4, V4_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v5 DB (eight stores) gains every store added since', async () => {
    // SNOW-661: the store the field-observation panel repaints itself from
    // offline. Created generically by _runMigrations — the point of the case
    // is that a device already on v5 reaches v6 without losing the rows it
    // seeded there, not that a new branch was written.
    const seeded = await seedLegacyDb(5, V5_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v6 DB (nine stores) gains every store added since', async () => {
    // v7 added data:route_bulletins and v8 removed it, so a device that
    // skipped v7 ends with the store set it already had.
    const seeded = await seedLegacyDb(6, V6_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v7 DB loses data:route_bulletins and keeps the rest', async () => {
    // SNOW-1062: the route detail panel no longer reads the day's
    // bulletin, and a stale copy of a forecast must not linger on the
    // device. The other stores' rows survive the upgrade.
    const seeded = await seedLegacyDb(7, V7_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).not.toContain('data:route_bulletins');
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v8 DB keeps every store and its rows, and gains the indexed run log', async () => {
    // SNOW-1582: v9 adds log:download_runs and nothing else, so a device on
    // v8 keeps the nine stores it had, rows included.
    const seeded = await seedLegacyDb(8, V8_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
    const db = await window.pwaDb.open();
    const store = db.transaction('log:download_runs', 'readonly').objectStore('log:download_runs');
    expect(Array.from(store.indexNames)).toEqual(['areaId']);
  });

  it('a pre-existing v9 DB keeps its rows and gains the guest\'s saves', async () => {
    const seeded = await seedLegacyDb(9, V9_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });

  it('a pre-existing v10 DB keeps its rows and gains the guest\'s routes', async () => {
    const seeded = await seedLegacyDb(10, V10_STORES);
    expect(seeded).toBe(1);

    const result = await openViaDbJsAndRead();
    expect(result.version).toBe(11);
    expect(result.names).toEqual([...V11_STORES].sort());
    expect(result.row).toEqual({ id: 1, event: 'pre-existing' });
  });
});

// ---------------------------------------------------------------------------
// 5. appendSyncLog / getSyncLog (SNOW-482).
// ---------------------------------------------------------------------------

describe('log:sync helpers', () => {
  it('appendSyncLog trims to the newest 100 rows', async () => {
    for (let i = 1; i <= 105; i++) {
      await window.pwaDb.appendSyncLog({ at: new Date().toISOString(), path: `sync-${i}` });
    }
    const count = await window.pwaDb.count('log:sync');
    const all = await window.pwaDb.getAll('log:sync');
    const paths = all.map((row) => row.path).sort();

    expect(count).toBe(100);
    const expected = Array.from({ length: 100 }, (_, i) => `sync-${i + 6}`).sort();
    expect(paths).toEqual(expected);
  });

  it('getSyncLog reads back rows newest-first, honouring limit', async () => {
    for (let i = 1; i <= 5; i++) {
      await window.pwaDb.appendSyncLog({ at: new Date().toISOString(), path: `sync-${i}` });
    }
    const all = await window.pwaDb.getSyncLog();
    const limited = await window.pwaDb.getSyncLog(2);

    expect(all.map((row) => row.path)).toEqual(['sync-5', 'sync-4', 'sync-3', 'sync-2', 'sync-1']);
    expect(limited.map((row) => row.path)).toEqual(['sync-5', 'sync-4']);
  });
});

// ---------------------------------------------------------------------------
// 6. appendDebugLogBatch / getDebugLog / clearDebugLog (SNOW-812).
// ---------------------------------------------------------------------------

describe('log:debug helpers', () => {
  it('appendDebugLogBatch writes a whole burst in one call', async () => {
    // The batching is the point: the debug trace records bursts (a single
    // offline pan emits a line per tile), and a per-row put + trim would
    // make the instrumentation the slowest thing on the page — which would
    // change the behaviour it exists to observe.
    await window.pwaDb.appendDebugLogBatch([
      { at: 1, src: 'sw', evt: 'classify' },
      { at: 2, src: 'sw', evt: 'pinned.search' },
    ]);

    expect(await window.pwaDb.count('log:debug')).toBe(2);
  });

  it('tolerates an empty batch without opening a transaction', async () => {
    await window.pwaDb.appendDebugLogBatch([]);

    expect(await window.pwaDb.count('log:debug')).toBe(0);
  });

  it('trims to the newest 500 rows', async () => {
    const rows = Array.from({ length: 520 }, (_, i) => ({ at: i, evt: `evt-${i}` }));
    await window.pwaDb.appendDebugLogBatch(rows);

    const all = await window.pwaDb.getAll('log:debug');
    expect(all).toHaveLength(500);
    // The OLDEST twenty are the ones discarded.
    expect(all.map((row) => row.evt)).toContain('evt-20');
    expect(all.map((row) => row.evt)).not.toContain('evt-19');
  });

  it('getDebugLog reads back newest-first, honouring limit', async () => {
    await window.pwaDb.appendDebugLogBatch(
      Array.from({ length: 5 }, (_, i) => ({ at: i, evt: `evt-${i + 1}` })),
    );

    const all = await window.pwaDb.getDebugLog();
    const limited = await window.pwaDb.getDebugLog(2);

    expect(all.map((row) => row.evt)).toEqual(['evt-5', 'evt-4', 'evt-3', 'evt-2', 'evt-1']);
    expect(limited.map((row) => row.evt)).toEqual(['evt-5', 'evt-4']);
  });

  it('clearDebugLog empties the store', async () => {
    await window.pwaDb.appendDebugLogBatch([{ at: 1, evt: 'evt' }]);
    await window.pwaDb.clearDebugLog();

    expect(await window.pwaDb.count('log:debug')).toBe(0);
  });
});

describe('readModifyWrite (SNOW-959)', () => {
  // The unlocked `get` → mutate → `put` pair this replaces lost updates
  // whenever two writers touched the same row, and the rows in question are
  // whole ARRAYS rewritten to change one entry. Three functions write them
  // across two pages a user can have open at once, so "two concurrent
  // stamps, both survive" is the entire contract.
  const KEY = 'basemap.regions';

  /** Append `marker` to the stored array, the way a stamper rewrites it. */
  function appender(marker) {
    return (row) => {
      const value = Array.isArray(row && row.value) ? row.value : [];
      return { key: KEY, value: [...value, marker] };
    };
  }

  it('round-trips a row that does not exist yet', async () => {
    const written = await window.pwaDb.readModifyWrite('meta:app', KEY, appender('a'));

    expect(written).toEqual({ key: KEY, value: ['a'] });
    expect((await window.pwaDb.get('meta:app', KEY)).value).toEqual(['a']);
  });

  it('keeps both writers when two run concurrently', async () => {
    // The regression itself. Fired without awaiting the first, these are
    // the two tabs of the ticket: a `get`/`put` pair leaves whichever
    // lands second writing an array it read BEFORE the first one's change,
    // so one marker disappears. On one transaction each they queue, and
    // the second reads what the first committed.
    await window.pwaDb.put('meta:app', { key: KEY, value: ['seed'] });

    await Promise.all([
      window.pwaDb.readModifyWrite('meta:app', KEY, appender('from-map')),
      window.pwaDb.readModifyWrite('meta:app', KEY, appender('from-offline-page')),
    ]);

    const stored = (await window.pwaDb.get('meta:app', KEY)).value;
    expect(stored).toContain('from-map');
    expect(stored).toContain('from-offline-page');
    expect(stored).toHaveLength(3);
  });

  it('writes nothing when the mutator returns undefined', async () => {
    // The "nothing here matched" case every stamper has, and the reason it
    // is expressed as a return value rather than an early `return` in the
    // caller: the decision is made from the row read INSIDE the
    // transaction, so it cannot be made before opening one.
    await window.pwaDb.put('meta:app', { key: KEY, value: ['untouched'] });

    const result = await window.pwaDb.readModifyWrite('meta:app', KEY, () => undefined);

    expect(result).toEqual({ key: KEY, value: ['untouched'] });
    expect((await window.pwaDb.get('meta:app', KEY)).value).toEqual(['untouched']);
  });

  it('leaves the row alone when the mutator throws', async () => {
    await window.pwaDb.put('meta:app', { key: KEY, value: ['before'] });

    await expect(
      window.pwaDb.readModifyWrite('meta:app', KEY, () => {
        throw new Error('mutator blew up');
      }),
    ).rejects.toThrow();

    expect((await window.pwaDb.get('meta:app', KEY)).value).toEqual(['before']);
  });
});

describe('a connection the browser has dropped', () => {
  /** Close the page's own connection behind db.js's back, as iOS does. */
  const lose = async () => (await window.pwaDb.open()).close();
  const failing = (name) => {
    const req = {};
    queueMicrotask(() => {
      req.error = new DOMException('Connection to Indexed Database server lost', name);
      req.onerror();
    });
    return req;
  };

  it('is made again for a read, a write and a list', async () => {
    await window.pwaDb.put('meta:app', { key: 'a', value: 1 });
    await lose();
    expect((await window.pwaDb.get('meta:app', 'a')).value).toBe(1);
    await lose();
    await window.pwaDb.put('meta:app', { key: 'b', value: 2 });
    await lose();
    expect(await window.pwaDb.getAll('meta:app')).toHaveLength(2);
  });

  it('is made again when the browser says it has closed', async () => {
    const first = await window.pwaDb.open();
    first.onclose();
    expect(await window.pwaDb.open()).not.toBe(first);
  });

  it('that goes part way: a read is done again, a write is not', async () => {
    await window.pwaDb.put('meta:app', { key: 'a', value: 1 });
    const first = await window.pwaDb.open();
    const get = vi.spyOn(IDBObjectStore.prototype, 'get').mockImplementationOnce(() => failing('UnknownError'));
    expect((await window.pwaDb.get('meta:app', 'a')).value).toBe(1);
    expect(await window.pwaDb.open()).not.toBe(first);
    const put = vi.spyOn(IDBObjectStore.prototype, 'put').mockImplementationOnce(() => failing('UnknownError'));
    await expect(window.pwaDb.put('meta:app', { key: 'a', value: 2 })).rejects.toThrow('lost');
    expect(put).toHaveBeenCalledTimes(1);
    get.mockRestore();
    put.mockRestore();
    expect((await window.pwaDb.get('meta:app', 'a')).value).toBe(1);
  });

  it('is not the reason for any other failure', async () => {
    const first = await window.pwaDb.open();
    await expect(window.pwaDb.get('no-such-store', 'a')).rejects.toMatchObject({ name: 'NotFoundError' });
    expect(await window.pwaDb.open()).toBe(first);
  });
});
