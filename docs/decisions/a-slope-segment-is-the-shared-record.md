---
name: a-slope-segment-is-the-shared-record
description: Route.slope_samples, Trip.slope_samples, slope_segments.py, compact_slope — a 25 m stride sampled from the terrain, not the track
status: current
last-reviewed: 2026-12-23
---

# A slope segment is the shared record, and it samples the ground

## Decision

`Route.slope_samples` (SNOW-910) holds one record per route: a 25 m stride
walk along the track, with the steepness of the **ground** at the middle of
each stride.

```json
{ "window_m": 10.0, "stride_m": 25.0, "grid": "snowdesk-terrain-5m-3035",
  "points":   [[lon, lat], ...],                        // N + 1
  "segments": [ {"angle_deg": 34.2, "aspect_deg": 105.3},
                {"unknown": "outside_coverage"}, ... ] } // N
```

Six rules go with it:

- **The terrain, never the track.** Nothing reads the third ordinate of
  `Route.points` for an angle. Since SNOW-1043 the record also carries the
  terrain model's `heights` at each boundary, and the profile, legs,
  ascent/descent and track gradient read those in place of the device's
  elevations — see
  [route-heights-come-from-the-terrain-model.md](route-heights-come-from-the-terrain-model.md).
- **`null` on the field means NEVER SAMPLED**, which is not the same fact as
  a segment carrying an `unknown` reason.
- **All three `TerrainUnknown` reasons are kept**, though the map collapses
  them to one dashed treatment.
- **The wire form is compact and different**: `properties.slope` is
  `{points, angles}` with a null angle for an unknown, and the key is
  **omitted entirely** for a route that has never been sampled. What
  rides alongside is derived rather than reduced — `passages` (SNOW-964),
  `fall_lines`, `banks` (SNOW-1021) and `aspects` (SNOW-976). The
  per-segment aspect travels only as `aspects`, an eight-sector index,
  never as the stored degree.
- **The day's risk class is worked out on the device, never stored.**
  `route_risk_core.js` rates each segment from this record and the day's core
  zones (SNOW-1723). Per segment only; a route total is not allowed
  ([legs-not-slope-classes-on-the-map.md](legs-not-slope-classes-on-the-map.md)).
- **A run in which every sample was `UNAVAILABLE` stores nothing.**

## Why

### The track's own gradient is free, and it is a lie

`Route.points` already carries an elevation per coordinate, so a gradient
along the track costs one subtraction. It is also the wrong number, in the
dangerous direction: a skin track zigzagging up a 38° face rises about 15°
along its own length, and a rising traverse across the same face rises near
zero. Both would paint green. "The map said it was fine" is the failure
this whole feature exists to prevent, so the arithmetic that produces it is
not in the codebase at all — not behind a flag, not as a fallback.

Sampling the terrain instead costs an HTTP request per terrain tile the
track crosses. That is why it runs in a background task rather than in the
upload response, and why backfilling the historical rows is a
`--commit`-gated command rather than a migration.

### Null and unknown are different facts and must render differently

`track/terrain.py` refuses to return a bare `None` for a
sample it cannot answer, on the grounds that a null is one `or 0` away from
being painted as gentle ground
([terrain-unknown-is-a-reason-not-a-null](terrain-unknown-is-a-reason-not-a-null.md)).
The same rule has to survive one layer up, where there is now a **second**
kind of absence: a route nothing has looked at yet.

They call for different treatments on screen. A never-sampled route keeps
the flat fuchsia line it has always had — an honest "no claim made". A
sampled route with unanswerable stretches draws those dashed and grey — "we
looked, and this ground is not surveyed". (On the trip page still; on the
home map a route has been drawn as its legs whether or not it is sampled
since SNOW-1017, with the classes painted on the line only from z14 —
[legs-not-slope-classes-on-the-map](legs-not-slope-classes-on-the-map.md).) Collapsing the two would mean
either dashing every route nobody has sampled (a claim we have not earned)
or drawing unsurveyed ground flat and uncoloured (indistinguishable from
gentle). So the field's null is the first, an `unknown` segment is the
second, and the GeoJSON keeps them apart by the PRESENCE of the `slope`
property rather than by its value.

That presence is also load-bearing on the map: the home map's
`routes-line` filtered on `['!', ['has', 'slope']]` so a sampled route was
not painted flat underneath its own colours, and a present-but-null value
would have answered that filter wrongly. (Since SNOW-1017 that layer tests
the presence of `legs` instead, for the same reason, and since SNOW-1212
the trip page and the meeting picker draw from the same shared layers,
`route_drawing_core.js`.)

