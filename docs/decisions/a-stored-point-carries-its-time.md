---
name: a-stored-point-carries-its-time
description: Per-point time t on Route.points, Route.timing pauses and signal gaps at upload, stops classified on read, strip_time at render
status: current
last-reviewed: 2026-12-23
---

# A stored point carries its time (SNOW-751)

## Decision

**A timed upload's points carry their own time.** A `Route.points` entry
becomes `[lon, lat, ele, t]`, where `t` is whole seconds since
`started_at`, so `t[0] == 0` and `t[-1] == finished_at − started_at`. The
parser (`apps/routes/services/gpx.py`) attaches `t` only when every point
of the chosen line has a parseable `<time>` and the series never runs
backwards; otherwise the whole file is untimed: three ordinates, and
`started_at`, `finished_at` and `timing` null. A file is untimed because
its times are absent, incomplete or backwards, never because it is a
`<rte>` rather than a `<trk>`.

**Pauses and signal gaps are recorded at upload, in `Route.timing`.**
`track/timing.py::detect_pauses` reads the full-resolution series, before
it is thinned, and writes:

```json
{"v": 1, "grain": {"radius_m": 30, "pause_s": 120, "join_s": 120, "gap_s": 60},
 "paused_s": 13125, "pauses": [[t_from, t_to, lon, lat], …], "gaps": [[t_from, t_to], …]}
```

- A **pause** is a maximal run of fixes within 30 m of the run's first fix
  for at least 120 s. Pauses with under 120 s between one's end and the
  next's start join into one. Without the join, the first-fix anchor split
  the Verbier lunch into 8.7 and 9.9 minutes, and the valley finish into
  six pieces.
- A **signal gap** is two consecutive fixes more than 60 s apart.
- Offsets share `t`'s base, so they line up with the stored points.

**A stop is classified when the record is read, not stored.** A stop is a
pause of at least `STOP_MIN_S = 600`, through `stops(timing, min_s=…)`
(Hugo, 2026-11-20: two minutes is catching breath or changing a layer;
twenty minutes at a col is a stop). Only the 30 m / 2 min grain is fixed
at upload, so the threshold can change for every timed route, or become a
per-user setting, with no migration and no re-upload.

**Time is invisible to what predates it.** `render_of` and
`stamped_fields` in `apps/routes/services/track_render.py` hand
`strip_time(points)` to `build_track_render`, so `t` never reaches the
render's geometry or its fingerprint. Region resolution, slope sampling
and the trip snapshot read time-free points too, and the trip-to-route
matches compare through `same_geometry`. The routes feed and the map
download stay three-ordinate. A claimed share copies `points` and
`timing` verbatim (Hugo, 2026-11-20).

## The three questions

1. **What a simplified point's time means.** Its own recorded time,
   nothing more. Douglas–Peucker keeps whole entries, so a survivor keeps
   its own `t`: each vertex goes to GEOS with its index as Z, so a kept
   vertex maps back to the very entry it was, even among identical fixes. Stored points are up to 1,013 s apart on the Verbier day
   against a 1 s median in the file, so pace and stops are never read off
   neighbouring stored points; they come from the full file, at upload.
2. **The cost.** On the Verbier day (7,217 fixes, 1,724 stored) the
   `points` JSON grows from 47,646 B to 57,288 B: +9,642 B, +20 %, about
   5.6 B a point, and about +11 KB at the 2,000-point cap. The timing
   record adds about 2 KB. Untimed routes cost nothing, and the map
   download does not grow.
3. **What counts as moving.** A stop is a pause of 10 minutes or more. On
   the Verbier day (7h42 elapsed) the pauses total 3h39; 9 are stops,
   totalling 3h02 (14, 19, 11, 27, 19, 18, 18, 11 and 46 minutes; the 27
   is lunch at 2,963 m, the 46 the valley finish). At 5 minutes there would
   be 11 (3h13), at 15 minutes 6 (2h26). Moving time is elapsed minus lifts
   minus every pause (`paused_s`), as a watch reports it, and is composed
   by the lifts and stops work, which owns the screens. Nothing here
   stores it.

## What is recomputable without the file

The file is not kept ([gpx-uploads-are-parsed-not-stored.md](gpx-uploads-are-parsed-not-stored.md)).

- **From the timed points:** elapsed time between any two points, a trim,
  per-leg elapsed time, and a lift's speed. A lift runs straight, so
  Douglas–Peucker keeps its two ends with their exact times (Hugo,
  2026-11-20: lifts need nothing else).
- **From `timing`:** stops at any threshold of 2 minutes or more, and every
  signal gap.
- **Not recomputable:** pauses at a finer grain than 30 m / 2 min, and
  pace. `v` and `grain` name the grain a row was recorded at; a row at an
  older grain stays as it is, because there is no backfill.

## The invariant for later edits: `t = 0` is `started_at`

Recorded here as groundwork for trimming (SNOW-1536), not built by
SNOW-751. When a route is trimmed, the offsets in `points` and in
`timing` are re-based so the kept first point has `t == 0`, and
`started_at` becomes that point's time. Every reader then gets wall-clock
time as `started_at + t` without knowing the edit history. Interpolating
`t` at a cut, and the code that re-bases, land with SNOW-1536, their first
caller.

## Consequences

- Routes uploaded before SNOW-751 stay as they are: since SNOW-750 they
  hold their start, finish and elapsed time but no time along the line,
  and older ones hold no time at all. There is no re-upload path other
  than uploading the file again as a new route (Hugo, 2026-11-20).
- A file timed with one hole, or with one stamp out of order, is now
  untimed where SNOW-750 kept its two ends. Half a series cannot give
  every stored point its time.
- The GPX export (`gpx_export.build_gpx`) writes `<time>` on every point of
  a timed route as `started_at + t`, so the export uploads again as a
  timed route. An untimed route's export is unchanged byte for byte.
- Drawn routes, SAC routes and trip-saved routes are untimed. A trip keeps
  its `duration` (SNOW-995) and gains no per-point time.

## Addendum: a route saved from a trip is untimed (SNOW-1568)

Save to my routes copied a recorded trip's line with `strip_time`, so the
route has no per-point `t`, no `timing` and no `started_at` /
`finished_at`; the trip keeps them. SNOW-1738 retired the action; the
copies it made stay untimed. Routes that were uploaded with times
and still hold them (behind a share link) keep their stored times, but no
surface shows them, since a route never shows time
([why](a-trip-is-a-day-a-route-is-a-line.md)).
