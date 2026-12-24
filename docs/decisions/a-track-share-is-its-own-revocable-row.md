---
name: a-track-share-is-its-own-revocable-row
description: Share track — TrackShare, /t/<token>/ on the GPX Explorer; revoked apart from Trip.share_token in the Shared trip band; a 410
status: historical
last-reviewed: 2026-12-24
---

# A track share is its own revocable row (SNOW-1572)

> **Superseded by SNOW-1733**, [`a-line-has-one-permanent-link.md`](a-line-has-one-permanent-link.md).
> Share track is gone: a trip's line has one permanent link, `/l/<token>/`,
> that opens the map. An old `/t/<token>/` redirects to it; a revoked one
> stays 410. `TrackShare` stays, read-only, for those redirects.

**Decision.** A recorded trip can be shared two ways. **Share trip** is the
trip's own link, `Trip.share_token` (SNOW-821,
[`a-trip-is-one-object-with-a-roster.md`](a-trip-is-one-object-with-a-roster.md)).
**Share track** is a `TrackShare` row in `apps/trips`: a token, the trip,
who shared it and `revoked_at`. Its link is `/t/<token>/` on the GPX
Explorer, which renders the trip's stored line through the Explorer's own
review (`trip_review`, `templates/explorer/partials/_review.html`,
read-only) under the trip's name, date and "Shared by", with Download GPX
and Save to Snowdesk.

- One live share per trip, by a partial unique constraint on `trip` where
  `revoked_at` is null. `mint_track_share` answers the live row while
  there is one, so Share track hands out the same link every time.
- **Stop sharing the track** stamps `revoked_at` and keeps the row. After
  a revoke, minting writes a new row with a new token, so the revoked
  link stays dead. SNOW-1584 removed the control, its endpoint
  (`trips:track_share_revoke`) and `revoke_track_share` (Hugo: nobody would
  find a Stop sharing link). SNOW-1596 brings all three back as the
  "Shared track" row of the trip page's Shared trip band
  (`trips/partials/_trip_share_band.html`), which shows only while the
  link is live, beside the trip's own "Shared trip" row.
- **A revoked link answers 410**, "This track is no longer shared.", in
  the Explorer's shell (`track_share_gone.html`). A token that matches no
  row answers 404, and so does a deleted trip's link, because its rows
  went with it (CASCADE). A trip whose line has since lost its times (an
  untimed Upload GPX) answers 410 too: there is no track left to show.
- No expiry: the user scope names none.

**Why a separate row, not a second token on `Trip`.**

- **Stop sharing the track must not touch the trip's own link.** Two
  columns on one row would work for that, but not for the next point.
- **An old link must say it is no longer shared.** A nulled token is
  indistinguishable from one that never existed, so it could only be a
  404. The trip's own link deliberately answers 404 for every dead link
  ([`a-trip-share-is-a-page-not-a-pending-claim.md`](a-trip-share-is-a-page-not-a-pending-claim.md)
  and `trip_share_page`), because it carries meeting details and a guesser
  should not learn which tokens ever existed. A track link carries none of
  that, and the person who was sent it is better served by being told it
  was turned off. Keeping the row is what makes the 410 possible.

**Nothing private reaches the page.** The view's context holds the
analysis of the line, the trip's name and date, the sharer's display name
and the two actions' addresses, so no notes, description, observations,
people or meeting point can render. "Shared by" is `Account.display_name`
only, and the line is left out when it is empty (Hugo, 28 Nov 2026): never
`display_label_for`, whose fallback is the part of the email before the
@. The GPX download is built from a copy of the trip carrying the share's
uuid, because `build_gpx` describes its source by uuid and the trip's
uuid keys the participant-only endpoints.

**Every token endpoint is rate-limited.** The page, `track.gpx` and
`save/` are each limited per (token, IP), at the trip share page's
`30/h`. That brakes a client hammering one link; it does not stop
enumeration across tokens, because each guess is a new bucket. What
protects the token space is the token's ~64 bits of entropy
(`secrets.token_urlsafe(8)`), as it does for the trip share. On the same
grounds the 410, which confirms that a revoked token once existed, is
accepted: finding one takes a guess the entropy makes impractical. All three send
`Cache-Control: no-store`. The page is `noindex`, and `/t/` is
deliberately left out of the Explorer's robots.txt: a disallow would block
the unfurlers that preview the link in a chat
([`page-metadata-is-explicit-or-opted-out.md`](page-metadata-is-explicit-or-opted-out.md)).
Its share card is the trip's name over "<name>, <date>", with the
Explorer's own `og:image`.

**Save to Snowdesk is the Explorer's hand-off.** `untimed_track` builds a
`ParsedRoute` from the trip with its times stripped (`strip_time`) and
named after it, and `stash_pending_upload` holds it in the shared session
([`a-pending-upload-lives-in-the-session.md`](a-pending-upload-lives-in-the-session.md)).
The map's existing Save writes an ordinary route, "Route · Uploaded",
under `ROUTES_MAX_PER_USER`: no times, no `skied_on_trip`, no link back to
the sharer. `ParsedRoute.name` carries the trip's name, so
`stash_pending_upload` needed no new argument.

**The Explorer now reads `apps.trips.models`, and still owns no table.**
This amends [`the-explorer-is-a-host-routed-app.md`](the-explorer-is-a-host-routed-app.md):
the Explorer stores nothing of its own, but a shared track's page reads a
`TrackShare` and its `Trip`, which the trips app owns, migrates and
deletes.

**The share menu.** On an organiser's recorded trip (`started_at` set,
SNOW-1568's test) where the Explorer is served, Share offers Share trip
and Share track on the trip page, the Trips list card and the Saved row
menu. A plan keeps the single Share. The Explorer's absolute URL comes
from `apps.core.explorer_urls.explorer_url`, promoted from the
`{% explorer_url %}` tag so the trips app and the tag share one rule.
