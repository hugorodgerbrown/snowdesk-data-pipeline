---
name: map-page-functional-spec
description: Map page / functional spec — coverage, EAWS region layers, UGC (favourites, resorts, observations, routes), basemaps
status: current
last-reviewed: 2026-12-23
---

# Map page — functional specification

This is the product-level specification for the Snowdesk map, the app at
`/map/` (`/` is a static homepage that links into it —
[`decisions/the-homepage-is-not-the-map.md`](decisions/the-homepage-is-not-the-map.md)). It describes what the map is for, what each layer means,
who can see and use each surface, and how the timeline works. It is
written for anyone reasoning about the map as a product — designers,
reviewers, testers, and future contributors — and complements the
implementation reference in [`map-and-api.md`](map-and-api.md), which
documents the JS, the endpoints, and the caching contract. Where the two
disagree, `map-and-api.md` is authoritative on _how_; this document is
authoritative on _what_ and _why_.

---

## 1. What the map is, and what it covers

The map is a full-screen, interactive danger-rating map of the European
Alps, rendered with MapLibre GL JS. It is the primary way a visitor
answers one question: **"what is the avalanche danger where I am going,
and how is it changing?"**

Tapping a region selects it: the region is outlined, and the danger
ribbon and its readout chip at the top of the map switch to that
region — its name as a geographic breadcrumb and its danger swatch for the
selected day. The
selection is mirrored in the URL fragment (`#CH-4115`), so it is
deep-linkable and the back button drops it. Nothing is anchored to the
map itself: tapping a region does not open a popup over the terrain the
visitor just tapped.

**Every selection opens the region sheet** (SNOW-1098 on a phone, SNOW-1173
on a desktop): a map tap, a search pick, a pinned region from search, and
a deep link (`/map/#CH-4115`). On a desktop it is the inset panel down the
map's left, under the search pill, that a resort or a weather point opens
(§3.7, "Which side"), with no detents, and
picking the selected region again from search reopens it. The region
chip's own dropdown — the **region panel** of
SNOW-801, a second, smaller copy of the region's summary with an "Open
bulletin" link — is gone: a region tap opened nothing on a desktop while a
resort or a weather tap opened the panel, which read as two maps. With
the dropdown gone the chip was a label, so it is not drawn on any width
now (see below) and the sheet is the surface that names what is selected. It slides up from the foot and opens
at **half** (SNOW-1524, as every object sheet does: a tap shows the day's
bulletin at once). Its **peek** is the header every object sheet draws:
the danger tile, the "Avalanche region" kind line, the region's name and
under it where the region is, then one "…" menu (Save, Download, Share)
and the ×. Share hands over the region's evergreen page, which always
shows its latest bulletin. Under the peek row is the bulletin page's own body
for the day (SNOW-1164, [why](decisions/the-sheet-is-the-page.md)):
**half** shows where the region is and the top of it, **full** scrolls the
whole of it — the day summary, the risk profile, the problems, the
snowpack and weather, the source line — then the region's resorts. On a
desktop the same body scrolls inside the panel. There is no link on to
the bulletin page: the sheet is the page. A
day with no bulletin has nothing for full to reveal, so the sheet stops at
half. While it is open it follows the selection and the
day, and deselecting the region closes it. Its menu's Save and Download
press the ribbon's roundels, so each keeps one owner.

**The top row is search** (Hugo, 16 Oct 2026 on a phone; SNOW-1173 on a
desktop). The ribbon (the chip, its pin and its download) is not drawn on
any width: the sheet names the selection and carries the pin and the
download (its header's buttons press the ribbon's roundels, which stay in
the DOM), and the pinned regions are listed by search, which retired the
chip's panel they used to live in. On a phone the row holds the date
control at the left — moved up from the bottom-left stack, where a peeking
sheet covered it — and the search roundel at the right; opening search
grows it across the whole row, over the date, because nobody needs both at
once. On a desktop the chip is folded into search: the search pill sits at
the top-left where the chip was and, at rest, names the selected region
with the day's danger swatch, or reads "Find a region or resort" with
nothing selected; the date stays at the bottom left.

**Search lists resorts and regions apart** (SNOW-1173). The two kinds of
row had one shape, so a query like "verb" opened on four resorts that read
as regions, each with a region code that names a bulletin, not a resort.
The dropdown now groups them under "Resorts" and "Regions" — the kind
holding the best match leads, so "verb" opens on Verbier and "bagn" on the
Bagnes regions — and draws them differently: a resort row has a round pin
tile and "in <region>", and no code; a region row has a square danger tile
with the displayed day's level and keeps the flag and code. An empty field
lists the signed-in reader's dropped pins under "Pinned places" (SNOW-1264
— a round tile with the blue star; a named pin by name, an unnamed one as
"Unnamed pin"), then their favourited resorts as resort rows under
"Pinned resorts", then the pinned regions as region rows under "Pinned
regions", the selected region marked with a bar at its left edge. A pinned
resort row opens that resort, as a typed resort match does. A pinned
resort is listed in Saved › Places under its region (SNOW-1481; the pins-only
Favourites panel left it out), and is drawn on the map as a blue resort dot rather than a star
([why](decisions/a-pinned-resort-is-found-in-search.md)). Typing matches a
dropped pin by its name, under "Pinned places", and never an unnamed one;
picking a pin flies to it and opens its sheet, as the
`/map/?favourite=<uuid>` link does.

Tapping the selected region again deselects it, as does tapping empty
map area outside any region; the ribbon greys out and the readout drops
back to the date alone.

**A tap selects a region only at z10 or below** (`REGION_SELECT_MAXZOOM`
in `map.js`, judged on the whole zoom the zoom roundel shows, so 10.6
counts as 10). Past it a region is too big to see, and a tap meant for a
route beside the line selected the valley underneath. So above z10 a tap
on a region selects nothing and deselects nothing: the region already
selected stays selected, and the tap only closes a place sheet or popup.
A double-click there is the map's own zoom-in rather than a zoom out to
the region, and the fill shows no pointer cursor. The zoom control
(§3.6b) names this as the **Region selector, ≤10** (Hugo, 18 Oct 2026).

**Coverage.** The map covers the four avalanche services Snowdesk
ingests:

| Country | Provider | Default visibility |
|---------|----------|--------------------|
| Switzerland (CH) | SLF | **On** |
| France (FR) | Météo-France | Off (toggle on) |
| Austria (AT) | ALBINA / avalanche.report | Off (toggle on) |
| Italy — South Tyrol & Trentino (IT) | ALBINA / avalanche.report | Off (toggle on) |

Switzerland is the launch focus and the only country shown at first
paint; the other three are one toggle away in the layer menu — where the
rows are **one per provider**, so Austria and Italy share a single "ALBINA
(AT, IT)" row (SNOW-658): a row switches one warning service's bulletins on,
and ALBINA issues one EUREGIO bulletin covering both. Tapping it turns both
countries on together, and its offline-status dot goes green only once both
countries' data is cached. Their
region geometry is fetched lazily the first time a visitor turns them on
(so a CH-only visitor never pays for data they don't look at). Region
coverage is data-shaped, not prefix-based — a cross-border ALBINA
bulletin can colour a region on the "wrong" side of a national border,
and that is correct: the source of truth is which regions actually carry
a rating, not a static country list.

**The danger scale.** Every rating on the map is the EAWS 1–5 danger
scale — `1 low`, `2 moderate`, `3 considerable`, `4 high`, `5 very
high` — plus the non-numeric states `no_rating` (no bulletin published)
and `no_snow`. Colour follows the internationally standardised EAWS
palette so the map reads the same as any other European avalanche
service.

**Peak-rating rule.** Wherever the map collapses a day to a single
colour or chip — the choropleth fill, the region tooltip — it shows the
day's **peak** danger (the highest rating that applies at any time of day
or elevation band), never the morning-only or minimum value. This
matches how a travel decision should read a single daily level. The full
morning/afternoon and elevation breakdown lives on the bulletin detail
page, not on the map. See
[`compressed-views-rating-rule.md`](compressed-views-rating-rule.md).

---

## 2. What the region layers represent

Avalanche warnings are issued against a hierarchy of geographic regions
defined by the EAWS (European Avalanche Warning Services). Snowdesk
exposes three tiers of that hierarchy plus a derived "bulletin
groupings" layer. All are toggled from the **Boundaries** section of the
layer menu; each remembers its state per-device in `localStorage`.

