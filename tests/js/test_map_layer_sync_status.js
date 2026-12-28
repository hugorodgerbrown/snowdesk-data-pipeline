/*
 * tests/js/test_map_layer_sync_status.js — Vitest unit tests for
 * static/js/map_layer_sync_status.js (SNOW-505 + offline-integrity rework).
 *
 * `window.pwaLayerSyncStatus` is a stateless, side-effect-free module
 * (every `refresh()` call just re-reads the DOM and re-probes Cache
 * Storage / IndexedDB) — so it's imported once for its side effects and
 * every test builds its own fixture DOM plus fresh `global.caches` /
 * `window.pwaDb` stubs.
 *
 * `global.caches` isn't part of jsdom (same gap as `indexedDB` — see
 * tests/js/setup.js), so it's absent unless a test opts in via
 * `vi.stubGlobal('caches', ...)`.
 *
 * Offline gating: the module reads `navigator.onLine` live, and jsdom
 * defaults it to `true`. `setOnline(false)` overrides it per-test (reset in
 * afterEach) to exercise the offline red-dot + row-disable behaviour.
 *
 * SNOW-904: `favourites`, `community_reports` and `routes` are rows in this
 * menu again (SNOW-904; each panel's "Show on the map" switch is bound to
 * its row rather than replacing it) — so
 * all three are back in OVERLAY_RESOURCES as `idb` resources. They are
 * opt-in in `buildFixture` (`idbRows`) so the pre-existing blocks below keep
 * exercising a menu without them. `downloads` is a row with NO dot at
 * all, which is asserted directly rather than left implicit. (`slope` was
 * the other until SNOW-1073 removed swisstopo's raster.)
 *
 * SNOW-658 merged the Austria and Italy country rows into one ALBINA
 * provider row, which is why `countryRow` takes a `codes` argument: the
 * row carries its own `data-country-codes`, and a merged row's dot may only
 * go green once EVERY code it switches is cached.
 *
 * SNOW-645: the `downloaded` (pinned-tiles) row this file used to cover
 * (SNOW-586's multi-bucket union describe block, plus the `includeDownloaded`
 * fixture flag, the `pinnedBuckets`/`keys()`/`open()` CacheStorage fake
 * scaffolding, and the `hideWindowMap()` helper it alone needed) is gone —
 * the row was removed from ROWS entirely (map_layer_sync_status.js's own
 * comment there explains why: a per-active-template probe can't answer a
 * togglable-row question once downloads span every basemap at once). The
 * overlay it reported on lives in the "Manage downloads" sheet now — see
 * map_downloads_manager.js and window.pwaDownloadedOverlay in map.js, and
 * tests/js/test_map_downloaded_overlay_colour.js for that overlay's own
 * coverage.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import '../../static/js/i18n_strings.js';
// SNOW-1138: the area-id grammar (`isBaseLayerAreaId`), which the map page
// always loads ahead of this module.
import '../../static/js/basemap_download_core.js';
import '../../static/js/map_layer_sync_status.js';

const MAJOR_REGIONS_PATH = '/api/major-regions.geojson';
const SUB_REGIONS_PATH = '/api/sub-regions.geojson';
const MICRO_REGIONS_PATH = '/api/regions.geojson';
const RESORTS_PATH = '/api/resorts.geojson';
const RATINGS_PATH = '/api/ratings/';
// SNOW-1529: SLF's sub-levels, the fifth country feed.
const SUBDIVISIONS_PATH = '/api/rating-subdivisions/';

// Basemap style URLs (cross-origin, as the picker's data-basemap-url is).
const STANDARD_STYLE = 'https://tiles.example/standard/style.json';
const SWISSTOPO_STYLE = 'https://tiles.example/swisstopo/style.json';

/**
 * Build the #basemap-menu fixture: one row per overlay key plus the two
 * basemap radio rows (OpenFreeMap active, Swisstopo not) — mirroring
 * apps/map/templates/public/partials/_map_embed.html — each carrying a
 * `.sync-dot` starting at `data-sync-state="unknown"`.
 */
