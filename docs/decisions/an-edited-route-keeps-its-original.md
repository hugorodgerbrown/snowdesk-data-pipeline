---
name: an-edited-route-keeps-its-original
description: Edit route cuts a route in place; Route.original keeps the route as uploaded and the kept window, read back by Undo and Restore
status: current
last-reviewed: 2026-12-24
---

# An edited route keeps its original (SNOW-1536)

**Decision.** Edit route removes a route's start or its end in place: the
same `Route` row, the same uuid, its trips and shares untouched. Before the
first edit, `apps.routes.services.edits.snapshot` copies what the route was
into `Route.original` — its points, figures, ends, timing, bounds, crossed regions
and slope record — with `"v": 1` and a `"kept"` window of
`[from_m, to_m]` in metres along the original's stored points. Every later
edit is a cut of that original, never of the route as it now is
(`track.trim.cut_line`). A window that covers the whole original is a
restore; so is Restore original in the route panel's "…" menu
(`restore_route`, which is `edit_route` with the whole window). A restore
rewrites the live fields from the original and sets `kept` to the whole
line.

**Several windows (SNOW-1732).** `original` is now version 2: `kept` is an
ordered list of windows, so a kept line can have gaps; a version 1 pair is
still read ([why](a-kept-line-can-have-gaps.md)).

**Marks (SNOW-1741).** `original` is now version 3: beside `kept` it holds
`marks`, the lifts an owner added or removed and the runs they combined
on a recording, in metres along the original. They apply to a copy of the
original's timing before each cut, so the stored timing stays as uploaded.
A save of the whole line with marks is not a restore; Restore original
clears them, and Undo posts `previous_marks` with `previous_kept`. A
version 2 original reads as no marks
([why](a-recording-is-edited-as-marks-on-the-original.md)). On a recording,
Edit recording replaces Edit route; a drawn, SAC or planned line keeps it.

**`original` is written once and never cleared** (Hugo: "chuck the
original into that field… keep it there forever"). A restored route is
still `edited`, so Restore original stays in the menu; a second Restore
rewrites the same fields; and the route can be cut again from the same
original. Whether a route is trimmed now is `kept` against the original's
length (`edits.is_trimmed`), which is what the GPX export's description
reads: a route restored to the whole line is described as its upload.

**Why a snapshot and not the uploaded file.** The file is not kept
([why](gpx-uploads-are-parsed-not-stored.md)), so the stored points are
the only original there is. Copying them once into a JSON column costs a
second copy of one route's points for an edited route only, and needs no
storage backend. A route never edited carries null.

**Why every edit cuts the original.** Undo and Restore must give back
exactly what was removed. Cutting the current route again and again would
lose each removed part for good; a window over one fixed original makes
Undo a second window (the toast posts the previous `kept` back) and
Restore the whole window. Heights, climb and the slope record of the kept
part are re-derived from the original's points, so no rounding piles up
across edits.

**What is recomputed, and when.**

- In the request: `distance_m` (the original's, scaled by the kept share),
  ascent and descent (`climb_totals` over the kept points; null if the
  original's were null), `point_count`, `bounds`, `source_point_count`
  (null: the kept points are not the file's; the original's on Restore), the ends
  (`started_at` / `finished_at` from per-point times when the points carry
  them, else null; the original's on Restore) and `crossed_regions`.
- The slope record is cleared and the terrain walk is queued after commit
  (django-tasks, as at upload). Until it lands, `track_render` is the
  pre-edit terrain cut to the kept part (`interim_render`), so the map and
  the panel never draw the removed part or an empty line.
- A walk that finishes after a newer edit is dropped: `_walk_and_store`
  locks the row and compares its points with the ones it walked.

**What it does not do.** No split into two routes, no cut in the middle,
no editing of a trip's snapshot (a trip keeps what it copied). The GPX
export says the route was edited and keeps the points it now has.

**Per-point times (SNOW-751).** A timed route keeps `t = 0` at
`started_at` ([why](a-stored-point-carries-its-time.md)). A cut
interpolates `t` at each end, re-bases the kept points so the first is
0, and moves `started_at` and `finished_at` to the original's
`started_at` plus the first and the last kept point's original `t`.
`Route.timing` is cut to the same window and re-based
(`track.trim.rebase_timing`): a pause or gap outside it is dropped, one
crossing an edge is clipped, one clipped below the record's grain is
dropped, and `paused_s` is summed again. The snapshot keeps the original
`timing`, and Restore puts it back. The render, the wire and the walk read
the line through `strip_time`, so the stale-walk guard compares with
`same_geometry`. An exported GPX of an edited timed route writes the
re-based times from the new `started_at`.

Choose runs (SNOW-1732) is an edit of the same original: the ticked runs
are its `kept` windows, so Undo and Restore original work on a run choice
as on a trim ([why](choose-runs-is-an-edit-of-the-original.md)).
