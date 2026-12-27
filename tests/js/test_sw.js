/*
 * tests/js/test_sw.js — Vitest unit tests for static/js/sw.js.
 *
 * Two findings from docs/code-reviews/2026-08-03-js-review.md:
 *
 *   C1 — ``_networkFirst`` cached authenticated navigations with nothing
 *        recording who they were rendered for, so an offline navigation
 *        after a sign-out replayed the previous user's page. Covered here
 *        at the strategy level (the ``no-store`` skip, the
 *        ``X-SW-Principal`` stamp, and the principal check on the two
 *        request-matched reads). The browser journey lived in
 *        tests/e2e/test_offline_account_principal.py until SNOW-649
 *        retired it, so this file is the whole of the automated coverage.
 *   D3 — ``_warmCacheWorseReason``'s inline fallback ranked by argument
 *        order rather than by ``basemap_cache_core.js``'s
 *        ``REASON_PRECEDENCE``. The table below runs both implementations
 *        over the same inputs, so a future drift in either fails here.
 *
 * Plus SNOW-613's pinned-bucket memoisation: the enumeration is now cached
 * with an explicit invalidation contract, and the offline lookup searches
 * the buckets in parallel. Both are covered here, including the invariant
 * that matters most — an invalidated list is re-read, because a stale name
 * handed to ``caches.open`` would recreate a bucket the user deleted.
 *
 * Loading strategy
 * ----------------
 * The sandbox, its CacheStorage stub, the response fixtures and the export
 * list live in ``tests/js/helpers/sw_harness.js`` (SNOW-1314), shared with
 * ``tests/js/test_offline_warm_serves.js``; its header explains how sw.js
 * is evaluated. ``importScripts`` is left undefined there, which puts the
 * worker on its inline-fallback path — the condition D3 is about. Passing
 * a ``core`` takes the delegating path instead.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/basemap_cache_core.js';
import '../../static/js/mutation_queue_core.js';
// SNOW-912: the audit core's own subresource extractor, held to the same
// answers as sw.js's — see 'agrees with the audit core' below.
import '../../static/js/offline_audit_core.js';

import {
  DB_NAME,
  ORIGIN,
  basicResponse,
  flush,
  loadSw,
  makeCaches,
  navRequest,
  pageHtml,
  readNetworkMode,
  resetDb,
  resetDbWithoutMetaStore,
  setStoredNetworkMode,
  setStoredPrincipal,
  settleHydration,
  useTimersLeavingIndexedDb,
} from './helpers/sw_harness.js';

const core = self.pwaBasemapCacheCore;
const coreQueue = self.pwaMutationQueueCore;

// ---------------------------------------------------------------------------
// D3 — the inline worseReason fallback must rank like the core module
// ---------------------------------------------------------------------------

describe('_warmCacheWorseReason inline fallback (D3)', () => {
  // Every ordered pair over the three known reasons plus the two
  // not-a-reason inputs worseReason has to tolerate. Includes both
  // argument orders, which is where the old ``a || b || null`` fallback
  // disagreed with the core.
  const REASONS = ['quota', 'network', 'other', null, undefined];
  const PAIRS = REASONS.flatMap((a) => REASONS.map((b) => [a, b]));

  it('agrees with basemap_cache_core.worseReason on every input pair', () => {
    const sw = loadSw();
    const disagreements = PAIRS.filter(
      ([a, b]) => sw._warmCacheWorseReason(a, b) !== core.worseReason(a, b),
    ).map(([a, b]) => `(${String(a)}, ${String(b)})`);
    expect(disagreements).toEqual([]);
  });

  it('keeps quota over network whichever side it arrives on', () => {
    const sw = loadSw();
    expect(sw._warmCacheWorseReason('network', 'quota')).toBe('quota');
    expect(sw._warmCacheWorseReason('quota', 'network')).toBe('quota');
  });

  it('still delegates to the core module when importScripts succeeded', () => {
    const sw = loadSw({ core });
    expect(sw._warmCacheWorseReason('network', 'quota')).toBe('quota');
  });
});

// ---------------------------------------------------------------------------
// C1 — no authenticated page HTML in the shell cache without a principal
// ---------------------------------------------------------------------------

describe('_principalFromHtml (C1)', () => {
  const sw = loadSw();

  it('reads the account uuid out of the pwa-user-id meta tag', () => {
    expect(sw._principalFromHtml(pageHtml('acct-uuid-a', 'x'))).toBe('acct-uuid-a');
  });

  it('reads an empty meta tag as anonymous', () => {
    expect(sw._principalFromHtml(pageHtml('', 'x'))).toBe(sw.PRINCIPAL_ANONYMOUS);
  });

  it('reads a page with no meta tag at all as unknown', () => {
    expect(sw._principalFromHtml('<html><body>admin</body></html>')).toBe(
      sw.PRINCIPAL_UNKNOWN,
    );
  });
});

describe('_isNoStore (C1)', () => {
  const sw = loadSw();

  it('matches a no-store directive among others', () => {
    expect(
      sw._isNoStore(basicResponse('', { headers: { 'Cache-Control': 'private, no-store' } })),
    ).toBe(true);
    expect(
      sw._isNoStore(
        basicResponse('', {
          headers: { 'Cache-Control': 'max-age=0, no-cache, no-store, must-revalidate, private' },
        }),
      ),
    ).toBe(true);
  });

  it('does not match a directive that merely contains the word', () => {
    expect(
      sw._isNoStore(basicResponse('', { headers: { 'Cache-Control': 'no-store-ish' } })),
    ).toBe(false);
    expect(sw._isNoStore(basicResponse('', { headers: { 'Cache-Control': 'no-cache' } }))).toBe(
      false,
    );
    expect(sw._isNoStore(basicResponse(''))).toBe(false);
  });
});

describe('_networkFirst principal partitioning (C1)', () => {
  beforeEach(async () => {
    await resetDb();
  });

  it('does not cache a response declaring Cache-Control: no-store', async () => {
    const caches = makeCaches();
    const online = basicResponse(pageHtml('acct-uuid-a', 'account dashboard'), {
      headers: { 'Cache-Control': 'private, no-store' },
    });
    const sw = loadSw({ caches, fetch: () => Promise.resolve(online) });

    await sw._networkFirst(navRequest('/account/'));
    await flush();

    expect(caches.size('snowdesk-shell-UNSUBSTITUTED')).toBe(0);
  });

  it('caches an ordinary navigation, stamped with the rendering principal', async () => {
    const caches = makeCaches();
    const online = basicResponse(pageHtml('acct-uuid-a', 'account dashboard'));
    const sw = loadSw({ caches, fetch: () => Promise.resolve(online) });

    await sw._networkFirst(navRequest('/account/'));
    await flush();

    const cache = await caches.open('snowdesk-shell-UNSUBSTITUTED');
    const stored = await cache.match(navRequest('/account/'));
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-uuid-a');
  });

  it('refuses a cached page rendered for a different principal', async () => {
    const caches = makeCaches();
    const request = navRequest('/account/');
    let online = basicResponse(pageHtml('acct-uuid-a', 'a@example.com'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });
    caches.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      '/static/offline.html',
      new Response("<h1>This page isn't available offline</h1>"),
    );

    // Signed in as A: the page is fetched, cached, and the page's own
    // reconcile persists A as the principal.
    await sw._networkFirst(request);
    await flush();
    await setStoredPrincipal('acct-uuid-a');

    // Sign out, then go offline. The reconcile has run on the sign-out
    // redirect, so the stored principal is anonymous again.
    await setStoredPrincipal(null);
    online = null;

    const offline = await sw._networkFirst(request);
    const body = await offline.text();
    expect(body).not.toContain('a@example.com');
    expect(body).toContain("This page isn't available offline");
  });

  it('serves a cached page back to the principal it was rendered for', async () => {
    const caches = makeCaches();
    const request = navRequest('/account/');
    let online = basicResponse(pageHtml('acct-uuid-a', 'a@example.com'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });

    await sw._networkFirst(request);
    await flush();
    await setStoredPrincipal('acct-uuid-a');
    online = null;

    const offline = await sw._networkFirst(request);
    expect(await offline.text()).toContain('a@example.com');
    expect(offline.headers.get('X-SW-Cache')).toBe('hit');
  });

  it('serves an anonymous page offline when no principal row exists', async () => {
    // The ordinary public PWA case: nothing has ever written
    // mutations.principal, so the read side falls back to anonymous —
    // which is what a public page stamps.
    const caches = makeCaches();
    const request = navRequest('/map/');
    let online = basicResponse(pageHtml('', 'season scrubber'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });

    await sw._networkFirst(request);
    await flush();
    online = null;

    const offline = await sw._networkFirst(request);
    expect(await offline.text()).toContain('season scrubber');
  });

  it('applies the same check to the ignoreSearch fallback match', async () => {
    // SNOW-347's ``/?d=YYYY-MM-DD`` path: the exact URL was never fetched,
    // so the match comes from the searchless lookup — which must not be a
    // way around the principal check.
    const caches = makeCaches();
    let online = basicResponse(pageHtml('acct-uuid-a', 'a@example.com'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });
    caches.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      '/static/offline.html',
      new Response("<h1>This page isn't available offline</h1>"),
    );

    await sw._networkFirst(navRequest('/account/'));
    await flush();
    await setStoredPrincipal(null);
    online = null;

    const offline = await sw._networkFirst(navRequest('/account/?tab=passkeys'));
    const body = await offline.text();
    expect(body).not.toContain('a@example.com');
    expect(body).toContain("This page isn't available offline");
  });
  it('serves the copy rendered for this account when an older one sits first', async () => {
    // A real Cache keeps insertion order and a re-put moves the key to the
    // end, so the first ignoreSearch match is the OLDEST entry under the
    // path. A /map/?… cached signed out must not hide a fresh /map/.
    const caches = makeCaches();
    let online = basicResponse(pageHtml('', 'signed-out map'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });

    await sw._networkFirst(navRequest('/map/?r=CH-4115'));
    await flush();
    online = basicResponse(pageHtml('acct-uuid-a', 'my map'));
    await sw._networkFirst(navRequest('/map/'));
    await flush();
    await setStoredPrincipal('acct-uuid-a');
    online = null;

    const offline = await sw._networkFirst(navRequest('/map/?d=2026-02-16'));
    expect(await offline.text()).toContain('my map');
    expect(offline.headers.get('X-SW-Cache')).toBe('hit');
  });
});

describe('forget-principal: an account that has left the device (SNOW-1760)', () => {
  /** Post the message forget_account.js sends, and wait for the work. */
  async function forget(sw, principal) {
    let work = Promise.resolve();
    sw.__listeners.message({
      data: { type: 'forget-principal', principal },
      waitUntil: (promise) => { work = promise; },
    });
    await work;
  }

  /** Caches holding one answer for each of A, B and nobody. */
  async function filled() {
    const caches = makeCaches();
    const sw = loadSw({ caches });
    const cache = await caches.open('snowdesk-shell-UNSUBSTITUTED');
    for (const who of ['acct-a', 'acct-b', sw.PRINCIPAL_ANONYMOUS]) {
      await cache.put(new Request(`${ORIGIN}/${who}/`), sw._stampPrincipal(basicResponse('x'), who));
    }
    return { caches, sw };
  }

  it("drops that account's answers and nobody else's", async () => {
    const { caches, sw } = await filled();
    await forget(sw, 'acct-a');
    const cache = await caches.open('snowdesk-shell-UNSUBSTITUTED');
    expect(await cache.match(`${ORIGIN}/acct-a/`)).toBeUndefined();
    expect(caches.size('snowdesk-shell-UNSUBSTITUTED')).toBe(2);
  });

  it('never forgets everyone', async () => {
    const { caches, sw } = await filled();
    await forget(sw, sw.PRINCIPAL_ANONYMOUS);
    await forget(sw, sw.PRINCIPAL_UNKNOWN);
    expect(caches.size('snowdesk-shell-UNSUBSTITUTED')).toBe(3);
  });
});

describe('/offline/ is public but still principal-partitioned (SNOW-930)', () => {
  beforeEach(async () => {
    await resetDb();
  });

  it('refuses a cached copy rendered for another account, like any page', async () => {
    // The review of #909 rejected an exemption here. `base.html` renders
    // `pwa-user-id` on every page, so the cached document carries the
    // principal it was rendered for and page-side code reads it —
    // `mutation_queue.js`'s `_reconcilePrincipal()` would clear the second
    // reader's queued mutations and rewrite `mutations.principal` to the
    // first. Being a public PAGE and being an identity-neutral DOCUMENT
    // are different things, and only the first is true here.
    const caches = makeCaches();
    const request = navRequest('/offline/');
    let online = basicResponse(pageHtml('acct-uuid-a', 'what this device holds'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });
    caches.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      '/static/offline.html',
      new Response("<h1>This page isn't available offline</h1>"),
    );

    await sw._networkFirst(request);
    await flush();
    await setStoredPrincipal(null);
    online = null;

    const body = await (await sw._networkFirst(request)).text();
    expect(body).not.toContain('what this device holds');
    // And the reader is not stranded: static/offline.html carries its own
    // inlined audit and reset for exactly this case.
    expect(body).toContain("This page isn't available offline");
  });

  it('serves it back to the reader it was cached for', async () => {
    const caches = makeCaches();
    const request = navRequest('/offline/');
    let online = basicResponse(pageHtml('', 'what this device holds'));
    const sw = loadSw({
      caches,
      fetch: () => (online ? Promise.resolve(online) : Promise.reject(new TypeError('offline'))),
    });

    await sw._networkFirst(request);
    await flush();
    online = null;

    expect(await (await sw._networkFirst(request)).text()).toContain(
      'what this device holds',
    );
  });

  it('warms the page on activation, beside the map', async () => {
    // The half of SNOW-930 that survives untouched: a page that cannot
    // itself be opened offline is a poor place to explain why nothing else
    // can, and a login-gated page could never have been warmed at all —
    // the warm would fetch a redirect to sign-in.
    const sw = loadSw({ caches: makeCaches(), fetch: () => Promise.reject(new Error()) });

    expect(sw.SHELL_PAGES).toContain(sw.SHELL_PAGE);
    expect(sw.SHELL_PAGES).toContain('/offline/');
  });
});

describe('pinned-bucket enumeration (SNOW-613)', () => {
  const PINNED = 'snowdesk-basemap-pinned-';

  /**
   * A CacheStorage stub pre-populated with `n` pinned buckets plus one
   * unrelated cache, so the prefix filter has something to reject.
   *
   * @param {number} n
   * @returns {object}
   */
  function cachesWithBuckets(n) {
    const stub = makeCaches();
    stub.seed('snowdesk-shell-abc', `${ORIGIN}/`, new Response('shell'));
    for (let i = 0; i < n; i += 1) {
      stub.seed(`${PINNED}region-${i}`, `https://tiles/${i}.png`, new Response('tile'));
    }
    stub.counters.keys = 0;
    return stub;
  }

  it('enumerates once across many lookups', async () => {
    const stub = cachesWithBuckets(3);
    const sw = loadSw({ caches: stub });

    for (let i = 0; i < 10; i += 1) await sw._pinnedCacheNames();

    // The whole point: an offline pan is thousands of tile reads, and each
    // one used to pay a full caches.keys().
    expect(stub.counters.keys).toBe(1);
  });

  it('shares one enumeration between concurrent callers', async () => {
    const stub = cachesWithBuckets(2);
    const sw = loadSw({ caches: stub });

    await Promise.all([
      sw._pinnedCacheNames(),
      sw._pinnedCacheNames(),
      sw._pinnedCacheNames(),
    ]);

    expect(stub.counters.keys).toBe(1);
  });

  it('re-enumerates after an invalidation', async () => {
    const stub = cachesWithBuckets(1);
    const sw = loadSw({ caches: stub });

    expect(await sw._pinnedCacheNames()).toHaveLength(1);
    stub.seed(`${PINNED}region-new`, 'https://tiles/new.png', new Response('tile'));

    // Still the memo — the worker has not been told anything changed.
    expect(await sw._pinnedCacheNames()).toHaveLength(1);

    sw._invalidatePinnedCacheNames();
    expect(await sw._pinnedCacheNames()).toHaveLength(2);
    expect(stub.counters.keys).toBe(2);
  });

  it('drops a bucket the page deleted, so it is never reopened', async () => {
    const stub = cachesWithBuckets(2);
    const sw = loadSw({ caches: stub });
    await sw._pinnedCacheNames();

    await stub.delete(`${PINNED}region-0`);
    sw._invalidatePinnedCacheNames();

    const names = await sw._pinnedCacheNames();
    // Handing a deleted name to caches.open would CREATE it — resurrecting
    // a bucket the user just evicted, and one SNOW-612's reconciliation
    // would then report back to them as an orphaned download.
    expect(names).not.toContain(`${PINNED}region-0`);
    expect(stub.has(`${PINNED}region-0`)).toBe(false);
  });

  it('excludes the legacy shared bucket and any non-pinned cache', async () => {
    const stub = makeCaches();
    stub.seed('snowdesk-shell-abc', `${ORIGIN}/`, new Response('shell'));
    stub.seed('snowdesk-basemap-tiles', 'https://tiles/x.png', new Response('tile'));
    stub.seed(`${PINNED}region-1`, 'https://tiles/1.png', new Response('tile'));
    const sw = loadSw({ caches: stub });

    expect(await sw._pinnedCacheNames()).toEqual([`${PINNED}region-1`]);
  });

  it('does not memoise a result an invalidation raced past', async () => {
    const stub = cachesWithBuckets(1);
    const sw = loadSw({ caches: stub });

    const inFlight = sw._pinnedCacheNames();
    // Landing mid-enumeration: the answer about to resolve predates it, so
    // writing it into the memo would silently undo the invalidation.
    sw._invalidatePinnedCacheNames();
    await inFlight;

    stub.seed(`${PINNED}region-late`, 'https://tiles/late.png', new Response('tile'));
    expect(await sw._pinnedCacheNames()).toHaveLength(2);
  });
});

describe('offline pinned lookup (SNOW-613)', () => {
  const PINNED = 'snowdesk-basemap-pinned-';
  const TILE = 'https://tiles.example/9/1/2.png';

  it('serves a tile held in any bucket, whichever answers first', async () => {
    const stub = makeCaches();
    stub.seed(`${PINNED}region-a`, 'https://tiles.example/other.png', new Response('other'));
    stub.seed(`${PINNED}region-b`, TILE, new Response('the tile'));
    const sw = loadSw({ caches: stub });

    const response = await sw._basemapStaleWhileRevalidate(new Request(TILE));

    expect(await response.text()).toBe('the tile');
  });

  it('serves the same bytes when two overlapping areas both hold it', async () => {
    const stub = makeCaches();
    stub.seed(`${PINNED}region-a`, TILE, new Response('shared tile'));
    stub.seed(`${PINNED}region-b`, TILE, new Response('shared tile'));
    const sw = loadSw({ caches: stub });

    const response = await sw._basemapStaleWhileRevalidate(new Request(TILE));

    // Parallel search means the winner is no longer the first bucket in
    // enumeration order — which is fine precisely because a tile in two
    // areas is identical bytes in either.
    expect(await response.text()).toBe('shared tile');
  });

  it('falls through to the 504 when no bucket holds it and the network is down', async () => {
    const stub = makeCaches();
    stub.seed(`${PINNED}region-a`, 'https://tiles.example/other.png', new Response('other'));
    const sw = loadSw({ caches: stub });

    const response = await sw._basemapStaleWhileRevalidate(new Request(TILE));

    expect(response.status).toBe(504);
    expect(response.headers.get('X-SW-Cache')).toBe('miss');
  });
});

describe('pinned-bucket miss recheck (SNOW-613)', () => {
  const PINNED = 'snowdesk-basemap-pinned-';
  const TILE = 'https://tiles.example/9/1/2.png';

  it('finds a bucket created without an invalidation', async () => {
    const stub = makeCaches();
    const sw = loadSw({ caches: stub });

    // Warm the memo while nothing is pinned.
    await sw._basemapStaleWhileRevalidate(new Request(TILE));

    // A bucket appears with nothing announcing it — what an e2e fixture
    // does, and what any future caller reaching for `caches.open` directly
    // would do. The memo alone would never see it, and the symptom would
    // be a downloaded tile silently failing to serve offline.
    stub.seed(`${PINNED}region-late`, TILE, new Response('late tile'));

    const response = await sw._basemapStaleWhileRevalidate(new Request(TILE));

    expect(await response.text()).toBe('late tile');
  });

  it('shares one enumeration across a run of hits', async () => {
    const stub = makeCaches();
    for (let i = 0; i < 20; i += 1) {
      stub.seed(`${PINNED}region-a`, `${TILE}?i=${i}`, new Response('tile'));
    }
    const sw = loadSw({ caches: stub });
    stub.counters.keys = 0;

    // The hit path is where the memo earns its keep: a device panning
    // offline over ground it has downloaded, thousands of reads deep.
    for (let i = 0; i < 20; i += 1) {
      await sw._basemapStaleWhileRevalidate(new Request(`${TILE}?i=${i}`));
    }

    expect(stub.counters.keys).toBe(1);
  });
});

describe('basemap cache trim batching (SNOW-614)', () => {
  const TILE_ORIGIN = 'https://tiles.example';

  /**
   * A CacheStorage stub that counts `keys()` per cache name, so the number
   * of trim walks can be asserted separately from the number of puts.
   *
   * @returns {object}
   */
  function countingCaches() {
    const stub = makeCaches();
    const openReal = stub.open;
    stub.perCacheKeys = {};
    stub.open = async (name) => {
      const cache = await openReal(name);
      const wrapped = Object.create(cache);
      wrapped.keys = async () => {
        stub.perCacheKeys[name] = (stub.perCacheKeys[name] || 0) + 1;
        return [];
      };
      wrapped.delete = async () => true;
      return wrapped;
    };
    return stub;
  }

  /**
   * Drive `n` successful basemap tile fetches through the revalidate path.
   *
   * @param {object} sw
   * @param {number} n
   * @returns {Promise<void>}
   */
  async function fetchTiles(sw, n) {
    for (let i = 0; i < n; i += 1) {
      await sw._basemapStaleWhileRevalidate(new Request(`${TILE_ORIGIN}/9/1/${i}.png`));
    }
  }

  /**
   * A fetch stub answering every request with a cacheable cross-origin
   * tile — `type: 'cors'` is what the revalidate path requires before it
   * will write.
   *
   * @returns {Function}
   */
  function corsFetch() {
    return async () => {
      const real = new Response('tile');
      return {
        ok: true,
        status: 200,
        type: 'cors',
        headers: real.headers,
        arrayBuffer: () => real.clone().arrayBuffer(),
        clone() {
          return this;
        },
      };
    };
  }

  it('walks the cache once per batch, not once per tile', async () => {
    const stub = countingCaches();
    const sw = loadSw({ caches: stub, fetch: corsFetch() });
    const n = sw.BASEMAP_CACHE_TRIM_INTERVAL;

    await fetchTiles(sw, n);

    // Before SNOW-614 this was one full keys() walk per tile response.
    expect(stub.perCacheKeys['snowdesk-basemap-v1']).toBe(1);
  });

  it('does not walk at all before the batch is full', async () => {
    const stub = countingCaches();
    const sw = loadSw({ caches: stub, fetch: corsFetch() });

    await fetchTiles(sw, sw.BASEMAP_CACHE_TRIM_INTERVAL - 1);

    expect(stub.perCacheKeys['snowdesk-basemap-v1']).toBeUndefined();
  });

  it('keeps walking on every subsequent batch', async () => {
    const stub = countingCaches();
    const sw = loadSw({ caches: stub, fetch: corsFetch() });

    await fetchTiles(sw, sw.BASEMAP_CACHE_TRIM_INTERVAL * 3);

    // Not a one-shot: the cap still holds over a long browsing session.
    expect(stub.perCacheKeys['snowdesk-basemap-v1']).toBe(3);
  });

  it('trims by tiles only, with the documents backstop (SNOW-1060)', async () => {
    // The real core with its trim spied on: the wiring under test is that
    // the passive trim hands over the tile predicate and the backstop, so
    // the style documents are never counted against the tile cap.
    const real = self.pwaBasemapCacheCore;
    const trimCache = vi.fn(async () => {});
    const core = { ...real, trimCache };
    const sw = loadSw({ caches: countingCaches(), fetch: corsFetch(), core });

    await fetchTiles(sw, sw.BASEMAP_CACHE_TRIM_INTERVAL);

    expect(trimCache).toHaveBeenCalledTimes(1);
    const [, max, options] = trimCache.mock.calls[0];
    expect(max).toBe(sw.BASEMAP_CACHE_MAX_ENTRIES);
    expect(options.isEvictable).toBe(real.isTileShapedURL);
    expect(options.maxOther).toBe(sw.BASEMAP_CACHE_MAX_DOCUMENTS);
  });

  it('bounds the overshoot to one batch', () => {
    // The cap is a soft, insertion-order approximation of LRU, so batching
    // costs at most this much headroom between trims — the property that
    // makes the interval safe to choose freely.
    expect(sw614Overshoot()).toBeLessThan(0.1);

    /** @returns {number} Overshoot as a fraction of the entry cap. */
    function sw614Overshoot() {
      const sw = loadSw();
      return sw.BASEMAP_CACHE_TRIM_INTERVAL / sw.BASEMAP_CACHE_MAX_ENTRIES;
    }
  });
});

describe('inline mutation-queue core agrees with the real one (SNOW-617)', () => {
  // The same treatment D3 gave `worseReason` after it drifted: run both
  // implementations over one shared table, so a change to either fails
  // here. sw.js's copy is reached only when the startup `importScripts`
  // failed, which is exactly the path nothing else exercises.
  const NOW = 1_000_000;

  const ROWS = [
    { label: 'never attempted', row: { id: 1, attempts: 0, status: 'queued' } },
    { label: 'no attempts field', row: { id: 2, status: 'queued' } },
    { label: 'mid-backoff', row: { id: 3, attempts: 5, status: 'retry-scheduled' } },
    { label: 'one short of the ceiling', row: { id: 4, attempts: 18, status: 'retry-scheduled' } },
    { label: 'at the ceiling', row: { id: 5, attempts: 19, status: 'retry-scheduled' } },
    { label: 'past the ceiling', row: { id: 6, attempts: 25, status: 'retry-scheduled' } },
  ];
  const OUTCOMES = ['success', 'permanent', 'retry'];

  it('returns identical transitions across every row and outcome', () => {
    const inline = loadSw()._INLINE_MUTATION_QUEUE_CORE;

    for (const { label, row } of ROWS) {
      for (const outcome of OUTCOMES) {
        expect(
          inline.nextRowState(row, outcome, NOW),
          `${label} / ${outcome}`,
        ).toEqual(coreQueue.nextRowState(row, outcome, NOW));
      }
    }
  });

  it('classifies every status identically, with and without done statuses', () => {
    // SNOW-1132: the worker drain replays rows tab-closed, so its copy must
    // honour a row's declared done statuses as the real core does.
    const inline = loadSw()._INLINE_MUTATION_QUEUE_CORE;
    const STATUSES = [200, 204, 302, 400, 404, 408, 409, 410, 429, 500, 503];

    for (const done of [undefined, [], [404], [404, 410]]) {
      for (const status of STATUSES) {
        expect(inline.classifyStatus(status, done), `${status} / ${done}`).toBe(
          coreQueue.classifyStatus(status, done),
        );
      }
    }
    // SNOW-1262: the idempotency middleware's in-flight 409 is a retry.
    for (const error of [null, 'idempotency_in_flight', 'idempotency_key_reused']) {
      expect(inline.classifyStatus(409, [], error), `409 / ${error}`).toBe(
        coreQueue.classifyStatus(409, [], error),
      );
    }
  });

  it('agrees on MAX_ATTEMPTS and the backoff schedule', () => {
    const inline = loadSw()._INLINE_MUTATION_QUEUE_CORE;

    expect(inline.MAX_ATTEMPTS).toBe(coreQueue.MAX_ATTEMPTS);
    for (let attempts = 1; attempts <= 12; attempts += 1) {
      expect(inline.backoffDelayMs(attempts)).toBe(coreQueue.backoffDelayMs(attempts));
    }
  });
});

