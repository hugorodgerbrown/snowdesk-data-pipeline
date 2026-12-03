---
name: the-winter-map-beyond-switzerland-is-restyled-osm
description: Winter map past the Swiss border is restyled OSM plus DEM relief and contours, always on since SNOW-1615, not raster or national maps
status: current
last-reviewed: 2026-12-03
---

# Past the Swiss border, the winter map is OpenStreetMap in its own style

**Decision.** SNOW-1460 (Hugo, 6 Nov 2026). Where swisstopo's winter map runs
out, the same style carries on: OpenFreeMap's OpenMapTiles vector tiles of
OpenStreetMap, drawn with the winter style's own layer definitions, over a
relief we paint from the elevation tiles the 3D view already uses. It is one
basemap in 2D and 3D. It shipped behind the `map_beyond_switzerland` flag,
released separately from `map_3d`; SNOW-1615 (3 Dec 2026) removed the flag,
so it is drawn for every reader, and OpenFreeMap stopped being a map choice
of its own ([openfreemap-is-a-data-source-not-a-map-choice.md](openfreemap-is-a-data-source-not-a-map-choice.md)).
With `map_3d` on, 3D opens anywhere in the Alps: the Alpine gate, about 5.0–16.6°E and 43.7–48.3°N, which leaves out the
Pyrenees and Corsica.

The splice, which is idempotent and touches only the winter style, is
`plan(style)` in `static/js/beyond_switzerland_core.js`.
`static/js/map_beyond_switzerland.js` applies it on every `style.load` and
`styledata`. It adds four things:

1. **OpenStreetMap, restyled.** Every `base.vt` layer on an OpenMapTiles
   source-layer is copied onto the `beyond-osm` source, just above its
   original. swisstopo's `base.vt` uses the OpenMapTiles schema, so most copies
   change only their source. The rest get small class fixes in `fixLayer`:
   - peaks by height;
   - `is_route` widths;
   - a lift's subclass;
   - the wood, glacier and rock fills;
   - the Swiss and Liechtenstein borders left out (swisstopo draws them).
2. **Our relief.** `alpinerelief://` paints a neutral hillshade from the
   Terrarium tiles at `MAP_3D_DEM_TILE_URL`. It adds a grey rock tone on
   slopes over 40°, darker on the shadow side. Inside swisstopo's
   **detailed relief** (Switzerland, and the strip east to about 10.5°E where
   `relief.vt` has hachures from z12) the tile is erased, so the hachures
   are never covered. The layer sits above swisstopo's flat edge shading.
3. **Scree.** OpenStreetMap's `rock` landcover (not `bare_rock`) gets
   swisstopo's own scree pattern.
4. **Contour lines** (SNOW-1533, Hugo, 19 Nov 2026). OpenMapTiles has none,
   so `dem-contours://` traces them from the same Terrarium tiles as the
   relief, in `static/js/contour_worker.js` with `static/js/contour_core.js`
   (marching squares on the tile and one cell of each of its eight
   neighbours, so lines meet across tile edges). Each tile carries the
   source-layers `base.vt` has, `contour_line` and `contour_line_pt`, with
   `ele`, `class: "land"` and a label's `direction`. A z11 tile holds the
   100 m lines; from z12 every 20 m line. The winter style's `contour_line`
   and `contour_line_pt` layers are copied onto the `beyond-contours` source
   with paint, layout and filter verbatim (`contourLayer`), so the lines and
   labels look exactly like swisstopo's. `contour_line_blue` is not copied:
   past the border glaciers get brown lines, because the DEM cannot tell ice
   from rock. Tiles are clipped to outside the swisstopo extent like the OSM
   ones, and a tile wholly inside it, or outside the Alpine gate, is answered
   empty without a fetch.
   Tracing costs pan and zoom time on a phone, so the contours sit behind
   their own kill switch, `map_beyond_switzerland_contours` (on for
   everyone): off, the page names no contour worker and the plan leaves the
   source and layers out, and the rest of the map past the border stays.

**The join is cut in the tiles, not filtered in the style.** `osmclip://` is
answered by a worker, `static/js/osm_clip_worker.js`, which uses
`static/js/osm_clip_core.js` and the vendored `vector_tile_kit.min.js` to clip
each OpenFreeMap tile to the outside of the **swisstopo extent** (CH and LI,
`static/js/swisstopo_extent.js`):

- a tile wholly inside comes back empty;
- a tile wholly outside passes through untouched;
- on a border tile, polygons keep their outside part with its holes, lines are
  cut at the border and only the outside pieces kept, and points inside are
  dropped.

A `within` filter cannot do this. It drops a whole feature that straddles the
border rather than cutting it, so forests and lakes would stop short of the
line or draw twice. The winter style's own layers are left unfiltered:
`base.vt` carries no features past the border (a z12 tile over St Anton is
209 bytes, against 166 KB over Valais), so they already stop there.

**No third-party elevation for contours.** The relief falls back to AWS's
Terrarium tiles where our copy has none; the contours never do. Where
`MAP_3D_DEM_TILE_URL` answers 204, 404 or fails, the contour tile is empty,
and a missing neighbour is an edge the lines stop at. A contour line is read
as a measurement, so one traced from a different elevation model beside ours
would put two lines for the same height side by side at the seam.

**Why.**

