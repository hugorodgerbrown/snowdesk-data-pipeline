---
name: a-line-has-one-permanent-link
description: Share line — line_token, /l/<token>/, ?line=<token>, Stop sharing (line_off_at), Save a copy; no Share line on a recording (SNOW-1743)
status: current
last-reviewed: 2026-12-24
---

# A line has one permanent link

SNOW-1733. Accepted 2026-12-24.

> **Amended by** [only-a-saved-line-is-shared](only-a-saved-line-is-shared.md)
> (SNOW-1743): a recording, a line with times, no longer offers Share line.
> Save as line in Edit recording makes an untimed line to share instead. A
> recording's link sent before keeps working until Stop sharing.

## Decision

**Every line has one link, and it never changes.** A trip's line, planned
or recorded, and a route (an "Other" line) each get a `line_token` the
first time someone presses **Share line**. The link is `/l/<token>/`. It
does not expire and is never rotated; pressing Share line again hands out
the same link.

**Stop sharing turns it off; sharing again turns the same link back on.**
`line_off_at` records the stop and keeps the token. An off link answers
410; a deleted line's link answers 404, because the token went with it.

**Who can share.** A route's owner; anyone on a trip, organiser or
participant. The same people can stop it. Share trip, the trip's own
link (`Trip.share_token`), stays the organiser's and is listed below
Share line wherever both show.

**Where the link goes** (`apps/trips/line_link_views.py`, `line_link`):

| Who follows it | Lands on |
|---|---|
| the route's owner | `/map/?route=<uuid>`, their own route |
| the trip's organiser | `/map/?trip=<uuid>`, their own trip |
| anyone else, signed in or not, participants included | `/map/?line=<token>` |

`?line=` is drawn through the existing trip arrival
(`static/js/trip_deeplink_core.js` → `map.js`'s `showTripRoute`) from one
token-addressed endpoint, `lines:geojson`, and opens the read-only route
sheet. The payload is an allow-list built in
`apps/trips/services/line_links.public_payload`: the name, the line with
its `breaks`, its figures and drawing keys; a trip adds its day and, once
recorded, its start, finish and length, formatted on the server, and the
organiser's display name. Never notes, observations, people, the meeting
point, a uuid, `page_url` or a time per point.

**Save a copy.** The sheet offers Save a copy (`lines:save`): an untimed
route under `ROUTES_MAX_PER_USER`, with the line's gaps. Signed out, it
signs in and returns to `/map/?line=<token>`. The new link opens the
normal map: it seats no 3D grant, and it unfurls as the map does.

**One token namespace.** A `line_token` is `secrets.token_urlsafe(16)`,
checked against both tables inside the minting transaction and retried on
a collision or an `IntegrityError`. `resolve()` looks in `Trip` then
`Route`.

## What it replaces

- **Share track** (SNOW-1572, [`a-track-share-is-its-own-revocable-row.md`](a-track-share-is-its-own-revocable-row.md))
  and its Explorer page, download and Save. An old `/t/<token>/` link
  redirects to the trip's line link; one that was revoked stays 410.
  `TrackShare` is kept read-only, as the lookup for those redirects.
- **A route's Share** (SNOW-764), which minted a new `RouteShare` with a
  30-day expiry on every press (`create_route_share`,
  `ROUTE_SHARE_MAX_AGE_DAYS`). The links it made keep their follow path,
  `/routes/s/<token>/` and its `3d/`. Those live at deploy lost their
  expiry (migration `trips.0019_mint_line_tokens`, which also gave their
  routes a `line_token`); those already expired stay dead; Stop sharing on
  the route turns them off too (`RouteShareQuerySet.active`). The example
  route's share is untouched.

## Why

A link that changes or lapses cannot be pasted into a group chat and
trusted. Two share controls on one line (Share track on the Explorer,
Share on the route) each answered a different page, and a recipient of a
trip's track never saw it on the map. One link per line, opening the map
where every other line is, is the smallest thing that is always right.

## Consequences

- `_pks_holding_more` in `apps/trips/services/trips.py` counts a trip with
  a `line_token` as holding more, so Add to never deletes a shared
  recording; a planned line that later gets its recording keeps its link,
  which then shows the recording.
- The link needs no ticket of its own to keep: the token is on the row.
