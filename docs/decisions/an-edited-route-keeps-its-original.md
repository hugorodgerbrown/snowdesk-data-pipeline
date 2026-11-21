---
name: an-edited-route-keeps-its-original
description: Edit route cuts a route in place; Route.original keeps the route as uploaded and the kept window, read back by Undo and Restore
status: current
last-reviewed: 2026-11-21
---

# An edited route keeps its original (SNOW-1536)

**Decision.** Edit route removes a route's start or its end in place: the
same `Route` row, the same uuid, its trips and shares untouched. Before the
first edit, `apps.routes.services.edits.snapshot` copies what the route was
into `Route.original` — its points, figures, ends, bounds, crossed regions
and slope record — with `"v": 1` and a `"kept"` window of
`[from_m, to_m]` in metres along the original's stored points. Every later
edit is a cut of that original, never of the route as it now is
(`track.trim.cut_line`). A window that covers the whole original is a
restore, and clears `original` to null; so is Restore original in the
route panel's "…" menu (`restore_route`).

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
  original's were null), `point_count`, `bounds`, the ends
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

**Per-point times (SNOW-751).** This lands before `Route.timing`. When it
does, `snapshot` copies `timing`, a cut writes
`rebase_timing(original["timing"], cut.t_from, cut.t_to)` and Restore puts
the original's back; the code carries `# SNOW-751:` comments at each place.