function buildFixture({
  // SNOW-524: country rows are opt-in so the pre-existing tier tests keep
  // exercising the country-blind fallback (no country enabled ⟹ ignoreSearch).
  countries = null,
  // SNOW-891: the ACTIVE basemap row's `data-basemap-countries` — the coverage
  // the boundary tiers are now scoped by. Null omits the attribute entirely,
  // which is the fallback path (every code the menu offers) the pre-existing
  // tests exercise.
  basemapCountries = null,
  // SNOW-904: the three IndexedDB-backed user-data rows, opt-in for the same
  // reason the country rows are.
  idbRows = [],
  // SNOW-904: the two rows the real menu renders with NO `.sync-dot`.
  dotlessRows = [],
} = {}) {
  const overlayRow = (key) => `
    <li role="none">
      <button type="button" class="basemap-menu-item basemap-menu-item--overlay" data-overlay-key="${key}">
        <span class="sync-dot" data-sync-state="unknown" aria-hidden="true"></span>
        ${key}
      </button>
    </li>`;

  // SNOW-524: one row per PROVIDER, `checked` mirroring the picker's
  // aria-checked (which is what the country-row probes read).
  //
  // SNOW-658: `codes` is the row's own `data-country-codes`, the DOM
  // projection of COUNTRY_GROUPS in static/js/map_state.js. It defaults to
  // the key's suffix, so every pre-existing single-country fixture below is
  // unchanged; the ALBINA row passes ['at', 'it'] explicitly.
  const countryRow = ({ code, checked, codes }) => `
    <li role="none">
      <button type="button" class="basemap-menu-item basemap-menu-item--overlay"
              data-overlay-key="country.${code}"
              data-country-codes="${(codes || [code]).join(' ')}"
              aria-checked="${checked ? 'true' : 'false'}">
        <span class="sync-dot" data-sync-state="unknown" aria-hidden="true"></span>
        ${code}
      </button>
    </li>`;

  const basemapRow = (key, url, active) => `
    <li role="none">
      <button type="button" class="basemap-menu-item" role="menuitemradio"
              data-basemap-key="${key}" data-basemap-url="${url}"
              ${active && basemapCountries ? `data-basemap-countries="${basemapCountries.join(' ')}"` : ''}
              aria-checked="${active ? 'true' : 'false'}">
        <span class="sync-dot" data-sync-state="unknown" aria-hidden="true"></span>
        ${key}
      </button>
    </li>`;

  // SNOW-904: a row with no dot — the real markup for `downloads`, which
  // can make no honest cache claim.
  const dotlessRow = (key) => `
    <li role="none">
      <button type="button" class="basemap-menu-item basemap-menu-item--overlay" data-overlay-key="${key}">
        ${key}
      </button>
    </li>`;

  document.body.innerHTML = `
    <ul id="basemap-menu">
      ${(countries || []).map(countryRow).join('')}
      ${overlayRow('l1')}
      ${overlayRow('l2')}
      ${overlayRow('l4')}
      ${idbRows.map(overlayRow).join('')}
      ${dotlessRows.map(dotlessRow).join('')}
      ${basemapRow('standard', STANDARD_STYLE, true)}
      ${basemapRow('swisstopo', SWISSTOPO_STYLE, false)}
    </ul>
  `;
}

/**
 * SNOW-904: a fake `window.pwaMapOverlayCache` — the ONLY read path the
 * `idb` probes take now.
 *
 * The real module (static/js/map_overlay_offline_cache.js) partitions
 * `favourites` and `routes` by principal and returns null for a row
 * belonging to a different account, which is exactly why this module must
 * not read `window.pwaDb` directly: such a row is physically present and
 * unretrievable, and a dot that went green on it would be true about
 * storage and false about the only thing it claims.
 *
 * `stored` is keyed by resource; a key mapped to null models both "nothing
 * cached" and "cached under another principal", which is what the caller
 * sees in both cases.
 *
 * @param {Object<string, object|null>} stored
 * @param {{rejects?: boolean}} [options]
 */
function fakeOverlayCache(stored, { rejects = false } = {}) {
  const cache = {
    getOverlay: vi.fn(async (resource) => {
      if (rejects) throw new Error('getOverlay failed');
      return stored[resource] || null;
    }),
  };
  window.pwaMapOverlayCache = cache;
  return cache;
}

const GEOJSON = { type: 'FeatureCollection', features: [] };

function dotState(key) {
  const dot = document.querySelector(`[data-overlay-key="${key}"] .sync-dot`);
  return dot ? dot.dataset.syncState : undefined;
}

function rowDisabled(key) {
  const row = document.querySelector(`[data-overlay-key="${key}"]`);
  return row ? row.getAttribute('aria-disabled') === 'true' : undefined;
}

function basemapDotState(key) {
  const dot = document.querySelector(`[data-basemap-key="${key}"] .sync-dot`);
  return dot ? dot.dataset.syncState : undefined;
}

function basemapRowDisabled(key) {
  const row = document.querySelector(`[data-basemap-key="${key}"]`);
  return row ? row.getAttribute('aria-disabled') === 'true' : undefined;
}

function basemapDotLabel(key) {
  const dot = document.querySelector(`[data-basemap-key="${key}"] .sync-dot`);
  return dot ? dot.getAttribute('aria-label') : undefined;
}

/**
 * SNOW-722: a fake `window.pwaBasemapDownloads` exposing the one method
 * this module uses. `areas()` is the real thing's normalised record list —
 * only `basemapKey` matters here, and it is `null` on a record written
 * before SNOW-645 (or on a reconciled orphan), meaning "downloaded,
 * basemap unknown".
 *
 * Absent from every test that doesn't call this, which is deliberate: with
 * no downloads module there is no coverage to read, and the module falls
 * back to the pre-SNOW-722 style-only signal — which is what the
 * `per-basemap rows` block above still exercises.
 *
 * @param {Array<Object>} areas
 * @param {{rejects?: boolean}} [options]
 */
function fakeDownloads(areas, { rejects = false } = {}) {
  const downloads = {
    areas: vi.fn(async () => {
      if (rejects) throw new Error('areas() failed');
      return areas;
    }),
  };
  window.pwaBasemapDownloads = downloads;
  return downloads;
}

function setOnline(value) {
  Object.defineProperty(window.navigator, 'onLine', { value, configurable: true });
}

/**
 * A fake `CacheStorage`: `match` resolves truthy for any request whose URL
 * (compared by pathname for same-origin GeoJSON, or by full URL for the
 * cross-origin basemap style URLs) is in `hitUrls`. Optionally throws when
 * `throws.match` is set.
 */
function fakeCaches({ hitPaths = [], hitUrls = [], hitQueries = [], throws = {} } = {}) {
  return {
    match: vi.fn(async (request) => {
      if (throws.match) throw new Error('match failed');
      const url = request.url;
      if (hitUrls.includes(url)) return new Response('{}');
      const parsed = new URL(url);
      // SNOW-524: `hitQueries` entries are exact `path + search` strings, so a
      // test can cache `?country=ch` while leaving `?country=at` a miss —
      // the distinction the real per-URL SW cache makes and the old
      // `ignoreSearch` probe erased.
      if (hitQueries.includes(parsed.pathname + parsed.search)) return new Response('{}');
      return hitPaths.includes(parsed.pathname) ? new Response('{}') : undefined;
    }),
  };
}

