---
name: a-trip-is-a-day-a-route-is-a-line
description: Trip vs Route — Route.skied_on_trip, save_recorded_route, attach_recording, recording_target_filter, trip_name, no time on a route
status: current
last-reviewed: 2026-11-28
---

# A trip is a day, a route is a line (SNOW-1568)

Supersedes [a-tour-is-a-closed-trip](a-tour-is-a-closed-trip.md) for what
the reader sees. Its storage rules still hold: a recorded day is a `Trip`
with `closed_at` set, carrying its recording in Route's field names, and
the code keeps calling one a tour (`create_tour`, `write_tour`,
`apps/trips/services/tours.py`).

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
