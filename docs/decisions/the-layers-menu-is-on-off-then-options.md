---
name: the-layers-menu-is-on-off-then-options
description: Layers menu #basemap-menu — switch per layer, options pages, master switches, zoom gates, Conditions group and ticks (SNOW-1586)
status: current
last-reviewed: 2026-12-30
---

# The layers menu is on/off first, options one level down

> Amended by SNOW-1779: Layers draws Regions, Basemap and Downloads. Every other row is in the page for a panel's switch to press, marked `data-panel-owned`, which `map.css` never draws; an options page a panel's Display settings opens is drawn. The Conditions group and its ticks, the two flag states and the "Reference data" label are gone, so what is said of them below is history.

> Amended by [one-navigation-laid-out-by-css](one-navigation-laid-out-by-css.md) (SNOW-1774): beside the sidebar Layers keeps only what no panel owns, as on a phone, and opens in a panel's place when that panel's Display settings opened it.

**Decision.** The map's layers menu (`#basemap-menu`, SNOW-1266) has two
levels. Level one has one row per layer, in two groups:

- **Reference data**: Avalanche bulletins, Weather, Boundaries, Resorts,
  Steep terrain, Basemap. The dated layers come first and together, because
  Terrain mode switches them off together (Hugo, 3 Nov 2026); the SAC
  ski-touring and rest-zone rows, behind their flag, follow Steep terrain.
- **Your data**: Favourites, Routes, Field observations, Downloaded areas.

Every row has the same shape. A switch on the right says whether the layer
is drawn. A layer with options has an opener on the left (icon, name, a
summary line and a right chevron) that shows its options in place of level
one, on a `data-layers-page` with a back button. A layer with no options is
a single control: the whole row is its switch. Basemap has no switch,
because there is always one basemap. Steep terrain's opener opens the
terrain filter's own sheet, because that sheet is the layer's options.
Every open starts at level one. The menu is full width on a phone, with its
own close button; on a desktop it sits beside the roundels at a fixed width.

**Behind the `map_modes` flag since SNOW-1586 (29 Nov 2026)** the menu
opens on the Conditions group; see [The Conditions group](#the-conditions-group-snow-1586)
below. The SNOW-1421 shape that follows, tabs and per-mode blocks, is
history.

**Behind the `map_modes` flag (SNOW-1421, Hugo 5 Nov 2026, replaced by
SNOW-1586)** the menu listed the map's current mode, and its header was
the mode:

- **The header** is a Conditions | Terrain segmented control
  (`[data-map-mode-tab]`, buttons with `aria-pressed`, driven by
  `static/js/map_mode.js`) in place of the "Map layers" title and the
  count. The phone's close button stays. (SNOW-1523: the header is now
  the shared panel header, the layers glyph, "Layers" and × at every
  width, in both flag states; the tabs sit on the row under it, and the
  count is gone.) A tap changes the map live and
  brings the menu back to level one.
- **The mode's own rows** come first, in a tinted block
  (`.basemap-menu-mode-block`, `data-mode-only`): Conditions has Avalanche
  bulletins, Sync problem terrain and Weather; Terrain has Steep terrain,
  SAC ski touring and Wildlife rest zones. Each has three rows, so the
  shared rows below stay where they are when the tab changes. `map.css`
  hides the other mode's block under `:root[data-map-mode]`.
- **Shared rows**: Resorts, Regions (Boundaries, renamed, page header
  too), Basemap.
- **User data** (was "Your data"): Field observations, Favourites, Routes,
  Downloaded areas. The "Reference data" label goes: the block and the
  tabs say what it said.
- **Sync problem terrain** leaves the bulletins' page for a level-one
  switch row, because it is how a planned route is checked against the
  day and should not be a level down. It carries a z12 zoom gate
  (`problem_terrain` in `window.pwaZoomGates`) and dims while the
  bulletins are off (`data-bulletins-off`, `map_basemap_picker.js`), its
  switch live and its state kept, as a zoom-gated row's is.

Off the flag the menu is as described above. Both menus share
`public/partials/_map_layers_options_row.html` (an opener and a master
switch) and `public/partials/_map_layers_steep_terrain_row.html`, extracted
by SNOW-1421.

Bulletins and Boundaries have no single row that could be their switch, so
each has a **master** switch (`data-layer-master`), derived from the rows on
its page:

- **Bulletins** is on while an opacity step above 0 is checked. Switching
  it off sends step 0, which replaces the old "Bulletins off" segment.
  Switching it on sends the step it was switched off at
  (`snowdesk.map.bulletins.last-on-step`), or 50% if none is stored.
- **Boundaries** is on while any EAWS tier is on. Switching it off clicks
  each tier that is on, and remembers them
  (`snowdesk.map.boundaries.last-on`). Switching it on clicks them back, or
  Micro regions if none are stored.

The header counts the level-one switches that are on. A provider or a tier
never counts on top of its layer, and the basemap is never counted.

**Why.** SNOW-904's four collapsible sections (Places, Conditions,
Boundaries, Basemap) grouped rows by subject. That mixed two different
questions in one list, "is this drawn?" and "how is it drawn?". Hugo tried
three regroupings and a drill-down, and each one left a reader unsure where
a layer lived ("Where are routes — routes menu, or layers menu?"). Asking
the on/off question first, once per layer, answers "what is on my map" in
one screen. The options live one tap down, where they cannot be confused
with a second layer. The groups follow the map's own model: what Snowdesk
draws from providers and its own reference data, and what the reader made.
Field observations are user-generated content, so they belong in Your data.

**Consequences.**

- Each row is still the `.basemap-menu-item` button it was. map.js,
  map_layer_sync_status.js, map_panel_overlay_switch.js and the bridges
  needed no change.
