---
name: a-pending-upload-lives-in-the-session
description: Pending upload — a GPX Explorer route held as its parsed track in request.session for an hour until Save; no cache, no model
status: current
last-reviewed: 2026-12-23
---

# A pending upload lives in the session (SNOW-1542)

**Decision.** The GPX Explorer's "Open this route in Snowdesk" is a second
submit button on the explorer's own drop-zone form, so the browser posts the
same file again, to `apps.explorer.views.open_in_snowdesk`. That view checks
the size limit, parses the file with `parse_gpx` (the bounded parse
`analyse_gpx` runs) and drops it. It holds the parsed track in
`request.session["route_upload"]` (`apps.routes.services.pending_uploads`),
replacing any earlier one, and redirects to Snowdesk's
`/map/?route_upload=1`. SNOW-1541's shared cookie makes that the session
Snowdesk reads. Nothing is held until the button is pressed: analysing a
file keeps nothing.

From there it is a pending share in all but name
([route-share-pending-claim-in-session.md](route-share-pending-claim-in-session.md)).
`routes_geojson` and `route_list` draw and list it for whoever holds the
session, signed in or not. `routes_eligible` counts it. The map's deep link
frames it and opens it on the rail. A Save (`routes:upload_claim`, HTMX,
authenticated, rate-limited) writes it to the account through
`save_parsed_route`, the one write an upload makes, then drops the entry.
Since SNOW-1562 a track with times is saved as a tour instead, through
`create_tour` ([a-tour-is-a-closed-trip](a-tour-is-a-closed-trip.md)),
which no cap limits since SNOW-1737
([a-trip-is-a-day-a-route-is-a-line](a-trip-is-a-day-a-route-is-a-line.md)).

Since SNOW-1762 a Save needs no account. For a guest it asks
`routes:device_file` for the track and keeps it on the device, then drops the
entry by its id with a second request, so an answer that is lost loses
nothing and a second route carried over meanwhile stays
([a-guests-saves-live-on-the-device](a-guests-saves-live-on-the-device.md)).

**Why the session.** The visitor is usually signed out on the explorer, and
the route has to survive a sign-in before the Save. A session carries
data across `login()`, needs no schema and expires by itself. It is also
already shared between the two hosts, so the hand-off needs no
cross-origin POST, no token in a URL and no second request from the browser.

**Why not a cache entry or a model.** A cache entry would need a key the
browser carries, which is the session's job, and it could be evicted before
the Save. A `PendingUpload` model would need a principal to hang off, which
a signed-out visitor has not got, plus a sweep for rows nobody saves. The
session table already has the sweep (`clearsessions`) and the principal (the
cookie).

**Why the parsed track and not the file.** The file is still parsed and
dropped ([gpx-uploads-are-parsed-not-stored.md](gpx-uploads-are-parsed-not-stored.md)).
What waits is what a Save would write anyway: the simplified points (at
most `MAX_POINTS`, 2,000), the figures, the timing record and the file name.
That is roughly 25–45 KB once compressed, an estimate, in one session row.

## Consequences

- **The entry lives at most an hour.** `ROUTE_UPLOAD_PENDING_MAX_AGE_S`
  (3600) sets its `expires_at`. `pending_upload()` prunes an expired entry
  when it reads it, so a route that is never saved disappears and nothing
  reaches the account. An entry nobody reads again stays in its
  `django_session` row, invisible, until the session itself expires and
  `clearsessions` sweeps it. The session's expiry is not shortened to an
  hour, because that would also sign a signed-in reader out.
- **The rail offers no terrain for it.** `route_rail.js`'s `terrainUrl()`
  returns nothing for an `upload` feature, so the terrain toggle is greyed
  out until the route is saved.
- **One per session.** A second route opened from the explorer replaces the
  first unsaved one.
- **The datetimes are strings in the session.** Django's JSON serializer
  cannot hold the aware `started_at` / `finished_at`, so they are stored as
  ISO-8601 and parsed back. An entry that does not parse back, including a
  datetime with no offset, reads as no entry and is pruned.
- **It is drawn flat until it is saved.** Its feature carries the fixed
  `token: "upload"`, `pending` and `upload`, no `uuid`, and none of the
  terrain keys (`slope`, `legs`, `lift_ranges`, `terrain`, `lifts_pending`).
  Slope colours, terrain detail and 3D arrive with the saved route's own
  sampling.
- **It is per-browser**, like a pending share. A route carried over on one
  device does not appear on another.
- **A Save writes one Route, however many tabs press it.** Each request
  holds its own loaded copy of the session, so dropping the entry from one
  copy cannot stop another. The claim takes the entry from the stored
  `django_session` row under `select_for_update`, matched by the random
  `id` each stash mints, in the same transaction as the write. A second,
  overlapping Save finds it gone and gets the 404.
- **A Save at the cap keeps the entry.** The 409 and `_route_limit.html` are
  the upload's own. The route stays on the map to save after a delete.
