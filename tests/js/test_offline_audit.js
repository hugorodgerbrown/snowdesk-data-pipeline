/*
 * tests/js/test_offline_audit.js — Vitest tests for the collector and DOM
 * half of static/js/offline_audit.js (SNOW-907).
 *
 * The core's tests cover the arithmetic. What is only observable here is
 * the half the core is deliberately kept away from: which stores are
 * read, which cache buckets are opened, and — the one that matters —
 * that a probe for a downloaded area never CREATES the bucket it is
 * probing for. `caches.open` creates on miss, so a report asking "is this
 * area still here" with `open` would answer "no, but it is now", and
 * every later run would then read the area as merely empty rather than
 * gone. The fixture asserts `caches.has` gates every bucket read.
 *
 * The database is the real one — `db.js` against `fake-indexeddb`, from
 * tests/js/setup.js — because the module opens it by name with no
 * version and reads stores it did not create, and a hand-rolled stub
 * would not exercise either.
 *
 * `caches` and `navigator.storage` do not exist in jsdom; both are
 * stubbed to the surface this module uses, the same trade-off
 * test_map_download_eviction.js makes.
 */

import { afterEach, beforeAll, beforeEach, describe, expect, it, onTestFinished, vi } from 'vitest';

import { readFileSync } from 'node:fs';
import { join } from 'node:path';

import '../../static/js/offline_audit_core.js';
import '../../static/js/offline_ready_core.js';
import '../../static/js/offline_audit.js';
import '../../static/js/offline_journey_core.js';
import '../../static/js/offline_journey.js';

// SNOW-1308: the per-area panels' host, as static/offline.html carries it
// (the same templates as templates/includes/_offline_journey.html, without
// classes). Sync now lives on these panels since the report's "Map
// downloads" section moved there, so the tests that press it mount both.
const JOURNEY_HOST = /<div\s+class="audit"\s+id="offline-journey-panel"[\s\S]*?<\/template>\s*<\/div>/
  .exec(readFileSync(join(process.cwd(), 'static', 'offline.html'), 'utf8'))[0]
  .replace(/\shidden>/, '>');

const MB = 1024 * 1024;

let audit;
let cachesStub;

/**
 * An in-memory Cache Storage holding `{name: [{url, headers}]}`.
 *
 * `open` records every name it is asked for, so a test can assert the
 * module never reached for a bucket without checking `has` first.
 */
function installCachesStub(buckets) {
  const opened = [];
  const stub = {
    opened,
    keys: vi.fn(async () => Object.keys(buckets)),
    has: vi.fn(async (name) => Object.prototype.hasOwnProperty.call(buckets, name)),
    open: vi.fn(async (name) => {
      opened.push(name);
      const entries = buckets[name] || [];
      return {
        keys: async () => entries.map((entry) => ({ url: entry.url })),
        match: async (request, options) => {
          const url = typeof request === 'string' ? request : request.url;
          // SNOW-1058: `ignoreSearch`, which the browsing-cache read asks
          // for, compares the URLs with their queries dropped.
          const bare = (value) => (options && options.ignoreSearch ? value.split('?')[0] : value);
          const found = entries.filter((entry) => bare(entry.url) === bare(url))[0];
          if (!found) return undefined;
          // SNOW-912: a body as well as headers. The collector reads the
          // map page's HTML to learn which modules that page boots from,
          // and a stub with no body would make every page unreadable.
          const response = {
            headers: { get: (name2) => (found.headers || {})[name2] || null },
            text: async () => {
              if (found.onText) found.onText();
              return found.body || '';
            },
            // SNOW-1058: the passive cache's style and TileJSON documents.
            json: async () => (found.json !== undefined ? found.json : JSON.parse(found.body || '')),
            clone: () => response,
          };
          return response;
        },
      };
    }),
  };
  Object.defineProperty(window, 'caches', {
    value: stub,
    configurable: true,
    writable: true,
  });
  cachesStub = stub;
  return stub;
}

/** Seed `meta:app` through the real db.js wrapper. */
async function seedMeta(rows) {
  const db = window.pwaDb;
  for (const [key, value] of Object.entries(rows)) {
    await db.put('meta:app', { key, value });
  }
}

beforeAll(async () => {
  await import('../../static/js/db.js');
  audit = window.pwaOfflineAudit;
  Object.defineProperty(navigator, 'storage', {
    value: {
      estimate: async () => ({ usage: 10 * MB, quota: 500 * MB }),
      persisted: async () => true,
    },
    configurable: true,
  });
});

beforeEach(async () => {
  // SNOW-913: the basemap choice is per-device state that would otherwise
  // leak from one test into the next.
  window.localStorage.removeItem('snowdesk.map.basemap');
  // No controller in jsdom, so `liveShellCacheName` resolves null at once
  // and the collector falls back to reading every `snowdesk-shell-*`
  // bucket — the documented degraded path, and the one every test here
  // exercises.
  installCachesStub({});
  const db = window.pwaDb;
  for (const key of ['basemap.regions', 'basemap.customAreas', 'basemap.baseLayers']) {
    await db.delete('meta:app', key);
  }
  // SNOW-914: the overlay rows are read for their contents now, so a row
  // left behind by one test is a reading the next one did not ask for.
  for (const key of ['favourites', 'community_reports', 'weather', 'routes']) {
    await db.delete('data:map_overlays', key);
  }
  // SNOW-950: so are the panel rows.
  for (const key of ['observations', 'routes']) {
    await db.delete('data:panel_rows', key);
  }
});

describe('the shell-cache reading', () => {
  it('reads the principal stamp off pages and leaves assets alone', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [
        {
          url: 'https://snowdesk.info/map/',
          headers: { 'X-SW-Principal': 'acct-1' },
        },
        { url: 'https://snowdesk.info/static/js/map.abc.js', headers: {} },
      ],
    });

    const readings = await audit.collect();

    const page = readings.shellEntries.filter((entry) => entry.isPage)[0];
    expect(page.principal).toBe('acct-1');
    // One `match` per page and none for the script: on a device holding
    // hundreds of hashed assets, opening every Response to read a header
    // would turn a listing into one round trip per entry.
    const asset = readings.shellEntries.filter((entry) => !entry.isPage)[0];
    expect(asset.principal).toBeNull();
  });

  it("reads the stamp off a trip's route and a pin's sheet, not off a public sheet (SNOW-1308)", async () => {
    // The worker serves those two families only under a matching stamp, so
    // the area panels need it — read in the same walk.
    const route = 'https://snowdesk.info/trips/11111111-1111-4111-8111-111111111111/route.geojson';
    const sheet =
      'https://snowdesk.info/partials/place-sheet/favourite/22222222-2222-4222-8222-222222222222/?d=2026-09-11';
    const weather = 'https://snowdesk.info/api/weather/W1/detail/?date=2026-09-11';
    installCachesStub({
      'snowdesk-shell-abc': [
        { url: route, headers: { 'X-SW-Principal': 'acct-1' } },
        { url: sheet, headers: { 'X-SW-Principal': 'acct-2' } },
        { url: weather, headers: { 'X-SW-Principal': 'acct-1' } },
      ],
    });

    const readings = await audit.collect();
    const byUrl = Object.fromEntries(readings.shellEntries.map((entry) => [entry.url, entry]));

    // (`classifyEntry` already reads `.geojson` as a page, so the route's
    // stamp was read before; the sheet's is new.)
    expect(byUrl[route].principal).toBe('acct-1');
    expect(byUrl[sheet]).toMatchObject({ principal: 'acct-2', isPage: false, scoped: true });
    expect(byUrl[weather].principal).toBeNull();
  });

  it('reads the map page’s own modules out of its cached HTML', async () => {
    // What makes "The app opens" an answer about the page rather than
    // about the cache in general. Seeded at the document's own origin,
    // which is what a shell cache holds — the page's relative hrefs
    // resolve against it, and in a browser the two always coincide.
    const origin = window.location.origin;
    installCachesStub({
      'snowdesk-shell-abc': [
        {
          url: `${origin}/map/`,
          headers: { 'X-SW-Principal': 'anonymous' },
          body: '<link rel="stylesheet" href="/static/css/o.css"><script src="/static/js/map.js"></script>',
        },
      ],
    });

    const readings = await audit.collect();

    expect(readings.mapDependencies).toEqual([
      `${origin}/static/css/o.css`,
      `${origin}/static/js/map.js`,
    ]);
  });

  it('reads the modules of the copy the app opens, not an older query copy', async () => {
    // 30 Nov 2026, Hugo's phone: "The app opens: No (scripts)" over five
    // scripts named by a /map/?… copy saved before 5 Nov, listed first in
    // the cache. The /map/ the app opens had every script it needs.
    const origin = window.location.origin;
    const read = [];
    installCachesStub({
      'snowdesk-shell-abc': [
        {
          url: `${origin}/map/?d=2026-11-01`,
          headers: { 'X-SW-Principal': 'anonymous' },
          body: '<script src="/static/js/db.1bd46e376baa.js"></script>',
          onText: () => read.push('old'),
        },
        {
          url: `${origin}/map/`,
          headers: { 'X-SW-Principal': 'anonymous' },
          body: '<script src="/static/js/db.1f02f4fb0774.js"></script>',
          onText: () => read.push('current'),
        },
      ],
    });

    const readings = await audit.collect();

    expect(readings.mapDependencies).toEqual([`${origin}/static/js/db.1f02f4fb0774.js`]);
    // Still one body read.
    expect(read).toEqual(['current']);
  });

  it('reads no body but the map page’s', async () => {
    // One extra body read, on one entry. A device holding hundreds of
    // cached pages must not pay a read for each.
    const read = [];
    installCachesStub({
      'snowdesk-shell-abc': [
        { url: 'https://snowdesk.info/map/', headers: {}, body: '', onText: () => read.push('/map/') },
        {
          url: 'https://snowdesk.info/ch-4115/verbier/2026-02-16/',
          headers: {},
          body: '<script src="/static/js/bulletin.js"></script>',
          onText: () => read.push('bulletin'),
        },
      ],
    });

    await audit.collect();

    expect(read).toEqual(['/map/']);
  });

  it('keeps the stamp when the body cannot be read', async () => {
    // Two reads off one response, and a failure of the second says
    // nothing about the first. Folded together, an unreadable body would
    // report a perfectly good page as unstamped — which the worker treats
    // as "never serve this".
    installCachesStub({
      'snowdesk-shell-abc': [
        {
          url: 'https://snowdesk.info/map/',
          headers: { 'X-SW-Principal': 'acct-1' },
          onText: () => {
            throw new Error('unreadable');
          },
        },
      ],
    });

    const readings = await audit.collect();

    expect(readings.shellEntries[0].principal).toBe('acct-1');
    expect(readings.mapDependencies).toBeNull();
  });

  it('reads the basemap the reader is looking at', async () => {
    // SNOW-913: the stored choice wins. A reader on Swisstopo must not be
    // answered about OpenFreeMap.
    window.localStorage.setItem('snowdesk.map.basemap', 'swisstopo_winter');
    installCachesStub({});

    const readings = await audit.collect();

    expect(readings.selectedBasemap).toBe('swisstopo_winter');
  });

  it('falls back to the deployed default when nobody has chosen', async () => {
    // localStorage is written only when someone opens the picker and picks,
    // so an untouched device is looking at settings.BASEMAP with nothing
    // stored to say so. The panel carries it.
    window.localStorage.removeItem('snowdesk.map.basemap');
    const root = document.createElement('div');
    root.setAttribute('data-offline-audit', '');
    root.setAttribute('data-default-basemap-key', 'ign_plan');
    installCachesStub({});

    const readings = await audit.collect(root);

    expect(readings.selectedBasemap).toBe('ign_plan');
  });

  it('ignores a stored basemap the cached page no longer offers', async () => {
    // SNOW-913, from the review: map.js validates the stored key against
    // the catalogue it renders and falls back to the deployed default, so
    // a retired style left behind in localStorage is not what the reader
    // is looking at.
    window.localStorage.setItem('snowdesk.map.basemap', 'retired_style');
    const origin = window.location.origin;
    installCachesStub({
      'snowdesk-shell-abc': [
        {
          url: `${origin}/map/`,
          headers: { 'X-SW-Principal': 'anonymous' },
          body:
            '<div id="map" data-default-basemap-key="ign_plan"></div>' +
            '<button data-basemap-key="ign_plan"></button>' +
            '<button data-basemap-key="swisstopo_winter"></button>',
        },
      ],
    });

    const readings = await audit.collect();

    expect(readings.selectedBasemap).toBe('ign_plan');
  });

  it('names no basemap where neither is knowable', async () => {
    // static/offline.html, on a device that has never opened the picker.
    window.localStorage.removeItem('snowdesk.map.basemap');
    installCachesStub({});

    const readings = await audit.collect(document.createElement('div'));

    expect(readings.selectedBasemap).toBeNull();
  });

  it('reports an unstamped page as unstamped rather than guessing', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [{ url: 'https://snowdesk.info/map/', headers: {} }],
    });

    const readings = await audit.collect();

    expect(readings.shellEntries[0].principal).toBeNull();
  });
});

