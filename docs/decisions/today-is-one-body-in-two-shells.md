---
name: today-is-one-body-in-two-shells
description: Today page and map Today card share one body (build_today_body, _today_body.html, today_panel.js); cards fold (details)
status: current
last-reviewed: 2026-12-30
---

# Today is one body in two shells

> Amended by SNOW-1779: the map's Today card is gone (`today_panel.js`, `#today-sheet`, the sun), so the Today page is the one shell. The body is still built apart from the page. `public:today_sheet_partial` and its templates answer for one more release, for a map left open across the deploy, then go. `?panel=today` and a tapped alert open Avalanche. Below, the card is history.

## Decision

**The Today page and the map's Today card show the same cards, built once
and drawn by one body** (SNOW-1507, Hugo, 15 Nov 2026), on the pattern of
[`the-sheet-is-the-page`](the-sheet-is-the-page.md).

| | |
|---|---|
| Builder | `apps.public.today_body.build_today_body(user, as_of, choice)` → `TodayBody` |
| Body | `public/partials/_today_body.html`; each card `includes/_today_card.html` |
| Page | `public/today.html` (`public:today`, `public:today_as_of`) |
| Card | `public/partials/_today_sheet_body.html` (`public:today_sheet_partial`, `/partials/today/`), in `#today-sheet` (`public/partials/_today_surface.html`, `static/js/today_panel.js`) |

- **The page keeps its frame**: the another-day strip, the Today · Tomorrow
  switch and the title. **The map's date row is the card's day**: the card
  shows the day the date row shows, and follows it while open.
- **Opening the card moves the date row to today** (Hugo, 1 Dec 2026; until
  then the alert's day, which was tomorrow once its bulletin was out). The
  card asks for the fragment with no `?d`; the server answers today and
  names it in `HX-Trigger` (`snowdesk:today-shown`); the card then
  dispatches `snowdesk:scrub-to`. A `?d=` for today or tomorrow reads as
  `/today/?day=today` and `/today/?day=next` do; any other day as
  `/today/<day>/`. **Closing never moves the map**: it stays on the day the
  cards were showing. A back pill reopens the card on the map's day as it
  stands.
- **The title names the cards' day, and picks it** (Hugo, 1 Dec 2026, so a
  card left open overnight says which day it shows): "Today Tue 1 Dec",
  "Tomorrow Wed 2 Dec", "Yesterday Mon 30 Nov", or the date alone, on one
  line so the peek keeps every sheet's height. Once tomorrow's bulletin is
  out, on today or tomorrow, the title is a dropdown of both days
  (`includes/_overflow_menu.html` with `trigger_template`), whose items move
  the date row. Each body carries its title (`alert_views._day_head`,
  `<template data-today-head>`), so it changes with the cards. "Today ·
  <tomorrow's date>" and Today | Tomorrow tabs were tried and turned down.
  A card whose cards landed on an earlier day reloads on the new today when
  its tab comes back or at the minute's check.
- **Over the map (`in_map`) only the card's link changes**: it carries
  `data-panel-open="region"`, so `map_panel_trail.js` opens the region's
  sheet in place with a back pill naming Today. A trip's card still opens
  the trip page, and the provider's link stays. Since 17 Nov 2026 (Hugo)
  the link is the card's header (danger tile, name, level and a chevron);
  the "Open on the map" and "Open the trip" buttons are gone.
- **A tab panel.** In the installed phone app Today is a tab panel beside
  Saved and Help (the first bar, gone since SNOW-1778): the tabs change places in place, and
  Map, the × or a drag below its one detent close it. Off the map the Today
  tab links to `/map/?panel=today`. On the web the date row's sun opens the
  same card, docked left from 640px as Saved is. On a phone the card stands
  from just under the date row down to the tab bar: the shared card's
  full, whose top Saved's full shares (`static/css/map.css`, "One sheet
  design on a phone"). It set its own top until 15 Nov 2026, when the
  shared full, then 75dvh, became the room under the date row.
