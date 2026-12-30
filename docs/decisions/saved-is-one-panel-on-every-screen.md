---
name: saved-is-one-panel-on-every-screen
description: Saved panel — Places · Routes · Trips · Observations · Downloads, saved_panel.js, pwaDownloadsSheet, docked left, "Saved" header
status: current
last-reviewed: 2026-12-30
---

# Saved is one panel on every screen

> Amended by SNOW-1779: the Saved rail, its flyout, the Saved lists' roundels and the icon tabs (`_saved_tabs.html`, `saved_choices`) are gone. The Saved tab is the way in, and a tap on Observations opens the list.

> Amended by [one-navigation-laid-out-by-css](one-navigation-laid-out-by-css.md) (SNOW-1774): beside the sidebar Saved opens on its five named rows, as on a phone, and the rail and the icon tabs are not drawn.

> Amended by [an-open-panel-inverts-its-roundel](an-open-panel-inverts-its-roundel.md) (SNOW-1516): the star no longer fills while Saved is open. The roundel for the Saved tab on show inverts instead: the star for Places and Trips, Routes for Routes, the binoculars for Observations, and since SNOW-1518 the frame for Downloads.
>
> Amended by SNOW-1518: Downloads is the fifth tab, the header reads the star and "Saved" on every screen, and a visitor sees all five tabs.
>
> Amended by [a-short-viewport-folds-saved-into-a-flyout](a-short-viewport-folds-saved-into-a-flyout.md) (SNOW-1520): the star no longer opens Saved. Each tab has its own roundel in the Saved rail, in the tabs' order, and opens Saved at that tab (`openAt`); on a viewport 600px high or less one star folds them into a row. Below, "the star" is history; where it says the star opens Saved, read the rail.

> Amended by SNOW-1578: the binoculars (`#report-btn`) no longer open Saved › Observations. Their tap starts a new observation, as SNOW-1481 had it: the placing step, then the form, wherever the map is, filed for no trip. They are the one Saved roundel that opens no tab. The list is reached from the Saved tabs, the app's Saved tab and `?panel=reports`. The bullet and the Why below say so.

> Amended by [phones-get-one-bar-by-subject](phones-get-one-bar-by-subject.md) (SNOW-1752; every screen since SNOW-1778): Saved opens on five named rows (`#subject-saved-sheet`). A row opens one of the sheets below, whose icon tabs are hidden there and replaced by a way back.

> Amended by [a-guests-saves-live-on-the-device](a-guests-saves-live-on-the-device.md) (SNOW-1760): signed out, Places lists what the visitor has saved on this device, with its +, and no longer asks them to sign in.

**Decision.** Outside the installed phone app, the star roundel
(`#favourite-add-btn`) opens the same **Saved** panel the app's Saved tab
does: Places · Routes · Trips · Observations · Downloads, with a +
(SNOW-1481; Downloads since SNOW-1518).

- **One controller.** `static/js/saved_panel.js` (`window.pwaSavedPanel`)
  owns Saved: the five sheets (favourites, routes, trips, report and
  downloads), the tab last used for the session (Places at first, signed in
  or out since SNOW-1518), the `saved-tab` radios and `data-saved-go`. It
  owns the star's click, and sets `aria-expanded` on the roundel for the tab
  on show (SNOW-1516); `static/css/map.css` then inverts that roundel.
  `phone_tabs.js` and `map_panel_trail.js` call it. `switchTo(choice)` with Saved
  shut opens it on that tab, which is how every way into Downloads from
  outside Saved arrives.
- **One header** (SNOW-1518). The star and **Saved** with the × on one row,
  the glyph and title at the size the other panels' are (22px in a 26px
  box, `text-lg font-semibold`), then the Saved tabs and the + (the Trips
  route picker on Trips; the + and a "…" holding Copy report on Downloads)
  on the row below, on a desktop, in a phone browser and in the app alike.
  A Saved sheet's context line, section label and add-button foot are
  hidden on every screen; Downloads keeps its budget meter and its foot
  ("Download a region" and "Download an area" left it on 18 Nov 2026,
  Hugo: the + frames an area and a region downloads from its own sheet;
  Sync all left it on 19 Nov 2026, so the budget is all it holds). From SNOW-1486 until
  SNOW-1518 a phone titled the panel **Saved items** and a desktop drew no
  title at all.
