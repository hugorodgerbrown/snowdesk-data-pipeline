---
name: a-route-s-time-is-summarised-on-read
description: Time line, moving time and stops (by anchor) from timing_summary on read, not in track_render; Route.gpx_element / gpx_creator eyebrow
status: current
last-reviewed: 2026-11-28
---

# A route's time is summarised on read, and its provenance is kept at upload (SNOW-1537)

## Decision

**The Time line and the stops are worked out on read.** The routes feed
(`apps/routes/views.py::_route_feature`) serves `timing_summary` —
`{total_s, moving_s, stops: [{lon, lat, along_m, duration_s}]}` — from the
row's stored points and timing record, through the pure
`track/timing_summary.py::timing_summary`. It is not part of the stored
render (`Route.track_render`): a stop is a pause of `STOP_MIN_S` or more,
classified on read (`docs/decisions/a-stored-point-carries-its-time.md`),
and putting the classified stops in the render would tie the threshold to
`TRACK_RENDER_VERSION` and a rebuild of every route. The summary is a
walk of the stored points, which the feed's row already holds, so it adds
no query.

**Moving time is the total less every pause and every lift ride, counted
once.** Total is the last stored point's `t` less the first's. A pause and
a ride can overlap by a few seconds at a station (the pause's last fix
within 30 m of its anchor, the ride's first fix leaving it): on the Verbier
day the two overlap by 8 s. The spans are merged before they are
subtracted, and the result is clamped at 0. A record from before SNOW-994,
with no `lifts` key, subtracts the pauses alone.

**A stop is placed by its anchor, within its time window, in the
sampler's metres.** Its `along_m` is the pause's stored anchor — its first
fix, `[lon, lat]` — projected onto the stored line, over
`track.slope_samples.cumulative_distances`. Only the stored segments whose
time span overlaps the pause's `[t_from, t_to]` are candidates, so an
out-and-back route that passes the same spot twice puts the stop on the
leg it was made on. It is not placed by interpolating its time between
stored points: they are thinned, and a time interpolated between two
survivors assumes a constant speed that the stop itself breaks (Codex,
PR #1673: a line reaching its midpoint at 1,000 s, stopped there until
2,200 s and finished at 3,200 s, thinned to its two ends, puts the stop at
31.25% by time and at 50% by its anchor). A pause no stored segment
overlaps falls back to its start time through `track/lifts.py::metres_at`.
The render geometry only adds vertices on stored segments (terrain
boundaries, ride stations), so the same metres hold along it, and the
profile, drawn from that geometry, places the pause mark there.

**Provenance is two columns set at upload.** `Route.gpx_element` (`trk` /
`rte`) and `Route.gpx_creator` (the root's `creator`, stripped and cut to
64 characters) are read by `apps/routes/services/gpx.py` and stored by
`upload_route`; a claimed copy carries them. The feed serves
`provenance: {kind, creator}` — `recorded`, `uploaded`, `sac` or `drawn` —
and `static/js/route_rail_core.js::eyebrow` writes the panel's kind line.
Neither can be backfilled, because the file is not kept
(`docs/decisions/gpx-uploads-are-parsed-not-stored.md`): a GPX row from
before SNOW-1537 has a blank element and reads "Recorded", which is what
nearly every upload is.

## Addendum: time is shown only on a trip (SNOW-1568)

A route is a line, and since SNOW-1568 it shows no time: the routes feed
carries no `duration_s`, `estimate_s` or `timing_summary`, and the route
panel draws no Time line, pause marks or stop card for one. The summary
on read still serves a trip, whose panel and page show total and moving
time and its stops. The eyebrow no longer reads "Recorded" or "Planned":
`_provenance` gives `skied` (with its day, for a route saved from a
trip), `sac`, `drawn` or `uploaded`, and `gpx_element` / `gpx_creator`
are kept as provenance only
([why](a-trip-is-a-day-a-route-is-a-line.md)).

## Why not

- **Timing as the stand-in for provenance.** An untimed recording would
  lose its label, and a fully timed `<rte>` (which the parser times like a
  `<trk>`) would gain the wrong one.
- **The summary in `track_render`.** See above: the stop threshold would
  become a stored fact.
- **Stops named after the map.** Not asked for; the stop card says "Stop"
  and how long it lasted.
