---
name: a-lift-ride-is-found-by-speed-and-named-by-the-map
description: detect_lifts, rides up and down, station anchors, ride_ranges_m, copied_timing, resolve_lift_kinds — found by speed, map-named
status: current
last-reviewed: 2026-12-24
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

**Rides down** (SNOW-1559, "downloading"). A ride may fall as well as
climb: the same 40 m and 0.1 m/s floors apply to the height either way. A
stretch that falls must also hold its speed: read over 10 s windows, its
ground speed's coefficient of variation is at most 0.15 (windows across a
gap, or slower than 1 m/s, are left out). On the days measured a cabin
read 0.03–0.06 and a skier 0.31–0.40, so a straight schuss at lift speed
is not taken for a lift. Two falling candidates are joined across a
standstill of up to 180 s whose two ends are within 30 m of each other,
when the joined run is still straight, and its speed is then read over
the time it moved: a cabin stopped mid-line, often out of signal. Climbs
and falls are found in separate passes, so a lift up and a straight run
down off it never merge into one candidate. A bridged gap stays up-only, since a gap has no speeds to
test for steadiness.

**Rides across a signal gap** (24 Dec 2026, the Mont Gelée cable car). A
cabin often hides the whole ride in one gap, and two things in a real
recording hid the ride from the speed band:

- The first fix after the gap can carry the right height but a stale
  position: 2,983 m up, yet only 220 m from the bottom station, with the
  next fix 600 m on 8 s later. A fix just after a gap that the next fix
  leaves faster than 40 m/s is dropped before detection, so the gap ends
  on the first fix that is where it says.
- The queue at the bottom station, which can be five minutes or more, can
  fall inside the gap and pull its ground speed under 2 m/s. A gap up is
  also a ride when it climbs at least 0.3 m/s over its whole time (1,080 m
  an hour, more than anyone holds on skins), covers at least half a
  metre of ground per metre it climbs (a gap that climbs while going
  nowhere is a frozen position, six of them on the Bruson day), and moves
  no faster than the band's top. Such a gap is kept through the station
  trim even when the queue pulls it under 1 m/s.

A ride the detector misses is worse than a figure: Edit recording then
reads its heights off the ground under the cable, which can fall before it
climbs, and lists one ride as a descent and a climb. Since SNOW-1741 the
owner can fix that by hand: Lift marks the stretch as a ride, and Run
turns a detected ride back into climbs and descents. Both are marks on the
original (`lifts_added`, `lifts_removed`), applied to a copy of its timing
as timed ride entries with station anchors, or as `lift_ranges` on an
untimed line; the detector's own rides are never rewritten, so a later
re-detection stays underneath. An added ride is named by the same lookup
on save, and its kind is written back into the mark
([why](a-recording-is-edited-as-marks-on-the-original.md)).

**Days saved before the gap rules** (SNOW-1740). Rides are found at
upload, and the file is not kept, so a day saved before the two rules
above keeps its cable car as runs. `find_missed_lifts --commit` runs
`detect_lifts` again on each recording's stored points (the original's,
for an edited one), one stretch at a time (`missed_rides` in
`track/lifts.py`). The stored line is thinned, and a wide spacing looks
like a gap to the detector, so a ride is added only when it climbs, a gap
the upload recorded (`timing["gaps"]`, from the full series) lies inside
it, the climb across those gaps is at least half the ride's, and it
overlaps no stored ride (one the owner removed included) and no marked
lift. It is APPENDED to the original's `timing["lifts"]`, unnamed, with
`lifts_checked` False; no ride is ever removed, moved or renamed. This is
the one change to an original's rides after upload
([why](a-recording-is-edited-as-marks-on-the-original.md)). Naming then
looks up only rides with no kind (`named_timing`), so a name stored before
is never lost to a failed fetch or a different answer.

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
`track/terrain_heights.py`). Since SNOW-1559 its drop is left out of the
descent in the same places, so a ride down is not counted as skiing.

The kind of lift — cable car, gondola, chairlift, drag lift — is looked up
after upload by the `resolve_lift_kinds` task
(`apps/routes/services/lift_kinds.py`), from the z14 vector tiles the map
already draws: swisstopo's base map for a ride in Switzerland, then
OpenFreeMap. A ride is named when both its stations lie within 50 m of the
ends of one aerialway line. A ride no line matches stays unnamed and reads
"Lift" alone.

## Why

- **Steadiness, not direction, tells a ride down from a run.** Mirroring
  the climb rules flagged straight, fast ski runs as lifts. A skier's speed
  swings with every turn and change of pitch; a cabin's does not.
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
- A copy of a recorded day has no clock to place a ride by: a plan made
  from it (Plan a trip, Plan again) and a shared track saved to someone's
  map. Since SNOW-1736 the copy's `timing` holds the rides already placed,
  `{"lift_ranges": [{from_m, to_m, kind, duration_s: null}]}` in metres
  along its own points (`copied_timing` in
  `apps/routes/services/track_render.py`), and `lift_ranges_of` answers
  those for untimed points, so its render, `Route.climb` / `Trip.climb`
  and its terrain figures leave the rides out as the recording's do. Edit
  route on a copy cuts them by distance (`cut_metre_ranges` in
  `track/trim.py`). Metres are safe here because a copy's points are never
  thinned or re-sampled again, only cut. Copies made before SNOW-1736
  carry none and are not repaired.
- Edit route's Removing and Keeping figures leave every ride out too, so
  their sum is the climb the route's sheet shows (SNOW-1736). Both take a
  ride out by its metres: `climb_totals` counts a pair that straddles a
  station by its share off the ride, read linearly along the pair, as Edit
  route sums the render geometry with the stations as vertices
  (`with_ride_stations`). Before, a straddling pair counted whole, and on
  25 m terrain samples a steep ride leaked up to a segment's climb at each
  end into the sheet's figure. `TRACK_RENDER_VERSION` is 3 for it, and
  `rebuild_track_renders --commit` restores every stored figure.
- Routes uploaded before SNOW-1546 keep three-item rides and their
  time-placed ends; nothing re-examines them. Their renders are unchanged.
- Rides are found at upload only, so routes saved before SNOW-1559 keep
  their rides up alone, and their descent still counts any ride down.
  `find_missed_lifts` adds only rides up a recorded signal gap; it finds
  no ride down.
- A day `find_missed_lifts` adds a ride to has its climb and drop summed
  again over the stored line, as an edit sums them, rather than the
  upload's full-resolution figure.
- Leaving a ride's drop out of the descent also removes the small drops
  inside rides up, so day descent totals fall slightly.
- The upload's `ascent_m` is read off the full-resolution series by the
  rides' times, so the anchors do not change it.