describe('_warmCache stamps the page HTML it writes (SNOW-624)', () => {
  const PAGE_URL = `${ORIGIN}/ch-4115/martigny-verbier/`;
  const FEED_URL = `${ORIGIN}/api/ratings/`;

  /**
   * A same-origin `Response`-alike with a chosen content type and body.
   *
   * `type: 'basic'` is what `_warmCache` requires of a same-origin
   * response before it will cache anything.
   *
   * @param {string} body
   * @param {string} contentType
   * @returns {object}
   */
  function sameOriginResponse(body, contentType) {
    return basicResponse(body, { headers: { 'Content-Type': contentType } });
  }

  it('stamps a warmed page with the principal its HTML was rendered for', async () => {
    const stub = makeCaches();
    const sw = loadSw({
      caches: stub,
      fetch: async () =>
        sameOriginResponse(
          '<meta name="pwa-user-id" content="acct-77">',
          'text/html; charset=utf-8',
        ),
    });

    await sw._warmCache([PAGE_URL]);

    const cache = await stub.open('snowdesk-shell-UNSUBSTITUTED');
    const hit = await cache.match(PAGE_URL);
    // Unstamped, this entry would sit in the cache and be refused on every
    // offline read — the user seeing offline.html for a page the device
    // demonstrably holds.
    expect(hit).toBeTruthy();
    expect(hit.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-77');
  });

  it('stamps a warmed anonymous page as anonymous, not unknown', async () => {
    const stub = makeCaches();
    const sw = loadSw({
      caches: stub,
      fetch: async () =>
        sameOriginResponse('<meta name="pwa-user-id" content="">', 'text/html'),
    });

    await sw._warmCache([PAGE_URL]);

    const cache = await stub.open('snowdesk-shell-UNSUBSTITUTED');
    const hit = await cache.match(PAGE_URL);
    // PRINCIPAL_UNKNOWN never matches anything, so getting this wrong
    // would make a public page unservable offline.
    expect(hit.headers.get(sw.PRINCIPAL_HEADER)).toBe(sw.PRINCIPAL_ANONYMOUS);
  });

  it('leaves a data response alone', async () => {
    const stub = makeCaches();
    const sw = loadSw({
      caches: stub,
      fetch: async () => sameOriginResponse('{"ok":true}', 'application/json'),
    });

    await sw._warmCache([FEED_URL]);

    const cache = await stub.open('snowdesk-shell-UNSUBSTITUTED');
    const hit = await cache.match(FEED_URL);
    expect(hit).toBeTruthy();
    // Feeds are read back by _staleWhileRevalidate, which checks no
    // principal — stamping them would cost a body buffer for nothing.
    expect(hit.headers.get(sw.PRINCIPAL_HEADER)).toBeNull();
  });

  it('reports the warmed page as a success', async () => {
    const stub = makeCaches();
    const sw = loadSw({
      caches: stub,
      fetch: async () =>
        sameOriginResponse('<meta name="pwa-user-id" content="a">', 'text/html'),
    });

    const result = await sw._warmCache([PAGE_URL]);

    expect(result.ok).toBe(1);
    expect(result.failed).toBe(0);
  });

  it('classifies content types the way the offline read does', () => {
    const sw = loadSw();
    const withType = (t) => ({ headers: new Headers({ 'Content-Type': t }) });

    expect(sw._isHtmlResponse(withType('text/html'))).toBe(true);
    expect(sw._isHtmlResponse(withType('text/html; charset=utf-8'))).toBe(true);
    expect(sw._isHtmlResponse(withType('TEXT/HTML'))).toBe(true);
    expect(sw._isHtmlResponse(withType('application/json'))).toBe(false);
    expect(sw._isHtmlResponse(withType(''))).toBe(false);
    expect(sw._isHtmlResponse({ headers: new Headers() })).toBe(false);
  });
});

describe('_warmCache reports a running byte total (SNOW-632)', () => {
  const ORIGIN_URL = (n) => `${ORIGIN}/api/feed-${n}.json`;

  it('hands onProgress the running bytes as a fourth argument', async () => {
    const stub = makeCaches();
    const sw = loadSw({
      caches: stub,
      // Content-Length is what _warmCacheResponseBytes reads first — the
      // fixture's Response-alike has no `.blob()` for the fallback chain
      // to fall through to.
      fetch: async () =>
        basicResponse('{"a":1}', {
          headers: { 'Content-Type': 'application/json', 'Content-Length': '7' },
        }),
    });
    const calls = [];

    await sw._warmCache([ORIGIN_URL(1), ORIGIN_URL(2)], {
      onProgress: (done, total, settled, bytes) => calls.push({ done, total, bytes }),
    });

    expect(calls.length).toBeGreaterThan(0);
    // Every response wrote the same body, so bytes only ever grows —
    // never resets between reports.
    const last = calls[calls.length - 1];
    expect(last.done).toBe(2);
    expect(last.bytes).toBeGreaterThan(0);
    for (let i = 1; i < calls.length; i += 1) {
      expect(calls[i].bytes).toBeGreaterThanOrEqual(calls[i - 1].bytes);
    }
  });
});

describe('_warmCache names what failed (SNOW-1331)', () => {
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const FEED = `${ORIGIN}/api/ratings/`;
  const TILE = 'https://tiles.example/v1/7/66/45.pbf';
  const ROUTE = `${ORIGIN}/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson`;
  const SHEET = `${ORIGIN}/partials/region-sheet/ch-4115/`;

  /** A same-origin JSON answer, with an optional status and headers. */
  function json(status, headers) {
    return basicResponse('{}', {
      status: status || 200,
      headers: { 'Content-Type': 'application/json', ...(headers || {}) },
    });
  }

  /** A region-sheet fragment, as `region_sheet_partial` answers. */
  function fragment(cacheControl) {
    return basicResponse('<p>sheet</p>', {
      headers: { 'Content-Type': 'text/html', 'Cache-Control': cacheControl },
    });
  }

  /** What the browser hands back for a cross-origin answer with no CORS. */
  function opaque() {
    return { ok: false, status: 0, type: 'opaque', headers: new Headers(), clone: () => opaque() };
  }

  /** A CacheStorage stub whose every `put` throws `err`. */
  function cachesWhosePutThrows(err) {
    const stub = makeCaches();
    const open = stub.open;
    stub.open = async (name) => {
      const cache = await open(name);
      cache.put = async () => {
        throw err;
      };
      return cache;
    };
    return stub;
  }

  /** Run `_warmCache` over `urls` against `fetch`; resolve its summary. */
  async function warm(urls, fetch, caches) {
    const sw = loadSw({ caches: caches || makeCaches(), fetch });
    return sw._warmCache(urls);
  }

  beforeEach(async () => {
    await resetDb();
  });

  it.each([
    ['a malformed url', ['https://['], async () => json(), 'url', null, 'other'],
    [
      'a fetch that throws',
      [FEED],
      async () => {
        throw new TypeError('Failed to fetch');
      },
      'threw',
      null,
      'network',
    ],
    ['a status that is not ok', [FEED], async () => json(429), 'status', 429, 'other'],
    ['an opaque cross-origin answer', [TILE], async () => opaque(), 'type', 0, 'other'],
    ['a region sheet with no day', [SHEET], async () => fragment('private'), 'key', 200, 'other'],
    [
      'a region sheet marked no-store',
      [`${SHEET}?d=2026-01-06`],
      async () => fragment('no-store'),
      'no-store',
      200,
      'other',
    ],
    [
      'a route with nobody signed in',
      [ROUTE],
      async () => json(200, { 'Cache-Control': 'private, no-cache', 'X-Snowdesk-Principal': 'acct-a' }),
      'principal',
      200,
      'other',
    ],
  ])('names %s', async (_label, urls, fetch, detail, status, why) => {
    const result = await warm(urls, fetch);

    expect(result.failed).toBe(1);
    expect(result.failures).toEqual([{ url: urls[0], status, why, detail }]);
  });

  it('names a write that throws, quota included, with the status that came back', async () => {
    const quota = Object.assign(new Error('full'), { name: 'QuotaExceededError' });
    const result = await warm([FEED], async () => json(), cachesWhosePutThrows(quota));

    expect(result.reason).toBe('quota');
    expect(result.failures).toEqual([{ url: FEED, status: 200, why: 'quota', detail: 'write' }]);
  });

  it("records the retry's outcome, which is the failure counted", async () => {
    let calls = 0;
    const result = await warm([FEED], async () => {
      calls += 1;
      if (calls === 1) throw new TypeError('Failed to fetch');
      return json(503);
    });

    expect(calls).toBe(2);
    expect(result.failures).toEqual([{ url: FEED, status: 503, why: 'other', detail: 'status' }]);
  });

  it('reports every failure, uncapped (SNOW-1582)', async () => {
    const urls = Array.from({ length: 8 }, (_, i) => `${ORIGIN}/api/tile-${i}.json`);
    const result = await warm(urls, async () => json(403));

    expect(result.failed).toBe(8);
    expect(result.failures).toHaveLength(8);
    expect(result.failures.every((f) => f.status === 403 && f.detail === 'status')).toBe(true);
  });

  it('reports an empty sample on a clean run', async () => {
    const result = await warm([FEED], async () => json());

    expect(result).toMatchObject({ ok: 1, failed: 0, failures: [] });
  });

  it('posts the sample on warm-cache-done, and an empty one for a refused pinned run', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: async () => json(429) });
    const reply = (data) =>
      new Promise((resolve) => {
        sw.__listeners.message({
          data: { type: 'warm-cache', ...data },
          source: {
            postMessage: (message) => {
              if (message.type === 'warm-cache-done') resolve(message);
            },
          },
        });
      });

    const done = await reply({ urls: [FEED], requestId: 'req-1' });
    expect(done.failures).toEqual([{ url: FEED, status: 429, why: 'other', detail: 'status' }]);

    const refused = await reply({ urls: [FEED], requestId: 'req-2', pinned: true });
    expect(refused).toMatchObject({ failed: 1, failures: [] });
  });

  it('posts every failure on warm-cache-done, not a sample (SNOW-1582)', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: async () => json(404) });
    const urls = Array.from({ length: 12 }, (_, i) => `${ORIGIN}/api/tile-${i}.json`);
    const done = await new Promise((resolve) => {
      sw.__listeners.message({
        data: { type: 'warm-cache', urls, requestId: 'req-all' },
        source: {
          postMessage: (message) => {
            if (message.type === 'warm-cache-done') resolve(message);
          },
        },
      });
    });
    expect(done.failed).toBe(12);
    expect(done.failures).toHaveLength(12);
  });
});

describe('_warmCache cancellation (SNOW-632)', () => {
  const urls = Array.from({ length: 40 }, (_, i) => `${ORIGIN}/api/tile-${i}.json`);

  /**
   * A same-origin JSON response — cheap for `_warmCache` to accept and
   * write, with nothing HTML-specific to trip the principal-stamping path.
   *
   * @returns {object}
   */
  function jsonResponse() {
    return basicResponse('{}', { headers: { 'Content-Type': 'application/json' } });
  }

  it('stops dispatching once shouldCancel answers true, well short of the full list', async () => {
    let fetchCount = 0;
    const sw = loadSw({
      caches: makeCaches(),
      fetch: async () => {
        fetchCount += 1;
        return jsonResponse();
      },
    });
    let cancelled = false;

    const result = await sw._warmCache(urls, {
      shouldCancel: () => cancelled,
      // The first settled URL is the signal the page's Cancel click would
      // send — everything still queued behind it in the pool must never
      // reach a fetch.
      onProgress: () => {
        cancelled = true;
      },
    });

    // WARM_CACHE_CONCURRENCY workers can already be mid-fetch when the
    // first one reports and flips the flag, so a handful more than one is
    // expected — but nowhere near the full 40-URL list.
    expect(fetchCount).toBeGreaterThan(0);
    expect(fetchCount).toBeLessThan(urls.length / 2);
    expect(result.cancelled).toBe(true);
  });

  it('reports cancelled: false on a run that simply finishes', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: async () => jsonResponse() });

    const result = await sw._warmCache(urls, { shouldCancel: () => false });

    expect(result.cancelled).toBe(false);
    expect(result.ok).toBe(urls.length);
  });

  it('never fetches at all when already cancelled before the first URL', async () => {
    let fetchCount = 0;
    const sw = loadSw({
      caches: makeCaches(),
      fetch: async () => {
        fetchCount += 1;
        return jsonResponse();
      },
    });

    const result = await sw._warmCache(urls, { shouldCancel: () => true });

    expect(fetchCount).toBe(0);
    expect(result.ok).toBe(0);
    expect(result.failed).toBe(0);
    expect(result.cancelled).toBe(true);
  });
});