describe('the pinned-bucket probe', () => {
  it('never opens a bucket it has not first confirmed exists', async () => {
    // The whole reason `readBucket` calls `caches.has` first. `open`
    // CREATES on miss, so probing with it would manufacture the bucket
    // and turn "this area is gone" into "this area is empty" for every
    // run after the first.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({
      'basemap.regions': [{ region_id: 'CH-4115', name: 'Martigny', bytes: 1, deps: [] }],
    });

    const readings = await audit.collect();

    expect(readings.areas[0].bucketPresent).toBe(false);
    expect(cachesStub.opened).not.toContain('snowdesk-basemap-pinned-region-CH-4115');
  });

  it('reads the entries of a bucket that is there', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-region-CH-4115': [
        { url: 'https://t/style.json' },
        { url: 'https://t/12/1/1.pbf' },
      ],
    });
    await seedMeta({
      'basemap.regions': [
        {
          region_id: 'CH-4115',
          name: 'Martigny',
          bytes: 5 * MB,
          deps: ['https://t/style.json'],
        },
      ],
    });

    const readings = await audit.collect();

    expect(readings.areas[0].bucketPresent).toBe(true);
    expect(readings.areas[0].entries).toHaveLength(2);
  });

  it("carries each area's last sync, its unfinished steps among it (SNOW-1487)", async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    const verified = {
      at: '2026-09-11T07:00:00.000Z',
      map: 'yes',
      steps: [{ step: 'terrain', reason: 'quota', done: 0, total: 40, neededMb: 12, freeMb: 1 }],
    };
    await seedMeta({
      'basemap.regions': [{ region_id: 'CH-4115', name: 'Martigny', bytes: 1, deps: [], verified }],
      'basemap.customAreas': [{ id: 'custom-a1', bbox: [7, 46, 7.1, 46.1], deps: [] }],
    });

    const readings = await audit.collect();
    const byId = Object.fromEntries(readings.areas.map((area) => [area.id, area]));

    expect(byId['region-CH-4115'].verified).toEqual(verified);
    expect(byId['custom-a1'].verified).toBeNull();
  });
});

describe('the browsing-cache probe (SNOW-1058)', () => {
  /*
   * The map draws from `snowdesk-basemap-v1` whatever has been
   * downloaded, and the report never looked there — so a device with
   * nothing downloaded was told there was no map while one was drawing.
   * The same rule as the pinned buckets above holds: `caches.has` before
   * `caches.open`, because a report that creates the cache it is asking
   * about has changed what it is diagnosing.
   */
  const ORIGIN = window.location.origin;
  const STYLE_URL = 'https://vectortiles.geo.admin.ch/styles/ch.swisstopo.basemap-winter.vt/style.json';
  const TILEJSON_URL = 'https://vectortiles.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/tiles.json';
  const MAP_PAGE = {
    url: `${ORIGIN}/map/`,
    headers: { 'X-SW-Principal': 'anonymous' },
    body:
      '<div id="map" data-default-basemap-key="swisstopo_winter"></div>' +
      `<button data-basemap-key="swisstopo_winter" data-basemap-url="${STYLE_URL}"></button>`,
  };
  const STYLE = { version: 8, sources: { base: { type: 'vector', url: TILEJSON_URL } } };
  const TILEJSON = {
    tiles: ['https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/{z}/{x}/{y}.pbf'],
  };

  it('reads "none" without creating a cache that is not there', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [MAP_PAGE] });

    const readings = await audit.collect();

    expect(readings.selectedBasemap).toBe('swisstopo_winter');
    expect(readings.browsed).toEqual({ swisstopo_winter: 'none' });
    expect(cachesStub.has).toHaveBeenCalledWith('snowdesk-basemap-v1');
    expect(cachesStub.opened).not.toContain('snowdesk-basemap-v1');
  });

  it('reads "tiles" off a cached style, its TileJSON and one tile', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [MAP_PAGE],
      'snowdesk-basemap-v1': [
        { url: STYLE_URL, json: STYLE },
        { url: TILEJSON_URL, json: TILEJSON },
        { url: 'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/9/267/180.pbf' },
      ],
    });

    const readings = await audit.collect();

    expect(readings.browsed).toEqual({ swisstopo_winter: 'tiles' });
    const report = window.pwaOfflineAuditCore.buildReport(readings, {});
    expect(report.verdict.text).toBe('verdict-browsed-only');
  });

  it('reads "style-only" when none of the style’s tiles is cached', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [MAP_PAGE],
      'snowdesk-basemap-v1': [
        { url: STYLE_URL, json: STYLE },
        { url: TILEJSON_URL, json: TILEJSON },
      ],
    });

    const readings = await audit.collect();

    expect(readings.browsed).toEqual({ swisstopo_winter: 'style-only' });
  });

  it('matches the style exactly, query included, as the worker serves it', async () => {
    // Codex on #1025: sw.js serves a basemap entry with an exact
    // `cache.match(request)`, so a style cached under another query is not
    // one MapLibre would get offline, and must not read as browsed.
    installCachesStub({
      'snowdesk-shell-abc': [MAP_PAGE],
      'snowdesk-basemap-v1': [
        { url: `${STYLE_URL}?v=old`, json: STYLE },
        { url: TILEJSON_URL, json: TILEJSON },
        { url: 'https://vectortiles0.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/9/267/180.pbf' },
      ],
    });

    const readings = await audit.collect();

    expect(readings.browsed).toEqual({ swisstopo_winter: 'none' });
  });

  it('treats a TileJSON that will not parse as absent, not as unread', async () => {
    // basemap.at's source `url` is an ESRI service root, not a TileJSON:
    // whatever is cached under it fails to parse. That is the absence of
    // a TileJSON, so the core's site fallback answers rather than the
    // whole row going to unknown.
    installCachesStub({
      'snowdesk-shell-abc': [MAP_PAGE],
      'snowdesk-basemap-v1': [
        { url: STYLE_URL, json: STYLE },
        { url: TILEJSON_URL, body: '<html>not a TileJSON</html>' },
        { url: 'https://vectortiles3.geo.admin.ch/tiles/ch.swisstopo.base.vt/v1.0.0/9/267/180.pbf' },
      ],
    });

    const readings = await audit.collect();

    expect(readings.browsed).toEqual({ swisstopo_winter: 'tiles' });
  });

  it('asks nothing of a basemap whose style URL it cannot know', async () => {
    // static/offline.html with no cached map page: no picker to read a
    // URL off, so nothing to look the style up under.
    window.localStorage.setItem('snowdesk.map.basemap', 'swisstopo_winter');
    installCachesStub({});

    const readings = await audit.collect();

    expect(readings.browsed).toEqual({});
    expect(cachesStub.has).not.toHaveBeenCalledWith('snowdesk-basemap-v1');
  });

  describe('when a read does not come back', () => {
    beforeEach(() => {
      vi.useFakeTimers();
    });

    afterEach(() => {
      vi.useRealTimers();
    });

    it('reads a timed-out match as unknown, never as nothing browsed', async () => {
      const stub = installCachesStub({ 'snowdesk-shell-abc': [MAP_PAGE] });
      const open = stub.open;
      stub.has = vi.fn(async (name) => name === 'snowdesk-basemap-v1');
      stub.open = vi.fn(async (name) => {
        if (name !== 'snowdesk-basemap-v1') return open(name);
        return {
          keys: async () => [{ url: STYLE_URL }],
          match: () => new Promise(() => {}),
        };
      });

      const pending = audit.collect();
      await vi.advanceTimersByTimeAsync(120000);
      const readings = await pending;

      expect(readings.browsed).toEqual({ swisstopo_winter: null });
      expect(readings.degraded.timedOut).toContain('passive.match');
      const report = window.pwaOfflineAuditCore.buildReport(readings, {});
      const row = report.sections
        .flatMap((section) => section.checks)
        .filter((check) => check.id === 'basemap:swisstopo_winter')[0];
      expect(row.status).toBe('unknown');
    });
  });
});

describe('the area records', () => {
  it('normalises regions, custom areas and shared base layers into one list', async () => {
    // The base layers are included because they are stored, they take
    // space, and no other surface names them. A reader comparing this
    // against the Manage downloads sheet should not find tiles the sheet
    // never mentions and conclude the report is wrong.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({
      'basemap.regions': [{ region_id: 'CH-4115', name: 'Martigny', deps: [] }],
      'basemap.customAreas': [{ id: 'custom-abc', name: 'Custom area', deps: [] }],
      'basemap.baseLayers': [
        { basemapKey: 'swisstopo_winter', name: 'Overview map', bytes: 1 },
      ],
    });

    const readings = await audit.collect();

    expect(readings.areas.map((area) => area.id).sort()).toEqual([
      'base-swisstopo_winter',
      'custom-abc',
      'region-CH-4115',
    ]);
  });

  it('carries each area\'s content stamp, and never the base layer\'s', async () => {
    // SNOW-926: `contentAt` is when the bulletins and weather inside the
    // boundary were last fetched in full. Separate from `savedAt` because
    // the two halves age differently — tiles never do, bulletins do
    // daily — and absent on every record written before SNOW-924, which
    // the report reads as a caveat rather than a fault.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({
      'basemap.regions': [
        {
          region_id: 'CH-4115',
          name: 'Martigny',
          deps: [],
          contentAt: '2026-09-11T07:00:00.000Z',
        },
      ],
      'basemap.customAreas': [{ id: 'custom-abc', name: 'Custom area', deps: [] }],
      'basemap.baseLayers': [{ basemapKey: 'swisstopo_winter', name: 'Overview' }],
    });

    const readings = await audit.collect();
    const byId = Object.fromEntries(readings.areas.map((area) => [area.id, area]));

    expect(byId['region-CH-4115'].contentAt).toBe('2026-09-11T07:00:00.000Z');
    // A record written before SNOW-924 carries none, normalised to null.
    expect(byId['custom-abc'].contentAt).toBeNull();
    // The shared overview has no boundary and so no content half at all.
    expect(byId['base-swisstopo_winter'].contentAt).toBeUndefined();
  });

  it('reads what each overlay holds, not just that a row exists', async () => {
    // SNOW-914: the key used to be the answer, and it is not one. A row
    // with an empty FeatureCollection draws nothing, and a row stamped for
    // another account is refused by the reader — both read as Yes.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await window.pwaDb.put('data:map_overlays', {
      key: 'weather',
      geojson: { type: 'FeatureCollection', features: [{}, {}] },
      cached_at: '2026-09-11T08:00:00Z',
    });
    await window.pwaDb.put('data:map_overlays', {
      key: 'routes',
      geojson: { type: 'FeatureCollection', features: [] },
      principal: 'acct-1',
      cached_at: '2026-09-11T08:00:00Z',
    });

    const readings = await audit.collect();

    expect(readings.overlays.weather.features).toBe(2);
    expect(readings.overlays.routes.features).toBe(0);
    expect(readings.overlays.routes.principal).toBe('acct-1');
  });

  it('reads what each panel row holds, not just that a row exists (SNOW-950)', async () => {
    // The idle warm stores a successful list response for a user with
    // nothing to list, so the key alone is not an answer here either. Each
    // panel row is a <li>; the empty clause is a <p> and counts nothing.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await window.pwaDb.put('data:panel_rows', {
      key: 'routes',
      body: '<div><ul><li>Verbier skin track</li><li>Col des Mines</li></ul></div>',
      principal: 'acct-1',
      cached_at: '2026-09-13T08:00:00Z',
    });
    await window.pwaDb.put('data:panel_rows', {
      key: 'observations',
      body: '<div><ul></ul><p data-testid="observation-list-empty">None yet.</p></div>',
      principal: 'acct-1',
      cached_at: '2026-09-13T08:00:00Z',
    });

    const readings = await audit.collect();

    expect(readings.panelRows.routes.rows).toBe(2);
    expect(readings.panelRows.routes.principal).toBe('acct-1');
    expect(readings.panelRows.observations.rows).toBe(0);
  });

  it('reads a payload with no feature array as unreadable, not as empty', async () => {
    // Null rather than 0: "there is nothing in it" and "this is not a
    // FeatureCollection" are different answers, and only the first is
    // something to tell the user about their own content.
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await window.pwaDb.put('data:map_overlays', {
      key: 'weather',
      geojson: {},
      cached_at: '2026-09-11T08:00:00Z',
    });

    const readings = await audit.collect();

    expect(readings.overlays.weather.features).toBeNull();
  });

  it('carries a drop zone’s type through, so the report can group by it', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({
      'basemap.customAreas': [
        { id: 'custom-1', type: 'dropzone', name: 'La Chaux', deps: [] },
        { id: 'custom-2', name: 'Area 2', deps: [] },
      ],
    });

    const readings = await audit.collect();

    const byId = Object.fromEntries(readings.areas.map((area) => [area.id, area.type]));
    expect(byId['custom-1']).toBe('dropzone');
    expect(byId['custom-2']).toBe('custom');
  });

  it('names a pinned bucket no record accounts for', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-region-CH-9999': [{ url: 'https://t/1.pbf' }],
    });

    const readings = await audit.collect();

    expect(readings.orphanBuckets).toEqual(['region-CH-9999']);
  });

  it('lists an orphaned bucket as an area, as the Manage downloads sheet does (SNOW-1138)', async () => {
    // It used to be computed and never shown, so a device holding one read
    // clean here and "Incomplete" on the sheet.
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-region-CH-9999': [{ url: 'https://t/1.pbf' }],
    });

    const readings = await audit.collect();

    const orphan = readings.areas.find((area) => area.id === 'region-CH-9999');
    expect(orphan).toMatchObject({
      kind: 'region',
      orphaned: true,
      basemapKey: null,
      bucketPresent: true,
      entries: ['https://t/1.pbf'],
    });
    // SNOW-1308: shown on its own panel above the report now, not as a
    // report row — answered No with the Remove the sheet gives it.
    const report = window.pwaOfflineAuditCore.buildReport(readings, {});
    expect(report.sections.flatMap((section) => section.checks).map((c) => c.id)).not.toContain(
      'area:region-CH-9999',
    );
    await import('../../static/js/offline_journey_core.js');
    const panel = window.pwaOfflineJourneyCore
      .buildPanels(readings, {})
      .find((p) => p.id === 'region-CH-9999');
    expect(panel.orphaned).toBe(true);
    expect(panel.stages.map).toEqual({ status: 'no', reason: 'orphaned' });
  });

  it('reads an unrecorded base-layer bucket as a base layer, not an orphan', async () => {
    // The shared reader names it from the bucket (SNOW-863); so does this.
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-base-swisstopo_winter': [{ url: 'https://t/4/1/1.pbf' }],
    });

    const readings = await audit.collect();

    const base = readings.areas.find((area) => area.id === 'base-swisstopo_winter');
    expect(base).toMatchObject({ kind: 'base', basemapKey: 'swisstopo_winter' });
    expect(base.orphaned).toBeUndefined();
    expect(readings.orphanBuckets).toEqual([]);
  });
});

