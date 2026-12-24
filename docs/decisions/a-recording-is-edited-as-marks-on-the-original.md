---
name: a-recording-is-edited-as-marks-on-the-original
description: Edit recording — Route.original v3 marks (lifts_added, lifts_removed, joins), apply_marks, track/day_legs.py, routes:legs, &tool=edit
status: current
last-reviewed: 2026-12-24
---

# A recording is edited as marks on the original (SNOW-1741)

**Decision.** A recorded day has one editor, Edit recording, in place of
Edit route and Choose runs. Everything it does is stored against the
ORIGINAL ([an edited route keeps its
original](an-edited-route-keeps-its-original.md)) in two parts: the `kept`
windows Edit route and Choose runs already posted, and new `marks` for
what windows cannot say. One Save posts both to the edit endpoints
(`routes:edit`, `trips:edit_route`). Supersedes [Choose runs is an edit of
the original](choose-runs-is-an-edit-of-the-original.md).

## Hide, Show and trim are kept windows

A hidden leg is a stretch of the original left out of `kept`, so the line
keeps gaps as before ([a kept line can have
gaps](a-kept-line-can-have-gaps.md)). Show puts it back; the map's end
handles hide the legs they pass. Nothing is deleted, so a hidden leg stays
in the list, faint, with an eye, and comes back with one tap. A save that
hides every leg is refused.

## Lifts and joins are marks

`original["marks"]` (`ORIGINAL_VERSION` 3):

```json
{"lifts_added":   [[from_m, to_m, kind_or_null], ...],
 "lifts_removed": [[from_m, to_m], ...],
 "joins":         [at_m, ...]}
```

* Positions are metres along the original's points, to 0.1 m; each list
  is sorted and its entries do not overlap; 200 entries in all at most.
* `lifts_added` is a lift detection missed. It may not overlap a detected
  ride still in force. Its kind is null until `lift_kinds.name_lifts` names
  it on save and writes the kind back into the mark.
* `lifts_removed` is a detected ride's metre range, as `ride_ranges_m`
  gives it. One that matches no ride after re-detection is dropped.
* `joins` are row boundaries a Combine took away. A join only merges two
  shown rows of one kind; otherwise it is ignored but kept, so Hide, Show
  and trim never lose one. Save drops a join only when its position is no
  boundary at all.
* A version 2 original reads as empty marks.

`edits.clean_marks` enforces all of it and raises `EditError` otherwise.

**Marks apply to a copy of the original timing.** `apply_marks` writes the
added lifts as ride entries (timed) or `lift_ranges` (untimed) and drops
the removed rides, before the existing cut and rebase. Figures, render,
profile, pace and copies then read `timing` as they always have, and no
edit changes the ride windows stored in `original["timing"]`, so a later
re-detection stays underneath the owner's marks.

**One command adds missed rides to the original timing** (SNOW-1740).
`find_missed_lifts --commit` appends a ride the upload missed in a signal
gap to `original["timing"]["lifts"]` (`edits.add_missed_rides`), or to
the live timing of a recording never edited, with no `original` written.
It is the one writer of the original's rides after upload, and it only
adds: a stored ride is never removed, moved or renamed, and the marks are
read but never written. A stretch the owner marked as a lift, or a ride
they turned back into runs, overlaps the new ride, which is then not
added. The live fields are rebuilt from the original with the current
windows and marks (`_cut_fields`, or `_marked_fields` for the whole line)
only when the ride lies in the kept line; otherwise only `original` is
written, so a hidden leg stays hidden and its trimmed ends stay trimmed.
Restore reads `original["timing"]`, so it keeps the ride.

**Three saves.** The whole line with no marks is Restore, as before. The
whole line with marks is `_marked_fields`: the line and its slope and
terrain samples are unchanged, and only the climb, descent, render and
pace are recomputed. Part of the line is `_cut_fields`, with the marks
applied first. Restore clears the marks. `EditResult.previous_marks` rides
with `previous_kept`, so Undo puts both back.

## The list is pieces of the original

`track/day_legs.py` (pure, [no Django](pure-track-maths-is-a-package.md))
cuts the original into pieces: `detect_legs` legs, split at every lift and
every kept edge, each wholly kept or hidden. A lift piece carries the
pieces under it, so Run shows the climbs and descents before anything is
saved. `recording_legs` lists them with the current marks;
`recording_edit_core.js` groups them into rows. A piece under
`MIN_RUN_VERTICAL_M` (50 m) of its own vertical joins a neighbouring
non-lift row of the same hidden state, so every metre can still be hidden.

## Only a recording, opened where it is drawn

`is_recording` decides: an uploaded Route, or a trip whose line came from
a file or a Suunto workout (`gpx_element`, untimed uploads included).
Drawn, SAC and planned lines keep Edit route. Every entry point (the
route panel's menu, the Saved rows, the upload cards, the trip page)
reaches it through `&tool=edit`, which opens whichever editor the line
has. While it is open the selected legs are lit and the rest fade to
`SELECTION_FADE` (design rule 8).