- A master switch only clicks the rows it governs. Nothing downstream knows
  that masters exist, and a master never writes a layer's own storage key.
- "Highlight problem terrain" (SNOW-1769; "Sync with map terrain" from SNOW-1377)
  is on the bulletins page, under the providers, with the opacity steps
  last as the least-used setting (Hugo, 3 Nov 2026). It is a switch row drawn with
  `includes/_switch_track.html`, on by default. It left the Steep terrain
  sheet, whose colours take precedence over it while that layer is on.
- The per-section storage keys (`snowdesk.map.layers.section.*`) are
  abandoned and are no longer read.
- A new layer is a new level-one row, using
  `public/partials/_map_layers_switch_row.html`, or an opener plus a switch
  if it has options. It is never a row on another layer's page.
- Amends [map-controls-are-two-groups-without-an-on-map-marker](map-controls-are-two-groups-without-an-on-map-marker.md):
  the opacity control is now on the bulletins page, and it has four steps.
- A layer drawn only past a zoom says so on its row (SNOW-1280, Hugo
  28 Oct 2026; reworked 3 Nov 2026). While the map is outside its zoom,
  whether the layer is on or off, the row dims to 40% (the look SNOW-1394's
  disabled rows had) and "· zoom in" follows its name on the same line. The
  switch is neither dimmed nor disabled: it keeps its state and still
  toggles, so a layer can be armed before zooming in. The row names no
  zoom level, because the zoom control's scale already does, so the old
  "· ≥z10" suffix and the note heading the menu were removed. The name
  line never wraps, because the row must not change height as you zoom
  (Hugo); a long name gets an ellipsis instead. That rules out the old
  "Zoom in to view" second line, and also "· zoom in to view" on the name
  line, which wraps at the phone menu's 340 px. Hugo turned down a
  tap-to-zoom pill as too distracting, and then the whole row as a zoom
  action, because a reader can zoom themselves. The gates come from
  `window.pwaZoomGates`, through `static/js/map_layers_zoom_gates.js` and
  `public/partials/_map_layers_zoom_label.html`. Two gates stay off the
  menu: a route's slope colours (z14), because the routes themselves draw
  at every zoom, and the region selector (≤z10), because the bulletins
  never stop drawing. Both are still named in the zoom control's flyout.

## The Conditions group (SNOW-1586)

The map is always the terrain and Conditions is an overlay, on or off
([the-map-has-a-dated-mode-and-a-terrain-mode.md](the-map-has-a-dated-mode-and-a-terrain-mode.md#terrain-first-conditions-is-an-overlay-snow-1586)).
Behind the `map_modes` flag the menu says so (option A of the
terrain-first mockups, Hugo, 29 Nov 2026):

- **No tabs.** The Conditions | Terrain control (`[data-map-mode-tab]`),
  the tinted per-mode blocks (`data-mode-only`,
  `.basemap-menu-mode-block`) and their hide rules under
  `:root[data-map-mode]` are gone. The header is the shared "Layers"
  header alone.
- **Level one, in order:** the Conditions group; Steep terrain, SAC ski
  touring and Wildlife rest zones (same conditionals as before); Regions;
  Basemap; then "User data": Places, Routes, Downloads.
- **The Conditions group** (`[data-map-conditions-group]`) is a tinted
  block. Its header row is one control, a `menuitemcheckbox`
  (`[data-map-conditions-switch]`, not a `.basemap-menu-item`, so the
  picker never binds it): the calendar glyph, "Conditions", the day the
  map shows under it (`[data-map-conditions-day]`) and the switch track.
  It is the same setting as the date row's `#map-conditions-switch`, and
  `map_mode.js` keeps the two in step. Under it, a tick per layer of the
  day's: Avalanche danger (its tick is the bulletins' master, before
  the opener to their options page), Problem terrain (it was "Sync
  problem terrain"), Weather and Observations. Each tick writes the
  layer's own preference exactly as its row always did.
- **Problem terrain has a page of its own** where `TERRAIN_MSA_TILE_URL` is
  set (Hugo, 23 Dec 2026): the two slope choices of SNOW-1728, first put on
  the bulletins' page, belong to the layer they change. Its tick is still
  the overlay's own row (`overlay_key` on the options row), not a master.
  A choice that does not apply is disabled, never hidden.
- **Ticks are the existing rows.** `_map_layers_switch_row.html` and
  `_map_layers_options_row.html` take `tick=True`, which draws
  `includes/_switch_track.html`'s new `tick` box on the left in place of
  the icon and the switch; role `menuitemcheckbox` and `aria-checked` are
  unchanged, so map.js, the picker and the bridges needed no change.
- **Observations moved in.** Field observations are the day's, so their
  row left "User data" for the group and switching Conditions off hides
  them. The reader's own observations stay under Saved.
- **Off, the group folds to its switch.** With Conditions off `map.css`
  hides the group's ticks and its day (`:root[data-map-mode="terrain"]
  .basemap-menu-conditions-items`). The ticks keep their stored values and
  nothing is written for them (suppression, never preference). Dimmed
  ticks were tried first and rejected: the bulletins' tick mirrors the
  effective opacity step, so with nothing drawn it read "off" for a layer
  the reader had left on.

Off the flag the menu is unchanged.

On a phone in the bar by subject (SNOW-1754) the group is
hidden, because Avalanche and Weather hold its layers. The rows stay in the
page: the panels' switches press them, and `window.pwaLayersMenu.openAt()`
opens the menu at one layer's options, with its back arrow leading to the
panel. The Terrain and Routes panels' rows are hidden the same way
([`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md)).
