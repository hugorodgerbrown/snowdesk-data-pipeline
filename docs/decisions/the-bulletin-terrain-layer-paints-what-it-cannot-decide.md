---
name: the-bulletin-terrain-layer-paints-what-it-cannot-decide
description: Problem terrain states, purple over the danger colour; Highlight problem terrain needs the bulletin; /api/problem-terrain/
status: current
last-reviewed: 2026-12-28
---

# The problem-terrain layer paints what it cannot decide

> **Superseded in part, 21 Dec 2026 (SNOW-1720).** A Swiss region whose
> bulletin has a core zone and whose danger is under level 4 is painted by the
> SLABS model
> ([swiss-problem-terrain-is-the-slabs-model.md](swiss-problem-terrain-is-the-slabs-model.md)).
> The four states below still paint every other region, and the layer's switch,
> zoom, opacity and clipping are as described here.

> **Amended, 28 Dec 2026 (SNOW-1769, Hugo).** Problem terrain and the danger
> colour are drawn together. Where a dated bullet below says otherwise, this
> note and the table win:
>
> - **It is an overlay on the bulletin, not an alternative to it.** The
>   region keeps its danger colour, lighter closer in
>   ([the-region-colour-gives-way-by-zoom.md](the-region-colour-gives-way-by-zoom.md)),
>   and the slopes are drawn over it. The fill drop-out, and the failed-tile
>   path that undid it, are gone.
> - **Two purples, on no danger scale.** A slope in an EAWS colour over a
>   region in another reads as a second rating. Described ground, at any
>   level, is the dark purple the SLABS model's "high" has, because the region
>   under it already says the level.
> - **One strength** (`RASTER_OPACITY`, 0.5; 0.75 for its first hour on
>   staging, when a slope hid the names and relief under it). It does not follow the Bulletin
>   opacity step: at half strength the dark purple reads as the light one. A
>   strength control for the slopes was considered and turned down for the
>   same reason.
> - **The basemap's names are drawn over it** (Hugo, 28 Dec 2026: "this is not
>   usable"). The region colour and the slopes go under the basemap's
>   names, its longest run of symbol layers (`belowBasemapLabels()` in
>   `map.js`; the first or last text layer is wrong for IGN or swisstopo), so peaks, huts, heights
>   and piste names read over both. The two move together: with the slopes
>   alone under the names, the region colour tinted the purple brown. A basemap
>   whose names are part of its picture has only the lighter strength.
> - **The switches are linked.** The row is "Highlight problem terrain". With
>   the bulletin off the layer is not drawn, and both switches are disabled
>   and say "Needs the bulletin". The stored choice is not written, so the
>   bulletin coming back on restores it.

