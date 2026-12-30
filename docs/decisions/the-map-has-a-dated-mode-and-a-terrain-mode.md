---
name: the-map-has-a-dated-mode-and-a-terrain-mode
description: Conditions switch (SNOW-1586) is the map, not the data, so sheets are the same either way; ONLY_IN, SUPPRESSION.MAP_MODE; ?view=3d
status: historical
last-reviewed: 2026-12-30
---

# The map has a Dated mode and a Terrain mode

> **Superseded by [phones-get-one-bar-by-subject](phones-get-one-bar-by-subject.md), and removed by SNOW-1779.** The map has one state: it draws the day, and each panel's switches say which of its layers. The Conditions switch, `map_mode_core.js`, `map_mode.js`, `ONLY_IN`, `SUPPRESSION.MAP_MODE`, `<html data-map-mode>`, `snowdesk.map.mode` and the `map_modes` flag are gone. An old `?mode=` link opens the map with every layer as the reader left it, and the parameter goes with the next day they choose. What stands: a sheet reads the map's day whatever the map draws, and the date row names each day by its weekday.

**30 Nov 2026: the switch is the map, not the data.** Conditions changes
only what the map draws. Every sheet (a region, a resort, a saved pin,
the reader's location, a weather point) opens and reads the same with it
on or off, on the map's day. That undoes SNOW-1422's Terrain rules: the
place sheet's Today row and the block on region taps are gone. See [The
switch is the map, not the data](#the-switch-is-the-map-not-the-data-30-nov-2026)
at the end.

**SNOW-1586 (29 Nov 2026) changed this record most of all.** The map is
always the terrain, and Conditions is an overlay with one switch, on or
off. Conditions on is the `dated` mode, off is `terrain`. Terrain has no
layers of its own any more, and the toggle, the layers menu's tabs and the
"find a tour switches to Terrain" rule are gone. See [Terrain-first,
Conditions is an overlay](#terrain-first-conditions-is-an-overlay-snow-1586)
at the end; the sections before it are the history it replaced.

**SNOW-1421 (5 Nov 2026) changed this record.** The Dated mode is called
"Conditions" on screen (`MODES.DATED`, `dated`, in code), and each mode now
holds the other's own layers. See [Each mode has its own
layers](#each-mode-has-its-own-layers-snow-1421) below; the sections
before it describe SNOW-1394 and say where SNOW-1421 replaced them.

**SNOW-1422 (5 Nov 2026) changed it again.** Terrain has no region taps,
and the place sheet there has one Today row. See [No regions to choose in
Terrain](#no-regions-to-choose-in-terrain-snow-1422). Replaced on 30 Nov
2026, apart from `toConditionsToday()`.

**SNOW-1394**, behind the `map_modes` flag. Some of what the map draws
changes by the day: the avalanche bulletin, the weather and the field
reports. The rest is the same tomorrow as today: the region boundaries,
Steep terrain, routes, resorts, ski tours, rest zones and pins. Hugo, 2 Nov 2026: "You're in
'what is happening now / on a date' mode, or planning + browsing mode."

The map status bar that tried to say all this in one strip (SNOW-1392,
#1425) did not work on a phone and was reverted (#1427). A two-way switch
that is always on screen replaced it.

## Decision

- **One control, two segments.** The date control with its day steps is
  the Dated segment, and a mountain after it (`#map-mode-terrain`) is the
  Terrain one. The active segment carries the label and the inactive one
  is an icon: `[ ‹ Today › | ⛰ ]` and `[ 📅 | ⛰ Terrain ]`.
  - The date says the day itself, never "Now", because "Now" is wrong
    once the day moves. On today it reads "Today", so the separate
    "Today" button is not rendered with the toggle.
  - **The way back to today (5 Nov 2026).** With that button gone, nothing
    but stepping days or finding today in the grid led back. Hugo chose
    two ways (options C and B of the back-to-today mockup):
    - The calendar card ends with a primary "Today"
      (`#map-calendar-today`, `_map_calendar.html`, only behind the flag).
      Like the button it stands in for, it is always shown and disabled
      on today. A press calls `pwaMapMode.toConditionsToday()` and the
      card closes (`map_calendar.js`).
    - A row followed from the Today panel, which is always today, calls
      `toConditionsToday()` first, in Terrain too, so the sheet it opens
      shows the level the row showed (`today_panel.js`). Until 8 Nov 2026
      the panel also opened with a "Map shows 2 Nov 2026" (or "Map shows
      Terrain") notice and a "Show today"; Hugo removed it, as a "Show
      today" on a panel, and a tab, named Today makes no sense.
      Since SNOW-1507 the Today card shows the date row's day rather than
      always today, so opening a card's region moves nothing first
      ([`today-is-one-body-in-two-shells`](today-is-one-body-in-two-shells.md)).
  - A tap on the date opens the calendar. In Terrain, a tap on the
    calendar icon comes back to the dated map on the day the reader left.
- **Terrain is the map with the dated overlays off, and nothing more.**
  Hugo: "Terrain mode is really just turning off the date data overlays."
  - The dated overlays (`DATED_OVERLAYS` until SNOW-1421; now
    `pwaMapModeCore.ONLY_IN.dated`) are the bulletins, the bulletin
    grouping outline (`l3`), problem-terrain sync, weather and the season
    scrubber. Field reports were among them until SNOW-1421 made them
    shared. The region chip, which named a region by its level, went with
    them; SNOW-1422 removed it in both modes.
  - **The regions stay (4 Nov 2026).** They first went with the bulletins,
    on the reading that a region exists only to hold one. Hugo: "regions
    exist beyond the daily bulletin, and we should reflect that." So the
    boundary tiers (`l1`, `l2`, `l4`) are drawn as the reader chose them in
    both modes, and their layers-menu rows stay live. From z10, where Dated
    labels a region "3 · Martigny-Verbier", Terrain labels it with the bare
    name (`regions-level-label` reads `name`, not `text`).
  - **A tap opens a lean region sheet.** Replaced by SNOW-1422, which
    takes region taps out of Terrain (below). The fill stays installed at
    opacity 0 as the tap target, so a tap opens the same sheet as in Dated.
    What it marks `data-dated` (the level tile, the bulletin, the field
    reports, the problem-terrain switch) is hidden in Terrain by map.css,
    which leaves the name, the breadcrumb, the pin and download buttons and
    the resorts. In their place a panel says "Select a date to view current
    weather and avalanche conditions" (`[data-map-mode-to-dated]`). A press
    switches to Dated on **today**, not the day the reader left, because
    the panel offers current conditions, and the region stays selected, so
    its sheet repaints in place with the day. A region selected in either
    mode stays selected across a switch.
  - Terrain switches nothing on. Steep terrain stays the reader's own
    switch. (Until SNOW-1421 it was drawn in both modes, and SNOW-1377's
    precedence of Steep terrain over the sync applied in Dated; now it is
    Terrain's own, so the two are never on screen together.)
  - The Today panel's sun stays in both modes. It is a panel, not a map
    surface.
- **Suppression, never preference.** This is the rule the rest hangs on
  (Codex's scope review).
  - The mode never calls an overlay's `show()` or `hide()` and never
    writes its stored choice. It adds `SUPPRESSION.MAP_MODE`
    (`layer_visibility_core.js`) through each overlay's `setSuppressed`
    hook: `pwaBulletinsLayer`, `pwaWeatherLayer` and `pwaBulletinTerrain`
    for Conditions' own, and since SNOW-1421 `pwaTerrainFilter`,
    `pwaSkiTours` and `pwaRestZones` for Terrain's.
    (`pwaCommunityReportsOverlay`'s hook went with SNOW-1421.)
  - What is drawn is the preference AND-ed with "not held"
    (`pwaMapModeCore.effective`). Leaving Terrain brings each overlay back
    exactly as the reader had it, re-read from storage and caught up with
    the day on its own load path.
  - A choice made in Terrain changes that choice alone. Switching Steep
    terrain on and off there leaves the problem-terrain choice intact.
- **Disabled rows do nothing.** Replaced by SNOW-1421, which hides the
  other mode's rows instead. In Terrain the dated rows of the layers menu
  showed dimmed (`data-map-mode-disabled`) and a tap on one was stopped in
  the capture phase, before the picker heard it (Hugo: "Do nothing.").
- **The mode is in the URL and on the device.** `?mode=terrain` is written
  with every other parameter kept, and the date write keeps it
  (`withDate`), so a link reproduces what its sender saw. A bare URL takes
  the device's last mode (`snowdesk.map.mode`), and a stored Terrain is
  written into it at boot, so a link copied from the address bar carries
  it too. Dated is spelt by leaving
  the parameter out.
- **Applied before the first paint.** `map.js` reads the boot mode itself
  at parse time (`modeSuppressedKeys`), before a single layer is
  installed, and every install asks `overlayDrawn` for its first
  visibility. A page opened on `?mode=terrain` never draws the dated
  layers and then takes them away. `map_mode.js` calls the hooks only on
  a change.

## Consequences

- **Every install path has to ask.** A lazy load, a basemap swap or a
  region reinstall that sets a dated layer's visibility from its
  preference alone would paint it under Terrain. Two things backstop
  that. The `snowdesk:overlay-load` handler AND-s its re-read preference
  with the mode. A listener on `snowdesk:overlay-visibility-changed`
  re-hides every held layer synchronously, so a panel switch (the reports
  panel's "Show on the map") records the reader's choice and is then held
  like any other.
- **A region is downloaded from its own sheet.** Terrain draws the regions
  again, and a region chosen there moves the map to Conditions on today
  (SNOW-1422), where its sheet's download button is. While Terrain held the
  regions, SNOW-1414 added the Downloads sheet's "Download a region", a
  pick task with outlines of its own; Hugo took it out on 18 Nov 2026,
  with "Download an area" (the + beside the Saved tabs frames an area).
- **A region row on another panel still opens its region.** A resort
  sheet's region row is an explicit ask, so `snowdesk:region-open` is not
  refused in Terrain. Since SNOW-1422 it goes to Conditions on today first.
- **The pure core loads for everyone; the flag decides whether it is read.**
  `map_mode_core.js` is on every `/map/`, because every core `map.js`
  reads must be (`test_home_scripts.py`). `map.js` and the shared date
  write (`map_shared.js`) act on it only where `#map` carries
  `data-map-modes-enabled`, so off the flag a pasted `?mode=terrain` does
  nothing and is dropped on the first day change. The toggle itself
  (`map_mode.js`) loads only behind the flag.
- **No help topic.** It went with the switch when the five subjects
  replaced it on every screen (SNOW-1778).

## Rejected

- **Hiding the overlays through their own `show()` / `hide()`.** Simpler,
  but it rewrites the reader's stored choices: a reader with weather off
  would find it on after a round trip through Terrain, or the other way
  round.
- **Terrain turning Steep terrain on.** Tempting, since Terrain is "the
  terrain map", but it would be a second writer of the reader's switch.
  Hugo: Terrain "doesn't turn terrain on by default".
- **Hiding the dated rows in the layers menu.** Rejected for SNOW-1394: a
  row that disappears reads as a lost layer. SNOW-1421 took it up once the
  menu said which mode it lists (below).

## Each mode has its own layers (SNOW-1421)

Hugo, 5 Nov 2026, explaining the map to a first-time user: "Snowdesk has
two maps. Conditions shows the mountains on a day: avalanche danger,
weather and what people have seen. Terrain shows the mountains themselves:
how steep, where the tours go, where wildlife needs space." With only the
dated layers taken away, Terrain at its defaults was Conditions without
the danger colours. So each mode now has layers of its own.

- **The per-mode table.** `pwaMapModeCore.ONLY_IN` replaces
  `DATED_OVERLAYS`. `ONLY_IN.dated` is `bulletins`, `l3`,
  `problem_terrain` and `weather`; `ONLY_IN.terrain` is `terrain_filter`,
  `ski_tours`, `ski_summits` and `rest_zones`. `isSuppressed(key, mode)`
  holds a key in the mode it does not belong to, and `suppressedIn(mode)`
  lists what a mode holds. Everything else is shared: one setting, drawn
  in both.
- **Field observations are shared.** The reports are dated, but what
  people have seen matters to someone planning too, and they are user
  data like favourites and routes (Hugo).
- **Still suppression, never preference.** The three Terrain-only layers
  gain `setSuppressed` hooks, and `map_mode.js`'s `suppressFor(mode)`
  drives all six, the holds first so the map never draws both modes'
  layers on the way over. Conditions never writes a Terrain setting.
- **First paint, both ways.** `map.js` seeds `modeSuppressedKeys` from
  `suppressedIn(bootMode)` and publishes `window.pwaMapModeState`
  (`isSuppressed`, `hold`). `ski_tours.js` (`partVisibility()`) and
  `rest_zones.js` (`visibility()`) draw their own layers and load after
  `map.js`, so they ask it on every install: a Conditions boot never
  paints a stored-on SAC layer. Their hooks write through `hold`.
- **Rest zones while drawing a route.** Draw mode asks for the rest zones
  whatever the switch says, so `rest_zones.js` shows them in either mode
  while a route is drawn, and the `overlay-visibility-changed` backstop
  leaves that key to it.
- **Steep terrain and the sync.** `bulletinTerrainShown` gives way only to
  a Steep terrain that is drawn. Behind the flag, switching the sync on no
  longer switches Steep terrain off (SNOW-1377 did), because that would
  write a Terrain setting from Conditions. Off the flag nothing changed.
- **The layers menu says which mode it lists.** Its header is a
  Conditions | Terrain control (`[data-map-mode-tab]`, buttons with
  `aria-pressed`) in place of the "Map layers" title and the count
  (SNOW-1523: under the shared "Layers" header now, with no count). A tap
  changes the map live, exactly as the date-row toggle does, and the two
  stay in step. The mode's own rows sit in a tinted block at the top of
  level one (`data-mode-only`); `map.css` hides the other mode's under
  `:root[data-map-mode]`. The dimmed rows and the capture-phase blocker
  are gone. The order is in
  [the-layers-menu-is-on-off-then-options.md](the-layers-menu-is-on-off-then-options.md).
- **Finding a tour moves the map to Terrain.** "Find a route" and a
  summit picked in search switch the mode (`ski_tours.js` `toTerrain`):
  finding a tour is a planning task, and in Conditions the mode holds the
  tours, so the "tap a route" hint would point at nothing. A tour already
  open in the route panel is drawn by the panel's own layers, so it still
  shows in Conditions.

### Rejected (SNOW-1421)

- **Tabs that only change which settings show.** A Terrain layer switched
  on from the menu while the map stayed in Conditions would draw nothing,
  which looks broken. The tabs are the mode.
- **Separate stored settings for each mode.** One switch per layer is
  simpler, and a layer belongs to one mode or is shared.

## No regions to choose in Terrain (SNOW-1422)

Replaced on 30 Nov 2026 by [The switch is the map, not the
data](#the-switch-is-the-map-not-the-data-30-nov-2026); kept as history.

Hugo, 5 Nov 2026: in Terrain a region tap opened a sheet that could say
nothing about the day, and a panel that sent the reader back to
Conditions. A region is about the day's conditions, so Terrain has none to
choose.

- **No region taps.** With `pwaMapMode.isTerrain()`, `map.js`'s click
  dispatcher does not query `regions-fill`, so a tap reaches a resort pin,
  a rest zone or the empty-map close. The fill's pointer cursor and the
  double-click zoom to a region are off too. The fill stays installed:
  Conditions still taps it, and the boundaries are drawn in both modes.
- **Entering Terrain drops the region.** It clears the selection, which
  closes the region sheet, and replaces the hash so the `?mode=terrain`
  just written stays. It does not close the place sheet, as
  `deselectRegion()`'s `closeMapDetailSurfaces()` would: a resort is a
  Terrain thing too.
- **Any other way in goes to Conditions on today.** A search pick
  (`chooseRegion`), `snowdesk:region-open` from a sheet's region row, a
  hash (initial load, `hashchange`, `popstate`) and the tour's "Tap a
  region" step call `pwaMapMode.toConditionsToday()` first, then select.
  That helper is what the region sheet's panel did (Dated, then today
  through `snowdesk:scrub-to`), lifted onto `window.pwaMapMode`.
- **The place sheet's Today row.** A resort, a saved pin and the reader's
  location render one row in the peek
  (`public/partials/_place_sheet_today_row.html`, `data-terrain-only`):
  the region's level tile, "Today", the level's name and one weather
  reading, the day's icon and high (`place_sheet._today_row_weather`, from
  what the view already loaded, so it costs no query). Every section about
  the day carries `data-dated`, and `map.css` shows one or the other under
  `:root[data-map-mode="terrain"]` in `#place-sheet`. In Terrain
  `map_place_sheet.js` asks for today (`#season-scrubber[data-today]`), so
  the row is always today's, and refetches an open sheet when a mode change
  moves the day it reads. A tap on the row calls `toConditionsToday()` with
  the sheet left open, so it repaints in full.
- **The region sheet's Terrain parts went.** The "Select a date…" panel
  (`[data-map-mode-to-dated]`), its handler in `map_mode.js`, the
  `data-dated` marks and their hide rules: the sheet no longer opens in
  Terrain.
- **The region chip went, in both modes** (Hugo, not behind the flag);
  [the-region-colour-gives-way-by-zoom.md](the-region-colour-gives-way-by-zoom.md)
  has its history. Past z10 a region is reached by zooming out in
  Conditions or by search.

### Rejected (SNOW-1422)

- **Today in full in Terrain.** The place sheet would read as Conditions
  fixed to today (option A of the mockup). One row says the day exists and
  where to see it.
- **Closing the place sheet on entering Terrain.** It is the one sheet that
  has something to say in both modes.


## 3D is a view of either mode (SNOW-1449, SNOW-1452)

The mode says what the map shows; the view says how it is drawn. SNOW-1449
offered 3D (`?view=3d`, `map_view_core.js`) in Terrain only. Since SNOW-1452
(6 Nov 2026) both modes are drawn in 3D: the 3D switch shows under
`:root[data-map-mode]` in either, a mode change keeps the view, and
`?view=3d` opens in whichever mode the mode rule picks. In Conditions the
danger fill is a light wash and problem terrain drapes on the relief. The
view never writes the mode or any layer
preference, and it is never stored on the device: a bare `/map/` opens
flat even when the stored mode is Terrain. A date write carries `view` with
`mode` (`withDate`). Details in
[a-3d-map-is-maplibre-terrain.md](a-3d-map-is-maplibre-terrain.md).

## Each mode looks like itself (15 Nov 2026)

Hugo, 15 Nov 2026: "I feel like we need to make conditions and terrain more
distinct visually. Especially on days with no bulletins there is very little
to separate them." On such a day Conditions drew nothing of its own, so the
two maps differed only in the toggle. Mockups: the project's
`terrain-mockups/mode-distinction/`.

- **Each mode has a colour on the toggle.** Conditions is the status-info
  blue and Terrain the status-success green, the pair the layers menu's
  mode blocks already used, on the active segment of the date row's toggle
  (`map.css`).
- **The date row names the day.** Behind the flag the row said "Today" on
  today; now it names every day by its weekday and date, "Sun 15 Nov"
  (`formatDateWeekday` in `map_shared.js`, asked for by
  `data-date-style="weekday"` on `#map-date-ribbon`). The year joins it only
  for a day in another year. The words come from `Intl` in the page's
  language.

### Tried and removed (15 Nov 2026)

#1590 also shipped two more, which Hugo took out the same day on staging:
"I don't like the relief fade on conditions. Or the surround - it's too
close to the browser selected-element style."

- **A wash over the basemap in Conditions** (`basemap_wash_core.js`,
  `map_basemap_wash.js`, 50 % with a staff "Tune the map" slider). It faded
  the relief the map is read by.
- **A 3px frame of the mode's colour round the map** (`#map::after`). It
  read as a browser's focus ring on a selected element.

### Rejected (15 Nov 2026)

- **A "Conditions" label over the date** (option E). Hugo: "Too crowded."
- **Fading the basemap with a CSS filter on the canvas.** It fades our own
  layers with it, the danger colours first.
- **A "No avalanche bulletins today" chip and a grey wash over the regions**
  (option C). It helps only on an empty day; not taken up.

## Terrain-first, Conditions is an overlay (SNOW-1586)

Hugo, 29 Nov 2026, choosing option A of the terrain-first mockups (project
files, `terrain-first-map/`): the map is always the terrain, and one
"Conditions" switch lays the day on top of it. Two maps that each hid the
other's layers meant danger and steep terrain were never on screen
together, and a reader had to know which map a layer lived on.

- **One switch, on or off.** `#map-conditions-switch` (`role="switch"`,
  named "Conditions" by its `aria-label`, with no visible label) sits right
  of the date stepper (Hugo, 29 Nov 2026; it opened the row at first). It
  is the shared switch track (`includes/_switch_track.html`). On, the
  stepper says the day. Off, the stepper and date control stay where they
  are, so the row never moves: `map.css` dims their contents under
  `<html data-map-mode="terrain">` and `map_mode.js` makes each `inert`
  (not `disabled`, which `map_day_nav.js` owns at the ends of its range),
  and the timeline is hidden. The layers menu's group keeps the word
  "Conditions". The two-segment toggle (`#map-mode-terrain`), its strings
  template and the capture-phase "tap the calendar to come back" handler
  are gone. The way back to the day is the switch, or the Today tab, which
  switches Conditions on as it opens (`today_panel.js`). On a phone
  `map_calendar.js` moves the switch up with the date row's parts.
- **Codes kept.** Conditions on is `MODES.DATED`, off is `MODES.TERRAIN`;
  `snowdesk.map.mode`, `?mode=terrain` and `window.pwaMapMode` (`get`,
  `set`, `isTerrain`, `toConditionsToday`) and `snowdesk:map-mode-changed`
  are unchanged, so an old `?mode=terrain` link opens with Conditions off
  and any other with it on. A first visit has it on.
- **Terrain has nothing of its own.** `ONLY_IN.terrain` is an empty frozen
  list, so Steep terrain, SAC's tours and summits and the wildlife rest
  zones are never held and draw as their switches say either way, as do
  the regions, the basemap, places, routes and downloads. The terrain
  layers' `setSuppressed` hooks stay, and `map_mode.js` only ever releases
  them.
- **The observations are the day's.** `community_reports` joins
  `ONLY_IN.dated` (it was shared under SNOW-1421), so switching Conditions
  off hides them too. `pwaCommunityReportsOverlay` gained a
  `setSuppressed` hook again, the weather's shape (`setOverlaySuppressed`),
  and its install already asked `overlayDrawn`. The reader's own
  observations stay under Saved.
- **Problem terrain over Steep terrain.** With Conditions on the two can
  be on screen at once. `bulletinTerrainShown()` no longer gives way to a
  drawn Steep terrain behind the flag (`problemTerrainShown` in the core
  drops the term), and the problem-terrain row reads what is drawn
  without it. Problem terrain is the day's subset of steep terrain, so it
  draws on top: `keepBulletinTerrainAboveFilter()` in `map.js` moves the
  terrain filter's raster back under `bulletin-terrain-raster` whenever an
  install (boot, a style reload, the repaint fallback) leaves them the
  other way round. Off the flag SNOW-1377's precedence is unchanged.
- **The layers menu opens on a Conditions group.** See
  [the-layers-menu-is-on-off-then-options.md](the-layers-menu-is-on-off-then-options.md):
  the tabs and the per-mode blocks are gone; the group's header row is the
  same switch (`[data-map-conditions-switch]`), names the day
  (`[data-map-conditions-day]`, copied from the date row on every
  `snowdesk:date-changed`) and holds ticks for Avalanche danger, Problem
  terrain, Weather and Observations. Off, the group folds to its switch
  and the ticks keep their values.
- **Finding a tour switches nothing.** `ski_tours.js`'s `toTerrain()` is
  gone: "Find a route" and a summit pick show the tours on the map as it
  is, since the tours draw with Conditions on.
- **What did not change.** Suppression, never preference. With Conditions
  off a region tap did nothing and the place sheet kept its one Today
  row (SNOW-1422) until 30 Nov 2026 (below); with it on a region tap
  opens its bulletin. The 3-D
  view, the calendar, the Today panel and each layer's own drawing are as
  they were. The staff 3-D probe (`map_3d_test.js`) no longer switches to
  Terrain to draw Steep terrain and the tours.
- **The map key.** It lists only what is drawn, so its danger and problem
  terrain keys show only with Conditions on, and Steep terrain's beside
  them. Its "All keys & sources" link reads "Show all".

- **Not where the five subjects are** (SNOW-1754), which is every screen
  since SNOW-1778.
  Inside that gate the switch is gone and the map is always dated, whatever
  `?mode=` or the device says: `readMode(search, stored, forced)`. See
  [`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md).

### Rejected (SNOW-1586)

- **A chip per condition** (option B of the mockups) and **Conditions
  shown on a selection** (option C). Hugo chose option A, one switch.

## The switch is the map, not the data (30 Nov 2026)

Hugo, 30 Nov 2026, opening Verbier with Conditions off and finding its
sheet without the weather: "the conditions toggle should work on the map
surface - overlay sheets (resort, region, weather point) should work in
either. the toggle is the map, not the data." SNOW-1422 had folded a
sheet to one Today row with Conditions off, so switching it with a sheet
open changed what the sheet said, which read as the switch hiding data.

- **One sheet in both.** The place sheet (a resort, a saved pin, the
  reader's location) renders the same body whatever the mode. The Today
  row (`_place_sheet_today_row.html`), its `data-terrain-only` and
  `data-dated` marks, map.css's `#place-sheet` rules, the row's reading
  (`_today_row_weather` and `_resort_today_weather` in
  `apps/map/place_sheet.py`) and its component-library entry are gone.
- **The map's day, in both.** `map_place_sheet.js` reads the map's day
  (the date row's, dimmed but kept with Conditions off), never today in
  its place, and a mode change asks it for nothing. A region sheet and a
  weather sheet already read the map's day.
- **Regions are chosen in both.** `map.js` queries `regions-fill` for a
  tap whatever the mode (the fill is drawn at opacity 0 with Conditions
  off, so it is still a hit target), and a double-click zooms to a
  region in both. A search pick, a sheet's region row, a hash, the help
  tour's region step and a field observation select the region without
  switching Conditions on first, and entering Terrain keeps the
  selection and its sheet open.
- **`toConditionsToday()` stays.** The calendar's Today calls it; nothing
  else does.
- **What did not change.** What the switch draws: the day's layers are
  still suppressed, never switched off, and come back as the reader left
  them.

### Rejected (30 Nov 2026)

- **Keeping the Today row and opening it in full on a tap.** The sheet
  would still change with the switch, which is what Hugo asked to stop.
- **Reading today, not the map's day, with Conditions off.** The date row
  still shows the day with Conditions off, so a sheet on another day
  would disagree with it.
