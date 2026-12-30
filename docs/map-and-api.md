---
name: map-and-api
description: /map/ (public:map) MapLibre choropleth, scrubber, calendar, overlay registry, /api/ endpoints (ratings, geojson, groupings), routes.geojson
status: current
last-reviewed: 2026-12-23
---

# Map page and JSON API

`/map/` (`public:map`) renders a MapLibre GL JS choropleth of the EAWS
avalanche regions — Switzerland at first paint, France, Austria and Italy
one row away in the layers menu. Tapping a region selects it — outline,
season ribbon, readout chip (breadcrumb + danger swatch; a press reopens
the region sheet, SNOW-1173) and the `#CH-4115` URL fragment — and opens
the **region sheet**, the bulletin page's own body, as a bottom sheet on a
phone and the inset panel at the right on a desktop; tapping it again, or
tapping empty map area, deselects. Selecting a region deliberately opens
**no** popup. The region detail popup that used
to — `openRegionPopup` and its whole state machine — was **deleted in
SNOW-895**. Its trigger had been removed long before, because it covered the
terrain the visitor had just tapped, and what remained was unreachable: nine
live calls into its teardown helpers that were all permanent no-ops.

Its **endpoint** did not go with it. `api:region_summary` stayed live as
the source of the chip's region panel (SNOW-801, SNOW-879) until SNOW-1173
retired that panel; nothing on the map reads it now, and the region sheet
(`public:region_sheet_partial`) is the surface that answers "tell me about
this region".
The map is served at `/map/` by `map.views.map_page`; `/` is the static
homepage, which 301s map-state requests here. The template (`apps/map/templates/public/map.html`)
extends `base.html`. Static assets are the `static/js/map*.js` set (see
"Module layout" below) and `static/css/map.css`.

### Module layout (SNOW-610)

`map.js` was one 9,192-line file until SNOW-610 split it along the eleven
IIFE seams it already contained. It is now the boot IIFE alone — style and
overlay install, region select, popups, markers, search — and the surfaces
are siblings (`MAP_BUNDLE` in `tests/js/_load_map_bundle.js` holds fourteen
entries: the three declaration files, `map.js`, and ten surfaces). `map.js`'s own header carries the full list with a line on
what each file owns; `static/js/bundles/map.txt` and `map_surfaces.txt`
carry the order, and `map.html` renders them with `{% js_bundle %}`
(SNOW-1412, [decision](decisions/the-map-page-ships-one-script-bundle.md)).

**The order of those tags is load-bearing.** These are classic scripts, so
they share one global lexical scope: a top-level `let`/`const` in one file
is readable from a later one as a bare identifier, but sits in the temporal
dead zone until its own script has run. Every IIFE runs at parse time. So
the three declaration files — `map_state.js`, `map_basemap_downloads.js`,
`map_shared.js` — load before `map.js`, and the ten surface files after
it, in the order they held inside the single file (the last two,
`map_region_panel.js` and `map_calendar.js`, were added after the split).

Modules *outside* this set (`map_layer_sync_status.js`, `favourites.js`,
`routes.js`) must reach the shared state through `window.snowdeskMapState`
instead — and the surface modules among them are loaded from their own
surface partials rather than from the bundle's contiguous run, so they are
not members of `MAP_BUNDLE`. (`routes.js` reads no map state at all: a
route's geometry comes out of the uploaded file, so it reaches the map only
through the frozen `window.pwaRoutesOverlay` bridge SNOW-687 added.) The distinction is not stylistic: a top-level `let` lands in the global lexical
scope but **not** on `window`, which is how `map_layer_sync_status.js` read
`window.MAP` for its entire life and always got `undefined`. See
`map_state.js`'s header.

`tests/js/_load_map_bundle.js` models the same order for Vitest, which
would otherwise evaluate each file as an ES module and module-scope every
one of those shared bindings.

### The map's date picker (SNOW-792)

`map_calendar.js` is the tenth surface, loading after `map_scrubber.js`. It
renders a month grid so a visitor can name a day instead of hitting it with
a drag — the scrubber track spans the latest bulletin run through today in
a few hundred pixels, so a pixel is about a day and a release snaps to whichever rated day
is nearest.

**The button and the panel are in the same place** — SNOW-794 moved both.

The tap target is the map's date control: one pill in the bottom-left stack
that both SAYS the day and OPENS the picker. It used to be two things a
screen apart — `#map-date-ribbon` in the bottom-left row said the date, and
`#map-calendar-toggle`, a transport button in the scrubber's row, changed
it. Both ids survive, nested, so `map.js` still writes the date into the
readout and `map_calendar.js` still binds the toggle; only the boxes moved.

The panel followed its trigger. It was a `position: fixed` sheet in the
bottom-RIGHT slot, sharing geometry with the favourites, observations and
routes sheets on the reasoning that every panel over the map should appear
in one place. Once the trigger moved left, that rule cost more than it paid:
a panel opening on the far side of the map from the button that opened it.

It is now an absolutely-positioned card inside `#map-legend`, opening into
the crook of the corner that stack and its bottom row make — clear of the
roundel column to its left and the date row beneath it, on the same two
offsets `#map-legend-card` uses. It is no longer handed to
`window.pwaOverlayBounds.positionSheet`: there is no floor to measure when
the anchor is the row's own box, and the anchor moves with the row. The
bottom-right sheets still use that module.

**What `positionSheet` measures changed with it.** The floor was
`#season-scrubber`, back when that was a full-width bar across the foot. The
scrubber now shares the bottom row rather than owning a bar, and is absent
entirely below 640px (and, before SNOW-1431, off-season) — where its rect reads all zeros and put
the floor at `-8`, sending every sheet on the map to the top of the
viewport. It measures `#map-date-row` instead: always present, always
lowest.

**It owns no commit path.** Picking a day dispatches `snowdesk:scrub-to`
`{date, source}`; `map_scrubber.js` listens and passes it to `commitDate` —
the same function a drag release calls, so the repaint, the `?d=` write and
the outgoing `snowdesk:date-changed` are identical either way. Two surfaces
writing the URL is two places for the URL and the paint to drift apart.

**The boot guard is the calendar's rule, not the scrubber's** (SNOW-794).
`map_scrubber.js` used to refuse a `?d=` outside the season on boot and on
back-navigation. The ratings payload is the whole archive, so the picker
pages back years — and a day it offered was committed on the click, then
refused on reload, leaving the map uncoloured while the URL and the grid
both named it. `isSelectableDate` replaced `isInSeason`: parseable, and not
in the future, which is exactly what `buildMonthGrid`'s `max` enforces.

That event name is a revival. It was the season ribbon's click-to-scrub
contract until SNOW-615 retired it: the ribbon cells stopped carrying click
handlers when they moved into the scrubber track, leaving `map.js` with a
listener no one dispatched to.

**What it offers is not the season.** Every day the site holds data for,
earliest to latest — both ends read off the ratings payload
(`earliestKnownDate` / `latestKnownDate` in `static/js/calendar_core.js`).
The season is a highlight inside that range, not a fence around it.

SNOW-927 moved the ceiling. It was *today*, on the reasoning that nothing on
the map can answer for a day that has not happened — but a bulletin can: the
evening issue forecasts tomorrow, so from about 16:00 the payload carries a
day the picker was greying out. The ceiling now follows the data, capped a
few days out as a guard against a mis-dated row, and stays at today off
season when the payload stops months back. The *default* is still today and
only today — see
[`decisions/map-defaults-to-today-not-the-last-rated-day.md`](decisions/map-defaults-to-today-not-the-last-rated-day.md),
which draws that line.

That distinction is the second thing this ticket got wrong and fixed. The
first draft made the season the selectable range, which stopped being right
the moment the map grew a weather layer: weather has an answer for a day in
September, and the picker could not reach it at all.

SNOW-794 finished the thought. An out-of-season date used to park the thumb
at whichever end of the track it was past — called "the honest reading of
the season ran out" at the time, and it was not: the URL said July and the
thumb said April. The scrubber is now simply **not shown** for a day off its
track (`data-on-track`, server-rendered as `scrubber_on_track` and kept
current by `static/js/map_scrubber_reveal.js`), so the calendar is its
reveal. A control that cannot answer is better absent than wrong. Since
SNOW-1431 the track runs from the latest bulletin run's first day through
today, so today is always on it and the guard only hides the scrubber for a
calendar pick before the run
([`decisions/date-windows-follow-the-data.md`](decisions/date-windows-follow-the-data.md)).

**The grid carries the danger colour.** `buildMonthGrid` takes a
`ratings` map — date key to EAWS int for the focused region — and each day
cell is filled from it, in the saturated palette with the `--color-eaws-*-fg`
ink. That is the fact the
scrubber ribbon paints into its track, and moving it here is what lets the
scrubber be dropped entirely below 640px.

**The season tint is the only per-day mark.** A dot on the days actually
carrying a bulletin was built and removed: the thing it distinguished — a
gap in the archive inside the season — is an operator's concern, not a
visitor's, and a visitor who lands on such a day already sees an uncoloured
map. If you want to see where the archive is thin, query
`RegionDayRating`, not the picker.

The paging floor comes from the ratings cache rather than the server: asking
the DB for its earliest row would be a query on the home page's critical
path, and that page has a query-count budget ([`query-counts.md`](query-counts.md)).

The grid is built client-side (`calendar_core.js` holds the maths,
unit-tested in `tests/js/test_calendar_core.js`), so every word in it is
handed over by the server: `_base_map_context` supplies Django's own lazy
month and weekday tables, and the popup partial carries them as a
pipe-separated `data-months` attribute plus a rendered weekday row. Nothing
user-facing is a JavaScript literal — see [`i18n.md`](i18n.md).



**The order is enforced, not hand-maintained** (SNOW-647).
`tests/map/test_map_script_order.py` renders the map page (`public:map`)
and asserts its script sequence matches `MAP_BUNDLE`, that the bundle loads as one
uninterrupted run, and that declarations precede `map.js` while surfaces
follow it. Adding a map module therefore means editing two places — its list in
`static/js/bundles/` and `MAP_BUNDLE` — and forgetting either is a failing
test rather than a map that stops booting. A surface's scripts go in
`map_surfaces.txt`, never in the surface partial. `map.js`'s header list is prose and is
deliberately not asserted.

### One open overlay at a time (SNOW-658)