**Decision.** The layers menu has a "Highlight problem terrain" row under
Avalanche bulletin (one line since SNOW-1410: its "From zoom 12,
Switzerland" second line repeated the page's context), and the region sheet
a switch of the same name below the bulletin that writes the same state. The
name is Hugo's from the 23 Oct 2026 split, "Sync with map terrain" from
SNOW-1377 and back since SNOW-1769; until the split it was the terrain
filter's third colour, "By bulletin" (SNOW-1194). It is on by default, for
every reader wherever the terrain tiles are, and without the `map_modes` flag
gives way to Steep terrain while that is on.
Switched on, every region's ground of 30° and over is painted on the device
from the terrain filter's class tiles, by rules read from that region's
bulletin for the day (`apps/ingest/normalise/problem_terrain.py`, the
service's since SNOW-1270 →
`/api/problem-terrain/` → `static/js/bulletin_terrain_core.js`), in four
states:

| State | When | Painted |
|---|---|---|
| described | a problem's aspects and heights take the pixel in | the high purple, `--color-slabs-high`, whatever the level |
| undecided | only a problem the pixel test cannot place takes it in (a treeline band; a prose-only trait) | flat grey, `--color-bulletin-terrain-undecided` |
| undescribed | steep, and no problem describes it | nothing (a warm-grey `\` hatch until 14 Nov 2026, below) |
| no data | the tiles have nothing | the terrain filter's slate `/` hatch |

Ground under 30°, level ground and everything outside a painted region is
left transparent. Morning and afternoon issues are flattened and the worse
drawn — the peak rule of `docs/compressed-views-rating-rule.md`. An empty
aspect list matches every aspect. The layer draws from z11, where Steep
terrain starts on the same tiles; below it the choropleth shows alone (z12
until 15 Nov 2026, below).

**Why.**

- A bulletin's aspects and heights mark its core zone, not a boundary.
  SNOW-979's spike over CH-4115 found 72% of the region's steep ground
  outside the day's one problem. Shading only described ground would tell
  a reader that most of the steep ground is fine, so undescribed steep
  ground has a state of its own and blank never means "safe".
- **Undescribed ground is left clear (Hugo, 14 Nov 2026).** The hatch
  covered most of the steep ground on any day and was "very distracting".
  It paints nothing now. The state stays in the classifier, so a pixel's
  reason is still known, and the help topic's first warning says clear
  steep ground is not safe. This reverses the bullet above for the paint,
  not for the warning.
- **The Bulletin opacity step set its strength (Hugo, 14 Nov 2026, until
  SNOW-1769).** The
  described colours were a fixed two-thirds in the tile and ignored the
  step. They are opaque in the tile now (`FILL_ALPHA` 255) and the layer's
  `raster-opacity` is the effective step (`rasterOpacity`), written by
  `applyBulletinsVisibility` with the region fill's, so a problem's slope
  reads as strong as the region beside it and the 0 step takes it off.
- No treeline height exists anywhere in the codebase, and prose-only
  aspects are not structured data; painting either as a match or a miss
  would claim a precision the bulletin does not have
  (`terrain-unknown-is-a-reason-not-a-null.md` is the precedent).
- **Every region at once (SNOW-1194).** SNOW-979 painted the selected
  region alone, from rules its sheet carried as a `json_script`, and the
  layer followed the sheet. Clicking from region to region repainted one
  at a time, and Hugo found it choppy (22 Oct). So the map now fetches one
  payload per day, `/api/problem-terrain/?d=`, with the rules grouped by
  bulletin (one Swiss bulletin covers many micro-regions, so a day is a few
  dozen rule lists, not 149) and each region pointing at its bulletin.
  Each region's issue is picked by `select_default_issue`, the rule its
  page and sheet use, so the map and the text under the switch cannot
  describe different issues.
- **Its own row, not a filter colour (23 Oct).** SNOW-1194 made it a mode
  of the terrain filter, because it is the filter's machinery with its
  settings taken from the bulletins: the same class tiles, the same LRU,
  the same `paintTile`. Hugo found it hidden there (Layers → Basemap →
  Terrain filter → adjust → By bulletin) and not a filter at all: it is the
  bulletin drawn another way, and from z11 it replaces the region colour.
  So it is a row next to the bulletins it comes from (under Avalanche
  bulletins since SNOW-1266),
  with its own state, `overlayState.problem_terrain`
  (`snowdesk.map.overlay.problem_terrain`), and the filter is back to "One
  tint" and "By slope". It still shares the filter's tiles and LRU. (The
  two could both be drawn until SNOW-1377, below.) A device that left the
  filter on in "By bulletin" comes back with this on and the filter off
  (map.js, once, at boot) — kept by SNOW-1377.
- **One state, two switches.** The menu row and the region sheet's switch
  write `window.pwaBulletinTerrain`, and each reads it back from
  `snowdesk:problem-terrain-changed`. Separate stored states would drift.
  SNOW-1297 had put a third at the top of the Steep terrain sheet;
  SNOW-1377 took it out.
- **Behind a flag while the controls were redesigned (SNOW-1374, Hugo,
  2 Nov 2026).** The switches, the legend's key and the `/help/` topic
  rendered only for a reader the `problem_terrain` waffle flag was on for
  (superusers by default). Superseded the same day by the bullet below.
- **On by default, and Steep terrain takes precedence (SNOW-1377, Hugo,
  2026-11-02).** The flag came off: every reader gets the controls
  wherever the terrain tiles are configured (`data-problem-terrain-enabled`
  follows `terrain_filter_eligible`). The layer stays something a reader
  can turn off, but `overlayState.problem_terrain` reads its stored value
  with a default of `true`, so a device that never touched it gets it on
  and one that switched it off keeps it off. Renamed "Sync with map
  terrain", it lives under Avalanche bulletins and in the region sheet,
  and left the Steep terrain sheet: Steep terrain is the reader's own
  tool. While it is on, its colours replace the bulletin's slopes —
  `bulletinTerrainShown()` is `problem_terrain && !terrain_filter`, and
  `setTerrainFilterEnabled` calls `syncBulletinTerrain()`, so the raster
  hides and no region's `terrain` feature state is set (the edge band
  shows) without the stored switch being rewritten. Turning the filter off
  brings the slopes back; switching "Sync with map terrain" on turns the
  filter off. The switches read what is drawn, so they read off while the
  filter is on. This replaces SNOW-1370's "last tap wins".
- **Held to its zoom by the layer, not only the source.** The tiles are
  256 px, so MapLibre asks for z12 tiles from about map zoom 10.5 and the
  source's `minzoom` alone let the layer draw there, over a choropleth that
  had not yet dropped out (Hugo, 23 Oct: both showed at z11). The layer
  carries its own `minzoom`, and the fill drop-out uses the same number.
- **From z11, with Steep terrain (Hugo, 15 Nov 2026).** The layer was held
  to z12, a zoom after Steep terrain (z11, `TERRAIN_CORE.DRAW_MIN_ZOOM`).
  The two read the same tiles, and the map's modes keep them apart, so
  there was no reason for two zooms. The layer, the fill drop-out, the
  "zoom in" jump, the zoom-scale gate, the slopes notice
  (`map_slopes_notice_core.js`) and the copy all moved to z11 together.
- **The region sheet's key is folded away.** The strip under the switch is
  a `<details>` that renders closed on every bulletin (Hugo, 23 Oct: a
  reader needs the key once). Its summary asks "What is problem terrain?". The switch's own second
  line is "From zoom 11, Switzerland" (z12 until 15 Nov 2026), always shown (SNOW-1377; it was a
  zoom hint shown only while the map was too far out). Inside are one key
  row per line, the steep hatch named "Additional steep terrain (>30°)",
  and one sentence on what the highlight claims. The map legend's
  "Problem terrain" section is unchanged, because the reader opens it on
  purpose.
- Clipping is a pure even-odd scanline fill in Web Mercator
  (`regionMask`), not a canvas `Path2D`, so it is tested in jsdom. A tile
  can straddle several regions with different bulletins, so
  `regionIndex` stacks their masks into one grid of region slots and
  `indexClassifier` sends each pixel to its own region's rules. A tile no
  region touches (box test first, `ringsBBox` / `tileBBox`) is never
  fetched. Masks depend only on geometry, so they are cached across days.

**Consequences.**

- The layer sits ABOVE the choropleth, its sub-level dots and its edge band,
  so no slope is tinted by them, and under the region outlines. The terrain
  filter sits under the choropleth.
- Switching on from a region's sheet below z11 takes the camera to the
  region's middle at z11, where the layer starts.
- A failed tile or feed paints nothing, and the region colour is still
  there.
- **Offline** the feed is not precached: the browser's HTTP cache holds a
  day already viewed, and nothing else. Adding it to the service worker is
  a follow-up.
- Switzerland only (`TERRAIN_COUNTRIES`: the rules read are the SLF's);
  outside it, and while `TERRAIN_CLASS_TILE_URL` is unset, the sheet draws
  no switch. The class tiles reach the Alps since SNOW-1459, so widening
  this layer needs only ALBINA's and Météo-France's rules, a ticket of its
  own.
- The feed also carries `core_zones` (SNOW-1719): each SLF bulletin's danger
  level and one core zone, which the SLABS paint reads (SNOW-1720).
- It models no runout and is not a hazard map; the help topic
  (`#help-topic-bulletin-terrain`) says so.
- The whole map and a layers-menu control synced to the sheet's switch,
  the follow-up SNOW-979 left, is what SNOW-1194 built: the layers menu's
  terrain filter row is that control.