| Layer | EAWS tier | What it is | Default |
|-------|-----------|------------|---------|
| **Micro regions** | L4 | The warning region — the smallest unit a bulletin, rating, and subscription attach to (e.g. `CH-4115`). Its boundary and its label. | **On** |
| **Bulletin fill** | derived | The bulletin data painted onto those regions: **the choropleth** — the coloured fill carrying the danger rating — plus the dissolved outer boundary of every micro-region that shares one bulletin on the selected day. Shows how the warning service actually grouped terrain that day: two regions inside one outline are covered by one text. An outline appears only where a provider aggregates — a bulletin covering ONE region gets none, since dissolving one polygon would just redraw its own border ([why](decisions/a-grouping-outline-asserts-an-aggregation.md)). Météo-France is 1:1 across its whole archive, so it draws no outlines at all; SLF and ALBINA both aggregate today, and SLF will stop once SNOW-998 lands. Not an on/off row: its layers-menu row is a five-step "Bulletin opacity" control (below). | **50%** |
| **Minor regions** | L2 | Sub-region grouping of micro-regions (e.g. `CH-41`, Lower Valais). Outline only. | Off |
| **Major regions** | L1 | Top-level area (e.g. `CH-4`, Valais). Outline only. | Off |
| **Show unsupported regions** | L4 | The micro regions no provider has ever rated (`covered: false` on `/api/regions.geojson` — about a third of the estate: Carinthia, Valle d'Aosta, Lombardy, the Swiss lowlands…). Off, they are filtered out of the fill, border and label entirely; on, they come back as an outline with a transparent fill, so they stay tappable without reading as ground the map covers (SNOW-1185). Regions start "supported" on their first rating, with no fixture change. | Off |

The **micro-region choropleth is the map's core**: each L4 region is
filled with the colour of its peak danger rating for the selected date.
Regions with no bulletin that day are left uncoloured (`no_rating`).
Selecting a region — by tapping the fill, tapping a resort pin inside
it, or picking it from search — outlines the region and points the
readout chip at it, and opens the region sheet; once it is closed the
sheet is one press on that chip away.

**Why the geography and the bulletin fill are separate** (SNOW-656). The
geography is fixed and date-independent; the data painted onto it changes with
every scrubbed day. One control for both was a control for two different
things — and it meant the borders, which interfere with nothing, could not
stay up while the infill came off.

The infill's original reason to come off was the downloaded-areas overlay,
which paints over the very same polygons: **the fill and the downloaded-areas
overlay could not both be on**, and the two controls mirrored each other. That is no longer true. SNOW-663 made the
download squares a hatch the danger colour reads through, so both can be on
at once and neither control moves the other. The reversed decision, and what
of its mechanism survives:
[`decisions/bulletins-yield-to-downloaded-areas.md`](decisions/bulletins-yield-to-downloaded-areas.md)
(historical).

**The fill's strength is the user's choice, in five steps** — 0, 25%, 50%
(default), 75%, 100% — from the "Bulletin opacity" row of the layers menu's
Conditions section, five swatches after the ALBINA row (`#map-bulletin-opacity`,
a `role="radiogroup"`; picking one leaves the menu open). Until the
two-capsule column it was a roundel of its own with a flyout
([why it moved](decisions/map-controls-are-two-groups-without-an-on-map-marker.md)). 0 is the off position, so the control subsumes the on/off
toggle it replaced rather than sitting beside one. The choropleth is
translucent again as a result, which reverses an earlier decision and brings
back its basemap drift knowingly:
[`decisions/bulletin-fill-is-a-user-choice.md`](decisions/bulletin-fill-is-a-user-choice.md).

At step 0 the fill goes *transparent*, not absent — it is the layer region
taps resolve against, so borders stay tappable with the colour gone. Only when
step 0 meets **Micro regions off** is it removed outright.

The L1/L2 outlines are orientation aids: they let a visitor see which
larger area a micro-region belongs to without leaving the map. The
**bulletin groupings** boundary inside the Bulletins row is the one derived
tier — it is not a fixed administrative boundary but a per-day artefact
showing which micro-regions the forecaster treated as one unit, and so it
changes as you scrub through the timeline. It is also the one tier that can be
absent: a bulletin covering a single region is not drawn, because that
outline would land exactly on the micro-region border beneath it and claim a
grouping the provider never made. A day with no outline anywhere means every
provider on screen issued one bulletin per region.

(EAWS defines an L3 tier as well; Snowdesk deliberately skips it. The
"bulletin groupings" layer occupies the `l3` overlay key in code for
historical reasons but is not the EAWS L3 tier.)

---

## 3. User-generated content — favourites, resorts, observations, routes

Four overlays carry content that originates from people rather than
from an official avalanche service. They are grouped here because they
share a property the region layers do not: **the data was created by a
human, not fetched from a forecasting authority**, and so each needs its
own answer to "who can see it, who can create it, and when."

### 3.1 Favourites — private saved pins

A **favourite** is a named point a signed-in user drops on the map to
track a specific location — a col, a slope, a hut, a chosen line — and
return to it across sessions. It is the user's own private data.

- **What it shows.** A `★` marker at the saved point, labelled with the
  user's chosen name. Tapping it opens the **place sheet** on every width
  (SNOW-1100 on a phone; SNOW-1519 on a desktop, which retired the small
  popup that held only the name and when it was saved). On a desktop it is
  the inset panel docked left under the search pill, with no detents, as
  a resort's is; on a phone (below 640px) it opens at half (SNOW-1524),
  under the header every object sheet draws:
  the region's danger tile, the pin's name over the region's code, level
  and name, the panel row's own "…" menu (Share → Rename → Delete, acting
  from inside the sheet) and the ×. Half adds the day's weather at the
  pin and its "Full forecast →"; full adds the region's problems judged
  against the pin's altitude and the links to the bulletin and, for a
  saved resort, the resort page (the week went to the weather page with
  SNOW-1161). A favourite is a dropped pin, a saved resort (SNOW-499, the
  star on a resort's place sheet) or a region pin
  (SNOW-802 — a region with no coordinate, listed by search before
  anything is typed rather than in the pins sheet; SNOW-814 put it in the
  chip's region panel, and SNOW-1173 retired that panel).
- **Who can use it.** Signed-in users — authentication is the whole gate
  since SNOW-724 retired the rollout flag. Anonymous visitors see the
  Saved rail and Saved, get a sign-in prompt inside it, and their browsers never
  fetch the per-user endpoint.
- **When / how.** The Places roundel, first in the Saved rail (§3.6a),
  opens **Saved** at Places (SNOW-1520; the star opened it on the tab last
  used from SNOW-1481): Places, Routes, Trips, Observations and Downloads,
  the panel the installed app's Saved tab opens, with the Places roundel
  inverted while it is open. On a desktop it docks left under search,
  beside the rail; on a phone it
  is the inset card at half the screen, its handle takes it to three
  quarters, and a drag down or its × closes it
  ([why](decisions/one-sheet-design-on-a-phone.md)). Places' + opens **New
  pin**, a card only as tall as its form so the map and the pin stay in
  view: placing the pin, naming it and Save creates the favourite
  (rate-limited to 10 creates per minute); the × cancels. Renaming, removing and
  sharing live in Places' row menu and in the place sheet's, on every
  width. Offline, Places says it couldn't be loaded
  rather than showing cached pins.
- **Default on.** Unlike the public overlays, favourites default to
  _visible_ for eligible users and are fetched at load — it is the user's
  own saved data, not a public dataset they must opt into.
- **Privacy.** Each user sees only their own favourites; the endpoint is
  owner-scoped and returns 404 (not 403) for someone else's pin, so it
  cannot be used to probe whether a pin exists.
- **Offline.** Saved favourites are cached client-side and remain visible
  offline once fetched at least once (see §6).

### 3.2 Resorts — shared reference points (treated as UGC)

A **resort** is a named ski resort geocoded onto a micro-region, letting
a visitor find a bulletin by a place they know ("Verbier") instead of an
official region id (`CH-4115`).

Resorts are treated as user-generated content deliberately: **the resort
list and its coordinates were placed by a person, offline, into a
fixture — they are not a layer any avalanche service publishes**, and the
placement of each pin may in future be crowd-sourced or corrected by
users. They are shown as reference, not as authoritative geography.

- **What it shows.** Resorts are not a map layer (SNOW-1504,
  [why](decisions/resorts-are-not-a-map-layer.md)): there is no Resorts
  switch, and the map draws no resort the reader has not asked for. A
  **saved resort** is a blue dot at every zoom while Places is on. **The one
  resort asked for** — picked in search, from a region's "Resorts in this
  region" or from a resort page's "See on the map" — is a single pin while
  its sheet is open; closing the sheet or opening another place removes
  it, unless it is saved. Search finds any resort. Tapping a drawn dot
  opens the **place sheet** (SNOW-1100; on every width since SNOW-1161,
  which retired the desktop resort popup): at half on a phone (SNOW-1524) — the danger
  tile (an outlined "–" on a day with no bulletin), the resort's name over
  its region, the Save star and the × — and under it the resort page's own
  body for the scrubbed day (SNOW-1164,
  [why](decisions/the-sheet-is-the-page.md)): its curated "why it
  matters" line (only when written), the bulletin card, the day's problem
  cards, the Base / Mid / Top forecast, the last week's snowfall at the
  highest point (SNOW-1750),
  the danger calendar and the facts, in one column. On a desktop the same
  body is the inset panel. A forward day reads today's forecast row.
- **Pin size carries the tier (SNOW-543).** Each resort has a curated
  `tier` — Core, Standard or Minor — and the pin radius is interpolated
  from it, so Zermatt and a one-lift village hill no longer read as
  equally important. The tier is stored, not derived: the resort-tiering
  review's finding is that scale is the wrong axis, since small areas high
  in the Alps (Avers, Bivio, Arolla) carry more avalanche decision-making
  per visitor than a large low resort, and piste km would rank them last.
  Colour stays constant, reserved for the orthogonal "kind of resort" axis
  — the map's colour budget is already committed to the danger scale.
  **No tier hides before another.** The review proposed suppressing
  Minor below a zoom threshold; for this product that is backwards, since
  the small resorts are frequently the ones with the most interesting
  terrain. Size does the ranking.
- **No zoom gate.** The drawn resorts show at every zoom, names from z10
  (`resortsDrawnFilter`). Until SNOW-1504 every resort was a switchable
  overlay drawn from z8 ([historical](decisions/resorts-appear-from-z8.md)).
- **Who can use it.** Everyone. Search is public, and a resort is its own row in the dropdown
  (SNOW-697), labelled with its parent region, and selects that region
  exactly as the region's own row would. Between SNOW-188 and SNOW-697
  resort names were matched but never shown, so a query for "Verbier"
  silently returned a region row instead.
- **Who can edit it.** Placement/correction of resort coordinates is a
  staff tool: the in-map resort editor at `/map/?edit=resorts`, open to
  superusers only. Edits land in the local
  database and are persisted back to the git fixture with a management
  command; there is no live crowd-sourced write path yet. The "may at
  some point be crowd-sourced" intent is why resorts sit in this section
  rather than under the official region layers.

### 3.3 Field observations & community reports

A **field observation** is a hazard report a user places by hand and
files from the map while out in the terrain — "I heard whumpfing here",
"I saw shooting cracks here". Recognised signal types are whumpfing,
pinwheels, wind striations, fractures, and shooting cracks. These are the
raw material for a crowd-sourced snowpack-signal layer.

There are two distinct surfaces over this data, always-on for eligible
users so they can be used independently:

**Submission — the "Report" flow:**

- **Who can use it.** Signed-in, email-verified users. It requires a
  location, placed in two steps (Hugo, 25 Nov 2026): on a map cleared to
  the basemap, a small bar offers **Place pin** and Cancel. Place pin drops
  the pin in the middle of the map in view, and the bar becomes Cancel and
  **Add observation** (**Save pin** for a favourite); the reader moves the
  map under the pin to set it, and the step carries no label. The CTA opens
  the form there, the pin still shown above it (on a phone the form stops
  at half the screen to leave it room), and while the form is open the map
  still moves under the pin. Cancel or Escape at either stage puts the map
  back. The device's position is never used. A hold on the map is the
  first step already done; its Report or Save pin opens the form with the
  pin kept the same way. From a trip's notes, the map is framed on the trip's line first.
  The report records the source as `MANUAL`, stamps the observation time,
  and best-effort resolves the point to a micro-region. A favourite is
  placed the same way.
- **When.** A report can be filed offline — it is queued and replays when
  connectivity returns, stamped with the time the user actually observed
  the signal, not the time it eventually uploads.

**Read overlay — "Community reports":**

- **What it shows.** Anonymised, clustered pins of everyone's field
  observations from the **last 48 hours**, fading with age. It answers
  "what are other people seeing out there right now?"
- **Who can use it.** Everyone, including anonymous visitors — the overlay
  shows anonymised, publicly-shared data with no per-user eligibility gate.
  **Off by default** — a user opts into a shared layer rather than having
  other people's reports appear unannounced.
- **Privacy.** The feed is deliberately coarse: coordinates are rounded to
  ~100 m, and no user identity, exact location, GPS fix, or accuracy is
  ever exposed. Timestamps are **not** blunted — they were floored to the
  nearest 15 minutes until it became clear the floor protected nothing (no
  surface attributes a report to anyone) while making the map read up to a
  quarter hour older than the reporter's own panel for the same report.

(There is no third surface: `/observations/`, a signed-in 48-hour stream
of reports, was a filtered view of this layer and became a redirect to the
map with the reports sheet open — SNOW-804.)

### 3.4 Weather — the Open-Meteo overlay (SNOW-761)

The **Weather** row under Conditions draws one symbol per public
`Location` — a resort's village, mid-station and peak, a region centroid —
from `/api/weather.geojson`: the day's WMO condition icon, captioned with
the day's maximum temperature and the station's ground elevation, because
two degrees at 1500 m and two degrees at 3000 m describe different weeks.
It follows the scrubbed day without a second request — the feed carries the
week ahead and the map re-projects it in memory — and a location with
nothing for the shown day draws nothing. Tapping a symbol opens the weather
sheet, whose "View forecast" hands off to that location's page at
`/weather/<short_id>/`. Public, never a user's own pin: the feed is built
from `Location.objects.public()`, so a favourite's location is never on
it. **Off by default.** Full contract:
[`weather-surfaces.md`](weather-surfaces.md).

(SNOW-762 removed the earlier resort- and favourite-anchored weather
symbols; this is the SNOW-757 rebuild's replacement.)

### 3.4a Routes — private imported tracks (SNOW-687)

A **route** is a polyline the user imported from their own GPX file: a ski
tour, a traverse, a day out they are planning or have already done. It is
the most private thing on the map — a record of where somebody actually
went — and it is never shared, never aggregated, and visible only to the
account that uploaded it.

**What is drawn.** Each route is two stacked line layers: a wider dark
casing under the route colour. The casing is not decoration — a single
coloured line disappears against both the danger choropleth (which is
warm, saturated, and covers most of the map) and a white satellite
basemap. The route colour itself sits deliberately outside the EAWS 1–5
danger ramp, which is mandated by the standard and must never be borrowed
for something that is not a danger rating, and is distinct from the
favourite pin and report flag colours.

**What the line says (SNOW-1017).** An owned route is drawn as its
legs: one line per stretch that climbs or descends, a climb dashed in
slate and a descent solid in fuchsia, the two colours the rail
uses. From z11 a
numbered circle marks each transition, 1 to legs − 1 along the track, so
a number on the map is the boundary between the same two legs on the
rail. Legs are a drawing only: nothing selects one (leg selection was
removed on 2026-10-02).
The line carries no terrain marks. SNOW-1019 took the no-fall passage
split line and the fall-line arrows off this map and the trip map, and
SNOW-1065 deleted rail two, where the passages and the bank ribbon were
drawn: the server still computes and sends both, but nothing draws them.
Routes carry no crux: SNOW-1066 removed route-level
cruxes, and where the dangerous ground is is the daily avalanche terrain
layer's question (SNOW-979). A route shared
with the reader and not yet saved is drawn exactly like one they own
(SNOW-1218), and every route sits above the choropleth. The
slope-class colours SNOW-910 painted along the line left the map; they
return along the line itself from z14. A route with no elevation has no legs
and keeps the flat line
([why](decisions/legs-not-slope-classes-on-the-map.md)).

**The route panel and the map's controls while a route is open
(SNOW-1068, SNOW-1067).** The route panel — the profile under a header
for the route or a placed point — is pinned top-left under the region
readout's row on desktop, 400 px wide. On a phone it is a bottom sheet
(SNOW-1099) that opens at peek (the route's name and figures), rises to
half (down to the profile, never above half the screen) on the handle or
when a point is placed, and to full: the terrain data, every figure
behind the segment under the point (SNOW-1146; staff only until then).
A press on the point header's terrain slope line raises the sheet to
full and lowers it again; on desktop the same press opens the terrain
data inside the panel. The figures are the route's own terrain rows
(`/routes/<uuid>/terrain.json`, owner only): along route, elevation,
slope aspect, slope angle, track direction, track gradient, segment
index and off fall line. A pending share has no rows, and no toggle.
Half and full fit their content rather than a fixed height
([why the detents are phone-only](decisions/sheet-detents-are-phone-only.md)).
Opening a route or placing a point changes
only what the panel says, so nothing on the map moves. On desktop every
control stays. On a phone, where a route is followed on the move, only
locate-me, layers and routes stay, in the bottom-right corner; the region
readout's row, search, the legend, zoom, help, date and scrubber stack and the
rest of the control column withdraw, and come back when the panel closes.
The date matters on a route only when it is today, which belongs to the
Tour feature, not this panel. The intro card withdraws at every width.
The map itself still pans and zooms by gesture, and the panel and the
leader line stay.

**The route cursor on the map (SNOW-1019; points only since
2026-10-02).** While a route's rail is open, the map and the route panel
share one cursor, which holds a point or nothing. A point is one 25 m
segment of the track, and everything the point header says is about
that segment. Zoomed out, below z14, it is a dot on the line, filled in
the slope-class colour of the segment under it, or grey where the
terrain had no answer. From z14, where the line itself is drawn in slope
classes, the map draws the segment itself in place of the dot
(SNOW-1145): its own 25 m of the line, thicker, in its class colour,
inside a white band and a dark casing, with square ends where it starts
and stops. Two consecutive points meet end to end at their shared
boundary. A route never sampled has no segments and keeps a ring from
z14. A tap places it, and nothing else
does: a tap on a route's line places it at the nearest spot on the
track, and a tap on the profile's top line places it at that distance.
The profile's target is the line, loosely, about 20 px either side of
it; a tap lower down in the fill does nothing. The first tap on a route
opens the panel with the point already placed where it landed; a later
tap moves it. The profile also scrubs: a press anywhere on it, at any
height, that moves sideways drags the point along with it in real time,
and lifting leaves it there (restored 2026-10-19). The route's line on the
map does not scrub; it stays tap to move. There is no leg selection and
no hover: a mouse over the line or the profile leaves the point where it
was. A tap leaves the camera where it is: the reader tapped a line they
can already see, at a scale they chose. Picking the route from the
routes panel, or arriving on a share link, frames the whole track.
While a route is open it is drawn at full strength and every other saved
route is dimmed, as GPX Explorer dims what is not selected; closing the
panel brings them all back (Hugo, 2026-11-26). Zooming is asked for: the
panel's "…" menu has **Zoom to route**, which frames the whole track, and,
only while a point is placed, **Zoom to point**, which brings the point to
the middle of the visible map at z14, where the line shows its terrain
slope, whatever the zoom before (Hugo, 2026-11-27; one item, Centre on
route, did both until then). An SAC tour tapped on the ski-touring layer
opens the same way (Hugo, 2026-11-29): the camera stays put, the tour is
lit, and every other tour and saved route dims until the panel closes.

On the profile a placed point is a vertical line with a dot where it
crosses the top line, the point's elevation at the top of the line and
its distance from the start at the bottom, both to its right and
left-aligned; near the end of the route, where they would not fit, they
move to its left, right-aligned. Pressing the aspect wheel in the point
header clears the point and keeps the route open. A tap on the map that
no marker or weather symbol takes, while a route is open, closes the
panel and does nothing else. Escape clears a point, then closes the
panel; the panel's × always closes it. Closing the rail clears the dot.
All of it is hidden with the routes overlay.
A dashed leader line in the route colour runs from the point on the map
(the dot, or the middle of the drawn segment) to
a small up-pointing notch on the panel's bottom edge, directly below the
profile's cursor line, so one place can be followed across the map and
the profile. It is hidden while the map has no point.
When the rail moves the cursor to a place the rail covers, the map pans,
keeping its zoom, until the dot is back in the visible part with a small
margin. A place the reader picked on the map itself never pans the map.
Until the pan lands, the leader line leaves out the covered dot.

**Tapping a route** opens the route panel and nothing else. Its "…" menu
holds the routes row's four actions in the same order: Plan a trip →
Share → Rename → Delete. A pending share has none of them (each is an
owner endpoint addressed by a uuid the recipient is never handed), so it
shows no "…" menu; its Save sits in the panel's header instead.

The menu also led with a **Terrain** item, which opened the route detail
sheet — the docked sheet SNOW-973 put in place of the anchored popup. By
SNOW-1095 the sheet held one line of terrain figures, and that ticket
removed the item and the sheet. **Nothing in the panel depends on the
day.** The sheet showed what each region's bulletin said about the line
on the scrubbed day (SNOW-973) until SNOW-1062 removed that: the day's
danger is a map layer (SNOW-979), drawn on the ground around the route
rather than judged along it.

The resort pin and the favourite pin open the place sheet on every width
(SNOW-1100, SNOW-1161, SNOW-1519, §3.1). The tap priority puts a route
*below* the point markers: where a favourite star or a report flag sits on
top of a line, the pin wins, because a pin is a smaller and more
deliberate target.

**Ascent is omitted when unknown.** A GPX file with no elevation data
produces a route with no ascent figure at all — not zero. "We don't know
how much climbing this is" and "this route is flat" are different facts
about a mountain day, and showing the second for the first is the kind of
error somebody could plan on. The route panel's figures simply have no
ascent in that case, exactly as the panel row does not.

**Default off.** Unlike favourites, the routes overlay starts switched
off and is opt-in. Favourites are pins, and a handful of extra pins costs
the reader nothing; a saved route is a line across a whole valley, and a
first visit that painted every stored track at once would bury the
bulletin data underneath the user's own history.

Routes are gated by authentication alone — SNOW-724 retired the `routes`
rollout flag. The roundel and its panel are in the DOM for every visitor;
an anonymous visitor who opens the panel gets a sign-in CTA rather than a
list.

### 3.5 UGC eligibility at a glance

| Surface | Visibility gate | Create/write | Default overlay state | Data class |
|---------|-----------------|--------------|-----------------------|------------|
| Favourites | Signed in | Owner only, 10/min | On (eligible users) — switched from Saved › Places or the layers menu | Private, per-user |
| Resorts | Public | Superusers, via the `/map/?edit=resorts` editor | Not an overlay: saved resorts always drawn, the one asked for while its sheet is open (SNOW-1504) | Shared reference |
| Community reports | Public | via Report flow below | Off — switched from the field-observation panel, not the layer menu | Anonymised, public |
| Routes | Signed in | Owner only, 10/min upload | Off — switched from the routes panel | Private, per-user |
| Report (submit) | Signed in, verified + location | The reporter | n/a (a control, not an overlay) | Raw observation |

The resort editor is superuser-scoped by an ordinary
`request.user.is_superuser` check, not a flag — SNOW-724 removed the
`edit_map` flag that expressed the same audience.

---

### 3.5a Terrain — the slope layer (SNOW-691, SNOW-1073)

The **slope layer** shades the ground by steepness, so a visitor can ask
"is the line I am looking at in the range this bulletin is talking about?"
without leaving the map. It is not user-generated and not issued by an
avalanche service, which is why it is not under Conditions: slope is a
permanent property of the ground, and does not change with the day being
scrubbed to.

**It is a mode of the terrain filter (§3.5b), not a row of its own.**
SNOW-691 shipped it as swisstopo's pre-rendered "Slope classes over 30°"
raster with a "Display slope angles" row; SNOW-1073 replaced that with the
filter sheet's **"By slope"** mode (named "Colour by slope" until SNOW-1109), painted on the device from our
terrain-class tiles, and removed the raster, its row and
`SLOPE_TILE_URL`. The why and the costs:
[decisions/slope-layer-is-painted-from-our-class-tiles.md](decisions/slope-layer-is-painted-from-our-class-tiles.md).

**What it shows.** Five bands, in the classification the SLF recommends and
Swiss tourers already read on swisstopo's own maps: 30–35°, 35–40°, 40–45°,
45–50°, and over 50°. **The first three are the 30–45° range most slab
avalanches release on** — the reason to look at this layer at all. Anything
under 30° is unshaded. The sheet's slope range says which bands are
painted (30° and up by default), and its aspects and elevation band narrow
it, so "north-facing, above 2,400 m, by steepness" is one setting.

**The same numbers as the route.** The colours come from the swissALTI3D
grid, kernel and window `sample_slope` uses, so a route's slope-coloured
core (from z14) and the point card agree with the shading under them.

**Where it sits.** Under the danger choropleth, so the ratings stay
readable on top of it. There is no separate opacity control and no
exclusivity rule: the layers menu's Bulletin opacity row (§2) already exists
for exactly this trade-off, and a reader who wants the terrain clean takes
the fill to 0.

**Who can use it.** Everyone, wherever `TERRAIN_CLASS_TILE_URL` is set.
**Off by default**, with the filter: it paints the whole viewport rather
than discrete features, and a visitor who opened the map to read danger
ratings did not ask for a second full-screen colour scheme underneath
them.

**Where it is blank.** Below **z11** nothing is drawn — the class tiles start at z12 and,
being 256 px, draw from z11 — and the sheet says "zoom in". Coverage is **Switzerland
only** (the class tileset's rectangle, 5.95–10.50°E); inside the rectangle
but outside the survey the ground is **hatched**, and outside it the sheet
says there is no terrain data. swisstopo's raster drew from z0 and covered
5.14–11.48°E across five countries; that is the coverage this layer gave
up.

**The editorial line lives on `/help/`, not in the legend.** The steepness
is measured across about 30 m of hillside, so a short steep roll inside a
gentler face does not appear at any zoom, and the shading blocks up into
z14 pixels (about 6.6 m) at touring zooms — the data's resolution rather
than a rendering fault. That, where the layer is blank and why, and the
plain statement that the layer is not a verdict, run to several
paragraphs: more than a legend panel can hold and too much to drop. So in
the slope mode the legend's terrain-filter section carries the five class
swatches under a "Slope angle" heading that **links** to
`/help/#help-topic-slope`, which is the only route from the map to the
warnings and therefore not optional chrome. A slope shading is the single
easiest surface on this map to misread as permission, which is the whole
reason those paragraphs are there.

### 3.5b Terrain filter — ground by aspect, slope and elevation (SNOW-978)

The **terrain filter** tints the ground that matches three things a
bulletin uses to say where the danger is: the **aspect** a slope faces (any
of eight), its **slope angle** (from 30° up, optionally capped below 35–50°)
and, optionally, a band of **elevation** (100 m steps). It answers "which
of the slopes around me is the bulletin talking about?". Its sheet has two
modes: **"One tint"**, described here, and **"By slope"**, the slope
layer (§3.5a). Both share every setting.

**How it is drawn.** Matching ground gets a see-through blue
(`--color-terrain-match`, about 45%), so contours and hillshade stay
readable. Ground that does not match is left **untouched** — no veil. Ground
the tiles carry **no data** for is **hatched**, so blank never has to mean
"no data". Level ground (a lake) faces no direction and never matches. The
layer sits **under the region choropleth**.

**Where it is controlled.** One row in the layers menu, under Basemap below
the hairline: **"Terrain filter"**, a checkbox like the overlay rows round
it (SNOW-1109), with an icon-only **adjust** button beside it that opens
the filter's sheet — and turns the filter on first if it is off. (SNOW-1297
put the bulletin's own layer's switch at the top of the sheet; SNOW-1377
took it out: the layer, **"Highlight problem terrain"**, is switched under
Avalanche bulletin and in the region sheet, and is off and disabled, "Needs
the bulletin", while the bulletin is off, SNOW-1769.) While the filter is on, its
colours replace the bulletin's slopes, which are not drawn; turning it off
brings them back, and switching "Highlight problem terrain" on turns the
filter off. The sheet carries the mode as two tiles ("One tint" / "By slope"), the slope range as
a ramp of five class buttons that doubles as the slope key, an aspect rose
of eight wedges with an "All" centre, an elevation mountain over two lists
("Above" / "Below", 1,000–4,500 m in 100 m steps), the no-data key row and
the caveat. While the filter is on, the row's second line shows a short
summary ("3 aspects · 35°+ · above 2,400 m") or why the map is empty — **"zoom in"** below
z11, **"outside coverage"** outside Switzerland; the menu header counts it
as a layer, and the legend shows a **Terrain filter** section: the summary
in full ("N, NE, NW · 35°+ · above 2,400 m", led by "Slope classes" in the
slope mode), then Matches the filter / No data, or the five slope classes /
No data in the slope mode. (The chip SNOW-978 drew along the map's top
edge is gone.)

**Who can use it.** Everyone, wherever `TERRAIN_CLASS_TILE_URL` is set. It
defaults to empty, which removes the row, the chip, the sheet and the CSP
entry. **Off by default**: it paints whole tracts of ground. The filter
(mode included) and the switch persist on the device
(`snowdesk.map.terrain_filter`, `snowdesk.map.overlay.terrain_filter`).

**The tiles carry facts, not colour.** Each pixel of a terrain-class tile
holds the height, the aspect octant and a 5° slope band; the device paints
them for the reader's filter, so a filter change repaints from tiles already
held with no network, and the server never learns what anyone filters for.
Contract and rationale:
[decisions/terrain-filter-is-class-tiles-filtered-on-device.md](decisions/terrain-filter-is-class-tiles-filtered-on-device.md).
Tiles exist at z12–14 and are overzoomed above. Viewed tiles are cached by
the service worker like basemap tiles: `map.js` seeds the class-tile origin
into the worker's basemap origins. Every offline download pins them
(SNOW-1072; an opt-in until 4 Nov 2026).

**The editorial line is on `/help/#help-topic-terrain-filter`**, linked from
the legend and the sheet: terrain only, no runout zones, not a hazard
verdict, Switzerland only, hatched means no data.

---

## 3.6 What the layer menu lists (SNOW-904, SNOW-1266)

The layer menu (the stacked-layers roundel) is the map's **one control for
everything it draws**. Its header is the one every roundel's panel
shares (SNOW-1523): the layers glyph, "Layers" and ×, at every width.
The "N layers on" count it carried until then is gone.

**On/off first, options one level down** (SNOW-1266,
[why](decisions/the-layers-menu-is-on-off-then-options.md)). Level one has
one row per layer, in two groups. A row's switch says whether the layer is
drawn. A row with an arrow also opens its options, on a page of their own
with a back arrow. Every open starts at level one. On a phone the menu is
the bottom card; on a desktop it sits beside the roundels. Its × closes it
at every width.

| Group | Row | Switch | Options |
|-------|-----|--------|---------|
| **Reference data** | Avalanche bulletin | Master: on while an opacity step above 0 is checked; remembers the step it was switched off at | SLF bulletins (CH), MétéoFrance (FR), ALBINA (AT, IT); Bulletin opacity (four steps); Highlight problem terrain (a switch, on by default; disabled, with "Needs the bulletin", while the bulletin is off, SNOW-1769; absent without `TERRAIN_CLASS_TILE_URL`); Rate Swiss slopes by the steepest ground (Within 40 m, the default, or At the point) and Include ground under 30° (a switch, on by default, disabled at the point), both on Problem terrain's own page with the `map_modes` flag and absent without `TERRAIN_MSA_TILE_URL` (SNOW-1728) |
| | Steep terrain (absent without `TERRAIN_CLASS_TILE_URL`) | The terrain filter | The terrain filter's own sheet (§3.5a–b) |
| | Weather | Yes | None |
| | Ski touring: SAC ski tours, and Summits and huts (only with the `route_drawing` flag) | Yes, both on by default; SAC's tours, Switzerland only, drawn and tappable from z9 | None |
| | Boundaries | Master: on while any tier is; remembers which | Major / Minor / Micro regions (EAWS L1, L2, L4), drawn for the countries the ACTIVE BASEMAP covers ([why](decisions/boundaries-follow-the-basemap.md)); Show unsupported regions |
| | Basemap | None, because there is always one | One radio per basemap |
| **Your data** | Favourites, Routes, Field observations, Downloaded areas | Yes, the same setting as each panel's "Show on the map" switch | None |

A row with options carries a derived second line naming what is on inside
them. It reads "None selected" when nothing is on, the row names when they
fit, and "N of M on" when they would not. Only the first provider row says
"bulletins". The Boundaries tiers are checkboxes, not radios: they are
independent, and only the opening view names one, via
`settings.MAP_DEFAULT_BOUNDARY`.

**Everything is in it, including the user's own data.** Downloads,
favourites, field observations and routes were toggled from a "Display on
the map" switch in the footer of whichever panel their roundel opened
(SNOW-634, generalised by SNOW-658 on a "one subject, one way in" rule).
SNOW-904 reversed that: a reader asking what can go on their map had to open
five surfaces to find out, and no single surface answered it. Each row
drives the same `window.pwa*Overlay` bridge its switch drove, so nothing
about any overlay changed.

**Every row renders for every visitor**, signed in or not. Favourites and
routes need an account, so tapping one while signed out opens the sign-in
sheet rather than ticking a box over an empty layer; field observations are
public data and work signed out. Hiding a row would leave the menu a
different shape for different people and would hide a working view setting.

For what the dot on a row means — and why two rows have none — see
[`offline-map.md`](offline-map.md).

---

## 3.6a The control column, and what a first visitor gets (SNOW-664)

The bottom-right column is **one glass capsule**, the map
(`.map-control-group`, `#map-control-group-map`): Locate me
(`#locate-toggle`), Layers (`#basemap-pill`) and, for a map_3d reader, the
3D switch. What the reader keeps is the **Saved rail** on the left
(SNOW-1520; why:
[`decisions/a-short-viewport-folds-saved-into-a-flyout.md`](decisions/a-short-viewport-folds-saved-into-a-flyout.md)),
one roundel per Saved tab, top to bottom in the tabs' order:

| Saved rail (`#map-saved-rail`) | Opens |
|---------|---------|
| Places (`#favourite-add-btn`, the mountain) | Saved › Places |
| Routes (`#route-add-btn`) | Saved › Routes |
| Trips (`#trips-btn`) | Saved › Trips |
| Observations (`#report-btn`) | the new-observation form, through Place pin, wherever the map is (SNOW-1578; Saved › Observations from SNOW-1515) |
| Downloads (`#map-custom-download-control`, `_map_custom_download_control.html`) | Saved › Downloads |
| the star (`#map-saved-star`, a viewport 600px high or less only) | the five as a horizontal row |

The roundel for the tab on show inverts, and a tap on it closes Saved. A
signed-out visitor sees all five, as Saved offers all five tabs.

The binoculars are the one roundel that opens no Saved tab (SNOW-1578).
A tap starts a new observation from wherever the map is: Saved closes if
it is open, the map clears to the placing step's Place pin, and Add
observation opens the form there. No route or trip is asked for, and
nothing is filed for one. They invert while the form is open, and a tap
then closes it. A visitor who cannot report gets Saved › Observations and
its sign-in or verify-email prompt. The reader's past observations stay
in Saved › Observations, reached from the Saved tabs, the app's Saved tab
and `?panel=reports`.
SNOW-1520 removed the "yours" capsule that held the star and the
observations, routes and downloads roundels in this column, and removed
with it the chevron (`#map-controls-toggle`) that folded it.

The map help "?" (`#map-help-toggle`) is not in this column: it sits in the
bottom-LEFT stack (`#map-legend`), above the legend toggle and the date row
(SNOW-794), and under the zoom control (§3.6b).

The split is by what a control is about. "The map" is how the map itself is
read — where am I, what is drawn on it. The Saved rail is the reader's own
things — places, routes, trips, reports, the areas saved to this device.
With a route open on a phone the map capsule stays and the rail keeps only
the Routes roundel.

The layers menu is a child of `.map-controls-br`, **not** of the roundel
that opens it: the capsule clips its children to its rounded outline, so a
panel extending left out of it would be cut off. The menu is positioned
against the stack by its own JS on open.

### What "locate" does while it is working (SNOW-682)

The one permanent control is also the one whose answer the map cannot
guarantee, so it reports on itself:

| State | What the user sees |
|-------|--------------------|
| Acquiring a fix | The crosshair pulses (`data-locating` on `#locate-toggle`, `aria-busy="true"`). A second tap is ignored rather than queued. |
| Fix, inside the map | The map flies to it, with MapLibre's marker and accuracy circle. |
| Fix, outside the map | `#offmap-banner` — "Your location is outside the mapped regions." |
| No fix within **5 seconds** | `#locate-failed-banner` — "Can't find your location", with a **Try again** CTA that re-runs the locate. |

Five seconds is the whole budget, not a hint: `map_geolocate.js` runs its
own watchdog alongside the Geolocation API's `timeout` option, because that
option's clock does not start until a permission prompt has been answered
and mobile browsers have been observed never firing the error callback at
all. The failure case is not exotic — it is a phone offline in the
mountains waiting on a cold GPS lock, which is the situation the map is
most used in. A locate that cannot succeed should cost the user five
seconds and end in a button, not fifteen seconds and end in silence.

The field-report flow no longer asks for a fix: a report is placed by
hand (section 3.3).

**A first visit lands on:** a clean map, with nothing over it (the
first-launch intro, `#map-intro`, SNOW-1729, opens by itself only on the
installed app's first open on a phone or tablet, and from "?" → "Where to
start"), SLF (CH) bulletins, Micro (EAWS L4)
boundaries, the Winter map, and bulletin fill at 50%.

Four of those five are **configured, not hardcoded** (SNOW-872 for the
bulletins, boundary and fill; SNOW-58 for the basemap): `MAP_DEFAULT_PROVIDERS`,
`MAP_DEFAULT_BOUNDARY`, `MAP_DEFAULT_OPACITY_STEP` and `BASEMAP` are validated
at import against their catalogues in `config/settings/base.py`, rendered onto
`#map` as `data-default-*`, and read back through `mapDefaults()` in
`static/js/map_state.js` — the one client-side owner, used by `map.js`'s boot
seed, its `styledata` re-seed after a basemap swap, and
`map_season_ribbon.js`. The values above are the shipped defaults, so nothing
about the opening view changed when they became configurable; an environment
can now differ from production without a deploy.

Each is a **default and never an override**: it applies only where the device
has nothing stored under the matching `snowdesk.map.overlay.*` key, so a
returning visitor keeps whatever they last set. The `aria-checked` /
`data-state` attributes in the template are rendered from the same settings,
so the control reads correctly before JS runs.

---

## 3.6b The zoom control (SNOW-1077)

The roundel at the top of the bottom-left stack (`#map-zoom-toggle`, above
help, the legend toggle and the date row) shows the **zoom level** the map
is at, and its accessible name says it: "Zoom level 13". The number is
the **camera zoom, rounded down**: at camera 13.99 the roundel says 13. It
was the tile zoom until 6 Nov 2026, which a basemap caps at its own last
tile level (14 on OpenFreeMap), so at camera 15.6 it said 14.

**Enlarged.** Past the basemap's last tile zoom the map draws no new
detail; it enlarges the last tiles. From the level after it (z15 on
a basemap whose tiles stop at z14) the roundel's ring is **dashed** and its accessible name adds
"enlarged"; in the flyout the track above that level is **dotted** and the
marker's reading is **hollow** while the camera is there (Hugo, 6 Nov 2026).
The last tile zoom is read off the basemap's style, so each basemap gets its
own; a style with no vector source never reads as enlarged.

Tapping it opens a flyout (`#map-zoom-flyout`) into the crook between the
stack and the date row, where the legend card opens:

- **− and +**, 44 px targets, zooming out and in by one step. − is
  disabled at the map's minimum (z4), + at its maximum (z18). They are the
  single-pointer alternative to pinching (WCAG 2.5.1).
- **One line of explanation** at the top: "Some features are only
  available at certain zoom levels."
- **A vertical scale**, + over −, across the map's whole zoom range,
  every whole level numbered to the left of the line with a small dot on
  it, and a marker at the camera that reads out the camera's zoom to one
  decimal — rounded down, so camera 12.97 reads 12.9 beside a face of 12
  (Hugo, 2 Nov 2026; `zoom_control_core.markerZoom`).
- **Each zoom-gated feature, named in a column of its own** with its
  threshold, and tied by a **curved connector** to a node on the line at
  the level it becomes available: **Route slope angle ≥14** (§3.4a),
  **Steep terrain ≥12** (§3.5b, in either of its modes), **Wildlife rest
  zones ≥11**, **Region selector ≤10** (§1) and **SAC ski touring ≥9**.
  A label sits level with its gate where there is room; where labels
  would collide — z9–z12 hold four, and two gates can share a level —
  they spread into one evenly spaced group centred on their levels, and
  the curves fan back to each level (Hugo, 2 Nov 2026;
  `zoom_control_core.labelRows`). A feature, its curve and its node are
  strong while the camera is at a zoom where it is available, and muted
  otherwise — whether or not it is switched on, because the scale
  answers "what can I do at this zoom". The rows stay put; only the marker
  and the styling move as the map zooms.
- **Each row is a button** that eases the map to its threshold, so the
  marker travels to the row tapped; the flyout stays open.

The designer notes behind this (Hugo, 18 Oct 2026): the overlay is mainly
explanatory, pinch stays the main way to zoom, and no locks, checkmarks or
second lines of description — a description under each name was tried and
judged distracting.

The gates come from one registry, `window.pwaZoomGates` in `map.js` —
`list()` answers `{key, zoom, upTo}` per gated feature, `upTo` for the one
that holds up to its zoom rather than from it — so a fourth feature is one
entry there and one label in the control's strings template.

The flyout is one overlay among the others: opening it closes any open
sheet, menu or card, and opening one of those closes it
(`window.pwaMapOverlays`). An outside tap and Escape close it.

Under `DEBUG` the flyout ends with the **camera zoom** to two decimals. The
control replaced a DEBUG-only readout in the same slot, and that figure is
what work on the download bands (z0–7 shared, z8–9 near, z10–14 the area)
needs: how close the camera is to the next whole zoom.

---

## 3.7 The overlay panels, and why they differ by viewport

Downloads, Favourites (Saved, since SNOW-1481), Field observations and
Routes each open a panel from their own roundel in the bottom-right stack
(the binoculars start a new observation since SNOW-1578, and the list is Saved › Observations). The four share one shape — a
header carrying the roundel's own mark, a list of what the user has, and an
"add" call to action — and **two layouts**, chosen by viewport width at the
`sm` breakpoint (640px). The weather sheet is built on the same
`_overlay_sheet.html` primitive and follows the same two layouts.

Each carried a fourth part, a footer switch labelled "Display on the map",
until SNOW-904 made §3.6's layers menu the sole control for every layer. The
switch is back, labelled "Show on the map" and bound to the same setting as
that layer's menu row (`static/js/map_panel_overlay_switch.js`), so flipping
either moves the other; the menu stays the one place listing every layer
([`decisions/map-controls-are-two-groups-without-an-on-map-marker.md`](decisions/map-controls-are-two-groups-without-an-on-map-marker.md)).

**Below `sm`, a panel is a docked sheet**: full-width, anchored to the
bottom edge, covering the map beneath it. That is the right shape on a
phone. The list is the thing being read, a phone has no room to show it
beside anything, and bottom-docked puts it under the thumb — the same
convention every native mobile sheet uses. A panel inset into a 375px
viewport would be a small box floating in a map the user cannot see much
of either.

**At `sm` and above, a panel is inset**: width-capped and positioned clear
of the season scrubber below it and the roundel column to its right, so
the map stays usable beside it. On a desktop the map is large enough that
covering it would be the loss, not the list — a user comparing a
favourite against the danger fill under it needs both on screen at once.
The inset is measured at open time from the real furniture rather than
guessed, so it stays correct as the scrubber and the roundel stack change
size (`static/js/map_overlay_bounds.js`).

**Which side (2026-10-21).** On a desktop a panel docks on the side of the
thing that opened it. The region, resort and weather sheets describe a
**selection** — something tapped on the map or picked from search — so they
dock down the map's **left**, under the search pill, in the same 400px
column as the route panel: picking a place in search and having it open on
the far side of the map read as discordant, and the left column now means
"what you have selected". Their top is the pill row's bottom plus 8px and
their floor is the date row, like every panel. While one is open the
bottom-left stack (zoom, compass, help, legend, date row) stays put and the
panel covers it; a reader who wants those controls closes the panel. What
the roundels open (the legend card, the zoom flyout, the calendar) still
opens beside the column. The slopes notice withdraws for it, and search's
results drop over it. A region framed from search lands beside the column,
not under it. The lists and forms — Downloads, the terrain filter and the
layers sign-in — stay inset on the **right**, beside the roundel column that
opens them, with the layers menu. The partial's `side="left"` is what marks
a selection sheet.

**Saved docks left too (SNOW-1481).** The star opens Saved — the favourites,
routes, trips and report sheets as one panel — and it docks in the same
left column under search, though its roundel is on the right: an exception
to "beside what opened it", Hugo's call, so that Saved sits where the
installed app's Saved sits and the selection column holds the reader's own
lists as well as what they picked
([why](decisions/saved-is-one-panel-on-every-screen.md)). The binoculars
open the observation form straight away (SNOW-1578), and the form, from
them, from Saved › Observations' +, from the hold bar or from a region
sheet, opens in the same sheet.

**One sheet design below `sm` (SNOW-1486).** In the app and a phone
browser alike, every map sheet is one card (Saved, Today, Help (the "?"
menu), New pin and, since 15 Nov 2026, the object sheets): the
same 12px inset each side, card corners and glass shadow, and a header of a
grab handle, then the title and × on one row. Saved is titled **Saved
items**, its tabs on the row below with the + beside them. Every sheet
shares one height mechanic: **peek** is one height for all, the title
row and nothing more (80px),
**half** fits the content up to half the screen and is offered only when
the content is taller, and **full** fits the content up to just under the
date row, so any sheet whose content overflows stands exactly as tall at
full as every other. Saved opens at half so the map stays in view; a drag
down from its lowest detent, or its ×, closes
it. It hides no roundel, so at half it may sit over part of the right-hand
roundels. New pin, the report form and the saved confirmations
(`data-sheet-fit`) and Help are as tall as their content, never past
the date row; New pin's and the report form's handle does not drag, so a
swipe never loses what was typed. Help closes on a drag down its handle
([why](decisions/one-sheet-design-on-a-phone.md)).

**This difference is deliberate, and it is not a bug in either direction.**
"The panel covers the map on my phone" and "the panel sits beside the map
on my laptop" are both the intended behaviour. Both layouts are
bounded and scroll internally: a panel never grows past the viewport and
never pushes its own content off-screen, whatever the list contains.

**Detents on phones (SNOW-1097).** A sheet built on `_overlay_sheet.html`
may declare up to three detents, and below `sm` it then rests at one of
them instead of growing with its content: **peek** (a short summary, the
ground still in view), **half** (the detail beside the map) and **full**
(the map covered, the body scrolling). A handle at the top drags it between
them, a flick carries it past the nearest, a drag below the lowest closes
it, and a press on the handle steps it up, so a keyboard user reaches all
three. While it rests at peek or half the map's camera is padded by its
height, so a fly-to lands above the sheet; a padding change waits for a
camera already in flight, so it never cancels one. A detent sheet is the
inset card above (it was full width and flush on the screen's foot until
15 Nov 2026), takes the shared heights, and slides up from the foot when
it opens. **Nothing on the map moves or
folds for it**: the sheet covers whatever is under it, and the furniture is
where it was when the sheet closes. A sheet declares only the detents it
can use, and only an object you tapped on the map declares any, with one
exception: the Saved card's peek, half and full (above). **Any other list
opened from a roundel uses none**, because the roundel that opened it
is what closes or switches it (on a phone the full-width panel covers a
tall list's roundel and the reader closes it with its ×, by choice,
SNOW-1106), and **a form uses
none**, because a swipe must never discard a half-written report. Content can narrow them further for what it holds
(`data-sheet-detents`): the region sheet drops full on a day with no
bulletin. At
`sm` and above detents change nothing. The rule above for the docked phone
sheet still holds for every sheet that declares no detents. Why:
[`docs/decisions/sheet-detents-are-phone-only.md`](decisions/sheet-detents-are-phone-only.md).

**One bottom sheet at a time.** On a phone every detent sheet docks to the
same foot of the screen, so opening one — the route sheet included — closes
any other that is open. On a desktop the same four share the left column
(above), so the rule holds there too: a region picked while a route is
open closes the route panel, and opening a route closes the region sheet. Which overlays can be open together, and at what
zoom a tap does what, is in [`map-surface.md`](map-surface.md).

### 3.7a Pressing a row's name frames its place

On the three panels whose rows are **places** — routes, favourites
(a dropped pin or a saved resort) and field observations — a row's name is
a control: pressing it takes the map to that item. A route fits to its
whole track; a pin and a report centre at a scale where the pin arrives
named and inside its danger-rated region.

Three things happen together, and each is part of the answer rather than a
side effect:

* **the overlay switches on** if the user had it off. Flying to a route
  with its layer hidden lands on an empty map, which reads as a broken
  button rather than as a hidden layer. This writes the same persisted
  preference the layers menu's own row writes;
* **the panel closes.** Below `sm` it covers the map entirely (see above),
  so a camera move behind it would be invisible on the device most likely
  to be holding it open. It closes at every width, because one behaviour
  is easier to describe than two, and the roundel that opened it is one
  tap away;
* **the camera moves**, and never *out* for a point — a viewer already
  closer than the framing zoom chose that scale. A route is an extent, not
  a place, so fitting one may legitimately zoom out.

The **downloads** panel has no such control: its rows are basemap areas,
not places, and its own "zoom to this area" question is already answered
by the map behind it.

This does not open the item's own detail — the favourite's place sheet, or the
route's panel — which a tap on the pin or the line does. The three panels
share one row, and only one of the three could offer a detail surface at
all — the community-reports feed is anonymised and carries no identifier a
row could name — so the gesture means the same thing on all three rather
than more on one.

**Saved › Trips** differs (SNOW-1570): a row's name, a plan's or a
trip's, opens the trip's own page, which is the one home for a plan and a
trip, as every card and row in Your trips does. The row's "…" menu leads
with **View on the map**, for anyone on the trip, which opens the trip on
the map (Hugo, 2026-11-25): in one tap Saved closes, the trip's line is
drawn, and the trip's panel opens: the one a tap on the line opens, with
its menu and its Trip notes. The line is framed as a route's is, clear of
the search pill and the panel. There is no page load, the address bar
stays on the map, and no banner shows as well (one object sheet at a
time). A trip already drawn gives way to it, so the map shows
one trip at a time.
**On the trip's day** (SNOW-1579): viewing a trip moves the date row to
the trip's day, without writing it to `?d=`, so the danger, weather and
other dated layers are that day's; a day older than the map's data shows
the date row's usual no-data state. The panel shows the line and its
profile with no times (no Time line, no stop marks): those are on the
trip's page. When the viewer saved a route from the trip, the map selects
that route in the routes overlay instead of drawing the trip's line.
Closing the panel, or opening another route or object in its place,
takes an unsaved trip's line off, leaves a saved route drawn, and puts
the date row back on the day it showed before the first trip (a bare
address bar stays bare). A day picked while the panel is open keeps it
open. A route tapped on the map or opened from Saved › Routes leaves the
date row alone. The panel's menu has **Open the trip**, under Zoom to
route, for anyone on the trip: the way to the trip's page. View on the map
is a real link to `/map/?trip=<uuid>`, so a middle-click or a new tab is
an ordinary arrival, which opens the same panel, framed the same way
(SNOW-1579 retired the arrival's banner, which named the trip and led
back to its page: the panel does both). A trip that cannot be
read says so in a toast (`static/js/trips_panel.js`,
`window.pwaTripOpener` in `static/js/map.js`). The trip page's **Add
observation** is `/map/?trip=<uuid>&observe=1`: the map opens the trip
with its panel and starts the panel's Add observation, and both
parameters are stripped.

**Every trip action, on any day, from the trip itself** (Hugo,
2026-11-26). A trip's panel, plan or tour, past or future, has a row of
compact buttons under its header: **Add observation** for anyone on the
trip, organiser or participant, and beside it the organiser's **Add trip
notes** (a plan) or **Edit trip notes** (a tour). There is no date gate.
Add observation is the report flow with the trip on it, as the Trip notes
sheet's + Add observation is: the panel closes, the map frames the trip's
line, which stays drawn, and Place pin, then Add observation, opens the
form. Cancelling the placing, or closing the report sheet after Save or
without it, opens the trip's panel again, read afresh, so its list shows
the observation (one still queued lists itself once it is sent). The
panel lists the trip's notes and the observations filed for it, on a plan
as on a tour. A link-holder's panel has none of this.

The trip's row in Saved › Trips offers the same, after View on the map:
**Add observation**, then the organiser's Add or Edit trip notes and
Upload GPX, then the row's own order (a tour's Plan a trip, Share, a
tour's Edit route, Rename, Delete). A participant's tour has a "…" of View
on the map, Add observation and Plan a trip; a participant's plan a "…" of
View on the map and Add observation (interaction principle 5). The row's
Add observation opens the trip on the map with its panel, then starts the
panel's Add observation.

**Nothing closes a trip** (SNOW-1569). A plan and a trip are one object:
it counts as a trip, on any day, as soon as it holds trip notes, at least
one observation or a GPX **with times**, and taking all of those away
makes it a plan again. The Trip notes sheet saves its notes with **Save**,
like any other field; there is no Submit. A GPX with times into a plan
dates it by the recording's start; a trip that had already happened keeps
its day. A GPX without times replaces the line and clears the times, and
a plan never carries times. Adding or removing an observation, saving
notes or uploading a GPX re-reads the trip's panel and the Saved › Trips
rows straight away, and a plan or trip lists under Coming up or Earlier
by its date
([why](decisions/a-trip-is-a-day-a-route-is-a-line.md#one-object-derived-happened-no-submit-snow-1569)).

## 3.8 Overlay roundel state — is it on the map right now?

Each of the overlay roundels — downloads, field observations and, since
SNOW-687, routes — states whether **its own** overlay is currently drawn, in
its accessible label ("Your routes — shown on the map"). The star did too
until SNOW-1481: it opens Saved, four lists and no one layer, so it carries
no overlay state; its `aria-expanded` says whether Saved is open. One
signal, one meaning, on all of them. **Nothing on the roundel draws it**:
the coloured rim that used to was removed with the two-capsule column. A
rim on one roundel inside a shared capsule read as a selected tab, and the
layers menu already answers "what is on my map" in one place
([why](decisions/map-controls-are-two-groups-without-an-on-map-marker.md)).

The state (`data-overlay-shown`, painted by
`static/js/map_roundel_overlay_state.js`) is live rather than a snapshot: it
follows the layers-menu row and the panel's "Show on the map" switch, and
also anything else that takes an overlay off the map — positioning a pin
clears every overlay for the duration. It survives a basemap switch, which
re-draws every layer.

(Turning Bulletins on used to switch the downloaded-area squares off, the
two paint the same polygons. SNOW-663 ended that: the squares are a hatch
the danger colour reads through, and the two overlays are now independent.)

**The label states what is drawn, not what was asked for.** Switch an
overlay on with no data to draw — offline, first enable, a fetch that
fails — and the row and the switch stay ON (the setting took, and will be
restored next time) while the label says it is not shown, because nothing
reached the map.

The downloads roundel used to carry a different signal — "this device
holds at least one downloaded area" — which is a fact about storage, not
about what is on the map. It was removed rather than kept alongside: two
meanings on one roundel is unreadable, and the downloads panel answers the
storage question properly with a list, per-area sizes and a budget bar.
See [`offline-map.md`](offline-map.md).

---

## 4. What the basemaps represent, and why you'd choose one

The **basemap** is the geographic backdrop under all the region and UGC
layers — the terrain, roads, place names, and relief the coloured regions
sit on top of. It is purely context; it never carries a danger rating.
The basemap picker is the **Basemap** section of the layers menu, opened
from the stacked-layers roundel in the bottom-right column (§3.6a), and the
choice persists per-device.

| Basemap | What it is | When you'd use it |
|---------|------------|-------------------|
| **Winter map** | swisstopo's winter basemap inside Switzerland, carried on across the Alps as OpenStreetMap in the same style, with our relief and contours ([why](decisions/the-winter-map-beyond-switzerland-is-restyled-osm.md)). Labelled "Swisstopo (CH)" until 23 Nov 2026. | The default. Ski runs, contours and winter features across the Alps, most detailed in Switzerland, and the map on which the region outlines past Switzerland are drawn ([why](decisions/boundaries-follow-the-basemap.md)). OpenFreeMap was a choice of its own until SNOW-1615 ([why](decisions/openfreemap-is-a-data-source-not-a-map-choice.md)). |
| **IGN (FR)** | IGN's "Plan IGN" vector style. | The French equivalent; blank outside France. |
| **basemap.at (AT)** | Austria's national basemap. | The Austrian equivalent; blank outside Austria. |
| _Swisstopo light_ | A lighter swisstopo style. | Available as a deployment-level default (`BASEMAP=swisstopo_light`); not surfaced as a picker option. |

The EAWS boundary outlines follow the chosen basemap's coverage, not the
enabled providers (SNOW-891): a national basemap draws its own country's
outlines only, because an outline past the border would delineate ground
no tile covers.

Switching basemap re-draws the backdrop and re-installs every region and
UGC layer on top, preserving the current selection and scrubbed-to date.
The basemap origin is configurable by environment variable, so moving to
a self-hosted tile server is a config change, not a code deploy. Basemap
tiles are cached opportunistically for offline use (see §6); the danger
data never is.

Each basemap also has an **identity colour**, shown wherever a downloaded
area is — the download roundels' fill and a swatch on each row of the
"Manage downloads" sheet — so a device holding several downloaded areas
under different basemaps can tell them apart. Both download roundels (the
per-region one, and the custom-area one in the bottom-right stack) always
paint the ACTIVE basemap's colour, never a basemap some earlier download
happened to use — a control sitting on the Swisstopo map is never painted
in IGN's colour, whatever is stored underneath it. Per-area basemap
identity is the "Manage downloads" sheet's job, one tap away. The
downloaded-areas overlay follows the same rule: with "Display downloaded
areas" on, it draws the ACTIVE basemap's downloaded tiles in that basemap's
colour and no other basemap's, and switching basemap repaints it with the
new one's areas rather than switching it off. Two basemaps' squares over
the same ground would describe neither basemap's coverage. The per-region
download roundel goes one step further: switch basemap after
downloading a region and its roundel doesn't just go quiet — it shows a
distinct "downloaded, but for another basemap" ring, in that OTHER
basemap's colour, that a tap turns into a download for the basemap now
showing. Nothing was lost by switching; the roundel now says so instead of
reading as data loss. See [`offline-map.md`](offline-map.md)'s "Download
basemap" and "Manage downloads" sections for the mechanism.

---

## 5. The timeline scrubber

The scrubber is a horizontal timeline on the map's bottom-left row that
turns the map from "today" into "any day of the latest bulletin run". Its
track follows the data, not a fixed season (SNOW-1431,
[`decisions/date-windows-follow-the-data.md`](decisions/date-windows-follow-the-data.md)):
it runs from the first rated day of the latest **bulletin run** (rated days
with no gap of more than 60 empty days) to the later of that run's last
rated day and today. The thumb defaults to today, which is always on the
track, so the timeline is on screen in every month — in August its track
ends in an empty stretch up to today.

**It is a timeline of that run, and only that** (SNOW-794). It is shown
only while the day the map is showing falls on its track
(`data-on-track`); a calendar pick before the run started has no position
there, and a thumb clamped to the start would be a lie. The calendar
answers for those days instead. Two controls, each honest about its own
job.

**It is desktop-only.** At 148px a winter is under a pixel a day and a 40px
fingertip covers 57 of them; it was never a date control on a phone. Below
640px it is not rendered, and nothing is lost with it — the calendar grid
carries the danger-by-day colour that was the only other thing it offered.

- **Scrubbing.** Dragging the thumb to a date re-colours every region
  from that day's ratings, so the visitor can see how danger evolved
  across the run — a cold snap, a storm cycle, a thaw. The open detail
  surface follows the scrubber, re-fetching the bulletin for the
  scrubbed-to date so the text always matches the colour.
- **Timelapse.** A play button steps through the track automatically,
  animating the choropleth day by day as a time-lapse of the winter.
- **Derived layers follow.** The bulletin-groupings layer re-dissolves for
  each scrubbed date (it only redraws once the scrubber settles, so it
  never thrashes during a drag or playback).
- **Performance.** The whole track's ratings are fetched once, by the
  scrubber's own initialisation on every cold load (it needs the date
  range to leave its loading state — SNOW-234; SNOW-793 measured that it
  was never lazy), and served from memory thereafter, so every scrub and
  all playback render instantly. Separately, and off that promise, a cold
  map load fetches one day's ratings — the `?d=` day, or today — to paint
  the choropleth, keeping first paint small.
- **Jumping to a day.** Dragging is fine for "show me the storm week" and
  poor for "show me the 16th": the track is a few hundred pixels wide and
  a winter's run is months long, so a pixel is about a day. The date pill
  in the bottom-left row opens a month grid beside it (SNOW-792/794) and
  picking a day goes there exactly.

  **The calendar reaches further than the scrubber does.** The scrubber is the
  latest bulletin run; the calendar runs from the start of the archive to the last day the
  data covers, because the map carries weather as well as bulletins and a day
  in September has something to show even though no bulletin covers it. The
  days with a bulletin are filled inside that range, so the grid tells you
  where the bulletins are without refusing the days either side.

  **Both ends follow the data, including the far one** (SNOW-927). The
  ceiling was today until the evening bulletin — which forecasts tomorrow —
  made that the one published day the picker would not open. It reaches
  tomorrow from about 16:00 and stays at today when no evening bulletin is out, capped a few days
  out so a mis-dated row cannot widen the grid by years. Which day the map
  *defaults* to is a separate question with a separate answer: always today.

  **The grid carries the danger colour too** (SNOW-794). Once a region is
  focused, each day is filled with that region's rating in the EAWS palette
  — the same fact the scrubber paints into its track, and the same
  saturated colours the bulletin page's own danger calendar uses. A day
  with no bulletin keeps the plain tint, so a gap still reads as a gap. This is what makes dropping the scrubber on a phone
  honest rather than a loss.

  **The date control is one control.** The readout that says which day the
  map is showing and the button that changes it are the same pill, in the
  bottom-left row on a desktop and in the top row on a phone (§1), where
  its calendar drops down beneath it. They were two, a screen apart — a
  readout you could not press beside a button that did not say what it
  would show.
- **Shareable.** The scrubbed date is reflected in the URL (`/map/?d=YYYY-MM-DD`),
  so a specific day's map can be linked and reloaded, today included. An
  empty querystring means **today** (SNOW-793): the map opens painted for
  it and the date ribbon names it, so a bare link keeps meaning "today"
  rather than pinning to the day it was copied. What SNOW-660 removed and
  what must not come back is the *derived* default — the last populated
  day, which with no bulletin today painted one polygon that nothing on
  screen explained.

---

## 6. Other behaviours

**Search.** The header hosts a client-side autocomplete over the regions
and resorts already loaded, so there are no extra round-trips. Matching
is accent-insensitive, prefix matches rank above substring matches, and
each result carries a "Region" or "Resort" badge to disambiguate places
whose region and resort share a name (e.g. Davos). Selecting a result
routes through the same selection path as a map tap. On a phone search is
a roundel in the top row that opens across it (§1); opened with an empty
field it lists the signed-in reader's favourited resorts, read from the
favourites feed (fetched for search when the favourites layer is off), and
pinned regions — the same loaded list as the pin roundel, so the two cannot
disagree — and typing replaces them with matches. A pick there frames the region above the sheet it
opens, and the field empties so the pinned list is there next time.

**Placing a pin clears the map.** Positioning a pin is a precision task, so
while it is in progress the map shows nothing but the basemap and the pin
being placed: the choropleth, every region outline, bulletin groupings,
resort pins, other people's reports, existing favourites, and any open
popup all disappear. The instant the pin is submitted or the flow is
cancelled, every layer returns exactly as it was — an overlay the visitor
had switched off stays off. This applies to all three placement flows:
adding a favourite, filing a field observation (from the placing step's
bar until the form is sent or cancelled), and the
staff Edit-resorts tool (from dropping the draft pin until Save or
Cancel).

**Marker tap priority.** Favourite, community-report, and cluster markers
sit above the choropleth. A tap resolves to exactly one target in this
order: **overlay controls → markers → resort pin → region fill → empty-
area deselect.** Tapping a favourite or community pin activates that
marker and never also selects the region underneath it. Resort pins are
the deliberate exception — because a resort is a proxy for its region,
tapping one still selects that region.

**Offline / PWA.** The map is a Progressive Web App and is installable to
a home screen. The service worker caches the app shell and the region
geometry so a second visit paints instantly, and caches basemap tiles for
areas the user has actually browsed. Safety-critical data (danger
ratings, bulletin text) is never shown as if it were current when it is
not: every reading carries freshness headers and is shown as explicitly
stale or expired past its horizon, on the principle that a stale avalanche
rating presented as fresh is worse than no rating
([`offline-first.md`](offline-first.md)). Two offline aids close the gaps
this leaves:

- Favourites, community-reports and routes overlays get a client-side
  write-through cache so they still render offline once fetched
  (favourites and routes never expire on read-back; community reports
  re-apply their 48-hour age filter). When an
  overlay can't load and nothing is cached, a small "unavailable offline"
  toast explains why rather than the toggle looking broken.
- **Area downloads** — a region's download control in the readout chip, or
  "Download a custom area" in the downloads sheet (SNOW-492/521/634) — pin
  the basemap tiles for that area plus its content (the bulletins for a
  window of days and the weather locations inside it, SNOW-953). It is an
  explicit, bounded action — not a background download — and the downloads
  sheet lists, renames and forgets what is held.

When the basemap style itself can't be fetched offline, the map falls
back to a plain background so the SW-cached region colours still paint
instead of showing a blank canvas.

**Edit-resorts mode.** `/map/?edit=resorts`, open to superusers only, is
the staff tool for placing and correcting resort coordinates (§3.2);
`/map/?edit=locations` (SNOW-755) is its sibling for the curated location
estate. Both URLs are safe to bookmark: for everyone else they silently
render the normal map.

---

## Related documents

- [`map-surface.md`](map-surface.md) — zoom bands, what a tap does, and
  which overlays can be open together.
- [`map-and-api.md`](map-and-api.md) — implementation reference: the map
  JS, the `/api/` endpoints, the caching and payload contracts.
- [`offline-map.md`](offline-map.md) — PWA shell, service worker, cache
  strategy, "Cache this area", kill switch.
- [`offline-first.md`](offline-first.md) — offline-first compliance index
  (version/freshness headers, mutation queue, reset).
- [`compressed-views-rating-rule.md`](compressed-views-rating-rule.md) —
  the peak-rating rule the choropleth and tooltip follow.
- [`feature-flags.md`](feature-flags.md) — the three flags in the manifest
  (`sync_log`, `debug_log`, `what3words`; none gates a map layer), and how
  flags are added and removed.
- [`glossary.md`](glossary.md) — domain term → code symbol map (EAWS
  tiers, MicroRegion, FieldObservation, Resort, RegionDayRating).
