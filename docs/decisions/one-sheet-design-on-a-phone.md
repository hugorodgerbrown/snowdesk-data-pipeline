---
name: one-sheet-design-on-a-phone
description: One phone card for every map sheet — shared peek, fitted half, full under the date row, × closes; one object-sheet header; opens at half
status: current
last-reviewed: 2026-11-29
---

# One sheet design on a phone

**Decision.** Below 640px, in the installed app and in a phone browser
alike, every map sheet is one card (SNOW-1486; every sheet since
15 Nov 2026): Saved, Today, Help, Layers, Map key, New pin and the object
sheets (resort, pin, region, weather, rest zone, the route rail):

- **One card.** The same 12px inset each side (`--map-edge-inset-*`, whose
  bottom one clears the app's tab bar), the card's corners and the glass
  shadow. Every sheet that declares detents takes it; the five Saved
  sheets (Downloads since SNOW-1518) also pass `card=True` to `includes/_overlay_sheet.html`
  (`data-sheet-card`) for the card's behaviour below; the "?" menu
  (`#map-help-menu`), the layers menu (`#basemap-menu`) and the map key
  (`#map-legend-card`) take the same rules in `static/css/map.css`'s "One
  sheet design on a phone" block, fixed to the viewport (SNOW-1517).
  `positionMenu()` in `static/js/map_basemap_picker.js` writes nothing on
  a phone, as `static/js/map_overlay_bounds.js` writes nothing for a
  sheet.
- **The subject panels too** (SNOW-1754, `phone_tabs`): Avalanche,
  Weather, Terrain and Routes are cards that open at half
  ([`phones-get-one-bar-by-subject.md`](phones-get-one-bar-by-subject.md)).
- **One header.** A grab handle, then the title and × on one row.
  Saved's is the star and **Saved** (SNOW-1518; **Saved items** before),
  with its tabs on the row below and the + right beside them
  (`includes/_sheet_header.html`, `lead_template`), the same from 640px.
  The × shows on every phone: nothing in Saved is `.app-hidden`.
- **One object-sheet header** (SNOW-1524). Every sheet opened by a tap
  on the map — region, resort, saved pin, your location, weather point,
  rest zone and the route panel — draws the same header. Its top row is
  a 28px tile with the object's glyph (the region's danger tile, a weather
  point's condition symbol, otherwise `includes/_resort_tile.html` with
  the kind's glyph; both tiles' `size="sm"`), the kind label
  (`data-testid="sheet-kind"`), at most one action and then the ×; under
  it, at the sheet's full width, the name as an `h2`. Until 26 Nov 2026 the name sat in the top row between a 36px
  tile and the controls, where a long SAC route name had about 225px of
  a 400px panel and wrapped to three lines (Hugo: "very squashed up").
  The row is 28px tall (`h-7`; the 44px controls overhang it) so the name
  ends inside the peek. On 27 Nov 2026 (Hugo: "more room to breathe at
  the top … do we need that line?") the name block gained an 8px gap and
  the peek grew to 92px; the region, resort, place and weather sheets
  dropped their detail line for a small country flag at the end of the
  kind row (`includes/_country_flag.html`), and a region no provider rates
  says so with a "Not forecast" chip beside its name. The route edit panel takes the same
  shape. One action is a bare icon; two or more are one "…" menu
  (`includes/_overflow_menu.html`, design rule 5). So the region's pin and
  download roundels became its menu's Save and Download, beside a Share
  that hands over the region's evergreen page (`share_url`,
  `apps/map/region_sheet.py`; Hugo, 16 Nov 2026: the page that always shows
  the latest bulletin, whatever day the map is on), and the route's
  "Centre on route" bullseye leads its menu, for every route. Only two
  sheets keep a detail line under the name: a rest zone's kind and
  canton, and a route's figures. The tile is the object
  sheets' own size, not the 22px-in-26px glyph of a roundel panel's
  `_sheet_header.html` (SNOW-1523): a tile says what was tapped, where a
  panel's glyph names the roundel that opened it.