/**
 * COUNTRY_FEED_PATHS scoped to `code` — all five feeds a country load fetches.
 * Switzerland is no exception: boot runs the same load for it.
 */
function countryFeeds(code) {
  return [MAJOR_REGIONS_PATH, SUB_REGIONS_PATH, MICRO_REGIONS_PATH, RATINGS_PATH, SUBDIVISIONS_PATH].map(
    (path) => `${path}?country=${code}`,
  );
}

beforeEach(() => {
  buildFixture();
  setOnline(true);
});

afterEach(() => {
  vi.unstubAllGlobals();
  setOnline(true);
  delete window.pwaDb;
  delete window.pwaBasemapDownloads;
  delete window.pwaConnectivity;
  delete window.pwaMapOverlayCache;
});

describe('GeoJSON overlay rows (l1/l2/l4) — online', () => {
  it('resolves cached on a Cache Storage hit, uncached on a miss', async () => {
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l1')).toBe('cached');
    expect(dotState('l2')).toBe('uncached');
    expect(dotState('l4')).toBe('uncached');
    // Online: an uncached row is advisory only — never disabled.
    expect(rowDisabled('l4')).toBe(false);
  });

  it('probes every GeoJSON row with ignoreSearch (the app appends ?country=ch)', async () => {
    const caches = fakeCaches({ hitPaths: [SUB_REGIONS_PATH] });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l2')).toBe('cached');
    for (const call of caches.match.mock.calls) {
      expect(call[1]).toEqual({ ignoreSearch: true });
    }
  });

  it('never probes the bulletin-boundary feed — it has no row (SNOW-532)', async () => {
    // The boundary is a companion to L4 with no menu row of its own, so the
    // dashboard makes no claim about it either way. Its responses are still
    // cached for settled dates by sw.js (SNOW-526); that is simply not
    // surfaced here, and this module must not resurrect a probe for it.
    window.history.pushState({}, '', '/map/?d=2025-12-01');
    const caches = fakeCaches();
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();

    const probed = caches.match.mock.calls.map((call) => new URL(call[0].url).pathname);
    expect(probed).not.toContain('/api/bulletin-groupings.geojson');
    window.history.pushState({}, '', '/');
  });

  // SNOW-1504: resorts are not a map layer, so they have no row and no
  // dot: neither resorts feed is probed.
  it('never probes either resorts feed — resorts have no row', async () => {
    const caches = fakeCaches({ hitPaths: [RESORTS_PATH] });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();

    const probed = caches.match.mock.calls.map((call) => new URL(call[0].url).pathname);
    expect(probed).not.toContain('/api/resorts.json');
    expect(probed).not.toContain(RESORTS_PATH);
  });
});