describe('the cancelled-requestId set stays bounded (SNOW-632)', () => {
  it('does not retain an id once its run settles', () => {
    const sw = loadSw();

    sw._markWarmCacheCancelled('req-1');
    expect(sw._warmCacheCancelledIds.has('req-1')).toBe(true);

    // What the 'warm-cache' handler does once _warmCache's promise
    // resolves, on every exit path — including the pinned-without-areaId
    // guard, which never calls _warmCache at all.
    sw._clearWarmCacheCancelled('req-1');

    expect(sw._warmCacheCancelledIds.has('req-1')).toBe(false);
  });

  it('evicts the oldest id rather than growing without limit', () => {
    const sw = loadSw();

    // One more than the cap: a mix of duplicate clicks and cancels for
    // requestIds whose run already settled (and so was never re-cleared)
    // — the failure mode _markWarmCacheCancelled exists to bound.
    for (let i = 0; i < sw.WARM_CACHE_CANCEL_SET_MAX + 1; i += 1) {
      sw._markWarmCacheCancelled(`stray-${i}`);
    }

    expect(sw._warmCacheCancelledIds.size).toBe(sw.WARM_CACHE_CANCEL_SET_MAX);
    // Oldest-first eviction: the very first id inserted is the one that
    // fell off.
    expect(sw._warmCacheCancelledIds.has('stray-0')).toBe(false);
    expect(sw._warmCacheCancelledIds.has(`stray-${sw.WARM_CACHE_CANCEL_SET_MAX}`)).toBe(true);
  });

  it('ignores an undefined or null requestId rather than polluting the set', () => {
    const sw = loadSw();

    sw._markWarmCacheCancelled(undefined);
    sw._markWarmCacheCancelled(null);

    expect(sw._warmCacheCancelledIds.size).toBe(0);
  });

  // The sandbox records the worker's listeners but dispatches nothing on
  // its own, and the 'message' listener is not wired up here. This
  // exercises the extracted handler body directly, proving the field name it
  // reads off the message ('requestId') is the one _markWarmCacheCancelled
  // ends up keyed on — a wrong field name here would leave every unit test
  // above green while cancelling nothing in production.
  it('wires a warm-cache-cancel message through to the cancelled set by requestId', () => {
    const sw = loadSw();

    sw._handleWarmCacheCancelMessage({ type: 'warm-cache-cancel', requestId: 'req-live' });

    expect(sw._warmCacheCancelledIds.has('req-live')).toBe(true);
    expect(sw._warmCacheCancelledIds.has('req-other')).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// SNOW-722 — a restarted worker must still serve a downloaded basemap
// ---------------------------------------------------------------------------

describe('cross-origin routing when the basemap allowlist is empty (SNOW-722)', () => {
  /*
   * Offline on a plane, the basemap rendered blank inside an area the app
   * itself had marked as downloaded. ``_basemapStaleWhileRevalidate`` was
   * never at fault — it already searches BASEMAP_CACHE and every pinned
   * bucket. The request never reached it: ``_classifyCrossOriginGet``
   * answers 'basemap' only for an origin in the in-memory
   * ``_basemapOrigins`` allowlist, that Set does not survive the browser
   * terminating an idle worker, and its recovery read froze an empty
   * result for the worker's lifetime the first time it failed.
   */

  const TILE_ORIGIN = 'https://tiles.example';
  const TILE_URL = `${TILE_ORIGIN}/12/2145/1436.pbf`;
  const PINNED_BUCKET = 'snowdesk-basemap-pinned-area-alps';

  /** A cross-origin tile GET, as the fetch listener receives one. */
  function tileRequest(url) {
    return { url, method: 'GET', mode: 'cors', destination: 'image' };
  }

  /**
   * Dispatch a synthetic ``fetch`` event at the worker's real listener and
   * resolve whatever it responded with (``undefined`` when it declined to
   * respond, which is the browser-handles-it-natively case).
   *
   * @param {object} sw
   * @param {string} url
   * @returns {Promise<object|undefined>}
   */
  async function dispatchFetch(sw, url) {
    let responded;
    sw.__listeners.fetch({
      request: tileRequest(url),
      clientId: '',
      respondWith(promise) {
        responded = promise;
      },
    });
    return responded === undefined ? undefined : responded;
  }

  /** Recreate the DB with ONLY queue:mutations — no meta:app to read. */
  function resetDbWithoutMetaStore() {
    return new Promise((resolve, reject) => {
      const del = indexedDB.deleteDatabase(DB_NAME);
      del.onerror = () => reject(del.error);
      del.onsuccess = () => {
        const req = indexedDB.open(DB_NAME, 1);
        req.onupgradeneeded = () => {
          req.result.createObjectStore('queue:mutations', {
            keyPath: 'id',
            autoIncrement: true,
          });
        };
        req.onerror = () => reject(req.error);
        req.onsuccess = () => {
          req.result.close();
          resolve();
        };
      };
    });
  }

  /** Write the basemap.origins mirror static/js/map.js maintains. */
  function setStoredBasemapOrigins(origins) {
    return new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME);
      req.onerror = () => reject(req.error);
      req.onsuccess = () => {
        const db = req.result;
        const tx = db.transaction('meta:app', 'readwrite');
        tx.objectStore('meta:app').put({ key: 'basemap.origins', value: origins });
        tx.oncomplete = () => {
          db.close();
          resolve();
        };
        tx.onerror = () => {
          db.close();
          reject(tx.error);
        };
      };
    });
  }

  it('rehydrates the allowlist from meta:app and classifies the tile as basemap', async () => {
    await resetDb();
    await setStoredBasemapOrigins([TILE_ORIGIN]);
    // A fresh sandbox is a freshly-restarted worker: _basemapOrigins empty.
    const sw = loadSw();

    expect(await sw._classifyCrossOriginGet(new URL(TILE_URL))).toBe('basemap');
  });

  it('still serves a pinned tile when the meta:app read fails, and retries the read', async () => {
    // No meta:app store at all — the read rejects, so classification can
    // only ever answer 'network' for this tile.
    await resetDbWithoutMetaStore();
    const cachesStub = makeCaches();
    cachesStub.seed(PINNED_BUCKET, TILE_URL, basicResponse('pinned tile bytes'));
    const sw = loadSw({
      caches: cachesStub,
      fetch: () => Promise.reject(new TypeError('Failed to fetch')),
    });

    expect(await sw._classifyCrossOriginGet(new URL(TILE_URL))).toBe('network');

    // 2a: the read-only probe finds it in the pinned bucket regardless.
    const response = await dispatchFetch(sw, TILE_URL);
    expect(await response.text()).toBe('pinned tile bytes');

    // 2b: the failed read was not memoised — once meta:app is readable
    // again the next classification picks the allowlist up.
    await resetDb();
    await setStoredBasemapOrigins([TILE_ORIGIN]);
    expect(await sw._classifyCrossOriginGet(new URL(TILE_URL))).toBe('basemap');
  });

  it('stops retrying a persistently failing read after the attempt cap', async () => {
    // The same catch covers the permanent "worker-created DB has no
    // meta:app store" case, so the retry is bounded: an unbounded one
    // would buy a DB open on every cross-origin request, forever.
    await resetDbWithoutMetaStore();
    const sw = loadSw();

    for (let i = 0; i < sw.BASEMAP_HYDRATION_MAX_ATTEMPTS; i += 1) {
      await sw._hydrateBasemapOrigins();
    }

    // Cap reached: the empty result is now memoised, so a readable DB no
    // longer changes the answer without a register-basemap-origins message.
    await resetDb();
    await setStoredBasemapOrigins([TILE_ORIGIN]);
    expect(await sw._classifyCrossOriginGet(new URL(TILE_URL))).toBe('network');
  });

  it('does not let a superseded attempt spend a freshly-reset retry budget', async () => {
    // A register-basemap-origins message resets both the memo and the retry
    // budget. An attempt that was already in flight when it landed is news
    // about a worker state that no longer applies, so its eventual failure
    // must not be charged against the new budget — otherwise a rapid
    // register/idle-terminate sequence hits the cap an attempt early.
    await resetDbWithoutMetaStore();
    const sw = loadSw();

    const superseded = sw._hydrateBasemapOrigins();
    // An empty list keeps _basemapOrigins empty (so later calls still try to
    // hydrate) while resetting the memo and the failure count, exactly as a
    // live page's registration does.
    sw.__listeners.message({ data: { type: 'register-basemap-origins', origins: [] } });
    await superseded;

    // The full budget must still be there: one short of the cap, the memo is
    // still being dropped, so a DB that becomes readable is picked up.
    for (let i = 0; i < sw.BASEMAP_HYDRATION_MAX_ATTEMPTS - 1; i += 1) {
      await sw._hydrateBasemapOrigins();
    }
    await resetDb();
    await setStoredBasemapOrigins([TILE_ORIGIN]);

    expect(await sw._classifyCrossOriginGet(new URL(TILE_URL))).toBe('basemap');
  });

  it('serves a tile left in BASEMAP_CACHE by an earlier session', async () => {
    // Nothing pinned at all — but the passive cache holds tiles written
    // when the allowlist WAS populated, and they must still read back.
    await resetDbWithoutMetaStore();
    const cachesStub = makeCaches();
    const sw = loadSw({
      caches: cachesStub,
      fetch: () => Promise.reject(new TypeError('Failed to fetch')),
    });
    cachesStub.seed(sw.BASEMAP_CACHE, TILE_URL, basicResponse('passive tile bytes'));

    const response = await dispatchFetch(sw, TILE_URL);

    expect(await response.text()).toBe('passive tile bytes');
  });

  it('never writes on the read-only path', async () => {
    await resetDbWithoutMetaStore();
    const cachesStub = makeCaches();
    cachesStub.seed(PINNED_BUCKET, TILE_URL, basicResponse('pinned tile bytes'));
    const sw = loadSw({
      caches: cachesStub,
      fetch: async () => basicResponse('network bytes'),
    });

    // Both a hit (served from the pinned bucket) and a miss (fetched).
    await dispatchFetch(sw, TILE_URL);
    await dispatchFetch(sw, `${TILE_ORIGIN}/12/9999/9999.pbf`);
    await flush();

    // The allowlist still governs what may be CACHED: an origin that is not
    // on it may read from these buckets but must never populate one.
    expect(cachesStub.size(sw.BASEMAP_CACHE)).toBe(0);
    expect(cachesStub.size(PINNED_BUCKET)).toBe(1);
  });

  it('goes straight to the network, with no pinned walk, when nothing is pinned', async () => {
    // The regression guard for 2a's blast radius: EVERY cross-origin GET
    // now reaches the probe, so what it costs a user with no downloads is
    // the whole question. The bound is asserted here in the same terms the
    // docstring states it, so the two cannot drift apart silently — the
    // first draft of that docstring claimed the guard made the probe free,
    // and nothing here could tell that it doesn't.
    await resetDbWithoutMetaStore();
    const cachesStub = makeCaches();
    const fetched = [];
    const sw = loadSw({
      caches: cachesStub,
      fetch: async (request) => {
        fetched.push(request.url);
        return basicResponse('network bytes');
      },
    });
    const keysBefore = cachesStub.counters.keys;

    await dispatchFetch(sw, 'https://cdn.example/analytics.js');
    await dispatchFetch(sw, 'https://cdn.example/pixel.gif');
    await dispatchFetch(sw, 'https://other.example/thing.json');

    expect(fetched).toEqual([
      'https://cdn.example/analytics.js',
      'https://cdn.example/pixel.gif',
      'https://other.example/thing.json',
    ]);
    // Exactly one BASEMAP_CACHE lookup per request — a keyed match in one
    // bucket, no enumeration. It is deliberately NOT skipped when nothing
    // is pinned: BASEMAP_CACHE is the passive cache ordinary browsing
    // fills, so a user who has panned a basemap but never downloaded an
    // area has tiles there and no pinned buckets at all.
    expect(cachesStub.counters.matchedNames).toEqual([
      sw.BASEMAP_CACHE,
      sw.BASEMAP_CACHE,
      sw.BASEMAP_CACHE,
    ]);
    // And nothing beyond it: no pinned bucket is opened, let alone walked.
    expect(
      cachesStub.counters.openedNames.filter((name) =>
        name.startsWith(sw.BASEMAP_PINNED_CACHE_PREFIX),
      ),
    ).toEqual([]);
    // One enumeration for all three — the memo — and no per-request
    // re-enumeration from the after-miss retry, which is skipped entirely
    // while the bucket list is empty.
    expect(cachesStub.counters.keys - keysBefore).toBe(1);
  });

  it('does walk the pinned buckets once something IS pinned', async () => {
    // The other half of the bound: the short-circuit must be about there
    // being nothing to search, not about skipping the search.
    await resetDbWithoutMetaStore();
    const cachesStub = makeCaches();
    cachesStub.seed(PINNED_BUCKET, TILE_URL, basicResponse('pinned tile bytes'));
    const sw = loadSw({
      caches: cachesStub,
      fetch: async () => basicResponse('network bytes'),
    });

    // A miss, so the walk runs to completion rather than stopping at a hit.
    await dispatchFetch(sw, `${TILE_ORIGIN}/12/9999/9999.pbf`);

    expect(cachesStub.counters.matchedNames).toContain(PINNED_BUCKET);
    expect(cachesStub.counters.matchedNames[0]).toBe(sw.BASEMAP_CACHE);
  });

  // -- SNOW-854: offline mode reaches this branch too ------------------------
  //
  // Found on staging with SNOW-852 already shipped and demonstrably working:
  // the same capture showed a synthesized 504 for an /api/ GET and half a
  // megabyte of swisstopo relief tiles going out beside it. Three of the
  // worker's four network paths consulted the mode; this one, the branch
  // SNOW-722 added, went straight to fetch.
  //
  // The condition is an empty allowlist, which is what the tests above
  // already construct — the whole reason the leak survived the SNOW-852 fix
  // and the offline suite's own camera-move phase is that a REGISTERED
  // basemap origin never comes down here. It takes the guarded strategy
  // instead, and everything anyone looked at was registered.

  it('refuses the network under a forced offline mode, rather than fetching', async () => {
    // No basemap.origins row, so hydration succeeds and finds nothing: the
    // allowlist is empty and every tile classifies as 'network'. Written
    // this way rather than with resetDbWithoutMetaStore() because the mode
    // lives in meta:app too — a DB with no such store would leave the
    // worker in 'auto' and quietly test nothing.
    await resetDb();
    const cachesStub = makeCaches();
    const fetchSpy = vi.fn(async () => basicResponse('network bytes'));
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const response = await dispatchFetch(sw, TILE_URL);

    expect(response.status).toBe(504);
    // The assertion that is actually about the user's bill.
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('still reads the pinned bucket in that mode — the guard is below the probe', async () => {
    // The direction this fix could have been got wrong. Refusing to READ a
    // cache saves nothing and costs the user the map: SNOW-722's whole
    // subject is a device that holds the tiles and cannot classify the
    // origin, and offline mode is when it needs them most.
    await resetDb();
    const cachesStub = makeCaches();
    const fetchSpy = vi.fn(async () => basicResponse('network bytes'));
    cachesStub.seed(PINNED_BUCKET, TILE_URL, basicResponse('pinned tile bytes'));
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const response = await dispatchFetch(sw, TILE_URL);

    expect(await response.text()).toBe('pinned tile bytes');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('blocks it under an auto-latch as well as a forced mode', async () => {
    // The latch means the worker has concluded there is no route at all.
    // Tiles are the highest-volume thing it fetches, so this is the path
    // where an unbounded retry costs the most.
    await resetDb();
    const fetchSpy = vi.fn(async () => basicResponse('network bytes'));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._latchOffline();

    const response = await dispatchFetch(sw, TILE_URL);

    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('goes back to the network as soon as offline mode is switched off', async () => {
    // Reversibility, asserted on this branch too: the guard must be the
    // mode, not a latch of its own.
    await resetDb();
    const fetchSpy = vi.fn(async () => basicResponse('network bytes'));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();
    await dispatchFetch(sw, TILE_URL);

    sw._unlatchOffline();
    const response = await dispatchFetch(sw, TILE_URL);

    expect(await response.text()).toBe('network bytes');
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});

// ---------------------------------------------------------------------------
// SNOW-742 — read-path budgets and the offline latch
// ---------------------------------------------------------------------------
//
// The failure these cover is specifically NOT "the network is down". A refused
// fetch has always worked: it rejects, and every fallback below is a ``catch``
// branch waiting for exactly that. What broke on the Underground is a radio
// that is attached but has no route, where ``fetch`` neither resolves nor
// rejects — it hangs on TCP retries for minutes, the catch never runs, and the
// app sits blank on top of data already on disk.
//
// So every test here models a HANGING fetch (a promise that never settles),
// not a failing one, and drives the clock with fake timers. A stub that
// rejects would pass against the old code and prove nothing.

/**
 * A ``fetch`` stub that models the dead-but-attached radio: it never resolves
 * and never rejects on its own, but it DOES honour an ``AbortSignal``, which
 * is the contract real ``fetch`` has and the entire mechanism under test.
 *
 * A stub that ignored the signal would hang these tests rather than fail them,
 * and a stub that rejected immediately would pass against the unfixed code.
 *
 * @returns {import('vitest').Mock}
 */
function hangingFetch() {
  return vi.fn(
    (_input, init) =>
      new Promise((_resolve, reject) => {
        const signal = init && init.signal;
        if (!signal) return;
        if (signal.aborted) {
          reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
          return;
        }
        signal.addEventListener('abort', () => {
          reject(Object.assign(new Error('Aborted'), { name: 'AbortError' }));
        });
      }),
  );
}

// A navigation reads the principal from IndexedDB before it starts its fetch
// (the saved-copy lookup) and again in its fallback. The fake clock does not
// drive IndexedDB, so these wait on real macrotasks: for the fetch to start
// before a test advances to its budget, and for the fallback to settle after.
async function untilFetched(fetchSpy, calls = 1) {
  for (let i = 0; i < 200 && fetchSpy.mock.calls.length < calls; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
  expect(fetchSpy.mock.calls.length).toBeGreaterThanOrEqual(calls);
}

async function drainMacrotasks(rounds = 50) {
  for (let i = 0; i < rounds; i += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
}

describe('read-path budgets (SNOW-742)', () => {
  beforeEach(() => {
    useTimersLeavingIndexedDb();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('serves the cached shell when a navigation hangs, within the budget', async () => {
    const cachesStub = makeCaches();
    const url = `${ORIGIN}/map/`;
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    // Stamped anonymous: an entry with no ``X-SW-Principal`` is fail-closed by
    // design (C1) and would never be served, which is a different test.
    cachesStub.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      url,
      basicResponse('<html><meta name="pwa-user-id" content=""></html>', {
        headers: { [sw.PRINCIPAL_HEADER]: sw.PRINCIPAL_ANONYMOUS },
      }),
    );

    await settleHydration(sw);

    const pending = sw._networkFirst(new Request(url));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_FETCH_BUDGET_MS + 1);
    const response = await pending;

    // The assertion that fails against the old code: before the budget the
    // promise above simply never settled, so this line hung with the test.
    expect(response.status).toBe(200);
    expect(response.headers.get('X-SW-Cache')).toBe('hit');
  });

  it('returns the synthesized 504 when a basemap tile hangs, within the budget', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });

    await settleHydration(sw);

    const pending = sw._basemapStaleWhileRevalidate(new Request('https://tiles.example/1/2/3.pbf'));
    await vi.advanceTimersByTimeAsync(sw.BASEMAP_FETCH_BUDGET_MS + 1);
    const response = await pending;

    expect(response.status).toBe(504);
    expect(response.headers.get('X-SW-Cache')).toBe('miss');
  });

  // The ordering pair. A cache HIT always resolved, even under the old
  // fetch-first implementation, so "the hit is served" proves nothing on its
  // own — the bug was that a doomed request went out ANYWAY, several hundred
  // of them, each holding a connection slot until the OS gave up. So the
  // assertion that matters is about the call count, not the response.

  it('serves a basemap cache hit with zero network calls when there is no route', async () => {
    const cachesStub = makeCaches();
    const url = 'https://tiles.example/1/2/3.pbf';
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    cachesStub.seed(sw.BASEMAP_CACHE, url, basicResponse('tile'));
    sw._latchOffline();
    fetchSpy.mockClear();

    const response = await sw._basemapStaleWhileRevalidate(new Request(url));

    expect(await response.text()).toBe('tile');
    // Fails against the old implementation, which started its fetch on the
    // function's first line — before the cache was even read.
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('still revalidates a hit in the background when there IS a route', async () => {
    const cachesStub = makeCaches();
    const url = 'https://tiles.example/4/5/6.pbf';
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    cachesStub.seed(sw.BASEMAP_CACHE, url, basicResponse('tile'));

    const response = await sw._basemapStaleWhileRevalidate(new Request(url));

    // Stale-while-revalidate is intact: the hit is answered from disk without
    // waiting (no timer is advanced here), and the refresh still goes out.
    expect(await response.text()).toBe('tile');
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('does not touch the network for a shell asset once latched', async () => {
    const cachesStub = makeCaches();
    const url = `${ORIGIN}/static/css/output.css`;
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    cachesStub.seed('snowdesk-shell-UNSUBSTITUTED', url, basicResponse('body{}'));

    sw._latchOffline();
    const response = await sw._staleWhileRevalidate(new Request(url));

    expect(await response.text()).toBe('body{}');
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe('the launch wait on weak signal', () => {
  // A launch on one bar with no data sat on the logo for 10s: `/` waited the
  // full navigation budget, was redirected to `/map/`, and that navigation
  // waited the full budget again. The launch screen cannot show progress, so
  // the wait itself is what these pin.
  beforeEach(() => {
    useTimersLeavingIndexedDb();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  function seedShell(cachesStub, sw, path = '/map/') {
    cachesStub.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      `${ORIGIN}${path}`,
      basicResponse('<html><meta name="pwa-user-id" content=""></html>', {
        headers: { [sw.PRINCIPAL_HEADER]: sw.PRINCIPAL_ANONYMOUS },
      }),
    );
  }

  it('gives up after the shorter budget when a saved copy exists', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    seedShell(cachesStub, sw);
    await settleHydration(sw);

    let settled = null;
    sw._networkFirst(navRequest('/map/')).then((r) => {
      settled = r;
    });
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    await drainMacrotasks();

    expect(sw.NAVIGATION_SAVED_COPY_BUDGET_MS).toBeLessThan(sw.NAVIGATION_FETCH_BUDGET_MS);
    expect(settled).not.toBeNull();
    expect(settled.headers.get('X-SW-Cache')).toBe('hit');
  });

  it('keeps the full budget when nothing is saved', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    await settleHydration(sw);

    let settled = false;
    sw._networkFirst(navRequest('/map/')).then(
      () => {
        settled = true;
      },
      () => {
        settled = true;
      },
    );
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    await drainMacrotasks();
    expect(settled).toBe(false);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_FETCH_BUDGET_MS);
    await drainMacrotasks();
    expect(settled).toBe(true);
  });

  it('counts the map shell as the saved copy for a launch at /', async () => {
    const cachesStub = makeCaches();
    const sw = loadSw({ caches: cachesStub });
    seedShell(cachesStub, sw);
    await settleHydration(sw);
    const cache = await cachesStub.open('snowdesk-shell-UNSUBSTITUTED');

    expect(await sw._holdsSavedNavigation(navRequest('/'), cache)).toBe(true);
    expect(await sw._holdsSavedNavigation(navRequest('/help/'), cache)).toBe(false);
  });

  it('answers the redirected /map/ from the cache without a second wait', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    seedShell(cachesStub, sw);
    await settleHydration(sw);

    const launch = sw._networkFirst(navRequest('/'));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    const redirect = await launch;
    expect(redirect.status).toBe(302);
    fetchSpy.mockClear();

    // No timer is advanced: the follow-up must not wait on the network.
    const map = await sw._networkFirst(navRequest('/map/'));
    expect(map.headers.get('X-SW-Cache')).toBe('hit');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('still tries the network in the grace for a page with nothing saved', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    seedShell(cachesStub, sw);
    // The precached fallback a normal install holds: it must not count as a
    // saved copy of /help/.
    cachesStub.seed('snowdesk-shell-UNSUBSTITUTED', `${ORIGIN}${sw.OFFLINE_FALLBACK}`, basicResponse('offline'));
    await settleHydration(sw);

    const first = sw._networkFirst(navRequest('/map/'));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    await first;
    fetchSpy.mockClear();

    const help = sw._networkFirst(navRequest('/help/'));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_FETCH_BUDGET_MS + 1);
    await help;
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('tries the network again once the grace has passed', async () => {
    const cachesStub = makeCaches();
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });
    seedShell(cachesStub, sw);
    await settleHydration(sw);

    const first = sw._networkFirst(navRequest('/map/'));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    await first;
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_FAILURE_GRACE_MS);
    fetchSpy.mockClear();

    const second = sw._networkFirst(navRequest('/map/'));
    await untilFetched(fetchSpy);
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_SAVED_COPY_BUDGET_MS + 1);
    await second;
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });
});

describe('the offline latch (SNOW-742)', () => {
  beforeEach(() => {
    useTimersLeavingIndexedDb();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** Drive one hanging basemap read to its budget expiry. */
  async function timeOutOneRead(sw) {
    // Memoised, so this is a settled promise for every read after the first —
    // but the first read must not be raced past its own hydration.
    await settleHydration(sw);
    const pending = sw._basemapStaleWhileRevalidate(
      new Request(`https://tiles.example/${Math.random()}.pbf`),
    );
    await vi.advanceTimersByTimeAsync(sw.BASEMAP_FETCH_BUDGET_MS + 1);
    await pending;
  }

  it('latches after OFFLINE_LATCH_THRESHOLD consecutive timeouts, not before', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: hangingFetch() });

    for (let i = 0; i < sw.OFFLINE_LATCH_THRESHOLD - 1; i++) {
      await timeOutOneRead(sw);
      expect(await sw._shouldUseNetwork()).toBe(true);
    }
    await timeOutOneRead(sw);

    expect(await sw._shouldUseNetwork()).toBe(false);
  });

  it('a success part-way through resets the run, so a slow request never latches alone', async () => {
    const cachesStub = makeCaches();
    let hang = true;
    const hanging = hangingFetch();
    const fetchSpy = vi.fn((input, init) =>
      hang ? hanging(input, init) : Promise.resolve(basicResponse('ok')),
    );
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });

    await timeOutOneRead(sw);
    await timeOutOneRead(sw);
    // One good answer in the middle of the run — the route is alive after all.
    hang = false;
    await sw._boundedFetch(`${ORIGIN}/anything`, 1000);
    hang = true;
    await timeOutOneRead(sw);

    // Three timeouts have now happened in total, but not three in a ROW.
    expect(await sw._shouldUseNetwork()).toBe(true);
  });

  it('makes zero network calls while latched, and 504s a miss immediately', async () => {
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._latchOffline();
    fetchSpy.mockClear();

    // No timer advance: a latched miss must answer now, not after a budget.
    const response = await sw._basemapStaleWhileRevalidate(
      new Request('https://tiles.example/9/9/9.pbf'),
    );

    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('unlatches when the probe finds a route, and probes the no-op endpoint', async () => {
    let answer = false;
    const fetchSpy = vi.fn((input) => {
      const url = typeof input === 'string' ? input : input.url;
      if (url.includes('/livez') && answer) return Promise.resolve(basicResponse('ok'));
      return new Promise(() => {});
    });
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._latchOffline();
    expect(await sw._shouldUseNetwork()).toBe(false);

    answer = true;
    await sw._probeNetwork();

    expect(await sw._shouldUseNetwork()).toBe(true);
    expect(fetchSpy.mock.calls.some(([input]) => String(input).includes(sw.OFFLINE_PROBE_URL))).toBe(
      true,
    );
  });

  it('backs off rather than retrying tightly when the probe finds nothing', async () => {
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._latchOffline();
    fetchSpy.mockClear();

    // Nothing should fire before the first backoff step elapses.
    await vi.advanceTimersByTimeAsync(sw.OFFLINE_PROBE_BACKOFF_MS[0] - 1);
    expect(fetchSpy).not.toHaveBeenCalled();

    await vi.advanceTimersByTimeAsync(2);
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    // That probe hangs and times out, which must reschedule rather than spin.
    await vi.advanceTimersByTimeAsync(sw.OFFLINE_PROBE_BACKOFF_MS[1] + 10);
    expect(fetchSpy.mock.calls.length).toBeLessThanOrEqual(3);
    expect(await sw._shouldUseNetwork()).toBe(false);
  });

  it('honours an explicit latch with no timeouts, and an explicit unlatch', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: hangingFetch() });

    // Pre-arming before a tunnel: no failed request has happened at all.
    sw._latchOffline();
    expect(await sw._shouldUseNetwork()).toBe(false);

    sw._unlatchOffline();
    expect(await sw._shouldUseNetwork()).toBe(true);
  });

  it('leaves _warmCache unbounded — a download is not a read path', async () => {
    const cachesStub = makeCaches();
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    const fetchSpy = vi.fn(() => gate.then(() => basicResponse('tile')));
    const sw = loadSw({ caches: cachesStub, fetch: fetchSpy });

    const run = sw._warmCache([`${ORIGIN}/api/regions.geojson`]);
    // Well past every read budget in the worker. A read would have been
    // aborted by now; a download must still be waiting.
    await vi.advanceTimersByTimeAsync(sw.NAVIGATION_FETCH_BUDGET_MS * 4);
    release();
    const summary = await run;

    expect(summary.ok).toBe(1);
    expect(summary.failed).toBe(0);
  });
});

// ---------------------------------------------------------------------------
// SNOW-748 — the user-forced offline mode
// ---------------------------------------------------------------------------
//
// SNOW-742 had two modes, so a user asking for offline mode was routed into
// ``_latchOffline()`` — which schedules the unlatch probe. Pressed on a live
// connection the probe succeeds, being online is the premise, and the user is
// back in ``'auto'`` within thirty seconds. That was hidden by the control
// living in a banner which only appears once the network is already failing.
// The account menu's "Offline mode" row (SNOW-748) is reachable from every
// page, so the third mode is what makes the control mean what it says.
//
// The distinction these tests pin: ``'offline'`` is probed and comes back on
// its own; ``'offline-forced'`` is not probed at all and is left alone until
// the user changes it.

describe('the user-forced offline mode (SNOW-748)', () => {
  beforeEach(() => {
    useTimersLeavingIndexedDb();
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  /** A fetch that always answers, so any probe that runs would succeed. */
  function answeringFetch() {
    return vi.fn(() => Promise.resolve(basicResponse('ok')));
  }

  it('survives a probe that would succeed, where an auto-latch does not', async () => {
    const forced = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    forced._forceOffline();
    await forced._probeNetwork();

    expect(await forced._shouldUseNetwork()).toBe(false);
    expect(await readNetworkMode(forced)).toBe('offline-forced');

    // The contrast case, on the same premise: an auto-latch is exactly the
    // mode a successful probe is meant to end.
    const latched = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    latched._latchOffline();
    await latched._probeNetwork();

    expect(await latched._shouldUseNetwork()).toBe(true);
  });

  it('schedules no probe at all, so the mode holds past every backoff step', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._forceOffline();
    fetchSpy.mockClear();

    const total = sw.OFFLINE_PROBE_BACKOFF_MS.reduce((a, b) => a + b, 0);
    await vi.advanceTimersByTimeAsync(total * 2);

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(await sw._shouldUseNetwork()).toBe(false);
    expect(await readNetworkMode(sw)).toBe('offline-forced');
  });

  it('cancels a pending probe left over from an auto-latch', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._latchOffline();
    sw._forceOffline();
    fetchSpy.mockClear();

    await vi.advanceTimersByTimeAsync(sw.OFFLINE_PROBE_BACKOFF_MS[0] * 2);

    expect(fetchSpy).not.toHaveBeenCalled();
    expect(await readNetworkMode(sw)).toBe('offline-forced');
  });

  it('is not downgraded to an auto-latch, and stays unprobed when one is attempted', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._forceOffline();
    sw._latchOffline();
    fetchSpy.mockClear();

    // Not just the label: a downgrade would also schedule the probe that ends
    // the mode, so the absence of a fetch is the half that matters.
    await vi.advanceTimersByTimeAsync(sw.OFFLINE_PROBE_BACKOFF_MS[0] * 2);

    expect(await readNetworkMode(sw)).toBe('offline-forced');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('survives in-flight reads timing out after the user forced the mode', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: hangingFetch() });

    // A tile burst already on the wire when the user presses the toggle. Those
    // requests cannot be recalled, so their timeouts arrive under the forced
    // mode — and there are enough of them to reach OFFLINE_LATCH_THRESHOLD,
    // which is the only way ``_latchOffline`` is reached from a mode where
    // reads no longer touch the network.
    const inFlight = [];
    for (let i = 0; i < sw.OFFLINE_LATCH_THRESHOLD; i += 1) {
      inFlight.push(sw._basemapStaleWhileRevalidate(new Request(`https://tiles.example/${i}.pbf`)));
    }
    // Let each read get past its (async) cache lookups and onto the wire
    // before the mode changes — otherwise they answer 504 from the new mode
    // and never time out at all, which would make this assertion vacuous.
    await vi.advanceTimersByTimeAsync(0);
    sw._forceOffline();
    await vi.advanceTimersByTimeAsync(sw.BASEMAP_FETCH_BUDGET_MS + 1);
    await Promise.all(inFlight);

    expect(await readNetworkMode(sw)).toBe('offline-forced');
  });

  it('blocks the network under both offline values, and only those', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    expect(await sw._shouldUseNetwork()).toBe(true);
    sw._latchOffline();
    expect(await sw._shouldUseNetwork()).toBe(false);
    sw._unlatchOffline();
    expect(await sw._shouldUseNetwork()).toBe(true);
    sw._forceOffline();
    expect(await sw._shouldUseNetwork()).toBe(false);
  });

  it('reaches all three modes through the network-mode message', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    const send = (mode) => sw.__listeners.message({ data: { type: 'network-mode', mode } });

    send('offline');
    expect(await readNetworkMode(sw)).toBe('offline');

    send('auto');
    expect(await readNetworkMode(sw)).toBe('auto');

    send('offline-forced');
    expect(await readNetworkMode(sw)).toBe('offline-forced');

    // And back, which is the toggle's other direction.
    send('auto');
    expect(await readNetworkMode(sw)).toBe('auto');
  });
});

// ---------------------------------------------------------------------------
// SNOW-748 — a forced mode stops downloads; a latch still does not
// ---------------------------------------------------------------------------
//
// The distinction the block above pins for READS holds for DOWNLOADS too, in
// the opposite direction. ``_warmCache`` ignores the auto-latch on purpose: a
// latch is the worker's guess that there is no route, and a download the user
// explicitly asked for should still be attempted in case the guess is wrong.
// A forced mode is not a guess — the user has said not to spend this
// connection — so it refuses a new run and cancels one in flight.
//
// The first test in each pair is the fix; the second is the regression guard
// for the shipped latch behaviour (SNOW-568/SNOW-742), which a blanket
// ``!== 'auto'`` here would silently break.

describe('warm-cache under the two offline modes (SNOW-748)', () => {
  const urls = Array.from({ length: 40 }, (_, i) => `${ORIGIN}/api/tile-${i}.json`);

  /** A same-origin JSON response `_warmCache` accepts and writes. */
  function jsonResponse() {
    return basicResponse('{}', { headers: { 'Content-Type': 'application/json' } });
  }

  /**
   * A fetch that answers only once ``release()`` is called, so a run can be
   * held open long enough for a mode change to land mid-flight.
   *
   * @returns {{fetch: Function, release: Function, count: () => number}}
   */
  function gatedFetch() {
    let release;
    const gate = new Promise((resolve) => {
      release = resolve;
    });
    let count = 0;
    return {
      fetch: async () => {
        count += 1;
        await gate;
        return jsonResponse();
      },
      release: () => release(),
      count: () => count,
    };
  }

  /**
   * Dispatch a ``warm-cache`` message at the real listener and return the
   * ``warm-cache-done`` reply it eventually posts back — the same path the
   * page's ``pwaWarmCache()`` takes, so the in-flight bookkeeping under test
   * is the bookkeeping that actually runs.
   *
   * @param {object} sw
   * @param {string} requestId
   * @param {string[]} list
   * @returns {Promise<object>}
   */
  function dispatchWarmCache(sw, requestId, list) {
    return new Promise((resolve) => {
      sw.__listeners.message({
        data: { type: 'warm-cache', urls: list, requestId },
        source: {
          postMessage: (data) => {
            if (data.type === 'warm-cache-done') resolve(data);
          },
        },
      });
    });
  }

  it('refuses a new run outright while the mode is forced', async () => {
    const fetchSpy = vi.fn(async () => jsonResponse());
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._forceOffline();
    const result = await sw._warmCache(urls);

    expect(fetchSpy).not.toHaveBeenCalled();
    // The shape of a cancelled run, not a failed one: nothing was attempted,
    // so nothing can have failed, and basemap_download_runner.js's callers
    // read `cancelled` before they read a short `ok`.
    expect(result).toEqual({
      ok: 0,
      failed: 0,
      reason: 'offline-forced',
      bytes: 0,
      cancelled: true,
      failures: [],
      // SNOW-1473: nothing was fetched from a second source either.
      fellBack: [],
    });
  });

  it('still runs one under an auto-latch — the guess may be wrong', async () => {
    const fetchSpy = vi.fn(async () => jsonResponse());
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    sw._latchOffline();
    const result = await sw._warmCache(urls);

    // Shipped behaviour since SNOW-568: a download is a long operation the
    // user explicitly asked for, on a connection they believe they have.
    expect(result.ok).toBe(urls.length);
    expect(result.cancelled).toBe(false);
    expect(fetchSpy).toHaveBeenCalled();
  });

  it('cancels a run in flight when the user forces the mode', async () => {
    const gate = gatedFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: gate.fetch });

    const done = dispatchWarmCache(sw, 'req-live', urls);
    // Let the run hydrate the mode (SNOW-748 put an IndexedDB read ahead of
    // the pool), open its caches and fill the pool before the toggle lands. A
    // macrotask rather than a few microtasks, because the read is one: with
    // microtasks alone the cancel would land before a single URL was
    // dispatched, and the test would assert nothing about a run in flight.
    await flush();

    sw._forceOffline();
    gate.release();
    const result = await done;

    expect(result.cancelled).toBe(true);
    // The invariant basemap_download_runner.js documents: a cancelled run has
    // no failures, so a `finish` that checks `cancelled` first never writes it
    // up as a partial or failed download.
    expect(result.failed).toBe(0);
    expect(result.ok).toBeLessThan(urls.length);
    // The run really was in flight — otherwise "cancelled a run in flight"
    // would be passing on a run that had not started.
    expect(gate.count()).toBeGreaterThan(0);
    // Only the workers already dispatched when the cancel landed reached the
    // network; the rest of the list never did.
    expect(gate.count()).toBeLessThan(urls.length / 2);
  });

  it('leaves a run in flight alone when the worker merely latches', async () => {
    const gate = gatedFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: gate.fetch });

    const done = dispatchWarmCache(sw, 'req-live', urls);
    // The write is decided after the body is read, so let the microtasks
    // and the pending put settle before asking what landed.
    await new Promise((resolve) => setTimeout(resolve, 0));
    await Promise.resolve();

    sw._latchOffline();
    gate.release();
    const result = await done;

    expect(result.cancelled).toBe(false);
    expect(result.ok).toBe(urls.length);
  });

  it('forgets a settled run, so a later force cancels nothing', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: async () => jsonResponse() });

    const result = await dispatchWarmCache(sw, 'req-done', [`${ORIGIN}/api/one.json`]);
    expect(result.cancelled).toBe(false);
    expect(sw._warmCacheActiveIds.size).toBe(0);

    sw._forceOffline();

    // A finished run's id must not be marked cancelled — nothing would ever
    // clear it again, and the cancelled set is consulted by requestId.
    expect(sw._warmCacheCancelledIds.has('req-done')).toBe(false);
  });

  it('bounds the in-flight set the same way the cancelled set is bounded', () => {
    const sw = loadSw();

    sw._markWarmCacheActive(undefined);
    sw._markWarmCacheActive(null);
    expect(sw._warmCacheActiveIds.size).toBe(0);

    for (let i = 0; i < sw.WARM_CACHE_CANCEL_SET_MAX + 1; i += 1) {
      sw._markWarmCacheActive(`run-${i}`);
    }

    expect(sw._warmCacheActiveIds.size).toBe(sw.WARM_CACHE_CANCEL_SET_MAX);
    expect(sw._warmCacheActiveIds.has('run-0')).toBe(false);

    sw._clearWarmCacheActive(`run-${sw.WARM_CACHE_CANCEL_SET_MAX}`);
    expect(sw._warmCacheActiveIds.has(`run-${sw.WARM_CACHE_CANCEL_SET_MAX}`)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// SNOW-748 — the worker recovers a forced mode after being recycled
// ---------------------------------------------------------------------------
//
// ``_networkMode`` is module scope, so it dies with the worker, and Chrome
// terminates an idle one after about thirty seconds. Until this fix nothing
// restored it but a page's boot re-assert: a worker recycled with no page
// loading came back in ``'auto'``, quietly resumed using the network, and
// fired no event — so the header's offline symbol went on showing an app that
// was in fact back on the wire. It escaped notice for the reason such
// bugs do: polling the worker to check on it is exactly what keeps it alive.
//
// The reads below all start from a FRESH sandbox with a row already on disk —
// a restarted worker, with nothing having pushed it a mode. That is the state
// the bug lived in, and the state every one of these assertions is about.

describe('recovering the network mode after a restart (SNOW-748)', () => {
  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    // The DB is shared by every describe in this file, and a leftover
    // ``network.mode`` row would silently force an unrelated worker offline.
    await resetDb();
  });

  /** A fetch that answers, so an unhydrated worker would visibly use it. */
  function answeringFetch() {
    return vi.fn(async () => basicResponse('tile'));
  }

  /** A client stub of the shape ``self.clients.matchAll`` resolves with. */
  function makeClient() {
    const seen = [];
    return { postMessage: (data) => seen.push(data), seen };
  }

  it('answers a bare mode query with the forced mode, having served nothing', async () => {
    await setStoredNetworkMode('offline-forced');
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    // The exact repro, at the level it happens: a recycled worker, a single
    // ``postMessage({type: 'network-mode'})`` from a page, and NOTHING else —
    // no fetch, no warm-cache, nothing that consults a read path. Hydrating
    // lazily from the read paths left this route answering ``'auto'`` from the
    // startup default, and the answer is acted on rather than ignored:
    // pwa_offline.js takes any ``network-mode`` announcement as authoritative
    // and repainted the user's toggle OFF.
    expect(await readNetworkMode(sw)).toBe('offline-forced');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('starts the read at script evaluation, before any wake reason asks', async () => {
    await setStoredNetworkMode('offline-forced');
    const opened = vi.spyOn(indexedDB, 'open');

    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    // Asserted before a single await: the read is in flight by the time the
    // worker's listeners are registered. A worker wakes for four reasons —
    // fetch, message, push, sync — and hydrating from the read paths alone
    // covered only the first, which is how the message path went on answering
    // from the unhydrated default. ``activate`` would not have covered it
    // either: it fires on install and update, not on an idle restart.
    expect(opened).toHaveBeenCalledTimes(1);

    opened.mockRestore();
    await sw._hydrateNetworkMode();
  });

  it('comes up in the forced mode with nothing having pushed one to it', async () => {
    await setStoredNetworkMode('offline-forced');
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    // The regression guard. No ``network-mode`` message, no ``_forceOffline``
    // call — just the worker and the row the user's choice left behind.
    expect(await sw._shouldUseNetwork()).toBe(false);
    expect(await readNetworkMode(sw)).toBe('offline-forced');
  });

  it('answers a read from cache without a single request going out', async () => {
    await setStoredNetworkMode('offline-forced');
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    const response = await sw._basemapStaleWhileRevalidate(
      new Request('https://tiles.example/7/7/7.pbf'),
    );

    // Against the unfixed worker this fetch succeeds and the tile comes back
    // 200 — the app using the network while the header symbol says it is
    // offline,
    // which is the whole bug rather than a proxy for it.
    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('publishes the recovered mode so an open page resyncs its toggle', async () => {
    await setStoredNetworkMode('offline-forced');
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch(), clients: [client] });

    await sw._hydrateNetworkMode();
    await flush();

    // A page that was open across the restart holds a toggle drawn from the
    // mode it last heard. Recovering the mode silently would leave the two
    // agreeing only by luck.
    expect(client.seen).toContainEqual({ type: 'network-mode', mode: 'offline-forced' });
  });

  it('does NOT restore a persisted auto-latch', async () => {
    await setStoredNetworkMode('offline');
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch(), clients: [client] });

    await sw._hydrateNetworkMode();
    await flush();

    // The decision, pinned. A latch is the worker's own inference from three
    // read-path timeouts, and by the time a recycled worker reads it back the
    // radio it was drawn from may be long since alive; restoring it would
    // strand the user offline on expired evidence, with only a probe on a
    // backoff that reaches five minutes to clear it. Declining costs a
    // re-latch in about nine seconds if the radio really is still dead. A
    // FORCED mode has no evidence to expire — it is the user's standing
    // instruction — which is why the two are treated differently here.
    expect(await sw._shouldUseNetwork()).toBe(true);
    expect(await readNetworkMode(sw)).toBe('auto');
  });

  it('tells an open page it dropped the latch, so the page stops showing Offline mode', async () => {
    await setStoredNetworkMode('offline');
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch(), clients: [client] });

    await sw._hydrateNetworkMode();
    await flush();

    // Hugo, 22 Nov 2026: Offline mode on, header struck through, weather
    // sheets coming from the network. The page had heard the latch; the
    // worker was recycled, declined the latch above and said nothing, so the
    // page's switch stayed on over a worker in 'auto'. The page clears it
    // only on this announcement.
    expect(client.seen).toEqual([{ type: 'network-mode', mode: 'auto' }]);
  });

  it('keeps quiet while installing beside an active worker, and says it on activate', async () => {
    await setStoredNetworkMode('offline');
    const client = makeClient();
    const sw = loadSw({
      caches: makeCaches(),
      fetch: answeringFetch(),
      clients: [client],
      workerState: 'installing',
    });

    await sw._hydrateNetworkMode();
    await flush();

    // A deploy's new worker reads the row at evaluation, while the old one
    // still controls the page and may still be latched for good reason.
    // Announcing 'auto' from here would speak for a worker that controls
    // nothing.
    expect(client.seen).toEqual([]);

    let activation = null;
    sw.__listeners.activate({
      waitUntil(value) {
        activation = value;
      },
    });
    await activation;
    await flush();

    // Once it answers the page, the page has to drop the old worker's latch.
    expect(client.seen).toContainEqual({ type: 'network-mode', mode: 'auto' });
  });

  it('announces nothing when the row cannot be read', async () => {
    await resetDbWithoutMetaStore();
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch(), clients: [client] });

    await sw._hydrateNetworkMode();
    await flush();

    // 'auto' after a failed read is a default, not a finding. Announcing it
    // would switch off a forced mode the worker simply could not see.
    expect(client.seen).toEqual([]);
  });

  it('announces nothing when no mode was ever persisted', async () => {
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch(), clients: [client] });

    await sw._hydrateNetworkMode();
    await flush();

    expect(client.seen).toEqual([]);
  });

  it('stays in auto when no mode has ever been persisted', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    expect(await sw._shouldUseNetwork()).toBe(true);
    expect(await readNetworkMode(sw)).toBe('auto');
  });

  it('stays in auto when the row cannot be read at all', async () => {
    await resetDbWithoutMetaStore();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    // Fail safe, like ``_currentPrincipal``: a DB the worker cannot read must
    // never wedge it offline, because nothing but a page load would free it.
    expect(await sw._shouldUseNetwork()).toBe(true);
    expect(await readNetworkMode(sw)).toBe('auto');
  });

  it('reads the row once, however many requests arrive', async () => {
    await setStoredNetworkMode('offline-forced');
    const opened = vi.spyOn(indexedDB, 'open');
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    // A tile burst on a freshly restarted worker, plus a mode query, which is
    // when this runs. ``_basemapStaleWhileRevalidate`` touches no other
    // IndexedDB row, so every open counted here belongs to the hydration —
    // including the one ``loadSw`` itself starts, since the read now begins at
    // script evaluation rather than on the first read path.
    await Promise.all([
      sw._basemapStaleWhileRevalidate(new Request('https://tiles.example/1.pbf')),
      sw._basemapStaleWhileRevalidate(new Request('https://tiles.example/2.pbf')),
      sw._basemapStaleWhileRevalidate(new Request('https://tiles.example/3.pbf')),
    ]);
    await sw._shouldUseNetwork();
    await readNetworkMode(sw);
    await sw._hydrateNetworkMode();

    expect(opened).toHaveBeenCalledTimes(1);
    opened.mockRestore();
  });

  it('lets a page that names a mode outrank a read already in flight', async () => {
    await setStoredNetworkMode('offline-forced');
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });

    // The user pressing "go back online" while the restarted worker is still
    // reading the row — ``loadSw`` starts that read, and it cannot have
    // finished, because an IndexedDB read takes a macrotask and this line does
    // not yield. The row is only as fresh as its last write, so the message is
    // newer by construction and must win; otherwise the read lands and forces
    // the user offline again for no reason they can see.
    sw.__listeners.message({ data: { type: 'network-mode', mode: 'auto' } });
    await sw._hydrateNetworkMode();

    expect(await readNetworkMode(sw)).toBe('auto');
    expect(await sw._shouldUseNetwork()).toBe(true);
  });
});