describe('terrain-class tiles (SNOW-1138)', () => {
  const TEMPLATE = 'https://terrain.example/v1/{z}/{x}/{y}.png';
  // A small box over Verbier, inside the class tileset's coverage.
  const BBOX = [7.2, 46.08, 7.24, 46.1];

  beforeAll(async () => {
    await import('../../static/js/basemap_download_core.js');
    await import('../../static/js/slope_classes_core.js');
    await import('../../static/js/terrain_coverage.js');
    await import('../../static/js/terrain_filter_core.js');
  });

  /** The class tiles the sheet would expect for the custom area below. */
  function expectedTiles() {
    const core = window.pwaBasemapDownloadCore;
    const terrain = window.pwaTerrainFilterCore;
    return core.areaTerrainClassTileURLs(
      { terrain: true, bbox: BBOX, band: [10, 14] },
      TEMPLATE,
      terrain.COVERAGE_BOUNDS,
      terrain.MIN_ZOOM,
      terrain.MAX_ZOOM,
      terrain.tileInCoverage,
    );
  }

  function panel(template) {
    const root = document.createElement('div');
    root.setAttribute('data-offline-audit', '');
    if (template) root.setAttribute('data-terrain-class-tile-url', template);
    return root;
  }

  async function seedTerrainArea() {
    await seedMeta({
      'basemap.customAreas': [
        {
          id: 'custom-t1',
          name: 'Verbier',
          bbox: BBOX,
          band: [10, 14],
          terrain: true,
          deps: ['https://t/style.json'],
        },
      ],
    });
  }

  it('derives the class tiles an opted-in area should hold, by the sheet’s rule', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedTerrainArea();

    const readings = await audit.collect(panel(TEMPLATE));

    const area = readings.areas.find((a) => a.id === 'custom-t1');
    expect(expectedTiles().length).toBeGreaterThan(0);
    expect(area.terrainTiles).toEqual(expectedTiles());
  });

  it('flags the area while its class tiles are missing, and clears once they are pinned', async () => {
    const tiles = expectedTiles();
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-custom-t1': [
        { url: 'https://t/style.json' },
        { url: 'https://t/12/1/1.pbf' },
      ],
    });
    await seedTerrainArea();
    const missing = await audit.collect(panel(TEMPLATE));
    expect(window.pwaOfflineAuditCore.areaState(missing.areas[0]).status).toBe('incomplete');

    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-custom-t1': [
        { url: 'https://t/style.json' },
        { url: 'https://t/12/1/1.pbf' },
        ...tiles.map((url) => ({ url })),
      ],
    });
    const present = await audit.collect(panel(TEMPLATE));
    expect(window.pwaOfflineAuditCore.areaState(present.areas[0]).status).toBe('ready');
  });

  // SNOW-1728: the steepest ground within 40 m rides on the same flag.
  it('expects the 40 m slope tiles too, where the panel carries their template', async () => {
    await import('../../static/js/terrain_msa_core.js');
    await import('../../static/js/swisstopo_extent.js');
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedTerrainArea();
    const root = panel(TEMPLATE);
    root.setAttribute('data-terrain-msa-tile-url', 'https://msa.example/v1/{z}/{x}/{y}.png');

    const both = await audit.collect(root);

    expect(both.areas.find((a) => a.id === 'custom-t1').terrainTiles).toEqual([
      ...expectedTiles(),
      ...expectedTiles().map((url) => url.replace('terrain.example', 'msa.example')),
    ]);

    // Without the setting the panel carries no template, and nothing changes.
    const without = await audit.collect(panel(TEMPLATE));
    expect(without.areas.find((a) => a.id === 'custom-t1').terrainTiles).toEqual(expectedTiles());
  });

  it('makes no claim where the page carries no template', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedTerrainArea();

    const readings = await audit.collect(panel(''));

    expect(readings.areas.find((a) => a.id === 'custom-t1').terrainTiles).toBeNull();
  });

  // SNOW-1459: the class tiles reach the Alps, as an outline.
  it('expects an Austrian area\'s class tiles, and no elevation tiles for it', async () => {
    const zillertal = [11.85, 47.14, 11.89, 47.16];
    const area = {
      id: 'custom-t2', name: 'Mayrhofen', bbox: zillertal, band: [10, 14], terrain: true,
      basemapKey: 'swisstopo_winter', deps: ['https://t/style.json'],
    };
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({ 'basemap.customAreas': [area] });
    const root = panel(TEMPLATE);
    root.setAttribute('data-dem-tile-url', 'https://dem.example/dem/2026-11/{z}/{x}/{y}.webp');

    const readings = await audit.collect(root);

    const read = readings.areas.find((a) => a.id === 'custom-t2');
    expect(read.terrainTiles.length).toBeGreaterThan(0);
    expect(read.terrainTiles.every((url) => url.startsWith('https://terrain.example/'))).toBe(true);
    expect(read.elevationTiles).toEqual([]);
  });

  it('expects no class tile of an area inside the outline\'s bbox but outside the outline', async () => {
    const milan = [9.17, 45.45, 9.21, 45.47];
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({
      'basemap.customAreas': [
        { id: 'custom-t3', name: 'Milan', bbox: milan, band: [10, 14], terrain: true, deps: [] },
      ],
    });

    const readings = await audit.collect(panel(TEMPLATE));

    expect(readings.areas.find((a) => a.id === 'custom-t3').terrainTiles).toEqual([]);
  });
});

// SNOW-1453: the elevation tiles, read off the panel's `data-dem-tile-url`
// and judged by the same rule the map's sheet uses.
describe('elevation tiles (SNOW-1453)', () => {
  const DEM = 'https://dem.example/dem/2026-11/{z}/{x}/{y}.webp';
  const BBOX = [7.2, 46.08, 7.24, 46.1];
  // On the 3D basemap, the only one whose areas hold elevation tiles.
  const AREA = {
    id: 'custom-e1',
    name: 'Verbier',
    bbox: BBOX,
    band: [10, 14],
    terrain: true,
    basemapKey: 'swisstopo_winter',
    deps: ['https://t/style.json'],
  };

  beforeAll(async () => {
    await import('../../static/js/basemap_download_core.js');
    await import('../../static/js/slope_classes_core.js');
    await import('../../static/js/terrain_coverage.js');
    await import('../../static/js/terrain_filter_core.js');
  });

  function expectedTiles() {
    return window.pwaBasemapDownloadCore.areaElevationTileURLs(
      AREA,
      DEM,
      window.pwaTerrainFilterCore.SWISS_BOUNDS,
    );
  }

  function panel(template) {
    const root = document.createElement('div');
    root.setAttribute('data-offline-audit', '');
    if (template) root.setAttribute('data-dem-tile-url', template);
    return root;
  }

  it('derives the elevation tiles an area with terrain data should hold', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({ 'basemap.customAreas': [AREA] });

    const readings = await audit.collect(panel(DEM));

    expect(expectedTiles().length).toBeGreaterThan(0);
    expect(readings.areas.find((a) => a.id === 'custom-e1').elevationTiles).toEqual(expectedTiles());
  });

  it('flags the area while its elevation tiles are missing, and clears once they are pinned', async () => {
    const pinned = [{ url: 'https://t/style.json' }, { url: 'https://t/12/1/1.pbf' }];
    installCachesStub({ 'snowdesk-shell-abc': [], 'snowdesk-basemap-pinned-custom-e1': pinned });
    await seedMeta({ 'basemap.customAreas': [AREA] });
    const missing = await audit.collect(panel(DEM));
    expect(window.pwaOfflineAuditCore.areaState(missing.areas[0]).status).toBe('incomplete');

    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-custom-e1': [...pinned, ...expectedTiles().map((url) => ({ url }))],
    });
    const present = await audit.collect(panel(DEM));
    expect(window.pwaOfflineAuditCore.areaState(present.areas[0]).status).toBe('ready');
  });

  it('makes no claim where the page carries no template, or the area no terrain', async () => {
    installCachesStub({ 'snowdesk-shell-abc': [] });
    await seedMeta({ 'basemap.customAreas': [AREA, { ...AREA, id: 'custom-e2', terrain: false }] });

    const without = await audit.collect(panel(''));
    expect(without.areas.find((a) => a.id === 'custom-e1').elevationTiles).toBeNull();

    const flat = await audit.collect(panel(DEM));
    expect(flat.areas.find((a) => a.id === 'custom-e2').elevationTiles).toBeNull();
  });

  it('expects none of an area on another basemap, so it reads ready without them (SNOW-1453 review)', async () => {
    const elsewhere = { ...AREA, basemapKey: 'ign_plan' };
    installCachesStub({
      'snowdesk-shell-abc': [],
      'snowdesk-basemap-pinned-custom-e1': [{ url: 'https://t/style.json' }, { url: 'https://t/12/1/1.pbf' }],
    });
    await seedMeta({ 'basemap.customAreas': [elsewhere] });

    const readings = await audit.collect(panel(DEM));

    expect(readings.areas[0].elevationTiles).toEqual([]);
    expect(window.pwaOfflineAuditCore.areaState(readings.areas[0]).status).toBe('ready');
  });
});

describe('rendering', () => {
  it('emits status as a data attribute and no class strings at all', async () => {
    // The contract both hosts depend on: /account/settings/ styles this
    // with design tokens and static/offline.html with its own inline
    // rules, and neither can work if the module bakes in the other's.
    const target = document.createElement('div');
    const report = window.pwaOfflineAuditCore.buildReport({ shellEntries: [] }, {});

    audit.render(target, report, {});

    expect(target.querySelector('[data-audit-summary]').dataset.auditStatus).toBe('fail');
    expect(target.querySelectorAll('[data-audit-section]').length).toBeGreaterThan(0);
    expect(target.querySelectorAll('[class]')).toHaveLength(0);
  });

  it('gives every log row exactly two cells and no explanation', async () => {
    // The rule the redesign turned on: a row is label and answer. Per-row
    // helper text made the panel three times taller, turned scanning into
    // reading, and said one shared remedy once per row — all of which now
    // lives in the summary instead.
    const target = document.createElement('div');
    const report = window.pwaOfflineAuditCore.buildReport({ dbAvailable: true }, {});

    audit.render(target, report, {});

    const rows = target.querySelectorAll('[data-audit-check]');
    expect(rows.length).toBeGreaterThan(0);
    rows.forEach((row) => {
      expect(row.children).toHaveLength(2);
      expect(row.querySelector('[data-audit-label]')).not.toBeNull();
      expect(row.querySelector('[data-audit-value]')).not.toBeNull();
      // The one thing a row must never regrow.
      expect(row.querySelector('[data-audit-detail]')).toBeNull();
    });
  });

  it('paints the summary and the tally under the log', async () => {
    const target = document.createElement('div');
    const t = { 'counts-line': '%(yes)s of %(total)s available offline' };
    // A readings set with no blocking failure, so the ordinary tally line
    // is the one used — the blocked form is asserted below.
    const report = window.pwaOfflineAuditCore.buildReport(
      {
        dbAvailable: true,
        serviceWorker: { supported: true, registered: true, controlled: true },
        shellEntries: [
          { url: 'https://x/map/', isPage: true, principal: 'anonymous' },
          { url: 'https://x/a.js', isPage: false },
          { url: 'https://x/a.css', isPage: false },
        ],
        // SNOW-912: the page's own modules, both held here — without them
        // the app-opens row blocks and the tally takes its blocked form.
        mapDependencies: ['https://x/a.js', 'https://x/a.css'],
      },
      t,
    );

    audit.render(target, report, t);

    expect(target.querySelector('[data-audit-verdict]').textContent).toBe(
      report.verdict.text,
    );
    expect(target.querySelector('[data-audit-counts]').textContent).toBe(
      `${report.counts.yes} of ${report.counts.total} available offline`,
    );
  });

  it('refuses to claim availability under a blocking failure', async () => {
    // "11 of 12 available offline" under "this device is not set up for
    // offline use" is the tally contradicting the verdict directly above
    // it: every one of those eleven is conditional on the thing that
    // just failed.
    const target = document.createElement('div');
    const t = {
      'counts-line': '%(yes)s of %(total)s available offline',
      'counts-line-blocked': '%(yes)s of %(total)s saved, none of it reachable yet',
    };
    const report = window.pwaOfflineAuditCore.buildReport(
      { dbAvailable: true, serviceWorker: { supported: true, registered: false } },
      t,
    );

    audit.render(target, report, t);

    expect(report.verdict.status).toBe('fail');
    expect(target.querySelector('[data-audit-counts]').textContent).toContain(
      'none of it reachable yet',
    );
  });

  it('names no downloaded area at all — the panels above it do (SNOW-1308)', async () => {
    // An area's name comes from the regions GeoJSON or from whatever the
    // user typed when renaming it. The report used to print it on a row
    // under "Map downloads"; that section moved to the `/offline/` panels
    // (offline_journey.js, whose own test holds the textContent rule).
    const target = document.createElement('div');
    const report = window.pwaOfflineAuditCore.buildReport(
      {
        areas: [
          {
            id: 'x',
            kind: 'region',
            name: '<img src=x onerror=alert(1)>',
            deps: [],
            bucketPresent: true,
            entries: ['a'],
          },
        ],
      },
      {},
    );

    audit.render(target, report, {});

    expect(target.querySelector('img')).toBeNull();
    expect(target.textContent).not.toContain('<img src=x onerror=alert(1)>');
    expect(report.sections.map((section) => section.id)).not.toContain('downloads');
  });
});

