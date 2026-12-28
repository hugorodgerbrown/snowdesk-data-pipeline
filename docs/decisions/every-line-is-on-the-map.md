---
name: every-line-is-on-the-map
description: trip_lines_geojson, map_lines_core.js — planned trips and routes on the map, Planned / Other; detail on the selected line
status: current
last-reviewed: 2026-12-24
---

# Every line is on the map, and detail is on the selected one

SNOW-1731. Accepted 2026-12-23.

> **Superseded in part by SNOW-1742 (24 Dec 2026):** Recorded lines are no
> longer drawn at rest. They draw on their own day only, under Layers ›
> Conditions › Your recordings, and the key gives that day's figures beside
> Planned and Other. A Saved › Routes row under Recorded now moves the date
> row to its day. See
> [`recorded-days-show-on-their-own-day.md`](recorded-days-show-on-their-own-day.md).

## Decision

**Every line the reader has is on the map at once.** Their trips, the
ones they organised and the ones they joined, and their routes. The routes
overlay draws them all, and it is ON by default now (`overlayState.routes`
in `static/js/map.js`). A stored OFF is still respected.

**Three kinds, told apart by colour.**

| Kind | What it is | At rest |
|---|---|---|
| Recorded | a trip with `started_at`, i.e. a GPX recording with times | solid green, `--color-line-recorded` |
| Planned | every other trip | dashed blue, `--color-line-planned` |
| Other | a route that is not the line of a Planned trip | the route colour, `--color-route-line` |

A recorded line's lift rides (`track_render.lift_ranges`) are cut out of
it and drawn thin, dashed and grey (`--color-line-lift`). The colours are
mirrored in `static/js/route_drawing_core.js` (`kindLineLayers`). From the
bottom the order is Other, Planned, Recorded.

**Planned is wider than the ontology's "planned trip".** In
`docs/ontology.yaml` a trip is *planned* while `has_happened` is false; a
trip with notes or an observation has happened. On the map and in Saved →
Routes, Planned means **no recording**: a past trip with only notes or an
observation stays Planned, dashed blue, until a recording is added (Hugo,
2026-12-23). The line's look says whether there is a track, not whether
the day is over. The trip's eyebrow ("Trip · Fri 13 Mar") is unchanged.

**At rest a line is one flat stroke.** The legs, the slope classes from
z14, the numbered transitions, the lift rides and stations and the start
and finish draw on the selected line alone: the one whose sheet is open
(`routeFilters` in `static/js/map_lines_core.js`). The risk band stays on
every route drawn (SNOW-1723). Selecting a line lights it and fades every
other line, trips and routes alike (`selectionPaint`).

**A route a Planned trip was planned from is hidden.** The trip's line is
that line, so drawing both would show it twice. `routes.geojson` marks it
`planned: true`; it is not drawn at rest and not listed under Other, and it
carries no risk marks. It stays in the feed, so `?route=`, the trip route
picker and offline areas still find it, and it draws when selected. It
returns when no Planned trip uses it. A Save to my routes copy names no
plan, so it is Other. SNOW-1738 retired Save to my routes, since the
trip's own line is already here; the copies made before stay under Other.

**A trip's own line is the one selected.** A tap on a trip line, or its row
in Saved → Routes, opens the trip's sheet without moving the date row or
the camera (`pwaTripOpener.open(uuid, {moveDate: false, frame: false})`).
Its line at rest gives way to its `trip-route-*` layers until the sheet
closes. `?trip=` and Trips → View on the map still move to the trip's day
and frame it, and so does a line's own link, `?line=<token>`, for a trip's
line (SNOW-1733); a route's moves no day. SNOW-1579's substitution of the viewer's saved route
(`saved_route_uuid`) is gone.

**A tap where lines overlap opens the nearest one** (SNOW-1735). A tap
reaches every line within 8px of it, and where lines run together that is
several. `pickLine` in `static/js/map_lines_core.js` measures each line's
screen distance from the tap, the pieces of one line counted once: the
nearest opens. The open line keeps the tap unless another is more than 4px
nearer, so a tap on it where others run alongside places its point. Lines
within 2px of the nearest tie, and the one drawn on top opens: where two
lie exactly on top of each other, the reader gets the one they see. Pins
and weather symbols still take a tap first, and a route waiting to sync is
still passed through.

**Saved → Routes lists every line** under Planned (soonest first), Recorded
(newest first) and Other, each row led by a sample of its line. A heading
with nothing under it is left out. A press on a row opens the line's sheet
as well as framing it. Trip rows have no "…" menu: the sheet and Saved →
Trips hold a trip's actions. SNOW-1733 gives a trip row one action, Share
line, so it is a bare icon (design-system rule 5); an owned route row's
Share is Share line ([`a-line-has-one-permanent-link.md`](a-line-has-one-permanent-link.md)).

**The map carries a key** (`public/partials/_map_line_key.html`) beside the
legend toggle, naming the day's recordings with their figures and hidden when
the day has none. It named Planned and Other too until 28 December 2026, when
Hugo removed them: "adds nothing". Saved → Routes shows each kind beside a
sample of its line, and Help's Map key says what the colours mean. The
legend's route rows key the selected line.

## Why

Before, the map drew routes only, and only once the reader switched them
on; a trip's line appeared only when the trip was opened. A reader could
not see their season at a glance, and a planned day sat in the same colour
as a route they had saved years ago.

Colour now says the kind. The legs and slope classes also speak in colour,
and every line drawn in them at once was unreadable, so that detail is kept
for the one line being read (Hugo, 2026-12-23: shading on the selected line
only is fine for now).

## How

- `trip_lines_geojson` (`apps/trips/views.py`, `/trips/lines.geojson`)
  answers every trip of the reader's, `Trip.objects.for_user`, in one query.
  A Feature per line or lift, MultiLineString, with `trip_uuid`, `kind`
  (`planned` / `recorded`) and `role` (`line` / `lift`). Private and
  `no-store`; 403 signed out. Offline, the map reads it from the overlay
  cache as `trip_lines`, principal-scoped like `routes`, and an area
  download stores it.
- `map.js` installs the `trip-lines` source and its layers
  (`kindLineLayers`) with the routes overlay, refetches on
  `snowdesk:trips-changed` (`static/js/trips_panel.js` announces renames,
  deletes, uploads and Add to), and applies `map_lines_core.js`'s filters
  whenever the selection or the data changes.
- `pwaRouteOpener.open(uuid | token)` opens a route's sheet from its row.

## Consequences

- The trip page and the meeting picker draw as before; `kindLineLayers` is
  the home map's alone.
- `saved_route_uuid` still rides on a trip's route Feature, read by nothing
  on the map.
- A trip's sheet opens offline only where its `route.geojson` is held; its
  line at rest draws from the cached `trip_lines`.