describe('country rows (SNOW-524)', () => {
  const CH_AT = [
    { code: 'ch', checked: true },
    { code: 'at', checked: false },
  ];

  it('greens a country when all four of its feeds are cached', async () => {
    buildFixture({ countries: CH_AT });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('country.ch')).toBe('cached');
    expect(dotState('country.at')).toBe('uncached');
  });

  it('leaves a country uncached without its sub-level feed (SNOW-1529)', async () => {
    buildFixture({ countries: CH_AT });
    vi.stubGlobal(
      'caches',
      fakeCaches({ hitQueries: countryFeeds('ch').filter((q) => !q.startsWith(SUBDIVISIONS_PATH)) }),
    );

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('country.ch')).toBe('uncached');
  });

  it('leaves a country uncached when only some of its feeds are cached', async () => {
    buildFixture({ countries: CH_AT });
    // Geometry + ratings but neither region tier — a partial country isn't
    // offline-ready.
    vi.stubGlobal(
      'caches',
      fakeCaches({ hitQueries: [`${MICRO_REGIONS_PATH}?country=ch`, `${RATINGS_PATH}?country=ch`] }),
    );

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('country.ch')).toBe('uncached');
  });

  it('offline: an uncached country is red AND its row disabled', async () => {
    buildFixture({ countries: CH_AT });
    setOnline(false);
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    // The reported bug: Austria was offered while offline and uncached, and
    // toggling it fired four failing fetches behind green dots.
    expect(dotState('country.at')).toBe('unavailable-offline');
    expect(rowDisabled('country.at')).toBe(true);
    // Switzerland is cached, so it stays available and interactive.
    expect(dotState('country.ch')).toBe('cached');
    expect(rowDisabled('country.ch')).toBe(false);
  });

  it('offline mode: an uncached country is red AND disabled with the radio up', async () => {
    buildFixture({ countries: CH_AT });
    setOnline(true);
    // SNOW-748: the user forced offline mode from the account menu. The
    // interface is up throughout — that is the normal case for this mode —
    // and the service worker is refusing every read, so a green dot beside an
    // uncached country would promise data that cannot arrive.
    window.pwaConnectivity = { isOnline: () => false };
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(window.navigator.onLine).toBe(true);
    expect(dotState('country.at')).toBe('unavailable-offline');
    expect(rowDisabled('country.at')).toBe(true);
    expect(dotState('country.ch')).toBe('cached');
  });

  it('probes country feeds exactly, without ignoreSearch', async () => {
    buildFixture({ countries: [{ code: 'at', checked: true }] });
    // Switzerland cached, Austria not — under ignoreSearch this would have
    // reported Austria cached off Switzerland's entry.
    const caches = fakeCaches({ hitQueries: countryFeeds('ch') });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('country.at')).toBe('uncached');
    const countryCalls = caches.match.mock.calls.filter((call) =>
      call[0].url.includes('country=at'),
    );
    // All four feeds probed for AT (the tier rows re-probe three of them under
    // their own country scoping, hence duplicates) — and never with
    // ignoreSearch, or CH's cached entries would have answered for AT.
    const probed = new Set(countryCalls.map((call) => new URL(call[0].url).pathname));
    expect(probed).toEqual(
      new Set([MAJOR_REGIONS_PATH, SUB_REGIONS_PATH, MICRO_REGIONS_PATH, RATINGS_PATH, SUBDIVISIONS_PATH]),
    );
    for (const call of countryCalls) expect(call[1]).toBeUndefined();
  });

  it("scopes the l1/l2/l4 dots to the basemap's countries", async () => {
    buildFixture({
      countries: [
        { code: 'ch', checked: true },
        { code: 'at', checked: false },
      ],
      // SNOW-891: a global basemap draws both countries, so both countries'
      // boundary feeds are loaded — whatever the provider rows say.
      basemapCountries: ['ch', 'at'],
    });
    // Every tier cached for CH, none for AT: no tier is honestly available
    // offline, so no tier dot may go green.
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l1')).toBe('uncached');
    expect(dotState('l2')).toBe('uncached');
    expect(dotState('l4')).toBe('uncached');
  });

  it("greens the tiers when every one of the basemap's countries has them", async () => {
    buildFixture({
      countries: [
        { code: 'ch', checked: true },
        { code: 'at', checked: true },
      ],
      // A national basemap: only Switzerland is drawn, so only Switzerland's
      // boundary feeds are fetched. SNOW-891 is the inversion under test —
      // Austria being switched ON no longer reds these dots, because the
      // Austrian OUTLINES are not on this map to be missing.
      basemapCountries: ['ch'],
    });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l1')).toBe('cached');
    expect(dotState('l2')).toBe('cached');
    expect(dotState('l4')).toBe('cached');
    // The Austrian PROVIDER row still reports its own four feeds honestly:
    // the split is about which question each row answers, not about
    // softening either answer.
    expect(dotState('country.at')).toBe('uncached');
  });

  it('falls back to every country the menu offers with no declared coverage', async () => {
    // A row with no ``data-basemap-countries`` — map.js's boundaryCountryCodes
    // loads all four in that case, so the dot must judge against all four
    // rather than quietly greening on one.
    buildFixture({
      countries: [
        { code: 'ch', checked: true },
        { code: 'at', checked: false },
      ],
    });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l1')).toBe('uncached');
  });

  it('re-probes the tiers when the basemap changes', async () => {
    buildFixture({
      countries: [{ code: 'ch', checked: true }],
      basemapCountries: ['ch', 'at'],
    });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('l1')).toBe('uncached');

    // The picker narrows the active row's coverage to CH and announces the
    // swap. Without the listener the dot would keep the pre-swap answer
    // until the next popover open.
    document
      .querySelector('[data-basemap-key="standard"]')
      .setAttribute('data-basemap-countries', 'ch');
    document.dispatchEvent(new CustomEvent('snowdesk:basemap-changed'));

    await vi.waitFor(() => expect(dotState('l1')).toBe('cached'));
  });

  it('treats Switzerland like any other country — no default-country exemption', async () => {
    // CH must clear the same four-feed bar as everyone else. Boot runs the
    // same country load for it (map.js's restore loop), so the two feeds it
    // fetches on the critical path are not sufficient on their own.
    buildFixture({ countries: [{ code: 'ch', checked: true }] });
    vi.stubGlobal(
      'caches',
      fakeCaches({ hitQueries: [`${MICRO_REGIONS_PATH}?country=ch`, `${RATINGS_PATH}?country=ch`] }),
    );

    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.ch')).toBe('uncached');

    // With its L1/L2 fetched too — what the boot country load now does — it
    // reaches the same cached state a toggled-on country reaches.
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));
    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.ch')).toBe('cached');
  });

  it('markSyncing paints the pending state synchronously, without a probe', async () => {
    buildFixture({ countries: CH_AT });
    const caches = fakeCaches({ hitQueries: countryFeeds('ch') });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();
    caches.match.mockClear();

    window.pwaLayerSyncStatus.markSyncing('country.at');
    window.pwaLayerSyncStatus.markSyncing('l4');

    // Synchronous — no await, and no probe issued.
    expect(dotState('country.at')).toBe('syncing');
    expect(dotState('l4')).toBe('syncing');
    expect(caches.match).not.toHaveBeenCalled();
    // A fetch in flight is not a reason to lock the control.
    expect(rowDisabled('country.at')).toBe(false);
  });

  it('holds the pending state for a minimum dwell before greening', async () => {
    vi.useFakeTimers();
    try {
      buildFixture({ countries: CH_AT });
      vi.stubGlobal('caches', fakeCaches());

      window.pwaLayerSyncStatus.markSyncing('country.at');
      expect(dotState('country.at')).toBe('syncing');

      // A fetch that resolves almost immediately must not skip the transition.
      vi.advanceTimersByTime(20);
      window.pwaLayerSyncStatus.markCached('country.at');
      expect(dotState('country.at')).toBe('syncing');

      // ...but it does land once the dwell has elapsed.
      await vi.advanceTimersByTimeAsync(500);
      expect(dotState('country.at')).toBe('cached');
    } finally {
      vi.useRealTimers();
    }
  });

  it('greens immediately when the row was never marked syncing', async () => {
    buildFixture({ countries: CH_AT });
    vi.stubGlobal('caches', fakeCaches());

    window.pwaLayerSyncStatus.markCached('country.at');

    expect(dotState('country.at')).toBe('cached');
  });

  it('refresh() clears pending state so a failed load cannot impose a later dwell', async () => {
    buildFixture({ countries: CH_AT });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('ch') }));

    // Load starts, then fails — markCached never arrives; refresh() supersedes.
    window.pwaLayerSyncStatus.markSyncing('country.at');
    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.at')).toBe('uncached');

    // A later markCached must paint at once, not inherit the stale dwell.
    window.pwaLayerSyncStatus.markCached('country.at');
    expect(dotState('country.at')).toBe('cached');
  });

  it('greens a MERGED provider row only when BOTH countries are cached', async () => {
    // SNOW-658: ALBINA publishes for Austria and Italy, so its single row
    // switches both. A green dot with only Austria cached would promise an
    // offline map that comes up missing Italy — the class of lie these dots
    // exist to stop.
    const albina = [{ code: 'albina', checked: true, codes: ['at', 'it'] }];

    buildFixture({ countries: albina });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('at') }));
    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.albina')).toBe('uncached');

    buildFixture({ countries: albina });
    vi.stubGlobal(
      'caches',
      fakeCaches({ hitQueries: [...countryFeeds('at'), ...countryFeeds('it')] }),
    );
    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.albina')).toBe('cached');
  });

  it('scopes the tier dots to EVERY code a checked provider row switches', async () => {
    // One checked ALBINA row means two enabled countries, so a tier is only
    // honestly available offline when it is cached for both.
    buildFixture({ countries: [{ code: 'albina', checked: true, codes: ['at', 'it'] }] });
    vi.stubGlobal('caches', fakeCaches({ hitQueries: countryFeeds('at') }));

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('l1')).toBe('uncached');
    expect(dotState('l4')).toBe('uncached');
  });

  it('markCached greens a country row optimistically', async () => {
    buildFixture({ countries: CH_AT });
    vi.stubGlobal('caches', fakeCaches());

    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('country.fr')).toBeUndefined();
    expect(dotState('country.at')).toBe('uncached');

    window.pwaLayerSyncStatus.markCached('country.at');

    expect(dotState('country.at')).toBe('cached');
  });
});