// ---------------------------------------------------------------------------
// SNOW-846: the request ledger
// ---------------------------------------------------------------------------

describe('the request ledger (SNOW-846)', () => {
  const TILE = 'https://tiles.example/7/7/7.pbf';
  const PINNED_BUCKET = 'snowdesk-basemap-pinned-region-CH-4115';

  /** A client stub, so the worker's debug flush has somewhere to go. */
  function makeClient() {
    const seen = [];
    return { postMessage: (data) => seen.push(data), seen };
  }

  /** A cross-origin tile request, as the fetch listener hands one on. */
  function tileRequest(url) {
    return { url, method: 'GET', mode: 'cors', destination: 'empty' };
  }

  /**
   * A fetch that answers with a cacheable cross-origin tile — `type: 'cors'`
   * is what the basemap write path requires, and a 200 is what the ledger's
   * `status` should read back.
   */
  function answeringTileFetch() {
    return vi.fn(async () => {
      const real = new Response('tile');
      return {
        ok: true,
        status: 200,
        type: 'cors',
        headers: real.headers,
        arrayBuffer: () => real.clone().arrayBuffer(),
        clone() {
          return this;
        },
      };
    });
  }

  /**
   * A worker with the trace already recording — the same message
   * `static/js/debug_log.js` sends when the panel's Record box is ticked.
   */
  function recordingSw(options) {
    const sw = loadSw(options);
    sw.__listeners.message({ data: { type: 'debug-log-enabled', enabled: true } });
    return sw;
  }

  /**
   * Every `req serve` line the worker has broadcast, oldest first.
   *
   * Async because the flush hands its batch to `clients.matchAll().then()`
   * — the postMessage lands a microtask later, so reading `seen` on the
   * same tick returns nothing.
   */
  async function ledger(sw, client) {
    sw._flushDebugLog();
    await flush();
    return client.seen
      .filter((message) => message && message.type === 'debug-log')
      .flatMap((message) => message.entries)
      .filter((entry) => entry.src === 'req' && entry.evt === 'serve');
  }

  /** Every `sw` line, for the adjacent detail a serve line points at. */
  async function swLines(sw, client, evt) {
    sw._flushDebugLog();
    await flush();
    return client.seen
      .filter((message) => message && message.type === 'debug-log')
      .flatMap((message) => message.entries)
      .filter((entry) => entry.src === 'sw' && entry.evt === evt);
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('names the passive cache when a browsed tile answers', async () => {
    const caches = makeCaches();
    const client = makeClient();
    const sw = recordingSw({ caches, fetch: answeringTileFetch(), clients: [client] });
    caches.seed(sw.BASEMAP_CACHE, TILE, new Response('tile'));

    await sw._basemapStaleWhileRevalidate(tileRequest(TILE));

    // The gap this ticket closes: before it, a tile served from the passive
    // cache and one served from the network produced the same trace, which
    // is to say no trace at all.
    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ strategy: 'basemap', source: 'passive' }),
      }),
    );
  });

  it('names the pinned partition, and which bucket, when a download answers', async () => {
    const caches = makeCaches();
    caches.seed(PINNED_BUCKET, TILE, new Response('tile'));
    const client = makeClient();
    const sw = recordingSw({ caches, fetch: answeringTileFetch(), clients: [client] });

    await sw._basemapStaleWhileRevalidate(tileRequest(TILE));


    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ strategy: 'basemap', source: 'pinned' }),
      }),
    );
    // "Which of my downloads is covering this ground" — the hit line could
    // not answer that before, and it is the first thing you want when two
    // areas overlap.
    expect(await swLines(sw, client, 'pinned.search')).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ result: 'hit', bucket: PINNED_BUCKET }),
      }),
    );
  });

  it('records the network round trip and its status', async () => {
    const client = makeClient();
    const sw = recordingSw({
      caches: makeCaches(),
      fetch: answeringTileFetch(),
      clients: [client],
    });

    await sw._basemapStaleWhileRevalidate(tileRequest(TILE));

    const line = (await ledger(sw, client)).find((entry) => entry.detail.source === 'network');
    expect(line).toBeTruthy();
    expect(line.detail.status).toBe(200);
    // Elapsed ms rides along, so a budget expiry reads differently from a
    // fast refusal even when both end in a 504.
    expect(typeof line.detail.ms).toBe('number');
  });

  it('records the synthesized 504 when every partition missed offline', async () => {
    await setStoredNetworkMode('offline-forced');
    const client = makeClient();
    const sw = recordingSw({
      caches: makeCaches(),
      fetch: answeringTileFetch(),
      clients: [client],
    });

    const response = await sw._basemapStaleWhileRevalidate(tileRequest(TILE));

    expect(response.status).toBe(504);
    // The response the page gets is synthesized, so nothing outside the
    // worker can tell it apart from a real gateway timeout.
    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ source: 'timeout-504', status: 504 }),
      }),
    );
  });

  it('names the shell cache for a static asset served from disk', async () => {
    const caches = makeCaches();
    caches.seed('snowdesk-shell-UNSUBSTITUTED', `${ORIGIN}/static/css/output.css`, new Response('css'));
    const client = makeClient();
    const sw = recordingSw({
      caches,
      fetch: () => Promise.reject(new TypeError('Failed to fetch')),
      clients: [client],
    });

    await sw._staleWhileRevalidate({
      url: `${ORIGIN}/static/css/output.css`,
      method: 'GET',
      mode: 'no-cors',
      destination: 'style',
    });

    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ strategy: 'static', source: 'shell' }),
      }),
    );
  });

  it('tells the offline fallback page apart from the page you asked for', async () => {
    const caches = makeCaches();
    caches.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      '/static/offline.html',
      new Response("<h1>This page isn't available offline</h1>"),
    );
    const client = makeClient();
    const sw = recordingSw({
      caches,
      fetch: () => Promise.reject(new TypeError('offline')),
      clients: [client],
    });

    await sw._networkFirst(navRequest('/map/'));

    // Two different answers to "where did this come from", and the old
    // trace distinguished neither: the page itself from cache, or
    // offline.html standing in for it.
    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ strategy: 'navigate', source: 'offline-html' }),
      }),
    );
  });

  it('records a same-origin API call the worker deliberately never sees', async () => {
    const client = makeClient();
    const sw = recordingSw({
      caches: makeCaches(),
      fetch: answeringTileFetch(),
      clients: [client],
    });
    // SNOW-852: hydrate first. The worker only passes a request through
    // once it KNOWS it is in 'auto', and a freshly-loaded worker knows
    // nothing until this read lands — see the sibling test below, which is
    // about that window specifically.
    await sw._hydrateNetworkMode();

    let responded = false;
    sw.__listeners.fetch({
      request: { url: `${ORIGIN}/api/ratings.json?country=CH`, method: 'GET', mode: 'cors', destination: 'empty' },
      clientId: '',
      respondWith() {
        responded = true;
      },
    });

    // The worker must NOT start intercepting these while it is online —
    // observability is not a good enough reason to put it on the path of
    // every API call, and SNOW-852's fix deliberately kept that true for
    // the common case.
    expect(responded).toBe(false);
    // But "the worker never saw this, it went straight to the network" is
    // itself the answer when a feed comes up empty offline, and the trace
    // said nothing whatsoever about same-origin requests before.
    expect(await ledger(sw, client)).toContainEqual(
      expect.objectContaining({
        detail: expect.objectContaining({ strategy: 'network', source: 'passthrough' }),
      }),
    );
  });

  it('records nothing at all while the trace is off', async () => {
    const caches = makeCaches();
    const client = makeClient();
    // No 'debug-log-enabled' message: the default state for every user.
    const sw = loadSw({ caches, fetch: answeringTileFetch(), clients: [client] });
    caches.seed(sw.BASEMAP_CACHE, TILE, new Response('tile'));

    await sw._basemapStaleWhileRevalidate(tileRequest(TILE));

    expect(await ledger(sw, client)).toEqual([]);
  });
});

describe('offline mode silences the network-only path (SNOW-852)', () => {
  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    // Shared DB — a leftover ``network.mode`` row would force an unrelated
    // worker offline in whichever describe happens to run next.
    await resetDb();
  });

  /** A fetch that answers, so a leak is visible as a call rather than a hang. */
  function answeringFetch() {
    return vi.fn(async () => basicResponse('{}'));
  }

  /** One same-origin API GET, of the shape ``_classifySync`` calls 'network'. */
  function apiRequest() {
    return {
      url: `${ORIGIN}/api/ratings.json?country=CH`,
      method: 'GET',
      mode: 'cors',
      destination: 'empty',
    };
  }

  /**
   * Dispatch one fetch event and return what the worker did with it.
   *
   * @param {object} sw Loaded sandbox.
   * @param {object} request Request stub.
   * @returns {Promise<{responded: boolean, response: Response|null}>}
   */
  async function dispatchFetch(sw, request) {
    let promise = null;
    sw.__listeners.fetch({
      request,
      clientId: '',
      respondWith(value) {
        promise = value;
      },
    });
    if (promise === null) return { responded: false, response: null };
    return { responded: true, response: await promise };
  }

  it('answers an API GET with a 504 instead of letting it out, once forced', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const { responded, response } = await dispatchFetch(sw, apiRequest());

    // The defect was that this request simply left. Now the worker owns it.
    expect(responded).toBe(true);
    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('blocks a mutation POST the same way, so its row stays queued', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const { response } = await dispatchFetch(sw, {
      url: `${ORIGIN}/partials/report/`,
      method: 'POST',
      mode: 'cors',
      destination: 'empty',
    });

    // 5xx specifically: the mutation queue treats it as retryable and leaves
    // the row in place, which is the state the queue is built around. A 4xx
    // would read as a permanent rejection and discard the user's report.
    expect(response.status).toBe(504);
    expect(response.status).toBeGreaterThanOrEqual(500);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('blocks it under an auto-latch too, not only a forced mode', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._latchOffline();

    const { response } = await dispatchFetch(sw, apiRequest());

    // The latch means the worker has concluded there is no route. Sending an
    // API call down it would not reach anyone either way, and would hold a
    // connection slot while it failed.
    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('intercepts before hydration lands, then stops once it says auto', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });

    // The race: a worker Chrome has just restarted holds a DEFAULT mode, not
    // a known one, and a request arriving now must not be waved through on
    // the strength of a value nothing has read yet. This is the window that
    // made a forced mode leak on every worker recycle.
    const during = await dispatchFetch(sw, apiRequest());
    expect(during.responded).toBe(true);

    // Once the read lands on 'auto' the fast path returns, and the worker is
    // off the path of every API call again — which is the cost the original
    // passthrough existed to avoid, and is still avoided.
    await sw._hydrateNetworkMode();
    expect(sw._mayPassThrough()).toBe(true);
    const after = await dispatchFetch(sw, apiRequest());
    expect(after.responded).toBe(false);
  });

  it('recovers a persisted forced mode before answering anything', async () => {
    await setStoredNetworkMode('offline-forced');
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    // The whole point of the hydration flag: a restarted worker must come
    // back into the user's mode rather than into 'auto'.
    expect(sw._mayPassThrough()).toBe(false);
    const { response } = await dispatchFetch(sw, apiRequest());
    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('passes through again as soon as the user switches offline mode off', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    await sw._hydrateNetworkMode();
    sw._forceOffline();
    expect(sw._mayPassThrough()).toBe(false);

    sw._unlatchOffline();

    // Reversibility is the safety-critical half: a user stuck offline is
    // reading cached avalanche ratings with no way to refresh them.
    expect(sw._mayPassThrough()).toBe(true);
    const { responded } = await dispatchFetch(sw, apiRequest());
    expect(responded).toBe(false);
  });

  // -- SNOW-862: the radio, not just the switch --------------------------
  //
  // ``_shouldUseNetwork`` has always been false when the interface is down.
  // ``_mayPassThrough`` was not, so with a dead radio and the switch
  // untouched every read path refused while API GETs, fragments and mutation
  // POSTs went to the browser anyway. Nothing else covered it: the latch is
  // evidence from three read-path TIMEOUTS, and a dead radio rejects rather
  // than hangs, so it never fires.

  /**
   * Run ``fn`` with ``navigator.onLine`` forced to ``value``.
   *
   * jsdom defines ``onLine`` as a prototype getter that always answers true,
   * so it is replaced for the duration rather than assigned — an assignment
   * silently no-ops against an accessor with no setter, and the test would
   * pass for the wrong reason.
   *
   * @param {boolean} value
   * @param {Function} fn
   */
  async function withOnLine(value, fn) {
    const spy = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(value);
    try {
      await fn();
    } finally {
      spy.mockRestore();
    }
  }

  it('does not pass a request through while the interface is down', async () => {
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    // No offline mode at all: the mode is 'auto' and hydrated, which is
    // precisely the state that used to wave this straight past the worker.
    await withOnLine(false, async () => {
      expect(sw._mayPassThrough()).toBe(false);
      const { responded, response } = await dispatchFetch(sw, apiRequest());
      expect(responded).toBe(true);
      expect(response.status).toBe(504);
      expect(fetchSpy).not.toHaveBeenCalled();
    });
  });

  it('blocks a mutation POST on a dead radio, leaving its row queued', async () => {
    // 5xx rather than a rejection changes what the queue SEES, so the shape
    // matters: mutation_queue_core classifies status >= 500 as 'retry', which
    // is the same outcome a network error produced. A 4xx here would discard
    // the user's report the moment they walked into a tunnel.
    const fetchSpy = answeringFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await withOnLine(false, async () => {
      const { response } = await dispatchFetch(sw, {
        url: `${ORIGIN}/partials/report/`,
        method: 'POST',
        mode: 'cors',
        destination: 'empty',
      });
      expect(response.status).toBeGreaterThanOrEqual(500);
      expect(fetchSpy).not.toHaveBeenCalled();
    });
  });

  it('agrees with _shouldUseNetwork about a dead radio', async () => {
    // The invariant the defect broke. These two answer the same question —
    // one synchronously for the respondWith decision, one after hydration —
    // and a state where they disagree is a hole by construction, whatever
    // that state happens to be.
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    await sw._hydrateNetworkMode();

    await withOnLine(false, async () => {
      expect(sw._mayPassThrough()).toBe(false);
      expect(await sw._shouldUseNetwork()).toBe(false);
    });
  });

  it('passes through again the moment the interface comes back', async () => {
    // ``onLine`` is trusted in the negative only. Once it stops saying false
    // the worker must get off the path of every API call — that passthrough
    // is the ordinary case, and paying for interception in it is the cost
    // SNOW-852 went to some trouble to avoid.
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    await sw._hydrateNetworkMode();

    await withOnLine(false, async () => {
      expect(sw._mayPassThrough()).toBe(false);
    });

    expect(sw._mayPassThrough()).toBe(true);
    const { responded } = await dispatchFetch(sw, apiRequest());
    expect(responded).toBe(false);
  });

  it('treats an unreadable mode row as a settled answer, not a permanent unknown', async () => {
    await resetDbWithoutMetaStore();
    const sw = loadSw({ caches: makeCaches(), fetch: answeringFetch() });
    await sw._hydrateNetworkMode();

    // A worker-created DB has no ``meta:app`` store, so the read throws and
    // the worker stays in 'auto' by design. That is an answer. Leaving the
    // hydration flag false would put the worker on the intercepting path for
    // the rest of its life over one DB it could not open.
    expect(sw._mayPassThrough()).toBe(true);
  });
});

describe("_guardedRespond's recovery re-fetch respects offline mode (SNOW-859)", () => {
  /*
   * The last fetch call site in sw.js that did not consult the mode, and the
   * only one that is unreachable today: _guardedRespond re-fetches when a
   * strategy resolves to something that is not a Response, and all three
   * wrapped strategies always resolve to one — the synthesized 504s included.
   *
   * Covered anyway. "It cannot happen" is the reasoning that left SNOW-854's
   * branch unguarded through two tickets, and the failure here is the worse
   * shape: a recovery path spends the network exactly when something else has
   * already broken, so the offline promise goes with it and the blame lands on
   * the regression rather than on the recovery.
   */

  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    await resetDb();
  });

  const ASSET = `${ORIGIN}/static/css/output.css`;

  /** A request of the shape the fetch handler hands the wrapper. */
  function assetRequest() {
    return { url: ASSET, method: 'GET', mode: 'cors', destination: 'style' };
  }

  /** The client stub _postTelemetry broadcasts to via matchAll. */
  function makeClient() {
    const seen = [];
    return { postMessage: (data) => seen.push(data), seen };
  }

  it('answers 504 rather than re-fetching, once offline mode is in force', async () => {
    const fetchSpy = vi.fn(async () => basicResponse('recovered bytes'));
    const client = makeClient();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy, clients: [client] });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    // A strategy that has gone wrong: the one precondition of this branch.
    const response = await sw._guardedRespond(
      Promise.resolve(undefined),
      assetRequest(),
    );

    expect(response.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('still reports the anomaly it was refused permission to recover from', async () => {
    // The ordering that matters inside the branch. Refusing the re-fetch must
    // not also swallow the telemetry: a strategy resolving to a non-Response
    // is a defect worth knowing about whether or not the app is allowed to
    // paper over it, and offline is when it is hardest to notice otherwise.
    const client = makeClient();
    const sw = loadSw({
      caches: makeCaches(),
      fetch: vi.fn(async () => basicResponse('recovered bytes')),
      clients: [client],
    });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    await sw._guardedRespond(Promise.resolve(undefined), assetRequest());
    await flush();

    expect(client.seen).toContainEqual(
      expect.objectContaining({ type: 'pwa-telemetry', event: 'pwa.sw.fetch_undefined' }),
    );
  });

  it('still recovers normally while the worker is online', async () => {
    // The guard is the mode, not a disabling of the recovery. A page whose
    // strategy misfired on a live connection should still get its asset.
    const fetchSpy = vi.fn(async () => basicResponse('recovered bytes'));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy, clients: [makeClient()] });
    await sw._hydrateNetworkMode();

    const response = await sw._guardedRespond(
      Promise.resolve(undefined),
      assetRequest(),
    );

    expect(await response.text()).toBe('recovered bytes');
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('passes a real Response through untouched in either mode', async () => {
    // The wrapper must not start answering 504 for responses that were fine.
    // Offline mode reaches it constantly — every guarded strategy returns its
    // own synthesized 504 through here — and turning those into a second,
    // freshly-minted 504 would lose whichever partition actually answered.
    const sw = loadSw({ caches: makeCaches(), fetch: vi.fn() });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const served = basicResponse('cached bytes');
    const response = await sw._guardedRespond(Promise.resolve(served), assetRequest());

    expect(response).toBe(served);
  });
});

describe('the Background-Sync drain respects offline mode (SNOW-852)', () => {
  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    await resetDb();
  });

  it('replays nothing while a forced mode is in force', async () => {
    const fetchSpy = vi.fn(async () => basicResponse('{}'));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    await sw._selfDrainMutations();

    // This path needs its own guard and could not inherit the fetch
    // handler's: a worker's own fetch() never fires its own fetch event, so
    // the requests it makes never reach the branch SNOW-852 fixed. It is
    // also the harder half to notice — it runs only when Background Sync
    // fires with no window open, so there is no surface left to show the
    // user their connection being spent.
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('deletes a row on a status it declared done (SNOW-1132)', async () => {
    // A forget queued offline and replayed with every tab closed comes
    // through this drain, not the page's; a 404 there must clear the row.
    await new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME);
      req.onerror = () => reject(req.error);
      req.onsuccess = () => {
        const db = req.result;
        const tx = db.transaction('queue:mutations', 'readwrite');
        tx.objectStore('queue:mutations').add({
          method: 'POST',
          url: `${ORIGIN}/downloads/partials/custom-a1/forget/`,
          headers: {},
          body: null,
          idempotency_key: 'k-1132',
          attempts: 0,
          status: 'queued',
          next_attempt_at: 0,
          done_statuses: [404],
        });
        tx.oncomplete = () => {
          db.close();
          resolve();
        };
        tx.onerror = () => reject(tx.error);
      };
    });
    const fetchSpy = vi.fn(async () => new Response('', { status: 404 }));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const left = await new Promise((resolve, reject) => {
      const req = indexedDB.open(DB_NAME);
      req.onerror = () => reject(req.error);
      req.onsuccess = () => {
        const db = req.result;
        const get = db.transaction('queue:mutations').objectStore('queue:mutations').getAll();
        get.onsuccess = () => {
          db.close();
          resolve(get.result);
        };
        get.onerror = () => reject(get.error);
      };
    });
    expect(left).toEqual([]);
  });

  it('still replays when the app is online', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: vi.fn(async () => basicResponse('{}')) });
    await sw._hydrateNetworkMode();

    // The guard must not be a permanent off switch: with no offline mode in
    // force the drain has to reach the rows as it always did. Asserting it
    // gets past the guard at all is the point here — the replay itself is
    // covered by the existing Background-Sync tests above.
    await expect(sw._selfDrainMutations()).resolves.not.toThrow();
  });
});

/**
 * Run one transaction against the test DB and resolve with its result.
 *
 * @param {string} store
 * @param {'readonly'|'readwrite'} mode
 * @param {(store: IDBObjectStore) => IDBRequest} op
 * @returns {Promise<*>}
 */
function idb(store, mode, op) {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME);
    req.onerror = () => reject(req.error);
    req.onsuccess = () => {
      const db = req.result;
      const inner = op(db.transaction(store, mode).objectStore(store));
      inner.onsuccess = () => {
        db.close();
        resolve(inner.result);
      };
      inner.onerror = () => reject(inner.error);
    };
  });
}

/** One queued route-create row, as route_draw.js queues it. */
function routeRow(overrides) {
  return {
    method: 'POST',
    url: `${ORIGIN}/routes/drawn/`,
    headers: {},
    body: '{"points": [[7, 46], [7, 46.001]], "name": "Mont Fort"}',
    idempotency_key: 'k-route',
    kind: 'route-create',
    attempts: 0,
    status: 'queued',
    next_attempt_at: 0,
    principal: 'user-a',
    ...overrides,
  };
}

describe('the Background-Sync drain completes a route drawn offline (SNOW-1262)', () => {
  beforeEach(async () => {
    await resetDb();
    await setStoredPrincipal('user-a');
  });

  afterEach(async () => {
    await resetDb();
  });

  it('acknowledges the key with the route uuid, then deletes the row', async () => {
    await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow()));
    const fetchSpy = vi.fn(async () => new Response('{"uuid": "route-uuid"}', { status: 200 }));
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    expect(fetchSpy.mock.calls[0][1].headers['Idempotency-Key']).toBe('k-route');
    expect(await idb('queue:mutations', 'readonly', (store) => store.getAll())).toEqual([]);
    const ack = await idb('meta:app', 'readonly', (store) => store.get('mutations.ack:k-route'));
    expect(ack.value).toMatchObject({ kind: 'route-create', uuid: 'route-uuid' });
  });

  it("keeps a refusal's status and error on the row", async () => {
    await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow()));
    const fetchSpy = vi.fn(
      async () => new Response('{"error": "route_limit_reached"}', { status: 409 }),
    );
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    const [row] = await idb('queue:mutations', 'readonly', (store) => store.getAll());
    expect(row).toMatchObject({ status: 'failed', last_status: 409, last_error: 'route_limit_reached' });
  });

  it("retries the middleware's in-flight 409 rather than failing the row", async () => {
    await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow()));
    const sw = loadSw({
      caches: makeCaches(),
      fetch: vi.fn(async () => new Response('{"error": "idempotency_in_flight"}', { status: 409 })),
    });
    await sw._hydrateNetworkMode();

    await expect(sw._selfDrainMutations()).rejects.toThrow('mutation_queue_retry_pending');

    const [row] = await idb('queue:mutations', 'readonly', (store) => store.getAll());
    expect(row.status).toBe('retry-scheduled');
  });

  it.each([
    ['a refusal', 400],
    ['a retry', 503],
  ])('never re-creates a row a page drain landed while it waited (%s)', async (_label, status) => {
    const id = await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow()));
    // The page wins the race: it acknowledges and deletes the row while the
    // worker is still waiting on its own answer.
    const fetchSpy = vi.fn(async () => {
      await idb('meta:app', 'readwrite', (store) =>
        store.put({ key: 'mutations.ack:k-route', value: { kind: 'route-create', uuid: 'u', at: 1 } }),
      );
      await idb('queue:mutations', 'readwrite', (store) => store.delete(id));
      return new Response('{"error": "x"}', { status });
    });
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    expect(await idb('queue:mutations', 'readonly', (store) => store.getAll())).toEqual([]);
  });

  it('never re-creates a row deleted with no acknowledgement either', async () => {
    const id = await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow({ kind: null })));
    const fetchSpy = vi.fn(async () => {
      await idb('queue:mutations', 'readwrite', (store) => store.delete(id));
      return new Response('', { status: 503 });
    });
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    expect(await idb('queue:mutations', 'readonly', (store) => store.getAll())).toEqual([]);
  });

  it('leaves a notice when its guard discards a route of another account', async () => {
    await idb('queue:mutations', 'readwrite', (store) => store.add(routeRow({ principal: 'user-b' })));
    const fetchSpy = vi.fn();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    await sw._hydrateNetworkMode();

    await sw._selfDrainMutations();

    expect(fetchSpy).not.toHaveBeenCalled();
    const notice = await idb('meta:app', 'readonly', (store) => store.get('mutations.discard-notice'));
    expect(notice.value.kinds).toEqual(['route-create']);
  });

  it('agrees with the real core on the acknowledgement and the failure detail', () => {
    const inline = loadSw()._INLINE_MUTATION_QUEUE_CORE;
    const row = routeRow();

    expect(inline.ackRecord(row, { uuid: 'u' }, 5)).toEqual(coreQueue.ackRecord(row, { uuid: 'u' }, 5));
    expect(inline.ackRecord({ idempotency_key: 'k' }, null, 5)).toEqual(
      coreQueue.ackRecord({ idempotency_key: 'k' }, null, 5),
    );
    for (const [status, body] of [[400, { error: 'x'.repeat(300) }], [404, null], [null, null]]) {
      expect(inline.failureDetail(status, body)).toEqual(coreQueue.failureDetail(status, body));
    }
    expect(inline.ACK_KEY_PREFIX).toBe(coreQueue.ACK_KEY_PREFIX);
    expect(inline.DISCARD_NOTICE_KEY).toBe(coreQueue.DISCARD_NOTICE_KEY);
    const detail = { status: 409, error: 'route_limit_reached' };
    for (const outcome of ['permanent', 'retry']) {
      expect(inline.nextRowState(row, outcome, 5, detail)).toEqual(
        coreQueue.nextRowState(row, outcome, 5, detail),
      );
    }
  });
});

