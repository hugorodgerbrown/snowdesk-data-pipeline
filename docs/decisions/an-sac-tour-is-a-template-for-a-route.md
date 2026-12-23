---
name: an-sac-tour-is-a-template-for-a-route
description: An SAC ski tour (SkiTour) is found by its summit, opened unsaved in the route panel, saved as a copy (Route.source SKI_TOUR)
status: current
last-reviewed: 2026-12-23
---

# An SAC tour is a template for a route

## Decision

**A `SkiTour` is reference data that nobody owns. It becomes a `Route` only
when a reader saves it, and then as a copy.** "Save to my routes"
(`routes:ski_tour_save`) calls `save_ski_tour`, which goes through
`write_route_copy`, the same path a claimed share takes (and a saved trip
did, until SNOW-1738), so
the per-account cap applies the same way. The copy is an ordinary `Route`
with `source = Route.Source.SKI_TOUR` and `ski_tour_uuid` set to the tour's
`source_uuid`. Its points are the tour's line, `[lon, lat, None]`, its
heights come from the terrain model, and its name is the summit and SAC's
name for the way: "Signalhorn (GR) · Von der Chamonna Tuoi CAS". After
saving, the reader can rename it, share it or plan a trip with it like any
other route, and later imports never change it.

**A tour is chosen by its line (SNOW-1306).** Every tour is drawn as a
way up or a way down at every zoom: a way up in SAC's deep blue, a way
down in sky blue (two layers, `ski-tours-line` and `ski-tours-line-down`).
Both are solid, told apart by colour alone (SNOW-1307): SAC's own legend draws a solid line for the itinerary, a dash
for a leg needing extra care and a dot for one climbed on foot, so a dashed
way up told an SAC reader something SAC never said. So the reader can tell up from down before tapping
anything (Hugo, 29 Oct 2026: "it would help … if you could see a visible
difference between ascents and descents, even when zoomed out"). A tap on
a line opens the tour whose line passes nearest it
(`ski_tours_core.nearestTour`).

A summit or hut is a label: a dot and its name, placed by `build_summits`
at the median of its tours' target ends, and not a target (Hugo, 30 Oct
2026: "Just a label for now. Users can see the routes."). Until then a tap
never picked a tour for the reader. A summit opened a list of its ways up
and down, and a tap near several lines opened "N routes pass here"
(`routes:ski_tour_list`). Hugo found going from a summit to a list to a
route and back again confusing, and both the list and that rule are gone.
A tap near a hut where six tours meet now opens the nearest one, and the
reader moves the tap to pick another.

**SAC's points are never edited (SNOW-1287).** A tour is drawn, measured
and saved on exactly the points swisstopo publishes for it: if SAC's tour
stops at the top, so does ours. SAC publishes most of its tours as a way
up with a descent figure and the guide's "as ascent", skied back down the
line it climbed (2,503 of the 2,941). We add no point for it. SNOW-1286 had
drawn such a tour there and back, the line followed by itself reversed,
so its profile, distance and estimate would cover the day; Hugo reversed
that the same day, because a line we made up is not SAC's. A terrain
record walked over that doubled line carries a `there_and_back` mark;
`tour_slope_samples` does not hold one, so the next reader to open the
tour walks it again one way, and `save_ski_tour` never copies one. A copy
saved while the doubled line was live (staging only) keeps it.

