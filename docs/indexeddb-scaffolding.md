---
name: indexeddb-scaffolding
description: IndexedDB wrapper (window.pwaDb, db.js) — schema, queue:mutations, meta:app, data:* and guest device stores, log:* stores
status: current
last-reviewed: 2026-12-27
---

# IndexedDB scaffolding

Client-side storage foundation for the Snowdesk PWA — spec §3.8, §7.2.
Every subsequent client-side spec ticket (mutation queue SNOW-376,
event buffer SNOW-385, cached bulletin data) writes to the same
per-app IndexedDB database, keyed by a small set of long-lived object
stores.

Loaded on every public page from `apps/public/templates/public/base.html`
as the first PWA script (deferred). Exposes exactly one surface:
`window.pwaDb`.

## Database

- Name: **`snowdesk-pwa-v1`** — the `v1` suffix is a namespace, not a
  schema version. Bumped **only** if the store namespace itself changes
  (e.g. a fundamental rework); store additions are handled by
  incrementing `DB_VERSION` inside the wrapper.
- Current schema version: **11** (SNOW-1761 added `data:device_routes`; SNOW-1760 added `data:device_saves`; SNOW-1582 added `log:download_runs`
  with its `areaId` index; SNOW-1062 removed `data:route_bulletins`,
  which SNOW-973 had added at v7; SNOW-661 added `data:panel_rows`; SNOW-812 added `log:debug`;
  SNOW-492 added `data:map_overlays`; SNOW-482 added `log:sync`; v2
  added `data:favourites`).

## Object stores

Declared statically in `static/js/db.js::STORES`. Every store present
in the source is created on the first open() at that version and
never removed.

