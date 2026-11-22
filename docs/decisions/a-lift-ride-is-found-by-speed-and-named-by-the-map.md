---
name: a-lift-ride-is-found-by-speed-and-named-by-the-map
description: detect_lifts, Route.timing lifts, station anchors, ride_ranges_m, resolve_lift_kinds — rides found by speed, kept by time, named by the map
status: current
last-reviewed: 2026-11-22
---

# A lift ride is found by speed and shape, kept by time, and named by the map

## Decision

A recorded route's lift rides (SNOW-994) are found once, at upload, by
`detect_lifts` in `track/lifts.py`, from the track's timestamps alone: a
stretch that moves at 2.5–7 m/s in a near-straight line (straightness
0.97 or more) while climbing steadily (0.1 m/s or more, 40 m at least) is a
ride. A gap of up to 60 s inside such a stretch is bridged when the
positions either side fit the same shape, rides less than 30 s apart are
merged, and each end is trimmed back to where the speed rises above 1 m/s,
so the station wait is not counted as riding.

The rides are stored on `Route.timing` as
`lifts: [[t_from, t_to, kind, lon_from, lat_from, lon_to, lat_to]]`:
seconds from the route's start, the kind, and the two **station anchors**,
the positions of the first and last fix on the lift (SNOW-1546).
`lifts_checked` says whether the kinds have been looked up. The anchors
come after `kind`, so a reader of the first three items is unchanged, and a
ride stored before SNOW-1546 is `[t_from, t_to, kind]` alone; the timing
record's `v` stays 1. The rides are keyed by **time**, not by point index or
by distance, because time is the one axis every later edit keeps: a trim
rebases it (`rebase_timing` clips the rides), and the points, the slope
record and the render are all rebuilt from it. Every reader maps the rides
to along-track metres (`ride_ranges_m`) and from there to the wire's sample
and coordinate indices (`wire_lifts` in `track/lift_wire.py`), the same two
index spaces a leg is sent in.

`ride_ranges_m` places each end of a ride **by its anchor**: projected onto
the stored segments whose time span holds that end's time, nearest foot
winning (`anchored_metres` in `track/lifts.py`, the projection a stop uses
too, SNOW-1537). An end with no anchor — a three-item ride, or an end a trim
cut, which `rebase_timing` sets to None because it is no longer at a
station — is placed by its time (`metres_at`), as before. The lift-kind
lookup reads its stations from the anchors in the same way, falling back to
`position_at` on the stored track, and `named_timing` replaces only the
kind, so the anchors survive into `Route.timing`, the route's `original`
and the render.

A ride's climb is left out of the route's ascent: in the recorded totals
(`_total_ascent_descent_m` in `apps/routes/services/gpx.py`) and in the
terrain figures (`climb_totals(points, excluded_m)` in
`track/terrain_heights.py`). Descent is never excluded.

The kind of lift — cable car, gondola, chairlift, drag lift — is looked up
after upload by the `resolve_lift_kinds` task
(`apps/routes/services/lift_kinds.py`), from the z14 vector tiles the map
already draws: swisstopo's base map for a ride in Switzerland, then
OpenFreeMap. A ride is named when both its stations lie within 50 m of the
ends of one aerialway line. A ride no line matches stays unnamed and reads
"Lift" alone.

## Why

- **Speed and shape, not a lift database.** The track already says it rode
  a lift: nothing else moves a skier uphill at walking-to-cycling speed in a
  straight line. A lookup against a lift layer would miss lifts the layer
  lacks and would need the network at upload.
- **Time, not index.** Indices and distances both change when a route is
  trimmed or its terrain re-sampled; time from the start does not, apart
  from the rebase a trim already applies to the rest of `timing`.
- **Anchors as well as times.** The stored points are thinned, and a
  thinned line can keep one point at the start of a station wait and the
  next up the cable. Interpolating a ride's start time between them assumes
  a constant speed the wait breaks, so the ride's band started mid-wait,
  short of the station, and part of the cable's climb was counted as the
  skier's. Only the upload sees the full series, so it stores where the
  stations were; the time still says when, and is what a trim clips.
- **The map names it, after the fact.** The tiles are the ones the map
  draws, so the kind the card names is the line the reader can see. The
  lookup calls out, so it runs on the task worker under `calls_outside`,
  and an unreachable source leaves the ride unnamed rather than failing the
  upload.

## Consequences

- A ride whose first fix after a signal gap lands far from the top station
  stays unnamed: the 50 m rule is strict on purpose, since a wrong kind is
  worse than none.
- `TRACK_RENDER_VERSION` is 2: the render carries `lift_ranges`.
- A trip's terrain climb still counts lift climb; trips read their own
  terrain and have no timing.
- Routes uploaded before SNOW-1546 keep three-item rides and their
  time-placed ends; nothing re-examines them. Their renders are unchanged.
- The upload's `ascent_m` is read off the full-resolution series by the
  rides' times, so the anchors do not change it.