// ---------------------------------------------------------------------------
// SNOW-874 — the push handler's notification options
// ---------------------------------------------------------------------------

describe('push handler', () => {
  /**
   * Fire the real ``push`` listener and resolve whatever it holds the event
   * open for, so an assertion runs after ``showNotification`` was called.
   *
   * @param {object} sw The loaded worker.
   * @param {object} payload The JSON body the push service delivered.
   */
  async function dispatchPush(sw, payload) {
    let held;
    sw.__listeners.push({
      data: { json: () => payload, text: () => JSON.stringify(payload) },
      waitUntil: (promise) => {
        held = promise;
      },
    });
    await held;
  }

  it('asks for a re-alert so a replacement is not silent', async () => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, { title: 'Snowdesk', body: 'Fresh bulletin', url: '/x/' });

    // The tag and renotify are a pair, and the pair is the point: the tag
    // collapses repeat pushes onto one entry, and without renotify the
    // browser swaps that entry in without alerting. On /_push-demo/ that
    // makes the second and every later test send look like a dead pipeline
    // — which is exactly how an hour went on 2026-09-08.
    expect(shown).toHaveBeenCalledWith(
      'Snowdesk',
      expect.objectContaining({ tag: 'snowdesk-push', renotify: true }),
    );
  });

  it('badges with the alpha silhouette, not the tile', async () => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, { title: 'Snowdesk', body: 'b', url: '/' });

    // Android throws away the badge's colours and keeps its alpha, so
    // handing it icon-192 — opaque across its whole rounded rect — put a
    // solid white square in the status bar. The distinction is invisible
    // in every other surface, which is why it needs asserting here rather
    // than left to whoever next reads the handler.
    // tests/public/test_pwa_icons.py asserts the file itself has an alpha
    // channel and is a genuine silhouette; this pins the reference to it.
    const [, options] = shown.mock.calls[0];
    expect(options.badge).toBe('/static/icons/pwa/badge-96.png');
    expect(options.icon).toBe('/static/icons/pwa/icon-192.png');
  });

  // SNOW-1576 — the icon is the alert's highest level in its EAWS colour.
  it.each([1, 2, 3, 4, 5])('shows the level %i alert icon', async (level) => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, { title: 'Snowdesk', body: 'b', url: '/today/', level });

    const [, options] = shown.mock.calls[0];
    expect(options.icon).toBe(`/static/icons/pwa/alert-level-${level}.png`);
    // The status-bar badge is the silhouette whatever the level.
    expect(options.badge).toBe('/static/icons/pwa/badge-96.png');
  });

  it('falls back to the app icon for a missing, zero or invalid level', () => {
    const sw = loadSw();

    for (const level of [undefined, null, 0, 6, -1, 2.5, '3', 'high', NaN, {}]) {
      expect(sw._pushIcon(level)).toBe('/static/icons/pwa/icon-192.png');
    }
  });

  it('carries the payload through to the notification', async () => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, { title: 'Verbier', body: 'Level 3', url: '/ch-4115/' });

    const [title, options] = shown.mock.calls[0];
    expect(title).toBe('Verbier');
    expect(options.body).toBe('Level 3');
    // notificationclick reads the URL back off data, so a drop here would
    // send every tap to the map root instead of the bulletin.
    expect(options.data).toEqual({ url: '/ch-4115/' });
  });

  // SNOW-1550 — the release time in the phone's own zone.
  it("writes the release time in the reader's own zone", () => {
    const sw = loadSw();
    const payload = {
      body: 'Verbier · SLF, 17:00',
      body_lead: 'Verbier · SLF',
      issued_at: '2026-01-16T16:00:00+00:00',
    };

    // 17:00 in Zurich is 16:00 in London in January.
    expect(sw._pushBody(payload, 'Europe/London')).toMatch(/^Verbier · SLF, 16[:.]00$/);
    expect(sw._pushBody(payload, 'Europe/Zurich')).toMatch(/^Verbier · SLF, 17[:.]00$/);
  });

  // SNOW-1622 — the body template's {time} slot, in the phone's zone.
  it("fills the body template's time slot in the reader's zone", () => {
    const sw = loadSw();
    const payload = {
      body: 'Verbier. Released 17:00.',
      body_template: 'Verbier. Released {time}.',
      issued_at: '2026-01-16T16:00:00+00:00',
    };

    expect(sw._pushBody(payload, 'Europe/London')).toMatch(/^Verbier\. Released 16[:.]00\.$/);
    expect(sw._pushBody(payload, 'Europe/Zurich')).toMatch(/^Verbier\. Released 17[:.]00\.$/);
    expect(sw._pushBody({ ...payload, issued_at: 'not a time' })).toBe('Verbier. Released 17:00.');
  });

  it('tags the notification with the push topic so countries sit side by side', async () => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, { title: 'France', body: 'b', url: '/today/', tag: 'alert-fr-20260117' });

    expect(shown).toHaveBeenCalledWith(
      'France',
      expect.objectContaining({ tag: 'alert-fr-20260117', renotify: true }),
    );
  });

  it("keeps the server's body when the push names no time or a bad one", () => {
    const sw = loadSw();

    expect(sw._pushBody({ body: 'Verbier · SLF and ALBINA' })).toBe('Verbier · SLF and ALBINA');
    expect(sw._pushBody({ body: 'B', body_lead: 'L' })).toBe('B');
    expect(sw._pushBody({ body: 'B', body_lead: 'L', issued_at: 'not a time' })).toBe('B');
    expect(sw._pushBody({})).toBe('');
  });

  it('shows the rewritten body on the notification', async () => {
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown });

    await dispatchPush(sw, {
      title: "Friday's avalanche bulletin",
      body: 'Verbier · SLF, 17:00',
      body_lead: 'Verbier · SLF',
      issued_at: '2026-01-16T16:00:00+00:00',
      url: '/today/',
    });

    const [title, options] = shown.mock.calls[0];
    expect(title).toBe("Friday's avalanche bulletin");
    expect(options.body).toMatch(/^Verbier · SLF, \d\d[:.]\d\d$/);
  });

  // SNOW-1494 — the delivery receipt.
  it('posts the receipt back with keepalive and no cookies', async () => {
    const fetchStub = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown, fetch: fetchStub });

    await dispatchPush(sw, { title: 'T', body: 'b', url: '/', receipt: 'tok.en' });

    expect(shown).toHaveBeenCalledOnce();
    expect(fetchStub).toHaveBeenCalledOnce();
    const [url, init] = fetchStub.mock.calls[0];
    expect(url).toBe('/account/push/receipt/');
    expect(init.method).toBe('POST');
    expect(init.keepalive).toBe(true);
    expect(init.credentials).toBe('omit');
    expect(JSON.parse(init.body)).toEqual({ receipt: 'tok.en' });
  });

  it('still shows the notification when the receipt cannot be posted', async () => {
    const fetchStub = vi.fn(() => Promise.reject(new TypeError('Failed to fetch')));
    const shown = vi.fn(() => Promise.resolve());
    const sw = loadSw({ showNotification: shown, fetch: fetchStub });

    // The held promise resolves: a lost receipt never fails the push event.
    await dispatchPush(sw, { title: 'T', body: 'b', url: '/', receipt: 'tok.en' });

    expect(fetchStub).toHaveBeenCalledOnce();
    expect(shown).toHaveBeenCalledOnce();
  });

  it('posts nothing for a push without a receipt', async () => {
    const fetchStub = vi.fn(() => Promise.resolve(new Response(null, { status: 204 })));
    const sw = loadSw({ fetch: fetchStub });

    await dispatchPush(sw, { title: 'T', body: 'b', url: '/' });

    expect(fetchStub).not.toHaveBeenCalled();
  });
});

describe('an unpopulated region tier is never written to the shell cache (SNOW-902)', () => {
  it('skips the put when the FeatureCollection is empty', async () => {
    // An empty answer from these paths means this deployment has no geometry
    // for that country YET. The server refuses to give it a stale window or a
    // day-long memo, but neither reaches here: this strategy serves the cached
    // entry first and stores every ok response whatever its headers say, so an
    // empty one, once written, was replayed on every load.
    const cachesStub = makeCaches();
    const url = `${ORIGIN}/api/regions.geojson?country=it`;
    const empty = JSON.stringify({ type: 'FeatureCollection', features: [] });
    const sw = loadSw({
      caches: cachesStub,
      fetch: () => Promise.resolve(basicResponse(empty)),
    });

    const response = await sw._staleWhileRevalidate(new Request(url));
    // The write is decided after the body is read, so let the microtasks
    // and the pending put settle before asking what landed.
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(JSON.parse(await response.text()).features).toEqual([]);
    expect(cachesStub.size('snowdesk-shell-UNSUBSTITUTED')).toBe(0);
  });

  it('still writes the same path once it has geometry', async () => {
    const cachesStub = makeCaches();
    const url = `${ORIGIN}/api/regions.geojson?country=it`;
    const populated = JSON.stringify({
      type: 'FeatureCollection',
      features: [{ type: 'Feature', properties: { id: 'IT-21' }, geometry: null }],
    });
    const sw = loadSw({
      caches: cachesStub,
      fetch: () => Promise.resolve(basicResponse(populated)),
    });

    await sw._staleWhileRevalidate(new Request(url));
    // The write is decided after the body is read, so let the microtasks
    // and the pending put settle before asking what landed.
    await new Promise((resolve) => setTimeout(resolve, 0));

    expect(cachesStub.size('snowdesk-shell-UNSUBSTITUTED')).toBe(1);
  });
});

describe('re-warming the shell after an activation (SNOW-912)', () => {
  // `activate` deletes every shell cache that is not the version now live,
  // and until this ticket nothing put the map page back. Between a deploy
  // activating and the user's next connected visit to `/`, the app could
  // not open offline at all — silently, on every deploy. These tests are
  // about the two halves of the repair: what a page needs in order to be
  // more than a blank frame, and the activation-time call that fetches it.
  const SHELL_CACHE = 'snowdesk-shell-UNSUBSTITUTED';
  const MAP_URL = `${ORIGIN}/map/`;
  const SCRIPT_URL = `${ORIGIN}/static/js/map.abc123.js`;
  const STYLE_URL = `${ORIGIN}/static/css/output.def456.css`;
  const PAGE_DAY = '2026-09-11';
  const MAP_HTML = [
    '<meta name="pwa-user-id" content="acct-9">',
    `<link rel="stylesheet" href="${STYLE_URL}">`,
    '<script src="/static/js/map.abc123.js"></script>',
    '<script src="https://cdn.example/vendor.js"></script>',
    '<link rel="icon" href="/static/img/icon.png">',
    // SNOW-912: the day this page will open on, whatever the date is when
    // somebody does. Its boot puts this in the ratings URL.
    `<div id="season-scrubber" data-today="${PAGE_DAY}"></div>`,
  ].join('\n');
  const DATED_RATINGS = `${ORIGIN}/api/ratings/?d=${PAGE_DAY}&country=ch`;
  const SEASON_RATINGS = `${ORIGIN}/api/ratings/?country=ch`;
  const REGIONS = `${ORIGIN}/api/regions.geojson?country=ch`;
  // SNOW-1529: the sub-levels' twins of the two ratings feeds.
  const DATED_SUBDIVISIONS = `${ORIGIN}/api/rating-subdivisions/?d=${PAGE_DAY}&country=ch`;
  const SEASON_SUBDIVISIONS = `${ORIGIN}/api/rating-subdivisions/?country=ch`;

  /** A same-origin response of a chosen type, which `_warmCache` requires. */
  function typed(body, contentType) {
    return basicResponse(body, { headers: { 'Content-Type': contentType } });
  }

  /** A fetch stub answering the map page with HTML and everything else with bytes. */
  function shellFetch(seen) {
    return async (request) => {
      const url = typeof request === 'string' ? request : request.url;
      if (seen) seen.push(url);
      if (url === MAP_URL) return typed(MAP_HTML, 'text/html; charset=utf-8');
      // SNOW-1704: a dated ratings feed holds its day, or it is not stored.
      const day = /\/api\/ratings\/\?d=(\d{4}-\d{2}-\d{2})/.exec(url);
      if (day) return typed(JSON.stringify({ [day[1]]: { 'CH-1111': 2 } }), 'application/json');
      if (url.indexOf('/api/') >= 0) return typed('{"ok":true}', 'application/json');
      return typed('asset bytes', 'text/javascript');
    };
  }

  it('names the same-origin scripts and styles the page asks for', () => {
    const sw = loadSw();

    expect(sw._shellSubresources(MAP_HTML)).toEqual([STYLE_URL, SCRIPT_URL]);
  });

  it('drops the cross-origin ones rather than fetching somebody else’s cache policy', () => {
    const sw = loadSw();

    expect(sw._shellSubresources(MAP_HTML)).not.toContain('https://cdn.example/vendor.js');
  });

  it('reads the same page the same way twice', () => {
    // The shared /g literal carries `lastIndex` between calls, so a reused
    // regex would start the second page halfway down its own HTML — and
    // the second page is every activation after the first in a worker's life.
    const sw = loadSw();

    expect(sw._shellSubresources(MAP_HTML)).toEqual(sw._shellSubresources(MAP_HTML));
  });

  it('caps what one page can send the worker after', () => {
    const sw = loadSw();
    const many = Array.from(
      { length: sw.SHELL_SUBRESOURCE_LIMIT + 40 },
      (_unused, i) => `<script src="/static/js/mod-${i}.js"></script>`,
    ).join('\n');

    expect(sw._shellSubresources(many)).toHaveLength(sw.SHELL_SUBRESOURCE_LIMIT);
  });

  it('keeps the worker scripts a page names in data-*-url attributes', async () => {
    // Hugo, 2 Dec 2026: after a deploy, contour_worker.<hash>.js was not in
    // the shell, so Offline mode answered every attempt to start it with a
    // 504. The map names its workers in data attributes, not src/href.
    const sw = loadSw();
    const html =
      '<div id="map" data-contour-worker-url="/static/js/contour_worker.f2.js"' +
      ' data-vector-tile-kit-url="/static/js/vector_tile_kit.min.js"' +
      ' data-osm-style-url="https://tiles.example/styles/liberty"' +
      ' data-dem-tile-url="https://tiles.example/{z}/{x}/{y}.webp"></div>';
    expect(sw._shellSubresources(html)).toEqual([
      `${ORIGIN}/static/js/contour_worker.f2.js`,
      `${ORIGIN}/static/js/vector_tile_kit.min.js`,
    ]);
  });

  it('agrees with the audit core about what a page needs', async () => {
    // Two implementations on purpose: the worker is a classic script and
    // would have to importScripts the whole report module to share one.
    // So they are held together here instead, over the same inputs — the
    // shape test_sw.js already uses for sw.js's inline core fallbacks. A
    // drift means the report verifies a page against a different list
    // from the one the warm fetches, which is how a row goes green over a
    // page that will not open.
    const { pageDependencies } = self.pwaOfflineAuditCore;
    const sw = loadSw();
    const CASES = [
      MAP_HTML,
      '',
      '<script src="/a.js"></script><script src="/a.js"></script>',
      '<link rel="preload" href="/static/css/x.css"><img src="/static/img/y.png">',
      '<script src="https://cdn.example/v.js"></script>',
      "<script src='/single.js'></script>",
      '<link rel="stylesheet" href="/static/css/q.css?v=2">',
      '<script src="/static/js/a.js"></script><link href="/static/css/a.css">',
      '<div data-contour-worker-url="/static/js/contour_worker.f2.js" data-osm-style-url="https://tiles.example/style"></div>',
    ];

    for (const html of CASES) {
      expect(sw._shellSubresources(html), html.slice(0, 40)).toEqual(
        pageDependencies(html, ORIGIN),
      );
    }
  });

  it('warms the page AND what it needs to open', async () => {
    const stub = makeCaches();
    const sw = loadSw({ caches: stub, fetch: shellFetch() });

    await sw._warmCache([MAP_URL]);

    const cache = await stub.open(SHELL_CACHE);
    // The page alone is the failure this ticket is about in miniature:
    // HTML with no JavaScript paints a blank frame, which to the person
    // holding the phone is a page that did not open.
    expect(await cache.match(MAP_URL)).toBeTruthy();
    expect(await cache.match(SCRIPT_URL)).toBeTruthy();
    expect(await cache.match(STYLE_URL)).toBeTruthy();
  });

  it('leaves the warmed page’s principal stamp alone', async () => {
    const stub = makeCaches();
    const sw = loadSw({ caches: stub, fetch: shellFetch() });

    await sw._warmCache([MAP_URL]);

    const cache = await stub.open(SHELL_CACHE);
    const hit = await cache.match(MAP_URL);
    expect(hit.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-9');
  });

  it('does not re-fetch what the cache already holds', async () => {
    const stub = makeCaches();
    stub.seed(SHELL_CACHE, SCRIPT_URL, basicResponse('already here'));
    stub.seed(SHELL_CACHE, STYLE_URL, basicResponse('already here'));
    const seen = [];
    const sw = loadSw({ caches: stub, fetch: shellFetch(seen) });

    await sw._warmCache([MAP_URL]);

    // On any device that has simply opened the app these are all present,
    // and the run costs one `match` each and no network at all. The feeds
    // are still fetched — they are this ticket's whole point, and the
    // fixture seeds only the assets.
    expect(seen.filter((url) => url.indexOf('/api/') === -1)).toEqual([MAP_URL]);
  });

  it('leaves a feed warm untouched — only HTML pulls subresources', async () => {
    const stub = makeCaches();
    const seen = [];
    const sw = loadSw({
      caches: stub,
      fetch: async (request) => {
        const url = typeof request === 'string' ? request : request.url;
        seen.push(url);
        return typed('{"ok":true}', 'application/json');
      },
    });

    await sw._warmCache([`${ORIGIN}/api/ratings/`]);

    expect(seen).toEqual([`${ORIGIN}/api/ratings/`]);
  });

  it('warms the feeds the page’s own boot will ask for', async () => {
    // The invariant: a cached page and the feeds its boot asks for are
    // cached together, or the map opens grey. `activate` deletes the feeds
    // with the rest of the old shell, and SNOW-912's re-warm put only the
    // PAGE back — so an offline open would have drawn a map with no danger
    // ratings and no region outlines.
    const stub = makeCaches();
    const sw = loadSw({ caches: stub, fetch: shellFetch() });

    await sw._warmCache([MAP_URL]);

    const cache = await stub.open(SHELL_CACHE);
    expect(await cache.match(DATED_RATINGS)).toBeTruthy();
    expect(await cache.match(SEASON_RATINGS)).toBeTruthy();
    expect(await cache.match(REGIONS)).toBeTruthy();
    // SNOW-1529: and the sub-levels the same boot asks for, so an offline
    // open dots the day it colours.
    expect(await cache.match(DATED_SUBDIVISIONS)).toBeTruthy();
    expect(await cache.match(SEASON_SUBDIVISIONS)).toBeTruthy();
  });

  it('asks for the day the PAGE names, not the day it is warmed on', async () => {
    // `data-today` is server-rendered per request, so a cached page carries
    // the day it was fetched on for as long as it sits there — and that is
    // the day its boot will put in the ratings URL.
    const sw = loadSw();

    expect(sw._shellBootFeeds(MAP_HTML)).toContain(DATED_RATINGS);
    expect(sw._shellBootFeeds(MAP_HTML)).toContain(DATED_SUBDIVISIONS);
  });

  it('skips the dated feed for a page that names no day', async () => {
    // `readDisplayDate()` returns null there and the map paints nothing
    // whatever is cached, so there is no dated feed worth fetching.
    const sw = loadSw();
    const feeds = sw._shellBootFeeds('<html><body>no scrubber</body></html>');

    expect(feeds).toEqual([REGIONS, SEASON_RATINGS, SEASON_SUBDIVISIONS]);
  });

  it('agrees with the audit core about which day a page opens on', async () => {
    // The report verifies the feed this warm fetches. A drift between the
    // two readings means the row goes green over a day nothing warmed.
    const { pageDay } = self.pwaOfflineAuditCore;
    const sw = loadSw();
    const CASES = [
      MAP_HTML,
      '',
      '<div id="season-scrubber" data-today="2026-01-02"></div>',
      "<div data-today='2026-01-02' id='season-scrubber'></div>",
      '<div id="other" data-today="2026-01-02"></div>',
      '<div id="season-scrubber" data-today="not-a-date"></div>',
    ];

    for (const html of CASES) {
      expect(sw._shellPageDay(html), html.slice(0, 40)).toEqual(pageDay(html));
    }
  });

  it('does not re-fetch a feed the cache already holds', async () => {
    const stub = makeCaches();
    stub.seed(SHELL_CACHE, DATED_RATINGS, basicResponse('already here'));
    const seen = [];
    const sw = loadSw({ caches: stub, fetch: shellFetch(seen) });

    await sw._warmCache([MAP_URL]);

    expect(seen).not.toContain(DATED_RATINGS);
  });

  it('spends nothing on a device the user has switched offline', async () => {
    await resetDb();
    const stub = makeCaches();
    const fetchSpy = vi.fn(async () => typed(MAP_HTML, 'text/html'));
    const sw = loadSw({ caches: stub, fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    await sw._rewarmShell();

    // The user said not to use this connection. The shell is re-warmed on
    // the next activation, or by the audit panel's own Save control.
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('stops waiting on a radio that hangs rather than rejecting', async () => {
    // SNOW-742's subject, reached from a lifecycle handler: `_warmCache`'s
    // own fetches are deliberately unbounded (a thousand-tile download
    // must not fail at the read paths' budget), so a fetch that never
    // settles would hold `activate`'s waitUntil open for as long as the
    // browser allows.
    await resetDb();
    const stub = makeCaches();
    const sw = loadSw({ caches: stub, fetch: () => new Promise(() => {}) });
    // Hydrated BEFORE the clock is faked: the hydration is memoised, and
    // fake-indexeddb schedules its own work on real timers, so a database
    // read taken under a fake clock never settles.
    await sw._hydrateNetworkMode();
    vi.useFakeTimers();
    try {
      const rewarming = sw._rewarmShell();
      await vi.advanceTimersByTimeAsync(60000);

      await expect(rewarming).resolves.toBeUndefined();
    } finally {
      vi.useRealTimers();
    }
  });

  it('puts the map page back when there is a connection to do it on', async () => {
    await resetDb();
    const stub = makeCaches();
    const sw = loadSw({ caches: stub, fetch: shellFetch() });
    await sw._hydrateNetworkMode();

    await sw._rewarmShell();

    const cache = await stub.open(SHELL_CACHE);
    expect(new URL(sw.SHELL_PAGE, ORIGIN).toString()).toBe(MAP_URL);
    expect(await cache.match(MAP_URL)).toBeTruthy();
    expect(await cache.match(SCRIPT_URL)).toBeTruthy();
  });
});

describe('answering whether the app would open offline (SNOW-922)', () => {
  /*
   * The guard behind the Offline mode switch. Under 'offline-forced' this
   * worker refuses every navigation and answers from cache, so a device
   * with no shell page cached for the current principal reaches
   * static/offline.html and nothing else — and the mode is persisted and
   * re-hydrated on every boot, so it survives restarts. Until SNOW-922 the
   * only control that ended that state lived inside the app that would not
   * open.
   *
   * This answers the question `_networkFirstFallback` would answer for a
   * navigation to `/`, and the tests below are the same four cases that
   * function has: a hit, a searchless hit, a wrong principal, and nothing
   * at all. Keeping them here rather than on the page side is the point —
   * one implementation of the rule, not two that drift.
   */

  beforeEach(async () => {
    await resetDb();
  });

  it('says yes when the map page is cached for the principal signed in now', async () => {
    const caches = makeCaches();
    const online = basicResponse(pageHtml('acct-uuid-a', 'the map'));
    const sw = loadSw({ caches, fetch: () => Promise.resolve(online) });

    await sw._networkFirst(navRequest('/map/'));
    await flush();
    await setStoredPrincipal('acct-uuid-a');

    expect(await sw._canOpenOffline()).toBe(true);
  });

  it('says no when the cached page belongs to another account', async () => {
    // Exactly the refusal `_networkFirstFallback` makes, and the reason
    // this cannot be answered by "is there an entry for /".
    const caches = makeCaches();
    const online = basicResponse(pageHtml('acct-uuid-a', 'the map'));
    const sw = loadSw({ caches, fetch: () => Promise.resolve(online) });

    await sw._networkFirst(navRequest('/map/'));
    await flush();
    await setStoredPrincipal('acct-uuid-b');

    expect(await sw._canOpenOffline()).toBe(false);
  });

  it('says no on a device with nothing cached at all', async () => {
    const sw = loadSw({ caches: makeCaches() });

    expect(await sw._canOpenOffline()).toBe(false);
  });

  it('does not count the offline fallback page as the app opening', async () => {
    // offline.html is precached, carries no principal, and is the page
    // whose appearance means the app did NOT open. Counting it would
    // answer yes on every device that has ever installed the worker —
    // which is every device that can reach this question.
    const caches = makeCaches();
    caches.seed(
      'snowdesk-shell-UNSUBSTITUTED',
      '/static/offline.html',
      new Response("<h1>This page isn't available offline</h1>"),
    );
    const sw = loadSw({ caches });

    expect(await sw._canOpenOffline()).toBe(false);
  });

  it('accepts a shell cached under a dated URL, as the fallback does', async () => {
    // `/map/?d=2026-01-23` and `/map/` share one cached shell — the date is read
    // back off location.search by page JS. A searchless match is what
    // `_networkFirstFallback` uses, so this has to agree.
    const caches = makeCaches();
    const online = basicResponse(pageHtml('anonymous', 'the map'));
    const sw = loadSw({ caches, fetch: () => Promise.resolve(online) });

    await sw._networkFirst(navRequest('/map/?d=2026-01-23'));
    await flush();

    expect(await sw._canOpenOffline()).toBe(true);
  });

  it('answers false rather than throwing when Cache Storage is unusable', async () => {
    // A false costs one extra confirmation press; a thrown promise would
    // leave the switch mid-flight.
    const sw = loadSw({
      caches: {
        open: () => Promise.reject(new Error('no storage')),
        keys: () => Promise.resolve([]),
      },
    });

    expect(await sw._canOpenOffline()).toBe(false);
  });

  it('replies down the port the asker transferred, not to every client', async () => {
    // One page's question about its own next action, not worker state
    // anybody else needs — so it does not go through `_publishNetworkMode`.
    const sw = loadSw({ caches: makeCaches() });
    const replies = [];

    sw.__listeners.message({
      data: { type: 'can-open-offline' },
      ports: [{ postMessage: (data) => replies.push(data) }],
      waitUntil: () => {},
    });
    // Wait for the reply, not a fixed tick: the answer reads IndexedDB, and a
    // busy CI runner can take longer than `flush()`'s 10ms to open it.
    await vi.waitFor(() => {
      expect(replies).toEqual([{ type: 'can-open-offline', canOpen: false }]);
    });
  });

  it('does not throw when the asker transferred no port', async () => {
    // A caller with no port gets no reply and falls back to its own
    // budget, which answers false — the safe direction.
    const sw = loadSw({ caches: makeCaches() });

    expect(() =>
      sw.__listeners.message({ data: { type: 'can-open-offline' }, waitUntil: () => {} }),
    ).not.toThrow();
    await flush();
  });
});

describe('_heldForOffline (SNOW-1416)', () => {
  // A sync skips what this answers held, so a wrong "held" is content that
  // never comes back and does not open offline. Each case is a read the
  // worker's own offline branch would refuse.
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const DAY = '2026-11-04';
  const SHEET = `/partials/region-sheet/ch-4115/?d=${DAY}`;
  const WEATHER = `/api/weather/Ab3dE_fGh1J/detail/?date=${DAY}`;
  const BULLETIN = `/ch/zermatt/${DAY}/`;
  const TRIP = '/trips/0b6f3c1e-8a2d-4c5e-9f10-1a2b3c4d5e6f/';
  const ROUTE = `${TRIP}route.geojson`;
  const stamped = (principal) =>
    new Response('x', { headers: { 'X-SW-Principal': principal } });
  const abs = (path) => ORIGIN + path;

  beforeEach(async () => {
    await resetDb();
  });

  /** Every url held for `acct-a`, in the live shell cache. */
  function seeded(cacheName = SHELL) {
    const caches = makeCaches();
    caches.seed(cacheName, abs(SHEET), new Response('sheet'));
    caches.seed(cacheName, abs(WEATHER), new Response('{}'));
    caches.seed(cacheName, abs(BULLETIN), stamped('acct-a'));
    caches.seed(cacheName, abs(TRIP), stamped('acct-a'));
    caches.seed(cacheName, abs(ROUTE), stamped('acct-a'));
    return caches;
  }

  it('counts each class held the way its offline branch reads it', async () => {
    const sw = loadSw({ caches: seeded() });
    await setStoredPrincipal('acct-a');
    const urls = [SHEET, WEATHER, BULLETIN, TRIP, ROUTE].map(abs);

    expect(await sw._heldForOffline(urls)).toEqual(urls);
  });

  it('finds a sheet asked for with the reports cache-buster under its day key', async () => {
    const sw = loadSw({ caches: seeded() });

    expect(await sw._heldForOffline([abs(`${SHEET}&r=7`)])).toEqual([abs(`${SHEET}&r=7`)]);
  });

  it("does not count another account's pages, trip or route", async () => {
    const sw = loadSw({ caches: seeded() });
    await setStoredPrincipal('acct-b');
    const urls = [SHEET, WEATHER, BULLETIN, TRIP, ROUTE].map(abs);

    expect(await sw._heldForOffline(urls)).toEqual([abs(SHEET), abs(WEATHER)]);
  });

  it('does not count a private route for a signed-out reader', async () => {
    const caches = seeded();
    caches.seed(SHELL, abs(ROUTE), stamped('anonymous'));
    const sw = loadSw({ caches });

    expect(await sw._heldForOffline([abs(ROUTE)])).toEqual([]);
  });

  it('does not count what only a retired shell cache holds', async () => {
    // An update that could not carry every entry keeps the old cache. The
    // read paths still answer from it (`_openShellCache`), but this counts
    // CACHE_VERSION alone, so the next sync fetches the entry into it.
    const sw = loadSw({ caches: seeded('snowdesk-shell-retired') });
    await setStoredPrincipal('acct-a');

    expect(await sw._heldForOffline([SHEET, WEATHER, BULLETIN].map(abs))).toEqual([]);
  });

  it('never counts a cross-origin or unparseable url', async () => {
    const sw = loadSw({ caches: seeded() });

    expect(await sw._heldForOffline(['https://tiles.example/1/2/3.pbf', 'not a url'])).toEqual([]);
  });

  it('replies down the transferred port', async () => {
    const sw = loadSw({ caches: seeded() });
    const replies = [];

    sw.__listeners.message({
      data: { type: 'held-content', urls: [abs(WEATHER), abs('/api/nothing/')] },
      ports: [{ postMessage: (data) => replies.push(data) }],
      waitUntil: () => {},
    });
    await vi.waitFor(() => {
      expect(replies).toEqual([{ type: 'held-content', held: [abs(WEATHER)] }]);
    });
  });

  it('answers null when Cache Storage is unusable, so the page fetches everything', async () => {
    const sw = loadSw({
      caches: { open: () => Promise.reject(new Error('no storage')), keys: () => Promise.resolve([]) },
    });
    const replies = [];

    sw.__listeners.message({
      data: { type: 'held-content', urls: [abs(WEATHER)] },
      ports: [{ postMessage: (data) => replies.push(data) }],
      waitUntil: () => {},
    });
    await vi.waitFor(() => {
      expect(replies).toEqual([{ type: 'held-content', held: null }]);
    });
  });
});

describe('legacy root map links (SNOW-1047)', () => {
  // The map moved from `/` to `/map/`. Online, the server 301s `/?d=…`;
  // offline that request never reaches it, so the worker must answer the
  // same redirect or the link opens the offline fallback.
  it.each([
    ['/?d=2026-02-16', '/map/?d=2026-02-16'],
    ['/?panel=reports', '/map/?panel=reports'],
    ['/?utm_source=x&route_share=abc', '/map/?utm_source=x&route_share=abc'],
  ])('sends %s to %s', (path, target) => {
    const sw = loadSw();
    expect(sw._legacyRootMapUrl(new URL(ORIGIN + path))).toBe(ORIGIN + target);
  });

  it.each(['/', '/?utm_source=newsletter', '/?ref=producthunt', '/map/?d=2026-02-16', '/help/?d=1'])(
    'leaves %s alone',
    (path) => {
      const sw = loadSw();
      expect(sw._legacyRootMapUrl(new URL(ORIGIN + path))).toBeNull();
    },
  );

  it('answers a legacy navigation with a 301 before touching the network', async () => {
    // The default fetch stub rejects, as it would with no connection: the
    // redirect has to come from the worker, not from views.home.
    const sw = loadSw();
    let responded;
    sw.__listeners.fetch({
      request: navRequest('/?d=2026-02-16'),
      clientId: '',
      respondWith(value) {
        responded = value;
      },
    });

    const response = await responded;
    expect(response.status).toBe(301);
    expect(response.headers.get('Location')).toBe(ORIGIN + '/map/?d=2026-02-16');
  });
});

describe('route share navigations (SNOW-1235)', () => {
  // The server records a followed share only on `Sec-Fetch-Dest: document`,
  // and a navigation this worker forwards arrives as `empty`. So these
  // redirects must be left to the browser while it is online.
  function dispatchNavigation(sw, path) {
    let responded = null;
    sw.__listeners.fetch({
      request: navRequest(path),
      clientId: '',
      respondWith(value) {
        responded = value;
      },
    });
    return responded;
  }

  it.each(['/routes/s/abc123/', '/routes/s/abc123/3d/', '/routes/example/', '/map/3d/'])(
    'recognises %s',
    (path) => {
      const sw = loadSw();
      expect(sw._isSessionRedirect(new URL(ORIGIN + path))).toBe(true);
    },
  );

  it.each([
    '/routes/s/abc123/terrain.json',
    '/routes/s/abc123/dismiss/',
    '/routes/s/abc123/3d/x/',
    '/routes/',
    '/map/',
    '/map/3d/share/',
  ])(
    'leaves %s to the worker',
    (path) => {
      const sw = loadSw();
      expect(sw._isSessionRedirect(new URL(ORIGIN + path))).toBe(false);
    },
  );

  it('passes the example route through untouched once online', async () => {
    const sw = loadSw({ caches: makeCaches() });
    await sw._hydrateNetworkMode();

    expect(dispatchNavigation(sw, '/routes/example/')).toBeNull();
    // Every other navigation is still the worker's (its answer, here the
    // fetch stub's rejection, is not the point).
    const map = dispatchNavigation(sw, '/map/');
    expect(map).not.toBeNull();
    await map.catch(() => {});
  });

  it('passes it through from a worker that has not read its mode yet', () => {
    // A link from another app usually wakes a stopped worker; its mode is
    // still unread when respondWith has to be decided.
    const sw = loadSw({ caches: makeCaches() });

    expect(dispatchNavigation(sw, '/routes/s/abc123/')).toBeNull();
  });

  it('still answers it offline', async () => {
    const sw = loadSw({ caches: makeCaches() });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const share = dispatchNavigation(sw, '/routes/s/abc123/');
    expect(share).not.toBeNull();
    await share.catch(() => {});
  });
});

describe('an offline navigation to the root (SNOW-1047)', () => {
  // An app installed before the move launches `/`, and a legacy
  // `/#CH-4115` bookmark requests `/` with the fragment withheld from the
  // worker. Offline, both must reach the map, not offline.html.
  it('redirects to /map/ with a 302 when the network fails', async () => {
    const sw = loadSw();

    const response = await sw._networkFirst(navRequest('/'));

    expect(response.status).toBe(302);
    expect(response.headers.get('Location')).toBe(ORIGIN + '/map/');
  });

  it('leaves an online root navigation to the network (the homepage)', async () => {
    const homepage = basicResponse(pageHtml('', 'the homepage'));
    const sw = loadSw({ fetch: () => Promise.resolve(homepage) });

    const response = await sw._networkFirst(navRequest('/'));

    expect(await response.text()).toContain('the homepage');
  });
});

describe('terrain-class tiles pinned by a download (SNOW-1072)', () => {
  /*
   * The terrain filter fetches its class tiles from the PAGE
   * (`loadTerrainClassTile` in map.js), so offline it is this worker that
   * answers — out of the area's pinned bucket, like any basemap tile. The
   * tileset answers 204 for a tile with no data, and the filter paints a
   * 204 inside its coverage as the no-data hatch; so a pinned 204 must be
   * stored by the download and served back as a 204, not dropped as a
   * non-tile or turned into a 504.
   */
  const CLASS_ORIGIN = 'https://terrain.example.invalid';
  const NO_DATA = `${CLASS_ORIGIN}/terrain-class/v2/14/8512/5820.png`;
  const DATA = `${CLASS_ORIGIN}/terrain-class/v2/14/8513/5820.png`;
  const AREA_ID = 'region-CH-4115';
  const BUCKET = `snowdesk-basemap-pinned-${AREA_ID}`;

  /** A cross-origin response, as `fetch` hands the worker one. */
  function corsResponse(status, body) {
    const build = () => {
      const real = new Response(body, { status });
      return {
        ok: real.ok,
        status: real.status,
        type: 'cors',
        headers: real.headers,
        arrayBuffer: () => real.arrayBuffer(),
        clone: () => build(),
      };
    };
    return build();
  }

  /** The class host: no data for one tile, a PNG for the other. */
  const classFetch = () =>
    vi.fn(async (url) =>
      String(url) === NO_DATA ? corsResponse(204, null) : corsResponse(200, 'png bytes'),
    );

  /** A cross-origin GET from the page, as the fetch listener receives one. */
  async function dispatchFetch(sw, url) {
    let responded;
    sw.__listeners.fetch({
      request: { url, method: 'GET', mode: 'cors', destination: '' },
      clientId: '',
      respondWith(promise) {
        responded = promise;
      },
    });
    return responded;
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('pins a 204 class tile alongside a 200, counting neither as a failure', async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: classFetch() });

    const result = await sw._warmCache([NO_DATA, DATA], { pinned: true, areaId: AREA_ID });

    expect(result.ok).toBe(2);
    expect(result.failed).toBe(0);
    expect(caches.size(BUCKET)).toBe(2);
  });

  it('serves the pinned 204 back offline, from the bucket, with no network', async () => {
    const caches = makeCaches();
    const fetchSpy = classFetch();
    const sw = loadSw({ caches, fetch: fetchSpy });
    await sw._warmCache([NO_DATA, DATA], { pinned: true, areaId: AREA_ID });
    fetchSpy.mockClear();
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const noData = await dispatchFetch(sw, NO_DATA);
    const data = await dispatchFetch(sw, DATA);

    expect(noData.status).toBe(204);
    expect(data.status).toBe(200);
    expect(await data.text()).toBe('png bytes');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('reads the pinned bucket even when the class origin is not on the allowlist', async () => {
    // A restarted worker that could not rehydrate its allowlist classifies
    // the class host as unknown; SNOW-722's read-only probe still finds
    // the pinned tile, so the filter still draws.
    const caches = makeCaches();
    caches.seed(BUCKET, NO_DATA, new Response(null, { status: 204 }));
    const fetchSpy = vi.fn(async () => corsResponse(200, 'network'));
    const sw = loadSw({ caches, fetch: fetchSpy });
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const response = await dispatchFetch(sw, NO_DATA);

    expect(response.status).toBe(204);
    expect(fetchSpy).not.toHaveBeenCalled();
  });
});

describe("the Winter map's part past the border keeps its second source (SNOW-1473)", () => {
  /*
   * The relief worker reads our elevation tile and, where ours answers 204,
   * 404 or nothing, AWS's; the contour worker reads ours alone and draws
   * nothing on a 204 or 404. So a download stores AWS's tile under AWS's
   * url when ours has none, and keeps our 204/404 for a contour tile.
   */
  const DEM = 'https://dem.example.invalid/dem/12/2120/1460.png';
  const AWS = 'https://s3.amazonaws.com/elevation-tiles-prod/terrarium/12/2120/1460.png';
  const OTHER = 'https://dem.example.invalid/dem/12/2121/1460.png';
  const AREA_ID = 'region-FR-7401';
  const BUCKET = `snowdesk-basemap-pinned-${AREA_ID}`;

  /** A cross-origin response, as `fetch` hands the worker one. */
  function corsResponse(status, body) {
    const build = () => {
      const real = new Response(body, { status });
      return {
        ok: real.ok,
        status: real.status,
        type: 'cors',
        headers: real.headers,
        arrayBuffer: () => real.arrayBuffer(),
        clone: () => build(),
      };
    };
    return build();
  }

  /** A fetch answering each url from `answers` (a status, or a thrower). */
  const fetchFrom = (answers) =>
    vi.fn(async (url) => {
      const answer = answers[String(url)];
      if (answer === 'throw') throw new TypeError('Failed to fetch');
      return answer === 200 || answer === undefined ? corsResponse(200, 'png') : corsResponse(answer, null);
    });

  /** Whether the area's bucket holds `url`. */
  const held = async (caches, url) => !!(await (await caches.open(BUCKET)).match(url));

  beforeEach(async () => {
    await resetDb();
  });

  it.each([
    ['a 204', 204],
    ['a 404', 404],
    ['a throw', 'throw'],
    ['a 503', 503],
  ])('fetches the fallback when ours answers %s, and stores it under its own url', async (_label, answer) => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: fetchFrom({ [DEM]: answer }) });

    const result = await sw._warmCache([DEM], { pinned: true, areaId: AREA_ID, fallbacks: { [DEM]: AWS } });

    expect(result).toMatchObject({ ok: 1, failed: 0, fellBack: [DEM] });
    expect(await held(caches, AWS)).toBe(true);
    expect(await held(caches, DEM)).toBe(false);
  });

  it('keeps our tile and reports no fallback when ours answers', async () => {
    const caches = makeCaches();
    const fetch = fetchFrom({});
    const sw = loadSw({ caches, fetch });

    const result = await sw._warmCache([DEM], { pinned: true, areaId: AREA_ID, fallbacks: { [DEM]: AWS } });

    expect(result).toMatchObject({ ok: 1, failed: 0, fellBack: [] });
    expect(await held(caches, DEM)).toBe(true);
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it('reports the fallback failing against our url', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: fetchFrom({ [DEM]: 204, [AWS]: 503 }) });

    const result = await sw._warmCache([DEM], { pinned: true, areaId: AREA_ID, fallbacks: { [DEM]: AWS } });

    expect(result.failed).toBe(1);
    expect(result.failures).toEqual([{ url: DEM, status: 503, why: 'other', detail: 'status' }]);
    expect(result.fellBack).toEqual([]);
  });

  it('stores a 204 and a 404 named in storeEmpty as landed, and serves the 204 back', async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: fetchFrom({ [DEM]: 204, [OTHER]: 404 }) });

    const result = await sw._warmCache([DEM, OTHER], {
      pinned: true,
      areaId: AREA_ID,
      storeEmpty: [DEM, OTHER],
    });

    expect(result).toMatchObject({ ok: 2, failed: 0 });
    expect(await held(caches, DEM)).toBe(true);
    expect(await held(caches, OTHER)).toBe(true);
    const stored = await (await caches.open(BUCKET)).match(DEM);
    expect(stored.status).toBe(204);
  });

  it('keeps our 204 and fetches the fallback for a url carrying both', async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: fetchFrom({ [DEM]: 204 }) });

    const result = await sw._warmCache([DEM], {
      pinned: true,
      areaId: AREA_ID,
      fallbacks: { [DEM]: AWS },
      storeEmpty: [DEM],
    });

    expect(result).toMatchObject({ ok: 1, failed: 0, fellBack: [DEM] });
    expect(await held(caches, DEM)).toBe(true);
    expect(await held(caches, AWS)).toBe(true);
  });

  it('still fails a 404 the caller did not name, and stores no 204 for a fallback url', async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: fetchFrom({ [OTHER]: 404, [DEM]: 204, [AWS]: 204 }) });

    const result = await sw._warmCache([OTHER, DEM], {
      pinned: true,
      areaId: AREA_ID,
      fallbacks: { [DEM]: AWS },
    });

    expect(result.failed).toBe(2);
    expect(await held(caches, OTHER)).toBe(false);
    expect(await held(caches, DEM)).toBe(false);
    expect(await held(caches, AWS)).toBe(false);
  });

  it('posts fellBack on warm-cache-done', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: fetchFrom({ [DEM]: 204 }) });
    const done = await new Promise((resolve) => {
      sw.__listeners.message({
        data: {
          type: 'warm-cache',
          urls: [DEM],
          requestId: 'req-beyond',
          pinned: true,
          areaId: AREA_ID,
          fallbacks: { [DEM]: AWS },
        },
        source: {
          postMessage: (message) => {
            if (message.type === 'warm-cache-done') resolve(message);
          },
        },
      });
    });
    expect(done.fellBack).toEqual([DEM]);
  });
});

