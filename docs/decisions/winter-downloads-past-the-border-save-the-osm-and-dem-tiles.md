---
name: winter-downloads-past-the-border-save-the-osm-and-dem-tiles
description: Winter downloads past the Swiss border save OSM, relief and contour tiles (record.basemaps[].beyond, beyondAreaUrls; SNOW-1473)
status: current
last-reviewed: 2026-12-03
---

# A Winter download past the border saves the map drawn there

**Decision.** SNOW-1473. With the Winter map on screen, a download over
ground outside Switzerland, or across its border, saves the Winter map
alone, together with what it draws past the border. Since SNOW-1615 there
is no `map_beyond_switzerland` flag in front of it, and the Winter map is
also the fallback a download saves where the map on screen does not cover
the ground (IGN (FR) over Italy, say), part included. Before
this, such a download saved a foreign map (or none of the map past the border),
and the area drew blank offline.

Past the border the Winter style draws through three protocols, each answered
by a worker fetching real urls
([the-winter-map-beyond-switzerland-is-restyled-osm.md](the-winter-map-beyond-switzerland-is-restyled-osm.md)).
The download saves those urls:

| protocol | what is saved | zooms |
|---|---|---|
| `osmclip://` | the OSM style, its TileJSON, and every OpenMapTiles tile not wholly inside the swisstopo extent | the area's band |
| `alpinerelief://` | one elevation tile per cell, ours first, AWS's terrarium tile when ours fails | the area's band, inside `BEYOND_GATE` |
| `dem-contours://` | the elevation tiles the contour worker reads (each cell and its eight neighbours), ours alone | z11–14, inside `BEYOND_GATE`, when contours are on |

`beyondAreaUrls` (`static/js/basemap_download_core.js`) plans them;
`tileWhollyInside` skips a tile the clip worker would answer empty, and never
calls a border tile inside. `BEYOND_GATE` is a frozen copy of
`pwaBeyondSwitzerlandCore.ALPINE_GATE`, which loads outside the map bundle;
a Vitest pins the two equal.

**The record.** The Winter entry of `record.basemaps` gains `beyond`:

```
{osm: {template, deps}, relief: {primary, fallback, fallbackCells},
 contours, overview: {osmBand: [0, 7], reliefBand: [6, 7]}}
```

`osm.template` is the template the OSM TileJSON named on the day of the
download, so a rotated OpenFreeMap build leaves a stored area whole: it is
read back with the urls it was saved under. `relief.fallbackCells` names the
cells whose relief came from AWS. `beyondExpectedUrls` rebuilds the urls a
record should hold.

The warm fetches the two OSM documents again, and the copy that lands can
name a newer build than the one the page read (that read may come from a
cache). So once the tiles land, the page writes the documents it planned
from into the area's bucket over the warm's copies (`_pinBeyondDocuments`),
on a download and on a Sync that planned from today's documents. The stored
TileJSON and the stored tiles then always name the same build.

Every download now stamps its primary entry with what it knew of the part,
`beyondChecked: {flag, active}`: whether the flag was on (always `true`
since SNOW-1615, kept so older records read the same) and which map was on
screen. A Swiss map a Sync adds is stamped with the map the area was saved on.
So a record with no part tells "saved before the part existed" from "the part
did not apply" (see Areas saved before this).

A url planned for two parts of a run (a relief tile that is also a 3D
elevation tile, say) is posted once and counted to the first part that named
it. The part past the border comes before terrain, so such a tile counts to
the map, and its failure reads red.

**Two sources for the relief, one for the contours.** The relief worker asks
our DEM first and AWS on a 204, a 404, a failure or a throw, so a download
does the same: the service worker's `warm-cache` message carries `fallbacks`
(primary url → second url), and its reply names the urls that fell back
(`fellBack`). The contour worker reads our DEM alone, so a contour tile has no
second source, and a 204 or 404 from it is stored as it came (`storeEmpty`):
it is the answer the worker gets online too. A contour tile that fails leaves
the map unfinished.

