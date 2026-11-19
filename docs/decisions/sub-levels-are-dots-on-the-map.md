---
name: sub-levels-are-dots-on-the-map
description: SLF sub-levels (3-, 3=, 3+) as dots in the next level's colour (regions-subgrade, dot_core.js); label suffix; /api/rating-subdivisions/
status: current
last-reviewed: 2026-11-19
---

# Sub-levels are dots on the map

**Decision (SNOW-1529, Hugo, 18 Nov 2026).** SLF refines a level with a
suffix: "3-" leans towards 2, "3+" towards 4, "3=" sits in the middle. The
danger map shows it in two ways.

- **Dots.** A region rated "-" or "+" is dotted in the *neighbouring*
  level's colour, on top of its own flat colour: a "3-" in level 2's yellow,
  a "3+" in level 4's red. "=" and a blank suffix draw no dots. The colours
  are the raw `RATING_COLOURS` in `map.js`.
- **The label.** From z10 the level label leads with the suffix exactly as
  stored: "3+ · Martigny", "3= · Martigny", and "3 · Martigny" when the
  provider gave none.

"3" and "3=" are different statements. "=" is SLF saying the level sits in
the middle; a blank suffix means the provider gave no sub-level at all
(ALBINA and Météo-France never do). Nothing turns one into the other.

**Why dots.** The downloaded-areas overlay is already a 45° hatch
(`hatch_core.js`, SNOW-656), and a striped sub-level would read as the same
mark. Dots and stripes stay distinct where they overlap, so the hatch is
unchanged.

**How it is built.**

- **The feed.** `/api/rating-subdivisions/` (`rating_subdivisions` in
  `apps/map/api.py`) sends `{date: {region_id: suffix}}` from
  `RegionDayRating.max_subdivision`, with a blank suffix left out. It takes
  the same `?d=` and `?country=` filters, cache lifetimes and freshness
  headers as `/api/ratings/`, through the shared `_parse_ratings_params`.
  It is its own feed so that `/api/ratings/`'s one-int-per-region shape,
  read by the scrubber, calendar, ribbon, day nav and offline cache, stays
  as it is.
- **The client.** `map_shared.js` holds the painted day's sub-levels
  (`SUBGRADE_FRAME`). `paintSubgrades` runs wherever a day's ratings are
  painted: from `repaintRegionsForDate` (scrubber, timelapse, day nav, a
  basemap swap) with the season feed (`getSeasonSubdivisions`), and from the
  cold boot with its own single-day fetch, behind the same
  displayed-date guard as the boot ratings. A failed fetch leaves the map
  with flat colours, as before.
- **The layer.** `regions-subgrade` is a fill layer directly above
  `regions-fill`, with `fill-pattern: ['get', 'pattern']`. `fill-pattern`
  cannot read feature-state, so the dotted regions are copied into their
  own source, `region-subgrades`, which `refreshRegionLabels` rebuilds with
  the labels (`subgradeFeatures` in `choropleth_core.js`). The five dot
  images (`subgrade-1` to `subgrade-5`, `dot_core.js`) are registered on
  every install, before the layer, because `setStyle` drops them.
- **Opacity.** The dots are opaque on a transparent ground, and the layer's
  `fill-opacity` is the fill's own `regionFillOpacity` expression at a
  share of the step: `subgradeOpacity(step)` in `map.js`, set wherever
  `regions-fill`'s opacity is set (the Bulletin opacity step, the 2D/3D
  switch and the exploded demo's save and restore). In 2D the dots fade by
  zoom with the fill; in 3D they follow its wash, which has no zoom fade.
- **Strength and size are settings** (Hugo, 19 Nov 2026). The first cut
  painted the dots at the fill's full strength. On staging, at the 0.75 and
  1 steps, the fill turned solid and so did the dots, and a 3+ in level 4's
  full red read as a 4. Tried on an interactive tester
  (https://claude.ai/artifact/XadeQ3hCtBjXALjW3NW9yN), Hugo chose a quarter
  of the fill's strength and a 1.25px radius, adjustable without a deploy:
  `MAP_SUBLEVEL_DOT_FRACTION` (default 0.25, above 0 to 1) and
  `MAP_SUBLEVEL_DOT_RADIUS` (CSS px, default 1.25, 0.5 to 2; above 2 a dot
  runs into its neighbour on the 8px lattice). Both are validated at import
  in `config/settings/base.py`, rendered onto `#map` as
  `data-sublevel-dot-*` and read by `pwaDotCore.readSettings`.
- **Offline.** The feed is cached beside the ratings: `STATIC_PATHS` and the
  shell's boot feeds in `sw.js`, the fifth of `COUNTRY_FEED_PATHS`
  (`map_layer_sync_status.js`), and a download's dated and season feeds
  (`areaContentURLs`' `subdivisionsUrls`, `assembleBasemapDownloadFeedURLs`,
  and the offline page's Update in `offline_audit.js`).
- **The key.** Under the danger scale, "3-", "3=" and "3+" with dotted
  swatches (`_map_legend_key.html`, `danger_sublevels`), shown on the first
  page while a dotted region is in view (`danger-sublevels` in
  `map_legend_core.js`).