- **The raster join was tried and reverted.** SNOW-1457 (#1499) drew
  swisstopo's raster winter national map (`pixelkarte-farbe-winter`) past
  the border over the vector style, with Switzerland erased from each tile.
  #1502 reverted it, and Hugo chose this design on 6 Nov 2026. The raster
  reaches only a band past the border (Vorarlberg, most of Tyrol, Aosta,
  Lombardy, Trentino, half of South Tyrol and the Mont Blanc side of the
  French Alps, as #1499 listed). That falls short of every Alpine region,
  which is what this ticket is done by. A raster also draws its own labels
  and line weights beside the vector style. The extent, mask and protocol
  maths it proved out (`swisstopo_edge_core.js` at e2485a8) is the prior art
  for this one.
- **National basemaps meant four maps, not one.** The ticket first chose
  basemap.at for Austria, IGN Plan for France and OpenFreeMap elsewhere.
  Each has its own style, attribution, zoom band and licence. None is a
  winter map, and there is no Italian one at all
  ([boundaries-follow-the-basemap](boundaries-follow-the-basemap.md)). A
  border crossing would have changed the look of the map three times. One
  schema drawn in one style removes the seam rather than hiding it.
- **The relief is the winter map's character.** OpenMapTiles has no relief, and
  without one the ground past the border would read as flat. The DEM tiles are
  already hosted for 3D (SNOW-1444), so the relief costs no new origin.

**Consequences.**

- **Loaded outside the bundle.** The five scripts load after the map bundle
  in `public/map.html`, never in it (for every reader since SNOW-1615; until
  then a reader without the flag downloaded none of them), and the workers
  start on the first tile request. They act only on an element that carries
  `data-osm-style-url`. Their URLs, and the
  URLs of the scripts they import, come from `#map`'s data attributes through
  `{% static %}`, because hashed static names in production mean a worker
  cannot work out a sibling's URL.
- **The GPX Explorer draws it too** (SNOW-1540). Its map is drawn after the
  scripts run, once per upload, so `map_beyond_switzerland.js` also publishes
  `pwaBeyondSwitzerlandAttach(map, el)`. `explorer.js` calls it on each map
  with `[data-explorer]`, which carries the same data attributes as `#map`.
  The workers start once per element and the protocols once per MapLibre
  namespace, so a second upload reuses them. There is no relief tuning there.
  The tile Worker's CORS allowlist must name the explorer's origin, as it does
  `/map/`'s.
- **The 3D gate is handed over late.** `map_view_3d.js` starts on
  `terrain_filter_core.SWISS_BOUNDS` (`COVERAGE_BOUNDS` until SNOW-1459).
  `map_beyond_switzerland.js` hands it the Alpine ring through
  `pwaMapView.setCoverage`. A `?view=3d` boot waits for that ring under the
  existing two-second cap, and `map.js` leaves the boot downgrade to it.
  The terrain class tiles reach the Alps for every reader since SNOW-1459,
  with no flag
  ([steep-terrain-beyond-switzerland-is-cut-from-our-mapterhorn-copy.md](steep-terrain-beyond-switzerland-is-cut-from-our-mapterhorn-copy.md)).
- **Attribution.** The OpenStreetMap credit arrives with a source added after
  `style.load`, so `map.js` clears its cached source ids on a `sourcedata`
  for an id it does not hold.
- **The service worker caches it like any basemap.** The `osmclip://` source
  names only its protocol, so the live style cannot teach the worker
  OpenFreeMap's host. `map.js` seeds the allowlist with the origin of
  `data-osm-style-url`, whose tiles share it. The elevation tiles are
  pinned only by an area download, as for 3D. A Winter download past the
  border saves the OSM, relief and contour tiles these workers fetch
  ([winter-downloads-past-the-border-save-the-osm-and-dem-tiles.md](winter-downloads-past-the-border-save-the-osm-and-dem-tiles.md)).
- **The boundary outlines follow the ground on screen.** `BASEMAP_COUNTRIES`
  still declares the winter map as CH, its offline coverage, but its row's
  `data-boundary-countries` names all four countries (23 Nov 2026), so the
  outlines go past the border with it
  ([boundaries-follow-the-basemap](boundaries-follow-the-basemap.md)).
- **Contours offline (SNOW-1473).** The contour source names only its
  protocol, so the download plans the elevation tiles the worker reads:
  each z11–14 cell and its neighbours, from our DEM alone, a 204 or 404
  stored as it came (`beyondAreaUrls`, `storeEmpty`).
- **Cost on a border tile.** Clipping a dense border tile takes about 230 ms
  on the worker, off the main thread. A tile wholly outside the extent is
  passed on undecoded, and one wholly inside is never fetched, so a reader
  looking at Switzerland asks OpenFreeMap for nothing past low zooms.

**Tuning (staff).** Hugo asked on 8 Nov 2026 for Ötztal to be "a touch"
lighter, and for a way to try other shading. The relief's strengths now live
in `alpine_relief_core.TUNING_DEFAULTS`: rock from 40°, rock tone 0.42, shadow
0.36 and highlight 0.24 of full alpha (from 0.55, 0.45 and 0.24), with the rock
greys lifted to 170 and 126. A staff reader in the flag gets "Tune the relief"
in the map's "?" menu, which opens a form panel
(`public/partials/_map_relief_tuning_panel.html`,
`static/js/map_relief_tuning.js`) with four sliders. Each move repaints the
relief through `pwaBeyondSwitzerland.tune`, which posts a `tune` message to the
relief worker and gives the relief tiles a `?v=` key so MapLibre fetches them
again. The values are saved on that device under the localStorage key
`snowdesk.map.reliefTuning`, and are read back only when `#map` carries
`data-relief-tuning` (staff). Every other reader always gets the defaults. A
tuning worth keeping is made the default by changing `TUNING_DEFAULTS`.
