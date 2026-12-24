---
name: a-trip-is-a-day-a-route-is-a-line
description: Trip vs Route — skied_on_trip, no route time; derived has_happened; trip page; trip_date row; no trips cap; Save to my routes retired
status: current
last-reviewed: 2026-12-24
---

# A trip is a day, a route is a line (SNOW-1568)

Supersedes [a-tour-is-a-closed-trip](a-tour-is-a-closed-trip.md) for what
the reader sees. Its storage rules still hold: a recorded day is a `Trip`
carrying its recording in Route's field names, and the code keeps calling
one a tour (`create_tour`, `write_tour`, `apps/trips/services/tours.py`).
Since SNOW-1569 `closed_at` is gone; see the last section.

## Decision

**There are two kinds of thing.** A route is a line, about where. A trip is
a day, about when. "Plan", "tour", "Planned", "Recorded", "Tracks" and
"Reports" no longer name things to a reader.

- **A timed upload is a trip, named by place and date.** `trip_name`
  (`apps/trips/services/trip_naming.py`) names it after the live resort
  nearest the middle of the track within `NAMING_RADIUS_KM`, else the first
  region it crosses, else "Trip", then the day: "Verbier · Fri 13 Mar".
  Never the file's name.
- **Save to my routes kept a recorded line as a route.** Retired by
  SNOW-1738; see the last section. `save_recorded_route` copied the trip's
  points with their times stripped, no timing, no ends and no GPX
  provenance, through `write_route_copy`, so the routes cap held. It was
  the organiser's, offered whenever `Trip.started_at` was set, with no
  date or state gate, and idempotent through the link.
- **The link is `Route.skied_on_trip`**, a nullable one-to-one with
  `SET_NULL` (`related_name="saved_route"`). It is not `Trip.route`, which
  means "planned from". Each side keeps its own copy of the line, so
  deleting one leaves the other. A shared copy of the route never carries
  the link (`_COPIED_FIELDS` in `apps/routes/services/shares.py`).
- **Add to puts a recording on a trip the reader already has that day.**
  `add_to_candidates` lists the organiser's other trips on the same date
  that pass `recording_target_filter`; `attach_recording` copies the
  recording onto the target, keeping its name and date, moves the saved
  route's link across if the target has none, and deletes the source, in
  one transaction. It is offered on the upload's "Trip saved!" card. Until
  SNOW-1737 a trips-cap card offered it too, for an upload stashed in the
  session; with no cap there is no such card (see the last section).
- **A route shows no time.** The routes feed carries no duration,
  estimate or timing summary, and the route panel shows no Time line or
  stops. A trip's page keeps them; since SNOW-1579 its panel on the map
  does not (see the last section).
- **A trip names its day, and says whether it has happened.** Since
  SNOW-1584 a plan reads "Planned trip · Sat 5 Dec" until it has happened
  (`Trip.has_happened`) and "Trip · Fri 13 Mar" from then on, on its page
  and on the map's panel (`_trip_eyebrow`); until then every trip read
  "Trip · …" ahead or past. Saved › Trips lists Coming up then Earlier, as
  Your trips does.
- **Plan again does not copy the old day's name** (SNOW-1584). A plan
  drawn from a trip that still carries its generated "Verbier · Fri 13
  Mar" takes the place alone, "Verbier" (`plan_again_name`); a name the
  user typed is kept.

## Why

**Because the reader knows a recording by its day.** A file with times
says when it was skied; the file's name ("suuntoapp-DownhillSkiing-…")
says nothing a reader recognises, and the place and day say everything.

**Because a line worth keeping is a route.** A recorded day is the best
line a reader has for that place, and "do it again" wants it among their
routes, without the times of that one day. (SNOW-1731 put every trip's
line in Routes itself, which is why SNOW-1738 retired the copy.)

