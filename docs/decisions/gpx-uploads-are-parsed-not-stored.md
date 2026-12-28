---
name: gpx-uploads-are-parsed-not-stored
description: Uploaded .gpx files are parsed into Route.points and discarded — no FileField, no MEDIA_ROOT, no object storage
status: current
last-reviewed: 2026-11-21
---

# GPX uploads are parsed, not stored (SNOW-685)

**Decision.** An uploaded `.gpx` is read into memory, parsed by
`apps.routes.services.gpx.parse_gpx`, and dropped. What persists is the
derived `Route` row — the coordinate list in `points`, the derived
`distance_m` / `ascent_m` / `descent_m` / `point_count` / `bounds`, the
recording's two ends in `started_at` / `finished_at`, each stored point's
own time and the recording's pauses and signal gaps (`timing`) for a timed
file since SNOW-751, and the original filename as a label in
`source_filename`. There is no `FileField` on
`Route` and no copy of the original anywhere.

**Why.** Keeping the original file is not a small addition here — it is an
infrastructure decision wearing a model field's clothes.

This project has no `MEDIA_ROOT`, no `DEFAULT_FILE_STORAGE` override and no
`FileField` on any model; every byte it serves is either a static asset or
a database row. Render web dynos have ephemeral disk, so a `FileField`
backed by local storage would lose its files on the next deploy — the
failure would be silent, and it would not show up in development, where
the disk persists. Storing the originals properly therefore means adding
an object-storage backend, credentials, a lifecycle policy and a deletion
path that stays in step with `Route.delete()`. That is worth doing when
something needs it; nothing does.

Nothing of consequence is lost. GPX is XML over a coordinate list, so a
re-export from `points` reconstructs a usable file whenever one is wanted —
the only casualties are the extension elements this parser already ignores
(heart rate, cadence) and the full-resolution detail that simplification
drops. SNOW-750 took the first and last `<time>` for the tour's elapsed
duration precisely because they are cheap to keep and impossible to
recover later. SNOW-751 kept the rest of the timing the same way, as a
decision about `points` and not a reason to keep the file: each stored
point keeps its own `t`, and the pauses and signal gaps that only the full
series shows are worked out at upload and stored in `Route.timing`
([a-stored-point-carries-its-time.md](a-stored-point-carries-its-time.md)).
The route the user sees drawn is `points`, not the upload,
so the stored row is the authoritative artefact either way.

The privacy arithmetic points the same way. A GPX track is location
history; the less of it retained, and the fewer places it is retained in,
the smaller the exposure. Simplification (see `MAX_POINTS` in
`apps/routes/services/gpx.py`) already discards most of the raw fidelity by design.

## Consequences

- `Route` has no `FileField`, and adding one is a decision to be re-opened
  here rather than a detail of a later ticket.
- **A route carried over from the GPX Explorer waits in the session**
  (SNOW-1542). The explorer's "Open this route in Snowdesk" parses the file
  again and drops it, as every upload does; what it holds, for at most
  `ROUTE_UPLOAD_PENDING_MAX_AGE_S` (an hour), is the PARSED track in
  `request.session`, until the visitor saves it or opens another. Still no
  file anywhere
  ([why](a-pending-upload-lives-in-the-session.md)).
- **A guest's file is kept as its reading, on their device** (SNOW-1762). The
  server reads it, hands the parsed track back signed, and stores nothing
  ([why](a-guests-saves-live-on-the-device.md)).
- An upload that parses is stored; an upload that does not is a 400 with
  nothing kept. There is no "quarantine the bad file and look at it later"
  path, and diagnosing a rejected file means asking the user for it.
- Re-processing a track under improved parsing rules is not possible for
  routes already imported — a rules change applies to new uploads only.
  This is why a field added late can only sometimes be backfilled:
  `descent_m` (migration `0002`) was recoverable from the simplified
  `points`, and `started_at` / `finished_at` (migration `0003`) were not,
  because no column holds a timestamp. A row predating a field keeps its
  null, and re-uploading is the only remedy.
  If that ever needs to change, retaining originals is the prerequisite,
  and that is the moment to add object storage.
- Heart rate and other GPX extensions are gone at ingest, and so is any
  timing finer than what SNOW-751 keeps: a timed route's stored points
  carry their own times, and `timing` holds its pauses at the 30 m / 2 min
  grain and its signal gaps. Pauses at a finer grain, and pace between
  full-resolution fixes, cannot be recovered. A feature that needs them
  needs this decision revisited first. Routes uploaded before SNOW-751
  have no per-point time at all.
- **The along-track gradient can be no better than `points`** (SNOW-1020,
  `track/terrain_detail.py`). The slope record's boundaries
  carry no elevation, so the gradient re-walks `points`; nothing finer
  exists to walk. Three ramifications:
  - On an upload over `MAX_POINTS` the points are the Douglas–Peucker
    remnant. Real elevations survive at the kept vertices, but the
    horizontal run across every cut corner is shortened, so the gradient
    is overstated on switchbacks — the shape a skin track is made of.
    The four canonical tracks are under the bound and stored whole, so
    the figures in the next bullet do not include this effect.
  - A recording break is in `points` for good. Mont Fort – Backside
    falls 359.6 m across two consecutive stored gaps totalling 5.1 m
    horizontally (244.8 m over 2.7 m, then 114.8 m over 2.4 m). `terrain_detail` rejects any segment whose raw gradient
    exceeds its ground angle by more than `GRADIENT_TOLERANCE_DEG` (5°),
    which catches that break; it cannot repair it. On the canonical tracks
    the check rejects 4 to 29 segments a route (at most 5.6 %). A segment
    with no ground angle cannot be checked, so a break over unsurveyed
    ground passes through.
  - Anything that reads the gradient as the skier's pitch inherits both.
    SNOW-1021's bank angle does not: it is derived from the terrain
    model's angle and aspect, not from `points`. A pitch that must be
    trusted should be taken the same way, geometrically from the terrain,
    until originals are retained.

**Edited routes (SNOW-1536).** Edit route does not bring the file back.
What it keeps, in `Route.original`, is the stored points and figures as
they were before the first edit
([why](an-edited-route-keeps-its-original.md)).