describe('the build', () => {
  it('paints every row unanswered first, then fills each answer in', async () => {
    // The confidence argument: the whole list of questions is on screen
    // before the first answer lands, so the reader watches each one get
    // settled rather than watching rows appear out of nothing.
    const target = document.createElement('div');
    const t = { 'answer-pending': '…', 'answer-yes': 'Yes', 'answer-no': 'No' };
    const report = window.pwaOfflineAuditCore.buildReport({ dbAvailable: true }, t);

    const building = audit.build(target, report, t);

    const rows = target.querySelectorAll('[data-audit-check]');
    // Every row, answered or not — the tally's total leaves unknowns out
    // (SNOW-1059), so it is not the row count.
    const rowCount = report.sections.reduce((n, section) => n + section.checks.length, 0);
    expect(rows.length).toBe(rowCount);
    rows.forEach((row) => {
      expect(row.getAttribute('data-audit-status')).toBe('pending');
      expect(row.querySelector('[data-audit-value]').textContent).toBe('…');
    });
    // Nothing is concluded until every row has been answered.
    expect(target.querySelector('[data-audit-summary]')).toBeNull();

    await building;

    expect(
      target.querySelectorAll('[data-audit-check][data-audit-status="pending"]'),
    ).toHaveLength(0);
    expect(target.querySelector('[data-audit-summary]')).not.toBeNull();
  });

  it('finds a row whose id carries a colon', async () => {
    // Basemap rows are keyed `basemap:openfreemap` (area rows were keyed
    // `area:…` until SNOW-1308 moved them to the panels), and a colon in
    // a selector is a pseudo-class — an unescaped lookup throws and the
    // answer never lands.
    const target = document.createElement('div');
    const t = { 'answer-pending': '…', 'answer-yes': 'Yes' };
    const report = window.pwaOfflineAuditCore.buildReport(
      {
        dbAvailable: true,
        areas: [
          {
            id: 'region-CH-4115',
            kind: 'region',
            name: 'Martigny',
            basemapKey: 'openfreemap',
            deps: ['https://t/a.json'],
            bucketPresent: true,
            entries: ['https://t/a.json', 'https://t/1.pbf'],
          },
        ],
      },
      t,
    );

    await audit.build(target, report, t);

    const row = target.querySelector('[data-audit-row="basemap:openfreemap"]');
    expect(row.getAttribute('data-audit-status')).toBe('yes');
    expect(row.querySelector('[data-audit-value]').textContent).toBe('Yes');
  });

  it('paints Offline mode as information, in its own words (SNOW-1483)', async () => {
    const target = document.createElement('div');
    const t = { 'answer-pending': '…', 'answer-info-forced': 'Offline mode on' };
    const report = window.pwaOfflineAuditCore.buildReport(
      { dbAvailable: true, networkMode: 'offline-forced', areas: [] },
      t,
    );

    await audit.build(target, report, t);

    const row = target.querySelector('[data-audit-row="network-use"]');
    expect(row.getAttribute('data-audit-status')).toBe('info');
    expect(row.querySelector('[data-audit-value]').textContent).toBe('Offline mode on');
  });
});

describe('the Save control (SNOW-912)', () => {
  // The panel's one action, and for the whole of SNOW-907 it could not be
  // reached: the gate looked up a check id (`map-page`) and a status
  // (`ok`) that the core has never produced, so `pageCheck` was null on
  // every device and the button stayed hidden — including on the device
  // whose verdict was telling its owner, in red, to go and open the map.
  const SHELL = 'snowdesk-shell-abc';
  // Seeded at the document's own origin, which is what a shell cache holds:
  // the page's relative hrefs resolve against it, and a cross-origin
  // fixture made "the app opens" read `scripts` — so this block once
  // asserted the button's state in a case it was not aiming at.
  const ORIGIN = window.location.origin;
  const SCRIPT = { url: `${ORIGIN}/static/js/map.abc.js`, headers: {} };
  const STYLE = { url: `${ORIGIN}/static/css/output.abc.css`, headers: {} };
  // A map page that boots from exactly the two entries above, so a device
  // holding both is a device whose page opens.
  const MAP_HTML =
    '<link rel="stylesheet" href="/static/css/output.abc.css">' +
    '<script src="/static/js/map.abc.js"></script>';
  const mapPage = (principal) => ({
    url: `${ORIGIN}/map/`,
    headers: { 'X-SW-Principal': principal },
    body: MAP_HTML,
  });

  /**
   * A controlling worker that answers the version probe at once.
   *
   * Without the reply `liveShellCacheName` waits out its 1.5s timeout
   * before falling back, which is a real 1.5s in a test.
   */
  function installController(version) {
    const listeners = new Set();
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        controller: {
          postMessage: (message) => {
            if (message !== 'version') return;
            listeners.forEach((fn) => fn({ data: { type: 'version', version } }));
          },
        },
        addEventListener: (type, fn) => {
          if (type === 'message') listeners.add(fn);
        },
        removeEventListener: (_type, fn) => listeners.delete(fn),
        getRegistration: async () => ({ waiting: null }),
      },
    });
  }

  beforeEach(() => {
    // The reveal is a fixed 70ms per row over a report that is complete
    // before it starts, so the tests take the reduced-motion path and
    // read the finished thing.
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: () => ({ matches: true }),
    });
  });

  afterEach(() => {
    delete navigator.serviceWorker;
    document.body.innerHTML = '';
  });

  /** The panel's markup contract, bound and run. */
  async function runPanel() {
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <button data-offline-audit-save hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    // The reveal is a fixed cadence per row; let it finish before asking
    // what the panel decided.
    await vi.waitUntil(
      () => document.querySelector('[data-offline-audit-output] [data-audit-summary]'),
      { timeout: 5000 },
    );
    return document.querySelector('[data-offline-audit-save]');
  }

  it('is offered when the map page is missing and there is a connection to fetch it on', async () => {
    installController(SHELL);
    installCachesStub({ [SHELL]: [SCRIPT, STYLE] });

    const save = await runPanel();

    expect(save.hidden).toBe(false);
  });

  it('warms the map at /map/, not the homepage at /', async () => {
    // SNOW-1047 moved the map off the root. `/` answers 200 with the
    // marketing homepage, so a warm of `/` "succeeds" while leaving the
    // page the audit asks about unsaved.
    installController(SHELL);
    installCachesStub({ [SHELL]: [SCRIPT, STYLE] });
    window.pwaWarmCache = vi.fn(async (urls) => ({ ok: urls.length, failed: 0 }));

    const save = await runPanel();
    save.click();
    await vi.waitUntil(() => window.pwaWarmCache.mock.calls.length > 0, {
      timeout: 5000,
    });

    expect(window.pwaWarmCache).toHaveBeenCalledWith(['/map/']);
    delete window.pwaWarmCache;
  });

  it('is offered when the saved copy belongs to another account', async () => {
    // Re-fetching restamps it for whoever is signed in now, so the button
    // is the remedy here too.
    installController(SHELL);
    installCachesStub({
      [SHELL]: [mapPage('acct-someone-else'), SCRIPT, STYLE],
    });

    const save = await runPanel();

    expect(save.hidden).toBe(false);
  });

  it('stays hidden once the map page is saved for this account', async () => {
    installController(SHELL);
    installCachesStub({
      [SHELL]: [mapPage('anonymous'), SCRIPT, STYLE],
    });

    const save = await runPanel();

    expect(save.hidden).toBe(true);
  });

  it('is offered when the page is saved but its scripts are not', async () => {
    // The state the repair was built for. `_warmCache(['/map/'])` re-fetches
    // the page and `_warmShellSubresources` then fetches the modules it
    // names and the cache is missing — so hiding the control here left the
    // one failure warming can definitely fix with no way to reach it.
    installController(SHELL);
    installCachesStub({ [SHELL]: [mapPage('anonymous'), STYLE] });

    const save = await runPanel();

    expect(save.hidden).toBe(false);
  });

  it('stays hidden with no worker to warm through', async () => {
    // Deleted rather than set to undefined: a browser without service
    // workers has no such property at all, and `'serviceWorker' in
    // navigator` is what the collector asks.
    delete navigator.serviceWorker;
    installCachesStub({ [SHELL]: [SCRIPT, STYLE] });

    const save = await runPanel();

    expect(save.hidden).toBe(true);
  });
});

describe('a device whose storage stops answering', () => {
  /*
   * The bug this block exists for: the panel was reported reading
   * "Checking…" for ever, on an iPad, in the same screenshot as the reset
   * panel stuck on "Loading…" — two surfaces, one unbounded `await` each.
   *
   * Storage in trouble HANGS; it does not reject. Every `try`/`catch` in
   * the collector is written against a rejection, so none of them runs.
   * These tests drive the failure the device actually has — a promise
   * that never settles — which no existing test did, because every stub
   * in this file resolves.
   *
   * Fake timers throughout: the budgets are seconds, and a suite that
   * waits them out in real time is a suite nobody runs.
   */

  /** A Cache Storage whose every call hangs for ever. */
  function installHangingCaches() {
    const never = () => new Promise(() => {});
    const stub = { keys: vi.fn(never), has: vi.fn(never), open: vi.fn(never) };
    Object.defineProperty(window, 'caches', {
      value: stub,
      configurable: true,
      writable: true,
    });
    return stub;
  }

  /** An IndexedDB whose `open` request never fires an event. */
  function installHangingDb() {
    Object.defineProperty(window, 'indexedDB', {
      configurable: true,
      writable: true,
      value: {
        databases: () => new Promise(() => {}),
        open: () => ({ onsuccess: null, onerror: null, onblocked: null }),
      },
    });
  }

  const realIndexedDb = window.indexedDB;

  beforeEach(() => {
    vi.useFakeTimers();
  });

  afterEach(() => {
    vi.useRealTimers();
    Object.defineProperty(window, 'indexedDB', {
      configurable: true,
      writable: true,
      value: realIndexedDb,
    });
    document.body.innerHTML = '';
  });

  /** Run `collect()` to completion against a clock we drive ourselves. */
  async function collectUnderFakeClock() {
    const pending = audit.collect();
    // Comfortably past COLLECT_BUDGET_MS. The assertion is that the
    // promise settles at all — the failing version never did, at any
    // point on any clock.
    await vi.advanceTimersByTimeAsync(120000);
    return pending;
  }

  it('finishes even when every cache read hangs', async () => {
    installHangingCaches();

    const readings = await collectUnderFakeClock();

    expect(readings.degraded).not.toBeNull();
    expect(readings.degraded.timedOut).toContain('caches.keys');
  });

  it('reports an unlistable Cache Storage as unreadable, not as empty', async () => {
    // The distinction the whole fix turns on. `[]` would answer "The app
    // opens: No" — telling someone their app will not open when it opens
    // perfectly well, which is the one failure this panel cannot survive.
    installHangingCaches();

    const readings = await collectUnderFakeClock();

    expect(readings.cachesReadable).toBe(false);
    const report = window.pwaOfflineAuditCore.buildReport(readings, {});
    const row = report.sections
      .flatMap((section) => section.checks)
      .filter((check) => check.id === 'app-opens')[0];
    expect(row.status).toBe('unknown');
  });

  it('does not read a page whose stamp did not come back as unstamped', async () => {
    // An entry with no `X-SW-Principal` is one the worker REFUSES to
    // serve, so a timed-out `match` read as an unstamped page tells the
    // user "the saved copy belongs to another account" about a page that
    // is stamped for them and will serve perfectly.
    const never = () => new Promise(() => {});
    Object.defineProperty(window, 'caches', {
      configurable: true,
      writable: true,
      value: {
        keys: async () => ['snowdesk-shell-abc'],
        has: async () => false,
        open: async () => ({
          keys: async () => [{ url: `${window.location.origin}/map/` }],
          match: never,
        }),
      },
    });

    const readings = await collectUnderFakeClock();

    expect(readings.shellPartial).toBe(true);
    const report = window.pwaOfflineAuditCore.buildReport(readings, {});
    const row = report.sections
      .flatMap((section) => section.checks)
      .filter((check) => check.id === 'app-opens')[0];
    expect(row.status).toBe('unknown');
  });

  it('finishes even when the database never opens', async () => {
    installCachesStub({});
    installHangingDb();

    const readings = await collectUnderFakeClock();

    expect(readings.dbAvailable).toBe(false);
    expect(readings.degraded.timedOut).toContain('indexeddb.open');
  });

  it('stops asking once storage has proved it is not answering', async () => {
    // The latch, and the reason it is not just a per-read timeout: a
    // device with a wedged store and a dozen downloads would otherwise pay
    // the budget once per read and take the whole collection budget to
    // say what it knew after three.
    installHangingCaches();
    installHangingDb();

    const readings = await collectUnderFakeClock();

    expect(readings.degraded.latched).toBe(true);
  });

  it('never leaves the panel saying "Checking…"', async () => {
    // The symptom exactly as reported: skeleton rows, a status line
    // reading "Checking…", and no way forward.
    installHangingCaches();
    installHangingDb();
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();

    document.querySelector('[data-offline-audit-run]').click();
    await vi.advanceTimersByTimeAsync(120000);

    const status = document.querySelector('[data-offline-audit-status]');
    expect(status.textContent).not.toBe('Checking…');
    // And a report, not an empty box: the rows it could not take are
    // dashes, which is a finding rather than a blank.
    expect(document.querySelector('[data-audit-summary]')).not.toBeNull();
  });
});

