---
name: an-open-panel-inverts-its-roundel
description: Roundel open state — aria-expanded inverts a panel roundel; Saved tab ownership, saved_panel.js; not aria-pressed or data-overlay-shown
status: current
last-reviewed: 2026-12-30
---

# An open panel inverts its roundel

> Amended by SNOW-1779: four roundels are left to invert: Layers, the "?", the map key and the zoom. The Saved rail's five, its star, the Today sun, help mode and `map_roundel_overlay_state.js` are gone, so their rows below are history. A subject's tab says its panel is open with a bar of its own ([phones-get-one-bar-by-subject](phones-get-one-bar-by-subject.md)).

> Amended by [a-short-viewport-folds-saved-into-a-flyout](a-short-viewport-folds-saved-into-a-flyout.md) (SNOW-1520): each Saved tab has its own roundel in the Saved rail, so `#favourite-add-btn` is Places alone, `#trips-btn` inverts for Trips, and the rail's star (`#map-saved-star`, short viewports only) inverts while the row it opens is out (`saved_flyout.js`).

**Decision.** While a roundel's panel is open, that roundel inverts: its
ground takes the ink (`--color-text-1`) and its glyph the card colour
(`--color-card`). It flips back when the panel closes (SNOW-1516). One
block in `static/css/map.css` draws it, keyed on `[aria-expanded="true"]`
and naming the panel roundels by id:

| Roundel | Its panel | Painted by |
|---|---|---|
| `#favourite-add-btn` (the star) | Saved › Places or Trips | `saved_panel.js` |
| `#route-add-btn` | Saved › Routes | `saved_panel.js` |
| `#report-btn` (the binoculars) | the new-observation form its tap opens (SNOW-1578), any other direct report form, or Saved › Observations | `saved_panel.js` |
| `#map-custom-download-control` (the frame) | Saved › Downloads | `saved_panel.js` (SNOW-1518; `map_downloads_manager.js`, from `#map-downloads-sheet`'s `hidden`, before) |
| `#basemap-toggle` (Layers) | the layers menu | `map_basemap_picker.js` |
| `#map-help-toggle` (the "?") | the help menu, `#map-help-menu` | `map_help_menu.js` |
| `#map-legend-toggle` (Map key) | the legend card | `map_legend.js` |
| `#map-today-panel-toggle` (Today) | the Today card | `today_panel.js` |

- **`aria-expanded` is the one signal.** Every one of these already said
  "my panel is open" to a screen reader, or now does; drawing the same
  attribute keeps what is seen and what is heard in step.
- **Inside Saved the tab on show owns a roundel.** `saved_panel.js` paints
  all four Saved roundels from `current()`, so a tab switch moves the
  inversion and the three can never disagree. A direct report form
  (`data-report-direct`: the binoculars' own tap since SNOW-1578, the hold
  bar or a region's "Report what you see") is not Saved, but it is the
  binoculars' sheet, so it lights them. During the placing step before it
  no sheet is open, so they are not lit until the form opens.
  Downloads joined as a Saved tab with SNOW-1518: the frame inverts while
  Saved shows Downloads, and the star then does not.
- **One at a time.** Every panel closes the others
  (`map_overlay_exclusivity.js`), so one roundel is inverted at a time.
  `tests/js/test_map_overlay_exclusivity_surfaces.js` runs the open-A-then-B
  matrix over the roundels to hold it. Today is the one roundel panel that
  is also an object sheet, so the calendar can change its day without
  closing it. On a desktop the layers menu and legend card spare object
  sheets (`spareObjectSheets: 'wide'`), which would have left Today open,
  and inverted, beside them. Today therefore registers as a
  `roundelPanel`, which only the calendar's `spareObjectSheets: true`
  spares.
- **Every roundel glyph is an outline**, at rest and open. The star no
  longer fills while Saved is open (SNOW-1481's `.map-saved-star--filled`
  swap is gone; the filled star stays for the place sheet's save and the
  region pin), and `_icon_observation.html` is a 24-grid stroke binoculars
  in place of the filled Font Awesome one.
- **By id, not by class.** The search toggle and the sheets' overflow
  triggers carry `aria-expanded` too and are not panel roundels.
- **The zoom roundel inverts too** while its flyout is out (Hugo,
  17 Nov 2026): it opens something, so it behaves like every other
  roundel that does. Locate and 3D keep their own faces.
- While open, the capsule's inset focus ring takes the card colour, and
  `.hover-affordance` lays no wash over the inverted ground.

**What does not invert.**

- **Help mode** (`aria-pressed` on the "?", `map_help_mode.js`). Help mode
  stays on while guided sheets and panels are open, so keying the
  inversion on it would light the "?" beside whichever roundel opened the
  sheet: two at once. Help mode keeps the look it had
  (`:root[data-map-help-mode] #map-help-toggle`).
- **The coachmark tour** (`map_help.js`). It is an overlay over the whole
  map, not the "?"'s panel.
- **A drawn layer** (`data-overlay-shown`, `map_roundel_overlay_state.js`).
  "My panel is open" and "my layer is drawn" are two facts; a layer can be
  on with its panel shut. Only the first is drawn. The second stays an
  aria-label, as
  [map-controls-are-two-groups-without-an-on-map-marker](map-controls-are-two-groups-without-an-on-map-marker.md)
  left it.

**Why.** Before, only the star changed (it filled), and it filled for every
Saved tab, Routes and Observations included; Today lightened a little; and
the rest showed nothing. A reader could not tell from the map which panel
was up, or which roundel would close it. The two-capsule record dropped the
on-map ring because a lit roundel read as "selected" while it meant "layer
drawn". This brings "selected" back for the one thing it reads as: the
panel that is open.

**Consequences.**

- A new panel roundel joins the id list in `map.css` and sets
  `aria-expanded` from its panel's own state, the way the module that owns
  the panel already does for the rest.
- `tests/map/test_map_page.py` holds the block to tokens, with no hex and
  no `aria-pressed`, and the roundels to rendering `aria-expanded="false"`.
