---
name: the-map-decides-whether-an-area-works-offline
description: Downloaded area works offline when the map is whole — areaOutcome complete/usable/unusable, parts, retryable, legacy, auto-retry
status: current
last-reviewed: 2026-11-29
---

# The map decides whether an area works offline

SNOW-1583. Amends
[downloads-is-the-home-for-offline.md](downloads-is-the-home-for-offline.md)
(the dot and its reason line) and
[a-failed-addition-never-hides-a-working-map.md](a-failed-addition-never-hides-a-working-map.md)
(the step notices).

**Decision.** A downloaded area works offline when **the map** is on the
device, and only then. The map is the basemap's area tiles at every zoom of
the area's band, the shared base layer below them, and the documents they
draw with: the style, each TileJSON, the sprite and the glyphs. Terrain,
the Swiss map, bulletins, weather, SAC tours, ski resorts, region
boundaries, community observations and the reader's own routes, trips and
places are not the map. They are "the rest".

- **Parts.** A run counts what it fetched part by part, under the keys
  `inventoryFor` uses plus `boundaries` and `base`: `map`, `base`, `swiss`,
  `terrain`, `boundaries`, `bulletin`, `weather`, `resorts`, `tours`,
  `routes`, `trips`, `places`, `reports`. Each part is `{ok, failed}`.
  `base` is the shared base layer's top-up, counted apart from the area's
  own tiles but read as the map: a sync that cannot plan it (another map
  on screen) leaves it as the last top-up did, and a download whose map
  did not land counts it unchecked (one failure). The runner
  (`basemap_download_runner.js`) counts each posted url to its part; the
  content plan (`assembleAreaContentURLs`) counts the overlay feeds it
  fetched itself, and a planning request that failed counts one failure to
  every part it would have fed. A failure the worker counted without naming
  counts to the map when the warm posted map urls, since nothing says the
  map is whole.
- **Outcome.** `basemap_download_core.areaOutcome(parts)`:
  - `complete` when no part has a failure;
  - `usable` when the map has none and another part, `swiss` included, does;
  - `unusable` when the map or the base layer has a failure, or nothing
    of the map landed.
- **Record.** Every download writes its record, whatever the outcome, with
  `outcome`, `parts` and `retryable` (`pwaBasemapAreas.withRun`). A sync or
  refresh lays its parts over the record (`mergeRun`): only the parts it
  fetched change, each part's `failed` becomes what that run still could
  not fetch and its `ok` adds what it did. A sync touches a part only on
  evidence: the map and the Swiss map once it could read the dependency
  list and the tile grid, the terrain once it could read the list, the
  base layer once it ran a top-up, the boundaries once it fetched (or
  found held) the region, major-region and sub-region feeds. A grid read whole counts the map as
  landed. It counts a Swisstopo url to `swiss` where another map draws
  the area, as the download did. A failed replacement under
  another basemap keeps the old record whole and stores the run in
  `lastRun`.
- **Retryable.** A record is `retryable` when one of its failures is one a
  retry can mend: no connection, a server error (5xx or throttled), or a
  run the device stopped part way (`retryableFrom`, over SNOW-1582's
  `failureKind`). A 403, 404 or 410 is never retried, and full storage
  keeps its own message. Each url that failed that way is kept on the
  record (`gone`); the background sync never fetches one, and counts it
  still missing. The reader's own Sync now and Refresh fetch everything,
  and a url they fetch leaves `gone`.
- **Legacy records.** A record written before this ticket reads through
  `recordOutcome`: a missing render dependency or missing tiles is
  `unusable`; `contentIncomplete`, missing terrain or a missing Swiss map is
  `usable`; everything present is `complete`. An orphaned bucket, with no
  record, is `unusable`.
- **The dot.** `complete` is green (`--color-sync-ok`), `usable` amber
  (`--color-sync-partial`), `unusable` red (`--color-sync-blocked`). The only
  words on a failed row are SNOW-1582's "Download failed · View log". The
  reason lines, the step notices, the Incomplete popover and the sync
  result toasts are gone. The inventory shows each part with a tick or
  "Missing".
- **Auto-retry.** `offline_autosync_core.dueAreas` also picks an amber or
  red record whose `retryable` is true. `runBackgroundSync` runs `syncArea`
  for it, which fetches what the area lacks, tiles and base layer included,
  under the same lock, ledger and one-hour back-off. A record whose
  bucket is gone stops being retried (only a re-download can mend it) and
  stays red. Any connection will
  do; Save Data still holds it back. A red row shows the sync's progress
  bar; an amber one syncs with no bar.
- **Available offline.** `offline_ready_core.areaOutcome` counts an area
  ready when its outcome is not `unusable`.

## Why

One missing tour, bulletin or forecast marked the whole area Incomplete,
even when the map was fully saved. The area worked offline, and the sheet
said it did not. The dot is a promise kept on a mountain with no signal, so
it has to say what the reader can rely on there: whether the map draws.
What else is missing is worth fetching, and the app now fetches it by
itself when a retry can help, so the reader does not have to tap Retry.

A missing Swiss map was green from 10 Nov 2026. It is amber now: it is not
the map, but it is something the area should hold and does not.

## Consequences

- `downloadSucceeded` is gone. `contentOutcome` stays as the rule for the
  content stamps (`contentAt`, `contentIncomplete`), which legacy readers
  and the roundel's date still read.
- The base-layer top-up runs before `finish`, so the run's `base` count
  includes it; a base layer that half-landed makes the area red.
- `syncArea` fetches the area tiles a short grid lacks, so a red area is
  mended by a sync rather than a re-download. The orphan row's "Retry" is
  "Sync now", as every row's sync is.
- A record from an older cached shell carries no `outcome` and reads through
  the legacy table, so the rollout needs no migration.