**The overview past the border is its own bucket.** The shared base layer
draws below a download's z10 floor. Past the border it is OSM z0–7 and relief
z6–7 over the gate, in the bucket `base-swisstopo_winter-beyond`, topped up on
the tail of the download and on every Sync from the record's `beyond`, whatever
map is on screen. The Swiss bucket's band and staleness check do not change.
Both top-ups share the run log's one `base-layer` stage, their counts summed.
In the Downloads sheet the overview, like every overview, is not a row;
wherever it is named (`basemapLabel`, the budget segments, a row's focus), it
is named as the Winter map (`pickerBasemapKey`).

Measured on 2 Dec 2026 over `ALPINE_GATE` (5.0–16.6°E, 43.7–48.3°N):

| layer | z0–7 (z6–7 for relief) | z8 adds | z9 adds |
|---|---|---|---|
| OSM (OpenMapTiles) | 12.7 MB | 14.5 MB | 38.1 MB |
| our relief | 4.2 MB | 9.5 MB | 25.6 MB |
| AWS relief | 1.8 MB | | |

The relief stops at z7: z8 and z9 would add 35 MB to every reader's budget
before a single area is saved. MapLibre draws z8 and z9 from the stored z7
tile, softer, as it does for OpenFreeMap
([the-base-layer-band-follows-the-basemap-extent.md](the-base-layer-band-follows-the-basemap-extent.md)).

**Pricing.** A cell past the border costs `beyondDownloadPerCell`: two
near-empty Swisstopo tiles outside the extent (4 KB each), or two full ones
across it, plus an OSM tile (50 KB), a relief tile (192 KB) and, with
contours, half a ring of neighbours (96 KB). The OSM tile's 50 KB is
`BEYOND_OSM_BYTES_PER_TILE`, OpenFreeMap's measured figure; it priced off
`FALLBACK_BASEMAP_KEY` until SNOW-1615 pointed that at the Winter map. Until this device holds the
overview past the border whole, a download also adds `BEYOND_OVERVIEW_MB`, 19 MB: the measured 12.7 MB of OSM
and 4.2 MB of relief, plus 1.8 MB in case every relief tile falls back to AWS.
"Whole" means its base-layer record is marked `complete`. A top-up writes
that only when it was not cancelled, nothing failed and every url it planned
landed. A top-up whose plan finds nothing missing marks an existing record
`complete`. The reading starts as the map page boots, so the first price is
right. The roundel, the framed area and the drop zone show that figure. The device
ceiling judges it, and so do the runner's quota and budget pre-flights. A
Sync that adds the part prices each OSM tile at `BEYOND_OSM_BYTES_PER_TILE`
and each elevation tile at the elevation tiles'.

**Areas saved before this.** A Winter area past the border with no `beyond`
reads red (`beyondMapMissing`, `recordOutcome`'s `beyondMissing`), since it
draws nothing there offline. That covers two kinds of record:
- an unstamped record whose primary map is Winter, alone or with the
  OpenFreeMap a cross-border download then added;
- a stamped record made with the flag off and the Winter map on screen.

A stamped record made with the flag on, or with another map on screen, never
reads as missing it.

So turning the flag on made every cross-border Winter area saved with it off
read red until it was synced; with the flag gone (SNOW-1615) no new record
can be stamped off. That is the intended rollout: a download made
today would have saved the part. Sync adds the part (`_addBeyondPart`), fetching only the
urls the bucket lacks, under the download's budget checks. A stored part whose
OSM template has since rotated is re-planned under today's.

A Winter download wholly past the border made before this saved OpenFreeMap
alone. It never reads as missing the part and never gets it. Offline under
the Winter map it draws blank past the border. That is the product rule: old
OpenFreeMap downloads are left as they are, with no work to keep them.

**Which surfaces check it.**

| surface | the area's part (`beyondExpectedUrls`, `beyondMapMissing`) | the overview bucket |
|---|---|---|
| Downloads sheet: dot and row | yes | yes (`beyondOverviewMissing`) |
| region roundel (`_probeDone`, `beyondPartWhole`) | yes; a short part reads 'incomplete' and the tap runs `_addBeyondPart` | no |
| `/offline/` and `static/offline.html` (`tileReading`) | the urls only | no |

The roundel and `/offline/` read only the area's own urls. A short overview
shows on the sheet alone.

**Why.** The Winter map is drawn past the border for every reader, and a
download that saves something other than the map on screen breaks the promise
SNOW-1478 made: the map an area saves is the one it draws offline.

**Why not the foreign map as well.** It would be a second copy of the same
ground against the 500 MB budget, for a map the reader did not choose.

## Consequences

- With IGN or basemap.at on screen, a download over its own country saves
  that map; over ground it does not cover, it saves the Winter map with the
  part ([swiss-downloads-save-the-swisstopo-map.md](swiss-downloads-save-the-swisstopo-map.md)).
  OpenFreeMap is no longer a choice (SNOW-1615).
- With the flag off, a download saved what it did before, and stamped its
  record with `beyondChecked`. The flag is gone since SNOW-1615.
- `/offline/` and `static/offline.html` load `swisstopo_extent.js` so their
  tile reading can rebuild the urls. The service worker precaches it with the
  other audit scripts.
- The offline assurance suite downloads a fixed Austrian region and a framed
  area across the border with every flag on
  (`tests/offline/test_beyond_switzerland_downloads_offline.py`).