- **A tab switch never shrinks the sheet** (Hugo, 18 Nov 2026). The
  tallest height Saved has stood at since it opened is the next tab's
  `min-height` (`saved_panel.js`, capped at the sheet's own max-height),
  so a tab with less to show leaves empty card under it, on a phone and a
  desktop alike. Closing Saved, a drag, a step of the handle or a change
  of width lets it go.
- **Downloads is the fifth tab** (SNOW-1518). `#map-downloads-sheet` is a
  Saved sheet like the other four (`side="left"`, `detents="peek,half,full"`,
  `initial="half"`, `card=True`), attached through `MapSheet.attach`, and
  `window.pwaDownloadsSheet` (`{open, close, isOpen}`) is what
  `saved_panel.js` switches to. `window.pwaDownloadsManager` keeps the
  operations other modules call (`refresh`, `sync`, the frame roundel's
  `toggle`). The frame roundel (`#map-custom-download-control`), the layers
  menu's Downloads row, the account menu's Downloads link, the restore
  notice's "Show downloads", `?downloads=open` and `?panel=downloads` all
  open Saved › Downloads through `switchTo('downloads')`. In the installed
  app, which hides the frame roundel, the Saved tab reaches it. The + on
  Downloads starts "Download a custom area", the sheet's one add.
- **Downloads needs no connection.** Its list, an area's details, Remove
  and Sync read what the device holds (IndexedDB and Cache Storage, the
  cached `regions.geojson` for names), and a switch to it makes no request,
  so the tab works from the cached map page with no signal. Only starting a
  new download needs one: the + is disabled offline. The other four tabs stay online-only.
- **Every reader sees five tabs** (SNOW-1518). Signed out, Places, Routes,
  Trips and Observations each ask the visitor to sign in (Trips'
  `_trips_surface.html` renders for every reader and `trips_panel.js`
  requests nothing signed out), and Downloads lists the device's areas, as
  the downloads panel always did for a visitor.
- **Where it opens.** On a desktop Saved docks left under search
  (`side="left"`). On a phone, app or browser, it is the one sheet card at
  half or full since SNOW-1486
  ([`one-sheet-design-on-a-phone.md`](one-sheet-design-on-a-phone.md)); it
  was a ¾ slide-up with no detents in a browser and full height in the
  app before.
- **One list for Places.** The favourites sheet always lists
  `favourites:places`. The pins-only `favourites:list` is retired, and with
  it the cached paint of that list: offline, Places says it couldn't be
  loaded, as Today does.
- **The binoculars start a new observation** (SNOW-1578). One tap,
  with the roundel not lit, closes Saved if it is open and calls
  `window.pwaReportSheet.openForm()` with no options (`saved_panel.js`):
  the placing step (Place pin, then Add observation), then the form,
  wherever the map is, filed for no trip. A tap on the lit roundel closes
  what lit it. A visitor who cannot report gets Saved › Observations and
  its sign-in or verify-email prompt, as the hold bar's Report gives them.
  The reader's past observations stay in Saved › Observations, reached
  from the Saved tabs, the app's Saved tab and `?panel=reports`; the
  list's + starts one too. SNOW-1481 had the binoculars open the form
  directly, SNOW-1515 had them open the list instead, and SNOW-1578
  reversed that. The binoculars, the hold bar's Report and a region's
  "Report what you see" open the form directly (`report.js`), in a sheet
  marked `data-report-direct` so Saved does not count it as Saved ›
  Observations.

**Why.** The app's Saved put the reader's places, routes, trips and
observations in one place, and a desktop or phone-browser reader had four
roundels for the same lists, one of them (pins) a subset of what Places now
shows. One panel everywhere means one thing to learn. Docking left breaks
"a surface opens beside its trigger"
([`a-panel-opens-beside-what-opened-it.md`](a-panel-opens-beside-what-opened-it.md));
Hugo chose it so Saved sits in the column that holds the reader's own
things on a desktop, where the app's Saved sits on a phone. SNOW-1481 made
the binoculars start a report in one tap, on the grounds that a report is
what that roundel is for. SNOW-1515 reversed that: the binoculars opened the
reader's own reports, which started a report in one more tap. SNOW-1578
reversed it again (Hugo, 28 Nov 2026: "Adding an observation is an action
that should be as simple as possible. The fact you are on a route is
incidental."): out on the hill, logging what you saw is the one thing
the binoculars are for, and it has nothing to do with the route or trip
the reader is on. The trade is that a desktop has no one-tap roundel to
the list of past observations: it is Saved, then the Observations tab.
SNOW-1518 made Downloads a tab because the downloads are the reader's own
things too: a separate panel on the right was one more place to learn, and
in the installed app, which hides the frame roundel, it was reachable only
through the layers menu. One header everywhere ("Saved", not "Saved items"
on a phone and nothing on a desktop) reads the same as every other panel's
since SNOW-1523. A visitor sees all five tabs so the panel does not change
shape on signing in.

**Consequences.**

- The sun and route roundels still open their own sheets (Today, and the
  routes sheet, which now shows the Saved tabs); removing them is SNOW-1484.
- The star carries no `data-overlay-shown`: Saved is five lists and no one
  layer (`map_roundel_overlay_state.js`). The frame roundel keeps its own,
  for the downloaded-areas layer.
- The frame roundel stays beside the star for now; SNOW-1520 decides the
  roundels. (It did: one roundel per tab, the frame the last.)
- Five icon tabs and a + (and on Downloads a "…") share the row under the
  title. The checked tab names itself only when the row has room; otherwise
  the accent fill marks it, its name stays the radio's accessible name, and
  the options narrow so nothing overflows (SNOW-1518: `saved_panel.js`
  measures the row and marks it `data-tabs-tight`, and `map.css` hides the
  name).
- A new Saved list joins in four places: `SAVED_SHEET_IDS` and `CHOICES`
  in `saved_panel.js` (with its `controllerFor` bridge), the `saved_choices`
  tag that `_saved_tabs.html` and the Saved rail loop over (SNOW-1520), its
  roundel's configuration in `_map_saved_rail.html`, and its surface's
  `_overlay_sheet.html` include (`detents="peek,half,full"`,
  `initial="half"`, `card=True`).