// ---------------------------------------------------------------------------
// SNOW-965 — a downloaded area carries your trips and borrowed forecasts
// ---------------------------------------------------------------------------

describe('a trip route and a weather sheet are read offline (SNOW-965)', () => {
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const ROUTE = `${ORIGIN}/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson`;
  const SHARE_ROUTE = `${ORIGIN}/trips/s/some-token/route.geojson`;
  const SHEET = `${ORIGIN}/api/weather/Ab3dE_fGh1J/detail/`;
  const TODAY = '2026-01-06';

  /** A plain same-origin fetch, as map.js and map_weather_detail.js make. */
  function jsonRequest(url) {
    return { url, method: 'GET', mode: 'cors', destination: '' };
  }

  /**
   * A same-origin JSON answer, optionally with a Cache-Control header and
   * the viewer it names (`X-Snowdesk-Principal`, as `attest_principal`
   * sends it on a trip's route).
   */
  function jsonResponse(body, cacheControl, status, principal) {
    const headers = { 'Content-Type': 'application/json' };
    if (cacheControl) headers['Cache-Control'] = cacheControl;
    if (principal) headers['X-Snowdesk-Principal'] = principal;
    return basicResponse(body, { headers, status });
  }

  /** A trip route as the uuid endpoint answers it, attested for `who`. */
  function routeFor(who, body) {
    return jsonResponse(body || '{"route":"a"}', 'private, no-cache', 200, who);
  }

  /** Dispatch one fetch event at the real listener; resolve its answer. */
  async function dispatchFetch(sw, request) {
    let promise = null;
    sw.__listeners.fetch({
      request,
      clientId: '',
      respondWith(value) {
        promise = value;
      },
    });
    return promise === null ? null : promise;
  }

  /** A sandbox whose network answers `online()` until it is switched off. */
  function switchableSw(caches, online) {
    const state = { online: true };
    const fetchSpy = vi.fn(async () => {
      if (!state.online) throw new TypeError('Failed to fetch');
      return online();
    });
    const sw = loadSw({ caches, fetch: fetchSpy });
    return { sw, state, fetchSpy };
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('classifies both, with and without the core, and nothing else', () => {
    for (const withCore of [true, false]) {
      const sw = loadSw(withCore ? { core } : {});
      const classify = (url) => sw._classifySync(jsonRequest(url), new URL(url));

      expect(classify(ROUTE)).toBe('private-json');
      expect(classify(`${SHEET}?date=${TODAY}`)).toBe('public-json');
      // SNOW-1379: and the problem-terrain feed, on both copies of the
      // pattern — the core's and the worker's inline fallback.
      expect(classify(`${ORIGIN}/api/problem-terrain/?d=${TODAY}`)).toBe('public-json');
      expect(classify(`${ORIGIN}/api/problem-terrain/extra/`)).toBe('network');
      // SNOW-1417: and the SAC tours a download saves, on both copies too.
      expect(classify(`${ORIGIN}/api/ski-tours.geojson?bbox=7,46,7.25,46.2`)).toBe('public-json');
      expect(
        classify(`${ORIGIN}/routes/ski-tours/0b6f3c1e-8a2d-4c5e-9f10-1a2b3c4d5e6f/terrain.json`),
      ).toBe('public-json');
      expect(classify(`${ORIGIN}/routes/ski-tours/x/feature.json`)).toBe('network');
      expect(classify(SHARE_ROUTE)).toBe('network');
      expect(classify(`${ORIGIN}/api/area-items/?bbox=7,46,8,47`)).toBe('network');
    }
  });

  it('routes a trip route through the network-first strategy', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const { sw } = switchableSw(caches, () => routeFor('acct-a'));
    await settleHydration(sw);

    const response = await dispatchFetch(sw, jsonRequest(ROUTE));
    await flush();

    expect(response.status).toBe(200);
    const stored = await (await caches.open(SHELL)).match(ROUTE);
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-a');
  });

  it("serves A's route to A offline, and refuses it to B and to nobody", async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const { sw, state } = switchableSw(caches, () => routeFor('acct-a'));
    await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();
    state.online = false;

    const forA = await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    expect(forA.status).toBe(200);
    expect(await forA.text()).toBe('{"route":"a"}');
    expect(forA.headers.get('X-SW-Cache')).toBe('hit');

    await setStoredPrincipal('acct-b');
    const forB = await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    expect(forB.status).toBe(504);

    await setStoredPrincipal(null);
    const forNobody = await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    expect(forNobody.status).toBe(504);
  });

  it('keeps nothing for a no-store route, or with nobody signed in', async () => {
    const caches = makeCaches();
    await setStoredPrincipal('acct-a');
    const noStore = loadSw({
      caches,
      fetch: async () => jsonResponse('{}', 'no-store', 200, 'acct-a'),
    });
    await noStore._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();
    expect(caches.size(SHELL)).toBe(0);

    await setStoredPrincipal(null);
    const anonymous = loadSw({ caches, fetch: async () => routeFor('acct-a') });
    await anonymous._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();
    expect(caches.size(SHELL)).toBe(0);
  });

  it('drops a kept route when the server says the reader is off the trip', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    caches.seed(
      SHELL,
      ROUTE,
      new Response('{"route":"a"}', { headers: { [loadSw().PRINCIPAL_HEADER]: 'acct-a' } }),
    );
    const sw = loadSw({ caches, fetch: async () => jsonResponse('{}', 'no-store', 404) });

    const response = await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();

    expect(response.status).toBe(404);
    expect(caches.size(SHELL)).toBe(0);
  });

  it('_signedInPrincipal is null for an anonymous or missing principal', async () => {
    const sw = loadSw();
    expect(await sw._signedInPrincipal()).toBeNull();
    await setStoredPrincipal(null);
    expect(await sw._signedInPrincipal()).toBeNull();
    await setStoredPrincipal('acct-a');
    expect(await sw._signedInPrincipal()).toBe('acct-a');
  });

  it("_warmCache stamps a route with the reader's principal", async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: async () => routeFor('acct-a') });

    const result = await sw._warmCache([ROUTE]);

    expect(result).toMatchObject({ ok: 1, failed: 0 });
    const stored = await (await caches.open(SHELL)).match(ROUTE);
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-a');
  });

  it('_warmCache fails a route with nobody signed in, or one marked no-store', async () => {
    // A failure, not a silent unservable write: the run's tally comes up
    // short and the area is never painted complete over it.
    const caches = makeCaches();
    const anonymous = loadSw({ caches, fetch: async () => routeFor('acct-a') });
    expect(await anonymous._warmCache([ROUTE])).toMatchObject({ ok: 0, failed: 1 });

    await setStoredPrincipal('acct-a');
    const noStore = loadSw({
      caches,
      fetch: async () => jsonResponse('{}', 'no-store', 200, 'acct-a'),
    });
    expect(await noStore._warmCache([ROUTE])).toMatchObject({ ok: 0, failed: 1 });
    expect(caches.size(SHELL)).toBe(0);
  });

  it('keeps no route whose attested viewer is not the one signed in', async () => {
    // The account-swap race: the page has not reconciled yet, so the device
    // still says A while the server rendered B's route. Not kept at all —
    // never stamped A over B's answer.
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: async () => routeFor('acct-b') });

    const response = await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();

    expect(response.status).toBe(200);
    expect(caches.size(SHELL)).toBe(0);
    expect(await sw._warmCache([ROUTE])).toMatchObject({ ok: 0, failed: 1 });
    expect(caches.size(SHELL)).toBe(0);
  });

  it('keeps no route that names no viewer at all', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const sw = loadSw({
      caches,
      fetch: async () => jsonResponse('{"route":"a"}', 'private, no-cache'),
    });

    await sw._privateJsonNetworkFirst(jsonRequest(ROUTE));
    await flush();

    expect(caches.size(SHELL)).toBe(0);
    expect(await sw._warmCache([ROUTE])).toMatchObject({ ok: 0, failed: 1 });
    expect(caches.size(SHELL)).toBe(0);
  });

  it('answers a sheet from the network while online, not from the cache', async () => {
    // Network-first: a kept sheet is the offline answer, never a stand-in
    // for a fresh one.
    const caches = makeCaches();
    const dated = `${SHEET}?date=${TODAY}`;
    caches.seed(SHELL, dated, new Response('{"html":"stale"}'));
    const sw = loadSw({ caches, fetch: async () => jsonResponse('{"html":"fresh"}') });

    const response = await sw._publicJsonNetworkFirst(jsonRequest(dated));

    expect(await response.text()).toBe('{"html":"fresh"}');
    expect(response.headers.get('X-SW-Cache')).toBeNull();
    expect(caches.counters.matchedNames).not.toContain(SHELL);
  });

  it('serves a warmed weather sheet offline on its exact url', async () => {
    const caches = makeCaches();
    const dated = `${SHEET}?date=${TODAY}`;
    const { sw, state, fetchSpy } = switchableSw(caches, () => jsonResponse('{"html":"x"}'));
    await sw._warmCache([dated]);
    state.online = false;
    fetchSpy.mockClear();
    await settleHydration(sw);
    sw._forceOffline();

    const response = await dispatchFetch(sw, jsonRequest(dated));

    expect(response.status).toBe(200);
    expect(await response.text()).toBe('{"html":"x"}');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('never answers another day from the warmed one', async () => {
    // The sheet names its day relatively ("Today"), so yesterday's warmed
    // sheet served for today would claim to be today's forecast.
    const caches = makeCaches();
    caches.seed(SHELL, `${SHEET}?date=2026-01-05`, new Response('{"html":"old"}'));
    caches.seed(SHELL, SHEET, new Response('{"html":"undated"}'));
    const sw = loadSw({ caches });

    const response = await sw._publicJsonNetworkFirst(jsonRequest(`${SHEET}?date=${TODAY}`));

    expect(response.status).toBe(504);
  });

  it('keeps a sheet fetched online, for the next offline read', async () => {
    const caches = makeCaches();
    const dated = `${SHEET}?date=${TODAY}`;
    const { sw, state } = switchableSw(caches, () => jsonResponse('{"html":"live"}'));

    await sw._publicJsonNetworkFirst(jsonRequest(dated));
    await flush();
    state.online = false;
    const offline = await sw._publicJsonNetworkFirst(jsonRequest(dated));

    expect(await offline.text()).toBe('{"html":"live"}');
    expect(offline.headers.get(sw.PRINCIPAL_HEADER)).toBeNull();
  });
});