- **Rendered for every reader.** Signed out the fragment returns 200 with
  the page's sign-in prompt; its Sign in comes back to `/map/?panel=today`.
- **A tapped alert.** `sw.js`'s `notificationclick`, for a target on
  `/today/`, focuses an open `/map/` window and posts it
  `{type: 'open-today'}`; with no map open it opens the target as before.
- **The alert dot** clears when either container opens:
  `static/js/today_seen.js` (`window.pwaTodaySeen`) is the one read and
  write of `snowdesk:alerts-seen`.

**On the map since SNOW-1778** (SNOW-1754 behind a flag) Today has no tab,
sun or menu row: Avalanche lists the reader's regions, and an alert opens
that panel in place of either shell (SNOW-1751,
[`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md)).

## Why

From the app's Today tab, a tap loaded the Today page: a new page between
Map, Today and Saved, where Saved opened over the map. Hugo asked for
Today to open like Saved, without leaving the map. The old Today panel
behind the sun (a snapshot of pinned regions' danger and resorts'
weather, [`today-is-its-own-panel`](today-is-its-own-panel.md)) said less
than the page, and two surfaces named Today drifted; one body cannot.

## Consequences

- **A fact about a Today card is added to `_today_card.html`** (built in
  `_card`), never to the page or the card alone.
- So the snow strip (SNOW-1574, `includes/_snow_strip.html`, built by
  `apps.weather.services.snow_strip.build_snow_strip`) shows in both
  containers at once. It is built before `_card`'s early return, so a card
  still waiting for its bulletin has it too, and `build_today_body` reads
  every card's centroid `Weather` rows in one query (`_snow_rows`), so the
  strip costs one query however many cards there are. Its window is the
  real today's, not the shown day's.
- Retired with the old panel: `favourites:today`,
  `favourites/partials/_today.html`, `build_today`, `TodayRegion`,
  `TodayResort` and `window.pwaTodayPanel.toToday`. Places keeps
  `TodayPin`.
- `?panel=today` opens the Today card, no longer Saved → Places.
- The calendar spares the card as it spares the object sheets
  (`window.pwaMapOverlays`, `objectSheet: true`), because picking a day is
  how the card changes day.
- Supersedes [`today-is-its-own-panel`](today-is-its-own-panel.md), and
  amends [`the-installed-phone-app-has-a-tab-bar`](the-installed-phone-app-has-a-tab-bar.md).

## Folding the cards (SNOW-1577, 29 Nov 2026)

With several followed places Today was a long scroll: each card ran to
about 385 px. Hugo chose, from three mockups, to let the cards fold.

- **More than one card folds; one card is always open.** `_today_card.html`
  takes `card_count` from `_today_body.html`. Above one, each card is a
  native `<details>` whose `<summary>` is the header (danger tile, name,
  level and trend) with the expand chevron. It counts cards, not places, so
  a trip across two regions draws two cards and they fold (Hugo, 29 Nov).
- **Folded every visit, nothing remembered.** The page renders afresh on
  each load and `today_panel.js` fetches the body on each open, so the cards
  always start folded. No script and no storage: Hugo chose this over
  remembering each card per device (27 Nov).
- **Folds are independent.** Opening one card never folds another.
- **The link onward is the card's last row**, "Open <place> on the map ›" or
  "Open trip ›". Until then the header was the link (17 Nov); the header now
  folds the card.
- **The sheet fits the cards, grows as one opens and never shrinks on a
  fold** (Hugo, 29 Nov: "Show to content, then open a card and it resizes.
  Close the same card and it stays tall"), so it does not hop up and down.
  This is the shared sheet mechanic's, not Today's: `map_sheet.js` re-fits on
  any `<details>` toggle inside a sheet (a toggle changes no child list and,
  in a nested scroller, no child's box, so no observer saw it), and after one
  a re-fit may grow the sheet but not shrink it. New content, a close or the
  next open fits afresh.