**Because two words are enough.** "Plan" and "tour" split one thing, a
trip, by whether it had happened, which the date already says; "tour" also
named the SAC layer. One word for the line and one for the day leaves
"SAC ski tours" as the only tour.

**Because Add to targets only an unrecorded trip, for now.** Hugo's
question is open: should Add to replace a recorded line? The recommended
answer, built here, is no, and a recorded target is refused 409.
`recording_target_filter` in `apps/trips/services/trips.py` is the one
place to flip it.

## Consequences

- **Routes that still hold times** (behind a share link, so `make_tours`
  left them) show as untimed routes; their stored times are not deleted.
- **The drawing tool's preview has no estimate**, since it reuses the
  routes feed's Feature.
- **Route eyebrows** read "Route · SAC", "Route · Drawn", "Route ·
  Uploaded" or "Route · Skied Fri 13 Mar" (`eyebrow` in
  `static/js/route_rail_core.js`). `Route.gpx_element` and `gpx_creator`
  stay as provenance and no longer label anything.
- **The trip and its route open each other**: "Skied on Fri 13 Mar" on the
  route panel opens the trip, and "The route" on the trip opens
  `/map/?route=<uuid>`, the organiser's only.

## One object, derived "happened", no Submit (SNOW-1569)

**A plan and a trip are one object.** It counts as a trip whenever it holds
something that shows the day happened, and there is no "done" step.
`Trip.has_happened` is true while the trip holds any of:

- trip notes that are not blank (`notes.strip()`);
- a recording with times (`started_at` set);
- at least one observation filed for it (`FieldObservation.trip`).

Take them all away and it is a plan again. `Trip.objects.happened()` and
`.not_happened()` split on it; `Trip.closed_at`, the set-once timestamp,
and `Trip.is_tour` are gone.

- **One recompute, called inline.** `recompute_has_happened(trip_pk)`
  (`apps/trips/services/happened.py`) derives the flag and writes it only
  when it changes. Every service that changes an input calls it in its own
  transaction: `save_trip_notes`, `replace_trip_line`, `attach_recording`
  (through `_write_recording`), `create_observations` and `delete_observation_instance`, which every
  observation delete goes through (the user's, account erasure and both
  admin deletes). No signal and no `Trip.save()` hook
  ([no-signals-for-side-effects](no-signals-for-side-effects.md)).
- **Save, not Submit.** The Trip notes sheet saves the notes like any
  other field (`save_trip_notes`). Blank notes on an empty plan leave it a
  plan; clearing a trip's notes makes it a plan again unless an observation
  or a recording holds it.
- **Upload GPX follows the file.** A timed file sets `started_at`, and a
  plan that had not happened takes the recording's day and start time; a
  trip that had already happened keeps its day. An untimed file clears
  `started_at`, so a trip held only by its recording is a plan again.
- **The page follows at once.** `observation_delete` answers
  `HX-Trigger: snowdesk:trip-observations-changed` with the trip's uuid,
  and `static/js/trips_panel.js` re-reads Saved › Trips on that,
  `trip-notes-saved` and `trip-line-changed`, as `static/js/map.js`
  redraws the trip's panel.
- **The date does not decide it.** A past plan with nothing added stays a
  plan and still takes notes, observations and a GPX; a future-dated trip
  with notes counts as a trip and still lists under Coming up, since the
  lists split by `date`.

**Why.** `closed_at` was set once and never undone: an empty Submit closed
a plan for good, and deleting the notes or the GPX left it closed, so the
stored kind could disagree with what the trip held. Deriving it from the
inputs keeps the two in step, and stores it only so lists can filter on
it. Migration `trips.0009_trip_has_happened` derived the flag for every
trip from the three inputs, so a trip closed by an empty Submit became a
plan again, as intended; `0010` dropped `closed_at`.

## The trip's page is the one home for a plan and a trip (SNOW-1570)