Thirteen surfaces float over the map, and only one is ever meaningful at
once: the layers menu (`basemap-menu`), the four UGC panels (downloads,
favourites, field observations, and routes since SNOW-686), the place
sheet a resort pin, a favourite pin, a place pin or the locate-me dot opens
(`place-sheet`; the anchored `map-detail-popup` went with SNOW-1519),
the legend card (`#map-legend-card`), the help
tour's coachmark (`#map-help-overlay`), the date picker (`map-calendar`, SNOW-792), the
first-launch intro (`#map-intro`, SNOW-1729; the tour offer,
`#map-tour-offer`, before it) and the weather sheet a
weather symbol opens (`#weather-sheet`, `map_weather_detail.js`, SNOW-761). Each registers with `window.pwaMapOverlays`
(`static/js/map_overlay_exclusivity.js`) — a name plus `isOpen()` and
`close()` — and calls `opening(name)` before it reveals itself; the
registry closes the rest. `MapSheet.attach` registers on a caller's behalf,
so the sheets that go through it need nothing of their own — which is how
the route detail sheet (SNOW-973; removed by SNOW-1095) joined the matrix
without an edit to any other surface.

The route rail (`#route-rail`, SNOW-1018; the only rail since SNOW-1065) is
deliberately **not** in the matrix.
A tap on a saved route opens it and nothing else — registering it would
close it the moment any other overlay announced itself. Its "…" menu is
Zoom to route → Zoom to point (while a point is placed) → Open the trip
(on a trip's panel) → rule → Plan a trip → Share → Download GPX → Send to
Suunto (Connect Suunto with no connection) → rule → Edit route → Restore
original (once the route has been edited) → Rename → Delete. The zoom
items and Open the trip need no owner, so a pending share or an SAC tour
not yet saved keeps them and loses everything past the first rule; Download
GPX needs `route_drawing` and the Suunto item `suunto_route_sync`
(SNOW-1535), each drawn only behind its flag, from the same three values
(`gpx_download_enabled`, `suunto_send_enabled`, `suunto_connected`) the
Saved routes row's menu reads, so the two offer the same things on the
same terms (`apps/map/views.py`'s `_route_rail_menu_context`,
`apps/routes/views.py`'s `_route_row_menu_context`,
`templates/includes/_route_rail_menu_items.html`). The Terrain item and
the route detail sheet it opened were removed by SNOW-1095. It closes on its
own ×, on Escape when no sheet, overlay or menu was open to take that
Escape (and no leg or point was open to take it first), on a map tap that
no marker takes, and after a claim or a delete.

It replaces the pairwise wiring the surfaces carried until then
(`window.pwaLayersMenu.close()` from the downloads sheet;
`snowdesk:map-detail-opening` / `snowdesk:favourite-detail-close` between
the popup and the favourites sheet) — three of the fifteen relationships
between six surfaces, each remembered by whichever ticket added the newest
one, with the report sheet in none of them. A surface added later gets the
whole matrix by registering, without naming a sibling;
`tests/js/test_map_overlay_exclusivity_surfaces.js` runs that matrix, so
one that forgets to register fails there.

Each panel's own roundel toggles: a second tap closes what the first
opened, matching the layers pill. The one exception is the help "?"
roundel, which since SNOW-1119 toggles **help mode** (`_map_help_mode.html`,
`static/js/map_help_mode.js`): every control named, a tap on one showing a
card instead of acting, and a sheet opened while it is on keyed with
numbered badges. Help mode is a mode, not an overlay — it does not register
with `pwaMapOverlays`; it closes every overlay as it starts and lets taps
on the map through, so a sheet can open under it. Its bar's "Walkthrough" button
is now the way into the tour (`snowdesk:map-help-requested`), which
re-opens from step 1 as the "?" itself did from SNOW-457 to SNOW-1118.
(Between SNOW-535 and SNOW-1117 the "?" opened the welcome panel.) Each
control's card and each sheet's key links to its `/help/` topic;
`static/js/help_topic_anchor.js` opens the collapsed topic the link names.

The intro registers because it appears by itself, over a map the visitor
may already be using: opening any other overlay closes it, and it closes
without recording an answer — being displaced is not the visitor saying
"not now", which is what Get started, Show me and Escape mean. It still
counts as seen.

The legend, the coachmark and the (since removed) fill flyout joined last, and none was
covered by the outside-click dismiss it already had: their toggles call
`stopPropagation` (without it the opening click reads as a click away), so
no other surface's document handler ever saw them open, and a surface
opened programmatically — the downloads panel from its roundel, the detail
popup from a MapLibre canvas event — reached no document handler at all.
The fill flyout had a third dismiss path, an observer that closed it when
the collapsible strip hid the roundel it was anchored to, and SNOW-664 gave
the layers menu the same observer once `#basemap-pill` moved into that
strip. Both are gone: the fill flyout became the layers menu's "Bulletin
opacity" row, and `#basemap-pill` sits in the "map" capsule, which nothing
folds (the "yours" capsule and its chevron were removed by SNOW-1520), so
the menu can no longer be orphaned (see
[`decisions/map-controls-are-two-groups-without-an-on-map-marker.md`](decisions/map-controls-are-two-groups-without-an-on-map-marker.md)). The
coachmark closes
without persisting `snowdesk.map.help`: being displaced is not the user
saying "seen", which is what Done / Escape / "×" mean. Registering it is
safe because every tour step targets map chrome — a roundel, the date
control, a tab of the installed app's bar — with two exceptions the tour
arranges itself, each an entry in `map_help.js`'s `ACTIONS` (SNOW-1525). Its "Tap a
region" step (SNOW-1118) asks map.js to select a region
(`snowdesk:map-help-show-region`), which on a phone opens the region sheet
the step points at; the tour ignores the registry's close while it makes
that request, so the sheet announcing itself does not end the tour.
Leaving the step sends `snowdesk:map-help-release-region` — map.js drops
the selection if the tour made it — and closes the sheet. Its Saved step
sends `snowdesk:map-help-show-saved`, which `saved_flyout.js` answers on a
short viewport by unfolding the star's row of five (`saved-flyout` in the
registry, under the same guard), and folds it again on
`snowdesk:map-help-release-saved`.

The map JS reads endpoint URLs from `data-*` attributes on the `#map` element
(`data-ratings-url`, `data-regions-url`, `data-weather-url`, … — a dozen or so
now), so `{% url %}` in `_map_embed.html` remains the single source of truth
for every API path.

