---
name: terrain-filter-is-class-tiles-filtered-on-device
description: Terrain filter — class tiles painted on device via terrainfilter://, match and slope modes; TERRAIN_CLASS_TILE_URL
status: current
last-reviewed: 2026-11-22
---

# The terrain filter is class tiles, filtered on the device

**Decision.** The map's terrain filter (aspect × slope × elevation) is
drawn from **terrain-class tiles** whose pixels are facts, not colours, and
the colour is made in the browser:

- Tiles: `TERRAIN_CLASS_TILE_URL`, published by the snowdesk-tiles repo
  (SNOW-987) at `tiles.snowdesk-data.info/terrain-class/v1/{z}/{x}/{y}.png`,
  z12–14, with `terrain-class/v1/tiles.json` carrying the encoding, zoom
  range, bounds and the "© swisstopo" attribution.
- **Pixel contract.** Opaque 256 px PNG, alpha always 255.
  R,G = height in whole metres, uint16 big-endian. B = `octant << 5 | band`
  — octant N=0, NE=1 … NW=7 with N covering 337.5–22.5° (the split
  `track/geo.py`'s `octant_for` uses), band = `floor(slope / 5)` in
  0..17. **B = 254** is level ground (no aspect; R,G still the height).
  **B = 255** is no data (R = G = 0). A tile with no data, or a zoom
  outside 12–14, answers **HTTP 204**.
- `static/js/map.js` registers a `terrainfilter://` MapLibre protocol. Its
  handler fetches the class tile, decodes it once with
  `createImageBitmap(…, {premultiplyAlpha: 'none', colorSpaceConversion: 'none'})`
  and `getImageData`, keeps it in a 64-tile LRU, paints it for the current
  filter with `terrain_filter_core.paintTile`, and returns an `ImageBitmap`.
- The source's tile URL carries a hash of the filter (`?v=…`). A filter
  change calls `setTiles` with the new hash (debounced 150 ms), so MapLibre
  asks for every tile again and each answer comes from the LRU.
- The classifier returns a **palette index**, not a boolean, and receives
  the tile and pixel coordinates: 0 transparent (no match; level ground),
  1 the match tint, 2 the no-data hatch drawn from pixel coordinates.
- **Two modes** (SNOW-1073). The filter's `mode` picks the classifier and
  the palette together (`createClassifier` / `paletteFor`): `'match'` is
  the three entries above; `'slope'` is `SLOPE_PALETTE` — transparent, the
  same hatch, then the five slope classes — so each matching pixel is
  painted by its 5° band. That mode is the map's slope layer, which
  replaced swisstopo's raster:
  [slope-layer-is-painted-from-our-class-tiles.md](slope-layer-is-painted-from-our-class-tiles.md).
  The mode is in the filter hash (a trailing `-s`), so switching mode
  repaints.

**Why.**

- A filter has 8 aspects × 5 lower × 5 upper slope bounds × an open
  elevation band. Server-rendered tiles per filter would be a combinatorial
  cache and a request per change; a fact tile is one fetch per place, and
  any filter is a repaint with no network — which also works offline for
  ground already viewed.
- The server never learns what anyone filters for.
- The palette-index seam is for SNOW-979, which needs a four-state palette
  and per-region clipping; a boolean predicate would have to be replaced to
  get there. SNOW-1073's slope palette was the first second palette to use
  it; SNOW-979 then used it as planned, through its own `bulletinterrain://`
  protocol over the same tiles and LRU
  ([the-bulletin-terrain-layer-paints-what-it-cannot-decide.md](the-bulletin-terrain-layer-paints-what-it-cannot-decide.md)).
- Hatching no-data rather than leaving it blank keeps the rule the slope
  layer learned the hard way: blank must never be readable as "does not
  match" where it means "not surveyed".

**Consequences.**

- `colorSpaceConversion: 'none'` is load-bearing: a browser that
  colour-managed the PNG would move every height and octant. Safari's
  fidelity here is the main risk to watch; the tiles are opaque, so
  premultiplication is moot.
- In MapLibre 4.7.1 a protocol handler that resolves with a falsy `data`
  leaves the tile pending forever, so "nothing here" is a transparent (or
  hatched) bitmap, never an empty answer.
- **A failed tile fetch draws nothing, not the hatch.** A network error or
  a non-OK status other than 204 says nothing about the ground, so the
  handler paints the tile transparent and does not cache it; the next pass
  over that tile retries. The hatch is reserved for a real 204 inside the
  coverage outline (`tileInCoverage`) and for B = 255 pixels — the only two
  cases where the survey itself says "no data".
- **Known limit: canvas readback noise.** The decode reads pixels back with
  `getImageData`. Browsers and extensions that perturb canvas readback to
  defeat fingerprinting — Firefox with `privacy.resistFingerprinting`, and
  some privacy extensions — add noise to those bytes, which corrupts the
  decoded heights and octants: the filter then tints the wrong ground with
  no error anywhere. There is no reliable way to detect it from the page;
  it is accepted, and noted here so a "wrong slopes highlighted" report
  from such a browser is recognised.
- `setTiles` reloads the source, so a filter change can flash the layer
  briefly while tiles repaint.
- **The coverage is an outline (SNOW-1459).** `terrain-class/v3` reaches
  the Alps, so `coversPoint` and `tileInCoverage` in
  `terrain_filter_core.js` test `static/js/terrain_coverage.js`'s polygon,
  generated by `bin/build-terrain-coverage` from snowdesk-tiles' supported
  area. A 204 inside it is hatched (ground only the 30 m global model
  covers, which the build leaves out), outside it transparent.
  `COVERAGE_BOUNDS` is the outline's bbox, for MapLibre's source `bounds`
  and as a prefilter; a download prices and pins only the class tiles
  inside the outline. A rebuild over a different area has to regenerate
  the outline. Until SNOW-1459 the coverage was swissALTI3D's box,
  `[5.9503666, 45.7213375, 10.4998461, 47.8216742]`, which stays as
  `SWISS_BOUNDS` for 3D's gate and the elevation pins.
- `TERRAIN_CLASS_TILE_URL` defaults to empty — the feature is off until an
  operator sets it, and the CSP origin is derived only when it is set
  (`optional_basemap_origin`).
- `static/js/map.js` seeds the class tiles' origin into the service worker's
  basemap origins. No basemap entry supplies
  `tiles.snowdesk-data.info`, so without the seed the worker treats the
  tiles as network-only. With it, viewed tiles are cached like basemap tiles
  and repaint after an offline reload. This is passive caching; an
  offline download pins them: with the "Terrain data" opt-in from SNOW-1072,
  and in every download since 4 Nov 2026.
- Local development uses the DEBUG-only synthetic tiles in
  `apps/map/dev_terrain_class.py`
  (`TERRAIN_CLASS_TILE_URL=http://localhost:3000/dev/terrain-class/v1/{z}/{x}/{y}.png`),
  which follow the same contract.