describe('rows absent from the DOM (conditionally rendered)', () => {
  it('skips them rather than throwing', async () => {
    // Not every page that loads this module renders every row — the
    // conditionally-rendered ones (the terrain filter's row, and any embed
    // with a reduced menu) are simply absent. map.js still calls markCached('favourites')
    // on its lazy-load path, so a missing row has to stay a no-op rather
    // than a throw.
    buildFixture();
    vi.stubGlobal('caches', fakeCaches());
    fakeOverlayCache({ favourites: GEOJSON });

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    expect(document.querySelector('[data-overlay-key="favourites"]')).toBeNull();
    expect(document.querySelector('[data-overlay-key="community_reports"]')).toBeNull();
    expect(() => window.pwaLayerSyncStatus.markCached('favourites')).not.toThrow();
  });
});

// SNOW-722: a basemap dot's green means real downloaded area coverage; a
// style cached by merely browsing means the grey "partly cached" advisory.
// Both answers hold ONLINE as well as offline — the journey this ticket
// exists for is the pre-flight check (open the layers menu at home on wifi,
// then get on a plane), so a dot that only turns honest once the user is
// offline lies at the one moment they could still act on it by downloading
// the area. Only the red state and the row-disabling are offline-only.
//
// Every test here stubs `window.pwaBasemapDownloads`, because that is the
// primary path. The style-only fallback, for when coverage is unknowable,
// is the small block after this one.
describe('per-basemap rows', () => {
  it('online: coverage → green; a merely-browsed basemap → grey "partly cached"', async () => {
    // The regression this ticket is about, and it bites ONLINE: Swisstopo's
    // style is cached because the user opened the picker and looked at it,
    // which used to be the whole green signal.
    fakeDownloads([{ id: 'area-1', basemapKey: 'standard' }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [STANDARD_STYLE, SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).toBe('cached');
    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapDotLabel('swisstopo')).toBe('Partly cached — may not load everywhere');
    // Online nothing is ever disabled — every basemap is one fetch away.
    expect(basemapRowDisabled('standard')).toBe(false);
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('online: neither → the unchanged grey "view online first"; never red', async () => {
    fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).toBe('uncached');
    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapDotLabel('swisstopo')).toBe('Not cached — view online first');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('offline: the active basemap reads green once it HAS downloaded coverage', async () => {
    setOnline(false);
    fakeDownloads([{ id: 'area-1', basemapKey: 'standard' }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [STANDARD_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).toBe('cached');
    expect(basemapRowDisabled('standard')).toBe(false);
  });

  it('a base layer alone never greens its basemap (SNOW-1138)', async () => {
    // The shared overview is the zoomed-out ground and nothing more: with
    // only that on disk the basemap draws the world from far out and
    // nothing where the reader is going. Its style is cached, so it reads
    // as the honest middle state — partly cached — not "available offline".
    setOnline(false);
    fakeDownloads([{ id: 'base-swisstopo', basemapKey: 'swisstopo' }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapDotLabel('swisstopo')).toBe('Partly cached — may not load everywhere');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('a base layer beside a real download still greens on the download', async () => {
    setOnline(false);
    fakeDownloads([
      { id: 'base-swisstopo', basemapKey: 'swisstopo' },
      { id: 'region-ch-4115', basemapKey: 'swisstopo' },
    ]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).toBe('cached');
  });

  it('an orphan with no basemapKey greens nothing, the active basemap included (SNOW-1138)', async () => {
    // A download that never finished. The keyless fallback used to hand it
    // to the basemap on screen; the sheet calls it Incomplete.
    setOnline(false);
    fakeDownloads([{ id: 'region-ch-9999', basemapKey: null, orphaned: true }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [STANDARD_STYLE, SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).not.toBe('cached');
    expect(basemapDotState('swisstopo')).not.toBe('cached');
  });

  it('an overview map never greens a basemap other than its own', async () => {
    // An AREA with no recorded basemap is attributed to the active one —
    // "downloaded, basemap unknown" is still a download. A base layer
    // always names its own basemap, so it must never fall through to that
    // rule and green whatever happens to be on screen.
    setOnline(false);
    fakeDownloads([{ id: 'base-swisstopo', basemapKey: null }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).not.toBe('cached');
  });

  it('offline: a downloaded non-active basemap stays selectable', async () => {
    setOnline(false);
    fakeDownloads([{ id: 'area-1', basemapKey: 'swisstopo' }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).toBe('cached');
    expect(basemapDotLabel('swisstopo')).toBe('Available offline');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('offline: style cached but nothing downloaded → grey advisory, still selectable', async () => {
    setOnline(false);
    fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    // The point of the middle state: a basemap that renders in some places
    // must stay choosable. Disabling it would take away a map that works.
    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
    expect(basemapDotLabel('swisstopo')).toBe('Partly cached — may not load everywhere');
  });

  // SNOW-722 (a3a5e3f): the dot and the row answer two different questions.
  // Keeping the active basemap's row usable used to require claiming its
  // style was cached. These two pin the split in both directions.
  it('offline + uncached ACTIVE basemap: red dot, row still enabled', async () => {
    setOnline(false);
    fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).toBe('unavailable-offline');
    expect(basemapRowDisabled('standard')).toBe(false);
  });

  it('offline + uncached INACTIVE basemap: red dot and a disabled row', async () => {
    setOnline(false);
    fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).toBe('unavailable-offline');
    expect(basemapRowDisabled('swisstopo')).toBe(true);
  });

  it('a legacy keyless area counts for the ACTIVE basemap only', async () => {
    setOnline(false);
    // basemapKey null = "downloaded, basemap unknown" (a pre-SNOW-645
    // record, or a reconciled orphan). Attributing it to every basemap
    // would restore the very over-claim this ticket removes; attributing it
    // to none would regress the basemap the user is actually on.
    fakeDownloads([{ id: 'area-1', basemapKey: null }]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [STANDARD_STYLE, SWISSTOPO_STYLE] }));

    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('standard')).toBe('cached');
    // Swisstopo's style is cached too, so it lands in the middle state —
    // NOT green off someone else's keyless download.
    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('reads areas() once per pass, not once per basemap row', async () => {
    setOnline(false);
    const downloads = fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));

    await window.pwaLayerSyncStatus.refresh();

    // Two basemap rows in the fixture; an IndexedDB read plus a possible
    // Cache Storage walk is not something to repeat per row.
    expect(downloads.areas).toHaveBeenCalledTimes(1);
  });

  it('coming back online re-enables a basemap row this module disabled', async () => {
    setOnline(false);
    fakeDownloads([]);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));
    await window.pwaLayerSyncStatus.refresh();
    expect(basemapRowDisabled('swisstopo')).toBe(true);

    setOnline(true);
    await window.pwaLayerSyncStatus.refresh();

    expect(basemapDotState('swisstopo')).toBe('uncached');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
    expect(
      document.querySelector('[data-basemap-key="swisstopo"]').hasAttribute('aria-disabled'),
    ).toBe(false);
  });
});

// SNOW-722: with no readable downloads module there is no coverage to ask
// about, so a basemap row degrades to the style-only signal this module
// used before the ticket — the alternative, reporting everything red,
// would break a page that simply loads this module without the map bundle.
// Deliberately a small, named block: the primary path above is the default.
describe('per-basemap rows (no downloads module — style-only fallback)', () => {
  it('offline: a cached style alone still reads green', async () => {
    setOnline(false);
    expect(window.pwaBasemapDownloads).toBeUndefined();
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    expect(basemapDotState('swisstopo')).toBe('cached');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });

  it('offline: a basemap whose style is not cached is red + disabled', async () => {
    setOnline(false);
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [] }));

    await window.pwaLayerSyncStatus.refresh();

    // OpenFreeMap is the ACTIVE basemap (aria-checked="true"), so its row stays
    // selectable — you can't be stranded on a map you can't leave — but its
    // dot reports the truth: nothing is cached.
    expect(basemapDotState('standard')).toBe('unavailable-offline');
    expect(basemapRowDisabled('standard')).toBe(false);
    expect(basemapDotState('swisstopo')).toBe('unavailable-offline');
    expect(basemapRowDisabled('swisstopo')).toBe(true);
  });

  it('degrades the same way, without throwing, when areas() rejects', async () => {
    setOnline(false);
    fakeDownloads([], { rejects: true });
    vi.stubGlobal('caches', fakeCaches({ hitUrls: [SWISSTOPO_STYLE] }));

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    expect(basemapDotState('swisstopo')).toBe('cached');
    expect(basemapRowDisabled('swisstopo')).toBe(false);
  });
});

describe('offline gating of overlay rows', () => {
  it('offline + uncached → red dot and disabled row; cached → green and enabled', async () => {
    setOnline(false);
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [MICRO_REGIONS_PATH] }));

    await window.pwaLayerSyncStatus.refresh();

    // l4 (regions.geojson) is cached — available offline, enabled.
    expect(dotState('l4')).toBe('cached');
    expect(rowDisabled('l4')).toBe(false);
    // l1/l2 uncached — red and locked.
    expect(dotState('l1')).toBe('unavailable-offline');
    expect(rowDisabled('l1')).toBe(true);
    expect(dotState('l2')).toBe('unavailable-offline');
    expect(rowDisabled('l2')).toBe(true);
  });

  it('coming back online re-enables a row this module disabled', async () => {
    setOnline(false);
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [] }));
    await window.pwaLayerSyncStatus.refresh();
    expect(rowDisabled('l1')).toBe(true);

    setOnline(true);
    await window.pwaLayerSyncStatus.refresh();
    expect(dotState('l1')).toBe('uncached');
    expect(rowDisabled('l1')).toBe(false);
    expect(document.querySelector('[data-overlay-key="l1"]').hasAttribute('aria-disabled')).toBe(false);
  });
});

