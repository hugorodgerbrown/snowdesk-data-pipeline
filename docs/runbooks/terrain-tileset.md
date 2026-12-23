---
name: terrain-tileset
description: Terrain tileset — 5 m EPSG:3035 Int16 grid, terrain/v1 Swiss, terrain/v2 Alps (SNOW-1505), seam blend, VM run figures, 204 rule
status: current
last-reviewed: 2026-12-23
---

# Runbook — terrain elevation tileset (SNOW-908, SNOW-1505)

Two versions are published. **`terrain/v1`** is Switzerland only, and is
what the app reads today. **`terrain/v2`** (with `terrain-class/v3`) extends
the same grid across the Alps and was published and verified on
22 November 2026; the app moves to it in SNOW-1459. Everything below holds
for both unless a section says otherwise, and
[terrain/v2: the Alps-wide build](#terrainv2-the-alps-wide-build-snow-1505)
has what changed.

## What this is, and what it is not

A second tileset on the **same origin, the same R2 bucket and the same
Cloudflare Worker** as the basemap — a different artefact, not a different
system. Everything in
[`self-hosted-tiles.md`](self-hosted-tiles.md) about the hostname, the bucket
and the Worker applies unchanged.

**Nothing renders it.** The basemap exists to be painted; this exists to be
*read*. Django fetches a tile and decodes Int16 heights out of it to answer
"what is the height at this coordinate, and therefore what is the slope
angle" — the question SNOW-910 (colouring a route line by the slope it
crosses), SNOW-964 (no-fall passages) and SNOW-839 (scoring a route against
the bulletin) all need, and the one a pre-rendered raster cannot answer.

The browser's terrain surface is a sibling tileset on the same origin, not
this one: the **terrain-class tiles** (SNOW-978), PNGs whose pixels carry a
height, an aspect octant and a 5° slope band, built in `snowdesk-tiles` from
the same swissALTI3D grid with the same Horn kernel and 10 m window as
`sample_slope`. The terrain filter paints them on the device, and since
SNOW-1073 so does the map's slope layer — the filter's "By slope"
mode, which replaced swisstopo's pre-rendered
`ch.swisstopo.hangneigung-ueber_30` raster
([why](../decisions/slope-layer-is-painted-from-our-class-tiles.md)). So
the map's slope shading and the route figures this grid answers come from
one model:

| | Terrain-class tiles | This tileset |
|---|---|---|
| What it is | 256 px PNGs of height, octant and slope band, z12–14 | Our own Int16 height grid |
| Who consumes it | The browser — the terrain filter and the slope layer | Django, server-side |
| Answers | "paint this pixel for this filter" | "this coordinate is 2,417.25 m" |
| Lives in | `TERRAIN_CLASS_TILE_URL`; `static/js/terrain_filter_core.js` | Served from `snowdesk-tiles`; read by `track/terrain.py` (SNOW-917) |

A third tileset on the origin, `terrain-msa/v1`, holds the steepest ground
within 40 m (MSA40), z12–14 and Switzerland only. `TERRAIN_MSA_TILE_URL` turns
it on, and emptying it is the rollback: every surface then rates a slope by the
ground under the point ([why](../decisions/msa40-is-a-separate-swiss-tileset.md)).
Turn it on once `scripts/verify.sh` passes its `terrain-msa` checks, then run
`backfill_route_slope_samples --commit` so saved routes gain the figure.

## Where the build lives

