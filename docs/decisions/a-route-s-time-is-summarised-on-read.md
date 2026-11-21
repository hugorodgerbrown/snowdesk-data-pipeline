---
name: a-route-s-time-is-summarised-on-read
description: Time line, moving time and stops from timing_summary on read, not in track_render; Route.gpx_element / gpx_creator eyebrow
status: current
last-reviewed: 2026-11-21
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

**A stop is placed by time, in the sampler's metres.** Its `along_m` is
its start time interpolated along the timed stored points by
`track/lifts.py::metres_at` — the rule a lift ride's metres come from,
made public for this second caller — over
`track.slope_samples.cumulative_distances`. The render geometry only adds
vertices on stored segments (terrain boundaries, ride stations), so the
same metres hold along it, and the profile, drawn from that geometry,
places the pause mark there. Its `[lon, lat]` is the pause's stored anchor.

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

## Why not

- **Timing as the stand-in for provenance.** An untimed recording would
  lose its label, and a fully timed `<rte>` (which the parser times like a
  `<trk>`) would gain the wrong one.
- **The summary in `track_render`.** See above: the stop threshold would
  become a stored fact.
- **Stops named after the map.** Not asked for; the stop card says "Stop"
  and how long it lasted.
