---
name: speeds-read-over-leg-time
description: Speeds, Munter rates and personal pace (track.speeds, track.pace) read over leg time — breathers in, stops of 10 min and lifts out
status: current
last-reviewed: 2026-12-10
---

# Speeds and Munter rates are read over leg time

**Decision.** Every speed and Munter rate the GPX Explorer shows, per climb
or descent and for the day, is read over the leg's **leg time**: from its
start to its end, with short pauses and breathers counted, and with stops of
`STOP_MIN_S` (10 minutes) or more and lift rides left out (SNOW-1649; Hugo,
9 Dec 2026: "leg time, breathers in").

On a `track.day_breakdown` row the stops and lift rides are rows of their
own, so leg time is the row's `duration_s`. The Explorer's legs
(`apps/explorer/services/legs.py`) fold each stop into the leg beside it so
that the timeline tiles the day; they keep the folded seconds in `stop_s`
and their leg time in `leg_s = duration_s − stop_s`.
`track.speeds.leg_seconds` reads `leg_s` where a row has it and `duration_s`
otherwise.

**Why not moving time.** SNOW-1545 read speeds over moving time, which also
leaves out every pause of two minutes or more: every breather, skin change
and look at the map. That is a fast number that no plan can use. A Munter
rate is a planning figure: the textbook 4 up on skis already allows for
short pauses, and a personal rate (SNOW-1650) must be one that a tour
estimate (SNOW-1651) can multiply out. On Hugo's Verbier and Bruson days
(13 and 10 March 2026) moving time gave about M7.1 on the climbs.

**Why the long stops stay out.** On those days each climb ends in an 18–27
minute stop at the top, where skins came off. Counted into the climb, they
read about M3.7. That is a climb and its transition, not a climbing pace,
and it would charge every planned climb with a stop of whatever length that
day had. Left out, Hugo's climbs read about M6.6–M7.1 over leg time with the
terrain model's heights. Stops are planned as stops: add the transitions
and breaks you expect on top of the time.

**Consequences.**

- A leg card shows leg time (`leg_hm`), not moving time, beside its speed
  and rate.
- `MIN_LEG_S` (60 s) replaces `MIN_MOVING_S` as the shortest time a figure
  is read over.
- A rate from a lift-served day's short climbs is quicker than a long tour
  will hold. Help's "Munter pace" topic says so.
- A personal pace (SNOW-1650, `apps/trips/services/pace.py`) is read the
  same way, from each recorded trip's pace record (`Trip.pace`), so Settings
  and the Explorer agree. It reads only legs of 100 m or more over ten
  minutes or more, the latest ten touring days, one per date, and stands
  once two days and 500 m hold it. Down reads only days with no lift ride:
  a piste descent is far quicker than a descent you skinned up for. A rate
  set by hand wins until "Use my days" clears it, since someone may know
  their pace without recording a day.
