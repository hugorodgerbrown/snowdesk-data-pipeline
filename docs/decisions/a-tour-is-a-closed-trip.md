---
name: a-tour-is-a-closed-trip
description: Tour vs plan — a Trip with closed_at set, from a timed GPX or closed by trip notes; never a Route; create_tour, submit_trip_notes
status: current
last-reviewed: 2026-11-25
---

# A tour is a closed trip

## Decision

**A tour is a `Trip` with `closed_at` set: a day that was skied.** A plan
is a `Trip` with `closed_at` null: a route on a day still to come, or one
that passed without anyone saying it was skied. `Trip.objects.tours()` and
`.plans()` split them, and Saved › Trips lists them as two sections, Plans
then Tours (SNOW-1562).

Four rules follow, each held in code:

- **An uploaded GPX with times is a tour, never a Route.** `route_create`
  parses the file first; a recording with a start time goes to
  `apps.trips.services.trips.create_tour`, an untimed file to
  `save_parsed_route` as before. So a timed upload counts against the
  trips cap and never the routes cap.
- **The recording is copied onto the trip, in Route's own field names**
  (`timing`, `started_at`, `finished_at`, `gpx_element`, `gpx_creator`,
  `source_point_count`, `original`), with its timed `points`. There is no
  link to a Route: `Trip.route` stays provenance only, and a tour has none.
- **The route services run over either.** `Recording`
  (`apps/routes/services/track_render.py`) is the shape a Route and a tour
  share, and the GPX export, the start/end edit, Restore original and the
  lift naming take it. `apps.routes` may not import `apps.trips`, so a
  tour's entry points (`edit_tour`, `restore_tour`,
  `resolve_trip_lift_kinds`) live in `apps/trips/services/tours.py`.
- **`closed_at` is the recording's `finished_at`.** The tour's `date` and
  `start_time` are its start in Swiss wall-clock (`Europe/Zurich`), as a
  plan's are what its organiser typed.

## Why

**Because a recording is a day, not a line.** A Route is something you
might ski: it has no day, and a plan gives it one. A file with times in it
says when it was skied, which is what a trip is; listing it under Routes
put the one thing a reader knows best about it — the day — nowhere.

**Because a copy, not a link (Hugo, 25 November 2026).** The scope first
proposed a `Trip.recording` foreign key to a hidden Route, so one row held
the line and the trip pointed at it. Hugo chose the duplicate copy instead:
the tour carries the recording itself, in the same fields. That keeps one
rule for every trip — the snapshot is copied and never re-read
([a-trip-is-one-object-with-a-roster](a-trip-is-one-object-with-a-roster.md))
— and keeps Routes free of rows a reader cannot see. A hidden Route would
need a `lines()` filter on every Routes surface and the routes cap, and
deleting a tour would have to reach across to delete it.

**Because the same field names make the route code reusable as it is.**
Naming the tour's fields as Route's means `build_gpx`, `edit_recording`
and `name_lifts` read a tour without a branch for it; the `Recording`
protocol is the whole of the generalisation.

**Because `closed_at` is a moment, not a flag.** It answers "is this a
tour" and "when did it end" in one column.

## Consequences

- **A plan made from a tour is time-free.** `create_trip(tour_uuid=…)` takes
  the tour as its source, and `_snapshot_of` strips each point's `t`, so the
  plan carries the line and none of the day it was recorded.
- **A tour's write endpoints are its organiser's alone.** Everyone on a tour
  may read its terrain and its GPX (`trips:terrain`, `trips:gpx`); only the
  organiser may edit or restore it (`trips:edit_route`,
  `trips:restore_route`), and a participant is refused 403. The route
  panel is driven by the `urls` the tour's Feature carries, so it offers
  nothing the viewer may not do.
- **Routes uploaded with times before SNOW-1562 are moved by
  `make_tours`**, which copies each into a tour through the same
  `write_tour` and deletes the route. A route behind a live share, the
  example among them, stays a route so its link keeps working.
- **The GPX Explorer's pending upload follows the same rule.** A
  carried-over track with times is saved as a tour by
  `claim_pending_upload`, which is handed `create_tour` by
  `route_upload_claim` (`apps.routes.services` does not import `apps.trips`); the
  session entry is taken inside the tour's transaction, after the trips
  cap's locked re-check, so a Save refused at the cap keeps it, as a route's
  does. Its Save reads "Save tour", and a saved one lands the reader on
  Trips.

## Closed by trip notes (SNOW-1563)

A plan becomes a tour a second way: **its organiser submits trip notes.**
From the plan's day onward (judged in Europe/Zurich, as a tour's day is),
the plan's route panel and its Trips row offer Add trip notes, which opens
the Trip notes sheet (`trips:notes`). Submit saves `Trip.notes` and sets
`closed_at` to the moment of the submit, even with nothing written
(`submit_trip_notes`). A tour's Edit trip notes is the same sheet and
leaves `closed_at` as it was.

- **Notes are not the description.** `Trip.description` is the organiser's
  note to the group before the day; `Trip.notes` is how it went.
- **Upload GPX never closes.** `trips:upload` rewrites the trip's line from
  a file (`replace_trip_line`): a timed file keeps its times and recording
  fields, an untimed one clears them, and either way `original` is reset
  and the slope walk queued again. Closing stays the act of Submit, so a
  file chosen to check the line does not end the plan by accident.
- **Observations are linked, not owned.** `FieldObservation.trip` is a
  nullable `SET_NULL` key, set only when the report was filed from the
  sheet's + Add observation, and only for a reporter on the trip
  (`create_observations`). Deleting the trip leaves each an ordinary
  observation on the map.
- **Cancel keeps the plan open** and discards only unsaved notes, because
  observations and an uploaded file are written when they are added. The
  draft is kept in `sessionStorage` by the trip's uuid while the sheet is
  away for an observation.