describe("the map's region sheet is read offline on its day (SNOW-1312)", () => {
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const SHEET = `${ORIGIN}/partials/region-sheet/ch-4115/`;
  const TODAY = '2026-01-06';
  const KEY = `${SHEET}?d=${TODAY}`;

  /** The sheet's own request — map_region_sheet.js sends `HX-Request`. */
  function sheetRequest(url) {
    return {
      url,
      method: 'GET',
      mode: 'cors',
      destination: '',
      headers: new Headers({ 'HX-Request': 'true' }),
    };
  }

  /** A same-origin fragment, as `region_sheet_partial` answers. */
  function fragment(body, status) {
    return basicResponse(body, {
      status: status || 200,
      headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'private, max-age=600' },
    });
  }

  /** Dispatch one fetch event at the real listener; resolve its answer. */
  async function dispatchFetch(sw, request) {
    let promise = null;
    sw.__listeners.fetch({
      request,
      clientId: '',
      respondWith(value) {
        promise = value;
      },
    });
    return promise;
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('classifies the region sheet alone, with and without the core', () => {
    for (const withCore of [true, false]) {
      const sw = loadSw(withCore ? { core } : {});
      const classify = (url) => sw._classifySync(sheetRequest(url), new URL(url));

      expect(classify(`${SHEET}?d=${TODAY}&r=123`)).toBe('public-partial');
      expect(classify(`${ORIGIN}/partials/region-sheet/FR-01/`)).toBe('public-partial');
      // SNOW-1318: and a resort's place sheet.
      expect(classify(`${ORIGIN}/partials/place-sheet/resort/verbier/?d=${TODAY}`)).toBe('public-partial');
      // Every other fragment stays network.
      expect(classify(`${ORIGIN}/partials/place-sheet/abc/?d=${TODAY}`)).toBe('network');
      expect(classify(`${ORIGIN}/partials/region-sheet/wp-login/`)).toBe('network');
      // The weather sheet keeps its own class.
      expect(classify(`${ORIGIN}/api/weather/Ab3dE_fGh1J/detail/`)).toBe('public-json');
    }
  });

  it('keys an entry on path and `d` alone, and needs `d`', () => {
    const sw = loadSw();
    const key = (url) => sw._publicPartialKey(new URL(url));

    expect(key(`${SHEET}?d=${TODAY}`)).toBe(KEY);
    expect(key(`${SHEET}?r=1793360738745&d=${TODAY}&x=y`)).toBe(KEY);
    expect(key(SHEET)).toBeNull();
    expect(key(`${SHEET}?d=tomorrow`)).toBeNull();
    // Two days: the worker and Django would disagree on which.
    expect(key(`${SHEET}?d=${TODAY}&d=2026-01-01`)).toBeNull();
  });

  it('warms with `HX-Request` and keeps the sheet under its key, unstamped', async () => {
    const caches = makeCaches();
    const fetchSpy = vi.fn(async () => fragment('<p>sheet</p>'));
    const sw = loadSw({ caches, fetch: fetchSpy });

    const result = await sw._warmCache([`/partials/region-sheet/ch-4115/?d=${TODAY}`]);

    expect(result).toMatchObject({ ok: 1, failed: 0 });
    expect(fetchSpy.mock.calls[0][1]).toEqual({
      headers: { 'HX-Request': 'true', 'X-Snowdesk-Warm': '1' },
    });
    const stored = await (await caches.open(SHELL)).match(KEY);
    expect(await stored.text()).toBe('<p>sheet</p>');
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBeNull();
    // A fragment is not a page: nothing it names is warmed after it.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('sends no `HX-Request` for any other url it warms', async () => {
    const fetchSpy = vi.fn(async () => basicResponse('{}', { headers: { 'Content-Type': 'application/json' } }));
    const sw = loadSw({ fetch: fetchSpy });

    await sw._warmCache([`/api/ratings/?d=${TODAY}&country=ch`]);

    expect(fetchSpy.mock.calls[0]).toHaveLength(1);
  });

  it('counts a sheet that will not warm as a failure, and keeps nothing', async () => {
    for (const status of [400, 404, 500]) {
      const caches = makeCaches();
      const sw = loadSw({ caches, fetch: async () => fragment('nope', status) });

      expect(await sw._warmCache([`/partials/region-sheet/ch-4115/?d=${TODAY}`]))
        .toMatchObject({ ok: 0, failed: 1 });
      expect(caches.size(SHELL)).toBe(0);
    }
    // An undated sheet has no key the offline read could find.
    const caches = makeCaches();
    const undated = loadSw({ caches, fetch: async () => fragment('<p>x</p>') });
    expect(await undated._warmCache(['/partials/region-sheet/ch-4115/']))
      .toMatchObject({ ok: 0, failed: 1 });
    expect(caches.size(SHELL)).toBe(0);
  });

  it('serves a warmed sheet offline whatever `r` the sheet sends', async () => {
    const caches = makeCaches();
    const state = { online: true };
    const fetchSpy = vi.fn(async () => {
      if (!state.online) throw new TypeError('Failed to fetch');
      return fragment('<p>warm</p>');
    });
    const sw = loadSw({ caches, fetch: fetchSpy });
    await sw._warmCache([`/partials/region-sheet/ch-4115/?d=${TODAY}`]);
    state.online = false;
    await settleHydration(sw);
    sw._forceOffline();
    fetchSpy.mockClear();

    const response = await dispatchFetch(sw, sheetRequest(`${SHEET}?d=${TODAY}&r=1793360738745`));

    expect(response.status).toBe(200);
    expect(await response.text()).toBe('<p>warm</p>');
    expect(response.headers.get('X-SW-Cache')).toBe('hit');
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('answers a day it does not hold with the offline-miss 504', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, KEY, new Response('<p>today</p>'));
    const sw = loadSw({ caches });

    const otherDay = await sw._publicPartialNetworkFirst(sheetRequest(`${SHEET}?d=2026-01-05`));
    const undated = await sw._publicPartialNetworkFirst(sheetRequest(SHEET));

    for (const response of [otherDay, undated]) {
      expect(response.status).toBe(504);
      expect(response.headers.get('X-SW-Offline-Miss')).toBe('1');
    }
  });

  it('answers a budget expiry online with no saved copy without the offline-miss header (21 Dec 2026)', async () => {
    // A slow server: the fetch never settles until the worker aborts it.
    const fetchSpy = hangingFetch();
    const sw = loadSw({ caches: makeCaches(), fetch: fetchSpy });
    // fake-indexeddb runs on real timers: hydrate before faking the clock.
    await settleHydration(sw);
    vi.useFakeTimers();
    try {
      const pending = sw._publicPartialNetworkFirst(sheetRequest(KEY));
      for (let i = 0; i < 20 && fetchSpy.mock.calls.length === 0; i += 1) await Promise.resolve();
      expect(fetchSpy).toHaveBeenCalledTimes(1);
      await vi.advanceTimersByTimeAsync(sw.SHELL_FETCH_BUDGET_MS + 1);
      const response = await pending;

      expect(response.status).toBe(504);
      expect(response.headers.get('X-SW-Offline-Miss')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });

  it('still answers a refused fetch with no saved copy with the offline-miss 504', async () => {
    const sw = loadSw({ caches: makeCaches(), fetch: async () => { throw new TypeError('Failed to fetch'); } });
    await settleHydration(sw);

    const response = await sw._publicPartialNetworkFirst(sheetRequest(KEY));

    expect(response.status).toBe(504);
    expect(response.headers.get('X-SW-Offline-Miss')).toBe('1');
  });

  it('keeps an ok sheet fetched online under its key, and never a 400 or 404', async () => {
    const caches = makeCaches();
    let answer = () => fragment('<p>live</p>');
    const sw = loadSw({ caches, fetch: async () => answer() });

    const live = await sw._publicPartialNetworkFirst(sheetRequest(`${KEY}&r=9`));
    await flush();
    expect(await live.text()).toBe('<p>live</p>');
    expect(caches.size(SHELL)).toBe(1);
    expect(await (await (await caches.open(SHELL)).match(KEY)).text()).toBe('<p>live</p>');

    for (const status of [400, 404]) {
      answer = () => fragment('bad', status);
      const response = await sw._publicPartialNetworkFirst(
        sheetRequest(`${SHEET}?d=2026-01-07`),
      );
      await flush();
      expect(response.status).toBe(status);
    }
    expect(caches.size(SHELL)).toBe(1);
  });

  it("leaves the weather sheet's exact match as it was", async () => {
    // The normalisation is the region sheet's alone: a weather sheet with
    // a stray parameter is not the warmed one.
    const caches = makeCaches();
    const weather = `${ORIGIN}/api/weather/Ab3dE_fGh1J/detail/?date=${TODAY}`;
    caches.seed(SHELL, weather, new Response('{"html":"x"}'));
    const sw = loadSw({ caches });

    const exact = await sw._publicJsonNetworkFirst({ url: weather, method: 'GET' });
    const extra = await sw._publicJsonNetworkFirst({ url: `${weather}&r=1`, method: 'GET' });

    expect(exact.status).toBe(200);
    expect(extra.status).toBe(504);
    expect(extra.headers.get('X-SW-Offline-Miss')).toBeNull();
  });
});

// ---------------------------------------------------------------------------
// SNOW-1313 — a saved pin's place sheet, kept for its owner
// ---------------------------------------------------------------------------

describe("a saved pin's place sheet is read offline by its owner (SNOW-1313)", () => {
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const UUID = '2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11';
  const SHEET = `${ORIGIN}/partials/place-sheet/favourite/${UUID}/`;
  const TODAY = '2026-10-30';
  const KEY = `${SHEET}?d=${TODAY}`;
  const WARM = `/partials/place-sheet/favourite/${UUID}/?d=${TODAY}`;

  /** The sheet's own request — map_place_sheet.js sends `HX-Request`. */
  function sheetRequest(url) {
    return {
      url,
      method: 'GET',
      mode: 'cors',
      destination: '',
      headers: new Headers({ 'HX-Request': 'true' }),
    };
  }

  /** The owner's fragment, as `favourite_sheet_partial` answers it. */
  function sheetFor(who, opts = {}) {
    const headers = {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': opts.cacheControl || 'private, no-cache',
    };
    if (who) headers['X-Snowdesk-Principal'] = who;
    return basicResponse(opts.body || '<p>pin</p>', { status: opts.status || 200, headers });
  }

  /** Dispatch one fetch event at the real listener; resolve its answer. */
  async function dispatchFetch(sw, request) {
    let promise = null;
    sw.__listeners.fetch({
      request,
      clientId: '',
      respondWith(value) {
        promise = value;
      },
    });
    return promise;
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('classifies the favourite sheet alone as private, with and without the core', () => {
    for (const withCore of [true, false]) {
      const sw = loadSw(withCore ? { core } : {});
      const classify = (url) => sw._classifySync(sheetRequest(url), new URL(url));

      expect(classify(KEY)).toBe('private-partial');
      // SNOW-1318: a resort's sheet is public, as the region sheet is.
      expect(classify(`${ORIGIN}/partials/place-sheet/resort/verbier/?d=${TODAY}`)).toBe('public-partial');
      expect(classify(`${ORIGIN}/partials/place-sheet/favourite/not-a-uuid/`)).toBe('network');
      expect(classify(`${ORIGIN}/partials/region-sheet/ch-4115/`)).toBe('public-partial');
    }
  });

  it('warms with `HX-Request` and keeps the sheet stamped for its owner', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const fetchSpy = vi.fn(async () => sheetFor('acct-a'));
    const sw = loadSw({ caches, fetch: fetchSpy });

    const result = await sw._warmCache([WARM]);

    expect(result).toMatchObject({ ok: 1, failed: 0 });
    expect(fetchSpy.mock.calls[0][1]).toEqual({
      headers: { 'HX-Request': 'true', 'X-Snowdesk-Warm': '1' },
    });
    const stored = await (await caches.open(SHELL)).match(KEY);
    expect(await stored.text()).toBe('<p>pin</p>');
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-a');
    // A fragment is not a page: nothing it names is warmed after it.
    expect(fetchSpy).toHaveBeenCalledTimes(1);
  });

  it('fails a warm it cannot keep: unattested, another viewer, no-store, undated or nobody signed in', async () => {
    const cases = [
      { principal: 'acct-a', answer: () => sheetFor(null), url: WARM },
      { principal: 'acct-a', answer: () => sheetFor('acct-b'), url: WARM },
      { principal: 'acct-a', answer: () => sheetFor('acct-a', { cacheControl: 'private, no-store' }), url: WARM },
      { principal: 'acct-a', answer: () => sheetFor('acct-a'), url: `/partials/place-sheet/favourite/${UUID}/` },
      { principal: null, answer: () => sheetFor('acct-a'), url: WARM },
      { principal: 'acct-a', answer: () => sheetFor('acct-a', { status: 404 }), url: WARM },
    ];
    for (const { principal, answer, url } of cases) {
      await setStoredPrincipal(principal);
      const caches = makeCaches();
      const sw = loadSw({ caches, fetch: async () => answer() });

      expect(await sw._warmCache([url])).toMatchObject({ ok: 0, failed: 1 });
      expect(caches.size(SHELL)).toBe(0);
    }
  });

  it('serves the warmed sheet offline to its owner on its day, and to nobody else', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    const state = { online: true };
    const fetchSpy = vi.fn(async () => {
      if (!state.online) throw new TypeError('Failed to fetch');
      return sheetFor('acct-a', { body: '<p>warm</p>' });
    });
    const sw = loadSw({ caches, fetch: fetchSpy });
    await sw._warmCache([WARM]);
    state.online = false;
    await settleHydration(sw);
    sw._forceOffline();
    fetchSpy.mockClear();

    const forA = await dispatchFetch(sw, sheetRequest(KEY));
    expect(forA.status).toBe(200);
    expect(await forA.text()).toBe('<p>warm</p>');
    expect(forA.headers.get('X-SW-Cache')).toBe('hit');
    expect(fetchSpy).not.toHaveBeenCalled();

    // Another day, or no day: never the downloaded one.
    for (const url of [`${SHEET}?d=2026-10-31`, SHEET]) {
      const miss = await sw._privatePartialNetworkFirst(sheetRequest(url));
      expect(miss.status).toBe(504);
      expect(miss.headers.get('X-SW-Offline-Miss')).toBe('1');
    }

    // An account swap, or signing out.
    await setStoredPrincipal('acct-b');
    expect((await sw._privatePartialNetworkFirst(sheetRequest(KEY))).status).toBe(504);
    await setStoredPrincipal(null);
    expect((await sw._privatePartialNetworkFirst(sheetRequest(KEY))).status).toBe(504);
  });

  it('keeps an attested sheet fetched online, and not one naming another viewer', async () => {
    await setStoredPrincipal('acct-a');
    const caches = makeCaches();
    let answer = () => sheetFor('acct-a', { body: '<p>live</p>' });
    const sw = loadSw({ caches, fetch: async () => answer() });

    const live = await sw._privatePartialNetworkFirst(sheetRequest(KEY));
    await flush();
    expect(await live.text()).toBe('<p>live</p>');
    const stored = await (await caches.open(SHELL)).match(KEY);
    expect(stored.headers.get(sw.PRINCIPAL_HEADER)).toBe('acct-a');

    answer = () => sheetFor('acct-b');
    const other = await sw._privatePartialNetworkFirst(sheetRequest(`${SHEET}?d=2026-10-31`));
    await flush();
    expect(other.status).toBe(200);
    expect(caches.size(SHELL)).toBe(1);
  });

  it('drops every kept day of a sheet the server answers 403 or 404', async () => {
    for (const status of [403, 404]) {
      await setStoredPrincipal('acct-a');
      const caches = makeCaches();
      const stamp = { [loadSw().PRINCIPAL_HEADER]: 'acct-a' };
      caches.seed(SHELL, KEY, new Response('<p>a</p>', { headers: stamp }));
      caches.seed(SHELL, `${SHEET}?d=2026-10-31`, new Response('<p>b</p>', { headers: stamp }));
      const other = `${ORIGIN}/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000001/?d=${TODAY}`;
      caches.seed(SHELL, other, new Response('<p>c</p>', { headers: stamp }));
      const sw = loadSw({ caches, fetch: async () => sheetFor(null, { status }) });

      const response = await sw._privatePartialNetworkFirst(sheetRequest(KEY));
      await flush();

      expect(response.status).toBe(status);
      const shell = await caches.open(SHELL);
      expect(await shell.match(KEY)).toBeUndefined();
      expect(await shell.match(`${SHEET}?d=2026-10-31`)).toBeUndefined();
      expect(await shell.match(other)).toBeTruthy();
    }
  });
});

// ---------------------------------------------------------------------------
// SNOW-1311 — an update carries your downloaded content across
// ---------------------------------------------------------------------------

describe('activate carries the old shell caches into the new one (SNOW-1311)', () => {
  /*
   * Every deploy changes CACHE_VERSION, and `activate` reaped every older
   * shell cache — which is where an area download wrote its bulletin pages,
   * weather sheets and trip routes. A silent update the night before a tour
   * wiped them. `_carryShellContent` copies them across first, and an old
   * cache is reaped only once that copy completed.
   */
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const OLD = 'snowdesk-shell-old1';
  const OLDER = 'snowdesk-shell-old0';
  const PAGE = `${ORIGIN}/CH-4115/2026-01-06/`;
  const ROUTE = `${ORIGIN}/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson`;
  const SHEET = `${ORIGIN}/api/weather/Ab3dE_fGh1J/detail/?date=2026-01-06`;
  const RATINGS = `${ORIGIN}/api/ratings/?d=2026-01-06&country=ch`;
  const PAGE_JS = `${ORIGIN}/static/js/map.abc123.js`;
  const PAGE_CSS = `${ORIGIN}/static/css/output.def456.css`;
  const STALE_JS = `${ORIGIN}/static/js/map.0ld999.js`;

  /** A cached entry as an old worker stored it. */
  function stored(body, headers) {
    return new Response(body, { headers: headers || {} });
  }

  /** A bulletin page naming its own hashed assets, stamped for `who`. */
  function bulletinPage(who) {
    return stored(
      `<html><head><link rel="stylesheet" href="${PAGE_CSS}"><script src="/static/js/map.abc123.js"></script></head><body>CH-4115</body></html>`,
      { 'Content-Type': 'text/html; charset=utf-8', 'X-SW-Principal': who },
    );
  }

  /** A client that records every telemetry message the worker posts. */
  function makeClient() {
    const seen = [];
    return { postMessage: (data) => seen.push(data), seen };
  }

  /** Telemetry events of `name` a client has seen. */
  function events(client, name) {
    return client.seen.filter((m) => m.type === 'pwa-telemetry' && m.event === name);
  }

  /**
   * Wrap the new cache's `put` so a test can fail, hang or count it. The
   * old caches are left alone — only writes into CACHE_VERSION go through.
   */
  function interceptPuts(stub, onPut) {
    const open = stub.open;
    stub.open = async (name) => {
      const cache = await open(name);
      if (name !== SHELL) return cache;
      const put = cache.put.bind(cache);
      return { ...cache, put: (request, response) => onPut(request, response, put) };
    };
    return stub;
  }

  /**
   * A sandbox switched to offline mode, so the activation's re-warm spends
   * nothing and the carry is all that runs.
   */
  async function offlineSw(caches, client, withCore) {
    const sw = loadSw({ caches, clients: client ? [client] : [], core: withCore ? core : null });
    await sw._hydrateNetworkMode();
    sw._forceOffline();
    return sw;
  }

  /**
   * Dispatch `activate` at the real listener; resolve once its waitUntil
   * and the settle it starts (the carry, then the reap) have both finished.
   */
  function activate(sw) {
    let promise = null;
    sw.__listeners.activate({
      waitUntil(value) {
        promise = value;
      },
    });
    return promise.then(() => sw._settleShell());
  }

  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    vi.useRealTimers();
    await resetDb();
  });

  it('carries a page, a sheet and a trip route with their stamps intact', async () => {
    const caches = makeCaches();
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(OLD, SHEET, stored('{"html":"x"}', { 'Content-Type': 'application/json' }));
    caches.seed(
      OLD,
      ROUTE,
      stored('{"route":"a"}', { 'Content-Type': 'application/json', 'X-SW-Principal': 'acct-a' }),
    );
    caches.seed(OLD, RATINGS, stored('{"ratings":1}', { 'Content-Type': 'application/json' }));
    const client = makeClient();
    const sw = await offlineSw(caches, client);

    await activate(sw);
    await flush();

    const shell = await caches.open(SHELL);
    const page = await shell.match(PAGE);
    expect(page.headers.get('X-SW-Principal')).toBe('acct-a');
    expect(page.headers.get('Content-Type')).toBe('text/html; charset=utf-8');
    expect(await (await shell.match(SHEET)).text()).toBe('{"html":"x"}');
    expect((await shell.match(ROUTE)).headers.get('X-SW-Principal')).toBe('acct-a');
    // A STATIC_PATHS feed is content, not an asset.
    expect(await shell.match(RATINGS)).toBeTruthy();
    // Complete, so the old cache is reaped.
    expect(caches.has(OLD)).toBe(false);
    const carried = events(client, 'pwa.sw.content_carried');
    expect(carried).toHaveLength(1);
    expect(carried[0].properties).toEqual({
      cache_version: SHELL,
      result: 'complete',
      copied: 4,
      failed: 0,
    });
  });

  it('carries a downloaded region sheet under its own key (SNOW-1312)', async () => {
    const regionSheet = `${ORIGIN}/partials/region-sheet/ch-4115/?d=2026-10-30`;
    const caches = makeCaches();
    caches.seed(OLD, regionSheet, stored('<p>sheet</p>', { 'Content-Type': 'text/html' }));
    const sw = await offlineSw(caches);

    await activate(sw);
    await flush();

    const carried = await (await caches.open(SHELL)).match(regionSheet);
    expect(await carried.text()).toBe('<p>sheet</p>');
    expect(carried.headers.get('X-SW-Principal')).toBeNull();
    expect(caches.has(OLD)).toBe(false);
  });

  it('carries a kept place sheet with its principal stamp (SNOW-1313)', async () => {
    const pinSheet = `${ORIGIN}/partials/place-sheet/favourite/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/?d=2026-10-30`;
    const caches = makeCaches();
    caches.seed(
      OLD,
      pinSheet,
      stored('<p>pin</p>', { 'Content-Type': 'text/html', 'X-SW-Principal': 'acct-a' }),
    );
    const sw = await offlineSw(caches);

    await activate(sw);
    await flush();

    const carried = await (await caches.open(SHELL)).match(pinSheet);
    expect(await carried.text()).toBe('<p>pin</p>');
    expect(carried.headers.get('X-SW-Principal')).toBe('acct-a');
    expect(caches.has(OLD)).toBe(false);
  });

  it.each([false, true])(
    "carries a page's own hashed assets and leaves an unreferenced one (core: %s)",
    async (withCore) => {
      const caches = makeCaches();
      caches.seed(OLD, PAGE, bulletinPage('acct-a'));
      caches.seed(OLD, PAGE_JS, stored('js', { 'Content-Type': 'text/javascript' }));
      caches.seed(OLD, PAGE_CSS, stored('css', { 'Content-Type': 'text/css' }));
      caches.seed(OLD, STALE_JS, stored('old js', { 'Content-Type': 'text/javascript' }));
      const sw = await offlineSw(caches, null, withCore);

      const result = await sw._carryShellContent();

      const shell = await caches.open(SHELL);
      expect(await shell.match(PAGE_JS)).toBeTruthy();
      expect(await shell.match(PAGE_CSS)).toBeTruthy();
      expect(await shell.match(STALE_JS)).toBeUndefined();
      expect(result).toMatchObject({ result: 'complete', copied: 3, skipped: 1, failed: 0 });
    },
  );

  it('leaves an old query copy of the map page, and its scripts, behind', async () => {
    // 30 Nov 2026, Hugo's phone: a /map/?… page saved before 5 Nov was
    // carried across every update, naming scripts that no longer exist.
    // An exact match is served ahead of the bare page, so that link opened
    // offline would have opened blank. The bare /map/ still carries.
    const mapCopy = `${ORIGIN}/map/?d=2026-11-01`;
    const offlineCopy = `${ORIGIN}/offline/?from=menu`;
    const bareMap = `${ORIGIN}/map/`;
    const html = (js) =>
      stored(`<html><script src="${js}"></script></html>`, {
        'Content-Type': 'text/html; charset=utf-8',
        'X-SW-Principal': 'acct-a',
      });
    const caches = makeCaches();
    caches.seed(OLD, mapCopy, html('/static/js/map.0ld999.js'));
    caches.seed(OLD, offlineCopy, html('/static/js/map.0ld999.js'));
    caches.seed(OLD, bareMap, html('/static/js/map.abc123.js'));
    caches.seed(OLD, STALE_JS, stored('old js', { 'Content-Type': 'text/javascript' }));
    caches.seed(OLD, PAGE_JS, stored('js', { 'Content-Type': 'text/javascript' }));
    // The new install's own /offline/, stamped for the same account.
    caches.seed(SHELL, `${ORIGIN}/offline/`, html('/static/js/map.abc123.js'));
    const sw = await offlineSw(caches);

    const result = await sw._carryShellContent();

    const shell = await caches.open(SHELL);
    expect(await shell.match(mapCopy)).toBeUndefined();
    expect(await shell.match(offlineCopy)).toBeUndefined();
    // Nothing carried names the old script any more, so it goes too.
    expect(await shell.match(STALE_JS)).toBeUndefined();
    expect(await shell.match(bareMap)).toBeTruthy();
    expect(await shell.match(PAGE_JS)).toBeTruthy();
    expect(result).toMatchObject({ result: 'complete', copied: 2, skipped: 3, failed: 0 });
  });

  it('keeps a query copy when the new cache holds the bare page for another account', async () => {
    // Codex, PR #1795: the new install's /map/ is signed out, so the old
    // signed-in /map/ is not carried (the new cache's copy wins). It must
    // not count as surviving, or the account's /map/?… goes with nothing
    // left to open.
    const mapCopy = `${ORIGIN}/map/?r=CH-4115`;
    const page = (principal) =>
      stored('<html></html>', {
        'Content-Type': 'text/html; charset=utf-8',
        'X-SW-Principal': principal,
      });
    const caches = makeCaches();
    caches.seed(OLD, mapCopy, page('acct-a'));
    caches.seed(OLD, `${ORIGIN}/map/`, page('acct-a'));
    caches.seed(SHELL, `${ORIGIN}/map/`, page('anonymous'));
    const sw = await offlineSw(caches);

    await sw._carryShellContent();

    const shell = await caches.open(SHELL);
    expect(await shell.match(mapCopy)).toBeTruthy();
    expect((await shell.match(`${ORIGIN}/map/`)).headers.get('X-SW-Principal')).toBe('anonymous');
  });

  it("keeps a query copy of the map page when no bare copy is this account's", async () => {
    // Codex, PR #1781: a shared /map/?… link opened signed in, with /map/
    // cached signed out. An offline activation re-warms nothing, so the
    // query copy is the account's last page to open, and it carries with
    // the scripts it names.
    const mapCopy = `${ORIGIN}/map/?r=CH-4115`;
    const caches = makeCaches();
    caches.seed(
      OLD,
      mapCopy,
      stored(`<html><script src="${STALE_JS}"></script></html>`, {
        'Content-Type': 'text/html; charset=utf-8',
        'X-SW-Principal': 'acct-a',
      }),
    );
    caches.seed(
      OLD,
      `${ORIGIN}/map/`,
      stored('<html></html>', {
        'Content-Type': 'text/html; charset=utf-8',
        'X-SW-Principal': 'anonymous',
      }),
    );
    caches.seed(OLD, STALE_JS, stored('old js', { 'Content-Type': 'text/javascript' }));
    const sw = await offlineSw(caches);

    const result = await sw._carryShellContent();

    const shell = await caches.open(SHELL);
    expect(await shell.match(mapCopy)).toBeTruthy();
    expect(await shell.match(STALE_JS)).toBeTruthy();
    expect(result).toMatchObject({ result: 'complete', copied: 3, failed: 0 });
  });

  it('never overwrites an entry the new install already wrote', async () => {
    const caches = makeCaches();
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(SHELL, PAGE, stored('new install', { 'Content-Type': 'text/html' }));
    const sw = await offlineSw(caches);

    await activate(sw);

    expect(await (await (await caches.open(SHELL)).match(PAGE)).text()).toBe('new install');
    expect(caches.has(OLD)).toBe(false);
  });

  it('keeps the old cache when one put fails, and the activation still resolves', async () => {
    const caches = interceptPuts(makeCaches(), (request, response, put) => {
      if (request.url === SHEET) return Promise.reject(new Error('disk said no'));
      return put(request, response);
    });
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(OLD, SHEET, stored('{"html":"x"}', { 'Content-Type': 'application/json' }));
    caches.seed(OLD, ROUTE, stored('{"route":"a"}', { 'X-SW-Principal': 'acct-a' }));
    const client = makeClient();
    const sw = await offlineSw(caches, client);

    await expect(activate(sw)).resolves.toBeUndefined();
    await flush();

    expect(caches.has(OLD)).toBe(true);
    // The other entries were still tried, and landed.
    const shell = await caches.open(SHELL);
    expect(await shell.match(PAGE)).toBeTruthy();
    expect(await shell.match(ROUTE)).toBeTruthy();
    expect(events(client, 'pwa.sw.activation_failed')).toHaveLength(0);
    expect(events(client, 'pwa.sw.content_carried')[0].properties).toMatchObject({
      result: 'incomplete',
      copied: 2,
      failed: 1,
    });
  });

  it('stops at a quota error and keeps the old cache', async () => {
    const puts = vi.fn(() => Promise.reject(new DOMException('full', 'QuotaExceededError')));
    const caches = interceptPuts(makeCaches(), puts);
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    caches.seed(OLD, ROUTE, stored('{"route":"a"}', { 'X-SW-Principal': 'acct-a' }));
    const sw = await offlineSw(caches);

    await activate(sw);

    // Every later write would fail the same way: the first one is the last.
    expect(puts).toHaveBeenCalledTimes(1);
    expect(caches.has(OLD)).toBe(true);
  });

  it('skips an entry put refuses outright, so the old caches are still reaped', async () => {
    // A TypeError is the entry itself being unstorable; it would fail on
    // every activation, and counting it a failure would keep the old
    // caches for ever.
    const caches = interceptPuts(makeCaches(), (request, response, put) => {
      if (request.url === SHEET) return Promise.reject(new TypeError('Vary: *'));
      return put(request, response);
    });
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(OLD, SHEET, stored('{"html":"x"}', { 'Content-Type': 'application/json' }));
    const client = makeClient();
    const sw = await offlineSw(caches, client);

    await activate(sw);
    await flush();

    expect(caches.has(OLD)).toBe(false);
    expect(await (await caches.open(SHELL)).match(PAGE)).toBeTruthy();
    expect(events(client, 'pwa.sw.content_carried')[0].properties).toMatchObject({
      result: 'complete',
      copied: 1,
      failed: 0,
    });
  });

  it('keeps every old cache on a timeout, and reaps only once a later carry completes', async () => {
    const gate = { hang: true };
    const caches = interceptPuts(makeCaches(), (request, response, put) =>
      gate.hang ? new Promise(() => {}) : put(request, response),
    );
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    caches.seed(OLDER, SHEET, stored('{"html":"x"}'));
    caches.seed('map-shell-v3', `${ORIGIN}/legacy/`, stored('legacy'));
    const sw = await offlineSw(caches);

    useTimersLeavingIndexedDb();
    const first = activate(sw);
    await vi.advanceTimersByTimeAsync(sw.SHELL_CARRY_BUDGET_MS + 1000);
    await first;
    vi.useRealTimers();

    expect(caches.has(OLD)).toBe(true);
    expect(caches.has(OLDER)).toBe(true);
    // The other reaps carry on as before.
    expect(caches.has('map-shell-v3')).toBe(false);

    gate.hang = false;
    await activate(sw);

    const shell = await caches.open(SHELL);
    expect(await shell.match(PAGE)).toBeTruthy();
    expect(await shell.match(SHEET)).toBeTruthy();
    expect(caches.has(OLD)).toBe(false);
    expect(caches.has(OLDER)).toBe(false);
  });

  it('carries the newest Date when two old caches hold the same url', async () => {
    const caches = makeCaches();
    // The older copy sits in the cache listed first, so enumeration order
    // alone would carry the wrong one.
    caches.seed(OLDER, SHEET, stored('{"html":"monday"}', { Date: 'Mon, 05 Jan 2026 08:00:00 GMT' }));
    caches.seed(OLD, SHEET, stored('{"html":"tuesday"}', { Date: 'Tue, 06 Jan 2026 08:00:00 GMT' }));
    // A copy with no Date loses to one that names a time, wherever it sits.
    caches.seed(OLDER, RATINGS, stored('{"dated":true}', { Date: 'Mon, 05 Jan 2026 08:00:00 GMT' }));
    caches.seed(OLD, RATINGS, stored('{"dated":false}'));
    const sw = await offlineSw(caches);

    await activate(sw);

    const shell = await caches.open(SHELL);
    expect(await (await shell.match(SHEET)).text()).toBe('{"html":"tuesday"}');
    expect(await (await shell.match(RATINGS)).text()).toBe('{"dated":true}');
  });

  it("still refuses a carried trip route to anyone but its principal", async () => {
    const caches = makeCaches();
    caches.seed(OLD, ROUTE, stored('{"route":"a"}', { 'X-SW-Principal': 'acct-a' }));
    await setStoredPrincipal('acct-a');
    const sw = await offlineSw(caches);
    await activate(sw);
    const request = { url: ROUTE, method: 'GET', mode: 'cors', destination: '' };

    expect((await sw._privateJsonNetworkFirst(request)).status).toBe(200);

    await setStoredPrincipal('acct-b');
    expect((await sw._privateJsonNetworkFirst(request)).status).toBe(504);
  });

  it('reports nothing when there is no old shell cache to carry from', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, PAGE, bulletinPage('acct-a'));
    const client = makeClient();
    const sw = await offlineSw(caches, client);

    await activate(sw);
    await flush();

    expect(events(client, 'pwa.sw.content_carried')).toHaveLength(0);
    expect(events(client, 'pwa.sw.activated')).toHaveLength(1);
  });

  it('still fails the activation on an error outside the carry', async () => {
    const caches = makeCaches();
    caches.keys = () => Promise.reject(new Error('storage gone'));
    const client = makeClient();
    const sw = await offlineSw(caches, client);

    await expect(activate(sw)).rejects.toThrow('storage gone');
    await flush();

    expect(events(client, 'pwa.sw.activation_failed')).toHaveLength(1);
  });

  /*
   * 1 Dec 2026. Every fetch made while a worker is `activating` waits for
   * the activation, a launch's navigation included, so a carry awaited
   * inside `activate` kept the iOS launch screen up for as long as it took
   * (one /map/ load on release 85 waited ~29 s for its first byte). The
   * activation now settles at once, the carry runs after it, and the read
   * paths find what it has not copied yet in the old cache.
   */
  it('settles the activation without waiting for the carry', async () => {
    const caches = interceptPuts(makeCaches(), () => new Promise(() => {}));
    caches.seed(OLD, PAGE, bulletinPage('acct-a'));
    const sw = await offlineSw(caches);
    let waited = null;
    sw.__listeners.activate({
      waitUntil(value) {
        waited = value;
      },
    });

    // The carry's puts never land, and the activation is done regardless.
    await expect(waited).resolves.toBeUndefined();
    expect(caches.has(OLD)).toBe(true);
  });

  it('answers a read from the old cache while the carry has not reached it', async () => {
    const caches = interceptPuts(makeCaches(), () => new Promise(() => {}));
    caches.seed(OLD, SHEET, stored('{"html":"downloaded"}', { 'Content-Type': 'application/json' }));
    const sw = await offlineSw(caches);
    sw.__listeners.activate({ waitUntil() {} });
    const request = { url: SHEET, method: 'GET', mode: 'cors', destination: '' };

    const response = await sw._publicJsonNetworkFirst(request);

    expect(response.status).toBe(200);
    expect(await response.text()).toBe('{"html":"downloaded"}');
  });

  it('answers an old query copy of a shell page only when no bare copy replaces it', async () => {
    const QUERY = `${ORIGIN}/map/?d=2026-01-06`;
    const caches = makeCaches();
    caches.seed(OLD, QUERY, bulletinPage('acct-a'));
    const sw = await offlineSw(caches);

    // The account's only saved page: answered, as the carry would carry it.
    expect(await (await sw._openShellCache()).match(QUERY)).toBeTruthy();

    // A bare copy for the same principal replaces it, as in the carry.
    caches.seed(OLD, `${ORIGIN}/map/`, bulletinPage('acct-a'));
    expect(await (await sw._openShellCache()).match(QUERY)).toBeUndefined();
  });

  it('never carries an old copy over one a read path wrote during the carry', async () => {
    const FRESH = '{"route":"fresh"}';
    let sw = null;
    let first = true;
    const caches = interceptPuts(makeCaches(), async (request, response, put) => {
      if (first) {
        // The carry has planned every entry; a network answer lands now.
        first = false;
        const shell = await sw._openShellCache();
        await shell.put(ROUTE, stored(FRESH, { 'X-SW-Principal': 'acct-a' }));
      }
      return put(request, response);
    });
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    caches.seed(OLD, ROUTE, stored('{"route":"old"}', { 'X-SW-Principal': 'acct-a' }));
    sw = await offlineSw(caches);

    await activate(sw);

    expect(await (await (await caches.open(SHELL)).match(ROUTE)).text()).toBe(FRESH);
  });

  it('keeps a revoked entry gone from every cache, even with the carry in flight', async () => {
    const gate = { release: null };
    const caches = interceptPuts(makeCaches(), (request, response, put) =>
      gate.release
        ? put(request, response)
        : new Promise((resolve) => {
            gate.release = () => resolve(put(request, response));
          }),
    );
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    caches.seed(OLD, ROUTE, stored('{"route":"a"}', { 'X-SW-Principal': 'acct-a' }));
    const sw = await offlineSw(caches);
    let activating = null;
    sw.__listeners.activate({
      waitUntil(value) {
        activating = value;
      },
    });
    await activating;
    while (!gate.release) await flush();

    // The server said 404: the read path drops the route mid-carry.
    const shell = await sw._openShellCache();
    expect(await shell.delete(ROUTE)).toBe(true);
    expect(await shell.match(ROUTE)).toBeUndefined();
    gate.release();
    await sw._settleShell();

    expect(await (await caches.open(SHELL)).match(ROUTE)).toBeUndefined();
    expect(await (await sw._openShellCache()).match(ROUTE)).toBeUndefined();
  });

  it('says it is settling while the carry runs, and not once it ends (SNOW-1558)', async () => {
    const gate = { release: null };
    const caches = interceptPuts(makeCaches(), (request, response, put) =>
      gate.release
        ? put(request, response)
        : new Promise((resolve) => {
            gate.release = () => resolve(put(request, response));
          }),
    );
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    const sw = await offlineSw(caches);
    /** Ask the worker the page's activation-check, and read its answer. */
    const ask = () =>
      new Promise((resolve) => {
        sw.__listeners.message({
          data: { type: 'activation-check' },
          ports: [{ postMessage: resolve }],
          waitUntil: () => {},
        });
      });
    let activating = null;
    sw.__listeners.activate({
      waitUntil(value) {
        activating = value;
      },
    });
    await activating;
    while (!gate.release) await flush();

    // The carry holds every event open meanwhile, so a new worker could
    // not activate: the offline suite waits on this before an update.
    expect(await ask()).toMatchObject({ warming: false, settling: true });
    gate.release();
    await sw._settleShell();

    expect(await ask()).toMatchObject({ warming: false, settling: false });
  });

  it('lists the old caches\' entries, so a path-wide drop reaches them', async () => {
    const caches = makeCaches();
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    caches.seed(SHELL, RATINGS, stored('{"ratings":1}'));
    const sw = await offlineSw(caches);

    const urls = (await (await sw._openShellCache()).keys()).map((entry) => entry.url);

    expect(urls).toEqual([RATINGS, SHEET]);
  });

  it('writes only to the new cache, and stops looking at the old once reaped', async () => {
    const caches = makeCaches();
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    const sw = await offlineSw(caches);

    await activate(sw);
    const shell = await sw._openShellCache();
    await shell.put(RATINGS, stored('{"ratings":1}'));

    expect(caches.has(OLD)).toBe(false);
    expect(await (await caches.open(SHELL)).match(RATINGS)).toBeTruthy();
    expect(await (await caches.open(SHELL)).match(SHEET)).toBeTruthy();
  });

  it('keeps the worker alive through a fetch that arrives during the carry', async () => {
    const gate = { release: null };
    const caches = interceptPuts(makeCaches(), (request, response, put) =>
      new Promise((resolve) => {
        gate.release = () => resolve(put(request, response));
      }),
    );
    caches.seed(OLD, SHEET, stored('{"html":"x"}'));
    const sw = await offlineSw(caches);
    let activating = null;
    sw.__listeners.activate({
      waitUntil(value) {
        activating = value;
      },
    });
    await activating;
    const extended = [];
    sw.__listeners.fetch({
      request: { url: `${ORIGIN}/static/js/map.abc123.js`, method: 'GET', mode: 'no-cors', destination: 'script' },
      clientId: '',
      respondWith() {},
      waitUntil(value) {
        extended.push(value);
      },
    });

    expect(extended).toHaveLength(1);
    await flush();
    gate.release();
    await extended[0];
    expect(caches.has(OLD)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// A warmed sheet's weather icons are warmed and carried with it
// ---------------------------------------------------------------------------

describe("a sheet's weather icons travel with the sheet", () => {
  /*
   * A resort's place sheet, a region sheet and a weather sheet draw their
   * forecast with `<img src>` icons. The warm fetched the sheet and nothing
   * it drew, and the carry left every icon behind on a deploy as an asset no
   * carried page named — so a downloaded resort opened offline with a
   * broken image in every forecast cell.
   */
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const OLD = 'snowdesk-shell-old1';
  const DAY = '2026-11-04';
  const RESORT = `/partials/place-sheet/resort/verbier/?d=${DAY}`;
  const RESORT_KEY = `${ORIGIN}${RESORT}`;
  const WEATHER = `/api/weather/Ab3dE_fGh1J/detail/?date=${DAY}`;
  const CLOUDY = `${ORIGIN}/static/icons/weather/snowdesk/cloudy.5116082a471d.svg`;
  const SNOW = `${ORIGIN}/static/icons/weather/snowdesk/light_snow.5090dacbc1f8.svg`;
  const OLD_ICON = `${ORIGIN}/static/icons/weather/snowdesk/cloudy.0ld000000000.svg`;
  const SHEET_HTML = [
    '<section>',
    `<img src="${CLOUDY.replace(ORIGIN, '')}" alt="">`,
    `<img\n    src="${CLOUDY.replace(ORIGIN, '')}"\n    alt="">`,
    `<img src="${SNOW}" alt="">`,
    '<img src="https://cdn.example/elsewhere.svg" alt="">',
    '<link rel="icon" href="/static/favicon.svg">',
    '</section>',
  ].join('\n');

  /** The server: each sheet draws two icons; every icon is an SVG. */
  function server(seen, opts = {}) {
    return vi.fn(async (input) => {
      const url = typeof input === 'string' ? input : input.url;
      if (seen) seen.push(url);
      if (url.includes('/partials/')) {
        return basicResponse(SHEET_HTML, {
          headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'private, max-age=600' },
        });
      }
      if (url.includes('/api/weather/')) {
        return basicResponse(JSON.stringify({ html: SHEET_HTML }), {
          headers: { 'Content-Type': 'application/json' },
        });
      }
      if (opts.iconStatus) return basicResponse('nope', { status: opts.iconStatus });
      return basicResponse('<svg/>', { headers: { 'Content-Type': 'image/svg+xml' } });
    });
  }

  beforeEach(async () => {
    await resetDb();
  });

  afterEach(async () => {
    await resetDb();
  });

  it('names the same-origin images a sheet draws, once each', () => {
    const sw = loadSw();

    expect(sw._pageImages(SHEET_HTML)).toEqual([CLOUDY, SNOW]);
  });

  it('leaves the boot contract alone: icons are not shell subresources', () => {
    const sw = loadSw();

    expect(sw._shellSubresources(SHEET_HTML)).toEqual([]);
  });

  it("names the intro's stills: its <img src> and the loop's poster, never the loop", () => {
    // SNOW-1729: the map page's first-launch intro (_map_intro.html).
    const sw = loadSw();
    const intro = [
      '<img class="map-intro-hero" src="/static/img/intro/hero.0a1b2c3d.webp" alt="">',
      '<img src="/static/img/intro/bulletins.0a1b2c3d.webp" alt="">',
      '<video data-intro-loop poster="/static/img/intro/weather-map.0a1b2c3d.webp" muted loop>',
      '<source src="/static/img/intro/weather.0a1b2c3d.mp4" type="video/mp4">',
      '</video>',
    ].join('\n');

    expect(sw._pageImages(intro)).toEqual([
      `${ORIGIN}/static/img/intro/hero.0a1b2c3d.webp`,
      `${ORIGIN}/static/img/intro/bulletins.0a1b2c3d.webp`,
      `${ORIGIN}/static/img/intro/weather-map.0a1b2c3d.webp`,
    ]);
  });

  it("leaves the intro's loop out of the static shell, so it is never cached", () => {
    for (const withCore of [true, false]) {
      const sw = loadSw(withCore ? { core } : {});
      const get = (url) => sw._classifySync(
        { url, method: 'GET', mode: 'no-cors', destination: 'video' },
        new URL(url),
      );

      expect(get(`${ORIGIN}/static/img/intro/weather.0a1b2c3d.mp4`)).toBe('network');
      expect(get(`${ORIGIN}/static/img/intro/weather-map.0a1b2c3d.webp`)).toBe('static');
    }
  });

  it('caps what one sheet can send the worker after', () => {
    const sw = loadSw();
    const many = Array.from(
      { length: sw.PAGE_IMAGE_LIMIT + 10 },
      (_unused, i) => `<img src="/static/icons/i-${i}.svg">`,
    ).join('');

    expect(sw._pageImages(many)).toHaveLength(sw.PAGE_IMAGE_LIMIT);
  });

  it.each([false, true])('warms a resort sheet with its icons (core: %s)', async (withCore) => {
    const caches = makeCaches();
    const seen = [];
    const sw = loadSw({ caches, fetch: server(seen), core: withCore ? core : null });

    const result = await sw._warmCache([RESORT]);

    expect(result).toMatchObject({ ok: 1, failed: 0 });
    const shell = await caches.open(SHELL);
    expect(await shell.match(RESORT_KEY)).toBeTruthy();
    expect(await shell.match(CLOUDY)).toBeTruthy();
    expect(await shell.match(SNOW)).toBeTruthy();
    expect(seen).not.toContain('https://cdn.example/elsewhere.svg');
  });

  it("warms a weather sheet's icons out of its JSON", async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: server() });

    expect(await sw._warmCache([WEATHER])).toMatchObject({ ok: 1, failed: 0 });

    const shell = await caches.open(SHELL);
    expect(await shell.match(CLOUDY)).toBeTruthy();
    expect(await shell.match(SNOW)).toBeTruthy();
  });

  it('fetches each icon once across the sheets of an area', async () => {
    const seen = [];
    const sw = loadSw({ fetch: server(seen) });

    await sw._warmCache([RESORT]);
    await sw._warmCache([WEATHER, `/partials/region-sheet/ch-4115/?d=${DAY}`]);

    expect(seen.filter((url) => url === CLOUDY)).toHaveLength(1);
    expect(seen.filter((url) => url === SNOW)).toHaveLength(1);
  });

  it('never fails the sheet over an icon that will not land', async () => {
    const caches = makeCaches();
    const sw = loadSw({ caches, fetch: server(null, { iconStatus: 404 }) });

    expect(await sw._warmCache([RESORT])).toMatchObject({ ok: 1, failed: 0 });
    expect(await (await caches.open(SHELL)).match(CLOUDY)).toBeUndefined();
  });

  it('reads no feed body looking for images', async () => {
    const sw = loadSw();
    const feed = basicResponse('{"html":"<img src=\\"/static/x.svg\\">"}', {
      headers: { 'Content-Type': 'application/json' },
    });

    expect(await sw._drawnHtml(new URL(`${ORIGIN}/api/ratings/?d=${DAY}`), feed)).toBe('');
  });

  it.each([false, true])(
    'carries the icons a carried sheet draws, and leaves an unreferenced one (core: %s)',
    async (withCore) => {
      const caches = makeCaches();
      caches.seed(
        OLD,
        RESORT_KEY,
        new Response(`<section><img src="${CLOUDY}"></section>`, {
          headers: { 'Content-Type': 'text/html; charset=utf-8' },
        }),
      );
      caches.seed(
        OLD,
        `${ORIGIN}${WEATHER}`,
        new Response(JSON.stringify({ html: `<img src="${SNOW}">` }), {
          headers: { 'Content-Type': 'application/json' },
        }),
      );
      for (const icon of [CLOUDY, SNOW, OLD_ICON]) {
        caches.seed(OLD, icon, new Response('<svg/>', { headers: { 'Content-Type': 'image/svg+xml' } }));
      }
      const sw = loadSw({ caches, core: withCore ? core : null });

      const result = await sw._carryShellContent();

      const shell = await caches.open(SHELL);
      expect(await shell.match(CLOUDY)).toBeTruthy();
      expect(await shell.match(SNOW)).toBeTruthy();
      expect(await shell.match(OLD_ICON)).toBeUndefined();
      expect(result).toMatchObject({ result: 'complete', copied: 4, skipped: 1, failed: 0 });
    },
  );
});