- **Object sheets open at half** (SNOW-1524; Hugo, 16 Nov 2026: a tap
  must show something worth having). Region, resort, saved pin, your
  location, weather and rest zone declare `initial="half"`, as the route
  panel already did; region, saved pin, weather and rest zone opened at
  peek until then. Mid is set per kind by where the content marks
  `data-sheet-half` (a weather point's under its week, a rest zone's
  under its period and restriction, a saved pin's under its weather; a
  region marks none, so its mid is the bulletin's top up to half the
  screen). Peek and full are every sheet's. From half the handle steps to
  full, then peek, then half again.
- **One height rule** (Hugo, 15 Nov 2026: "The mechanic for displaying a
  sheet should be shared between every sheet, past, present, and future").
  Every detent sheet, card or object sheet, rests at the same heights:
  **peek** is one height for all (`--map-sheet-peek`, 92px: the grab
  handle and the title row, nothing more); **half** fits
  the content up to half the screen and is offered only when the content
  is taller than that; **full** fits the content up to `--map-sheet-room`,
  the room from the one bottom inset up to just under the date row. A
  sheet whose content overflows therefore stands exactly as tall at full
  as every other; one whose content fits stops at its content.
  `static/js/map_sheet.js` measures the content (`heights()`,
  `reachable()`) and the date row's foot into `--map-sheet-top` (on load,
  on a resize and as a sheet opens). Saved opens at half and the Today
  card at full. Saved › Downloads opens at full too, from a tab switch as
  well (`initial_wins`, `data-detent-initial-wins`; Hugo, 19 Nov 2026: at
  half its rows sat scrolled under the foot), so it stands as tall as its
  content, up to the room under the date row. Content marked `data-sheet-fit` (New pin, the report form,
  the saved confirmations), the "?" menu, the layers menu and the map key
  are as tall as their content, never past the date row.
- **× closes every roundel panel** (SNOW-1517). Saved, Help, Layers, Map
  key and downloads (a Saved tab since SNOW-1518) are roundel panels; Layers and Map key have no detents
  and no handle (design rule 6). At half and full height the card covers
  the roundel column, the opening roundel included, so its × is the way
  out; Escape and a tap outside still close a panel that had them. The map
  key's × hands focus back to the (i), or in the installed app, which
  hides it, to Help. SNOW-1517 drew it and Layers' × on a phone only;
  SNOW-1523 gave both the shared panel header (`_sheet_header.html`:
  glyph, name, ×) at every width, the map key's as
  `data-action="legend-close"`, Layers' as `data-action="layers-close"`. At Saved's peek
  the roundels stay tappable. On a desktop a second tap on the roundel
  closes its panel; Today keeps its re-tap on a phone too, because its sun
  sits in the date row. To cover the right-hand column the map key's open
  cluster (`.map-legend`) rises to `--z-popup`: the card sits inside it
  and a child's z-index orders it only within its parent.
- **A switch swaps in place** (Hugo, 16 Nov 2026). A sheet opening as
  another closes, whatever the two kinds, starts at the height the other
  stood at: an object sheet through its hand-over, a card by holding that
  height (`holdCard` in `static/js/map_sheet.js`) until its body lands.
  Then it moves once to its own fit. A card's body has landed when nothing
  is on its way: no HTMX request from inside it in flight, and no
  `data-sheet-loading` line left (Today's, filled by a plain fetch). A
  body painted on the way in, such as a visitor's sign-in prompt or an
  empty list, lets go on the next frame; a failed request lets go as a
  landed one does. A timer lets go only of a body that never comes (5
  seconds, `HOLD_MS`, shared by both kinds), and warns in the console when
  it does; `tests/js/test_map_sheet_card_landing.js` opens every card
  sheet signed in and out and fails if one reaches it. At 800ms, a slow
  Today fetch on staging let the card fall to its loading line and grow
  again; waiting for "the first change to the content" instead left a
  signed-out Saved, whose body is painted at once, standing until the
  timer. Only a first open rises
  (`data-tab-open`); a tab switch does not. Before this, a card opened at
  the fit of its loading line, so a switch shrank and grew back, and Help
  and Saved rose a second time, which read as the sheet closing and
  reopening.
- **The "?" card takes over too, and peek drops in place** (staging, 16 Nov
  2026). The "?" menu has no detents, so a tab switch into it calls
  `MapSheet.takeOver`, from a tab's panel or from any object sheet (a
  region or resort at peek, which is no tab's panel): it skips its own fade-in (`map-tour-offer-in`, which
  showed the map through it), starts at the height handed to it and glides
  once to its own. An object sheet handed over to land at PEEK drops there
  in place with no hold and no glide: peek is the title row whatever the
  body, and a height glide runs on the main thread, which a region pick
  keeps busy, so it showed a tall empty card for up to two seconds.
