---
name: phones-get-one-bar-by-subject
description: Phone bar by subject (Avalanche, Weather, Terrain, Routes, Saved), phone_tabs, phone_tabs_browser, data-app-bar, ?tab=
status: current
last-reviewed: 2026-12-30
---

# Phones get one bar, by subject

> Amended by [one-navigation-laid-out-by-css](one-navigation-laid-out-by-css.md) (SNOW-1774, `desktop_tabs`): on the map from 640px the same bar and panels are a sidebar. The gate is `<html data-subject-nav>`, so "inside the gate" below means wherever the panels are in use, and what is about the bar itself asks `onPhone()`. This reverses "tablets and desktops are unchanged" and "Every screen at once" under Rejected.

**Decision.** Behind the `phone_tabs` flag, the installed app on a phone
(the gate of
[`the-installed-phone-app-has-a-tab-bar.md`](the-installed-phone-app-has-a-tab-bar.md),
unchanged) has five tabs named after what they are about: **Avalanche ·
Weather · Terrain · Routes · Saved** (SNOW-1748, SNOW-1754; Hugo, 27 Dec
2026). There is one map, and each tab opens a panel over it. A phone browser
draws the same bar, signed in or not, where `phone_tabs_browser` is on as
well (SNOW-1768). Tablets and desktops are unchanged, and so is everything
with the flags off.

- **The gate is a width and an attribute.** `<html data-app-bar>` says who
  gets a bar, `installed` or `browser`, and `(max-width: 639.98px)` says
  where. `display-mode` is a media feature and a flag is not, so no one query
  can ask for either; a short script in `base.html`'s head settles it before
  the first paint. The first bar stands on it too, and only the installed app
  ever gets that one.
- **A browser is not the installed app.** It keeps the Snowdesk name in the
  header and "Install the app" in its menus (`.installed-hidden`), where
  `.app-hidden` is what the bar replaces in both. The sticky header and
  `100vh` stay on `display-mode`: they are about the app's window. A
  browser reader never had the first bar, so they get the walkthrough of the
  menus on their first visit to the map, intro or not (SNOW-1768).
- **The bar costs a phone browser no map.** It stands where the footer was:
  on 28 Dec 2026 the map was 436 px tall with it and 435 without on a small
  iPhone (375 × 553), 542 and 541 on an iPhone 15 (393 × 659). The browser's
  own bars folding under a real thumb cannot be tested here, so the flag
  opens to everyone after scenario P14j on staging.

- **A panel holds what the map can show for its subject.** Avalanche has
  the danger colours, problem terrain and observations; Weather its layer;
  Terrain the terrain layer, steep terrain and the wildlife rest zones;
  Routes the SAC routes, your routes and your recordings. The rows
  are in `_subject_surfaces.html`, one per `_panel_layer_row.html`, and
  each carries the same condition as the Layers row it presses.
- **A switch presses its Layers row.** `phone_tabs.js` clicks the row and
  copies its state back, so there is one place a layer is turned on, one
  stored preference. A row that needs its
  options (the avalanche settings, the saved list) leads to the sheet that
  already has them.
- **Terrain's filter is its Display settings** (SNOW-1749; Hugo, 28 Dec
  2026). The panel has switches only. **Display settings** opens the filter's
  sheet, with the colour, slope angle, aspect and elevation, without switching
  the layer on. Until that day the three filters were rows on the panel, each
  with its value. **Sync
  with bulletin** lets the bulletin set them
  ([`sync-with-bulletin-is-the-filter-set-by-the-bulletin.md`](sync-with-bulletin-is-the-filter-set-by-the-bulletin.md)).
  It is a setting of a layer, not a layer, so it never turns the tab blue.
- **Routes is what the map draws, then what you can do** (SNOW-1753). The
  switches come first, then Saved routes, Draw a route and Upload GPX. SAC
  routes and **Summits and huts** are a switch each, so the dots never look
  like strays with the routes off (Hugo, 28 Dec 2026; until then the summits
  were under a Display settings row). SAC's credit is on the help side. Drawing and
  uploading are for guests too (SNOW-1761, 1762).
- **An upload shows its line and names its switch.** A file with no times
  becomes a route under Your routes. A recording becomes a trip under Your
  season, which draws one day only, so the date row moves to the trip's day
  and stays there. Saved › Routes opened from the panel has a "‹ Routes" pill
  back to it (`map_panel_trail.js`).