// SNOW-1460: the winter map past the border draws OpenFreeMap's tiles
// through osmclip://, whose worker fetches the TileJSON and the tiles. Both
// are cross-origin GETs on the origin map.js seeds, so they take the
// existing basemap rule, and the tile counts towards the tile cap.
describe('OpenFreeMap fetches from the osmclip:// worker (SNOW-1460)', () => {
  const OFM = 'https://tiles.openfreemap.org';
  const TILEJSON = `${OFM}/planet`;
  const TILE = `${OFM}/planet/20261101_080013_pt/10/533/358.pbf`;

  it('classifies the TileJSON and the tile as basemap once the origin is registered', async () => {
    await resetDb();
    const sw = loadSw();
    expect(await sw._classifyCrossOriginGet(new URL(TILE))).toBe('network');
    sw.__listeners.message({ data: { type: 'register-basemap-origins', origins: [OFM] } });
    expect(await sw._classifyCrossOriginGet(new URL(TILEJSON))).toBe('basemap');
    expect(await sw._classifyCrossOriginGet(new URL(TILE))).toBe('basemap');
    expect(self.pwaBasemapCacheCore.isTileShapedURL(TILE)).toBe(true);
    expect(self.pwaBasemapCacheCore.isTileShapedURL(TILEJSON)).toBe(false);
  });
});

// ---------------------------------------------------------------------------
// SNOW-1507 — a tapped alert opens the map's Today card when the map is open
// ---------------------------------------------------------------------------

describe('notificationclick', () => {
  /**
   * Fire the real ``notificationclick`` listener and resolve what it holds
   * the event open for.
   *
   * @param {object} sw The loaded worker.
   * @param {string} url The notification's target.
   */
  async function tap(sw, url) {
    let held;
    const close = vi.fn();
    sw.__listeners.notificationclick({
      notification: { close, data: { url } },
      waitUntil: (promise) => {
        held = promise;
      },
    });
    await held;
    expect(close).toHaveBeenCalledOnce();
  }

  /** A window client on ``path``, recording what it is sent. */
  function windowClient(path) {
    const seen = [];
    const client = {
      url: `${ORIGIN}${path}`,
      postMessage: (data) => seen.push(data),
      seen,
      focus: vi.fn(() => Promise.resolve(client)),
    };
    return client;
  }

  it('focuses the open map and asks it to open Today', async () => {
    const map = windowClient('/map/');
    const openWindow = vi.fn(() => Promise.resolve(null));
    const sw = loadSw({ clients: [windowClient('/resorts/'), map], openWindow });

    await tap(sw, '/today/');

    expect(map.focus).toHaveBeenCalledOnce();
    expect(map.seen).toContainEqual({ type: 'open-today' });
    expect(openWindow).not.toHaveBeenCalled();
  });

  it('opens the Today page when no map is open', async () => {
    const other = windowClient('/resorts/');
    const openWindow = vi.fn(() => Promise.resolve(null));
    const sw = loadSw({ clients: [other], openWindow });

    await tap(sw, '/today/');

    expect(openWindow).toHaveBeenCalledWith('/today/');
    expect(other.focus).not.toHaveBeenCalled();
    expect(other.seen).not.toContainEqual({ type: 'open-today' });
  });

  it('leaves a notification for another page to that page', async () => {
    const map = windowClient('/map/');
    const openWindow = vi.fn(() => Promise.resolve(null));
    const sw = loadSw({ clients: [map], openWindow });

    await tap(sw, '/ch-4115/');

    expect(map.seen).not.toContainEqual({ type: 'open-today' });
    expect(openWindow).toHaveBeenCalledWith('/ch-4115/');
  });
});

describe('the danger ratings are read network-first (SNOW-1704)', () => {
  // 20 Dec 2026: a browser that had used the map the day before opened today
  // with outlines and weather but no danger colours, until a hard refresh.
  // Both ratings feeds were read stale-while-revalidate: the dated one held
  // the `{}` the server sends before a day's bulletin is out, and the season
  // one (`?country=` alone) names no day, so yesterday's copy had no today.
  const SHELL = 'snowdesk-shell-UNSUBSTITUTED';
  const DAY = '2026-12-20';
  const DATED = `${ORIGIN}/api/ratings/?d=${DAY}&country=ch`;
  const SEASON = `${ORIGIN}/api/ratings/?country=ch`;
  const SUBDIVISIONS = `${ORIGIN}/api/rating-subdivisions/?d=${DAY}&country=ch`;
  const TODAY = JSON.stringify({ [DAY]: { 'CH-1111': 2 } });

  /** A plain same-origin fetch, as map_shared.js makes. */
  function jsonRequest(url) {
    return { url, method: 'GET', mode: 'cors', destination: '' };
  }

  /** A sandbox whose network answers `answer()` until it is switched off. */
  function switchableSw(caches, answer) {
    const state = { online: true };
    const fetchSpy = vi.fn(async () => {
      if (!state.online) throw new TypeError('Failed to fetch');
      return basicResponse(answer(), { headers: { 'Content-Type': 'application/json' } });
    });
    const sw = loadSw({ caches, fetch: fetchSpy });
    return { sw, state, fetchSpy };
  }

  /** What the shell cache holds for `url`, as text, or null. */
  async function stored(caches, url) {
    const hit = await (await caches.open(SHELL)).match(url);
    return hit ? hit.text() : null;
  }

  /** Dispatch one fetch event at the real listener; resolve its answer. */
  function dispatchFetch(sw, request) {
    let promise = null;
    sw.__listeners.fetch({
      request,
      clientId: '',
      respondWith(value) {
        promise = value;
      },
    });
    return promise;
  }

  beforeEach(async () => {
    await resetDb();
  });

  it('answers a dated feed from the network over a stale empty entry, and replaces it', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, DATED, basicResponse('{}'));
    const { sw } = switchableSw(caches, () => TODAY);

    const response = await dispatchFetch(sw, jsonRequest(DATED));
    await flush();

    expect(await response.text()).toBe(TODAY);
    expect(response.headers.get('X-SW-Cache')).toBeNull();
    expect(await stored(caches, DATED)).toBe(TODAY);
  });

  it("answers the season feed from the network over yesterday's copy", async () => {
    const caches = makeCaches();
    const yesterday = JSON.stringify({ '2026-12-19': { 'CH-1111': 3 } });
    const season = JSON.stringify({ '2026-12-19': { 'CH-1111': 3 }, [DAY]: { 'CH-1111': 2 } });
    caches.seed(SHELL, SEASON, basicResponse(yesterday));
    const { sw } = switchableSw(caches, () => season);

    const response = await dispatchFetch(sw, jsonRequest(SEASON));
    await flush();

    expect(await response.text()).toBe(season);
    expect(await stored(caches, SEASON)).toBe(season);
  });

  it('routes the sub-levels the same way', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, SUBDIVISIONS, basicResponse('{"old":1}'));
    const { sw } = switchableSw(caches, () => JSON.stringify({ [DAY]: { 'CH-1111': '+' } }));

    const response = await dispatchFetch(sw, jsonRequest(SUBDIVISIONS));

    expect(JSON.parse(await response.text())[DAY]['CH-1111']).toBe('+');
  });

  it('falls back to the stored entry when the fetch fails', async () => {
    const caches = makeCaches();
    const { sw, state } = switchableSw(caches, () => TODAY);
    await sw._ratingsNetworkFirst(jsonRequest(DATED));
    await flush();
    state.online = false;

    const offline = await sw._ratingsNetworkFirst(jsonRequest(DATED));

    expect(offline.status).toBe(200);
    expect(await offline.text()).toBe(TODAY);
    expect(offline.headers.get('X-SW-Cache')).toBe('hit');
  });

  it('answers a server error with the stored entry, and passes it through with none', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, DATED, basicResponse(TODAY));
    const sw = loadSw({ caches, fetch: async () => basicResponse('down', { status: 503 }) });

    const hit = await sw._ratingsNetworkFirst(jsonRequest(DATED));
    const miss = await sw._ratingsNetworkFirst(jsonRequest(SEASON));

    expect(await hit.text()).toBe(TODAY);
    expect(hit.headers.get('X-SW-Cache')).toBe('hit');
    expect(miss.status).toBe(503);
  });

  it('reads only the cache in offline mode, and answers 504 on a miss', async () => {
    const caches = makeCaches();
    caches.seed(SHELL, DATED, basicResponse(TODAY));
    const { sw, fetchSpy } = switchableSw(caches, () => TODAY);
    await sw._hydrateNetworkMode();
    sw._forceOffline();

    const hit = await sw._ratingsNetworkFirst(jsonRequest(DATED));
    const miss = await sw._ratingsNetworkFirst(jsonRequest(SEASON));

    expect(await hit.text()).toBe(TODAY);
    expect(hit.headers.get('X-SW-Cache')).toBe('hit');
    expect(miss.status).toBe(504);
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it.each([['{}'], [JSON.stringify({ [DAY]: {} })], [JSON.stringify({ '2026-12-19': { 'CH-1111': 3 } })]])(
    'hands the page a dated answer with nothing for its day (%s) but never stores it',
    async (empty) => {
      const caches = makeCaches();
      caches.seed(SHELL, DATED, basicResponse(TODAY));
      const { sw } = switchableSw(caches, () => empty);

      const response = await sw._ratingsNetworkFirst(jsonRequest(DATED));
      await flush();

      expect(await response.text()).toBe(empty);
      expect(await stored(caches, DATED)).toBe(TODAY);
    },
  );

  it('stores a sub-level day with no sub-levels, which is a true empty', async () => {
    const caches = makeCaches();
    const none = JSON.stringify({ [DAY]: {} });
    const { sw } = switchableSw(caches, () => none);

    await sw._ratingsNetworkFirst(jsonRequest(SUBDIVISIONS));
    await flush();

    expect(await stored(caches, SUBDIVISIONS)).toBe(none);
  });

  it('judges only a dated /api/ratings/ answer', async () => {
    const sw = loadSw();
    const lacks = (url, body) => sw._ratingsAnswerLacksItsDay(new URL(url), basicResponse(body));

    expect(await lacks(DATED, '{}')).toBe(true);
    expect(await lacks(DATED, TODAY)).toBe(false);
    expect(await lacks(SEASON, '{}')).toBe(false);
    expect(await lacks(SUBDIVISIONS, '{}')).toBe(false);
    expect(await lacks(`${DATED}&d=2026-12-21`, '{}')).toBe(false);
    expect(await lacks(DATED, 'not json')).toBe(false);
  });

  it("keeps the shell re-warm from storing a day's ratings before its bulletin is out", async () => {
    const caches = makeCaches();
    const html = `<div id="season-scrubber" data-today="${DAY}"></div>`;
    const sw = loadSw({
      caches,
      fetch: async (url) => basicResponse(String(url).includes('/api/ratings/?d=') ? '{}' : '{"ok":1}'),
    });

    await sw._warmShellFeeds(html, await caches.open(SHELL));

    expect(await stored(caches, DATED)).toBeNull();
    expect(await stored(caches, SEASON)).toBe('{"ok":1}');
  });

  it('leaves the other static feeds stale-while-revalidate', async () => {
    const caches = makeCaches();
    const regions = `${ORIGIN}/api/regions.geojson?country=ch`;
    const cachedBody = JSON.stringify({ type: 'FeatureCollection', features: [{ id: 1 }] });
    caches.seed(SHELL, regions, basicResponse(cachedBody));
    const { sw } = switchableSw(caches, () => '{"type":"FeatureCollection","features":[{"id":2}]}');

    const response = await dispatchFetch(sw, jsonRequest(regions));

    expect(await response.text()).toBe(cachedBody);
    expect(response.headers.get('X-SW-Cache')).toBe('hit');
  });
});