**The panel infers nothing about the half it does not draw, and shows
only our figures (SNOW-1302).** SAC's height figures measure something
different from ours. SAC's is summit minus start; ours is the cumulative
climb along the line. Shown side by side, the two read as a contradiction,
and on a way down SAC's "↓ 1860 m" sat beside our "2359 m ↑". So the panel
shows only the line's own figures, plus SAC's grade and
guide time (Hugo, 2026-10-29: "instead of inferring anything").
"↓ via ascent" and `descends_via_ascent` are gone with it. The grade and
time sit at the end of the figures row, the time tagged "SAC" so it never
reads as the app's own estimate: "2.3km · 351m ↑ · 49m ↓ · 1h30m SAC · F"
(`formatMetaLine`'s `sac`, `tour_properties`' `sac_time_s`). The sentence
that said which half of the tour the line is ("Route shows the ascent
only.") was removed on 2026-10-31 (Hugo): the header is the title, one row
of figures and the buttons, and the SAC guide is one tap away.
A way down now runs from its summit (SNOW-1306, below).

**A tour is one leg, and a way down is what SAC calls one (SNOW-1304).**
SAC publishes the ways up and the ways down to a summit separately, so a
reader can climb by one and ski down another (Hugo, 2026-10-29). The open
panel and the map drew each tour as one leg, in its direction's colour
(`one_leg`). SNOW-1310 removed that: every tour is drawn as its legs, see
"An SAC tour looks like SAC's" below. The way-down label still orders the
line and names the panel's half. Before this, the panel cut the line into
legs by the order of its points, and that order is no guide: SAC draws
2,743 of its 2,941 lines from the valley to the summit, ways down
included. A tour is a way down when SAC names it one in any of its
languages ("Abfahrt", "Descente", "Discesa", "Descent" at the start of
the name), or gives it a descent figure and no ascent. That is 403
tours. The figures alone missed 104 named descents that carry an ascent
figure too, such as the re-climb on "Descente à la cabane de Chanrion"
(↑420 ↓1,660).

**A saved copy keeps what SAC adds (SNOW-1303).** A copy's panel shows the
same SAC block as the tour's, without the Save button: grade, guide time,
which half of the tour the line is, and the guide link (Hugo, 2026-10-29:
"Yes to keeping the SAC data with the route"). Nothing SAC-specific is
copied onto `Route`. `routes_geojson` looks the tour up by
`ski_tour_uuid`, in one query for every copy, and adds its
`tour_properties` as `sac`. A copy whose tour a later sync removed reads
like any other route.

**A way down runs from its summit, a way up to it (SNOW-1306).** Hugo,
29 Oct 2026: "Yes to descent running from peak down." `tour_points` turns
the line round when its order disagrees with its direction
(`runs_reversed`). The points are SAC's, in the reverse order, and none is
added or moved, so SNOW-1287 holds. The profile, the figures, the estimate
and a saved copy all run the way the tour goes. A copy saved earlier keeps
the order it was saved in.

The terrain decides which end is the top. A walked record carries the
order it was walked in (`walked_reversed`; none means SAC's own), so its
first and last heights say which way SAC's line runs. Before a tour has
been walked, the guess is the end nearer its summit, where other tours
place it. A summit with one tour is placed at that tour's own last point,
so it says nothing, and the guess falls back to SAC drawing upwards (2,743
of 2,941). The first walk checks the guess against the heights it found,
and walks the line again the other way round when the guess was wrong.

A record walked before this rule is still held when the order it was
walked in is the right one, and the nightly backfill only marks it
(`needs_only_marking`). One walked the wrong way is walked again.

**The SAC guide is for members or subscribers.** SAC's route portal asks
anyone else to sign in and subscribe. The panel said so under the link
until 2026-10-31, when Hugo removed the line to simplify the header; the
layers menu still names the portal. The "SAC ski tours © swisstopo"
credit stays in the panel, so a saved copy opened with the tours layer
off still carries it.

**An unsaved tour opens in the same route panel as a saved route.**
`routes:ski_tour_feature` builds the tour as an unsaved `Route`
(`draft_tour_route`) and answers with `_route_feature`. The profile, legs
and estimate therefore come from the code that will show them once the
tour is saved. The Feature has no `uuid` and no `token`, so the panel
offers none of a route's own actions. Its figures row ends with SAC's
grade and guide time, labelled as SAC's; its claim slot holds the Save
button, SAC's guide link and the swisstopo credit. On the map, the tour is drawn in a slot of its own (map.js
`window.pwaSkiTourRoute`), as a trip's route is, with its own cursor.

**The terrain is sampled once per tour, ahead of time, and kept on the
tour.** Walking the terrain grid under a 10 km line takes several seconds,
which is too long for a tap. Since SNOW-1288 every tour is walked before
anyone opens it. Since SNOW-1316 the reference-data service walks and
draws each tour once, on `SourceSkiTour` (`render_ski_tours`, daily), and
every instance copies the walk and the drawing into `SkiTour` from the v2
`ski-tours` feed ([pure-track-maths-is-a-package](pure-track-maths-is-a-package.md)). So a
tour opens with its profile at once, as a saved route does, and every
saved copy inherits the record without sampling again. A sync that
rewrites the tour clears it, and the next night's run walks it again. A
tour the job has not reached yet falls back to the first reader's open:
the first answer is sent at once without the terrain, flagged
`terrain_pending`, and the panel asks again with `?sample=1`, which
samples the line and stores the result.

**The tours and their summits are the map's ski-touring layer, and
everything it draws can be tapped** (SNOW-1285). The layers menu's "Ski
touring" row opens a page with two switches, Tours and Summits, under a
master that is on while either is (as the boundaries' master is). Both are
on by default, and both are drawn from z9. Below z12 the tours come from
`/api/ski-tours.geojson?overview=1`: every tour at once, each line thinned
to about 20 m (`ski_tours.tour_overview`, ~0.6 MB gzipped, loaded once).
From z12 they come from the view's own rectangle at full detail. A tap
works the same way at every zoom. The ids are `OVERLAY_LAYERS.ski_tours`
and `.ski_summits`, and map.js keeps the switches (`window.pwaSkiRoutes`).

swisstopo's raster of its whole network (`ch.swisstopo-karto.skitouren`)
is no longer drawn on the map. SNOW-1283 kept it at every zoom because the
network is bigger than SAC's tours (round the Wildhorn, 19 tours against
111 segments), and SNOW-1285 first faded it under bold tours. Hugo found
lines that could be seen but not tapped confusing (28 Oct 2026), so it
went. The network is still drawn where it is used: in draw mode, as the
amber line a leg snaps to (`/api/ski-network.geojson`, SNOW-1319), from the
same z9 the tours start at while "Snap to known ski routes" is on (SNOW-1322). The
map no longer calls swisstopo's tile server for it.

### A summit is found by search too (SNOW-1294)

Hugo, 29 Oct 2026: "Would be good to have summits in the search." The map's
search lists SAC's 1,799 targets (1,663 peaks and 136 huts) under "Summits
and huts", from the same `summits()` list the Summits layer draws, served
whole by `/api/ski-summits.json` (`api:ski_summits_json`) and read once,
the first time search is focused, never on map load. A row reads
"Summit · 3,159 m · 4 SAC tours" or "Hut · …"
(`search_core.buildSummitEntries`), matches on its name, and ranks under a
region or resort that matches as well (`TYPE_RANK`). Picking one turns the
ski-touring layer on and flies the map to the summit
(`window.pwaSkiTours.openSummit`), where the reader taps a tour's line.
It no longer opens a list (SNOW-1306). Behind the `route_drawing` flag
with the layer; while the flag is on the field says "Find a region, resort
or summit".
Offline (SNOW-1320), the list reads from the overlay cache (`ski_summits`,
public), stored by every read that lands and by an area download; the tours
do not, so a summit picked without signal toasts "Tours need signal".

**A summit is not a Location.** Curated Locations are the set Snowdesk pays
to forecast (four fetches a day at 2.4 weighted calls each); adding every
summit would cost about 18,900 calls a day against a 10,000-call free tier
([why](snowdesk-decides-where-a-forecast-is-fetched.md)). A summit shows
no forecast, so nothing borrows one either. A generic "searchable, no
forecast" Location waits for a second, non-SAC source of places.

## Why

- **A copy, not a reference.** A saved route is the reader's to rename,
  share and plan with. Linking it to a record that the weekly import can
  rewrite would let swisstopo change someone's plan under them. Keeping
  `ski_tour_uuid` is enough to say where the copy came from.
- **Lines, labelled by summit.** People choose a tour by its objective,
  so every summit is named on the map. But a list between the summit and
  the route was one step too many: the lines themselves, up and down told
  apart, are the choice (SNOW-1306). The overlap is real (6 tours pass one
  point just outside the Silvrettahütte), and a tap there takes the
  nearest.
- **One panel.** A second panel for tours would be a second set of
  figures that could disagree with the saved route's.

## Consequences

- `Route.Source` gains `SKI_TOUR` ("SAC route"), and the GPX export
  credits SAC and swisstopo for it. Like a drawn route, it exports the
  terrain track, because no heights were recorded.
- The routes panel offers three ways to add a route while `route_drawing`
  is on: Find a route, Create a route and Upload a GPX
  (`public/partials/_route_add_menu.html`). They replace the panel's own
  add button, and the empty-state sentence names all three. Since 8 Nov
  2026 they sit in a menu behind a + roundel beside the panel's ×, so the
  route list keeps the room.
- The tour panel has the route panel's terrain rows (the "terrain data"
  fold) too, from `routes:ski_tour_terrain` by the tour's uuid
  (SNOW-1282). It reads only the record the tour already holds, so a tour
  never sampled answers no rows until the panel's `?sample=1` refill has
  built one.