describe('a run that throws outright', () => {
  /*
   * `run()` is called unawaited from a click handler, so a throw anywhere
   * in the collection became an unhandled rejection — invisible on a
   * phone — and left the skeleton and "Checking…" on screen for ever.
   * A report that cannot be taken is itself a finding, and gets painted.
   */
  afterEach(() => {
    vi.restoreAllMocks();
    delete navigator.onLine;
    document.body.innerHTML = '';
  });

  async function runPanelWithBrokenCollect() {
    installCachesStub({});
    // A throw from outside any bounded read — `navigator.onLine` is read
    // when the readings are assembled, after the last of them. That is
    // what makes this the complement of the block above: `bounded` covers
    // the hang, this covers everything else that can go wrong in a
    // collector nobody is awaiting.
    Object.defineProperty(navigator, 'onLine', {
      configurable: true,
      get() {
        throw new TypeError('boom');
      },
    });
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      value: () => ({ matches: true }),
    });
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(() => document.querySelector('[data-audit-summary]'), {
      timeout: 5000,
    });
  }

  it('paints a report that says it could not run, and offers Copy', async () => {
    await runPanelWithBrokenCollect();

    const status = document.querySelector('[data-offline-audit-status]');
    expect(status.textContent).not.toBe('Checking…');
    // Copy is the only route this evidence has off a phone with no
    // devtools, so the run that went wrong is the one that must offer it.
    expect(document.querySelector('[data-offline-audit-copy]').hidden).toBe(false);
  });
});

describe('a run writes its reasons to the debug log', () => {
  /*
   * A recorded session used to show the page loading and nothing about
   * the check (staging, Android, 2026-11-03), so "The app opens: No" came
   * with no cause. Each row that is not Yes is now one line.
   */
  afterEach(() => {
    delete window.pwaDebugLog;
    document.body.innerHTML = '';
  });

  it('records the app-opens row with its reason', async () => {
    installCachesStub({});
    const record = vi.fn();
    window.pwaDebugLog = { on: true, record };
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(() => record.mock.calls.length > 0, { timeout: 5000 });

    const opens = record.mock.calls.find(([, , detail]) => detail.id === 'app-opens');
    expect(opens[0]).toBe('cache');
    expect(opens[1]).toBe('audit.row');
    expect(opens[2]).toMatchObject({ status: 'blocked', reason: 'absent' });
  });

  it('records both principals beside the page account on a mismatch', async () => {
    installCachesStub({});
    const record = vi.fn();
    window.pwaDebugLog = { on: true, record };
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = 'feedbeef-1111-2222-3333-444444444444';
    document.head.appendChild(meta);
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(() => record.mock.calls.length > 0, { timeout: 5000 });
    const opens = record.mock.calls.find(([, , detail]) => detail.id === 'app-opens');
    // No cached page here, so no stamp: the principal fields stay null.
    meta.remove();
    expect(opens[2]).toMatchObject({ stamped: null, current: null, page: null });
  });

  it('records nothing while recording is off', async () => {
    installCachesStub({});
    const record = vi.fn();
    window.pwaDebugLog = { on: false, record };
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(() => document.querySelector('[data-audit-summary]'), { timeout: 5000 });
    expect(record).not.toHaveBeenCalled();
  });
});

