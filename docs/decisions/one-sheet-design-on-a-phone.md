---
name: one-sheet-design-on-a-phone
description: One phone sheet mechanic for every map sheet — inset card, shared peek, content-earned half, full under the date row (--map-sheet-room)
status: current
last-reviewed: 2026-11-15
---

# One sheet design on a phone

**Decision.** Below 640px, in the installed app and in a phone browser
alike, every map sheet is one card (SNOW-1486; every sheet since
15 Nov 2026): Saved, Today, Help, New pin and the object sheets (resort,
pin, region, weather, rest zone, the route rail):

- **One card.** The same 12px inset each side (`--map-edge-inset-*`, whose
  bottom one clears the app's tab bar), the card's corners and the glass
  shadow. Every sheet that declares detents takes it; the four Saved
  sheets also pass `card=True` to `includes/_overlay_sheet.html`
  (`data-sheet-card`) for the card's behaviour below; the "?" menu
  (`#map-help-menu`) takes the same rules in `static/css/map.css`'s "One
  sheet design on a phone" block.
- **One header.** A grab handle, then the title and × on one row.
  Saved's title is **Saved items**, with its tabs on the row below and the
  + right beside them (`includes/_sheet_header.html`, `lead_template`). The
  × shows on every phone: nothing in Saved is `.app-hidden`.
- **One height rule** (Hugo, 15 Nov 2026: "The mechanic for displaying a
  sheet should be shared between every sheet, past, present, and future").
  Every detent sheet, card or object sheet, rests at the same heights:
  **peek** is one height for all (`--map-sheet-peek`, 140px); **half** fits
  the content up to half the screen and is offered only when the content
  is taller than that; **full** fits the content up to `--map-sheet-room`,
  the room from the one bottom inset up to just under the date row. A
  sheet whose content overflows therefore stands exactly as tall at full
  as every other; one whose content fits stops at its content.
  `static/js/map_sheet.js` measures the content (`heights()`,
  `reachable()`) and the date row's foot into `--map-sheet-top` (on load,
  on a resize and as a sheet opens). Saved opens at half and the Today
  card at full. Content marked `data-sheet-fit` (New pin, the report form,
  the saved confirmations) and the "?" menu are as tall as their content,
  never past the date row.
- **History.** Full was 75dvh for the cards, and the object sheets were
  flush to the foot with a peek measured to their own `data-sheet-peek`
  summary, until 15 Nov 2026: three sheets at full stood at three heights,
  and Saved ran over the date row while Today stopped under it. Hugo chose
  the inset card for every sheet.

The card is not an object sheet. `static/js/map_sheet.js` binds its
detents but marks no `data-map-sheet`, lifts no camera, and drags from the
handle and header only, so a finger on the list scrolls it. It hands its
detent only to another card, so a Saved tab switch keeps the height. A
fit sheet's handle is drawn but inert, so a typed name is never lost. Help
closes on a drag down its header, at the distance a Saved sheet closes at
(`map_help_menu.js`). From 640px nothing changes: Saved docks left under
search and the "?" menu keeps its corner.

**Why.** Each panel drew its own card, header and height: Saved filled the
screen with no title or ×, Help was flush left at half height with a
"HELP" label, and the add-a-pin form filled the screen over the pin it was
placing, with a Cancel that did what × did. Hugo's board (10 Nov 2026) put
them on one card. Half keeps the map in view; full stops under the date
row, so the day stays readable above the list. A task fits its content so the map and the pin stay visible.

**Consequences.**

- Saved at half may sit over part of the right-hand roundels in a phone
  browser; × closes it.
- An object sheet at peek shows a fixed 140px, not exactly its summary
  row; content is laid out to read at that height.
- This supersedes, for the Saved sheets, the "a roundel list declares no
  detents" rule of
  [`sheet-detents-are-phone-only.md`](sheet-detents-are-phone-only.md):
  they declare peek, half and full, as cards, and hide no roundel.
- A new phone sheet declares detents and so inherits the shared heights;
  it sets no height of its own (`tests/public/test_app_tabbar.py` fails one
  that does). One that is not a thing tapped on the map also passes
  `card=True` and marks its forms `data-sheet-fit`.