- A tour stored in several parts is read as one line from start to
  finish (`ski_tours._chained`, SNOW-1282). swisstopo stores 258 of the
  SAC tours as parts out of order, a tree of the way and a short spur, and
  joining them in stored order doubled the line back on itself. The way is
  the longest path between two loose ends, run in the direction swisstopo
  drew most of it. The map still draws every part, spur included.
- Opening a tour leaves the camera where it is, as a tap on a saved route
  does (Hugo, 2026-11-29): the open tour is lit and every other tour and
  saved route dims to the GPX Explorer's 0.3 while the panel is open
  (`ski_tours.js` `paintSelection`, map.js `selectRoute`, both through
  `route_drawing_core.js` `selectionPaint`). Zooming is asked for: the
  panel's "…" menu has Zoom to route, which frames the whole tour beside
  the panel (map.js `frameRouteLine`), and, while a point is placed, Zoom
  to point, which centres it at z14. From 2026-10-31 to 2026-11-29 opening
  a tour framed it, as opening any route then did; saved routes stopped on
  2026-11-26, and a tour still zooming in on every tap read as a bug.
  SNOW-1284's `frameTour` and `ski_tours_core.fitsView`, which moved the
  camera only when part of the tour was hidden, were removed earlier.

**An SAC tour looks like SAC's until it is saved (SNOW-1307).** With the
tours layer on, tours drawn in a route's own grey and fuchsia drowned out
the reader's routes (Hugo, 2026-10-30), and a tour opened in the panel
showed no downhill stretches that appeared once it was saved. So a tour
is drawn as a route is, as its legs, cut where the ground turns from its
held terrain (`wire_legs`), never as a tour-wide "up" or "down" (Hugo:
"We are still prequalifying routes as ascent / descent rather than
showing the legs"). That holds on the map at rest too: the tours layer
gets one Feature per leg with its `climbing` (`leg_parts`, in both the
bbox load and the overview), and a tour with no terrain yet is SAC's line
as it is, `climbing` null, drawn deep blue until the nightly backfill
walks it. The legs are read from the tour's stored render
(`SkiTour.track_render`, SNOW-1309, written by `_keep` with every terrain
record through `store_terrain`), because a tour never changes, and cutting
all 2,941 per request took 35 s. The nightly backfill builds the render
for tours walked before, without walking them again. A route and a tour
hold the same record; a tour only adds SAC's metadata
([why](a-track-is-rendered-once-and-stored.md)). A tour
is drawn in SAC's colours: `--color-sac-climb` (deep blue) and
`--color-sac-descent` (sky blue), mirrored as `SAC_CLIMB_COLOUR` /
`SAC_DESCENT_COLOUR` in `route_legs_core.js`. The open tour's map line
(`route_drawing_core` `colours`, `solidClimb`), its profile (the panel's
`data-route-tour`) and the tours layer all use them. None of it is
dashed: on SAC's maps a dash means "take extra care" and a dot "on foot".
A reader's own route keeps its dashed grey climb and fuchsia descent, so
the two never read as one thing. Saving turns the copy into an ordinary
route in the route's colours.

The open tour's line is built after its first walk, never before: a walk
can turn the line round (its heights settle which end is the top), and a
draft built first kept the guessed order while the record held the other,
so the terrain track interleaved the two and the legs fanned across the
map until the tour was opened again (SNOW-1310).