**Search**: the header hosts a client-side autocomplete over the regions +
resorts data already fetched at load time (no extra round-trips). Matching is
diacritic-insensitive, prefix hits rank above substring hits, and results
carry a "Region" or "Resort" badge to disambiguate cases where a resort
shares its name with its parent region (e.g. "Davos"). Selecting a result
routes through the same `selectFeature` helper used by the map click handler.
Nothing covers the map on load. The "Welcome to Snowdesk" panel
(`#home-intro`) that did is gone (SNOW-1117): the homepage says what
Snowdesk is. In its place `map_page` passes `show_intro`, which renders
the first-launch intro hidden (`#map-intro`, SNOW-1729; "What's the plan?"
before it): the headline, the cards `intro_cards` hands over (the weather
map's only for a reader who can open the weather page) and Get started.
`static/js/map_intro.js` shows it on the installed app's first open on a
phone or tablet, once per device and never over a deep link
(`map_intro_core.js`), when the "?" menu's "Where to start" asks, and at
`/map/?intro`. Avalanche bulletins' Show me turns help mode on and opens
the first popular resort's region, numbered; 7-day forecasts' starts the
"Find a resort" walkthrough; Routes' is the `routes:example` link to the
example walkthrough; Get started and Escape only close it
([why](decisions/a-first-launch-shows-what-snowdesk-does.md)).

**Basemap layer picker (SNOW-58)**: a Google-Maps-style stacked-layers
pill (`#basemap-pill`, in the bottom-right control column since SNOW-664)
opens the layers menu, whose **Basemap** section (SNOW-904) is a radio
group of basemaps. The catalogue is `settings.BASEMAP_STYLES` ×
`_BASEMAP_LABELS` (in `apps/map/views.py`) — four styles in settings
(`swisstopo_winter`, `swisstopo_light`, `ign_plan`, `basemap_at`), three
labels, because `swisstopo_light` is kept as a
`BASEMAP=` env override and deliberately left out of the picker; the view
passes `basemaps` (ordered list of `{key, label, url, countries}`) and
`default_basemap_key` (the env-resolved fallback, `swisstopo_winter` since
8 Nov 2026) to the template. The user's choice is persisted in
`localStorage["snowdesk.map.basemap"]`; on boot, the JS uses the stored
key when it matches a current catalogue entry and otherwise falls back
to `default_basemap_key`. Selecting a new basemap calls
`MAP.setStyle(url)`; a `style.load` handler in the main IIFE
re-installs the `regions` source + `regions-fill` / `regions-line` /
`regions-label` layers and restores the selected-region outline plus
any `?d=`-driven scrubber paint. Layer-bound click / mouseenter /
mouseleave handlers survive the swap because they're bound by layer id.
A `snowdesk:basemap-changing` event is dispatched before the swap so an
active timelapse stops cleanly. The PWA shell service worker
([`offline-map.md`](offline-map.md)) is **not** involved in basemap
swaps — tile fetches go straight to the network so a stale basemap
can never linger in the cache.

OpenFreeMap left the catalogue in SNOW-1615
([why](decisions/openfreemap-is-a-data-source-not-a-map-choice.md)); a
stored `openfreemap_liberty` choice matches no entry, so the map opens on
the default. Its tiles still draw the Winter map past the border, from
`settings.OPENFREEMAP_STYLE_URL` (SNOW-242), defaulting to
`https://tiles.openfreemap.org/styles/liberty`. The CSP `connect-src`
origin is derived from the same setting, so switching the basemap origin
(e.g. onto a self-hosted deployment) is an env-var change with no code
deploy. Live self-hosting — CORS, PMTiles range requests, and the
subdomain — is tracked in SNOW-485.

**Season scrubber and timelapse** (the "Timeline"): a horizontal scrubber
sits in the map's bottom-left row (`#map-date-row`) — from 640px up, and
only while the shown day falls on its track (SNOW-794, see "The map's date
picker" above). The track runs from the latest bulletin run's first rated
day (`RegionDayRatingQuerySet.latest_run`, cached for five minutes by
`apps.map.views.cached_latest_run`) to the later of that run's
last rated day and today (SNOW-1431,
[`decisions/date-windows-follow-the-data.md`](decisions/date-windows-follow-the-data.md)),
so today is always on it. The thumb rests at today's position, and since
SNOW-793 it **commits today** when the URL names no day:
a bare querystring means today, so the map opens coloured for it and
`#map-date-ribbon` names it. SNOW-660 had left that case uncommitted
because the default it removed was the season's *last populated* day — a
date the map derived and nothing on screen named. Today is neither, which
is why it is back and why it must never be swapped for the derived date
again. The uncoloured "No date selected" state survives as the fallback
for a page with no readable `data-today`. Precedence is `?d=` first, today
behind it, in `readDisplayDate()` (`static/js/map_shared.js`).

The boot default is **not** written to the URL: a bare link keeps meaning
"today" rather than pinning to the day it was copied. Every commit the
visitor makes still writes `?d=`, today included, so a chosen day survives
a reload — the scrubber on every commit, the timelapse only where playback
*settles* (a stop, and the skip-to-start/skip-to-end jumps), because Safari
throttles `history.replaceState` by throwing and five frames a second would
hit that limit inside half a minute. Both go through `writeUrlDateParam` in
`static/js/map_shared.js`. Dragging recolours every region from the
`/api/ratings/?country=ch` payload to show how danger evolved on the
selected date, and pressing the play button steps through the track as
a timelapse. The drawer (when open) follows the scrubber via the
`snowdesk:date-changed` event, fetching `/api/region/<id>/summary/?d=…`
so the bulletin shown matches the scrubbed-to date. The full-season
payload is fetched by the scrubber's own init — it needs the date range to
leave its loading state (`map_scrubber.js`, SNOW-234) — and cached for the
session via `getSeasonRatings()` in `static/js/map_shared.js`, so scrubs and
timelapse playback render from the in-memory cache. It is **not** lazy until
first interaction; this paragraph said so until SNOW-793 measured it. The
SNOW-793 default deliberately does not wait on that promise: its output is
the thumb and the date announcement, and map.js's separate single-date boot
leg paints the choropleth, so a slow or failed season fetch must not hold
the ribbon at "No date selected" over an already-coloured map.

**Resorts are not a map layer (SNOW-1504,
[why](decisions/resorts-are-not-a-map-layer.md))**: the Layers menu has no
Resorts switch and the legend no "Resort" row. The `resorts-pin` and
`resorts-label` layers are always visible and share one filter,
`resortsDrawnFilter()`: the reader's saved resorts (`favouritedResortIds`,
a blue dot at every zoom) and the one resort they asked for
(`selectedResortSlug`), nothing else. `openResortSheet` sets the slug and
draws the pin before the place sheet opens — a search pick, a region's
"Resorts in this region" (`snowdesk:resort-open`), `?resort=<slug>` and a
tapped dot all go through it — and map.js clears it when the sheet's
`snowdesk:place-sheet-changed` names another place or a close.
`ensureResortsFeed` reads `/api/resorts.geojson` once, when a resort is
asked for or the reader is known to have a saved one; the boot reads the
favourites feed for that even with the favourites overlay off. A weather
symbol steps aside only for a drawn dot (`resortsDrawnNow`). A stored
`snowdesk.map.overlay.resorts` is ignored.

**`?weather=<short_id>` (SNOW-1603)** opens a weather point on the map, as a
tap on its symbol does. The view resolves the id through
`Location.objects.public()` (`apps.map.views._weather_deep_link`) and renders
`{short_id, lng, lat}` as `#map-weather-deep-link`, because the weather
overlay may not be loaded on arrival. `openWeatherDeepLink` reads it through
`pwaWeatherCore.readWeatherDeepLink`, strips only `weather` from the address
bar, flies there and calls `pwaWeatherDetail.open` with the shown day. A
location on a resort pin still opens its weather sheet: the link names a
weather point. An unknown or private id opens the map as usual. The
homepage's 7-day forecasts card links to Mont Fort this way
(`HOME_WEATHER_SHORT_ID`).

**`/verbier` (SNOW-1590, SNOW-1623)** is the printed Verbier flier's QR
address, matched in any capitalisation (`/Verbier` too): a never-cached 302
(`public:verbier_flier`, `apps.public.views.verbier_flier`). The
`verbier_card_to_home` waffle switch picks the target. On (the default it is
seeded with) sends it to `/?utm_source=flier&utm_medium=print&utm_campaign=verbier-2026`,
the homepage, which treats attribution tags alone as no map state. Off sends
it to `/map/?resort=verbier&` plus the same tags; `consumeResortDeepLink`
strips only `resort`. Either way fivebar's page tag reads the utm tags and
counts the visit under the flier. Flip the switch in the admin (Waffle →
Switches → `verbier_card_to_home`) or with the ops MCP's `set_switch`; it
takes effect on the next visit, with no deploy. The targets are
`VERBIER_FLIER_HOME_TARGET` and `VERBIER_FLIER_TARGET` in
`apps/public/views.py`; keep it a 302, since the cards are already printed.

**`/scan` (SNOW-1710, SNOW-1773)** is the promo QR sticker's address, stuck up
in bars in any resort and matched in any capitalisation
(`public:scan_sticker`, `apps.public.views.scan_sticker`). It renders the
scan page at once, cacheable for five minutes, its body kept rendered for
ten. Without the sticker's utm tags an inline script in the head rewrites
the address to
`/scan/?utm_source=sticker&utm_medium=print&utm_campaign=stickers-2026`
(`SCAN_STICKER_TARGET`) before fivebar's tag reads it, so fivebar counts
every scan; this replaced a 302 that cost a first visit a round trip (Hugo,
30 Dec 2026). The tab's title names the place and the day shown. The page shows one place on one
day, built by `apps/public/scan.py`: Verbier (`SCAN_DEFAULT_RESORT`), its
region's danger tile and one bulletin line, then the snow card when the top
point holds 5 cm or more this week, else the weather card; tomorrow once
tomorrow's bulletin is out. "Open the map" goes to `/map/?resort=<slug>` (or
`/map/#<region_id>`) with the same tags. Under the title, every place has
a map card: the plain swisstopo winter map round the resort's pin (or the
region's centre) with the day's sky and high at each forecast point, drawn
in the phone by `static/js/scan_map.js` after the page's load event, so the
text arrives first; the card keeps its shape meanwhile, so nothing moves
(Hugo, 30 Dec 2026). It replaced a fixed picture that only Verbier had. "Show me local conditions" asks for
the phone's position only on tap (`static/js/scan.js`) and swaps in
`/partials/scan/local/?lat=&lon=` (`public:scan_local`, `require_htmx`,
private and never stored; coordinates rounded to 0.01°): the nearest live
resort within 30 km, else the region holding the point, else Verbier with the
map's own "Off the map" words. Keep `/scan` answering, since the stickers are
printed.

**Favourites overlay (SNOW-414)**: the Favourites roundel
(`#favourite-add-btn`) in the bottom-right control column
(`#map-controls-br`) opens the favourites panel for every visitor, and a
`favourites` row in the layers menu's Places section (SNOW-904) switches the
layer. `#map` carries `data-favourites-url` (`favourites:geojson`) always: a
guest's feed is answered from their device through
`window.pwaSavedPlaces.request`
([decision](decisions/a-guests-saves-live-on-the-device.md), SNOW-1760).
Unlike most overlays, favourites defaults **on**
(`overlayState.favourites`, `localStorage["snowdesk.map.overlay.favourites"]`)
and is fetched eagerly at boot rather than waiting for a toggle, since it's
the reader's own saved data rather than a public dataset.
The `favourites-pin` layer is a `symbol` layer rendering a `★` glyph (no
sprite image needed) plus a zoom-banded `favourites-label` showing each
pin's name; tapping an *existing* pin calls map.js's `activateFavourite`,
which opens the place sheet (`window.pwaPlaceSheet.open({kind: 'favourite',
…})`, `static/js/map_place_sheet.js`) on every width: at half on a phone
(SNOW-1524; at peek until then),
as the inset panel docked left on a desktop (SNOW-1519). The body is
`apps/map/place_sheet.py`'s `favourite_sheet_partial`, with the panel row's
"…" menu (Share → Rename → Delete). The desktop's anchored MapLibre popup
(SNOW-499, the name and saved time only since SNOW-658) and the
`snowdesk:favourite-selected` event that filled it are gone.

`created_at` rides on the feature rather than behind a per-pin fetch, so an
offline sheet still says when the pin was saved. `favourite_rename_url_template` /
`favourite_delete_url_template` remain in the page context — the panel's
inline rename and the place sheet's resort star still post to them. The "Add
favourite" flow itself (placement, drag-to-refine, the create sheet, CSRF
handling) is documented in `apps/favourites/views.py`'s module docstring and
`static/js/favourites.js`'s header comment.

**Places — listed before they are curated (SNOW-1608,
[why](decisions/a-place-is-listed-before-it-is-curated.md))**: a place is a
named `Location` of kind `VILLAGE` with `listed` set, that no resort reaches
yet — found by search or flown to from the bulk import's review (below) —
and it opens the place sheet as its fourth kind, `place_sheet_partial`
(`apps/map/place_sheet.py`). The body is the same shape the favourite and
locate-me kinds use: a status ladder (Located · Described · Curated
resort), the region's bulletin row for the map's day, the day's weather
borrowed from the nearest curated point, and the place's facts, each
showing where it came from or "Not known yet". The star alone reads the
reader (saved or not, or the sign-in link), so the answer is `private,
no-cache` rather than public. Once a resort is created at the place, the
sheet is the resort's.

**Suggestions (SNOW-1610,
[why](decisions/place-suggestions-are-unchecked-until-staff-check-them.md))**:
any signed-in reader can suggest a place's lifts, base/top lift height,
website or one sentence on why it matters, each with a source, through an
Add on that fact's row; the sheet posts to `public:place_suggest`
(`apps/map/place_suggest.py`'s `place_suggest_partial`, an uncached
mutation — the mutation queue is deliberately not used, since the reader
needs the 400/409/429 at once). A suggestion shows at once, tagged
unchecked ("You · unchecked", or "From a skier · unchecked" to everyone
else), until staff check or reject it from the admin or from chat; a
checked fact lights **Described** on the ladder. "Not a ski village?" is a
suggestion too, once per reader and place.

**Reviewing imported places on the map (SNOW-1616,
[why](decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md))**:
`/map/?edit=places` is the third superuser editor, gated the same way as
`?edit=resorts` and `?edit=locations` (404, never 403, for anyone else).
It draws every `PlaceCandidate` still to decide as a dot coloured by its
match band, with a leader to its matched resort's pin where it has one;
tapping one opens an object sheet with one-click Approve, Rename and Drop,
and a decision shows an Undo for six seconds. The three endpoints
(`/api/edit/places/queue/`, `<uuid>/decide/`, `<uuid>/undo/`) are documented
in full in `apps/map/editor.py`'s module docstring (moved out of
`apps/public/api.py` by SNOW-1428); the batch import and scoring that fills
the queue, and the chat tools that review it alongside the map, are the
linked decision doc's.

