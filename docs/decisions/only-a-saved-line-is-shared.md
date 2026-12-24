---
name: only-a-saved-line-is-shared
description: Save as line, RECORDING_PART, save_recording_part, routes:save_line / trips:save_line, line_is_recorded — a recording has no Share line
status: current
last-reviewed: 2026-12-24
---

# Only a saved line is shared

SNOW-1743. Accepted 2026-12-24. Amends
[a-line-has-one-permanent-link](a-line-has-one-permanent-link.md).

## Decision

**A recording has no Share line.** A line with times — a timed GPX
route, or a trip whose line was recorded — no longer offers Share line
anywhere: the routes row and trip row menus, the trip card, the trip's
share menu and the route rail. The rule is `line_is_recorded(line)`
(`apps/routes/services/edits.py`): the line has a `started_at`. The
server holds it too: `_share` in `apps/trips/services/line_links.py`
raises `RecordingNotShared` before it mints anything, and the share
endpoints answer 409 `{"error": "recording_not_shared"}`.

**Save as line makes the line you share.** Edit recording's selection
bar has **Save as line**. It posts the held legs as stretches in metres
along the original (`routes:save_line` for a route, `trips:save_line`
for the organiser's recorded trip) and `save_recording_part` cuts them
with `cut_windows`, strips the times and saves a new untimed `Route`
with `source = RECORDING_PART`. Gaps between stretches stay gaps, so no
line is drawn across a lift or a hidden leg. Its name is the held legs,
the place and the day ("Descent 6 · Verbier · Wed 18 Feb"); the route
rail's eyebrow reads "Route · Part of a recording". It lists under
Other and has Share line like any untimed route. The recording is not
changed.

**An untimed GPX upload keeps Share line.** It has no times to give
away, so it is shared as before (Hugo, 2026-12-24).

**A link already sent keeps working.** A recording's link minted before
SNOW-1743 is not turned off. Stop sharing still turns it off, and it
cannot then be turned back on.

## Why

A shared recording gave away the times, the pace and where someone
stopped, for the whole day, when the person usually wanted to send one
descent. Sharing a saved part sends only the line they chose, without
times, and keeps one link per line as
[a-line-has-one-permanent-link](a-line-has-one-permanent-link.md)
requires.

## Consequences

- `apps.routes.services` cannot import `apps.trips`
  ([a-tour-is-a-closed-trip](a-tour-is-a-closed-trip.md)), so `save_recording_part`
  takes the place namer as `place_of` and formats the name itself
  (`part_name`).
- `save_parsed_route` takes an optional `source` and `crossed_regions`.
- The routes feature and the trip line's share properties carry
  `line_recorded` for the owner, so the route rail hides Share line.
- A saved part counts towards the route cap; the endpoints answer 409
  `{"error": "route_limit_reached"}` at the cap.