describe('connectivity-change listener', () => {
  it('re-runs refresh (reds-out uncached rows) on snowdesk:connectivity-changed', async () => {
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [] }));
    setOnline(false);

    document.dispatchEvent(
      new CustomEvent('snowdesk:connectivity-changed', { detail: { online: false } }),
    );

    // The listener calls refresh() without awaiting; give the async probes a
    // few microtask turns to settle.
    for (let i = 0; i < 5; i += 1) await Promise.resolve();

    expect(dotState('l1')).toBe('unavailable-offline');
    expect(rowDisabled('l1')).toBe(true);
  });
});

describe('probes that throw', () => {
  it('resolves the affected dot to uncached (online) and refresh() still resolves', async () => {
    vi.stubGlobal('caches', fakeCaches({ throws: { match: true } }));
    window.pwaDb = {
      get: vi.fn(async () => {
        throw new Error('idb boom');
      }),
    };

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    expect(dotState('l1')).toBe('uncached');
    expect(basemapDotState('swisstopo')).toBe('uncached');
    // SNOW-722: a probe that threw tells us nothing was found, so the active
    // basemap's dot reads like any other uncached one. Its ROW stays
    // selectable regardless of the probe outcome.
    expect(basemapDotState('standard')).toBe('uncached');
    expect(basemapRowDisabled('standard')).toBe(false);
  });
});

