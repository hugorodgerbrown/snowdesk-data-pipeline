---
name: the-region-colour-gives-way-by-zoom
description: Region fill lightens z8–z11 and stays (FILL_FADE); edge band from z8, level label from z10; problem terrain over it; no region chip
status: current
last-reviewed: 2026-12-28
---

# The region colour gives way by zoom

**Decision (SNOW-1769, Hugo, 28 Dec 2026).** The danger colour stays on the
map at every zoom, and lightens as the reader closes in. The fill has the
Bulletin opacity step's full strength up to z8, 84% of it at z9, 64% at z10
and 44% from z11 (`FILL_FADE`), so 0.5 becomes 0.22 at the default step. Each
region also has:

- **an edge band** from z8: `regions-edge`, a line in the region's danger
  colour just *inside* its own edge, so two neighbouring levels show as two
  bands side by side rather than one mixed line. It widens from 1.5 px to 4 px
  at z11 (`EDGE_WIDTH`), offset by half its width (`EDGE_OFFSET`);
- **a level label** from z10: `regions-level-label`, "3 · Martigny-Verbier",
  drawn from its own point source (`region-labels`), placed at each region's
  centroid Location. The name label (`regions-label`) stops there.

The step scales the fill and the band, and turns all three off at 0
([`bulletin-fill-is-a-user-choice.md`](bulletin-fill-is-a-user-choice.md)).
The fill and the band go under the basemap's own names at every zoom, so a
place name is never tinted (`belowBasemapLabels()` in `map.js`).
Problem terrain is drawn over the fill and the band, in purples that are on no danger
scale, so nothing drops out for it
([the-bulletin-terrain-layer-paints-what-it-cannot-decide.md](the-bulletin-terrain-layer-paints-what-it-cannot-decide.md)).

**Why.**

- The danger level is what the reader came for, and problem terrain only
  means something beside it. From SNOW-1375 to SNOW-1769 the two excluded
  each other: past z10 the colour was a trace, and it went altogether where
  slopes were painted, so a reader close in saw one or the other.
- At z10 one region fills most of a phone screen. A 50% fill over it hides
  the contours, labels and relief the reader zoomed in to read. At 22% the
  relief reads through and the level is still there to see.
- The band carries the colour where the wash is weakest, and marks where one
  region's level stops.

**What it replaced (SNOW-1375, Hugo, 2 Nov 2026).** The fill faded from z8.5
to a trace of at most 8% at z10, the band ran from z10 at 8 px, and a region
whose slopes problem terrain painted (feature-state `terrain`) drew no fill,
band or label.

**How it is built.**

- `regionFillOpacityExpr` (`static/js/choropleth_core.js`) puts the zoom
  `interpolate` outermost, as MapLibre requires for `['zoom']`, with a
  per-feature `case` at each stop.
- For polygon features MapLibre's `line-offset` is an inset when positive
  (the style spec), so `EDGE_OFFSET` is positive. That reading
  depends on the rings sharing one winding, and the stored EAWS rings are
  mixed (746 outer rings clockwise, 50 counter-clockwise across the four
  fixtures), so `/api/regions.geojson` serves every geometry through
  `rfc7946_rewind` (`apps/regions/services/geometry.py`): RFC 7946 rings,
  counter-clockwise in lon/lat, which become the clockwise exterior rings
  of the vector-tile convention once tile y runs downward. The first build
  used `-4`, which put each band on its neighbour's ground (Codex on #1411).
- `text-field` cannot read feature-state, where the rating lives. Every
  rating paint is recorded in `REGION_RATINGS` (`map_shared.js`), and
  `refreshRegionLabels` (`map.js`) rebuilds the label source once per
  frame. The label point is `properties.label` on each region, its centroid Location.
- Both new layers are bulletin data: they take the provider filter and the
  unsupported-region rule (`BULLETIN_DATA_LAYER_IDS`,
  `UNSUPPORTED_REGION_LAYER_IDS`).

**The region chip (SNOW-1376), removed by SNOW-1422 (Hugo, 5 Nov 2026).**
The chip is gone, in both map modes: its files (`map_region_chip.js`,
`map_region_chip_core.js`), its markup and strings in `_map_embed.html`,
its CSS and the `frame: false` path of `snowdesk:region-open` that only it
used. A region past z10 is reached by zooming out in Conditions or by
search. What it was:

From z10 a chip in the bottom-left stack,
just above the date row (`#map-region-chip`, `map_region_chip.js` with its
rules in `map_region_chip_core.js`), names the region at the map's centre
and its level, so the level stays on screen when one region fills it. Its
second line, from z12, says what the slopes show: "slopes" where they are
painted, the reader's own Steep terrain filter when that is on, or "Slopes
are drawn in Switzerland only" outside the tiles. It hides with no region
or no rating, and while the route rail is open. A tap opens the region's
sheet through `snowdesk:region-open` with `frame: false`, so the camera
stays where the reader put it.

**Consequences.**

- A region with no centroid Location has no level label; its band still
  draws. `link_region_centroid_locations --commit` gives one to every region.
- The level is text, not a coloured badge, for now. A badge needs an icon
  image per level and is a follow-up.

## In the 3D view (SNOW-1452, 6 Nov 2026)

The relief is the thing to read in 3D, so the fill gives way at every zoom,
not only past z10. In 3D `regions-fill` is a light wash, the Bulletin
opacity step × `FILL_WASH_RATIO_3D` (0.3; 0.15 at the default step), with no
fade by zoom, so the swisstopo rock hachures read through it. The edge band
is the outline the wash leans on: the step × `EDGE_OPACITY_RATIO_3D` (1.6,
capped at 0.9; 0.8 at the default), from z9 (`EDGE_MIN_ZOOM_3D`), where 3D
starts. The off step still turns both off. The expressions are `regionFillOpacityExpr(…, {threeD})`,
`regionEdgeOpacityExpr(…, {threeD})` and `regionEdgeMinZoom` in
`choropleth_core.js`; `map.js` applies them in `applyBulletinsVisibility`
and on install, reading the live view, and repaints on
`snowdesk:map-view-changed`.
