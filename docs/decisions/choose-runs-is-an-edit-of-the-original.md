---
name: choose-runs-is-an-edit-of-the-original
description: Choose runs — track/runs.py day_runs, MIN_RUN_VERTICAL_M, recording_runs, routes:runs, trips:runs, kept windows, the &tool= arrival
status: historical
last-reviewed: 2026-12-24
---

# Choose runs is an edit of the original (SNOW-1732)

> **Superseded by SNOW-1741 (24 Dec 2026):** Choose runs and Edit route are
> one editor on a recording, Edit recording. Kept windows still carry what
> is shown; lifts and joins are marks on the original. `track/runs.py` is
> `track/day_legs.py`, `routes:runs` / `trips:runs` are `routes:legs` /
> `trips:legs`, and `&tool=runs` is gone. See
> [a recording is edited as marks on the
> original](a-recording-is-edited-as-marks-on-the-original.md).

**Decision.** Choose runs lists every climb and descent of a recorded day
and keeps the ones the owner ticks. It is not a new kind of write: the
ticked runs are windows of the ORIGINAL, posted as `kept` to the edit
endpoints Edit route already uses (`routes:edit`, `trips:edit_route`), so a
choice lands as one line with gaps ([a kept line can have
gaps](a-kept-line-can-have-gaps.md)) and Undo and Restore original work on
it as on any edit ([an edited route keeps its
original](an-edited-route-keeps-its-original.md)).

**A run is a leg of the original.** `track/runs.py` `day_runs` walks
`track.legs.detect_legs` over the original's points on terrain-model heights
where the walk has landed (the file's own heights otherwise), stretch by
stretch. On a recording with times every lift ride is cut out of the leg it
fell in, so a lift is never offered and never kept, and "all runs" still
leaves the lifts out. A line without times has no rides to cut, so it
offers its climbs and descents as they are. A line with neither terrain nor
its own heights is not ready, and the chooser says so until the walk lands.

**Runs under 50 m are not offered** (Hugo, 2026-12-23).
`MIN_RUN_VERTICAL_M` is a run's own vertical: a climb's ascent, a
descent's drop. A roll between two real runs is noise in a list of the day,
and keeping the rule simple matters more than keeping such a roll: a run
not offered is never kept.

**The list is always the whole day.** `recording_runs` reads the original,
never the line as it is now, and ticks each run the kept windows overlap
by more than a metre. So the chooser reopens on the current choice with
every run of the day beside it, and Edit route's trim of an outer end
leaves the run it trimmed ticked.

**`MIN_KEPT_M` holds a cut, not a choice.** A window list is accepted down
to a metre a window, so one short run can be kept; Undo sends back what
was kept before. The side-and-cut form of Edit route keeps its 100 m floor.

**Only a recording offers it** (`is_recording`): an uploaded Route
(`source` GPX), or a trip whose line came from a file or a Suunto workout
(`gpx_element` set). A drawn, SAC or planned line has no day to choose
from. An untimed GPX uploaded into a plan keeps `gpx_element`, so it is a
recording, and the organiser may edit it though it stays a plan
(`editable_line_q`). Only the owner or the organiser chooses.

**It opens where the line is drawn.** The chooser is a form panel in the
route panel, beside the edit panel, and draws each run on the map with a
numbered tag. The Saved rows, the "Route saved!" and "Trip saved!" cards
and the trip page reach it through `&tool=runs` (or `&tool=edit`) on the
map's `?route=` / `?trip=` arrival; on the map page a row or a card opens
the line's sheet and the tool in place.

See also [a kept line can have gaps](a-kept-line-can-have-gaps.md).