describe('Cache Storage unsupported', () => {
  it('leaves every dot at "unknown" and resolves without probing', async () => {
    expect('caches' in window).toBe(false);

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    for (const key of ['l1', 'l2', 'l4']) {
      expect(dotState(key)).toBe('unknown');
    }
    expect(basemapDotState('standard')).toBe('unknown');
  });
});

// SNOW-904: `markCached` was the one green on this surface that was
// ASSERTED rather than observed — a bare `_applyState(dot, true, …)` on the
// reasoning that a successful load has, to all practical intents,
// populated the cache. That gave green two meanings on one menu. It runs
// the row's real probe now, and these tests are what pin that.
describe('markCached (probe-backed live update)', () => {
  /** Let the probe promise inside markCached settle. */
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

  it('greens a row only once the probe finds the payload', async () => {
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] }));

    window.pwaLayerSyncStatus.markCached('l1');
    await settle();

    expect(dotState('l1')).toBe('cached');
  });

  it('paints uncached when the probe comes back empty', async () => {
    // The case the old optimistic paint could not express: the fetch
    // resolved, but the background cache.put never landed.
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [] }));

    window.pwaLayerSyncStatus.markCached('l2');
    await settle();

    expect(dotState('l2')).toBe('uncached');
  });

  it('holds the row at "syncing" until the probe answers', async () => {
    vi.useFakeTimers();
    let release;
    const pending = new Promise((resolve) => {
      release = resolve;
    });
    vi.stubGlobal('caches', {
      match: vi.fn(() => pending.then(() => new Response('{}'))),
    });

    window.pwaLayerSyncStatus.markSyncing('l1');
    expect(dotState('l1')).toBe('syncing');

    window.pwaLayerSyncStatus.markCached('l1');
    // Past the MIN_SYNCING_MS dwell, but the probe has not answered.
    await vi.advanceTimersByTimeAsync(600);
    expect(dotState('l1')).toBe('syncing');

    release();
    vi.useRealTimers();
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(dotState('l1')).toBe('cached');
  });

  it('clears an offline-disabled marker when the probe confirms', async () => {
    // Row starts offline-disabled (red); a load lands and the probe finds
    // it, so the row must re-enable rather than stay locked.
    setOnline(false);
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [] }));
    await window.pwaLayerSyncStatus.refresh();
    expect(rowDisabled('l1')).toBe(true);

    vi.stubGlobal('caches', fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] }));
    window.pwaLayerSyncStatus.markCached('l1');
    await settle();

    expect(dotState('l1')).toBe('cached');
    expect(rowDisabled('l1')).toBe(false);
  });

  it('no-ops for a key absent from OVERLAY_RESOURCES', () => {
    expect(() => window.pwaLayerSyncStatus.markCached('country.ch')).not.toThrow();
    expect(() => window.pwaLayerSyncStatus.markCached('nonsense')).not.toThrow();
  });
});

