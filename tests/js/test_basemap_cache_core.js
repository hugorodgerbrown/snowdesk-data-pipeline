/*
 * tests/js/test_basemap_cache_core.js — Vitest unit tests for
 * static/js/basemap_cache_core.js (SNOW-496).
 *
 * Covers the classification + eviction assertions moved out of
 * tests/e2e/test_offline_basemap_cache.py's ``evaluate()`` calls. That file
 * kept what genuinely needed a real activated service worker + real
 * CacheStorage — serving, meta:app hydration, the message race, and the
 * map.js registration wiring — and SNOW-649 retired it, so those four have
 * no automated coverage now. Serving against real tiles has none either
 * since the offline suite was removed (23 Dec 2026).
 *
 * ``basemap_cache_core.js`` is a plain IIFE that assigns a frozen
 * ``self.pwaBasemapCacheCore`` — jsdom's global is ``window``, which is also
 * ``self`` in a window context, so importing it for side effects is enough
 * (no service-worker environment needed; nothing here touches
 * ``self.location`` or IndexedDB).
 */

import { describe, expect, it } from 'vitest';

import '../../static/js/basemap_cache_core.js';

const core = self.pwaBasemapCacheCore;

const STATIC_PATHS = new Set(['/api/ratings/', '/api/regions.geojson']);
const STATIC_SHELL_EXTENSIONS = new Set(['.css', '.js', '.svg', '.png', '.woff2']);
const SELF_ORIGIN = 'https://snowdesk.example';

function req(method, mode, destination) {
  return { method: method || 'GET', mode: mode || 'no-cors', destination: destination || '' };
}

