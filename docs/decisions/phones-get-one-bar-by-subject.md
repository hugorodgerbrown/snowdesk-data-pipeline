---
name: phones-get-one-bar-by-subject
description: Phone bar by subject (Avalanche, Weather, Terrain, Routes, Saved) behind phone_tabs — subject panels, blue icons, no Conditions, ?tab=
status: current
last-reviewed: 2026-12-27
---

# Phones get one bar, by subject

**Decision.** Behind the `phone_tabs` flag, the installed app on a phone
(the gate of
[`the-installed-phone-app-has-a-tab-bar.md`](the-installed-phone-app-has-a-tab-bar.md),
unchanged) has five tabs named after what they are about: **Avalanche ·
Weather · Terrain · Routes · Saved** (SNOW-1748, SNOW-1754; Hugo, 27 Dec
2026). There is one map, and each tab opens a panel over it. Tablets,
desktops and phone browsers are unchanged, and so is everything with the
flag off.

- **A panel holds what the map can show for its subject.** Avalanche has
  the danger colours, problem terrain and observations; Weather its layer;
  Terrain the terrain layer, steep terrain and the wildlife rest zones;
  Routes the ski touring network, your routes and your season. The rows
  are in `_subject_surfaces.html`, one per `_panel_layer_row.html`, and
  each carries the same condition as the Layers row it presses.
- **A switch presses its Layers row.** `phone_tabs.js` clicks the row and
  copies its state back, so there is one place a layer is turned on, one
  stored preference, and one signed-out prompt. A row that needs its
  options (steep terrain, the avalanche settings, the saved list) leads to
  the sheet that already has them.
- **Three marks on a tab, never colour alone.** Open is the black bar and
  `aria-expanded`. Blue (`data-layers-on`) says one of the subject's layers
  is drawn, and hidden words say the same to a screen reader. The red dot
  is an unread alert. Blue is for the map only: on another page no layer
  is drawn, so none is blue.
- **No Conditions.** The switch and the Layers group that went with it
  split into Avalanche and Weather, so the gate hides both and the map
  opens dated whatever `?mode=` or the device says (`readMode`'s `forced`).
  Leaving the gate brings the switch back.
- **No Today and no Help tab.** The sun, the "?" and the (i) return to the
  map in the app, and Today is in the avatar menu again until Avalanche
  lists the reader's regions (SNOW-1751).
- **Weather is the Alps, then your places** (SNOW-1750). The panel opens on
  the weather page's snowfall table for the map's day. Once the reader
  follows a place, "Across the Alps" shuts to one row with its wind line,
  and **Your places** lists each followed resort, village and pin with that
  day's sky, high and new snow. The first three show, A to Z, then "Show all
  N places", which names the one with the most new snow and turns the panel
  over to the whole list. The order never follows the figures, so a place is
  where it was yesterday. Regions are left out: they have no weather of
  their own, and belong to Avalanche. The panel's content is one fragment
  (`weather_panel.py`, `public:weather_panel_partial`) asked for as the panel
  opens, so `/map/` costs no more. The place sheet, on every screen, gained
  the snow strip the Today cards have.
- **`?tab=<subject>`** opens a panel. It is honoured inside the gate only,
  except `?tab=saved`, which every screen has. `?panel=` keeps working.
- **Panels are cards on Saved's contract**: peek, half and full, opening at
  half ([`one-sheet-design-on-a-phone.md`](one-sheet-design-on-a-phone.md)).
  Their ids are `subject-<tab>-sheet`, because `weather-sheet` is already
  the place's weather.

**Why.** The first bar sorted the app by kind of screen: a map, a day, a
list, some help. Its one question, "what is the avalanche danger?", was
spread over Today, a Conditions switch, a Layers menu and a region sheet.
Sorting by subject puts the answer, the layer that draws it and its
settings in one place, under a word people already use.

**Consequences.**

- The flag is read on every page that draws the bar: three uncached lookups
  while it is for superusers, one once it is for everyone. It is a rollout
  flag, removed with the first bar once the new one has held.
- `map.tab.tapped` counts both bars; `bar` is `app` or `subject`, so the
  two can be compared.
- The gate is written twice, in `phone_tabs_core.js` and in the
  stylesheets, as the first bar's is. `tests/public/test_app_tabbar.py`
  holds them together.
- The phone's Back button does not yet close a panel (SNOW-1759).

**Rejected.**

- **A Conditions tab.** Weather and avalanche danger are read separately
  and come from different people.
- **Keeping Today as a tab.** Avalanche and Weather cover it between them.
- **Help in the bar.** It is not a subject; it stays on the map's "?".
- **Every screen at once.** On a desktop the roundels and docked panels
  have the room a phone lacks.
