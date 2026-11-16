---
name: sheet-detents-are-phone-only
description: Phone sheet detents (_overlay_sheet.html detents, data-sheet-detents, bindDetents); forms take none; sheet covers, never moves, map controls
status: current
last-reviewed: 2026-11-16
---

# Sheet detents are phone-only, and forms take none

**Decision.** `includes/_overlay_sheet.html` takes an optional `detents`
list drawn from `peek`, `half` and `full`. Below the `sm` breakpoint (640px)
a sheet that declares detents shows a drag handle and rests at one of those
heights; at `sm` and above it is the inset desktop panel, unchanged, and
the handle is hidden. Only a thing tapped on the map (a region, a route, a
resort, a pin, a weather symbol) declares detents, and only the ones it can
use. A list opened from a roundel (downloads, the terrain filter) and a
form (sign in) declare none and keep their one docked state. Since
SNOW-1486 the Saved sheets (five since SNOW-1518) are the exception: they declare half and
full as the phone card, which covers no roundel, and their forms mark
`data-sheet-fit` ([`one-sheet-design-on-a-phone.md`](one-sheet-design-on-a-phone.md)).

**Why roundel lists stay cards.** Hugo's review of SNOW-1102 (17 Oct
2026): the slide-up sheet is for what the reader tapped on the map. A list
belongs to the roundel that opened it, and that roundel toggles it shut or
switches to another list. A list sheet at half or full covers the roundel
column (see below), so the control that opened it would vanish while it
was open. On a desktop the panel sits beside the column. On a phone the
detent-less panel docks full width and a tall one covers the column; the
reader closes it with its ×. SNOW-1106 built a panel stopped short of the
column and Hugo kept the full width instead (17 Oct 2026): the extra tap
is accepted until readers say otherwise.

**Why phone-only.** The detents exist to keep the ground visible while the
reader looks at what they tapped. On a phone the docked sheet covered the
map, so the reader lost the very thing they were asking about; peek and half
give it back. On a desktop the inset panel already sits beside the map, so
there is nothing to give back, and a draggable panel there would only add a
gesture a mouse does badly (map-page functional spec §3.7). Google and Apple
Maps make the same split: a draggable sheet on a phone, a fixed side panel
on a desktop.

**Why full width, and why the furniture is covered rather than moved.**
Hugo's review of the first build (16 Oct 2026): an inset card with the whole
roundel column and the bottom-left stack lifted onto it read as two layers
of chrome stacked over the ground the sheet was meant to leave clear. A
detent sheet is therefore full width and flush to the foot. Two later
builds kept the column in play — lifting it onto the sheet's edge, then
folding it down to locate — and both were withdrawn the same day: each
needed the column's geometry measured and published on every settle (the
map's foot sits above the viewport's when the site footer runs under it,
which the first lift got wrong), and each moved controls the reader had
not touched. The sheet now slides up over the map's furniture and covers
it; nothing on the map moves or folds. What a peeking sheet would have
hidden that matters — the date — moved to the phone's top row instead,
beside search, where no sheet reaches.

Covering does not mean leaving covered controls live. The sheet's top edge
lands where the detent puts it, not on a row boundary, so it can leave a
sliver of a roundel above it, and a covered button stays in the tab order.
So what a detent covers is set `visibility: hidden`, keyed on the detent
`map_sheet.js` writes to the root's `data-map-sheet`: at peek the bottom
row on each side (the chevron and the info roundel), at half and full both
stacks whole. Nothing moves; what is under the sheet is simply gone.

**Why forms take none.** A drag down below the lowest detent closes the
sheet. On a form that would throw away what the reader has typed, from a
gesture they may have meant as a scroll. A form is a task that ends with a
submit or a cancel, not an object that can be glanced at, so it has no
summary to peek with either.

**Why the rules are a separate core.** The settle rule (nearest detent to
the release height projected by its velocity, close below half the lowest)
is pure arithmetic, so it lives in `static/js/sheet_detents_core.js` under
`// @ts-check` and is tested in Vitest, and `map_sheet.js`'s `bindDetents`
only binds it to pointer events. Without the core on the page,
`bindDetents` returns null and the sheet behaves exactly as before.

**Consequences.**

- Every surface adopts detents in its own ticket (region SNOW-1098, route
  SNOW-1099, resort and pin SNOW-1100, weather SNOW-1101). SNOW-1102, the
  four roundel lists, was cancelled for the reason above. Declaring detents
  on a form or a roundel list is a regression, not a choice.
- Every detent height rule is inside a phone media query in
  `static/css/map.css`. Do not add a desktop branch.