- **Saved is a switch and five rows, then a list** (SNOW-1752). **Show places
  on map** is the Layers menu's Places row, and draws or hides saved resorts
  and pins alike (Hugo, 28 Dec 2026). Under it, Places, Saved routes,
  Trips, Observations and Downloads, by name, each opening the sheet every
  other screen has. The five icon tabs those sheets carry are hidden inside
  the gate, and a "‹ Saved" pill stands in their place, or the name of the
  panel whose row opened the list. So moving between two lists takes one more
  tap than the icons did, which buys names people can read. The tab always
  opens on the rows, never on the list last used. Its icon is blue while the
  places are drawn.
- **Closing a panel puts you back** (SNOW-1759). A panel opened over a region,
  place or weather point covers it. Closed by its tab, ×, Escape, a drag or
  the phone's Back button, it brings that object back on the map's day, and
  the camera stays put. Closed by anything else, it brings back nothing. A
  sheet says which it was: `map_sheet.js` sends `snowdesk:sheet-dismissed`
  for the closes a reader makes on the sheet itself. A tap on the map moves
  on from a covered place, and a back pill leaves its sheet for good. An open
  route is not covered, because a panel does not close it, and one opened from
  the map while a panel is up takes the covered object's place.
- **A panel explains itself** (SNOW-1757). A "?" beside its × turns it over to
  how it works, and the back is part of the map page, so it reads offline. One
  entry for each switch and each list, with its row's icon and under its row's
  gate (`_subject_help.html`); a test fails when a row has no words. Both
  sides have the same title. The back keeps the front's height and its words
  scroll, so the "?" stays under the thumb and a second tap turns it back
  (SNOW-1766; until 28 Dec 2026 the back was as tall as its words, which moved
  the "?" by 29 to 181 px). The front comes back as it was. Back turns a
  panel to its front before it closes it. A warning that matters to a decision
  is never only on the back, which is why "Experimental - use with caution"
  stands under Problem terrain; that uncoloured slopes may still be dangerous
  is on its back and in Help. Sync with bulletin's is the exception (28 Dec
  2026): it is in Help, which its entry on the back links to.
- **Onboarding walks through the menus** (SNOW-1771). The eight-card intro
  stays: it says what Snowdesk is. After it, once per device, comes an
  eight-step walkthrough on the map tour's engine (`map_help.js`, steps in
  `#map-help-steps-phone`): the tabs, the Avalanche panel's switches, its "?"
  and Display settings, the date, search, Layers and Help, each lit with one
  line on what it is for, with Back, Next and ×. Steps 2 to 4 open the
  Avalanche panel as its tab does and close it after; the map's camera never
  moves. A reader who knew the first bar gets the walkthrough too, in place
  of **The bar has changed**. `phone_guide_core.js` keeps one key per device
  and decides; `phone_guide.js` asks `window.pwaMapHelp.open()` and records
  the key only once it opened; a link, a guide or an open sheet puts it off
  to the next load. The "?" menu's **Walkthrough** opens it alone, and
  "Where to start" replays the intro and then the walkthrough. **Controls on
  the map** (the date, search, Layers, where you are, zoom, 2D and 3D) stays
  in the "?" menu, the one content left in `_phone_guide.html`. Until
  SNOW-1771 the intro was followed by **One map, five panels**, a line for
  each tab: it said what each panel held but not how to use them. The test
  at the end of onboarding is "Does the user now understand how to
  self-serve and use the app?" (Hugo, 28 Dec 2026).
- **No map tour in the gate.** Map tour, help mode and Test 3D are not
  offered there, since they describe controls the bar replaced or name a
  panel that explains itself; the walkthrough of the menus takes the map
  tour's place. `data-phone-gate="in"` and `"out"` mark a row or a button
  for one side of the gate. The Help page gives the phone's way first in each
  topic whose control moved (`help/_on_a_phone.html`). Since SNOW-1775 the
  sidebar on a wider screen gets the same walkthrough, card and Help
  ([decision](one-navigation-laid-out-by-css.md)); Test 3D stays there.
- **One home for each layer** (Hugo, 28 Dec 2026). A layer with a switch in a
  panel leaves the Layers list in the gate: steep terrain, SAC ski touring,
  the rest zones, routes and places, by `data-phone-gate="out"`. Layers keeps the
  basemap, the region outlines and downloads, which belong to no
  subject. The hidden rows stay in the page, because the switches press them.
  How a layer is drawn is under **Display settings** in its own panel:
  Avalanche's opens the menu at that layer's page
  (`pwaLayersMenu.openAt(page, back)`), Terrain's opens the filter's sheet.
  The way back is to the panel, never to the list. Problem terrain's choices
  are a row in Avalanche's; its switch stays on the panel (SNOW-1769, Hugo),
  because it adds a layer people want off quickly, and while the bulletin is
  off it is disabled and says "Needs the bulletin".
