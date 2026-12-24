---
name: a-kept-line-can-have-gaps
description: Route.breaks / Trip.breaks gaps in a kept line, Route.original v2 kept windows, track/stretches.py, the gap slope segment
status: current
last-reviewed: 2026-12-24
---

# A kept line can have gaps (SNOW-1732)

**Decision.** A kept line — a `Route` or a `Trip` line — may keep several
windows of one track, not only one. Its stored `points` are the windows'
points end to end, and `breaks` lists, in ascending order, the index into
the STORED points of the first point after each gap; `[]` is a line with
no gap, which is every line until Choose runs (since SNOW-1741, Edit
recording's Hide) posts several windows. A gap
is not ground anyone covered: it has zero length, zero climb, zero time
and no slope.

**Every reader works stretch by stretch.** `track/stretches.py` cuts a
line at its breaks (`split`, `stretch_bounds`, `clean_breaks`), and each
reader walks one stretch at a time and joins the results:

- length, climb and descent (`line_length_m`, `climb_totals`) skip the
  pair across a gap;
- the terrain walk (`build_slope_samples`) walks each stretch with its own
  stride and joins them with one `gap` segment between each two, so the
  record keeps N + 1 points for N segments; its `breaks` are the boundary
  indices, and the summary counts real segments only;
- timing (`timing_summary`, `kept_duration`, `Trip.duration`) sums the
  stretches' own spans, so moving and total time leave the gaps out;
  `started_at` and `finished_at` are the first and the last kept points'
  clock times;
- regions, the render (`build_track_render`), the day breakdown and the
  GPX export (one `trkseg` per stretch) each go stretch by stretch.

**The render keeps its own indices.** The render's geometry is thinned,
so `breaks` on a GeoJSON feature are indices into ITS vertices, and the
slope wire lists its gap segments in `gaps`. The map draws a gapped line as
one MultiLineString per stretch, skips the gap segment, places no cursor on
it, and the profile reads each stretch on its own along the kept length. A
line with no breaks renders, fingerprints and draws exactly as before, so
`TRACK_RENDER_VERSION` did not change.

**The original keeps an ordered list of windows.** `Route.original` and
`Trip.original` are version 2: `kept` is `[[from_m, to_m], …]`, ascending
and apart, in metres along the original's stored points, and the snapshot
holds the original's own `breaks`. A version 1 original (one `[from_m,
to_m]` pair) is still read. An edit cuts every window from the original
(`track.trim.cut_windows`) and re-bases timing to them (`rebase_windows`);
Undo posts the previous windows back and Restore keeps the whole line. The
side-and-cut edit's `cut_m` is metres along the kept line, a gap adding
none.

**Why indices into the stored points.** The stored points are the one
array every reader shares; the render and the wire carry their own
indices because they thin it.

**Why a gap segment, not two records.** One slope record keeps every index
space the legs, lifts and cursor use unchanged; the `gap` segment is the
one place a reader has to look.

See also [An edited route keeps its original](an-edited-route-keeps-its-original.md).