describe('classifySync', () => {
  it('classifies a non-GET request as network regardless of origin', () => {
    const url = new URL('https://snowdesk.example/api/whatever', SELF_ORIGIN);
    const result = core.classifySync(
      req('POST'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('network');
  });

  it('returns null for a cross-origin GET (caller must decide separately)', () => {
    const url = new URL('https://tiles.example.com/style.json');
    const result = core.classifySync(
      req('GET'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBeNull();
  });

  it('classifies a navigation request as navigate', () => {
    const url = new URL('/ch-4115/martigny-verbier/2026-04-08/', SELF_ORIGIN);
    const result = core.classifySync(
      req('GET', 'navigate'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('navigate');
  });

  it('classifies a document-destination request as navigate even without mode navigate', () => {
    const url = new URL('/some-page/', SELF_ORIGIN);
    const result = core.classifySync(
      req('GET', 'same-origin', 'document'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('navigate');
  });

  it('classifies a same-origin STATIC_PATHS entry as static', () => {
    const url = new URL('/api/ratings/?country=ch&d=2026-04-08', SELF_ORIGIN);
    const result = core.classifySync(
      req('GET'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('static');
  });

  it('classifies a same-origin static-shell extension as static', () => {
    const url = new URL('/static/js/map.js', SELF_ORIGIN);
    const result = core.classifySync(
      req('GET'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('static');
  });

  it('classifies a same-origin, non-static-path, non-shell-extension GET as network', () => {
    // Generic /api/* JSON — must stay fresh (bulletins, calendar partials).
    const url = new URL('/api/regions/ch-4115/', SELF_ORIGIN);
    const result = core.classifySync(
      req('GET'),
      url,
      SELF_ORIGIN,
      STATIC_PATHS,
      STATIC_SHELL_EXTENSIONS,
    );
    expect(result).toBe('network');
  });
});

describe('classifySync — the SNOW-965 JSON classes', () => {
  const classify = (path, method, extensions) =>
    core.classifySync(
      req(method || 'GET'),
      new URL(path, SELF_ORIGIN),
      SELF_ORIGIN,
      STATIC_PATHS,
      extensions || STATIC_SHELL_EXTENSIONS,
    );

  it("classifies a trip's uuid-addressed route as private-json", () => {
    expect(classify('/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson')).toBe(
      'private-json',
    );
  });

  it('is decided ahead of the extension checks', () => {
    // A `.geojson` in the static set must still not claim a private route.
    const withGeojson = new Set([...STATIC_SHELL_EXTENSIONS, '.geojson']);
    expect(
      classify('/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson', 'GET', withGeojson),
    ).toBe('private-json');
  });

  it('classifies a weather sheet as public-json, dated or not', () => {
    expect(classify('/api/weather/Ab3dE_fGh1J/detail/')).toBe('public-json');
    expect(classify('/api/weather/Ab3dE_fGh1J/detail/?date=2026-01-06')).toBe('public-json');
  });

  it('classifies the problem-terrain feed as public-json (SNOW-1379)', () => {
    // Dated, account-free and the same for every reader, as /api/ratings/.
    expect(classify('/api/problem-terrain/?d=2026-01-06')).toBe('public-json');
    expect(classify('/api/problem-terrain/')).toBe('public-json');
    expect(classify('/api/problem-terrain/?d=2026-01-06', 'POST')).toBe('network');
    expect(classify('/api/problem-terrain/extra/')).toBe('network');
  });

  it('classifies the SAC tours feed and each tour\'s files as public-json (SNOW-1417)', () => {
    // A download warms them, and the tours layer reads them back offline.
    const tour = '/routes/ski-tours/0b6f3c1e-8a2d-4c5e-9f10-1a2b3c4d5e6f';
    expect(classify('/api/ski-tours.geojson?bbox=7,46,7.25,46.2')).toBe('public-json');
    expect(classify('/api/ski-tours.geojson?overview=1')).toBe('public-json');
    expect(classify(`${tour}/feature.json`)).toBe('public-json');
    expect(classify(`${tour}/terrain.json`)).toBe('public-json');
    expect(classify(`${tour}/feature.json`, 'POST')).toBe('network');
    expect(classify('/routes/ski-tours/not-a-uuid/feature.json')).toBe('network');
    expect(classify(`${tour}/claim/`)).toBe('network');
    expect(classify('/api/ski-tours.geojson/extra')).toBe('network');
  });

  it("classifies the map's region sheet as public-partial (SNOW-1312)", () => {
    expect(classify('/partials/region-sheet/ch-4115/?d=2026-01-06&r=1')).toBe('public-partial');
    expect(classify('/partials/region-sheet/AT-07-14-01/')).toBe('public-partial');
  });

  it("classifies a saved pin's place sheet as private-partial (SNOW-1313)", () => {
    const uuid = '2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11';
    expect(classify(`/partials/place-sheet/favourite/${uuid}/?d=2026-10-30`)).toBe('private-partial');
    expect(classify(`/partials/place-sheet/favourite/${uuid.toUpperCase()}/`)).toBe('private-partial');
    expect(classify(`/partials/place-sheet/favourite/${uuid}/`, 'POST')).toBe('network');
    expect(classify(`/partials/place-sheet/favourite/${uuid}/extra/`)).toBe('network');
  });

  it("classifies a resort's place sheet as public-partial (SNOW-1318)", () => {
    // Its body reads no request.user: the Save star is painted on the device.
    expect(classify('/partials/place-sheet/resort/verbier/?d=2026-01-06')).toBe('public-partial');
    expect(classify('/partials/place-sheet/resort/saas-fee_2/')).toBe('public-partial');
    expect(classify('/partials/place-sheet/resort/verbier/', 'POST')).toBe('network');
    expect(classify('/partials/place-sheet/resort/verbier/extra/')).toBe('network');
    expect(classify('/partials/place-sheet/resort/')).toBe('network');
  });

  it('leaves every other fragment network-only (SNOW-1312)', () => {
    expect(classify('/partials/place-sheet/abc123/?d=2026-01-06')).toBe('network');
    expect(classify('/partials/region-sheet/wp-login/')).toBe('network');
    expect(classify('/partials/region-sheet/ch-4115/extra/')).toBe('network');
    expect(classify('/partials/region-sheet/ch-4115/', 'POST')).toBe('network');
  });

  it('leaves the share-token route, area-items and the legacy sheet alone', () => {
    // The token route is no-store and per-recipient; area-items is private
    // and never cached; the integer sheet is a 301.
    expect(classify('/trips/s/some-token/route.geojson')).toBe('network');
    expect(classify('/api/area-items/?bbox=7,46,8,47')).toBe('network');
    expect(classify('/api/weather/1234/detail/')).toBe('network');
  });

  it('never classifies a write as either', () => {
    expect(classify('/trips/2f1c0b7e-4b7a-4c39-9a51-0d6c1f0e9a11/route.geojson', 'POST')).toBe(
      'network',
    );
  });
});

describe('isBasemapOrigin', () => {
  it('is true when the origin is in the allowlist', () => {
    const origins = new Set(['https://tiles.example.com']);
    expect(core.isBasemapOrigin(new URL('https://tiles.example.com/style.json'), origins)).toBe(
      true,
    );
  });

  it('is false when the origin is not in the allowlist', () => {
    const origins = new Set(['https://tiles.example.com']);
    expect(core.isBasemapOrigin(new URL('https://other.example.com/style.json'), origins)).toBe(
      false,
    );
  });

  it('is false for an empty allowlist', () => {
    expect(core.isBasemapOrigin(new URL('https://tiles.example.com/style.json'), new Set())).toBe(
      false,
    );
  });
});

describe('shouldPersist', () => {
  const IMMUTABLE_ONLY_PATHS = new Set(['/api/bulletin-groupings.geojson']);

  function res(cacheControl) {
    return { headers: new Headers(cacheControl ? { 'Cache-Control': cacheControl } : {}) };
  }

  it('is true for a path outside immutableOnlyPaths regardless of Cache-Control', () => {
    const url = new URL('/api/ratings/?d=2026-04-08', SELF_ORIGIN);
    expect(core.shouldPersist(url, res('public, max-age=300'), IMMUTABLE_ONLY_PATHS)).toBe(true);
  });

  it('is false for a gated path whose response carries no immutable token', () => {
    const url = new URL('/api/bulletin-groupings.geojson?d=2026-04-08', SELF_ORIGIN);
    expect(core.shouldPersist(url, res('public, max-age=300'), IMMUTABLE_ONLY_PATHS)).toBe(false);
  });

  it('is false for a gated path with no Cache-Control header at all', () => {
    const url = new URL('/api/bulletin-groupings.geojson?d=2026-04-08', SELF_ORIGIN);
    expect(core.shouldPersist(url, res(null), IMMUTABLE_ONLY_PATHS)).toBe(false);
  });

  it('is true for a gated path whose response declares itself immutable', () => {
    const url = new URL('/api/bulletin-groupings.geojson?d=2025-12-01', SELF_ORIGIN);
    expect(
      core.shouldPersist(url, res('public, max-age=604800, immutable'), IMMUTABLE_ONLY_PATHS),
    ).toBe(true);
  });

  it('matches the immutable token case-insensitively', () => {
    const url = new URL('/api/bulletin-groupings.geojson?d=2025-12-01', SELF_ORIGIN);
    expect(
      core.shouldPersist(url, res('Public, Max-Age=604800, IMMUTABLE'), IMMUTABLE_ONLY_PATHS),
    ).toBe(true);
  });
});

describe('trimCache', () => {
  /**
   * A minimal in-file fake implementing just the ``Cache`` surface
   * ``trimCache`` uses: ``keys()`` (insertion order) and ``delete(key)``.
   */
  function fakeCache(initialKeys) {
    const store = [...initialKeys];
    return {
      keys: async () => [...store],
      delete: async (key) => {
        const idx = store.indexOf(key);
        if (idx === -1) return false;
        store.splice(idx, 1);
        return true;
      },
      _remaining: () => [...store],
    };
  }

  it('does nothing when the cache is at or under the max', () => {
    const cache = fakeCache(['a', 'b', 'c']);
    return core.trimCache(cache, 3).then(() => {
      expect(cache._remaining()).toEqual(['a', 'b', 'c']);
    });
  });

  it('deletes the oldest entries first down to max', async () => {
    const cache = fakeCache(['a', 'b', 'c', 'd', 'e']);
    await core.trimCache(cache, 2);
    expect(cache._remaining()).toEqual(['d', 'e']);
  });

  it('is a no-op on an already-empty cache', async () => {
    const cache = fakeCache([]);
    await core.trimCache(cache, 10);
    expect(cache._remaining()).toEqual([]);
  });

  /*
   * SNOW-1060 — the passive basemap trim counts and evicts tiles only.
   * ``Cache.keys()`` yields ``Request`` objects, so these keys are
   * ``{url}`` objects rather than the bare strings above.
   */
  const STYLE = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json';
  const TILEJSON = 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json';
  const SPRITE_BASE = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/sprite';
  const SPRITES = ['.json', '.png', '@2x.json', '@2x.png'].map((s) => SPRITE_BASE + s);
  const GLYPHS = ['0-255', '256-511', '8192-8447'].map(
    (r) => `https://vectortiles.geo.admin.ch/fonts/Frutiger%20Neue%20Regular/${r}.pbf`,
  );
  const DOCUMENTS = [STYLE, TILEJSON, ...SPRITES, ...GLYPHS];

  function tiles(count) {
    return Array.from(
      { length: count },
      (_, i) => `https://vectortiles0.geo.admin.ch/tiles/base.vt/14/${8500 + i}/5800.pbf`,
    );
  }

  function asRequests(urls) {
    return urls.map((url) => ({ url }));
  }

  function remainingUrls(cache) {
    return cache._remaining().map((key) => key.url);
  }

  const TILES_ONLY = { isEvictable: core.isTileShapedURL, maxOther: 200 };

  it('evicts the oldest tiles and keeps every document that came before them', async () => {
    // The bug: the documents are fetched once per map load, so they are
    // the OLDEST entries — exactly what a whole-cache FIFO deletes first.
    const tileUrls = tiles(610);
    const cache = fakeCache(asRequests([...DOCUMENTS, ...tileUrls]));
    await core.trimCache(cache, 600, TILES_ONLY);
    expect(remainingUrls(cache)).toEqual([...DOCUMENTS, ...tileUrls.slice(10)]);
  });

  it('deletes nothing while the tiles are under the cap, documents included', async () => {
    // 595 tiles + 10 documents is 605 entries — over 600 by the old count,
    // under it by the new one.
    const urls = [...DOCUMENTS, ...tiles(595)];
    const cache = fakeCache(asRequests(urls));
    await core.trimCache(cache, 600, TILES_ONLY);
    expect(remainingUrls(cache)).toEqual(urls);
  });

  it('counts a tile format no style ships today as a tile, never a document', async () => {
    // The Codex finding on #1023: had .webp tiles been read as documents,
    // 200 of them would have filled the backstop and pushed the style out
    // ahead of them. Read by shape, they join the tile cap instead.
    const webp = Array.from(
      { length: 250 },
      (_, i) => `https://tiles.example.invalid/14/8500/${5800 + i}.webp`,
    );
    const cache = fakeCache(asRequests([...DOCUMENTS, ...webp]));
    await core.trimCache(cache, 200, TILES_ONLY);
    expect(remainingUrls(cache)).toEqual([...DOCUMENTS, ...webp.slice(50)]);
  });

  it('bounds the non-tile entries with the maxOther backstop', async () => {
    // Nothing the tile test rejects may grow without bound; the backstop
    // trims the oldest of them and leaves the tiles alone.
    const others = Array.from(
      { length: 250 },
      (_, i) => `https://tiles.example.invalid/unknown/entry-${i}.bin`,
    );
    const tileUrls = tiles(5);
    const cache = fakeCache(asRequests([...others, ...tileUrls]));
    await core.trimCache(cache, 600, TILES_ONLY);
    expect(remainingUrls(cache)).toEqual([...others.slice(50), ...tileUrls]);
  });

  describe('isTileShapedURL', () => {
    it.each([
      ['https://vectortiles0.geo.admin.ch/tiles/base.vt/14/8500/5800.pbf', true],
      ['https://tiles.openfreemap.org/planet/20260906_080001_pt/7/66/45.pbf', true],
      ['https://mapsneu.wien.gv.at/basemapv/bmapv/3857/tile/12/1456/2145.pbf', true],
      // SNOW-1073: a terrain-class tile — a raster PNG on the self-hosted
      // origin, which replaced swisstopo's slope raster as the map's one
      // raster overlay.
      ['https://tiles.snowdesk-data.info/terrain-class/v1/14/8500/5800.png', true],
      ['https://tiles.example.invalid/14/8500/5800.webp', true],
      ['https://tiles.example.invalid/14/8500/5800', true],
      ['https://tiles.example.invalid/7/66/45.pbf?key=abc', true],
      ['/14/8500/5800.pbf', true],
      [STYLE, false],
      [TILEJSON, false],
      ['https://tiles.openfreemap.org/styles/liberty', false],
      ['https://tiles.openfreemap.org/planet', false],
      ['https://mapsneu.wien.gv.at/basemapvectorneu/root.json', false],
      ...SPRITES.map((url) => [url, false]),
      ['https://tiles.openfreemap.org/sprites/ofm_f384/ofm@2x.png', false],
      ...GLYPHS.map((url) => [url, false]),
      ['', false],
      [undefined, false],
    ])('%s → %s', (url, expected) => {
      expect(core.isTileShapedURL(url)).toBe(expected);
    });
  });

  it('counts a tile with a query string as a tile', async () => {
    const keyed = 'https://vectortiles0.geo.admin.ch/tiles/base.vt/14/8499/5800.pbf?key=abc';
    const cache = fakeCache(asRequests([STYLE, keyed, ...tiles(2)]));
    await core.trimCache(cache, 2, TILES_ONLY);
    expect(remainingUrls(cache)).toEqual([STYLE, ...tiles(2)]);
  });
});

/*
 * SNOW-568 — the bounded-concurrency pool and failure classification that
 * replaced _warmCache's unbounded Promise.all fan-out.
 */

describe('runPool', () => {
  /**
   * A worker that records the peak number of concurrent calls, resolving
   * each after a macrotask so overlapping calls actually overlap.
   */
  function trackingWorker() {
    const seen = [];
    let inFlight = 0;
    let peak = 0;
    const worker = async (item) => {
      inFlight += 1;
      peak = Math.max(peak, inFlight);
      await new Promise((resolve) => setTimeout(resolve, 0));
      seen.push(item);
      inFlight -= 1;
    };
    return {
      worker,
      seen,
      peak: () => peak,
    };
  }

  it('visits every item exactly once', async () => {
    const items = Array.from({ length: 50 }, (_, i) => i);
    const tracker = trackingWorker();
    await core.runPool(items, 6, tracker.worker);
    expect(tracker.seen.slice().sort((a, b) => a - b)).toEqual(items);
  });

  it('never exceeds the concurrency limit', async () => {
    const items = Array.from({ length: 50 }, (_, i) => i);
    const tracker = trackingWorker();
    await core.runPool(items, 6, tracker.worker);
    expect(tracker.peak()).toBeLessThanOrEqual(6);
  });

  it('actually runs concurrently up to the limit', async () => {
    // The regression guard in the other direction: a pool that silently
    // degraded to sequential would pass every assertion above.
    const items = Array.from({ length: 50 }, (_, i) => i);
    const tracker = trackingWorker();
    await core.runPool(items, 6, tracker.worker);
    expect(tracker.peak()).toBe(6);
  });

  it('caps concurrency at the list length for a short list', async () => {
    const tracker = trackingWorker();
    await core.runPool([1, 2], 16, tracker.worker);
    expect(tracker.peak()).toBe(2);
    expect(tracker.seen.slice().sort()).toEqual([1, 2]);
  });

  it('runs one at a time for a limit below 1 rather than hanging', async () => {
    const tracker = trackingWorker();
    await core.runPool([1, 2, 3], 0, tracker.worker);
    expect(tracker.peak()).toBe(1);
    expect(tracker.seen).toEqual([1, 2, 3]);
  });

  it('passes the index alongside the item', async () => {
    const pairs = [];
    await core.runPool(['a', 'b', 'c'], 1, async (item, index) => {
      pairs.push([item, index]);
    });
    expect(pairs).toEqual([
      ['a', 0],
      ['b', 1],
      ['c', 2],
    ]);
  });

  it('resolves immediately for an empty or non-array list', async () => {
    let calls = 0;
    const count = async () => {
      calls += 1;
    };
    await core.runPool([], 6, count);
    await core.runPool(null, 6, count);
    await core.runPool(undefined, 6, count);
    expect(calls).toBe(0);
  });
});

describe('classifyFailure', () => {
  it('classifies a QuotaExceededError as quota', () => {
    const err = new Error('no room');
    err.name = 'QuotaExceededError';
    expect(core.classifyFailure(err)).toBe('quota');
  });

  it('classifies a fetch TypeError as network', () => {
    // What a fetch() rejects with when it cannot reach the network at all
    // — including the ERR_INSUFFICIENT_RESOURCES burst this ticket fixes.
    expect(core.classifyFailure(new TypeError('Failed to fetch'))).toBe('network');
  });

  it('classifies anything else as other', () => {
    expect(core.classifyFailure(new Error('boom'))).toBe('other');
    expect(core.classifyFailure(null)).toBe('other');
    expect(core.classifyFailure(undefined)).toBe('other');
  });
});

describe('worseReason', () => {
  it('keeps quota over every other reason, in either argument order', () => {
    expect(core.worseReason('quota', 'network')).toBe('quota');
    expect(core.worseReason('network', 'quota')).toBe('quota');
    expect(core.worseReason('quota', 'other')).toBe('quota');
    expect(core.worseReason('other', 'quota')).toBe('quota');
  });

  it('keeps network over other', () => {
    expect(core.worseReason('network', 'other')).toBe('network');
    expect(core.worseReason('other', 'network')).toBe('network');
  });

  it('takes whichever side is a known reason when the other is null', () => {
    expect(core.worseReason(null, 'network')).toBe('network');
    expect(core.worseReason('network', null)).toBe('network');
  });

  it('returns null when neither side is a known reason', () => {
    expect(core.worseReason(null, null)).toBeNull();
    expect(core.worseReason(undefined, 'nonsense')).toBeNull();
  });

  it('accumulates a run down to its most actionable failure', () => {
    // One quota failure among a thousand network ones is still the thing
    // worth telling the user about.
    const run = ['network', 'other', 'network', 'quota', 'network'];
    expect(run.reduce((acc, r) => core.worseReason(acc, r), null)).toBe('quota');
  });
});

/*
 * SNOW-586 — responseBytes, the byte-size accounting _warmCache sums as it
 * writes a pinned download so the page can record the run's size against
 * the new standing byte budget.
 */

describe('responseBytes', () => {
  it('reads Content-Length without touching the body', async () => {
    const response = new Response('ignored body', {
      headers: { 'Content-Length': '12345' },
    });
    await expect(core.responseBytes(response)).resolves.toBe(12345);
  });

  it('falls back to the blob size when Content-Length is absent', async () => {
    const body = 'x'.repeat(2000);
    const response = new Response(body);
    await expect(core.responseBytes(response)).resolves.toBe(body.length);
  });

  it('ignores a non-numeric Content-Length and falls back to the blob', async () => {
    const body = 'abcdef';
    const response = new Response(body, { headers: { 'Content-Length': 'not-a-number' } });
    await expect(core.responseBytes(response)).resolves.toBe(body.length);
  });

  it('returns 0 for a falsy response', async () => {
    await expect(core.responseBytes(null)).resolves.toBe(0);
    await expect(core.responseBytes(undefined)).resolves.toBe(0);
  });

  it('returns 0 rather than throwing when the blob read itself fails', async () => {
    const unusable = {
      headers: null,
      clone: () => {
        throw new Error('already consumed');
      },
    };
    await expect(core.responseBytes(unusable)).resolves.toBe(0);
  });
});