- **Three marks on a tab, never colour alone.** Open is the black bar and
  `aria-expanded`. Blue (`data-layers-on`) says one of the subject's layers
  is drawn, and hidden words say the same to a screen reader. The red dot
  is an unread alert. Blue is for the map only: on another page no layer
  is drawn, so none is blue.
- **No Conditions.** The switch and the Layers group that went with it
  split into Avalanche and Weather, so the gate hides both and the map
  opens dated whatever `?mode=` or the device says (`readMode`'s `forced`).
  Leaving the gate brings the switch back.
- **No Today and no Help tab.** The "?" and the (i) return to the map in
  the app. The sun and the avatar menu's Today do not: Avalanche lists the
  same bulletins (SNOW-1751).
- **Avalanche is the layers, then your regions** (SNOW-1751). Under the
  switches, **Add observation** and the settings, **Your regions** has one
  row for each region the reader follows, has a resort in, or crosses on a
  trip that day, where Today has a card for each place: three resorts in one
  region share one bulletin. They are one list, A to Z, that scrolls, under a
  reveal that starts open, as in Weather. Until 28 Dec 2026 the first three
  showed, then "Show all N regions", naming the highest danger (too much
  detail, SNOW-1766). With regions in several countries each has a heading
  with who released its bulletin and when; with one, that is on the reveal. A region with no level says why in
  words. The panel is one fragment (`avalanche_panel.py`,
  `public:avalanche_panel_partial`), for the map's day.
- **An alert opens Avalanche on today.** `pwaTodayPanel.open()` hands over to
  `pwaPhoneTabs.openToday()` inside the gate, which covers a tapped alert,
  `?panel=today` and the back pill; with no map open, `today_to_map.js` sends
  `/today/` on to the map. The panel asks with no day, the server names its
  today, and the date row goes there; the panel opens scrolled to the
  regions, which start under the switches. Once tomorrow's bulletin is out a row
  leads to it. Opening the panel clears the dot. Everywhere else Today is as
  it was.
- **One script fills a panel** (`subject_panel_body.js`): the map's day, the
  kept answers, the reveals the reader set. A panel marks where its content goes with
  `data-subject-body`; `weather_panel.js` adds only what Weather alone does.
- **Weather is the Alps, then your places** (SNOW-1750). The panel opens on
  the weather page's snowfall table for the map's day. Once the reader
  follows a place, "Across the Alps" shuts to one row with its wind line,
  and **Your places** lists each followed resort, village and pin with that
  day's sky, high and new snow. They are one list, A to Z, that scrolls,
  under a reveal like the Alps' that starts open: a chevron hides all or
  nothing (Hugo, 28 Dec 2026; a reader has 25 at most and usually under
  five). Until then the first three showed, with "Show all". The order never follows the figures, so a place is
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
  stylesheets. `tests/public/test_app_tabbar.py`
  holds them together.
- Back closes a panel only where the browser has `CloseWatcher`: Chrome on
  Android from 126, Samsung Internet from 28, Firefox for Android from 149.
  An older one keeps the Back button it had. There is no fallback.

**Rejected.**

- **A Conditions tab.** Weather and avalanche danger are read separately
  and come from different people.
- **A history entry for each panel**, so that Back pops it. Three `popstate`
  listeners would re-read the address on the way (the region, the day and
  the stale-day check), and any day, resort or weather point written to the
  address while the panel was up would be lost.
- **A link to the Help page in place of the back.** It takes the reader off the
  map, and it needs a signal the first time. The back links to the longer topic
  instead.
- **Keeping Today as a tab.** Avalanche and Weather cover it between them,
  and two lists of the same bulletins would drift.
- **Help in the bar.** It is not a subject; it stays on the map's "?".
- **A tour of the five panels** (rejected with SNOW-1756, reversed by
  SNOW-1771). It was turned down as five steps to read before the map can be
  used, about panels that each carry their own help. Reversed on 28 Dec
  2026: Hugo's test for onboarding is "Does the user now understand how to
  self-serve and use the app?", and a card naming the panels did not teach
  the switches, the panel's "?", Display settings or the controls on the
  map.
- **Dropping the intro on phones.** It is the homepage, a picture of what
  Snowdesk does, and says nothing about how to use it (Hugo, 27 Dec 2026).
- **Every screen at once.** On a desktop the roundels and docked panels
  have the room a phone lacks.