### The per-segment aspect is stored, and sent only as a sector

This section was titled "The per-segment aspect is stored and not sent"
until SNOW-976; the reasoning below is kept as written, and the last
paragraph records what changed.

`sample_slope` computes the angle and the aspect from one kernel, so the
bearing is free at sampling time and would cost a second full pass over the
tile origin to recover later. SNOW-839 needs it to score a route against a
bulletin's aspect bands.

Sending the aspect per segment would roughly double the payload for a 15 km
tour — 600 segments — on a feed the offline cache holds. So the stored
record is the server-side truth that SNOW-839 (bulletin scoring) and the
derived wire keys read — SNOW-911's cruxes read it too, until SNOW-1066
removed route cruxes — and the wire form is the subset the map paints.
They are deliberately not the same shape, and `compact_slope` in
`track/slope_wire.py` is the one place the reduction
happens — it moved out of `apps/routes/views.py` in SNOW-962, when the
trip page became a second caller. SNOW-964 made it the one place the
record is DERIVED from as well: the no-fall passages are computed on
every read rather than stored, precisely so that re-tuning a threshold
never touches a row.

**This section closed with "Nothing draws it", and the fall-line arrows
are what made that false** — recorded here rather than quietly replaced,
the way SNOW-962's reversal of the trip-column decision is recorded
below. What had NOT changed then was the sentence above it: the
per-segment aspect still did not travel (SNOW-976 changed that too — see
the reversal below). The arrows are a **bearing per place** —
`fall_lines`, a handful of `{i, deg}` marks spaced along the steep
ground, about a kilobyte on that same 15 km tour — derived at read time
by `track/fall_line.py` on the `passages` terms. A flat
`aspects` array beside `angles` remains rejected, and for both of this
section's reasons at once: it is the doubled payload, and 600 arrows is
not a drawing anybody can read
([the-fall-line-arrow-is-a-bearing-per-place](the-fall-line-arrow-is-a-bearing-per-place.md)).

**SNOW-1021 added one flat per-segment array, and it is not the aspect.**
`banks` is the signed bank angle — the roll across the track, derived
from the angle, the aspect and the chord bearing by
`track/bank.py` — one whole degree per segment, aligned
with `angles`, null for an unknown. It is sent flat rather than as thinned
marks because the bank ribbon (retired by SNOW-1065) drew a tick about every other segment on a
zoomed leg, where `{i, deg}` marks would cost five times the bytes for
nearly the same count: about 2.4 kB on the 15 km tour. The aspect itself
still does not travel
([the-bank-angle-is-drawn-signed](the-bank-angle-is-drawn-signed.md)).

