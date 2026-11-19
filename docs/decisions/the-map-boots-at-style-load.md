---
name: the-map-boots-at-style-load
description: Map boot timing: map.js installs the choropleth at the first style.load (onFirstStyleLoad), not load, beside the basemap
status: current
last-reviewed: 2026-11-19
---

# The map boots at `style.load`

**Decision.** 19 November 2026. `static/js/map.js` runs its boot handler, the
one that fetches the regions GeoJSON, the day's ratings and the resorts index
and installs the choropleth, at the first `style.load`, through
`onFirstStyleLoad`. It used to run at MapLibre's `load`.

**Why.** `load` fires only once every source in view has loaded its tiles and
the first complete frame has drawn. On the winter map that is swisstopo's
vector tiles, the OpenStreetMap ground past the border and the contour lines
traced on the device beyond it (SNOW-1533). The regions source went on only
after all of that, so the danger colours were always the last thing on the
map, and popped in a beat after the basemap had finished. Hugo reported it as
"a big lag after the map loads" on 19 November 2026.

`style.load` fires when the style document is parsed and its layers exist,
which is all `addSource` and `addLayer` need. The regions and ratings feeds
are preloaded from `map.html`'s head, so they have usually landed by then, and
the choropleth tiles alongside the basemap. With a stub basemap whose tiles
take 0.8 s each, the colours went from about 1.0 s after `style.load` to about
0.2 s; with 2 s tiles, from about 2.2 s to 0.2 s.

**Why it is safe.** Nothing in the boot needs the basemap's tiles. An ESRI
basemap has always booted on an empty placeholder style, whose `load` fires
at once, before its real style arrives, so the boot has long run with no
basemap drawn. What changes is that `isStyleLoaded()` and `loaded()` are
still false while the boot runs. The code that gates on them during boot
(`refreshDownloadedOverlay`) already retries on `idle`.

**Consequences.**

- `load` stays bound as a second trigger; whichever event comes first starts
  the boot, once. A later `style.load` is a basemap swap, which the
  `styledata` re-install handler inside the boot answers, as before.
- A Vitest stub that fires `style.load` by hand now starts the boot. The boot
  treats a regions body with no `features` array as no geometry and returns.
- `tests/js/test_map_boot_on_style_load.js` holds the order.