**Routes panel (SNOW-686)**: the fourth UGC roundel (`#route-add-btn`,
`.map-utility-pill--route`) and the panel it opens (`#route-sheet`,
`public/partials/_routes_surface.html`), listing the reader's
routes with a file picker to add one and the shared
pencil/trash row controls. Built to the same shape as the favourites panel
and described in `static/js/routes.js`'s header; the differences worth
knowing here:

- **Open to every visitor since SNOW-724**, which retired the `routes`
  rollout flag the panel landed behind. A guest's routes
  are on their device, listed and drawn through `window.pwaSavedRoutes`
  ([decision](decisions/a-guests-saves-live-on-the-device.md), SNOW-1761);
  only uploading a file needs an account (`routes_upload_eligible`).
  `routes_eligible` (`_routes_context()`) says whether the server has a list
  to read: an account's, or a route a link or the GPX Explorer left in the
  session.
- **A "Show on the map" switch, bound to the layers menu's Routes row.**
  The panel passes `toggle_id="map-routes-overlay-toggle"` to
  `includes/_ugc_panel.html`, like the other three panels;
  `static/js/map_panel_overlay_switch.js` keeps it and the row in step. The
  parameter stays optional for an illustration or a panel with no layer: a
  switch wired to nothing is a worse lie than an absent one. The roundel
  carries `data-overlay-shown` for its aria-label only; nothing draws it.
- **Upload is online-only** and posts multipart straight to
  `routes:create` rather than through `window.pwaMutationQueue` — the queue
  persists JSON bodies in IndexedDB and a multipart file is a different
  shape, so replayable uploads are scope of their own. SNOW-504's resort
  toggle is the precedent. An offline tap is refused before the picker
  opens, with a line that says so.
- **Rows come from `routes:list`**, which renders
  `routes/partials/_route_list_map.html` and the shared
  `includes/_ugc_panel_row.html` row (SNOW-803 retired the `?variant=`
  parameter along with the account page that needed it); the row
  `_route.html`, the row `route_create` / `route_rename` return. The URL is
  used verbatim by the client — rebuilding it would drop the query string
  and render the wrong variant.
- **`route_rename` is unchanged from SNOW-685** and still answers with
  `_route.html`. The panel re-reads the list after a rename or an upload
  rather than swapping the response in, exactly as `favourites.js` does for
  the same reason: the returned row is deliberately a different shape.
- Row meta line is distance and ascent — and **ascent is omitted entirely
  when `ascent_m` is null**, since a GPX with no elevation data means "we
  don't know", not "flat".

**Slope layer (SNOW-1073)**: the terrain filter's "By slope" mode,
not a layer of its own. It paints from the same `terrainfilter://` raster
source as the filter's match tint (`installTerrainFilterLayer` in
`static/js/map.js`, `terrain-filter-raster`), so everything about that
source — eager install while hidden, `beforeId: 'regions-fill'`,
`nearest` resampling, the z12–14 band and `COVERAGE_BOUNDS`, the
attribution reset — applies to it unchanged; see
[terrain-filter-is-class-tiles-filtered-on-device.md](decisions/terrain-filter-is-class-tiles-filtered-on-device.md).
The mode is `mode: 'slope'` in the filter JSON under
`snowdesk.map.terrain_filter`; `TERRAIN_CORE.createClassifier` and
`paletteFor` pick `createSlopeClassifier` and `SLOPE_PALETTE`, which paint
each matching pixel by its 5° band in the SLF classes
(`static/js/slope_classes_core.js`'s `CLASSES`) at 0.6 alpha. The mode is
part of `filterHash`, so switching mode re-tiles through `setTiles`. It is
gated on `TERRAIN_CLASS_TILE_URL` like the filter, and it shares the
filter's on/off switch and its sheet's aspect, slope-range and elevation
settings. The zoom control names both modes as one feature, "Terrain
overlay ≥12" (`terrain_filter` in `window.pwaZoomGates`).

SNOW-691's swisstopo raster — `ch.swisstopo.hangneigung-ueber_30` from
`SLOPE_TILE_URL`, its "Display slope angles" row, `slope_overlay_core.js`,
the `slope` overlay key and its download pinning — is removed; the why and
the costs are in
[slope-layer-is-painted-from-our-class-tiles.md](decisions/slope-layer-is-painted-from-our-class-tiles.md).
A stored `snowdesk.map.overlay.slope` is ignored.

The legend's terrain-filter section switches with the mode: in the slope
mode it shows the five class swatches under a "Slope angle" heading that
anchors into `/help/#help-topic-slope` (`public/help/_topic_slope.html`,
which renders for every visitor). The id sits on a wrapper `div` rather
than on `_collapsible_panel.html`'s `<details>`, so that shared partial
keeps one shape for every caller. The source's `attribution` names the
DATASET — "swisstopo — swissALTI3D" — rather than the publisher: two
basemaps are also swisstopo and contribute a bare `© swisstopo`, and
`updateMapAttribution` unions by exact string.

Offline caching: the class tiles' origin is seeded into the service
worker's `register-basemap-origins` payload, so ground viewed online still
paints offline; every offline download pins them (SNOW-1072, an opt-in
until Hugo made it the default on 4 Nov 2026).

**Marker exclusion zone (SNOW-445)**: favourite, community-observation,
and report-cluster markers sit on top of the region choropleth. MapLibre
has no `stopPropagation` between layer-scoped click handlers, so a tap on a
marker used to fire *both* the marker's handler and the region-fill handler,
selecting the region (and popping its tooltip) underneath the marker — a
jarring double-action. All click routing is now consolidated into a single
generic `map.on('click')` dispatcher in `static/js/map.js` (the per-layer
`click` handlers were removed; only their `mouseenter`/`mouseleave`
cursor affordances remain). Priority is **overlay controls → markers →
resort pin → region fill → empty-area deselect**. A tap on a marker glyph
(`markerUnderPoint()`) activates that marker (`activateMarker()`) and never
selects the region. The hotspot is the glyph's own rendered hit-area — an
exact-point `queryRenderedFeatures`, the same hit-test that drives the
desktop pointer cursor via the `mouseenter` handlers — so the tappable area
matches the affordance the user sees and honours each icon's anchor/offset
(no padding box). **Resort pins are deliberately excluded** from this set — a resort
pin is a proxy for its parent region, so tapping one still selects that
region. Because the dispatcher is a plain (non-layer-scoped) listener, it is
also the one handler a synthetic `MAP.fire('click', …)` reaches, which is
how a test can drive it deterministically without a real canvas. (The
Playwright test that did so went in SNOW-649; the property is what makes
re-testing it cheap.)

The same markers are also kept **always on top** of every other layer.
MapLibre paints layers in insertion order and the overlays are
lazy-installed at unpredictable times (a polygon overlay toggled on after
the pins exist, or the whole style re-added after a basemap swap), so a pin
can otherwise end up buried. `raiseMarkerLayers()` (in `static/js/map.js`)
re-lifts the favourite and community-observation layers to the top and is called at the end of **every** layer-install path
(`installRegionsLayers`, `installOverlayLayers`, `installResortsLayer`,
`installFavouritesLayer`, `installCommunityReportsLayer`,
`installBulletinGroupingsLayer`) — so any new
install must keep that call, or a later overlay will paint over the pins.

**Placement focus (`static/js/map_placement_focus.js`)**: while a pin is
being positioned — a favourite, a field observation, or a resort in the
Edit-resorts tool — every layer the app draws over the basemap is hidden,
then restored to exactly its previous visibility when the flow ends.
`window.PlacementFocus` exposes `enter()` / `exit()` / `isActive()`;
`enter()` snapshots each layer's `visibility` before setting it to `none`,
so an overlay the user had switched off (weather, say) is still off
afterwards. Re-entry while already focused is a no-op, so the snapshot
can't be clobbered by a double-arm.

The set of layers to hide is **derived, not enumerated**: every Snowdesk
layer hangs off a `geojson` source this app adds, and every basemap layer
hangs off a `vector`/`raster` source (or is a sourceless `background`
layer, as in the offline fallback style), so the module hides exactly the
geojson-sourced layers. A new overlay is covered without touching the
module — unlike `OVERLAY_LAYERS` (`map_state.js`, SNOW-897), which must
enumerate ids because it maps *overlay keys* to layers. That was two
near-identical tables until SNOW-897 merged them: `OVERLAY_LAYER_IDS` in
`map_basemap_picker.js` and `OVERLAY_LAYER_IDS_MAIN` in `map.js`, with five
entries duplicated verbatim, four unique to one and one to the other.

`regions-fill` appears in neither of those lists (SNOW-656). It is the only
overlay layer driven by **opacity** rather than visibility, because it is the
map's hit-test target and `queryRenderedFeatures` returns nothing from a
layer at `visibility: none`. Its opacity is the user's chosen step (0 / 0.25 /
0.5 / 0.75 / 1, from the layers menu's "Bulletin opacity" row,
`#map-bulletin-opacity`) AND-ed with any active
suppression; its visibility is derived from that plus the Micro regions row by
`window.pwaLayerVisibilityCore.regionsFillLayout`, and both are applied
through `applyBulletinsVisibility` in `map.js`, which is the single writer.
Placement focus is unaffected — it snapshots and restores whatever
`visibility` it finds.

Callers: `place_picker.js`'s `activate()`/`deactivate()` (which covers the
favourite-create and field-observation flows, both of which position via
the shared placement pin), and `map_edit_resorts.js`'s
`placeDraftMarker()`/`removeDraftMarker()` — the draft marker's lifetime is
exactly the positioning phase, since Save and Cancel are enabled only while
it exists. `enter()`/`exit()` dispatch `snowdesk:placement-focus
{active}`; map.js listens for it and closes any open place sheet on entry
(a surface describing a place that is no longer drawn is a leftover). It is
not reopened on exit. A basemap swap mid-placement re-installs
every overlay visible, so the module re-hides and re-snapshots on
`snowdesk:basemap-changed`. Tests: `tests/js/test_map_placement_focus.js` (module bookkeeping against a
fake map). The Playwright test that drove the real wiring went in
SNOW-649.

