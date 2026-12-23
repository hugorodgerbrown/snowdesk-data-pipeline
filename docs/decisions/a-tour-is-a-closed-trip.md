---
name: a-tour-is-a-closed-trip
description: Tour vs plan — a Trip with closed_at set, by a timed GPX or trip notes, on any day; never a Route; create_tour, replace_trip_line
status: historical
last-reviewed: 2026-12-23
---

# A tour is a closed trip

> **Superseded on 2026-11-28** by
> [a-trip-is-a-day-a-route-is-a-line](a-trip-is-a-day-a-route-is-a-line.md)
> (SNOW-1568). The storage below still holds, except `closed_at`, which
> SNOW-1569 replaced with a derived `Trip.has_happened`: a recorded day is
> a `Trip` carrying its recording in Route's field names. What
> changed is what the reader sees: "plan" and "tour" no longer name things,
> Saved › Trips lists Coming up then Earlier, a timed upload is named by
> place and date, and its line can be kept as a route through
> `Route.skied_on_trip`, so "There is no link to a Route" below no longer
> holds.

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
  trips cap and never the routes cap. (SNOW-1737 removed the trips cap,
  so a timed upload now counts against no cap.)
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
  does. (SNOW-1737 removed the trips cap; a Save whose write fails still
  keeps it.) Its Save reads "Save tour", and a saved one lands the reader on
  Trips.

## Closed by trip notes (SNOW-1563)

> **Superseded on 2026-11-28** (SNOW-1569) by
> [a-trip-is-a-day-a-route-is-a-line](a-trip-is-a-day-a-route-is-a-line.md#one-object-derived-happened-no-submit-snow-1569).
> Nothing closes a trip: `closed_at` and Submit are gone, the sheet saves
> with Save, and `Trip.has_happened` is derived from notes, observations
> and a recording with times.

A plan becomes a tour a second way: **its organiser submits trip notes.**
From the plan's day onward (judged in Europe/Zurich, as a tour's day is;
the gate is gone since 26 November 2026, below), the plan's route panel
and its Trips row offer Add trip notes, which opens
the Trip notes sheet (`trips:notes`). Submit saves `Trip.notes` and sets
`closed_at` to the moment of the submit, even with nothing written
(`submit_trip_notes`). A tour's Edit trip notes is the same sheet and
leaves `closed_at` as it was.

- **Notes are not the description.** `Trip.description` is the organiser's
  note to the group before the day; `Trip.notes` is how it went.
- **Upload GPX never closes** (superseded on 26 November 2026, below: a
  timed file closes a plan). `trips:upload` rewrites the trip's line from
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

## No date gate (Hugo, 2026-11-26)

> **Superseded on 2026-11-28** (SNOW-1569) where it says Submit or a timed
> GPX closes a plan: see
> [a-trip-is-a-day-a-route-is-a-line](a-trip-is-a-day-a-route-is-a-line.md#one-object-derived-happened-no-submit-snow-1569).
> The absence of a date gate still holds.

Hugo, verbatim: "burying functionality within complex state machines is an
anti-pattern… You're filling things in in advance, or backfilling old data
because you forgot. Trust the user, and stop trying to be clever."

- **Every trip action is offered on any day.** Trip notes and Upload GPX
  are the organiser's on any trip of theirs, plan or tour, past or future;
  `notes_open`, `TripNotesTooEarly` and the 403 for a future plan are
  gone, and `organised_trip` is the one lookup. Submitting notes on a
  future plan makes it a tour; that is the user's call.
- **A timed GPX makes a trip a tour, and a plan never carries times.**
  Hugo: "a plan that has times in the GPX is de facto a tour… A GPX can't
  have dates into the future, so it must have happened in the past." Upload
  GPX with times into a plan closes it, stamped as a tour made from an
  upload is (`write_tour`): `closed_at` is the recording's finish, and the
  day and meeting time are its start in Europe/Zurich. It is the same trip,
  before and after: a plan may start from an SAC route and end with the
  GPX of the day. An untimed file only replaces the line, and a plan stays
  a plan. Every path that makes a plan strips times (`_snapshot_of`, from a
  route, timed or not, and from a tour).
- **Add observation is on the trip itself, for anyone on it.** The trip's
  panel has Add observation beside the organiser's trip notes CTA, and the
  Trips row leads with it; a participant may file an observation for the
  trip (`create_observations` checks `Trip.objects.for_user`), but not
  write its notes. The flow comes back to the trip's panel, read afresh.
