---
name: a-short-viewport-folds-saved-into-a-flyout
description: Saved rail — a roundel per Saved tab down the map's left, saved_choices, openAt; saved_flyout.js star and row at max-height 600px
status: historical
last-reviewed: 2026-12-30
---

# A short viewport folds Saved into a flyout

> **Superseded by [one-navigation-laid-out-by-css](one-navigation-laid-out-by-css.md), and removed by SNOW-1779.** The Saved rail, its star and `saved_flyout.js` are gone: the Saved tab opens the five lists from named rows on every screen. So are the icon tabs and the `saved_choices` tag. `openAt` stands.

**Decision.** Off the installed app, the map gives each kind in Saved its
own roundel, in the **Saved rail** (`#map-saved-rail`,
`apps/map/templates/public/partials/_map_saved_rail.html`, SNOW-1520):
Places, Routes, Trips, Observations, Downloads, top to bottom, in the order
the Saved tabs run left to right. Where the five fit, that column is all
there is; there is no star. On a viewport too short for them, one star
replaces them and opens them as a horizontal row: the **Saved flyout**.

- **One list, one order.** The `saved_choices` tag
  (`apps/public/templatetags/components.py`) returns the five kinds with
  their labels and glyphs. `includes/_saved_tabs.html` and the rail both
  loop over it, so a reader is never offered a roundel for a tab Saved does
  not show them, or the two in a different order. Every reader is offered
  all five (SNOW-1518).
- **Each roundel opens its tab.** The roundels carry `data-saved-choice`.
  `static/js/saved_panel.js` owns their taps: `openAt(choice)` opens Saved
  at that tab, or switches to it in place when Saved is open on another, and
  a tap on the inverted roundel closes Saved (or the direct report form the
  binoculars light). `favourites.js`, `routes.js`, `report.js` and
  `map_custom_download.js` bind no click on their roundels, so no two
  handlers compete for one tap. The ids the old roundels had
  (`#favourite-add-btn`, `#route-add-btn`, `#report-btn`,
  `#map-custom-download-control`) moved onto the rail with their
  configuration; Trips is `#trips-btn`. Places wears the mountain, as its
  tab does.
- **The tab on show inverts its roundel**
  ([an-open-panel-inverts-its-roundel](an-open-panel-inverts-its-roundel.md)).
  One per tab now, so the inversion moves with every tab switch.
- **Where it sits.** On a desktop the rail is a column down the map's left
  under search, on the shelf a route panel and a selection sheet hang from,
  and a Saved card docks beside it (`map_overlay_bounds.js` measures the
  rail). A route panel stands one roundel and a gap in from the left. On a
  phone the column hangs under the date, and the Saved card rises over it;
  its × closes it. The five are one glass capsule, the right-hand column's
  own (`.map-control-group`): the same size, hairlines and tokens.
- **The threshold is a height of 600px.** `static/js/saved_flyout.js`
  watches `matchMedia('(max-height: 600px)')`, so a viewport exactly 600px
  high folds, and sets `data-saved-mode="rail|flyout"`. In flyout mode the
  star's `aria-expanded` is the row's open state (and so inverts the star);
  a choice opens its tab and folds the row; the star, a tap outside, Escape
  or another overlay opening folds it (it registers with
  `window.pwaMapOverlays` as `saved-flyout`, the way `#map-zoom-flyout`
  does). Opening the row over an open Saved closes nothing, so the row can
  switch its tab. From 640px wide the folded star stands in the top row
  beside the search pill, because a viewport that short has no shelf to
  spare under it; below 640px it keeps the shelf under the date.
- **The "yours" capsule and its chevron are gone**, with
  `static/js/map_controls_collapse.js`. The right-hand column is the map
  capsule alone.

**Why.** The star opened Saved, but Routes and the binoculars sat apart,
Trips and Downloads had no roundel of their own, the order of the roundels
did not match the order of the tabs, and a chevron folded some of them
away. One roundel per tab makes the rail and the tabs one map of the same
five things, and the inversion says which is open. A column of five 40px
roundels needs about 200px under search; below a height of 600px that
column starts to run into the bottom-left stack, so it folds behind the
one icon Saved already uses for the group (Hugo, 16 Nov 2026).

**Consequences.**

- A new Saved kind joins `_SAVED_CHOICES` in `components.py` and appears as
  a tab and a roundel at once; its roundel's configuration goes in the
  rail partial, and its controller in `saved_panel.js`'s `controllerFor`.
- `map_sheet.js`'s `SAVED_ROUNDELS` is `[data-saved-choice], #map-saved-star`,
  so no Saved sheet reads a rail tap as one outside it.
- The installed phone app hides the rail; its Saved tab opens the same
  panel ([the-installed-phone-app-has-a-tab-bar](the-installed-phone-app-has-a-tab-bar.md)).
- On a phone the right-hand column keeps the height the chevron under it
  gave it, so a peeking sheet still cuts none of it.
- The help tour rings Saved as one step and help mode has a card per
  roundel and the star. On a short viewport the tour's Saved step opens the
  star's row of five and rings it, folding it again as the step is left
  (`show-saved` in `map_help.js`, answered by `saved_flyout.js`; SNOW-1525).
  In the installed app the step rings the Saved tab.