describe('canOpenMap — the offline page’s one way forward', () => {
  /*
   * `static/offline.html` tells its reader, in its own body copy, that
   * the interactive map is the part of Snowdesk built to work offline —
   * and then offers Retry, which is the one control that cannot succeed
   * without a signal. Someone whose map IS saved was being shown a dead
   * end. This is the probe that decides whether to offer the way out.
   *
   * It answers false on any doubt, because a link that lands the reader
   * back on this same page is worse than no link at all.
   */
  const ORIGIN = window.location.origin;

  afterEach(() => {
    document.body.innerHTML = '';
  });

  it('says yes when the map page is saved for whoever is signed in', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [
        { url: `${ORIGIN}/map/`, headers: { 'X-SW-Principal': 'anonymous' } },
      ],
    });

    expect(await audit.canOpenMap()).toBe(true);
  });

  it('says no when the saved copy belongs to another account', async () => {
    // The worker refuses such an entry, so following the link would land
    // the reader straight back on the offline page.
    installCachesStub({
      'snowdesk-shell-abc': [
        { url: `${ORIGIN}/map/`, headers: { 'X-SW-Principal': 'acct-99' } },
      ],
    });

    expect(await audit.canOpenMap()).toBe(false);
  });

  it('says no when the map page is not cached at all', async () => {
    installCachesStub({
      'snowdesk-shell-abc': [{ url: `${ORIGIN}/help/`, headers: {} }],
    });

    expect(await audit.canOpenMap()).toBe(false);
  });

  it('says no rather than hanging when storage stops answering', async () => {
    // Same rule as the report: this runs on page load, on the device
    // least able to answer, and must not leave the page waiting.
    vi.useFakeTimers();
    try {
      const never = () => new Promise(() => {});
      Object.defineProperty(window, 'caches', {
        value: { keys: never, has: never, open: never },
        configurable: true,
        writable: true,
      });

      const pending = audit.canOpenMap();
      await vi.advanceTimersByTimeAsync(120000);

      expect(await pending).toBe(false);
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('Sync now, on the area panels (SNOW-925/951, SNOW-1308)', () => {
  const SHELL = 'snowdesk-shell-abc';
  const REGION_ID = 'CH-4115';
  const AREA_ID = 'region-' + REGION_ID;
  // The date the fixture's HTML was rendered on, deliberately NOT today
  // and deliberately far from it: the plan is built from the CLIENT's
  // clock, and pinning that difference is what SNOW-925's review asked
  // for. A month back rather than a fixed date, so it can never fall
  // inside the download's window by accident and turn this assertion
  // into a calendar coincidence.
  const RENDERED_DAY = new Date(Date.now() - 30 * 86400000).toISOString().slice(0, 10);

  /** Today as the client reckons it — what the plan must actually use. */
  function clientDay() {
    const now = new Date();
    return (
      now.getFullYear() +
      '-' +
      String(now.getMonth() + 1).padStart(2, '0') +
      '-' +
      String(now.getDate()).padStart(2, '0')
    );
  }

  /** The panel, with the feed endpoints a server would have rendered. */
  const PANEL = `
    <div data-offline-audit
         data-regions-url="/api/regions.geojson"
         data-weather-url="/api/weather.geojson"
         data-weather-detail-url="/api/weather/__SHORTID__/detail/"
         data-favourites-url="/api/favourites.geojson"
         data-routes-url="/api/routes.geojson"
         data-community-reports-url="/api/community-reports.geojson"
         data-area-content-url="/api/area-content/"
         data-area-items-url="/api/area-items/"
         data-trip-page-url-template="/trips/__UUID__/"
         data-trip-route-url-template="/trips/__UUID__/route.geojson"
         data-ratings-url="/api/ratings/"
         data-rating-subdivisions-url="/api/rating-subdivisions/"
         data-region-sheet-url="/partials/region-sheet/XX-0000/"
         data-resort-sheet-url="/partials/place-sheet/resort/__SLUG__/"
         data-favourite-sheet-url="/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/"
         data-content-countries="ch fr"
         data-today="${RENDERED_DAY}">
      <button data-offline-audit-run></button>
      <div data-offline-audit-output hidden></div>
      <button data-offline-audit-copy hidden></button>
      <p data-offline-audit-status></p>
    </div>
  `;

  /**
   * What `/api/area-content/` answers for this area (SNOW-953).
   *
   * The selection is the server's now, so the fixture states its result:
   * the region the boundary covers and the one weather location inside
   * it. `OUTSIDEbbbb` — in the weather feed below, and 300 km away — is
   * absent for the same reason the server would leave it out.
   */
  const AREA_CONTENT = {
    regions: [{ id: REGION_ID, slug: 'martigny-verbier' }],
    weather: [{ short_id: 'INSIDEaaaaa' }],
    // SNOW-1318: one resort pinned inside the box.
    resorts: [{ slug: 'verbier' }],
  };

  /**
   * The reader's own things in the same rectangle (SNOW-965): a trip, and
   * a pin borrowing a forecast from outside the box.
   */
  const AREA_ITEMS = {
    trips: [{ uuid: 'trip-uuid-1' }],
    pins: [{ uuid: 'pin-1', forecast: { short_id: 'BORROWEDccc' } }],
  };

  /** One region whose polygon is the ground the area's tiles cover. */
  const REGIONS_CH = {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        properties: { id: REGION_ID, slug: 'martigny-verbier' },
        geometry: {
          type: 'Polygon',
          coordinates: [[[7.0, 46.0], [7.2, 46.0], [7.2, 46.2], [7.0, 46.2], [7.0, 46.0]]],
        },
      },
    ],
  };
  const WEATHER = {
    type: 'FeatureCollection',
    features: [
      {
        type: 'Feature',
        properties: { short_id: 'INSIDEaaaaa' },
        geometry: { type: 'Point', coordinates: [7.1, 46.1] },
      },
      {
        type: 'Feature',
        properties: { short_id: 'OUTSIDEbbbb' },
        geometry: { type: 'Point', coordinates: [9.8, 46.8] },
      },
    ],
  };

  /** The stored region record — the golden vector's z14 row. */
  function record(extra) {
    return {
      region_id: REGION_ID,
      name: 'Martigny',
      basemapKey: 'ign_plan',
      band: [10, 14],
      z: { 14: [8510, 8519, 5815, 5828] },
      deps: ['https://t/style.json'],
      savedAt: '2026-09-01T10:00:00.000Z',
      ...(extra || {}),
    };
  }

  /** `clientDay()` shifted by `delta` days, as an ISO key. */
  function dayFrom(delta) {
    return new Date(Date.parse(clientDay()) + delta * 86400000).toISOString().slice(0, 10);
  }

  /**
   * SNOW-1312: the season ratings the forward window is read off —
   * yesterday, today and tomorrow are published, as on an evening once
   * the next day's bulletin is out.
   */
  function seasonRatings() {
    return {
      [dayFrom(-1)]: { [REGION_ID]: 2 },
      [dayFrom(0)]: { [REGION_ID]: 3 },
      [dayFrom(1)]: { [REGION_ID]: 3 },
    };
  }

  let warmed;
  let frAhead = false;
  // SNOW-1308: whose `/api/area-items/` answer it is (X-Snowdesk-Principal).
  let itemsViewer = '';

  beforeEach(async () => {
    frAhead = false;
    itemsViewer = '';
    await import('../../static/js/basemap_download_core.js');
    // SNOW-1312: loaded on /offline/ for `latestKnownDate`.
    await import('../../static/js/calendar_core.js');
    warmed = [];
    window.pwaWarmCache = vi.fn(async (urls) => {
      warmed.push(urls);
      return { ok: urls.length, failed: 0, bytes: 1024 };
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url) => {
        const href = String(url);
        let body = { type: 'FeatureCollection', features: [] };
        if (href.includes('area-content')) body = AREA_CONTENT;
        if (href.includes('area-items')) body = AREA_ITEMS;
        if (href.includes('regions.geojson') && href.includes('country=ch')) {
          body = REGIONS_CH;
        }
        if (href.includes('weather.geojson')) body = WEATHER;
        if (href.startsWith('/api/ratings/?country=')) body = seasonRatings();
        // A forward day only France has published (Codex on #1319).
        if (href === '/api/ratings/?country=fr' && frAhead) {
          body = { ...seasonRatings(), [dayFrom(2)]: { 'FR-01': 2 } };
        }
        // SNOW-1308: the area-items answer names its viewer.
        const headers = {
          get: (name) =>
            name === 'X-Snowdesk-Principal' && href.includes('area-items') ? itemsViewer : null,
        };
        return { ok: true, headers, json: async () => body };
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.pwaWarmCache;
  });

  /** The area's panel, as painted now. */
  function areaPanel() {
    return document.querySelector('[data-journey-panel="' + AREA_ID + '"]');
  }

  /**
   * Mount the report and the panels, run the check, and hand back the
   * area's panel — where Sync now lives since SNOW-1308.
   */
  async function runPanelWithArea(overrides) {
    installCachesStub({
      [SHELL]: [],
      'snowdesk-basemap-pinned-region-CH-4115': [
        { url: 'https://t/style.json' },
        { url: 'https://t/14/8515/5822.pbf' },
      ],
    });
    await seedMeta({ 'basemap.regions': [record(overrides)] });
    document.body.innerHTML = PANEL + JOURNEY_HOST;
    audit.init();
    window.pwaOfflineJourney.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(
      () => document.querySelector('[data-offline-audit-output] [data-audit-summary]'),
      { timeout: 5000 },
    );
    await vi.waitUntil(
      () => {
        const panel = areaPanel();
        const sync = panel && panel.querySelector('[data-journey-sync]');
        return sync && !sync.disabled ? panel : null;
      },
      { timeout: 5000 },
    );
    return areaPanel();
  }

  it('offers the control on an area whose content is behind', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    const button = row.querySelector('[data-journey-sync]');
    expect(button.hidden).toBe(false);
    expect(button.getAttribute('data-journey-sync')).toBe(AREA_ID);
  });

  it('offers it on an area that is already fresh too (SNOW-951)', async () => {
    // SNOW-925 withheld it here, on the reasoning that "download
    // everything for offline" must not mean "download it all again".
    // SNOW-951 reversed that: the control is now also what a per-area
    // "sync now" lands on, and to someone about to lose signal "fresh" is
    // an inference from a stamp while the thing they are going to rely on
    // is the data.
    const row = await runPanelWithArea({
      contentAt: new Date().toISOString(),
    });

    expect(row.querySelector('[data-journey-sync]').hidden).toBe(false);
  });

  it('is on the panel, and the report carries no area row (SNOW-1308)', async () => {
    // The report's "Map downloads" section moved to the panels whole —
    // its rows, its control and its notes — so the report is about the
    // app and the map, and the area is answered once, above it.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    expect(document.querySelector('[data-audit-row^="area:"]')).toBeNull();
    expect(document.querySelector('[data-offline-audit-output]').textContent).not.toContain(
      'Map downloads',
    );
    // A stale area's panel names the remedy on its verdict line.
    expect(row.getAttribute('data-journey-verdict-state')).toBe('refresh');
    expect(row.querySelector('button[data-journey-fix]').getAttribute('data-journey-fix')).toBe(
      AREA_ID,
    );
  });

  it('warms the map shell at /map/ first when the app would not open', async () => {
    // The shell cache in this fixture is empty, so step 1 runs. Since
    // SNOW-1047 the map is /map/; `/` is the homepage and warming it would
    // record a completion with the app still unopenable offline.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    expect(warmed[0]).toEqual(['/map/']);
  });

  it('fetches the bulletins and weather inside the boundary, and no tile', async () => {
    // THE payload. The tiles are already here, cost megabytes, and cannot
    // have changed — re-fetching them over the connection this whole
    // feature exists for is the waste SNOW-924's repair-not-run design
    // removed.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
    // SNOW-965: dated, the url the map's sheet asks for — see the
    // server-day test below for which day.
    expect(urls.some((url) => url.startsWith('/api/weather/INSIDEaaaaa/detail/?date='))).toBe(
      true,
    );
    // Narrowed by the boundary: there are ~550 weather locations across
    // the estate and this area contains one of them.
    expect(urls.some((url) => url.includes('OUTSIDEbbbb'))).toBe(false);
    expect(urls.some((url) => url.includes('.pbf'))).toBe(false);
  });

  it("fetches the reader's trips and borrowed forecasts too (SNOW-965)", async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/trips/trip-uuid-1/');
    expect(urls).toContain('/trips/trip-uuid-1/route.geojson');
    expect(urls).toContain('/api/weather/BORROWEDccc/detail/?date=' + RENDERED_DAY);
  });

  it("adds each pin's own place sheet, dated with the server's day (SNOW-1313)", async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/partials/place-sheet/favourite/pin-1/?d=' + RENDERED_DAY);
  });

  it("dates weather sheets with the server's day, not this device's (SNOW-965)", async () => {
    // The map's sheet asks with its rendered `data-today`, and the worker
    // answers a sheet offline on an exact url only. The fixture's
    // `data-today` is a month away from the device clock — a timezone or a
    // midnight in miniature — and the sheets must still carry the server's
    // day, while the bulletins keep the press-time rule above.
    expect(RENDERED_DAY).not.toBe(clientDay());
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/api/weather/INSIDEaaaaa/detail/?date=' + RENDERED_DAY);
    expect(urls).toContain('/api/weather/BORROWEDccc/detail/?date=' + RENDERED_DAY);
    expect(urls.some((url) => url.includes('?date=' + clientDay()))).toBe(false);
    expect(urls).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
  });

  it('treats an unanswered area-items request as a shortfall (SNOW-965)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.fetch.mockImplementation(async (url) => {
      const href = String(url);
      if (href.includes('area-items')) return { ok: false, json: async () => null };
      if (href.includes('area-content')) return { ok: true, json: async () => AREA_CONTENT };
      return { ok: true, json: async () => ({ type: 'FeatureCollection', features: [] }) };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('resolves the bulletin day at press time, not from the rendered page', async () => {
    // SNOW-925 review: `data-today` is the date the HTML was rendered on,
    // and this page is warmed into the shell and reopened from cache — so
    // on a tab left open across midnight, or a cached copy reconnecting
    // the next morning, it names yesterday. The first cut warmed
    // yesterday's bulletins and then stamped a completion, after which the
    // report called the area fresh and took the control away with today's
    // bulletins never saved.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls.some((url) => url.includes('/' + RENDERED_DAY + '/'))).toBe(false);
    expect(urls.some((url) => url.includes('/' + clientDay() + '/'))).toBe(true);
  });

  it('treats an unanswered area-content request as a shortfall', async () => {
    // SNOW-953: the plan is one request now, so a plan that could not be
    // made is EVERY bulletin and every sheet missing — and the warm of the
    // feeds around it still succeeds, so nothing in the tally says so. A
    // stamped completion here would take the control away from an area
    // holding none of its documents. The same standard SNOW-925 held the
    // weather manifest to, applied to the one read that replaced it.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.fetch.mockImplementation(async (url) => {
      const href = String(url);
      if (href.includes('area-content')) return { ok: false, json: async () => null };
      if (href.includes('weather.geojson')) return { ok: true, json: async () => WEATHER };
      return { ok: true, json: async () => ({ type: 'FeatureCollection', features: [] }) };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it.each([
    ['missing', undefined],
    ['malformed', { slug: 'verbier' }],
  ])('treats an answer with `resorts` %s as a shortfall (SNOW-1318)', async (_label, resorts) => {
    // An answer from before the field would plan no resort sheets while
    // every url it does name lands.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.fetch.mockImplementation(async (url) => {
      const href = String(url);
      if (href.includes('area-content')) {
        return { ok: true, json: async () => ({ ...AREA_CONTENT, resorts }) };
      }
      if (href.includes('weather.geojson')) return { ok: true, json: async () => WEATHER };
      return { ok: true, json: async () => ({ type: 'FeatureCollection', features: [] }) };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('bounds the manifest fetches, so a stalled connection cannot hang it', async () => {
    // SNOW-925 review: unlike `pwaWarmCache` these preliminary requests
    // went through no budget at all, so a connection that stalls without
    // rejecting — a captive portal, a lift — could leave the operation
    // pending for the browser's full network timeout, with `running` true,
    // the button disabled, and neither the failure message nor the
    // verification re-run ever reached.
    //
    // Asserted on the WIRING rather than by advancing a clock: the budget
    // is a constant, and a timer test for it was flaky under the full
    // suite. What matters is that every one of these fetches is abortable.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.fetch.mockClear();

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => window.fetch.mock.calls.length > 0, { timeout: 5000 });
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const manifests = window.fetch.mock.calls.filter((call) =>
      /area-content/.test(String(call[0])),
    );
    expect(manifests.length).toBeGreaterThan(0);
    for (const [url, init] of manifests) {
      expect(init && init.signal, String(url)).toBeInstanceOf(AbortSignal);
    }
  });

  it('takes the four overlay feeds along with it', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    for (const feed of [
      '/api/weather.geojson',
      '/api/favourites.geojson',
      '/api/routes.geojson',
      '/api/community-reports.geojson',
    ]) {
      expect(urls).toContain(feed);
    }
  });

  it('still warms every country outline, without planning from any of them', async () => {
    // Two facts that used to be one. The map needs all four countries'
    // outlines offline, so they are still fetched and warmed — but the
    // PLAN comes from `/api/area-content/`, which selects over every
    // boundary the server holds. Before SNOW-953 a country feed that
    // failed left the plan silently short of that country's bulletins
    // (SNOW-931); now a feed that fails to warm is counted by `warm`'s own
    // tally and nothing else depends on it.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/api/regions.geojson?country=ch');
    expect(urls).toContain('/api/regions.geojson?country=fr');
    const asked = window.fetch.mock.calls.map((call) => String(call[0]));
    expect(asked.some((url) => url.includes('area-content'))).toBe(true);
    // No country's OUTLINE is fetched to plan from (the season ratings are
    // read for the forward window, SNOW-1312 — a different feed).
    expect(
      asked.some((url) => url.includes('regions.geojson') && url.includes('country=fr')),
    ).toBe(false);
  });

  it('takes today and the published forward days, never before (SNOW-1312)', async () => {
    // "You're looking forward out in the field, not back." Yesterday is in
    // the season payload and is still not taken, for any kind of content.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    expect(urls).toContain('/ch-4115/martigny-verbier/' + dayFrom(0) + '/');
    expect(urls).toContain('/ch-4115/martigny-verbier/' + dayFrom(1) + '/');
    expect(urls.some((url) => url.includes(dayFrom(-1)))).toBe(false);
  });

  it('reaches a forward day any content country has published (SNOW-1312)', async () => {
    // The map merges every country into its season payload, so a day
    // France has issued and Switzerland has not is in its window too.
    frAhead = true;
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    expect(warmed.flat()).toContain('/partials/region-sheet/ch-4115/?d=' + dayFrom(2));
  });

  it('derives the same days as the map download (SNOW-1312)', async () => {
    // One window, two entry points: the shared core over the same ceiling.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const days = warmed
      .flat()
      .map((url) => /^\/ch-4115\/martigny-verbier\/(\d{4}-\d{2}-\d{2})\/$/.exec(url))
      .filter(Boolean)
      .map((match) => match[1]);
    const core = window.pwaBasemapDownloadCore;
    const mapDays = core.forwardContentDays(
      clientDay(),
      window.pwaCalendarCore.latestKnownDate(seasonRatings(), clientDay()),
      null,
    );
    expect(days).toEqual(mapDays);
  });

  it('takes the region sheets and dated ratings for those days (SNOW-1312)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    for (const delta of [0, 1]) {
      expect(urls).toContain('/partials/region-sheet/ch-4115/?d=' + dayFrom(delta));
      // SNOW-1318: and each resort's place sheet, as the map's download.
      expect(urls).toContain('/partials/place-sheet/resort/verbier/?d=' + dayFrom(delta));
      expect(urls).toContain('/api/ratings/?d=' + dayFrom(delta) + '&country=ch');
    }
    // And the season payloads the scrubber paints every day from.
    expect(urls).toContain('/api/ratings/?country=ch');
    expect(urls).toContain('/api/ratings/?country=fr');
    expect(urls.some((url) => url.includes('?d=' + dayFrom(-1)))).toBe(false);
  });

  it('takes the sub-levels beside the ratings, as the map\'s download (SNOW-1529)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    const urls = warmed.flat();
    for (const delta of [0, 1]) {
      expect(urls).toContain('/api/rating-subdivisions/?d=' + dayFrom(delta) + '&country=ch');
    }
    expect(urls).toContain('/api/rating-subdivisions/?country=ch');
    expect(urls).toContain('/api/rating-subdivisions/?country=fr');
  });

  it('takes no problem-terrain feed for an area without terrain tiles (SNOW-1379)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    expect(warmed.flat().some((url) => url.startsWith('/api/problem-terrain/'))).toBe(false);
  });

  it('takes the problem-terrain feed per forward day for a terrain area, and stamps it (SNOW-1379)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z', terrain: true });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

    // map.js's own url, `d` alone — the worker answers it exactly.
    const days = [0, 1].map((delta) => '/api/problem-terrain/?d=' + dayFrom(delta));
    expect(warmed.flat().filter((url) => url.startsWith('/api/problem-terrain/'))).toEqual(days);
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentAt !== '2026-09-01T10:00:00.000Z';
      },
      { timeout: 5000 },
    );
    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].items.problemTerrain).toEqual(days);
  });

  it('counts a sheet or ratings warm that fails against the area (SNOW-1312)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.pwaWarmCache.mockImplementation(async (urls) => {
      warmed.push(urls);
      const failed = urls.filter(
        (url) => url.startsWith('/partials/region-sheet/') || url.startsWith('/api/ratings/?d='),
      ).length;
      return { ok: urls.length - failed, failed, bytes: 10 };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('counts a resort sheet that fails to warm against the area (SNOW-1318)', async () => {
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.pwaWarmCache.mockImplementation(async (urls) => {
      warmed.push(urls);
      const failed = urls.filter((url) => url.startsWith('/partials/place-sheet/resort/')).length;
      return { ok: urls.length - failed, failed, bytes: 10 };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('stamps the record and re-checks, so the report is the receipt', async () => {
    // Nothing else on the site claims a download succeeded without
    // verifying it, and this is not going to be the first thing that does.
    //
    // SNOW-1308 review: the area is A's, and B is the one signed in and
    // syncing — so the names stamped are B's, and say so.
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = 'acct-B';
    document.head.appendChild(meta);
    onTestFinished(() => meta.remove());
    itemsViewer = 'acct-B';
    const row = await runPanelWithArea({
      contentAt: '2026-09-01T10:00:00.000Z',
      principal: 'acct-A',
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentAt !== '2026-09-01T10:00:00.000Z';
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentIncomplete).toBeUndefined();
    // SNOW-1308: the reader's things the sync expected, stamped by the
    // shared rule — the same `areaItemExpectation` the map's syncs stamp
    // (tests/js/test_map_download_content.js), over this page's templates.
    const { principal, problemTerrain, ...names } = stored.value[0].items;
    // SNOW-1379: no problem-terrain days for an area without terrain tiles.
    expect(problemTerrain).toEqual([]);
    // Stamped with the syncing session's principal (SNOW-1308 review) —
    // this page's `pwa-user-id`, set to 'acct-B' below.
    expect(principal).toBe('acct-B');
    expect(names).toEqual(
      window.pwaBasemapDownloadCore.areaItemExpectation(AREA_ITEMS, {
        tripPage: '/trips/__UUID__/',
        tripRoute: '/trips/__UUID__/route.geojson',
        weatherDetail: '/api/weather/__SHORTID__/detail/',
        weatherDay: RENDERED_DAY,
        favouriteSheet: '/partials/place-sheet/favourite/00000000-0000-0000-0000-000000000000/',
      }),
    );
    expect(stored.value[0].items.trips[0].urls).toEqual([
      '/trips/trip-uuid-1/',
      '/trips/trip-uuid-1/route.geojson',
    ]);
    // And the panel re-reads storage: its bulletins stage is Yes. SNOW-951:
    // it keeps its control, because the control is the way to ask for
    // this area again, whatever the reading just found.
    await vi.waitUntil(
      () =>
        areaPanel()
          ?.querySelector('[data-journey-stage="conditions"]')
          ?.getAttribute('data-journey-status') === 'yes',
      { timeout: 5000 },
    );
    expect(areaPanel().querySelector('[data-journey-sync]').hidden).toBe(false);
  });

  it("never attributes another account's answer to this page's (SNOW-1308 review)", async () => {
    // This page was rendered for A; a sign-in in another tab made the
    // cookie B's, so /api/area-items/ answered for B. The names are stamped
    // with no principal, and the panels name nothing.
    const meta = document.createElement('meta');
    meta.name = 'pwa-user-id';
    meta.content = 'acct-A';
    document.head.appendChild(meta);
    onTestFinished(() => meta.remove());
    itemsViewer = 'acct-B';
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return !!stored.value[0].items;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].items.principal).toBe('');
  });

  it('records the shortfall when the warm falls short', async () => {
    // SNOW-932's durable flag, written from this entry point too — one
    // meaning, two entry points, so a refresh from here and a refresh
    // from the map's roundel cannot leave the record disagreeing.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    window.pwaWarmCache.mockImplementationOnce(async (urls) => {
      warmed.push(urls);
      return { ok: 1, failed: 2, bytes: 10 };
    });

    row.querySelector('[data-journey-sync]').click();
    await vi.waitUntil(
      async () => {
        const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
        return stored.value[0].contentIncomplete === true;
      },
      { timeout: 5000 },
    );

    const stored = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(stored.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('is offered before anyone runs the check (SNOW-1308)', async () => {
    // The panels are answered on load from one read of storage, so the
    // control is there without pressing Run the check — and the report
    // stays unpainted until someone does.
    installCachesStub({
      [SHELL]: [],
      'snowdesk-basemap-pinned-region-CH-4115': [
        { url: 'https://t/style.json' },
        { url: 'https://t/14/8515/5822.pbf' },
      ],
    });
    await seedMeta({ 'basemap.regions': [record({ contentAt: '2026-09-01T10:00:00.000Z' })] });
    document.body.innerHTML = PANEL + JOURNEY_HOST;
    audit.init();
    window.pwaOfflineJourney.init();

    await vi.waitUntil(() => areaPanel(), { timeout: 5000 });

    expect(areaPanel().querySelector('[data-journey-sync]').hidden).toBe(false);
    expect(document.querySelector('[data-audit-summary]')).toBeNull();
  });

  it('queues a refresh asked for mid-run, so a Remove still repaints (SNOW-1308 review)', async () => {
    // A refresh used to be dropped while a run held the panel. The run
    // below has read the area and is waiting on its last reading when the
    // area is removed and a refresh asked for; the run then paints what it
    // read, and only the queued refresh can take the panel away.
    const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
    expect(row).not.toBeNull();
    const storage = navigator.storage;
    let release;
    let reached = false;
    Object.defineProperty(navigator, 'storage', {
      configurable: true,
      value: {
        estimate: () =>
          new Promise((resolve) => {
            reached = true;
            release = () => resolve({ usage: 1, quota: 2 });
          }),
      },
    });
    try {
      document.querySelector('[data-offline-audit-run]').click();
      await vi.waitUntil(() => reached, { timeout: 5000 });

      await window.pwaDb.put('meta:app', { key: 'basemap.regions', value: [] });
      installCachesStub({ [SHELL]: [] });
      const refreshed = window.pwaOfflineAudit.refresh();
      Object.defineProperty(navigator, 'storage', { configurable: true, value: storage });
      release();
      await refreshed;

      expect(areaPanel()).toBeNull();
      expect(document.querySelector('[data-journey-empty]').hidden).toBe(false);
    } finally {
      Object.defineProperty(navigator, 'storage', { configurable: true, value: storage });
    }
  });

  it('is not offered on a host with no endpoints rendered', async () => {
    // static/offline.html has no server to render them — and no
    // connection either, which is the whole reason it exists. A control
    // there would offer a fetch that cannot arrive.
    installCachesStub({
      [SHELL]: [],
      'snowdesk-basemap-pinned-region-CH-4115': [
        { url: 'https://t/style.json' },
        { url: 'https://t/14/8515/5822.pbf' },
      ],
    });
    await seedMeta({
      'basemap.regions': [record({ contentAt: '2026-09-01T10:00:00.000Z' })],
    });
    document.body.innerHTML = `
      <div data-offline-audit>
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <p data-offline-audit-status></p>
      </div>
    ` + JOURNEY_HOST;
    audit.init();
    window.pwaOfflineJourney.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(
      () => document.querySelector('[data-offline-audit-output] [data-audit-summary]'),
      { timeout: 5000 },
    );
    await vi.waitUntil(() => areaPanel(), { timeout: 5000 });

    expect(areaPanel().querySelector('[data-journey-sync]').hidden).toBe(true);
    // Its "tap to fix" goes to the page that can fetch, and runs there.
    expect(areaPanel().querySelector('[data-journey-fix-link]').getAttribute('href')).toBe(
      '/offline/?sync=' + AREA_ID,
    );
  });

  describe('a Sync from this page keeps its own log (SNOW-1582)', () => {
    beforeAll(async () => {
      await import('../../static/js/download_run_log_core.js');
      await import('../../static/js/download_run_log.js');
    });

    beforeEach(async () => {
      await window.pwaDb.clear('log:download_runs');
    });

    /** Press Sync now and hand back the run it logged, once it ended. */
    async function syncAndReadRun(row) {
      row.querySelector('[data-journey-sync]').click();
      await vi.waitUntil(
        async () => {
          const runs = await window.pwaDownloadRunLog.runs(AREA_ID);
          return runs.length > 0 && runs[0].outcome !== 'running';
        },
        { timeout: 5000 },
      );
      const runs = await window.pwaDownloadRunLog.runs(AREA_ID);
      expect(runs).toHaveLength(1);
      return runs[0];
    }

    it('writes one sync entry with its content-plan and warm stages', async () => {
      const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
      const run = await syncAndReadRun(row);
      expect(run).toMatchObject({ areaId: AREA_ID, kind: 'sync', outcome: 'ok' });
      expect(run.stages.map((stage) => stage.stage)).toEqual(['content-plan', 'warm']);
      expect(run.stages[0]).toMatchObject({ planned: 2, ok: 2, reason: null });
      const planned = warmed.reduce((sum, urls) => sum + urls.length, 0);
      expect(run.stages[1]).toMatchObject({ planned, ok: planned, failed: 0 });
      expect(run.failures).toEqual([]);
    });

    it('logs a plan request that 404s, by path, and fails the run', async () => {
      const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
      window.fetch.mockImplementation(async (url) => {
        const href = String(url);
        if (href.includes('area-items')) return { ok: false, status: 404, json: async () => null };
        if (href.includes('area-content')) return { ok: true, status: 200, json: async () => AREA_CONTENT };
        return { ok: true, status: 200, json: async () => ({ type: 'FeatureCollection', features: [] }) };
      });
      const run = await syncAndReadRun(row);
      expect(run.outcome).toBe('failed');
      expect(run.stages[0]).toMatchObject({ stage: 'content-plan', planned: 2, ok: 1, reason: 'short' });
      expect(run.failures).toEqual([
        { stage: 'content-plan', path: '/api/area-items/', status: 404, kind: 'not-found', detail: 'status' },
      ]);
    });

    it('logs a rejected plan request as no connection', async () => {
      const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
      window.fetch.mockImplementation(async (url) => {
        const href = String(url);
        if (href.includes('area-content')) throw new TypeError('Failed to fetch');
        if (href.includes('area-items')) return { ok: true, status: 200, json: async () => AREA_ITEMS };
        return { ok: true, status: 200, json: async () => ({ type: 'FeatureCollection', features: [] }) };
      });
      const run = await syncAndReadRun(row);
      expect(run.outcome).toBe('failed');
      expect(run.failures).toEqual([
        { stage: 'content-plan', path: '/api/area-content/', status: null, kind: 'connection', detail: 'Failed to fetch' },
      ]);
    });

    it('keeps every failure the worker reports from the warm', async () => {
      const row = await runPanelWithArea({ contentAt: '2026-09-01T10:00:00.000Z' });
      window.pwaWarmCache.mockImplementation(async (urls) => {
        warmed.push(urls);
        return {
          ok: urls.length - 1,
          failed: 1,
          failures: [{ url: urls[0] + '?x=1', status: 503, why: 'other', detail: 'status' }],
        };
      });
      const run = await syncAndReadRun(row);
      expect(run.outcome).toBe('failed');
      const warm = run.stages.find((stage) => stage.stage === 'warm');
      expect(warm.failed).toBe(warmed.length);
      expect(run.failures).toHaveLength(warmed.length);
      expect(run.failures[0]).toMatchObject({ stage: 'warm', status: 503, kind: 'server' });
      expect(run.failures.every((f) => !f.path.includes('?'))).toBe(true);
    });
  });

  describe('?sync= — the handover from the network menu (SNOW-951)', () => {
    /**
     * Mount the panel at `/offline/?sync=<requested>` and let it run
     * itself.
     *
     * No press on "Run the check" here, unlike `runPanelWithArea` above:
     * what is under test is precisely that arriving with the parameter
     * takes the report and then acts on it, with the user having pressed
     * nothing on this page.
     */
    async function arriveWithSync(requested, overrides) {
      installCachesStub({
        [SHELL]: [],
        'snowdesk-basemap-pinned-region-CH-4115': [
          { url: 'https://t/style.json' },
          { url: 'https://t/14/8515/5822.pbf' },
        ],
      });
      await seedMeta({ 'basemap.regions': [record(overrides)] });
      window.history.replaceState(null, '', '/offline/?sync=' + requested);
      document.body.innerHTML = PANEL;
      audit.init();
    }

    afterEach(() => {
      window.history.replaceState(null, '', '/');
    });

    it('updates the area a bucket id names', async () => {
      await arriveWithSync(AREA_ID, { contentAt: '2026-09-01T10:00:00.000Z' });

      await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

      expect(warmed.flat()).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
    });

    it('updates the area a bare REGION id names', async () => {
      // The menu reads its rows out of two IndexedDB stores, where a
      // region carries `region_id` and a custom area carries the bucket
      // id itself. Resolving between the two forms belongs here, where
      // `areaIdForRegion` is — that format is deliberately never
      // assembled by hand.
      await arriveWithSync(REGION_ID, { contentAt: '2026-09-01T10:00:00.000Z' });

      await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

      expect(warmed.flat()).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
    });

    it('runs for an area the report calls fresh', async () => {
      // The reason `completableArea` dropped its freshness exclusion: a
      // press that silently does nothing is exactly the outcome someone
      // about to lose signal took the action to rule out.
      await arriveWithSync(AREA_ID, { contentAt: new Date().toISOString() });

      await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

      expect(warmed.flat()).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
    });

    it('still renders the report for an area it cannot update', async () => {
      // An area whose TILES do not verify is offered no control — this
      // page has no loaded basemap style and cannot mend them — so
      // nothing runs. The report is the honest answer, and it names the
      // remedy.
      installCachesStub({
        [SHELL]: [],
        'snowdesk-basemap-pinned-region-CH-4115': [{ url: 'https://t/14/8515/5822.pbf' }],
      });
      await seedMeta({
        'basemap.regions': [record({ contentAt: '2026-09-01T10:00:00.000Z' })],
      });
      window.history.replaceState(null, '', '/offline/?sync=' + AREA_ID);
      document.body.innerHTML = PANEL;
      audit.init();

      await vi.waitUntil(
        () => document.querySelector('[data-offline-audit-output] [data-audit-summary]'),
        { timeout: 5000 },
      );

      expect(document.querySelector('[data-audit-row^="area:"]')).toBeNull();
      expect(warmed).toHaveLength(0);
    });

    it('takes the parameter out of the address bar', async () => {
      // So a reload does not re-run a fetch the user asked for once — and
      // so a second bound host on the same page finds nothing to take.
      await arriveWithSync(AREA_ID, { contentAt: '2026-09-01T10:00:00.000Z' });

      await vi.waitUntil(() => warmed.length > 0, { timeout: 5000 });

      expect(window.location.search).toBe('');
      expect(window.location.pathname).toBe('/offline/');
    });

    describe('?sync=all — Get ready for offline (SNOW-1141)', () => {
      afterEach(async () => {
        delete window.pwaMutationQueue;
        const db = window.pwaDb;
        for (const row of (await db.getAll('queue:mutations')) || []) {
          await db.delete('queue:mutations', row.id);
        }
      });

      /** The status line under the report, once it says something. */
      async function statusOnceSettled(pattern) {
        const status = () => document.querySelector('[data-offline-audit-status]').textContent;
        await vi.waitUntil(() => pattern.test(status()), { timeout: 5000 });
        return status();
      }

      it('drains the queue first, then runs every area, and says how many are ready', async () => {
        // CH-4115 draws, so this page can fetch its content; CH-4116's
        // bucket holds a tile but not its style, so it does not verify —
        // this page cannot mend tiles, and that area is not ready.
        installCachesStub({
          [SHELL]: [],
          'snowdesk-basemap-pinned-region-CH-4115': [
            { url: 'https://t/style.json' },
            { url: 'https://t/14/8515/5822.pbf' },
          ],
          'snowdesk-basemap-pinned-region-CH-4116': [{ url: 'https://t/14/8515/5822.pbf' }],
        });
        await seedMeta({
          'basemap.regions': [
            record({ contentAt: '2026-09-01T10:00:00.000Z' }),
            record({ region_id: 'CH-4116', name: 'Sion', contentAt: '2026-09-01T10:00:00.000Z' }),
          ],
        });
        const order = [];
        window.pwaMutationQueue = {
          drain: vi.fn(async () => {
            order.push('drain');
          }),
        };
        window.pwaWarmCache.mockImplementation(async (urls) => {
          order.push('warm');
          warmed.push(urls);
          return { ok: urls.length, failed: 0, bytes: 1024 };
        });
        window.history.replaceState(null, '', '/offline/?sync=all');
        document.body.innerHTML = PANEL;
        audit.init();

        const said = await statusOnceSettled(/^\d+ of \d+ ready/);

        expect(order[0]).toBe('drain');
        expect(order).toContain('warm');
        expect(warmed.flat()).toContain('/ch-4115/martigny-verbier/' + clientDay() + '/');
        expect(said).toBe('1 of 2 ready');
        expect(window.location.search).toBe('');
      });

      it('warms the missing map shell once for the whole run, not once per area', async () => {
        // SNOW-1141 review: the report the run holds was taken before it,
        // so it keeps saying the app cannot open after the first area has
        // warmed `/map/` — and each later area fetched it again.
        installCachesStub({
          [SHELL]: [],
          'snowdesk-basemap-pinned-region-CH-4115': [
            { url: 'https://t/style.json' },
            { url: 'https://t/14/8515/5822.pbf' },
          ],
          'snowdesk-basemap-pinned-region-CH-4116': [
            { url: 'https://t/style.json' },
            { url: 'https://t/14/8515/5822.pbf' },
          ],
        });
        await seedMeta({
          'basemap.regions': [
            record({ contentAt: '2026-09-01T10:00:00.000Z' }),
            record({ region_id: 'CH-4116', name: 'Sion', contentAt: '2026-09-01T10:00:00.000Z' }),
          ],
        });
        window.pwaMutationQueue = { drain: vi.fn(async () => {}) };
        window.pwaWarmCache.mockImplementation(async (urls) => {
          warmed.push(urls);
          return { ok: urls.length, failed: 0, bytes: 1024 };
        });
        window.history.replaceState(null, '', '/offline/?sync=all');
        document.body.innerHTML = PANEL;
        audit.init();

        // Anchored: an unanchored /ready/i also matches the in-progress
        // "Getting ready… (1 of 2)" and settled before the run had (SNOW-1159).
        const said = await statusOnceSettled(/^Ready —/);

        const shellWarms = warmed.filter((urls) => urls.length === 1 && urls[0] === '/map/');
        expect(shellWarms).toHaveLength(1);
        expect(said).toBe('Ready — 2 areas up to date');
      });

      it('names the stage each area is on, warming one stage at a time (SNOW-1415)', async () => {
        const seen = [];
        const observer = new MutationObserver(() => {
          const status = document.querySelector('[data-offline-audit-status]');
          if (status) seen.push(status.textContent);
        });
        observer.observe(document.body, { subtree: true, childList: true, characterData: true });
        const batches = [];
        window.pwaWarmCache.mockImplementation(async (urls) => {
          batches.push(urls);
          warmed.push(urls);
          return { ok: urls.length, failed: 0, bytes: 1024 };
        });
        window.pwaMutationQueue = { drain: vi.fn(async () => {}) };
        await arriveWithSync('all', { contentAt: '2026-09-01T10:00:00.000Z' });

        await statusOnceSettled(/^Ready —/);
        observer.disconnect();

        expect(seen).toContain('Saving bulletins… (1 of 1)');
        const bulletin = '/ch-4115/martigny-verbier/' + clientDay() + '/';
        const withBulletin = batches.find((urls) => urls.includes(bulletin));
        expect(withBulletin).toBeTruthy();
        expect(withBulletin.some((url) => url.includes('/detail/'))).toBe(false);
      });

      it('names the edits the drain left behind, after re-checking every area', async () => {
        await arriveWithSync('all', { contentAt: '2026-09-01T10:00:00.000Z' });
        // Queued before the drain, and still there after it: the stub
        // sends nothing.
        await window.pwaDb.put('queue:mutations', { status: 'pending' });
        await window.pwaDb.put('queue:mutations', { status: 'pending' });
        window.pwaMutationQueue = { drain: vi.fn(async () => {}) };

        const said = await statusOnceSettled(/waiting/);

        expect(window.pwaMutationQueue.drain).toHaveBeenCalledTimes(1);
        expect(said).toBe('Ready — 1 area up to date · 2 changes still waiting to send');
      });
    });

    it('does nothing at all without the parameter', async () => {
      installCachesStub({ [SHELL]: [] });
      await seedMeta({
        'basemap.regions': [record({ contentAt: '2026-09-01T10:00:00.000Z' })],
      });
      document.body.innerHTML = PANEL;
      audit.init();
      await new Promise((resolve) => setTimeout(resolve, 50));

      // The report is taken when the user asks for it, and nothing else
      // on this page runs on load.
      expect(document.querySelector('[data-audit-summary]')).toBeNull();
      expect(warmed).toHaveLength(0);
    });
  });
});

describe('the verified stamp (SNOW-1415)', () => {
  const record = (extra) => ({
    region_id: 'CH-4115',
    name: 'Martigny',
    savedAt: '2026-09-01T10:00:00.000Z',
    ...(extra || {}),
  });

  it('merges what the panels read onto the area\'s record', async () => {
    await seedMeta({ 'basemap.regions': [record({ contentAt: '2026-09-01T10:00:00.000Z' })] });

    await audit.stampVerified('region-CH-4115', { at: '2026-09-01T11:00:00.000Z', map: 'yes' });

    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(row.value[0].verified).toEqual({ at: '2026-09-01T11:00:00.000Z', map: 'yes' });
    expect(row.value[0].contentAt).toBe('2026-09-01T10:00:00.000Z');
  });

  it('writes nothing for a reading that claims nothing', async () => {
    await seedMeta({ 'basemap.regions': [record()] });

    await audit.stampVerified('region-CH-4115', null);

    const row = await window.pwaDb.get('meta:app', 'basemap.regions');
    expect(row.value[0].verified).toBeUndefined();
  });
});

describe('copyReport — the Downloads sheet’s Copy report (SNOW-1488)', () => {
  const TEMPLATE = 'https://terrain.example/v1/{z}/{x}/{y}.png';
  const BBOX = [7.2, 46.08, 7.24, 46.1];

  beforeAll(async () => {
    await import('../../static/js/basemap_download_core.js');
    await import('../../static/js/slope_classes_core.js');
    await import('../../static/js/terrain_coverage.js');
    await import('../../static/js/terrain_filter_core.js');
  });

  afterEach(() => {
    vi.restoreAllMocks();
    document.body.innerHTML = '';
  });

  /**
   * Count the report texts made, through a copy of the (frozen) core that
   * stands in for it until the test ends (SNOW-1634).
   */
  function spyOnReportText() {
    const core = window.pwaOfflineAuditCore;
    const reportText = vi.fn((...args) => core.reportText(...args));
    window.pwaOfflineAuditCore = { ...core, reportText };
    onTestFinished(() => {
      window.pwaOfflineAuditCore = core;
    });
    return reportText;
  }

  /** Put `writeText` on the clipboard, recording what it is handed. */
  function stubClipboard(writeText) {
    Object.defineProperty(navigator, 'clipboard', {
      value: { writeText },
      configurable: true,
    });
  }

  async function seedVerbier() {
    await seedMeta({
      'basemap.customAreas': [
        {
          id: 'custom-c1',
          name: 'Verbier',
          bbox: BBOX,
          band: [10, 14],
          terrain: true,
          deps: ['https://t/style.json'],
        },
      ],
    });
  }

  it('copies the text /offline/’s Copy button gives for the same inputs', async () => {
    await seedVerbier();
    const written = [];
    stubClipboard(vi.fn(async (text) => written.push(text)));

    // /offline/: its panel, run and then copied.
    document.body.innerHTML = `
      <div data-offline-audit data-terrain-class-tile-url="${TEMPLATE}">
        <button data-offline-audit-run></button>
        <div data-offline-audit-output hidden></div>
        <button data-offline-audit-copy hidden></button>
        <p data-offline-audit-status></p>
      </div>
    `;
    audit.init();
    document.querySelector('[data-offline-audit-run]').click();
    await vi.waitUntil(() => !document.querySelector('[data-offline-audit-copy]').hidden, {
      timeout: 5000,
    });
    document.querySelector('[data-offline-audit-copy]').click();
    await vi.waitUntil(() => written.length === 1, { timeout: 5000 });

    // The map: the hidden host the Downloads sheet renders, not a panel.
    const host = document.createElement('div');
    host.setAttribute('data-offline-audit-host', '');
    host.setAttribute('data-terrain-class-tile-url', TEMPLATE);
    const copied = await audit.copyReport(host);

    expect(copied).toBe(true);
    expect(written).toHaveLength(2);
    // Line 2 is the moment each was taken; everything else is the same.
    const unstamped = (text) => text.split('\n').filter((_line, i) => i !== 1).join('\n');
    expect(unstamped(written[1])).toBe(unstamped(written[0]));
    expect(written[1]).toContain('available offline');
  });

  it('answers false when the clipboard refuses', async () => {
    await seedVerbier();
    stubClipboard(vi.fn(async () => Promise.reject(new Error('NotAllowedError'))));

    expect(await audit.copyReport(document.createElement('div'))).toBe(false);
  });

  it('answers only once the report is taken, when the clipboard refuses at once (SNOW-1634)', async () => {
    await seedVerbier();
    const reportText = spyOnReportText();
    Object.defineProperty(navigator, 'clipboard', {
      value: {
        write: () => {
          throw new Error('NotAllowedError');
        },
      },
      configurable: true,
    });
    vi.stubGlobal('ClipboardItem', class {});
    onTestFinished(() => vi.unstubAllGlobals());

    expect(await audit.copyReport(document.createElement('div'))).toBe(false);
    // The collection ran to its end inside the call, so nothing it started
    // is left running past this test.
    expect(reportText).toHaveBeenCalledTimes(1);
  });

  describe('where ClipboardItem exists (WebKit keeps the tap only until the first await)', () => {
    /** A ClipboardItem stand-in that keeps what it was built with. */
    class FakeClipboardItem {
      constructor(items) {
        this.items = items;
      }
    }

    beforeEach(() => {
      vi.stubGlobal('ClipboardItem', FakeClipboardItem);
    });

    afterEach(() => {
      vi.unstubAllGlobals();
    });

    it('asks the clipboard within the tap, then hands it the same report text', async () => {
      await seedVerbier();
      const write = vi.fn(async () => {});
      const writeText = vi.fn(async () => {});
      Object.defineProperty(navigator, 'clipboard', {
        value: { write, writeText },
        configurable: true,
      });
      const host = document.createElement('div');
      host.setAttribute('data-terrain-class-tile-url', TEMPLATE);

      const pending = audit.copyReport(host);
      // Asked before anything was awaited, so the tap still counts.
      expect(write).toHaveBeenCalledTimes(1);

      expect(await pending).toBe(true);
      expect(writeText).not.toHaveBeenCalled();
      const [[item]] = write.mock.calls[0];
      const blob = await item.items['text/plain'];
      expect(blob.type).toBe('text/plain');
      expect(await blob.text()).toContain('available offline');
    });

    it('answers false when the clipboard refuses the item', async () => {
      await seedVerbier();
      Object.defineProperty(navigator, 'clipboard', {
        value: { write: vi.fn(async () => Promise.reject(new Error('NotAllowedError'))) },
        configurable: true,
      });

      const reportText = spyOnReportText();

      expect(await audit.copyReport(document.createElement('div'))).toBe(false);
      // SNOW-1634: the report was taken before the answer came back, so no
      // collection outlives the test and throws after its teardown.
      expect(reportText).toHaveBeenCalledTimes(1);
    });
  });
});