- **A first open lands at its fit.** A card's first detent lands with no
  height transition, and a card is measured stood at its room
  (`heightsAtRoom`), because its scroll region stretches to the card and
  reads differently at every height. Before this, Saved grew to half the
  screen and shrank back to its fit on every first open, and a read taken
  mid-glide chased the fit up a few pixels a frame.
- **History.** Full was 75dvh for the cards, and the object sheets were
  flush to the foot with a peek measured to their own `data-sheet-peek`
  summary, until 15 Nov 2026: three sheets at full stood at three heights,
  and Saved ran over the date row while Today stopped under it. Hugo chose
  the inset card for every sheet.

The card is not an object sheet. `static/js/map_sheet.js` binds its
detents but marks no `data-map-sheet`, lifts no camera, and drags from the
handle and header only, so a finger on the list scrolls it. It hands its
detent only to another card, and its height to any sheet, so a Saved tab
switch keeps the height. A
fit sheet's handle is drawn but inert, so a typed name is never lost. Help
closes on a drag down its header, at the distance a Saved sheet closes at
(`map_help_menu.js`). From 640px nothing changes: Saved docks left under
search, the "?" menu keeps its corner, and Layers and Map key open beside
their roundels.

**Why.** Each panel drew its own card, header and height: Saved filled the
screen with no title or ×, Help was flush left at half height with a
"HELP" label, and the add-a-pin form filled the screen over the pin it was
placing, with a Cancel that did what × did. Hugo's board (10 Nov 2026) put
them on one card. Half keeps the map in view; full stops under the date
row, so the day stays readable above the list. A task fits its content so the map and the pin stay visible.

**Consequences.**

- Saved at half may sit over part of the right-hand roundels in a phone
  browser; × closes it.
- Layers was a full-width box above the date row and Map key a popover
  beside its roundel, closed only by a re-tap or a tap away, until
  SNOW-1517 made both the card. In the installed app the map key the Help
  tab's Map key item opens is the same card, not a right-hand popover.
- Peek says what the sheet is and nothing more (Hugo, 16 Nov 2026: "It's
  literally there to peek"): the title row. An object sheet's detail line
  sits under its name, so a tall header may show only part of it at
  peek; it is whole at half, where the sheet opens. It was 140px for a day, which
  showed a region's breadcrumb and a clipped "On the ground". Saved's tabs
  and + sit on the row below the title, so at peek they are not drawn.
- This supersedes, for the Saved sheets, the "a roundel list declares no
  detents" rule of
  [`sheet-detents-are-phone-only.md`](sheet-detents-are-phone-only.md):
  they declare peek, half and full, as cards, and hide no roundel.
- A new phone sheet declares detents and so inherits the shared heights;
  it sets no height of its own (`tests/public/test_app_tabbar.py` fails one
  that does). One that is not a thing tapped on the map also passes
  `card=True` and marks its forms `data-sheet-fit`.
- A fold never shrinks a sheet (Hugo, 29 Nov 2026, SNOW-1577). When a
  `<details>` inside a sheet opens, the sheet re-fits and grows; when it
  folds again, the sheet keeps its height, so it does not hop up and down
  under the reader. New content, a close or the next open fits the content
  afresh (`holdGrowth` in `static/js/map_sheet.js`). Today's folding cards
  are the first to use it.
