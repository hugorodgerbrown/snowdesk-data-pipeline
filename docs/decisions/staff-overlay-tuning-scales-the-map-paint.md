---
name: staff-overlay-tuning-scales-the-map-paint
description: Staff overlay tuning panel (Tune the overlays, map_layer_tuning.js) scales the map paint and re-bases on repaint, not overrides
status: current
last-reviewed: 2026-11-29
---

# The staff overlay tuning scales the map's own paint

**Decision.** Hugo, 29 Nov 2026. A staff reader gets "Tune the overlays" in
the map's "?" menu (`layer_tuning`, `apps/map/views.py`), a form panel
(`public/partials/_map_layer_tuning_panel.html`, `static/js/map_layer_tuning.js`,
its maths in `static/js/map_layer_tuning_core.js` / `pwaMapLayerTuningCore`)
for clean screenshots such as the Verbier flier: the route stronger, the danger
terrain quieter, the base map faded back. Every other reader always sees the
map as drawn.

**What it tunes.** Each slider is a strength in % of the map as drawn, 100 %
untouched: problem terrain, steep terrain, the danger fill, region outlines,
the route's line, casing, halo and width, pins and labels. The base map fade
is a white `background` layer (`staff-layer-tuning-fade`) laid directly under
the lowest overlay the panel tunes, so it washes out the base map, its relief
and its labels and nothing above. A switch draws the terrain cells with
`raster-resampling: linear` instead of the categorical `nearest`, which reads
better in print. The tuning is kept on the staff member's device under
`snowdesk.map.layerTuning` and holds on every visit until Reset.

**When things appear.** Six "from zoom" sliders move a layer's minzoom in half
zooms (`reconcileZoom`, the same base-keeping; `setLayerZoomRange` is wrapped as
`setPaintProperty` is): problem and steep terrain, danger levels, route numbers,
route start and finish, resort names and favourite names. The terrain cannot come
in before z11, because its tiles start at z12 and 256 px tiles are asked for from
z11. A route's slope colours are left out: they switch on through an opacity
`step` at `ROUTE_SLOPE_MINZOOM` inside the legs' paint, not a minzoom, so moving
only the slope line's minzoom would draw it over the legs.

**Why a strength scales rather than overrides.** The map keeps writing these
paint properties itself: the Bulletin opacity step repaints the danger fill and
problem terrain, opening a route on the rail dims the other routes
(`route_drawing_core.selectionPaint`), and a basemap swap reinstalls every
layer. An absolute override would fight each of those and lose their meaning.
So `reconcile` remembers, per layer and property, the value the map drew (the
base) and the value it wrote over it. When the current value is not what it
wrote, the map has moved it, and that becomes the new base. Equality alone misses a map write that lands on the very value written over
it (a 25 % Bulletin step under a 50 % strength both give 0.25), so the panel
also wraps that map's `setPaintProperty` and `addLayer`: a write the map makes
itself, or a layer it adds, forgets what was known (`forget`) and re-bases. A slider back at
its default restores the base. The pass runs on every `styledata` and `idle`
and writes only what differs, so a quiet map costs a few reads. A zoom
`interpolate` or `step` stays outermost, with the strength inside each output,
as `selectedOpacity` already does.

**Not chosen.** An admin page outside the map, because the point is to see the
screenshot as it is tuned. A per-layer opacity on the public layers menu,
because this is not for end users (Hugo).