// SNOW-904: the three user-data rows. Each is `idb`, and each is probed
// through window.pwaMapOverlayCache.getOverlay() — never a raw pwaDb.get,
// because favourites and routes are principal-scoped.
describe('IndexedDB overlay rows (favourites / routes / field observations)', () => {
  const IDB_KEYS = ['favourites', 'community_reports', 'routes'];

  beforeEach(() => {
    buildFixture({ idbRows: IDB_KEYS });
    vi.stubGlobal('caches', fakeCaches());
  });

  it('greens a row when the cache hands back a payload', async () => {
    fakeOverlayCache({ favourites: GEOJSON, routes: GEOJSON });

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('favourites')).toBe('cached');
    expect(dotState('routes')).toBe('cached');
    expect(dotState('community_reports')).toBe('uncached');
  });

  it('greys a row whose payload belongs to a different principal', async () => {
    // The whole reason this probe goes through the cache module. The row IS
    // on the device — a raw pwaDb.get would find it — but getOverlay
    // withholds it because it was written under another account, so the
    // layer cannot draw offline and the dot must not claim it can.
    window.pwaDb = {
      get: vi.fn(async () => ({
        key: 'favourites',
        geojson: GEOJSON,
        principal: 'someone-else',
      })),
    };
    fakeOverlayCache({ favourites: null });

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('favourites')).toBe('uncached');
    expect(window.pwaDb.get).not.toHaveBeenCalled();
  });

  it('reds out and disables an uncached row while offline', async () => {
    setOnline(false);
    fakeOverlayCache({});

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('routes')).toBe('unavailable-offline');
    expect(rowDisabled('routes')).toBe(true);
  });

  it('resolves uncached when the cache module is absent or throws', async () => {
    fakeOverlayCache({ favourites: GEOJSON }, { rejects: true });

    await expect(window.pwaLayerSyncStatus.refresh()).resolves.toBeUndefined();

    expect(dotState('favourites')).toBe('uncached');
  });
});

// SNOW-904: the downloads row carries no dot — it draws a list that is
// always local. It has no OVERLAY_RESOURCES entry, so a refresh must simply
// pass it by. (SNOW-1073 removed the other dotless row, swisstopo's slope
// raster, which this app could not probe.)
// SNOW-1742: Your recordings draws the reader's recordings from the trip lines
// map.js writes through, so its dot reads that row, not one of its own.
describe('the Your recordings row', () => {
  beforeEach(() => {
    buildFixture({ idbRows: ['your_season'] });
    vi.stubGlobal('caches', fakeCaches());
  });

  it('greens when the trip lines are held, and asks for nothing else', async () => {
    const cache = fakeOverlayCache({ trip_lines: GEOJSON });

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('your_season')).toBe('cached');
    expect(cache.getOverlay).toHaveBeenCalledWith('trip_lines');
    expect(cache.getOverlay).not.toHaveBeenCalledWith('your_season');
  });

  it('reds out while offline with no trip lines held', async () => {
    setOnline(false);
    fakeOverlayCache({});

    await window.pwaLayerSyncStatus.refresh();

    expect(dotState('your_season')).toBe('unavailable-offline');
  });
});

describe('rows with no dot (downloads)', () => {
  it('paints nothing and touches nothing for the row', async () => {
    buildFixture({ dotlessRows: ['downloads'] });
    vi.stubGlobal('caches', fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] }));

    await window.pwaLayerSyncStatus.refresh();

    for (const key of ['downloads']) {
      expect(document.querySelector(`[data-overlay-key="${key}"] .sync-dot`)).toBeNull();
      expect(rowDisabled(key)).toBe(false);
    }
    // The rest of the menu still resolved.
    expect(dotState('l1')).toBe('cached');
  });
});

describe('refresh coalescing (SNOW-613)', () => {
  it('runs one pass when a single caller asks', async () => {
    const caches = fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();
    expect(caches.match.mock.calls.length).toBeGreaterThan(0);
  });

  it('collapses a burst of concurrent calls onto two passes, not five', async () => {
    const caches = fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] });
    vi.stubGlobal('caches', caches);

    // Measure one pass first, so the assertion is in passes rather than in
    // a probe count that would move whenever a row is added.
    await window.pwaLayerSyncStatus.refresh();
    const perPass = caches.match.mock.calls.length;
    caches.match.mockClear();

    // A layers-menu open, a region tap and a connectivity flip can all land
    // in the same tick.
    await Promise.all([
      window.pwaLayerSyncStatus.refresh(),
      window.pwaLayerSyncStatus.refresh(),
      window.pwaLayerSyncStatus.refresh(),
      window.pwaLayerSyncStatus.refresh(),
      window.pwaLayerSyncStatus.refresh(),
    ]);

    // The leading pass plus ONE trailing pass for everyone who arrived
    // during it — not five passes, and not one (see the next case).
    expect(caches.match.mock.calls.length).toBe(perPass * 2);
  });

  it('gives a caller arriving mid-pass a result probed after it asked', async () => {
    // Trailing, not leading, is the whole point: a download that has just
    // written its tiles calls refresh(), and handing back the pass already
    // running would settle its dots against state from before the write.
    const caches = fakeCaches({ hitPaths: [] });
    vi.stubGlobal('caches', caches);

    const first = window.pwaLayerSyncStatus.refresh();
    // Cache the resource while the first pass is in flight.
    caches.match.mockImplementation(async (request) => {
      return new URL(request.url).pathname === MAJOR_REGIONS_PATH
        ? new Response('{}')
        : undefined;
    });
    const second = window.pwaLayerSyncStatus.refresh();

    await Promise.all([first, second]);

    expect(dotState('l1')).toBe('cached');
  });

  it('starts a fresh pass once the previous burst has settled', async () => {
    const caches = fakeCaches({ hitPaths: [MAJOR_REGIONS_PATH] });
    vi.stubGlobal('caches', caches);

    await window.pwaLayerSyncStatus.refresh();
    const perPass = caches.match.mock.calls.length;
    caches.match.mockClear();

    await window.pwaLayerSyncStatus.refresh();

    // The guard is not a one-shot latch — a later menu open still re-probes.
    expect(caches.match.mock.calls.length).toBe(perPass);
  });
});
