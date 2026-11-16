---
name: saved-is-one-panel-on-every-screen
description: Saved panel on every screen — star opens Places · Routes · Trips · Observations, saved_panel.js, docked left, binoculars open Observations
status: current
last-reviewed: 2026-11-16
---

# Saved is one panel on every screen

> Amended by [an-open-panel-inverts-its-roundel](an-open-panel-inverts-its-roundel.md) (SNOW-1516): the star no longer fills while Saved is open. The roundel for the Saved tab on show inverts instead: the star for Places and Trips, Routes for Routes, the binoculars for Observations.

**Decision.** Outside the installed phone app, the star roundel
(`#favourite-add-btn`) opens the same **Saved** panel the app's Saved tab
does: Places · Routes · Trips · Observations, with a + (SNOW-1481).

- **One controller.** `static/js/saved_panel.js` (`window.pwaSavedPanel`)
  owns Saved: the four sheets (favourites, routes, trips, report), the tab
  last used for the session (Places at first; Places always for a visitor,
  whose sheet asks them to sign in), the `saved-tab` radios and
  `data-saved-go`. It owns the star's click, and sets `aria-expanded` on the
  roundel for the tab on show (SNOW-1516); `static/css/map.css` then
  inverts that roundel. `app_tabbar.js` calls it for its Saved tab.
- **One header.** The Saved tabs, the + and the Trips route picker draw on
  every screen. A Saved sheet's context line, section label and add-button
  foot are hidden on every screen. Since SNOW-1486 the × shows on every
  screen too, and a phone titles the panel **Saved items**.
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
- **The binoculars open Saved › Observations** (SNOW-1515). One tap
  opens the reader's own reports, and the list's + starts a report; a
  visitor who cannot report gets the list's sign-in or verify-email
  prompt. SNOW-1481 had the binoculars open the report form directly;
  SNOW-1515 reversed that. The hold bar's Report and a region's "Report what you
  see" still open the form directly (`report.js`), in a sheet marked
  `data-report-direct` so Saved does not count it as Saved › Observations.

**Why.** The app's Saved put the reader's places, routes, trips and
observations in one place, and a desktop or phone-browser reader had four
roundels for the same lists, one of them (pins) a subset of what Places now
shows. One panel everywhere means one thing to learn. Docking left breaks
"a surface opens beside its trigger"
([`a-panel-opens-beside-what-opened-it.md`](a-panel-opens-beside-what-opened-it.md));
Hugo chose it so Saved sits in the column that holds the reader's own
things on a desktop, where the app's Saved sits on a phone. SNOW-1481 made
the binoculars start a report in one tap, on the grounds that a report is
what that roundel is for. SNOW-1515 reversed that: the binoculars open the
reader's own reports, which start a report in one more tap, and holding the
map or a region's "Report what you see" stay the direct ways to the form.

**Consequences.**

- The sun and route roundels still open their own sheets (Today, and the
  routes sheet, which now shows the Saved tabs); removing them is SNOW-1484.
- The star carries no `data-overlay-shown`: Saved is four lists and no one
  layer (`map_roundel_overlay_state.js`).
- A new Saved list joins in three places: `SAVED_SHEET_IDS` in
  `saved_panel.js`, `_saved_tabs.html`, and its surface's
  `_overlay_sheet.html` include (`detents="half,full"`, `card=True`).