| Store              | keyPath         | autoIncrement | Consumer                     |
|--------------------|-----------------|---------------|------------------------------|
| `queue:mutations`  | `id`            | true          | SNOW-376 mutation queue (`window.pwaMutationQueue`) |
| `queue:events`     | `id`            | true          | SNOW-385 telemetry buffer    |
| `meta:sync`        | `resource`      | false         | last-sync timestamps         |
| `meta:app`         | `key`           | false         | install ts, first-launch, opt-in, `push.subscribed_before`, `mutations.principal` (SNOW-462 — last-seen principal for mutation-queue partitioning), `basemap.origins` (SNOW-487 — durable mirror of the SW's `_basemapOrigins` allowlist, written by `static/js/map.js` and lazily rehydrated by `static/js/sw.js`'s `_hydrateBasemapOrigins()` after an idle worker restart), `basemap.customAreas` (SNOW-522, array shape since SNOW-635 — every persisted custom-area basemap download, written by `static/js/map_basemap_downloads.js`'s `_appendCustomArea` and read through `basemapDownloadedAreas()`; see below), `basemap.regions` (SNOW-570 — one row per downloaded region, written/read by `static/js/map_region_download.js`'s `_recordRegionDownload` / `_probeDone`; see below), `basemap.budgetMb` (SNOW-586 — device-local override of the standing pinned-download byte budget, `DOWNLOAD_BUDGET_MB` (500) if absent; written by the "Manage downloads" sheet's budget `<select>`, SNOW-588 — `BUDGET_KEY` in `static/js/map_downloads_manager.js`), `network.mode` (SNOW-742/748 — the user-forced or auto-latched offline mode, see [`offline-map.md`](offline-map.md#network-mode-snow-742-snow-748)), `mutations.ack:<idempotency key>` (SNOW-1262 — one per replayed queue row that names a `kind`, `{kind, uuid, at}`, written by the page drain and `sw.js`'s `_selfDrainMutations()`, pruned after seven days), `mutations.discard-notice` (SNOW-1262 — left by the worker's drain guard when it discards a `kind` row, shown and deleted by the next page load; see [`mutation-queue.md`](mutation-queue.md#saving-a-drawn-route-offline-snow-1262)) |
| `data:favourites`  | `uuid`          | false         | SNOW-418 favourites offline cache |
| `log:sync`         | `id`            | true          | SNOW-482 sync-log panel — rolling record of recent real (un-cached) server round-trips, trimmed to the newest 100 rows |
| `data:map_overlays`| `key`           | false         | SNOW-492 map overlay offline cache — one row per resource (`'favourites'` / `'community_reports'` / `'routes'` since SNOW-687), written/read by `static/js/map_overlay_offline_cache.js` (`window.pwaMapOverlayCache`) |
| `data:panel_rows`  | `key`           | false         | SNOW-661 offline rows for a map UGC panel — one row per panel (`'observations'`, and `'routes'` since SNOW-950), written/read by `static/js/observations_offline.js` (`window.pwaObservationsOffline`) and `static/js/routes_offline.js` (`window.pwaRoutesOffline`) — on a panel swap and on `panel_rows_cache.js`'s idle warm |
| `data:device_saves`| `id`            | false         | SNOW-1760 a guest's saved places — the only copy, not a cache. Written/read by `static/js/device_saves.js` (`window.pwaSavedPlaces`); a row's shape heads `device_saves_core.js`. Kept when the account changes: signing in moves the rows, and `claimed_by` says whose a half-moved row is |
| `data:device_routes`| `id`           | false         | SNOW-1761 a guest's saved routes, each with the Feature the server drew for it, and a GPX file's signed `track` (SNOW-1762). As `data:device_saves`: the only copy, kept when the account changes. Written/read by `static/js/device_routes.js` (`window.pwaSavedRoutes`); a row's shape heads `device_routes_core.js` |
| `log:debug`        | `id`            | true          | SNOW-812 on-device debug trace — rolling diagnostic record of the page-side and service-worker decisions the map's silent fallbacks swallow, trimmed to the newest 500 rows. Written in batches by `static/js/debug_log.js` (`window.pwaDebugLog`), which is the store's only writer: `static/js/sw.js` relays its lines to the page rather than opening the DB itself. See [`debug-log.md`](debug-log.md) |
| `log:download_runs`| `id`            | true          | SNOW-1582 download run log — one entry per Download, Retry or Sync, indexed on `areaId`, the newest five per area kept (trimmed in the write's transaction). Written by `static/js/download_run_log.js` (`window.pwaDownloadRunLog`), read on `/offline/` by `offline_audit.js`. Written whether or not the debug log records. See [`offline-map.md`](offline-map.md#the-download-run-log-snow-1582) |

Alongside `basemap.origins` and `sw.devShellCache`, `meta:app` also
carries **`debug.enabled`** (SNOW-812) — the durable mirror of the
debug trace's on/off state, so a service worker the browser terminated
and restarted can rehydrate it (`sw.js`'s `_hydrateDebugLogEnabled()`).

`data:*` is a reserved namespace for cached server-data copies.
`data:favourites` (v2) was its first occupant; `data:map_overlays` (v4,
SNOW-492) is the second and `data:panel_rows` (v6, SNOW-661) the third.
`data:route_bulletins` (v7, SNOW-973) was the fourth until SNOW-1062
removed it at v8 —
see [`docs/offline-first.md`](offline-first.md) §12.6 for the
cached-with-explicit-staleness contract they follow. `data:device_saves` (v10, SNOW-1760) and
`data:device_routes` (v11, SNOW-1761) are the exception to the namespace: a guest's own places and
routes, held nowhere else. When a further
consumer adds a store, bump `DB_VERSION` — `_runMigrations` creates any
store in `STORES` the open DB is missing, so an addition needs no branch
of its own. A removal bumps `DB_VERSION` and moves the store's name to
`RETIRED_STORES`, which `_runMigrations` deletes from any DB that still
has it.

### `data:map_overlays` row shape (SNOW-492)

```js
{
  key,        // 'favourites' | 'community_reports' | 'routes' (SNOW-687)
  geojson,    // the last successfully-fetched FeatureCollection, verbatim
  cached_at,  // ISO 8601 timestamp — observability only, not a store-level
              // expiry cutoff (favourites and routes never expire;
              // community reports apply the existing 48h age-fade window
              // at read-back time, in static/js/map.js's
              // dropExpiredCommunityReports)
  principal,  // SNOW-493 — the signed-in account (or null) for the
              // PRINCIPAL_SCOPED resources (favourites, routes); absent on
              // community_reports, which is public data
}
```

### `data:panel_rows` row shape (SNOW-661, SNOW-950)

```js
{
  key,        // 'observations' | 'routes' — the PANEL, not the things it
              // lists
  body,       // the list endpoint's last successful response, verbatim:
              // the server's rendered rows, translations and all
  cached_at,  // ISO 8601 timestamp — what report.js and routes.js stamp
              // their "last updated HH:MM" line with
  principal,  // the signed-in account (SNOW-493's partitioning), or null
              // for an anonymous session. A row whose principal does not
              // match the current one reads back as null
}
```

The markup rather than a record per observation or per route: the row's
meta line is server-translated — a region name, a `<time datetime>`
element and a what3words line on an observation, a distance and ascent
line on a route — so rebuilding it client-side would mean assembling a
translated, markup-bearing sentence in JavaScript, the string class
`i18n-lint` exists to catch. See either module header for the whole
argument, and [`offline-first.md`](offline-first.md) §12.6 for the
relaxation it sits under.

The two panels each own their key and write only for their own
container: `observations_offline.js` matches `[data-report-rows]` and
`routes_offline.js` matches `[data-routes-rows]`, which is what stops one
panel caching another's list (SNOW-722). The favourites panel keeps no
row here — it has its own `data:favourites` store.

### `meta:app` row shape — `basemap.customAreas` (SNOW-522, SNOW-586, SNOW-635)

Every persisted custom-area basemap download — see
[`offline-map.md`](offline-map.md#custom-area-download-snow-522) for the
full feature. SNOW-635 turned this from a single row into an ARRAY, one
entry per downloaded custom area — a confirmed download previously
replaced the one row outright; it now APPENDS a new entry under its own
freshly minted `id` (`generateCustomAreaId`), so more than one custom
area can exist at once:

```js
{
  key: 'basemap.customAreas',
  value: [
    {
      id,           // 'custom-<uuid>' (generateCustomAreaId), or the
                    // reserved legacy 'custom' for an area migrated in
                    // place from a pre-SNOW-635 device's single row (see
                    // below) — this is also the area's pinned Cache
                    // Storage bucket's own name suffix
      ordinal,      // SNOW-635 — one above the highest ordinal already
                    // stored when this area was confirmed (1 for the
                    // very first). No persisted counter; gappy after a
                    // delete, deliberately (see map.js's own comment)
      bbox,         // [west, south, east, north] in degrees — the framed area
      band,         // [minZ, maxZ], currently always [10, 14] (MICRO_BAND)
      centre_tile,  // {z, x, y} — stored, but no longer what the done-probe
                    // checks (see below); kept alongside bbox/band as the
                    // full basemap_tiles.py centre_tile shape
      name,         // SNOW-635 — set ONLY by a rename
                    // (static/js/map_downloads_manager.js's Rename
                    // control, via window.pwaBasemapDownloads.rename()).
                    // ABSENT on the STORED record until then — the default
                    // "Custom area N" label is filled in on every READ
                    // instead (basemap_downloaded_areas.js's
                    // basemapDownloadedAreas(), from `ordinal`), never
                    // written back here, which is what
                    // keeps it translatable. (Through SNOW-634 this was
                    // always set at download time, off the control's own
                    // data-area-label attribute — that attribute is gone.)
      template,     // SNOW-632 — the tile sources this run actually
                    // fetched (a `string[][]` since SNOW-843; a bare
                    // string on an older record), recorded so a later run
                    // can tell whether the active basemap has changed
      basemapKey,   // SNOW-645 — the picker key the run was made under
      deps,         // SNOW-844 — the render-dependency urls (style,
                    // TileJSON, sprite) the run fetched
      glyphPrefix,  // SNOW-871 — the glyph prefix the run promoted under
      bytes,        // this run's own reported on-disk size, recorded
                    // outright — never accumulated, and (SNOW-635) never
                    // needing to be, since every area now owns a bucket
                    // no other run ever writes into
      savedAt,      // ISO 8601 timestamp of the confirmed download
      contentAt,    // SNOW-924 — when the area's bulletins/weather were
                    // last fetched in full; absent means never
      contentIncomplete, // SNOW-932 — true when the last content run fell
                    // short; absent means fine (deleted on success)
    },
    // ...one entry per downloaded custom area
  ],
}
```

**Migration.** Lazy, on first read, inside `basemapDownloadedAreas()`
(`static/js/map_basemap_downloads.js`'s `_readCustomAreas`) — the same boot-path read the
roundel's own probe already makes. If the legacy single-row
`basemap.customArea` is present and `basemap.customAreas` is not, it is
wrapped as a one-entry array (`id: 'custom'`, `ordinal: 1`) and the old
key is deleted. Best-effort: a failed write degrades to reading the
legacy row as a one-entry list for that call, never throws — this sits on
the same read path both the roundel and the manage sheet depend on. The
legacy area keeps id `'custom'` rather than a freshly minted one, because
Cache Storage has no rename and its existing
`snowdesk-basemap-pinned-custom` bucket has to keep resolving under the
same name.

Each entry only records *where* the frame was — whether it is actually
downloaded is never read off it directly, always re-probed against real
pinned-cache contents — every per-area bucket, unioned (SNOW-586,
`pinnedBasemapCacheURLs`). The code has checked FULL coverage — every tile
of `buildBlob(bbox, ...band)`, via
`static/js/basemap_download_core.js`'s `blobFullyCached` — since SNOW-570,
not a `centre_tile` proxy: a single cached tile is not evidence the whole
area is available offline (a neighbouring download can cache one tile of
an area without covering it). This is the same "layers menu is a live
cache-state dashboard" invariant every download control follows — see
[`offline-map.md`](offline-map.md#downloaded-tiles-overlay-snow-570-rings-removed-snow-587-sheet-bound-snow-645).

### `meta:app` row shape — `basemap.regions` (SNOW-570, SNOW-583, SNOW-586)

One entry per region the user has deliberately downloaded — see
[`offline-map.md`](offline-map.md) for the full "Download basemap"
feature. Written/read by `static/js/map_region_download.js`
(`_recordRegionDownload` / `_probeDone`); a re-download of the same
region replaces only that region's own entry:

```js
{
  key: 'basemap.regions',
  value: [
    {
      region_id,  // e.g. 'CH-4115'
      z,          // SNOW-583 — the blob's own clipped tile rows
                  // ({"<z>": {"<y>": [xmin, xmax]}} — one span per
                  // surviving row), i.e. the tile set the run ACTUALLY
                  // fetched (region plus a tile of margin), not the
                  // region's bbox. `_probeDone` reads this back directly
                  // and hands it to blobFullyCached, so coverage is
                  // checked against what was downloaded
      band,       // [minZ, maxZ] the run actually fetched
      name,       // SNOW-586 — the region's display name
                  // (FEATURE_BY_REGION_ID[region_id].properties.name),
                  // recorded so eviction copy never depends on
                  // regions.geojson still being loaded
      template,   // SNOW-632/843 — the tile sources the run fetched
      basemapKey, // SNOW-645 — the picker key the run was made under
      deps,       // SNOW-844 — the render-dependency urls the run fetched
      glyphPrefix,// SNOW-871 — the glyph prefix the run promoted under
      bytes,      // SNOW-586 — this run's own reported total, recorded
                  // outright (SNOW-632 made a basemap switch REPLACE the
                  // previous copy rather than add to it, so the bucket
                  // only ever holds one run's tiles by the time this is
                  // written — see per-area-pinned-basemap-caches.md)
      savedAt,    // ISO 8601 timestamp of the confirmed download
      contentAt,  // SNOW-924 — see the custom-area shape above
      contentIncomplete, // SNOW-932 — see the custom-area shape above
    },
    // ...one entry per downloaded region
  ],
}
```

Like `basemap.customAreas`, this only records *what was asked for*. The
download roundel still re-probes real pinned-cache contents before reading
`done` — `z` tells it *which* tiles to look for, never *whether* they are
there. `bytes` is the one field read for its own sake rather than as a
probe input: `planEviction` sums it to decide what a new download would
displace (see [`offline-map.md`](offline-map.md)).

### `log:sync` row shape (SNOW-482)

Written by `static/js/pwa_offline.js`'s `appendSyncLogEntry` for every
same-origin response that did NOT carry `X-SW-Cache: hit` (i.e. a real
network round-trip, not a Cache-Storage replay served by
`static/js/sw.js`) and whose path `isLoggableSyncPath` accepts — that
excludes static assets, and `/api/telemetry`, which the page POSTs to
itself every 30 seconds and would otherwise be most of the panel.
`static/js/sync_log.js` filters the same paths again on read, so a
device that already banked telemetry rows under the old rule shows a
clean panel before those rows age out:

```js
{
  id,     // autoIncrement primary key
  at,     // ISO 8601 timestamp
  path,   // request pathname, e.g. "/api/ratings/"
}
```

`appendSyncLog(entry)` writes the row then trims the store to the
newest 100 by deleting the lowest ids via a cursor — `getAll(store,
limit)` would return the wrong end (lowest ids first), so trim and the
newest-first `getSyncLog(limit)` read both walk a cursor instead. Read
out by the `/offline/` sync-log panel (`static/js/sync_log.js`) behind
the `sync_log` waffle flag.

### `queue:mutations` row shape (SNOW-376)

No indexes — the consumer filters/orders rows in memory over
`getAll('queue:mutations')`, exactly as the `queue:events` telemetry
buffer does.

```js
{
  id, idempotency_key, method, url, headers, body, created_at,
  attempts, status,          // 'queued' | 'retry-scheduled' | 'failed'
  next_attempt_at,           // epoch ms
}
```

Full row-shape rationale, backoff schedule, and Background Sync
integration: [`mutation-queue.md`](mutation-queue.md).

## Public API

```js
window.pwaDb = {
  open(),                     // Promise<IDBDatabase>. Memoised per page.
  get(store, key),            // Promise<value | undefined>
  put(store, value),          // Promise<key>
  delete(store, key),         // Promise<void>
  getAll(store, limit),       // Promise<value[]>  (limit optional)
  count(store),               // Promise<number>
  clear(store),               // Promise<void>
  appendSyncLog(entry),        // Promise<void> — put + trim to newest 100 (log:sync, SNOW-482)
  getSyncLog(limit),           // Promise<value[]> — newest first (log:sync, SNOW-482)
  context(),                  // seven-field envelope context (see below)
  isResetRequired(),          // boolean — true after a migration failure
  DB_NAME, DB_VERSION, STORE_NAMES,   // read-only introspection
};
```

Errors from every method are surfaced as rejected promises; callers
`.catch()` and decide their own fallback. The wrapper does NOT swallow
errors — that's the caller's contract (unlike `pwa_reset.js`, which is
a fire-and-forget wipe).

## Migrations

Every schema bump is applied inside `onupgradeneeded`, which is
**idempotent** — re-running against a DB already at the target version
is a no-op because `createObjectStore` is guarded by
`objectStoreNames.contains()`. Add a new store by adding it to `STORES`
and bumping `DB_VERSION`; existing installations upgrade on next open.
A `STORES` entry may carry `indexes` (`{name: {keyPath, unique}}`,
SNOW-1582); `_runMigrations` creates any index a store lacks, on an
existing store through the upgrade transaction.

## Reset Required state

A migration that throws is fatal for the session:

1. The upgrade transaction is aborted.
2. `pwaDb.isResetRequired()` flips to `true`.
3. Every subsequent `open()` returns a rejected promise.
4. The full-screen `#pwa-reset-required` overlay
   (`templates/includes/_pwa_reset_required.html`) is revealed.
5. The overlay's "Reset now" CTA is bound at reveal-time to
   `window.pwaResetLocalData` — the SNOW-378 six-step wipe. No
   confirm() prompt because the overlay itself is already the
   unmissable confirmation.

`VersionError` (from opening the DB at an older version than the one
on disk — usually a rollback) routes through the same path.

## Seven-field envelope context helper

`pwaDb.context()` returns the fixed session/device context every
telemetry envelope will lift (spec §16.1). Cached per page load — a
fresh call is essentially free.

```js
{
  session_id,        // sessionStorage-scoped UUID (random per tab)
  user_id,           // <meta name="pwa-user-id">, or null for anon
  client_version,    // <meta name="pwa-app-version">
  platform,          // "ios" | "android" | "web"
  install_state,     // "standalone" | "browser"
  sw_state,          // "activated" | "none"
  connection,        // navigator.connection.effectiveType or "unknown"
}
```

The three envelope fields the helper does NOT cover are the caller's
responsibility on each `emit()`: `event`, `timestamp`, `properties`.

## Interaction with SNOW-378 (Reset Local Data)

`pwa_reset.js` keeps the six-step wipe (SW → caches → IndexedDB →
web-storage → reload). Its `KNOWN_DB_NAMES` fallback list — used on
browsers without `indexedDB.databases()` — contains this DB's name so
the wipe covers it even without the enumeration API.

## Tests

`tests/js/test_db.js` (Vitest + jsdom + fake-indexeddb — `tox -e js`,
see [`client-side-tests.md`](client-side-tests.md)) covers:

1. Fresh open — all static stores exist at the current version
   (currently 10), including `log:sync`, `data:map_overlays` and
   `data:panel_rows`.
2. Round-trip — `put/get/delete/getAll/count/clear` on `queue:events`.
3. `context()` returns the expected seven envelope-context keys with
   sane defaults, and is stable within a page load.
4. v1→v11 through v10→v11 migrations — open an older-version DB, upgrade,
   and assert the new store(s) exist without disturbing existing rows,
   and that v7's `data:route_bulletins` is deleted; v9 adds
   `log:download_runs` and its `areaId` index, v10 `data:device_saves` and v11
   `data:device_routes`.
5. `appendSyncLog`/`getSyncLog` — newest-100 trim and newest-first read
   order.

`tests/js/test_db_reset_required.js` covers the Reset Required state —
arrange a pre-existing higher-version DB, assert `pwaDb.open()` rejects,
the flag flips, and the overlay is revealed. It lives in its own file
because `_resetRequired` is a one-way per-module latch (Vitest isolates
each test file, giving a fresh module).

## See also

- [`telemetry-pipeline.md`](telemetry-pipeline.md) — the first consumer
  of `queue:events` and `context()` (SNOW-385).
- [`offline-first.md`](offline-first.md) — the umbrella non-negotiables
  index.
- [`push-notifications.md`](push-notifications.md) — consumer of
  `meta:app` (`push.subscribed_before` key, SNOW-380) for launch-time
  Web Push subscription re-verification.
- [`mutation-queue.md`](mutation-queue.md) — the real consumer of
  `queue:mutations` (SNOW-376).