**SNOW-976 sent the aspect after all, binned, and the two sentences above
that say it "still never travels" and "still does not travel" were true
until then.** The aspect wheel (SNOW-1063) shows which way the ground
faces under the rail cursor, and the cursor sits on 20° ground as often
as on 38°: the arrows' 30° gate would leave the wheel blank there. So
`compact_slope` sends `aspects`, a flat list aligned with `angles`, one
**sector index** per segment — 0 for N through 7 for NW, sector *k*
spanning *k* × 45° ± 22.5° — derived by `aspect_sectors` in
`track/fall_line.py`. It is null where the angle is
unknown, below `ASPECT_FLAT_DEG` (5°, the point card's flat ground, where
an aspect is a stream bank's bearing) or where the segment has no aspect.
The payload objection is answered by the binning: a single digit per
segment is about two bytes, 1.3 kB on the 638-segment Col de la Chaux
canonical tour against 2.0 kB for its `banks`, where the stored degree
to one decimal would have been the doubled payload this section rejects.
The degree itself still stays on the server, and the fall-line marks are
unchanged: a bearing per place, at 30°, spaced 250 m.

### The sample points have to travel

They are not `Route.points`. The stride interpolates between stored
coordinates, so a segment boundary usually falls between two of them and
the geometry cannot be recovered from the route. N + 1 coordinates bounding
N segments — sharing each boundary between the two segments it joins — is
what keeps that from being 2N.

### An outage is not a fact about the ground

`UNAVAILABLE` means our tile origin could not be read, and an unreachable
origin answers it for every point on a track. Writing that record out would
store a statement about the ground that is really a statement about us, and
— worse — it would take the row out of the backfill command's candidate
set, which selects on the field being null. So an all-`UNAVAILABLE` run
leaves the field as it found it and logs a warning. A PARTIALLY unavailable
record is stored: a mixed result is genuine information about where the
sampling got to.

Nor is an outage waited out. A failure is deliberately not memoised — it
has to be retried, not cached — so every remaining midpoint would re-attempt
the same dead tiles at the transport's full timeout, which for a long track
is minutes of a shared task worker spent reaching an answer already known.
Three CONSECUTIVE `UNAVAILABLE` results end the walk with the same "left
unsampled" outcome (`_UNAVAILABLE_RUN_LIMIT`). Consecutive, because an
isolated dead tile on an otherwise good track must still store its other
hundred-odd samples, and any other result — including `OUTSIDE_COVERAGE`
and `NO_DATA`, which are answers rather than failures — resets the count.

## Alternatives rejected

**Sample at the segment boundaries rather than the midpoints.** An
end-sampled segment takes its colour from a point it only touches, and has
to choose between its two ends to do it. The midpoint is the one sample
most representative of the ground the segment crosses, and it costs N
samples rather than N + 1.

**Colour pending shares too.** Declined at first: a followed-but-unclaimed
share was drawn as a teal dashed line meaning "this one is not yours yet".
Reversed by SNOW-1218 (2026-10-24): a shared route is drawn exactly as the
sharer's, its segments carrying the share's `token` in place of a `uuid`,
and the panel's Save carries "not yours yet".

**Store the compact form and derive the rest on demand.** Aspect cannot be
derived from an angle, and re-sampling to recover it is the second pass
over the origin this record exists to avoid.

## Consequences

- A newly uploaded route draws flat until its background task lands. That
  is visible and is the intended reading: it has not been sampled yet. The
  map re-reads the routes feed ONCE, twenty seconds later, so the colouring
  arrives without a page reload; one shot, never a poll, and inert wherever
  the task ran inline.

  **Armed by the two writes that PUT A ROUTE ON THE SERVER — an upload and
  a claim — and by neither of the two that do not.** A rename and a delete
  raise the same `snowdesk:routes-changed` announcement and can never
  produce a route about to gain a record, so arming off them would cost a
  refetch on every visit for the life of any legacy route the backfill
  never reached. The claim was excluded at first, on the reasoning that it
  copies the sharer's record and so arrives already coloured; it does,
  except when it beats the sharer's own sampling task, which is the same
  race the enqueue below exists for. Both claim paths flag it — the
  panel's row form in `static/js/routes.js` and the map popup's own Save
  in `static/js/map.js`.
- Routes uploaded before SNOW-910 stay flat until an operator runs
  `backfill_route_slope_samples --commit`.
- Coverage is the terrain tileset's — Switzerland and its immediate
  surrounds — so a route in the Dolomites is dashed for its whole length.
  `/help/#help-topic-slope` says so, beside the raster's own coverage
  caveat.
- A claimed share copies the record rather than re-sampling identical
  geometry (`_COPIED_FIELDS` in `apps/routes/services/shares.py`) — and
  samples the COPY when the source had nothing to give, which a claim that
  beats the sharer's own task sees. Nothing else would ever sample it: the
  sharer's task carries the source's pk, and the backfill runs once.
- **A trip carries its own copy of the record, and a trip-saved route
  inherits it** (`Trip.slope_samples`, `_snapshot_fields` and
  `save_trip_route` in `apps/trips/services/`, SNOW-962). SNOW-1738
  retired the trip-route save, so only `Trip.slope_samples` remains of
  this; the reasoning is kept as the record of why the column exists.

  SNOW-910 decided the opposite — no column on `Trip`, and every
  trip-saved route re-sampled — on four grounds. Three of them still
  stand and one did not survive the next ticket, so both are recorded
  here rather than one being quietly replaced.

  What still stands: the snapshot exists to hold a trip still against
  changes the ORGANISER could make, and the terrain is nobody's to edit;
  a trip snapshotted from a freshly-uploaded route carries a null record,
  so an enqueue is needed either way; and the geometry is not editable on
  either side, so a re-sample would have been the same question over the
  same ground.

  What changed: **"no trip surface draws a coloured line" was the
  load-bearing premise, and SNOW-962 is the ticket that made it false.**
  The trip page draws its line and its height profile in the slope
  classes, and it has no route to read them from — `Trip.route` is
  provenance only and may be null
  ([a-trip-is-one-object-with-a-roster](a-trip-is-one-object-with-a-roster.md)),
  and re-reading it would break the snapshot rule besides. That leaves a
  column as the only place the answer can live: the alternative is asking
  the tile origin on every page render, which is not an alternative.

  Once the column exists, `save_trip_route` is in exactly
  `claim_route_share`'s position — the record is one field access away —
  so it copies, and enqueues only for the null case. The enqueue that
  SNOW-910 made unconditional is now the branch rather than the rule, and
  a trip-route save costs no tile reads in the common case.
