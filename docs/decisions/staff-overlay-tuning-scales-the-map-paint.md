---
name: staff-overlay-tuning-scales-the-map-paint
description: Staff overlay tuning panel (Tune the overlays, map_layer_tuning.js) sets levels in the map paint and re-bases on repaint
status: current
last-reviewed: 2026-12-02
---

# The staff overlay tuning scales the map's own paint

**Decision.** Hugo, 29 Nov 2026. A staff reader gets "Tune the overlays" in
the map's "?" menu (`layer_tuning`, `apps/map/views.py`), a form panel
(`public/partials/_map_layer_tuning_panel.html`, `static/js/map_layer_tuning.js`,
its maths in `static/js/map_layer_tuning_core.js` / `pwaMapLayerTuningCore`)
for clean screenshots such as the Verbier flier: the route stronger, the danger
terrain quieter, the base map faded back. Every other reader always sees the
map as drawn.

**What it tunes.** Each opacity is absolute, from 0 to 100 % (Hugo, 29 Nov
2026: "I want opacity to go from 0 to 100, so I can tune elements in and
out"): problem terrain, steep terrain, the danger fill, region outlines, the
route's line, casing and halo, pins and labels. A slider left alone is the map
as drawn, and opens on the map's own level at the zoom in view (`drawnLevel`),
so the first move starts where the map is. Route line fades the whole route:
the casing, the halo and the lifts are held to its level as a share of their
own (at 0 the grey casing used to stay). The route width is still a strength,
in % of as drawn. The base map fade is a white `background` layer
(`staff-layer-tuning-fade`) laid directly under the lowest overlay the panel
tunes, so it washes out the base map, its relief and its labels and nothing
above. A switch draws the terrain cells with `raster-resampling: linear`
instead of the categorical `nearest`, which reads better in print. The tuning
is kept on the staff member's device under `snowdesk.map.layerTuning.v2` (v1
held the earlier strengths) and holds on every visit until Reset.

**Why absolute, and per zoom.** The first version scaled the map's value, from
0 to 300 %. That did nothing a reader could see on the two layers that matter
most. The danger fill fades from about 0.5 at z8.5 to a trace of 0.08 at z10,
so three times a trace is still a trace. Problem terrain follows the Bulletin
step, and at a step of 1 any strength over 100 % is capped at full. So
`setLevel` brings every output of a zoom curve to the level, and 40 % reads 40 %
at every zoom. Inside an output, a per-feature `case` is scaled so its
strongest branch is the level, which keeps the map's own steps: a selected
region over its neighbours, a route opened on the rail over the rest. A value
the map draws at 0 (a layer switched off, a region whose slopes are painted)
stays at 0.

**When things appear.** "From zoom" sliders move layer minzooms in half zooms
(`reconcileZoom`). Each layer moves by the slider's distance from its default,
so a group whose layers start at different zooms keeps its steps. Five of them
are the zoom control's own rows: the region selector (up to z10), SAC ski
touring, wildlife rest zones, steep and problem terrain, and route slope angle.
The panel hands their zooms to `window.pwaZoomGates.tune` (map.js). The scale
then redraws, along with the layers menu's hints, the region tap
(`regionsSelectableAt`) and the danger fill's drop-out under problem terrain.
Route slope angle also moves the opacity `step` at `ROUTE_SLOPE_MINZOOM` in
the legs' paint (`retarget`), so the legs give way where the slope line starts.
Terrain is only loaded from its own zoom, so it can come in later, not
earlier: it starts no earlier than z11, where its 256 px tiles are first asked
for. Every other zoom slider reaches the map's own minimum, z4, for staff to
judge where each mark stops being readable, and ticks its default on the track
(2 Dec 2026). The rest zones and the SAC tours load from their slider's zoom: a
rest-zone load is clipped to Switzerland, which the endpoint answers in one
rectangle, and the tours' overview already holds every tour. The others are
minzooms over data the map already has. The remaining sliders move label and mark
zooms: danger levels, route numbers, route start and finish, resort names and
favourite names.

**Why the tuning is applied to the map's paint rather than replacing it.** The
map keeps writing these paint properties itself: the Bulletin opacity step
repaints the danger fill and problem terrain, opening a route on the rail dims
the other routes (`route_drawing_core.selectionPaint`), and a basemap swap
reinstalls every layer. Writing a fixed value over those would lose them. So
`reconcile` remembers, per layer and property, the value the map drew (the
base) and the value it wrote over it. When the current value is not what it
wrote, the map has moved it, and that becomes the new base. Equality alone
misses a map write that lands on the very value written over it (a 25 %
Bulletin step under a 25 % opacity both give 0.25), so the panel also wraps
that map's `setPaintProperty`, `setLayerZoomRange` and `addLayer`. A write the
map makes itself, or a layer it adds, forgets what was known (`forget`) and
re-bases. A slider back at as drawn restores the base. The pass runs on every
`styledata` and `idle` and writes only what differs, so a quiet map costs a
few reads. A zoom `interpolate` or `step` stays outermost, with the level or
the scale inside each output, as `selectedOpacity` already does.

**Not chosen.** An admin page outside the map, because the point is to see the
screenshot as it is tuned. A per-layer opacity on the public layers menu,
because this is not for end users (Hugo).
