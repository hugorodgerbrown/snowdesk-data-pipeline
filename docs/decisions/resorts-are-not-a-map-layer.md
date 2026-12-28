---
name: resorts-are-not-a-map-layer
description: No Resorts switch; resorts-pin draws saved resorts and the one picked (resortsDrawnFilter, selectedResortSlug, ensureResortsFeed)
status: current
last-reviewed: 2026-12-28
---

# Resorts are not a map layer

**Decision (Hugo, 15 Nov 2026; SNOW-1504).** The Layers menu has no
Resorts switch, and the map draws no resort a reader has not asked for.
Two kinds of resort are drawn, at every zoom:

- **A saved (pinned) resort** is a blue dot, shown while **Places** is on.
  It opens its sheet when tapped. Until 28 Dec 2026 it had no switch (below).
- **The one resort the reader asked for** — a search pick, a region's
  "Resorts in this region", the resort page's "See on the map", or a
  tapped dot — is a single pin while its sheet is open. Closing the sheet,
  or opening another place, removes it, unless it is saved.

The legend loses its "Resort" row and keeps "Pinned". This supersedes
[resorts-appear-from-z8](resorts-appear-from-z8.md).

## Why

- **Search finds any resort.** A reader who wants Verbier types it; the
  dots were never how anyone found a resort.
- **Nobody scans the map for resort names.** The map is for reading
  danger across regions; a field of black dots adds nothing to that.
- **The layer will not scale.** Switzerland's 213 resorts were already
  too many below z8. Austria, Italy and France take it towards ~500.
- **What a reader saved, they want to see.** So Places is on by default.

## Places switches saved resorts too

**Hugo, 28 Dec 2026.** "There is also no way to turn off saved places." The
Places switch hid the dropped pins and left the saved resorts, which reads as
a switch that half works. It now draws or hides both, on every screen. A
reader who had it off stops seeing their saved resorts until they turn it on.
The resort asked for is still drawn while its sheet is open, and starring a
resort turns Places on, as saving a pin does.

## How it is built

- `resorts-pin` and `resorts-label` (`static/js/map.js`) stay, always
  visible, and share one filter, `resortsDrawnFilter()`: the slug is in
  `favouritedResortIds` with Places on, or equals `selectedResortSlug`.
  `applyResortPinFilter` sets it on both layers with the blue paint and
  re-projects the weather symbols. `resorts-label` keeps its z10
  `minzoom`; `RESORT_PIN_MIN_ZOOM` is gone.
- `openResortSheet` sets `selectedResortSlug` and draws the pin before the
  place sheet opens. The sheet dispatches `snowdesk:place-sheet-changed`
  on every open (`{kind, id}`) and every close by any route (`null`), and
  map.js clears the slug unless the detail is that resort.
- `ensureResortsFeed` reads `/api/resorts.geojson` once and installs the
  source. `openResort` awaits it; so does the reader having a saved
  resort, which the boot reads the favourites feed for even with the
  favourites overlay off.
- `resortsDrawnNow` narrows `markResortPins` to the drawn set, so a
  weather symbol steps aside only for a drawn dot.
- The overlay plumbing goes: the two Resorts rows, `OVERLAY_STORAGE_KEY`
  and `OVERLAY_LAYERS` `resorts`, the `overlayState` seeds, the boot
  restore, the picker's branches, `snowdesk:resorts-hidden`, the
  sync-status dot and the layer explainer's Resorts sheet. A stored
  `snowdesk.map.overlay.resorts` is never read again, so someone who had
  the switch on sees the map without resorts on their next visit.

## Not changing

Resort data, `/api/resorts.geojson`, resort pages and sheets, the region
sheet's "Resorts in this region", search, the Today panel, favourites,
offline downloads of resort sheets, the `sw.js` precache, the data feed,
the staff resort editor (`map_edit_resorts.js`, its own layer) and the
"Find a resort" walkthrough.