- A resort's place sheet opens on a desktop too since SNOW-1161, which
  retired the resort popup. It is the inset panel there, with no detents —
  this decision is unchanged by it, or by SNOW-1164 putting the resort
  page's body in it ([`the-sheet-is-the-page`](the-sheet-is-the-page.md))
  ([`the-map-opens-a-resort-in-the-sheet`](the-map-opens-a-resort-in-the-sheet.md)).
  A saved pin's place sheet follows since SNOW-1519, which retired its
  desktop popup; a pin's `data-detent-initial="peek"` is read on a phone
  only.
- The region sheet opens on a desktop too since SNOW-1173, which retired
  the region chip's dropdown panel: a region tap there opened nothing while
  a resort or a weather symbol opened the inset panel. It is the same inset
  panel, with no detents, so this decision is unchanged by it either.
- The camera padding is applied with the view held still (the centre moves
  to the point already under the new padded centre), so a settle never
  moves the ground. At full the padding stays at the previous detent's,
  because the map is covered.
- Content marks the end of its peek summary with `data-sheet-peek`, and a
  header the reader may drag by with `data-sheet-drag`. Controls inside a
  draggable header keep their own press. Content may also narrow the
  declared detents with `data-sheet-detents`; a bare pin's sheet drops
  FULL, having nothing to reveal. The region sheet used to drop it on a
  day with no bulletin too, until "On the ground" and the resorts list
  made that body run past half with no way to reach them (Hugo, 29 Oct
  2026): it now keeps all three, and FULL fitting the content stops a
  short body where it ends.
- Nothing on the map is repositioned for a sheet. `data-map-sheet` on the
  root says a sheet is up; do not reintroduce a lift or a fold without
  reading the paragraph above.
- HALF and FULL fit their content (Hugo, 16 Oct 2026, on the route
  sheet): `bindDetents` measures it and writes `--sheet-half-height` and
  `--sheet-full-height`, capped at half the screen and at the room below
  the top inset. HALF stops under an element the content marks
  `data-sheet-half`, else at the end of the content. A ResizeObserver
  re-fits the resting detent when content changes height in place (the
  route sheet's point header), but never mid-drag. Content that must count
  toward FULL while hidden below it is hidden with `visibility`, not
  `display: none`, which has no box to measure.
- The route sheet's FULL is the terrain data (SNOW-1146; staff-only as
  the point debug readout under SNOW-1099): every figure behind the
  point. Every user has `peek,half,full`. A press on the point header's
  terrain slope line raises the sheet to FULL and lowers it to HALF, so
  FULL has a visible way in as well as the drag.
- The route sheet's PEEK carries the profile (Hugo, 18 Oct 2026): it ends
  under the hint below the profile ("Tap or drag the profile to view
  terrain data"; hidden while a point is placed, when PEEK ends at the
  profile's foot, 19 Oct 2026), because a full-width sheet has the room and the
  profile is what a tap on a route is for. HALF adds the point header
  (a point placed at peek raises the sheet to HALF) and FULL the terrain
  data. Since SNOW-1351 the header is not shown until a point is placed:
  HALF stops under the hint, and a placed point swaps the hint for the
  header and the sheet rises to it. An unlit header under the hint was
  white space, and dropping the hint under it moved the sheet down a line
  (Hugo, 31 Oct 2026); the hint carries its own `data-sheet-half="fit"`,
  and the first marker with a box wins. Its half marker reads
  `data-sheet-half="fit"`, capped at FULL's room rather than half the
  screen, because on a short phone the profile already fills half, and
  a clipped header would leave the terrain slope line that opens FULL out
  of reach. The peek covers
  locate, so the whole bottom-right column is hidden under it.
- The place sheet (SNOW-1100, resort and saved pins) stops HALF under the
  day's weather: the level is already on the peek row, so the weather is
  what HALF adds, and the problems wait for FULL. It drops FULL only when
  it has nothing for it (no weather, no links, no rating).
- The weather sheet (SNOW-1101) peeks at the day's line, adds the rest
  of the card at HALF (ending under `data-sheet-half`), and the day's
  meteogram at FULL. It narrows to `peek,half` for a row with no hourly
  series and to `peek` for a day with no row. Its loading and failure
  lines are `data-sheet-peek` and are painted before the sheet opens,
  because the sheet measures PEEK as it opens.
- A resting sheet's transform is `none`, never `translateY(0)`. Any
  transform makes the sheet the containing block for `position: fixed`
  descendants, which put the place sheet's "…" menu a screen-height off
  the bottom (SNOW-1100).
- A padding change is skipped while the camera is moving and applied on
  `moveend`, because a `jumpTo` mid-flight cancels the flight (a search
  pick frames its region just as the sheet's content re-fits PEEK).
- A sheet can reserve a detent for its own code with
  `data-detents-reserved`: a tap on the handle or header, or a drag,
  steps and settles only among the others, and only `set` opens the
  reserved one. The route panel reserves FULL, its terrain data, so only
  the terrain slope line reveals it. It opens at HALF and peeks at its
  title and figures row (Hugo, 2026-10-31).