**Everything about a plan or a trip is on its own page** (`trips:detail`,
`trips/trip.html`), and every list that shows one opens it: Your trips'
cards and rows, and a row's name in Saved › Trips. Under the title the
action row holds the organiser's Add trip notes (Edit trip notes once there
are some), Add observation and Upload GPX, then Share and a "…" with
Rename, Plan again, Save to my routes (a recorded trip; retired by
SNOW-1738) and Delete. A
participant has Add observation and a "…" with Plan again. Nothing is
gated on the day.

- **Every action reuses an endpoint.** Trip notes and Upload GPX post to
  `trips:notes` and `trips:upload` with `?page=1`, which answers the
  in-page notes form and then `HX-Redirect` back to the page, the
  precedent of `trip_delete`'s `?panel=1`. Add observation is
  `/map/?trip=<uuid>&observe=1`: the map opens the trip's panel and starts
  its Add observation. Delete is `trips:delete` without `?panel=1`.
- **Edit in place.** The details card's one `<details>` holds the edit
  form; its Edit link and the menu's Rename (`static/js/trip_page.js`)
  open it. The "Edit this trip" and "Delete this trip" boxes went.
- **A plan reads as a plan, a trip as a trip.** A plan shows its note and
  the details card, and its route line has no times. A trip leads with its
  trip notes and observations, then a recap card: Met at, Conditions that
  day and Planned.
- **A plan keeps an estimate.** `Trip.planned_duration` and
  `planned_moving` are copied from the source's recording when the plan is
  made (`_planned_estimate`, before the times are stripped), shown as
  "~4h30m, 3h00m moving". Not `duration`, because Upload GPX overwrites
  that with the day's own recording (`replace_trip_line` never touches the
  estimate). Migration `trips.0011_trip_planned_estimate` copied each
  plan's `duration` into `planned_duration`; the moving time of an old plan
  cannot be recovered, as its points are stored time-free.
- **Plan again from a plan.** `trip_new`, `trip_create` and `create_trip`
  accept any trip the reader is on, plan or trip.
- **The share page does not change.** It includes the same header, details
  card and map partials; every new behaviour is switched on by context only
  `trip_detail` sets (`can_edit`, `plan_line`, `trip_estimate`).
- **View on the map** leads every Saved › Trips row's "…" menu, since the
  row's name now opens the page; it is the old name's arrival through
  `window.pwaTripOpener`.

## Viewing a trip moves the map to its day (SNOW-1579)

**"View on the map" shows a trip on its own day.** A trip is a day, so the
map's date row moves to it, and the danger, weather and other dated
layers under its line are that day's, as if the reader had picked it.

- **The day rides on the Feature.** `_trip_route_collection`
  (`apps/trips/views.py`) adds `trip_date` to every trip's route Feature,
  plan or trip, on the uuid and the share-token endpoints alike.
  `showTripRoute` (`static/js/map.js`) commits it through
  `snowdesk:scrub-to` with `silent`, so it is never written to `?d=`.
- **A day with no data still moves the date row.** A trip older than the
  map's data, or planned beyond the forecast, lands on its day in the date
  row's usual no-data state: the scrubber is hidden
  (`map_scrubber_reveal.js`) and the layers carry no ratings (Hugo,
  2026-11-28).
- **Drawn like a selected route, without times.** `_tour_properties` no
  longer sends `duration_s` or `timing_summary`, so the panel has no Time
  line and no stop marks; the trip's page keeps its times (SNOW-1571).
  When the viewer saved a route from the trip, the Feature carries
  `saved_route_uuid`, for that owner alone, and the map selected the route
  in the routes overlay instead of drawing the trip's line. SNOW-1731
  dropped that: the trip's own line is always the one selected
  ([every-line-is-on-the-map.md](every-line-is-on-the-map.md)).
- **One sheet.** A `?trip=` arrival opens the trip's panel as Saved ›
  Trips does; the SNOW-828 arrival banner is gone.