**Placement pin lift (`static/js/place_picker.js`, SNOW-538)**: the pin the
user pans the map under is *not* pinned to the map's centre. Both placement
sheets dock to the bottom of the viewport and size themselves to their
content, and on a phone the report form (a location line, five problem
buttons, Cancel) is tall enough to reach past the map's vertical midpoint —
a centred pin sat behind it, so the user could not see the point they were
placing. Callers pass their sheet as `activate({occludedBy})`; the picker
measures it against the map container and, when the sheet covers where the
pin would otherwise sit, lifts the pin to the middle of the strip of map
still visible above it (`--map-place-pin-lift`, consumed by
`.map-place-pin`'s `top` in `static/css/map.css`).

Two consequences follow. The chosen coordinate is **unprojected from the
pin's own screen point**, never `MAP.getCenter()` — the two are the same
only while the lift is zero, which is the wide-viewport case where the
sheet is a bottom-right card that never reaches the middle of the map.
And `recenterTo` moves its coordinate under the *pin* (`easeTo` with a
matching `offset`), not under the centre, so report.js's GPS-refine flow
doesn't shift the fix the moment it opens. A `ResizeObserver` on the sheet
plus a window `resize` listener re-measure on layout changes, holding the
already-chosen point under the pin across the move so a sheet growing
under the user's finger never silently re-picks. Tests:
`tests/js/test_place_picker.js` (the geometry, against a fake map). The
375x812 browser check went in SNOW-649.

**Route ordering**: `/map/` is registered before `<region_id:region_id>/` in
`apps/public/urls.py`. Do not reorder these — Django matches URL patterns
top-to-bottom and the generic region pattern would swallow `/map/` if it
appeared first.

**JSON API** — plain `JsonResponse` views, no DRF. Mounted at `/api/` in
`config/urls.py` under the `api:` namespace (`apps/public/api_urls.py`):

| URL | Name | Response |
|-----|------|----------|
| `GET /api/ratings/` | `api:ratings` | `{date_iso: {region_id: rating_int}}` — unified ratings endpoint (SNOW-239). Accepts optional `?d=YYYY-MM-DD` (restrict to one date) and `?country=ch\|fr\|at\|it` (restrict by country). A cold open uses `?d=<the day readDisplayDate() resolves>&country=ch` (~2 KB) — the `?d=` day, or today since SNOW-793 — and issues no single-date request at all only when neither is known (SNOW-660 — no day asked for, nothing to paint); the scrubber's init separately pulls `?country=ch` (full CH season, ~40 KB). Compact int encoding: `0=no_rating, 1=low, 2=moderate, 3=considerable, 4=high, 5=very_high`. Server-side `cache.get_or_set` keyed on `(country, date)` keeps DB hits to one per cache window (5 min for single-date, 1 h for full-season). |
| `GET /api/problem-terrain/` | `api:problem_terrain` | `{date, bulletins: {bulletin_id: [rule]}, regions: {region_id: bulletin_id}, core_zones: {bulletin_id: {level, aspects, elevation, above, source}}}` — every Swiss region's problem-terrain rules for one day, grouped by bulletin (SNOW-1194), and each bulletin's danger level and one core zone, with no key where it has none (SNOW-1719), read by the "Highlight problem terrain" layer (on by default since SNOW-1377). Optional `?d=YYYY-MM-DD` (default today; malformed → 400). Each region's issue is picked by `select_default_issue`. Empty unless `TERRAIN_CLASS_TILE_URL` is set. Public, `max-age=300`, `cache.get_or_set` per date. See `docs/decisions/the-bulletin-terrain-layer-paints-what-it-cannot-decide.md`. |
| `GET /api/resorts-by-region/` | `api:resorts_by_region` | `{region_id: [resort_name, …]}` — alphabetical; regions without resorts omitted |
| `GET /api/resorts.geojson` | `api:resorts_geojson` | GeoJSON FeatureCollection of geocoded resorts (Points; `[lon, lat]` per RFC 7946); properties `id`, `name`, `region_id`, `needs_review`, `tier` (SNOW-543 — `CORE`/`STANDARD`/`MINOR`, the curated map-prominence verdict the pin radius is interpolated from). **`id` is `Resort.slug`, never the pk** (SNOW-796): it is what the resort popup and the `?resort=<slug>` deep link resolve on, and what `favourites.geojson` carries as `resort_slug` so the favourited-resort exclusion compares like with like. The map reads it only once a resort is saved or asked for (`ensureResortsFeed`, SNOW-1504) and draws those resorts alone. |
| `GET /api/regions.geojson` | `api:regions_geojson` | GeoJSON FeatureCollection from `Region.boundary` (L4 fixture regions); each feature has `properties.id` + `properties.name`, plus `properties.download` (SNOW-521 — see below) when the region has a precomputed offline-basemap size, and `properties.label` (`[lon, lat]`, its centroid Location — where the map's z10+ level label sits; SNOW-1375) when it has one. Geometry is served in RFC 7946 winding (`rfc7946_rewind`), so the map's inside edge band lands inside; the cache prefix is `region-geojson:v2`. **Caching (SNOW-902):** an ETag plus `public, max-age=300, stale-while-revalidate=86400` — the cached copy still answers instantly for a day and refreshes behind the request, and an `If-None-Match` (compared weakly, since `GZipMiddleware` marks a compressed ETag weak) gets a 304 rather than the geometry. An **empty** FeatureCollection gets neither the stale window nor SNOW-896's day-long server-side memo, and `sw.js` refuses to write it to the shell cache at all: an empty answer means this deployment has no geometry for that country yet, and pinning that is how a database that gained the FR/AT/IT fixtures went on serving "no regions". Same policy on `major-regions.geojson`, `sub-regions.geojson` and `region-basemap-tiles`. Server-side `cache.get_or_set` keyed on country, 24 h (SNOW-896 — it was the only map endpoint with no server-side cache, and it is both the largest payload the map fetches and on the boot critical path). |
| `GET /api/major-regions.geojson` | `api:major_regions_geojson` | GeoJSON FeatureCollection of L1 EAWS major regions (e.g. `CH-4`, `CH-5`) with `properties.id` + `properties.name`. Never carries `properties.download` — offline-basemap download is a MicroRegion-only feature (SNOW-521). Server-side cache keyed on country, 24 h (SNOW-896). |
| `GET /api/sub-regions.geojson` | `api:sub_regions_geojson` | GeoJSON FeatureCollection of L2 EAWS sub-regions (e.g. `CH-41`, `CH-42`) with `properties.id` + `properties.name`. Never carries `properties.download`, same as major-regions.geojson above. Server-side cache keyed on country, 24 h (SNOW-896). |
| `GET /api/region-basemap-tiles/?id=<region_id>` | `api:region_basemap_tiles` | The full precomputed `basemap_download` blob (incl. `z` tile-index ranges) for one MicroRegion (`MicroRegion.region_id` only — SNOW-521). 400 on a missing `?id=`; 404 for an unknown id or a region with no computed blob yet. Fetched on demand — see [`offline-map.md`](offline-map.md#offline-overlay-caches--download-basemap-snow-492-snow-521) for the full download flow. |
| `GET /api/area-content/?bbox=w,s,e,n` | `api:area_content` | `{"regions":[{"id","slug"},…],"weather":[{"short_id"},…],"resorts":[{"slug"},…]}` — what one rectangle contains, for an offline download's content plan (SNOW-953). SNOW-1318 adds `resorts`, the map's resort pins inside the box (`resort_index`, `resorts.geojson`'s filter), so a download warms each one's place sheet per forward day; both client validators require the list, so an older answer is a short plan. The micro-regions whose bounding box the box touches (edge-inclusive, the same over-selecting rule `docs/decisions/inside-the-boundary-is-complete.md` states) and the `Location.objects.public()` rows inside it — **never `active()`**, which also reaches private favourite pins. **Date-free on purpose**: the client holds its own day window (today to the last published day ahead — forward only since SNOW-1312) and composes the bulletin URLs itself, so one answer serves every caller and every day. 400 for a bbox that is missing, non-numeric, not four parts, out of range or inverted (`w>e` / `s>n`) — an inverted box is rejected rather than normalised, since the two rectangles it could mean are different sets of bulletins. Replaces the client-side selection that made the map load all four countries' outlines first: 764 KB to discover ~55 KB of pages. Both reference indexes are memoised server-side for 24 h; the response takes `_geojson_response`'s ETag + `public, max-age=300, stale-while-revalidate=86400`, and nothing on the path may read `request.user` or `Vary: Cookie` would defeat it. |
| `GET /api/area-items/?bbox=w,s,e,n` | `api:area_items` | `{"trips":[{"uuid","name"},…],"pins":[{"uuid","name","forecast":{"short_id"}\|null},…]}` — the signed-in reader's OWN things inside one rectangle, for an offline download (SNOW-965): the trips they are on whose snapshot `bounds` touch the box, and their placed pins inside it, each with the curated point it borrows today's forecast from (which may sit outside the box). Same edge-inclusive rule and the same 400 for a bad bbox as `area-content`. Anonymous gets 200 and empty lists for no query. `private, no-store`, `Vary: Cookie`, no ETag; three queries however many pins. SNOW-1308 adds `name` — a trip's own or its route's, a pin's own or its resort's — the label the `/offline/` area panels list it by. The answer names its viewer in `X-Snowdesk-Principal` (`attest_principal`; none when anonymous), which is whose names a client stamps. See `docs/decisions/an-area-download-carries-your-trips-and-borrowed-forecasts.md`. |
| `GET /api/ski-network.geojson?bbox=w,s,e,n` | `api:ski_network_geojson` | FeatureCollection of swisstopo's ski-touring segments whose bounding box touches the rectangle (SNOW-1276): `SkiSegment.objects.skiable()`, so snowshoe-only lines are left out. Each feature's `id` is the service uuid, its geometry a WGS84 `MultiLineString` simplified to 5 m, its one property `segment_id`. At most 0.5° each way (`bbox_too_large` 400 past it) and 4,000 features (`truncated: true` past them) — the vector network draw mode snaps to (SNOW-1277). Reference data: the response takes `_geojson_response`'s ETag and revalidatable policy. Credit "© swisstopo". `?overview=1` in place of the bbox answers the whole skiable network at once (SNOW-1322), for draw mode at z9-z11: each line thinned to about 20 m and rounded to five places (`network_overview`, the tours overview's `overview_geometry`), with no `id` and no properties, since it is drawn and never snapped to; about 3.1 MB, 0.6 MB gzipped, cached until a sync moves a segment's `source_updated_at`. |
| `GET /api/ski-tours.geojson?bbox=w,s,e,n` | `api:ski_tours_geojson` | FeatureCollection of SAC's ski tours whose box touches the rectangle, and the summits and huts they go to (SNOW-1278): each tour a `kind: "tour"` line carrying its `uuid`, `summit` key, localised `name` and `grade`, `target_name`, `target_altitude_m`, `ascent_m`, `descent_m`, `time` (SAC's guide time, "3 h 30") and `down` (a way down); each target a `kind: "summit"` or `"hut"` point with `key`, `name`, `altitude_m`, `up` and `down` counts. Same 0.5° cap as the network; 1,500 tours (`truncated` past them). Varies on `Accept-Language`. What "Find a route" draws and is tapped on ([why](decisions/an-sac-tour-is-a-template-for-a-route.md)). |
| `GET /api/rest-zones.geojson?bbox=w,s,e,n&d=YYYY-MM-DD` | `api:rest_zones_geojson` | FeatureCollection of FOEN's wildlife rest zones whose bounding box touches the rectangle (SNOW-1384), for the map's "Wildlife rest zones" layer. 404 unless the `route_drawing` flag is on for the request. Each feature's `id` is the service uuid, its geometry FOEN's WGS84 Polygon or MultiPolygon, its properties `uuid` (the id again, which the client promotes — MapLibre drops a string Feature id), `name`, `binding`, `restriction` (in the request's language, German when FOEN has none in it), `period` (FOEN's text, "21.12. - 30.04."), `in_force` (whether the period covers `d`, which defaults to `timezone.localdate()`; a period that cannot be read counts as in force), `canton` and `url` (the canton's rules page, or https://www.wildruhezonen.ch). At most 5° each way, enough for the whole of Switzerland, which the map clips every load to (`bbox_too_large` 400 past it), and 1,500 zones, ordered by feature id (`truncated: true` past them); a malformed `d` is `invalid_date` 400. The payload carries `attribution: "© BAFU"`. Varies on `Accept-Language` and `Cookie` (the flag); takes `_geojson_response`'s ETag and revalidatable policy. |
| `GET /api/ski-summits.json` | `api:ski_summits_json` | Every SAC summit and hut as a search row (SNOW-1294): `{"summits": [{"key", "name", "altitude_m", "kind": "summit" \| "hut", "lon", "lat", "tours"}]}`, from the `summits()` cache keyed on the tours' stamp. ETagged; an empty list gets no stale window. Read once, on the first focus of the map's search, only where `route_drawing` is on (`data-ski-summits-url`). Written through to the IndexedDB overlay cache as `ski_summits` (public, unpartitioned), also by an area download, and read back when the fetch rejects or answers non-OK, so the rows list offline (SNOW-1320) ([why](decisions/an-sac-tour-is-a-template-for-a-route.md)). |
| `GET /api/region/<region_id>/summary/` | `api:region_summary` | `{html, level}` — `html` is the server-rendered MapLibre Popup snippet (danger-rating chip + geographic breadcrumb); `level` is the rating string the JS uses to stamp `data-level` on the popup container for the border colour. Honours `?d=YYYY-MM-DD` so the popup can show any scrubbed-to date; returns 400 on a malformed value. **Unused by the map since SNOW-1173**, which retired the chip's region panel that fetched it (SNOW-879 cached and prefetched it there); the region sheet reads `public:region_sheet_partial` instead. Before that it lost its first client, `openRegionPopup`, which SNOW-895 deleted. The `html` is still popup markup. Retiring the endpoint is its own ticket. |
| `GET /api/bulletin-groupings.geojson` | `api:bulletin_groupings_geojson` | `{"type":"FeatureCollection","features":[…]}` — a **single day's** dissolved bulletin boundaries. `?d=YYYY-MM-DD` is **required** (400 `date_required` if absent, 400 `malformed date` on a bad value). Each feature's geometry is the dissolved outer boundary of all L4 micro-regions sharing that bulletin; `properties` carries `bulletin_id`, `date`, and `countries` (sorted ISO-2 list). Accepts optional `?country=ch\|fr\|at\|it`; filters by membership in the `countries` list (a cross-border bulletin with `["AT","IT"]` appears for both `?country=at` and `?country=it`). Server-side `cache.get_or_set` keyed on `(country, date)` (5 min). **`Cache-Control` is date-aware (SNOW-526):** `apps.bulletins.services.settled.earliest_mutable_date()` derives a settled/unsettled threshold from the fetcher registry (`apps.bulletins.services.slf_fetcher.get_sources()`), memoised at the call site (`apps.map.api._cached_earliest_mutable_date()`, 60s) to avoid a per-`BulletinSource` DB query on every request; a settled `?d=` gets `public, max-age=604800, immutable`, otherwise `public, max-age=300` (unchanged). The `immutable` token is also `sw.js`'s signal to persist the response for offline use — see `docs/decisions/date-aware-cache-policy.md`. **Why single-date:** the endpoint previously returned the whole season keyed by date in one payload; once the historical backfill landed, serialising every day's dissolved geometry at once pushed the web worker past its 512 MB limit (SNOW-323 follow-up). The JS overlay ("Bulletin groupings" — the boundary now draws alongside the choropleth, SNOW-506; SNOW-521 removed the standalone `data-overlay-key="l3"` layers-menu row, and SNOW-656 moved what governs it from the `l4` row to the bulletin-fill step, since the boundary is a bulletin concept and, like the choropleth, is date-bound — at step 0 it is hidden and a scrubbed date does not refetch it) fetches one day at a time via `fetchBulletinGroupingsForDate(dateKey)` (no `?country=` filter, so cross-border rows are present), memoising each date for the session. It draws the boundary only once the scrubber **settles** (`GROUPINGS_SETTLE_MS = 250`), blanking the layer during active drag/playback so it neither thrashes the network nor lags a frame behind the choropleth. The MapLibre layer uses an array-membership filter (`['in', c, ['get','countries']]`) instead of the scalar `match` filter used by L1/L2, because `countries` is a JSON list not a string. |
| `GET /api/weather.geojson` | `api:weather_geojson` | `{"type":"FeatureCollection","features":[…]}` — the map's Weather overlay (SNOW-761). **One** Location-anchored feed replacing the resort-anchored `forecast-weather.geojson` and region-anchored `region-weather.geojson` SNOW-762 removed: a region centroid is a `Location` like any other now, so there is no tier to switch between and no zoom threshold to switch it at. One feature per `Location.objects.public()` row — **never `active()`**, which also reaches every location a `Favourite` points at; that is the billable set, not the visible one, and serving it here would put a stranger's private pin and its coordinates on a public map (`tests/map/test_weather_geojson_api.py` asserts the absence). `properties` carries `short_id` (`Location.short_id`, the opaque id the weather page and `weather_detail` are keyed on — never the pk, SNOW-797), `name`, `elevation_m` and `days` (`{iso_date: {code, icon, tmax}}`) and **nothing else** — no `kind`, no `resort_id`, no `region_id`, because no layer reads them. `code` is the raw WMO weather interpretation code; `icon` is the day's SVG filename, always the day variant, from the forward day's stored `icon_bucket` or, for a day stored before SNOW-1343, its code — `static/js/map_weather_core.js` draws it as served and holds no code table of its own (SNOW-1343). Rows are read with `hourly` deferred. `days` covers today and the week ahead from **one** `Weather` row per location (its `observed_on` plus its `forecast` column), so a scrubbed date re-projects in memory with no second request; a location with no row for today still gets a feature with an empty `days`, which the layer's `icon != ''` filter drops. Server-side `cache.get_or_set` keyed on the day (`weather-geojson:v3:<day>`, 5 min). Publicly cacheable, so nothing on the path may read `request.user` or `Vary: Cookie` would defeat it. Freshness headers report the **oldest** `fetched_at` in the payload; `unsafe_after` is omitted, since weather is not safety-critical. Full contract: [`weather-surfaces.md`](weather-surfaces.md). |
| `GET /api/community-reports.geojson` | `api:community_reports_geojson` | `{"type":"FeatureCollection","features":[…]}` — the anonymised, clustered **"On the ground"** layer (SNOW-419, reshaped by SNOW-1290). `?d=YYYY-MM-DD` picks the map's day (default today): **today** reads from local midnight three days back to the end of today (live today, recent the three days before); **a past day** reads that one day only; **a future day** is an empty collection; a malformed date is a **400**. The day boundary is `settings.TIME_ZONE`, as for bulletins. **One feature per report** (`FieldObservation.submission`, SNOW-1289) — its rows share a location and a time — whose `coordinates` are `[lon, lat]` rounded to 3 dp (~80–110 m) and whose `properties` carry `submission` (a random per-report uuid, never the reporter), `types` / `type_labels` (every type ticked, most serious family first), `family` (the most serious: `WARNING` > `SURFACE` > `TRAIL`), `observed_at` (ISO, as recorded), `observed_on` (its local day), `region_id` and `region_name` (or `null`), and `mine` (SNOW-1480): `true` when the signed-in reader wrote the report (any of its rows has `user_id == request.user.pk`), always `false` for anyone else and for an anonymous reader. `mine` is computed server-side so the payload still names nobody: no user id, no name. Never serialises `latitude`/`longitude` at full precision, `gps_*`, `accuracy_radius_km`, `user`, or a row's pk. `Cache-Control: private, no-store` (SNOW-459; public caching is SNOW-469), with a 120s client-side freshness window via `X-Data-Max-Age`. The JS overlay (`data-overlay-key="community_reports"`, default **on**, its row on the layers menu's Bulletins page) clusters client-side, colours a cluster by its most serious family, and stamps each report `live` / `recent` / `day` against the map's day in `static/js/community_reports_core.js`; a date change re-stamps at once and refetches with `?d=`. Only today's answer is written to the offline cache ([why](decisions/an-observation-is-live-today-and-recent-for-three-days.md)), and with `mine` stripped (`withoutMine` in `community_reports_core.js`, by `fetchCommunityReports` and by an area download's `cacheOverlayFeedsForDownload`): that cache is principal-free, read back for whoever opens the map on the device, so offline every report draws in its family's colours. Online, the reader's own pins are blue (`MINE_COLOUR`, the JS copy of `--color-accent`, held to it by `tests/observations/test_family_colour_parity.py`): a live or day pin is filled blue under a white mark, a recent ring is stroked blue round a blue mark, and a live pin's halo and age are blue; clusters keep the family colours. The region-less pin popup and the region sheet's "On the ground" row say "You" for the reader's own report; a sheet that does is sent `private, no-store` (`_renders_mine` in `apps/map/region_sheet.py`), and the publicly cached bulletin page never marks one (`build_bulletin_body` without a `viewer`). |
| `GET /routes/routes.geojson` | `routes:geojson` | `{"type":"FeatureCollection","features":[…]}` — SNOW-687's routes line layer: one **LineString** feature per `Route` the **requesting user** owns. `coordinates` are `Route.points` in GeoJSON axis order (RFC 7946), already simplified at ingest by SNOW-685 — and, when the slope record carries model `heights` (SNOW-1043), merged with the record's 25 m boundary points and carrying the terrain model's heights, with any run the model does not cover rebased onto its datum (`terrain_points`, see `docs/decisions/route-heights-come-from-the-terrain-model.md`). The boundary points lie on the stored line, so the drawn line is unchanged; the legs' `point_from`/`point_to` index this served list. `ele` is metres, or `null` for a point with no height. `properties` carries `uuid`, `name`, `distance_m`, `ascent_m` and `bounds`. **`ascent_m` is served as stored, `null` included** — null means "the GPX carried no elevation data", NOT "flat", and the client omits the ascent line entirely rather than rendering a zero for an unknown (`Route`'s docstring is explicit that the substitution would be a safety-relevant lie). `bounds` is the flat `[min_lon, min_lat, max_lon, max_lat]` bbox, on the feature so a tap can fit the viewport from the payload the map already holds, offline included. **403** for anonymous callers; owner-scoped via `Route.objects.for_user()` in **one** query however many routes the user has. Not `@require_htmx` — a JS `fetch()` consumes it, not an HTMX swap. `Cache-Control: private, no-store`. Freshness headers follow `community-reports.geojson` rather than `favourites.geojson` (which carries none): `generated_at` is the newest route's `updated_at`, and **`unsafe_after` is omitted** — a user's own uploaded track is not safety-critical data, so the client's freshness state saturates at "stale" and never escalates to "unsafe". Note the path: mounted under `/routes/`, not `/api/`, alongside the panel's HTMX endpoints. **SNOW-764 widens it**: a request whose session holds a followed-but-unclaimed `RouteShare` token gets that share's route too, signed in or not, so the `/map/?route_share=<token>` deep link lands on a map that can draw what the link was for. A pending feature carries `token` and `pending: true` and **no `uuid`** — the rename and delete endpoints are addressed by uuid and owner-scoped, so a non-owner is never handed one — and `static/js/map.js` draws it exactly as an owned route (SNOW-1218 retired SNOW-764's dashed `routes-line-pending` layer); its legs and slope segments carry the `token` in place of the uuid. The anonymous branch still 403s for a session with nothing pending, and both branches short-circuit on an empty session list before any query ([why](decisions/route-share-pending-claim-in-session.md)). **SNOW-910 adds `slope`** to a route that has been sampled: `{"points": [[lon, lat], …], "angles": [34.2, null, …]}` — N + 1 shared boundary coordinates bounding N segments of the 25 m stride walk, with a **null angle for a segment the terrain had no answer for**. The key is **omitted entirely** for a route nothing has sampled yet, which is a different fact and must render differently; until SNOW-1017 `static/js/map.js` filtered `routes-line` on the key's presence, when a sampled route was painted in slope classes. The trip page still does. This is a COMPACT form of `Route.slope_samples` — the aspect in degrees and the named `TerrainUnknown` reason stay server-side for SNOW-911 and SNOW-839, because sending the full record would roughly double a payload the offline cache holds ([why](decisions/a-slope-segment-is-the-shared-record.md)). **SNOW-976 adds `slope.aspects`**: one compass sector per segment, aligned with `angles` — `0` (N) to `7` (NW), each spanning 45° — and `null` where the angle is unknown or below 5° (`ASPECT_FLAT_DEG`), where an aspect is DEM noise. It feeds the aspect wheel (SNOW-1063) and costs about 1.3 kB on a 640-segment tour. **SNOW-1018 adds `legs`** beside `slope`: `[{"i": 1, "from": 0, "to": 41, "climbing": true}, …]` — the route cut at its transitions (`detect_legs`), for the route rail (`templates/includes/_route_rail.html`, `static/js/route_rail.js`). `from` and `to` are **segment indices — the index space of `slope.angles` — both inclusive**, never indices into `coordinates`: the slope record is walked on its own 25 m stride, so `track/leg_wire.py` maps each transition point onto the nearest segment boundary by along-track distance, using the sampler's own `cumulative_distances` / `stride_distances`. The legs tile the samples exactly — the first `from` is 0, the last `to` is N − 1, each `from` is the previous `to` + 1 — and a leg too short to hold one segment is folded into its neighbours. The key is **sent for an unsampled route too**: legs and the stride walk are both functions of `coordinates` alone, so an unsampled route's legs index the segments its record will have, and the client sizes its cursor from the last `to` + 1 when there is no `angles` array. A record `compact_slope` refuses is treated the same way. The key is omitted only for a track `detect_legs` finds no leg in (no elevation, or too short). **SNOW-1017 adds `point_from` / `point_to`** to each leg: the same leg in indices into `coordinates`, both inclusive, which `static/js/route_legs_core.js` slices the map's leg lines from. Unlike `from` / `to`, adjacent legs SHARE a point — each `point_to` is the next `point_from`, the first `point_from` is 0 and the last `point_to` is the last coordinate — so the lines meet with no gap. `static/js/map.js` filters `routes-line` and `routes-line-casing` on the presence of `legs`, so a legged route is not painted flat under its own legs ([why](decisions/legs-not-slope-classes-on-the-map.md)). From z14 the leg lines stop and `routes-slope-line` paints the route's `slope` segments in the six classes, each tagged with its leg by `slopeSegmentCollection` in `static/js/route_legs_core.js`. **SNOW-1053 adds `slope.seams`**: N + 1 indices into this feature's `coordinates`, one per boundary — the last coordinate at or before it — non-decreasing, the first 0 and the last the final coordinate. `segmentPaths` in `static/js/route_slope_core.js` draws segment i as `points[i]`, the coordinates after `seams[i]` up to `seams[i + 1]`, then `points[i + 1]`, so the classes lie on the leg casing instead of chording across a bend, and the cursor's dot sits half way along that path. The key is **omitted** when `compact_slope` cannot repeat the stride walk over the coordinates (no usable `stride_m`, or a different boundary count), and the client then draws each segment as its chord, as it does for a payload cached before the key. **SNOW-1728 adds `slope.steepest`**: one figure per segment, aligned with `angles`, in degrees — the steepest ground within 40 m of it (MSA40), `null` where the tileset has no value. It rates the route risk marks. The key is **omitted** for a route walked without it, and the marks then use the slope under the line. The trip page's inline payload carries the same key over its own geometry. |
| `GET /routes/<uuid>/terrain.json` | `routes:terrain` | `{"rows": […]}` — SNOW-1146: the route panel's terrain data, the figures behind the placed point. One row per 25 m segment by index, `terrain_detail`'s own (the same rows `/_route-terrain/<uuid>/` shows staff), carrying no coordinate; `[]` for a route never sampled. **Owner only**: 403 JSON for an anonymous caller, 404 for a route the caller does not own, staff included — the staff page is the route-agnostic view. Fetched once per route by `static/js/route_rail.js` the first time the data is revealed. Not `@require_htmx`; `Cache-Control: private, no-store`. |

**The rest of `/api/`** is not the map's and is documented elsewhere:
`api:version` and `api:sw_config` (the PWA shell contract,
[`offline-map.md`](offline-map.md)); `api:share_create`,
`api:bulletin_render_model` and `api:bulletin_caaml` (the bulletin page's
share and JSON alternates, [`site-structure.md`](site-structure.md));
`api:weather_detail` and its
`<int>` legacy redirect ([`weather-surfaces.md`](weather-surfaces.md)); the
five `api:edit_location_*` endpoints (the location editor, below); and
`api:mcp:endpoint` ([`mcp-server.md`](mcp-server.md)). `apps/map/api.py`'s
module docstring is the one-line map of all of them (moved from
`apps/public/api.py` by SNOW-1428).

**Per-region offline-basemap sizing (SNOW-521)**: `properties.download` on
`regions.geojson` (L4 only — MajorRegion/SubRegion never carry it) is a
small, flat summary projected from the region's precomputed
`basemap_download` field (`apps/regions/services/basemap_tiles.py`,
`blob_summary`, populated by `manage.py compute_basemap_download`) —
never computed at request time, since region geometry and the basemap
tile grid are both static:

```json
"download": {"count": 329, "mb": 17, "over_ceiling": false, "centre_tile": {"z": 14, "x": 8520, "y": 5820}}
```

The whole `download` key is omitted when the region has no computed
blob yet. The full blob (incl. `z`, the client-expanded tile ranges) is
only fetched — via `region-basemap-tiles` above — when the user clicks
the region's download icon. **`z`'s shape changed in SNOW-583**: a
region's tiles are now clipped to its real boundary plus a margin tile
(`apps.regions.services.basemap_tiles.build_region_blob`) rather than the
whole bbox rectangle, so `z` is
`{"<zoom>": {"<y>": [xmin, xmax]}}` — one row span per surviving row —
not the rectangular `{"<zoom>": [xmin, xmax, ymin, ymax]}` shape a
custom-area download's locally-built blob still uses (a user-drawn
rectangle genuinely is one; see
[`docs/decisions/region-downloads-clip-custom-areas-dont.md`](decisions/region-downloads-clip-custom-areas-dont.md)).
`static/js/basemap_download_core.js`'s `zoomRows` is the one accessor
every consumer handles both shapes through — required, not optional: this
endpoint serves a stale copy while it revalidates (`max-age=300`,
`stale-while-revalidate=86400`, with an ETag — SNOW-902), so a returning
client can still be handed an old rectangle blob until that revalidation
lands. See [`offline-map.md`](offline-map.md) for the full
client-side download flow.

The data flow on map load is: `map.js` fetches `regions.geojson?country=ch`
and the single-date ratings leg for `readDisplayDate()` — the `?d=` day, or
today (SNOW-793) — in parallel. Off that critical path it then loads the
UNION of the enabled providers' countries and the ACTIVE BASEMAP's, because
the EAWS boundary outlines are scoped by the basemap rather than by the
Bulletins rows (SNOW-891 — see
[`decisions/boundaries-follow-the-basemap.md`](decisions/boundaries-follow-the-basemap.md)),
and geometry that was never fetched draws no outline however the filter
reads. The leg is skipped only when neither is
known, which needs a page with no readable `data-today`; nothing is painted
then, because the map has not been asked for a day and inventing one is the
bug SNOW-660 removed. "Inventing" means the season's last populated day
specifically: today is a default, not an invention, because
`#map-date-ribbon` names it. Once both resolve, it calls
`map.setFeatureState({source: 'regions', id: numericFeatureId}, {rating})` for
each region, so the choropleth fill layer reads exclusively from feature-state
(no property-based fallback). Regions with no bulletin today are absent from the
ratings response; their feature-state is left unset and the `match` expression
defaults to `no_rating`.

Because rating is feature-state, and `MAP.setStyle()` (the basemap picker)
wipes feature-state along with the source, **every basemap swap has to
repaint the whole choropleth** — otherwise every region falls through to
`no_rating` and the map goes grey. `map.js`'s `repaintAfterStyleSwap` does
that, taking the date from `currentDisplayedDate` in preference to
`readDisplayDate()` (the two can differ mid-session — a timelapse frame
commits a date without writing one). When neither is known — no committed
date, no `?d=`, no readable `data-today` — the swap repaints **nothing**:
the wiped feature-state is the correct, uncoloured map (SNOW-660).

The fill itself is painted **translucent**, at the step the visitor chose
from the layers menu's "Bulletin opacity" row (SNOW-656,
[`decisions/bulletin-fill-is-a-user-choice.md`](decisions/bulletin-fill-is-a-user-choice.md)),
and takes the raw `RATING_COLOURS`. That reversed an earlier decision to
paint it opaque with the translucency baked into the colours by
`compositeOverBackdrop()` in `static/js/choropleth_core.js` — a translucent
fill blends with the basemap, so one rating renders as a slightly different
colour on each of the five basemap styles, a cost the reversal accepts
knowingly. The helper stays in `choropleth_core.js` for the legend; nothing
in `map.js` composites any more. See
[`decisions/choropleth-blended-not-translucent.md`](decisions/choropleth-blended-not-translucent.md)
(historical).

The shared top-nav partial used on the map and other public pages is
documented separately in [`nav_implementation_spec.md`](nav_implementation_spec.md).

## Edit-resorts mode (SNOW-74) — superusers only

`/map/?edit=resorts` enters resort-edit mode when the request user is a
superuser (SNOW-86 gated this on an `edit_map` waffle flag seeded
`superusers=True`; SNOW-724 replaced the flag with the equivalent Django
check, same audience). The page renders a right-hand panel with a
queue of resorts that need geocoding (`Resort.objects.needs_geocoding()`
— missing coords or `needs_review=True`) plus a search box across all
resorts.

**Placement.** Click the map to drop a draggable orange
`maplibregl.Marker`, then drag to refine; selecting a resort that already
has coordinates pre-places the marker so it can be dragged without a first
click. This deliberately does **not** use the shared centre pin
(`window.PlacePicker`, `static/js/place_picker.js`) that the
favourite-create and field-observation flows position with. That surface
exists because a dragged pin is occluded by the finger placing it — a
touch problem. Edit-resorts is a staff tool driven with a mouse on a
desktop, where the trade runs the other way: a marker is anchored to its
coordinate, so zooming in to check a placement keeps the pin locked to the
spot it marks instead of leaving it on screen while the ground moves
underneath. SNOW-649 dropped the Playwright panel tests without porting them,
by explicit decision — a staff-only editing surface on no user journey, where
a break costs a staff member an afternoon rather than a user a bad decision on
a slope. The manual script covers it, so a later "unify the placement
surfaces" pass has to argue with this paragraph rather than with a test.

While a draft marker exists the map is cleared to the basemap
(`window.PlacementFocus`), which hides the resort-points layer — so
tapping a pin to jump to that resort only works before a draft is placed;
otherwise pick the row from the panel list. **Cancel** (or Escape)
discards the draft and brings the overlays back.

**Details.** The panel's collapsible "Resort details" section edits the
hand-curated metadata fields (SNOW-500 — alternative name, operator,
website, lifts, runs, piste km, base/top elevation, typical season
open/close). Each input carries `data-resort-field="<model field>"`; the
server-side list they are validated against is
`apps.regions.forms.RESORT_DETAIL_FIELDS` (a `ResortDetailsForm` ModelForm, so
every constraint stays on the model). Adding a field means adding it in
both places and nowhere else.

One **Save** POSTs `{latitude, longitude, details}`, which sets
`geocode_source="MANUAL"`, `geocode_confidence=1.0`, `geocoded_at=now()`,
clears `needs_review`, and writes the detail fields — a save is a manual
confirmation of the marker's position as well as of the details. The
button reads "Saving…" and is disabled for the round trip, and a
confirmation line (`#edit-resorts-status`, `aria-live`) reports the
outcome before clearing itself; the readout's "Current" row catching up
with "Draft" is otherwise too quiet to notice. Run
`manage.py dump_resorts_sheet --commit` afterwards to persist a session
of edits to git.

**Adding a resort.** The **New resort** button switches the same target
block into create mode: the placement surface, the paste box, the details
section and Save all behave as they do for an edit, but there is no row
behind it, so the panel also asks for `name` — the one value nothing else
can supply — and offers `canton`. There is deliberately **no region
picker**: the parent region is derived server-side from the placed pin
(`_region_for_point`), the same lookup that auto-rebinds an edited
resort's region.

**Canton is inherited, not required.** Left blank, it is taken from the
resorts already in the derived region (`_canton_for_region` — the most
common non-blank value, ties broken alphabetically). This is right for
all but border cases: across the curated set, 65 of the 66 regions
holding resorts have one canton between them, and the exception is a
resort recorded as `BE/VS` rather than a genuine disagreement. Sending a
canton overrides the inherited one, which is how a border case or a
mis-tagged region gets corrected. The one case that must ask is a region
with no resorts to read from — `400 invalid_identity`, naming the region.
Nothing derives canton from geometry: the polygons are EAWS warning
regions, not cantonal boundaries.

**What is mandatory is marked.** Name carries an asterisk and
`aria-required`; the canton placeholder reads `auto`; and a hint line
under the readout names whatever is still outstanding ("Needs a name and
a pin.") rather than leaving a disabled Save button to be interpreted. A pin in a no-coverage gap is refused with
`400 no_region` rather than creating a row with a guessed parent
(`Resort.region` is not nullable), and a name that already exists in the
derived region is refused with `409 duplicate_name` — nearly always a
double-click rather than a genuine second resort. Canton is asked for
because there is no cantonal geometry to read it from; the region
polygons are EAWS warning regions, not cantons. On success the new row is
spliced into the in-memory catalogue and selected, so the operator
continues in the ordinary edit flow on the resort they just added.

A created resort lives only in the environment's own database (see
[`docs/decisions/resorts-are-editable-data.md`](decisions/resorts-are-editable-data.md)):
run `dump_resorts_sheet --commit` to write it into
`apps/regions/data/resorts.tsv`. That both carries it to other worktrees
and CI *and* lists it, so the next `import_resorts` reconciliation does not
delete it as an unlisted row — one command now does both jobs.

| URL | Name | Method | Notes |
|-----|------|--------|-------|
| `/api/edit/resorts/queue/` | `api:edit_resorts_queue` | GET | Superuser-only. Returns `{all_resorts, sub_regions}`, ordered `region_id ASC, name ASC` so the panel can group rows by L2 area (e.g. `CH-41`). Each entry carries a `details` object holding every `RESORT_DETAIL_FIELDS` value, so selecting a row needs no second fetch. |
| `/api/edit/resorts/<slug>/save/` | `api:edit_resort_save` | POST | Addressed by `Resort.slug` since SNOW-798 (`<slug:slug>`), never the pk. Superuser-only. JSON body `{latitude, longitude, details?}`; coordinates outside `_SWISS_BBOX` are hard-rejected with 400. `details` is optional and may be partial — an omitted key keeps its stored value. An invalid field returns `400 {"error": "invalid_details", "fields": {…}}` and writes nothing at all, coordinates included. |
| `/api/edit/resorts/create/` | `api:edit_resort_create` | POST | Superuser-only. JSON body `{name, canton?, latitude, longitude, details?}`; same coordinate and `details` rules as `save`. The parent region comes from the pin; an omitted `canton` is inherited from that region's existing resorts. Returns `201` with the same body shape `save` answers with (a catalogue entry plus geocode provenance). Errors: `400 invalid_identity` (blank/over-long name, or a canton the region cannot supply), `400 no_region`, `409 duplicate_name`. |

All three endpoints 404 for a caller who is not a superuser
(`_require_edit_map_admin()` in `apps/map/editor.py` raises `Http404`) —
404 rather than 403, so the URL admits nothing about what sits behind it.
The page itself silently falls back to the normal map when `?edit=resorts`
is set by anyone else (`apps/public/views.py`), so the URL is safe to
bookmark.

`/map/?edit=locations` (SNOW-755) is the sibling editor for the curated
`Location` estate — `map_edit_locations.js` + `map_edit_locations_core.js`,
the `edit_locations_panel.html` partial, and five endpoints under
`/api/edit/locations/` (`queue`, `create`, `<short_id>/save/`,
`<short_id>/link/`, `links/<uuid>/unlink/`), gated the same way. The
`apps/map/editor.py` module docstring documents each (moved from
`apps/public/api.py` by SNOW-1428).

`/map/?edit=places` (SNOW-1616) is the third sibling editor, for the
place-candidate review queue rather than a curated estate —
`map_edit_places.js` + `map_edit_places_core.js`, the `_edit_mode_bar.html`
bar (no side panel: the queue has no fields to fill) and the
`_edit_place_sheet.html` decision sheet, and the three `/api/edit/places/`
endpoints (`queue`, `<uuid>/decide/`, `<uuid>/undo/`), gated the same way
and documented in full in `apps/map/editor.py`'s own module docstring. See
"Reviewing imported places on the map" above for what it draws and how a
decision is made.

Coordinate-ordering pitfall (called out in `static/js/map_edit_resorts.js`):

- DB columns: `latitude`, `longitude`.
- JSON wire format: `{"latitude": …, "longitude": …}` (keyed by name — unambiguous).
- GeoJSON: `coordinates: [longitude, latitude]` per RFC 7946.
- MapLibre marker: `marker.getLngLat()` returns `{lng, lat}` (note `lng`).

### Persisting edits — `dump_resorts_sheet`

Edits land in the local SQLite only. Run the dump command after a session
of placements to write them back to `apps/regions/data/resorts.tsv` — the
one file that describes a resort, and what carries them to other worktrees
and CI:

```bash
uv run python manage.py dump_resorts_sheet          # dry-run, prints diff
uv run python manage.py dump_resorts_sheet --commit # writes the file
git diff apps/regions/data/resorts.tsv              # review
```

The dump keeps each existing row in its current position (so a re-pinned
coordinate is a one-line diff), appends rows the sheet has never seen in
name order, writes retired resorts with their `status`, `retired_at` and
`retired_note` (SNOW-1404), and carries a retired sheet row the database
does not hold through verbatim, so the record of it is kept. Round-tripping the committed sheet
through the database and back out is a fixpoint, asserted by
`tests/regions/management/commands/test_dump_resorts_sheet.py`.

Without the dump step, edits live only on the operator's laptop. Mirrors
`refresh_eaws_fixtures`'s safe-by-default convention (read-only without
`--commit`).

No deploy loads the sheet — production coordinates are edited in that
environment, not shipped from git
([`resorts-are-editable-data`](decisions/resorts-are-editable-data.md)).
