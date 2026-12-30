---
name: recorded-days-show-on-their-own-day
description: your_season, recordedDay, recordedDayFigures — a recorded day is drawn on its own day only, under Conditions › Your recordings
status: current
last-reviewed: 2026-12-30
---

# A recorded day shows on its own day, under Your recordings

> Amended by SNOW-1779: with no Conditions switch the recordings follow the date row and their own switch alone, which is in the Routes panel. `ONLY_IN` and `map_mode_core.js` are gone.

SNOW-1742. Accepted 2026-12-24. Supersedes in part
[`every-line-is-on-the-map.md`](every-line-is-on-the-map.md) (SNOW-1731).

## Decision

**Recorded days leave the everyday map.** At rest the Routes overlay draws
Planned trips and Other routes only. A Recorded line, a trip with
`started_at`, is drawn by its own switch, **Your recordings**
(`overlayState.your_season`), a row in Layers › Conditions under
Observations, with the hint "GPX recordings for the selected day". It is ticked by
default and remembered (`snowdesk.map.overlay.your_season`), and shown only
to a reader who can upload a route (`routes_upload_eligible`).

**It draws the date row's day only.** With Conditions on and the row ticked,
the recorded, recorded-casing and lift layers are filtered to the Features
whose `date` is the day shown (`recordedDay` and `tripLineFilters` in
`static/js/map_lines_core.js`). ‹ ›, the calendar and ▶ change which day
shows; nothing builds up. With Conditions off, the row is suppressed, never
switched off: it is one of `ONLY_IN[DATED]` in `map_mode_core.js`. With the
`map_modes` kill switch off the map counts as dated, so the row sits beside
Observations in the older menu and still draws the day.

**It was called "Your season" until 28 December 2026.** The switch shows one
day, so the name promised more than it did (SNOW-1767). The stored key, the
layer and the code names are still `your_season`.

**Trips the reader joined count**, as Recorded lines did (Hugo, 2026-12-24).

**The key gives the day's figures** (Hugo,
2026-12-24): "Your recordings · Sun 21 Dec · 22.8 km · 2,322 m ↓". A day with
two recordings adds them together; an unknown descent on any of them leaves
the descent out (`recordedDayFigures`). The descent is the render's, as the
trip's sheet shows ([`route-heights-come-from-the-terrain-model.md`](route-heights-come-from-the-terrain-model.md)).
The key is hidden when the day has no recording drawn. It wraps on a phone.
Planned and Other shared it until 28 December 2026
([why they left](every-line-is-on-the-map.md)).

**An open recording stays until its sheet closes** (Hugo, 2026-12-24). The
`trip-route-*` layers are not filtered by day, so changing the day,
switching Conditions off or unticking the row leaves it drawn. Closing the
sheet keeps the day the reader moved to: `restoreTripDay` moves the date
back only when the reader did not pick another day meanwhile. That holds for
recordings only: the trip's route Feature carries `recorded`
(`started_at` is set), on the uuid and the share endpoint alike. A planned
trip's sheet still puts the earlier day back on close (SNOW-1579).

**Opening a recorded day moves the date row to it.** `?trip=`, `?line=`
and Saved › Trips already did. A Saved › Routes row under Recorded now does
too (`handleLineOpen` in `static/js/routes.js`, reading the row's
`data-trip-kind`), and it no longer switches Routes on. A Planned row opens
as before, leaving the date alone.

## Why

Every recording at once drew the whole season as a green tangle on the
everyday map, where a reader plans tomorrow. A recording is a day as the
watch kept it: it belongs beside that day's bulletin, observations and
weather, which is what Conditions is for. Its figures are what the reader
looks for when they step back through the season.

## How

- `trip_lines_geojson` (`apps/trips/views.py`) adds `date` to every Feature,
  and `distance_m` and `descent_m` to a recorded `line` Feature. It still
  answers every trip in one query, so the offline copy (`trip_lines`) draws
  any day without a network.
- `kindLineLayers` (`static/js/route_drawing_core.js`) gives planned and
  recorded lines a casing each, with separate visibility for each kind.
  `OVERLAY_LAYERS.routes` owns the planned pair; `OVERLAY_LAYERS.your_season`
  owns the recorded line, its casing and the lifts.
- `map.js` reads and installs the trip lines when either Routes or Your
  season is on (`ensureTripLinesRead`), and re-applies the filters and the
  key in one `syncRecordedDay()` on `snowdesk:date-changed`,
  `snowdesk:map-mode-changed`, the row's toggle and each load.
  `window.pwaYourSeasonLayer` is the row's bridge.
- Help explains it in "Recordings and Your recordings" (`_topic_routes.html`),
  with live-mock pictures of the row and the key. The layers menu's row
  rules moved from `static/css/map.css` to `src/css/main.css` so `/help/`
  can draw the row.

## Consequences

- Neither switch writes the other's preference: Routes off and Your recordings
  on draws the day's recording and no planned line.
- Saved › Routes still lists recorded days under Recorded.
