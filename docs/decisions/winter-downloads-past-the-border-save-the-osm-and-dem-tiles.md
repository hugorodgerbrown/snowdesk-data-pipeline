---
name: winter-downloads-past-the-border-save-the-osm-and-dem-tiles
description: Winter downloads past the Swiss border save OSM, relief and contour tiles (record.basemaps[].beyond, beyondAreaUrls; SNOW-1473)
status: current
last-reviewed: 2026-12-02
---

# A Winter download past the border saves the map drawn there

**Decision.** SNOW-1473. With `map_beyond_switzerland` on and the Winter map
on screen, a download over ground outside Switzerland, or across its border,
saves the Winter map alone, together with what it draws past the border. Before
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
`pwaBeyondSwitzerlandCore.ALPINE_GATE`, which loads only behind the flag; a
Vitest pins the two equal.

**The record.** The Winter entry of `record.basemaps` gains `beyond`:

```
{osm: {template, deps}, relief: {primary, fallback, fallbackCells},
 contours, overview: {osmBand: [0, 7], reliefBand: [6, 7]}}
```

`osm.template` is the template the OSM TileJSON named on the day of the
download, so a rotated OpenFreeMap build leaves a stored area whole: it is
read back with the urls it was saved under. `relief.fallbackCells` names the
cells whose relief came from AWS. `beyondExpectedUrls` rebuilds the urls a
record should hold, which is what the tile reading on `/offline/` and the
Downloads sheet check.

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
contours, half a ring of neighbours (96 KB). The roundel, the framed area and
the drop zone show that figure, and the device ceiling judges it.

**Areas saved before this.** A Winter area past the border with no `beyond`
reads red (`beyondMapMissing`, `recordOutcome`'s `beyondMissing`), since it
draws nothing there offline. Sync adds the part (`_addBeyondPart`), fetching
only the urls the bucket lacks, under the download's budget checks; a stored
part whose OSM template has since rotated is re-planned under today's.

**Why.** The flag puts the Winter map past the border for every reader, and a
download that saves something other than the map on screen breaks the promise
SNOW-1478 made: the map an area saves is the one it draws offline.

**Why not the foreign map as well.** It would be a second copy of the same
ground against the 500 MB budget, for a map the reader did not choose.

## Consequences

- With IGN, basemap.at or OpenFreeMap on screen, a download past the border
  saves what it did before ([swiss-downloads-save-the-swisstopo-map.md](swiss-downloads-save-the-swisstopo-map.md)).
- With the flag off, nothing changes.
- `/offline/` loads `swisstopo_extent.js` so its tile reading can rebuild the
  urls. `static/offline.html` does not, and reads such an area as "Can't tell".
- The offline assurance suite downloads a fixed Austrian region and a framed
  area across the border with every flag on
  (`tests/offline/test_beyond_switzerland_downloads_offline.py`).
