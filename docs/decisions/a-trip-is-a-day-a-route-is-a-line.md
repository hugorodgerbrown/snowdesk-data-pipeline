---
name: a-trip-is-a-day-a-route-is-a-line
description: Trip vs Route — skied_on_trip, attach_recording, trip_name, no time on a route; derived Trip.has_happened, recompute_has_happened, no Submit; the trip page as one home, planned_duration estimate
status: current
last-reviewed: 2026-11-28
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
- **Save to my routes keeps a recorded line as a route.**
  `save_recorded_route` (`apps/trips/services/routes.py`) copies the trip's
  points with their times stripped, no timing, no ends and no GPX
  provenance, through `write_route_copy`, so the routes cap holds. It is
  the organiser's, offered whenever `Trip.started_at` is set, with no date
  or state gate, and idempotent through the link.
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
  one transaction. At the trips cap the upload is stashed only when there
  is a candidate, and `attach_pending_recording` writes the stash onto the
  target instead, so the count never grows.
- **A route shows no time.** The routes feed carries no duration,
  estimate or timing summary, and the route panel shows no Time line or
  stops. A trip's panel and page keep them.
- **A trip reads "Trip · Fri 13 Mar" whether it is ahead or past**, and
  Saved › Trips lists Coming up then Earlier, as Your trips does.

## Why

**Because the reader knows a recording by its day.** A file with times
says when it was skied; the file's name ("suuntoapp-DownhillSkiing-…")
says nothing a reader recognises, and the place and day say everything.

**Because a line worth keeping is a route.** A recorded day is the best
line a reader has for that place, and "do it again" wants it among their
routes, without the times of that one day.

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
  and `attach_pending_recording` (through `_write_recording`),
  `create_observations` and `delete_observation_instance`, which every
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
Rename, Plan again, Save to my routes (a recorded trip) and Delete. A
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