- **Leaving puts the day back.** The first trip opened records the day
  before it, and whether `?d=` named it. Closing the panel, or another
  route or object taking its place, removes the trip's drawn line
  (SNOW-1731: its line at rest returns) and restores that day: a chosen day is
  committed as any pick is, and a bare address bar gets today with `?d=`
  taken off (`clear`, `clearUrlDateParam` in `static/js/map_shared.js`,
  which keeps `?mode=` and `?view=`). The panel's Add observation round
  trip is not leaving (`close({returning: true})` in
  `static/js/route_rail.js`). A day picked while the panel is open keeps
  it open. SNOW-1742: a recording's sheet (the Feature's `recorded`) is the
  exception: a day picked while it is open stays when it closes
  ([recorded-days-show-on-their-own-day.md](recorded-days-show-on-their-own-day.md)).
- **Only this path moves the day.** A route tapped on the map or opened
  from Saved › Routes leaves the date row alone, and since SNOW-1731 so
  does a trip's line tapped on the map or its row in Saved › Routes.

**Why.** Opening "Fri 13 Mar" over today's danger put a March line on a
November map, with the wrong day in the date row. The trip's day is the
one thing the reader opened it for.

## Trips have no cap (SNOW-1737)

**A user may organise any number of trips.** `TRIPS_MAX_PER_USER` (25),
`TripLimitReached` and both of its checks are gone, so planning a trip,
Plan again, a timed upload, Save on a track carried over from the GPX
Explorer, a Suunto import and the MCP assistant's `create_trip` always
make one. The at-cap path went with it: `attach_pending_recording`,
`claim_pending_upload_with`, `trips:attach_recording`'s `pending=1`,
`_trip_limit.html` and the map's trip-limit card and strings, and
`make_tours`' `over_cap_owners` tally. The routes cap
(`ROUTES_MAX_PER_USER`) is unchanged.

**Why.** Hugo, 23 Dec 2026: "remove any cap on trips — that just adds
complexity". A trip is a day someone skied or plans to ski, so a cap
rationed the record of their own days, and the cap's card, its stashed
upload and its Add to variant were a second path through every place a
trip is made. The per-user write rate limits (trip writes 20 a minute,
uploads 10 a minute, Suunto 50 per post) still bound a scripted client,
as do the upload and file size limits.

**Consequences.** Saved › Trips, Your trips and `/trips/lines.geojson`
stay unpaginated: the count per user is small, a handful of trips a
season. If that stops being true, pagination is the change to make, not
a cap.

## Save to my routes is retired (SNOW-1738)

**Retired 23 Dec 2026.** Save to my routes is gone from the upload's "Trip
saved!" card, the trip page's "…" menu and the Saved › Trips row's "…"
menu, with "Route saved", its endpoint (`trips:save_recorded_route`) and
`save_recorded_route`. The older SNOW-824 Save route on a trip
(`trips:save_route`, `trips:save_route_shared`, `save_trip_route`), which
had no rendered control since SNOW-848, went too, and with them
`apps/trips/services/routes.py`. The removed URLs answer 404.

**Why.** Hugo, 23 Dec 2026: every line is already in Routes, so Save to my
routes only made a duplicate. Since SNOW-1731 Saved › Routes lists every
line the reader has, a recorded trip's under Recorded, and the map draws
it ([every-line-is-on-the-map.md](every-line-is-on-the-map.md)); a copy
put the same line in the list twice and spent a slot of the routes cap.

**What stays.** `Route.skied_on_trip` stays, with no migration: the copies
made before keep the "Route · Skied …" eyebrow and the "Skied on" / "The
route" links between them and their trip, `attach_recording` still moves
the link onto the trip a recording joins, `replace_trip_line` still clears
it and deleting the trip still nulls it. Those copies list under Other in
Saved › Routes, as any route not drawn from a plan does. Save to my routes
on an SAC ski tour, saving a shared route link or a shared track, and Plan
again are other paths and are unchanged.

The rest of this record holds.