The build, the grid definition and the publish path are in
**[snowdesk-tiles](https://github.com/hugorodgerbrown/snowdesk-tiles)** on
`main`, alongside the basemap pipeline:

| File | What it is |
|------|------------|
| `scripts/terrain_grid.py` | The grid geometry and encoding. **The only copy**, and the contract with SNOW-917. |
| `scripts/fetch_swissalti3d.py` | Lists and downloads the source squares from swisstopo's STAC API. |
| `scripts/cut_terrain_tiles.py` | Cuts the warped raster into skirted Int16 tiles, and writes `grid.json`. |
| `scripts/build-terrain.sh` | The five stages end to end, into `dist/terrain/`. |
| `scripts/vm-build.sh terrain` | The whole VM path — installs GDAL, builds, publishes. |
| `scripts/verify.sh` | Acceptance checks against the live origin. |

Every path in that table is a path in `snowdesk-tiles`, not here. Nothing
in *this* repo builds or serves the tileset; what this repo owns is the
sampling side — SNOW-917, landed as `track/terrain.py`,
`terrain_grid.py` and `terrain_sources.py` (see "What this repo owns",
below).

## The grid, as published on 2026-09-13

The geometry is deliberately **not** configurable in the build script. It lives
in `terrain_grid.py` because it is a contract, not a tunable, and it is
published in `grid.json` so the Django side reads it rather than hardcoding it.

| | Value | Why |
|---|---|---|
| Grid id | `snowdesk-terrain-5m-3035` | |
| Projection | EPSG:3035 (ETRS89-LAEA) | Equal-area and metric across the whole Alps, so a second source can be added without moving the grid. |
| Cell spacing | 5 m | Storage, not analysis — heights are stored, so the analysis window is a read-time choice. Default window is 10 m, matching what swisstopo compute their 30° raster at. |
| Tile | 256 × 256 cells (1,280 m) | One point sample pulls 133 kB, not half a megabyte. |
| Skirt | 1 cell each side → 258 × 258 stored | So a sample in the outermost data cell can read its own neighbours. |
| Tile size | 133,128 bytes | 258 × 258 × 2, exactly, for every tile that exists. |
| Stored value | little-endian Int16, `height_m / 0.25` | 0.25 m keeps quantisation noise below swissALTI3D's own vertical accuracy; whole metres would put ±1.0° of noise on a 10 m window, against thresholds that are 5° apart. |
| Height offset | 0 | |
| Nodata | `-32768` | Distinct from every representable height, including 0 m. |
| Row order | north to south | A plain north-up raster, as GDAL writes one. |
| Column order | west to east | |
| Boundary rule | half-open `[south, north)`, `[west, east)` | **Not GDAL's rule** — a coordinate on a boundary belongs to the cell north and east of it. Only bites on exact multiples of 5 m, and moves the answer by one cell. |
| Grid origin | easting 0, northing 0 | Tile indices are east/north from the CRS origin, so both are positive everywhere in Europe. |

The 2026-09-13 build produced a **71,680 × 49,152 cell** grid — 53,760 tile
slots, of which **27,331 hold data, totalling 3.5 GB**. The rest are empty
because Switzerland is diagonal in a rectangular grid.

## terrain/v2: the Alps-wide build (SNOW-1505)

Same grid id, projection, cell, tile, skirt and encoding as above. What
changed is what fills it.

**Sources.** swissALTI3D wins every cell it covers, exactly as in v1. Beyond
it, the cells come from our own copy of Mapterhorn's elevation data
(`dem/2026-12`, z14 Terrarium tiles, decoded and warped onto the grid), clipped
to the ground a **national** model covers: BEV (Austria), IGN (France), the
Italian provinces and regions, Bavaria, and so on. Ground that only the 30 m
Europe-wide model (GLO-30) covers stays absent, so it answers 204 and the map
hatches it (Hugo, 18 Nov 2026). `grid.json` lists swissALTI3D first and one
`mapterhorn` entry whose `credits[]` names each national model with its
licence, for the app's credits page.

**Area.** The supported area, now including the Bavarian Alps (EAWS's DE-BY
outline, `export_supported_area`), clipped to
`TERRAIN_MAPTERHORN_BBOX = 5.0 43.7 16.6 48.4`. The Pyrenees and Corsica are
out (SNOW-1532).

**Where swissALTI3D meets the fill.**

- A **datum check** at four flat border crossings runs before any bulk
  download (Diepoldsau–Hohenems, Kreuzlingen–Konstanz, Meyrin–Saint-Genis,
  Stabio–Gaggiolo). It stops the build if flat ground either side differs by
  more than **3 m**. The scope said 1 m; Stabio measured +1.55 m on ground both
  models agree on, and Hugo set 3 m on 19 Nov.
- swissALTI3D does not stop at the border. It runs about 3 km into Italy at
  the Theodul Pass and 1.4 km into Austria at Piz Buin, so the checks look for
  where it actually stops, and the seam profiles are 10 km long.
- **The last 250 m of swissALTI3D before its edge are blended into the fill**
  (`blend_seam.py`): `height = w·swiss + (1 − w)·fill`, with `w` rising from 0
  at the edge to 1 at 50 cells in. Without it the Theodul glacier, surveyed in
  different years either side, stepped by 21–23 m between two 5 m cells, which
  the class tiles would have drawn as a line of extreme slope. With it the
  seam step is 0.12 m. Cells further in keep swissALTI3D's height exactly
  (Hugo, 20 Nov).
- So Swiss heights are **not** bit-for-bit those of v1, as the scope first
  promised. Before upload the build compares 300 live v1 tiles with the new
  ones and stops if more than 1% of cells moved by over 2 m, any cell was
  lost, or the mean shifted by over 0.25 m. The published build, with the
  blend: 3,086,866 of 16,139,886 sampled Swiss cells changed, almost all by a
  single 0.25 m rounding step; 48,269 (0.30%) by over 2 m, where swisstopo has
  newer surveys than v1 was cut from or the blend ramps the edge; 4 lost; mean
  −0.002 m; largest +106.75 m. Hugo accepted the tolerance on 19 Nov.

**The run of 19–22 November 2026**, on a Hetzner CPX62 (16 vCPU, 32 GB,
640 GB disk) in Helsinki. Timings are from the operator's pasted logs, so the
shorter ones are to the nearest few minutes:

| Stage | Took |
|---|---|
| Datum check and swissALTI3D listing (43,650 squares) | ~15 min |
| swissALTI3D download | ~13 min |
| Fetch 71,264 z14 tiles from `dem/2026-12` | up to 90 min |
| Decode into 1,155 blocks | ~8 min |
| Warp swissALTI3D to EPSG:3035 | 2 min 23 s |
| Warp the Mapterhorn fill (with the compacted clip outline) | **4 h 12 min** |
| Composite | ~25 min |
| Quantise to `grid.raw` | 3 min 41 s |
| Blend the seam (12,550,257 cells changed) | not timed separately |
| Cut 121,802 tiles | ~4 min |
| Swiss comparison and the local seam and no-data checks | ~5 min |
| Upload `terrain/v2` (16 GB) | **~2.5 h** |
| `terrain-class/v3`: classify, warp z12–14, cut, upload | ~3 h (12:44–15:42) |
| `verify.sh` | ~2 min |

About 13 hours of machine time end to end on a clean first run. The earlier
attempts that stopped and resumed are why the calendar span was longer.

| Output | Size |
|---|---|
| Grid | 184,832 × 103,680 cells (722 × 405 tile slots) |
| `terrain/v2` | 121,802 tiles, 16 GB |
| `terrain-class/v3` | 91,390 tiles, 9.1 GB |
| `dem/2026-12` | 47 GB |
| Peak disk | 385 GB used: `work/terrain` 224 GB, `work/terrain-class` 104 GB, `dist/dem` 47 GB |

**Verified live on 22 Nov 2026** (`DEM_VERSION=2026-12 ./scripts/verify.sh`,
all checks passed):

| Check | Measured |
|---|---|
| Seam, Theodul Pass (CH/IT) | step 0.12 m (limit 3 m) |
| Seam, Piz Buin (CH/AT) | step 0.00 m |
| Grossglockner (AT), published 3,798 m | 3,796.00 m |
| Zugspitze (DE), 2,962 m | 2,960.00 m |
| Ortler (IT), 3,905 m | 3,894.75 m |
| Marmolada, Punta Penia (IT), 3,343 m | 3,342.00 m |
| Barre des Écrins (FR), 4,102 m | 4,099.50 m |
| Aiguille du Midi (FR), 3,842 m | 3,840.50 m |
| Innsbruck valley | 573.50 m |
| Lyon (outside the area) | 204 |
| Gap probe | skipped: every supported-area cell has a national model |

Each summit is read as the highest cell within 100 m of the published
coordinate, because the published coordinates are rounded and a 5 m cell on a
summit face is several metres lower than the top. The rule is published −15 m
to +2 m.

**Traps met on the way**, each now handled in `snowdesk-tiles`:

- Mapterhorn publishes no single coverage file; the polygons are inside each
  source tarball, read from the source.coop mirror because the origin ignores
  Range requests.
- The coverage polygons are huge (676 MB over the Alps); GDAL could not cut
  with them raw, so the build traces a ~5 MB outline first (~7 min).
- The disk check counts the space a resumed target already filled, so a
  resumed run is not refused.
- R2 answered three of the 121,802 tile writes with a 503 ("Reduce your
  concurrent request rate"), which stopped the upload before `grid.json`.
  `upload.sh` now retries adaptively and re-runs a sync that misses objects
  before publishing the index.
- Every log line now carries a timestamp, so a pasted log dates itself.

The operator's step-by-step sheet for this run, with the commands for each
machine, is the template for the next one; it lives with the project's files
rather than in either repo.

## The R2 prefix and the Worker route

Objects live under the **`terrain/` prefix** in the existing bucket. v1 is
stored unversioned, at `terrain/{x}/{y}.s16` plus `terrain/grid.json`; every
later version under its own prefix, `terrain/v2/{x}/{y}.s16` and so on
(SNOW-1505). The Worker serves them at:

| URL | Serves | Cache-Control |
|-----|--------|---------------|
| `https://tiles.snowdesk-data.info/terrain/v1/{x}/{y}.s16` | one Int16 tile | `max-age=31536000, immutable` |
| `https://tiles.snowdesk-data.info/terrain/v1/grid.json` | the definition above | `max-age=3600` |
| `https://tiles.snowdesk-data.info/terrain/v2/{x}/{y}.s16` and `…/v2/grid.json` | the Alps-wide build | as above |

**The version segment picks the bucket keys** (`versionedKey` in the
Worker's `tilesets.js`). The versions a set was on before SNOW-1505 (terrain
v1; terrain-class v1 and v2) map to the old unversioned keys; any other
version maps to its own prefix. So a new build sits beside the live one until
the app is pointed at it, a rollback is pointing it back, and nothing is
replaced in place. Until SNOW-1505 the Worker stripped the segment and every
version was the same object; that is the history the section
[below](#what-the-version-bump-did-not-buy-before-snow-1505) records.

### Outside coverage is 204, never 404 and never a height

Most of the grid's rectangle is legitimately ground no source covers. The
Worker answers **204 No Content** there — an ordinary, cacheable answer — and
`grid.json` states the rule in its own `absent_tile` field so it travels with
the data:

> 204 No Content means no source covers this tile. It is not an error and must
> never be read as level terrain.

**This is load-bearing.** SNOW-839 and SNOW-910 both turn on an absent answer
never rendering as gentle ground; a 404 read as "no slope here" is the failure
mode the distinction exists to prevent. A **negative tile index is 404** —
that is a caller's arithmetic bug, and 404 says so where 204 would look like
empty ground.

Verified live on 2026-09-13:

```
/terrain/v1/3200/2000.s16   200, 133128 bytes, immutable
/terrain/v1/3131/1963.s16   204   (inside the rectangle, outside coverage)
/terrain/v1/-1/2000.s16     404   (negative index)
```

## Licence and attribution

SNOW-908 made the licence a stop condition, checked **before anything was
downloaded**, and it passes.

swisstopo have published all federal geodata under their responsibility as
**Open Government Data since 1 March 2021**: it may be used, distributed and
made accessible, enriched and processed, and used commercially. geocat's
metadata record for swissALTI3D states the constraint as *"Opendata BY: Open
use. Must provide the source."* No authorisation is needed, so redistributing a
derived, resampled, requantised tileset is permitted.

The one obligation is attribution. swisstopo accept `Source: Federal Office of
Topography swisstopo` or `© swisstopo`; the short form is what
`terrain_grid.py` publishes, **on the source entry in `grid.json`**, so the
credit travels with the data rather than being remembered separately. Anything
surfacing a height or a slope derived from it has to show it.

This is **not** a Creative Commons dataset even though the obligation looks
like one — swisstopo state CC licences are incompatible with GeoIG/GeoIV and
deliberately do not use them. Do not label it CC-BY.

- [Terms of use for free geodata and geoservices (OGD)](https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices)
- [swissALTI3D](https://www.swisstopo.admin.ch/en/height-model-swissalti3d)

## Building it

Needs GDAL and Python 3.12+. Budget **~100 GB of disk and about 90 minutes**;
peak was 56 GB of intermediates in `work/terrain` alongside 3.5 GB of tiles.
It wants disk and cores, not planetiler's 16 GB of RAM.

On a throwaway VM that is one command, which installs GDAL, prompts for the R2
credentials and publishes when the build finishes:

```bash
./scripts/vm-build.sh terrain
```

Measured on 2026-09-13 on a Hetzner CX42 (8 vCPU): roughly 20 minutes to page
the catalogue, 20 to download at eight parallel curls, and the warp is the
longest single stage. Destroy the VM afterwards — the R2 credentials are in its
memory, and deleting the box is the cheapest rotation there is.

By hand, the same five stages, each skipped if its output is already there so
an interrupted run resumes (`FORCE_TERRAIN=1` redoes the GDAL stages):

```bash
./scripts/build-terrain.sh
op run --env-file=.env.1password -- ./scripts/upload.sh
./scripts/verify.sh
```

1. List the swissALTI3D squares over `TERRAIN_BBOX` (a `snowdesk-tiles` build variable) from swisstopo's STAC API,
   taking the **2 m** GeoTIFF, one item per square kilometre, newest survey per
   square. The 2026-09-13 run listed **80,485 items and dropped 36,835 as
   superseded, leaving 43,650 squares** surveyed between **2019 and 2025** —
   swisstopo re-survey on a six-year cycle, so newest-per-square makes the grid
   a deliberate patchwork of vintages rather than an accidental one.
2. Download them — ~44 GB, and the long pole by a distance.
3. `gdalwarp` to EPSG:3035 at 5 m with `-r average`. Averaging from the 2 m
   source is the whole reason for not taking a coarser one.
4. `gdal_translate` to a flat Int16 ENVI raster, quantised onto the stored
   scale in one exact linear step. The `-scale` endpoints come from
   `terrain_grid.py`, so the encoding cannot drift from what SNOW-917 decodes
   with.
5. Cut tiles. Pre-quantised and tile-aligned, so this is pure byte slicing.

`upload.sh` publishes only what is staged in `dist/` — `build-terrain.sh`
stages `dist/terrain/` and nothing else — so the box that ran the build can
publish the tileset without mirroring the unchanged basemap assets. `grid.json`
goes last, with the one-hour TTL.

### The bbox, and iterating cheaply

The full build covers `TERRAIN_BBOX="5.95 45.72 10.50 47.83"`. Override it to
build one region — a 66 km² box around Zermatt runs end to end in **22
seconds**, which makes it a cheap way to prove the whole pipeline before
committing to the full download:

```bash
TERRAIN_BBOX="7.70 45.98 7.80 46.05" ./scripts/build-terrain.sh
```

That box is the useful smoke test because the answers are checkable: Zermatt
village reads 1608.5 m against a published 1,608 m, the Gornergrat ridge
3124 m, the whole grid spans 1459.5–3391.5 m. One number landing on the village
pins the projection, the tile and cell addressing, the row order and the height
scale at once — each of which can individually return a plausible height for
every coordinate while being wrong.

`verify.sh` does the same thing against the live origin: it compares the
published `grid.json` against `python3 scripts/terrain_grid.py definition`,
reads heights at named places and asserts them against known ground (two lake
surfaces, then the range of the country from Basel to the Jungfraujoch), and
confirms the 204 and 404 behaviours above. A grid that is offset, flipped
north-south or built in the wrong projection still returns a plausible height
everywhere; comparing against known ground is the only thing that catches it.

`TERRAIN=0 ./scripts/verify.sh` skips the section. That is for shipping a
basemap-only change before the terrain build has ever run — not a way past a
failure.

## Re-running it when a parameter changes

There is **no schedule and nothing to keep alive**. The only two things that
would ever trigger a re-run are swisstopo's six-yearly re-survey and a change
to our own parameters, and both are years apart. That is why the build is a
committed script rather than a sequence someone performed once: a re-run should
be a diff, not an archaeology exercise.

**Bump `TERRAIN_VERSION` for any change to the grid definition, not just to the
heights.** Tiles are cached immutable for a year *by URL*, so a client holding
tiles cut on one geometry and decoding them under another gets nonsense — no
error, just wrong heights. The two halves go together:

- Rebuilding **without** bumping leaves year-long caches serving the old bytes.
- Bumping **without** rebuilding hands out fresh URLs for the same objects,
  because the Worker strips the segment.

So the sequence for a geometry change is: edit `terrain_grid.py`, bump
`TERRAIN_VERSION` in `scripts/config.sh`, rebuild, upload, `verify.sh`. The
Worker needs no deploy — it never reads the segment.

Re-surveyed heights with the geometry unchanged need no bump in principle, but
the year-long TTL means clients keep the old tiles until they fall out of
cache. Bump it anyway if the correction matters.

### What the version bump did not buy, before SNOW-1505

*Historical: this described the Worker before it keyed objects by version.
Option 1 below is what SNOW-1505 did, so it no longer applies to v2 and later.
It still describes v1's own objects, which are never rebuilt in place now.*

The bump gives the **new** geometry a clean URL space. It does **not** stop the
**old** one from serving the new bytes, and that asymmetry is the part to hold
on to.

Because the segment is stripped, `/terrain/v1/{x}/{y}.s16` and
`/terrain/v2/{x}/{y}.s16` are the same object. After a geometry-changing
rebuild, a v1 request served from a warm edge or client cache returns the old
bytes, and a v1 request that misses returns the **new** bytes — decoded by a
consumer still holding the v1 numbers. Within one route calculation a consumer
can get a mix of both, which is the silently-wrong-height failure this whole
design is arranged to prevent.

What bounds it is `grid.json`, not the version. It is unversioned too, so it
always answers with the current definition — including the current `version`
and `tile_url_template` — under a **one-hour TTL**. A consumer that re-reads it
moves to the new URL space within the hour. So the exposure is: one hour from
publish, for a consumer that reads tiles without re-reading `grid.json` first.

Two ways to close it properly, neither yet done, both in `snowdesk-tiles`:

1. **Key the objects by version** — store `terrain/{version}/{x}/{y}.s16` so an
   old URL keeps resolving to the geometry it was cut for. Costs one extra copy
   during the transition, about another five cents a month at the current size.
2. **Gate the segment in the Worker** — serve only the current version and
   answer anything older with an error rather than a height. Needs the Worker
   to know the current version, so it becomes a deploy.

Until one of them lands, the operational rule is: **re-read `grid.json` before
sampling after any publish**, and treat the hour after a geometry change as a
window in which sampled heights are not trustworthy. Tracked as SNOW-954.

## Coverage, and the accepted limitation

**v1: Switzerland only. v2: the Alps, where a national model exists** (see
[above](#terrainv2-the-alps-wide-build-snow-1505)). The grid is Alps-wide from
day one with only the Swiss part populated in v1 — adding a source later (SNOW-693, Copernicus GLO-30) is
"resample a coarser source onto the existing grid"; the grid itself never
moves. A source is a registry entry in `terrain_grid.py` carrying coverage,
quality tier, native resolution, licence and attribution, and **native
resolution is recorded separately from cell spacing** because they are not the
same claim: a 30 m source on a 5 m grid is upsampling, which is honest only so
long as nothing downstream reads 5 m cells as 5 m of information.

The accepted limitation, stated plainly: **outside Switzerland there is no
terrain at all**. Until SNOW-1073 the display overlay (swisstopo's slope
raster) reached into France and Austria while this grid did not, so a user in
the Vanoise saw slope shading under an uncoloured route line. The slope layer
is painted from class tiles built off this grid now, so the two agree — and
both stop at the Swiss border. That is not a correctness bug so long as
unknown never renders as gentle ground — which is what the 204 rule and the
no-data hatch guarantee — and it is the strongest argument for GLO-30 as
source number two.

## Cost

Storage is the only ongoing cost, and it is the reason the grid can be this
fine. **v1 is ~3.5 GB in R2, about five cents a month. v2 adds 16 GB and
`terrain-class/v3` 9.1 GB, about 40 cents a month together at R2's
$0.015/GB.** Egress is free, the writes are one-off, and there is no dyno and
no schedule. The VM for a full Alps run is a Hetzner CPX62 at about €0.21 an
hour: about €3 for a clean run, more if it sits idle between stages.

## What this repo owns

**SNOW-917** — the sampling side, under `apps/locations/services/`:

- `terrain_grid.py` — fetches `grid.json` from
  `settings.TERRAIN_TILE_BASE_URL` (default
  `https://tiles.snowdesk-data.info/terrain/v1` until SNOW-1459 moves it to
  `…/terrain/v2`; a BASE, not an XYZ template) and caches it for `GRID_CACHE_SECONDS` (3,600 s, matching the
  origin's `max-age`). There is no committed fallback copy. A tile's URL is
  composed from the definition's own `tile_url_template` (`tile_url`),
  never from the setting, so a version bump at the origin moves every
  consumer within the hour.
- `terrain_sources.py` — the source registry read from `grid.json`'s
  `sources[]`, with the bbox-superset coverage test and the tier rule
  (`select_source`).
- `terrain.py` — `sample_height` / `sample_slope`. A `204` is memoised as
  "no ground here" for the life of the process; a transport failure is
  not, and answers `UNAVAILABLE`
  ([terrain-unknown-is-a-reason-not-a-null](../decisions/terrain-unknown-is-a-reason-not-a-null.md)).

The one rule it carries in from here: it reads `grid.json` rather than
hardcoding the geometry. A grid rebuilt with different numbers and a sampler
still applying the old ones does not fail loudly; it returns plausible,
silently wrong heights. `verify.sh` (in `snowdesk-tiles`) compares the
published definition against the source on every run for the same reason.
